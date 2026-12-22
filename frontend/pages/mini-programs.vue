<template>
  <div class="records-page records-page--mini">
    <div class="records-page__scroll">
      <main class="records-page__frame">
        <header class="records-masthead">
          <div class="records-masthead__identity">
            <div class="records-masthead__title-group">
              <h1>小程序</h1>
              <span class="records-masthead__count">共<strong>{{ total }}</strong>个小程序</span>
            </div>
          </div>

          <div class="records-masthead__actions">
            <label class="records-search">
              <i class="fa-solid fa-magnifying-glass" aria-hidden="true"></i>
              <input
                v-model="keyword"
                type="search"
                aria-label="搜索小程序"
                placeholder="搜索小程序或入口标题"
                autocomplete="off"
              />
              <button
                v-if="keyword"
                type="button"
                class="records-search__clear"
                title="清空搜索"
                aria-label="清空搜索"
                @click="keyword = ''"
              >
                <i class="fa-solid fa-xmark" aria-hidden="true"></i>
              </button>
            </label>
            <button type="button" class="records-icon-button" title="导出小程序" aria-label="导出小程序" @click="exportDialogOpen = true">
              <i class="fa-solid fa-file-export" aria-hidden="true"></i>
            </button>
            <button
              type="button"
              class="records-icon-button"
              :title="loading ? '正在刷新' : '刷新小程序'"
              :aria-label="loading ? '正在刷新' : '刷新小程序'"
              :disabled="loading"
              @click="loadItems({ force: true })"
            >
              <i class="fa-solid fa-arrow-rotate-right" :class="{ 'fa-spin': loading }" aria-hidden="true"></i>
            </button>
          </div>
        </header>

        <section class="records-body" aria-label="小程序列表">
          <div class="mini-index-heading">
            <div class="records-section-title">全部小程序</div>
            <div class="records-section-meta">已显示 {{ items.length }} 个</div>
          </div>

          <div v-if="loading && !items.length" class="records-state records-state--loading" role="status" aria-live="polite">
            <div class="records-state__inner">
              <span class="records-state__icon" aria-hidden="true"><i class="fa-solid fa-arrow-rotate-right fa-spin"></i></span>
              <div class="records-state__title">正在加载小程序</div>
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
              <span class="records-state__icon" aria-hidden="true"><i class="fa-solid fa-cube"></i></span>
              <div class="records-state__title">暂无小程序记录</div>
              <div class="records-state__text">当前账号下没有匹配的小程序数据</div>
            </div>
          </div>
          <div v-else class="mini-index">
            <article v-for="row in displayRows" :key="row.key" class="mini-entry">
              <div class="mini-entry__icon">
                <img
                  v-if="row.brandIconUrl && !iconBroken[row.iconKey]"
                  :src="row.brandIconUrl"
                  :alt="`${row.title}图标`"
                  loading="lazy"
                  decoding="async"
                  referrerpolicy="no-referrer"
                  @error="markMiniIconBrokenKey(row.iconKey)"
                />
                <i v-else class="fa-solid fa-cube" aria-hidden="true"></i>
              </div>
              <div class="mini-entry__content" :class="{ 'privacy-blur': privacyMode }">
                <div class="mini-entry__head">
                  <div class="mini-entry__title">{{ row.title }}</div>
                  <time class="mini-entry__time">{{ row.lastUpdateText }}</time>
                </div>
                <p v-if="row.summary" class="mini-entry__summary">{{ row.summary }}</p>
                <div v-if="row.categoriesText || row.secondaryText" class="mini-entry__meta">
                  <div v-if="row.categoriesText" class="mini-entry__meta-line">
                    <i class="fa-solid fa-tag" aria-hidden="true"></i>
                    <span>{{ row.categoriesText }}</span>
                  </div>
                  <div v-if="row.secondaryText" class="mini-entry__meta-line mini-entry__meta-line--plain">
                    <span>{{ row.secondaryText }}</span>
                  </div>
                </div>
              </div>
            </article>
          </div>

          <button v-if="hasMore" type="button" class="records-more" :disabled="loading" @click="loadItems({ append: true })">
            <i class="fa-solid fa-chevron-down" aria-hidden="true"></i>
            <span>{{ loading ? '正在载入' : `继续载入 ${items.length} / ${total}` }}</span>
          </button>
        </section>
      </main>
    </div>
    <RecordExportDialog
      v-if="exportDialogOpen"
      :open="true"
      dataset="mini-programs"
      title="小程序"
      :account="selectedAccount || ''"
      :query="keyword"
      @close="exportDialogOpen = false"
    />
  </div>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'
