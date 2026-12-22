<template>
  <div v-if="items.length" class="chat-history-nested-matches mt-2 pl-3 border-l-2 border-gray-300 space-y-2">
    <div
      v-for="child in items"
      :key="child.path"
      class="chat-history-nested-match-row rounded-md px-2.5 py-2 bg-black/[0.03]"
      :class="{ 'chat-history-row--active-match': child.directMatch && child.matchIndex === activeMatchIndex }"
      :data-forward-path="child.path"
      :data-forward-match-index="child.directMatch ? child.matchIndex : undefined"
    >
      <div class="flex items-center justify-between gap-2 text-[11px] text-gray-500">
        <span class="truncate font-medium">
          <ChatHistoryHighlightedText
            :text="child.sender || '未知发言人'"
            :keyword="keyword"
          />
        </span>
        <span v-if="child.time" class="flex-shrink-0 text-gray-400">{{ child.time }}</span>
      </div>

      <div class="mt-0.5 text-xs text-gray-800 whitespace-pre-wrap break-words leading-relaxed">
        <template v-if="child.renderType === 'chatHistory'">
          <span class="text-gray-500">[嵌套合并转发] </span>
          <ChatHistoryHighlightedText :text="child.title || '聊天记录'" :keyword="keyword" />
        </template>
        <template v-else-if="child.renderType === 'link'">
          <span class="text-gray-500">[链接] </span>
          <ChatHistoryHighlightedText :text="child.title || child.content || child.url || '链接'" :keyword="keyword" />
          <div v-if="child.content && child.content !== child.title" class="text-gray-500 mt-0.5">
            <ChatHistoryHighlightedText :text="child.content" :keyword="keyword" />
          </div>
        </template>
        <template v-else-if="child.renderType === 'voice'">
          <span>[语音]</span>
          <span v-if="child.voiceTranscript" class="ml-1">
            <ChatHistoryHighlightedText :text="child.voiceTranscript" :keyword="keyword" />
          </span>
        </template>
        <template v-else-if="child.renderType === 'quote'">
          <div v-if="child.quoteLabel" class="text-[11px] text-gray-500">
            [引用] <ChatHistoryHighlightedText :text="child.quoteLabel" :keyword="keyword" />
          </div>
          <ChatHistoryHighlightedText :text="child.content" :keyword="keyword" />
        </template>
        <template v-else>
          <ChatHistoryHighlightedText :text="child.content || `[${child.renderType}]`" :keyword="keyword" />
        </template>
      </div>

      <ChatHistoryNestedMatches
        v-if="child.matchedChildren && child.matchedChildren.length"
        :items="child.matchedChildren"
        :keyword="keyword"
        :active-match-index="activeMatchIndex"
      />
    </div>
  </div>
</template>

<script>
import { defineComponent } from 'vue'
import ChatHistoryHighlightedText from '~/components/chat/ChatHistoryHighlightedText.vue'

export default defineComponent({
  name: 'ChatHistoryNestedMatches',
  components: { ChatHistoryHighlightedText },
  props: {
    items: { type: Array, default: () => [] },
    keyword: { type: String, default: '' },
    activeMatchIndex: { type: Number, default: -1 }
  }
})
</script>

<style scoped>
.chat-history-row--active-match {
  outline: 2px solid #07c160;
  outline-offset: -1px;
  background-color: rgba(7, 193, 96, 0.08);
}
</style>
