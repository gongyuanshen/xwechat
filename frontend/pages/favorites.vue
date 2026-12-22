<template>
  <div class="records-page records-page--favorites">
    <div ref="scrollEl" data-search-scroll class="records-page__scroll">
      <main class="records-page__frame">
        <header class="records-masthead">
          <div class="records-masthead__identity">
            <div class="records-masthead__title-group">
              <h1>收藏</h1>
              <span class="records-masthead__count">共<strong>{{ databaseTotal }}</strong>条收藏</span>
            </div>
          </div>

          <div class="records-masthead__actions">
            <button v-if="focusedFavorite" type="button" class="records-more" :disabled="isSuspended" @click="loadItems()">全部收藏</button>
            <label class="records-search">
              <i class="fa-solid fa-magnifying-glass" aria-hidden="true"></i>
              <input v-model="keyword" type="search" aria-label="搜索收藏" placeholder="搜索正文、标题或来源" autocomplete="off" :disabled="isSuspended" />
              <button v-if="keyword && !isSuspended" type="button" class="records-search__clear" title="清空搜索" aria-label="清空搜索" @click="keyword = ''">
                <i class="fa-solid fa-xmark" aria-hidden="true"></i>
              </button>
            </label>
            <button type="button" class="records-icon-button" title="导出收藏" aria-label="导出收藏" :disabled="isSuspended || !selectedAccount" @click="openExportDialog">
              <i class="fa-solid fa-file-export" aria-hidden="true"></i>
            </button>
            <button
              type="button"
              class="records-icon-button"
              :title="loading ? '正在刷新' : '刷新收藏'"
              :aria-label="loading ? '正在刷新' : '刷新收藏'"
              :disabled="loading || isSuspended"
              @click="loadItems({ force: true })"
            >
              <i class="fa-solid fa-arrow-rotate-right" :class="{ 'fa-spin': loading }" aria-hidden="true"></i>
            </button>
          </div>
        </header>

        <section class="records-body favorites-chat" aria-label="收藏消息列表">
          <div class="favorites-toolbar">
            <div class="favorites-types frosted-track" role="group" aria-label="收藏类型">
              <button
                v-for="option in typeOptions"
                :key="option.value"
                type="button"
                :class="kindFilter === option.value ? 'is-active key-glass key-glass-accent' : ''"
                :aria-pressed="kindFilter === option.value"
                :disabled="isSuspended"
                @click="kindFilter = option.value"
              >
                <i :class="['fa-solid', option.icon]" aria-hidden="true"></i>
                <span>{{ option.label }}</span>
                <span class="favorites-types__count">{{ option.count }}</span>
              </button>
            </div>

            <label class="favorites-tag-filter frosted-track" :class="{ 'is-disabled': isSuspended || !tags.length }">
              <i class="fa-solid fa-tag" aria-hidden="true"></i>
              <select v-model="tagFilter" aria-label="按收藏标签筛选" :disabled="isSuspended || !tags.length">
                <option value="0">全部标签</option>
                <option v-for="tag in tags" :key="tag.localId" :value="String(tag.localId)">
                  {{ tag.name || `标签 ${tag.localId}` }}
                </option>
              </select>
              <i class="fa-solid fa-chevron-down" aria-hidden="true"></i>
            </label>
          </div>

          <p
            v-if="actionError"
            role="alert"
            class="favorite-banner favorite-banner--error"
            :class="{ 'privacy-blur': privacyMode }"
          >
            {{ actionError }}
          </p>
          <p
            v-else-if="actionNotice"
            role="status"
            class="favorite-banner favorite-banner--notice"
            :class="{ 'privacy-blur': privacyMode }"
          >
            {{ actionNotice }}
          </p>

          <div v-if="isSuspended" class="records-state" role="status">
            <div class="records-state__inner">
              <span class="records-state__icon" aria-hidden="true"><i class="fa-solid fa-lock"></i></span>
              <div class="records-state__title">资料已锁定</div>
              <div class="records-state__text">解锁后可继续查看收藏</div>
            </div>
          </div>
          <div v-else-if="loading && !items.length" class="records-state records-state--loading" role="status" aria-live="polite">
            <div class="records-state__inner">
              <span class="records-state__icon" aria-hidden="true"><i class="fa-solid fa-arrow-rotate-right fa-spin"></i></span>
              <div class="records-state__title">正在加载收藏</div>
              <div class="records-state__text">正在读取已解密收藏库</div>
            </div>
          </div>
          <div v-else-if="error" class="records-state records-state--error">
            <div class="records-state__inner">
              <span class="records-state__icon" aria-hidden="true"><i class="fa-solid fa-triangle-exclamation"></i></span>
              <div class="records-state__title">加载失败</div>
              <ErrorNotice :message="error" :class="{ 'privacy-blur': privacyMode }" compact />
            </div>
          </div>
          <div v-else-if="!items.length" class="records-state">
            <div class="records-state__inner">
              <span class="records-state__icon" aria-hidden="true"><i class="fa-regular fa-bookmark"></i></span>
              <div class="records-state__title">暂无收藏</div>
              <div class="records-state__text">当前筛选条件下没有收藏内容</div>
            </div>
          </div>
          <div v-else class="favorites-message-list">
            <article
              v-for="item in items"
              :key="favoriteKey(item)"
              :data-search-key="favoriteKey(item)"
              class="favorite-message-row bento-card"
              :class="{ 'is-returned': returnedKey === favoriteKey(item) }"
              :data-search-original="focusedFavorite && destination.target.value ? '' : undefined"
              tabindex="-1"
            >
              <button
                type="button"
                class="favorite-avatar"
                :class="{ 'privacy-blur': privacyMode }"
                :title="canLocateOriginalMessage(item) ? `定位${sourceDisplayName(item)}的原消息` : (item.anchorReason || sourceDisplayName(item))"
                @click="openSourceChat(item, $event.currentTarget.closest('article'))"
              >
                <img
                  v-if="sourceAvatar(item) && !avatarBroken[favoriteKey(item)]"
                  :src="sourceAvatar(item)"
                  :alt="sourceDisplayName(item)"
                  loading="lazy"
                  decoding="async"
                  fetchpriority="low"
                  referrerpolicy="no-referrer"
                  @error="avatarBroken[favoriteKey(item)] = true"
                />
                <span v-else>{{ sourceInitial(item) }}</span>
              </button>

              <div class="favorite-message-body">
                <div class="favorite-message-head" :class="{ 'privacy-blur': privacyMode }">
                  <div class="favorite-sender-line">
                    <strong>{{ sourceDisplayName(item) }}</strong>
                    <span v-if="sourceContextName(item)">来自 {{ sourceContextName(item) }}</span>
                  </div>
                  <time>{{ item.updateTimeText || '时间未记录' }}</time>
                </div>

                <div class="favorite-content-stack" :class="{ 'privacy-blur': privacyMode }">
                  <strong v-if="focusedFavorite && item.title !== item.typeLabel && !item.textBlocks.includes(item.title)" class="text-sm">{{ item.title }}</strong>
                  <span v-if="focusedFavorite && item.tags.length" class="text-xs">{{ item.tags.map(tag => tag.name).join(' · ') }}</span>
                  <MessageContent
                    v-for="message in favoriteMessages(item)"
                    :key="message.id"
                    :message="message"
                    :state="messageState"
                  />
                </div>

                <p
                  v-if="!canLocateOriginalMessage(item) && item.anchorReason"
                  class="favorite-anchor-hint"
                  data-testid="favorite-anchor-reason"
                >
                  {{ item.anchorReason }}
                </p>

                <div class="favorite-actions">
                  <button
                    type="button"
                    data-search-open
                    data-action="locate-source"
                    class="favorite-action-btn key-glass key-glass-btn"
                    :class="canLocateOriginalMessage(item) ? 'favorite-action-btn--primary key-glass-accent' : 'favorite-action-btn--muted'"
                    :title="canLocateOriginalMessage(item) ? '直达聊天中的原消息气泡' : (item.anchorReason || '当前快照中未找到对应原消息锚点')"
                    @click="openSourceChat(item, $event.currentTarget.closest('article'))"
                  >
                    <span>定位原消息</span>
                  </button>
                  <button
                    type="button"
                    data-action="save-library"
                    class="favorite-action-btn key-glass key-glass-btn"
                    :disabled="!canArchiveFavorite(item)"
                    title="将该收藏归入本地资料夹并保留稳定收藏标识"
                    @click="openLibrarySave(item)"
                  >
                    <span>存入资料夹</span>
                  </button>
                  <button
                    type="button"
                    data-action="save-matter"
                    class="favorite-action-btn key-glass key-glass-btn"
                    :disabled="!canArchiveFavorite(item)"
                    title="将该收藏存为待办事项并保留收藏出处"
                    @click="openMatterSave(item)"
                  >
                    <span>存为事项</span>
                  </button>
                </div>
              </div>
            </article>
          </div>

          <button v-if="hasMore && !isSuspended" type="button" class="records-more" :disabled="loading" @click="loadItems({ append: true })">
            <i class="fa-solid fa-chevron-down" aria-hidden="true"></i>
            <span>{{ loading ? '正在载入' : `继续载入 ${items.length} / ${total}` }}</span>
          </button>
        </section>
      </main>
    </div>

    <div v-if="preview.kind && !isSuspended" class="favorite-preview" role="dialog" aria-modal="true" aria-label="媒体预览" @click.self="closePreview">
      <button type="button" class="favorite-preview__close" title="关闭预览" aria-label="关闭预览" @click="closePreview">
        <i class="fa-solid fa-xmark" aria-hidden="true"></i>
      </button>
      <img v-if="preview.kind === 'image'" :src="preview.url" alt="收藏图片预览" />
      <video v-else-if="preview.kind === 'video'" :src="preview.url" :poster="preview.poster" controls autoplay></video>
    </div>

    <ChatHistoryFloatingWindows v-if="hasFloatingWindows" :state="historyOverlayState" />

    <LibrarySaveDialog
      v-if="libraryDialog && !isSuspended"
      :open="true"
      :account="libraryDialog.account"
      :item="libraryDialog.item"
      @close="libraryDialog = null"
      @saved="onLibrarySaved"
      @locked="onDialogLocked"
    />

    <MatterSaveDialog
      v-if="matterDialog && !isSuspended"
      :account="matterDialog.account"
      :source="matterDialog.source"
      :title="matterDialog.title"
      @close="matterDialog = null"
      @saved="onMatterSaved"
      @locked="onDialogLocked"
    />

    <RecordExportDialog
      v-if="exportDialogMounted && !isSuspended"
      :open="exportDialogOpen && !isSuspended"
      dataset="favorites"
      title="收藏"
      :account="selectedAccount || ''"
      :query="keyword"
      :type-options="favoriteExportTypeOptions"
      @close="exportDialogOpen = false"
    />
  </div>
