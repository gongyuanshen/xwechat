<template>
  <nav class="sidebar-rail rail-frosted-bed theme-scope" aria-label="主导航">
    <button type="button" class="sidebar-account-button" :title="avatarButtonTitle" :aria-label="avatarButtonTitle" @click="openAccountDialog">
      <span class="rail-avatar" :class="{ 'privacy-blur': privacyMode }">
        <img v-if="selfAvatarUrl && !isAvatarBroken(selfAvatarUrl)" :src="selfAvatarUrl" alt="" @error="markAvatarBroken(selfAvatarUrl)" />
        <span v-else>我</span>
      </span>
      <span class="rail-identity">
        <strong :class="{ 'privacy-blur': privacyMode }">{{ selectedAccountDisplayName || selectedAccount || 'xwechat' }}</strong>
        <small class="sr-only">{{ avatarButtonTitle }}</small>
      </span>
    </button>
    <div ref="railPinsRef" class="rail-pins" aria-label="常驻栏">
      <div
        class="nav-liquid-lens key-glass key-glass-accent"
        :class="{ 'is-visible': lensVisible, 'is-reduced-motion': isReducedMotion }"
        :style="lensStyle"
        aria-hidden="true"
      ><span class="nav-lens-bar" /></div>
      <p v-if="readError" role="alert">常驻栏读取失败：{{ readError }}<button type="button" @click="loadPins">重试读取</button></p>
      <button v-for="item in pinned" :key="item.id" type="button" class="sidebar-rail-action"
        :aria-label="item.name" :aria-current="isCurrent(item) ? 'page' : undefined" @click="activate(item)">
        <component :is="item.icon" :size="19" :stroke-width="1.8" aria-hidden="true" />
        <span>{{ item.name }}</span>
      </button>
    </div>
    <div class="rail-tools">
      <button type="button" class="sidebar-rail-action" aria-label="更多" aria-haspopup="dialog" @click="showMore">
        <Ellipsis :size="19" aria-hidden="true" /><span>更多</span>
      </button>
      <button type="button" class="sidebar-rail-action" :aria-label="privacyMode ? '关闭隐私模式' : '开启隐私模式'" :aria-pressed="privacyMode" @click="privacyStore.toggle">
        <component :is="privacyMode ? EyeOff : Eye" :size="19" aria-hidden="true" /><span>隐私</span>
      </button>
      <button
        type="button"
        class="sidebar-rail-action"
        aria-label="设置"
        :aria-expanded="settingsDialogOpen"
        @pointerenter="prefetchSettingsDialog()"
        @focus="prefetchSettingsDialog()"
        @click="openSettingsDialog()"
      >
        <Settings :size="19" aria-hidden="true" /><span>设置</span>
      </button>
    </div>
    <dialog ref="menu" class="rail-menu" aria-labelledby="rail-title" @click.self="menu.close()">
      <div class="rail-dialog">
        <header>
          <h2 id="rail-title">{{ editing ? '编辑常驻栏' : '更多' }}</h2>
          <button v-if="!editing" type="button" class="rail-edit key-glass key-glass-btn" @click="editPins"><SlidersHorizontal :size="15" />编辑常驻栏</button>
          <button type="button" class="rail-close-btn key-glass key-glass-btn" aria-label="关闭" @click="menu.close()"><X :size="18" /></button>
        </header>
        <div class="rail-options">
          <template v-if="editing">
            <p>所有账号共用此顺序。移出后仍可从“更多”打开。</p>
            <p v-if="readError" role="alert">配置读取失败：{{ readError }} 请重试读取，或明确恢复默认。</p>
            <ol v-if="draft.length">
              <li v-for="(id, index) in draft" :key="id">
                <component :is="featureById.get(id).icon" :size="17" />
                <span>{{ featureById.get(id).name }}</span>
                <button type="button" :aria-label="'上移' + featureById.get(id).name" :disabled="index === 0" @click="move(index, -1)"><ArrowUp :size="16" /></button>
                <button type="button" :aria-label="'下移' + featureById.get(id).name" :disabled="index === draft.length - 1" @click="move(index, 1)"><ArrowDown :size="16" /></button>
                <button type="button" :aria-label="'移出' + featureById.get(id).name" @click="draft.splice(index, 1)"><Minus :size="16" /></button>
              </li>
            </ol>
            <p v-else-if="!readError">常驻栏为空。可从下方添加功能。</p>
          </template>
          <section v-for="[group, entries] in sections" :key="group">
            <h3>{{ group }}</h3>
            <div class="rail-grid">
              <button v-for="item in entries" :key="item.id" type="button"
                :class="{ 'key-glass key-glass-accent': !editing && isCurrent(item) }"
                :aria-label="editing ? '添加' + item.name : item.name" :aria-current="!editing && isCurrent(item) ? 'page' : undefined"
                @click="editing ? draft.push(item.id) : activate(item)">
                <component :is="item.icon" :size="17" />{{ item.name }}<Plus v-if="editing" :size="15" />
              </button>
            </div>
          </section>
        </div>
        <p v-if="saveError" role="alert">保存失败：{{ saveError }}</p>
        <footer v-if="editing">
          <button type="button" class="rail-reset-btn" @click="restoreDefaults">恢复默认</button>
          <button type="button" class="rail-cancel-btn key-glass key-glass-btn" @click="menu.close()">取消</button>
          <button type="button" class="rail-save key-send" :disabled="!!readError && !resetRequested" @click="savePins">完成</button>
        </footer>
      </div>
    </dialog>
  </nav>

  <div
    v-if="accountDialogOpen"
    class="account-info-dialog glass-modal-backdrop theme-scope fixed inset-0 z-[130] flex items-center justify-center px-4"
    @click.self="closeAccountDialog"
  >
    <div class="account-info-dialog-panel glass-modal-panel w-full max-w-[520px] overflow-hidden">
      <div class="account-dialog-header flex items-center justify-between px-5 py-3.5">
        <div class="account-dialog-title text-[14px] font-semibold">账号切换</div>
        <button
          type="button"
          class="account-dialog-close key-glass key-glass-btn flex h-7 w-7 items-center justify-center rounded-full transition"
          title="关闭"
          :disabled="accountDeleteLoading"
          @click="closeAccountDialog"
        >
          <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
            <path d="M6 6l12 12M18 6L6 18" />
          </svg>
        </button>
      </div>

      <div class="space-y-3 px-5 py-4">
        <div class="bento-card rounded-[16px] p-2.5">
          <div class="mb-2 flex items-center justify-between px-1">
            <div class="account-dialog-section-label text-[12px] font-medium">可切换账号</div>
            <button
              type="button"
              class="account-dialog-accent-btn text-[11px] font-medium transition disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="chatAccounts.loading"
              @click="refreshSwitchableAccounts"
            >
              {{ chatAccounts.loading ? '刷新中...' : '刷新' }}
            </button>
          </div>

          <div v-if="chatAccounts.loading && !switchableAccountItems.length" class="account-dialog-muted px-1 py-2 text-[12px]">
            正在加载可切换账号...
          </div>
          <div v-else-if="!switchableAccountItems.length" class="space-y-1 px-1 py-2">
            <div class="account-dialog-secondary text-[12px]">暂无可切换账号</div>
            <div class="account-dialog-muted text-[11px] leading-relaxed">
              只有已有本地解密记录的账号可以切换。
            </div>
            <ErrorNotice v-if="chatAccounts.error" :message="chatAccounts.error" compact class="text-[11px] text-red-600" />
          </div>
          <div v-else class="max-h-[260px] space-y-1.5 overflow-y-auto pr-1">
            <button
              v-for="item in switchableAccountItems"
              :key="item.account"
              type="button"
              class="account-switch-row flex w-full items-center gap-3 rounded-[14px] px-2.5 py-2 text-left transition"
              :class="item.active ? 'key-glass key-glass-accent is-active' : 'account-switch-row--idle'"
              :disabled="accountDeleteLoading"
              @click="selectAccountFromDialog(item.account)"
            >
              <div class="h-[38px] w-[38px] shrink-0 overflow-hidden rounded-[11px] bg-gray-300/70">
                <img
                  v-if="item.avatarUrl && !isAvatarBroken(item.avatarUrl)"
                  :src="item.avatarUrl"
                  alt="avatar"
                  class="h-full w-full object-cover"
                  loading="lazy"
                  @error="markAvatarBroken(item.avatarUrl)"
                />
                <div
                  v-else
                  class="account-avatar-fallback flex h-full w-full items-center justify-center text-xs font-bold text-white"
                >
                  {{ accountFallbackText(item.account) }}
                </div>
              </div>
              <div class="min-w-0 flex-1">
                <div class="account-dialog-title truncate text-[13px] font-semibold">{{ item.displayName || item.account }}</div>
                <div v-if="item.displayName" class="account-dialog-muted truncate text-[10px]">{{ item.account }}</div>
              </div>
              <div v-if="item.dbKeyPresent || item.imageKeyPresent" class="flex shrink-0 items-center gap-1">
                <span v-if="item.dbKeyPresent" class="account-key-badge rounded-full px-2 py-0.5 text-[10px] font-medium">DB</span>
                <span v-if="item.imageKeyPresent" class="account-key-badge rounded-full px-2 py-0.5 text-[10px] font-medium">图片</span>
              </div>
            </button>
          </div>
        </div>

        <div v-if="accountInfoLoading" class="account-dialog-muted text-[12px]">正在加载账号信息...</div>
        <template v-else>
          <div class="flex items-center gap-3">
            <div class="w-[42px] h-[42px] rounded-[12px] overflow-hidden bg-gray-300/70 flex-shrink-0">
              <img
                v-if="selfAvatarUrl && !isAvatarBroken(selfAvatarUrl)"
                :src="selfAvatarUrl"
                alt="avatar"
                class="w-full h-full object-cover"
                @error="markAvatarBroken(selfAvatarUrl)"
              />
              <div
                v-else
                class="account-avatar-fallback w-full h-full flex items-center justify-center text-white text-xs font-bold"
              >
                我
              </div>
            </div>
            <div class="min-w-0 flex-1">
              <div class="account-dialog-title truncate text-[14px] font-semibold">{{ selectedAccountDisplayName || selectedAccount || '未选择账号' }}</div>
              <div v-if="selectedAccountDisplayName" class="account-dialog-muted mt-0.5 truncate text-[11px]">{{ selectedAccount }}</div>
              <div v-else class="account-dialog-muted mt-0.5 text-[11px]">账号标识（wxid）</div>
            </div>
          </div>

          <div class="bento-card rounded-[16px] px-3.5 py-2.5 text-[12px] space-y-1.5">
            <div class="flex items-start justify-between gap-3">
              <span class="account-dialog-muted shrink-0">本地解密库数量</span>
              <span class="account-dialog-title font-medium">{{ accountInfo?.database_count ?? '—' }}</span>
            </div>
            <div class="flex items-start justify-between gap-3">
              <span class="account-dialog-muted shrink-0">数据目录</span>
              <span class="account-dialog-secondary break-all text-right">{{ accountDataPath }}</span>
            </div>
            <div class="flex items-start justify-between gap-3">
              <span class="account-dialog-muted shrink-0">最近会话库更新时间</span>
              <span class="account-dialog-secondary">{{ sessionUpdatedAtText }}</span>
            </div>
          </div>
        </template>

        <div class="account-dialog-notice rounded-[14px] px-3 py-2 text-[12px] leading-relaxed">
          仅删除本项目中的该账号解析数据和缓存，不会删除微信客户端中的任何聊天内容或账号数据。
        </div>

        <button
          type="button"
          class="account-dialog-danger-btn w-full rounded-[14px] px-3 py-2 text-[12px] font-medium transition disabled:cursor-not-allowed disabled:opacity-50"
          :disabled="!selectedAccount || accountDeleteLoading"
          @click="deleteCurrentAccountData"
        >
          {{ accountDeleteLoading ? '删除中...' : '删除当前账号的项目数据' }}
        </button>
        <div class="account-dialog-muted text-[11px]">删除成功后将自动返回引导页。</div>

        <ErrorNotice v-if="accountInfoError" :message="accountInfoError" compact class="text-[11px] text-red-600" />
        <ErrorNotice v-if="accountDeleteError" :message="accountDeleteError" compact class="text-[11px] text-red-600" />
      </div>
    </div>
  </div>

  <GlobalExportDialog v-if="!!exportMode" :open="!!exportMode" :queue-only="exportMode === 'jobs'" @close="closeExportDialog" />

