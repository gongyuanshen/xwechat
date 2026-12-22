<template>
  <section class="trends" aria-label="当前账号用量趋势" :aria-busy="loading || detailLoading">
    <header>
      <h4>调用趋势</h4>
      <select v-model="selected" aria-label="用量账号" :class="{ 'privacy-blur': privacyMode }">
        <option value="">选择账号</option>
        <option v-for="id in accounts.accounts" :key="id" :value="id">{{ id }}</option>
      </select>
      <button v-for="n in [7, 30]" :key="n" type="button" :aria-pressed="n === days" @click="days = n">近 {{ n }} 天</button>
      <button type="button" :disabled="loading || detailLoading" @click="refresh">刷新趋势</button>
    </header>
    <p v-if="accounts.error || error" role="alert" class="ais-feedback is-error">{{ accounts.error || error }}</p>
    <p v-else-if="!account" role="status">{{ accounts.loading ? '正在读取账号…' : '请选择资料账号查看用量。' }}</p>
    <div v-if="account && options" class="filters">
      <label>开始日<select v-model="filters.day" aria-label="开始日">
        <option value="">全部日期</option>
        <option v-for="day in options.days" :key="day" :value="day">{{ day }}</option>
      </select></label>
      <label v-for="(title, key) in dimensions" :key="key">{{ title }}
        <select v-model="filters[key]" :aria-label="'筛选' + title">
          <option value="">全部{{ title }}</option>
          <option v-for="value in options[key]" :key="value" :value="value">{{ label(key, value) }}</option>
        </select>
      </label>
      <button type="button" :disabled="!Object.values(filters).some(Boolean)" @click="filters = empty()">重置筛选</button>
    </div>
    <p v-if="loading" role="status">正在读取本地用量记录…</p>
    <template v-if="result">
      <p>{{ result.start }} 至 {{ result.end }} · 按本地开始日统计，每次重试单独计数。选择日期查看当天明细。</p>
      <div class="bars" role="group" aria-label="每日调用次数">
        <button v-for="(d, i) in result.daily" :key="d.day" type="button"
          :aria-label="dayLabel(d)" :title="dayLabel(d)" :aria-pressed="filters.day === d.day"
          @click="filters.day = filters.day === d.day ? '' : d.day">
          <small v-if="days === 7">{{ d.calls }}</small>
          <span :style="{ height: (d.calls / peak * 66) + 'px' }" />
          <time :datetime="d.day">{{ days === 7 || i % 7 === 0 ? d.day.slice(5) : '' }}</time>
        </button>
      </div>
      <p v-if="!result.totals.calls" role="status">当前范围内没有调用。</p>
      <template v-else>
        <div class="metrics">
          <div><span>调用尝试</span><strong>{{ result.totals.calls }}</strong></div>
          <div><span>已知输入 tokens</span><strong>{{ result.totals.input_tokens.toLocaleString() }}</strong></div>
          <div><span>已知输出 tokens</span><strong>{{ result.totals.output_tokens.toLocaleString() }}</strong></div>
          <div><span>用量未知</span><strong>{{ result.totals.unknown_usage_calls }} 次</strong></div>
        </div>
        <div class="statuses">
          <span v-for="(title, key) in statuses" :key="key">{{ title }} {{ result.totals.statuses[key] }}</span>
        </div>
        <header><h4>用量分组</h4>
          <button v-for="(title, key) in dimensions" :key="key" type="button"
            :aria-pressed="key === grouping" @click="grouping = key">按{{ title }}</button>
        </header>
        <div class="table-scroll">
          <table aria-label="用量分组"><thead><tr><th>{{ dimensions[grouping] }}</th><th>调用</th><th>失败</th><th>未知</th><th>输入</th><th>输出</th></tr></thead>
            <tbody><tr v-for="g in result.groups[grouping]" :key="g.name">
              <td>{{ label(grouping, g.name) }}</td><td>{{ g.calls }}</td><td>{{ g.failed_calls }}</td>
              <td>{{ g.unknown_usage_calls }}</td><td>{{ g.input_tokens }}</td><td>{{ g.output_tokens }}</td>
            </tr></tbody>
          </table>
        </div>
        <div class="detail-section" :aria-busy="detailLoading">
          <h4>筛选明细 · {{ result.visible }} 条</h4>
          <p v-if="detailLoading" role="status">正在读取明细…</p>
          <p v-if="result.visible < result.totals.calls">{{ result.totals.calls - result.visible }} 条已隐藏，仍计入总量。</p>
          <div v-if="result.items.length" class="table-scroll">
            <table aria-label="当前账号调用明细"><thead><tr><th>开始时间</th><th>功能 / 模型</th><th>服务</th><th>状态</th><th>输入 / 输出</th></tr></thead>
              <tbody><tr v-for="item in result.items" :key="item.id">
                <td>{{ item.day.slice(5) }} {{ new Date(item.started_at * 1000).toLocaleTimeString('zh-CN', { hour12: false }) }}</td>
                <td>{{ label('feature', item.feature) }}<br>{{ item.model }}</td>
                <td>{{ label('service', item.service) }}</td><td>{{ statuses[item.status] }}</td>
                <td>{{ item.usage_known ? item.input_tokens + ' / ' + item.output_tokens : '未知' }}</td>
              </tr></tbody>
            </table>
          </div>
          <footer v-if="result.visible > limit || result.offset">
            <button type="button" :disabled="!result.offset" @click="load(result.offset - limit, { keepResult: true })">上一页</button>
            <span>第 {{ 1 + result.offset / limit }} 页</span>
            <button type="button" :disabled="result.visible <= result.offset + limit" @click="load(result.offset + limit, { keepResult: true })">下一页</button>
          </footer>
        </div>
      </template>
    </template>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useApplicationAccountsStore } from '~/stores/applicationAccounts'
