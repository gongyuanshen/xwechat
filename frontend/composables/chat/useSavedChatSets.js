import { onScopeDispose, ref, unref, watch } from 'vue'

export const MAX_CHAT_SET_NAME_LENGTH = 48

export function dedupeChatSetUsernames(list) {
  const seen = new Set()
  const result = []
  for (const raw of Array.isArray(list) ? list : []) {
    if (typeof raw !== 'string') continue
    const username = raw.trim()
    if (!username || seen.has(username)) continue
    seen.add(username)
    result.push(username)
  }
  return result
}

export function normalizeChatSetCandidate(item) {
  const username = typeof item?.username === 'string' ? item.username.trim() : ''
  if (!username) return null
  const name = String(item?.name || item?.displayName || username).trim() || username
  const displayName = String(item?.displayName || item?.name || username).trim() || username
  const isGroup = item?.isGroup != null ? !!item.isGroup : username.endsWith('@chatroom')
  const supported = item?.supported !== false
  const reason = supported
    ? ''
    : String(item?.reason || '当前功能不支持此会话').trim() || '当前功能不支持此会话'
  return {
    username,
    name,
    displayName,
    isGroup,
    supported,
    reason,
  }
}

export function expandChatSetMembers(setUsernames, candidates) {
  const candidateMap = new Map()
  for (const raw of Array.isArray(candidates) ? candidates : []) {
    const normalized = normalizeChatSetCandidate(raw)
    if (!normalized || candidateMap.has(normalized.username)) continue
    candidateMap.set(normalized.username, normalized)
  }

  const valid = []
  const unsupported = []
  const missing = []

  for (const username of dedupeChatSetUsernames(setUsernames)) {
    const found = candidateMap.get(username)
    if (!found) {
      missing.push({
        username,
        name: username,
        displayName: username,
        isGroup: username.endsWith('@chatroom'),
        supported: false,
        reason: '当前账号下未找到该会话或已不可访问',
      })
    } else if (!found.supported) {
      unsupported.push(found)
    } else {
      valid.push(found)
    }
  }

  return { valid, unsupported, missing, byUsername: candidateMap }
}

export function validateChatSetRecord(item, expectedAccount) {
  if (!item || typeof item !== 'object' || Array.isArray(item)) {
    throw new Error('本地会话组合数据格式异常')
  }
  if (typeof item.id !== 'string' || !item.id.trim()) {
    throw new Error('本地会话组合缺少有效标识')
  }
  if (typeof item.account !== 'string' || item.account !== expectedAccount) {
    throw new Error('本地会话组合账号归属不匹配')
  }
  if (
    typeof item.name !== 'string'
    || !item.name.trim()
    || item.name.length > MAX_CHAT_SET_NAME_LENGTH
  ) {
    throw new Error('本地会话组合名称无效')
  }
  if (
    !Array.isArray(item.usernames)
    || item.usernames.length === 0
    || item.usernames.some(u => typeof u !== 'string' || !u.trim() || u !== u.trim())
  ) {
    throw new Error('本地会话组合成员列表无效')
  }
  const unique = new Set(item.usernames)
  if (unique.size !== item.usernames.length) {
    throw new Error('本地会话组合包含重复成员')
  }
  if (!Number.isInteger(item.revision) || item.revision < 1) {
    throw new Error('本地会话组合版本号无效')
  }
  if (typeof item.updated !== 'number' || !Number.isFinite(item.updated) || item.updated < 0) {
    throw new Error('本地会话组合更新时间无效')
  }
  return {
    id: item.id,
    account: item.account,
    name: item.name,
    usernames: [...item.usernames],
    revision: item.revision,
    updated: item.updated,
  }
}

const resolveAiApi = () => (typeof useAiApi === 'function' ? useAiApi() : null)

