from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time
from datetime import datetime
from pathlib import Path

import httpx

HOT_QUERIES = [
    "网关报 ERR_GW_4291 错误码怎么排查和处理？",
    "pgvector HNSW 参数 m ef_construction ef_search 推荐值",
    "Redis 缓存击穿分布式互斥锁和逻辑过期怎么实现？",
    "FastAPI SSE 为什么需要设置 X-Accel-Buffering no？",
    "Kubernetes Pod Exit Code 137 OOMKilled 怎么排查？",
    "P0 故障首次响应 MTTA 和止血恢复 MTTR 要求是多少？",
    "RAG 混合检索 RRF 公式平滑常数 k 和上线 Recall 门槛",
    "订单支付回调幂等唯一索引 uk_order_pay_req 怎么设计？",
    "双 Token 鉴权 Access Token 和 Refresh Token 有效期",
    "INC-2026-0318 PostgreSQL 连接池耗尽应急止血步骤",
    "生产环境发版需要哪三级签字审批？",
    "L3 敏感数据手机号和身份证号脱敏规则是什么？",
    "PgBouncer default_pool_size 默认值和应急扩容上限",
    "Redis 纯缓存集群大 Key 阈值和 maxmemory-policy 策略",
    "灰度发布三阶段比例和回滚 5xx 红线分别是多少？",
    "单次批量导出超过 1000 条 L3 敏感数据需要谁审批？",
    "T+1 对账 LONG_CHANNEL 渠道长款和 SHORT_CHANNEL 怎么处理？",
    "Alertmanager 告警依赖抑制和指纹聚合静默时间",
    "K8s 滚动更新防止 502 错误的 preStop sleep 配置",
    "OpenTelemetry traceparent 请求头格式和 JSON 日志 6 个字段",
]


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((p / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 2)


async def run_wave(
    client: httpx.AsyncClient,
    base_url: str,
    kb_id: str,
    total_requests: int,
    concurrency: int,
    use_cache: bool,
    mode: str = "hybrid_rerank",
) -> dict:
    sem = asyncio.Semaphore(concurrency)
    latencies: list[float] = []
    cache_hits = 0
    errors = 0

    async def _one(i: int) -> None:
        nonlocal cache_hits, errors
        q = HOT_QUERIES[i % len(HOT_QUERIES)]
        async with sem:
            t0 = time.perf_counter()
            try:
                r = await client.post(
                    f"{base_url}/api/retrieve",
                    json={"kb_id": kb_id, "query": q, "mode": mode, "top_k": 5, "use_cache": use_cache},
                    timeout=240.0,
                )
                r.raise_for_status()
                body = r.json()
                if body.get("metrics", {}).get("cache_hit"):
                    cache_hits += 1
            except Exception:
                errors += 1
            finally:
                latencies.append((time.perf_counter() - t0) * 1000.0)

    t_wall = time.perf_counter()
    await asyncio.gather(*(_one(i) for i in range(total_requests)))
    wall_s = time.perf_counter() - t_wall

    return {
        "total_requests": total_requests,
        "concurrency": concurrency,
        "use_cache": use_cache,
        "errors": errors,
        "cache_hits": cache_hits,
        "cache_hit_rate_pct": round(cache_hits / max(1, total_requests) * 100, 2),
        "wall_time_sec": round(wall_s, 3),
        "qps": round(total_requests / max(0.001, wall_s), 2),
        "avg_ms": round(statistics.mean(latencies), 2),
        "p50_ms": percentile(latencies, 50),
        "p95_ms": percentile(latencies, 95),
        "p99_ms": percentile(latencies, 99),
    }


async def main_async(base_url: str, total_requests: int, concurrency: int) -> None:
    async with httpx.AsyncClient(limits=httpx.Limits(max_connections=100, max_keepalive_connections=60)) as client:
        kbs = (await client.get(f"{base_url}/api/kbs")).json()
        target = next((k for k in kbs if k["slug"] == "nebula-engineering"), kbs[0])
        kb_id = target["id"]
        health = (await client.get(f"{base_url}/api/health")).json()
        cache_backend = health.get("cache", {}).get("backend", "unknown")

        # Warmup model once before timing
        await client.post(
            f"{base_url}/api/retrieve",
            json={"kb_id": kb_id, "query": HOT_QUERIES[0], "mode": "hybrid_rerank", "top_k": 5, "use_cache": False},
            timeout=120.0,
        )

        print(f"[BENCH] 1/2 Running {total_requests} requests @ {concurrency} concurrency WITHOUT cache...")
        no_cache = await run_wave(client, base_url, kb_id, total_requests, concurrency, use_cache=False)
        print(
            f"        No-Cache -> Avg={no_cache['avg_ms']}ms | P95={no_cache['p95_ms']}ms | "
            f"QPS={no_cache['qps']} | Errors={no_cache['errors']}"
        )

        # Pre-warm the 20 recurring hot queries into Redis to benchmark steady-state hot-query traffic
        for q in HOT_QUERIES:
            await client.post(
                f"{base_url}/api/retrieve",
                json={"kb_id": kb_id, "query": q, "mode": "hybrid_rerank", "top_k": 5, "use_cache": True},
                timeout=120.0,
            )

        print(f"[BENCH] 2/2 Running {total_requests} requests @ {concurrency} concurrency WITH Redis cache...")
        with_cache = await run_wave(client, base_url, kb_id, total_requests, concurrency, use_cache=True)
        print(
            f"        Redis Cache -> Avg={with_cache['avg_ms']}ms | P95={with_cache['p95_ms']}ms | "
            f"QPS={with_cache['qps']} | HitRate={with_cache['cache_hit_rate_pct']}% | Errors={with_cache['errors']}"
        )

        avg_reduction = round((1.0 - with_cache["avg_ms"] / max(0.01, no_cache["avg_ms"])) * 100, 2)
        p95_reduction = round((1.0 - with_cache["p95_ms"] / max(0.01, no_cache["p95_ms"])) * 100, 2)
        qps_speedup = round(with_cache["qps"] / max(0.01, no_cache["qps"]), 2)

        results_dir = Path(__file__).resolve().parent / "results"
        results_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "timestamp": datetime.now().isoformat(),
            "cache_backend": cache_backend,
            "no_cache": no_cache,
            "with_cache": with_cache,
            "avg_latency_reduction_pct": avg_reduction,
            "p95_latency_reduction_pct": p95_reduction,
            "qps_speedup_x": qps_speedup,
        }
        (results_dir / "cache_benchmark.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        md = "\n".join(
            [
                "# DocMind 50 并发 Redis 缓存压测报告",
                "",
                f"- 压测时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
                f"- 缓存后端：`{cache_backend}`（高频查询 Query Embedding + 版本化混合检索精排双层缓存）",
                f"- 压测规格：`{total_requests}` 次 `POST /api/retrieve`（`hybrid_rerank` 全链路） · `{concurrency}` 并发",
                "",
                "| 压测模式 | 平均延迟 | P50 延迟 | P95 延迟 | P99 延迟 | 吞吐量 (QPS) | 缓存命中率 | 失败数 |",
                "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
                f"| 关闭缓存（直查 pgvector + BM25 + Rerank） | {no_cache['avg_ms']} ms | {no_cache['p50_ms']} ms | {no_cache['p95_ms']} ms | {no_cache['p99_ms']} ms | {no_cache['qps']} req/s | 0% | {no_cache['errors']} |",
                f"| **开启 Redis 双层缓存** | **{with_cache['avg_ms']} ms (-{avg_reduction}%)** | **{with_cache['p50_ms']} ms** | **{with_cache['p95_ms']} ms (-{p95_reduction}%)** | **{with_cache['p99_ms']} ms** | **{with_cache['qps']} req/s ({qps_speedup}x)** | **{with_cache['cache_hit_rate_pct']}%** | **{with_cache['errors']}** |",
                "",
            ]
        )
        md_path = results_dir / "cache_benchmark.md"
        md_path.write_text(md, encoding="utf-8")
        print(f"[DONE] Saved cache benchmark report to {md_path} (Avg -{avg_reduction}%, P95 -{p95_reduction}%, QPS {qps_speedup}x)")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8001")
    parser.add_argument("--requests", type=int, default=150)
    parser.add_argument("--concurrency", type=int, default=50)
    args = parser.parse_args()
    asyncio.run(main_async(args.base_url, args.requests, args.concurrency))


if __name__ == "__main__":
    main()
