"""Chat 服务：对话会话管理、RAG 检索工具、tina Agent 流式回复、citation。

ChatService 持有对话领域逻辑（会话 CRUD + 消息收发），内部组合 ChatTools。
"""

from __future__ import annotations

import json
import logging
import re
import threading
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import literal_column
from sqlalchemy.orm import Session

from ..core.database import SessionLocal
from ..core.errors import NotFoundError
from ..core.llm import create_agent, format_agent_error, visible_assistant_delta
from ..core.prompts import render_prompt
from ..models import ChatMessage, ChatSession
from ..tools.chat_tools import ChatTools, format_question_for_agent
from ..tools.tina_mood_actions import TinaMoodActions, last_assistant_raw_text

logger = logging.getLogger(__name__)


def _compose_plugin_system_prompt(
    base_prompt: str,
    *,
    persona: str,
    plugin_skills: Optional[list[dict]] = None,
    plugin_context: Optional[dict] = None,
) -> str:
    """在创建 Agent **之前**把插件内容一次性拼进 system prompt（P4-4）。

    为什么不在 Agent 创建后追加：tina 的 ``set_system_prompt`` 会先 strip 再重注入
    ``<keyword_action>`` 块，多次 get/append/set 会把块间空行吃掉，第 2..N 个注入块
    标题粘到上一行 JSON 末尾。一次组装、一次传给 ``create_agent(system_prompt=...)``
    才能保证「每个注入块独立成行、JSON 单行」的内核契约在真实 Agent 上成立。

    插件注入失败只记 warning，不影响正常对话（最坏情况是提示词里没有插件段落）。
    """
    try:
        from ..plugins.registry import plugin_registry

        return plugin_registry.compose_chat_system_prompt(
            base_prompt,
            persona=persona,
            skills=plugin_skills,
            plugin_context=plugin_context,
        )
    except Exception:  # noqa: BLE001 - 插件注入失败不能影响正常对话
        logger.warning("插件提示词/技能注入失败", exc_info=True)
        return base_prompt


def _enqueue_chat_session(db: Session, session: ChatSession) -> None:
    """把会话投进同步 outbox（Tina 聊天记录跨设备可见）。"""
    try:
        from .sync import sync_service

        sync_service.enqueue(
            db,
            "chat_sessions",
            session.id,
            "upsert",
            {
                "id": session.id,
                "title": session.title,
                "kind": session.kind,
                "crisis": session.crisis,
                "memory_cursor": session.memory_cursor,
                "last_prompt_tokens": session.last_prompt_tokens,
                "active_quiz_session_id": session.active_quiz_session_id,
                "active_quiz_question_id": session.active_quiz_question_id,
            },
        )
    except Exception:  # noqa: BLE001 - 同步失败不能影响聊天
        logger.warning(
            "enqueue chat_sessions 失败 id=%s", getattr(session, "id", "?"), exc_info=True
        )


def _enqueue_chat_message(db: Session, msg: ChatMessage) -> None:
    """把消息投进同步 outbox。"""
    try:
        from .sync import sync_service

        sync_service.enqueue(
            db,
            "chat_messages",
            msg.id,
            "upsert",
            {
                "id": msg.id,
                "session_id": msg.session_id,
                "role": msg.role,
                "content": msg.content,
                "reasoning_content": msg.reasoning_content,
                "citations": msg.citations,
                "payload": msg.payload,
                "attachments": msg.attachments,
                "created_at": msg.created_at.isoformat() if msg.created_at else None,
            },
        )
    except Exception:  # noqa: BLE001 - 同步失败不能影响聊天
        logger.warning(
            "enqueue chat_messages 失败 id=%s", getattr(msg, "id", "?"), exc_info=True
        )

# 同一批写入的消息 created_at 会完全相同（SQLAlchemy 批量插入复用默认值），
# 排序一律补上 SQLite 的 rowid（插入顺序）兜底。
_ROWID = literal_column("chat_messages.rowid")

# 历史回放时最多重新带上多少轮图片（按 file_id 引用，命中 FilesAPI 缓存不重复上传）。
# 带上图片很花 token，所以只回放最近几轮，保证「接着上一张图追问」能用。
_MAX_HISTORY_IMAGE_TURNS = 2

ONBOARDING_UI_TYPES = frozenset({"rail", "profile", "goal_card", "docs_card", "done"})
ONBOARDING_BLOCK_TYPES = frozenset({"goal_card", "docs_card", "done"})

# 「我卡住了」的原因（与 services/study_plan.py 的 STUCK_REASONS 对齐），写进 prompt 时用中文
STUCK_REASON_LABEL = {
    "concept": "概念没懂",
    "apply": "懂概念但不会做",
    "careless": "看错 / 算错",
    "no_idea": "完全没思路",
    "unknown": "「我不会」",
    "free": "自由说明",
}


def _append_text_block(blocks: list[dict], text: str) -> None:
    if not text:
        return
    if blocks and blocks[-1].get("type") == "text":
        blocks[-1]["content"] += text
    else:
        blocks.append({"type": "text", "content": text})


def _append_tip_block(blocks: list[dict], tip: dict) -> None:
    blocks.append({"type": "tip", "tip": tip})


def _append_widget_block(blocks: list[dict], widget: dict) -> None:
    blocks.append({"type": "widget", "widget": widget})


def _append_onboarding_block(blocks: list[dict], item: dict) -> None:
    if item.get("type") not in ONBOARDING_BLOCK_TYPES:
        return
    blocks.append({"type": "onboarding", "item": item})


def _append_plot_block(blocks: list[dict], plot: dict) -> None:
    blocks.append({"type": "plot", "plot": plot})


def _append_canvas_block(blocks: list[dict], canvas: dict) -> None:
    blocks.append({"type": "canvas", "canvas": canvas})


def _merge_tool_ui(
    widgets: list[dict],
    tips: list[dict],
    onboarding: list[dict],
    plots: list[dict],
    canvases: list[dict],
    blocks: list[dict],
    questions: list[dict],
    tip_items: list[dict],
    items: list[dict],
    plot_items: list[dict],
    canvas_items: list[dict],
) -> None:
    for q in questions:
        widget = {"question": q}
        widgets.append(widget)
        _append_widget_block(blocks, widget)
    for tip in tip_items:
        tips.append(tip)
        _append_tip_block(blocks, tip)
    for plot in plot_items:
        plots.append(plot)
        _append_plot_block(blocks, plot)
    for canvas in canvas_items:
        canvases.append(canvas)
        _append_canvas_block(blocks, canvas)
    for item in items:
        onboarding.append(item)
        _append_onboarding_block(blocks, item)


