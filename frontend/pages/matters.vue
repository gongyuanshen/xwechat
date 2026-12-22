<template>
  <main class="matters-page theme-scope">
    <header><div><h1>事项状态面板</h1><p>从聊天原文保存事项，确认期限，持续记录进展。</p><label class="matter-account">应用资料账号<select v-model="selectedAccount" aria-label="应用资料账号" :disabled="suspended || busy || accounts.loading" :class="{ 'privacy-blur': privacyMode }"><option v-if="!accounts.accounts.length" value="">暂无资料账号</option><option v-for="name in accounts.accounts" :key="name" :value="name">{{ name }}</option></select></label></div>
      <div class="flex gap-2">
        <button v-if="selectedAccount && !suspended" :disabled="busy || adjusting" :aria-pressed="calendar"
          @click="calendar = !calendar">{{ calendar ? '返回事项' : '月历' }}</button>
        <button :disabled="suspended || loading || busy || accounts.loading" @click="refresh">刷新</button>
      </div>
    </header>
    <p v-if="suspended" class="page-notice" role="status">桌面已锁定或服务正在切换，事项读取已暂停。</p>
    <p v-if="interrupted" class="matter-error" role="alert">上次更改的结果未确认，请刷新并核对事项记录。</p>
    <p v-if="accounts.error || error" class="matter-error" :class="{ 'privacy-blur': privacyMode }" role="alert">{{ accounts.error || error }}</p>
    <p v-if="!selectedAccount" class="page-notice">暂无应用资料账号。可以导入微信账号，或在设置的“备份应用资料”中恢复。</p>
    <p v-else-if="!canOpenChat" class="page-notice">已恢复的事项可查看和更新状态；打开原消息或依据原文确认期限前，请导入对应账号的聊天数据。</p>
    <MatterCalendar v-if="calendar && selectedAccount && !suspended" :key="selectedAccount"
      :account="selectedAccount" :revision="calendarRevision" :privacy-mode="privacyMode" @open="openCalendarItem" />
    <template v-else-if="selectedAccount && !suspended">
      <nav class="matter-filters" aria-label="事项状态筛选"><button v-for="filter in filters" :key="filter.value" :aria-pressed="status === filter.value" :class="{ active: status === filter.value }" @click="status = filter.value">{{ filter.label }} <span>{{ count(filter.value) }}</span></button><input v-model="query" type="search" aria-label="搜索事项标题" placeholder="搜索事项标题" :class="{ 'privacy-blur': privacyMode }" /></nav>
      <p v-if="loading" class="page-notice" role="status">正在加载事项…</p>
      <div v-else class="matters-layout" :class="{ 'has-detail': selected }">
        <section class="matter-list" aria-label="事项列表" @scroll.passive="onMatterListScroll">
          <p v-if="!filtered.length" class="empty">{{ items.length ? '没有符合筛选条件的事项。' : '还没有保存事项。可在聊天原消息菜单选择“保存事项 / 更新期限”，或在 AI 总结的待办旁选择“保存事项”。' }}</p>
          <button v-for="item in visibleFiltered" :key="item.id" class="matter-row" :class="{ active: selected?.id === item.id }" @click="selectedId = item.id">
            <span class="matter-state" :class="item.status">{{ labels[item.status] }}</span><strong :class="{ 'privacy-blur': privacyMode }">{{ item.title }}</strong><small :class="{ overdue: isOverdue(item) }">{{ dueText(item) }}</small>
          </button>
          <button v-if="filtered.length > visibleLimit" type="button" class="matter-load-more" @click="visibleLimit += MATTERS_PAGE_SIZE">显示更多事项（剩余 {{ filtered.length - visibleLimit }} 条）</button>
        </section>
        <section v-if="selected" class="matter-detail" aria-label="事项详情">
          <button class="detail-back" @click="selectedId = ''">返回事项列表</button>
          <p class="matter-state" :class="selected.status">{{ labels[selected.status] }}</p><h2 :class="{ 'privacy-blur': privacyMode }">{{ selected.title }}</h2>
          <p :class="{ overdue: isOverdue(selected) }">{{ dueText(selected) }}</p>
          <div class="matter-actions"><button v-for="option in states" :key="option.value" :disabled="busy || selected.status === option.value" @click="update({ status: option.value })">{{ option.action }}</button></div>
          <label class="reminder"><input type="checkbox" :checked="selected.reminder_enabled" :disabled="busy || selected.status === 'done' || selected.due_at === null" @change="update({ reminder_enabled: $event.target.checked })" />到期提醒（提前 15 分钟 + 准点 Windows 通知）</label>
          <p class="muted">{{ reminderStatusText(selected) }}</p>
          <ul
            v-if="selected.status !== 'done' && selected.due_at !== null && selected.reminder_enabled"
            class="reminder-milestones"
            data-testid="matter-reminder-milestones"
          >
            <li data-testid="matter-reminder-before-15m">
              <span>提前 15 分钟</span>
              <time>{{ formatDate(advanceAt(selected)) }}</time>
              <em :class="{ passed: advanceAt(selected) * 1000 <= clock || selected.advance_notified_revision === selected.reminder_revision }">
                {{ advanceReminderStatus(selected) }}
              </em>
            </li>
            <li data-testid="matter-reminder-on-time">
              <span>准点到期</span>
              <time>{{ formatDate(selected.due_at) }}</time>
              <em :class="{ passed: selected.due_at * 1000 <= clock || selected.notified_revision === selected.reminder_revision }">
                {{ selected.notified_revision === selected.reminder_revision ? '已入队' : selected.due_at * 1000 <= clock ? '已到达' : '待提醒' }}
              </em>
            </li>
          </ul>
          <p v-if="selected.status !== 'done' && selected.due_at !== null && selected.reminder_enabled && !hasWindowsNotifications" class="muted" data-testid="matter-reminder-browser-note">
            提前 15 分钟与准点的 Windows 系统通知需在 xwechat Windows 桌面端接收。
          </p>
          <h3>{{ sourceHeading(selected.source) }}</h3><p class="muted">{{ formatDate(selected.source.create_time) }} · <span :class="{ 'privacy-blur': privacyMode }">{{ selected.source.sender }}</span></p>
          <p v-if="sourceProvenanceLine(selected.source)" class="muted" :class="{ 'privacy-blur': privacyMode }" data-testid="matter-source-provenance">{{ sourceProvenanceLine(selected.source) }}</p>
          <p v-if="isSafeHttpUrl(selected.source.url)" class="muted" :class="{ 'privacy-blur': privacyMode }">链接：<a :href="selected.source.url" target="_blank" rel="noopener noreferrer">{{ selected.source.url }}</a></p>
          <blockquote :class="{ 'privacy-blur': privacyMode }">{{ selected.source.text }}</blockquote>
          <div class="matter-actions"><button v-if="isFavoriteSource(selected.source) && selected.source.local_id && selected.source.server_id" type="button" @click="openFavorite(selected.source)">查看原收藏</button><button v-if="chatLocateTarget(selected.source)" type="button" @click="locate(chatLocateTarget(selected.source))">打开原消息</button><button v-if="selected.status !== 'done'" :disabled="busy || !canOpenChat" @click="adjusting = true">依据此原文确认期限</button></div>
          <p class="muted">收到后续改期消息时，在该消息菜单选择“保存事项 / 更新期限”，再选“作为已有事项的改期依据”，核对原文并确认新期限。</p>
          <h3>变更记录</h3><ol class="history"><li v-for="(entry, index) in [...selected.history].reverse()" :key="selected.history.length - index"><time>{{ formatDate(entry.at) }}</time><p>{{ historyText(entry) }}</p><template v-if="entry.kind === 'rescheduled'"><blockquote :class="{ 'privacy-blur': privacyMode }">{{ entry.source.text }}</blockquote><button v-if="chatLocateTarget(entry.source)" type="button" @click="locate(chatLocateTarget(entry.source))">查看改期原消息</button><button v-else-if="isFavoriteSource(entry.source) && entry.source.local_id && entry.source.server_id" type="button" @click="openFavorite(entry.source)">查看改期原收藏</button></template></li></ol>
        </section>
        <section v-else class="detail-empty">选择一条事项，查看原文与变更记录。</section>
      </div>
    </template>
    <MatterSaveDialog v-if="adjusting && selected" :account="selectedAccount" :source="selected.source" :matter-id="selected.id" @close="adjusting = false" @saved="showSavedMatter" />
  </main>
