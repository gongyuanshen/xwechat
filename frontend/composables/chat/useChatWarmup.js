import { onActivated, onDeactivated, onMounted, onUnmounted, ref, unref, watch } from 'vue'
import { isAbortError } from '~/utils/abort'

const MAX_WARMED_KEYS = 64

const recordBoundedKey = (set, key) => {
  if (!key) return
  if (set.has(key)) return
  if (set.size >= MAX_WARMED_KEYS) {
    const oldest = set.values().next().value
    if (oldest !== undefined) set.delete(oldest)
  }
  set.add(key)
}

const resolveHoverTrigger = (target) => {
  if (!target || typeof target.closest !== 'function') return null

  const button = target.closest('button, input, img')
  if (!button) return null

  if (button.matches('[data-testid="chat-session-detail-btn"]')) {
    return { el: button, taskId: 'session-detail', dataWarmup: 'session-detail' }
  }
  if (button.matches('button[aria-label="语音转文字"]')) {
    return { el: button, taskId: 'voice-sidebar', dataWarmup: 'voice-status' }
  }
  if (button.matches('button[aria-label="媒体资源"]')) {
    return { el: button, taskId: 'resource-sidebar', dataWarmup: null }
  }
  if (button.matches('button[title*="查本会话"], button[title*="关闭搜索"]')) {
    return { el: button, taskId: 'chat-overlays', dataWarmup: null }
  }
  if (button.matches('button[aria-label="从这段聊天提问"], [data-testid="drawer-tab-ai"]')) {
    return { el: button, taskId: 'chat-agent', dataWarmup: null }
  }
  if (button.matches('button[aria-controls="group-members-sidebar"]')) {
    return { el: button, taskId: 'group-members', dataWarmup: null }
  }
  if (button.matches('input[aria-label="统一搜索"]')) {
    return { el: button, taskId: 'search-workspace', dataWarmup: null }
  }
  if (button.matches('[data-testid="today-overview-trigger"]')) {
    return { el: button, taskId: 'today-overview', dataWarmup: null }
  }

  if (button.matches('button')) {
    const label = String(button.textContent || '').trim()
    if (label.includes('消息回顾') && button.closest('[data-testid="session-list-header-actions"]')) {
      return { el: button, taskId: 'message-review', dataWarmup: null }
    }
    if (button.closest('[data-testid="session-detail-drawer"]')) {
      if (label.includes('聊天画像')) return { el: button, taskId: 'chat-insights', dataWarmup: null }
      if (label.includes('生成聊天纪要')) return { el: button, taskId: 'chat-minutes', dataWarmup: null }
    }
  }

  if (
    button.matches('img')
    && (button.closest('.message-list') || button.closest('[data-testid="message-image"]'))
  ) {
    return { el: button, taskId: 'chat-overlays', dataWarmup: null }
  }

  return null
}

export const resolveHoverPreloadIntent = (target) => {
  const match = resolveHoverTrigger(target)
  if (!match) return null
  return { taskId: match.taskId, dataWarmup: match.dataWarmup }
}

