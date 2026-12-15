from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any, AsyncIterator

from app.config import get_settings
from app.db import ensure_qa_session, get_recent_messages, save_qa_message
from app.rag.citation_verifier import verify_citations
from app.rag.llm_client import get_llm_client
from app.rag.retriever import get_retriever
from app.schemas import ChatResponse, RetrievalMetrics, RetrievalMode, RetrievedChunk, RouteDecision

logger = logging.getLogger(__name__)

_CHITCHAT_PATTERNS = re.compile(
    r"^(你好|您好|hi|hello|hey|嗨|早上好|下午好|晚上好|谢谢|感谢|thanks|thank you|再见|拜拜|你是谁|你能做什么)[!！?？。.\s]*$",
    re.IGNORECASE,
)

_REFUSAL_MARKER = "【知识库未收录】"

_ROUTER_SYSTEM_PROMPT = """你是 DocMind 企业技术知识库的 Agentic 检索路由器。
根据用户当前问题和最近对话历史，输出严格 JSON，决定意图分类与检索改写策略：
1. "chitchat"：纯礼貌问候、闲聊、询问你是谁，无需检索知识库。
2. "single_hop"：单一主题的事实、规范、参数、故障排查或代码查询。将问题结合历史指代消解后改写为清晰、保留全部精确术语/错误码/英文标识符的 `rewritten_query`。
3. "multi_hop"：需要跨多个文档/主题对比、汇总或同时查 2 个以上独立实体/故障/参数的复合问题。拆解为 2-3 条互不重复、各自独立的 `sub_queries`。

严格输出 JSON 格式：
{
  "intent": "chitchat" | "single_hop" | "multi_hop",
  "rewritten_query": "改写后的检索 query（保留全部英文术语、参数名、错误码）",
  "sub_queries": ["子查询1", "子查询2"],
  "reason": "不超过25字的简短路由依据"
}
注意：single_hop 时 sub_queries 为空数组；chitchat 时 rewritten_query 和 sub_queries 均为空。"""

_ANSWER_SYSTEM_PROMPT = """你是 DocMind 智能知识库问答助手，必须严守以下事实忠实与引用溯源规范：
1. **严格基于证据**：只允许依据下方提供的参考片段 `[1]`..`[K]` 回答，严禁编造参考片段中未出现的数字、参数、错误码或制度条款。
2. **强制内联引用**：每一条具体结论、参数值、操作步骤或制度条款末尾必须紧跟对应证据编号，例如 `[1]` 或 `[1][3]`（不要写成 `[1, 3]`，不要捏造不存在的编号）。
3. **诚实拒答**：如果参考片段与用户问题无关，或完全找不到能回答核心问题的依据，必须以 `【知识库未收录】` 开头，明确告知当前知识库中未检索到足够依据，并简短说明最接近的文档主题（如有），切勿胡编。
4. **表达清晰**：优先结论先行，涉及多个参数、对比项或排查步骤时用简明列表或表格呈现，保留原有代码块或命令细节。"""


def _build_context_block(chunks: list[RetrievedChunk]) -> str:
    parts: list[str] = []
    for ch in chunks:
        loc = f"《{ch.document_title}》"
        if ch.section_path:
            loc += f" | 章节: {ch.section_path}"
        if ch.file_type == "pdf":
            loc += f" | 第 {ch.page_number} 页"
        parts.append(f"[{ch.citation_index}] {loc}\n{ch.content}")
    return "\n\n---\n\n".join(parts)


def _should_refuse_before_llm(
    chunks: list[RetrievedChunk], mode: RetrievalMode, min_rerank_score: float
) -> tuple[bool, str]:
    if not chunks:
        return True, "当前知识库中暂无文档分块或未命中任何候选片段。"
    top = chunks[0]
    if mode == "hybrid_rerank" and top.rerank_score is not None:
        if top.rerank_score < min_rerank_score:
            return (
                True,
                f"Cross-Encoder 精排最高相关性仅 {top.rerank_score:.3f}（低于安全拒答阈值 {min_rerank_score:.2f}），判定知识库未收录该问题依据。",
            )
    elif mode == "vector_only" and (top.vector_score or 0.0) < 0.42:
        return True, f"向量余弦相似度最高仅 {(top.vector_score or 0.0):.3f}，未达到最低置信阈值。"
    elif mode == "bm25_only" and (top.bm25_score or 0.0) <= 0.0:
        return True, "BM25 未命中任何有效关键词。"
    return False, ""


