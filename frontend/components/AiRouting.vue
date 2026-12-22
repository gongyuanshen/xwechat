<template>
  <div class="ais-block">
    <div class="ais-line"><h4>默认模型与按功能指定</h4><span class="ais-muted">选择模型不会授权发送内容</span></div>
    <div class="ais-route-grid">
      <label v-for="row in defaults" :key="row.id">{{ row.label }}
        <select :value="selected(row.id)" :title="targetLabel(row.id)" :disabled="busy" @change="choose(row.id, $event)">
          <option value="">{{ row.empty }}</option>
          <option v-if="missing(row.id)" disabled :value="selected(row.id)">指定模型不可用，请检查连接或重新选择</option>
          <option v-for="m in targets" :key="m.key" :value="m.key">{{ m.label }}</option>
        </select>
      </label>
    </div>
    <div class="ais-route-grid">
      <label>功能<select v-model="feature" aria-label="模型用途">
        <option v-for="(item, id) in routing.features" :key="id" :value="id">{{ item.label }}</option>
      </select></label>
      <label v-for="row in roles" :key="row.id">{{ row.label }}
        <select :value="selected(row.id)" :title="targetLabel(row.id)" :disabled="busy" @change="choose(row.id, $event)">
          <option value="">跟随默认</option>
          <option v-if="missing(row.id)" disabled :value="selected(row.id)">指定模型不可用，请检查连接或重新选择</option>
          <option v-for="m in targets" :key="m.key" :value="m.key">{{ m.label }}</option>
        </select>
      </label>
    </div>
    <p v-if="routing.errors[feature]" role="alert" class="ais-feedback is-error">{{ routing.errors[feature] }}</p>
    <p v-else class="ais-muted">当前文本模型：{{ effective?.label }}。会话或规则中固定的模型优先。</p>
    <AiPlanUsage v-if="usesPlan(profiles, ...roles.map(r => routing.effective[r.id]?.profile_id))" label="已选 ChatGPT 套餐 · 管理用量 ↗" />
    <template v-for="role in roles.slice(1)" :key="role.id">
      <p v-if="routing.errors[role.id]" role="alert" class="ais-feedback is-error">{{ role.label }} · {{ routing.errors[role.id] }}</p>
    </template>
    <hr />
    <div class="ais-line">
      <h4>内容外发授权 · {{ detail.label }}</h4>
      <select v-model="account" aria-label="授权及测试账号" :class="{ 'privacy-blur': privacyMode }">
        <option value="">选择微信账号</option>
        <option v-for="id in accounts.accounts" :key="id" :value="id">{{ id }}</option>
      </select>
    </div>
    <p>{{ detail.disclosure }}。{{ detail.vision ? '图片理解还会发送图片或扫描页。' : '' }}授权仅限此微信账号、功能和接收方，不包含微信发送权限。</p>
    <p v-if="accounts.error || error" role="alert" class="ais-feedback is-error">{{ accounts.error || error }}</p>
    <p v-if="!account" class="ais-muted">请先选择微信账号，授权与测试不会读取聊天记录。</p>
    <template v-if="access">
      <div v-for="item in recipients" :key="item.id" class="ais-line ais-recipient">
        <div><b>{{ item.name }}</b> · {{ item.recipient }}
          <p class="ais-muted">{{ item.restriction || (item.plan ? '使用 ChatGPT 套餐额度' : item.loopback ? '本机接口可能转发至云端并计费' : '云端服务可能收费') }}</p>
        </div>
        <button v-if="item.granted" :disabled="saving" @click="revoke(item)">撤销授权</button>
        <button v-else :disabled="saving || !!item.restriction" @click="allow(item)">确认授权</button>
      </div>
      <div v-if="access.paused" class="ais-line">
        <b>新任务已暂停，旧任务需单独确认。</b>
        <button :disabled="saving" @click="resume">恢复新任务</button>
      </div>
    </template>
    <details ref="trialPanel">
      <summary>测试连接与识别效果</summary>
      <p class="ais-muted">仅在点击测试时调用模型。测试文本不会写入正式标签、画像或分析历史。</p>
      <div class="ais-line">
        <select v-model="testKey" :title="testKey ? connection?.label : undefined" aria-label="选择测试模型">
          <option value="">按上方功能设置分别测试</option>
          <option v-if="testKey && !connection" :value="testKey" disabled>所选模型不可用</option>
          <option v-for="m in targets" :key="m.key" :value="m.key">{{ m.label }}</option>
        </select>
        <label class="ais-manual"><input v-model="image" type="checkbox" /> 测试图片</label>
        <button :disabled="!account || !connection || testing" @click="test('connection')">测试连接</button>
      </div>
      <p v-if="!testKey" class="ais-muted">连接：{{ connection?.label || routing.errors.connection }} · 识别：{{ trial?.label || routing.errors.trial }}</p>
      <AiPlanUsage v-if="connection?.profile.provider === 'chatgpt' || trial?.profile.provider === 'chatgpt'" />
      <label>识别效果测试
        <textarea :class="{ 'privacy-blur': privacyMode }" v-model="text" maxlength="4000" rows="3" aria-label="测试文本"></textarea>
      </label>
      <div class="ais-line">
        <button @click="text = sample">使用虚构消息</button>
        <button v-if="testing" @click="cancelTest">取消测试</button>
        <button class="ais-primary" :disabled="!account || !trial || !text.trim() || testing" @click="test('trial')">测试识别</button>
      </div>
      <p v-if="testError" role="alert" class="ais-feedback is-error">{{ testError }}</p>
      <p v-if="testing" role="status">正在验证本次请求…</p>
      <p v-if="cancelled" role="status">本次测试已取消，已发出的请求可能产生用量。</p>
      <section v-if="result" :class="{ 'privacy-blur': privacyMode }" role="status" class="ais-test-result">
        <b>{{ result.target }} · {{ result.message || '返回格式有效，准确性请对照原文判断' }}</b>
        <template v-if="result.label">
          <p>{{ result.text }}</p>
          <p>情绪：{{ result.label.emotion ?? '无法判断' }}　意图：{{ result.label.intent ?? '无法判断' }}</p>
          <p>理由：{{ result.label.reason }}</p>
        </template>
      </section>
    </details>
    <AiWaitingTasks v-if="account" :privacy-mode="privacyMode" :key="account" :account="account" :version="routing.version" />
  </div>