import { storeToRefs } from 'pinia'
import { useAccountRecordList } from '~/composables/useAccountRecordList'
import { useDesktopSuspended } from '~/composables/useDesktopSuspended'
import { useChatAccountsStore } from '~/stores/chatAccounts'
import { usePrivacyStore } from '~/stores/privacy'
import { defineNamedAsyncComponent } from '~/utils/asyncComponent'

const RecordExportDialog = defineNamedAsyncComponent('RecordExportDialog', () => import('~/components/RecordExportDialog.vue'))

useHead({ title: '小程序 - xwechat' })

const api = useApi()
const chatAccounts = useChatAccountsStore()
const { selectedAccount } = storeToRefs(chatAccounts)
const privacyStore = usePrivacyStore()
const { privacyMode } = storeToRefs(privacyStore)
const isSuspended = useDesktopSuspended()

const exportDialogOpen = ref(false)
const iconBroken = reactive({})

const {
  keyword,
  items,
  total,
  hasMore,
  loading,
  error,
  loadItems,
} = useAccountRecordList({
  api,
  chatAccounts,
  selectedAccount,
  privacyStore,
  isSuspended,
  pageSize: 80,
  fetchPage: ({ account, q, limit, offset, signal }) => api.listMiniPrograms({
    account,
    q,
    limit,
    offset,
    signal,
  }),
  onClearPageState: () => {
    exportDialogOpen.value = false
  },
  loadErrorMessage: '加载小程序数据失败',
})

const entryTitles = (item) => {
  const titles = Array.isArray(item?.titles) ? item.titles : []
  const fromSummary = [
    ...(Array.isArray(item?.summary?.bindEntries) ? item.summary.bindEntries : []),
    ...(Array.isArray(item?.summary?.wxaEntries) ? item.summary.wxaEntries : []),
  ].map((entry) => entry?.title).filter(Boolean)
  return [...new Set([...titles, ...fromSummary].map((x) => String(x || '').trim()).filter(Boolean))]
}

const displayTitle = (item) => {
  const title = entryTitles(item)[0]
  if (title) return title
  const registerBody = String(item?.summary?.registerBody || '').trim()
  return registerBody || '未命名小程序'
}

const secondaryTitles = (item) => {
  const primary = displayTitle(item)
  return entryTitles(item).filter((title) => title !== primary)
}

const registerSummary = (item) => {
  const text = String(item?.summary?.registerBody || '').trim()
  return text && text !== displayTitle(item) ? text : ''
}

const categoryTags = (item) => {
  const rows = Array.isArray(item?.summary?.categories) ? item.summary.categories : []
  return rows
    .map((row) => {
      if (typeof row === 'string') return row
      const first = String(row?.first || '').trim()
      const second = String(row?.second || '').trim()
      return [first, second].filter(Boolean).join(' / ')
    })
    .map((x) => String(x || '').trim())
    .filter(Boolean)
}

const markMiniIconBrokenKey = (key) => {
  if (key) iconBroken[key] = true
}

const displayRows = computed(() => {
  const accountPrefix = `${selectedAccount.value || ''}::`
  return items.value.map((item, index) => {
    const titles = entryTitles(item)
    const registerBody = String(item?.summary?.registerBody || '').trim()
    const title = titles[0] || registerBody || '未命名小程序'
    const secondary = titles.filter((entry) => entry !== title)
    const summary = registerBody && registerBody !== title ? registerBody : ''
    const categories = categoryTags(item)
    return {
      key: item.userName || index,
      title,
      summary,
      categoriesText: categories.join(' · '),
      secondaryText: secondary.join(' · '),
      iconKey: `${accountPrefix}${item?.userName || item?.brandIconUrl || ''}`,
      brandIconUrl: item.brandIconUrl || '',
      lastUpdateText: item.lastUpdateText || '时间未记录',
    }
  })
})
</script>
