<template>
  <div :class="rootClass">
    <div v-if="showAmbientBackdrop" class="app-ambient-backdrop" aria-hidden="true">
      <span class="app-ambient-ribbon" />
      <span class="app-ambient-band app-ambient-band-1" />
      <span class="app-ambient-band app-ambient-band-2" />
      <span class="app-ambient-band app-ambient-band-3" />
    </div>
    <!-- Unified top titlebar spans full window width above sidebar and main workspace -->
    <DesktopTitleBar v-if="showDesktopTitleBar" :show-status="showFluidStatusInTitleBar" />
    <div :class="workspaceRowClass">
      <SidebarRail v-if="showSidebar" />
      <div class="flex-1 flex flex-col min-h-0 min-w-0">
        <SearchReturnBar v-if="!windowRolePending && !isStandaloneChildWindow" />
        <div :class="contentClass">
          <template v-if="windowRolePending || (isSessionWindow && (!chatAccounts.loaded || !isFixedSessionRoute(route))) || (isForwardWindow && !isFixedForwardRoute(route)) || (isMediaPreviewWindow && !isFixedMediaPreviewRoute(route))">
            <p v-if="isForwardWindow" role="alert" class="p-4 text-sm text-red-600">独立合并转发窗口只能查看合并转发内容。</p>
            <p v-else-if="isMediaPreviewWindow" role="alert" class="p-4 text-sm text-red-600">独立媒体预览窗口只能查看媒体预览内容。</p>
            <p v-else-if="chatAccounts.error" role="alert" class="p-4 text-sm text-red-600">{{ chatAccounts.error }}</p>
            <p v-else-if="chatAccounts.loaded" role="alert" class="p-4 text-sm text-red-600">独立窗口只能打开固定会话。</p>
            <p v-else role="status" class="p-4 text-sm">正在打开固定会话…</p>
          </template>
          <NuxtPage v-else :keepalive="{ include: ['ChatPage', 'ContactsPage'], max: 2 }" />
        </div>
      </div>
    </div>

    <SettingsDialog
      v-if="settingsDialogOpen && !windowRolePending && !isStandaloneChildWindow"
      :open="settingsDialogOpen"
      :focus-target="settingsDialogFocusTarget"
      :reply-target="settingsDialogReplyTarget"
      @close="closeSettingsDialog"
    />

    <LocalAccelerationDialog v-if="localAccelerationOpen && !windowRolePending && !isStandaloneChildWindow && !desktopSuspended" />

    <ErrorReferenceDialog v-if="errorReferenceRequest && !windowRolePending" />
    <AppDialogHost v-if="!desktopSuspended" />

    <GlobalSearchDialog
      v-if="globalSearchOpen && !windowRolePending && !isStandaloneChildWindow && !desktopSuspended && !isPrivacyMode"
      :open="globalSearchOpen"
      :focus-token="globalSearchFocusToken"
      :suspended="desktopSuspended"
      :privacy-mode="isPrivacyMode"
      @close="closeGlobalSearch"
    />

    <GuideDialog
      v-if="noAccountGuideOpen && !windowRolePending && !isStandaloneChildWindow"
      :open="noAccountGuideOpen"
      eyebrow="数据准备提示"
      title="还没有可查看的微信数据"
      description="当前没有已解密或已导入的账号。您仍然可以留在此页面，但聊天、联系人、朋友圈和其他记录暂时无法加载。"
      :details="[
        '首次使用可以先检测本机微信数据并完成数据库解密',
        '已有解密备份时，也可以从首页进入“导入备份”',
        '完成后再返回当前页面即可查看对应账号的数据'
      ]"
      note="这个提示不会强制跳转，选择“暂时留在此页”可以继续浏览当前界面。"
      primary-label="打开连接向导"
      secondary-label="暂时留在此页"
      tone="info"
      @primary="goToAccountSetup"
      @secondary="dismissNoAccountGuide"
      @close="dismissNoAccountGuide"
    />

    <AppPreloadIndicator v-if="showPreloadIndicator" />

  </div>
</template>

