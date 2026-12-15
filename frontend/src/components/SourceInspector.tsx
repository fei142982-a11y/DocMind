import React, { useEffect, useRef } from 'react'
import {
  BookOpen,
  Code2,
  ExternalLink,
  FileSearch,
  Layers,
  Loader2,
  Table2,
  FileText,
} from 'lucide-react'
import type { DocumentContent, RetrievedChunk } from '../types'

interface Props {
  tab: 'citations' | 'viewer'
  onTabChange: (tab: 'citations' | 'viewer') => void
  citations: RetrievedChunk[]
  citedIndices: number[]
  activeCitation: RetrievedChunk | null
  onSelectCitation: (chunk: RetrievedChunk) => void
  documentContent: DocumentContent | null
  loadingDoc: boolean
}

const chunkTypeMeta: Record<string, { label: string; cls: string; icon: React.ReactNode }> = {
  table: {
    label: '结构表格',
    cls: 'bg-amber-50 text-amber-700 border-amber-200',
    icon: <Table2 className="h-3 w-3" />,
  },
  code: {
    label: '完整代码块',
    cls: 'bg-emerald-50 text-emerald-700 border-emerald-200',
    icon: <Code2 className="h-3 w-3" />,
  },
  mixed: {
    label: '代码+表格',
    cls: 'bg-violet-50 text-violet-700 border-violet-200',
    icon: <Layers className="h-3 w-3" />,
  },
  text: {
    label: '正文段落',
    cls: 'bg-slate-100 text-slate-600 border-slate-200',
    icon: <FileText className="h-3 w-3" />,
  },
}

