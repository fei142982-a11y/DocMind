from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from app.ingestion.chunker import fixed_size_chunk, structure_aware_chunk
from app.ingestion.parser import parse_document_bytes

CORPUS_DIR = ROOT / "data" / "corpus"


def test_markdown_section_hierarchy_and_atomic_blocks():
    sample = """# 主标题

## 1. 代码规范

这里介绍异步调用规则。

```python
async def fetch_data():
    # This code block must stay completely intact
    items = [i * 2 for i in range(20)]
    return sum(items)
```

## 2. 参数表格

| 参数名 | 默认值 | 说明 |
| :--- | :---: | :--- |
| `m` | 16 | HNSW 最大邻居数 |
| `ef_construction` | 64 | 构图搜索宽度 |
| `ef_search` | 64 | 查询搜索宽度 |
"""
    doc = parse_document_bytes("sample.md", sample.encode("utf-8"))
    assert doc.title == "主标题"
    chunks = structure_aware_chunk(doc, max_chars=240, overlap_chars=40)
    assert len(chunks) >= 2

    code_chunks = [c for c in chunks if c.chunk_type in ("code", "mixed")]
    assert len(code_chunks) == 1
    assert "async def fetch_data():" in code_chunks[0].content
    assert "return sum(items)" in code_chunks[0].content
    assert "主标题 > 1. 代码规范" in code_chunks[0].section_path

    table_chunks = [c for c in chunks if c.chunk_type in ("table", "mixed")]
    assert len(table_chunks) == 1
    assert "`ef_construction`" in table_chunks[0].content
    assert "`ef_search`" in table_chunks[0].content
    assert "主标题 > 2. 参数表格" in table_chunks[0].section_path


def test_oversized_table_reattaches_header_on_row_split():
    header = "| 错误码 | 模块 | 说明 |\n| :--- | :--- | :--- |\n"
    rows = "".join(
        f"| ERR_CODE_{i:04d} | gateway-service | 第 {i} 条网关限流与熔断策略详细配置说明文本 |\n"
        for i in range(30)
    )
    md = f"# 错误码手册\n\n## 全量对照表\n\n{header}{rows}"
    doc = parse_document_bytes("codes.md", md.encode("utf-8"))
    chunks = structure_aware_chunk(doc, max_chars=300, overlap_chars=40)
    table_chunks = [c for c in chunks if c.chunk_type == "table"]
    assert len(table_chunks) >= 2
    for tc in table_chunks:
        assert "| 错误码 | 模块 | 说明 |" in tc.content
        assert "| :--- | :--- | :--- |" in tc.content


def test_exact_source_highlight_offsets_across_all_corpus_files():
    files = sorted(CORPUS_DIR.glob("*"))
    assert len(files) >= 12
    for fp in files:
        if fp.suffix.lower() not in {".md", ".pdf", ".txt"}:
            continue
        doc = parse_document_bytes(fp.name, fp.read_bytes())
        chunks = structure_aware_chunk(doc, max_chars=650, overlap_chars=80)
        assert len(chunks) >= 1, f"{fp.name} produced 0 chunks"
        for ch in chunks:
            assert 0 <= ch.char_start < ch.char_end <= len(doc.full_text)
            sliced = doc.full_text[ch.char_start : ch.char_end]
            assert sliced.strip() != ""
            assert ch.raw_text.strip() in sliced or sliced.strip() in ch.raw_text
        if fp.suffix.lower() == ".pdf":
            assert doc.page_count >= 2
            pages_seen = {ch.page_number for ch in chunks}
            assert len(pages_seen) >= 2, f"PDF {fp.name} should span multiple pages"


def test_fixed_size_baseline_chunker_produces_valid_spans():
    fp = CORPUS_DIR / "02_postgresql_pgvector_tuning.md"
    doc = parse_document_bytes(fp.name, fp.read_bytes())
    chunks = fixed_size_chunk(doc, chunk_size=500, overlap=50)
    assert len(chunks) >= 2
    for ch in chunks:
        assert 0 <= ch.char_start < ch.char_end <= len(doc.full_text)
