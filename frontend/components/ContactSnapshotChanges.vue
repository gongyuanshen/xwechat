<template>
  <div class="contact-changes" data-testid="contact-snapshot-changes" :aria-busy="loading">
    <header class="contact-changes-header">
      <div class="contact-changes-heading">
        <h2>通讯录变更</h2>
        <p class="contact-changes-notice">{{ noticeText }}</p>
      </div>
      <div class="contact-changes-actions">
        <button
          type="button"
          class="contact-changes-refresh"
          data-testid="changes-refresh-btn"
          :disabled="loading || suspended || !normalizedAccount"
          @click="loadChanges({ resetOffset: false })"
        >
          {{ loading ? '对比中…' : '重新对比' }}
        </button>
      </div>
    </header>

    <div
      v-if="suspended"
      class="contact-changes-state"
      role="status"
      data-testid="changes-state-suspended"
    >
      <h3>已暂停显示</h3>
      <p>应用已锁定或正在切换服务，解除锁定后可继续查看通讯录快照变更。</p>
    </div>

    <div
      v-else-if="!normalizedAccount"
      class="contact-changes-state"
      role="status"
      data-testid="changes-state-no-account"
    >
      <h3>未选择账号</h3>
      <p>请先选择一个账号，再查看通讯录快照变更。</p>
    </div>

    <template v-else>
      <section
        v-if="response && (response.currentSnapshot || response.previousSnapshot)"
        class="contact-changes-snapshots"
        aria-label="本次参与对比的快照"
        data-testid="changes-snapshot-pair"
      >
        <div class="snapshot-card" data-testid="changes-previous-snapshot">
          <div class="snapshot-card-label">基线快照（较早）</div>
          <template v-if="response.previousSnapshot">
            <div class="snapshot-card-time">{{ formatObservedAt(response.previousSnapshot.observedAt) }}</div>
            <div class="snapshot-card-meta">
              <code class="snapshot-card-id" :title="response.previousSnapshot.id">{{ response.previousSnapshot.id }}</code>
              <span v-if="response.previousSnapshot.sequence != null">序号 #{{ response.previousSnapshot.sequence }}</span>
            </div>
          </template>
          <div v-else class="snapshot-card-missing">暂无可用的上一份合格快照</div>
        </div>

        <div class="snapshot-card" data-testid="changes-current-snapshot">
          <div class="snapshot-card-label">当前快照（较新）</div>
          <template v-if="response.currentSnapshot">
            <div class="snapshot-card-time">{{ formatObservedAt(response.currentSnapshot.observedAt) }}</div>
            <div class="snapshot-card-meta">
              <code class="snapshot-card-id" :title="response.currentSnapshot.id">{{ response.currentSnapshot.id }}</code>
              <span v-if="response.currentSnapshot.revision != null">第 {{ response.currentSnapshot.revision }} 版</span>
              <span v-if="response.currentSnapshot.sequence != null">序号 #{{ response.currentSnapshot.sequence }}</span>
            </div>
          </template>
          <div v-else class="snapshot-card-missing">暂无已发布快照</div>
        </div>
      </section>

      <div
        v-if="selectablePreviousSnapshots.length > 1 && response && (response.status === 'ok' || response.status === 'no_changes')"
        class="contact-changes-version-picker"
        data-testid="changes-version-picker"
      >
        <label class="version-picker-label">
          <span>对比基线版本</span>
          <select
            v-model="selectedPreviousGeneration"
            class="version-picker-select"
            aria-label="选择基线快照版本"
            :disabled="loading"
            @change="onBaselineSelectionChange"
          >
            <option value="">自动选择上一份快照</option>
            <option
              v-for="snap in selectablePreviousSnapshots"
              :key="snap.id"
              :value="snap.id"
            >
              {{ formatObservedAt(snap.observedAt) }} · {{ snap.id }}
            </option>
          </select>
        </label>
      </div>

      <div
        v-if="loading && !response"
        class="contact-changes-state"
        role="status"
        data-testid="changes-state-loading"
      >
        <p>正在读取并对比两次快照的通讯录…</p>
      </div>

      <div
        v-else-if="error"
        class="contact-changes-state contact-changes-state--error"
        data-testid="changes-state-error"
      >
        <ErrorNotice :message="error" />
        <button
          type="button"
          class="contact-changes-retry"
          data-testid="changes-retry-btn"
          @click="loadChanges({ resetOffset: false })"
        >
          重新对比
        </button>
      </div>

      <div
        v-else-if="response?.status === 'no_baseline'"
        class="contact-changes-state"
        role="status"
        data-testid="changes-state-no-baseline"
      >
        <h3>无基线快照</h3>
        <p>{{ response.message || '当前仅有一份或尚无已发布快照，需要两份同源完整快照后才能对比变更。' }}</p>
      </div>

      <div
        v-else-if="response?.status === 'expired_history'"
        class="contact-changes-state"
        role="status"
        data-testid="changes-state-expired-history"
      >
        <h3>历史快照已过期</h3>
        <p>{{ response.message || '历史快照已过期或已被清理，当前缺少可用于对比的上一份合格快照。' }}</p>
      </div>

      <div
        v-else-if="response?.status === 'no_changes'"
        class="contact-changes-state"
        role="status"
        data-testid="changes-state-no-changes"
      >
        <h3>无变化</h3>
        <p>{{ response.message || '两次快照之间未发现通讯录变更。' }}</p>
        <p v-if="response.counts?.currentContactCount != null" class="contact-changes-submeta">
          共核对 {{ response.counts.currentContactCount }} 位联系人（基线 {{ response.counts.previousContactCount }} 位）。
        </p>
      </div>

      <template v-else-if="response?.status === 'ok'">
        <div class="contact-changes-toolbar">
          <div class="contact-changes-tabs" role="tablist" aria-label="变更分类筛选" data-testid="changes-category-tabs">
            <button
              v-for="tab in categoryTabs"
              :key="tab.key"
              type="button"
              role="tab"
              class="changes-tab-btn"
              :class="{ 'is-active': selectedCategory === tab.key }"
              :aria-selected="selectedCategory === tab.key"
              :data-testid="`changes-tab-${tab.key}`"
              :disabled="loading"
              @click="selectCategory(tab.key)"
            >
              <span>{{ tab.label }}</span>
              <span class="changes-tab-count">{{ tab.count }}</span>
            </button>
          </div>

          <form class="contact-changes-search" :class="{ 'privacy-blur': privacyMode }" @submit.prevent="submitSearch">
            <input
              v-model="keyword"
              type="search"
              class="changes-search-input"
              aria-label="搜索通讯录变更（包含旧值与新值）"
              placeholder="搜索旧值、新值、昵称、备注或用户名"
              data-testid="changes-search-input"
              @input="onKeywordInput"
            />
            <button
              type="submit"
              class="changes-search-submit"
              data-testid="changes-search-submit"
              :disabled="loading"
            >
              搜索
            </button>
            <button
              v-if="keyword"
              type="button"
              class="changes-search-clear"
              aria-label="清空变更搜索"
              data-testid="changes-search-clear"
              @click="clearKeyword"
            >
              清空
            </button>
          </form>
        </div>

        <div v-if="loading" class="contact-changes-inline-status" role="status" data-testid="changes-inline-loading">
          正在刷新变更列表…
        </div>

        <div
          v-if="!response.items.length"
          class="contact-changes-state"
          role="status"
          data-testid="changes-state-empty-filter"
        >
          <p>当前筛选或搜索条件下没有匹配的变更记录。</p>
        </div>

        <ul v-else class="contact-changes-list" data-testid="changes-list">
          <li
            v-for="item in response.items"
            :key="item.username"
            class="change-row"
            data-testid="change-row"
            :data-username="item.username"
            :data-category="item.category"
          >
            <div class="change-row-head">
              <div class="change-row-identity" :class="{ 'privacy-blur': privacyMode }">
                <strong class="change-row-name" data-testid="change-display-name">
                  {{ maskValue(item.displayName, item.username) }}
                </strong>
                <span class="change-row-username" data-testid="change-username">
                  {{ maskValue(item.username, '') }}
                </span>
                <span v-if="item.alias" class="change-row-alias">
                  微信号：{{ maskValue(item.alias, '') }}
                </span>
              </div>
              <div class="change-row-badges">
                <span class="change-category-badge" :class="`is-${item.category}`">
                  {{ categoryLabel(item.category) }}
                </span>
                <span class="change-type-badge">
                  {{ contactTypeLabel(item) }}
                </span>
                <button
                  v-if="item.inCurrentSnapshot"
                  type="button"
                  class="change-profile-btn"
                  data-testid="change-open-profile"
                  :disabled="suspended"
                  @click="openProfile(item)"
                >
                  查看资料
                </button>
              </div>
            </div>

            <div v-if="item.category === 'changed'" class="change-row-diffs" data-testid="change-field-list">
              <div
                v-for="diff in item.changes"
                :key="diff.field"
                class="change-field-item"
                data-testid="change-field-item"
                :data-field="diff.field"
              >
                <span class="change-field-label">{{ diff.label }}</span>
                <span
                  class="change-diff-old"
                  :class="{ 'privacy-blur': privacyMode, 'is-empty': !diff.oldValue }"
                  data-testid="diff-old-value"
                >
                  {{ maskOldOrNew(diff.oldValue, { cleared: false }) }}
                </span>
                <span class="change-diff-arrow" aria-hidden="true">→</span>
                <span
                  class="change-diff-new"
                  :class="{ 'privacy-blur': privacyMode, 'is-cleared': diff.cleared }"
                  data-testid="diff-new-value"
                >
                  {{ maskOldOrNew(diff.newValue, { cleared: diff.cleared }) }}
                </span>
              </div>
            </div>

            <div v-else-if="item.category === 'added'" class="change-row-summary" :class="{ 'privacy-blur': privacyMode }">
              <span>当前昵称：{{ maskOldOrNew(item.currentNickname) }}</span>
              <span v-if="item.currentRemark"> · 当前备注：{{ maskOldOrNew(item.currentRemark) }}</span>
            </div>

            <div v-else-if="item.category === 'absent'" class="change-row-summary" :class="{ 'privacy-blur': privacyMode }">
              <span>上次昵称：{{ maskOldOrNew(item.previousNickname) }}</span>
              <span v-if="item.previousRemark"> · 上次备注：{{ maskOldOrNew(item.previousRemark) }}</span>
              <span class="change-absent-note">（本次未出现，不代表已被删除或拉黑）</span>
            </div>
          </li>
        </ul>

        <footer
          v-if="response.filteredTotal > 0"
          class="contact-changes-pagination"
          data-testid="changes-pagination"
        >
          <span class="pagination-info" data-testid="changes-pagination-info">
            第 {{ currentPage }} / {{ totalPages }} 页 · 共 {{ response.filteredTotal }} 条
            <template v-if="response.counts?.total !== response.filteredTotal">
              （总变更 {{ response.counts.total }} 条）
            </template>
          </span>
          <div class="pagination-buttons">
            <button
              type="button"
              class="pagination-btn"
              data-testid="changes-prev-page"
              :disabled="loading || offset <= 0"
              @click="goPrevPage"
            >
              上一页
            </button>
            <button
              type="button"
              class="pagination-btn"
              data-testid="changes-next-page"
              :disabled="loading || !response.hasMore"
              @click="goNextPage"
            >
              下一页
            </button>
          </div>
        </footer>
      </template>
    </template>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import ErrorNotice from '~/components/ErrorNotice.vue'