import { useDesktopSuspended } from '~/composables/useDesktopSuspended'

const props = defineProps({ features: Object, revision: Number, privacyMode: Boolean })
const accounts = useApplicationAccountsStore(), api = useAiApi(), suspended = useDesktopSuspended()
const dimensions = { feature: '功能', model: '模型', service: '服务' }
const services = { local: '本地模型', api: 'API', chatgpt: 'ChatGPT 套餐', unclassified: '未分类' }
const statuses = { success: '成功', failed: '失败', interrupted: '中断', cancelled: '取消', running: '执行中' }
const label = (key, value) => key === 'service' ? services[value] : key === 'model' ? value
  : value === 'unclassified' ? '未分类' : props.features?.[value]?.label || value
const dayLabel = d => d.day + '，调用 ' + d.calls + ' 次，失败 ' + d.failed_calls + ' 次，用量未知 ' + d.unknown_usage_calls + ' 次'
const empty = () => ({ day: '', feature: '', model: '', service: '' })
const selected = ref(accounts.selectedAccount), days = ref(7), filters = ref(empty()), grouping = ref('feature')
const account = computed(() => !suspended.value && !accounts.error && !accounts.loading && accounts.accounts.includes(selected.value) ? selected.value : '')
const options = ref(null), result = ref(null), error = ref(''), loading = ref(false), detailLoading = ref(false), limit = 10
const peak = computed(() => Math.max(1, ...result.value.daily.map(d => d.calls)))
let pending, pendingOffset = null
const count = n => Number.isSafeInteger(n) && n >= 0
const validTotals = t => t && ['calls', 'failed_calls', 'input_tokens', 'output_tokens', 'unknown_usage_calls'].every(k => count(t[k])) &&
  Object.keys(statuses).every(k => count(t.statuses?.[k])) && t.failed_calls === t.statuses.failed

