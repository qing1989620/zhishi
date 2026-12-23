import { render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { LoginPage } from "./LoginPage"

/**
 * 登录页（移动端 / 云端账号：邮箱或手机号 + 密码）。
 * 人机验证为填表后弹出的选图九宫格，不在首屏提前出现。
 */
const refreshAuthMock = vi.fn()
const zhixuStatusMock = vi.fn()
const zhixuLoginMock = vi.fn()
const captchaMock = vi.fn()

vi.mock("@/lib/api", () => ({
  isServerConfigured: () => true,
  authApi: {
    zhixuStatus: (...args: unknown[]) => zhixuStatusMock(...args),
    zhixuLogin: (...args: unknown[]) => zhixuLoginMock(...args),
    captcha: (...args: unknown[]) => captchaMock(...args),
  },
}))

vi.mock("@/context/AuthContext", () => ({
  useAuth: () => ({
    authPhase: "need_login",
    refreshAuth: refreshAuthMock,
  }),
}))

const LOGIN_CAPTCHA = {
  captcha_id: "cap-login",
  challenge_type: "image_select",
  prompt: "请选择所有包含「自行车」的图片",
  target: "自行车",
  tiles: Array.from({ length: 9 }, (_, index) => ({
    index,
    image_data_url: "data:image/svg+xml;base64,PHN2Zy8+",
  })),
  rows: 3,
  columns: 3,
  expires_in: 300,
}

function renderLogin() {
  return render(
    <MemoryRouter initialEntries={["/login"]}>
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route path="/register" element={<div>注册页</div>} />
        <Route path="/" element={<div>首页</div>} />
      </Routes>
    </MemoryRouter>,
  )
}

async function openLoginDialog(opts: { account?: string; password?: string } = {}) {
  const user = userEvent.setup()
  await user.type(screen.getByPlaceholderText("邮箱或手机号"), opts.account ?? "a@b.com")
  await user.type(screen.getByPlaceholderText("密码"), opts.password ?? "test1234")
  const loginButton = screen.getByRole("button", { name: "登录" })
  await user.click(loginButton)
  const dialog = await screen.findByRole("dialog", { name: "登录安全验证" })
  return { user, loginButton, dialog }
}

async function selectLoginTile(user: ReturnType<typeof userEvent.setup>, name = "图片 1") {
  await user.click(await screen.findByRole("button", { name }))
}

describe("登录页（移动端 / 云端账号）", () => {
  beforeEach(() => {
    refreshAuthMock.mockReset()
    zhixuStatusMock.mockReset()
    zhixuLoginMock.mockReset()
    captchaMock.mockReset()
    captchaMock.mockResolvedValue(LOGIN_CAPTCHA)
    zhixuStatusMock.mockResolvedValue({
      configured: true,
      base_url: "http://127.0.0.1:8765",
      logged_in: false,
      email: null,
    })
    refreshAuthMock.mockResolvedValue("authed")
  })

  it("输入框字号 ≥ 16px：否则 iOS 聚焦时会自动放大整页", () => {
    renderLogin()
    for (const el of [screen.getByPlaceholderText("邮箱或手机号"), screen.getByPlaceholderText("密码")]) {
      expect(el.className).toMatch(/text-\[16px\]|text-base/)
    }
  })

  it("输入框在手机上是 48px 高（手指点得动）", () => {
    renderLogin()
    expect(screen.getByPlaceholderText("邮箱或手机号").className).toMatch(/h-12/)
    expect(screen.getByPlaceholderText("密码").className).toMatch(/h-12/)
  })

  it("账号不自动大写 / 不自动纠错；用对自动填充与回车键", () => {
    renderLogin()
    const account = screen.getByPlaceholderText("邮箱或手机号")
    expect(account).toHaveAttribute("autocapitalize", "none")
    expect(account).toHaveAttribute("autocorrect", "off")
    expect(account).toHaveAttribute("spellcheck", "false")
    expect(account).toHaveAttribute("autocomplete", "username")
    expect(account).toHaveAttribute("enterkeyhint", "next")

    const password = screen.getByPlaceholderText("密码")
    expect(password).toHaveAttribute("autocomplete", "current-password")
    expect(password).toHaveAttribute("enterkeyhint", "go")
  })

  it("容器是 dvh + 滚动 + 安全区，键盘弹出时按钮还能滚到", () => {
    const { container } = renderLogin()
    const shell = container.firstElementChild as HTMLElement | null
    expect(shell).not.toBeNull()
    expect(shell?.className).toMatch(/min-h-full/)
    expect(shell?.className).toMatch(/overflow-y-auto/)
  })

  it("主按钮是 submit（手机上按键盘「进入」能提交）", () => {
    renderLogin()
    expect(screen.getByRole("button", { name: "登录" })).toHaveAttribute("type", "submit")
  })

  it("对齐双栏品牌插画且去 Web 化：无本地账号 Tab、无返回官网、无备案行、无只读服务器地址输入框", async () => {
    renderLogin()
    expect(screen.queryByRole("tab")).toBeNull()
    expect(screen.queryByText(/本地账号/)).toBeNull()
    expect(screen.queryByText(/zhixu/i)).toBeNull()
    expect(screen.queryByLabelText("服务器地址")).toBeNull()
    expect(screen.queryByRole("link", { name: /官网/ })).toBeNull()
    expect(screen.queryByText(/ICP|备案/)).toBeNull()
    expect(screen.getByTestId("login-brand-bg")).toBeInTheDocument()
    expect(screen.getByTestId("login-brand-bg-scrim")).toBeInTheDocument()
    expect(screen.getByText(/基于你自己的资料/)).toBeInTheDocument()
    await waitFor(() => expect(zhixuStatusMock).toHaveBeenCalledTimes(1))
  })

  it("后端未配置云端服务时仅显示轻提示；有账号 + 密码 + 注册入口", async () => {
    zhixuStatusMock.mockResolvedValue({
      configured: false,
      base_url: "",
      logged_in: false,
      email: null,
    })
    renderLogin()
    expect(screen.getByPlaceholderText("邮箱或手机号")).toBeTruthy()
    expect(screen.getByPlaceholderText("密码")).toBeTruthy()
    expect(screen.getByRole("link", { name: "注册" })).toHaveAttribute("href", "/register")
    expect(await screen.findByText(/云端服务暂未配置/)).toBeInTheDocument()
  })

  it("打开登录页不提前出现人机验证；填完账号密码点击登录后才弹层", async () => {
    renderLogin()
    expect(screen.queryByRole("group", { name: "选图人机验证" })).toBeNull()
    expect(screen.queryByRole("button", { name: "图片 1" })).toBeNull()
    expect(captchaMock).not.toHaveBeenCalled()

    const { user } = await openLoginDialog()
    expect(await screen.findByText("请选择所有包含「自行车」的图片")).toBeInTheDocument()
    expect(screen.getByRole("group", { name: "选图人机验证" })).toBeInTheDocument()
    expect(screen.getAllByRole("button", { name: /^图片 \d+$/ })).toHaveLength(9)
    expect(captchaMock).toHaveBeenCalledTimes(1)
    expect(zhixuLoginMock).not.toHaveBeenCalled()
    // 打开弹层时焦点进入弹层
    expect(screen.getByRole("dialog").contains(document.activeElement)).toBe(true)
    await user.keyboard("{Escape}")
  })

  it("云端登录：弹层内选图 → 调 zhixuLogin（邮箱当用户名 + 选中下标凭据）+ refreshAuth → 回首页", async () => {
    renderLogin()
    const { user } = await openLoginDialog()
    await selectLoginTile(user, "图片 3")
    await selectLoginTile(user, "图片 1")
    await user.click(screen.getByRole("button", { name: "验证并登录" }))

    await waitFor(() =>
      expect(zhixuLoginMock).toHaveBeenCalledWith({
        username: "a@b.com",
        password: "test1234",
        human_captcha_id: "cap-login",
        human_captcha_answer: "0,2",
      }),
    )
    await waitFor(() => expect(screen.getByText("首页")).toBeTruthy())
  })

  it("手机号 + 密码可登录：以 11 位手机号作为 username 发给云端", async () => {
    renderLogin()
    const { user } = await openLoginDialog({ account: "13800138000", password: "test1234" })
    await selectLoginTile(user)
    await user.click(screen.getByRole("button", { name: "验证并登录" }))
    await waitFor(() =>
      expect(zhixuLoginMock).toHaveBeenCalledWith(
        expect.objectContaining({
          username: "13800138000",
          password: "test1234",
          human_captcha_id: "cap-login",
        }),
      ),
    )
  })

  it("没选任何图片时不能确认，也不发登录请求", async () => {
    renderLogin()
    await openLoginDialog()
    await screen.findByRole("button", { name: "图片 1" })
    expect(screen.getByRole("button", { name: "验证并登录" })).toBeDisabled()
    expect(zhixuLoginMock).not.toHaveBeenCalled()
  })

  it("云端登录失败：错误信息在弹层内显示，不跳转；旧题作废并重新出题", async () => {
    zhixuLoginMock.mockRejectedValue(new Error("邮箱或密码错误"))
    renderLogin()
    const { user } = await openLoginDialog({ password: "bad" })
    await selectLoginTile(user)
    await user.click(screen.getByRole("button", { name: "验证并登录" }))

    await waitFor(() => expect(screen.getByText("邮箱或密码错误")).toBeTruthy())
    expect(screen.getByRole("dialog", { name: "登录安全验证" })).toBeInTheDocument()
    await waitFor(() => expect(captchaMock).toHaveBeenCalledTimes(2))
    expect(screen.queryByText("首页")).toBeNull()
  })

  it("位数不对的纯数字手机号：提示 11 位，不弹人机验证也不发请求", async () => {
    const user = userEvent.setup()
    renderLogin()
    await user.type(screen.getByPlaceholderText("邮箱或手机号"), "1380013")
    await user.type(screen.getByPlaceholderText("密码"), "test1234")
    await user.click(screen.getByRole("button", { name: "登录" }))
    await waitFor(() => expect(screen.getByText("请输入 11 位手机号")).toBeTruthy())
    expect(screen.queryByRole("dialog")).toBeNull()
    expect(captchaMock).not.toHaveBeenCalled()
    expect(zhixuLoginMock).not.toHaveBeenCalled()
  })

  it("账号格式不对时不弹人机验证、不发请求", async () => {
    const user = userEvent.setup()
    renderLogin()
    await user.type(screen.getByPlaceholderText("邮箱或手机号"), "not-an-email")
    await user.type(screen.getByPlaceholderText("密码"), "test1234")
    await user.click(screen.getByRole("button", { name: "登录" }))
    await waitFor(() => expect(screen.getByText("请输入完整的邮箱地址或 11 位手机号")).toBeTruthy())
    expect(screen.queryByRole("dialog")).toBeNull()
    expect(captchaMock).not.toHaveBeenCalled()
    expect(zhixuLoginMock).not.toHaveBeenCalled()
  })

  it("弹层键盘操作与焦点恢复：Tab 在弹层内循环、Enter 选图，Escape 关闭后焦点回到登录按钮且保留表单", async () => {
    renderLogin()
    const { user, loginButton } = await openLoginDialog()
    const tile = await screen.findByRole("button", { name: "图片 1" })

    // 键盘选图
    tile.focus()
    await user.keyboard("{Enter}")
    expect(tile).toHaveAttribute("aria-pressed", "true")
    expect(screen.getByRole("button", { name: "验证并登录" })).toBeEnabled()

    // Tab 焦点陷阱：最后一个可聚焦按钮 Tab 后回到弹层第一个按钮
    const confirmButton = screen.getByRole("button", { name: "验证并登录" })
    confirmButton.focus()
    await user.tab()
    expect(screen.getByRole("button", { name: "关闭人机验证" })).toHaveFocus()
    await user.tab({ shift: true })
    expect(confirmButton).toHaveFocus()

    // Escape 关闭并恢复触发按钮焦点，表单值保留
    await user.keyboard("{Escape}")
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull())
    await waitFor(() => expect(loginButton).toHaveFocus())
    expect(screen.getByPlaceholderText("邮箱或手机号")).toHaveValue("a@b.com")
    expect(screen.getByPlaceholderText("密码")).toHaveValue("test1234")
    expect(zhixuLoginMock).not.toHaveBeenCalled()
  })
})
