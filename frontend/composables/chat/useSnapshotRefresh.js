import { computed, onMounted, onUnmounted, ref, watch } from 'vue'

const snapshotStatusError = ({ stage, type, message, code }) =>
  Object.assign(new Error([stage, type, message].filter(Boolean).join(' · ')), { code })
const WATCHER_FINISHING = 'snapshot_refresh_finishing'

export const useSnapshotRefresh = ({
  api,
  selectedAccount,
  active,
  onPublished,
  getDisplayedGeneration,
  manageWatcher = true,
  shouldDeferViewUpdate = null,
  onDeferred = null,
  activePollIntervalMs = 1500,
  idlePollIntervalMs = 15000,
}) => {
  const status = ref(null)
  const loading = ref(false)
  const failure = ref(null)
  const error = computed(() => failure.value?.message ?? '')
  const errorCode = computed(() => failure.value?.code ?? '')
  const paused = ref(false)
  const appLocked = ref(false)
  const backendChanging = ref(false)
  const suspended = computed(() => appLocked.value || backendChanging.value)
  const manualRefreshPending = ref(false)
  const commandPending = ref(false)
  const pendingUpdate = ref(null)
  const hasPendingUpdate = computed(() => Boolean(pendingUpdate.value))
  const applyingPendingUpdate = ref(false)
  const enabled = computed(() => !!status.value?.enabled)
  const otherAccount = computed(() => {
    if (!manageWatcher) return ''
    const account = status.value?.active_account
    return account && account !== selectedAccount.value ? account : ''
  })
  const syncing = computed(() => !paused.value && !suspended.value && (commandPending.value || manualRefreshPending.value
    || !!status.value?.running || !!otherAccount.value || (loading.value && !status.value)))
  let mounted = false
  let requestVersion = 0
  let controller = null
  let timer = null
  let appliedRevision = null
  let appliedArchiveGeneration = null
  let busyManualRequestId = null
  let viewRefreshRequired = false
  let stoppingAccount = ''
  let pending = null
  let inFlight = null
  let subscription = null
  let subscriptionToken = null
  let subscriptionOpen = false
  let pendingVisibilityRefresh = false
  let publishVersion = 0
  let pendingApplyToken = 0
  let pendingApplyPromise = null
  let removeAppLockListener = null
  let removeBackendListener = null
  let removeVisibilityListener = null

  const isPageHidden = () => typeof document !== 'undefined' && document.visibilityState === 'hidden'

  const isSubscriptionHealthy = () => Boolean(
    subscription && (subscriptionOpen || subscription.readyState === 1)
  )

  const isIdleWaiting = () => Boolean(
    status.value?.enabled
    && !status.value?.running
    && !manualRefreshPending.value
    && !commandPending.value
    && !otherAccount.value
    && status.value?.phase === 'waiting'
    && (!viewRefreshRequired || Boolean(pendingUpdate.value))
  )

  const getNextPollDelayMs = () => {
    if (isPageHidden() && !manualRefreshPending.value && !commandPending.value && !otherAccount.value) {
      return null
    }
    if (isIdleWaiting() && isSubscriptionHealthy()) {
      return idlePollIntervalMs
    }
    return activePollIntervalMs
  }

  const scheduleNextPoll = () => {
    clearTimeout(timer)
    timer = null
    if (!mounted || !active.value || suspended.value || paused.value) return
    if (!(status.value?.enabled || status.value?.running || status.value?.active_account)) return
    const delay = getNextPollDelayMs()
    if (delay == null) {
      pendingVisibilityRefresh = true
      return
    }
    timer = setTimeout(() => { void request() }, delay)
  }

  const closeSubscription = () => {
    subscription?.close()
    subscription = null
    subscriptionToken = null
    subscriptionOpen = false
  }

  const cancel = () => {
    ++requestVersion
    ++pendingApplyToken
    pendingApplyPromise = null
    clearTimeout(timer)
    timer = null
    pending = null
    controller?.abort()
    controller = null
    loading.value = false
    commandPending.value = false
    applyingPendingUpdate.value = false
    closeSubscription()
  }

  const update = async ({ account, version, manual, refreshView, applyPending = false }) => {
    const requestController = new AbortController()
    controller = requestController
    const current = () => version === requestVersion && account === selectedAccount.value && active.value && !suspended.value && mounted
    if (!current() || (paused.value && !manual)) return
    if (manual) {
      failure.value = null
      paused.value = false
      manualRefreshPending.value = true
    }
    clearTimeout(timer)
    loading.value = true
    try {
      const params = { account, signal: requestController.signal }
      let response = await api.getSnapshotRefreshStatus(params)
      if (!current()) return
      if (response.account !== account) throw new Error('同步状态返回的账号与请求账号不一致')
      if (typeof response.refresh_available !== 'boolean') throw new Error('同步状态缺少 refresh_available 字段')
      status.value = response
      if (appliedRevision === null) appliedRevision = response.revision

      // A cancelled HTTP request cannot undo an accepted backend command.
      // The queue awaits each POST without a view-scoped abort signal before
      // reconciling the most recently selected account.
      if (otherAccount.value) {
        if (stoppingAccount !== otherAccount.value) {
          stoppingAccount = otherAccount.value
          commandPending.value = true
          await api.stopSnapshotRefresh({ account: stoppingAccount })
        }
        return
      }
      stoppingAccount = ''
      if (response.error && !manual) {
        throw snapshotStatusError(response.error)
      }
      if (!manual && response.phase === 'stopped' && busyManualRequestId !== null
          && !(response.completed_request_id >= busyManualRequestId)) {
        throw new Error('同步已停止，本次手动刷新未完成。')
      }
      if (response.refresh_available) {
        if (manageWatcher) {
          const finishing = !response.enabled && response.active_account === account
            && (!response.running || response.phase === 'stopping')
          if (manual && (finishing || (response.user_paused && response.running))) {
            failure.value = { code: WATCHER_FINISHING, message: '当前同步任务尚未结束，请稍后重试恢复。' }
            manualRefreshPending.value = false
            busyManualRequestId = null
            return
          }
          if (!finishing && failure.value?.code === WATCHER_FINISHING) failure.value = null
          // An idle-looking worker still owns the account until the backend releases it.
          if (!response.active_account && !response.enabled && !response.running && (!response.user_paused || manual)) {
            commandPending.value = true
            response = await api.startSnapshotRefresh({ account, interval_seconds: 30, ...(manual ? { resume: true } : {}) })
          } else if (manual && !response.running) {
            const wasSourceBusy = response.phase === 'source_busy'
            commandPending.value = true
            response = await api.refreshSnapshotOnce({ account })
            if (!current()) return
            if (wasSourceBusy && !response.error) {
              if (!Number.isSafeInteger(response.request_id) || response.request_id < 1) {
                throw new Error('等待同步的手动刷新缺少请求编号。')
              }
              busyManualRequestId = response.request_id
            }
          }
        }
        if (!current()) return
        if (response.account !== account) throw new Error('同步状态返回的账号与请求账号不一致')
        status.value = response
        if (response.error) {
          throw snapshotStatusError(response.error)
        }
        if (!subscription) {
          const token = Symbol('snapshot-subscription')
          subscriptionToken = token
          subscriptionOpen = false
          subscription = api.subscribeSnapshotRefresh({
            account,
            onOpen: () => {
              if (!current() || subscriptionToken !== token) return
              subscriptionOpen = true
              if (timer && isIdleWaiting() && !paused.value) {
                scheduleNextPoll()
              }
            },
            onChange: () => {
              if (!current() || subscriptionToken !== token || paused.value) return
              if (isPageHidden() && !manualRefreshPending.value) {
                pendingVisibilityRefresh = true
                return
              }
              void request()
            },
            onError: (cause) => {
              if (!current() || subscriptionToken !== token) return
              cancel()
              failure.value = { message: cause.message, code: cause.code }
              paused.value = true
              pendingUpdate.value = null
              manualRefreshPending.value = false
              busyManualRequestId = null
            },
          })
        }
      }
      const displayedGeneration = getDisplayedGeneration?.()
      const windowMismatch = displayedGeneration != null
        && displayedGeneration !== (response.generation ?? 'legacy')
      const waitingForManualRefresh = response.running || (busyManualRequestId !== null
        ? !(response.completed_request_id >= busyManualRequestId)
        : manageWatcher && response.phase === 'source_busy')
      const completedManualRefresh = manualRefreshPending.value && !waitingForManualRefresh
      const canApplyView = !manualRefreshPending.value || !waitingForManualRefresh
      // A publication and its completed anti-revoke archive are separate content
      // changes. Initial/repeated notifications only request a status check.
      // Apply an existing archive once too: it may have completed while the
      // initial message window was still loading the same snapshot generation.
      const contentChanged = response.revision !== appliedRevision || response.archive_generation !== appliedArchiveGeneration
      const needsViewUpdate = viewRefreshRequired || windowMismatch || refreshView || completedManualRefresh || contentChanged
      const forceImmediate = Boolean(manual || refreshView || applyPending || completedManualRefresh || manualRefreshPending.value)
      if (canApplyView && needsViewUpdate) {
        if (!forceImmediate && shouldDeferViewUpdate?.()) {
          const nextPending = {
            account,
            revision: response.revision,
            generation: response.generation ?? 'legacy',
            archiveGeneration: response.archive_generation ?? null,
          }
          const prevPending = pendingUpdate.value
          const deferredChanged = !prevPending
            || prevPending.account !== nextPending.account
            || prevPending.revision !== nextPending.revision
            || prevPending.generation !== nextPending.generation
            || prevPending.archiveGeneration !== nextPending.archiveGeneration
          pendingUpdate.value = nextPending
          viewRefreshRequired = true
          if (deferredChanged) {
            onDeferred?.(nextPending)
          }
        } else {
          viewRefreshRequired = true
          await onPublished({ account, revision: response.revision, generation: response.generation, signal: requestController.signal })
          if (!current()) return
          appliedRevision = response.revision
          appliedArchiveGeneration = response.archive_generation
          viewRefreshRequired = false
          pendingUpdate.value = null
          ++publishVersion
          if (completedManualRefresh) {
            manualRefreshPending.value = false
            busyManualRequestId = null
          }
        }
      }
    } catch (cause) {
      if (!current() || requestController.signal.aborted) return
      failure.value = {
        message: [cause.detail?.stage, cause.message].filter(Boolean).join(' · '),
        code: cause.code ?? cause.detail?.code,
      }
      paused.value = true
      pendingUpdate.value = null
      closeSubscription()
      stoppingAccount = ''
      manualRefreshPending.value = false
      busyManualRequestId = null
    } finally {
      if (current()) {
        loading.value = false
        commandPending.value = false
        controller = null
        // Status polling reports progress and control completion. Publication
        // notifications independently refresh the view as soon as it changes.
        scheduleNextPoll()
      }
    }
  }

  const request = (manual = false, refreshView = false, applyPending = false) => {
    if (!mounted || !active.value || suspended.value || !selectedAccount.value || (paused.value && !manual)) return Promise.resolve()
    clearTimeout(timer)
    timer = null
    if (manual) {
      failure.value = null
      paused.value = false
      manualRefreshPending.value = true
    }
    const hadOtherPending = Boolean(pending && !pending.applyPendingOnly)
    pending = {
      account: selectedAccount.value, version: requestVersion,
      manual: manual || !!pending?.manual,
      refreshView: refreshView || !!pending?.refreshView,
      applyPending: applyPending || !!pending?.applyPending,
      applyPendingOnly: Boolean(applyPending && !manual && !refreshView && !hadOtherPending),
    }
    if (!inFlight) {
      inFlight = (async () => {
        try {
          while (pending) {
            const next = pending
            pending = null
            if (next.applyPendingOnly && !pendingUpdate.value && !viewRefreshRequired) {
              continue
            }
            await update(next)
          }
        } finally {
          inFlight = null
        }
      })()
    }
    return inFlight
  }

  const setSuspended = (reason, blocked) => {
    if (!mounted || blocked === reason.value) return
    reason.value = blocked
    if (blocked) {
      cancel()
      pendingUpdate.value = null
      pendingVisibilityRefresh = false
      manualRefreshPending.value = false
      busyManualRequestId = null
      stoppingAccount = ''
      // Only a confirmed lock may recover a lock rejection that raced the desktop event.
      if (reason === appLocked && errorCode.value === 'APP_LOCK_LOCKED') {
        failure.value = null
        paused.value = false
      }
    } else {
      void request()
    }
  }

  watch(selectedAccount, () => {
    cancel()
    status.value = null
    failure.value = null
    paused.value = false
    pendingUpdate.value = null
    pendingVisibilityRefresh = false
    manualRefreshPending.value = false
    busyManualRequestId = null
    appliedRevision = null
    appliedArchiveGeneration = null
    viewRefreshRequired = false
    stoppingAccount = ''
    void request()
  }, { flush: 'sync' })
  watch(active, (value) => {
    cancel()
    pendingVisibilityRefresh = false
    if (value) void request()
  }, { flush: 'sync' })
  if (getDisplayedGeneration) {
    watch(getDisplayedGeneration, (generation) => {
      if (pendingUpdate.value) return
      if (status.value && generation != null
        && generation !== (status.value.generation ?? 'legacy')) void request()
    })
  }
  const onVisibilityChange = () => {
    if (!mounted || !active.value || suspended.value) return
    if (isPageHidden()) {
      if (!manualRefreshPending.value && !commandPending.value && !otherAccount.value && timer) {
        clearTimeout(timer)
        timer = null
        pendingVisibilityRefresh = true
      }
      return
    }
    if (!paused.value && (pendingVisibilityRefresh || status.value?.enabled || status.value?.running || status.value?.active_account)) {
      pendingVisibilityRefresh = false
      void request()
    }
  }
  onMounted(() => {
    mounted = true
    removeAppLockListener = window.wechatDesktop?.onAppLockChanged?.(value => setSuspended(appLocked, value))
    removeBackendListener = window.wechatDesktop?.onBackendChanging?.(value => setSuspended(backendChanging, value))
    if (typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', onVisibilityChange)
      removeVisibilityListener = () => document.removeEventListener('visibilitychange', onVisibilityChange)
    }
    void request()
  })
  onUnmounted(() => {
    mounted = false
    removeAppLockListener?.()
    removeBackendListener?.()
    removeVisibilityListener?.()
    removeVisibilityListener = null
    pendingVisibilityRefresh = false
    cancel()
    // The backend keeps the selected account current for other app pages.
    // It stops on backend shutdown or before syncing another selected account.
  })

  // A fixed session window refreshes its view, never the shared source watcher.
  const refresh = () => request(true, !manageWatcher)
  const applyPendingUpdate = () => {
    if (!pendingUpdate.value && !viewRefreshRequired) return Promise.resolve(false)
    if (!mounted || !active.value || suspended.value || !selectedAccount.value || paused.value) {
      return Promise.resolve(false)
    }
    if (applyingPendingUpdate.value && pendingApplyPromise) return pendingApplyPromise
    const token = ++pendingApplyToken
    const startPublishVersion = publishVersion
    applyingPendingUpdate.value = true
    const promise = request(false, false, true)
      .then(() => publishVersion > startPublishVersion)
      .finally(() => {
        if (pendingApplyToken === token) {
          applyingPendingUpdate.value = false
          pendingApplyPromise = null
        }
      })
    pendingApplyPromise = promise
    return promise
  }
  return {
    status, loading, error, errorCode, paused, enabled, otherAccount, syncing,
    pendingUpdate,
    hasPendingUpdate,
    applyingPendingUpdate,
    manualRefreshing: manualRefreshPending,
    refreshOnce: refresh,
    refreshView: () => request(false, true),
    applyPendingUpdate,
    retry: refresh,
  }
}