import { isAbortError } from '~/utils/abort'

const props = defineProps({
  account: { type: String, default: '' },
  active: { type: Boolean, default: true },
  privacyMode: { type: Boolean, default: false },
  pageSize: { type: Number, default: 20 },
})

const emit = defineEmits(['open-profile'])

const apiBase = useApiBase()

const desktopLocked = ref(false)
const desktopChanging = ref(false)
const suspended = computed(() => desktopLocked.value || desktopChanging.value)

const cleanups = []
if (typeof window !== 'undefined' && window.wechatDesktop) {
  if (typeof window.wechatDesktop.onAppLockChanged === 'function') {
    const off = window.wechatDesktop.onAppLockChanged((value) => {
      desktopLocked.value = Boolean(value)
    })
    if (typeof off === 'function') cleanups.push(off)
  }
  if (typeof window.wechatDesktop.onBackendChanging === 'function') {
    const off = window.wechatDesktop.onBackendChanging((value) => {
      desktopChanging.value = Boolean(value)
    })
    if (typeof off === 'function') cleanups.push(off)
  }
}

const loading = ref(false)
const error = ref('')
const response = ref(null)
const selectedCategory = ref('all')
const keyword = ref('')
const offset = ref(0)
const selectedPreviousGeneration = ref('')

let requestController = null
let requestSeq = 0
let searchDebounceTimer = null