</template>

<script>
const MATTERS_PAGE_SIZE = 80
const MATTERS_DATE_FORMATTER = new Intl.DateTimeFormat(undefined, {
  year: 'numeric',
  month: 'numeric',
  day: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
})
const formatDateCache = new Map()
</script>

<script setup>
import { computed, onMounted, onUnmounted, ref, shallowRef, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { isNavigationFailure } from 'vue-router'
import { useApplicationAccountsStore } from '~/stores/applicationAccounts'
import { usePrivacyStore } from '~/stores/privacy'
import { useMattersApi } from '~/composables/useMattersApi'
import { useDesktopSuspended } from '~/composables/useDesktopSuspended'
import { useSearchVisit } from '~/composables/useSearchVisit'
import { useVisibilityPolling } from '~/composables/useVisibilityPolling'
import { defineNamedAsyncComponent } from '~/utils/asyncComponent'
import MatterCalendar from '~/components/MatterCalendar.vue'

const MatterSaveDialog = defineNamedAsyncComponent('MatterSaveDialog', () => import('~/components/chat/MatterSaveDialog.vue'))
useHead({ title: '事项状态面板 - xwechat' })
const accounts = useApplicationAccountsStore(), { selectedAccount, revisions } = storeToRefs(accounts), { privacyMode } = storeToRefs(usePrivacyStore()), api = useMattersApi()
const canOpenChat = computed(() => accounts.chatAccounts.includes(selectedAccount.value))
const suspended = useDesktopSuspended(), interrupted = ref(false)
const { open: openSearchVisit } = useSearchVisit()
const navigation = useState('ai-navigation-target', () => null)
const isSafeHttpUrl = value => /^https?:\/\//i.test(String(value || '').trim())
const isFavoriteSource = source => Boolean(source && (source.source_kind === 'favorite' || String(source.anchor || '').toLowerCase().startsWith('favorite:')))
const isBizSource = source => Boolean(source && (source.source_kind === 'biz' || String(source.anchor || '').toLowerCase().startsWith('biz:')))
const sourceHeading = source => isFavoriteSource(source) ? '原收藏' : isBizSource(source) ? '原公众号内容' : '原消息'
const sourceProvenanceLine = source => {
  if (isFavoriteSource(source)) return `微信收藏 · ${source.type_label || '收藏'} · 编号 ${source.favorite_id || source.anchor}`
  if (isBizSource(source)) return `公众号 / 服务号 · ${source.biz_name || source.sender || source.username}`
  return ''
}
const chatLocateTarget = source => {
  if (!source || typeof source !== 'object') return null
  if (isFavoriteSource(source) || isBizSource(source)) {
    const oc = source.original_chat
    return oc && typeof oc === 'object' && oc.username && oc.anchor ? { username: oc.username, anchor: oc.anchor } : null
  }
  return source.username && source.anchor ? source : null
}
const items = shallowRef([]), selectedId = ref(''), status = ref('active'), query = ref(''), loading = ref(false), busy = ref(false), error = ref(''), adjusting = ref(false)
const calendar = ref(false), calendarRevision = ref(0)
const clock = ref(Date.now())
const hasWindowsNotifications = ref(false)
const reminderStatusText = (item) => {
  if (item.status === 'done') return '此事项已完成，后续提醒已停止。'
  if (item.due_at === null) return '尚未确认期限，不能启用到期提醒。'
  if (!item.reminder_enabled) return '开启后将在到期前 15 分钟与准点发送 Windows 桌面通知；需保持 xwechat 运行。'
  return '已启用双节点提醒（到期前 15 分钟 + 准点）；需保持 xwechat 运行，应用关闭时不会发出通知。'
}
const advanceAt = item => item.due_at - 15 * 60
const advanceReminderStatus = (item) => {
  if (item.advance_notified_revision === item.reminder_revision) return '已入队'
  if (item.due_at * 1000 <= clock.value) return '时段已过'
  return advanceAt(item) * 1000 <= clock.value ? '已到达' : '待提醒'
}
const labels = { todo: '待办', in_progress: '进行中', done: '已完成' }
const states = [{ value: 'todo', action: '设为待办' }, { value: 'in_progress', action: '开始进行' }, { value: 'done', action: '标记完成' }]
const filters = [{ value: 'active', label: '未完成' }, { value: 'todo', label: '待办' }, { value: 'in_progress', label: '进行中' }, { value: 'done', label: '已完成' }, { value: 'all', label: '全部' }]
const matchesStatus = (item, value) => value === 'all' || (value === 'active' ? item.status !== 'done' : item.status === value)
const statusCounts = computed(() => {
  let todo = 0, in_progress = 0, done = 0
  for (const item of items.value) {
    if (item.status === 'todo') todo++
    else if (item.status === 'in_progress') in_progress++
    else if (item.status === 'done') done++
  }
  const all = items.value.length
  return { all, active: all - done, todo, in_progress, done }
})
const count = value => statusCounts.value[value] ?? 0
const visibleLimit = ref(MATTERS_PAGE_SIZE)
const filtered = computed(() => {
  const q = query.value.toLowerCase()
  const currentStatus = status.value
  if (!q && currentStatus === 'all') return items.value
  return items.value.filter(item => matchesStatus(item, currentStatus) && (!q || item.title.toLowerCase().includes(q)))
})
const visibleFiltered = computed(() => filtered.value.length <= visibleLimit.value ? filtered.value : filtered.value.slice(0, visibleLimit.value))
const onMatterListScroll = event => {
  const el = event.target
  if (!el || visibleLimit.value >= filtered.value.length) return
  if (el.scrollHeight - el.scrollTop - el.clientHeight < 200) {
    visibleLimit.value += MATTERS_PAGE_SIZE
  }
}
watch([status, query, selectedAccount], () => { visibleLimit.value = MATTERS_PAGE_SIZE })
const selected = computed(() => items.value.find(item => item.id === selectedId.value))
const formatDate = value => {
  const cached = formatDateCache.get(value)
  if (cached !== undefined) return cached
  const dt = new Date(value * 1000)
  const text = Number.isNaN(dt.getTime()) ? 'Invalid Date' : MATTERS_DATE_FORMATTER.format(dt)
  if (formatDateCache.size >= 500) formatDateCache.clear()
  formatDateCache.set(value, text)
  return text
}
const isOverdue = item => item.status !== 'done' && item.due_at !== null && item.due_at * 1000 < clock.value
const dueText = item => item.due_at === null ? '尚未安排期限' : `${isOverdue(item) ? '已逾期 · ' : '期限 · '}${formatDate(item.due_at)}`
const historyText = entry => {
  if (entry.kind === 'created') return `保存事项 · ${entry.due_at === null ? '期限待确认' : formatDate(entry.due_at)}`
  if (entry.kind === 'rescheduled') return `确认期限：${entry.previous_due_at === null ? '尚未安排' : formatDate(entry.previous_due_at)} → ${formatDate(entry.due_at)}`
  return Object.entries(entry.after).map(([key, value]) => key === 'status' ? `状态：${labels[entry.before.status]} → ${labels[value]}` : key === 'reminder_enabled' ? `到期提醒：${value ? '启用' : '关闭'}` : '更新标题').join('；')
}
const message = e => typeof e.data?.detail === 'string' ? e.data.detail : e.message
let generation = 0, loadRequest = 0, pendingTarget = null, reminderRead = null
const cancelReminderRead = () => { reminderRead?.abort(); reminderRead = null }
const load = async () => {
  cancelReminderRead()
  const account = selectedAccount.value, token = generation, request = ++loadRequest
  if (pendingTarget?.account !== account) pendingTarget = null
  if (!account || suspended.value) return
  loading.value = true; error.value = ''
  try {
    const result = await api.list(account)
    if (token !== generation || request !== loadRequest) return
    clock.value = Date.now()
    items.value = result
    if (pendingTarget) {
      selectedId.value = pendingTarget.matter_id
      status.value = 'all'; query.value = ''; pendingTarget = null
      if (!selected.value) error.value = '通知对应的事项已不存在。'
    }
  } catch (e) { if (token === generation && request === loadRequest) error.value = message(e) }
  finally { if (token === generation && request === loadRequest) loading.value = false }
}
const replaceItem = item => {
  clock.value = Date.now()
  items.value = items.value.map(current => current.id === item.id ? item : current)
}
const showSavedMatter = item => {
  clock.value = Date.now()
  // The dialog can reschedule another matter or create a new one from the same source.
  items.value = [item, ...items.value.filter(row => row.id !== item.id)]
  if (selectedId.value !== item.id) {
    selectedId.value = item.id
    query.value = ''; status.value = 'active'
  }
}
const checkReminderStatus = async () => {
  clock.value = Date.now()
  const item = selected.value, account = selectedAccount.value
  if (!account || !item?.reminder_enabled || item.status === 'done' || item.due_at === null ||
      reminderRead || loading.value || busy.value || adjusting.value || error.value) return
  const now = clock.value / 1000
  const pending = item.due_at <= now ? item.notified_revision !== item.reminder_revision
    : advanceAt(item) <= now && item.advance_notified_revision !== item.reminder_revision
  if (!pending) return

  const request = reminderRead = new AbortController()
  const current = () => reminderRead === request && selectedAccount.value === account &&
    selected.value?.id === item.id && selected.value.revision === item.revision
  try {
    const latest = await api.get(account, item.id, { signal: request.signal })
    if (current()) replaceItem(latest)
  } catch (e) { if (current()) error.value = message(e) }
  finally { if (reminderRead === request) reminderRead = null }
}
const refresh = async () => {
  calendarRevision.value++
  const token = generation
  if (await accounts.ensureLoaded({ force: true }) && token === generation) {
    await load()
    if (token === generation && !error.value) interrupted.value = false
  }
}
const update = async fields => {
  cancelReminderRead()
  const account = selectedAccount.value, token = generation, item = selected.value
  busy.value = true; error.value = ''
  try { const result = await api.update(account, item.id, { revision: item.revision, ...fields }); if (token === generation) replaceItem(result) }
  catch (e) { if (token === generation) error.value = message(e) }
  finally { if (token === generation) busy.value = false }
}
function openCalendarItem(target) {
  if (target.account !== selectedAccount.value || suspended.value) return
  if (target.matter_id) {
    calendar.value = false
    navigation.value = target
  } else {
    void locate(target)
  }
}
const openFavorite = async source => {
  if (!canOpenChat.value) { error.value = '请先导入对应账号的聊天数据，再查看原收藏。已恢复的事项可以继续使用。'; return }
  const account = selectedAccount.value
  error.value = ''
  try {
    await openSearchVisit({
      props: { account, revision: revisions.value[account] || 0, embedded: false },
      view: 'matters',
      path: '/favorites',
      target: {
        origin: 'matters',
        account,
        localId: Number(source.local_id),
        serverId: String(source.server_id),
      },
    })
  } catch (e) {
    if (account === selectedAccount.value) error.value = message(e)
  }
}
const locate = async source => {
  if (!canOpenChat.value) { error.value = '请先导入对应账号的聊天数据，再打开原消息。已恢复的事项可以继续使用。'; return }
  const account = selectedAccount.value
  navigation.value = source.scheduled_job_id
    ? { account, username: source.username, scheduled_job_id: source.scheduled_job_id }
    : { kind: 'source', account, username: source.username, anchor: source.anchor }
  const target = navigation.value
  error.value = ''
  try {
    const result = await navigateTo('/chat')
    if (result === false || isNavigationFailure(result)) throw new Error('未能打开原消息，请重试。')
  } catch (e) {
    if (navigation.value === target) navigation.value = null
    if (account === selectedAccount.value) error.value = message(e)
  }
}
watch([selectedAccount, suspended], ([account, blocked], [previous, wasBlocked]) => {
  generation++
  if (account !== previous) interrupted.value = false
  if (blocked) {
    calendar.value = false
    pendingTarget = null
    if (busy.value || adjusting.value) interrupted.value = true
  }
  items.value = []; selectedId.value = ''; query.value = ''; error.value = ''
  busy.value = false; loading.value = false; adjusting.value = false
  if (wasBlocked && !blocked) void accounts.ensureLoaded()
  void load()
}, { immediate: true, flush: 'sync' })
watch(() => revisions.value[selectedAccount.value], () => { calendarRevision.value++; if (selectedAccount.value) void load() })
watch([selectedId, adjusting], cancelReminderRead, { flush: 'sync' })
watch(navigation, target => {
  if (!target?.matter_id) return
  navigation.value = null
  if (suspended.value) return
  calendar.value = false
  pendingTarget = target
  if (selectedAccount.value !== target.account) accounts.setSelectedAccount(target.account)
  else void load()
}, { immediate: true })
const hasActiveCountdown = computed(() => {
  if (suspended.value || !selectedAccount.value) return false
  return items.value.some(item => {
    if (item.status === 'done' || item.due_at === null) return false
    if (item.due_at * 1000 > clock.value) return true
    return Boolean(item.reminder_enabled && item.notified_revision !== item.reminder_revision)
  })
})
const polling = useVisibilityPolling(() => {
  if (!suspended.value) void checkReminderStatus()
}, 2000)
let mounted = false
const syncReminderPolling = () => {
  if (mounted && hasActiveCountdown.value) {
    clock.value = Date.now()
    polling.start()
  } else {
    polling.stop()
  }
}
watch(hasActiveCountdown, syncReminderPolling)
onMounted(() => {
  mounted = true
  hasWindowsNotifications.value = window.wechatDesktop?.__brand === 'xwechat' && window.wechatDesktop.platform === 'win32'
  if (!suspended.value) accounts.ensureLoaded()
  // Match the dispatcher tick. Only tick while an active reminder or countdown exists.
  syncReminderPolling()
})
onUnmounted(() => { mounted = false; generation++; loadRequest++; polling.stop(); cancelReminderRead() })
</script>

<style scoped>
.matter-account { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-top: 12px; font-size: 12px; }
.matter-account select { max-width: 100%; font: inherit; color: inherit; background: var(--app-surface-bg); border: 1px solid var(--app-border); border-radius: 6px; padding: 6px 8px; }
.matters-page{container: matters / inline-size;height:100%;min-height:0;display:flex;flex-direction:column;background:var(--app-surface-bg);color:var(--app-text-primary);font-size:14px;line-height:1.65}header{padding:24px;display:flex;justify-content:space-between;align-items:center;gap:20px;border-bottom:1px solid var(--app-border)}h1{font-size:21px;font-weight:650;margin:0}header p{color:var(--app-text-secondary);margin:5px 0 0}h2{font-size:20px;overflow-wrap:anywhere;font-weight:650;margin:8px 0 12px}h3{font-size:15px;font-weight:600;margin:28px 0 8px}.matter-filters{display:flex;gap:8px;align-items:center;padding:14px 24px;border-bottom:1px solid var(--app-border);flex-wrap:wrap}.matter-filters input{margin-left:auto;width:220px}.matter-filters span{font-variant-numeric:tabular-nums;margin-left:4px}.matters-layout{display:grid;grid-template-columns:minmax(280px,2fr) minmax(360px,3fr);flex:1;min-height:0}.matter-list{overflow:auto;border-right:1px solid var(--app-border);padding:12px}.matter-row{display:grid;width:100%;grid-template-columns:auto 1fr;text-align:left;gap:5px 12px;padding:16px 12px;border:0;border-radius:8px;background:transparent;content-visibility:auto;contain-intrinsic-size:auto 74px}.matter-load-more{width:100%;margin:8px 0;font-size:12px;color:var(--app-text-secondary)}.matters-page .privacy-blur,.matters-page :deep(.privacy-blur){transition:none}.matter-row strong{min-width:0;overflow-wrap:anywhere;font-weight:550}.matter-row small{grid-column:2;color:var(--app-text-secondary)}.matter-row.active,.matter-filters .active{background:var(--app-surface-muted)}.matter-state{font-size:12px;color:var(--app-text-secondary)}.matter-state.in_progress{color:var(--chat-accent)}.matter-state.done{color:var(--app-text-secondary)}.matter-detail{padding:24px;overflow:auto}.detail-empty{padding:40px;color:var(--app-text-secondary)}.matter-actions{display:flex;gap:8px;flex-wrap:wrap;margin:18px 0}.reminder{display:flex;align-items:center;gap:8px}.reminder-milestones{list-style:none;padding:0;margin:10px 0 14px;display:flex;flex-wrap:wrap;gap:8px}.reminder-milestones li{display:inline-flex;align-items:center;gap:8px;padding:6px 10px;border-radius:8px;border:1px solid var(--app-border);background:var(--app-surface-muted);font-size:12px}.reminder-milestones time{color:var(--app-text-secondary);font-variant-numeric:tabular-nums}.reminder-milestones em{font-style:normal;font-weight:600;color:var(--chat-accent)}.reminder-milestones em.passed{color:var(--app-text-secondary)}.muted{font-size:13px;color:var(--app-text-secondary)}.overdue,.matter-row small.overdue{color:var(--danger-color,#b91c1c)}blockquote{white-space:pre-wrap;overflow-wrap:anywhere;background:var(--app-surface-muted);padding:14px;margin:12px 0;max-height:260px;overflow:auto}.history{padding:0;list-style:none}.history li{border-top:1px solid var(--app-border);padding:14px 0}.history p{margin:5px 0}.history time{color:var(--app-text-secondary);font-size:12px;font-variant-numeric:tabular-nums}.page-notice,.empty{padding:24px}.matter-error{padding:12px 24px;color:var(--danger-color,#b91c1c)}button,input{font:inherit;color:inherit;background:var(--app-input-bg);border:1px solid var(--app-border);border-radius:6px;padding:7px 10px}button{cursor:pointer;white-space:nowrap}button:hover{background:var(--app-surface-muted)}button:disabled{opacity:.5;cursor:default}button:focus-visible,input:focus-visible{outline:2px solid var(--chat-accent);outline-offset:2px}.detail-back{display:none}
@container matters (max-width:932px){.matters-layout{grid-template-columns:1fr}.matter-detail{display:none}.has-detail .matter-list{display:none}.has-detail .matter-detail{display:block}.detail-empty{display:none}.detail-back{display:inline-block;margin-bottom:20px}}
@container matters (max-width:532px){header,.matter-detail{padding:18px}.matter-filters{padding:12px 18px}.matter-filters input{margin-left:0;width:100%}}
</style>
