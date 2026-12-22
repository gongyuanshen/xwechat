<template>
  <section class="ais-block" aria-label="ChatGPT 套餐">
    <div class="ais-line">
      <div><h4>使用 ChatGPT 登录</h4><p class="ais-muted">使用本人套餐额度，与 API Key 分开计费。登录不改变默认模型。</p></div>
      <button class="plan-login" type="button" :disabled="busy" @click="signIn()">Continue with ChatGPT</button>
    </div>
    <p v-if="error" role="alert" class="ais-feedback is-error">{{ error }}</p>
    <p v-if="notice" role="status">{{ notice }}</p>
    <div v-if="attempt" class="ais-line plan-wait">
      <div>
        <p role="status">请在系统浏览器完成登录和套餐授权。</p>
        <p class="ais-muted">网页已超时？请关闭旧页，点「重新发起登录」，无需等倒计时结束。</p>
      </div>
      <div class="plan-actions">
        <span role="timer">{{ remaining ? '本机剩余 ' + clock : '正在确认登录结果' }}</span>
        <button type="button" @click="attempt.abort('restart')">重新发起登录</button>
        <button type="button" @click="attempt.abort('cancel')">取消登录</button>
      </div>
    </div>
    <div v-for="item in state.accounts" :key="item.id" class="ais-line plan-account">
      <div>
        <strong :class="{ 'privacy-blur': privacyMode }">{{ item.account }} · {{ item.id.slice(0, 8) }}</strong>
        <p class="ais-muted">
          {{ accountStatus(item) }}
        </p>
      </div>
      <span class="plan-actions">
        <button type="button" :disabled="busy" @click="signIn(item)">{{ item.signed_in && !item.blocked && !item.plan ? '授权使用套餐' : '重新登录' }}</button>
        <button v-if="item.signed_in || item.blocked === 'login_expired'" type="button" :disabled="busy" @click="disconnect(item)">断开</button>
      </span>
    </div>
    <div v-if="active?.plan && !active.blocked" class="ais-line">
      <select v-model="slug" aria-label="ChatGPT 可用模型" :disabled="busy">
        <option value="">选择套餐模型</option>
        <option v-for="item in catalog" :key="item.id" :value="item.id">{{ item.name }}{{ item.name === item.id ? '' : ' · ' + item.id }}</option>
      </select>
      <button type="button" :disabled="busy" @click="run(refresh)">刷新模型</button>
      <button type="button" :disabled="!slug || busy" @click="save">保存模型</button>
    </div>
    <div class="ais-line">
      <span class="ais-muted">可为各项功能单独选择套餐模型。来信或好友申请触发的自动任务也可能消耗额度。</span>
      <AiPlanUsage label="管理用量 ↗" />
    </div>
  </section>