</template>

<script setup>
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { useAccountRecordList } from '~/composables/useAccountRecordList'
import { useApi } from '~/composables/useApi'
import { useApiBase } from '~/composables/useApiBase'
import { useDesktopSuspended } from '~/composables/useDesktopSuspended'
import { useSearchDestination } from '~/composables/useSearchDestination'
import { useSearchVisit } from '~/composables/useSearchVisit'
import MessageContent from '~/components/chat/MessageContent.vue'
import ErrorNotice from '~/components/ErrorNotice.vue'
import { defineNamedAsyncComponent } from '~/utils/asyncComponent'

let recordExportDialogPromise = null
const loadRecordExportDialog = () => {
  if (!recordExportDialogPromise) {
    recordExportDialogPromise = import('~/components/RecordExportDialog.vue').catch((error) => {
      recordExportDialogPromise = null
      throw error
    })
  }
  return recordExportDialogPromise
}
const ChatHistoryFloatingWindows = defineNamedAsyncComponent('ChatHistoryFloatingWindows', () => import('~/components/chat/ChatHistoryFloatingWindows.vue'))
const RecordExportDialog = defineNamedAsyncComponent('RecordExportDialog', loadRecordExportDialog)
const MatterSaveDialog = defineNamedAsyncComponent('MatterSaveDialog', () => import('~/components/chat/MatterSaveDialog.vue'))
const LibrarySaveDialog = defineNamedAsyncComponent('LibrarySaveDialog', () => import('~/components/library/LibrarySaveDialog.vue'))
import { useChatHistoryWindows } from '~/composables/chat/useChatHistoryWindows'
import { getChatHistoryPreviewLines } from '~/lib/chat/chat-history'
import { parseTextWithEmoji } from '~/lib/wechat-emojis'
import { useApplicationAccountsStore } from '~/stores/applicationAccounts'
import { useChatAccountsStore } from '~/stores/chatAccounts'
import { usePrivacyStore } from '~/stores/privacy'

