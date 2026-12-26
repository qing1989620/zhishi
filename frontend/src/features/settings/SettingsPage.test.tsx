import { render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router-dom"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { SettingsPage } from "./SettingsPage"

const zhixuStatusMock = vi.fn()
const zhixuSyncStatusMock = vi.fn()
const zhixuSyncMock = vi.fn()
const pointsMock = vi.fn()
const getLlmMock = vi.fn()
const putLlmMock = vi.fn()
const toastSuccessMock = vi.fn()
const toastErrorMock = vi.fn()
const getProfileMock = vi.fn()
const putGoalMock = vi.fn()

vi.mock("@/components/layout/AppShell", () => ({
  AppShell: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
}))

vi.mock("@/context/AuthContext", () => ({
  useAuth: () => ({
    server: { checked: true, ok: true, message: "服务器运行正常" },
    setNickname: vi.fn(),
  }),
}))

vi.mock("sonner", () => ({
  toast: {
    success: (...args: unknown[]) => toastSuccessMock(...args),
    error: (...args: unknown[]) => toastErrorMock(...args),
  },
}))

vi.mock("@/lib/api", () => ({
  getStoredApiBase: () => "",
  profileApi: {
    get: () => getProfileMock(),
    put: () => Promise.resolve({}),
  },
  tasksApi: { putGoal: (...args: unknown[]) => putGoalMock(...args) },
  uploadsApi: {
    stats: () => Promise.resolve({ count: 0, bytes: 0 }),
    cleanup: () => Promise.resolve({ deleted: 0, freed_bytes: 0 }),
  },
  systemApi: {
    getPlugins: async () => ({ builtin: [], external: [] }),
    getLlm: () => getLlmMock(),
    putLlm: (...args: unknown[]) => putLlmMock(...args),
    getMineru: () => Promise.reject(new Error("未就绪")),
    putMineru: () => Promise.resolve({}),
    installMineru: () => Promise.resolve({ state: "idle", log: [] }),
    releaseMineru: () => Promise.resolve({}),
    mineruInstallStatus: () => Promise.resolve({ state: "idle", log: [] }),
  },
  authApi: {
    zhixuStatus: (...args: unknown[]) => zhixuStatusMock(...args),
    zhixuSyncStatus: (...args: unknown[]) => zhixuSyncStatusMock(...args),
    zhixuSync: (...args: unknown[]) => zhixuSyncMock(...args),
    points: () => pointsMock(),
    storage: () => Promise.resolve({ used_bytes: 0, limit_bytes: 1024 }),
  },
}))

function renderSettings() {
  return render(
    <MemoryRouter>
      <SettingsPage />
    </MemoryRouter>,
  )
}

describe("设置页 · 云端同步卡片", () => {
  beforeEach(() => {
    getProfileMock.mockReset().mockResolvedValue({ nickname: "Tina", role: "", goal: null })
    getLlmMock.mockReset().mockResolvedValue({ provider: "tina_env", env_path: "/tmp/tina.env" })
    putLlmMock.mockReset()
    pointsMock.mockReset().mockResolvedValue({ balance: 0, available: 0, frozen_amount: 0, display_balance: 0 })
    putGoalMock.mockReset().mockResolvedValue({})
    zhixuStatusMock.mockReset()
    zhixuSyncStatusMock.mockReset()
    zhixuSyncMock.mockReset()
    toastSuccessMock.mockReset()
    toastErrorMock.mockReset()
    zhixuStatusMock.mockResolvedValue({
      configured: true,
      base_url: "http://127.0.0.1:8765",
      logged_in: true,
      email: "me@example.com",
    })
    zhixuSyncStatusMock.mockResolvedValue({
      pending: 3,
      last_pull_at: "2026-01-02T08:00:00",
      last_push_at: "2026-01-02T09:30:00",
    })
    zhixuSyncMock.mockResolvedValue({
      push: { pushed: 3, failed: 0, pending: 0 },
      pull: { pulled: 5 },
    })
  })

  it("编辑目标文字时保留原考试期限和目标属性", async () => {
    const metadata = { valid_until: "2027-12-20", attributes: { target_score: 125 } }
    getProfileMock.mockResolvedValue({ nickname: "Tina", goal: { id: "goal-1", text: "旧目标", ...metadata } })
    const user = userEvent.setup()
    renderSettings()

    const goal = await screen.findByDisplayValue("旧目标")
    await user.clear(goal)
    await user.type(goal, "新目标")
    await user.click(screen.getByRole("button", { name: "保存信息" }))
    expect(putGoalMock).toHaveBeenCalledExactlyOnceWith({ text: "新目标", ...metadata })
  })

  it("显示云端账号、上次同步时间、待同步条数", async () => {
    renderSettings()
    expect(await screen.findByText("账号与云同步")).toBeInTheDocument()
    expect(await screen.findByText("me@example.com")).toBeInTheDocument()
    expect(await screen.findByText("2026-01-02 09:30")).toBeInTheDocument()
    expect(await screen.findByText("3 条等待上传")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: /立即同步/ })).toBeInTheDocument()
  })

  it("未登录云端账号时提示未连接（本地功能照常可用）", async () => {
    zhixuStatusMock.mockResolvedValue({
      configured: true,
      base_url: "http://127.0.0.1:8765",
      logged_in: false,
      email: null,
    })
    renderSettings()
    expect(await screen.findByText(/未登录云端账号/)).toBeInTheDocument()
    expect(screen.getByText("未连接")).toBeInTheDocument()
  })

  it.each([
    { available: 20, frozen: 80, description: "100 积分（可用 20 · 处理中冻结 80）" },
    { available: 100, frozen: 0, description: "100 积分（可用 100）" },
  ])("积分冻结额为 $frozen 时显示对应余额明细", async ({ available, frozen, description }) => {
    pointsMock.mockResolvedValue({ balance: 120, available, frozen_amount: frozen, display_balance: 100 })
    renderSettings()

    expect(await screen.findByText(description)).toBeInTheDocument()
  })

  it("未登录时提示获取短效网关 Key 的方式，网关分组没有保存按钮", async () => {
    zhixuStatusMock.mockResolvedValue({ configured: true, logged_in: false })
    const user = userEvent.setup()
    renderSettings()

    await user.click(await screen.findByRole("button", { name: "高级与开发者选项" }))
    const heading = screen.getByRole("heading", { name: "云端 LLM 网关" })
    const group = within(heading.closest("section")!)
    expect(group.getByText("需登录竹渐账号以获取云端短效网关 Key。")).toBeInTheDocument()
    expect(group.queryByRole("button", { name: "保存" })).toBeNull()
    expect(group.queryByText(/tina\.env/)).toBeNull()
  })

  it("display_balance 缺失时不会把 available 伪装成总额，且仍展示可用与冻结", async () => {
    pointsMock.mockResolvedValue({
      balance: 150,
      available: 0,
      frozen_amount: 100,
      display_balance: null,
      currency: "POINT",
    })
    renderSettings()
    expect(await screen.findByText("—（可用 0 · 处理中冻结 100）")).toBeInTheDocument()
  })

  it("网关状态读取失败时明确提示读取失败，展开高级选项会重新拉取", async () => {
    getLlmMock
      .mockRejectedValueOnce(new Error("timeout"))
      .mockResolvedValueOnce({ provider: "gateway", model_name: "deepseek-flash" })
    const user = userEvent.setup()
    renderSettings()

    await waitFor(() => expect(getLlmMock).toHaveBeenCalledTimes(1))
    await user.click(await screen.findByRole("button", { name: "高级与开发者选项" }))
    await waitFor(() => expect(getLlmMock).toHaveBeenCalledTimes(2))
    expect(await screen.findByText("deepseek-flash")).toBeInTheDocument()
  })

  it("网关就绪时显示云端模型名和短效 Key 自动续期", async () => {
    getLlmMock.mockResolvedValue({ provider: "gateway", model_name: "deepseek-flash" })
    const user = userEvent.setup()
    renderSettings()

    await user.click(await screen.findByRole("button", { name: "高级与开发者选项" }))
    expect(await screen.findByText("deepseek-flash")).toBeInTheDocument()
    expect(screen.getByText(/短效 Key 由客户端自动续期/)).toBeInTheDocument()
  })

  it("点「立即同步」→ 调 /sync/run → toast 结果", async () => {
    const user = userEvent.setup()
    renderSettings()
    await user.click(await screen.findByRole("button", { name: /立即同步/ }))

    await waitFor(() => expect(zhixuSyncMock).toHaveBeenCalledTimes(1))
    expect(toastSuccessMock).toHaveBeenCalledWith("同步完成：上传 3 条，拉取 5 条")
    // 同步后会刷新一次状态
    await waitFor(() => expect(zhixuSyncStatusMock).toHaveBeenCalledTimes(2))
  })

  it("同步有失败条数时用错误 toast 提醒（不假装成功）", async () => {
    const user = userEvent.setup()
    zhixuSyncMock.mockResolvedValue({
      push: { pushed: 1, failed: 2, pending: 2 },
      pull: { pulled: 4, failed: 1 },
    })
    renderSettings()
    await user.click(await screen.findByRole("button", { name: /立即同步/ }))
    await waitFor(() =>
      expect(toastErrorMock).toHaveBeenCalledWith("同步完成，但有 3 条没传上去，稍后会自动重试"),
    )
    expect(toastSuccessMock).not.toHaveBeenCalled()
  })

  it("同步接口报错时 toast 报错，按钮恢复可点", async () => {
    const user = userEvent.setup()
    zhixuSyncMock.mockRejectedValue(new Error("云端连不上"))
    renderSettings()
    await user.click(await screen.findByRole("button", { name: /立即同步/ }))
    await waitFor(() => expect(toastErrorMock).toHaveBeenCalledWith("云端连不上"))
    expect(screen.getByRole("button", { name: /立即同步/ })).toBeEnabled()
  })

  it("后端没有同步接口时卡片降级显示，不炸页面", async () => {
    zhixuStatusMock.mockRejectedValue(new Error("404"))
    zhixuSyncStatusMock.mockRejectedValue(new Error("404"))
    renderSettings()
    expect(await screen.findByText("账号与云同步")).toBeInTheDocument()
    expect(await screen.findByText("后端暂不支持云端账号")).toBeInTheDocument()
    expect(await screen.findByText("同步状态不可用")).toBeInTheDocument()
  })

  it("展示四个日常分区，并按需展开高级工具", async () => {
    const user = userEvent.setup()
    renderSettings()
    expect(await screen.findByRole("heading", { name: "外观与阅读" })).toBeInTheDocument()
    for (const name of ["常规与学习", "账号与云同步", "服务与空间"]) {
      expect(screen.getByRole("heading", { name })).toBeInTheDocument()
    }
    expect(screen.getByText("Tina 服务运行正常")).toBeInTheDocument()
    expect(screen.queryByText("插件与扩展管理")).toBeNull()
    expect(screen.queryByRole("heading", { name: "云端 LLM 网关" })).toBeNull()
    await user.click(screen.getByRole("button", { name: "高级与开发者选项" }))
    for (const name of ["云端 LLM 网关", "MinerU 备用识别引擎", "本地与云端服务地址"]) {
      expect(screen.getByRole("heading", { name })).toBeInTheDocument()
    }
    expect(screen.getByRole("button", { name: /Tina 工作规则/ })).toBeInTheDocument()
    expect(await screen.findByText(/OCR 不扣积分，单文件上限 200MB.*30MB \/ 50 页.*每日页数上限以云端网关配额为准/)).toBeInTheDocument()

    const lightBtn = screen.getByRole("button", { name: "浅色" })
    expect(lightBtn.parentElement?.className).toContain("self-start")
    expect(lightBtn.parentElement?.className).toContain("w-fit")
  })
})

