<template>
  <div
    class="wechat-emoji-picker glass-modal-panel absolute bottom-[calc(100%+8px)] left-0 z-[50] w-[336px] max-w-[92vw] rounded-[18px] overflow-hidden select-none"
    role="dialog"
    aria-label="微信默认表情"
    data-testid="wechat-emoji-picker"
    @click.stop
  >
    <div class="emoji-header flex items-center justify-between gap-2 px-2.5 py-2">
      <div class="emoji-tablist frosted-track flex items-center gap-1 overflow-x-auto rounded-full p-0.5" role="tablist" aria-label="表情分组">
        <button
          v-for="cat in categories"
          :key="cat.id"
          type="button"
          role="tab"
          :aria-selected="activeCategoryId === cat.id"
          class="emoji-tab px-2.5 py-1 rounded-full text-xs font-medium transition-colors whitespace-nowrap"
          :class="activeCategoryId === cat.id
            ? 'key-glass key-glass-accent key-glass-btn emoji-tab--active'
            : ''"
          :data-testid="`emoji-tab-${cat.id}`"
          @click="activeCategoryId = cat.id"
        >
          <span>{{ cat.label }}</span>
        </button>
      </div>
      <button
        type="button"
        class="emoji-close-btn key-glass key-glass-btn shrink-0 flex h-6 w-6 items-center justify-center rounded-full text-xs"
        aria-label="关闭表情面板"
        @click="$emit('close')"
      >
        <span>×</span>
      </button>
    </div>

    <div class="grid grid-cols-8 gap-1 p-2 max-h-[220px] overflow-y-auto" role="tabpanel">
      <button
        v-for="item in activeItems"
        :key="item.code"
        type="button"
        class="wechat-emoji-cell flex h-9 w-9 items-center justify-center rounded-[10px] transition-colors"
        :title="item.code"
        :aria-label="`插入表情 ${item.label}`"
        :data-emoji-code="item.code"
        @click="$emit('select', item.code)"
      >
        <img
          :src="item.src"
          :alt="item.code"
          class="h-6 w-6 object-contain pointer-events-none"
          loading="lazy"
          decoding="async"
        />
      </button>
    </div>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { WECHAT_EMOJI_CATEGORIES } from '~/utils/wechatEmojis'

defineEmits(['select', 'close'])

const categories = WECHAT_EMOJI_CATEGORIES
const activeCategoryId = ref(categories[0].id)
const activeItems = computed(() => {
  return categories.find((cat) => cat.id === activeCategoryId.value)?.items || categories[0].items
})
</script>

<style scoped>
.wechat-emoji-picker {
  z-index: 50;
  border-radius: 18px;
  color: var(--txt-1, #132921);
}

.emoji-header {
  border-bottom: 1px solid var(--hairline, rgba(22, 70, 56, 0.09));
}

.emoji-tab {
  color: var(--txt-2, #466359);
  cursor: pointer;
}

.emoji-tab:hover:not(.emoji-tab--active) {
  color: var(--txt-1, #132921);
  background: rgba(255, 255, 255, 0.28);
}

html[data-theme='dark'] .emoji-tab:hover:not(.emoji-tab--active) {
  background: rgba(255, 255, 255, 0.08);
}

.emoji-tab--active {
  color: var(--accent, #0e8254);
  font-weight: 600;
}

.emoji-close-btn {
  color: var(--txt-2, #466359);
  cursor: pointer;
}

.emoji-close-btn:hover {
  color: var(--txt-1, #132921);
}

.wechat-emoji-cell {
  cursor: pointer;
}

.wechat-emoji-cell:hover {
  background: var(--accent-soft, rgba(18, 158, 104, 0.14));
}

.wechat-emoji-cell:focus-visible,
.emoji-tab:focus-visible,
.emoji-close-btn:focus-visible {
  outline: 2px solid var(--accent, #0e8254);
  outline-offset: 1px;
}
</style>
