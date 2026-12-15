# DocMind 项目协作规则

本项目是麻飞的校招核心工程作品之一：`DocMind`（支持原文溯源高亮、混合检索与幻觉治理的 Agentic RAG 知识库平台）。

## 关键约定
- Python 虚拟环境固定在 `backend/.venv`（基于 Python 3.12，禁止使用系统 PATH 中的 Python 3.7）。
- 本地免 Docker PostgreSQL 17（已装 `pgvector` 扩展）在 `E:\Projects\_tools\pgsql`，便携 Redis 在 `E:\Projects\_tools\redis`，统一通过 `scripts/infra-local.ps1` 启停与初始化。
- 严禁把 `backend/.env` 中的真实 API Key 提交至 Git。
- 所有检索与缓存均强制按 `kb_id` 隔离，缓存 Key 包含知识库 `cache_version`，文档增删必须递增版本号防脏读。
- 修改后端核心逻辑后必须运行 `backend\.venv\Scripts\python.exe -m pytest backend\tests -v` 验证全部单测通过。