<script setup>
import { defineAsyncComponent, defineComponent, h, unref } from 'vue'
import SearchReturnBar from '~/components/search/SearchReturnBar.vue'
import AppDialogHost from '~/components/AppDialogHost.vue'
import AppPreloadIndicator from '~/components/AppPreloadIndicator.vue'
import { useThemeStore } from '~/stores/theme'
import { useChatAccountsStore } from '~/stores/chatAccounts'
import { usePrivacyStore } from '~/stores/privacy'
import { useErrorReference } from '~/composables/useErrorReference'
import { useAppDialog } from '~/composables/useAppDialog'
import { loadSettingsDialog, prefetchSettingsDialog, registerSettingsDialogPreloadResolver } from '~/composables/useSettingsDialog'
import { APP_DIALOG_LOADERS, useAppPreload } from '~/composables/useAppPreload'
import { defineAsyncModuleComponent } from '~/utils/asyncComponent'
import { isImeComposing } from '~/utils/ime'
import { hasBlockingModal } from '~/utils/modal'
import { PRIVACY_MODE_KEY } from '~/lib/privacy-mode'
import { UI_THEME_KEY } from '~/lib/ui-theme'
import {
  BASE_SURFACE_STORAGE_KEY,
  FOLLOW_SYSTEM_REDUCED_TRANSPARENCY_STORAGE_KEY,
  KEY_LIQUIDITY_STORAGE_KEY,
} from '~/lib/ui-appearance'

const SettingsDialogLoadingShell = defineComponent({
  name: 'SettingsDialogLoadingShell',
  setup() {
    return () => h(
      'div',
      {
        class: 'settings-dialog glass-modal-backdrop theme-scope fixed inset-0 z-[20000] flex items-center justify-center px-4',
        role: 'status',
        'aria-live': 'polite',
        'data-testid': 'settings-dialog-loading',
      },
      [
        h(
          'div',
          {
            class: 'glass-modal-panel flex items-center gap-2.5 rounded-[18px] px-5 py-3.5 text-[13px] font-medium',
            style: 'color: var(--txt-1, var(--app-text-primary, #132921));',
          },
          '正在打开设置…',
        ),
      ],
    )
  },
})

const SettingsDialog = defineAsyncComponent({
  loader: loadSettingsDialog,
  loadingComponent: SettingsDialogLoadingShell,
  delay: 80,
})
const LocalAccelerationDialog = defineAsyncComponent(() => import('~/components/LocalAccelerationDialog.vue'))
const ErrorReferenceDialog = defineAsyncComponent(() => import('~/components/ErrorReferenceDialog.vue'))
const GuideDialog = defineAsyncComponent(() => import('~/components/GuideDialog.vue'))
const GlobalSearchDialog = defineAsyncModuleComponent(APP_DIALOG_LOADERS.GlobalSearchDialog)

const route = useRoute()
const router = useRouter()
const { request: errorReferenceRequest } = useErrorReference()
const { currentDialog: appDialogCurrent, cancelAll: cancelAllAppDialogs } = useAppDialog()
const {
  open: settingsDialogOpen,
  focusTarget: settingsDialogFocusTarget,
  replyTarget: settingsDialogReplyTarget,
  accelerationOpen: localAccelerationOpenRef,
  openDialog: openSettingsDialog,
  closeLocalAcceleration,
  closeDialog: closeSettingsDialog,
} = useSettingsDialog()
const localAccelerationOpen = computed(() => Boolean(unref(localAccelerationOpenRef)))
const themeStore = useThemeStore()
const privacyStore = usePrivacyStore()
const chatAccounts = useChatAccountsStore()
const { selectedAccount } = storeToRefs(chatAccounts)
const noAccountGuideOpen = ref(false)

const accountDataRoutePrefixes = [
  '/chat',
  '/time-machine',
  '/sns',
  '/favorites',
  '/contacts',
  '/biz',
  '/mini-programs',
  '/finder',
  '/payments',
  '/calls',
  '/revokes',
  '/wrapped'
]

const isAccountDataRoute = (path) => accountDataRoutePrefixes.some(
  (prefix) => path === prefix || path.startsWith(`${prefix}/`)
)

let accountGuideCheckToken = 0
const checkNoAccountGuide = async () => {
  if (!process.client) return
  if (chatAccounts.isSessionWindow || isForwardWindow.value || isMediaPreviewWindow.value) return

  const path = String(route.path || '')
  const token = ++accountGuideCheckToken
  if (!isAccountDataRoute(path)) {
    noAccountGuideOpen.value = false
    return
  }

  await chatAccounts.ensureLoaded()
  if (token !== accountGuideCheckToken || String(route.path || '') !== path) return
  noAccountGuideOpen.value = !String(selectedAccount.value || '').trim()
}

