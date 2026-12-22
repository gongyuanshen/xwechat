export const BLOCKING_MODAL_SELECTOR = [
  '[aria-modal="true"]',
  'dialog[open]',
  '.ui-select-menu',
  '.settings-dialog',
  '.glass-modal-backdrop',
  '.account-info-dialog',
  '.chat-export-backdrop',
  '.ais-dialog-overlay',
  '.lss-overlay',
  '.guide-dialog-overlay',
].join(', ')

export const SUB_DIALOG_HIGHER_MODAL_SELECTOR = 'dialog[open], .ui-select-menu'

export const SETTINGS_SUB_MODAL_SELECTOR = 'dialog[open], .ui-select-menu, .ais-dialog-overlay, .lss-overlay'

export const TOP_PRIORITY_MODAL_SELECTOR = 'dialog[open], .ui-select-menu, .settings-dialog, .ais-dialog-overlay, .lss-overlay'

export const SIDEBAR_HIGHER_MODAL_SELECTOR = [
  'dialog[open]',
  '.ui-select-menu',
  '.settings-dialog',
  '.ais-dialog-overlay',
  '.lss-overlay',
  '.guide-dialog-overlay',
  '.chat-export-backdrop',
  '.global-search-backdrop',
  '.quick-switcher-backdrop',
  '.matter-shade',
  '.library-shade',
  '.app-export-backdrop',
].join(', ')

export const SNS_EXTERNAL_MODAL_SELECTOR = [
  'dialog[open]:not(.sns-interactions)',
  '.ui-select-menu',
  '.settings-dialog',
  '.account-info-dialog',
  '.global-search-backdrop',
  '.quick-switcher-backdrop',
  '.ais-dialog-overlay',
  '.lss-overlay',
  '.guide-dialog-overlay',
  '[aria-labelledby="account-export-title"]',
].join(', ')

export const hasBlockingModal = (selector = BLOCKING_MODAL_SELECTOR) => {
  if (typeof document === 'undefined') return false
  return Boolean(document.querySelector(selector))
}

export const isEditableOrMediaKeyTarget = (target) => {
  if (!target) return false
  const tag = String(target.tagName || '').toUpperCase()
  return Boolean(
    tag === 'INPUT'
    || tag === 'TEXTAREA'
    || tag === 'SELECT'
    || tag === 'VIDEO'
    || tag === 'AUDIO'
    || target.isContentEditable
  )
}
