<template>
  <dialog ref="panel" aria-labelledby="exclusion-title" data-world-block @cancel.prevent="close" @keydown.stop>
    <form @submit.prevent="save">
      <header>
        <h2 id="exclusion-title">排除私聊</h2>
        <button type="button" :disabled="saving" @click="close">关闭</button>
      </header>
      <p>排除的私聊不参与本账号任何年份的统计和分享。群内发言和普通搜索不变。</p>
      <p v-if="error" role="alert">{{ error }}</p>
      <p v-else-if="!settings" role="status">正在核对会话…</p>
      <template v-if="settings">
        <input v-model.trim="query" type="search" aria-label="搜索私聊" placeholder="搜索昵称、备注或微信 ID" :disabled="saving" />
        <div class="options">
          <label><input v-model="onlySelected" type="checkbox" /> 只看已选（{{ selected.size }}）</label>
          <button type="button" :disabled="saving || !selected.size" @click="selected = new Set()">全部清空</button>
        </div>
        <div class="contacts">
          <label v-for="item in matches.slice(0, limit)" :key="item.username">
            <input v-model="selected" type="checkbox" :value="item.username"
              :disabled="saving || (!item.available && !selected.has(item.username))" />
            <span>{{ item.displayName }}<small>{{ item.username }}{{ item.available ? '' : ' · 已不在可选会话中' }}</small></span>
          </label>
          <button v-if="limit < matches.length" type="button" @click="limit += 100">显示更多（还剩 {{ matches.length - limit }}）</button>
          <p v-if="!matches.length">没有匹配的私聊</p>
        </div>
        <footer>
          <span role="status">已选 {{ selected.size }} 个私聊</span>
          <button type="submit" :disabled="saving || !changed || !!error">{{ saving ? '正在保存…' : '保存并重算' }}</button>
        </footer>
      </template>
    </form>
  </dialog>
</template>
<script setup>
import { computed, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { checkExclusionReceipt } from '~/composables/useEchoReport'

const props = defineProps({ account: String, api: Object })
const emit = defineEmits(['close', 'saved'])
const panel = ref(null), settings = shallowRef(null)
const query = ref(''), onlySelected = ref(false), limit = ref(100), selected = ref(new Set())
const error = ref(''), saving = ref(false)
const controller = new AbortController()
const matches = computed(() => {
  const text = query.value.toLowerCase()
  return settings.value.items.filter(item => (!onlySelected.value || selected.value.has(item.username))
    && (item.displayName.toLowerCase().includes(text) || item.username.toLowerCase().includes(text)))
})
const changed = computed(() => settings.value.items.some(item => selected.value.has(item.username) !== item.selected))
function close() {
  if (!saving.value) emit('close')
}
onMounted(async () => {
  panel.value.showModal()
  const { signal } = controller
  try {
    const data = await props.api.getWrappedExclusions({ account: props.account, choices: true, signal })
    if (signal.aborted) return
    checkExclusionReceipt(data, props.account)
    if (!Array.isArray(data.items) || data.items.some(item => !item?.username || typeof item.username !== 'string'
      || typeof item.displayName !== 'string' || typeof item.selected !== 'boolean' || typeof item.available !== 'boolean')
      || new Set(data.items.map(item => item.username)).size !== data.items.length) {
      throw new Error('私聊名单格式无效')
    }
    selected.value = new Set(data.items.filter(item => item.selected).map(item => item.username))
    if (selected.value.size !== data.excludedCount) throw new Error('已排除数量与私聊名单不一致')
    settings.value = data
  } catch (cause) {
    if (!signal.aborted) error.value = cause.message
  }
})
onBeforeUnmount(() => controller.abort())

async function save() {
  if (saving.value || !changed.value || error.value) return
  saving.value = true
  const { account, exclusionVersion: version } = settings.value
  try {
    const data = await props.api.saveWrappedExclusions({ account, version, usernames: [...selected.value] })
    checkExclusionReceipt(data, account)
    if (data.excludedCount !== selected.value.size || data.exclusionVersion === version) throw new Error('排除名单保存回执不一致')
    if (!controller.signal.aborted) emit('saved', data)
  } catch (cause) {
    if (!controller.signal.aborted) error.value = cause.message + ' 请关闭后重新读取名单。'
  } finally {
    saving.value = false
  }
}
</script>
<style scoped>
dialog { margin:auto; width:min(440px,96vw); max-height:90dvh; padding:20px; border:none; border-radius:14px; background:#f6f4e9; color:#203e3b; font-size:14px; }
dialog::backdrop { background:#041719ac; }
form { display:grid; gap:14px; }
h2 { font:600 20px/1.3 system-ui; }
p,small { color:#48635c; font-size:13px; line-height:1.65; }
small { display:block; font-size:12px; }
header,footer,.options { display:flex; gap:8px; align-items:center; justify-content:space-between; }
input[type=search] { padding:10px; border-radius:7px; border:1px solid #bbc9bd; background:white; min-width:0; }
input[type=checkbox] { accent-color:#315e56; width:16px; height:16px; flex:none; }
label { display:flex; gap:12px; align-items:center; cursor:pointer; overflow-wrap:anywhere; }
.contacts { max-height:38vh; overflow-y:auto; border-block:1px solid #cbd4c9; }
.contacts label { padding:8px; }
.contacts label:hover { background:#e8ecdf; }
button { padding:6px 10px; color:#315e56; border-radius:6px; border:1px solid #9caea1; }
button[type=submit] { padding:10px 16px; background:#315e56; color:white; }
button:disabled { opacity:.5; }
[role=alert] { color:#943510; }
</style>
