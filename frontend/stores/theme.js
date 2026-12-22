import { defineStore } from 'pinia'
import { computed, ref, watch } from 'vue'

import {
  BASE_SURFACE_STORAGE_KEY,
  DEFAULT_BASE_SURFACE,
  DEFAULT_FOLLOW_SYSTEM_REDUCED_TRANSPARENCY,
  DEFAULT_KEY_LIQUIDITY,
  FOLLOW_SYSTEM_REDUCED_TRANSPARENCY_STORAGE_KEY,
  KEY_LIQUIDITY_STORAGE_KEY,
  applyAppearanceTokens,
  readStoredBaseSurface,
  readStoredFollowSystemReducedTransparency,
  readStoredKeyLiquidity,
  validateBaseSurface,
  validateFollowSystemReducedTransparency,
  validateKeyLiquidity,
  writeStoredBaseSurface,
  writeStoredFollowSystemReducedTransparency,
  writeStoredKeyLiquidity,
} from '~/lib/ui-appearance'
import {
  UI_THEME_DARK,
  UI_THEME_KEY,
  UI_THEME_LIGHT,
  applyUiTheme,
  normalizeUiTheme,
  readUiTheme,
  writeUiTheme,
} from '~/lib/ui-theme'

const REDUCED_TRANSPARENCY_QUERY = '(prefers-reduced-transparency: reduce)'
const REDUCED_MOTION_QUERY = '(prefers-reduced-motion: reduce)'

const getDesktopApi = () => {
  if (typeof window === 'undefined') return null
  return window.wechatDesktop || null
}

const subscribeMediaQuery = (query, onChange) => {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    onChange(false)
    return null
  }
  let mql
  try {
    mql = window.matchMedia(query)
  } catch {
    onChange(false)
    return null
  }
  if (!mql) {
    onChange(false)
    return null
  }
  onChange(Boolean(mql.matches))
  const handler = (event) => {
    onChange(Boolean(event?.matches ?? mql.matches))
  }
  if (typeof mql.addEventListener === 'function') {
    mql.addEventListener('change', handler)
    return () => {
      try { mql.removeEventListener('change', handler) } catch {}
    }
  }
  if (typeof mql.addListener === 'function') {
    mql.addListener(handler)
    return () => {
      try { mql.removeListener(handler) } catch {}
    }
  }
  return null
}

