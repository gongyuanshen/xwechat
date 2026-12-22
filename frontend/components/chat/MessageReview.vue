<template>
  <section class="message-review theme-scope" aria-labelledby="review-title">
    <header>
      <h2 id="review-title">消息回顾</h2>
      <button type="button" :disabled="busy || suspended" @click="load()"><RefreshCw :size="15" />刷新</button>
      <button type="button" aria-label="关闭消息回顾" @click="$emit('close')"><X :size="18" /></button>
    </header>
    <div class="review-filters">
      <div role="group" aria-label="回顾内容">
        <button type="button" :aria-pressed="view === 'direct'" @click="view = 'direct'">最后一条来自对方</button>
        <button type="button" :aria-pressed="view === 'mentions'" @click="view = 'mentions'">群里直接 @ 我</button>
      </div>
      <div role="group" aria-label="回顾范围">
        <button type="button" :aria-pressed="days === 1" @click="days = 1">今天</button>
        <button type="button" :aria-pressed="days === 7" @click="days = 7">近 7 天</button>
      </div>
    </div>
    <p class="review-note">仅按本地快照回顾，不代表未读或需要回复。已排除隐藏会话和公众号。</p>
    <div ref="scroll" class="review-list" data-search-scroll>
      <p v-if="page?.coverage.unknown" role="status" class="review-gap">
        {{ page.coverage.examined }} 条中有 {{ page.coverage.unknown }} 条无法确认{{ view === 'mentions' ? '提及对象或收发方向' : '收发方向' }}，未列入结果。
      </p>
      <article v-for="item in page?.items" :key="item.anchor" :data-search-key="item.anchor" :class="{ returned: item.anchor === returned }">
        <button type="button" class="review-open" data-search-open @click="locate(item, $event.currentTarget.parentElement)">
          <span class="review-caption">
            <strong>{{ starName(item.conversation_name, '', { username: item.username, account }) }}</strong>
            <time>{{ formatMessageFullTime(item.timestamp) }}</time>
          </span>
          <span class="review-body" :class="{ 'privacy-blur': shouldBlurContact(item.username, account) }">
            <template v-if="view === 'mentions'">{{ item.sender_name }}：</template>{{ item.is_revoked ? '【已撤回】' : '' }}{{ item.snippet || item.title }}
          </span>
        </button>
        <button type="button" class="review-save" @click="matter = buildLibraryMessageSource(item.username, item)">存为事项</button>
      </article>
      <p v-if="suspended" role="status">资料已锁定，解锁后可继续查看消息回顾。</p>
      <p v-else-if="busy" role="status">正在读取消息…</p>
      <p v-else-if="error" role="alert" :class="{ 'privacy-blur': privacyMode }">{{ error }}</p>
      <p v-else-if="notice" role="status">{{ notice }}</p>
      <p v-else-if="page && !page.items.length">所选范围内没有符合条件的消息。</p>
      <button v-if="needsIndex" type="button" :disabled="busy" @click="load(false, true)">更新索引</button>
      <button v-if="page?.nextCursor" type="button" class="more" :disabled="busy" @click="load(true)">加载更多</button>
    </div>
    <MatterSaveDialog v-if="matter" :account="account" :source="matter" @close="matter = null" @saved="matter = null" />
  </section>
</template>

<script setup>
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { RefreshCw, X } from '@lucide/vue'
import { useApi } from '~/composables/useApi'
import { usePrivacyText } from '~/composables/usePrivacyText'
import { restoreSearchPosition, useSearchVisit } from '~/composables/useSearchVisit'
import { buildLibraryMessageSource } from '~/composables/chat/savedSearchCriteria'
import { formatMessageFullTime } from '~/lib/chat/formatters'
import MatterSaveDialog from './MatterSaveDialog.vue'

const props = defineProps({ account: { type: String, required: true }, revision: Number, generation: String })
defineEmits(['close'])
const api = useApi()
const { privacyMode, shouldBlurContact, starName } = usePrivacyText()
const { open, visit, clear, suspended } = useSearchVisit()
const view = ref('direct'), days = ref(1), page = ref(null), scroll = ref(null)
const busy = ref(false), error = ref(''), notice = ref(''), needsIndex = ref(false)
const matter = ref(null), returned = ref('')
let pending

