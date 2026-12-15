# DocMind — 混合检索与原文溯源高亮 RAG 知识库平台

`DocMind` 是一套面向企业技术文档与制度 PDF 的端到端 **Agentic Hybrid RAG 知识库问答平台**，同时针对「AI 全栈开发」与「AI Agent 工程」两类核心场景构建：

- **结构感知递归分块 + 精确原文偏移溯源**：基于 `PyMuPDF`（PDF 按页坐标）与 Markdown 结构解析，原子保护围栏代码块与多列表格（超长表格按行切分并自动回补表头），为每个分块持久化严格对齐的 `(page_number, char_start, char_end)` 偏移量；前端点击内联 `[n]` 引用徽章，右侧原文浏览器自动切换并滚动高亮 `<mark>` 精确原文片段。
- **四阶段混合检索精排 + 多跳多样性保护**：`pgvector 0.8.6` HNSW 向量检索（启用 `hnsw.iterative_scan = 'relaxed_order'` 解决多租户 `kb_id` 过滤后的近邻截断）+ 保留错误码与代码标识符的 `BM25Okapi` 稀疏检索 + `RRF (k=60)` 倒数排名融合 + 本地 `BAAI/bge-reranker-base` Cross-Encoder 精排，并叠加带相关性底线（`min_diverse_score=0.05`）的单文档条数上限，防止多跳提问被单一长文档占满 Top-K。
- **Agentic 意图路由 + 双层防幻觉拒答 + 引用后置审计**：自动分流 `chitchat`（闲聊直出）、`single_hop`（结合多轮历史指代消解的 Query Rewrite）、`multi_hop`（跨文档 2-3 路子查询并行扇出与统一精排）；前置 Cross-Encoder 置信度门控（`0.15` 阈值）叠加生成阶段严格证据约束与 `[n]` 越界编号清理，实现 15 道库外陷阱题 **100.0% 拒答准确率**与 **100.0% 有效引用绑定率**。
- **Redis 8 双层版本化缓存 + 异步入库 SSE 进度**：缓存高频 `Query Embedding`（TTL 24h）与绑定知识库 `cache_version` 的混合精排结果（TTL 30m）；文档新增/删除时原子递增 `cache_version` 实现零 `KEYS *` 逻辑失效，Redis 不可用时自动无缝降级为进程内 LRU 缓存，不阻断核心检索链路。

---

## 运行界面预览

![DocMind 工作台实机界面](docs/dashboard-preview.png)

---

## 系统架构

```mermaid
flowchart LR
    U["用户上传 MD/PDF/TXT 与自然语言提问"] --> FE["React 19 + TypeScript + Tailwind 三栏工作台"]
    FE -- "SSE 流式推送 / REST API" --> API["FastAPI 异步后端服务"]

    subgraph Ingest["异步解析与索引管线"]
        P1["PyMuPDF / Markdown 结构解析"]
        P2["结构感知分块 (保护表格/代码块 + 精确字符偏移)"]
        P3["SHA-256 去重 + bge-small-zh-v1.5 批量向量化 + cache_version++"]
        P1 --> P2 --> P3
    end

    subgraph RAG["Agentic Hybrid RAG 核心引擎"]
        R1["1. Agentic 路由器 (chitchat / single_hop 改写 / multi_hop 拆解)"]
        R2["2. 双路并行召回: pgvector HNSW iterative_scan + 技术分词 BM25"]
        R3["3. RRF (k=60) 融合 + Cross-Encoder Rerank + 多样性选优"]
        R4["4. 前置 0.15 低分拒答门控 + 流式生成 + 引用 [n] 后置核验"]
        R1 --> R2 --> R3 --> R4
    end

    API --> Ingest
    API --> RAG
    Ingest --> PG[("PostgreSQL 17 + pgvector 0.8.6\nHNSW 索引 + 多租户知识库")]
    RAG <--> PG
    RAG <--> RD[("Redis 8 双层缓存\nEmbedding + 版本化检索结果\n(异常自动降级内存 LRU)")]
```

---

## 目录结构

