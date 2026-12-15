from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from app.ingestion.parser import ParsedDocument

ChunkType = Literal["text", "table", "code", "mixed"]

_MD_HEADING_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*$")
_FENCE_RE = re.compile(r"^```")
_TABLE_SEP_RE = re.compile(r"^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$")
_PAGE_MARKER_RE = re.compile(r"^---\s*第\s*\d+\s*页\s*---\s*$")
_PDF_SECTION_RE = re.compile(
    r"^(?:(第[一二三四五六七八九十\d]+[章节篇]\s+.{1,42})|(\d+(?:\.\d+){0,2}\s+[^\d\s].{1,42}))$"
)
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_WORD_RE = re.compile(r"[A-Za-z0-9_./:-]+")


@dataclass(slots=True)
class ChunkDraft:
    chunk_index: int
    section_path: str
    chunk_type: ChunkType
    page_number: int
    char_start: int
    char_end: int
    raw_text: str
    content: str
    token_count: int


@dataclass(slots=True)
class _AtomicBlock:
    kind: Literal["heading", "code", "table", "text", "page_marker"]
    char_start: int
    char_end: int
    section_path: str
    raw_text: str


def estimate_token_count(text: str) -> int:
    cjk = len(_CJK_RE.findall(text))
    words = len(_WORD_RE.findall(text))
    return max(1, cjk + words)


def _line_spans(full_text: str) -> list[tuple[int, int, str]]:
    """Return exact (start_offset, end_offset_without_newline, line_text) for every line."""
    spans: list[tuple[int, int, str]] = []
    pos = 0
    for line in full_text.split("\n"):
        end = pos + len(line)
        spans.append((pos, end, line))
        pos = end + 1
    return spans


def _is_table_line(line: str) -> bool:
    s = line.strip()
    if not s or "|" not in s:
        return False
    return s.startswith("|") or s.count("|") >= 2


def _parse_blocks(doc: ParsedDocument) -> list[_AtomicBlock]:
    lines = _line_spans(doc.full_text)
    blocks: list[_AtomicBlock] = []
    heading_stack: list[tuple[int, str]] = []
    i = 0
    n = len(lines)

    def current_section() -> str:
        return " > ".join(title for _, title in heading_stack)

    while i < n:
        start, end, line = lines[i]
        stripped = line.strip()

        if not stripped:
            i += 1
            continue

        # 1. PDF page divider marker
        if _PAGE_MARKER_RE.match(stripped):
            blocks.append(
                _AtomicBlock(
                    kind="page_marker",
                    char_start=start,
                    char_end=end,
                    section_path=current_section(),
                    raw_text=doc.full_text[start:end],
                )
            )
            i += 1
            continue

        # 2. Markdown heading
        md_h = _MD_HEADING_RE.match(stripped)
        if md_h:
            level = len(md_h.group(1))
            title = md_h.group(2).strip()
            while heading_stack and heading_stack[-1][0] >= level:
                heading_stack.pop()
            heading_stack.append((level, title))
            blocks.append(
                _AtomicBlock(
                    kind="heading",
                    char_start=start,
                    char_end=end,
                    section_path=current_section(),
                    raw_text=doc.full_text[start:end],
                )
            )
            i += 1
            continue

        # 3. PDF numbered section heading
        if doc.file_type == "pdf":
            pdf_h = _PDF_SECTION_RE.match(stripped)
            if pdf_h and not stripped.endswith(("。", ".", "；", ";", "，", ",")):
                if pdf_h.group(1):
                    level = 1
                else:
                    num_prefix = stripped.split()[0]
                    level = min(3, num_prefix.count(".") + 1)
                while heading_stack and heading_stack[-1][0] >= level:
                    heading_stack.pop()
                heading_stack.append((level, stripped))
                blocks.append(
                    _AtomicBlock(
                        kind="heading",
                        char_start=start,
                        char_end=end,
                        section_path=current_section(),
                        raw_text=doc.full_text[start:end],
                    )
                )
                i += 1
                continue

        # 4. Fenced code block (atomic, never split mid-block)
        if _FENCE_RE.match(stripped):
            block_start = start
            j = i + 1
            while j < n:
                if _FENCE_RE.match(lines[j][2].strip()):
                    j += 1
                    break
                j += 1
            block_end = lines[j - 1][1]
            blocks.append(
                _AtomicBlock(
                    kind="code",
                    char_start=block_start,
                    char_end=block_end,
                    section_path=current_section(),
                    raw_text=doc.full_text[block_start:block_end],
                )
            )
            i = j
            continue

        # 5. Markdown table block (consecutive pipe rows including separator row)
        if _is_table_line(line) and (i + 1 < n and _TABLE_SEP_RE.match(lines[i + 1][2].strip())):
            block_start = start
            j = i + 2
            while j < n and _is_table_line(lines[j][2]):
                j += 1
            block_end = lines[j - 1][1]
            blocks.append(
                _AtomicBlock(
                    kind="table",
                    char_start=block_start,
                    char_end=block_end,
                    section_path=current_section(),
                    raw_text=doc.full_text[block_start:block_end],
                )
            )
            i = j
            continue

        # 6. Normal paragraph / list block (stops at blank line or special block)
        block_start = start
        j = i + 1
        while j < n:
            nxt = lines[j][2]
            nxt_s = nxt.strip()
            if not nxt_s:
                break
            if _MD_HEADING_RE.match(nxt_s) or _FENCE_RE.match(nxt_s) or _PAGE_MARKER_RE.match(nxt_s):
                break
            if _is_table_line(nxt) and (j + 1 < n and _TABLE_SEP_RE.match(lines[j + 1][2].strip())):
                break
            if doc.file_type == "pdf" and _PDF_SECTION_RE.match(nxt_s):
                break
            j += 1
        block_end = lines[j - 1][1]
        blocks.append(
            _AtomicBlock(
                kind="text",
                char_start=block_start,
                char_end=block_end,
                section_path=current_section(),
                raw_text=doc.full_text[block_start:block_end],
            )
        )
        i = j

    return blocks


