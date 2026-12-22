// Pure helpers for native-hook private quote reply, group @mentions, draft isolation, and intent IDs.

export const MENTION_DELIMITER = '\u2005'
export const MAX_MENTIONS = 20
export const MAX_QUOTE_TEXT_CHARS = 12000
export const MAX_DISPLAY_NAME_CHARS = 200

const IDENTIFIER_RE = /^[A-Za-z0-9_][A-Za-z0-9_.:@-]{0,255}$/
const DECIMAL_U64_RE = /^[1-9][0-9]{0,19}$/
const MAX_U64_BIGINT = (1n << 64n) - 1n
const WXID_SUFFIX_RE = /^(wxid_[^\s]+)_[0-9a-f]{4}$/i

const SYSTEM_ACCOUNTS = new Set([
  'notify@all',
  'weixin',
  'filehelper',
  'fmessage',
  'medianote',
  'floatbottle',
  'newsapp',
  'qmessage',
  'tmessage',
  'weibo',
  'qqmail',
  'qbrand',
  'mphelper',
  'brandsessionholder',
  'notification_messages',
  'notifymessage',
  'officialaccounts',
  'service_officialaccounts',
  'qqsafe',
  'turing',
  'self'
])

// Pure JS RFC 6234 SHA-256 (synchronous, deterministic across browser / Electron / happy-dom / Node).
const SHA256_K = new Uint32Array([
  0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
  0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
  0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
  0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
  0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
  0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
  0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
  0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2
])

function utf8Bytes(str) {
  if (typeof TextEncoder !== 'undefined') {
    return new TextEncoder().encode(String(str ?? ''))
  }
  const value = String(str ?? '')
  const out = []
  for (let i = 0; i < value.length; i += 1) {
    let code = value.charCodeAt(i)
    if (code >= 0xd800 && code <= 0xdbff && i + 1 < value.length) {
      const low = value.charCodeAt(++i)
      code = 0x10000 + ((code - 0xd800) << 10) + (low - 0xdc00)
    }
    if (code < 0x80) out.push(code)
    else if (code < 0x800) out.push(0xc0 | (code >> 6), 0x80 | (code & 0x3f))
    else if (code < 0x10000) out.push(0xe0 | (code >> 12), 0x80 | ((code >> 6) & 0x3f), 0x80 | (code & 0x3f))
    else out.push(0xf0 | (code >> 18), 0x80 | ((code >> 12) & 0x3f), 0x80 | ((code >> 6) & 0x3f), 0x80 | (code & 0x3f))
  }
  return Uint8Array.from(out)
}

export function sha256Hex(text) {
  const bytes = utf8Bytes(text)
  const bitLen = bytes.length * 8
  const paddedLen = Math.ceil((bytes.length + 9) / 64) * 64
  const padded = new Uint8Array(paddedLen)
  padded.set(bytes)
  padded[bytes.length] = 0x80
  const view = new DataView(padded.buffer)
  const hi = Math.floor(bitLen / 0x100000000)
  const lo = bitLen >>> 0
  view.setUint32(paddedLen - 8, hi, false)
  view.setUint32(paddedLen - 4, lo, false)

  let h0 = 0x6a09e667
  let h1 = 0xbb67ae85
  let h2 = 0x3c6ef372
  let h3 = 0xa54ff53a
  let h4 = 0x510e527f
  let h5 = 0x9b05688c
  let h6 = 0x1f83d9ab
  let h7 = 0x5be0cd19
  const w = new Uint32Array(64)

  for (let offset = 0; offset < paddedLen; offset += 64) {
    for (let i = 0; i < 16; i += 1) {
      w[i] = view.getUint32(offset + i * 4, false)
    }
    for (let i = 16; i < 64; i += 1) {
      const s0 = ((w[i - 15] >>> 7) | (w[i - 15] << 25)) ^ ((w[i - 15] >>> 18) | (w[i - 15] << 14)) ^ (w[i - 15] >>> 3)
      const s1 = ((w[i - 2] >>> 17) | (w[i - 2] << 15)) ^ ((w[i - 2] >>> 19) | (w[i - 2] << 13)) ^ (w[i - 2] >>> 10)
      w[i] = (w[i - 16] + s0 + w[i - 7] + s1) >>> 0
    }

    let a = h0
    let b = h1
    let c = h2
    let d = h3
    let e = h4
    let f = h5
    let g = h6
    let h = h7

    for (let i = 0; i < 64; i += 1) {
      const S1 = ((e >>> 6) | (e << 26)) ^ ((e >>> 11) | (e << 21)) ^ ((e >>> 25) | (e << 7))
      const ch = (e & f) ^ (~e & g)
      const temp1 = (h + S1 + ch + SHA256_K[i] + w[i]) >>> 0
      const S0 = ((a >>> 2) | (a << 30)) ^ ((a >>> 13) | (a << 19)) ^ ((a >>> 22) | (a << 10))
      const maj = (a & b) ^ (a & c) ^ (b & c)
      const temp2 = (S0 + maj) >>> 0

      h = g
      g = f
      f = e
      e = (d + temp1) >>> 0
      d = c
      c = b
      b = a
      a = (temp1 + temp2) >>> 0
    }

    h0 = (h0 + a) >>> 0
    h1 = (h1 + b) >>> 0
    h2 = (h2 + c) >>> 0
    h3 = (h3 + d) >>> 0
    h4 = (h4 + e) >>> 0
    h5 = (h5 + f) >>> 0
    h6 = (h6 + g) >>> 0
    h7 = (h7 + h) >>> 0
  }

  return [h0, h1, h2, h3, h4, h5, h6, h7]
    .map((n) => n.toString(16).padStart(8, '0'))
    .join('')
}

