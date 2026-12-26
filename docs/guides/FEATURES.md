# 知拾功能说明：有什么、怎么用、怎么做的、为什么这样设计

> 适用版本：0.4.1（preview，2026-12）。
> 本文说明**当前可用功能**、**用户怎么操作**、**每个功能怎么实现的**、以及**设计取舍**。
> §3 讲怎么用；§8 逐功能拆实现（入口/接口/服务/数据表/AI 流程/代码位置）。
> 实现细节和已知问题分别见 [api-key-protection.md](../architecture/api-key-protection.md)、
> [plugin-development.md](../plugins/plugin-development.md)、[KNOWN_ISSUES.md](./KNOWN_ISSUES.md)。
> 如果某处描述与代码冲突，以当前代码和已知问题登记为准。

---

## 0. 一句话

**把用户自己的学习资料，变成每天可以刷、卡住可以问、问的时候能翻到书上原句的私人练习。**

知拾不是通用聊天机器人、不是第二大脑、也不是公共题库。它只围着**用户自己的书/讲义/试卷**做三件事：

1. 把资料变成可阅读、可出题的内容；
2. 按学习目标安排每天练几道；
3. 做错/不会时，结合原文讲清楚，并继续推进。

---

## 1. 功能全景

| 领域 | 能做什么 | 主要入口 |
|---|---|---|
| **Tina 工作台** | 默认首页；对话、学习、刷题、资料、知识图谱在同一工作区切换；可以引用资料/PDF 原文提问 | 侧栏「Tina」/ 默认 `/tina` |
| **资料与解析** | 上传 PDF/文档/图片/zip；OCR/解析；正文、图片、分页、目录；生成题目；PDF 阅读与划词引用 | 侧栏「资料」/ Tina 画布「资料」 |
| **学习** | 书本目录、章节关卡、知识点、继续上次、刷题记录、知识图谱 | 侧栏「学习」「知识图谱」 |
| **练习与考试** | 三态答题（会/不会/做错）、辅导、错题重排、试卷答案导入、分节判分、试卷作答 | 资料详情、试卷、学习章节 |
| **英语** | 听力材料播放/逐句复读/ASR 转录/翻译/查词；生词本 + CET4/CET6/考研翻卡复习 | 侧栏「英语」/ 插件页 |
| **笔记** | 长笔记、学习报告、划词 tip、标签筛选、搜索 | 侧栏「笔记」 |
| **任务与进度** | 今日任务、任务历史/超时恢复、学习分析、学习报告、薄弱点专项训练 | 侧栏「首页」「任务」「进度」 |
| **云端同步/存储** | 登录后同步笔记、学习进度、答题记录；云存储空间按资料上传/下载/暂停；短效网关 Key 自动续期 | 顶部云同步/存储入口、设置「云端同步」 |
| **积分中心** | 可用积分与收支流水；每日签到；做任务领积分（每日/一次性/邀请，逐项或一键领取）；积分充值与订单；活跃心跳上报（本地后端代理云端 `/api/v1/points/*` 与 `/api/v1/activity/heartbeat`） | 侧栏头像浮层「积分余额」→ `/points`；设置「云端同步 → 积分余额 → 做任务领积分」 |
| **插件** | 内置插件、C2/C6 页面、工具/提示词/技能/资料流水线；插件安装、启停、日志 | 侧栏「插件」 |
| **设置** | 外观、个人信息、Tina 风格、学习强度、任务偏好、LLM 网关、云端同步、MinerU、数据与系统 | 侧栏「设置」 |

当前内置插件：`english`（英语）和 `doc_demo`（文档演示，用于验证插件宿主与打包）。

---

## 2. 快速开始

### 2.1 安装/打开

- Windows：运行 `Zhishi-Setup-0.4.1.exe`；安装后从开始菜单打开「知拾」。
- Android：当前正式 APK 是 **Chaquopy 独立包**：内嵌 FastAPI 后端、前端和 ONNX 模型，WebView 加载本机后端；旧 Capacitor 远程壳已废弃。
- 浏览器/开发：`frontend` 通过 Vite 代理到本地后端；具体见 [DEV_GUIDE.md](./DEV_GUIDE.md)。

### 2.2 连接服务器

桌面/浏览器首次启动需要填写后端地址（本机默认 `http://127.0.0.1:7777`；测试环境为
`http://111.231.255.88:8769`）。Android 独立包无需填后端地址：后端已内嵌，云端地址由构建时
`zhixu_base_url` 注入。

### 2.3 登录与引导

> **实现拆解**：见 §8.1。

- 打开登录页，使用 zhixu 账号登录；登录后本地后端建立会话（会话定期限持久化），AI 走云端网关。
- 新账号登录后先进入 **Tina 工作台**；首次打开「首页」时，如果还没有目标且引导未完成，会跳到引导：确认学习目标 → 上传第一份资料（可跳过）→ 开始使用。
- 引导完成后回到 **Tina 工作台**；之后 Tina 会参考目标、资料和学情安排任务。
- 如果本机/云端已经完成引导，打开时会直接回到工作区，不会重复引导。

> 首次使用需要登录建立本地会话；登录后即使离线，本地资料、笔记、设置仍可使用。短效网关 Key 不可用时，AI 对话/出题/辅导/报告不可用（本地功能仍可用）。
> 这一行为是刻意设计（见 §4.8）。

---

## 3. 怎么用

### 3.1 首页：目标 + 今日任务

> **实现拆解**：见 §8.2。

入口：侧栏「首页」（`/home`）。

- 顶部展示当前学习目标、目标日期、剩余天数；
- 展示今日学习时长、连续学习天数；
- 「今日任务」由 Tina/任务 Agent 按目标和学情生成，可刷新；
- 可以从首页进入全部任务、直接进入学习关卡；
- 没有目标或任务为空时，会提示先设置目标 / 刷新任务。

### 3.2 Tina 工作台：默认入口

> **实现拆解**：见 §8.3。

入口：侧栏「Tina」（`/tina`，默认 `/` 会重定向到这里）。

工作台采用「左侧/顶部切换模式 + 右侧主区域」的结构，模式有：

| 模式 | 用途 |
|---|---|
| **学习** | 打开资料/书本，按目录一章一章学 |
| **刷题** | 选资料/范围，开始练习或试卷 |
| **资料** | 看资料列表、阅读、目录、预览 |
| **知识图谱** | 看资料/概念之间的关系 |
| **更多** | 插件、进度、设置等入口 |

Tina 对话：

- 可以直接提问；对话会结合当前工作区里选中的资料/页面；
- 在聊天或 PDF 文本层选中文字，会出现引用操作，引用内容会随下一条消息发给 Tina；
- 引用会显示为一条小卡片，悬浮可看完整内容；发送后清空；
- 打开某份资料/某一页时，Tina 会把阅读上下文带上；同一页继续问不会重复带整页全文；
- 画布模式、上次资料/页面、刷题进度等会在本地保留，刷新/重开后可以接着来。

PDF/阅读：

- 资料支持 PDF 阅读，有分页、页码、上一页/下一页；
- 文本层可选择并引用到 Tina；
- 选中/页面状态会恢复；
- 扫描件会经过 OCR/解析，处理中会显示「解析中…」，未完成时不会打开空内容。

> 工作台的设计目标是「讨论和资料不分离」：问的时候知道在问哪本书、哪一页；答错/不会时可以回到原文。

### 3.3 资料：上传、解析、出题

> **实现拆解**：见 §8.4、§8.5。

入口：侧栏「资料」（`/quiz`）。

页面有两个 Tab：

- **资料**：所有学习资料/书本；
- **试卷**：上传的试卷及其作答/答案入口。

#### 上传

