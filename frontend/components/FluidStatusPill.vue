<template>
  <button
    v-if="pillState"
    type="button"
    class="fluid-status-pill key-glass key-glass-btn"
    :class="[pillState.toneClass, { 'is-quiet': pillState.quiet, 'is-reduced-motion': isReducedMotion }]"
    :data-priority="pillState.priority"
    :data-kind="pillState.kind"
    :title="pillState.title"
    :aria-label="pillState.ariaLabel"
    data-testid="fluid-status-pill"
    @click="handleClick"
  >
    <span
      class="fluid-dot"
      :class="[pillState.dotClass, { 'cloud-dot': pillState.breathing && !isReducedMotion }]"
      aria-hidden="true"
    />
    <span class="fluid-pill-text">{{ pillState.text }}</span>
    <span v-if="pillState.actionLabel" class="fluid-pill-sep" aria-hidden="true"> · </span>
    <span v-if="pillState.actionLabel" class="fluid-pill-action">{{ pillState.actionLabel }}</span>
  </button>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useFluidStatusStore } from '~/stores/fluidStatus'
import { usePrivacyStore } from '~/stores/privacy'
import { useThemeStore } from '~/stores/theme'

const SUCCESS_QUIET_MS = 8000

const route = typeof useRoute === 'function' ? useRoute() : null
const router = typeof useRouter === 'function' ? useRouter() : null

const fluidStatus = useFluidStatusStore()
const privacyStore = usePrivacyStore()
const themeStore = useThemeStore()

const privacyMode = computed(() => Boolean(privacyStore?.privacyMode))
const isReducedMotion = computed(() => Boolean(themeStore?.reducedMotion))

const successQuiet = ref(false)
let quietTimer = null

const clearQuietTimer = () => {
  if (quietTimer !== null) {
    clearTimeout(quietTimer)
    quietTimer = null
  }
}

const syncQuietTimer = () => {
  clearQuietTimer()
  if (fluidStatus.syncPhase !== 'success') {
    successQuiet.value = false
    return
  }
  const lastAt = Number(fluidStatus.lastSyncAt) || 0
  if (lastAt <= 0) {
    successQuiet.value = false
    quietTimer = setTimeout(() => {
      quietTimer = null
      successQuiet.value = true
    }, SUCCESS_QUIET_MS)
    return
  }
  const elapsed = Date.now() - lastAt
  if (elapsed >= SUCCESS_QUIET_MS) {
    successQuiet.value = true
    return
  }
  successQuiet.value = false
  quietTimer = setTimeout(() => {
    quietTimer = null
    successQuiet.value = true
  }, Math.max(0, SUCCESS_QUIET_MS - elapsed))
}

watch(
  () => [fluidStatus.syncPhase, fluidStatus.lastSyncAt],
  () => {
    syncQuietTimer()
  },
  { immediate: true },
)

onBeforeUnmount(() => {
  clearQuietTimer()
})

const formatSyncTime = (ts) => {
  const numeric = Number(ts) || 0
  if (numeric <= 0) return ''
  try {
    return new Date(numeric).toLocaleTimeString('zh-CN', { hour12: false })
  } catch {
    return ''
  }
}

const pillState = computed(() => {
  const isPrivacy = privacyMode.value

  // Priority 1: unresolved needs_review send outcomes (NEVER display username/nickname/body).
  if (fluidStatus.needsReviewCount > 0) {
    const text = isPrivacy
      ? '存在发送结果待核实'
      : `${fluidStatus.needsReviewCount} 条消息发送结果待核实`
    const actionLabel = '去核实 →'
    return {
      priority: 1,
      kind: 'needs-review',
      dotClass: 'fluid-dot--amber',
      toneClass: 'fluid-pill--amber',
      breathing: true,
      quiet: false,
      text,
      actionLabel,
      title: isPrivacy
        ? '存在发送结果待核实，点击前往核实'
        : `${fluidStatus.needsReviewCount} 条消息发送结果待核实（已禁止自动重发），点击前往核实`,
      ariaLabel: `${text} · 去核实`,
    }
  }

  // Priority 2: snapshot sync failure or source_busy warning.
  if (fluidStatus.syncPhase === 'error' || fluidStatus.syncPhase === 'source_busy') {
    const isBusy = fluidStatus.syncPhase === 'source_busy'
    const fallbackText = isBusy ? '微信源库正忙，同步暂缓' : '增量同步异常'
    const text = isPrivacy ? fallbackText : (fluidStatus.syncMessage || fallbackText)
    const actionLabel = '重试同步'
    return {
      priority: 2,
      kind: isBusy ? 'sync-busy' : 'sync-error',
      dotClass: isBusy ? 'fluid-dot--amber' : 'fluid-dot--error',
      toneClass: isBusy ? 'fluid-pill--amber' : 'fluid-pill--error',
      breathing: true,
      quiet: false,
      text,
      actionLabel,
      title: isBusy
        ? '微信源库占用中，点击前往聊天重试同步'
        : '增量同步失败，点击前往聊天重试同步',
      ariaLabel: `${text} · 重试同步`,
    }
  }

  // Priority 3: AI agent or portrait/insights analyzing in background.
  if (fluidStatus.aiAnalyzing) {
    const text = 'AI 正在分析当前会话…'
    return {
      priority: 3,
      kind: 'ai-analyzing',
      dotClass: 'fluid-dot--ai',
      toneClass: 'fluid-pill--ai',
      breathing: true,
      quiet: false,
      text,
      actionLabel: '',
      title: 'AI 正在分析当前会话，点击打开 AI 助手抽屉',
      ariaLabel: text,
    }
  }

  // Priority 4a: active incremental syncing.
  if (fluidStatus.syncPhase === 'syncing') {
    return {
      priority: 4,
      kind: 'syncing',
      dotClass: 'fluid-dot--success',
      toneClass: 'fluid-pill--success',
      breathing: true,
      quiet: false,
      text: '正在增量同步…',
      actionLabel: '',
      title: '正在同步最新微信数据',
      ariaLabel: '正在增量同步',
    }
  }

  // Priority 4b: recent incremental sync success (converges to quiet clickable state after 8s).
  if (fluidStatus.syncPhase === 'success') {
    const quiet = successQuiet.value
    const syncTime = formatSyncTime(fluidStatus.lastSyncAt)
    const text = isPrivacy || quiet
      ? '已增量同步'
      : `已增量同步 · ${fluidStatus.lastSyncNewCount} 条新消息`
    return {
      priority: 4,
      kind: 'sync-success',
      dotClass: 'fluid-dot--success',
      toneClass: 'fluid-pill--success',
      breathing: !quiet,
      quiet,
      text,
      actionLabel: '',
      title: syncTime ? `最近同步 ${syncTime} · 点击手动刷新` : '已增量同步 · 点击手动刷新',
      ariaLabel: text,
    }
  }

  return null
})

