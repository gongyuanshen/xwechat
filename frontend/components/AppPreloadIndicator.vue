<template>
  <transition name="app-preload-fade">
    <div
      v-if="preload.visible.value"
      class="app-preload-host"
      aria-live="polite"
    >
      <div
        class="app-preload-card glass-modal-panel"
        :class="[
          `is-${phase}`,
          { 'is-reduced-motion': isReducedMotion },
        ]"
        :role="phase === 'error' ? 'alert' : 'status'"
        :data-phase="phase"
        :title="tooltipText"
        data-testid="app-preload-indicator"
      >
        <div class="app-preload-row">
          <span class="app-preload-icon" aria-hidden="true">
            <svg
              v-if="phase === 'loading'"
              class="app-preload-spinner"
              viewBox="0 0 24 24"
              fill="none"
              data-testid="app-preload-spinner"
            >
              <circle class="app-preload-spinner-track" cx="12" cy="12" r="9" stroke-width="2.5" />
              <path class="app-preload-spinner-arc" d="M12 3a9 9 0 0 1 9 9" stroke-width="2.5" stroke-linecap="round" />
            </svg>
            <svg
              v-else-if="phase === 'ready'"
              class="app-preload-status-svg is-ready"
              viewBox="0 0 20 20"
              fill="none"
            >
              <path d="M4.5 10.5 8.2 14.2 15.5 6.8" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
            </svg>
            <svg
              v-else-if="phase === 'error'"
              class="app-preload-status-svg is-error"
              viewBox="0 0 20 20"
              fill="none"
            >
              <circle cx="10" cy="10" r="8" stroke="currentColor" stroke-width="1.8" />
              <path d="M10 6.2v4.6M10 13.8h.01" stroke="currentColor" stroke-width="2" stroke-linecap="round" />
            </svg>
            <span v-else class="app-preload-pause-dot" />
          </span>

          <span class="app-preload-text" data-testid="app-preload-text">{{ statusText }}</span>

          <span class="app-preload-metrics tabular-nums" data-testid="app-preload-metrics">
            {{ preload.completedCount.value }}/{{ preload.totalCount.value }} · {{ preload.percent.value }}%
          </span>

          <button
            v-if="phase === 'error'"
            type="button"
            class="app-preload-retry key-glass key-glass-btn"
            data-testid="app-preload-retry"
            @click="onRetry"
          >
            重试
          </button>

          <button
            type="button"
            class="app-preload-dismiss"
            aria-label="隐藏预加载进度"
            title="隐藏"
            data-testid="app-preload-dismiss"
            @click="preload.dismiss()"
          >
            <svg class="h-3.5 w-3.5" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
              <path d="M5.5 5.5 14.5 14.5M14.5 5.5 5.5 14.5" stroke-linecap="round" />
            </svg>
          </button>
        </div>

        <div
          class="app-preload-progress-track"
          role="progressbar"
          aria-label="应用功能预加载进度"
          :aria-valuemin="0"
          :aria-valuemax="100"
          :aria-valuenow="preload.percent.value"
          data-testid="app-preload-progressbar"
        >
          <div
            class="app-preload-progress-fill"
            :style="{ width: `${preload.percent.value}%` }"
          />
        </div>
      </div>
    </div>
  </transition>
</template>

<script setup>
import { computed, getCurrentInstance, onUnmounted, shallowRef } from 'vue'
import * as piniaModule from 'pinia'
import { useAppPreload } from '~/composables/useAppPreload'
import { useThemeStore } from '~/stores/theme'

const props = defineProps({
  controller: {
    type: Object,
    default: null,
  },
})

const preload = props.controller || useAppPreload()
const providedPinia = getCurrentInstance()?.appContext?.config?.globalProperties?.$pinia
const themeStore = shallowRef(providedPinia ? useThemeStore(providedPinia) : null)

if (!themeStore.value) {
  let unmounted = false
  onUnmounted(() => {
    unmounted = true
  })
  Promise.resolve().then(() => {
    if (unmounted || themeStore.value) return
    const activePinia = Object.prototype.hasOwnProperty.call(piniaModule, 'getActivePinia')
      && typeof piniaModule.getActivePinia === 'function'
      ? piniaModule.getActivePinia()
      : null
    if (activePinia) {
      themeStore.value = useThemeStore(activePinia)
    }
  })
}

const phase = computed(() => preload.phase.value)
const isReducedMotion = computed(() => Boolean(themeStore.value?.reducedMotion))

const statusText = computed(() => {
  if (phase.value === 'loading') {
    const current = preload.activeTaskLabel.value
    return current ? `正在预加载 · ${current}` : '正在预加载常用功能…'
  }
  if (phase.value === 'paused') {
    return '功能预加载已暂停'
  }
  if (phase.value === 'ready') {
    return '常用功能已预加载'
  }
  if (phase.value === 'error') {
    const failed = preload.failedTasks.value
    if (failed.length === 1 && failed[0]?.label) {
      return `部分功能预加载失败（1 项）· ${failed[0].label}`
    }
    return `部分功能预加载失败（${preload.failedCount.value} 项）`
  }
  return ''
})

