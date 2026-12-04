// DSA 页面用到的纯格式化函数与文案映射.
//
// 数据契约提醒: DSA 返回的 change_percent / change_pct 已经是百分数口径
// (-0.29 表示 -0.29%), 与 TSP 内部常用的小数制 (0.0366 表示 3.66%) 不同,
// 因此这里不复用 TSP 的 fmtPct, 避免跨边界误乘 100.

/** 把 DSA 的本地时间串 (无时区, 北京时间) 截成 YYYY-MM-DD HH:mm:ss, 不做时区换算. */
export function fmtDsaTime(value?: string | null): string {
  if (!value) return '-'
  const match = String(value).match(
    /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?/,
  )
  if (!match) return String(value)
  const [, y, mo, d, hh, mm, ss] = match
  return `${y}-${mo}-${d} ${hh}:${mm}${ss ? `:${ss}` : ''}`
}

/** DSA 的 fetched_at 带 +08:00 偏移, 展示时保留时刻并标记来源时区. */
export function fmtDsaFetchTime(value?: string | null): string {
  if (!value) return '-'
  const formatted = fmtDsaTime(value)
  return /\+08:00$/.test(value) ? `${formatted} (北京时间)` : formatted
}

export function fmtPrice(value?: number | null): string {
  if (value == null || !Number.isFinite(value)) return '-'
  return value.toFixed(2)
}

/** DSA 百分数口径: 直接加 %, 不再乘 100. */
export function fmtPercent(value?: number | null): string {
  if (value == null || !Number.isFinite(value)) return '-'
  return `${value > 0 ? '+' : ''}${value.toFixed(2)}%`
}

export function priceTone(value?: number | null): string {
  if (value == null || !Number.isFinite(value) || value === 0) return 'text-secondary'
  return value > 0 ? 'text-bull' : 'text-bear'
}

export function fmtAmount(value?: number | null): string {
  if (value == null || !Number.isFinite(value)) return '-'
  const abs = Math.abs(value)
  if (abs >= 1e8) return `${(value / 1e8).toFixed(2)} 亿`
  if (abs >= 1e4) return `${(value / 1e4).toFixed(2)} 万`
  return value.toFixed(0)
}

/** DSA 的 limitations 代码 -> 用户可读说明. 未知代码原样展示, 不隐藏. */
const LIMITATION_LABELS: Record<string, string> = {
  no_reports: 'DSA 侧还没有这只股票的分析记录',
  no_symbol_intelligence: 'DSA 侧没有这只股票的资讯情报 (需先在 DSA 配置情报来源并抓取)',
  intelligence_query_failed: 'DSA 查询资讯失败, 本次没有可展示的资讯',
  intelligence_alias_query_partial: '部分股票别名查询失败, 资讯可能不完整',
  cached_positions_only: '持仓关系仅基于 DSA 缓存',
  no_quote: 'DSA 没有取到实时行情',
  quote_unavailable: 'DSA 实时行情不可用',
  history_unavailable: 'DSA 日线历史不可用',
}

export function limitationText(code: string): string {
  return LIMITATION_LABELS[code] ?? code
}

/** DSA 任务状态 -> 中文. */
const TASK_STATUS_LABELS: Record<string, string> = {
  pending: '排队中',
  processing: '分析中',
  completed: '已完成',
  failed: '失败',
  cancelled: '已取消',
}

export function taskStatusText(status?: string | null): string {
  if (!status) return '-'
  return TASK_STATUS_LABELS[status] ?? status
}

export function isTerminalTaskStatus(status?: string | null): boolean {
  return status === 'completed' || status === 'failed' || status === 'cancelled'
}

/** DSA profile 请求是否值得自动重试: 只重试超时和 5xx, 白名单拒绝/参数错误重试无用. */
export function isRetryableDsaError(error: unknown): boolean {
  const status = (error as { status?: number } | null)?.status
  // 没有 status (或 status 0) 表示网络层就失败了 (含 ApiError 的 0 超时), 值得再试一次;
  // 5xx 已覆盖 502/503/504 这几种网关与上游超时.
  if (typeof status !== 'number') return true
  return status === 0 || status >= 500
}
