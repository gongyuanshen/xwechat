<template>
  <Teleport to="body">
    <div
      v-if="open"
      class="quick-switcher-backdrop glass-modal-backdrop fixed inset-0 z-[260] flex items-start justify-center pt-[12vh] px-4"
      role="dialog"
      aria-modal="true"
      aria-label="快速切换会话"
      data-testid="quick-switcher-dialog"
      @mousedown.self="close"
    >
      <div class="quick-switcher-panel glass-modal-panel w-full max-w-[540px] overflow-hidden rounded-[22px]">
        <div class="quick-switcher-header flex items-center gap-2.5 border-b px-4 py-3">
          <div class="frosted-track flex min-w-0 flex-1 items-center gap-2 rounded-full px-3 py-1.5">
            <svg class="h-4 w-4 shrink-0 opacity-65" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 21l-4.35-4.35M10.5 18a7.5 7.5 0 1 1 0-15 7.5 7.5 0 0 1 0 15Z" />
            </svg>
            <input
              ref="inputRef"
              v-model="query"
              type="text"
              class="quick-switcher-input min-w-0 flex-1 bg-transparent text-sm outline-none"
              :class="{ 'privacy-blur': privacyMode }"
              placeholder="搜索联系人、群聊或最近消息…（↑↓ 选择，Enter 进入）"
              aria-label="快速搜索会话"
              aria-autocomplete="list"
              :aria-activedescendant="activeOptionId"
              data-testid="quick-switcher-input"
              @keydown="onInputKeydown"
            >
          </div>
          <kbd class="quick-switcher-kbd rounded-md border px-1.5 py-0.5 text-[10px] font-mono">Esc</kbd>
        </div>

        <div
          ref="listRef"
          class="quick-switcher-list max-h-[380px] overflow-y-auto py-1.5"
          role="listbox"
          aria-label="会话搜索结果"
          data-testid="quick-switcher-list"
        >
          <div v-if="results.length === 0" class="quick-switcher-empty px-4 py-8 text-center text-xs" data-testid="quick-switcher-empty">
            {{ query.trim() ? '未找到匹配的会话' : '暂无可切换的会话' }}
          </div>

          <div
            v-for="(contact, idx) in results"
            :id="`quick-switcher-opt-${idx}`"
            :key="contact.username || contact.id"
            role="option"
            :aria-selected="idx === activeIndex"
            class="quick-switcher-item relative mx-2 flex cursor-pointer items-center gap-3 rounded-[14px] px-3 py-2 transition-colors"
            :class="{
              'quick-switcher-item--active key-glass key-glass-accent': idx === activeIndex,
              'quick-switcher-item--current': isCurrent(contact)
            }"
            :data-username="contact.username || contact.id"
            data-testid="quick-switcher-option"
            @mouseenter="activeIndex = idx"
            @click="chooseContact(contact)"
          >
            <span
              v-if="idx === activeIndex"
              class="quick-switcher-active-bar"
              aria-hidden="true"
            />
            <div
              class="flex h-9 w-9 shrink-0 items-center justify-center overflow-hidden rounded-[11px] bg-gray-300 text-xs font-semibold text-white"
              :class="{ 'privacy-blur': isBlurred(contact) }"
              :style="{ backgroundColor: contact.avatar ? undefined : (contact.avatarColor || '#4B5563') }"
            >
              <img
                v-if="contact.avatar"
                :src="contact.avatar"
                :alt="contact.name"
                class="h-full w-full object-cover"
                loading="lazy"
                referrerpolicy="no-referrer"
              >
              <span v-else>{{ String(contact.name || contact.username || '?').charAt(0) }}</span>
            </div>

            <div class="min-w-0 flex-1">
              <div class="flex items-center gap-1.5">
                <span class="truncate text-sm font-medium" :class="{ 'privacy-blur': isBlurred(contact) }">
                  {{ contact.name || contact.username }}
                </span>
                <span v-if="contact.isGroup" class="quick-switcher-badge rounded-full px-1.5 py-0.5 text-[10px]">群聊</span>
                <span v-if="isCurrent(contact)" class="quick-switcher-current-badge rounded-full px-1.5 py-0.5 text-[10px] font-medium">当前</span>
              </div>
              <p class="quick-switcher-sub mt-0.5 truncate text-xs" :class="{ 'privacy-blur': isBlurred(contact) }">
                {{ contact.lastMessage || contact.username }}
              </p>
            </div>

            <div class="flex shrink-0 items-center gap-1.5">
              <span v-if="contact.lastMessageTime" class="quick-switcher-time text-[11px]">
                {{ contact.lastMessageTime }}
              </span>
              <button
                v-if="canPopout"
                type="button"
                class="quick-switcher-popout-btn key-glass key-glass-btn rounded-full px-2.5 py-1 text-[11px] font-medium transition-colors"
                title="在独立窗口中打开 (Shift+Enter)"
                aria-label="在独立窗口中打开"
                data-testid="quick-switcher-popout-btn"
                @click.stop="popoutContact(contact)"
              >
                <span>独立窗口</span>
              </button>
            </div>
          </div>
        </div>

        <div class="quick-switcher-footer flex items-center justify-between border-t px-4 py-2 text-[11px]">
          <span>↑ / ↓ 选择 · Enter 切换会话{{ canPopout ? ' · Shift+Enter 独立窗口' : '' }}</span>
          <span class="tabular-nums">{{ results.length }} 个结果</span>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { usePrivacyText } from '~/composables/usePrivacyText'