const getCurrentPath = () => String(route?.path || router?.currentRoute?.value?.path || '')

const ensureChatRoute = async () => {
  const path = getCurrentPath()
  if (/^\/chat(?:\/|$)/.test(path)) return
  if (typeof navigateTo === 'function') {
    await navigateTo('/chat')
  } else if (typeof router?.push === 'function') {
    await router.push('/chat')
  }
}

const handleClick = async () => {
  const state = pillState.value
  if (!state) return

  if (state.kind === 'needs-review') {
    try {
      await ensureChatRoute()
    } catch (err) {
      console.error('[FluidStatusPill] navigate to chat failed:', err)
      return
    }
    fluidStatus.dispatchAction('focus-needs-review', {
      username: fluidStatus.needsReviewUsername,
    })
    return
  }

  if (state.kind === 'sync-error' || state.kind === 'sync-busy') {
    try {
      await ensureChatRoute()
    } catch (err) {
      console.error('[FluidStatusPill] navigate to chat failed:', err)
      return
    }
    fluidStatus.dispatchAction('retry-sync')
    return
  }

  if (state.kind === 'ai-analyzing') {
    const path = getCurrentPath()
    if (/^\/agent(?:\/|$)/.test(path)) return
    try {
      await ensureChatRoute()
    } catch (err) {
      console.error('[FluidStatusPill] navigate to chat failed:', err)
      return
    }
    fluidStatus.dispatchAction('open-ai-drawer')
    return
  }

  if (state.kind === 'sync-success') {
    fluidStatus.dispatchAction('trigger-refresh')
  }
}
</script>

<style scoped>
.fluid-status-pill {
  -webkit-app-region: no-drag;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 24px;
  max-width: min(420px, 48vw);
  padding: 0 11px;
  border-radius: 999px;
  font-size: 12px;
  line-height: 1;
  color: var(--txt-1, var(--app-text-primary));
  cursor: pointer;
  white-space: nowrap;
  flex-shrink: 1;
  min-width: 0;
}

.fluid-status-pill.is-quiet {
  opacity: 0.78;
}

.fluid-status-pill.is-quiet:hover {
  opacity: 1;
}

.fluid-status-pill:focus-visible {
  outline: 2px solid var(--chat-focus-ring, var(--accent, #0e8254));
  outline-offset: 1px;
}

.fluid-dot {
  width: 7px;
  height: 7px;
  border-radius: 999px;
  flex-shrink: 0;
}

.fluid-dot--amber {
  background: #f59e0b;
  box-shadow: 0 0 6px rgba(245, 158, 11, 0.45);
}

.fluid-dot--error {
  background: #ef4444;
  box-shadow: 0 0 6px rgba(239, 68, 68, 0.45);
}

.fluid-dot--ai {
  background: #0ea5e9;
  box-shadow: 0 0 7px rgba(14, 165, 233, 0.5);
}

.fluid-dot--success {
  background: #10b981;
  box-shadow: 0 0 6px rgba(16, 185, 129, 0.45);
}

.fluid-pill-text {
  font-weight: 500;
  overflow: hidden;
  text-overflow: ellipsis;
}

.fluid-pill-sep {
  opacity: 0.55;
  flex-shrink: 0;
}

.fluid-pill-action {
  font-weight: 600;
  color: var(--ai-accent, #b5611a);
  flex-shrink: 0;
}

.fluid-pill--error .fluid-pill-action {
  color: var(--danger-color, #dc2626);
}

@keyframes fluidCloudBreath {
  0%, 100% {
    transform: scale(1);
    opacity: 0.95;
  }
  50% {
    transform: scale(1.25);
    opacity: 0.55;
  }
}

.cloud-dot {
  animation: fluidCloudBreath 2s ease-in-out infinite;
}

.is-reduced-motion .cloud-dot {
  animation: none;
}

@media (prefers-reduced-motion: reduce) {
  .cloud-dot {
    animation: none;
  }
}
</style>
