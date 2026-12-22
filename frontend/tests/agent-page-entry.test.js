import { flushPromises, mount } from '@vue/test-utils'
import { computed, defineComponent, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import SidebarRail from '../components/SidebarRail.vue'
import App from '../app.vue'
import { SIDEBAR_KEY, defaultPins, readPins } from '../lib/sidebar-layout'

let route, accounts, navigate, wrapper, quickSwitcher
vi.mock('pinia', () => ({ storeToRefs: store => store }))
vi.mock('~/components/search/SearchReturnBar.vue', () => ({ default: { template: '<div />' } }))
vi.mock('~/stores/chatAccounts', () => ({ useChatAccountsStore: () => accounts }))
vi.mock('~/stores/privacy', () => ({ usePrivacyStore: () => ({ privacyMode: ref(false), init: vi.fn() }) }))
vi.mock('~/stores/theme', () => ({ useThemeStore: () => ({ isDark: false, init: vi.fn(), toggle: vi.fn() }) }))
const Guide = defineComponent({ name: 'GuideDialog', props: ['open'], template: '<div v-if="open" role="dialog">数据准备提示</div>' })
beforeEach(() => {
  process.client = true
  localStorage.clear()
  route = reactive({ path: '/agent', query: {} })
  accounts = { selectedAccount: ref(null), switchableAccounts: ref([]), accountInfoByName: ref({}), ensureLoaded: vi.fn(async () => {}) }
  navigate = vi.fn(async () => {})
  quickSwitcher = ref(false)
  for (const [name, value] of Object.entries({ computed, ref, watch, onMounted, onBeforeUnmount, storeToRefs: store => store,
    useRoute: () => route, useRouter: () => ({ currentRoute: ref(route), push: navigate }),
    useState: () => quickSwitcher, navigateTo: navigate, useApiBase: () => '/api',
    useApi: () => ({ getChatAccountInfo: vi.fn(), deleteChatAccount: vi.fn() }),
    useSettingsDialog: () => ({ open: ref(false), focusTarget: ref(''), openDialog: vi.fn(), closeDialog: vi.fn() }),
  })) vi.stubGlobal(name, value)
})
afterEach(() => { wrapper?.unmount(); wrapper = null; vi.restoreAllMocks(); vi.unstubAllGlobals(); delete window.wechatDesktop; delete process.client })

it('Ctrl+K requests the session switcher from a different desktop page', async () => {
  window.wechatDesktop = {}
  vi.spyOn(navigator, 'userAgent', 'get').mockReturnValue('Electron')
  navigate.mockImplementation(async path => { route.path = path })
  wrapper = mount(App, { global: { stubs: { SidebarRail: true, DesktopTitleBar: true, NuxtPage: true, SettingsDialog: true, GuideDialog: Guide } } })
  window.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, cancelable: true }))
  await flushPromises()
  expect(navigate).toHaveBeenCalledWith('/chat')
  expect(quickSwitcher.value).toBe(true)
})