import { filterQuickSwitcherContacts, stepQuickSwitcherIndex } from '~/utils/quickSwitcher'
import { isImeComposing } from '~/utils/ime'
import { hasBlockingModal, TOP_PRIORITY_MODAL_SELECTOR } from '~/utils/modal'

const props = defineProps({
  open: { type: Boolean, default: false },
  contacts: { type: Array, default: () => [] },
  selectedUsername: { type: String, default: '' },
  account: { type: String, default: '' },
  privacyMode: { type: Boolean, default: false },
  canPopout: { type: Boolean, default: false }
})

const emit = defineEmits(['select', 'popout', 'close'])

const { isContactWhitelisted } = usePrivacyText()
const inputRef = ref(null)
const listRef = ref(null)
const query = ref('')
const activeIndex = ref(0)

const results = computed(() => (props.open ? filterQuickSwitcherContacts(props.contacts, query.value, { limit: 60 }) : []))

const activeOptionId = computed(() => {
  if (activeIndex.value < 0 || activeIndex.value >= results.value.length) return undefined
  return `quick-switcher-opt-${activeIndex.value}`
})

const isCurrent = (contact) => {
  const u = String(contact?.username || contact?.id || '').trim()
  return !!u && u === String(props.selectedUsername || '').trim()
}

const isBlurred = (contact) => {
  if (!props.privacyMode) return false
  return !isContactWhitelisted(contact, props.account)
}

const scrollActiveIntoView = () => {
  nextTick(() => {
    const listEl = listRef.value
    if (!listEl || activeIndex.value < 0) return
    const itemEl = listEl.querySelector(`#quick-switcher-opt-${activeIndex.value}`)
    if (itemEl && typeof itemEl.scrollIntoView === 'function') {
      itemEl.scrollIntoView({ block: 'nearest' })
    }
  })
}

const close = () => {
  emit('close')
}

const chooseContact = (contact) => {
  if (!contact) return
  emit('select', contact)
  emit('close')
}

const popoutContact = (contact) => {
  if (!contact || !props.canPopout) return
  emit('popout', contact)
  emit('close')
}