const normalizedAccount = computed(() => String(props.account || '').trim())
const effectivePageSize = computed(() => {
  const n = Number(props.pageSize)
  return Number.isInteger(n) && n >= 1 && n <= 200 ? n : 20
})

const noticeText = computed(() => (
  response.value?.notice
  || '仅比较两次已发布本地快照的通讯录记录，不推断删除、拉黑或准确修改时间，不比较头像链接。'
))

const selectablePreviousSnapshots = computed(() => {
  const list = Array.isArray(response.value?.availableSnapshots) ? response.value.availableSnapshots : []
  const currentId = response.value?.currentSnapshot?.id || ''
  return list.filter((snap) => snap && snap.id && snap.id !== currentId)
})

const categoryTabs = computed(() => {
  const activeCounts = keyword.value.trim()
    ? (response.value?.filteredCounts || response.value?.counts || {})
    : (response.value?.counts || {})
  return [
    { key: 'all', label: '全部', count: Number(activeCounts.total || 0) },
    { key: 'changed', label: '昵称或备注变化', count: Number(activeCounts.changed || 0) },
    { key: 'added', label: '首次出现', count: Number(activeCounts.added || 0) },
    { key: 'absent', label: '本次未出现', count: Number(activeCounts.absent || 0) },
  ]
})