if (typeof useHead === 'function') useHead({ title: '收藏 - xwechat' })

const api = useApi()
const apiBase = String(useApiBase() || '/api').replace(/\/$/, '')
const chatAccounts = useChatAccountsStore()
const { selectedAccount } = storeToRefs(chatAccounts)
const applicationAccounts = useApplicationAccountsStore()
const destination = useSearchDestination('/favorites', selectedAccount)
const { visit, clear: clearVisit, open: openVisit, suspended: visitSuspended } = useSearchVisit()
const desktopSuspended = useDesktopSuspended()
const isSuspended = computed(() => Boolean(desktopSuspended.value || visitSuspended.value))
const revision = computed(() => Number(applicationAccounts.revisions?.[selectedAccount.value] || 0))
const focusedFavorite = ref(false)
const privacyStore = usePrivacyStore()
const { privacyMode } = storeToRefs(privacyStore)

const TYPE_META = {
  1: { label: '文本', icon: 'fa-align-left' },
  2: { label: '图片', icon: 'fa-image' },
  3: { label: '语音', icon: 'fa-microphone-lines' },
  4: { label: '视频', icon: 'fa-video' },
  5: { label: '链接', icon: 'fa-link' },
  6: { label: '位置', icon: 'fa-location-dot' },
  7: { label: '音乐', icon: 'fa-music' },
  8: { label: '文件', icon: 'fa-file' },
  14: { label: '聊天记录', icon: 'fa-comments' },
  16: { label: '商品', icon: 'fa-bag-shopping' },
  18: { label: '笔记', icon: 'fa-note-sticky' },
  20: { label: '视频号', icon: 'fa-circle-play' },
}

const favoriteExportTypeOptions = [
  { value: 'text', label: '文本', icon: 'fa-align-left' },
  { value: 'image', label: '图片', icon: 'fa-image' },
  { value: 'voice', label: '语音', icon: 'fa-microphone-lines' },
  { value: 'video', label: '视频', icon: 'fa-video' },
  { value: 'file', label: '文件', icon: 'fa-file' },
  { value: 'link', label: '链接 / 视频号', icon: 'fa-link' },
  { value: 'location', label: '位置', icon: 'fa-location-dot' },
  { value: 'chatHistory', label: '聊天记录', icon: 'fa-comments' },
  { value: 'emoji', label: '表情', icon: 'fa-face-smile' },
  { value: 'other', label: '其他', icon: 'fa-ellipsis' },
]

const kindFilter = ref('all')
const tagFilter = ref('0')
const databaseTotal = ref(0)
const tags = ref([])
const typeCounts = ref({})
const exportDialogMounted = ref(false)
const exportDialogOpen = ref(false)
let exportDialogOpenToken = 0
const openExportDialog = async () => {
  if (isSuspended.value || !selectedAccount.value) return
  const token = ++exportDialogOpenToken
  if (!exportDialogMounted.value) {
    exportDialogOpen.value = false
    exportDialogMounted.value = true
    try {
      await loadRecordExportDialog()
    } catch (loadError) {
      console.warn('加载收藏导出对话框失败:', loadError)
      if (token === exportDialogOpenToken) {
        exportDialogMounted.value = false
      }
      return
    }
    await Promise.resolve()
    await nextTick()
    await Promise.resolve()
    await nextTick()
    if (token !== exportDialogOpenToken || isSuspended.value || !selectedAccount.value) return
  }
  exportDialogOpen.value = true
}
const libraryDialog = ref(null)
const matterDialog = ref(null)
const avatarBroken = reactive({})
const preview = reactive({ kind: '', url: '', poster: '' })
const historySelectedContact = ref({ username: '' })
const playingVoiceId = ref('')
const voiceRefs = new Map()
const closePreview = () => Object.assign(preview, { kind: '', url: '', poster: '' })
const closeDialogs = () => {
  exportDialogOpenToken += 1
  libraryDialog.value = null
  matterDialog.value = null
  exportDialogOpen.value = false
  exportDialogMounted.value = false
  closePreview()
  if (typeof historyState?.closeAllChatHistoryModals === 'function') historyState.closeAllChatHistoryModals()
  for (const audio of voiceRefs.values()) audio.pause()
  playingVoiceId.value = ''
}