</template>
<script setup>
import { appAlert } from '~/composables/useAppDialog'
import { computed, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { notifyModels } from '../lib/ai-routing'
import AiPlanUsage from './AiPlanUsage.vue'
defineProps({ privacyMode: Boolean })
const { request } = useAiApi()
const state = ref({ accounts: [] }), catalog = ref([]), slug = ref('')
const active = computed(() => state.value.accounts.find(item => item.id === state.value.active))
const busy = ref(false), error = ref(''), notice = ref('')
const attempt = shallowRef(null), remaining = ref(0)
const clock = computed(() => Math.floor(remaining.value / 60) + ':' + String(remaining.value % 60).padStart(2, '0'))
let disposed = false, invalidated = false
function accountStatus(item) {
  const prefix = !item.signed_in ? '' : item.id === state.value.active ? '当前连接 · ' : '非当前连接 · '
  if (item.blocked) return prefix + item.blocked_detail
  return prefix + (item.plan ? '套餐已授权' : item.signed_in ? '仅已登录，未授权套餐' : '已断开')
}
const run = async operation => {
  if (busy.value) return
  busy.value = true
  if (operation !== readStatus) { error.value = ''; notice.value = '' }
  try { await operation() }
  catch (cause) { error.value = cause.message }
  finally {
    busy.value = false
    if (invalidated && !disposed) void reload()
  }
}
async function refresh() {
  slug.value = ''; catalog.value = []
  const account = active.value
  try {
    const rows = await request('/chatgpt/' + account.id + '/models', { retry: 0 })
    if (!disposed && !invalidated && active.value?.generation === account.generation) catalog.value = rows
  } finally {
    notifyModels()
  }
}
async function browserLogin(body) {
  const { attempt: id, expires_at: deadline } = await request('/chatgpt/login', { method: 'POST', body, retry: 0 })
  const controller = new AbortController()
  const { signal } = controller
  const path = '/chatgpt/login/' + id
  const tick = () => {
    const seconds = Math.ceil(deadline - Date.now() / 1000)
    remaining.value = Math.max(0, seconds)
    // A timely callback can still be verifying the identity or waiting for the local session lock.
    if (seconds <= -120) controller.abort('unresponsive')
  }
  let result, timer
  try {
    if (disposed) return
    if (!Number.isFinite(deadline)) throw new Error('登录请求缺少有效的截止时间，请检查应用版本。')
    attempt.value = controller
    tick()
    timer = setInterval(tick, 1000)
    result = await request(path, { method: 'POST', signal, retry: 0 })
  } catch (cause) {
    if (!signal.aborted) throw cause
  } finally {
    clearInterval(timer)
    attempt.value = null
    if (!result || signal.aborted) {
      await request(path, { method: 'DELETE', retry: 0, timeout: 10000 })
      if (!disposed && signal.reason !== 'restart') notifyModels()
    }
  }
  if (!signal.aborted) return result
  if (signal.reason === 'restart') return 'restart'
  if (signal.reason === 'unresponsive') throw new Error('本机未能及时确认登录结果，请检查连接状态。')
  notice.value = '已取消登录。'
}
const signIn = item => run(async () => {
  if (!window.wechatDesktop?.openExternalUrl) throw new Error('请在 Windows 桌面端登录 ChatGPT。')
  const body = { connection_id: item?.id || '', reconsent: !!item?.signed_in && !item.blocked && !item.plan }
  let result
  do {
    result = await browserLogin(body)
  } while (!disposed && result === 'restart')
  if (disposed || !result) return
  state.value = result
  catalog.value = []; slug.value = ''; notice.value = ''
  if (result.welcome) void appAlert('你正在使用 ChatGPT 套餐。符合条件的请求将使用本人套餐或相关额度，可在 ChatGPT 设置中管理用量。')
  if (active.value?.plan) await refresh()
  else notifyModels()
})
const disconnect = item => run(async () => {
  const result = await request(`/chatgpt/${item.id}`, { method: 'DELETE' })
  catalog.value = []; slug.value = ''
  notice.value = result.remote_revoked ? '已断开，远端撤销已确认。' : '已清除本机凭据，未确认远端撤销。请到 ChatGPT 设置中检查。'
  notifyModels()
})
const save = () => run(async () => {
  await request('/chatgpt/profiles', { method: 'POST', body: {
    connection_id: active.value.id, generation: active.value.generation, slug: slug.value,
  } })
  notice.value = '已保存模型，请在下方指定用途。'
  notifyModels()
})
async function readStatus() {
  const generation = active.value?.generation
  try {
    state.value = await request('/chatgpt')
  } catch (cause) {
    state.value = { accounts: [] }; slug.value = ''; catalog.value = []
    throw cause
  }
  if (active.value?.blocked) notice.value = ''
  if (!active.value?.plan || generation !== active.value.generation) {
    slug.value = ''; catalog.value = []
  }
}
const reload = () => {
  // Another window may switch accounts while a catalog request is still in flight.
  invalidated = busy.value
  if (!invalidated) return run(readStatus)
}
onMounted(() => {
  window.addEventListener('xwechat:ai-routing-changed', reload)
  return reload()
})
onBeforeUnmount(() => {
  window.removeEventListener('xwechat:ai-routing-changed', reload)
  disposed = true
  attempt.value?.abort('cancel')
})
</script>
<style scoped>
.plan-account { border-top:1px solid var(--ais-border); padding-top:12px }
.plan-wait { flex-wrap:wrap; gap:8px }
.plan-wait .plan-actions { align-items:center; flex-wrap:wrap }
.plan-wait [role=timer] { font-variant-numeric:tabular-nums; font-size:12px }
.plan-actions { display:flex; gap:8px }
.ai-settings .plan-login { background:var(--ais-text); color:var(--ais-bg); border-color:transparent; font-weight:550; padding-inline:14px; border-radius:18px }
</style>