def _split_oversized_text(
    full_text: str, start: int, end: int, max_chars: int, overlap_chars: int
) -> list[tuple[int, int]]:
    """Split a long plain-text span on sentence/line boundaries while preserving exact offsets."""
    if end - start <= max_chars:
        return [(start, end)]

    segment = full_text[start:end]
    # Find sentence boundary candidate positions (relative to start)
    boundaries = [0]
    for m in re.finditer(r"(?:[。！？.!?;；]\s*|\n+)", segment):
        boundaries.append(m.end())
    if boundaries[-1] != len(segment):
        boundaries.append(len(segment))

    spans: list[tuple[int, int]] = []
    cur_rel_start = 0
    seg_len = len(segment)

    while cur_rel_start < seg_len:
        target_end = min(seg_len, cur_rel_start + max_chars)
        if target_end >= seg_len:
            rel_end = seg_len
        else:
            # Choose furthest sentence boundary within [cur_rel_start + max_chars//3, target_end]
            min_accept = cur_rel_start + max(40, max_chars // 3)
            candidates = [b for b in boundaries if min_accept <= b <= target_end]
            rel_end = candidates[-1] if candidates else target_end

        abs_start = start + cur_rel_start
        abs_end = start + rel_end
        # Trim leading/trailing whitespace while keeping exact offsets
        while abs_start < abs_end and full_text[abs_start].isspace():
            abs_start += 1
        while abs_end > abs_start and full_text[abs_end - 1].isspace():
            abs_end -= 1
        if abs_start < abs_end:
            spans.append((abs_start, abs_end))

        if rel_end >= seg_len:
            break
        next_start = max(cur_rel_start + 1, rel_end - overlap_chars)
        cur_rel_start = next_start

    return spans


def _split_oversized_table(
    full_text: str, block: _AtomicBlock, max_table_chars: int
) -> list[tuple[int, int, str]]:
    """Split huge Markdown tables ONLY on row boundaries, re-attaching table header to each split."""
    if len(block.raw_text) <= max_table_chars:
        return [(block.char_start, block.char_end, block.raw_text)]

    rows = block.raw_text.split("\n")
    if len(rows) <= 3:
        return [(block.char_start, block.char_end, block.raw_text)]

    header_block = rows[0] + "\n" + rows[1]
    # Track exact offset of each row inside full_text
    row_offsets: list[tuple[int, int, str]] = []
    pos = block.char_start
    for row in rows:
        row_offsets.append((pos, pos + len(row), row))
        pos += len(row) + 1

    results: list[tuple[int, int, str]] = []
    cur_rows: list[tuple[int, int, str]] = []
    cur_len = len(header_block)

    for r_start, r_end, r_text in row_offsets[2:]:
        if cur_rows and cur_len + len(r_text) + 1 > max_table_chars:
            s_off = cur_rows[0][0] if results else row_offsets[0][0]
            e_off = cur_rows[-1][1]
            body = "\n".join(x[2] for x in cur_rows)
            text_with_hdr = header_block + "\n" + body
            results.append((s_off, e_off, text_with_hdr))
            cur_rows = []
            cur_len = len(header_block)
        cur_rows.append((r_start, r_end, r_text))
        cur_len += len(r_text) + 1

    if cur_rows:
        s_off = cur_rows[0][0] if results else row_offsets[0][0]
        e_off = cur_rows[-1][1]
        body = "\n".join(x[2] for x in cur_rows)
        text_with_hdr = header_block + "\n" + body
        results.append((s_off, e_off, text_with_hdr))

    return results


def _resolve_chunk_type(kinds: set[str]) -> ChunkType:
    has_code = "code" in kinds
    has_table = "table" in kinds
    if has_code and has_table:
        return "mixed"
    if has_code:
        return "code"
    if has_table:
        return "table"
    return "text"


def _format_indexed_content(section_path: str, body: str) -> str:
    if section_path:
        return f"[章节: {section_path}]\n{body}"
    return body


def structure_aware_chunk(
    doc: ParsedDocument,
    *,
    max_chars: int = 650,
    overlap_chars: int = 80,
) -> list[ChunkDraft]:
    """
    Structure-aware recursive chunker:
    - Preserves Markdown/PDF section breadcrumbs (section_path)
    - Keeps fenced code blocks and Markdown tables intact without mid-block cuts
    - Splits huge tables ONLY on row boundaries while re-attaching table header
    - Maintains 100% exact (char_start, char_end, page_number) in doc.full_text for source highlighting
    """
    blocks = _parse_blocks(doc)
    drafts: list[ChunkDraft] = []

    buf_blocks: list[_AtomicBlock] = []
    buf_section: str = ""
    buf_len: int = 0

    def flush_buffer() -> None:
        nonlocal buf_blocks, buf_section, buf_len
        if not buf_blocks:
            return
        # Drop trailing standalone headings or page markers if buffer has only markers
        meaningful = [b for b in buf_blocks if b.kind != "page_marker"]
        if not meaningful:
            buf_blocks = []
            buf_len = 0
            return
        char_start = meaningful[0].char_start
        char_end = meaningful[-1].char_end
        raw_slice = doc.full_text[char_start:char_end].strip()
        if not raw_slice:
            buf_blocks = []
            buf_len = 0
            return
        kinds = {b.kind for b in meaningful}
        ctype = _resolve_chunk_type(kinds)
        content = _format_indexed_content(buf_section, raw_slice)
        drafts.append(
            ChunkDraft(
                chunk_index=len(drafts),
                section_path=buf_section,
                chunk_type=ctype,
                page_number=doc.page_for_offset(char_start),
                char_start=char_start,
                char_end=char_end,
                raw_text=raw_slice,
                content=content,
                token_count=estimate_token_count(content),
            )
        )
        buf_blocks = []
        buf_len = 0

    for block in blocks:
        if block.kind == "page_marker":
            continue

        # Never merge across different section paths
        if buf_blocks and block.section_path != buf_section:
            flush_buffer()

        # Heading starts a new section buffer (will attach to following content)
        if block.kind == "heading":
            flush_buffer()
            buf_section = block.section_path
            buf_blocks = [block]
            buf_len = len(block.raw_text)
            continue

        block_len = len(block.raw_text)

        # Oversized table -> split by row boundaries with header re-attached
        if block.kind == "table" and block_len > int(max_chars * 2.0):
            flush_buffer()
            for t_start, t_end, t_text in _split_oversized_table(
                doc.full_text, block, int(max_chars * 1.8)
            ):
                content = _format_indexed_content(block.section_path, t_text)
                drafts.append(
                    ChunkDraft(
                        chunk_index=len(drafts),
                        section_path=block.section_path,
                        chunk_type="table",
                        page_number=doc.page_for_offset(t_start),
                        char_start=t_start,
                        char_end=t_end,
                        raw_text=doc.full_text[t_start:t_end],
                        content=content,
                        token_count=estimate_token_count(content),
                    )
                )
            buf_section = block.section_path
            continue

        # Oversized code block -> keep atomic so code stays runnable & complete
        if block.kind == "code" and block_len > max_chars:
            # Attach pending heading if buffer only holds heading
            if len(buf_blocks) == 1 and buf_blocks[0].kind == "heading":
                buf_blocks.append(block)
                buf_len += block_len + 2
                flush_buffer()
            else:
                flush_buffer()
                buf_section = block.section_path
                buf_blocks = [block]
                buf_len = block_len
                flush_buffer()
            continue

        # Oversized normal text -> split on sentence boundaries with overlap
        if block.kind == "text" and block_len > max_chars:
            flush_buffer()
            for s_start, s_end in _split_oversized_text(
                doc.full_text, block.char_start, block.char_end, max_chars, overlap_chars
            ):
                raw_slice = doc.full_text[s_start:s_end]
                content = _format_indexed_content(block.section_path, raw_slice)
                drafts.append(
                    ChunkDraft(
                        chunk_index=len(drafts),
                        section_path=block.section_path,
                        chunk_type="text",
                        page_number=doc.page_for_offset(s_start),
                        char_start=s_start,
                        char_end=s_end,
                        raw_text=raw_slice,
                        content=content,
                        token_count=estimate_token_count(content),
                    )
                )
            buf_section = block.section_path
            continue

        # Normal packing within same section
        projected = buf_len + (2 if buf_blocks else 0) + block_len
        # Allow slightly larger cap when attaching a table/code right after its section heading
        cap = int(max_chars * 1.45) if block.kind in ("table", "code") else max_chars
        if buf_blocks and projected > cap:
            # Keep heading attached if buffer ONLY contains a heading
            if len(buf_blocks) == 1 and buf_blocks[0].kind == "heading":
                buf_blocks.append(block)
                buf_len = projected
                flush_buffer()
            else:
                flush_buffer()
                buf_section = block.section_path
                buf_blocks = [block]
                buf_len = block_len
        else:
            if not buf_blocks:
                buf_section = block.section_path
            buf_blocks.append(block)
            buf_len = projected

    flush_buffer()

    # Fallback if document had nothing structured
    if not drafts and doc.full_text.strip():
        raw = doc.full_text.strip()
        drafts.append(
            ChunkDraft(
                chunk_index=0,
                section_path="",
                chunk_type="text",
                page_number=1,
                char_start=0,
                char_end=len(doc.full_text),
                raw_text=raw,
                content=raw,
                token_count=estimate_token_count(raw),
            )
        )

    return drafts


def fixed_size_chunk(
    doc: ParsedDocument,
    *,
    chunk_size: int = 500,
    overlap: int = 50,
) -> list[ChunkDraft]:
    """Naive fixed-character sliding window chunker used solely as an ablation baseline."""
    text = doc.full_text
    n = len(text)
    drafts: list[ChunkDraft] = []
    pos = 0
    step = max(1, chunk_size - overlap)
    while pos < n:
        end = min(n, pos + chunk_size)
        raw_slice = text[pos:end].strip()
        if raw_slice:
            drafts.append(
                ChunkDraft(
                    chunk_index=len(drafts),
                    section_path="",
                    chunk_type="text",
                    page_number=doc.page_for_offset(pos),
                    char_start=pos,
                    char_end=end,
                    raw_text=raw_slice,
                    content=raw_slice,
                    token_count=estimate_token_count(raw_slice),
                )
            )
        if end >= n:
            break
        pos += step
    return drafts
