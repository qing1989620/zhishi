"""TCN 学情插件（知拾 C 端官方插件包源）。

入口约定见 ``backend/official_plugins/__init__.py`` 与 ``docs/plugins/plugin-development.md``：

- 只通过公开的 ``api.*`` 与主程序交互，不依赖 ``src.plugins.*`` 内部实现；
- 唯一的主程序依赖是 ``from src.core.errors import AppError``（沙箱提供最小 shim，
  进程内 official / 预装 / 内置同样可用）；
- 其余只用 Python 标准库，所以同一份代码既能作为 zip 安装（explicit 子进程沙箱 /
  verified 进程内），也能随包预装（official）或改造成内置插件。

接口口径来自 ``TCN_API.md``（v2.0，2026-08-01）。
"""

from __future__ import annotations

import math
from typing import Any

from src.core.errors import AppError

from . import views
from .client import DEFAULT_BASE_URL, TcnClient, TcnError
from .pages import PLUGIN_ID, register_pages

PLUGIN = {
    "id": PLUGIN_ID,
    "name": "TCN 学情",
    "description": (
        "查看 TCN 认知诊断学情（总览、学科领域、知识薄弱点、知识脆弱点、先修预警），"
        "并支持把作答结果回传 TCN 推理接口"
    ),
    "default_enabled": True,
}

#: 列表页向 TCN 请求的条数上限（TCN 单接口最大 200）。
_LIST_LIMIT = 50
_LVR_LIMIT = 10


# ---------------------------------------------------------------- 配置与错误


#: api.state 里保存绑定配置的 namespace（设备级、按登录用户隔离）。
_STATE_NAMESPACE = "settings"


def _read_state_settings(api) -> dict:
    """读当前登录用户保存在 ``api.state["settings"]`` 里的绑定信息。

    用 ``api.state`` 而不是宿主设置页（``plugin.json`` 的 ``settings``）：
    配置落在用户目录的 ``plugins/tcn/state.json``，不随插件代码目录被预装自愈覆盖，
    且天然按 zhixu 账号隔离；未登录/读失败时按空配置处理。
    """
    try:
        raw = api.state.get(_STATE_NAMESPACE)
    except Exception:  # noqa: BLE001 - 未登录 / 数据不可用都按未配置处理
        return {}
    return raw if isinstance(raw, dict) else {}


def _read_config(api) -> dict:
    state = _read_state_settings(api)
    fallback = getattr(api, "config", None)
    cfg = fallback if isinstance(fallback, dict) else {}

    def _pick(key: str) -> str:
        value = state.get(key)
        if value is None or (isinstance(value, str) and not value.strip()):
            value = cfg.get(key)
        return str(value or "").strip()

    timeout = state.get("timeout_seconds")
    if timeout in (None, ""):
        timeout = cfg.get("timeout_seconds")
    return {
        "user_hash": _pick("user_hash"),
        "api_key": _pick("api_key"),
        "base_url": _pick("base_url") or DEFAULT_BASE_URL,
        "timeout_seconds": timeout,
    }


def _client(api) -> TcnClient:
    cfg = _read_config(api)
    return TcnClient(
        base_url=cfg["base_url"],
        api_key=cfg["api_key"],
        timeout=cfg["timeout_seconds"],
    )


def _require_user_hash(api) -> str:
    user_hash = _read_config(api)["user_hash"]
    if not user_hash:
        raise AppError(
            "尚未绑定 TCN 学习者：请在「TCN 学情总览」页下方「绑定 TCN 学习者」里填写 "
            "user_hash 并保存",
            status_code=503,
            code="TCN_NOT_CONFIGURED",
        )
    return user_hash


def _log_warning(api, message: str) -> None:
    try:
        api.log.warning("TCN 插件：%s", message)
    except Exception:  # noqa: BLE001 - 日志失败不能影响接口返回
        pass


def _call_tcn(api, action):
    """执行一次 TCN 调用；把 TcnError 转成前端可读的 AppError。"""
    try:
        return action()
    except TcnError as exc:
        message = str(exc)
        _log_warning(api, message)
        raise AppError(message, status_code=502, code="TCN_REQUEST_FAILED") from exc


# ---------------------------------------------------------------- 路由处理


