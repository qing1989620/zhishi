"""登录 / 注册人机验证（本地实拍图选图验证，Steam 风格）。

- 每次随机 3×3 实拍图九宫格，其中 3~5 张包含目标物体（如「自行车」「公交车」）；
- 提示「请选择所有包含「XX」的图片」，用户点选所有符合条件的图片后提交；
- 图片来自随包内置的 CC0 / Public Domain 实拍素材（256×256 JPEG，来源见 captcha_assets/CREDITS.md），
  不依赖外部服务/网络；分类除主类别外支持多标签（见 captcha_assets/labels.json）：
  干扰图必须**不含**目标物体（例如含汽车的树景图不会被当作「小汽车」题的干扰项）；
- 目标类别与每类图片按洗牌牌堆轮换，用完再重洗，避免连续重复；
- 答案（正确图片下标集合）不下发；严格校验格式/范围/重复项，一次一验、5 分钟过期；
- 按客户端 IP 对出题接口限流，防止刷题耗尽资源；
- 校验成功注册后签发一次性 `login_ticket`：注册页自动登录时免去再输一次人机验证。
"""

from __future__ import annotations

import base64
import hmac
import json
import math
import re
import secrets
import threading
import time
from dataclasses import dataclass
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
ISSUE_WINDOW_SECONDS = 60.0
ISSUE_LIMIT = 20
MAX_RATE_KEYS = 5000

_LOCK = threading.Lock()
_CHALLENGES: dict[str, dict[str, Any]] = {}
_TICKETS: dict[str, dict[str, Any]] = {}
_RNG = secrets.SystemRandom()

# 轮换牌堆：类别洗牌后逐个抽；每类图片各自洗牌后逐个抽；干扰图全局牌堆
_CATEGORY_DECK: list[str] = []
_TILE_DECKS: dict[str, list["_Tile"]] = {}
_POOL_DECK: list["_Tile"] = []
_ISSUE_HITS: dict[str, list[float]] = {}

#: 可选目标物体：kind → 中文名称（素材目录同名）
_CATEGORIES: dict[str, str] = {
    "bicycle": "自行车",
    "bus": "公交车",
    "car": "小汽车",
    "traffic_light": "红绿灯",
    "tree": "树",
    "sailboat": "帆船",
}

_ASCII_SELECTION_RE = re.compile(r"[0-9]+(?:,[0-9]+)*")


@dataclass(frozen=True)
class _Tile:
    key: str
    category: str
    data_url: str
    labels: frozenset[str]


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


@lru_cache(maxsize=1)
def _load_labels() -> dict[str, frozenset[str]]:
    """读取逐图多标签（key 形如 ``tree/parking1.jpg``）；缺失时由调用方退回单标签。"""
    path = _assets_dir() / "labels.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - 标签文件损坏时不让验证码服务挂掉
        return {}
    if not isinstance(raw, dict):
        return {}
    result: dict[str, frozenset[str]] = {}
    for key, value in raw.items():
        if isinstance(value, list):
            labels = {str(item).strip().lower() for item in value if str(item).strip()}
            if labels:
                result[str(key)] = frozenset(labels)
    return result


@lru_cache(maxsize=1)
def _catalog() -> dict[str, tuple[_Tile, ...]]:
    """加载全部实拍图 + 多标签（data URL），进程内缓存。"""
    labels_map = _load_labels()
    catalog: dict[str, tuple[_Tile, ...]] = {}
    for kind in _CATEGORIES:
        directory = _assets_dir() / kind
        tiles: list[_Tile] = []
        if directory.is_dir():
            for path in sorted(directory.glob("*.jpg")):
                try:
                    payload = path.read_bytes()
                except OSError:
                    continue
                if len(payload) < 128:
                    continue
                key = f"{kind}/{path.name}"
                labels = {str(label).strip().lower() for label in labels_map.get(key, ())}
                labels.add(kind)
                labels &= set(_CATEGORIES)
                tiles.append(
                    _Tile(
                        key=key,
                        category=kind,
                        data_url="data:image/jpeg;base64," + base64.b64encode(payload).decode("ascii"),
                        labels=frozenset(labels),
                    )
                )
        catalog[kind] = tuple(tiles)
    return catalog