const dismissNoAccountGuide = () => {
  noAccountGuideOpen.value = false
}

const goToAccountSetup = async () => {
  noAccountGuideOpen.value = false
  await navigateTo('/connection')
}

watch(() => route.path, () => { void checkNoAccountGuide() })
watch(selectedAccount, (account) => {
  if (String(account || '').trim()) noAccountGuideOpen.value = false
})

if (process.client) {
  themeStore.init()
}

// In Electron the server/pre-render doesn't know about `window.wechatDesktop`.
// If we render different DOM on server vs client, Vue hydration will keep the
// server HTML (no patch) and the layout/CSS fixes won't apply reliably.
// So we detect desktop onMounted and update reactively.
const isDesktop = ref(false)
const clientMounted = ref(false)
const isSessionWindow = ref(false)
const isForwardWindow = ref(false)
const isMediaPreviewWindow = ref(false)
const isStandaloneChildWindow = computed(() => isSessionWindow.value || isForwardWindow.value || isMediaPreviewWindow.value)
const desktopLocked = ref(false)
const desktopBackendChanging = ref(false)
const desktopSuspended = computed(() => desktopLocked.value || desktopBackendChanging.value)
const isPrivacyMode = computed(() => Boolean(unref(privacyStore?.privacyMode)))
const globalSearchOpen = ref(false)
const globalSearchFocusToken = ref(0)
let globalSearchReturnFocus = null
// The query only defers rendering; the preload determines the role and IPC supplies its identity.
const windowRolePending = ref(route.query?.popout === '1')
let removeOpenSettingsListener
let removeMediaPreviewLocateListener
let removeAppLockListener
let removeBackendChangingListener
let removeSessionRouteGuard
let removeForwardRouteGuard
let removeMediaPreviewRouteGuard
let unregisterSettingsPreloadResolver = null
let unregisterPreloadSettingsResolver = null
let preloadStartedForMount = false
const appPreload = useAppPreload()
const quickSwitcherRequested = useState('quick-switcher-requested', () => false)
const mediaPreviewLocateTarget = useState('media-preview-locate-target', () => null)
const isChatRoute = () => /^\/chat(?:\/|$)/.test(router.currentRoute.value.path)
const isFixedSessionRoute = to => {
  const target = chatAccounts.sessionTarget
  return Boolean(target && to.path.startsWith('/chat/') && to.params?.username === target.username)
}
const isFixedForwardRoute = to => String(to?.path || '').replace(/\/$/, '') === '/forward-viewer'
const isFixedMediaPreviewRoute = to => String(to?.path || '').replace(/\/$/, '') === '/media-preview'
const SYNCED_APPEARANCE_KEYS = new Set([
  UI_THEME_KEY,
  BASE_SURFACE_STORAGE_KEY,
  KEY_LIQUIDITY_STORAGE_KEY,
  FOLLOW_SYSTEM_REDUCED_TRANSPARENCY_STORAGE_KEY,
])
const syncWindowStorage = event => {
  const key = event?.key ?? null
  if (key === null || key === PRIVACY_MODE_KEY) {
    privacyStore.syncFromStorage?.()
  }
  if (key === null || SYNCED_APPEARANCE_KEYS.has(key)) {
    if (isMediaPreviewWindow.value && key === BASE_SURFACE_STORAGE_KEY) {
      themeStore.setMediaPreviewMode?.(true)
      return
    }
    themeStore.syncFromStorage?.(key)
    if (isMediaPreviewWindow.value) {
      themeStore.setMediaPreviewMode?.(true)
    }
  }
}

const closeGlobalSearch = (options = {}) => {
  globalSearchOpen.value = false
  const target = globalSearchReturnFocus
  globalSearchReturnFocus = null
  if (options?.restoreFocus !== false && target && target.isConnected && typeof target.focus === 'function') {
    target.focus()
  }
}

watch([desktopSuspended, isPrivacyMode], ([blocked, priv]) => {
  if (blocked || priv) closeGlobalSearch({ restoreFocus: false })
  if (blocked) {
    cancelAllAppDialogs()
    closeLocalAcceleration?.()
  }
}, { flush: 'sync' })

