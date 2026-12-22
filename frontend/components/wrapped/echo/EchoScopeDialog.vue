<template>
  <dialog ref="panel" class="echo-scope-dialog" aria-labelledby="echo-scope-title" data-world-block @cancel.prevent="close" @keydown.stop>
    <form @submit.prevent="submit">
      <header>
        <div>
          <h2 id="echo-scope-title">自定义分析范围</h2>
          <p>按任意起止日期或单一联系人 / 群聊生成深度统计，不影响标准全年缓存。</p>
        </div>
        <button type="button" class="echo-scope-close" @click="close">关闭</button>
      </header>

      <fieldset class="echo-scope-section">
        <legend>时间范围</legend>
        <div class="echo-scope-modes" role="radiogroup" aria-label="时间范围模式">
          <button type="button" data-time-mode="year" :aria-pressed="timeMode === 'year'" @click="setTimeMode('year')">按整年（{{ year }} 年）</button>
          <button type="button" data-time-mode="custom" :aria-pressed="timeMode === 'custom'" @click="setTimeMode('custom')">自定义起止日期</button>
        </div>
        <div v-if="timeMode === 'custom'" class="echo-scope-dates">
          <div class="echo-scope-presets">
            <button type="button" data-preset="30" @click="applyPreset(30)">近 30 天</button>
            <button type="button" data-preset="90" @click="applyPreset(90)">近 90 天</button>
            <button type="button" data-preset="180" @click="applyPreset(180)">近 180 天</button>
          </div>
          <div class="echo-scope-date-inputs">
            <label>
              <span>开始日期</span>
              <input v-model="draftStart" type="date" data-scope-start aria-label="开始日期" />
            </label>
            <label>
              <span>结束日期</span>
              <input v-model="draftEnd" type="date" data-scope-end aria-label="结束日期" />
            </label>
          </div>
          <p v-if="dateError" class="echo-scope-alert" role="alert">{{ dateError }}</p>
          <p v-else-if="dateSpanDays" class="echo-scope-hint" role="status">已选 {{ draftStart }} 至 {{ draftEnd }}（共 {{ dateSpanDays }} 天）</p>
        </div>
      </fieldset>

      <fieldset class="echo-scope-section">
        <legend>会话范围</legend>
        <div class="echo-scope-modes" role="radiogroup" aria-label="会话范围模式">
          <button type="button" data-chat-mode="all" :aria-pressed="chatMode === 'all'" @click="setChatMode('all')">全部会话</button>
          <button type="button" data-chat-mode="single" :aria-pressed="chatMode === 'single'" :disabled="privacy" :title="privacy ? '请先关闭匿名模式再选择单个会话' : '选择单个私聊或群聊'" @click="setChatMode('single')">单个联系人 / 群聊</button>
        </div>
        <p v-if="privacy" class="echo-scope-hint">匿名模式已开启，已隐藏会话名单；关闭匿名后可指定单个联系人或群聊。</p>
        <div v-else-if="chatMode === 'single'" class="echo-scope-chats">
          <p v-if="sessionsError" class="echo-scope-alert" role="alert">{{ sessionsError }}</p>
          <p v-else-if="sessionsLoading" class="echo-scope-hint" role="status">正在读取当前账号可选会话…</p>
          <template v-else>
            <div class="echo-scope-chat-filters">
              <input v-model.trim="query" type="search" aria-label="搜索联系人或群聊" placeholder="搜索昵称、备注、群名或微信 ID" />
              <div class="echo-scope-type-tabs" aria-label="会话类型筛选">
                <button type="button" :aria-pressed="chatFilter === 'all'" @click="chatFilter = 'all'">全部</button>
                <button type="button" :aria-pressed="chatFilter === 'private'" @click="chatFilter = 'private'">私聊</button>
                <button type="button" :aria-pressed="chatFilter === 'group'" @click="chatFilter = 'group'">群聊</button>
              </div>
            </div>
            <div class="echo-scope-list">
              <label v-for="item in filteredSessions.slice(0, limit)" :key="item.username" class="echo-scope-option">
                <input v-model="draftUsername" type="radio" name="wrapped-scope-session" :value="item.username" />
                <span>
                  <b>{{ item.displayName }}</b>
                  <em>{{ item.isGroup ? '群聊' : '私聊' }}</em>
                  <small>{{ item.username }}</small>
                </span>
              </label>
              <button v-if="limit < filteredSessions.length" type="button" class="echo-scope-more" @click="limit += 100">显示更多（还剩 {{ filteredSessions.length - limit }}）</button>
              <p v-if="!filteredSessions.length" class="echo-scope-hint">没有匹配的会话。</p>
            </div>
          </template>
        </div>
      </fieldset>

      <p v-if="formError" class="echo-scope-alert" role="alert">{{ formError }}</p>

      <footer>
        <button type="button" data-scope-reset @click="resetToAnnual">恢复全年全局</button>
        <button type="submit" class="echo-scope-apply" data-scope-apply :disabled="!canSubmit">应用分析范围</button>
      </footer>
    </form>
  </dialog>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { checkExclusionReceipt } from '~/composables/useEchoReport'
