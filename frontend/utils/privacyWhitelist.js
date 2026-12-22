import { computed, ref, shallowRef } from 'vue'

export const PRIVACY_BLUR_WHITELIST_KEY = 'ui.privacy_blur_whitelist.v1'
export const PRIVACY_WHITELIST_EVENT = 'xwechat:privacy-whitelist-changed'
export const DEFAULT_WHITELIST_ACCOUNT = '__default__'
const MAX_WHITELIST_USERNAME_LENGTH = 256
const MAX_WHITELIST_DISPLAY_NAME_LENGTH = 200
const CONTROL_CHAR_RE = /[\u0000-\u001f\u007f]/

const isPlainObject = (value) => (
  value !== null && typeof value === 'object' && !Array.isArray(value)
)

export const normalizeWhitelistAccount = (account) => {
  const value = String(account ?? '').trim()
  return value || DEFAULT_WHITELIST_ACCOUNT
}

export const normalizeWhitelistUsername = (input) => {
  const raw = isPlainObject(input)
    ? (input.username ?? input.id ?? '')
    : input
  if (typeof raw !== 'string') {
    throw new Error('联系人标识必须为字符串')
  }
  const trimmed = raw.trim()
  if (!trimmed) {
    throw new Error('联系人标识不能为空')
  }
  if (trimmed.length > MAX_WHITELIST_USERNAME_LENGTH) {
    throw new Error(`联系人标识长度不能超过 ${MAX_WHITELIST_USERNAME_LENGTH} 个字符`)
  }
  if (CONTROL_CHAR_RE.test(trimmed)) {
    throw new Error('联系人标识包含非法控制字符')
  }
  return trimmed
}

export const normalizeWhitelistEntry = (input) => {
  const username = normalizeWhitelistUsername(input)
  let displayName = ''
  if (isPlainObject(input)) {
    const candidate = input.displayName ?? input.name ?? ''
    if (candidate !== null && candidate !== undefined && typeof candidate !== 'string') {
      throw new Error('联系人显示名称必须为字符串')
    }
    displayName = String(candidate ?? '').trim().slice(0, MAX_WHITELIST_DISPLAY_NAME_LENGTH)
  }
  return {
    username,
    displayName: displayName || username,
  }
}

const usernameKey = (username) => String(username || '').trim().toLowerCase()

const cloneWhitelistData = (data) => {
  const byAccount = {}
  for (const [account, entries] of Object.entries(data?.byAccount || {})) {
    byAccount[account] = entries.map((entry) => ({
      username: entry.username,
      displayName: entry.displayName,
    }))
  }
  return { version: 1, byAccount }
}

export const createEmptyPrivacyWhitelistData = () => ({
  version: 1,
  byAccount: {},
})

export const validatePrivacyWhitelistData = (parsed) => {
  if (!isPlainObject(parsed)) {
    throw new Error('隐私模糊白名单配置已损坏：根节点必须为对象')
  }
  if (parsed.version !== 1) {
    throw new Error('隐私模糊白名单配置已损坏：不支持的配置版本')
  }
  if (!isPlainObject(parsed.byAccount)) {
    throw new Error('隐私模糊白名单配置已损坏：缺少有效的账号映射表')
  }

  const byAccount = {}
  for (const [rawAccount, rawList] of Object.entries(parsed.byAccount)) {
    const account = String(rawAccount || '').trim()
    if (!account) {
      throw new Error('隐私模糊白名单配置已损坏：账号标识不能为空')
    }
    if (!Array.isArray(rawList)) {
      throw new Error(`隐私模糊白名单配置已损坏：账号 ${account} 的白名单不是列表`)
    }
    const seen = new Set()
    const normalizedList = []
    for (const item of rawList) {
      if (!isPlainObject(item)) {
        throw new Error('隐私模糊白名单配置已损坏：白名单条目格式无效')
      }
      if (typeof item.username !== 'string') {
        throw new Error('隐私模糊白名单配置已损坏：条目缺少有效的 username')
      }
      if (item.displayName !== undefined && typeof item.displayName !== 'string') {
        throw new Error('隐私模糊白名单配置已损坏：条目 displayName 类型无效')
      }
      const entry = normalizeWhitelistEntry(item)
      const key = usernameKey(entry.username)
      if (seen.has(key)) continue
      seen.add(key)
      normalizedList.push(entry)
    }
    byAccount[account] = normalizedList
  }

  return { version: 1, byAccount }
}

