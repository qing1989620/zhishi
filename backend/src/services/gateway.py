"""zhixu **LLM 网关**（OpenAI 兼容 + MinerU OCR 代理）的客户端封装。

登录竹渐账号后，客户端获取网关短效 Key 并自动续期。凭据和网关地址保存在
本地 ``zhixu_accounts`` 表，由本模块统一读取。

- :func:`resolve_llm_config`：LLM 调用固定走云端网关，不回退本地 ``tina.env`` 的凭据
- :func:`ocr_via_gateway` / :func:`ocr_via_gateway_sync`：扫描件走 ``POST /v1/ocr``
- :func:`gateway_status`：提供网关就绪状态及设置接口所需的配置摘要

- 网关只接受注册表里的 ``model_id``（默认 ``deepseek-flash``）
- 云端 OCR 不扣积分，单文件上限为 200MB，日页数额度由云端网关配置；
  MineruService 通常按约 30MB / 50 页分片，超限时优先展示网关返回的说明。

本模块只读凭据、不发 LLM 请求（LLM 由 tina 的 ``BaseAPI`` 发，见 ``core/llm.py``）。
"""

from __future__ import annotations

import logging
from datetime import datetime
import os
import re
import time
from typing import Optional

import httpx
from sqlalchemy.orm import Session

from ..core import tina_env
from ..core.config import config
from ..core.errors import AppError
from ..models import ZhixuAccount

logger = logging.getLogger(__name__)

#: 网关的默认模型（zhixu 注册表里的 model_id）。
#: 实际取值见 ``config.gateway_model``（可用 ZHIXU_GATEWAY_MODEL / config.yml 覆盖）。
GATEWAY_MODEL = "deepseek-flash"

#: 扫描件 OCR 的接口路径（llm_base_url 已经带了 ``/v1``，所以拼 ``/ocr``）
OCR_PATH = "/ocr"

#: 网关 OCR 单文件大小上限，用于上传前检查。
OCR_MAX_BYTES = 200 * 1024 * 1024

_OCR_TIMEOUT = float(os.environ.get("ZHISHI_OCR_TIMEOUT") or 300.0)  # 单段 OCR 上限；超时写失败原因，不无限挂起
_OCR_CONNECT_TIMEOUT = 15.0


# ---------------------------------------------------------------- 凭据 / 状态


def _session(db: Optional[Session] = None):
    """拿一个会话：传了就用，没传就临时开一个（返回 ``(session, 是否自己开的)``）。"""
    if db is not None:
        return db, False
    from ..core.database import SessionLocal

    return SessionLocal(), True


def get_gateway_account(db: Optional[Session] = None) -> Optional[ZhixuAccount]:
    """读取当前库里的云端账号；查询失败时按网关凭据未就绪处理。"""
    from . import zhixu_auth

    session, owned = _session(db)
    try:
        return zhixu_auth.get_account(session)
    except Exception:  # noqa: BLE001 - 读不到凭据不算错误
        logger.debug("读取云端账号失败，网关凭据未就绪", exc_info=True)
        return None
    finally:
        if owned:
            session.close()


def aligned_llm_base(account: Optional[ZhixuAccount]) -> str:
    """把登录时固化的 ``llm_base_url`` 对齐到**当前配置**的 zhixu 地址。

    zhixu 的 ``/auth/token`` 下发的是**绝对地址**（如 ``http://1.2.3.4:8765/v1``），
    登录时连同 ``base_url`` 一起存进 ``zhixu_accounts``。之后用户把 ``config.yml``
    的 ``zhixu.base_url`` 换掉（典型场景：先在电脑上用 USB 反代的 ``127.0.0.1``
    跑通，再改成局域网 ``192.168.x.x`` 给平板用），同步会用新地址，**LLM / OCR
    却还在打旧地址** —— 症状是「同步正常、聊天全挂」，很难联想到一起。

    这里按「登录时的地址 → 当前配置的地址」重定基，**只在旧地址确实是
    ``llm_base_url`` 的前缀时**改写（zhixu 下发的就是 ``<base_url>/v1``）。
    否则原样返回 —— 网关与 API 分属不同主机是 zhixu 的合法配置，不能乱改。
    """
    if account is None:
        return ""
    # 显式覆盖优先：zhixu 下发的是对外地址，本机可能要通过反代/隧道访问
    override = str(getattr(config, "zhixu_gateway_base_url", "") or "").strip().rstrip("/")
    if override:
        return override
    stored = str(account.llm_base_url or "").strip().rstrip("/")
    if not stored:
        return ""
    cfg_base = str(config.zhixu_base_url or "").strip().rstrip("/")
    old_base = str(account.base_url or "").strip().rstrip("/")
    if not cfg_base or not old_base or cfg_base == old_base:
        return stored
    if stored.startswith(old_base):
        return cfg_base + stored[len(old_base) :]
    return stored


