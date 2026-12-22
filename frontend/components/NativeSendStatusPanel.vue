<template>
  <section
    class="native-send-panel"
    data-testid="native-send-status-panel"
    :aria-busy="loading || probing"
    aria-label="原生发送通道状态"
  >
    <div class="nsp-heading">
      <div>
        <h4>原生发送通道</h4>
        <p>使用短生命周期 Frida 原生注入向微信后台发送文字、引用、群 @ 及通过好友验证。</p>
      </div>
      <span
        class="nsp-badge"
        :class="statusBadgeClass"
        data-testid="native-send-summary-badge"
      >{{ statusBadgeLabel }}</span>
    </div>

    <p v-if="loading && !status" class="nsp-muted" role="status">正在读取原生发送通道状态…</p>
    <p v-if="error" class="ais-feedback is-error" role="alert" data-testid="native-send-error">{{ error }}</p>
    <p v-if="notice" class="ais-feedback is-success" role="status" data-testid="native-send-notice">{{ notice }}</p>

    <div v-if="status" class="nsp-status-card" data-testid="native-send-status-card">
      <dl class="nsp-grid">
        <div class="nsp-item">
          <dt>微信客户端</dt>
          <dd data-testid="native-send-process">
            {{ processText }}
          </dd>
        </div>
        <div class="nsp-item">
          <dt>微信版本</dt>
          <dd class="ais-mono" data-testid="native-send-version">
            {{ status.native.wechat_version || '未检测到' }}
          </dd>
        </div>
        <div class="nsp-item">
          <dt>ABI 适配</dt>
          <dd data-testid="native-send-abi">
            {{ abiStatusLabel(status.native.abi_status) }}
          </dd>
        </div>
        <div class="nsp-item">
          <dt>账号匹配</dt>
          <dd data-testid="native-send-account-match">
            {{ accountMatchText }}
          </dd>
        </div>
        <div class="nsp-item">
          <dt>进程隔离</dt>
          <dd
            :class="{ 'is-danger': status.native.quarantined }"
            data-testid="native-send-quarantined"
          >
            {{ status.native.quarantined ? '已隔离（需重启微信后恢复）' : '正常' }}
          </dd>
        </div>
      </dl>

      <div class="nsp-capabilities" data-testid="native-send-capabilities">
        <span class="nsp-cap-label">支持能力</span>
        <div class="nsp-cap-list">
          <span
            v-for="cap in capabilities"
            :key="cap.key"
            class="nsp-cap-pill"
            :class="cap.enabled ? 'is-enabled' : 'is-disabled'"
            :data-testid="`native-cap-${cap.key}`"
          >{{ cap.label }}：{{ cap.enabled ? '可用' : '不可用' }}</span>
        </div>
      </div>

      <p v-if="statusDetail" class="nsp-detail" data-testid="native-send-detail">
        {{ statusDetail }}
      </p>
    </div>

    <div class="nsp-actions">
      <button
        type="button"
        class="ais-primary"
        :disabled="loading || probing || !account"
        :aria-busy="probing"
        data-testid="native-send-probe-btn"
        @click="readStatus(true)"
      >
        {{ !account ? '请先选择资料账号' : probing ? '正在检测通道…' : '检测原生发送通道（不发消息）' }}
      </button>
      <button
        type="button"
        :disabled="loading || probing"
        data-testid="native-send-refresh-btn"
        @click="readStatus(false)"
      >
        {{ loading ? '刷新中…' : '刷新状态' }}
      </button>
    </div>

    <div class="nsp-risk-notice" data-testid="native-send-risk-notice">
      <strong>风险与限制说明</strong>
      <ul>
        <li>当前版本采用短生命周期 Frida 原生注入（执行发送或自检后立即卸载并分离），不提供免注入回退；进程注入存在账号受限或微信客户端异常风险，请谨慎使用。</li>
        <li>原生注入发送暂不支持图片与文件，请直接在微信客户端发送。</li>
        <li>若消息发送或好友通过返回结果未知（<code>outcome_unknown</code>），系统绝不会自动重发，请先在微信客户端人工核对。</li>
        <li>若会话卸载失败触发进程隔离，需重启微信客户端后方可恢复。</li>
      </ul>
    </div>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useChatAccountsStore } from '~/stores/chatAccounts'
import { sendConnectionEvidence } from '~/utils/connectionWizard'

const props = defineProps({
  api: { type: Object, default: null },
  account: { type: String, default: undefined },
})

const emit = defineEmits(['status-change'])

const api = props.api || useApi()
const accountStore = props.account === undefined ? useChatAccountsStore() : null
const account = computed(() => (
  props.account === undefined
    ? String(accountStore?.selectedAccount || '').trim()
    : String(props.account || '').trim()
))

