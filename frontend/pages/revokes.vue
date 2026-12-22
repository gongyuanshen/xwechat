<template>
  <div class="revokes-page theme-scope h-screen flex overflow-hidden" style="background-color: var(--app-shell-bg)">
    <div class="flex-1 min-h-0 overflow-auto p-4">
      <div class="mx-auto flex h-full min-h-0 max-w-7xl flex-col gap-4">
        <header class="rounded-lg border border-[#e5e7eb] bg-white px-5 py-4">
          <div class="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
            <div>
              <h1 class="text-[26px] font-semibold tracking-[-0.03em] text-[#111827]">撤回 / 可撤回缓存</h1>
            </div>
            <div class="relative w-full lg:w-[360px]">
              <svg class="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#9ca3af]" fill="none" stroke="currentColor" viewBox="0 0 16 16" aria-hidden="true">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M7.333 12.667A5.333 5.333 0 1 0 7.333 2a5.333 5.333 0 0 0 0 10.667ZM14 14l-2.9-2.9" />
              </svg>
              <input
                v-model="keyword"
                type="text"
                aria-label="搜索撤回记录"
                :disabled="isSuspended"
                class="w-full rounded-md border border-[#e5e7eb] bg-white py-2 pl-9 pr-3 text-[13px] text-[#111827] outline-none transition placeholder:text-[#9ca3af] focus:border-[#07C160] focus:ring-2 focus:ring-[#07C160]/15 disabled:opacity-60"
                placeholder="搜索会话、消息 ID、撤回内容"
              />
            </div>
          </div>
        </header>

        <section class="grid gap-3 md:grid-cols-4">
          <div v-for="card in statCards" :key="card.label" class="rounded-lg border border-[#e5e7eb] bg-white px-4 py-3">
            <div class="text-[12px] text-[#6b7280]">{{ card.label }}</div>
            <div class="mt-1 text-[24px] font-semibold tabular-nums text-[#111827]">{{ card.value }}</div>
          </div>
        </section>

        <section class="min-h-0 flex flex-1 flex-col rounded-lg border border-[#e5e7eb] bg-white">
          <div class="flex items-center justify-between border-b border-[#e5e7eb] px-4 py-3">
            <div class="text-[14px] font-medium text-[#111827]">撤回索引与候选缓存</div>
            <button
              type="button"
              class="text-[12px] text-[#07C160] hover:text-[#04994c] disabled:opacity-60"
              :disabled="loading || isSuspended"
              @click="loadItems({ force: true })"
            >
              {{ loading ? '刷新中…' : '刷新' }}
            </button>
          </div>

          <div ref="scrollEl" data-search-scroll class="min-h-0 flex-1 overflow-auto p-4">
            <p
              v-if="actionError"
              role="alert"
              class="mb-3 rounded-md border border-red-200 bg-red-50 px-3 py-2 text-[12px] text-red-700"
              :class="{ 'privacy-blur': privacyMode }"
            >
              {{ actionError }}
            </p>
            <p
              v-else-if="actionNotice"
              role="status"
              class="mb-3 rounded-md border border-emerald-200 bg-emerald-50 px-3 py-2 text-[12px] text-emerald-800"
              :class="{ 'privacy-blur': privacyMode }"
            >
              {{ actionNotice }}
            </p>

            <div v-if="isSuspended" role="status" class="rounded-md border border-[#e5e7eb] bg-[#f9fafb] px-4 py-6 text-[13px] text-[#6b7280]">
              资料已锁定，解锁后可继续查看撤回记录。
            </div>
            <div v-else-if="loading && !items.length" role="status" class="rounded-md border border-[#e5e7eb] bg-[#f9fafb] px-4 py-6 text-[13px] text-[#6b7280]">
              正在加载撤回记录…
            </div>
            <ErrorNotice v-else-if="error" :message="error" />
            <div v-else-if="!items.length" class="rounded-md border border-[#e5e7eb] bg-[#f9fafb] px-4 py-6 text-[13px] text-[#6b7280]">
              暂无撤回/可撤回缓存
            </div>
            <div v-else class="space-y-2">
              <div class="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-[12px] leading-relaxed text-amber-900">
                当前列表中「可批量撤回缓存」只是微信为本机发送消息保留的撤回候选索引；只有「已撤回」才表示实际发生过撤回。仅存在于防撤回归档（anti_revoke.db）中的记录已不在微信消息分片内，不支持按原消息锚点直达或直接存为可溯源事项/资料夹。
              </div>
              <article
                v-for="row in displayRows"
                :key="row.key"
                :data-search-key="row.key"
                class="revoke-list-row rounded-lg border px-4 py-3 transition"
                :class="[
                  returnedKey === row.key
                    ? 'border-[#07C160] bg-[#f0fdf4]'
                    : 'border-[#eef2f7] bg-white hover:border-[#bbf7d0] hover:bg-[#fcfffd]',
                  row.canLocate || row.antiRevokeOnly ? 'cursor-pointer' : '',
                ]"
                :title="row.tooltip"
                @click="onRowClick(row.item, $event.currentTarget)"
              >
                <div class="flex items-start gap-3">
                  <div class="h-11 w-11 shrink-0 overflow-hidden rounded-md bg-[#e5e7eb]" :class="{ 'privacy-blur': privacyMode }">
                    <img
                      v-if="row.avatarUrl && !avatarBroken[row.avatarKey]"
                      :src="row.avatarUrl"
                      :alt="row.title"
                      class="h-full w-full object-cover"
                      loading="lazy"
                      decoding="async"
                      referrerpolicy="no-referrer"
                      @error="markAvatarBrokenKey(row.avatarKey)"
                    />
                    <div v-else class="flex h-full w-full items-center justify-center bg-[#07C160] text-xs font-bold text-white">
                      {{ row.avatarFallback }}
                    </div>
                  </div>
                  <div class="min-w-0 flex-1">
                    <div class="flex items-start justify-between gap-3">
                      <div class="min-w-0 flex-1" :class="{ 'privacy-blur': privacyMode }">
                        <div class="truncate text-[14px] font-semibold text-[#111827]" :title="row.rawTitle">{{ row.title }}</div>
                        <div class="mt-1 truncate text-[12px] text-[#6b7280]">{{ row.subtitle }}</div>
                      </div>
                      <div class="flex shrink-0 items-center gap-1.5">
                        <span
                          v-if="row.antiRevokeOnly"
                          class="rounded-full bg-sky-50 px-2 py-0.5 text-[11px] font-medium text-sky-700"
                        >
                          仅防撤回归档
                        </span>
                        <span
                          class="rounded-full px-2 py-0.5 text-[11px] font-medium"
                          :class="row.isBatch ? 'bg-amber-50 text-amber-700' : 'bg-[#f0fdf4] text-[#047857]'"
                        >
                          {{ row.typeLabel }}
                        </span>
                      </div>
                    </div>

                    <div v-if="row.isBatch" class="mt-3 grid gap-2 text-[11px] text-[#6b7280] sm:grid-cols-4">
                      <div class="rounded-md bg-[#f9fafb] px-2 py-1.5">消息时间：{{ row.item.msgCreateTimeText || '—' }}</div>
                      <div class="rounded-md bg-[#f9fafb] px-2 py-1.5" :class="{ 'privacy-blur': privacyMode }">原消息：{{ row.recalledText || '未在消息库中找到' }}</div>
                      <div class="rounded-md bg-[#f9fafb] px-2 py-1.5" :class="{ 'privacy-blur': privacyMode }">batch_id：{{ row.item.batchId }}</div>
                      <div class="rounded-md bg-[#f9fafb] px-2 py-1.5" :class="{ 'privacy-blur': privacyMode }">msg_local：{{ row.item.msgLocalId }}</div>
                    </div>
                    <div v-else class="mt-3 grid gap-2 text-[11px] text-[#6b7280] sm:grid-cols-4">
                      <div class="rounded-md bg-[#f9fafb] px-2 py-1.5">撤回时间：{{ row.item.revokeTimeText || '—' }}</div>
                      <div class="rounded-md bg-[#f9fafb] px-2 py-1.5" :class="{ 'privacy-blur': privacyMode }">原消息：{{ row.recalledText || '未在消息库中找到' }}</div>
                      <div class="rounded-md bg-[#f9fafb] px-2 py-1.5">message_type：{{ row.item.messageType }}</div>
                      <div class="rounded-md bg-[#f9fafb] px-2 py-1.5 tabular-nums" :class="{ 'privacy-blur': privacyMode }">svr_id：{{ row.svrIdDisplay }}</div>
                    </div>

                    <p
                      v-if="row.hasArchivedSummary"
                      class="mt-2 rounded-md bg-sky-50 px-2.5 py-1.5 text-[11px] text-sky-900"
                      :class="{ 'privacy-blur': privacyMode }"
                    >
                      防撤回保留原文：{{ row.item.archivedSummary }}
                    </p>
                    <p
                      v-if="row.item.anchorReason && !row.canLocate"
                      class="mt-2 text-[11px] text-[#6b7280]"
                    >
                      {{ row.item.anchorReason }}
                    </p>

                    <div class="mt-3 flex flex-wrap items-center gap-2 border-t border-[#f3f4f6] pt-2.5" @click.stop>
                      <button
                        v-if="row.canLocate"
                        type="button"
                        data-search-open
                        class="rounded-md border border-[#07C160]/50 bg-white px-2.5 py-1 text-[12px] font-medium text-[#047857] transition hover:bg-[#f0fdf4]"
                        title="直达聊天中的原消息气泡"
                        @click.stop="locateRecord(row.item, $event.currentTarget.closest('article'))"
                      >
                        查看原消息
                      </button>
                      <button
                        v-else-if="row.antiRevokeOnly"
                        type="button"
                        data-search-open
                        class="rounded-md border border-sky-300 bg-white px-2.5 py-1 text-[12px] font-medium text-sky-700 transition hover:bg-sky-50 disabled:opacity-50"
                        :disabled="!row.chatUser || isSuspended"
                        title="该记录仅存于防撤回归档，无消息库分片锚点；打开对应会话查看"
                        @click.stop="openAntiRevokeSession(row.item, $event.currentTarget.closest('article'))"
                      >
                        打开会话
                      </button>
                      <button
                        v-else
                        type="button"
                        data-search-open
                        disabled
                        class="cursor-not-allowed rounded-md border border-[#e5e7eb] bg-[#f9fafb] px-2.5 py-1 text-[12px] text-[#9ca3af]"
                        :title="row.item.anchorReason || '当前快照中未找到唯一原消息锚点'"
                      >
                        无原消息锚点
                      </button>

                      <button
                        type="button"
                        data-action="save-matter"
                        class="rounded-md border border-[#e5e7eb] bg-white px-2.5 py-1 text-[12px] text-[#374151] transition hover:border-[#07C160] hover:text-[#047857] disabled:cursor-not-allowed disabled:opacity-50"
                        :disabled="!row.canSave"
                        :title="row.canSave ? '将该撤回记录的原消息存为事项' : (row.item.anchorReason || '缺少可溯源原消息锚点')"
                        @click.stop="openMatterSave(row.item)"
                      >
                        存为事项
                      </button>
                      <button
                        type="button"
                        data-action="save-library"
                        class="rounded-md border border-[#e5e7eb] bg-white px-2.5 py-1 text-[12px] text-[#374151] transition hover:border-[#07C160] hover:text-[#047857] disabled:cursor-not-allowed disabled:opacity-50"
                        :disabled="!row.canSave"
                        :title="row.canSave ? '将该撤回记录的原消息归入本地资料夹' : (row.item.anchorReason || '缺少可溯源原消息锚点')"
                        @click.stop="openLibrarySave(row.item)"
                      >
                        存入资料夹
                      </button>
                    </div>
                  </div>
                </div>
              </article>
            </div>

            <button
              v-if="hasMore && !isSuspended"
              type="button"
              class="mt-4 w-full rounded-md border border-[#e5e7eb] bg-white px-3 py-2 text-[13px] font-medium text-[#4b5563] transition hover:border-[#bbf7d0] hover:bg-[#f0fdf4] hover:text-[#047857] disabled:opacity-60"
              :disabled="loading"
              @click="loadItems({ append: true })"
            >
              {{ loading ? '加载中…' : `加载更多（${items.length} / ${total}）` }}
            </button>
          </div>
        </section>
      </div>
    </div>

    <MatterSaveDialog
      v-if="matterDialog && !isSuspended"
      :account="matterDialog.account"
      :source="matterDialog.source"
      :title="matterDialog.title"
      @close="matterDialog = null"
      @saved="onMatterSaved"
    />
    <LibrarySaveDialog
      v-if="libraryDialog && !isSuspended"
      :open="true"
      :account="libraryDialog.account"
      :item="libraryDialog.item"
      @close="libraryDialog = null"
      @saved="onLibrarySaved"
    />
  </div>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { useChatAccountsStore } from '~/stores/chatAccounts'
