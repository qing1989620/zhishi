"""登录 / 注册人机验证（本地实拍图选图验证，Steam 风格）。

- 每次随机 3×3 实拍图九宫格，其中 3~5 张包含目标物体（如「自行车」「公交车」）；
- 提示「请选择所有包含「XX」的图片」，用户点选所有符合条件的图片后提交；
- 图片来自随包内置的 CC0 / Public Domain 实拍素材（256×256 JPEG，来源见 captcha_assets/CREDITS.md），
  不依赖外部服务/网络；每次从对应类别随机抽图且同一次九宫格内不重复；
- 答案（正确图片下标集合）不下发；一次一验，校验后立即作废（无论对错），防重放；5 分钟过期；
- 校验成功注册后签发一次性 `login_ticket`：注册页自动登录时免去再输一次人机验证。
"""

from __future__ import annotations

import base64
import hmac
import secrets
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

CAPTCHA_TTL = 300
TICKET_TTL = 120
MAX_CHALLENGES = 2000
MAX_TICKETS = 500
ROWS = 3
COLUMNS = 3
TILE_COUNT = ROWS * COLUMNS

_LOCK = threading.Lock()
_CHALLENGES: dict[str, dict[str, Any]] = {}
_TICKETS: dict[str, dict[str, Any]] = {}
_RNG = secrets.SystemRandom()

#: 可选目标物体：kind → 中文名称（素材目录同名）
_CATEGORIES: dict[str, str] = {
    "bicycle": "自行车",
    "bus": "公交车",
    "car": "小汽车",
    "traffic_light": "红绿灯",
    "tree": "树",
    "sailboat": "帆船",
}


def _assets_dir() -> Path:
    """实拍素材目录：开发时在 backend/src/services/captcha_assets，冻结打包在 _MEIPASS 下。"""
    candidates: list[Path] = []
    try:
        from ..core.paths import resource_dir

        candidates.append(resource_dir() / "src" / "services" / "captcha_assets")
    except Exception:  # noqa: BLE001 - 极端环境下退回包内相对路径
        pass
    candidates.append(Path(__file__).resolve().parent / "captcha_assets")
    for path in candidates:
        if path.is_dir():
            return path
    return candidates[-1]


@lru_cache(maxsize=16)
def _category_tiles(kind: str) -> tuple[str, ...]:
    """读取某类别的实拍图列表（data URL），按文件名排序，进程内缓存。"""
    directory = _assets_dir() / kind
    if not directory.is_dir():
        return ()
    urls: list[str] = []
    for path in sorted(directory.glob("*.jpg")):
        try:
            payload = path.read_bytes()
        except OSError:
            continue
        if len(payload) < 128:
            continue
        urls.append("data:image/jpeg;base64," + base64.b64encode(payload).decode("ascii"))
    return tuple(urls)


def clear_asset_cache_for_tests() -> None:
    _category_tiles.cache_clear()


def _cleanup_locked(now: float) -> None:
    for store, limit in ((_CHALLENGES, MAX_CHALLENGES), (_TICKETS, MAX_TICKETS)):
        if len(store) <= limit:
            continue
        expired = [key for key, item in store.items() if float(item.get("expires") or 0) <= now]
        for key in expired[: max(1, len(store) - limit)]:
            store.pop(key, None)


def _normalize_email(value: Any) -> str:
    return str(value or "").strip().lower()


def _issue_puzzle() -> tuple[dict[str, str], list[dict[str, Any]], str]:
    """出一组九宫格实拍题：返回 (类别信息, tiles, 正确答案下标串)。"""
    available = {kind: _category_tiles(kind) for kind in _CATEGORIES}
    available = {kind: tiles for kind, tiles in available.items() if tiles}
    if len(available) < 2:
        raise RuntimeError("人机验证实拍图片素材缺失")

    target_kind = _RNG.choice(sorted(available))
    target_label = _CATEGORIES[target_kind]
    target_tiles = available[target_kind]
    others_pool = [
        tile for kind, tiles in available.items() if kind != target_kind for tile in tiles
    ]

    target_count = min(_RNG.randint(3, 5), len(target_tiles), TILE_COUNT - 1)
    distractor_count = TILE_COUNT - target_count
    if len(others_pool) < distractor_count:
        raise RuntimeError("人机验证干扰图片素材不足")

    picked: list[tuple[bool, str]] = [(True, tile) for tile in _RNG.sample(target_tiles, target_count)]
    picked.extend((False, tile) for tile in _RNG.sample(others_pool, distractor_count))
    _RNG.shuffle(picked)

    tiles = [
        {"index": index, "image_data_url": image_data_url}
        for index, (_, image_data_url) in enumerate(picked)
    ]
    answer = ",".join(str(index) for index, (is_target, _) in enumerate(picked) if is_target)
    meta = {
        "prompt": f"请选择所有包含「{target_label}」的图片",
        "target": target_label,
    }
    return meta, tiles, answer


def issue_challenge(scene: str = "login") -> dict:
    scene_value = str(scene or "login").strip().lower()
    if scene_value not in ("login", "register"):
        scene_value = "login"

    meta, tiles, answer = _issue_puzzle()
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
        "prompt": meta["prompt"],
        "target": meta["target"],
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
