import { beforeEach, vi } from 'vitest'
import { cancelAllAppDialogs } from '~/composables/useAppDialog'

const { createPinia, setActivePinia } = await vi.importActual('pinia')
const { ref } = await vi.importActual('vue')

beforeEach(() => {
  cancelAllAppDialogs()
  setActivePinia(createPinia())
  vi.stubGlobal('ref', ref)
})

// happy-dom does not implement window.confirm, alert or prompt; keep stubs for tests asserting native dialogs are never called.
for (const name of ['confirm', 'alert', 'prompt']) {
  if (typeof window[name] !== 'function') window[name] = () => (name === 'confirm' ? false : name === 'prompt' ? null : undefined)
}
