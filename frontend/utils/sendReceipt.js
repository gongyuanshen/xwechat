// 7-state send receipt state machine, backend status mapping, and optimistic bubble reconciliation.

export const SEND_RECEIPT_STATES = Object.freeze({
  waiting_send: Object.freeze({
    key: 'waiting_send',
    label: '等待发送',
    tone: 'pending',
    description: '已生成幂等意图 ID，正在进入原生发送队列'
  }),
  waiting_receipt: Object.freeze({
    key: 'waiting_receipt',
    label: '等待回执',
    tone: 'pending',
    description: '已调用原生发送通道，正在等待微信回执'
  }),
  waiting_confirm: Object.freeze({
    key: 'waiting_confirm',
    label: '等待确认',
    tone: 'info',
    description: '消息已进入微信本地队列（local_queued），等待服务端受理与快照确认'
  }),
  server_accepted: Object.freeze({
    key: 'server_accepted',
    label: '服务器已受理',
    tone: 'success',
    description: '微信服务端已确认受理（server_accepted）'
  }),
  local_outgoing_observed: Object.freeze({
    key: 'local_outgoing_observed',
    label: '已在微信发出',
    tone: 'success',
    description: '已在微信本地出站记录或人工核实中确认发出（local_outgoing_observed）'
  }),
  needs_review: Object.freeze({
    key: 'needs_review',
    label: '结果待核实',
    tone: 'warning',
    description: '消息已进入原生提交阶段但回执结果未明，已禁止自动重发，请先在微信客户端确认后再人工核销'
  }),
  rejected: Object.freeze({
    key: 'rejected',
    label: '发送被拒绝',
    tone: 'danger',
    description: '本次发送被微信拒绝或在提交前失败（未自动重发）'
  })
})

export function getReceiptStateMeta(stateKey) {
  return SEND_RECEIPT_STATES[stateKey] || SEND_RECEIPT_STATES.waiting_send
}

/**
 * Map a backend send receipt, ledger operation record, or error payload to one of the 7 receipt states.
 */
export function mapBackendStatusToReceiptState({
  status = '',
  confirmation = '',
  needsReview = false,
  errorCode = '',
  resolution = ''
} = {}) {
  const st = String(status || '').trim().toLowerCase()
  const conf = String(confirmation || '').trim().toLowerCase()
  const code = String(errorCode || '').trim().toUpperCase()

  if (needsReview || st === 'needs_review' || st === 'outcome_unknown') {
    return 'needs_review'
  }
  if (resolution === 'observed_sent' && st === 'reviewed_sent') return 'local_outgoing_observed'
  if (resolution === 'confirmed_not_sent' && st === 'reviewed_not_sent') return 'rejected'
  if (resolution || code === 'WECHAT_NATIVE_SEND_UNKNOWN') return 'needs_review'
  if (['server_accepted', 'local_outgoing_observed'].includes(conf) && ((st && st !== conf) || code)) {
    return 'needs_review'
  }
  if (st === 'reviewed_sent' || st === 'local_outgoing_observed' || conf === 'local_outgoing_observed') {
    return 'local_outgoing_observed'
  }
  if (st === 'server_accepted' || conf === 'server_accepted') {
    return 'server_accepted'
  }
  if (st === 'local_queued' || conf === 'local_queued') {
    return 'waiting_confirm'
  }
  if (st === 'reviewed_not_sent' || st === 'rejected' || st === 'not_attempted' || st === 'failed' || code) {
    return 'rejected'
  }
  if (st === 'submitted') {
    return 'waiting_receipt'
  }
  if (st === 'queued') {
    return 'waiting_send'
  }
  return 'waiting_receipt'
}

export function isImmediateSyncConfirmation(receipt) {
  return receipt?.success === true && !receipt.needs_review && !receipt.error_code
    && ['server_accepted', 'local_outgoing_observed'].includes(receipt.status)
    && receipt.confirmation === receipt.status
}

export function confirmedReviewOperation(response, { account, username, operationId, intentId, resolution }) {
  const op = response?.operation
  const expected = resolution === 'observed_sent' ? 'reviewed_sent' : 'reviewed_not_sent'
  if (response?.status !== 'success' || !op || op.operation_id !== operationId
      || typeof op.intent_id !== 'string' || !op.intent_id.trim()
      || op.account !== account || op.username !== username || (intentId && op.intent_id !== intentId)
      || op.status !== expected || op.review_resolution !== resolution || op.needs_review !== false) {
    throw new Error('人工核销未返回当前发送操作的确认回执')
  }
  return op
}

function readStructuredBoolean(err, key) {
  const candidates = [
    err?.[key],
    err?.data?.[key],
    typeof err?.detail === 'object' ? err?.detail?.[key] : undefined,
    typeof err?.data?.detail === 'object' ? err?.data?.detail?.[key] : undefined
  ]
  for (const value of candidates) {
    if (typeof value === 'boolean') return value
  }
  return null
}

function readStructuredString(err, key) {
  const candidates = [
    err?.[key],
    err?.data?.[key],
    typeof err?.detail === 'object' ? err?.detail?.[key] : undefined,
    typeof err?.data?.detail === 'object' ? err?.data?.detail?.[key] : undefined
  ]
  for (const value of candidates) {
    if (typeof value === 'string' && value.trim()) return value.trim()
  }
  return ''
}

export function isExplicitSendRejection(err) {
  if (isUnknownSendError(err)) return false
  const code = readStructuredString(err, 'code').toUpperCase()
  const attempted = readStructuredBoolean(err, 'submission_attempted')
  if (attempted === true && code !== 'WECHAT_NATIVE_SEND_REJECTED') return false
  if (attempted === false) return true
  if (readStructuredBoolean(err, 'ledger_persisted') === false) return true
  if (readStructuredString(err, 'status').toLowerCase() === 'not_attempted') return true
  const status = Number(err?.statusCode ?? err?.status ?? err?.response?.status)
  return status >= 400 && status < 500 && status !== 408 && status !== 499
}

