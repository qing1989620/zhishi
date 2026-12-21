"""登录 / 注册人机验证（本地选图验证码，Steam 风格）。

- 每次随机 3×3 图片九宫格，其中 3~5 张包含目标物体（如「自行车」「公交车」）；
- 提示「请选择所有包含「XX」的图片」，用户点选所有符合条件的图片后提交；
- 图片由服务端以 SVG 生成（data URL，不依赖外部服务/字体/网络），目标与干扰图随机组合，
  同一物体的配色、角度、缩放、翻转也随机变化；
- 答案（正确图片下标集合）不下发；一次一验，校验后立即作废（无论对错），防重放；5 分钟过期；
- 校验成功注册后签发一次性 `login_ticket`：注册页自动登录时免去再输一次人机验证。
"""

from __future__ import annotations

import base64
import hmac
import secrets
import threading
import time
from typing import Any

CAPTCHA_TTL = 300
TICKET_TTL = 120
MAX_CHALLENGES = 2000
MAX_TICKETS = 500
ROWS = 3
COLUMNS = 3
TILE_COUNT = ROWS * COLUMNS
TILE_SIZE = 104

_LOCK = threading.Lock()
_CHALLENGES: dict[str, dict[str, Any]] = {}
_TICKETS: dict[str, dict[str, Any]] = {}
_RNG = secrets.SystemRandom()

#: 可选目标物体：kind → 中文名称
_CATEGORIES: dict[str, str] = {
    "bicycle": "自行车",
    "bus": "公交车",
    "car": "小汽车",
    "traffic_light": "红绿灯",
    "tree": "树",
    "boat": "帆船",
}

_BG_PALETTES: tuple[tuple[str, str], ...] = (
    ("#e8f2ff", "#cfe2fb"),
    ("#fff3df", "#ffe0b8"),
    ("#e9f8ee", "#cdecd8"),
    ("#f3ecff", "#ded1fb"),
    ("#fff0f1", "#ffd6da"),
    ("#eaf7f7", "#c9eaeb"),
    ("#fdf6e3", "#f3e6bf"),
    ("#eef1f6", "#d6dde8"),
)

_BICYCLE_FRAMES = ("#1f6f78", "#c0392b", "#2c3e8f", "#a3541f", "#2f855a", "#6d4c9f")
_BUS_BODIES = ("#f2b33d", "#ef7d3c", "#4c9f70", "#4a78c2", "#d95d5d")
_CAR_BODIES = ("#d9534f", "#3f7cc0", "#2e9e8f", "#e0a43a", "#8e6bc9")
_TREE_LEAVES = ("#3f8f4f", "#2f7d4a", "#5aa45b", "#4b8f3a")
_BOAT_HULLS = ("#b3543a", "#3d6fa8", "#2f8c7a", "#7a5b9e")
_DARK = "#24323d"


def _cleanup_locked(now: float) -> None:
    for store, limit in ((_CHALLENGES, MAX_CHALLENGES), (_TICKETS, MAX_TICKETS)):
        if len(store) <= limit:
            continue
        expired = [key for key, item in store.items() if float(item.get("expires") or 0) <= now]
        for key in expired[: max(1, len(store) - limit)]:
            store.pop(key, None)


def _normalize_email(value: Any) -> str:
    return str(value or "").strip().lower()


