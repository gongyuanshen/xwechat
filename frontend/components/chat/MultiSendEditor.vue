<template>
  <div class="multi-send-editor space-y-2" data-testid="multi-send-editor">
    <div class="flex items-center justify-between gap-2 text-xs">
      <span class="font-medium text-gray-700 dark:text-gray-200">
        发送内容队列（{{ bubbles.length }}/{{ maxBubbles }} 条）
      </span>
      <div class="flex items-center gap-2">
        <button
          v-if="canSplitParagraphs"
          type="button"
          class="rounded border border-gray-200 dark:border-gray-700 px-2 py-0.5 text-[11px] text-gray-600 dark:text-gray-300 hover:border-[#07c160] hover:text-[#07c160]"
          :disabled="disabled"
          data-testid="multi-send-split-btn"
          @click="splitFirstBubbleByBlankLines"
        >
          按空行拆分为多条
        </button>
        <button
          type="button"
          class="rounded bg-[#07c160]/12 px-2 py-0.5 text-[11px] font-medium text-[#07c160] hover:bg-[#07c160]/20 disabled:opacity-40"
          :disabled="disabled || bubbles.length >= maxBubbles"
          data-testid="multi-send-add-btn"
          @click="addBubble"
        >
          + 添加气泡
        </button>
      </div>
    </div>

    <div class="space-y-2 max-h-60 overflow-y-auto pr-0.5" role="list" aria-label="多气泡连发列表">
      <div
        v-for="(bubble, idx) in bubbles"
        :key="bubble.id"
        role="listitem"
        :draggable="!disabled"
        class="multi-send-item rounded-xl border p-2 transition-colors"
        :class="[
          dragOverIndex === idx
            ? 'border-[#07c160] bg-[#07c160]/5'
            : 'border-gray-200 dark:border-gray-700 bg-gray-50/70 dark:bg-[#1e211f]'
        ]"
        :data-bubble-index="idx"
        :data-bubble-id="bubble.id"
        data-testid="multi-send-bubble"
        @dragstart="onDragStart(idx, $event)"
        @dragover.prevent="onDragOver(idx)"
        @dragleave="onDragLeave(idx)"
        @drop.prevent="onDrop(idx)"
        @dragend="onDragEnd"
      >
        <div class="mb-1.5 flex items-center justify-between gap-2 text-[11px] text-gray-500 dark:text-gray-400">
          <div class="flex items-center gap-1.5">
            <span
              class="cursor-grab select-none rounded px-1 py-0.5 text-gray-400 hover:bg-gray-200/70 dark:hover:bg-gray-700"
              title="拖动调整发送顺序"
              aria-hidden="true"
            >⋮⋮</span>
            <span class="font-medium text-gray-700 dark:text-gray-200">第 {{ idx + 1 }} 条</span>
            <span class="tabular-nums opacity-75">{{ String(bubble.content || '').length }} 字</span>
          </div>

          <div class="flex items-center gap-1">
            <button
              type="button"
              class="rounded border border-gray-200 dark:border-gray-700 px-1.5 py-0.5 hover:border-[#07c160] hover:text-[#07c160] disabled:opacity-35"
              :disabled="disabled || idx === 0"
              :aria-label="`上移第 ${idx + 1} 条`"
              title="上移"
              data-testid="multi-send-move-up"
              @click="moveBubble(idx, -1)"
            >↑</button>
            <button
              type="button"
              class="rounded border border-gray-200 dark:border-gray-700 px-1.5 py-0.5 hover:border-[#07c160] hover:text-[#07c160] disabled:opacity-35"
              :disabled="disabled || idx === bubbles.length - 1"
              :aria-label="`下移第 ${idx + 1} 条`"
              title="下移"
              data-testid="multi-send-move-down"
              @click="moveBubble(idx, 1)"
            >↓</button>
            <button
              type="button"
              class="rounded border border-gray-200 dark:border-gray-700 px-1.5 py-0.5 text-red-500 hover:bg-red-50 dark:hover:bg-red-950/30 disabled:opacity-35"
              :disabled="disabled || bubbles.length <= 1"
              :aria-label="`删除第 ${idx + 1} 条`"
              title="删除该气泡"
              data-testid="multi-send-remove"
              @click="removeBubble(idx)"
            >删除</button>
          </div>
        </div>

        <div
          v-if="bubble.quote && !isGroup"
          class="mb-1.5 flex items-center justify-between gap-2 rounded bg-white/80 dark:bg-black/20 px-2 py-1 text-[11px] text-gray-600 dark:text-gray-300 border-l-2 border-[#07c160]"
        >
          <span class="truncate" :class="{ 'privacy-blur': privacyMode }">引用 {{ bubble.quote.display_name }}：{{ bubble.quote.text }}</span>
          <button
            type="button"
            class="shrink-0 text-gray-400 hover:text-gray-700"
            :disabled="disabled"
            aria-label="移除该条引用"
            @click="clearBubbleQuote(idx)"
          >×</button>
        </div>

        <div
          v-if="isGroup && Array.isArray(bubble.mentions) && bubble.mentions.length > 0"
          class="mb-1.5 flex flex-wrap items-center gap-1 text-[10px]"
        >
          <span class="text-gray-500">@提醒：</span>
          <span
            v-for="m in bubble.mentions"
            :key="m.member_id"
            :class="{ 'privacy-blur': privacyMode }"
            class="rounded-full bg-[#07c160]/12 px-1.5 py-0.5 text-[#07c160]"
          >@{{ m.display_name }}</span>
        </div>

        <textarea
          :value="bubble.content"
          :class="{ 'privacy-blur': privacyMode }"
          rows="2"
          class="w-full resize-none rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-[#232624] px-2.5 py-1.5 text-xs text-gray-900 dark:text-gray-100 outline-none focus:border-[#07c160] disabled:opacity-60"
          :disabled="disabled"
          :placeholder="idx === 0 ? '输入第 1 条消息内容…' : `输入第 ${idx + 1} 条连发消息…`"
          :aria-label="`第 ${idx + 1} 条消息内容`"
          data-testid="multi-send-textarea"
          @input="updateBubbleContent(idx, $event.target.value)"
        />
      </div>
    </div>

    <p class="text-[11px] text-gray-500 dark:text-gray-400">
      到时请保持 xwechat 运行、应用已解锁且微信登录当前账号。错过时间不会补发，结果不明时会停止连发，等待你核对。
    </p>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import {
  createBubbleDraft,
  MAX_MULTI_SEND_BUBBLES,
  moveBubbleByOffset,
  reorderBubbles
} from '~/utils/scheduledSend'
import { reconcileMentionsWithText } from '~/utils/nativeSendHelpers'