export const SourceInspector: React.FC<Props> = ({
  tab,
  onTabChange,
  citations,
  citedIndices,
  activeCitation,
  onSelectCitation,
  documentContent,
  loadingDoc,
}) => {
  const highlightRef = useRef<HTMLElement>(null)

  useEffect(() => {
    if (tab === 'viewer' && highlightRef.current) {
      const timer = setTimeout(() => {
        highlightRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' })
      }, 80)
      return () => clearTimeout(timer)
    }
  }, [tab, documentContent?.id, activeCitation?.chunk_id])

  const renderHighlightedDocument = () => {
    if (loadingDoc) {
      return (
        <div className="flex h-64 flex-col items-center justify-center gap-2 text-slate-400">
          <Loader2 className="h-5 w-5 animate-spin text-indigo-500" />
          <span className="text-xs">正在加载原文档内容...</span>
        </div>
      )
    }
    if (!documentContent) {
      return (
        <div className="flex h-64 flex-col items-center justify-center gap-2 px-6 text-center text-slate-400">
          <BookOpen className="h-8 w-8 text-slate-300" />
          <p className="text-xs leading-relaxed">
            点击回答中的 <span className="rounded-full bg-indigo-50 px-1.5 py-0.5 font-semibold text-indigo-600">1</span> 引用角标或左侧任意文档，
            即可在此查看全文并自动定位高亮原文段落。
          </p>
        </div>
      )
    }

    const text = documentContent.full_text
    const hasMatch =
      activeCitation &&
      activeCitation.document_id === documentContent.id &&
      activeCitation.char_start >= 0 &&
      activeCitation.char_end > activeCitation.char_start &&
      activeCitation.char_end <= text.length

    return (
      <div className="flex h-full flex-col">
        <div className="border-b border-slate-200 bg-slate-50/90 px-4 py-3">
          <div className="flex items-start justify-between gap-2">
            <div className="min-w-0">
              <h3 className="truncate text-sm font-semibold text-slate-900">
                {documentContent.title}
              </h3>
              <p className="mt-0.5 truncate font-mono text-[11px] text-slate-500">
                {documentContent.filename} · {documentContent.chunks.length} 结构分块
                {documentContent.file_type === 'pdf' ? ` · 共 ${documentContent.page_count} 页` : ''}
              </p>
            </div>
          </div>
          {hasMatch && activeCitation && (
            <div className="mt-2 flex flex-wrap items-center gap-1.5 rounded-lg border border-amber-200 bg-amber-50/80 px-2.5 py-1.5 text-[11px] text-amber-900">
              <span className="rounded-full bg-indigo-600 px-1.5 py-0 font-semibold text-white">
                [{activeCitation.citation_index}]
              </span>
              <span className="font-medium truncate">
                {activeCitation.section_path || '文档正文'}
              </span>
              {documentContent.file_type === 'pdf' && (
                <span className="ml-auto shrink-0 rounded bg-white/80 px-1.5 py-0.5 font-mono text-[10px]">
                  第 {activeCitation.page_number} 页
                </span>
              )}
              <span className="shrink-0 font-mono text-[10px] text-amber-700">
                chars {activeCitation.char_start}–{activeCitation.char_end}
              </span>
            </div>
          )}
        </div>

        <div className="flex-1 overflow-y-auto px-4 py-3.5">
          <div className="whitespace-pre-wrap break-words font-sans text-[13px] leading-6 text-slate-700">
            {hasMatch && activeCitation ? (
              <>
                <span>{text.slice(0, activeCitation.char_start)}</span>
                <mark
                  ref={highlightRef}
                  id="active-citation-highlight"
                  className="citation-mark-active text-slate-950"
                >
                  {text.slice(activeCitation.char_start, activeCitation.char_end)}
                </mark>
                <span>{text.slice(activeCitation.char_end)}</span>
              </>
            ) : (
              text
            )}
          </div>
        </div>
      </div>
    )
  }

  return (
    <aside className="flex h-full w-[420px] shrink-0 flex-col border-l border-slate-200 bg-white">
      {/* Tabs */}
      <div className="flex border-b border-slate-200 bg-slate-50/70 px-2 pt-2">
        <button
          type="button"
          onClick={() => onTabChange('citations')}
          className={`flex flex-1 items-center justify-center gap-1.5 rounded-t-lg border-b-2 px-3 py-2 text-xs font-semibold transition ${
            tab === 'citations'
              ? 'border-indigo-600 bg-white text-indigo-700'
              : 'border-transparent text-slate-500 hover:text-slate-700'
          }`}
        >
          <FileSearch className="h-3.5 w-3.5" />
          召回证据精排 ({citations.length})
        </button>
        <button
          type="button"
          onClick={() => onTabChange('viewer')}
          className={`flex flex-1 items-center justify-center gap-1.5 rounded-t-lg border-b-2 px-3 py-2 text-xs font-semibold transition ${
            tab === 'viewer'
              ? 'border-indigo-600 bg-white text-indigo-700'
              : 'border-transparent text-slate-500 hover:text-slate-700'
          }`}
        >
          <BookOpen className="h-3.5 w-3.5" />
          原文溯源高亮
        </button>
      </div>

      {/* Body */}
      {tab === 'citations' ? (
        <div className="flex-1 overflow-y-auto p-3">
          {citations.length === 0 ? (
            <div className="flex h-64 flex-col items-center justify-center gap-2 px-6 text-center text-slate-400">
              <FileSearch className="h-8 w-8 text-slate-300" />
              <p className="text-xs leading-relaxed">
                提问后这里会展示 pgvector 语义召回、BM25 稀疏检索、RRF 融合与 Cross-Encoder 精排得分拆解。
              </p>
            </div>
          ) : (
            <div className="space-y-2.5">
              {citations.map((ch) => {
                const isSelected = activeCitation?.chunk_id === ch.chunk_id
                const isCited = citedIndices.includes(ch.citation_index)
                const meta = chunkTypeMeta[ch.chunk_type] || chunkTypeMeta.text

                return (
                  <div
                    key={ch.chunk_id}
                    onClick={() => onSelectCitation(ch)}
                    className={`cursor-pointer rounded-xl border p-3 transition ${
                      isSelected
                        ? 'border-indigo-400 bg-indigo-50/40 shadow-sm ring-1 ring-indigo-200'
                        : 'border-slate-200 bg-white hover:border-indigo-300 hover:bg-slate-50/60'
                    }`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="flex min-w-0 items-center gap-1.5">
                        <span
                          className={`inline-flex h-5 min-w-5 items-center justify-center rounded-full px-1.5 text-[11px] font-bold ${
                            isCited
                              ? 'bg-indigo-600 text-white'
                              : 'bg-slate-200 text-slate-700'
                          }`}
                        >
                          {ch.citation_index}
                        </span>
                        <span className="truncate text-xs font-semibold text-slate-900">
                          {ch.document_title}
                        </span>
                      </div>
                      <span
                        className={`inline-flex shrink-0 items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-medium ${meta.cls}`}
                      >
                        {meta.icon}
                        {meta.label}
                      </span>
                    </div>

                    {(ch.section_path || ch.file_type === 'pdf') && (
                      <div className="mt-1 flex items-center justify-between gap-2 text-[11px] text-slate-500">
                        <span className="truncate">{ch.section_path || '正文'}</span>
                        {ch.file_type === 'pdf' && (
                          <span className="shrink-0 font-mono text-[10px] text-rose-600">
                            P.{ch.page_number}
                          </span>
                        )}
                      </div>
                    )}

                    {/* Multi-channel score breakdown */}
                    <div className="mt-2 flex flex-wrap gap-1.5 font-mono text-[10px]">
                      {ch.rerank_score != null && (
                        <span className="rounded bg-indigo-50 px-1.5 py-0.5 font-semibold text-indigo-700 border border-indigo-200/70">
                          Rerank {ch.rerank_score.toFixed(3)}
                        </span>
                      )}
                      {ch.vector_score != null && (
                        <span className="rounded bg-sky-50 px-1.5 py-0.5 text-sky-700 border border-sky-200/70">
                          Vec {ch.vector_score.toFixed(3)}
                        </span>
                      )}
                      {ch.bm25_score != null && (
                        <span className="rounded bg-emerald-50 px-1.5 py-0.5 text-emerald-700 border border-emerald-200/70">
                          BM25 {ch.bm25_score.toFixed(2)}
                        </span>
                      )}
                      {ch.rrf_score != null && (
                        <span className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-600">
                          RRF {ch.rrf_score.toFixed(4)}
                        </span>
                      )}
                    </div>

                    {ch.matched_terms.length > 0 && (
                      <div className="mt-1.5 flex flex-wrap items-center gap-1">
                        <span className="text-[10px] text-slate-400">词法命中:</span>
                        {ch.matched_terms.slice(0, 5).map((term) => (
                          <span
                            key={term}
                            className="rounded bg-amber-50 px-1.5 py-0 font-mono text-[10px] text-amber-800 border border-amber-200/70"
                          >
                            {term}
                          </span>
                        ))}
                      </div>
                    )}

                    <p className="mt-2 line-clamp-3 text-xs leading-relaxed text-slate-600">
                      {ch.snippet}
                    </p>

                    <div className="mt-2 flex items-center justify-between border-t border-slate-100 pt-1.5 text-[11px]">
                      <span className={isCited ? 'font-medium text-indigo-600' : 'text-slate-400'}>
                        {isCited ? '✓ 已被回答引用' : '候选参考片段'}
                      </span>
                      <span className="inline-flex items-center gap-1 font-medium text-indigo-600">
                        定位原文高亮
                        <ExternalLink className="h-3 w-3" />
                      </span>
                    </div>
                  </div>
                )
              })}
            </div>
          )}
        </div>
      ) : (
        renderHighlightedDocument()
      )}
    </aside>
  )
}