const currentPage = computed(() => Math.floor(offset.value / effectivePageSize.value) + 1)
const totalPages = computed(() => {
  const total = Number(response.value?.filteredTotal || 0)
  return Math.max(1, Math.ceil(total / effectivePageSize.value))
})

const extractErrorMessage = (err) => {
  const detail = err?.data?.detail ?? err?.response?._data?.detail
  if (typeof detail === 'string' && detail.trim()) return detail.trim()
  if (detail && typeof detail === 'object') {
    const msg = String(detail.message || detail.detail || detail.code || '').trim()
    if (msg) return msg
  }
  const msg = String(err?.message || '').trim()
  return msg || '读取通讯录快照变更失败'
}

const formatObservedAt = (raw) => {
  const text = String(raw || '').trim()
  if (!text) return '未记录采集时间'
  const date = new Date(text)
  if (Number.isNaN(date.getTime())) return text
  const pad = (n) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
}

const maskValue = (value, fallback = '') => {
  const text = String(value ?? '').trim() || String(fallback ?? '').trim()
  if (!text) return ''
  return props.privacyMode ? '已隐藏' : text
}

const maskOldOrNew = (value, { cleared = false } = {}) => {
  const text = String(value ?? '').trim()
  if (!text) return cleared ? '（已清空）' : '（无）'
  return props.privacyMode ? '已隐藏' : text
}

const categoryLabel = (category) => {
  if (category === 'added') return '首次出现'
  if (category === 'absent') return '本次未出现'
  if (category === 'changed') return '昵称/备注变化'
  return '变更'
}