const {
  keyword,
  items,
  total,
  hasMore,
  loading,
  error,
  actionError,
  actionNotice,
  snapshotGeneration,
  returnedKey,
  scrollEl,
  clearPageState,
  loadItems,
} = useAccountRecordList({
  api,
  chatAccounts,
  selectedAccount,
  privacyStore,
  isSuspended,
  revision,
  pageSize: 60,
  filterRefs: [kindFilter, tagFilter],
  beforeLoad: (options) => {
    focusedFavorite.value = !!options?.original
  },
  fetchPage: ({ account, q, limit, offset, signal, options }) => api.listFavorites({
    account,
    target: options?.original,
    q,
    kind: kindFilter.value,
    tagId: Number(tagFilter.value || 0),
    limit,
    offset,
    signal,
  }),
  validateResponse: (response, { options }) => {
    if (!Array.isArray(response?.items)) throw new Error('收藏列表响应无效。')
    const original = options?.original
    if (original) {
      if (original.origin === 'library' || original.origin === 'matters') {
        if (destination.target.value !== original || response.account !== original.account) {
          throw new Error('账号或资料状态已变化，请返回重新查找。')
        }
      } else {
        destination.verify(original, response)
      }
      if (response.items.length !== 1 || response.items[0].localId !== original.localId || response.items[0].serverIdStr !== original.serverId) {
        throw new Error('原收藏不存在或标识已变化，请返回重新查找。')
      }
    }
  },
  applyResponse: (response) => {
    databaseTotal.value = Number(response?.databaseTotal || 0)
    tags.value = Array.isArray(response?.tags) ? response.tags : []
    typeCounts.value = response?.typeCounts && typeof response.typeCounts === 'object' ? response.typeCounts : {}
  },
  afterApply: async (_response, { options }) => {
    if (options?.original) await destination.focus(options.original)
  },
  onResetItems: () => {
    for (const key of Object.keys(avatarBroken)) delete avatarBroken[key]
  },
  onClearPageState: () => {
    focusedFavorite.value = false
    closeDialogs()
    databaseTotal.value = 0
    tags.value = []
    typeCounts.value = {}
  },
  snapshotChangeMessage: '聊天快照已变化，请刷新收藏列表。',
  loadErrorMessage: '加载收藏失败',
  searchVisit: {
    visit,
    clear: clearVisit,
    view: 'favorites',
    expectedPath: '/chat',
    restoreFilters: (filters) => {
      kindFilter.value = filters?.kindFilter ?? 'all'
      tagFilter.value = filters?.tagFilter ?? '0'
    },
    applyRestoredPage: (page) => {
      databaseTotal.value = Number(page?.databaseTotal || 0)
      tags.value = Array.isArray(page?.tags) ? page.tags : []
      typeCounts.value = page?.typeCounts && typeof page.typeCounts === 'object' ? page.typeCounts : {}
    },
    restoreErrorMessage: '恢复收藏列表位置失败，请刷新重试。',
  },
  onBeforeMountInit: () => {
    return { original: destination.target.value }
  },
  onInitialLoad: async (mountContext) => {
    const original = mountContext?.original
    if (!original) return false
    if (destination.target.value === original) await loadItems({ original })
    return true
  },
  onUnmountCleanup: () => {
    unbindFloatingDragListeners()
    for (const audio of voiceRefs.values()) audio.pause()
    voiceRefs.clear()
  },
})

const typeOptions = computed(() => {
  const rows = Object.entries(typeCounts.value || {})
    .map(([value, count]) => ({
      value: String(value),
      count: Number(count || 0),
      ...(TYPE_META[Number(value)] || { label: `类型 ${value}`, icon: 'fa-bookmark' }),
    }))
    .filter((item) => item.count > 0)
    .sort((a, b) => Number(a.value) - Number(b.value))
  return [{ label: '全部', value: 'all', icon: 'fa-layer-group', count: Number(databaseTotal.value || 0) }, ...rows]
})

const favoriteKey = (item) => `${item.localId}-${item.serverIdStr}`
const looksLikeRawId = (value) => {
  const text = String(value || '').trim()
  return text.startsWith('wxid_') || text.endsWith('@chatroom') || text.startsWith('gh_')
}

const contactName = (contact) => {
  const raw = String(contact?.username || '').trim()
  for (const value of [contact?.displayName, contact?.name, contact?.nickname, contact?.remark]) {
    const text = String(value || '').trim()
    if (text && text !== raw && !looksLikeRawId(text)) return text
  }
  return ''
}

const sourceIdentity = (item) => item?.senderContact || item?.sourceChatContact || item?.sourceContact || {}
const sourceDisplayName = (item) => String(item?.originalMessage?.senderDisplayName || '').trim()
  || contactName(sourceIdentity(item))
  || String(item?.sourceName || '').trim()
  || '未知来源'
const sourceAvatar = (item) => String(
  item?.originalMessage?.senderAvatar || sourceIdentity(item)?.avatar || sourceIdentity(item)?.avatarUrl || ''
).trim()
const sourceInitial = (item) => Array.from(sourceDisplayName(item))[0] || '?'
const sourceChatUsername = (item) => String(item?.conversationUsername || item?.sourceUsername || item?.sourceChatUsername || '').trim()
const sourceContextName = (item) => {
  const context = item?.conversationContact || item?.sourceContact
  if (!context?.isGroup) return ''
  const name = contactName(context)
  return name && name !== sourceDisplayName(item) ? name : ''
}

const isCanonicalChatAnchor = (anchor) => (
  typeof anchor === 'string'
  && /^[^:]+:[^:]+:[1-9][0-9]*$/.test(anchor)
  && !anchor.startsWith('anti_revoke:')
  && !anchor.toLowerCase().startsWith('favorite:')
  && !anchor.toLowerCase().startsWith('biz:')
)

const favoriteMessageAnchor = (item) => {
  const raw = String(item?.anchorId || '').trim()
  return isCanonicalChatAnchor(raw) ? raw : ''
}

const anchorUsername = (item) => String(item?.anchorUsername || sourceChatUsername(item) || '').trim()

const canLocateOriginalMessage = (item) => Boolean(
  !isSuspended.value
  && selectedAccount.value
  && item?.anchorStatus === 'available'
  && favoriteMessageAnchor(item)
  && anchorUsername(item)
)

const favoriteAnchor = (item) => String(
  item?.favoriteAnchor || `favorite:${Number(item?.localId || 0)}:${String(item?.serverIdStr ?? item?.serverId ?? '0')}`
).trim()

const favoriteSourceUsername = (item) => String(
  item?.favoriteSourceUsername || item?.conversationUsername || favoriteAnchor(item)
).trim()

const canArchiveFavorite = (item) => Boolean(
  !isSuspended.value
  && selectedAccount.value
  && Number(item?.localId || 0) >= 1
)

