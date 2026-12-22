import { computed, onScopeDispose, ref } from 'vue'

// Maintenance can end while the screen or application is still locked.
export const useDesktopSuspended = () => {
  const locked = ref(false), changing = ref(false)
  const desktop = typeof window !== 'undefined' && window.wechatDesktop
  if (desktop) {
    const offLock = typeof desktop.onAppLockChanged === 'function'
      ? desktop.onAppLockChanged(value => { locked.value = value })
      : null
    const offChange = typeof desktop.onBackendChanging === 'function'
      ? desktop.onBackendChanging(value => { changing.value = value })
      : null
    if (offLock || offChange) {
      onScopeDispose(() => { offLock?.(); offChange?.() })
    }
  }
  return computed(() => locked.value || changing.value)
}
