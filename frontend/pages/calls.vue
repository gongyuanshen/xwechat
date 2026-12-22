<template>
  <main class="records-page">
    <div class="records-page__frame">
      <header class="records-masthead">
        <div>
          <h1>通话记录</h1>
          <span class="records-masthead__count">仅显示单聊通话。记录没有明确标注的方向或结果显示为未知。</span>
        </div>
        <select aria-label="资料账号" :value="accounts.selectedAccount" :class="{ 'privacy-blur': privacyMode }"
                :disabled="accounts.loading || suspended" @change="accounts.setSelectedAccount($event.target.value)">
          <option v-for="id in accounts.accounts" :key="id" :value="id">{{ id }}</option>
        </select>
      </header>
      <p v-if="accounts.error" role="alert">
        <span :class="{ 'privacy-blur': privacyMode }">{{ accounts.error }}</span>
        <button @click="accounts.ensureLoaded({ force: true })">重试账号加载</button>
      </p>
      <p v-else-if="suspended">资料已锁定。</p>
      <p v-else-if="!accounts.loaded || accounts.loading">正在加载资料账号…</p>
      <p v-else-if="!account">请选择已导入聊天记录的账号。</p>
      <template v-else>
        <form @submit.prevent="load()">
          <input v-model="filters.q" type="search" aria-label="联系人" placeholder="联系人名称或账号"
                 :class="{ 'privacy-blur': privacyMode }" autocomplete="off">
          <label>从 <input v-model="filters.start" type="date" aria-label="开始日期"></label>
          <label>至 <input v-model="filters.end" type="date" aria-label="结束日期"></label>
          <select v-for="(options, key) in facets" :key="key" v-model="filters[key]" :aria-label="options['']">
            <option v-for="(label, value) in options" :key="value" :value="value">{{ label }}</option>
          </select>
          <button class="apply" type="submit">{{ dirty ? '筛选' : '刷新' }}</button>
        </form>
        <p v-if="error" role="alert">
          <span :class="{ 'privacy-blur': privacyMode }">{{ error }}</span>
          <button v-if="needsIndex" @click="load({ rebuild: true })">更新索引</button>
        </p>
        <p v-if="busy || notice" role="status">{{ busy ? '正在读取通话记录…' : notice }}</p>
        <p v-else-if="dirty && !error" role="status">点击“筛选”或按回车查看结果。</p>
        <template v-if="page">
          <div class="summary" role="status">
            <strong>共 {{ page.summary.total }} 条</strong>
            <span>已接通 {{ page.summary.connected }} 条</span>
            <span>已知时长 {{ page.summary.connected > page.summary.unknownDuration ? duration(page.summary.knownSeconds) : '—' }}</span>
            <span>接通时长未知 {{ page.summary.unknownDuration }} 条</span>
            <span>结果未知 {{ page.summary.unknownResult }} 条</span>
          </div>
          <div ref="scroll" data-search-scroll>
            <p v-if="!page.items.length">没有符合条件的单聊通话。</p>
            <article v-for="item in page.items" :key="item.anchor" :data-search-key="item.anchor" :class="{ returned: returned === item.anchor }">
              <div class="identity">
                <strong>{{ starName(item.conversationName, null, { username: item.username, account }) }}</strong>
                <time>{{ formatMessageFullTime(item.timestamp) }}</time>
              </div>
              <span>{{ facets.media[item.media] }} · {{ facets.direction[item.direction] }}</span>
              <span :class="{ missed: item.result === 'missed' }">{{ facets.result[item.result] }}</span>
              <span>{{ item.result === 'connected' ? duration(item.durationSeconds) : '—' }}</span>
              <button data-search-open @click="locate(item, $event.currentTarget.closest('article'))">查看原消息</button>
            </article>
            <button v-if="page.nextCursor" class="more" :disabled="busy" @click="load({ more: true })">加载更多</button>
          </div>
        </template>
      </template>
    </div>
  </main>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useApplicationAccountsStore } from '~/stores/applicationAccounts'
import { useApi } from '~/composables/useApi'
import { usePrivacyText } from '~/composables/usePrivacyText'
import { restoreSearchPosition, useSearchVisit } from '~/composables/useSearchVisit'
import { formatMessageFullTime } from '~/lib/chat/formatters'
import '~/assets/css/record-pages.css'

const facets = {
  media: { '': '全部类型', audio: '语音', video: '视频', unknown: '类型未知' },
  direction: { '': '全部方向', incoming: '呼入', outgoing: '呼出', unknown: '方向未知' },
  result: { '': '全部结果', connected: '已接通', missed: '未接听', cancelled: '已取消', rejected: '已拒绝', unknown: '结果未知' },
}
const empty = { q: '', start: '', end: '', media: '', direction: '', result: '' }
const filters = ref({ ...empty })
const api = useApi(), accounts = useApplicationAccountsStore()
const { privacyMode, starName } = usePrivacyText()
const { visit, clear, open, suspended } = useSearchVisit()
const account = computed(() => !suspended.value && accounts.loaded && !accounts.loading && !accounts.error
  && accounts.chatAccounts.includes(accounts.selectedAccount) ? accounts.selectedAccount : '')
const revision = computed(() => accounts.revisions[account.value] || 0)
const page = ref(null), scroll = ref(null), returned = ref('')
const error = ref(''), notice = ref(''), needsIndex = ref(false), busy = ref(false), dirty = ref(false)
let pending