export const useThemeStore = defineStore('theme', () => {
  const theme = ref(UI_THEME_LIGHT)
  const initialized = ref(false)

  const baseSurface = ref(DEFAULT_BASE_SURFACE)
  const keyLiquidity = ref(DEFAULT_KEY_LIQUIDITY)
  const followSystemReducedTransparency = ref(DEFAULT_FOLLOW_SYSTEM_REDUCED_TRANSPARENCY)
  const appearanceError = ref(null)
  const appearanceErrorRevisions = ref({
    baseSurface: 0,
    keyLiquidity: 0,
    followSystemReducedTransparency: 0,
  })
  const appearanceErrorClearCount = ref(0)
  const reducedTransparency = ref(false)
  const reducedMotion = ref(false)
  const desktopMaterialStatus = ref(null)
  const isMediaPreviewWindow = ref(false)
  const isSoftwareCompositing = ref(false)

  let baseSurfaceLoadError = null
  let keyLiquidityLoadError = null
  let followSystemReducedTransparencyLoadError = null
  let baseSurfaceRuntimeError = null
  let keyLiquidityRuntimeError = null
  let followSystemReducedTransparencyRuntimeError = null
  let desktopMaterialStatusError = null
  let desktopMaterialSyncError = null
  let desktopMaterialStatusSeq = 0
  const desktopMaterialSyncSeq = ref(0)
  let persistedBaseSurface = DEFAULT_BASE_SURFACE
  let persistedKeyLiquidity = DEFAULT_KEY_LIQUIDITY
  let persistedFollowSystemReducedTransparency = DEFAULT_FOLLOW_SYSTEM_REDUCED_TRANSPARENCY
  let hasUnpersistedBaseSurface = false
  let hasUnpersistedKeyLiquidity = false
  let hasUnpersistedFollowSystemReducedTransparency = false
  let detachReducedTransparency = null
  let detachReducedMotion = null

  const syncAppearanceError = () => {
    const messages = [
      desktopMaterialSyncError,
      desktopMaterialStatusError,
      baseSurfaceRuntimeError,
      baseSurfaceLoadError,
      keyLiquidityRuntimeError,
      keyLiquidityLoadError,
      followSystemReducedTransparencyRuntimeError,
      followSystemReducedTransparencyLoadError,
    ].filter(Boolean)
    appearanceError.value = messages.length > 0 ? messages.join('；') : null
  }

  const isDark = computed(() => theme.value === UI_THEME_DARK)

  const reducedTransparencyApplied = computed(() => (
    reducedTransparency.value && followSystemReducedTransparency.value
  ))

  const effectiveBaseSurface = computed(() => (
    reducedTransparencyApplied.value || isMediaPreviewWindow.value ? 'solid' : baseSurface.value
  ))

  const effectiveKeyLiquidity = computed(() => (
    reducedTransparencyApplied.value ? 0 : keyLiquidity.value
  ))

  const useNativeMica = computed(() => (
    effectiveBaseSurface.value === 'clear'
    && !reducedTransparency.value
    && desktopMaterialStatus.value?.supported === true
    && desktopMaterialStatus.value?.mode === 'mica'
  ))

  const showAmbientBackdrop = computed(() => (
    effectiveBaseSurface.value === 'clear'
    && !isMediaPreviewWindow.value
    && !useNativeMica.value
  ))

  const syncCompositorAttribute = () => {
    if (!process.client || typeof document === 'undefined') return
    const sw = getDesktopApi()?.isSoftwareCompositing === true
    isSoftwareCompositing.value = sw
    if (sw) {
      document.documentElement.setAttribute('data-compositor', 'software')
    } else {
      document.documentElement.removeAttribute('data-compositor')
    }
  }

  const applyAppearance = () => {
    if (!process.client || typeof document === 'undefined') return
    syncCompositorAttribute()
    applyAppearanceTokens(document, {
      theme: theme.value,
      baseSurface: effectiveBaseSurface.value,
      keyLiquidity: effectiveKeyLiquidity.value,
      isMediaPreviewWindow: isMediaPreviewWindow.value,
    })
  }

  const applyTheme = () => {
    if (!process.client || typeof document === 'undefined') return
    applyUiTheme(theme.value)
    applyAppearance()
  }

  const setTheme = (nextTheme) => {
    theme.value = normalizeUiTheme(nextTheme, UI_THEME_LIGHT)
    writeUiTheme(theme.value)
    applyTheme()
  }

  const set = (nextTheme) => {
    setTheme(nextTheme)
  }

  const toggleTheme = () => {
    setTheme(isDark.value ? UI_THEME_LIGHT : UI_THEME_DARK)
  }

  const toggle = () => {
    toggleTheme()
  }

  const refreshDesktopMaterialStatus = async () => {
    if (!process.client) return null
    const api = getDesktopApi()
    if (typeof api?.getWindowMaterialStatus !== 'function' || api?.isMediaPreviewWindow) {
      return null
    }
    const statusSeq = ++desktopMaterialStatusSeq
    try {
      const status = await api.getWindowMaterialStatus()
      if (statusSeq === desktopMaterialStatusSeq) {
        desktopMaterialStatus.value = status && typeof status === 'object' ? status : null
        desktopMaterialStatusError = null
        syncAppearanceError()
      }
      return desktopMaterialStatus.value
    } catch (err) {
      if (statusSeq === desktopMaterialStatusSeq) {
        desktopMaterialStatusError = `读取桌面窗口材质状态失败：${err?.message || String(err)}`
        syncAppearanceError()
      }
      throw err
    }
  }

  const setBaseSurface = (surface, { persist = true } = {}) => {
    let validated
    try {
      validated = validateBaseSurface(surface)
    } catch (err) {
      baseSurfaceRuntimeError = err?.message || '底层面板配置无效'
      appearanceErrorRevisions.value.baseSurface += 1
      syncAppearanceError()
      throw err
    }

    const previous = baseSurface.value
    if (!hasUnpersistedBaseSurface) {
      persistedBaseSurface = previous
    }
    baseSurface.value = validated

    if (persist && process.client) {
      try {
        writeStoredBaseSurface(validated)
      } catch (err) {
        baseSurface.value = persistedBaseSurface
        hasUnpersistedBaseSurface = false
        baseSurfaceRuntimeError = `保存底层面板配置失败：${err?.message || String(err)}`
        appearanceErrorRevisions.value.baseSurface += 1
        syncAppearanceError()
        applyAppearance()
        throw err
      }
      persistedBaseSurface = validated
      hasUnpersistedBaseSurface = false
      baseSurfaceLoadError = null
      baseSurfaceRuntimeError = null
      syncAppearanceError()
    } else if (persist) {
      persistedBaseSurface = validated
      hasUnpersistedBaseSurface = false
      baseSurfaceLoadError = null
      baseSurfaceRuntimeError = null
      syncAppearanceError()
    } else {
      hasUnpersistedBaseSurface = true
    }

    applyAppearance()

    const api = getDesktopApi()
    if (
      process.client
      && persist
      && typeof api?.setWindowBaseSurface === 'function'
      && !api?.isSessionWindow
      && !api?.isForwardWindow
      && !api?.isMediaPreviewWindow
    ) {
      const syncSeq = ++desktopMaterialSyncSeq.value
      return Promise.resolve()
        .then(() => api.setWindowBaseSurface(validated))
        .then((result) => {
          if (result && typeof result === 'object' && result.ok === false) {
            throw new Error(String(result.error || '').trim() || '桌面窗口材质同步返回失败状态')
          }
          if (syncSeq !== desktopMaterialSyncSeq.value) return result
          if (result && typeof result === 'object') {
            desktopMaterialStatus.value = {
              supported: Boolean(result.supported),
              platform: desktopMaterialStatus.value?.platform || api.platform || '',
              mode: result.appliedMaterial === 'mica' ? 'mica' : 'none',
              baseSurface: validated,
            }
          }
          desktopMaterialSyncError = null
          syncAppearanceError()
          return result
        })
        .catch((err) => {
          if (syncSeq === desktopMaterialSyncSeq.value) {
            appearanceErrorRevisions.value.baseSurface += 1
            desktopMaterialSyncError = `同步桌面窗口材质失败：${err?.message || String(err)}`
            syncAppearanceError()
          }
          throw err
        })
    }

    return Promise.resolve({ ok: true, baseSurface: validated })
  }

  const setKeyLiquidity = (value, { persist = true } = {}) => {
    let validated
    try {
      validated = validateKeyLiquidity(value)
    } catch (err) {
      keyLiquidityRuntimeError = err?.message || '交互键质感配置无效'
      appearanceErrorRevisions.value.keyLiquidity += 1
      syncAppearanceError()
      throw err
    }

    const previous = keyLiquidity.value
    if (!hasUnpersistedKeyLiquidity) {
      persistedKeyLiquidity = previous
    }
    keyLiquidity.value = validated

    if (persist && process.client) {
      try {
        writeStoredKeyLiquidity(validated)
      } catch (err) {
        keyLiquidity.value = persistedKeyLiquidity
        hasUnpersistedKeyLiquidity = false
        keyLiquidityRuntimeError = `保存交互键质感配置失败：${err?.message || String(err)}`
        appearanceErrorRevisions.value.keyLiquidity += 1
        syncAppearanceError()
        applyAppearance()
        throw err
      }
      persistedKeyLiquidity = validated
      hasUnpersistedKeyLiquidity = false
      keyLiquidityLoadError = null
      keyLiquidityRuntimeError = null
      syncAppearanceError()
    } else if (persist) {
      persistedKeyLiquidity = validated
      hasUnpersistedKeyLiquidity = false
      keyLiquidityLoadError = null
      keyLiquidityRuntimeError = null
      syncAppearanceError()
    } else {
      hasUnpersistedKeyLiquidity = true
    }

    applyAppearance()
    return validated
  }

  const setFollowSystemReducedTransparency = (value, { persist = true } = {}) => {
    let validated
    try {
      validated = validateFollowSystemReducedTransparency(value)
    } catch (err) {
      followSystemReducedTransparencyRuntimeError = err?.message || '跟随系统降低透明度配置无效'
      appearanceErrorRevisions.value.followSystemReducedTransparency += 1
      syncAppearanceError()
      throw err
    }

    const previous = followSystemReducedTransparency.value
    if (!hasUnpersistedFollowSystemReducedTransparency) {
      persistedFollowSystemReducedTransparency = previous
    }
    followSystemReducedTransparency.value = validated

    if (persist && process.client) {
      try {
        writeStoredFollowSystemReducedTransparency(validated)
      } catch (err) {
        followSystemReducedTransparency.value = persistedFollowSystemReducedTransparency
        hasUnpersistedFollowSystemReducedTransparency = false
        followSystemReducedTransparencyRuntimeError = `保存跟随系统降低透明度配置失败：${err?.message || String(err)}`
        appearanceErrorRevisions.value.followSystemReducedTransparency += 1
        syncAppearanceError()
        applyAppearance()
        throw err
      }
      persistedFollowSystemReducedTransparency = validated
      hasUnpersistedFollowSystemReducedTransparency = false
      followSystemReducedTransparencyLoadError = null
      followSystemReducedTransparencyRuntimeError = null
      syncAppearanceError()
    } else if (persist) {
      persistedFollowSystemReducedTransparency = validated
      hasUnpersistedFollowSystemReducedTransparency = false
      followSystemReducedTransparencyLoadError = null
      followSystemReducedTransparencyRuntimeError = null
      syncAppearanceError()
    } else {
      hasUnpersistedFollowSystemReducedTransparency = true
    }

    applyAppearance()
    return validated
  }

  const setMediaPreviewMode = (flag) => {
    isMediaPreviewWindow.value = Boolean(flag)
    applyAppearance()
  }

  const clearAppearanceError = () => {
    baseSurfaceLoadError = null
    keyLiquidityLoadError = null
    followSystemReducedTransparencyLoadError = null
    baseSurfaceRuntimeError = null
    keyLiquidityRuntimeError = null
    followSystemReducedTransparencyRuntimeError = null
    desktopMaterialStatusError = null
    desktopMaterialSyncError = null
    appearanceError.value = null
    appearanceErrorClearCount.value += 1
  }

  const loadStoredAppearance = () => {
    const surfaceResult = readStoredBaseSurface()
    baseSurface.value = surfaceResult.value
    persistedBaseSurface = surfaceResult.value
    hasUnpersistedBaseSurface = false
    baseSurfaceLoadError = surfaceResult.error

    const liquidityResult = readStoredKeyLiquidity()
    keyLiquidity.value = liquidityResult.value
    persistedKeyLiquidity = liquidityResult.value
    hasUnpersistedKeyLiquidity = false
    keyLiquidityLoadError = liquidityResult.error

    const followReducedResult = readStoredFollowSystemReducedTransparency()
    followSystemReducedTransparency.value = followReducedResult.value
    persistedFollowSystemReducedTransparency = followReducedResult.value
    hasUnpersistedFollowSystemReducedTransparency = false
    followSystemReducedTransparencyLoadError = followReducedResult.error

    syncAppearanceError()
  }

  const syncFromStorage = (key) => {
    if (!process.client) return
    const syncAll = key === undefined || key === null || key === ''
    let changed = false

    if (syncAll || key === UI_THEME_KEY) {
      theme.value = readUiTheme(UI_THEME_LIGHT)
      changed = true
    }
    if (syncAll || key === BASE_SURFACE_STORAGE_KEY) {
      const surfaceResult = readStoredBaseSurface()
      baseSurface.value = surfaceResult.value
      persistedBaseSurface = surfaceResult.value
      hasUnpersistedBaseSurface = false
      baseSurfaceLoadError = surfaceResult.error
      changed = true
    }
    if (syncAll || key === KEY_LIQUIDITY_STORAGE_KEY) {
      const liquidityResult = readStoredKeyLiquidity()
      keyLiquidity.value = liquidityResult.value
      persistedKeyLiquidity = liquidityResult.value
      hasUnpersistedKeyLiquidity = false
      keyLiquidityLoadError = liquidityResult.error
      changed = true
    }
    if (syncAll || key === FOLLOW_SYSTEM_REDUCED_TRANSPARENCY_STORAGE_KEY) {
      const followReducedResult = readStoredFollowSystemReducedTransparency()
      followSystemReducedTransparency.value = followReducedResult.value
      persistedFollowSystemReducedTransparency = followReducedResult.value
      hasUnpersistedFollowSystemReducedTransparency = false
      followSystemReducedTransparencyLoadError = followReducedResult.error
      changed = true
    }

    if (changed) {
      syncAppearanceError()
      applyTheme()
    }
  }

  watch(reducedTransparency, () => {
    if (initialized.value) {
      applyAppearance()
    }
  }, { flush: 'sync' })

  const bindAccessibilityMediaQueries = () => {
    if (typeof detachReducedTransparency === 'function') {
      detachReducedTransparency()
      detachReducedTransparency = null
    }
    if (typeof detachReducedMotion === 'function') {
      detachReducedMotion()
      detachReducedMotion = null
    }

    detachReducedTransparency = subscribeMediaQuery(REDUCED_TRANSPARENCY_QUERY, (matches) => {
      reducedTransparency.value = matches
    })

    detachReducedMotion = subscribeMediaQuery(REDUCED_MOTION_QUERY, (matches) => {
      reducedMotion.value = matches
    })
  }

  // 只在客户端落地：SidebarRail 在 setup 里就调用 init()，服务端渲染时也会跑到。
  // 之前这里会在 SSR 阶段把 initialized 置为 true 并序列化进 Pinia payload，
  // 客户端 hydrate 后 init() 直接走「已初始化」分支，把默认的浅色套上去，
  // localStorage 里存的 dark 永远读不到 —— 结果就是带侧边栏的页面深色模式全部失效。
  // 现在改成客户端每次都以 localStorage 为准，多次调用也幂等。
  const init = () => {
    if (!process.client) return
    const api = getDesktopApi()
    if (api?.isMediaPreviewWindow === true) {
      isMediaPreviewWindow.value = true
    }

    theme.value = readUiTheme(theme.value)
    loadStoredAppearance()
    bindAccessibilityMediaQueries()

    initialized.value = true
    applyTheme()

    if (typeof api?.getWindowMaterialStatus === 'function' && !api?.isMediaPreviewWindow) {
      refreshDesktopMaterialStatus().catch(() => {})
    }
  }

  return {
    theme,
    initialized,
    isDark,
    baseSurface,
    keyLiquidity,
    followSystemReducedTransparency,
    appearanceError,
    appearanceErrorRevisions,
    appearanceErrorClearCount,
    reducedTransparency,
    reducedTransparencyApplied,
    reducedMotion,
    desktopMaterialStatus,
    desktopMaterialSyncSeq: computed(() => desktopMaterialSyncSeq.value),
    isMediaPreviewWindow,
    isSoftwareCompositing,
    effectiveBaseSurface,
    effectiveKeyLiquidity,
    useNativeMica,
    showAmbientBackdrop,
    init,
    set,
    toggle,
    setTheme,
    toggleTheme,
    applyTheme,
    setBaseSurface,
    setKeyLiquidity,
    setFollowSystemReducedTransparency,
    refreshDesktopMaterialStatus,
    syncFromStorage,
    setMediaPreviewMode,
    clearAppearanceError,
  }
})