export const parsePrivacyWhitelistText = (raw) => {
  if (raw === null || raw === undefined) {
    return createEmptyPrivacyWhitelistData()
  }
  if (typeof raw !== 'string') {
    throw new Error('隐私模糊白名单配置已损坏：存储内容不是文本')
  }
  const trimmed = raw.trim()
  if (!trimmed) {
    throw new Error('隐私模糊白名单配置已损坏：配置内容为空文本')
  }
  let parsed
  try {
    parsed = JSON.parse(trimmed)
  } catch (error) {
    throw new Error(`隐私模糊白名单配置已损坏：JSON 解析失败（${error?.message || error}）`)
  }
  return validatePrivacyWhitelistData(parsed)
}

const resolveStorage = (storage) => {
  if (storage) return storage
  if (typeof window !== 'undefined' && window.localStorage) return window.localStorage
  if (typeof localStorage !== 'undefined') return localStorage
  return null
}

export const readPrivacyWhitelistState = (storage = null) => {
  const store = resolveStorage(storage)
  if (!store) {
    return {
      data: createEmptyPrivacyWhitelistData(),
      corrupt: false,
      error: '',
    }
  }
  let raw
  try {
    raw = store.getItem(PRIVACY_BLUR_WHITELIST_KEY)
  } catch (error) {
    return {
      data: null,
      corrupt: true,
      error: `读取隐私模糊白名单失败：${error?.message || error}`,
    }
  }

  if (raw === null) {
    return {
      data: createEmptyPrivacyWhitelistData(),
      corrupt: false,
      error: '',
    }
  }

  try {
    const data = parsePrivacyWhitelistText(raw)
    return {
      data,
      corrupt: false,
      error: '',
    }
  } catch (error) {
    return {
      data: null,
      corrupt: true,
      error: error?.message || '隐私模糊白名单配置已损坏',
    }
  }
}

export const writePrivacyWhitelistData = (data, storage = null) => {
  const validated = validatePrivacyWhitelistData(data)
  const store = resolveStorage(storage)
  if (!store) {
    throw new Error('当前环境不支持持久化隐私模糊白名单')
  }
  try {
    store.setItem(PRIVACY_BLUR_WHITELIST_KEY, JSON.stringify(validated))
  } catch (error) {
    throw new Error(`保存隐私模糊白名单失败：${error?.message || error}`)
  }
  return validated
}

export const resetPrivacyWhitelistStorage = (storage = null) => {
  const store = resolveStorage(storage)
  if (!store) {
    throw new Error('当前环境不支持重置隐私模糊白名单')
  }
  const empty = createEmptyPrivacyWhitelistData()
  try {
    store.removeItem(PRIVACY_BLUR_WHITELIST_KEY)
    store.setItem(PRIVACY_BLUR_WHITELIST_KEY, JSON.stringify(empty))
  } catch (error) {
    throw new Error(`重置隐私模糊白名单失败：${error?.message || error}`)
  }
  return empty
}

const whitelistDataRef = shallowRef(createEmptyPrivacyWhitelistData())
const whitelistCorruptRef = ref(false)
const whitelistErrorRef = ref('')
const whitelistIndexByAccount = computed(() => {
  const index = new Map()
  if (whitelistCorruptRef.value || !whitelistDataRef.value) return index
  for (const [account, entries] of Object.entries(whitelistDataRef.value.byAccount || {})) {
    if (!Array.isArray(entries) || !entries.length) continue
    const set = new Set()
    for (const entry of entries) {
      const key = usernameKey(entry?.username)
      if (key) set.add(key)
    }
    index.set(account, set)
  }
  return index
})
let initialized = false
let listenersAttached = false
let dispatchingSelfEvent = false

const applySnapshot = (snapshot) => {
  whitelistCorruptRef.value = !!snapshot.corrupt
  whitelistErrorRef.value = String(snapshot.error || '')
  whitelistDataRef.value = snapshot.data ? cloneWhitelistData(snapshot.data) : null
}

export const reloadPrivacyWhitelist = (storage = null) => {
  const snapshot = readPrivacyWhitelistState(storage)
  applySnapshot(snapshot)
  initialized = true
  return snapshot
}

const notifyWhitelistChanged = () => {
  if (typeof window === 'undefined' || typeof window.dispatchEvent !== 'function' || typeof CustomEvent !== 'function') return
  dispatchingSelfEvent = true
  try {
    window.dispatchEvent(new CustomEvent(PRIVACY_WHITELIST_EVENT))
  } finally {
    dispatchingSelfEvent = false
  }
}

const ensureInitialized = () => {
  if (!initialized) {
    reloadPrivacyWhitelist()
  }
  if (!listenersAttached && typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
    listenersAttached = true
    window.addEventListener('storage', (event) => {
      if (!event || event.key === null || event.key === PRIVACY_BLUR_WHITELIST_KEY) {
        reloadPrivacyWhitelist()
      }
    })
    window.addEventListener(PRIVACY_WHITELIST_EVENT, () => {
      if (dispatchingSelfEvent) return
      reloadPrivacyWhitelist()
    })
  }
}

