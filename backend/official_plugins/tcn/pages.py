"""TCN 插件的 C2 声明式页面。

页面只使用 ``plugin-c2-page-api.md`` 里已实现的组件：
``heading`` / ``text`` / ``grid`` / ``stat`` / ``list``（动态数据源）/
``form`` / ``button`` / ``divider``。所有动态组件只读本插件自己的 GET 接口，
写操作只有一个 C2 表单 POST ``/predict``。
"""

from __future__ import annotations

PLUGIN_ID = "tcn"

#: 页面按钮动作必须是本插件前缀的完整路径。
SELFCHECK_PATH = f"/api/v1/plugins/{PLUGIN_ID}/selfcheck"

#: 插件的公共提示文案。
_HINT_MISSING_SETTINGS = (
    "数据来自 TCN 认知诊断服务。首次使用请先在下方「绑定 TCN 学习者」里填写 "
    "user_hash 并保存（如果服务端要求 X-Api-Key，再填写 API Key）；"
    "保存后切换页面或重新进入本页即可看到最新数据。"
)


def _source(route: str, *, items_path: str | None = None, params: dict | None = None) -> dict:
    source: dict = {"route": route, "method": "GET"}
    if items_path is not None:
        source["items_path"] = items_path
    if params:
        source["params"] = params
    return source


def _stat(route: str, value_path: str, label: str, params: dict | None = None) -> dict:
    return {
        "type": "stat",
        "source": _source(route, params=params),
        "value_path": value_path,
        "label": label,
    }


def _list(route: str, empty_text: str, *, params: dict | None = None) -> dict:
    return {
        "type": "list",
        "source": _source(route, items_path="items", params=params),
        "empty": empty_text,
        "item": {"title": "title", "subtitle": "subtitle", "badge": "badge"},
    }


def _selfcheck_button(label: str) -> dict:
    return {
        "type": "button",
        "label": label,
        "action": {"type": "route", "path": SELFCHECK_PATH, "method": "GET"},
    }


def _overview_layout() -> dict:
    return {
        "type": "grid",
        "columns": 1,
        "children": [
            {"type": "heading", "text": "TCN 学情总览", "level": 2},
            {"type": "text", "text": _HINT_MISSING_SETTINGS},
            {
                "type": "grid",
                "columns": 3,
                "children": [
                    _stat("/summary", "overall_mastery_pct", "综合掌握度"),
                    _stat("/summary", "global_lvr_text", "先修违反率 LVR"),
                    _stat("/summary", "total_steps_text", "累计作答步数"),
                ],
            },
            {"type": "divider"},
            {
                "type": "text",
                "text": (
                    "指标说明：综合掌握度 overall_mastery 为全部已学节点的平均掌握度；"
                    "先修违反率 LVR（Logical Violation Rate）越低越好，等级分为 "
                    "none 无违反 / low 轻度 / medium 中度 / high 严重；"
                    "累计作答步数 total_steps 是 TCN 已记录的作答次数。"
                    "领域明细见「学科领域掌握度」页，薄弱点、脆弱点与先修预警见对应页面。"
                ),
            },
            {
                "type": "form",
                "title": "绑定 TCN 学习者",
                "fields": [
                    {
                        "name": "user_hash",
                        "label": "TCN 用户标识 user_hash（必填）",
                        "type": "text",
                        "required": True,
                        "placeholder": "student_001",
                        "maxLength": 128,
                    },
                    {
                        "name": "api_key",
                        "label": "TCN API Key（服务端要求时填写，留空表示不修改）",
                        "type": "text",
                        "placeholder": "X-Api-Key 请求头的值",
                        "maxLength": 256,
                    },
                    {
                        "name": "base_url",
                        "label": "TCN 服务地址（留空不修改）",
                        "type": "text",
                        "placeholder": "http://47.82.118.95:8001",
                        "maxLength": 200,
                    },
                ],
                "submit": {
                    "label": "保存并绑定",
                    "route": "/settings",
                    "method": "POST",
                    "success_text": "已保存。请切换页面或重新进入本页以刷新 TCN 学情",
                    "reset": True,
                },
            },
            {"type": "text", "text": "遇到鉴权失败、连接超时或返回异常时，先点下面的按钮做一次自检："},
            _selfcheck_button("检查配置与 TCN 连接"),
        ],
    }


def _domains_layout() -> dict:
    return {
        "type": "grid",
        "columns": 1,
        "children": [
            {"type": "heading", "text": "学科领域掌握度", "level": 2},
            {
                "type": "text",
                "text": (
                    "来自 TCN 用户认知状态摘要的 domain_summary：每个领域展示平均掌握度"
                    "（mastery_avg）与已访问节点数 / 节点总数。"
                ),
            },
            _list("/summary", "暂无领域掌握度数据（请检查 user_hash 设置或稍后重试）"),
        ],
    }


def _gaps_layout() -> dict:
    return {
        "type": "grid",
        "columns": 1,
        "children": [
            {"type": "heading", "text": "知识薄弱点", "level": 2},
            {
                "type": "text",
                "text": (
                    "来自 TCN /v1/user/gaps：掌握度低于阈值（默认 0.6）的节点，"
                    "按掌握度从低到高展示；徽标为节点掌握度，副标题包含所属领域、"
                    "子节点数量与是否已访问。"
                ),
            },
            _stat("/gaps", "total_text", "薄弱点数量", params={"limit": "50"}),
            _list("/gaps", "暂无薄弱点数据", params={"limit": "50"}),
        ],
    }


