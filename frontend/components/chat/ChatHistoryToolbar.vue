<template>
  <div
    class="chat-history-toolbar px-3 py-2 border-b border-gray-200 space-y-1.5 text-xs select-none"
    data-testid="forward-toolbar"
    @mousedown.stop
  >
    <div class="flex flex-wrap items-center gap-1.5">
      <input
        :value="keyword"
        type="text"
        data-testid="forward-search-input"
        aria-label="在合并转发记录内搜索关键词"
        placeholder="搜索关键词（含嵌套）..."
        class="chat-history-toolbar__input flex-1 min-w-[140px] px-2 py-1 rounded border border-gray-200 bg-white text-xs outline-none focus:border-[#07c160]"
        :class="{ 'privacy-blur': privacyMode }"
        @input="$emit('update:keyword', $event.target.value)"
        @keydown.enter.exact="onSearchEnter($event, false)"
        @keydown.enter.shift="onSearchEnter($event, true)"
        @keydown.escape="onSearchEscape($event)"
      />

      <select
        :value="sender"
        data-testid="forward-sender-select"
        aria-label="按发言人筛选"
        class="chat-history-toolbar__select max-w-[160px] px-2 py-1 rounded border border-gray-200 bg-white text-xs outline-none focus:border-[#07c160]"
        :class="{ 'privacy-blur': privacyMode }"
        @change="$emit('update:sender', $event.target.value)"
      >
        <option value="">全部发言人</option>
        <option
          v-for="(item, idx) in senders"
          :key="item.name"
          :value="item.name"
        >
          {{ formatSenderOption(item, idx) }}
        </option>
      </select>

      <button
        v-if="hasFilter"
        type="button"
        data-testid="forward-clear-filter"
        class="chat-history-toolbar__btn px-2 py-1 rounded border border-gray-200 bg-white hover:bg-gray-50"
        title="清空筛选"
        @click="$emit('clear-filter')"
      >
        清空
      </button>
    </div>

    <div class="flex flex-wrap items-center justify-between gap-1.5">
      <div class="flex items-center gap-1.5 min-w-0">
        <span
          data-testid="forward-match-status"
          role="status"
          aria-live="polite"
          class="text-[11px] text-gray-500 truncate"
        >
          {{ statusText }}
        </span>

        <template v-if="hasFilter && matchedCount > 0">
          <button
            type="button"
            data-testid="forward-match-prev"
            class="chat-history-toolbar__btn px-1.5 py-0.5 rounded border border-gray-200 bg-white hover:bg-gray-50"
            title="上一条匹配 (Shift+Enter)"
            aria-label="上一条匹配"
            @click="$emit('prev-match')"
          >
            上一条
          </button>
          <button
            type="button"
            data-testid="forward-match-next"
            class="chat-history-toolbar__btn px-1.5 py-0.5 rounded border border-gray-200 bg-white hover:bg-gray-50"
            title="下一条匹配 (Enter)"
            aria-label="下一条匹配"
            @click="$emit('next-match')"
          >
            下一条
          </button>
        </template>
      </div>

      <div class="flex flex-wrap items-center gap-1">
        <button
          type="button"
          data-testid="forward-export-md"
          class="chat-history-toolbar__btn px-2 py-0.5 rounded border border-gray-200 bg-white hover:bg-gray-50 disabled:opacity-50 disabled:cursor-not-allowed"
          :disabled="exportDisabled || totalCount === 0"
          title="导出合并转发子记录为 Markdown（不含顶层消息锚点）"
          @click="$emit('export-markdown')"
        >
          导出 Markdown
        </button>
        <button
          type="button"
          data-testid="forward-export-txt"
          class="chat-history-toolbar__btn px-2 py-0.5 rounded border border-gray-200 bg-white hover:bg-gray-50 disabled:opacity-50 disabled:cursor-not-allowed"
          :disabled="exportDisabled || totalCount === 0"
          title="导出合并转发子记录为 TXT（不含顶层消息锚点）"
          @click="$emit('export-txt')"
        >
          导出 TXT
        </button>
        <button
          v-if="canPopout"
          type="button"
          data-testid="forward-open-popout"
          class="chat-history-toolbar__btn px-2 py-0.5 rounded border border-gray-200 bg-white hover:bg-gray-50 disabled:opacity-50 disabled:cursor-not-allowed"
          :disabled="popoutBusy || totalCount === 0"
          title="在独立桌面窗口中打开此合并转发记录"
          @click="$emit('open-popout')"
        >
          {{ popoutBusy ? '打开中...' : '在独立窗口打开' }}
        </button>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { maskPrivacyName } from '~/lib/chat/chat-history-tools'
import { isImeComposing } from '~/utils/ime'

const props = defineProps({
  keyword: { type: String, default: '' },
  sender: { type: String, default: '' },
  senders: { type: Array, default: () => [] },
  totalCount: { type: Number, default: 0 },
  nestedCount: { type: Number, default: 0 },
  hasFilter: { type: Boolean, default: false },
  matchedCount: { type: Number, default: 0 },
  activeMatchIndex: { type: Number, default: -1 },
  privacyMode: { type: Boolean, default: false },
  canPopout: { type: Boolean, default: false },
  popoutBusy: { type: Boolean, default: false },
  exportDisabled: { type: Boolean, default: false }
})

const emit = defineEmits([
  'update:keyword',
  'update:sender',
  'prev-match',
  'next-match',
  'clear-filter',
  'export-markdown',
  'export-txt',
  'open-popout'
])

const onSearchEnter = (event, isShift) => {
  if (isImeComposing(event)) return
  event.preventDefault()
  emit(isShift ? 'prev-match' : 'next-match')
}

const onSearchEscape = (event) => {
  if (isImeComposing(event)) return
  if (props.keyword) {
    event.preventDefault()
    event.stopPropagation()
    emit('update:keyword', '')
  }
}

const formatSenderOption = (item, idx) => {
  if (props.privacyMode) {
    return `发言人 ${idx + 1} (${maskPrivacyName(item.name)}) (${item.count})`
  }
  return `${item.name} (${item.count})`
}

const statusText = computed(() => {
  if (props.hasFilter) {
    if (props.matchedCount <= 0) {
      return `未找到匹配子消息（共 ${props.totalCount} 条）`
    }
    const current = props.activeMatchIndex >= 0 && props.activeMatchIndex < props.matchedCount
      ? props.activeMatchIndex + 1
      : 1
    return `第 ${current} / ${props.matchedCount} 条匹配（共 ${props.totalCount} 条）`
  }
  if (props.nestedCount > 0) {
    return `共 ${props.totalCount} 条子消息（含嵌套 ${props.nestedCount} 条）`
  }
  return `共 ${props.totalCount} 条子消息`
})
</script>

<style scoped>
.chat-history-toolbar {
  background-color: var(--app-surface-bg, #ffffff);
  border-color: var(--app-border, #e5e7eb);
}
</style>
