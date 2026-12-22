<template>
  <div class="px-3.5 py-3" data-testid="advanced-local-acceleration-row">
    <div class="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
      <div class="min-w-0 flex-1">
        <div class="flex flex-wrap items-center gap-2">
          <span class="text-[13px] font-medium text-[var(--app-text-primary)]">本地硬件加速</span>
          <span
            v-if="summary"
            class="las-summary-pill"
            :class="`is-${summary.tone}`"
            data-testid="advanced-local-accel-badge"
          >
            {{ summary.badge }}
          </span>
        </div>
        <div class="mt-0.5 text-[11px] text-[var(--app-text-muted)] break-words">
          <template v-if="error">读取加速状态失败：{{ error }}</template>
          <template v-else-if="summary">{{ summary.title }} · {{ summary.detail }}</template>
          <template v-else-if="loading">正在读取本地硬件加速状态…</template>
          <template v-else>管理本地 OCR 与语义检索的显卡加速组件及运行偏好</template>
        </div>
      </div>
      <div class="flex shrink-0 items-center gap-1.5">
        <button
          v-if="error"
          type="button"
          class="settings-btn-secondary rounded-[8px] border px-2.5 py-1 text-[12px] transition"
          :disabled="loading"
          @click="refresh"
        >
          重试
        </button>
        <button
          type="button"
          class="settings-btn-secondary rounded-[8px] border px-2.5 py-1 text-[12px] transition"
          data-testid="advanced-local-accel-manage-btn"
          @click="openLocalAcceleration"
        >
          管理加速
        </button>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useChatAccountsStore } from '~/stores/chatAccounts'
import { useLocalAccelerationApi, summarizeAccelerationStatus } from '~/composables/useLocalAccelerationApi'
import { useSettingsDialog } from '~/composables/useSettingsDialog'

const props = defineProps({
  active: { type: Boolean, default: true },
})

const accounts = useChatAccountsStore()
const {
  accelerationOpen,
  accelerationSnapshot,
  getAccelerationSnapshot,
  setAccelerationSnapshot,
  openLocalAcceleration,
} = useSettingsDialog()
const account = computed(() => accounts.selectedAccount?.value ?? accounts.selectedAccount ?? '')

const snapshot = ref(getAccelerationSnapshot?.(account.value) || null)
const loading = ref(false)
const error = ref('')
let requestId = 0
let activeController = null

const summary = computed(() => summarizeAccelerationStatus(snapshot.value))

function abortRequest() {
  activeController?.abort()
  activeController = null
}

async function refresh() {
  if (typeof useAiApi !== 'function') return
  abortRequest()
  const token = ++requestId
  const current = account.value
  const controller = typeof AbortController === 'function' ? new AbortController() : null
  activeController = controller
  loading.value = true
  try {
    const result = await useLocalAccelerationApi().status(current, controller ? { signal: controller.signal } : {})
    if (token !== requestId) return
    snapshot.value = result
    setAccelerationSnapshot?.(current, result)
    error.value = ''
  } catch (cause) {
    if (cause?.aborted || cause?.name === 'AbortError' || controller?.signal?.aborted) return
    if (token !== requestId) return
    error.value = cause?.message || '无法连接本地加速服务'
  } finally {
    if (activeController === controller) activeController = null
    if (token === requestId) loading.value = false
  }
}

watch(accelerationSnapshot, (entry) => {
  if (entry && entry.account === String(account.value || '') && entry.data) {
    snapshot.value = entry.data
    error.value = ''
  }
})

watch([() => props.active, account], ([active], [, prevAccount]) => {
  if (prevAccount !== undefined && account.value !== prevAccount) {
    snapshot.value = getAccelerationSnapshot?.(account.value) || null
    error.value = ''
  }
  if (active) void refresh()
}, { immediate: true })

watch(accelerationOpen, (open, previous) => {
  if (previous && !open && props.active) void refresh()
})

onBeforeUnmount(() => {
  requestId++
  abortRequest()
})
</script>

<style scoped>
.las-summary-pill {
  display: inline-flex;
  align-items: center;
  padding: 1px 7px;
  border-radius: 999px;
  font-size: 10px;
  font-weight: 600;
  border: 1px solid transparent;
}
.las-summary-pill.is-gpu {
  color: #078a45;
  background: color-mix(in srgb, #07b75b 12%, transparent);
  border-color: color-mix(in srgb, #07b75b 26%, transparent);
}
.las-summary-pill.is-active,
.las-summary-pill.is-attention,
.las-summary-pill.is-warning {
  color: #b45309;
  background: rgba(245, 158, 11, 0.14);
  border-color: rgba(245, 158, 11, 0.28);
}
.las-summary-pill.is-error {
  color: var(--danger-color, #c43d35);
  background: rgba(203, 75, 67, 0.12);
  border-color: rgba(203, 75, 67, 0.28);
}
.las-summary-pill.is-muted {
  color: var(--app-text-secondary);
  background: var(--app-surface-soft);
  border-color: var(--app-border-soft);
}
:global([data-theme='dark'] .las-summary-pill.is-gpu) { color: #64d49c; }
:global([data-theme='dark'] .las-summary-pill.is-active),
:global([data-theme='dark'] .las-summary-pill.is-attention),
:global([data-theme='dark'] .las-summary-pill.is-warning) { color: #fbbf24; }
</style>
