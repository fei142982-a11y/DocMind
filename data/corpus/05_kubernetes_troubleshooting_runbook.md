# Kubernetes 生产排障 Runbook

## 1. 容器异常退出码速查表

在排查 Pod 反复重启（`CrashLoopBackOff`）时，第一步先通过 `kubectl describe pod` 检查 `Last State -> Exit Code` 与 `Reason`：

| Exit Code | 信号 / Reason | 典型含义 | 首选排查动作 |
| :---: | :--- | :--- | :--- |
| `137` | `OOMKilled` (SIGKILL) | 容器内存突破 Pod `limits.memory` 被内核 OOM Killer 强杀 | 对比历史内存曲线、检查缓存/模型内存泄漏、适当调大 limits |
| `139` | `SIGSEGV` | C/C++ 原生扩展（如 PyMuPDF/ONNX/JNI）发生非法内存段错误 | 检查基础镜像 glibc 版本与原生 wheel 架构兼容性 |
| `143` | `SIGTERM` | 收到 K8s 优雅终止信号后正常退出（常因存活探针连续失败触发） | 检查 `livenessProbe` 超时阈值与服务启动耗时 |
| `1` | `Error` | 应用程序未捕获异常、缺少必填环境变量或端口冲突 | 执行 `kubectl logs <pod> --previous --tail=200` 查看崩溃栈 |

## 2. 四类高频故障标准化排障流程

### 2.1 `OOMKilled`（Exit Code 137）
- 常见于批量 PDF 解析、未设上限的内存缓存或本地推理 Batch Size 过大。
- 应急止血：临时上调 Deployment 的 `resources.limits.memory`（同时保证 `requests.memory` 不低于 `limits` 的 70% 以维持 Burstable/Guaranteed QoS 等级），并将批量向量化 `batch_size` 限制在 `16` 以内。

### 2.2 `CrashLoopBackOff`
- K8s 会按指数退避（10s → 20s → 40s → 上限 5 分钟）拉起崩溃容器。
- 核心排查命令：

```bash
# 1. 查看 Pod 详情、事件流与上次退出码
kubectl describe pod <pod-name> -n nebula-prod

# 2. 拉取上一次崩溃容器的完整 stderr/stdout 日志
kubectl logs <pod-name> -n nebula-prod --previous --tail=200

# 3. 实时观察集群异常事件（按时间戳排序）
kubectl get events -n nebula-prod --sort-by='.lastTimestamp' | tail -n 30
```

### 2.3 `ImagePullBackOff` 与 `Pending`
- `ImagePullBackOff`：核查镜像 Tag 是否拼写错误、私有镜像仓库凭证 `imagePullSecrets` 是否过期、节点出网代理是否通畅。
- `Pending`：通过 `describe pod` 底部 `Events` 检查是否为 `Insufficient cpu/memory`、`node(s) didn't match Pod's node affinity` 或 PVC 存储卷未绑定。

## 3. 零中断滚动发布与防 502 配置

滚动更新旧 Pod 时，kube-proxy 更新 iptables/IPVS 规则与容器收到 `SIGTERM` 存在 1–3 秒异步窗口。若容器收到 `SIGTERM` 后立刻关闭监听端口，网关转发过来的在途请求会瞬间报 `HTTP 502 Bad Gateway`。

所有生产级在线服务 Deployment 必须配置 `preStop` 延迟与 `terminationGracePeriodSeconds`：

```yaml
spec:
  terminationGracePeriodSeconds: 45
  containers:
    - name: docmind-backend
      lifecycle:
        preStop:
          exec:
            command: ["/bin/sh", "-c", "sleep 5"]
      readinessProbe:
        httpGet:
          path: /api/health
          port: 8001
        periodSeconds: 10
        failureThreshold: 3
```

`preStop` 休眠 `5 秒` 可确保集群负载均衡已将该 Pod Endpoint 从转发列表摘除，再由进程安全排空剩余 SSE/HTTP 长连接请求，实现滚动发布期间 0 条 502 错误。
