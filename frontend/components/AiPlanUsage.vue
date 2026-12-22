<template>
  <span class="plan-usage">
    <button v-if="desktop" type="button" class="ais-refresh" @click="open">{{ label }}</button>
    <a v-else :href="usageUrl" target="_blank" rel="noopener noreferrer">{{ label }}</a>
    <span v-if="error" role="alert" class="text-red-600 dark:text-red-300">{{ error }}</span>
  </span>
</template>

<script setup>
import { ref } from 'vue'
import { usageUrl } from '../lib/ai-routing'

defineProps({ label: { type: String, default: '使用 ChatGPT 套餐 · 管理用量 ↗' } })
const desktop = typeof window !== 'undefined' && window.wechatDesktop
const error = ref('')
async function open() {
  error.value = ''
  try {
    const result = await desktop.openExternalUrl(usageUrl)
    if (!result?.success) throw new Error('打开 ChatGPT 用量管理失败。')
  } catch (cause) { error.value = cause.message }
}
</script>

<style scoped>
.plan-usage { display:inline-flex; flex-wrap:wrap; align-items:center; gap:4px; font-size:12px; line-height:1.5; }
.plan-usage :is(button,a) { color:inherit; cursor:pointer; text-decoration:underline; text-underline-offset:3px; }
</style>