import { rangeDayCount } from '~/lib/wrapped-echo-model'

const props = defineProps({
  account: { type: String, required: true },
  api: { type: Object, required: true },
  privacy: { type: Boolean, default: false },
  year: { type: Number, required: true },
  startDate: { type: String, default: '' },
  endDate: { type: String, default: '' },
  username: { type: String, default: '' },
})
const emit = defineEmits(['close', 'apply'])

const panel = ref(null)
const timeMode = ref(props.startDate && props.endDate ? 'custom' : 'year')
const draftStart = ref(props.startDate || '')
const draftEnd = ref(props.endDate || '')
const chatMode = ref(props.username && !props.privacy ? 'single' : 'all')
const draftUsername = ref(props.privacy ? '' : (props.username || ''))
const query = ref('')
const chatFilter = ref('all')
const limit = ref(100)
const sessions = shallowRef([])
const sessionsLoaded = ref(false)
const sessionsLoading = ref(false)
const sessionsError = ref('')
const formError = ref('')
let controller = null

function formatIsoUtc(date) {
  return `${date.getUTCFullYear()}-${String(date.getUTCMonth() + 1).padStart(2, '0')}-${String(date.getUTCDate()).padStart(2, '0')}`
}

function applyPreset(days) {
  const now = new Date()
  const anchor = now.getFullYear() === props.year
    ? new Date(Date.UTC(now.getFullYear(), now.getMonth(), now.getDate()))
    : new Date(Date.UTC(props.year, 11, 31))
  const start = new Date(anchor.getTime() - (days - 1) * 86400000)
  draftStart.value = formatIsoUtc(start)
  draftEnd.value = formatIsoUtc(anchor)
  formError.value = ''
}

function setTimeMode(mode) {
  timeMode.value = mode
  formError.value = ''
  if (mode === 'custom' && (!draftStart.value || !draftEnd.value)) applyPreset(90)
}

function setChatMode(mode) {
  if (mode === 'single' && props.privacy) return
  chatMode.value = mode
  formError.value = ''
  if (mode === 'single' && !sessionsLoaded.value && !sessionsLoading.value) void loadSessions()
}

const dateValidation = computed(() => {
  if (timeMode.value !== 'custom') return { days: 0, error: '' }
  if (!draftStart.value || !draftEnd.value) return { days: 0, error: '请同时选择开始日期与结束日期' }
  try {
    return { days: rangeDayCount(draftStart.value, draftEnd.value, 'all'), error: '' }
  } catch (error) {
    return { days: 0, error: error.message || String(error) }
  }
})
const dateSpanDays = computed(() => dateValidation.value.days)
const dateError = computed(() => dateValidation.value.error)

const filteredSessions = computed(() => {
  const q = query.value.toLowerCase()
  return sessions.value.filter(item => {
    if (chatFilter.value === 'private' && item.isGroup) return false
    if (chatFilter.value === 'group' && !item.isGroup) return false
    if (!q) return true
    return item.displayName.toLowerCase().includes(q) || item.username.toLowerCase().includes(q)
  })
})

const canSubmit = computed(() => {
  if (timeMode.value === 'custom' && (!!dateError.value || !dateSpanDays.value)) return false
  if (chatMode.value === 'single' && (props.privacy || sessionsLoading.value || !!sessionsError.value || !draftUsername.value)) return false
  return true
})

async function loadSessions() {
  if (props.privacy) return
  controller?.abort()
  controller = new AbortController()
  const { signal } = controller
  sessionsLoading.value = true
  sessionsError.value = ''
  try {
    const data = await props.api.getWrappedScopeSessions({ account: props.account, signal })
    if (signal.aborted || props.privacy) return
    checkExclusionReceipt(data, props.account)
    if (!Array.isArray(data.items) || data.items.some(item => !item?.username || typeof item.username !== 'string' || typeof item.displayName !== 'string' || typeof item.isGroup !== 'boolean')) {
      throw new Error('可选会话名单格式无效')
    }
    sessions.value = data.items
    sessionsLoaded.value = true
    if (draftUsername.value && !data.items.some(item => item.username === draftUsername.value)) {
      draftUsername.value = ''
    }
  } catch (error) {
    if (!signal.aborted) sessionsError.value = error.message || String(error)
  } finally {
    if (!signal.aborted) sessionsLoading.value = false
  }
}