const LLM_MODELS = [
  {
    id: "zhipu:glm-5.3-flash",
    provider_id: "zhipu",
    provider_name: "智谱 BigModel",
    model_id: "glm-5.3-flash",
    label: "GLM-5.3-Flash",
    base_url: "https://open.bigmodel.cn/api/paas/v4",
    context_window: 1000000,
    pricing: { currency: "CNY", input: 0.8, output: 2.8, note: "限时 5 折约 0.4 / 1.4 元" },
    tags: ["首选"],
    recommended: true,
  },
  {
    id: "qwen:qwen3.8-flash",
    provider_id: "qwen",
    provider_name: "阿里云百炼",
    model_id: "qwen3.8-flash",
    label: "Qwen3.8-Flash",
    base_url: "https://dashscope.aliyuncs.com/compatible-mode/v1",
    context_window: 1000000,
    pricing: { currency: "CNY", input: 0.96, output: 3.24, note: "活动价约 0.8 / 2.7 元" },
    tags: [],
    recommended: false,
  },
  {
    id: "deepseek:deepseek-flash",
    provider_id: "deepseek",
    provider_name: "DeepSeek 官方",
    model_id: "deepseek-flash",
    label: "DeepSeek-Flash（基准）",
    base_url: "https://api.deepseek.com/v1",
    context_window: 1000000,
    pricing: { currency: "CNY", input: 1, output: 4, note: "空闲价" },
    tags: ["基准"],
    recommended: false,
  },
]

