"""TCN 学情插件（backend/official_plugins/tcn）的单元测试。

不依赖真实 TCN 网络：``TcnClient`` 的网络调用用 monkeypatch 替换；页面校验交给
宿主真实校验器（``PluginAPI.page``），所以页面声明不合法时这里会直接失败。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.core.errors import AppError
from src.plugins import external
from src.plugins.api import PluginAPI

import official_plugins.tcn as tcn_plugin
from official_plugins.tcn import views
from official_plugins.tcn.client import TcnClient, TcnError, normalize_timeout

PLUGIN_DIR = Path(__file__).resolve().parent.parent / "official_plugins" / "tcn"


def _api(config: dict | None = None, permissions: list[str] | None = None) -> PluginAPI:
    api = PluginAPI("tcn", permissions=list(permissions or ["ui_page", "plugin_data"]))
    api.set_config(config if config is not None else {})
    tcn_plugin.register(api)
    return api


def _route(api: PluginAPI, path: str, method: str = "GET"):
    for route_path, handler, methods in api.routes:
        if route_path == path and method in methods:
            return handler
    raise AssertionError(f"未注册路由 {method} {path}")


# ---------------------------------------------------------------- manifest / 注册


def test_manifest_is_valid_and_matches_plugin_id():
    manifest, err = external.read_manifest(PLUGIN_DIR)
    assert err is None, err
    assert manifest is not None
    assert manifest["id"] == "tcn" == tcn_plugin.PLUGIN["id"]
    assert manifest["entry"] == "__init__.py"
    assert manifest["permissions"] == ["ui_page", "plugin_data"]
    # 绑定配置保存在 api.state（页面内表单），不依赖宿主设置页的 plugin.json settings
    assert manifest["settings"] == []


def test_register_declares_expected_routes_and_pages():
    api = _api()
    routes = {(path, method) for path, _handler, methods in api.routes for method in methods}
    assert ("/summary", "GET") in routes
    assert ("/gaps", "GET") in routes
    assert ("/vulnerabilities", "GET") in routes
    assert ("/lvr", "GET") in routes
    assert ("/selfcheck", "GET") in routes
    assert ("/settings", "POST") in routes
    assert ("/predict", "POST") in routes

    page_names = [page["name"] for page in api.pages]
    assert page_names == ["overview", "domains", "gaps", "vulnerabilities", "lvr", "predict"]


def test_dynamic_components_point_to_registered_routes():
    """宿主加载期守卫要求：每个 C2 动态 source.route 都有对应 GET 路由。"""
    api = _api()
    get_routes = {path for path, _handler, methods in api.routes if "GET" in methods}

    def walk(node):
        if isinstance(node, dict):
            if node.get("type") in {"stat", "list"}:
                source = node.get("source") or {}
                assert source.get("route") in get_routes
                assert source.get("method", "GET") == "GET"
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    for page in api.pages:
        walk(page["layout"])


def test_pages_respect_component_limits():
    from src.plugins.pages import count_dynamic_nodes, count_forms

    api = _api()
    for page in api.pages:
        assert count_dynamic_nodes(page["layout"]) <= 3
        assert count_forms(page["layout"]) <= 2


# ---------------------------------------------------------------- 配置缺失 / 错误


def test_summary_without_user_hash_raises_config_error():
    api = _api({})
    handler = _route(api, "/summary")
    with pytest.raises(AppError) as exc_info:
        handler()
    assert exc_info.value.status_code == 503
    assert exc_info.value.code == "TCN_NOT_CONFIGURED"
    assert "user_hash" in exc_info.value.message
    assert "绑定 TCN 学习者" in exc_info.value.message


def test_summary_maps_tcn_error_to_502(monkeypatch):
    def boom(self, user_hash):
        raise TcnError("无法连接 TCN 服务（http://example）")

    monkeypatch.setattr(TcnClient, "summary", boom)
    api = _api({"user_hash": "student_001"})
    handler = _route(api, "/summary")
    with pytest.raises(AppError) as exc_info:
        handler()
    assert exc_info.value.status_code == 502
    assert exc_info.value.code == "TCN_REQUEST_FAILED"
    assert "无法连接 TCN 服务" in exc_info.value.message


def test_selfcheck_reports_unreachable_without_raising(monkeypatch):
    def boom(self):
        raise TcnError("TCN 请求超时")

    monkeypatch.setattr(TcnClient, "health", boom)
    api = _api({"user_hash": "student_001"})
    result = _route(api, "/selfcheck")()
    assert result["ok"] is False
    assert result["user_hash_configured"] is True
    assert result["tcn_reachable"] is False
    assert "超时" in result["error"]


def test_selfcheck_returns_health_summary(monkeypatch):
    def ok(self):
        return {
            "status": "ok",
            "ready": True,
            "live": True,
            "nodes": 1116,
            "graph_version": 3,
            "model": "tcn_v32",
            "constraint": "dynamic",
            "components": {"graph": {"status": "up", "message": "1116 nodes"}},
        }

    monkeypatch.setattr(TcnClient, "health", ok)
    api = _api({"user_hash": "student_001", "api_key": "k"})
    result = _route(api, "/selfcheck")()
    assert result["ok"] is True
    assert result["tcn_reachable"] is True
    assert result["api_key_configured"] is True
    assert result["tcn_health"]["nodes"] == 1116
    assert result["tcn_health"]["components"] == {"graph": "up"}


# ---------------------------------------------------------------- 路由返回结构


def test_summary_route_shapes_payload(monkeypatch):
    raw = {
        "user_hash": "student_001",
        "total_steps": 42,
        "overall_mastery": 0.712,
        "global_lvr": 0.083,
        "lvr_level": "low",
        "domain_summary": [
            {
                "domain": "discrete_math",
                "mastery_avg": 0.75,
                "node_count": 24,
                "visited_count": 12,
            }
        ],
        "last_active_node": "discrete_math:命题与联结词",
        "computed_at": "2026-08-01T07:00:00Z",
    }
    monkeypatch.setattr(TcnClient, "summary", lambda self, user_hash: raw)
    api = _api({"user_hash": "student_001"})
    data = _route(api, "/summary")()
    assert data["overall_mastery_pct"] == "71.2%"
    assert data["global_lvr_text"] == "0.083"
    assert data["total_steps_text"] == "42"
    assert data["domains"] == [
        {
            "title": "discrete_math",
            "subtitle": "掌握度 75.0% · 已访问 12/24 个节点",
            "badge": "75.0%",
        }
    ]


def test_gaps_route_without_user_hash_does_not_call_tcn(monkeypatch):
    def fail_if_called(self, *a, **k):  # pragma: no cover - 不应被调用
        raise AssertionError("未配置 user_hash 时不应请求 TCN")

    monkeypatch.setattr(TcnClient, "gaps", fail_if_called)
    api = _api({})
    with pytest.raises(AppError):
        _route(api, "/gaps")()


# ---------------------------------------------------------------- predict 表单


def test_predict_rejects_malformed_input():
    api = _api({"user_hash": "student_001"})
    handler = _route(api, "/predict", "POST")

    for bad in (
        {},
        {"current_node": "没有冒号", "user_action": "correct"},
        {"current_node": "math:a", "user_action": "maybe"},
        {"current_node": "math:a", "user_action": "correct", "step_index": -1},
        {"current_node": "math:a", "user_action": "correct", "step_index": 1.5},
    ):
        with pytest.raises(AppError) as exc_info:
            handler(bad)
        assert exc_info.value.status_code == 400
        assert exc_info.value.code == "TCN_PREDICT_INVALID"


def test_predict_passes_fields_to_client(monkeypatch):
    captured: dict = {}

    def fake_predict(self, **kwargs):
        captured.update(kwargs)
        return {"mastery": 0.8}

    monkeypatch.setattr(TcnClient, "predict", fake_predict)
    api = _api({"user_hash": "student_001", "api_key": ""})
    handler = _route(api, "/predict", "POST")
    result = handler(
        {
            "current_node": "discrete_math:命题与联结词",
            "user_action": "correct",
            "domain_id": "discrete_math",
            "step_index": 2,
            "session_id": "session-abc",
        }
    )
    assert result["ok"] is True
    assert result["tcn_result"] == {"mastery": 0.8}
    assert captured == {
        "user_hash": "student_001",
        "current_node": "discrete_math:命题与联结词",
        "user_action": "correct",
        "domain_id": "discrete_math",
        "step_index": 2,
        "session_id": "session-abc",
    }


# ---------------------------------------------------------------- 视图函数


def test_summary_view_tolerates_bad_values():
    out = views.summary_view({"overall_mastery": None, "domain_summary": "x", "total_steps": True})
    assert out["overall_mastery_pct"] == "—"
    assert out["global_lvr_text"] == "—"
    assert out["total_steps_text"] == "—"
    assert out["domains"] == []
    assert views.summary_view(None)["ok"] is True


def test_gaps_view_formats_items():
    out = views.gaps_view(
        {
            "mastery_threshold": 0.6,
            "total_gaps": 2,
            "gaps": [
                {
                    "node_id": "discrete_math:集合与基本运算",
                    "domain": "discrete_math",
                    "mastery": 0.45,
                    "children_count": 3,
                    "is_visited": True,
                }
            ],
        }
    )
    assert out["total_text"] == "2"
    item = out["items"][0]
    assert item["title"] == "集合与基本运算"
    assert item["badge"] == "45.0%"
    assert "已访问" in item["subtitle"] and "子节点 3" in item["subtitle"]


def test_vulnerabilities_view_lists_weak_prerequisites():
    out = views.vulnerabilities_view(
        {
            "total_vulnerabilities": 1,
            "vulnerabilities": [
                {
                    "node_id": "discrete_math:谓词逻辑",
                    "mastery": 0.85,
                    "fragility_score": 0.62,
                    "weak_prerequisites": [
                        {"node_id": "discrete_math:命题与联结词", "mastery": 0.38, "gap": 0.47}
                    ],
                }
            ],
        }
    )
    item = out["items"][0]
    assert item["title"] == "谓词逻辑"
    assert item["badge"] == "脆弱 0.62"
    assert "命题与联结词(38.0%)" in item["subtitle"]


def test_lvr_view_maps_levels_and_violations():
    out = views.lvr_view(
        {
            "global_lvr": 0.083,
            "lvr_level": "medium",
            "total_violations": 1,
            "violations": [
                {
                    "parent_node": "discrete_math:集合与基本运算",
                    "child_node": "discrete_math:命题与联结词",
                    "parent_mastery": 0.45,
                    "child_mastery": 0.82,
                    "gap": 0.37,
                }
            ],
            "backtrack_recommended": ["discrete_math:集合与基本运算"],
        }
    )
    assert out["lvr_text"] == "0.083"
    assert out["lvr_level_text"] == "中度（medium）"
    assert out["items"][0]["title"] == "集合与基本运算 → 命题与联结词"
    assert out["backtrack_text"] == "集合与基本运算"
    assert views.lvr_view({})["lvr_level_text"] == "—"


# ---------------------------------------------------------------- 绑定配置（api.state）


def _patch_state(monkeypatch) -> dict:
    """把 PluginAPI.state 的读写换成内存 dict（不依赖登录会话与数据库）。"""
    from src.plugins.api import _PluginStateAPI

    store: dict = {}
    monkeypatch.setattr(_PluginStateAPI, "get", lambda self, namespace: store.get(namespace))
    monkeypatch.setattr(
        _PluginStateAPI, "set", lambda self, namespace, payload: store.__setitem__(namespace, payload)
    )
    return store


def test_save_settings_persists_and_merges(monkeypatch):
    store = _patch_state(monkeypatch)
    api = _api()
    handler = _route(api, "/settings", "POST")

    out = handler({"user_hash": " student_001 ", "api_key": "k1"})
    assert out == {
        "ok": True,
        "user_hash": "student_001",
        "base_url": "http://47.82.118.95:8001",
        "api_key_configured": True,
    }
    assert store["settings"] == {
        "user_hash": "student_001",
        "api_key": "k1",
        "base_url": "http://47.82.118.95:8001",
    }

    # 第二次提交：api_key 留空 → 保留旧 Key；base_url 更新
    out2 = handler({"user_hash": "student_002", "base_url": "http://10.0.0.2:8001/"})
    assert out2["api_key_configured"] is True
    assert store["settings"] == {
        "user_hash": "student_002",
        "api_key": "k1",
        "base_url": "http://10.0.0.2:8001/",
    }

    # 后续读接口立即用新绑定
    seen: dict = {}
    monkeypatch.setattr(
        TcnClient, "summary", lambda self, user_hash: seen.setdefault("user_hash", user_hash) and {}
    )
    api2 = _api()
    api2._config = {}  # type: ignore[attr-defined]
    summary_handler = _route(api2, "/summary")
    assert isinstance(summary_handler(), dict)
    assert seen["user_hash"] == "student_002"


def test_save_settings_validation(monkeypatch):
    _patch_state(monkeypatch)
    api = _api()
    handler = _route(api, "/settings", "POST")
    for bad in (
        {},
        {"user_hash": "a b"},
        {"user_hash": "student_001", "base_url": "ftp://x"},
        {"user_hash": "x" * 129},
    ):
        with pytest.raises(AppError) as exc_info:
            handler(bad)
        assert exc_info.value.status_code == 400
        assert exc_info.value.code == "TCN_SETTINGS_INVALID"


# ---------------------------------------------------------------- 客户端细节


def test_normalize_timeout_clamps():
    assert normalize_timeout(None) == 4.0
    assert normalize_timeout("abc") == 4.0
    assert normalize_timeout(30) == 4.0
    assert normalize_timeout(0.01) == 0.5
    assert normalize_timeout(2) == 2.0


def test_client_predict_body_and_cache_clear(monkeypatch):
    calls: list = []

    class FakeResponse:
        def __init__(self, payload):
            self._raw = json.dumps(payload).encode("utf-8")

        def read(self, n=-1):
            return self._raw

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(request, timeout=None):
        body = json.loads(request.data.decode("utf-8")) if request.data else None
        calls.append((request.get_method(), request.full_url, dict(request.header_items()), body, timeout))
        return FakeResponse({"ok": True})

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    client = TcnClient(base_url="http://tcn.test/", api_key="secret", timeout=2)
    out = client.predict(
        user_hash="student_001",
        current_node="discrete_math:命题与联结词",
        user_action="correct",
        step_index=0,
    )
    assert out == {"ok": True}
    assert len(calls) == 1
    method, url, headers, body, timeout = calls[0]
    assert method == "POST"
    assert url == "http://tcn.test/v1/user/predict"
    assert timeout == 2.0
    assert body == {
        "api_key": "secret",
        "user_hash": "student_001",
        "current_node": "discrete_math:命题与联结词",
        "user_action": "correct",
        "step_index": 0,
    }
    # urllib 会把头名规范化成首字母大写形式
    header_map = {k.lower(): v for k, v in headers.items()}
    assert header_map.get("x-api-key") == "secret"
    assert header_map.get("content-type") == "application/json"