def _vulnerabilities_layout() -> dict:
    return {
        "type": "grid",
        "columns": 1,
        "children": [
            {"type": "heading", "text": "知识脆弱点", "level": 2},
            {
                "type": "text",
                "text": (
                    "来自 TCN /v1/user/vulnerabilities：掌握度较高（默认高于 0.7）"
                    "但前置节点薄弱的节点。副标题列出脆弱度 fragility_score 与"
                    "薄弱的前置节点及其掌握度。"
                ),
            },
            _stat("/vulnerabilities", "total_text", "脆弱点数量", params={"limit": "50"}),
            _list("/vulnerabilities", "暂无脆弱点数据", params={"limit": "50"}),
        ],
    }


def _lvr_layout() -> dict:
    return {
        "type": "grid",
        "columns": 1,
        "children": [
            {"type": "heading", "text": "先修预警（LVR）", "level": 2},
            {
                "type": "text",
                "text": (
                    "来自 TCN /v1/user/lvr_alert：列出「后代节点已掌握、但先修节点未掌握」"
                    "的违例（parent → child，差距 gap 越大越需要先回溯补先修）。"
                ),
            },
            {
                "type": "grid",
                "columns": 2,
                "children": [
                    _stat("/lvr", "lvr_text", "全局 LVR"),
                    _stat("/lvr", "lvr_level_text", "预警等级"),
                ],
            },
            _list("/lvr", "暂无先修偏序违反记录", params={"limit": "10"}),
        ],
    }


def _predict_layout() -> dict:
    return {
        "type": "grid",
        "columns": 1,
        "children": [
            {"type": "heading", "text": "作答回传", "level": 2},
            {
                "type": "text",
                "text": (
                    "把一次作答结果提交给 TCN 推理接口 POST /v1/user/predict，"
                    "用于更新该用户的认知状态。current_node 必须是 TCN 图谱里的节点 ID，"
                    "格式为「domain:节点名」，例如 discrete_math:命题与联结词；"
                    "user_action 只能是 correct 或 incorrect。"
                ),
            },
            {
                "type": "form",
                "title": "提交一次作答结果",
                "fields": [
                    {
                        "name": "current_node",
                        "label": "知识节点 ID（domain:节点名）",
                        "type": "text",
                        "required": True,
                        "placeholder": "discrete_math:命题与联结词",
                        "maxLength": 200,
                    },
                    {
                        "name": "user_action",
                        "label": "作答结果",
                        "type": "select",
                        "required": True,
                        "options": ["correct", "incorrect"],
                    },
                    {
                        "name": "domain_id",
                        "label": "知识域 domain_id（可选）",
                        "type": "text",
                        "placeholder": "discrete_math",
                        "maxLength": 64,
                    },
                    {
                        "name": "step_index",
                        "label": "步骤序号 step_index（可选，默认 0）",
                        "type": "number",
                        "placeholder": "0",
                    },
                    {
                        "name": "session_id",
                        "label": "会话 ID session_id（可选）",
                        "type": "text",
                        "placeholder": "session-abc",
                        "maxLength": 128,
                    },
                ],
                "submit": {
                    "label": "提交给 TCN",
                    "route": "/predict",
                    "method": "POST",
                    "success_text": "已提交作答结果；回到总览页或重新进入页面即可看到更新后的学情",
                    "reset": True,
                },
            },
            {"type": "divider"},
            {"type": "text", "text": "提交失败或想确认配置时，点下面的按钮查看当前配置与 TCN 健康状态："},
            _selfcheck_button("检查配置与 TCN 连接"),
        ],
    }


def _add_page(api, name: str, layout: dict, *, title: str, icon: str, nav: str) -> None:
    """注册页面；兼容 explicit 子进程沙箱的 ``SandboxAPI.page``（当前不接受 nav 参数）。"""
    try:
        api.page(name, layout, title=title, icon=icon, nav=nav)
    except TypeError as exc:
        if "nav" not in str(exc):
            raise
        # 沙箱替身没有 nav 形参：按宿主默认分组 plugins 注册，页面本身不受影响。
        api.page(name, layout, title=title, icon=icon)


def register_pages(api) -> None:
    """按顺序注册页面（侧栏同插件内保持这个声明顺序）。"""
    _add_page(api, "overview", _overview_layout(), title="TCN 学情总览", icon="chart", nav="learning")
    _add_page(api, "domains", _domains_layout(), title="学科领域掌握度", icon="globe", nav="plugins")
    _add_page(api, "gaps", _gaps_layout(), title="知识薄弱点", icon="list", nav="plugins")
    _add_page(api, "vulnerabilities", _vulnerabilities_layout(), title="知识脆弱点", icon="zap", nav="plugins")
    _add_page(api, "lvr", _lvr_layout(), title="先修预警", icon="check", nav="plugins")
    _add_page(api, "predict", _predict_layout(), title="作答回传", icon="repeat", nav="plugins")
