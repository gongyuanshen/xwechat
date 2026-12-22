import { toRaw } from 'vue'
import { formatFileSize, formatMessageFullTime, getVoiceDurationInSeconds } from '~/lib/chat/formatters'

export const MESSAGE_TYPE_LABELS = Object.freeze({
  1: '文本',
  3: '图片',
  34: '语音',
  42: '名片',
  43: '视频',
  47: '动画表情',
  48: '位置',
  49: '应用消息 / 富文本',
  50: '音视频通话',
  10000: '系统消息',
  10002: '系统通知 / 撤回',
})

export const RENDER_TYPE_LABELS = Object.freeze({
  text: '文本',
  image: '图片',
  video: '视频',
  voice: '语音',
  emoji: '动画表情',
  file: '文件',
  link: '链接卡片',
  quote: '引用回复',
  chatHistory: '合并转发聊天记录',
  transfer: '微信转账',
  redPacket: '微信红包',
  location: '位置',
  voip: '音视频通话',
  system: '系统消息',
})

export const SEND_RECEIPT_LABELS = Object.freeze({
  waiting_send: '等待发送',
  waiting_receipt: '等待回执',
  waiting_confirm: '等待确认',
  server_accepted: '服务器已受理',
  local_outgoing_observed: '已在微信发出',
  needs_review: '结果待核实',
  rejected: '发送被拒绝',
  pending: '等待发送',
  queued: '等待发送',
  submitted: '等待回执',
  awaiting_receipt: '等待回执',
  local_queued: '等待确认',
  awaiting_confirmation: '等待确认',
  not_attempted: '发送被拒绝',
  failed: '发送被拒绝',
  outcome_unknown: '结果待核实',
  observed_sent: '人工确认已发出',
  reviewed_sent: '人工确认已发出',
  confirmed_not_sent: '人工确认未发出',
  reviewed_not_sent: '人工确认未发出',
})

const cleanStr = (value) => {
  if (value === null || value === undefined) return ''
  return String(value).trim()
}

export const formatMessageTypeSummary = (message) => {
  const rawType = Number(message?.localType ?? message?.type ?? 0)
  const typeNum = rawType % 2 ** 32
  const renderType = cleanStr(message?.renderType)
  const typeLabel = MESSAGE_TYPE_LABELS[typeNum] || (renderType ? RENDER_TYPE_LABELS[renderType] : '') || '未知类型'
  const parts = []
  if (Number.isFinite(typeNum) && typeNum > 0) {
    parts.push(`${typeLabel} (${typeNum})`)
  } else {
    parts.push(typeLabel)
  }
  if (renderType) {
    const renderLabel = RENDER_TYPE_LABELS[renderType]
    parts.push(renderLabel ? `渲染：${renderLabel} [${renderType}]` : `渲染：${renderType}`)
  }
  return parts.join(' · ')
}

export const extractMessageSubType = (message) => {
  // WeChat packs the app subtype in the upper 32 bits. quoteType is the referenced message's type.
  const rawType = Number(message?.localType ?? message?.type)
  if (Number.isSafeInteger(rawType) && rawType >= 2 ** 32) return `${Math.floor(rawType / 2 ** 32)} (subType)`
  const candidates = [
    ['subType', message?.subType ?? message?.subtype ?? message?.appMsgType],
    ['paySubType', message?.paySubType],
    ['linkType', message?.linkType],
    ['voipType', message?.voipType],
  ]
  for (const [label, raw] of candidates) {
    const val = cleanStr(raw)
    if (val && val !== '0') {
      return `${val} (${label})`
    }
  }
  return ''
}

export const extractSendReceiptInfo = (message) => {
  const receipt = message?.sendReceipt && typeof message.sendReceipt === 'object'
    ? message.sendReceipt
    : (message?.receipt && typeof message.receipt === 'object' ? message.receipt : null)

  const stateRaw = cleanStr(
    receipt?.receiptState
    || receipt?.receipt_state
    || receipt?.confirmation
    || receipt?.state
    || receipt?.status
    || message?.receiptState
    || message?.sendConfirmation
    || message?.sendState
    || message?.sendStatus
    || message?.confirmation
  )
  const operationId = cleanStr(receipt?.operation_id || receipt?.operationId || message?.operationId)
  const intentId = cleanStr(receipt?.intent_id || receipt?.intentId || message?.intentId)
  const errorCode = cleanStr(receipt?.error_code || receipt?.errorCode || message?.sendErrorCode || message?.errorCode)
  const errorMessage = cleanStr(
    receipt?.errorMessage
    || receipt?.error_message
    || receipt?.error
    || receipt?.detail
    || message?.sendErrorMessage
    || message?.sendError
  )
  const stage = cleanStr(receipt?.stage || message?.sendStage)
  const reviewResolution = cleanStr(receipt?.reviewResolution || receipt?.review_resolution)
  const needsReview = Boolean(
    receipt?.needs_review
    || receipt?.needsReview
    || message?.needsReview
    || stateRaw === 'needs_review'
    || stateRaw === 'outcome_unknown'
  )

  if (!stateRaw && !operationId && !intentId && !errorCode && !errorMessage && !needsReview && !stage && !reviewResolution) {
    return null
  }

  const label = SEND_RECEIPT_LABELS[stateRaw.toLowerCase()] || stateRaw || (needsReview ? '结果待核实' : '')
  return {
    stateRaw,
    label,
    operationId,
    intentId,
    errorCode,
    errorMessage,
    stage,
    reviewResolution,
    needsReview,
  }
}