const buildFavoriteSaveTitle = (item) => {
  const title = String(item?.title || '').trim()
  const typeLabel = String(item?.typeLabel || '微信收藏').trim()
  const summary = String(item?.summary || '').trim()
  if (title && title !== typeLabel) return title.slice(0, 200)
  if (summary) return `${typeLabel} · ${summary}`.slice(0, 200)
  return (title || typeLabel || '微信收藏').slice(0, 200)
}

const snapshotPageData = (generation) => ({
  filters: {
    keyword: keyword.value,
    kindFilter: kindFilter.value,
    tagFilter: tagFilter.value,
  },
  page: {
    items: items.value,
    total: total.value,
    databaseTotal: databaseTotal.value,
    hasMore: hasMore.value,
    tags: tags.value,
    typeCounts: typeCounts.value,
    snapshotGeneration: generation,
  },
})

const openSourceChat = async (item, rowEl = null) => {
  actionError.value = ''
  actionNotice.value = ''
  if (isSuspended.value) {
    actionError.value = '资料已锁定，解锁后再定位原消息。'
    return
  }
  const account = selectedAccount.value
  const username = anchorUsername(item)
  const anchor = favoriteMessageAnchor(item)
  if (!account || !username || !anchor || item?.anchorStatus !== 'available') {
    actionError.value = item?.anchorReason || '当前快照的消息库中未找到该收藏对应的唯一原消息，无法定位原消息。'
    return
  }
  const generation = snapshotGeneration.value || 'legacy'
  try {
    await openVisit({
      props: { account, revision: revision.value, embedded: false },
      view: 'favorites',
      path: '/chat',
      row: rowEl || null,
      data: snapshotPageData(generation),
      target: {
        kind: 'source',
        origin: 'search',
        account,
        username,
        anchor,
        snapshotGeneration: generation,
      },
    })
  } catch (cause) {
    if (account === selectedAccount.value && !isSuspended.value) {
      actionError.value = cause?.message || '定位原消息失败，请重试。'
    }
  }
}

const openLibrarySave = (item) => {
  actionError.value = ''
  actionNotice.value = ''
  if (!canArchiveFavorite(item)) {
    actionError.value = '当前收藏缺少有效标识，无法存入资料夹。'
    return
  }
  libraryDialog.value = {
    account: selectedAccount.value,
    item: {
      kind: 'favorite',
      title: buildFavoriteSaveTitle(item),
      tags: Array.isArray(item?.tags)
        ? item.tags.map((tag) => String(tag?.name || '').trim()).filter(Boolean)
        : [],
      source: {
        username: favoriteSourceUsername(item),
        anchor: favoriteAnchor(item),
      },
    },
  }
}

const openMatterSave = (item) => {
  actionError.value = ''
  actionNotice.value = ''
  if (!canArchiveFavorite(item)) {
    actionError.value = '当前收藏缺少有效标识，无法存为事项。'
    return
  }
  matterDialog.value = {
    account: selectedAccount.value,
    source: {
      username: favoriteSourceUsername(item),
      anchor: favoriteAnchor(item),
    },
    title: buildFavoriteSaveTitle(item),
  }
}

const onLibrarySaved = () => {
  libraryDialog.value = null
  actionNotice.value = '已归入本地资料夹并保留稳定收藏出处。'
}

const onMatterSaved = () => {
  matterDialog.value = null
  actionNotice.value = '已存为事项并保留稳定收藏出处。'
}

const onDialogLocked = (err) => {
  clearPageState()
  error.value = typeof err?.data?.detail === 'string' ? err.data.detail : (err?.message || '应用已锁定，请解锁后重试。')
}

const buildMediaUrl = (kind, item, md5) => {
  const account = String(selectedAccount.value || '').trim()
  const hash = String(md5 || '').trim()
  if (!account || !hash) return ''
  const query = new URLSearchParams({ account, md5: hash })
  const username = sourceChatUsername(item)
  if (username) query.set('username', username)
  return `${apiBase}/chat/media/${kind}?${query.toString()}`
}

const buildVoiceUrl = (item) => {
  const account = String(selectedAccount.value || '').trim()
  const serverId = String(item?.sourceId || '').trim()
  if (!account || !/^\d+$/.test(serverId)) return ''
  return `${apiBase}/favorites/media/voice?${new URLSearchParams({ account, server_id: serverId }).toString()}`
}

const attachmentMessage = (item, attachment, index) => {
  const original = item?.originalMessage && typeof item.originalMessage === 'object' ? item.originalMessage : {}
  let renderType = String(attachment?.renderType || 'text').trim()
  if (renderType === 'contact') renderType = 'text'
  const title = String(attachment?.title || attachment?.typeLabel || '收藏内容').trim()
  const content = String(attachment?.description || attachment?.title || `[${attachment?.typeLabel || '收藏内容'}]`).trim()
  const fullMd5 = String(attachment?.fullMd5 || '').trim()
  const thumbMd5 = String(attachment?.thumbMd5 || '').trim()
  const location = attachment?.location || {}
  const explicitPreview = String(attachment?.preview || '').trim()
  const message = {
    id: `${favoriteKey(item)}-attachment-${attachment?.dataId || index}`,
    type: attachment?.dataType || item?.type || 0,
    renderType,
    isSent: false,
    content,
    title,
    url: String(attachment?.url || attachment?.mediaUrl || '').trim(),
    preview: explicitPreview || (renderType === 'link' && thumbMd5 ? buildMediaUrl('image', item, thumbMd5) : ''),
    from: String(attachment?.sourceName || '').trim(),
    fromAvatar: String(attachment?.sourceAvatar || '').trim(),
    linkType: String(attachment?.linkType || '').trim(),
    imageMd5: String(original.imageMd5 || fullMd5 || thumbMd5).trim(),
    imageUrl: renderType === 'image'
      ? String(original.imageUrl || buildMediaUrl('image', item, fullMd5 || thumbMd5)).trim()
      : '',
    imageFallbackUrl: renderType === 'image' && fullMd5 && thumbMd5 && fullMd5 !== thumbMd5
      ? buildMediaUrl('image', item, thumbMd5)
      : '',
    emojiUrl: renderType === 'emoji'
      ? String(original.emojiUrl || buildMediaUrl('emoji', item, fullMd5 || thumbMd5)).trim()
      : '',
    videoUrl: renderType === 'video'
      ? String(original.videoUrl || buildMediaUrl('video', item, fullMd5)).trim()
      : '',
    videoThumbUrl: renderType === 'video'
      ? String(original.videoThumbUrl || buildMediaUrl('video_thumb', item, thumbMd5)).trim()
      : '',
    videoThumbMd5: String(original.videoThumbMd5 || thumbMd5).trim(),
    voiceUrl: renderType === 'voice' ? buildVoiceUrl(item) : '',
    voiceDuration: Number(attachment?.duration || 0),
    voiceRead: true,
    fileSize: Number(attachment?.fullSize || 0),
    fileMd5: fullMd5,
    sourceUsername: sourceChatUsername(item),
    locationLat: location?.latitude || '',
    locationLng: location?.longitude || '',
    locationPoiname: location?.poiname || attachment?.title || '',
    locationLabel: location?.label || location?.address || attachment?.description || '',
  }
  return message
}