def gateway_credentials(db: Optional[Session] = None) -> Optional[tuple[str, str]]:
    """``(api_key, llm_base_url)``；没登录 / 缺任一项返回 None。"""
    account = get_gateway_account(db)
    if account is None:
        return None
    key = str(account.api_key or "").strip()
    base = aligned_llm_base(account)
    if not key or not base:
        return None
    expires = getattr(account, "api_key_expires_at", None)
    if expires is not None:
        try:
            if expires <= datetime.utcnow():
                return None
        except TypeError:
            pass
    return key, base


def resolve_llm_config(db: Optional[Session] = None) -> tuple[str, str, str]:
    """解析当前生效的 LLM 配置。

    - 默认走云端网关：读取自动续期的短效凭据；
    - 显式切换为直连模式（``tina.env`` 的 ``LLM_MODE=direct``）时，使用本地
      保存的供应商 API Key / Base URL / 模型名；
    - 任一模式凭据不完整都返回空配置，由 ``create_llm`` 统一报 LLM_NOT_READY。
    """
    from . import llm_models

    env = tina_env.read_env()
    if llm_models.is_direct_mode(env):
        return llm_models.direct_credentials(env) or ("", "", "")
    creds = gateway_credentials(db)
    if creds is not None:
        return creds[0], creds[1], config.gateway_model
    return "", "", ""


def llm_config_ready(db: Optional[Session] = None) -> bool:
    """当前 LLM 配置（云端网关或直连模型）是否可用。"""
    api_key, base_url, model = resolve_llm_config(db)
    return bool(api_key and base_url and model)


def llm_not_ready_message() -> str:
    """按当前模式给出可执行的未就绪提示。"""
    from . import llm_models

    if llm_models.is_direct_mode():
        return "直连模型配置不完整：请前往 设置 → 模型配置 选择模型并填写 API Key"
    return "未登录或短效网关 Key 未就绪：AI 功能暂不可用，请重新登录云端账号"


def gateway_status(db: Optional[Session] = None) -> dict:
    """返回网关就绪状态和脱敏凭据，保留旧设置接口所需的本地配置摘要。"""
    account = get_gateway_account(db)
    creds = gateway_credentials(db)
    env = tina_env.read_env()
    active = creds is not None
    return {
        "active": active,
        "provider": "gateway" if active else "tina_env",
        "api_key": _mask(creds[0]) if active else "",
        "base_url": creds[1] if active else str(env.get("BASE_URL") or "").strip(),
        "model": config.gateway_model if active else str(env.get("MODEL_NAME") or "").strip(),
        "email": getattr(account, "email", None),
        "has_local_key": bool(tina_env.llm_key(env)),
        "ocr_via_gateway": bool(config.ocr_via_gateway),
    }


def _mask(key: str) -> str:
    """脱敏：``sk-zhixu-xxxxxxxxabcd`` → ``sk-zhixu****abcd``。"""
    value = str(key or "").strip()
    if not value:
        return ""
    if len(value) <= 8:
        return "****"
    return f"{value[:8]}****{value[-4:]}"


# ---------------------------------------------------------------- OCR


def ocr_url(llm_base_url: str) -> str:
    """``https://host/v1`` → ``https://host/v1/ocr``。

    zhixu 的网关是 OpenAI 兼容的，``llm_base_url`` 已经带 ``/v1``；万一用户
    （或以后的服务端）给的是裸域名，这里补上 ``/v1``。
    """
    base = str(llm_base_url or "").strip().rstrip("/")
    if not base:
        raise AppError("没有配置网关地址（请重新登录 zhixu）")
    if base.endswith(OCR_PATH):
        return base
    if not base.endswith("/v1"):
        base += "/v1"
    return base + OCR_PATH


