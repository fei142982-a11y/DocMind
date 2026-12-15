import React, { useCallback, useEffect, useRef, useState } from 'react'
import {
  AlertTriangle,
  Bot,
  Cpu,
  GitBranch,
  Loader2,
  MessageSquarePlus,
  Send,
  ShieldCheck,
  Sparkles,
  Square,
  User,
  Zap,
} from 'lucide-react'
import { api } from './api'
import { MarkdownWithCitations } from './components/MarkdownWithCitations'
import { Sidebar } from './components/Sidebar'
import { SourceInspector } from './components/SourceInspector'
import type {
  ChatTurn,
  DocumentContent,
  DocumentItem,
  HealthStatus,
  IngestionJob,
  KnowledgeBase,
  RetrievalMode,
  RetrievedChunk,
} from './types'

const MODE_OPTIONS: { value: RetrievalMode; label: string }[] = [
  { value: 'hybrid_rerank', label: '混合 + Rerank' },
  { value: 'hybrid_rrf', label: '混合 RRF' },
  { value: 'vector_only', label: '仅向量' },
  { value: 'bm25_only', label: '仅 BM25' },
]

const SAMPLE_QUESTIONS = [
  {
    tag: '结构表格 + 参数',
    text: 'pgvector 的 HNSW 索引参数 m、ef_construction 和 ef_search 在生产环境分别推荐怎么配？',
  },
  {
    tag: 'BM25 精确错误码',
    text: '网关报 ERR_GW_4291 错误码是什么原因，排查和放宽限流的步骤是什么？',
  },
  {
    tag: '多跳跨文档综合',
    text: '对比 Redis 缓存击穿治理方案和 PostgreSQL 连接池耗尽故障复盘里的紧急止血措施',
  },
  {
    tag: 'PDF 规范 + 拒答测试',
    text: 'NebulaCloud 生产环境发版审批需要哪几级签字？',
  },
]

