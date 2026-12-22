import { flushPromises, mount } from '@vue/test-utils'
import { nextTick, ref } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import MatterCalendar from '~/components/MatterCalendar.vue'

const mocks = vi.hoisted(() => ({
  mattersList: vi.fn(),
  scheduledCalendar: vi.fn(),
  aiRequest: vi.fn(),
}))

vi.mock('~/composables/useMattersApi', () => ({
  useMattersApi: () => ({
    list: mocks.mattersList,
  }),
}))

vi.mock('~/composables/useAiApi', () => ({
  useAiApi: () => ({
    request: mocks.aiRequest,
  }),
}))

let wrapper
let states

function desktopSession() {
  const listeners = {}
  const subscribe = key => callback => {
    listeners[key] = callback
    return () => { delete listeners[key] }
  }
  vi.stubGlobal('wechatDesktop', {
    __brand: 'xwechat',
    platform: 'win32',
    onAppLockChanged: subscribe('locked'),
    onBackendChanging: subscribe('switching'),
  })
  return listeners
}

beforeEach(() => {
  vi.useFakeTimers()
  vi.setSystemTime(new Date(2026, 4, 1, 9, 0, 0))
  mocks.mattersList.mockReset()
  mocks.scheduledCalendar.mockReset()
  mocks.aiRequest.mockReset()
  states = {}
  vi.stubGlobal('useApi', () => ({ scheduledCalendar: mocks.scheduledCalendar }))
  vi.stubGlobal('useState', (key, init) => (states[key] ??= ref(init())))
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('MatterCalendar read-only follow-up window layer (#24)', () => {
  it('overlays read-only follow-up windows with distinct labels, zero model calls, and routes follow-up click to AutoReplySettings', async () => {
    const reminderTs = new Date(2026, 4, 1, 9, 30, 0).getTime() / 1000
    const schedTs = new Date(2026, 4, 1, 10, 0, 0).getTime() / 1000
    const followTs = new Date(2026, 4, 1, 11, 0, 0).getTime() / 1000

    mocks.mattersList.mockResolvedValue([
      { id: 'm1', account: 'acc-a', title: '确认合同', status: 'todo', due_at: reminderTs, reminder_enabled: true, revision: 1, reminder_revision: 1, notified_revision: null },
    ])
    mocks.scheduledCalendar.mockResolvedValue({
      account: 'acc-a',
      year: 2026,
      month: 5,
      jobs: [{ account: 'acc-a', username: 'wxid_sched', display_name: '项目助理', job_id: 'sched-0000000000000001', status: 'pending', planned_at: schedTs }],
    })
    mocks.aiRequest.mockResolvedValue({
      account: 'acc-a',
      year: 2026,
      month: 5,
      items: [{
        account: 'acc-a',
        session_id: 'wxid_peer',
        target_name: '客户王总',
        earliest_at: followTs,
        local_date: '2026-05-01',
        local_time: '11:00',
        wait_hours: 8,
        window_start: '10:00',
        window_end: '18:00',
        eligible_now: true,
        last_day: null,
      }],
    })

    wrapper = mount(MatterCalendar, { props: { account: 'acc-a', privacyMode: false, revision: 0 } })
    await flushPromises()

    // Layer is opt-in: zero follow-window calls before toggle.
    expect(mocks.aiRequest).not.toHaveBeenCalled()
    expect(wrapper.findAll('button.entry')).toHaveLength(2)

    // Toggle layer ON: reads follow-windows only, does NOT re-fetch reminders or schedules.
    await wrapper.get('[data-testid="toggle-follow-windows"]').trigger('click')
    await flushPromises()

    expect(mocks.aiRequest).toHaveBeenCalledTimes(1)
    expect(mocks.aiRequest).toHaveBeenCalledWith('/auto-reply/follow-windows', expect.objectContaining({
      query: { account: 'acc-a', year: 2026, month: 5 },
      signal: expect.any(AbortSignal),
      retry: 0,
    }))
    expect(mocks.mattersList).toHaveBeenCalledTimes(1)
    expect(mocks.scheduledCalendar).toHaveBeenCalledTimes(1)

    const entries = wrapper.findAll('button.entry')
    expect(entries).toHaveLength(3)
    expect(entries.map(el => el.attributes('data-entry-kind'))).toEqual(['matter', 'schedule', 'followup'])
    expect(entries[2].text()).toContain('11:00')
    expect(entries[2].text()).toContain('主动跟进窗口')
    expect(entries[2].text()).toContain('当前可跟进（10:00–18:00）')
    expect(entries[2].text()).toContain('客户王总')

    // Per-type breakdown separates all 3 event types clearly.
    const breakdown = wrapper.get('[data-testid="calendar-day-breakdown"]').text()
    expect(breakdown).toContain('事项提醒 1')
    expect(breakdown).toContain('定时消息 1')
    expect(breakdown).toContain('主动跟进窗口 1')

    // Clicking follow-up entry opens AutoReplySettings for that contact and does NOT emit generic 'open'.
    await entries[2].trigger('click')
    expect(wrapper.emitted('open')).toBeUndefined()
    expect(wrapper.emitted('open-followup')).toEqual([[{ account: 'acc-a', session_id: 'wxid_peer', follow_window: true }]])
    expect(states['settings-dialog-open'].value).toBe(true)
    expect(states['settings-dialog-focus-target'].value).toBe('auto-reply')
    expect(states['settings-dialog-reply-target'].value).toEqual({
      account: 'acc-a',
      reply_stage: 'paused',
      inbox: true,
      session_id: 'wxid_peer',
    })

    // Clicking reminder still emits 'open' with matter_id.
    await entries[0].trigger('click')
    expect(wrapper.emitted('open')).toEqual([[{ account: 'acc-a', matter_id: 'm1' }]])

    // Toggling OFF immediately removes follow-up entries without re-fetching base data.
    await wrapper.get('[data-testid="toggle-follow-windows"]').trigger('click')
    await nextTick()
    expect(wrapper.findAll('button.entry')).toHaveLength(2)
    expect(mocks.mattersList).toHaveBeenCalledTimes(1)
    expect(mocks.scheduledCalendar).toHaveBeenCalledTimes(1)
  })

  it('reports follow-up window failures separately without hiding reminders or schedules', async () => {
    const reminderTs = new Date(2026, 4, 1, 9, 30, 0).getTime() / 1000
    mocks.mattersList.mockResolvedValue([
      { id: 'm1', account: 'acc-a', title: '确认合同', status: 'todo', due_at: reminderTs, reminder_enabled: true, revision: 1, reminder_revision: 1, notified_revision: null },
    ])
    mocks.scheduledCalendar.mockImplementation(async (account, year, month) => ({ account, year, month, jobs: [] }))
    mocks.aiRequest.mockRejectedValueOnce(new Error('联系人跟进时段配置损坏'))

    wrapper = mount(MatterCalendar, { props: { account: 'acc-a', privacyMode: false, revision: 0 } })
    await flushPromises()
    await wrapper.get('[data-testid="toggle-follow-windows"]').trigger('click')
    await flushPromises()

    expect(wrapper.get('[role="alert"]').text()).toContain('主动跟进窗口读取失败：联系人跟进时段配置损坏')
    expect(wrapper.findAll('button.entry')).toHaveLength(1)
    expect(wrapper.findAll('button.entry')[0].text()).toContain('确认合同')

    // Rejects mismatched account/month payload explicitly instead of rendering wrong-account contacts.
    mocks.aiRequest.mockResolvedValueOnce({ account: 'acc-other', year: 2026, month: 6, items: [] })
    await wrapper.get('[aria-label="下个月"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('主动跟进窗口读取失败：主动跟进窗口响应与当前账号或月份不一致')
  })

  it('clears follow-up windows and discards late responses on privacy mode, desktop lock, HTTP 423, and A -> B -> A switch', async () => {
    const desktop = desktopSession()
    const reminderTs = new Date(2026, 4, 1, 9, 30, 0).getTime() / 1000
    const followTs = new Date(2026, 4, 1, 11, 0, 0).getTime() / 1000
    mocks.mattersList.mockImplementation(async account => ([
      { id: 'm1', account, title: '确认合同', status: 'todo', due_at: reminderTs, reminder_enabled: true, revision: 1, reminder_revision: 1, notified_revision: null },
    ]))
    mocks.scheduledCalendar.mockImplementation(async (account, year, month) => ({ account, year, month, jobs: [] }))

    const pending = []
    mocks.aiRequest.mockImplementation((_path, options) => new Promise((resolve, reject) => {
      pending.push({ account: options.query.account, signal: options.signal, resolve, reject })
    }))

    wrapper = mount(MatterCalendar, { props: { account: 'acc-a', privacyMode: false, revision: 0 } })
    await flushPromises()
    await wrapper.get('[data-testid="toggle-follow-windows"]').trigger('click')

    // Account round-trip A -> B -> A aborts prior requests and discards stale A response.
    await wrapper.setProps({ account: 'acc-b' })
    await wrapper.setProps({ account: 'acc-a' })
    expect(pending.map(p => p.signal.aborted)).toEqual([true, true, false])
    pending[2].resolve({
      account: 'acc-a', year: 2026, month: 5,
      items: [{ account: 'acc-a', session_id: 'current', target_name: '当前联系人', earliest_at: followTs, local_date: '2026-05-01', window_start: '10:00', window_end: '18:00', eligible_now: false }],
    })
    pending[0].resolve({
      account: 'acc-a', year: 2026, month: 5,
      items: [{ account: 'acc-a', session_id: 'stale', target_name: '过期联系人', earliest_at: followTs, local_date: '2026-05-01', window_start: '10:00', window_end: '18:00', eligible_now: false }],
    })
    await flushPromises()
    expect(wrapper.text()).toContain('当前联系人')
    expect(wrapper.text()).not.toContain('过期联系人')

    // Privacy mode immediately clears follow-up entries and disables toggle.
    await wrapper.setProps({ privacyMode: true })
    expect(wrapper.text()).not.toContain('当前联系人')
    expect(wrapper.get('[data-testid="toggle-follow-windows"]').element.disabled).toBe(true)
    expect(wrapper.get('[data-testid="follow-window-privacy-note"]').text()).toContain('隐私模式')
    await wrapper.setProps({ privacyMode: false })

    // Desktop lock immediately aborts and clears all entries.
    await wrapper.get('[data-testid="toggle-follow-windows"]').trigger('click')
    const inflightBeforeLock = pending.at(-1)
    desktop.locked(true)
    await nextTick()
    expect(inflightBeforeLock.signal.aborted).toBe(true)
    expect(wrapper.findAll('button.entry')).toHaveLength(0)
    expect(wrapper.get('[data-testid="calendar-suspended-notice"]').text()).toContain('已锁定')
    desktop.locked(false)
    await flushPromises()

    // HTTP 423 response wipes all entries and surfaces explicit lock error.
    await wrapper.get('[data-testid="toggle-follow-windows"]').trigger('click')
    const lockedReq = pending.at(-1)
    lockedReq.reject(Object.assign(new Error('应用已锁定，请先解锁'), { status: 423, statusCode: 423, code: 'APP_LOCK_LOCKED' }))
    await flushPromises()
    expect(wrapper.findAll('button.entry')).toHaveLength(0)
    expect(wrapper.get('[role="alert"]').text()).toContain('主动跟进窗口读取失败：应用已锁定')
  })
})