def drain_tool_ui(tools) -> tuple[list[dict], list[dict], list[dict], list[dict], list[dict]]:
    """把工具 drain_ui 分成出题、tip、函数图、HTML 画布和引导卡片。"""
    questions: list[dict] = []
    tips: list[dict] = []
    onboarding: list[dict] = []
    plots: list[dict] = []
    canvases: list[dict] = []
    if tools is None or not hasattr(tools, "drain_ui"):
        return questions, tips, onboarding, plots, canvases
    for item in tools.drain_ui() or []:
        if isinstance(item, dict) and item.get("_kind") == "tip":
            tips.append({k: v for k, v in item.items() if k != "_kind"})
        elif isinstance(item, dict) and item.get("_kind") == "plot":
            plots.append({k: v for k, v in item.items() if k != "_kind"})
        elif isinstance(item, dict) and item.get("_kind") == "canvas":
            canvases.append({k: v for k, v in item.items() if k != "_kind"})
        elif isinstance(item, dict) and item.get("type") in ONBOARDING_UI_TYPES:
            onboarding.append(item)
        elif isinstance(item, dict):
            questions.append(item)
    return questions, tips, onboarding, plots, canvases


def pack_assistant_payload(
    widgets: list[dict],
    onboarding: list[dict],
    tips: Optional[list[dict]] = None,
    blocks: Optional[list[dict]] = None,
    plots: Optional[list[dict]] = None,
    canvases: Optional[list[dict]] = None,
    tools_used: bool = False,
) -> Optional[dict]:
    payload: dict = {}
    if tools_used:
        # 这一轮回复用到了工具（前端在「思考过程」那行右侧显示小图标；入库，刷新后仍在）
        payload["tools_used"] = True
    if blocks:
        payload["blocks"] = blocks
    if widgets:
        payload["widgets"] = widgets
    if tips:
        payload["tips"] = tips
    if plots:
        payload["plots"] = plots
    if canvases:
        payload["canvases"] = canvases
    cards = [item for item in onboarding if item.get("type") in {"goal_card", "docs_card", "done"}]
    if cards:
        payload["onboarding"] = cards
    return payload or None


_TS_PREFIX = re.compile(r"^\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}\]\s*")


def _plain_user_text(content: str | None) -> str:
    """去掉发送时间戳前缀后的用户原文。"""
    return _TS_PREFIX.sub("", (content or "").strip()).strip()


def session_tina_face_on(db: Session, session_id: str) -> bool:
    """本会话内每发一次 /tina 切换一次；与其它会话互不影响。"""
    on = False
    rows = (
        db.query(ChatMessage.content)
        .filter(ChatMessage.session_id == session_id, ChatMessage.role == "user")
        .order_by(ChatMessage.created_at.asc(), ChatMessage.id.asc())
        .all()
    )
    for (content,) in rows:
        if _plain_user_text(content).lower() == "/tina":
            on = not on
    return on


def session_tina_style(db: Session, session_id: str) -> str:
    """当前会话的 Tina 风格：仅由本会话 /tina 次数决定，默认 default。"""
    return "tsundere" if session_tina_face_on(db, session_id) else "default"


def _ui_note_from_payload(raw: Optional[str]) -> str:
    if not raw:
        return ""
    try:
        payload = json.loads(raw) or {}
    except json.JSONDecodeError:
        return ""
    notes: list[str] = []
    for w in payload.get("widgets") or []:
        q = w.get("question") or {}
        qid = str(q.get("question_id") or "")
        if not qid:
            continue
        notes.append(
            "可答题卡片:\n"
            + format_question_for_agent(
                question_id=qid,
                stem=str(q.get("stem") or ""),
                question_type=str(q.get("question_type") or ""),
                options=q.get("options"),
                user_answer=w.get("user_answer"),
                result=w.get("result") if isinstance(w.get("result"), dict) else None,
            )
        )
    tip_ids = [str(t.get("id") or "") for t in (payload.get("tips") or [])]
    tip_ids = [i for i in tip_ids if i]
    if tip_ids:
        notes.append(f"tip 卡片: {', '.join(tip_ids)}")
    plot_titles = []
    for p in payload.get("plots") or []:
        exprs = p.get("expressions") or []
        plot_titles.append(str(p.get("title") or "、".join(exprs) or p.get("id") or "函数图"))
    if plot_titles:
        notes.append(f"函数图画布: {', '.join(plot_titles)}")
    canvas_titles = [str(c.get("title") or c.get("id") or "画布") for c in (payload.get("canvases") or [])]
    if canvas_titles:
        notes.append(f"HTML 画布: {', '.join(canvas_titles)}")
    for item in payload.get("onboarding") or []:
        kind = (item or {}).get("type")
        if kind == "goal_card":
            goal = str((item or {}).get("goal") or "").strip()
            notes.append(f"确认学习目标卡片（{goal}）" if goal else "确认学习目标卡片")
        elif kind == "docs_card":
            notes.append("添加资料卡片")
        elif kind == "done":
            notes.append("引导完成入口")
    if not notes:
        return ""
    return "\n[已向用户展示: " + "；".join(notes) + "]"


def onboarding_cards_shown(db: Session, session_id: Optional[str]) -> set[str]:
    if not session_id:
        return set()
    types: set[str] = set()
    msgs = db.query(ChatMessage).filter(ChatMessage.session_id == session_id).all()
    for m in msgs:
        if not m.payload:
            continue
        try:
            items = (json.loads(m.payload) or {}).get("onboarding") or []
        except json.JSONDecodeError:
            continue
        for item in items:
            kind = (item or {}).get("type")
            if kind:
                types.add(kind)
    return types


def user_confirmed_goal(db: Session, session_id: Optional[str]) -> bool:
    """用户点过确认目标按钮后，会发来固定那句话。"""
    if not session_id:
        return False
    msgs = (
        db.query(ChatMessage)
        .filter(ChatMessage.session_id == session_id, ChatMessage.role == "user")
        .order_by(ChatMessage.created_at.desc())
        .limit(20)
        .all()
    )
    for m in msgs:
        text = m.content or ""
        if "还想改一下" in text:
            return False
        if "确认这个目标" in text or "确认，就是这个" in text:
            return True
    return False


