// @vitest-environment jsdom
import { describe, expect, it } from 'vitest'
import { ApiError } from '@/lib/api'
import { isRetryableDsaError } from './format'

describe('isRetryableDsaError', () => {
  it('retries timeouts and network failures (ApiError status 0)', () => {
    // 后端 45s 读超时会回 504, 代理自身连不上 TSP 后端时 dsaProxy 抛 status 0.
    expect(isRetryableDsaError(new ApiError('DSA 请求超时 (60s)', 0))).toBe(true)
    expect(isRetryableDsaError(new ApiError('DSA 代理请求失败', 0))).toBe(true)
  })

  it('retries 5xx from the proxy or upstream', () => {
    expect(isRetryableDsaError(new ApiError('DSA 响应超时 (45s)', 504))).toBe(true)
    expect(isRetryableDsaError(new ApiError('DSA 拒绝了代理请求', 502))).toBe(true)
    expect(isRetryableDsaError(new ApiError('无法连接 DSA', 503))).toBe(true)
    expect(isRetryableDsaError(new ApiError('DSA 内部错误', 500))).toBe(true)
  })

  it('does not retry whitelist rejections or parameter errors', () => {
    // 403 是只读白名单拒绝, 404 是路径不存在, 400 是参数错误: 重试不会成功.
    expect(isRetryableDsaError(new ApiError('不在 DSA 只读白名单内', 403))).toBe(false)
    expect(isRetryableDsaError(new ApiError('请求体超过 64KB 上限', 413))).toBe(false)
    expect(isRetryableDsaError(new ApiError('股票代码非法', 400))).toBe(false)
    expect(isRetryableDsaError(new ApiError('Not Found', 404))).toBe(false)
    expect(isRetryableDsaError(new ApiError('会话过期', 401))).toBe(false)
  })

  it('retries plain errors without a status field', () => {
    // 浏览器 fetch 抛出的裸网络错误没有 status, 值得再试一次.
    expect(isRetryableDsaError(new TypeError('Failed to fetch'))).toBe(true)
    expect(isRetryableDsaError(null)).toBe(true)
    expect(isRetryableDsaError(undefined)).toBe(true)
    expect(isRetryableDsaError({ status: '504' })).toBe(true)
  })
})
