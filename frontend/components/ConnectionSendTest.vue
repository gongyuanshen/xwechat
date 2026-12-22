<template>
  <section class="send-test" aria-label="测试发送" :aria-busy="!!busy">
    <strong>实发回执 · <span role="status" data-testid="connection-receipt">{{ label }}</span></strong>
    <p v-if="diagnostic" role="alert">{{ diagnostic }}</p>
    <p v-if="notice" role="status" class="notice" data-testid="connection-receipt-notice">{{ notice }}</p>
    <p v-if="intent && !finished && !busy">请在微信中核对原消息。这里只能查询原请求，不会重发。</p>
    <div v-if="preview || intent" class="preview">
      <p>当前账号　<bdi>{{ account }}</bdi></p>
      <p>固定目标　文件传输助手（filehelper）</p>
      <p>完整文字　{{ content }}</p>
      <small v-if="intent && !preview">原生文字通道 · 请求编号 {{ intent }}</small>
      <small v-if="pendingOperation && !preview"> · 台账操作编号 {{ pendingOperation.operationId }}</small>
    </div>
    <div
      v-if="state === 'needs_review' && ledgerMissing && intent && !storageError"
      class="recovery-box"
      role="region"
      aria-label="清除本机卡住记录"
      data-testid="connection-stuck-recovery"
    >
      <template v-if="!confirmClearStuck">
        <p>若已在微信文件传输助手核实该消息未发出，可手动清除本机卡住的测试记录（不会自动重发）。</p>
        <div class="flex flex-wrap gap-2">
          <button
            type="button"
            class="danger"
            data-testid="connection-clear-stuck-start"
            :disabled="!!busy"
            @click="confirmClearStuck = true"
          >我已确认未发出，清除本机卡住记录</button>
        </div>
      </template>
      <template v-else>
        <p data-testid="connection-clear-stuck-confirm-text">
          请再次确认：已在微信文件传输助手核实该消息未发出。此操作仅清除本机卡住的请求编号，不会重发消息。
        </p>
        <div class="flex flex-wrap gap-2">
          <button
            type="button"
            class="danger"
            data-testid="connection-clear-stuck-confirm"
            :disabled="!!busy"
            @click="confirmClearStuckRecord"
          >确认清除本机卡住记录</button>
          <button
            type="button"
            data-testid="connection-clear-stuck-cancel"
            :disabled="!!busy"
            @click="confirmClearStuck = false"
          >取消</button>
        </div>
      </template>
    </div>
    <div
      v-else-if="state === 'needs_review' && pendingOperation && intent && !storageError"
      class="recovery-box"
      role="region"
      aria-label="发送结果人工核销"
      data-testid="connection-receipt-review"
    >
      <p v-if="pendingOperation.reviewable">
        已在服务端找到待核实发送台账（操作编号 {{ pendingOperation.operationId }}）。请先在微信文件传输助手核实是否实际发出，再执行人工核销（不会自动重发）：
      </p>
      <p v-else>
        已在服务端找到发送台账（操作编号 {{ pendingOperation.operationId }}），请先核实通道状态并稍后重新核对原回执。
      </p>
      <div class="flex flex-wrap gap-2">
        <button
          v-if="pendingOperation.reviewable"
          type="button"
          class="primary"
          data-testid="connection-review-sent"
          :disabled="!!busy"
          @click="reconcile('observed_sent')"
        >我已在微信看到发出</button>
        <button
          v-if="pendingOperation.reviewable"
          type="button"
          data-testid="connection-review-not-sent"
          :disabled="!!busy"
          @click="reconcile('confirmed_not_sent')"
        >确认未发出</button>
        <button
          v-if="canOpenNativeSettings"
          type="button"
          data-testid="connection-open-native-settings"
          :disabled="!!busy"
          @click="openNativeChannelSettings"
        >前往设置 → AI 服务 → 原生发送通道</button>
      </div>
    </div>
    <div v-if="preview" class="flex flex-wrap gap-2">
      <button type="button" @click="preview = false">取消</button>
      <button type="button" class="primary" :disabled="checking || !!busy" @click="submit">确认发送一次</button>
    </div>
    <div v-else class="flex flex-wrap gap-2">
      <button v-if="!storageError && (!intent || finished)" type="button" :disabled="checking || !!busy"
        @click="startPreview">测试发送</button>
      <button v-if="intent || storageError" type="button" :disabled="!!busy" @click="restore">核对原回执</button>
    </div>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useApi } from '~/composables/useApi'