function close() {
  controller?.abort()
  emit('close')
}

function resetToAnnual() {
  controller?.abort()
  emit('apply', { startDate: '', endDate: '', username: '' })
}

function submit() {
  formError.value = ''
  if (timeMode.value === 'custom' && dateError.value) {
    formError.value = dateError.value
    return
  }
  if (chatMode.value === 'single' && !draftUsername.value) {
    formError.value = '请先选择一个联系人或群聊'
    return
  }
  emit('apply', {
    startDate: timeMode.value === 'custom' ? draftStart.value : '',
    endDate: timeMode.value === 'custom' ? draftEnd.value : '',
    username: chatMode.value === 'single' && !props.privacy ? draftUsername.value : '',
  })
}

watch(() => props.privacy, value => {
  if (value) {
    controller?.abort()
    controller = null
    sessionsLoading.value = false
    sessionsError.value = ''
    chatMode.value = 'all'
    draftUsername.value = ''
    sessions.value = []
    sessionsLoaded.value = false
  }
})

onMounted(() => {
  panel.value?.showModal()
  if (chatMode.value === 'single' && !props.privacy) void loadSessions()
})
onBeforeUnmount(() => controller?.abort())
</script>

<style scoped>
.echo-scope-dialog { margin:auto; width:min(520px,96vw); max-height:90dvh; padding:22px; border:none; border-radius:14px; background:#f6f4e9; color:#203e3b; font:14px/1.6 'Microsoft YaHei','PingFang SC',sans-serif; }
.echo-scope-dialog::backdrop { background:#041719ac; }
form { display:grid; gap:16px; }
header { display:flex; gap:12px; align-items:flex-start; justify-content:space-between; }
h2 { font:600 20px/1.3 system-ui; margin:0; }
header p { margin:6px 0 0; font-size:12px; color:#48635c; }
.echo-scope-section { border:0; border-top:1px solid #cbd4c9; margin:0; padding:14px 0 0; display:grid; gap:10px; min-width:0; }
.echo-scope-section legend { font-weight:600; font-size:13px; padding:0 6px 0 0; }
.echo-scope-modes, .echo-scope-presets, .echo-scope-type-tabs, footer { display:flex; gap:8px; flex-wrap:wrap; align-items:center; }
footer { justify-content:space-between; border-top:1px solid #cbd4c9; padding-top:14px; }
button { font:inherit; padding:7px 12px; color:#2b544d; background:transparent; border:1px solid #9caea1; border-radius:6px; cursor:pointer; }
button[aria-pressed='true'], .echo-scope-apply { background:#315e56; color:#fff; border-color:#315e56; }
button:disabled { opacity:.48; cursor:default; }
.echo-scope-dates, .echo-scope-chats { display:grid; gap:10px; }
.echo-scope-date-inputs { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:10px; }
.echo-scope-date-inputs label { display:grid; gap:5px; font-size:12px; color:#48635c; }
input[type='date'], input[type='search'] { font:inherit; padding:8px 10px; border:1px solid #aebfb3; border-radius:6px; background:#fff; color:#203e3b; min-width:0; width:100%; box-sizing:border-box; }
.echo-scope-chat-filters { display:grid; gap:8px; }
.echo-scope-list { max-height:220px; overflow-y:auto; border-block:1px solid #cbd4c9; }
.echo-scope-option { display:flex; gap:10px; align-items:center; padding:8px; cursor:pointer; }
.echo-scope-option:hover { background:#e8ecdf; }
.echo-scope-option input { accent-color:#315e56; flex:none; }
.echo-scope-option span { min-width:0; overflow-wrap:anywhere; }
.echo-scope-option em { font-style:normal; font-size:11px; margin-left:6px; padding:1px 6px; border-radius:10px; background:#dde6da; color:#2c524b; }
.echo-scope-option small { display:block; font-size:11px; color:#536d65; }
.echo-scope-more { width:100%; margin:6px 0; }
.echo-scope-hint { margin:0; font-size:12px; color:#48635c; }
.echo-scope-alert { margin:0; font-size:12px; color:#943510; }
</style>
