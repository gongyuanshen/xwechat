<template>
  <div class="records-page records-page--payments">
    <div class="records-page__scroll">
      <main class="records-page__frame">
        <header class="records-masthead">
          <div class="records-masthead__identity">
            <div class="records-masthead__title-group">
              <h1>转账与红包</h1>
              <span class="records-masthead__count">共<strong>{{ total }}</strong>笔记录</span>
            </div>
          </div>

          <div class="records-masthead__actions">
            <label class="records-search">
              <i class="fa-solid fa-magnifying-glass" aria-hidden="true"></i>
              <input
                v-model="keyword"
                type="search"
                aria-label="搜索转账和红包记录"
                placeholder="搜索会话、付款方或收款方"
                autocomplete="off"
                :disabled="isSuspended"
              />
              <button
                v-if="keyword"
                type="button"
                class="records-search__clear"
                title="清空搜索"
                aria-label="清空搜索"
                :disabled="isSuspended"
                @click="keyword = ''"
              >
                <i class="fa-solid fa-xmark" aria-hidden="true"></i>
              </button>
            </label>
            <button
              type="button"
              class="records-icon-button"
              title="导出转账与红包"
              aria-label="导出转账与红包"
              :disabled="isSuspended || !selectedAccount"
              @click="exportDialogOpen = true"
            >
              <i class="fa-solid fa-file-export" aria-hidden="true"></i>
            </button>
            <button
              type="button"
              class="records-icon-button"
              :title="loading ? '正在刷新' : '刷新转账记录'"
              :aria-label="loading ? '正在刷新' : '刷新转账记录'"
              :disabled="loading || isSuspended"
              @click="loadItems({ force: true })"
            >
              <i class="fa-solid fa-arrow-rotate-right" :class="{ 'fa-spin': loading }" aria-hidden="true"></i>
            </button>
          </div>
        </header>

        <section ref="scrollEl" data-search-scroll class="records-body" aria-label="转账与红包列表">
          <div class="payments-toolbar">
            <div class="payments-filter" role="group" aria-label="记录类型">
              <button
                v-for="option in kindOptions"
                :key="option.value"
                type="button"
                :class="{ 'is-active': kindFilter === option.value }"
                :aria-pressed="kindFilter === option.value"
                :disabled="isSuspended"
                @click="selectKind(option.value)"
              >
                <i :class="['fa-solid', option.icon]" aria-hidden="true"></i>
                <span>{{ option.label }}</span>
              </button>
            </div>

            <label class="payments-status-filter" :class="{ 'is-disabled': kindFilter === 'redpacket' || isSuspended }">
              <i class="fa-solid fa-filter" aria-hidden="true"></i>
              <select v-model="statusFilter" aria-label="按转账状态筛选" :disabled="kindFilter === 'redpacket' || isSuspended">
                <option v-for="option in statusOptions" :key="option.value" :value="option.value">
                  {{ option.label }}
                </option>
              </select>
              <i class="fa-solid fa-chevron-down" aria-hidden="true"></i>
            </label>

            <dl class="payments-stats">
              <div class="payments-stat">
                <dt>转账</dt>
                <dd>{{ Number(stats.transferCount || 0) }}</dd>
              </div>
              <div class="payments-stat">
                <dt>红包</dt>
                <dd>{{ Number(stats.redPacketCount || 0) }}</dd>
              </div>
              <div class="payments-stat">
                <dt>当前载入</dt>
                <dd>{{ items.length }}</dd>
              </div>
            </dl>
          </div>

          <p v-if="actionError" role="alert" class="payments-banner payments-banner--error" :class="{ 'privacy-blur': privacyMode }">
            {{ actionError }}
          </p>
          <p v-else-if="actionNotice" role="status" class="payments-banner payments-banner--status" :class="{ 'privacy-blur': privacyMode }">
            {{ actionNotice }}
          </p>

          <div v-if="isSuspended" class="records-state" role="status" aria-live="polite">
            <div class="records-state__inner">
              <span class="records-state__icon" aria-hidden="true"><i class="fa-solid fa-lock"></i></span>
              <div class="records-state__title">资料已锁定</div>
              <div class="records-state__text">解锁后可继续查看转账与红包记录</div>
            </div>
          </div>
          <div v-else-if="loading && !items.length" class="records-state records-state--loading" role="status" aria-live="polite">
            <div class="records-state__inner">
              <span class="records-state__icon" aria-hidden="true"><i class="fa-solid fa-arrow-rotate-right fa-spin"></i></span>
              <div class="records-state__title">正在加载转账记录</div>
              <div class="records-state__text">请稍候</div>
            </div>
          </div>
          <div v-else-if="error" class="records-state records-state--error">
            <div class="records-state__inner">
              <span class="records-state__icon" aria-hidden="true"><i class="fa-solid fa-triangle-exclamation"></i></span>
              <div class="records-state__title">加载失败</div>
              <ErrorNotice :message="error" compact />
            </div>
          </div>
          <div v-else-if="!items.length" class="records-state">
            <div class="records-state__inner">
              <span class="records-state__icon" aria-hidden="true"><i class="fa-solid fa-wallet"></i></span>
              <div class="records-state__title">暂无转账记录</div>
              <div class="records-state__text">当前账号下没有匹配的转账或红包数据</div>
            </div>
          </div>
          <div v-else class="ledger">
            <article
              v-for="row in displayRows"
              :key="row.key"
              :data-search-key="row.key"
              class="ledger-row"
              :class="{
                'ledger-row--disabled': !row.canLocate,
                'ledger-row--returned': returnedKey === row.key,
              }"
              :title="row.rowTitle"
              @click="locateRecord(row.item, $event.currentTarget)"
            >
              <div class="ledger-row__avatar" :class="{ 'privacy-blur': privacyMode }">
                <img
                  v-if="row.avatarUrl && !avatarBroken[row.avatarKey]"
                  :src="row.avatarUrl"
                  :alt="`${row.title}头像`"
                  loading="lazy"
                  decoding="async"
                  referrerpolicy="no-referrer"
                  @error="markAvatarBrokenKey(row.avatarKey)"
                />
                <div v-else class="ledger-row__avatar-fallback">
                  {{ row.avatarFallback }}
                </div>
              </div>

              <div class="ledger-row__content" :class="{ 'privacy-blur': privacyMode }">
                <div class="ledger-row__head">
                  <div class="ledger-row__title" :title="row.rawTitle">{{ row.title }}</div>
                  <span
                    v-if="row.isTransfer"
                    class="ledger-transfer-status"
                    :class="`ledger-transfer-status--${row.statusTone}`"
                  >
                    {{ row.statusText }}
                  </span>
                </div>
                <div v-if="row.isTransfer" class="ledger-route">
                  <span class="ledger-route__item">
                    <span class="ledger-route__label">付款人</span>{{ row.payerName }}
                  </span>
                  <i class="fa-solid fa-arrow-right-long" aria-hidden="true"></i>
                  <span class="ledger-route__item">
                    <span class="ledger-route__label">收款人</span>{{ row.receiverName }}
                  </span>
                </div>
                <div v-else class="ledger-route">
                  <span class="ledger-route__item">
                    <span class="ledger-route__label">发送</span>{{ row.senderName }}
                  </span>
                </div>
                <div class="ledger-row__meta">
                  <time :datetime="row.dateTime">
                    <i class="fa-regular fa-clock" aria-hidden="true"></i>{{ row.timeText }}
                  </time>
                  <span v-if="row.memoText">
                    <i class="fa-regular fa-note-sticky" aria-hidden="true"></i>{{ row.memoText }}
                  </span>
                  <span v-if="row.serverId" class="ledger-row__sid">
                    ID {{ row.serverId }}
                  </span>
                  <template v-if="!row.isTransfer">
                    <span>红包类型 {{ row.hbTypeText }}</span>
                    <span>领取状态 {{ row.receiveStatusText }}</span>
                  </template>
                </div>
                <p v-if="!row.canLocate && row.item.anchorReason" class="ledger-row__hint">
                  {{ row.item.anchorReason }}
                </p>
              </div>
              <div
                class="ledger-row__amount"
                :class="{
                  'ledger-row__amount--red': !row.isTransfer && row.hasAmount,
                  'ledger-row__amount--muted': !row.hasAmount,
                  'privacy-blur': privacyMode,
                }"
              >
                {{ row.amountDisplay }}
              </div>
              <span class="ledger-row__arrow" aria-hidden="true"><i class="fa-solid fa-chevron-right"></i></span>
              <div class="ledger-row__actions" @click.stop>
                <button
                  type="button"
                  data-search-open
                  class="ledger-action ledger-action--primary"
                  :disabled="!row.canLocate"
                  :title="row.canLocate ? '直达聊天中的原消息气泡' : (row.item.anchorReason || '当前快照中未找到唯一原消息')"
                  @click.stop="locateRecord(row.item, $event.currentTarget.closest('article'))"
                >
                  {{ row.canLocate ? '查看原消息' : '无原消息锚点' }}
                </button>
                <button
                  type="button"
                  data-action="save-matter"
                  class="ledger-action"
                  :disabled="!row.canSave"
                  :title="row.canSave ? '将原消息存为待办事项' : (row.item.anchorReason || '缺少可溯源原消息锚点')"
                  @click.stop="openMatterSave(row.item)"
                >
                  存为事项
                </button>
                <button
                  type="button"
                  data-action="save-library"
                  class="ledger-action"
                  :disabled="!row.canSave"
                  :title="row.canSave ? '将原消息归入本地资料夹' : (row.item.anchorReason || '缺少可溯源原消息锚点')"
                  @click.stop="openLibrarySave(row.item)"
                >
                  存入资料夹
                </button>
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
    <RecordExportDialog
      v-if="exportDialogOpen && !isSuspended"
      :open="true"
      dataset="payments"
      title="转账与红包"
      :account="selectedAccount || ''"
      :query="keyword"
      :type-options="paymentExportTypes"
      :default-types="paymentExportDefaultTypes"
      @close="exportDialogOpen = false"
    />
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

