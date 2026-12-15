from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from app.db import create_knowledge_base, get_knowledge_base, init_pool, close_pool  # noqa: E402
from app.ingestion.pipeline import ingest_bytes_sync  # noqa: E402

CORPUS_DIR = Path(__file__).resolve().parent / "corpus"


def ensure_kb(slug: str, name: str, description: str) -> str:
    existing = get_knowledge_base(slug)
    if existing:
        print(f"[OK] Using existing KB '{name}' ({existing['id']})")
        return existing["id"]
    created = create_knowledge_base(slug=slug, name=name, description=description)
    print(f"[OK] Created KB '{name}' ({created['id']})")
    return created["id"]


def main() -> None:
    init_pool()
    try:
        # Primary engineering knowledge base (all 12 documents: 10 MD + 2 multi-page PDF)
        eng_kb_id = ensure_kb(
            slug="nebula-engineering",
            name="星云平台研发与运维知识库",
            description="包含微服务网关、PostgreSQL/pgvector、Redis、FastAPI、K8s 排障、SLA、RAG 规范、支付对账、安全鉴权、故障复盘与发版/数据安全 PDF 制度。",
        )

        # Secondary isolated KB to demonstrate multi-tenant isolation
        sec_kb_id = ensure_kb(
            slug="security-compliance",
            name="安全合规专项知识库",
            description="独立隔离的安全与发版合规知识库，仅收录前端鉴权、生产发版审批与数据安全分级规范。",
        )

        files = sorted(
            p for p in CORPUS_DIR.iterdir()
            if p.is_file() and p.suffix.lower() in {".md", ".pdf", ".txt"}
        )
        print(f"Found {len(files)} corpus files in {CORPUS_DIR}")

        total_chunks = 0
        for fp in files:
            res = ingest_bytes_sync(eng_kb_id, fp.name, fp.read_bytes())
            print(f"  [nebula-engineering] {fp.name} -> {res.get('status')} ({res.get('total_chunks')} chunks)")
            total_chunks += int(res.get("total_chunks") or 0)

        sec_files = [
            CORPUS_DIR / "09_frontend_auth_security.md",
            CORPUS_DIR / "11_release_approval_policy.pdf",
            CORPUS_DIR / "12_data_security_classification.pdf",
        ]
        for fp in sec_files:
            if fp.exists():
                res = ingest_bytes_sync(sec_kb_id, fp.name, fp.read_bytes())
                print(f"  [security-compliance] {fp.name} -> {res.get('status')} ({res.get('total_chunks')} chunks)")

        print(f"[DONE] Seeded primary KB with {len(files)} docs, {total_chunks} total chunks.")
    finally:
        close_pool()


if __name__ == "__main__":
    main()