```text
DocMind/
├── database/
│   ├── 01_schema.sql                     # 多租户知识库/文档/分块(vector 512 + HNSW)/异步任务/会话表
│   └── init_db.py                        # 幂等建库与扩展校验脚本（适配 Windows 绿色版 PG）
├── backend/
│   ├── app/
│   │   ├── config.py                     # Pydantic Settings 统一配置
│   │   ├── db.py                         # psycopg3 连接池、多租户 CRUD 与 cache_version 原子递增
│   │   ├── cache.py                      # Redis 8 双层版本化缓存 + 线程安全内存 LRU 降级
│   │   ├── ingestion/
│   │   │   ├── parser.py                 # PyMuPDF 多页 PDF / Markdown / TXT 精确偏移解析器
│   │   │   ├── chunker.py                # 结构感知递归分块器（含表头回补）+ Fixed-500 消融基线
│   │   │   └── pipeline.py               # 异步文档入库、SHA-256 去重与 SSE 进度更新
│   │   ├── rag/
│   │   │   ├── models.py                 # 离线优先 bge-small-zh-v1.5 / bge-reranker-base + 推理锁
│   │   │   ├── bm25_index.py             # 中英混合技术分词器（保留错误码与标识符）+ 按 KB 隔离索引
│   │   │   ├── retriever.py              # pgvector iterative_scan + BM25 + RRF + Rerank + 多样性选优
│   │   │   ├── citation_verifier.py      # [1, 2] 展开与越界幻觉引用编号自动清洗
│   │   │   ├── llm_client.py             # OpenAI 兼容异步流式/JSON 客户端
│   │   │   └── agent.py                  # Agentic 路由、多跳扇出、双层防幻觉拒答与 SSE 编排
│   │   └── routers/                      # health / kbs / documents(异步上传与原文接口) / chat(SSE)
│   └── tests/                            # 19 项 pytest 单元与真库/Redis 集成测试
├── frontend/                             # React 19 + TypeScript + Vite 6 + Tailwind v4 三栏溯源工作台
├── data/
│   ├── corpus/                           # 10 篇企业研发 Markdown 规范 + 2 篇多页中文制度 PDF
│   ├── build_pdfs.py                     # 真实多页中文 PDF 制度文档生成脚本
│   └── seed_corpus.py                    # 双知识库（主研发库 + 安全合规隔离库）入库初始化脚本
├── eval/
│   ├── build_benchmark.py                # 100 题评测集构建脚本（5 大题型）
│   ├── benchmark.json                    # 100 题人工标注基准（85 道库内题 + 15 道库外拒答陷阱）
│   ├── run_eval.py                       # 5 组检索消融 + Agentic E2E + LLM-as-a-Judge 评测脚本
│   ├── bench_cache.py                    # 50 并发 Redis 缓存对比压测脚本
│   └── results/                          # 实测评测与压测报告归档（latest_eval.md / cache_benchmark.md）
├── scripts/
│   ├── infra-local.ps1                   # Windows 免 Docker 本地 PG 17 (pgvector) + Redis 8 管理脚本
│   └── dev.ps1                           # 本地一键启动前后端开发联调
├── docker-compose.yml                    # Docker Compose 一键部署（pgvector + redis + backend + frontend）
└── 面试精讲与核心架构笔记.md                # 核心技术原理、真实 Badcase 排障战例与高频面试问答
```

---

## 快速启动

### 方式一：本地开发运行（Windows 免 Docker）

1. 配置大模型 API Key：复制 `backend/.env.example` 为 `backend/.env`，填入 `LLM_API_KEY`、`LLM_BASE_URL`、`LLM_MODEL`（兼容 DeepSeek、通义千问、硅基流动、Gemini、OpenAI；Embedding 与 Rerank 默认使用本地开源模型零费用运行）。
2. 启动本地 PostgreSQL 17（`pgvector 0.8.6`）与 Redis 8 并初始化表结构：
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\scripts\infra-local.ps1 -Action init
   .\backend\.venv\Scripts\python.exe .\data\seed_corpus.py
   ```
3. 一键启动后端（`:8001`）与前端（`:5174`）：
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\scripts\dev.ps1
   ```
4. 浏览器访问 `http://127.0.0.1:5174`。

### 方式二：Docker Compose 一键部署

```bash
cp backend/.env.example backend/.env
# 编辑 backend/.env 填入真实 LLM_API_KEY
docker compose up --build -d
# 首次启动后灌入 12 篇企业演示语料
docker compose exec backend python data/seed_corpus.py
```

访问 `http://localhost:3001`。

---

## 测试、百题评测与并发压测命令

```powershell
# 1. 运行全部 19 项后端单元测试与真库/Redis 集成测试
.\backend\.venv\Scripts\python.exe -m pytest backend\tests -v

# 2. 运行 100 题 5 组检索消融 + Agentic E2E + LLM-as-a-Judge 全量评测
.\backend\.venv\Scripts\python.exe eval\run_eval.py --concurrency 6

# 3. 启动后端后运行 50 并发 Redis 双层缓存压测
.\backend\.venv\Scripts\python.exe eval\bench_cache.py --base-url http://127.0.0.1:8001 --requests 100 --concurrency 50
```