</template>

<script setup>
import { appConfirm } from '~/composables/useAppDialog'
import { storeToRefs } from 'pinia'
import { ArrowDown, ArrowUp, Ellipsis, Eye, EyeOff, Minus, Plus, Settings, SlidersHorizontal, X } from '@lucide/vue'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { SIDEBAR_KEY, sidebarFeatures, featureById, defaultPins, readPins } from '~/lib/sidebar-layout'
import { buildAccountAvatarUrl } from '~/lib/account-avatar'
import { prefetchSettingsDialog } from '~/composables/useSettingsDialog'
import { useSearchVisit } from '~/composables/useSearchVisit'
import { useChatAccountsStore } from '~/stores/chatAccounts'
import { usePrivacyStore } from '~/stores/privacy'
import { useThemeStore } from '~/stores/theme'
import { isImeComposing } from '~/utils/ime'
import { hasBlockingModal, SIDEBAR_HIGHER_MODAL_SELECTOR } from '~/utils/modal'
import { defineNamedAsyncComponent } from '~/utils/asyncComponent'

const GlobalExportDialog = defineNamedAsyncComponent('GlobalExportDialog', () => import('~/components/GlobalExportDialog.vue'))

const route = useRoute()

const chatAccounts = useChatAccountsStore()
const {
  selectedAccount,
  switchableAccounts,
  accountInfoByName,
} = storeToRefs(chatAccounts)

