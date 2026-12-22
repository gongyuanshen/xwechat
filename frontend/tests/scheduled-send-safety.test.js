import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import ScheduleSendPopover from '../components/chat/ScheduleSendPopover.vue'
import { computeSchedulePreset, getScheduledJobStateMeta, parseLocalDateTimeInput } from '../utils/scheduledSend'

const account = 'wxid_fixture_owner', username = 'wxid_fixture_peer'
const row = (status, extra = {}) => ({ account, username, job_id: `job-${status}`, status, schedule_type: 'once',
  scheduled_at: 1900000000, total_segments: 2, last_sent_count: 0, has_failed_run_receipts: false,
  needs_review: status === 'needs_review', updated_at: 1800000000, run_count: 0, segment_results: [],
  segments: [{ content: 'Synthetic scheduled content', mentions: [] }, { content: 'Last', mentions: [] }], ...extra })
const actionButtons = wrapper => wrapper.findAll('button[data-testid^="job-"]').map(button => button.attributes('data-testid'))
let wrapper
afterEach(() => { wrapper?.unmount(); wrapper = null })

async function showJobs(jobs) {
  const api = { listScheduledSends: vi.fn().mockResolvedValue({ jobs, total: jobs.length }),
    runScheduledSendNow: vi.fn(), resumeScheduledSend: vi.fn(), reviewScheduledSend: vi.fn(), cancelScheduledSend: vi.fn() }
  wrapper = mount(ScheduleSendPopover, { props: { open: true, account, username, api } })
  await flushPromises()
  await wrapper.get('[data-testid="schedule-tab-jobs"]').trigger('click')
  await flushPromises()
  return api
}

async function openComposer() {
  const api = { listScheduledSends: vi.fn().mockResolvedValue({ jobs: [], total: 0 }), createScheduledSend: vi.fn() }
  wrapper = mount(ScheduleSendPopover, { props: { open: true, account, username, api, seedText: 'Synthetic draft' } })
  await flushPromises()
  return api
}

it.each([{ account: 'other' }, { username: 'other' }, { status: 'completed' }, { job_id: '' },
  { has_failed_run_receipts: true }, { scheduled_at: 42 }, { segments: [{ content: 'Other text', mentions: [] }] },
  { run_count: 1 }, { needs_review: true }])('keeps the draft until a scoped creation receipt is confirmed (%j)', async invalid => {
  const api = await openComposer()
  api.createScheduledSend.mockImplementation(async payload => ({ job: row('pending', { ...payload, total_segments: 1, ...invalid }) }))
  await wrapper.vm.handleSubmit()
  expect(wrapper.emitted('scheduled')).toBeUndefined()
  expect(wrapper.vm.bubbles[0].content).toBe('Synthetic draft')
  expect(wrapper.vm.formError).toContain('未确认')
  await wrapper.vm.handleSubmit()
  expect(api.createScheduledSend).toHaveBeenCalledTimes(1)
  await wrapper.get('[data-testid="schedule-tab-jobs"]').trigger('click')
  await flushPromises()
  expect(api.createScheduledSend).toHaveBeenCalledTimes(1)
})

it('accepts only the original draft on a matching creation receipt', async () => {
  const api = await openComposer()
  let job
  api.createScheduledSend.mockImplementation(async payload => {
    job = row('pending', { ...payload, total_segments: 1 })
    return { job }
  })
  await wrapper.vm.handleSubmit()
  expect(wrapper.emitted('scheduled')).toEqual([[{ job, consumedSeed: true }]])
  expect(wrapper.vm.activeTab).toBe('jobs')
})

it.each(['switch', 'reopen'])('discards a late create receipt after %s even for the original scope', async mode => {
  const api = await openComposer()
  let finish
  api.createScheduledSend.mockReturnValue(new Promise(resolve => { finish = resolve }))
  const pending = wrapper.vm.handleSubmit()
  await wrapper.setProps(mode === 'switch' ? { account: 'other' } : { open: false })
  await wrapper.setProps({ open: true, account, seedText: 'New draft' })
  await flushPromises()
  const reads = api.listScheduledSends.mock.calls.length
  finish({ job: row('pending') })
  await pending
  expect(wrapper.emitted('scheduled')).toBeUndefined()
  expect(wrapper.vm.activeTab).toBe('compose')
  expect(wrapper.vm.bubbles[0].content).toBe('New draft')
  expect(api.listScheduledSends).toHaveBeenCalledTimes(reads)
})

