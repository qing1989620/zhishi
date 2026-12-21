import { render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { RegisterPage } from "./RegisterPage"

/**
 * 注册页（云端账号：邮箱或手机号）。
 *  - 先填表，点「注册」后才弹出唯一一次人机验证；
 *  - 统一按后端注册策略选择本地选图或云端人机校验，处理策略失败/变化；
 *  - 注册成功用一次性 login_ticket 自动登录，不再做第二次人机验证。
 */
const sendCodeMock = vi.fn()
const registerMock = vi.fn()
const zhixuLoginMock = vi.fn()
const refreshAuthMock = vi.fn()
const captchaMock = vi.fn()
const policyMock = vi.fn()
const registerCaptchaMock = vi.fn()

vi.mock("@/lib/api", () => ({
  isServerConfigured: () => true,
  authApi: {
    zhixuSendCode: (...args: unknown[]) => sendCodeMock(...args),
    zhixuRegister: (...args: unknown[]) => registerMock(...args),
    zhixuLogin: (...args: unknown[]) => zhixuLoginMock(...args),
    captcha: (...args: unknown[]) => captchaMock(...args),
    zhixuRegisterPolicy: (...args: unknown[]) => policyMock(...args),
    zhixuRegisterCaptcha: (...args: unknown[]) => registerCaptchaMock(...args),
  },
}))

vi.mock("@/context/AuthContext", () => ({
  useAuth: () => ({
    authPhase: "need_login",
    refreshAuth: refreshAuthMock,
  }),
}))

vi.mock("sonner", () => ({
  toast: { success: vi.fn(), error: vi.fn() },
}))

const LOCAL_POLICY = {
  captcha_provider: "none",
  captcha: null,
  local_captcha_required: true,
  email_verification_required: true,
}

const CLOUD_IMAGE_POLICY = {
  captcha_provider: "image",
  captcha: { enabled: true, provider: "image" },
  local_captcha_required: false,
  email_verification_required: true,
}

function renderRegister() {
  return render(
    <MemoryRouter initialEntries={["/register"]}>
      <Routes>
        <Route path="/register" element={<RegisterPage />} />
        <Route path="/login" element={<div>登录页</div>} />
        <Route path="/" element={<div>首页</div>} />
      </Routes>
    </MemoryRouter>,
  )
}

/** 填完表单字段 + 勾选成年确认（人机验证在点「注册」后弹出） */
async function fillForm(opts: {
  email?: string
  code?: string
  password?: string
  confirm?: string
  adult?: boolean
}) {
  const user = userEvent.setup()
  await user.type(screen.getByPlaceholderText("邮箱或手机号"), opts.email ?? "a@b.com")
  await user.type(screen.getByPlaceholderText("验证码"), opts.code ?? "123456")
  await user.type(screen.getByPlaceholderText("密码"), opts.password ?? "secret123")
  await user.type(screen.getByPlaceholderText("确认密码"), opts.confirm ?? "secret123")
  if (opts.adult !== false) {
    await user.click(screen.getByRole("checkbox", { name: /18 周岁/ }))
  }
  return user
}

/** 弹层内完成一次本地选图人机验证并确认（勾选前两张，答案 "0,1"） */
async function confirmHumanCaptcha(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole("button", { name: "图片 1" }))
  await user.click(screen.getByRole("button", { name: "图片 2" }))
  await user.click(screen.getByRole("button", { name: "验证并注册" }))
}

