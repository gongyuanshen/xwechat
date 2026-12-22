<template>
  <span class="relative flex shrink-0 items-center justify-center overflow-hidden bg-gray-200 font-semibold dark:bg-gray-700">
    <img
      v-if="src && !failed"
      :key="src"
      :src="src"
      :alt="name"
      class="h-full w-full object-cover"
      referrerpolicy="no-referrer"
      @error="failed = true"
    >
    <span v-else role="img" :aria-label="failed ? '头像未能加载' : '未提供头像'"
      :title="failed ? '头像未能加载，刷新会话详情可重试' : '未提供头像'">
      <span aria-hidden="true">{{ initial }}</span>
      <span v-if="failed" aria-hidden="true"
        class="absolute bottom-0 right-0 grid h-3 w-3 place-items-center rounded-tl bg-red-600 text-[9px] leading-none text-white">!</span>
    </span>
  </span>
</template>

<script setup>
import { ref, watch } from 'vue'

const props = defineProps({
  src: { type: String, default: '' },
  name: { type: String, default: '' },
  initial: { type: String, required: true }
})

const failed = ref(false)
watch(() => props.src, () => { failed.value = false })
</script>