it('requires a fresh read after a lost review response instead of offering a replay', async () => {
  const api = await showJobs([row('needs_review')])
  api.reviewScheduledSend.mockRejectedValue(new Error('Lost response'))
  await wrapper.get('[data-testid="job-review-observed-sent-btn"]').trigger('click')
  await flushPromises()
  expect(wrapper.get('[data-testid="schedule-jobs-error"]').text()).toContain('未确认')
  expect(actionButtons(wrapper)).toEqual([])
  api.listScheduledSends.mockResolvedValue({ jobs: [row('completed')], total: 1 })
  await wrapper.get('[data-testid="schedule-jobs-refresh-btn"]').trigger('click')
  await flushPromises()
  expect(api.reviewScheduledSend).toHaveBeenCalledTimes(1)
  expect(actionButtons(wrapper)).toEqual(['job-delete-btn'])
})

it('does not attach an earlier account review error to a newly opened conversation', async () => {
  const api = await showJobs([row('needs_review')])
  let rejectReview
  api.reviewScheduledSend.mockReturnValue(new Promise((_, reject) => { rejectReview = reject }))
  await wrapper.get('[data-testid="job-review-observed-sent-btn"]').trigger('click')
  api.listScheduledSends.mockResolvedValue({ jobs: [row('needs_review', { username: 'other' })], total: 1 })
  await wrapper.setProps({ username: 'other' })
  await flushPromises()
  rejectReview(new Error('Private review detail'))
  await flushPromises()
  expect(wrapper.text()).not.toContain('Private review detail')
  expect(wrapper.find('[data-testid="schedule-jobs-error"]').exists()).toBe(false)
  expect(wrapper.find('[data-testid="job-review-observed-sent-btn"]').exists()).toBe(true)
})

it.each([undefined, 'stale', 'PENDING'])('never presents an invalid status as actionable pending (%s)', async status => {
  const api = await showJobs([row(status, { state: 'pending' })])
  const card = wrapper.get('[data-testid="scheduled-job-card"]')
  expect(card.text()).toContain('无法识别任务状态')
  expect(actionButtons(card)).toEqual([])
  expect(api.runScheduledSendNow).not.toHaveBeenCalled()
})

it('protects unknown outcomes and keeps a paused partial job from being requeued', async () => {
  const api = await showJobs([
    row('needs_review'),
    row('paused', { has_failed_run_receipts: true, last_sent_count: 1 }),
    row('missed', { has_failed_run_receipts: true, last_sent_count: 1 }),
    row('completed', { review_resolution: 'observed_sent' }),
  ])
  const [review, paused, missed, closed] = wrapper.findAll('[data-testid="scheduled-job-card"]')
  expect(actionButtons(review)).toEqual(['job-review-observed-sent-btn', 'job-review-confirmed-not-sent-btn'])
  expect(actionButtons(paused)).toEqual(['job-cancel-btn'])
  expect(actionButtons(missed)).toEqual(['job-cancel-btn'])
  expect(paused.text()).toContain('上次记录 1 条分段回执')
  expect(closed.text()).toContain('已人工核对发出，旧任务已结束。')
  for (const method of ['runScheduledSendNow', 'resumeScheduledSend', 'reviewScheduledSend', 'cancelScheduledSend']) {
    expect(api[method]).not.toHaveBeenCalled()
  }
})

it.each([{ account: 'wxid_foreign' }, { username: 'wxid_other_peer' }])('rejects out-of-scope records and their content (%j)', async foreign => {
  const api = await showJobs([row('pending', { ...foreign, segments: [{ content: 'Foreign fixture content' }] })])
  expect(wrapper.get('[data-testid="schedule-jobs-error"]').text()).toContain('排程任务不属于当前账号或会话')
  expect(wrapper.find('[data-testid="scheduled-job-card"]').exists()).toBe(false)
  expect(wrapper.text()).not.toContain('Foreign fixture content')
  expect(api.runScheduledSendNow).not.toHaveBeenCalled()
  expect(wrapper.emitted('jobs-updated')).toBeUndefined()
})