const report = ref(null)
const status = computed(() => report.value?.payload ?? null)
const channelReady = computed(() => !!account.value && report.value?.evidence.status === 'done')
const statusDetail = computed(() => {
  if (!account.value) return '未选择资料账号，尚未核对通道归属。'
  if (status.value.native.ready && !channelReady.value) return report.value.evidence.subtitle
  return status.value.native.detail
})
const loading = ref(false)
const probing = ref(false)
const error = ref('')
const notice = ref('')

let requestSeq = 0
let unmounted = false

const ABI_LABELS = {
  supported: '已适配',
  matched: '已匹配',
  verified: '已验证',
  resolved: '已解析',
  ready: '已就绪',
  ok: '已匹配',
  unsupported: '不支持当前版本',
  unverified: '校验失败',
  unavailable: '不可用',
  not_checked: '未检测',
  unknown: '未检测',
  pending: '待检测',
}

function abiStatusLabel(value) {
  const raw = String(value ?? '').trim()
  if (!raw) return '未检测'
  return ABI_LABELS[raw.toLowerCase()] || raw
}

function validateStatusPayload(payload) {
  if (!payload?.native) throw new Error('原生发送通道状态响应缺少 native 字段')
  const evidence = sendConnectionEvidence(payload)
  for (const field of ['can_quote', 'can_mention_members', 'can_send_group', 'can_accept_friend']) {
    if (typeof payload.native[field] !== 'boolean') throw new Error('原生发送通道能力字段无效：' + field)
  }
  return { payload, evidence }
}

function formatError(err, fallback) {
  const code = String(
    err?.code
    || err?.data?.code
    || (typeof err?.detail === 'object' ? err?.detail?.code : '')
    || ''
  ).trim()
  const rawMessage = err?.message
    || (typeof err?.detail === 'string' ? err.detail : err?.detail?.message || err?.detail?.detail)
    || err?.data?.detail
    || fallback
  const message = typeof rawMessage === 'object' ? JSON.stringify(rawMessage) : String(rawMessage || fallback)
  return code ? `${code}：${message}` : message
}

const statusBadgeLabel = computed(() => {
  if (probing.value) return '检测中…'
  if (loading.value && !status.value) return '加载中…'
  if (!status.value) return '未获取'
  if (status.value.native.quarantined) return '已隔离'
  if (channelReady.value) return '通道就绪'
  return '未就绪'
})

const statusBadgeClass = computed(() => {
  if (!status.value) return 'is-neutral'
  if (status.value.native.quarantined) return 'is-danger'
  if (channelReady.value) return 'is-ready'
  return 'is-warn'
})

const processText = computed(() => {
  if (!status.value) return '未检测'
  if (!status.value.running) return '未运行'
  const parts = ['运行中']
  if (status.value.pid) parts.push(`PID ${status.value.pid}`)
  if (status.value.window_found === false) parts.push('未找到主窗口')
  if (status.value.locked) parts.push('系统已锁屏')
  return parts.join(' · ')
})

const accountMatchText = computed(() => {
  if (!account.value) return '未选择账号'
  const matched = status.value?.native?.account_matched
  if (matched === true) return '已匹配'
  if (matched === false) return '未匹配'
  return '未检测'
})

const capabilities = computed(() => {
  const native = status.value.native
  const ready = channelReady.value
  return [
    { key: 'text', label: '文字', enabled: ready },
    { key: 'quote', label: '引用', enabled: ready && native.can_quote },
    { key: 'mention', label: '群@', enabled: ready && native.can_mention_members && native.can_send_group },
    { key: 'friend', label: '好友通过', enabled: ready && native.can_accept_friend },
  ]
})

function emitStatusChange() {
  emit('status-change', {
    status: status.value,
    loading: loading.value,
    probing: probing.value,
    error: error.value,
  })
}

async function readStatus(probe) {
  if (loading.value || probing.value || (probe && !account.value)) return
  const seq = ++requestSeq
  const currentAccount = account.value
  // A previous success cannot attest to a different request or a failed check.
  report.value = null
  loading.value = !probe
  probing.value = probe
  error.value = ''
  notice.value = ''
  emitStatusChange()
  try {
    const params = currentAccount ? { account: currentAccount } : {}
    const payload = await (probe ? api.probeNativeSend(params) : api.getChatSendStatus(params))
    if (unmounted || seq !== requestSeq || currentAccount !== account.value) return
    report.value = validateStatusPayload(payload)
    if (!probe) return
    if (payload.native.quarantined) {
      error.value = '当前微信进程已隔离，请重启微信客户端后重试。' + (payload.native.detail || '')
    } else if (!channelReady.value) {
      const reason = report.value.evidence.subtitle
      error.value = '通道未就绪：' + reason + (payload.native.detail && !payload.native.ready ? ' · ' + payload.native.detail : '')
    } else if (!payload.native.can_accept_friend) {
      error.value = '文字通道就绪，好友验证能力未确认。未发送任何消息。'
    } else {
      notice.value = '当前账号的通道自检已返回就绪（未发送任何消息，未通过好友申请）。'
    }
  } catch (failure) {
    if (unmounted || seq !== requestSeq || currentAccount !== account.value) return
    error.value = formatError(failure, probe ? '检测原生发送通道失败' : '读取原生发送通道状态失败')
  } finally {
    if (!unmounted && seq === requestSeq) {
      loading.value = false
      probing.value = false
      emitStatusChange()
    }
  }
}

