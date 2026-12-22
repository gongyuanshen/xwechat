<template>
  <Teleport v-if="currentDialog" to="body">
    <dialog
      ref="dialogEl"
      class="app-dialog-host theme-scope rounded-[14px] border border-[var(--app-border)] bg-[var(--app-surface-bg)] text-[var(--app-text-primary)] shadow-2xl"
      :role="currentDialog.kind === 'prompt' ? 'dialog' : 'alertdialog'"
      aria-modal="true"
      aria-labelledby="app-dialog-host-title"
      aria-describedby="app-dialog-host-message"
      :data-dialog-kind="currentDialog.kind"
      data-testid="app-dialog-host"
      @cancel.prevent="onNativeCancel"
      @compositionstart="imeComposing = true"
      @compositionend="imeComposing = false"
      @keydown.stop="onKeydown"
      @pointerdown="onPointerDown"
      @click.self="onBackdropClick"
    >
      <div class="flex flex-col">
        <header class="flex items-center justify-between gap-3 border-b border-[var(--app-border-soft)] px-5 py-3.5">
          <h2 id="app-dialog-host-title" class="text-[15px] font-semibold">
            {{ currentDialog.title }}
          </h2>
          <button
            type="button"
            class="flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-[16px] text-[var(--app-text-secondary)] hover:bg-[var(--app-neutral-btn-hover)]"
            aria-label="关闭对话框"
            data-testid="app-dialog-close-btn"
            @click="onCancel"
          >
            ×
          </button>
        </header>

        <div class="max-h-[60vh] overflow-y-auto px-5 py-4 scrollbar-custom">
          <p
            id="app-dialog-host-message"
            class="whitespace-pre-wrap break-words text-[13px] leading-6 text-[var(--app-text-secondary)]"
            data-testid="app-dialog-message"
          >
            {{ currentDialog.message }}
          </p>

          <input
            v-if="currentDialog.kind === 'prompt'"
            ref="promptInputEl"
            v-model="promptValue"
            type="text"
            class="mt-3 w-full rounded-[8px] border border-[var(--app-border)] bg-[var(--app-surface-soft)] px-3 py-2 text-[13px] text-[var(--app-text-primary)] outline-none focus:border-[#07C160] focus:ring-2 focus:ring-[#07C160]/20"
            :placeholder="currentDialog.placeholder"
            data-testid="app-dialog-prompt-input"
            @keydown.enter="onPromptEnter"
          />
        </div>

        <footer class="flex items-center justify-end gap-2 border-t border-[var(--app-border-soft)] px-5 py-3">
          <button
            v-if="currentDialog.kind !== 'alert'"
            ref="cancelBtnEl"
            type="button"
            class="rounded-[8px] border border-[var(--app-border)] bg-[var(--app-surface-bg)] px-4 py-1.5 text-[13px] font-medium text-[var(--app-text-primary)] transition hover:bg-[var(--app-neutral-btn-hover)]"
            data-testid="app-dialog-cancel-btn"
            @click="onCancel"
          >
            {{ currentDialog.cancelLabel }}
          </button>
          <button
            ref="confirmBtnEl"
            type="button"
            class="rounded-[8px] px-4 py-1.5 text-[13px] font-medium text-white transition"
            :class="currentDialog.danger ? 'bg-[#d92d20] hover:bg-[#b42318]' : 'bg-[#07C160] hover:bg-[#06AD56]'"
            data-testid="app-dialog-confirm-btn"
            @click="onConfirm"
          >
            {{ currentDialog.confirmLabel }}
          </button>
        </footer>
      </div>
    </dialog>
  </Teleport>
</template>

<script setup>
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useAppDialog } from '~/composables/useAppDialog'
import { isImeComposing } from '~/utils/ime'

const { currentDialog, resolveCurrent, cancelCurrent, cancelAll } = useAppDialog()
const dialogEl = ref(null)
const promptInputEl = ref(null)
const confirmBtnEl = ref(null)
const cancelBtnEl = ref(null)
const promptValue = ref('')

