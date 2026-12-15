"""TCN HTTP 客户端（只用标准库，兼容进程内 official 与子进程 explicit 沙箱）。

接口依据：TCN_API.md（v2.0，2026-08-01）。所有路径与字段名都按该文档来：

- ``GET  /health``
- ``GET  /v1/user/summary/{user_hash}``
- ``GET  /v1/user/gaps/{user_hash}``
- ``GET  /v1/user/vulnerabilities/{user_hash}``
- ``GET  /v1/user/lvr_alert/{user_hash}``
- ``POST /v1/user/predict``

文档里用户查询接口「无需认证」；线上服务如果要求 ``X-Api-Key``，插件在配置了
``api_key`` 时会自动带上该请求头（不影响文档口径的服务）。
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

DEFAULT_BASE_URL = "http://47.82.118.95:8001"
DEFAULT_TIMEOUT_SECONDS = 4.0
MIN_TIMEOUT_SECONDS = 0.5
#: 外层沙箱单次调用上限 5 秒、前端动态数据源总超时 8 秒；TCN 请求最多等 4 秒，
#: 给序列化和网络抖动留余量。
MAX_TIMEOUT_SECONDS = 4.0
#: 读取响应体的上限，避免异常大响应拖垮沙箱 / 插件页面。
MAX_RESPONSE_BYTES = 512 * 1024
#: 用户态只读查询的短缓存：同一页多个 stat 组件会并发请求同一个接口。
CACHE_TTL_SECONDS = 15.0


class TcnError(RuntimeError):
    """TCN 服务不可用 / 返回错误 / 响应不合法。消息面向终端用户，可直接展示。"""


def normalize_base_url(value: Any) -> str:
    text = str(value or "").strip().rstrip("/")
    if not text:
        return DEFAULT_BASE_URL
    if not (text.startswith("http://") or text.startswith("https://")):
        text = "http://" + text
    return text


def normalize_timeout(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT_SECONDS
    if number != number or number <= 0:  # NaN / 负数 / 0
        return DEFAULT_TIMEOUT_SECONDS
    return max(MIN_TIMEOUT_SECONDS, min(MAX_TIMEOUT_SECONDS, number))


def _quote_user_hash(user_hash: str) -> str:
    text = str(user_hash or "").strip()
    if not text:
        raise TcnError("尚未配置 TCN 用户标识 user_hash，请先在插件设置中填写")
    return urllib.parse.quote(text, safe="")


# ---------------------------------------------------------------- 短缓存

_CACHE: dict[tuple[str, ...], tuple[float, Any]] = {}
_CACHE_LOCK = threading.Lock()


def _cache_get(key: tuple[str, ...]) -> Any | None:
    now = time.monotonic()
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if not hit:
            return None
        expires_at, value = hit
        if expires_at < now:
            _CACHE.pop(key, None)
            return None
        return value


def _cache_set(key: tuple[str, ...], value: Any) -> None:
    with _CACHE_LOCK:
        _CACHE[key] = (time.monotonic() + CACHE_TTL_SECONDS, value)
        # 简单防膨胀：缓存条目超过 128 就清空（单机单用户场景足够）。
        if len(_CACHE) > 128:
            _CACHE.clear()
            _CACHE[key] = (time.monotonic() + CACHE_TTL_SECONDS, value)


def clear_cache(user_hash: str | None = None) -> None:
    """清缓存；传 user_hash 只清该用户的条目（predict 成功后调用）。"""
    with _CACHE_LOCK:
        if user_hash is None:
            _CACHE.clear()
            return
        needle = str(user_hash or "").strip()
        for key in [k for k in _CACHE if needle in k]:
            _CACHE.pop(key, None)


# ---------------------------------------------------------------- 客户端


class TcnClient:
    def __init__(
        self,
        *,
        base_url: Any = DEFAULT_BASE_URL,
        api_key: Any = "",
        timeout: Any = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self.base_url = normalize_base_url(base_url)
        self.api_key = str(api_key or "").strip()
        self.timeout = normalize_timeout(timeout)

    # ---- 底层请求

    def _request(
        self,
        method: str,
        path: str,
        *,
        query: dict[str, Any] | None = None,
        body: Any = None,
        cache_key: tuple[str, ...] | None = None,
    ) -> Any:
        if cache_key is not None:
            cached = _cache_get(cache_key)
            if cached is not None:
                return cached

        url = self.base_url + path
        if query:
            pairs = [
                (str(k), str(v))
                for k, v in query.items()
                if v is not None and not isinstance(v, bool)
            ]
            if pairs:
                url = url + "?" + urllib.parse.urlencode(pairs)

        headers = {"Accept": "application/json"}
        data: bytes | None = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if self.api_key:
            headers["X-Api-Key"] = self.api_key

        request = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
        except urllib.error.HTTPError as exc:
            detail = _read_error_detail(exc)
            raise TcnError(_format_http_error(exc.code, detail, self.base_url)) from exc
        except urllib.error.URLError as exc:
            reason = exc.reason
            if isinstance(reason, TimeoutError) or "timed out" in str(reason).lower():
                raise TcnError(
                    f"TCN 请求超时（>{self.timeout:g}s），请检查网络或稍后重试"
                ) from exc
            raise TcnError(f"无法连接 TCN 服务（{self.base_url}）：{reason}") from exc
        except TimeoutError as exc:
            raise TcnError(
                f"TCN 请求超时（>{self.timeout:g}s），请检查网络或稍后重试"
            ) from exc
        except OSError as exc:
            raise TcnError(f"请求 TCN 服务失败：{exc}") from exc

        if len(raw) > MAX_RESPONSE_BYTES:
            raise TcnError("TCN 返回内容过大，已中止读取")
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise TcnError("TCN 返回了非 JSON 响应") from exc

        if cache_key is not None:
            _cache_set(cache_key, payload)
        return payload

    # ---- 接口

    def health(self) -> dict:
        payload = self._request("GET", "/health")
        if not isinstance(payload, dict):
            raise TcnError("TCN /health 返回结构异常")
        return payload

    def summary(self, user_hash: str) -> dict:
        quoted = _quote_user_hash(user_hash)
        key = ("summary", self.base_url, quoted)
        payload = self._request("GET", f"/v1/user/summary/{quoted}", cache_key=key)
        return _expect_object(payload, "用户认知状态摘要")

    def gaps(self, user_hash: str, *, limit: int = 50, threshold: float | None = None) -> dict:
        quoted = _quote_user_hash(user_hash)
        query: dict[str, Any] = {"limit": max(1, min(200, int(limit)))}
        if threshold is not None:
            query["threshold"] = threshold
        key = ("gaps", self.base_url, quoted, str(query))
        payload = self._request(
            "GET", f"/v1/user/gaps/{quoted}", query=query, cache_key=key
        )
        return _expect_object(payload, "知识薄弱点列表")

    def vulnerabilities(
        self, user_hash: str, *, limit: int = 50, threshold: float | None = None
    ) -> dict:
        quoted = _quote_user_hash(user_hash)
        query: dict[str, Any] = {"limit": max(1, min(200, int(limit)))}
        if threshold is not None:
            query["threshold"] = threshold
        key = ("vulnerabilities", self.base_url, quoted, str(query))
        payload = self._request(
            "GET", f"/v1/user/vulnerabilities/{quoted}", query=query, cache_key=key
        )
        return _expect_object(payload, "知识脆弱点列表")

    def lvr_alert(self, user_hash: str, *, limit: int = 10) -> dict:
        quoted = _quote_user_hash(user_hash)
        query = {"limit": max(1, min(200, int(limit)))}
        key = ("lvr_alert", self.base_url, quoted, str(query))
        payload = self._request(
            "GET", f"/v1/user/lvr_alert/{quoted}", query=query, cache_key=key
        )
        return _expect_object(payload, "先修偏序违反预警")

    def predict(
        self,
        *,
        user_hash: str,
        current_node: str,
        user_action: str,
        domain_id: str | None = None,
        step_index: int | None = None,
        session_id: str | None = None,
    ) -> Any:
        cleaned_user = str(user_hash or "").strip()
        _quote_user_hash(cleaned_user)
        body: dict[str, Any] = {
            # 文档：api_key 当前可传空字符串；若配置了 Key 也一并带上。
            "api_key": self.api_key,
            "user_hash": cleaned_user,
            "current_node": str(current_node or "").strip(),
            "user_action": str(user_action or "").strip(),
        }
        if domain_id:
            body["domain_id"] = str(domain_id).strip()
        if step_index is not None:
            body["step_index"] = int(step_index)
        if session_id:
            body["session_id"] = str(session_id).strip()

        payload = self._request("POST", "/v1/user/predict", body=body)
        clear_cache(cleaned_user)
        return payload


# ---------------------------------------------------------------- 辅助


def _expect_object(payload: Any, label: str) -> dict:
    if not isinstance(payload, dict):
        raise TcnError(f"TCN {label} 返回结构异常（应为 JSON 对象）")
    return payload


def _read_error_detail(exc: urllib.error.HTTPError) -> str:
    try:
        raw = exc.read(4096)
    except Exception:  # noqa: BLE001 - 读错误体失败就按空处理
        return ""
    if not raw:
        return ""
    text = raw.decode("utf-8", errors="replace")
    try:
        parsed = json.loads(text)
    except ValueError:
        return _one_line(text)
    if isinstance(parsed, dict):
        for key in ("detail", "message", "error"):
            value = parsed.get(key)
            if isinstance(value, str) and value.strip():
                return _one_line(value)
            if value is not None and not isinstance(value, (dict, list)):
                return _one_line(str(value))
    return _one_line(text)


def _one_line(text: str, limit: int = 160) -> str:
    cleaned = " ".join(str(text or "").split())
    return cleaned[:limit]


def _format_http_error(code: int, detail: str, base_url: str) -> str:
    suffix = f"：{detail}" if detail else ""
    if code in (401, 403):
        return f"TCN 鉴权失败（HTTP {code}）{suffix}。请检查「TCN 学情总览」页「绑定 TCN 学习者」里填写的 API Key 或服务端权限配置"
    if code == 404:
        return f"TCN 未找到对应用户或资源（HTTP 404）{suffix}。请确认 user_hash 是否正确"
    if code == 429:
        return f"TCN 请求过于频繁（HTTP 429）{suffix}，请稍后重试"
    if code >= 500:
        return f"TCN 服务异常（HTTP {code}）{suffix}，请稍后重试"
    return f"TCN 请求失败（HTTP {code}）{suffix}（{base_url}）"
