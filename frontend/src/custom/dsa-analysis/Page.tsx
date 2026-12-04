/**
 * 个股资讯与 AI 分析 (DSA) - 只读展示页.
 *
 * 数据边界:
 *   - 所有内容经 TSP 后端 /api/dsa/proxy 从独立部署的 daily_stock_analysis 拉取;
 *     页面不直连 DSA, 也不把 DSA 数据写入 TSP 的行情/策略/缓存链路.
 *   - 每条结果都带来源标注 (DSA 服务地址 + 拉取时间 + DSA 生成时间).
 *   - DSA 不可达 / 未配置 / 返回业务错误时给出可读说明, 不白屏.
 *
 * 单位提醒: DSA 的 change_percent / change_pct 已是百分数口径, 展示时不再乘 100.
 */
import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle, Bot, Loader2, Newspaper, RefreshCw, Search, ServerOff, Sparkles,
  TrendingDown, TrendingUp,
} from 'lucide-react'
import { PageHeader } from '@/components/PageHeader'
import { EmptyState } from '@/components/EmptyState'
import { toast } from '@/components/Toast'
import { api, ApiError } from '@/lib/api'
import { QK } from '@/lib/queryKeys'
import { cn } from '@/lib/cn'
import type {
  DsaAnalysisReport, DsaEnvelope, DsaHistoryItem, DsaIntelligenceItem,
  DsaNewsList, DsaReportSummary, DsaSourceMeta, DsaStatus,
  DsaStockProfile,
} from '@/lib/dsaTypes'
import { DsaNewsLink, DsaSourceLine } from './SourceLine'
import {
  fmtAmount, fmtDsaTime, fmtPercent, fmtPrice, isRetryableDsaError,
  isTerminalTaskStatus, limitationText, priceTone, taskStatusText,
} from './format'

const PROFILE_HISTORY_DAYS = 30

function envelopeError(envelope: DsaEnvelope<unknown> | undefined, error: unknown): string | null {
  if (envelope?.error?.detail) return envelope.error.detail
  if (error instanceof ApiError) return error.message
  if (error instanceof Error) return error.message
  return error ? String(error) : null
}

function Card({
  title, icon, extra, children, testId, tone,
}: {
  title: string
  icon: ReactNode
  extra?: ReactNode
  children: ReactNode
  testId?: string
  tone?: 'warning'
}) {
  return (
    <section
      data-testid={testId}
      className={cn(
        'rounded-card border bg-surface',
        tone === 'warning' ? 'border-warning/40' : 'border-border',
      )}
    >
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-2.5">
        <div className="flex items-center gap-2 text-[13px] font-medium text-foreground">
          {icon}
          {title}
        </div>
        {extra}
      </header>
      <div className="px-4 py-3">{children}</div>
    </section>
  )
}

function Field({ label, value, tone }: { label: string; value: ReactNode; tone?: string }) {
  return (
    <div className="flex items-baseline justify-between gap-3 py-0.5">
      <span className="text-[11px] text-muted">{label}</span>
      <span className={cn('font-mono text-[12px] text-foreground', tone)}>{value}</span>
    </div>
  )
}

function Limitations({ codes }: { codes?: string[] }) {
  if (!codes?.length) return null
  return (
    <ul className="mt-2 space-y-1">
      {codes.map(code => (
        <li key={code} className="flex items-start gap-1.5 text-[11px] leading-4 text-warning">
          <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" />
          <span>{limitationText(code)}</span>
        </li>
      ))}
    </ul>
  )
}