def register(api) -> None:
    # ---- 只读接口：C2 动态数据源 ----

    def summary() -> dict:
        user_hash = _require_user_hash(api)
        client = _client(api)
        raw = _call_tcn(api, lambda: client.summary(user_hash))
        return views.summary_view(raw)

    def gaps() -> dict:
        user_hash = _require_user_hash(api)
        client = _client(api)
        raw = _call_tcn(
            api, lambda: client.gaps(user_hash, limit=_LIST_LIMIT, threshold=0.6)
        )
        return views.gaps_view(raw)

    def vulnerabilities() -> dict:
        user_hash = _require_user_hash(api)
        client = _client(api)
        raw = _call_tcn(
            api,
            lambda: client.vulnerabilities(user_hash, limit=_LIST_LIMIT, threshold=0.7),
        )
        return views.vulnerabilities_view(raw)

    def lvr() -> dict:
        user_hash = _require_user_hash(api)
        client = _client(api)
        raw = _call_tcn(api, lambda: client.lvr_alert(user_hash, limit=_LVR_LIMIT))
        return views.lvr_view(raw)

    def selfcheck() -> dict:
        cfg = _read_config(api)
        client = TcnClient(
            base_url=cfg["base_url"],
            api_key=cfg["api_key"],
            timeout=cfg["timeout_seconds"],
        )
        result: dict[str, Any] = {
            "ok": False,
            "base_url": client.base_url,
            "user_hash": cfg["user_hash"] or "（未配置）",
            "user_hash_configured": bool(cfg["user_hash"]),
            "api_key_configured": bool(cfg["api_key"]),
            "timeout_seconds": client.timeout,
            "tcn_reachable": False,
        }
        try:
            health = client.health()
        except TcnError as exc:
            _log_warning(api, str(exc))
            result["error"] = str(exc)
            return result
        components = health.get("components")
        component_status: dict[str, str] = {}
        if isinstance(components, dict):
            for name, info in list(components.items())[:12]:
                if isinstance(info, dict):
                    component_status[str(name)] = str(info.get("status") or "")
        result.update(
            {
                "ok": bool(cfg["user_hash"]),
                "tcn_reachable": True,
                "tcn_health": {
                    "status": health.get("status"),
                    "ready": health.get("ready"),
                    "live": health.get("live"),
                    "nodes": health.get("nodes"),
                    "graph_version": health.get("graph_version"),
                    "model": health.get("model"),
                    "constraint": health.get("constraint"),
                    "components": component_status,
                },
            }
        )
        if not cfg["user_hash"]:
            result["hint"] = (
                "TCN 服务可达，但还没绑定 user_hash：请在「TCN 学情总览」页下方"
                "「绑定 TCN 学习者」填写并保存"
            )
        return result

    # ---- 写接口：C2 表单提交 ----

    def save_settings(body: dict) -> dict:
        """保存当前登录用户的 TCN 绑定信息到 api.state。"""
        if not isinstance(body, dict):
            raise AppError("请求体必须是 JSON 对象", status_code=400, code="TCN_SETTINGS_INVALID")

        user_hash = str(body.get("user_hash") or "").strip()
        if not user_hash:
            raise AppError("缺少 user_hash：请填写 TCN 用户标识", status_code=400, code="TCN_SETTINGS_INVALID")
        if len(user_hash) > 128:
            raise AppError("user_hash 过长（最多 128 字符）", status_code=400, code="TCN_SETTINGS_INVALID")
        if any(ch.isspace() for ch in user_hash):
            raise AppError("user_hash 不能包含空白字符", status_code=400, code="TCN_SETTINGS_INVALID")

        existing = _read_state_settings(api)
        api_key = str(body.get("api_key") or "").strip()
        if not api_key:
            api_key = str(existing.get("api_key") or "").strip()
        if len(api_key) > 256:
            raise AppError("api_key 过长（最多 256 字符）", status_code=400, code="TCN_SETTINGS_INVALID")

        base_url = str(body.get("base_url") or "").strip()
        if not base_url:
            base_url = str(existing.get("base_url") or "").strip() or DEFAULT_BASE_URL
        if len(base_url) > 200:
            raise AppError("base_url 过长（最多 200 字符）", status_code=400, code="TCN_SETTINGS_INVALID")
        if not (base_url.startswith("http://") or base_url.startswith("https://")):
            raise AppError(
                "TCN 服务地址必须以 http:// 或 https:// 开头",
                status_code=400,
                code="TCN_SETTINGS_INVALID",
            )

        payload = {"user_hash": user_hash, "api_key": api_key, "base_url": base_url}
        try:
            api.state.set(_STATE_NAMESPACE, payload)
        except AppError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise AppError(f"保存失败：{exc}", status_code=500, code="TCN_SETTINGS_SAVE_FAILED") from exc

        # 清掉只读缓存，下一次请求立即使用新绑定。
        try:
            from .client import clear_cache

            clear_cache()
        except Exception:  # noqa: BLE001
            pass
        return {
            "ok": True,
            "user_hash": user_hash,
            "base_url": base_url,
            "api_key_configured": bool(api_key),
        }

    def submit_predict(body: dict) -> dict:
        if not isinstance(body, dict):
            raise AppError("请求体必须是 JSON 对象", status_code=400, code="TCN_PREDICT_INVALID")

        current_node = str(body.get("current_node") or "").strip()
        if not current_node:
            raise AppError(
                "缺少 current_node：请填写知识节点 ID（格式 domain:节点名）",
                status_code=400,
                code="TCN_PREDICT_INVALID",
            )
        if len(current_node) > 200:
            raise AppError("current_node 过长（最多 200 字符）", status_code=400, code="TCN_PREDICT_INVALID")
        if ":" not in current_node:
            raise AppError(
                "current_node 格式应为「domain:节点名」，例如 discrete_math:命题与联结词",
                status_code=400,
                code="TCN_PREDICT_INVALID",
            )

        user_action = str(body.get("user_action") or "").strip().lower()
        if user_action not in ("correct", "incorrect"):
            raise AppError(
                "user_action 只能是 correct 或 incorrect",
                status_code=400,
                code="TCN_PREDICT_INVALID",
            )

        domain_id = str(body.get("domain_id") or "").strip() or None
        if domain_id and len(domain_id) > 64:
            raise AppError("domain_id 过长（最多 64 字符）", status_code=400, code="TCN_PREDICT_INVALID")

        session_id = str(body.get("session_id") or "").strip() or None
        if session_id and len(session_id) > 128:
            raise AppError("session_id 过长（最多 128 字符）", status_code=400, code="TCN_PREDICT_INVALID")

        step_index: int | None = None
        raw_step = body.get("step_index")
        if raw_step is not None and raw_step != "":
            if isinstance(raw_step, bool):
                raise AppError("step_index 必须是非负整数", status_code=400, code="TCN_PREDICT_INVALID")
            try:
                number = float(raw_step)
            except (TypeError, ValueError):
                raise AppError("step_index 必须是非负整数", status_code=400, code="TCN_PREDICT_INVALID") from None
            if not math.isfinite(number) or number != int(number) or number < 0 or number > 1_000_000:
                raise AppError("step_index 必须是非负整数", status_code=400, code="TCN_PREDICT_INVALID")
            step_index = int(number)

        user_hash = _require_user_hash(api)
        client = _client(api)
        result = _call_tcn(
            api,
            lambda: client.predict(
                user_hash=user_hash,
                current_node=current_node,
                user_action=user_action,
                domain_id=domain_id,
                step_index=step_index,
                session_id=session_id,
            ),
        )
        return {
            "ok": True,
            "user_hash": user_hash,
            "current_node": current_node,
            "user_action": user_action,
            "domain_id": domain_id or "",
            "step_index": step_index if step_index is not None else 0,
            "tcn_result": result,
        }

    # 路由必须在 register() 内同步注册完（C2 动态组件 / 表单的加载期守卫要求）。
    api.route("/summary", summary, methods=("GET",))
    api.route("/gaps", gaps, methods=("GET",))
    api.route("/vulnerabilities", vulnerabilities, methods=("GET",))
    api.route("/lvr", lvr, methods=("GET",))
    api.route("/selfcheck", selfcheck, methods=("GET",))
    api.route("/settings", save_settings, methods=("POST",))
    api.route("/predict", submit_predict, methods=("POST",))

    register_pages(api)
