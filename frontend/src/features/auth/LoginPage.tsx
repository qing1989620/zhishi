import { useEffect, useState, type FormEvent } from "react"
import { Link, Navigate, useNavigate, useLocation } from "react-router-dom"
import { AlertCircle, Loader2, LogIn } from "lucide-react"
import { cn } from "@/lib/utils"
import { authApi, isServerConfigured, type ZhixuStatus } from "@/lib/api"
import { humanizeError } from "@/lib/errors"
import { BRAND_CONFIG } from "@/lib/brand"
import { useAuth } from "@/context/AuthContext"
import { AppLogo } from "@/components/layout/AppLogo"
import { hasFullWidthChars, PasswordField } from "./PasswordField"
import { accountIdentifierError } from "./accountIdentifier"
import { HumanCaptchaDialog } from "./HumanCaptchaDialog"
import type { HumanCaptchaValue } from "./HumanCaptcha"
import { LegalDocDialog } from "@/features/legal/LegalDocDialog"
import type { LegalDoc } from "@/features/legal/LegalDocument"
import {
  AUTH_BUTTON_CLASS,
  AUTH_INPUT_CLASS,
  AuthMobileHeader,
  AuthScaffold,
} from "@/components/layout/AuthScaffold"

/**
 * 登录页：使用云端账号登录（邮箱或手机号 + 密码）。
 * 登录成功后由本地后端自动建立本地会话并开启多端云同步。
 * 人机验证在表单格式校验通过、点击「登录」后才以弹层出现。
 */
