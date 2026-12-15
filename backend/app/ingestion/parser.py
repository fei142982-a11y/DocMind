from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import pymupdf

FileType = Literal["markdown", "pdf", "text"]


@dataclass(slots=True)
class ParsedDocument:
    title: str
    filename: str
    file_type: FileType
    full_text: str
    page_count: int
    page_spans: list[tuple[int, int, int]]  # (page_number, char_start, char_end)
    content_hash: str
    file_size_bytes: int

    def page_for_offset(self, char_offset: int) -> int:
        for page_num, start, end in self.page_spans:
            if start <= char_offset < end:
                return page_num
        if self.page_spans:
            return self.page_spans[-1][0]
        return 1


def _decode_text_bytes(raw_bytes: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw_bytes.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("utf-8", errors="replace")


def _normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _extract_markdown_title(text: str, fallback: str) -> str:
    for line in text.splitlines()[:30]:
        m = re.match(r"^#\s+(.+?)\s*$", line.strip())
        if m:
            return m.group(1).strip()
    return fallback


def detect_file_type(filename: str) -> FileType:
    ext = Path(filename).suffix.lower()
    if ext in {".md", ".markdown", ".mdx"}:
        return "markdown"
    if ext == ".pdf":
        return "pdf"
    if ext in {".txt", ".log", ".rst", ".csv", ".json", ".yaml", ".yml"}:
        return "text"
    raise ValueError(f"不支持的文件格式: {ext or '未知'}（目前支持 .md / .pdf / .txt）")


def parse_document_bytes(filename: str, raw_bytes: bytes) -> ParsedDocument:
    if not raw_bytes:
        raise ValueError("上传文件内容为空")

    file_type = detect_file_type(filename)
    content_hash = hashlib.sha256(raw_bytes).hexdigest()
    fallback_title = Path(filename).stem

    if file_type in ("markdown", "text"):
        full_text = _normalize_newlines(_decode_text_bytes(raw_bytes)).strip()
        if not full_text:
            raise ValueError("解析后文档正文为空")
        title = (
            _extract_markdown_title(full_text, fallback_title)
            if file_type == "markdown"
            else fallback_title
        )
        return ParsedDocument(
            title=title,
            filename=filename,
            file_type=file_type,
            full_text=full_text,
            page_count=1,
            page_spans=[(1, 0, len(full_text))],
            content_hash=content_hash,
            file_size_bytes=len(raw_bytes),
        )

    # PDF parsing with PyMuPDF (exact page boundaries preserved)
    pdf_doc = pymupdf.open(stream=raw_bytes, filetype="pdf")
    try:
        page_count = len(pdf_doc)
        if page_count == 0:
            raise ValueError("PDF 文件不包含有效页面")

        meta_title = (pdf_doc.metadata or {}).get("title") or ""
        parts: list[str] = []
        page_spans: list[tuple[int, int, int]] = []
        cursor = 0

        for idx in range(page_count):
            page = pdf_doc[idx]
            raw_page_text = _normalize_newlines(page.get_text("text") or "")
            # Clean excessive blank lines while preserving paragraph breaks
            cleaned_lines = [line.rstrip() for line in raw_page_text.split("\n")]
            page_text = re.sub(r"\n{3,}", "\n\n", "\n".join(cleaned_lines)).strip()
            if not page_text:
                page_text = f"[第 {idx + 1} 页无提取文本]"

            header = f"--- 第 {idx + 1} 页 ---\n"
            segment = header + page_text
            if idx > 0:
                sep = "\n\n"
                parts.append(sep)
                cursor += len(sep)

            start = cursor
            parts.append(segment)
            cursor += len(segment)
            page_spans.append((idx + 1, start, cursor))

        full_text = "".join(parts)
        title = meta_title.strip() or fallback_title
        if not meta_title.strip():
            # Fallback: first meaningful non-marker line on page 1
            for line in full_text.splitlines()[:10]:
                stripped = line.strip()
                if stripped and not stripped.startswith("--- 第") and len(stripped) <= 60:
                    title = stripped
                    break

        return ParsedDocument(
            title=title,
            filename=filename,
            file_type="pdf",
            full_text=full_text,
            page_count=page_count,
            page_spans=page_spans,
            content_hash=content_hash,
            file_size_bytes=len(raw_bytes),
        )
    finally:
        pdf_doc.close()
