import { useCallback, useEffect, useRef, useState } from "react"
import { Check, RefreshCw, ShieldCheck, TriangleAlert } from "lucide-react"
import { authApi } from "@/lib/api"
import { humanizeError } from "@/lib/errors"
import { cn } from "@/lib/utils"

export interface HumanCaptchaValue {
  id: string
  /** 选中的图片下标，升序逗号分隔，如 "0,4,7" */
  answer: string
}

interface Tile {
  index: number
  image_data_url: string
}

interface Props {
  scene: "login" | "register"
  onChange: (value: HumanCaptchaValue) => void
  /** 递增即换一组新题（提交失败后旧题已作废） */
  resetKey?: number
  /** 放在弹层里时隐藏内部标题（弹层自带标题） */
  hideLabel?: boolean
}

/**
 * 本地选图人机验证（Steam 风格九宫格）：
 * 按提示选出所有包含目标物体（如自行车、公交车）的图片，可多选。
 * 题目由本地后端生成，答案只在后端校验，一次一验。
 */
export function HumanCaptcha({ scene, onChange, resetKey = 0, hideLabel = false }: Props) {
  const onChangeRef = useRef(onChange)
  onChangeRef.current = onChange
  const [tiles, setTiles] = useState<Tile[]>([])
  const [prompt, setPrompt] = useState("")
  const [captchaId, setCaptchaId] = useState("")
  const [selected, setSelected] = useState<number[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState("")

  const fetchCaptcha = useCallback(async () => {
    setLoading(true)
    setError("")
    setSelected([])
    setTiles([])
    setPrompt("")
    setCaptchaId("")
    onChangeRef.current({ id: "", answer: "" })
    try {
      const res = await authApi.captcha(scene)
      const id = String(res?.captcha_id || "")
      const nextTiles = Array.isArray(res?.tiles)
        ? res.tiles
            .filter((tile) => tile && typeof tile.image_data_url === "string")
            .map((tile, i) => ({
              index: Number.isInteger(tile.index) ? Number(tile.index) : i,
              image_data_url: String(tile.image_data_url),
            }))
            .sort((a, b) => a.index - b.index)
        : []
      if (!id || nextTiles.length === 0) {
        setError("人机验证题目获取失败，请点击「换一组」重试")
        return
      }
      setCaptchaId(id)
      setTiles(nextTiles)
      setPrompt(String(res?.prompt || "请选择所有符合条件的图片"))
      onChangeRef.current({ id, answer: "" })
    } catch (err) {
      setError(humanizeError(err, { context: "auth" }).message || "人机验证题目获取失败，请点击「换一组」重试")
    } finally {
      setLoading(false)
    }
  }, [scene])

  useEffect(() => {
    void fetchCaptcha()
  }, [fetchCaptcha, resetKey])

  const toggleTile = (index: number) => {
    if (loading || !captchaId) return
    const next = selected.includes(index)
      ? selected.filter((item) => item !== index)
      : [...selected, index]
    setSelected(next)
    const answer = [...next].sort((a, b) => a - b).join(",")
    onChangeRef.current({ id: captchaId, answer })
  }

  return (
    <div className="space-y-2.5">
      {!hideLabel && (
        <div className="flex items-center gap-1.5 text-caption text-ink-soft">
          <ShieldCheck className="w-3.5 h-3.5" strokeWidth={2} />
          人机验证（选图）
        </div>
      )}

      <div className="flex items-center justify-between gap-2">
        <p className="min-h-[1.25rem] text-small font-medium leading-snug text-ink-primary">
          {prompt || (loading ? "正在加载题目…" : "请完成人机验证")}
        </p>
        <button
          type="button"
          onClick={() => void fetchCaptcha()}
          disabled={loading}
          aria-label="换一组图片"
          className="flex shrink-0 items-center gap-1 rounded-xs px-1.5 py-1 text-[11px] text-ink-soft transition-colors hover:text-sea disabled:opacity-40"
        >
          <RefreshCw className={cn("h-3.5 w-3.5", loading && "animate-spin")} strokeWidth={2} />
          换一组
        </button>
      </div>

      {loading ? (
        <div className="grid grid-cols-3 gap-2" aria-hidden="true">
          {Array.from({ length: 9 }).map((_, i) => (
            <div key={i} className="aspect-square animate-pulse rounded-sm border border-line-soft bg-paper-2" />
          ))}
        </div>
      ) : tiles.length > 0 ? (
        <div className="grid grid-cols-3 gap-2" role="group" aria-label="选图人机验证">
          {tiles.map((tile) => {
            const isSelected = selected.includes(tile.index)
            return (
              <button
                type="button"
                key={tile.index}
                aria-label={`图片 ${tile.index + 1}`}
                aria-pressed={isSelected}
                onClick={() => toggleTile(tile.index)}
                className={cn(
                  "relative aspect-square overflow-hidden rounded-sm border-2 bg-canvas transition-all",
                  isSelected
                    ? "border-sea ring-2 ring-sea/30"
                    : "border-line-soft can-hover:hover:border-line-strong",
                )}
              >
                <img
                  src={tile.image_data_url}
                  alt=""
                  draggable={false}
                  className="pointer-events-none h-full w-full select-none object-cover"
                />
                {isSelected && (
                  <span className="absolute right-1 top-1 flex h-5 w-5 items-center justify-center rounded-full bg-sea text-action-foreground shadow-xs">
                    <Check className="h-3 w-3" strokeWidth={3} />
                  </span>
                )}
              </button>
            )
          })}
        </div>
      ) : (
        <div className="flex min-h-[140px] items-center justify-center rounded-sm border border-line-soft bg-paper-2 px-3 text-center text-caption text-ink-tertiary">
          暂时没有拿到图片，请点击右上角「换一组」重试
        </div>
      )}

      <p className="text-[11px] leading-relaxed text-ink-tertiary">
        选出所有包含提示物体的图片（可多选），选好后点确认提交 · 看不清可以点「换一组」
      </p>

      {error && (
        <p className="flex items-start gap-1.5 text-[11px] leading-relaxed text-danger">
          <TriangleAlert className="w-3.5 h-3.5 mt-px shrink-0" strokeWidth={2} />
          {error}
        </p>
      )}
    </div>
  )
}