const RecordExportDialog = defineNamedAsyncComponent('RecordExportDialog', () => import('~/components/RecordExportDialog.vue'))
const MatterSaveDialog = defineNamedAsyncComponent('MatterSaveDialog', () => import('~/components/chat/MatterSaveDialog.vue'))
const LibrarySaveDialog = defineNamedAsyncComponent('LibrarySaveDialog', () => import('~/components/library/LibrarySaveDialog.vue'))

if (typeof useHead === 'function') useHead({ title: '转账与红包 - xwechat' })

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

const kindOptions = [
  { label: '全部', value: 'all', icon: 'fa-list-ul' },
  { label: '转账', value: 'transfer', icon: 'fa-arrow-right-arrow-left' },
  { label: '红包', value: 'redpacket', icon: 'fa-envelope-open-text' },
]
const statusOptions = [
  { label: '全部状态', value: 'all' },
  { label: '待收款', value: 'pending' },
  { label: '已收款', value: 'received' },
  { label: '已退还', value: 'returned' },
  { label: '已过期', value: 'expired' },
  { label: '未知状态', value: 'unknown' },
]

const kindFilter = ref('all')
const statusFilter = ref('all')
const stats = ref({})
const exportDialogOpen = ref(false)
const matterDialog = ref(null)
const libraryDialog = ref(null)
const avatarBroken = reactive({})

