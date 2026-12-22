<template>
  <label class="grid min-w-0 gap-1">{{ label }}
    <select v-model="key" class="w-full min-w-0 rounded border bg-transparent px-2 py-1">
      <option value="">跟随 AI 服务中的{{ vision ? '视觉' : '功能' }}设置</option>
      <option v-for="p in choices" :key="p.key" :value="p.key">{{ p.label }}</option>
    </select>
    <span v-if="selection && !choices.some(p => p.key === key && p.choice.revision === selection.revision)" role="alert" class="text-red-600">服务已变更，请重新选择。</span>
    <span v-else-if="!choices.length" class="opacity-75">请在设置 → AI 服务中配置{{ vision ? '视觉' : '' }}模型。</span>
  </label>
</template>

<script setup>
import { computed } from 'vue'
import { savedTargets } from '~/lib/ai-routing'

const props = defineProps({ profiles: { type: Array, required: true }, label: { type: String, required: true }, vision: Boolean })
const selection = defineModel({ required: true })
const choices = computed(() => savedTargets(props.profiles))
const key = computed({
  get: () => selection.value
    ? JSON.stringify([selection.value.id, selection.value.model_id || props.profiles.find(p => p.id === selection.value.id)?.model])
    : '',
  set(value) {
    if (!value) { selection.value = null; return }
    const { choice } = choices.value.find(p => p.key === value)
    selection.value = { id: choice.profile_id, revision: choice.revision, model_id: choice.model_id }
  },
})
</script>
