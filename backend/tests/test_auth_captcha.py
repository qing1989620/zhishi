"""本地实拍图选图人机验证：登录 / 注册必须通过；一次一验；注册票据免二次验证。"""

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


class _PolicyClient(_FakeZhixuClient):
    def __init__(self, policy):
        self.policy = policy

    async def request(self, method, path, **kwargs):
        return self.policy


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


def test_login_requires_valid_one_time_captcha(api):
    body = {"username": "u@example.com", "password": "pw123456"}
    missing = api.post("/api/v1/auth/zhixu/login", json=body)
    assert missing.status_code == 400
    assert "人机验证" in missing.json()["detail"]
    assert missing.json().get("code") == "CAPTCHA_REQUIRED"

    cid, answer = _challenge(api, "login")
    # 严格校验：非法字符/空白/前导零/越界/重复项都返回明确的客户端错误
    invalid_cases = [
        ("abc", "格式不正确"),
        ("0, 1", "格式不正确"),
        ("01", "格式不正确"),
        ("1,", "格式不正确"),
        ("0,,1", "格式不正确"),
        ("０", "格式不正确"),
        ("+1", "格式不正确"),
        ("-1", "格式不正确"),
        ("9", "超出范围"),
        ("0,0", "重复"),
    ]
    for bad_answer, expected in invalid_cases:
        resp = api.post(
            "/api/v1/auth/zhixu/login",
            json={**body, "human_captcha_id": cid, "human_captcha_answer": bad_answer},
        )
        assert resp.status_code == 400, (bad_answer, resp.text)
        assert expected in resp.json()["detail"], (bad_answer, resp.text)
        assert resp.json().get("code") == "CAPTCHA_INVALID_FORMAT"

    # 格式错误不消耗题目，修正后仍可用同一题通过（一次一验）
    ok = api.post(
        "/api/v1/auth/zhixu/login",
        json={**body, "human_captcha_id": cid, "human_captcha_answer": answer},
    )
    assert ok.status_code == 200, ok.text
    replay = api.post(
        "/api/v1/auth/zhixu/login",
        json={**body, "human_captcha_id": cid, "human_captcha_answer": answer},
    )
    assert replay.status_code == 400

    # 选错：明确提示且无论对错都作废（重放正确答案也不行）
    cid_wrong, answer_wrong = _challenge(api, "login")
    wrong = api.post(
        "/api/v1/auth/zhixu/login",
        json={**body, "human_captcha_id": cid_wrong, "human_captcha_answer": "0"},
    )
    assert wrong.status_code == 400
    assert "选择不正确" in wrong.json()["detail"]
    assert wrong.json().get("code") == "CAPTCHA_INVALID"
    reused = api.post(
        "/api/v1/auth/zhixu/login",
        json={**body, "human_captcha_id": cid_wrong, "human_captcha_answer": answer_wrong},
    )
    assert reused.status_code == 400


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


@pytest.mark.parametrize(
    ("policy", "expected"),
    [
        ({"captcha": {"enabled": False, "provider": "off"}}, True),
        ({"captcha": {"enabled": True, "provider": "turnstile"}}, False),
        ({"captcha": {"enabled": True, "provider": "image"}}, False),
        ({"captcha": {"enabled": True, "provider": "hcaptcha"}}, True),
        ({"captcha": None}, True),
    ],
)
def test_register_policy_exposes_unified_local_captcha_flag(api, monkeypatch, policy, expected):
    monkeypatch.setattr(auth_api, "_zhixu_client", lambda: _PolicyClient(policy))
    resp = api.get("/api/v1/auth/zhixu/register-policy")
    assert resp.status_code == 200, resp.text
    assert resp.json()["local_captcha_required"] is expected


def test_categories_rotate_without_repeat_in_one_cycle(api):
    targets: list[str] = []
    for _ in range(len(captcha_service._CATEGORIES)):
        cid, _answer = _challenge(api, "login")
        targets.append(captcha_service.peek_target_for_tests(cid))
    # 6 个类别一轮内各出现一次，避免连续重复同一目标
    assert len(set(targets)) == len(captcha_service._CATEGORIES)
    assert set(targets) == set(captcha_service._CATEGORIES)


def test_multilabel_excludes_target_objects_from_distractors():
    catalog = captcha_service._catalog()
    tiles = [tile for kind in catalog for tile in catalog[kind]]
    by_url = {tile.data_url: tile for tile in tiles}
    labels = {tile.key: tile.labels for tile in tiles}

    # 逐图复核出的关键多标签素材
    assert "car" in labels["tree/parking1.jpg"]
    assert "tree" in labels["tree/parking1.jpg"]
    assert {"bus", "tree", "traffic_light", "car"}.issubset(labels["traffic_light/perth1.jpg"])
    assert {"tree", "car"}.issubset(labels["car/village_cars.jpg"])
    assert {"tree", "car"}.issubset(labels["traffic_light/perth2.jpg"])
    # 每一张素材都有标签，且主类别一定在标签集合里
    assert len(labels) == len(tiles) == 46
    asset_keys = {
        f"{kind}/{path.name}"
        for kind in captcha_service._CATEGORIES
        for path in (captcha_service._assets_dir() / kind).glob("*.jpg")
    }
    assert set(captcha_service._load_labels().keys()) == asset_keys
    for tile in tiles:
        assert tile.category in tile.labels

    # 生成一批题目：干扰图绝不能含目标物体；正确选项必须属于目标主类别且含目标
    captcha_service.reset_for_tests()
    for _ in range(36):
        puzzle = captcha_service.issue_challenge("login")
        target_kind = captcha_service.peek_target_for_tests(puzzle["captcha_id"])
        answer = {int(part) for part in captcha_service.peek_answer_for_tests(puzzle["captcha_id"]).split(",")}
        assert len(answer) >= 3
        for index, tile in enumerate(puzzle["tiles"]):
            source = by_url[tile["image_data_url"]]
            if index in answer:
                assert source.category == target_kind
                assert target_kind in source.labels
            else:
                assert target_kind not in source.labels
    captcha_service.reset_for_tests()


def test_captcha_issue_endpoint_is_rate_limited_per_client(api):
    for _ in range(captcha_service.ISSUE_LIMIT):
        resp = api.get("/api/v1/auth/captcha?scene=login")
        assert resp.status_code == 200, resp.text
    blocked = api.get("/api/v1/auth/captcha?scene=login")
    assert blocked.status_code == 429
    assert "频繁" in blocked.json()["detail"]
    assert int(blocked.headers.get("retry-after", "0")) >= 1
    # 限流按客户端 IP 隔离，不影响其他用户
    other = api.get("/api/v1/auth/captcha?scene=login", headers={"x-forwarded-for": "203.0.113.9"})
    assert other.status_code == 200
