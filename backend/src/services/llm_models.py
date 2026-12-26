"""内置大模型供应商目录与用户直连配置。

设计目标：
- 默认仍走竹渐云端网关（短效 Key、积分/风控不变）。
- 用户可在「设置 → 云端 LLM 网关 / 模型配置」切换为直连供应商 API：
  选择内置模型 → 填写自己的 API Key → 写入本机 ``tina.env``（不上传云端）。
- 直连配置只在显式 ``LLM_MODE=direct`` 时生效，历史遗留的
  ``LLM_API_KEY / BASE_URL / MODEL_NAME`` 不会自动改变网关路由。

价格/规格为 2026-12-25 核对版本，仅用于前端展示提示，不参与计费；
实际价格以各供应商账单为准。
"""

from __future__ import annotations

from typing import Any, Optional

from ..core import tina_env

MODE_GATEWAY = "gateway"
MODE_DIRECT = "direct"

#: 直连模型目录（顺序即推荐顺序：前 5 个为同价位推荐，最后一个 DeepSeek 为基准保底）
_MODEL_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "id": "zhipu:glm-5.3-flash",
        "provider_id": "zhipu",
        "provider_name": "智谱 BigModel",
        "model_id": "glm-5.3-flash",
        "label": "GLM-5.3-Flash",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "context_window": 1_000_000,
        "max_output": 131_072,
        "modalities": ["text", "image", "video", "file"],
        "pricing": {
            "currency": "CNY",
            "input": 0.8,
            "output": 2.8,
            "cache_hit": 0.23,
            "note": "限时 5 折约 0.4 / 1.4 元",
        },
        "tags": ["首选", "多模态", "1M 上下文"],
        "recommended": True,
    },
    {
        "id": "qwen:qwen3.8-flash",
        "provider_id": "qwen",
        "provider_name": "阿里云百炼",
        "model_id": "qwen3.8-flash",
        "label": "Qwen3.8-Flash",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "context_window": 1_000_000,
        "max_output": 131_072,
        "modalities": ["text", "image", "video"],
        "pricing": {
            "currency": "CNY",
            "input": 0.96,
            "output": 3.24,
            "cache_hit": 0.11,
            "note": "控制台活动价约 0.8 / 2.7 元",
        },
        "tags": ["企业稳定", "多模态", "1M 上下文"],
        "recommended": False,
    },
    {
        "id": "doubao:doubao-seed-2-1-lite-260915",
        "provider_id": "doubao",
        "provider_name": "火山方舟",
        "model_id": "doubao-seed-2-1-lite-260915",
        "label": "Doubao-Seed-2.1-Lite",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "context_window": 1_000_000,
        "max_output": 262_144,
        "modalities": ["text", "image", "video"],
        "pricing": {
            "currency": "CNY",
            "input": 0.8,
            "output": 2.7,
            "cache_hit": 0.16,
            "note": "按输入长度 0~1024K 档",
        },
        "tags": ["长输出", "多模态", "高并发"],
        "recommended": False,
    },
    {
        "id": "hunyuan:hy4-flash",
        "provider_id": "hunyuan",
        "provider_name": "腾讯云 TokenHub",
        "model_id": "hy4-flash",
        "label": "混元 Hy4 Flash",
        "base_url": "https://tokenhub.tencentmaas.com/v1",
        "context_window": 1_024_000,
        "max_output": 65_536,
        "modalities": ["text", "image", "video"],
        "pricing": {
            "currency": "CNY",
            "input": 0.5,
            "output": 2.0,
            "cache_hit": 0.02,
            "note": "使用 TokenHub API Key（非 CAM 密钥）",
        },
        "tags": ["最低价", "多模态"],
        "recommended": False,
    },
    {
        "id": "minimax:MiniMax-M3.1-Flash",
        "provider_id": "minimax",
        "provider_name": "MiniMax 开放平台",
        "model_id": "MiniMax-M3.1-Flash",
        "label": "MiniMax-M3.1-Flash",
        "base_url": "https://api.minimax.cn/v1",
        "context_window": 1_000_000,
        "max_output": 524_288,
        "modalities": ["text", "image", "video"],
        "pricing": {
            "currency": "CNY",
            "input": 1.0,
            "output": 4.0,
            "cache_hit": 0.1,
            "note": "与 DeepSeek 空闲同价，强在超长输出/Agent",
        },
        "tags": ["超长输出", "多模态", "Agent"],
        "recommended": False,
    },
    {
        "id": "deepseek:deepseek-flash",
        "provider_id": "deepseek",
        "provider_name": "DeepSeek 官方",
        "model_id": "deepseek-flash",
        "label": "DeepSeek-Flash（基准）",
        "base_url": "https://api.deepseek.com/v1",
        "context_window": 1_000_000,
        "max_output": 384_000,
        "modalities": ["text", "image"],
        "pricing": {
            "currency": "CNY",
            "input": 1.0,
            "output": 4.0,
            "cache_hit": 0.02,
            "note": "空闲价；工作日高峰 2 / 8 元",
        },
        "tags": ["基准", "保底"],
        "recommended": False,
    },
)