const favoriteMessagesCache = new WeakMap()

const favoriteMessages = (item) => {
  const accountKey = String(selectedAccount.value || '').trim()
  if (item && typeof item === 'object') {
    const cached = favoriteMessagesCache.get(item)
    if (cached && cached.account === accountKey) return cached.messages
  }
  let messages
  if (Number(item?.type) === 14) {
    const original = item?.originalMessage && typeof item.originalMessage === 'object' ? item.originalMessage : {}
    messages = [{
      ...original,
      id: `${favoriteKey(item)}-chat-history`,
      type: 49,
      renderType: 'chatHistory',
      isSent: false,
      title: String(original.title || item.title || '聊天记录'),
      content: String(original.content || item.summary || '聊天记录'),
      _favoriteItem: item,
    }]
  } else {
    messages = (item.textBlocks || []).map((text, index) => ({
      id: `${favoriteKey(item)}-text-${index}`,
      type: 1,
      renderType: 'text',
      isSent: false,
      content: String(text || ''),
    }))
    for (const [index, attachment] of (item.attachments || []).entries()) {
      messages.push(attachmentMessage(item, attachment, index))
    }
    if (!messages.length) {
      messages.push({
        id: `${favoriteKey(item)}-fallback`,
        type: item?.type || 0,
        renderType: 'text',
        isSent: false,
        content: String(item?.summary || item?.title || item?.typeLabel || '收藏内容'),
      })
    }
  }
  if (item && typeof item === 'object') {
    favoriteMessagesCache.set(item, { account: accountKey, messages })
  }
  return messages
}

const formatFileSize = (value) => {
  const bytes = Number(value || 0)
  if (!Number.isFinite(bytes) || bytes <= 0) return ''
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(bytes >= 10240 ? 0 : 1)} KB`
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(1)} MB`
  return `${(bytes / 1024 / 1024 / 1024).toFixed(1)} GB`
}

const getVoiceDurationInSeconds = (duration) => {
  const value = Number(duration || 0)
  if (!Number.isFinite(value) || value <= 0) return 0
  return Math.max(1, Math.round(value > 1000 ? value / 1000 : value))
}

const getVoiceWidth = (duration) => `${Math.min(230, 86 + getVoiceDurationInSeconds(duration) * 3)}px`

const setVoiceRef = (id, element) => {
  if (element) voiceRefs.set(String(id), element)
  else voiceRefs.delete(String(id))
}

const playVoice = async (message) => {
  const id = String(message?.id || '')
  const audio = voiceRefs.get(id)
  if (!audio) return
  for (const [otherId, otherAudio] of voiceRefs.entries()) {
    if (otherId !== id && !otherAudio.paused) otherAudio.pause()
  }
  if (!audio.paused) {
    audio.pause()
    playingVoiceId.value = ''
    return
  }
  audio.onended = () => { playingVoiceId.value = '' }
  audio.onerror = () => { playingVoiceId.value = '' }
  try {
    await audio.play()
    playingVoiceId.value = id
  } catch {
    playingVoiceId.value = ''
  }
}

const openImagePreview = (url) => {
  if (!url) return
  Object.assign(preview, { kind: 'image', url, poster: '' })
}

const openVideoPreview = (url, poster = '') => {
  if (!url) return
  Object.assign(preview, { kind: 'video', url, poster })
}

const onFileClick = async (message) => {
  if (!message?.fileMd5) return
  try {
    await api.openChatMediaFolder({
      account: selectedAccount.value,
      username: message?.sourceUsername || '',
      kind: 'file',
      md5: message.fileMd5,
    })
  } catch {
    // The file card remains useful even when the original attachment is not cached locally.
  }
}

const historyState = useChatHistoryWindows({
  api,
  apiBase,
  selectedAccount,
  selectedContact: historySelectedContact,
  openImagePreview,
  openVideoPreview,
  buildVoiceUrl: (record, fallbackUrl) => {
    const serverId = String(record?.fromnewmsgid || '').trim()
    if (!/^\d+$/.test(serverId) || !selectedAccount.value) return fallbackUrl
    return `${apiBase}/favorites/media/voice?${new URLSearchParams({
      account: selectedAccount.value,
      server_id: serverId,
    }).toString()}`
  },
})