const privacyStore = usePrivacyStore()
const { privacyMode } = storeToRefs(privacyStore)

const themeStore = useThemeStore()

const { open: settingsDialogOpen, openDialog: openSettingsDialog } = useSettingsDialog()
const { getChatAccountInfo, deleteChatAccount } = useApi()
const { visit: searchVisit, clear: clearSearchVisit } = useSearchVisit()

const accountDialogOpen = ref(false)
const exportMode = ref('')
const accountInfoLoading = ref(false)
const accountInfoError = ref('')
const accountInfo = ref(null)
const accountDeleteLoading = ref(false)
const accountDeleteError = ref('')
const brokenAvatarUrls = ref({})

const normalizeAccountName = (value) => String(value || '').trim()

const accountDataPath = computed(() => {
  const info = accountInfo.value || {}
  return String(
    info.dataSourcePath
    || info.dbStoragePath
    || info.wxidDir
    || info.path
    || (selectedAccount.value ? `output/databases/${selectedAccount.value}` : '—')
  )
})

const avatarButtonTitle = computed(() => {
  const count = Array.isArray(switchableAccounts.value) ? switchableAccounts.value.length : 0
  if (count > 1) return '切换账号'
  return '账号信息'
})

const accountAvatarUrl = (account, info = null) => {
  const acc = normalizeAccountName(account)
  if (!acc) return ''
  const resolvedInfo = info || accountInfoByName.value?.[acc] || null
  return buildAccountAvatarUrl(apiBase, acc, resolvedInfo)
}