export function generateIntentId() {
  if (typeof globalThis !== 'undefined' && globalThis.crypto) {
    if (typeof globalThis.crypto.randomUUID === 'function') {
      return globalThis.crypto.randomUUID()
    }
    if (typeof globalThis.crypto.getRandomValues === 'function') {
      const bytes = new Uint8Array(16)
      globalThis.crypto.getRandomValues(bytes)
      bytes[6] = (bytes[6] & 0x0f) | 0x40
      bytes[8] = (bytes[8] & 0x3f) | 0x80
      const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')
      return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
    }
  }
  const now = Date.now().toString(16).padStart(12, '0')
  const rand = Math.floor(Math.random() * 0xffffffff).toString(16).padStart(8, '0')
  return `${now.slice(0, 8)}-${now.slice(8, 12)}-4000-8000-${rand}0000`
}

export function canonicalizeAccountId(account) {
  const raw = String(account || '').trim()
  if (!raw) return ''
  const match = WXID_SUFFIX_RE.exec(raw)
  return match ? match[1] : raw
}

export function isGroupSession(username, contact = null) {
  const u = String(username || contact?.username || '').trim().toLowerCase()
  if (u.endsWith('@chatroom')) return true
  return !!contact?.isGroup
}

export function isValidDecimalU64(value) {
  const text = String(value ?? '').trim()
  if (!DECIMAL_U64_RE.test(text)) return false
  try {
    return BigInt(text) <= MAX_U64_BIGINT
  } catch {
    return false
  }
}

export function isValidIdentifier(value) {
  return typeof value === 'string' && IDENTIFIER_RE.test(value)
}

export function isForbiddenMentionMemberId(memberId, { selfUsername = '', account = '' } = {}) {
  const id = String(memberId || '').trim()
  if (!id) return true
  const lower = id.toLowerCase()
  if (lower === 'notify@all') return true
  if (lower.endsWith('@chatroom')) return true
  if (lower.startsWith('gh_')) return true
  if (SYSTEM_ACCOUNTS.has(lower)) return true
  if (!IDENTIFIER_RE.test(id)) return true

  const selfCandidates = new Set(
    [selfUsername, account, canonicalizeAccountId(account), canonicalizeAccountId(selfUsername)]
      .map((item) => String(item || '').trim().toLowerCase())
      .filter(Boolean)
  )
  if (selfCandidates.has(lower)) return true
  return false
}

export function isMentionableMember(member, { selfUsername = '', account = '' } = {}) {
  if (!member || typeof member !== 'object') return false
  const id = String(member.memberId || member.member_id || member.username || '').trim()
  if (isForbiddenMentionMemberId(id, { selfUsername, account })) return false
  const displayName = String(
    member.displayName || member.display_name || member.groupNickname || member.remark || member.nickname || id
  ).trim()
  if (!displayName || displayName.includes('\0') || displayName.length > MAX_DISPLAY_NAME_CHARS) return false
  return true
}

