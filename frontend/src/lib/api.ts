/**
 * 竹渐 Web 端 — API 客户端
 * 去登录模式：后端地址由用户在设置页输入服务器 IP，保存在 localStorage
 */

import type {
  ActiveJob,
  Citation,
  DocumentContentMeta,
  DocumentPageDetail,
  DocumentPageList,
  PageQuestionResult,
} from "@/types"

import { resetPlanningCapability } from "./planningCapability"

const API_BASE_STORAGE_KEY = "zhishi_api_base"
const NICKNAME_STORAGE_KEY = "zhishi_nickname"
const DEFAULT_API_BASE = import.meta.env.VITE_API_BASE ?? ""

// ─── 本地昵称（每台设备各自取名，无名称时填写） ─────────────

export function getStoredNickname(): string {
  return (localStorage.getItem(NICKNAME_STORAGE_KEY) || "").trim()
}

export function setStoredNickname(name: string) {
  const normalized = (name || "").trim()
  if (normalized) {
    localStorage.setItem(NICKNAME_STORAGE_KEY, normalized)
  } else {
    localStorage.removeItem(NICKNAME_STORAGE_KEY)
  }
}

export function hasNickname(): boolean {
  return !!getStoredNickname()
}

// ─── 动态服务器地址配置（去登录模式） ─────────────────────
// 用户输入服务器的 IP/域名，保存在 localStorage；
// 所有 API 请求都基于该地址发起，每次运行/连接时先做健康检测。

export function normalizeApiBase(input: string): string {
  let base = (input || "").trim()
  if (!base) return ""
  base = base.replace(/\/+$/, "")
  if (!/^https?:\/\//i.test(base)) {
    base = `http://${base}`
  }
  return base
}

export function getStoredApiBase(): string {
  const stored = localStorage.getItem(API_BASE_STORAGE_KEY)
  return stored ? normalizeApiBase(stored) : ""
}

export function setApiBase(input: string) {
  const previous = getApiBase()
  const normalized = normalizeApiBase(input)
  if (normalized) {
    localStorage.setItem(API_BASE_STORAGE_KEY, normalized)
  } else {
    localStorage.removeItem(API_BASE_STORAGE_KEY)
  }
  if (previous !== getApiBase()) resetPlanningCapability()
}

export function clearApiBase() {
  const previous = getApiBase()
  localStorage.removeItem(API_BASE_STORAGE_KEY)
  if (previous !== getApiBase()) resetPlanningCapability()
}

export function getApiBase(): string {
  const stored = getStoredApiBase()
  if (stored) return stored
  // 后端托管前端时默认同源（相对路径）；独立部署可在设置页配置服务器地址
  return DEFAULT_API_BASE || ""
}

export function getWsUrl(path: string): string {
  const normalized = path.startsWith("/") ? path : `/${path}`
  const base = getApiBase()
  if (base) {
    const u = new URL(base)
    u.protocol = u.protocol === "https:" ? "wss:" : "ws:"
    return `${u.origin}${normalized}`
  }
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:"
  return `${proto}//${window.location.host}${normalized}`
}

/** 同源托管：dev / preview 由 vite proxy 保证同源（见 vite.config.ts 的 server.proxy、
 *  preview.proxy），生产构建由后端托管前端，同样是同源 —— 两种情况都走相对路径。
 *  注意：这里不再按 import.meta.env.DEV 排除开发模式，否则 dev 下会被判定「没配服务器」
 *  而跳到连接服务器页。 */
export function isSameOriginHosted(): boolean {
  if (typeof window === "undefined") return false
  return window.location.protocol === "http:" || window.location.protocol === "https:"
}

export function isServerConfigured(): boolean {
  return !!getStoredApiBase() || !!DEFAULT_API_BASE || isSameOriginHosted()
}

/** 健康检测：探测服务器 /health 端点，返回是否正常 */
export async function checkServerHealth(
  input?: string
): Promise<{ ok: boolean; status: string; message: string; detail?: any }> {
  const base = input ? normalizeApiBase(input) : getApiBase()
  if (!base && !isSameOriginHosted()) {
    return { ok: false, status: "error", message: "请输入服务器地址" }
  }
  try {
    const controller = new AbortController()
    const timeout = setTimeout(() => controller.abort(), 8000)
    const res = await fetch(`${base}/health`, { signal: controller.signal })
    clearTimeout(timeout)
    if (res.ok) {
      const data = await res.json().catch(() => null)
      return {
        ok: true,
        status: data?.status ?? "ok",
        message: data?.status === "ok" ? "服务器运行正常" : "服务器可用（部分组件未就绪）",
        detail: data,
      }
    }
    return { ok: false, status: "error", message: `服务器返回异常状态码 ${res.status}` }
  } catch (e: any) {
    if (e?.name === "AbortError") {
      return { ok: false, status: "error", message: "连接超时，请检查地址与网络" }
    }
    return { ok: false, status: "error", message: `无法连接服务器：${e?.message || "未知错误"}` }
  }
}

export function getThumbnailUrl(docId: string): string {
  return `${getApiBase()}/api/v1/kb/documents/${docId}/thumbnail`
}

// ─── 登录鉴权 ───────────────────────────────────────────

export interface AuthStatus {
  configured: boolean
  authenticated: boolean
  username?: string | null
  nickname?: string | null
}

/** 会话失效事件：AuthContext 监听后跳登录页 */
export const UNAUTHORIZED_EVENT = "zhishi-unauthorized"
export const CHAT_SESSION_DELETED_EVENT = "zhishi:chat-session-deleted"

// ─── 云端账号（zhixu）─────────────────────────────────────
// 前端只跟本地后端说话，本地后端再代理到 zhixu 服务器（见 docs/architecture/zhixu-sync-contract.md）。
// 所以这里的请求地址都是本地后端，只是语义上是「云端账号」。

/** GET /api/v1/auth/zhixu/status */
export interface ZhixuStatus {
  /** 服务器地址是否已配置 */
  configured: boolean
  /** zhixu 服务器地址（来自后端 config.yml 的 zhixu.base_url） */
  base_url: string
  /** 是否已用 zhixu 账号登录过 */
  logged_in: boolean
  /** 已登录的 zhixu 账号邮箱 */
  email: string | null
  /** 账号在别处登录被踢下线（云端 token 已失效） */
  revoked?: boolean
  /** 被踢下线时的提示文案 */
  revoked_message?: string | null
}

/** POST /api/v1/auth/zhixu/login（成功后后端会建立本地会话，前端 refreshAuth 即可） */
export interface ZhixuLoginResult {
  ok: boolean
  username?: string
  email?: string
}

/** GET /api/v1/auth/captcha（本地选图人机验证，登录/注册共用） */
export interface AuthCaptchaTile {
  index: number
  image_data_url: string
}

export interface AuthCaptcha {
  captcha_id: string
  /** 选图验证（Steam 风格九宫格）：按 prompt 选出所有包含目标物体的图片 */
  challenge_type?: "image_select"
  prompt?: string
  target?: string
  tiles?: AuthCaptchaTile[]
  rows?: number
  columns?: number
  expires_in?: number
  scene?: string
}

/** POST /api/v1/auth/zhixu/register */
export interface ZhixuRegisterResult {
  ok?: boolean
  email?: string
  /** 注册成功后签发的一次性自动登录票据（免二次人机验证） */
  login_ticket?: string
  [key: string]: unknown
}

/** GET /api/v1/auth/zhixu/register-policy（云端下发） */
export interface ZhixuRegisterPolicy {
  /** 人机校验：provider 决定客户端渲染哪种控件（turnstile / image） */
  captcha?: {
    enabled?: boolean
    provider?: string
    site_key?: string | null
    [key: string]: unknown
  } | null
  /** 后端合并后的统一策略：本次注册是否必须通过本地选图人机验证 */
  local_captcha_required?: boolean
  invite_code_required?: boolean
  blocked_email_domains?: string[]
  [key: string]: unknown
}

/** GET /api/v1/auth/zhixu/register-captcha（仅 image provider） */
export interface ZhixuRegisterCaptcha {
  /** 图形码 data URL（答案不下发） */
  image?: string
  image_data_url?: string
  captcha_id?: string
  /** 过期秒数（云端可能不给，走默认） */
  expires_in?: number
  [key: string]: unknown
}

/** GET /api/v1/sync/status */
export interface ZhixuSyncStatus {
  /** 待推送（outbox 里没发出去的）条数 */
  pending: number
  last_pull_at: string | null
  last_push_at: string | null
}

/** POST /api/v1/sync/run */
export interface ZhixuSyncResult {
  push?: {
    pushed: number
    failed: number
    pending: number
  }
  pull?: {
    pulled: number
    failed?: number
  }
  /** 兼容旧版后端的扁平响应 */
  pushed?: number
  pulled?: number
  failed?: number
  conflicts?: unknown[]
  [key: string]: unknown
}

/** POST /api/v1/sync/pull（可按表拉） */
export interface ZhixuPullResult {
  pulled: number
  tables: Record<string, number>
  skipped?: string[]
  server_time?: string
}

export const authApi = {
  status() {
    return request<AuthStatus>("GET", "/api/v1/auth/status")
  },
  setup(username: string, password: string) {
    return request<{ ok: boolean; username: string }>("POST", "/api/v1/auth/setup", {
      username,
      password,
    })
  },
  login(username: string, password: string) {
    return request<{ ok: boolean; username: string }>("POST", "/api/v1/auth/login", {
      username,
      password,
    })
  },
  logout() {
    return request<{ ok: boolean }>("POST", "/api/v1/auth/logout")
  },
  me() {
    return request<{ username: string }>("GET", "/api/v1/auth/me")
  },
  points() {
    return request<{
      balance: number
      available: number
      frozen_amount: number
      display_balance: number
      currency: string
      recent_7d_daily_avg_spend?: number
      as_of?: string
    }>("GET", "/api/v1/auth/me/points")
  },
  storage() {
    return request<{ used_bytes: number; limit_bytes: number; plan_name?: string | null }>(
      "GET",
      "/api/v1/auth/me/storage",
    )
  },

  // ─── 云端账号（zhixu）───────────────────────────────────
  /** 云端连接状态：服务器地址 + 已登录的邮箱 */
  zhixuStatus() {
    return request<ZhixuStatus>("GET", "/api/v1/auth/zhixu/status")
  },
  /** 本地图形人机验证（scene: login / register） */
  captcha(scene: "login" | "register" = "login") {
    return request<AuthCaptcha>("GET", `/api/v1/auth/captcha?scene=${encodeURIComponent(scene)}`)
  },
  /** 用 zhixu 账号登录（zhixu 拿邮箱当 username） */
  zhixuLogin(data: {
    username: string
    password: string
    human_captcha_id?: string
    human_captcha_answer?: string
    login_ticket?: string
  }) {
    return request<ZhixuLoginResult>("POST", "/api/v1/auth/zhixu/login", data)
  },
  /** 桌面端启动恢复：用本地持久化的 zhixu 凭据自动恢复登录态 */
  zhixuDeviceSession() {
    return request<{ ok: boolean; username: string; email: string; restored?: boolean }>(
      "POST",
      "/api/v1/auth/zhixu/device-session",
    )
  },
  /** 注册 zhixu 账号（需要邮箱验证码）
   *
   * zhixu 服务端**硬性要求** `confirmed_adult === true`（协议 V1.6 §1.3：
   * 「未勾选不能完成注册」，没有降级分支），缺了直接 422 ADULT_CONFIRM_REQUIRED。
   * 这里把三个同意字段显式列出来，避免调用方漏传。
   */
  zhixuRegister(data: {
    email: string
    password: string
    verification_code: string
    confirmed_adult: boolean
    agreed_terms?: boolean
    agreed_privacy?: boolean
    /** turnstile provider 的 widget token */
    captcha_token?: string
    /** image provider 的图形码 id + 用户输入 */
    captcha_id?: string
    captcha_answer?: string
    /** 本地图形人机验证（始终要求） */
    human_captcha_id?: string
    human_captcha_answer?: string
  }) {
    return request<ZhixuRegisterResult>("POST", "/api/v1/auth/zhixu/register", data)
  },
  /**
   * 注册策略：云端决定要不要人机校验、用哪种（BUG-20261210-01）。
   * 不缓存——provider 与 site_key 都可能随时被云端换掉。
   */
  zhixuRegisterPolicy() {
    return request<ZhixuRegisterPolicy>("GET", "/api/v1/auth/zhixu/register-policy")
  },
  /** 取图形验证码（仅 provider=image 时可用），返回图 + captcha_id */
  zhixuRegisterCaptcha(scene: string = "register") {
    return request<ZhixuRegisterCaptcha>(
      "GET",
      `/api/v1/auth/zhixu/register-captcha?scene=${encodeURIComponent(scene)}`,
    )
  },
  /** 发邮箱验证码 */
  zhixuSendCode(data: { email: string }) {
    return request<{ ok?: boolean; message?: string }>(
      "POST",
      "/api/v1/auth/zhixu/send-code",
      data,
    )
  },
  /** 手动触发一轮同步（push + pull） */
  zhixuSync() {
    return request<ZhixuSyncResult>("POST", "/api/v1/sync/run")
  },
  /** 按表拉取（页面切换时用，只拉当前页需要的表） */
  zhixuPull(tables?: string[]) {
    const qs = tables && tables.length ? `?tables=${encodeURIComponent(tables.join(","))}` : ""
    return request<ZhixuPullResult>("POST", `/api/v1/sync/pull${qs}`)
  },
  /** 按需拉某本文档的向量（打开资料时调，本地已有会自动跳过） */
  zhixuPullVectors(documentId: string) {
    return request<{ pulled: number; skipped?: string; error?: string }>(
      "POST",
      `/api/v1/sync/pull-vectors?document_id=${encodeURIComponent(documentId)}`,
    )
  },
  /** 同步状态：待同步条数 + 上次拉取/推送时间 */
  zhixuSyncStatus() {
    return request<ZhixuSyncStatus>("GET", "/api/v1/sync/status")
  },
}