const paymentExportTypes = [
  { value: 'received', label: '已收款', icon: 'fa-circle-check' },
  { value: 'expired', label: '已过期', icon: 'fa-clock' },
  { value: 'returned', label: '已退还', icon: 'fa-rotate-left' },
  { value: 'redpacket', label: '红包', icon: 'fa-envelope-open-text' },
]
const paymentExportDefaultTypes = computed(() => {
  if (kindFilter.value === 'redpacket') return ['redpacket']
  if (['received', 'expired', 'returned'].includes(statusFilter.value)) return [statusFilter.value]
  return []
})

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
  canReactToFilterChange,
} = useAccountRecordList({
  api,
  chatAccounts,
  selectedAccount,
  privacyStore,
  isSuspended,
  revision,
  pageSize: 80,
  filterRefs: [kindFilter],
  fetchPage: ({ account, q, limit, offset, signal }) => api.listPaymentRecords({
    account,
    q,
    kind: kindFilter.value,
    status: statusFilter.value,
    limit,
    offset,
    signal,
  }),
  applyResponse: (resp) => {
    stats.value = resp?.stats || {}
  },
  onResetItems: () => {
    stats.value = {}
    for (const key of Object.keys(avatarBroken)) delete avatarBroken[key]
  },
  onClearPageState: () => {
    matterDialog.value = null
    libraryDialog.value = null
    exportDialogOpen.value = false
  },
  snapshotChangeMessage: '聊天快照已变化，请刷新转账与红包记录。',
  loadErrorMessage: '加载转账与红包数据失败',
  searchVisit: {
    visit,
    clear: clearVisit,
    view: 'payments',
    restoreFilters: (filters) => {
      kindFilter.value = filters?.kindFilter ?? 'all'
      statusFilter.value = filters?.statusFilter ?? 'all'
    },
    applyRestoredPage: (page) => {
      stats.value = page?.stats || {}
    },
    restoreErrorMessage: '恢复转账与红包位置失败，请刷新重试。',
  },
})

