// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api, ApiError } from '@/lib/api'
import type { DsaEnvelope, DsaSourceMeta, DsaStatus, DsaStockProfile } from '@/lib/dsaTypes'
import { DsaAnalysisPage } from './Page'

vi.mock('@/components/Toast', () => ({ toast: vi.fn() }))

const STATUS: DsaStatus = {
  configured: true,
  base_url: 'http://127.0.0.1:8001',
  reachable: true,
  auth_required: false,
  health_status: 'ok',
  detail: '',
  checked_at: '2026-12-03T12:30:00+08:00',
}

const SOURCE: DsaSourceMeta = {
  service: 'daily_stock_analysis',
  base_url: 'http://127.0.0.1:8001',
  path: '/api/v1/stocks/600519/profile',
  upstream_status: 200,
  fetched_at: '2026-12-03T12:31:00+08:00',
}

const PROFILE: DsaStockProfile = {
  requested_code: '600519',
  canonical_code: '600519',
  market: 'cn',
  as_of: '2026-12-03T12:29:05+08:00',
  quote: {
    status: 'fresh',
    data: {
      stock_code: '600519',
      stock_name: '贵州茅台',
      current_price: 1477.5,
      change_percent: -0.29,
      open: 1477.02,
      high: 1482.95,
      low: 1466,
      prev_close: 1481.78,
      volume: 1_526_900,
      amount: 2_250_360_160,
      update_time: '2026-12-03T12:29:02',
    },
    limitations: [],
  },
  history: { status: 'fresh', data: [], limitations: [] },
  research: {
    status: 'unavailable',
    data: { latest_report: null, recent_reports: [], structured_report: null },
    limitations: ['no_reports'],
  },
  intelligence: {
    status: 'fresh',
    items: [
      {
        id: 7,
        source_name: '财联社',
        title: '茅台发布三季度经营数据',
        summary: '公司披露三季度主要经营数据, 收入保持增长。',
        url: 'https://example.com/news/1',
        published_at: '2026-12-03T09:10:00',
        fetched_at: '2026-12-03T09:12:00',
      },
    ],
    limitations: [],
  },
}

function envelope<T>(data: T, source: Partial<DsaSourceMeta> = {}): DsaEnvelope<T> {
  return { source: { ...SOURCE, ...source }, data, error: null }
}

let host: HTMLDivElement
let root: Root
let client: QueryClient

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } })
  vi.spyOn(api, 'dsaStatus').mockResolvedValue(STATUS)
  vi.spyOn(api, 'dsaProfile').mockResolvedValue(envelope(PROFILE))
})

afterEach(async () => {
  await act(async () => root.unmount())
  client.clear()
  host.remove()
  vi.restoreAllMocks()
})

async function settle() {
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 30)) })
}

/** 轮询到条件成立, 用于等自动重试 (retryDelay 1.5s) 完成. */
async function waitFor(check: () => boolean, timeoutMs = 4_000) {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    if (check()) return
    await settle()
  }
  throw new Error('等待状态变化超时')
}

async function render() {
  await act(async () => {
    root.render(
      <QueryClientProvider client={client}>
        <DsaAnalysisPage />
      </QueryClientProvider>,
    )
  })
  await settle()
}