def _icon_svg(kind: str) -> str:
    """生成单个物体的 SVG 图形（100×100 坐标系内）。"""
    dark = _DARK
    if kind == "bicycle":
        frame = _RNG.choice(_BICYCLE_FRAMES)
        return (
            f'<g fill="none" stroke-linecap="round" stroke-linejoin="round">'
            f'<circle cx="25" cy="64" r="17" stroke="{dark}" stroke-width="4.4"/>'
            f'<circle cx="75" cy="64" r="17" stroke="{dark}" stroke-width="4.4"/>'
            f'<path d="M25 64 L42 37 L62 64 L42 37 M42 37 L68 37 L75 64 M63 37 L68 29 M57 29 H72" '
            f'stroke="{frame}" stroke-width="4.2"/>'
            f'<path d="M36 31 H48" stroke="{frame}" stroke-width="5"/>'
            f'<circle cx="48" cy="64" r="4.5" fill="{frame}" stroke="none"/>'
            f'<path d="M48 64 L55 74" stroke="{frame}" stroke-width="3"/>'
            f'<path d="M25 64 L25 50 M25 64 L38 64 M58 51 L69 60" stroke="{dark}" stroke-width="1.1" opacity="0.45"/>'
            f"</g>"
        )
    if kind == "bus":
        body = _RNG.choice(_BUS_BODIES)
        glass = "#e9f5fc"
        return (
            f'<rect x="12" y="26" width="76" height="45" rx="9" fill="{body}"/>'
            f'<rect x="19" y="33" width="16" height="14" rx="2.5" fill="{glass}"/>'
            f'<rect x="39" y="33" width="16" height="14" rx="2.5" fill="{glass}"/>'
            f'<rect x="59" y="33" width="21" height="14" rx="2.5" fill="{glass}"/>'
            f'<rect x="44" y="52" width="14" height="19" rx="2.5" fill="{glass}" opacity="0.9"/>'
            f'<rect x="16" y="55" width="9" height="5" rx="2.5" fill="#fff6c9"/>'
            f'<circle cx="31" cy="72" r="8.5" fill="{dark}"/><circle cx="31" cy="72" r="3.2" fill="#d7dee2"/>'
            f'<circle cx="70" cy="72" r="8.5" fill="{dark}"/><circle cx="70" cy="72" r="3.2" fill="#d7dee2"/>'
        )
    if kind == "car":
        body = _RNG.choice(_CAR_BODIES)
        glass = "#dcecf7"
        return (
            f'<path d="M12 60 Q12 52 22 49 L34 46 L42 34 Q45 30 50 30 L61 30 Q67 30 71 36 L78 46 '
            f'Q88 48 88 58 L88 64 Q88 67 84 67 H16 Q12 67 12 62 Z" fill="{body}"/>'
            f'<path d="M41 45 L47 35 H58 Q62 35 65 39 L70 45 Z" fill="{glass}"/>'
            f'<path d="M53 35 V45" stroke="{body}" stroke-width="2" opacity="0.55"/>'
            f'<rect x="17" y="56" width="9" height="4" rx="2" fill="#fff6c9"/>'
            f'<circle cx="30" cy="67" r="8.5" fill="{dark}"/><circle cx="30" cy="67" r="3.2" fill="#d7dee2"/>'
            f'<circle cx="70" cy="67" r="8.5" fill="{dark}"/><circle cx="70" cy="67" r="3.2" fill="#d7dee2"/>'
        )
    if kind == "traffic_light":
        return (
            f'<rect x="47" y="14" width="6" height="68" rx="3" fill="#60707a"/>'
            f'<rect x="32" y="80" width="36" height="6" rx="3" fill="#60707a"/>'
            f'<rect x="37" y="11" width="26" height="60" rx="9" fill="{dark}"/>'
            f'<circle cx="50" cy="26" r="7.5" fill="#e74c3c"/>'
            f'<circle cx="50" cy="41" r="7.5" fill="#f4c542"/>'
            f'<circle cx="50" cy="56" r="7.5" fill="#3dbb6a"/>'
            f'<circle cx="48" cy="23" r="2" fill="#ffffff" opacity="0.45"/>'
        )
    if kind == "tree":
        leaf = _RNG.choice(_TREE_LEAVES)
        leaf2 = _RNG.choice(_TREE_LEAVES)
        while leaf2 == leaf:
            leaf2 = _RNG.choice(_TREE_LEAVES)
        trunk = "#8b5a2b"
        return (
            f'<rect x="45" y="56" width="10" height="30" rx="3" fill="{trunk}"/>'
            f'<path d="M50 68 Q43 59 38 58 M50 65 Q58 57 64 57" stroke="{trunk}" stroke-width="3" fill="none" stroke-linecap="round"/>'
            f'<circle cx="37" cy="49" r="16" fill="{leaf}"/>'
            f'<circle cx="63" cy="50" r="17" fill="{leaf2}"/>'
            f'<circle cx="50" cy="32" r="18" fill="{leaf}"/>'
            f'<circle cx="43" cy="29" r="5" fill="#ffffff" opacity="0.16"/>'
        )
    # boat
    hull = _RNG.choice(_BOAT_HULLS)
    sail = _RNG.choice(("#f7f5ef", "#f4d58d", "#f2b8b5"))
    sail2 = _RNG.choice(("#f7f5ef", "#cfe5f4", "#f6e7b0"))
    return (
        f'<rect x="48" y="18" width="4" height="48" rx="2" fill="{dark}"/>'
        f'<path d="M54 22 L77 57 H54 Z" fill="{sail}"/>'
        f'<path d="M44 30 L27 57 H44 Z" fill="{sail2}"/>'
        f'<path d="M11 65 H89 L76 80 H25 Z" fill="{hull}"/>'
        f'<path d="M11 86 Q25 81 40 86 T69 86 T94 86" stroke="#6ec3e8" stroke-width="3.2" fill="none" stroke-linecap="round" opacity="0.75"/>'
    )


