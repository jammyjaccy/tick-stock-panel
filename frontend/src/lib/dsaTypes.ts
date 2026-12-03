// DSA (daily_stock_analysis) 只读代理的前端契约.
//
// DSA 是独立部署的服务, 数据口径与生成时间由 DSA 负责; TSP 只做只读代理转发
// 与来源标注. 字段按 DSA v3.35 /openapi.json 的实际返回裁剪, 只声明页面用到的部分,
// 其余字段保持可选, 避免 DSA 小版本新增字段时前端构建失败.

/** 代理响应中的来源标注: 服务地址 + 拉取时间 + 上游状态码. */
export interface DsaSourceMeta {
  service: string
  base_url: string
  path: string
  upstream_status: number
  fetched_at: string
}

export interface DsaProxyError {
  /** DSA 原始 HTTP 状态; 代理自身错误时与 HTTP 状态一致. */
  status: number
  detail: string
}

/** 代理 envelope: 成功时 error 为 null, 上游业务错误时 data 可能仍是错误体. */
export interface DsaEnvelope<T> {
  source: DsaSourceMeta
  data: T | null
  error: DsaProxyError | null
}

export interface DsaStatus {
  configured: boolean
  base_url: string
  reachable: boolean
  auth_required: boolean | null
  health_status: string | null
  detail: string
  checked_at: string
}

export interface DsaQuote {
  stock_code: string
  stock_name?: string | null
  current_price?: number | null
  change?: number | null
  change_percent?: number | null
  open?: number | null
  high?: number | null
  low?: number | null
  prev_close?: number | null
  volume?: number | null
  amount?: number | null
  update_time?: string | null
}

export interface DsaDailyBar {
  date: string
  open: number
  high: number
  low: number
  close: number
  volume?: number | null
  amount?: number | null
  change_percent?: number | null
}

export interface DsaIntelligenceItem {
  id?: number
  source_id?: number | null
  source_name?: string | null
  source_type?: string
  title: string
  summary?: string | null
  url?: string | null
  source?: string | null
  published_at?: string | null
  fetched_at?: string | null
  scope_type?: string
  scope_value?: string | null
  market?: string
}

export interface DsaHistoryItem {
  id?: number | null
  query_id?: string
  stock_code: string
  stock_name?: string | null
  report_type?: string | null
  trend_prediction?: string | null
  analysis_summary?: string | null
  sentiment_score?: number | null
  operation_advice?: string | null
  action?: string | null
  action_label?: string | null
  current_price?: number | null
  change_pct?: number | null
  model_used?: string | null
  created_at?: string | null
  asset_type?: 'stock' | 'index' | null
}

export interface DsaResearchData {
  latest_report?: DsaHistoryItem | null
  recent_reports?: DsaHistoryItem[]
  structured_report?: unknown
}

export interface DsaBlock<TData, TItems = never> {
  status: string
  data?: TData
  items?: TItems[]
  limitations?: string[]
}

export interface DsaStockProfile {
  requested_code: string
  canonical_code: string
  market: string
  as_of: string
  quote: DsaBlock<DsaQuote | null>
  history: DsaBlock<DsaDailyBar[]>
  research: DsaBlock<DsaResearchData>
  intelligence: DsaBlock<Record<string, never>, DsaIntelligenceItem>
  evidence_quality?: {
    status: string
    blocks?: Record<string, string>
    limitations?: string[]
  }
}

export interface DsaReportMeta {
  id?: number | null
  query_id?: string
  stock_code: string
  stock_name?: string | null
  report_type?: string | null
  report_language?: string | null
  created_at?: string | null
  current_price?: number | null
  change_pct?: number | null
  model_used?: string | null
  asset_type?: 'stock' | 'index' | null
}

export interface DsaReportSummary {
  analysis_summary?: string | null
  operation_advice?: string | null
  action?: string | null
  action_label?: string | null
  trend_prediction?: string | null
  sentiment_score?: number | null
  sentiment_label?: string | null
}

export interface DsaReportStrategy {
  ideal_buy?: string | null
  secondary_buy?: string | null
  stop_loss?: string | null
  take_profit?: string | null
}

export interface DsaReportDetails {
  news_content?: string | null
  empty_news_disclosure?: string | null
  raw_result?: Record<string, unknown> | null
  [key: string]: unknown
}

/** GET /api/v1/history/{id} 的完整报告. */
export interface DsaAnalysisReport {
  meta: DsaReportMeta
  summary: DsaReportSummary
  strategy?: DsaReportStrategy | null
  details?: DsaReportDetails | null
  structured_report?: DsaResearchArtifact | null
}

export interface DsaResearchArtifact {
  schema_version?: string
  artifact_id?: string
  created_at?: string | null
  subject?: { stock_code?: string; stock_name?: string | null; market?: string | null }
  thesis?: {
    direction?: string
    summary?: string
    confidence?: number | null
    score?: number | null
    horizon?: string | null
    action_label?: string | null
    reasons?: unknown[]
    risks?: unknown[]
  }
  evidence?: unknown[]
  invalidation_conditions?: unknown[]
  next_actions?: unknown[]
  data_quality?: Record<string, unknown>
}

export interface DsaNewsItem {
  id?: number | null
  title: string
  snippet?: string | null
  summary?: string | null
  url?: string | null
  source?: string | null
  source_name?: string | null
  published_at?: string | null
  fetched_at?: string | null
}

export interface DsaNewsList {
  total: number
  items: DsaNewsItem[]
}

export interface DsaAnalyzeRequest {
  stock_code?: string
  stock_codes?: string[]
  stock_name?: string | null
  report_type?: 'simple' | 'detailed' | 'full' | 'brief'
  async_mode?: boolean
  force_refresh?: boolean
  notify?: boolean
  analysis_phase?: 'auto' | 'premarket' | 'intraday' | 'postmarket'
}

export interface DsaTaskAccepted {
  task_id: string
  trace_id?: string | null
  status: string
  message?: string | null
  analysis_phase?: string
}

/** GET /api/v1/analysis/status/{task_id}. */
export interface DsaTaskStatus {
  task_id: string
  status: string
  progress?: number | null
  result?: unknown
  error?: string | null
  stock_name?: string | null
  analysis_phase?: string | null
}

export interface DsaAgentStatus {
  backend?: string | null
  available?: boolean
  message?: string | null
}