/** 后端业务错误：message=detail，code 用于前端按错误码自愈（如插件技能失效）。 */
export class ApiError extends Error {
  status: number
  code?: string

  constructor(message: string, status: number, code?: string) {
    super(message)
    this.name = "ApiError"
    this.status = status
    this.code = code
  }
}

/** 解析后端错误体（`{detail, code}` 或纯文本）→ ApiError，保留错误码。 */
function _apiError(status: number, body: string): ApiError {
  let message = body || `请求失败（HTTP ${status}）`
  let code: string | undefined
  try {
    const parsed = JSON.parse(body)
    if (parsed && typeof parsed === "object") {
      const detail = (parsed as { detail?: unknown }).detail
      if (typeof detail === "string") message = detail
      else if (detail !== undefined) message = JSON.stringify(detail)
      const rawCode = (parsed as { code?: unknown }).code
      if (typeof rawCode === "string") code = rawCode
    }
  } catch {
    /* 非 JSON 错误体：保留原文 */
  }
  return new ApiError(message, status, code)
}

export async function request<T = any>(
  method: string,
  path: string,
  body?: any,
  isFormData?: boolean
): Promise<T> {
  const url = `${getApiBase()}${path}`
  const headers: Record<string, string> = {}

  if (!isFormData) {
    headers["Content-Type"] = "application/json"
  }

  // Cloud diagnosis can expire independently of the local session.
  const diagnosis = path.startsWith("/api/v1/plugins/tcn/")
  const res = await fetch(url, {
    method,
    headers,
    ...(diagnosis ? { signal: AbortSignal.timeout(12000) } : {}),
    credentials: "include",
    body: isFormData ? (body as BodyInit) : body ? JSON.stringify(body) : undefined,
  })

  if (!res.ok) {
    if (res.status === 401 && !diagnosis && !path.startsWith("/api/v1/auth/")) {
      window.dispatchEvent(new Event(UNAUTHORIZED_EVENT))
    }
    throw _apiError(res.status, await res.text())
  }

  if (res.status === 204) {
    return undefined as T
  }

  return res.json()
}

async function requestBlob(path: string): Promise<Blob> {
  const url = `${getApiBase()}${path}`
  const res = await fetch(url, { method: "GET", credentials: "include" })

  if (!res.ok) {
    if (res.status === 401 && !path.startsWith("/api/v1/auth/")) {
      window.dispatchEvent(new Event(UNAUTHORIZED_EVENT))
    }
    throw _apiError(res.status, await res.text())
  }

  return res.blob()
}

/** 把 SSE 文本里**已经完整**的那些行切出来逐条回调，返回剩下不完整的尾巴。
 *
 * 之所以要「留尾巴」：流式读的时候一次 chunk 很可能切在半条 JSON 中间，
 * 必须等下一次数据拼上再解析，否则会丢掉最后一条（甚至整段）内容。
 */
function _drainSseLines(
  buffer: string,
  onEvent: (json: Record<string, unknown>) => void
): string {
  const lines = buffer.split("\n")
  const rest = lines.pop() ?? ""
  for (const line of lines) {
    const trimmed = line.trim()
    if (!trimmed.startsWith("data:")) continue
    const payload = trimmed.slice(5).trim()
    if (!payload || payload === "[DONE]") continue
    try {
      onEvent(JSON.parse(payload) as Record<string, unknown>)
    } catch {
      /* 忽略解析错误 */
    }
  }
  return rest
}

function _consumeSseText(
  text: string,
  emit: (json: Record<string, unknown>) => void
): void {
  _drainSseLines(text, emit)
}

/** 首块等待上限：超过就认为这个环境不支持流式读取 */
const FIRST_CHUNK_TIMEOUT_MS = 4000
/** 整段兜底超时：到点一定失败，绝不让 UI 永远转圈 */
const SSE_HARD_TIMEOUT_MS = 180_000

/** 给任意 promise 套一个超时；超时返回 "timeout"（不会把原 promise 挂住） */
function _raceTimeout<T>(p: Promise<T>, ms: number): Promise<T | "timeout"> {
  return new Promise<T | "timeout">((resolve, reject) => {
    const timer = setTimeout(() => resolve("timeout"), ms)
    p.then(
      (v) => {
        clearTimeout(timer)
        resolve(v)
      },
      (e) => {
        clearTimeout(timer)
        reject(e)
      }
    )
  })
}

/**
 * POST 一个 SSE 接口，逐条回调 `data:` 里的 JSON，返回拼起来的正文。
 *
 * **为什么用 XHR 而不是 fetch**：Android WebView 的 `fetch` 不支持真正的流式响应
 * —— `res.body.getReader()` 要么直接不存在，要么能拿到 reader 但永远不吐 chunk
 * （整段响应被缓冲到结束才给）。表现就是「Tina 光标一直闪、但一个字都不出来」。
 *
 * XHR 的 `onprogress` 在 WebView 里是可靠的：真流式就边收边回调；
 * 就算环境把响应整段缓冲了，`onload` 时也能把整段 responseText 一次性交出来。
 * 两种情况下内容都不丢，而且 XHR 一定有 `loadend`，不会像 fetch 的 reader 那样挂死。
 */
export function postSse(
  path: string,
  body: unknown,
  onChunk?: (data: Record<string, unknown>) => void,
  timeoutMs: number = SSE_HARD_TIMEOUT_MS
): Promise<string> {
  const url = `${getApiBase()}${path}`
  let fullContent = ""
  const emit = (json: Record<string, unknown>) => {
    if (typeof json.content === "string" && !json.reasoning_content) {
      fullContent += json.content
    }
    onChunk?.(json)
  }

  // 没有 XMLHttpRequest 的极端环境（SSR / 单测）：退回 fetch 整段读
  if (typeof XMLHttpRequest === "undefined") {
    return fetch(url, {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
      body: JSON.stringify(body),
    }).then(async (res) => {
      const text = await res.text()
      if (!res.ok) {
        if (res.status === 401 && !path.startsWith("/api/v1/auth/")) {
          window.dispatchEvent(new Event(UNAUTHORIZED_EVENT))
        }
        throw _apiError(res.status, text)
      }
      _consumeSseText(text, emit)
      return fullContent
    })
  }

  return new Promise<string>((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    let seen = 0
    let tail = ""
    let settled = false
    let watchdog: ReturnType<typeof setTimeout> | undefined

    const finish = (err?: Error) => {
      if (settled) return
      settled = true
      if (watchdog) clearTimeout(watchdog)
      if (err) reject(err)
      else resolve(fullContent)
    }

    /** 把 responseText 里新增的部分切出来解析（可以重复调用） */
    const pump = () => {
      let text = ""
      try {
        text = xhr.responseText || ""
      } catch {
        return
      }
      if (text.length <= seen) return
      tail += text.slice(seen)
      seen = text.length
      tail = _drainSseLines(tail, emit)
    }

    xhr.onprogress = pump
    xhr.onload = () => {
      // 整段缓冲的环境里 onprogress 可能一次都没触发，这里补最后一次
      pump()
      if (xhr.status >= 200 && xhr.status < 300) {
        if (seen === 0) {
          // 一个字节都没收到才可疑：方便在平板上用 logcat 看到底卡在哪一步
          // （MainActivity 会把前端 console 打到 logcat）
          console.warn("[sse] 响应体是空的", { path, status: xhr.status })
        }
        finish()
        return
      }
      if (xhr.status === 401 && !path.startsWith("/api/v1/auth/")) {
        window.dispatchEvent(new Event(UNAUTHORIZED_EVENT))
      }
      let detail = ""
      try {
        detail = xhr.responseText || ""
      } catch {
        /* ignore */
      }
      finish(_apiError(xhr.status, detail))
    }
    xhr.onerror = () => finish(new Error("连不上服务器，请检查网络或服务器地址后重试"))
    xhr.ontimeout = () => finish(new Error("等 Tina 回话超时了，请重试"))
    xhr.onabort = () => finish(new Error("请求被中断，请重试"))

    xhr.open("POST", url, true)
    xhr.withCredentials = true
    xhr.timeout = timeoutMs
    xhr.setRequestHeader("Content-Type", "application/json")
    xhr.setRequestHeader("Accept", "text/event-stream")

    // XHR 自己的 timeout 之外再加一道保险：个别 WebView 里 timeout 不生效
    watchdog = setTimeout(() => {
      try {
        xhr.abort()
      } catch {
        /* ignore */
      }
      finish(new Error("等 Tina 回话超时了，请重试"))
    }, timeoutMs + 5000)

    try {
      xhr.send(JSON.stringify(body))
    } catch {
      finish(new Error("请求发送失败，请检查服务器地址"))
    }
  })
}

/**
 * 从 fetch 的 Response 里读 SSE —— 只保留给旧调用方/单测。
 *
 * 新代码请用 `postSse`：fetch 的 reader 在 Android WebView 里会被整段缓冲，
 * 表现就是「光标一直闪但不出字」。这里的每个 await 都有超时兜底：
 * 宁可返回半截内容或抛错，也绝不挂住（挂住会让 UI 的 streaming 永远不复位）。
 */
export async function readSseStream(
  res: Response,
  onChunk?: (data: Record<string, unknown>) => void
): Promise<string> {
  let fullContent = ""
  const emit = (json: Record<string, unknown>) => {
    if (typeof json.content === "string") {
      fullContent += json.content
    }
  }

  const reader = res.body?.getReader?.()
  if (!reader) {
    // 环境压根不支持流式：整段读回来解析
    _consumeSseText(await res.text(), emit)
    return fullContent
  }

  const decoder = new TextDecoder()
  let buffer = ""

  while (true) {
    const chunk = await _raceTimeout(reader.read(), FIRST_CHUNK_TIMEOUT_MS)

    if (chunk === "timeout") {
      // 首块超时 → 这个环境把响应缓冲了（reader 永远不吐 chunk）。
      // 这里**不能**再 `reader.cancel()` + `res.text()`：body 已经被 lock，
      // 这两步在 WebView 里会一直挂着，之前就是死在这儿 ——
      // 于是 sendStream 永不 settle，UI 的 streaming/busy 也永远不复位。
      if (!fullContent) throw new Error("流式响应超时，请重试")
      return fullContent
    }

    const { done, value } = chunk
    if (done) break

    buffer += decoder.decode(value, { stream: true })
    buffer = _drainSseLines(buffer, (json) => {
      emit(json)
      onChunk?.(json)
    })
  }

  return fullContent
}

// ─── Uploads（对话/刷题传图）──────────────────────────────

/** 上传图片的可访问 URL（带后端 base，dev 下也正确）。 */
export function uploadUrl(id: string): string {
  return `${getApiBase()}/api/v1/uploads/${encodeURIComponent(id)}`
}

export const uploadsApi = {
  async uploadImage(file: File): Promise<{ id: string; url: string; filename?: string }> {
    const form = new FormData()
    form.append("file", file)
    let res: Response
    try {
      res = await fetch(`${getApiBase()}/api/v1/uploads/image`, {
        method: "POST",
        credentials: "include",
        body: form,
      })
    } catch {
      // fetch 只在网络/跨源失败时 reject，message 是浏览器原文（Failed to fetch），换成人话
      throw new Error("连不上服务器，图片没传上去。请检查网络或服务器地址后重试")
    }
    if (!res.ok) {
      let detail = "图片上传失败"
      try {
        const body = (await res.json()) as { detail?: string }
        if (body?.detail) detail = body.detail
      } catch {
        /* ignore */
      }
      if (res.status === 413) detail = "图片太大，服务器拒绝了这次上传"
      throw new Error(detail)
    }
    return (await res.json()) as { id: string; url: string; filename?: string }
  },

  /** 图片缓存用量（设置页展示） */
  stats() {
    return request<{ count: number; bytes: number }>("GET", "/api/v1/uploads/stats")
  },

  /** 手动清理上传图片；days=0 表示全部（清掉后历史消息/错题回顾里对应的图会看不到） */
  cleanup(days = 30) {
    return request<{ deleted: number; freed_bytes: number }>(
      "POST",
      `/api/v1/uploads/cleanup?days=${days}`,
    )
  },
}

// ─── Chat ──────────────────────────────────────────────

/** 插件对话上下文的标量值：扁平一层，后端校验键名/长度/8KB 上限 */
export type PluginContextValue = string | number | boolean

/**
 * 插件页面（C2 host 组件）带给 Tina 的本轮上下文。
 * 后端只注入**本轮**对话的 system prompt，不写库、不伪造用户消息。
 */
export type PluginChatContext = {
  plugin_id: string
  page?: string
  context?: Record<string, PluginContextValue>
}

/**
 * 插件声明的技能摘要（F11，``GET /api/v1/plugins-ui/skills``）。
 * 前端只拿到名字/描述/图标用于 chips；instruction 只在服务端注入本轮提示词。
 */
export type PluginSkillOption = {
  plugin_id: string
  plugin_name?: string
  name: string
  description: string
  icon?: string | null
}

/** 聊天请求里选中的技能（每轮最多 3 个，后端还会校验存在性/信任）。 */
export type ChatSkillSelection = { plugin_id: string; name: string }