const serverIdText = (value) => {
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

const recordKey = (item) => {
  const sid = serverIdText(item?.messageServerId) || '0'
  return item?.kind === 'transfer'
    ? `transfer-${String(item?.transferId || '')}-${sid}`
    : `redpacket-${String(item?.sendId || '')}-${sid}`
}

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
  return text ? text.charAt(0) : '会'
}

const participantName = (contact, raw, fallback) => {
  return identityDisplayName(contact, raw || fallback)
}

const recordAmountText = (item) => {
  const value = String(item?.amountText || item?.amount || item?.message?.amountText || item?.message?.amount || '').trim()
  if (!value) return ''
  if (/^[¥￥]/.test(value)) return value.replace(/^￥/, '¥')
  return `¥${value}`
}

const redPacketAmountText = (item) => {
  const reason = String(item?.amountUnavailableReason || '').trim()
  if (reason) return '库中没有金额字段'
  return '金额未保存'
}

const hasParsedAmount = (item) => !!recordAmountText(item)

const recordAmountDisplay = (item) => {
  const amount = recordAmountText(item)
  if (amount) return amount
  return item?.kind === 'redpacket' ? redPacketAmountText(item) : '金额未解析'
}

const transferMemoText = (item) => {
  const value = String(item?.transferMemo || item?.message?.transferMemo || '').trim()
  if (!value) return ''
  if (value === '微信转账') return ''
  if (value === recordAmountText(item)) return ''
  return value
}

const transferStatusText = (item) => {
  const value = String(item?.transferStatus || item?.statusMessage?.transferStatus || '').trim()
  if (value && value !== '转账' && value !== '发起转账') return value
  const state = String(item?.transferState || '').trim()
  if (state === 'returned') return '已退还'
  if (state === 'received') return '已收款'
  if (state === 'expired') return '已过期'
  if (state === 'pending') return '待收款'
  const paySubType = Number(item?.paySubType || 0)
  if (paySubType === 4) return '已退还'
  if (paySubType === 3) return '已收款'
  if (paySubType === 2) return '待收款'
  return '状态未记录'
}

const transferStatusTone = (item) => {
  const state = String(item?.transferState || '').trim()
  if (state) return state
  if (Number(item?.paySubType) === 4) return 'returned'
  if (Number(item?.paySubType) === 3) return 'received'
  if (Number(item?.paySubType) === 2) return 'pending'
  return 'unknown'
}

const selectKind = (value) => {
  kindFilter.value = value
  if (value === 'redpacket') statusFilter.value = 'all'
}

const chatUsername = (item) => String(item?.sessionName || item?.senderUserName || '').trim()

const canLocateAnchor = (item) => Boolean(
  !isSuspended.value
  && selectedAccount.value
  && chatUsername(item)
  && item?.anchorStatus === 'available'
  && recordAnchor(item)
)

const canSaveSource = (item) => Boolean(canLocateAnchor(item) && item?.canSaveSource !== false)

