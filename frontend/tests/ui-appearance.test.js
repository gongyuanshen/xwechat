import { readFileSync } from 'node:fs'
import { fileURLToPath, URL as NodeURL } from 'node:url'
import { compileStyle, parse as parseSfc } from '@vue/compiler-sfc'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  BASE_SURFACE_OPTIONS,
  BASE_SURFACE_STORAGE_KEY,
  DEFAULT_BASE_SURFACE,
  DEFAULT_FOLLOW_SYSTEM_REDUCED_TRANSPARENCY,
  DEFAULT_KEY_LIQUIDITY,
  FOLLOW_SYSTEM_REDUCED_TRANSPARENCY_STORAGE_KEY,
  KEY_LIQUIDITY_PRESETS,
  KEY_LIQUIDITY_STORAGE_KEY,
  applyAppearanceTokens,
  computeKeyGlassVars,
  describeKeyLiquidity,
  readStoredBaseSurface,
  readStoredFollowSystemReducedTransparency,
  readStoredKeyLiquidity,
  validateBaseSurface,
  validateFollowSystemReducedTransparency,
  validateKeyLiquidity,
  writeStoredFollowSystemReducedTransparency,
} from '~/lib/ui-appearance'
import { UI_THEME_KEY } from '~/lib/ui-theme'
import { useThemeStore } from '~/stores/theme'

const createMockMatchMedia = (initialMatches = {}) => {
  const listeners = new Map()
  const state = { ...initialMatches }

  const matchMedia = vi.fn((query) => {
    const queryListeners = listeners.get(query) || new Set()
    listeners.set(query, queryListeners)
    return {
      media: query,
      get matches() {
        return Boolean(state[query])
      },
      addEventListener: vi.fn((event, cb) => {
        if (event === 'change') queryListeners.add(cb)
      }),
      removeEventListener: vi.fn((event, cb) => {
        if (event === 'change') queryListeners.delete(cb)
      }),
    }
  })

  const emit = (query, matches) => {
    state[query] = Boolean(matches)
    const queryListeners = listeners.get(query)
    if (!queryListeners) return
    for (const cb of [...queryListeners]) {
      cb({ matches: Boolean(matches), media: query })
    }
  }

  return { matchMedia, emit }
}

const originalMatchMedia = window.matchMedia

beforeEach(() => {
  process.client = true
  localStorage.clear()
  delete window.wechatDesktop
  document.documentElement.removeAttribute('data-theme')
  document.documentElement.removeAttribute('data-base-surface')
  document.documentElement.classList.remove('theme-dark')
  document.documentElement.style.cssText = ''
})

afterEach(() => {
  window.matchMedia = originalMatchMedia
  delete window.wechatDesktop
  delete process.client
  localStorage.clear()
  document.documentElement.removeAttribute('data-theme')
  document.documentElement.removeAttribute('data-base-surface')
  document.documentElement.classList.remove('theme-dark')
  document.documentElement.style.cssText = ''
  vi.restoreAllMocks()
})

describe('ui-appearance constants & strict validators', () => {
  it('exports the frozen contract constants and snap presets', () => {
    expect(BASE_SURFACE_STORAGE_KEY).toBe('ui.appearance.baseSurface')
    expect(KEY_LIQUIDITY_STORAGE_KEY).toBe('ui.appearance.keyLiquidity')
    expect(DEFAULT_BASE_SURFACE).toBe('clear')
    expect(DEFAULT_KEY_LIQUIDITY).toBe(88)
    expect(BASE_SURFACE_OPTIONS).toEqual(['clear', 'solid'])
    expect(KEY_LIQUIDITY_PRESETS).toEqual([
      { id: 'frosted', label: '哑光磨砂', value: 10 },
      { id: 'translucent', label: '温润半透', value: 55 },
      { id: 'liquid', label: '★ 液态玻璃', value: 88 },
    ])
  })

  it('strictly validates baseSurface and throws TypeError / RangeError on invalid input', () => {
    expect(validateBaseSurface('clear')).toBe('clear')
    expect(validateBaseSurface('solid')).toBe('solid')

    expect(() => validateBaseSurface(null)).toThrow(TypeError)
    expect(() => validateBaseSurface(undefined)).toThrow(TypeError)
    expect(() => validateBaseSurface(123)).toThrow(TypeError)
    expect(() => validateBaseSurface({})).toThrow(TypeError)

    expect(() => validateBaseSurface('')).toThrow(RangeError)
    expect(() => validateBaseSurface('frosted')).toThrow(RangeError)
    expect(() => validateBaseSurface('CLEAR')).toThrow(RangeError)
    expect(() => validateBaseSurface(' clear ')).toThrow(RangeError)
  })

  it('strictly validates keyLiquidity (0..100 integer or canonical trimmed integer string)', () => {
    expect(validateKeyLiquidity(0)).toBe(0)
    expect(validateKeyLiquidity(-0)).toBe(0)
    expect(validateKeyLiquidity(55)).toBe(55)
    expect(validateKeyLiquidity(88)).toBe(88)
    expect(validateKeyLiquidity(100)).toBe(100)
    expect(validateKeyLiquidity('0')).toBe(0)
    expect(validateKeyLiquidity(' 88 ')).toBe(88)
    expect(validateKeyLiquidity('100')).toBe(100)

    expect(() => validateKeyLiquidity(null)).toThrow(TypeError)
    expect(() => validateKeyLiquidity(undefined)).toThrow(TypeError)
    expect(() => validateKeyLiquidity(true)).toThrow(TypeError)
    expect(() => validateKeyLiquidity({})).toThrow(TypeError)

    for (const invalid of [-1, 101, 55.5, Number.NaN, Number.POSITIVE_INFINITY, '-1', '101', '55.5', '08', '', '  ', '88px', 'NaN']) {
      expect(() => validateKeyLiquidity(invalid)).toThrow(RangeError)
    }
  })

  it('formats liquidity descriptions across frosted, translucent, and liquid ranges', () => {
    expect(describeKeyLiquidity(10)).toBe('10% · 哑光磨砂键')
    expect(describeKeyLiquidity(55)).toBe('55% · 温润半透玻璃')
    expect(describeKeyLiquidity(88)).toBe('88% · 晶透液态玻璃')
  })
})

describe('ui-appearance storage readers', () => {
  it('returns defaults without error when storage keys are missing', () => {
    expect(readStoredBaseSurface(localStorage)).toEqual({ value: 'clear', error: null, raw: null })
    expect(readStoredKeyLiquidity(localStorage)).toEqual({ value: 88, error: null, raw: null })
  })

  it('reports corrupt storage values with clear Chinese errors WITHOUT overwriting raw storage', () => {
    localStorage.setItem(BASE_SURFACE_STORAGE_KEY, 'matte-glass')
    localStorage.setItem(KEY_LIQUIDITY_STORAGE_KEY, '88.5')

    const surfaceRes = readStoredBaseSurface(localStorage)
    expect(surfaceRes.value).toBe('clear')
    expect(surfaceRes.raw).toBe('matte-glass')
    expect(surfaceRes.error).toContain('matte-glass')
    expect(localStorage.getItem(BASE_SURFACE_STORAGE_KEY)).toBe('matte-glass')

    const liquidityRes = readStoredKeyLiquidity(localStorage)
    expect(liquidityRes.value).toBe(88)
    expect(liquidityRes.raw).toBe('88.5')
    expect(liquidityRes.error).toContain('88.5')
    expect(localStorage.getItem(KEY_LIQUIDITY_STORAGE_KEY)).toBe('88.5')
  })

  it('surfaces storage read exceptions instead of disguising them as empty defaults', () => {
    const failingStorage = {
      getItem: () => {
        throw new Error('storage blocked')
      },
    }
    const surfaceRes = readStoredBaseSurface(failingStorage)
    expect(surfaceRes.error).toContain('storage blocked')

    const liquidityRes = readStoredKeyLiquidity(failingStorage)
    expect(liquidityRes.error).toContain('storage blocked')
  })
})

