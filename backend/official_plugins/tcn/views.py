"""把 TCN 接口响应整理成 C2 页面（stat / list）能直接消费的展示数据。

设计约束：
- 只依赖标准库，输入一律当作不可信 JSON 做防御式取值，坏字段降级为 ``—``；
- 所有展示文案单行、去掉控制字符并限长（C2 渲染层还会再兜一层）；
- 每个 list 接口返回 ``{"items": [...], "total": N}``，items 里直接带
  ``title`` / ``subtitle`` / ``badge`` 三个展示槽位。
"""

from __future__ import annotations

from typing import Any

_MAX_TITLE = 80
_MAX_SUBTITLE = 200
_MAX_BADGE = 40

_LVR_LEVEL_LABELS = {
    "none": "无违反（none）",
    "normal": "正常（normal）",
    "low": "轻度（low）",
    "medium": "中度（medium）",
    "high": "严重（high）",
}


def clean_text(value: Any, limit: int) -> str:
    """单行化 + 去控制字符 + 截断；空值返回空串。"""
    if value is None:
        return ""
    text = "".join(
        ch if (ch.isprintable() and ch not in "\r\n\t") else " " for ch in str(value)
    )
    text = " ".join(text.split())
    if len(text) > limit:
        text = text[: max(1, limit - 1)] + "…"
    return text


def short_node(value: Any, limit: int = _MAX_TITLE) -> str:
    """节点 ID ``domain:节点名`` → 节点名；无冒号时原样返回。"""
    raw = str(value or "").strip()
    if not raw:
        return "—"
    name = raw.split(":", 1)[1].strip() if ":" in raw else raw
    return clean_text(name or raw, limit) or "—"


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        try:
            number = float(value.strip())
        except ValueError:
            return None
    else:
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value == value and abs(value) != float("inf") else None
    if isinstance(value, str):
        try:
            return int(float(value.strip()))
        except ValueError:
            return None
    return None


def _as_list(value: Any) -> list:
    return value if isinstance(value, list) else []


def _pct(value: Any) -> str:
    number = _as_float(value)
    if number is None:
        return "—"
    return f"{number * 100:.1f}%"


def _num(value: Any, digits: int = 3) -> str:
    number = _as_float(value)
    if number is None:
        return "—"
    return f"{number:.{digits}f}"


def _int_text(value: Any) -> str:
    number = _as_int(value)
    return str(number) if number is not None else "—"


def lvr_level_label(value: Any) -> str:
    raw = str(value or "").strip().lower()
    if not raw:
        return "—"
    return _LVR_LEVEL_LABELS.get(raw, clean_text(raw, _MAX_BADGE))


# ---------------------------------------------------------------- summary


def summary_view(raw: Any) -> dict:
    """GET /v1/user/summary/{user_hash}。"""
    data = raw if isinstance(raw, dict) else {}
    domains: list[dict] = []
    for item in _as_list(data.get("domain_summary"))[:50]:
        if not isinstance(item, dict):
            continue
        domain = clean_text(item.get("domain") or "未命名领域", _MAX_TITLE) or "未命名领域"
        mastery = _pct(item.get("mastery_avg"))
        visited = _int_text(item.get("visited_count"))
        count = _int_text(item.get("node_count"))
        domains.append(
            {
                "title": domain,
                "subtitle": clean_text(
                    f"掌握度 {mastery} · 已访问 {visited}/{count} 个节点", _MAX_SUBTITLE
                ),
                "badge": clean_text(mastery, _MAX_BADGE),
            }
        )

    steps = _as_int(data.get("total_steps"))
    mastery = _as_float(data.get("overall_mastery"))
    # TCN 画像是否有记录：没有作答步数、没有领域汇总、也没有综合掌握度时视为空画像。
    # 空画像下后端会返回 overall_mastery=null / LVR=0 / steps=0，直接展示 0 会误导用户。
    has_records = bool(domains) or (steps is not None and steps > 0) or mastery is not None
    if not has_records:
        return {
            "ok": True,
            "has_records": False,
            "user_hash": clean_text(data.get("user_hash"), 120),
            "overall_mastery_pct": "暂无记录",
            "global_lvr_text": "—",
            "total_steps_text": "0",
            "lvr_level": clean_text(data.get("lvr_level"), _MAX_BADGE),
            "lvr_level_text": lvr_level_label(data.get("lvr_level")),
            "last_active_node": "—",
            "domain_count_text": "0",
            "domains": [],
            "computed_at": clean_text(data.get("computed_at"), 64),
            "diagnosis_version": clean_text(data.get("diagnosis_version"), 32),
            "graph_version": _as_int(data.get("graph_version")),
        }

    return {
        "ok": True,
        "has_records": True,
        "user_hash": clean_text(data.get("user_hash"), 120),
        "overall_mastery_pct": _pct(data.get("overall_mastery")),
        "global_lvr_text": _num(data.get("global_lvr"), 3),
        "total_steps_text": _int_text(data.get("total_steps")),
        "lvr_level": clean_text(data.get("lvr_level"), _MAX_BADGE),
        "lvr_level_text": lvr_level_label(data.get("lvr_level")),
        "last_active_node": short_node(data.get("last_active_node")),
        "domain_count_text": str(len(domains)),
        "domains": domains,
        "computed_at": clean_text(data.get("computed_at"), 64),
        "diagnosis_version": clean_text(data.get("diagnosis_version"), 32),
        "graph_version": _as_int(data.get("graph_version")),
    }