const recordTitle = (item) => item?.kind === 'transfer'
  ? identityDisplayName(recordContact(item), item.sessionName || '未知会话')
  : identityDisplayName(recordContact(item), item.sessionName || item.senderUserName || '未知红包会话')

const recordRawTitle = (item) => {
  const raw = item?.sessionName || item?.senderUserName || ''
  return raw ? `${recordTitle(item)} · ${raw}` : recordTitle(item)
}

const numericFieldText = (value) => {
  if (value === null || value === undefined || value === '') return '未记录'
  return String(value)
}

const recordTimeText = (item) => {
  return String(
    item?.beginTransferTimeText
    || item?.lastUpdateTimeText
    || item?.messageCreateTimeText
    || item?.message?.createTimeText
    || ''
  ).trim() || '时间未记录'
}

const recordDateTime = (item) => {
  const value = Number(
    item?.beginTransferTime
    || item?.lastUpdateTime
    || item?.messageCreateTime
    || item?.message?.createTime
    || 0
  )
  if (!Number.isFinite(value) || value <= 0) return undefined
  try {
    return new Date(value * 1000).toISOString()
  } catch {
    return undefined
  }
}

const buildSaveTitle = (item) => {
  const prefix = item?.kind === 'transfer' ? '转账凭证' : '红包记录'
  const who = recordTitle(item)
  const amount = recordAmountText(item)
  return `${prefix} · ${who}${amount ? ` ${amount}` : ''}`.slice(0, 200)
}