describe('computeKeyGlassVars & applyAppearanceTokens optical interpolation', () => {
  const requiredVarKeys = [
    '--key-blur',
    '--key-sat',
    '--key-bright',
    '--key-contrast',
    '--key-sheen-opacity',
    '--key-grain-opacity',
    '--key-fill',
    '--key-fill-accent',
    '--key-border',
    '--key-border-accent',
    '--key-refract-ring',
    '--key-shadow',
    '--key-shadow-accent',
    '--key-send-bg',
    '--send-bg',
    '--key-send-shadow',
    '--send-shadow',
    '--ai-pill-bg',
  ]

  it.each([
    {
      liquidity: 0,
      blur: '24px',
      sat: '110%',
      bright: '1.00',
      contrast: '1.00',
      sheen: '0.06',
      grain: '0.048',
      lightFill: 'linear-gradient(160deg, rgba(255,255,255,0.94) 0%, rgba(255,255,255,0.90) 52%, rgba(206,246,232,0.88) 100%)',
      darkFill: 'linear-gradient(160deg, rgba(52,78,68,0.92) 0%, rgba(28,46,40,0.88) 52%, rgba(42,84,68,0.86) 100%)',
    },
    {
      liquidity: 55,
      blur: '15px',
      sat: '173%',
      bright: '1.04',
      contrast: '1.03',
      sheen: '0.55',
      grain: '0.024',
      lightFill: 'linear-gradient(160deg, rgba(255,255,255,0.67) 0%, rgba(255,255,255,0.48) 52%, rgba(206,246,232,0.53) 100%)',
      darkFill: 'linear-gradient(160deg, rgba(52,78,68,0.60) 0%, rgba(28,46,40,0.48) 52%, rgba(42,84,68,0.52) 100%)',
    },
    {
      liquidity: 88,
      blur: '9px',
      sat: '211%',
      bright: '1.06',
      contrast: '1.05',
      sheen: '0.85',
      grain: '0.009',
      lightFill: 'linear-gradient(160deg, rgba(255,255,255,0.50) 0%, rgba(255,255,255,0.23) 52%, rgba(206,246,232,0.32) 100%)',
      darkFill: 'linear-gradient(160deg, rgba(52,78,68,0.41) 0%, rgba(28,46,40,0.25) 52%, rgba(42,84,68,0.31) 100%)',
    },
    {
      liquidity: 100,
      blur: '7px',
      sat: '225%',
      bright: '1.07',
      contrast: '1.06',
      sheen: '0.96',
      grain: '0.004',
      lightFill: 'linear-gradient(160deg, rgba(255,255,255,0.44) 0%, rgba(255,255,255,0.14) 52%, rgba(206,246,232,0.24) 100%)',
      darkFill: 'linear-gradient(160deg, rgba(52,78,68,0.34) 0%, rgba(28,46,40,0.16) 52%, rgba(42,84,68,0.24) 100%)',
    },
  ])('computes exact reverse optical variables at keyLiquidity=$liquidity in light & dark themes', (spec) => {
    const lightVars = computeKeyGlassVars(spec.liquidity, 'light')
    const darkVars = computeKeyGlassVars(spec.liquidity, 'dark')

    for (const key of requiredVarKeys) {
      expect(lightVars[key]).toBeTruthy()
      expect(darkVars[key]).toBeTruthy()
    }

    for (const vars of [lightVars, darkVars]) {
      expect(vars['--key-blur']).toBe(spec.blur)
      expect(vars['--key-sat']).toBe(spec.sat)
      expect(vars['--key-bright']).toBe(spec.bright)
      expect(vars['--key-contrast']).toBe(spec.contrast)
      expect(vars['--key-sheen-opacity']).toBe(spec.sheen)
      expect(vars['--key-grain-opacity']).toBe(spec.grain)
    }

    expect(lightVars['--key-fill']).toBe(spec.lightFill)
    expect(darkVars['--key-fill']).toBe(spec.darkFill)
    expect(lightVars['--key-fill']).not.toBe(darkVars['--key-fill'])
    expect(lightVars['--key-border']).not.toBe(darkVars['--key-border'])
  })

  it('applies dataset.baseSurface and CSS vars to documentElement and forces solid for media preview window', () => {
    applyAppearanceTokens(document, {
      theme: 'light',
      baseSurface: 'clear',
      keyLiquidity: 88,
      isMediaPreviewWindow: false,
    })
    expect(document.documentElement.dataset.baseSurface).toBe('clear')
    expect(document.documentElement.style.getPropertyValue('--key-blur')).toBe('9px')
    expect(document.documentElement.style.getPropertyValue('--key-sat')).toBe('211%')

    applyAppearanceTokens(document, {
      theme: 'dark',
      baseSurface: 'clear',
      keyLiquidity: 100,
      isMediaPreviewWindow: true,
    })
    expect(document.documentElement.dataset.baseSurface).toBe('solid')
    expect(document.documentElement.style.getPropertyValue('--key-blur')).toBe('7px')
    expect(document.documentElement.style.getPropertyValue('--key-fill')).toContain('rgba(52,78,68,0.34)')
  })
})