> **实现拆解**：见 §8.4。

- 支持常见文档（PDF、TXT、MD、DOCX 等）、图片 OCR、zip 书本包；
- 上传后进入解析/OCR 流程，可查看进度；
- 相同内容会去重，避免重复入库；
- 资料详情页可以看正文/分页/图片，查看解析状态、章节目录，重新解析，删除；
- 解析失败/扫描件处理中会给出明确状态，不能误开空目录。

#### 出题

> **实现拆解**：见 §8.5。

- 在资料详情页或学习工作区选择某份资料/某些页；
- 当前页面按所选页出题（单次页数上限由 `question_gen_max_pages` 控制，默认 30）；每页题数可填 0 让 Agent 按内容决定；后端另有整本/固定页接口，当前 UI 没有整本出题入口；
- 题目进全局题库，带难度、来源页、知识点、解析；
- 生成是异步任务，进行中可看进度/思考过程；
- 同一内容哈希的题会复用，避免重复存题。

#### 资料详情

> **实现拆解**：见 §8.4。

- 文档正文、分页、图片；
- 目录/章节（学习路径）；
- 已有题量、刷题入口、出题入口；
- 删除、重新解析；
- 从文档详情可进入「学习工作台」按章节学。

### 3.4 学习：按书/章节推进

> **实现拆解**：见 §8.6。

入口：侧栏「学习」（`/study`）、「知识图谱」（`/study/graph`）。

- 学习首页按资料摆放书本；顶部有「继续上次」，可一键回到正在学的章节关卡；
- 打开一本书 → **学习工作台**：左侧封面（点开/收起），右侧目录（可切导图）；正文阅读在章节关卡/阅读器中；
- 点某一章 → 章节关卡：
  - 先看「你需要知道的关键点」；
  - 点「我记住了」后开始做这一关的题；
  - 每关通常 3–6 题，由编排 Agent 从该章题库里选；
  - 右侧常驻 Tina，可问「我有疑惑」/自己输入问题；答疑会跟着进度保存；
  - 答错（含半对）会把题重新插回本轮队列，直到答对；
  - 同一道题在章节关卡中答错/不会累计到 3 次，会提供「我卡住了」入口，选择原因后交给 Tina；
  - 全关通过后进入下一关；全部完成即本章完成；
  - 刷新/重开可以接着上次关卡；也可以「重来本关」；
- 「知识图谱」展示资料/概念关系，可从学习或画布进入；
- 「刷题记录」查看历史练习（路径 `/study/practice`）。

> 设计上，学习不是「刷完题就走」：先确认关键点，再做题；卡住可以问，问完继续；进度按关保存。

### 3.5 练习与考试

> **实现拆解**：见 §8.7。

#### 普通练习

> **实现拆解**：见 §8.7。

入口：资料/学习章节/「刷题记录」。

- 选择范围：章节、题型、难度、知识点、数量、分布（均衡随机/自定义）；
- 逐题作答；提交后反馈：
  - **正确**：短反馈，下一题；
  - **错误**：展示解析 + 原文依据，可回到原文页；
  - **不会**：不判对错，进入辅导，结合本题绑定章节/页讲解；
- 「我卡住了」只在章节关卡中提供（同一道题错/不会满 3 次）；普通练习没有这个入口；
- 结束页统计正确/错误/不会；
- 错题/不会会进入统计和后续薄弱点训练。

#### 试卷

> **实现拆解**：见 §8.7。

入口：侧栏「资料」→「试卷」。

- 上传试卷资料，解析后可进入试卷概览；
- 概览页有「导入答案」：可粘贴答案文本或上传答案文件，预览后确认；
- 试卷作答页：
  - 紧凑顶部信息，正文区域尽量留给卷面；
  - 完形填空支持左文章、右 Word Bank；
  - Section B 支持左侧段落、右侧逐题作答，分栏内部滚动；
  - 答案/页码/本页状态会本地保存，刷新后恢复；
  - 可以按部分提交并看该部分判分详情；
  - 可切换词典/查词；
  - 试卷做题不会混入按章节学习书架。

### 3.6 英语

> **实现拆解**：见 §8.8。

入口：侧栏「学习」分组下的英语页面（听力、背单词/生词本），也可以从「插件」进入；当前由内置 `english` 插件提供。

#### 听力

> **实现拆解**：见 §8.8。

- 选择英语卷子/听力单元；
- 播放音频、逐句播放/复读；
- 可查看 ASR 转录与中文翻译（按句显示/隐藏）；
- 转录/翻译按需加载，状态会提示；
- 英文正文可悬停查词，使用浏览器 TTS 朗读；
- 听力材料与卷子/音频一起管理。

#### 生词本/翻卡复习

> **实现拆解**：见 §8.8。

- 左侧词表，右侧单词卡；
- 内置 CET4 / CET6 / 考研词表；也可新建自己的词表；
- 生词本支持加词、删词、查看词表、重学；
- 翻卡四档评分：忘记 / 模糊 / 记得 / 简单，按评分推进间隔；
- 显示今日已复习、待复习、新词、每日目标；
- 每日目标（1–100）按设备保存，不覆盖其他设备；
- 页面/数据由 `english` 插件提供（旧 `english_wordbook` 独立插件已合并，见
  [english-plugin.md](../plugins/english-plugin.md)）。

### 3.7 笔记

> **实现拆解**：见 §8.9。

入口：侧栏「笔记」（`/notes`）。

- 新建/编辑长笔记；
- 学习报告会归到「学习报告」文件夹；
- 划词产生的 tip 卡片可按标签筛选（多选为「且」），支持搜索；
- 笔记支持 Markdown 内容。

### 3.8 任务与进度

> **实现拆解**：见 §8.2、§8.10。

- **任务**（`/tasks`）：每天的任务都会保留；超时任务标红，可恢复加入今日待办（恢复前会检查是否已完成）；
- **进度**（`/analytics`）：刷题表现、正确/错误/不会、知识点统计、成就；可生成学习报告；活跃热力图组件目前未接入进度页，连续学习天数显示在首页/侧栏状态条；
- **学习报告**（`/analytics/report`）：单独一页阅读；
- **针对训练**：按当前标签统计的薄弱知识点（正确率 <60%）和错题/不会选题；报告用于展示/记录，`report_id` 仅关联不参与选题；
- **个人画像**（`/profile`）：昵称、目标等。

### 3.9 云同步与存储

> **实现拆解**：见 §8.11。

- 侧栏底部有云同步状态胶囊（手机端在抽屉），点开可管理云存储；
- 登录后，笔记、学习进度、答题记录等在多设备间同步；
- 「云存储」对话框按每份资料显示状态（已同步/仅云端/已暂停），支持：
  - 上传到云；
  - 下载到本机；
  - 暂停同步；
  - 恢复同步；
- 显示云空间用量；空间满时不能继续上传；
- 短效 LLM 网关 Key 由客户端后台线程自动续期（3–7 分钟随机过期，按设备绑定）；
- 退出登录会清空本地凭据、停止续期线程并切回匿名数据；下次需要重新登录。

> 云存储是「按资料项」的能力，不等同于全量盘同步；跨设备以云端同步和资料下载为准。

### 3.10 插件

> **实现拆解**：见 §8.12。

入口：侧栏「插件」（`/plugins`）、插件市场（`/plugins/market`）；设置里不再单独放插件入口。

- 查看内置/外部插件，启停、查看状态/错误/日志/配置；
- 当前内置：`english`、`doc_demo`；`doc_demo` 打开后能看到 C2 声明式页面；
- 插件页面会出现在左侧对应分组（`plugins` 默认 / `main` / `learning`）；
- 支持安装 zip、查看路由/工具/页面/权限；
- **当前限制**：普通外部 zip（explicit）只在带 Python 的开发后端运行；Windows 安装版会 `fail-closed`；不带 sha256 才是 explicit，传匹配 sha256 会记为 verified（受信）；official 机制存在但没有随包 official 插件。详见 [plugin-development.md](../plugins/plugin-development.md)。

