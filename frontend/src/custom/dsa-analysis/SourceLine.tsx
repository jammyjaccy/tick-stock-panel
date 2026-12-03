import { ExternalLink } from 'lucide-react'
import type { DsaSourceMeta } from '@/lib/dsaTypes'
import { fmtDsaFetchTime, fmtDsaTime } from './format'

/**
 * 来源标注条: 每条 DSA 结果都必须带上它.
 *
 * 显示服务地址 + 拉取时间, 并在有生成时间时同时显示生成时间,
 * 让用户一眼分辨"这是 DSA 提供的外部数据", 不是 TSP 自有行情或策略数据.
 */
export function DsaSourceLine({
  source,
  generatedAt,
  generatedLabel = '生成时间',
  testId = 'dsa-source-line',
}: {
  source: DsaSourceMeta
  /** DSA 自己的生成时间 (报告 meta.created_at / 资讯 published_at 等) */
  generatedAt?: string | null
  generatedLabel?: string
  testId?: string
}) {
  return (
    <div
      data-testid={testId}
      className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[10px] leading-4 text-muted"
    >
      <span className="inline-flex items-center gap-1 rounded-full border border-accent/30 bg-accent/10 px-1.5 py-0.5 font-medium text-accent">
        <span className="h-1.5 w-1.5 rounded-full bg-accent" />
        来源 DSA
      </span>
      <span className="font-mono text-secondary">{source.base_url}</span>
      <span className="text-border">|</span>
      <span>拉取 {fmtDsaFetchTime(source.fetched_at)}</span>
      {generatedAt && (
        <>
          <span className="text-border">|</span>
          <span>
            {generatedLabel} {fmtDsaTime(generatedAt)}
          </span>
        </>
      )}
      {source.upstream_status !== 200 && (
        <span className="text-warning">DSA HTTP {source.upstream_status}</span>
      )}
    </div>
  )
}

/** 资讯条目的外链: DSA 只提供原文地址, 新窗口打开并标注来源域名. */
export function DsaNewsLink({ title, url }: { title: string; url?: string | null }) {
  if (!url) return <span className="text-[13px] font-medium text-foreground">{title}</span>
  let host = ''
  try {
    host = new URL(url).hostname
  } catch { /* 非法链接按纯文本展示 */ }
  return (
    <a
      href={url}
      target="_blank"
      rel="noreferrer noopener"
      className="group inline-flex items-start gap-1 text-[13px] font-medium text-foreground hover:text-accent transition-colors"
    >
      <span>{title}</span>
      <ExternalLink className="mt-0.5 h-3 w-3 shrink-0 text-muted group-hover:text-accent" />
      {host && <span className="mt-0.5 shrink-0 text-[10px] font-normal text-muted">{host}</span>}
    </a>
  )
}
