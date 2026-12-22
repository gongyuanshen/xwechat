<template>
  <section class="topic-matches" aria-label="主题归档">
    <fieldset :disabled="busy || running || suspended">
      <label>关键词搜索
        <select v-model="chosen" :class="{ 'privacy-blur': privacyMode }">
          <option value="">请选择已保存的搜索</option>
          <option v-for="search in searches" :key="search.id" :value="search.id">{{ search.name }}</option>
        </select>
      </label>
      <div class="actions">
        <button type="button" :disabled="!chosen || chosen === linked" @click="bind(chosen)">{{ linked ? '替换关联' : '关联搜索' }}</button>
        <button v-if="linked" type="button" @click="bind(null)">解除关联</button>
        <button type="button" :disabled="!active || chosen !== linked" @click="check(0, true)">检查新匹配</button>
      </div>
    </fieldset>
    <p v-if="!running && !error && linked && !active" role="alert">原搜索已删除或不再是关键词搜索，请重新选择。</p>
    <p v-else-if="!running && !error && !searches.length">请先在聊天搜索中保存一条关键词搜索。</p>
    <p v-if="active" :class="{ 'privacy-blur': privacyMode }">
      {{ active.query || '仅按消息类型筛选' }} · {{ scope }} ·
      {{ active.relative_days ? '近 ' + active.relative_days + ' 天' : bounds(active.start_time, active.end_time) }}
    </p>
    <p v-if="error" role="alert" :class="{ 'privacy-blur': privacyMode }">{{ error }}</p>
    <p v-if="running" role="status">正在处理…</p>
    <template v-if="page">
      <p v-if="active?.relative_days">本轮范围：{{ bounds(page.start, page.end) }}</p>
      <p v-if="!page.complete" role="alert">本页索引覆盖不完整，有来源未能核对，请刷新消息索引后再检查。</p>
      <p v-else-if="!page.scanned && !page.offset && !page.has_more" role="status">此范围没有匹配的消息。</p>
      <p v-else role="status">本页匹配 {{ page.scanned }} 条 · 未归档 {{ fresh.length }} · 原文变化 {{ changed.length }}</p>
      <fieldset :disabled="busy || running || suspended || chosen !== linked">
        <template v-for="group in groups" :key="group.title">
          <div v-if="group.items.length" class="group">
            <h4>{{ group.title }}</h4>
            <div v-for="row in group.items" :key="row.signature" class="match">
              <label>
                <input v-model="selected" type="checkbox" :value="row.signature">
                <span :class="{ 'privacy-blur': privacyMode }">
                  <small>{{ rowLabel(row) }} · {{ date(row.source.create_time) }}</small>
                  <span>{{ row.source.text }}</span>
                </span>
              </label>
              <button type="button" @click="$emit('locate', row.source)">原消息</button>
            </div>
          </div>
        </template>
        <div class="actions">
          <button v-if="page.candidates.length" type="button" :disabled="!selected.length" @click="check(page.offset, false, true)">归档所选原文（{{ selected.length }}）</button>
          <button v-if="page.offset" type="button" :disabled="!!selected.length" @click="check(page.offset - size)">上一页</button>
          <button v-if="page.has_more" type="button" :disabled="!!selected.length" @click="check(page.offset + size)">下一页</button>
        </div>
      </fieldset>
      <p>只新增所选原文，不替换旧资料，也不会自动保存专题版本。</p>
    </template>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useLibraryApi } from '~/composables/useLibraryApi'
import { useDesktopSuspended } from '~/composables/useDesktopSuspended'

