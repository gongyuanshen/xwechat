import fs from 'node:fs'
import path from 'node:path'
import { createPinia, storeToRefs } from 'pinia'
import { flushPromises, mount } from '@vue/test-utils'
import { computed, defineComponent, h, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../app.vue'
import AppDialogHost from '../components/AppDialogHost.vue'
import UiSelect from '../components/UiSelect.vue'
import { useAppDialog, appConfirm, cancelAllAppDialogs } from '../composables/useAppDialog'
import { useSettingsDialog } from '../composables/useSettingsDialog'
import { useErrorReference } from '../composables/useErrorReference'

const loadSpies = vi.hoisted(() => ({
  settings: vi.fn(),
  localAccel: vi.fn(),
  errorRef: vi.fn(),
  guide: vi.fn(),
  globalSearch: vi.fn(),
}))

vi.mock('~/stores/theme', () => ({ useThemeStore: () => ({ init: vi.fn() }) }))
vi.mock('~/stores/privacy', () => ({ usePrivacyStore: () => ({ init: vi.fn(), syncFromStorage: vi.fn() }) }))
vi.mock('~/components/search/SearchReturnBar.vue', () => ({
  default: defineComponent({ render: () => null }),
}))
vi.mock('~/components/SettingsDialog.vue', () => {
  loadSpies.settings()
  return {
    __esModule: true,
    default: defineComponent({
      name: 'MockSettingsDialog',
      props: ['open', 'focusTarget', 'replyTarget'],
      emits: ['close'],
      setup(props, { emit }) {
        return () => h('div', {
          'data-testid': 'lazy-settings-dialog',
          'data-open': String(props.open),
          'data-focus': props.focusTarget || '',
          'data-reply-id': props.replyTarget?.id || '',
        }, [
          h('button', { 'data-testid': 'mock-settings-close', onClick: () => emit('close') }, 'close'),
        ])
      },
    }),
  }
})
vi.mock('~/components/LocalAccelerationDialog.vue', () => {
  loadSpies.localAccel()
  return {
    __esModule: true,
    default: defineComponent({
      name: 'MockLocalAccelerationDialog',
      setup() {
        const { closeLocalAcceleration } = useSettingsDialog()
        return () => h('div', {
          'data-testid': 'lazy-local-accel-dialog',
        }, [
          h('button', { 'data-testid': 'mock-local-accel-close', onClick: closeLocalAcceleration }, 'close'),
        ])
      },
    }),
  }
})
vi.mock('~/components/ErrorReferenceDialog.vue', () => {
  loadSpies.errorRef()
  return {
    __esModule: true,
    default: defineComponent({
      name: 'MockErrorReferenceDialog',
      setup() {
        const { request, closeErrorReference } = useErrorReference()
        return () => h('div', {
          'data-testid': 'lazy-error-ref-dialog',
          'data-query': request.value?.query || '',
        }, [
          h('button', { 'data-testid': 'mock-error-ref-close', onClick: closeErrorReference }, 'close'),
        ])
      },
    }),
  }
})
vi.mock('~/components/search/GlobalSearchDialog.vue', () => {
  loadSpies.globalSearch()
  return {
    __esModule: true,
    default: defineComponent({
      name: 'MockGlobalSearchDialog',
      props: ['open', 'focusToken', 'suspended', 'privacyMode'],
      emits: ['close'],
      setup(props, { emit }) {
        return () => h('div', {
          'data-testid': 'lazy-global-search-dialog',
          'data-open': String(props.open),
        }, [
          h('button', { 'data-testid': 'mock-global-search-close', onClick: () => emit('close') }, 'close'),
        ])
      },
    }),
  }
})
vi.mock('~/components/GuideDialog.vue', () => {
  loadSpies.guide()
  return {
    __esModule: true,
    default: defineComponent({
      name: 'MockGuideDialog',
      props: ['open', 'title'],
      emits: ['primary', 'secondary', 'close'],
      setup(props, { emit }) {
        return () => h('div', {
          'data-testid': 'lazy-guide-dialog',
          'data-open': String(props.open),
        }, [
          h('span', props.title),
          h('button', { 'data-testid': 'mock-guide-dismiss', onClick: () => emit('secondary') }, 'stay'),
        ])
      },
    }),
  }
})

let wrapper
let route
let states
let onOpenSettingsCb
let routerPush
let appLockListeners

beforeEach(() => {
  process.client = true
  states = {}
  route = reactive({ path: '/', query: {} })
  onOpenSettingsCb = null
  appLockListeners = new Set()
  routerPush = vi.fn().mockResolvedValue(undefined)
  const StubEmpty = defineComponent({ render: () => null })
  const globals = {
    computed,
    ref,
    watch,
    onMounted,
    onBeforeUnmount,
    storeToRefs,
    useState: (key, init) => (states[key] ??= ref(init())),
    useRoute: () => route,
    useRouter: () => ({ currentRoute: ref(route), push: routerPush, beforeEach: vi.fn(() => vi.fn()) }),
    useSettingsDialog,
    useApiBase: () => '/api',
    $fetch: vi.fn().mockResolvedValue({ accounts: ['acc_1'], chat_accounts: ['acc_1'] }),
    navigateTo: vi.fn(),
  }
  for (const [k, v] of Object.entries(globals)) vi.stubGlobal(k, v)
  Object.defineProperty(navigator, 'userAgent', { value: 'Electron/45.0', configurable: true })
  window.wechatDesktop = {
    isSessionWindow: false,
    onOpenSettings: (cb) => {
      onOpenSettingsCb = cb
      return vi.fn()
    },
    onAppLockChanged: (cb) => {
      appLockListeners.add(cb)
      return () => appLockListeners.delete(cb)
    },
  }
  wrapper = mount(App, {
    global: {
      plugins: [createPinia()],
      components: {
        SidebarRail: StubEmpty,
        DesktopTitleBar: StubEmpty,
        NuxtPage: defineComponent({ inheritAttrs: false, render: () => h('main', 'home') }),
      },
    },
  })
})

afterEach(() => {
  cancelAllAppDialogs()
  useErrorReference().closeErrorReference()
  wrapper?.unmount()
  wrapper = null
  delete window.wechatDesktop
  delete process.client
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('app.vue lazy-loaded root dialogs', () => {
  it('defers mounting SettingsDialog, LocalAccelerationDialog, ErrorReferenceDialog, GlobalSearchDialog, and GuideDialog on initial homepage render', async () => {
    await flushPromises()
    expect(wrapper.find('[data-testid="lazy-settings-dialog"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="lazy-local-accel-dialog"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="lazy-error-ref-dialog"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="lazy-global-search-dialog"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="lazy-guide-dialog"]').exists()).toBe(false)
  })

  it('mounts LocalAccelerationDialog lazily on openLocalAcceleration and openDialog(local-acceleration) and blocks shortcuts', async () => {
    await flushPromises()
    const settings = useSettingsDialog()
    settings.openDialog('local-acceleration')
    await flushPromises()
    await nextTick()

    expect(settings.open.value).toBe(false)
    expect(wrapper.find('[data-testid="lazy-settings-dialog"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="lazy-local-accel-dialog"]').exists()).toBe(true)

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, cancelable: true }))
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'F', ctrlKey: true, shiftKey: true, cancelable: true }))
    await flushPromises()
    expect(routerPush).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="lazy-global-search-dialog"]').exists()).toBe(false)

    await wrapper.get('[data-testid="mock-local-accel-close"]').trigger('click')
    await flushPromises()
    expect(settings.accelerationOpen.value).toBe(false)
    expect(wrapper.find('[data-testid="lazy-local-accel-dialog"]').exists()).toBe(false)
  })

  it('mounts GlobalSearchDialog lazily only on Ctrl+Shift+F and unmounts cleanly on close', async () => {
    await flushPromises()
    expect(wrapper.find('[data-testid="lazy-global-search-dialog"]').exists()).toBe(false)
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'F', ctrlKey: true, shiftKey: true, cancelable: true }))
    await flushPromises()
    await nextTick()
    expect(wrapper.get('[data-testid="lazy-global-search-dialog"]').attributes('data-open')).toBe('true')
    await wrapper.get('[data-testid="mock-global-search-close"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="lazy-global-search-dialog"]').exists()).toBe(false)
  })

  it('mounts SettingsDialog on demand, preserves props/close state and Ctrl+K guard, and unmounts on close', async () => {
    await flushPromises()
    const settings = useSettingsDialog()
    settings.openDialog('auto-reply', { id: 'attempt-42' })
    await flushPromises()
    await nextTick()

    const dialog = wrapper.get('[data-testid="lazy-settings-dialog"]')
    expect(dialog.attributes('data-open')).toBe('true')
    expect(dialog.attributes('data-focus')).toBe('auto-reply')
    expect(dialog.attributes('data-reply-id')).toBe('attempt-42')

    // Ctrl+K quick switcher remains blocked while SettingsDialog is open.
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, cancelable: true }))
    await flushPromises()
    expect(routerPush).not.toHaveBeenCalled()

    // Closing emits close -> updates useSettingsDialog().open to false and unmounts dialog.
    await wrapper.get('[data-testid="mock-settings-close"]').trigger('click')
    await flushPromises()
    expect(settings.open.value).toBe(false)
    expect(settings.focusTarget.value).toBe('')
    expect(settings.replyTarget.value).toBeNull()
    expect(wrapper.find('[data-testid="lazy-settings-dialog"]').exists()).toBe(false)

    // Desktop menu callback can reopen SettingsDialog cleanly.
    onOpenSettingsCb?.()
    await flushPromises()
    expect(settings.open.value).toBe(true)
    expect(wrapper.find('[data-testid="lazy-settings-dialog"]').exists()).toBe(true)
  })

  it('mounts ErrorReferenceDialog on demand and unmounts when closed', async () => {
    await flushPromises()
    const errRef = useErrorReference()
    errRef.openErrorReference('snapshot_refresh_failed')
    await flushPromises()

    const dialog = wrapper.get('[data-testid="lazy-error-ref-dialog"]')
    expect(dialog.attributes('data-query')).toBe('snapshot_refresh_failed')

    await wrapper.get('[data-testid="mock-error-ref-close"]').trigger('click')
    await flushPromises()
    expect(errRef.request.value).toBeNull()
    expect(wrapper.find('[data-testid="lazy-error-ref-dialog"]').exists()).toBe(false)
  })

  it('mounts GuideDialog only when an account-data route has no account and dismisses cleanly', async () => {
    // Re-stub $fetch to return zero accounts before navigating to /chat.
    wrapper.unmount()
    vi.stubGlobal('$fetch', vi.fn().mockResolvedValue({ accounts: [], chat_accounts: [] }))
    route.path = '/chat'
    const StubEmpty = defineComponent({ render: () => null })
    wrapper = mount(App, {
      global: {
        plugins: [createPinia()],
        components: {
          SidebarRail: StubEmpty,
          DesktopTitleBar: StubEmpty,
          NuxtPage: defineComponent({ inheritAttrs: false, render: () => h('main', 'chat') }),
        },
      },
    })
    await flushPromises()
    await nextTick()

    const guide = wrapper.get('[data-testid="lazy-guide-dialog"]')
    expect(guide.attributes('data-open')).toBe('true')
    expect(guide.text()).toContain('还没有可查看的微信数据')

    await wrapper.get('[data-testid="mock-guide-dismiss"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="lazy-guide-dialog"]').exists()).toBe(false)
  })

  it('blocks Ctrl+K and Ctrl+Shift+F while AppDialogHost or ErrorReferenceDialog is active even when focus is outside dialog', async () => {
    await flushPromises()

    // 1. Active AppDialogHost blocks both Ctrl+K and Ctrl+Shift+F (even when dispatched directly on window / outside <dialog>).
    const confirmPromise = appConfirm('确认删除此项？')
    await nextTick()
    await nextTick()
    expect(document.querySelector('[data-testid="app-dialog-host"]')).not.toBeNull()

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, cancelable: true }))
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'F', ctrlKey: true, shiftKey: true, cancelable: true }))
    await flushPromises()
    await nextTick()
    expect(routerPush).not.toHaveBeenCalled()
    expect(states['quick-switcher-requested'].value).toBe(false)
    expect(wrapper.find('[data-testid="lazy-global-search-dialog"]').exists()).toBe(false)

    // Dismiss AppDialogHost -> shortcuts work again.
    document.querySelector('[data-testid="app-dialog-cancel-btn"]').click()
    expect(await confirmPromise).toBe(false)
    await flushPromises()
    await nextTick()
    expect(document.querySelector('[data-testid="app-dialog-host"]')).toBeNull()

    // 2. Active ErrorReferenceDialog blocks Ctrl+K as well as Ctrl+Shift+F.
    const errRef = useErrorReference()
    errRef.openErrorReference('snapshot_refresh_failed')
    await flushPromises()
    await nextTick()
    expect(wrapper.find('[data-testid="lazy-error-ref-dialog"]').exists()).toBe(true)

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, cancelable: true }))
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'F', ctrlKey: true, shiftKey: true, cancelable: true }))
    await flushPromises()
    await nextTick()
    expect(routerPush).not.toHaveBeenCalled()
    expect(states['quick-switcher-requested'].value).toBe(false)
    expect(wrapper.find('[data-testid="lazy-global-search-dialog"]').exists()).toBe(false)

    await wrapper.get('[data-testid="mock-error-ref-close"]').trigger('click')
    await flushPromises()
    await nextTick()

    // 3. Generic open native <dialog open> and IME keyCode=229 also block Ctrl+K and Ctrl+Shift+F.
    const foreignDialog = document.createElement('dialog')
    foreignDialog.setAttribute('open', '')
    document.body.appendChild(foreignDialog)
    try {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, cancelable: true }))
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'F', ctrlKey: true, shiftKey: true, cancelable: true }))
      await flushPromises()
      await nextTick()
      expect(routerPush).not.toHaveBeenCalled()
      expect(states['quick-switcher-requested'].value).toBe(false)
      expect(wrapper.find('[data-testid="lazy-global-search-dialog"]').exists()).toBe(false)
    } finally {
      foreignDialog.remove()
    }

    const imeK = new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, cancelable: true })
    Object.defineProperty(imeK, 'keyCode', { value: 229 })
    window.dispatchEvent(imeK)
    const imeF = new KeyboardEvent('keydown', { key: 'F', ctrlKey: true, shiftKey: true, cancelable: true })
    Object.defineProperty(imeF, 'keyCode', { value: 229 })
    window.dispatchEvent(imeF)
    await flushPromises()
    expect(routerPush).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="lazy-global-search-dialog"]').exists()).toBe(false)

    // 4. After closing dialogs, Ctrl+K and Ctrl+Shift+F function normally again.
    routerPush.mockImplementationOnce(async (target) => { route.path = String(target) })
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, cancelable: true }))
    await flushPromises()
    expect(routerPush).toHaveBeenCalledWith('/chat')
    expect(states['quick-switcher-requested'].value).toBe(true)

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'F', ctrlKey: true, shiftKey: true, cancelable: true }))
    await flushPromises()
    await nextTick()
    expect(wrapper.find('[data-testid="lazy-global-search-dialog"]').exists()).toBe(true)
  })

  it('keeps AppDialogHost mounted while unlocked so Escape beats an open UiSelect, chained dialogs never race teardown, and desktop lock still unmounts/cancels', async () => {
    wrapper.unmount()
    const StubEmpty = defineComponent({ render: () => null })
    const selectVal = ref('a')
    const PageWithSelect = defineComponent({
      inheritAttrs: false,
      setup() {
        return () => h('main', [
          h(UiSelect, {
            label: '测试选择',
            modelValue: selectVal.value,
            'onUpdate:modelValue': (v) => { selectVal.value = v },
            options: [
              { value: 'a', label: '选项 A' },
              { value: 'b', label: '选项 B' },
            ],
          }),
        ])
      },
    })

    wrapper = mount(App, {
      attachTo: document.body,
      global: {
        plugins: [createPinia()],
        components: {
          SidebarRail: StubEmpty,
          DesktopTitleBar: StubEmpty,
          NuxtPage: PageWithSelect,
        },
      },
    })
    await flushPromises()
    await nextTick()

    // AppDialogHost is already mounted while unlocked, with no <dialog> rendered yet.
    const hostBefore = wrapper.findComponent(AppDialogHost)
    expect(hostBefore.exists()).toBe(true)
    const hostUidBefore = hostBefore.vm.$.uid
    expect(document.querySelector('[data-testid="app-dialog-host"]')).toBeNull()

    // Open UiSelect AFTER App mounted (so UiSelect's capture Escape listener registers after AppDialogHost).
    await wrapper.get('.ui-select-trigger').trigger('click')
    await nextTick()
    expect(document.querySelector('.ui-select-menu')).not.toBeNull()

    // Open AppDialogHost on top of the open UiSelect and press Escape BEFORE nextTick (no <dialog open> in DOM yet):
    // AppDialogHost MUST still win because its capture listener was registered before UiSelect opened.
    const pImmediate = appConfirm('立即 Esc 抢占测试')
    document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    expect(await pImmediate).toBe(false)
    await nextTick()
    expect(document.querySelector('.ui-select-menu')).not.toBeNull()
    expect(wrapper.findComponent(AppDialogHost).vm.$.uid).toBe(hostUidBefore)

    // Open AppDialogHost on top of the open UiSelect, wait for <dialog>, then press Escape from document.body (outside <dialog>).
    const p1 = appConfirm('确认第一步？')
    await nextTick()
    await nextTick()
    expect(document.querySelector('[data-testid="app-dialog-host"]')).not.toBeNull()

    document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    expect(await p1).toBe(false)
    await nextTick()

    // Only AppDialogHost closed; UiSelect remained open; AppDialogHost stayed mounted (same instance, no remount).
    expect(document.querySelector('[data-testid="app-dialog-host"]')).toBeNull()
    expect(document.querySelector('.ui-select-menu')).not.toBeNull()
    expect(wrapper.findComponent(AppDialogHost).vm.$.uid).toBe(hostUidBefore)

    // Second Escape now closes UiSelect.
    document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    await nextTick()
    expect(document.querySelector('.ui-select-menu')).toBeNull()

    // Chaining a second dialog right inside pFirst.then() must NOT be cancelled by an unmount teardown race.
    let pChained = null
    const pFirst = appConfirm('第一步')
    const chainedDone = pFirst.then(() => {
      pChained = appConfirm('第二步')
      return pChained
    })
    await nextTick()
    await nextTick()
    document.querySelector('[data-testid="app-dialog-confirm-btn"]').click()
    await flushPromises()
    await nextTick()
    expect(useAppDialog().currentDialog.value?.message).toBe('第二步')
    expect(document.querySelector('[data-testid="app-dialog-host"]')).not.toBeNull()
    document.querySelector('[data-testid="app-dialog-confirm-btn"]').click()
    expect(await chainedDone).toBe(true)
    await nextTick()

    // Even if a UiSelect stayed open across desktop lock -> unlock (so AppDialogHost remounts after UiSelect),
    // UiSelect still yields Escape to AppDialogHost before nextTick (<dialog open> not yet mounted).
    await wrapper.get('.ui-select-trigger').trigger('click')
    await nextTick()
    expect(document.querySelector('.ui-select-menu')).not.toBeNull()

    for (const cb of [...appLockListeners]) cb(true)
    await nextTick()
    expect(wrapper.findComponent(AppDialogHost).exists()).toBe(false)
    for (const cb of [...appLockListeners]) cb(false)
    await nextTick()
    expect(wrapper.findComponent(AppDialogHost).exists()).toBe(true)

    const pPostUnlockImmediate = appConfirm('解锁后立即 Esc 抢占测试')
    document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    expect(await pPostUnlockImmediate).toBe(false)
    await nextTick()
    expect(document.querySelector('.ui-select-menu')).not.toBeNull()

    // Desktop lock unmounts AppDialogHost and cancels both active and newly enqueued dialogs; unlock remounts cleanly.
    const pLocked = appConfirm('锁屏敏感确认')
    await nextTick()
    await nextTick()
    for (const cb of [...appLockListeners]) cb(true)
    await nextTick()
    expect(await pLocked).toBe(false)
    expect(wrapper.findComponent(AppDialogHost).exists()).toBe(false)

    const pWhileLocked = appConfirm('锁屏期间入队')
    expect(await pWhileLocked).toBe(false)
    expect(document.querySelector('[data-testid="app-dialog-host"]')).toBeNull()

    for (const cb of [...appLockListeners]) cb(false)
    await nextTick()
    expect(wrapper.findComponent(AppDialogHost).exists()).toBe(true)
    const pAfterUnlock = appConfirm('解锁后确认')
    await nextTick()
    await nextTick()
    expect(document.querySelector('[data-testid="app-dialog-host"]')).not.toBeNull()
    document.querySelector('[data-testid="app-dialog-confirm-btn"]').click()
    expect(await pAfterUnlock).toBe(true)
  })
})

describe('FontAwesome TTF stripping configuration', () => {
  it('strips duplicate FontAwesome truetype fallback URLs while keeping all WOFF2 declarations', () => {
    const configSource = fs.readFileSync(path.resolve(__dirname, '../nuxt.config.ts'), 'utf8')
    expect(configSource).toContain('strip-fontawesome-ttf')
    const faCss = fs.readFileSync(
      path.resolve(__dirname, '../node_modules/@fortawesome/fontawesome-free/css/all.min.css'),
      'utf8',
    )
    const stripped = faCss.replace(/,\s*url\([^)]*\.ttf(?:[?#][^)]*)?\)\s*format\(["']truetype["']\)/gi, '')
    expect(stripped).not.toMatch(/\.ttf/i)
    expect((stripped.match(/\.woff2\)\s*format\(["']woff2["']\)/gi) || []).length).toBe(10)
  })
})