### 3.11 设置

> **实现拆解**：见 §8.13。

入口：侧栏「设置」（`/settings`）。

- **外观**：主题等；
- **个人信息**：称呼、身份、目标（Tina 会参考）；
- **Tina 说话风格**：偏好备份；单次对话可用 `/tina` 临时切换；
- **学习强度**：每关题量，改后对新关卡生效；
- **任务偏好**：任务 Agent 的硬上限（留空不限制）；
- **模型（LLM）**：显示当前网关/模型；未登录或短效 Key 未就绪时会明确提示 AI 不可用；
- **云端同步**：当前账号、上次同步、待同步数量；
- **MinerU 文档解析**：扫描件优先走网关 OCR；MinerU 配置作为网关不可用/本地兜底；
- **数据与系统**：提示词查看、本地后端地址、云端服务地址、连接状态。

---

## 4. 设计说明

### 4.1 产品定位与核心循环

产品只优化一条主路径：

```text
打开 → 看到今天可以学的书/任务
     → 上传（若还没有）或继续已有的书
     → 等待解析/出题（用户只看进度）
     → 开始练习（默认今天这一组）
     → 每题：会做 / 做错 / 我不会
     → 错或不会：解析 + 原文 + 与我讲讲这一页
     → 结束：总结今天练了什么、下次从哪继续
```

设计原则：

1. **主路径不超过两个选择**：学哪本 → 开始；出几道、出哪些页由系统默认；
2. **等待可离开**：解析/出题是异步任务，回来状态还在；
3. **错与不会占主视觉**：原文和解析不藏侧栏；
4. **所有学习对话都有书的位置**：没有资料/页位置的回复不算完成；
5. **少即是好**：一级入口尽量合并；资料/学习/任务/进度各司其职；
6. **像书，不像控制台**：阅读、做题、原文是主视觉；
7. **移动端能完成练习和不会**：上传可电脑优先，但练习不应只在宽屏可用。

### 4.2 信息架构

当前导航（见 `frontend/src/data/nav.ts`）：

```text
首页
主要：Tina / 笔记 / 学习 / 资料
学习：知识图谱 / 任务 / 进度 / 英语（插件页）
个人：插件 / 设置
```

设计取舍：

- 默认入口是 **Tina**（`/tina`），不是传统 Dashboard；
- 「学习」和「资料」分开：资料偏「看/管理/出题」，学习偏「按章节推进/关卡」；
- 试卷走「资料 → 试卷」，不进入学习书架；
- 插件页面可挂在「插件页面 / 主要 / 学习」分组，主程序不硬编码插件 UI；
- 学习报告、专项训练是从「进度」分出去的二级页面，避免一级入口过多。

### 4.3 关键交互设计

- **三态答题**：正确 / 错误 / 我不会，权重相同；「不会」不判对错而是进入辅导；
- **错题重排**：答错/半对会在本轮后面重新出现，直到答对；
- **上下文绑定**：Tina 对话绑定当前资料/页/题；阅读和提问不割裂；
- **引用**：在聊天或 PDF 文本层选中即引用；小卡片 + 悬浮完整内容；发送后清空；
- **可恢复**：画布模式、资料/页码、试卷答案/页、刷题阶段、学习关卡进度会持久化；
- **渐进披露**：主要动作（学这一章/刷这一章/开始）前置，高级设置（题量、分布、章节筛选）在弹窗/二级；
- **阅读优先**：PDF 文本层可选中；试卷紧凑头部；分栏内部滚动，避免外层页面滚动干扰。

### 4.4 技术架构

```text
Electron 桌面壳 / 浏览器 / Android APK（Chaquopy 内嵌后端 + WebView）
                    │
                    ▼
          React + Vite 前端（SPA/PWA）
                    │  /api 同源代理
                    ▼
          FastAPI 本地后端（后端进程）
          ├─ 账号/会话、同步、存储代理
          ├─ KB：上传/解析/OCR/分块/索引
          ├─ 题目/练习/试卷/辅导/学习计划
          ├─ Tina Agent（工具/记忆/RAG/技能）
          └─ 插件系统（内置 / 受信 / explicit 沙箱）
                    │
          ┌─────────┴─────────┐
          ▼                   ▼
     本地 SQLite/文件      zhixu 云服务
     每账号独立库          登录/同步/云存储/LLM 网关/OCR/市场
```

- 桌面端：Electron 外壳 + PyInstaller 打包的 Python 后端；
- 开发端：直接运行 Python 后端 + Vite 前端；
- 移动端：当前正式 APK 是 Chaquopy 独立包（后端 + 前端 + WebView 内嵌）；旧 Capacitor 远程壳是已废弃方案；
- 数据默认本地优先，登录后同步；每账号独立 SQLite；资料文件落本地 storage/云存储。

### 4.5 AI 与数据管线

1. **资料管线**：上传 → 解析（PDF/文本/OCR）→ 分页/正文/图片 → 分块与索引 → 目录/章节；
2. **出题管线**：按页/整本 → 出题 Agent（可用检索/邻页工具）→ 结构化题（题干、选项、答案、解析、难度、知识点、来源页）→ 全局题库去重；
3. **学习管线**：目录 → 章节关卡 → 关键点确认 → 选 3–6 题 → 作答 → 错题重排 → 进度/卡住记录 → 下一关；
4. **练习/考试管线**：作答 → 判分/解析 → 错题/不会 → 统计/报告 → 薄弱点训练；试卷另支持答案导入/分节判分/词典；
5. **Tina**：按当前资料/页/题构造上下文；工具可查词、查题、读资料、写笔记、管理生词/计划等；长上下文压缩为长期记忆；
6. **英语**：听力音频 + ASR 转录/翻译 + 逐句播放；生词本用本地 SRS + 内置 CET/考研词表；
7. **报告/任务**：由 Agent 结合学情生成，任务落库，可追踪/恢复。

### 4.6 插件化设计

- 前端不认识具体插件；插件通过后端注册路由、工具、钩子、提示词/技能、C2 页面、C6 页面、资料类型等；
- C2 声明式页面：插件只声明组件树和数据源，主程序渲染，避免任意前端代码；
- C6 sandbox iframe：需要自定义复杂 UI 时使用，权限 + 信任门双重限制；
- 信任分层：内置/ official / verified 在进程内；explicit/allow_unsigned 在子进程沙箱；
- 当前限制与开发方式见 [plugin-development.md](../plugins/plugin-development.md)，不要按旧文档写。

### 4.7 同步与多端

- 本地优先：首次登录后本地会话持久化，离线也能使用本地资料/笔记/学习；
- 登录后：笔记、学习进度、答题记录等同步到 zhixu；多设备共享账号数据；
- 云存储：资料文件按需上传/下载/暂停，和业务数据同步分开；
- 短效网关 Key：客户端领取 3–7 分钟随机过期 Key，设备绑定，后台续期；服务端防多账号滥用；
- 当前账号是进程级全局状态：有活跃账号会话时拒绝直接切换不同账号，必须先退出登录（见 P1 修复）。

### 4.8 安全与失败策略