export function normalizeMentionMember(member, { selfUsername = '', account = '' } = {}) {
  if (!isMentionableMember(member, { selfUsername, account })) return null
  const memberId = String(member.memberId || member.member_id || member.username || '').trim()
  const displayName = String(
    member.displayName || member.display_name || member.groupNickname || member.remark || member.nickname || memberId
  ).trim()
  return {
    member_id: memberId,
    display_name: displayName,
    avatar: String(member.avatar || '').trim()
  }
}

export function canQuoteMessage(message, { isGroup = false } = {}) {
  if (isGroup) return false
  if (!message || typeof message !== 'object') return false
  if (message._optimistic) return false
  if (message.isRevoked) return false
  const renderType = String(message.renderType || '').trim()
  if (renderType === 'system' || renderType !== 'text') return false
  const rawType = message.type == null ? 1 : Number(message.type)
  if (rawType !== 1) return false

  const serverId = String(message.serverIdStr || message.serverId || '').trim()
  if (!isValidDecimalU64(serverId)) return false
  const localId = Number(message.localId || 0)
  if (!Number.isSafeInteger(localId) || localId <= 0 || localId > 0xffffffff) return false
  const createTime = Number(message.createTime || 0)
  if (!Number.isSafeInteger(createTime) || createTime <= 0 || createTime > 0xffffffff) return false

  const text = String(message.content || '').replace(/\r\n?/g, '\n')
  if (!text.trim() || text.includes('\0') || text.length > MAX_QUOTE_TEXT_CHARS) return false
  return true
}

export function buildNativeQuotePayload(
  message,
  { account = '', selfUsername = '', selfDisplayName = '', contactUsername = '', contactDisplayName = '' } = {}
) {
  const isGroup = isGroupSession(contactUsername)
  if (isGroup) {
    throw Object.assign(new Error('原生引用回复仅支持私聊会话'), { code: 'WECHAT_NATIVE_INVALID_REQUEST' })
  }
  if (!canQuoteMessage(message, { isGroup: false })) {
    throw Object.assign(new Error('当前仅支持引用私聊中已同步的纯文本消息'), { code: 'WECHAT_NATIVE_INVALID_REQUEST' })
  }

  const serverId = String(message.serverIdStr || message.serverId || '').trim()
  const localId = Number(message.localId)
  const createTime = Number(message.createTime)
  const localType = 1
  const text = String(message.content || '').replace(/\r\n?/g, '\n')
  const messageKey = String(message.id || `s:${serverId}`).trim()

  const canonicalSelf = canonicalizeAccountId(selfUsername || account)
  const msgSender = String(message.senderUsername || '').trim()
  const authorId = message.isSent
    ? (canonicalSelf || (msgSender && msgSender !== 'self' ? canonicalizeAccountId(msgSender) : '') || canonicalizeAccountId(account))
    : (String(contactUsername || '').trim() || msgSender)

  if (!isValidIdentifier(authorId) || isGroupSession(authorId)) {
    throw Object.assign(new Error('引用消息作者标识无效'), { code: 'WECHAT_NATIVE_INVALID_REQUEST' })
  }

  const displayName = (
    message.isSent
      ? String(selfDisplayName || '我').trim()
      : String(message.senderDisplayName || message.sender || contactDisplayName || authorId).trim()
  ).slice(0, MAX_DISPLAY_NAME_CHARS)

  if (!displayName || displayName.includes('\0')) {
    throw Object.assign(new Error('引用消息展示名无效'), { code: 'WECHAT_NATIVE_INVALID_REQUEST' })
  }

  const fpSource = JSON.stringify([messageKey, serverId, localId, createTime, localType, authorId, text])
  const fingerprint = sha256Hex(fpSource)

  return {
    message_key: messageKey,
    server_id: serverId,
    local_id: localId,
    create_time: createTime,
    local_type: localType,
    author_id: authorId,
    display_name: displayName,
    text,
    fingerprint
  }
}

export function buildMentionsPrefix(mentions) {
  if (!Array.isArray(mentions) || !mentions.length) return ''
  return mentions.map((m) => `@${m.display_name}${MENTION_DELIMITER}`).join('')
}

/**
 * Reconcile tracked mentions against the leading `@DisplayName\u2005` prefixes in `text`.
 * Keeps only leading mentions whose exact `@DisplayName\u2005` token remains intact at the start of `text`.
 */
export function reconcileMentionsWithText(text, mentions) {
  if (!Array.isArray(mentions) || !mentions.length) return []
  const source = String(text ?? '')
  let cursor = 0
  const remaining = []
  for (const item of mentions) {
    if (!item || !item.member_id || !item.display_name) continue
    const token = `@${item.display_name}${MENTION_DELIMITER}`
    if (source.startsWith(token, cursor)) {
      remaining.push(item)
      cursor += token.length
    }
  }
  return remaining
}

