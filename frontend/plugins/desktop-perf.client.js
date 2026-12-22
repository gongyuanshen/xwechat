const LONG_FRAME = 'long-animation-frame'

export default defineNuxtPlugin((nuxtApp) => {
  const desktop = window.wechatDesktop
  const Observer = window.PerformanceObserver
  if (!desktop?.recordRendererLongFrame || !Observer?.supportedEntryTypes?.includes(LONG_FRAME)) return

  let observer = null
  let revision = 0
  let disposed = false
  const setEnabled = enabled => {
    if (enabled && !observer) {
      const next = new Observer(entries => {
        if (observer !== next) return
        for (const { duration } of entries.getEntries()) desktop.recordRendererLongFrame(duration)
      })
      next.observe({ type: LONG_FRAME })
      observer = next
    } else if (!enabled && observer) {
      observer.disconnect()
      observer = null
    }
  }
  const off = desktop.onSettingsChanged(({ perfSamplerEnabled }) => {
    if (typeof perfSamplerEnabled !== 'boolean') return
    revision++
    setEnabled(perfSamplerEnabled)
  })
  const initialRevision = revision
  void desktop.getPerfSamplerStatus().then(({ enabled }) => {
    if (!disposed && revision === initialRevision) setEnabled(enabled === true)
  }).catch(error => console.error('读取桌面性能采样状态失败:', error))
  nuxtApp.vueApp.onUnmount(() => {
    disposed = true
    off()
    setEnabled(false)
  })
})
