// Shared helpers for B1 desktop chat notification click routing and B2 cross-window sync.

export const CHAT_SYNC_CHANNEL_NAME = 'xwechat-chat-sync'

export function activeNotificationAccount({ loaded, accounts, selectedAccount }) {
  return loaded && accounts.includes(selectedAccount) ? selectedAccount : ''
}

export function normalizeChatNavigationTarget(value) {
  if (!value || typeof value !== 'object') return null
  const account = String(value.account || '').trim()
  const username = String(value.username || '').trim()
  if (!username) return null
  return {
    account,
    username,
    ...(value.origin && { origin: value.origin }),
    source: String(value.source || 'desktop-notification').trim() || 'desktop-notification'
  }
}

export function buildPopoutChatPath({ account = '', username = '' } = {}) {
  const safeUsername = String(username || '').trim()
  if (!safeUsername) return '/chat'
  const query = new URLSearchParams({ popout: '1' })
  const safeAccount = String(account || '').trim()
  if (safeAccount) query.set('account', safeAccount)
  return `/chat/${encodeURIComponent(safeUsername)}?${query.toString()}`
}

export function createChatNavigationConsumer({
  navigation,
  account,
  isActive,
  ensureLoaded,
  availableAccounts,
  selectAccount,
  waitForAccount,
  selectSessionByUsername,
  showError
}) {
  let pendingTarget = null
  return async () => {
    const rawTarget = navigation.value
    const target = normalizeChatNavigationTarget(rawTarget)
    if (!isActive() || !target || pendingTarget === rawTarget) return
    pendingTarget = rawTarget
    const isCurrentTarget = () => isActive() && navigation.value === rawTarget
    try {
      await ensureLoaded()
      if (!isCurrentTarget()) return

      if (target.account) {
        const list = typeof availableAccounts === 'function' ? availableAccounts() : []
        if (Array.isArray(list) && list.length > 0 && !list.includes(target.account)) {
          throw new Error(`通知对应的账号（${target.account}）当前不可用，请检查已解密账号列表`)
        }
        if (target.account !== String(account.value || '').trim()) {
          selectAccount(target.account)
        }
        await waitForAccount()
        if (!isCurrentTarget()) return
        if (target.account !== String(account.value || '').trim()) {
          throw new Error('切换到通知对应账号失败，请手动切换账号后查看')
        }
      }

      await selectSessionByUsername(target.username)
      if (!isCurrentTarget()) return
      navigation.value = null
    } catch (error) {
      if (isCurrentTarget()) {
        navigation.value = null
        showError?.(error?.message || '无法从通知跳转到对应会话')
      }
    } finally {
      if (pendingTarget === rawTarget) pendingTarget = null
    }
  }
}
