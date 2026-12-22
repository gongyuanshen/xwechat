import { isNavigationFailure, NavigationFailureType } from 'vue-router'
import { useSettingsDialog } from '~/composables/useSettingsDialog'

export default defineNuxtPlugin(() => {
  const desktop = window.wechatDesktop
  if (!desktop?.takeAiNavigation) return
  const target = useState('ai-navigation-target', () => null)
  const settings = useSettingsDialog()
  const diagnostics = useAiApi()
  const router = useRouter()
  let request = 0, consumed = 0
  const revoke = active => {
    if (!active) return
    consumed = ++request
    if (settings.replyTarget.value?.reply_id) settings.replyTarget.value = null
    if (target.value?.matter_id || target.value?.task_id || target.value?.scheduled_job_id) target.value = null
  }
  const open = async () => {
    const id = ++request
    let selected
    try {
      // Startup and a click can race for one notification. Only the main process owns the target.
      const value = await desktop.takeAiNavigation()
      if (id < consumed || value === null) return
      if (!value?.account || (!value.task_id && !value.matter_id && !value.scheduled_job_id && !value.reply_id)) throw new Error('提醒目标无效')
      consumed = id
      if (value.reply_id) {
        settings.openDialog('auto-reply', value)
        return
      }
      target.value = value
      // The active chat selects the peer itself. A second navigation to /chat cancels that handoff.
      if (value.scheduled_job_id && /^\/chat(?:\/|$)/.test(router.currentRoute.value.path)) return
      selected = target.value
      const result = await navigateTo(value.matter_id ? '/matters' : '/chat')
      if (result === false || (isNavigationFailure(result) && !isNavigationFailure(result, NavigationFailureType.duplicated))) {
        throw new Error('提醒页面未能打开')
      }
    } catch {
      if (selected && target.value === selected) target.value = null
      diagnostics.diagnostic('navigation.failed', { component: 'notification' })
    }
  }
  desktop.onBackendChanging(revoke)
  desktop.onAppLockChanged(revoke)
  desktop.onAiNavigate(open)
  void open()
})