def _new_client(timeout: httpx.Timeout) -> httpx.Client:
    """造 HTTP 客户端（测试里替换成 MockTransport 版本）。"""
    return httpx.Client(timeout=timeout, follow_redirects=True)


def _ocr_request(
    api_key: str,
    llm_base_url: str,
    content: bytes,
    filename: str,
) -> dict:
    """真正发 ``POST /v1/ocr``（同步，跑在后台线程里）。返回网关的原始 JSON。"""
    url = ocr_url(llm_base_url)
    timeout = httpx.Timeout(_OCR_TIMEOUT, connect=_OCR_CONNECT_TIMEOUT)
    headers = {"Authorization": f"Bearer {api_key}"}
    try:
        from .sync import device_id

        headers["X-Device-Id"] = str(device_id())
    except Exception:  # noqa: BLE001
        pass
    name = (filename or "document.pdf").strip() or "document.pdf"

    logger.info(
        "网关 OCR 开始：%s（%.1fMB，超时 %.0fs，url=%s）",
        name,
        len(content) / (1024 * 1024),
        _OCR_TIMEOUT,
        url,
    )
    started = time.monotonic()
    import threading

    client = _new_client(timeout)
    # httpx 的 read timeout 是「两次收到数据之间」的超时，不是整次请求总时长；
    # 网关偶发只回 keep-alive 时可能永远不结束。这里再挂一个总时长看门狗，
    # 到点主动 close client，强制请求结束。
    watchdog = threading.Timer(
        max(5.0, _OCR_TIMEOUT + 5.0),
        client.close,
    )
    watchdog.daemon = True
    watchdog.start()
    try:
        resp = client.post(
            url,
            headers=headers,
            files={"file": (name, content, "application/pdf")},
        )
    except httpx.TimeoutException as exc:
        logger.warning("网关 OCR 超时：%s（%.1fs）", name, time.monotonic() - started)
        raise AppError(
            f"网关 OCR 超时（>{_OCR_TIMEOUT:g}s，已等 {time.monotonic() - started:.0f}s）",
            status_code=504,
        ) from exc
    except httpx.HTTPError as exc:
        raise AppError(f"无法连接网关 OCR（{url}）：{exc}", status_code=502) from exc
    finally:
        watchdog.cancel()
        client.close()

    logger.info("网关 OCR 返回：%s HTTP %s，耗时 %.1fs", name, resp.status_code, time.monotonic() - started)
    if resp.status_code >= 400:
        raise AppError(_error_detail(resp), status_code=resp.status_code)

    try:
        data = resp.json()
    except ValueError as exc:
        raise AppError("网关 OCR 返回的不是 JSON", status_code=502) from exc
    if not isinstance(data, dict):
        raise AppError("网关 OCR 返回格式异常", status_code=502)
    return data


def _error_detail(resp: httpx.Response) -> str:
    """把网关的错误翻成人话（429 额度 / 413 体积 / 401 凭据）。"""
    is_limit_error = resp.status_code in (429, 413)
    try:
        body = resp.json()
    except ValueError:
        content_type = resp.headers.get("content-type", "").partition(";")[0]
        body = resp.text if is_limit_error and content_type in ("", "text/plain") else None

    if isinstance(body, dict):
        candidates = [body.get(field) for field in ("detail", "message", "error")]
    else:
        candidates = [body]
    details = []
    for candidate in candidates:
        if isinstance(candidate, dict):
            candidate = candidate.get("message")
        if isinstance(candidate, str) and candidate.strip():
            details.append(candidate.strip())

    if is_limit_error:
        for detail in details:
            if re.search(r"[\u3400-\u9fff]", detail):
                return detail
        detail = details[0] if details else ""
        if resp.status_code == 429:
            if detail and re.search(r"daily|page|quota", detail, re.IGNORECASE):
                return f"云端 OCR 今日页数额度已用完，请明天再试或改用本地 MinerU：{detail}"
            if detail:
                return f"云端 OCR 请求过于频繁，请稍后重试：{detail}"
            return "云端 OCR 今日页数额度已用完或请求过于频繁，请稍后重试或改用本地 MinerU"
        base_413 = "文件超过云端 OCR 大小上限，请压缩或分段后重试"
        return f"{base_413}：{detail}" if detail else base_413

    detail = details[0] if details else ""
    if resp.status_code in (401, 403):
        return "网关凭据无效，请退出后重新登录 zhixu" + (f"：{detail}" if detail else "")
    return detail or f"网关 OCR 失败（HTTP {resp.status_code}）"


