"""本地刷题作答 → TCN 写入（默认绑定，零配置）。

工作流程（全部在本地知拾后端进程内完成，不需要云端部署）：

1. 本地刷题判分后宿主发出 ``answer.graded`` 业务事件（即时作答与统一结算都发）；
2. 插件把 ``correct`` / ``wrong`` 入队，后台线程异步处理，不阻塞答题；
3. 后台线程从本地库读题目的 ``tags`` 与所属资料，用云端
   ``/api/v1/kt/skill-graph`` 的节点清单把 tag 映射到 TCN 节点 ID；
4. ``user_hash`` 取云端 ``/api/v1/kt/summary`` 响应里的值（与插件读接口同一用户）；
5. 读环境变量 ``TCN_API_KEY``（可选 ``TCN_BASE_URL``）直连 TCN
   ``POST /v1/user/predict``，成功后清插件读缓存，页面下次刷新即可看到变化。

边界：
- ``TCN_API_KEY`` 只从环境变量读取，不写日志、不落库明文；
- 题目没有可匹配的 tags（例如 OCR 题库、毛概等不在 TCN 图谱内的学科）会记为
  ``skipped_no_node``，不会伪造节点写入；
- explicit 子进程沙箱里读不到宿主 DB / 登录态，会记为失败并保留可读原因。
"""

from __future__ import annotations

import json
import os
import queue
import threading
import time
import urllib.error
import urllib.request
from typing import Any

from . import cloud

_DEFAULT_TCN_BASE = "http://47.82.118.95:8001"
_TCN_TIMEOUT = 20.0
_GRAPH_TTL = 300.0
_DOC_TTL = 60.0

_ACTION_BY_STATUS = {"correct": "correct", "wrong": "incorrect"}
_UNMAPPABLE_HINT = "题目缺少可对应 TCN 知识点的标签（tags），已跳过上报"

_STATS: dict[str, Any] = {
    "queued": 0,
    "synced": 0,
    "skipped_no_node": 0,
    "failed": 0,
    "last_question_id": "",
    "last_status": "",
    "last_node": "",
    "last_synced_at": "",
    "last_error": "",
}
_STATS_LOCK = threading.Lock()
_QUEUE: "queue.Queue[dict]" = queue.Queue()
_WORKER: threading.Thread | None = None
_WORKER_LOCK = threading.Lock()
_CACHE_LOCK = threading.Lock()
_GRAPH_CACHE: dict[str, Any] = {"expires": 0.0, "nodes": []}
_DOC_CACHE: dict[str, Any] = {"expires": 0.0, "domains": {}}


def reset_stats() -> None:
    with _STATS_LOCK:
        for key in list(_STATS):
            _STATS[key] = 0 if key in ("queued", "synced", "skipped_no_node", "failed") else ""
    with _CACHE_LOCK:
        _GRAPH_CACHE.update({"expires": 0.0, "nodes": []})
        _DOC_CACHE.update({"expires": 0.0, "domains": {}})


def api_key_configured() -> bool:
    return bool(os.environ.get("TCN_API_KEY", "").strip())


def status_snapshot() -> dict:
    with _STATS_LOCK:
        snap = dict(_STATS)
    snap["pending"] = _QUEUE.qsize()
    snap["api_key_configured"] = api_key_configured()
    return snap


def status_text() -> str:
    snap = status_snapshot()
    parts = [
        f"已上报 {snap['synced']} 条",
        f"待处理 {snap['pending']} 条",
        f"跳过 {snap['skipped_no_node']} 条",
        f"失败 {snap['failed']} 条",
    ]
    text = "，".join(parts)
    if not snap["api_key_configured"]:
        text += "（未配置 TCN_API_KEY，暂无法写入 TCN）"
    return text


# ---------------------------------------------------------------- 文本归一化 / 匹配


def _norm(value: Any) -> str:
    text = str(value or "").strip().lower()
    drop = set(" \t\r\n，,。.、；;：:（）()【】[]《》<>\"'“”‘’·-—_/\\")
    return "".join(ch for ch in text if ch not in drop)