export const serializeMessageRawJson = (message) => {
  const raw = toRaw(message) || message || {}
  return JSON.stringify(
    raw,
    (_key, value) => (typeof value === 'bigint' ? value.toString() : value),
    2
  )
}

export const buildMessageInspectorData = (message, context = {}) => {
  const msg = message && typeof message === 'object' ? message : {}
  const serverId = cleanStr(msg.serverIdStr || (Number.isSafeInteger(msg.serverId) && msg.serverId ? msg.serverId : ''))
  const localId = Number(msg.localId || 0)
  const createTime = Number(msg.createTime || 0)
  const exactTimestamp = createTime > 0
    ? `${formatMessageFullTime(createTime)} (Unix: ${createTime})`
    : cleanStr(msg.fullTime) || '—'

  const subType = extractMessageSubType(msg)
  const receipt = extractSendReceiptInfo(msg)

  const mediaIdentifiers = []
  if (cleanStr(msg.imageMd5)) mediaIdentifiers.push({ label: '图片 MD5', value: cleanStr(msg.imageMd5) })
  if (cleanStr(msg.imageFileId)) mediaIdentifiers.push({ label: '图片 File ID', value: cleanStr(msg.imageFileId) })
  if (cleanStr(msg.videoMd5)) mediaIdentifiers.push({ label: '视频 MD5', value: cleanStr(msg.videoMd5) })
  if (cleanStr(msg.videoFileId)) mediaIdentifiers.push({ label: '视频 File ID', value: cleanStr(msg.videoFileId) })
  if (cleanStr(msg.fileMd5)) mediaIdentifiers.push({ label: '文件 MD5', value: cleanStr(msg.fileMd5) })
  if (cleanStr(msg.fileSize)) mediaIdentifiers.push({ label: '文件大小', value: formatFileSize(msg.fileSize) || cleanStr(msg.fileSize) })
  if (cleanStr(msg.imageUrl)) mediaIdentifiers.push({ label: '图片地址', value: cleanStr(msg.imageUrl) })
  if (cleanStr(msg.videoUrl)) mediaIdentifiers.push({ label: '视频地址', value: cleanStr(msg.videoUrl) })
  if (cleanStr(msg.voiceUrl)) mediaIdentifiers.push({ label: '语音地址', value: cleanStr(msg.voiceUrl) })

  const rawVoiceDuration = cleanStr(msg.voiceDuration || msg.voiceLength)
  const voiceSeconds = rawVoiceDuration ? getVoiceDurationInSeconds(rawVoiceDuration) : 0
  const hasVoiceSection = msg.renderType === 'voice' || !!rawVoiceDuration || !!cleanStr(msg.voiceTranscript)
  const voiceInfo = hasVoiceSection
    ? {
        durationText: rawVoiceDuration
          ? (voiceSeconds > 0 ? `${voiceSeconds} 秒 (${rawVoiceDuration} ms)` : rawVoiceDuration)
          : '—',
        transcript: cleanStr(msg.voiceTranscript),
        transcriptModel: cleanStr(msg.voiceTranscriptModel),
        transcriptStatus: cleanStr(msg.voiceTranscriptStatus),
      }
    : null

  const hasEmojiSection = msg.renderType === 'emoji'
    || !!cleanStr(msg.emojiMd5)
    || !!cleanStr(msg.emojiUrl)
    || !!cleanStr(msg.emojiRemoteUrl)
  const emojiInfo = hasEmojiSection
    ? {
        md5: cleanStr(msg.emojiMd5) || '—',
        localUrl: cleanStr(msg.emojiLocalUrl || (String(msg.emojiUrl || '').includes('/api/chat/media/emoji') ? msg.emojiUrl : '')),
        remoteUrl: cleanStr(msg.emojiRemoteUrl),
        currentUrl: cleanStr(msg.emojiUrl),
      }
    : null

  const revokeTime = Number(msg.revokeTime || 0)
  const revokeInfo = msg.isRevoked
    ? {
        revokeTimeText: revokeTime > 0 ? `${formatMessageFullTime(revokeTime)} (Unix: ${revokeTime})` : '已撤回（时间未知）',
        revokedServerId: cleanStr(msg.revokedServerId),
        revokedLocalId: Number(msg.revokedLocalId || 0) || null,
        originalStatus: cleanStr(msg.revokeOriginalStatus),
      }
    : null

  const conversation = cleanStr(context.conversationUsername || msg.username)
  const group = msg.isGroup || conversation.endsWith('@chatroom')
  const senderWxid = cleanStr(msg.senderUsername) || (msg.isSent ? cleanStr(context.account) : group ? '' : conversation)

  return {
    id: cleanStr(msg.id) || '—',
    typeSummary: formatMessageTypeSummary(msg),
    subType: subType || '—',
    localId: localId > 0 ? String(localId) : '—',
    serverId: serverId || '—',
    senderWxid: senderWxid || '—',
    senderName: cleanStr(msg.senderDisplayName || (senderWxid && msg.sender)) || (msg.isSent ? '我' : '—'),
    direction: msg.isSent ? '我发出' : '对方发出',
    conversationUsername: conversation || '—',
    exactTimestamp,
    receipt,
    mediaIdentifiers,
    voiceInfo,
    emojiInfo,
    revokeInfo,
    rawJson: serializeMessageRawJson(msg),
  }
}
