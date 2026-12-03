# 接入独立部署的 DSA 资讯与 AI 分析

本页说明 TSP 的「个股资讯与 AI 分析」入口如何对接独立部署的
[daily_stock_analysis](https://github.com/ZhuLinsen/daily_stock_analysis) (下称 DSA),
以及只读代理的边界、配置和验证方式。

## 1. 定位与数据归属

- DSA 是独立服务, 有自己的行情源、资讯来源、AI 模型和数据库; TSP 不复制它的数据,
  也不把 DSA 结果写入 TSP 的 K 线、策略、监控或缓存链路.
- TSP 只提供两件事:
  1. 后端只读代理 `/api/dsa/proxy`, 按白名单把请求转发给 DSA;
  2. 前端页面 `/stock-intel` (侧栏「个股资讯」) 展示 DSA 返回的行情快照、
     历史 AI 报告、资讯情报和 DSA 任务状态.
- 每条结果都带来源标注: DSA 服务地址 (`DSA_BASE_URL`)、TSP 拉取时间、
  DSA 自己的生成时间 (报告 `created_at` / 资讯 `published_at` / 行情 `update_time`).
  用户因此能分辨「这是 DSA 提供的外部数据」, 不会误认为是 TSP 自有数据.

## 2. 部署前提

1. DSA 已独立运行并可被 TSP 后端访问. 默认地址 `http://127.0.0.1:8001`,
   健康检查为 `GET /api/health`.
2. DSA 关闭管理员认证 (`/api/v1/auth/status` 返回 `authEnabled: false`).
   代理不带 DSA 会话, 若 DSA 开启认证, 分析类接口会被 DSA 拒绝, 页面会给出明确提示.
3. TSP 后端与 DSA 的网络可达性:
   - TSP 源码/桌面版在宿主机运行: 默认 `127.0.0.1:8001` 可用.
   - TSP 在 Docker 容器中运行: 容器内的 `127.0.0.1` 不是宿主机, 需要设置
     `DSA_BASE_URL=http://host.docker.internal:8001` (Linux 可改用宿主机内网地址),
     并确保 DSA 监听地址允许该来源访问.
4. 不需要修改 DSA 源码或容器; 本集成只消费 DSA 现有 v1 API.

## 3. 配置

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `DSA_BASE_URL` | `http://127.0.0.1:8001` | DSA 根地址, 必须是 http/https, 不允许带账号密码、查询串或片段. 末尾斜杠会自动去掉. |

地址在每次请求时读取, 但环境变量属于进程启动配置, 修改后需要重启 TSP 后端.
未配置或不可达时, 页面顶部显示「DSA 当前不可用」和服务地址, 并提示启动 DSA
或修正 `DSA_BASE_URL`; 不会回退到 TSP 自有数据, 也不会白屏.

## 4. 只读代理契约

### 4.1 端点

```text
GET  /api/dsa/status
GET  /api/dsa/proxy?path=<DSA 路径>&<DSA 查询参数...>
POST /api/dsa/proxy?path=<DSA 路径>        # JSON 请求体最多 64KB
```

`/api/dsa/status` 永远返回 200, 字段包括 `configured` / `reachable` /
`auth_required` / `health_status` / `detail` / `checked_at`, 供页面渲染状态提示.

`/api/dsa/proxy` 成功时的 envelope:

```json
{
  "source": {
    "service": "daily_stock_analysis",
    "base_url": "http://127.0.0.1:8001",
    "path": "/api/v1/stocks/600519/profile",
    "upstream_status": 200,
    "fetched_at": "2026-12-03T12:31:00+08:00"
  },
  "data": { "...": "DSA 原始响应" },
  "error": null
}
```

上游业务错误 (4xx/5xx) 同样返回 envelope, `error.detail` 使用 DSA 的
`message` / `detail`, 由页面就地展示. 代理自身的失败:
- 白名单拒绝: 403
- 请求体过大: 413, 非 JSON: 415
- DSA 不可达: 503, 超时: 504
- DSA 返回 401/403: 映射为 502, 避免前端误判为 TSP 会话过期而跳登录页

### 4.2 允许的方法与路径

只允许 `GET` 和 `POST`; 路径必须精确匹配下列模式 (fullmatch):

```text
GET  /api/health
GET  /api/v1/auth/status
GET  /api/v1/analysis/tasks
GET  /api/v1/analysis/tasks/{task_id}/flow
GET  /api/v1/analysis/status/{task_id}
GET  /api/v1/history
GET  /api/v1/history/stocks
GET  /api/v1/history/{record_id}
GET  /api/v1/history/{record_id}/(news|markdown|diagnostics|flow)
GET  /api/v1/stocks/watchlist
GET  /api/v1/stocks/{stock_code}/(profile|quote|history)
GET  /api/v1/agent/(status|models|skills)
GET  /api/v1/alerts/rules
GET  /api/v1/alerts/rules/{id}
GET  /api/v1/alerts/triggers
GET  /api/v1/alerts/notifications
GET  /api/v1/intelligence/items
GET  /api/v1/intelligence/sources
GET  /api/v1/intelligence/sources/templates
GET  /api/v1/data/(overview|capabilities)
POST /api/v1/analysis/analyze
```

`POST /api/v1/analysis/analyze` 是唯一开放的写风格端点: 它只让 DSA 创建一个
分析任务, 不修改 DSA 配置. 页面调用时固定 `async_mode=true`、`notify=false`,
避免触发 DSA 侧的推送通知. LLM 调用和费用由 DSA 侧承担.

### 4.3 明确拒绝的操作

以下请求不会到达 DSA, 直接返回 403:

- 配置写入: `PUT /api/v1/system/config`、`POST /api/v1/system/config`
- 删除: `DELETE /api/v1/history*`、历史按代码删除
- 告警增删改: `POST /api/v1/alerts/rules`、`PATCH` / `DELETE` 告警规则、
  `enable` / `disable` / `test`
- 其他写风格端点: Agent 对话 (`POST /api/v1/agent/chat`)、会话删除、
  情报来源创建/抓取、自选增删等
- 任意目标 URL、路径穿越 (`..`)、百分号编码、反斜杠、连续斜杠和非 `/api/` 前缀

### 4.4 安全边界

- 目标地址只来自 `DSA_BASE_URL`, 代理不接受调用方传入的目标 URL, 不存在开放转发.
- 不转发 TSP 的 Cookie / Authorization, 避免把 TSP 会话泄漏给 DSA.
- `follow_redirects=False`, 防止 DSA 侧 3xx 把请求带到白名单之外.
- `trust_env=False`, 本机回环请求不经过 `HTTP(S)_PROXY` 环境变量.
- 所有 `/api/dsa/*` 端点走 TSP 现有 `auth_middleware`: 已设密码时必须是有效会话,
  未设密码时仅本机/内网可访问; 与全站登录门禁一致.

## 5. 页面行为

侧栏入口「个股资讯」, 路由 `/stock-intel`, 页面标题「个股资讯与 AI 分析」.

- 输入股票代码 (如 `600519` 或 `600519.SH`), 代码原样转给 DSA.
- 行情快照: DSA 的 `GET /api/v1/stocks/{code}/profile` 返回的 quote 块.
- AI 分析结果: profile 的 research 块 (`latest_report` + 最近 5 份报告).
  点击某份报告会请求 `GET /api/v1/history/{id}` 与 `/news` 展示完整报告和关联资讯.
- 资讯情报: profile 的 intelligence 块; DSA 没有资讯时展示 DSA 的 limitation 说明.
- 「让 DSA 分析」按钮: 触发 `POST /api/v1/analysis/analyze`, 轮询
  `GET /api/v1/analysis/status/{task_id}` 直到完成; DSA 未配置 LLM 时会把
  DSA 的错误原样展示 (例如 `backend_not_configured`).
- DSA 不可达 / 未配置 / 需要认证: 顶部状态条给出原因和修复方向, 页面其余部分不会白屏.
- 本页不写 TSP 数据. 查询使用独立 query key (`['dsa', ...]`), 不参与 TSP 的
  SSE 行情失效链路.

## 6. 卸载与回滚

删除以下两个目录并重新构建前端/重启后端即可整体卸载, 不影响 TSP 核心功能:

```text
backend/app/custom/dsa_analysis/
frontend/src/custom/dsa-analysis/
```

`frontend/src/lib/api.ts`、`queryKeys.ts`、`lib/dsaTypes.ts` 中的 DSA 段落可以一并删除;
不删除也只是保留未使用的客户端函数与类型. TSP 数据库、K 线、策略和用户数据不受影响.

## 7. 验证

```bash
# 后端: 白名单、来源标注、错误映射、配置解析
cd backend
uv run --frozen pytest tests/test_dsa_analysis_extension.py -q
uv run --frozen ruff check app/custom/dsa_analysis tests/test_dsa_analysis_extension.py

# 前端: 页面状态与来源标注
cd ../frontend
npx --yes pnpm@9.10.0 exec vitest run src/custom/dsa-analysis/Page.test.tsx
npx --yes pnpm@9.10.0 build
```

联调检查 (TSP 运行在 3118, DSA 运行在 8001):

```bash
curl -s http://127.0.0.1:3118/api/dsa/status
curl -s 'http://127.0.0.1:3118/api/dsa/proxy?path=/api/v1/stocks/600519/profile&history_days=5'
curl -s -X POST 'http://127.0.0.1:3118/api/dsa/proxy?path=/api/v1/alerts/rules' \
  -H 'content-type: application/json' -d '{"name":"x"}'   # 期望 403
DSA_BASE_URL=http://127.0.0.1:9 ./dev.sh                  # 期望页面显示不可达提示
```

## 8. 已知边界

- DSA 开启管理员认证时, 代理无法登录 DSA, 只能展示状态提示; 需要 DSA 侧关闭认证
  或未来按需增加服务端凭据注入.
- 页面只展示 profile 返回的最近 5 份报告; 更早的历史记录可在 DSA 自己的界面查看.
- TSP 不缓存 DSA 数据; 每次打开页面或切换股票都会实时请求 DSA, 由 DSA 侧负责限流与成本.
- 股票代码格式以 DSA 的解析能力为准 (A 股 / 港股 / 美股), TSP 只做格式字符校验.