def ocr_via_gateway_sync(
    api_key: str,
    llm_base_url: str,
    content: bytes,
    filename: str = "document.pdf",
) -> dict:
    """扫描件 → 网关 OCR → **MinerU 同款结构**。

    返回 ``{"total_pages": int, "page_mds": [{"page", "markdown"}], "images": {}}``，
    这样 ``services/kb.py`` 里已有的 MinerU 落盘/改写流程一行都不用改。

    网关只回 ``{"markdown": str, "pages": int}``（没有逐页图片），所以 ``images``
    恒为空 dict，页面按 markdown 里的分页标记尽力切分。
    """
    if not content:
        raise AppError("文件为空")
    if len(content) > OCR_MAX_BYTES:
        raise AppError(
            f"文件超过云端 OCR 上限（{OCR_MAX_BYTES // (1024 * 1024)}MB），请压缩后重试"
        )

    data = _ocr_request(api_key, llm_base_url, content, filename)
    markdown = str(data.get("markdown") or "").strip()
    if not markdown:
        raise AppError("网关 OCR 完成但没有返回内容")

    try:
        pages = int(data.get("pages") or 0)
    except (TypeError, ValueError):
        pages = 0

    page_mds = split_markdown_pages(markdown, pages)
    logger.info("网关 OCR 完成：%s 页", len(page_mds))
    return {
        "total_pages": len(page_mds),
        "page_mds": page_mds,
        "images": {},
    }


async def ocr_via_gateway(
    api_key: str,
    llm_base_url: str,
    content: bytes,
    filename: str = "document.pdf",
) -> dict:
    """异步版（HTTP 走线程，避免在事件循环里阻塞）。"""
    import asyncio

    return await asyncio.to_thread(
        ocr_via_gateway_sync, api_key, llm_base_url, content, filename
    )


_PAGE_HEADER = re.compile(r"(?mi)^#{1,3}\s*(?:第\s*(\d+)\s*页|page\s+(\d+))\s*$")


def split_markdown_pages(markdown: str, pages: int = 0) -> list[dict]:
    """把整份 markdown 切成逐页（``[{"page": 1, "markdown": ...}]``）。

    切法按可信度排序：

    1. 换页符 ``\\f`` 且段数 == 网关报的页数（MinerU 系的产物常用这个）
    2. ``## 第 N 页`` / ``## Page N`` 标题
    3. 切不出来就整篇当第 1 页 —— 宁可页数少，也不能把正文切碎
    """
    text = (markdown or "").strip()
    if not text:
        return []

    if pages and pages > 1:
        parts = [p for p in text.split("\f")]
        if len(parts) == pages:
            return [
                {"page": i, "markdown": p.strip()}
                for i, p in enumerate(parts, 1)
                if p.strip()
            ]

    matches = list(_PAGE_HEADER.finditer(text))
    if matches:
        out: list[dict] = []
        preamble = text[: matches[0].start()].strip()
        for i, m in enumerate(matches):
            page_no = int(m.group(1) or m.group(2) or i + 1)
            start = m.end()
            end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            body = text[start:end].strip()
            if i == 0 and preamble:
                # 第一个分页标题之前还有正文：别丢，并进第 1 页
                body = f"{preamble}\n\n{body}".strip()
            out.append({"page": page_no, "markdown": body})
        return out

    return [{"page": 1, "markdown": text}]


# ---------------------------------------------------------------- 设置页开关


def ocr_via_gateway_enabled() -> bool:
    """设置页的「扫描件用云端 OCR」开关（默认开）。"""
    return bool(config.ocr_via_gateway)


def ocr_source(db: Optional[Session] = None) -> dict:
    """给状态接口用：OCR 现在走哪条路。"""
    enabled = ocr_via_gateway_enabled()
    creds = gateway_credentials(db)
    return {
        "ocr_via_gateway": enabled,
        "gateway_ready": creds is not None,
        "effective": "gateway" if (enabled and creds is not None) else "mineru",
    }