function StatusBanner({
  status, loading, error, onRetry,
}: {
  status: DsaStatus | null
  loading: boolean
  error: string | null
  onRetry: () => void
}) {
  if (loading && !status) {
    return (
      <div data-testid="dsa-status-banner" className="rounded-card border border-border bg-surface px-4 py-3 text-[12px] text-muted">
        <span className="inline-flex items-center gap-2">
          <Loader2 className="h-3.5 w-3.5 animate-spin" /> 正在探测 DSA 服务...
        </span>
      </div>
    )
  }
  if (error || !status) {
    return (
      <div data-testid="dsa-status-error" className="rounded-card border border-warning/40 bg-warning/[0.06] px-4 py-3">
        <div className="flex items-center gap-2 text-[13px] font-medium text-warning">
          <ServerOff className="h-4 w-4" /> 无法读取 DSA 状态
        </div>
        <p className="mt-1 text-[12px] leading-5 text-secondary">
          {error ?? 'TSP 后端没有返回 DSA 状态'}。请确认 TSP 后端可用, 并检查 DSA_BASE_URL 配置。
        </p>
        <button onClick={onRetry} className="mt-2 inline-flex items-center gap-1 rounded-btn border border-border px-2 py-1 text-[11px] text-secondary hover:text-foreground">
          <RefreshCw className="h-3 w-3" /> 重新探测
        </button>
      </div>
    )
  }

  const healthy = status.configured && status.reachable
  return (
    <div
      data-testid="dsa-status-banner"
      className={cn(
        'rounded-card border px-4 py-3',
        healthy ? 'border-accent/25 bg-accent/[0.05]' : 'border-warning/40 bg-warning/[0.06]',
      )}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 text-[13px] font-medium">
          {healthy
            ? <Bot className="h-4 w-4 text-accent" />
            : <ServerOff className="h-4 w-4 text-warning" />}
          <span className={healthy ? 'text-foreground' : 'text-warning'}>
            {healthy ? '已连接 DSA' : 'DSA 当前不可用'}
          </span>
          <span className="font-mono text-[11px] text-secondary">{status.base_url}</span>
          {healthy && (
            <span className="rounded-full border border-accent/30 bg-accent/10 px-1.5 py-0.5 text-[10px] text-accent">
              健康: {status.health_status ?? 'ok'}
            </span>
          )}
        </div>
        <button onClick={onRetry} className="inline-flex items-center gap-1 rounded-btn border border-border px-2 py-1 text-[11px] text-secondary hover:text-foreground">
          <RefreshCw className="h-3 w-3" /> 重新探测
        </button>
      </div>
      <p className="mt-1.5 text-[11px] leading-4 text-secondary">
        本页资讯与 AI 分析均由独立部署的 daily_stock_analysis (DSA) 生成, 经 TSP 只读代理转发,
        不是 TSP 自有行情或策略数据。探测时间 {fmtDsaTime(status.checked_at)}。
      </p>
      {!healthy && (
        <p data-testid="dsa-unreachable-hint" className="mt-1 text-[11px] leading-4 text-warning">
          {status.detail || 'DSA 未配置或不可达'}。请启动 DSA 服务 (默认 http://127.0.0.1:8001),
          或在 TSP 环境变量中设置 DSA_BASE_URL 后重启后端。
        </p>
      )}
    </div>
  )
}

function useDsaStatusQuery() {
  const query = useQuery({
    queryKey: QK.dsaStatus,
    queryFn: api.dsaStatus,
    staleTime: 15_000,
    retry: false,
    refetchOnWindowFocus: false,
  })
  const error = query.isError
    ? envelopeError(undefined, query.error) ?? '读取 DSA 状态失败'
    : null
  return { statusData: query.data ?? null, loading: query.isLoading, error, query }
}

function QuoteCard({ profile, source }: { profile: DsaStockProfile; source: DsaSourceMeta }) {
  const quote = profile.quote.data
  if (!quote) {
    return (
      <Card title="行情快照" icon={<TrendingUp className="h-4 w-4 text-muted" />} testId="dsa-quote-card">
        <p className="text-[12px] text-secondary">DSA 没有返回这只股票的实时行情。</p>
        <Limitations codes={profile.quote.limitations} />
        <DsaSourceLine source={source} />
      </Card>
    )
  }
  const change = quote.change_percent
  return (
    <Card
      title="行情快照"
      icon={<TrendingUp className="h-4 w-4 text-muted" />}
      testId="dsa-quote-card"
      extra={<span className="text-[11px] text-muted">{quote.stock_name ?? profile.canonical_code}</span>}
    >
      <div className="flex flex-wrap items-end gap-x-6 gap-y-2">
        <div>
          <div className={cn('font-mono text-2xl font-semibold', priceTone(change))}>{fmtPrice(quote.current_price)}</div>
          <div className={cn('mt-0.5 flex items-center gap-1 font-mono text-[12px]', priceTone(change))}>
            {change != null && change > 0 ? <TrendingUp className="h-3 w-3" /> : null}
            {change != null && change < 0 ? <TrendingDown className="h-3 w-3" /> : null}
            <span>{fmtPercent(change)}</span>
          </div>
        </div>
        <div className="grid flex-1 grid-cols-2 gap-x-6 gap-y-0.5 sm:grid-cols-3 lg:grid-cols-4">
          <Field label="开盘" value={fmtPrice(quote.open)} />
          <Field label="最高" value={fmtPrice(quote.high)} />
          <Field label="最低" value={fmtPrice(quote.low)} />
          <Field label="昨收" value={fmtPrice(quote.prev_close)} />
          <Field label="成交量" value={quote.volume == null ? '-' : `${fmtAmount(quote.volume)} 股`} />
          <Field label="成交额" value={fmtAmount(quote.amount)} />
        </div>
      </div>
      <div className="mt-3 border-t border-border pt-2">
        <DsaSourceLine
          source={source}
          generatedAt={quote.update_time ?? profile.as_of}
          generatedLabel="行情时间"
        />
      </div>
    </Card>
  )
}

function ReportSummaryBlock({ report }: { report: DsaAnalysisReport }) {
  const summary: DsaReportSummary = report.summary ?? {}
  const strategy = report.strategy
  const structured = report.structured_report
  const thesis = structured?.thesis
  return (
    <div className="space-y-3">
      <div className="grid gap-x-6 gap-y-1 sm:grid-cols-2">
        <Field label="结论" value={summary.analysis_summary || '-'} />
        <Field label="操作建议" value={summary.action_label || summary.operation_advice || '-'} />
        <Field label="趋势预测" value={summary.trend_prediction || '-'} />
        <Field
          label="情绪"
          value={summary.sentiment_label
            ? `${summary.sentiment_label}${summary.sentiment_score == null ? '' : ` (${summary.sentiment_score})`}`
            : (summary.sentiment_score == null ? '-' : String(summary.sentiment_score))}
        />
        {strategy && (
          <>
            <Field label="理想买入" value={strategy.ideal_buy || '-'} />
            <Field label="第二买入" value={strategy.secondary_buy || '-'} />
            <Field label="止损" value={strategy.stop_loss || '-'} />
            <Field label="止盈" value={strategy.take_profit || '-'} />
          </>
        )}
      </div>
      {thesis?.summary && (
        <p className="rounded-btn bg-elevated/60 px-2.5 py-2 text-[12px] leading-5 text-secondary">
          <span className="text-foreground">研究论点: </span>{thesis.summary}
        </p>
      )}
      {report.details?.news_content && (
        <div className="text-[12px] leading-5 text-secondary">
          <div className="mb-0.5 text-[11px] text-muted">DSA 新闻摘要</div>
          <p className="whitespace-pre-wrap">{report.details.news_content}</p>
        </div>
      )}
      {report.details?.empty_news_disclosure && (
        <p className="text-[11px] text-warning">{report.details.empty_news_disclosure}</p>
      )}
    </div>
  )
}

function ReportCard({
  envelope, news, onClose,
}: {
  envelope: DsaEnvelope<DsaAnalysisReport> | undefined
  news: DsaEnvelope<DsaNewsList> | undefined
  onClose: () => void
}) {
  const report = envelope?.data ?? null
  const error = envelope?.error?.detail ?? null
  return (
    <Card
      title="DSA 完整分析报告"
      icon={<Sparkles className="h-4 w-4 text-accent" />}
      testId="dsa-report-card"
      extra={<button onClick={onClose} className="text-[11px] text-muted hover:text-foreground">收起</button>}
    >
      {error && <p className="text-[12px] text-warning">DSA 返回错误: {error}</p>}
      {!report && !error && <p className="text-[12px] text-muted">加载报告中...</p>}
      {report && envelope && (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-2 text-[12px]">
            <span className="font-medium text-foreground">{report.meta.stock_name ?? report.meta.stock_code}</span>
            <span className="font-mono text-[11px] text-muted">{report.meta.stock_code}</span>
            <span className="text-[11px] text-muted">报告类型 {report.meta.report_type ?? '-'}</span>
            {report.meta.model_used && <span className="text-[11px] text-muted">模型 {report.meta.model_used}</span>}
          </div>
          <ReportSummaryBlock report={report} />
          <DsaSourceLine source={envelope.source} generatedAt={report.meta.created_at} generatedLabel="报告生成时间" />

          <div className="border-t border-border pt-2">
            <div className="mb-1 flex items-center gap-1.5 text-[11px] text-muted">
              <Newspaper className="h-3 w-3" /> 本报告关联资讯
            </div>
            {news?.error && <p className="text-[11px] text-warning">资讯读取失败: {news.error.detail}</p>}
            {news?.data && news.data.items.length === 0 && (
              <p className="text-[11px] text-muted">DSA 没有为该报告保存关联资讯。</p>
            )}
            {news?.data && news.data.items.length > 0 && (
              <ul className="space-y-1.5">
                {news.data.items.map((item, index) => (
                  <li key={`${item.title}-${index}`} className="text-[11px] leading-4">
                    <DsaNewsLink title={item.title} url={item.url} />
                    <div className="text-muted">
                      {[item.source_name || item.source, item.published_at ? fmtDsaTime(item.published_at) : null]
                        .filter(Boolean).join(' | ') || 'DSA 未提供来源时间'}
                    </div>
                  </li>
                ))}
              </ul>
            )}
            {news?.data && <div className="mt-1"><DsaSourceLine source={news.source} generatedAt={news.data.items[0]?.published_at} generatedLabel="最新资讯时间" testId="dsa-report-news-source" /></div>}
          </div>
        </div>
      )}
    </Card>
  )
}

function IntelligenceCard({ profile, source }: { profile: DsaStockProfile; source: DsaSourceMeta }) {
  const items: DsaIntelligenceItem[] = profile.intelligence.items ?? []
  return (
    <Card
      title="DSA 资讯情报"
      icon={<Newspaper className="h-4 w-4 text-muted" />}
      testId="dsa-intelligence-card"
      extra={<span className="text-[11px] text-muted">{items.length} 条</span>}
    >
      {items.length === 0 ? (
        <p className="text-[12px] text-secondary">DSA 没有返回这只股票的资讯情报。</p>
      ) : (
        <ul className="space-y-3">
          {items.map((item, index) => (
            <li key={`${item.id ?? item.title}-${index}`} className="border-b border-border/60 pb-2 last:border-0 last:pb-0">
              <DsaNewsLink title={item.title} url={item.url} />
              {item.summary && (
                <p className="mt-0.5 line-clamp-2 text-[11px] leading-4 text-secondary">{item.summary}</p>
              )}
              <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[10px] text-muted">
                <span>{item.source_name || item.source || item.source_type || 'DSA 情报'}</span>
                {item.published_at && <><span className="text-border">|</span><span>发布 {fmtDsaTime(item.published_at)}</span></>}
                {item.fetched_at && <><span className="text-border">|</span><span>抓取 {fmtDsaTime(item.fetched_at)}</span></>}
                {item.scope_value && <><span className="text-border">|</span><span className="font-mono">{item.scope_value}</span></>}
              </div>
            </li>
          ))}
        </ul>
      )}
      <Limitations codes={profile.intelligence.limitations} />
      <div className="mt-3 border-t border-border pt-2">
        <DsaSourceLine source={source} generatedAt={profile.as_of} generatedLabel="档案生成时间" />
      </div>
    </Card>
  )
}

function reportKey(item: DsaHistoryItem): string | number | null {
  if (item.id != null) return item.id
  return item.query_id ?? null
}

export function DsaAnalysisPage() {
  const qc = useQueryClient()
  const [codeInput, setCodeInput] = useState('')
  const [code, setCode] = useState('')
  const [selectedReport, setSelectedReport] = useState<string | number | null>(null)
  const [analyzeTaskId, setAnalyzeTaskId] = useState<string | null>(null)
  const [triggerError, setTriggerError] = useState<string | null>(null)

  const { statusData, loading: statusLoading, error: statusError } = useDsaStatusQuery()
  const dsaDown = Boolean(statusData && (!statusData.configured || !statusData.reachable))

  const profileQuery = useQuery({
    queryKey: QK.dsaProfile(code, PROFILE_HISTORY_DAYS),
    queryFn: () => api.dsaProfile(code, PROFILE_HISTORY_DAYS),
    enabled: Boolean(code) && !dsaDown,
    // 首次加载可能贴着后端超时上限回来, 只对超时/5xx 自动重试一次;
    // 白名单拒绝 (403), 参数错误和 DSA 业务错误重试也不会成功.
    retry: (failureCount, error) => failureCount < 1 && isRetryableDsaError(error),
    retryDelay: 1_500,
    staleTime: 30_000,
  })
  const profileEnvelope = profileQuery.data
  const profile = profileEnvelope?.data ?? null
  const profileError = envelopeError(profileEnvelope, profileQuery.error)

  const reportQuery = useQuery({
    queryKey: QK.dsaReport(selectedReport ?? ''),
    queryFn: () => api.dsaReport(selectedReport!),
    enabled: selectedReport != null && !dsaDown,
    retry: false,
    staleTime: 120_000,
  })
  const newsQuery = useQuery({
    queryKey: QK.dsaReportNews(selectedReport ?? ''),
    queryFn: () => api.dsaReportNews(selectedReport!, 20),
    enabled: selectedReport != null && !dsaDown,
    retry: false,
    staleTime: 120_000,
  })

  const analyzeMutation = useMutation({
    mutationFn: () => api.dsaAnalyze({ stock_code: code }),
    onSuccess: envelope => {
      if (envelope.error) {
        setTriggerError(`DSA 拒绝了分析请求: ${envelope.error.detail}`)
        return
      }
      const taskId = envelope.data?.task_id
      if (!taskId) {
        setTriggerError('DSA 没有返回任务 ID')
        return
      }
      setTriggerError(null)
      setAnalyzeTaskId(taskId)
    },
    onError: error => setTriggerError(envelopeError(undefined, error) ?? '触发分析失败'),
  })

  const taskQuery = useQuery({
    queryKey: QK.dsaTask(analyzeTaskId ?? ''),
    queryFn: () => api.dsaTask(analyzeTaskId!),
    enabled: Boolean(analyzeTaskId) && !dsaDown,
    refetchInterval: query => {
      const status = query.state.data?.data?.status
      return isTerminalTaskStatus(status) ? false : 3_000
    },
    retry: false,
  })
  const task = taskQuery.data?.data ?? null
  const taskError = taskQuery.data?.error?.detail ?? null

  useEffect(() => {
    if (!analyzeTaskId) return
    if (task?.status === 'completed') {
      toast('DSA 分析已完成, 正在刷新结果', 'success')
      setAnalyzeTaskId(null)
      void qc.invalidateQueries({ queryKey: QK.dsaProfile(code, PROFILE_HISTORY_DAYS) })
    } else if (task?.status === 'failed') {
      setTriggerError(`DSA 分析失败: ${task.error || 'DSA 未返回原因'}`)
      // 结束这次任务, 让用户可以直接重试; 失败原因保留在 triggerError.
      setAnalyzeTaskId(null)
    }
  }, [analyzeTaskId, task?.status, task?.error, qc, code])

  const submit = () => {
    const next = codeInput.trim().toUpperCase()
    if (!next) return
    if (!/^[A-Za-z0-9._-]{1,32}$/.test(next)) {
      toast('股票代码格式不正确, 只允许字母、数字、点和连字符', 'error')
      return
    }
    setCode(next)
    setSelectedReport(null)
    setAnalyzeTaskId(null)
    setTriggerError(null)
  }

  const latest = profile?.research.data?.latest_report ?? null
  const recentReports = useMemo(
    () => (profile?.research.data?.recent_reports ?? []).filter(item => reportKey(item) != null),
    [profile],
  )
  const intelligenceItems = profile?.intelligence.items ?? []

  return (
    <>
      <PageHeader
        title="个股资讯与 AI 分析"
        subtitle="外部数据源: daily_stock_analysis (DSA) - 经 TSP 只读代理访问 - 与 TSP 自有行情/策略数据分开标注"
      />
      <div className="mx-auto w-full max-w-[1180px] space-y-4 px-6 py-5">
        <StatusBanner
          status={statusData}
          loading={statusLoading}
          error={statusError}
          onRetry={() => void qc.invalidateQueries({ queryKey: QK.dsaStatus })}
        />

        <form
          data-testid="dsa-stock-form"
          onSubmit={event => { event.preventDefault(); submit() }}
          className="flex flex-wrap items-center gap-2"
        >
          <div className="relative w-full max-w-xs">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted" />
            <input
              data-testid="dsa-stock-input"
              value={codeInput}
              onChange={event => setCodeInput(event.target.value)}
              placeholder="输入股票代码, 如 600519 或 600519.SH"
              aria-label="股票代码"
              className="w-full rounded-input border border-border bg-elevated py-1.5 pl-8 pr-2 text-[12px] text-foreground outline-none placeholder:text-muted focus:border-accent/60"
            />
          </div>
          <button
            type="submit"
            disabled={!codeInput.trim()}
            className="rounded-btn border border-accent/40 bg-accent/10 px-3 py-1.5 text-[12px] font-medium text-accent hover:bg-accent/15 disabled:cursor-not-allowed disabled:opacity-40"
          >
            查询 DSA
          </button>
          <span className="text-[10px] text-muted">
            代码原样转给 DSA (支持 A 股/港股/美股代码格式); 页面不写回 TSP 数据。
          </span>
        </form>

        {!code && (
          <div data-testid="dsa-empty-prompt">
            <EmptyState
              icon={Newspaper}
              title="输入股票代码查看 DSA 资讯与 AI 分析"
              hint="本页展示独立部署的 daily_stock_analysis 生成的行情快照、历史 AI 报告与资讯情报。数据来源会在每条结果上标注 DSA 服务地址与生成时间。"
            />
          </div>
        )}

        {code && dsaDown && (
          <Card title="DSA 不可用, 无法查询" icon={<ServerOff className="h-4 w-4 text-warning" />} tone="warning">
            <p className="text-[12px] leading-5 text-secondary">
              TSP 后端无法连接 DSA ({statusData?.base_url}). 请确认 DSA 容器运行在 127.0.0.1:8001,
              或把 TSP 的 DSA_BASE_URL 指向正确地址后重启后端。当前不会回退到 TSP 自有数据, 以免把两套口径混在一起。
            </p>
            {statusData?.detail && <p className="mt-1 text-[11px] text-warning">{statusData.detail}</p>}
          </Card>
        )}

        {code && !dsaDown && profileQuery.failureCount > 0 && profileQuery.isFetching && (
          <p data-testid="dsa-profile-retrying" className="px-1 text-[11px] text-muted">
            首次加载较慢, 正在重试...
          </p>
        )}

        {code && !dsaDown && profileQuery.isLoading && (
          <Card title={`正在从 DSA 读取 ${code}`} icon={<Loader2 className="h-4 w-4 animate-spin text-muted" />}>
            <p className="text-[12px] text-muted">行情、历史报告与资讯情报加载中...</p>
          </Card>
        )}

        {code && !dsaDown && !profileQuery.isLoading && profileError && (
          <Card title="DSA 返回错误" icon={<AlertTriangle className="h-4 w-4 text-warning" />} tone="warning" testId="dsa-profile-error">
            <p className="text-[12px] leading-5 text-secondary">{profileError}</p>
            <Limitations codes={profileEnvelope?.data?.quote.limitations} />
            <button
              onClick={() => void profileQuery.refetch()}
              className="mt-2 inline-flex items-center gap-1 rounded-btn border border-border px-2 py-1 text-[11px] text-secondary hover:text-foreground"
            >
              <RefreshCw className="h-3 w-3" /> 重试
            </button>
          </Card>
        )}

        {code && !dsaDown && profile && profileEnvelope && (
          <>
            <QuoteCard profile={profile} source={profileEnvelope.source} />

            <Card
              title="AI 分析结果"
              icon={<Sparkles className="h-4 w-4 text-accent" />}
              testId="dsa-analysis-card"
              extra={
                <button
                  data-testid="dsa-trigger-analysis"
                  onClick={() => analyzeMutation.mutate()}
                  disabled={analyzeMutation.isPending || Boolean(analyzeTaskId)}
                  className="inline-flex items-center gap-1 rounded-btn border border-accent/40 bg-accent/10 px-2 py-1 text-[11px] font-medium text-accent hover:bg-accent/15 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  {analyzeMutation.isPending ? <Loader2 className="h-3 w-3 animate-spin" /> : <Sparkles className="h-3 w-3" />}
                  让 DSA 分析
                </button>
              }
            >
              {triggerError && (
                <p data-testid="dsa-trigger-error" className="mb-2 rounded-btn border border-warning/30 bg-warning/[0.06] px-2 py-1.5 text-[11px] leading-4 text-warning">
                  {triggerError}
                </p>
              )}
              {(analyzeTaskId || task) && (
                <div data-testid="dsa-task-progress" className="mb-3 rounded-btn border border-border bg-elevated/60 px-2.5 py-2">
                  <div className="flex items-center justify-between text-[11px]">
                    <span className="text-secondary">
                      DSA 任务 {task?.task_id ?? analyzeTaskId} · {taskStatusText(task?.status)}
                    </span>
                    <span className="font-mono text-muted">{task?.progress == null ? '' : `${task.progress}%`}</span>
                  </div>
                  {task?.progress != null && (
                    <div className="mt-1 h-1 overflow-hidden rounded-full bg-border">
                      <div className="h-full bg-accent transition-all" style={{ width: `${Math.max(0, Math.min(100, task.progress))}%` }} />
                    </div>
                  )}
                  {taskError && <p className="mt-1 text-[11px] text-warning">{taskError}</p>}
                </div>
              )}

              {latest ? (
                <div className="space-y-2">
                  <div className="text-[12px] text-secondary">
                    <div className="text-[13px] font-medium text-foreground">
                      {latest.analysis_summary || 'DSA 历史分析'}
                    </div>
                    <div className="mt-1 flex flex-wrap gap-x-4 gap-y-0.5 text-[11px] text-muted">
                      <span>建议 {latest.action_label || latest.operation_advice || '-'}</span>
                      <span>趋势 {latest.trend_prediction || '-'}</span>
                      {latest.sentiment_score != null && <span>情绪分 {latest.sentiment_score}</span>}
                      {latest.model_used && <span>模型 {latest.model_used}</span>}
                    </div>
                  </div>
                  <DsaSourceLine source={profileEnvelope.source} generatedAt={latest.created_at} generatedLabel="报告生成时间" />
                </div>
              ) : (
                <div className="space-y-1">
                  <p className="text-[12px] text-secondary">DSA 还没有这只股票的分析报告。</p>
                  <Limitations codes={profile.research.limitations} />
                  <p className="text-[11px] text-muted">
                    点击右上角「让 DSA 分析」会让 DSA 异步生成一份报告; 结果和费用均由 DSA 侧承担,
                    TSP 只负责展示。若 DSA 未配置 LLM, 会在这里显示 DSA 返回的错误。
                  </p>
                </div>
              )}

              {recentReports.length > 0 && (
                <div className="mt-3 border-t border-border pt-2">
                  <div className="mb-1 text-[11px] text-muted">DSA 历史报告 ({recentReports.length})</div>
                  <ul className="space-y-1">
                    {recentReports.map(item => {
                      const key = reportKey(item)
                      if (key == null) return null
                      const active = String(key) === String(selectedReport)
                      return (
                        <li key={String(key)}>
                          <button
                            onClick={() => setSelectedReport(active ? null : key)}
                            className={cn(
                              'w-full rounded-btn px-2 py-1 text-left transition-colors',
                              active ? 'bg-accent/10 text-foreground' : 'hover:bg-elevated text-secondary',
                            )}
                          >
                            <span className="mr-2 font-mono text-[10px] text-muted">{fmtDsaTime(item.created_at)}</span>
                            <span className="text-[12px]">{item.analysis_summary || item.operation_advice || '无摘要'}</span>
                          </button>
                        </li>
                      )
                    })}
                  </ul>
                </div>
              )}
            </Card>

            {selectedReport != null && (
              <ReportCard
                envelope={reportQuery.data}
                news={newsQuery.data}
                onClose={() => setSelectedReport(null)}
              />
            )}

            <IntelligenceCard profile={profile} source={profileEnvelope.source} />

            <p className="px-1 text-[10px] leading-4 text-muted">
              数据来源: daily_stock_analysis v1 API ({profileEnvelope.source.base_url}).
              本页不写入 TSP 数据, 也不会调用 DSA 的配置修改、删除或告警增删改接口;
              这些请求会被 TSP 只读代理直接拒绝。资讯数量: {intelligenceItems.length} 条。
            </p>
          </>
        )}
      </div>
    </>
  )
}