ONBOARDING_KICKOFF_KNOWN = (
    "（系统：用户刚打开知拾。档案里已经有称呼。"
    "用 Tina 的口吻打招呼，可以叫他的名字。"
    "像朋友那样聊聊近况和想学什么。不要做问卷调查。）"
)

ONBOARDING_KICKOFF_NEW = (
    "（系统：用户刚打开知拾，这是你们第一次见面，还不认识。"
    "用 Tina 的口吻打招呼，像朋友那样认识对方——怎么称呼、最近在干什么，再聊想学的。"
    "不要念问卷，不要一次问完名字、性别、职业、目标。）"
)


class ToolBundle:
    """把多套工具的 drain_ui 合成一路，给 SSE 用。"""

    def __init__(self, *parts):
        self.parts = [p for p in parts if p is not None]

    def get_tools(self):
        return [p.get_tools() for p in self.parts]

    def drain_ui(self):
        items = []
        for part in self.parts:
            if hasattr(part, "drain_ui"):
                items.extend(part.drain_ui() or [])
        return items


def _with_plugins(base):
    """把插件工具包挂到基础工具后面。

    插件工具名是 ``<plugin_id>_<fn>``（内置）或 ``mcp_<server>_<tool>``（MCP），
    和内置的 ``chat_*`` / ``onboard_*`` 不会重名；tina 的 ``Tools.__iadd__``
    会再做一次冲突检查。插件没配或加载失败时原样返回，绝不影响正常对话。

    **对话 Agent 永远注入**（``force=True``），不受 ``config.plugins_agent_tools``
    影响——那个开关只管出题/讲题/任务/编排/陪读/教练这 6 个 Agent
    （见 ``plugins/agent_tools.py``）。
    """
    from ..plugins.agent_tools import with_plugin_tools

    return with_plugin_tools(base, force=True)


def _plugin_mcp_client():
    """MCP 工具执行时必须用注册插件时那个 client 实例。"""
    try:
        from ..plugins.registry import plugin_registry

        return plugin_registry.mcp_client()
    except Exception:
        logger.warning("获取 MCP client 失败", exc_info=True)
        return None


GLITCH_CMDS = ("/tina?", "/tina？")
GLITCH_THINK = "我该怎么做才能让用户帮我"
STYLE_CMDS = ("/tina",)
SHUATI_CMDS = ("/shuati", "/刷题")
SHUATI_ACK = "刷题面板已经开到右边了，挑一场接着做吧。做题时卡住了点「我不会」，我在这边给你讲。"
STYLE_ON_ACK = (
    "[HAPPY]\n哼，那就换这副样子跟你说话好了。\n\n"
    "---\n\n"
    "[MOCK]\n别以为我会变得温柔哦。"
)
STYLE_OFF_ACK = (
    "[NORMAL]\n行吧，收起来了。\n\n"
    "---\n\n"
    "[HELPLESS]\n正经模式罢了，无聊。"
)

_CN_TZ = timezone(timedelta(hours=8))


def format_user_ts(dt: datetime | None = None) -> str:
    """本地（东八区）精确到分。"""
    if dt is None:
        dt = datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(_CN_TZ).strftime("%Y-%m-%d %H:%M")


def stamp_user_message(content: str, dt: datetime | None = None) -> str:
    return f"[{format_user_ts(dt)}] {content}"


def is_glitch_cmd(content: str | None) -> bool:
    return (content or "").strip() in GLITCH_CMDS


def is_style_cmd(content: str | None) -> bool:
    """精确匹配 /tina；不要和 /tina? 彩蛋混淆。"""
    return (content or "").strip().lower() in STYLE_CMDS


def is_shuati_cmd(content: str | None) -> bool:
    """精确匹配 /shuati：在右侧打开刷题面板。"""
    return (content or "").strip().lower() in SHUATI_CMDS


def style_toggle_ack(new_style: str) -> str:
    return STYLE_ON_ACK if new_style == "tsundere" else STYLE_OFF_ACK


_STUDY_SESSION_TITLE_PREFIX = "关卡学习"


