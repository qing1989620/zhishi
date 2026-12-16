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

from typing import Any

#: 动态组件前端总超时 8 秒；这里留 1.5 秒余量把上游超时翻译成可读错误。
_REQUEST_TIMEOUT = 6.5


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


def probe() -> dict:
    """自检：返回当前登录态、云端地址与一次 summary 探测结果（不抛异常）。"""
    result: dict[str, Any] = {"mode": "zhixu-cloud", "zhixu_base_url": "", "logged_in": False}
    try:
        config, SessionLocal, _access_token, _httpx = _load_bridge()
    except CloudUnavailable as exc:
        result.update({"ok": False, "error": str(exc)})
        return result

    base = str(getattr(config, "zhixu_base_url", "") or "").rstrip("/")
    result["zhixu_base_url"] = base or "（未配置）"
    db = SessionLocal()
    try:
        token = str(_access_token(db) or "").strip()
    except Exception:  # noqa: BLE001
        token = ""
    finally:
        db.close()
    result["logged_in"] = bool(token)
    if not token:
        result["ok"] = False
        result["hint"] = "请先用竹渐账号登录；登录成功后无需其他配置，学情页会直接显示你的 TCN 数据"
        return result

    try:
        data = fetch_summary()
    except CloudError as exc:
        result.update({"ok": False, "error": str(exc)})
        return result

    domains = data.get("domain_summary")
    result.update(
        {
            "ok": True,
            "cloud_kt_ok": True,
            "domains": len(domains) if isinstance(domains, list) else 0,
            "total_steps": data.get("total_steps"),
            "overall_mastery": data.get("overall_mastery"),
            "global_lvr": data.get("global_lvr"),
            "lvr_level": data.get("lvr_level"),
        }
    )
    return result
