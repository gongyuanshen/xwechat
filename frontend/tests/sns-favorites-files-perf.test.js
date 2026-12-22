import { flushPromises, mount } from '@vue/test-utils'
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, toRefs, watch } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const state = vi.hoisted(() => ({
  appAccounts: null,
  chatAccounts: null,
  privacy: null,
  desktopSuspended: null,
  attachmentsApi: null,
  settingsDialog: null,
  snsApi: null,
  favApi: null,
}))

vi.mock('pinia', () => ({ storeToRefs: (store) => toRefs(store) }))
vi.mock('~/stores/applicationAccounts', () => ({ useApplicationAccountsStore: () => state.appAccounts }))
vi.mock('~/stores/chatAccounts', () => ({ useChatAccountsStore: () => state.chatAccounts }))
vi.mock('~/stores/privacy', () => ({ usePrivacyStore: () => state.privacy }))
vi.mock('~/composables/useDesktopSuspended', () => ({ useDesktopSuspended: () => state.desktopSuspended }))
vi.mock('~/composables/useAttachmentsApi', () => ({ useAttachmentsApi: () => state.attachmentsApi }))
vi.mock('~/composables/useSettingsDialog', () => ({ useSettingsDialog: () => state.settingsDialog }))
vi.mock('~/composables/chat/useSnapshotRefresh', () => ({ useSnapshotRefresh: () => ({ syncing: ref(false), refreshView: vi.fn(), refreshOnce: vi.fn() }) }))
vi.mock('~/lib/server-error-logging', () => ({ reportServerErrorFromError: vi.fn(), reportServerErrorFromResponse: vi.fn() }))

import FavoritesPage from '~/pages/favorites.vue'
import SearchWorkspace from '~/components/search/SearchWorkspace.vue'
import AttachmentBrowser from '~/components/search/AttachmentBrowser.vue'
import SnsPage from '~/pages/sns.vue'