- **不把本地 tina.env 作为 LLM 兜底**：未登录/网关 Key 未就绪时明确返回 `LLM_NOT_READY`，不静默降级；
- **会话安全**：`device-session` 需要有效本地会话；退出登录清凭据/会话/续期线程；
- **插件信任**：manifest 的 `official` 不参与信任；本地 sha256 → verified 是当前实现，需按受信包对待；
- **沙箱边界**：explicit 只是进程隔离 + API 收窄，不是 OS 级沙箱；安装版/Android Chaquopy 不提供沙箱所需的独立子进程解释器时 fail-closed；
- **上传/解析限制**：当前上传/预览/zip 仍有全量读内存问题，已知风险，见 KNOWN_ISSUES。

---

## 5. 当前限制与已知问题

1. **AI 需要登录/网关 Key**：没有本地 LLM 兜底；未登录或 Key 过期时 AI 功能不可用。
2. **外部 explicit 插件在 Windows 安装版/Android APK 上不可用**：会装进去但 `state=failed`；内置插件和受信路径可用。
3. **official 市场当前没有随包 official 插件**：需要另行部署 `plugin-server` 和签名/分发链路。
4. **上传/预览/zip 导入 OOM 风险**：大文件/zip 炸弹可能拖垮后端，尚未修复。
5. **Android 当前是 Chaquopy 独立包**：后端/前端内嵌在 APK；插件随包运行；AI 仍需联网访问 zhixu 网关；旧 Capacitor 远程壳已废弃。
6. **单账号/进程级当前账号**：多用户部署需要“退出再登录”，不能并行切多个账号。
7. **旧版 0.3.x 不再适配测试服务器**：旧长期 Key 被短效 Key 机制拒绝，需使用 0.4.1。
8. **答案导入可能整体错位**：按固定题号起点猜测映射，导入前虽有预览，但确认后仍可能污染共享题库（P2-4）。
9. **云存储对话框逐份资料查云端**：资料多时可能变慢/超时（P2-2）；多端答题历史可能丢失（P2-8）。
10. 其它 P2/P3 见 [KNOWN_ISSUES.md](./KNOWN_ISSUES.md)。

> 版本：0.4.1 安装包是当前测试包；内置 `doc_demo` 是演示插件。不要把测试包当最终发布包。

---

## 6. 页面/路径速查

| 页面 | 路径 |
|---|---|
| 首页 | `/home` |
| Tina 工作台（默认） | `/tina` |
| 资料（资料/试卷 Tab） | `/quiz`、`/quiz?tab=papers` |
| 学习首页 | `/study` |
| 学习工作台 | `/study/workspace/:docId` |
| 章节关卡 | `/study/chapter/:planId` |
| 章节学习历史 | `/study/history/:planId` |
| 资料详情/阅读 | `/knowledge/doc/:docId` |
| 刷题记录 | `/study/practice` |
| 知识图谱 | `/study/graph` |
| 试卷概览/作答 | `/exam-papers/:documentId`、`/exam-papers/:documentId/paper` |
| 英语听力 | `/plugins/english/page/listening` |
| 英语背单词 | `/plugins/english/page/review` |
| 英语生词本 | `/plugins/english/page/wordbook` |
| 笔记 | `/notes` |
| 任务 | `/tasks` |
| 进度 | `/analytics` |
| 学习报告 | `/analytics/report` |
| 专项训练 | `/training/targeted` |
| 个人画像 | `/profile` |
| 插件/市场 | `/plugins`、`/plugins/market` |
| 提示词查看 | `/settings/prompts/:category?/:name?` |
| 陪读/阅读 | `/companion/doc/:docId` |
| 解析工坊 | `/doc-parse` |
| 设置 | `/settings` |
| 登录/注册/连接 | `/login`、`/register`、`/setup` |

---

## 7. 相关文档

- 开发环境与代码结构：[DEV_GUIDE.md](./DEV_GUIDE.md)
- 已知问题：[KNOWN_ISSUES.md](./KNOWN_ISSUES.md)
- 插件开发：[plugin-development.md](../plugins/plugin-development.md)
- 完整 API：[API.md](../architecture/API.md)
- 同步契约：[zhixu-sync-contract.md](../architecture/zhixu-sync-contract.md)
- 多用户隔离：[多用户隔离.md](../architecture/多用户隔离.md)
- 产品定位与托管版设计：[PRODUCT_HOSTED.md](../product/PRODUCT_HOSTED.md)
- UI 设计系统：[UI_DESIGN_SYSTEM_V2.md](../design/UI_DESIGN_SYSTEM_V2.md)

---

## 8. 每个功能怎么做的（实现拆解）

> 这一节给开发/维护看：每个功能从哪里进、请求怎么走、落到哪张表/文件、AI 用在哪里。
> 代码路径相对仓库根；API 默认前缀 `/api/v1`。前端只调用本地后端，云端代理由后端完成。

### 8.0 实现总览

| 功能 | 前端 | 后端入口 | 核心服务/数据 | AI/外部 |
|---|---|---|---|---|
| 登录/会话 | `AuthContext`、`LoginPage` | `api/auth.py` | `services/auth.py`、`zhixu_auth.py`、`gateway_key_refresher.py`；`AuthUser/AuthSession/ZhixuAccount` | zhixu 登录、短效 Key |
| 引导 | `OnboardingPage` | `api/onboarding.py`、`api/chat.py` | `services/onboarding.py`；`UserProfile` | 引导 Agent |
| 首页/任务 | `DashboardPage` | `api/tasks.py`、`api/learning.py`、`api/analytics.py` | `services/task.py`、`agents/task_agent.py`；`Goal/DailyTask` | 任务 Agent |
| Tina 对话 | `DialogueFirstPage`、`useTinaChat` | `api/chat.py` | `services/chat.py`、`memory.py`、`rag.py`；`ChatSession/ChatMessage` | Tina Agent、RAG |
| 资料/解析 | `UploadPage`、`DocParsePage`、`QuizBookListPage`、`DocumentViewPage` | `api/kb.py`、`api/parse.py`、`api/media.py` | `services/kb.py`、`parser.py`、`mineru.py`、`asr.py`、`rag.py`；`Document/GlobalDocument/...` | MinerU/OCR、Embedding |
| 出题 | `QuestionGenDocPage`、`QuizQuestionListPage` | `api/questions.py` | `services/question.py`、`question_gen_jobs.py`、`agents/question_gen_agent.py`；`GlobalQuestion/QuestionMaterial/...` | 出题 Agent |
| 学习 | `StudyHomePage`、`StudyWorkspacePage`、`StudyPlanPage` | `api/study_plan.py`、`api/kb.py` | `services/study_plan.py`、`agents/learning_path_agent.py`；`ChapterStudyPlan/Progress/Stuck/DocumentLearningPath` | 编排 Agent |
| 练习/辅导 | `QuizPage`、`QuizPracticePage`、`QuizReviewPanel` | `api/quiz.py`、`api/tutor.py` | `services/quiz.py`、`tutor.py`；`QuizSession/QuizAnswer/TutorSession` | 判题/辅导 Agent、RAG |
| 试卷 | `ExamPaperPages`、`PaperRunView` | `api/exam_papers.py` | `exam_paper_extractor.py`、`exam_paper_import.py`、`exam_answer_key.py`；`ExamPaper` | 抽取 Agent、分节判分 |
| 英语 | `EnglishListeningPage`、`EnglishReviewPage` | 内置 `english` 插件路由 | `builtin/english/{listening,wordbook,routes,tools,dict}.py`、`services/asr.py`、`review_store.py` | ASR、SRS、浏览器 TTS |
| 笔记 | `NotesPage`、`NoteEditorPage` | `api/analytics.py`（notes 路由） | `services/note.py`；`UserNote/NoteFolder` | 报告/题目感想写入 |
| 进度/报告 | `LearningAnalyticsPage`、`LearningReportPage` | `api/analytics.py`、`api/learning.py` | `services/analytics.py`、`report.py`；`QuizAnswer/DailyActivity/TrainingPlan/UserNote` | 报告 Agent、专项选题 |
| 同步/存储 | 侧栏底部 `CloudSyncPill`、`StorageDialog` | `api/sync.py`、`api/storage.py`、`api/auth.py` | `services/sync.py`、`cloud_read/cloud_import`、`gateway.py`、`gateway_key_refresher.py`；`SyncOutbox/SyncState` | zhixu 同步、云 blob、短效 Key |
| 插件 | `PluginsPage`、`PluginPage`、`PluginLayoutRenderer`、`C6Frame` | `api/system.py`、`api/plugin_ui.py` | `plugins/{registry,external,api,hooks,pages,c6}.py`、`plugins/sandbox/`；`PluginData` 等 | 受信进进程/不可信跑沙箱 |
| 设置 | `SettingsPage` | `api/system.py`、`api/auth.py` | `core/config.py`、`core/tina_env.py`；config.yml / tina.env | 网关模型、MinerU |