def clear_asset_cache_for_tests() -> None:
    _catalog.cache_clear()
    _load_labels.cache_clear()


def _cleanup_locked(now: float) -> None:
    for store, limit in ((_CHALLENGES, MAX_CHALLENGES), (_TICKETS, MAX_TICKETS)):
        if len(store) <= limit:
            continue
        expired = [key for key, item in store.items() if float(item.get("expires") or 0) <= now]
        for key in expired[: max(1, len(store) - limit)]:
            store.pop(key, None)


def _normalize_email(value: Any) -> str:
    return str(value or "").strip().lower()


def _draw_category_locked(catalog: dict[str, tuple[_Tile, ...]]) -> str:
    available = [kind for kind, tiles in catalog.items() if tiles]
    if len(available) < 2:
        raise RuntimeError("人机验证实拍图片素材缺失")
    if len(available) < len(_CATEGORIES):
        missing = sorted(set(_CATEGORIES) - set(available))
        raise RuntimeError(f"人机验证实拍图片素材缺失：{','.join(missing)}")
    _CATEGORY_DECK[:] = [kind for kind in _CATEGORY_DECK if kind in available]
    if not _CATEGORY_DECK:
        deck = list(available)
        _RNG.shuffle(deck)
        _CATEGORY_DECK.extend(deck)
    return _CATEGORY_DECK.pop()


def _draw_tiles_locked(
    deck: list[_Tile],
    pool: list[_Tile],
    count: int,
    exclude_keys: set[str],
) -> list[_Tile]:
    """从洗牌牌堆抽 count 张不重复图片；牌堆抽空后按 pool 重洗继续轮换。"""
    allowed_keys = {tile.key for tile in pool}
    deck[:] = [tile for tile in deck if tile.key in allowed_keys and tile.key not in exclude_keys]
    picked: list[_Tile] = []
    picked_keys: set[str] = set()
    while len(picked) < count:
        if not deck:
            refill = [tile for tile in pool if tile.key not in exclude_keys and tile.key not in picked_keys]
            if not refill:
                raise RuntimeError("人机验证图片素材不足")
            _RNG.shuffle(refill)
            deck.extend(refill)
        tile = deck.pop()
        if tile.key in exclude_keys or tile.key in picked_keys:
            continue
        picked.append(tile)
        picked_keys.add(tile.key)
    return picked