export default function App() {
  const [health, setHealth] = useState<HealthStatus | null>(null)
  const [kbs, setKbs] = useState<KnowledgeBase[]>([])
  const [activeKb, setActiveKb] = useState<KnowledgeBase | null>(null)
  const [documents, setDocuments] = useState<DocumentItem[]>([])
  const [jobs, setJobs] = useState<IngestionJob[]>([])

  const [mode, setMode] = useState<RetrievalMode>('hybrid_rerank')
  const [useCache, setUseCache] = useState(true)
  const [enableAgentRouter, setEnableAgentRouter] = useState(true)

  const [sessionId, setSessionId] = useState<string | null>(null)
  const [turns, setTurns] = useState<ChatTurn[]>([])
  const [input, setInput] = useState('')
  const [sending, setSending] = useState(false)

  // Right inspector state
  const [inspectorTab, setInspectorTab] = useState<'citations' | 'viewer'>('citations')
  const [activeCitations, setActiveCitations] = useState<RetrievedChunk[]>([])
  const [activeCitedIndices, setActiveCitedIndices] = useState<number[]>([])
  const [activeCitation, setActiveCitation] = useState<RetrievedChunk | null>(null)
  const [docContent, setDocContent] = useState<DocumentContent | null>(null)
  const [loadingDoc, setLoadingDoc] = useState(false)

  const abortRef = useRef<AbortController | null>(null)
  const chatEndRef = useRef<HTMLDivElement>(null)
  const docCacheRef = useRef<Map<string, DocumentContent>>(new Map())

  const refreshHealth = useCallback(async () => {
    try {
      const h = await api.getHealth()
      setHealth(h)
    } catch {
      // ignore transient error
    }
  }, [])

  const refreshKbsAndDocs = useCallback(async (preferredKbId?: string) => {
    const list = await api.listKbs()
    setKbs(list)
    if (list.length === 0) {
      setActiveKb(null)
      setDocuments([])
      return
    }
    const chosen =
      (preferredKbId ? list.find((k) => k.id === preferredKbId) : null) ||
      list[0]
    setActiveKb(chosen)
    const docs = await api.listDocuments(chosen.id)
    setDocuments(docs)
  }, [])

  useEffect(() => {
    refreshHealth()
    refreshKbsAndDocs()
  }, [refreshHealth, refreshKbsAndDocs])

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [turns.length, turns[turns.length - 1]?.content])

  const loadDocumentContent = useCallback(async (docId: string) => {
    const cached = docCacheRef.current.get(docId)
    if (cached) {
      setDocContent(cached)
      return
    }
    setLoadingDoc(true)
    try {
      const content = await api.getDocumentContent(docId)
      docCacheRef.current.set(docId, content)
      setDocContent(content)
    } finally {
      setLoadingDoc(false)
    }
  }, [])

  const handleSelectKb = async (kb: KnowledgeBase) => {
    setActiveKb(kb)
    setSessionId(null)
    setTurns([])
    setActiveCitations([])
    setActiveCitedIndices([])
    setActiveCitation(null)
    setDocContent(null)
    setJobs([])
    const docs = await api.listDocuments(kb.id)
    setDocuments(docs)
  }

  const handleCreateKb = async (payload: { slug: string; name: string; description: string }) => {
    const created = await api.createKb(payload)
    await refreshKbsAndDocs(created.id)
  }

  const handleUploadFiles = async (files: File[]) => {
    if (!activeKb) return
    const { jobs: createdJobs } = await api.uploadDocuments(activeKb.id, files)
    setJobs((prev) => [...createdJobs, ...prev])

    createdJobs.forEach((job) => {
      api.subscribeJobStream(
        job.id,
        (updated) => {
          setJobs((prev) => prev.map((j) => (j.id === updated.id ? updated : j)))
        },
        async (finalJob) => {
          setJobs((prev) => prev.map((j) => (j.id === finalJob.id ? finalJob : j)))
          docCacheRef.current.clear()
          await refreshKbsAndDocs(activeKb.id)
          await refreshHealth()
        },
      )
    })
  }

  const handleSelectDocument = async (doc: DocumentItem) => {
    setActiveCitation(null)
    setInspectorTab('viewer')
    await loadDocumentContent(doc.id)
  }

  const handleDeleteDocument = async (doc: DocumentItem) => {
    if (!activeKb) return
    await api.deleteDocument(activeKb.id, doc.id)
    docCacheRef.current.delete(doc.id)
    if (docContent?.id === doc.id) setDocContent(null)
    await refreshKbsAndDocs(activeKb.id)
  }

  const handleSelectCitation = async (chunk: RetrievedChunk, turnCitations?: RetrievedChunk[], turnCited?: number[]) => {
    if (turnCitations) setActiveCitations(turnCitations)
    if (turnCited) setActiveCitedIndices(turnCited)
    setActiveCitation(chunk)
    setInspectorTab('viewer')
    await loadDocumentContent(chunk.document_id)
  }

  const handleSend = async (overrideQuestion?: string) => {
    const q = (overrideQuestion ?? input).trim()
    if (!q || !activeKb || sending) return

    setInput('')
    setSending(true)
    const userTurn: ChatTurn = {
      id: `u-${Date.now()}`,
      role: 'user',
      content: q,
      citations: [],
      cited_indices: [],
    }
    const assistantId = `a-${Date.now()}`
    const assistantTurn: ChatTurn = {
      id: assistantId,
      role: 'assistant',
      content: '',
      streaming: true,
      citations: [],
      cited_indices: [],
    }
    setTurns((prev) => [...prev, userTurn, assistantTurn])

    const controller = new AbortController()
    abortRef.current = controller

    await api.streamChat(
      {
        kb_id: activeKb.id,
        question: q,
        session_id: sessionId,
        mode,
        top_k: 5,
        use_cache: useCache,
        enable_agent_router: enableAgentRouter,
      },
      {
        onSession: (sid) => setSessionId(sid),
        onRoute: (route, routeMs) => {
          setTurns((prev) =>
            prev.map((t) =>
              t.id === assistantId
                ? { ...t, route, metrics: { ...t.metrics, route_ms: routeMs } }
                : t,
            ),
          )
        },
        onRetrieval: (citations, metrics) => {
          setActiveCitations(citations)
          setActiveCitedIndices([])
          setActiveCitation(null)
          setInspectorTab('citations')
          setTurns((prev) =>
            prev.map((t) =>
              t.id === assistantId
                ? { ...t, citations, metrics: { ...t.metrics, ...metrics } }
                : t,
            ),
          )
        },
        onToken: (delta) => {
          setTurns((prev) =>
            prev.map((t) =>
              t.id === assistantId ? { ...t, content: t.content + delta } : t,
            ),
          )
        },
        onVerified: (data) => {
          setActiveCitedIndices(data.cited_indices)
          setTurns((prev) =>
            prev.map((t) =>
              t.id === assistantId
                ? {
                    ...t,
                    id: data.message_id || t.id,
                    content: data.answer,
                    cited_indices: data.cited_indices,
                    refused: data.refused,
                    metrics: data.metrics,
                    streaming: false,
                  }
                : t,
            ),
          )
          refreshHealth()
        },
        onDone: () => {
          setSending(false)
          setTurns((prev) =>
            prev.map((t) => (t.streaming ? { ...t, streaming: false } : t)),
          )
        },
        onError: (err) => {
          setSending(false)
          setTurns((prev) =>
            prev.map((t) =>
              t.id === assistantId
                ? {
                    ...t,
                    streaming: false,
                    content: t.content || `请求发生错误：${err.message}`,
                  }
                : t,
            ),
          )
        },
      },
      controller.signal,
    )
  }

  const handleStop = () => {
    abortRef.current?.abort()
    setSending(false)
    setTurns((prev) => prev.map((t) => (t.streaming ? { ...t, streaming: false } : t)))
  }

  const handleNewChat = () => {
    handleStop()
    setSessionId(null)
    setTurns([])
    setActiveCitations([])
    setActiveCitedIndices([])
    setActiveCitation(null)
  }

  const cacheStats = health?.cache?.stats
  const totalCacheReqs = (cacheStats?.retrieval_hits ?? 0) + (cacheStats?.retrieval_misses ?? 0)
  const hitRate =
    totalCacheReqs > 0 ? Math.round(((cacheStats?.retrieval_hits ?? 0) / totalCacheReqs) * 100) : null

  return (
    <div className="flex h-screen w-screen flex-col overflow-hidden bg-slate-50 text-slate-900">
      {/* Top Bar */}
      <header className="flex h-13 shrink-0 items-center justify-between border-b border-slate-200 bg-white px-4">
        <div className="flex items-center gap-3">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-600 text-white shadow-sm">
            <Sparkles className="h-4 w-4" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <h1 className="text-sm font-bold tracking-tight text-slate-900">DocMind</h1>
              <span className="rounded bg-indigo-50 px-1.5 py-0.5 text-[10px] font-semibold text-indigo-700 border border-indigo-200/70">
                Agentic Hybrid RAG
              </span>
            </div>
            <p className="text-[11px] text-slate-500">
              pgvector + BM25 + Cross-Encoder Rerank · 原文溯源高亮
            </p>
          </div>
        </div>

        {/* Center Retrieval Controls */}
        <div className="flex items-center gap-2.5">
          <div className="flex rounded-lg border border-slate-200 bg-slate-100/80 p-0.5 text-xs">
            {MODE_OPTIONS.map((opt) => (
              <button
                key={opt.value}
                type="button"
                onClick={() => setMode(opt.value)}
                className={`rounded-md px-2.5 py-1 font-medium transition ${
                  mode === opt.value
                    ? 'bg-white text-indigo-700 shadow-xs'
                    : 'text-slate-600 hover:text-slate-900'
                }`}
              >
                {opt.label}
              </button>
            ))}
          </div>

          <button
            type="button"
            onClick={() => setEnableAgentRouter((v) => !v)}
            className={`inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-medium transition ${
              enableAgentRouter
                ? 'border-indigo-200 bg-indigo-50 text-indigo-700'
                : 'border-slate-200 bg-white text-slate-500'
            }`}
            title="开启/关闭 Agentic 意图识别、指代消解与多跳问题拆解"
          >
            <GitBranch className="h-3.5 w-3.5" />
            Agentic 路由
          </button>

          <button
            type="button"
            onClick={() => setUseCache((v) => !v)}
            className={`inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-medium transition ${
              useCache
                ? 'border-emerald-200 bg-emerald-50 text-emerald-700'
                : 'border-slate-200 bg-white text-slate-500'
            }`}
            title="开启/关闭 Redis Embedding 与检索结果双层缓存"
          >
            <Zap className="h-3.5 w-3.5" />
            Redis 缓存
          </button>
        </div>

        {/* Right Live Infra Telemetry */}
        <div className="flex items-center gap-2 text-[11px]">
          <span className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 text-slate-600">
            <span
              className={`h-2 w-2 rounded-full ${health?.database?.ok ? 'bg-emerald-500' : 'bg-rose-500'}`}
            />
            pgvector {health?.database?.pgvector_version || ''}
          </span>
          <span className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 text-slate-600">
            <span
              className={`h-2 w-2 rounded-full ${health?.cache?.backend === 'redis' ? 'bg-emerald-500' : 'bg-amber-400'}`}
            />
            {health?.cache?.backend === 'redis' ? 'Redis' : 'LRU'}
            {hitRate !== null ? ` · 命中 ${hitRate}%` : ''}
          </span>
        </div>
      </header>

      {/* Main 3-Pane Workspace */}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        <Sidebar
          kbs={kbs}
          activeKb={activeKb}
          documents={documents}
          jobs={jobs}
          activeDocId={docContent?.id ?? null}
          onSelectKb={handleSelectKb}
          onCreateKb={handleCreateKb}
          onUploadFiles={handleUploadFiles}
          onSelectDocument={handleSelectDocument}
          onDeleteDocument={handleDeleteDocument}
        />

        {/* Center Chat Area */}
        <main className="flex min-w-0 flex-1 flex-col bg-slate-50">
          <div className="flex-1 overflow-y-auto px-6 py-5">
            {turns.length === 0 ? (
              <div className="mx-auto mt-10 max-w-2xl">
                <div className="rounded-2xl border border-slate-200 bg-white p-6 shadow-xs">
                  <div className="flex items-center gap-2 text-indigo-700">
                    <ShieldCheck className="h-5 w-5" />
                    <span className="text-sm font-semibold">
                      当前知识库：{activeKb?.name || '正在加载...'}
                    </span>
                  </div>
                  <p className="mt-2 text-xs leading-relaxed text-slate-600">
                    每条回答都会经历 Agentic 意图路由与查询改写、pgvector 语义 + BM25 词法混合召回、Cross-Encoder 精排与引用核验；
                    点击回答中的数字角标即可在右侧自动定位并高亮原始文档段落。知识库外的问题将自动触发低置信度防幻觉拒答。
                  </p>
                  <div className="mt-4 grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                    {SAMPLE_QUESTIONS.map((item) => (
                      <button
                        key={item.text}
                        type="button"
                        onClick={() => handleSend(item.text)}
                        className="group rounded-xl border border-slate-200 bg-slate-50/70 p-3 text-left transition hover:border-indigo-300 hover:bg-indigo-50/50"
                      >
                        <span className="inline-block rounded bg-white px-1.5 py-0.5 text-[10px] font-semibold text-indigo-600 border border-indigo-100">
                          {item.tag}
                        </span>
                        <p className="mt-1.5 text-xs leading-relaxed text-slate-700 group-hover:text-slate-900">
                          {item.text}
                        </p>
                      </button>
                    ))}
                  </div>
                </div>
              </div>
            ) : (
              <div className="mx-auto max-w-3xl space-y-5">
                {turns.map((turn) => (
                  <div
                    key={turn.id}
                    className={`flex gap-3 ${turn.role === 'user' ? 'justify-end' : 'justify-start'}`}
                  >
                    {turn.role === 'assistant' && (
                      <div className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-indigo-600 text-white">
                        <Bot className="h-4 w-4" />
                      </div>
                    )}

                    <div
                      className={`max-w-[88%] rounded-2xl px-4 py-3 ${
                        turn.role === 'user'
                          ? 'bg-slate-900 text-white text-sm leading-relaxed shadow-xs'
                          : 'w-full border border-slate-200 bg-white shadow-xs'
                      }`}
                    >
                      {turn.role === 'user' ? (
                        <div>{turn.content}</div>
                      ) : (
                        <div>
                          {/* Agentic Route + Telemetry Strip */}
                          {(turn.route || turn.metrics) && (
                            <div className="mb-2.5 flex flex-wrap items-center gap-1.5 border-b border-slate-100 pb-2 text-[11px]">
                              {turn.route && (
                                <span
                                  className={`inline-flex items-center gap-1 rounded-md px-2 py-0.5 font-medium ${
                                    turn.route.intent === 'multi_hop'
                                      ? 'bg-violet-50 text-violet-700 border border-violet-200'
                                      : turn.route.intent === 'chitchat'
                                        ? 'bg-slate-100 text-slate-600'
                                        : 'bg-indigo-50 text-indigo-700 border border-indigo-200/70'
                                  }`}
                                >
                                  <GitBranch className="h-3 w-3" />
                                  {turn.route.intent === 'multi_hop'
                                    ? `多跳拆解 (${turn.route.sub_queries.length}路)`
                                    : turn.route.intent === 'chitchat'
                                      ? '闲聊直出'
                                      : '单跳改写'}
                                </span>
                              )}

                              {turn.metrics?.cache_hit ? (
                                <span className="inline-flex items-center gap-1 rounded-md border border-emerald-200 bg-emerald-50 px-2 py-0.5 font-mono text-[10px] font-semibold text-emerald-700">
                                  <Zap className="h-3 w-3" />
                                  Redis 命中 {turn.metrics.total_retrieval_ms}ms
                                </span>
                              ) : turn.metrics?.total_retrieval_ms !== undefined &&
                                turn.route?.intent !== 'chitchat' ? (
                                <span className="inline-flex items-center gap-1 rounded-md bg-slate-100 px-2 py-0.5 font-mono text-[10px] text-slate-600">
                                  <Cpu className="h-3 w-3" />
                                  Vec {turn.metrics.vector_ms ?? 0}ms · BM25 {turn.metrics.bm25_ms ?? 0}ms
                                  {turn.metrics.rerank_ms ? ` · Rerank ${turn.metrics.rerank_ms}ms` : ''}
                                </span>
                              ) : null}

                              {turn.metrics?.total_ms !== undefined && (
                                <span className="ml-auto font-mono text-[10px] text-slate-400">
                                  总耗时 {(turn.metrics.total_ms / 1000).toFixed(2)}s
                                </span>
                              )}

                              {turn.route?.intent === 'multi_hop' &&
                                turn.route.sub_queries.length > 0 && (
                                  <div className="mt-1 flex w-full flex-wrap gap-1">
                                    {turn.route.sub_queries.map((sq, idx) => (
                                      <span
                                        key={idx}
                                        className="rounded bg-violet-50/70 px-1.5 py-0.5 text-[10px] text-violet-800"
                                      >
                                        Q{idx + 1}: {sq}
                                      </span>
                                    ))}
                                  </div>
                                )}
                            </div>
                          )}

                          {/* Anti-Hallucination Refusal Banner */}
                          {turn.refused && (
                            <div className="mb-2.5 flex items-center gap-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
                              <AlertTriangle className="h-4 w-4 shrink-0 text-amber-600" />
                              <span>已触发防幻觉拒答门控：知识库中未检索到足够高置信度依据。</span>
                            </div>
                          )}

                          {turn.content ? (
                            <MarkdownWithCitations
                              content={turn.content}
                              citations={turn.citations}
                              activeCitationIndex={activeCitation?.citation_index ?? null}
                              onSelectCitation={(ch) =>
                                handleSelectCitation(ch, turn.citations, turn.cited_indices)
                              }
                            />
                          ) : (
                            <div className="flex items-center gap-2 py-1 text-xs text-slate-400">
                              <Loader2 className="h-3.5 w-3.5 animate-spin text-indigo-500" />
                              正在执行混合召回与精排生成...
                            </div>
                          )}

                          {/* Quick Citation Chips Footer */}
                          {!turn.streaming && turn.citations.length > 0 && (
                            <div className="mt-3 flex flex-wrap items-center gap-1.5 border-t border-slate-100 pt-2.5">
                              <span className="text-[11px] font-medium text-slate-400">溯源依据:</span>
                              {turn.citations
                                .filter(
                                  (c) =>
                                    turn.cited_indices.length === 0 ||
                                    turn.cited_indices.includes(c.citation_index),
                                )
                                .map((c) => (
                                  <button
                                    key={c.chunk_id}
                                    type="button"
                                    onClick={() =>
                                      handleSelectCitation(c, turn.citations, turn.cited_indices)
                                    }
                                    className="inline-flex max-w-[260px] items-center gap-1 rounded-full border border-slate-200 bg-slate-50 px-2.5 py-0.5 text-[11px] text-slate-700 transition hover:border-indigo-300 hover:bg-indigo-50 hover:text-indigo-700"
                                  >
                                    <span className="font-bold text-indigo-600">
                                      [{c.citation_index}]
                                    </span>
                                    <span className="truncate">{c.document_title}</span>
                                  </button>
                                ))}
                            </div>
                          )}
                        </div>
                      )}
                    </div>

                    {turn.role === 'user' && (
                      <div className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-slate-200 text-slate-700">
                        <User className="h-4 w-4" />
                      </div>
                    )}
                  </div>
                ))}
                <div ref={chatEndRef} />
              </div>
            )}
          </div>

          {/* Bottom Composer */}
          <div className="border-t border-slate-200 bg-white px-6 py-3">
            <div className="mx-auto flex max-w-3xl items-end gap-2">
              <button
                type="button"
                onClick={handleNewChat}
                title="开启新对话"
                className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-slate-200 text-slate-500 transition hover:bg-slate-100 hover:text-slate-800"
              >
                <MessageSquarePlus className="h-4 w-4" />
              </button>
              <div className="relative flex-1">
                <textarea
                  rows={1}
                  value={input}
                  onChange={(e) => setInput(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && !e.shiftKey) {
                      e.preventDefault()
                      handleSend()
                    }
                  }}
                  placeholder={
                    activeKb
                      ? `向《${activeKb.name}》提问，Enter 发送（支持精确错误码、配置参数与跨文档对比）...`
                      : '请先选择或创建知识库...'
                  }
                  className="max-h-32 min-h-[42px] w-full resize-none rounded-xl border border-slate-300 bg-slate-50 px-3.5 py-2.5 text-sm outline-none transition focus:border-indigo-500 focus:bg-white focus:ring-2 focus:ring-indigo-100"
                />
              </div>
              {sending ? (
                <button
                  type="button"
                  onClick={handleStop}
                  className="flex h-10 shrink-0 items-center gap-1.5 rounded-xl bg-rose-600 px-4 text-xs font-semibold text-white transition hover:bg-rose-700"
                >
                  <Square className="h-3.5 w-3.5 fill-current" />
                  停止
                </button>
              ) : (
                <button
                  type="button"
                  disabled={!input.trim() || !activeKb}
                  onClick={() => handleSend()}
                  className="flex h-10 shrink-0 items-center gap-1.5 rounded-xl bg-indigo-600 px-4 text-xs font-semibold text-white shadow-xs transition hover:bg-indigo-700 disabled:opacity-40"
                >
                  <Send className="h-3.5 w-3.5" />
                  提问
                </button>
              )}
            </div>
          </div>
        </main>

        {/* Right Source Inspector & Highlighter */}
        <SourceInspector
          tab={inspectorTab}
          onTabChange={setInspectorTab}
          citations={activeCitations}
          citedIndices={activeCitedIndices}
          activeCitation={activeCitation}
          onSelectCitation={(ch) => handleSelectCitation(ch)}
          documentContent={docContent}
          loadingDoc={loadingDoc}
        />
      </div>
    </div>
  )
}
