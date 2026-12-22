<template>
  <dialog ref="dialog" aria-label="与我有关" class="sns-interactions"
    @keydown.stop @cancel.prevent="emit('close')">
    <header>
      <div class="flex items-center justify-between">
        <h2 class="text-base font-semibold">与我有关</h2>
        <button type="button" aria-label="关闭" class="close" @click="emit('close')">×</button>
      </div>
      <div class="filters" role="group" aria-label="互动类型">
        <button v-for="(label, key) in filters" :key="key" type="button"
          :aria-pressed="kind === key" @click="kind = key">{{ label }}</button>
      </div>
      <p class="secondary">仅显示明确发给我的点赞、评论、回复和提及。</p>
    </header>
    <div ref="list" class="events" :aria-busy="busy" data-search-scroll>
      <p v-if="incomplete" role="status" class="notice">互动来源不完整：{{ incomplete }} 条记录的标识、时间、对象或类型无法核实，未展示。</p>
      <article v-for="row in rows" :key="row.id" :data-sns-event-id="row.id" :data-search-key="row.id" :class="{ returned: row.id === returned }">
        <div class="flex flex-wrap items-center gap-2">
          <strong class="break-all" :class="{ 'privacy-blur': privacyMode }">{{ row.actorName || row.actor }}</strong>
          <span class="badge">{{ filters[row.kind] }}</span>
          <span v-if="row.postRetainedOnly" class="retained-badge" data-sns-interaction-retained-badge>本地留存 · 当前快照不可见</span>
        </div>
        <p v-if="row.kind === 'comment'" class="comment" :class="{ 'privacy-blur': privacyMode }">{{ row.content || '本地记录无评论正文' }}</p>
        <div class="secondary flex flex-wrap items-center justify-between gap-2">
          <time :class="{ 'privacy-blur': privacyMode }">{{ new Date(row.createTime * 1000).toLocaleString('zh-CN', { hour12: false }) }}</time>
          <button v-if="row.postState === 'available'" type="button" class="action" data-search-open
            @click="locate(row, $event.currentTarget.closest('article'))">查看原动态</button>
          <span v-else>{{ postStates[row.postState] }}</span>
        </div>
      </article>
      <div v-if="error" role="alert" class="notice">
        <p>{{ error }}</p>
        <button type="button" class="action mt-2" @click="load(true)">重新读取</button>
      </div>
      <p v-else-if="busy" role="status" class="state">正在读取互动…</p>
      <p v-else-if="!rows.length && !incomplete" role="status" class="state">没有匹配的互动</p>
      <button v-else-if="cursor" type="button" class="state action w-full" @click="load(false)">加载更多</button>
    </div>
  </dialog>
</template>

<script setup>
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { restoreSearchPosition } from '~/composables/useSearchVisit'

const props = defineProps({ account: String, version: String, privacyMode: Boolean, restore: Object })
const emit = defineEmits(['close', 'locate', 'restored'])
const filters = { all: '全部', like: '点赞', comment: '评论', mention: '提及' }
const postStates = { missing: '原动态不在本地缓存', unavailable: '缺少原动态缓存来源', unreadable: '原动态无法读取' }
const api = useApi()
const dialog = ref(null), list = ref(null)
const kind = ref('all'), resultVersion = ref(''), cursor = ref(null)
const rows = ref([]), incomplete = ref(0), error = ref(''), busy = ref(false), returned = ref('')
let request

const restoredTrip = props.restore?.returning && props.restore.view === 'sns-interactions'
  && props.restore.account === props.account && props.restore.data?.interactions
  ? props.restore
  : null
const restoredState = restoredTrip?.data?.interactions || null
const canReuseRestored = Boolean(
  restoredState && (!props.version || !restoredState.resultVersion || restoredState.resultVersion === props.version)
)
if (restoredState?.kind && Object.hasOwn(filters, restoredState.kind)) {
  kind.value = restoredState.kind
}
if (canReuseRestored) {
  rows.value = Array.isArray(restoredState.rows) ? restoredState.rows.slice() : []
  incomplete.value = restoredState.incomplete || 0
  cursor.value = restoredState.cursor ?? null
  resultVersion.value = restoredState.resultVersion || ''
  returned.value = restoredState.eventId || ''
}