---

## 实测评测与压测数据

以下数据均在本地真实运行环境（PostgreSQL 17.5 + `pgvector 0.8.6` + Redis 8.12.2 + `BAAI/bge-small-zh-v1.5` + `BAAI/bge-reranker-base` + `deepseek-chat`）针对 12 篇企业研发文档（10 篇含代码块与多列表格的 Markdown + 2 篇 3 页中文 PDF，共 65 个结构分块）实测产出，完整报告归档于 `eval/results/latest_eval.md` 与 `eval/results/cache_benchmark.md`。

### 一、100 题检索与分块 5 组消融对比（85 道库内题 Top-5 严格证据命中率）

| 评测配置 | 严格证据 Recall@5 | 文档 Recall@5 | MRR@5 | 精确术语 Recall@5 | 表格/代码 Recall@5 | 语义改写 Recall@5 | 跨文档多跳 Recall@5 | 平均检索耗时 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Baseline: 固定字符切分 + 纯向量 | **85.88%** (73/85) | 91.76% | 0.8500 | 90.0% | 95.0% | 96.0% | 60.0% | 18.0 ms |
| 结构感知分块 + 纯向量 (pgvector) | **82.35%** (70/85) | 88.24% | 0.8480 | 90.0% | 100.0% | 92.0% | 45.0% | 18.2 ms |
| 结构感知分块 + 纯 BM25 | **98.82%** (84/85) | 100.0% | 0.9588 | 100.0% | 100.0% | 100.0% | 95.0% | 8.6 ms |
| 结构感知分块 + Hybrid RRF | **94.12%** (80/85) | 98.82% | 0.9490 | 95.0% | 100.0% | 96.0% | 85.0% | 19.8 ms |
| **DocMind: 结构分块 + Hybrid RRF + Rerank** | **96.47%** (82/85) | **98.82%** | **0.9412** | **95.0%** | **100.0%** | **100.0%** | **90.0%** | **1961.8 ms** |

消融核心结论：
- 相比朴素「固定 500 字符切分 + 纯向量」基线，完整链路将严格证据 **Recall@5 提升 +10.59 个百分点**（`85.88% -> 96.47%`），**MRR@5 提升 +0.0912**（`0.8500 -> 0.9412`），表格/代码与语义改写两类均达 **100.0%**，跨文档多跳由 `60.0%` 跃升至 **90.0%（+30 pp）**。
- Cross-Encoder 精排在修复双 Sigmoid 压分缺陷后，85 道库内可回答题 Top-1 均分达到 **0.9553**，而 15 道库外不可回答题 Top-1 均分仅 **0.0383**（25 倍区分度），为防幻觉拒答门控提供了清晰边界。

### 二、Agentic 路由 + LLM-as-a-Judge 端到端质量评测（100 题全量）

| 评测指标 | 实测结果 | 说明 |
| :--- | :---: | :--- |
| LLM-as-a-Judge 忠实度（Faithfulness） | **0.9199** | 回答论据严格忠实于召回证据，显著高于 `>= 0.85` 准入门槛 |
| LLM-as-a-Judge 回答正确率（Correctness） | **0.9159** | 对照人工黄金参考答案的要点完整准确度 |
| 有效引用绑定率（Citation Grounding） | **100.0%** | 全部非拒答回答均包含合法 `[n]` 溯源引用且零越界编号 |
| 知识库外不可回答拒答准确率 | **100.0%** (15/15) | 15 道跨领域/未收录陷阱题全部准确拒答 |
| 库内可回答题误拒率（False Refusal） | **2.35%** (2/85) | 其中前置 `0.15` 精排门控误拒率为 **0.0%** |
| 多跳子查询自动拆解触发率 | **95.0%** | 20 道跨文档多跳题自动路由为 2-3 路并行子查询 |

### 三、50 并发 Redis 8 双层缓存压测对比（`POST /api/retrieve`, `hybrid_rerank`, 100 次请求）

| 压测模式 | 平均延迟 | P50 延迟 | P95 延迟 | P99 延迟 | 吞吐量 (QPS) | 缓存命中率 | 失败数 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| 关闭缓存（直查 pgvector + BM25 + Rerank） | 78033.55 ms | 98722.64 ms | 106793.41 ms | 106971.15 ms | 0.49 req/s | 0% | 0 |
| **开启 Redis 8 双层缓存** | **125.37 ms (-99.84%)** | **89.80 ms** | **256.96 ms (-99.76%)** | **277.84 ms** | **339.97 req/s (693.82x)** | **100.0%** | **0** |