export const resetPrivacyWhitelistTestCache = () => {
  initialized = false
  whitelistDataRef.value = createEmptyPrivacyWhitelistData()
  whitelistCorruptRef.value = false
  whitelistErrorRef.value = ''
}

export const usePrivacyWhitelist = () => {
  ensureInitialized()

  const whitelistCorrupt = computed(() => whitelistCorruptRef.value)
  const whitelistError = computed(() => whitelistErrorRef.value)

  const getWhitelistEntries = (account = '') => {
    if (whitelistCorruptRef.value || !whitelistDataRef.value) return []
    const key = normalizeWhitelistAccount(account)
    const list = whitelistDataRef.value.byAccount[key]
    return Array.isArray(list) ? list : []
  }

  const isContactWhitelisted = (contactOrUsername, account = '') => {
    if (whitelistCorruptRef.value || !whitelistDataRef.value) return false
    const raw = isPlainObject(contactOrUsername)
      ? (contactOrUsername.username ?? contactOrUsername.id ?? '')
      : contactOrUsername
    const target = usernameKey(raw)
    if (!target) return false
    const accountSet = whitelistIndexByAccount.value.get(normalizeWhitelistAccount(account))
    return accountSet ? accountSet.has(target) : false
  }

  const assertWritable = () => {
    if (whitelistCorruptRef.value || !whitelistDataRef.value) {
      throw new Error(whitelistErrorRef.value || '隐私模糊白名单配置已损坏，请先重置配置后再修改')
    }
  }

  const commitData = (nextData) => {
    try {
      const persisted = writePrivacyWhitelistData(nextData)
      whitelistCorruptRef.value = false
      whitelistErrorRef.value = ''
      whitelistDataRef.value = cloneWhitelistData(persisted)
      notifyWhitelistChanged()
      return persisted
    } catch (error) {
      whitelistErrorRef.value = error?.message || '保存隐私模糊白名单失败'
      throw error
    }
  }

  const addWhitelistContact = (contactOrUsername, account = '') => {
    assertWritable()
    const entry = normalizeWhitelistEntry(contactOrUsername)
    const accountKey = normalizeWhitelistAccount(account)
    const nextData = cloneWhitelistData(whitelistDataRef.value)
    const list = nextData.byAccount[accountKey] ? [...nextData.byAccount[accountKey]] : []
    const targetKey = usernameKey(entry.username)
    const existingIndex = list.findIndex((item) => usernameKey(item.username) === targetKey)
    if (existingIndex >= 0) {
      list[existingIndex] = {
        username: list[existingIndex].username,
        displayName: entry.displayName || list[existingIndex].displayName,
      }
    } else {
      list.push(entry)
    }
    nextData.byAccount[accountKey] = list
    commitData(nextData)
    return entry
  }

  const removeWhitelistContact = (contactOrUsername, account = '') => {
    assertWritable()
    const username = normalizeWhitelistUsername(contactOrUsername)
    const accountKey = normalizeWhitelistAccount(account)
    const nextData = cloneWhitelistData(whitelistDataRef.value)
    const list = nextData.byAccount[accountKey] || []
    const targetKey = usernameKey(username)
    const filtered = list.filter((item) => usernameKey(item.username) !== targetKey)
    if (filtered.length) nextData.byAccount[accountKey] = filtered
    else delete nextData.byAccount[accountKey]
    commitData(nextData)
    return filtered.length !== list.length
  }

  const toggleWhitelistContact = (contactOrUsername, account = '') => {
    if (isContactWhitelisted(contactOrUsername, account)) {
      removeWhitelistContact(contactOrUsername, account)
      return false
    }
    addWhitelistContact(contactOrUsername, account)
    return true
  }

  const clearWhitelist = (account = '') => {
    assertWritable()
    const accountKey = normalizeWhitelistAccount(account)
    const nextData = cloneWhitelistData(whitelistDataRef.value)
    delete nextData.byAccount[accountKey]
    commitData(nextData)
  }

  const resetCorruptWhitelist = () => {
    try {
      const empty = resetPrivacyWhitelistStorage()
      whitelistCorruptRef.value = false
      whitelistErrorRef.value = ''
      whitelistDataRef.value = cloneWhitelistData(empty)
      notifyWhitelistChanged()
      return empty
    } catch (error) {
      whitelistErrorRef.value = error?.message || '重置隐私模糊白名单失败'
      throw error
    }
  }

  return {
    whitelistCorrupt,
    whitelistError,
    getWhitelistEntries,
    isContactWhitelisted,
    addWhitelistContact,
    removeWhitelistContact,
    toggleWhitelistContact,
    clearWhitelist,
    resetCorruptWhitelist,
    reloadWhitelist: reloadPrivacyWhitelist,
  }
}
