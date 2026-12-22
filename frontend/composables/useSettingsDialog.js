import { ref } from 'vue'

const standaloneOpen = ref(false)
const standaloneFocusTarget = ref('')
const standaloneReplyTarget = ref(null)
const standaloneAccelerationOpen = ref(false)
const standaloneAccelerationSnapshot = ref(null)

export const loadSettingsDialog = () => import('~/components/SettingsDialog.vue')

const preloadResolvers = new Set()

export const registerSettingsDialogPreloadResolver = (resolver) => {
  if (typeof resolver !== 'function') return () => {}
  preloadResolvers.add(resolver)
  return () => {
    preloadResolvers.delete(resolver)
  }
}

export const prefetchSettingsDialog = () => {
  if (typeof window === 'undefined') return
  void loadSettingsDialog()
    .then(() => {
      for (const resolver of preloadResolvers) {
        try {
          void Promise.resolve(resolver()).catch((error) => {
            console.warn('预热设置对话框组件解析失败:', error)
          })
        } catch (error) {
          console.warn('预热设置对话框组件解析失败:', error)
        }
      }
    })
    .catch((error) => {
      console.warn('预热设置对话框失败:', error)
    })
}

export const useSettingsDialog = () => {
  const open = typeof useState === 'function' ? useState('settings-dialog-open', () => false) : standaloneOpen
  const focusTarget = typeof useState === 'function' ? useState('settings-dialog-focus-target', () => '') : standaloneFocusTarget
  const replyTarget = typeof useState === 'function' ? useState('settings-dialog-reply-target', () => null) : standaloneReplyTarget
  const accelerationOpen = typeof useState === 'function'
    ? useState('local-acceleration-dialog-open', () => false)
    : standaloneAccelerationOpen
  const accelerationSnapshot = typeof useState === 'function'
    ? useState('local-acceleration-snapshot', () => null)
    : standaloneAccelerationSnapshot

  const openLocalAcceleration = () => {
    accelerationOpen.value = true
  }

  const closeLocalAcceleration = () => {
    accelerationOpen.value = false
  }

  const setAccelerationSnapshot = (account, data) => {
    accelerationSnapshot.value = data ? { account: String(account || ''), data } : null
  }

  const getAccelerationSnapshot = (account) => {
    const entry = accelerationSnapshot.value
    if (!entry || entry.account !== String(account || '')) return null
    return entry.data || null
  }

  const clearAccelerationSnapshot = () => {
    accelerationSnapshot.value = null
  }

  const openDialog = (target = '', notification = null) => {
    const normalized = String(target || '').trim()
    if (normalized === 'local-acceleration') {
      openLocalAcceleration()
      return
    }
    replyTarget.value = normalized === 'auto-reply' ? notification : null
    focusTarget.value = normalized
    open.value = true
  }

  const closeDialog = () => {
    replyTarget.value = null
    open.value = false
    focusTarget.value = ''
  }

  return {
    open,
    focusTarget,
    replyTarget,
    accelerationOpen,
    accelerationSnapshot,
    setAccelerationSnapshot,
    getAccelerationSnapshot,
    clearAccelerationSnapshot,
    openDialog,
    openLocalAcceleration,
    closeLocalAcceleration,
    closeDialog,
  }
}
