"""默认数据通道：通过知拾本地后端的竹渐登录态，调用云端 zhixu 的 KT 接口。

为什么这样接
------------
1. TCN 的 ``X-Api-Key`` 是**服务端密钥**（zhixu 后端的 ``TCN_API_KEY``），不能下发到客户端；
   ``user_hash`` 也是 zhixu 注册时为每个账号生成并写进登录态的，客户端不应让用户手填。
2. zhixu 后端已经有现成的代理接口，登录态由 ``Authorization: Bearer <access_token>`` 识别，
   后端自动换成对应的 ``user_hash`` 并带服务端 Key 去请求 TCN：

   - ``GET /api/v1/kt/summary``          → 认知状态摘要（含 domain_summary）
   - ``GET /api/v1/kt/gaps?limit&threshold`` → 知识薄弱点
   - ``GET /api/v1/kt/vulnerabilities?limit`` → 知识脆弱点
   - ``GET /api/v1/kt/lvr-alert?limit``  → 先修预警（含回溯建议）

3. 所以插件默认只需要「用户已登录竹渐账号」就能看学情，不需要绑定表单。

边界
----
- 这段桥接依赖宿主进程内的 ``src.core.*`` / ``src.services.*``，只在 official / verified /
  builtin（进程内）加载时可用；explicit 子进程沙箱里 import 失败会给出可读提示。
- 所有宿主依赖都延迟到调用时导入，保证插件在沙箱里注册阶段不会崩。
"""

from __future__ import annotations

import hashlib
import threading
import time
from typing import Any

#: 动态组件前端总超时 8 秒；这里留 1.5 秒余量把上游超时翻译成可读错误。
_REQUEST_TIMEOUT = 6.5

#: 同一页多个 stat/list 会并发请求同一个接口（如总览 3 个组件都打 /summary）。
#: 给只读结果做 10 秒短缓存，避免一页打 3 次云端。插件没有写操作，短缓存不会遮挡
#: 用户在其他端新产生的作答（最多延迟 10 秒）。
_CACHE_TTL = 10.0
_CACHE: dict[tuple[str, tuple, str], tuple[float, dict]] = {}
_CACHE_LOCK = threading.Lock()


def clear_cache() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()


def _cache_get(key: tuple[str, tuple, str]) -> dict | None:
    now = time.monotonic()
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if not hit:
            return None
        expires_at, value = hit
        if expires_at < now:
            _CACHE.pop(key, None)
            return None
        return dict(value)


def _cache_set(key: tuple[str, tuple, str], value: dict) -> None:
    with _CACHE_LOCK:
        if len(_CACHE) > 64:
            _CACHE.clear()
        _CACHE[key] = (time.monotonic() + _CACHE_TTL, dict(value))


class CloudError(RuntimeError):
    """云端 zhixu / KT 接口调用失败（消息可直接展示给用户）。"""


class CloudUnavailable(RuntimeError):
    """宿主桥接不可用（例如 explicit 沙箱加载）。"""


def _load_bridge():
    """延迟导入宿主模块；在子进程沙箱里会失败并转成 CloudUnavailable。"""
    try:
        import httpx  # noqa: F401 - 由 _cloud_get 使用，这里做可用性检查

        from src.core.config import config
        from src.core.database import SessionLocal
        from src.services.sync import _access_token
    except Exception as exc:  # noqa: BLE001
        raise CloudUnavailable(
            "当前插件运行在隔离沙箱中，读不到竹渐登录态；请将插件以官方/已验证方式安装"
            "（或预装、内置）后再使用 TCN 学情"
        ) from exc
    return config, SessionLocal, _access_token, httpx


def _detail_of(resp) -> str:
    """从 zhixu 的错误响应里提取可读 detail（兼容 str / list）。"""
    try:
        data = resp.json()
    except Exception:  # noqa: BLE001
        return " ".join(str(getattr(resp, "text", "") or "").split())[:160]
    if isinstance(data, dict):
        detail = data.get("detail") or data.get("message") or data.get("error")
        if isinstance(detail, list):
            parts = []
            for item in detail:
                if isinstance(item, dict):
                    parts.append(str(item.get("msg") or ""))
                else:
                    parts.append(str(item))
            return "；".join(p for p in parts if p)[:160]
        if detail is not None:
            return " ".join(str(detail).split())[:160]
    return ""


def _format_http_error(status_code: int, detail: str) -> str:
    suffix = f"：{detail}" if detail else ""
    if status_code == 401:
        return f"竹渐登录已失效，请重新登录竹渐账号后重试（HTTP 401）{suffix}"
    if status_code == 403:
        return f"竹渐云端拒绝访问（HTTP 403）{suffix}"
    if status_code == 404:
        return f"竹渐云端未提供该学情接口（HTTP 404）{suffix}"
    if status_code == 422:
        return f"请求参数不合法（HTTP 422）{suffix}"
    if status_code == 429:
        return f"请求太频繁，请稍后重试（HTTP 429）{suffix}"
    if status_code == 502:
        return f"竹渐云端获取 TCN 数据失败（HTTP 502）{suffix}"
    if status_code == 503:
        return f"竹渐云端 TCN 服务暂不可用（HTTP 503）{suffix}"
    if status_code >= 500:
        return f"竹渐云端服务异常（HTTP {status_code}）{suffix}"
    return f"竹渐云端请求失败（HTTP {status_code}）{suffix}"


