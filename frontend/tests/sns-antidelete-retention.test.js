import { flushPromises, mount } from '@vue/test-utils'
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useApi } from '~/composables/useApi'
import SnsPage from '~/pages/sns.vue'

let account, privacyMode, api, wrapper, lock
vi.mock('pinia', () => ({ storeToRefs: store => store }))
vi.mock('~/stores/chatAccounts', () => ({ useChatAccountsStore: () => ({ selectedAccount: account, ensureLoaded: vi.fn() }) }))
vi.mock('~/stores/privacy', () => ({ usePrivacyStore: () => ({ privacyMode, init: vi.fn() }) }))
vi.mock('~/composables/chat/useSnapshotRefresh', () => ({ useSnapshotRefresh: () => ({ syncing: ref(false) }) }))
vi.mock('~/lib/server-error-logging', () => ({ reportServerErrorFromError: vi.fn(), reportServerErrorFromResponse: vi.fn() }))

const postAId = '18446744073709551614'
const postBId = '18446744073709551613'

const postA = {
  id: postAId,
  username: 'friend_a',
  displayName: '好友甲',
  createTime: 1746064800,
  type: 1,
  contentDesc: '当前快照可见动态 A',
  media: [],
  likes: [],
  comments: [],
  retainedOnly: false,
  retainedLabel: '',
}

const postB = {
  id: postBId,
  username: 'friend_b',
  displayName: '好友乙',
  createTime: 1746061200,
  type: 1,
  contentDesc: '已消失的本地留存动态 B',
  media: [],
  likes: [],
  comments: [],
  retainedOnly: true,
  retainedLabel: '本地留存 · 当前快照不可见',
}

const retentionStatus = (changes = {}) => ({
  status: 'ok',
  account: 'a',
  enabled: false,
  retainedCount: 0,
  disappearedCount: 0,
  archiveSizeBytes: 0,
  lastGeneration: '',
  lastSnapshotVersion: '',
  lastArchivedAt: '',
  updatedAt: '',
  snapshotVersion: 'v2',
  badgeText: '本地留存 · 当前快照不可见',
  ...changes,
})

const timelinePage = (items, changes = {}) => ({
  account: 'a',
  snapshotVersion: 'v2',
  snapshotGeneration: 'generation-22222222222222222222222222222222',
  limit: 20,
  hasMore: false,
  timeline: items,
  ...changes,
})

const openPage = async () => {
  wrapper = mount(SnsPage, {
    attachTo: document.body,
    global: {
      directives: { 'chat-lazy-src': {} },
      stubs: {
        LivePhotoIcon: true,
        SnapshotRefreshControl: true,
        ErrorNotice: { props: ['message'], template: '<div role="alert">{{ message }}</div>' },
      },
    },
  })
  await flushPromises()
}

const openRetentionPanel = async () => {
  await wrapper.get('[data-sns-retention-settings-toggle]').trigger('click')
  await nextTick()
}

