# TCN 学情插件（`tcn`）

知拾 C 端官方插件包源：登录竹渐账号后直接查看自己的 TCN 认知诊断学情。
**默认绑定、零配置**：插件通过本地后端保存的竹渐登录态，调用云端 zhixu 的 KT 代理接口，
`user_hash` 和 TCN 服务密钥都由服务端处理，用户不需要填写任何配置。

## 功能与页面

| 页面（`/plugins/tcn/page/<name>`） | 侧栏分组 | 内容 | 云端接口（Bearer 登录态） |
|---|---|---|---|
| `overview` TCN 学情总览 | 学习 | 综合掌握度、先修违反率 LVR、累计作答步数；自检按钮 | `GET /api/v1/kt/summary` |
| `domains` 学科领域掌握度 | 插件页面 | `domain_summary` 各领域平均掌握度与节点访问情况 | `GET /api/v1/kt/summary` |
| `gaps` 知识薄弱点 | 插件页面 | 低掌握度节点（`limit=50, threshold=0.6`） | `GET /api/v1/kt/gaps` |
| `vulnerabilities` 知识脆弱点 | 插件页面 | 高掌握度但前置薄弱的节点（`limit=50`） | `GET /api/v1/kt/vulnerabilities` |
| `lvr` 先修预警 | 插件页面 | LVR 等级与先修偏序违反明细（`limit=10`） | `GET /api/v1/kt/lvr-alert` |

页面全部是 C2 声明式页面（只声明 `ui_page` 权限），插件不写前端代码。

## 默认绑定的实现（`cloud.py`）

- 登录态：本地后端 `zhixu_accounts` 表里的 `access_token`（`src.services.sync._access_token`）；
- 云端地址：`config.zhixu_base_url`（`config.yml` 的 `zhixu.base_url`，测试服 `http://111.231.255.88:8769`）；
- 调用：`httpx.Client` 带 `Authorization: Bearer <token>` 请求 `/api/v1/kt/*`，超时 6.5s；只读结果有 10 秒内存短缓存（同页 3 个 stat 只打一次云端）；
- 云端 zhixu 用该账号的 `user_hash` + 服务端 `TCN_API_KEY` 去请求 TCN，返回与 TCN 文档同构的响应；
- 因此 `TCN_API_KEY` 不需要也不应该下发到客户端；`GET /v1/user/*` 的 `X-Api-Key` 口径由 zhixu 服务端负责。

> 边界：这段桥接依赖宿主进程内的 `src.core.*` / `src.services.*`，只在 **official / verified /
> builtin（进程内）** 加载时可用。explicit 子进程沙箱里会返回 503
> `TCN_BRIDGE_UNAVAILABLE` 并提示改用官方/已验证方式安装。

## 错误与降级

- 空画像（`total_steps=0`、无领域汇总）→ 总览显示「暂无记录」并说明 TCN 仅覆盖高数/数学/物理/离散数学且需云端收到作答；薄弱点页不展示云端 `/kt/gaps` 对空画像返回的全图默认节点；
- 未登录 / 登录失效 / 云端 4xx/5xx / 超时 / 连不上 → 插件路由返回 `502`（`TCN_CLOUD_UNAVAILABLE`），
  卡片/列表显示错误态与重试；`selfcheck` 按钮始终返回 200 JSON，但只给用户看中文状态
  （登录状态 / TCN 服务 / 学情概览或提示），不暴露 `zhixu_base_url`、HTTP 码、`user_hash` 等内部字段；
- 错误写入插件日志（`GET /api/v1/system/plugins/tcn/logs`）；
- 本版**未做**：知识图谱可视化（需 C6）、手动点名作答回传（竹渐刷题交卷已由云端自动回传 TCN）、
  TCN 管理端接口（需控制台登录，不应放进客户端）。


## 本地刷题自动同步 TCN（`tcn_sync.py`）

> 配置了 `TCN_API_KEY` 时读接口也直连 TCN（避免云端 `/kt/summary` 对已写入学情返回 `overall_mastery: null` / 领域掌握度 0 的代理偏差）；未配置 Key 时读接口仍走云端 KT 代理。

订阅宿主 `answer.graded` 事件（manifest 声明 `events` 权限），后台线程处理、不阻塞判题：

1. 只上报 `correct` / `wrong`（`partial`、`pending` 忽略）；
2. 从当前账号本地库读 `global_questions.tags` 与题目所属资料；
3. 用云端 `/api/v1/kt/skill-graph` 节点清单把 tags 映射为 TCN 节点 ID（精确匹配 id 后缀 / 展示名，再包含匹配，优先资料所属 `tcn_domain`）；
4. `user_hash` 取云端 `/api/v1/kt/summary` 响应里的值；
5. 读环境变量 `TCN_API_KEY`（必填，服务密钥）和 `TCN_BASE_URL`（默认 `http://47.82.118.95:8001`），直连 `POST /v1/user/predict`；成功后清插件读缓存；
6. 本地直接运行时不需要改/部署任何云端服务；`TCN_API_KEY` 只从环境变量读取，不写日志、不入库、不进 git。

无法映射的情况（例如 OCR 题库 `tags` 为空、毛概等不在 TCN 图谱内的学科）记为 `skipped_no_node`，不会伪造节点写入。
排障接口：`GET /api/v1/plugins/tcn/sync-status`（queued / synced / skipped_no_node / failed / last_error）。

## 打包与安装

```bash
# 在仓库根执行：生成 dist/official_plugins/tcn-0.2.0.zip（可复现 sha256）
python scripts/build_official_plugin.py tcn
```

- 本地开发后端从源码加载时，`backend/official_plugins/tcn/` 会在启动时预装为 official 插件；
  更新源码后需删除 `storage/plugins/tcn/` 再重启（预装只在目录缺失/台账不一致时重装）。
- 用 zip 手动导入时把官方包源目录指到空目录再起后端，避免同 id 冲突：
  `ZHISHI_OFFICIAL_PLUGINS_DIR=/tmp/empty-official`。
- zip 安装带 `sha256` → `trust=verified`（进程内，默认绑定可用）；不带 `sha256` → `trust=explicit`
  （子进程沙箱，只能看到桥接不可用提示；Windows 安装版/Android 也会 fail-closed）。

## 测试

```bash
cd backend
../.venv/Scripts/python.exe -m pytest tests/test_plugin_tcn.py -q
```

测试用假 zhixu HTTP 服务验证过默认链路：未登录返回可读 502、写入 `zhixu_accounts` token 后
`summary/gaps/vulnerabilities/lvr` 均返回页面所需结构，`selfcheck` 返回登录与探测结果。