const props = defineProps({ account: String, folderId: String, searchId: String, privacyMode: Boolean, busy: Boolean })
const emit = defineEmits(['locate', 'busy', 'changed'])
const api = useLibraryApi()
const suspended = useDesktopSuspended()
const size = 20
const linked = ref(null), chosen = ref(''), searches = ref([]), selected = ref([])
const page = ref(null), error = ref(''), running = ref(false)
const activeSearch = computed(() => searches.value.find(search => search.id === linked.value) || null)
const active = computed(() => activeSearch.value?.criteria)
const scope = computed(() => {
  if (!active.value) return ''
  if (active.value.scope === 'conversation') {
    return String(
      activeSearch.value?.conversation_name
      || activeSearch.value?.conversationName
      || page.value?.conversation_name
      || active.value.username
      || '',
    ).trim()
  }
  return ({ group: '群聊', single: '私聊', '': '全部会话' })[active.value.session_type]
})
const rowLabel = row => {
  const conv = String(
    row?.conversation_name
    || row?.conversationName
    || row?.source?.conversation_name
    || row?.source?.conversationName
    || row?.source?.username
    || '',
  ).trim()
  const sender = String(
    row?.sender_name
    || row?.senderName
    || row?.source?.sender_name
    || row?.source?.senderName
    || '',
  ).trim()
  const isGroup = String(row?.source?.username || '').endsWith('@chatroom')
  if (isGroup && sender && sender !== conv) return `${conv} · ${sender}`
  return conv
}
const date = time => time == null ? '不限' : new Date(time * 1000).toLocaleString()
const bounds = (start, end) => date(start) + ' 至 ' + date(end)
const fresh = computed(() => page.value.candidates.filter(row => !row.changed))
const changed = computed(() => page.value.candidates.filter(row => row.changed))
const groups = computed(() => [{ title: '尚未归档', items: fresh.value }, { title: '原文已变化', items: changed.value }])
let controller

function reset() {
  page.value = null
  selected.value = []
  error.value = ''
}
async function perform(action) {
  if (suspended.value || running.value) return
  const { signal } = controller = new AbortController()
  running.value = true
  emit('busy', true)
  error.value = ''
  try {
    await action(signal)
  } catch (e) {
    if (signal.aborted) return
    reset()
    error.value = e.statusCode === 404 ? '搜索或消息来源已删除，请重新选择或检查。' :
      (typeof e.data?.detail === 'string' ? e.data.detail : e.data?.detail?.message || e.message)
  } finally {
    if (!signal.aborted) {
      running.value = false
      emit('busy', false)
    }
  }
}
function stop() {
  controller?.abort()
  reset()
  running.value = false
  emit('busy', false)
}
watch([() => props.account, () => props.folderId, suspended], () => {
  stop()
  linked.value = props.searchId
  chosen.value = props.searchId || ''
  searches.value = []
  perform(async signal => {
    const list = await api.listSearches(props.account)
    if (!signal.aborted) searches.value = list.filter(item => item.criteria.retrieval_mode === 'keyword')
  })
}, { immediate: true, flush: 'sync' })
watch(() => props.searchId, value => {
  if (value === linked.value) return
  stop()
  linked.value = value
  chosen.value = value || ''
})
onBeforeUnmount(stop)
function bind(id) {
  return perform(async signal => {
    const folder = await api.bindTopicSearch(props.account, props.folderId, id, signal)
    if (signal.aborted) return
    if (folder.id !== props.folderId || folder.account !== props.account || folder.search_id !== id) throw new Error('资料夹关联回执不一致。')
    reset()
    linked.value = id
    chosen.value = id || ''
    emit('changed')
  })
}
function check(offset, restart = false, save = false) {
  return perform(async signal => {
    const query = { search_id: linked.value, offset, limit: size }
    if (!restart) Object.assign(query, { token: page.value.token, as_of: page.value.as_of })
    if (save) query.selected = [...selected.value]
    const result = await api.checkTopic(props.account, props.folderId, query, signal)
    if (signal.aborted) return
    if (result.account !== props.account || result.folder_id !== props.folderId || result.search_id !== linked.value ||
        result.offset !== offset || !Array.isArray(result.candidates) || (!restart && query.token !== result.token)) {
      throw new Error('检查结果与当前专题不符。')
    }
    selected.value = []
    page.value = result
    if (save) emit('changed')
  })
}
</script>

<style scoped>
.topic-matches { border: 1px solid var(--app-border); background: var(--app-surface-bg); padding: 12px; margin: 10px 0; border-radius: 12px; font-size: 13px; }
fieldset { display: grid; gap: 8px; min-width: 0; }
.actions, label, .match { display: flex; gap: 8px; align-items: center; }
.actions { flex-wrap: wrap; }
select, button { border: 1px solid var(--app-border); border-radius: 7px; padding: 6px 9px; background: var(--app-surface-bg); }
button { white-space: nowrap; }
select, label { flex: 1; min-width: 0; }
button:disabled { opacity: .5; }
p, small { margin: 6px 0; color: var(--app-text-secondary); }
[role=alert] { color: var(--wx-red); }
.match { border-top: 1px solid var(--app-border); padding: 8px 0; }
.match span { min-width: 0; overflow-wrap: anywhere; }
.match small { display: block; }
.match span span { display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; }
input { accent-color: var(--chat-accent); }
</style>
