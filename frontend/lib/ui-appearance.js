export const BASE_SURFACE_STORAGE_KEY = 'ui.appearance.baseSurface'
export const KEY_LIQUIDITY_STORAGE_KEY = 'ui.appearance.keyLiquidity'
export const FOLLOW_SYSTEM_REDUCED_TRANSPARENCY_STORAGE_KEY = 'ui.appearance.followSystemReducedTransparency'

export const DEFAULT_BASE_SURFACE = 'clear'
export const DEFAULT_KEY_LIQUIDITY = 88
export const DEFAULT_FOLLOW_SYSTEM_REDUCED_TRANSPARENCY = false

export const BASE_SURFACE_OPTIONS = Object.freeze(['clear', 'solid'])

export const KEY_LIQUIDITY_PRESETS = Object.freeze([
  Object.freeze({ id: 'frosted', label: '哑光磨砂', value: 10 }),
  Object.freeze({ id: 'translucent', label: '温润半透', value: 55 }),
  Object.freeze({ id: 'liquid', label: '★ 液态玻璃', value: 88 }),
])

const KEY_LIQUIDITY_STRING_PATTERN = /^(?:0|[1-9]\d?|100)$/

const lerp = (start, end, t) => start + (end - start) * t

const resolveStorage = (storage) => {
  if (storage !== undefined) return storage
  if (typeof localStorage !== 'undefined') return localStorage
  return null
}

export const validateBaseSurface = (value) => {
  if (typeof value !== 'string') {
    throw new TypeError('底层面板配置无效：必须是 "clear" 或 "solid" 字符串')
  }
  if (!BASE_SURFACE_OPTIONS.includes(value)) {
    throw new RangeError(`底层面板配置无效：不支持的值 "${value}"，仅支持 "clear" 或 "solid"`)
  }
  return value
}

export const validateKeyLiquidity = (value) => {
  if (typeof value === 'number') {
    if (!Number.isFinite(value) || !Number.isInteger(value) || value < 0 || value > 100) {
      throw new RangeError(`交互键质感配置无效：数值 ${String(value)} 必须为 0 到 100 的整数`)
    }
    return value === 0 ? 0 : value
  }
  if (typeof value === 'string') {
    const trimmed = value.trim()
    if (!KEY_LIQUIDITY_STRING_PATTERN.test(trimmed)) {
      throw new RangeError(`交互键质感配置无效："${value}" 必须为 0 到 100 的整数`)
    }
    return Number(trimmed)
  }
  throw new TypeError('交互键质感配置无效：必须为 0 到 100 的整数')
}

export const validateFollowSystemReducedTransparency = (value) => {
  if (typeof value === 'boolean') return value
  if (typeof value === 'string') {
    const trimmed = value.trim()
    if (trimmed === 'true') return true
    if (trimmed === 'false') return false
    throw new RangeError(`跟随系统降低透明度配置无效："${value}" 必须为 "true" 或 "false"`)
  }
  throw new TypeError('跟随系统降低透明度配置无效：必须为布尔值或 "true"/"false" 字符串')
}

export const describeKeyLiquidity = (keyLiquidity) => {
  const value = validateKeyLiquidity(keyLiquidity)
  if (value <= 25) return `${value}% · 哑光磨砂键`
  if (value <= 68) return `${value}% · 温润半透玻璃`
  return `${value}% · 晶透液态玻璃`
}

export const readStoredBaseSurface = (storage) => {
  const targetStorage = resolveStorage(storage)
  if (!targetStorage || typeof targetStorage.getItem !== 'function') {
    return { value: DEFAULT_BASE_SURFACE, error: null, raw: null }
  }
  let raw
  try {
    raw = targetStorage.getItem(BASE_SURFACE_STORAGE_KEY)
  } catch (err) {
    return {
      value: DEFAULT_BASE_SURFACE,
      error: `读取底层面板配置失败：${err?.message || String(err)}`,
      raw: null,
    }
  }
  if (raw === null || raw === undefined) {
    return { value: DEFAULT_BASE_SURFACE, error: null, raw: null }
  }
  try {
    const value = validateBaseSurface(raw)
    return { value, error: null, raw }
  } catch {
    return {
      value: DEFAULT_BASE_SURFACE,
      error: `底层面板配置已损坏（原值 "${String(raw)}" 无效），当前临时按默认「通透底板」显示，请重新选择以修复。`,
      raw,
    }
  }
}