/**
 * Insert a group `@member` into the draft so `text` always starts with the ordered `@DisplayName\u2005` prefix
 * required by `native_send/models.py` and `native_message.js`.
 */
export function applyMentionInsertion({
  text = '',
  mentions = [],
  member,
  triggerStart = null,
  cursorPos = null,
  isGroup = false,
  selfUsername = '',
  account = ''
}) {
  if (!isGroup) {
    throw Object.assign(new Error('群 @提醒仅支持群聊会话'), { code: 'WECHAT_NATIVE_INVALID_REQUEST' })
  }
  const normalized = normalizeMentionMember(member, { selfUsername, account })
  if (!normalized) {
    throw Object.assign(new Error('禁止 @所有人、自己或系统账号'), { code: 'WECHAT_NATIVE_INVALID_REQUEST' })
  }

  let workingText = String(text ?? '')
  // If triggered by typing `@query`, strip the typed `@query` span first.
  if (
    Number.isInteger(triggerStart)
    && Number.isInteger(cursorPos)
    && triggerStart >= 0
    && cursorPos >= triggerStart
    && cursorPos <= workingText.length
  ) {
    workingText = workingText.slice(0, triggerStart) + workingText.slice(cursorPos)
  }

  const activeMentions = reconcileMentionsWithText(workingText, mentions)
  const existingPrefix = buildMentionsPrefix(activeMentions)
  const body = workingText.slice(existingPrefix.length)

  if (activeMentions.some((m) => m.member_id === normalized.member_id)) {
    return {
      nextText: existingPrefix + body,
      nextMentions: activeMentions,
      nextCursor: existingPrefix.length
    }
  }
  if (activeMentions.length >= MAX_MENTIONS) {
    throw Object.assign(new Error(`单条消息最多 @ ${MAX_MENTIONS} 位群成员`), { code: 'WECHAT_NATIVE_INVALID_REQUEST' })
  }

  const nextMentions = [...activeMentions, normalized]
  const nextPrefix = buildMentionsPrefix(nextMentions)
  return {
    nextText: nextPrefix + body,
    nextMentions,
    nextCursor: nextPrefix.length
  }
}

export function removeMentionFromDraft({ text = '', mentions = [], memberId }) {
  const active = reconcileMentionsWithText(text, mentions)
  const existingPrefix = buildMentionsPrefix(active)
  const body = String(text ?? '').slice(existingPrefix.length)
  const nextMentions = active.filter((m) => m.member_id !== memberId)
  const nextPrefix = buildMentionsPrefix(nextMentions)
  return {
    nextText: nextPrefix + body,
    nextMentions
  }
}

export function validateSendGuard({ text = '', quote = null, mentions = [], isGroup = false }) {
  const activeMentions = Array.isArray(mentions) ? mentions : []
  if (quote && activeMentions.length > 0) {
    return { ok: false, code: 'WECHAT_NATIVE_INVALID_REQUEST', message: '不支持同时使用引用回复与群 @提醒' }
  }
  if (quote && isGroup) {
    return { ok: false, code: 'WECHAT_NATIVE_INVALID_REQUEST', message: '原生引用回复仅支持私聊会话' }
  }
  if (activeMentions.length > 0 && !isGroup) {
    return { ok: false, code: 'WECHAT_NATIVE_INVALID_REQUEST', message: '群 @提醒仅支持群聊会话' }
  }
  if (activeMentions.length > MAX_MENTIONS) {
    return { ok: false, code: 'WECHAT_NATIVE_INVALID_REQUEST', message: `单条消息最多 @ ${MAX_MENTIONS} 位群成员` }
  }
  const seen = new Set()
  for (const item of activeMentions) {
    const id = String(item?.member_id || '').trim()
    if (!id || id.toLowerCase() === 'notify@all') {
      return { ok: false, code: 'WECHAT_NATIVE_INVALID_REQUEST', message: '禁止使用 @所有人 (notify@all)' }
    }
    if (seen.has(id)) {
      return { ok: false, code: 'WECHAT_NATIVE_INVALID_REQUEST', message: '群 @成员列表存在重复项' }
    }
    seen.add(id)
  }
  if (activeMentions.length > 0) {
    const prefix = buildMentionsPrefix(activeMentions)
    const source = String(text ?? '')
    if (!source.startsWith(prefix)) {
      return { ok: false, code: 'WECHAT_NATIVE_INVALID_REQUEST', message: '群 @消息正文必须以对应的 @成员前缀开头' }
    }
    if (!source.slice(prefix.length).trim()) {
      return { ok: false, code: 'WECHAT_NATIVE_INVALID_REQUEST', message: '群 @提醒后请输入消息正文' }
    }
  }
  return { ok: true, code: '', message: '' }
}