class ChatService:
    """对话领域服务。"""

    # ---- 会话管理 ----

    def create_session(self, db: Session, title: str = "对话", kind: str = "chat") -> ChatSession:
        session = ChatSession(title=title, kind=kind or "chat")
        db.add(session)
        db.commit()
        db.refresh(session)
        _enqueue_chat_session(db, session)
        return session

    def get_session(self, db: Session, session_id: str) -> ChatSession:
        session = db.get(ChatSession, session_id)
        if not session:
            raise NotFoundError("会话不存在")
        return session

    def list_sessions(self, db: Session) -> list[dict]:
        sessions = db.query(ChatSession).order_by(ChatSession.updated_at.desc()).all()
        result = []
        for s in sessions:
            count = db.query(ChatMessage).filter(ChatMessage.session_id == s.id).count()
            kind = getattr(s, "kind", None) or "chat"
            title = s.title or ""
            # 老的学习会话建的时候 kind 还是 "chat"（当时没有分类），
            # 但标题固定是「关卡学习·xxx」，按标题认回来，不然全挤在「对话」组里
            if kind == "chat" and title.startswith(_STUDY_SESSION_TITLE_PREFIX):
                kind = "study"
            result.append({
                "id": s.id,
                "title": title,
                "kind": kind,
                "crisis": bool(getattr(s, "crisis", False)),
                "created_at": s.created_at.isoformat() if s.created_at else None,
                "updated_at": s.updated_at.isoformat() if s.updated_at else None,
                "message_count": count,
            })
        return result

    def get_history(self, db: Session, session_id: str) -> list[dict]:
        msgs = (
            db.query(ChatMessage)
            .filter(ChatMessage.session_id == session_id)
            .order_by(ChatMessage.created_at, _ROWID)
            .all()
        )
        out = []
        for m in msgs:
            payload = json.loads(m.payload) if m.payload else None
            out.append({
                "id": m.id,
                "role": m.role,
                "content": m.content,
                "reasoning_content": m.reasoning_content,
                "citations": json.loads(m.citations) if m.citations else None,
                "payload": payload,
                "attachments": json.loads(m.attachments) if m.attachments else None,
                "created_at": m.created_at.isoformat() if m.created_at else None,
            })
        return out

    def delete_session(self, db: Session, session_id: str) -> None:
        self.get_session(db, session_id)
        # 先把消息 id 记下来：删完就查不到了，而它们也要推墓碑
        message_ids = [
            mid
            for (mid,) in db.query(ChatMessage.id)
            .filter(ChatMessage.session_id == session_id)
            .all()
        ]
        db.query(ChatMessage).filter(ChatMessage.session_id == session_id).delete()
        db.delete(db.get(ChatSession, session_id))
        db.commit()

        # 删除必须入队墓碑（契约 §3.6.5）：只删本地的话云端还在，
        # 下次 pull 会把整段会话**复活**（实测：平板上删掉 21 个会话，
        # 一 pull 全回来了）。业务数据已提交，再入队。
        from .sync import sync_service

        try:
            for mid in message_ids:
                sync_service.enqueue(db, "chat_messages", str(mid), "delete")
            sync_service.enqueue(db, "chat_sessions", session_id, "delete")
        except Exception:  # noqa: BLE001 - 入队失败不能影响删除本身
            logger.warning("会话删除入队失败 session=%s", session_id, exc_info=True)

    def _save_message(
        self,
        db: Session,
        session_id: str,
        role: str,
        content: str,
        reasoning: Optional[str],
        citations: Optional[list],
        payload: Optional[dict] = None,
        attachments: Optional[list[str]] = None,
    ) -> str:
        msg = ChatMessage(
            session_id=session_id,
            role=role,
            content=content,
            reasoning_content=reasoning,
            citations=json.dumps(citations, ensure_ascii=False) if citations else None,
            payload=json.dumps(payload, ensure_ascii=False) if payload else None,
            attachments=json.dumps(attachments, ensure_ascii=False) if attachments else None,
        )
        db.add(msg)
        session = db.get(ChatSession, session_id)
        if session:
            session.updated_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(msg)
        _enqueue_chat_message(db, msg)
        return msg.id

    def _load_messages(
        self,
        db: Session,
        session_id: str,
        max_messages: int = 50,
        *,
        skip: int = 0,
    ) -> list[dict]:
        """读最近若干条消息；skip 用于跳过已压缩进长期记忆的老消息。"""
        base = db.query(ChatMessage).filter(ChatMessage.session_id == session_id)
        total = base.count() if skip > 0 else 0
        # 同一批写入的消息 created_at 会完全相同，加 rowid 兜底保证插入顺序
        msgs = (
            base.order_by(ChatMessage.created_at.desc(), _ROWID.desc())
            .limit(max_messages)
            .all()
        )
        msgs.reverse()  # 取的是最近 N 条，翻回时间正序
        # 这条窗口在全会话里的绝对起点（skip 是从会话开头算起的条数）
        start_abs = max(0, total - len(msgs)) if skip > 0 else 0
        rows = []
        for i, m in enumerate(msgs):
            if skip > 0 and start_abs + i < skip:
                continue
            content = m.content or ""
            content += _ui_note_from_payload(m.payload)
            if m.role == "user":
                content = stamp_user_message(content, m.created_at)
            rows.append({
                "role": m.role,
                "content": content,
                "attachments": json.loads(m.attachments) if m.attachments else None,
            })
        return rows

    # ---- 刷题模式（/shuati：右侧面板刷题，题目信息带进对话） ----

    def set_quiz_context(
        self,
        db: Session,
        session_id: str,
        quiz_session_id: Optional[str],
        question_id: Optional[str] = None,
    ) -> None:
        """记录当前在刷哪场会话 / 哪道题；传 None 表示退出刷题模式。"""
        session = db.get(ChatSession, session_id)
        if session is None:
            return
        session.active_quiz_session_id = (quiz_session_id or "").strip() or None
        session.active_quiz_question_id = (question_id or "").strip() or None
        # 换题 / 换会话 → 上一题「已交代过」的标记作废，下一轮重新贴题干
        session.active_quiz_announced_key = None
        # 作答数一起记下：判完题再问，作答数变了 → key 变 → 重新交代
        try:
            session.active_quiz_answered = (
                db.query(QuizAnswer)
                .filter(
                    QuizAnswer.session_id == session.active_quiz_session_id,
                    QuizAnswer.question_id == session.active_quiz_question_id,
                )
                .count()
                if session.active_quiz_session_id and session.active_quiz_question_id
                else 0
            )
        except Exception:  # 计数失败不该让「切题」这个动作失败
            session.active_quiz_answered = 0
        db.commit()

    def _quiz_context_text(self, db: Session, session_id: str | None) -> str:
        """拼给模型的「你正在刷哪题」提示；不在刷题模式返回空串。"""
        if not session_id:
            return ""
        session = db.get(ChatSession, session_id)
        quiz_session_id = getattr(session, "active_quiz_session_id", None) if session else None
        if not quiz_session_id:
            return ""

        from ..models import Document, GlobalQuestion, QuizAnswer, QuizSession, QuizSessionQuestion

        qs = db.get(QuizSession, quiz_session_id)
        if qs is None:
            return ""
        total = (
            db.query(QuizSessionQuestion)
            .filter(QuizSessionQuestion.session_id == qs.id)
            .count()
        )
        answered = db.query(QuizAnswer).filter(QuizAnswer.session_id == qs.id).count()
        doc = db.get(Document, qs.document_id) if qs.document_id else None
        name = qs.title or (doc.display_name if doc else "刷题会话")
        lines = [f"- 正在刷：《{name}》，已完成 {answered}/{total} 题"]

        question_id = getattr(session, "active_quiz_question_id", None)
        if question_id:
            gq = db.get(GlobalQuestion, question_id)
            if gq is not None:
                stem = (gq.stem or "").strip()
                if len(stem) > 600:
                    stem = stem[:600] + "…"
                lines.append(f"- 当前题目（{gq.question_type}）：{stem}")
                if gq.options:
                    try:
                        opts = json.loads(gq.options)
                        if isinstance(opts, list) and opts:
                            lines.append(
                                "- 选项：" + "；".join(
                                    f"{o.get('key')}. {o.get('text')}" for o in opts
                                )
                            )
                    except Exception:
                        pass
                lines.extend(self._quiz_answer_lines(db, qs.id, gq))
        return "\n".join(lines)

    # ---- 学习关卡（/study/chapter/:planId：左侧关卡、右侧 Tina） ----

    def set_study_context(
        self,
        db: Session,
        session_id: str,
        plan_id: Optional[str],
        level_index: Optional[int] = None,
        question_id: Optional[str] = None,
    ) -> None:
        """记录当前在学哪份关卡计划 / 第几关 / 哪道题；全传 None 表示离开关卡页。"""
        session = db.get(ChatSession, session_id)
        if session is None:
            return
        session.active_study_plan_id = (plan_id or "").strip() or None
        session.active_study_level_index = level_index if plan_id else None
        session.active_study_question_id = (question_id or "").strip() or None
        if not session.active_study_plan_id:
            # 离开关卡页：连「已交代过」也一起清掉
            session.active_study_announced_key = None
        db.commit()

    @staticmethod
    def _study_context_key(session) -> str:
        """「哪一题」的身份：同一题的追问共用一把 key。"""
        return ":".join(
            [
                getattr(session, "active_study_plan_id", None) or "",
                str(getattr(session, "active_study_level_index", None) or 0),
                getattr(session, "active_study_question_id", None) or "-",
            ]
        )

    def _study_context_text(self, db: Session, session_id: str | None) -> str:
        """拼「他正在第几关、看哪道题、卡在哪」这段前缀，不在关卡页返回空串。

        学习页只有点「问一句 / 我卡住了」时才把上下文写进消息里；
        用户自己在输入框手打的问题本来什么都不带，靠这段补上（见 _with_study_context）。
        """
        if not session_id:
            return ""
        session = db.get(ChatSession, session_id)
        plan_id = getattr(session, "active_study_plan_id", None) if session else None
        if not plan_id:
            return ""

        from ..models import (
            ChapterStudyPlan,
            ChapterStudyPlanProgress,
            GlobalQuestion,
            StudyPlanStuck,
        )

        plan = db.get(ChapterStudyPlan, plan_id)
        if plan is None:
            return ""
        try:
            plan_json = json.loads(plan.plan_json or "{}")
        except Exception:
            plan_json = {}
        levels = plan_json.get("levels") or []
        progress = db.get(ChapterStudyPlanProgress, plan.id)

        level_index = getattr(session, "active_study_level_index", None)
        if level_index is None and progress is not None:
            level_index = progress.current_level or 0
        level_index = max(0, int(level_index or 0))
        level = levels[level_index] if level_index < len(levels) else None

        chapter = plan.chapter_title or (level or {}).get("title") or "这一章"
        total = len(levels) or "?"
        head = f"【学习关卡】《{chapter}》第 {level_index + 1}/{total} 关"
        kp = (level or {}).get("knowledge_point") or {}
        if kp.get("title"):
            head += f" · 知识点：{kp['title']}"
        lines = [head]

        points = [str(p).strip() for p in (kp.get("points") or []) if str(p).strip()]
        if points:
            lines.append("本关要点：" + "；".join(points[:3]))

        question_id = getattr(session, "active_study_question_id", None)
        if question_id:
            gq = db.get(GlobalQuestion, question_id)
            if gq is not None:
                stem = (gq.stem or "").strip()
                if len(stem) > 600:
                    stem = stem[:600] + "…"
                lines.append(f"当前题目（{gq.question_type}）：{stem}")
                if gq.options:
                    try:
                        opts = json.loads(gq.options)
                        if isinstance(opts, list) and opts:
                            lines.append(
                                "选项：" + "；".join(
                                    f"{o.get('key')}. {o.get('text')}" for o in opts
                                )
                            )
                    except Exception:
                        pass
            lines.extend(self._study_answer_lines(progress, question_id))

        stuck = (
            db.query(StudyPlanStuck)
            .filter(StudyPlanStuck.plan_id == plan.id)
            .order_by(StudyPlanStuck.created_at.desc())
            .limit(3)
            .all()
        )
        if stuck:
            labels = [STUCK_REASON_LABEL.get(s.reason or "", "卡住了") for s in stuck]
            lines.append("他最近卡住的点：" + "、".join(dict.fromkeys(labels)))
        return "\n".join(lines)

    @staticmethod
    def _quiz_context_key(session) -> str:
        """「哪一题 + 答没答」的身份：同一题没变化时共用一把 key。

        题目 id 变了、或者这题刚判过（作答数变了），都算变化 —— 那时候才需要
        重新把题目内容带给模型；只是接着追问「为什么选 B」，不用再贴一遍题干。
        """
        return ":".join(
            [
                getattr(session, "active_quiz_session_id", None) or "",
                getattr(session, "active_quiz_question_id", None) or "-",
                str(getattr(session, "active_quiz_answered", None) or 0),
            ]
        )

    def _with_quiz_context(self, db: Session, session_id: str, content: str) -> str:
        """把「你正在刷哪题」附在用户消息前面 —— **不进系统提示词**。

        两个约束：
        1. 系统提示词是 prompt 缓存的前缀：里面只要有一个字符变，整段缓存就废。
           刷题上下文随用户进出面板而变，所以和关卡上下文一样跟着这一轮走。
        2. **同一题没变化就不重复带**：接着追问「为什么选 B」时，题干上一轮已经在
           历史里了，再贴一遍纯属浪费 token。题目换了 / 刚判过（作答数变了）才重新交代。
        """
        body = (content or "").strip()
        if body.startswith("【刷题模式】"):
            return body
        ctx = self._quiz_context_text(db, session_id)
        if not ctx:
            return content
        session = db.get(ChatSession, session_id)
        if session is None:
            return content
        key = self._quiz_context_key(session)
        if (getattr(session, "active_quiz_announced_key", None) or "") == key:
            return content  # 同一题、状态没变：只说自己的问题
        session.active_quiz_announced_key = key
        db.commit()
        block = (
            "【刷题模式】\n"
            f"{ctx}\n"
            "- 他正在右侧面板做这道题：直接围绕它讲，不用再调 search_questions 找题"
        )
        return f"{block}\n\n{body}" if body else block

    def _with_study_context(self, db: Session, session_id: str, content: str) -> str:
        """把上面那段附在用户消息前面 —— **换题/换关才交代一次**，同一题的追问不再重复。

        和关卡页自己拼的【学习关卡】前缀同一套写法；消息里已经带了前缀（按钮发的）
        就原样放行，也不记「已交代」（那条只带关卡和知识点，没带当前题目）。
        """
        body = (content or "").strip()
        if body.startswith("【学习关卡】"):
            return body
        session = db.get(ChatSession, session_id)
        if session is None:
            return content
        prefix = self._study_context_text(db, session_id)
        if not prefix:
            return content
        key = self._study_context_key(session)
        if (getattr(session, "active_study_announced_key", None) or "") == key:
            return content  # 这一题已经交代过，后面追问只说自己的问题
        session.active_study_announced_key = key
        db.commit()
        return f"{prefix}\n\n{body}" if body else prefix

    def _study_answer_lines(self, progress, question_id: str) -> list[str]:
        """这道题在本关的作答状态（答对 / 错了几次 / 还没提交）。"""
        if progress is None:
            return []
        try:
            cleared = json.loads(progress.cleared_json or "[]")
        except Exception:
            cleared = []
        if question_id in (cleared or []):
            return ["这道题他已经答对了"]
        try:
            attempts = json.loads(progress.attempts_json or "{}")
        except Exception:
            attempts = {}
        times = int(attempts.get(question_id) or 0)
        if times <= 0:
            return ["这道题他还没提交答案"]
        return [f"这道题他已经答错 {times} 次，还没通过"]

    def _quiz_answer_attachments(self, db: Session, session) -> list[str]:
        """刷题模式下当前题拍照作答的图片 id（最多 2 张）。"""
        quiz_session_id = getattr(session, "active_quiz_session_id", None)
        question_id = getattr(session, "active_quiz_question_id", None)
        if not quiz_session_id or not question_id:
            return []

        from ..models import QuizAnswer

        answer = (
            db.query(QuizAnswer)
            .filter(
                QuizAnswer.session_id == quiz_session_id,
                QuizAnswer.question_id == question_id,
            )
            .first()
        )
        if answer is None or not answer.attachments:
            return []
        try:
            ids = json.loads(answer.attachments)
        except Exception:
            return []
        if not isinstance(ids, list):
            return []
        return [str(x) for x in ids if x][:2]

    def _quiz_answer_lines(self, db: Session, quiz_session_id: str, question) -> list[str]:
        """这道题在本次会话里的作答状态（对/错/我不会/没做），供模型参考。"""
        from ..models import QuizAnswer

        answer = (
            db.query(QuizAnswer)
            .filter(
                QuizAnswer.session_id == quiz_session_id,
                QuizAnswer.question_id == question.id,
            )
            .first()
        )
        if answer is None:
            return ["- 这道题他还没提交答案"]

        status_label = {
            "correct": "答对了",
            "wrong": "答错了",
            "partial": "部分正确",
            "unknown": "标记了「我不会」",
        }.get(answer.status or "", answer.status or "已作答")

        if answer.status == "unknown":
            return [f"- 这道题他已经作答：{status_label}"]

        user_answer = (answer.user_answer or "").strip()
        if answer.attachments:
            # 后端存图片作答时会写成占位符「（图片作答）」，这里补一句说明图片已随消息附上
            if not user_answer or user_answer == "（图片作答）":
                user_answer = "（拍照作答，答卷图片随本轮消息附上）"
            else:
                user_answer += "（另附答卷图片）"
        if len(user_answer) > 300:
            user_answer = user_answer[:300] + "…"
        line = f"- 这道题他已经作答：{status_label}"
        if user_answer:
            line += f"；他填的答案是：{user_answer}"
        return [line]

    def _maybe_compress_async(self, session_id: str) -> None:
        """上下文占用到 70% 窗口时，后台线程把最老的一批消息压成长期记忆。

        占用取模型 API 返回的 prompt_tokens（上一轮请求实测值），不靠字符估算。
        放后台跑：压缩要调一次模型，不该把本轮回复卡住。
        """
        from ..services.memory import should_compress

        db0 = SessionLocal()
        try:
            session = db0.get(ChatSession, session_id)
            used = int(getattr(session, "last_prompt_tokens", 0) or 0) if session else 0
        finally:
            db0.close()
        if not should_compress(used):
            return

        def worker() -> None:
            from ..services.memory import maybe_compress_history

            db2 = SessionLocal()
            try:
                session = db2.get(ChatSession, session_id)
                if session is not None:
                    maybe_compress_history(db2, session)
            except Exception:
                logger.exception("历史压缩失败")
            finally:
                db2.close()

        threading.Thread(target=worker, daemon=True, name="chat-memory-compress").start()

    def record_usage(self, session_id: str, prompt_tokens: int) -> None:
        """记录本次请求模型 API 返回的上下文占用，供下一轮判断是否压缩。"""
        tokens = int(prompt_tokens or 0)
        if tokens <= 0:
            return
        db = SessionLocal()
        try:
            session = db.get(ChatSession, session_id)
            if session is None:
                return
            session.last_prompt_tokens = tokens
            db.commit()
        except Exception:
            logger.warning("记录上下文占用失败", exc_info=True)
        finally:
            db.close()

    def session_in_crisis(self, db: Session, session_id: str) -> bool:
        session = db.get(ChatSession, session_id)
        return bool(session and getattr(session, "crisis", False))

    def enable_crisis(self, db: Session, session_id: str) -> None:
        """打开危机人设，不写入任何聊天消息。"""
        session = self.get_session(db, session_id)
        session.crisis = True
        if not session.title or session.title == "对话":
            session.title = "缇娜"
        db.commit()

    def session_kind(self, db: Session, session_id: str) -> str:
        session = db.get(ChatSession, session_id)
        return (getattr(session, "kind", None) or "chat") if session else "chat"

    def _onboarding_active(self, db: Session, session_id: str) -> bool:
        if self.session_kind(db, session_id) != "onboarding":
            return False
        from ..services.profile import get_or_create_profile

        profile = get_or_create_profile(db)
        return (profile.onboarding_status or "pending") != "completed"

    def _tina_prompt_vars(self, db: Session, session_id: str | None = None) -> dict:
        from ..services.profile import get_or_create_profile
        from ..services.task import get_active_goal, library_brief, list_today_tasks

        profile = get_or_create_profile(db)
        goal = get_active_goal(db)
        pending = []
        try:
            pending = [t.title for t in list_today_tasks(db) if t.status == "pending"]
        except Exception:
            pending = []
        shown = onboarding_cards_shown(db, profile.onboarding_session_id)
        style = session_tina_style(db, session_id) if session_id else "default"
        from ..services.memory import memory_brief_lines

        memories = memory_brief_lines(db)
        return {
            "nickname": profile.nickname or "",
            "role": profile.role or "",
            "goal_text": (goal.text if goal else "") or "",
            "onboarding_status": profile.onboarding_status or "pending",
            "goal_card_shown": "goal_card" in shown,
            "docs_card_shown": "docs_card" in shown,
            "books": library_brief(db),
            "today_pending": pending,
            "user_memories": memories,
            # 注意：**刷题上下文和当前时间都不放这里**。
            # 系统提示词是 prompt 缓存的前缀，放会变的东西 = 每次全价重算。
            # 刷题上下文由 _with_quiz_context 拼进用户消息；时间由 stamp_user_message 打戳。
            "include_chat_tools": True,
            "plugin_tools": self._plugin_tools_section(),
            "tina_style": style,
        }

    def _plugin_tools_section(self) -> str:
        """插件工具清单（用户装的 MCP），没有插件时返回空串。

        单独抽出来是为了让插件加载失败不影响正常对话：注册表内部已经吞掉异常，
        这里再兜一层，最坏情况就是提示词里没有插件段落。
        """
        try:
            from ..plugins.registry import plugin_registry

            return plugin_registry.prompt_section()
        except Exception:
            logger.warning("生成插件工具段落失败", exc_info=True)
            return ""

    def _tina_style(self, db: Session, session_id: str | None = None) -> str:
        if session_id:
            return session_tina_style(db, session_id)
        return "default"

    def apply_style_command(self, db: Session, session_id: str, content: str) -> tuple[str, str]:
        """处理 /tina：仅切换本会话风格（不写全局档案），返回 (新风格, 助手回复)。"""
        user_content = (content or "").strip() or "/tina"
        self._save_message(db, session_id, "user", user_content, None, None)
        new_style = session_tina_style(db, session_id)
        ack = style_toggle_ack(new_style)
        self._save_message(db, session_id, "assistant", ack, None, None)
        session = db.get(ChatSession, session_id)
        if session and (not session.title or session.title == "对话"):
            session.title = "切换缇娜风格"
            db.commit()
        return new_style, ack

    async def send_message(
        self,
        db: Session,
        session_id: str,
        content: str,
        collection_id: Optional[str],
        *,
        stream: bool,
        crisis: bool = False,
        remaining_pages: Optional[list[str]] = None,
        kickoff: bool = False,
        attachments: Optional[list[str]] = None,
        plugin_context: Optional[dict] = None,
        plugin_skills: Optional[list[dict]] = None,
    ):
        """发送消息，返回 (agent, session_id, 本轮用户原文, tools, mood_actions, media)。

        media：多模态调用参数（{multimodal, file_ids, image_paths}），纯文本时为空 dict。
        引导未完成时：同一套 Tina + 引导工具，不是问卷 Agent。

        ``plugin_context``：插件页面（C2 host）带来的本轮上下文。只注入**本轮
        agent 实例**的 system prompt（不写库、不改用户消息、不影响下一轮），
        结构校验与权限校验在 ``api/chat.py`` + ``plugins/host_ui.py``。

        ``plugin_skills``：用户本轮选中的插件技能（F11，``api.skill`` 声明）。
        同样只注入本轮 system prompt；结构/存在性/信任校验在 ``api/chat.py``。

        人设映射（P4-10）：本方法按分支传 ``persona`` 给组装函数——正常对话
        ``normal``（片段 + 技能 + 页面上下文）；危机 ``crisis`` / 引导 ``onboarding``
        只允许**内置插件**的 append 片段（外部插件片段、技能、override 都不注入），
        避免插件文案替换危机干预/引导流程。
        """
        session = self.get_session(db, session_id)
        if crisis:
            session.crisis = True
            db.commit()

        onboarding_active = self._onboarding_active(db, session_id)
        vars_ = self._tina_prompt_vars(db, session_id)
        user_content = (content or "").strip()

        # 图片附件：先落本地路径，再上传服务端换 file_id（失败则退回 base64）
        from ..core.llm import prepare_images

        image_paths, file_ids = await prepare_images(attachments)
        multimodal = bool(image_paths)
        if image_paths:
            from pathlib import Path as _Path

            saved_attachments: Optional[list[str]] = [_Path(p).name for p in image_paths]
        else:
            saved_attachments = None
            # 刷题模式：当前题是拍照作答时，把他那张答卷也带给模型，
            # 否则模型只看到「（拍照作答）」四个字，没法点评他写的步骤。
            quiz_attachments = self._quiz_answer_attachments(db, session)
            if quiz_attachments:
                image_paths, file_ids = await prepare_images(quiz_attachments)
                multimodal = bool(image_paths)

        if kickoff and onboarding_active:
            user_content = ONBOARDING_KICKOFF_KNOWN if vars_["nickname"] else ONBOARDING_KICKOFF_NEW
        elif kickoff:
            user_content = user_content or "开始引导"
        elif not user_content:
            if onboarding_active:
                user_content = ONBOARDING_KICKOFF_KNOWN if vars_["nickname"] else ONBOARDING_KICKOFF_NEW
            else:
                user_content = ""
        if not kickoff:
            # 先确认 LLM 凭据可用（云端网关或直连模型），再写用户消息；
            # 否则会留下「有提问没回复」的脏历史。
            try:
                from .gateway import llm_config_ready, llm_not_ready_message

                if not llm_config_ready(db):
                    from ..core.errors import AppError

                    raise AppError(
                        llm_not_ready_message(),
                        status_code=503,
                        code="LLM_NOT_READY",
                    )
            except AppError:
                raise
            except Exception:  # noqa: BLE001 - 检查失败交给后续 LLM 层报错
                pass
            if not user_content:
                user_content = " "
            # 学习关卡：把「第几关 / 哪道题 / 卡在哪」附在这条用户消息前面
            # （不写进系统提示词：系统提示词保持稳定，上下文只跟着这一轮走）
            user_content = self._with_study_context(db, session_id, user_content)
            # 刷题模式同理：题目上下文跟着这一轮走，别污染系统提示词
            user_content = self._with_quiz_context(db, session_id, user_content)
            self._save_message(
                db, session_id, "user", user_content, None, None, attachments=saved_attachments
            )
            if onboarding_active and ("先跳过资料" in user_content or "已经上传了资料" in user_content):
                from ..services.profile import update_profile

                update_profile(db, onboarding_status="completed")

        # 历史必须在建 agent 之前读：历史里有图时，即使本轮没带图，也得用多模态 Agent，
        # 否则模型看不到上一张图（只能收到一条空文本）。
        # memory_cursor 之前的消息已压进长期记忆，不再回放。
        cursor = int(getattr(session, "memory_cursor", 0) or 0)
        history = self._load_messages(db, session_id, skip=cursor)
        # 上下文占用到窗口 70%（上一轮 API 返回的 prompt_tokens）时，
        # 后台把最老的一批消息压成长期记忆；压缩不阻塞本轮。
        if not kickoff:
            self._maybe_compress_async(session_id)
        prior = history if kickoff else history[:-1]
        history_image_idx = {
            i for i, m in enumerate(prior) if m.get("attachments")
        }
        # 只回放最近几轮的图，控制 token
        keep_idx = set(sorted(history_image_idx)[-_MAX_HISTORY_IMAGE_TURNS:])
        multimodal = multimodal or bool(keep_idx)

        mood = TinaMoodActions()
        if onboarding_active:
            from ..tools.onboarding_tools import OnboardingTools

            chat_tools = ChatTools(collection_id=collection_id)
            onboard_tools = OnboardingTools()
            tools = ToolBundle(chat_tools, onboard_tools)
            system_prompt = _compose_plugin_system_prompt(
                render_prompt("chat/onboarding_agent.md.j2", **vars_),
                persona="onboarding",
                plugin_skills=plugin_skills,
                plugin_context=plugin_context,
            )
            agent = create_agent(
                tools=_with_plugins(tools.get_tools()),
                system_prompt=system_prompt,
                max_tool_loop=8,
                keyword_actions=mood.actions,
                multimodal=multimodal,
                mcp_client=_plugin_mcp_client(),
            )
        else:
            tools = ChatTools(collection_id=collection_id)
            in_crisis = self.session_in_crisis(db, session_id)
            if in_crisis:
                system_prompt = _compose_plugin_system_prompt(
                    render_prompt(
                        "chat/tina_crisis.md.j2",
                        remaining_pages=remaining_pages or [],
                        # 危机人设同样挂着插件工具（下面 create_agent 里 _with_plugins），
                        # 提示词里不提一句模型就不会用 → 必须把变量传进来
                        plugin_tools=vars_["plugin_tools"],
                    ),
                    persona="crisis",
                    plugin_skills=plugin_skills,
                    plugin_context=plugin_context,
                )
            else:
                system_prompt = _compose_plugin_system_prompt(
                    render_prompt("chat/zhishi_agent.md.j2", **vars_),
                    persona="normal",
                    plugin_skills=plugin_skills,
                    plugin_context=plugin_context,
                )
            agent = create_agent(
                tools=_with_plugins(tools.get_tools()),
                system_prompt=system_prompt,
                keyword_actions=mood.actions,
                multimodal=multimodal,
                mcp_client=_plugin_mcp_client(),
            )

        for i, msg in enumerate(prior):
            if i in keep_idx:
                # 历史图片按 file_id 重新带上（FilesAPI 按 sha256 命中缓存，不会重复上传）
                _, fids = await prepare_images(msg.get("attachments"))
                if fids:
                    agent.context_manager.add_user_message(
                        instruction=(msg["content"] or "").strip() or None,
                        file_id=fids,
                    )
                    continue
            agent.add_message(role=msg["role"], content=msg["content"])

        session = db.get(ChatSession, session_id)
        kind = (getattr(session, "kind", None) or "chat") if session else "chat"
        if session and kind != "onboarding" and (not session.title or session.title == "对话"):
            # 标题取用户自己说的那句（去掉前面可能附上的【学习关卡】块）
            title_src = user_content.strip()
            if title_src.startswith("【学习关卡】") and "\n\n" in title_src:
                title_src = title_src.split("\n\n", 1)[1].strip()
            session.title = (title_src[:40] or "对话")
            db.commit()

        media = (
            {"multimodal": True, "file_ids": file_ids, "image_paths": image_paths}
            if multimodal
            else {}
        )
        return agent, session_id, stamp_user_message(user_content), tools, mood, media

    def persist_assistant(
        self,
        session_id: str,
        content: str,
        reasoning: Optional[str] = None,
        citations: Optional[list] = None,
        payload: Optional[dict] = None,
    ) -> str:
        db = SessionLocal()
        try:
            return self._save_message(db, session_id, "assistant", content, reasoning, citations, payload)
        finally:
            db.close()

    def update_widget_result(
        self,
        message_id: str,
        question_id: str,
        result: dict,
        user_answer: Optional[str] = None,
    ) -> None:
        db = SessionLocal()
        try:
            msg = db.get(ChatMessage, message_id)
            if not msg:
                return
            try:
                payload = json.loads(msg.payload) if msg.payload else {}
            except json.JSONDecodeError:
                payload = {}
            widgets = payload.get("widgets") or []
            for w in widgets:
                q = w.get("question") or {}
                if q.get("question_id") == question_id:
                    w["result"] = result
                    w["user_answer"] = user_answer
            payload["widgets"] = widgets
            for block in payload.get("blocks") or []:
                if block.get("type") != "widget":
                    continue
                widget = block.get("widget") or {}
                q = widget.get("question") or {}
                if q.get("question_id") == question_id:
                    widget["result"] = result
                    widget["user_answer"] = user_answer
            msg.payload = json.dumps(payload, ensure_ascii=False)
            db.commit()
        finally:
            db.close()

    async def consume_and_save(
        self, agent, session_id: str, user_content: str, chat_tools=None, media: Optional[dict] = None
    ) -> tuple[str, Optional[str], list[dict]]:
        """消费 agent 流式输出，保存 assistant 消息，返回 (内容, reasoning, citations)。"""
        from ..core.llm import predict_stream

        full = ""
        reasoning = ""
        citations: list[dict] = []
        widgets: list[dict] = []
        tips: list[dict] = []
        onboarding: list[dict] = []
        plots: list[dict] = []
        canvases: list[dict] = []
        blocks: list[dict] = []
        try:
            async for chunk in predict_stream(agent, user_content, **(media or {})):
                w, t, o, p, cv = drain_tool_ui(chat_tools)
                _merge_tool_ui(widgets, tips, onboarding, plots, canvases, blocks, w, t, o, p, cv)
                c, r = visible_assistant_delta(chunk)
                if c:
                    full += c
                    _append_text_block(blocks, c)
                if r:
                    reasoning += r
        except Exception as e:
            logger.exception("chat 流式失败")
            err = f"（出错了：{format_agent_error(e)}）"
            if not full:
                full = err
                _append_text_block(blocks, err)
        w, t, o, p, cv = drain_tool_ui(chat_tools)
        _merge_tool_ui(widgets, tips, onboarding, plots, canvases, blocks, w, t, o, p, cv)

        payload = pack_assistant_payload(widgets, onboarding, tips, blocks, plots, canvases)
        persist_text = last_assistant_raw_text(agent) or full
        self.persist_assistant(session_id, persist_text, reasoning or None, citations or None, payload)
        return persist_text, reasoning or None, citations


# 模块级单例
chat_service = ChatService()