const accountDisplayName = (account, info = null) => {
  const acc = normalizeAccountName(account)
  const source = info && typeof info === 'object' ? info : {}
  const candidate = normalizeAccountName(
    source.selfDisplayName
    || source.self_display_name
    || source.nickname
    || source.nickName
    || source.nick_name
    || source.displayName
    || source.display_name
  )
  return candidate && candidate.toLowerCase() !== acc.toLowerCase() ? candidate : ''
}

const accountFallbackText = (account) => {
  const value = normalizeAccountName(account)
  if (!value) return '我'
  return value.slice(0, 1).toUpperCase()
}

const switchableAccountItems = computed(() => {
  const list = Array.isArray(switchableAccounts.value) ? switchableAccounts.value : []
  return list
    .map((account) => normalizeAccountName(account))
    .filter(Boolean)
    .map((account) => {
      const info = accountInfoByName.value?.[account] || null
      return {
        account,
        active: account === normalizeAccountName(selectedAccount.value),
        displayName: accountDisplayName(account, info),
        avatarUrl: accountAvatarUrl(account, info),
        dbKeyPresent: info?.dbKeyPresent === true,
        imageKeyPresent: info?.imageKeyPresent === true,
      }
    })
})

const isAvatarBroken = (url) => !!brokenAvatarUrls.value[String(url || '')]

const markAvatarBroken = (url) => {
  const key = String(url || '').trim()
  if (!key) return
  brokenAvatarUrls.value = { ...brokenAvatarUrls.value, [key]: true }
}

const sessionUpdatedAtText = computed(() => {
  const ts = Number(accountInfo.value?.session_updated_at || 0)
  if (!Number.isFinite(ts) || ts <= 0) return '—'
  try {
    return new Date(ts * 1000).toLocaleString('zh-CN')
  } catch {
    return '—'
  }
})

let accountInfoRequest = null
const cancelAccountInfoLoad = () => {
  accountInfoRequest?.abort()
  accountInfoRequest = null
  accountInfoLoading.value = false
}

const loadAccountInfo = async () => {
  cancelAccountInfoLoad()
  accountInfoError.value = ''
  const account = String(selectedAccount.value || '').trim()
  if (!account) {
    accountInfo.value = null
    return
  }
  const request = new AbortController()
  accountInfoRequest = request
  accountInfoLoading.value = true
  const current = () => accountInfoRequest === request && account === String(selectedAccount.value || '').trim()
  try {
    const res = await getChatAccountInfo({ account, signal: request.signal })
    if (!current()) return
    if (res?.status !== 'success') {
      throw new Error(res?.message || '读取账号信息失败：接口未返回成功状态')
    }
    if (res.account !== account) throw new Error('账号详情与当前账号不一致')
    accountInfo.value = res
  } catch (error) {
    if (!current()) return
    accountInfo.value = null
    accountInfoError.value = error?.message || '读取账号信息失败'
  } finally {
    if (accountInfoRequest === request) {
      accountInfoRequest = null
      accountInfoLoading.value = false
    }
  }
}

const openAccountDialog = async () => {
  accountDialogOpen.value = true
  accountDeleteError.value = ''
  await loadAccountInfo()
}

const closeAccountDialog = () => {
  if (accountDeleteLoading.value) return
  cancelAccountInfoLoad()
  accountDialogOpen.value = false
}

const closeExportDialog = () => {
  exportMode.value = ''
}

watch(() => searchVisit.value?.returning, returning => {
  const trip = searchVisit.value
  if (!returning || trip?.view !== 'export-missing' || trip.data?.source !== 'jobs') return
  if (trip.account !== selectedAccount.value) {
    clearSearchVisit()
    return
  }
  exportMode.value = 'jobs'
})