export function isUnknownSendError(err) {
  const code = readStructuredString(err, 'code').toUpperCase()
  const detailNeedsReview = Boolean(
    err?.needs_review
    || err?.data?.needs_review
    || (typeof err?.detail === 'object' && err?.detail?.needs_review)
    || (typeof err?.data?.detail === 'object' && err?.data?.detail?.needs_review)
  )
  return detailNeedsReview || code === 'WECHAT_NATIVE_SEND_UNKNOWN' || code === 'WECHAT_FRIEND_OUTCOME_UNKNOWN'
}

export function extractSendErrorMeta(err, fallbackMessage = '发送消息失败') {
  const detailObj = typeof err?.detail === 'object' && err?.detail
    ? err.detail
    : (typeof err?.data?.detail === 'object' && err?.data?.detail ? err.data.detail : null)

  const code = String(
    err?.code
    || err?.data?.code
    || detailObj?.code
    || 'SEND_ERROR'
  ).trim()

  const rawMessage = err?.message
    || (typeof err?.detail === 'string' ? err.detail : detailObj?.message || detailObj?.detail)
    || (typeof err?.data?.detail === 'string' ? err.data.detail : '')
    || fallbackMessage

  const message = typeof rawMessage === 'object'
    ? String(rawMessage.message || rawMessage.detail || JSON.stringify(rawMessage))
    : String(rawMessage || fallbackMessage)

  const stage = String(err?.stage || detailObj?.stage || err?.data?.stage || '').trim()
  const operationId = String(err?.operation_id || detailObj?.operation_id || err?.data?.operation_id || '').trim()
  const intentId = String(err?.intent_id || detailObj?.intent_id || err?.data?.intent_id || '').trim()
  const needsReview = isUnknownSendError(err)

  return {
    code,
    message,
    stage,
    operationId,
    intentId,
    needsReview
  }
}

const normalizeComparableText = (value) => String(value ?? '').replace(/\r\n?/g, '\n').trim()

/**
 * Reconcile optimistic/pending outgoing messages against synced snapshot messages.
 *
 * - Never silently drops an unresolved `needs_review` item unless an exact `server_message_id` match appears.
 * - Matches confirmed/queued items by `server_message_id`, `local_id`, or recent outgoing identical text.
 * - Returns `{ remainingOptimistic, matchedReceiptsByMsgId }` so synced bubbles can display their green receipt badge
 *   without duplicating the bubble.
 */
export function reconcileOptimisticWithSynced(optimisticList, syncedMessages) {
  const pending = Array.isArray(optimisticList) ? optimisticList : []
  const synced = Array.isArray(syncedMessages) ? syncedMessages : []
  const matchedReceiptsByMsgId = new Map()
  const usedSyncedIds = new Set()
  const remainingOptimistic = []

  const syncedOutgoing = synced.filter((m) => !!m?.isSent && !m?._optimistic)

  for (const item of pending) {
    if (!item || typeof item !== 'object') continue
    const receiptState = String(item.receiptState || '')
    const isNeedsReview = receiptState === 'needs_review'
    const isRejected = receiptState === 'rejected'

    if (isRejected) {
      remainingOptimistic.push(item)
      continue
    }

    let matched = null
    const targetServerId = String(item.serverMessageId || item.serverIdStr || '').trim()
    const targetLocalId = Number(item.localId || 0)

    // 1. Exact match by serverMessageId (strongest proof — also reconciles needs_review if synced).
    if (targetServerId && targetServerId !== '0') {
      matched = syncedOutgoing.find((msg) => {
        const sid = String(msg.serverIdStr || msg.serverId || '').trim()
        return sid === targetServerId && !usedSyncedIds.has(String(msg.id || ''))
      }) || null
    }

    // 2. Match by localId for non-needs_review items.
    if (!matched && !isNeedsReview && targetLocalId > 0) {
      matched = syncedOutgoing.find((msg) => (
        Number(msg.localId || 0) === targetLocalId && !usedSyncedIds.has(String(msg.id || ''))
      )) || null
    }

    // 3. Fallback match by recent identical outgoing text for accepted/observed/waiting_confirm items.
    if (
      !matched
      && !isNeedsReview
      && ['waiting_confirm', 'server_accepted', 'local_outgoing_observed'].includes(receiptState)
    ) {
      const expectedText = normalizeComparableText(item.content)
      const sinceTs = Math.max(0, Number(item.createTime || 0) - 15)
      if (expectedText) {
        matched = syncedOutgoing.find((msg) => {
          if (usedSyncedIds.has(String(msg.id || ''))) return false
          if (Number(msg.createTime || 0) < sinceTs) return false
          return normalizeComparableText(msg.content) === expectedText
        }) || null
      }
    }

    if (matched) {
      const msgKey = String(matched.id || '')
      if (msgKey) usedSyncedIds.add(msgKey)
      matchedReceiptsByMsgId.set(msgKey, {
        receiptState: 'local_outgoing_observed',
        operationId: item.operationId || '',
        intentId: item.intentId || '',
        serverMessageId: String(matched.serverIdStr || item.serverMessageId || '').trim(),
        stage: item.stage || 'synced_snapshot',
        errorCode: '',
        errorMessage: '',
        reviewResolution: item.reviewResolution || ''
      })
      continue
    }

    remainingOptimistic.push(item)
  }

  return {
    remainingOptimistic,
    matchedReceiptsByMsgId
  }
}