def _render_tile(kind: str) -> str:
    """渲染一张 104×104 的选图 SVG data URL（随机背景/角度/缩放/翻转）。"""
    bg_from, bg_to = _RNG.choice(_BG_PALETTES)
    angle = _RNG.uniform(-9.0, 9.0)
    scale = _RNG.uniform(0.82, 0.96)
    flip = -1 if _RNG.random() < 0.45 else 1
    glow_x = _RNG.randint(8, 92)
    glow_y = _RNG.randint(8, 92)
    glow_r = _RNG.randint(24, 40)
    icon = _icon_svg(kind)
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{TILE_SIZE}" height="{TILE_SIZE}" viewBox="0 0 100 100">'
        f'<defs><linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">'
        f'<stop offset="0" stop-color="{bg_from}"/><stop offset="1" stop-color="{bg_to}"/>'
        f"</linearGradient></defs>"
        f'<rect width="100" height="100" rx="12" fill="url(#bg)"/>'
        f'<circle cx="{glow_x}" cy="{glow_y}" r="{glow_r}" fill="#ffffff" opacity="0.22"/>'
        f'<g transform="translate(50 52) rotate({angle:.1f}) scale({flip * scale:.2f} {scale:.2f}) translate(-50 -50)">'
        f"{icon}</g></svg>"
    )
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode("utf-8")).decode("ascii")


def issue_challenge(scene: str = "login") -> dict:
    scene_value = str(scene or "login").strip().lower()
    if scene_value not in ("login", "register"):
        scene_value = "login"

    target_kind = _RNG.choice(list(_CATEGORIES))
    target_label = _CATEGORIES[target_kind]
    others = [kind for kind in _CATEGORIES if kind != target_kind]
    target_count = _RNG.randint(3, 5)
    kinds = [target_kind] * target_count + [_RNG.choice(others) for _ in range(TILE_COUNT - target_count)]
    _RNG.shuffle(kinds)

    tiles = [
        {"index": index, "image_data_url": _render_tile(kind)}
        for index, kind in enumerate(kinds)
    ]
    answer = ",".join(str(index) for index, kind in enumerate(kinds) if kind == target_kind)

    captcha_id = secrets.token_urlsafe(24)
    now = time.time()
    with _LOCK:
        _cleanup_locked(now)
        if len(_CHALLENGES) >= MAX_CHALLENGES:
            oldest = min(_CHALLENGES, key=lambda key: float(_CHALLENGES[key].get("expires") or 0))
            _CHALLENGES.pop(oldest, None)
        _CHALLENGES[captcha_id] = {
            "answer": answer,
            "scene": scene_value,
            "expires": now + CAPTCHA_TTL,
        }
    return {
        "captcha_id": captcha_id,
        "challenge_type": "image_select",
        "prompt": f"请选择所有包含「{target_label}」的图片",
        "target": target_label,
        "tiles": tiles,
        "rows": ROWS,
        "columns": COLUMNS,
        "expires_in": CAPTCHA_TTL,
        "scene": scene_value,
    }