import { useSettingsDialog } from '~/composables/useSettingsDialog'
import { errorReferenceForCode } from '~/lib/error-reference'
import { generateIntentId, sha256Hex } from '~/utils/nativeSendHelpers'
import {
  confirmedReviewOperation,
  extractSendErrorMeta,
  isExplicitSendRejection,
  isImmediateSyncConfirmation,
  mapBackendStatusToReceiptState,
  SEND_RECEIPT_STATES
} from '~/utils/sendReceipt'

const props = defineProps({ account: { type: String, required: true }, checking: Boolean })
const emit = defineEmits(['submitting'])
const api = useApi()
function resolveSettingsDialog() {
  if (typeof globalThis.useSettingsDialog === 'function') return globalThis.useSettingsDialog()
  try {
    return useSettingsDialog()
  } catch (error) {
    if (error instanceof ReferenceError) return null
    throw error
  }
}

const settingsDialog = resolveSettingsDialog()
const owner = props.account, username = 'filehelper'
const content = '这是 xwechat 连接测试，仅用于核对发送回执。'
// The parent keys this component by account. Only the original intent ID survives a restart.
const key = 'xwechat.connection.native.filehelper.' + sha256Hex(owner)
const lifetime = new AbortController()
const signal = () => AbortSignal.any([lifetime.signal, AbortSignal.timeout(60000)])
const preview = ref(false), intent = ref(null), busy = ref(''), state = ref(''), diagnostic = ref(''), notice = ref(''), storageError = ref(false)
const ledgerMissing = ref(false), confirmClearStuck = ref(false), pendingOperation = ref(null)
const finished = computed(() => ['server_accepted', 'local_outgoing_observed', 'rejected', 'reviewed_sent', 'reviewed_not_sent'].includes(state.value))
const canOpenNativeSettings = computed(() => typeof settingsDialog?.openDialog === 'function')
const label = computed(() => {
  if (busy.value) return busy.value
  if (storageError.value) return '请求编号无法核对'
  if (!state.value) return '未测试'
  if (state.value === 'reviewed_sent') return '人工核对已发出'
  if (state.value === 'reviewed_not_sent') return '人工核对未发出'
  return SEND_RECEIPT_STATES[state.value].label
})

const ALLOWED_LEDGER_STATUSES = [
  'queued', 'submitted', 'not_attempted', 'outcome_unknown', 'needs_review', 'rejected',
  'server_accepted', 'local_outgoing_observed', 'reviewed_sent', 'reviewed_not_sent'
]

function report(stage, code) {
  const entry = errorReferenceForCode(code)
  diagnostic.value = stage + (entry ? ' · ' + entry.code + ' · ' + entry.title : ' · 未取得有效回执')
}

function buildPendingOperation(op) {
  const operationId = String(op?.operation_id || '').trim()
  if (!operationId) return null
  return {
    operationId,
    status: op.status,
    needsReview: Boolean(op.needs_review),
    reviewable: op.needs_review === true && (op.status === 'outcome_unknown' || op.status === 'needs_review')
  }
}

function classifyLedgerResponse(data, expectedIntent) {
  if (data?.status !== 'success' || !Array.isArray(data.operations)) return { kind: 'invalid' }
  if (data.total === 0 && data.operations.length === 0) return { kind: 'empty' }
  if (data.total !== 1 || data.operations.length !== 1) return { kind: 'invalid' }
  const op = data.operations[0]
  if (
    op?.account !== owner
    || op.username !== username
    || op.intent_id !== expectedIntent
    || typeof op.operation_id !== 'string'
    || !op.operation_id.trim()
    || typeof op.needs_review !== 'boolean'
    || typeof op.attempted !== 'boolean'
    || !ALLOWED_LEDGER_STATUSES.includes(op.status)
  ) {
    return { kind: 'invalid' }
  }
  if (['reviewed_sent', 'reviewed_not_sent'].includes(op.status)) {
    const resolution = op.status === 'reviewed_sent' ? 'observed_sent' : 'confirmed_not_sent'
    if (op.needs_review || op.review_resolution !== resolution) return { kind: 'invalid' }
    return { kind: 'resolved', nextState: op.status, op }
  }
  const mapped = mapBackendStatusToReceiptState({
    status: op.status,
    confirmation: op.confirmation,
    needsReview: op.needs_review,
    errorCode: op.error_code
  })
  if (
    (['server_accepted', 'local_outgoing_observed'].includes(mapped) && (!op.attempted || op.status !== mapped || op.confirmation !== mapped))
    || (mapped === 'rejected' && !['rejected', 'not_attempted'].includes(op.status))
  ) {
    return { kind: 'invalid' }
  }
  return { kind: 'resolved', nextState: mapped, op }
}

