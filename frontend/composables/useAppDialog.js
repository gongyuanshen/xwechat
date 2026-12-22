import { ref } from 'vue'

const activeDialog = ref(null)
const dialogQueue = []
let nextDialogId = 1

const defaultCancelResult = (kind) => {
  if (kind === 'confirm') return false
  if (kind === 'prompt') return null
  return undefined
}

const defaultTitle = (kind) => {
  if (kind === 'confirm') return '请确认'
  if (kind === 'prompt') return '请输入'
  return '提示'
}

const defaultConfirmLabel = (kind) => {
  if (kind === 'alert') return '知道了'
  if (kind === 'prompt') return '确定'
  return '确认'
}

const isDestructivePromptText = (text) => /(?:删除|移除|清理|清空|放弃|停用|撤销)/.test(String(text || ''))

const enqueueDialog = (kind, message, options = {}) => {
  if (typeof window === 'undefined') {
    return Promise.resolve(defaultCancelResult(kind))
  }
  const text = String(message ?? '')
  const danger = typeof options?.danger === 'boolean'
    ? options.danger
    : (kind === 'confirm' && isDestructivePromptText(text))
  return new Promise((resolve) => {
    const entry = {
      id: nextDialogId++,
      kind,
      title: String(options?.title || defaultTitle(kind)),
      message: text,
      confirmLabel: String(options?.confirmLabel || defaultConfirmLabel(kind)),
      cancelLabel: String(options?.cancelLabel || '取消'),
      placeholder: String(options?.placeholder || ''),
      defaultValue: kind === 'prompt' ? String(options?.defaultValue ?? '') : '',
      danger,
      resolve,
    }
    if (!activeDialog.value) {
      activeDialog.value = entry
    } else {
      dialogQueue.push(entry)
    }
  })
}

export const resolveCurrentAppDialog = (value) => {
  const current = activeDialog.value
  if (!current) return
  activeDialog.value = dialogQueue.shift() || null
  current.resolve(value)
}

export const cancelCurrentAppDialog = () => {
  const current = activeDialog.value
  if (!current) return
  resolveCurrentAppDialog(defaultCancelResult(current.kind))
}

export const cancelAllAppDialogs = () => {
  const current = activeDialog.value
  const queued = dialogQueue.splice(0, dialogQueue.length)
  activeDialog.value = null
  if (current) {
    current.resolve(defaultCancelResult(current.kind))
  }
  for (const item of queued) {
    item.resolve(defaultCancelResult(item.kind))
  }
}

export const appDialog = {
  alert(message, options = {}) {
    return enqueueDialog('alert', message, options)
  },
  confirm(message, options = {}) {
    return enqueueDialog('confirm', message, options)
  },
  prompt(message, defaultValue = '', options = {}) {
    const normalizedOptions = typeof defaultValue === 'object' && defaultValue !== null
      ? defaultValue
      : { ...options, defaultValue }
    return enqueueDialog('prompt', message, normalizedOptions)
  },
}

export const appAlert = (message, options) => (
  options === undefined ? appDialog.alert(message) : appDialog.alert(message, options)
)
export const appConfirm = (message, options) => (
  options === undefined ? appDialog.confirm(message) : appDialog.confirm(message, options)
)
export const appPrompt = (message, defaultValue, options) => {
  if (defaultValue === undefined && options === undefined) return appDialog.prompt(message)
  if (options === undefined) return appDialog.prompt(message, defaultValue)
  return appDialog.prompt(message, defaultValue, options)
}

export const useAppDialog = () => ({
  currentDialog: activeDialog,
  resolveCurrent: resolveCurrentAppDialog,
  cancelCurrent: cancelCurrentAppDialog,
  cancelAll: cancelAllAppDialogs,
  alert: appAlert,
  confirm: appConfirm,
  prompt: appPrompt,
})
