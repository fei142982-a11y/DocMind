from __future__ import annotations

import re
from dataclasses import dataclass

# Matches [1], [2], [1, 2], [1,2,3] style citations
_CITATION_GROUP_RE = re.compile(r"\[(\d+(?:\s*[,，]\s*\d+)*)\]")


@dataclass(slots=True)
class CitationAudit:
    cleaned_answer: str
    cited_indices: list[int]
    invalid_citations_removed: list[int]
    valid_citation_count: int


def verify_citations(answer: str, max_valid_index: int) -> CitationAudit:
    """
    Validate inline [n] citations against retrieved context range [1..max_valid_index].
    - Expands compound markers like [1, 2] into uniform [1][2] for clean frontend pill rendering
    - Strips out-of-range hallucinated citation indices and reports them explicitly
    """
    seen_valid: list[int] = []
    invalid_removed: list[int] = []
    valid_occurrences = 0

    def _replace(match: re.Match[str]) -> str:
        nonlocal valid_occurrences
        raw_nums = [int(x.strip()) for x in re.split(r"[,，]", match.group(1)) if x.strip().isdigit()]
        kept: list[str] = []
        for num in raw_nums:
            if 1 <= num <= max_valid_index:
                valid_occurrences += 1
                if num not in seen_valid:
                    seen_valid.append(num)
                kept.append(f"[{num}]")
            else:
                if num not in invalid_removed:
                    invalid_removed.append(num)
        return "".join(kept)

    cleaned = _CITATION_GROUP_RE.sub(_replace, answer)
    return CitationAudit(
        cleaned_answer=cleaned,
        cited_indices=seen_valid,
        invalid_citations_removed=invalid_removed,
        valid_citation_count=valid_occurrences,
    )
