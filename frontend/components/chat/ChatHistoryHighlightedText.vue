<template>
  <template v-for="(part, idx) in segments" :key="idx">
    <mark v-if="part.highlight" class="chat-history-highlight">{{ part.text }}</mark>
    <template v-else>{{ part.text }}</template>
  </template>
</template>

<script setup>
import { computed } from 'vue'
import { splitHighlightSegments } from '~/lib/chat/chat-history-tools'

const props = defineProps({
  text: { type: String, default: '' },
  keyword: { type: String, default: '' }
})

const segments = computed(() => splitHighlightSegments(props.text, props.keyword))
</script>

<style scoped>
.chat-history-highlight {
  background-color: rgba(250, 204, 21, 0.45);
  color: inherit;
  padding: 0 1px;
  border-radius: 2px;
}
</style>
