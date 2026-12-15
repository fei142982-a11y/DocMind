# FastAPI 异步服务与 SSE 流式接口开发规范

## 1. 异步事件循环红线与线程池隔离

FastAPI 基于 Starlette 与 `asyncio` 单线程事件循环运行。线上故障统计表明，超过 60% 的 Python API 延迟尖峰源自开发者在 `async def` 协程路由中混入了同步阻塞操作。

必须严格遵守以下并发规范：
1. **严禁在 `async def` 中调用同步网络库或 CPU 密集推理**：禁止直接使用 `requests.get`、`time.sleep`、同步 `psycopg` 查询或本地 PyTorch/SentenceTransformer 推理阻塞事件循环。
2. **显式卸载至线程池**：所有同步数据库查询、BM25 计算、本地 Embedding/Cross-Encoder 推理必须通过 `await asyncio.to_thread(...)` 或专用有界 `ThreadPoolExecutor(max_workers=2)` 执行。
3. **LLM 与 HTTP 调用全异步**：调用大模型接口统一使用 `AsyncOpenAI` 或 `httpx.AsyncClient`，并强制配置显式超时（默认 `60s`）。

## 2. SSE（Server-Sent Events）流式输出标准实现

AI 对话与文档异步入库进度推送统一采用标准 `text/event-stream` 协议（相较 WebSocket，SSE 天然复用 HTTP/1.1 与 HTTP/2、无额外握手状态、更易经网关与负载均衡透传）。

后端返回 `StreamingResponse` 时必须附带 `Cache-Control: no-cache` 与 `X-Accel-Buffering: no` 响应头，防止 Nginx 反向代理缓冲流式字节块导致前端长时间白屏后一次性吐出全部文本：

```python
from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
import json

router = APIRouter()

@router.post("/api/chat/stream")
async def chat_stream(request: Request):
    async def event_generator():
        for step in ("route", "retrieval", "token", "done"):
            if await request.is_disconnected():
                break
            payload = json.dumps({"stage": step}, ensure_ascii=False)
            yield f"event: {step}\ndata: {payload}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
```

对应 Nginx 网关反向代理配置必须显式关闭缓冲并拉长长连接读超时：

```nginx
location /api/ {
    proxy_pass http://backend:8001/api/;
    proxy_http_version 1.1;
    proxy_set_header Connection '';
    proxy_buffering off;
    proxy_cache off;
    chunked_transfer_encoding off;
    proxy_read_timeout 300s;
}
```

## 3. 进程模型与容器探针配置

| 配置项 | 常规 I/O 型微服务 | 含本地 Embedding/Rerank 模型服务 | 说明 |
| :--- | :---: | :---: | :--- |
| Uvicorn Worker 数 | `min(4, 2 * CPU + 1)` | `1` 或 `2`（防多副本内存翻倍） | 本地模型常驻内存约 1.2GB/进程 |
| 存活探针 `/healthz` | `periodSeconds: 10`, `failureThreshold: 3` | 同左 | 仅检查进程与事件循环存活，禁止探测外部 LLM |
| 就绪探针 `/readyz` | `initialDelaySeconds: 5` | `initialDelaySeconds: 20` | 校验数据库连接池与模型就绪状态后再接入流量 |
| 连接池上限 | PostgreSQL `max_size = 20` | PostgreSQL `max_size = 20` | 单容器并发数不得超过数据库侧配额 |

注意：`/healthz` 存活探针绝对不可把上游大模型 API 连通性作为失败条件，否则第三方模型短暂抖动会导致 Kubernetes 将己方健康 Pod 全部级联重启。