/**
 * Detect active `@query` mention trigger immediately preceding the cursor in a group chat textarea.
 */
export function findMentionTriggerAtCursor(text, cursorPos) {
  const source = String(text ?? '')
  const pos = Number.isInteger(cursorPos) ? Math.max(0, Math.min(source.length, cursorPos)) : source.length
  const before = source.slice(0, pos)
  const atIndex = before.lastIndexOf('@')
  if (atIndex < 0) return null
  // Ignore if immediately preceded by an alphanumeric word character (e.g. email `foo@bar`).
  if (atIndex > 0 && /[A-Za-z0-9_.]/.test(before[atIndex - 1])) return null
  const query = before.slice(atIndex + 1)
  // Stop matching once whitespace, newline, or U+2005 delimiter appears.
  if (/[\s\u2005]/.test(query)) return null
  if (query.length > 40) return null
  return {
    start: atIndex,
    end: pos,
    query
  }
}

export function filterGroupMembersForMention(members, query = '', { selfUsername = '', account = '' } = {}) {
  const list = Array.isArray(members) ? members : []
  const q = String(query || '').trim().toLowerCase()
  const out = []
  const seen = new Set()
  for (const raw of list) {
    if (!isMentionableMember(raw, { selfUsername, account })) continue
    const username = String(raw.username || raw.memberId || raw.member_id || '').trim()
    if (seen.has(username)) continue
    seen.add(username)
    const displayName = String(
      raw.displayName || raw.display_name || raw.groupNickname || raw.remark || raw.nickname || username
    ).trim()
    const haystacks = [
      displayName,
      raw.groupNickname,
      raw.remark,
      raw.nickname,
      raw.alias,
      username,
      raw.pinyinKey,
      raw.pinyin,
      raw.pinyinInitials,
      raw.quanPin,
      raw.pyInitial
    ]
      .map((item) => String(item || '').trim().toLowerCase())
      .filter(Boolean)
    if (q && !haystacks.some((h) => h.includes(q))) continue
    out.push({
      username,
      memberId: username,
      displayName,
      groupNickname: String(raw.groupNickname || '').trim(),
      remark: String(raw.remark || '').trim(),
      nickname: String(raw.nickname || '').trim(),
      avatar: String(raw.avatar || '').trim()
    })
  }
  return out
}

export function makeSessionDraftKey(account, username) {
  const acc = String(account || '').trim()
  const user = String(username || '').trim()
  if (!acc || !user) return ''
  return `${acc}::${user}`
}

export function createSessionDraftStore() {
  const store = new Map()

  const normalizeEntry = (draft) => ({
    text: String(draft?.text ?? ''),
    quote: draft?.quote ? { ...draft.quote } : null,
    mentions: Array.isArray(draft?.mentions)
      ? draft.mentions.map((item) => ({ member_id: item.member_id, display_name: item.display_name, ...(item.avatar ? { avatar: item.avatar } : {}) }))
      : []
  })

  const isEmpty = (entry) => !entry.text && !entry.quote && entry.mentions.length === 0

  return {
    save(account, username, draft) {
      const key = makeSessionDraftKey(account, username)
      if (!key) return
      const entry = normalizeEntry(draft)
      if (isEmpty(entry)) {
        store.delete(key)
        return
      }
      store.set(key, entry)
    },
    load(account, username) {
      const key = makeSessionDraftKey(account, username)
      if (!key || !store.has(key)) {
        return { text: '', quote: null, mentions: [] }
      }
      return normalizeEntry(store.get(key))
    },
    retainAccounts(accounts) {
      const owners = new Set(accounts)
      for (const key of store.keys()) {
        if (!owners.has(key.split('::', 1)[0])) store.delete(key)
      }
    },
    clear(account, username) {
      const key = makeSessionDraftKey(account, username)
      if (key) store.delete(key)
    },
    has(account, username) {
      const key = makeSessionDraftKey(account, username)
      return !!key && store.has(key)
    },
    size() {
      return store.size
    }
  }
}