def _issue_puzzle() -> tuple[dict[str, str], list[dict[str, Any]], str]:
    """出一组九宫格实拍题：返回 (类别信息, tiles, 正确答案下标串)。"""
    catalog = _catalog()
    now = time.time()
    with _LOCK:
        _cleanup_locked(now)
        target_kind = _draw_category_locked(catalog)
        target_tiles = catalog[target_kind]
        target_label = _CATEGORIES[target_kind]

        # 多标签排除：干扰图不能含目标物体（主类别或 secondary 标签都不行）
        distractor_pool = [
            tile
            for kind, tiles in catalog.items()
            if kind != target_kind
            for tile in tiles
            if target_kind not in tile.labels
        ]

        target_count = min(_RNG.randint(3, 5), len(target_tiles), TILE_COUNT - 1)
        if len(distractor_pool) < TILE_COUNT - target_count:
            target_count = min(len(target_tiles), TILE_COUNT - 1, TILE_COUNT - len(distractor_pool))
        distractor_count = TILE_COUNT - target_count
        if target_count < 1 or len(distractor_pool) < distractor_count:
            raise RuntimeError("人机验证图片素材不足")

        targets = _draw_tiles_locked(
            _TILE_DECKS.setdefault(target_kind, []),
            list(target_tiles),
            target_count,
            set(),
        )
        target_keys = {tile.key for tile in targets}
        distractors = _draw_tiles_locked(
            _POOL_DECK,
            distractor_pool,
            distractor_count,
            target_keys,
        )
        picked: list[tuple[bool, _Tile]] = [(True, tile) for tile in targets]
        picked.extend((False, tile) for tile in distractors)
        _RNG.shuffle(picked)

    tiles = [
        {"index": index, "image_data_url": tile.data_url}
        for index, (_, tile) in enumerate(picked)
    ]
    answer = ",".join(str(index) for index, (is_target, _) in enumerate(picked) if is_target)
    meta = {
        "prompt": f"请选择所有包含「{target_label}」的图片",
        "target": target_label,
        "target_kind": target_kind,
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
            "target_kind": meta["target_kind"],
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


def check_issue_rate_limit(client_key: str) -> tuple[bool, int]:
    """出题接口按客户端限流（滑动窗口）。返回 (allowed, retry_after_seconds)。"""
    key = str(client_key or "unknown").strip() or "unknown"
    now = time.time()
    with _LOCK:
        if len(_ISSUE_HITS) > MAX_RATE_KEYS:
            for bucket_key in list(_ISSUE_HITS):
                hits = [t for t in _ISSUE_HITS[bucket_key] if now - t < ISSUE_WINDOW_SECONDS]
                if hits:
                    _ISSUE_HITS[bucket_key] = hits
                else:
                    _ISSUE_HITS.pop(bucket_key, None)
        hits = [t for t in _ISSUE_HITS.get(key, ()) if now - t < ISSUE_WINDOW_SECONDS]
        if len(hits) >= ISSUE_LIMIT:
            retry_after = max(1, int(math.ceil(ISSUE_WINDOW_SECONDS - (now - hits[0]))))
            _ISSUE_HITS[key] = hits
            return False, retry_after
        hits.append(now)
        _ISSUE_HITS[key] = hits
        return True, 0


def _parse_selection(answer: Any) -> tuple[tuple[int, ...] | None, str]:
    """严格解析 ``"0,3,7"``：仅 ASCII 数字、逗号分隔、无空白/空项/前导零。

    返回 (排序后的下标元组, "") 或 (None, 错误类别 format/range/duplicate)。
    """
    raw = "" if answer is None else str(answer)
    if not raw.strip():
        return None, "missing"
    if raw != raw.strip() or not _ASCII_SELECTION_RE.fullmatch(raw):
        return None, "format"
    tokens = raw.split(",")
    if len(tokens) > TILE_COUNT:
        return None, "format"
    numbers: list[int] = []
    for token in tokens:
        if len(token) > 1 and token.startswith("0"):
            return None, "format"
        if len(token) > 2:
            return None, "range"
        index = int(token)
        if index >= TILE_COUNT:
            return None, "range"
        if index in numbers:
            return None, "duplicate"
        numbers.append(index)
    return tuple(sorted(numbers)), ""


_SELECTION_ERROR_MESSAGES = {
    "format": "人机验证答案格式不正确，请重新选择",
    "range": "人机验证答案超出范围，请重新选择",
    "duplicate": "人机验证答案包含重复选项，请重新选择",
}


def _canonical_selection(selection: tuple[int, ...]) -> str:
    return ",".join(str(index) for index in selection)


def verify_challenge(captcha_id: str | None, answer: str | None, *, scene: str | None = None) -> tuple[bool, str]:
    """校验并消费验证码（一次一验）。返回 (ok, 面向用户的错误文案)。"""
    cid = str(captcha_id or "").strip()
    if not cid or not str(answer or "").strip():
        return False, "请先完成人机验证"
    selection, error = _parse_selection(answer)
    if selection is None:
        return False, _SELECTION_ERROR_MESSAGES.get(error, _SELECTION_ERROR_MESSAGES["format"])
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
        _CATEGORY_DECK.clear()
        _TILE_DECKS.clear()
        _POOL_DECK.clear()
        _ISSUE_HITS.clear()


def peek_answer_for_tests(captcha_id: str) -> str:
    """仅测试使用：读取未过期的验证码答案（不消费）。"""
    with _LOCK:
        item = _CHALLENGES.get(str(captcha_id or ""))
        return str(item.get("answer") or "") if item else ""


def peek_target_for_tests(captcha_id: str) -> str:
    """仅测试使用：读取未过期验证码的目标类别（英文 kind）。"""
    with _LOCK:
        item = _CHALLENGES.get(str(captcha_id or ""))
        return str(item.get("target_kind") or "") if item else ""
