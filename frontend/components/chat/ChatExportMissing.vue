<template>
  <div v-if="available" class="missing-media">
    <button type="button" :aria-expanded="expanded" @click="expanded = !expanded">
      {{ expanded ? '收起缺件' : '查看缺件' }}<span v-if="!writeFailure">（{{ job.missingDetailCount }} 条引用）</span>
    </button>
    <section v-if="expanded" aria-label="导出缺件">
      <label>失败原因
        <select v-model="reason" :disabled="busy" @change="load(0)">
          <option v-for="(text, key) in reasons" :key="key" :value="key">{{ text }}{{ counts ? ' · ' + counts[key] : '' }}</option>
        </select>
      </label>
      <p v-if="error" role="alert">{{ error }}</p>
      <p v-if="!busy && counts && !items.length">此分类没有缺件记录。</p>
      <ul ref="listEl" data-search-scroll>
        <li v-for="row in items" :key="row.index" :data-search-key="String(row.index)" :class="{ returned: String(row.index) === returned }">
          <strong>{{ reasons[row.category] }} · {{ types[row.kind] || row.kind }}</strong>
          <p>{{ conversationLabel(row) }} · {{ row.createTime ? new Date(row.createTime * 1000).toLocaleString() : '原记录无时间' }}<template v-if="row.messageSeq != null"> · 消息 #{{ row.messageSeq }}</template><template v-if="row.mediaRefSeq != null"> · 引用 #{{ row.mediaRefSeq }}</template></p>
          <p>{{ stages[row.stage] || row.stage }} · {{ row.reasonCode }}
            <span v-if="row.reasonCode === 'BROWSER_WRITE_FAILED'">{{ writeFailure.code }} {{ writeFailure.message }}</span>
            <span v-else>{{ row.errorCode }} {{ row.errorText }}</span>
          </p>
          <button type="button" data-search-open :disabled="busy" @click="locate(row, $event.currentTarget.closest('li'))">原消息</button>
        </li>
      </ul>
      <div v-if="counts && counts[reason] > 30">
        <button type="button" :disabled="busy || offset === 0" @click="load(offset - 30)">上一页</button>
        {{ offset + 1 }}–{{ offset + items.length }} / {{ counts[reason] }}
        <button type="button" :disabled="busy || offset + items.length >= counts[reason]" @click="load(offset + 30)">下一页</button>
      </div>
    </section>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useDesktopSuspended } from '~/composables/useDesktopSuspended'
import { useApi } from '~/composables/useApi'
import { restoreSearchPosition, useSearchVisit } from '~/composables/useSearchVisit'

const props = defineProps({
  account: String,
  job: Object,
  writeFailure: Object,
  returnSource: { type: String, default: 'jobs' },
  conversationNames: { type: Object, default: () => ({}) },
})
const emit = defineEmits(['locate'])
const reasons = { all: '全部', missing: '本地缺失', read: '读取失败', write: '写出失败', other: '其他错误' }
const types = { image: '图片', voice: '语音', video: '视频', video_thumb: '视频封面', file: '文件', emoji: '表情' }
const stages = { resolve: '定位', read: '读取', write: '写出' }
const api = useApi()
const { visit, open: openSearchVisit, clear: clearSearchVisit } = useSearchVisit()
const route = typeof useRoute === 'function' ? useRoute() : { path: '/chat' }
const suspended = useDesktopSuspended()
const available = computed(() => !suspended.value && props.account === props.job.account &&
  !props.job.options?.privacyMode && ['done', 'error', 'awaiting_save'].includes(props.job.status))