export interface ChatStreamOptions {
  content: string
  session_id?: string
  collection_id?: string
  crisis?: boolean
  remaining_pages?: string[]
  kickoff?: boolean
  attachments?: string[]
  /** 插件页面上下文（P3）：只在本次请求生效 */
  plugin_context?: PluginChatContext
  /** 本轮选中的插件技能（F11）：只在本次请求生效，不落库 */
  skills?: ChatSkillSelection[]
  onChunk?: (data: Record<string, unknown>) => void
}

export const chatApi = {
  send(data: {
    content: string
    session_id?: string
    stream: boolean
    collection_id?: string
    attachments?: string[]
    plugin_context?: PluginChatContext
    skills?: ChatSkillSelection[]
  }) {
    return request<any>("POST", "/api/v1/chat", data)
  },

  async sendStream(options: ChatStreamOptions): Promise<string> {
    const { content, session_id, collection_id, crisis, remaining_pages, kickoff, attachments, plugin_context, skills, onChunk } = options
    // 走 XHR：Android WebView 的 fetch 会把 SSE 整段缓冲，读不到逐字流（见 postSse 注释）
    return postSse(
      "/api/v1/chat",
      {
        content,
        session_id,
        collection_id,
        crisis: Boolean(crisis),
        remaining_pages: remaining_pages ?? undefined,
        kickoff: Boolean(kickoff),
        attachments: attachments ?? undefined,
        plugin_context: plugin_context ?? undefined,
        skills: skills && skills.length > 0 ? skills : undefined,
        stream: true,
      },
      onChunk
    )
  },

  getHistory(sessionId: string) {
    return request<any>("GET", `/api/v1/chat/history?session_id=${sessionId}`)
  },

  getSessions() {
    return request<any>("GET", "/api/v1/chat/sessions")
  },

  async deleteSession(sessionId: string) {
    const result = await request<any>("DELETE", `/api/v1/chat/sessions/${sessionId}`)
    window.dispatchEvent(new CustomEvent(CHAT_SESSION_DELETED_EVENT, { detail: sessionId }))
    return result
  },

  /** 刷题模式：把「当前在刷哪场会话/哪道题」告诉后端，题目信息会带进对话 */
  setQuizContext(sessionId: string, quizSessionId: string | null, questionId: string | null) {
    return request<{ ok: boolean }>(
      "POST",
      `/api/v1/chat/sessions/${encodeURIComponent(sessionId)}/quiz-context`,
      { quiz_session_id: quizSessionId, question_id: questionId },
    )
  },

  /** 学习关卡：把「在学哪份计划 / 第几关 / 哪道题」告诉后端，题目信息会带进对话 */
  setStudyContext(
    sessionId: string,
    ctx: { planId: string | null; levelIndex?: number | null; questionId?: string | null },
  ) {
    return request<{ ok: boolean }>(
      "POST",
      `/api/v1/chat/sessions/${encodeURIComponent(sessionId)}/study-context`,
      {
        plan_id: ctx.planId,
        level_index: ctx.levelIndex ?? null,
        question_id: ctx.questionId ?? null,
      },
    )
  },
}

/** 将 chat history 响应规范为消息数组 */
export function normalizeChatHistory(res: unknown): Array<Record<string, unknown>> {
  if (Array.isArray(res)) return res
  if (res && typeof res === "object") {
    const obj = res as Record<string, unknown>
    if (Array.isArray(obj.messages)) return obj.messages as Array<Record<string, unknown>>
    if (Array.isArray(obj.data)) return obj.data as Array<Record<string, unknown>>
  }
  return []
}

// ─── KB (知识库) ───────────────────────────────────────

export const kbApi = {
  listCollections() {
    return request<any>("GET", "/api/v1/kb/collections")
  },

  createCollection(data: { name: string; zone: "study" | "life"; description?: string }) {
    return request<any>("POST", "/api/v1/kb/collections", data)
  },

  updateCollection(collectionId: string, data: { name?: string; description?: string }) {
    return request<any>("PATCH", `/api/v1/kb/collections/${collectionId}`, data)
  },

  upload(file: File, collectionId?: string, forceScanned?: boolean, groupId?: string) {
    const formData = new FormData()
    formData.append("file", file)
    if (collectionId) {
      formData.append("collection_id", collectionId)
    }
    if (forceScanned != null) {
      formData.append("force_scanned", String(forceScanned))
    }
    if (groupId) {
      formData.append("group_id", groupId)
    }
    return request<any>("POST", "/api/v1/kb/upload", formData, true)
  },

  listDocuments(page = 1, limit = 20, collectionId?: string, opts?: { groupId?: string; ungroupedOnly?: boolean; zone?: string }) {
    const params = new URLSearchParams({ page: String(page), limit: String(limit) })
    if (collectionId) params.set("collection_id", collectionId)
    if (opts?.groupId) params.set("group_id", opts.groupId)
    if (opts?.ungroupedOnly) params.set("ungrouped_only", "true")
    if (opts?.zone) params.set("zone", opts.zone)
    return request<any>("GET", `/api/v1/kb/documents?${params}`)
  },

  listGroups(collectionId?: string) {
    const params = new URLSearchParams()
    if (collectionId) params.set("collection_id", collectionId)
    const q = params.toString()
    return request<{ groups: import("@/types").DocumentGroupItem[]; total: number }>(
      "GET",
      `/api/v1/kb/groups${q ? `?${q}` : ""}`
    )
  },

  createGroup(data: { name: string; collection_id?: string; description?: string }) {
    return request<import("@/types").DocumentGroupItem>("POST", "/api/v1/kb/groups", data)
  },

  getGroup(groupId: string) {
    return request<import("@/types").DocumentGroupDetail>("GET", `/api/v1/kb/groups/${groupId}`)
  },

  updateGroup(groupId: string, data: { name?: string; description?: string; cover_document_id?: string }) {
    return request<import("@/types").DocumentGroupItem>("PATCH", `/api/v1/kb/groups/${groupId}`, data)
  },

  deleteGroup(groupId: string) {
    return request<any>("DELETE", `/api/v1/kb/groups/${groupId}`)
  },

  addGroupDocuments(groupId: string, documentIds: string[]) {
    return request<import("@/types").DocumentGroupDetail>("POST", `/api/v1/kb/groups/${groupId}/documents`, {
      document_ids: documentIds,
    })
  },

  removeGroupDocument(groupId: string, documentId: string) {
    return request<import("@/types").DocumentGroupDetail>(
      "DELETE",
      `/api/v1/kb/groups/${groupId}/documents/${documentId}`
    )
  },

  getDocumentStatus(batchId: string) {
    return request<any>("GET", `/api/v1/kb/documents/${batchId}/status`)
  },

  deleteDocument(docId: string) {
    return request<any>("DELETE", `/api/v1/kb/documents/${docId}`)
  },

  reparseDocument(docId: string, force = false) {
    const q = force ? "?force=true" : ""
    return request<any>("POST", `/api/v1/kb/documents/${docId}/reparse${q}`)
  },

  listActiveTasks() {
    return request<{ tasks: import("@/types").ActiveParseTask[] }>(
      "GET",
      "/api/v1/kb/tasks/active",
    )
  },

  retryBlockedTasks() {
    return request<{ requeued: number }>("POST", "/api/v1/kb/tasks/retry-blocked")
  },

  /** 重试卡住的解析：等待 OCR 的 + 中断后卡在 pending/processing 的 */
  retryStuckTasks() {
    return request<{ requeued: number }>("POST", "/api/v1/kb/tasks/retry")
  },

  reindexVectors(documentId?: string) {
    const q = documentId ? `?document_id=${encodeURIComponent(documentId)}` : ""
    return request<{ documents: number }>("POST", `/api/v1/kb/reindex${q}`)
  },

  getDocumentContent(docId: string, opts?: { metaOnly?: boolean }) {
    const q = opts?.metaOnly ? "?meta_only=true" : ""
    return request<DocumentContentMeta>("GET", `/api/v1/kb/documents/${docId}/content${q}`)
  },

  fetchDocumentFile(docId: string) {
    return requestBlob(`/api/v1/kb/documents/${docId}/file`)
  },

  getDocumentSegments(docId: string) {
    return request<any>("GET", `/api/v1/kb/documents/${docId}/segments`)
  },

  getDocumentPages(docId: string) {
    return request<DocumentPageList>("GET", `/api/v1/kb/documents/${docId}/pages`)
  },

  getDocumentPage(docId: string, pageNumber: number) {
    return request<DocumentPageDetail>(
      "GET",
      `/api/v1/kb/documents/${docId}/pages/${pageNumber}`
    )
  },

  listDocumentImages(docId: string, page?: number | null) {
    const qs = page != null && page > 0 ? `?page=${page}` : ""
    return request<{ document_id: string; images: DocumentImageItem[] }>(
      "GET",
      `/api/v1/kb/documents/${encodeURIComponent(docId)}/images${qs}`,
    )
  },

  getLearningPath(docId: string) {
    return request<import("@/types").LearningPathResult>(
      "GET",
      `/api/v1/kb/documents/${docId}/learning-path`
    )
  },

  generateLearningPath(docId: string) {
    return request<import("@/types").LearningPathResult>(
      "POST",
      `/api/v1/kb/documents/${docId}/learning-path`
    )
  },

  getConfig() {
    return request<any>("GET", "/api/v1/kb/config")
  },

  /** 导出书本+题库 zip 包，并触发浏览器下载 */
  async exportPackage(
    docId: string,
    displayName?: string,
    opts?: { includeOriginal?: boolean }
  ) {
    const q = opts?.includeOriginal ? "?include_original=true" : ""
    const blob = await requestBlob(`/api/v1/kb/documents/${docId}/export${q}`)
    const url = URL.createObjectURL(blob)
    const a = document.createElement("a")
    a.href = url
    a.download = `${displayName || "document"}-书本包.zip`
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    URL.revokeObjectURL(url)
  },

  /**
   * 导入书本包：后端立刻返回 job_id，解包/落盘/分段/向量化在后台跑。
   *
   * 用 XHR 而不是 fetch：为了拿「上传中」的真实百分比（大包几十 MB 时很需要）。
   * 上传完成后（拿到 job_id）改由轮询 /api/v1/jobs/{id} 看处理进度。
   */
  importPackage(
    file: File,
    collectionId?: string,
    onUploadProgress?: (pct: number) => void,
  ): Promise<{ status: string; job_id?: string }> {
    const formData = new FormData()
    formData.append("file", file)
    if (collectionId) {
      formData.append("collection_id", collectionId)
    }
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest()
      xhr.open("POST", `${getApiBase()}/api/v1/kb/import`)
      xhr.withCredentials = true
      xhr.upload.onprogress = (e) => {
        if (e.lengthComputable && onUploadProgress) {
          onUploadProgress(e.loaded / e.total)
        }
      }
      xhr.onload = () => {
        let body: (Record<string, unknown> & { detail?: string }) | null = null
        try {
          body = JSON.parse(xhr.responseText) as Record<string, unknown> & { detail?: string }
        } catch {
          body = null
        }
        if (xhr.status >= 200 && xhr.status < 300 && body) {
          resolve(body as { status: string; job_id?: string })
          return
        }
        reject(new Error(body?.detail || `导入失败（HTTP ${xhr.status}）`))
      }
      xhr.onerror = () =>
        reject(new Error("连不上服务器，导入没发出去。请检查网络或服务器地址后重试"))
      xhr.send(formData)
    })
  },

  /** 通用后台作业进度（导入/导出/重解析…都靠它轮询） */
  getJob(jobId: string) {
    return request<ActiveJob>("GET", `/api/v1/jobs/${encodeURIComponent(jobId)}`)
  },
}

// ─── 扫描件解析 ────────────────────────────────────────

export interface DocParsePage {
  page: number
  text: string
}

export interface DocParsePreview {
  filename: string
  total_pages: number
  pages: DocParsePage[]
  images: Record<string, string>
}

export interface DocParseImportResult {
  message: string
  status: string
  document_id?: string
  id?: string
  file_name?: string
  collection_id?: string
  segment_status?: string
  indexing_status?: string
}

export const docParseApi = {
  /** 上传 PDF，MinerU 解析并返回按页 md + 图片（不落库） */
  preview(file: File) {
    const formData = new FormData()
    formData.append("file", file)
    return request<DocParsePreview>("POST", "/api/v1/parse/preview", formData, true)
  },

  /** 编辑后的 md 直接导入知识库（跳过重新解析，保留分页结构） */
  importMarkdown(
    markdown: string,
    filename: string,
    collectionId?: string,
    images?: Record<string, string>
  ) {
    const formData = new FormData()
    formData.append("markdown", markdown)
    formData.append("filename", filename)
    if (collectionId) {
      formData.append("collection_id", collectionId)
    }
    if (images && Object.keys(images).length > 0) {
      formData.append("images", JSON.stringify(images))
    }
    return request<DocParseImportResult>(
      "POST",
      "/api/v1/parse/import-md",
      formData,
      true
    )
  },

  /** md zip 包导入知识库（合并为一个文档） */
  importZip(file: File, collectionId?: string) {
    const formData = new FormData()
    formData.append("file", file)
    if (collectionId) {
      formData.append("collection_id", collectionId)
    }
    return request<DocParseImportResult>(
      "POST",
      "/api/v1/parse/import-zip",
      formData,
      true
    )
  },
}

/** 生成文档图片的完整 URL（图床式引用，供 md 图片渲染） */
export type DocumentImageItem = {
  file_name: string
  page_num: number
  url_path: string
}

export function documentImageUrl(docId: string, filename: string): string {
  const base = getApiBase().replace(/\/$/, "")
  return `${base}/api/v1/kb/documents/${encodeURIComponent(docId)}/images/${encodeURIComponent(filename)}`
}