import { useApplicationAccountsStore } from '~/stores/applicationAccounts'
import { usePrivacyStore } from '~/stores/privacy'
import { useAccountRecordList } from '~/composables/useAccountRecordList'
import { useApi } from '~/composables/useApi'
import { useDesktopSuspended } from '~/composables/useDesktopSuspended'
import { useSearchVisit } from '~/composables/useSearchVisit'
import ErrorNotice from '~/components/ErrorNotice.vue'
import { defineNamedAsyncComponent } from '~/utils/asyncComponent'

const MatterSaveDialog = defineNamedAsyncComponent('MatterSaveDialog', () => import('~/components/chat/MatterSaveDialog.vue'))
const LibrarySaveDialog = defineNamedAsyncComponent('LibrarySaveDialog', () => import('~/components/library/LibrarySaveDialog.vue'))

if (typeof useHead === 'function') useHead({ title: '撤回 / 可撤回缓存 - xwechat' })

const api = useApi()
const chatAccounts = useChatAccountsStore()
const { selectedAccount } = storeToRefs(chatAccounts)
const applicationAccounts = useApplicationAccountsStore()
const privacyStore = usePrivacyStore()
const { privacyMode } = storeToRefs(privacyStore)
const desktopSuspended = useDesktopSuspended()
const { visit, clear: clearVisit, open: openVisit, suspended: visitSuspended } = useSearchVisit()