const contactTypeLabel = (item) => {
  const type = item?.contactType
  if (type === 'friend') return '好友'
  if (type === 'group') return '群聊'
  if (type === 'enterprise_friend') return '企微好友'
  if (type === 'enterprise_group') return '企微群'
  if (type === 'official') {
    if (item?.officialAccountKind === 'service') return '服务号'
    if (item?.officialAccountKind === 'enterprise') return '企业号'
    return '公众号'
  }
  if (type === 'former_friend') return '曾经的好友'
  if (type === 'blocked') return '黑名单'
  return '联系人'
}

const clearState = ({ resetFilters = false } = {}) => {
  requestSeq += 1
  requestController?.abort()
  requestController = null
  if (searchDebounceTimer) {
    clearTimeout(searchDebounceTimer)
    searchDebounceTimer = null
  }
  loading.value = false
  error.value = ''
  response.value = null
  offset.value = 0
  if (resetFilters) {
    selectedCategory.value = 'all'
    keyword.value = ''
    selectedPreviousGeneration.value = ''
  }
}

const loadChanges = async ({ resetOffset = false } = {}) => {
  const account = normalizedAccount.value
  if (!account || !props.active || suspended.value) {
    requestController?.abort()
    requestController = null
    loading.value = false
    return
  }

  if (resetOffset) offset.value = 0

  requestController?.abort()
  const controller = new AbortController()
  requestController = controller
  const currentRequestSeq = ++requestSeq
  loading.value = true
  error.value = ''

  const query = {
    account,
    category: selectedCategory.value,
    limit: effectivePageSize.value,
    offset: offset.value,
  }
  const kw = keyword.value.trim()
  if (kw) query.keyword = kw
  if (selectedPreviousGeneration.value) {
    query.previous_generation = selectedPreviousGeneration.value
  }

  try {
    const data = await $fetch('/chat/contacts/changes', {
      baseURL: apiBase,
      query,
      signal: controller.signal,
      retry: 0,
    })
    if (
      currentRequestSeq !== requestSeq
      || controller.signal.aborted
      || normalizedAccount.value !== account
      || suspended.value
    ) {
      return
    }
    if (
      !data
      || typeof data !== 'object'
      || data.account !== account
      || !['ok', 'no_changes', 'no_baseline', 'expired_history'].includes(data.status)
      || !Array.isArray(data.items)
    ) {
      throw new Error('通讯录变更响应与当前账号不匹配或格式无效。')
    }
    response.value = data
  } catch (err) {
    if (
      currentRequestSeq !== requestSeq
      || controller.signal.aborted
      || isAbortError(err)
      || normalizedAccount.value !== account
      || suspended.value
    ) {
      return
    }
    response.value = null
    error.value = extractErrorMessage(err)
  } finally {
    if (currentRequestSeq === requestSeq) {
      loading.value = false
    }
  }
}

const selectCategory = (categoryKey) => {
  if (selectedCategory.value === categoryKey) return
  selectedCategory.value = categoryKey
  offset.value = 0
  void loadChanges()
}

const submitSearch = () => {
  if (searchDebounceTimer) {
    clearTimeout(searchDebounceTimer)
    searchDebounceTimer = null
  }
  if (!props.active || !normalizedAccount.value || suspended.value) return
  offset.value = 0
  void loadChanges()
}

const onKeywordInput = () => {
  if (searchDebounceTimer) {
    clearTimeout(searchDebounceTimer)
    searchDebounceTimer = null
  }
  if (!props.active || !normalizedAccount.value || suspended.value) return
  offset.value = 0
  searchDebounceTimer = setTimeout(() => {
    searchDebounceTimer = null
    void loadChanges()
  }, 200)
}

const clearKeyword = () => {
  if (!keyword.value) return
  keyword.value = ''
  if (searchDebounceTimer) {
    clearTimeout(searchDebounceTimer)
    searchDebounceTimer = null
  }
  offset.value = 0
  void loadChanges()
}

