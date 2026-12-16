"""TCN 学情插件（知拾 C 端官方插件包源）。

默认绑定（零配置）
------------------
用户登录竹渐账号后直接打开插件页即可：插件通过本地后端保存的 zhixu 登录态，
调用云端 ``/api/v1/kt/{summary,gaps,vulnerabilities,lvr-alert}`` 接口取当前账号
自己的 TCN 数据。``user_hash`` 与 TCN 服务密钥都留在服务端，客户端不需要填。

入口约定见 ``backend/official_plugins/__init__.py`` 与
``docs/plugins/plugin-development.md``：

- 页面走公开 ``api.page`` / ``api.route``，不碰前端代码；
- 数据桥接见 ``cloud.py``（仅进程内 official / verified / builtin 可用）；
- ``from src.core.errors import AppError`` 在进程内与沙箱子进程都可用。
"""

from __future__ import annotations

from src.core.errors import AppError

from . import cloud, tcn_sync, views
from .pages import PLUGIN_ID, register_pages

PLUGIN = {
    "id": PLUGIN_ID,
    "name": "TCN 学情",
    "description": (
        "登录竹渐账号即可查看你的 TCN 认知诊断学情：总览、学科领域、知识薄弱点、"
        "知识脆弱点与先修预警；本地刷题的作答会自动同步到 TCN"
    ),
    "default_enabled": True,
}

#: 列表页向云端请求的条数。
_LIST_LIMIT = 50
_LVR_LIMIT = 10


def _log_warning(api, message: str) -> None:
    try:
        api.log.warning("TCN 插件：%s", message)
    except Exception:  # noqa: BLE001 - 日志失败不能影响接口返回
        pass


def _run(api, action):
    """执行一次云端查询；把可预期的失败翻译成前端能直接展示的 AppError。"""
    try:
        return action()
    except cloud.CloudUnavailable as exc:
        message = str(exc)
        _log_warning(api, message)
        raise AppError(message, status_code=503, code="TCN_BRIDGE_UNAVAILABLE") from exc
    except cloud.CloudError as exc:
        message = str(exc)
        _log_warning(api, message)
        raise AppError(message, status_code=502, code="TCN_CLOUD_UNAVAILABLE") from exc


def register(api) -> None:
    # ---- 只读接口：C2 动态数据源（全部从当前登录账号的云端 KT 接口取数）----

    def summary() -> dict:
        return views.summary_view(_run(api, cloud.fetch_summary))

    def gaps() -> dict:
        # 空画像时云端 /kt/gaps 仍会返回全图默认 0.5 掌握度的 1116 个节点（不是真的薄弱点）；
        # 先看 summary 有没有 TCN 记录，没有就返回空列表 + 明确提示。
        summary_view = views.summary_view(_run(api, cloud.fetch_summary))
        if not summary_view.get("has_records"):
            return {
                "ok": True,
                "items": [],
                "total": 0,
                "total_text": "暂无记录",
                "returned_text": "0",
                "threshold_text": "—",
                "computed_at": "",
            }
        raw = _run(api, lambda: cloud.fetch_gaps(limit=_LIST_LIMIT, threshold=0.6))
        return views.gaps_view(raw)

    def vulnerabilities() -> dict:
        raw = _run(api, lambda: cloud.fetch_vulnerabilities(limit=_LIST_LIMIT))
        return views.vulnerabilities_view(raw)

    def lvr() -> dict:
        raw = _run(api, lambda: cloud.fetch_lvr_alert(limit=_LVR_LIMIT))
        return views.lvr_view(raw)

    def selfcheck() -> dict:
        """自检：不抛异常，始终返回面向用户的中文状态。"""
        result = cloud.probe()
        if result.get("error"):
            _log_warning(api, str(result.get("error")))
        try:
            result["作答同步"] = tcn_sync.status_text()
        except Exception:  # noqa: BLE001
            pass
        return result

    def sync_status() -> dict:
        """本地作答上报队列状态（排障/测试用）。"""
        return tcn_sync.status_snapshot()

    def on_answer_graded(payload: dict) -> None:
        """本地判题完成 → 入队，由后台线程写入 TCN（不阻塞答题）。"""
        try:
            tcn_sync.handle_answer_graded(api, payload)
        except Exception as exc:  # noqa: BLE001 - 事件处理不能影响答题
            _log_warning(api, f"处理 answer.graded 失败：{exc}")

    # 路由必须在 register() 内同步注册完（C2 动态组件加载期守卫要求）。
    api.route("/summary", summary, methods=("GET",))
    api.route("/gaps", gaps, methods=("GET",))
    api.route("/vulnerabilities", vulnerabilities, methods=("GET",))
    api.route("/lvr", lvr, methods=("GET",))
    api.route("/selfcheck", selfcheck, methods=("GET",))
    api.route("/sync-status", sync_status, methods=("GET",))

    # 订阅本地判题事件：本地刷题 → TCN predict（需要 manifest 的 events 权限）
    api.on_event("answer.graded", on_answer_graded)

    register_pages(api)