describe("注册页（云端账号）", () => {
  beforeEach(() => {
    sendCodeMock.mockReset()
    registerMock.mockReset()
    zhixuLoginMock.mockReset()
    refreshAuthMock.mockReset()
    captchaMock.mockReset()
    policyMock.mockReset()
    registerCaptchaMock.mockReset()
    policyMock.mockResolvedValue(LOCAL_POLICY)
    captchaMock.mockResolvedValue({
      captcha_id: "cap-register",
      challenge_type: "image_select",
      prompt: "请选择所有包含「公交车」的图片",
      target: "公交车",
      tiles: Array.from({ length: 9 }, (_, index) => ({
        index,
        image_data_url: "data:image/svg+xml;base64,PHN2Zy8+",
      })),
      rows: 3,
      columns: 3,
      expires_in: 300,
    })
    registerCaptchaMock.mockResolvedValue({
      captcha_id: "cloud-cap",
      image_data_url: "data:image/png;base64,AA==",
      expires_in: 300,
    })
    sendCodeMock.mockResolvedValue({ ok: true })
    registerMock.mockResolvedValue({ ok: true, email: "a@b.com", login_ticket: "login-ticket-1" })
    zhixuLoginMock.mockResolvedValue({ ok: true })
    refreshAuthMock.mockResolvedValue("authed")
  })

  it("手机号注册：可发短信验证码，并以手机号提交注册和自动登录", async () => {
    const user = userEvent.setup()
    renderRegister()
    await fillForm({ email: "13800138000" })
    await user.click(screen.getByRole("button", { name: "发送验证码" }))
    await waitFor(() => expect(sendCodeMock).toHaveBeenCalledWith({ email: "13800138000" }))
    expect(await screen.findByText("验证码已发送，请查收短信")).toBeInTheDocument()

    await user.click(screen.getByRole("button", { name: "注册" }))
    await confirmHumanCaptcha(user)
    await waitFor(() =>
      expect(registerMock).toHaveBeenCalledWith(
        expect.objectContaining({ email: "13800138000", verification_code: "123456" }),
      ),
    )
    await waitFor(() =>
      expect(zhixuLoginMock).toHaveBeenCalledWith(
        expect.objectContaining({ username: "13800138000" }),
      ),
    )
  })

  it("纯数字但不是 11 位手机号：提示位数，不发验证码", async () => {
    const user = userEvent.setup()
    renderRegister()
    await user.type(screen.getByPlaceholderText("邮箱或手机号"), "1380013")
    await user.click(screen.getByRole("button", { name: "发送验证码" }))
    expect(await screen.findByText("请输入 11 位手机号")).toBeInTheDocument()
    expect(sendCodeMock).not.toHaveBeenCalled()
  })

  it("邮箱 / 验证码 / 密码 / 确认密码都在，复用双栏品牌插画且品牌统一为竹渐", () => {
    renderRegister()
    expect(screen.getByPlaceholderText("邮箱或手机号")).toBeInTheDocument()
    expect(screen.getByPlaceholderText("验证码")).toBeInTheDocument()
    expect(screen.getByPlaceholderText("密码")).toBeInTheDocument()
    expect(screen.getByPlaceholderText("确认密码")).toBeInTheDocument()
    expect(screen.getByRole("link", { name: "登录" })).toHaveAttribute("href", "/login")
    expect(screen.getByTestId("login-brand-bg")).toBeInTheDocument()
    expect(screen.getByTestId("login-brand-bg-scrim")).toBeInTheDocument()
    expect(screen.queryByText(/知拾/)).toBeNull()
    expect(screen.queryByRole("link", { name: /官网/ })).toBeNull()
    expect(screen.queryByText(/ICP|备案/)).toBeNull()
  })

  it("移动端输入框 ≥16px 高 48px，账号不自动大写", () => {
    renderRegister()
    const email = screen.getByPlaceholderText("邮箱或手机号")
    expect(email.className).toContain("text-[16px]")
    expect(email.className).toContain("h-12")
    expect(email.getAttribute("autocapitalize")).toBe("none")
    expect(email.getAttribute("autocomplete")).toBe("username")
  })

  it("点「发送验证码」→ 调接口 → 按钮进入 60 秒倒计时且不可再点", async () => {
    const user = userEvent.setup()
    renderRegister()
    await user.type(screen.getByPlaceholderText("邮箱或手机号"), "a@b.com")
    await user.click(screen.getByRole("button", { name: "发送验证码" }))

    await waitFor(() => expect(sendCodeMock).toHaveBeenCalledWith({ email: "a@b.com" }))
    const button = await screen.findByRole("button", { name: /60 秒后重发/ })
    expect(button).toBeDisabled()
    await user.click(button)
    expect(sendCodeMock).toHaveBeenCalledTimes(1)
  })

  it("邮箱格式不对时不发验证码", async () => {
    const user = userEvent.setup()
    renderRegister()
    await user.type(screen.getByPlaceholderText("邮箱或手机号"), "nope")
    await user.click(screen.getByRole("button", { name: "发送验证码" }))
    expect(await screen.findByText("请输入完整的邮箱地址或 11 位手机号")).toBeInTheDocument()
    expect(sendCodeMock).not.toHaveBeenCalled()
  })

  it("两次密码不一致：就地报错，不弹人机验证也不发注册请求", async () => {
    renderRegister()
    const user = await fillForm({ password: "secret123", confirm: "secret124" })
    await user.click(screen.getByRole("button", { name: "注册" }))
    expect(await screen.findByText("两次输入的密码不一致")).toBeInTheDocument()
    expect(screen.queryByRole("dialog")).toBeNull()
    expect(registerMock).not.toHaveBeenCalled()
  })

  it("打开注册页不提前出现人机验证", async () => {
    renderRegister()
    await waitFor(() => expect(policyMock).toHaveBeenCalled())
    expect(screen.queryByRole("group", { name: "选图人机验证" })).toBeNull()
    expect(screen.queryByRole("button", { name: "图片 1" })).toBeNull()
    expect(captchaMock).not.toHaveBeenCalled()
    expect(registerCaptchaMock).not.toHaveBeenCalled()
  })

  it("表单填完后点注册才弹出选图验证，且只出现一组九宫格", async () => {
    renderRegister()
    await waitFor(() => expect(policyMock).toHaveBeenCalled())
    const user = await fillForm({})
    expect(screen.queryByRole("group", { name: "选图人机验证" })).toBeNull()

    await user.click(screen.getByRole("button", { name: "注册" }))
    const dialog = await screen.findByRole("dialog", { name: "注册安全验证" })
    expect(dialog).toBeInTheDocument()
    await user.click(await screen.findByRole("button", { name: "图片 1" }))
    expect(screen.getAllByRole("button", { name: /^图片 \d+$/ })).toHaveLength(9)
    expect(screen.getByText("请选择所有包含「公交车」的图片")).toBeInTheDocument()
    expect(captchaMock).toHaveBeenCalledTimes(1)
    expect(registerMock).not.toHaveBeenCalled()
  })

  it("注册成功 → 用一次性 login_ticket 自动登录 → 回首页", async () => {
    renderRegister()
    await waitFor(() => expect(policyMock).toHaveBeenCalled())
    const user = await fillForm({})
    await user.click(screen.getByRole("button", { name: "注册" }))
    await confirmHumanCaptcha(user)

    await waitFor(() =>
      expect(registerMock).toHaveBeenCalledWith({
        email: "a@b.com",
        password: "secret123",
        verification_code: "123456",
        confirmed_adult: true,
        agreed_terms: true,
        agreed_privacy: true,
        human_captcha_id: "cap-register",
        human_captcha_answer: "0,1",
      }),
    )
    expect(zhixuLoginMock).toHaveBeenCalledWith({
      username: "a@b.com",
      password: "secret123",
      login_ticket: "login-ticket-1",
    })
    expect(refreshAuthMock).toHaveBeenCalled()
    expect(await screen.findByText("首页")).toBeInTheDocument()
  })

  it("云端 register-policy 启用图形码时：弹层只显示云端这一张，不再叠加本地图形码", async () => {
    policyMock.mockResolvedValue(CLOUD_IMAGE_POLICY)
    renderRegister()
    await waitFor(() => expect(policyMock).toHaveBeenCalled())
    const user = await fillForm({})
    await user.click(screen.getByRole("button", { name: "注册" }))

    await screen.findByRole("dialog", { name: "注册安全验证" })
    await waitFor(() => expect(screen.getAllByAltText("图形验证码")).toHaveLength(1))
    expect(screen.queryByRole("group", { name: "选图人机验证" })).toBeNull()
    expect(screen.queryByRole("button", { name: "图片 1" })).toBeNull()
    expect(captchaMock).not.toHaveBeenCalled()

    await user.type(screen.getByPlaceholderText("图中字符（不区分大小写）"), "abcd")
    await user.click(screen.getByRole("button", { name: "验证并注册" }))

    await waitFor(() => expect(registerMock).toHaveBeenCalled())
    const payload = registerMock.mock.calls[0][0]
    expect(payload).toMatchObject({
      email: "a@b.com",
      captcha_id: "cloud-cap",
      captcha_answer: "abcd",
    })
    expect(payload).not.toHaveProperty("human_captcha_id")
  })

  it("策略请求失败：回退本地选图验证，仍能完成注册", async () => {
    policyMock.mockRejectedValue(new Error("策略服务不可用"))
    renderRegister()
    await waitFor(() => expect(policyMock).toHaveBeenCalled())
    const user = await fillForm({})
    await user.click(screen.getByRole("button", { name: "注册" }))

    await screen.findByRole("dialog", { name: "注册安全验证" })
    await screen.findByRole("button", { name: "图片 1" })
    expect(screen.getByText(/没能读取注册策略/)).toBeInTheDocument()
    await confirmHumanCaptcha(user)

    await waitFor(() =>
      expect(registerMock).toHaveBeenCalledWith(
        expect.objectContaining({
          email: "a@b.com",
          human_captcha_id: "cap-register",
          human_captcha_answer: "0,1",
        }),
      ),
    )
  })

  it("策略在提交前发生变化：提交时重新拉取最新策略并改用云端图形码", async () => {
    policyMock.mockResolvedValueOnce(LOCAL_POLICY).mockResolvedValueOnce(CLOUD_IMAGE_POLICY)
    renderRegister()
    await waitFor(() => expect(policyMock).toHaveBeenCalledTimes(1))
    const user = await fillForm({})
    await user.click(screen.getByRole("button", { name: "注册" }))

    await screen.findByRole("dialog", { name: "注册安全验证" })
    const cloudInput = await screen.findByPlaceholderText("图中字符（不区分大小写）")
    expect(screen.queryByRole("group", { name: "选图人机验证" })).toBeNull()
    expect(captchaMock).not.toHaveBeenCalled()
    await user.type(cloudInput, "abcd")
    await user.click(screen.getByRole("button", { name: "验证并注册" }))

    await waitFor(() =>
      expect(registerMock).toHaveBeenCalledWith(
        expect.objectContaining({
          captcha_id: "cloud-cap",
          captcha_answer: "abcd",
        }),
      ),
    )
    const payload = registerMock.mock.calls[0][0]
    expect(payload).not.toHaveProperty("human_captcha_id")
  })

  it("注册失败后策略发生变化：弹层内自动切换到新的验证方式", async () => {
    policyMock
      .mockResolvedValueOnce(CLOUD_IMAGE_POLICY)
      .mockResolvedValueOnce(CLOUD_IMAGE_POLICY)
      .mockResolvedValue(LOCAL_POLICY)
    registerMock.mockRejectedValueOnce(new Error("验证码错误"))
    renderRegister()
    await waitFor(() => expect(policyMock).toHaveBeenCalledTimes(1))
    const user = await fillForm({})
    await user.click(screen.getByRole("button", { name: "注册" }))

    await screen.findByRole("dialog", { name: "注册安全验证" })
    await user.type(await screen.findByPlaceholderText("图中字符（不区分大小写）"), "abcd")
    await user.click(screen.getByRole("button", { name: "验证并注册" }))

    expect(await screen.findByText("验证码错误")).toBeInTheDocument()
    // 失败后重新拉策略：从云端图形码切到本地选图
    expect(await screen.findByRole("button", { name: "图片 1" })).toBeInTheDocument()
    expect(screen.getByRole("dialog", { name: "注册安全验证" })).toBeInTheDocument()
    expect(zhixuLoginMock).not.toHaveBeenCalled()
  })

  it("没勾「已满 18 周岁」：就地报错，不弹人机验证不发注册请求", async () => {
    renderRegister()
    const user = await fillForm({ adult: false })
    await user.click(screen.getByRole("button", { name: "注册" }))

    expect(await screen.findByText("请先确认已年满 18 周岁")).toBeInTheDocument()
    expect(screen.queryByRole("dialog")).toBeNull()
    expect(registerMock).not.toHaveBeenCalled()
  })

  it("注册成功但自动登录失败：不提示「注册失败」，退回登录页", async () => {
    zhixuLoginMock.mockRejectedValue(new Error("服务器忙"))
    renderRegister()
    await waitFor(() => expect(policyMock).toHaveBeenCalled())
    const user = await fillForm({})
    await user.click(screen.getByRole("button", { name: "注册" }))
    await confirmHumanCaptcha(user)
    expect(await screen.findByText("登录页")).toBeInTheDocument()
  })

  it("注册失败：错误在弹层显示，不跳转、不自动登录", async () => {
    registerMock.mockRejectedValue(new Error("验证码错误或已过期"))
    renderRegister()
    await waitFor(() => expect(policyMock).toHaveBeenCalled())
    const user = await fillForm({})
    await user.click(screen.getByRole("button", { name: "注册" }))
    await confirmHumanCaptcha(user)

    expect(await screen.findByText("验证码错误或已过期")).toBeInTheDocument()
    expect(screen.getByRole("dialog", { name: "注册安全验证" })).toBeInTheDocument()
    expect(zhixuLoginMock).not.toHaveBeenCalled()
    expect(screen.queryByText("首页")).not.toBeInTheDocument()
  })

  it("注册弹层 Escape 关闭后焦点回到注册按钮，已填表单保留", async () => {
    renderRegister()
    await waitFor(() => expect(policyMock).toHaveBeenCalled())
    const user = await fillForm({})
    const registerButton = screen.getByRole("button", { name: "注册" })
    await user.click(registerButton)
    const dialog = await screen.findByRole("dialog", { name: "注册安全验证" })
    expect(dialog.contains(document.activeElement)).toBe(true)
    await screen.findByRole("button", { name: "图片 1" })

    await user.keyboard("{Escape}")
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull())
    await waitFor(() => expect(registerButton).toHaveFocus())
    expect(screen.getByPlaceholderText("邮箱或手机号")).toHaveValue("a@b.com")
    expect(screen.getByPlaceholderText("验证码")).toHaveValue("123456")
    expect(registerMock).not.toHaveBeenCalled()
  })
})
