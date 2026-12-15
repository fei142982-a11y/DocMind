from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
import uuid
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from app.db import (  # noqa: E402
    close_pool,
    create_knowledge_base,
    delete_knowledge_base,
    get_knowledge_base,
    init_pool,
)
from app.ingestion.pipeline import ingest_bytes_sync  # noqa: E402
from app.rag.agent import answer_rag_sync  # noqa: E402
from app.rag.llm_client import get_llm_client  # noqa: E402
from app.rag.models import warmup_models  # noqa: E402
from app.rag.retriever import get_retriever  # noqa: E402
from app.schemas import RetrievalMode, RetrievedChunk  # noqa: E402

CORPUS_DIR = ROOT / "data" / "corpus"
EVAL_DIR = Path(__file__).resolve().parent
RESULTS_DIR = EVAL_DIR / "results"


def _chunk_matches_strict(chunk: RetrievedChunk, expected_files: list[str], expected_keywords: list[str]) -> bool:
    if expected_files and chunk.filename not in expected_files:
        return False
    if not expected_keywords:
        return True
    haystack = chunk.content.lower()
    hits = sum(1 for kw in expected_keywords if kw.lower() in haystack)
    # Require >= 50% of expected keywords in the chunk (or all if <= 2)
    threshold = len(expected_keywords) if len(expected_keywords) <= 2 else max(2, (len(expected_keywords) + 1) // 2)
    return hits >= threshold


def _topk_covers_question(
    chunks: list[RetrievedChunk], expected_files: list[str], expected_keywords: list[str]
) -> tuple[bool, bool, float]:
    """
    Returns (strict_evidence_hit_at_k, doc_recall_hit_at_k, mrr_reciprocal_rank).
    - For single-doc questions: strict hit if retrieved chunks from expected file cover required keywords.
    - For multi-hop questions (2+ expected files): doc_recall requires hitting all expected files,
      strict_evidence requires covering required keywords across the expected files.
    """
    if not expected_files:
        return False, False, 0.0

    files_in_topk = {c.filename for c in chunks}
    doc_hit = all(f in files_in_topk for f in expected_files)

    # Combined text from expected files in Top-K
    relevant_chunks = [c for c in chunks if c.filename in expected_files]
    combined = "\n".join(c.content for c in relevant_chunks).lower()
    kw_hits = sum(1 for kw in expected_keywords if kw.lower() in combined)
    need_kw = len(expected_keywords) if len(expected_keywords) <= 2 else max(2, int(len(expected_keywords) * 0.75))
    strict_hit = doc_hit and (kw_hits >= need_kw)

    # MRR: first rank containing an expected file with at least one expected keyword
    rr = 0.0
    for rank, ch in enumerate(chunks, start=1):
        if ch.filename in expected_files:
            low = ch.content.lower()
            if not expected_keywords or any(kw.lower() in low for kw in expected_keywords):
                rr = 1.0 / rank
                break

    return strict_hit, doc_hit, rr


def evaluate_retrieval_config(
    *,
    label: str,
    kb_id: str,
    mode: RetrievalMode,
    items: list[dict[str, Any]],
    top_k: int = 5,
) -> dict[str, Any]:
    retriever = get_retriever()
    answerable = [q for q in items if not q["unanswerable"]]
    unanswerable = [q for q in items if q["unanswerable"]]

    strict_hits = 0
    doc_hits = 0
    mrr_sum = 0.0
    latencies: list[float] = []
    by_cat: dict[str, dict[str, int]] = defaultdict(lambda: {"total": 0, "strict": 0, "doc": 0})
    ans_top_scores: list[float] = []
    unans_top_scores: list[float] = []
    misses: list[dict[str, Any]] = []

    for q in answerable:
        t0 = time.perf_counter()
        chunks, _m = retriever.retrieve(
            kb_id=kb_id,
            query=q["question"],
            mode=mode,
            top_k=top_k,
            use_cache=False,
        )
        lat_ms = (time.perf_counter() - t0) * 1000
        latencies.append(lat_ms)

        if chunks:
            ans_top_scores.append(chunks[0].final_score)

        strict_hit, doc_hit, rr = _topk_covers_question(
            chunks, q["expected_files"], q["expected_keywords"]
        )
        cat = q["category"]
        by_cat[cat]["total"] += 1
        if strict_hit:
            strict_hits += 1
            by_cat[cat]["strict"] += 1
        else:
            misses.append(
                {
                    "id": q["id"],
                    "category": cat,
                    "question": q["question"],
                    "expected_files": q["expected_files"],
                    "got_files": [c.filename for c in chunks],
                    "top_score": chunks[0].final_score if chunks else 0.0,
                }
            )
        if doc_hit:
            doc_hits += 1
            by_cat[cat]["doc"] += 1
        mrr_sum += rr

    for q in unanswerable:
        chunks, _m = retriever.retrieve(
            kb_id=kb_id,
            query=q["question"],
            mode=mode,
            top_k=top_k,
            use_cache=False,
        )
        if chunks:
            unans_top_scores.append(chunks[0].final_score)

    n = max(1, len(answerable))
    cat_summary = {
        cat: {
            "total": v["total"],
            "strict_recall_at_5": round(v["strict"] / max(1, v["total"]) * 100, 2),
            "doc_recall_at_5": round(v["doc"] / max(1, v["total"]) * 100, 2),
        }
        for cat, v in by_cat.items()
    }
    return {
        "label": label,
        "mode": mode,
        "answerable_count": len(answerable),
        "strict_recall_at_5": round(strict_hits / n * 100, 2),
        "strict_hits": strict_hits,
        "doc_recall_at_5": round(doc_hits / n * 100, 2),
        "doc_hits": doc_hits,
        "mrr_at_5": round(mrr_sum / n, 4),
        "avg_latency_ms": round(sum(latencies) / max(1, len(latencies)), 2),
        "avg_answerable_top1_score": round(sum(ans_top_scores) / max(1, len(ans_top_scores)), 4),
        "avg_unanswerable_top1_score": round(sum(unans_top_scores) / max(1, len(unans_top_scores)), 4),
        "by_category": cat_summary,
        "sample_misses": misses[:10],
    }


async def judge_answer_llm(
    question: str,
    reference_answer: str,
    model_answer: str,
    context_snippets: list[str],
) -> tuple[float, float, str]:
    llm = get_llm_client()
    prompt = f"""你是严谨的 RAG 评测裁判（LLM-as-a-Judge）。请严格评估模型回答的两个维度（0.0 到 1.0）：
1. faithfulness（忠实度）：回答中的事实、数值、命令、条款是否全部有据可依于「检索证据片段」，不存在凭空捏造的幻觉。1.0=完全忠实；0.5=部分超出证据；0.0=严重幻觉。
2. correctness（正确性）：对照「标准参考答案」，核心要点覆盖是否准确完整。1.0=完整准确；0.5=漏掉关键点；0.0=错误或答非所问。

输出严格 JSON：
{{"faithfulness": 0.95, "correctness": 0.90, "reason": "一句话简评"}}

问题：{question}
标准参考答案：{reference_answer}
检索证据片段：
{chr(10).join(f"[{i+1}] {s[:500]}" for i, s in enumerate(context_snippets))}
模型实际回答：
{model_answer}
"""
    try:
        res = await llm.chat_json(
            system_prompt="你是客观严谨的 RAG 质量评审模型，只输出合法 JSON。",
            user_prompt=prompt,
            temperature=0.0,
            max_tokens=200,
        )
        f_score = max(0.0, min(1.0, float(res.get("faithfulness", 0.0))))
        c_score = max(0.0, min(1.0, float(res.get("correctness", 0.0))))
        return f_score, c_score, str(res.get("reason", ""))
    except Exception as exc:
        return 0.0, 0.0, f"judge_err: {exc}"


async def evaluate_e2e_agentic(
    kb_id: str,
    items: list[dict[str, Any]],
    concurrency: int = 4,
) -> dict[str, Any]:
    sem = asyncio.Semaphore(concurrency)
    results: list[dict[str, Any]] = []

    async def _run_one(item: dict[str, Any]) -> dict[str, Any]:
        async with sem:
            resp = await answer_rag_sync(
                kb_id=kb_id,
                question=item["question"],
                mode="hybrid_rerank",
                top_k=5,
                use_cache=False,
                enable_agent_router=True,
                persist=False,
            )
            record: dict[str, Any] = {
                "id": item["id"],
                "category": item["category"],
                "unanswerable": item["unanswerable"],
                "question": item["question"],
                "intent": resp.route.intent,
                "refused": resp.refused,
                "cited_indices": resp.cited_indices,
                "invalid_citations_removed": resp.invalid_citations_removed,
                "top1_rerank": resp.citations[0].rerank_score if resp.citations else 0.0,
                "total_ms": resp.metrics.get("total_ms", 0.0),
            }
            if not item["unanswerable"] and not resp.refused:
                f_sc, c_sc, reason = await judge_answer_llm(
                    item["question"],
                    item["reference_answer"],
                    resp.answer,
                    [c.content for c in resp.citations],
                )
                record["faithfulness"] = f_sc
                record["correctness"] = c_sc
                record["judge_reason"] = reason
                # Also check strict evidence recall after Agentic query rewrite/multi-hop!
                s_hit, d_hit, _rr = _topk_covers_question(
                    resp.citations, item["expected_files"], item["expected_keywords"]
                )
                record["agentic_strict_hit"] = s_hit
                record["agentic_doc_hit"] = d_hit
            elif not item["unanswerable"] and resp.refused:
                record["faithfulness"] = 1.0
                record["correctness"] = 0.0
                record["agentic_strict_hit"] = False
                record["agentic_doc_hit"] = False
            return record

    tasks = [_run_one(it) for it in items]
    for fut in asyncio.as_completed(tasks):
        rec = await fut
        results.append(rec)
        if len(results) % 10 == 0 or len(results) == len(items):
            print(f"  [E2E Progress] {len(results)}/{len(items)} completed...")

    results.sort(key=lambda r: r["id"])

    ans_recs = [r for r in results if not r["unanswerable"]]
    unans_recs = [r for r in results if r["unanswerable"]]

    refusal_correct = sum(1 for r in unans_recs if r["refused"])
    false_refusals = sum(1 for r in ans_recs if r["refused"])
    answered_non_refused = [r for r in ans_recs if not r["refused"]]
    grounded_citations = sum(
        1 for r in answered_non_refused
        if len(r["cited_indices"]) > 0 and len(r["invalid_citations_removed"]) == 0
    )
    faith_vals = [r["faithfulness"] for r in answered_non_refused if "faithfulness" in r]
    corr_vals = [r["correctness"] for r in ans_recs if "correctness" in r]
    agentic_strict_hits = sum(1 for r in ans_recs if r.get("agentic_strict_hit"))
    multi_hop_recs = [r for r in ans_recs if r["category"] == "multi_hop"]
    multi_hop_decomposed = sum(1 for r in multi_hop_recs if r["intent"] == "multi_hop")
    multi_hop_strict = sum(1 for r in multi_hop_recs if r.get("agentic_strict_hit"))

    return {
        "total_evaluated": len(results),
        "answerable_evaluated": len(ans_recs),
        "unanswerable_evaluated": len(unans_recs),
        "agentic_strict_recall_at_5": round(agentic_strict_hits / max(1, len(ans_recs)) * 100, 2),
        "multi_hop_decomposed_rate": round(multi_hop_decomposed / max(1, len(multi_hop_recs)) * 100, 2),
        "multi_hop_agentic_recall_at_5": round(multi_hop_strict / max(1, len(multi_hop_recs)) * 100, 2),
        "unanswerable_refusal_accuracy": round(refusal_correct / max(1, len(unans_recs)) * 100, 2),
        "unanswerable_refused_count": refusal_correct,
        "false_refusal_rate": round(false_refusals / max(1, len(ans_recs)) * 100, 2),
        "false_refusal_count": false_refusals,
        "citation_grounding_rate": round(grounded_citations / max(1, len(answered_non_refused)) * 100, 2),
        "avg_faithfulness": round(sum(faith_vals) / max(1, len(faith_vals)), 4),
        "avg_correctness": round(sum(corr_vals) / max(1, len(corr_vals)), 4),
        "avg_e2e_latency_ms": round(sum(r["total_ms"] for r in results) / max(1, len(results)), 1),
        "details": results,
    }


def write_markdown_report(ablation: list[dict[str, Any]], e2e: dict[str, Any] | None) -> Path:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    md_path = RESULTS_DIR / "latest_eval.md"
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    lines = [
        "# DocMind 100 题 RAG 消融与端到端评测报告",
        "",
        f"- 评测时间：{now}",
        "- 评测语料：12 篇企业级研发文档（10 篇含代码块与多列表格的 Markdown 规范 + 2 篇多页中文 PDF 制度）",
        "- 评测集规模：100 题（20 题精确错误码/术语 + 20 题表格/代码参数 + 25 题语义改写 + 20 题跨文档多跳 + 15 题知识库外拒答陷阱）",
        "- 模型底座：`BAAI/bge-small-zh-v1.5`（512d）+ `BAAI/bge-reranker-base`（Cross-Encoder）+ `deepseek-chat`",
        "",
        "## 一、检索与分块 5 组消融对比（85 道库内题 Top-5 严格证据命中率）",
        "",
        "| 评测配置 | 严格证据 Recall@5 | 文档 Recall@5 | MRR@5 | 精确术语 Recall@5 | 表格/代码 Recall@5 | 语义改写 Recall@5 | 跨文档多跳 Recall@5 | 平均检索耗时 |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]

    for row in ablation:
        bc = row["by_category"]
        lines.append(
            f"| {row['label']} | **{row['strict_recall_at_5']}%** ({row['strict_hits']}/{row['answerable_count']}) "
            f"| {row['doc_recall_at_5']}% | {row['mrr_at_5']:.4f} "
            f"| {bc.get('exact_term', {}).get('strict_recall_at_5', 0)}% "
            f"| {bc.get('table_and_code', {}).get('strict_recall_at_5', 0)}% "
            f"| {bc.get('semantic_paraphrase', {}).get('strict_recall_at_5', 0)}% "
            f"| {bc.get('multi_hop', {}).get('strict_recall_at_5', 0)}% "
            f"| {row['avg_latency_ms']:.1f} ms |"
        )

    if len(ablation) >= 2:
        base = ablation[0]
        best = ablation[-1]
        delta_strict = round(best["strict_recall_at_5"] - base["strict_recall_at_5"], 2)
        delta_mrr = round(best["mrr_at_5"] - base["mrr_at_5"], 4)
        lines.extend(
            [
                "",
                "### 关键检索消融结论",
                f"- 相比朴素「固定 500 字符切分 + 纯向量」基线，完整「结构感知分块 + Hybrid RRF + Cross-Encoder Rerank」将 85 题严格证据 **Recall@5 由 {base['strict_recall_at_5']}% 提升至 {best['strict_recall_at_5']}%（+{delta_strict} 个百分点）**，**MRR@5 由 {base['mrr_at_5']:.4f} 提升至 {best['mrr_at_5']:.4f}（+{delta_mrr:.4f}）**。",
                f"- 在「精排置信度区分度」上，Cross-Encoder 对 85 道可回答题 Top-1 均分为 **{best['avg_answerable_top1_score']:.4f}**，而对 15 道知识库外不可回答题 Top-1 均分仅 **{best['avg_unanswerable_top1_score']:.4f}**，为低分防幻觉拒答门控提供了清晰边界。",
            ]
        )

    if e2e:
        lines.extend(
            [
                "",
                "## 二、Agentic 路由 + 幻觉治理端到端评测（含 LLM-as-a-Judge）",
                "",
                "| 评测指标 | 实测结果 | 说明 |",
                "| :--- | :---: | :--- |",
                f"| Agentic 路由后整体严格证据 Recall@5 | **{e2e['agentic_strict_recall_at_5']}%** | 开启 Query Rewrite + 多跳子查询拆解后的最终 Top-5 严格证据召回率 |",
                f"| 跨文档多跳题严格 Recall@5 | **{e2e['multi_hop_agentic_recall_at_5']}%** | 多跳自动拆解触发率 {e2e['multi_hop_decomposed_rate']}% |",
                f"| LLM-as-a-Judge 忠实度（Faithfulness） | **{e2e['avg_faithfulness']:.4f}** | 回答论据严格忠实于召回片段、无凭空编造 |",
                f"| LLM-as-a-Judge 回答正确率（Correctness） | **{e2e['avg_correctness']:.4f}** | 对照人工黄金参考答案的要点准确度 |",
                f"| 有效引用绑定率（Citation Grounding） | **{e2e['citation_grounding_rate']}%** | 含合法 `[n]` 内联引用且零越界幻觉编号 |",
                f"| 知识库外不可回答拒答准确率 | **{e2e['unanswerable_refusal_accuracy']}%** ({e2e['unanswerable_refused_count']}/{e2e['unanswerable_evaluated']}) | 15 道库外陷阱题正确拒答率 |",
                f"| 库内题误拒率（False Refusal） | **{e2e['false_refusal_rate']}%** ({e2e['false_refusal_count']}/{e2e['answerable_evaluated']}) | 库内可回答题被误拒的比例 |",
                f"| 端到端平均总耗时 | **{e2e['avg_e2e_latency_ms']:.0f} ms** | 含 Agentic 路由 + 混合精排 + LLM 生成 + 引用核验 |",
            ]
        )

    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return md_path


def main() -> None:
    parser = argparse.ArgumentParser(description="DocMind 100-question RAG Ablation & E2E Evaluator")
    parser.add_argument("--skip-e2e", action="store_true", help="Run only 5-way retrieval ablation without LLM calls")
    parser.add_argument("--e2e-limit", type=int, default=100, help="Number of questions to run through full E2E LLM pipeline")
    parser.add_argument("--concurrency", type=int, default=5, help="Async concurrency for E2E LLM evaluation")
    args = parser.parse_args()

    benchmark_path = EVAL_DIR / "benchmark.json"
    items = json.loads(benchmark_path.read_text(encoding="utf-8"))
    print(f"[INFO] Loaded {len(items)} benchmark questions.")

    init_pool()
    warmup_models()

    fixed_kb_id: str | None = None
    try:
        main_kb = get_knowledge_base("nebula-engineering")
        if not main_kb:
            raise RuntimeError("Primary KB 'nebula-engineering' not found. Run data/seed_corpus.py first.")
        main_kb_id = main_kb["id"]

        # Create temporary naive Fixed-Size (500 chars) KB for real chunking ablation!
        tmp_slug = f"eval-fixed-baseline-{uuid.uuid4().hex[:6]}"
        fixed_kb = create_knowledge_base(slug=tmp_slug, name="Baseline Fixed-500 Eval KB")
        fixed_kb_id = fixed_kb["id"]
        corpus_files = sorted(
            p for p in CORPUS_DIR.iterdir()
            if p.is_file() and p.suffix.lower() in {".md", ".pdf", ".txt"}
        )
        print(f"[INFO] Ingesting {len(corpus_files)} docs into temporary Fixed-500 baseline KB...")
        for fp in corpus_files:
            ingest_bytes_sync(fixed_kb_id, fp.name, fp.read_bytes(), chunking_strategy="fixed_size")

        configs: list[tuple[str, str, RetrievalMode]] = [
            ("Baseline: 固定字符切分 + 纯向量", fixed_kb_id, "vector_only"),
            ("结构感知分块 + 纯向量 (pgvector)", main_kb_id, "vector_only"),
            ("结构感知分块 + 纯 BM25", main_kb_id, "bm25_only"),
            ("结构感知分块 + Hybrid RRF", main_kb_id, "hybrid_rrf"),
            ("DocMind: 结构分块 + Hybrid RRF + Rerank", main_kb_id, "hybrid_rerank"),
        ]

        ablation_results: list[dict[str, Any]] = []
        for label, kb_id, mode in configs:
            print(f"[EVAL] Running retrieval ablation: {label} ...")
            res = evaluate_retrieval_config(label=label, kb_id=kb_id, mode=mode, items=items)
            ablation_results.append(res)
            print(
                f"       -> Strict Recall@5={res['strict_recall_at_5']}% | "
                f"Doc Recall@5={res['doc_recall_at_5']}% | MRR@5={res['mrr_at_5']} | "
                f"Avg={res['avg_latency_ms']}ms"
            )

        e2e_results: dict[str, Any] | None = None
        if not args.skip_e2e:
            subset = items[: args.e2e_limit] if args.e2e_limit < len(items) else items
            print(f"[EVAL] Running full Agentic RAG E2E + LLM-as-a-Judge on {len(subset)} questions (concurrency={args.concurrency})...")
            e2e_results = asyncio.run(
                evaluate_e2e_agentic(main_kb_id, subset, concurrency=args.concurrency)
            )
            print(
                f"       -> Agentic Recall@5={e2e_results['agentic_strict_recall_at_5']}% | "
                f"Faithfulness={e2e_results['avg_faithfulness']} | "
                f"Correctness={e2e_results['avg_correctness']} | "
                f"Refusal Acc={e2e_results['unanswerable_refusal_accuracy']}%"
            )

        RESULTS_DIR.mkdir(parents=True, exist_ok=True)
        json_path = RESULTS_DIR / "latest_eval.json"
        json_path.write_text(
            json.dumps({"ablation": ablation_results, "e2e": e2e_results}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        md_path = write_markdown_report(ablation_results, e2e_results)
        print(f"[DONE] Saved evaluation report to {md_path}")
    finally:
        if fixed_kb_id:
            delete_knowledge_base(fixed_kb_id)
        close_pool()


if __name__ == "__main__":
    main()