beforeEach(() => {
  process.client = true
  vi.useFakeTimers()
  account = ref('a')
  privacyMode = ref(false)
  window.wechatDesktop = {
    onAppLockChanged: fn => { lock = fn; return vi.fn() },
    onBackendChanging: () => vi.fn(),
  }
  api = {
    listSnsTimeline: vi.fn(async () => timelinePage([postA])),
    listSnsUsers: vi.fn(async () => ({ items: [{ username: 'friend_a', displayName: '好友甲', postCount: 1 }] })),
    listSnsInteractions: vi.fn(async () => ({
      account: 'a',
      snapshotVersion: 'v2',
      kind: 'all',
      incomplete: 0,
      nextCursor: null,
      items: [],
    })),
    listSnsCalendar: vi.fn(async ({ account: acc, year, month, snapshot_version }) => ({
      account: acc,
      year,
      month,
      snapshotVersion: snapshot_version,
      counts: {},
      total: 0,
      activeDays: 0,
      unreadable: 0,
      missingTime: 0,
    })),
    getSnsSnapshotStatus: vi.fn(async () => ({ status: 'ok', available: true, version: 'v2' })),
    getSnsRetention: vi.fn(async () => retentionStatus()),
    updateSnsRetention: vi.fn(async ({ account: acc, enabled }) => retentionStatus({
      account: acc,
      enabled,
      retainedCount: enabled ? 2 : 2,
      disappearedCount: enabled ? 1 : 1,
    })),
    clearSnsRetention: vi.fn(async ({ account: acc }) => retentionStatus({
      account: acc,
      enabled: true,
      retainedCount: 0,
      disappearedCount: 0,
      clearedPosts: 2,
      recoveredFromCorruption: false,
    })),
  }
  for (const [name, value] of Object.entries({
    ref,
    reactive,
    computed,
    watch,
    nextTick,
    onMounted,
    onUnmounted,
    useHead: vi.fn(),
    useApi: () => api,
    useState: () => ref(null),
    useApiBase: () => '/api',
    $fetch: vi.fn(async () => ({ wxid: 'a', nickname: '我' })),
  })) {
    vi.stubGlobal(name, value)
  }
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  vi.restoreAllMocks()
  vi.useRealTimers()
  vi.unstubAllGlobals()
  delete process.client
  delete window.wechatDesktop
})