watch(account, () => {
  probing.value = false
  loading.value = false
  void readStatus(false)
}, { flush: 'sync' })

onMounted(() => readStatus(false))

onBeforeUnmount(() => {
  unmounted = true
  requestSeq += 1
})
</script>

<style scoped>
.native-send-panel {
  display: grid;
  gap: 12px;
  margin-bottom: 18px;
  padding: 14px;
  border: 1px solid var(--ais-border);
  border-radius: 8px;
  background: var(--ais-bg);
}
.nsp-heading {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}
.nsp-heading h4 {
  font-size: 14px;
  font-weight: 650;
}
.nsp-heading p,
.nsp-muted {
  color: var(--ais-muted);
  font-size: 11px;
  line-height: 1.6;
  margin-top: 3px;
}
.nsp-badge {
  flex: none;
  border: 1px solid var(--ais-border);
  border-radius: 6px;
  padding: 3px 8px;
  font-size: 11px;
  font-weight: 600;
  white-space: nowrap;
}
.nsp-badge.is-ready {
  color: #087b47;
  background: #eff9f3;
  border-color: #bfe4ce;
}
.nsp-badge.is-warn {
  color: #9a6700;
  background: #fff8e6;
  border-color: #f3d796;
}
.nsp-badge.is-danger {
  color: #b33e37;
  background: #fff1ee;
  border-color: #f1c0b9;
}
.nsp-badge.is-neutral {
  color: var(--ais-muted);
  background: var(--ais-soft);
}
.nsp-status-card {
  display: grid;
  gap: 10px;
  padding: 12px;
  border: 1px solid var(--ais-border);
  border-radius: 7px;
  background: var(--ais-soft);
}
.nsp-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(145px, 1fr));
  gap: 8px 14px;
  margin: 0;
}
.nsp-item dt {
  font-size: 10px;
  color: var(--ais-muted);
}
.nsp-item dd {
  margin: 2px 0 0;
  font-size: 12px;
  font-weight: 550;
  color: var(--ais-text);
  overflow-wrap: anywhere;
}
.nsp-item dd.is-danger {
  color: #b33e37;
}
.nsp-capabilities {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  padding-top: 8px;
  border-top: 1px solid var(--ais-border);
}
.nsp-cap-label {
  font-size: 11px;
  color: var(--ais-muted);
}
.nsp-cap-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.nsp-cap-pill {
  padding: 2px 8px;
  border-radius: 999px;
  border: 1px solid var(--ais-border);
  font-size: 11px;
}
.nsp-cap-pill.is-enabled {
  color: #087b47;
  background: #eff9f3;
  border-color: #bfe4ce;
}
.nsp-cap-pill.is-disabled {
  color: var(--ais-muted);
  background: var(--ais-bg);
}
.nsp-detail {
  font-size: 11px;
  color: var(--ais-muted);
  overflow-wrap: anywhere;
}
.nsp-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}
.nsp-risk-notice {
  padding: 10px 12px;
  border: 1px solid var(--ais-border);
  border-radius: 6px;
  background: var(--ais-soft);
  font-size: 11px;
  line-height: 1.65;
  color: var(--ais-muted);
}
.nsp-risk-notice strong {
  display: block;
  margin-bottom: 4px;
  color: var(--ais-text);
  font-size: 11px;
}
.nsp-risk-notice ul {
  margin: 0;
  padding-left: 18px;
}
.nsp-risk-notice code {
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 10px;
}
html[data-theme="dark"] .nsp-badge.is-ready,
html[data-theme="dark"] .nsp-cap-pill.is-enabled {
  background: #173a2b;
  color: #65d29d;
  border-color: #2b5c43;
}
html[data-theme="dark"] .nsp-badge.is-warn {
  background: #3d3118;
  color: #f4cc6c;
  border-color: #6b5426;
}
html[data-theme="dark"] .nsp-badge.is-danger {
  background: #422b2b;
  color: #ffa59c;
  border-color: #6c3f3d;
}
html[data-theme="dark"] .nsp-item dd.is-danger {
  color: #ffa59c;
}
</style>
