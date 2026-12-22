import { computed, nextTick, onScopeDispose, reactive, watch } from 'vue'

const nonblank = value => typeof value === 'string' && !!value.trim()

const validateList = (data, account, username, generation) => {
  if (data?.account !== account || data.username !== username || !nonblank(data.snapshotGeneration) ||
      (generation !== undefined && data.snapshotGeneration !== generation)) {
    throw new Error('账号、群聊或快照已变化，请刷新置顶消息。')
  }
  if (!Array.isArray(data.items) || !['success', 'unsupported'].includes(data.status) ||
      (data.status === 'unsupported' && (!nonblank(data.reason) || data.items.length))) {
    throw new Error('置顶消息列表格式不正确。')
  }
  const ids = new Set()
  for (const item of data.items) {
    const id = item?.serverIdStr
    if (typeof id !== 'string' || !/^[1-9]\d*$/.test(id) || ids.has(id) ||
        !(item.status === 'available' ? nonblank(item.anchorId) && nonblank(item.preview)
          : ['missing', 'ambiguous'].includes(item.status) && nonblank(item.reason))) {
      throw new Error('置顶消息的标识或原文状态不正确。')
    }
    ids.add(id)
  }
}

export const useGroupPins = ({ api, account, contact, active, revision, snapshot, locateByAnchorId }) => {
  const username = computed(() => contact.value?.isGroup ? contact.value.username : '')
  const generation = computed(() => snapshot.value ? snapshot.value.generation ?? 'legacy' : undefined)
  const pins = reactive({
    visible: computed(() => !!(active.value && account.value && username.value)),
    status: '', items: [], reason: '', expanded: false,
    refresh, open, toggle() { pins.expanded = !pins.expanded }
  })
  let controller, listGeneration

  function fail(action, error) {
    pins.status = 'error'
    pins.reason = action + '：' + error.message
    pins.items = []
  }

  async function refresh() {
    controller?.abort()
    pins.expanded = false
    pins.items = []
    pins.reason = ''
    if (!pins.visible) return
    pins.status = 'loading'
    controller = new AbortController()
    const { signal } = controller
    // Invalidate immediately, but let account and conversation changes settle together.
    await nextTick()
    if (signal.aborted) return
    try {
      const data = await api.getGroupPins({ account: account.value, username: username.value, signal })
      if (signal.aborted) return
      validateList(data, account.value, username.value, generation.value)
      listGeneration = data.snapshotGeneration
      pins.items = data.items
      pins.reason = data.reason
      pins.status = data.status
    } catch (error) {
      if (!signal.aborted) fail('读取置顶消息失败', error)
    }
  }

  async function open(item) {
    if (pins.status !== 'success' || !pins.items.includes(item) || item.status !== 'available') return
    const { signal } = controller
    pins.status = 'jumping'
    pins.expanded = false
    try {
      await locateByAnchorId({
        kind: 'pin', label: '置顶消息', targetUsername: username.value,
        anchorId: item.anchorId, pinServerId: item.serverIdStr, snapshotGeneration: listGeneration,
        signal, throwOnError: true
      })
      if (!signal.aborted) pins.status = 'success'
    } catch (error) {
      if (!signal.aborted) fail('定位置顶消息失败', error)
    }
  }

  watch([account, username, active, revision, generation, () => snapshot.value?.revision], refresh,
    { immediate: true, flush: 'sync' })
  onScopeDispose(() => controller?.abort())
  return pins
}