const onInputKeydown = (event) => {
  if (isImeComposing(event)) {
    event.stopPropagation()
    return
  }
  const key = String(event?.key || '')
  const total = results.value.length
  if (key === 'Escape') {
    if (event.defaultPrevented || hasBlockingModal(TOP_PRIORITY_MODAL_SELECTOR)) return
    event.preventDefault()
    event.stopPropagation()
    close()
    return
  }
  if (key === 'ArrowDown') {
    event.preventDefault()
    activeIndex.value = stepQuickSwitcherIndex(activeIndex.value, total, 1)
    scrollActiveIntoView()
    return
  }
  if (key === 'ArrowUp') {
    event.preventDefault()
    activeIndex.value = stepQuickSwitcherIndex(activeIndex.value, total, -1)
    scrollActiveIntoView()
    return
  }
  if (key === 'Home' && total > 0) {
    event.preventDefault()
    activeIndex.value = 0
    scrollActiveIntoView()
    return
  }
  if (key === 'End' && total > 0) {
    event.preventDefault()
    activeIndex.value = total - 1
    scrollActiveIntoView()
    return
  }
  if (key === 'Enter' && total > 0) {
    event.preventDefault()
    const target = results.value[activeIndex.value] || results.value[0]
    if (event.shiftKey && props.canPopout) {
      popoutContact(target)
    } else {
      chooseContact(target)
    }
  }
}

watch(
  () => props.open,
  (isOpen) => {
    if (!isOpen) return
    query.value = ''
    activeIndex.value = 0
    void nextTick(() => {
      inputRef.value?.focus?.()
    })
  },
  { immediate: true }
)

watch(results, (list) => {
  if (!list.length) {
    activeIndex.value = -1
    return
  }
  if (activeIndex.value < 0 || activeIndex.value >= list.length) {
    activeIndex.value = 0
  }
})

const onDocumentKeydown = (event) => {
  if (!props.open || event?.key !== 'Escape' || event.defaultPrevented || isImeComposing(event)) return
  if (hasBlockingModal(TOP_PRIORITY_MODAL_SELECTOR)) return
  event.preventDefault()
  event.stopPropagation()
  close()
}

onMounted(() => {
  if (typeof document !== 'undefined') document.addEventListener('keydown', onDocumentKeydown)
})

onBeforeUnmount(() => {
  if (typeof document !== 'undefined') document.removeEventListener('keydown', onDocumentKeydown)
})
</script>

<style scoped>
.quick-switcher-panel {
  color: var(--txt-1, var(--app-text-primary, #132921));
}

.quick-switcher-header,
.quick-switcher-footer {
  border-color: var(--hairline, var(--island-border, rgba(22, 70, 56, 0.09)));
}

.quick-switcher-footer,
.quick-switcher-empty,
.quick-switcher-sub,
.quick-switcher-time {
  color: var(--txt-3, var(--app-text-secondary, #69837a));
}

.quick-switcher-input {
  color: var(--txt-1, var(--app-text-primary, #132921));
}

.quick-switcher-input::placeholder {
  color: var(--txt-3, var(--app-text-muted, #69837a));
}

.quick-switcher-kbd {
  background: var(--bento-bg, rgba(255, 255, 255, 0.68));
  border-color: var(--bento-border, var(--island-border, rgba(255, 255, 255, 0.92)));
  color: var(--txt-2, var(--app-text-secondary, #466359));
}

.quick-switcher-item {
  color: var(--txt-1, var(--app-text-primary, #132921));
}

.quick-switcher-item:hover:not(.quick-switcher-item--active) {
  background: var(--bento-bg, rgba(255, 255, 255, 0.45));
}

.quick-switcher-active-bar {
  position: absolute;
  left: 4px;
  top: 10px;
  bottom: 10px;
  width: 3px;
  border-radius: 999px;
  background: var(--accent, #0e8254);
  z-index: 2;
}

.quick-switcher-badge {
  background: var(--bento-bg, rgba(255, 255, 255, 0.68));
  border: 1px solid var(--bento-border, var(--island-border, rgba(255, 255, 255, 0.92)));
  color: var(--txt-2, var(--app-text-secondary, #466359));
}

.quick-switcher-current-badge {
  background: var(--accent-soft, rgba(18, 158, 104, 0.14));
  color: var(--accent, #0e8254);
}

.quick-switcher-popout-btn {
  color: var(--txt-2, var(--app-text-secondary, #466359));
}

.quick-switcher-popout-btn:hover {
  color: var(--accent, #0e8254);
}

.quick-switcher-list .key-glass {
  backdrop-filter: none;
  -webkit-backdrop-filter: none;
}
</style>