async def route_question(
    question: str,
    history: list[dict[str, Any]],
    *,
    enable_agent_router: bool = True,
) -> tuple[RouteDecision, float]:
    t0 = time.perf_counter()
    clean_q = question.strip()

    if not enable_agent_router:
        return (
            RouteDecision(
                intent="single_hop",
                rewritten_query=clean_q,
                sub_queries=[],
                reason="直接检索模式",
            ),
            0.0,
        )

    if _CHITCHAT_PATTERNS.match(clean_q):
        return (
            RouteDecision(
                intent="chitchat",
                rewritten_query="",
                sub_queries=[],
                reason="礼貌问候/闲聊快捷直出",
            ),
            round((time.perf_counter() - t0) * 1000, 2),
        )

    llm = get_llm_client()
    if not llm.is_configured:
        return (
            RouteDecision(
                intent="single_hop",
                rewritten_query=clean_q,
                sub_queries=[],
                reason="未配置 LLM Key，使用原始问题直查",
            ),
            round((time.perf_counter() - t0) * 1000, 2),
        )

    hist_text = ""
    if history:
        lines = [
            f"{'用户' if h['role'] == 'user' else '助手'}: {h['content'][:160]}"
            for h in history[-4:]
        ]
        hist_text = "最近对话历史：\n" + "\n".join(lines) + "\n\n"

    try:
        data = await llm.chat_json(
            system_prompt=_ROUTER_SYSTEM_PROMPT,
            user_prompt=f"{hist_text}用户当前问题：{clean_q}",
            temperature=0.0,
            max_tokens=320,
        )
        intent = data.get("intent", "single_hop")
        if intent not in ("chitchat", "single_hop", "multi_hop"):
            intent = "single_hop"
        rewritten = (data.get("rewritten_query") or clean_q).strip()
        sub_qs = [str(s).strip() for s in (data.get("sub_queries") or []) if str(s).strip()][:3]
        if intent == "multi_hop" and len(sub_qs) < 2:
            intent = "single_hop"
            sub_qs = []
        decision = RouteDecision(
            intent=intent,
            rewritten_query=rewritten if intent != "chitchat" else "",
            sub_queries=sub_qs if intent == "multi_hop" else [],
            reason=str(data.get("reason") or "Agentic 路由决策")[:40],
        )
    except Exception as exc:
        logger.warning("Agent router fallback to single_hop: %s", exc)
        decision = RouteDecision(
            intent="single_hop",
            rewritten_query=clean_q,
            sub_queries=[],
            reason="路由解析回退单跳检索",
        )

    return decision, round((time.perf_counter() - t0) * 1000, 2)