watch(selectedAccount, () => {
  accountInfo.value = null
  if (!accountDialogOpen.value) return
  void loadAccountInfo()
}, { flush: 'sync' })

const railPinsRef = ref(null)
const lensTop = ref(0)
const lensHeight = ref(52)
const lensVisible = ref(false)
const prefersReducedMotion = ref(false)
let railResizeObserver = null
let removeReducedMotionListener = null

const isReducedMotion = computed(() => prefersReducedMotion.value || Boolean(themeStore?.reducedMotion))

const lensStyle = computed(() => ({
  transform: `translateY(${lensTop.value}px) scale(1.02)`,
  height: `${lensHeight.value}px`,
  opacity: lensVisible.value ? '1' : '0',
}))

const updateLensPosition = () => {
  const container = railPinsRef.value
  if (!container) {
    lensVisible.value = false
    return
  }
  const activeEl = container.querySelector('.sidebar-rail-action[aria-current="page"]')
  if (!activeEl) {
    lensVisible.value = false
    return
  }
  lensTop.value = Number(activeEl.offsetTop) || 0
  const measuredHeight = Number(activeEl.offsetHeight) || 0
  lensHeight.value = measuredHeight > 0 ? measuredHeight : 52
  lensVisible.value = true
}

const observeRailPins = () => {
  if (!railResizeObserver) return
  railResizeObserver.disconnect()
  const container = railPinsRef.value
  if (!container) return
  railResizeObserver.observe(container)
  for (const child of container.children) {
    if (child.classList?.contains('nav-liquid-lens')) continue
    railResizeObserver.observe(child)
  }
}

let unmounted = false

const syncLens = async () => {
  await nextTick()
  if (unmounted) return
  observeRailPins()
  updateLensPosition()
}

const bindReducedMotion = () => {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    prefersReducedMotion.value = false
    return
  }
  let mql
  try {
    mql = window.matchMedia('(prefers-reduced-motion: reduce)')
  } catch {
    prefersReducedMotion.value = false
    return
  }
  if (!mql) return
  prefersReducedMotion.value = Boolean(mql.matches)
  const handler = (event) => {
    prefersReducedMotion.value = Boolean(event?.matches ?? mql.matches)
  }
  if (typeof mql.addEventListener === 'function') {
    mql.addEventListener('change', handler)
    removeReducedMotionListener = () => {
      try { mql.removeEventListener('change', handler) } catch {}
    }
  } else if (typeof mql.addListener === 'function') {
    mql.addListener(handler)
    removeReducedMotionListener = () => {
      try { mql.removeListener(handler) } catch {}
    }
  }
}

onMounted(async () => {
  loadPins()
  bindReducedMotion()
  if (typeof ResizeObserver === 'function') {
    railResizeObserver = new ResizeObserver(() => {
      updateLensPosition()
    })
  }
  if (process.client && typeof window !== 'undefined') {
    document.addEventListener('keydown', onWindowKeydown)
    window.addEventListener('resize', updateLensPosition)
  }
  void syncLens()
  await chatAccounts.ensureLoaded()
  if (unmounted) return
})

onBeforeUnmount(() => {
  unmounted = true
  cancelAccountInfoLoad()
  railResizeObserver?.disconnect()
  railResizeObserver = null
  removeReducedMotionListener?.()
  removeReducedMotionListener = null
  if (!process.client || typeof window === 'undefined') return
  document.removeEventListener('keydown', onWindowKeydown)
  window.removeEventListener('resize', updateLensPosition)
})

const apiBase = useApiBase()

const selfAvatarUrl = computed(() => {
  const acc = String(selectedAccount.value || '').trim()
  if (!acc) return ''
  return accountAvatarUrl(acc, accountInfo.value || accountInfoByName.value?.[acc] || null)
})

const selectedAccountDisplayName = computed(() => {
  const acc = String(selectedAccount.value || '').trim()
  if (!acc) return ''
  return accountDisplayName(acc, accountInfo.value || accountInfoByName.value?.[acc] || null)
})

const refreshSwitchableAccounts = async () => {
  await chatAccounts.ensureLoaded({ force: true })
}

const selectAccountFromDialog = async (account) => {
  const next = normalizeAccountName(account)
  if (!next || accountDeleteLoading.value) return
  if (next === normalizeAccountName(selectedAccount.value)) return

  accountDeleteError.value = ''
  chatAccounts.setSelectedAccount(next)
}

const menu = ref(null)
const pins = ref([]), draft = ref([])
const editing = ref(false), resetRequested = ref(false)
const readError = ref(''), saveError = ref('')
const pinned = computed(() => pins.value.map(id => featureById.get(id)))
const sections = computed(() => {
  const ids = editing.value ? draft.value : pins.value
  const groups = new Map()
  for (const item of sidebarFeatures) {
    if (ids.includes(item.id)) continue
    if (!groups.has(item.group)) groups.set(item.group, [])
    groups.get(item.group).push(item)
  }
  return groups
})

