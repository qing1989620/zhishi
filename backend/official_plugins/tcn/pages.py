"""TCN 插件的 C2 声明式页面。

页面只使用 ``plugin-c2-page-api.md`` 里已实现的组件：
``heading`` / ``text`` / ``grid`` / ``stat`` / ``list``（动态数据源）/
``button`` / ``divider``。所有动态数据都是只读 GET，数据来自当前登录账号的
云端 zhixu KT 接口（见 ``cloud.py``），用户无需填写 user_hash / API Key。
"""

from __future__ import annotations

PLUGIN_ID = "tcn"

#: 页面按钮动作必须是本插件前缀的完整路径。
SELFCHECK_PATH = f"/api/v1/plugins/{PLUGIN_ID}/selfcheck"

#: 插件的公共提示文案。
_HINT_AUTO_DATA = (
    "数据来自你当前登录的竹渐账号，会自动同步你的 TCN 学习画像，无需额外配置。"
    "若提示未登录或登录失效，请重新登录竹渐账号后再查看。"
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
            {"type": "text", "text": _HINT_AUTO_DATA},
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
                "type": "text",
                "text": (
                    "如果显示「暂无记录」：TCN 目前只覆盖 高等数学、数学、物理、离散数学 四个学科，"
                    "而且需要云端 TCN 真正收到你在这个账号下的作答（例如在竹渐网页端做这些学科的题、"
                    "或完成初始知识点自评）才会生成画像；本地刷题记录或不属于以上学科的题目不会计入 TCN。"
                ),
            },
            {"type": "text", "text": "想确认登录状态和云端连通性时，点下面按钮做一次自检："},
            _selfcheck_button("检查登录与 TCN 连接"),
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
                    "来自你的 TCN 用户认知状态摘要（domain_summary）：每个领域展示平均掌握度"
                    "（mastery_avg）与已访问节点数 / 节点总数；仅包含你正在学习的学科。"
                ),
            },
            _list("/summary", "暂无领域掌握度数据（开始做题或上传资料后会自动生成）"),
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
                    "掌握度低于阈值（默认 0.6）的节点，按掌握度从低到高展示；徽标为节点掌握度，"
                    "副标题包含所属领域、子节点数量与是否已访问。"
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
                    "掌握度较高（默认高于 0.7）但前置节点薄弱的节点。副标题列出脆弱度 "
                    "fragility_score 与薄弱的前置节点及其掌握度。"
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
                    "列出「后代节点已掌握、但先修节点未掌握」的违例（parent → child，"
                    "差距 gap 越大越需要先回溯补先修）。"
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
