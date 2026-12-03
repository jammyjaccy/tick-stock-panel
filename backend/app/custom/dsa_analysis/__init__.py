"""个股资讯与 AI 分析 - 独立部署的 daily_stock_analysis (DSA) 只读入口.

DSA 以独立容器/进程运行 (默认 http://127.0.0.1:8001), 有自己的数据与 AI 链路.
本扩展只做两件事:
  1. 后端只读代理: 按方法 + 路径白名单转发到 DSA, 拒绝写操作与任意 SSRF.
  2. 前端页面 (frontend/src/custom/dsa-analysis) 展示 DSA 的资讯与 AI 分析结果,
     每条结果都标注 DSA 服务地址与拉取/生成时间, 与 TSP 自有数据区分.

删除本目录即可整体卸载, 不影响 TSP 现有页面与数据链路.
契约与安全边界见 docs/dsa-analysis-integration.md.
"""
from app.extensions import BACKEND_EXTENSION_API_VERSION, BackendExtensionRegistrar

EXTENSION_ID = "official.dsa-analysis"
EXTENSION_API_VERSION = BACKEND_EXTENSION_API_VERSION


def setup(registrar: BackendExtensionRegistrar) -> None:
    from .routes import router

    registrar.include_router(router)
