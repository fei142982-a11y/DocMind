# PostgreSQL 17 与 pgvector 生产调优手册

## 1. HNSW 向量索引参数选型

星云平台 RAG 检索与语义推荐业务统一采用 PostgreSQL 17 + `pgvector 0.8+` 存储稠密向量。相比 IVFFlat 需要先积累全量样本再训练聚类中心，生产环境默认选用 **HNSW（Hierarchical Navigable Small World）** 索引以兼顾增量写入与高召回率。

不同向量规模下的生产推荐参数如下表所示：

| 向量分块规模 | `m`（每层最大邻居数） | `ef_construction`（构图搜索宽度） | 查询时 `hnsw.ef_search` | `maintenance_work_mem` 建议 | 实测 Recall@10 |
| :--- | :---: | :---: | :---: | :---: | :---: |
| 小规模（< 10 万条） | 16 | 64 | 40 – 64 | 512 MB | 97% – 99% |
| 中规模（10 万 – 200 万条） | 16 | 128 | 80 – 100 | 2 GB | 96% – 98% |
| 大规模（> 200 万条） | 24 | 200 | 120 – 160 | 4 GB – 8 GB | 95% – 97% |

调优原则：
- `m` 越大，索引内存占用与构建时间呈线性增长，普通 512 维或 768 维 BGE 向量切忌盲目将 `m` 设为 64。
- 构图前可在当前会话临时提高 `maintenance_work_mem` 与 `max_parallel_maintenance_workers`，避免图索引溢出到磁盘导致建索引耗时暴涨 5 倍以上。
- 向量列在入库前必须完成 **L2 归一化**，索引操作符类统一选用 `vector_cosine_ops`（对应距离算子 `<=>`）。

## 2. 多租户过滤召回衰减问题与 Iterative Scan

在多知识库（多租户）场景下执行 `WHERE kb_id = $1 ORDER BY embedding <=> $2 LIMIT 20` 时，传统 HNSW 后过滤（Post-Filtering）会先按全局相似度取 `ef_search` 个近邻再按 `kb_id` 过滤，若目标知识库仅占全表数据的 2%，极易出现最终只返回 1–2 条甚至空结果的召回塌陷。

在 `pgvector 0.8+` 生产环境中，必须在向量检索事务内显式启用 **迭代扫描（Iterative Index Scan）**，当首轮候选被租户条件过滤不足 `LIMIT` 时自动沿图继续扩展：

```sql
-- 1. 创建 HNSW 余弦距离索引（使用 CONCURRENTLY 避免阻塞线上写入）
CREATE INDEX CONCURRENTLY idx_chunks_embedding_hnsw
    ON document_chunks USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);

-- 2. 多租户向量检索事务内开启迭代扫描与搜索宽度调优
BEGIN;
SET LOCAL hnsw.ef_search = 64;
SET LOCAL hnsw.iterative_scan = 'relaxed_order';

SELECT id, document_id, 1.0 - (embedding <=> $1::vector) AS cosine_sim
FROM document_chunks
WHERE kb_id = $2
ORDER BY embedding <=> $1::vector
LIMIT 20;
COMMIT;
```

若业务存在超大租户（单知识库超过 100 万分块），建议进一步按 `kb_id` 或业务域做声明式表分区（Partitioning）并创建局部 HNSW 索引。

## 3. 连接池与慢 SQL 防护红线

所有在线微服务严禁直连 PostgreSQL 主库高并发建短连接，必须经过 PgBouncer（默认 `pool_mode = transaction`）：

- PostgreSQL 服务端 `max_connections` 统一固定为 `300`，为超级用户保留 `15` 个运维应急槽位（`superuser_reserved_connections = 15`）。
- PgBouncer 面向核心业务的 `default_pool_size` 默认设为 `40`，应急扩容上限不得超过 `80`。
- 业务只读账号与在线 API 强制设置 `statement_timeout = '5000ms'` 与 `idle_in_transaction_session_timeout = '15000ms'`，防止未提交长事务阻塞 VACUUM 引发空间膨胀。
- 每日通过 `pg_stat_statements` 巡检 Top-10 慢查询，单条 OLTP 查询均值超过 `100ms` 必须补充联合索引或改写执行计划：

```sql
SELECT
    queryid,
    calls,
    ROUND(mean_exec_time::numeric, 2) AS mean_ms,
    ROUND(total_exec_time::numeric, 2) AS total_ms,
    LEFT(query, 120) AS sql_preview
FROM pg_stat_statements
WHERE calls >= 20
ORDER BY mean_exec_time DESC
LIMIT 10;
```