it('does not confuse past successful receipts with an incomplete scheduled run', () => {
  const previous = row('missed', { has_failed_run_receipts: false, last_sent_count: 2 })
  expect(getScheduledJobStateMeta(previous)).toMatchObject({ key: 'missed', canManualReschedule: true, allowAutoResend: false })
  const allRecorded = row('blocked', { has_failed_run_receipts: true, last_sent_count: 2 })
  expect(getScheduledJobStateMeta(allRecorded)).toMatchObject({ key: 'partial', canManualRunNow: false, canResume: false })
})

it('does not assume a missing failure receipt marker means the task is safe to resume', async () => {
  const api = await showJobs([row('blocked', { last_sent_count: 1, has_failed_run_receipts: undefined })])
  expect(wrapper.get('[data-testid="schedule-jobs-error"]').text()).toContain('缺少有效的上次执行回执状态')
  expect(wrapper.find('[data-testid="scheduled-job-card"]').exists()).toBe(false)
  expect(api.resumeScheduledSend).not.toHaveBeenCalled()
})

it('offers all seven presets with local second precision and rejects a nonexistent date', async () => {
  await openComposer()
  const now = new Date(2026, 11, 31, 8, 59, 37)
  const presets = wrapper.findAll('[data-preset-id]').map(item => item.attributes('data-preset-id'))
  expect(presets).toEqual(['10s', '1m', '10m', '1h', 'tonight_20', 'tomorrow_09', 'daily_09'])
  const times = presets.map(id => computeSchedulePreset(id, now))
  expect(times.slice(0, 4).map(item => item.runAtMs - now.getTime())).toEqual([10000, 60000, 600000, 3600000])
  expect(times.slice(4).map(item => item.localInputValue)).toEqual([
    '2026-12-31T20:00', '2027-01-01T09:00', '2026-12-31T09:00'
  ])
  expect(times[6].recurrence).toBe('daily')
  for (const item of times) expect(parseLocalDateTimeInput(item.localInputValue)).toBe(item.runAtMs)
  expect(parseLocalDateTimeInput('2027-02-29T09:30')).toBeNull()
})

it('never rolls an expired selection forward or submits an empty bubble', async () => {
  const api = await openComposer()
  wrapper.vm.customTimeInput = '2020-02-29T09:30'
  await wrapper.vm.handleSubmit()
  expect(wrapper.vm.formError).toContain('晚于')
  wrapper.vm.applyPreset('1m')
  await wrapper.get('[data-testid="multi-send-add-btn"]').trigger('click')
  await wrapper.vm.handleSubmit()
  expect(wrapper.vm.formError).toContain('第 2 条')
  expect(api.createScheduledSend).not.toHaveBeenCalled()
})

it('sends the last observed version and only an explicit remaining suffix, never a stale action', async () => {
  const job = row('blocked', { has_failed_run_receipts: true, last_sent_count: 1, run_count: 1 })
  const api = await showJobs([job])
  expect(actionButtons(wrapper)).toEqual(['job-blocked-run-now-btn', 'job-cancel-btn'])
  api.runScheduledSendNow.mockResolvedValue({ job: { ...job, job_id: 'different' } })
  await wrapper.get('[data-testid="job-blocked-run-now-btn"]').trigger('click')
  await flushPromises()
  expect(api.runScheduledSendNow).toHaveBeenCalledWith(job.job_id, {
    account, username, updated_at: job.updated_at, status: 'blocked', run_count: 1, resume_remaining: true
  })
  expect(wrapper.get('[data-testid="schedule-jobs-error"]').text()).toContain('回执不匹配')
  expect(actionButtons(wrapper)).toEqual([])
})

it.each([['completed', 'observed_sent', '人工确认已发出'], ['cancelled', 'confirmed_not_sent', '人工确认未发出']])(
  'retains the original receipt but labels its manual resolution (%s)', async (status, review_resolution, label) => {
    const segments = [{ status: 'outcome_unknown' }, { status: 'aborted' }]
    await showJobs([row(status, { review_resolution, segment_results: segments })])
    const lines = wrapper.findAll('ol li')
    expect(lines[0].text()).toContain(label)
    expect(lines[0].text()).not.toContain('结果待核实')
    expect(lines[1].text()).toContain('未发送')
    expect(segments[0].status).toBe('outcome_unknown')
  })