async function load(offset = 0, { keepResult = false } = {}) {
  const paging = keepResult && !!result.value && !!account.value
  if (paging && detailLoading.value && offset === pendingOffset) return
  pending?.abort()
  if (!paging) result.value = null
  error.value = ''
  loading.value = !!account.value && !paging
  detailLoading.value = paging
  pendingOffset = paging ? offset : null
  if (!account.value) return
  const request = pending = new AbortController()
  const query = { account: account.value, days: days.value, offset, limit }
  for (const [key, value] of Object.entries(filters.value)) if (value) query[key] = value
  try {
    const data = await api.request('/usage/trends', { query, signal: request.signal, retry: 0 })
    if (request.signal.aborted) return
    if (data?.account !== account.value || data.days !== days.value || data.offset !== offset || data.limit !== limit ||
        !count(data.visible) || !validTotals(data.totals) || data.visible > data.totals.calls ||
        !Object.keys(filters.value).every(k => data.filters?.[k] === (query[k] ?? null)) ||
        !Object.keys(dimensions).every(k => Array.isArray(data.options?.[k]) && Array.isArray(data.groups?.[k]) &&
          data.groups[k].every(g => validTotals(g) && data.options[k].includes(g.name))) ||
        !data.options.service.every(name => Object.hasOwn(services, name)) ||
        !Array.isArray(data.daily) || data.daily.length !== days.value || !data.daily.every(d => validTotals(d) && typeof d.day === 'string') ||
        data.daily[0].day !== data.start || data.daily.at(-1).day !== data.end ||
        !Array.isArray(data.items) || data.items.some(i => !i.id || !Object.hasOwn(statuses, i.status) ||
          !Number.isFinite(i.started_at) || !data.daily.some(d => d.day === i.day) ||
          !Object.keys(filters.value).every(k => !query[k] || query[k] === i[k]) ||
          !Object.keys(dimensions).every(k => data.options[k].includes(i[k])) ||
          (i.usage_known === true ? !count(i.input_tokens) || !count(i.output_tokens) : i.usage_known !== false))) {
      throw new Error('用量趋势响应与当前账号、筛选或记录格式不符')
    }
    result.value = data
    options.value = { ...data.options, days: data.daily.map(d => d.day) }
  } catch (cause) {
    if (!request.signal.aborted) error.value = cause.message
  } finally {
    if (!request.signal.aborted) {
      loading.value = false
      detailLoading.value = false
      pendingOffset = null
    }
  }
}

function refresh() {
  if (accounts.error) return accounts.ensureLoaded({ force: true })
  return load()
}
watch(() => accounts.selectedAccount, value => { selected.value = value }, { flush: 'sync' })
watch([account, days], () => { options.value = null; filters.value = empty() }, { flush: 'sync' })
watch([filters, () => props.revision], () => load(), { immediate: true, deep: true, flush: 'sync' })
onMounted(() => accounts.ensureLoaded())
onBeforeUnmount(() => pending?.abort())
</script>

<style scoped>
.trends { display:grid; gap:12px; min-width:0; grid-template-columns:minmax(0,1fr); padding:16px 0; margin-bottom:18px; border-bottom:1px solid var(--ais-border); font-variant-numeric:tabular-nums }
header,footer,.statuses { display:flex; gap:8px; align-items:center; flex-wrap:wrap }
header h4 { font-size:14px; margin-right:auto }
header select { width:auto; min-width:90px; max-width:42% }
header button[aria-pressed=true] { color:var(--ais-green); border-color:currentColor }
.filters { display:grid; gap:8px; grid-template-columns:repeat(4,minmax(0,1fr)) auto; align-items:end }
.statuses,p,.metrics span { color:var(--ais-muted) }
.statuses { gap:14px }
.metrics { display:grid; gap:12px; grid-template-columns:repeat(4,minmax(0,1fr)); background:var(--ais-soft); border-radius:8px; padding:12px; overflow-wrap:anywhere }
.metrics strong { display:block; font-size:18px; margin-top:2px }
.bars { display:flex; border-bottom:1px solid var(--ais-border); height:115px; align-items:stretch; padding:0 6px }
.bars button { display:flex; flex:1; flex-direction:column; justify-content:flex-end; background:transparent; border:0; padding:0; min-width:0; position:relative }
.bars span { display:block; background:var(--ais-green); width:70%; max-width:42px; min-height:1px; border-radius:3px 3px 0 0 }
.bars [aria-pressed=true] { outline:2px solid var(--ais-green); outline-offset:-1px; background:var(--ais-soft) }
.bars time { font-size:10px; white-space:nowrap; height:20px; color:var(--ais-muted) }
.table-scroll { overflow:auto; max-height:300px }
.detail-section { display:grid; gap:12px; min-width:0 }
table { width:100%; border-collapse:collapse; text-align:right; white-space:nowrap }
th,td { padding:6px; border-bottom:1px solid var(--ais-border) }
th { position:sticky; top:0; color:var(--ais-muted); font-weight:500; background:var(--ais-bg) }
td:first-child,th:first-child,table[aria-label="当前账号调用明细"] td:nth-child(2) { text-align:left; white-space:normal; overflow-wrap:anywhere }
footer { justify-content:center }
@container (max-width:540px) { .filters,.metrics { grid-template-columns:repeat(2,minmax(0,1fr)) } }
</style>