function locate(row, rowEl) {
  emit('locate', {
    account: props.account,
    id: row.postId,
    version: resultVersion.value,
    rowEl,
    interactionState: {
      kind: kind.value,
      rows: rows.value.slice(),
      incomplete: incomplete.value,
      cursor: cursor.value,
      resultVersion: resultVersion.value,
      scrollTop: list.value?.scrollTop ?? 0,
      eventId: row.id,
    },
  })
}

function clear() {
  rows.value = []
  incomplete.value = 0
  resultVersion.value = ''
  cursor.value = null
  returned.value = ''
  if (list.value) list.value.scrollTop = 0
}

async function load(reset) {
  request?.abort()
  request = new AbortController()
  const { signal } = request
  if (reset) clear()
  const { account } = props
  const version = resultVersion.value || props.version
  error.value = ''
  busy.value = true
  try {
    const response = await api.listSnsInteractions({
      account, kind: kind.value, limit: 20, signal,
      ...(version ? { snapshot_version: version } : {}),
      ...(cursor.value ? { cursor: cursor.value } : {}),
    })
    if (signal.aborted) return
    if (response.account !== account || !response.snapshotVersion || (version && response.snapshotVersion !== version)
      || response.kind !== kind.value || !Array.isArray(response.items) || !Number.isInteger(response.incomplete)
      || (response.nextCursor !== null && typeof response.nextCursor !== 'string')) {
      throw new Error('互动记录与当前账号、快照或筛选不一致，请刷新。')
    }
    resultVersion.value = response.snapshotVersion
    rows.value.push(...response.items)
    incomplete.value = response.incomplete
    cursor.value = response.nextCursor
  } catch (cause) {
    if (signal.aborted) return
    clear()
    error.value = typeof cause.data?.detail === 'string' ? cause.data.detail : cause.message
  } finally {
    if (!signal.aborted) busy.value = false
  }
}

onMounted(async () => {
  dialog.value.showModal()
  if (canReuseRestored) {
    await nextTick()
    if (list.value) {
      if (restoredState.scrollTop) list.value.scrollTop = restoredState.scrollTop
      try {
        if (restoredTrip.key) restoreSearchPosition(list.value, restoredTrip)
      } catch (cause) {
        if (restoredState.scrollTop) list.value.scrollTop = restoredState.scrollTop
        error.value = cause.message
      }
    }
    emit('restored', restoredTrip)
    return
  }
  if (restoredTrip) emit('restored', restoredTrip)
  load(true)
})
watch([() => props.account, () => props.version, kind], () => load(true))
onBeforeUnmount(() => {
  request?.abort()
  dialog.value.close()
})
</script>

<style scoped>
.sns-interactions {
  margin: auto;
  padding: 0;
  width: min(520px, 92vw);
  max-height: min(700px, 84vh);
  border: 1px solid var(--app-border);
  border-radius: 14px;
  color: var(--app-text-primary);
  background: var(--app-surface-bg);
  box-shadow: 0 14px 52px #0002;
  font-size: 14px;
}
.sns-interactions[open] { display: flex; flex-direction: column; }
.sns-interactions::backdrop { background: rgb(0 0 0 / 32%); }
header { padding: 16px 22px; border-bottom: 1px solid var(--app-border); }
.close { font-size: 22px; line-height: 1; width: 28px; height: 28px; }
.filters { display: flex; gap: 4px; margin-top: 12px; }
.filters button { flex: 1; padding: 5px; border-radius: 6px; }
.filters [aria-pressed=true], .badge { background: rgba(7,193,96,.11); color: var(--app-accent); font-weight: 600; }
.events { overflow-y: auto; overscroll-behavior: contain; padding: 0 22px; }
article { padding: 14px 0; }
article.returned { background: var(--app-surface-muted); }
article + article { border-top: 1px solid var(--app-border); }
.badge { flex: none; font-size: 12px; border-radius: 4px; padding: 1px 6px; }
.retained-badge { flex: none; font-size: 11px; font-weight: 600; border-radius: 4px; padding: 1px 6px; background: #fef3c7; color: #92400e; border: 1px solid #fcd34d; }
.comment { margin-top: 6px; white-space: pre-wrap; overflow-wrap: anywhere; }
.secondary { color: var(--app-text-secondary); font-size: 12px; margin-top: 9px; }
.action { color: var(--app-accent); font-weight: 500; }
.action:hover { text-decoration: underline; }
.state { padding: 24px 0; text-align: center; }
.notice { margin: 16px 0; overflow-wrap: anywhere; color: var(--app-danger-text, #b42318); }
</style>
