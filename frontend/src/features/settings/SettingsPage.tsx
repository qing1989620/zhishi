import { DiagnosisSwitchRow } from "@/features/learning/cognitive/CorePluginCheckPanel"
import { SettingsRow } from "@/components/blocks/SettingsRow"
import { useCallback, useEffect, useState } from "react"
import { useLocation, useNavigate } from "react-router-dom"
import { useTheme } from "next-themes"
import { ChevronDown, ChevronRight, Coins, HardDrive, Loader2, Monitor, Moon, RefreshCw, Server, Sun, UserRound, Wifi, WifiOff } from "lucide-react"
import { toast } from "sonner"
import { AppShell } from "@/components/layout/AppShell"
import { StorageDialog } from "@/components/layout/StorageDialog"
import { PageHeader } from "@/components/blocks/PageHeader"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Switch } from "@/components/ui/switch"
import { useAuth } from "@/context/AuthContext"
import { useSyncStatus } from "@/context/SyncStatusContext"
import { authApi, getStoredApiBase, profileApi, systemApi, tasksApi, uploadsApi, type LlmSettings, type MineruSettings, type UserProfile, type ZhixuStatus, type ZhixuSyncStatus } from "@/lib/api"
import { formatPointsSettingsDescription } from "@/lib/pointsDisplay"
import { cn } from "@/lib/utils"
import { humanizeError } from "@/lib/errors"
import { MSG_UNSUPPORTED, reportSyncFailure, resumeSyncEndpoint } from "@/lib/syncFailure"
import { EMPHASIS_PRESETS, applyEmphasisColor, getEmphasisColor } from "@/lib/emphasis"
import { getLookupDelayMs, setLookupDelayMs } from "@/lib/readingPrefs"
import { getBlankRedoPref, setBlankRedoPref } from "@/lib/blankRedo"