const onBaselineSelectionChange = () => {
  offset.value = 0
  void loadChanges()
}

const goPrevPage = () => {
  if (offset.value <= 0 || loading.value) return
  offset.value = Math.max(0, offset.value - effectivePageSize.value)
  void loadChanges()
}

const goNextPage = () => {
  if (!response.value?.hasMore || loading.value) return
  offset.value = Number(response.value.nextOffset ?? (offset.value + effectivePageSize.value))
  void loadChanges()
}

const openProfile = (item) => {
  if (suspended.value || !normalizedAccount.value || !item?.inCurrentSnapshot) return
  emit('open-profile', { account: normalizedAccount.value, item })
}

watch(normalizedAccount, () => {
  clearState({ resetFilters: true })
  if (props.active && normalizedAccount.value && !suspended.value) {
    void loadChanges()
  }
}, { flush: 'sync' })

watch(suspended, (isSuspended) => {
  if (isSuspended) {
    clearState({ resetFilters: false })
  } else if (props.active && normalizedAccount.value) {
    void loadChanges()
  }
}, { flush: 'sync' })

watch(() => props.active, (isActive) => {
  if (!isActive) return
  if (normalizedAccount.value && !suspended.value && !response.value && !loading.value && !error.value) {
    void loadChanges()
  }
}, { immediate: true, flush: 'sync' })

onBeforeUnmount(() => {
  clearState()
  for (const off of cleanups) {
    try { off() } catch {}
  }
})
</script>

<style scoped>
.contact-changes {
  display: flex;
  flex-direction: column;
  gap: 14px;
  border: 1px solid var(--app-border);
  border-radius: 14px;
  background: var(--app-surface-bg);
  padding: 20px 22px;
  color: var(--app-text-primary);
}

.contact-changes-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.contact-changes-heading h2 {
  font-size: 18px;
  font-weight: 650;
  color: var(--session-list-name);
}

.contact-changes-notice {
  margin-top: 4px;
  font-size: 12px;
  color: var(--app-text-secondary);
}

.contact-changes-refresh,
.contact-changes-retry,
.change-profile-btn,
.pagination-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: 1px solid var(--app-border);
  border-radius: 8px;
  background: var(--app-surface-bg);
  color: var(--app-text-primary);
  font-size: 13px;
  padding: 6px 12px;
  cursor: pointer;
}

.contact-changes-refresh:hover:not(:disabled),
.contact-changes-retry:hover:not(:disabled),
.change-profile-btn:hover:not(:disabled),
.pagination-btn:hover:not(:disabled) {
  border-color: var(--chat-accent);
  color: var(--chat-accent);
  background: var(--chat-subtle-bg);
}

.contact-changes-refresh:disabled,
.change-profile-btn:disabled,
.pagination-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.contact-changes-snapshots {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.snapshot-card {
  border: 1px solid var(--app-border);
  border-radius: 10px;
  padding: 12px 14px;
  background: var(--chat-subtle-bg);
}

.snapshot-card-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--app-text-secondary);
}

.snapshot-card-time {
  margin-top: 4px;
  font-size: 14px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.snapshot-card-meta {
  margin-top: 4px;
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 12px;
  color: var(--app-text-secondary);
}

.snapshot-card-id {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 11px;
  word-break: break-all;
}

.snapshot-card-missing {
  margin-top: 6px;
  font-size: 13px;
  color: var(--app-text-secondary);
}

.contact-changes-version-picker {
  display: flex;
  align-items: center;
}

.version-picker-label {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: var(--app-text-secondary);
}

.version-picker-select {
  border: 1px solid var(--app-border);
  border-radius: 8px;
  background: var(--app-surface-bg);
  color: var(--app-text-primary);
  font-size: 12px;
  padding: 5px 10px;
}

.contact-changes-state {
  border: 1px solid var(--app-border);
  border-radius: 10px;
  padding: 24px 18px;
  text-align: center;
  color: var(--app-text-secondary);
  font-size: 14px;
}

.contact-changes-state h3 {
  font-size: 16px;
  font-weight: 600;
  color: var(--app-text-primary);
  margin-bottom: 6px;
}

.contact-changes-state--error {
  text-align: left;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 12px;
}

.contact-changes-submeta {
  margin-top: 6px;
  font-size: 12px;
}

.contact-changes-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.contact-changes-tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.changes-tab-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  border: 1px solid var(--app-border);
  border-radius: 999px;
  padding: 5px 12px;
  font-size: 12px;
  color: var(--app-text-secondary);
  background: var(--app-surface-bg);
  cursor: pointer;
}

