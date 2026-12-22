import { appAlert } from '~/composables/useAppDialog'

export const ERROR_LOG_GUIDANCE = '如需反馈，可在桌面端“设置 → 诊断与性能”导出脱敏诊断包。请勿发送原始日志或密钥。'

export const ERROR_LOG_MANUAL_GUIDANCE = '如需反馈，请记录错误码和操作步骤，隐去账号、路径和密钥。'

export const withErrorLogGuidance = (message) => {
  const text = String(message || '').trim() || '操作失败'
  if (text.includes(ERROR_LOG_GUIDANCE)) return text
  return `${text}\n\n${ERROR_LOG_GUIDANCE}`
}

export const showErrorAlert = (message) => {
  if (!process.client || typeof window === 'undefined') return
  void appAlert(withErrorLogGuidance(message))
}