describe('useThemeStore appearance engine & contracts', () => {
  it('initializes with clear/88 defaults on missing storage and preserves legacy theme API', () => {
    const mq = createMockMatchMedia()
    window.matchMedia = mq.matchMedia

    const store = useThemeStore()
    store.init()

    expect(store.initialized).toBe(true)
    expect(store.theme).toBe('light')
    expect(store.isDark).toBe(false)
    expect(store.baseSurface).toBe('clear')
    expect(store.keyLiquidity).toBe(88)
    expect(store.effectiveBaseSurface).toBe('clear')
    expect(store.effectiveKeyLiquidity).toBe(88)
    expect(store.appearanceError).toBeNull()
    expect(store.showAmbientBackdrop).toBe(true)
    expect(store.useNativeMica).toBe(false)
    expect(document.documentElement.dataset.theme).toBe('light')
    expect(document.documentElement.dataset.baseSurface).toBe('clear')
    expect(document.documentElement.style.getPropertyValue('--key-blur')).toBe('9px')

    store.toggleTheme()
    expect(store.theme).toBe('dark')
    expect(store.isDark).toBe(true)
    expect(document.documentElement.style.getPropertyValue('--key-fill')).toContain('rgba(52,78,68,0.41)')

    store.setTheme('light')
    expect(store.theme).toBe('light')
    store.toggle()
    expect(store.theme).toBe('dark')
    store.set('light')
    expect(store.theme).toBe('light')
  })

  it('surfaces corrupt storage errors on init without erasing stored values', () => {
    localStorage.setItem(BASE_SURFACE_STORAGE_KEY, 'broken-surface')
    localStorage.setItem(KEY_LIQUIDITY_STORAGE_KEY, '999')

    const store = useThemeStore()
    store.init()

    expect(store.baseSurface).toBe('clear')
    expect(store.keyLiquidity).toBe(88)
    expect(store.appearanceError).toContain('broken-surface')
    expect(localStorage.getItem(BASE_SURFACE_STORAGE_KEY)).toBe('broken-surface')
    expect(localStorage.getItem(KEY_LIQUIDITY_STORAGE_KEY)).toBe('999')

    // Fixing only baseSurface leaves the remaining keyLiquidity error visible
    store.setBaseSurface('solid')
    expect(store.appearanceError).toContain('999')
    expect(localStorage.getItem(BASE_SURFACE_STORAGE_KEY)).toBe('solid')

    // Fixing keyLiquidity clears appearanceError completely
    store.setKeyLiquidity(55)
    expect(store.appearanceError).toBeNull()
    expect(localStorage.getItem(KEY_LIQUIDITY_STORAGE_KEY)).toBe('55')
  })

  it('honors saved prefs by default under prefers-reduced-transparency and downgrades only when following system without mutating saved prefs', () => {
    const mq = createMockMatchMedia({
      '(prefers-reduced-transparency: reduce)': true,
      '(prefers-reduced-motion: reduce)': true,
    })
    window.matchMedia = mq.matchMedia

    localStorage.setItem(BASE_SURFACE_STORAGE_KEY, 'clear')
    localStorage.setItem(KEY_LIQUIDITY_STORAGE_KEY, '88')

    const store = useThemeStore()
    store.init()

    // Default followSystemReducedTransparency is false: OS state is reported honestly without downgrading app controls
    expect(store.reducedTransparency).toBe(true)
    expect(store.reducedMotion).toBe(true)
    expect(store.followSystemReducedTransparency).toBe(false)
    expect(store.reducedTransparencyApplied).toBe(false)
    expect(store.baseSurface).toBe('clear')
    expect(store.keyLiquidity).toBe(88)
    expect(store.effectiveBaseSurface).toBe('clear')
    expect(store.effectiveKeyLiquidity).toBe(88)
    expect(store.showAmbientBackdrop).toBe(true)
    expect(document.documentElement.dataset.baseSurface).toBe('clear')
    expect(document.documentElement.style.getPropertyValue('--key-blur')).toBe('9px')

    // Opting into followSystemReducedTransparency downgrades effective appearance WITHOUT mutating saved prefs
    store.setFollowSystemReducedTransparency(true)
    expect(store.reducedTransparencyApplied).toBe(true)
    expect(store.baseSurface).toBe('clear')
    expect(store.keyLiquidity).toBe(88)
    expect(store.effectiveBaseSurface).toBe('solid')
    expect(store.effectiveKeyLiquidity).toBe(0)
    expect(store.showAmbientBackdrop).toBe(false)
    expect(document.documentElement.dataset.baseSurface).toBe('solid')
    expect(document.documentElement.style.getPropertyValue('--key-blur')).toBe('24px')
    expect(localStorage.getItem(BASE_SURFACE_STORAGE_KEY)).toBe('clear')
    expect(localStorage.getItem(KEY_LIQUIDITY_STORAGE_KEY)).toBe('88')

    // System turns reduced-transparency back off dynamically
    mq.emit('(prefers-reduced-transparency: reduce)', false)
    expect(store.reducedTransparency).toBe(false)
    expect(store.reducedTransparencyApplied).toBe(false)
    expect(store.effectiveBaseSurface).toBe('clear')
    expect(store.effectiveKeyLiquidity).toBe(88)
    expect(document.documentElement.dataset.baseSurface).toBe('clear')
    expect(document.documentElement.style.getPropertyValue('--key-blur')).toBe('9px')
  })

  it('handles absent window.matchMedia safely', () => {
    window.matchMedia = undefined
    const store = useThemeStore()
    expect(() => store.init()).not.toThrow()
    expect(store.reducedTransparency).toBe(false)
    expect(store.reducedMotion).toBe(false)
  })

  it('forces solid mode and disables ambient backdrop & Mica when isMediaPreviewWindow is enabled', () => {
    const store = useThemeStore()
    store.init()
    store.desktopMaterialStatus = { supported: true, platform: 'win32', mode: 'mica', baseSurface: 'clear' }
    expect(store.useNativeMica).toBe(true)
    expect(store.showAmbientBackdrop).toBe(false)

    store.setMediaPreviewMode(true)
    expect(store.isMediaPreviewWindow).toBe(true)
    expect(store.effectiveBaseSurface).toBe('solid')
    expect(store.useNativeMica).toBe(false)
    expect(store.showAmbientBackdrop).toBe(false)
    expect(document.documentElement.dataset.baseSurface).toBe('solid')
  })

  it('enforces desktop IPC role boundary and surfaces IPC failures in appearanceError', async () => {
    const setWindowBaseSurface = vi.fn().mockResolvedValue({
      ok: true,
      appliedMaterial: 'none',
      supported: true,
    })
    const getWindowMaterialStatus = vi.fn().mockResolvedValue({
      supported: true,
      platform: 'win32',
      mode: 'mica',
      baseSurface: 'clear',
    })
    window.wechatDesktop = {
      platform: 'win32',
      getWindowMaterialStatus,
      setWindowBaseSurface,
    }

    const store = useThemeStore()
    store.init()
    await store.refreshDesktopMaterialStatus()
    expect(store.useNativeMica).toBe(true)
    expect(store.showAmbientBackdrop).toBe(false)

    await store.setBaseSurface('solid')
    expect(setWindowBaseSurface).toHaveBeenCalledWith('solid')
    expect(store.desktopMaterialStatus.mode).toBe('none')
    expect(store.useNativeMica).toBe(false)

    // IPC failure must surface to appearanceError and rethrow
    setWindowBaseSurface.mockRejectedValueOnce(new Error('DWM apply failed'))
    await expect(store.setBaseSurface('clear')).rejects.toThrow('DWM apply failed')
    expect(store.appearanceError).toContain('DWM apply failed')

    store.clearAppearanceError()
    expect(store.appearanceError).toBeNull()

    // Child windows MUST NEVER invoke setWindowBaseSurface
    setWindowBaseSurface.mockClear()
    for (const flag of ['isSessionWindow', 'isForwardWindow', 'isMediaPreviewWindow']) {
      window.wechatDesktop = { [flag]: true, setWindowBaseSurface }
      await store.setBaseSurface('solid')
      expect(setWindowBaseSurface).not.toHaveBeenCalled()
    }
  })

  it('syncs theme, baseSurface, and keyLiquidity via syncFromStorage without clobbering media preview', () => {
    const store = useThemeStore()
    store.init()

    localStorage.setItem(UI_THEME_KEY, 'dark')
    store.syncFromStorage(UI_THEME_KEY)
    expect(store.theme).toBe('dark')
    expect(document.documentElement.dataset.theme).toBe('dark')

    localStorage.setItem(BASE_SURFACE_STORAGE_KEY, 'solid')
    store.syncFromStorage(BASE_SURFACE_STORAGE_KEY)
    expect(store.baseSurface).toBe('solid')
    expect(document.documentElement.dataset.baseSurface).toBe('solid')

    localStorage.setItem(KEY_LIQUIDITY_STORAGE_KEY, '10')
    store.syncFromStorage(KEY_LIQUIDITY_STORAGE_KEY)
    expect(store.keyLiquidity).toBe(10)
    expect(document.documentElement.style.getPropertyValue('--key-blur')).toBe('22px')

    // Media preview window ignores baseSurface switch back to clear on DOM
    store.setMediaPreviewMode(true)
    localStorage.setItem(BASE_SURFACE_STORAGE_KEY, 'clear')
    store.syncFromStorage(BASE_SURFACE_STORAGE_KEY)
    expect(store.effectiveBaseSurface).toBe('solid')
    expect(document.documentElement.dataset.baseSurface).toBe('solid')
  })

  it('rejects invalid setBaseSurface / setKeyLiquidity inputs without mutating state or storage', () => {
    const store = useThemeStore()
    store.init()

    expect(() => store.setBaseSurface('invalid')).toThrow(RangeError)
    expect(store.baseSurface).toBe('clear')
    expect(localStorage.getItem(BASE_SURFACE_STORAGE_KEY)).toBeNull()
    expect(store.appearanceError).toBeTruthy()

    store.clearAppearanceError()
    expect(() => store.setKeyLiquidity(105)).toThrow(RangeError)
    expect(store.keyLiquidity).toBe(88)
    expect(localStorage.getItem(KEY_LIQUIDITY_STORAGE_KEY)).toBeNull()
    expect(store.appearanceError).toBeTruthy()
  })

  it('strictly validates and persists followSystemReducedTransparency without disguising corrupt or unreadable storage', () => {
    expect(FOLLOW_SYSTEM_REDUCED_TRANSPARENCY_STORAGE_KEY).toBe('ui.appearance.followSystemReducedTransparency')
    expect(DEFAULT_FOLLOW_SYSTEM_REDUCED_TRANSPARENCY).toBe(false)

    expect(validateFollowSystemReducedTransparency(true)).toBe(true)
    expect(validateFollowSystemReducedTransparency(false)).toBe(false)
    expect(validateFollowSystemReducedTransparency('true')).toBe(true)
    expect(validateFollowSystemReducedTransparency(' false ')).toBe(false)

    for (const badType of [null, undefined, 0, 1, {}, []]) {
      expect(() => validateFollowSystemReducedTransparency(badType)).toThrow(TypeError)
    }
    for (const badStr of ['', ' ', 'yes', 'no', '1', '0', 'TRUE', 'FALSE']) {
      expect(() => validateFollowSystemReducedTransparency(badStr)).toThrow(RangeError)
    }

    expect(readStoredFollowSystemReducedTransparency(localStorage)).toEqual({
      value: false,
      error: null,
      raw: null,
    })

    expect(writeStoredFollowSystemReducedTransparency(true, localStorage)).toBe(true)
    expect(localStorage.getItem(FOLLOW_SYSTEM_REDUCED_TRANSPARENCY_STORAGE_KEY)).toBe('true')
    expect(readStoredFollowSystemReducedTransparency(localStorage)).toEqual({
      value: true,
      error: null,
      raw: 'true',
    })

    expect(writeStoredFollowSystemReducedTransparency(false, localStorage)).toBe(false)
    expect(localStorage.getItem(FOLLOW_SYSTEM_REDUCED_TRANSPARENCY_STORAGE_KEY)).toBe('false')
    expect(readStoredFollowSystemReducedTransparency(localStorage)).toEqual({
      value: false,
      error: null,
      raw: 'false',
    })

    localStorage.setItem(FOLLOW_SYSTEM_REDUCED_TRANSPARENCY_STORAGE_KEY, 'sometimes')
    const corrupt = readStoredFollowSystemReducedTransparency(localStorage)
    expect(corrupt.value).toBe(false)
    expect(corrupt.raw).toBe('sometimes')
    expect(corrupt.error).toContain('sometimes')
    expect(corrupt.error).toContain('不跟随系统')
    expect(localStorage.getItem(FOLLOW_SYSTEM_REDUCED_TRANSPARENCY_STORAGE_KEY)).toBe('sometimes')

    const failingStorage = {
      getItem: () => {
        throw new Error('follow storage blocked')
      },
    }
    expect(readStoredFollowSystemReducedTransparency(failingStorage).error).toContain('follow storage blocked')
  })

  it('interpolates software-compositor key background vars with eased mid-range opacity from matte (0%) to translucent liquid glass (100%)', () => {
    const light0 = computeKeyGlassVars(0, 'light')
    const light50 = computeKeyGlassVars(50, 'light')
    const light88 = computeKeyGlassVars(88, 'light')
    const light100 = computeKeyGlassVars(100, 'light')
    const dark0 = computeKeyGlassVars(0, 'dark')
    const dark50 = computeKeyGlassVars(50, 'dark')
    const dark88 = computeKeyGlassVars(88, 'dark')
    const dark100 = computeKeyGlassVars(100, 'dark')

    expect(light0['--key-software-bg']).toBe('rgba(240, 250, 246, 0.86)')
    expect(light0['--key-software-bg-accent']).toBe('rgba(212, 246, 231, 0.80)')
    expect(light50['--key-software-bg']).toBe('rgba(240, 250, 246, 0.24)')
    expect(light50['--key-software-bg-accent']).toBe('rgba(212, 246, 231, 0.24)')
    expect(light88['--key-software-bg']).toBe('rgba(240, 250, 246, 0.05)')
    expect(light88['--key-software-bg-accent']).toBe('rgba(212, 246, 231, 0.07)')
    expect(light100['--key-software-bg']).toBe('rgba(240, 250, 246, 0.04)')
    expect(light100['--key-software-bg-accent']).toBe('rgba(212, 246, 231, 0.06)')

    expect(dark0['--key-software-bg']).toBe('rgba(22, 36, 31, 0.88)')
    expect(dark0['--key-software-bg-accent']).toBe('rgba(24, 70, 52, 0.82)')
    expect(dark50['--key-software-bg']).toBe('rgba(22, 36, 31, 0.27)')
    expect(dark50['--key-software-bg-accent']).toBe('rgba(24, 70, 52, 0.27)')
    expect(dark88['--key-software-bg']).toBe('rgba(22, 36, 31, 0.07)')
    expect(dark88['--key-software-bg-accent']).toBe('rgba(24, 70, 52, 0.09)')
    expect(dark100['--key-software-bg']).toBe('rgba(22, 36, 31, 0.06)')
    expect(dark100['--key-software-bg-accent']).toBe('rgba(24, 70, 52, 0.08)')

    // Mid-range composite opacity (fillMid over softwareBg) stays translucent rather than over-opaque
    const light50Composite = 0.52 + 0.24 * (1 - 0.52)
    expect(light50Composite).toBeLessThan(0.65)
    expect(light50Composite).toBeGreaterThan(0.55)

    applyAppearanceTokens(document, { theme: 'light', baseSurface: 'clear', keyLiquidity: 100 })
    expect(document.documentElement.style.getPropertyValue('--key-software-bg')).toBe('rgba(240, 250, 246, 0.04)')
    expect(document.documentElement.style.getPropertyValue('--key-software-bg-accent')).toBe('rgba(212, 246, 231, 0.06)')
  })

  it('defaults to independent in-app control under prefers-reduced-transparency, honors stored follow=true, uses ambient backdrop fallback on Win11, and syncs across storage', () => {
    const mq = createMockMatchMedia({
      '(prefers-reduced-transparency: reduce)': true,
    })
    window.matchMedia = mq.matchMedia

    localStorage.setItem(BASE_SURFACE_STORAGE_KEY, 'clear')
    localStorage.setItem(KEY_LIQUIDITY_STORAGE_KEY, '88')

    const store = useThemeStore()
    store.init()
    store.desktopMaterialStatus = { supported: true, platform: 'win32', mode: 'mica', baseSurface: 'clear' }

    // Default does NOT follow OS reduced transparency -> frosted ambient backdrop & 0..100 slider take effect immediately
    expect(store.followSystemReducedTransparency).toBe(false)
    expect(store.reducedTransparencyApplied).toBe(false)
    expect(store.effectiveBaseSurface).toBe('clear')
    expect(store.effectiveKeyLiquidity).toBe(88)
    // OS transparency is off so Win11 DWM Mica would be flat; fall back to built-in ambient backdrop
    expect(store.useNativeMica).toBe(false)
    expect(store.showAmbientBackdrop).toBe(true)
    expect(document.documentElement.dataset.baseSurface).toBe('clear')
    expect(document.documentElement.style.getPropertyValue('--key-blur')).toBe('9px')
    expect(document.documentElement.style.getPropertyValue('--key-software-bg')).toBe('rgba(240, 250, 246, 0.05)')

    // Slider extremes (0 = matte frosted, 100 = crystal liquid glass) take effect live
    store.setKeyLiquidity(0)
    expect(store.effectiveKeyLiquidity).toBe(0)
    expect(document.documentElement.style.getPropertyValue('--key-blur')).toBe('24px')
    expect(document.documentElement.style.getPropertyValue('--key-sheen-opacity')).toBe('0.06')
    expect(document.documentElement.style.getPropertyValue('--key-software-bg')).toBe('rgba(240, 250, 246, 0.86)')

    store.setKeyLiquidity(100)
    expect(store.effectiveKeyLiquidity).toBe(100)
    expect(document.documentElement.style.getPropertyValue('--key-blur')).toBe('7px')
    expect(document.documentElement.style.getPropertyValue('--key-sheen-opacity')).toBe('0.96')
    expect(document.documentElement.style.getPropertyValue('--key-software-bg')).toBe('rgba(240, 250, 246, 0.04)')

    // Explicitly opting into system follow locks effective state without erasing saved 100% keyLiquidity
    store.setFollowSystemReducedTransparency(true)
    expect(localStorage.getItem(FOLLOW_SYSTEM_REDUCED_TRANSPARENCY_STORAGE_KEY)).toBe('true')
    expect(store.reducedTransparencyApplied).toBe(true)
    expect(store.effectiveBaseSurface).toBe('solid')
    expect(store.effectiveKeyLiquidity).toBe(0)
    expect(store.keyLiquidity).toBe(100)
    expect(store.useNativeMica).toBe(false)
    expect(store.showAmbientBackdrop).toBe(false)
    expect(document.documentElement.dataset.baseSurface).toBe('solid')

    // Re-init respects previously persisted localStorage value ('true') instead of overwriting with new default false
    store.init()
    expect(store.followSystemReducedTransparency).toBe(true)
    expect(store.reducedTransparencyApplied).toBe(true)

    // Cross-window sync toggles follow back off and back on
    localStorage.setItem(FOLLOW_SYSTEM_REDUCED_TRANSPARENCY_STORAGE_KEY, 'false')
    store.syncFromStorage(FOLLOW_SYSTEM_REDUCED_TRANSPARENCY_STORAGE_KEY)
    expect(store.followSystemReducedTransparency).toBe(false)
    expect(store.reducedTransparencyApplied).toBe(false)
    expect(store.effectiveBaseSurface).toBe('clear')
    expect(store.effectiveKeyLiquidity).toBe(100)

    localStorage.setItem(FOLLOW_SYSTEM_REDUCED_TRANSPARENCY_STORAGE_KEY, 'true')
    store.syncFromStorage(FOLLOW_SYSTEM_REDUCED_TRANSPARENCY_STORAGE_KEY)
    expect(store.followSystemReducedTransparency).toBe(true)
    expect(store.reducedTransparencyApplied).toBe(true)
    expect(document.documentElement.dataset.baseSurface).toBe('solid')

    // When OS turns transparency back ON, native Win11 Mica resumes automatically
    mq.emit('(prefers-reduced-transparency: reduce)', false)
    expect(store.reducedTransparency).toBe(false)
    expect(store.effectiveBaseSurface).toBe('clear')
    expect(store.effectiveKeyLiquidity).toBe(100)
    expect(store.useNativeMica).toBe(true)
    expect(store.showAmbientBackdrop).toBe(false)
  })

  it('surfaces corrupt followSystemReducedTransparency on init and rolls back write failures', () => {
    localStorage.setItem(FOLLOW_SYSTEM_REDUCED_TRANSPARENCY_STORAGE_KEY, 'invalid-bool')
    const store = useThemeStore()
    store.init()

    expect(store.followSystemReducedTransparency).toBe(false)
    expect(store.appearanceError).toContain('invalid-bool')
    expect(localStorage.getItem(FOLLOW_SYSTEM_REDUCED_TRANSPARENCY_STORAGE_KEY)).toBe('invalid-bool')

    // Invalid argument throws and does not overwrite storage
    expect(() => store.setFollowSystemReducedTransparency('yes')).toThrow(RangeError)
    expect(store.followSystemReducedTransparency).toBe(false)
    expect(localStorage.getItem(FOLLOW_SYSTEM_REDUCED_TRANSPARENCY_STORAGE_KEY)).toBe('invalid-bool')

    // Storage setItem failure rolls back in-memory state and surfaces error
    const setItemSpy = vi.spyOn(localStorage, 'setItem').mockImplementationOnce(() => {
      throw new Error('quota exceeded')
    })
    expect(() => store.setFollowSystemReducedTransparency(true)).toThrow('quota exceeded')
    expect(store.followSystemReducedTransparency).toBe(false)
    expect(store.appearanceError).toContain('quota exceeded')
    setItemSpy.mockRestore()

    // Valid write fixes corrupt storage and clears error
    store.setFollowSystemReducedTransparency(true)
    expect(store.followSystemReducedTransparency).toBe(true)
    expect(store.appearanceError).toBeNull()
    expect(localStorage.getItem(FOLLOW_SYSTEM_REDUCED_TRANSPARENCY_STORAGE_KEY)).toBe('true')
  })

  it('applies dynamic software-compositor key-glass CSS variables from 0% matte to 100% liquid glass and aligns preview strip with main UI buttons in full cascade computed styles', () => {
    const tailwindCss = readFileSync(fileURLToPath(new NodeURL('../assets/css/tailwind.css', import.meta.url)), 'utf8')
    const keyGlassStart = tailwindCss.indexOf('  .key-glass {')
    const keyGlassEnd = tailwindCss.indexOf('.glass-modal-backdrop {', keyGlassStart)
    expect(keyGlassStart).toBeGreaterThanOrEqual(0)
    expect(keyGlassEnd).toBeGreaterThan(keyGlassStart)

    const styleEl = document.createElement('style')
    styleEl.textContent = tailwindCss.slice(keyGlassStart, keyGlassEnd)
    document.head.appendChild(styleEl)

    const createKeycapHost = () => {
      const host = document.createElement('div')
      const normalBtn = document.createElement('button')
      normalBtn.className = 'key-glass'
      const accentBtn = document.createElement('button')
      accentBtn.className = 'key-glass key-glass-accent'
      const sendBtn = document.createElement('button')
      sendBtn.className = 'key-send'

      const scrollBody = document.createElement('div')
      scrollBody.className = 'settings-scroll-body'
      const previewStrip = document.createElement('div')
      previewStrip.className = 'settings-keycap-preview-strip'
      const previewNormalBtn = document.createElement('button')
      previewNormalBtn.className = 'key-glass'
      const previewAccentBtn = document.createElement('button')
      previewAccentBtn.className = 'key-glass key-glass-accent'
      const previewSendBtn = document.createElement('button')
      previewSendBtn.className = 'key-send'
      previewStrip.append(previewNormalBtn, previewAccentBtn, previewSendBtn)
      scrollBody.appendChild(previewStrip)

      host.append(normalBtn, accentBtn, sendBtn, scrollBody)
      document.body.appendChild(host)
      return {
        host,
        normalBtn,
        accentBtn,
        sendBtn,
        previewNormalBtn,
        previewAccentBtn,
        previewSendBtn,
      }
    }

    try {
      document.documentElement.setAttribute('data-compositor', 'software')

      for (const [theme, specs] of [
        [
          'light',
          [
            { liquidity: 0, normalBg: 'rgba(240, 250, 246, 0.86)', accentBg: 'rgba(212, 246, 231, 0.80)' },
            { liquidity: 50, normalBg: 'rgba(240, 250, 246, 0.24)', accentBg: 'rgba(212, 246, 231, 0.24)' },
            { liquidity: 88, normalBg: 'rgba(240, 250, 246, 0.05)', accentBg: 'rgba(212, 246, 231, 0.07)' },
            { liquidity: 100, normalBg: 'rgba(240, 250, 246, 0.04)', accentBg: 'rgba(212, 246, 231, 0.06)' },
          ],
        ],
        [
          'dark',
          [
            { liquidity: 0, normalBg: 'rgba(22, 36, 31, 0.88)', accentBg: 'rgba(24, 70, 52, 0.82)' },
            { liquidity: 50, normalBg: 'rgba(22, 36, 31, 0.27)', accentBg: 'rgba(24, 70, 52, 0.27)' },
            { liquidity: 88, normalBg: 'rgba(22, 36, 31, 0.07)', accentBg: 'rgba(24, 70, 52, 0.09)' },
            { liquidity: 100, normalBg: 'rgba(22, 36, 31, 0.06)', accentBg: 'rgba(24, 70, 52, 0.08)' },
          ],
        ],
      ]) {
        if (theme === 'dark') document.documentElement.setAttribute('data-theme', 'dark')
        else document.documentElement.removeAttribute('data-theme')

        // Mount a fresh DOM host per theme so happy-dom re-matches html[data-compositor='software'][data-theme='dark'] rules
        const {
          host,
          normalBtn,
          accentBtn,
          sendBtn,
          previewNormalBtn,
          previewAccentBtn,
          previewSendBtn,
        } = createKeycapHost()
        try {
          // Verify CSS var fallbacks match the dark/light software rules even before inline JS vars are set
          document.documentElement.style.cssText = ''
          expect(window.getComputedStyle(normalBtn).backgroundColor).toBe(
            theme === 'dark' ? 'rgba(22, 36, 31, 0.07)' : 'rgba(240, 250, 246, 0.05)'
          )
          expect(window.getComputedStyle(accentBtn).backgroundColor).toBe(
            theme === 'dark' ? 'rgba(24, 70, 52, 0.09)' : 'rgba(212, 246, 231, 0.07)'
          )

          for (const spec of specs) {
            applyAppearanceTokens(document, { theme, baseSurface: 'clear', keyLiquidity: spec.liquidity })
            const mainNormalStyle = window.getComputedStyle(normalBtn)
            const mainAccentStyle = window.getComputedStyle(accentBtn)
            const mainSendStyle = window.getComputedStyle(sendBtn)
            const previewNormalStyle = window.getComputedStyle(previewNormalBtn)
            const previewAccentStyle = window.getComputedStyle(previewAccentBtn)
            const previewSendStyle = window.getComputedStyle(previewSendBtn)

            expect(mainNormalStyle.backgroundColor).toBe(spec.normalBg)
            expect(mainAccentStyle.backgroundColor).toBe(spec.accentBg)
            expect(previewNormalStyle.backgroundColor).toBe(mainNormalStyle.backgroundColor)
            expect(previewNormalStyle.backgroundImage).toBe(mainNormalStyle.backgroundImage)
            expect(previewNormalStyle.backdropFilter).toBe('none')
            expect(previewAccentStyle.backgroundColor).toBe(mainAccentStyle.backgroundColor)
            expect(previewAccentStyle.backgroundImage).toBe(mainAccentStyle.backgroundImage)
            expect(previewAccentStyle.backdropFilter).toBe('none')
            expect(previewSendStyle.backgroundColor).toBe(mainSendStyle.backgroundColor)
            expect(previewSendStyle.backgroundImage).toBe(mainSendStyle.backgroundImage)
            expect(previewSendStyle.backdropFilter).toBe('none')
          }
        } finally {
          host.remove()
        }
      }

      // Hardware compositing mode (fresh DOM host to avoid happy-dom cached computed styles):
      // preview strip re-enables backdrop-filter while plain scroll-body buttons keep it disabled
      document.documentElement.removeAttribute('data-compositor')
      document.documentElement.removeAttribute('data-theme')
      applyAppearanceTokens(document, { theme: 'light', baseSurface: 'clear', keyLiquidity: 88 })
      const gpuScrollBody = document.createElement('div')
      gpuScrollBody.className = 'settings-scroll-body'
      const gpuPlainBtn = document.createElement('button')
      gpuPlainBtn.className = 'key-glass'
      const gpuPreviewStrip = document.createElement('div')
      gpuPreviewStrip.className = 'settings-keycap-preview-strip'
      const gpuPreviewNormalBtn = document.createElement('button')
      gpuPreviewNormalBtn.className = 'key-glass'
      const gpuPreviewSendBtn = document.createElement('button')
      gpuPreviewSendBtn.className = 'key-send'
      gpuPreviewStrip.append(gpuPreviewNormalBtn, gpuPreviewSendBtn)
      gpuScrollBody.append(gpuPlainBtn, gpuPreviewStrip)
      document.body.append(gpuScrollBody)
      try {
        expect(window.getComputedStyle(gpuPlainBtn).backdropFilter).toBe('none')
        expect(window.getComputedStyle(gpuPreviewNormalBtn).backdropFilter).toContain('blur(9px)')
        expect(window.getComputedStyle(gpuPreviewSendBtn).backdropFilter).toContain('blur(9px)')
      } finally {
        gpuScrollBody.remove()
      }
    } finally {
      document.documentElement.removeAttribute('data-compositor')
      document.documentElement.removeAttribute('data-theme')
      styleEl.remove()
    }
  })

  it('keeps corrupt storage errors during non-persisted previews and rolls back previewed DOM/state on persist failure', () => {
    localStorage.setItem(KEY_LIQUIDITY_STORAGE_KEY, '999')
    localStorage.setItem(BASE_SURFACE_STORAGE_KEY, 'bad-surface')
    localStorage.setItem(FOLLOW_SYSTEM_REDUCED_TRANSPARENCY_STORAGE_KEY, 'maybe')

    const store = useThemeStore()
    store.init()
    expect(store.keyLiquidity).toBe(88)
    expect(store.appearanceError).toContain('bad-surface')

    // Preview-only calls (persist: false) must NOT clear corrupt storage load errors
    store.setBaseSurface('solid', { persist: false })
    expect(store.appearanceError).toContain('bad-surface')
    store.setBaseSurface('clear')
    expect(store.appearanceError).toContain('999')

    store.setKeyLiquidity(30, { persist: false })
    expect(store.keyLiquidity).toBe(30)
    expect(document.documentElement.style.getPropertyValue('--key-blur')).toBe('19px')
    expect(store.appearanceError).toContain('999')

    store.setFollowSystemReducedTransparency(true, { persist: false })
    expect(store.appearanceError).toContain('999')

    // When persisted write fails after a preview, state & DOM roll back to last persisted value (88), NOT preview (30)
    const setItemSpy = vi.spyOn(localStorage, 'setItem').mockImplementationOnce(() => {
      throw new Error('disk full')
    })
    expect(() => store.setKeyLiquidity(30, { persist: true })).toThrow('disk full')
    expect(store.keyLiquidity).toBe(88)
    expect(document.documentElement.style.getPropertyValue('--key-blur')).toBe('9px')
    expect(document.documentElement.style.getPropertyValue('--key-software-bg')).toBe('rgba(240, 250, 246, 0.05)')
    expect(store.appearanceError).toContain('disk full')
    // Corrupt stored value error must NOT be masked by runtime save failure
    expect(store.appearanceError).toContain('999')
    setItemSpy.mockRestore()

    // Persisted writes repair storage and clear each corresponding load error
    store.setKeyLiquidity(30, { persist: true })
    expect(localStorage.getItem(KEY_LIQUIDITY_STORAGE_KEY)).toBe('30')
    expect(store.appearanceError).toContain('maybe')
    store.setFollowSystemReducedTransparency(true, { persist: true })
    expect(store.appearanceError).toBeNull()
  })

  it('isolates desktop material sync & status errors from unrelated slider/follow operations and clears each error only when its own operation succeeds', async () => {
    const getWindowMaterialStatus = vi.fn()
      .mockRejectedValueOnce(new Error('status probe failed'))
      .mockResolvedValue({ supported: true, platform: 'win32', mode: 'mica', baseSurface: 'clear' })
    const setWindowBaseSurface = vi.fn()
      .mockRejectedValueOnce(new Error('DWM apply failed'))
      .mockResolvedValue({ ok: true, appliedMaterial: 'none', supported: true })

    window.wechatDesktop = {
      platform: 'win32',
      getWindowMaterialStatus,
      setWindowBaseSurface,
    }

    const store = useThemeStore()
    store.init()
    await Promise.resolve()
    await Promise.resolve()
    expect(store.appearanceError).toContain('status probe failed')

    // Base surface desktop IPC failure coexists with status error without hiding it
    await expect(store.setBaseSurface('clear')).rejects.toThrow('DWM apply failed')
    expect(store.appearanceError).toContain('status probe failed')
    expect(store.appearanceError).toContain('DWM apply failed')

    // Unrelated keyLiquidity preview/persist and followSystemReducedTransparency toggle MUST NOT clear desktop material errors
    store.setKeyLiquidity(40, { persist: false })
    store.setKeyLiquidity(40, { persist: true })
    store.setFollowSystemReducedTransparency(true, { persist: false })
    store.setFollowSystemReducedTransparency(true, { persist: true })
    expect(store.appearanceError).toContain('status probe failed')
    expect(store.appearanceError).toContain('DWM apply failed')

    // Succeeding refreshDesktopMaterialStatus clears ONLY status error while desktopMaterialSyncError remains
    await store.refreshDesktopMaterialStatus()
    expect(store.appearanceError).not.toContain('status probe failed')
    expect(store.appearanceError).toContain('DWM apply failed')

    // Concurrent keyLiquidity persistence failure is surfaced alongside desktopMaterialSyncError
    const setItemSpy = vi.spyOn(localStorage, 'setItem').mockImplementationOnce(() => {
      throw new Error('slider quota full')
    })
    expect(() => store.setKeyLiquidity(65, { persist: true })).toThrow('slider quota full')
    setItemSpy.mockRestore()
    expect(store.appearanceError).toContain('DWM apply failed')
    expect(store.appearanceError).toContain('slider quota full')

    // Preview-only keyLiquidity drag must NOT clear keyLiquidity save error or desktopMaterialSyncError
    store.setKeyLiquidity(65, { persist: false })
    expect(store.appearanceError).toContain('DWM apply failed')
    expect(store.appearanceError).toContain('slider quota full')

    // Persisted keyLiquidity retry clears ONLY slider error; DWM error stays until setBaseSurface succeeds
    store.setKeyLiquidity(65, { persist: true })
    expect(store.appearanceError).not.toContain('slider quota full')
    expect(store.appearanceError).toContain('DWM apply failed')

    // Retrying setBaseSurface and succeeding clears desktopMaterialSyncError completely
    await store.setBaseSurface('solid')
    expect(store.appearanceError).toBeNull()

    // Out-of-order async IPC: a stale first rejection must not overwrite a newer successful sync
    // nor increment appearanceErrorRevisions.baseSurface
    let rejectFirst
    let resolveSecond
    setWindowBaseSurface
      .mockImplementationOnce(() => new Promise((_, reject) => { rejectFirst = reject }))
      .mockImplementationOnce(() => new Promise((resolve) => { resolveSecond = resolve }))

    const revBeforeOutOfOrder = store.appearanceErrorRevisions.baseSurface
    const firstPromise = store.setBaseSurface('clear')
    const secondPromise = store.setBaseSurface('solid')
    await Promise.resolve()
    resolveSecond({ ok: true, appliedMaterial: 'none', supported: true })
    await secondPromise
    rejectFirst(new Error('stale DWM timeout'))
    await expect(firstPromise).rejects.toThrow('stale DWM timeout')
    expect(store.appearanceError).toBeNull()
    expect(store.appearanceErrorRevisions.baseSurface).toBe(revBeforeOutOfOrder)
    expect(store.desktopMaterialStatus.baseSurface).toBe('solid')

    // Stale { ok: false } response from an earlier call must also leave appearanceErrorRevisions.baseSurface untouched
    let resolveStaleFalse
    let resolveNewerOk
    setWindowBaseSurface
      .mockImplementationOnce(() => new Promise((resolve) => { resolveStaleFalse = resolve }))
      .mockImplementationOnce(() => new Promise((resolve) => { resolveNewerOk = resolve }))

    const staleFalsePromise = store.setBaseSurface('clear')
    const newerOkPromise = store.setBaseSurface('solid')
    await Promise.resolve()
    resolveNewerOk({ ok: true, appliedMaterial: 'none', supported: true })
    await newerOkPromise
    resolveStaleFalse({ ok: false, error: 'stale ok=false error' })
    await expect(staleFalsePromise).rejects.toThrow('stale ok=false error')
    expect(store.appearanceError).toBeNull()
    expect(store.appearanceErrorRevisions.baseSurface).toBe(revBeforeOutOfOrder)
    expect(store.desktopMaterialStatus.baseSurface).toBe('solid')

    // Explicit { ok: false } desktop IPC response must reject, surface error, increment revision once, and keep prior desktopMaterialStatus
    setWindowBaseSurface.mockResolvedValueOnce({ ok: false, error: 'DWM composition unavailable', supported: false, appliedMaterial: 'none' })
    await expect(store.setBaseSurface('clear')).rejects.toThrow('DWM composition unavailable')
    expect(store.appearanceError).toContain('DWM composition unavailable')
    expect(store.appearanceErrorRevisions.baseSurface).toBe(revBeforeOutOfOrder + 1)
    expect(store.desktopMaterialStatus.baseSurface).toBe('solid')

    // Cross-window syncFromStorage MUST preserve active desktopMaterialSyncError and expose new cross-window corruption
    localStorage.setItem(KEY_LIQUIDITY_STORAGE_KEY, '35')
    store.syncFromStorage(KEY_LIQUIDITY_STORAGE_KEY)
    expect(store.keyLiquidity).toBe(35)
    expect(store.appearanceError).toContain('DWM composition unavailable')

    localStorage.setItem(FOLLOW_SYSTEM_REDUCED_TRANSPARENCY_STORAGE_KEY, 'true')
    store.syncFromStorage(FOLLOW_SYSTEM_REDUCED_TRANSPARENCY_STORAGE_KEY)
    expect(store.followSystemReducedTransparency).toBe(true)
    expect(store.appearanceError).toContain('DWM composition unavailable')

    // Cross-window corruption of keyLiquidity while a keyLiquidity runtime error exists must surface BOTH errors
    const keyWriteSpy = vi.spyOn(localStorage, 'setItem').mockImplementationOnce(() => {
      throw new Error('local write blocked')
    })
    expect(() => store.setKeyLiquidity(70, { persist: true })).toThrow('local write blocked')
    keyWriteSpy.mockRestore()
    localStorage.setItem(KEY_LIQUIDITY_STORAGE_KEY, 'corrupt-cross-window')
    store.syncFromStorage(KEY_LIQUIDITY_STORAGE_KEY)
    expect(store.appearanceError).toContain('DWM composition unavailable')
    expect(store.appearanceError).toContain('local write blocked')
    expect(store.appearanceError).toContain('corrupt-cross-window')

    // Cross-window localStorage.clear() (key=null) still preserves desktopMaterialSyncError
    localStorage.clear()
    store.syncFromStorage(null)
    expect(store.appearanceError).toContain('DWM composition unavailable')

    // Retrying setBaseSurface + setKeyLiquidity clears remaining errors cleanly
    store.setKeyLiquidity(88)
    await store.setBaseSurface('clear')
    expect(store.appearanceError).toBeNull()
  })

  it('reactively updates DOM tokens when reducedTransparency flips after init (independent by default, locked when following)', () => {
    const store = useThemeStore()
    store.init()
    expect(document.documentElement.dataset.baseSurface).toBe('clear')
    expect(document.documentElement.style.getPropertyValue('--key-blur')).toBe('9px')

    // Default follow=false: flipping reducedTransparency keeps app-chosen clear/88 active
    store.reducedTransparency = true
    expect(document.documentElement.dataset.baseSurface).toBe('clear')
    expect(document.documentElement.style.getPropertyValue('--key-blur')).toBe('9px')

    // Enabling follow applies lock immediately; flipping OS reducedTransparency back off restores clear/88
    store.setFollowSystemReducedTransparency(true)
    expect(document.documentElement.dataset.baseSurface).toBe('solid')
    expect(document.documentElement.style.getPropertyValue('--key-blur')).toBe('24px')
    expect(document.documentElement.style.getPropertyValue('--key-software-bg')).toBe('rgba(240, 250, 246, 0.86)')

    store.reducedTransparency = false
    expect(document.documentElement.dataset.baseSurface).toBe('clear')
    expect(document.documentElement.style.getPropertyValue('--key-blur')).toBe('9px')

    store.reducedTransparency = true
    expect(document.documentElement.dataset.baseSurface).toBe('solid')
    expect(document.documentElement.style.getPropertyValue('--key-blur')).toBe('24px')
  })

  it('keeps FOLLOW_SYSTEM_REDUCED_TRANSPARENCY_STORAGE_KEY in app.vue SYNCED_APPEARANCE_KEYS and resets on syncFromStorage(null)', () => {
    const appVue = readFileSync(fileURLToPath(new NodeURL('../app.vue', import.meta.url)), 'utf8')
    const syncedBlockStart = appVue.indexOf('const SYNCED_APPEARANCE_KEYS = new Set([')
    const syncedBlockEnd = appVue.indexOf('])', syncedBlockStart)
    expect(syncedBlockStart).toBeGreaterThanOrEqual(0)
    expect(syncedBlockEnd).toBeGreaterThan(syncedBlockStart)
    expect(appVue.slice(syncedBlockStart, syncedBlockEnd)).toContain('FOLLOW_SYSTEM_REDUCED_TRANSPARENCY_STORAGE_KEY')

    const store = useThemeStore()
    store.init()
    store.setBaseSurface('solid')
    store.setKeyLiquidity(15)
    store.setFollowSystemReducedTransparency(true)

    // Cross-window localStorage.clear() dispatches StorageEvent with key=null
    localStorage.clear()
    store.syncFromStorage(null)
    expect(store.baseSurface).toBe('clear')
    expect(store.keyLiquidity).toBe(88)
    expect(store.followSystemReducedTransparency).toBe(false)
    expect(document.documentElement.dataset.baseSurface).toBe('clear')
    expect(document.documentElement.style.getPropertyValue('--key-blur')).toBe('9px')
  })

  it('wires SessionListPanel .inbox-trigger, .session-list-item--selected, and active .session-filter to slider tokens across software/GPU and hover states without dark-mode cache blind spots', () => {
    const tailwindCss = readFileSync(fileURLToPath(new NodeURL('../assets/css/tailwind.css', import.meta.url)), 'utf8')
    const keyGlassStart = tailwindCss.indexOf('  .key-glass {')
    const keyGlassEnd = tailwindCss.indexOf('.glass-modal-backdrop {', keyGlassStart)
    expect(keyGlassStart).toBeGreaterThanOrEqual(0)
    expect(keyGlassEnd).toBeGreaterThan(keyGlassStart)

    const compileSfcStyles = (relPath, id) => {
      const source = readFileSync(fileURLToPath(new NodeURL(relPath, import.meta.url)), 'utf8')
      const { descriptor, errors: parseErrors } = parseSfc(source, { filename: relPath })
      expect(parseErrors).toEqual([])
      return descriptor.styles.map((block) => {
        const compiled = compileStyle({
          source: block.content,
          filename: relPath,
          id,
          scoped: Boolean(block.scoped),
        })
        expect(compiled.errors).toEqual([])
        return compiled.code
      }).join('\n')
    }

    const panelScopeId = 'data-v-session-panel-test'
    const inboxScopeId = 'data-v-auto-reply-inbox-test'
    const compiledPanelStyles = compileSfcStyles('../components/chat/SessionListPanel.vue', panelScopeId)
    const compiledInboxStyles = compileSfcStyles('../components/chat/AutoReplyInbox.vue', inboxScopeId)

    // Verify with SessionListPanel.vue styles ALONE (simulating Tailwind v4 @layer components lower cascade priority):
    // active .session-filter--active MUST NOT inherit unlayered background/border overrides, and
    // .session-list-item--selected MUST NOT lose its bottom glass border to unlayered border-bottom: 0.
    const isolatedPanelStyleEl = document.createElement('style')
    isolatedPanelStyleEl.textContent = compiledPanelStyles
    document.head.appendChild(isolatedPanelStyleEl)
    const isolatedActiveFilter = document.createElement('button')
    isolatedActiveFilter.className = 'session-filter key-glass key-glass-accent key-glass-btn session-filter--active'
    isolatedActiveFilter.setAttribute(panelScopeId, '')
    const isolatedSelectedItem = document.createElement('div')
    isolatedSelectedItem.className = 'session-list-item session-list-item--selected key-glass key-glass-accent'
    isolatedSelectedItem.setAttribute(panelScopeId, '')
    document.body.append(isolatedActiveFilter, isolatedSelectedItem)
    try {
      const activeFilterIsolatedStyle = window.getComputedStyle(isolatedActiveFilter)
      expect(activeFilterIsolatedStyle.backgroundColor).toBe('')
      expect(activeFilterIsolatedStyle.borderTopWidth).toBe('')
      expect(activeFilterIsolatedStyle.borderTopColor).toBe('')
      expect(window.getComputedStyle(isolatedSelectedItem).borderBottomWidth).toBe('')
    } finally {
      isolatedActiveFilter.remove()
      isolatedSelectedItem.remove()
      isolatedPanelStyleEl.remove()
    }

    // Substitute :hover and :enabled with equal-specificity class tokens (.sim-hover / .sim-enabled)
    // so happy-dom evaluates the real specificity battle between AutoReplyInbox's button:enabled:hover
    // (0,3,1) and SessionListPanel's :deep(.inbox-trigger:hover) (0,4,0) / software rule (0,4,1).
    const toSimPseudo = (css) => css.replaceAll(':hover', '.sim-hover').replaceAll(':enabled', '.sim-enabled')
    const styleEl = document.createElement('style')
    styleEl.textContent = [
      toSimPseudo(tailwindCss.slice(keyGlassStart, keyGlassEnd)),
      toSimPseudo(compiledPanelStyles),
      toSimPseudo(compiledInboxStyles),
    ].join('\n')
    document.head.appendChild(styleEl)

    const createPanelHost = () => {
      const host = document.createElement('div')

      const headerActions = document.createElement('div')
      headerActions.setAttribute('data-testid', 'session-list-header-actions')
      headerActions.setAttribute(panelScopeId, '')
      const inboxTrigger = document.createElement('button')
      inboxTrigger.type = 'button'
      inboxTrigger.className = 'inbox-trigger sim-enabled'
      inboxTrigger.setAttribute(inboxScopeId, '')
      const inboxTriggerHover = document.createElement('button')
      inboxTriggerHover.type = 'button'
      inboxTriggerHover.className = 'inbox-trigger sim-enabled sim-hover'
      inboxTriggerHover.setAttribute(inboxScopeId, '')
      headerActions.append(inboxTrigger, inboxTriggerHover)

      const selectedItem = document.createElement('div')
      selectedItem.className = 'session-list-item session-list-item--selected key-glass key-glass-accent'
      selectedItem.setAttribute(panelScopeId, '')
      const selectedItemHover = document.createElement('div')
      selectedItemHover.className = 'session-list-item session-list-item--selected key-glass key-glass-accent sim-hover'
      selectedItemHover.setAttribute(panelScopeId, '')

      const selectedTopItem = document.createElement('div')
      selectedTopItem.className = 'session-list-item session-list-item--top session-list-item--selected key-glass key-glass-accent'
      selectedTopItem.setAttribute(panelScopeId, '')
      const selectedTopItemHover = document.createElement('div')
      selectedTopItemHover.className = 'session-list-item session-list-item--top session-list-item--selected key-glass key-glass-accent sim-hover'
      selectedTopItemHover.setAttribute(panelScopeId, '')

      const activeFilter = document.createElement('button')
      activeFilter.type = 'button'
      activeFilter.className = 'session-filter key-glass key-glass-accent key-glass-btn session-filter--active'
      activeFilter.setAttribute(panelScopeId, '')

      const refNormalBtn = document.createElement('button')
      refNormalBtn.className = 'key-glass'
      const refAccentBtn = document.createElement('button')
      refAccentBtn.className = 'key-glass key-glass-accent'

      host.append(
        headerActions,
        selectedItem,
        selectedItemHover,
        selectedTopItem,
        selectedTopItemHover,
        activeFilter,
        refNormalBtn,
        refAccentBtn,
      )
      document.body.appendChild(host)
      return {
        host,
        inboxTrigger,
        inboxTriggerHover,
        selectedItem,
        selectedItemHover,
        selectedTopItem,
        selectedTopItemHover,
        activeFilter,
        refNormalBtn,
        refAccentBtn,
      }
    }

    try {
      document.documentElement.setAttribute('data-compositor', 'software')

      for (const [theme, specs] of [
        [
          'light',
          [
            { liquidity: 0, normalBg: 'rgba(240, 250, 246, 0.86)', accentBg: 'rgba(212, 246, 231, 0.80)' },
            { liquidity: 50, normalBg: 'rgba(240, 250, 246, 0.24)', accentBg: 'rgba(212, 246, 231, 0.24)' },
            { liquidity: 88, normalBg: 'rgba(240, 250, 246, 0.05)', accentBg: 'rgba(212, 246, 231, 0.07)' },
            { liquidity: 100, normalBg: 'rgba(240, 250, 246, 0.04)', accentBg: 'rgba(212, 246, 231, 0.06)' },
          ],
        ],
        [
          'dark',
          [
            { liquidity: 0, normalBg: 'rgba(22, 36, 31, 0.88)', accentBg: 'rgba(24, 70, 52, 0.82)' },
            { liquidity: 50, normalBg: 'rgba(22, 36, 31, 0.27)', accentBg: 'rgba(24, 70, 52, 0.27)' },
            { liquidity: 88, normalBg: 'rgba(22, 36, 31, 0.07)', accentBg: 'rgba(24, 70, 52, 0.09)' },
            { liquidity: 100, normalBg: 'rgba(22, 36, 31, 0.06)', accentBg: 'rgba(24, 70, 52, 0.08)' },
          ],
        ],
      ]) {
        if (theme === 'dark') document.documentElement.setAttribute('data-theme', 'dark')
        else document.documentElement.removeAttribute('data-theme')

        // Fresh host per theme guarantees happy-dom matches html[data-compositor='software'][data-theme='dark'] rules
        const {
          host,
          inboxTrigger,
          inboxTriggerHover,
          selectedItem,
          selectedItemHover,
          selectedTopItem,
          selectedTopItemHover,
          activeFilter,
          refNormalBtn,
          refAccentBtn,
        } = createPanelHost()

        try {
          // Verify CSS var fallbacks before inline JS vars are written (proves dark-mode selector itself matched)
          document.documentElement.style.cssText = ''
          expect(window.getComputedStyle(inboxTrigger).backgroundColor).toBe(
            theme === 'dark' ? 'rgba(22, 36, 31, 0.07)' : 'rgba(240, 250, 246, 0.05)'
          )
          expect(window.getComputedStyle(selectedItem).backgroundColor).toBe(
            theme === 'dark' ? 'rgba(24, 70, 52, 0.09)' : 'rgba(212, 246, 231, 0.07)'
          )

          for (const spec of specs) {
            applyAppearanceTokens(document, { theme, baseSurface: 'clear', keyLiquidity: spec.liquidity })
            const refNormalStyle = window.getComputedStyle(refNormalBtn)
            const refAccentStyle = window.getComputedStyle(refAccentBtn)

            for (const inboxEl of [inboxTrigger, inboxTriggerHover]) {
              const inboxStyle = window.getComputedStyle(inboxEl)
              expect(inboxStyle.backdropFilter).toBe('none')
              expect(inboxStyle.backgroundColor).toBe(spec.normalBg)
              expect(inboxStyle.backgroundImage).toBe(refNormalStyle.backgroundImage)
            }

            for (const accentEl of [selectedItem, selectedItemHover, selectedTopItem, selectedTopItemHover, activeFilter]) {
              const itemStyle = window.getComputedStyle(accentEl)
              expect(itemStyle.backdropFilter).toBe('none')
              expect(itemStyle.backgroundColor).toBe(spec.accentBg)
              expect(itemStyle.backgroundImage).toBe(refAccentStyle.backgroundImage)
              expect(itemStyle.borderBottomWidth).toBe('1px')
            }
          }
        } finally {
          host.remove()
        }
      }

      // GPU compositing (no data-compositor='software'):
      // retains backdrop-filter blur, keeps --key-fill on .inbox-trigger:hover against AutoReplyInbox's button:enabled:hover,
      // and keeps .key-glass.key-glass-accent background + border on active .session-filter
      document.documentElement.removeAttribute('data-compositor')
      for (const theme of ['light', 'dark']) {
        if (theme === 'dark') document.documentElement.setAttribute('data-theme', 'dark')
        else document.documentElement.removeAttribute('data-theme')
        applyAppearanceTokens(document, { theme, baseSurface: 'clear', keyLiquidity: 88 })
        const {
          host,
          inboxTrigger,
          inboxTriggerHover,
          selectedItem,
          activeFilter,
          refNormalBtn,
          refAccentBtn,
        } = createPanelHost()
        try {
          const refNormalStyle = window.getComputedStyle(refNormalBtn)
          const refAccentStyle = window.getComputedStyle(refAccentBtn)
          for (const inboxEl of [inboxTrigger, inboxTriggerHover]) {
            const cs = window.getComputedStyle(inboxEl)
            expect(cs.backdropFilter).toContain('blur(9px)')
            expect(cs.backgroundImage).toBe(refNormalStyle.backgroundImage)
            expect(cs.backgroundColor).not.toContain('7, 193, 96')
          }
          for (const accentEl of [selectedItem, activeFilter]) {
            const cs = window.getComputedStyle(accentEl)
            expect(cs.backdropFilter).toContain('blur(9px)')
            expect(cs.backgroundImage).toBe(refAccentStyle.backgroundImage)
            expect(cs.borderTopWidth).toBe('1px')
            expect(cs.borderBottomWidth).toBe('1px')
          }
        } finally {
          host.remove()
        }
      }
    } finally {
      document.documentElement.removeAttribute('data-compositor')
      document.documentElement.removeAttribute('data-theme')
      styleEl.remove()
    }
  })
})