const isSuspended = computed(() => Boolean(desktopSuspended.value || visitSuspended.value))
const revision = computed(() => Number(applicationAccounts.revisions?.[selectedAccount.value] || 0))

const actualTotal = ref(0)
const candidateTotal = ref(0)
const matterDialog = ref(null)
const libraryDialog = ref(null)
const avatarBroken = reactive({})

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
  loadItems,
} = useAccountRecordList({
  api,
  chatAccounts,
  selectedAccount,
  privacyStore,
  isSuspended,
  revision,
  pageSize: 80,
  fetchPage: ({ account, q, limit, offset, signal }) => api.listRevokeRecords({
    account,
    q,
    limit,
    offset,
    signal,
  }),
  applyResponse: (resp) => {
    actualTotal.value = Number(resp?.actualTotal || 0)
    candidateTotal.value = Number(resp?.candidateTotal || 0)
  },
  onResetItems: () => {
    actualTotal.value = 0
    candidateTotal.value = 0
    for (const key of Object.keys(avatarBroken)) delete avatarBroken[key]
  },
  onClearPageState: () => {
    matterDialog.value = null
    libraryDialog.value = null
  },
  snapshotChangeMessage: '聊天快照已变化，请刷新撤回记录。',
  loadErrorMessage: '加载撤回记录失败',
  searchVisit: {
    visit,
    clear: clearVisit,
    view: 'revokes',
    applyRestoredPage: (page) => {
      actualTotal.value = Number(page?.actualTotal || 0)
      candidateTotal.value = Number(page?.candidateTotal || 0)
    },
    restoreErrorMessage: '恢复撤回记录位置失败，请刷新重试。',
  },
})