function loadPins() {
  try {
    pins.value = readPins()
    readError.value = ''
  } catch (error) { readError.value = error.message }
}
function showMore() {
  editing.value = false
  saveError.value = ''
  menu.value.showModal()
}
async function editPins() {
  draft.value = [...pins.value]
  resetRequested.value = false
  editing.value = true
  await nextTick()
  menu.value.querySelector('.rail-options').scrollTop = 0
  menu.value.querySelector('footer button').focus({ preventScroll: true })
}
function move(index, delta) {
  const [id] = draft.value.splice(index, 1)
  draft.value.splice(index + delta, 0, id)
}
function restoreDefaults() {
  resetRequested.value = true
  draft.value = [...defaultPins]
}
function savePins() {
  try {
    localStorage.setItem(SIDEBAR_KEY, JSON.stringify(draft.value))
    pins.value = [...draft.value]
    readError.value = ''
    menu.value.close()
  } catch (error) { saveError.value = error.message }
}
function isCurrent(item) {
  const path = route.path.replace(/\/$/, '')
  if (path === '/search') return item.id === 'files' && route.query.view === 'attachments'
  return item.path && (path === item.path || path.startsWith(item.path + '/'))
}
function activate(item) {
  if (menu.value.open) menu.value.close()
  if (item.path) return navigateTo(item.path)
  if (item.id === 'backup') return openSettingsDialog('data-backup')
  exportMode.value = item.id
}

const onWindowKeydown = (event) => {
  if (event?.key !== 'Escape' || event.defaultPrevented || isImeComposing(event)) return
  if (accountDialogOpen.value) {
    if (hasBlockingModal(SIDEBAR_HIGHER_MODAL_SELECTOR)) return
    event.preventDefault()
    event.stopPropagation()
    closeAccountDialog()
  }
}

watch(
  () => [route.path, route.query?.view, pins.value.join(','), readError.value],
  () => {
    void syncLens()
  },
  { flush: 'post' },
)

const deleteCurrentAccountData = async () => {
  const account = String(selectedAccount.value || '').trim()
  if (!account || accountDeleteLoading.value || deleteCurrentAccountData._confirming) return

  if (process.client && typeof window !== 'undefined') {
    deleteCurrentAccountData._confirming = true
    let confirmed = false
    try {
      confirmed = await appConfirm(
        '将删除当前账号在本项目中的数据（解析缓存、导出缓存等），不会删除微信客户端内容。确认删除吗？',
        { danger: true }
      )
    } finally {
      deleteCurrentAccountData._confirming = false
    }
    if (!confirmed || String(selectedAccount.value || '').trim() !== account || accountDeleteLoading.value) return
  }

  accountDeleteLoading.value = true
  accountDeleteError.value = ''
  try {
    const result = await deleteChatAccount({ account })
    if (result?.status !== 'success') {
      throw new Error(result?.message || '删除账号数据失败：接口未返回成功状态')
    }

    cancelAccountInfoLoad()
    accountDialogOpen.value = false
    await chatAccounts.ensureLoaded({ force: true })
    await navigateTo('/')
  } catch (e) {
    accountDeleteError.value = e?.message || '删除账号数据失败'
  } finally {
    accountDeleteLoading.value = false
  }
}

</script>

<style scoped>
.sidebar-rail {
  --sidebar-rail-width: 84px;
  flex: 0 0 var(--sidebar-rail-width);
  width: var(--sidebar-rail-width);
  min-height: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  margin: 10px 0 10px 10px;
  padding: 12px 8px;
  border-radius: 20px;
  color: var(--sidebar-rail-icon-color);
}
.sidebar-rail button { cursor: pointer; border-radius: 14px; }
.sidebar-rail button:focus-visible { outline: 2px solid var(--chat-focus-ring); outline-offset: -2px; }
.sidebar-rail button:disabled { opacity: 0.35; cursor: default; }

