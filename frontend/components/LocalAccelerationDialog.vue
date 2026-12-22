<template>
  <Teleport to="body">
    <dialog
      ref="panel"
      class="local-accel-dialog glass-modal-panel theme-scope"
      aria-label="本地硬件加速"
      data-testid="local-acceleration-dialog"
      @cancel.prevent="closeLocalAcceleration"
      @keydown.stop="onKeydown"
      @click.self="closeLocalAcceleration"
    >
      <div class="lad-shell">
        <header class="lad-header">
          <div class="lad-title-group">
            <h2>本地硬件加速</h2>
            <p>自动调度本机显卡加速图片/PDF OCR 与本地语义检索，无需改动账号范围或云端 AI 配置。</p>
          </div>
          <button
            type="button"
            class="lad-close"
            aria-label="关闭本地硬件加速"
            data-testid="local-accel-close-btn"
            @click="closeLocalAcceleration"
          >
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true">
              <path d="M6 6l12 12M18 6L6 18" />
            </svg>
          </button>
        </header>
        <div class="lad-body scrollbar-custom">
          <LocalAccelerationSettings
            :active="true"
            :in-dialog="true"
            :initial-snapshot="cachedSnapshot"
            @snapshot="onSnapshot"
            @open-voice-settings="openVoiceSettings"
          />
        </div>
      </div>
    </dialog>
  </Teleport>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import LocalAccelerationSettings from '~/components/LocalAccelerationSettings.vue'
import { useSettingsDialog } from '~/composables/useSettingsDialog'
import { useChatAccountsStore } from '~/stores/chatAccounts'
import { isImeComposing } from '~/utils/ime'

const {
  closeLocalAcceleration,
  openDialog,
  getAccelerationSnapshot,
  setAccelerationSnapshot,
} = useSettingsDialog()
const accounts = useChatAccountsStore()
const currentAccount = computed(() => accounts.selectedAccount?.value ?? accounts.selectedAccount ?? '')
const cachedSnapshot = computed(() => getAccelerationSnapshot?.(currentAccount.value) || null)
const panel = ref(null)
let opener = null

function onSnapshot(payload) {
  if (!payload?.data) return
  setAccelerationSnapshot?.(payload.account, payload.data)
}

function onKeydown(event) {
  if (event.key !== 'Escape' || isImeComposing(event)) return
  event.preventDefault()
  closeLocalAcceleration()
}

function openVoiceSettings() {
  closeLocalAcceleration()
  openDialog('voice')
}

onMounted(() => {
  opener = typeof document !== 'undefined' ? document.activeElement : null
  panel.value?.showModal?.()
})

onBeforeUnmount(() => {
  if (panel.value?.open) panel.value.close()
  if (opener?.isConnected && typeof opener.focus === 'function') {
    opener.focus({ preventScroll: true })
  }
})
</script>

<style scoped>
.local-accel-dialog {
  width: min(720px, calc(100vw - 2rem));
  max-width: none;
  max-height: min(86vh, 780px);
  margin: auto;
  padding: 0;
  border-radius: 22px;
  color: var(--app-text-primary);
  overflow: hidden;
  contain: layout style;
}
/* 桌面端默认软件合成（--disable-gpu-compositing）：::backdrop 严禁叠加 backdrop-filter，
   否则弹窗内每次滚动都会触发整屏 CPU 重模糊导致严重掉帧。 */
.local-accel-dialog::backdrop {
  background: rgba(14, 24, 20, 0.42);
}
.lad-shell {
  display: flex;
  flex-direction: column;
  max-height: min(86vh, 780px);
}
.lad-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  padding: 18px 22px 14px;
  border-bottom: 1px solid var(--app-border-soft);
}
.lad-title-group {
  min-width: 0;
}
.lad-title-group h2 {
  margin: 0;
  font-size: 16px;
  font-weight: 650;
  line-height: 1.35;
}
.lad-title-group p {
  margin: 4px 0 0;
  font-size: 11px;
  line-height: 1.5;
  color: var(--app-text-secondary);
}
.lad-close {
  flex: none;
  width: 28px;
  height: 28px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 999px;
  border: 1px solid var(--app-border);
  background: var(--app-surface-bg);
  cursor: pointer;
  color: var(--app-text-secondary);
}
.lad-close:hover {
  background: var(--app-surface-soft);
  color: var(--app-text-primary);
}
.lad-close svg {
  width: 14px;
  height: 14px;
}
.lad-body {
  min-height: 0;
  flex: 1;
  overflow-y: auto;
  overscroll-behavior: contain;
  contain: layout style;
  padding: 18px 22px 22px;
}
.lad-body :deep(.key-glass),
.lad-body :deep(.key-glass::before) {
  -webkit-backdrop-filter: none;
  backdrop-filter: none;
}
</style>