</template>
<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { allowRecipient, approveModels, notifyModels, permissionsFor, savedTargets, targetKey, usesPlan } from '../lib/ai-routing'
import { useApplicationAccountsStore } from '../stores/applicationAccounts'
import AiPlanUsage from './AiPlanUsage.vue'
import AiWaitingTasks from './AiWaitingTasks.vue'

const props = defineProps({ profiles: Array, routing: Object, busy: Boolean, privacyMode: Boolean })
const emit = defineEmits(['change', 'tested'])
const { request } = useAiApi()
const accounts = useApplicationAccountsStore()
const account = ref(''), feature = ref('agent')
const detail = computed(() => props.routing.features[feature.value])
const targets = computed(() => savedTargets(props.profiles))
function selected(key) {
  const binding = props.routing.bindings[key]
  if (!binding) return ''
  const id = targetKey(binding)
  const target = targets.value.find(t => t.key === id)
  return target && target.choice.revision === binding.revision ? id : 'unavailable'
}
const targetLabel = key => targets.value.find(t => t.key === (selected(key) || targetKey(props.routing.effective[key])))?.label
const missing = key => selected(key) === 'unavailable'
const effective = computed(() => targets.value.find(t => t.key === targetKey(props.routing.effective[feature.value])))
const defaults = [
  { id: 'default', label: '默认文本', empty: '未设置' },
  { id: 'vision', label: '默认视觉', empty: '使用该功能的文本模型' },
  { id: 'review', label: '默认审查', empty: '未设置（必须独立）' },
]
const roles = computed(() => [
  { id: feature.value, label: '文本模型' },
  ...(detail.value.vision ? [{ id: feature.value + '.vision', label: '图片理解' }] : []),
  ...(detail.value.review ? [{ id: feature.value + '.review', label: '独立审查' }] : []),
])
function choose(id, event) {
  const key = event.target.value
  event.target.value = selected(id)
  emit('change', { bindings: { [id]: key ? targets.value.find(m => m.key === key).choice : null } })
}
const access = ref(null), error = ref(''), saving = ref(false)
const recipients = computed(() => {
  const rows = new Map(access.value.targets.map(t => [t.id, t]))
  for (const grant of access.value.grants) {
    if (!rows.has(grant.id)) rows.set(grant.id, { ...grant, granted: true, name: '原服务' })
  }
  return [...rows.values()]
})
let version = 0
async function load() {
  const ticket = ++version
  access.value = null; error.value = ''
  if (!account.value) return
  try {
    const result = await permissionsFor(request, account.value, feature.value)
    if (ticket === version) access.value = result
  } catch (cause) { if (ticket === version) error.value = cause.message }
}
async function edit(operation) {
  const ticket = version
  saving.value = true
  try { await operation() }
  catch (cause) { if (ticket === version) error.value = cause.message }
  finally { saving.value = false }
}
const allow = item => edit(() => allowRecipient(request, item))
const revoke = item => edit(async () => {
  await request('/permissions/' + item.id, { method: 'DELETE', query: { account: account.value } })
  notifyModels('permissions')
})
const resume = () => edit(async () => {
  await request('/resume', { method: 'POST', body: { account: account.value, feature: feature.value, version: props.routing.version } })
  notifyModels('permissions')
})
watch([account, feature, () => props.routing], load, { flush: 'sync' })
watch(() => accounts.selectedAccount, next => { account.value = next })
watch(targets, list => {
  if (testKey.value && !list.some(t => t.key === testKey.value)) {
    const failure = testError.value
    resetTest()
    testError.value = failure || '所选测试模型不可用，请检查连接或重新选择。'
  }
})
onMounted(async () => {
  window.addEventListener('xwechat:ai-permissions-changed', load)
  if (await accounts.ensureLoaded() && !account.value) account.value = accounts.selectedAccount
})

