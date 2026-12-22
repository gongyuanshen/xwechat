import { defineStore } from 'pinia'

const SELECTED_ACCOUNT_KEY = 'ui.selected_account'

export const useChatAccountsStore = defineStore('chatAccounts', () => {
  const accounts = ref([])
  const accountInfos = ref([])
  const switchableAccounts = ref([])
  const selectedAccount = ref(null)
  const loading = ref(false)
  const error = ref('')
  const loaded = ref(false)
  const sessionTarget = ref(null)
  const isSessionWindow = process.client && window.wechatDesktop?.isSessionWindow === true

  // Capture apiBase during synchronous store setup when Nuxt context is available.
  // useApiBase() calls useRuntimeConfig() which requires the Nuxt app context;
  // that context can be lost inside deferred async functions (e.g. onMounted callbacks).
  const _apiBase = useApiBase()

  let loadPromise = null
  let loadVersion = 0

  const readSelectedAccount = () => {
    if (!process.client) return null
    try {
      const raw = localStorage.getItem(SELECTED_ACCOUNT_KEY)
      const v = String(raw || '').trim()
      return v || null
    } catch {
      return null
    }
  }

  const writeSelectedAccount = (value) => {
    if (!process.client || isSessionWindow) return
    try {
      const v = String(value || '').trim()
      if (!v) {
        localStorage.removeItem(SELECTED_ACCOUNT_KEY)
        return
      }
      localStorage.setItem(SELECTED_ACCOUNT_KEY, v)
    } catch {}
  }

  const setSelectedAccount = (next) => {
    if (isSessionWindow) throw new Error('独立窗口不能切换账号')
    selectedAccount.value = next ? String(next) : null
    writeSelectedAccount(selectedAccount.value)
  }

  const normalizeAccountName = (value) => String(value || '').trim()

  const uniqueAccounts = (values = []) => {
    const out = []
    const seen = new Set()
    for (const value of Array.isArray(values) ? values : []) {
      const account = normalizeAccountName(value)
      if (!account || seen.has(account)) continue
      seen.add(account)
      out.push(account)
    }
    return out
  }

  const normalizeAccountInfos = (resp, nextAccounts) => {
    const raw = Array.isArray(resp?.accountInfos)
      ? resp.accountInfos
      : (Array.isArray(resp?.items) ? resp.items : [])
    const infos = []
    const seen = new Set()

    for (const item of raw) {
      if (!item || typeof item !== 'object') continue
      const account = normalizeAccountName(item.account || item.name)
      if (!account || seen.has(account)) continue
      seen.add(account)
      infos.push({ ...item, account, name: normalizeAccountName(item.name || account) || account })
    }

    for (const account of nextAccounts) {
      if (!account || seen.has(account)) continue
      seen.add(account)
      infos.push({ account, name: account })
    }

    return infos
  }

  const deriveSwitchableAccounts = (resp, infos, nextAccounts) => {
    const explicit = uniqueAccounts(
      resp?.switchableAccounts
      || resp?.switchable_accounts
      || resp?.keyReadyAccounts
      || []
    )
    const accountSet = new Set(nextAccounts)
    if (explicit.length) {
      return explicit.filter((account) => !accountSet.size || accountSet.has(account))
    }

    return uniqueAccounts(
      infos
        .filter((info) => {
          const keysReady = !!(info.keysReady || info.keyReady || info.switchable)
          const hasDbKey = !!(info.dbKeyPresent || info.db_key_present)
          const hasImageKey = !!(info.imageKeyPresent || info.image_key_present)
          return keysReady || (hasDbKey && hasImageKey)
        })
        .map((info) => info.account || info.name)
    ).filter((account) => !accountSet.size || accountSet.has(account))
  }

  const accountInfoByName = computed(() => {
    const out = {}
    for (const info of Array.isArray(accountInfos.value) ? accountInfos.value : []) {
      const account = normalizeAccountName(info?.account || info?.name)
      if (!account) continue
      out[account] = info
    }
    return out
  })

  if (process.client) {
    watch(selectedAccount, (next) => {
      writeSelectedAccount(next)
    })
  }

  const ensureLoaded = async ({ force = false } = {}) => {
    if (!process.client) return
    if (loadPromise && !force) {
      await loadPromise
      return
    }
    if (loaded.value && !force) return

    const version = ++loadVersion
    loadPromise = (async () => {
      loading.value = true
      error.value = ''

      if (!isSessionWindow && !selectedAccount.value) {
        const cached = readSelectedAccount()
        if (cached) selectedAccount.value = cached
      }

      try {
        const target = isSessionWindow
          ? sessionTarget.value || await window.wechatDesktop.getSessionWindowContext()
          : null
        const resp = await $fetch('/chat/accounts', { baseURL: _apiBase, timeout: 15_000, retry: 0 })
        if (version !== loadVersion) return
        if (!Array.isArray(resp?.accounts) || resp.accounts.some(name => typeof name !== 'string' || !name.trim())) {
          throw new Error('账号列表响应无效，请检查 xwechat 后端。')
        }
        const nextAccounts = uniqueAccounts(resp.accounts)
        if (isSessionWindow) {
          if (typeof target?.username !== 'string' || !target.username || !nextAccounts.includes(target.account)) {
            throw new Error('独立窗口的固定会话或账号不可用')
          }
          const scopedAccounts = [target.account]
          accounts.value = scopedAccounts
          accountInfos.value = normalizeAccountInfos(resp, scopedAccounts).filter(item => item.account === target.account)
          switchableAccounts.value = []
          sessionTarget.value = Object.freeze({ account: target.account, username: target.username })
          selectedAccount.value = target.account
          loaded.value = true
          return
        }
        accounts.value = nextAccounts
        accountInfos.value = normalizeAccountInfos(resp, nextAccounts)
        switchableAccounts.value = deriveSwitchableAccounts(resp, accountInfos.value, nextAccounts)

        const preferred = String(selectedAccount.value || '').trim()
        const defaultAccount = String(resp?.default_account || '').trim()
        const defaultSwitchable = String(resp?.defaultSwitchableAccount || resp?.default_switchable_account || '').trim()
        const fallback = defaultSwitchable || defaultAccount || nextAccounts[0] || ''
        const selectableAccounts = uniqueAccounts([...nextAccounts, ...switchableAccounts.value])
        const nextSelected = preferred && selectableAccounts.includes(preferred) ? preferred : (fallback || null)

        selectedAccount.value = nextSelected
        writeSelectedAccount(nextSelected)
        loaded.value = true
      } catch (e) {
        if (version !== loadVersion) return
        accounts.value = []
        accountInfos.value = []
        switchableAccounts.value = []
        selectedAccount.value = null
        writeSelectedAccount(null)
        // 失败时保持未加载状态，后续进入页面或手动刷新可以重试。
        loaded.value = false
        error.value = e?.cause?.name === 'TimeoutError'
          ? '加载资料账号超时，请检查 xwechat 后端是否仍在运行。'
          : e?.message || '加载账号失败'
      } finally {
        if (version === loadVersion) loading.value = false
      }
    })()

    try {
      await loadPromise
    } finally {
      if (version === loadVersion) loadPromise = null
    }
  }

  return {
    accounts,
    accountInfos,
    accountInfoByName,
    switchableAccounts,
    selectedAccount,
    loading,
    error,
    loaded,
    sessionTarget,
    isSessionWindow,
    ensureLoaded,
    setSelectedAccount,
  }
})
