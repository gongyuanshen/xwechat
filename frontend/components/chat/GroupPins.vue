<template>
  <section data-testid="group-pins" class="group-pins shrink-0 text-xs" aria-label="群内置顶">
    <div class="flex items-center gap-2 px-4 py-1">
      <svg class="h-4 w-4 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" aria-hidden="true">
        <path d="M7 3h10l-2 3v5l4 4H5l4-4V6L7 3Zm5 12v7" />
      </svg>
      <button v-if="pins.items.length" type="button" class="flex min-w-0 flex-1 items-center gap-2 rounded px-1 py-1 text-left"
        :aria-expanded="pins.expanded" aria-label="置顶消息" :disabled="pins.status === 'jumping'" @click="pins.toggle">
        <strong class="shrink-0 font-medium">置顶消息 · {{ pins.items.length }}</strong>
        <span class="min-w-0 flex-1 truncate">{{ pins.status === 'jumping' ? '正在定位原文…' : summary(pins.items[0]) }}</span>
        <svg class="h-3.5 w-3.5 shrink-0" :class="{ 'rotate-180': pins.expanded }" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true">
          <path d="m3 6 5 5 5-5" />
        </svg>
      </button>
      <div v-else class="min-w-0 flex-1 break-words px-1" role="status">
        <span v-if="pins.status === 'loading'">正在读取置顶消息…</span>
        <span v-else-if="pins.status === 'error'" role="alert" class="text-red-700 dark:text-red-300">{{ privacyMode ? '置顶消息操作失败，请刷新重试。' : pins.reason }}</span>
        <span v-else-if="pins.status === 'unsupported'">暂不支持查看置顶消息：{{ pins.reason }}</span>
        <span v-else>暂无置顶消息</span>
      </div>
      <button type="button" class="shrink-0 rounded p-1.5" aria-label="刷新置顶消息" title="刷新置顶消息"
        :disabled="pins.status === 'loading'" @click="pins.refresh">
        <svg class="h-3.5 w-3.5" :class="{ 'motion-safe:animate-spin': pins.status === 'loading' }"
          fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
        </svg>
      </button>
    </div>
    <ol v-if="pins.expanded" class="max-h-40 overflow-y-auto px-4 pb-1">
      <li v-for="item in pins.items" :key="item.serverIdStr">
        <button type="button" data-testid="open-group-pin" :data-server-id="item.serverIdStr" :data-status="item.status"
          class="flex w-full items-center justify-between gap-3 rounded px-2 py-2 text-left"
          :disabled="jumpDisabled || item.status !== 'available'" @click="pins.open(item)">
          <span class="min-w-0 break-words">{{ summary(item) }}</span>
          <span v-if="item.status === 'available'" class="shrink-0 font-medium">查看原文</span>
          <span v-else class="min-w-0 break-words">{{ item.reason }}</span>
        </button>
      </li>
    </ol>
  </section>
</template>

<script setup>
const props = defineProps({
  pins: { type: Object, required: true },
  privacyMode: Boolean,
  jumpDisabled: Boolean
})

const summary = item => {
  if (item.status === 'missing') return '原文缺失'
  if (item.status === 'ambiguous') return '匹配不唯一'
  return props.privacyMode ? '已隐藏预览' : item.preview
}
</script>

<style scoped>
.group-pins { color: var(--chat-accent); background: var(--chat-subtle-bg); border-bottom: 1px solid var(--chat-input-border); }
button:hover:not(:disabled) { background: var(--chat-input-bg); }
button:focus-visible { outline: 2px solid var(--chat-focus-ring); }
</style>
