import React, { useRef, useState } from 'react'
import {
  CheckCircle2,
  Database,
  FileCode2,
  FileText,
  FolderPlus,
  Loader2,
  Plus,
  Trash2,
  UploadCloud,
  XCircle,
} from 'lucide-react'
import type { DocumentItem, IngestionJob, KnowledgeBase } from '../types'

interface Props {
  kbs: KnowledgeBase[]
  activeKb: KnowledgeBase | null
  documents: DocumentItem[]
  jobs: IngestionJob[]
  activeDocId: string | null
  onSelectKb: (kb: KnowledgeBase) => void
  onCreateKb: (payload: { slug: string; name: string; description: string }) => Promise<void>
  onUploadFiles: (files: File[]) => Promise<void>
  onSelectDocument: (doc: DocumentItem) => void
  onDeleteDocument: (doc: DocumentItem) => Promise<void>
}

export const Sidebar: React.FC<Props> = ({
  kbs,
  activeKb,
  documents,
  jobs,
  activeDocId,
  onSelectKb,
  onCreateKb,
  onUploadFiles,
  onSelectDocument,
  onDeleteDocument,
}) => {
  const fileInputRef = useRef<HTMLInputElement>(null)
  const [dragging, setDragging] = useState(false)
  const [showCreate, setShowCreate] = useState(false)
  const [newName, setNewName] = useState('')
  const [newSlug, setNewSlug] = useState('')
  const [newDesc, setNewDesc] = useState('')
  const [creating, setCreating] = useState(false)
  const [createErr, setCreateErr] = useState('')

  const handleFiles = async (fileList: FileList | null) => {
    if (!fileList || fileList.length === 0) return
    const files = Array.from(fileList)
    await onUploadFiles(files)
    if (fileInputRef.current) fileInputRef.current.value = ''
  }

  const submitCreate = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!newName.trim() || !newSlug.trim()) return
    setCreating(true)
    setCreateErr('')
    try {
      await onCreateKb({
        name: newName.trim(),
        slug: newSlug.trim().toLowerCase(),
        description: newDesc.trim(),
      })
      setNewName('')
      setNewSlug('')
      setNewDesc('')
      setShowCreate(false)
    } catch (err) {
      setCreateErr(err instanceof Error ? err.message : String(err))
    } finally {
      setCreating(false)
    }
  }

  const fileBadge = (ft: string) => {
    if (ft === 'pdf') return 'bg-rose-50 text-rose-700 border-rose-200'
    if (ft === 'markdown') return 'bg-indigo-50 text-indigo-700 border-indigo-200'
    return 'bg-slate-100 text-slate-600 border-slate-200'
  }

  return (
    <aside className="flex h-full w-72 shrink-0 flex-col border-r border-slate-200 bg-white">
      {/* KB Switcher */}
      <div className="border-b border-slate-200 p-3.5">
        <div className="mb-2 flex items-center justify-between">
          <span className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-slate-500">
            <Database className="h-3.5 w-3.5 text-indigo-600" />
            知识库空间
          </span>
          <button
            type="button"
            onClick={() => setShowCreate((v) => !v)}
            className="inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-xs font-medium text-indigo-600 transition hover:bg-indigo-50"
          >
            <Plus className="h-3.5 w-3.5" />
            新建
          </button>
        </div>

        <select
          value={activeKb?.id ?? ''}
          onChange={(e) => {
            const target = kbs.find((k) => k.id === e.target.value)
            if (target) onSelectKb(target)
          }}
          className="w-full rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-2 text-sm font-medium text-slate-800 outline-none transition focus:border-indigo-400 focus:bg-white"
        >
          {kbs.map((kb) => (
            <option key={kb.id} value={kb.id}>
              {kb.name} ({kb.document_count} 篇)
            </option>
          ))}
        </select>

        {activeKb && (
          <div className="mt-2 flex items-center justify-between text-[11px] text-slate-500">
            <span>
              {activeKb.document_count} 篇文档 · {activeKb.chunk_count} 分块
            </span>
            <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] text-slate-600">
              cache v{activeKb.cache_version}
            </span>
          </div>
        )}

        {showCreate && (
          <form onSubmit={submitCreate} className="mt-3 space-y-2 rounded-lg border border-indigo-100 bg-indigo-50/40 p-2.5">
            <div className="flex items-center gap-1 text-xs font-semibold text-indigo-900">
              <FolderPlus className="h-3.5 w-3.5" />
              新建隔离知识库
            </div>
            <input
              type="text"
              placeholder="名称，如：产品设计规范"
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              className="w-full rounded border border-slate-200 bg-white px-2 py-1.5 text-xs outline-none focus:border-indigo-400"
              required
            />
            <input
              type="text"
              placeholder="英文标识，如：product-specs"
              value={newSlug}
              onChange={(e) => setNewSlug(e.target.value)}
              className="w-full rounded border border-slate-200 bg-white px-2 py-1.5 font-mono text-xs outline-none focus:border-indigo-400"
              required
            />
            <input
              type="text"
              placeholder="简介（可选）"
              value={newDesc}
              onChange={(e) => setNewDesc(e.target.value)}
              className="w-full rounded border border-slate-200 bg-white px-2 py-1.5 text-xs outline-none focus:border-indigo-400"
            />
            {createErr && <p className="text-[11px] text-rose-600">{createErr}</p>}
            <div className="flex justify-end gap-1.5">
              <button
                type="button"
                onClick={() => setShowCreate(false)}
                className="rounded px-2 py-1 text-xs text-slate-500 hover:bg-slate-200/60"
              >
                取消
              </button>
              <button
                type="submit"
                disabled={creating}
                className="rounded bg-indigo-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
              >
                {creating ? '创建中...' : '创建'}
              </button>
            </div>
          </form>
        )}
      </div>

      {/* Drag & Drop Upload */}
      <div className="border-b border-slate-200 p-3">
        <div
          onDragOver={(e) => {
            e.preventDefault()
            setDragging(true)
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(e) => {
            e.preventDefault()
            setDragging(false)
            handleFiles(e.dataTransfer.files)
          }}
          onClick={() => fileInputRef.current?.click()}
          className={`cursor-pointer rounded-xl border border-dashed p-3 text-center transition ${
            dragging
              ? 'border-indigo-500 bg-indigo-50'
              : 'border-slate-300 bg-slate-50/70 hover:border-indigo-400 hover:bg-indigo-50/40'
          }`}
        >
          <UploadCloud className="mx-auto mb-1 h-5 w-5 text-indigo-500" />
          <p className="text-xs font-medium text-slate-700">拖拽或点击批量上传文档</p>
          <p className="mt-0.5 text-[11px] text-slate-400">支持 .md / .pdf / .txt · 异步分块入库</p>
          <input
            ref={fileInputRef}
            type="file"
            multiple
            accept=".md,.markdown,.pdf,.txt"
            onChange={(e) => handleFiles(e.target.files)}
            className="hidden"
          />
        </div>

        {/* Live Ingestion Job Progress Cards */}
        {jobs.length > 0 && (
          <div className="mt-2.5 space-y-1.5">
            {jobs.slice(0, 4).map((job) => {
              const running = !['completed', 'failed', 'skipped'].includes(job.status)
              return (
                <div
                  key={job.id}
                  className="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-2 text-[11px]"
                >
                  <div className="flex items-center justify-between gap-1.5">
                    <span className="truncate font-medium text-slate-700">{job.filename}</span>
                    {running && <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-indigo-600" />}
                    {job.status === 'completed' && (
                      <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-emerald-600" />
                    )}
                    {job.status === 'skipped' && (
                      <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-amber-500" />
                    )}
                    {job.status === 'failed' && (
                      <XCircle className="h-3.5 w-3.5 shrink-0 text-rose-600" />
                    )}
                  </div>
                  <p className="mt-0.5 truncate text-[10px] text-slate-500">{job.stage_message}</p>
                  <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-slate-200">
                    <div
                      className={`h-full transition-all duration-300 ${
                        job.status === 'failed'
                          ? 'bg-rose-500'
                          : job.status === 'completed'
                            ? 'bg-emerald-500'
                            : 'bg-indigo-500'
                      }`}
                      style={{ width: `${job.progress_pct}%` }}
                    />
                  </div>
                </div>
              )
            })}
          </div>
        )}
      </div>

      {/* Document Library List */}
      <div className="flex-1 overflow-y-auto p-2.5">
        <div className="mb-1.5 px-1 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
          已入库文档 ({documents.length})
        </div>
        {documents.length === 0 ? (
          <div className="rounded-lg border border-dashed border-slate-200 p-4 text-center text-xs text-slate-400">
            当前知识库暂无文档
          </div>
        ) : (
          <div className="space-y-1">
            {documents.map((doc) => {
              const selected = activeDocId === doc.id
              return (
                <div
                  key={doc.id}
                  onClick={() => onSelectDocument(doc)}
                  className={`group flex cursor-pointer items-start justify-between gap-2 rounded-lg border px-2.5 py-2 transition ${
                    selected
                      ? 'border-indigo-300 bg-indigo-50/70'
                      : 'border-transparent hover:border-slate-200 hover:bg-slate-50'
                  }`}
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5">
                      {doc.file_type === 'markdown' ? (
                        <FileCode2 className="h-3.5 w-3.5 shrink-0 text-indigo-500" />
                      ) : (
                        <FileText className="h-3.5 w-3.5 shrink-0 text-rose-500" />
                      )}
                      <span className="truncate text-xs font-medium text-slate-800" title={doc.title}>
                        {doc.title}
                      </span>
                    </div>
                    <div className="mt-1 flex items-center gap-1.5 text-[10px] text-slate-500">
                      <span
                        className={`rounded border px-1 py-0 uppercase font-mono text-[9px] ${fileBadge(doc.file_type)}`}
                      >
                        {doc.file_type === 'markdown' ? 'MD' : doc.file_type.toUpperCase()}
                      </span>
                      <span>{doc.chunk_count} 分块</span>
                      {doc.file_type === 'pdf' && <span>· {doc.page_count} 页</span>}
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation()
                      onDeleteDocument(doc)
                    }}
                    title="删除文档并自动刷新缓存版本"
                    className="rounded p-1 text-slate-300 opacity-0 transition hover:bg-rose-50 hover:text-rose-600 group-hover:opacity-100"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              )
            })}
          </div>
        )}
      </div>
    </aside>
  )
}