const kindCounts = computed(() => {
  let batch = 0
  let single = 0
  for (const item of items.value) {
    if (item?.kind === 'batch') batch += 1
    else if (item?.kind === 'single') single += 1
  }
  return { batch, single }
})
const statCards = computed(() => [
  { label: '匹配总数', value: total.value },
  { label: '已撤回', value: actualTotal.value || kindCounts.value.single },
  { label: '可撤回缓存', value: candidateTotal.value || kindCounts.value.batch },
  { label: '当前加载', value: items.value.length },
])

const svrIdText = (value) => {
  const text = String(value ?? '').trim()
  return text && text !== '0' ? text : ''
}

const isCanonicalAnchor = (anchor) => (
  typeof anchor === 'string'
  && /^[^:]+:[^:]+:[1-9][0-9]*$/.test(anchor)
  && !anchor.startsWith('anti_revoke:')
)

const recordAnchor = (item) => {
  const raw = String(item?.anchorId || item?.message?.anchorId || '').trim()
  return isCanonicalAnchor(raw) ? raw : ''
}

const recordKey = (item) => item?.kind === 'batch'
  ? `batch-${String(item?.localId ?? 0)}-${String(item?.msgUniqueId || item?.msgLocalId || '')}`
  : `single-${svrIdText(item?.svrId) || '0'}-${String(item?.revokeTime ?? 0)}`