async function load(more = false, rebuild = false) {
  pending?.abort()
  const controller = pending = new AbortController()
  const { signal } = controller
  const { account } = props
  error.value = notice.value = ''
  needsIndex.value = busy.value = false
  if (!more) {
    page.value = matter.value = null
    returned.value = ''
    if (scroll.value) scroll.value.scrollTop = 0
  }
  if (suspended.value || !account) return
  busy.value = true
  try {
    if (rebuild) {
      await api.buildChatSearchIndex({ account, rebuild: true, signal })
      if (signal.aborted) return
    }
    const data = await api.reviewChatMessages({ account, days: days.value, view: view.value,
      cursor: more ? page.value.nextCursor : undefined, signal })
    if (signal.aborted) return
    if (data.account !== account || data.days !== days.value || data.view !== view.value) {
      throw new Error('回顾结果与当前账号或筛选条件不一致。')
    }
    if (data.status !== 'success') {
      page.value = null
      needsIndex.value = ['index_stale', 'index_error'].includes(data.status)
      if (data.status === 'index_building') notice.value = data.message
      else error.value = data.message
      return
    }
    if (more && data.version !== page.value.version) {
      page.value = null
      throw new Error('资料已更换，请刷新消息回顾。')
    }
    if (more) data.items = [...page.value.items, ...data.items]
    page.value = data
  } catch (cause) {
    if (!signal.aborted) error.value = cause.message
  } finally {
    if (!signal.aborted) busy.value = false
  }
}

async function locate(item, row) {
  const { account, revision } = props
  const target = { kind: 'source', origin: 'search', account, username: item.username, anchor: item.anchor,
    snapshotGeneration: page.value.snapshotGeneration }
  try {
    await open({ props: { account, revision, embedded: true, q: '' }, path: '/chat', row, view: 'review',
      data: { page: page.value, view: view.value, days: days.value }, target })
  } catch (cause) { error.value = cause.message }
}

const saved = visit.value
if (saved?.returning && saved.view === 'review' && saved.account === props.account && saved.revision === props.revision
    && (!props.generation || saved.target.snapshotGeneration === props.generation) && !suspended.value) {
  view.value = saved.data.view
  days.value = saved.data.days
  page.value = saved.data.page
  returned.value = saved.key
}
onMounted(async () => {
  if (!returned.value) {
    if (saved && visit.value === saved) clear()
    return load()
  }
  await nextTick()
  if (saved !== visit.value || !scroll.value) return
  try { restoreSearchPosition(scroll.value, saved) }
  catch (cause) { error.value = cause.message }
  finally { clear() }
})
watch([() => props.account, () => props.revision, view, days, suspended], () => load(), { flush: 'sync' })
// A late first status for the same snapshot must not dismiss an open matter dialog.
watch(() => props.generation, generation => {
  if (generation && generation !== page.value?.snapshotGeneration) load()
}, { flush: 'sync' })
onBeforeUnmount(() => pending?.abort())
</script>

<style scoped>
.message-review { display:flex; flex:1; flex-direction:column; min-width:0; padding:24px clamp(16px,4vw,52px) 0; background:var(--app-surface-bg); color:var(--app-text-primary); font-size:14px; }
header, .review-caption, .review-filters, .review-filters div, article, button { display:flex; align-items:center; gap:8px; }
h2 { margin-right:auto; font-size:22px; font-weight:600; }
button { min-height:34px; border-radius:8px; padding:5px 10px; }
button:hover, .returned { background:var(--app-surface-muted); }
button:focus-visible { outline:2px solid var(--app-accent); outline-offset:-2px; }
button:disabled { opacity:.55; }
.review-filters { margin:20px 0 12px; flex-wrap:wrap; justify-content:space-between; }
.review-filters div { gap:2px; padding:3px; border-radius:10px; background:var(--app-surface-muted); flex-wrap:wrap; }
.review-filters button { font-size:13px; color:var(--app-text-secondary); }
.review-filters [aria-pressed=true] { background:var(--app-surface-bg); box-shadow:0 1px 3px #0001; color:var(--app-text-primary); font-weight:600; }
.review-note, time, .review-list p { font-size:13px; color:var(--app-text-secondary); }
.review-list { flex:1; overflow:auto; margin-top:14px; padding-bottom:24px; }
.review-list p { margin:12px 0; overflow-wrap:anywhere; }
.review-list .review-gap { background:var(--app-surface-muted); padding:10px 14px; border-left:3px solid #d49731; }
.review-list [role=alert] { color:var(--danger-color,#b91c1c); }
article { border-bottom:1px solid var(--app-border); padding:8px 0; flex-wrap:wrap; }
.review-open { flex:1 1 225px; min-width:0; align-items:stretch; flex-direction:column; text-align:left; padding:12px; }
.review-caption { justify-content:space-between; flex-wrap:wrap; }
.review-caption strong, .review-body { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.review-body { color:var(--app-text-secondary); }
.review-save, .more { border:1px solid var(--app-border); font-size:13px; }
.more { margin:16px auto; }
</style>