const hasFloatingWindows = computed(() => Array.isArray(historyState.floatingWindows?.value) && historyState.floatingWindows.value.length > 0)
let floatingDragListenersBound = false
const bindFloatingDragListeners = () => {
  if (floatingDragListenersBound || typeof document === 'undefined') return
  floatingDragListenersBound = true
  document.addEventListener('mousemove', historyState.onFloatingWindowMouseMove, { passive: true })
  document.addEventListener('mouseup', historyState.onFloatingWindowMouseUp)
  document.addEventListener('touchmove', historyState.onFloatingWindowMouseMove, { passive: true })
  document.addEventListener('touchend', historyState.onFloatingWindowMouseUp)
  document.addEventListener('touchcancel', historyState.onFloatingWindowMouseUp)
}
const unbindFloatingDragListeners = () => {
  if (!floatingDragListenersBound || typeof document === 'undefined') return
  floatingDragListenersBound = false
  document.removeEventListener('mousemove', historyState.onFloatingWindowMouseMove)
  document.removeEventListener('mouseup', historyState.onFloatingWindowMouseUp)
  document.removeEventListener('touchmove', historyState.onFloatingWindowMouseMove)
  document.removeEventListener('touchend', historyState.onFloatingWindowMouseUp)
  document.removeEventListener('touchcancel', historyState.onFloatingWindowMouseUp)
}
watch(hasFloatingWindows, (active) => {
  if (active) bindFloatingDragListeners()
  else unbindFloatingDragListeners()
})

const openFavoriteChatHistory = (message) => {
  const item = message?._favoriteItem || {}
  historySelectedContact.value = { username: sourceChatUsername(item) }
  historyState.openChatHistoryModal(message)
}

const copyTextToClipboard = async (text) => {
  try {
    await navigator.clipboard.writeText(String(text || ''))
    return true
  } catch {
    return false
  }
}

const messageState = reactive({
  privacyMode,
  selectedContact: computed(() => ({ username: '' })),
  parseTextWithEmoji,
  formatFileSize,
  openImagePreview,
  openVideoPreview,
  onFileClick,
  openMediaContextMenu: () => {},
  getVoiceWidth,
  getVoiceDurationInSeconds,
  playVoice,
  setVoiceRef,
  playingVoiceId,
  shouldShowImageLargeReload: () => false,
  shouldShowEmojiDownload: () => false,
  onEmojiDownloadClick: () => {},
  onMessageVideoThumbRenderError: (message) => {
    const candidates = Array.isArray(message?._videoThumbCandidates) ? message._videoThumbCandidates : []
    const next = Math.max(0, Number(message?._videoThumbCandidateIndex || 0)) + 1
    if (message && next < candidates.length) {
      message._videoThumbCandidateIndex = next
      message.videoThumbUrl = candidates[next]
      message._videoThumbRenderError = false
    }
  },
  openChatHistoryModal: openFavoriteChatHistory,
  getChatHistoryPreviewLines,
  highlightServerIdStr: '',
  highlightMessageId: '',
  contactProfileCardOpen: false,
  contactProfileCardMessageId: '',
  onMessageAvatarMouseEnter: () => {},
  onMessageAvatarMouseLeave: () => {},
  isMentionContactProfileCardForMessage: () => false,
  onAvatarError: () => {},
})

const historyOverlayState = {
  ...historyState,
  privacyMode,
  selectedContact: historySelectedContact,
  parseTextWithEmoji,
  formatFileSize,
  openImagePreview,
  openVideoPreview,
  onFileClick,
  openMediaContextMenu: () => {},
  getVoiceWidth,
  getVoiceDurationInSeconds,
  playVoice,
  setVoiceRef,
  playingVoiceId,
  shouldShowImageLargeReload: () => false,
  shouldShowEmojiDownload: () => false,
  onEmojiDownloadClick: () => {},
  openChatHistoryModal: openFavoriteChatHistory,
  getChatHistoryPreviewLines,
  copyTextToClipboard,
}

watch(privacyMode, (enabled) => {
  if (!enabled) return
  libraryDialog.value = null
  matterDialog.value = null
  actionNotice.value = ''
  actionError.value = ''
}, { flush: 'sync' })
</script>

<style scoped>
/* v4 glass: shared records frame/search/buttons are themed by record-pages.css (single source);
 * this page adds frosted toolbar tracks, bento favorite rows and key-glass actions. */
.records-page--favorites {
  --fav-hairline: color-mix(in srgb, var(--txt-3) 18%, transparent);
  --fav-danger: #b42318;
  --fav-danger-bg: #fdecec;
  --fav-danger-border: #f3b4b4;
  padding: 10px;
  color: var(--txt-1);
}
html[data-theme='dark'] .records-page--favorites {
  --fav-danger: #ffb4b4;
  --fav-danger-bg: rgba(250, 81, 81, 0.16);
  --fav-danger-border: rgba(250, 81, 81, 0.42);
}
.records-page--favorites :is(button, a, input, select, [tabindex]):focus-visible {
  outline: 2px solid var(--accent) !important;
  outline-offset: 2px !important;
}

/* Keep sheen/grain pseudo layers under button text. */
.key-glass {
  isolation: isolate;
}
.key-glass::before,
.key-glass::after {
  z-index: -1;
}

.favorites-chat { background: transparent; }

.favorites-toolbar {
  position: sticky;
  z-index: 3;
  top: 0;
  display: flex;
  min-height: 56px;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  padding: 9px 18px;
  border-bottom: 1px solid var(--fav-hairline);
  background: var(--modal-bg, color-mix(in srgb, var(--chat-bg) 94%, transparent));
}

.favorites-types { display: flex; min-width: 0; gap: 3px; padding: 3px; border-radius: 999px; overflow-x: auto; scrollbar-width: none; }
.favorites-types::-webkit-scrollbar { display: none; }
.favorites-types button:not(.is-active) {
  border: 0;
  background: transparent;
}
.favorites-types button {
  display: flex;
  min-height: 30px;
  flex: 0 0 auto;
  align-items: center;
  gap: 6px;
  padding: 0 12px;
  border-radius: 999px;
  color: var(--txt-3);
  cursor: pointer;
  font-size: 13px;
}
.favorites-types button:not(.is-active):hover { color: var(--txt-1); background: color-mix(in srgb, var(--bento-bg) 60%, transparent); }
.favorites-types button.is-active { color: var(--accent); font-weight: 600; }
.favorites-types button:disabled { cursor: not-allowed; opacity: 0.55; }
.favorites-types__count { min-width: 18px; color: inherit; font-size: 11px; font-variant-numeric: tabular-nums; opacity: 0.78; }