def model_catalog() -> list[dict[str, Any]]:
    """返回模型目录副本（避免调用方修改模块常量）。"""
    return [dict(item) for item in _MODEL_CATALOG]


def find_model(model_id: Optional[str] = None, provider_id: Optional[str] = None) -> Optional[dict[str, Any]]:
    """按 model_id（允许带 provider 前缀或纯 model_id）查找目录项。"""
    wanted = str(model_id or "").strip()
    provider = str(provider_id or "").strip().lower()
    if not wanted:
        return None
    for item in _MODEL_CATALOG:
        same_provider = not provider or item["provider_id"] == provider
        if same_provider and wanted in (item["model_id"], item["id"]):
            return dict(item)
    # 纯 model_id 且带 provider 前缀时也兼容
    for item in _MODEL_CATALOG:
        if wanted == f"{item['provider_id']}:{item['model_id']}" and (
            not provider or item["provider_id"] == provider
        ):
            return dict(item)
    return None


def find_model_for_config(base_url: str, model_name: str, provider_id: str = "") -> Optional[dict[str, Any]]:
    """按已保存的 base_url/model 反查目录项（UI 回显用）。"""
    model = str(model_name or "").strip()
    base = str(base_url or "").strip().rstrip("/")
    provider = str(provider_id or "").strip().lower()
    if model:
        for item in _MODEL_CATALOG:
            if item["model_id"] == model and (
                not provider or item["provider_id"] == provider
            ):
                if not base or item["base_url"].rstrip("/") == base:
                    return dict(item)
    if base:
        for item in _MODEL_CATALOG:
            if item["base_url"].rstrip("/") == base:
                return dict(item)
    return None


def current_mode(env: Optional[dict] = None) -> str:
    """当前生效的模型来源：gateway（默认）或 direct。"""
    data = tina_env.read_env() if env is None else env
    raw = str(data.get("LLM_MODE") or "").strip().lower()
    return MODE_DIRECT if raw == MODE_DIRECT else MODE_GATEWAY


def is_direct_mode(env: Optional[dict] = None) -> bool:
    return current_mode(env) == MODE_DIRECT


def direct_credentials(env: Optional[dict] = None) -> Optional[tuple[str, str, str]]:
    """直连模式凭据 ``(api_key, base_url, model_name)``；不完整或非直连返回 None。"""
    data = tina_env.read_env() if env is None else env
    if not is_direct_mode(data):
        return None
    api_key = str(data.get("LLM_API_KEY") or "").strip()
    base_url = str(data.get("BASE_URL") or "").strip().rstrip("/")
    model_name = str(data.get("MODEL_NAME") or "").strip()
    if not api_key or not base_url or not model_name:
        return None
    return api_key, base_url, model_name


def direct_provider_id(env: Optional[dict] = None) -> str:
    data = tina_env.read_env() if env is None else env
    return str(data.get("LLM_PROVIDER") or "").strip().lower()
