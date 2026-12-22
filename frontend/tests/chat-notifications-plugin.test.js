import { effectScope, nextTick, reactive, ref } from 'vue'
import { flushPromises } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'

const stores = vi.hoisted(() => ({ accounts: null, privacy: null }))
vi.mock('~/stores/chatAccounts', () => ({ useChatAccountsStore: () => stores.accounts }))
vi.mock('~/stores/privacy', () => ({ usePrivacyStore: () => stores.privacy }))

let scope
afterEach(() => {
  scope?.stop()
  delete window.wechatDesktop
  vi.unstubAllGlobals()
})

it('syncs privacy before validated account context and never routes a stale account target', async () => {
  stores.accounts = reactive({ selectedAccount: 'a', loaded: false, accounts: [] })
  stores.privacy = reactive({ privacyMode: false, init() { this.privacyMode = true } })
  const target = ref(null)
  const router = { currentRoute: ref({ path: '/contacts' }), push: vi.fn(async () => {}) }
  const desktop = {
    setActiveAccount: vi.fn(async () => {}),
    setPrivacyMode: vi.fn(async () => {}),
    onChatNavigate: vi.fn(),
    onBackendChanging: vi.fn(),
    onAppLockChanged: vi.fn(),
    takeChatNavigation: vi.fn(),
  }
  window.wechatDesktop = desktop
  vi.stubGlobal('defineNuxtPlugin', setup => setup)
  vi.stubGlobal('useState', () => target)
  vi.stubGlobal('useRouter', () => router)
  const diagnostic = vi.fn()
  vi.stubGlobal('useAiApi', () => ({ diagnostic }))
  const { default: start } = await import('~/plugins/chat-notifications.client')
  scope = effectScope()
  scope.run(start)
  expect(desktop.setActiveAccount.mock.calls).toEqual([['']])
  expect(desktop.setPrivacyMode).toHaveBeenCalledWith(true)
  expect(desktop.setPrivacyMode.mock.invocationCallOrder[0]).toBeLessThan(desktop.setActiveAccount.mock.invocationCallOrder[0])

  stores.accounts.accounts = ['a', 'b']
  stores.accounts.loaded = true
  await nextTick()
  expect(desktop.setActiveAccount).toHaveBeenLastCalledWith('a')

  const trigger = desktop.onChatNavigate.mock.calls[0][0]
  let complete
  desktop.takeChatNavigation.mockReturnValueOnce(new Promise(resolve => { complete = resolve }))
  trigger()
  stores.accounts.selectedAccount = 'b'
  await nextTick()
  stores.accounts.selectedAccount = 'a'
  await nextTick()
  complete({ account: 'a', username: 'same-peer' })
  await flushPromises()
  expect(target.value).toBeNull()
  expect(router.push).not.toHaveBeenCalled()

  for (const revoke of [
    () => { stores.accounts.selectedAccount = 'b'; stores.accounts.selectedAccount = 'a' },
    () => { stores.privacy.privacyMode = false; stores.privacy.privacyMode = true },
    ...[desktop.onAppLockChanged, desktop.onBackendChanging].map(register => () => {
      const notify = register.mock.calls[0][0]
      notify(true); notify(false)
    })
  ]) {
    desktop.takeChatNavigation.mockReturnValueOnce(new Promise(resolve => { complete = resolve }))
    trigger()
    revoke()
    complete({ account: 'a', username: 'outdated' })
    await flushPromises()
    expect(target.value).toBeNull()
    expect(router.push).not.toHaveBeenCalled()
  }

  desktop.takeChatNavigation.mockResolvedValueOnce({ account: 'a', username: 'same-peer' })
  trigger()
  await flushPromises()
  expect(target.value).toMatchObject({ account: 'a', username: 'same-peer' })
  expect(router.push.mock.calls).toEqual([['/chat']])

  desktop.takeChatNavigation.mockReturnValueOnce(new Promise(resolve => { complete = resolve }))
  trigger()
  desktop.takeChatNavigation.mockResolvedValueOnce({ account: 'a', username: 'new-peer' })
  trigger()
  await flushPromises()
  complete({ account: 'a', username: 'older-peer' })
  await flushPromises()
  expect(target.value.username).toBe('new-peer')
  expect(router.push).toHaveBeenCalledTimes(2)

  // Failed route changes must not leave a target to open on a future visit.
  const error = new Error('PRIVATE_CONVERSATION')
  const log = vi.spyOn(console, 'error').mockImplementation(() => {})
  desktop.takeChatNavigation.mockResolvedValueOnce({ account: 'a', username: 'cancelled-peer' })
  router.push.mockResolvedValueOnce(error)
  trigger()
  await flushPromises()
  expect(target.value).toBeNull()
  expect(diagnostic).toHaveBeenCalledWith('navigation.failed', { component: 'notification' })
  expect(log).not.toHaveBeenCalledWith('桌面通知同步失败:', error)
  expect(JSON.stringify(diagnostic.mock.calls)).not.toContain('PRIVATE_CONVERSATION')
  log.mockRestore()
})