.favorites-tag-filter {
  position: relative;
  display: flex;
  width: 156px;
  height: 36px;
  flex: 0 0 auto;
  align-items: center;
  gap: 7px;
  padding: 0 12px;
  border-radius: 999px;
  color: var(--txt-3);
}
.favorites-tag-filter > i { flex: 0 0 auto; font-size: 11px; }
.favorites-tag-filter > i:last-child { pointer-events: none; }
.favorites-tag-filter select { min-width: 0; flex: 1; border: 0; outline: 0; color: var(--txt-1); background: transparent; appearance: none; font-size: 12px; }
.favorites-tag-filter.is-disabled { opacity: 0.55; }

.favorites-message-list { display: flex; flex-direction: column; gap: 12px; padding: 18px 20px 12px; }
/* 列表卡片内操作按钮无需逐项实时 backdrop-filter，避免 180+ 合成层卡顿 */
.favorites-message-list .key-glass {
  -webkit-backdrop-filter: none;
  backdrop-filter: none;
}
.favorite-banner { margin: 12px 20px 0; padding: 9px 14px; border-radius: 12px; font-size: 12px; font-weight: 500; line-height: 1.5; }
/* Semantic banners stay high-contrast in both themes. */
.favorite-banner--error { border: 1px solid var(--fav-danger-border); background: var(--fav-danger-bg); color: var(--fav-danger); }
.favorite-banner--notice { border: 1px solid color-mix(in srgb, var(--accent) 38%, transparent); background: color-mix(in srgb, var(--accent) 12%, var(--bento-bg)); color: var(--accent); }
.favorite-message-row { display: grid; grid-template-columns: 42px minmax(0, 1fr); align-items: start; gap: 12px; padding: 14px 16px; border-radius: 16px; transition: box-shadow 150ms ease, border-color 150ms ease; content-visibility: auto; contain-intrinsic-size: auto 150px; }
.favorite-message-row.is-returned { border-color: var(--accent); background: color-mix(in srgb, var(--accent) 9%, var(--bento-bg)); box-shadow: 0 0 0 1px var(--accent), 0 8px 22px color-mix(in srgb, var(--accent) 16%, transparent); }
.favorite-message-row[data-search-original] { padding: 16px; overflow-wrap: anywhere; }
.favorite-anchor-hint { margin: 8px 0 0; color: var(--txt-3); font-size: 11px; line-height: 1.45; }
.favorite-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-top: 10px; }
.favorite-action-btn {
  padding: 4px 12px;
  border-radius: 999px;
  color: var(--txt-1);
  font-size: 12px;
  line-height: 1.5;
  cursor: pointer;
}
.favorite-action-btn--primary { color: var(--accent); font-weight: 600; }
.favorite-action-btn--muted { color: var(--txt-3); }
.favorite-action-btn:disabled { opacity: 0.5; cursor: not-allowed; transform: none; }
.favorite-avatar {
  display: grid;
  width: 40px;
  height: 40px;
  place-items: center;
  overflow: hidden;
  border: 0;
  border-radius: 12px;
  color: #fff;
  background: linear-gradient(140deg, #3c8f70, #1f5a45);
  box-shadow: 0 4px 10px rgba(16, 72, 54, 0.18);
  cursor: pointer;
  font-size: 14px;
  font-weight: 600;
}
.favorite-avatar:disabled { cursor: default; }
.favorite-avatar img { width: 100%; height: 100%; object-fit: cover; }
.favorite-message-body { min-width: 0; }
.favorite-message-head { display: flex; max-width: 620px; align-items: baseline; justify-content: space-between; gap: 14px; margin-bottom: 6px; }
.favorite-sender-line { display: flex; min-width: 0; align-items: baseline; gap: 8px; }
.favorite-sender-line strong { overflow: hidden; color: var(--txt-1); font-size: 12px; font-weight: 600; text-overflow: ellipsis; white-space: nowrap; }
.favorite-sender-line span { overflow: hidden; color: var(--txt-3); font-size: 10px; text-overflow: ellipsis; white-space: nowrap; }
.favorite-message-head time { flex: 0 0 auto; color: var(--txt-3); font-size: 10px; font-variant-numeric: tabular-nums; }
.favorite-content-stack { display: flex; max-width: 100%; align-items: flex-start; flex-direction: column; gap: 7px; }
.favorite-preview { position: fixed; z-index: 12500; inset: 0; display: grid; place-items: center; padding: 50px; background: rgba(0, 0, 0, 0.82); }
.favorite-preview img,
.favorite-preview video { display: block; max-width: min(1100px, 94vw); max-height: 90vh; object-fit: contain; }
.favorite-preview__close { position: absolute; top: 18px; right: 18px; display: grid; width: 38px; height: 38px; place-items: center; border: 0; border-radius: 50%; color: #fff; background: rgba(255, 255, 255, 0.14); cursor: pointer; }

@media (max-width: 760px) {
  .records-masthead__actions { display: grid; width: 100%; grid-template-columns: minmax(0, 1fr) 36px 36px; }
  .records-masthead__actions .records-search { width: auto; min-width: 0; }
  .favorites-toolbar { align-items: stretch; flex-direction: column; gap: 6px; padding: 7px 11px; }
  .favorites-tag-filter { width: 100%; }
  .favorites-message-list { padding: 14px 11px 8px; }
  .favorite-message-row { grid-template-columns: 36px minmax(0, 1fr); gap: 9px; }
  .favorite-avatar { width: 34px; height: 34px; }
  .favorite-message-head { align-items: flex-start; flex-direction: column; gap: 1px; }
  .favorite-message-head time { margin-left: 0; }
  .favorite-preview { padding: 42px 10px 10px; }
}
</style>
