<template>
  <div class="px-3.5 py-3 space-y-2 text-xs">
    <button type="button" class="font-medium text-[13px]" :aria-expanded="open" @click="open = !open">
      会话关键词 · {{ rules.length }} 个会话 {{ open ? '收起' : '设置' }}
    </button>
    <p class="text-[var(--app-text-muted)]">设置后只提醒命中关键词或群里直接 @ 我的消息。静音、免打扰、黑白名单照常生效。</p>
    <NotificationContactPicker v-if="open" v-slot="{ sessions }" :account="account" :api="api"
      mode="keywords" :disabled="disabled" :model-value="[]" @update:model-value="choose($event[0])">
      <div class="space-y-2 min-w-0">
        <div v-if="rules.length" class="flex gap-2 flex-wrap">
          <button v-for="item in rules" :key="item.username" type="button" class="underline break-all"
            :disabled="disabled" @click="choose(item.username)">{{ sessions.get(item.username)?.displayName || item.username }}</button>
        </div>
        <fieldset v-if="username" :disabled="disabled" class="space-y-2 min-w-0">
          <strong class="break-all">{{ sessions.get(username)?.displayName }} · {{ username }}</strong>
          <textarea v-model="draft" rows="3" aria-label="会话关键词" placeholder="每行一个关键词，按原文匹配" />
          <input v-model="sample" type="text" aria-label="样例来信" placeholder="输入样例来信，不会发送" />
          <label v-if="username.endsWith('@chatroom')" class="block"><input v-model="mention" type="checkbox" /> 群里直接 @ 我</label>
          <div class="flex flex-wrap gap-3">
            <button type="button" :disabled="!keywords.length" @click="preview">预览提醒</button>
            <button type="button" class="text-[var(--app-accent)]" :disabled="!keywords.length || !sessions.has(username)" @click="save(false)">保存关键词</button>
            <button v-if="saved" type="button" @click="save(true)">移除规则</button>
          </div>
          <p v-if="result" role="status" class="break-all">{{ result }}</p>
          <p v-if="error" role="alert">{{ error }}</p>
        </fieldset>
        <p v-else>选择一个会话开始编辑。</p>
      </div>
    </NotificationContactPicker>
  </div>
</template>
<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import NotificationContactPicker from './NotificationContactPicker.vue'

const props = defineProps({ account: String, api: Object, rules: Array, disabled: Boolean })
const emit = defineEmits(['change'])
const open = ref(false), username = ref(''), draft = ref(''), mention = ref(false), sample = ref('')
const error = ref(''), result = ref('')
const saved = computed(() => props.rules.find(item => item.username === username.value))
const keywords = computed(() => [...new Set(
  draft.value.split('\n').map(word => word.trim().replace(/\s+/g, ' ')).filter(Boolean)
)])
let version = 0
function choose(id) {
  username.value = id
  draft.value = saved.value ? saved.value.keywords.join('\n') : ''
  sample.value = ''
  mention.value = false
}
function save(remove) {
  const rules = props.rules.filter(item => item.username !== username.value)
    .map(item => ({ username: item.username, keywords: [...item.keywords] }))
  if (!remove) rules.push({ username: username.value, keywords: keywords.value })
  emit('change', rules)
}
async function preview() {
  const request = ++version
  result.value = error.value = ''
  try {
    const text = await window.wechatDesktop.previewNotificationKeywords({
      account: props.account, username: username.value, keywords: keywords.value, sample: sample.value, mention: mention.value,
    })
    if (request === version) result.value = text
  } catch (cause) {
    if (request === version) error.value = cause.message
  }
}
watch([username, draft, sample, mention, open], () => {
  version++
  result.value = error.value = ''
}, { flush: 'sync' })
watch(() => props.rules, () => choose(username.value))
watch(open, active => { if (!active) choose('') })
onBeforeUnmount(() => { version++ })
</script>
<style scoped>
textarea, input[type=text] { width:100%; padding:7px; border:1px solid var(--app-border); border-radius:6px; background:var(--app-surface-bg); }
button:disabled { opacity:.5; }
</style>