watch([desktopSuspended, appDialogCurrent], ([blocked, dialog]) => {
  if (blocked && dialog) cancelAllAppDialogs()
}, { flush: 'sync' })

watch(selectedAccount, (next, prev) => {
  if (globalSearchOpen.value && prev && next !== prev) {
    closeGlobalSearch({ restoreFocus: false })
  }
}, { flush: 'sync' })

const requestQuickSwitcher = async (event) => {
  if (!isDesktop.value || windowRolePending.value || isStandaloneChildWindow.value || desktopSuspended.value || settingsDialogOpen.value || localAccelerationOpen.value || globalSearchOpen.value ||
      Boolean(appDialogCurrent.value) || Boolean(errorReferenceRequest.value) || noAccountGuideOpen.value || hasBlockingModal('dialog[open]') ||
      event.defaultPrevented || isImeComposing(event) || event.repeat ||
      !(event.ctrlKey || event.metaKey) || event.altKey || event.shiftKey ||
      String(event.key || '').toLowerCase() !== 'k') return
  event.preventDefault()
  quickSwitcherRequested.value = true
  if (isChatRoute()) return
  try {
    await router.push('/chat')
  } catch (error) {
    console.error('打开快速会话切换失败:', error)
  } finally {
    if (!isChatRoute()) quickSwitcherRequested.value = false
  }
}

const requestGlobalSearch = (event) => {
  if (windowRolePending.value || isStandaloneChildWindow.value || settingsDialogOpen.value || localAccelerationOpen.value || Boolean(appDialogCurrent.value) || Boolean(errorReferenceRequest.value) || noAccountGuideOpen.value || hasBlockingModal('dialog[open]') ||
      event.defaultPrevented || isImeComposing(event) || event.repeat ||
      !(event.ctrlKey || event.metaKey) || !event.shiftKey || event.altKey ||
      String(event.key || '').toLowerCase() !== 'f') return
  event.preventDefault()
  if (desktopSuspended.value || isPrivacyMode.value) {
    closeGlobalSearch({ restoreFocus: false })
    return
  }
  if (globalSearchOpen.value) {
    globalSearchFocusToken.value++
    return
  }
  globalSearchReturnFocus = typeof document !== 'undefined' ? document.activeElement : null
  globalSearchOpen.value = true
}

const updateDprVar = () => {
  const dpr = window.devicePixelRatio || 1
  document.documentElement.style.setProperty('--dpr', String(dpr))
}

