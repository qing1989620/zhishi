# TCN 学情插件（`tcn`）

知拾 C 端官方插件包源：在客户端里查看 TCN 认知诊断学情，并把作答结果回传给 TCN。
接口口径来自 `TCN_API.md`（v2.0，2026-08-01）。

## 功能与页面

| 页面（`/plugins/tcn/page/<name>`） | 侧栏分组 | 内容 | 对应 TCN 接口 |
|---|---|---|---|
| `overview` TCN 学情总览 | 学习 | 综合掌握度、先修违反率 LVR、累计作答步数；自检按钮 | `GET /v1/user/summary/{user_hash}`、`GET /health` |
| `domains` 学科领域掌握度 | 插件页面 | `domain_summary` 各领域平均掌握度与节点访问情况 | `GET /v1/user/summary/{user_hash}` |
| `gaps` 知识薄弱点 | 插件页面 | 低掌握度节点（`limit=50, threshold=0.6`） | `GET /v1/user/gaps/{user_hash}` |
| `vulnerabilities` 知识脆弱点 | 插件页面 | 高掌握度但前置薄弱的节点（`limit=50, threshold=0.7`） | `GET /v1/user/vulnerabilities/{user_hash}` |
| `lvr` 先修预警 | 插件页面 | LVR 等级与先修偏序违反明细（`limit=10`） | `GET /v1/user/lvr_alert/{user_hash}` |
| `predict` 作答回传 | 插件页面 | 表单提交一次作答结果（`correct` / `incorrect`） | `POST /v1/user/predict` |

全部是 C2 声明式页面（只声明 `ui_page` 权限），插件不写前端代码、不依赖 `src.plugins.*` 内部实现，
只用到 `from src.core.errors import AppError`（explicit 子进程沙箱也提供最小 shim）。

## 绑定配置（页面内表单「绑定 TCN 学习者」）

总览页 `overview` 底部有 C2 表单，提交到插件自己的 `POST /settings`，保存到
`api.state["settings"]`（当前登录账号的用户目录 `plugins/tcn/state.json`，设备级、按账号隔离）：

| 字段 | 说明 |
|---|---|
| `user_hash` | TCN 侧用户唯一标识，如 `student_001`；必填 |
| `api_key` | 服务端要求 `X-Api-Key` 请求头时填写；**留空表示保留原值**（不会被清空） |
| `base_url` | TCN 服务地址；留空表示保留原值 / 默认 `http://47.82.118.95:8001` |

超时固定上限 4 秒（`0.5–4` 秒区间，给沙箱 5 秒 / 前端 8 秒超时留余量）。

> 为什么不用宿主设置页（`plugin.json` 的 `settings`）：预装 official 插件把配置写在
> `storage/plugins/<id>/config.json`，而 `external._preinstall_repair_reason()` 计算
> 目录摘要时没有 `skip_config=True`，新增 `config.json` 会被判成「与台账不一致」并
> 自愈覆盖，配置在下次启动 / reload 时丢失（host 侧问题，已在联调中复现）。
> 改用 `api.state` 后配置存在用户目录，不随插件代码目录被覆盖。为此插件声明了
> `plugin_data` 权限（`ui_page` 之外的唯一权限）。

> 文档口径：用户查询接口无需认证、`POST /v1/user/predict` 的 `api_key` 可传空串。
> 实际线上 TCN（2026-12-15 实测）用户接口返回 401 `X-Api-Key header is required`，
> 所以插件在配置了 `api_key` 时会自动带 `X-Api-Key` 头；没配置时按文档口径直接请求。

## 本机路径

- 插件源目录：`backend/official_plugins/tcn/`
- 打 zip（复用仓库脚本，可复现 sha256）：

  ```bash
  python scripts/build_official_plugin.py tcn
  # 输出 dist/official_plugins/tcn-0.1.0.zip 与 sha256
  ```

- 本地开发后端从源码加载时，`backend/official_plugins/tcn/` 会在启动时被预装为
  `official` 插件（`storage/plugins/tcn/`）。如果要用 zip 走“手动导入”路径，先把
  官方包源目录指到空目录（或临时移走该目录）再起后端，避免同 id 冲突：

  ```bash
  ZHISHI_OFFICIAL_PLUGINS_DIR=/tmp/empty-official zhishi-backend ...
  ```

## 安装 zip（开发后端）

```bash
# 登录拿 Cookie（示例端口 17793）
curl -c cookies.txt -X POST "http://127.0.0.1:17793/api/v1/auth/zhixu/login" \
  -H "Content-Type: application/json" \
  -d '{"username":"2426152635@qq.com","password":"***"}'

# 带 sha256 安装 → trust=verified（进程内，可用受信能力，打包版也能跑）
curl -b cookies.txt -F "file=@dist/official_plugins/tcn-0.1.0.zip" \
  -F "sha256=$(sha256sum dist/official_plugins/tcn-0.1.0.zip | cut -d' ' -f1)" \
  "http://127.0.0.1:17793/api/v1/system/plugins/install"

# 不带 sha256 → trust=explicit（子进程沙箱；开发后端可用，Windows 安装版/Android 会 fail-closed）
curl -b cookies.txt -F "file=@dist/official_plugins/tcn-0.1.0.zip" \
  "http://127.0.0.1:17793/api/v1/system/plugins/install"

# 检查状态：state=ready, enabled=true, routes/pages 正确
curl -b cookies.txt "http://127.0.0.1:17793/api/v1/system/plugins"
```

页面入口：`http://127.0.0.1:17793/plugins/tcn/page/overview`（需已登录）。

## 错误与降级

- 未绑定 `user_hash` → 接口返回 `503`（`code=TCN_NOT_CONFIGURED`），卡片/列表显示错误态与重试；
- TCN 不可达 / 超时 / 返回非 2xx → 接口返回 `502`（`code=TCN_REQUEST_FAILED`），文案区分鉴权、
  超时、404、429 与 5xx；错误写入插件日志（`GET /api/v1/system/plugins/tcn/logs`）；
- 单页多个 `stat` 会并发请求同一个只读接口，客户端有 15 秒短缓存（`predict` 成功后会清该用户缓存）；
- 本版**未做**：知识图谱可视化（需 C6，不在本次只读 C2 范围）、`GET /v1/user/report`（文档未给出
  响应结构）、TCN 文档之外的新接口（`/v1/user/learning/*`、`/v1/user/register` 等）。

## 测试

```bash
cd backend
../.venv/Scripts/python.exe -m pytest tests/test_plugin_tcn.py -q
```
