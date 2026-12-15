export type RetrievalMode = 'hybrid_rerank' | 'hybrid_rrf' | 'vector_only' | 'bm25_only'
export type IntentType = 'chitchat' | 'single_hop' | 'multi_hop'

export interface HealthStatus {
  status: string
  service: string
  database: {
    ok: boolean
    postgres_version?: string
    pgvector_version?: string
    error?: string
  }
  cache: {
    ok: boolean
    backend: string
    used_memory_human?: string
    stats?: {
      embedding_hits: number
      embedding_misses: number
      retrieval_hits: number
      retrieval_misses: number
    }
  }
  embedding: {
    provider: string
    model: string
    dim: number
    loaded: boolean
    device: string
  }
  reranker: {
    provider: string
    model: string
    loaded: boolean
    device: string
  }
  llm: {
    configured: boolean
    model: string
    base_url: string
  }
}

export interface KnowledgeBase {
  id: string
  slug: string
  name: string
  description: string
  embedding_model: string
  embedding_dim: number
  cache_version: number
  document_count: number
  chunk_count: number
  created_at: string
  updated_at: string
}

export interface DocumentItem {
  id: string
  kb_id: string
  title: string
  filename: string
  file_type: 'markdown' | 'pdf' | 'text'
  file_size_bytes: number
  page_count: number
  status: string
  chunk_count: number
  error_message?: string | null
  created_at: string
  updated_at: string
}

export interface ChunkSpan {
  id: string
  chunk_index: number
  section_path: string
  chunk_type: 'text' | 'table' | 'code' | 'mixed'
  page_number: number
  char_start: number
  char_end: number
  content: string
}

export interface DocumentContent {
  id: string
  kb_id: string
  title: string
  filename: string
  file_type: 'markdown' | 'pdf' | 'text'
  page_count: number
  full_text: string
  chunks: ChunkSpan[]
}

export interface IngestionJob {
  id: string
  kb_id: string
  document_id?: string | null
  filename: string
  status: 'queued' | 'parsing' | 'chunking' | 'embedding' | 'indexing' | 'completed' | 'failed' | 'skipped'
  stage_message: string
  total_chunks: number
  processed_chunks: number
  progress_pct: number
  error_message?: string | null
  created_at: string
  updated_at: string
}

export interface RetrievedChunk {
  citation_index: number
  chunk_id: string
  document_id: string
  document_title: string
  filename: string
  file_type: string
  section_path: string
  chunk_type: 'text' | 'table' | 'code' | 'mixed'
  page_number: number
  char_start: number
  char_end: number
  content: string
  snippet: string
  vector_score?: number | null
  bm25_score?: number | null
  rrf_score?: number | null
  rerank_score?: number | null
  final_score: number
  matched_terms: string[]
}

export interface RouteDecision {
  intent: IntentType
  rewritten_query: string
  sub_queries: string[]
  reason: string
}

export interface ChatMetrics {
  mode?: RetrievalMode
  cache_hit?: boolean
  embedding_cache_hit?: boolean
  cache_backend?: string
  vector_candidates?: number
  bm25_candidates?: number
  fused_candidates?: number
  route_ms?: number
  embed_ms?: number
  vector_ms?: number
  bm25_ms?: number
  rerank_ms?: number
  total_retrieval_ms?: number
  generation_ms?: number
  ttft_ms?: number | null
  total_ms?: number
  refusal_reason?: string
}

export interface ChatTurn {
  id: string
  role: 'user' | 'assistant'
  content: string
  streaming?: boolean
  route?: RouteDecision
  citations: RetrievedChunk[]
  cited_indices: number[]
  refused?: boolean
  metrics?: ChatMetrics
}