/** 文档图床 base（MarkdownWithMath imageBaseUrl） */
export function documentImageBase(docId: string): string {
  const base = getApiBase().replace(/\/$/, "")
  return `${base}/api/v1/kb/documents/${encodeURIComponent(docId)}/images`
}

// ─── Questions ─────────────────────────────────────────

export const questionsApi = {
  list(params: {
    document_id?: string
    collection_id?: string
    group_id?: string
    keyword?: string
    /** 只取这一章的题（刷题筛选浮窗用） */
    chapter_id?: string
  }) {
    const qs = new URLSearchParams()
    if (params.document_id) qs.set("document_id", params.document_id)
    if (params.collection_id) qs.set("collection_id", params.collection_id)
    if (params.group_id) qs.set("group_id", params.group_id)
    if (params.keyword) qs.set("keyword", params.keyword)
    if (params.chapter_id) qs.set("chapter_id", params.chapter_id)
    const q = qs.toString()
    return request<any>("GET", `/api/v1/questions${q ? `?${q}` : ""}`)
  },

  generateFromPages(data: {
    document_id: string
    page_numbers: number[]
    questions_per_page?: number
  }) {
    return request<PageQuestionResult>("POST", "/api/v1/questions/generate-from-pages", data)
  },

  generateWholeDocument(data: {
    document_id: string
    questions_per_page?: number
  }) {
    return request<PageQuestionResult>(
      "POST",
      "/api/v1/questions/generate-whole-document",
      {
        document_id: data.document_id,
        questions_per_page: data.questions_per_page ?? 1,
      }
    )
  },

  listJobs() {
    return request<{ jobs: import("@/types").QuestionGenJob[] }>("GET", "/api/v1/questions/jobs")
  },

  generateStream(data: {
    document_id: string
    page_numbers: number[]
    questions_per_page?: number
  }, onChunk: (chunk: { event: string; content?: string; questions?: any[] }) => void): Promise<void> {
    // 同样走 XHR：WebView 里 fetch 的 reader 读不到流
    return postSse(
      "/api/v1/questions/generate-stream",
      data,
      onChunk as (chunk: Record<string, unknown>) => void
    ).then(() => undefined)
  },

  get(questionId: string) {
    return request<any>("GET", `/api/v1/questions/${questionId}`)
  },

  deleteByDocument(documentId: string) {
    const qs = new URLSearchParams({ document_id: documentId })
    return request<{ deleted_count: number; document_id?: string }>(
      "DELETE",
      `/api/v1/questions?${qs.toString()}`
    )
  },

  deleteBulk(data: {
    document_id?: string
    collection_id?: string
    question_ids?: string[]
  }) {
    return request<{ deleted_count: number }>("DELETE", "/api/v1/questions/bulk", data)
  },
}

// ─── Materials (题目材料) ──────────────────────────────

export interface MaterialItem {
  id: string
  document_id: string
  kind: string
  title?: string | null
  content?: string | null
  pages?: number[]
  chapter_id?: string | null
  audio_ref?: string | null
  created_at?: string | null
}

export const materialsApi = {
  list(params?: { document_id?: string; keyword?: string; limit?: number }) {
    const qs = new URLSearchParams()
    if (params?.document_id) qs.set("document_id", params.document_id)
    if (params?.keyword) qs.set("keyword", params.keyword)
    if (params?.limit != null) qs.set("limit", String(params.limit))
    const q = qs.toString()
    return request<{ materials: MaterialItem[] }>(
      "GET",
      `/api/v1/materials${q ? `?${q}` : ""}`
    )
  },

  get(materialId: string) {
    return request<MaterialItem>("GET", `/api/v1/materials/${encodeURIComponent(materialId)}`)
  },
}

// ─── Quiz ──────────────────────────────────────────────

export const quizApi = {
  createSession(data: {
    document_id?: string
    collection_id?: string
    group_id?: string
    question_ids?: string[]
    /** 按书本章节刷题（仅取该章题目） */
    chapter_id?: string
    /** 多章节（与 chapter_id 并集）；不传=全书 */
    chapter_ids?: string[]
    /** "type"=按题型排序（单选→…→应用） */
    sort?: "type"
    title?: string
    filter?: "all" | "undone" | "wrong" | "unknown"
    tags?: string[]
    /** 题型筛选（single_choice/…/material）；不传=全部 */
    question_types?: string[]
    /** 难度筛选：1=简单 2=中等 3=困难；不传=不限（含未标注老题） */
    difficulties?: number[]
    /** 抽题数量；不传=符合条件全部 */
    count?: number
    /** balanced=按题型尽量均衡随机（默认）；自定义配额用 type_counts */
    distribute?: "balanced" | "custom"
    /** 试卷模式：按题型配额随机组卷（material=材料题） */
    type_counts?: Record<string, number>
    resume?: boolean
    advanced_plan_id?: string
  task_id?: string
  }) {
    return request<any>("POST", "/api/v1/quiz/sessions", data)
  },

  listQuestionNotes(questionId: string) {
    return request<{ notes: import("@/types").QuestionNote[] }>(
      "GET",
      `/api/v1/quiz/questions/${encodeURIComponent(questionId)}/notes`,
    )
  },

  /** 单题详情：题目 + 累计统计 + 历次作答（含照片）+ 来源文档 */
  questionHistory(questionId: string) {
    return request<import("@/types").QuestionHistory>(
      "GET",
      `/api/v1/quiz/questions/${encodeURIComponent(questionId)}/history`,
    )
  },

  addQuestionNote(questionId: string, contentMd: string, documentId?: string) {
    return request<import("@/types").QuestionNote>(
      "POST",
      `/api/v1/quiz/questions/${encodeURIComponent(questionId)}/notes`,
      { content_md: contentMd, document_id: documentId },
    )
  },

  getSession(sessionId: string) {
    return request<any>("GET", `/api/v1/quiz/sessions/${sessionId}`)
  },

  /** 记录做题游标（当前停在第几题），多端/多入口据此对齐 */
  setProgress(sessionId: string, index: number) {
    return request<any>(
      "POST",
      `/api/v1/quiz/sessions/${encodeURIComponent(sessionId)}/progress`,
      { index },
    )
  },

  /** 统一结算：把本场会话里 pending 的答案一次性判出来 */
  gradeAll(sessionId: string) {
    return request<{ graded: number; total: number }>(
      "POST",
      `/api/v1/quiz/sessions/${encodeURIComponent(sessionId)}/grade-all`,
    )
  },

  listActiveSessions() {
    return request<{ sessions: import("@/types").QuizSession[] }>("GET", "/api/v1/quiz/active-sessions")
  },

  /** 最近的刷题会话（含已完成），刷题页历史列表用 */
  listSessionHistory(limit = 30) {
    return request<{ sessions: import("@/types").QuizSessionSummary[] }>(
      "GET",
      `/api/v1/quiz/session-history?limit=${limit}`,
    )
  },

  completeSession(sessionId: string) {
    return request<any>("POST", `/api/v1/quiz/sessions/${sessionId}/complete`)
  },

  getRecentActiveSession(documentId: string) {
    return request<any>("GET", `/api/v1/quiz/sessions/recent/by-document/${documentId}`)
  },

  submitAnswer(
    sessionId: string,
    data: {
      question_id: string
      user_answer?: string
      status?: "unknown"
      time_spent_seconds?: number
      request_ai_grade?: boolean
      attachments?: string[]
      /** 统一结算模式：只记答案，判题留到 gradeAll */
      defer_grade?: boolean
    }
  ) {
    return request<any>("POST", `/api/v1/quiz/sessions/${sessionId}/answers`, data)
  },

  grade(data: {
    question_id: string
    user_answer?: string
    status?: "unknown"
    document_id?: string
    chat_message_id?: string
    request_ai_grade?: boolean
    attachments?: string[]
  }) {
    return request<any>("POST", "/api/v1/quiz/grade", data)
  },

  getResults(sessionId: string) {
    return request<any>("GET", `/api/v1/quiz/sessions/${sessionId}/results`)
  },
}

// ─── Tutor ─────────────────────────────────────────────

export const tutorApi = {
  createSession(data: {
    question_id: string
    quiz_session_id?: string
    quiz_answer_id?: string
  }) {
    return request<any>("POST", "/api/v1/tutor/sessions", data)
  },

  getSession(sessionId: string) {
    return request<any>("GET", `/api/v1/tutor/sessions/${sessionId}`)
  },

  sendMessage(sessionId: string, content: string, stream = false, attachments?: string[]) {
    if (stream) {
      return fetch(`${getApiBase()}/api/v1/tutor/sessions/${sessionId}/messages`, {
        method: "POST",
        credentials: "include",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ content, stream: true, attachments: attachments ?? [] }),
      })
    }
    return request<any>("POST", `/api/v1/tutor/sessions/${sessionId}/messages`, {
      content,
      stream: false,
      attachments: attachments ?? [],
    })
  },

  async sendMessageStream(
    sessionId: string,
    content: string,
    onChunk?: (data: Record<string, unknown>) => void,
    attachments?: string[]
  ): Promise<string> {
    return postSse(
      `/api/v1/tutor/sessions/${sessionId}/messages`,
      { content, stream: true, attachments: attachments ?? [] },
      onChunk
    )
  },
}

// ─── Dashboard ───────────────────────────────────────────

export const dashboardApi = {
  getSuggestions() {
    return request<any>("GET", "/api/v1/dashboard/suggestions")
  },
}

export const tasksApi = {
  getGoal() {
    return request<{
      id: string
      text: string
      attributes?: Record<string, unknown> | null
      valid_until?: string | null
      status: string
    } | null>("GET", "/api/v1/me/goal")
  },

  putGoal(data: { text: string; attributes?: Record<string, unknown> | null; valid_until?: string | null }) {
    return request<any>("PUT", "/api/v1/me/goal", data)
  },

  getToday() {
    return request<import("@/types").TodayTasksResult>("GET", "/api/v1/tasks/today")
  },

  ensureToday() {
    return request<import("@/types").TodayTasksResult>("POST", "/api/v1/tasks/today/ensure")
  },

  getHistory(days = 60) {
    return request<import("@/types").TaskHistoryResult>(
      "GET",
      `/api/v1/tasks/history?days=${encodeURIComponent(String(days))}`,
    )
  },

  restore(taskId: string) {
    return request<import("@/types").RestoreTaskResult>(
      "POST",
      `/api/v1/tasks/${encodeURIComponent(taskId)}/restore`,
    )
  },
}

export type UserProfile = {
  user_id: number
  nickname?: string | null
  role?: string | null
  onboarding_status: string
  has_goal: boolean
  goal?: {
    id: string
    text: string
    status?: string
    attributes?: Record<string, unknown> | null
    valid_until?: string | null
  } | null
  onboarding_session_id?: string | null
  tina_style?: "default" | "tsundere" | string
  /** 学习强度档位：gentle（温柔：少题）/ normal（标准）/ strict（严格：多题、多易错） */
  study_tier?: "gentle" | "normal" | "strict" | string
  /** 每日最多布置几条任务；空/未设 = 不限制 */
  task_max_daily_count?: number | null
  /** 今日学习满多少分钟后不再布置；空/未设 = 不限制 */
  task_max_study_minutes?: number | null
}

export const profileApi = {
  get() {
    return request<UserProfile>("GET", "/api/v1/me/profile")
  },
  put(data: {
    nickname?: string
    role?: string
    onboarding_status?: string
    tina_style?: string
    study_tier?: string
    task_max_daily_count?: number | null
    task_max_study_minutes?: number | null
  }) {
    return request<UserProfile>("PUT", "/api/v1/me/profile", data)
  },
}

export type MineruSettings = {
  mode: "local" | "cloud"
  api_token: string
  api_base: string
  model_version: "pipeline" | "vlm"
  pdf_parse_policy: "smart" | "all" | "scanned_only"
  /** 扫描件是否优先走 zhixu 网关的 /v1/ocr（默认开；关掉回本地 mineru-api） */
  ocr_via_gateway?: boolean
  config_path?: string
  /** 运行时状态 */
  installed?: boolean
  available?: boolean
  installing?: boolean
  install_dir?: string
}

/** 内置可直连模型目录项（价格仅展示，以供应商账单为准） */
export type LlmModelOption = {
  id: string
  provider_id: string
  provider_name: string
  model_id: string
  label: string
  base_url: string
  context_window?: number
  max_output?: number
  modalities?: string[]
  pricing?: {
    currency?: string
    input?: number
    output?: number
    cache_hit?: number
    note?: string
    [key: string]: unknown
  }
  tags?: string[]
  recommended?: boolean
}

/** LLM 配置视图：默认走云端网关；可切换为直连模型 API（mode=direct） */
export type LlmSettings = {
  api_key: string
  api_key_set: boolean
  base_url: string
  model_name: string
  env_path: string
  provider?: "gateway" | "tina_env" | "direct"
  gateway_ready?: boolean
  gateway_email?: string | null
  local_key_set?: boolean
  ocr_via_gateway?: boolean
  /** 模型来源：默认 gateway；direct=直连供应商 API */
  mode?: "gateway" | "direct"
  provider_id?: string
  provider_name?: string
  direct_ready?: boolean
  models?: LlmModelOption[]
}

/** 扫描件解析现在走哪条路 */
export type OcrStatus = {
  ocr_via_gateway: boolean
  gateway_ready: boolean
  effective: "gateway" | "mineru"
}

export type MineruInstallStatus = {
  state: "idle" | "installing" | "done" | "failed"
  log: string[]
  install_dir: string
  installed: boolean
}