def _graph_nodes(api=None) -> list[dict]:
    now = time.monotonic()
    with _CACHE_LOCK:
        if _GRAPH_CACHE["expires"] > now and _GRAPH_CACHE["nodes"]:
            return list(_GRAPH_CACHE["nodes"])
    raw = cloud.fetch_skill_graph()
    nodes: list[dict] = []
    skills = raw.get("skills") if isinstance(raw, dict) else None
    if isinstance(skills, list):
        for item in skills:
            if not isinstance(item, dict):
                continue
            node_id = str(item.get("id") or "").strip()
            if ":" not in node_id:
                continue
            domain, node_name = node_id.split(":", 1)
            aliases = {_norm(node_name), _norm(item.get("name")), _norm(node_id)}
            aliases.discard("")
            if not aliases:
                continue
            nodes.append(
                {
                    "id": node_id,
                    "domain": domain.strip(),
                    "node_name": node_name.strip(),
                    "aliases": aliases,
                }
            )
    with _CACHE_LOCK:
        _GRAPH_CACHE["nodes"] = nodes
        _GRAPH_CACHE["expires"] = time.monotonic() + _GRAPH_TTL
    return list(nodes)


def _doc_domains() -> dict[str, str]:
    now = time.monotonic()
    with _CACHE_LOCK:
        if _DOC_CACHE["expires"] > now and _DOC_CACHE["domains"]:
            return dict(_DOC_CACHE["domains"])
    domains: dict[str, str] = {}
    try:
        raw = cloud.fetch_documents()
        docs = raw.get("documents") if isinstance(raw, dict) else None
        if isinstance(docs, list):
            for doc in docs:
                if isinstance(doc, dict) and doc.get("id") and doc.get("tcn_domain"):
                    domains[str(doc["id"])] = str(doc["tcn_domain"]).strip()
    except Exception:  # noqa: BLE001 - 资料列表失败不影响按 tags 跨域匹配
        domains = {}
    with _CACHE_LOCK:
        _DOC_CACHE["domains"] = domains
        _DOC_CACHE["expires"] = time.monotonic() + _DOC_TTL
    return dict(domains)


def match_node(tags: list[str], nodes: list[dict], preferred_domain: str = "") -> dict | None:
    """把题目 tags 匹配到 TCN 节点。

    排序：精确命中 > 包含匹配的覆盖度（更具体的 tag 优先，避免「极限」把
    「等价无穷小」比下去）> tag 长度 > 资料所属域 > 节点名短 > 节点 id。
    """
    candidates: list[tuple[int, float, int, int, int, str, dict]] = []
    for tag in tags:
        nt = _norm(tag)
        if len(nt) < 2:
            continue
        for node in nodes:
            aliases = node["aliases"]
            if nt in aliases:
                candidates.append((0, -1.0, -len(nt), 0, len(node["node_name"]), node["id"], node))
                continue
            for alias in aliases:
                if len(alias) < 2:
                    continue
                if nt in alias:
                    coverage = len(nt) / len(alias)
                elif alias in nt:
                    coverage = len(alias) / len(nt)
                else:
                    continue
                candidates.append(
                    (
                        1,
                        -coverage,
                        -len(nt),
                        abs(len(alias) - len(nt)),
                        len(node["node_name"]),
                        node["id"],
                        node,
                    )
                )
                break
    if not candidates:
        return None
    candidates.sort(
        key=lambda row: (
            row[0],
            row[1],
            row[2],
            row[3],
            0 if (preferred_domain and row[6]["domain"] == preferred_domain) else 1,
            row[4],
            row[5],
        )
    )
    return candidates[0][6]


# ---------------------------------------------------------------- 本地题目读取


def _load_question(question_id: str) -> dict | None:
    """从当前登录账号的本地库读题目 tags 与所属资料 id。"""
    from sqlalchemy import text

    from src.core.database import SessionLocal

    db = SessionLocal()
    try:
        row = db.execute(
            text("SELECT tags FROM global_questions WHERE id = :qid"), {"qid": question_id}
        ).mappings().first()
        if row is None:
            return None
        tags: list[str] = []
        raw_tags = row.get("tags")
        if raw_tags:
            try:
                parsed = json.loads(raw_tags)
                if isinstance(parsed, list):
                    tags = [str(t).strip() for t in parsed if str(t).strip()]
            except (ValueError, TypeError):
                tags = []
        doc_id = None
        doc_row = db.execute(
            text(
                "SELECT document_id FROM question_provenance "
                "WHERE question_id = :qid AND document_id IS NOT NULL LIMIT 1"
            ),
            {"qid": question_id},
        ).first()
        if doc_row and doc_row[0]:
            doc_id = str(doc_row[0])
        else:
            ref_row = db.execute(
                text("SELECT document_id FROM question_refs WHERE question_id = :qid LIMIT 1"),
                {"qid": question_id},
            ).first()
            if ref_row and ref_row[0]:
                doc_id = str(ref_row[0])
        return {"tags": tags, "document_id": doc_id}
    finally:
        db.close()


# ---------------------------------------------------------------- TCN 写入


