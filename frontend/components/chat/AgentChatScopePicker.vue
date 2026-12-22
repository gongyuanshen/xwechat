<template>
  <div ref="anchor" class="agent-chat-scope" @keydown.esc.stop="close(true)">
    <button ref="trigger" type="button" class="agent-chat-scope-trigger" aria-label="选择聊天范围" :aria-expanded="open" :aria-controls="id" :disabled="disabled || !account" :title="disabled ? '停止处理后可更改聊天范围' : '选择本次对话可查阅的聊天'" @click="toggle">
      <AtSign :size="16" :stroke-width="1.8" aria-hidden="true" /><span>{{ label }}</span>
    </button>
    <section v-if="open" :id="id" class="agent-chat-scope-popover" :style="popoverStyle" aria-label="聊天范围">
      <header><strong>选择聊天范围</strong><button type="button" aria-label="关闭范围选择" @click="close(true)"><X :size="16" :stroke-width="1.8" aria-hidden="true" /></button></header>
      <label class="agent-chat-scope-search"><Search :size="16" :stroke-width="1.8" aria-hidden="true" /><input ref="search" v-model="query" aria-label="搜索聊天范围" placeholder="搜索联系人或群聊" /></label>
      <label class="agent-chat-scope-all"><input type="checkbox" aria-label="所有聊天" :checked="allChecked" :indeterminate="!allChecked && selected.length > 0" @change="selectAll($event.target.checked)" />所有聊天<small>查阅当前账号的全部聊天</small></label>
      <SavedChatSetsBar
        :account="account"
        :candidates="candidates"
        :selected="savedBarSelected"
        :privacy-mode="privacyMode"
        :disabled="disabled || loading || !!error"
        @apply="applySavedSet"
      />
      <p v-if="loading" role="status">正在加载聊天列表…</p>
      <p v-else-if="error" class="agent-error" role="alert">{{ error }} <button type="button" aria-label="重新加载聊天列表" @click="load">重试</button></p>
      <div v-else class="agent-chat-scope-options" @scroll.passive="onOptionsScroll">
        <label v-for="item in visibleFiltered" :key="item.username"><input type="checkbox" :value="item.username" :checked="all || selectedSet.has(item.username)" @change="selectChat(item.username, $event.target.checked)" /><span :class="{ 'privacy-blur': privacyMode }">{{ item.name || item.username }}</span><small>{{ item.username.endsWith('@chatroom') ? '群聊' : '联系人' }}</small></label>
        <button v-if="filtered.length > visibleLimit" type="button" class="agent-chat-scope-more" @click="visibleLimit += SCOPE_PAGE_SIZE">显示更多（剩余 {{ filtered.length - visibleLimit }} 个）</button>
        <p v-if="!filtered.length">{{ query ? '没有找到匹配的聊天' : '当前账号还没有聊天' }}</p>
      </div>
      <footer><small>{{ all ? '所有聊天' : `已选择 ${selected.length} 个聊天` }}</small><button type="button" aria-label="应用聊天范围" :disabled="loading || !!error || (!all && !selected.length)" @click="apply">应用范围</button></footer>
    </section>
  </div>
