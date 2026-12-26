"""系统级配置 API（写回 config.yml）。"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..core import tina_env
from ..core.config import config
from ..core.database import get_db
from ..core.errors import AppError
from ..services.mineru import mineru_service

router = APIRouter(prefix="/api/v1/system", tags=["system"])

_PLUGIN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _safe_plugin_id(raw: str) -> str:
    """插件 ID 只允许单段安全字符；目录穿越/绝对路径/空 id 一律拒绝。"""
    plugin_id = str(raw or "").strip()
    if not plugin_id or plugin_id in {".", ".."} or not _PLUGIN_ID_RE.fullmatch(plugin_id):
        raise AppError("非法插件 ID", status_code=400, code="INVALID_PLUGIN_ID")
    return plugin_id


# ---- 提示词浏览 ----
#
# 用户能直接看到「Tina 到底被怎么交代的」，比黑箱可信。标题/说明写在这里而不是
# 从文件里抠，是因为模板首行常是「你是…」的正文，抽出来当标题反而看不懂。

_PROMPT_TITLES: dict[str, str] = {
    "chat/zhishi_agent": "主对话人设（Tina）",
    "chat/onboarding_agent": "新手引导",
    "chat/tina_crisis": "情绪危机应对",
    "chat/tina_tsundere": "傲娇模式",
    "chat/task_agent": "今日任务派发",
    "chat/zhishi_rag_context": "RAG 检索结果注入",
    "companion/chat": "陪读对话",
    "dashboard/suggestions_system": "首页建议（系统侧）",
    "dashboard/suggestions_user": "首页建议（用户侧）",
    "question_gen/generate_questions": "出题 Agent",
    "quiz/grade_prompt": "AI 判题（用户消息）",
    "quiz/grade_system": "AI 判题（系统提示）",
    "report/report_input": "学习报告（输入）",
    "report/report_system": "学习报告（系统提示）",
    "study_plan/answer_doubt": "关卡答疑",
    "study_plan/knowledge_points": "知识点提炼",
    "study_plan/select_questions": "关卡编排（切关 + 挑题）",
    "training/training_coach": "专项训练教练",
    "tutor/socratic_prompt": "苏格拉底式讲题（用户消息）",
    "tutor/socratic_rules": "苏格拉底式讲题（规则）",
}

_PROMPT_DESCRIPTIONS: dict[str, str] = {
    "chat/zhishi_agent": "Tina 的完整人设、工具使用规则、回答风格。每次聊天都会带上。",
    "chat/onboarding_agent": "首次使用时引导用户上传资料、定目标。",
    "chat/tina_crisis": "识别到用户情绪低落 / 焦虑时切换的人设。",
    "chat/tina_tsundere": "傲娇语气彩蛋。",
    "chat/task_agent": "每天根据学情决定派什么任务给用户。",
    "chat/zhishi_rag_context": "把检索到的资料片段拼进对话上下文的模板。",
    "companion/chat": "伴读模式（边看资料边聊）的人设。",
    "dashboard/suggestions_system": "首页「今天做点什么」建议的系统提示。",
    "dashboard/suggestions_user": "首页建议的用户消息模板。",
    "question_gen/generate_questions": "出题 Agent：按页读原文、出题、判难度、写解析。",
    "quiz/grade_prompt": "主观题判题时发给模型的内容（题干 + 答案 + 用户作答）。",
    "quiz/grade_system": "判题模型的评分标准与输出格式。",
    "report/report_input": "生成学习报告时输入的数据模板。",
    "report/report_system": "学习报告的人设与结构要求。",
    "study_plan/answer_doubt": "关卡里点「我有疑惑」时的答疑提示。",
    "study_plan/knowledge_points": "从章节原文里提炼关键点与详细说明。",
    "study_plan/select_questions": "把一章切成几关、每关挑哪些题、写要点和疑惑点。",
    "training/training_coach": "专项训练（针对薄弱点）的教练提示。",
    "tutor/socratic_prompt": "讲题时发给模型的题目与上下文。",
    "tutor/socratic_rules": "苏格拉底式引导的规则：不直接给答案、一步步问。",
}


def _prompts_root():
    """提示词目录（开发时 backend/prompts，冻结后在 _MEIPASS/prompts）。"""
    from pathlib import Path

    from ..core.paths import resource_dir

    return Path(resource_dir()) / "prompts"


class MineruSettingsOut(BaseModel):
    mode: Literal["local", "cloud"]
    api_token: str = ""
    api_base: str = "https://mineru.net"
    model_version: Literal["pipeline", "vlm"] = "vlm"
    pdf_parse_policy: Literal["smart", "all", "scanned_only"] = "smart"
    # 扫描件是否优先走 zhixu 网关的 /v1/ocr（默认开；关掉回本地 mineru-api）
    ocr_via_gateway: bool = True
    config_path: str = ""
    # 运行时状态
    installed: bool = False
    available: bool = False
    installing: bool = False
    install_dir: str = ""


class MineruSettingsUpdate(BaseModel):
    mode: Optional[Literal["local", "cloud"]] = None
    api_token: Optional[str] = None
    api_base: Optional[str] = Field(default=None, description="如 https://mineru.net")
    model_version: Optional[Literal["pipeline", "vlm"]] = None
    pdf_parse_policy: Optional[Literal["smart", "all", "scanned_only"]] = None
    ocr_via_gateway: Optional[bool] = None


# ---- LLM（云端网关路由状态 + 兼容旧 tina.env 视图）----
#
# 运行时所有 AI 调用均固定走云端网关（短效 Key 自动续期，缺凭据时返回
# 503 LLM_NOT_READY，不再回退本地 tina.env）；以下 `tina_env` 字段仅作为
# 旧接口兼容视图保留。


class LlmModelOption(BaseModel):
    """内置可选模型（仅展示价格/规格，不用于计费）。"""

    id: str
    provider_id: str
    provider_name: str
    model_id: str
    label: str
    base_url: str
    context_window: int = 0
    max_output: int = 0
    modalities: list[str] = Field(default_factory=list)
    pricing: dict[str, object] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)
    recommended: bool = False


class LlmSettingsOut(BaseModel):
    api_key: str = ""  # 打码后的（sk-****abcd）
    api_key_set: bool = False
    base_url: str = ""
    model_name: str = ""
    env_path: str = ""
    # 路由状态：gateway=云端网关就绪；tina_env=旧接口兼容视图；direct=直连供应商 API
    provider: Literal["gateway", "tina_env", "direct"] = "tina_env"
    gateway_ready: bool = False
    gateway_email: Optional[str] = None
    # 旧配置视图：tina.env 里是否残留本地 key（仅兼容展示，运行时不生效）
    local_key_set: bool = False
    # 扫描件是否用云端 OCR（网关）—— 和 MinerU 设置里的是同一个开关
    ocr_via_gateway: bool = True
    # 模型来源：默认云端网关；用户可切换直连模型 API
    mode: Literal["gateway", "direct"] = "gateway"
    provider_id: str = ""
    provider_name: str = ""
    direct_ready: bool = False
    models: list[LlmModelOption] = Field(default_factory=list)


class LlmSettingsUpdate(BaseModel):
    mode: Optional[Literal["gateway", "direct"]] = None
    provider_id: Optional[str] = None
    model_id: Optional[str] = None
    api_key: Optional[str] = None
    base_url: Optional[str] = None
    model_name: Optional[str] = None
    ocr_via_gateway: Optional[bool] = None


def _mask_key(key: str) -> str:
    """只露后 4 位：sk-xxxxxxxxabcd → sk-****abcd。"""
    value = (key or "").strip()
    if not value:
        return ""
    if len(value) <= 8:
        return "****"
    return f"{value[:3]}****{value[-4:]}"


def _write_tina_env(updates: dict) -> None:
    """更新 tina.env 里指定的键，保留注释和顺序；新键追加到末尾。"""
    tina_env.write_env(updates)


def _llm_out(db: Optional[Session] = None) -> LlmSettingsOut:
    """LLM 配置视图。

    - 网关模式：显示云端网关（短效 Key 脱敏）；未登录时保留旧 tina.env 兼容视图；
    - 直连模式：显示本地保存的供应商模型/Base URL/脱敏 Key，并附带可选模型目录。
    """
    from ..services import gateway, llm_models

    env = tina_env.read_env()
    status = gateway.gateway_status(db)
    catalog = [LlmModelOption(**item) for item in llm_models.model_catalog()]
    mode = llm_models.current_mode(env)
    if mode == "direct":
        key = str(env.get("LLM_API_KEY") or tina_env.llm_key(env) or "").strip()
        base_url = str(env.get("BASE_URL") or "").strip()
        model_name = str(env.get("MODEL_NAME") or "").strip()
        provider_id = str(env.get("LLM_PROVIDER") or "").strip().lower()
        matched = llm_models.find_model_for_config(base_url, model_name, provider_id)
        if matched is not None:
            provider_id = str(matched["provider_id"])
            provider_name = str(matched["provider_name"])
        else:
            provider_name = next(
                (str(item["provider_name"]) for item in catalog if item.provider_id == provider_id),
                "自定义模型" if model_name else "",
            )
        return LlmSettingsOut(
            api_key=_mask_key(key),
            api_key_set=bool(key),
            base_url=base_url,
            model_name=model_name,
            env_path=str(tina_env.env_path()),
            provider="direct",
            gateway_ready=bool(status["active"]),
            gateway_email=status["email"],
            local_key_set=bool(status["has_local_key"]),
            ocr_via_gateway=bool(status["ocr_via_gateway"]),
            mode="direct",
            provider_id=provider_id,
            provider_name=provider_name,
            direct_ready=bool(key and base_url and model_name),
            models=catalog,
        )

    return LlmSettingsOut(
        api_key=status["api_key"] or _mask_key(tina_env.llm_key(env)),
        api_key_set=bool(status["api_key"] or tina_env.llm_key(env)),
        base_url=status["base_url"],
        model_name=status["model"],
        env_path=str(tina_env.env_path()),
        provider="gateway" if status["active"] else "tina_env",
        gateway_ready=bool(status["active"]),
        gateway_email=status["email"],
        local_key_set=bool(status["has_local_key"]),
        ocr_via_gateway=bool(status["ocr_via_gateway"]),
        mode="gateway",
        provider_id="gateway",
        provider_name="竹渐云端网关",
        direct_ready=bool(llm_models.direct_credentials(env)),
        models=catalog,
    )


def _mineru_out() -> MineruSettingsOut:
    data = config.mineru_settings_public()
    data.update(
        installed=mineru_service.is_installed(),
        available=mineru_service.is_ready(),
        installing=mineru_service.install_status()["state"] == "installing",
        install_dir=str(config.mineru_install_dir),
    )
    return MineruSettingsOut(**data)


@router.get("/mineru", response_model=MineruSettingsOut)
def get_mineru_settings() -> MineruSettingsOut:
    return _mineru_out()


@router.post("/mineru/install")
def install_mineru():
    """一键安装 MinerU 到独立环境（后台执行，配 GET /mineru/install/status 看进度）。"""
    return mineru_service.install_mineru()


@router.get("/mineru/install/status")
def mineru_install_status():
    return mineru_service.install_status()


@router.post("/mineru/release")
def mineru_release():
    """立即释放 mineru-api 进程（空闲时会自动释放）。"""
    return {"released": mineru_service.release()}


@router.get("/llm", response_model=LlmSettingsOut)
def get_llm_settings(db: Session = Depends(get_db)) -> LlmSettingsOut:
    """LLM 状态与兼容配置视图：网关就绪返回云端网关信息，否则返回旧接口兼容的 tina_env 视图。"""
    return _llm_out(db)


@router.put("/llm", response_model=LlmSettingsOut)
def put_llm_settings(
    body: LlmSettingsUpdate, db: Session = Depends(get_db)
) -> LlmSettingsOut:
    """保存模型来源与配置。

    - ``mode=gateway``：切回竹渐云端网关（默认）；
    - ``mode=direct``：选择内置模型目录中的模型并保存供应商 API Key / Base URL /
      模型名到本机 ``tina.env``；切换供应商时必须填写新的 API Key；
    - 不带 ``mode`` 的旧请求：保留原来的 ``api_key/base_url/model_name`` 兼容写入；
    - ``ocr_via_gateway`` 仍写进 ``config.yml``（扫描件是否优先走网关 OCR）。
    """
    from ..services import llm_models

    updates: dict = {}
    data = (
        body.model_dump(exclude_unset=True)
        if hasattr(body, "model_dump")
        else body.dict(exclude_unset=True)
    )
    env_before = tina_env.read_env()
    mode = data.get("mode")

    if mode == "direct":
        provider_id = (
            str(data.get("provider_id") or "").strip().lower()
            or str(env_before.get("LLM_PROVIDER") or "").strip().lower()
        )
        model_id = (
            str(data.get("model_id") or "").strip()
            or str(env_before.get("MODEL_NAME") or "").strip()
        )
        if not model_id:
            raise AppError("请先选择要使用的直连模型", status_code=400, code="LLM_MODEL_REQUIRED")
        model = llm_models.find_model(model_id, provider_id or None)
        if model is None:
            raise AppError(
                "不支持的模型或供应商，请重新选择", status_code=400, code="LLM_MODEL_UNSUPPORTED"
            )
        raw_key = str(data.get("api_key") or "").strip()
        if raw_key and "****" in raw_key:
            raw_key = ""
        existing_key = str(env_before.get("LLM_API_KEY") or "").strip()
        existing_provider = str(env_before.get("LLM_PROVIDER") or "").strip().lower()
        if not raw_key:
            if existing_key and existing_provider == str(model["provider_id"]):
                raw_key = existing_key
            elif existing_key:
                raise AppError(
                    "切换模型供应商需要重新填写 API Key",
                    status_code=400,
                    code="LLM_API_KEY_REQUIRED",
                )
            else:
                raise AppError("直连模型需要填写 API Key", status_code=400, code="LLM_API_KEY_REQUIRED")
        updates.update(
            {
                "LLM_MODE": "direct",
                "LLM_PROVIDER": str(model["provider_id"]),
                "LLM_API_KEY": raw_key,
                "BASE_URL": str(model["base_url"]),
                "MODEL_NAME": str(model["model_id"]),
            }
        )
    else:
        if mode == "gateway":
            updates["LLM_MODE"] = "gateway"
        # 旧字段兼容写入（直连模式下由目录决定 base_url 与模型名，忽略旧字段）
        if "api_key" in data and data["api_key"] is not None:
            key = str(data["api_key"]).strip()
            # 传空串表示"不改"（前端回显的是打码值，用户没动它就别覆盖真 key）
            if key and "****" not in key:
                updates["LLM_API_KEY"] = key
        if "base_url" in data and data["base_url"] is not None:
            updates["BASE_URL"] = str(data["base_url"]).strip().rstrip("/")
        if "model_name" in data and data["model_name"] is not None:
            updates["MODEL_NAME"] = str(data["model_name"]).strip()

    if updates:
        try:
            _write_tina_env(updates)
        except OSError as e:
            raise AppError(f"写入 tina.env 失败: {e}") from e

    if "ocr_via_gateway" in data and data["ocr_via_gateway"] is not None:
        try:
            config.update_values({"ocr_via_gateway": bool(data["ocr_via_gateway"])})
        except OSError as e:
            raise AppError(f"写入配置文件失败: {e}") from e

    return _llm_out(db)


@router.get("/ocr")
def get_ocr_status(db: Session = Depends(get_db)):
    """扫描件解析现在走哪条路：gateway（zhixu 云端 OCR）/ mineru（本地或 mineru.net）。"""
    from ..services import gateway

    return gateway.ocr_source(db)


@router.put("/mineru", response_model=MineruSettingsOut)
def put_mineru_settings(body: MineruSettingsUpdate) -> MineruSettingsOut:
    updates: dict = {}
    data = (
        # pydantic v1/v2 兼容：v2 是 model_dump，v1 是 dict（语义相同）
        body.model_dump(exclude_unset=True)
        if hasattr(body, "model_dump")
        else body.dict(exclude_unset=True)
    )
    if "mode" in data and data["mode"] is not None:
        updates["mineru_mode"] = data["mode"]
    if "api_token" in data:
        updates["mineru_api_token"] = (data["api_token"] or "").strip()
    if "api_base" in data and data["api_base"] is not None:
        base = str(data["api_base"]).strip().rstrip("/")
        updates["mineru_api_base"] = base or "https://mineru.net"
    if "model_version" in data and data["model_version"] is not None:
        updates["mineru_model_version"] = data["model_version"]
    if "pdf_parse_policy" in data and data["pdf_parse_policy"] is not None:
        updates["pdf_parse_policy"] = data["pdf_parse_policy"]
    if "ocr_via_gateway" in data and data["ocr_via_gateway"] is not None:
        updates["ocr_via_gateway"] = bool(data["ocr_via_gateway"])

    if not updates:
        return _mineru_out()

    mode = updates.get("mineru_mode", config.mineru_mode)
    token = updates.get("mineru_api_token", config.mineru_api_token)
    # 只在这个请求真的动了「模式 / token」时才校验，免得单独改开关被无关报错挡住
    if ("mineru_mode" in updates or "mineru_api_token" in updates) and mode == "cloud" and not token:
        raise AppError("云端模式需要填写 MinerU API Token（在 mineru.net 管理页创建）")

    try:
        config.update_values(updates)
    except OSError as e:
        raise AppError(f"写入配置文件失败: {e}") from e

    return _mineru_out()


# ---- 插件（外部插件 + 内置插件 + MCP）----


class PluginToggle(BaseModel):
    enabled: bool


def _plugin_source(plugin_id: str) -> str:
    """判定插件来源：``builtin`` / ``external``；都没有就 404。"""
    from ..plugins import external
    from ..plugins.builtin import BUILTIN_PLUGINS

    if plugin_id in BUILTIN_PLUGINS:
        return "builtin"
    manifest, _err = external.read_manifest(external.plugin_dir(plugin_id))
    if manifest is not None:
        return "external"
    raise AppError(f"没有这个插件：{plugin_id}", status_code=404)


def _write_plugin_toggle(plugin_id: str, enabled: bool) -> str:
    """把开关写回 config.yml（内置走 ``plugins.builtin``，外部走 ``plugins.external``）。"""
    source = _plugin_source(plugin_id)
    plugins = dict(config.plugins)
    raw = plugins.get(source)
    bucket = dict(raw) if isinstance(raw, dict) else {}
    bucket[plugin_id] = bool(enabled)
    plugins[source] = bucket
    try:
        config.update_values({"plugins": plugins})
    except OSError as e:
        raise AppError(f"写入配置文件失败: {e}") from e
    return source


# ---- 安装收尾 / 卸载清理 helper（F10-1 / F10-2 / F10-4）----


def _clear_plugin_purge_markers(plugin_id: str) -> None:
    """重装 = 撤销「待删云端数据」标记，否则下次登录会把新装数据再删一遍。"""
    try:
        from ..core.database import SessionLocal
        from ..plugins import data_store

        session = SessionLocal()
        try:
            data_store.clear_plugin_purge(session, plugin_id)
            data_store.clear_device_plugin_uninstalled(plugin_id)
        finally:
            session.close()
    except Exception:  # noqa: BLE001 - 清理标记失败不影响安装
        pass


def _lifecycle_message(lifecycle: dict, action: str) -> str:
    """把生命周期报告翻译成回执里的一句话（跳过/失败都要说出来，不谎报）。"""
    if not isinstance(lifecycle, dict):
        return ""
    if lifecycle.get("skipped"):
        reason = lifecycle.get("error") or "插件未加载"
        return f"；{action}钩子未执行（{reason}）"
    if (
        lifecycle.get("failed")
        or lifecycle.get("timed_out")
        or lifecycle.get("budget_exhausted")
    ):
        return f"；{action}钩子执行失败（详见插件日志与 lifecycle.errors）"
    return ""


def _finish_plugin_install(result: dict, *, source: str) -> tuple[dict, dict, dict | None]:
    """两条安装入口共用的收尾：清卸载标记 → reload → install 生命周期钩子。

    **同步函数**：调用方负责放到线程池执行（``install_plugin`` 是 async 端点，
    install 钩子每个 ≤5s，不能阻塞 FastAPI 事件循环，见 F10-12）。

    返回 ``(status, lifecycle, installed)``；``status`` 已包含钩子执行后追加的
    errors（F10-15：errors 不能是钩子执行前的快照）。
    """
    from ..plugins.registry import plugin_registry

    plugin_id = str(result.get("plugin_id") or "")
    _clear_plugin_purge_markers(plugin_id)
    plugin_registry.reload()
    status = plugin_registry.status()
    installed = next(
        (p for p in status["external"] if p["plugin_id"] == plugin_id), None
    )
    if installed is not None and not installed["enabled"]:
        # 装好了但没跑起来：把原因直接回给设置页，别让用户自己去翻 errors
        reason = next(
            (
                e["error"]
                for e in status["errors"]
                if e.get("plugin_id") == plugin_id
            ),
            "插件已安装但未启用",
        )
        result["message"] = f"{result.get('message') or '插件已安装'}，但加载失败：{reason}"
    lifecycle = plugin_registry.run_lifecycle(
        plugin_id,
        "install",
        {
            "first_install": not bool(result.get("upgraded")),
            "upgraded": bool(result.get("upgraded")),
            "source": source or result.get("source") or "",
        },
    )
    result["message"] = (result.get("message") or "") + _lifecycle_message(lifecycle, "安装")
    # 钩子执行可能往 registry errors 里追加，回执要用最新快照
    status = plugin_registry.status()
    installed = next(
        (p for p in status["external"] if p["plugin_id"] == plugin_id), None
    )
    return status, lifecycle, installed


def _sweep_plugin_leftovers(plugin_id: str) -> list[str]:
    plugin_id = _safe_plugin_id(plugin_id)
    """清理期间若有残留线程重建了 ``plugins/<id>``，最后再扫掉（F10-1）。

    正常路径下 ``api.close()`` 已让 ``api.data_dir`` 拒绝写入；这里兜的是插件
    绕过 api 直接按路径写盘、或清理前已在途的 hook 线程。
    """
    import shutil
    from pathlib import Path

    from ..core.config import config

    roots: list[Path] = [Path(config.device_storage_dir)]
    try:
        for user_dir in Path(config.users_root).iterdir():
            if user_dir.is_dir():
                roots.append(user_dir / "storage")
    except OSError:
        pass
    removed: list[str] = []
    for root in roots:
        plugins_root = (root / "plugins").resolve()
        target = (plugins_root / plugin_id).resolve()
        if target.parent != plugins_root or not target.is_dir():
            continue
        try:
            shutil.rmtree(target)
            removed.append(str(target))
        except OSError:
            continue
    return removed


@router.post("/plugins/data/sync")
def sync_plugin_data() -> dict:
    """手动触发插件数据同步（push + pull）。"""
    from ..plugins import data_sync

    return data_sync.sync_now()


@router.get("/plugins/market")
def list_market_plugins(q: str | None = None) -> dict:
    """插件市场目录（代理到独立市场服务器）。

    市场不可达时返回 ``configured=false`` + 原因，不抛 500：
    设置页要能显示"市场没配置/连不上"，而不是整页报错。
    """
    from ..plugins import market_client

    try:
        result = market_client.list_plugins(q)
    except market_client.MarketError as exc:
        return {"configured": False, "market_url": market_client.market_url(), "plugins": [], "error": str(exc)}
    plugins = result.get("plugins") if isinstance(result, dict) else None
    if isinstance(plugins, list):
        def _hidden(item: dict) -> bool:
            pid = str(item.get("plugin_id") or item.get("id") or "").strip()
            tier = str(item.get("tier") or "").strip().lower()
            return pid == "tcn" or bool(item.get("hide_from_market")) or tier == "core"
        result = {**result, "plugins": [item for item in plugins if not (isinstance(item, dict) and _hidden(item))]}
    return result


@router.post("/plugins/market/install")
def install_from_market(body: dict) -> dict:
    """从市场下载并安装插件（下载后校验 sha256 + official 签名，再走本地安装流程）。

    F10：与 ``POST /plugins/install`` 共用 ``_finish_plugin_install``——清卸载标记 →
    reload → 跑 ``install`` 生命周期钩子 → 回执带 ``lifecycle``。市场是主安装路径，
    不能只在本地 zip 入口接钩子（F10-2）。

    安全（P1-1/P1-2）：

    - **包内 manifest.id 必须等于请求的 plugin_id**：下载后先只读解析，不一致直接
      400，绝不落到 ``storage/plugins/``（否则「装 demo」可替换预装官方插件）；
    - official 只在「市场声明 + https/loopback + sha256 一致 + Ed25519 验签通过」
      四条全过时才为 True（由 ``market_client.download_package`` 判定），否则降级
      verified + warning，普通安装不受阻断；
    - ``expected_plugin_id`` 再传给 ``install_package`` 兜一层（防 peek 与安装之间
      包被换）。
    """
    import tempfile
    from pathlib import Path

    from ..plugins import external, market_client

    plugin_id = str(body.get("plugin_id") or "").strip()
    if not plugin_id:
        raise AppError("需要 plugin_id")
    version = str(body.get("version") or "").strip() or None

    package = market_client.download_package(plugin_id, version)
    tmp_dir = Path(tempfile.mkdtemp(prefix="zhishi-market-"))
    try:
        zip_path = tmp_dir / "package.zip"
        zip_path.write_bytes(package["content"])
        # P1-2：先确认包内 id 与请求一致（install_package 里还会再校验一次）
        manifest, manifest_err = external.peek_package_manifest(zip_path)
        if manifest_err or manifest is None:
            raise AppError(f"插件包清单不合法：{manifest_err or '无法读取 plugin.json'}")
        if str(manifest.get("id")) != plugin_id:
            raise AppError(
                f"市场返回的插件包 id 是「{manifest.get('id')}」，与请求的「{plugin_id}」"
                "不一致，已拒绝安装（包可能被替换或市场返回错误）",
                status_code=400,
                code="PLUGIN_ID_MISMATCH",
            )
        official = bool(package.get("official"))
        result = external.install_from_zip(
            zip_path,
            source="market",
            expected_sha256=package["sha256"],
            official=official,
            expected_plugin_id=plugin_id,
        )
    finally:
        import shutil

        shutil.rmtree(tmp_dir, ignore_errors=True)

    status, lifecycle, installed = _finish_plugin_install(result, source="market")
    return {
        "ok": True,
        "install": result,
        "version": package["version"],
        "official": bool(result.get("official")),
        "official_declared": bool(package.get("official_declared")),
        "official_reason": package.get("official_reason"),
        "trust": result.get("trust"),
        "state": (installed or {}).get("state"),
        "state_reason": (installed or {}).get("state_reason"),
        "plugin": installed,
        "lifecycle": lifecycle,
        "errors": status["errors"],
        "plugins_dir": status["plugins_dir"],
    }


@router.get("/plugins")
def get_plugins() -> dict:
    """插件状态：外部插件 / 内置插件的接口、工具、开关，MCP server 的连接情况。"""
    from ..plugins.registry import plugin_registry

    return plugin_registry.status()


@router.get("/plugins/{plugin_id}/logs")
def get_plugin_logs(plugin_id: str, limit: int = 200, since: int | None = None) -> dict:
    """插件运行日志（环形缓冲，最近 500 行）。

    用户排查「插件没反应」时先看这里：加载失败、钩子异常都会记一条。
    """
    from ..plugins import log_buffer

    return {"plugin_id": plugin_id, "lines": log_buffer.get(plugin_id, limit=limit, since=since)}


@router.delete("/plugins/{plugin_id}/logs")
def clear_plugin_logs(plugin_id: str) -> dict:
    """清空某插件的日志（插件页「清空」按钮）。"""
    from ..plugins import log_buffer

    log_buffer.clear(plugin_id)
    return {"ok": True}


@router.put("/plugins/{plugin_id}")
def set_plugin_enabled(plugin_id: str, body: PluginToggle) -> dict:
    """启用/停用一个插件（写回 config.yml 并重载，不用重启后端）。

    兼容旧前端：新代码用 ``PATCH``，语义完全一样（内置/外部都能开停，且都会触发
    F10 的 ``enable`` / ``disable`` 生命周期钩子）。
    """
    return patch_plugin_enabled(plugin_id, body)


_SECRET_PLACEHOLDER = "••••••"


def _mask_plugin_values(manifest: dict, values: dict) -> dict:
    masked: dict = {}
    for item in manifest.get("settings") or []:
        key = str(item.get("key") or "")
        value = values.get(key)
        if item.get("secret") and value:
            masked[key] = _SECRET_PLACEHOLDER
        else:
            masked[key] = value
    return masked


@router.get("/plugins/{plugin_id}/config")
def get_plugin_config(plugin_id: str) -> dict:
    """读一个外部插件的设置：返回声明（settings）+ 当前值（secret 打码）。

    内置插件没有 ``plugin.json``，返回空声明 —— 前端据此不显示设置区。
    """
    from ..plugins import external

    pkg = external.plugin_dir(plugin_id)
    manifest, err = external.read_manifest(pkg)
    if manifest is None:
        return {"plugin_id": plugin_id, "settings": [], "values": {}, "error": err}

    values = external.resolved_config(manifest, external.read_config(plugin_id))
    declared = {str(item.get("key")) for item in manifest.get("settings") or []}
    return {
        "plugin_id": plugin_id,
        "settings": manifest.get("settings") or [],
        "values": _mask_plugin_values(manifest, values),
        "declared_keys": sorted(declared),
    }


@router.put("/plugins/{plugin_id}/config")
def put_plugin_config(plugin_id: str, body: dict) -> dict:
    """保存插件设置（写 ``storage/plugins/<id>/config.json`` + reload 让它生效）。

    只接受清单里声明过的 key，并按声明的 type 做一次转换 ——
    避免前端传字符串把 number 写成 "3"，插件读出来类型不对。
    """
    from ..plugins import external
    from ..plugins.registry import plugin_registry

    pkg = external.plugin_dir(plugin_id)
    manifest, err = external.read_manifest(pkg)
    if manifest is None:
        raise AppError(f"插件不可用：{err}")

    raw = body.get("values") if isinstance(body, dict) else None
    if not isinstance(raw, dict):
        raise AppError("请求体需要 {\"values\": {...}}")

    declared = {
        str(item.get("key") or ""): item for item in manifest.get("settings") or []
    }
    existing = external.read_config(plugin_id)
    clean: dict = {}
    for key, value in raw.items():
        item = declared.get(str(key))
        if item is None:
            continue  # 没声明过的键直接忽略（别让前端塞垃圾进来）
        if item.get("secret") and str(value or "").strip() == _SECRET_PLACEHOLDER:
            if key in existing:
                clean[key] = existing[key]
            continue
        kind = str(item.get("type") or "string")
        try:
            if kind == "number":
                clean[key] = float(value) if value not in (None, "") else None
            elif kind == "boolean":
                clean[key] = (
                    value
                    if isinstance(value, bool)
                    else str(value).strip().lower() in {"1", "true", "yes", "on"}
                )
            elif kind == "select":
                allowed = [str(o) for o in item.get("options") or []]
                text = str(value or "")
                clean[key] = text if text in allowed else item.get("default")
            else:
                clean[key] = "" if value is None else str(value)
        except (TypeError, ValueError):
            raise AppError(f"设置项 {key} 的值不合法：{value!r}") from None

    external.write_config(plugin_id, clean)
    plugin_registry.reload()
    resolved = external.resolved_config(manifest, clean)
    return {
        "ok": True,
        "plugin_id": plugin_id,
        "values": _mask_plugin_values(manifest, resolved),
    }


# ---- skill 浏览 ----
#
# skill 是自然语言，模型会照着做，写歪了**不会报错**，只会让 Tina 变得很怪。
# 所以必须有一个「我现在生效的 skill 到底写了什么」的只读入口（复用 /prompts 的思路）。


@router.get("/skills")
def list_skills() -> dict:
    """当前生效的 skill 列表（只有摘要，正文用下面的接口看）。"""
    from ..plugins import skills as skills_mod
    from ..plugins.registry import plugin_registry

    plugin_registry.ensure_skills_loaded()
    return {
        "skills": skills_mod.skill_registry.status(),
        "errors": skills_mod.skill_registry.errors(),
        "user_dir": str(skills_mod.user_skills_root()),
        "bundled_dir": str(skills_mod.bundled_skills_root()),
    }


@router.get("/skills/{skill_id}")
def get_skill(skill_id: str) -> dict:
    """读一个 skill 的 ``SKILL.md`` 原文（原样返回，不渲染、不裁）。"""
    from ..plugins import skills as skills_mod
    from ..plugins.registry import plugin_registry

    plugin_registry.ensure_skills_loaded()
    skill = skills_mod.skill_registry.get((skill_id or "").strip())
    if skill is None:
        available = "、".join(s.skill_id for s in skills_mod.skill_registry.skills())
        raise AppError(f"没有这个技能：{skill_id}。当前可用：{available or '（没有）'}")
    content = ""
    if skill.path is not None:
        try:
            content = skill.path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:  # pragma: no cover - 文件刚被删
            raise AppError(f"读取 skill 失败：{exc}") from None
    return {"skill": skill.summary(), "content": content}


@router.get("/prompts")
def list_prompts() -> dict:
    """列出所有提示词模板（分类 + 文件名 + 大小）。

    提示词是产品的一部分：用户能看到 Tina 到底被怎么交代的，比黑箱可信。
    只读 ``backend/prompts/`` 下的 ``*.md.j2`` / ``*.md``。
    """
    root = _prompts_root()
    items: list[dict] = []
    if root.is_dir():
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            name = path.name
            if not (name.endswith(".md.j2") or name.endswith(".md")):
                continue
            rel = path.relative_to(root)
            parts = rel.parts
            category = parts[0] if len(parts) > 1 else "通用"
            stem = name[: -len(".md.j2")] if name.endswith(".md.j2") else name[: -len(".md")]
            items.append(
                {
                    "category": category,
                    "name": stem,
                    "file": name,
                    "title": _PROMPT_TITLES.get(f"{category}/{stem}", stem),
                    "description": _PROMPT_DESCRIPTIONS.get(f"{category}/{stem}", ""),
                    "size": path.stat().st_size,
                }
            )
    return {"prompts": items, "count": len(items)}


@router.get("/prompts/{category}/{name}")
def get_prompt(category: str, name: str) -> dict:
    """读一个提示词模板的**原文**（原样返回，不做 Jinja 渲染）。

    不做渲染是故意的：``{{ tier }}`` 这些变量要让用户看见——
    渲染后的成品反而看不出「哪里是模型要自己填的」。
    """
    root = _prompts_root()
    safe_cat = category.strip().strip("/\\")
    safe_name = name.strip().strip("/\\")
    if not safe_cat or not safe_name or ".." in safe_cat or ".." in safe_name:
        raise AppError("提示词路径不合法")
    target = (root / safe_cat / safe_name)
    found: Path | None = None
    for cand in (target, target.with_name(safe_name + ".md.j2"), target.with_name(safe_name + ".md")):
        if cand.is_file() and root in cand.resolve().parents:
            found = cand
            break
    if found is None:
        raise AppError(f"没有这个提示词：{safe_cat}/{safe_name}")
    content = found.read_text(encoding="utf-8", errors="replace")
    key = f"{safe_cat}/{safe_name}"
    return {
        "category": safe_cat,
        "name": safe_name,
        "file": found.name,
        "title": _PROMPT_TITLES.get(key, safe_name),
        "description": _PROMPT_DESCRIPTIONS.get(key, ""),
        "content": content,
        "size": len(content),
    }


@router.patch("/plugins/{plugin_id}")
def patch_plugin_enabled(plugin_id: str, body: PluginToggle) -> dict:
    """启用/停用一个插件（内置或外部）。写回 config.yml 并 reload。

    停用外部插件会把它从内存里摘掉（钩子清掉、模块卸载、路由摘掉），
    **但不动它的目录和 data/**；启用再 reload 一次就回来。

    F10 生命周期钩子（顺序是硬要求）：

    - 停用：先跑 ``disable`` 钩子（此时插件代码还在），再 reload；
    - 启用：先 reload 加载成功，再跑 ``enable`` 钩子（钩子这时才注册得上）。

    钩子失败不影响启停本身，回执里的 ``lifecycle`` 如实给出执行结果。
    """
    from ..plugins.registry import plugin_registry

    lifecycle = None
    if not body.enabled:
        # reload 之前：插件代码/模块还在，disable 钩子才有意义
        lifecycle = plugin_registry.run_lifecycle(
            plugin_id, "disable", {"enabled": False}
        )
    _write_plugin_toggle(plugin_id, body.enabled)
    plugin_registry.reload()
    if body.enabled:
        # reload 之后：插件已加载，register() 里注册的 enable 钩子才在表里
        lifecycle = plugin_registry.run_lifecycle(
            plugin_id, "enable", {"enabled": True}
        )
    status = plugin_registry.status()
    if lifecycle is not None:
        status["lifecycle"] = lifecycle
    return status


@router.post("/plugins/install")
async def install_plugin(request: Request) -> dict:
    """安装/升级一个外部插件。

    两种 body（按 Content-Type 区分）：

    - ``multipart/form-data``：``file`` 是插件 zip 包；可选表单字段 ``sha256`` 做校验
    - ``application/json``：``{"path": "<本机插件目录>", "sha256": "..."}``

    流程：解压到临时目录 → 校验 plugin.json + api_version → 原子替换
    ``storage/plugins/<id>/``（旧版本备份成 ``<id>.bak``，``data/`` 保留）→ reload。
    任何一步失败都回滚，不会把已装好的版本搞坏。
    """
    import asyncio
    import shutil
    import tempfile
    from pathlib import Path

    from ..core.paths import backend_dir
    from ..plugins import external

    ctype = (request.headers.get("content-type") or "").lower()
    expected: Optional[str] = None
    tmp_dir: Optional[Path] = None
    try:
        if "application/json" in ctype:
            client_host = request.client.host if request.client else ""
            allow_local_path = (
                client_host in ("127.0.0.1", "::1", "testclient")
                or os.environ.get("ZHISHI_ALLOW_LOCAL_PLUGIN_PATH") == "1"
            )
            if not allow_local_path:
                raise AppError("仅允许本机通过目录路径安装插件，远程请上传 .zip 插件包", status_code=403)
            try:
                body = await request.json()
            except Exception as e:  # noqa: BLE001 - 前端传错 body 要给中文提示
                raise AppError(f"请求体不是合法 JSON：{e}") from e
            if not isinstance(body, dict):
                raise AppError("请求体必须是 JSON 对象")
            raw_path = str(body.get("path") or "").strip()
            if not raw_path:
                raise AppError("JSON 安装需要 path 字段（本机插件目录的路径）")
            expected = str(body.get("sha256") or "").strip() or None
            target = Path(raw_path).expanduser()
            if not target.is_absolute():
                # 相对路径以 backend/ 为基准，和 storage_dir 的解析规则一致
                target = (backend_dir() / target).resolve()
            if not target.exists() or not target.is_dir():
                raise AppError(f"目录不存在：{target}")
            # 文件 IO / 原子替换放线程池：async 端点里同步做会阻塞事件循环
            result = await asyncio.to_thread(
                external.install_from_directory,
                target,
                source="local",
                expected_sha256=expected,
            )
        elif "multipart/form-data" in ctype:
            form = await request.form()
            upload = form.get("file")
            if upload is None or not hasattr(upload, "read"):
                raise AppError("multipart 安装需要 file 字段（插件 zip 包）")
            filename = str(getattr(upload, "filename", "") or "")
            if not filename.lower().endswith(".zip"):
                raise AppError("只接受 .zip 插件包")
            expected = str(form.get("sha256") or "").strip() or None
            tmp_dir = Path(tempfile.mkdtemp(prefix="zhishi-plugin-"))
            zip_path = tmp_dir / "package.zip"
            with open(zip_path, "wb") as f:
                shutil.copyfileobj(upload.file, f)
            result = await asyncio.to_thread(
                external.install_from_zip,
                zip_path,
                source="local",
                expected_sha256=expected,
            )
        else:
            raise AppError(
                "安装需要 multipart/form-data（上传 zip 包）或 application/json（指定本机目录路径）"
            )
    finally:
        if tmp_dir is not None:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    # F10：清卸载标记 → reload → install 生命周期钩子。二者都在线程池里做：
    # reload 与每个 ≤5s 的 install 钩子不能阻塞 FastAPI 事件循环（F10-12）。
    status, lifecycle, installed = await asyncio.to_thread(
        _finish_plugin_install, result, source="local"
    )
    return {
        "ok": True,
        "install": result,
        "plugin": installed,
        "lifecycle": lifecycle,
        "errors": status["errors"],
        "plugins_dir": status["plugins_dir"],
    }


def _local_plugin_db_paths() -> list[tuple[str, "Path"]]:
    """枚举本机所有「有插件数据可能」的本地库：账号库 + 匿名库。

    卸载是设备级操作，账号库里的 plugin_data/outbox 也必须清（P1-3：
    之前未登录卸载只清匿名库，重新登录数据又回来了）。
    """
    from pathlib import Path

    from ..core.config import config

    out: list[tuple[str, Path]] = []
    try:
        for user_dir in sorted(Path(config.users_root).iterdir(), key=lambda p: p.name):
            if not user_dir.is_dir():
                continue
            db_path = user_dir / "zhishi.db"
            if db_path.is_file():
                out.append((user_dir.name, db_path))
    except OSError:
        pass
    if not config.remote_only:
        anon = config.database_path
        if anon is not None and Path(anon).is_file():
            out.append(("__anonymous__", Path(anon)))
    return out


def _purge_account_dbs(plugin_id: str, *, skip_path: str | None) -> dict:
    """清理除当前库外所有账号库里的插件数据，并登记云删除待办（P1-3）。

    直接给每个账号库单独建 engine/ Session，不切换进程级 current_user，
    避免影响并发的后台同步线程。
    """
    import logging

    from sqlalchemy.exc import OperationalError
    from sqlalchemy.orm import Session as OrmSession

    from ..core.database import _create_engine
    from ..plugins import data_store

    log = logging.getLogger(__name__)
    stats = {"records_purged": 0, "account_dbs": 0, "pending_queued": 0, "errors": []}
    for label, db_path in _local_plugin_db_paths():
        if skip_path is not None and str(db_path) == skip_path:
            continue
        engine = None
        try:
            engine = _create_engine(f"sqlite:///{db_path.as_posix()}")
            with OrmSession(engine) as session:
                purged = data_store.purge_plugin(session, plugin_id)
                stats["records_purged"] += int(purged.get("records") or 0)
                stats["account_dbs"] += 1
                if label != "__anonymous__":
                    # 该账号下次登录时补删云端数据（云端必须按账号 token 删）
                    data_store.enqueue_plugin_purge(session, plugin_id)
                    stats["pending_queued"] += 1
        except OperationalError as exc:
            if "no such table" not in str(exc).lower():
                stats["errors"].append(f"{label} 清理失败：{exc}")
        except Exception as exc:  # noqa: BLE001 - 单个账号库失败不影响其它账号
            log.warning("卸载 %s：清理账号库 %s 失败：%s", plugin_id, label, exc, exc_info=True)
            stats["errors"].append(f"{label} 清理失败：{exc}")
        finally:
            if engine is not None:
                engine.dispose()
    return stats


def _purge_plugin_local_data(plugin_id: str) -> dict:
    plugin_id = _safe_plugin_id(plugin_id)
    """卸载插件时连带删除数据（设计 §12.6 / P0-1 / P1-3）。

    语义（按优先级）：
    1. **云端**：已登录时调用 A1 契约 §3.3 的 ``DELETE /me/plugins/{id}/data``，
       服务端按 user+plugin 删**全部**行（包括本机从没拉过的），返回 ``cloud="deleted"``；
       失败/未登录 → ``cloud="pending"``，设备级标记 + 账号库队列会在下次登录后重试，
       **绝不谎报「数据均已删除」**。
    2. **本地**：清空**所有**本机账号库 + 匿名库的 plugin_data/outbox，删所有用户
       storage 的 ``plugins/<id>/``（含 data_dir 与 api.state 的 state.json），
       以及设备级遗留目录；单个账号/文件失败只记 errors，不中断其它清理。
    3. **回执**：``stats["message"]`` 按真实 cloud 状态和 errors 生成；有失败时不写
       「均已删除」。
    """
    import logging
    import shutil
    from pathlib import Path

    from ..core.database import SessionLocal, _engine_db_path, current_user_key
    from ..models.plugin import PluginDataOutbox
    from ..plugins import data_store, data_sync

    log = logging.getLogger(__name__)
    plugin_id = str(plugin_id or "").strip()
    stats: dict = {
        "cloud": "pending",
        "cloud_reason": None,
        "cloud_deleted": 0,
        "records_purged": 0,
        "records_tombstoned": 0,
        "account_dbs": 0,
        "pending_queued": 0,
        "outbox_kept": 0,
        "dirs_removed": [],
        "errors": [],
        "message": "",
    }
    current_key = current_user_key()

    # 1) 当前账号：先调云端 delete-all（P0-1）
    db = SessionLocal()
    current_path = _engine_db_path(db.get_bind())
    try:
        token = None
        try:
            token = data_sync._access_token(db)
        except Exception:  # noqa: BLE001 - 取 token 失败按未登录处理
            token = None
        logged_in = bool(token)
        remote = (
            data_sync.delete_plugin_data_remote(db, plugin_id)
            if logged_in
            else {"ok": False, "reason": "not_logged_in"}
        )
        cloud_ok = bool(remote.get("ok"))
        stats["cloud_deleted"] = int(remote.get("deleted") or 0)
        stats["cloud_reason"] = remote.get("reason")
        if cloud_ok and current_key:
            data_store.mark_device_purge_done(plugin_id, current_key)
        if logged_in and not cloud_ok:
            # 保留 outbox 的 delete 事件（lead 要求）：push 成功后也能删云端；
            # 同时登记账号级待重试，登录后 sync_now 会再用 DELETE 删一次（含
            # 本机没拉过的记录，outbox 覆盖不到）。
            try:
                stats["records_tombstoned"] = int(
                    data_store.clear_plugin(db, plugin_id) or 0
                )
                outbox_kept = int(
                    db.query(PluginDataOutbox)
                    .filter_by(plugin_id=plugin_id)
                    .count()
                    or 0
                )
                purged = data_store.purge_plugin(db, plugin_id, keep_outbox=True)
                stats["records_purged"] += int(purged.get("records") or 0)
                stats["outbox_kept"] = outbox_kept
            except Exception as exc:  # noqa: BLE001
                log.warning("卸载 %s：当前库清理失败：%s", plugin_id, exc, exc_info=True)
                stats["errors"].append(f"当前账号本地数据清理失败：{exc}")
            else:
                data_store.enqueue_plugin_purge(db, plugin_id)
                stats["pending_queued"] += 1
        else:
            try:
                purged = data_store.purge_plugin(db, plugin_id)
                stats["records_purged"] += int(purged.get("records") or 0)
            except Exception as exc:  # noqa: BLE001
                log.warning("卸载 %s：当前库清理失败：%s", plugin_id, exc, exc_info=True)
                stats["errors"].append(f"当前账号本地数据清理失败：{exc}")
        stats["account_dbs"] += 1
    finally:
        db.close()

    # 未登录/云端失败：登记设备级标记，任何账号下次登录都会补删云端
    try:
        data_store.mark_device_plugin_uninstalled(plugin_id)
    except Exception:  # noqa: BLE001 - 标记失败不影响本地清理
        log.warning("卸载 %s：写设备级待删标记失败", plugin_id, exc_info=True)

    # 2) 其它本机账号库 + 匿名库
    other = _purge_account_dbs(
        plugin_id, skip_path=str(current_path) if current_path else None
    )
    stats["records_purged"] += other["records_purged"]
    stats["account_dbs"] += other["account_dbs"]
    stats["pending_queued"] += other["pending_queued"]
    stats["errors"].extend(other["errors"])

    # 3) 目录：所有用户 storage 的 plugins/<id>（data_dir + state.json）+ 设备级遗留
    roots: list[Path] = []
    try:
        for user_dir in Path(config.users_root).iterdir():
            if user_dir.is_dir():
                roots.append(user_dir / "storage")
    except OSError:
        pass
    roots.append(Path(config.device_storage_dir))
    for root in roots:
        plugins_root = (root / "plugins").resolve()
        target = (plugins_root / plugin_id).resolve()
        if target.parent != plugins_root:
            continue
        if not target.is_dir():
            continue
        try:
            shutil.rmtree(target)
            stats["dirs_removed"].append(str(target))
        except OSError as exc:
            log.warning("卸载 %s：删除目录 %s 失败：%s", plugin_id, target, exc)
            stats["errors"].append(f"删除目录失败：{target}")

    # 4) 状态 + 回执（cloud 只有在「当前账号云端删除成功且没有其它待删/错误」时 deleted）
    pending_left = stats["pending_queued"] > 0 or stats["outbox_kept"] > 0
    if stats["errors"]:
        stats["cloud"] = "pending"
    elif stats["cloud_reason"] is None and not pending_left:
        stats["cloud"] = "deleted"
    else:
        stats["cloud"] = "pending"
    if stats["cloud"] == "deleted":
        stats["message"] = f"已卸载 {plugin_id}，本地与云端数据均已删除"
    elif stats["cloud_reason"] == "not_logged_in":
        stats["message"] = (
            f"已卸载 {plugin_id}；本地数据已清理，云端数据将在登录后重试删除"
        )
    elif stats["cloud_reason"] == "unsupported":
        stats["message"] = (
            f"已卸载 {plugin_id}；本地数据已清理，服务端不支持云端删除（数据待服务端升级后重试）"
        )
    else:
        stats["message"] = (
            f"已卸载 {plugin_id}；本地数据已清理，云端删除待重试"
            f"（{stats['cloud_reason'] or '网络不可用'}）"
        )
    if stats["errors"]:
        stats["message"] += f"；部分清理失败：{stats['errors'][0]}"
    return stats


@router.delete("/plugins/{plugin_id}")
def delete_plugin(plugin_id: str) -> dict:
    """卸载一个外部插件：删代码**并连带删除本地/云端数据**（设计 §12.6）。

    - F10 卸载钩子在**删除代码/数据之前**执行（此时 data_dir / state 还在），
      钩子失败也继续清理，回执 ``lifecycle`` / ``message`` 如实说明失败/跳过；
    - 钩子跑完**立即 detach**（``api.close()`` + 摘监听 + 从 registry 摘除）：
      teardown 窗口内事件不再派发、在途 handler 不能再通过 ``api.data_dir`` 把
      清掉的目录重建出来（F10-1）；清理后再兜底扫一遍残留目录；
    - 数据清理在删代码**之前**执行：插件目录已不存在（手工删过/安装残留）时
      也要把数据清掉，不能因为 uninstall 404 就跳过（P1-3）；
    - **安装台账必清**：即使目录已不存在（uninstall 404），也 ``forget_install``，
      否则手工丢回同名目录会被旧台账判成 verified 加载（F10-4）；
    - uninstall 404 视为「代码已不存在」，仍返回成功（幂等卸载）；
    - 回执 message 按真实 cloud 状态生成，云端没删掉时明确写「待重试」（P0-1）。
    """
    from ..plugins import external, hooks as hooks_module
    from ..plugins.builtin import BUILTIN_PLUGINS
    from ..plugins.registry import plugin_registry

    plugin_id = _safe_plugin_id(plugin_id)
    if plugin_id in BUILTIN_PLUGINS:
        raise AppError(f"{plugin_id} 是内置插件，不能卸载；要停用请用 PATCH /plugins/{plugin_id}")
    # 核心能力插件（官方预装 + manifest tier=core）只能暂停不能卸载
    if external.is_core_plugin(plugin_id):
        raise AppError(
            f"{plugin_id} 是核心能力插件，只能暂停不能卸载",
            status_code=400,
            code="OFFICIAL_PLUGIN_PREINSTALLED",
        )
    # 预装官方插件（backend/official_plugins → 首次启动预装）只能停用不能卸载：
    # 卸载会删代码 + 清本地/云端数据，而官方插件是随主程序发布的常驻能力。
    # 台账被删/损坏时仍按「包源里有这个官方包」保护（P3-6：不能让坏台账绕过卸载保护）。
    if external.is_preinstalled_official(plugin_id) or (
        external.is_official_package_id(plugin_id) and not external.install_record(plugin_id)
    ):
        raise AppError(
            f"{plugin_id} 是预装官方插件，只能停用不能卸载；"
            f"要停用请用 PATCH /api/v1/system/plugins/{plugin_id} 传 enabled=false",
            status_code=400,
            code="OFFICIAL_PLUGIN_PREINSTALLED",
        )

    # 1) 卸载钩子：删除代码/数据之前执行；report 里如实带 failed/timed_out
    lifecycle = plugin_registry.run_lifecycle(plugin_id, "uninstall")

    # 2) 立即 detach：事件派发门关闭、监听摘掉、api.close()（数据访问拒绝）。
    #    从这一步起插件在宿主眼里已经"不存在"，teardown 窗口不再可被利用。
    detached = plugin_registry.detach_plugin(plugin_id)
    # 已经投递的异步事件给 1s 收尾时间（超时钩子线程杀不掉，文档已写明）
    hooks_module.wait_pending(1.0)

    result: dict = {}
    data_cleanup: dict = {}
    swept: list[str] = []
    try:
        # 3) 清模块 + 数据（数据清理不依赖删代码成功）
        external.unload_plugin_modules(plugin_id)
        try:
            data_cleanup = _purge_plugin_local_data(plugin_id)
        except Exception as exc:  # noqa: BLE001 - 极端情况下也不让卸载整体 500
            data_cleanup = {
                "cloud": "pending",
                "errors": [str(exc)],
                "message": f"已卸载 {plugin_id}；数据清理异常，云端删除待重试（{exc}）",
            }
        try:
            result = external.uninstall(plugin_id)
        except AppError as exc:
            if getattr(exc, "status_code", None) == 404:
                # 代码目录已不存在：数据已经清过了，按幂等卸载返回成功
                result = {
                    "plugin_id": plugin_id,
                    "removed_code": False,
                    "data_kept": False,
                    "message": "插件代码目录已不存在（数据已清理）",
                }
            else:
                # 非 404：如实报告，但不留半卸载状态（finally 里仍会 reload + 清台账）
                result = {
                    "plugin_id": plugin_id,
                    "removed_code": False,
                    "data_kept": False,
                    "error": exc.message,
                    "message": f"删除插件代码失败：{exc.message}",
                }
        # 4) teardown 兜底：清理后在途线程/插件自写路径可能重建了 plugins/<id>
        hooks_module.wait_pending(0.5)
        swept = _sweep_plugin_leftovers(plugin_id)
    finally:
        # 台账必须清（F10-4）：即便 uninstall 404/异常，也不能让旧 verified 记录复活
        external.forget_install(plugin_id)
        plugins = dict(config.plugins)
        raw = plugins.get("external")
        if isinstance(raw, dict) and plugin_id in raw:
            bucket = dict(raw)
            bucket.pop(plugin_id, None)
            plugins["external"] = bucket
            try:
                config.update_values({"plugins": plugins})
            except OSError:
                # 配置没清掉不影响卸载结果，下次 reload 也只会看到一个不存在的开关
                pass
        plugin_registry.reload()

    if not isinstance(result, dict):
        result = {"plugin_id": plugin_id, "removed_code": False}
    result["data_kept"] = False
    result["message"] = data_cleanup.get("message") or f"已卸载 {plugin_id}"
    result["message"] += _lifecycle_message(lifecycle, "卸载")
    if swept:
        result["message"] += f"；已清理 teardown 期间残留目录 {len(swept)} 个"
    if result.get("error"):
        result["message"] += f"；{result['error']}"

    status = plugin_registry.status()
    return {
        "ok": True,
        "uninstall": result,
        "data_cleanup": data_cleanup,
        "lifecycle": lifecycle,
        "detached": detached,
        "swept": swept,
        "errors": status["errors"],
        "plugins_dir": status["plugins_dir"],
    }


@router.post("/plugins/reload")
def reload_plugins() -> dict:
    """重新读配置并重连（改完 config.yml 不用重启后端）。

    注意：会断开现有 MCP 会话；正在进行的对话不受影响（它们已经拿到工具表）。
    """
    from ..plugins.registry import plugin_registry

    plugin_registry.reload()
    return plugin_registry.status()


class MaterialReprocessRequest(BaseModel):
    """资料类型流水线：重新处理一份资料（安装插件后回填历史资料等）。"""

    document_id: str = Field(min_length=1, max_length=64)


@router.post("/plugins/material/reprocess")
def reprocess_material(body: MaterialReprocessRequest) -> dict:
    """把一份**已解析完成**的资料重新交给资料类型流水线处理。

    用途：

    - 先导入资料、后安装 material 插件 → 对历史资料逐篇调用本接口回填；
    - 分类/处理失败后手动重跑（自动重试最多 ``MAX_RETRY_ATTEMPTS`` 次，见文档）；
    - 插件升级了分类描述/handler 后重新处理。

    处理在后台 worker 里执行（不阻塞请求），返回 ``{document_id, queued, reason}``；
    文档不存在返回 404，正在处理/排队中返回 ``queued=false, reason=inflight``
    （幂等，不会重复跑）。
    """
    doc_id = str(body.document_id or "").strip()
    from ..core.database import SessionLocal
    from ..models import Document

    db = SessionLocal()
    try:
        exists = db.query(Document.id).filter(Document.id == doc_id).first() is not None
    finally:
        db.close()
    if not exists:
        raise AppError("资料不存在", status_code=404)
    from ..services import material_pipeline

    result = material_pipeline.reprocess(doc_id)
    return {**result, "status": material_pipeline.stats()}