async function queryStock(code: string) {
  const input = host.querySelector('[data-testid="dsa-stock-input"]') as HTMLInputElement
  const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')!.set!
  await act(async () => {
    setter.call(input, code)
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
  const form = host.querySelector('[data-testid="dsa-stock-form"]') as HTMLFormElement
  await act(async () => {
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
  })
  await settle()
}

describe('DsaAnalysisPage', () => {
  it('shows DSA source address and generation time on results', async () => {
    await render()
    expect(host.textContent).toContain('已连接 DSA')
    expect(host.textContent).toContain('http://127.0.0.1:8001')

    await queryStock('600519')

    expect(api.dsaProfile).toHaveBeenCalledWith('600519', 30)
    expect(host.textContent).toContain('1477.50')
    expect(host.textContent).toContain('-0.29%')
    expect(host.textContent).toContain('贵州茅台')

    // 资讯条目与对应 DSA 来源/发布时间
    expect(host.textContent).toContain('茅台发布三季度经营数据')
    expect(host.textContent).toContain('财联社')
    expect(host.textContent).toContain('发布 2026-12-03 09:10')

    // 来源标注: 服务地址 + 拉取时间, 让用户区分 DSA 与 TSP 自有数据
    const sourceLines = host.querySelectorAll('[data-testid="dsa-source-line"]')
    expect(sourceLines.length).toBeGreaterThan(0)
    expect(sourceLines[0].textContent).toContain('来源 DSA')
    expect(sourceLines[0].textContent).toContain('http://127.0.0.1:8001')
    expect(sourceLines[0].textContent).toContain('拉取 2026-12-03 12:31:00 (北京时间)')
  })

  it('explains missing reports instead of showing a blank analysis panel', async () => {
    await render()
    await queryStock('600519')

    expect(host.textContent).toContain('DSA 还没有这只股票的分析报告')
    expect(host.textContent).toContain('DSA 侧还没有这只股票的分析记录')
  })

  it('shows a clear hint when DSA is unreachable', async () => {
    vi.mocked(api.dsaStatus).mockResolvedValue({
      ...STATUS,
      reachable: false,
      health_status: null,
      detail: '无法连接 DSA (http://127.0.0.1:8001): ConnectError',
    })
    await render()

    expect(host.querySelector('[data-testid="dsa-unreachable-hint"]')?.textContent)
      .toContain('DSA_BASE_URL')
    expect(host.textContent).toContain('DSA 当前不可用')

    await queryStock('600519')
    // 状态不可达时仍给出清晰说明, 且不发分析请求
    expect(host.textContent).toContain('TSP 后端无法连接 DSA')
    expect(api.dsaProfile).not.toHaveBeenCalled()
  })

  it('renders the latest report with its DSA generation time', async () => {
    vi.mocked(api.dsaProfile).mockResolvedValue(envelope({
      ...PROFILE,
      research: {
        status: 'fresh',
        data: {
          latest_report: {
            id: 11,
            stock_code: '600519',
            stock_name: '贵州茅台',
            analysis_summary: '基本面稳健, 关注动销',
            operation_advice: '持有',
            action_label: '持有',
            trend_prediction: '震荡偏强',
            sentiment_score: 68,
            model_used: 'deepseek-chat',
            created_at: '2026-12-03T10:00:00',
          },
          recent_reports: [],
          structured_report: null,
        },
        limitations: [],
      },
    }))
    await render()
    await queryStock('600519')

    expect(host.textContent).toContain('基本面稳健, 关注动销')
    expect(host.textContent).toContain('报告生成时间 2026-12-03 10:00:00')
    expect(host.textContent).toContain('模型 deepseek-chat')
  })

  it('shows the DSA error when analysis trigger is rejected', async () => {
    vi.spyOn(api, 'dsaAnalyze').mockResolvedValue({
      source: { ...SOURCE, path: '/api/v1/analysis/analyze', upstream_status: 500 },
      data: null,
      error: { status: 500, detail: 'backend_not_configured' },
    })
    await render()
    await queryStock('600519')

    const trigger = host.querySelector('[data-testid="dsa-trigger-analysis"]') as HTMLButtonElement
    await act(async () => { trigger.click() })
    await settle()

    expect(host.querySelector('[data-testid="dsa-trigger-error"]')?.textContent)
      .toContain('backend_not_configured')
  })

  it('allows retrying after a failed DSA task and keeps the DSA error', async () => {
    vi.spyOn(api, 'dsaAnalyze').mockResolvedValue(
      envelope(
        { task_id: 'task-1', status: 'pending' },
        { path: '/api/v1/analysis/analyze', upstream_status: 202 },
      ),
    )
    vi.spyOn(api, 'dsaTask').mockResolvedValue(
      envelope(
        { task_id: 'task-1', status: 'failed', progress: 94, error: 'LLM API Key 未配置' },
        { path: '/api/v1/analysis/status/task-1' },
      ),
    )
    await render()
    await queryStock('600519')

    const trigger = host.querySelector('[data-testid="dsa-trigger-analysis"]') as HTMLButtonElement
    await act(async () => { trigger.click() })
    await settle()

    expect(host.querySelector('[data-testid="dsa-trigger-error"]')?.textContent)
      .toContain('LLM API Key 未配置')
    // 任务结束后应立即允许重试, 不能永久禁用按钮
    const retry = host.querySelector('[data-testid="dsa-trigger-analysis"]') as HTMLButtonElement
    expect(retry.disabled).toBe(false)
  })

  it('retries the profile once when the first attempt times out', async () => {
    vi.mocked(api.dsaProfile)
      .mockRejectedValueOnce(new ApiError('DSA 响应超时 (45s)', 504))
      .mockResolvedValue(envelope(PROFILE))

    await render()
    await queryStock('600519')

    // 重试期间只提示"首次加载较慢", 不提前展示错误卡片
    await waitFor(() => Boolean(host.querySelector('[data-testid="dsa-profile-retrying"]')))
    expect(host.querySelector('[data-testid="dsa-profile-error"]')).toBeNull()

    await waitFor(() => (host.textContent ?? '').includes('贵州茅台'))
    expect(api.dsaProfile).toHaveBeenCalledTimes(2)
  })

  it('does not retry a profile request rejected by the DSA whitelist', async () => {
    vi.mocked(api.dsaProfile).mockRejectedValue(
      new ApiError('GET /api/v1/stocks/600519/profile 不在 DSA 只读白名单内', 403),
    )

    await render()
    await queryStock('600519')
    await waitFor(() => Boolean(host.querySelector('[data-testid="dsa-profile-error"]')))
    // 等过 retryDelay 再断言, 避免把"还没来得及重试"当成"不重试"
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 1_800)) })

    expect(api.dsaProfile).toHaveBeenCalledTimes(1)
    expect(host.textContent).toContain('不在 DSA 只读白名单内')
  })
})
