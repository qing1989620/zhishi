"""鉴权 API：单账号 status / setup / login / logout / me + zhixu（云端）账号代理。

- `/auth/status|setup|login` 是公开接口（main.py 的中间件白名单）
- 其余 `/api/v1/*` 由中间件校验会话，未登录返回 401
- `/auth/zhixu/*` 是云端账号代理：登录/注册/发验证码/状态。
  **这四个接口也必须在白名单里**（登录页此时还没有本地会话），
  见本模块的 :func:`zhixu_public_paths`；main.py 合并时把它并进 ``_PUBLIC_API``。
"""

from __future__ import annotations

import asyncio
import re
import secrets
import threading
from datetime import datetime, timezone
import logging

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from ..core.config import config
from ..core.database import get_db
from ..core.errors import AppError
from ..core.zhixu_client import ZhixuClient, ZhixuError
from ..models import AuthUser
from ..schemas import auth as auth_schemas
from ..services import auth as auth_service
from ..services import captcha as captcha_service
from ..services import gateway as gateway_service
from ..services import zhixu_auth as zhixu_accounts

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

# 与云端 AuthManager._is_phone_target 同口径：11 位中国大陆手机号
_MAINLAND_PHONE_RE = re.compile(r"^1[3-9]\d{9}$")


def _cloud_register_email(identifier: str) -> str:
    """云端注册约定：手机号写成 ``<号码>@phone.local`` 复用账号表；邮箱原样透传。"""
    identifier = (identifier or "").strip()
    if _MAINLAND_PHONE_RE.fullmatch(identifier):
        return f"{identifier}@phone.local"
    return identifier

# 未登录也必须能访问的 zhixu 接口（登录页/注册页在登录前就要调）
ZHIXU_PUBLIC_PATHS = (
    "/api/v1/auth/zhixu/status",
    "/api/v1/auth/zhixu/login",
    "/api/v1/auth/zhixu/register",
    "/api/v1/auth/zhixu/send-code",
    # 注册页必须先问「要哪种人机校验」再去取挑战（BUG-20261210-01）
    "/api/v1/auth/zhixu/register-policy",
    "/api/v1/auth/zhixu/register-captcha",
    # 本地图形人机验证（登录/注册页公开获取）
    "/api/v1/auth/captcha",
)


def zhixu_public_paths() -> set[str]:
    """给 main.py 用：``_PUBLIC_API |= zhixu_public_paths()``。"""
    return set(ZHIXU_PUBLIC_PATHS)


def _request_is_secure(request: Request) -> bool:
    """反代后面按 X-Forwarded-Proto 判断是否 HTTPS，决定 Cookie 是否加 Secure。"""
    proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    if proto:
        return proto == "https"
    return request.url.scheme == "https"


def _set_session_cookie(response: Response, request: Request, token: str) -> None:
    response.set_cookie(
        key=auth_service.SESSION_COOKIE,
        value=token,
        max_age=auth_service.SESSION_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        secure=_request_is_secure(request),
        path="/",
    )


def _clear_session_cookie(response: Response) -> None:
    response.delete_cookie(key=auth_service.SESSION_COOKIE, path="/")


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    return fwd or (request.client.host if request.client else "") or "unknown"


def _client_key(request: Request, username: str) -> str:
    return f"{_client_ip(request)}:{(username or '').strip().lower()}"


@router.get("/status")
def status(request: Request, db: Session = Depends(get_db)):
    user = getattr(request.state, "user", None)
    nickname = None
    if user is not None:
        try:
            from ..models.goal import UserProfile

            row = db.query(UserProfile).first()
            nickname = row.nickname if row else None
        except Exception:  # noqa: BLE001
            nickname = None
    return {
        "configured": auth_service.is_configured(db),
        "authenticated": user is not None,
        "username": getattr(user, "username", None),
        "nickname": nickname,
    }