# ---------------------------------------------------------------- gaps


def gaps_view(raw: Any) -> dict:
    """GET /v1/user/gaps/{user_hash}。"""
    data = raw if isinstance(raw, dict) else {}
    items: list[dict] = []
    for gap in _as_list(data.get("gaps"))[:100]:
        if not isinstance(gap, dict):
            continue
        mastery = _pct(gap.get("mastery"))
        domain = clean_text(gap.get("domain"), 40)
        visited = "已访问" if gap.get("is_visited") else "未访问"
        children = _int_text(gap.get("children_count"))
        subtitle = f"掌握度 {mastery} · 子节点 {children} · {visited}"
        if domain:
            subtitle = f"{domain} · {subtitle}"
        items.append(
            {
                "title": short_node(gap.get("node_id")),
                "subtitle": clean_text(subtitle, _MAX_SUBTITLE),
                "badge": clean_text(mastery, _MAX_BADGE),
            }
        )
    total = _as_int(data.get("total_gaps"))
    if total is None:
        total = len(items)
    return {
        "ok": True,
        "items": items,
        "total": total,
        "total_text": str(total),
        "returned_text": str(len(items)),
        "threshold_text": _pct(data.get("mastery_threshold")),
        "computed_at": clean_text(data.get("computed_at"), 64),
    }


# ---------------------------------------------------------------- vulnerabilities


def vulnerabilities_view(raw: Any) -> dict:
    """GET /v1/user/vulnerabilities/{user_hash}。"""
    data = raw if isinstance(raw, dict) else {}
    items: list[dict] = []
    for vuln in _as_list(data.get("vulnerabilities"))[:100]:
        if not isinstance(vuln, dict):
            continue
        weak_parts: list[str] = []
        weak = _as_list(vuln.get("weak_prerequisites"))
        for prereq in weak[:3]:
            if not isinstance(prereq, dict):
                continue
            name = short_node(prereq.get("node_id"))
            weak_parts.append(f"{name}({_pct(prereq.get('mastery'))})")
        if weak:
            weak_text = "、".join(weak_parts)
            if len(weak) > 3:
                weak_text += f" 等 {len(weak)} 个"
            weak_text = f"前置薄弱：{weak_text}"
        else:
            weak_text = "前置暂无明显薄弱"
        fragility = _num(vuln.get("fragility_score"), 2)
        subtitle = f"掌握度 {_pct(vuln.get('mastery'))} · 脆弱度 {fragility} · {weak_text}"
        items.append(
            {
                "title": short_node(vuln.get("node_id")),
                "subtitle": clean_text(subtitle, _MAX_SUBTITLE),
                "badge": clean_text(f"脆弱 {fragility}", _MAX_BADGE),
            }
        )
    total = _as_int(data.get("total_vulnerabilities"))
    if total is None:
        total = len(items)
    return {
        "ok": True,
        "items": items,
        "total": total,
        "total_text": str(total),
        "returned_text": str(len(items)),
        "threshold_text": _pct(data.get("mastery_threshold_high")),
        "computed_at": clean_text(data.get("computed_at"), 64),
    }


# ---------------------------------------------------------------- lvr_alert


def lvr_view(raw: Any) -> dict:
    """GET /v1/user/lvr_alert/{user_hash}。"""
    data = raw if isinstance(raw, dict) else {}
    items: list[dict] = []
    for violation in _as_list(data.get("violations"))[:100]:
        if not isinstance(violation, dict):
            continue
        parent = short_node(violation.get("parent_node"), 60)
        child = short_node(violation.get("child_node"), 60)
        gap = _num(violation.get("gap"), 2)
        subtitle = (
            f"父掌握度 {_pct(violation.get('parent_mastery'))} · "
            f"子掌握度 {_pct(violation.get('child_mastery'))} · 差距 {gap}"
        )
        items.append(
            {
                "title": clean_text(f"{parent} → {child}", _MAX_TITLE),
                "subtitle": clean_text(subtitle, _MAX_SUBTITLE),
                "badge": clean_text(f"差距 {gap}", _MAX_BADGE),
            }
        )
    total = _as_int(data.get("total_violations"))
    if total is None:
        total = len(items)
    backtrack = [
        short_node(node, 40) for node in _as_list(data.get("backtrack_recommended"))[:20]
    ]
    return {
        "ok": True,
        "items": items,
        "total": total,
        "total_text": str(total),
        "lvr_text": _num(data.get("global_lvr"), 3),
        "lvr_level_text": lvr_level_label(data.get("lvr_level")),
        "alert_code": clean_text(data.get("alert_code"), 40),
        "alert_text": clean_text(data.get("alert_text"), 160),
        "backtrack": backtrack,
        "backtrack_text": clean_text("、".join(backtrack), _MAX_SUBTITLE),
        "computed_at": clean_text(data.get("computed_at"), 64),
    }