it('consumes an exactly split draft but never one modified in the meantime', async () => {
  const api = await openComposer()
  await wrapper.setProps({ seedText: 'One\n\nTwo', open: false })
  await wrapper.setProps({ open: true })
  await flushPromises()
  api.createScheduledSend.mockImplementation(async payload => ({ job: row('pending', payload) }))
  await wrapper.get('[data-testid="multi-send-split-btn"]').trigger('click')
  await wrapper.vm.handleSubmit()
  expect(wrapper.emitted('scheduled')[0][0].consumedSeed).toBe(true)
})

it('uses one active read per page and aborts an old request after a scope switch', async () => {
  const api = await showJobs([row('pending')])
  let finish
  api.listScheduledSends.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
  const pending = wrapper.vm.loadJobs()
  const old = api.listScheduledSends.mock.lastCall[0]
  api.listScheduledSends.mockResolvedValue({ jobs: [], total: 0 })
  await wrapper.setProps({ username: 'other' })
  expect(old.signal.aborted).toBe(true)
  finish({ jobs: [row('pending')], total: 1 })
  await pending
  expect(wrapper.vm.jobs).toEqual([])
})

it('previews the scheduler clock and ordered bubbles without consuming the draft or submitting', async () => {
  const api = await openComposer()
  api.previewScheduledSend = vi.fn(async payload => ({
    account, username, occurrences: [0, 3, 4].map(days => payload.scheduled_at + days * 86400),
  }))
  await wrapper.get('[data-testid="schedule-custom-time-input"]').setValue('2030-03-01T09:00:00')
  await wrapper.get('[data-testid="schedule-recurrence-select"]').setValue('workdays')
  wrapper.vm.bubbles[0].quote = { display_name: '林舟', text: '原文' }
  await wrapper.get('[data-testid="multi-send-add-btn"]').trigger('click')
  await wrapper.findAll('[data-testid="multi-send-textarea"]')[1].setValue('第二条')
  const pending = JSON.stringify(wrapper.vm.bubbles)
  await wrapper.get('[data-testid="schedule-preview-btn"]').trigger('click')
  await flushPromises()
  const preview = wrapper.get('[data-testid="schedule-preview"]')
  expect(preview.findAll('ol')[0].findAll('li').map(item => item.text())).toEqual(['01', '04', '05'].map(d => `2030-03-${d} 09:00:00`))
  expect(preview.text()).toContain('不识别法定节假日')
  expect(preview.text()).toContain('引用 林舟：原文')
  expect(preview.text().indexOf('Synthetic draft')).toBeLessThan(preview.text().indexOf('第二条'))
  await preview.get('button').trigger('click')
  expect(wrapper.find('[data-testid="schedule-preview"]').exists()).toBe(false)
  expect(JSON.stringify(wrapper.vm.bubbles)).toBe(pending)
  expect(api.createScheduledSend).not.toHaveBeenCalled()
  expect(wrapper.emitted('scheduled')).toBeUndefined()
})

it('rejects a late preview after editing the draft or changing the recipient even on A → B → A', async () => {
  const api = await openComposer()
  for (const change of ['edit', 'recipient']) {
    let finish
    api.previewScheduledSend = vi.fn(() => new Promise(resolve => { finish = resolve }))
    await wrapper.get('[data-testid="schedule-preview-btn"]').trigger('click')
    const [payload, signal] = api.previewScheduledSend.mock.calls[0]
    if (change === 'edit') await wrapper.get('textarea').setValue('Edited draft')
    else {
      await wrapper.setProps({ username: 'other' })
      await wrapper.setProps({ username })
    }
    expect(signal.aborted).toBe(true)
    finish({ account, username, occurrences: [payload.scheduled_at] })
    await flushPromises()
    expect(wrapper.find('[data-testid="schedule-preview"]').exists()).toBe(false)
  }
  expect(api.createScheduledSend).not.toHaveBeenCalled()
})
