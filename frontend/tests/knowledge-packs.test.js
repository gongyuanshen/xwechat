import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import LibraryPage from '~/pages/library.vue'
import { usePrivacyStore } from '~/stores/privacy'
import { appDialog } from '~/composables/useAppDialog'

const request = vi.fn()
const fixtures = vi.hoisted(() => ({}))
vi.mock('~/stores/applicationAccounts', () => ({ useApplicationAccountsStore: () => fixtures.account }))
vi.mock('~/stores/chatAccounts', () => ({ useChatAccountsStore: () => fixtures.account }))
vi.mock('~/utils/aiDiagnostics', () => ({ aiTrace: () => 'trace', aiDiagnostics: () => ({ record: vi.fn() }) }))
vi.mock('~/composables/useLibraryApi', () => ({
  useLibraryApi: () => ({ listFolders: async () => [], listItems: async () => [], listSearches: async () => [] })
}))

const path = '/api/ai/knowledge'
const pack = { id: 'quote', title: '报价', enabled: false }
const custom = { id: 'custom', title: '自有话术', enabled: false }
const rule = {
  id: 'quote:1', pack_id: 'quote', title: '报价前确认范围', triggers: ['报价', '预算'],
  claim: '先问清需求', glossary: '预算上限', evidence: '需已确认的范围', withdrawn: false, source: null
}
const source = { filename: '合同 3#.pdf', file_hash: 'a'.repeat(64) }
const extracted = { account: 'a', text: '预览原文，仅供校对', skipped_images: 2, source, receipt: 'b'.repeat(64) }
const fields = { title: '续约', triggers: '年 费，延期', claim: '确认服务项', glossary: '年费', evidence: '最近一次讨论' }
const card = { ...fields, triggers: ['年 费', '延期'] }
const snapshot = (revision, extra = {}) => ({
  account: 'a', revision, packs: [pack, custom], cards: [rule],
  history: Array.from({ length: revision + 1 }, (_, i) => ({ revision: revision - i, summary: '版本说明' })), ...extra
})
let page
beforeEach(async () => {
  fixtures.account = {
    selectedAccount: ref('a'), revisions: ref({}), accounts: ['a', 'b'], chatAccounts: ['a', 'b'],
    ensureLoaded: vi.fn(), setSelectedAccount: value => { fixtures.account.selectedAccount.value = value }
  }
  vi.stubGlobal('useHead', vi.fn())
  vi.stubGlobal('useState', () => ref(null))
  vi.stubGlobal('useApiBase', () => '/api')
  vi.stubGlobal('$fetch', request)
  vi.stubGlobal('wechatDesktop', {
    onAppLockChanged: listener => { fixtures.lock = listener; return vi.fn() },
    onBackendChanging: listener => { fixtures.swap = listener; return vi.fn() }
  })
  page = mount(LibraryPage, { attachTo: document.body })
  await flushPromises()
})
afterEach(() => {
  page.unmount()
  request.mockReset()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

const button = text => page.findAll('button').find(b => b.text() === text)
const click = async text => {
  await button(text).trigger('click')
  await flushPromises()
}
async function open(initial = snapshot(0)) {
  request.mockResolvedValueOnce(initial)
  await click('沟通策略包')
}
async function choose(file = new File(['example'], source.filename)) {
  const input = page.get('dialog input[type="file"]')
  Object.defineProperty(input.element, 'files', { configurable: true, value: [file] })
  await input.trigger('change')
  await flushPromises()
}
async function fillCard() {
  await click('文档入库')
  request.mockResolvedValueOnce(extracted)
  await choose()
  for (const [name, value] of Object.entries(fields)) await page.get('[name="' + name + '"]').setValue(value)
}

it('opens on request only and issues account-bound, versioned pack and card changes', async () => {
  expect(request).not.toHaveBeenCalled()
  await open()
  expect(page.get('dialog[open]').attributes('aria-labelledby')).toBe('knowledge-title')
  expect(request).toHaveBeenCalledWith(path, expect.objectContaining({ query: { account: 'a' }, retry: 0, cache: 'no-store' }))
  expect(page.get('details').text()).toContain(rule.evidence)
  expect(page.get('details').text()).toContain(rule.triggers.join('、'))
  const changes = [
    ['启用此包', 'enable', pack.id, true, false],
    ['撤回此卡', 'withdraw', rule.id, true, true],
    ['恢复此卡', 'restore', rule.id, true, false],
    ['停用此包', 'disable', pack.id, false, false]
  ]
  for (const [revision, [label, action, id, enabled, withdrawn]] of changes.entries()) {
    request.mockResolvedValueOnce(snapshot(revision + 1, { packs: [{ ...pack, enabled }, custom], cards: [{ ...rule, withdrawn }] }))
    await click(label)
    expect(request.mock.lastCall).toEqual([path + '/change', expect.objectContaining({
      method: 'POST', retry: 0, body: { account: 'a', revision, action, id }
    })])
    expect(page.get('dialog header').text()).toContain('版本 ' + (revision + 1))
  }
})

it('confirms rollback and never treats rollback as moving the version number backwards', async () => {
  await open(snapshot(2))
  await click('版本历史')
  expect(button('回滚至版本 2')).toBeUndefined()
  const confirm = vi.spyOn(appDialog, 'confirm').mockResolvedValue(false)
  await click('回滚至版本 0')
  expect(request).toHaveBeenCalledTimes(1)
  confirm.mockResolvedValue(true)
  request.mockResolvedValueOnce(snapshot(3))
  await click('回滚至版本 0')
  expect(request.mock.lastCall[1].body).toEqual({ account: 'a', revision: 2, action: 'rollback', target: 0 })
  expect(page.get('dialog header').text()).toContain('版本 3')
})

it('sends a binary preview without exposing the filename in the URL; stores only a freshly confirmed card', async () => {
  usePrivacyStore().set(true)
  await open()
  await fillCard()
  const [url, options] = request.mock.lastCall
  expect(url).toBe(path + '/preview')
  expect(options.query).toEqual({ account: 'a' })
  expect(options.headers).toMatchObject({ 'X-Document-Name': encodeURIComponent(source.filename), 'Content-Type': 'application/octet-stream' })
  expect(options.body).toBeInstanceOf(File)
  expect(page.get('pre.privacy-blur').text()).toBe(extracted.text)
  expect(page.get('dialog').text()).toContain('已跳过 2 张图片')
  expect(page.get('[name="title"]').classes()).toContain('privacy-blur')
  const confirm = page.get('dialog input[type="checkbox"]')
  const form = page.get('dialog form')
  await form.trigger('submit')
  expect(request).toHaveBeenCalledTimes(2)
  await confirm.setValue(true)
  await page.get('[name="triggers"]').setValue('年费, 年 费')
  expect(confirm.element.checked).toBe(false)
  expect(confirm.element.disabled).toBe(true)
  await page.get('[name="triggers"]').setValue(fields.triggers)
  await confirm.setValue(true)
  request.mockResolvedValueOnce(snapshot(1, { cards: [rule, { ...card, source, id: 'custom:1', pack_id: 'custom', withdrawn: false }] }))
  await form.trigger('submit')
  await flushPromises()
  expect(request.mock.lastCall).toEqual([path + '/import', expect.objectContaining({
    method: 'POST', retry: 0, body: { account: 'a', revision: 0, source, receipt: extracted.receipt, confirmed: true, card }
  })])
  expect(page.get('details summary .privacy-blur').text()).toBe(card.title)
  expect(page.get('details dl.privacy-blur').text()).toContain(source.filename)
  expect(page.text()).not.toContain(extracted.text)
  expect(button('启用此包')).toBeDefined()
  await click('版本历史')
  expect(page.get('.version .privacy-blur').text()).toBe('版本说明')
})

it('preserves a corrected draft on conflict until explicit reread and fresh confirmation', async () => {
  await open()
  await fillCard()
  await page.get('dialog input[type="checkbox"]').setValue(true)
  request.mockRejectedValueOnce({ status: 409, data: { detail: '版本冲突' } })
  await page.get('dialog form').trigger('submit')
  await flushPromises()
  expect(page.get('dialog [role="alert"]').text()).toContain('版本冲突')
  expect(button('保存至自有话术').element.disabled).toBe(true)
  expect(page.get('[name="title"]').element.value).toBe(card.title)
  request.mockResolvedValueOnce(snapshot(1))
  await click('重新读取')
  expect(page.get('[name="claim"]').element.value).toBe(card.claim)
  expect(page.get('dialog input[type="checkbox"]').element.checked).toBe(false)
  expect(request).toHaveBeenCalledTimes(4)
  vi.spyOn(appDialog, 'confirm').mockResolvedValueOnce(false).mockResolvedValueOnce(true)
  await click('关闭')
  expect(page.find('dialog').exists()).toBe(true)
  await page.get('dialog').trigger('cancel')
  await flushPromises()
  expect(page.find('dialog').exists()).toBe(false)
})

it('discards a late document extraction on account switch without opening the new account', async () => {
  await open()
  await click('文档入库')
  let resolve
  request.mockImplementationOnce(() => new Promise(done => { resolve = done }))
  await choose()
  const signal = request.mock.lastCall[1].signal
  fixtures.account.selectedAccount.value = 'b'
  await flushPromises()
  expect(signal.aborted).toBe(true)
  resolve(extracted)
  await flushPromises()
  expect(page.find('dialog').exists()).toBe(false)
  expect(request).toHaveBeenCalledTimes(2)
  await open({ ...snapshot(0), account: 'b' })
  expect(request.mock.lastCall[1].query).toEqual({ account: 'b' })
  expect(page.text()).not.toContain(extracted.text)
})

it.each(['lock', 'swap'])('drops the preview and requires reopening after desktop %s', async event => {
  await open()
  await fillCard()
  const { signal } = request.mock.lastCall[1]
  fixtures[event](true)
  await flushPromises()
  expect(signal.aborted).toBe(true)
  expect(page.find('dialog').exists()).toBe(false)
  expect(button('沟通策略包').element.disabled).toBe(true)
  fixtures[event](false)
  await flushPromises()
  expect(page.text()).not.toContain(extracted.text)
  expect(request).toHaveBeenCalledTimes(2)
})

it('rejects empty, unsupported or oversized files locally; rejects an unrelated preview', async () => {
  await open()
  await click('文档入库')
  for (const file of [new File([], 'empty.txt'), new File(['.'], 'bad.exe'), { name: 'large.docx', size: 10 * 1024 * 1024 + 1 }]) {
    await choose(file)
    expect(page.get('dialog [role="alert"]').text()).toContain('不超过 10 MiB')
  }
  expect(request).toHaveBeenCalledTimes(1)
  for (const invalid of [{ account: 'b' }, { receipt: '' }, { source: { ...source, filename: '另一份.pdf' } }]) {
    request.mockResolvedValueOnce({ ...extracted, ...invalid })
    await choose()
    expect(page.get('dialog [role="alert"]').text()).toContain('文档预览')
    expect(page.text()).not.toContain(extracted.text)
  }
})

it.each([{ account: 'b' }, { packs: [] }, { revision: -1 }, { history: [] }, { cards: [] },
  { cards: [{ ...rule, withdrawn: 1 }] }, { cards: [{ ...rule, pack_id: 'custom', source: null }] }])(
  'does not present a corrupt or unrelated registry as available: %j', async invalid => {
    await open(snapshot(0, invalid))
    expect(page.get('dialog [role="alert"]').text()).toContain('回执无效')
    expect(page.text()).not.toContain(rule.title)
  }
)

it('blocks double submission and stale writes, then removes the document on lock', async () => {
  await open()
  await fillCard()
  await page.get('dialog input[type="checkbox"]').setValue(true)
  let finish
  request.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
  await page.get('dialog form').trigger('submit')
  await page.get('dialog form').trigger('submit')
  expect(request).toHaveBeenCalledTimes(3)
  expect(button('关闭').element.disabled).toBe(true)
  finish(snapshot(0))
  await flushPromises()
  expect(page.get('dialog [role="alert"]').text()).toContain('更新版本不符')
  request.mockRejectedValueOnce({ status: 423, data: { detail: '已锁定' } })
  await click('重新读取')
  expect(page.text()).not.toContain(extracted.text)
  expect(page.get('dialog [role="alert"]').text()).toContain('已锁定')
})