export function SettingsPage() {
  const navigate = useNavigate()
  const location = useLocation()
  const { theme, setTheme, resolvedTheme } = useTheme()
  const isDark = resolvedTheme === "dark"
  const { refresh: refreshGlobalSync, reportSyncError, failure } = useSyncStatus()
  const [advancedOpen, setAdvancedOpen] = useState(() => ["#llm", "#recognition"].includes(location.hash))

  useEffect(() => {
    const id = location.hash?.replace(/^#/, "")
    if (id === "llm" || id === "recognition") setAdvancedOpen(true)
    if (!id) return
    const timer = window.setTimeout(() => {
      document.getElementById(id)?.scrollIntoView?.({ behavior: "smooth", block: "start" })
    }, 80)
    return () => window.clearTimeout(timer)
  }, [location.hash])

  const [llm, setLlm] = useState<LlmSettings | null>(null)
  const [llmStatus, setLlmStatus] = useState<"loading" | "ready" | "error">("loading")
  /** 模型来源草稿：gateway=竹渐云端网关；direct=直连供应商 API */
  const [llmDraftMode, setLlmDraftMode] = useState<"gateway" | "direct">("gateway")
  const [llmSelectedModelId, setLlmSelectedModelId] = useState("")
  const [llmDirectKey, setLlmDirectKey] = useState("")
  const [llmSaving, setLlmSaving] = useState(false)

  /** 关键词强调色与空白二刷偏好（纯前端偏好，存 localStorage） */
  const [emphasisColor, setEmphasisColor] = useState(() => getEmphasisColor())
  const [lookupDelay, setLookupDelay] = useState(() => getLookupDelayMs())
  const [blankRedoDefault, setBlankRedoDefault] = useState(() => getBlankRedoPref())
  const { server, setNickname, logout } = useAuth()
  const apiBase = getStoredApiBase()

  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [nickname, setNicknameDraft] = useState("")
  const [role, setRole] = useState("")
  const [goalText, setGoalText] = useState("")
  const [existingGoal, setExistingGoal] = useState<UserProfile["goal"]>(undefined)
  const [tinaStyle, setTinaStyle] = useState<"default" | "tsundere">("default")
  /** 学习强度档位：影响「学这一章」排关卡时每关放几道题 */
  const [studyTier, setStudyTier] = useState<"gentle" | "normal" | "strict">("normal")
  const [taskMaxCount, setTaskMaxCount] = useState("")
  const [taskMaxMinutes, setTaskMaxMinutes] = useState("")
  const [savingTasks, setSavingTasks] = useState(false)

  // 图片缓存（对话 / 拍照作答上传的图，存在服务器本地）
  const [imgStats, setImgStats] = useState<{ count: number; bytes: number } | null>(null)
  const [imgBusy, setImgBusy] = useState(false)

  /** 云端同步（zhixu）：当前账号 / 上次同步时间 / 待同步条数 */
  const [zhixu, setZhixu] = useState<ZhixuStatus | null>(null)
  const [syncStatus, setSyncStatus] = useState<ZhixuSyncStatus | null>(null)
  const [syncing, setSyncing] = useState(false)
  const [leavingAccount, setLeavingAccount] = useState(false)

  const goToLogin = async () => {
    if (leavingAccount) return
    setLeavingAccount(true)
    try {
      await logout()
      navigate("/login", { replace: true })
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "退出登录失败，请重试")
    } finally {
      setLeavingAccount(false)
    }
  }

  const loadSyncInfo = useCallback(async () => {
    // 后端可能还没接 zhixu（老版本/离线），失败就当「未配置」，别弹错误打扰用户
    try {
      setZhixu(await authApi.zhixuStatus())
    } catch {
      setZhixu(null)
    }
    try {
      setSyncStatus(await authApi.zhixuSyncStatus())
    } catch {
      setSyncStatus(null)
    }
  }, [])

  useEffect(() => {
    void loadSyncInfo()
  }, [loadSyncInfo])

  const runSync = async () => {
    if (syncing) return
    setSyncing(true)
    // 手动点「立即同步」= 允许再试一次，先解除上次 404 带来的熔断
    resumeSyncEndpoint()
    try {
      const res = await authApi.zhixuSync()
      const pushed = res.push?.pushed ?? res.pushed ?? 0
      const pulled = res.pull?.pulled ?? res.pulled ?? 0
      const failed = res.push || res.pull
        ? (res.push?.failed ?? 0) + (res.pull?.failed ?? 0)
        : res.failed ?? 0
      if (failed > 0) {
        const msg = `同步完成，但有 ${failed} 条没传上去，稍后会自动重试`
        reportSyncError(msg)
        toast.error(msg)
      } else {
        reportSyncError(null)
        toast.success(`同步完成：上传 ${pushed} 条，拉取 ${pulled} 条`)
      }
      await loadSyncInfo()
      void refreshGlobalSync()
    } catch (err) {
      // 页面自己弹 toast（带重新登录等动作），所以让 Provider 静默记账即可：
      // 红点与故障原因仍要显示，只是不重复弹第二次。
      const failure = reportSyncFailure(err, { silent: true })
      const h = humanizeError(err, { context: "sync" })
      // 云端缺接口时 humanize 只会给「服务处理异常」，这里换成能看懂的原因
      const message = failure.kind === "unsupported" ? MSG_UNSUPPORTED : h.message
      reportSyncError(message)
      if (failure.kind === "unsupported") {
        toast.error(message, {
          description: "云端补齐同步接口后会自动恢复；本地功能不受影响",
        })
      } else if (h.action?.to) {
        const dest = h.action.to
        const isRelogin = h.action.kind === "relogin"
        toast.error(message, {
          action: {
            label: h.action.label,
            onClick: () => {
              if (isRelogin && logout) {
                void logout().finally(() => navigate(dest, { replace: true }))
              } else {
                navigate(dest)
              }
            },
          },
        })
      } else {
        toast.error(message)
      }
    } finally {
      setSyncing(false)
    }
  }

  const loadImgStats = useCallback(async () => {
    try {
      setImgStats(await uploadsApi.stats())
    } catch {
      setImgStats(null)
    }
  }, [])

  const applyLlm = useCallback((data: LlmSettings) => {
    setLlm(data)
    const mode = data.mode ?? (data.provider === "direct" ? "direct" : "gateway")
    setLlmDraftMode(mode)
    const models = data.models ?? []
    const matched =
      models.find(
        (item) =>
          item.model_id === data.model_name &&
          (!data.provider_id || item.provider_id === data.provider_id),
      ) ||
      models.find((item) => item.model_id === data.model_name) ||
      models.find((item) => item.recommended) ||
      models[0]
    setLlmSelectedModelId(matched?.id || "")
    setLlmDirectKey("")
  }, [])

  const loadLlm = useCallback(async () => {
    setLlmStatus((prev) => (prev === "ready" ? "ready" : "loading"))
    try {
      applyLlm(await systemApi.getLlm())
      setLlmStatus("ready")
    } catch {
      setLlmStatus("error")
    }
  }, [applyLlm])

  useEffect(() => {
    void loadLlm()
  }, [loadLlm])

  useEffect(() => {
    if (advancedOpen) {
      void loadLlm()
    }
  }, [advancedOpen, loadLlm])

  useEffect(() => {
    void loadImgStats()
  }, [loadImgStats])

  const cleanupImages = async (days: number) => {
    const label = days > 0 ? `${days} 天前` : "全部"
    const ok = window.confirm(
      `确定清理${label}的图片吗？清理后历史消息、错题回顾里对应的图会显示不出来（已判分的结果不受影响）。`,
    )
    if (!ok) return
    setImgBusy(true)
    try {
      const res = await uploadsApi.cleanup(days)
      const mb = (res.freed_bytes / 1024 / 1024).toFixed(1)
      toast.success(`已清理 ${res.deleted} 张（释放 ${mb} MB）`)
      await loadImgStats()
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "清理失败")
    } finally {
      setImgBusy(false)
    }
  }

  const [mineruMode, setMineruMode] = useState<"local" | "cloud">("local")
  const [mineruToken, setMineruToken] = useState("")
  const [mineruBase, setMineruBase] = useState("https://mineru.net")
  const [mineruModel, setMineruModel] = useState<"pipeline" | "vlm">("vlm")
  const [mineruPolicy, setMineruPolicy] = useState<"smart" | "all" | "scanned_only">("smart")
  /** 扫描件优先走 zhixu 网关的 /v1/ocr（默认开；关掉回本地 mineru-api） */
  const [mineruGatewayOcr, setMineruGatewayOcr] = useState(true)
  const [mineruConfigPath, setMineruConfigPath] = useState("")
  const [mineruInstalled, setMineruInstalled] = useState(false)
  const [mineruAvailable, setMineruAvailable] = useState(false)
  const [mineruInstalling, setMineruInstalling] = useState(false)
  const [mineruInstallDir, setMineruInstallDir] = useState("")
  const [mineruLog, setMineruLog] = useState<string[]>([])
  const [mineruBusy, setMineruBusy] = useState(false)
  const [savingMineru, setSavingMineru] = useState(false)

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    Promise.all([profileApi.get(), systemApi.getMineru().catch(() => null)])
      .then(([p, mineru]) => {
        if (cancelled) return
        setNicknameDraft(p.nickname || "")
        setRole(p.role || "")
        setGoalText(p.goal?.text || "")
        setExistingGoal(p.goal ?? null)
        setTinaStyle(p.tina_style === "tsundere" ? "tsundere" : "default")
        setStudyTier(
          p.study_tier === "gentle" || p.study_tier === "strict" ? p.study_tier : "normal",
        )
        setTaskMaxCount(p.task_max_daily_count && p.task_max_daily_count > 0 ? String(p.task_max_daily_count) : "")
        setTaskMaxMinutes(
          p.task_max_study_minutes && p.task_max_study_minutes > 0 ? String(p.task_max_study_minutes) : "",
        )
        if (mineru) {
          applyMineru(mineru)
        }
      })
      .catch(() => {
        if (!cancelled) toast.error("加载档案失败")
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [])

  const applyMineru = (m: MineruSettings) => {
    setMineruMode(m.mode === "cloud" ? "cloud" : "local")
    setMineruToken(m.api_token || "")
    setMineruBase(m.api_base || "https://mineru.net")
    setMineruModel(m.model_version === "pipeline" ? "pipeline" : "vlm")
    setMineruPolicy(m.pdf_parse_policy || "smart")
    setMineruGatewayOcr(m.ocr_via_gateway !== false)
    setMineruConfigPath(m.config_path || "")
    setMineruInstalled(!!m.installed)
    setMineruAvailable(!!m.available)
    setMineruInstalling(!!m.installing)
    setMineruInstallDir(m.install_dir || "")
  }

  const startMineruInstall = async () => {
    setMineruBusy(true)
    try {
      const st = await systemApi.installMineru()
      setMineruInstalling(st.state === "installing")
      setMineruLog(st.log || [])
      toast.success("已开始安装 MinerU（独立环境，后台进行）")
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "安装启动失败")
    } finally {
      setMineruBusy(false)
    }
  }

  const releaseMineru = async () => {
    setMineruBusy(true)
    try {
      await systemApi.releaseMineru()
      toast.success("已释放 MinerU 进程")
      const m = await systemApi.getMineru().catch(() => null)
      if (m) applyMineru(m)
    } finally {
      setMineruBusy(false)
    }
  }

  useEffect(() => {
    if (!mineruInstalling) return
    const timer = window.setInterval(() => {
      void systemApi
        .mineruInstallStatus()
        .then(async (st) => {
          setMineruLog(st.log || [])
          if (st.state !== "installing") {
            setMineruInstalling(false)
            const m = await systemApi.getMineru().catch(() => null)
            if (m) applyMineru(m)
            if (st.state === "done") toast.success("MinerU 安装完成，等待 OCR 的资料会自动重试")
            else if (st.state === "failed") toast.error("MinerU 安装失败，详情见日志")
          }
        })
        .catch(() => {})
    }, 2500)
    return () => window.clearInterval(timer)
  }, [mineruInstalling])

  /** 学习强度：点一下就直接存（不用再点保存） */
  const pickStudyTier = async (tier: "gentle" | "normal" | "strict") => {
    if (tier === studyTier) return
    const prev = studyTier
    setStudyTier(tier)
    try {
      await profileApi.put({ study_tier: tier })
      toast.success("已保存学习强度，下次「学这一章」按新档位排")
    } catch (err: unknown) {
      setStudyTier(prev)
      toast.error(err instanceof Error ? err.message : "保存失败")
    }
  }

  const saveGatewayModel = async () => {
    if (llmSaving) return
    setLlmSaving(true)
    try {
      applyLlm(await systemApi.putLlm({ mode: "gateway" }))
      toast.success("已切换为竹渐云端网关")
    } catch (err) {
      toast.error(humanizeError(err, { context: "general" }).message)
    } finally {
      setLlmSaving(false)
    }
  }

  const saveDirectModel = async () => {
    if (llmSaving) return
    const models = llm?.models ?? []
    const selected = models.find((item) => item.id === llmSelectedModelId)
    if (!selected) {
      toast.error("请先选择要使用的模型")
      return
    }
    const key = llmDirectKey.trim()
    const providerChanged = llm?.mode !== "direct" || llm?.provider_id !== selected.provider_id
    if ((providerChanged || !llm?.api_key_set) && !key) {
      toast.error("请填写该模型的 API Key")
      return
    }
    setLlmSaving(true)
    try {
      const updated = await systemApi.putLlm({
        mode: "direct",
        provider_id: selected.provider_id,
        model_id: selected.model_id,
        ...(key ? { api_key: key } : {}),
      })
      applyLlm(updated)
      toast.success(`已切换到 ${selected.provider_name} · ${selected.label}`)
    } catch (err) {
      toast.error(humanizeError(err, { context: "general" }).message)
    } finally {
      setLlmSaving(false)
    }
  }

  const saveProfile = async () => {
    const name = nickname.trim()
    if (!name) {
      toast.error("请先填写称呼")
      return
    }
    setSaving(true)
    try {
      await profileApi.put({
        nickname: name,
        role: role.trim() || "",
        tina_style: tinaStyle,
      })
      setNickname(name)
      const goal = goalText.trim()
      if (goal) {
        const currentGoal = existingGoal === undefined ? await tasksApi.getGoal() : existingGoal
        const savedGoal = await tasksApi.putGoal({
          text: goal,
          ...(currentGoal && { valid_until: currentGoal.valid_until, attributes: currentGoal.attributes }),
        })
        setExistingGoal(savedGoal)
      }
      toast.success("已保存")
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "保存失败")
    } finally {
      setSaving(false)
    }
  }

  const saveTaskLimits = async () => {
    const parseLimit = (raw: string, label: string): number | null | undefined => {
      const t = raw.trim()
      if (!t) return 0
      const n = Number(t)
      if (!Number.isFinite(n) || n < 0 || !Number.isInteger(n)) {
        toast.error(`${label}请填非负整数，留空表示不限制`)
        return undefined
      }
      return n
    }
    const count = parseLimit(taskMaxCount, "每日任务上限")
    if (count === undefined) return
    const minutes = parseLimit(taskMaxMinutes, "学习时长上限")
    if (minutes === undefined) return
    setSavingTasks(true)
    try {
      await profileApi.put({
        task_max_daily_count: count,
        task_max_study_minutes: minutes,
      })
      toast.success("任务偏好已保存")
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "保存失败")
    } finally {
      setSavingTasks(false)
    }
  }

  const saveMineru = async () => {
    if (mineruMode === "cloud" && !mineruToken.trim()) {
      toast.error("云端模式需要填写 API Token")
      return
    }
    setSavingMineru(true)
    try {
      const saved = await systemApi.putMineru({
        mode: mineruMode,
        api_token: mineruToken.trim(),
        api_base: mineruBase.trim() || "https://mineru.net",
        model_version: mineruModel,
        pdf_parse_policy: mineruPolicy,
        ocr_via_gateway: mineruGatewayOcr,
      })
      applyMineru(saved)
      toast.success("MinerU 配置已写入服务器配置文件")
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "保存失败")
    } finally {
      setSavingMineru(false)
    }
  }

  const llmModels = llm?.models ?? []
  const selectedLlmModel = llmModels.find((item) => item.id === llmSelectedModelId) ?? null
  const describeLlmPrice = (model: typeof selectedLlmModel) => {
    if (!model?.pricing) return ""
    const parts: string[] = []
    if (typeof model.pricing.input === "number" && typeof model.pricing.output === "number") {
      parts.push(`参考价：输入 ¥${model.pricing.input} / 输出 ¥${model.pricing.output}（元/百万 tokens）`)
    }
    if (model.context_window) parts.push(`上下文 ${Math.round(model.context_window / 1000)}K`)
    return parts.join(" · ")
  }

  return (
    <AppShell maxWidth={720}>
      <PageHeader title="设置" />

      <div className="divide-y divide-line-light">
        <SettingsSection title="常规与学习">
          <div className="divide-y divide-line-light">
            <SettingsGroup title="个人信息" description="Tina 会参考你的称呼、身份与目标安排每日学习节奏">
              {loading ? (
                <p className="text-body text-ink-soft">加载中…</p>
              ) : (
                <div className="space-y-4">
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                    <Field label="称呼">
                      <Input
                        value={nickname}
                        onChange={(e) => setNicknameDraft(e.target.value)}
                        placeholder="Tina 怎么叫你"
                        maxLength={40}
                      />
                    </Field>
                    <Field label="身份（可选）">
                      <Input
                        value={role}
                        onChange={(e) => setRole(e.target.value)}
                        placeholder="例如：考研党、在职学习"
                        maxLength={80}
                      />
                    </Field>
                  </div>
                  <Field label="学习目标">
                    <textarea
                      value={goalText}
                      onChange={(e) => setGoalText(e.target.value)}
                      rows={3}
                      placeholder="写清楚你想达成什么，任务会按这个排"
                      className="w-full resize-none rounded-[10px] bg-surface border border-line px-3.5 py-2.5 text-body text-ink placeholder:text-ink-disabled focus:outline-none focus:border-sea-bright/60 focus:ring-2 focus:ring-sea-bright/15"
                    />
                  </Field>
                  <div className="flex justify-end">
                    <Button onClick={() => void saveProfile()} disabled={saving || loading}>
                      {saving ? "保存中…" : "保存信息"}
                    </Button>
                  </div>
                </div>
              )}
            </SettingsGroup>
            <SettingsGroup
              title="Tina 说话风格"
              description="对话里发 /tina 只会影响当前会话（含颜文字本体）；新开对话默认恢复正常语气。这里的选项是偏好备份，不自动套到所有聊天。"
            >
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="inline-flex w-fit max-w-full overflow-x-auto items-center gap-0.5 p-1 rounded-full bg-paper-2 border border-line-light">
                  {(
                    [
                      { value: "default" as const, label: "默认" },
                      { value: "tsundere" as const, label: "傲娇缇娜" },
                    ] as const
                  ).map((opt) => (
                    <button
                      key={opt.value}
                      type="button"
                      aria-pressed={tinaStyle === opt.value}
                      disabled={loading || saving}
                      onClick={() => setTinaStyle(opt.value)}
                      className={cn(
                        "h-8 min-h-[44px] md:min-h-0 px-3.5 whitespace-nowrap shrink-0 rounded-full text-caption font-medium transition-fine focus-ring",
                        tinaStyle === opt.value
                          ? "bg-surface text-primary ring-1 ring-line-light"
                          : "text-ink-soft can-hover:hover:text-ink",
                      )}
                    >
                      {opt.label}
                    </button>
                  ))}
                </div>
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={loading || saving}
                  onClick={() => void saveProfile()}
                >
                  保存风格
                </Button>
              </div>
            </SettingsGroup>
            <SettingsGroup
              title="学习强度"
              description="决定点「学这一章」时每关放几道题；改完对之后新排的关卡生效。"
            >
              <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
                <div className="inline-flex w-fit max-w-full overflow-x-auto items-center gap-0.5 p-1 rounded-full bg-paper-2 border border-line-light">
                  {(
                    [
                      { value: "gentle" as const, label: "温柔（2~3 题）" },
                      { value: "normal" as const, label: "标准（3~6 题）" },
                      { value: "strict" as const, label: "严格（5~8 题）" },
                    ] as const
                  ).map((opt) => (
                    <button
                      key={opt.value}
                      type="button"
                      aria-pressed={studyTier === opt.value}
                      disabled={loading}
                      onClick={() => void pickStudyTier(opt.value)}
                      className={cn(
                        "h-8 px-3.5 whitespace-nowrap shrink-0 rounded-full text-caption font-medium transition-fine focus-ring",
                        studyTier === opt.value
                          ? "bg-surface text-primary ring-1 ring-line-light"
                          : "text-ink-soft can-hover:hover:text-ink",
                      )}
                    >
                      {opt.label}
                    </button>
                  ))}
                </div>
                <span className="text-caption text-ink-disabled">
                  {studyTier === "gentle"
                    ? "少而准，适合快速过一遍主干"
                    : studyTier === "strict"
                      ? "高覆盖，适合考前查漏补缺"
                      : "讲练平衡，日常推荐"}
                </span>
              </div>
            </SettingsGroup>
            <SettingsGroup
              title="任务偏好"
              description="设定每天想学多少。留空时，Tina 会根据你的目标和进度安排。"
            >
              {loading ? (
                <p className="text-body text-ink-soft">加载中…</p>
              ) : (
                <div className="space-y-4">
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                    <Field label="每日最多布置几条任务">
                      <Input
                        type="number"
                        min={0}
                        inputMode="numeric"
                        value={taskMaxCount}
                        onChange={(e) => setTaskMaxCount(e.target.value)}
                        placeholder="例如 3；留空不限制"
                      />
                    </Field>
                    <Field label="今日学习满多少分钟后不再布置">
                      <Input
                        type="number"
                        min={0}
                        inputMode="numeric"
                        value={taskMaxMinutes}
                        onChange={(e) => setTaskMaxMinutes(e.target.value)}
                        placeholder="例如 90；留空不限制"
                      />
                    </Field>
                  </div>
                  <div className="flex justify-end">
                    <Button
                      variant="secondary"
                      size="sm"
                      disabled={loading || savingTasks}
                      onClick={() => void saveTaskLimits()}
                    >
                      {savingTasks ? "保存中…" : "保存任务偏好"}
                    </Button>
                  </div>
                </div>
              )}
            </SettingsGroup>
            <SettingsRow
              title="重做时隐藏历史作答"
              desc="进入错题重做时默认遮蔽历史笔迹与解析，专注独立验证"
              control={
                <Switch
                  checked={blankRedoDefault}
                  onCheckedChange={(v) => {
                    setBlankRedoDefault(v)
                    setBlankRedoPref(v)
                    toast.success(v ? "已默认开启重做时隐藏历史作答" : "已关闭重做时隐藏历史作答")
                  }}
                  aria-label="重做时隐藏历史作答"
                />
              }
            />
          </div>
        </SettingsSection>
        <SettingsSection title="外观与阅读">
          <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 py-1">
            <div className="min-w-0">
              <p className="text-[14px] font-medium text-ink">主题模式</p>
              <p className="mt-0.5 text-caption text-ink-soft">
                按自己的习惯选择，或者跟随系统。
              </p>
            </div>
            <div className="inline-flex self-start sm:self-auto w-fit max-w-full overflow-x-auto items-center gap-1 p-1 rounded-full bg-paper-2 border border-line-light shrink-0">
              {(
                [
                  { id: "light", label: "浅色", Icon: Sun },
                  { id: "dark", label: "深色", Icon: Moon },
                  { id: "system", label: "跟随系统", Icon: Monitor },
                ] as const
              ).map(({ id, label, Icon }) => {
                const active = (theme || "system") === id
                return (
                  <button
                    key={id}
                    type="button"
                    aria-pressed={active}
                    onClick={() => setTheme(id)}
                    className={cn(
                      "inline-flex items-center gap-1.5 h-8 px-3.5 whitespace-nowrap shrink-0 rounded-full text-caption font-medium transition-fine focus-ring",
                      active
                        ? "bg-surface text-primary ring-1 ring-line-light"
                        : "text-ink-soft can-hover:hover:text-ink",
                    )}
                  >
                    <Icon className="w-3.5 h-3.5" strokeWidth={2} />
                    {label}
                  </button>
                )
              })}
            </div>
          </div>

          <div className="mt-5 pt-5 border-t border-line-light">
            <p className="text-[14px] font-medium text-ink">关键词颜色</p>
            <p className="mt-0.5 text-caption text-ink-soft">
              Tina 和关卡要点里用 <code className="rounded bg-paper-2 px-1.5 py-0.5 text-small">**粗体**</code>{" "}
              标出的关键词，用这个颜色显示
            </p>
            <div className="mt-3 flex flex-wrap items-center gap-2">
              {EMPHASIS_PRESETS.map((p) => (
                <button
                  key={p.value}
                  type="button"
                  onClick={() => {
                    applyEmphasisColor(p.value)
                    setEmphasisColor(p.value)
                  }}
                  className={cn(
                    "flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-caption transition-colors",
                    emphasisColor.toLowerCase() === p.value.toLowerCase()
                      ? "border-sea bg-sea/10 font-medium text-ink"
                      : "border-line bg-surface text-ink-soft can-hover:hover:border-line-strong can-hover:hover:text-ink",
                  )}
                >
                  <span
                    className="h-3.5 w-3.5 rounded-full"
                    style={{ backgroundColor: isDark ? p.darkValue : p.value }}
                  />
                  {p.label}
                </button>
              ))}
              <label
                className={cn(
                  "flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-caption transition-colors cursor-pointer",
                  !EMPHASIS_PRESETS.some((p) => p.value.toLowerCase() === emphasisColor.toLowerCase())
                    ? "border-sea bg-sea/10 font-medium text-ink"
                    : "border-line bg-surface text-ink-soft can-hover:hover:border-line-strong can-hover:hover:text-ink",
                )}
              >
                <span
                  className="h-3.5 w-3.5 rounded-full border border-line"
                  style={{ backgroundColor: "var(--emphasis-color)" }}
                />
                自定义
                <input
                  type="color"
                  value={emphasisColor}
                  onChange={(e) => {
                    applyEmphasisColor(e.target.value)
                    setEmphasisColor(e.target.value)
                  }}
                  className="h-0 w-0 opacity-0"
                />
              </label>
            </div>
            <p className="mt-2.5 text-caption text-ink-soft">
              示例：这一关的关键是{" "}
              <strong style={{ color: "var(--emphasis-color)" }}>单调有界</strong>{" "}
              两个条件缺一不可
            </p>
          </div>

          <div className="mt-5 pt-5 border-t border-line-light">
            <p className="text-[14px] font-medium text-ink">伴读查词响应</p>
            <p className="mt-0.5 text-caption text-ink-soft">
              鼠标停在英文词上多久后弹出释义；默认 200ms，设大一点可减少误触。
            </p>
            <div className="mt-3 flex items-center gap-3">
              <input
                type="range"
                min={50}
                max={1000}
                step={50}
                value={lookupDelay}
                onChange={(event) => {
                  const next = setLookupDelayMs(Number(event.target.value))
                  setLookupDelay(next)
                }}
                className="w-full accent-sea"
              />
              <span className="w-14 shrink-0 text-right text-caption tabular-nums text-ink-soft">{lookupDelay}ms</span>
            </div>
          </div>
        </SettingsSection>
        <SettingsSection
          id="sync"
          title="账号与云同步"
          badge={
            zhixu?.logged_in ? (
              <Badge variant="success">已连接</Badge>
            ) : (
              <Badge variant="neutral">未连接</Badge>
            )
          }
          description="登录云端账号后，笔记、学习进度和答题记录会自动在多台设备间同步；登录后离线也能照常使用本地功能。"
        >
          <div className="divide-y divide-line-light">
            <SettingsRow
              icon={UserRound}
              title="当前账号"
              desc={
                zhixu?.logged_in
                  ? zhixu.email || "已登录"
                  : zhixu
                    ? "未登录云端账号（本地功能照常可用）"
                    : "后端暂不支持云端账号"
              }
              control={
                zhixu?.logged_in || zhixu?.configured ? (
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    className="max-md:min-h-11 max-md:min-w-11"
                    disabled={leavingAccount}
                    onClick={() => void goToLogin()}
                  >
                    {zhixu.logged_in ? "退出登录" : "去登录"}
                  </Button>
                ) : null
              }
            />
            {zhixu?.logged_in && <CloudAccountRows key={zhixu.email} />}
            <SettingsRow
              icon={RefreshCw}
              title="上次同步"
              desc={latestSyncTime(syncStatus) || "还没有同步过"}
              control={null}
            />
            <SettingsRow
              icon={RefreshCw}
              title="待同步"
              desc={
                failure
                  ? `${failure.message}（本地 ${syncStatus?.pending ?? 0} 条待上传）`
                  : syncStatus
                    ? `${syncStatus.pending} 条等待上传`
                    : "同步状态不可用"
              }
              control={
                <Button
                  variant="secondary"
                  size="sm"
                  className="max-md:min-h-11 max-md:min-w-11"
                  disabled={syncing || !zhixu?.logged_in}
                  onClick={() => void runSync()}
                >
                  {syncing ? (
                    <Loader2 className="w-3.5 h-3.5 animate-spin" strokeWidth={2} />
                  ) : (
                    <RefreshCw className="w-3.5 h-3.5" strokeWidth={2} />
                  )}
                  {syncing ? "同步中…" : failure ? "重试同步" : "立即同步"}
                </Button>
              }
            />
          </div>
          <SettingsGroup title="隐私与智能诊断">
            <DiagnosisSwitchRow />
          </SettingsGroup>
        </SettingsSection>
        <SettingsSection title="服务与空间">
          <div className="divide-y divide-line-light">
            <SettingsRow title="资料识别" desc="帮你把扫描件里的文字和公式认清楚" />
            <SettingsRow title={server.ok ? "Tina 服务运行正常" : "Tina 服务暂时连不上"}
              control={!server.ok ? <Button variant="secondary" size="sm" onClick={() => navigate("/setup")}>检查连接</Button> : undefined} />
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 py-3.5 first:pt-0">
              <div className="min-w-0">
                <div className="text-[14px] font-medium text-ink">图片缓存</div>
                <p className="mt-0.5 text-caption text-ink-soft">
                  当前占用：
                  {imgStats
                    ? `${imgStats.count} 张 · ${(imgStats.bytes / 1024 / 1024).toFixed(1)} MB`
                    : "统计中…"}
                  （清理不影响已判分结论）
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2 shrink-0">
                <Button variant="secondary" size="sm" onClick={() => void loadImgStats()} disabled={imgBusy}>
                  刷新
                </Button>
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => void cleanupImages(30)}
                  disabled={imgBusy || !imgStats?.count}
                >
                  {imgBusy ? "清理中…" : "清理 30 天前的"}
                </Button>
                <button
                  type="button"
                  onClick={() => void cleanupImages(0)}
                  disabled={imgBusy || !imgStats?.count}
                  className="inline-flex h-9 items-center justify-center rounded-full bg-danger-soft px-3.5 text-small font-medium text-danger transition-fine focus-ring can-hover:hover:bg-danger/15 disabled:pointer-events-none disabled:opacity-45"
                >
                  全部清理
                </button>
              </div>
            </div>
          </div>
        </SettingsSection>
        <div className="py-3.5">
          <button type="button" aria-expanded={advancedOpen} onClick={() => setAdvancedOpen((value) => !value)}
            className="flex min-h-11 w-full items-center justify-between gap-3 rounded-sm py-1 text-left text-[14px] font-medium text-ink transition-fine focus-ring">
            高级与开发者选项
            <ChevronDown className={cn("size-4 text-ink-disabled transition-transform duration-150 ease-out-snappy", advancedOpen && "rotate-180")} />
          </button>
          {advancedOpen && (
            <div className="divide-y divide-line-light">
              <SettingsGroup
                id="llm"
                title="云端 LLM 网关"
                description="默认走竹渐云端网关；也可切换为直连模型供应商 API。"
              >
                {llmStatus === "loading" && !llm ? (
                  <p className="text-small text-ink-soft">正在读取云端网关状态…</p>
                ) : llmStatus === "error" && !llm ? (
                  <p className="border-l-2 border-warning pl-3.5 py-0.5 text-small text-warning leading-relaxed">
                    暂时无法读取云端网关状态，请稍后重试。
                  </p>
                ) : llm?.mode === "direct" ? (
                  <p className="border-l-2 border-sea/45 pl-3.5 py-0.5 text-small text-ink-soft leading-relaxed">
                    当前使用直连模型
                    <span className="mx-1 font-mono text-ink">
                      {llm.provider_name || "自定义"} · {llm.model_name || "未选择模型"}
                    </span>
                    ，费用由供应商账户结算，不扣竹渐积分。
                  </p>
                ) : llm?.provider === "gateway" ? (
                  <p className="border-l-2 border-sea/45 pl-3.5 py-0.5 text-small text-ink-soft leading-relaxed">
                    对话、出题和编排使用云端网关的
                    <span className="mx-1 font-mono text-ink">{llm.model_name || "默认模型"}</span>
                    模型。短效 Key 由客户端自动续期。
                  </p>
                ) : (
                  <p className="border-l-2 border-warning pl-3.5 py-0.5 text-small text-warning leading-relaxed">
                    {zhixu?.logged_in
                      ? "短效网关 Key 未就绪，AI 功能暂不可用。"
                      : "需登录竹渐账号以获取云端短效网关 Key。"}
                  </p>
                )}

                {llm && (
                  <div className="mt-3 space-y-3">
                    <div
                      className="inline-flex w-fit max-w-full overflow-x-auto items-center gap-0.5 p-1 rounded-full bg-paper-2 border border-line-light"
                      role="group"
                      aria-label="模型来源"
                    >
                      {(
                        [
                          { value: "gateway" as const, label: "竹渐云端网关" },
                          { value: "direct" as const, label: "直连模型 API" },
                        ] as const
                      ).map((opt) => (
                        <button
                          key={opt.value}
                          type="button"
                          aria-pressed={llmDraftMode === opt.value}
                          disabled={llmSaving}
                          onClick={() => setLlmDraftMode(opt.value)}
                          className={cn(
                            "min-h-[36px] px-3 whitespace-nowrap rounded-full text-caption font-medium transition-fine focus-ring",
                            llmDraftMode === opt.value
                              ? "bg-surface text-primary ring-1 ring-line-light"
                              : "text-ink-soft can-hover:hover:text-ink",
                          )}
                        >
                          {opt.label}
                        </button>
                      ))}
                    </div>

                    {llmDraftMode === "direct" ? (
                      <div className="space-y-3 rounded-md border border-line-light bg-paper-2/50 p-3">
                        <div>
                          <label
                            htmlFor="llm-model-select"
                            className="text-small font-medium text-ink-soft"
                          >
                            选择模型（同价位推荐）
                          </label>
                          <select
                            id="llm-model-select"
                            aria-label="选择模型"
                            value={llmSelectedModelId}
                            disabled={llmSaving || llmModels.length === 0}
                            onChange={(e) => setLlmSelectedModelId(e.target.value)}
                            className="mt-1.5 min-h-10 h-10 w-full rounded-md bg-surface border border-line-strong px-3 text-[16px] lg:text-[14px] text-ink-primary focus:outline-none focus-visible:border-sea focus-visible:ring-2 focus-visible:ring-sea/20 disabled:opacity-50"
                          >
                            {llmModels.map((model) => (
                              <option key={model.id} value={model.id}>
                                {model.provider_name} · {model.label}
                                {model.recommended ? "（推荐）" : ""}
                              </option>
                            ))}
                          </select>
                          {llmModels.length === 0 && (
                            <p className="mt-1.5 text-[11px] text-ink-tertiary">
                              模型目录暂未加载，请刷新重试。
                            </p>
                          )}
                        </div>

                        {selectedLlmModel && (
                          <>
                            <p className="text-caption text-ink-soft leading-relaxed">
                              {describeLlmPrice(selectedLlmModel)}
                              {selectedLlmModel.pricing?.note
                                ? `（${String(selectedLlmModel.pricing.note)}）`
                                : ""}
                            </p>
                            <p className="break-all text-caption text-ink-tertiary">
                              Base URL：{selectedLlmModel.base_url}
                            </p>
                          </>
                        )}

                        <div>
                          <label
                            htmlFor="llm-api-key"
                            className="text-small font-medium text-ink-soft"
                          >
                            API Key
                          </label>
                          <Input
                            id="llm-api-key"
                            aria-label="模型 API Key"
                            type="password"
                            autoComplete="off"
                            value={llmDirectKey}
                            disabled={llmSaving}
                            onChange={(e) => setLlmDirectKey(e.target.value)}
                            placeholder={
                              llm.mode === "direct" && llm.api_key_set
                                ? `已保存 ${llm.api_key}（留空不修改）`
                                : "粘贴供应商 API Key"
                            }
                            className="mt-1.5"
                          />
                        </div>
                        <p className="text-[11px] leading-relaxed text-ink-tertiary">
                          直连费用由供应商账户结算，不扣竹渐积分；API Key 仅保存在本机 tina.env，不回传云端。
                        </p>
                        <div className="flex items-center gap-2">
                          <Button
                            type="button"
                            onClick={() => void saveDirectModel()}
                            disabled={llmSaving || !selectedLlmModel}
                          >
                            {llmSaving ? "保存中…" : "保存并切换"}
                          </Button>
                          {llm.mode === "direct" && (
                            <span className="text-caption text-ink-tertiary">当前使用中</span>
                          )}
                        </div>
                      </div>
                    ) : llm.mode === "direct" ? (
                      <div>
                        <Button
                          type="button"
                          variant="outline"
                          onClick={() => void saveGatewayModel()}
                          disabled={llmSaving}
                        >
                          {llmSaving ? "保存中…" : "保存并切回云端网关"}
                        </Button>
                      </div>
                    ) : null}
                  </div>
                )}
              </SettingsGroup>
              <SettingsGroup
                id="recognition"
                title="MinerU 备用识别引擎"
                description="识别设置保存后写入 config.yml。"
              >
                {loading ? (
                  <p className="text-body text-ink-soft">加载中…</p>
                ) : (
                  <div className="space-y-4">
                    <div className="flex items-center justify-between gap-4 py-1">
                      <div className="min-w-0">
                        <div className="text-[14px] font-medium text-ink">扫描件优先走竹渐云端网关 OCR</div>
                        <p className="mt-0.5 text-caption text-ink-soft">
                          云端网关 OCR 不扣积分，单文件上限 200MB，大文件自动按约 30MB / 50 页分段上传。每日页数上限以云端网关配额为准。网关关闭或不可用时使用下方 MinerU 配置。
                        </p>
                      </div>
                      <Switch
                        checked={mineruGatewayOcr}
                        disabled={savingMineru}
                        onCheckedChange={setMineruGatewayOcr}
                        aria-label="扫描件用云端 OCR"
                      />
                    </div>

                    <div>
                      <div className="text-small text-ink-soft mb-1.5 font-medium">MinerU 兜底方式</div>
                      <div className="inline-flex w-fit max-w-full overflow-x-auto items-center gap-0.5 p-1 rounded-full bg-paper-2 border border-line-light">
                        {(
                          [
                            { value: "local" as const, label: "本地 mineru-api" },
                            { value: "cloud" as const, label: "云端 mineru.net" },
                          ] as const
                        ).map((opt) => (
                          <button
                            key={opt.value}
                            type="button"
                            aria-pressed={mineruMode === opt.value}
                            disabled={savingMineru}
                            onClick={() => setMineruMode(opt.value)}
                            className={cn(
                              "h-8 px-3.5 whitespace-nowrap shrink-0 rounded-full text-caption font-medium transition-fine focus-ring",
                              mineruMode === opt.value
                                ? "bg-surface text-primary ring-1 ring-line-light"
                                : "text-ink-soft can-hover:hover:text-ink",
                            )}
                          >
                            {opt.label}
                          </button>
                        ))}
                      </div>
                    </div>

                    <div>
                      <div className="text-small text-ink-soft mb-1.5 font-medium">PDF 解析策略</div>
                      <div className="inline-flex w-fit max-w-full overflow-x-auto items-center gap-0.5 p-1 rounded-full bg-paper-2 border border-line-light">
                        {(
                          [
                            { value: "smart" as const, label: "智能（可疑走 MinerU）" },
                            { value: "all" as const, label: "全部 PDF 走 MinerU" },
                            { value: "scanned_only" as const, label: "仅扫描件" },
                          ] as const
                        ).map((opt) => (
                          <button
                            key={opt.value}
                            type="button"
                            aria-pressed={mineruPolicy === opt.value}
                            disabled={savingMineru}
                            onClick={() => setMineruPolicy(opt.value)}
                            className={cn(
                              "h-8 px-3.5 whitespace-nowrap shrink-0 rounded-full text-caption font-medium transition-fine focus-ring",
                              mineruPolicy === opt.value
                                ? "bg-surface text-primary ring-1 ring-line-light"
                                : "text-ink-soft can-hover:hover:text-ink",
                            )}
                          >
                            {opt.label}
                          </button>
                        ))}
                      </div>
                      <p className="text-caption text-ink-soft mt-1.5">
                        公式/结构缺失的文本型 PDF（数学、理工卷子）在「智能」下会自动改用 MinerU（强制 OCR）转成带 LaTeX 的解析稿。
                      </p>
                    </div>

                    {mineruMode === "cloud" ? (
                      <div className="space-y-4">
                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                          <Field label="API Token">
                            <Input
                              type="password"
                              autoComplete="off"
                              value={mineruToken}
                              onChange={(e) => setMineruToken(e.target.value)}
                              placeholder="在 mineru.net API 管理页创建"
                            />
                          </Field>
                          <Field label="API 地址">
                            <Input
                              value={mineruBase}
                              onChange={(e) => setMineruBase(e.target.value)}
                              placeholder="https://mineru.net"
                            />
                          </Field>
                        </div>
                        <div>
                          <div className="text-small text-ink-soft mb-1.5 font-medium">模型版本</div>
                          <div className="inline-flex w-fit max-w-full overflow-x-auto items-center gap-0.5 p-1 rounded-full bg-paper-2 border border-line-light">
                            {(
                              [
                                { value: "vlm" as const, label: "vlm（推荐）" },
                                { value: "pipeline" as const, label: "pipeline" },
                              ] as const
                            ).map((opt) => (
                              <button
                                key={opt.value}
                                type="button"
                                aria-pressed={mineruModel === opt.value}
                                disabled={savingMineru}
                                onClick={() => setMineruModel(opt.value)}
                                className={cn(
                                  "h-8 px-3.5 whitespace-nowrap shrink-0 rounded-full text-caption font-medium transition-fine focus-ring",
                                  mineruModel === opt.value
                                    ? "bg-surface text-primary ring-1 ring-line-light"
                                    : "text-ink-soft can-hover:hover:text-ink",
                                )}
                              >
                                {opt.label}
                              </button>
                            ))}
                          </div>
                        </div>
                      </div>
                    ) : (
                      <div className="border-l-2 border-line-strong pl-4 py-1 space-y-2.5">
                        <p className="text-small text-ink-soft">
                          本地模式不需要 Token：按需才拉起 <span className="font-mono text-ink">mineru-api</span>（无任务不启动），空闲自动释放。
                        </p>
                        <div className="text-small text-ink">
                          MinerU 状态：
                          {mineruInstalled
                            ? mineruAvailable
                              ? "已安装 · 运行中"
                              : "已安装 · 未运行（按需启动）"
                            : "未安装"}
                        </div>
                        {mineruInstallDir ? (
                          <div className="text-caption text-ink-disabled break-all">
                            安装目录：{mineruInstallDir}
                          </div>
                        ) : null}
                        <div className="flex flex-wrap gap-2">
                          <Button
                            variant="secondary"
                            size="sm"
                            onClick={() => void startMineruInstall()}
                            disabled={mineruBusy || mineruInstalling}
                          >
                            {mineruInstalling
                              ? "安装中…"
                              : mineruInstalled
                                ? "重新安装 MinerU"
                                : "一键安装 MinerU（独立环境）"}
                          </Button>
                          <Button
                            variant="ghost"
                            size="sm"
                            onClick={() => void releaseMineru()}
                            disabled={mineruBusy}
                          >
                            释放进程
                          </Button>
                        </div>
                        {mineruLog.length > 0 ? (
                          <pre className="max-h-40 overflow-auto text-caption text-ink-soft bg-surface border border-line-light rounded-md p-2.5 whitespace-pre-wrap">
                            {mineruLog.slice(-12).join("\n")}
                          </pre>
                        ) : null}
                      </div>
                    )}

                    <div className="flex flex-wrap items-center justify-between gap-2">
                      {mineruConfigPath ? (
                        <p className="text-caption text-ink-disabled break-all">配置文件：{mineruConfigPath}</p>
                      ) : <span />}
                      <Button
                        variant="secondary"
                        size="sm"
                        disabled={loading || savingMineru}
                        onClick={() => void saveMineru()}
                      >
                        {savingMineru ? "保存中…" : "保存 MinerU 配置"}
                      </Button>
                    </div>
                  </div>
                )}
              </SettingsGroup>
                  <SettingsRow
                    title="Tina 工作规则"
                    desc="查看 Tina 怎样辅导、出题和判断答案"
                    control={<ChevronRight className="w-4 h-4 text-ink-disabled" strokeWidth={1.9} />}
                    onClick={() => navigate("/settings/prompts")}
                  />
              <SettingsGroup title="本地与云端服务地址">
                <div className="divide-y divide-line-light">
                  <SettingsRow
                    icon={server.ok ? Wifi : WifiOff}
                    title="本地后端地址"
                    desc={apiBase || "默认本机服务"}
                    control={
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        onClick={() => navigate("/setup")}
                      >
                        重新配置
                      </Button>
                    }
                  />
                  {zhixu?.base_url ? (
                    <SettingsRow
                      icon={Server}
                      title="云端服务地址"
                      desc={zhixu.base_url}
                      control={<span className="text-caption text-ink-disabled">服务端配置</span>}
                    />
                  ) : null}
                  <SettingsRow
                    icon={server.ok ? Wifi : WifiOff}
                    title="连接状态"
                    desc={server.message || "检测中…"}
                    control={
                      server.ok ? <Badge variant="success">正常</Badge> : <Badge variant="neutral">异常</Badge>
                    }
                  />
                </div>
              </SettingsGroup>
            </div>
          )}
        </div>
      </div>
    </AppShell>
  )
}