---

### 8.1 登录、会话与引导

**登录**

1. `LoginPage` 调 `authApi.zhixuLogin()` → `POST /api/v1/auth/zhixu/login`。
2. `api/auth.py`：
   - 先用 `AuthSession` 检查是否已有其他账号的活跃会话，有则 409，防止全局账号被悄悄切走；
   - 调 `core/zhixu_client.py` 的 `login()` 拿云端 access token；
   - 调 `zhixu_client.issue_gateway_key()` 向**云端 zhixu** 请求 `POST /api/v1/auth/gateway-key` 领短效 Key（本地无此路由）；
   - 把 token、api_key、llm_base_url、过期/签发时间写入 `ZhixuAccount`；
   - 启动 `gateway_key_refresher` 后台线程（过期前约 30 秒续期）；
   - `_ensure_local_user` / `auth_service.create_session` 建立本地 `AuthUser/AuthSession`，设置 HttpOnly 的 `zhishi_session` Cookie；
   - 登录后另起后台线程做一次 push/pull 补同步。
3. `AuthContext` 启动时查 `GET /auth/status`；有本地 Cookie 即恢复；`device-session` 现在也只接受已有有效本地会话的客户端。
4. `POST /auth/logout` 删除全部本地会话、停止续期线程、清空 `ZhixuAccount` 凭据并 `switch_user(None)` 切回匿名库。

**短效 Key 续期**

- `gateway_key_refresher.py` 每账号一个线程，按 `api_key_expires_at` 在过期前约 30 秒调用云端 `/auth/gateway-key`；服务端签发新 Key 时会吊销同设备旧 Key；
- LLM 的 `_GatewayDeviceHeader._prepare_headers()` 和 OCR 的 `call_gateway()` 都会在每次请求前重新读 DB 里的最新 Key，避免长任务跨过续期点继续用旧 Key；
- 服务端 TTL 3–7 分钟，按设备绑定；客户端不再保存/使用长期 Key。

**引导**

- `OnboardingPage` 用 `POST /chat` 的 kickoff 会话驱动「确认目标 → 上传资料 → 完成」；Agent 返回 `onboarding_ui` 结构，前端按类型渲染动作/表单；
- 上传走 `kbApi.upload`，完成后 `PUT /me/profile` 更新 `onboarding_status=completed`；
- 触发时机：登录后先到 `/tina`；打开「首页」时若 `!has_goal && onboarding_status !== "completed"`，`DashboardPage` 跳 `/onboarding`；已完成则直接进工作区。

---

### 8.2 首页：目标、任务与学情摘要

**前端** `DashboardPage` 先 `zhixuPull` 拉 profile/goal（没有目标且未完成引导则跳 `/onboarding`），再 `ensureToday` 拉任务，同时并行拉 activity/streak/stats；展示目标卡、今日任务、快捷入口。`GET /dashboard/suggestions` 后端存在但首页当前未调用。

**后端**

- 目标：`GET/PUT /me/goal` → `services/task.py` 的 `get_active_goal / upsert_active_goal`，落 `Goal`；写成功后 `cloud_import.push_goal` 推云端；读时优先 `cloud_read.get_goal`。
- 今日任务：
  - `GET /tasks/today` 先读云端任务（`cloud_read.list_tasks`）；否则读本地 `DailyTask`；
  - `POST /tasks/today/ensure` 调 `ensure_today_tasks`：在 `agents/task_agent.py` 里让任务 Agent 根据目标/学情派任务；Agent 失败时 `_fallback_assign` 规则派发；
  - 任务完成校验在 `services/task.py` 的 checkers：`upload` / `generate_pages` / `quiz_n` / `tina_verify`；`evaluate` 根据证据标记 `completed`；过期未完成任务会 `expire_overdue_tasks`；
  - `GET /tasks/history`、`POST /tasks/{id}/restore` 支持历史与恢复。
- 学情摘要：`GET /analytics/activity`、`GET /analytics/streak`；`GET /dashboard/suggestions` 已实现但首页未接入。
- 表：`Goal`、`DailyTask`、`DailyActivity`、`UserProfile`。

**为什么这样做**：目标、任务、活动分开存，首页只做聚合；任务生成放在 Agent，但规则兜底保证没有模型也能用。

---

### 8.3 Tina 工作台：对话、上下文、引用、PDF

**前端**

- `DialogueFirstPage` 是主容器：左/上切换 `learn / quiz / docs / graph / more`，主区域挂 `LearnCanvas / QuizCanvas / DocsCanvas / GraphCanvas`；
- 画布模式写 `sessionStorage["zhishi.tina.canvasMode"]`；`DocsCanvas` 写 `zhishi.canvas.docs.state`；`QuizCanvas` 写 `zhishi.canvas.quiz.state`；`LearnCanvas` 写 `zhishi.canvas.learn.state`；`GraphCanvas` 记住 `zhishi.tina.graphDocId`；
- 聊天走 `useTinaChat` → `POST /api/v1/chat`，支持 SSE 流式（WebView 不支持流式时客户端有降级）；
- 引用：
  - `DialogueFirstPage` 全局监听选择事件，范围包括 `[data-quote-scope="chat"]` 和 `[data-pdf-text-layer]`；
  - 选中生成 `selectionQuote`，发送时拼 `【引用】...` 前缀；
  - 阅读上下文由前端 `ReadingContext` 拼成 `【阅读上下文】资料《…》第 n/N 页…`，同一页/同一页文本通过 `contextKey` 去重；首次或换页才带全文，同页只带问题；
  - 发送后清空引用；
- PDF：`PdfReader` / `DocPageReader` 用 PDF 文本层渲染，页码 sessionStorage 持久化；阅读上下文回传给 `DialogueFirstPage`。

**后端**

- `api/chat.py`：`POST /chat` 保存用户消息后调用 `ChatService.send_message`，以 `StreamingResponse` 返回 SSE；`/chat/sessions` 历史、删除；`/quiz-context`、`/study-context` 由刷题/学习页回写当前题/关卡上下文；
- `services/chat.py`：组合内容（学习/刷题上下文、插件上下文）、加载历史、`memory_cursor` 之后的消息；超窗口时 `memory.py` 异步压缩长期记忆；调用 Tina Agent `predict_stream`；RAG 工具走 `services/rag.py`；`tools/chat_tools.py` 的 `ChatTools` 提供资料/题目检索、引用；
- Agent/工具：`agents/zhishiagent.py` + 各 `tools/*`（查资料、题目、笔记、任务、生词本等）；插件工具由 `plugins/agent_tools.py` 注入；
- 表：`ChatSession`、`ChatMessage`；长期记忆由 `memory.py` 写入/读取。

