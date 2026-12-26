# 知拾后端 API 文档

> 依据 `backend/src/` 实际代码整理（`main.py` + `api/*.py` + `schemas/*.py` + `services/*.py`），
> 所有路径、字段名、枚举值均来自源码，不是设计稿。
>
> 文档版本：随代码同步；如与运行中的实例不一致，以 `GET /openapi.json`（FastAPI 自动生成）为准。

---

## 目录

1. [概览](#1-概览)
2. [通用约定](#2-通用约定)（请求头 / 鉴权 / 错误格式 / SSE / 分页）
3. [端点总览](#3-端点总览)
4. [系统与健康检查](#4-系统与健康检查)
5. [鉴权 auth](#5-鉴权-auth)
6. [云同步 sync](#6-云同步-sync)
7. [知识库 kb](#7-知识库-kb)
8. [扫描件解析 parse](#8-扫描件解析-parse)
9. [题库 questions / materials](#9-题库-questions--materials)
10. [刷题 quiz](#10-刷题-quiz)
11. [单题辅导 tutor](#11-单题辅导-tutor)
12. [关卡学习 study-plans](#12-关卡学习-study-plans)
13. [对话 chat](#13-对话-chat)
14. [伴学 companion](#14-伴学-companion)
15. [笔记与分析 analytics / notes](#15-笔记与分析-analytics--notes)
16. [报告 / 针对训练 / Dashboard](#16-报告--针对训练--dashboard)
17. [提醒 / 计划 / 成就](#17-提醒--计划--成就)
18. [目标 / 今日任务 / 用户档案](#18-目标--今日任务--用户档案)
19. [系统设置 system](#19-系统设置-system)
20. [图片上传 uploads](#20-图片上传-uploads)
21. [后台作业 jobs](#21-后台作业-jobs)
22. [插件路由](#22-插件路由)
23. [附录：枚举值、SSE 事件速查、状态码](#23-附录枚举值sse-事件速查状态码)

---

## 1. 概览

| 项 | 值 |
| --- | --- |
| 服务地址 | 由部署决定，本文统一写作 `<服务器地址>`（同源部署时前端直接用相对路径，不需要拼地址） |
| API 前缀 | `/api/v1`（唯一例外：`GET /health`） |
| 协议 | HTTP/1.1 + JSON；长任务走 SSE / WebSocket |
| 框架 | FastAPI（`app = FastAPI(title="知拾", version="0.1.0")`） |
| 交互文档 | `GET /docs`（Swagger UI）、`GET /openapi.json` |
| CORS | `allow_origin_regex=".*"`，`allow_credentials=True`，方法/头全放开 |
| 前端产物 | 若存在 `frontend/dist`，非 `/api/*` 路径回落到 SPA（`index.html`） |

> 前端通过 `VITE_API_BASE` 或设置页里保存的「服务器地址」拼前缀；同一台机器部署时为空串（同源）。

---

## 2. 通用约定

### 2.1 请求头

> 下文中 `<服务器地址>` 是占位符，指实际部署的域名或 IP（含端口，若反代到非默认端口）。
> 前端与后端同源部署时直接用相对路径（`/api/v1/...`），不必拼地址。

**标准 JSON 请求（最常用）**

```http
GET /api/v1/kb/collections HTTP/1.1
Host: <服务器地址>
Cookie: zhishi_session=7f3c1e9a4b2d4c8e9f0a1b2c3d4e5f60
Accept: application/json
```

```http
POST /api/v1/quiz/sessions HTTP/1.1
Host: <服务器地址>
Cookie: zhishi_session=7f3c1e9a4b2d4c8e9f0a1b2c3d4e5f60
Content-Type: application/json
Origin: http://<服务器地址>
```

**文件上传（multipart/form-data）**

```http
POST /api/v1/kb/upload HTTP/1.1
Host: <服务器地址>
Cookie: zhishi_session=7f3c1e9a4b2d4c8e9f0a1b2c3d4e5f60
Content-Type: multipart/form-data; boundary=----WebKitFormBoundaryXk29f
Origin: http://<服务器地址>
```

**SSE 流式请求**

```http
POST /api/v1/chat HTTP/1.1
Host: <服务器地址>
Cookie: zhishi_session=7f3c1e9a4b2d4c8e9f0a1b2c3d4e5f60
Content-Type: application/json
Accept: text/event-stream
Origin: http://<服务器地址>
```

要点：

- **没有 `Authorization: Bearer`**。身份只靠 Cookie 会话。
- `Content-Type` 由浏览器/客户端按 body 类型设置；`multipart/form-data` 的 boundary 不要手写。
- 写操作（POST/PUT/PATCH/DELETE）**如果带 `Origin`，必须与 `Host` 同源**，否则 403（见 2.3）。
- 反代场景请透传 `X-Forwarded-Proto`（后端据此决定会话 Cookie 是否加 `Secure`）与 `X-Forwarded-For`（登录限流按它取客户端 IP）。

### 2.2 鉴权与会话

- 登录成功后下发 Cookie：

```http
Set-Cookie: zhishi_session=7f3c1e9a4b2d4c8e9f0a1b2c3d4e5f60; Max-Age=2592000; Path=/; HttpOnly; SameSite=Lax
```

| 属性 | 值 |
| --- | --- |
| 名称 | `zhishi_session` |
| 有效期 | 30 天（`SESSION_TTL_SECONDS = 30*24*3600`） |
| HttpOnly / SameSite | `HttpOnly` / `Lax` |
| Secure | 仅当 `X-Forwarded-Proto: https` 或本身是 https |

- 中间件保护所有 `/api/v1/**`：解析 Cookie → `request.state.user`；未登录返回 `401 {"detail": "未登录"}`。
- **公开白名单**（不需要登录）：

```
/api/v1/auth/status
/api/v1/auth/setup
/api/v1/auth/login
/api/v1/auth/zhixu/status
/api/v1/auth/zhixu/login
/api/v1/auth/zhixu/register
/api/v1/auth/zhixu/send-code
/api/v1/pwa-reset
```

- 登录失败限流：同一 `IP + 用户名` 连续失败后锁定 30 秒，期间返回 `429`。
- 多用户隔离：每个账号一套独立 SQLite 库（`data/users/<hash>/`），登录后后端自动切库。

### 2.3 错误格式

所有错误响应体统一为：

```json
{ "detail": "文档不存在" }
```

`detail` 是**字符串**（业务异常、校验失败、HTTPException 都归一成这一层，前端 `request()` 直接读 `detail` 展示）。

| 状态码 | 含义 | 典型 detail |
| --- | --- | --- |
| 400 | 参数/业务错误 | `"账号已初始化，请直接登录"`、`"学习路径还在生成中，稍等一下"` |
| 401 | 未登录 / 凭据错 | `"未登录"`、`"用户名或密码错误"` |
| 403 | 跨站写请求被拒 | `"跨站请求被拒绝"` |
| 404 | 资源不存在 | `"文档不存在"`、`"题目不存在"`、`"作业不存在或已过期"` |
| 409 | 资源冲突（同步等） | — |
| 422 | 请求体校验失败（Pydantic） | FastAPI 默认结构（`detail` 为数组） |
| 429 | 登录尝试过于频繁 | `"尝试过于频繁，请 28 秒后再试"` |
| 502 / 504 | 上游（zhixu / LLM / MinerU）失败或超时 | `"zhixu 未返回 access_token，请检查服务器地址是否正确"` |

> 注意：422 是 FastAPI 自带的校验错误，`detail` 是**数组**而非字符串；前端对 422 会退化成整段 JSON 文本。

### 2.4 SSE（Server-Sent Events）约定

所有流式接口返回 `Content-Type: text/event-stream`，并且后端会补两个头：

```http
Content-Type: text/event-stream
Cache-Control: no-cache, no-transform
X-Accel-Buffering: no
```

数据帧格式固定：

```
data: {"content":"你"}\n\n
data: {"content":"好"}\n\n
data: [DONE]\n\n
```

- 每一帧都是 `data: <单行 JSON>\n\n`；**结束时一定有一帧 `data: [DONE]`**（字面量，不是 JSON）。
- 事件类型靠 JSON 里的 `event` 字段区分；没有 `event` 字段的帧是「正文增量」（`content`）。
- 客户端必须按行缓冲（一个 chunk 可能切在 JSON 中间），只处理 `data:` 开头的行。

### 2.5 其他约定

| 项 | 约定 |
| --- | --- |
| ID | 字符串；SQLite 自增数字也会被转成 `"12"` 这类字符串 |
| 时间 | ISO 8601 字符串（`2025-01-08T09:30:00` / `...+00:00`），无时区后缀者为 UTC |
| 日期 | `YYYY-MM-DD`（`remind_date`、`due_date`、`for_date`） |
| 分页 | `page`（从 1 开始）+ `limit`；响应带 `total` |
| 图片引用 | 正文里的 `images/xxx.png` 会被后端改写成 `/api/v1/kb/documents/{doc_id}/images/xxx.png` |
| 附件 | 先 `POST /api/v1/uploads/image` 拿 `id`，再把 `id` 放进 `attachments: []` |

---

## 3. 端点总览

共 **19 个路由模块 + 插件动态路由**。下表路径均省略 `/api/v1` 前缀（`/health` 例外）。

| 模块 | 方法与路径 | 说明 |
| --- | --- | --- |
| 健康 | `GET /health` | 探活（无需登录） |
| auth | `GET /auth/status` | 是否已初始化 / 是否已登录 |
| auth | `POST /auth/setup` | 首次初始化管理员 |
| auth | `POST /auth/login` | 本地账号登录 |
| auth | `POST /auth/logout` | 退出（清会话） |
| auth | `GET /auth/me` | 当前用户名 |
| auth | `POST /auth/zhixu/login` | 云端账号登录（代理 zhixu） |
| auth | `POST /auth/zhixu/register` | 云端注册 |
| auth | `POST /auth/zhixu/send-code` | 发邮箱验证码 |
| auth | `GET /auth/zhixu/status` | 云端账号 / 网关状态 |
| sync | `POST /sync/push` | 手动推本地 outbox |
| sync | `POST /sync/pull` | 拉云端增量 |
| sync | `POST /sync/run` | push + pull 一轮 |
| sync | `GET /sync/status` | 同步状态 |
| sync | `POST /sync/pull-vectors` | 拉某本文档向量 |
| sync | `POST /sync/push-vectors` | 推某本文档向量 |
| kb | `GET /kb/collections` | 集合列表 |
| kb | `POST /kb/collections` | 新建集合 |
| kb | `PATCH /kb/collections/{collection_id}` | 改名/改描述 |
| kb | `POST /kb/upload` | 上传资料（PDF 异步解析） |
| kb | `GET /kb/documents` | 文档列表（分页） |
| kb | `GET /kb/documents/{doc_id}/status` | 解析状态 |
| kb | `DELETE /kb/documents/{doc_id}` | 删除文档 |
| kb | `POST /kb/documents/{doc_id}/reparse` | 重新解析 |
| kb | `GET /kb/tasks/active` | 全局进行中任务 |
| kb | `POST /kb/reindex` | 重建向量索引 |
| kb | `POST /kb/tasks/retry-blocked` | 重试等待 OCR 的资料 |
| kb | `POST /kb/tasks/retry` | 重试卡住的解析 |
| kb | `GET /kb/documents/{doc_id}/content` | 解析稿全文 / 元信息 |
| kb | `GET /kb/documents/{doc_id}/file` | 原始文件（二进制） |
| kb | `GET /kb/documents/{doc_id}/thumbnail` | 缩略图（PNG） |
| kb | `GET /kb/documents/{doc_id}/images` | 图床图片列表 |
| kb | `GET /kb/documents/{doc_id}/images/{filename}` | 图片二进制 |
| kb | `GET /kb/documents/{doc_id}/segments` | 分段列表 |
| kb | `GET /kb/documents/{doc_id}/pages` | 分页目录 |
| kb | `GET /kb/documents/{doc_id}/pages/{page_number}` | 单页正文 |
| kb | `GET /kb/documents/{doc_id}/export` | 导出书本包 zip |
| kb | `POST /kb/import` | 导入书本包 zip（后台作业） |
| kb | `GET /kb/documents/{doc_id}/learning-path` | 目录（章节） |
| kb | `POST /kb/documents/{doc_id}/learning-path` | 重新提取目录 |
| kb | `GET /kb/config` | 知识库能力配置 |
| kb | `GET /kb/groups` | 资料组列表 |
| kb | `POST /kb/groups` | 新建资料组 |
| kb | `GET /kb/groups/{group_id}` | 资料组详情 |
| kb | `PATCH /kb/groups/{group_id}` | 改资料组 |
| kb | `DELETE /kb/groups/{group_id}` | 解散资料组 |
| kb | `POST /kb/groups/{group_id}/documents` | 加入文档 |
| kb | `DELETE /kb/groups/{group_id}/documents/{document_id}` | 移出文档 |
| parse | `POST /parse/preview` | PDF → MinerU 解析预览（不落库） |
| parse | `POST /parse/import-md` | 导入已解析 markdown |
| parse | `POST /parse/import-zip` | 导入 md.zip |
| questions | `GET /questions` | 题目列表（带统计） |
| questions | `POST /questions/generate-from-pages` | 按页出题 |
| questions | `POST /questions/generate-whole-document` | 整本出题 |
| questions | `POST /questions/generate-stream` | 出题（SSE 进度） |
| questions | `GET /questions/jobs` | 运行中的出题任务 |
| questions | `WS /questions/jobs/{job_id}/stream` | 旁路观看出题 Agent |
| questions | `GET /questions/{question_id}` | 题目详情 |
| questions | `DELETE /questions?document_id=` | 按文档删题 |
| questions | `DELETE /questions/bulk` | 批量删题 |
| materials | `GET /materials` | 材料列表 |
| materials | `GET /materials/{material_id}` | 材料详情 |
| quiz | `POST /quiz/sessions` | 创建/续刷会话 |
| quiz | `GET /quiz/sessions/{session_id}` | 会话详情（含题目） |
| quiz | `POST /quiz/sessions/{session_id}/answers` | 提交答案（判题） |
| quiz | `POST /quiz/sessions/{session_id}/grade-all` | 统一结算 |
| quiz | `POST /quiz/sessions/{session_id}/progress` | 记录做题游标 |
| quiz | `POST /quiz/sessions/{session_id}/complete` | 结束会话 |
| quiz | `GET /quiz/sessions/{session_id}/results` | 本场结果 |
| quiz | `GET /quiz/sessions/recent/by-document/{document_id}` | 该文档最近未完成会话 |
| quiz | `GET /quiz/active-sessions` | 未答完会话列表 |
| quiz | `GET /quiz/session-history` | 最近会话历史 |
| quiz | `POST /quiz/grade` | 单题判题（不落会话） |
| quiz | `GET /quiz/questions/{question_id}/history` | 单题详情 + 历次作答 |
| quiz | `GET /quiz/questions/{question_id}/notes` | 该题「做题思路」 |
| quiz | `POST /quiz/questions/{question_id}/notes` | 追加「做题思路」 |
| tutor | `POST /tutor/sessions` | 建辅导会话 |
| tutor | `GET /tutor/sessions/{session_id}` | 辅导会话 |
| tutor | `POST /tutor/sessions/{session_id}/messages` | 发消息（可 SSE） |
| study-plans | `POST /study-plans` | 生成关卡学习路径 |
| study-plans | `GET /study-plans` | 计划列表 |
| study-plans | `GET /study-plans/{plan_id}` | 计划详情（含当前题） |
| study-plans | `GET /study-plans/{plan_id}/history` | 本章学习记录 |
| study-plans | `POST /study-plans/{plan_id}/remembered` | 「我记住了」→ 开始本关 |
| study-plans | `POST /study-plans/{plan_id}/answer` | 判题 + 重排队列 |
| study-plans | `POST /study-plans/{plan_id}/stuck` | 「我卡住了」 |
| study-plans | `POST /study-plans/{plan_id}/doubts` | 答疑回写 |
| study-plans | `POST /study-plans/{plan_id}/ask` | 「我有疑惑」提问 |
| study-plans | `POST /study-plans/{plan_id}/reset` | 重来本关 |
| chat | `POST /chat` | 发消息（可 SSE，含 Tina 全部卡片事件） |
| chat | `GET /chat/history` | 会话消息 |
| chat | `GET /chat/sessions` | 会话列表 |
| chat | `DELETE /chat/sessions/{session_id}` | 删会话 |
| chat | `POST /chat/sessions/{session_id}/quiz-context` | 记录「在刷哪题」 |
| chat | `POST /chat/sessions/{session_id}/study-context` | 记录「在学哪关」 |
| companion | `POST /companion/chat` | 陪读对话（SSE） |
| companion | `GET /companion/sessions/{document_id}` | 陪读历史 |
| analytics | `GET /analytics/stats` | 学习总览 |
| analytics | `GET /analytics/tag-stats` | 知识点/题型正确率 |
| analytics | `GET /analytics/activity` | 活跃时长 |
| analytics | `POST /analytics/activity` | 上报活跃秒数 |
| analytics | `GET /analytics/streak` | 连学天数 + 热力图 |
| analytics | `POST /analytics/learning-report` | 生成学习报告 |
| notes | `POST /notes` | 新建笔记 |
| notes | `GET /notes` | 笔记列表 |
| notes | `GET /notes/{note_id}` | 笔记详情 |
| notes | `PATCH /notes/{note_id}` | 更新笔记 |
| notes | `DELETE /notes/{note_id}` | 删除笔记 |
| notes | `POST /notes/tips` | 保存 tip |
| notes | `GET /notes/tips/{document_id}` | 某文档 tip 列表 |
| notes | `GET /notes/tip-tags` | tip 标签云 |
| notes | `GET /notes/folders` | 文件夹列表 |
| notes | `POST /notes/folders` | 新建文件夹 |
| learning | `POST /reports/generate` | 生成学习报告（同 analytics） |
| learning | `GET /reports` | 报告列表 |
| learning | `GET /reports/latest` | 最新报告 |
| learning | `GET /reports/{report_id}` | 报告详情 |
| learning | `POST /training/targeted/start` | 开始针对训练 |
| learning | `GET /training/targeted/reports/{report_id}/active-session` | 该报告的进行中训练 |
| learning | `GET /training/targeted/sessions/{session_id}` | 续做训练 |
| learning | `POST /training/targeted/tutor/{agent_session_id}` | 训练教练对话 |
| learning | `GET /dashboard/suggestions` | 首页建议 |
| tracking | `GET /reminders` | 提醒列表 |
| tracking | `POST /reminders` | 新建提醒 |
| tracking | `PATCH /reminders/{reminder_id}` | 更新提醒 |
| tracking | `DELETE /reminders/{reminder_id}` | 删除提醒 |
| tracking | `GET /plans` | 学习计划列表 |
| tracking | `POST /plans` | 新建计划 |
| tracking | `DELETE /plans/{plan_id}` | 删除计划 |
| tracking | `GET /plans/tasks/month` | 按月查任务 |
| tracking | `POST /plans/{plan_id}/tasks` | 新建计划任务 |
| tracking | `PATCH /plans/tasks/{task_id}` | 更新任务 |
| tracking | `DELETE /plans/tasks/{task_id}` | 删除任务 |
| tracking | `GET /achievements` | 成就列表 |
| tasks | `GET /me/goal` | 当前目标 |
| tasks | `PUT /me/goal` | 设置目标 |
| tasks | `GET /tasks/today` | 今日任务 |
| tasks | `POST /tasks/today/ensure` | 补齐今日任务 |
| tasks | `GET /tasks/history` | 任务历史 |
| tasks | `POST /tasks/{task_id}/restore` | 恢复已完成任务 |
| onboarding | `GET /me/profile` | 用户档案 |
| onboarding | `PUT /me/profile` | 更新档案 |
| onboarding | `GET /onboarding/session` | 引导会话状态 |
| system | `GET /system/mineru` | MinerU 设置 |
| system | `PUT /system/mineru` | 保存 MinerU 设置 |
| system | `POST /system/mineru/install` | 一键安装 MinerU |
| system | `GET /system/mineru/install/status` | 安装进度 |
| system | `POST /system/mineru/release` | 释放 mineru 进程 |
| system | `GET /system/llm` | LLM 配置 |
| system | `PUT /system/llm` | 保存 LLM 配置 |
| system | `GET /system/ocr` | 当前 OCR 走哪条路 |
| system | `GET /system/plugins` | 插件状态总览 |
| system | `PUT\|PATCH /system/plugins/{plugin_id}` | 启停插件 |
| system | `GET /system/plugins/{plugin_id}/config` | 读插件设置 |
| system | `PUT /system/plugins/{plugin_id}/config` | 存插件设置 |
| system | `POST /system/plugins/install` | 安装插件（zip / 本机目录） |
| system | `DELETE /system/plugins/{plugin_id}` | 卸载外部插件 |
| system | `POST /system/plugins/reload` | 重载插件 |
| system | `GET /system/skills` | skill 列表 |
| system | `GET /system/skills/{skill_id}` | skill 原文 |
| system | `GET /system/prompts` | 提示词列表 |
| system | `GET /system/prompts/{category}/{name}` | 提示词原文 |
| uploads | `POST /uploads/image` | 上传图片（对话/答题） |
| uploads | `GET /uploads/{name}` | 取图片 |
| uploads | `GET /uploads/stats` | 缓存用量 |
| uploads | `POST /uploads/cleanup` | 清理旧图片 |
| jobs | `GET /jobs` | 作业列表 |
| jobs | `GET /jobs/{job_id}` | 作业详情 |
| plugins | `GET/POST /plugins/english/**` | 英语插件路由（见第 22 节） |

---

## 4. 系统与健康检查

### 4.1 `GET /health`

探活。**不需要登录，也没有 `/api/v1` 前缀。**

```http
GET /health HTTP/1.1
Host: <服务器地址>
```

```json
{
  "status": "ok",
  "uptime_seconds": 4213,
  "max_concurrency": 4
}
```

### 4.2 `GET /api/v1/pwa-reset`

返回一段 HTML，清 Service Worker + CacheStorage 后跳回首页（`include_in_schema=False`）。响应头带
`Cache-Control: no-cache, no-store, must-revalidate` 与 `Clear-Site-Data: "cache", "storage"`。

---

## 5. 鉴权 auth

前缀 `/api/v1/auth`。除 `status` / `setup` / `login` / `zhixu/*` 外都需要会话。

### 5.1 `GET /auth/status`

```http
GET /api/v1/auth/status HTTP/1.1
Host: <服务器地址>
Cookie: zhishi_session=7f3c1e9a4b2d4c8e9f0a1b2c3d4e5f60
```

```json
{
  "configured": true,
  "authenticated": true,
  "username": "alice"
}
```

未登录时 `authenticated: false`、`username: null`（本接口不会 401）。

### 5.2 `POST /auth/setup`

首次初始化管理员。已初始化再调 → `400 {"detail":"账号已初始化，请直接登录"}`。
`username` 3–64 字符，`password` 6–128 字符。

```http
POST /api/v1/auth/setup HTTP/1.1
Host: <服务器地址>
Content-Type: application/json

{"username": "alice", "password": "s3cret-pass"}
```

```http
HTTP/1.1 200 OK
Content-Type: application/json
Set-Cookie: zhishi_session=...; Max-Age=2592000; Path=/; HttpOnly; SameSite=Lax
```

```json
{ "ok": true, "username": "alice" }
```

### 5.3 `POST /auth/login`

```http
POST /api/v1/auth/login HTTP/1.1
Host: <服务器地址>
Content-Type: application/json

{"username": "alice", "password": "s3cret-pass"}
```

成功：

```json
{ "ok": true, "username": "alice" }
```

失败：

```json
{ "detail": "用户名或密码错误" }          // 401
{ "detail": "尝试过于频繁，请 28 秒后再试" } // 429
```

### 5.4 `POST /auth/logout`

```http
POST /api/v1/auth/logout HTTP/1.1
Cookie: zhishi_session=...
```

```json
{ "ok": true }
```

响应同时带 `Set-Cookie: zhishi_session=""; ... Max-Age=0` 清 Cookie。

### 5.5 `GET /auth/me`

```json
{ "username": "alice" }
```

未登录 `401 {"detail":"未登录"}`。

### 5.6 `POST /auth/zhixu/login`

用云端（zhixu）账号登录：拿 JWT + LLM 网关 key 存本地，**同时建立本地会话**。
成功后会自动跑一次同步 bootstrap（拉云端全量 + 补推本地历史）。

```http
POST /api/v1/auth/zhixu/login HTTP/1.1
Host: <服务器地址>
Content-Type: application/json

{"username": "alice@example.com", "password": "s3cret-pass"}
```

```json
{
  "ok": true,
  "username": "alice@example.com",
  "zhixu": true,
  "email": "alice@example.com",
  "base_url": "https://api.zhixu.example.com",
  "gateway": true
}
```

| 失败场景 | 响应 |
| --- | --- |
| 邮箱/密码错 | `400 {"detail":"邮箱或密码错误"}` |
| 连不上 zhixu | `502`，`detail` 透传上游 |
| 超时 | `504` |
| 未返回 access_token | `502 {"detail":"zhixu 未返回 access_token，请检查服务器地址是否正确"}` |
| 频率限制 | `429` |

### 5.7 `POST /auth/zhixu/register`

```http
POST /api/v1/auth/zhixu/register HTTP/1.1
Content-Type: application/json

{"email": "alice@example.com", "password": "s3cret-pass", "verification_code": "381920"}
```

```json
{
  "ok": true,
  "email": "alice@example.com",
  "user": { "id": "u_10231", "email": "alice@example.com" }
}
```

`user` 原样透传 zhixu 的返回；失败一律 `400`（`detail` 为 zhixu 给的中文提示）。

### 5.8 `POST /auth/zhixu/send-code`

```http
POST /api/v1/auth/zhixu/send-code HTTP/1.1
Content-Type: application/json

{"email": "alice@example.com"}
```

```json
{ "ok": true, "email": "alice@example.com", "detail": "验证码已发送", "result": { "expires_in": 600 } }
```

`result` 原样透传 zhixu 的返回（不同版本字段可能不同）。

### 5.9 `GET /auth/zhixu/status`

只读本地表，**不发网络请求**。

```json
{
  "configured": true,
  "base_url": "https://api.zhixu.example.com",
  "logged_in": true,
  "email": "alice@example.com",
  "account_base_url": "https://api.zhixu.example.com",
  "stale": false,
  "gateway_ready": true,
  "llm_base_url": "https://api.zhixu.example.com/v1",
  "api_key_hint": "sk-zhix****a1b2"
}
```

`stale: true` 表示「配置里的服务器地址换了，但当前 token 是旧地址签发的」→ 前端提示重新登录。

---

## 6. 云同步 sync

前缀 `/api/v1/sync`。契约见 `docs/architecture/zhixu-sync-contract.md`。离线优先：本地永远先写库，同步失败只记 outbox。

### 6.1 `GET /sync/status`

```http
GET /api/v1/sync/status HTTP/1.1
Cookie: zhishi_session=...
```

```json
{
  "pending": 3,
  "failed": 1,
  "last_pull_at": "2025-01-08T09:31:02Z",
  "last_push_at": "2025-01-08T09:30:58Z",
  "logged_in": true,
  "base_url": "https://api.zhixu.example.com",
  "tables": {
    "user_notes": { "last_pull_at": "2025-01-08T09:31:02Z", "last_push_at": "2025-01-08T09:30:58Z" },
    "quiz_answers": { "last_pull_at": "2025-01-08T09:20:11Z", "last_push_at": "2025-01-08T09:20:11Z" }
  }
}
```

### 6.2 `POST /sync/push?limit=100`

```http
POST /api/v1/sync/push?limit=100 HTTP/1.1
Cookie: zhishi_session=...
```

```json
{ "pushed": 3, "failed": 0, "conflicts": [], "pending": 0 }
```

未登录 → `400 {"detail":"未登录 zhixu"}`；网络/上游失败 → `502`。

### 6.3 `POST /sync/pull?tables=user_notes,quiz_answers&limit=500`

```http
POST /api/v1/sync/pull?limit=500 HTTP/1.1
Cookie: zhishi_session=...
```

```json
{
  "pulled": 12,
  "tables": { "user_notes": 4, "chapter_study_plan_progress": 2, "quiz_answers": 6 },
  "skipped": [],
  "server_time": "2025-01-08T09:31:02Z"
}
```

### 6.4 `POST /sync/run`

push + pull 一轮（前端「立即同步」按钮）。

```json
{
  "push": { "pushed": 3, "failed": 0, "conflicts": [], "pending": 0 },
  "pull": { "pulled": 12, "tables": { "user_notes": 4, "quiz_answers": 8 }, "skipped": [], "server_time": "2025-01-08T09:31:02Z" }
}
```

任一半失败 → `400`（未登录）或 `502`（上游）。

### 6.5 `POST /sync/pull-vectors?document_id=doc_8f2a`

打开某本书时按需拉向量（100 页书 ≈ 500KB base64，所以不放进全量 pull）。

```json
{ "pulled": 186 }
```

其它返回：本地已有向量 → `{"pulled": 0, "skipped": "本地已有向量"}`；云端没有 → `{"pulled": 0}`；失败 → `{"pulled": 0, "error": "..."}`。

### 6.6 `POST /sync/push-vectors?document_id=doc_8f2a`

解析完成后会自动推，这里是兜底。

```json
{ "pushed": 186 }
```

其它返回：本地没向量 → `{"pushed": 0, "reason": "本地没有向量"}`；失败 → `{"pushed": 0, "error": "..."}`。

---

## 7. 知识库 kb

前缀 `/api/v1/kb`。资料统一叫「文档 / document」，分区叫「集合 / collection」，多本书打包叫「资料组 / group」。

### 7.1 `GET /kb/collections`

```http
GET /api/v1/kb/collections HTTP/1.1
Cookie: zhishi_session=...
```

```json
{
  "collections": [
    {
      "id": "default-study",
      "name": "学习区",
      "zone": "study",
      "description": null,
      "dataset_id": null,
      "is_default": true,
      "created_at": "2025-01-02T08:00:00",
      "updated_at": "2025-01-02T08:00:00"
    }
  ],
  "total": 1
}
```

### 7.2 `POST /kb/collections`

```http
POST /api/v1/kb/collections HTTP/1.1
Content-Type: application/json
Cookie: zhishi_session=...

{"name": "考研数学", "zone": "study", "description": "数一强化"}
```

```json
{
  "id": "col_5b1c7e2d",
  "name": "考研数学",
  "zone": "study",
  "description": "数一强化",
  "dataset_id": null,
  "is_default": false,
  "created_at": "2025-01-08T10:02:11",
  "updated_at": "2025-01-08T10:02:11"
}
```

### 7.3 `PATCH /kb/collections/{collection_id}`

只支持改名 / 改描述（**没有删除集合的接口**）。

```http
PATCH /api/v1/kb/collections/col_5b1c7e2d HTTP/1.1
Content-Type: application/json

{"name": "考研数学（强化）", "description": null}
```

```json
{
  "id": "col_5b1c7e2d",
  "name": "考研数学（强化）",
  "zone": "study",
  "description": null,
  "dataset_id": null,
  "is_default": false,
  "created_at": "2025-01-08T10:02:11",
  "updated_at": "2025-01-08T10:14:39"
}
```

### 7.4 `POST /kb/upload`

`multipart/form-data`。**PDF 走后台异步解析**（立即返回 `processing`，前端轮询 `/status`），
其它格式（md/txt/docx）同步解析完再返回。

| 表单字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `file` | file | 是 | 支持 `.pdf .docx .md .txt .zip .png .jpg .jpeg` |
| `collection_id` | str | 否 | 不传则进默认「学习区」 |
| `force_scanned` | str | 否 | `"1"/"true"/"yes"/"on"` 强制按扫描件走 OCR |
| `group_id` | str | 否 | 直接挂到某个资料组 |

```http
POST /api/v1/kb/upload HTTP/1.1
Host: <服务器地址>
Cookie: zhishi_session=...
Content-Type: multipart/form-data; boundary=----WebKitFormBoundaryXk29f

------WebKitFormBoundaryXk29f
Content-Disposition: form-data; name="file"; filename="高数18讲.pdf"
Content-Type: application/pdf
<二进制>
------WebKitFormBoundaryXk29f
Content-Disposition: form-data; name="collection_id"

col_5b1c7e2d
------WebKitFormBoundaryXk29f--
```

```json
{
  "message": "上传成功",
  "batch_id": "doc_8f2a41c9",
  "document_id": "doc_8f2a41c9",
  "id": "doc_8f2a41c9",
  "file_name": "高数18讲.pdf",
  "dataset_id": null,
  "collection_id": "col_5b1c7e2d",
  "status": "processing",
  "ocr_processed": true,
  "warning": null,
  "ocr_status": "processing",
  "ocr_current_page": null,
  "ocr_total_pages": null,
  "completed_tasks": null
}
```

失败：

```json
{ "detail": "空文件不能入库" }   // 400
```

### 7.5 `GET /kb/documents`

| 查询参数 | 默认 | 说明 |
| --- | --- | --- |
| `page` | 1 | 页码 |
| `limit` | 20 | 每页条数 |
| `collection_id` | — | 按集合过滤 |
| `group_id` | — | 按资料组过滤 |
| `ungrouped_only` | false | 只要没进组的 |
| `zone` | — | `study` / `life`（产品上只保留 study） |

```http
GET /api/v1/kb/documents?page=1&limit=20&collection_id=col_5b1c7e2d HTTP/1.1
Cookie: zhishi_session=...
```

```json
{
  "documents": [
    {
      "id": "doc_8f2a41c9",
      "name": "高数18讲.pdf",
      "type": "pdf",
      "tags": ["高数", "强化"],
      "status": "completed",
      "segment_status": "completed",
      "question_gen_status": "completed",
      "ocr_status": "completed",
      "ocr_current_page": null,
      "ocr_total_pages": null,
      "parse_reason": "text_layer",
      "pdf_page_count": 412,
      "warning": null,
      "questionCount": null,
      "zone": "study",
      "group_id": null,
      "wordCount": 0,
      "updatedAt": null
    }
  ],
  "total": 1,
  "page": 1,
  "limit": 20
}
```

`status` 取值：`pending` / `processing` / `importing` / `blocked`（等 OCR）/ `completed` / `failed`。

### 7.6 `GET /kb/documents/{doc_id}/status`

轮询解析进度用。文档已完成时会顺带做一次任务结算（`completed_tasks`）。

```json
{
  "batch_id": "doc_8f2a41c9",
  "status": "processing",
  "error_message": null,
  "completed_segments": null,
  "total_segments": null,
  "ocr_status": "processing",
  "ocr_current_page": 37,
  "ocr_total_pages": 412,
  "completed_tasks": null
}
```

### 7.7 `DELETE /kb/documents/{doc_id}`

```http
DELETE /api/v1/kb/documents/doc_8f2a41c9 HTTP/1.1
Cookie: zhishi_session=...
```

```json
{ "message": "已删除", "doc_id": "doc_8f2a41c9" }
```

### 7.8 `POST /kb/documents/{doc_id}/reparse?force=false`

用当前解析策略重解析（覆盖解析稿 / 分段 / 向量索引）。

```http
POST /api/v1/kb/documents/doc_8f2a41c9/reparse?force=true HTTP/1.1
Cookie: zhishi_session=...
```

```json
{
  "message": "已触发重新解析",
  "batch_id": "doc_8f2a41c9",
  "document_id": "doc_8f2a41c9",
  "id": "doc_8f2a41c9",
  "file_name": "高数18讲.pdf",
  "dataset_id": null,
  "collection_id": "col_5b1c7e2d",
  "status": "processing",
  "ocr_processed": null,
  "warning": null,
  "ocr_status": "processing",
  "ocr_current_page": null,
  "ocr_total_pages": null,
  "completed_tasks": null
}
```

### 7.9 `GET /kb/tasks/active?limit=50`

跨集合的「还在跑」的资料（`pending/processing/importing/blocked`）。

```json
{
  "tasks": [
    {
      "id": "doc_8f2a41c9",
      "name": "高数18讲.pdf",
      "file_type": "pdf",
      "status": "processing",
      "is_scanned_pdf": true,
      "using_ocr": true,
      "parse_reason": "scanned",
      "collection_id": "col_5b1c7e2d",
      "collection_name": "考研数学",
      "zone": "study",
      "updated_at": "2025-01-08T10:21:07"
    }
  ]
}
```

### 7.10 `POST /kb/reindex?document_id=`

换 embedding 实现/模型后重建向量索引（不传 `document_id` = 全库）。

```json
{ "documents": 12 }
```

### 7.11 `POST /kb/tasks/retry-blocked` / `POST /kb/tasks/retry`

```json
{ "requeued": 3 }
```

`retry-blocked` 只处理「等 OCR」的；`retry` 额外兜住中断留下的 `pending` 与长时间没动的 `processing`。

### 7.12 `GET /kb/documents/{doc_id}/content?meta_only=false`

阅读页打开文档：`content` 是解析稿全文（`meta_only=true` 时为空串）。

```json
{
  "doc_id": "doc_8f2a41c9",
  "file_name": "高数18讲.pdf",
  "content": "第 1 页\n\n# 第一章 函数与极限\n\n...",
  "file_type": "pdf",
  "preview_mode": "pdf",
  "has_raw_file": true,
  "is_scanned_pdf": false,
  "parse_reason": "text_layer",
  "mock": null,
  "pdf_page_count": 412,
  "warning": "正在阅读原 PDF。浏览器 PDF 内无法划选 tip，需要 tip 请切到解析稿。"
}
```

`preview_mode`：`pdf`（读原 PDF）/ `docx`（读原 DOCX）/ `markdown`（读解析稿）/ `text`（纯文本）。

### 7.13 `GET /kb/documents/{doc_id}/file`

返回原始文件二进制，`Content-Type` 按类型：

```http
HTTP/1.1 200 OK
Content-Type: application/pdf
Content-Length: 18342104
```

原始文件不存在 → `404 {"detail":"原始文件不存在"}`。

### 7.14 `GET /kb/documents/{doc_id}/thumbnail`

```http
HTTP/1.1 200 OK
Content-Type: image/png
Cache-Control: private, max-age=...
```

无缩略图且不是 PDF → `404`（空 body）。

### 7.15 `GET /kb/documents/{doc_id}/images?page=12`

```json
{
  "document_id": "doc_8f2a41c9",
  "images": [
    {
      "file_name": "p012_img001.png",
      "page_num": 12,
      "url_path": "/api/v1/kb/documents/doc_8f2a41c9/images/p012_img001.png"
    }
  ]
}
```

### 7.16 `GET /kb/documents/{doc_id}/images/{filename}`

```http
HTTP/1.1 200 OK
Content-Type: image/png
```

不存在 → `404 {"detail":"图片不存在"}`。

### 7.17 `GET /kb/documents/{doc_id}/segments`

```json
{
  "document_id": "doc_8f2a41c9",
  "segment_status": "completed",
  "total": 2,
  "segments": [
    {
      "id": "seg_01",
      "document_id": "doc_8f2a41c9",
      "order_index": 0,
      "title": "第 1 页",
      "content": "# 第一章 函数与极限\n\n...",
      "char_start": 0,
      "char_end": 1842,
      "created_at": "2025-01-08T10:05:00"
    }
  ]
}
```

### 7.18 `GET /kb/documents/{doc_id}/pages`

阅读页左侧页码目录 + 每页已出题数。

```json
{
  "document_id": "doc_8f2a41c9",
  "document_name": "高数18讲.pdf",
  "total_pages": 412,
  "has_page_markers": true,
  "preview_mode": "pdf",
  "file_type": "pdf",
  "has_raw_file": true,
  "pages": [
    {
      "page_number": 1,
      "title": "第 1 页",
      "preview": "# 第一章 函数与极限\n\n1.1 映射与函数…",
      "char_start": 0,
      "char_end": 1842,
      "content_length": 1842,
      "has_builtin_questions": false,
      "is_key_page": false,
      "segment_id": null,
      "preview_mode": null,
      "file_type": null,
      "question_count": 3
    }
  ]
}
```

### 7.19 `GET /kb/documents/{doc_id}/pages/{page_number}`

```json
{
  "page_number": 12,
  "title": "第 12 页",
  "preview": "# 1.5 极限运算法则…",
  "char_start": 20114,
  "char_end": 21980,
  "content_length": 1866,
  "has_builtin_questions": false,
  "is_key_page": false,
  "segment_id": null,
  "preview_mode": null,
  "file_type": null,
  "question_count": 4,
  "content": "# 1.5 极限运算法则\n\n…（整页正文）"
}
```

页不存在 → `404 {"detail":"页不存在"}`。

### 7.20 `GET /kb/documents/{doc_id}/export?include_original=false`

导出书本包（zip，含解析稿 / 分段 / 题目；`include_original=true` 连原始文件一起）。

```http
HTTP/1.1 200 OK
Content-Type: application/zip
Content-Disposition: attachment; filename*=UTF-8''%E9%AB%98%E6%95%B018%E8%AE%B2.zip
```

### 7.21 `POST /kb/import`

导入书本包 zip。**立即返回 job_id**，解包/落盘/分段/向量化在后台跑，前端轮询 `GET /api/v1/jobs/{job_id}`。
单包上限由 `ZHISHI_MAX_PACKAGE_MB` 控制（默认 512MB）。

```http
POST /api/v1/kb/import HTTP/1.1
Cookie: zhishi_session=...
Content-Type: multipart/form-data; boundary=----WebKitFormBoundaryXk29f

------WebKitFormBoundaryXk29f
Content-Disposition: form-data; name="file"; filename="高数18讲.zip"
Content-Type: application/zip
<二进制>
------WebKitFormBoundaryXk29f
Content-Disposition: form-data; name="collection_id"

col_5b1c7e2d
------WebKitFormBoundaryXk29f--
```

```json
{
  "status": "queued",
  "job_id": "a1b2c3d4e5f6",
  "document_id": null,
  "page_count": null,
  "imported_questions": null,
  "reused_questions": null,
  "has_original": null
}
```

超过上限：`400 {"detail":"书本包超过 512MB 上限，请拆分后再导入"}`。

### 7.22 `GET /kb/documents/{doc_id}/learning-path`

书本目录（章节），供关卡学习与出题挂章节用。

```json
{
  "document_id": "doc_8f2a41c9",
  "status": "generated",
  "title": "高等数学 18 讲",
  "chapters": [
    {
      "id": "ch_01",
      "title": "第 1 讲 函数极限连续",
      "order": 1,
      "key_points": ["极限定义", "等价无穷小", "连续与间断"],
      "learned": false,
      "start_page": null,
      "end_page": null
    }
  ]
}
```

`status`：`missing`（还没提取）/ `pending` / `generated` / `failed`。

### 7.23 `POST /kb/documents/{doc_id}/learning-path`

后台重新提取目录（覆盖已有结果），立即返回当前状态（通常是 `pending`）。

```json
{
  "document_id": "doc_8f2a41c9",
  "status": "pending",
  "title": null,
  "chapters": []
}
```

### 7.24 `GET /kb/config`

```json
{
  "rag_backend": "chroma",
  "use_oss": false,
  "max_upload_size": 209715200,
  "max_upload_size_display": "200MB",
  "supported_extensions": [".docx", ".jpeg", ".jpg", ".md", ".pdf", ".png", ".txt", ".zip"],
  "max_questions_per_document": 500,
  "max_pages_per_gen": 40,
  "question_gen_max_concurrency": 3
}
```

### 7.25 资料组

**`GET /kb/groups?collection_id=`**

```json
{
  "groups": [
    {
      "id": "grp_7a1b",
      "name": "张宇 1000 题",
      "description": "数一基础+强化",
      "collection_id": "col_5b1c7e2d",
      "cover_document_id": "doc_8f2a41c9",
      "doc_count": 2,
      "stats": { "total": 320, "answered": 120, "correct": 88, "wrong": 26, "unknown": 6 },
      "created_at": "2025-01-08T10:30:00",
      "updated_at": "2025-01-08T10:44:12"
    }
  ],
  "total": 1
}
```

**`POST /kb/groups`**

```json
{ "name": "张宇 1000 题", "collection_id": "col_5b1c7e2d", "description": "数一基础+强化" }
```

响应同上面的单个 group 对象。

**`GET /kb/groups/{group_id}`** —— group 对象 + `documents`（`KnowledgeDoc[]`）+ `tags`（组内题目标签合集）。

```json
{
  "id": "grp_7a1b",
  "name": "张宇 1000 题",
  "description": "数一基础+强化",
  "collection_id": "col_5b1c7e2d",
  "cover_document_id": "doc_8f2a41c9",
  "doc_count": 1,
  "stats": { "total": 320, "answered": 120, "correct": 88, "wrong": 26, "unknown": 6 },
  "created_at": "2025-01-08T10:30:00",
  "updated_at": "2025-01-08T10:44:12",
  "documents": [
    {
      "id": "doc_8f2a41c9",
      "name": "1000题-基础篇.pdf",
      "type": "pdf",
      "tags": [],
      "status": "completed",
      "segment_status": "completed",
      "question_gen_status": "completed",
      "ocr_status": "completed",
      "ocr_current_page": null,
      "ocr_total_pages": null,
      "parse_reason": "text_layer",
      "pdf_page_count": 210,
      "warning": null,
      "questionCount": null,
      "zone": "study",
      "group_id": "grp_7a1b",
      "wordCount": 0,
      "updatedAt": null
    }
  ],
  "tags": ["极限", "中值定理", "级数"]
}
```

**`PATCH /kb/groups/{group_id}`**

```json
{ "name": "张宇 1000 题（2026）", "description": null, "cover_document_id": "doc_8f2a41c9" }
```

**`DELETE /kb/groups/{group_id}`** —— 解散资料组（**文档不删**，只是脱离组）

```json
{ "message": "已解散资料组（文档未删除）", "doc_id": "grp_7a1b" }
```

**`POST /kb/groups/{group_id}/documents`**

```json
{ "document_ids": ["doc_8f2a41c9", "doc_3c9e77b1"] }
```

响应是 `DocumentGroupDetail`（同 `GET /groups/{group_id}`）。

**`DELETE /kb/groups/{group_id}/documents/{document_id}`** —— 同样返回 `DocumentGroupDetail`。

---

## 8. 扫描件解析 parse

前缀 `/api/v1/parse`。「解析工坊」：先用 MinerU 把 PDF 转成逐页 markdown + 图片，人工确认后再入库。

### 8.1 `POST /parse/preview`

**不落库**，图片以 base64 dataURI 返回。MinerU 可能跑几十分钟（后端已放线程池）。

```http
POST /api/v1/parse/preview HTTP/1.1
Cookie: zhishi_session=...
Content-Type: multipart/form-data; boundary=----WebKitFormBoundaryXk29f

------WebKitFormBoundaryXk29f
Content-Disposition: form-data; name="file"; filename="扫描件.pdf"
Content-Type: application/pdf
<二进制>
------WebKitFormBoundaryXk29f--
```

```json
{
  "filename": "扫描件.pdf",
  "total_pages": 3,
  "pages": [
    { "page": 1, "text": "# 第三章 微分中值定理\n\n…" },
    { "page": 2, "text": "…" },
    { "page": 3, "text": "…" }
  ],
  "images": {
    "p001_img001.png": "data:image/png;base64,iVBORw0KGgoAAAANS…"
  }
}
```

### 8.2 `POST /parse/import-md`

导入已解析的 markdown（图片落图床 + 改写引用 + 入库）。

| 表单字段 | 必填 | 说明 |
| --- | --- | --- |
| `markdown` | 是 | 逐页 md 拼接后的全文 |
| `filename` | 是 | 文档显示名 |
| `collection_id` | 否 | 目标集合 |
| `images` | 否 | JSON 字符串：`{"p001_img001.png": "data:image/png;base64,..."}` |

```http
POST /api/v1/parse/import-md HTTP/1.1
Cookie: zhishi_session=...
Content-Type: multipart/form-data; boundary=----WebKitFormBoundaryXk29f

------WebKitFormBoundaryXk29f
Content-Disposition: form-data; name="filename"

扫描件.pdf
------WebKitFormBoundaryXk29f
Content-Disposition: form-data; name="markdown"

# 第三章 微分中值定理 …
------WebKitFormBoundaryXk29f
Content-Disposition: form-data; name="images"

{"p001_img001.png":"data:image/png;base64,iVBORw0KGgo…"}
------WebKitFormBoundaryXk29f--
```

```json
{
  "message": "导入成功",
  "status": "ok",
  "document_id": "doc_1f9c3a72",
  "id": "doc_1f9c3a72",
  "file_name": "扫描件.pdf",
  "collection_id": "col_5b1c7e2d",
  "segment_status": "completed",
  "indexing_status": "completed"
}
```

`images` 解析失败 → `400 {"detail":"images 参数解析失败: ..."}`。

### 8.3 `POST /parse/import-zip`

导入 md.zip（含 `parsed.md` + `images/`）。

```http
POST /api/v1/parse/import-zip HTTP/1.1
Cookie: zhishi_session=...
Content-Type: multipart/form-data; boundary=----WebKitFormBoundaryXk29f

------WebKitFormBoundaryXk29f
Content-Disposition: form-data; name="file"; filename="扫描件-md.zip"
Content-Type: application/zip
<二进制>
------WebKitFormBoundaryXk29f
Content-Disposition: form-data; name="collection_id"

col_5b1c7e2d
------WebKitFormBoundaryXk29f--
```

响应同 `import-md`。

---

## 9. 题库 questions / materials

### 9.1 `GET /questions`

| 查询参数 | 说明 |
| --- | --- |
| `document_id` | 按文档过滤 |
| `collection_id` | 按集合过滤 |
| `group_id` | 按资料组过滤（组内多文档取并集） |
| `keyword` | 题干模糊匹配 |
| `chapter_id` | 只取该章节的题（靠题目溯源过滤） |

```http
GET /api/v1/questions?document_id=doc_8f2a41c9 HTTP/1.1
Cookie: zhishi_session=...
```

```json
{
  "questions": [
    {
      "id": "q_2b91ac",
      "stem": "设 $f(x)=\\lim_{n\\to\\infty}\\sqrt[n]{1+x^n}$，则 $f(x)$ 的间断点为？",
      "question_type": "single_choice",
      "options": [
        { "key": "A", "text": "$x=0$" },
        { "key": "B", "text": "$x=1$" },
        { "key": "C", "text": "$x=-1$" },
        { "key": "D", "text": "无间断点" }
      ],
      "answer": "C",
      "explanation": "分 $|x|<1$、$x=1$、$x=-1$、$|x|>1$ 讨论…",
      "tags": ["极限", "分段函数"],
      "source_type": "ai_generated",
      "document_id": "doc_8f2a41c9",
      "chapter_id": "ch_01",
      "html_content": null,
      "answer_params": null,
      "difficulty": 2,
      "material_id": null,
      "sub_index": null,
      "created_at": "2025-01-08T10:40:00",
      "user_answer_status": "wrong",
      "attempt_count": 2
    }
  ],
  "total": 1,
  "document_id": "doc_8f2a41c9",
  "collection_id": null,
  "group_id": null,
  "answered_count": 1,
  "correct_count": 0,
  "wrong_count": 1,
  "unknown_count": 0,
  "best_streak": 0
}
```

> `extensions` 字段由插件填充（英语题会带 `{"english": {"audio": [...], "words": [...]}}`），
> 前端按固定键渲染，不认识具体插件。

### 9.2 `POST /questions/generate-from-pages`

按页出题（后台 Agent 并行）。`questions_per_page`：`0` = 由 Agent 自定，不传 = 3。

```http
POST /api/v1/questions/generate-from-pages HTTP/1.1
Cookie: zhishi_session=...
Content-Type: application/json

{"document_id": "doc_8f2a41c9", "page_numbers": [12, 13, 14], "questions_per_page": 3}
```

```json
{
  "document_id": "doc_8f2a41c9",
  "page_numbers": [12, 13, 14],
  "mode": "pages",
  "question_gen_status": null,
  "questions_created": 9,
  "questions_reused": 0,
  "total_questions": 9,
  "completed_tasks": [
    { "id": "task_7781", "title": "刷 10 道极限题" }
  ]
}
```

### 9.3 `POST /questions/generate-whole-document`

```json
{ "document_id": "doc_8f2a41c9", "questions_per_page": 2 }
```

```json
{
  "document_id": "doc_8f2a41c9",
  "page_numbers": [],
  "mode": "whole",
  "question_gen_status": null,
  "questions_created": 824,
  "questions_reused": 12,
  "total_questions": 836,
  "completed_tasks": null
}
```

### 9.4 `POST /questions/generate-stream`

同样的入参，但用 SSE 推进度（`text/event-stream`，结束帧 `data: [DONE]`）。

```http
POST /api/v1/questions/generate-stream HTTP/1.1
Cookie: zhishi_session=...
Content-Type: application/json
Accept: text/event-stream

{"document_id": "doc_8f2a41c9", "page_numbers": [12, 13], "questions_per_page": 3}
```

```
data: {"event":"status","content":"本书还没有目录，本次出题不挂章节"}

data: {"event":"status","content":"共 2 页，并行 3 路，每页一个 Agent"}

data: {"event":"agent_queued","agent_id":"a1b2c3d4","page":12}

data: {"event":"agent_start","agent_id":"a1b2c3d4","page":12}

data: {"event":"chunk","content":"正在阅读第 12 页…","agent_id":"a1b2c3d4","page":12}

data: {"event":"tool","tool_name":"submit_questions","content":"已提交 3 题","agent_id":"a1b2c3d4","page":12}

data: {"event":"page_done","count":3,"agent_id":"a1b2c3d4","page":12}

data: {"event":"result","content":"","questions_created":6,"questions_reused":0,"total_questions":6}

data: {"event":"completed_tasks","completed_tasks":[{"id":"task_7781","title":"刷 10 道极限题"}]}

data: [DONE]
```

`page_error` 事件表示某页失败（带 `content` 为错误文本），其它页不受影响。

### 9.5 `GET /questions/jobs`

```json
{
  "jobs": [
    {
      "id": "9a8b7c1d2e3f",
      "document_id": "doc_8f2a41c9",
      "document_name": "高数18讲.pdf",
      "status": "running",
      "page_numbers": [12, 13],
      "questions_per_page": 3,
      "submitted": 4,
      "total_cap": 12,
      "max_concurrency": 3,
      "agents": [
        { "agent_id": "a1b2c3d4", "page": 12, "status": "done", "submitted": 3 },
        { "agent_id": "e5f6a7b8", "page": 13, "status": "running", "submitted": 1 }
      ],
      "started_at": "2025-01-08T10:38:00"
    }
  ]
}
```

### 9.6 `WS /questions/jobs/{job_id}/stream`

旁路观看出题 Agent（题库页的「AI 正在出题」面板）。

```
→ {"event":"hello","job":{...}}
→ {"event":"agent_start","agent_id":"...","page":13}
→ ...
→ {"event":"done"}
```

任务不存在 → `{"event":"error","content":"任务不存在或已结束"}` 后关闭连接。

### 9.7 `GET /questions/{question_id}`

题目详情 + 溯源（来自哪本书哪一页）+ 材料正文。

```json
{
  "id": "q_2b91ac",
  "stem": "设 $f(x)=…$，则 $f(x)$ 的间断点为？",
  "question_type": "single_choice",
  "options": [{ "key": "A", "text": "$x=0$" }],
  "answer": "C",
  "explanation": "…",
  "tags": ["极限", "分段函数"],
  "source_type": "ai_generated",
  "document_id": "doc_8f2a41c9",
  "chapter_id": "ch_01",
  "html_content": null,
  "answer_params": null,
  "difficulty": 2,
  "material_id": null,
  "sub_index": null,
  "created_at": "2025-01-08T10:40:00",
  "user_answer_status": null,
  "attempt_count": 0,
  "provenance": [
    {
      "id": "prov_001",
      "document_id": "doc_8f2a41c9",
      "segment_id": "seg_12",
      "excerpt": "1.5 极限运算法则…",
      "page_number": 12,
      "chapter_id": "ch_01"
    }
  ],
  "material": null
}
```

不存在 → `404 {"detail":"题目不存在"}`。

### 9.8 `DELETE /questions?document_id=`

```http
DELETE /api/v1/questions?document_id=doc_8f2a41c9 HTTP/1.1
Cookie: zhishi_session=...
```

```json
{ "deleted_count": 824, "document_id": "doc_8f2a41c9" }
```

### 9.9 `DELETE /questions/bulk`

```http
DELETE /api/v1/questions/bulk HTTP/1.1
Cookie: zhishi_session=...
Content-Type: application/json

{"document_id": "doc_8f2a41c9", "collection_id": null, "question_ids": ["q_2b91ac", "q_77c1de"]}
```

```json
{ "deleted_count": 2, "document_id": null }
```

### 9.10 `GET /materials`

```http
GET /api/v1/materials?document_id=doc_8f2a41c9&keyword=完形&limit=50 HTTP/1.1
Cookie: zhishi_session=...
```

```json
{
  "materials": [
    {
      "id": "mat_5c31",
      "document_id": "doc_8f2a41c9",
      "kind": "cloze",
      "title": "2024 英语一 完形填空",
      "content": "Read the following text. …",
      "pages": [12, 13],
      "chapter_id": null,
      "audio_ref": null,
      "created_at": "2025-01-08T10:42:00"
    }
  ]
}
```

### 9.11 `GET /materials/{material_id}`

响应为单个 material 对象（结构同上）；不存在 → `404 {"detail":"材料不存在"}`。

---

## 10. 刷题 quiz

前缀 `/api/v1/quiz`。会话（session）= 一场刷题；题目快照存在会话里，题库改动不影响已开会话。

### 10.1 `POST /quiz/sessions`

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `document_id` / `collection_id` / `group_id` | str | 出题范围（三选一或组合） |
| `question_ids` | str[] | 直接指定题目（优先级最高） |
| `chapter_id` / `chapter_ids` | str / str[] | 按章节取题 |
| `filter` | str | `all`（默认）/ `undone` / `wrong` / `unknown` |
| `tags` | str[] | 知识点过滤（并集） |
| `question_types` | str[] | 题型过滤 |
| `difficulties` | int[] | 1/2/3 |
| `count` | int | 抽题数量，不传 = 全部 |
| `distribute` | str | `balanced`（默认，按题型均衡随机） |
| `type_counts` | obj | 试卷模式配额，如 `{"single_choice":10,"material":2}` |
| `sort` | str | `"type"` = 按题型排序 |
| `resume` | bool | 默认 `true`，同批题有未完成会话则续刷 |
| `mode` | str | `instant`（默认，逐题判）/ `deferred`（最后统一结算） |
| `title` | str | 会话标题 |
| `task_id` | str | 今日刷题任务 id（续刷后回写 href） |
| `advanced_plan_id` | str | 进阶挑战关联的关卡计划 |

```http
POST /api/v1/quiz/sessions HTTP/1.1
Host: <服务器地址>
Cookie: zhishi_session=...
Content-Type: application/json

{
  "document_id": "doc_8f2a41c9",
  "filter": "undone",
  "count": 10,
  "mode": "instant",
  "title": "极限专项"
}
```

```json
{
  "id": "qs_3f81ab",
  "title": "极限专项",
  "status": "active",
  "document_id": "doc_8f2a41c9",
  "collection_id": "col_5b1c7e2d",
  "group_id": null,
  "total_questions": 10,
  "answered_count": 0,
  "mode": "instant",
  "progress_index": 0,
  "started_at": "2025-01-08T11:00:00",
  "finished_at": null,
  "questions": [
    {
      "question_id": "q_2b91ac",
      "order_index": 0,
      "stem": "设 $f(x)=…$，则 $f(x)$ 的间断点为？",
      "question_type": "single_choice",
      "options": [{ "key": "A", "text": "$x=0$" }],
      "source_type": "ai_generated",
      "html_content": null,
      "answer_params": null,
      "material_id": null,
      "sub_index": null,
      "material": null,
      "last_time_spent_seconds": 42,
      "answered": false,
      "extensions": null
    }
  ]
}
```

### 10.2 `GET /quiz/sessions/{session_id}`

响应结构同 `POST /sessions`（题目带 `answered` 标记，前端据此定位「接着往下做」的位置）。

### 10.3 `POST /quiz/sessions/{session_id}/answers`

| 字段 | 说明 |
| --- | --- |
| `question_id` | 必填 |
| `user_answer` | 用户作答（选择题填 key，主观题填文本） |
| `status` | 传 `"unknown"` 表示「我不会」 |
| `time_spent_seconds` | 本题耗时 |
| `request_ai_grade` | 强制走 AI 判题 |
| `attachments` | 手写解答照片（`uploads/image` 返回的 id） |
| `defer_grade` | `true` 时只记答案不判（配合 `grade-all`） |

```http
POST /api/v1/quiz/sessions/qs_3f81ab/answers HTTP/1.1
Cookie: zhishi_session=...
Content-Type: application/json

{
  "question_id": "q_2b91ac",
  "user_answer": "C",
  "time_spent_seconds": 53,
  "attachments": []
}
```

```json
{
  "question_id": "q_2b91ac",
  "status": "correct",
  "correct_answer": "C",
  "explanation": "分 $|x|<1$、$x=1$、$x=-1$、$|x|>1$ 讨论…",
  "citation": { "doc_id": "doc_8f2a41c9", "segment_id": "seg_12", "title": "第 12 页", "char_start": 20114, "char_end": 21980, "snippet": "1.5 极限运算法则…" },
  "grade_method": "string",
  "string_match_status": "matched",
  "ai_reason": null,
  "attachments": [],
  "answered_count": 1,
  "total_questions": 10,
  "session_status": "active",
  "current_streak": 1,
  "completed_tasks": null
}
```

`status`：`correct` / `wrong` / `unknown` / `partial` / `pending`（deferred 模式未判）。
`grade_method`：`string`（客观题字符串匹配）/ `ai`（主观题 AI 判）。

### 10.4 `POST /quiz/sessions/{session_id}/grade-all`

统一结算本场里所有 `pending` 的答案。

```http
POST /api/v1/quiz/sessions/qs_3f81ab/grade-all HTTP/1.1
Cookie: zhishi_session=...
```

```json
{ "graded": 10, "total": 10 }
```

`graded` = 本次判掉的题数，`total` = 会话总题数。没有 pending 答案时返回 `{"graded": 0, "total": 0}`。

### 10.5 `POST /quiz/sessions/{session_id}/progress`

```http
POST /api/v1/quiz/sessions/qs_3f81ab/progress HTTP/1.1
Cookie: zhishi_session=...
Content-Type: application/json

{"index": 4}
```

响应为完整 `QuizSession`（`progress_index: 4`）。

### 10.6 `POST /quiz/sessions/{session_id}/complete`

```http
POST /api/v1/quiz/sessions/qs_3f81ab/complete HTTP/1.1
Cookie: zhishi_session=...
```

响应为完整 `QuizSession`（`status: "completed"`、`finished_at` 有值）。

### 10.7 `GET /quiz/sessions/{session_id}/results`

```json
{
  "session_id": "qs_3f81ab",
  "status": "completed",
  "total_questions": 10,
  "correct_count": 7,
  "wrong_count": 2,
  "unknown_count": 1,
  "total_time_spent_seconds": 486,
  "items": [
    {
      "question_id": "q_77c1de",
      "stem": "求 $\\lim_{x\\to 0}\\frac{\\sin x - x}{x^3}$",
      "user_answer": "1/2",
      "status": "wrong",
      "correct_answer": "-1/6",
      "explanation": "泰勒展开到三阶…",
      "attachments": []
    }
  ]
}
```

`items` 只包含**错题与不会的题**（复习用）。

### 10.8 `GET /quiz/sessions/recent/by-document/{document_id}`

该文档最近一场未答完的会话，用于「继续刷」入口。没有则返回 `null`。

### 10.9 `GET /quiz/active-sessions`

```json
{
  "sessions": [
    {
      "id": "qs_3f81ab",
      "title": "极限专项",
      "status": "active",
      "document_id": "doc_8f2a41c9",
      "collection_id": "col_5b1c7e2d",
      "group_id": null,
      "total_questions": 10,
      "answered_count": 4,
      "mode": "instant",
      "progress_index": 4,
      "started_at": "2025-01-08T11:00:00",
      "finished_at": null,
      "questions": [ /* 该会话的完整题目快照，结构同 10.1 */ ],
      "document_name": "高数18讲.pdf"
    }
  ]
}
```

### 10.10 `GET /quiz/session-history?limit=30`

轻量列表（不带题目）。

```json
{
  "sessions": [
    {
      "id": "qs_3f81ab",
      "title": "极限专项",
      "status": "completed",
      "document_id": "doc_8f2a41c9",
      "document_name": "高数18讲.pdf",
      "total_questions": 10,
      "answered_count": 10,
      "started_at": "2025-01-08T11:00:00",
      "finished_at": "2025-01-08T11:09:12"
    }
  ]
}
```

### 10.11 `POST /quiz/grade`

单题判题、**不落刷题会话**（聊天里的 `show_question` 卡片作答走这条）。

```http
POST /api/v1/quiz/grade HTTP/1.1
Cookie: zhishi_session=...
Content-Type: application/json

{
  "question_id": "q_2b91ac",
  "user_answer": "C",
  "document_id": "doc_8f2a41c9",
  "chat_message_id": "msg_51af",
  "attachments": []
}
```

响应同 `10.3` 的 `QuizAnswerResult`（`answered_count` / `total_questions` 为 0）。
传了 `chat_message_id` 时，判题结果会回写到那条聊天消息的卡片里。

### 10.12 `GET /quiz/questions/{question_id}/history`

单题详情页：题目 + 累计统计 + 历次作答 + 来源文档。

```json
{
  "question": {
    "id": "q_2b91ac",
    "question_type": "single_choice",
    "stem": "设 $f(x)=…$",
    "options": [{ "key": "A", "text": "$x=0$" }],
    "answer": "C",
    "explanation": "…",
    "tags": ["极限", "分段函数"],
    "html_content": null,
    "answer_params": null,
    "material_id": null,
    "sub_index": null
  },
  "stats": {
    "attempt_count": 3,
    "correct_count": 1,
    "wrong_count": 2,
    "unknown_count": 0,
    "accuracy_rate": 0.333,
    "current_streak": 1,
    "last_status": "correct",
    "last_answered_at": "2025-01-08T11:05:33"
  },
  "answers": [
    {
      "id": "ans_9012",
      "session_id": "qs_3f81ab",
      "status": "correct",
      "user_answer": "C",
      "ai_reason": null,
      "grade_method": "string",
      "attachments": ["3f2b1c9d8e7a4b56c1d2e3f4a5b6c7d8.png"],
      "time_spent_seconds": 53,
      "answered_at": "2025-01-08T11:05:33"
    }
  ],
  "provenance": [
    {
      "document_id": "doc_8f2a41c9",
      "document_name": "高数18讲.pdf",
      "page_number": 12,
      "chapter_id": "ch_01",
      "excerpt": "1.5 极限运算法则…"
    }
  ],
  "material_questions": []
}
```

### 10.13 做题思路（笔记）

**`GET /quiz/questions/{question_id}/notes`**

```json
{
  "notes": [
    {
      "id": "note_31ac",
      "title": "这题先分区间",
      "content_md": "看到 $x^n$ 开 n 次方，先按 $|x|$ 分段…",
      "note_type": "question_reflection",
      "folder": null,
      "document_id": "doc_8f2a41c9",
      "document_name": "高数18讲.pdf",
      "question_id": "q_2b91ac",
      "page_number": 12,
      "tags": [],
      "is_draft": false,
      "created_at": "2025-01-08T11:06:00",
      "updated_at": "2025-01-08T11:06:00"
    }
  ]
}
```

**`POST /quiz/questions/{question_id}/notes`**（只增不改）

```http
POST /api/v1/quiz/questions/q_2b91ac/notes HTTP/1.1
Cookie: zhishi_session=...
Content-Type: application/json

{"content_md": "看到 $x^n$ 开 n 次方，先按 $|x|$ 分段…", "document_id": "doc_8f2a41c9", "title": "这题先分区间"}
```

响应为单条 `NoteItem`（结构同上）。

---

## 11. 单题辅导 tutor

前缀 `/api/v1/tutor`。苏格拉底式讲题：不直接给答案，一步步引导。

### 11.1 `POST /tutor/sessions`

```http
POST /api/v1/tutor/sessions HTTP/1.1
Cookie: zhishi_session=...
Content-Type: application/json

{"question_id": "q_2b91ac", "quiz_session_id": "qs_3f81ab", "quiz_answer_id": "ans_9012"}
```

```json
{
  "id": "ts_44be91",
  "question_id": "q_2b91ac",
  "document_id": "doc_8f2a41c9",
  "segment_id": "seg_12",
  "quiz_answer_id": "ans_9012",
  "quiz_session_id": "qs_3f81ab",
  "status": "active",
  "question_stem": "设 $f(x)=…$，则 $f(x)$ 的间断点为？",
  "segment_context": { "segment_id": "seg_12", "title": "第 12 页", "snippet": "1.5 极限运算法则…" },
  "messages": [],
  "created_at": "2025-01-08T11:12:00",
  "updated_at": "2025-01-08T11:12:00"
}
```

### 11.2 `GET /tutor/sessions/{session_id}`

同结构，`messages` 里是历史对话。

```json
{
  "id": "ts_44be91",
  "question_id": "q_2b91ac",
  "document_id": "doc_8f2a41c9",
  "segment_id": "seg_12",
  "quiz_answer_id": "ans_9012",
  "quiz_session_id": "qs_3f81ab",
  "status": "active",
  "question_stem": "设 $f(x)=…$",
  "segment_context": { "segment_id": "seg_12", "title": "第 12 页", "snippet": "…" },
  "messages": [
    { "id": "tm_01", "role": "user", "content": "这题怎么下手？", "reasoning_content": null, "attachments": [], "created_at": "2025-01-08T11:12:30" },
    { "id": "tm_02", "role": "assistant", "content": "先看 $x$ 趋于 1 时根号里是什么？", "reasoning_content": null, "attachments": [], "created_at": "2025-01-08T11:12:35" }
  ],
  "created_at": "2025-01-08T11:12:00",
  "updated_at": "2025-01-08T11:12:35"
}
```

### 11.3 `POST /tutor/sessions/{session_id}/messages`

`stream: false` → 一次性 JSON；`stream: true` → SSE。

```http
POST /api/v1/tutor/sessions/ts_44be91/messages HTTP/1.1
Cookie: zhishi_session=...
Content-Type: application/json
Accept: text/event-stream

{"content": "那 $x=-1$ 呢？", "stream": true, "attachments": ["3f2b1c9d8e7a4b56c1d2e3f4a5b6c7d8.png"]}
```

SSE：

```
data: {"reasoning_content":"用户在问左极限…"}

data: {"content":"对，"}

data: {"content":"$x=-1$ 时根号里是 $1+(-1)^n$，会震荡。"}

data: [DONE]
```

非流式：

```json
{
  "role": "assistant",
  "content": "对，$x=-1$ 时根号里是 $1+(-1)^n$，会震荡。",
  "reasoning_content": null
}
```

---

## 12. 关卡学习 study-plans

前缀 `/api/v1/study-plans`。一章 → 若干「关卡」，每关 = 一组知识点 + 一组题；答错插回队尾，答对才出队。

### 12.1 `POST /study-plans`

生成（或复用）一章的学习路径。编排可能要补题，**立刻返回 `generating` 状态**，后台跑完变 `ready`。

幂等：同 `(document_id, chapter_id, kind)` 的最近一份计划还没通关时直接复用（`reused: true`）。

```http
POST /api/v1/study-plans HTTP/1.1
Host: <服务器地址>
Cookie: zhishi_session=...
Content-Type: application/json

{"document_id": "doc_8f2a41c9", "chapter_id": "ch_01", "force_new": false, "kind": "basic"}
```

```json
{
  "id": "plan_6c2e19",
  "document_id": "doc_8f2a41c9",
  "chapter_id": "ch_01",
  "chapter_title": "第 1 讲 函数极限连续",
  "status": "generating",
  "phase": "collect",
  "model": null,
  "error": null,
  "created_at": "2025-01-08T12:00:00",
  "updated_at": "2025-01-08T12:00:00",
  "chat_session_id": "chat_5d31",
  "levels": [],
  "progress": null,
  "level": null,
  "next_question": null,
  "completed": false,
  "reused": false
}
```

`status`：`generating` / `ready` / `failed`；`kind`：`basic`（默认）/ `advanced`（只取中等/困难题）。

### 12.2 `GET /study-plans?document_id=`

不传 `document_id` → 「学习」首页全部计划（`updated_at desc`）；传了就只列该文档。

```http
GET /api/v1/study-plans HTTP/1.1
Cookie: zhishi_session=...
```

```json
{
  "plans": [
    {
      "id": "plan_6c2e19",
      "document_id": "doc_8f2a41c9",
      "chapter_id": "ch_01",
      "chapter_title": "第 1 讲 函数极限连续",
      "status": "ready",
      "phase": null,
      "model": "claude-sonnet",
      "error": null,
      "created_at": "2025-01-08T12:00:00",
      "updated_at": "2025-01-08T12:03:41",
      "chat_session_id": "chat_5d31",
      "levels": [
        {
          "index": 0,
          "knowledge_point": {
            "title": "极限定义",
            "points": ["ε-δ 语言", "单侧极限"],
            "details": ["ε-δ 的核心是「任意 ε 都能找到 δ」…"],
            "tip": "看完要点点「我记住了」，开始第 1 关的 4 道题。",
            "doubts": [{ "id": "d1", "label": "ε-δ 语言", "why": "符号太多容易绕晕" }]
          },
          "question_ids": ["q_2b91ac", "q_77c1de", "q_9f01bc", "q_3a77de"],
          "question_count": 4
        }
      ],
      "progress": {
        "current_level": 0,
        "level_total": 3,
        "cleared_levels": 0,
        "status": "active",
        "queue": [],
        "cleared": [],
        "attempts": {},
        "doubts": {},
        "remaining": 0,
        "awaiting_knowledge": true,
        "next_question_id": null
      },
      "level": null,
      "next_question": null,
      "completed": false,
      "advanced_completed": false,
      "document_title": "高数18讲.pdf"
    }
  ]
}
```

> `progress.awaiting_knowledge: true` = 本关还没点「我记住了」。

### 12.3 `GET /study-plans/{plan_id}`

结构同 `12.2` 的单项（不含 `document_title`），`ready` 时 `level` / `next_question` 有值：

```json
{
  "id": "plan_6c2e19",
  "document_id": "doc_8f2a41c9",
  "chapter_id": "ch_01",
  "chapter_title": "第 1 讲 函数极限连续",
  "status": "ready",
  "phase": null,
  "model": "claude-sonnet",
  "error": null,
  "created_at": "2025-01-08T12:00:00",
  "updated_at": "2025-01-08T12:03:41",
  "chat_session_id": "chat_5d31",
  "levels": [{ "index": 0, "knowledge_point": { "title": "极限定义", "points": ["ε-δ 语言"], "tip": "…", "doubts": [] }, "question_ids": ["q_2b91ac"], "question_count": 1 }],
  "progress": { "current_level": 0, "level_total": 3, "cleared_levels": 0, "status": "active", "queue": ["q_2b91ac"], "cleared": [], "attempts": {}, "doubts": {}, "remaining": 1, "awaiting_knowledge": false, "next_question_id": "q_2b91ac" },
  "level": { "index": 0, "knowledge_point": { "title": "极限定义", "points": ["ε-δ 语言"], "tip": "…", "doubts": [] }, "question_ids": ["q_2b91ac"], "question_count": 1 },
  "next_question": {
    "question_id": "q_2b91ac",
    "order_index": 0,
    "stem": "设 $f(x)=…$",
    "question_type": "single_choice",
    "options": [{ "key": "A", "text": "$x=0$" }],
    "source_type": "ai_generated",
    "html_content": null,
    "answer_params": null,
    "material_id": null,
    "sub_index": null,
    "answered": false
  },
  "completed": false,
  "advanced_completed": false
}
```

不存在 → `404 {"detail":"学习路径不存在"}`。

### 12.4 `POST /study-plans/{plan_id}/remembered`

「我记住了」→ 本关题目入队，返回第一道题（响应为 `plan_out`，结构同 `12.3`）。

```http
POST /api/v1/study-plans/plan_6c2e19/remembered HTTP/1.1
Cookie: zhishi_session=...
```

已通关时直接返回通关状态（不再入队）。

### 12.5 `POST /study-plans/{plan_id}/answer`

判题 + 重排队列：答对出队，答错（含 `partial`）插回本轮队列后面的随机位置。

```http
POST /api/v1/study-plans/plan_6c2e19/answer HTTP/1.1
Cookie: zhishi_session=...
Content-Type: application/json

{
  "question_id": "q_2b91ac",
  "user_answer": "C",
  "status": null,
  "stuck_reason": null,
  "time_spent_seconds": 61,
  "attachments": []
}
```

```json
{
  "id": "plan_6c2e19",
  "document_id": "doc_8f2a41c9",
  "chapter_id": "ch_01",
  "chapter_title": "第 1 讲 函数极限连续",
  "status": "ready",
  "phase": null,
  "model": "claude-sonnet",
  "error": null,
  "created_at": "2025-01-08T12:00:00",
  "updated_at": "2025-01-08T12:10:22",
  "chat_session_id": "chat_5d31",
  "levels": [],
  "progress": {
    "current_level": 0,
    "level_total": 3,
    "cleared_levels": 0,
    "status": "active",
    "queue": ["q_77c1de", "q_9f01bc"],
    "cleared": ["q_2b91ac"],
    "attempts": {},
    "doubts": {},
    "remaining": 2,
    "awaiting_knowledge": false,
    "next_question_id": "q_77c1de"
  },
  "level": { "index": 0, "knowledge_point": { "title": "极限定义", "points": ["ε-δ 语言"], "tip": "…", "doubts": [] }, "question_ids": ["q_77c1de", "q_9f01bc"], "question_count": 2 },
  "next_question": { "question_id": "q_77c1de", "order_index": 0, "stem": "求 $\\lim…$", "question_type": "fill_blank", "options": null, "source_type": "ai_generated", "html_content": null, "answer_params": null, "material_id": null, "sub_index": null, "answered": false },
  "completed": false,
  "advanced_completed": false,
  "answer": {
    "question_id": "q_2b91ac",
    "status": "correct",
    "correct_answer": "C",
    "explanation": "…",
    "citation": null,
    "grade_method": "string",
    "string_match_status": "matched",
    "ai_reason": null,
    "attachments": [],
    "answered_count": 1,
    "total_questions": 4,
    "session_status": "active",
    "current_streak": 1,
    "completed_tasks": null
  },
  "level_cleared": false,
  "plan_completed": false,
  "next_question_id": "q_77c1de"
}
```

`status: "unknown"`（点「我不会」）会额外记一条 `reason=unknown` 的卡住记录；带 `stuck_reason` 则按该原因落库。

错误：

```json
{ "detail": "这一关还没开始，先点「我记住了」" }        // 400
{ "detail": "这道题不在本关的待答队列里" }              // 400
{ "detail": "这份学习路径已经全部通关" }                // 400
{ "detail": "学习路径还在生成中，稍等一下" }            // 400
```

### 12.6 `POST /study-plans/{plan_id}/stuck`

「我卡住了」：`reason` ∈ `concept`（概念没懂）/ `apply`（懂但不会做）/ `careless`（看错算错）/ `no_idea`（没思路）/ `unknown` / `free`。
不认识的值按 `unknown` 落库（不报错）。

```http
POST /api/v1/study-plans/plan_6c2e19/stuck HTTP/1.1
Cookie: zhishi_session=...
Content-Type: application/json

{"question_id": "q_2b91ac", "reason": "concept"}
```

```json
{ "ok": true, "reason": "concept", "attempts": 2 }
```

`attempts` = 这道题在本关累计答错次数（前端据此决定是否降难度）。

### 12.7 `POST /study-plans/{plan_id}/ask`

「我有疑惑」：点某个疑惑插入点（或自由提问），回答挂在该知识点下面（同一概念最多留 5 轮）。

```http
POST /api/v1/study-plans/plan_6c2e19/ask HTTP/1.1
Cookie: zhishi_session=...
Content-Type: application/json

{"doubt_id": "d1", "question": "ε-δ 里 δ 到底怎么找？", "level_index": 0}
```

```json
{
  "id": "plan_6c2e19",
  "document_id": "doc_8f2a41c9",
  "chapter_id": "ch_01",
  "chapter_title": "第 1 讲 函数极限连续",
  "status": "ready",
  "phase": null,
  "model": "claude-sonnet",
  "error": null,
  "created_at": "2025-01-08T12:00:00",
  "updated_at": "2025-01-08T12:20:03",
  "chat_session_id": "chat_5d31",
  "levels": [],
  "progress": {
    "current_level": 0,
    "level_total": 3,
    "cleared_levels": 0,
    "status": "active",
    "queue": ["q_77c1de"],
    "cleared": ["q_2b91ac"],
    "attempts": {},
    "doubts": {
      "0": {
        "d1": [
          { "question": "ε-δ 里 δ 到底怎么找？", "answer": "先把 |f(x)-A| 化成关于 |x-x0| 的式子，再反解 δ…", "at": "2025-01-08T12:20:03+00:00" }
        ]
      }
    },
    "remaining": 1,
    "awaiting_knowledge": false,
    "next_question_id": "q_77c1de"
  },
  "level": null,
  "next_question": null,
  "completed": false,
  "doubt": {
    "level_index": 0,
    "doubt_id": "d1",
    "question": "ε-δ 里 δ 到底怎么找？",
    "answer": "先把 |f(x)-A| 化成关于 |x-x0| 的式子，再反解 δ…",
    "at": "2025-01-08T12:20:03+00:00"
  }
}
```

失败：

```json
{ "detail": "先说说你哪里不明白" }        // 400，两个字段都空
{ "detail": "答疑失败，稍后再试" }        // 400，模型侧失败
{ "detail": "没有这一关" }                // 400，level_index 越界
```

### 12.8 `POST /study-plans/{plan_id}/doubts`

Tina 在对话里答完后，把这一轮回写进计划进度（与 `ask` 共用同一份 `doubts_json`）。

```http
POST /api/v1/study-plans/plan_6c2e19/doubts HTTP/1.1
Cookie: zhishi_session=...
Content-Type: application/json

{"level_index": 0, "doubt_id": "d1", "question": "为什么 δ 要取 min{1, ε/2}？", "answer": "因为要先保证 |x-x0|<1 才能放缩…"}
```

```json
{
  "level_index": 0,
  "doubt_id": "d1",
  "question": "为什么 δ 要取 min{1, ε/2}？",
  "answer": "因为要先保证 |x-x0|<1 才能放缩…",
  "at": "2025-01-08T12:22:10+00:00"
}
```

### 12.9 `POST /study-plans/{plan_id}/reset`

重来本关：队列恢复成关卡原始顺序，并换一场新会话记新一轮作答。响应为 `plan_out`。
已全部通关 → `400 {"detail":"这份学习路径已经全部通关"}`。

### 12.10 `GET /study-plans/{plan_id}/history`

这一章的学习记录（「查看学习」）：每关知识点 + 每题作答次数/耗时/结果。

```json
{
  "plan_id": "plan_6c2e19",
  "chapter_title": "第 1 讲 函数极限连续",
  "document_id": "doc_8f2a41c9",
  "completed": true,
  "levels": [
    {
      "index": 0,
      "title": "极限定义",
      "points": ["ε-δ 语言", "单侧极限"],
      "questions": [
        {
          "question_id": "q_2b91ac",
          "stem": "设 $f(x)=…$，则 $f(x)$ 的间断点为？",
          "question_type": "single_choice",
          "difficulty": 2,
          "attempts": 2,
          "spent_seconds": 118,
          "status": "correct",
          "last_answered_at": "2025-01-08T12:30:41"
        }
      ]
    }
  ],
  "summary": {
    "level_count": 3,
    "question_count": 12,
    "answer_count": 18,
    "total_seconds": 1840
  }
}
```

---

## 13. 对话 chat

前缀 `/api/v1/chat`。Tina 主对话：普通 JSON 或 SSE 流式；工具产生的卡片（题目 / tip / 图表 / canvas / 引导）以事件形式推给前端。

### 13.1 `POST /chat`

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `content` | str | 用户消息；`kickoff: true` 时可为空 |
| `session_id` | str | 不传则新建会话（事件里会回传新 id） |
| `collection_id` | str | 限定 RAG 检索范围 |
| `stream` | bool | `true` 走 SSE；默认 `false` |
| `crisis` | bool | 情绪危机模式 |
| `remaining_pages` | str[] | 剩余待读页（阅读陪伴上下文） |
| `kickoff` | bool | 引导开场（已有 assistant 消息时直接返回空流） |
| `attachments` | str[] | 上传图片 id |

**非流式**

```http
POST /api/v1/chat HTTP/1.1
Host: <服务器地址>
Cookie: zhishi_session=...
Content-Type: application/json

{"content": "帮我把这一章的重点串一下", "session_id": null, "collection_id": "col_5b1c7e2d", "stream": false}
```

```json
{
  "content": "这一章的主线是「极限 → 连续 → 间断点」…",
  "session_id": "chat_5d31",
  "role": "assistant",
  "reasoning_content": "用户想要章节串讲，先看检索到的分段…",
  "citations": [
    { "doc_id": "doc_8f2a41c9", "segment_id": "seg_12", "title": "第 12 页", "char_start": 20114, "char_end": 21980, "snippet": "1.5 极限运算法则…" }
  ]
}
```

**流式**

```http
POST /api/v1/chat HTTP/1.1
Host: <服务器地址>
Cookie: zhishi_session=...
Content-Type: application/json
Accept: text/event-stream

{"content": "出两道极限题练练", "session_id": "chat_5d31", "stream": true}
```

```
data: {"event":"session","session_id":"chat_5d31"}

data: {"content":"好","session_id":"chat_5d31","role":"assistant"}

data: {"content":"，先给你一道基础的。","session_id":"chat_5d31","role":"assistant"}

data: {"event":"tool_status","using":true,"session_id":"chat_5d31"}

data: {"event":"show_question","question":{"id":"q_2b91ac","stem":"设 $f(x)=…$","question_type":"single_choice","options":[{"key":"A","text":"$x=0$"}]},"session_id":"chat_5d31"}

data: {"event":"tool_status","using":false,"session_id":"chat_5d31"}

data: {"event":"tina_mood","mood":"cheerful","session_id":"chat_5d31"}

data: {"event":"assistant_saved","message_id":"msg_51af","session_id":"chat_5d31"}

data: {"event":"profile","profile":{...},"session_id":"chat_5d31"}

data: [DONE]
```

**聊天 SSE 事件全表**

| `event` | 触发 | 关键字段 |
| --- | --- | --- |
| `session` | 流开始 | `session_id` |
| （无 event） | 正文增量 | `content`、`session_id`、`role`；思考增量额外带 `reasoning_content: true` |
| `tool_status` | 模型开始/结束用工具 | `using`（bool） |
| `show_question` | Tina 出了一道题 | `question` |
| `show_tip` | Tina 存了一条 tip | `tip` |
| `show_plot` | 画函数图/统计图 | `plot` |
| `show_canvas` | 生成画布/白板内容 | `canvas` |
| `onboarding_ui` | 引导卡片 | `item`（`type`: `goal_card`/`docs_card`/`done`） |
| `tina_mood` | 表情动作 | `mood` |
| `tina_glitch` | 触发情绪危机 | `session_id` |
| `tina_style` | `/tina` 切换语气 | `tina_style`（`default`/`tsundere`） |
| `quiz_mode` | `/shuati` 进入刷题模式 | `sessions`（最近会话列表） |
| `profile` | 档案有更新 | `profile` |
| `assistant_saved` | 回复已落库 | `message_id` |
| `[DONE]` | 流结束 | — |

> `/tina`、`/shuati`、`/glitch` 这类斜杠命令由后端识别，走同样的接口、同样的 SSE 通道。

### 13.2 `GET /chat/history?session_id=`

```http
GET /api/v1/chat/history?session_id=chat_5d31 HTTP/1.1
Cookie: zhishi_session=...
```

```json
{
  "session_id": "chat_5d31",
  "kind": "chat",
  "crisis": false,
  "messages": [
    {
      "id": "msg_51ae",
      "role": "user",
      "content": "出两道极限题练练",
      "reasoning_content": null,
      "citations": null,
      "payload": null,
      "attachments": null,
      "created_at": "2025-01-08T13:01:02"
    },
    {
      "id": "msg_51af",
      "role": "assistant",
      "content": "好，先给你一道基础的。",
      "reasoning_content": null,
      "citations": [{ "doc_id": "doc_8f2a41c9", "segment_id": "seg_12", "title": "第 12 页" }],
      "payload": {
        "tools_used": true,
        "blocks": [{ "type": "text", "text": "好，先给你一道基础的。" }],
        "widgets": [
          { "id": "q_2b91ac", "stem": "设 $f(x)=…$", "question_type": "single_choice", "options": [{ "key": "A", "text": "$x=0$" }] }
        ]
      },
      "attachments": null,
      "created_at": "2025-01-08T13:01:09"
    }
  ]
}
```

`kind`：`chat` / `study` / `onboarding`。

### 13.3 `GET /chat/sessions`

```json
{
  "sessions": [
    {
      "id": "chat_5d31",
      "title": "极限章节串讲",
      "kind": "chat",
      "crisis": false,
      "created_at": "2025-01-08T13:00:00",
      "updated_at": "2025-01-08T13:01:09",
      "message_count": 8
    }
  ]
}
```

### 13.4 `DELETE /chat/sessions/{session_id}`

```json
{ "deleted": true }
```

### 13.5 `POST /chat/sessions/{session_id}/quiz-context`

告诉后端「现在在刷哪场会话 / 哪道题」，题目信息会带进对话。

```http
POST /api/v1/chat/sessions/chat_5d31/quiz-context HTTP/1.1
Cookie: zhishi_session=...
Content-Type: application/json

{"quiz_session_id": "qs_3f81ab", "question_id": "q_2b91ac"}
```

```json
{ "ok": true }
```

### 13.6 `POST /chat/sessions/{session_id}/study-context`

```http
POST /api/v1/chat/sessions/chat_5d31/study-context HTTP/1.1
Cookie: zhishi_session=...
Content-Type: application/json

{"plan_id": "plan_6c2e19", "level_index": 0, "question_id": "q_2b91ac"}
```

```json
{ "ok": true }
```

三个字段都传 `null` 表示离开关卡页、清掉上下文。

---

## 14. 伴学 companion

前缀 `/api/v1/companion`。边看资料边聊（按文档维度存历史）。

### 14.1 `POST /companion/chat`

**永远走 SSE。**

```http
POST /api/v1/companion/chat HTTP/1.1
Host: <服务器地址>
Cookie: zhishi_session=...
Content-Type: application/json
Accept: text/event-stream

{
  "document_id": "doc_8f2a41c9",
  "content": "这一段为什么要取绝对值？",
  "page_number": 12,
  "page_content": "1.5 极限运算法则…"
}
```

```
data: {"content":"因为"}

data: {"content":"放缩时要保证上界可比…"}

data: [DONE]
```

### 14.2 `GET /companion/sessions/{document_id}`

```json
{
  "document_id": "doc_8f2a41c9",
  "document_name": "高数18讲.pdf",
  "updated_at": "2025-01-08T13:20:41",
  "messages": [
    { "role": "user", "content": "这一段为什么要取绝对值？", "created_at": "2025-01-08T13:20:30", "citations": null },
    { "role": "assistant", "content": "因为放缩时要保证上界可比…", "created_at": "2025-01-08T13:20:41", "citations": [] }
  ]
}
```

---

## 15. 笔记与分析 analytics / notes

前缀为 `/api/v1`（没有二级前缀），所以路径就是 `/api/v1/analytics/*`、`/api/v1/notes/*`。

### 15.1 `GET /analytics/stats`

```http
GET /api/v1/analytics/stats HTTP/1.1
Cookie: zhishi_session=...
```

```json
{
  "documents": {
    "total": 6,
    "indexed": 5,
    "processing": 1,
    "failed": 0,
    "study_zone": 6,
    "with_questions": 4
  },
  "questions": {
    "total": 1820,
    "answered": 240,
    "correct": 176,
    "wrong": 52,
    "unknown": 12,
    "accuracy_rate": 0.733
  },
  "document_progress": [
    {
      "document_id": "doc_8f2a41c9",
      "document_name": "高数18讲.pdf",
      "question_total": 824,
      "answered_count": 120,
      "correct_count": 88,
      "wrong_count": 26,
      "unknown_count": 6,
      "accuracy_rate": 0.733
    }
  ],
  "recent_sessions": [
    {
      "id": "qs_3f81ab",
      "document_id": "doc_8f2a41c9",
      "document_name": "高数18讲.pdf",
      "status": "completed",
      "total_questions": 10,
      "answered_count": 10,
      "started_at": "2025-01-08T11:00:00",
      "finished_at": "2025-01-08T11:09:12"
    }
  ],
  "recent_answers": [
    {
      "question_id": "q_2b91ac",
      "stem": "设 $f(x)=…$",
      "status": "correct",
      "document_id": "doc_8f2a41c9",
      "document_name": "高数18讲.pdf",
      "answered_at": "2025-01-08T11:05:33"
    }
  ]
}
```

### 15.2 `GET /analytics/tag-stats?document_id=`

```json
{
  "by_tag": [
    { "tag": "极限", "question_type": "", "correct_count": 40, "wrong_count": 18, "unknown_count": 2, "total_attempts": 60, "accuracy_rate": 0.667 }
  ],
  "by_question_type": [
    { "tag": "single_choice", "question_type": "single_choice", "correct_count": 120, "wrong_count": 30, "unknown_count": 6, "total_attempts": 156, "accuracy_rate": 0.769 }
  ]
}
```

### 15.3 `GET /analytics/activity`

```json
{
  "today_active_seconds": 1840,
  "total_active_seconds": 48210,
  "today_quiz_seconds": 620,
  "total_quiz_seconds": 12040,
  "due_review_count": 0,
  "unorganized_doc_count": 1
}
```

### 15.4 `POST /analytics/activity`

前端定时上报活跃秒数。

```http
POST /api/v1/analytics/activity HTTP/1.1
Cookie: zhishi_session=...
Content-Type: application/json

{"seconds": 60}
```

```json
{
  "today_active_seconds": 1900,
  "total_active_seconds": 48270,
  "today_quiz_seconds": 620,
  "total_quiz_seconds": 12040,
  "due_review_count": 0,
  "unorganized_doc_count": 1
}
```

### 15.5 `GET /analytics/streak`

```json
{
  "active_days": 23,
  "current_streak": 5,
  "best_streak": 11,
  "heatmap": [
    { "date": "2025-01-06", "seconds": 1200 },
    { "date": "2025-01-07", "seconds": 0 },
    { "date": "2025-01-08", "seconds": 1900 }
  ]
}
```

### 15.6 `POST /analytics/learning-report`

等价于 `POST /api/v1/reports/generate`（见 16.1）。

```json
{
  "report": {
    "id": "note_r_88ab",
    "title": "学习报告 2025-01-08",
    "content_md": "## 本周概览\n\n- 刷题 240 道，正确率 73%…",
    "collection_id": null,
    "note_type": "report",
    "created_at": "2025-01-08T14:00:12"
  },
  "saved_to_notes": true
}
```

### 15.7 笔记

**`POST /notes`**

```http
POST /api/v1/notes HTTP/1.1
Cookie: zhishi_session=...
Content-Type: application/json

{
  "title": "极限运算法则",
  "content_md": "1. 四则运算的前提是各自极限存在…",
  "folder": "高数",
  "document_id": "doc_8f2a41c9",
  "page_number": 12,
  "tags": ["极限"],
  "is_draft": false
}
```

```json
{
  "id": "note_77c2",
  "title": "极限运算法则",
  "content_md": "1. 四则运算的前提是各自极限存在…",
  "note_type": "manual",
  "folder": "高数",
  "document_id": "doc_8f2a41c9",
  "document_name": "高数18讲.pdf",
  "question_id": null,
  "page_number": 12,
  "tags": ["极限"],
  "is_draft": false,
  "created_at": "2025-01-08T14:10:00",
  "updated_at": "2025-01-08T14:10:00"
}
```

**`GET /notes?document_id=&note_type=&folder=&limit=100`**

```json
{
  "notes": [ { "id": "note_77c2", "title": "极限运算法则", "content_md": "…", "note_type": "manual", "folder": "高数", "document_id": "doc_8f2a41c9", "document_name": "高数18讲.pdf", "question_id": null, "page_number": 12, "tags": ["极限"], "is_draft": false, "created_at": "2025-01-08T14:10:00", "updated_at": "2025-01-08T14:10:00" } ],
  "total": 1
}
```

`note_type`：`manual`（手写笔记）/ `tip`（划选 tip）/ `report`（学习报告）/ `question_reflection`（做题思路）。

**`GET /notes/{note_id}`** —— 单条 `NoteItem`；不存在 `404 {"detail":"笔记不存在"}`。

**`PATCH /notes/{note_id}`** —— 字段全部可选，只更新传入的。

```json
{ "title": "极限运算法则（补充）", "content_md": "…", "folder": "高数", "tags": ["极限", "连续"], "is_draft": true }
```

**`DELETE /notes/{note_id}`**

```json
{ "ok": true }
```

**`POST /notes/tips`** —— 阅读页划选存 tip

```json
{ "document_id": "doc_8f2a41c9", "page_number": 12, "title": "这个放缩很关键", "content": "先保证 |x-x0|<1 才能放缩", "tags": ["放缩"] }
```

响应为 `NoteItem`（`note_type: "tip"`）。

**`GET /notes/tips/{document_id}`** —— 该文档所有 tip（`NoteListResult`）。

**`GET /notes/tip-tags`**

```json
{ "tags": ["放缩", "定义", "易错"] }
```

**`GET /notes/folders`**

```json
{
  "folders": [
    { "name": "高数", "count": 12 },
    { "name": "英语", "count": 3 }
  ]
}
```

**`POST /notes/folders`**

```json
{ "name": "线代" }
```

```json
{ "name": "线代" }
```

空名 → `400 {"detail":"文件夹名不能为空"}`。

---

## 16. 报告 / 针对训练 / Dashboard

前缀 `/api/v1`。

### 16.1 `POST /reports/generate`

调用 LLM 生成学习报告，并自动存成一条 `note_type: "report"` 的笔记。

```http
POST /api/v1/reports/generate HTTP/1.1
Cookie: zhishi_session=...
```

```json
{
  "report": {
    "id": "note_r_88ab",
    "title": "学习报告 2025-01-08",
    "content_md": "## 本周概览\n\n- 刷题 240 道，正确率 73%\n- 薄弱知识点：级数、中值定理\n\n## 建议\n\n1. 先把级数收敛判别过一遍…",
    "collection_id": null,
    "note_type": "report",
    "created_at": "2025-01-08T14:00:12"
  },
  "saved_to_notes": true
}
```

### 16.2 `GET /reports`

```json
{
  "reports": [
    { "id": "note_r_88ab", "title": "学习报告 2025-01-08", "content_md": "…", "collection_id": null, "note_type": "report", "created_at": "2025-01-08T14:00:12" }
  ],
  "total": 1
}
```

### 16.3 `GET /reports/latest`

单条报告对象；没有报告时返回 `null`。

### 16.4 `GET /reports/{report_id}`

单条报告对象；不存在 `404 {"detail":"报告不存在"}`。

### 16.5 `POST /training/targeted/start`

针对薄弱知识点开一场训练（自动挑错题/不会的题）。已有活跃训练会话且 `force_new=false` 时直接复用。

```http
POST /api/v1/training/targeted/start HTTP/1.1
Cookie: zhishi_session=...
Content-Type: application/json

{"report_id": "note_r_88ab", "force_new": false}
```

```json
{
  "session": {
    "id": "qs_9a12cd",
    "title": "针对训练",
    "status": "active",
    "document_id": null,
    "collection_id": null,
    "group_id": null,
    "total_questions": 10,
    "answered_count": 0,
    "mode": "instant",
    "progress_index": 0,
    "started_at": "2025-01-08T14:05:00",
    "finished_at": null,
    "questions": [ /* 同 10.1 的题目快照 */ ]
  },
  "weak_tags": [
    { "tag": "级数", "wrong_count": 6, "correct_count": 2, "accuracy_rate": 0.25 }
  ],
  "question_ids": ["q_11aa22", "q_33bb44"],
  "report_id": "note_r_88ab",
  "rationale": null,
  "agent_session_id": "8b1f0c7e-2d34-4a91-9e77-1c2b3a4d5e6f"
}
```

### 16.6 `GET /training/targeted/reports/{report_id}/active-session`

```json
{
  "session_id": "qs_9a12cd",
  "report_id": "note_r_88ab",
  "answered_count": 3,
  "total_questions": 10,
  "agent_session_id": "8b1f0c7e-2d34-4a91-9e77-1c2b3a4d5e6f",
  "status": "active"
}
```

没有进行中的会话 → `null`。

### 16.7 `GET /training/targeted/sessions/{session_id}`

续做：返回与 `start` 相同的结构（`session` 带题目）。

### 16.8 `POST /training/targeted/tutor/{agent_session_id}`

训练教练对话。`stream: true` 时返回 SSE（注意：当前实现是**先算完再一次性推一帧**）。

```http
POST /api/v1/training/targeted/tutor/8b1f0c7e-2d34-4a91-9e77-1c2b3a4d5e6f HTTP/1.1
Cookie: zhishi_session=...
Content-Type: application/json

{"content": "级数这块我完全没思路", "stream": false}
```

```json
{
  "role": "assistant",
  "content": "先分清正项级数和交错级数：正项级数优先比值/根值判别法…",
  "agent_session_id": "8b1f0c7e-2d34-4a91-9e77-1c2b3a4d5e6f"
}
```

### 16.9 `GET /dashboard/suggestions`

```json
{
  "suggestions": [
    "有文档正在处理中，稍后回来查看",
    "继续加油，保持学习节奏"
  ]
}
```

---

## 17. 提醒 / 计划 / 成就

前缀 `/api/v1`。

### 17.1 `GET /reminders?filter=today`

`filter`：`today`（默认）/ `week` / `done` / `all`。

```json
{
  "reminders": [
    { "id": "rem_01", "title": "背 50 个单词", "remind_date": "2025-01-08", "done": false, "created_at": "2025-01-07T20:00:00" }
  ],
  "auto_review": null
}
```

### 17.2 `POST /reminders`

```http
POST /api/v1/reminders HTTP/1.1
Cookie: zhishi_session=...
Content-Type: application/json

{"title": "背 50 个单词", "remind_date": "2025-01-08"}
```

```json
{ "id": "rem_01", "title": "背 50 个单词", "remind_date": "2025-01-08", "done": false }
```

### 17.3 `PATCH /reminders/{reminder_id}`

```json
{ "title": "背 80 个单词", "remind_date": "2025-01-09", "done": true }
```

```json
{ "id": "rem_01", "title": "背 80 个单词", "remind_date": "2025-01-09", "done": true }
```

### 17.4 `DELETE /reminders/{reminder_id}`

```json
{ "deleted": true }
```

### 17.5 `GET /plans`（学习计划，与关卡学习无关）

```json
{
  "plans": [
    { "id": "plan_1a2b", "title": "寒假冲刺", "goal": "数一 120+", "task_count": 12, "done_count": 5, "created_at": "2025-01-05T09:00:00" }
  ]
}
```

### 17.6 `POST /plans`

```json
{ "title": "寒假冲刺", "goal": "数一 120+" }
```

```json
{ "id": "plan_1a2b", "title": "寒假冲刺", "goal": "数一 120+", "task_count": 0, "done_count": 0, "created_at": null }
```

### 17.7 `DELETE /plans/{plan_id}`

```json
{ "deleted": true }
```

### 17.8 `GET /plans/tasks/month?month=2025-01`

返回数组（不是对象）：

```json
[
  {
    "id": "pt_01",
    "plan_id": "plan_1a2b",
    "title": "高数第 1 讲",
    "due_date": "2025-01-09",
    "done": false,
    "position": 0,
    "completed_at": null,
    "created_at": "2025-01-05T09:01:00"
  }
]
```

### 17.9 `POST /plans/{plan_id}/tasks`

```json
{ "title": "高数第 1 讲", "due_date": "2025-01-09" }
```

响应为单个 task 对象（结构同上）。

### 17.10 `PATCH /plans/tasks/{task_id}`

```json
{ "title": "高数第 1 讲（含课后题）", "due_date": "2025-01-10", "done": true }
```

响应为单个 task 对象。

### 17.11 `DELETE /plans/tasks/{task_id}`

```json
{ "deleted": true }
```

### 17.12 `GET /achievements`

```json
{
  "achievements": [
    {
      "id": "first_quiz",
      "name": "初次开刷",
      "description": "完成第一场刷题",
      "icon": "🎯",
      "target": 1,
      "progress": 1,
      "unlocked": true,
      "unlocked_at": "2025-01-06T10:00:00"
    }
  ],
  "newly_unlocked": ["first_quiz"]
}
```

---

## 18. 目标 / 今日任务 / 用户档案

前缀 `/api/v1`。今日任务**没有「手动勾选完成」接口**——完成状态由后端 checker 自动判定。

### 18.1 `GET /me/goal`

没有目标时返回 `null`。

```json
{
  "id": "goal_01",
  "text": "三个月内把数一强化过完",
  "attributes": { "subject": "math", "deadline": "2025-04-01" },
  "valid_until": "2025-04-01",
  "status": "active",
  "created_at": "2025-01-05T09:00:00"
}
```

### 18.2 `PUT /me/goal`

```http
PUT /api/v1/me/goal HTTP/1.1
Cookie: zhishi_session=...
Content-Type: application/json

{
  "text": "三个月内把数一强化过完",
  "attributes": {"subject": "math"},
  "valid_until": "2025-04-01"
}
```

响应为 `GoalOut`；`text` 为空等非法输入 → `400`。

### 18.3 `GET /tasks/today`

```json
{
  "goal": { "id": "goal_01", "text": "三个月内把数一强化过完", "attributes": {"subject": "math"}, "valid_until": "2025-04-01", "status": "active", "created_at": "2025-01-05T09:00:00" },
  "tasks": [
    {
      "id": "task_7781",
      "goal_id": "goal_01",
      "for_date": "2025-01-08",
      "title": "刷 10 道极限题",
      "description": "来自《高数18讲》第 1 讲",
      "kind": "quiz",
      "payload": { "document_id": "doc_8f2a41c9", "count": 10, "tags": ["极限"] },
      "checker": "quiz_count",
      "status": "pending",
      "href": "/quiz?document_id=doc_8f2a41c9&count=10",
      "action": "去完成",
      "due_at": "2025-01-08T23:59:59",
      "completed_at": null,
      "expired_at": null
    }
  ],
  "pending_count": 1,
  "expired_count": 0,
  "onboarding_session_id": "chat_0a1b",
  "completed_tasks": null,
  "day_complete": false,
  "refill_pending": false
}
```

### 18.4 `POST /tasks/today/ensure`

先跑一次完成判定，再补齐今日任务（数量不足时派新任务）。响应结构同 `GET /tasks/today`。

### 18.5 `GET /tasks/history?days=60`

`days` 范围 1–180。

```json
{
  "tasks": [
    { "id": "task_7781", "goal_id": "goal_01", "for_date": "2025-01-08", "title": "刷 10 道极限题", "description": "来自《高数18讲》第 1 讲", "kind": "quiz", "payload": {}, "checker": "quiz_count", "status": "completed", "href": "/quiz?document_id=doc_8f2a41c9", "action": "去完成", "due_at": "2025-01-08T23:59:59", "completed_at": "2025-01-08T15:20:00", "expired_at": null }
  ],
  "completed_tasks": [{ "id": "task_7781", "title": "刷 10 道极限题" }]
}
```

### 18.6 `POST /tasks/{task_id}/restore`

把误判/过期的任务恢复成待办。

```json
{
  "task": { "id": "task_7781", "goal_id": "goal_01", "for_date": "2025-01-08", "title": "刷 10 道极限题", "description": null, "kind": "quiz", "payload": {}, "checker": "quiz_count", "status": "pending", "href": "/quiz?document_id=doc_8f2a41c9", "action": "去完成", "due_at": "2025-01-08T23:59:59", "completed_at": null, "expired_at": null },
  "completed_tasks": null
}
```

任务不存在 → `404`；状态不允许恢复 → `400`。

### 18.7 `GET /me/profile`

```json
{
  "user_id": 1,
  "nickname": "小明",
  "role": "student",
  "onboarding_status": "done",
  "has_goal": true,
  "goal": { "id": "goal_01", "text": "三个月内把数一强化过完", "attributes": null, "valid_until": "2025-04-01", "status": "active", "created_at": "2025-01-05T09:00:00" },
  "onboarding_session_id": "chat_0a1b",
  "tina_style": "default",
  "study_tier": "normal",
  "task_max_daily_count": 3,
  "task_max_study_minutes": 60
}
```

`tina_style`：`default` / `tsundere`；`study_tier`：`gentle`（轻松）/ `normal`（标准）/ `strict`（严格）。

### 18.8 `PUT /me/profile`

字段全部可选，只更新传入的。

```http
PUT /api/v1/me/profile HTTP/1.1
Cookie: zhishi_session=...
Content-Type: application/json

{
  "nickname": "小明",
  "role": "student",
  "onboarding_status": "done",
  "tina_style": "tsundere",
  "study_tier": "strict",
  "task_max_daily_count": 4,
  "task_max_study_minutes": 90
}
```

响应为 `ProfileOut`（结构同 18.7）。

### 18.9 `GET /onboarding/session?replay=false`

引导会话状态。`replay=true` 会重建引导会话。

```json
{
  "session_id": "chat_0a1b",
  "profile": { "user_id": 1, "nickname": null, "role": null, "onboarding_status": "pending", "has_goal": false, "goal": null, "onboarding_session_id": "chat_0a1b", "tina_style": "default", "study_tier": "normal", "task_max_daily_count": null, "task_max_study_minutes": null },
  "messages": [],
  "needs_kickoff": true
}
```

引导对话本身走 `POST /api/v1/chat`（带 `kickoff: true`）。

---

## 19. 系统设置 system

前缀 `/api/v1/system`。写操作都会**落盘**到 `backend/config.yml` 或 `tina.env`（改完即时生效，不用重启）。

### 19.1 `GET /system/mineru`

```http
GET /api/v1/system/mineru HTTP/1.1
Cookie: zhishi_session=...
```

```json
{
  "mode": "cloud",
  "api_token": "eyJhbGciOi…",
  "api_base": "https://mineru.net",
  "model_version": "vlm",
  "pdf_parse_policy": "smart",
  "ocr_via_gateway": true,
  "config_path": "D:\\...\\backend\\config.yml",
  "installed": false,
  "available": true,
  "installing": false,
  "install_dir": "D:\\...\\backend\\.mineru"
}
```

`mode`：`local`（本地 mineru-api）/ `cloud`（mineru.net）；`model_version`：`pipeline` / `vlm`；
`pdf_parse_policy`：`smart`（自动判断）/ `all`（所有 PDF 都过 OCR）/ `scanned_only`。

### 19.2 `PUT /system/mineru`

```http
PUT /api/v1/system/mineru HTTP/1.1
Cookie: zhishi_session=...
Content-Type: application/json

{
  "mode": "cloud",
  "api_token": "eyJhbGciOi…",
  "api_base": "https://mineru.net",
  "model_version": "vlm",
  "pdf_parse_policy": "smart",
  "ocr_via_gateway": false
}
```

响应为 `MineruSettingsOut`（结构同 19.1）。

云端模式但没填 token → `400 {"detail":"云端模式需要填写 MinerU API Token（在 mineru.net 管理页创建）"}`。

### 19.3 `POST /system/mineru/install`

一键装 MinerU 到独立环境（后台执行）。

```json
{ "state": "installing", "log": ["开始安装 MinerU（依赖体积约 2–4GB，请耐心等待）"], "install_dir": "D:\\...\\backend\\.mineru", "installed": false }
```

### 19.4 `GET /system/mineru/install/status`

```json
{
  "state": "installing",
  "log": ["开始安装 MinerU（依赖体积约 2–4GB，请耐心等待）", "正在创建环境: …\\.mineru\\venv", "正在安装依赖…"],
  "install_dir": "D:\\...\\backend\\.mineru",
  "installed": false
}
```

`state`：`idle` / `installing` / `done` / `failed`；`log` 只保留最近 30 行。

### 19.5 `POST /system/mineru/release`

```json
{ "released": true }
```

### 19.6 `GET /system/llm`

默认走 zhixu 云端网关；用户可在设置页切到「直连模型 API」（`mode=direct`）。响应始终带内置模型目录 `models`。

```json
{
  "api_key": "sk-****a1b2",
  "api_key_set": true,
  "base_url": "https://api.zhixu.example.com/v1",
  "model_name": "deepseek-flash",
  "env_path": "D:\\...\\backend\\tina.env",
  "provider": "gateway",
  "gateway_ready": true,
  "gateway_email": "alice@example.com",
  "local_key_set": false,
  "ocr_via_gateway": true,
  "mode": "gateway",
  "provider_id": "gateway",
  "provider_name": "竹渐云端网关",
  "direct_ready": false,
  "models": [
    {
      "id": "zhipu:glm-5.3-flash",
      "provider_id": "zhipu",
      "provider_name": "智谱 BigModel",
      "model_id": "glm-5.3-flash",
      "label": "GLM-5.3-Flash",
      "base_url": "https://open.bigmodel.cn/api/paas/v4",
      "context_window": 1000000,
      "max_output": 131072,
      "modalities": ["text", "image", "video", "file"],
      "pricing": { "currency": "CNY", "input": 0.8, "output": 2.8, "cache_hit": 0.23 },
      "tags": ["首选", "多模态", "1M 上下文"],
      "recommended": true
    }
  ]
}
```

`provider`：`gateway`（云端网关）/ `tina_env`（未登录时的旧兼容视图）/ `direct`（直连模型 API）；`mode`：`gateway` / `direct`。

### 19.7 `PUT /system/llm`

切回网关：

```json
{ "mode": "gateway" }
```

切换/保存直连模型（`model_id` 必须在 `GET /system/llm` 的 `models` 目录中）：

```json
{
  "mode": "direct",
  "provider_id": "qwen",
  "model_id": "qwen3.8-flash",
  "api_key": "sk-供应商Key"
}
```

规则：
- `mode=direct` 时写入 `tina.env`：`LLM_MODE=direct`、`LLM_PROVIDER`、`LLM_API_KEY`、`BASE_URL`（目录内置地址）、`MODEL_NAME`；响应只回显脱敏 Key；
- 同一供应商已有 Key 时 `api_key` 可留空复用；切换供应商必须填新 Key（否则 400 `LLM_API_KEY_REQUIRED`）；不支持的模型 400 `LLM_MODEL_UNSUPPORTED`；
- 不带 `mode` 的旧请求保留原兼容行为：`api_key/base_url/model_name` 写 `tina.env`，但**不会**改变默认网关路由；
- `ocr_via_gateway` 写进 `config.yml`。响应为 `LlmSettingsOut`。

### 19.8 `GET /system/ocr`

扫描件解析现在走哪条路。

```json
{
  "ocr_via_gateway": true,
  "gateway_ready": true,
  "effective": "gateway"
}
```

`effective`：`gateway`（走 zhixu 云端 OCR）/ `mineru`（回本地或 mineru.net）。

### 19.9 `GET /system/plugins`

```http
GET /api/v1/system/plugins HTTP/1.1
Cookie: zhishi_session=...
```

```json
{
  "builtin": [
    {
      "plugin_id": "english",
      "name": "英语",
      "description": "音标释义、卷子与听力",
      "enabled": true,
      "routes": ["/dict", "/dict/batch", "/papers"],
      "tools": ["english_lookup_word"],
      "prompt": true,
      "source": "builtin",
      "official": true,
      "version": "1.0.0",
      "features": ["dict", "papers"],
      "permissions": ["network"]
    }
  ],
  "external": [
    {
      "plugin_id": "demo-lab",
      "name": "Demo Lab",
      "version": "0.1.0",
      "enabled": true,
      "routes": ["/ping"],
      "tools": [],
      "prompt": false,
      "source": "external",
      "trust": "local",
      "data_dir": "D:\\...\\storage\\plugins\\demo-lab\\data"
    }
  ],
  "mcp": {
    "configured": false,
    "connected": false,
    "servers": []
  },
  "hooks": { "answer.graded": ["english@100"], "question.presented": ["english@100"] },
  "skills": [
    {
      "skill_id": "english-words",
      "name": "英语单词",
      "description": "查词与音标",
      "when_to_use": "用户问生词时",
      "version": "1.0.0",
      "allowed_tools": ["english_lookup_word"],
      "source": "bundled",
      "plugin_id": "english",
      "path": "D:\\...\\backend\\skills\\english-words\\SKILL.md",
      "size": 1840
    }
  ],
  "skills_dir": "D:\\...\\backend\\skills",
  "errors": [],
  "plugins_dir": "D:\\...\\storage\\plugins",
  "api_version": 1,
  "allow_unsigned": false
}
```

### 19.10 `PUT|PATCH /system/plugins/{plugin_id}`

启停一个插件（写回 `config.yml` 并 reload，不用重启）。两个方法语义完全一样，`PATCH` 是新前端用的。

```http
PATCH /api/v1/system/plugins/english HTTP/1.1
Cookie: zhishi_session=...
Content-Type: application/json

{"enabled": false}
```

响应为完整的插件状态（结构同 19.9）。插件不存在 → `404 {"detail":"没有这个插件：xxx"}`。

### 19.11 `GET /system/plugins/{plugin_id}/config`

读外部插件的设置声明 + 当前值（`secret: true` 的项打码成 `••••••`）。

```json
{
  "plugin_id": "demo-lab",
  "settings": [
    { "key": "max_words", "label": "最多查词数", "type": "number", "default": 20 },
    { "key": "api_token", "label": "API Token", "type": "string", "secret": true }
  ],
  "values": { "max_words": 20, "api_token": "••••••" },
  "declared_keys": ["api_token", "max_words"]
}
```

内置插件没有 `plugin.json` → `{"plugin_id": "english", "settings": [], "values": {}, "error": "..."}`。

### 19.12 `PUT /system/plugins/{plugin_id}/config`

只接受清单里声明过的 key，并按声明的 `type` 转换。

```http
PUT /api/v1/system/plugins/demo-lab/config HTTP/1.1
Cookie: zhishi_session=...
Content-Type: application/json

{"values": {"max_words": 30, "api_token": "tok_xxx"}}
```

```json
{
  "ok": true,
  "plugin_id": "demo-lab",
  "values": { "max_words": 30, "api_token": "tok_xxx" }
}
```

body 不是 `{"values": {...}}` → `400`。

### 19.13 `POST /system/plugins/install`

两种 body，按 `Content-Type` 区分。

**上传 zip**

```http
POST /api/v1/system/plugins/install HTTP/1.1
Cookie: zhishi_session=...
Content-Type: multipart/form-data; boundary=----WebKitFormBoundaryXk29f

------WebKitFormBoundaryXk29f
Content-Disposition: form-data; name="file"; filename="demo-lab.zip"
Content-Type: application/zip
<二进制>
------WebKitFormBoundaryXk29f
Content-Disposition: form-data; name="sha256"

9f2a1c...
------WebKitFormBoundaryXk29f--
```

**指定本机目录**

```http
POST /api/v1/system/plugins/install HTTP/1.1
Cookie: zhishi_session=...
Content-Type: application/json

{"path": "scratch/plugin-demo", "sha256": null}
```

```json
{
  "ok": true,
  "install": { "plugin_id": "demo-lab", "version": "0.1.0", "message": "已安装 demo-lab 0.1.0", "backup": null },
  "plugin": { "plugin_id": "demo-lab", "name": "Demo Lab", "enabled": true, "routes": ["/ping"], "tools": [], "source": "external" },
  "errors": [],
  "plugins_dir": "D:\\...\\storage\\plugins"
}
```

装好但加载失败时，`install.message` 会追加「，但加载失败：<原因>」。Content-Type 不支持 → `400`。

### 19.14 `DELETE /system/plugins/{plugin_id}`

卸载外部插件（删代码，**保留 `data/`**）。内置插件不能卸载。

```json
{
  "ok": true,
  "uninstall": { "plugin_id": "demo-lab", "removed": true },
  "errors": [],
  "plugins_dir": "D:\\...\\storage\\plugins"
}
```

内置插件 → `400 {"detail":"english 是内置插件，不能卸载；要停用请用 PATCH /plugins/english"}`。

### 19.15 `POST /system/plugins/reload`

重载配置并重连 MCP（会断开现有 MCP 会话；正在进行的对话不受影响）。响应为插件状态（结构同 19.9）。

### 19.16 `GET /system/skills`

```json
{
  "skills": [
    {
      "skill_id": "english-words",
      "name": "英语单词",
      "description": "查词与音标",
      "when_to_use": "用户问生词时",
      "version": "1.0.0",
      "allowed_tools": ["english_lookup_word"],
      "source": "bundled",
      "plugin_id": "english",
      "path": "D:\\...\\backend\\skills\\english-words\\SKILL.md",
      "size": 1840
    }
  ],
  "errors": [],
  "user_dir": "D:\\...\\backend\\skills",
  "bundled_dir": "D:\\...\\backend\\skills"
}
```

### 19.17 `GET /system/skills/{skill_id}`

返回 `SKILL.md` 原文（不渲染、不裁剪）。

```json
{
  "skill": { "skill_id": "english-words", "name": "英语单词", "source": "bundled", "description": "查词与音标" },
  "content": "# 英语单词\n\n遇到生词时先调用 english_lookup_word…"
}
```

不存在 → `400 {"detail":"没有这个技能：xxx。当前可用：english-words"}`。

### 19.18 `GET /system/prompts`

```json
{
  "prompts": [
    {
      "category": "chat",
      "name": "zhishi_agent",
      "file": "zhishi_agent.md.j2",
      "title": "主对话人设（Tina）",
      "description": "Tina 的完整人设、工具使用规则、回答风格。每次聊天都会带上。",
      "size": 8123
    }
  ],
  "count": 1
}
```

### 19.19 `GET /system/prompts/{category}/{name}`

返回**未渲染**的模板原文（`{{ tier }}` 这类变量原样保留）。

```json
{
  "category": "chat",
  "name": "zhishi_agent",
  "file": "zhishi_agent.md.j2",
  "title": "主对话人设（Tina）",
  "description": "Tina 的完整人设、工具使用规则、回答风格。每次聊天都会带上。",
  "content": "你是 Tina，一个…{% if tier == 'strict' %}…{% endif %}",
  "size": 8123
}
```

路径非法 → `400 {"detail":"提示词路径不合法"}`；不存在 → `400 {"detail":"没有这个提示词：chat/xxx"}`。

---

## 20. 图片上传 uploads

前缀 `/api/v1/uploads`。对话/答题里的照片都走这里，返回的 `id` 放进 `attachments`。

### 20.1 `POST /uploads/image`

限制：`png/jpg/jpeg/gif/webp`，单张 ≤ 16MB。

```http
POST /api/v1/uploads/image HTTP/1.1
Host: <服务器地址>
Cookie: zhishi_session=...
Content-Type: multipart/form-data; boundary=----WebKitFormBoundaryXk29f

------WebKitFormBoundaryXk29f
Content-Disposition: form-data; name="file"; filename="草稿纸.jpg"
Content-Type: image/jpeg
<二进制>
------WebKitFormBoundaryXk29f--
```

```json
{
  "id": "3f2b1c9d8e7a4b56c1d2e3f4a5b6c7d8.jpg",
  "url": "/api/v1/uploads/3f2b1c9d8e7a4b56c1d2e3f4a5b6c7d8.jpg",
  "filename": "草稿纸.jpg"
}
```

失败：`400 {"detail":"不支持的图片格式：heic"}` / `{"detail":"空文件"}` / `{"detail":"图片过大（上限 16MB）"}`。

### 20.2 `GET /uploads/{name}`

```http
HTTP/1.1 200 OK
Content-Type: image/jpeg
Cache-Control: private, max-age=86400
```

非法文件名 → `400 {"detail":"非法文件名"}`；不存在 → `404 {"detail":"文件不存在"}`。

### 20.3 `GET /uploads/stats`

```json
{ "count": 42, "bytes": 18342104 }
```

### 20.4 `POST /uploads/cleanup?days=30`

`days=0` = 全清（回顾里就看不到旧图了）。

```json
{ "deleted": 17, "freed_bytes": 9218401 }
```

---

## 21. 后台作业 jobs

前缀 `/api/v1/jobs`。长活统一「立刻返回 job_id + 后台跑 + 轮询这里」。

### 21.1 `GET /jobs?active=false&limit=50`

```json
{
  "jobs": [
    {
      "id": "a1b2c3d4e5f6",
      "kind": "import_package",
      "title": "导入《高数18讲.zip》",
      "document_id": null,
      "key": "import:9f2a1c…",
      "status": "running",
      "message": "正在分段…",
      "progress": 0.65,
      "result": null,
      "error": null,
      "created_at": "2025-01-08T15:00:00",
      "updated_at": "2025-01-08T15:01:12"
    }
  ]
}
```

`status`：`queued` / `running` / `done` / `failed` / `cancelled`。

### 21.2 `GET /jobs/{job_id}`

```json
{
  "id": "a1b2c3d4e5f6",
  "kind": "import_package",
  "title": "导入《高数18讲.zip》",
  "document_id": "doc_8f2a41c9",
  "key": "import:9f2a1c…",
  "status": "done",
  "message": "完成",
  "progress": 1.0,
  "result": {
    "document_id": "doc_8f2a41c9",
    "page_count": 412,
    "imported_questions": 824,
    "reused_questions": 12,
    "has_original": true
  },
  "error": null,
  "created_at": "2025-01-08T15:00:00",
  "updated_at": "2025-01-08T15:03:41"
}
```

失败时：

```json
{ "status": "failed", "message": "失败", "error": "ValueError: 包内缺少 parsed.md", "progress": null }
```

不存在或已过期 → `404 {"detail":"作业不存在或已过期"}`。

---

## 22. 插件路由

插件注册的接口统一挂在 `/api/v1/plugins/<plugin_id><path>`，由 `plugin_registry.mount_routes(app)` 在启动时挂载；
启停插件会动态增删这些路由（无需重启）。

### 22.1 内置英语插件（`english`）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/v1/plugins/english/dict?word=integral` | 查音标 + 中文释义 |
| POST | `/api/v1/plugins/english/dict/batch` | 批量查词（一次最多 20 个） |
| GET | `/api/v1/plugins/english/papers` | 卷子列表 |
| POST | `/api/v1/plugins/english/papers` | 把已上传文档登记成卷子 |
| GET | `/api/v1/plugins/english/papers/{paper_id}` | 卷子实体（含 `extensions`） |
| DELETE | `/api/v1/plugins/english/papers/{paper_id}` | 删除卷子 |
| POST | `/api/v1/plugins/english/papers/{paper_id}/audio` | 上传听力音频 |
| GET | `/api/v1/plugins/english/papers/{paper_id}/audio/{audio_id}` | 播放/下载音频 |

**`GET /plugins/english/dict?word=integral`**

```http
GET /api/v1/plugins/english/dict?word=integral HTTP/1.1
Cookie: zhishi_session=...
```

```json
{
  "word": "integral",
  "phonetic": "/ˈɪntɪɡrəl/",
  "meanings": ["adj. 必需的；完整的", "n. 【数学】积分"]
}
```

查不到返回 `{}`（前端只保留发音按钮）。

**`POST /plugins/english/dict/batch`**

```json
{ "words": ["integral", "derivative"] }
```

```json
{
  "results": {
    "integral": { "word": "integral", "phonetic": "/ˈɪntɪɡrəl/", "meanings": ["n. 积分"] },
    "derivative": { "word": "derivative", "phonetic": "/dɪˈrɪvətɪv/", "meanings": ["n. 导数"] }
  },
  "cache": { "size": 128, "max": 2000, "miss_ttl": 3600, "hits": 96, "misses": 32, "network": 32 }
}
```

**`POST /plugins/english/papers`**

```json
{ "document_id": "doc_8f2a41c9", "title": "2024 英语一 真题", "kind": "exam", "collection_id": "col_en_01", "answer_key": { "1": "A", "2": "C" } }
```

```json
{
  "paper": {
    "paper_id": "paper_3f2a",
    "document_id": "doc_8f2a41c9",
    "title": "2024 英语一 真题",
    "kind": "exam",
    "audio_count": 0,
    "created_at": "2025-01-08T16:00:00",
    "updated_at": "2025-01-08T16:00:00"
  },
  "paper_id": "paper_3f2a"
}
```

文档不存在 → `404 {"detail":"卷面文档不存在，请先上传"}`；同一份文档重复登记返回原来那份（幂等）。

**`GET /plugins/english/papers/{paper_id}`** —— 卷子实体，走 `paper.presented` 钩子后返回：

```json
{
  "paper_id": "paper_3f2a",
  "title": "2024 英语一 真题",
  "extensions": {
    "english": {
      "paper": {
        "paper_id": "paper_3f2a",
        "document_id": "doc_8f2a41c9",
        "title": "2024 英语一 真题",
        "kind": "exam",
        "created_at": "2025-01-08T16:00:00",
        "audio": [{ "id": "aud_01", "label": "听力 Section A", "src": "/api/v1/plugins/english/papers/paper_3f2a/audio/aud_01", "mime": "audio/mpeg", "size": 4218041 }],
        "pages": [{ "page": 1, "title": "第 1 页", "preview": "Section I Use of English…" }],
        "questions": [{ "question_id": "q_en_01", "stem": "The word \"integral\" is closest in meaning to…", "attempt_count": 0 }],
        "answer_key": { "1": "A", "2": "C" },
        "truncated": false,
        "stats": { "page_count": 8, "question_count": 20, "answered_count": 0, "audio_count": 1 }
      }
    }
  }
}
```

不存在 → `404 {"detail":"卷子不存在"}`。

**`POST /plugins/english/papers/{paper_id}/audio`**

```http
POST /api/v1/plugins/english/papers/paper_3f2a/audio HTTP/1.1
Cookie: zhishi_session=...
Content-Type: multipart/form-data; boundary=----WebKitFormBoundaryXk29f

------WebKitFormBoundaryXk29f
Content-Disposition: form-data; name="file"; filename="listening.mp3"
Content-Type: audio/mpeg
<二进制>
------WebKitFormBoundaryXk29f
Content-Disposition: form-data; name="label"

听力 Section A
------WebKitFormBoundaryXk29f--
```

```json
{
  "audio": { "id": "aud_01", "label": "听力 Section A", "file": "aud_01.mp3", "mime": "audio/mpeg" },
  "paper_id": "paper_3f2a"
}
```

### 22.2 外部插件

`storage/plugins/<plugin_id>/` 下的插件在 `register(api)` 里用 `api.route("/xxx", handler)` 注册，
最终路径为 `/api/v1/plugins/<plugin_id>/xxx`。当前可用路由看 `GET /api/v1/system/plugins` 的 `routes` 字段。

---

## 23. 附录：枚举值、SSE 事件速查、状态码

### 23.1 常用枚举

| 字段 | 取值 |
| --- | --- |
| 文档 `status`（indexing_status） | `pending` / `processing` / `importing` / `blocked` / `completed` / `failed` |
| `segment_status` | `not_started` / `processing` / `completed` / `failed` |
| `question_gen_status` | `pending` / `processing` / `completed` / `failed` |
| `ocr_status` | `processing` / `completed` / `null` |
| `preview_mode` | `pdf` / `docx` / `markdown` / `text` |
| 题目 `question_type` | `single_choice` / `multiple_choice` / `judge` / `fill_blank` / `short_answer` / `application` / `material` / `custom` |
| 题目 `difficulty` | `1`（简单）/ `2`（中等）/ `3`（困难）/ `null`（老题） |
| 作答 `status` | `correct` / `wrong` / `unknown` / `partial` / `pending` |
| `grade_method` | `string` / `ai` |
| 刷题会话 `status` | `active` / `completed` |
| 刷题 `mode` | `instant` / `deferred` |
| 关卡计划 `status` | `generating` / `ready` / `failed` |
| 关卡计划 `kind` | `basic` / `advanced` |
| 关卡进度 `status` | `active` / `completed` |
| 卡住原因 `reason` | `concept` / `apply` / `careless` / `no_idea` / `unknown` / `free` |
| 对话 `kind` | `chat` / `study` / `onboarding` |
| 笔记 `note_type` | `manual` / `tip` / `report` / `question_reflection` |
| 作业 `status` | `queued` / `running` / `done` / `failed` / `cancelled` |
| `tina_style` | `default` / `tsundere` |
| `study_tier` | `gentle` / `normal` / `strict` |
| 插件 `source` | `builtin` / `external` |

### 23.2 SSE 端点与事件速查

| 端点 | 事件 |
| --- | --- |
| `POST /chat` | `session`、`tool_status`、`show_question`、`show_tip`、`show_plot`、`show_canvas`、`onboarding_ui`、`tina_mood`、`tina_glitch`、`tina_style`、`quiz_mode`、`profile`、`assistant_saved`、正文增量、`[DONE]` |
| `POST /tutor/sessions/{id}/messages` | 正文增量、`reasoning_content` 增量、`[DONE]` |
| `POST /companion/chat` | 正文增量、`[DONE]` |
| `POST /questions/generate-stream` | `status`、`agent_queued`、`agent_start`、`chunk`、`tool`、`page_done`、`page_error`、`result`、`completed_tasks`、`[DONE]` |
| `POST /training/targeted/tutor/{id}` | 一帧 `content` + `[DONE]` |
| `WS /questions/jobs/{id}/stream` | `hello`、`agent_start`、`chunk`、`page_done`、`done`、`error` |

### 23.3 状态码速查

| 码 | 什么时候出现 |
| --- | --- |
| 200 | 正常 |
| 400 | 业务校验失败（中文 `detail`） |
| 401 | 未登录 / 用户名密码错 |
| 403 | 跨站写请求（`Origin` 与 `Host` 不同源） |
| 404 | 资源不存在 |
| 409 | 资源冲突（同步并发等） |
| 422 | 请求体不符合 Pydantic 模型（`detail` 为数组） |
| 429 | 登录尝试过于频繁 |
| 502 | 上游失败（zhixu / LLM 网关 / MinerU） |
| 504 | 上游超时 |

### 23.4 前端调用示例（TS）

```ts
// 普通 JSON 请求
const res = await fetch("/api/v1/kb/collections", {
  method: "GET",
  credentials: "include", // 关键：带上 zhishi_session Cookie
})
if (!res.ok) {
  const { detail } = await res.json().catch(() => ({ detail: res.statusText }))
  throw new Error(detail)
}
const data = await res.json()

// multipart 上传（不要手写 Content-Type）
const form = new FormData()
form.append("file", file)
form.append("collection_id", "col_5b1c7e2d")
await fetch("/api/v1/kb/upload", {
  method: "POST",
  credentials: "include",
  body: form,
})

// SSE（必须逐行缓冲）
const resp = await fetch("/api/v1/chat", {
  method: "POST",
  credentials: "include",
  headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
  body: JSON.stringify({ content: "你好", stream: true }),
})
const reader = resp.body!.getReader()
const decoder = new TextDecoder()
let buf = ""
while (true) {
  const { done, value } = await reader.read()
  if (done) break
  buf += decoder.decode(value, { stream: true })
  const lines = buf.split("\n")
  buf = lines.pop() ?? ""
  for (const line of lines) {
    const trimmed = line.trim()
    if (!trimmed.startsWith("data:")) continue
    const payload = trimmed.slice(5).trim()
    if (payload === "[DONE]") return
    const ev = JSON.parse(payload)
    if (ev.content && !ev.event) process.stdout.write(ev.content)
    // 其它事件按 ev.event 分发
  }
}
```

---

*文档依据源码生成，覆盖 `backend/src/api/` 下全部 19 个路由模块与插件动态路由。如发现遗漏，以 `GET /openapi.json` 为准。*