function duration(seconds) {
  if (seconds === null) return '时长未知'
  return [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60]
    .map(n => String(n).padStart(2, '0')).join(':')
}

function reset() {
  pending?.abort()
  page.value = null
  error.value = notice.value = returned.value = ''
  busy.value = needsIndex.value = false
}

async function load({ more = false, rebuild = false, trip } = {}) {
  if (!more) reset()
  const { q, start, end, media, direction, result } = filters.value
  if (start && end && start > end) {
    error.value = '开始日期不能晚于结束日期。'
    return
  }
  const id = account.value
  const { signal } = pending = new AbortController()
  busy.value = true
  error.value = ''
  try {
    if (trip) {
      const status = await api.getSnapshotRefreshStatus({ account: id, signal })
      if (signal.aborted || trip !== visit.value) return
      if (status.account !== id || (status.generation ?? 'legacy') !== trip.target.snapshotGeneration) {
        throw new Error('聊天快照已变化，请刷新通话记录。')
      }
      page.value = trip.data.page
      returned.value = trip.key
      busy.value = false
      await nextTick()
      if (!signal.aborted && trip === visit.value) restoreSearchPosition(scroll.value, trip)
      return
    }
    if (rebuild) {
      await api.buildChatSearchIndex({ account: id, rebuild: true, signal })
      if (signal.aborted) return
    }
    const data = await api.listCallHistory({
      account: id, signal, q: q.trim() || undefined, media: media || undefined,
      direction: direction || undefined, result: result || undefined,
      start_time: start ? Date.parse(start + 'T00:00:00') / 1000 : undefined,
      end_time: end ? Date.parse(end + 'T23:59:59') / 1000 : undefined,
      cursor: more ? page.value.nextCursor : undefined,
    })
    if (signal.aborted) return
    if (data.account !== id || (more && data.snapshotGeneration !== page.value.snapshotGeneration)) {
      page.value = null
      throw new Error('账号或快照已变化，请刷新通话记录。')
    }
    if (data.status !== 'success') {
      page.value = null
      if (!data.message) throw new Error('通话记录响应缺少状态说明。')
      needsIndex.value = ['index_stale', 'index_error'].includes(data.status)
      if (data.status === 'index_building') notice.value = data.message
      else error.value = data.message
      return
    }
    if (more) data.items = [...page.value.items, ...data.items]
    page.value = data
    dirty.value = false
  } catch (cause) {
    if (!signal.aborted) error.value = cause.message
  } finally {
    if (trip && trip === visit.value) clear()
    if (!signal.aborted) busy.value = false
  }
}

async function locate(item, row) {
  const id = account.value
  try {
    await open({ props: { account: id, revision: revision.value, embedded: false }, path: '/chat', view: 'calls', row,
      data: { filters: { ...filters.value }, page: page.value },
      target: { kind: 'source', origin: 'search', account: id, username: item.username,
        anchor: item.anchor, snapshotGeneration: page.value.snapshotGeneration } })
  } catch (cause) { if (id === account.value) error.value = cause.message }
}

watch(filters, () => { reset(); dirty.value = true }, { deep: true, flush: 'sync' })
watch([account, revision], ([id, version]) => {
  const saved = visit.value
  const trip = id && saved?.view === 'calls' && saved.account === id && saved.revision === version ? saved : null
  filters.value = { ...(trip ? trip.data.filters : empty) }
  dirty.value = false
  if (id) load({ trip })
}, { immediate: true, flush: 'sync' })
onMounted(() => accounts.ensureLoaded())
onBeforeUnmount(() => pending?.abort())
</script>

<style scoped>
.records-page__frame { max-width:1100px; font-size:14px; }
form, .summary { display:flex; align-items:center; flex-wrap:wrap; gap:10px; padding:14px 18px; border-bottom:1px solid var(--wx-line); }
label { white-space:nowrap; }
input, select, button { background:var(--wx-panel); border:1px solid var(--wx-line-strong); border-radius:6px; padding:6px 10px; color:inherit; }
select { max-width:36%; }
input[type=search] { flex:1; min-width:155px; }
button:hover, article:hover, article.returned { background:var(--wx-active); }
.apply { background:var(--wx-green-dark); border-color:transparent; color:white; }
.apply:hover { background:var(--wx-green); }
p { padding:16px 18px; }
.summary { background:var(--wx-soft); gap:6px 20px; font-size:13px; }
[data-search-scroll] { overflow:auto; flex:1; min-height:0; }
article { display:grid; grid-template-columns:minmax(155px, 2fr) 1.3fr 1fr 1fr auto; gap:12px; align-items:center; padding:12px 18px; border-bottom:1px solid var(--wx-line); content-visibility:auto; contain-intrinsic-size:auto 68px; }
.identity { min-width:0; }
.identity strong, time { display:block; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
time { margin-top:4px; font-size:13px; color:var(--wx-text-muted); }
article, .summary { font-variant-numeric:tabular-nums; }
[role=alert], .missed { color:var(--wx-red); }
.more { display:block; margin:16px auto; }
@media (max-width:850px) {
  article { grid-template-columns:minmax(0, 1fr) auto auto auto; gap:6px; }
  .identity { grid-row:span 2; }
  article span:first-of-type { grid-column:2 / 4; }
  article button { grid-column:4; grid-row:1 / 3; }
}
</style>