function clearLocalIntent(expectedId) {
  try {
    const current = localStorage.getItem(key)
    if (current !== null && current !== expectedId) return 'changed'
    if (current === expectedId) localStorage.removeItem(key)
  } catch {
    storageError.value = true
    diagnostic.value = '清除本机测试记录失败，请核对本地存储和微信中的原消息。'
    return 'error'
  }
  intent.value = null
  pendingOperation.value = null
  ledgerMissing.value = false
  confirmClearStuck.value = false
  return 'cleared'
}

function startPreview() {
  notice.value = ''
  preview.value = true
}

function openNativeChannelSettings() {
  if (!canOpenNativeSettings.value || busy.value) return
  settingsDialog.openDialog('auto-reply')
}

function confirmClearStuckRecord() {
  if (busy.value || !ledgerMissing.value || !confirmClearStuck.value || !intent.value) return
  const cleared = clearLocalIntent(intent.value)
  if (cleared === 'cleared') {
    state.value = ''
    diagnostic.value = ''
    notice.value = '已清除本机卡住记录，未发送任何消息。'
  } else if (cleared === 'changed') {
    void restore()
  }
}

async function reconcile(resolution) {
  if (busy.value || state.value !== 'needs_review' || !pendingOperation.value?.reviewable || !intent.value) return
  if (resolution !== 'observed_sent' && resolution !== 'confirmed_not_sent') return
  if (typeof api.reviewChatSendOperation !== 'function') {
    report('人工核销回执', '')
    return
  }
  const opId = pendingOperation.value.operationId
  const targetIntent = intent.value
  busy.value = '核销中'
  diagnostic.value = ''
  notice.value = ''
  try {
    const response = await api.reviewChatSendOperation(opId, { resolution })
    if (lifetime.signal.aborted) return
    const reviewed = confirmedReviewOperation(response, {
      account: owner,
      username,
      operationId: opId,
      intentId: targetIntent,
      resolution
    })
    state.value = reviewed.status
    pendingOperation.value = null
    ledgerMissing.value = false
    confirmClearStuck.value = false
    notice.value = resolution === 'observed_sent'
      ? '已核销为微信已发出，未重发消息。'
      : '已核销为确认未发出，未自动重发消息。'
  } catch (error) {
    if (lifetime.signal.aborted) return
    state.value = 'needs_review'
    report('人工核销回执', extractSendErrorMeta(error).code)
  } finally {
    busy.value = ''
  }
}

async function handleExplicitRejection(submittedIntent, stageLabel, code) {
  if (typeof api.listChatSendOperations !== 'function') {
    state.value = 'needs_review'
    report(stageLabel, code)
    return
  }
  busy.value = '查询中'
  try {
    const data = await api.listChatSendOperations({
      account: owner,
      username,
      intent_id: submittedIntent,
      limit: 1,
      signal: signal()
    })
    if (lifetime.signal.aborted) return
    const result = classifyLedgerResponse(data, submittedIntent)
    if (result.kind === 'empty') {
      const cleared = clearLocalIntent(submittedIntent)
      if (cleared === 'cleared') {
        state.value = 'rejected'
        report(stageLabel, code)
      } else if (cleared === 'changed') {
        state.value = 'needs_review'
        report('核对原回执', '')
      }
      return
    }
    if (result.kind === 'resolved') {
      state.value = result.nextState
      if (result.nextState === 'needs_review') {
        pendingOperation.value = buildPendingOperation(result.op)
        report('核对原回执', String(result.op.error_code || code || ''))
      } else if (result.nextState === 'rejected') {
        report(stageLabel, String(result.op.error_code || code || ''))
      } else if (result.op.error_code) {
        report('核对原回执', String(result.op.error_code))
      }
      return
    }
    state.value = 'needs_review'
    report(stageLabel, code)
  } catch {
    if (lifetime.signal.aborted) return
    state.value = 'needs_review'
    report(stageLabel, code)
  }
}