export const readStoredKeyLiquidity = (storage) => {
  const targetStorage = resolveStorage(storage)
  if (!targetStorage || typeof targetStorage.getItem !== 'function') {
    return { value: DEFAULT_KEY_LIQUIDITY, error: null, raw: null }
  }
  let raw
  try {
    raw = targetStorage.getItem(KEY_LIQUIDITY_STORAGE_KEY)
  } catch (err) {
    return {
      value: DEFAULT_KEY_LIQUIDITY,
      error: `读取交互键质感配置失败：${err?.message || String(err)}`,
      raw: null,
    }
  }
  if (raw === null || raw === undefined) {
    return { value: DEFAULT_KEY_LIQUIDITY, error: null, raw: null }
  }
  try {
    const value = validateKeyLiquidity(raw)
    return { value, error: null, raw }
  } catch {
    return {
      value: DEFAULT_KEY_LIQUIDITY,
      error: `交互键质感配置已损坏（原值 "${String(raw)}" 不是 0–100 的整数），当前临时按默认 ${DEFAULT_KEY_LIQUIDITY}% 显示，请重新调节以修复。`,
      raw,
    }
  }
}

export const readStoredFollowSystemReducedTransparency = (storage) => {
  const targetStorage = resolveStorage(storage)
  if (!targetStorage || typeof targetStorage.getItem !== 'function') {
    return { value: DEFAULT_FOLLOW_SYSTEM_REDUCED_TRANSPARENCY, error: null, raw: null }
  }
  let raw
  try {
    raw = targetStorage.getItem(FOLLOW_SYSTEM_REDUCED_TRANSPARENCY_STORAGE_KEY)
  } catch (err) {
    return {
      value: DEFAULT_FOLLOW_SYSTEM_REDUCED_TRANSPARENCY,
      error: `读取跟随系统降低透明度配置失败：${err?.message || String(err)}`,
      raw: null,
    }
  }
  if (raw === null || raw === undefined) {
    return { value: DEFAULT_FOLLOW_SYSTEM_REDUCED_TRANSPARENCY, error: null, raw: null }
  }
  try {
    const value = validateFollowSystemReducedTransparency(raw)
    return { value, error: null, raw }
  } catch {
    return {
      value: DEFAULT_FOLLOW_SYSTEM_REDUCED_TRANSPARENCY,
      error: `跟随系统降低透明度配置已损坏（原值 "${String(raw)}" 无效），当前临时按默认「不跟随系统」处理，请重新切换以修复。`,
      raw,
    }
  }
}

export const writeStoredBaseSurface = (value, storage) => {
  const validated = validateBaseSurface(value)
  const targetStorage = resolveStorage(storage)
  if (targetStorage && typeof targetStorage.setItem === 'function') {
    targetStorage.setItem(BASE_SURFACE_STORAGE_KEY, validated)
  }
  return validated
}

export const writeStoredKeyLiquidity = (value, storage) => {
  const validated = validateKeyLiquidity(value)
  const targetStorage = resolveStorage(storage)
  if (targetStorage && typeof targetStorage.setItem === 'function') {
    targetStorage.setItem(KEY_LIQUIDITY_STORAGE_KEY, String(validated))
  }
  return validated
}

export const writeStoredFollowSystemReducedTransparency = (value, storage) => {
  const validated = validateFollowSystemReducedTransparency(value)
  const targetStorage = resolveStorage(storage)
  if (targetStorage && typeof targetStorage.setItem === 'function') {
    targetStorage.setItem(FOLLOW_SYSTEM_REDUCED_TRANSPARENCY_STORAGE_KEY, String(validated))
  }
  return validated
}