export function useSavedChatSets(accountSource, options = {}) {
  const initialApi = resolveAiApi()
  const getApi = () => initialApi || resolveAiApi()
  const onError = typeof options?.onError === 'function' ? options.onError : null

  const sets = ref([])
  const loading = ref(false)
  const saving = ref(false)
  const error = ref('')

  let loadGeneration = 0
  let mutationGeneration = 0
  let loadController = null
  let disposed = false

  const readAccount = () => {
    const raw = typeof accountSource === 'function' ? accountSource() : unref(accountSource)
    return typeof raw === 'string' ? raw.trim() : ''
  }

  const abortLoad = () => {
    if (loadController) {
      try {
        loadController.abort()
      } catch {
        // Ignore abort cleanup issues in synthetic test environments.
      }
      loadController = null
    }
  }

  const reset = () => {
    loadGeneration += 1
    mutationGeneration += 1
    abortLoad()
    sets.value = []
    loading.value = false
    saving.value = false
    error.value = ''
  }

  const reportError = (message) => {
    const text = String(message || '本地会话组合操作失败')
    error.value = text
    onError?.(text)
  }

  const load = async () => {
    const account = readAccount()
    if (!account) {
      reset()
      return []
    }
    abortLoad()
    const controller = typeof AbortController === 'function' ? new AbortController() : null
    loadController = controller
    const gen = ++loadGeneration
    loading.value = true
    error.value = ''

    try {
      const api = getApi()
      if (!api?.request) {
        throw new Error('本地会话组合接口暂不可用')
      }
      const requestOptions = { query: { account } }
      if (controller) requestOptions.signal = controller.signal
      const result = await api.request('/chat-sets', requestOptions)
      if (disposed || gen !== loadGeneration || account !== readAccount()) {
        return []
      }
      if (!Array.isArray(result)) {
        throw new Error('本地会话组合列表返回格式异常')
      }
      const validated = result.map(item => validateChatSetRecord(item, account))
      sets.value = validated
      return validated
    } catch (err) {
      if (
        disposed
        || gen !== loadGeneration
        || account !== readAccount()
        || err?.name === 'AbortError'
      ) {
        return []
      }
      sets.value = []
      reportError(err?.message || '读取本地会话组合失败')
      return null
    } finally {
      if (loadController === controller) loadController = null
      if (!disposed && gen === loadGeneration) loading.value = false
    }
  }

  const createSet = async ({ name, usernames }) => {
    const account = readAccount()
    if (!account) {
      const err = new Error('请先选择有效账号')
      reportError(err.message)
      throw err
    }
    const cleanedName = String(name || '').trim()
    if (!cleanedName || cleanedName.length > MAX_CHAT_SET_NAME_LENGTH) {
      const err = new Error(`组合名称需为 1-${MAX_CHAT_SET_NAME_LENGTH} 个非空字符`)
      reportError(err.message)
      throw err
    }
    const deduped = dedupeChatSetUsernames(usernames)
    if (!deduped.length) {
      const err = new Error('请至少选择 1 个有效会话')
      reportError(err.message)
      throw err
    }

    const gen = mutationGeneration
    saving.value = true
    error.value = ''
    try {
      const api = getApi()
      if (!api?.request) {
        throw new Error('本地会话组合接口暂不可用')
      }
      const response = await api.request('/chat-sets', {
        method: 'POST',
        body: { account, name: cleanedName, usernames: deduped },
      })
      const validated = validateChatSetRecord(response, account)
      if (disposed || gen !== mutationGeneration || account !== readAccount()) {
        return null
      }
      sets.value = [validated, ...sets.value.filter(item => item.id !== validated.id)]
      return validated
    } catch (err) {
      if (!disposed && gen === mutationGeneration && account === readAccount()) {
        reportError(err?.message || '创建本地会话组合失败')
      }
      throw err
    } finally {
      if (!disposed && gen === mutationGeneration) saving.value = false
    }
  }

  const updateSet = async (setId, { name, usernames, revision } = {}) => {
    const account = readAccount()
    if (!account) {
      const err = new Error('请先选择有效账号')
      reportError(err.message)
      throw err
    }
    const body = { account }
    if (name !== undefined) {
      const cleanedName = String(name || '').trim()
      if (!cleanedName || cleanedName.length > MAX_CHAT_SET_NAME_LENGTH) {
        const err = new Error(`组合名称需为 1-${MAX_CHAT_SET_NAME_LENGTH} 个非空字符`)
        reportError(err.message)
        throw err
      }
      body.name = cleanedName
    }
    if (usernames !== undefined) {
      const deduped = dedupeChatSetUsernames(usernames)
      if (!deduped.length) {
        const err = new Error('请至少保留 1 个有效会话')
        reportError(err.message)
        throw err
      }
      body.usernames = deduped
    }
    if (revision !== undefined) {
      body.revision = revision
    }
    if (body.name === undefined && body.usernames === undefined) {
      const err = new Error('请提供需要修改的名称或成员')
      reportError(err.message)
      throw err
    }

    const gen = mutationGeneration
    saving.value = true
    error.value = ''
    try {
      const api = getApi()
      if (!api?.request) {
        throw new Error('本地会话组合接口暂不可用')
      }
      const response = await api.request(`/chat-sets/${encodeURIComponent(setId)}`, {
        method: 'PUT',
        body,
      })
      const validated = validateChatSetRecord(response, account)
      if (disposed || gen !== mutationGeneration || account !== readAccount()) {
        return null
      }
      sets.value = [validated, ...sets.value.filter(item => item.id !== validated.id)]
      return validated
    } catch (err) {
      if (!disposed && gen === mutationGeneration && account === readAccount()) {
        reportError(err?.message || '更新本地会话组合失败')
      }
      throw err
    } finally {
      if (!disposed && gen === mutationGeneration) saving.value = false
    }
  }

  const deleteSet = async (setId) => {
    const account = readAccount()
    if (!account) {
      const err = new Error('请先选择有效账号')
      reportError(err.message)
      throw err
    }

    const gen = mutationGeneration
    saving.value = true
    error.value = ''
    try {
      const api = getApi()
      if (!api?.request) {
        throw new Error('本地会话组合接口暂不可用')
      }
      await api.request(`/chat-sets/${encodeURIComponent(setId)}`, {
        method: 'DELETE',
        query: { account },
      })
      if (disposed || gen !== mutationGeneration || account !== readAccount()) {
        return false
      }
      sets.value = sets.value.filter(item => item.id !== setId)
      return true
    } catch (err) {
      if (!disposed && gen === mutationGeneration && account === readAccount()) {
        reportError(err?.message || '删除本地会话组合失败')
      }
      throw err
    } finally {
      if (!disposed && gen === mutationGeneration) saving.value = false
    }
  }

  watch(readAccount, () => {
    reset()
  }, { flush: 'sync' })

  onScopeDispose(() => {
    disposed = true
    reset()
  })

  return {
    sets,
    loading,
    saving,
    error,
    load,
    createSet,
    updateSet,
    deleteSet,
    reset,
    abortLoad,
  }
}