function CloudAccountRows() {
  const navigate = useNavigate()
  const [pointsDescription, setPointsDescription] = useState<string | null>()
  const [storage, setStorage] = useState<Awaited<ReturnType<typeof authApi.storage>> | null>()
  const [storageOpen, setStorageOpen] = useState(false)

  const refreshStorage = useCallback(async () => {
    try {
      setStorage(await authApi.storage())
    } catch {
      setStorage(null)
    }
  }, [])

  useEffect(() => {
    let cancelled = false
    const loadPoints = async () => {
      try {
        const data = await authApi.points()
        if (cancelled) return
        setPointsDescription(formatPointsSettingsDescription(data))
      } catch {
        if (!cancelled) setPointsDescription(null)
      }
    }
    const loadStorage = async () => {
      try {
        const data = await authApi.storage()
        if (!cancelled) setStorage(data)
      } catch {
        if (!cancelled) setStorage(null)
      }
    }
    void loadPoints()
    void loadStorage()
    return () => {
      cancelled = true
    }
  }, [])

  return (
    <>
      <SettingsRow
        icon={Coins}
        title="积分余额"
        desc={pointsDescription === undefined ? "加载中…" : pointsDescription ?? "积分信息不可用"}
        control={
          <Button
            type="button"
            variant="secondary"
            size="sm"
            className="max-md:min-h-11 max-md:min-w-11"
            onClick={() => navigate("/points")}
          >
            做任务领积分
          </Button>
        }
      />
      <SettingsRow
        icon={HardDrive}
        title="云端存储空间"
        desc={
          storage
            ? `${formatStorage(storage.used_bytes)} / ${formatStorage(storage.limit_bytes)}`
            : storage === undefined ? "加载中…" : "存储信息不可用"
        }
        control={
          <Button
            type="button"
            variant="secondary"
            size="sm"
            className="max-md:min-h-11 max-md:min-w-11"
            onClick={() => setStorageOpen(true)}
          >
            管理存储
          </Button>
        }
      />
      <StorageDialog open={storageOpen} onOpenChange={setStorageOpen} onChanged={refreshStorage} />
    </>
  )
}

