"""本地选图人机验证：登录 / 注册必须通过；一次一验；注册票据免二次验证。"""

from __future__ import annotations

import base64

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from src.api import auth as auth_api
from src.core.database import get_db
from src.core.errors import AppError
from src.services import captcha as captcha_service


class _FakeZhixuClient:
    base_url = "http://zhixu.test"

    async def login(self, username, password):
        return {"access_token": "tok-1", "token_type": "bearer"}

    async def register(self, email, password, code, **kwargs):
        return {"id": 7, "email": email}

    async def me(self, token):
        return {"id": 1}

    async def issue_gateway_key(self, token, device_id, last_timestamp=""):
        raise RuntimeError("no gateway")

    async def request(self, method, path, **kwargs):
        return {"ok": True}


class _NoThread:
    def __init__(self, *args, **kwargs):
        pass

    def start(self):
        pass


@pytest.fixture()
def api(db, monkeypatch):
    captcha_service.reset_for_tests()
    app = FastAPI()
    app.include_router(auth_api.router)

    @app.exception_handler(AppError)
    async def _handler(request, exc: AppError):  # noqa: ARG001
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.message, "code": exc.code})

    app.dependency_overrides[get_db] = lambda: db
    monkeypatch.setattr(auth_api, "_zhixu_client", lambda: _FakeZhixuClient())
    monkeypatch.setattr(auth_api.threading, "Thread", _NoThread)
    with TestClient(app) as client:
        yield client
    captcha_service.reset_for_tests()


def _challenge(api, scene="login"):
    resp = api.get(f"/api/v1/auth/captcha?scene={scene}")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["captcha_id"]
    assert data["challenge_type"] == "image_select"
    assert "请选择所有包含" in data["prompt"]
    assert data["rows"] == 3 and data["columns"] == 3
    assert len(data["tiles"]) == 9
    seen_images: set[str] = set()
    for expected_index, tile in enumerate(data["tiles"]):
        assert tile["index"] == expected_index
        assert tile["image_data_url"].startswith("data:image/jpeg;base64,")
        raw = base64.b64decode(tile["image_data_url"].split(",", 1)[1])
        assert raw.startswith(b"\xff\xd8\xff")
        assert len(raw) > 1000
        seen_images.add(tile["image_data_url"])
    # 同一次九宫格内不重复使用同一张图
    assert len(seen_images) == 9
    answer = captcha_service.peek_answer_for_tests(data["captcha_id"])
    selected = [int(part) for part in answer.split(",") if part]
    assert 3 <= len(selected) <= 5
    assert all(0 <= index < 9 for index in selected)
    return data["captcha_id"], answer


def test_captcha_endpoint_returns_image_grid_and_unknown_scene_defaults_login(api):
    api_cid, answer = _challenge(api, "login")
    assert api_cid and answer
    bad = api.get("/api/v1/auth/captcha?scene=whatever")
    assert bad.status_code == 200 and bad.json()["scene"] == "login"


def _challenge_answer_for(captcha_id: str) -> str:
    return captcha_service.peek_answer_for_tests(captcha_id)


def test_login_requires_valid_one_time_captcha(api):
    body = {"username": "u@example.com", "password": "pw123456"}
    missing = api.post("/api/v1/auth/zhixu/login", json=body)
    assert missing.status_code == 400
    assert "人机验证" in missing.json()["detail"]

    cid, answer = _challenge(api, "login")
    malformed = api.post(
        "/api/v1/auth/zhixu/login",
        json={**body, "human_captcha_id": cid, "human_captcha_answer": "abc"},
    )
    assert malformed.status_code == 400
    assert "格式不正确" in malformed.json()["detail"]

    cid_wrong, _answer_wrong = _challenge(api, "login")
    wrong = api.post(
        "/api/v1/auth/zhixu/login",
        json={**body, "human_captcha_id": cid_wrong, "human_captcha_answer": "0"},
    )
    assert wrong.status_code == 400
    assert "选择不正确" in wrong.json()["detail"]
    # 错误一次后即作废，重放正确答案也不行
    reused = api.post(
        "/api/v1/auth/zhixu/login",
        json={**body, "human_captcha_id": cid_wrong, "human_captcha_answer": _challenge_answer_for(cid_wrong)},
    )
    assert reused.status_code == 400

    cid2, answer2 = _challenge(api, "login")
    ok = api.post(
        "/api/v1/auth/zhixu/login",
        json={**body, "human_captcha_id": cid2, "human_captcha_answer": answer2},
    )
    assert ok.status_code == 200, ok.text
    replay = api.post(
        "/api/v1/auth/zhixu/login",
        json={**body, "human_captcha_id": cid2, "human_captcha_answer": answer2},
    )
    assert replay.status_code == 400


def test_register_requires_captcha_and_returns_login_ticket(api):
    reg = {"email": "new@example.com", "password": "pw123456", "verification_code": "123456"}
    missing = api.post("/api/v1/auth/zhixu/register", json=reg)
    assert missing.status_code == 400

    cid, answer = _challenge(api, "register")
    ok = api.post(
        "/api/v1/auth/zhixu/register",
        json={**reg, "human_captcha_id": cid, "human_captcha_answer": answer},
    )
    assert ok.status_code == 200, ok.text
    ticket = ok.json().get("login_ticket")
    assert ticket

    login = api.post(
        "/api/v1/auth/zhixu/login",
        json={"username": "new@example.com", "password": "pw123456", "login_ticket": ticket},
    )
    assert login.status_code == 200, login.text
    replay = api.post(
        "/api/v1/auth/zhixu/login",
        json={"username": "new@example.com", "password": "pw123456", "login_ticket": ticket},
    )
    assert replay.status_code == 400


def test_register_skips_local_captcha_when_cloud_policy_uses_one(api, monkeypatch):
    async def _cloud_enabled(*_a, **_k):
        return True

    monkeypatch.setattr(auth_api, "_upstream_register_captcha_enabled", _cloud_enabled)
    reg = {"email": "cloud@example.com", "password": "pw123456", "verification_code": "123456"}
    ok = api.post("/api/v1/auth/zhixu/register", json=reg)
    assert ok.status_code == 200, ok.text
    assert ok.json()["login_ticket"]
