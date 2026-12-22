import { watch } from 'vue'
import { CHAT_SYNC_CHANNEL_NAME } from '~/utils/chatNavigation'

const validIntent = value => typeof value === 'string' && /^[A-Za-z0-9_][A-Za-z0-9_.:@-]{0,127}$/.test(value)
const scopeName = (account, username) => CHAT_SYNC_CHANNEL_NAME + ':' + JSON.stringify([account, username])

export function useChatReceiptSync({ account, username, active, onReceiptChanged }) {
  let receiver = null
  watch([account, username, active], ([currentAccount, currentUser, enabled], _, onCleanup) => {
    if (!enabled || !currentAccount || !currentUser) return
    const name = scopeName(currentAccount, currentUser)
    const channel = new BroadcastChannel(name)
    const requests = new Map()
    receiver = { name, channel }
    channel.onmessage = async ({ data: intentId }) => {
      if (!validIntent(intentId) || receiver?.channel !== channel) return
      requests.get(intentId)?.abort()
      const request = new AbortController()
      requests.set(intentId, request)
      try {
        await onReceiptChanged(currentAccount, currentUser, intentId, request.signal)
      } finally {
        if (requests.get(intentId) === request) requests.delete(intentId)
      }
    }
    onCleanup(() => {
      receiver = null
      for (const request of requests.values()) request.abort()
      channel.close()
    })
  }, { immediate: true, flush: 'sync' })

  return (targetAccount, targetUser, intentId) => {
    if (!validIntent(intentId)) return
    const name = scopeName(targetAccount, targetUser)
    if (receiver?.name === name) {
      receiver.channel.postMessage(intentId)
      return
    }
    const publisher = new BroadcastChannel(name)
    try { publisher.postMessage(intentId) } finally { publisher.close() }
  }
}
