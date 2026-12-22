const MODIFIER_KEYS = new Set(['Control', 'Shift', 'Alt', 'Meta', 'OS'])

const SPECIAL_KEY_MAP = {
  ' ': 'Space',
  Spacebar: 'Space',
  Escape: 'Escape',
  Enter: 'Return',
  Tab: 'Tab',
  Backspace: 'Backspace',
  Delete: 'Delete',
  Insert: 'Insert',
  Home: 'Home',
  End: 'End',
  PageUp: 'PageUp',
  PageDown: 'PageDown',
  ArrowUp: 'Up',
  ArrowDown: 'Down',
  ArrowLeft: 'Left',
  ArrowRight: 'Right',
  Plus: 'Plus',
  '+': 'Plus',
  '-': 'Minus',
  '=': 'Equal',
}

const RESERVED_SHORTCUTS = new Set([
  'Alt+F4',
  'CommandOrControl+Alt+Delete',
  'CommandOrControl+Shift+Escape',
])

const CODE_LETTER_RE = /^Key([A-Z])$/
const CODE_DIGIT_RE = /^Digit([0-9])$/
const FUNCTION_KEY_RE = /^F([1-9]|1[0-2]|1[3-9]|2[0-4])$/i

export function normalizeAcceleratorKey(event) {
  const rawKey = String(event?.key || '')
  const rawCode = String(event?.code || '')

  if (!rawKey && !rawCode) return ''
  if (MODIFIER_KEYS.has(rawKey)) return ''

  if (SPECIAL_KEY_MAP[rawKey]) return SPECIAL_KEY_MAP[rawKey]

  const letterMatch = CODE_LETTER_RE.exec(rawCode)
  if (letterMatch) return letterMatch[1]

  const digitMatch = CODE_DIGIT_RE.exec(rawCode)
  if (digitMatch) return digitMatch[1]

  if (FUNCTION_KEY_RE.test(rawKey)) return rawKey.toUpperCase()
  if (FUNCTION_KEY_RE.test(rawCode)) return rawCode.toUpperCase()

  if (rawKey.length === 1 && /^[a-z0-9]$/i.test(rawKey)) {
    return rawKey.toUpperCase()
  }

  return ''
}

/**
 * Convert a KeyboardEvent into an Electron globalShortcut accelerator string.
 * Returns { ok, accelerator, error } — never silently drops invalid input.
 */
export function keyboardEventToAccelerator(event) {
  if (!event) {
    return { ok: false, accelerator: '', error: '未捕获到键盘事件' }
  }
  const key = normalizeAcceleratorKey(event)
  if (!key) {
    return { ok: false, accelerator: '', error: '请同时按下至少一个修饰键和普通按键（如 Ctrl+Alt+W）' }
  }

  const modifiers = []
  if (event.ctrlKey || event.metaKey) modifiers.push('CommandOrControl')
  if (event.altKey) modifiers.push('Alt')
  if (event.shiftKey) modifiers.push('Shift')

  if (modifiers.length === 0) {
    return { ok: false, accelerator: '', error: '全局快捷键必须包含 Ctrl、Alt 或 Shift 修饰键' }
  }

  const accelerator = [...modifiers, key].join('+')
  if (RESERVED_SHORTCUTS.has(accelerator)) {
    return { ok: false, accelerator: '', error: `快捷键 ${formatAcceleratorLabel(accelerator)} 为系统保留组合，请更换其他组合` }
  }

  return { ok: true, accelerator, error: '' }
}

export function formatAcceleratorLabel(accelerator) {
  const raw = String(accelerator || '').trim()
  if (!raw) return '未设置'
  return raw
    .split('+')
    .map((part) => {
      const token = part.trim()
      if (token === 'CommandOrControl' || token === 'CmdOrCtrl') return 'Ctrl'
      if (token === 'Return') return 'Enter'
      return token
    })
    .join(' + ')
}

export function validateTimeHHMM(value) {
  const raw = String(value || '').trim()
  return /^([01]\d|2[0-3]):[0-5]\d$/.test(raw)
}