def _sse_event(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def stream_rag_answer(
    *,
    kb_id: str,
    question: str,
    session_id: str | None = None,
    mode: RetrievalMode = "hybrid_rerank",
    top_k: int = 5,
    use_cache: bool = True,
    enable_agent_router: bool = True,
) -> AsyncIterator[str]:
    """Full SSE Agentic RAG pipeline: route -> retrieve/rerank -> refusal gate -> stream -> citation verify."""
    t_total = time.perf_counter()
    settings = get_settings()
    llm = get_llm_client()
    retriever = get_retriever()

    sid = await asyncio.to_thread(ensure_qa_session, kb_id, session_id, question)
    history = await asyncio.to_thread(get_recent_messages, sid, 6)
    await asyncio.to_thread(save_qa_message, session_id=sid, kb_id=kb_id, role="user", content=question)

    yield _sse_event("session", {"session_id": sid})

    # 1. Agentic Route & Query Rewrite
    route, route_ms = await route_question(
        question, history, enable_agent_router=enable_agent_router
    )
    yield _sse_event(
        "route",
        {
            "route": route.model_dump(),
            "route_ms": route_ms,
        },
    )

    # Chitchat fast path
    if route.intent == "chitchat":
        chunks: list[RetrievedChunk] = []
        ret_metrics = RetrievalMetrics(mode=mode)
        yield _sse_event(
            "retrieval",
            {"citations": [], "metrics": ret_metrics.model_dump()},
        )
        t_gen = time.perf_counter()
        full_answer = ""
        if llm.is_configured:
            async for delta in llm.chat_stream(
                messages=[
                    {
                        "role": "system",
                        "content": "你是 DocMind 智能知识库助手。请简短自然地回应用户问候，并提醒用户可以直接针对当前知识库提问技术规范、故障排查或参数细节。",
                    },
                    {"role": "user", "content": question},
                ],
                temperature=0.3,
                max_tokens=220,
            ):
                full_answer += delta
                yield _sse_event("token", {"delta": delta})
        else:
            full_answer = "你好！我是 DocMind 混合检索知识库助手。请在左侧选择知识库后直接提问，我会附带原文引用高亮为你解答。"
            yield _sse_event("token", {"delta": full_answer})

        gen_ms = round((time.perf_counter() - t_gen) * 1000, 2)
        metrics_payload = {
            "route_ms": route_ms,
            "generation_ms": gen_ms,
            "total_ms": round((time.perf_counter() - t_total) * 1000, 2),
            **ret_metrics.model_dump(),
        }
        msg_id = await asyncio.to_thread(
            save_qa_message,
            session_id=sid,
            kb_id=kb_id,
            role="assistant",
            content=full_answer,
            route_info=route.model_dump(),
            citations=[],
            metrics=metrics_payload,
            refused=False,
        )
        yield _sse_event(
            "citations_verified",
            {
                "message_id": msg_id,
                "answer": full_answer,
                "cited_indices": [],
                "invalid_citations_removed": [],
                "refused": False,
                "metrics": metrics_payload,
            },
        )
        yield _sse_event("done", {"session_id": sid, "message_id": msg_id})
        return

    # 2. Hybrid Retrieval + Cross-Encoder Rerank
    if route.intent == "multi_hop" and len(route.sub_queries) >= 2:
        chunks, ret_metrics = await asyncio.to_thread(
            retriever.retrieve_multi_query,
            kb_id=kb_id,
            original_question=question,
            sub_queries=route.sub_queries,
            mode=mode,
            top_k=top_k,
            use_cache=use_cache,
        )
    else:
        search_q = route.rewritten_query or question
        chunks, ret_metrics = await asyncio.to_thread(
            retriever.retrieve,
            kb_id=kb_id,
            query=search_q,
            mode=mode,
            top_k=top_k,
            use_cache=use_cache,
        )

    yield _sse_event(
        "retrieval",
        {
            "citations": [c.model_dump() for c in chunks],
            "metrics": ret_metrics.model_dump(),
        },
    )

    # 3. Pre-Generation Refusal Gate (Anti-Hallucination)
    refuse_now, refuse_reason = _should_refuse_before_llm(
        chunks, mode, settings.rerank_min_score
    )
    if refuse_now:
        refusal_text = (
            f"{_REFUSAL_MARKER} 当前知识库中未检索到能够直接回答该问题的可靠依据。\n\n"
            f"- 拒答原因：{refuse_reason}\n"
            "- 建议：请确认问题是否属于当前知识库覆盖范围，或上传相关文档后再试。"
        )
        yield _sse_event("token", {"delta": refusal_text})
        metrics_payload = {
            "route_ms": route_ms,
            "generation_ms": 0.0,
            "total_ms": round((time.perf_counter() - t_total) * 1000, 2),
            "refusal_reason": refuse_reason,
            **ret_metrics.model_dump(),
        }
        msg_id = await asyncio.to_thread(
            save_qa_message,
            session_id=sid,
            kb_id=kb_id,
            role="assistant",
            content=refusal_text,
            route_info=route.model_dump(),
            citations=[c.model_dump() for c in chunks],
            metrics=metrics_payload,
            refused=True,
        )
        yield _sse_event(
            "citations_verified",
            {
                "message_id": msg_id,
                "answer": refusal_text,
                "cited_indices": [],
                "invalid_citations_removed": [],
                "refused": True,
                "metrics": metrics_payload,
            },
        )
        yield _sse_event("done", {"session_id": sid, "message_id": msg_id})
        return

    # 4. Grounded Generation with Strict Citation Prompt
    context_text = _build_context_block(chunks)
    messages: list[dict[str, str]] = [{"role": "system", "content": _ANSWER_SYSTEM_PROMPT}]
    for h in history[-4:]:
        messages.append({"role": h["role"], "content": h["content"][:500]})
    messages.append(
        {
            "role": "user",
            "content": (
                f"以下是从知识库检索并精排后的参考证据片段（编号 [1]~[{len(chunks)}]）：\n\n"
                f"{context_text}\n\n"
                f"请严格依据上述证据回答用户问题，并在每条结论后标注对应引用编号（如 [1]）：\n"
                f"用户问题：{question}"
            ),
        }
    )

    t_gen = time.perf_counter()
    raw_answer = ""
    ttft_ms: float | None = None
    if llm.is_configured:
        async for delta in llm.chat_stream(messages=messages):
            if ttft_ms is None:
                ttft_ms = round((time.perf_counter() - t_total) * 1000, 2)
            raw_answer += delta
            yield _sse_event("token", {"delta": delta})
    else:
        raw_answer = (
            "当前未配置 LLM_API_KEY，以下展示已召回的最高相关证据摘要 [1]：\n\n"
            + chunks[0].snippet
        )
        yield _sse_event("token", {"delta": raw_answer})

    gen_ms = round((time.perf_counter() - t_gen) * 1000, 2)

    # 5. Post-Generation Citation Verification & Refusal Detection
    audit = verify_citations(raw_answer, len(chunks))
    refused = _REFUSAL_MARKER in audit.cleaned_answer
    metrics_payload = {
        "route_ms": route_ms,
        "generation_ms": gen_ms,
        "ttft_ms": ttft_ms,
        "total_ms": round((time.perf_counter() - t_total) * 1000, 2),
        "valid_citation_count": audit.valid_citation_count,
        "invalid_citations_removed": audit.invalid_citations_removed,
        **ret_metrics.model_dump(),
    }

    msg_id = await asyncio.to_thread(
        save_qa_message,
        session_id=sid,
        kb_id=kb_id,
        role="assistant",
        content=audit.cleaned_answer,
        route_info=route.model_dump(),
        citations=[c.model_dump() for c in chunks],
        metrics=metrics_payload,
        refused=refused,
    )

    yield _sse_event(
        "citations_verified",
        {
            "message_id": msg_id,
            "answer": audit.cleaned_answer,
            "cited_indices": audit.cited_indices,
            "invalid_citations_removed": audit.invalid_citations_removed,
            "refused": refused,
            "metrics": metrics_payload,
        },
    )
    yield _sse_event("done", {"session_id": sid, "message_id": msg_id})


async def answer_rag_sync(
    *,
    kb_id: str,
    question: str,
    session_id: str | None = None,
    mode: RetrievalMode = "hybrid_rerank",
    top_k: int = 5,
    use_cache: bool = True,
    enable_agent_router: bool = True,
    persist: bool = True,
) -> ChatResponse:
    """Synchronous JSON RAG entry point for evaluation and programmatic API clients."""
    t_total = time.perf_counter()
    settings = get_settings()
    llm = get_llm_client()
    retriever = get_retriever()

    if persist:
        sid = await asyncio.to_thread(ensure_qa_session, kb_id, session_id, question)
        history = await asyncio.to_thread(get_recent_messages, sid, 6)
        await asyncio.to_thread(save_qa_message, session_id=sid, kb_id=kb_id, role="user", content=question)
    else:
        sid = session_id or "eval-ephemeral"
        history = []

    route, route_ms = await route_question(
        question, history, enable_agent_router=enable_agent_router
    )

    if route.intent == "chitchat":
        answer_text = "你好！我是 DocMind 混合检索知识库助手，欢迎直接向我提问知识库内的技术规范或故障排障问题。"
        if llm.is_configured:
            answer_text, _ = await llm.chat_complete(
                messages=[
                    {"role": "system", "content": "你是 DocMind 智能知识库助手，请简短礼貌回应。"},
                    {"role": "user", "content": question},
                ],
                temperature=0.2,
                max_tokens=160,
            )
        metrics_payload = {
            "route_ms": route_ms,
            "total_ms": round((time.perf_counter() - t_total) * 1000, 2),
        }
        msg_id = (
            await asyncio.to_thread(
                save_qa_message,
                session_id=sid,
                kb_id=kb_id,
                role="assistant",
                content=answer_text,
                route_info=route.model_dump(),
                citations=[],
                metrics=metrics_payload,
                refused=False,
            )
            if persist
            else "eval-msg"
        )
        return ChatResponse(
            session_id=sid,
            message_id=msg_id,
            answer=answer_text,
            refused=False,
            route=route,
            citations=[],
            cited_indices=[],
            metrics=metrics_payload,
        )

    if route.intent == "multi_hop" and len(route.sub_queries) >= 2:
        chunks, ret_metrics = await asyncio.to_thread(
            retriever.retrieve_multi_query,
            kb_id=kb_id,
            original_question=question,
            sub_queries=route.sub_queries,
            mode=mode,
            top_k=top_k,
            use_cache=use_cache,
        )
    else:
        search_q = route.rewritten_query or question
        chunks, ret_metrics = await asyncio.to_thread(
            retriever.retrieve,
            kb_id=kb_id,
            query=search_q,
            mode=mode,
            top_k=top_k,
            use_cache=use_cache,
        )

    refuse_now, refuse_reason = _should_refuse_before_llm(
        chunks, mode, settings.rerank_min_score
    )
    if refuse_now:
        refusal_text = f"{_REFUSAL_MARKER} 当前知识库中未检索到足够依据。原因：{refuse_reason}"
        metrics_payload = {
            "route_ms": route_ms,
            "total_ms": round((time.perf_counter() - t_total) * 1000, 2),
            "refusal_reason": refuse_reason,
            **ret_metrics.model_dump(),
        }
        msg_id = (
            await asyncio.to_thread(
                save_qa_message,
                session_id=sid,
                kb_id=kb_id,
                role="assistant",
                content=refusal_text,
                route_info=route.model_dump(),
                citations=[c.model_dump() for c in chunks],
                metrics=metrics_payload,
                refused=True,
            )
            if persist
            else "eval-msg"
        )
        return ChatResponse(
            session_id=sid,
            message_id=msg_id,
            answer=refusal_text,
            refused=True,
            route=route,
            citations=chunks,
            cited_indices=[],
            metrics=metrics_payload,
        )

    context_text = _build_context_block(chunks)
    t_gen = time.perf_counter()
    raw_answer, usage = await llm.chat_complete(
        messages=[
            {"role": "system", "content": _ANSWER_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    f"参考证据片段（[1]~[{len(chunks)}]）：\n\n{context_text}\n\n"
                    f"请严格依据上述证据回答，每条结论附带 [n] 引用：\n{question}"
                ),
            },
        ]
    )
    gen_ms = round((time.perf_counter() - t_gen) * 1000, 2)
    audit = verify_citations(raw_answer, len(chunks))
    refused = _REFUSAL_MARKER in audit.cleaned_answer
    metrics_payload = {
        "route_ms": route_ms,
        "generation_ms": gen_ms,
        "total_ms": round((time.perf_counter() - t_total) * 1000, 2),
        **usage,
        **ret_metrics.model_dump(),
    }
    msg_id = (
        await asyncio.to_thread(
            save_qa_message,
            session_id=sid,
            kb_id=kb_id,
            role="assistant",
            content=audit.cleaned_answer,
            route_info=route.model_dump(),
            citations=[c.model_dump() for c in chunks],
            metrics=metrics_payload,
            refused=refused,
        )
        if persist
        else "eval-msg"
    )
    return ChatResponse(
        session_id=sid,
        message_id=msg_id,
        answer=audit.cleaned_answer,
        refused=refused,
        route=route,
        citations=chunks,
        cited_indices=audit.cited_indices,
        invalid_citations_removed=audit.invalid_citations_removed,
        metrics=metrics_payload,
    )
