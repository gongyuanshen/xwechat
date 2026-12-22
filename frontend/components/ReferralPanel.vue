<template>
  <section class="referrals" aria-label="好友转介绍" :aria-busy="!!busy">
    <header class="row">
      <h3>转介绍 · <bdi>{{ account }}</bdi></h3>
      <strong v-if="runtime && !error">{{ modes[runtime.mode] }}</strong>
      <button type="button" :disabled="!!busy" @click="sync()">刷新状态</button>
      <button v-if="runtime?.running" type="button" :disabled="!!busy" @click="sync('stop')">停止自动处理</button>
    </header>
    <p v-if="error" role="alert">{{ error }}。请刷新状态核对，不会自动重试。</p>
    <p v-else-if="!runtime" role="status">正在读取转介绍状态…</p>
    <p v-if="runtime?.error" role="alert">{{ runtime.error }}</p>
    <template v-if="runtime">
      <p>仅对指定介绍人近 7 天内推荐、身份唯一核实的申请自动通过，并加来源备注和标签。身份不清先起草核实消息，给新好友的首次问候也需逐条批准。</p>
      <template v-if="runtime.running">
        <p>介绍人：<bdi>{{ runtime.introducers.join('、') }}</bdi></p>
        <p v-if="runtime.profile">判断服务：<bdi>{{ runtime.profile.id }}</bdi> · 版本 {{ runtime.profile.revision }}</p>
        <p>收起面板后仍在运行。重启后需重新启用。</p>
      </template>
      <fieldset v-else :disabled="!!busy || !!error">
        <label>处理方式
          <select v-model="mode" @change="configure()">
            <option v-for="(text, key) in modes" :key="key" :value="key">{{ text }}</option>
          </select>
        </label>
        <template v-if="mode !== 'off'">
          <p v-if="busy === 'configure'" role="status">正在读取可选会话和服务…</p>
          <div v-else-if="configError" class="row">
            <p role="alert">{{ configError }}</p><button type="button" @click="configure(true)">重新加载</button>
          </div>
          <template v-else>
            <template v-if="mode === 'agent'">
              <ReplyModelSelect v-model="profile" :profiles="profiles" label="独立判断服务" />
              <p>所选模型会收到必要的推荐对话和申请信息。只有规则与模型都通过才会添加好友。</p>
            </template>
            <div>指定介绍人（{{ chosen.length }}/8）</div>
            <UiSelect label="指定介绍人" placeholder="逐位选择私聊联系人" searchable search-placeholder="搜索联系人或微信 ID"
              :disabled="!!busy || !!error || chosen.length >= 8" :options="options" @update:model-value="chosen.push($event)" />
            <div v-if="chosen.length" class="row">
              <button v-for="(id, i) in chosen" :key="id" type="button" :aria-label="'移除介绍人 ' + id" @click="chosen.splice(i, 1)">
                <bdi>{{ contacts.find(c => c.value === id)?.label || '当前会话不可用' }}（{{ id }}）</bdi> ×
              </button>
            </div>
            <p v-if="missing" role="alert">已保存的介绍人或服务已变化，请重新选择后再保存或启动。</p>
            <div class="row">
              <button type="button" :disabled="!validRule" @click="sync('save', { policy, revision: runtime.saved?.revision ?? 0 })">保存规则</button>
              <span v-if="runtime.saved">已保存第 {{ runtime.saved.revision }} 版 · 保存不会启动</span>
            </div>
            <details>
              <summary>试判好友申请</summary>
              <p>只按当前规则核对样例，不保存样例、不调用模型，也不处理真实申请。</p>
              <div class="row">
                <label>申请人微信号<input v-model.trim="sample.username" maxlength="256"></label>
                <label>申请人昵称<input v-model="sample.nickname" maxlength="128"></label>
              </div>
              <label>申请说明<input v-model="sample.verification" maxlength="1024"></label>
              <label v-for="name in chosen" :key="name">
                介绍人 {{ contactLabel(name) }} 的对话
                <textarea v-model="sample.chats[name]" rows="2" placeholder="每行一条，按申请前的时间顺序填写，留空可试判陌生人申请" />
              </label>
              <button type="button" :disabled="!chosen.length || !sample.username"
                @click="sync('trial', { policy, sample: { username: sample.username, nickname: sample.nickname, verification: sample.verification, conversations } })">试判</button>
              <div v-if="trial" role="status">
                <strong>{{ verdicts[trial.verdict] }}</strong>
                <p v-for="(reason, idx) in trial.reasons" :key="idx">{{ formatTrialReason(reason) }}</p>
                <p>下一步 · {{ trial.next_step }}</p>
              </div>
            </details>
            <div class="row">
              <button type="button" @click="detect">检测微信进程</button>
              <select v-if="bindings.length" v-model="binding" aria-label="微信进程绑定">
                <option :value="null">选择已识别账号的进程</option>
                <option v-for="w in bindings" :key="w.hwnd" :value="w">
                  {{ w.native_account_id }} · 进程 {{ w.pid }} · 句柄 {{ w.hwnd }}
                </option>
              </select>
              <p v-if="bindingError" role="alert">{{ bindingError }}</p>
            </div>
            <label class="check">
              <input v-model="confirmed" type="checkbox" :disabled="!ready">
              我确认当前登录账号与资料账号「{{ account }}」一致，允许本次运行按以上条件自动通过好友申请。
            </label>
            <button class="primary" type="button" :disabled="!ready || !confirmed" @click="start">启用转介绍</button>
          </template>
        </template>
      </fieldset>
      <h4>协调记录 · {{ runtime.items.length }}</h4>
      <p v-if="matterError" role="alert" data-testid="referral-matter-error">{{ matterError }}</p>
      <p v-else-if="matterNotice" role="status" data-testid="referral-matter-notice">{{ matterNotice }}</p>
      <ul v-if="runtime.items.length">
        <li v-for="item in runtime.items" :key="item.id">
          <div class="row">
            <strong>{{ states[item.state] }}</strong>
            <bdi>{{ item.nickname }}（{{ item.username }}）</bdi>
            <time>{{ new Date(item.updated_at * 1000).toLocaleString() }}</time>
          </div>
          <ol class="steps">
            <li>好友申请<strong>{{ item.accepted ? '已受理' : states[item.state] }}</strong></li>
            <li>首次问候<strong>{{ greetingLabel(item) }}</strong></li>
            <li>自动接待<strong>{{ item.accepted ? receptionLabel(item) : '尚未开始' }}</strong></li>
          </ol>
          <p v-if="item.introducer">介绍人：<bdi>{{ item.introducer }}</bdi></p>
          <p v-if="item.detail">{{ item.detail }}</p>
          <p v-if="item.state === 'manual'">请在好友验证列表中手动处理。</p>
          <template v-if="item.state === 'needs_review'">
            <p role="alert">操作结果不确定。请先在微信中人工核对，不会自动重试。</p>
            <p v-if="item.can_confirm_accepted">若已在微信中确认对方成为好友，可点击「已确认好友已通过」解锁自动接待；若未通过，请点击「已人工核对」核销。</p>
            <blockquote v-if="item.draft">{{ item.draft }}</blockquote>
          </template>
          <template v-if="isDraft(item)">
            <p>接收人：<bdi>{{ recipient(item) }}</bdi></p>
            <label v-if="editing?.id === item.id">首次问候<textarea v-model="editing.text" :disabled="!!busy" rows="3" maxlength="2000" /></label>
            <blockquote v-else>{{ item.draft }}</blockquote>
            <p v-if="!inScope(item)">需启用此介绍人的协调后才能批准。</p>
          </template>
          <div v-if="editing?.id === item.id" class="row">
            <button type="button" :disabled="!!busy || !!error || !editing.text.trim()" @click="decide(item, 'edit')">保存问候</button>
            <button type="button" :disabled="!!busy" @click="editing = null">取消编辑</button>
          </div>
          <div v-else class="row">
            <template v-if="item.state === 'icebreaker_draft'">
              <button type="button" :disabled="!!busy || !!error || !!editing" @click="editing = { id: item.id, revision: item.revision, text: item.draft }">编辑问候</button>
              <button type="button" :disabled="!!busy || !!error" @click="decide(item, 'skip')">跳过问候</button>
            </template>
            <button v-if="isDraft(item)" type="button" class="primary" :disabled="!!busy || !!error || !inScope(item)"
              @click="decide(item, 'approve')">批准并发送</button>
            <button v-if="item.accepted && item.state === 'needs_review'" type="button" :disabled="!!busy || !!error"
              @click="decide(item, 'receipt')">核对原问候回执</button>
            <button v-if="item.can_confirm_accepted" type="button" :disabled="!!busy || !!error"
              @click="decide(item, 'confirm_accepted')">已确认好友已通过</button>
            <button v-if="item.state === 'confirm_draft' || item.state === 'waiting' || item.state === 'needs_review'" type="button"
              :disabled="!!busy || !!error" @click="decide(item, 'dismiss')">
              {{ item.state === 'needs_review' ? '已人工核对' : '放弃协调' }}
            </button>
            <button
              v-if="canSaveMatter(item)"
              type="button"
              :disabled="!!busy || !!error || savingMatterId === item.id"
              data-testid="referral-save-matter-btn"
              @click="openSaveMatter(item)"
            >
              {{ savingMatterId === item.id ? '定位原消息…' : '存为事项' }}
            </button>
          </div>
          <div v-if="item.accepted" class="row">
            <button type="button" :disabled="!!busy || !!error" @click="setReception(item)">设置自动接待</button>
            <span>需另选此联系人并确认，问候不会开启接待。</span>
          </div>
        </li>
      </ul>
    </template>
    <MatterSaveDialog
      v-if="matterDraft"
      :account="matterDraft.account"
      :source="matterDraft.source"
      :title="matterDraft.title"
      :context-note="matterDraft.contextNote"
      @close="closeMatterDialog"
      @saved="onMatterSaved"
      @locked="close"
    />
  </section>