async function restore() {
  if (busy.value) return
  diagnostic.value = ''
  notice.value = ''
  storageError.value = false
  state.value = ''
  ledgerMissing.value = false
  confirmClearStuck.value = false
  pendingOperation.value = null
  try {
    const saved = localStorage.getItem(key)
    if (saved === null && intent.value === null) return
    if (!saved || !/^connection-native-[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/.test(saved)) throw new Error('请求编号已丢失或损坏')
    intent.value = saved
  } catch {
    storageError.value = true
    diagnostic.value = '读取本机测试记录失败，请核对本地存储和微信中的原消息。'
    return
  }
  const targetIntent = intent.value
  busy.value = '查询中'
  try {
    const data = await api.listChatSendOperations({ account: owner, username, intent_id: targetIntent, limit: 1, signal: signal() })
    if (lifetime.signal.aborted) return
    const result = classifyLedgerResponse(data, targetIntent)
    if (result.kind === 'empty') {
      state.value = 'needs_review'
      ledgerMissing.value = true
      diagnostic.value = '服务端未找到发送台账，请先在微信文件传输助手核实是否实际发出'
      return
    }
    if (result.kind !== 'resolved') {
      throw new Error('没有找到唯一匹配的原生文字回执')
    }
    state.value = result.nextState
    if (result.nextState === 'needs_review') {
      pendingOperation.value = buildPendingOperation(result.op)
      report('核对原回执', String(result.op.error_code || ''))
    } else if (result.op.error_code) {
      report('核对原回执', String(result.op.error_code))
    }
  } catch (error) {
    if (lifetime.signal.aborted) return
    state.value = 'needs_review'
    report('查询原回执', extractSendErrorMeta(error).code)
  } finally { busy.value = '' }
}

async function submit() {
  if (busy.value || !preview.value || props.checking || storageError.value || (intent.value && !finished.value)) return
  preview.value = false
  try {
    if (localStorage.getItem(key) !== intent.value) return await restore()
    const id = 'connection-native-' + generateIntentId()
    localStorage.setItem(key, id)
    intent.value = id
  } catch {
    storageError.value = true
    diagnostic.value = '保存请求编号失败，未提交消息。请核对本地存储。'
    return
  }
  const submittedIntent = intent.value
  busy.value = '提交中'
  emit('submitting', true)
  state.value = diagnostic.value = notice.value = ''
  ledgerMissing.value = false
  confirmClearStuck.value = false
  pendingOperation.value = null
  try {
    const receipt = await api.sendChatMessage({ account: owner, username, content, intent_id: submittedIntent, signal: signal() })
    if (lifetime.signal.aborted) return
    if (!isImmediateSyncConfirmation(receipt) || receipt.account !== owner || receipt.session !== username ||
        receipt.intent_id !== submittedIntent || receipt.content_length !== content.length || !receipt.operation_id) {
      throw new Error('发送回执与原请求不一致')
    }
    state.value = receipt.status
  } catch (error) {
    if (lifetime.signal.aborted) return
    const meta = extractSendErrorMeta(error)
    const stageLabel = meta.stage.startsWith('receipt.') ? '等待原生回执' : '提交文字消息'
    if (!meta.needsReview && isExplicitSendRejection(error)) {
      await handleExplicitRejection(submittedIntent, stageLabel, meta.code)
    } else {
      state.value = 'needs_review'
      report(stageLabel, meta.code)
    }
  } finally {
    busy.value = ''
    if (!lifetime.signal.aborted) emit('submitting', false)
  }
}

onMounted(restore)
onBeforeUnmount(() => { lifetime.abort(); emit('submitting', false) })
</script>

<style scoped>
.send-test { display:grid; width:100%; min-width:0; gap:.65rem; border-top:1px solid var(--app-border); padding-top:.8rem; font-size:.875rem; overflow-wrap:anywhere }
.preview { background:var(--app-surface-soft); border-radius:.5rem; padding:.7rem; line-height:1.8 }
.recovery-box { display:grid; gap:.5rem; border:1px solid var(--app-border); border-radius:.5rem; background:var(--app-surface-soft); padding:.7rem; line-height:1.6 }
.recovery-box p { margin:0 }
small,p { color:var(--app-text-secondary) }
.notice { color:var(--app-accent) }
[role=alert] { color:var(--danger-color,#b91c1c) }
button { border:1px solid var(--app-border); border-radius:.4rem; padding:.4rem .65rem; background:var(--app-surface-soft) }
button:enabled:hover { border-color:var(--app-accent) }
button:disabled { opacity:.5 }
button.primary { color:var(--chat-input-bg); background:var(--chat-accent) }
button.danger { border-color:var(--danger-color,#b91c1c); color:var(--danger-color,#b91c1c) }
</style>
