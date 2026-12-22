import { mount } from '@vue/test-utils'
import { defineComponent, h, nextTick } from 'vue'
import { afterEach, expect, it, vi } from 'vitest'
import ErrorNotice from '../components/ErrorNotice.vue'
import ErrorReferenceDialog from '../components/ErrorReferenceDialog.vue'
import DiagnosticsPanel from '../components/DiagnosticsPanel.vue'
import SendReceiptCapsule from '../components/chat/SendReceiptCapsule.vue'
import { useErrorReference } from '../composables/useErrorReference'
import { errorCategories, errorReferences, errorReferenceQuery, findErrorReferences } from '../lib/error-reference'
import nativeErrors from '../../src/wechat_decrypt_tool/native_send/errors.py?raw'
import directoryRoutes from '../../src/wechat_decrypt_tool/routers/wechat_detection.py?raw'
import refreshRoutes from '../../src/wechat_decrypt_tool/routers/snapshot_refresh.py?raw'

const useDialog = () => document.querySelector('[data-testid="error-reference-dialog"]')
const input = () => useDialog().querySelector('input')
const rows = () => [...useDialog().querySelectorAll('[data-testid="error-ref-item"]')]
const click = async (element) => { element.click(); await nextTick() }
const fill = async (value) => { input().value = value; input().dispatchEvent(new Event('input', { bubbles: true })); await nextTick() }
let wrapper

function host({ message = '', code = '' } = {}) {
  const navigation = useErrorReference()
  navigation.closeErrorReference()
  wrapper = mount(defineComponent({
    setup: () => () => h('div', [
      h(DiagnosticsPanel, { onOpenErrorReference: () => navigation.openErrorReference() }),
      h(ErrorNotice, { message, code }),
      h(SendReceiptCapsule, { receipt: { receiptState: 'needs_review', errorCode: 'WECHAT_NATIVE_SEND_UNKNOWN' } }),
      navigation.request.value ? h(ErrorReferenceDialog) : null,
    ]),
  }), { attachTo: document.body, global: { components: { ErrorNotice } } })
  return navigation
}

afterEach(() => {
  wrapper?.unmount(); wrapper = null
  useErrorReference().closeErrorReference()
  vi.unstubAllGlobals()
})

it('opens offline from Diagnostics, filters keywords and categories, and restores focus after Escape', async () => {
  const fetch = vi.fn(() => { throw new Error('offline') })
  vi.stubGlobal('$fetch', fetch)
  vi.stubGlobal('fetch', fetch)
  host()
  const launcher = wrapper.get('[data-testid="diag-open-error-ref-btn"]').element
  launcher.focus()
  await click(launcher)
  expect(useDialog().open).toBe(true)
  expect(document.activeElement).toBe(input())
  expect(rows()).toHaveLength(errorReferences.length)
  await fill('快照 磁盘')
  expect(rows().map(row => row.dataset.code)).toEqual(['snapshot_build_failed', 'snapshot_refresh_failed'])
  await click(useDialog().querySelector('[data-testid="error-ref-clear-btn"]'))
  await click(useDialog().querySelector('[data-testid="error-ref-cat-lock"]'))
  expect(rows()).toHaveLength(errorCategories.find(group => group.id === 'lock').count)
  const bubbled = vi.fn()
  window.addEventListener('keydown', bubbled)
  try {
    input().dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', isComposing: true, bubbles: true }))
    await nextTick()
    expect(useDialog()).not.toBeNull()
    input().dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    await nextTick()
    expect(useDialog()).toBeNull()
    expect(bubbled).not.toHaveBeenCalled()
    expect(document.activeElement).toBe(launcher)
    expect(fetch).not.toHaveBeenCalled()
  } finally { window.removeEventListener('keydown', bubbled) }
})

