import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { restoreSearchPosition } from '~/composables/useSearchVisit'
import { isAbortError } from '~/utils/abort'

const extractErrorMessage = (cause, fallback) => {
  if (typeof cause?.data?.detail === 'string' && cause.data.detail.trim()) {
    return cause.data.detail
  }
  return cause?.message || fallback
}

const getErrorStatusCode = (cause) => Number(
  cause?.status || cause?.statusCode || cause?.response?.status || 0
)

export const useAccountRecordList = ({
  api,
  chatAccounts,
  selectedAccount,
  privacyStore,
  isSuspended,
  revision = computed(() => 0),
  pageSize = 80,
  keywordDebounceMs = 250,
  fetchPage,
  validateResponse = null,
  transformItems = null,
  applyResponse = null,
  afterApply = null,
  beforeLoad = null,
  onResetItems = null,
  onClearPageState = null,
  loadErrorMessage = '加载记录失败',
  missingAccountMessage = '未找到可用账号，先完成检测或导入。',
  snapshotChangeMessage = '',
  filterRefs = [],
  searchVisit = null,
  onBeforeMountInit = null,
  onInitialLoad = null,
  onUnmountCleanup = null,
}) => {
  const keyword = ref('')
  const items = ref([])
  const total = ref(0)
  const hasMore = ref(false)
  const loading = ref(false)
  const error = ref('')
  const actionError = ref('')
  const actionNotice = ref('')
  const snapshotGeneration = ref('')
  const returnedKey = ref('')
  const scrollEl = ref(null)

  let requestId = 0
  let keywordTimer = null
  let pendingController = null
  let restoringFilters = false
  let initialized = false
  let unmounted = false

  const abortPending = () => {
    if (keywordTimer) {
      clearTimeout(keywordTimer)
      keywordTimer = null
    }
    if (pendingController) {
      pendingController.abort()
      pendingController = null
    }
  }

  const resetItems = () => {
    items.value = []
    total.value = 0
    hasMore.value = false
    snapshotGeneration.value = ''
    returnedKey.value = ''
    error.value = ''
    actionError.value = ''
    actionNotice.value = ''
    onResetItems?.()
  }

  const clearPageState = () => {
    abortPending()
    requestId += 1
    loading.value = false
    onClearPageState?.()
    resetItems()
  }

  const tryRestoreVisit = async (accountId) => {
    if (!searchVisit) return false
    const {
      visit,
      clear: clearVisit,
      view,
      expectedPath = '',
      restoreFilters,
      applyRestoredPage,
      restoreErrorMessage = '恢复位置失败，请刷新重试。',
    } = searchVisit
    const saved = visit.value
    if (
      unmounted
      || !accountId
      || isSuspended.value
      || !saved
      || saved.view !== view
      || (expectedPath && saved.path !== expectedPath)
      || saved.account !== accountId
      || (saved.revision ?? 0) !== revision.value
    ) {
      return false
    }

    abortPending()
    const controller = new AbortController()
    pendingController = controller
    const rid = ++requestId
    loading.value = true
    error.value = ''
    actionError.value = ''
    actionNotice.value = ''

    restoringFilters = true
    try {
      keyword.value = saved.data?.filters?.keyword ?? ''
      restoreFilters?.(saved.data?.filters || {})
    } finally {
      restoringFilters = false
    }

    try {
      const status = await api.getSnapshotRefreshStatus({ account: accountId, signal: controller.signal })
      if (unmounted || controller.signal.aborted || rid !== requestId || saved !== visit.value || isSuspended.value) {
        return true
      }
      const currentGen = status?.generation ?? 'legacy'
      const savedGen = saved.target?.snapshotGeneration || saved.data?.page?.snapshotGeneration || 'legacy'
      if (status?.account !== accountId || currentGen !== savedGen) {
        resetItems()
        error.value = snapshotChangeMessage || '聊天快照已变化，请刷新列表。'
        return true
      }
      items.value = Array.isArray(saved.data?.page?.items) ? saved.data.page.items : []
      total.value = Number(saved.data?.page?.total || 0)
      hasMore.value = !!saved.data?.page?.hasMore
      applyRestoredPage?.(saved.data?.page || {})
      snapshotGeneration.value = savedGen
      returnedKey.value = saved.key || ''
      loading.value = false
      await nextTick()
      if (unmounted || controller.signal.aborted || rid !== requestId || saved !== visit.value || !scrollEl.value) {
        return true
      }
      restoreSearchPosition(scrollEl.value, saved)
      return true
    } catch (cause) {
      if (!unmounted && !isAbortError(cause, controller) && rid === requestId && !isSuspended.value) {
        resetItems()
        error.value = extractErrorMessage(cause, restoreErrorMessage)
      }
      return true
    } finally {
      restoringFilters = false
      if (saved === visit.value) clearVisit()
      if (pendingController === controller) pendingController = null
      if (rid === requestId) loading.value = false
    }
  }

  const loadItems = async (options = {}) => {
    if (unmounted || isSuspended.value) {
      if (!unmounted) clearPageState()
      return
    }
    const append = !!options.append
    abortPending()
    const rid = ++requestId
    beforeLoad?.(options)
    try {
      await chatAccounts.ensureLoaded()
    } catch (cause) {
      if (unmounted || rid !== requestId || isSuspended.value) return
      if (!append) resetItems()
      error.value = extractErrorMessage(cause, loadErrorMessage)
      return
    }
    if (unmounted || rid !== requestId || isSuspended.value) {
      if (!unmounted && isSuspended.value) clearPageState()
      return
    }
    const reqAccount = selectedAccount.value
    if (!reqAccount) {
      clearPageState()
      error.value = missingAccountMessage
      return
    }

    const controller = new AbortController()
    pendingController = controller
    loading.value = true
    error.value = ''
    actionError.value = ''
    if (!append) returnedKey.value = ''
    try {
      const response = await fetchPage({
        account: reqAccount,
        q: keyword.value || '',
        limit: pageSize,
        offset: append ? items.value.length : 0,
        signal: controller.signal,
        options,
      })
      if (unmounted || controller.signal.aborted || rid !== requestId || isSuspended.value || reqAccount !== selectedAccount.value) {
        return
      }
      if (response?.account && response.account !== reqAccount) {
        throw new Error('返回数据与当前账号不一致，请刷新重试。')
      }
      const respGen = String(response?.snapshotGeneration || 'legacy')
      if (snapshotChangeMessage && append && snapshotGeneration.value && respGen !== snapshotGeneration.value) {
        resetItems()
        throw new Error(snapshotChangeMessage)
      }
      validateResponse?.(response, { append, options, account: reqAccount })
      const rawItems = Array.isArray(response?.items) ? response.items : []
      const next = transformItems ? transformItems(rawItems, response, options) : rawItems
      items.value = append ? [...items.value, ...next] : next
      total.value = Number(response?.total || 0)
      hasMore.value = !!response?.hasMore
      snapshotGeneration.value = respGen
      applyResponse?.(response, { append, options, next })
      if (afterApply) {
        await afterApply(response, { append, options, next })
      }
    } catch (cause) {
      if (isAbortError(cause, controller) || rid !== requestId || isSuspended.value) return
      const statusCode = getErrorStatusCode(cause)
      if (statusCode === 423) {
        clearPageState()
        error.value = extractErrorMessage(cause, '应用已锁定，请解锁后重试。')
        return
      }
      if (!append) resetItems()
      error.value = extractErrorMessage(cause, loadErrorMessage)
    } finally {
      if (pendingController === controller) pendingController = null
      if (rid === requestId) loading.value = false
    }
  }

  watch(keyword, () => {
    if (restoringFilters || !initialized || isSuspended.value) return
    if (keywordTimer) clearTimeout(keywordTimer)
    keywordTimer = setTimeout(() => { void loadItems() }, keywordDebounceMs)
  }, { flush: 'sync' })

  for (const filterRef of filterRefs) {
    watch(filterRef, () => {
      if (restoringFilters || !initialized || isSuspended.value) return
      void loadItems()
    }, { flush: 'sync' })
  }

  watch(
    [() => selectedAccount.value, revision, isSuspended],
    ([nextAccount, nextRev, suspended], [prevAccount, prevRev, prevSuspended]) => {
      if (suspended) {
        clearPageState()
        return
      }
      if (!initialized) return
      if (nextAccount !== prevAccount || nextRev !== prevRev || (prevSuspended && !suspended)) {
        clearPageState()
        void loadItems()
      }
    },
    { flush: 'sync' },
  )

  onMounted(async () => {
    const mountContext = onBeforeMountInit?.()
    privacyStore?.init?.()
    try {
      await chatAccounts.ensureLoaded()
    } catch (cause) {
      if (unmounted) return
      initialized = true
      if (isSuspended.value) {
        clearPageState()
      } else {
        resetItems()
        error.value = extractErrorMessage(cause, loadErrorMessage)
      }
      return
    }
    if (unmounted) return
    initialized = true
    if (isSuspended.value) {
      clearPageState()
      return
    }
    if (onInitialLoad) {
      const handled = await onInitialLoad(mountContext)
      if (handled || unmounted || isSuspended.value) return
    }
    const restored = await tryRestoreVisit(selectedAccount.value)
    if (unmounted || isSuspended.value) return
    if (!restored) await loadItems()
  })

  onBeforeUnmount(() => {
    unmounted = true
    abortPending()
    requestId += 1
    onUnmountCleanup?.()
  })

  return {
    keyword,
    items,
    total,
    hasMore,
    loading,
    error,
    actionError,
    actionNotice,
    snapshotGeneration,
    returnedKey,
    scrollEl,
    abortPending,
    resetItems,
    clearPageState,
    loadItems,
    tryRestoreVisit,
    canReactToFilterChange: () => !restoringFilters && initialized && !isSuspended.value,
  }
}