export const systemApi = {
  /** LLM 配置：默认云端网关，可切直连模型 API */
  getLlm() {
    return request<LlmSettings>("GET", "/api/v1/system/llm")
  },
  putLlm(data: {
    mode?: "gateway" | "direct"
    provider_id?: string
    model_id?: string
    api_key?: string
    base_url?: string
    model_name?: string
    ocr_via_gateway?: boolean
  }) {
    return request<LlmSettings>("PUT", "/api/v1/system/llm", data)
  },

  /** 扫描件现在走网关 OCR 还是本地 MinerU */
  getOcrStatus() {
    return request<OcrStatus>("GET", "/api/v1/system/ocr")
  },

  getMineru() {
    return request<MineruSettings>("GET", "/api/v1/system/mineru")
  },
  putMineru(data: Partial<MineruSettings>) {
    return request<MineruSettings>("PUT", "/api/v1/system/mineru", data)
  },
  installMineru() {
    return request<MineruInstallStatus>("POST", "/api/v1/system/mineru/install")
  },
  mineruInstallStatus() {
    return request<MineruInstallStatus>("GET", "/api/v1/system/mineru/install/status")
  },
  releaseMineru() {
    return request<{ released: boolean }>("POST", "/api/v1/system/mineru/release")
  },
  // ─── 插件（内置领域插件 + 外部插件 + MCP）───
  getMarketPlugins(q?: string) {
    const suffix = q ? `?q=${encodeURIComponent(q)}` : ""
    return request<{
      configured: boolean
      market_url?: string
      plugins: MarketPlugin[]
      total?: number
      error?: string
    }>("GET", `/api/v1/system/plugins/market${suffix}`)
  },
  installFromMarket(pluginId: string, version?: string) {
    return request<{
      ok: boolean
      install: PluginInstallResult
      version?: string
      state?: string
      state_reason?: string
      plugin?: PluginItem | null
      lifecycle?: PluginLifecycleResult
      errors?: Array<{ plugin_id?: string; server_id?: string; error: string }>
      plugins_dir?: string
    }>("POST", "/api/v1/system/plugins/market/install", {
      plugin_id: pluginId,
      version,
    })
  },
  getPluginLogs(pluginId: string, limit = 200) {
    return request<{ plugin_id: string; lines: PluginLogLine[] }>(
      "GET",
      `/api/v1/system/plugins/${encodeURIComponent(pluginId)}/logs?limit=${limit}`,
    )
  },
  clearPluginLogs(pluginId: string) {
    return request<{ ok: boolean }>(
      "DELETE",
      `/api/v1/system/plugins/${encodeURIComponent(pluginId)}/logs`,
    )
  },
  getPlugins() {
    return request<PluginsStatus>("GET", "/api/v1/system/plugins")
  },
  /** 启用/停用插件；回执里的 lifecycle 是 F10 生命周期钩子执行报告 */
  setPluginEnabled(pluginId: string, enabled: boolean) {
    return request<PluginsStatus>(
      "PUT",
      `/api/v1/system/plugins/${encodeURIComponent(pluginId)}`,
      { enabled },
    )
  },
  reloadPlugins() {
    return request<PluginsStatus>("POST", "/api/v1/system/plugins/reload")
  },
  /**
   * 资料类型流水线：重新处理一份已解析资料。
   *
   * 用于「先传资料、后装插件」的回填，或分类/处理失败后手动重跑；
   * 后台 worker 执行，返回 {document_id, queued, reason}。
   */
  reprocessMaterial(documentId: string) {
    return request<{ document_id: string; queued: boolean; reason?: string }>(
      "POST",
      "/api/v1/system/plugins/material/reprocess",
      { document_id: documentId },
    )
  },
  /** 安装/升级外部插件：上传 zip 包（后端校验清单、原子替换、装完自动 reload） */
  installPlugin(file: File) {
    const form = new FormData()
    form.append("file", file)
    return request<PluginInstallResult>(
      "POST",
      "/api/v1/system/plugins/install",
      form,
      true,
    )
  },
  /** 卸载外部插件：删代码 + 连带清数据；回执带 lifecycle / data_cleanup 真实状态 */
  uninstallPlugin(pluginId: string) {
    return request<PluginUninstallResult>(
      "DELETE",
      `/api/v1/system/plugins/${encodeURIComponent(pluginId)}`,
    )
  },
  /** 读插件设置：声明（settings）+ 当前值（secret 已打码） */
  getPluginConfig(pluginId: string) {
    return request<PluginConfigResult>(
      "GET",
      `/api/v1/system/plugins/${encodeURIComponent(pluginId)}/config`,
    )
  },
  /** 保存插件设置（后端按声明校验类型，写盘后自动 reload） */
  putPluginConfig(pluginId: string, values: Record<string, unknown>) {
    return request<{ ok: boolean; plugin_id: string; values: Record<string, unknown> }>(
      "PUT",
      `/api/v1/system/plugins/${encodeURIComponent(pluginId)}/config`,
      { values },
    )
  },
  /** 列出所有提示词模板（分类 + 标题 + 说明） */
  listPrompts() {
    return request<{ prompts: PromptItem[]; count: number }>("GET", "/api/v1/system/prompts")
  },
  /** 读一个提示词模板原文（原样返回，Jinja 变量不渲染） */
  getPrompt(category: string, name: string) {
    return request<PromptDetail>(
      "GET",
      `/api/v1/system/prompts/${encodeURIComponent(category)}/${encodeURIComponent(name)}`,
    )
  },
}

/** 动态数据源超时：**覆盖到 body 读完**（插件页面不能因为一个接口卡住一直转圈） */
const PLUGIN_SOURCE_TIMEOUT_MS = 8000
/** 动态数据源成功响应体上限（字节，流式累计）。插件只该回列表/统计这种小 JSON */
const PLUGIN_SOURCE_MAX_BYTES = 256 * 1024
/** 动态数据源错误响应体上限：detail 文案读这么多就够，不能把 500 的巨量 body 读进内存 */
const PLUGIN_SOURCE_MAX_ERROR_BYTES = 8 * 1024
/** source.route 只允许本插件相对路径：以 / 开头、URL 安全字符 */
const PLUGIN_SOURCE_ROUTE_RE = /^\/[A-Za-z0-9/_.-]*$/
/** 插件 id：与后端 external._ID_RE 一致（防 `..` 之类把 URL 规范化出插件前缀） */
const PLUGIN_ID_RE = /^[a-z0-9_-]{1,64}$/
/** 动态 query 参数 key/value：与后端 pages.SOURCE_PARAM_RE 对齐 */
const PLUGIN_SOURCE_PARAM_RE = /^[A-Za-z0-9_.-]{1,64}$/

/** C2 表单提交超时：**覆盖到 body 读完**（表单是写操作，不能无限转圈）。 */
const PLUGIN_FORM_TIMEOUT_MS = 8000
/** 表单提交成功响应体上限（流式累计）；表单通常只回 `{ok: true}` 这类小 JSON。 */
const PLUGIN_FORM_MAX_BYTES = 64 * 1024
/** 表单提交错误响应体上限：只读 detail 文案（8KB），不把 500 的巨量 body 读进内存。 */
const PLUGIN_FORM_MAX_ERROR_BYTES = 8 * 1024
/** 表单提交请求体上限（与后端 pages.MAX_FORM_BODY_BYTES 对齐：64KB）。 */
const PLUGIN_FORM_MAX_BODY_BYTES = 64 * 1024
/** 一次提交最多几个字段（与后端 pages.MAX_FORM_FIELDS 对齐）。 */
const PLUGIN_FORM_MAX_FIELDS = 10
/** 单个字段值的字符上限（前端兜底；具体 maxLength 由页面声明）。 */
const PLUGIN_FORM_MAX_VALUE_CHARS = 2000
/** 表单字段名：与后端 pages.FORM_FIELD_NAME_RE 一致。 */
const PLUGIN_FORM_FIELD_RE = /^[a-z][a-z0-9_]{0,31}$/
/** C2 表单提交标记头：宿主中间件据此强制 JSON/体积/扁平标量/字段白名单契约。 */
const PLUGIN_FORM_REQUEST_HEADER = "X-Zhishi-Plugin-Form"
/** 会踩原型链语义的字段名：与后端 FORBIDDEN_CONTEXT_KEYS 一致。 */
const FORBIDDEN_FORM_FIELD_NAMES = new Set([
  "__proto__",
  "constructor",
  "prototype",
])

/** 动态数据源的 GET query 参数（值已归一化成字符串；≤5 个）。 */
export type PluginSourceParams = Record<string, string>

/** 动态数据加载选项：页面组件卸载时用 signal 取消在途请求（P1-1 / P3-7）。 */
export type PluginSourceLoadOptions = {
  params?: PluginSourceParams
  signal?: AbortSignal
}

/** 插件 id 白名单：小写字母/数字/下划线/连字符，1–64。 */
export function isSafePluginId(pluginId: unknown): pluginId is string {
  return typeof pluginId === "string" && PLUGIN_ID_RE.test(pluginId)
}

/**
 * C2 动态数据组件的 source.route 白名单（前端第二道防线）。
 *
 * 后端在注册阶段已经严格校验过，但页面组件树仍按「外部输入」处理：
 * 这里拒绝协议/域名、``..``、反斜杠、查询串/片段、``//host``、空白和
 * ``.`` / ``..`` 路径段（浏览器会把 ``/./x`` 规范化成 ``/x``，与注册路由对不上），
 * 保证拼出来的 URL 一定落在 ``/api/v1/plugins/<plugin_id>`` 命名空间下。
 */
export function isSafePluginSourceRoute(route: unknown): route is string {
  if (typeof route !== "string" || !route.startsWith("/")) return false
  if (route.length > 500) return false
  if (route.startsWith("//")) return false
  if (route.includes("://") || route.includes("..") || route.includes("\\")) return false
  if (route.includes("?") || route.includes("#")) return false
  if (/\s/.test(route)) return false
  if (route.split("/").some((segment) => segment === "." || segment === "..")) return false
  return PLUGIN_SOURCE_ROUTE_RE.test(route)
}

/** 校验并拼动态 query 串（URLSearchParams 编码；非法参数直接拒绝）。 */
function buildPluginSourceQuery(params: unknown): URLSearchParams {
  const query = new URLSearchParams()
  if (params == null) return query
  if (typeof params !== "object" || Array.isArray(params)) {
    throw new Error("插件数据参数不合法")
  }
  const entries = Object.entries(params as Record<string, unknown>)
  if (entries.length > 5) throw new Error("插件数据参数最多 5 个")
  for (const [key, value] of entries) {
    if (
      !PLUGIN_SOURCE_PARAM_RE.test(key) ||
      typeof value !== "string" ||
      !PLUGIN_SOURCE_PARAM_RE.test(value)
    ) {
      throw new Error("插件数据参数不合法（只允许字母/数字/_/-/.）")
    }
    query.set(key, value)
  }
  return query
}

function concatBytes(chunks: Uint8Array[], total: number): Uint8Array {
  const out = new Uint8Array(total)
  let offset = 0
  for (const chunk of chunks) {
    out.set(chunk, offset)
    offset += chunk.byteLength
  }
  return out
}

/**
 * 流式读取响应体：**累计字节数超过上限立即停止**，不把整段 body 读进内存。
 *
 * - ``truncate=true``（错误响应体）：读到上限就截断返回，不报“过大”；
 * - ``truncate=false``（成功响应体）：超限取消读取并抛“响应过大”；
 * - 与 ``signal`` 竞速：超时/组件卸载 abort 时立刻 reject，不会卡在 read() 上。
 *
 * 极端环境没有 ``res.body`` 时退回 ``arrayBuffer()``（仍有上限检查，只是无法
 * 边读边中止；现代浏览器/WebView 都走流式分支）。
 */
async function readBodyLimited(
  res: Response,
  limit: number,
  signal: AbortSignal,
  truncate: boolean,
): Promise<Uint8Array> {
  const body = res.body
  if (!body || typeof body.getReader !== "function") {
    const buffer = await res.arrayBuffer()
    if (buffer.byteLength > limit) {
      if (truncate) return new Uint8Array(buffer.slice(0, limit))
      throw new Error("插件数据响应过大，已停止加载")
    }
    return new Uint8Array(buffer)
  }

  const reader = body.getReader()
  const chunks: Uint8Array[] = []
  let total = 0
  let abortListener: (() => void) | null = null
  const aborted = new Promise<never>((_, reject) => {
    abortListener = () =>
      reject(Object.assign(new Error("aborted"), { name: "AbortError" }))
    if (signal.aborted) abortListener()
    else signal.addEventListener("abort", abortListener, { once: true })
  })
  try {
    while (true) {
      const { done, value } = await Promise.race([reader.read(), aborted])
      if (done) break
      if (!value) continue
      const remaining = limit - total
      if (value.byteLength > remaining) {
        if (remaining > 0) {
          chunks.push(value.subarray(0, remaining))
          total += remaining
        }
        await reader.cancel().catch(() => undefined)
        if (truncate) return concatBytes(chunks, total)
        throw new Error("插件数据响应过大，已停止加载")
      }
      chunks.push(value)
      total += value.byteLength
    }
  } finally {
    if (abortListener) signal.removeEventListener("abort", abortListener)
    try {
      reader.releaseLock()
    } catch {
      /* 已 cancel/release 时忽略 */
    }
  }
  return concatBytes(chunks, total)
}