const recordContact = (item) => {
  return item?.sessionContact && typeof item.sessionContact === 'object' ? item.sessionContact : null
}

const looksLikeRawId = (value) => {
  const text = String(value || '').trim()
  return !!(text.startsWith('wxid_') || text.endsWith('@chatroom') || /^\d{5,}@chatroom$/i.test(text))
}

const identityDisplayName = (contact, fallback = '未知会话') => {
  const c = contact && typeof contact === 'object' ? contact : {}
  const rawUsername = String(c.username || '').trim()
  for (const value of [c.displayName, c.name, c.nickname, c.remark]) {
    const text = String(value || '').trim()
    if (text && text !== rawUsername && !looksLikeRawId(text)) return text
  }
  const fb = String(fallback || '').trim()
  if (fb && !looksLikeRawId(fb)) return fb
  return c.isGroup ? '未知群聊' : '未知会话'
}

const identityAvatar = (contact) => String(contact?.avatar || contact?.avatarUrl || '').trim()

const avatarBrokenKey = (contact, fallback = '') => {
  return `${selectedAccount.value || ''}::${contact?.username || fallback || ''}`
}

const markAvatarBrokenKey = (key) => {
  if (key) avatarBroken[key] = true
}

const identityFallback = (name, isGroup = false) => {
  if (isGroup) return '群'
  const text = String(name || '').trim()
  return text ? text.charAt(0) : '撤'
}

const chatUsername = (item) => String(item?.sessionName || item?.toUserName || '').trim()

const isAntiRevokeOnly = (item) => item?.anchorStatus === 'anti_revoke_only' || item?.anchorSource === 'anti_revoke'

const canLocateAnchor = (item) => Boolean(
  !isSuspended.value
  && selectedAccount.value
  && chatUsername(item)
  && item?.anchorStatus === 'available'
  && recordAnchor(item)
)

const canSaveSource = (item) => Boolean(canLocateAnchor(item) && item?.canSaveSource !== false && !isAntiRevokeOnly(item))

