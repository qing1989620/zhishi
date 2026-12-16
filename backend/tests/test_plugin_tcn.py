"""TCN 学情插件（backend/official_plugins/tcn）的单元测试。

不依赖真实云端账号：``cloud.fetch_*`` 用 monkeypatch 替换；页面校验交给宿主
真实校验器（``PluginAPI.page``），页面声明不合法时这里会直接失败。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from src.core.errors import AppError
from src.plugins import external
from src.plugins.api import PluginAPI

import official_plugins.tcn as tcn_plugin
from official_plugins.tcn import cloud, tcn_sync, views

PLUGIN_DIR = Path(__file__).resolve().parent.parent / "official_plugins" / "tcn"


def _api(permissions: list[str] | None = None) -> PluginAPI:
    api = PluginAPI("tcn", permissions=list(permissions or ["ui_page", "events"]))
    tcn_plugin.register(api)
    return api


def _route(api: PluginAPI, path: str, method: str = "GET"):
    for route_path, handler, methods in api.routes:
        if route_path == path and method in methods:
            return handler
    raise AssertionError(f"未注册路由 {method} {path}")


def _summary_payload() -> dict:
    return {
        "user_hash": "abc123",
        "diagnosis_version": "rule",
        "total_steps": 42,
        "overall_mastery": 0.712,
        "global_lvr": 0.083,
        "lvr_level": "low",
        "graph_version": 3,
        "domain_summary": [
            {"domain": "discrete_math", "mastery_avg": 0.75, "node_count": 24, "visited_count": 12}
        ],
        "last_active_node": "discrete_math:命题与联结词",
        "computed_at": "2026-08-01T07:00:00Z",
    }


# ---------------------------------------------------------------- manifest / 注册


def test_manifest_is_valid_and_matches_plugin_id():
    manifest, err = external.read_manifest(PLUGIN_DIR)
    assert err is None, err
    assert manifest is not None
    assert manifest["id"] == "tcn" == tcn_plugin.PLUGIN["id"]
    assert manifest["entry"] == "__init__.py"
    assert manifest["author"] == "竹渐官方"
    assert manifest["version"] == "0.3.1"
    assert manifest["permissions"] == ["ui_page", "events"]
    assert manifest["settings"] == []


def test_register_declares_expected_routes_and_pages():
    api = _api()
    routes = {(path, method) for path, _handler, methods in api.routes for method in methods}
    assert ("/summary", "GET") in routes
    assert ("/gaps", "GET") in routes
    assert ("/vulnerabilities", "GET") in routes
    assert ("/lvr", "GET") in routes
    assert ("/selfcheck", "GET") in routes
    assert ("/sync-status", "GET") in routes
    # 默认绑定后不再暴露手填 user_hash / API Key 的写接口
    assert not any(method == "POST" for _path, method in routes)

    page_names = [page["name"] for page in api.pages]
    assert page_names == ["overview", "domains", "gaps", "vulnerabilities", "lvr"]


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


# ---------------------------------------------------------------- 云端路由：成功与错误映射


def test_summary_route_uses_cloud_bridge(monkeypatch):
    called: list = []
    monkeypatch.setattr(cloud, "fetch_summary", lambda: called.append("summary") or _summary_payload())
    data = _route(_api(), "/summary")()
    assert called == ["summary"]
    assert data["overall_mastery_pct"] == "71.2%"
    assert data["global_lvr_text"] == "0.083"
    assert data["total_steps_text"] == "42"
    assert data["lvr_level_text"] == "轻度（low）"
    assert data["domains"] == [
        {
            "title": "discrete_math",
            "subtitle": "掌握度 75.0% · 已访问 12/24 个节点",
            "badge": "75.0%",
        }
    ]


def test_gaps_route_passes_limit_and_threshold(monkeypatch):
    seen: dict = {}

    def fake_gaps(*, limit, threshold):
        seen.update({"limit": limit, "threshold": threshold})
        return {
            "mastery_threshold": 0.6,
            "total_gaps": 1,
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

    monkeypatch.setattr(cloud, "fetch_summary", lambda: _summary_payload())
    monkeypatch.setattr(cloud, "fetch_gaps", fake_gaps)
    out = _route(_api(), "/gaps")()
    assert seen == {"limit": 50, "threshold": 0.6}
    assert out["total_text"] == "1"
    assert out["items"][0]["title"] == "集合与基本运算"
    assert out["items"][0]["badge"] == "45.0%"


def test_gaps_route_hides_default_nodes_when_profile_is_empty(monkeypatch):
    def fail_gaps(**kwargs):  # pragma: no cover - 空画像不应再请求 gaps
        raise AssertionError("空画像不应调用 fetch_gaps")

    monkeypatch.setattr(
        cloud,
        "fetch_summary",
        lambda: {
            "user_hash": "abc",
            "total_steps": 0,
            "overall_mastery": None,
            "global_lvr": 0.0,
            "lvr_level": "normal",
            "domain_summary": [],
        },
    )
    monkeypatch.setattr(cloud, "fetch_gaps", fail_gaps)
    out = _route(_api(), "/gaps")()
    assert out["items"] == []
    assert out["total_text"] == "暂无记录"


def test_cloud_error_maps_to_502_with_readable_message(monkeypatch):
    def boom():
        raise cloud.CloudError("尚未登录竹渐账号：请先用竹渐账号登录")

    monkeypatch.setattr(cloud, "fetch_summary", boom)
    with pytest.raises(AppError) as exc_info:
        _route(_api(), "/summary")()
    assert exc_info.value.status_code == 502
    assert exc_info.value.code == "TCN_CLOUD_UNAVAILABLE"
    assert "尚未登录竹渐账号" in exc_info.value.message


def test_bridge_unavailable_maps_to_503(monkeypatch):
    def boom():
        raise cloud.CloudUnavailable("当前插件运行在隔离沙箱中")

    monkeypatch.setattr(cloud, "fetch_summary", boom)
    with pytest.raises(AppError) as exc_info:
        _route(_api(), "/summary")()
    assert exc_info.value.status_code == 503
    assert exc_info.value.code == "TCN_BRIDGE_UNAVAILABLE"


def test_selfcheck_returns_probe_result(monkeypatch):
    monkeypatch.setattr(
        cloud, "probe", lambda: {"ok": True, "mode": "zhixu-cloud", "logged_in": True, "domains": 2}
    )
    monkeypatch.setattr(tcn_sync, "status_text", lambda: "已上报 0 条")
    assert _route(_api(), "/selfcheck")() == {
        "ok": True,
        "mode": "zhixu-cloud",
        "logged_in": True,
        "domains": 2,
        "作答同步": "已上报 0 条",
    }


# ---------------------------------------------------------------- cloud 纯逻辑


def test_probe_returns_only_user_facing_fields(monkeypatch):
    def boom():
        raise cloud.CloudUnavailable("沙箱不可用")

    monkeypatch.setattr(cloud, "_load_bridge", boom)
    out = cloud.probe()
    assert set(out) == {"登录状态", "TCN 服务", "提示"}
    assert out["登录状态"] == "无法读取"
    # 不向用户暴露内部字段 / 英文键
    for forbidden in ("mode", "zhixu_base_url", "logged_in", "zhixu-cloud", "沙箱"):
        assert forbidden not in str(out)


def test_friendly_hint_maps_internal_errors():
    assert "登录" in cloud._friendly_hint("竹渐登录已失效，请重新登录竹渐账号后重试（HTTP 401）")
    assert "登录" in cloud._friendly_hint("尚未登录竹渐账号：请先用竹渐账号登录")
    assert "TCN 学习档案" in cloud._friendly_hint("TCN 用户哈希未初始化，请检查 User 模型迁移")
    assert "超时" in cloud._friendly_hint("请求竹渐云端超时（>6.5s），请稍后重试")
    assert "TCN 服务暂时不可用" in cloud._friendly_hint("竹渐云端 TCN 服务暂不可用（HTTP 503）")
    assert "网络" in cloud._friendly_hint("无法连接竹渐云端服务（http://x）")
    assert "暂时不可用" in cloud._friendly_hint("random internal error")


def test_overview_text_for_new_and_existing_users():
    assert "还没有" in cloud._overview_text({"domain_summary": [], "total_steps": 0})
    text = cloud._overview_text(
        {"domain_summary": [{"domain": "math"}], "total_steps": 12, "overall_mastery": 0.712}
    )
    assert "1 个学科领域" in text and "12 步" in text and "71.2%" in text


def test_format_http_error_mentions_common_codes():
    assert "登录已失效" in cloud._format_http_error(401, "x")
    assert "HTTP 503" in cloud._format_http_error(503, "TCN 引擎不可达")
    assert "TCN 引擎不可达" in cloud._format_http_error(503, "TCN 引擎不可达")
    assert "请求太频繁" in cloud._format_http_error(429, "")
    assert "获取 TCN 数据失败" in cloud._format_http_error(502, "TCN 摘要服务异常: timeout")
    assert "HTTP 500" in cloud._format_http_error(500, "")


def test_detail_of_parses_str_and_list():
    class FakeResp:
        def __init__(self, data=None, text=""):
            self._data = data
            self.text = text

        def json(self):
            if self._data is None:
                raise ValueError("no json")
            return self._data

    assert cloud._detail_of(FakeResp({"detail": "错误"})) == "错误"
    assert cloud._detail_of(FakeResp({"detail": [{"msg": "字段缺失"}]})) == "字段缺失"
    assert cloud._detail_of(FakeResp(None, "<html>500</html>")) == "<html>500</html>"
    assert cloud._detail_of(FakeResp({"other": 1})) == ""




# ---------------------------------------------------------------- 本地作答同步（tcn_sync）


_NODES = [
    {
        "id": "higher_math:实数与极限",
        "domain": "higher_math",
        "node_name": "实数与极限",
        "aliases": {tcn_sync._norm("实数与极限"), tcn_sync._norm("higher_math:实数与极限")},
    },
    {
        "id": "math:集合与基本运算",
        "domain": "math",
        "node_name": "集合与基本运算",
        "aliases": {
            tcn_sync._norm("集合与基本运算"),
            tcn_sync._norm("集合的概念与基本运算"),
            tcn_sync._norm("math:集合与基本运算"),
        },
    },
]


def test_match_node_exact_and_alias():
    node = tcn_sync.match_node(["实数与极限"], _NODES)
    assert node and node["id"] == "higher_math:实数与极限"
    # 题目标签写成展示名也能命中 id 后缀别名
    node2 = tcn_sync.match_node(["集合的概念与基本运算"], _NODES)
    assert node2 and node2["id"] == "math:集合与基本运算"


def test_match_node_prefers_document_domain_and_returns_none_when_unknown():
    node = tcn_sync.match_node(["集合与基本运算"], _NODES, preferred_domain="math")
    assert node and node["domain"] == "math"
    assert tcn_sync.match_node(["完全无关的标签"], _NODES) is None
    assert tcn_sync.match_node([], _NODES) is None


def test_answer_event_enqueues_only_gradable_statuses(monkeypatch):
    monkeypatch.setattr(tcn_sync, "_ensure_worker", lambda api: None)
    tcn_sync.reset_stats()
    try:
        tcn_sync.handle_answer_graded(None, {"question_id": "q1", "status": "correct", "session_id": "s1"})
        tcn_sync.handle_answer_graded(None, {"question_id": "q2", "status": "pending"})
        tcn_sync.handle_answer_graded(None, {"question_id": "", "status": "wrong"})
        snap = tcn_sync.status_snapshot()
        assert snap["queued"] == 1
        assert snap["last_status"] == "correct"
        # 清掉测试入队的任务，避免影响其它用例
        while not tcn_sync._QUEUE.empty():
            tcn_sync._QUEUE.get_nowait()
            tcn_sync._QUEUE.task_done()
    finally:
        tcn_sync.reset_stats()


def test_status_text_mentions_missing_api_key(monkeypatch):
    tcn_sync.reset_stats()
    monkeypatch.delenv("TCN_API_KEY", raising=False)
    text = tcn_sync.status_text()
    assert "已上报 0 条" in text
    assert "未配置 TCN_API_KEY" in text
    monkeypatch.setenv("TCN_API_KEY", "x")
    assert "未配置 TCN_API_KEY" not in tcn_sync.status_text()
    tcn_sync.reset_stats()


# ---------------------------------------------------------------- 视图函数


def test_summary_view_marks_empty_profile_as_no_records():
    out = views.summary_view({"overall_mastery": None, "domain_summary": "x", "total_steps": True})
    assert out["has_records"] is False
    assert out["overall_mastery_pct"] == "暂无记录"
    assert out["global_lvr_text"] == "—"
    assert out["total_steps_text"] == "0"
    assert out["domains"] == []
    assert views.summary_view(None)["has_records"] is False
    # 有记录后恢复正常数值展示
    with_data = views.summary_view(_summary_payload())
    assert with_data["has_records"] is True
    assert with_data["overall_mastery_pct"] == "71.2%"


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
    assert views.lvr_view({"lvr_level": "normal"})["lvr_level_text"] == "正常（normal）"