/**
 * 加载插件页面动态数据（C2 ``list`` / ``stat`` 组件用）。
 *
 * - **同源**请求 ``/api/v1/plugins/<pluginId><route>``，``credentials: "include"``；
 * - 只允许 GET（页面不会借插件身份做写操作）；``pluginId`` / ``route`` / ``params``
 *   都过白名单，``redirect: "error"`` 且校验 ``res.redirected/res.url``——插件
 *   handler 返回 3xx 也不能跳出插件前缀/跨域（P2-1）；
 * - **8s 总超时**（覆盖 body 读取）；成功 body 流式累计 ≤256KB、超限立即中止；
 *   错误 body 只读 ≤8KB；``options.signal``（组件卸载）可取消在途请求；
 * - 非 2xx / 超时 / 重定向 / 非 JSON / 响应体过大都抛可读错误，由渲染器显示
 *   错误态 + 重试；返回 ``unknown``，调用方必须继续按脏数据防护。
 */
export async function loadPluginSource(
  pluginId: unknown,
  route: unknown,
  method: unknown = "GET",
  options: PluginSourceLoadOptions = {},
): Promise<unknown> {
  if (!isSafePluginId(pluginId)) {
    throw new Error("插件 id 不合法")
  }
  if (!isSafePluginSourceRoute(route)) {
    throw new Error("插件数据接口地址不合法")
  }
  if (String(method ?? "GET").toUpperCase() !== "GET") {
    throw new Error("插件数据接口只支持 GET")
  }
  const query = buildPluginSourceQuery(options.params)
  const suffix = query.toString()
  const path = `/api/v1/plugins/${pluginId}${route}${suffix ? `?${suffix}` : ""}`

  // 预期响应 URL：同源 + 精确 path/query；重定向后的 res.url 必然对不上
  let expectedUrl: string
  try {
    expectedUrl = new URL(`${getApiBase()}${path}`, window.location.href).href
  } catch {
    throw new Error("插件数据接口地址不合法")
  }

  const controller = new AbortController()
  const outer = options.signal
  let timedOut = false
  let outerAborted = false
  const onOuterAbort = () => {
    outerAborted = true
    controller.abort()
  }
  if (outer) {
    if (outer.aborted) {
      outerAborted = true
      controller.abort()
    } else {
      outer.addEventListener("abort", onOuterAbort, { once: true })
    }
  }
  const timer = setTimeout(() => {
    timedOut = true
    controller.abort()
  }, PLUGIN_SOURCE_TIMEOUT_MS)
  const cleanup = () => {
    clearTimeout(timer)
    outer?.removeEventListener("abort", onOuterAbort)
  }
  const abortReason = () =>
    timedOut
      ? "加载插件数据超时，请重试"
      : outerAborted
        ? "插件数据加载已取消"
        : "加载插件数据失败，请重试"

  try {
    let res: Response
    try {
      res = await fetch(expectedUrl, {
        method: "GET",
        credentials: "include",
        redirect: "error",
        signal: controller.signal,
        headers: { Accept: "application/json" },
      })
    } catch (err) {
      if (controller.signal.aborted || (err as { name?: string } | null)?.name === "AbortError") {
        throw new Error(abortReason())
      }
      throw new Error("加载插件数据失败，请检查网络后重试")
    }

    // redirect:"error" 已在浏览器层阻止跟随；这里再兜一层：
    // 不认重定向、不认非预期 URL（同源 && 精确 path+query）。
    if (res.redirected) {
      throw new Error("插件数据接口不允许重定向")
    }
    if (!res.url || res.url !== expectedUrl) {
      throw new Error("插件数据接口返回了意外的地址（已阻止重定向）")
    }

    if (!res.ok) {
      if (res.status === 401) {
        window.dispatchEvent(new Event(UNAUTHORIZED_EVENT))
      }
      let message = `插件数据接口返回错误（HTTP ${res.status}）`
      try {
        const bytes = await readBodyLimited(
          res,
          PLUGIN_SOURCE_MAX_ERROR_BYTES,
          controller.signal,
          true,
        )
        const parsed = JSON.parse(new TextDecoder().decode(bytes)) as {
          detail?: unknown
        } | null
        if (parsed && typeof parsed === "object" && typeof parsed.detail === "string") {
          message = parsed.detail
        }
      } catch {
        if (controller.signal.aborted) throw new Error(abortReason())
        /* 错误体读不出来（非 JSON/中断）：保留带状态码的默认文案 */
      }
      throw new Error(message)
    }

    // 先看 Content-Length 早失败（chunked/gzip 时可能没有，流式读取仍会兜住）
    const declared = Number(res.headers.get("content-length") ?? "")
    if (Number.isFinite(declared) && declared > PLUGIN_SOURCE_MAX_BYTES) {
      throw new Error("插件数据响应过大，已停止加载")
    }

    let bytes: Uint8Array
    try {
      bytes = await readBodyLimited(
        res,
        PLUGIN_SOURCE_MAX_BYTES,
        controller.signal,
        false,
      )
    } catch (err) {
      if (controller.signal.aborted) throw new Error(abortReason())
      throw err
    }

    try {
      return JSON.parse(new TextDecoder().decode(bytes)) as unknown
    } catch {
      throw new Error("插件数据接口返回的不是 JSON")
    }
  } finally {
    cleanup()
  }
}

/** 表单提交的扁平值：只允许字符串/有限数字/布尔（与后端「提交体 = 扁平 JSON」一致）。 */
export type PluginFormValue = string | number | boolean
/** 一次表单提交的请求体（键是页面声明的字段名）。 */
export type PluginFormValues = Record<string, PluginFormValue>
/** 表单提交选项：组件卸载时用 signal 取消在途请求。 */
export type PluginFormSubmitOptions = {
  signal?: AbortSignal
}

/**
 * 校验并序列化表单提交体（前端第二道防线）。
 *
 * 页面声明已经过后端严格校验，但组件树仍按「外部输入」处理：
 * 字段名只允许 `[a-z][a-z0-9_]{0,31}`，拒绝 `__proto__` / `constructor` /
 * `prototype`；值只能是字符串/有限数字/布尔（禁止嵌套对象/数组）；≤10 个字段、
 * 单值 ≤2000 字、序列化后 ≤16KB。非法时抛可读错误，**不发请求**。
 */
function buildPluginFormBody(values: unknown): string {
  if (typeof values !== "object" || values === null || Array.isArray(values)) {
    throw new Error("表单数据不合法")
  }
  const entries = Object.entries(values as Record<string, unknown>)
  if (entries.length > PLUGIN_FORM_MAX_FIELDS) {
    throw new Error(`表单最多 ${PLUGIN_FORM_MAX_FIELDS} 个字段`)
  }
  const cleaned: PluginFormValues = {}
  for (const [key, raw] of entries) {
    if (!PLUGIN_FORM_FIELD_RE.test(key) || FORBIDDEN_FORM_FIELD_NAMES.has(key)) {
      throw new Error("表单字段名不合法")
    }
    if (typeof raw === "boolean") {
      cleaned[key] = raw
    } else if (typeof raw === "number") {
      if (!Number.isFinite(raw)) throw new Error("表单数字必须是有限值")
      cleaned[key] = raw
    } else if (typeof raw === "string") {
      if (raw.length > PLUGIN_FORM_MAX_VALUE_CHARS) {
        throw new Error("表单字段值过长")
      }
      cleaned[key] = raw
    } else {
      throw new Error("表单字段值只支持字符串/数字/布尔")
    }
  }
  const json = JSON.stringify(cleaned)
  const bytes = new TextEncoder().encode(json).byteLength
  if (bytes > PLUGIN_FORM_MAX_BODY_BYTES) {
    // P2-3：文案带出实际大小/上限，用户才知道删多少；64KB 能覆盖 10×2000 字符。
    throw new Error(
      `表单内容过大（${bytes} 字节，上限 ${PLUGIN_FORM_MAX_BODY_BYTES / 1024}KB），请精简字段后重试`,
    )
  }
  return json
}

/**
 * 提交 C2 表单（``form`` 组件的 submit 动作）。
 *
 * - **同源** JSON POST ``/api/v1/plugins/<pluginId><route>``，``credentials: "include"``；
 *   只允许 POST（页面不会借插件身份做其它写操作），``pluginId`` / ``route`` /
 *   提交体都过白名单；请求带 ``X-Zhishi-Plugin-Form: 1``，宿主中间件据此强制
 *   「JSON-only + ≤64KB + 扁平标量 + ≤10 字段」契约（普通插件 POST 不带该头，行为不变）；
 * - ``redirect: "error"`` 且校验 ``res.redirected/res.url``——插件 handler 返回 3xx
 *   也不能跳出插件前缀/跨域；CSRF 防护 = 会话 Cookie ``SameSite=Lax`` + 宿主对
 *   表单请求强制 Origin 同源 + JSON-only 约定（不是只靠 Content-Type）；
 * - **8s 总超时**（覆盖 body 读取）；成功 body 流式累计 ≤64KB、错误 body ≤8KB；
 *   ``options.signal``（组件卸载）可取消在途请求；
 * - 非 2xx / 超时 / 重定向 / 非 JSON / 响应体过大都抛可读错误，由表单组件显示在
 *   表单内（不 alert）；返回 ``unknown``，调用方不要直接展示。
 */
export async function submitPluginForm(
  pluginId: unknown,
  route: unknown,
  values: unknown,
  options: PluginFormSubmitOptions = {},
): Promise<unknown> {
  if (!isSafePluginId(pluginId)) {
    throw new Error("插件 id 不合法")
  }
  if (!isSafePluginSourceRoute(route)) {
    throw new Error("表单提交地址不合法")
  }
  const body = buildPluginFormBody(values)
  const path = `/api/v1/plugins/${pluginId}${route}`

  // 预期响应 URL：同源 + 精确 path；重定向后的 res.url 必然对不上
  let expectedUrl: string
  try {
    expectedUrl = new URL(`${getApiBase()}${path}`, window.location.href).href
  } catch {
    throw new Error("表单提交地址不合法")
  }

  const controller = new AbortController()
  const outer = options.signal
  let timedOut = false
  let outerAborted = false
  const onOuterAbort = () => {
    outerAborted = true
    controller.abort()
  }
  if (outer) {
    if (outer.aborted) {
      outerAborted = true
      controller.abort()
    } else {
      outer.addEventListener("abort", onOuterAbort, { once: true })
    }
  }
  const timer = setTimeout(() => {
    timedOut = true
    controller.abort()
  }, PLUGIN_FORM_TIMEOUT_MS)
  const cleanup = () => {
    clearTimeout(timer)
    outer?.removeEventListener("abort", onOuterAbort)
  }
  const abortReason = () =>
    timedOut
      ? "提交超时，请重试"
      : outerAborted
        ? "提交已取消"
        : "提交失败，请重试"

  try {
    let res: Response
    try {
      res = await fetch(expectedUrl, {
        method: "POST",
        credentials: "include",
        redirect: "error",
        signal: controller.signal,
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
          // 宿主中间件据此强制「JSON + ≤64KB + 扁平标量 + ≤10 字段」契约；
          // 普通插件 POST 不带这个头，行为不变。
          [PLUGIN_FORM_REQUEST_HEADER]: "1",
        },
        body,
      })
    } catch (err) {
      if (controller.signal.aborted || (err as { name?: string } | null)?.name === "AbortError") {
        throw new Error(abortReason())
      }
      throw new Error("提交失败，请检查网络后重试")
    }

    // redirect:"error" 已在浏览器层阻止跟随；这里再兜一层：
    // 不认重定向、不认非预期 URL（同源 && 精确 path）。
    if (res.redirected) {
      throw new Error("插件接口不允许重定向")
    }
    if (!res.url || res.url !== expectedUrl) {
      throw new Error("插件接口返回了意外的地址（已阻止重定向）")
    }

    if (!res.ok) {
      if (res.status === 401) {
        window.dispatchEvent(new Event(UNAUTHORIZED_EVENT))
      }
      let message = `插件接口返回错误（HTTP ${res.status}）`
      try {
        const bytes = await readBodyLimited(
          res,
          PLUGIN_FORM_MAX_ERROR_BYTES,
          controller.signal,
          true,
        )
        const parsed = JSON.parse(new TextDecoder().decode(bytes)) as {
          detail?: unknown
        } | null
        if (parsed && typeof parsed === "object" && typeof parsed.detail === "string") {
          message = parsed.detail
        }
      } catch {
        if (controller.signal.aborted) throw new Error(abortReason())
        /* 错误体读不出来（非 JSON/中断）：保留带状态码的默认文案 */
      }
      throw new Error(message)
    }

    if (res.status === 204) return null

    // 先看 Content-Length 早失败（chunked/gzip 时可能没有，流式读取仍会兜住）
    const declared = Number(res.headers.get("content-length") ?? "")
    if (Number.isFinite(declared) && declared > PLUGIN_FORM_MAX_BYTES) {
      throw new Error("插件接口响应过大，已停止处理")
    }

    let bytes: Uint8Array
    try {
      bytes = await readBodyLimited(
        res,
        PLUGIN_FORM_MAX_BYTES,
        controller.signal,
        false,
      )
    } catch (err) {
      if (controller.signal.aborted) throw new Error(abortReason())
      throw err
    }
    if (bytes.byteLength === 0) return null
    try {
      return JSON.parse(new TextDecoder().decode(bytes)) as unknown
    } catch {
      throw new Error("插件接口返回的不是 JSON")
    }
  } finally {
    cleanup()
  }
}