onMounted(() => {
  const isElectron = /electron/i.test(String(navigator.userAgent || ''))
  const api = window?.wechatDesktop
  isDesktop.value = isElectron && !!api
  isSessionWindow.value = api?.isSessionWindow === true
  isForwardWindow.value = api?.isForwardWindow === true
  isMediaPreviewWindow.value = api?.isMediaPreviewWindow === true
  if (isSessionWindow.value) {
    removeSessionRouteGuard = router.beforeEach(isFixedSessionRoute)
  } else if (isForwardWindow.value) {
    removeForwardRouteGuard = router.beforeEach(isFixedForwardRoute)
  } else if (isMediaPreviewWindow.value) {
    removeMediaPreviewRouteGuard = router.beforeEach(isFixedMediaPreviewRoute)
    themeStore.setMediaPreviewMode?.(true)
  }
  window.addEventListener('storage', syncWindowStorage)
  windowRolePending.value = false
  removeOpenSettingsListener = isStandaloneChildWindow.value ? null : api?.onOpenSettings?.(() => openSettingsDialog())
  removeAppLockListener = typeof api?.onAppLockChanged === 'function'
    ? api.onAppLockChanged((locked) => { desktopLocked.value = Boolean(locked) })
    : null
  removeBackendChangingListener = typeof api?.onBackendChanging === 'function'
    ? api.onBackendChanging((changing) => { desktopBackendChanging.value = Boolean(changing) })
    : null
  if (!isStandaloneChildWindow.value) {
    const dispatchLocateTarget = (target) => {
      if (!target || typeof target !== 'object') return
      const account = String(target.account || '').trim()
      const username = String(target.username || '').trim()
      const messageId = String(target.messageId || '').trim()
      if (!account || !username || !messageId) return
      mediaPreviewLocateTarget.value = { account, username, messageId, seq: Date.now() }
      if (!isChatRoute()) {
        void router.push('/chat').catch((error) => {
          console.error('跳转主窗口定位媒体原消息失败:', error)
        })
      }
    }
    removeMediaPreviewLocateListener = api?.onMediaPreviewLocateMessage?.(dispatchLocateTarget)
    if (typeof api?.takeMediaPreviewLocateMessage === 'function') {
      void Promise.resolve(api.takeMediaPreviewLocateMessage())
        .then((pending) => { if (pending) dispatchLocateTarget(pending) })
        .catch((error) => console.error('读取待处理媒体定位事件失败:', error))
    }
  }
  updateDprVar()
  window.addEventListener('resize', updateDprVar)
  window.addEventListener('keydown', requestQuickSwitcher)
  window.addEventListener('keydown', requestGlobalSearch)

  if (!isForwardWindow.value && !isMediaPreviewWindow.value) {
    void chatAccounts.ensureLoaded()
    // Start the initial route check after hydration so account loading cannot
    // change the pre-rendered page before Vue has attached to it.
    void checkNoAccountGuide()
  }
  privacyStore.init()
  themeStore.init()
  if (isMediaPreviewWindow.value) {
    themeStore.setMediaPreviewMode?.(true)
  }
  clientMounted.value = true
  if (!isStandaloneChildWindow.value && !windowRolePending.value && typeof window !== 'undefined') {
    unregisterSettingsPreloadResolver = typeof registerSettingsDialogPreloadResolver === 'function'
      ? registerSettingsDialogPreloadResolver(() => SettingsDialog.__asyncLoader?.())
      : null
    unregisterPreloadSettingsResolver = appPreload.registerTaskResolver('settings-dialog', () => (
      typeof SettingsDialog.__asyncLoader === 'function'
        ? SettingsDialog.__asyncLoader()
        : Promise.resolve(prefetchSettingsDialog())
    ))
    if (showPreloadIndicator.value) {
      preloadStartedForMount = true
      void appPreload.start()
    }
  }
})

onBeforeUnmount(() => {
  unregisterSettingsPreloadResolver?.()
  unregisterSettingsPreloadResolver = null
  unregisterPreloadSettingsResolver?.()
  unregisterPreloadSettingsResolver = null
  preloadStartedForMount = false
  appPreload.stop()
  removeOpenSettingsListener?.()
  removeMediaPreviewLocateListener?.()
  removeAppLockListener?.()
  removeBackendChangingListener?.()
  removeSessionRouteGuard?.()
  removeForwardRouteGuard?.()
  removeMediaPreviewRouteGuard?.()
  window.removeEventListener('storage', syncWindowStorage)
  window.removeEventListener('resize', updateDprVar)
  window.removeEventListener('keydown', requestQuickSwitcher)
  window.removeEventListener('keydown', requestGlobalSearch)
})

const setupRoutes = new Set([
  '/connection',
  '/import',
  '/decrypt',
  '/detection-result',
  '/decrypt-result'
])

// Static hosting adds a trailing slash to the pre-rendered setup URL.
const isSetupRoute = computed(() => setupRoutes.has(route.path.replace(/\/$/, '')))

const useWrappedShellBackground = computed(() => {
  const path = String(route.path || '')
  return path === '/wrapped' || path.startsWith('/wrapped/')
})

const showAmbientBackdrop = computed(() => {
  if (!clientMounted.value) return false
  if (isMediaPreviewWindow.value || isSetupRoute.value || useWrappedShellBackground.value) return false
  return Boolean(unref(themeStore?.showAmbientBackdrop))
})

const isNativeMica = computed(() => (
  clientMounted.value
  && !isMediaPreviewWindow.value
  && Boolean(unref(themeStore?.useNativeMica))
))

const rootClass = computed(() => {
  let base = 'theme-app-shell relative'
  if (isMediaPreviewWindow.value) {
    base += ' theme-app-shell-media-preview'
  } else if (isSetupRoute.value) {
    base += ' theme-app-shell-setup'
  } else if (useWrappedShellBackground.value) {
    base += ' theme-app-shell-wrapped'
  } else if (isNativeMica.value) {
    base += ' theme-app-shell-mica'
  } else if (showAmbientBackdrop.value) {
    base += ' theme-app-shell-ambient'
  }
  return isDesktop.value
    ? `wechat-desktop h-screen flex flex-col overflow-hidden ${base}`
    : `h-screen flex flex-col overflow-hidden ${base}`
})