.changes-tab-btn.is-active {
  border-color: var(--chat-accent);
  background: var(--session-list-item-selected);
  color: var(--chat-accent);
  font-weight: 600;
}

.changes-tab-count {
  font-variant-numeric: tabular-nums;
  font-weight: 600;
}

.contact-changes-search {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: 1;
  min-width: 220px;
  max-width: 340px;
}

.changes-search-input {
  flex: 1;
  min-width: 0;
  border: 1px solid var(--app-border);
  border-radius: 8px;
  padding: 6px 10px;
  font-size: 13px;
  background: var(--app-surface-bg);
  color: var(--app-text-primary);
}

.changes-search-submit,
.changes-search-clear {
  border: 1px solid var(--app-border);
  border-radius: 6px;
  padding: 5px 8px;
  font-size: 12px;
  color: var(--app-text-secondary);
  cursor: pointer;
  white-space: nowrap;
}

.contact-changes-inline-status {
  font-size: 12px;
  color: var(--app-text-secondary);
}

.contact-changes-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  list-style: none;
  padding: 0;
  margin: 0;
}

.change-row {
  border: 1px solid var(--app-border);
  border-radius: 10px;
  padding: 12px 14px;
  background: var(--app-surface-bg);
}

.change-row-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.change-row-identity {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 8px;
  min-width: 0;
}

.change-row-name {
  font-size: 14px;
  font-weight: 600;
  color: var(--app-text-primary);
}

.change-row-username,
.change-row-alias {
  font-size: 12px;
  color: var(--app-text-secondary);
  word-break: break-all;
}

.change-row-badges {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.change-category-badge,
.change-type-badge {
  border-radius: 6px;
  padding: 2px 8px;
  font-size: 12px;
  white-space: nowrap;
}

.change-category-badge.is-added {
  background: #dcfce7;
  color: #166534;
}

.change-category-badge.is-absent {
  background: #fef3c7;
  color: #92400e;
}

.change-category-badge.is-changed {
  background: #dbeafe;
  color: #1d4ed8;
}

.change-type-badge {
  background: var(--chat-subtle-bg);
  color: var(--app-text-secondary);
}

.change-row-diffs {
  margin-top: 10px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.change-field-item {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 13px;
}

.change-field-label {
  min-width: 42px;
  font-weight: 600;
  color: var(--app-text-secondary);
}

.change-diff-old {
  color: var(--app-text-secondary);
  text-decoration: line-through;
  word-break: break-all;
}

.change-diff-old.is-empty {
  text-decoration: none;
}

.change-diff-arrow {
  color: var(--app-text-secondary);
}

.change-diff-new {
  color: var(--app-text-primary);
  font-weight: 500;
  word-break: break-all;
}

.change-diff-new.is-cleared {
  color: #b45309;
}

.change-row-summary {
  margin-top: 8px;
  font-size: 13px;
  color: var(--app-text-secondary);
}

.change-absent-note {
  margin-left: 4px;
  font-size: 12px;
}

.contact-changes-pagination {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  padding-top: 6px;
  border-top: 1px solid var(--app-border);
  font-size: 13px;
  color: var(--app-text-secondary);
}

.pagination-buttons {
  display: flex;
  gap: 8px;
}

@media (max-width: 720px) {
  .contact-changes-snapshots {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