def _cloud_get(path: str, params: dict[str, Any] | None = None) -> dict:
    config, SessionLocal, _access_token, httpx = _load_bridge()
    base = str(getattr(config, "zhixu_base_url", "") or "").rstrip("/")
    if not base:
        raise CloudError("未配置竹渐云端地址（zhixu.base_url），无法读取 TCN 学情")

    db = SessionLocal()
    try:
        token = str(_access_token(db) or "").strip()
    except Exception:  # noqa: BLE001 - 读凭据失败按未登录处理
        token = ""
    finally:
        db.close()
    if not token:
        raise CloudError("尚未登录竹渐账号：请先用竹渐账号登录，登录后即可直接查看 TCN 学情")

    token_digest = hashlib.sha256(token.encode("utf-8")).hexdigest()[:16]
    cache_key = (path, tuple(sorted((params or {}).items())), token_digest)
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    url = base + path
    try:
        with httpx.Client(timeout=_REQUEST_TIMEOUT, follow_redirects=True) as client:
            resp = client.get(
                url,
                params=params or {},
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/json",
                },
            )
    except httpx.TimeoutException as exc:
        raise CloudError(f"请求竹渐云端超时（>{_REQUEST_TIMEOUT:g}s），请稍后重试") from exc
    except httpx.HTTPError as exc:
        raise CloudError(f"无法连接竹渐云端服务（{base}）：{exc}") from exc

    if resp.status_code >= 400:
        raise CloudError(_format_http_error(resp.status_code, _detail_of(resp)))
    try:
        payload = resp.json()
    except ValueError as exc:
        raise CloudError("竹渐云端返回了非 JSON 响应") from exc
    if not isinstance(payload, dict):
        raise CloudError("竹渐云端返回结构异常（应为 JSON 对象）")
    _cache_set(cache_key, payload)
    return payload


# ---------------------------------------------------------------- 业务接口


def fetch_summary() -> dict:
    return _cloud_get("/api/v1/kt/summary")


def fetch_gaps(limit: int = 50, threshold: float = 0.6) -> dict:
    return _cloud_get("/api/v1/kt/gaps", {"limit": int(limit), "threshold": threshold})


def fetch_vulnerabilities(limit: int = 50) -> dict:
    return _cloud_get("/api/v1/kt/vulnerabilities", {"limit": int(limit)})


def fetch_lvr_alert(limit: int = 10) -> dict:
    return _cloud_get("/api/v1/kt/lvr-alert", {"limit": int(limit)})


def fetch_skill_graph() -> dict:
    """TCN 学科图谱节点清单（用于把本地题目 tags 映射到 TCN 节点）。"""
    return _cloud_get("/api/v1/kt/skill-graph")


def fetch_documents() -> dict:
    """当前用户的云端资料列表（用于读取资料的 tcn_domain）。"""
    return _cloud_get("/api/v1/kb/documents", {"page": 1, "limit": 100})


def _friendly_hint(message: str) -> str:
    """把内部错误翻译成终端用户看得懂的一句话（不带地址、HTTP 码等技术细节）。"""
    text = str(message or "")
    if "失效" in text or "重新登录" in text:
        return "竹渐登录已失效，请重新登录后再试"
    if "未登录" in text:
        return "请先用竹渐账号登录后再试"
    if "user_hash" in text or "用户哈希" in text:
        return "账号的 TCN 学习档案还没准备好，先完成一次学习或答题后再来看"
    if "超时" in text:
        return "云端响应超时，请稍后重试"
    if "引擎不可达" in text or "TCN 服务暂不可用" in text:
        return "TCN 服务暂时不可用，请稍后重试"
    if "无法连接" in text or "连不上" in text:
        return "网络异常，暂时连不上竹渐云端，请检查网络后重试"
    return "云端服务暂时不可用，请稍后重试"


def _overview_text(data: dict) -> str:
    domains = data.get("domain_summary")
    domain_count = len(domains) if isinstance(domains, list) else 0
    steps_raw = data.get("total_steps")
    steps = steps_raw if isinstance(steps_raw, int) and not isinstance(steps_raw, bool) else 0
    mastery = data.get("overall_mastery")
    if domain_count == 0 and steps <= 0:
        return "当前账号还没有 TCN 学习记录，开始学习或答题后会自动生成"
    parts = [f"已覆盖 {domain_count} 个学科领域", f"累计作答 {steps} 步"]
    if isinstance(mastery, (int, float)) and not isinstance(mastery, bool):
        parts.append(f"综合掌握度 {mastery * 100:.1f}%")
    return "，".join(parts)


def probe() -> dict:
    """页面上的「检查登录与 TCN 连接」：只返回面向用户的中文状态，不暴露内部字段。"""
    try:
        _config, SessionLocal, _access_token, _httpx = _load_bridge()
    except CloudUnavailable:
        return {
            "登录状态": "无法读取",
            "TCN 服务": "不可用",
            "提示": "当前插件未以官方方式加载，暂时无法读取账号登录态",
        }

    db = SessionLocal()
    try:
        token = str(_access_token(db) or "").strip()
    except Exception:  # noqa: BLE001
        token = ""
    finally:
        db.close()
    if not token:
        return {
            "登录状态": "未登录",
            "TCN 服务": "未检测",
            "提示": "请先用竹渐账号登录，登录后无需其他设置即可查看 TCN 学情",
        }

    try:
        data = fetch_summary()
    except CloudError as exc:
        return {"登录状态": "已登录", "TCN 服务": "暂不可用", "提示": _friendly_hint(str(exc))}

    return {
        "登录状态": "已登录",
        "TCN 服务": "连接正常",
        "学情概览": _overview_text(data),
    }
