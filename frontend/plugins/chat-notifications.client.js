import { computed, watch } from 'vue'
import { activeNotificationAccount, normalizeChatNavigationTarget } from '~/utils/chatNavigation'
import { useChatAccountsStore } from '~/stores/chatAccounts'
import { usePrivacyStore } from '~/stores/privacy'

export default defineNuxtPlugin(() => {
  const desktop = window.wechatDesktop
  if (!desktop?.setActiveAccount) return

  const target = useState('chat-navigation-target', () => null)
  const accounts = useChatAccountsStore()
  const privacy = usePrivacyStore()
  const activeAccount = computed(() => activeNotificationAccount(accounts))
  const diagnostics = useAiApi()
  const report = () => diagnostics.diagnostic('notification.failed', { component: 'notification' })
  const router = useRouter()
  const isInChat = () => /^\/chat(?:\/|$)/.test(router.currentRoute.value.path)
  let request = 0, consumed = 0
  const revoke = active => {
    if (!active) return
    consumed = ++request
    target.value = null
  }
  desktop.onAppLockChanged(revoke)
  desktop.onBackendChanging(revoke)
  privacy.init()
  watch(() => privacy.privacyMode, value => {
    revoke(true)
    void desktop.setPrivacyMode(value).catch(report)
  }, { immediate: true, flush: 'sync' })
  watch(activeAccount, account => {
    revoke(true)
    void desktop.setActiveAccount(account).catch(report)
  }, { immediate: true, flush: 'sync' })

  const open = async () => {
    const id = ++request
    let selected
    try {
      const normalized = normalizeChatNavigationTarget(await desktop.takeChatNavigation())
      if (id < consumed || !normalized || normalized.account !== activeAccount.value) return
      consumed = id
      target.value = normalized
      selected = target.value
      if (!isInChat()) {
        const failure = await router.push('/chat')
        if (failure && !isInChat()) throw failure
      }
    } catch {
      if (selected && target.value === selected) target.value = null
      diagnostics.diagnostic('navigation.failed', { component: 'notification' })
    }
  }
  desktop.onChatNavigate(() => { void open() })
})