.sidebar-account-button {
  position: relative;
  z-index: 10;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  flex: none;
  width: 100%;
  padding: 4px 2px;
  margin-bottom: 10px;
  text-align: center;
  transition: background 0.2s ease, transform 0.2s ease;
}
.sidebar-account-button:hover {
  background: rgba(255, 255, 255, 0.24);
}
html[data-theme='dark'] .sidebar-account-button:hover {
  background: rgba(255, 255, 255, 0.06);
}
.rail-avatar {
  width: 40px;
  height: 40px;
  flex: none;
  display: grid;
  place-items: center;
  overflow: hidden;
  border-radius: 13px;
  background: linear-gradient(140deg, #279972, #12523d);
  color: #ffffff;
  font-size: 12px;
  font-weight: 600;
  box-shadow: 0 5px 14px rgba(16, 94, 68, 0.25), inset 0 1px 0 rgba(255, 255, 255, 0.4);
}
.rail-avatar img { width: 100%; height: 100%; object-fit: cover; }
.rail-identity { width: 100%; min-width: 0; }
.rail-identity strong {
  display: block;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
  font-size: 11px;
  font-weight: 600;
  color: var(--txt-1, var(--app-text-primary));
}

.rail-pins {
  position: relative;
  z-index: 10;
  width: 100%;
  overflow-y: auto;
  overflow-x: hidden;
  scrollbar-width: thin;
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.nav-liquid-lens {
  position: absolute;
  top: 0;
  left: 0;
  right: 0;
  border-radius: 15px;
  pointer-events: none;
  z-index: 2;
  transition:
    transform 0.36s cubic-bezier(0.32, 1.28, 0.54, 1),
    height 0.28s cubic-bezier(0.32, 1.28, 0.54, 1),
    opacity 0.2s ease,
    background 0.16s ease,
    box-shadow 0.16s ease;
}
.nav-liquid-lens.is-reduced-motion {
  transition: none;
}
@media (prefers-reduced-motion: reduce) {
  .nav-liquid-lens {
    transition: none;
  }
}
.nav-lens-bar {
  position: absolute;
  left: 4px;
  top: 14px;
  bottom: 14px;
  width: 3px;
  border-radius: 999px;
  background: var(--accent, var(--sidebar-rail-icon-active-color));
  box-shadow: 0 0 8px rgba(20, 168, 108, 0.55);
  z-index: 2;
}

.rail-tools {
  position: relative;
  z-index: 10;
  flex: none;
  width: 100%;
  padding-top: 8px;
  margin-top: 6px;
  border-top: 1px solid var(--hairline, var(--sidebar-rail-border));
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.sidebar-rail-action {
  position: relative;
  z-index: 3;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  width: 100%;
  min-height: 52px;
  gap: 2px;
  margin: 0;
  padding: 6px 4px;
  border-radius: 15px;
  text-align: center;
  font-size: 11px;
  line-height: 1.25;
  color: var(--txt-2, var(--sidebar-rail-icon-color));
  opacity: 0.74;
  transition: color 0.2s ease, opacity 0.2s ease, transform 0.2s ease, background 0.2s ease;
}
.rail-tools .sidebar-rail-action {
  min-height: 44px;
  border-radius: 12px;
}
.sidebar-rail-action svg { flex: none; }
.sidebar-rail-action span {
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sidebar-rail-action:hover:not([aria-current='page']) {
  opacity: 1;
  background: rgba(255, 255, 255, 0.24);
}
html[data-theme='dark'] .sidebar-rail-action:hover:not([aria-current='page']) {
  background: rgba(255, 255, 255, 0.06);
}
.sidebar-rail-action:is([aria-current=page],[aria-pressed=true],[aria-expanded=true]) {
  background: var(--sidebar-rail-active-bg);
  color: var(--sidebar-rail-icon-active-color);
  opacity: 1;
  font-weight: 600;
}
.rail-pins .sidebar-rail-action[aria-current='page'] {
  background: transparent;
  transform: translateY(-0.5px);
}

.rail-menu {
  margin: auto auto 14px calc(var(--sidebar-rail-width, 84px) + 18px);
  width: min(410px, calc(100vw - var(--sidebar-rail-width, 84px) - 32px));
  max-height: calc(100dvh - 64px);
  background: var(--modal-bg, var(--app-surface-bg));
  color: var(--txt-1, var(--app-text-primary));
  border: 1px solid var(--island-border, var(--app-border));
  border-radius: 22px;
  padding: 0;
  box-shadow: 0 24px 64px rgba(10, 42, 34, 0.22), inset 0 1.5px 0 var(--rim-top, rgba(255, 255, 255, 0.8));
}
.rail-menu::backdrop {
  background: var(--modal-backdrop, rgba(12, 30, 24, 0.34));
}
html[data-theme='dark'] .rail-menu {
  box-shadow: 0 24px 64px rgba(0, 0, 0, 0.52), inset 0 1.5px 0 var(--rim-top, rgba(255, 255, 255, 0.18));
}
.rail-dialog { display: flex; flex-direction: column; max-height: calc(100dvh - 68px); font-size: 13px; }
.rail-dialog header, .rail-dialog footer, .rail-dialog li, .rail-dialog button { display: flex; align-items: center; gap: 8px; }
.rail-dialog header, .rail-dialog footer { flex: none; padding: 12px 16px; }
.rail-dialog header, .rail-dialog li { border-bottom: 1px solid var(--hairline, var(--app-border)); }
.rail-dialog h2 { flex: 1; font-size: 15px; font-weight: 600; color: var(--txt-1, var(--app-text-primary)); }
.rail-dialog h3 { font-size: 12px; margin: 12px 8px 6px; color: var(--txt-3, var(--app-text-secondary)); font-weight: 600; }
.rail-dialog button { padding: 7px 10px; border-radius: 12px; color: var(--txt-1, var(--app-text-primary)); transition: background 0.16s ease, color 0.16s ease; }
.rail-dialog button:not(:disabled):not(.key-glass):not(.key-send):hover { background: var(--accent-soft, rgba(18, 158, 104, 0.12)); }
.rail-edit {
  color: var(--accent, var(--chat-accent));
  font-size: 12px;
  font-weight: 600;
  border-radius: 999px;
  padding: 5px 11px;
}
.rail-close-btn {
  width: 30px;
  height: 30px;
  padding: 0;
  justify-content: center;
  border-radius: 999px;
  color: var(--txt-2, var(--app-text-secondary));
}
.rail-reset-btn {
  color: var(--accent, var(--chat-accent));
  font-size: 13px;
  font-weight: 500;
}
.rail-cancel-btn {
  border-radius: 999px;
  padding: 6px 14px;
  font-size: 13px;
}
.rail-options { padding: 0 12px 14px; overflow-y: auto; overscroll-behavior: contain; min-height: 0; }
.rail-options p { font-size: 12px; margin: 12px 8px; color: var(--txt-2, var(--app-text-secondary)); }
.rail-options li { padding: 5px 4px 5px 8px; }
.rail-options li span { flex: 1; }
.rail-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 4px; }
.rail-grid button { text-align: left; }
.rail-grid button[aria-current='page'] { color: var(--accent, var(--sidebar-rail-icon-active-color)); font-weight: 600; }
.rail-grid button svg:last-child:not(:first-child) { margin-left: auto; }
.rail-dialog footer { border-top: 1px solid var(--hairline, var(--app-border)); }
.rail-dialog footer button:first-child { margin-right: auto; }
.rail-dialog .rail-save,
.rail-dialog .rail-save:not(:disabled):hover {
  color: #ffffff;
  border-radius: 999px;
  padding: 6px 18px;
  font-weight: 600;
}
.sidebar-rail [role=alert] { color: var(--danger-color, #b91c1c); padding: 6px; overflow-wrap: anywhere; font-size: 11px; position: relative; z-index: 4; }
.rail-pins [role=alert] button { display: block; margin-top: 6px; text-decoration: underline; }

.account-info-dialog-panel {
  color: var(--txt-1, var(--app-text-primary));
}
.account-dialog-header {
  border-bottom: 1px solid var(--hairline, var(--app-border));
}
.account-dialog-title { color: var(--txt-1, var(--app-text-primary)); }
.account-dialog-section-label,
.account-dialog-secondary { color: var(--txt-2, var(--app-text-secondary)); }
.account-dialog-muted { color: var(--txt-3, var(--app-text-muted)); }
.account-dialog-close { color: var(--txt-2, var(--app-text-secondary)); }
.account-dialog-accent-btn { color: var(--accent, var(--chat-accent)); }
.account-dialog-accent-btn:hover { opacity: 0.82; }
.account-avatar-fallback {
  background: linear-gradient(140deg, #279972, #12523d);
}
.account-switch-row--idle {
  border: 1px solid transparent;
  background: transparent;
}
.account-switch-row--idle:hover {
  background: rgba(255, 255, 255, 0.34);
  border-color: var(--island-border, var(--app-border));
}
html[data-theme='dark'] .account-switch-row--idle:hover {
  background: rgba(255, 255, 255, 0.06);
}
.account-key-badge {
  background: var(--accent-soft, rgba(18, 158, 104, 0.14));
  color: var(--accent, var(--chat-accent));
}
.account-dialog-notice {
  border: 1px solid rgba(217, 119, 6, 0.28);
  background: rgba(254, 243, 199, 0.65);
  color: #78350f;
}
html[data-theme='dark'] .account-dialog-notice {
  border-color: rgba(245, 158, 11, 0.32);
  background: rgba(120, 53, 15, 0.28);
  color: #fde68a;
}
.account-dialog-danger-btn {
  border: 1px solid rgba(239, 68, 68, 0.3);
  background: rgba(254, 226, 226, 0.72);
  color: #b91c1c;
}
.account-dialog-danger-btn:hover:not(:disabled) {
  background: rgba(254, 202, 202, 0.88);
}
html[data-theme='dark'] .account-dialog-danger-btn {
  border-color: rgba(248, 113, 113, 0.32);
  background: rgba(127, 29, 29, 0.34);
  color: #fca5a5;
}
html[data-theme='dark'] .account-dialog-danger-btn:hover:not(:disabled) {
  background: rgba(153, 27, 27, 0.48);
}

@media (max-width: 640px) {
  .sidebar-rail {
    --sidebar-rail-width: 72px;
    margin: 6px 0 6px 6px;
    padding: 10px 6px;
  }
  .rail-menu { margin: auto; width: calc(100vw - 24px); }
  .rail-identity { display: none; }
}
</style>
