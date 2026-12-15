# 大模型 RAG 工程落地与评测规范

## 1. 结构感知分块与上下文保留标准

在企业级技术文档知识库中，朴素固定字符切分（例如每 500 字符硬切）极易将 Markdown 参数表、配置 YAML 或 SQL 代码块拦腰截断，导致检索召回的片段残缺或丢失列头语义。

星云平台 RAG 入库管道统一执行**结构感知递归分块（Structure-Aware Recursive Chunking）**标准：
- **标题面包屑注入**：维护 `#` 至 `####` 标题栈生成 `section_path`（例如 `PostgreSQL 调优 > HNSW 参数`），并在索引文本头部注入 `[章节: ...]`，显著提升短段落的语义完整性。
- **代码块与表格原子保护**：围栏代码块（` ```...``` `）与 Markdown 表格作为不可随意拆分的原子块；仅当超长表格超过 `2.0 × chunk_max_chars` 时允许按行边界拆分，且**每个子表格分块必须自动重附表头行与分隔符行**。
- **基准分块参数**：默认 `chunk_max_chars = 650`、`chunk_overlap_chars = 80`，并记录每个分块在规范化全文中的精确 `(char_start, char_end, page_number)` 字符偏移，保证前端点击 `[n]` 引用角标时 100% 精准定位并高亮原文段落。

## 2. 混合检索（RRF）与 Cross-Encoder 精排链路

单一稠密向量检索对中文语义改写表现优秀，但对精确错误码（如 `ERR_GW_4291`）、专有配置参数名（如 `hnsw.iterative_scan`）与缩写词容易漏召回；单一 BM25 则难以理解同义表达。

生产检索标准采用「双路召回 + RRF 融合 + Cross-Encoder 精排」三段式架构：
1. **稠密召回**：`BAAI/bge-small-zh-v1.5`（512 维，Query 侧加官方中文检索指令前缀）配合 PostgreSQL `pgvector` HNSW 召回 Top-20。
2. **稀疏召回**：基于 `jieba` 搜索引擎分词叠加技术标识符保真正则的 `BM25Okapi` 召回 Top-20。
3. **RRF（Reciprocal Rank Fusion）无参融合**：按 `score = 1/(k + rank_vec) + 1/(k + rank_bm25)` 融合两路候选（默认平滑常数 `k = 60`），有效消除余弦相似度与 BM25 分值量纲差异。
4. **Cross-Encoder 精排**：采用 `BAAI/bge-reranker-base` 对 RRF Top-16 候选执行 `(query, chunk)` 联合交叉注意力精排，经 Sigmoid 映射至 `(0, 1)` 后截取 Top-5 送入大模型。

```python
def reciprocal_rank_fusion(vec_ids: list[str], bm25_ids: list[str], k: int = 60) -> list[tuple[str, float]]:
    scores: dict[str, float] = {}
    for rank, cid in enumerate(vec_ids, start=1):
        scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + rank)
    for rank, cid in enumerate(bm25_ids, start=1):
        scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda x: x[1], reverse=True)
```

## 3. 幻觉治理与上线评测准入门槛

所有 RAG 应用上线前必须通过离线评测集（至少 80–100 题，含知识库外不可回答题）并满足以下准入门槛：

| 核心评测维度 | 指标定义 | 上线准入门槛 | 关键治理手段 |
| :--- | :--- | :---: | :--- |
| 检索召回率 | `Recall@5`（Top-5 命中黄金证据文档与关键词比例） | **≥ 88%** | 结构感知分块 + Hybrid RRF + Cross-Encoder Rerank |
| 排序质量 | `MRR@5`（首个正确证据倒数排名的均值） | **≥ 0.78** | Cross-Encoder 精排将核心证据提至 Top-1/Top-2 |
| 回答忠实度 | `Faithfulness`（LLM-as-a-Judge 核查答案是否完全有据可依） | **≥ 0.85** | 强制 `[n]` 内联引用 Prompt + 后置引用越界核验器 |
| 不可回答拒答率 | `Refusal Accuracy`（知识库外问题正确拒答比例） | **≥ 90%** | Rerank 前置低置信门控（`RERANK_MIN_SCORE = 0.15`） |
| 检索性能 | 50 并发混合检索 P95 延迟（开启 Redis 缓存） | **≤ 150 ms** | Query Embedding 缓存 + 版本化检索结果缓存 |