**关键取舍**：阅读上下文由前端按“当前页”注入，避免后端不知道用户正在看哪页；问答与资料/题绑定，而不是一个脱离书籍的聊天窗口。

---

### 8.4 资料：上传、解析、OCR、去重

**上传链路**

1. 入口：`UploadPage`、Tina `Composer`/`DocsCanvas`、引导页都走 `kbApi.upload` → `POST /api/v1/kb/upload`；
2. `api/kb.py` 读文件后交 `services/kb.py` 的 `ingest_upload`：
   - `parser.file_extension` + 支持类型校验；
   - `content_hash = sha256(content)`；`Document` 与 `GlobalDocument` 都按 content_hash 去重，重复上传返回 409；
   - `storage.save_original` 把原文件落 `storage/documents/<doc_id>/`；
   - `Document` 状态先写 `processing`，PDF 走 `async_parse=True` 后台线程；非 PDF 同步解析；
   - PDF 扫描件/公式/结构可疑 → `mineru.py`（优先 zhixu 网关 OCR，再回退本地/云端 MinerU）；普通 PDF 走 `parser.py`/PyMuPDF；
   - 解析结果保存正文、分页、图片、分段；随后 `services/rag.py` 建向量索引/关键词检索；
3. `Document`：`indexing_status`、`is_scanned_pdf`、`pdf_page_count`、`tags` 等；`GlobalDocument` 存全局原文件/哈希；`DocumentSegment`、`DocumentImage` 存分段与图片；
4. 扫描件预览入口 `DocParsePage` → `POST /parse/preview`（MinerU 解析成逐页 Markdown，不落库）；可编辑后 `/parse/import-md` 或 `/parse/import-zip` 导入；
5. 目录/学习路径：`POST /kb/documents/{id}/learning-path` 调 `agents/learning_path_agent.py` 抽取章节/知识点，落 `DocumentLearningPath`，供学习工作台和知识图谱使用。

**去重与缓存**

- 文件级：content_hash 唯一；题目级：`GlobalQuestion` 内容哈希；材料级：`QuestionMaterial` 哈希；
- OCR 分段缓存：`ocr_parts` 按页段缓存 `ocr_<start>_<end>.json`，长书中断后可从已完成页段续跑；
- 长段保护：网关 OCR 每段 ≤50 页且 ≤30MB；50 页切出 60MB 时自动再拆；502/504 时对半拆页重试；`remote_only` 下不回落本地 MinerU。

**PDF 阅读**

- 前端 `PdfReader` 用 pdf.js 渲染；文本层 `[data-pdf-text-layer]` 支持选中引用；
- `DocPageReader` 维护页码并写 sessionStorage；正文/图片请求走 `/kb/documents/{id}/pages` 等接口；
- 阅读 PDF 时页面/划选与 Tina 上下文联动，见 §8.3。

---

### 8.5 出题：Agent、工具、全局题库

**入口**

- `QuestionGenDocPage` 选区/选页 → `POST /questions/generate-stream`（单次页数 ≤ `question_gen_max_pages`，默认 30）；`/generate-from-pages`、`/generate-whole-document` 后端存在但当前 UI 未接入，没有整本出题入口；
- 题库页/资料详情可看任务、题目、按页进度；`QuestionGenJobsBanner` 轮询，`QuestionGenJobLiveDialog`/`QuestionGenStreamLog` 看 Agent 实时过程。

**流程**

1. `services/question_gen_jobs.py` 维护进程内 job（agents/状态/进度），供 `/jobs` 和 WebSocket 旁路查看；
2. `agents/question_gen_agent.py` 为每页创建 Agent，工具包括：
   - `submit_single_choice` / `submit_fill_blank` / `submit_short_answer` / `submit_application` / `submit_custom_question`；
   - `submit_material` / `get_material`（阅读理解、完形等共用材料）；
   - `get_near_page`（当前页不全时取邻页）；`search_document_content`（本页关键词定位）；
   - 还包含可选检索/查题工具；
3. 提交后 `services/question.py`：
   - `normalize_question` 校验题型/答案/难度/标签；
   - `_canonical` + `_hash_question` 去重；材料带 `material_hash` 避免不同材料下相同子题被误删；
   - 写 `GlobalQuestion`（全局题目）、`QuestionMaterial`（材料）、`QuestionProvenance`（来源文档/页/原文证据）、`QuestionRef`（文档级引用状态）；
   - 校验难度 1/2/3、来源、答案格式；题目去重后复用；
   - 通过 outbox 入队同步；
4. 前端收到结果后刷新题库/统计；错题/不会状态由 `QuizAnswer` 更新到 `QuestionRef`。

**为什么这样做**：题目是“资料 → 题”的核心资产，必须可去重、可溯源、可跨书复用，而不是只存在某个会话里。

---

### 8.6 学习：书架、工作台、章节关卡、知识图谱

**入口与流程**

- `StudyHomePage`（`/study`）按资料摆放书本，展示「继续上次」、学习记录；试卷不进入学习书架；
- `StudyWorkspacePage`（`/study/workspace/:docId`）左侧封面（点开/收起），右侧目录（可切导图）；正文不在工作台左栏，在章节关卡/阅读器；
- 点章节 → 由 `StudyWorkspacePage` / `QuizDocDetailPage` / `LearnCanvas` 调 `POST /study-plans` 生成关卡，成功后跳 `/study/chapter/:planId`；`StudyPlanPage` 读取已有计划，只有「重来本关」时再次 create；
- `GET /study-plans` 列进行中/历史；`GET /study-plans/{id}`、`/history` 看关卡；`POST /study-plans/{id}/remembered|answer|stuck|doubts|reset|ask` 更新学习状态。

**后端**

- `services/study_plan.py`：
  - 先读该章 `DocumentLearningPath` 的知识点；
  - 主路径 `_agent_levels`：给 `agents` 编排工具，让模型生成 levels（title/points/details/tip/doubts/question_ids）；提交结果经 `normalize_agent_levels` 校验（题量上限、知识点数量等）；
  - Agent 不可用/超时/提交不合法 → `build_levels` 规则兜底（按知识点/题型分组）；题目不足时 `_try_generate_questions` 补题；
  - 关卡写入 `ChapterStudyPlan.plan_json`，进度写 `ChapterStudyPlanProgress`（当前关卡/已记住/答题状态）；
  - 判题复用 `services/quiz.py` 的 `submit_answer`，不重写；答错由 `reschedule_after_wrong` 重新排入本轮后面；
  - 卡住写 `StudyPlanStuck`（概念/应用/粗心/没思路等）；疑惑写入 `progress.doubts_json`，`ask` 或 Tina 回写共用 `_append_doubt`；
- 知识图谱：`GraphCanvas` 调 `GET /kb/documents/{id}/learning-path`，把 `chapters[].key_points` 归一化为「主题 → 章 → 知识点」节点，前端 `graph/layout.ts` 做布局；节点气泡可通过 `chatApi.send(stream:false)` 让 Tina 解释；`StudyGraphPage` 复用同一组件；
- 表：`DocumentLearningPath`、`ChapterStudyPlan`、`ChapterStudyPlanProgress`、`StudyPlanStuck`、`QuizAnswer`。

**为什么这样做**：章节关卡是“资料目录 → 知识点 → 题”的逐步收敛；Agent 负责选题但不让它无限制挂题，规则兜底保证可用性。

---

### 8.7 练习、辅导与试卷

**普通练习**