def _parse_selection(answer: Any) -> tuple[int, ...] | None:
    """把 ``"0,3,7"`` 解析成排序后的去重下标元组；非法返回 None。"""
    raw = str(answer or "").strip()
    if not raw:
        return None
    parts = [part for part in raw.replace(" ", "").split(",") if part != ""]
    if not parts or len(parts) > TILE_COUNT:
        return None
    numbers: list[int] = []
    for part in parts:
        if not part.isdigit():
            return None
        index = int(part)
        if index < 0 or index >= TILE_COUNT or index in numbers:
            return None
        numbers.append(index)
    return tuple(sorted(numbers))


def _canonical_selection(selection: tuple[int, ...]) -> str:
    return ",".join(str(index) for index in selection)


def verify_challenge(captcha_id: str | None, answer: str | None, *, scene: str | None = None) -> tuple[bool, str]:
    """校验并消费验证码（一次一验）。返回 (ok, 面向用户的错误文案)。"""
    cid = str(captcha_id or "").strip()
    if not cid or not str(answer or "").strip():
        return False, "请先完成人机验证"
    selection = _parse_selection(answer)
    if selection is None:
        return False, "人机验证答案格式不正确，请重新选择"
    now = time.time()
    with _LOCK:
        _cleanup_locked(now)
        item = _CHALLENGES.pop(cid, None)
    if item is None:
        return False, "验证码已失效，请刷新后重试"
    if float(item.get("expires") or 0) <= now:
        return False, "验证码已过期，请刷新后重试"
    if scene and str(item.get("scene") or "") != str(scene):
        return False, "验证码场景不匹配，请刷新后重试"
    expected = str(item.get("answer") or "")
    if not hmac.compare_digest(_canonical_selection(selection), expected):
        return False, "人机验证选择不正确，请重新选择"
    return True, ""


def issue_login_ticket(email: str) -> str:
    token = secrets.token_urlsafe(32)
    now = time.time()
    with _LOCK:
        _cleanup_locked(now)
        if len(_TICKETS) >= MAX_TICKETS:
            oldest = min(_TICKETS, key=lambda key: float(_TICKETS[key].get("expires") or 0))
            _TICKETS.pop(oldest, None)
        _TICKETS[token] = {"email": _normalize_email(email), "expires": now + TICKET_TTL}
    return token


def consume_login_ticket(token: str | None, email: str) -> bool:
    value = str(token or "").strip()
    if not value:
        return False
    now = time.time()
    with _LOCK:
        _cleanup_locked(now)
        item = _TICKETS.get(value)
        if not item:
            return False
        # 只允许同邮箱消费，无论成功与否都作废（防重放/防撞库）
        _TICKETS.pop(value, None)
    if float(item.get("expires") or 0) <= now:
        return False
    return hmac.compare_digest(str(item.get("email") or ""), _normalize_email(email))


def reset_for_tests() -> None:
    with _LOCK:
        _CHALLENGES.clear()
        _TICKETS.clear()


def peek_answer_for_tests(captcha_id: str) -> str:
    """仅测试使用：读取未过期的验证码答案（不消费）。"""
    with _LOCK:
        item = _CHALLENGES.get(str(captcha_id or ""))
        return str(item.get("answer") or "") if item else ""