const recalledMessageText = (item) => {
  return String(item?.messageSummary || item?.message?.content || '').trim()
}

const recordTitle = (item) => item?.kind === 'batch'
  ? identityDisplayName(recordContact(item), item.sessionName || '未知会话')
  : identityDisplayName(recordContact(item), item.toUserName || '未知会话')

const recordRawTitle = (item) => {
  const raw = item?.kind === 'batch' ? item.sessionName : item?.toUserName
  return raw ? `${recordTitle(item)} · ${raw}` : recordTitle(item)
}

const recordSubtitle = (item) => item?.kind === 'batch'
  ? (recalledMessageText(item) ? `可撤回候选：${recalledMessageText(item)}` : `可撤回候选 · msg_local：${item.msgLocalId || '—'}`)
  : (recalledMessageText(item) ? `已撤回：${recalledMessageText(item)}` : (item.content || '无撤回内容摘要'))

const rowTooltip = (item) => {
  if (canLocateAnchor(item)) return `定位 ${recordTitle(item)} 的原消息`
  if (isAntiRevokeOnly(item)) return '原消息仅存于防撤回归档；点击打开对应会话'
  return item?.anchorReason || '当前快照中未找到唯一原消息锚点'
}

const buildSaveTitle = (item) => {
  const prefix = item?.kind === 'batch' ? '可撤回候选' : '撤回证据'
  const summary = recalledMessageText(item) || recordTitle(item)
  return `${prefix} · ${summary}`.slice(0, 200)
}

const displayRows = computed(() => {
  const suspended = isSuspended.value
  const account = selectedAccount.value || ''
  const accountPrefix = `${account}::`
  return items.value.map((item) => {
    const isBatch = item?.kind === 'batch'
    const key = recordKey(item)
    const contact = recordContact(item)
    const title = isBatch
      ? identityDisplayName(contact, item.sessionName || '未知会话')
      : identityDisplayName(contact, item.toUserName || '未知会话')
    const rawTarget = isBatch ? item.sessionName : item?.toUserName
    const rawTitle = rawTarget ? `${title} · ${rawTarget}` : title
    const recalledText = recalledMessageText(item)
    const subtitle = isBatch
      ? (recalledText ? `可撤回候选：${recalledText}` : `可撤回候选 · msg_local：${item.msgLocalId || '—'}`)
      : (recalledText ? `已撤回：${recalledText}` : (item.content || '无撤回内容摘要'))
    const chatUser = chatUsername(item)
    const antiRevokeOnly = isAntiRevokeOnly(item)
    const canLocate = Boolean(!suspended && account && chatUser && item?.anchorStatus === 'available' && recordAnchor(item))
    const canSave = Boolean(canLocate && item?.canSaveSource !== false && !antiRevokeOnly)
    const tooltip = canLocate
      ? `定位 ${title} 的原消息`
      : antiRevokeOnly
        ? '原消息仅存于防撤回归档；点击打开对应会话'
        : (item?.anchorReason || '当前快照中未找到唯一原消息锚点')
    return {
      item,
      key,
      isBatch,
      title,
      rawTitle,
      subtitle,
      avatarUrl: identityAvatar(contact),
      avatarKey: `${accountPrefix}${contact?.username || key}`,
      avatarFallback: identityFallback(title, contact?.isGroup),
      chatUser,
      antiRevokeOnly,
      canLocate,
      canSave,
      tooltip,
      typeLabel: item.recordTypeLabel || (isBatch ? '可批量撤回缓存' : '已撤回'),
      recalledText,
      svrIdDisplay: svrIdText(item.svrId) || '0',
      hasArchivedSummary: Boolean(item.archivedSummary && item.archivedSummary !== recalledText),
    }
  })
})

const snapshotPageData = (generation) => ({
  filters: {
    keyword: keyword.value,
  },
  page: {
    items: items.value,
    total: total.value,
    actualTotal: actualTotal.value,
    candidateTotal: candidateTotal.value,
    hasMore: hasMore.value,
    snapshotGeneration: generation,
  },
})