const sample = '你还知道回来啊，我都等你两个小时了。'
const text = ref(sample), testKey = ref(''), image = ref(false), testing = ref(false), result = ref(null), testError = ref('')
const trialPanel = ref(null), cancelled = ref(false)
const target = kind => targets.value.find(t => t.key === (testKey.value || targetKey(props.routing.effective[kind])))
const connection = computed(() => target('connection'))
const trial = computed(() => target('trial'))
let controller
function resetTest() {
  controller?.abort()
  controller = null
  cancelled.value = false
  result.value = null; testError.value = ''; testing.value = false
}
function cancelTest() {
  resetTest()
  cancelled.value = true
  emit('tested')
}
watch([text, account, testKey, image], resetTest, { flush: 'sync' })
watch(() => props.routing, (next, previous) => {
  // A failed plan call can disable its own model. Keep that failure through the status refresh.
  if (!testError.value || next.version !== previous.version) resetTest()
}, { flush: 'sync' })
async function test(kind) {
  resetTest()
  const operation = controller = new AbortController()
  const current = () => controller === operation
  const model = target(kind)
  const selected_model = testKey.value ? model.choice : props.routing.effective[kind]
  const owner = account.value
  testing.value = true
  try {
    if (!await approveModels(request, owner, kind, [selected_model], current)) return
    const body = { account: owner, selected_model, follow: !testKey.value, ...(kind === 'trial' ? { text: text.value } : { image: image.value }) }
    const value = await request(kind === 'trial' ? '/test/recognition' : '/test', { method: 'POST', body, signal: operation.signal })
    if (!current()) return
    if (value.profile_id !== selected_model.profile_id || value.model !== selected_model.model_id ||
        value.account !== owner || value.revision !== selected_model.revision ||
        (kind === 'trial' && (value.text !== body.text || !value.label))) throw new Error('测试结果与本次请求不一致。')
    result.value = { ...value, target: model.label }
  } catch (cause) { if (current()) testError.value = cause.message }
  finally {
    if (current()) {
      testing.value = false
      if (testError.value && model.profile.provider === 'chatgpt') notifyModels()
      else {
        emit('tested')
        if (feature.value === kind) void load()
      }
    }
  }
}
async function openTest(profile) {
  trialPanel.value.open = true
  testKey.value = targetKey({ profile_id: profile.id, model_id: profile.model })
  await nextTick()
  trialPanel.value.querySelector('select').focus()
}
defineExpose({ openTest })
onBeforeUnmount(() => {
  window.removeEventListener('xwechat:ai-permissions-changed', load)
  version++; resetTest()
})
</script>
