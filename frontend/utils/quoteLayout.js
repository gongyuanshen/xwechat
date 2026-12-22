import { computed, ref } from 'vue'

export const QUOTE_LAYOUT_STORAGE_KEY = 'ui.quote_layout.v1'
export const QUOTE_LAYOUT_EVENT = 'xwechat:quote-layout-changed'
export const QUOTE_LAYOUT_BODY_TOP = 'body-top'
export const QUOTE_LAYOUT_QUOTE_TOP = 'quote-top'

export const VALID_QUOTE_LAYOUTS = Object.freeze([
  QUOTE_LAYOUT_BODY_TOP,
  QUOTE_LAYOUT_QUOTE_TOP,
])

export const isValidQuoteLayout = (value) => (
  typeof value === 'string' && VALID_QUOTE_LAYOUTS.includes(value)
)

const resolveStorage = (storage) => {
  if (storage) return storage
  if (typeof window !== 'undefined' && window.localStorage) return window.localStorage
  if (typeof localStorage !== 'undefined') return localStorage
  return null
}

export const readQuoteLayoutState = (storage = null) => {
  const store = resolveStorage(storage)
  if (!store) {
    return {
      layout: QUOTE_LAYOUT_BODY_TOP,
      corrupt: false,
      error: '',
    }
  }
  let raw
  try {
    raw = store.getItem(QUOTE_LAYOUT_STORAGE_KEY)
  } catch (error) {
    return {
      layout: QUOTE_LAYOUT_BODY_TOP,
      corrupt: true,
      error: `读取引用消息样式设置失败：${error?.message || error}`,
    }
  }

  if (raw === null) {
    return {
      layout: QUOTE_LAYOUT_BODY_TOP,
      corrupt: false,
      error: '',
    }
  }

  const normalized = String(raw).trim()
  if (!isValidQuoteLayout(normalized)) {
    return {
      layout: QUOTE_LAYOUT_BODY_TOP,
      corrupt: true,
      error: `引用消息样式配置值无效：“${normalized || '(空)'}”，请重新选择或重置`,
    }
  }

  return {
    layout: normalized,
    corrupt: false,
    error: '',
  }
}

export const writeQuoteLayout = (layout, storage = null) => {
  if (!isValidQuoteLayout(layout)) {
    throw new Error(`无效的引用消息样式：${String(layout)}`)
  }
  const store = resolveStorage(storage)
  if (!store) {
    throw new Error('当前环境不支持持久化引用消息样式设置')
  }
  try {
    store.setItem(QUOTE_LAYOUT_STORAGE_KEY, layout)
  } catch (error) {
    throw new Error(`保存引用消息样式设置失败：${error?.message || error}`)
  }
  return layout
}

export const resetQuoteLayoutStorage = (storage = null) => {
  const store = resolveStorage(storage)
  if (!store) {
    throw new Error('当前环境不支持重置引用消息样式设置')
  }
  try {
    store.removeItem(QUOTE_LAYOUT_STORAGE_KEY)
    store.setItem(QUOTE_LAYOUT_STORAGE_KEY, QUOTE_LAYOUT_BODY_TOP)
  } catch (error) {
    throw new Error(`重置引用消息样式设置失败：${error?.message || error}`)
  }
  return QUOTE_LAYOUT_BODY_TOP
}

const quoteLayoutRef = ref(QUOTE_LAYOUT_BODY_TOP)
const quoteLayoutCorruptRef = ref(false)
const quoteLayoutErrorRef = ref('')
let initialized = false
let listenersAttached = false

const applyState = (snapshot) => {
  quoteLayoutRef.value = snapshot.layout
  quoteLayoutCorruptRef.value = !!snapshot.corrupt
  quoteLayoutErrorRef.value = String(snapshot.error || '')
}

export const reloadQuoteLayout = (storage = null) => {
  const snapshot = readQuoteLayoutState(storage)
  applyState(snapshot)
  initialized = true
  return snapshot
}

const notifyQuoteLayoutChanged = () => {
  if (typeof window === 'undefined' || typeof window.dispatchEvent !== 'function' || typeof CustomEvent !== 'function') return
  window.dispatchEvent(new CustomEvent(QUOTE_LAYOUT_EVENT))
}

const ensureInitialized = () => {
  if (!initialized) {
    reloadQuoteLayout()
  }
  if (!listenersAttached && typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
    listenersAttached = true
    window.addEventListener('storage', (event) => {
      if (!event || event.key === null || event.key === QUOTE_LAYOUT_STORAGE_KEY) {
        reloadQuoteLayout()
      }
    })
    window.addEventListener(QUOTE_LAYOUT_EVENT, () => {
      reloadQuoteLayout()
    })
  }
}

export const resetQuoteLayoutTestCache = () => {
  initialized = false
  quoteLayoutRef.value = QUOTE_LAYOUT_BODY_TOP
  quoteLayoutCorruptRef.value = false
  quoteLayoutErrorRef.value = ''
}

const sharedQuoteLayout = computed(() => quoteLayoutRef.value)
const sharedQuoteLayoutCorrupt = computed(() => quoteLayoutCorruptRef.value)
const sharedQuoteLayoutError = computed(() => quoteLayoutErrorRef.value)

const setQuoteLayout = (nextLayout) => {
  try {
    const saved = writeQuoteLayout(nextLayout)
    quoteLayoutRef.value = saved
    quoteLayoutCorruptRef.value = false
    quoteLayoutErrorRef.value = ''
    notifyQuoteLayoutChanged()
    return saved
  } catch (error) {
    quoteLayoutErrorRef.value = error?.message || '保存引用消息样式设置失败'
    throw error
  }
}

const resetCorruptQuoteLayout = () => {
  try {
    const saved = resetQuoteLayoutStorage()
    quoteLayoutRef.value = saved
    quoteLayoutCorruptRef.value = false
    quoteLayoutErrorRef.value = ''
    notifyQuoteLayoutChanged()
    return saved
  } catch (error) {
    quoteLayoutErrorRef.value = error?.message || '重置引用消息样式设置失败'
    throw error
  }
}

const SHARED_QUOTE_LAYOUT_API = Object.freeze({
  quoteLayout: sharedQuoteLayout,
  quoteLayoutCorrupt: sharedQuoteLayoutCorrupt,
  quoteLayoutError: sharedQuoteLayoutError,
  setQuoteLayout,
  resetCorruptQuoteLayout,
  reloadQuoteLayout,
})

export const useQuoteLayout = () => {
  ensureInitialized()
  return SHARED_QUOTE_LAYOUT_API
}
