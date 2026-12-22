import { getCurrentScope, onScopeDispose } from 'vue'

export function isDocumentHidden() {
  return typeof document !== 'undefined' && document.visibilityState === 'hidden'
}

export function useVisibilityPolling(callback, intervalMs) {
  let timer = null
  let active = false
  let pausedWhileHidden = false
  let listening = false

  function clearTimer() {
    if (timer !== null) {
      clearInterval(timer)
      timer = null
    }
  }

  function tick() {
    if (!active) return
    if (isDocumentHidden()) {
      pausedWhileHidden = true
      clearTimer()
      return
    }
    callback()
  }

  function scheduleTimer() {
    if (!active || timer !== null || isDocumentHidden()) return
    timer = setInterval(tick, intervalMs)
  }

  function onVisibilityChange() {
    if (!active) return
    if (isDocumentHidden()) {
      pausedWhileHidden = true
      clearTimer()
      return
    }
    if (pausedWhileHidden) {
      pausedWhileHidden = false
      try {
        callback()
      } finally {
        if (active && !isDocumentHidden()) scheduleTimer()
      }
      return
    }
    scheduleTimer()
  }

  function attachListener() {
    if (listening || typeof document === 'undefined') return
    document.addEventListener('visibilitychange', onVisibilityChange)
    listening = true
  }

  function detachListener() {
    if (!listening || typeof document === 'undefined') return
    document.removeEventListener('visibilitychange', onVisibilityChange)
    listening = false
  }

  function start() {
    if (active) return
    active = true
    attachListener()
    if (isDocumentHidden()) {
      pausedWhileHidden = true
      clearTimer()
      return
    }
    pausedWhileHidden = false
    scheduleTimer()
  }

  function stop() {
    active = false
    pausedWhileHidden = false
    clearTimer()
    detachListener()
  }

  if (getCurrentScope()) onScopeDispose(stop)

  return { start, stop }
}