</template>
<script setup>
import { computed, getCurrentInstance, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { AtSign, Search, X } from '@lucide/vue'
import { usePrivacyStore } from '~/stores/privacy'
import SavedChatSetsBar from './SavedChatSetsBar.vue'
const props = defineProps({ account: String, modelValue: { type: Array, default: null }, disabled: Boolean })
const emit = defineEmits(['update:modelValue', 'loaded'])
const api = useAiApi()
const { privacyMode } = storeToRefs(usePrivacyStore())
const anchor = ref(null), trigger = ref(null), search = ref(null), open = ref(false)
const SCOPE_PAGE_SIZE = 80
const query = ref(''), all = ref(true), selected = ref([]), items = ref([]), loading = ref(false), error = ref('')
const visibleLimit = ref(SCOPE_PAGE_SIZE)
const popoverStyle = ref({})
const id = `agent-chat-scope-${getCurrentInstance().uid}`
let revision = 0, disposed = false, loadedAccount = ''
const updatePopoverBounds = () => {
  if (!open.value) return
  const host = anchor.value?.closest?.('.agent-composer') || anchor.value
  const rect = host?.getBoundingClientRect?.()
  if (!rect || rect.top <= 0) {
    popoverStyle.value = {}
    return
  }
  const header = anchor.value?.closest?.('.agent-main')?.querySelector?.('.agent-header')
  const headerBottom = header?.getBoundingClientRect?.().bottom || 0
  const topClearance = rect.top - headerBottom >= 240 ? headerBottom + 12 : 12
  const available = Math.floor(rect.top + 3 - topClearance)
  const maxHeight = Math.max(160, Math.min(480, available))
  popoverStyle.value = { maxHeight: `${maxHeight}px` }
}
const filtered = computed(() => {
  const q = query.value.trim().toLocaleLowerCase()
  if (!q) return items.value
  return items.value.filter(item => `${item.name} ${item.username}`.toLocaleLowerCase().includes(q))
})
const visibleFiltered = computed(() => filtered.value.length <= visibleLimit.value ? filtered.value : filtered.value.slice(0, visibleLimit.value))
const selectedSet = computed(() => new Set(selected.value))
const candidates = computed(() => items.value.map(item => ({
  username: item.username,
  name: item.name || item.username,
  displayName: item.name || item.username,
  isGroup: item.username.endsWith('@chatroom'),
  supported: true,
  reason: '',
})))
const savedBarSelected = computed(() => (all.value ? [] : selected.value))
const allChecked = computed(() => all.value || (items.value.length > 0 && items.value.every(item => selectedSet.value.has(item.username))))
const onOptionsScroll = event => {
  const el = event.target
  if (!el || visibleLimit.value >= filtered.value.length) return
  if (el.scrollHeight - el.scrollTop - el.clientHeight < 120) {
    visibleLimit.value += SCOPE_PAGE_SIZE
  }
}
watch(query, () => { visibleLimit.value = SCOPE_PAGE_SIZE })
const label = computed(() => props.modelValue === null ? '所有聊天' : props.modelValue.length === 1 ? items.value.find(item => item.username === props.modelValue[0])?.name || props.modelValue[0] : `${props.modelValue.length} 个聊天`)
const selectAll = checked => { all.value = checked; selected.value = [] }
const selectChat = (username, checked) => {
  if (all.value) { selected.value = items.value.map(item => item.username); all.value = false }
  selected.value = checked ? [...selected.value, username] : selected.value.filter(item => item !== username)
}
const applySavedSet = usernames => {
  const validIds = new Set(items.value.map(item => item.username))
  const confirmed = [...new Set((Array.isArray(usernames) ? usernames : []).filter(u => typeof u === 'string' && validIds.has(u)))]
  if (!confirmed.length) return
  all.value = false
  selected.value = confirmed
}
const close = (focus = false) => { open.value = false; if (focus) trigger.value?.focus() }
const load = async () => {
  const account = props.account, current = ++revision
  loading.value = true; error.value = ''
  try {
    const result = await api.request('/conversations', { query: { account } })
    if (!Array.isArray(result) || result.some(item => typeof item.username !== 'string' || !item.username)) throw new Error('聊天列表返回格式异常')
    if (!disposed && current === revision && account === props.account) { items.value = result; loadedAccount = account; emit('loaded', result) }
  } catch (e) { if (!disposed && current === revision && account === props.account) error.value = `聊天列表加载失败：${e.message}` }
  finally { if (current === revision) loading.value = false }
}
const toggle = async () => {
  if (props.disabled || !props.account) return
  if (open.value) { close(); return }
  all.value = props.modelValue === null; selected.value = [...(props.modelValue || [])]; query.value = ''; visibleLimit.value = SCOPE_PAGE_SIZE; open.value = true
  await nextTick(); updatePopoverBounds(); search.value?.focus()
  if (loadedAccount !== props.account) void load()
}
const apply = () => {
  if (!all.value && !selected.value.length) return
  emit('update:modelValue', all.value ? null : [...selected.value])
  close(true)
}
const outside = event => { if (!anchor.value?.contains(event.target)) close() }
watch(() => props.account, () => { ++revision; loadedAccount = ''; items.value = []; loading.value = false; error.value = ''; close() })
watch(() => props.disabled, value => { if (value) close() })
watch([() => props.account, () => props.modelValue], ([account, scope]) => { if (account && scope?.length && loadedAccount !== account && !loading.value) void load() }, { immediate: true })
onMounted(() => { document.addEventListener('pointerdown', outside); window.addEventListener('resize', updatePopoverBounds) })
onUnmounted(() => { disposed = true; ++revision; document.removeEventListener('pointerdown', outside); window.removeEventListener('resize', updatePopoverBounds) })
</script>

<style scoped>
.agent-panel.is-page-empty .agent-chat-scope-popover {
  max-height: min(360px, 42vh);
}
</style>