const props = defineProps({
  privacyMode: { type: Boolean, default: false },
  modelValue: {
    type: Array,
    default: () => []
  },
  isGroup: {
    type: Boolean,
    default: false
  },
  disabled: {
    type: Boolean,
    default: false
  },
  maxBubbles: {
    type: Number,
    default: MAX_MULTI_SEND_BUBBLES
  }
})

const emit = defineEmits(['update:modelValue'])

const dragFromIndex = ref(-1)
const dragOverIndex = ref(-1)

const bubbles = computed(() => {
  return Array.isArray(props.modelValue) && props.modelValue.length > 0
    ? props.modelValue
    : [createBubbleDraft()]
})

const canSplitParagraphs = computed(() => {
  if (bubbles.value.length !== 1) return false
  const parts = String(bubbles.value[0]?.content || '').split(/\n\s*\n+/).map((s) => s.trim()).filter(Boolean)
  return parts.length >= 2 && parts.length <= props.maxBubbles
})

const updateList = (nextList) => {
  emit('update:modelValue', nextList)
}

const addBubble = () => {
  if (props.disabled || bubbles.value.length >= props.maxBubbles) return
  updateList([...bubbles.value, createBubbleDraft()])
}

const removeBubble = (idx) => {
  if (props.disabled || bubbles.value.length <= 1) return
  updateList(bubbles.value.filter((_, i) => i !== idx))
}

const moveBubble = (idx, delta) => {
  if (props.disabled) return
  updateList(moveBubbleByOffset(bubbles.value, idx, delta))
}

const updateBubbleContent = (idx, nextText) => {
  const next = bubbles.value.map((item, i) => {
    if (i !== idx) return item
    const mentions = props.isGroup && Array.isArray(item.mentions) && item.mentions.length > 0
      ? reconcileMentionsWithText(nextText, item.mentions)
      : item.mentions
    return { ...item, content: nextText, mentions }
  })
  updateList(next)
}

const clearBubbleQuote = (idx) => {
  updateList(bubbles.value.map((item, i) => (i === idx ? { ...item, quote: null } : item)))
}

const splitFirstBubbleByBlankLines = () => {
  if (!canSplitParagraphs.value || props.disabled) return
  const first = bubbles.value[0]
  const parts = String(first?.content || '').split(/\n\s*\n+/).map((s) => s.trim()).filter(Boolean)
  if (parts.length < 2) return
  const next = parts.slice(0, props.maxBubbles).map((text, index) => createBubbleDraft({
    content: text,
    quote: index === 0 ? first.quote : null,
    mentions: props.isGroup && Array.isArray(first.mentions) ? reconcileMentionsWithText(text, first.mentions) : []
  }))
  updateList(next)
}

const onDragStart = (idx, event) => {
  if (props.disabled) return
  dragFromIndex.value = idx
  event.dataTransfer.setData('text/plain', String(idx))
  event.dataTransfer.effectAllowed = 'move'
}

const onDragOver = (idx) => {
  if (props.disabled) return
  dragOverIndex.value = idx
}

const onDragLeave = (idx) => {
  if (dragOverIndex.value === idx) dragOverIndex.value = -1
}

const onDrop = (toIdx) => {
  if (props.disabled) return
  const fromIdx = dragFromIndex.value
  dragFromIndex.value = -1
  dragOverIndex.value = -1
  if (fromIdx < 0 || fromIdx === toIdx) return
  updateList(reorderBubbles(bubbles.value, fromIdx, toIdx))
}

const onDragEnd = () => {
  dragFromIndex.value = -1
  dragOverIndex.value = -1
}
</script>