const displayRows = computed(() => {
  const account = selectedAccount.value || ''
  const suspendedNow = isSuspended.value
  return items.value.map((item) => {
    const key = recordKey(item)
    const contact = recordContact(item)
    const title = recordTitle(item)
    const raw = item?.sessionName || item?.senderUserName || ''
    const rawTitle = raw ? `${title} · ${raw}` : title
    const avatarUrl = identityAvatar(contact)
    const avatarKey = `${account}::${contact?.username || key || ''}`
    const canLocate = Boolean(
      !suspendedNow
      && account
      && chatUsername(item)
      && item?.anchorStatus === 'available'
      && recordAnchor(item)
    )
    const canSave = Boolean(canLocate && item?.canSaveSource !== false)
    const amountText = recordAmountText(item)
    const hasAmount = !!amountText
    const amountDisplay = amountText || (item?.kind === 'redpacket' ? redPacketAmountText(item) : '金额未解析')
    const isTransfer = item.kind === 'transfer'
    return {
      item,
      key,
      isTransfer,
      title,
      rawTitle,
      avatarUrl,
      avatarKey,
      avatarFallback: identityFallback(title, contact?.isGroup),
      canLocate,
      canSave,
      rowTitle: canLocate ? `定位 ${title} 的原消息` : (item.anchorReason || '当前快照中未找到唯一原消息锚点'),
      statusTone: isTransfer ? transferStatusTone(item) : '',
      statusText: isTransfer ? transferStatusText(item) : '',
      payerName: isTransfer ? participantName(item.payerContact, item.payPayer, '未知付款方') : '',
      receiverName: isTransfer ? participantName(item.receiverContact, item.payReceiver, '未知收款方') : '',
      senderName: isTransfer ? '' : participantName(item.senderContact, item.senderUserName, '未知发送人'),
      dateTime: recordDateTime(item),
      timeText: recordTimeText(item),
      memoText: transferMemoText(item),
      serverId: serverIdText(item.messageServerId),
      hbTypeText: isTransfer ? '' : numericFieldText(item.hbType),
      receiveStatusText: isTransfer ? '' : numericFieldText(item.receiveStatus),
      hasAmount,
      amountDisplay,
    }
  })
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
      view: 'payments',
      path: '/chat',
      row: rowEl || null,
      data: {
        filters: {
          keyword: keyword.value,
          kindFilter: kindFilter.value,
          statusFilter: statusFilter.value,
        },
        page: {
          items: items.value,
          total: total.value,
          hasMore: hasMore.value,
          stats: stats.value,
          snapshotGeneration: generation,
        },
      },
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

watch(statusFilter, (value) => {
  if (!canReactToFilterChange()) return
  if (value !== 'all' && kindFilter.value !== 'transfer') {
    kindFilter.value = 'transfer'
    return
  }
  void loadItems()
}, { flush: 'sync' })

watch(privacyMode, (enabled) => {
  if (!enabled) return
  matterDialog.value = null
  libraryDialog.value = null
  exportDialogOpen.value = false
  actionNotice.value = ''
  actionError.value = ''
}, { flush: 'sync' })
</script>

<style scoped>
.records-page--payments .ledger-row {
  grid-template-areas:
    'avatar content arrow'
    'amount amount amount'
    'actions actions actions';
}

.ledger-row--returned {
  background: var(--wx-active);
}

.ledger-row__sid {
  font-variant-numeric: tabular-nums;
}

.ledger-row__hint {
  margin: 6px 0 0;
  color: var(--wx-text-muted);
  font-size: 12px;
  line-height: 1.4;
}

.ledger-row__actions {
  grid-area: actions;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  padding-top: 6px;
  border-top: 1px dashed var(--wx-line);
}

.ledger-action {
  padding: 4px 9px;
  border: 1px solid var(--wx-line-strong);
  border-radius: 5px;
  color: var(--wx-text-secondary);
  background: var(--wx-panel);
  font-size: 12px;
  line-height: 1.4;
  cursor: pointer;
  white-space: nowrap;
}

.ledger-action:hover:not(:disabled) {
  color: var(--wx-green-dark);
  border-color: var(--wx-green);
  background: var(--wx-green-soft);
}

.ledger-action--primary {
  color: var(--wx-green-dark);
  border-color: color-mix(in srgb, var(--wx-green) 45%, var(--wx-line-strong));
}

.ledger-action:disabled {
  opacity: 0.48;
  cursor: not-allowed;
}

.payments-banner {
  margin: 8px 14px 4px;
  padding: 8px 12px;
  border-radius: 6px;
  font-size: 12px;
  line-height: 1.5;
}

.payments-banner--error {
  color: var(--danger-color, #b91c1c);
  background: var(--wx-red-soft);
}

.payments-banner--status {
  color: var(--wx-green-dark);
  background: var(--wx-green-soft);
}

.ledger-transfer-status {
  flex: 0 0 auto;
  padding: 2px 7px;
  border-radius: 4px;
  color: var(--wx-text-muted);
  background: var(--wx-muted-surface);
  font-size: 11px;
  font-weight: 500;
  line-height: 1.35;
}

.ledger-transfer-status--received { color: #167548; background: #e9f8ef; }
.ledger-transfer-status--returned { color: #8b5b35; background: #fbf1e8; }
.ledger-transfer-status--expired { color: #6b7280; background: #f3f4f6; }
.ledger-transfer-status--pending { color: #576b95; background: #eef1f6; }

/* 深色：状态标签保留色相，但底色压到暗色，字色提亮 */
html[data-theme='dark'] .ledger-transfer-status--received { color: #6fc79a; background: #22352b; }
html[data-theme='dark'] .ledger-transfer-status--returned { color: #d3a578; background: #35291f; }
html[data-theme='dark'] .ledger-transfer-status--expired { color: #9aa1a8; background: #2c2f33; }
html[data-theme='dark'] .ledger-transfer-status--pending { color: #9db0d6; background: #262c38; }

.payments-status-filter {
  position: relative;
  display: flex;
  width: 210px;
  height: 34px;
  flex: 0 0 auto;
  align-items: center;
  gap: 8px;
  margin-left: auto;
  padding: 0 10px;
  border: 1px solid var(--wx-line);
  border-radius: 6px;
  color: var(--wx-text-muted);
  background: var(--wx-panel);
}

.payments-status-filter > i { flex: 0 0 auto; font-size: 11px; }
.payments-status-filter > i:last-child { pointer-events: none; }
.payments-status-filter select { min-width: 0; flex: 1; border: 0; outline: 0; color: var(--wx-text-secondary); background: transparent; appearance: none; font-size: 12px; }
.payments-status-filter.is-disabled { opacity: 0.5; }

@media (max-width: 900px) {
  .payments-status-filter { width: 100%; margin-left: 0; }
}
</style>
