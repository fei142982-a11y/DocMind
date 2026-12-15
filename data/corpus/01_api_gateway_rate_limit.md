# 星云平台微服务网关与限流熔断规范

## 1. 网关架构与分级限流策略

星云平台（NebulaCloud）所有公网及跨业务域流量统一经由 `Nebula-GW`（基于 Envoy + Redis 分布式令牌桶插件）接入。为防止单租户突发流量拖垮核心交易链路，网关按服务等级实施分级限流与超时隔离：

| 服务等级 | 典型业务 | 单租户默认 QPS 上限 | 突发令牌桶容量 (burst) | 上游读超时 | 触发限流后降级策略 |
| :--- | :--- | :---: | :---: | :---: | :--- |
| L0 核心交易 | 下单、支付回调、扣减库存 | 800 QPS | 1600 | 3000 ms | 保留核心租户白名单，其余返回 HTTP 429 |
| L1 常规业务 | 商品详情、用户资料、搜索推荐 | 300 QPS | 600 | 5000 ms | 优先回退边缘静态缓存，超时切兜底数据 |
| L2 离线与报表 | BI 导出、批量查询、管理后台 | 60 QPS | 120 | 8000 ms | 直接排队拒绝，返回 Retry-After 响应头 |

所有网关路由必须显式声明 `timeout_ms` 与 `retry_on`，严禁对非幂等写接口（如 `POST /api/v1/orders`）开启自动重试。

## 2. 标准错误码定义与排查 SOP

当网关拦截请求或上游异常时，响应体统一返回 JSON 格式 `{"code": "ERR_GW_xxxx", "trace_id": "...", "message": "..."}`：

| 错误码 | HTTP 状态码 | 触发原因 | 常见根因与排查方向 |
| :--- | :---: | :--- | :--- |
| `ERR_GW_4291` | 429 | 单租户令牌桶限流触发 | 租户突发压测、客户端死循环重试或大促前未申请提额 |
| `ERR_GW_5032` | 503 | 上游熔断器处于 Open / Half-Open 拒绝态 | 上游连续 10s 内 5xx 比例超过 30%，熔断窗口默认 30s |
| `ERR_GW_4018` | 401 | JWT `kid` 密钥轮换签名不匹配 | 客户端携带旧版签发密钥缓存未刷新，或网关 JWKS 缓存延迟 |
| `ERR_GW_5040` | 504 | 网关等待上游响应超时 | 上游慢 SQL、同步阻塞调用或下游第三方接口挂起（默认上限 8000ms） |

### 2.1 `ERR_GW_4291` 排查与临时放宽限流步骤

遇到业务方反馈网关频繁返回 `ERR_GW_4291` 时，值班工程师应按以下 4 步闭环处理：

1. 在观测平台按 `code="ERR_GW_4291"` 聚合 `tenant_id` 与 `client_ip`，确认是否为恶意爬虫或客户端异常重试风暴。
2. 若确认为合法大促或合作方正常业务增长，核对下游核心服务当前 CPU 水位（需低于 65%）及数据库连接池余量（剩余连接 > 30%）。
3. 通过命令行工具 `nebula-ctl` 下发带过期时间的临时提额覆盖（禁止直接永久关闭限流开关）：

```bash
# 查看租户当前限流配置与实时拒绝率
nebula-ctl rate-limit inspect --tenant tenant_vip_088 --window 5m

# 临时将 QPS 放宽至 2000，burst 放宽至 3500，30 分钟后自动回落
nebula-ctl rate-limit override \
  --tenant tenant_vip_088 \
  --route /api/v1/catalog/search \
  --qps 2000 \
  --burst 3500 \
  --ttl 30m \
  --reason "INC-大促合作方白名单临时提额"
```

4. 事后 24 小时内在配置仓库提交正式 PR 调整限流基线，并在值班单中关联监控截图归档。

## 3. 熔断器与路由配置模板

标准网关路由声明文件位于 `gateway/routes/*.yaml`，熔断器遵循「慢调用比例 + 异常比例」双阈值触发机制：

```yaml
route:
  name: order-query-api
  prefix: /api/v1/orders/query
  tier: L1
  timeout_ms: 5000
  circuit_breaker:
    sliding_window_sec: 10
    min_requests: 50
    error_rate_threshold: 0.30
    slow_call_ms: 1500
    slow_call_rate_threshold: 0.50
    open_duration_sec: 30
    half_open_probe_requests: 5
  headers:
    inject_traceparent: true
    propagate_request_id: true
```

当熔断器在 `open_duration_sec`（30 秒）结束后进入 `Half-Open` 半开状态，网关会放行 `5` 个探测请求；只有探测请求全部成功（成功率 100%）才会恢复为 `Closed` 正常态，否则重新进入 30 秒熔断窗口。
