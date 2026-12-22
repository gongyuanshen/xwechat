import { computed, reactive, ref } from 'vue'
import { loadSettingsDialog } from '~/composables/useSettingsDialog'
import { isAsyncModulePreloaded, preloadAsyncModule } from '~/utils/asyncComponent'

export const CHAT_PANEL_LOADERS = Object.freeze({
  ChatOverlays: () => import('~/components/chat/ChatOverlays.vue'),
  SessionDetailDrawer: () => import('~/components/chat/SessionDetailDrawer.vue'),
  ResourceSidebar: () => import('~/components/chat/ResourceSidebar.vue'),
  VoiceTranscriptionSidebar: () => import('~/components/chat/VoiceTranscriptionSidebar.vue'),
  ChatInsightsPanel: () => import('~/components/chat/ChatInsightsPanel.vue'),
  ChatAgentPanel: () => import('~/components/chat/ChatAgentPanel.vue'),
  SearchWorkspace: () => import('~/components/search/SearchWorkspace.vue'),
  GroupMembersSidebar: () => import('~/components/chat/GroupMembersSidebar.vue'),
  QuickSwitcher: () => import('~/components/chat/QuickSwitcher.vue'),
  MessageReview: () => import('~/components/chat/MessageReview.vue'),
  ChatMinutesDialog: () => import('~/components/chat/ChatMinutesDialog.vue'),
  TodayOverviewPopover: () => import('~/components/chat/TodayOverviewPopover.vue'),
})

export const APP_DIALOG_LOADERS = Object.freeze({
  SettingsDialog: loadSettingsDialog,
  GlobalSearchDialog: () => import('~/components/search/GlobalSearchDialog.vue'),
})

export const DEFAULT_APP_PRELOAD_TASKS = Object.freeze([
  // Tier 1: startup priority — highest measured cold-load latency and user-facing chat tools
  { id: 'chat-overlays', component: 'ChatOverlays', label: '查本会话与媒体预览', stage: 'startup', loader: CHAT_PANEL_LOADERS.ChatOverlays },
  { id: 'session-detail', component: 'SessionDetailDrawer', label: '会话详情与统计', stage: 'startup', loader: CHAT_PANEL_LOADERS.SessionDetailDrawer },
  { id: 'resource-sidebar', component: 'ResourceSidebar', label: '图片与视频资源', stage: 'startup', loader: CHAT_PANEL_LOADERS.ResourceSidebar },
  { id: 'voice-sidebar', component: 'VoiceTranscriptionSidebar', label: '语音转文字', stage: 'startup', loader: CHAT_PANEL_LOADERS.VoiceTranscriptionSidebar },
  { id: 'chat-insights', component: 'ChatInsightsPanel', label: '聊天画像', stage: 'startup', loader: CHAT_PANEL_LOADERS.ChatInsightsPanel },
  { id: 'chat-agent', component: 'ChatAgentPanel', label: 'AI 助手面板', stage: 'startup', loader: CHAT_PANEL_LOADERS.ChatAgentPanel },
  { id: 'settings-dialog', component: 'SettingsDialog', label: '应用设置', stage: 'startup', loader: APP_DIALOG_LOADERS.SettingsDialog },

  // Tier 2: idle continuation — secondary panels loaded smoothly via requestIdleCallback
  { id: 'search-workspace', component: 'SearchWorkspace', label: '统一搜索工作区', stage: 'idle', loader: CHAT_PANEL_LOADERS.SearchWorkspace },
  { id: 'group-members', component: 'GroupMembersSidebar', label: '群成员列表', stage: 'idle', loader: CHAT_PANEL_LOADERS.GroupMembersSidebar },
  { id: 'global-search', component: 'GlobalSearchDialog', label: '全局搜索', stage: 'idle', loader: APP_DIALOG_LOADERS.GlobalSearchDialog },
  { id: 'quick-switcher', component: 'QuickSwitcher', label: '快速切换会话', stage: 'idle', loader: CHAT_PANEL_LOADERS.QuickSwitcher },
  { id: 'message-review', component: 'MessageReview', label: '消息回顾', stage: 'idle', loader: CHAT_PANEL_LOADERS.MessageReview },
  { id: 'chat-minutes', component: 'ChatMinutesDialog', label: '聊天纪要', stage: 'idle', loader: CHAT_PANEL_LOADERS.ChatMinutesDialog },
  { id: 'today-overview', component: 'TodayOverviewPopover', label: '今日概览', stage: 'idle', loader: CHAT_PANEL_LOADERS.TodayOverviewPopover },
])