export const computeKeyGlassVars = (keyLiquidity, theme = 'light') => {
  const validated = validateKeyLiquidity(keyLiquidity)
  const isDark = String(theme || 'light').trim().toLowerCase() === 'dark'
  const t = validated / 100
  const softwareBgFactor = (1 - t) * (1 - t)

  const keyBlur = Math.round(lerp(24, 7, t))
  const keySat = Math.round(lerp(110, 225, t))
  const keyBright = lerp(1.0, 1.07, t).toFixed(2)
  const keyContrast = lerp(1.0, 1.06, t).toFixed(2)
  const sheenOpacity = lerp(0.06, 0.96, t).toFixed(2)
  const grainOpacity = lerp(0.048, 0.004, t).toFixed(3)

  if (!isDark) {
    const fillTop = lerp(0.94, 0.44, t).toFixed(2)
    const fillMid = lerp(0.9, 0.14, t).toFixed(2)
    const fillBot = lerp(0.88, 0.24, t).toFixed(2)
    const accTop = lerp(0.96, 0.56, t).toFixed(2)
    const accMid = lerp(0.88, 0.26, t).toFixed(2)
    const accBot = lerp(0.82, 0.34, t).toFixed(2)

    const refractRing = `rgba(18, 152, 102, ${lerp(0.14, 0.3, t).toFixed(2)})`
    const keyShadow =
      `0 ${Math.round(lerp(4, 12, t))}px ${Math.round(lerp(12, 28, t))}px rgba(14, 114, 82, ${lerp(0.07, 0.22, t).toFixed(2)}), `
      + `0 2px 6px rgba(12, 70, 52, ${lerp(0.06, 0.12, t).toFixed(2)}), `
      + `inset 0 ${lerp(1, 2.2, t).toFixed(1)}px 1px rgba(255, 255, 255, ${lerp(0.55, 1.0, t).toFixed(2)}), `
      + `inset 1.5px 0 1px rgba(255, 255, 255, ${lerp(0.3, 0.78, t).toFixed(2)}), `
      + `inset -1px 0 1px rgba(255, 255, 255, ${lerp(0.15, 0.52, t).toFixed(2)}), `
      + `inset 0 -2px 4px rgba(16, 126, 90, ${lerp(0.04, 0.18, t).toFixed(2)})`
    const keyShadowAccent =
      `${keyShadow}, 0 0 ${Math.round(lerp(4, 14, t))}px rgba(18, 152, 102, ${lerp(0.06, 0.18, t).toFixed(2)})`
    const sendBg = `linear-gradient(155deg, rgba(38, 198, 134, ${lerp(0.98, 0.72, t).toFixed(2)}) 0%, rgba(14, 134, 88, ${lerp(1.0, 0.8, t).toFixed(2)}) 100%)`
    const sendShadow =
      `0 ${Math.round(lerp(4, 10, t))}px ${Math.round(lerp(12, 22, t))}px rgba(16, 142, 94, ${lerp(0.2, 0.36, t).toFixed(2)}), `
      + `inset 0 ${lerp(1, 2, t).toFixed(1)}px 1px rgba(255, 255, 255, ${lerp(0.38, 0.72, t).toFixed(2)}), `
      + `inset 0 -2px 3px rgba(6, 72, 48, ${lerp(0.16, 0.26, t).toFixed(2)})`
    const aiPillBg = `linear-gradient(155deg, rgba(255, 246, 232, ${lerp(0.94, 0.44, t).toFixed(2)}) 0%, rgba(255, 218, 174, ${lerp(0.86, 0.3, t).toFixed(2)}) 100%)`
    const softwareBg = `rgba(240, 250, 246, ${lerp(0.04, 0.86, softwareBgFactor).toFixed(2)})`
    const softwareBgAccent = `rgba(212, 246, 231, ${lerp(0.06, 0.8, softwareBgFactor).toFixed(2)})`

    return {
      '--key-blur': `${keyBlur}px`,
      '--key-sat': `${keySat}%`,
      '--key-bright': keyBright,
      '--key-contrast': keyContrast,
      '--key-sheen-opacity': sheenOpacity,
      '--key-grain-opacity': grainOpacity,
      '--key-fill': `linear-gradient(160deg, rgba(255,255,255,${fillTop}) 0%, rgba(255,255,255,${fillMid}) 52%, rgba(206,246,232,${fillBot}) 100%)`,
      '--key-fill-accent': `linear-gradient(155deg, rgba(255,255,255,${accTop}) 0%, rgba(212,248,234,${accMid}) 54%, rgba(142,232,198,${accBot}) 100%)`,
      '--key-software-bg': softwareBg,
      '--key-software-bg-accent': softwareBgAccent,
      '--key-border': `rgba(255, 255, 255, ${lerp(0.68, 0.98, t).toFixed(2)})`,
      '--key-border-accent': refractRing,
      '--key-refract-ring': refractRing,
      '--key-shadow': keyShadow,
      '--key-shadow-accent': keyShadowAccent,
      '--key-send-bg': sendBg,
      '--send-bg': sendBg,
      '--key-send-shadow': sendShadow,
      '--send-shadow': sendShadow,
      '--ai-pill-bg': aiPillBg,
    }
  }

  const fillTop = lerp(0.92, 0.34, t).toFixed(2)
  const fillMid = lerp(0.88, 0.16, t).toFixed(2)
  const fillBot = lerp(0.86, 0.24, t).toFixed(2)
  const accTop = lerp(0.86, 0.48, t).toFixed(2)
  const accBot = lerp(0.92, 0.32, t).toFixed(2)

  const refractRing = `rgba(76, 218, 156, ${lerp(0.12, 0.36, t).toFixed(2)})`
  const keyShadow =
    `0 ${Math.round(lerp(5, 14, t))}px ${Math.round(lerp(14, 32, t))}px rgba(0, 0, 0, ${lerp(0.32, 0.56, t).toFixed(2)}), `
    + `0 0 ${Math.round(lerp(4, 18, t))}px rgba(48, 204, 140, ${lerp(0.04, 0.24, t).toFixed(2)}), `
    + `inset 0 ${lerp(1, 2, t).toFixed(1)}px 1px rgba(255, 255, 255, ${lerp(0.12, 0.44, t).toFixed(2)}), `
    + `inset 1px 0 1px rgba(255, 255, 255, ${lerp(0.06, 0.22, t).toFixed(2)}), `
    + 'inset 0 -2px 4px rgba(0, 0, 0, 0.32)'
  const keyShadowAccent =
    `${keyShadow}, 0 0 ${Math.round(lerp(6, 20, t))}px rgba(76, 218, 156, ${lerp(0.08, 0.26, t).toFixed(2)})`
  const sendBg = `linear-gradient(155deg, rgba(44, 188, 130, ${lerp(0.95, 0.66, t).toFixed(2)}) 0%, rgba(18, 128, 86, ${lerp(0.98, 0.74, t).toFixed(2)}) 100%)`
  const sendShadow =
    `0 ${Math.round(lerp(5, 11, t))}px ${Math.round(lerp(14, 24, t))}px rgba(6, 72, 48, ${lerp(0.32, 0.52, t).toFixed(2)}), `
    + `0 0 ${Math.round(lerp(4, 16, t))}px rgba(44, 198, 134, ${lerp(0.08, 0.26, t).toFixed(2)}), `
    + `inset 0 ${lerp(1, 2, t).toFixed(1)}px 1px rgba(210, 255, 235, ${lerp(0.24, 0.52, t).toFixed(2)}), `
    + 'inset 0 -2px 3px rgba(0, 0, 0, 0.34)'
  const aiPillBg = `linear-gradient(155deg, rgba(112, 76, 36, ${lerp(0.82, 0.38, t).toFixed(2)}) 0%, rgba(64, 48, 30, ${lerp(0.86, 0.28, t).toFixed(2)}) 100%)`
  const softwareBg = `rgba(22, 36, 31, ${lerp(0.06, 0.88, softwareBgFactor).toFixed(2)})`
  const softwareBgAccent = `rgba(24, 70, 52, ${lerp(0.08, 0.82, softwareBgFactor).toFixed(2)})`

  return {
    '--key-blur': `${keyBlur}px`,
    '--key-sat': `${keySat}%`,
    '--key-bright': keyBright,
    '--key-contrast': keyContrast,
    '--key-sheen-opacity': sheenOpacity,
    '--key-grain-opacity': grainOpacity,
    '--key-fill': `linear-gradient(160deg, rgba(52,78,68,${fillTop}) 0%, rgba(28,46,40,${fillMid}) 52%, rgba(42,84,68,${fillBot}) 100%)`,
    '--key-fill-accent': `linear-gradient(155deg, rgba(64,136,108,${accTop}) 0%, rgba(24,84,62,${accBot}) 100%)`,
    '--key-software-bg': softwareBg,
    '--key-software-bg-accent': softwareBgAccent,
    '--key-border': `rgba(216, 255, 238, ${lerp(0.12, 0.42, t).toFixed(2)})`,
    '--key-border-accent': refractRing,
    '--key-refract-ring': refractRing,
    '--key-shadow': keyShadow,
    '--key-shadow-accent': keyShadowAccent,
    '--key-send-bg': sendBg,
    '--send-bg': sendBg,
    '--key-send-shadow': sendShadow,
    '--send-shadow': sendShadow,
    '--ai-pill-bg': aiPillBg,
  }
}

export const applyAppearanceTokens = (
  doc,
  {
    theme = 'light',
    baseSurface = DEFAULT_BASE_SURFACE,
    keyLiquidity = DEFAULT_KEY_LIQUIDITY,
    isMediaPreviewWindow = false,
  } = {},
) => {
  const effectiveSurface = isMediaPreviewWindow ? 'solid' : validateBaseSurface(baseSurface)
  const vars = computeKeyGlassVars(keyLiquidity, theme)
  const root = doc?.documentElement
  if (!root) {
    return { baseSurface: effectiveSurface, vars }
  }
  root.dataset.baseSurface = effectiveSurface
  for (const [name, val] of Object.entries(vars)) {
    root.style.setProperty(name, val)
  }
  return { baseSurface: effectiveSurface, vars }
}