describe('朋友圈防删本地只读留存', () => {
  it('真实 useApi 正确序列化留存接口及 retained_only 参数', async () => {
    const signal = new AbortController().signal
    await useApi().getSnsRetention({ account: 'a', signal })
    expect($fetch.mock.calls[0][0]).toBe('/sns/retention?account=a')
    expect($fetch.mock.calls[0][1]).toMatchObject({ signal, retry: 0 })

    await useApi().updateSnsRetention({ account: 'a', enabled: true, signal })
    expect($fetch.mock.calls[1][0]).toBe('/sns/retention')
    expect($fetch.mock.calls[1][1]).toMatchObject({
      method: 'PUT',
      body: { account: 'a', enabled: true },
      signal,
      retry: 0,
    })

    await useApi().clearSnsRetention({ account: 'a', signal })
    expect($fetch.mock.calls[2][0]).toBe('/sns/retention?account=a')
    expect($fetch.mock.calls[2][1]).toMatchObject({ method: 'DELETE', signal, retry: 0 })

    await useApi().listSnsTimeline({ account: 'a', retained_only: true, signal })
    const url = new URL($fetch.mock.calls[3][0], 'http://127.0.0.1')
    expect(Object.fromEntries(url.searchParams)).toEqual({ account: 'a', retained_only: 'true' })
  })

  it('默认关闭；开启留存后展示留存徽标、支持仅看已消失动态筛选及确认清除', async () => {
    await openPage()
    expect(wrapper.find('[data-sns-retained-only-chip]').exists()).toBe(false)
    expect(wrapper.text()).toContain('当前快照可见动态 A')
    expect(wrapper.text()).not.toContain('已消失的本地留存动态 B')

    await openRetentionPanel()
    const toggle = wrapper.get('[data-sns-retention-switch]')
    expect(toggle.element.checked).toBe(false)
    expect(wrapper.get('[data-sns-retention-panel]').text()).toContain('已关闭')

    // Turn ON retention -> timeline returns A + B (badged "本地留存 · 当前快照不可见").
    api.listSnsTimeline.mockResolvedValueOnce(timelinePage([postA, postB], { retentionEnabled: true }))
    toggle.element.checked = true
    await toggle.trigger('change')
    await flushPromises()

    expect(api.updateSnsRetention).toHaveBeenCalledWith(expect.objectContaining({ account: 'a', enabled: true }))
    expect(wrapper.text()).toContain('当前快照可见动态 A')
    expect(wrapper.text()).toContain('已消失的本地留存动态 B')
    expect(wrapper.get('[data-sns-retained-badge]').text()).toBe('本地留存 · 当前快照不可见')
    expect(wrapper.get('[data-sns-retained-only-chip]').attributes('aria-pressed')).toBe('false')

    // Click "仅看已消失动态" filter chip -> requests retained_only: true and renders only B.
    api.listSnsTimeline.mockResolvedValueOnce(timelinePage([postB], { retentionEnabled: true, retainedOnlyFilter: true }))
    await wrapper.get('[data-sns-retained-only-chip]').trigger('click')
    await flushPromises()

    expect(wrapper.get('[data-sns-retained-only-chip]').attributes('aria-pressed')).toBe('true')
    expect(api.listSnsTimeline.mock.lastCall[0]).toMatchObject({ account: 'a', retained_only: true })
    expect(wrapper.text()).toContain('已消失的本地留存动态 B')
    expect(wrapper.text()).not.toContain('当前快照可见动态 A')

    // Explicit clear requires confirmation: cancel does not call API; confirm clears and restores A only.
    await wrapper.get('[data-sns-retention-clear-btn]').trigger('click')
    await nextTick()
    expect(wrapper.find('[data-sns-retention-clear-confirm]').exists()).toBe(true)
    expect(api.clearSnsRetention).not.toHaveBeenCalled()

    await wrapper.get('[data-sns-retention-clear-confirm] button').trigger('click')
    await nextTick()
    expect(wrapper.find('[data-sns-retention-clear-confirm]').exists()).toBe(false)
    expect(api.clearSnsRetention).not.toHaveBeenCalled()

    await wrapper.get('[data-sns-retention-clear-btn]').trigger('click')
    await nextTick()
    api.listSnsTimeline.mockResolvedValueOnce(timelinePage([postA], { retentionEnabled: true }))
    await wrapper.get('[data-sns-retention-clear-confirm-btn]').trigger('click')
    await flushPromises()

    expect(api.clearSnsRetention).toHaveBeenCalledWith(expect.objectContaining({ account: 'a' }))
    expect(wrapper.text()).toContain('当前快照可见动态 A')
    expect(wrapper.text()).not.toContain('已消失的本地留存动态 B')
    expect(wrapper.get('[data-sns-retained-only-chip]').attributes('aria-pressed')).toBe('false')
  })

  it('从与我有关跳转已消失本地留存动态并保留徽标与返回状态', async () => {
    const states = {}
    vi.stubGlobal('useState', (key, init) => states[key] ??= ref(init()))
    api.getSnsRetention.mockResolvedValue(retentionStatus({ enabled: true, retainedCount: 2, disappearedCount: 1 }))
    api.listSnsTimeline.mockResolvedValueOnce(timelinePage([postA, postB], { retentionEnabled: true }))
    api.listSnsInteractions.mockResolvedValueOnce({
      account: 'a',
      snapshotVersion: 'v2',
      kind: 'all',
      incomplete: 0,
      nextCursor: null,
      items: [{
        id: 'ev-gone',
        kind: 'comment',
        actor: 'friend_b',
        actorName: '好友乙',
        createTime: 1746061300,
        content: '在已消失动态下的评论',
        postId: postBId,
        postState: 'available',
        postRetainedOnly: true,
      }],
    })

    await openPage()
    // Activate retained-only filter first to verify return restores it cleanly.
    api.listSnsTimeline.mockResolvedValueOnce(timelinePage([postB], { retentionEnabled: true, retainedOnlyFilter: true }))
    await wrapper.get('[data-sns-retained-only-chip]').trigger('click')
    await flushPromises()

    // Open "与我有关" dialog.
    await wrapper.findAll('button').find(b => b.text().trim() === '与我有关').trigger('click')
    await flushPromises()

    const dlg = wrapper.get('dialog[aria-label="与我有关"]')
    expect(dlg.get('[data-sns-interaction-retained-badge]').text()).toBe('本地留存 · 当前快照不可见')

    api.listSnsTimeline.mockResolvedValueOnce(timelinePage([postB], { retentionEnabled: true }))
    await dlg.get('article button').trigger('click')
    await flushPromises()

    expect(api.listSnsTimeline.mock.lastCall[0]).toMatchObject({ account: 'a', post_id: postBId })
    expect(wrapper.get(`[data-sns-post-id="${postBId}"]`).attributes('data-sns-retained-only')).toBe('true')
    expect(wrapper.get('[data-sns-retained-badge]').text()).toBe('本地留存 · 当前快照不可见')

    // Returning restores retainedOnlyFilter state.
    states['search-visit'].value.returning = true
    await flushPromises()
    await nextTick()
    expect(wrapper.get('[data-sns-retained-only-chip]').attributes('aria-pressed')).toBe('true')
  })

  it('留存库损坏报错与空结果分开提示，且开关失败时回滚勾选状态', async () => {
    api.getSnsRetention.mockRejectedValueOnce(new Error('朋友圈本地留存库已损坏（非有效 SQLite 文件），请检查或清除本地留存库。'))
    api.listSnsTimeline.mockResolvedValueOnce(timelinePage([]))
    await openPage()
    await openRetentionPanel()

    expect(wrapper.get('[data-sns-retention-error]').text()).toContain('已损坏')
    expect(wrapper.text()).not.toContain('暂无朋友圈数据')
    expect(wrapper.get('[data-sns-retention-clear-btn]').element.disabled).toBe(false)

    // Failing toggle reverts checkbox back to unchecked.
    api.updateSnsRetention.mockRejectedValueOnce(new Error('无法打开朋友圈本地留存库'))
    const toggle = wrapper.get('[data-sns-retention-switch]')
    toggle.element.checked = true
    await toggle.trigger('change')
    await flushPromises()
    expect(toggle.element.checked).toBe(false)
    expect(wrapper.get('[data-sns-retention-error]').text()).toContain('无法打开朋友圈本地留存库')
  })

  it('切换账号、隐私模式和锁屏(423)严格清理状态并丢弃迟到响应', async () => {
    let resolveAccountA
    api.getSnsRetention
      .mockImplementationOnce(() => new Promise(resolve => { resolveAccountA = resolve }))
      .mockResolvedValueOnce(retentionStatus({ account: 'b', enabled: true, retainedCount: 3, disappearedCount: 2 }))
    api.listSnsTimeline
      .mockResolvedValueOnce(timelinePage([postA]))
      .mockResolvedValueOnce(timelinePage([postB], { account: 'b', retentionEnabled: true }))

    await openPage()
    const pendingSignal = api.getSnsRetention.mock.calls[0][0].signal

    // Switch account before account A's retention status settles.
    account.value = 'b'
    await flushPromises()
    expect(pendingSignal.aborted).toBe(true)

    // Late account A response must be discarded.
    resolveAccountA(retentionStatus({ account: 'a', enabled: false, retainedCount: 99, disappearedCount: 88 }))
    await flushPromises()

    await openRetentionPanel()
    expect(wrapper.get('[data-sns-retention-status]').text()).toContain('已留存 3 条')
    expect(wrapper.get('[data-sns-retention-status]').text()).not.toContain('99')

    // Privacy mode blurs retained post text & retention count metadata.
    privacyMode.value = true
    await nextTick()
    expect(wrapper.get('[data-sns-retention-status] > div').classes()).toContain('privacy-blur')
    expect(wrapper.get(`[data-sns-post-id="${postBId}"]`).html()).toContain('privacy-blur')

    // Lock screen clears posts, retention status, and filter chip immediately.
    lock(true)
    await nextTick()
    expect(wrapper.find('[data-sns-post-id]').exists()).toBe(false)
    expect(wrapper.find('[data-sns-retained-only-chip]').exists()).toBe(false)

    // Unlock and simulate HTTP 423 response from backend on toggle.
    lock(false)
    await nextTick()
    await openRetentionPanel()
    const err423 = Object.assign(new Error('应用已锁定，请先在桌面端解锁'), { status: 423 })
    api.updateSnsRetention.mockRejectedValueOnce(err423)
    const toggle = wrapper.get('[data-sns-retention-switch]')
    toggle.element.checked = true
    await toggle.trigger('change')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('应用已锁定')
    expect(wrapper.find('[data-sns-post-id]').exists()).toBe(false)
  })
})