function formatStorage(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B"
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(1)} GB`
  if (bytes >= 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(1)} MB`
  if (bytes >= 1024) return `${Math.round(bytes / 1024)} KB`
  return `${bytes} B`
}

function SettingsGroup(props: React.ComponentProps<typeof SettingsSection>) {
  return <SettingsSection {...props} nested />
}

function SettingsSection({
  id,
  nested = false,
  title,
  badge,
  description,
  children,
}: {
  id?: string
  nested?: boolean
  title: string
  badge?: React.ReactNode
  description?: string
  children: React.ReactNode
}) {
  const Heading = nested ? "h3" : "h2"
  return (
    <section id={id} className={cn("scroll-mt-6", nested ? "py-4" : "py-6 first:pt-2")}>
      <div className="mb-4">
        <div className="flex items-center gap-2">
          <Heading className={cn("font-semibold text-ink", nested ? "text-[14px]" : "text-[16px]")}>{title}</Heading>
          {badge}
        </div>
        {description ? <p className="mt-1 text-caption text-ink-soft">{description}</p> : null}
      </div>
      {children}
    </section>
  )
}

/** 时间戳 → 「2025-01-02 09:30」；解析不了就原样显示 */
function formatSyncTime(value?: string | null): string {
  if (!value) return ""
  const d = new Date(value)
  if (Number.isNaN(d.getTime())) return value
  const pad = (n: number) => String(n).padStart(2, "0")
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

/** 上次同步时间 = pull / push 里更晚的那个 */
function latestSyncTime(status: ZhixuSyncStatus | null): string {
  if (!status) return ""
  const candidates = [status.last_pull_at, status.last_push_at].filter(
    (v): v is string => !!v,
  )
  if (candidates.length === 0) return ""
  const parsed = candidates
    .map((raw) => ({ raw, ts: new Date(raw).getTime() }))
    .filter((item) => Number.isFinite(item.ts))
    .sort((a, b) => b.ts - a.ts)
  return formatSyncTime(parsed.length > 0 ? parsed[0].raw : candidates[0])
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <label className="block text-small text-ink-soft mb-1.5 font-medium">{label}</label>
      {children}
    </div>
  )
}