let opener = null
let removeAppLockListener = null
let imeComposing = false
let pointerDownInsideContent = false
let unmounted = false

const openNativeDialog = async (entry, isOpeningNewSession) => {
  imeComposing = false
  pointerDownInsideContent = false
  promptValue.value = entry.kind === 'prompt' ? entry.defaultValue : ''
  if (isOpeningNewSession && typeof document !== 'undefined') {
    opener = document.activeElement
  }
  await nextTick()
  if (unmounted || currentDialog.value?.id !== entry.id) return
  const el = dialogEl.value
  if (!el) return
  if (typeof el.showModal === 'function' && el.isConnected) {
    if (!el.open) el.showModal()
  } else {
    el.setAttribute('open', '')
  }
  if (entry.kind === 'prompt') {
    promptInputEl.value?.focus?.()
    promptInputEl.value?.select?.()
  } else if (entry.kind === 'confirm' && entry.danger) {
    cancelBtnEl.value?.focus?.()
  } else {
    confirmBtnEl.value?.focus?.()
  }
}

const closeNativeDialog = () => {
  imeComposing = false
  pointerDownInsideContent = false
  const el = dialogEl.value
  if (el) {
    if (typeof el.close === 'function' && el.open) el.close()
    else el.removeAttribute?.('open')
  }
  const previous = opener
  opener = null
  if (previous?.isConnected && typeof previous.focus === 'function') {
    previous.focus({ preventScroll: true })
  }
}

watch(currentDialog, (next, prev) => {
  if (next) {
    void openNativeDialog(next, !prev)
  } else if (prev) {
    closeNativeDialog()
  }
}, { immediate: true })

const onConfirm = () => {
  const entry = currentDialog.value
  if (!entry) return
  if (entry.kind === 'alert') {
    resolveCurrent(undefined)
  } else if (entry.kind === 'confirm') {
    resolveCurrent(true)
  } else {
    resolveCurrent(promptValue.value)
  }
}

const onCancel = () => {
  cancelCurrent()
}

const onNativeCancel = () => {
  if (imeComposing) return
  onCancel()
}

const onPointerDown = (event) => {
  pointerDownInsideContent = Boolean(dialogEl.value && event.target !== dialogEl.value)
}

const onBackdropClick = () => {
  if (pointerDownInsideContent) {
    pointerDownInsideContent = false
    return
  }
  onCancel()
}

const onPromptEnter = (event) => {
  if (isImeComposing(event) || imeComposing) return
  event.preventDefault()
  onConfirm()
}

const onKeydown = (event) => {
  if (event.key !== 'Escape' || isImeComposing(event) || imeComposing) return
  event.preventDefault()
  event.stopPropagation()
  onCancel()
}

const onDocumentKeydown = (event) => {
  if (!currentDialog.value || event.defaultPrevented || event.key !== 'Escape' || isImeComposing(event) || imeComposing) return
  event.preventDefault()
  event.stopPropagation()
  event.stopImmediatePropagation?.()
  onCancel()
}

onMounted(() => {
  if (typeof document !== 'undefined') {
    document.addEventListener('keydown', onDocumentKeydown, true)
  }
  removeAppLockListener = window?.wechatDesktop?.onAppLockChanged?.((locked) => {
    if (locked) cancelAll()
  })
})

onBeforeUnmount(() => {
  unmounted = true
  if (typeof document !== 'undefined') {
    document.removeEventListener('keydown', onDocumentKeydown, true)
  }
  removeAppLockListener?.()
  removeAppLockListener = null
  closeNativeDialog()
  cancelAll()
})
</script>

<style scoped>
.app-dialog-host {
  width: min(460px, calc(100% - 2rem));
  max-width: none;
  margin: auto;
  padding: 0;
}

.app-dialog-host::backdrop {
  background: rgb(0 0 0 / 45%);
}
</style>
