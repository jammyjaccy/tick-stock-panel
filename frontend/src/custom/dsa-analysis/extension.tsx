import { lazy } from 'react'
import { Newspaper } from 'lucide-react'
import type { FrontendExtension } from '@/extensions/types'

const Page = lazy(() => import('./Page').then(module => ({ default: module.DsaAnalysisPage })))

/**
 * 个股资讯与 AI 分析 (DSA) - L2 前端扩展.
 *
 * 入口只展示 DSA 提供的外部数据; 页面挂在现有 Layout 下, 与全站登录门禁一致:
 * 未登录时布局里的请求返回 401, 全局拦截器会跳到 /login.
 * 删除本目录即可整体卸载, 不影响 TSP 现有页面与路由.
 */
const extension: FrontendExtension = {
  id: 'official.dsa-analysis',
  apiVersion: 1,
  routes: [{ id: 'dsa-analysis', path: '/stock-intel', component: Page }],
  navigation: [{ id: 'dsa-analysis', routeId: 'dsa-analysis', label: '个股资讯', icon: Newspaper }],
}

export default extension