@router.get("/captcha")
def auth_captcha(request: Request, scene: str = "login"):
    """获取本地实拍图选图人机验证（公开接口，登录 / 注册页共用）。

    返回 ``captcha_id`` + 9 张实拍图 data URL；答案不下发，5 分钟过期、一次一验。
    按客户端 IP 限流，超出窗口配额返回 429 + ``Retry-After``。
    """
    allowed, retry_after = captcha_service.check_issue_rate_limit(_client_ip(request))
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="人机验证请求过于频繁，请稍后再试",
            headers={"Retry-After": str(retry_after)},
        )
    return captcha_service.issue_challenge(scene)


def _require_human_captcha(body, scene: str) -> None:
    ok, reason = captcha_service.verify_challenge(
        getattr(body, "human_captcha_id", None),
        getattr(body, "human_captcha_answer", None),
        scene=scene,
    )
    if not ok:
        if reason == "请先完成人机验证":
            code = "CAPTCHA_REQUIRED"
        elif "格式" in reason or "重复" in reason or "超出范围" in reason:
            code = "CAPTCHA_INVALID_FORMAT"
        else:
            code = "CAPTCHA_INVALID"
        raise AppError(reason, status_code=400, code=code)


@router.post("/setup")
def setup(
    body: auth_schemas.AuthSetup,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    """首次初始化管理员账号；已初始化则不允许再调。"""
    if auth_service.is_configured(db):
        raise HTTPException(status_code=400, detail="账号已初始化，请直接登录")
    user = auth_service.create_user(db, body.username, body.password)
    token = auth_service.create_session(db, user)
    _set_session_cookie(response, request, token)
    return {"ok": True, "username": user.username}


@router.post("/login")
def login(
    body: auth_schemas.AuthCredentials,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    key = _client_key(request, body.username)
    locked = auth_service.login_locked(key)
    if locked > 0:
        raise HTTPException(status_code=429, detail=f"尝试过于频繁，请 {locked} 秒后再试")

    user = auth_service.authenticate(db, body.username, body.password)
    if not user:
        auth_service.record_login_failure(key)
        raise HTTPException(status_code=401, detail="用户名或密码错误")

    auth_service.clear_login_failures(key)
    token = auth_service.create_session(db, user)
    _set_session_cookie(response, request, token)
    return {"ok": True, "username": user.username}


@router.post("/logout")
def logout(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    auth_service.delete_session(db, request.cookies.get(auth_service.SESSION_COOKIE))
    # 真正退出：删掉本地所有会话，并清空云端账号凭据、切回匿名库、停止 key 续期线程。
    try:
        from ..core.user_context import account_key_for_email
        from ..models import AuthSession
        from ..services import zhixu_auth
        from ..services.gateway_key_refresher import stop_refresher

        account = zhixu_auth.get_account(db)
        if account is not None:
            stop_refresher(account_key_for_email(account.email))
        db.query(AuthSession).delete(synchronize_session=False)
        db.commit()
        zhixu_auth.clear_account(db)
    except Exception:  # noqa: BLE001 - 清凭据失败也不能把会话留下
        logger.warning("退出登录清理云端凭据失败", exc_info=True)
        db.rollback()
    _clear_session_cookie(response)
    return {"ok": True}


@router.get("/me/points")
def me_points(db: Session = Depends(get_db)):
    """云端积分账户代理；前端用于显示余额和最近消耗。"""
    from ..services.cloud_read import _get_absolute

    data = _get_absolute(db, "/api/v1/points/me")
    if not isinstance(data, dict):
        raise AppError("积分信息暂不可用，请检查云端登录", status_code=502, code="POINTS_UNAVAILABLE")
    return data


@router.get("/me/storage")
def me_storage(db: Session = Depends(get_db)):
    """云端存储用量代理：默认套餐 5GB。"""
    import os

    from ..services.cloud_read import _get_absolute

    data = _get_absolute(db, "/api/v1/auth/users/me/quota")
    if not isinstance(data, dict):
        raise AppError("存储用量暂不可用，请检查云端登录", status_code=502, code="STORAGE_UNAVAILABLE")
    used = int(data.get("storage_used_bytes") or 0)
    limit = int(os.environ.get("ZHISHI_USER_STORAGE_LIMIT_BYTES") or 5 * 1024 * 1024 * 1024)
    return {"used_bytes": used, "limit_bytes": limit, "plan_name": data.get("plan_name")}


@router.get("/me")
def me(request: Request):
    user = getattr(request.state, "user", None)
    if user is None:
        raise HTTPException(status_code=401, detail="未登录")
    return {"username": user.username}


# ---- zhixu（云端账号）代理 ----


def _zhixu_client() -> ZhixuClient:
    """按当前配置造客户端（测试里替换成 MockTransport 版本）。"""
    return zhixu_accounts.build_client()


def _as_app_error(
    exc: ZhixuError, *, auth_failed_detail: str | None = None
) -> AppError:
    """ZhixuError → AppError（前端只看 detail）。

    - 连不上 / 超时：保留 502 / 504
    - 账号密码错：给一句人话，仍返回 400（不是 401，避免前端误判本地会话失效）
    - 其余 4xx / 5xx：透传 zhixu 的 detail
    """
    if exc.status_code in (502, 504):
        return AppError(exc.detail, status_code=exc.status_code)
    if auth_failed_detail and exc.status_code in (401, 403):
        return AppError(auth_failed_detail, status_code=400)
    return AppError(exc.detail, status_code=400)


def _ensure_local_user(db: Session, username: str, password: str) -> AuthUser:
    """拿到承载会话的本地账号。

    单用户模式：已有本地账号就用它（云端账号只是附加能力，不改本地账号）。
    还没有本地账号（跳过了 /setup 直接用云端账号登录）：用 zhixu 的邮箱/密码
    建一个，这样本地登录也能用同一套凭据，不会把人锁在外面。
    """
    user = auth_service.get_user(db)
    if user is not None:
        return user
    return auth_service.create_user(db, (username or "").strip()[:64] or "zhixu", password)



def _post_login_sync_background() -> None:
    """登录后的全量同步放到后台，登录接口先返回（否则 9k+ 条补推会让代理 502）。"""
    try:
        from ..core.database import SessionLocal
        from ..services.sync import sync_service

        db = SessionLocal()
        try:
            asyncio.run(sync_service.bootstrap(db))
        finally:
            db.close()
    except Exception:  # noqa: BLE001 - 同步失败不影响登录
        logger.warning("登录后 bootstrap 失败", exc_info=True)
    try:
        from ..plugins import data_sync

        data_sync.sync_now()
    except Exception:  # noqa: BLE001
        logger.warning("登录后插件数据同步失败", exc_info=True)


@router.post("/zhixu/login")
async def zhixu_login(
    body: auth_schemas.ZhixuLoginIn,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    """用 zhixu 账号登录：拿 JWT 存本地，同时建本地会话（前端 AuthContext 不用改）。"""
    username = (body.username or "").strip()
    key = _client_key(request, username)
    locked = auth_service.login_locked(key)
    if locked > 0:
        raise HTTPException(status_code=429, detail=f"尝试过于频繁，请 {locked} 秒后再试")

    # 登录人机验证：注册成功后的一次性 login_ticket 可直接放行；正常登录必须通过本地图形码
    ticket = str(getattr(body, "login_ticket", "") or "").strip()
    if not (ticket and captcha_service.consume_login_ticket(ticket, username)):
        _require_human_captcha(body, "login")

    # 单进程当前账号是全局状态：已有其他账号会话时禁止直接登录切库。
    # 同一账号可重登；换账号必须先退出登录（logout 会清凭据并切回匿名库）。
    try:
        from ..models import AuthSession, AuthUser

        active_usernames = {
            row[0]
            for row in (
                db.query(AuthUser.username)
                .join(AuthSession, AuthSession.user_id == AuthUser.id)
                .filter(AuthSession.expires_at > datetime.utcnow())
                .all()
            )
            if row[0]
        }
        if active_usernames and username not in active_usernames:
            raise HTTPException(
                status_code=409,
                detail="当前设备已有账号在使用，请先退出登录再切换账号",
            )
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001 - 计数失败时不让登录流程崩
        logger.warning("检查当前账号会话失败", exc_info=True)

    client = _zhixu_client()
    try:
        data = await client.login(username, body.password)
    except ZhixuError as exc:
        if exc.status_code in (401, 403):
            auth_service.record_login_failure(key)
        raise _as_app_error(exc, auth_failed_detail="邮箱或密码错误") from exc

    token = str((data or {}).get("access_token") or "").strip()
    if not token:
        raise AppError("zhixu 未返回 access_token，请检查服务器地址是否正确", status_code=502)

    # LLM 网关凭据：使用短效 key（3~7 分钟随机 TTL，绑定设备），不再回退本地 tina.env。
    gateway_key = ""
    gateway_base = ""

    remote_user_id = ""
    try:
        me = await client.me(token)
        if isinstance(me, dict):
            remote_user_id = str(me.get("id") or me.get("user_id") or "").strip()
    except Exception:  # noqa: BLE001 - 拿不到 id 时不影响登录，本次不做旧数据重置
        logger.warning("登录后读取 zhixu 用户 id 失败，跳过本地账号身份校验", exc_info=True)

    saved_account = zhixu_accounts.save_account(
        db,
        email=username,
        access_token=token,
        base_url=client.base_url,
        remote_user_id=remote_user_id,
    )

    # 登录后立即申请一把短效 key，并交给后台线程续期。
    try:
        from ..core.user_context import account_key_for_email
        from ..services.sync import device_id as _device_id
        from ..services.gateway_key_refresher import start_refresher

        device_id = _device_id()
        issued = await client.issue_gateway_key(token, device_id, last_timestamp="0")
        gateway_key = str((issued or {}).get("api_key") or "").strip()
        gateway_base = str((issued or {}).get("llm_base_url") or "").strip()
        expires_at = None
        issued_at = None
        try:
            raw_exp = str((issued or {}).get("expires_at") or "").strip()
            if raw_exp:
                expires_at = datetime.fromisoformat(raw_exp).astimezone(timezone.utc).replace(tzinfo=None)
            raw_issued = str((issued or {}).get("issued_at") or "").strip()
            if raw_issued:
                issued_at = datetime.fromisoformat(raw_issued).astimezone(timezone.utc).replace(tzinfo=None)
        except ValueError:
            pass
        zhixu_accounts.set_gateway_credentials(
            db,
            email=username,
            api_key=gateway_key,
            llm_base_url=gateway_base,
            expires_at=expires_at,
            issued_at=issued_at,
        )
        start_refresher(
            account_key_for_email(username),
            token,
            client.base_url,
            device_id,
            expires_at,
        )
        logger.info("已签发短效 LLM 网关 key，过期时间 %s", expires_at)
    except Exception:  # noqa: BLE001 - 网关不可用时不伪造本地 key，登录本身仍成功
        logger.warning("申请短效 LLM 网关 key 失败（无本地兜底）", exc_info=True)
    # 重新登录成功：清掉「被踢下线」标记
    try:
        from ..services.zhixu_auth import clear_revoked

        clear_revoked(db)
    except Exception:  # noqa: BLE001
        pass
    user = _ensure_local_user(db, username, body.password)
    session_token = auth_service.create_session(db, user)
    auth_service.clear_login_failures(key)
    _set_session_cookie(response, request, session_token)
    logger.info("zhixu 登录成功：%s @ %s", username, client.base_url)
    # 登录后同步放后台：登录请求先返回，前端不用等 9k+ 条补推
    threading.Thread(target=_post_login_sync_background, name="post-login-sync", daemon=True).start()

    return {
        "ok": True,
        "username": user.username,
        "zhixu": True,
        "email": username,
        "base_url": client.base_url,
        # 网关是否就绪（前端可以据此提示「已使用云端模型/OCR」）
        "gateway": bool(saved_account.api_key or gateway_key or saved_account.llm_base_url or gateway_base),
    }


@router.post("/zhixu/device-session")
async def zhixu_device_session(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    """桌面端启动时用已持久化的云端凭据恢复本地登录态，避免每次启动都重新登录。"""
    # 只允许已持有有效本地会话的客户端恢复，禁止把持久化云凭据当成免密登录。
    session_user = auth_service.resolve_session(
        db, request.cookies.get(auth_service.SESSION_COOKIE)
    )
    if session_user is None:
        raise HTTPException(status_code=401, detail="需要先登录")
    account = zhixu_accounts.get_account(db)
    if account is None or not (account.access_token or "").strip():
        raise HTTPException(status_code=401, detail="没有可恢复的账号登录态")
    if session_user.username != account.email:
        raise HTTPException(status_code=403, detail="会话账号与云端账号不一致")

    from ..models import AuthUser

    user = (
        db.query(AuthUser)
        .filter(AuthUser.username == account.email)
        .first()
    )
    if user is None:
        user = _ensure_local_user(db, account.email, secrets.token_urlsafe(24))
    token = auth_service.create_session(db, user)
    _set_session_cookie(response, request, token)
    return {
        "ok": True,
        "username": user.username,
        "email": account.email,
        "restored": True,
    }


def _cloud_register_captcha_supported(policy: Any) -> bool:
    """云端策略是否已启用且客户端可完成的人机校验（turnstile / image）。"""
    captcha = policy.get("captcha") if isinstance(policy, dict) else None
    if not isinstance(captcha, dict) or not captcha.get("enabled"):
        return False
    provider = str(captcha.get("provider") or "").strip().lower()
    return provider in ("turnstile", "image")


async def _upstream_register_captcha_enabled(client) -> bool:
    """云端注册策略是否已启用客户端可完成的人机校验（turnstile / image）。"""
    try:
        policy = await client.request("GET", "/auth/register-policy")
    except Exception:  # noqa: BLE001 - 策略取不到时保守要求本地实拍图验证
        return False
    return _cloud_register_captcha_supported(policy)


@router.post("/zhixu/register")
async def zhixu_register(body: auth_schemas.ZhixuRegisterIn):
    """注册 zhixu 账号（注册完前端再调 /zhixu/login）。

    本地图形人机验证必须通过；云端 ``register-policy`` 的 provider 凭据继续透传。
    注册成功返回一次性 ``login_ticket``，供前端自动登录时免二次人机验证。
    """
    client = _zhixu_client()
    # 云端 register-policy 已开启人机校验（Turnstile/图形码）时只走云端校验，
    # 不再叠加本地图形码，避免用户同一注册步骤做两次图形验证。
    if not await _upstream_register_captcha_enabled(client):
        _require_human_captcha(body, "register")
    email = (body.email or "").strip()
    try:
        data = await client.register(
            _cloud_register_email(email),
            body.password,
            (body.verification_code or "").strip(),
            confirmed_adult=bool(body.confirmed_adult),
            agreed_terms=body.agreed_terms is not False,
            agreed_privacy=body.agreed_privacy is not False,
            captcha_token=body.captcha_token,
            captcha_id=body.captcha_id,
            captcha_answer=body.captcha_answer,
        )
    except ZhixuError as exc:
        raise _as_app_error(exc) from exc
    return {
        "ok": True,
        "email": email,
        "user": data,
        "login_ticket": captcha_service.issue_login_ticket(email),
    }


@router.get("/zhixu/register-policy")
async def zhixu_register_policy():
    """注册策略（免鉴权）：密码强度、域名限制、**人机校验 provider**。

    合并返回 ``local_captcha_required``（后端统一决策）：云端已启用
    turnstile/image 时为 False，前端只走云端验证；否则为 True，前端只走本地实拍图选图。
    客户端不缓存：provider 随时可能在云端切换（turnstile ↔ image），
    且 site_key 会变；注册页每次进入/提交前都会重新取。
    """
    client = _zhixu_client()
    try:
        data = await client.request("GET", "/auth/register-policy")
    except ZhixuError as exc:
        raise _as_app_error(exc) from exc
    if isinstance(data, dict):
        return {
            **data,
            "local_captcha_required": not _cloud_register_captcha_supported(data),
        }
    return data


@router.get("/zhixu/register-captcha")
async def zhixu_register_captcha(scene: str = "register"):
    """图形验证码（免鉴权，仅 ``REGISTER_CAPTCHA_PROVIDER=image`` 时可用）。

    返回里含 data URL 图片与 ``captcha_id``；**答案不下发**，由用户看图输入，
    注册时以 ``captcha_id + captcha_answer`` 回传。
    """
    client = _zhixu_client()
    try:
        data = await client.request(
            "GET", "/auth/register-captcha", params={"scene": scene or "register"}
        )
    except ZhixuError as exc:
        raise _as_app_error(exc) from exc
    return data


@router.post("/zhixu/send-code")
async def zhixu_send_code(body: auth_schemas.ZhixuSendCodeIn):
    """发验证码：邮箱走邮件；11 位手机号由云端按 ``purpose=register`` 发短信。"""
    client = _zhixu_client()
    email = (body.email or "").strip()
    try:
        data = await client.send_verification(email)
    except ZhixuError as exc:
        raise _as_app_error(exc) from exc
    return {"ok": True, "email": email, "detail": "验证码已发送", "result": data}


@router.get("/zhixu/status")
def zhixu_status(db: Session = Depends(get_db)):
    """云端账号状态：服务器地址 + 是否已登录（只读本地表，不调网络）。"""
    base_url = config.zhixu_base_url
    account = zhixu_accounts.get_account(db)
    # 登录时存的是**绝对地址**；用户改了 zhixu.base_url 后要让这里反映当前真正会用的地址
    llm_base = gateway_service.aligned_llm_base(account)
    revoked = bool(account is not None and getattr(account, "revoked_at", None))
    return {
        "configured": bool(base_url),
        "base_url": base_url,
        # 被踢下线 = 云端 token 已失效，界面上等同「未登录」，但文案不一样
        "logged_in": account is not None and not revoked,
        "email": account.email if account is not None else None,
        "account_base_url": account.base_url if account is not None else None,
        # 账号在别处登录被踢：前端提示「你已经在其他地方登录了，请重新登录」
        "revoked": revoked,
        "revoked_message": "你已经在其他地方登录了，请重新登录" if revoked else None,
        # 换了服务器地址但还没重新登录：前端可以提示「请重新登录云端账号」
        "stale": bool(account is not None and account.base_url != base_url),
        # LLM 网关：登录了 zhixu 就有（api_key + llm_base_url），LLM / OCR 都走它
        "gateway_ready": bool(account is not None and account.api_key and llm_base),
        "llm_base_url": llm_base if account is not None else None,
        # 只给前缀（sk-zhixu-****abcd），明文不出接口
        "api_key_hint": _mask_key(account.api_key) if account is not None else "",
    }


def _mask_key(key: str | None) -> str:
    """脱敏：sk-zhixu-xxxxxxxxabcd → sk-zhixu****abcd。"""
    value = str(key or "").strip()
    if not value:
        return ""
    if len(value) <= 8:
        return "****"
    return f"{value[:8]}****{value[-4:]}"
