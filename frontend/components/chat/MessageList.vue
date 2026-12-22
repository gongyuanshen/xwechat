<template>
  <div ref="messageContainerRef" class="message-list stream-mask flex-1 overflow-y-auto min-h-0"
    :class="{ 'message-window-scroll': windowed }"
    @scroll.passive="onScroll" @pointerdown.capture="startDrag" @focusin="onFocus" @focusout="onFocus"
    @click.capture="onDisclosure" @toggle.capture="onDisclosure">
    <ErrorNotice v-if="state.sendOperationsError?.value" :message="state.sendOperationsError.value" compact class="mb-2 text-xs text-red-500" />
    <div v-if="selectedContact && hasMoreMessages" class="flex justify-center mb-4">
      <button
        type="button"
        class="message-list-load-more text-xs px-3 py-1 select-none cursor-pointer disabled:opacity-60 disabled:cursor-default"
        :disabled="isLoadingMessages"
        @click="loadMoreMessages"
      >
        {{ isLoadingMessages ? '加载中...' : '加载更多消息（或继续上滑）' }}
      </button>
    </div>

    <div v-if="isLoadingMessages && renderMessages.length === 0" class="message-list-status text-center text-sm py-6">
      加载中...
    </div>
    <ErrorNotice v-else-if="messagesError" :message="messagesError" compact class="text-center text-sm text-red-500 py-6" />
    <div v-else-if="renderMessages.length === 0" class="message-list-status text-center text-sm py-6">
      暂无聊天记录
    </div>

    <div ref="windowBody" data-message-window-body>
      <template v-for="item in items" :key="item.key">
        <div v-if="item.height" :style="{ height: item.height + 'px' }" aria-hidden="true" data-message-window-spacer />
        <div v-else class="message-window-row" :ref="element => rowElement(item.messageId, element)"
          :data-message-window-key="item.messageId">
          <MessageItem
            :message="rows[item.index].message"
            :show-time-divider="rows[item.index].showTimeDivider"
            :time-divider="rows[item.index].timeDivider"
            :state="state"
          />
        </div>
      </template>
    </div>
  </div>
</template>

<script>
import { defineComponent, ref } from 'vue'
import MessageItem from '~/components/chat/MessageItem.vue'
import { useMessageWindow } from '~/composables/chat/useMessageWindow'

export default defineComponent({
  name: 'MessageList',
  components: { MessageItem },
  props: {
    state: { type: Object, required: true }
  },
  setup(props) {
    const windowBody = ref(null)
    return {
      ...props.state,
      windowBody,
      ...useMessageWindow(props.state, windowBody)
    }
  }
})
</script>

<style scoped>
.message-window-scroll { overflow-anchor: none; }
.message-window-row { display: flow-root; }
</style>