def _tcn_predict(
    *, user_hash: str, node_id: str, domain_id: str, action: str, session_id: str = ""
) -> dict:
    api_key = os.environ.get("TCN_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("未配置 TCN_API_KEY（环境变量），无法写入 TCN")
    base = (os.environ.get("TCN_BASE_URL") or _DEFAULT_TCN_BASE).rstrip("/")
    body = {
        "api_key": "",
        "user_hash": user_hash,
        "domain_id": domain_id,
        "current_node": node_id,
        "user_action": action,
        "step_index": 0,
        "session_id": str(session_id or ""),
    }
    request = urllib.request.Request(
        base + "/v1/user/predict",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-Api-Key": api_key,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=_TCN_TIMEOUT) as resp:
            raw = resp.read(512 * 1024 + 1)
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read(1024).decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
        raise RuntimeError(f"TCN predict 返回 HTTP {exc.code}：{detail[:160]}") from exc
    except Exception as exc:  # noqa: BLE001 - 网络/超时统一转成可读错误
        raise RuntimeError(f"TCN predict 请求失败：{exc}") from exc
    if len(raw) > 512 * 1024:
        return {"ok": True}
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return {"ok": True}
    return data if isinstance(data, dict) else {"ok": True}


def _bump(key: str, **fields: Any) -> None:
    with _STATS_LOCK:
        if isinstance(_STATS.get(key), int):
            _STATS[key] += 1
        for name, value in fields.items():
            _STATS[name] = value


def _process_job(api, job: dict) -> None:
    question_id = str(job.get("question_id") or "")
    status = str(job.get("status") or "")
    action = _ACTION_BY_STATUS.get(status)
    if not action:
        return
    try:
        qinfo = _load_question(question_id)
        labels = "，".join(qinfo["tags"]) if qinfo else ""
        if not qinfo or not qinfo["tags"]:
            _bump("skipped_no_node", last_error=f"题目 {question_id} {_UNMAPPABLE_HINT}")
            return
        doc_domain = _doc_domains().get(str(qinfo.get("document_id") or ""), "")
        nodes = _graph_nodes(api)
        node = match_node(qinfo["tags"], nodes, preferred_domain=doc_domain)
        if node is None:
            _bump(
                "skipped_no_node",
                last_error=f"题目 {question_id} 的标签「{labels}」未匹配到 TCN 知识点，已跳过上报",
            )
            return
        summary = cloud.fetch_summary()
        user_hash = str(summary.get("user_hash") or "").strip()
        if not user_hash:
            raise RuntimeError("云端 summary 响应缺少 user_hash，无法定位 TCN 用户")
        _tcn_predict(
            user_hash=user_hash,
            node_id=node["id"],
            domain_id=node["domain"],
            action=action,
            session_id=str(job.get("session_id") or ""),
        )
        cloud.clear_cache()
        _bump(
            "synced",
            last_node=node["id"],
            last_synced_at=time.strftime("%Y-%m-%d %H:%M:%S"),
            last_error="",
        )
    except Exception as exc:  # noqa: BLE001 - 后台同步失败不能影响答题
        message = str(exc)
        _bump("failed", last_error=f"题目 {question_id} 上报失败：{message}")
        try:
            if api is not None:
                api.log.warning("TCN 作答上报失败：%s", message)
        except Exception:  # noqa: BLE001
            pass


def _worker_loop(api) -> None:
    while True:
        job = _QUEUE.get()
        try:
            _process_job(api, job)
        finally:
            _QUEUE.task_done()


def _ensure_worker(api) -> None:
    global _WORKER
    with _WORKER_LOCK:
        if _WORKER is not None and _WORKER.is_alive():
            return
        _WORKER = threading.Thread(
            target=_worker_loop, args=(api,), name="tcn-answer-sync", daemon=True
        )
        _WORKER.start()


def handle_answer_graded(api, payload: Any) -> None:
    """``answer.graded`` 事件处理器：只入队，立刻返回（不阻塞判题）。"""
    if not isinstance(payload, dict):
        return
    status = str(payload.get("status") or "").strip().lower()
    if status not in _ACTION_BY_STATUS:
        return
    question_id = str(payload.get("question_id") or "").strip()
    if not question_id:
        return
    with _STATS_LOCK:
        _STATS["queued"] += 1
        _STATS["last_question_id"] = question_id
        _STATS["last_status"] = status
    _QUEUE.put(
        {
            "question_id": question_id,
            "status": status,
            "session_id": str(payload.get("session_id") or ""),
        }
    )
    _ensure_worker(api)


def wait_idle(timeout: float = 30.0) -> bool:
    """测试辅助：等待队列清空。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _QUEUE.unfinished_tasks == 0:
            return True
        time.sleep(0.05)
    return False