const locateRecord = async (item, rowEl) => {
  actionError.value = ''
  actionNotice.value = ''
  if (isSuspended.value) {
    actionError.value = '资料已锁定，解锁后再定位原消息。'
    return
  }
  const account = selectedAccount.value
  const username = chatUsername(item)
  const anchor = recordAnchor(item)
  if (!account || !username || !anchor || item?.anchorStatus !== 'available') {
    actionError.value = item?.anchorReason || '当前快照中未找到该记录的唯一原消息锚点，无法定位原消息。'
    return
  }
  const generation = snapshotGeneration.value || 'legacy'
  try {
    await openVisit({
      props: { account, revision: revision.value, embedded: false },
      view: 'revokes',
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

const openAntiRevokeSession = async (item, rowEl) => {
  actionError.value = ''
  actionNotice.value = ''
  if (isSuspended.value) {
    actionError.value = '资料已锁定，解锁后再打开会话。'
    return
  }
  const account = selectedAccount.value
  const username = chatUsername(item)
  if (!account || !username) {
    actionError.value = '该记录缺少所属会话，无法打开会话。'
    return
  }
  const generation = snapshotGeneration.value || 'legacy'
  try {
    // Anti-revoke-only records have no message-shard anchor; open the session directly
    // without setting ai-navigation-target so /api/chat/messages/around is not called with an invalid anchor.
    await openVisit({
      props: { account, revision: revision.value, embedded: false },
      view: 'revokes',
      path: `/chat/${encodeURIComponent(username)}`,
      row: rowEl || null,
      data: snapshotPageData(generation),
      target: {
        account,
        username,
        snapshotGeneration: generation,
      },
    })
  } catch (cause) {
    if (account === selectedAccount.value && !isSuspended.value) {
      actionError.value = cause?.message || '打开会话失败，请重试。'
    }
  }
}

const onRowClick = (item, rowEl) => {
  if (canLocateAnchor(item)) {
    void locateRecord(item, rowEl)
    return
  }
  if (isAntiRevokeOnly(item)) {
    void openAntiRevokeSession(item, rowEl)
    return
  }
  if (item?.anchorReason) {
    actionNotice.value = ''
    actionError.value = item.anchorReason
  }
}

const openMatterSave = (item) => {
  actionError.value = ''
  actionNotice.value = ''
  if (!canSaveSource(item)) {
    actionError.value = item?.anchorReason || '当前记录缺少可溯源的原消息锚点，无法存为事项。'
    return
  }
  matterDialog.value = {
    account: selectedAccount.value,
    source: { username: chatUsername(item), anchor: recordAnchor(item) },
    title: buildSaveTitle(item),
  }
}

const openLibrarySave = (item) => {
  actionError.value = ''
  actionNotice.value = ''
  if (!canSaveSource(item)) {
    actionError.value = item?.anchorReason || '当前记录缺少可溯源的原消息锚点，无法存入资料夹。'
    return
  }
  libraryDialog.value = {
    account: selectedAccount.value,
    item: {
      kind: 'message',
      source: { username: chatUsername(item), anchor: recordAnchor(item) },
      title: buildSaveTitle(item),
    },
  }
}

const onMatterSaved = () => {
  matterDialog.value = null
  actionNotice.value = '已存为事项并保留完整原消息引用。'
}

const onLibrarySaved = () => {
  libraryDialog.value = null
  actionNotice.value = '已归入本地资料夹并保留完整原消息引用。'
}

watch(privacyMode, (enabled) => {
  if (!enabled) return
  matterDialog.value = null
  libraryDialog.value = null
  actionNotice.value = ''
  actionError.value = ''
}, { flush: 'sync' })
</script>

<style scoped>
.revoke-list-row {
  content-visibility: auto;
  contain-intrinsic-size: auto 116px;
}
.revokes-page .privacy-blur {
  transition: none;
}
</style>