- `QuizStartDialog` 按资料/章节/题型/难度/知识点/数量/分布生成选择 → `POST /quiz/sessions`；
- `services/quiz.py` 从 `QuestionRef`/`GlobalQuestion` 按筛选条件取候选，按题型分桶、均衡随机或按题型数量抽样，并展开材料题子题；写 `QuizSession`、`QuizSessionQuestion`；
- 作答 `POST /quiz/sessions/{id}/answers` → `submit_answer`：
  - 单选/填空做确定性判分；简答/应用等调用 AI 判题（`_grade_by_ai`，JSON 结果解析），失败有降级；
  - 三态 `correct / wrong / unknown` 存 `QuizAnswer`，更新 `QuestionRef` 统计；
  - 每题提交/展示会发 `question.presented`、`answer.graded` 等插件事件（去重/隐私预览）；
  - `GET /sessions/{id}/results` 看结果，`POST /sessions/{id}/grade-all` 补判、`POST /sessions/{id}/progress` 续做；
- 错题/不会可进入题库筛选与薄弱点训练；章节关卡的重排规则在 §8.6；
- 辅导：`POST /tutor/sessions` → `TutorSession/TutorMessage`；`services/tutor.py` 绑定当前题目与资料页，流式讲解；`QuizReviewPanel` 展示。

**试卷**

- 上传的试卷资料在解析时由 `material_pipeline` 命中考试试卷类型 → `services/exam_paper_extractor.py`：
  - 提示词要求按原卷 Section 保留材料/题目/答案；带完整卷面（不做 16k 截断）；支持 JSON 重试；
  - 关键约束：完形空格 `__26__`、Word Bank；听力音频引用；题目难度/答案/解析；
- `services/exam_paper_import.py` 把抽取结果导入：
  - 写 `ExamPaper`（title/layout JSON/answer_key/section info）；
  - 每个 Section 的材料写 `QuestionMaterial`；子题写 `GlobalQuestion` + `QuestionRef` + 来源；
  - 旧题清理后重建，`answer_key_json` 保存答案；
- 试卷概览/作答：
  - `GET /exam-papers`、`GET /exam-papers/{documentId}`；`POST /{id}/answers` 导入答案（`exam_answer_key.py` 解析文本、按题号/题型映射，支持粘贴/文件）；
  - `POST /{id}/sections/{part_index}/submit` 分节判分，写 `ExamAttempt`；`POST /{id}/submit` 整卷提交；
  - 前端 `ExamPaperPages`/`PaperRunView` 渲染卷面：紧凑头部、完形左右分栏、Section B 左段右题、分栏内滚动、词典开关、答案/页码 sessionStorage 恢复；
  - 答案导入前预览，避免静默覆盖；
  - 试卷页不进入学习书架。

---

### 8.8 英语：听力、生词本、查词

**组成**

- 内置插件 `backend/src/plugins/builtin/english/`：
  - `listening.py`：听力材料/单元与页面布局；
  - `routes.py`、`tools.py`：查词、卷子、工具；
  - `wordbook/`：生词本 + 内置词表翻卡（`store.py`、`review_store.py`、`review_routes.py`、`tools.py`）；
  - `dict.py`：本地词库/查词；
  - `plugin.json`：版本/权限；`BUILTIN_PLUGINS` 中注册为 `english`。
- 前端：
  - `PluginPage` 对 `english/listening` 用 `EnglishListeningPage`，对 `english/review` 用 `EnglishReviewPage`；`english/wordbook` 生词本主页走通用 C2 渲染；
  - 英语页面通过 `api.page(..., nav="learning")` 出现在「学习」分组。

**听力**

- 上传卷子/音频 → `api/media.py` 保存音频；听力路由返回音频 URL、分句文本；
- `EnglishListeningPage` 调 `/plugins/english/listening/{paper_id}/transcript` 取 ASR 逐句结果，`/transcript?` 或 translate 端点拿翻译；支持逐句播放、显示/隐藏译文；
- ASR 由 `services/asr.py` 提供（模型/转录任务），结果落库/缓存；前端轮询 queued/running 状态；
- 英文正文悬停查词：走 `/dict`/`/dict/batch`，带缓存/并发合并；朗读用浏览器 `speechSynthesis`（离线）；插件可为 `audio.src` 接真人录音/云端 TTS。

**生词本与翻卡**

- 内置词表：`wordbook/decks/cet4.json`、`cet6.json`、`kaoyan.json`；`review_store.py` 用本地 SQLite 建卡片/间隔重复，`GET /review/next`、`POST /review/grade` 四档（again/hard/good/easy）；每日目标/新词上限按设备 `api.state` 保存；
- 自定义生词本：`wordbook/store.py` 用 `api.data` 同步单词卡/会话，工具 `english_add/due/review/stats/session/remove/list/goal/reopen` 供 Tina 调用；
- 页面接口 `/words`、`/stats`、`/decks`、`/review/next`、`/review/grade`、`GET/POST /review/settings`、`POST /review/add`；自定义生词本走 `PluginData`/`PluginDataOutbox` 同步，内置词表翻卡 SQLite 仅本地、不同步；
- 当前工具名是 `english_*`（不是旧的 `english_wordbook_*`）；旧独立插件文档已归档。

---

### 8.9 笔记、tip、报告

- 路由在 `api/analytics.py`：`POST /notes/tips`、`POST /notes`、`GET /notes`、`GET /notes/tip-tags`、`GET /notes/folders`、`POST /notes/folders`、`GET /notes/tips/{document_id}`、`GET/PATCH/DELETE /notes/{id}`；
- `services/note.py`：`save_tip`（划词 tip，绑定 document/page）、`save_question_reflection`（题目感想，归 tip）、`save_report`（报告），写 `UserNote`；`_note_folder` 把 report 归「学习报告」、tip 归「tip」；`NoteFolder` 注册文件夹；
- `UserNote.note_type` 实际取值为 `manual / tip / report`（历史 `question_reflection` 读取时归 `tip`）；`tags` 为 JSON；`_enqueue_note` 把变更入 outbox 同步；
- 前端 `NotesPage` 拉列表/文件夹/标签，搜索与标签做客户端筛选；`NoteEditorPage` 编辑 Markdown；`NoteDetailPage` 阅读；报告从进度页生成后也会出现在笔记；
- 划词 tip 创建入口在阅读页/题目感想等位置，调用 `POST /notes/tips`；`GET /notes/tips/{document_id}` 可按资料取 tip；
- 学习报告由 `services/report.py` 调报告 Agent 生成，落 `UserNote(note_type="report")`。

---

### 8.10 进度、报告、专项训练

- `GET /analytics/stats`：统计文档数、题量、作答数、对/错/不会；`GET /analytics/tag-stats`：按知识点标签聚合正确率/作答；`GET /analytics/activity`、`GET /analytics/streak`：`DailyActivity` 热力图与连续天数；`POST /analytics/learning-report` 生成报告（也可以走 `/reports/generate`）；
- `services/analytics.py` 从 `Document`、`GlobalQuestion`、`QuestionRef`、`QuizAnswer`、`DailyActivity` 聚合；`services/report.py` 用 `report/*` 提示词调 Agent，生成 Markdown 报告并保存到笔记；
- 专项训练：`POST /training/targeted/start` → `_weak_tags` 实时读 `analytics_service.get_tag_stats`，取正确率 <60% 的前 5 个标签；`report_id` 只记录，不参与选题；无弱标签时回退全部题目前 10；错题/不会优先；`TrainingPlan` 关联 `QuizSession`；`/training/targeted/sessions/{id}` 续做；`/training/targeted/tutor/{agent_session_id}` 是无状态 LLM 回复，`agent_session_id` 仅占位，没有会话持久化；
- 前端：`LearningAnalyticsPage` 拉统计/活跃/报告，`LearningReportPage` 读报告，`TargetedTrainingPage` 跑专项；`/analytics` 不再单独做成就墙；
- 表：`QuizAnswer`、`QuestionRef`、`DailyActivity`、`TrainingPlan`、`UserNote(report)`。