const workspaceRowClass = computed(() => (
  showSidebar.value
    ? 'app-workspace-row app-workspace-row--main relative z-10 flex-1 flex min-h-0 min-w-0'
    : 'app-workspace-row relative z-10 flex-1 flex min-h-0 min-w-0'
))

const contentClass = computed(() =>
  isDesktop.value
    ? 'wechat-desktop-content flex-1 overflow-auto min-h-0 min-w-0'
    : 'flex-1 overflow-auto min-h-0 min-w-0'
)

const showDesktopTitleBar = computed(() => isDesktop.value)

const showPreloadIndicator = computed(() => (
  clientMounted.value
  && !windowRolePending.value
  && !isStandaloneChildWindow.value
  && !desktopSuspended.value
  && !isSetupRoute.value
  && !useWrappedShellBackground.value
))

watch(showPreloadIndicator, (ready) => {
  if (ready) {
    if (!preloadStartedForMount || appPreload.phase.value === 'idle') {
      preloadStartedForMount = true
      void appPreload.start()
    } else {
      void appPreload.resume()
    }
  } else if (clientMounted.value) {
    appPreload.pause()
  }
})

const showFluidStatusInTitleBar = computed(() => (
  !windowRolePending.value
  && !isStandaloneChildWindow.value
  && !isSetupRoute.value
  && !useWrappedShellBackground.value
  && String(route.path || '') !== '/'
))

const showSidebar = computed(() => {
  if (windowRolePending.value || isStandaloneChildWindow.value) return false
  const path = String(route.path || '')
  const normalizedPath = path.replace(/\/$/, '')
  if (path === '/' || isSetupRoute.value || normalizedPath === '/forward-viewer' || normalizedPath === '/media-preview') return false
  return !(path === '/wrapped' || path.startsWith('/wrapped/'))
})
</script>

<style>
:root {
  --dpr: 1;
}

/* Electron 桌面端使用隐藏标题栏 + 原生窗口控制按钮 overlay。
 * 页面里如果继续用 Tailwind 的 h-screen/min-h-screen（100vh），会把标题栏高度叠加进去，从而出现外层滚动条。
 * 这里把 “screen” 在桌面端视为内容区高度（100%），让标题栏高度自然内嵌在布局里。 */
.wechat-desktop {
  --desktop-titlebar-height: 36px;
  --desktop-titlebar-btn-width: 46px;
}

/* 仅重解释页面根节点的 h-screen/min-h-screen，避免影响页面内其它布局。
 * 使用 100% 跟随 flex 内容区高度，避免 100vh/calc 在某些缩放比例下产生 1px 误差导致滚动条。 */
.wechat-desktop .wechat-desktop-content > .h-screen,
.search-return + div > .h-screen {
  height: 100%;
}

.wechat-desktop .wechat-desktop-content > .min-h-screen {
  min-height: 100%;
}

.theme-app-shell {
  background: var(--shell-bg, var(--app-shell-bg));
}

.theme-app-shell-mica,
.theme-app-shell-ambient {
  background: transparent;
}

.theme-app-shell-media-preview {
  background: #111111;
}

.theme-app-shell-setup {
  background:
    radial-gradient(circle at top left, rgba(7, 193, 96, 0.08), transparent 32%),
    radial-gradient(circle at top right, rgba(16, 174, 239, 0.08), transparent 36%),
    linear-gradient(135deg, #f0fdf4 0%, #ecfdf5 45%, #dcfce7 100%);
}

.theme-app-shell-wrapped {
  background: #F3FFF8;
}

html[data-theme='dark'] .theme-app-shell:not(.theme-app-shell-mica):not(.theme-app-shell-ambient):not(.theme-app-shell-media-preview):not(.theme-app-shell-setup):not(.theme-app-shell-wrapped) {
  background: var(--shell-bg, var(--app-shell-bg));
}

html[data-theme='dark'] .theme-app-shell-setup,
html[data-theme='dark'] .theme-app-shell-wrapped {
  background: var(--app-shell-bg, #121e1a);
}

</style>