async function startReminders(first, path = '/') {
  const target = ref(null), diagnostic = vi.fn()
  const state = { 'ai-navigation-target': target }
  const desktop = {
    onAiNavigate: vi.fn(), onBackendChanging: vi.fn(), onAppLockChanged: vi.fn(),
    takeAiNavigation: vi.fn().mockResolvedValue(null).mockReturnValueOnce(first)
  }
  window.wechatDesktop = desktop
  vi.stubGlobal('defineNuxtPlugin', setup => setup)
  vi.stubGlobal('useState', (key, init) => state[key] ??= ref(init()))
  vi.stubGlobal('useAiApi', () => ({ diagnostic }))
  vi.stubGlobal('useRouter', () => ({ currentRoute: ref({ path }) }))
  vi.stubGlobal('navigateTo', vi.fn(async () => undefined))
  const { default: start } = await import('~/plugins/ai-notifications.client')
  start()
  return { target, desktop, trigger: desktop.onAiNavigate.mock.calls[0][0], diagnostic, state }
}

it('opens the auto-reply panel for an approval without handing off to the chat or switching account', async () => {
  const reminder = { account: 'a', reply_id: 'a'.repeat(32), reply_stage: 'approval' }
  const { target, desktop, state } = await startReminders(reminder)
  await flushPromises()
  expect(target.value).toBeNull()
  expect(navigateTo).not.toHaveBeenCalled()
  expect(state['settings-dialog-open'].value).toBe(true)
  expect(state['settings-dialog-focus-target'].value).toBe('auto-reply')
  expect(state['settings-dialog-reply-target'].value).toEqual(reminder)
  desktop.onAppLockChanged.mock.calls[0][0](true)
  expect(state['settings-dialog-reply-target'].value).toBeNull()
})

it.each(['/chat', '/chat/another'])('lets the chat consumer own the scheduled route change from %s', async path => {
  const job = { account: 'a', username: 'peer', scheduled_job_id: 'sched-0123456789abcdef' }
  const { target, diagnostic } = await startReminders(Promise.resolve(job), path)
  await flushPromises()
  expect(navigateTo).not.toHaveBeenCalled()
  expect(target.value).toEqual(job)
  expect(diagnostic).not.toHaveBeenCalled()
})

it('routes a scheduled notification from another page to chat', async () => {
  const job = { account: 'a', username: 'peer', scheduled_job_id: 'sched-0123456789abcdef' }
  const { target } = await startReminders(Promise.resolve(job), '/matters')
  await flushPromises()
  expect(navigateTo.mock.calls).toEqual([['/chat']])
  expect(target.value).toEqual(job)
})

it('consumes each reminder only through the desktop queue, not a stale event payload', async () => {
  const old = { account: 'a', matter_id: 'old' }
  const current = { account: 'b', task_id: 'new' }
  const { desktop, trigger, target } = await startReminders(Promise.resolve(old))
  await flushPromises()
  expect(navigateTo.mock.calls).toEqual([['/matters']])
  trigger(old)
  await flushPromises()
  expect(navigateTo).toHaveBeenCalledTimes(1)
  desktop.takeAiNavigation.mockResolvedValueOnce(current)
  trigger(old)
  await flushPromises()
  expect(navigateTo.mock.calls).toEqual([['/matters'], ['/chat']])
  expect(target.value).toEqual(current)
})

it.each(['onBackendChanging', 'onAppLockChanged'])('drops a late reminder after %s and does not replay it', async key => {
  let resolve
  const { target, desktop } = await startReminders(new Promise(done => { resolve = done }))
  const change = desktop[key].mock.calls[0][0]
  change(true); change(false)
  resolve({ account: 'a', matter_id: 'late' })
  await flushPromises()
  expect(target.value).toBeNull()
  expect(navigateTo).not.toHaveBeenCalled()
})

it('does not let a stale startup reply replace a later click or leave a failed target for future visits', async () => {
  let resolve
  const { target, desktop, trigger, diagnostic } = await startReminders(new Promise(done => { resolve = done }))
  const current = { account: 'b', matter_id: 'new' }
  desktop.takeAiNavigation.mockResolvedValueOnce(current)
  trigger()
  await flushPromises()
  resolve({ account: 'a', task_id: 'old' })
  await flushPromises()
  expect(target.value).toEqual(current)
  expect(navigateTo.mock.calls).toEqual([['/matters']])
  navigateTo.mockResolvedValueOnce(false)
  desktop.takeAiNavigation.mockResolvedValueOnce({ account: 'c', task_id: 'rejected' })
  trigger()
  await flushPromises()
  expect(target.value).toBeNull()
  expect(diagnostic).toHaveBeenCalledWith('navigation.failed', { component: 'notification' })
})