const expanded = ref(false), busy = ref(false), error = ref('')
const reason = ref('all'), offset = ref(0), counts = ref(null), items = ref([])
const listEl = ref(null), returned = ref('')
let request
let restoringState = false
const conversationLabel = row => {
  const name = String(row.conversationName || props.conversationNames?.[row.conversation] || '').trim()
  return name || row.conversation
}
async function query(params, consume) {
  if (!available.value || busy.value) return
  busy.value = true
  error.value = ''
  const { signal } = request = new AbortController()
  try {
    const result = await api.chatExportMissing(props.job.exportId, {
      account: props.account, writeFileId: props.writeFailure?.fileId, signal, ...params
    })
    if (signal.aborted) return
    if (result.account !== props.account) throw new Error('导出账号已变化。')
    await consume(result)
  } catch (e) {
    if (!signal.aborted) error.value = typeof e.data?.detail === 'string' ? e.data.detail : e.message
  } finally {
    if (!signal.aborted) busy.value = false
  }
}
function load(start) {
  items.value = []
  counts.value = null
  returned.value = ''
  return query({ reason: reason.value, offset: start }, result => {
    if (result.exportId !== props.job.exportId || !Array.isArray(result.items) || !result.counts) throw new Error('缺件回执与任务不符。')
    items.value = result.items
    counts.value = result.counts
    offset.value = start
  })
}
function locate(row, rowEl) {
  return query({ index: row.index }, async source => {
    if (!source.anchor || source.username !== row.conversation) throw new Error('原消息来源已变化。')
    const returnPath = typeof route?.path === 'string' && route.path ? route.path : '/chat'
    const embedded = props.returnSource === 'dialog' && returnPath.startsWith('/chat')
    await openSearchVisit({
      props: { account: props.account, embedded },
      view: 'export-missing',
      path: '/chat',
      row: rowEl,
      data: {
        exportId: props.job.exportId,
        reason: reason.value,
        offset: offset.value,
        items: items.value.slice(),
        counts: counts.value ? { ...counts.value } : null,
        writeFailure: props.writeFailure || null,
        source: props.returnSource,
        returnPath,
        scrollTop: listEl.value?.scrollTop ?? 0,
        key: String(row.index),
      },
      target: { ...source, kind: 'source', origin: 'export-missing' },
    })
    emit('locate')
  })
}

function matchesReturnTrip(trip) {
  return Boolean(
    trip?.returning && trip.view === 'export-missing' && trip.account === props.account
    && trip.data?.exportId === props.job.exportId && available.value
  )
}

async function restoreTripPosition(trip) {
  await nextTick()
  if (visit.value !== trip || !listEl.value) return
  try {
    if (trip.data?.scrollTop) listEl.value.scrollTop = trip.data.scrollTop
    if (trip.key) restoreSearchPosition(listEl.value, trip)
  } catch (cause) {
    if (trip.data?.scrollTop) listEl.value.scrollTop = trip.data.scrollTop
    error.value = cause.message
  } finally {
    if (visit.value === trip) clearSearchVisit()
  }
}

function applyReturnTrip(trip) {
  restoringState = true
  try {
    expanded.value = true
    reason.value = trip.data.reason || 'all'
    offset.value = trip.data.offset || 0
    items.value = Array.isArray(trip.data.items) ? trip.data.items.slice() : []
    counts.value = trip.data.counts ? { ...trip.data.counts } : null
    returned.value = trip.key || ''
    error.value = ''
  } finally {
    restoringState = false
  }
}

const initialTrip = matchesReturnTrip(visit.value) ? visit.value : null
if (initialTrip) applyReturnTrip(initialTrip)
onMounted(() => {
  if (initialTrip) void restoreTripPosition(initialTrip)
})
watch(() => visit.value?.returning, returning => {
  if (!returning || !matchesReturnTrip(visit.value)) return
  const trip = visit.value
  applyReturnTrip(trip)
  void restoreTripPosition(trip)
})

watch([() => props.account, () => props.job.exportId, available, () => props.writeFailure, expanded], () => {
  if (restoringState) return
  request?.abort()
  busy.value = false
  error.value = ''
  reason.value = 'all'
  offset.value = 0
  items.value = []
  counts.value = null
  returned.value = ''
  if (!available.value) expanded.value = false
  if (expanded.value) load(0)
}, { flush: 'sync' })
onBeforeUnmount(() => request?.abort())
</script>

<style scoped>
.missing-media { font-size: 13px; margin-top: 8px; min-width: 0; }
section, li { padding: 10px 0; }
ul { max-height: 280px; overflow-y: auto; margin: 8px 0; }
li { border-top: 1px solid var(--app-border); overflow-wrap: anywhere; }
li.returned { background: var(--app-surface-muted); }
p { font-size: 12px; color: var(--app-text-secondary); margin: 3px 0; }
[role=alert] { color: var(--wx-red); }
select { border: 1px solid var(--app-border); margin-left: 6px; padding: 4px; border-radius: 5px; background: var(--app-surface-bg); }
button { font-weight: 600; color: var(--chat-accent); padding: 3px 5px; }
button:disabled { opacity: .55; }
</style>