const GATEWAY_LLM = {
  provider: "gateway",
  mode: "gateway",
  provider_id: "gateway",
  provider_name: "竹渐云端网关",
  model_name: "deepseek-flash",
  base_url: "https://gw.zhixu.test/v1",
  api_key: "sk-zhixu****1234",
  api_key_set: true,
  gateway_ready: true,
  env_path: "/tmp/tina.env",
  models: LLM_MODELS,
}

const DIRECT_LLM = {
  ...GATEWAY_LLM,
  provider: "direct",
  mode: "direct",
  provider_id: "zhipu",
  provider_name: "智谱 BigModel",
  model_name: "glm-5.3-flash",
  base_url: "https://open.bigmodel.cn/api/paas/v4",
  api_key: "sk-z****1234",
  api_key_set: true,
  direct_ready: true,
}

describe("设置页 · 内置模型切换", () => {
  beforeEach(() => {
    getProfileMock.mockReset().mockResolvedValue({ nickname: "Tina", role: "", goal: null })
    pointsMock.mockReset().mockResolvedValue({ balance: 0, available: 0, frozen_amount: 0, display_balance: 0 })
    putGoalMock.mockReset().mockResolvedValue({})
    zhixuStatusMock.mockReset().mockResolvedValue({
      configured: true,
      base_url: "http://127.0.0.1:8765",
      logged_in: true,
      email: "me@example.com",
    })
    zhixuSyncStatusMock.mockReset().mockResolvedValue({ pending: 0, last_pull_at: null, last_push_at: null })
    zhixuSyncMock.mockReset()
    toastSuccessMock.mockReset()
    toastErrorMock.mockReset()
    getLlmMock.mockReset()
    putLlmMock.mockReset()
  })

  it("默认网关模式下可切换为直连模型并保存", async () => {
    getLlmMock.mockResolvedValue(GATEWAY_LLM)
    putLlmMock.mockResolvedValue({
      ...GATEWAY_LLM,
      provider: "direct",
      mode: "direct",
      provider_id: "qwen",
      provider_name: "阿里云百炼",
      model_name: "qwen3.8-flash",
      base_url: "https://dashscope.aliyuncs.com/compatible-mode/v1",
      api_key: "sk-q****1234",
      api_key_set: true,
      direct_ready: true,
    })
    const user = userEvent.setup()
    renderSettings()
    await user.click(await screen.findByRole("button", { name: "高级与开发者选项" }))
    expect(await screen.findByText("deepseek-flash")).toBeInTheDocument()

    await user.click(screen.getByRole("button", { name: "直连模型 API" }))
    const select = await screen.findByLabelText("选择模型")
    expect(select).toHaveValue("deepseek:deepseek-flash")
    await user.selectOptions(select, "qwen:qwen3.8-flash")
    expect(await screen.findByText(/参考价：输入 ¥0.96 \/ 输出 ¥3.24/)).toBeInTheDocument()
    expect(screen.getByText(/dashscope\.aliyuncs\.com\/compatible-mode\/v1/)).toBeInTheDocument()

    await user.type(screen.getByLabelText("模型 API Key"), "sk-qwen-test-1234")
    await user.click(screen.getByRole("button", { name: "保存并切换" }))

    await waitFor(() =>
      expect(putLlmMock).toHaveBeenCalledWith({
        mode: "direct",
        provider_id: "qwen",
        model_id: "qwen3.8-flash",
        api_key: "sk-qwen-test-1234",
      }),
    )
    expect(toastSuccessMock).toHaveBeenCalledWith("已切换到 阿里云百炼 · Qwen3.8-Flash")
    expect(await screen.findByText(/当前使用直连模型/)).toBeInTheDocument()
  })

  it("直连切换供应商必须重新填写 API Key", async () => {
    getLlmMock.mockResolvedValue(DIRECT_LLM)
    const user = userEvent.setup()
    renderSettings()
    await user.click(await screen.findByRole("button", { name: "高级与开发者选项" }))
    expect(await screen.findByText(/当前使用直连模型/)).toBeInTheDocument()

    const select = await screen.findByLabelText("选择模型")
    expect(select).toHaveValue("zhipu:glm-5.3-flash")
    await user.selectOptions(select, "qwen:qwen3.8-flash")
    await user.click(screen.getByRole("button", { name: "保存并切换" }))

    await waitFor(() => expect(toastErrorMock).toHaveBeenCalledWith("请填写该模型的 API Key"))
    expect(putLlmMock).not.toHaveBeenCalled()

    putLlmMock.mockResolvedValue({
      ...DIRECT_LLM,
      provider_id: "qwen",
      provider_name: "阿里云百炼",
      model_name: "qwen3.8-flash",
      base_url: "https://dashscope.aliyuncs.com/compatible-mode/v1",
    })
    await user.type(screen.getByLabelText("模型 API Key"), "sk-qwen-new-1234")
    await user.click(screen.getByRole("button", { name: "保存并切换" }))
    await waitFor(() =>
      expect(putLlmMock).toHaveBeenCalledWith({
        mode: "direct",
        provider_id: "qwen",
        model_id: "qwen3.8-flash",
        api_key: "sk-qwen-new-1234",
      }),
    )
  })

  it("直连模式可切回云端网关", async () => {
    getLlmMock.mockResolvedValue(DIRECT_LLM)
    putLlmMock.mockResolvedValue({
      ...GATEWAY_LLM,
      provider: "gateway",
      mode: "gateway",
    })
    const user = userEvent.setup()
    renderSettings()
    await user.click(await screen.findByRole("button", { name: "高级与开发者选项" }))
    expect(await screen.findByText(/当前使用直连模型/)).toBeInTheDocument()

    await user.click(screen.getByRole("button", { name: "竹渐云端网关" }))
    await user.click(screen.getByRole("button", { name: "保存并切回云端网关" }))
    await waitFor(() => expect(putLlmMock).toHaveBeenCalledWith({ mode: "gateway" }))
    expect(toastSuccessMock).toHaveBeenCalledWith("已切换为竹渐云端网关")
    expect(await screen.findByText("deepseek-flash")).toBeInTheDocument()
  })

  it("保存直连模型失败时 toast 报错并保留原配置", async () => {
    getLlmMock.mockResolvedValue(DIRECT_LLM)
    putLlmMock.mockRejectedValue(new Error("写入 tina.env 失败"))
    const user = userEvent.setup()
    renderSettings()
    await user.click(await screen.findByRole("button", { name: "高级与开发者选项" }))
    await screen.findByLabelText("选择模型")
    await user.click(screen.getByRole("button", { name: "保存并切换" }))
    await waitFor(() => expect(toastErrorMock).toHaveBeenCalledWith("写入 tina.env 失败"))
    expect(screen.getByText(/当前使用直连模型/)).toBeInTheDocument()
  })
})