it('uses the exact known code without storing or copying the private exception text', async () => {
  const secret = '合成联系人蓝湖 C:/Users/private/demo.db'
  const nav = host({ message: secret, code: 'snapshot_refresh_failed' })
  await click(wrapper.get('[data-testid="error-notice-guide-btn"]').element)
  expect(nav.request.value).toEqual({ query: 'snapshot_refresh_failed' })
  expect(input().value).toBe('snapshot_refresh_failed')
  expect(rows().map(row => row.dataset.code)).toEqual(['snapshot_refresh_failed'])
  expect(useDialog().textContent).not.toContain(secret)
  expect(errorReferenceQuery('', `失败（NEW_MESSAGE_DETECTION_FAILED）：${secret}`)).toBe('NEW_MESSAGE_DETECTION_FAILED')
  expect(errorReferenceQuery('', secret)).toBe('')
  expect(errorReferenceQuery('wxid_PRIVATE_EXAMPLE', secret)).toBe('')
})

it('directs feedback to redacted diagnostics instead of asking for the raw log', async () => {
  const openDialog = vi.fn()
  vi.stubGlobal('useSettingsDialog', () => ({ openDialog }))
  host({ message: '请求失败' })
  expect(wrapper.get('.error-notice').text()).toContain('脱敏诊断包')
  expect(wrapper.text()).not.toContain('将日志文件发送')
  await wrapper.get('[data-testid="error-notice-settings-btn"]').trigger('click')
  expect(openDialog).toHaveBeenCalledExactlyOnceWith('diagnostics')
})

it('maps the connection, native and friend failure codes to exact local troubleshooting actions', () => {
  const codes = new Set([
    ...nativeErrors.match(/\bWECHAT_(?:NATIVE|FRIEND)_[A-Z_]+\b/g),
    ...directoryRoutes.match(/\bWECHAT_DISCOVERY_[A-Z_]+\b/g),
    ...refreshRoutes.match(/\bsaved_key_check_[a-z_]+\b/g),
  ])
  for (const code of codes) {
    expect(errorReferenceQuery('', '错误：' + code + ' private text')).toBe(code)
    const items = findErrorReferences(code.toLowerCase(), '')
    expect(items.map(item => item.code)).toEqual([code])
    expect(items[0].actions[0]).toBeTruthy()
  }
  expect(findErrorReferences('UAC', 'setup').map(item => item.code)).toContain('WECHAT_DISCOVERY_DENIED')
  expect(findErrorReferences('目录 只读', 'snapshot').length).toBeGreaterThan(0)
})

it('shows an empty state for an unknown code, while an uncoded error starts with the full guide', async () => {
  const nav = host({ message: '私密报错正文不作为查询词' })
  await click(wrapper.get('[data-testid="error-notice-guide-btn"]').element)
  expect(input().value).toBe('')
  await click(useDialog().querySelector('[data-testid="error-ref-cat-desktop"]'))
  nav.openErrorReference('WECHAT_NATIVE_FUTURE_ERROR')
  await nextTick()
  expect(useDialog().querySelector('[data-testid="error-ref-cat-all"]').getAttribute('aria-pressed')).toBe('true')
  expect(input().value).toBe('WECHAT_NATIVE_FUTURE_ERROR')
  expect(useDialog().querySelector('[data-testid="error-ref-empty"]').textContent).toContain('没有找到匹配条目')
  await click(useDialog().querySelector('[data-testid="error-ref-clear-btn"]'))
  expect(rows()).toHaveLength(errorReferences.length)
})

it('receipt lookup does not perform a retry or claim unknown delivery succeeded', async () => {
  host()
  await wrapper.get('[data-testid="send-receipt-pill"]').trigger('click')
  await click(wrapper.get('[data-testid="send-receipt-error-guide"]').element)
  expect(rows().map(row => row.dataset.code)).toEqual(['WECHAT_NATIVE_SEND_UNKNOWN'])
  expect(rows()[0].textContent).toContain('不自动重试')
  expect(wrapper.find('[data-testid="manual-resend-btn"]').exists()).toBe(false)
})

it('ships unique codes and keeps existing uncoded symptoms as topics rather than inventing codes', () => {
  const coded = errorReferences.filter(item => item.code).map(item => item.code.toUpperCase())
  expect(new Set(coded).size).toBe(coded.length)
  expect(errorReferences.filter(item => !item.code).map(item => item.category)).toEqual(['setup', 'setup', 'desktop'])
})