describe('常驻栏', () => {
  const render = () => mount(SidebarRail, { global: { stubs: { GlobalExportDialog: true, ErrorNotice: true } } })
  const click = label => wrapper.get(`button[aria-label="${label}"]`).trigger('click')
  async function edit() {
    await click('更多')
    await wrapper.get('.rail-edit').trigger('click')
  }
  it('仅缺省时采用六项；改动和主动清空都跨账号和重启保留', async () => {
    expect(readPins()).toEqual(['chat', 'contacts', 'sns', 'favorites', 'agent', 'files'])
    wrapper = render()
    await edit()
    await click('上移文件')
    await click('移出朋友圈')
    await click('添加事项')
    await wrapper.get('.rail-save').trigger('click')
    expect(readPins()).toEqual(['chat', 'contacts', 'favorites', 'files', 'agent', 'matters'])
    accounts.selectedAccount.value = 'account-b'
    await flushPromises()
    expect(wrapper.get('.rail-pins').text()).toBe('聊天联系人收藏文件Agent事项')
    await edit()
    for (const button of wrapper.findAll('[aria-label^="移出"]')) await button.trigger('click')
    await wrapper.get('.rail-save').trigger('click')
    wrapper.unmount()
    wrapper = render()
    await flushPromises()
    expect(readPins()).toEqual([])
    expect(wrapper.get('.rail-pins').text()).toBe('')
    await edit()
    await wrapper.get('footer button').trigger('click')
    await wrapper.get('.rail-save').trigger('click')
    expect(readPins()).toEqual(defaultPins)
  })
  it.each(['bad', '{}', '["chat","chat"]', '["unknown"]'])('损坏的偏好不被覆盖：%s', async raw => {
    localStorage.setItem(SIDEBAR_KEY, raw)
    wrapper = render()
    await flushPromises()
    expect(wrapper.get('.rail-pins [role=alert]').text()).toContain('读取失败')
    await edit()
    expect(wrapper.get('.rail-save').element.disabled).toBe(true)
    expect(localStorage.getItem(SIDEBAR_KEY)).toBe(raw)
  })
  it('存储写入失败时保留原布局、错误及编辑草稿', async () => {
    wrapper = render()
    await edit()
    await click('移出聊天')
    vi.stubGlobal('localStorage', {
      getItem: localStorage.getItem.bind(localStorage),
      setItem() { throw new Error('磁盘写入失败') },
    })
    await wrapper.get('.rail-save').trigger('click')
    expect(wrapper.get('dialog [role=alert]').text()).toContain('磁盘写入失败')
    expect(wrapper.find('[aria-label="添加聊天"]').exists()).toBe(true)
    expect(wrapper.find('[aria-label="聊天"]').exists()).toBe(true)
    expect(readPins()).toEqual(defaultPins)
  })
})

describe('独立 AI 助手路由入口', () => {
  it.each([['事项', '/matters'], ['聊天时光机', '/time-machine']])('%s 可从侧栏进入并标记当前页', async (label, path) => {
    route.path = path
    wrapper = mount(SidebarRail, { global: { stubs: { GlobalExportDialog: true, ErrorNotice: true } } })
    await flushPromises()
    await wrapper.get('button[aria-label="更多"]').trigger('click')
    expect(wrapper.get('dialog').element.open).toBe(true)
    const entry = wrapper.find(`button[aria-label="${label}"]`)
    expect(entry.attributes('aria-current')).toBe('page')
    await entry.trigger('click')
    expect(navigate).toHaveBeenCalledWith(path)
    route.path = '/chat'; await flushPromises()
    expect(entry.attributes('aria-current')).toBeUndefined()
  })
  it.each(['/time-machine'])('%s 没有账号时显示数据准备提示', async path => {
    route.path = path
    wrapper = mount(App, { global: { stubs: { SidebarRail: true, DesktopTitleBar: true, NuxtPage: true, SettingsDialog: true, GuideDialog: Guide } } })
    await flushPromises()
    expect(wrapper.find('[role="dialog"]').text()).toBe('数据准备提示')
  })
  it('应用资料页面无需先准备聊天账号', async () => {
    route.path='/matters';
    wrapper=mount(App,{global:{stubs:{SidebarRail:true,DesktopTitleBar:true,NuxtPage:true,SettingsDialog:true,GuideDialog:Guide}}});
    await flushPromises(); expect(wrapper.find('[role="dialog"]').exists()).toBe(false);
  })
  it('侧栏图标定位到 /agent，并随路由切换正确显示当前页', async () => {
    wrapper = mount(SidebarRail, { global: { stubs: { GlobalExportDialog: true, ErrorNotice: true } } })
    await flushPromises()
    const entry = wrapper.find('button[aria-label="Agent"]')
    expect(entry.attributes('aria-current')).toBe('page')
    expect(entry.find('svg.lucide').exists()).toBe(true)
    expect(entry.text()).toBe('Agent')
    await entry.trigger('click')
    expect(navigate).toHaveBeenCalledWith('/agent')
    route.path = '/chat'; await flushPromises()
    expect(entry.attributes('aria-current')).toBeUndefined()
  })
  it('专题问答页面无需先准备聊天账号', async () => {
    wrapper = mount(App, { global: { stubs: { SidebarRail: true, DesktopTitleBar: true, NuxtPage: true, SettingsDialog: true, GuideDialog: Guide } } })
    await flushPromises()
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    accounts.selectedAccount.value = 'account-a'; await flushPromises()
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
  })
})