---

### 8.11 云同步、云存储、短效 Key

**同步**

- 本地表上的写操作通过 `SyncOutbox` 入队（同一 table+record 只留最新一条），3 秒防抖后 push；失败按 3/9/27/... 退避；
- `api/sync.py` 的 `/sync/push`、`/sync/pull`、`/sync/run`、`/sync/status`、`/sync/repush`；
- `services/sync.py`：push 读 outbox；pull 按游标分批，写回本地并做 LWW/冲突处理；本地更新较新时记 `_LOCAL_WINS`，pull 后反向推；云向量也走 `push-vectors/pull-vectors`；
- 读侧：`cloud_read.py` 对目标/任务/文档/学习进度等优先读云端；`cloud_import.py` 负责解析结果上传云端、批量推笔记；通用写入走 `SyncOutbox`，笔记/进度另有 `cloud_note.py`/`cloud_progress.py` 专用通道；
- 广播/事件：`SyncOutbox`/`SyncState` 表；登录后的后台线程做 bootstrap/补拉，避免登录阻塞。

**云存储**

- `api/storage.py`：`GET /storage/items` 列每份资料的本地/云端状态与配额；`POST /items/{doc_id}/upload|download|pause`；`services/sync` 提供 access token，cloud 侧 `/sync/blob/by-document/{id}` 查云端 blob；
- 状态：`local`、`cloud_only`、`synced`、`paused`；暂停偏好写 `cloud_materials.json`；配额/用量由 `/auth/me/storage` 查 zhixu；
- 前端 `CloudSyncPill` 显示同步/待同步/异常，`StorageDialog` 做逐项操作。

**短效 Key**

- 登录后 `api/auth.py` 调 `/auth/gateway-key` 领 Key，写 `ZhixuAccount`；`gateway_key_refresher` 在过期前约 30 秒续期；
- LLM/OCR 每次请求读最新 Key（`_GatewayDeviceHeader` / `call_gateway`），服务端签发新 Key 时吊销旧 Key；OCR 遇 401/403 会重取最新 Key 重试一次，LLM 不做 401 自动重试；续期线程遇 401/403 停止并需重新登录；无本地 `tina.env` 兜底；
- 当前账号是进程级全局；不同账号登录会被 409 拦截，必须先退出登录；退出时停线程、清凭据、切匿名库。

---

### 8.12 插件：注册、页面、沙箱

- `plugins/registry.py` 加载三类来源：`builtin`、外部插件（`external.py`）、MCP（可选）；
- 插件入口 `register(api)`，可用：
  - `api.route` 注册 HTTP 路由（`/api/v1/plugins/<id>/...`）；
  - `api.page` 注册 C2 声明式页面；`api.extensions(slot, items)` 注入宿主扩展槽；`api.tool` 注册 Tina 工具；
  - `api.on`/`api.on_event` 钩子/事件；`api.prompt`/`api.skill`/`api.material_*`（受信门）；
  - `api.data`/`api.state`/`api.data_dir` 数据能力；当前没有 `api.media`（权限枚举只有 `microphone` 占位，无对应 API）；
- C2：`pages.py` 校验页面组件树/信任/上限；`api/plugin_ui.py` 提供 `/plugins-ui/pages`、`/slots`、`/extensions`；前端 `PluginLayoutRenderer`/`PluginPage` 渲染，`frontend/src/features/settings/pluginNav.ts` 决定侧栏；
- C6：`c6.py` + `C6Frame`，sandbox iframe + postMessage + token/RPC；需要受信 + `ui_c6`；
- 外部 explicit：`external.py` 安装台账 + `sandbox/` 子进程；受信（内置/verified/official）进主进程；
- 管理：`api/system.py` 的插件列表/安装/启停/卸载/日志/配置/重载；插件数据同步走 `PluginData`/`PluginDataOutbox`；
- 当前内置示例 `doc_demo` 展示 C2 页面 + 路由 + 动态数据；`english` 是真实业务插件；
- 详细限制/信任/打包见 [plugin-development.md](../plugins/plugin-development.md)。

---

### 8.13 设置

- 前端 `SettingsPage`：外观（主题等 localStorage）、个人信息、Tina 风格、学习强度、任务偏好、模型（LLM）、云端同步、MinerU、数据与系统；
- 配置接口：`GET/PUT /system/llm`、`GET/PUT /system/mineru`、`GET /system/ocr`、`GET /system/plugins`、`GET /system/mineru/install/status`、`POST /system/mineru/install`、`/system/mineru/release`；
- 默认 LLM 走 zhixu 云端网关（登录领短效 Key）；`GET/PUT /system/llm` 额外支持 `mode=direct` 切换为内置供应商直连（前 5 个同价位推荐模型：GLM-5.3-Flash / Qwen3.8-Flash / Doubao-Seed-2.1-Lite / 混元 Hy4 Flash / MiniMax-M3.1-Flash，另含 DeepSeek-Flash 基准）。直连时 `LLM_MODE=direct / LLM_PROVIDER / LLM_API_KEY / BASE_URL / MODEL_NAME` 写本机 `tina.env`（Key 只回显脱敏值，不上传云端；直连费用不扣积分）；未显式 `mode=direct` 时旧 `tina.env` 字段不会改变网关路由。`ocr_via_gateway`、MinerU 设置仍写 `config.yml`，由 `core/config.py` 管理并立即生效；
- 云端同步区块读 `/auth/zhixu/status`、`/sync/status`；可看当前账号/上次同步/待同步；
- `数据与系统` 提供提示词查看（`/system/prompts`；技能列表走 `/plugins-ui/skills`）、本地后端地址、云端地址、连接状态；
- MinerU 区块选择 `ocr_via_gateway`（默认开），本地 MinerU 可一键安装/释放（后台 `system.py` 调 `mineru_service`）；
- 外观/侧栏宽度等纯前端偏好写 localStorage；个人资料/目标写 profile 接口并同步云端。

---

### 8.14 实现相关文件速查

| 你想改什么 | 先看 |
|---|---|
| 登录/Key/会话 | `backend/src/api/auth.py`、`core/zhixu_client.py`、`services/gateway_key_refresher.py`、`services/gateway.py` |
| 对话/上下文/记忆 | `backend/src/services/chat.py`、`api/chat.py`、`services/memory.py`、`services/rag.py` |
| 资料解析/OCR | `backend/src/services/kb.py`、`mineru.py`、`parser.py`、`api/kb.py`、`api/parse.py` |
| 出题/题库 | `backend/src/services/question.py`、`question_gen_jobs.py`、`agents/question_gen_agent.py`、`api/questions.py` |
| 学习关卡/报告 | `backend/src/services/study_plan.py`、`agents/learning_path_agent.py`、`agents/task_agent.py`、`api/study_plan.py`、`api/learning.py` |
| 刷题/试卷 | `backend/src/services/quiz.py`、`exam_paper_extractor.py`、`exam_paper_import.py`、`exam_answer_key.py`、`api/quiz.py`、`api/exam_papers.py` |
| 英语 | `backend/src/plugins/builtin/english/`、`services/asr.py`、`frontend/src/features/english/` |
| 同步/存储 | `backend/src/services/sync.py`、`cloud_read.py`、`cloud_import.py`、`cloud_note.py`、`cloud_progress.py`、`api/sync.py`、`api/storage.py` |
| 插件 | `backend/src/plugins/`、`api/plugin_ui.py`、`api/system.py`、`frontend/src/components/plugin/`、`frontend/src/features/settings/pluginNav.ts` |
| 页面入口 | `frontend/src/routes/index.tsx`、`frontend/src/data/nav.ts` |