/** C2 插件页面 / 宿主扩展槽的只读接口（后端 src/api/plugin_ui.py） */
export const pluginUiApi = {
  /** 所有启用插件的页面摘要；传 pluginId 只看一个插件（不含 layout） */
  listPages(pluginId?: string) {
    const suffix = pluginId ? `?plugin_id=${encodeURIComponent(pluginId)}` : ""
    return request<{ pages: PluginPageListItem[] }>("GET", `/api/v1/plugins-ui/pages${suffix}`)
  },
  /** 单个页面（含组件树）；插件停用/页面不存在时后端 404 */
  getPage(pluginId: string, pageName: string) {
    return request<PluginPageEntry>(
      "GET",
      `/api/v1/plugins-ui/pages/${encodeURIComponent(pluginId)}/${encodeURIComponent(pageName)}`,
    )
  },
  /**
   * 页面动态数据源（C2 list/stat）：同源 GET 本插件接口。
   * 插件页面宿主把它注入渲染器；渲染器本身不知道 URL 怎么拼。
   * ``options.signal`` 用于组件卸载/切页时取消在途请求。
   */
  loadSource(
    pluginId: string,
    route: string,
    method: "GET" | string = "GET",
    options: PluginSourceLoadOptions = {},
  ) {
    return loadPluginSource(pluginId, route, method, options)
  },
  /**
   * 页面表单提交（C2 form）：同源 JSON POST 本插件的写接口。
   * 渲染器不拼 URL——页面宿主把它注入渲染器，用页面声明的 ``submit.route`` 提交。
   * ``options.signal`` 用于组件卸载时取消在途请求。
   */
  submitForm(
    pluginId: string,
    route: string,
    values: PluginFormValues,
    options: PluginFormSubmitOptions = {},
  ) {
    return submitPluginForm(pluginId, route, values, options)
  },
  /**
   * C6 自定义界面入口（P5）：为页面声明里的 ``{"type": "c6"}`` 换一个短期
   * 资源 token、一个短期 RPC token 和 iframe URL。
   *
   * - 仍走正常会话鉴权（后端 ``main.py`` 只放行 C6 的 GET 静态资源 / sdk.js 与
   *   POST RPC）；
   * - 返回的 ``url`` 把**静态资源 token** 放在**路径段**里：sandbox iframe 内的
   *   相对子资源（``./app.js``）会继承路径前缀，query 不会；
   * - ``rpc_token`` 只给 C6Frame 通过 postMessage 注入 SDK（调插件自己的接口），
   *   不写 URL、不写日志；``sid`` 是页面视图的会话 id，刷新 token 时复用它
   *   （后端限流按「插件+sid」计数）。
   */
  c6Index(pluginId: string, pageName: string, sid?: string) {
    const suffix = sid ? `&sid=${encodeURIComponent(sid)}` : ""
    return request<PluginC6IndexEntry>(
      "POST",
      `/api/v1/plugins-ui/c6/${encodeURIComponent(pluginId)}/index?page=${encodeURIComponent(pageName)}${suffix}`,
    )
  },
  /** 一个宿主槽位上所有插件的数据 */
  getSlot(slot: string) {
    return request<{ slot: string; items: PluginSlotGroup[] }>(
      "GET",
      `/api/v1/plugins-ui/extensions/${encodeURIComponent(slot)}`,
    )
  },
  /** 所有启用插件声明的技能摘要（F11；Tina 输入框 chips 用，不含 instruction） */
  listSkills(pluginId?: string) {
    const suffix = pluginId ? `?plugin_id=${encodeURIComponent(pluginId)}` : ""
    return request<{ skills: PluginSkillOption[] }>("GET", `/api/v1/plugins-ui/skills${suffix}`)
  },
  /** 所有启用插件的提示词片段摘要（F9，排查「插件往提示词里加了什么」） */
  listPromptFragments(target?: string) {
    const suffix = target ? `?target=${encodeURIComponent(target)}` : ""
    return request<{ fragments: Array<Record<string, unknown>> }>(
      "GET",
      `/api/v1/plugins-ui/prompts${suffix}`,
    )
  },
}

/** 章节学习记录（「查看学习」页） */
export type StudyPlanHistoryQuestion = {
  question_id: string
  stem: string
  question_type: string
  difficulty?: number | null
  attempts: number
  spent_seconds: number
  status: string
  last_answered_at?: string | null
}

export type StudyPlanHistoryLevel = {
  index: number
  title: string
  points: string[]
  questions: StudyPlanHistoryQuestion[]
}

export type StudyPlanHistory = {
  plan_id: string
  chapter_title: string | null
  document_id: string
  completed: boolean
  levels: StudyPlanHistoryLevel[]
  summary: {
    level_count: number
    question_count: number
    answer_count: number
    total_seconds: number
  }
}

/** 提示词清单项 */
export type PromptItem = {
  category: string
  name: string
  file: string
  title: string
  description: string
  size: number
}

export type PromptDetail = PromptItem & { content: string }

/** 插件设置项声明（plugin.json 的 settings） */
export type PluginSettingField = {
  key: string
  type: "string" | "number" | "boolean" | "select" | string
  label?: string
  description?: string
  default?: unknown
  options?: string[]
  /** 密码框 + 列表里打码（不加密存储） */
  secret?: boolean
}

export type PluginConfigResult = {
  plugin_id: string
  settings: PluginSettingField[]
  values: Record<string, unknown>
  error?: string | null
}

/** 一个插件（内置或外部）的展示信息 */
export type PluginItem = {
  tier?: "core" | "official" | "community"
  hide_from_market?: boolean
  nav_hidden?: boolean
  plugin_id: string
  name?: string
  description?: string
  version?: string
  /** 开发者：清单里的 author，内置插件默认「竹渐官方」 */
  author?: string
  homepage?: string | null
  /** 这个插件能干什么（清单里的 features，逐条展示） */
  features?: string[]
  /** 申请了哪些权限（目前只做展示，不做限制） */
  permissions?: string[]
  official?: boolean
  source?: "builtin" | "external" | string
  enabled?: boolean
  routes: string[]
  tools: string[]
  prompt: boolean
  /** 外部插件才有 */
  path?: string | null
  trust?: string
  data_dir?: string
  api_version?: string
  entry?: string
  /** 设置项声明（plugin.json 的 settings），有才显示设置区 */
  settings?: PluginSettingField[]
  /** 加载队列状态（P1）：ready / failed / blocked / loading / queued */
  state?: string
  state_reason?: string
  state_error?: string
  /** 依赖声明（P1） */
  depends?: Array<{ id: string; version: string; optional: boolean }>
  /** 支持的平台（P1） */
  platforms?: string[]
  /** C2 声明式页面（P3）：入口在插件详情里，点开是 /plugins/:id/page/:name */
  pages?: PluginPageSummary[]
  /** 注册过数据的宿主扩展槽（P3），如 quiz.question.detail */
  extensions?: string[]
  /** 是否可用 C2 host 组件（内置 / verified 外部插件才为 true） */
  host_ui?: boolean
  /** 是否可用 C6 自定义界面（sandbox iframe；内置 / verified 外部插件才为 true） */
  c6?: boolean
  /** 是否预装官方插件（只能停用，不能卸载） */
  preinstalled?: boolean
  /** 插件注册的资料类型（资料类型流水线；status 里给摘要） */
  material_kinds?: Array<{ kind_id: string; title: string; has_handler: boolean }>
}

/** 资料类型流水线里某个插件注册的「资料类型」（领域表） */
export type MaterialKindItem = {
  kind_id: string
  title: string
  description?: string
  examples?: string[]
  priority?: number
  plugin_id: string
  plugin_name?: string
  builtin?: boolean
  official?: boolean
  trust?: string
  enabled?: boolean
  has_handler?: boolean
}

/** C2 页面摘要（status 里只给摘要，组件树走 pluginUiApi.getPage） */
export type PluginPageSummary = {
  name: string
  title: string
  icon?: string | null
  /** 侧栏分组：plugins（默认）/ main / learning */
  nav?: string | null
}

/** 一个插件页面（含后端严格校验过的组件树） */
export type PluginPageEntry = PluginPageSummary & {
  plugin_id: string
  plugin_name: string
  source?: string
  layout: unknown
}

/** 页面列表接口只回摘要（不含 layout，见 P3-11） */
export type PluginPageListItem = PluginPageSummary & {
  plugin_id: string
  plugin_name: string
  source?: string
}

/**
 * C6 自定义界面入口（P5）：``POST /api/v1/plugins-ui/c6/{plugin_id}/index``。
 *
 * ``url`` 是 iframe 的 src（**静态资源 token** 在路径段里）；``token`` 只读、短期、
 * 绑定插件，不是用户 token。``rpc_token`` 是 SDK 调插件自己接口用的短期 RPC
 * token（只经 postMessage 注入，不写 URL）；``sid`` 是页面视图的会话 id（刷新
 * token 时复用，后端限流按插件+sid 计数）。``height`` 是页面声明的初始高度
 * （前端仍会夹到上限）。
 */
export type PluginC6IndexEntry = {
  plugin_id: string
  page: string
  bundle: string
  title: string
  height: number
  url: string
  token: string
  expires_at: number
  /** 短期 RPC token：只经 postMessage(c6.init) 注入 SDK，不写 URL */
  rpc_token: string
  /** RPC token 过期时间（unix 秒） */
  rpc_expires_at: number
  /** 页面视图会话 id（刷新 token 时复用；限流按插件+sid 计数） */
  sid: string
}

/** 宿主扩展槽里的一条数据（插件提交，字段白名单见后端 extensions.py） */
export type PluginSlotItem = {
  id?: string
  title?: string
  text?: string
  links?: Array<{ label: string; href: string }>
}

/** 一个插件在一个槽位上的数据分组 */
export type PluginSlotGroup = {
  plugin_id: string
  plugin_name: string
  items: PluginSlotItem[]
}

/** 插件运行日志（环形缓冲，最近 500 行） */
/** 市场目录里的一条（来自独立插件市场服务器） */
export type MarketPlugin = Pick<PluginItem, "tier" | "hide_from_market"> & {
  plugin_id: string
  name: string
  summary?: string
  latest_version?: string | null
  updated_at?: string
}

export type PluginLogLine = {
  seq: number
  ts: number
  level: "debug" | "info" | "warning" | "error" | string
  message: string
  extra?: Record<string, unknown>
}

/** F10 生命周期钩子执行报告（安装/启停/卸载回执里带；ok=false 时前端要如实提示） */
export type PluginLifecycleResult = {
  plugin_id?: string
  event?: "install" | "enable" | "disable" | "uninstall" | string
  ran?: number
  failed?: number
  timed_out?: number
  /** true = 插件未加载，钩子没有执行（不是成功） */
  skipped?: boolean
  skipped_hooks?: number
  budget_exhausted?: boolean
  ok?: boolean
  results?: Array<{
    handler: string
    priority?: number
    status: "ok" | "error" | "timeout" | "skipped" | string
    duration_ms?: number
  }>
  errors?: string[]
  error?: string
}

/** 安装结果：成功与否、装到哪、是否升级、失败原因、生命周期钩子报告 */
export type PluginInstallResult = {
  ok: boolean
  install: {
    plugin_id: string
    name: string
    version: string
    message: string
    upgraded?: boolean
    backup?: string | null
    installed_to?: string
    trust?: string
    sha256?: string
  }
  plugin: PluginItem | null
  /** F10：install 生命周期钩子执行报告（跳过/失败都要展示） */
  lifecycle?: PluginLifecycleResult
  errors: Array<{ plugin_id?: string; server_id?: string; error: string }>
  plugins_dir: string
}

/** 卸载结果：代码/数据清理的**真实**状态 + 生命周期钩子报告（F10-13） */
export type PluginUninstallResult = {
  ok: boolean
  uninstall: {
    plugin_id: string
    removed_code: boolean
    data_kept: boolean
    message: string
    error?: string
  }
  data_cleanup: {
    cloud: "deleted" | "pending" | string
    cloud_reason?: string | null
    message: string
    errors?: string[]
  }
  lifecycle?: PluginLifecycleResult
  detached?: { plugin_id: string; detached: boolean }
  swept?: string[]
  errors: Array<{ plugin_id?: string; server_id?: string; error: string }>
  plugins_dir?: string
}

/** 插件状态：内置插件、外部插件、MCP server 的连接情况 */
export type PluginsStatus = {
  builtin: PluginItem[]
  /** 外部插件（storage/plugins/<id>/），没装过就是空数组 */
  external?: PluginItem[]
  mcp: {
    configured: boolean
    connected: boolean
    servers: Array<{ server_id: string; tools: string[] }>
  }
  hooks: Record<string, string[]>
  errors: Array<{ plugin_id?: string; server_id?: string; error: string }>
  /** 外部插件安装目录（设置页提示用） */
  plugins_dir?: string
  api_version?: string
  allow_unsigned?: boolean
  /** 宿主支持的扩展槽白名单（P3） */
  ui_slots?: Array<{ name: string; title: string; description: string; max_items: number }>
  /** F10：启停接口回执附带的生命周期钩子报告 */
  lifecycle?: PluginLifecycleResult
  /** 资料类型流水线：当前启用插件注册的全部资料类型（领域表） */
  kinds?: MaterialKindItem[]
}

export type OnboardingUiItem = {
  type: string
  id?: string
  status?: string
  goal?: string
  nickname?: string
  role?: string
}

export const onboardingApi = {
  getSession(replay = false) {
    const q = replay ? "?replay=1" : ""
    return request<{
      session_id: string
      profile: UserProfile
      messages: Array<Record<string, unknown>>
      needs_kickoff: boolean
    }>(`GET`, `/api/v1/onboarding/session${q}`)
  },
}

// ─── Analytics (学习分析) ────────────────────────────────