const nowMs = () => (typeof performance !== 'undefined' && typeof performance.now === 'function' ? performance.now() : Date.now())

const formatTaskError = (error) => {
  const message = String(error?.message || error || '').trim()
  return message || '组件模块预加载失败'
}

const validateTaskList = (rawTasks) => {
  if (!Array.isArray(rawTasks)) {
    throw new TypeError('预加载任务列表必须是数组')
  }
  const seen = new Set()
  return rawTasks.map((item, idx) => {
    const id = String(item?.id || '').trim()
    const label = String(item?.label || '').trim()
    const component = String(item?.component || id).trim()
    const stage = item?.stage === 'idle' ? 'idle' : 'startup'
    const loader = item?.loader
    if (!id) throw new TypeError(`第 ${idx + 1} 个预加载任务缺少有效 id`)
    if (seen.has(id)) throw new RangeError(`预加载任务 id 重复：${id}`)
    if (!label) throw new TypeError(`预加载任务 ${id} 缺少有效 label`)
    if (typeof loader !== 'function') throw new TypeError(`预加载任务 ${id} 缺少有效 loader 函数`)
    seen.add(id)
    return { id, component, label, stage, loader }
  })
}

export const createAppPreloadController = ({
  tasks: rawTasks = DEFAULT_APP_PRELOAD_TASKS,
  initialDelayMs: defaultInitialDelayMs = 350,
  startupConcurrency: defaultStartupConcurrency = 2,
  idleTimeoutMs: defaultIdleTimeoutMs = 300,
  autoHideDelayMs: defaultAutoHideDelayMs = 2200,
} = {}) => {
  const specs = validateTaskList(rawTasks)
  const specById = new Map(specs.map((spec) => [spec.id, spec]))
  const idByComponent = new Map(specs.map((spec) => [spec.component, spec.id]))

  const phase = ref('idle')
  const dismissed = ref(false)
  const autoHidden = ref(false)
  const totalDurationMs = ref(null)
  const tasks = reactive(
    specs.map((spec) => ({
      id: spec.id,
      component: spec.component,
      label: spec.label,
      stage: spec.stage,
      status: isAsyncModulePreloaded(spec.loader) ? 'loaded' : 'pending',
      durationMs: null,
      error: '',
    })),
  )

  const taskById = new Map(tasks.map((task) => [task.id, task]))
  const inFlightPromises = new Map()
  const extraResolvers = new Map()

  let runConfig = {
    initialDelayMs: defaultInitialDelayMs,
    startupConcurrency: defaultStartupConcurrency,
    idleTimeoutMs: defaultIdleTimeoutMs,
    autoHideDelayMs: defaultAutoHideDelayMs,
  }
  let startedAtMs = 0
  let paused = false
  let stopped = false
  let startedOnce = false
  let activeRunPromise = null
  let pendingDelayPromise = null
  let cancelPendingDelay = null
  let autoHideTimer = null
  const pendingIdleCancellers = new Set()

  const clearAutoHideTimer = () => {
    if (autoHideTimer !== null) {
      clearTimeout(autoHideTimer)
      autoHideTimer = null
    }
  }

  const clearScheduledTimers = () => {
    if (typeof cancelPendingDelay === 'function') {
      const fn = cancelPendingDelay
      cancelPendingDelay = null
      pendingDelayPromise = null
      fn()
    }
    for (const cancel of [...pendingIdleCancellers]) {
      pendingIdleCancellers.delete(cancel)
      cancel()
    }
    clearAutoHideTimer()
  }

  const totalCount = computed(() => tasks.length)
  const completedCount = computed(() => tasks.filter((t) => t.status === 'loaded').length)
  const failedCount = computed(() => tasks.filter((t) => t.status === 'failed').length)
  const loadingCount = computed(() => tasks.filter((t) => t.status === 'loading').length)
  const pendingCount = computed(() => tasks.filter((t) => t.status === 'pending').length)
  const settledCount = computed(() => completedCount.value + failedCount.value)
  const percent = computed(() => {
    if (totalCount.value === 0) return 100
    return Math.min(100, Math.max(0, Math.round((completedCount.value / totalCount.value) * 100)))
  })
  const activeTaskLabel = computed(() => {
    const running = tasks.find((t) => t.status === 'loading')
    if (running) return running.label
    const nextPending = tasks.find((t) => t.status === 'pending')
    if (nextPending) return nextPending.label
    return ''
  })
  const failedTasks = computed(() => (
    tasks
      .filter((t) => t.status === 'failed')
      .map((t) => ({ id: t.id, label: t.label, error: t.error }))
  ))
  const visible = computed(() => {
    if (dismissed.value) return false
    if (phase.value === 'idle') return false
    if (phase.value === 'ready' && autoHidden.value) return false
    return true
  })

  const waitDelay = (ms) => new Promise((resolve) => {
    if (ms <= 0) {
      resolve(true)
      return
    }
    let settled = false
    const done = (proceed) => {
      if (settled) return
      settled = true
      if (cancelPendingDelay === cancel) cancelPendingDelay = null
      resolve(proceed)
    }
    const timerId = setTimeout(() => done(true), ms)
    const cancel = () => {
      clearTimeout(timerId)
      done(false)
    }
    cancelPendingDelay = cancel
  })

  const waitSlice = (stage) => new Promise((resolve) => {
    let settled = false
    const done = (proceed) => {
      if (settled) return
      settled = true
      pendingIdleCancellers.delete(cancel)
      resolve(proceed)
    }
    let cancel
    if (stage === 'idle' && typeof window !== 'undefined' && typeof window.requestIdleCallback === 'function') {
      const idleId = window.requestIdleCallback(() => done(true), {
        timeout: Math.max(50, Number(runConfig.idleTimeoutMs) || 300),
      })
      cancel = () => {
        window.cancelIdleCallback?.(idleId)
        done(false)
      }
    } else {
      const delayMs = stage === 'idle' ? 40 : 0
      const timerId = setTimeout(() => done(true), delayMs)
      cancel = () => {
        clearTimeout(timerId)
        done(false)
      }
    }
    pendingIdleCancellers.add(cancel)
  })

  const hasPendingTasks = () => tasks.some((t) => t.status === 'pending')

  const runSingleTask = (id) => {
    if (stopped) return Promise.resolve(false)
    const task = taskById.get(id)
    const spec = specById.get(id)
    if (!task || !spec) return Promise.resolve(false)
    if (task.status === 'loaded') return Promise.resolve(true)
    if (inFlightPromises.has(id)) return inFlightPromises.get(id)

    task.status = 'loading'
    task.error = ''
    const started = nowMs()
    const promise = preloadAsyncModule(spec.loader)
      .then(async () => {
        const resolvers = extraResolvers.get(id)
        const hasResolvers = Boolean(resolvers && resolvers.size > 0)
        if (stopped) {
          if (hasResolvers) {
            task.status = 'pending'
            task.durationMs = null
          } else {
            task.durationMs = Number((nowMs() - started).toFixed(1))
            task.status = 'loaded'
          }
          task.error = ''
          return !hasResolvers
        }
        if (hasResolvers) {
          for (const resolver of [...resolvers]) {
            if (stopped) {
              task.status = 'pending'
              task.durationMs = null
              task.error = ''
              return false
            }
            await Promise.resolve(resolver())
          }
        }
        task.durationMs = Number((nowMs() - started).toFixed(1))
        task.status = 'loaded'
        task.error = ''
        return true
      })
      .catch((error) => {
        if (stopped) {
          task.status = 'pending'
          task.durationMs = null
          task.error = ''
          return false
        }
        task.durationMs = Number((nowMs() - started).toFixed(1))
        task.status = 'failed'
        task.error = formatTaskError(error)
        console.warn(`[app-preload] 预加载失败 (${task.id}):`, error)
        return false
      })
      .finally(() => {
        if (inFlightPromises.get(id) === promise) {
          inFlightPromises.delete(id)
        }
      })

    inFlightPromises.set(id, promise)
    return promise
  }

  const scheduleAutoHide = () => {
    clearAutoHideTimer()
    const delay = Number(runConfig.autoHideDelayMs)
    if (!Number.isFinite(delay)) return
    if (delay <= 0) {
      autoHidden.value = true
      return
    }
    autoHideTimer = setTimeout(() => {
      autoHideTimer = null
      if (phase.value === 'ready') {
        autoHidden.value = true
      }
    }, delay)
  }

  const finalizeRunState = () => {
    if (stopped) return
    if (pendingCount.value > 0 || loadingCount.value > 0) {
      phase.value = paused ? 'paused' : 'loading'
      return
    }
    if (failedCount.value > 0) {
      if (startedAtMs > 0 && (phase.value !== 'error' || totalDurationMs.value == null)) {
        totalDurationMs.value = Number((nowMs() - startedAtMs).toFixed(1))
      }
      phase.value = 'error'
      autoHidden.value = false
      clearAutoHideTimer()
      return
    }
    if (phase.value === 'ready') {
      if (!autoHidden.value && autoHideTimer === null) {
        scheduleAutoHide()
      }
      return
    }
    if (typeof cancelPendingDelay === 'function') {
      const fn = cancelPendingDelay
      cancelPendingDelay = null
      pendingDelayPromise = null
      fn()
    }
    if (startedAtMs > 0) {
      totalDurationMs.value = Number((nowMs() - startedAtMs).toFixed(1))
    }
    phase.value = 'ready'
    if (typeof window !== 'undefined' && typeof window.wechatDesktop?.logDebug === 'function') {
      try {
        window.wechatDesktop.logDebug('app-preload', 'complete', {
          totalCount: totalCount.value,
          completedCount: completedCount.value,
          totalDurationMs: totalDurationMs.value,
        })
      } catch (error) {
        console.warn('[app-preload] 写入调试日志失败:', error)
      }
    }
    scheduleAutoHide()
  }

  const runStage = async (stage, concurrency) => {
    const limit = Math.max(1, Number(concurrency) || 1)
    const worker = async () => {
      while (!stopped && !paused) {
        if (!tasks.some((t) => t.stage === stage && t.status === 'pending')) return
        if (stage === 'idle' || settledCount.value > 0) {
          const proceed = await waitSlice(stage)
          if (!proceed || stopped || paused) return
        }
        const next = tasks.find((t) => t.stage === stage && t.status === 'pending')
        if (!next) return
        await runSingleTask(next.id)
      }
    }
    await Promise.all(Array.from({ length: limit }, () => worker()))
  }

  const executePendingQueue = () => {
    if (activeRunPromise) return activeRunPromise
    const run = (async () => {
      let restartAfterExit = false
      try {
        if (totalCount.value === 0) {
          totalDurationMs.value = 0
          phase.value = 'ready'
          scheduleAutoHide()
          return
        }
        if (startedAtMs <= 0) startedAtMs = nowMs()
        phase.value = 'loading'
        autoHidden.value = false
        clearAutoHideTimer()

        while (!stopped && !paused && hasPendingTasks()) {
          phase.value = 'loading'
          await runStage('startup', runConfig.startupConcurrency)
          if (!stopped && !paused) {
            await runStage('idle', 1)
          }
          if (inFlightPromises.size > 0) {
            await Promise.allSettled([...inFlightPromises.values()])
          }
        }
        if (inFlightPromises.size > 0) {
          await Promise.allSettled([...inFlightPromises.values()])
        }
        restartAfterExit = !stopped && !paused && hasPendingTasks()
      } finally {
        if (activeRunPromise === run) {
          activeRunPromise = null
        }
        if (restartAfterExit || (!stopped && !paused && hasPendingTasks())) {
          void executePendingQueue()
        } else {
          finalizeRunState()
        }
      }
    })()
    activeRunPromise = run
    return run
  }

  const start = (options = {}) => {
    runConfig = {
      initialDelayMs: options.initialDelayMs ?? runConfig.initialDelayMs,
      startupConcurrency: options.startupConcurrency ?? runConfig.startupConcurrency,
      idleTimeoutMs: options.idleTimeoutMs ?? runConfig.idleTimeoutMs,
      autoHideDelayMs: options.autoHideDelayMs ?? runConfig.autoHideDelayMs,
    }
    stopped = false
    paused = false
    if (phase.value === 'ready') return Promise.resolve()
    if (activeRunPromise) {
      if (phase.value === 'paused' && (pendingCount.value > 0 || loadingCount.value > 0)) {
        phase.value = 'loading'
      }
      return activeRunPromise
    }
    if (pendingDelayPromise) return pendingDelayPromise

    startedOnce = true
    if (totalCount.value === 0 || (pendingCount.value === 0 && loadingCount.value === 0)) {
      if (totalDurationMs.value == null && failedCount.value === 0) {
        totalDurationMs.value = 0
      }
      finalizeRunState()
      return Promise.resolve()
    }

    const delay = Math.max(0, Number(runConfig.initialDelayMs) || 0)
    if (delay === 0) {
      return executePendingQueue()
    }

    const delayedRun = waitDelay(delay)
      .then((proceed) => {
        if (!proceed || stopped || paused) {
          if (paused && pendingCount.value > 0 && phase.value === 'idle') {
            phase.value = 'paused'
          }
          return
        }
        if (!hasPendingTasks() && loadingCount.value === 0) {
          finalizeRunState()
          return
        }
        return executePendingQueue()
      })
      .finally(() => {
        if (pendingDelayPromise === delayedRun) {
          pendingDelayPromise = null
        }
      })
    pendingDelayPromise = delayedRun
    return delayedRun
  }

  const prioritize = (idOrComponent) => {
    if (stopped) return Promise.resolve(false)
    const raw = String(idOrComponent || '').trim()
    if (!raw) return Promise.resolve(false)
    const id = specById.has(raw) ? raw : idByComponent.get(raw)
    if (!id) return Promise.resolve(false)
    const task = taskById.get(id)
    if (!task) return Promise.resolve(false)
    if (task.status === 'loaded') return Promise.resolve(true)
    if (task.status === 'failed') {
      task.status = 'pending'
      task.error = ''
    }
    return runSingleTask(id).then((ok) => {
      if (startedOnce && !activeRunPromise) {
        finalizeRunState()
      }
      return ok
    })
  }

  const retryFailed = () => {
    let resetAny = false
    for (const task of tasks) {
      if (task.status === 'failed') {
        task.status = 'pending'
        task.error = ''
        task.durationMs = null
        resetAny = true
      }
    }
    if (!resetAny) return Promise.resolve()
    clearScheduledTimers()
    stopped = false
    paused = false
    dismissed.value = false
    autoHidden.value = false
    totalDurationMs.value = null
    startedOnce = true
    startedAtMs = nowMs()
    return executePendingQueue()
  }

  const pause = () => {
    if (paused) return
    paused = true
    clearScheduledTimers()
    if (phase.value === 'loading' || (startedOnce && (pendingCount.value > 0 || loadingCount.value > 0) && phase.value !== 'ready')) {
      phase.value = 'paused'
    }
  }

  const resume = () => {
    if (!paused) return Promise.resolve()
    paused = false
    if (stopped || !startedOnce) return Promise.resolve()
    if (phase.value === 'ready') {
      if (!autoHidden.value && autoHideTimer === null) {
        scheduleAutoHide()
      }
      return Promise.resolve()
    }
    if (pendingCount.value > 0 || loadingCount.value > 0) {
      phase.value = 'loading'
      return executePendingQueue()
    }
    finalizeRunState()
    return Promise.resolve()
  }

  const dismiss = () => {
    dismissed.value = true
    clearAutoHideTimer()
  }

  const stop = () => {
    stopped = true
    clearScheduledTimers()
    if (phase.value === 'loading' && (pendingCount.value > 0 || loadingCount.value > 0)) {
      phase.value = 'paused'
    }
  }

  const registerTaskResolver = (id, resolver) => {
    if (!specById.has(id) || typeof resolver !== 'function') return () => {}
    let set = extraResolvers.get(id)
    if (!set) {
      set = new Set()
      extraResolvers.set(id, set)
    }
    set.add(resolver)
    return () => {
      set.delete(resolver)
      if (set.size === 0) extraResolvers.delete(id)
    }
  }

  const getSnapshot = () => ({
    phase: phase.value,
    percent: percent.value,
    completedCount: completedCount.value,
    failedCount: failedCount.value,
    totalCount: totalCount.value,
    totalDurationMs: totalDurationMs.value,
    tasks: tasks.map((t) => ({
      id: t.id,
      component: t.component,
      label: t.label,
      stage: t.stage,
      status: t.status,
      durationMs: t.durationMs,
      error: t.error,
    })),
  })

  return {
    phase,
    tasks,
    totalCount,
    completedCount,
    failedCount,
    loadingCount,
    pendingCount,
    settledCount,
    percent,
    activeTaskLabel,
    failedTasks,
    totalDurationMs,
    dismissed,
    visible,
    start,
    prioritize,
    retryFailed,
    pause,
    resume,
    dismiss,
    stop,
    registerTaskResolver,
    getSnapshot,
  }
}

let singletonController = null

export const useAppPreload = () => {
  if (!singletonController) {
    singletonController = createAppPreloadController()
  }
  return singletonController
}

export const resetAppPreloadForTests = () => {
  singletonController?.stop?.()
  singletonController = null
}
