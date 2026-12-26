"""LLM 统一封装（tina 异步流式）。

所有需要 LLM 推理的场景都走这里的 apredict 流式接口：
- Agent 对话 / 伴学 / 辅导 / 报告 / 训练 / 学习路径
- AI 调用固定走云端网关，短效 Key 自动续期，不回退本地 tina.env 的凭据

约定：
- 默认使用流式接口 apredict()；旧网关排查时可显式开启非流式补取
- 后台任务同样托管流式（消费全部 chunk），不向前端转发
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
from pathlib import Path
from typing import AsyncGenerator, Optional

from tina.agent import Agent, MultimodalAgent, Tools
from tina.llm import BaseAPI, BaseMultimodalAPI, FilesAPI
from .errors import AppError

try:
    from tina import KeywordActions
except ImportError:  # pragma: no cover
    KeywordActions = None  # type: ignore

logger = logging.getLogger(__name__)

# 模型上下文窗口（token）。压缩触发按模型 API 返回的真实 prompt_tokens 算，
# 窗口大小按实际模型配 ZHISHI_MODEL_CONTEXT_TOKENS（默认 1M）。
MODEL_CONTEXT_TOKENS = max(
    8_000, int(os.environ.get("ZHISHI_MODEL_CONTEXT_TOKENS") or 1_000_000)
)

_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent


def _api_error_detail(exc: BaseException) -> str:
    """从 ``APIRequestFailed.error_details`` 里挖出服务端给的**人话**。

    两种形状都认：OpenAI 的 ``{"error": {"message": ...}}`` 和 FastAPI 的
    ``{"detail": ...}``。挖不出来返回空串（调用方走兜底）。
    """
    raw = getattr(exc, "error_details", "") or ""
    if not isinstance(raw, str) or not raw.strip():
        return ""
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return ""
    if not isinstance(data, dict):
        return ""
    err = data.get("error")
    if isinstance(err, dict):
        message = err.get("message")
        if isinstance(message, str) and message.strip():
            return message.strip()
    detail = data.get("detail")
    if isinstance(detail, str) and detail.strip():
        return detail.strip()
    return ""


def format_agent_error(exc: BaseException) -> str:
    """拼给用户看的错误。

    ``APIRequestFailed`` 的 ``str()`` 是「API request failed:request http://…
    status code 429. {"error":…}」这种**英文 + 原始 JSON + 带 URL** 的长串，
    直接怼到界面上（平板尤其难看）。这里优先取服务端给的 message（网关的
    「请求过于频繁（1 次/分钟），请 11 秒后重试」、上游的「积分不足」等），
    再退回 tina 的分类话术。

    非 HTTP 异常（``TimeoutError`` 等 ``str(e)`` 为空的）**必须带上类型名**，
    否则界面上只剩一对空括号。
    """
    detail = _api_error_detail(exc)
    try:
        from tina.core.error import classify_api_error

        info = classify_api_error(exc) or {}
    except Exception:  # noqa: BLE001 - 分类失败就用下面的兜底
        info = {}

    if detail:
        # 服务端自己写的话最具体，直接用（不再套一层「请求失败：」）
        return detail
    message = str(info.get("message") or "").strip()
    if info.get("kind") in {"balance", "auth", "rate_limit", "server"} and message:
        return message

    name = type(exc).__name__
    text = str(exc).strip()
    return f"{name}: {text}" if text else name


def _gateway_stream_guard_enabled() -> bool:
    """旧网关的流式兜底开关（默认关）。

    排查旧网关时可设置 ``ZHISHI_GATEWAY_STREAM_GUARD=1`` 或 config.yml 的
    ``gateway_stream_guard: true``。环境变量优先。
    """
    raw = os.environ.get("ZHISHI_GATEWAY_STREAM_GUARD")
    if raw is not None and str(raw).strip():
        return raw.strip().lower() in {"1", "true", "yes", "on"}
    try:
        from .config import config

        return config._data.get("gateway_stream_guard", False) is True
    except Exception:  # noqa: BLE001 - 无法确认配置时不补发请求
        return False


def _ensure_reasoning_field(messages) -> None:
    """给**带 tool_calls 的 assistant 消息**补一个 ``reasoning_content`` 空串。

    ## 为什么

    DeepSeek 的思考模式要求：带 tools 的多轮对话里，assistant 消息要回传
    ``reasoning_content``（缺失 → ``400 The `reasoning_content` in the
    thinking mode must be passed back to the API``，网关再译成 502）。

    tina 0.7.4 **本身是支持的**（``agent_runtime._reasoning_field``：一旦见过
    reasoning，后续每条 assistant 消息都带，缺失补空串）。但它只在「模型这一轮
    真的返回过 reasoning」时才进入回传模式；而经过网关后，某些路由下这一轮的
    reasoning 拿不到（网关按 model profile 决定要不要透传），于是那条 assistant
    消息**一个字段都没有**，下一轮就 400。

    实测（2026-12-04，平板 → 网关）：目录提取 Agent 连续 3 次触发里挂了 2 次，
    失败请求里的 assistant 消息就是「有 content + tool_calls、无 reasoning_content」。

    ## 做法

    只补**带 tool_calls 的 assistant 消息**，且只在字段真的不存在时补空串：
    - 空串是合法的（上游接受，tina 自己也这么补）
    - 纯文本 assistant 消息不动，保持非思考模型的 wire format 干净
    - 已有值的不覆盖（保住真正的推理内容）

    就地修改（调用方传进来的就是同一批 dict，补完后 tina 的上下文也一致）。
    """
    if not isinstance(messages, list):
        return
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        if msg.get("role") != "assistant" or not msg.get("tool_calls"):
            continue
        if msg.get("reasoning_content") is None:
            msg["reasoning_content"] = ""


class _GatewayStreamGuard:
    """兼容曾丢失流式 ``delta.tool_calls`` 的旧网关。

    显式开启后，带 tools 的流式请求在整轮既无正文也无工具调用时，会额外发起
    一次非流式请求，把返回内容还原为 Tina 的流式 chunk。当前网关已支持流式工具
    调用，且每次请求独立计费，因此默认关闭。
    """

    async def apredict_stream(self, **kwargs):
        inner = await super().apredict_stream(**kwargs)
        return self._zhishi_guard_stream(inner, kwargs)

    async def _zhishi_guard_stream(self, inner, kwargs):
        saw_content = False
        saw_tool = False
        saw_reasoning = False
        async for chunk in inner:
            if isinstance(chunk, dict):
                if chunk.get("content"):
                    saw_content = True
                if chunk.get("reasoning_content"):
                    saw_reasoning = True
                if (
                    chunk.get("tool_calls")
                    or chunk.get("tool_name")
                    or chunk.get("tool_arguments")
                ):
                    saw_tool = True
            yield chunk

        if saw_content or saw_tool or not kwargs.get("tools"):
            return
        for chunk in await self._zhishi_recover_via_nonstream(
            kwargs, stream_saw_reasoning=saw_reasoning
        ):
            yield chunk

    async def _zhishi_recover_via_nonstream(
        self, kwargs, *, stream_saw_reasoning: bool = False
    ) -> list[dict]:
        """非流式补取一轮，返回可交给 Agent 的 chunk 列表（失败返回空列表）。

        **必须把 ``reasoning_content`` 一起交回 Agent**：tina 的流式循环靠
        ``chunk["reasoning_content"]`` 累积推理内容，并据此把运行时切进
        「推理回传模式」（``agent_runtime._reasoning_field``）。这一轮如果
        模型确实想过，但我们把 reasoning 吞掉，tina 会认为「从来没出现过」，
        于是这条 assistant 消息**不带 reasoning_content**；下一次带 tools 的
        请求就会被上游拒绝：

            The `reasoning_content` in the thinking mode must be passed back
            to the API.  (400)

        网关再把它译成 502，表现成「聊几句就偶发 出错了」。
        """
        try:
            data = await self.apredict_no_stream(**kwargs)
        except Exception:  # noqa: BLE001 - 兜底失败不能把这一轮弄挂
            logger.warning("网关流式兜底：非流式重取失败", exc_info=True)
            return []
        if not isinstance(data, dict):
            return []

        # tina 只认「含 reasoning_content 键、且没有 tool_* 键」的 chunk 来累积推理，
        # 见 agent_runtime 的 `elif "reasoning_content" in chunk` 分支。
        # 流里已经给过 reasoning 就别再补，否则 tina 会重复累积同一段思考。
        reasoning = "" if stream_saw_reasoning else str(data.get("reasoning_content") or "")
        lead: list[dict] = (
            [{"role": "assistant", "content": "", "reasoning_content": reasoning}]
            if reasoning
            else []
        )

        usage = data.get("usage")
        tool_calls = data.get("tool_calls") or []
        if tool_calls:
            normalized = []
            for i, tc in enumerate(tool_calls):
                if not isinstance(tc, dict):
                    continue
                fn = tc.get("function") or {}
                args = fn.get("arguments")
                args_text = (
                    args
                    if isinstance(args, str)
                    else json.dumps(args or {}, ensure_ascii=False)
                )
                index = tc.get("index")
                normalized.append(
                    {
                        "index": i if index is None else index,
                        "id": tc.get("id") or f"call_zhishi_{i}",
                        "type": tc.get("type") or "function",
                        "function": {"name": str(fn.get("name") or ""), "arguments": args_text},
                    }
                )
            if not normalized:
                return []
            logger.warning(
                "网关流式响应缺少 tool_calls（正文也为空），已用非流式补取：%s",
                [n["function"]["name"] for n in normalized],
            )
            chunks: list[dict] = list(lead)
            for tc in normalized:
                name = tc["function"]["name"]
                chunks.append(
                    {
                        "role": "assistant",
                        "content": "",
                        "tool_name": name,
                        "tool_index": tc["index"],
                    }
                )
                chunks.append(
                    {
                        "role": "assistant",
                        "content": "",
                        "tool_arguments": tc["function"]["arguments"],
                        "tool_name": name,
                        "tool_index": tc["index"],
                    }
                )
            final: dict = {
                "role": "assistant",
                "content": "",
                "tool_calls": normalized,
                "id": normalized[0]["id"],
            }
            if usage:
                final["usage"] = usage
            chunks.append(final)
            return chunks

        content = str(data.get("content") or "")
        if not content:
            logger.warning("网关流式响应既无正文也无工具调用，本轮为空")
            return lead
        logger.warning(
            "网关流式响应只有 reasoning、没有正文，已用非流式补取 %d 字", len(content)
        )
        chunk = {"role": "assistant", "content": content}
        if usage:
            chunk["usage"] = usage
        return lead + [chunk]


def _apply_gateway_headers(headers) -> None:
    """就地刷新网关短效 key 与设备标识，供 _prepare_headers 与 httpx 请求钩子共用。"""
    try:
        from ..services.gateway import gateway_credentials

        creds = gateway_credentials()
        if creds:
            headers["Authorization"] = f"Bearer {creds[0]}"
    except Exception:  # noqa: BLE001 - 读不到就沿用旧头；服务端会给出明确 401
        logger.debug("刷新短效网关 key 失败，沿用现有 key", exc_info=True)
    try:
        from ..services.sync import device_id

        headers["X-Device-Id"] = str(device_id())
    except Exception:  # noqa: BLE001 - 缺设备 id 时让服务端 401，不静默改 key
        pass


async def _refresh_gateway_request_headers(request) -> None:
    """在每次物理 HTTP 发送前（含 tina 流式网络重试）重新读取最新短效 key。"""
    _apply_gateway_headers(request.headers)


class _GatewayDeviceHeader:
    """网关短效 key：每次物理请求带 X-Device-Id，并读取 DB 里最新的 key。

    续期线程每 3~7 分钟换一次 key，服务端签发新 key 时会立即吊销同一设备的旧 key。
    除了在 ``_prepare_headers`` 刷新外，还在 ``aclient`` 上挂载 httpx request 钩子，
    保证 tina 内部流式退避重试跨过续期点时也会携带最新短效 key。
    """

    def _prepare_headers(self) -> dict:
        headers = super()._prepare_headers()  # type: ignore[misc]
        _apply_gateway_headers(headers)
        return headers

    @property
    def aclient(self):
        client = super().aclient  # type: ignore[misc]
        if not getattr(client, "_zhishi_gateway_hooked", False):
            hooks = list(client.event_hooks.get("request") or [])
            hooks.append(_refresh_gateway_request_headers)
            client.event_hooks["request"] = hooks
            setattr(client, "_zhishi_gateway_hooked", True)
        return client


# 默认输出预算（对齐 Web 端 LLM_CHAT_MAX_TOKENS=4096）：
# 覆盖约 95% 实盘输出，同时把云端单次预冻结控制在 ~85-100 积分，避免新用户（150 分）被 402 拦死。
DEFAULT_CHAT_MAX_TOKENS = 4096
# 长输出场景（出题 / 学习路径 / 关卡编排 / 学习报告 / 资料深度解析）预算，对齐 Web 重试档 8192，
# 覆盖约 98% 实盘输出（含 DeepSeek 思考 token），避免长 JSON / 长讲解被截断。
LONG_OUTPUT_MAX_TOKENS = 8192


class _GatewayRequest(_GatewayDeviceHeader):
    """文本和多模态网关请求共用的凭据、默认 max_tokens 与消息处理。"""

    def __init__(self, *args, default_max_tokens: int | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self._default_max_tokens = default_max_tokens

    def _prepare_payload(self, *args, **kwargs) -> dict:
        payload = super()._prepare_payload(*args, **kwargs)  # type: ignore[misc]
        if self._default_max_tokens is not None and payload.get("max_tokens") is None:
            payload["max_tokens"] = self._default_max_tokens
        return payload

    async def apredict_stream(self, **kwargs):
        _ensure_reasoning_field(kwargs.get("messages"))
        return await super().apredict_stream(**kwargs)

    async def apredict_no_stream(self, **kwargs):
        _ensure_reasoning_field(kwargs.get("messages"))
        return await super().apredict_no_stream(**kwargs)


class _GatewayBaseAPI(_GatewayRequest, BaseAPI):
    """走云端网关的文本客户端。"""


class _GatewayMultimodalAPI(_GatewayRequest, BaseMultimodalAPI):
    """走云端网关的多模态客户端。"""


class _GuardedGatewayBaseAPI(_GatewayStreamGuard, _GatewayBaseAPI):
    """带旧网关流式兜底的文本客户端。"""


class _GuardedGatewayMultimodalAPI(_GatewayStreamGuard, _GatewayMultimodalAPI):
    """带旧网关流式兜底的多模态客户端。"""


class _DirectRequest:
    """直连第三方 OpenAI 兼容 API 的请求基类。

    与网关客户端共用默认 ``max_tokens`` 与 ``reasoning_content`` 回传补全，
    但**不注入**竹渐网关的短效 Key / ``X-Device-Id`` 请求头/钩子，避免
    已登录账号时把直连请求的 Authorization 覆盖成网关 Key。
    """

    def __init__(self, *args, default_max_tokens: int | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self._default_max_tokens = default_max_tokens

    def _prepare_payload(self, *args, **kwargs) -> dict:
        payload = super()._prepare_payload(*args, **kwargs)  # type: ignore[misc]
        if self._default_max_tokens is not None and payload.get("max_tokens") is None:
            payload["max_tokens"] = self._default_max_tokens
        return payload

    async def apredict_stream(self, **kwargs):
        _ensure_reasoning_field(kwargs.get("messages"))
        return await super().apredict_stream(**kwargs)

    async def apredict_no_stream(self, **kwargs):
        _ensure_reasoning_field(kwargs.get("messages"))
        return await super().apredict_no_stream(**kwargs)


class _DirectBaseAPI(_DirectRequest, BaseAPI):
    """直连供应商的文本客户端（不带竹渐网关头/钩子）。"""


class _DirectMultimodalAPI(_DirectRequest, BaseMultimodalAPI):
    """直连供应商的多模态客户端（不带竹渐网关头/钩子）。"""


def create_llm(
    model: str | None = None,
    env_path: str | None = None,
    *,
    multimodal: bool = False,
    max_tokens: int | None = DEFAULT_CHAT_MAX_TOKENS,
) -> BaseAPI:
    """创建 tina LLM 客户端。

    AI 调用固定走云端网关，短效 Key 自动续期，不回退本地 ``tina.env`` 的凭据。
    网关凭据由 :func:`services.gateway.resolve_llm_config` 解析。

    ``env_path`` 仍然传：即使走网关，``MAX_INPUT`` / ``TEMPERATURE`` 这些
    跟「模型能力」有关的参数还是从 tina.env 读（tina 的 BaseAPI 只在参数缺失时
    才读 env，显式传进去的 api_key / base_url / model 优先）。

    multimodal=True 时返回 BaseMultimodalAPI（支持图片 / file_id 内容块）。
    """
    if env_path is None:
        from .paths import tina_env_path

        env = str(tina_env_path())
    else:
        env = env_path

    try:
        from ..services import gateway, llm_models

        direct_mode = llm_models.is_direct_mode()
        api_key, base_url, gw_model = gateway.resolve_llm_config()
    except Exception:  # noqa: BLE001 - 凭据读取失败时统一报告 LLM_NOT_READY
        logger.warning("解析 LLM 凭据失败", exc_info=True)
        direct_mode = False
        api_key, base_url, gw_model = "", "", ""

    if not api_key or not base_url:
        message = (
            "直连模型配置不完整：请前往 设置 → 模型配置 选择模型并填写 API Key"
            if direct_mode
            else "未登录或短效网关 Key 未就绪：AI 功能暂不可用，请重新登录云端账号"
        )
        raise AppError(message, status_code=503, code="LLM_NOT_READY")
    model = model or gw_model or None

    if max_tokens is not None and (
        isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or max_tokens <= 0
    ):
        raise ValueError("max_tokens 必须为正整数")

    if direct_mode:
        logger.debug("LLM 走直连模型 API：%s（model=%s）", base_url, model)
        cls = _DirectMultimodalAPI if multimodal else _DirectBaseAPI
    else:
        logger.debug("LLM 走云端网关：%s（model=%s）", base_url, model)
        guard = _gateway_stream_guard_enabled()
        if multimodal:
            cls = _GuardedGatewayMultimodalAPI if guard else _GatewayMultimodalAPI
        else:
            cls = _GuardedGatewayBaseAPI if guard else _GatewayBaseAPI
    return cls(
        model=model,
        env_path=env if os.path.isfile(env) else None,
        api_key=api_key,
        base_url=base_url,
        default_max_tokens=max_tokens,
    )


def visible_assistant_delta(chunk) -> tuple[str, str]:
    """从 Tina 流式 chunk 取出给用户看的 (正文, 思考)。

    工具名/参数碎片、tool_calls、以及检索结果（role=tool 的 content）一律丢掉。
    """
    if isinstance(chunk, dict):
        role = chunk.get("role") or ""
        content = chunk.get("content") or ""
        reasoning = chunk.get("reasoning_content") or ""
        tool_name = chunk.get("tool_name")
        tool_arguments = chunk.get("tool_arguments")
        tool_calls = chunk.get("tool_calls")
        tool_call_id = chunk.get("tool_call_id")
    else:
        role = getattr(chunk, "role", None) or ""
        content = getattr(chunk, "content", None) or ""
        reasoning = getattr(chunk, "reasoning_content", None) or ""
        tool_name = getattr(chunk, "tool_name", None)
        tool_arguments = getattr(chunk, "tool_arguments", None)
        tool_calls = getattr(chunk, "tool_calls", None)
        tool_call_id = getattr(chunk, "tool_call_id", None)

    if (
        role == "tool"
        or tool_name
        or tool_arguments
        or tool_calls
        or tool_call_id
    ):
        return "", ""
    return str(content), str(reasoning)


def is_tool_related_chunk(chunk) -> bool:
    """是否为工具调用相关 chunk（用于前端颜文字 ? 眼）。"""
    if isinstance(chunk, dict):
        role = chunk.get("role") or ""
        return bool(
            role == "tool"
            or chunk.get("tool_name")
            or chunk.get("tool_arguments")
            or chunk.get("tool_calls")
            or chunk.get("tool_call_id")
        )
    role = getattr(chunk, "role", None) or ""
    return bool(
        role == "tool"
        or getattr(chunk, "tool_name", None)
        or getattr(chunk, "tool_arguments", None)
        or getattr(chunk, "tool_calls", None)
        or getattr(chunk, "tool_call_id", None)
    )


def _attach_usage_recorder(agent: Agent) -> None:
    """记下每次请求模型 API 返回的 usage（含 prompt_tokens）。

    上下文占用以模型自己报的 token 数为准，不靠字符数估算。
    """

    def _on_usage(usage) -> None:
        try:
            prompt = getattr(usage, "prompt_tokens", None)
            if prompt is None and isinstance(usage, dict):
                prompt = usage.get("prompt_tokens")
            total = getattr(usage, "total_tokens", None)
            if total is None and isinstance(usage, dict):
                total = usage.get("total_tokens")
            setattr(
                agent,
                "_zhishi_last_usage",
                {
                    "prompt_tokens": int(prompt or 0),
                    "total_tokens": int(total or 0),
                },
            )
        except Exception:
            logger.debug("记录 usage 失败", exc_info=True)

    try:
        agent.events.add_on_usage_handler(_on_usage)
    except Exception:
        logger.warning("注册 usage 事件失败，上下文占用将无法统计")


def last_prompt_tokens(agent: Agent) -> int:
    """最近一次请求实际占用的 prompt token 数（拿不到时返回 0）。"""
    usage = getattr(agent, "_zhishi_last_usage", None) or {}
    try:
        return int(usage.get("prompt_tokens") or 0)
    except Exception:
        return 0


def create_agent(
    tools: Tools | list[Tools] | None = None,
    system_prompt: str | None = None,
    *,
    model: str | None = None,
    max_tool_loop: int | None = None,
    keyword_actions: "KeywordActions | None" = None,
    multimodal: bool = False,
    mcp_client=None,
    max_tokens: int | None = DEFAULT_CHAT_MAX_TOKENS,
) -> Agent:
    """创建 tina Agent（默认后端模型配置）。

    multimodal=True 时返回 MultimodalAgent，apredict 支持 image= / file_id=。

    **上下文裁剪归应用层**：tina 0.7.4 起移除了 `max_context_length`，框架不再
    按字符硬截断（它猜不准应用的度量口径）。知拾只靠一层机制，**不做兜底裁剪**：

    services/memory.py 每轮把模型 API 返回的真实 prompt_tokens 记到
    ChatSession.last_prompt_tokens，下一轮开始前检查，到窗口 70% 就后台压缩进
    长期记忆（memory_cursor 前移、回放时跳过已压缩部分）。

    为什么不做「超阈值裁历史」的兜底：
    - 1M 窗口 × 70% = 700k token，正常对话到不了；真到了说明是单轮暴涨，
      而那时超窗口的是当前这轮本身，裁历史救不了；
    - 裁剪会和后台压缩线程抢 messages，memory_cursor 会错位。

    真要防的是「压缩失败后每轮重试」和「换小窗口模型时压缩来不及」，
    前者该退避、后者该把压缩改成同步——都不是裁历史能解决的。

    mcp_client 是插件用的 MCPClient。插件工具名形如 mcp_<server>_<tool>，
    执行时由 tina 的 MCPToolExecutor 按名字反查 server，所以这里必须传
    **和注册插件工具时同一个** client 实例（见 src/plugins/registry.py）。
    """
    llm = create_llm(model=model, multimodal=multimodal, max_tokens=max_tokens)
    kwargs: dict = {}
    if max_tool_loop is not None:
        kwargs["max_tool_loop"] = max_tool_loop
    if keyword_actions is not None:
        kwargs["keyword_actions"] = keyword_actions
    if mcp_client is not None:
        kwargs["mcp"] = mcp_client
    agent_cls = MultimodalAgent if multimodal else Agent
    # context_manager 交给 tina 自建：Agent → ContextManager，
    # MultimodalAgent → MultimodalContextManager(tools=self.tools)
    agent = agent_cls(llm=llm, tools=tools, system_prompt=system_prompt, **kwargs)
    _attach_usage_recorder(agent)
    return agent


# ---- 图片上传（Files API）与多模态调用 ----

_files_api: FilesAPI | None = None
_files_api_lock = threading.Lock()


def get_files_api() -> FilesAPI:
    """服务端 Files API 客户端（上传图片换 file_id），惰性单例。"""
    global _files_api
    if _files_api is None:
        with _files_api_lock:
            if _files_api is None:
                from .config import config

                _files_api = FilesAPI.from_llm(
                    create_llm(),
                    cache_path=str(config.storage_dir / "files_cache.json"),
                )
    return _files_api


def upload_images(paths: list[str]) -> list[str]:
    """把本地图片上传到服务端换取 file_id；单张失败跳过，不抛异常。"""
    ids: list[str] = []
    if not paths:
        return ids
    try:
        files = get_files_api()
    except Exception:
        logger.warning("Files API 初始化失败，图片将走 base64 兜底", exc_info=True)
        return ids
    for path in paths:
        try:
            file_id = files.upload_cached(path)
        except Exception:
            logger.warning("图片上传失败：%s", path, exc_info=True)
            continue
        if file_id:
            ids.append(file_id)
    return ids


def predict_stream(
    agent: Agent,
    content: str,
    *,
    file_ids: Optional[list[str]] = None,
    image_paths: Optional[list[str]] = None,
    multimodal: bool = False,
) -> AsyncGenerator:
    """统一入口：多模态 Agent 优先用 file_id，退化到本地图片 base64，最后纯文本。"""
    if multimodal:
        if file_ids:
            return agent.apredict(content, file_id=file_ids)
        if image_paths:
            return agent.apredict(content, image=image_paths)
    return agent.apredict(content)


async def prepare_images(attachments: Optional[list[str]]) -> tuple[list[str], list[str]]:
    """上传 id 列表 → (本地图片路径, 服务端 file_id)。一次上传，两处可用。"""
    if not attachments:
        return [], []
    from .storage import upload_paths

    paths = upload_paths(attachments)
    if not paths:
        return [], []
    file_ids = await asyncio.to_thread(upload_images, paths)
    return paths, file_ids
