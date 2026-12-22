import { defineStore } from 'pinia'
import { ref } from 'vue'

const VALID_SYNC_PHASES = new Set(['idle', 'syncing', 'error', 'source_busy', 'success'])
const VALID_ACTION_TYPES = new Set([
  'focus-needs-review',
  'retry-sync',
  'open-ai-drawer',
  'trigger-refresh',
])

const normalizeNonNegativeInt = (value, fallback = 0) => {
  const num = Number(value)
  if (!Number.isFinite(num) || num < 0) return fallback
  return Math.floor(num)
}

export const useFluidStatusStore = defineStore('fluidStatus', () => {
  const account = ref('')
  const needsReviewCount = ref(0)
  // Routing target ONLY — NEVER render in UI (privacy invariant).
  const needsReviewUsername = ref('')
  const syncPhase = ref('idle')
  const syncMessage = ref('')
  const lastSyncAt = ref(0)
  const lastSyncNewCount = ref(0)
  const aiAnalyzing = ref(false)
  const aiScopeLabel = ref('')
  const pendingAction = ref(null)

  let actionSeq = 0

  const clearVolatileStatus = () => {
    needsReviewCount.value = 0
    needsReviewUsername.value = ''
    syncPhase.value = 'idle'
    syncMessage.value = ''
    lastSyncAt.value = 0
    lastSyncNewCount.value = 0
    aiAnalyzing.value = false
    aiScopeLabel.value = ''
    pendingAction.value = null
  }

  const setAccount = (nextAccount) => {
    const normalized = String(nextAccount || '').trim()
    if (normalized === account.value) return
    account.value = normalized
    clearVolatileStatus()
  }

  const updateNeedsReview = ({ count = 0, username = '' } = {}) => {
    const safeCount = normalizeNonNegativeInt(count, 0)
    needsReviewCount.value = safeCount
    needsReviewUsername.value = safeCount > 0 ? String(username || '').trim() : ''
  }

  const updateSyncStatus = ({ phase = 'idle', message, newCount, at } = {}) => {
    const nextPhase = VALID_SYNC_PHASES.has(phase) ? phase : 'idle'
    syncPhase.value = nextPhase

    if (message !== undefined) {
      syncMessage.value = String(message || '').trim()
    } else if (nextPhase !== 'error' && nextPhase !== 'source_busy') {
      syncMessage.value = ''
    }

    if (newCount !== undefined && newCount !== null) {
      lastSyncNewCount.value = normalizeNonNegativeInt(newCount, 0)
    }

    if (at !== undefined && at !== null) {
      lastSyncAt.value = normalizeNonNegativeInt(at, 0)
    } else if (nextPhase === 'success') {
      lastSyncAt.value = Date.now()
    }
  }

  const setAiAnalyzing = (active, label = '') => {
    const isActive = Boolean(active)
    aiAnalyzing.value = isActive
    aiScopeLabel.value = isActive ? String(label || '').trim() : ''
  }

  const dispatchAction = (type, payload = {}) => {
    if (!VALID_ACTION_TYPES.has(type)) return null
    const seq = ++actionSeq
    const action = { type, seq }
    const username = String(payload?.username || '').trim()
    if (username) {
      action.username = username
    }
    pendingAction.value = action
    return action
  }

  const consumeAction = (seq) => {
    if (!pendingAction.value) return false
    if (seq !== undefined && pendingAction.value.seq !== seq) return false
    pendingAction.value = null
    return true
  }

  const reset = () => {
    account.value = ''
    clearVolatileStatus()
  }

  return {
    account,
    needsReviewCount,
    needsReviewUsername,
    syncPhase,
    syncMessage,
    lastSyncAt,
    lastSyncNewCount,
    aiAnalyzing,
    aiScopeLabel,
    pendingAction,
    setAccount,
    updateNeedsReview,
    updateSyncStatus,
    setAiAnalyzing,
    dispatchAction,
    consumeAction,
    reset,
  }
})
