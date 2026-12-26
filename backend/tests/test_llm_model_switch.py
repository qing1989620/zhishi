"""内置大模型切换：目录 / 直连模型保存 / 解析 / 切回云端网关。"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

import pytest

from src.api import system as system_api
from src.core import tina_env
from src.core.config import config
from src.core.database import get_db
from src.core.errors import AppError
from src.core.llm import create_llm
from src.models import ZhixuAccount
from src.services import gateway


@pytest.fixture()
def sys_api(db):
    app = FastAPI()
    app.include_router(system_api.router)

    @app.exception_handler(AppError)
    async def _handler(request, exc: AppError):  # noqa: ARG001
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.message, "code": exc.code})

    app.dependency_overrides[get_db] = lambda: (yield db)
    with TestClient(app) as client:
        yield client


@pytest.fixture()
def env_store(monkeypatch):
    store: dict[str, str] = {}

    def _read(path=None):  # noqa: ARG001
        return dict(store)

    def _write(updates, path=None):  # noqa: ARG001
        for key, value in updates.items():
            store[str(key)] = str(value)

    monkeypatch.setattr(tina_env, "read_env", _read)
    monkeypatch.setattr(tina_env, "write_env", _write)
    return store


def _add_account(db):
    account = ZhixuAccount(
        user_id=1,
        email="u@example.com",
        access_token="tok-1",
        base_url="http://zhixu.test",
        api_key="sk-zhixu-abcdefgh1234",
        llm_base_url="https://gw.zhixu.test/v1",
    )
    db.add(account)
    db.commit()
    db.refresh(account)
    return account


def test_llm_settings_include_builtin_model_catalog(sys_api, env_store, db):
    payload = sys_api.get("/api/v1/system/llm").json()
    assert payload["mode"] == "gateway"
    models = payload["models"]
    assert len(models) == 6
    # 推荐顺序：GLM-5.3-Flash 第一且标记推荐
    assert models[0]["model_id"] == "glm-5.3-flash"
    assert models[0]["provider_id"] == "zhipu"
    assert models[0]["recommended"] is True
    assert models[0]["base_url"] == "https://open.bigmodel.cn/api/paas/v4"
    assert {item["provider_id"] for item in models} == {
        "zhipu",
        "qwen",
        "doubao",
        "hunyuan",
        "minimax",
        "deepseek",
    }
    assert all(item["pricing"]["input"] <= 1.0 for item in models)


def test_select_direct_model_saves_masked_key_and_routes_directly(sys_api, env_store, db):
    _add_account(db)
    resp = sys_api.put(
        "/api/v1/system/llm",
        json={
            "mode": "direct",
            "provider_id": "zhipu",
            "model_id": "glm-5.3-flash",
            "api_key": "sk-zhipu-test-key-5678",
        },
    )
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert payload["mode"] == "direct"
    assert payload["provider"] == "direct"
    assert payload["provider_id"] == "zhipu"
    assert payload["provider_name"] == "智谱 BigModel"
    assert payload["model_name"] == "glm-5.3-flash"
    assert payload["base_url"] == "https://open.bigmodel.cn/api/paas/v4"
    assert payload["direct_ready"] is True
    assert payload["api_key_set"] is True
    # 接口只回显脱敏 key
    assert payload["api_key"] == "sk-****5678"
    assert "sk-zhipu-test-key-5678" not in resp.text

    assert env_store["LLM_MODE"] == "direct"
    assert env_store["LLM_PROVIDER"] == "zhipu"
    assert env_store["LLM_API_KEY"] == "sk-zhipu-test-key-5678"
    assert env_store["MODEL_NAME"] == "glm-5.3-flash"
    assert env_store["BASE_URL"] == "https://open.bigmodel.cn/api/paas/v4"

    # 已登录云端账号也优先走直连模型
    assert gateway.resolve_llm_config(db) == (
        "sk-zhipu-test-key-5678",
        "https://open.bigmodel.cn/api/paas/v4",
        "glm-5.3-flash",
    )

    llm = create_llm()
    assert llm.model == "glm-5.3-flash"
    assert llm.base_url == "https://open.bigmodel.cn/api/paas/v4/chat/completions"
    assert llm._BaseAPI__api_key == "sk-zhipu-test-key-5678"  # noqa: SLF001
    assert type(llm).__name__ == "_DirectBaseAPI"
    # 直连客户端不能带竹渐网关设备头 / 网关 Key 覆盖逻辑
    headers = llm._prepare_headers()  # noqa: SLF001
    assert headers.get("Authorization") == "Bearer sk-zhipu-test-key-5678"
    assert "X-Device-Id" not in headers
    assert type(create_llm(multimodal=True)).__name__ == "_DirectMultimodalAPI"
    # 聊天前置检查不再只认云端网关凭据
    assert gateway.llm_config_ready(db) is True


def test_direct_switch_requires_key_for_new_provider_and_reuses_same_provider(sys_api, env_store, db):
    first = sys_api.put(
        "/api/v1/system/llm",
        json={"mode": "direct", "provider_id": "zhipu", "model_id": "glm-5.3-flash", "api_key": "sk-zhipu-1234"},
    )
    assert first.status_code == 200, first.text

    # 同一供应商换模型（这里用同模型的空 key 请求模拟）可复用已存 Key
    same = sys_api.put(
        "/api/v1/system/llm",
        json={"mode": "direct", "provider_id": "zhipu", "model_id": "glm-5.3-flash"},
    )
    assert same.status_code == 200, same.text
    assert env_store["LLM_API_KEY"] == "sk-zhipu-1234"

    # 换供应商不填 Key：拒绝且不改配置
    cross = sys_api.put(
        "/api/v1/system/llm",
        json={"mode": "direct", "provider_id": "qwen", "model_id": "qwen3.8-flash"},
    )
    assert cross.status_code == 400
    assert "重新填写 API Key" in cross.json()["detail"]
    assert env_store["LLM_PROVIDER"] == "zhipu"

    # 换供应商并填新 Key：成功
    switched = sys_api.put(
        "/api/v1/system/llm",
        json={
            "mode": "direct",
            "provider_id": "qwen",
            "model_id": "qwen3.8-flash",
            "api_key": "sk-qwen-new-key-0001",
        },
    )
    assert switched.status_code == 200, switched.text
    assert switched.json()["provider_id"] == "qwen"
    assert switched.json()["base_url"] == "https://dashscope.aliyuncs.com/compatible-mode/v1"
    assert env_store["LLM_API_KEY"] == "sk-qwen-new-key-0001"


def test_direct_selection_validation_errors(sys_api, env_store, db):
    missing_model = sys_api.put("/api/v1/system/llm", json={"mode": "direct", "api_key": "sk-x"})
    assert missing_model.status_code == 400
    assert "请先选择" in missing_model.json()["detail"]

    unsupported = sys_api.put(
        "/api/v1/system/llm",
        json={"mode": "direct", "provider_id": "nope", "model_id": "no-such-model", "api_key": "sk-x"},
    )
    assert unsupported.status_code == 400
    assert "不支持的模型" in unsupported.json()["detail"]

    missing_key = sys_api.put(
        "/api/v1/system/llm",
        json={"mode": "direct", "provider_id": "zhipu", "model_id": "glm-5.3-flash"},
    )
    assert missing_key.status_code == 400
    assert "需要填写 API Key" in missing_key.json()["detail"]
    assert env_store == {}

    # 直连配置不完整时：前置检查不通过，并提示去设置页补全
    env_store["LLM_MODE"] = "direct"
    assert gateway.llm_config_ready(db) is False
    assert "直连模型配置不完整" in gateway.llm_not_ready_message()
    env_store.clear()
    assert "未登录或短效网关 Key" in gateway.llm_not_ready_message()


def test_switch_back_to_gateway_ignores_direct_env_keys(sys_api, env_store, db):
    _add_account(db)
    env_store.update(
        {
            "LLM_MODE": "direct",
            "LLM_PROVIDER": "zhipu",
            "LLM_API_KEY": "sk-direct-1234",
            "BASE_URL": "https://open.bigmodel.cn/api/paas/v4",
            "MODEL_NAME": "glm-5.3-flash",
        }
    )
    resp = sys_api.put("/api/v1/system/llm", json={"mode": "gateway"})
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert payload["mode"] == "gateway"
    assert payload["provider"] == "gateway"
    assert payload["model_name"] == config.gateway_model
    assert env_store["LLM_MODE"] == "gateway"
    # 切回网关后即使 tina.env 残留直连字段也不再生效
    assert gateway.resolve_llm_config(db) == (
        "sk-zhixu-abcdefgh1234",
        "https://gw.zhixu.test/v1",
        config.gateway_model,
    )