export const useChatWarmup = ({
  rootRef,
  active,
  ready,
  suspended,
  syncing,
  loadingContacts,
  loadingMessages,
  detailDrawerOpen = null,
  selectedAccount,
  selectedContact,
  snapshotGeneration,
  api,
  refreshVoiceTranscriptionStatus = null,
  preload = null,
  hoverDataDelayMs = 110,
  idleWarmupDelayMs = 1200,
  idleTimeoutMs = 2000,
} = {}) => {
  const lastWarmupError = ref('')
  const warmedDetailKeys = new Set()
  const inFlightDetailKeys = new Map()
  const buildDetailKey = (account, username, generation) => `${account}::${username}::${generation}`

  let mounted = false
  let attachedEl = null
  let activeHoverEl = null
  let idleTimerId = null
  let idleCallbackId = null
  let hoverDataTimerId = null
  let activeWarmupController = null
  let hoverWarmupController = null

  const readAccount = () => String(unref(selectedAccount) || '').trim()
  const readUsername = () => String(unref(selectedContact)?.username || '').trim()
  const readGeneration = () => String(unref(snapshotGeneration) || 'legacy').trim() || 'legacy'

  const canWarmupBase = () => Boolean(
    mounted
    && unref(active) !== false
    && Boolean(unref(ready))
    && !unref(suspended)
    && readAccount(),
  )

  const canRunIdleWarmup = () => Boolean(
    canWarmupBase()
    && !unref(syncing)
    && !unref(loadingContacts)
    && !unref(loadingMessages)
    && !unref(detailDrawerOpen)
    && readUsername(),
  )

  const clearIdleSchedule = () => {
    if (idleTimerId !== null) {
      clearTimeout(idleTimerId)
      idleTimerId = null
    }
    if (idleCallbackId !== null) {
      if (typeof window !== 'undefined' && typeof window.cancelIdleCallback === 'function') {
        window.cancelIdleCallback(idleCallbackId)
      }
      idleCallbackId = null
    }
  }

  const clearHoverDataSchedule = () => {
    if (hoverDataTimerId !== null) {
      clearTimeout(hoverDataTimerId)
      hoverDataTimerId = null
    }
  }

  const abortControllers = () => {
    if (activeWarmupController) {
      activeWarmupController.abort()
      activeWarmupController = null
    }
    if (hoverWarmupController) {
      hoverWarmupController.abort()
      hoverWarmupController = null
    }
  }

  const cancelAllWarmups = () => {
    activeHoverEl = null
    clearIdleSchedule()
    clearHoverDataSchedule()
    abortControllers()
  }

  const warmSessionDetail = async ({ account, username, generation, signal }) => {
    if (!account || !username || !api || unref(detailDrawerOpen) || unref(syncing)) return false
    if (typeof api.getChatSessionDetailExtra !== 'function') return false
    if (signal?.aborted) return false
    const key = buildDetailKey(account, username, generation)
    if (warmedDetailKeys.has(key)) return true
    if (inFlightDetailKeys.has(key)) return false

    const token = Symbol(key)
    inFlightDetailKeys.set(key, token)
    const releaseInFlight = () => {
      if (inFlightDetailKeys.get(key) === token) {
        inFlightDetailKeys.delete(key)
      }
    }
    signal?.addEventListener('abort', releaseInFlight, { once: true })

    try {
      await api.getChatSessionDetailExtra({ account, username, source: 'auto', refresh: false, signal })
      if (
        signal?.aborted
        || readAccount() !== account
        || readUsername() !== username
        || readGeneration() !== generation
        || unref(suspended)
      ) {
        return false
      }
      recordBoundedKey(warmedDetailKeys, key)
      lastWarmupError.value = ''
      return true
    } catch (error) {
      if (isAbortError(error, { signal })) return false
      lastWarmupError.value = '会话详情缓存预热失败'
      console.warn('[chat-warmup] session-detail warmup failed', {
        status: Number(error?.status || error?.statusCode || 0),
        code: String(error?.code || ''),
      })
      return false
    } finally {
      signal?.removeEventListener('abort', releaseInFlight)
      releaseInFlight()
    }
  }

  const warmVoiceStatus = async () => {
    if (typeof refreshVoiceTranscriptionStatus !== 'function') return false
    try {
      await refreshVoiceTranscriptionStatus({ force: false })
      lastWarmupError.value = ''
      return true
    } catch (error) {
      lastWarmupError.value = '语音转文字状态预热失败'
      console.warn('[chat-warmup] voice-status warmup failed', {
        status: Number(error?.status || error?.statusCode || 0),
        code: String(error?.code || ''),
      })
      return false
    }
  }

  const runIdleWarmup = async () => {
    if (!canRunIdleWarmup()) return
    const account = readAccount()
    const username = readUsername()
    const generation = readGeneration()
    const key = buildDetailKey(account, username, generation)
    if (warmedDetailKeys.has(key) || inFlightDetailKeys.has(key)) return
    if (activeWarmupController) {
      activeWarmupController.abort()
    }
    const controller = new AbortController()
    activeWarmupController = controller
    try {
      await warmSessionDetail({ account, username, generation, signal: controller.signal })
    } finally {
      if (activeWarmupController === controller) {
        activeWarmupController = null
      }
    }
  }

  const scheduleIdleWarmup = () => {
    clearIdleSchedule()
    if (!canRunIdleWarmup()) return
    const delay = Math.max(0, Number(idleWarmupDelayMs) || 0)
    idleTimerId = setTimeout(() => {
      idleTimerId = null
      if (!canRunIdleWarmup()) return
      if (typeof window !== 'undefined' && typeof window.requestIdleCallback === 'function') {
        idleCallbackId = window.requestIdleCallback(() => {
          idleCallbackId = null
          void runIdleWarmup()
        }, { timeout: Math.max(100, Number(idleTimeoutMs) || 2000) })
      } else {
        void runIdleWarmup()
      }
    }, delay)
  }

  const triggerHoverDataWarmup = (kind) => {
    clearHoverDataSchedule()
    if (!kind || !canWarmupBase()) return
    if (kind === 'session-detail' && (unref(syncing) || unref(detailDrawerOpen))) return
    const account = readAccount()
    const username = readUsername()
    const generation = readGeneration()
    const delay = Math.max(0, Number(hoverDataDelayMs) || 0)
    hoverDataTimerId = setTimeout(() => {
      hoverDataTimerId = null
      if (!canWarmupBase() || readAccount() !== account) return
      if (kind === 'voice-status') {
        void warmVoiceStatus()
        return
      }
      if (kind !== 'session-detail') return
      if (unref(syncing) || unref(detailDrawerOpen) || !username || readUsername() !== username || readGeneration() !== generation) return
      const key = buildDetailKey(account, username, generation)
      if (warmedDetailKeys.has(key) || inFlightDetailKeys.has(key)) return
      if (hoverWarmupController) hoverWarmupController.abort()
      const controller = new AbortController()
      hoverWarmupController = controller
      const run = async () => {
        try {
          await warmSessionDetail({ account, username, generation, signal: controller.signal })
        } finally {
          if (hoverWarmupController === controller) {
            hoverWarmupController = null
          }
        }
      }
      void run()
    }, delay)
  }

  const onTriggerIntent = (event) => {
    if (unref(suspended) || unref(active) === false) return
    const match = resolveHoverTrigger(event?.target)
    if (!match) return
    if (activeHoverEl === match.el) return
    activeHoverEl = match.el
    if (match.taskId && typeof preload?.prioritize === 'function') {
      void preload.prioritize(match.taskId)
    }
    if (match.dataWarmup) {
      triggerHoverDataWarmup(match.dataWarmup)
    }
  }

  const onTriggerLeave = (event) => {
    const match = resolveHoverTrigger(event?.target)
    if (!match) return
    const nextTarget = event?.relatedTarget
    if (nextTarget && typeof match.el.contains === 'function' && match.el.contains(nextTarget)) {
      return
    }
    if (activeHoverEl === match.el) {
      activeHoverEl = null
    }
    if (match.dataWarmup) {
      clearHoverDataSchedule()
    }
  }

  const detachListeners = () => {
    activeHoverEl = null
    if (!attachedEl) return
    attachedEl.removeEventListener('pointerover', onTriggerIntent)
    attachedEl.removeEventListener('focusin', onTriggerIntent)
    attachedEl.removeEventListener('pointerout', onTriggerLeave)
    attachedEl.removeEventListener('focusout', onTriggerLeave)
    attachedEl = null
  }

  const attachListeners = () => {
    const el = unref(rootRef)
    if (attachedEl === el) return
    detachListeners()
    if (!el || typeof el.addEventListener !== 'function') return
    el.addEventListener('pointerover', onTriggerIntent, { passive: true })
    el.addEventListener('focusin', onTriggerIntent, { passive: true })
    el.addEventListener('pointerout', onTriggerLeave, { passive: true })
    el.addEventListener('focusout', onTriggerLeave, { passive: true })
    attachedEl = el
  }

  watch(
    () => unref(rootRef),
    () => {
      if (mounted && unref(active) !== false) attachListeners()
    },
  )

  watch(
    () => [
      unref(active),
      unref(ready),
      unref(suspended),
      unref(syncing),
      unref(loadingContacts),
      unref(loadingMessages),
      Boolean(unref(detailDrawerOpen)),
      readAccount(),
      readUsername(),
      readGeneration(),
    ],
    () => {
      cancelAllWarmups()
      if (canRunIdleWarmup()) {
        scheduleIdleWarmup()
      }
    },
    { flush: 'post' },
  )

  onMounted(() => {
    mounted = true
    if (unref(active) !== false) {
      attachListeners()
      scheduleIdleWarmup()
    }
  })

  onActivated(() => {
    mounted = true
    if (unref(active) !== false) {
      attachListeners()
      scheduleIdleWarmup()
    }
  })

  onDeactivated(() => {
    detachListeners()
    cancelAllWarmups()
  })

  onUnmounted(() => {
    mounted = false
    detachListeners()
    cancelAllWarmups()
  })

  return {
    lastWarmupError,
    warmedDetailKeys,
    inFlightDetailKeys,
    cancelAllWarmups,
    scheduleIdleWarmup,
  }
}