describe('朋友圈 / 收藏 / 文件 首开与交互性能回归', () => {
  const wrappers = []
  const track = (w) => {
    wrappers.push(w)
    return w
  }

  beforeEach(() => {
    process.client = true
    state.privacy = reactive({ privacyMode: false, init: vi.fn() })
    state.desktopSuspended = ref(false)
    state.chatAccounts = reactive({
      loaded: true,
      accounts: ['acc-1'],
      selectedAccount: 'acc-1',
      error: '',
      ensureLoaded: vi.fn(async () => true),
      setSelectedAccount: vi.fn((v) => { state.chatAccounts.selectedAccount = v }),
    })
    state.appAccounts = reactive({
      loaded: false,
      loading: true,
      error: '',
      selectedAccount: '',
      accounts: [],
      chatAccounts: [],
      revisions: {},
      ensureLoaded: vi.fn(() => new Promise(() => {})),
      setSelectedAccount: vi.fn(),
    })
    state.attachmentsApi = {
      filters: vi.fn(async () => ({ status: 'success', conversations: [{ value: 'room1', label: '项目群' }], senders: [] })),
      list: vi.fn(async () => ({
        account: 'acc-1',
        status: 'success',
        snapshotGeneration: 'gen-1',
        items: [],
        coverage: { total_files: 0, total_images: 0, complete: 0, partial: 0, message: '' },
        next_offset: 0,
        has_more: false,
      })),
      contentUrl: vi.fn(() => ''),
      voiceAudioUrl: vi.fn(() => ''),
    }
    state.settingsDialog = {
      openLocalAcceleration: vi.fn(),
      getAccelerationSnapshot: vi.fn(() => null),
      setAccelerationSnapshot: vi.fn(),
      accelerationSnapshot: ref(null),
      accelerationOpen: ref(false),
    }
    state.snsApi = {
      listSnsUsers: vi.fn(async () => ({ items: [] })),
      listSnsTimeline: vi.fn(async () => ({
        account: 'acc-1',
        snapshotVersion: 'snap-v42',
        snapshotGeneration: 'gen-1',
        limit: 20,
        hasMore: false,
        timeline: [
          {
            id: '100',
            username: 'friend_1',
            displayName: '好友一',
            type: 3,
            title: '测试文章',
            contentUrl: 'https://mp.weixin.qq.com/s/test',
            contentDesc: '正文',
            createTime: 1700000000,
            media: [],
            likes: ['A', 'B'],
            comments: [],
          },
        ],
      })),
      getSnsSnapshotStatus: vi.fn(async () => ({ status: 'ok', available: true, version: 'snap-v42' })),
      getSnsRetention: vi.fn(async () => ({ account: 'acc-1', enabled: false, retainedCount: 0, disappearedCount: 0 })),
    }
    state.favApi = {
      listFavorites: vi.fn(async () => ({
        account: 'acc-1',
        items: [],
        total: 0,
        databaseTotal: 0,
        hasMore: false,
        tags: [],
        typeCounts: {},
        snapshotGeneration: 'gen-1',
      })),
    }

    const useStateMap = {}
    for (const [name, val] of Object.entries({
      ref,
      reactive,
      computed,
      watch,
      nextTick,
      onMounted,
      onUnmounted,
      useHead: vi.fn(),
      useApiBase: () => '/api',
      useState: (key, init) => (useStateMap[key] ??= ref(typeof init === 'function' ? init() : null)),
      useRoute: () => reactive({ path: '/search', query: { view: 'attachments' } }),
      navigateTo: vi.fn(async () => true),
      $fetch: vi.fn(async () => ({ wxid: 'acc-1', nickname: '自己' })),
    })) {
      vi.stubGlobal(name, val)
    }
  })

  afterEach(() => {
    while (wrappers.length) wrappers.pop().unmount()
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
    delete process.client
  })

  it('收藏页关闭浮窗与导出弹窗时不挂载重弹窗，也不注册全局 mousemove 监听', async () => {
    vi.stubGlobal('useApi', () => state.favApi)
    const addSpy = vi.spyOn(document, 'addEventListener')
    const removeSpy = vi.spyOn(document, 'removeEventListener')
    const wrapper = track(mount(FavoritesPage, {
      global: {
        stubs: {
          ErrorNotice: true,
          MessageContent: true,
          ChatHistoryFloatingWindows: { name: 'ChatHistoryFloatingWindows', props: ['state'], template: '<div data-testid="floating-stub" />' },
          RecordExportDialog: { name: 'RecordExportDialog', props: ['open', 'dataset', 'title', 'account', 'query', 'typeOptions'], template: '<div data-testid="export-stub" />' },
        },
      },
    }))
    await flushPromises()

    expect(wrapper.find('[data-testid="floating-stub"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="export-stub"]').exists()).toBe(false)
    expect(addSpy.mock.calls.filter(([ev]) => ev === 'mousemove' || ev === 'touchmove')).toHaveLength(0)

    // 打开导出弹窗后才挂载 RecordExportDialog
    await wrapper.get('button[aria-label="导出收藏"]').trigger('click')
    await nextTick()
    expect(wrapper.find('[data-testid="export-stub"]').exists()).toBe(true)

    wrapper.unmount()
    expect(removeSpy.mock.calls.filter(([ev]) => ev === 'mousemove')).toHaveLength(0)
  })

  it('文件页在 chatAccounts 已就绪时首开立即并行挂载附件列表，不等 /api/library/accounts', async () => {
    const wrapper = track(mount(SearchWorkspace, {
      global: {
        stubs: {
          LibrarySaveDialog: true,
          FileTypeIcon: true,
        },
      },
    }))
    await flushPromises()

    expect(state.appAccounts.ensureLoaded).toHaveBeenCalledOnce()
    expect(state.attachmentsApi.list).toHaveBeenCalledWith(
      'acc-1',
      expect.objectContaining({ kind: 'file', offset: 0 }),
      expect.any(AbortSignal),
    )
    expect(state.attachmentsApi.filters).toHaveBeenCalledTimes(1)
    // 仍在等待 applicationAccounts 时，输入框保持禁用避免水合竞争
    expect(wrapper.get('input[type="search"]').element.disabled).toBe(true)
  })

  it('附件浏览切换语音并提交查询时不再重复请求 /api/attachments/filters，且复用已缓存的加速状态', async () => {
    const aiRequest = vi.fn(async () => ({ hardware: { status: 'ready', devices: [] }, components: {}, features: [], jobs: [] }))
    vi.stubGlobal('useAiApi', () => ({ request: aiRequest }))
    state.settingsDialog.getAccelerationSnapshot.mockReturnValue({
      hardware: { status: 'ready', devices: [{ identity: 'gpu0', name: 'RTX', vendor: 'nvidia', eligible: true }] },
      components: { cuda: { installed: true, supported: true } },
      features: [{
        id: 'ocr',
        supported_backends: ['cpu', 'cuda'],
        settings: { device: 'auto', device_identity: null },
        runtime: {},
        validations: [{ backend: 'cuda', device_identity: 'gpu0', status: 'passed' }],
      }],
      jobs: [],
    })

    const wrapper = track(mount(AttachmentBrowser, {
      props: { account: 'acc-1' },
      global: { stubs: { LibrarySaveDialog: true, FileTypeIcon: true } },
    }))
    await flushPromises()
    expect(aiRequest).not.toHaveBeenCalled()
    expect(state.attachmentsApi.filters).toHaveBeenCalledTimes(1)

    // 切换到语音类型（触发 watcher 加载 voice filters），然后立即查询附件
    await wrapper.findAll('.attachment-filters select')[1].setValue('voice')
    await flushPromises()
    expect(state.attachmentsApi.filters).toHaveBeenCalledTimes(2)

    await wrapper.vm.search()
    await flushPromises()
    // 未产生重复的 voice filters 请求
    expect(state.attachmentsApi.filters).toHaveBeenCalledTimes(2)
  })

  it('朋友圈首开跳过冗余 snapshot/status 与强制 accounts 重载，且动态头像/文章缩略图采用懒加载指令', async () => {
    vi.stubGlobal('useApi', () => state.snsApi)
    const lazyBound = []
    const wrapper = track(mount(SnsPage, {
      global: {
        directives: {
          'chat-lazy-src': {
            mounted(el, binding) {
              lazyBound.push(String(binding.value || ''))
            },
          },
        },
        stubs: {
          LivePhotoIcon: true,
          SnapshotRefreshControl: true,
          ErrorNotice: true,
        },
      },
    }))
    await flushPromises()

    expect(state.chatAccounts.ensureLoaded).toHaveBeenCalledWith()
    expect(state.snsApi.getSnsSnapshotStatus).not.toHaveBeenCalled()
    expect(lazyBound.some((u) => u.includes('/chat/avatar') && u.includes('friend_1'))).toBe(true)
    expect(lazyBound.some((u) => u.includes('/sns/article_thumb'))).toBe(true)
    expect(wrapper.find('.sns-post img[src*="/sns/article_thumb"]').exists()).toBe(false)
  })

  it('收藏页真实挂载懒加载 RecordExportDialog 时默认选中全部 10 类内容且选目录后可导出，锁屏后重置再打开仍正常', async () => {
    state.favApi.pickSystemDirectory = vi.fn(async () => ({ path: 'C:/exports/favorites' }))
    state.favApi.exportRecords = vi.fn(async () => ({ count: 5, outputPath: 'C:/exports/favorites/out.html' }))
    vi.stubGlobal('useApi', () => state.favApi)

    const wrapper = track(mount(FavoritesPage, {
      global: {
        stubs: {
          Teleport: true,
          ErrorNotice: true,
          MessageContent: true,
          ChatHistoryFloatingWindows: true,
        },
      },
    }))
    await flushPromises()
    expect(wrapper.find('.record-export-dialog').exists()).toBe(false)

    // 首次点击导出收藏：异步加载真实 RecordExportDialog 并触发 open false->true 初始化
    await wrapper.get('button[aria-label="导出收藏"]').trigger('click')
    await vi.waitFor(() => {
      expect(wrapper.find('.record-export-dialog').exists()).toBe(true)
    })
    await flushPromises()

    const checkboxes = wrapper.findAll('.record-export-dialog input[type="checkbox"]')
    expect(checkboxes).toHaveLength(10)
    expect(checkboxes.every((cb) => cb.element.checked)).toBe(true)
    expect(wrapper.get('.record-export-dialog').text()).toContain('内容 10 类')

    // 选择目录后“开始导出”应启用
    await wrapper.findAll('.record-export-dialog button').find((b) => b.text().includes('选择目录')).trigger('click')
    await flushPromises()
    const startBtn = wrapper.findAll('.record-export-dialog button').find((b) => b.text().includes('开始导出'))
    expect(startBtn.element.disabled).toBe(false)

    // 锁屏应卸载导出弹窗，解锁后再次打开仍默认选中全部 10 类
    state.desktopSuspended.value = true
    await flushPromises()
    expect(wrapper.find('.record-export-dialog').exists()).toBe(false)

    state.desktopSuspended.value = false
    await flushPromises()
    await wrapper.get('button[aria-label="导出收藏"]').trigger('click')
    await vi.waitFor(() => {
      expect(wrapper.find('.record-export-dialog').exists()).toBe(true)
    })
    await flushPromises()
    const checkboxesAfterUnlock = wrapper.findAll('.record-export-dialog input[type="checkbox"]')
    expect(checkboxesAfterUnlock).toHaveLength(10)
    expect(checkboxesAfterUnlock.every((cb) => cb.element.checked)).toBe(true)
  })

  it('文件页 fastChatAccount 在账号接口报错、仅恢复无聊天库、或切到其他账号时均安全收敛且不泄露旧账号数据', async () => {
    // 1) /api/library/accounts 失败 -> 卸载 AttachmentBrowser 并中止旧请求
    const wrapperErr = track(mount(SearchWorkspace, {
      global: { stubs: { LibrarySaveDialog: true, FileTypeIcon: true } },
    }))
    await flushPromises()
    expect(wrapperErr.find('.attachment-browser').exists()).toBe(true)
    state.appAccounts.loading = false
    state.appAccounts.error = '读取资料账号失败'
    await flushPromises()
    expect(wrapperErr.find('.attachment-browser').exists()).toBe(false)
    expect(wrapperErr.text()).toContain('读取资料账号失败')
    wrapperErr.unmount()

    // 2) acc-1 仅恢复无聊天库 -> 卸载 AttachmentBrowser 并提示未导入聊天数据库
    state.appAccounts.error = ''
    state.appAccounts.loading = true
    const wrapperNoChat = track(mount(SearchWorkspace, {
      global: { stubs: { LibrarySaveDialog: true, FileTypeIcon: true } },
    }))
    await flushPromises()
    expect(wrapperNoChat.find('.attachment-browser').exists()).toBe(true)
    state.appAccounts.accounts = ['acc-1']
    state.appAccounts.chatAccounts = []
    state.appAccounts.selectedAccount = 'acc-1'
    state.appAccounts.loaded = true
    state.appAccounts.loading = false
    await flushPromises()
    expect(wrapperNoChat.find('.attachment-browser').exists()).toBe(false)
    expect(wrapperNoChat.text()).toContain('该账号尚未导入聊天数据库')
    wrapperNoChat.unmount()

    // 3) 最终选中账号变为 acc-2 -> 中止 acc-1 请求并切换拉取 acc-2
    let resolveAcc1
    state.attachmentsApi.list.mockReset()
    state.attachmentsApi.list
      .mockImplementationOnce((_acc, _q, signal) => new Promise((resolve) => { resolveAcc1 = { resolve, signal } }))
      .mockResolvedValue({
        account: 'acc-2',
        status: 'success',
        snapshotGeneration: 'gen-2',
        items: [],
        coverage: { total_files: 0, total_images: 0, complete: 0, partial: 0, message: '' },
        next_offset: 0,
        has_more: false,
      })
    state.appAccounts.accounts = []
    state.appAccounts.chatAccounts = []
    state.appAccounts.selectedAccount = ''
    state.appAccounts.loaded = false
    state.appAccounts.loading = true
    const wrapperSwitch = track(mount(SearchWorkspace, {
      global: { stubs: { LibrarySaveDialog: true, FileTypeIcon: true } },
    }))
    await flushPromises()
    expect(resolveAcc1.signal.aborted).toBe(false)

    state.appAccounts.accounts = ['acc-1', 'acc-2']
    state.appAccounts.chatAccounts = ['acc-1', 'acc-2']
    state.appAccounts.selectedAccount = 'acc-2'
    state.appAccounts.loaded = true
    state.appAccounts.loading = false
    await flushPromises()
    expect(resolveAcc1.signal.aborted).toBe(true)
    expect(state.attachmentsApi.list).toHaveBeenLastCalledWith(
      'acc-2',
      expect.objectContaining({ kind: 'file', offset: 0 }),
      expect.any(AbortSignal),
    )
  })

  it('附件页在应用锁定时立即中止进行中的加速状态探测，且锁屏关闭加速弹窗不会发起新请求', async () => {
    let accelSignal = null
    const aiRequest = vi.fn((_path, options) => {
      accelSignal = options?.signal || null
      return new Promise(() => {})
    })
    vi.stubGlobal('useAiApi', () => ({ request: aiRequest }))

    track(mount(AttachmentBrowser, {
      props: { account: 'acc-1' },
      global: { stubs: { LibrarySaveDialog: true, FileTypeIcon: true } },
    }))
    await flushPromises()
    expect(aiRequest).toHaveBeenCalledTimes(1)
    expect(accelSignal?.aborted).toBe(false)

    // 触发锁屏 -> 中止在途加速状态探测
    state.settingsDialog.accelerationOpen.value = true
    await nextTick()
    state.desktopSuspended.value = true
    await nextTick()
    expect(accelSignal?.aborted).toBe(true)

    // 锁屏期间关闭加速弹窗不应发起新的状态探测请求
    state.settingsDialog.accelerationOpen.value = false
    await flushPromises()
    expect(aiRequest).toHaveBeenCalledTimes(1)
  })
})
