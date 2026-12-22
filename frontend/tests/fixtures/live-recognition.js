import { createApp, ref } from 'vue'
import { createPinia } from 'pinia'
import Preview from './live-recognition-preview.vue'
import GuideDialog from '../../components/GuideDialog.vue'
import '../../assets/css/tailwind.css'
import '../../assets/css/chat.css'

// Standalone Vite provides the Nuxt state primitive used by the real input component.
const states = new Map()
globalThis.useState = (key, factory) => { if (!states.has(key)) states.set(key, ref(factory())); return states.get(key) }
globalThis.ref = ref
globalThis.useSettingsDialog = () => ({ openDialog: () => { throw new Error('Settings are outside the recognition fixture') } })
globalThis.useAiApi = () => ({ request: async route => {
  const { pathname, searchParams } = new URL(route, location.origin)
  const account = searchParams.get('account')
  if (!account) throw new Error('Expected an account-bound request')
  if (pathname === '/auto-reply/config') return { account, sessions: [] }
  if (pathname === '/auto-reply/status') return { account, sessions: [], state: 'off' }
  throw new Error('Unexpected standalone AI call: ' + route)
} })
const app = createApp(Preview)
app.use(createPinia())
app.component('GuideDialog', GuideDialog)
app.directive('chat-lazy-src', { mounted: (element, binding) => { element.src = binding.value } })
app.directive('chat-media-perf', {})
app.mount('#app')