const tooltipText = computed(() => {
  if (phase.value === 'error') {
    const details = preload.failedTasks.value
      .map((item) => `${item.label}：${item.error}`)
      .join('\n')
    return details || '部分功能预加载失败，点击重试或首次打开时将自动加载'
  }
  if (phase.value === 'ready' && preload.totalDurationMs.value != null) {
    return `全部 ${preload.totalCount.value} 项功能已就绪，耗时 ${preload.totalDurationMs.value} ms`
  }
  return statusText.value
})

const onRetry = () => {
  void preload.retryFailed()
}
</script>

<style scoped>
.app-preload-host {
  position: fixed;
  top: calc(var(--desktop-titlebar-height, 0px) + 10px);
  left: 50%;
  transform: translateX(-50%);
  z-index: 60;
  pointer-events: none;
  max-width: min(460px, calc(100vw - 32px));
}

.app-preload-card {
  pointer-events: auto;
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 260px;
  padding: 8px 11px 7px;
  border-radius: 14px;
  border: 1px solid var(--island-border, rgba(16, 86, 66, 0.14));
  background: var(--modal-bg, rgba(249, 253, 251, 0.92));
  color: var(--txt-1, var(--app-text-primary, #132921));
  box-shadow:
    0 10px 28px rgba(14, 72, 60, 0.14),
    0 2px 6px rgba(14, 72, 60, 0.06),
    inset 0 1px 0 var(--rim-top, rgba(255, 255, 255, 0.85));
}

html[data-theme='dark'] .app-preload-card {
  background: var(--modal-bg, rgba(22, 34, 30, 0.92));
  box-shadow:
    0 12px 32px rgba(0, 0, 0, 0.42),
    inset 0 1px 0 rgba(255, 255, 255, 0.12);
}

html[data-compositor='software'] .app-preload-card {
  box-shadow: 0 8px 20px rgba(14, 72, 60, 0.14);
}

html[data-compositor='software'][data-theme='dark'] .app-preload-card {
  box-shadow: 0 8px 22px rgba(0, 0, 0, 0.36);
}

.app-preload-row {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  font-size: 12px;
  line-height: 1.25;
}

.app-preload-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 16px;
  height: 16px;
  flex-shrink: 0;
}

.app-preload-spinner {
  width: 15px;
  height: 15px;
  animation: appPreloadSpin 0.85s linear infinite;
}

.app-preload-spinner-track {
  stroke: var(--hairline, rgba(16, 86, 66, 0.16));
}

.app-preload-spinner-arc {
  stroke: var(--accent, #0e8254);
}

.app-preload-status-svg {
  width: 15px;
  height: 15px;
}

.app-preload-status-svg.is-ready {
  color: #10b981;
}

.app-preload-status-svg.is-error {
  color: var(--danger-color, #dc2626);
}

.app-preload-pause-dot {
  width: 8px;
  height: 8px;
  border-radius: 999px;
  background: #f59e0b;
}

.app-preload-text {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 500;
}

.app-preload-metrics {
  flex-shrink: 0;
  font-size: 11px;
  color: var(--txt-2, var(--app-text-secondary, #4a635a));
  white-space: nowrap;
}

.app-preload-retry {
  flex-shrink: 0;
  border-radius: 999px;
  padding: 2px 8px;
  font-size: 11px;
  font-weight: 600;
  color: var(--danger-color, #dc2626);
  cursor: pointer;
}

.app-preload-dismiss {
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  border-radius: 999px;
  color: var(--txt-3, #69837a);
  background: transparent;
  border: 0;
  cursor: pointer;
  transition: background-color 0.15s ease, color 0.15s ease;
}

.app-preload-dismiss:hover {
  background: rgba(16, 86, 66, 0.09);
  color: var(--txt-1, var(--app-text-primary, #132921));
}

html[data-theme='dark'] .app-preload-dismiss:hover {
  background: rgba(255, 255, 255, 0.1);
}

.app-preload-progress-track {
  width: 100%;
  height: 3px;
  border-radius: 999px;
  overflow: hidden;
  background: var(--track-bg, rgba(16, 86, 66, 0.12));
}

.app-preload-progress-fill {
  height: 100%;
  border-radius: 999px;
  background: linear-gradient(90deg, #1cc07a, #0e8254);
  transition: width 0.2s ease-out;
}

.app-preload-card.is-paused .app-preload-progress-fill {
  background: #f59e0b;
}

.app-preload-card.is-error .app-preload-progress-fill {
  background: var(--danger-color, #dc2626);
}

.app-preload-fade-enter-active,
.app-preload-fade-leave-active {
  transition: opacity 0.2s ease, transform 0.2s ease;
}

.app-preload-fade-enter-from,
.app-preload-fade-leave-to {
  opacity: 0;
  transform: translate(-50%, -6px);
}

@keyframes appPreloadSpin {
  to {
    transform: rotate(360deg);
  }
}

.is-reduced-motion .app-preload-spinner,
.is-reduced-motion .app-preload-progress-fill {
  animation: none;
  transition: none;
}

@media (prefers-reduced-motion: reduce) {
  .app-preload-spinner,
  .app-preload-progress-fill,
  .app-preload-fade-enter-active,
  .app-preload-fade-leave-active {
    animation: none;
    transition: none;
  }
}
</style>
