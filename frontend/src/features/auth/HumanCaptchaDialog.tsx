import { useEffect, useRef, useState, type ReactNode } from "react"
import { Loader2, ShieldCheck, TriangleAlert, X } from "lucide-react"
import { cn } from "@/lib/utils"
import { AUTH_BUTTON_CLASS } from "@/components/layout/AuthScaffold"
import { HumanCaptcha, type HumanCaptchaValue } from "./HumanCaptcha"

interface Props {
  open: boolean
  scene?: "login" | "register"
  title?: string
  description?: string
  confirmLabel?: string
  busy?: boolean
  error?: string
  /** 递增即刷新一张新图（失败后旧码已作废） */
  resetKey?: number
  /**
   * 自定义验证内容（云端 Turnstile / 云端图形码）。
   * 不传则使用本地图形人机验证；传入时同一弹层只渲染这一种，不叠加第二张图。
   */
  children?: ReactNode
  /** 自定义内容时由父组件决定「验证凭据是否齐备」 */
  confirmDisabled?: boolean
  onCancel: () => void
  onConfirm: (value: HumanCaptchaValue) => void
}

/**
 * 人机验证弹层：用户先把表单信息填好、点击登录/注册后再弹出。
 * 移动端为底部抽屉，桌面端为居中弹窗；只有一个验证码输入（不重复叠加云端图形码）。
 *
 * 键盘可访问性：
 * - 打开时焦点移入弹层，关闭/Escape 后焦点回到触发按钮；
 * - Tab / Shift+Tab 在弹层内循环，不会落到后面的表单；
 * - 题目图片、换一组、返回修改、确认都是原生按钮，可用 Tab + Enter/Space 操作。
 */
export function HumanCaptchaDialog({
  open,
  scene,
  title = "安全验证",
  description = "请按提示选择所有符合条件的图片，完成人机验证",
  confirmLabel = "验证并继续",
  busy = false,
  error = "",
  resetKey = 0,
  children,
  confirmDisabled = false,
  onCancel,
  onConfirm,
}: Props) {
  const [value, setValue] = useState<HumanCaptchaValue>({ id: "", answer: "" })
  const custom = children !== undefined
  const panelRef = useRef<HTMLDivElement | null>(null)
  const previousFocusRef = useRef<HTMLElement | null>(null)

  // 打开时记录触发元素并把焦点移入弹层；关闭时把焦点还给触发按钮。
  useEffect(() => {
    if (!open) return
    const active = document.activeElement
    previousFocusRef.current = active instanceof HTMLElement ? active : null
    panelRef.current?.focus()
    return () => {
      const target = previousFocusRef.current
      if (!target || !target.isConnected) return
      window.setTimeout(() => {
        if (target.isConnected) target.focus()
      }, 0)
    }
  }, [open])

  useEffect(() => {
    if (!open) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        if (!busy) {
          event.preventDefault()
          setValue({ id: "", answer: "" })
          onCancel()
        }
        return
      }
      if (event.key !== "Tab") return
      const panel = panelRef.current
      if (!panel) return
      const focusables = Array.from(
        panel.querySelectorAll<HTMLElement>(
          'button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])',
        ),
      )
      if (focusables.length === 0) {
        event.preventDefault()
        panel.focus()
        return
      }
      const first = focusables[0]
      const last = focusables[focusables.length - 1]
      const current = document.activeElement as HTMLElement | null
      if (!current || !panel.contains(current)) {
        event.preventDefault()
        first.focus()
        return
      }
      if (event.shiftKey && current === first) {
        event.preventDefault()
        last.focus()
      } else if (!event.shiftKey && current === last) {
        event.preventDefault()
        first.focus()
      }
    }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [open, busy, onCancel])

  if (!open) return null

  const ready = custom
    ? !confirmDisabled && !busy
    : Boolean(value.id) && Boolean(value.answer.trim()) && !busy

  const handleCancel = () => {
    if (busy) return
    setValue({ id: "", answer: "" })
    onCancel()
  }

  return (
    <div
      className="fixed inset-0 z-[100] flex items-end justify-center bg-ink-primary/40 backdrop-blur-[2px] sm:items-center sm:p-4"
      role="dialog"
      aria-modal="true"
      aria-label={title}
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) handleCancel()
      }}
    >
      <div
        ref={panelRef}
        tabIndex={-1}
        className="w-full max-w-md rounded-t-2xl bg-surface p-5 shadow-float outline-none sm:rounded-2xl sm:p-6 max-h-[88dvh] overflow-y-auto"
        style={{ paddingBottom: "max(1.25rem, env(safe-area-inset-bottom))" }}
      >
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-2">
            <span className="flex h-8 w-8 items-center justify-center rounded-full bg-sea/10 text-sea">
              <ShieldCheck className="h-4 w-4" strokeWidth={2} />
            </span>
            <h2 className="text-[17px] font-semibold text-ink-primary">{title}</h2>
          </div>
          <button
            type="button"
            aria-label="关闭人机验证"
            onClick={handleCancel}
            disabled={busy}
            className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-ink-soft transition-colors hover:bg-hover-soft hover:text-ink-primary disabled:opacity-40"
          >
            <X className="h-4 w-4" strokeWidth={2} />
          </button>
        </div>

        <p className="mt-2 text-small leading-relaxed text-ink-soft">{description}</p>

        <div className="mt-4">
          {custom ? (
            children
          ) : (
            <HumanCaptcha scene={scene ?? "login"} onChange={setValue} resetKey={resetKey} hideLabel />
          )}
        </div>

        {error && (
          <div
            role="alert"
            className="mt-3 flex items-start gap-2 rounded-sm border border-danger/25 bg-danger-soft px-3 py-2.5 text-small text-danger"
          >
            <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0" strokeWidth={2} />
            <span>{error}</span>
          </div>
        )}

        <div className="mt-4 flex gap-2">
          <button
            type="button"
            onClick={handleCancel}
            disabled={busy}
            className={cn(
              AUTH_BUTTON_CLASS,
              "flex-1 border border-line bg-surface text-ink can-hover:hover:border-line-strong disabled:opacity-50",
            )}
          >
            返回修改
          </button>
          <button
            type="button"
            onClick={() => {
              if (!ready) return
              const submitted = { id: value.id, answer: value.answer.trim() }
              onConfirm(submitted)
              setValue({ id: "", answer: "" })
            }}
            disabled={!ready}
            className={cn(
              AUTH_BUTTON_CLASS,
              "flex-[1.4] shadow-xs",
              ready
                ? "bg-action text-action-foreground can-hover:hover:bg-action-hover"
                : "bg-paper-2 text-ink-disabled cursor-not-allowed",
            )}
          >
            {busy && <Loader2 className="h-4 w-4 animate-spin" strokeWidth={2} />}
            {busy ? "验证中…" : confirmLabel}
          </button>
        </div>
      </div>
    </div>
  )
}
