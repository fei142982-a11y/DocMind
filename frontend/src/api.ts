import type {
  ChatMetrics,
  DocumentContent,
  DocumentItem,
  HealthStatus,
  IngestionJob,
  KnowledgeBase,
  RetrievalMode,
  RetrievedChunk,
  RouteDecision,
} from './types'

async function jsonFetch<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init)
  if (!res.ok) {
    let detail = `HTTP ${res.status}`
    try {
      const body = await res.json()
      if (body?.detail) detail = String(body.detail)
    } catch {
      // ignore
    }
    throw new Error(detail)
  }
  return res.json() as Promise<T>
}

export const api = {
  getHealth: () => jsonFetch<HealthStatus>('/api/health'),

  listKbs: () => jsonFetch<KnowledgeBase[]>('/api/kbs'),

  createKb: (payload: { slug: string; name: string; description: string }) =>
    jsonFetch<KnowledgeBase>('/api/kbs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  deleteKb: (kbId: string) =>
    jsonFetch<{ deleted: boolean }>(`/api/kbs/${kbId}`, { method: 'DELETE' }),

  listDocuments: (kbId: string) =>
    jsonFetch<DocumentItem[]>(`/api/kbs/${kbId}/documents`),

  getDocumentContent: (docId: string) =>
    jsonFetch<DocumentContent>(`/api/documents/${docId}/content`),

  deleteDocument: (kbId: string, docId: string) =>
    jsonFetch<{ deleted: boolean }>(`/api/kbs/${kbId}/documents/${docId}`, {
      method: 'DELETE',
    }),

  uploadDocuments: async (kbId: string, files: File[]): Promise<{ jobs: IngestionJob[] }> => {
    const form = new FormData()
    files.forEach((f) => form.append('files', f))
    return jsonFetch<{ jobs: IngestionJob[] }>(`/api/kbs/${kbId}/documents/upload`, {
      method: 'POST',
      body: form,
    })
  },

  subscribeJobStream: (
    jobId: string,
    onProgress: (job: IngestionJob) => void,
    onDone: (job: IngestionJob) => void,
  ): (() => void) => {
    const es = new EventSource(`/api/jobs/${jobId}/stream`)
    es.addEventListener('progress', (e) => {
      try {
        onProgress(JSON.parse((e as MessageEvent).data) as IngestionJob)
      } catch {
        // ignore
      }
    })
    es.addEventListener('done', (e) => {
      try {
        onDone(JSON.parse((e as MessageEvent).data) as IngestionJob)
      } finally {
        es.close()
      }
    })
    es.onerror = () => {
      es.close()
    }
    return () => es.close()
  },

  streamChat: async (
    payload: {
      kb_id: string
      question: string
      session_id?: string | null
      mode: RetrievalMode
      top_k: number
      use_cache: boolean
      enable_agent_router: boolean
    },
    handlers: {
      onSession?: (sessionId: string) => void
      onRoute?: (route: RouteDecision, routeMs: number) => void
      onRetrieval?: (citations: RetrievedChunk[], metrics: ChatMetrics) => void
      onToken?: (delta: string) => void
      onVerified?: (data: {
        message_id: string
        answer: string
        cited_indices: number[]
        invalid_citations_removed: number[]
        refused: boolean
        metrics: ChatMetrics
      }) => void
      onDone?: () => void
      onError?: (err: Error) => void
    },
    signal?: AbortSignal,
  ) => {
    try {
      const res = await fetch('/api/chat/stream', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
        signal,
      })
      if (!res.ok || !res.body) {
        let msg = `请求失败 (${res.status})`
        try {
          const j = await res.json()
          if (j?.detail) msg = String(j.detail)
        } catch {
          // ignore
        }
        throw new Error(msg)
      }

      const reader = res.body.getReader()
      const decoder = new TextDecoder('utf-8')
      let buffer = ''

      while (true) {
        const { value, done } = await reader.read()
        if (done) break
        buffer += decoder.decode(value, { stream: true })

        const frames = buffer.split('\n\n')
        buffer = frames.pop() ?? ''

        for (const frame of frames) {
          if (!frame.trim()) continue
          let eventName = 'message'
          const dataLines: string[] = []
          for (const line of frame.split('\n')) {
            if (line.startsWith('event:')) {
              eventName = line.slice(6).trim()
            } else if (line.startsWith('data:')) {
              dataLines.push(line.slice(5).trim())
            }
          }
          if (!dataLines.length) continue
          const data = JSON.parse(dataLines.join('\n'))
          if (eventName === 'session') handlers.onSession?.(data.session_id)
          else if (eventName === 'route') handlers.onRoute?.(data.route, data.route_ms)
          else if (eventName === 'retrieval') handlers.onRetrieval?.(data.citations, data.metrics)
          else if (eventName === 'token') handlers.onToken?.(data.delta)
          else if (eventName === 'citations_verified') handlers.onVerified?.(data)
          else if (eventName === 'done') handlers.onDone?.()
        }
      }
    } catch (err) {
      if ((err as Error).name === 'AbortError') return
      handlers.onError?.(err instanceof Error ? err : new Error(String(err)))
    }
  },
}