</template>

<script setup>
import { appConfirm } from '~/composables/useAppDialog'
import { computed, onBeforeUnmount, onDeactivated, onMounted, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { useApi as importedUseApi } from '~/composables/useApi'
import { useDesktopSuspended } from '~/composables/useDesktopSuspended'
import { useSettingsDialog } from '~/composables/useSettingsDialog'
import { usePrivacyStore } from '~/stores/privacy'
import { approveModels, configuredTarget } from '~/lib/ai-routing'
import MatterSaveDialog from './chat/MatterSaveDialog.vue'
import ReplyModelSelect from './chat/ReplyModelSelect.vue'
import UiSelect from './UiSelect.vue'
import { isAbortError } from '~/utils/abort'

const VALID_ANCHOR_RE = /^[^:]+:[^:]+:[1-9][0-9]*$/
const isValidAnchor = value => typeof value === 'string' && VALID_ANCHOR_RE.test(value.trim())
const isLockedError = err => Number(err?.status || err?.statusCode || err?.response?.status || 0) === 423

const props = defineProps({ account: { type: String, required: true }, owner: { type: String, required: true } })
const emit = defineEmits(['close'])
const api = useAiApi(), suspended = useDesktopSuspended(), settings = useSettingsDialog()
const { privacyMode } = storeToRefs(usePrivacyStore())
const getChatApi = () => (typeof globalThis.useApi === 'function' ? globalThis.useApi() : importedUseApi())
const canSaveMatter = item => ['confirm_draft', 'waiting', 'manual', 'needs_review'].includes(item.state)
const matterDraft = ref(null), savingMatterId = ref(''), matterError = ref(''), matterNotice = ref('')
let matterLookup = null, matterLookupSeq = 0
const modes = { off: '全手动', always: '按规则自动通过', agent: '规则通过后由模型判断' }
const states = {
  confirm_draft: '核实草稿', waiting: '等介绍人确认', accepting: '正在通过申请', icebreaker_draft: '首次问候草稿',
  sending: '正在发送', completed: '已完成', reviewed_sent: '已人工确认发出', dismissed: '已结束', manual: '转人工', needs_review: '待人工核对', skipped: '已跳过问候'
}
const greetings = {
  icebreaker_draft: '待批准', sending: '正在提交', completed: '已发出',
  reviewed_sent: '人工确认已发出', skipped: '已跳过', needs_review: '待核对', dismissed: '未发送/已核销'
}
const receptionStates = { off: '关闭', starting: '启动中', running: '运行中', paused: '已暂停', needs_review: '待核对' }
const editing = ref(null), reception = ref(null)
function greetingLabel(item) {
  if (!item.accepted) return '尚未开始'
  if (item.state === 'dismissed' && item.detail.includes('人工已核对发出')) return greetings.reviewed_sent
  return greetings[item.state]
}
function receptionLabel(item) {
  if (!reception.value) return '状态未读取'
  const session = reception.value.sessions.find(s => s.session_id === item.username)
  return session ? receptionStates[session.status] : '关闭'
}
function setReception(item) {
  settings.openDialog('auto-reply', { account: props.account, reply_stage: 'reception', session_id: item.username,
    reply_id: item.id, revision: item.revision })
}
watch(settings.open, (open, previous) => {
  if (previous && !open && runtime.value?.items.some(i => i.accepted)) sync()
})
const runtime = ref(null), busy = ref(''), error = ref(''), configError = ref(''), bindingError = ref('')
const routing = ref(null)
const mode = ref('off'), profiles = ref([]), profile = ref(null), confirmed = ref(false)
const contacts = ref([]), chosen = ref([]), bindings = ref([]), binding = ref(null)
const options = computed(() => contacts.value.filter(c => !chosen.value.includes(c.value)))
const trial = ref(null), sample = ref({ username: '', nickname: '', verification: '', chats: Object.create(null) })
const verdicts = { matched: '符合规则', verify: '需核实', manual: '转人工' }
const policy = computed(() => ({ mode: mode.value, introducers: chosen.value, profile: profile.value }))
const conversations = computed(() => Object.fromEntries(chosen.value.filter(id => sample.value.chats[id]?.trim())
  .map(id => [id, sample.value.chats[id].split(/\r?\n/).filter(text)])))
const missing = computed(() => chosen.value.some(id => !contacts.value.some(c => c.value === id)) ||
  (profile.value && !profiles.value.some(p => p.id === profile.value.id && p.revision === profile.value.revision)))
const validRule = computed(() => !missing.value && chosen.value.length && chosen.value.length <= 8 && !chosen.value.includes(props.owner))
const ready = computed(() => binding.value?.native_account_id === props.owner && validRule.value &&
  (mode.value === 'always' || (mode.value === 'agent' && (profile.value || routing.value?.effective.referral))))
watch([mode, profile, chosen, binding], () => { confirmed.value = false }, { deep: true })
watch([policy, sample], () => { trial.value = null }, { deep: true })

const isDraft = item => item.state === 'confirm_draft' || item.state === 'icebreaker_draft'
const recipient = item => item.state === 'confirm_draft' ? item.introducer : item.username
const inScope = item => runtime.value.running && runtime.value.introducers.includes(item.introducer)
function contactLabel(id) {
  const label = contacts.value.find(c => c.value === id)?.label
  if (!label) return id
  const dup = chosen.value.filter(other => contacts.value.find(c => c.value === other)?.label === label).length > 1
  return dup ? `${label}（${id}）` : label
}
function formatTrialReason(reason) {
  for (const id of chosen.value) {
    const label = contactLabel(id)
    if (label !== id && reason.startsWith(id + ' ')) return label + reason.slice(id.length)
  }
  return reason
}
const text = value => typeof value === 'string' && value.trim().length > 0
const privatePeer = name => text(name) && name !== props.owner && !name.includes('@') && name !== 'filehelper' && !name.startsWith('gh_')
const validProfile = p => text(p?.id) && Number.isInteger(p.revision) && p.revision > 0
const samePolicy = (result, requested) => result.mode === requested.mode && result.profile?.id === requested.profile?.id &&
  result.profile?.revision === requested.profile?.revision && (result.profile?.model_id ?? null) === (requested.profile?.model_id ?? null) &&
  result.introducers.length === requested.introducers.length && result.introducers.every(name => requested.introducers.includes(name))

function validate(data) {
  if (data?.account !== props.account) throw new Error('转介绍响应账号不一致')
  const saved = data.saved, rule = saved?.policy
  if (saved !== null && (saved?.account !== props.account || !Number.isInteger(saved.revision) || saved.revision < 1 ||
      !['always', 'agent'].includes(rule?.mode) || !Array.isArray(rule.introducers) || !rule.introducers.length ||
      rule.introducers.length > 8 || !rule.introducers.every(privatePeer) || new Set(rule.introducers).size !== rule.introducers.length ||
      (rule.profile !== null && (rule.mode !== 'agent' || !validProfile(rule.profile))))) throw new Error('已保存的转介绍规则无效')
  if (typeof data.running !== 'boolean' || !Object.hasOwn(modes, data.mode) || data.running !== (data.mode !== 'off') ||
      !Array.isArray(data.introducers) || !data.introducers.every(privatePeer) || data.running !== (data.introducers.length > 0) ||
      data.introducers.length > 8 || new Set(data.introducers).size !== data.introducers.length ||
      (data.mode === 'agent' ? data.profile !== null && !validProfile(data.profile) : data.profile !== null) ||
      (data.error !== null && typeof data.error !== 'string') || !Array.isArray(data.items) ||
      data.items.some(i => !text(i?.id) || !Number.isInteger(i.revision) || !text(i.username) || !Object.hasOwn(states, i.state) ||
        typeof i.accepted !== 'boolean' || (i.accepted && (!privatePeer(i.username) || !Object.hasOwn(greetings, i.state))) ||
        (['completed', 'reviewed_sent', 'skipped', 'icebreaker_draft'].includes(i.state) && !i.accepted) ||
        (i.can_confirm_accepted !== undefined && (typeof i.can_confirm_accepted !== 'boolean'
          || (i.can_confirm_accepted && (i.state !== 'needs_review' || i.accepted)))) ||
        !Number.isFinite(i.updated_at) || !['nickname', 'introducer', 'draft', 'detail'].every(k => typeof i[k] === 'string') ||
        (isDraft(i) && (!privatePeer(i.username) || !privatePeer(i.introducer) || i.introducer === i.username || !text(i.draft)))) ||
      new Set(data.items.map(i => i.id)).size !== data.items.length) {
    throw new Error('转介绍状态或记录格式无效')
  }
}

// This panel is keyed by account; a hidden, suspended or replaced panel owns no callbacks.
const lifetime = new AbortController()
const read = { retry: 0, signal: lifetime.signal, timeout: 12000 }
const query = '?account=' + encodeURIComponent(props.account)
let timer
function clearMatterState() {
  matterLookupSeq += 1
  matterLookup?.abort()
  matterLookup = null
  matterDraft.value = null
  savingMatterId.value = ''
  matterError.value = ''
  matterNotice.value = ''
}
function closeMatterDialog() {
  matterDraft.value = null
}
function onMatterSaved(saved) {
  matterDraft.value = null
  matterError.value = ''
  matterNotice.value = saved?.title ? `已保存事项：${saved.title}` : '已保存事项。'
}
function buildMatterDraft(item, source) {
  const applicant = item.nickname ? `${item.nickname}（${item.username}）` : item.username
  const prefix = item.state === 'manual' ? '人工处理好友申请' : item.state === 'needs_review' ? '人工核对转介绍' : '核实转介绍好友'
  const introducerPart = item.introducer ? ` · 介绍人：${contactLabel(item.introducer)}` : ''
  return {
    account: props.account,
    source,
    title: `${prefix} · ${applicant}`.slice(0, 200),
    contextNote: `来源：好友转介绍（${states[item.state]}）· ${applicant}${introducerPart}`,
  }
}
async function openSaveMatter(item) {
  if (busy.value || error.value || lifetime.signal.aborted || suspended.value || privacyMode.value || !canSaveMatter(item)) return
  const account = props.account
  matterLookupSeq += 1
  const token = matterLookupSeq
  matterLookup?.abort()
  matterLookup = null
  matterError.value = ''
  matterNotice.value = ''

  if (item.source && typeof item.source === 'object' && text(item.source.username) && isValidAnchor(item.source.anchor)) {
    matterDraft.value = buildMatterDraft(item, { username: item.source.username.trim(), anchor: item.source.anchor.trim() })
    return
  }
  const directUsername = String(item.introducer || item.username || '').trim()
  if (directUsername && isValidAnchor(item.source_anchor)) {
    matterDraft.value = buildMatterDraft(item, { username: directUsername, anchor: item.source_anchor.trim() })
    return
  }

  const rawCandidates = item.accepted ? [item.username, item.introducer] : [item.introducer, item.username]
  const candidates = [...new Set(rawCandidates.map(value => String(value || '').trim()).filter(Boolean))]
  if (!candidates.length) {
    matterError.value = '该好友申请暂无可绑定的聊天原消息，无法存为事项。'
    return
  }

  const controller = matterLookup = new AbortController()
  savingMatterId.value = item.id
  try {
    let resolved = null
    for (const chatUsername of candidates) {
      const resp = await getChatApi().listChatMessages({
        account, username: chatUsername, limit: 5, order: 'desc', signal: controller.signal,
      })
      if (token !== matterLookupSeq || controller.signal.aborted || lifetime.signal.aborted || suspended.value || privacyMode.value) {
        return
      }
      if ((resp?.account && resp.account !== account) || (resp?.username && resp.username !== chatUsername)) {
        throw new Error('关联会话消息响应与当前账号或会话不匹配，请重试。')
      }
      const match = (Array.isArray(resp?.messages) ? resp.messages : []).find(msg => isValidAnchor(msg?.id))
      if (match) {
        resolved = { username: chatUsername, anchor: match.id.trim() }
        break
      }
    }
    if (!resolved) {
      matterError.value = '该好友申请暂无可绑定的聊天原消息，无法存为事项。'
      return
    }
    matterDraft.value = buildMatterDraft(item, resolved)
  } catch (err) {
    if (token !== matterLookupSeq || isAbortError(err, controller) || lifetime.signal.aborted) return
    if (isLockedError(err)) {
      close()
      return
    }
    matterError.value = (typeof err?.data?.detail === 'string' && err.data.detail.trim()) || err?.message || '读取关联会话原消息失败，请稍后重试。'
  } finally {
    if (matterLookup === controller) matterLookup = null
    if (token === matterLookupSeq && savingMatterId.value === item.id) savingMatterId.value = ''
  }
}

function dispose() {
  clearTimeout(timer)
  clearMatterState()
  lifetime.abort()
}
function close() { dispose(); emit('close') }
watch([suspended, privacyMode], ([blocked, masked]) => { if (blocked || masked) close() }, { flush: 'sync' })
onDeactivated(close)
onBeforeUnmount(dispose)
onMounted(() => (suspended.value || privacyMode.value) ? close() : sync())

async function sync(action = '', body = {}) {
  if (busy.value || lifetime.signal.aborted || (error.value && action && action !== 'stop')) return
  clearTimeout(timer)
  busy.value = action || 'read'
  confirmed.value = false
  try {
    if (action === 'start' && body.mode === 'agent') {
      const choice = configuredTarget({ profiles: profiles.value, routing: routing.value }, 'referral', body.profile, '转介绍')
      if (!await approveModels(api.request, props.account, 'referral', [choice], () => !lifetime.signal.aborted)) return
    }
    const data = action
      ? await api.request('/referrals/' + action, { method: 'POST', body: { account: props.account, ...body }, retry: 0, signal: lifetime.signal })
      : await api.request('/referrals' + query, read)
    if (lifetime.signal.aborted) return
    if (action === 'trial') {
      if (data?.account !== props.account || !Object.hasOwn(verdicts, data.verdict) ||
          !Array.isArray(data.reasons) || !data.reasons.length || !data.reasons.every(text) || !text(data.next_step)) {
        throw new Error('试判结果与账号或规则不符')
      }
      trial.value = data
      return
    }
    validate(data)
    if (action === 'decision') {
      const before = runtime.value.items.find(i => i.id === body.id)
      if (!data.items.some(i => i.id === body.id && i.revision > body.revision && i.username === before.username &&
        i.introducer === before.introducer)) throw new Error('未收到本次操作对应的新记录')
    }
    if (action === 'start' && !samePolicy(data, body)) {
      throw new Error('启用结果与已确认的处理规则不一致')
    }
    if (action === 'stop' && data.running) throw new Error('转介绍仍在运行')
    if (action === 'save' && (data.running || data.saved?.revision !== body.revision + 1 ||
      !samePolicy(data.saved.policy, body.policy))) throw new Error('保存结果与本次规则不一致')
    const restore = !data.running && (!runtime.value || runtime.value.running || data.saved?.revision !== runtime.value.saved?.revision)
    runtime.value = data
    if (editing.value && !data.items.some(item => item.id === editing.value.id && item.revision === editing.value.revision)) editing.value = null
    error.value = ''
    reception.value = null
    if (data.items.some(i => i.accepted)) {
      const status = await api.request('/auto-reply/status' + query, read)
      if (lifetime.signal.aborted) return
      if (status?.account !== props.account || !Array.isArray(status.sessions) ||
          status.sessions.some(s => !text(s.session_id) || !Object.hasOwn(receptionStates, s.status))) throw new Error('自动接待状态与账号不符或格式无效')
      reception.value = status
    }
    if (restore && action !== 'save') {
      const saved = data.saved?.policy
      mode.value = saved ? saved.mode : 'off'
      profile.value = saved ? saved.profile : null
      chosen.value = saved ? [...saved.introducers] : []
      await configure(true)
    }
    if (data.running) timer = setTimeout(() => sync(), 5000)
  } catch (err) {
    if (!lifetime.signal.aborted) {
      if (isLockedError(err)) {
        close()
        return
      }
      error.value = (action ? '操作结果未确认：' : '状态未更新：') + err.message
    }
  } finally {
    busy.value = ''
  }
}

async function configure(keep = false) {
  if (!keep) { profile.value = null; chosen.value = [] }
  binding.value = null; bindings.value = []
  configError.value = bindingError.value = ''
  if (mode.value === 'off') return
  busy.value = 'configure'
  try {
    const chats = await api.request('/conversations' + query, read)
    if (lifetime.signal.aborted) return
    if (!Array.isArray(chats) || chats.some(c => !text(c?.username) || !text(c.name))) throw new Error('会话列表格式无效')
    contacts.value = chats.filter(c => !c.isGroup && privatePeer(c.username))
      .map(c => ({ value: c.username, label: c.name, description: c.username }))
    if (mode.value === 'agent') {
      const settings = await api.request('/settings', read)
      if (lifetime.signal.aborted) return
      if (!Array.isArray(settings?.profiles) || !settings.profiles.every(validProfile)) throw new Error('模型服务列表格式无效')
      profiles.value = settings.profiles
      routing.value = settings.routing
    }
  } catch (err) { if (!lifetime.signal.aborted) configError.value = err.message }
  finally { busy.value = '' }
}

async function detect() {
  binding.value = null; bindings.value = []; bindingError.value = ''
  busy.value = 'detect'
  try {
    const data = await api.request('/auto-reply/windows' + query, read)
    if (lifetime.signal.aborted) return
    if (!Array.isArray(data?.windows) || data.windows.some(w => typeof w?.native_account_id !== 'string' ||
      !Number.isInteger(w.pid) || w.pid <= 0 || !Number.isInteger(w.hwnd) || w.hwnd <= 0 ||
      !Number.isFinite(w.process_created_at) || w.process_created_at <= 0)) throw new Error('微信进程列表格式无效')
    bindings.value = data.windows.filter(w => w.native_account_id === props.owner)
    if (!bindings.value.length) bindingError.value = '未检测到与本账号一致的微信进程。请先到设置 → AI 服务 → 自动回复 → 原生发送通道核对当前登录账号和通道状态，再重新检测微信进程。'
  } catch (err) { if (!lifetime.signal.aborted) bindingError.value = err.message }
  finally { busy.value = '' }
}

function start() {
  if (!ready.value || !confirmed.value) return
  sync('start', { mode: mode.value, introducers: chosen.value, profile: profile.value, binding: binding.value, confirmed: true })
}

let confirmingDecision = false
async function decide(item, action) {
  if (busy.value || error.value || confirmingDecision) return
  const currentAccount = props.account
  confirmingDecision = true
  try {
    if (action === 'approve') {
      if (!isDraft(item) || !inScope(item) || !(await appConfirm('确认从「' + currentAccount + '」发给「' + recipient(item) + '」？\n\n' + item.draft))) return
    } else if (action === 'confirm_accepted') {
      if (!item.can_confirm_accepted || !(await appConfirm('已经在微信中确认「' + item.username + '」已成为好友？确认后不会重新提交通过申请或发送问候，仅解锁自动接待设置。'))) return
    } else if (action === 'dismiss' && !(await appConfirm(item.state === 'needs_review' ? '已经在微信中人工核对过这次操作？核销不会重试。' : '确认放弃这条转介绍协调？'))) return
    else if (action === 'skip' && !(await appConfirm('确认跳过给「' + item.username + '」的首次问候？不会发送消息。'))) return
  } finally {
    confirmingDecision = false
  }
  if (busy.value || error.value || lifetime.signal.aborted || props.account !== currentAccount) return
  sync('decision', { id: item.id, revision: item.revision, action, ...(action === 'edit' && { greeting: editing.value.text }) })
}
</script>

<style scoped>
.referrals { display:grid; gap:10px; padding:16px; border-bottom:1px solid var(--app-border); color:var(--app-text-primary); background:var(--app-surface-bg); font-size:13px; line-height:1.6; overflow-wrap:anywhere }
.row { display:flex; flex-wrap:wrap; align-items:center; gap:8px }
h3,h4 { font-weight:600; font-size:14px }
h3 { margin-right:auto }
p,time { color:var(--app-text-secondary) }
[role="alert"] { color:var(--danger-color,#b91c1c) }
fieldset,li { display:grid; gap:8px; min-width:0; padding:12px; border:1px solid var(--app-border); border-radius:8px }
li+li { margin-top:8px }
.steps { display:grid; grid-template-columns:repeat(auto-fit,minmax(110px,1fr)); gap:6px }
.steps li { padding:8px; margin:0; gap:2px; background:var(--app-surface-muted) }
label { display:grid; gap:4px }
.check { display:flex; align-items:baseline; gap:8px }
button,select,textarea,input:not([type=checkbox]) { justify-self:start; min-width:0; max-width:100%; padding:5px 10px; border:1px solid var(--app-border); border-radius:6px; color:inherit; background:var(--app-surface-bg) }
input:not([type=checkbox]),textarea { width:100% }
summary { cursor:pointer; font-weight:600 }
details > * + * { margin-top:8px }
button:enabled:hover { background:var(--app-surface-muted) }
button:disabled,select:disabled { opacity:.55 }
button.primary { background:var(--chat-accent); color:var(--chat-input-bg) }
button.primary:enabled:hover { background:var(--chat-accent-hover) }
blockquote { white-space:pre-wrap; padding:10px; border-radius:6px; background:var(--app-surface-muted) }
</style>
