import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import ContactMemoryPanel from '~/components/chat/ContactMemoryPanel.vue'
import { appDialog } from '~/composables/useAppDialog'

const request = vi.hoisted(() => vi.fn())
vi.mock('~/composables/useAiApi', () => ({ useAiApi: () => ({ request }) }))
const scope = { account: 'a', owner: 'me', username: 'peer', snapshotGeneration: 'legacy' }
const entry = { id: 7, label: '住址', text: '上海', status: 'pending', category: 'fact', source: 'origin', quote: '我住在上海', source_time: 100 }
const state = { ...scope, items: [entry], revision: '1'.repeat(32), observe: false, automatic: false, history: [],
  can_rollback: false, checked: 500, health: { conflicts: [], expired: [], orphaned: [], invalid: [], damaged: false } }
let view
afterEach(() => { view?.unmount(); request.mockReset(); vi.restoreAllMocks() })
async function open(data = state) {
  request.mockResolvedValueOnce(data)
  view = mount(ContactMemoryPanel, { props: { scope } })
  await flushPromises()
}
const button = name => view.findAll('button').find(b => b.text() === name)
const command = () => request.mock.lastCall[1].body.command

it('exposes peer evidence, records explicit decisions and uses the new revision', async () => {
  await open()
  expect(request).toHaveBeenCalledWith('/insights/contact-memory', expect.objectContaining({
    body: { ...scope, revision: '', command: { action: 'state' } }, method: 'POST', retry: 0
  }))
  expect(view.text()).toContain('我住在上海')
  const revision = '2'.repeat(32)
  request.mockResolvedValueOnce({ ...state, revision, items: [{ ...entry, status: 'active' }] })
  await button('通过').trigger('click')
  await flushPromises()
  expect(command()).toEqual({ action: 'approve', id: 7 })
  await button('已入库 1').trigger('click')
  await button('编辑').trigger('click')
  await view.get('textarea').setValue('苏州')
  request.mockResolvedValueOnce({ ...state, revision: '3'.repeat(32), items: [{ ...entry, status: 'active', text: '苏州' }] })
  await button('保存记忆').trigger('click')
  await flushPromises()
  expect(request.mock.lastCall[1].body.revision).toBe(revision)
  expect(command()).toEqual({ action: 'edit', id: 7, entry: { category: 'fact', label: '住址', text: '苏州', due_at: null } })
  expect(view.text()).toContain('苏州')
})

it('does not enable auto approval, clear or repair without confirmation', async () => {
  await open({ ...state, health: { ...state.health, invalid: [7] } })
  const confirm = vi.spyOn(appDialog, 'confirm').mockResolvedValue(false)
  const [, auto] = view.findAll('input[type=checkbox]')
  await auto.setValue(true)
  await flushPromises()
  expect(auto.element.checked).toBe(false)
  await button('清空此联系人记忆').trigger('click')
  await button('修复记忆').trigger('click')
  await flushPromises()
  expect(request).toHaveBeenCalledTimes(1)
  confirm.mockResolvedValue(true)
  request.mockResolvedValueOnce({ ...state, revision: '4'.repeat(32), automatic: true })
  await auto.setValue(true)
  await flushPromises()
  expect(command()).toEqual({ action: 'configure', observe: false, automatic: true })
  expect(auto.element.checked).toBe(true)
  request.mockResolvedValueOnce({ ...scope, revision: '', cleared: true })
  await button('清空此联系人记忆').trigger('click')
  await flushPromises()
  expect(view.text()).not.toContain('上海')
})

it('does not display a wrong owner or an unverified result', async () => {
  await open({ ...state, owner: 'other' })
  expect(view.text()).toContain('来源与当前会话不匹配')
  expect(view.text()).not.toContain('上海')
})

it.each([{ revision: '' }, { revision: 'stale' }, { items: [entry, entry] }, { items: [{ ...entry, status: 'hidden' }] },
  { history: [{ at: 123, action: 'unexpected' }] }])('refuses invalid version, history or queue data: %j', async patch => {
  await open({ ...state, ...patch })
  expect(view.text()).toContain('记忆回执无效')
  expect(view.text()).not.toContain('上海')
})

it('requires a reread on an uncertain write, and clears old data on lock', async () => {
  await open()
  request.mockRejectedValueOnce(new Error('disconnected'))
  await button('驳回').trigger('click')
  await flushPromises()
  expect(view.get('fieldset').element.disabled).toBe(true)
  expect(view.text()).toContain('重新读取后核对')
  request.mockRejectedValueOnce(Object.assign(new Error('已锁定'), { status: 423 }))
  await button('重新读取').trigger('click')
  await flushPromises()
  expect(view.text()).not.toContain('上海')
  expect(view.text()).toContain('已锁定')
})