export function LoginPage() {
  const navigate = useNavigate()
  const returnTo = useLocation().state?.returnTo
  const analytics = typeof returnTo === "string" && /^\/analytics(?:[?#]|$)/.test(returnTo) ? returnTo : null
  const { authPhase, refreshAuth } = useAuth()
  const [email, setEmail] = useState("")
  const [password, setPassword] = useState("")
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const [zhixu, setZhixu] = useState<ZhixuStatus | null>(null)
  const [captchaOpen, setCaptchaOpen] = useState(false)
  const [captchaReset, setCaptchaReset] = useState(0)
  const [captchaError, setCaptchaError] = useState("")
  const [legalDoc, setLegalDoc] = useState<LegalDoc | null>(null)

  useEffect(() => {
    let cancelled = false
    void (async () => {
      try {
        const s = await authApi.zhixuStatus()
        if (!cancelled) setZhixu(s)
      } catch {
        if (!cancelled) setZhixu(null)
      }
    })()
    return () => {
      cancelled = true
    }
  }, [])

  if (!isServerConfigured()) return <Navigate to="/setup" replace />
  if (authPhase === "authed" && !analytics) return <Navigate to="/" replace />

  const submitCloud = async (e: FormEvent) => {
    e.preventDefault()
    if (busy) return
    setError("")
    const account = email.trim()
    if (!account || !password) return setError("请输入账号和密码")
    const formatError = accountIdentifierError(account)
    if (formatError) return setError(formatError)
    if (hasFullWidthChars(password)) {
      return setError("密码里混入了全角字符，换回半角再试试")
    }
    // 先校验账号密码格式；填好后再弹出人机验证（不在页面上提前占位）
    setCaptchaError("")
    setCaptchaReset((n) => n + 1)
    setCaptchaOpen(true)
  }

  const confirmLogin = async (captcha: HumanCaptchaValue) => {
    if (busy) return
    setBusy(true)
    setCaptchaError("")
    try {
      // 后端把云端 token 存本地并建立本地会话，登录后 refreshAuth 即可进入应用
      await authApi.zhixuLogin({
        username: email.trim(),
        password,
        human_captcha_id: captcha.id,
        human_captcha_answer: captcha.answer.trim(),
      })
      setCaptchaOpen(false)
      const phase = await refreshAuth()
      if (phase === "authed") navigate(analytics ?? "/", { replace: true })
      else {
        setCaptchaOpen(false)
        setError("登录差一步没连上，再试一次就好")
      }
    } catch (err) {
      // 验证码一次一验：失败后旧码已作废，弹层内换一组继续试
      setCaptchaError(humanizeError(err, { context: "auth" }).message)
      setCaptchaReset((n) => n + 1)
    } finally {
      setBusy(false)
    }
  }

  return (
    <AuthScaffold>
      <div className="w-full rounded-2xl border border-line-soft bg-surface/95 p-6 shadow-float sm:p-8">
        <AuthMobileHeader />

        <div className="mb-7 flex flex-col items-center text-center">
          <AppLogo size="lg" className="mb-3.5" />
          <h2 className="text-section-title font-semibold text-ink-primary">欢迎回来</h2>
          <p className="text-caption text-ink-secondary mt-1.5 leading-relaxed">
            登录你的{BRAND_CONFIG.name}账号，学习记录将在多台设备间自动同步
          </p>
        </div>

        {zhixu && !zhixu.configured && (
          <div className="mb-4 flex items-start gap-2 rounded-sm border border-warning/25 bg-warning-soft px-3 py-2.5 text-small text-warning">
            <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" strokeWidth={2} />
            <span>云端服务暂未配置，请联系管理员或检查本地后端配置文件。</span>
          </div>
        )}

        <form className="space-y-4" onSubmit={submitCloud} noValidate>
          <input
            type="text"
            inputMode="email"
            name="username"
            autoComplete="username"
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            enterKeyHint="next"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="邮箱或手机号"
            className={AUTH_INPUT_CLASS}
          />
          <PasswordField value={password} onChange={setPassword} placeholder="密码" />

          <div className="flex justify-end">
            <a
              href="https://bamborder.com/forgot-password"
              target="_blank"
              rel="noreferrer"
              className="text-caption text-ink-soft transition-colors hover:text-sea hover:underline"
            >
              忘记密码？
            </a>
          </div>

          {error && (
            <div
              role="alert"
              className="flex items-start gap-2 text-small px-3 py-2.5 rounded-sm border bg-danger-soft border-danger/25 text-danger"
            >
              <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" strokeWidth={2} />
              <span>{error}</span>
            </div>
          )}

          <button
            type="submit"
            disabled={busy}
            className={cn(
              AUTH_BUTTON_CLASS,
              "w-full shadow-xs",
              busy
                ? "bg-paper-2 text-ink-disabled cursor-not-allowed"
                : "bg-action text-action-foreground can-hover:hover:bg-action-hover",
            )}
          >
            {busy ? (
              <Loader2 className="w-4 h-4 animate-spin" strokeWidth={2} />
            ) : (
              <LogIn className="w-4 h-4" strokeWidth={2} />
            )}
            {busy ? "登录中…" : "登录"}
          </button>
        </form>

        <p className="mt-5 text-center text-small text-ink-soft">
          还没有账号？
          <Link to="/register" className="ml-1 font-medium text-sea can-hover:hover:underline">
            注册
          </Link>
        </p>

        <p className="mt-3 text-center text-caption leading-relaxed text-ink-tertiary">
          登录即表示同意
          <button
            type="button"
            onClick={() => setLegalDoc("terms")}
            className="mx-0.5 inline cursor-pointer border-0 bg-transparent p-0 align-baseline font-medium text-sea hover:underline"
          >
            《竹渐用户服务协议》
          </button>
          与
          <button
            type="button"
            onClick={() => setLegalDoc("privacy")}
            className="mx-0.5 inline cursor-pointer border-0 bg-transparent p-0 align-baseline font-medium text-sea hover:underline"
          >
            《竹渐隐私政策》
          </button>
        </p>
      </div>

      <HumanCaptchaDialog
        open={captchaOpen}
        scene="login"
        title="登录安全验证"
        description="账号密码填好后，请按提示选择所有符合条件的图片，完成人机验证后即可登录"
        confirmLabel="验证并登录"
        busy={busy}
        error={captchaError}
        resetKey={captchaReset}
        onCancel={() => {
          if (busy) return
          setCaptchaOpen(false)
          setCaptchaError("")
        }}
        onConfirm={(value) => void confirmLogin(value)}
      />
      <LegalDocDialog doc={legalDoc} onClose={() => setLegalDoc(null)} />
    </AuthScaffold>
  )
}
