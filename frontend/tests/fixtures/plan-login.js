// Acceptance only. Requests are fulfilled by the isolated ASGI test, never by a daily backend.
import { createApp, computed, ref } from 'vue'
import { createPinia, setActivePinia } from 'pinia'
import { $fetch } from 'ofetch'
import { useApplicationAccountsStore } from '../../stores/applicationAccounts'
import { useChatAccountsStore } from '../../stores/chatAccounts'
import { useAiApi } from '../../composables/useAiApi'
import AiSettings from '../../components/AiSettings.vue'
import '../../assets/css/tailwind.css'
import '../../assets/css/ai-settings.css'

Object.assign(globalThis, {
  ref, computed, $fetch, useAiApi, process: { client: false },
  useApiBase: () => '/_synthetic_only', useSettingsDialog: () => ({ focusTarget: ref('') }),
  wechatDesktop: { openExternalUrl: () => { throw new Error('Synthetic run: no browser handoff outside the test') } },
})
const account = 'wxid_export_private_fixture'
const pinia = createPinia()
setActivePinia(pinia)
useChatAccountsStore().selectedAccount = account
useApplicationAccountsStore().$patch({ loaded: true, accounts: [account], chatAccounts: [account], selectedAccount: account })
createApp(AiSettings).use(pinia).mount('#app')