export const analyticsApi = {
  getStats() {
    return request<import("@/types").LearningStats>("GET", "/api/v1/analytics/stats")
  },

  getTagStats(documentId?: string) {
    const qs = documentId ? `?document_id=${documentId}` : ""
    return request<import("@/types").TagStatsResult>("GET", `/api/v1/analytics/tag-stats${qs}`)
  },

  generateLearningReport() {
    return request<{ report: import("@/types").LearningReport; saved_to_notes: boolean }>(
      "POST",
      "/api/v1/analytics/learning-report"
    )
  },

  /** 学习时长：活跃 + 刷题（今日 + 累计） */
  getActivity() {
    return request<import("@/types").ActivityStats>("GET", "/api/v1/analytics/activity")
  },

  /** 打卡统计：累计天数 / 连续 / 热力图 */
  getStreak() {
    return request<import("@/types").StreakStats>("GET", "/api/v1/analytics/streak")
  },

  /** 心跳上报活跃秒数（前端计时，单次上限 90s） */
  reportActivity(seconds: number) {
    return request<import("@/types").ActivityStats>(
      "POST",
      "/api/v1/analytics/activity",
      { seconds }
    )
  },
}

// ─── Plans (学习计划) ──────────────────────────────────

export const plansApi = {
  list() {
    return request<{ plans: import("@/types").StudyPlan[] }>("GET", "/api/v1/plans")
  },

  create(data: { title: string; goal?: string }) {
    return request<import("@/types").StudyPlan>("POST", "/api/v1/plans", data)
  },

  removePlan(id: string) {
    return request<{ deleted: boolean }>("DELETE", `/api/v1/plans/${id}`)
  },

  /** 某月任务（日历视图数据源） */
  listTasksByMonth(month: string) {
    return request<import("@/types").PlanTask[]>(
      "GET",
      `/api/v1/plans/tasks/month?month=${encodeURIComponent(month)}`
    )
  },

  createTask(planId: string, data: { title: string; due_date?: string }) {
    return request<import("@/types").PlanTask>(
      "POST",
      `/api/v1/plans/${planId}/tasks`,
      data
    )
  },

  updateTask(id: string, data: { title?: string; due_date?: string; done?: boolean }) {
    return request<import("@/types").PlanTask>("PATCH", `/api/v1/plans/tasks/${id}`, data)
  },

  removeTask(id: string) {
    return request<{ deleted: boolean }>("DELETE", `/api/v1/plans/tasks/${id}`)
  },
}

// ─── Achievements (成就) ────────────────────────────────

export const achievementsApi = {
  /** 成就墙：返回全部成就 + 本次新解锁（惰性判定，达标即解锁） */
  list() {
    return request<import("@/types").AchievementList>("GET", "/api/v1/achievements")
  },
}

// ─── Reports (学习报告) ─────────────────────────────────

export const reportsApi = {
  generate() {
    return request<{ report: import("@/types").LearningReport; saved_to_notes: boolean }>(
      "POST",
      "/api/v1/reports/generate"
    )
  },

  list() {
    return request<import("@/types").LearningReportList>("GET", "/api/v1/reports")
  },

  getLatest() {
    return request<import("@/types").LearningReport>("GET", "/api/v1/reports/latest")
  },

  get(reportId: string) {
    return request<import("@/types").LearningReport>("GET", `/api/v1/reports/${reportId}`)
  },
}

// ─── Training (针对训练) ────────────────────────────────

export const trainingApi = {
  startTargeted(data?: { report_id?: string; force_new?: boolean }) {
    return request<import("@/types").TargetedTrainingResult>(
      "POST",
      "/api/v1/training/targeted/start",
      data ?? {}
    )
  },

  getActiveSession(reportId: string) {
    return request<import("@/types").TargetedTrainingActiveSession | null>(
      "GET",
      `/api/v1/training/targeted/reports/${reportId}/active-session`
    )
  },

  resumeSession(sessionId: string) {
    return request<import("@/types").TargetedTrainingResult>(
      "GET",
      `/api/v1/training/targeted/sessions/${sessionId}`
    )
  },

  sendTutorMessage(agentSessionId: string, content: string, stream = false) {
    if (stream) {
      return fetch(`${getApiBase()}/api/v1/training/targeted/tutor/${agentSessionId}`, {
        method: "POST",
        credentials: "include",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ content, stream: true }),
      })
    }
    return request<{ role: string; content: string; agent_session_id: string }>(
      "POST",
      `/api/v1/training/targeted/tutor/${agentSessionId}`,
      { content, stream: false }
    )
  },

  async tutorStream(
    agentSessionId: string,
    content: string,
    onChunk?: (data: Record<string, unknown>) => void
  ): Promise<string> {
    return postSse(
      `/api/v1/training/targeted/tutor/${agentSessionId}`,
      { content, stream: true },
      onChunk
    )
  },
}

// ─── Companion (伴学对话，按书持久化) ───────────────────────

export interface CompanionMessage {
  role: string
  content: string
  created_at?: string
  citations?: Citation[]
}

export const companionApi = {
  /** 伴学 SSE 流式对话，自动附带当前页码/页内容 */
  async sendStream(options: {
    document_id: string
    content: string
    page_number?: number | null
    page_content?: string
    onChunk?: (data: Record<string, unknown>) => void
  }): Promise<string> {
    const { document_id, content, page_number, page_content, onChunk } = options
    return postSse(
      "/api/v1/companion/chat",
      {
        document_id,
        content,
        page_number: page_number ?? null,
        page_content: page_content ?? "",
      },
      onChunk
    )
  },

  /** 获取某本书的伴学对话历史 */
  getHistory(documentId: string) {
    return request<{ document_id: string; document_name: string; updated_at?: string; messages: CompanionMessage[] }>(
      "GET",
      `/api/v1/companion/sessions/${documentId}`
    )
  },
}

export type { Citation }

// ─── Notes (笔记 / tip) ─────────────────────────────────

export interface NoteItem {
  id: string
  title?: string | null
  content_md?: string | null
  collection_id?: string | null
  document_id?: string | null
  document_name?: string | null
  page_number?: number | null
  /** 用户给 tip 打的分类 tag，不是知识点 tag */
  tags?: string[]
  note_type: string
  /** 笔记文件夹（报告固定「学习报告」） */
  folder?: string | null
  /** 自动保存但尚未手动保存的草稿 */
  is_draft?: boolean
  /** 题目感想类 tip 附带的题目摘要（后端 _attach_question_brief 补） */
  question?: NoteQuestionBrief | null
  question_id?: string | null
  created_at?: string
  updated_at?: string
}

/** tip 里附带的题目摘要：上面显示题目，下面显示感想 */
export interface NoteQuestionBrief {
  id: string
  stem: string
  question_type?: string | null
  difficulty?: number | null
  answer?: string | null
}

export interface NoteFolder {
  name: string
  count: number
}

export interface NoteListResult {
  notes: NoteItem[]
  total: number
}

export const notesApi = {
  /** 保存一条伴学 tip 到后端笔记 */
  saveTip(data: {
    document_id?: string | null
    page_number?: number | null
    title: string
    content: string
    tags?: string[]
  }) {
    return request<NoteItem>("POST", "/api/v1/notes/tips", data)
  },

  /** 新建手写笔记 */
  create(data: {
    title?: string
    content_md?: string
    folder?: string | null
    document_id?: string | null
    page_number?: number | null
    tags?: string[]
    is_draft?: boolean
  }) {
    return request<NoteItem>("POST", "/api/v1/notes", data)
  },

  /** 更新手写笔记（仅 manual） */
  update(
    noteId: string,
    data: {
      title?: string
      content_md?: string
      folder?: string | null
      document_id?: string | null
      page_number?: number | null
      tags?: string[]
      is_draft?: boolean
    },
  ) {
    return request<NoteItem>("PATCH", `/api/v1/notes/${encodeURIComponent(noteId)}`, data)
  },

  remove(noteId: string) {
    return request<{ ok: boolean }>("DELETE", `/api/v1/notes/${encodeURIComponent(noteId)}`)
  },

  /** 列出笔记（可按文档 / 类型 / 文件夹过滤） */
  list(params?: { document_id?: string; note_type?: string; folder?: string; limit?: number }) {
    const qs = new URLSearchParams()
    if (params?.document_id) qs.set("document_id", params.document_id)
    if (params?.note_type) qs.set("note_type", params.note_type)
    if (params?.folder) qs.set("folder", params.folder)
    if (params?.limit != null) qs.set("limit", String(params.limit))
    const suffix = qs.toString() ? `?${qs.toString()}` : ""
    return request<NoteListResult>("GET", `/api/v1/notes${suffix}`)
  },

  listFolders() {
    return request<{ folders: NoteFolder[] }>("GET", "/api/v1/notes/folders")
  },

  /** 新建（可为空的）文件夹，之后可被选择 */
  createFolder(name: string) {
    return request<{ name: string }>("POST", "/api/v1/notes/folders", { name })
  },

  get(noteId: string) {
    return request<NoteItem>("GET", `/api/v1/notes/${encodeURIComponent(noteId)}`)
  },

  listTipTags() {
    return request<{ tags: string[] }>("GET", "/api/v1/notes/tip-tags")
  },

  /** 列出某本书的全部 tip（用于阅读页面板 / 卡片计数） */
  listTips(documentId: string) {
    return request<NoteListResult>("GET", `/api/v1/notes/tips/${documentId}`)
  },
}

// ─── 关卡式学习刷题 ────────────────────────────────────

export const studyPlanApi = {
  /** 为一章生成学习路径（后台编排，返回时 status 通常是 generating，靠轮询拿结果）
   *
   * `forceNew=true` 跳过「同章未通关就复用」的幂等（`create_or_get_plan`），一定新建一份：
   * 关卡页发现这份是兜底排的（规则版/只写关键点）时，用「重新排一次」走这条路。
   */
  create(documentId: string, chapterId: string, forceNew = false, kind: "basic" | "advanced" = "basic") {
    return request<import("@/types").ChapterStudyPlan>("POST", "/api/v1/study-plans", {
      document_id: documentId,
      chapter_id: chapterId,
      force_new: forceNew,
      kind,
    })
  },

  /** 该文档的全部学习路径；不传 documentId 时返回跨书汇总（学习首页用） */
  list(documentId?: string) {
    const suffix = documentId
      ? `?document_id=${encodeURIComponent(documentId)}`
      : ""
    return request<{ plans: import("@/features/study/types").StudyPlanListItem[] }>(
      "GET",
      `/api/v1/study-plans${suffix}`,
    )
  },

  get(planId: string) {
    return request<import("@/types").ChapterStudyPlan>(
      "GET",
      `/api/v1/study-plans/${encodeURIComponent(planId)}`,
    )
  },

  /** 点「我记住了」：本关开始做题，返回第一道题 */
  remembered(planId: string) {
    return request<import("@/types").ChapterStudyPlan>(
      "POST",
      `/api/v1/study-plans/${encodeURIComponent(planId)}/remembered`,
    )
  },

  /** 判题 + 重排：答对出队，答错插回本轮队列后面的随机位置 */
  answer(
    planId: string,
    data: {
      question_id: string
      user_answer?: string
      status?: "unknown"
      /** 点「我卡住了」时带的原因（concept/apply/careless/no_idea）；不带按 unknown 落库 */
      stuck_reason?: string
      time_spent_seconds?: number
      attachments?: string[]
    },
  ) {
    return request<import("@/types").StudyPlanAnswerResult>(
      "POST",
      `/api/v1/study-plans/${encodeURIComponent(planId)}/answer`,
      data,
    )
  },

  /** 重来本关：队列恢复成关卡原始顺序 */
  /** 这一章的学习记录：每关知识点 + 每道题的作答明细（耗时 / 次数 / 结果） */
  history(planId: string) {
    return request<StudyPlanHistory>(
      "GET",
      `/api/v1/study-plans/${encodeURIComponent(planId)}/history`,
    )
  },
  reset(planId: string) {
    return request<import("@/types").ChapterStudyPlan>(
      "POST",
      `/api/v1/study-plans/${encodeURIComponent(planId)}/reset`,
    )
  },

  /** 「我有疑惑」：点疑惑插入点（或自由提问），回答挂在该知识点下面 */
  ask(
    planId: string,
    data: { doubt_id?: string; question?: string; level_index?: number },
  ) {
    return request<
      import("@/types").ChapterStudyPlan & {
        doubt: { level_index: number; doubt_id: string } & import("@/types").StudyPlanDoubtEntry
      }
    >("POST", `/api/v1/study-plans/${encodeURIComponent(planId)}/ask`, data)
  },

  /**
   * 把 Tina 答完的一轮答疑回写进计划进度。
   * 学习页的答疑走 Tina（右侧面板），答完再写回来，知识点下面才留得住。
   */
  recordDoubt(
    planId: string,
    data: {
      level_index?: number
      doubt_id?: string
      question: string
      answer: string
    },
  ) {
    return request<
      { level_index: number; doubt_id: string } & import("@/types").StudyPlanDoubtEntry
    >("POST", `/api/v1/study-plans/${encodeURIComponent(planId)}/doubts`, data)
  },
}


export type StorageItem = {
  id: string
  name: string
  file_type?: string | null
  local_bytes: number
  cloud_bytes: number
  local_cached: boolean
  cloud_cached: boolean
  paused: boolean
  state: "local" | "cloud_only" | "synced" | "paused"
}

export const storageApi = {
  items() {
    return request<{ items: StorageItem[] }>("GET", "/api/v1/storage/items")
  },
  upload(docId: string) {
    return request<{ ok: boolean; item: StorageItem }>(
      "POST",
      `/api/v1/storage/items/${encodeURIComponent(docId)}/upload`,
    )
  },
  download(docId: string) {
    return request<{ ok: boolean; item: StorageItem }>(
      "POST",
      `/api/v1/storage/items/${encodeURIComponent(docId)}/download`,
    )
  },
  pause(docId: string, paused: boolean) {
    return request<{ ok: boolean; item: StorageItem }>(
      "POST",
      `/api/v1/storage/items/${encodeURIComponent(docId)}/pause`,
      { paused },
    )
  },
}
