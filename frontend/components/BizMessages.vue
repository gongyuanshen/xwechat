<template>
  <div class="biz-page biz-workspace h-full min-h-0 flex overflow-hidden">

    <div class="island island-list biz-account-island w-[300px] lg:w-[320px] flex flex-col flex-shrink-0 z-10">
      <div class="p-3 biz-hairline-b">
        <div class="biz-account-search frosted-track flex-1">
          <input
              v-model="searchQuery"
              type="text"
              class="contact-search-input"
              :class="{ 'privacy-blur': privacyMode }"
              :disabled="suspended"
              placeholder="过滤公众号 / 服务号名称"
              aria-label="过滤公众号或服务号名称"
          />
        </div>
      </div>

      <div class="flex-1 overflow-y-auto min-h-0">
        <div v-if="suspended" class="px-4 py-6 text-center text-xs text-[var(--txt-2)]" role="status">
          桌面已锁定或服务正在切换，公众号读取已暂停。
        </div>
        <div v-else-if="loadingAccounts" class="flex justify-center py-4">
          <span class="text-sm text-[var(--txt-3)]">加载中...</span>
        </div>
        <ErrorNotice v-else-if="accountsError" :message="accountsError" class="m-3" />
        <div v-else class="biz-account-list px-2 pt-2 pb-4">
          <div
              v-for="item in filteredAccounts"
              :key="item.username"
              :data-biz-account="item.username"
              @click="selectAccount(item)"
              class="biz-account-row flex items-center gap-3 px-3 py-2.5 cursor-pointer"
              :class="[
                selectedBizAccount?.username === item.username
                  ? 'key-glass key-glass-accent biz-account-row--active'
                  : item.username === WECHAT_PAY_USERNAME
                    ? 'biz-account-row--pay'
                    : ''
              ]"
          >
            <img v-if="item.avatar" :src="api.getBizProxyImageUrl(item.avatar)" class="biz-avatar w-10 h-10 object-cover flex-shrink-0" loading="lazy" decoding="async" alt=""/>
            <div v-else class="biz-avatar biz-avatar--fallback w-10 h-10 flex items-center justify-center text-lg font-medium flex-shrink-0">
              {{ (item.name || item.username).charAt(0).toUpperCase() }}
            </div>

            <div class="flex-1 min-w-0 flex flex-col justify-center gap-0.5">
              <div class="flex justify-between items-center">
                <h3 class="text-sm truncate text-[var(--txt-1)]" :class="{ 'privacy-blur': privacyMode }">{{ item.name || item.username }}</h3>
                <span v-if="item.formatted_last_time" class="text-[11px] flex-shrink-0 ml-2 text-[var(--txt-3)]">
                  {{ item.formatted_last_time }}
                </span>
              </div>

              <div
                  class="biz-type-pill w-max mt-0.5"
                  :class="[
                      item.type === 1 ? 'biz-type-pill--service' :
                      item.type === 0 ? 'biz-type-pill--official' :
                      item.type === 2 ? 'biz-type-pill--enterprise' :
                                        'biz-type-pill--unknown'
                  ]"
              >
                {{ {1: '服务号', 0: '公众号', 2: '企业号', 3: '未知'}[item.type] || '未知' }}
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <div class="island island-chat biz-thread-island flex-1 flex flex-col min-h-0 min-w-0">
      <div class="biz-search-bar biz-hairline-b px-4 py-3 shrink-0 z-10">
        <form class="flex flex-wrap items-center gap-2" @submit.prevent="submitContentSearch">
          <input
              v-model="contentSearchInput"
              type="search"
              data-testid="biz-content-search-input"
              aria-label="跨公众号全文检索"
              class="biz-search-input frosted-track flex-1 min-w-[200px]"
              :class="{ 'privacy-blur': privacyMode }"
              :disabled="suspended || !selectedDbAccount"
              placeholder="跨公众号搜索文章标题、摘要与服务卡片（空格分隔多词）"
              autocomplete="off"
          />
          <select
              v-model="contentSearchKind"
              data-testid="biz-content-search-kind"
              aria-label="按内容类型筛选"
              class="biz-search-select frosted-track"
              :disabled="suspended || !selectedDbAccount"
          >
            <option value="">全部类型</option>
            <option value="article">文章</option>
            <option value="service_card">服务通知</option>
            <option value="pay_record">微信支付</option>
          </select>
          <label
              v-if="selectedBizAccount"
              class="biz-scope-toggle inline-flex items-center gap-1.5 text-xs text-[var(--txt-2)] select-none px-1"
          >
            <input
                v-model="searchOnlySelectedAccount"
                type="checkbox"
                data-testid="biz-content-search-scope-current"
                :disabled="suspended"
            />
            <span>仅当前号</span>
          </label>
          <button
              type="submit"
              data-testid="biz-content-search-submit"
              class="biz-action-btn biz-action-btn--primary key-send"
              :disabled="suspended || !selectedDbAccount || contentSearchLoading"
          >
            <span>{{ contentSearchLoading ? '检索中…' : '全文检索' }}</span>
          </button>
          <button
              v-if="contentSearchSubmitted || contentSearchInput"
              type="button"
              data-testid="biz-content-search-clear"
              class="biz-action-btn key-glass key-glass-btn"
              :disabled="suspended"
              @click="clearContentSearch"
          >
            <span>清除</span>
          </button>
          <button
              v-if="contentSearchSubmitted && contentSearchItems.length"
              type="button"
              data-testid="biz-content-search-toggle"
              class="biz-action-btn key-glass key-glass-btn"
              @click="contentSearchCollapsed = !contentSearchCollapsed"
          >
            <span>{{ contentSearchCollapsed ? `展开结果 (${contentSearchTotal})` : '收起结果' }}</span>
          </button>
        </form>

        <p
            v-if="archiveSuccessNotice"
            role="status"
            data-testid="biz-archive-notice"
            class="biz-archive-notice mt-2 text-xs px-3 py-1.5 flex items-center justify-between gap-2"
            :class="{ 'privacy-blur': privacyMode }"
        >
          <span>{{ archiveSuccessNotice }}</span>
          <button type="button" class="text-[11px] underline shrink-0" @click="archiveSuccessNotice = ''">关闭</button>
        </p>

        <section
            v-if="!suspended && (contentSearchSubmitted || contentSearchLoading || contentSearchError)"
            v-show="!contentSearchCollapsed"
            data-testid="biz-search-results"
            class="biz-hairline-t mt-3 pt-3 max-h-[300px] overflow-y-auto"
            aria-label="跨公众号检索结果"
            @scroll.passive="handleSearchScroll"
        >
          <div class="flex flex-wrap items-center justify-between gap-2 mb-2 text-xs text-[var(--txt-2)]">
            <span v-if="contentSearchLoading" role="status">正在跨公众号检索…</span>
            <span v-else-if="contentSearchCoverage" :class="{ 'privacy-blur': privacyMode }">
              命中 {{ contentSearchTotal }} 条 · {{ contentSearchCoverage.message }}
              <template v-if="contentSearchCoverage.available != null">
                （范围内 {{ contentSearchCoverage.available }} 项 · 扫描 {{ contentSearchCoverage.accounts_scanned ?? 0 }} 个号）
              </template>
            </span>
          </div>

          <ErrorNotice v-if="contentSearchError" :message="contentSearchError" class="mb-2" />

          <p
              v-if="!contentSearchLoading && !contentSearchError && contentSearchStatus === 'unavailable'"
              class="biz-status-warn text-xs py-2"
              role="status"
          >
            {{ contentSearchCoverage?.message || '当前账号尚未导入公众号消息库，无法检索。' }}
          </p>

          <p
              v-else-if="!contentSearchLoading && !contentSearchError && contentSearchSubmitted && !contentSearchItems.length"
              class="text-xs text-[var(--txt-3)] py-2"
              role="status"
          >
            未找到匹配的文章或服务卡片。
          </p>

          <div v-if="displaySearchHits.length" class="flex flex-col gap-2">
            <article
                v-for="hit in visibleSearchHits"
                :key="hit.raw.anchor"
                data-testid="biz-search-hit"
                :data-hit-anchor="hit.raw.anchor"
                class="biz-search-hit-card bento-card"
                :class="{ 'biz-search-hit-card--active': isHighlightedAnchor(hit.raw.anchor) }"
            >
              <div class="min-w-0 flex-1" :class="{ 'privacy-blur': privacyMode }">
                <div class="flex flex-wrap items-center gap-1.5 text-[11px] text-[var(--txt-2)] mb-1">
                  <span class="font-medium text-[var(--txt-1)]">{{ hit.raw.biz_name || hit.raw.username }}</span>
                  <span class="biz-kind-pill">{{ hit.kindLabel }}</span>
                  <time v-if="hit.displayTime">{{ hit.displayTime }}</time>
                  <span v-if="hit.matchedText" class="text-[var(--txt-3)]">· 命中{{ hit.matchedText }}</span>
                </div>
                <h4 class="text-sm font-medium text-[var(--txt-1)] truncate">{{ hit.raw.title }}</h4>
                <p v-if="hit.raw.snippet && hit.raw.snippet !== hit.raw.title" class="text-xs text-[var(--txt-2)] line-clamp-2 mt-0.5 whitespace-pre-line">
                  {{ hit.raw.snippet }}
                </p>
              </div>
              <div class="flex items-center gap-1.5 shrink-0 flex-wrap">
                <button
                    type="button"
                    data-testid="biz-hit-locate"
                    class="biz-card-action-btn biz-card-action-btn--primary key-glass key-glass-accent key-glass-btn"
                    @click="locateSearchHit(hit.raw)"
                >
                  <span>定位查看</span>
                </button>
                <button
                    type="button"
                    data-testid="biz-hit-save-matter"
                    class="biz-card-action-btn key-glass key-glass-btn"
                    @click="openMatterDialogFromHit(hit.raw)"
                >
                  <span>存为事项</span>
                </button>
                <button
                    type="button"
                    data-testid="biz-hit-save-library"
                    class="biz-card-action-btn key-glass key-glass-btn"
                    @click="openLibraryDialogFromHit(hit.raw)"
                >
                  <span>存入资料夹</span>
                </button>
              </div>
            </article>
          </div>

          <div v-if="contentSearchHasMore && !contentSearchError" class="mt-2 flex justify-center">
            <button
                type="button"
                data-testid="biz-content-search-more"
                class="biz-action-btn key-glass key-glass-btn"
                :disabled="contentSearchLoading"
                @click="loadMoreContentSearch"
            >
              <span>{{ contentSearchLoading ? '正在加载更多…' : '加载更多结果' }}</span>
            </button>
          </div>
        </section>
      </div>

      <div v-if="suspended" class="flex-1 flex items-center justify-center p-6">
        <p class="text-sm text-[var(--txt-2)]" role="status">桌面已锁定或服务正在切换，公众号消息视图已暂停。</p>
      </div>

      <div v-else-if="selectedBizAccount" class="flex-1 flex flex-col min-h-0 relative">
        <div class="biz-thread-header biz-hairline-b h-14 flex items-center justify-between gap-3 px-5 shrink-0 z-10">
          <div class="flex items-center gap-2 min-w-0">
            <h2 class="min-w-0 truncate text-base text-[var(--txt-1)]" :class="{ 'privacy-blur': privacyMode }">
              {{ selectedBizAccount.name || selectedBizAccount.username }}
            </h2>
            <button
                v-if="viewingHistoricalWindow"
                type="button"
                data-testid="biz-back-latest"
                class="biz-card-action-btn key-glass key-glass-btn shrink-0"
                @click="reloadLatestMessages"
            >
              <span>返回最新消息</span>
            </button>
          </div>
          <button
            type="button"
            class="biz-export-button key-glass key-glass-btn"
            :title="`导出${selectedBizAccount.name || selectedBizAccount.username}的全部记录`"
            :aria-label="`导出${selectedBizAccount.name || selectedBizAccount.username}的全部记录`"
            @click="exportDialogOpen = true"
          >
            <i class="fa-solid fa-file-export" aria-hidden="true"></i>
          </button>
        </div>

        <ErrorNotice v-if="locateError" :message="locateError" class="mx-4 mt-3" />

        <div class="flex-1 overflow-y-auto px-4 py-6 flex flex-col-reverse" @scroll.passive="handleScroll" ref="messageListRef">
          <div class="h-4 shrink-0" aria-hidden="true"></div>
          <div v-if="!hasMore" class="text-center text-xs py-4 w-full text-[var(--txt-3)]">没有更多消息了</div>
          <div v-if="loadingMessages" class="text-center text-xs py-4 w-full text-[var(--txt-3)]">正在加载...</div>
          <ErrorNotice v-if="messagesError" :message="messagesError" class="mx-auto mb-4 w-full max-w-[460px]" />

          <div class="w-full max-w-[460px] mx-auto flex flex-col-reverse gap-6">
            <div v-for="entry in visibleDisplayMessages" :key="entry.key" class="biz-card-slot w-full">

              <!-- 微信支付账单卡片 -->
              <div
                  v-if="selectedBizAccount.username === WECHAT_PAY_USERNAME"
                  :data-biz-anchor="entry.raw.anchor"
                  :data-search-original="isHighlightedAnchor(entry.raw.anchor) ? 'true' : null"
                  tabindex="-1"
                  class="biz-card bento-card p-5"
                  :class="{ 'biz-item-highlighted': isHighlightedAnchor(entry.raw.anchor) }"
              >
                <div class="flex items-center text-sm mb-5 text-[var(--txt-2)]">
                  <img v-if="entry.merchantIconUrl" :src="entry.merchantIconUrl" class="w-6 h-6 rounded-full mr-2 object-cover" loading="lazy" decoding="async" alt=""/>
                  <div v-else class="biz-merchant-fallback w-6 h-6 rounded-full mr-2 flex items-center justify-center">¥</div>
                  <span :class="{ 'privacy-blur': privacyMode }">{{ entry.raw.merchant_name || '微信支付' }}</span>
                </div>
                <div class="text-center mb-5">
                  <h3 class="text-[22px] font-medium mb-1 text-[var(--txt-1)]" :class="{ 'privacy-blur': privacyMode }">{{ entry.raw.title }}</h3>
                </div>
                <div class="text-[13px] whitespace-pre-wrap leading-relaxed text-[var(--txt-2)]" :class="{ 'privacy-blur': privacyMode }">
                  {{ entry.raw.description }}
                </div>
                <div class="biz-hairline-t mt-4 pt-3 text-[12px] flex items-center justify-between gap-2 flex-wrap">
                  <span class="text-[var(--txt-3)]">{{ entry.raw.formatted_time }}</span>
                  <div class="flex items-center gap-1.5">
                    <button
                        type="button"
                        data-testid="biz-card-save-matter"
                        class="biz-card-action-btn key-glass key-glass-btn"
                        @click="openMatterDialogForMessage(entry.raw, 0)"
                    >
                      <span>存为事项</span>
                    </button>
                    <button
                        type="button"
                        data-testid="biz-card-save-library"
                        class="biz-card-action-btn key-glass key-glass-btn"
                        @click="openLibraryDialogForMessage(entry.raw, 0)"
                    >
                      <span>存入资料夹</span>
                    </button>
                  </div>
                </div>
              </div>

              <!-- 服务通知卡片（账单 / 行程 / 物流提醒等） -->
              <div
                  v-else-if="entry.raw.item_kind === 'service_card'"
                  :data-biz-anchor="entry.raw.anchor"
                  :data-search-original="isHighlightedAnchor(entry.raw.anchor) ? 'true' : null"
                  tabindex="-1"
                  class="biz-card bento-card p-4"
                  :class="{ 'biz-item-highlighted': isHighlightedAnchor(entry.raw.anchor) }"
              >
                <div class="flex items-center justify-between gap-2 mb-2">
                  <span class="biz-kind-pill">服务通知</span>
                  <span v-if="entry.raw.formatted_time" class="text-[11px] text-[var(--txt-3)]">{{ entry.raw.formatted_time }}</span>
                </div>
                <a
                    v-if="entry.safeUrl"
                    :href="entry.safeUrl"
                    target="_blank"
                    rel="noopener noreferrer"
                    class="block text-[15px] font-medium text-[var(--txt-1)] hover:underline mb-2"
                    :class="{ 'privacy-blur': privacyMode }"
                >
                  {{ entry.raw.title }}
                </a>
                <h3 v-else class="text-[15px] font-medium text-[var(--txt-1)] mb-2" :class="{ 'privacy-blur': privacyMode }">
                  {{ entry.raw.title }}
                </h3>
                <p v-if="entry.raw.des" class="text-[13px] text-[var(--txt-2)] whitespace-pre-wrap leading-relaxed" :class="{ 'privacy-blur': privacyMode }">
                  {{ entry.raw.des }}
                </p>
                <p
                    v-if="entry.raw.template_body && entry.raw.template_body !== entry.raw.des"
                    class="biz-inset mt-2 text-[13px] text-[var(--txt-2)] whitespace-pre-wrap leading-relaxed p-3"
                    :class="{ 'privacy-blur': privacyMode }"
                >
                  {{ entry.raw.template_body }}
                </p>
                <div class="biz-hairline-t mt-3 pt-3 flex items-center justify-between gap-2 flex-wrap">
                  <a
                      v-if="entry.safeUrl"
                      :href="entry.safeUrl"
                      target="_blank"
                      rel="noopener noreferrer"
                      class="biz-link text-xs hover:underline truncate max-w-[200px]"
                      :class="{ 'privacy-blur': privacyMode }"
                  >
                    查看原文链接
                  </a>
                  <span v-else class="text-[11px] text-[var(--txt-3)]" :class="{ 'privacy-blur': privacyMode }">
                    {{ selectedBizAccount.name || selectedBizAccount.username }}
                  </span>
                  <div class="flex items-center gap-1.5">
                    <button
                        type="button"
                        data-testid="biz-card-save-matter"
                        class="biz-card-action-btn key-glass key-glass-btn"
                        @click="openMatterDialogForMessage(entry.raw, 0)"
                    >
                      <span>存为事项</span>
                    </button>
                    <button
                        type="button"
                        data-testid="biz-card-save-library"
                        class="biz-card-action-btn key-glass key-glass-btn"
                        @click="openLibraryDialogForMessage(entry.raw, 0)"
                    >
                      <span>存入资料夹</span>
                    </button>
                  </div>
                </div>
              </div>

              <!-- 公众号文章 / 多图文卡片 -->
              <div v-else class="biz-card bento-card overflow-hidden">
                <div
                    :data-biz-anchor="entry.raw.anchor"
                    :data-search-original="isHighlightedAnchor(entry.raw.anchor) ? 'true' : null"
                    tabindex="-1"
                    class="transition-shadow"
                    :class="{ 'biz-item-highlighted': isHighlightedAnchor(entry.raw.anchor) }"
                >
                  <component
                      :is="entry.safeUrl ? 'a' : 'div'"
                      :href="entry.safeUrl || undefined"
                      :target="entry.safeUrl ? '_blank' : undefined"
                      :rel="entry.safeUrl ? 'noopener noreferrer' : undefined"
                      class="block relative group"
                      :class="{ 'cursor-pointer': !!entry.safeUrl }"
                  >
                    <img v-if="entry.coverUrl" :src="entry.coverUrl" class="biz-cover w-full h-[180px] object-cover" loading="lazy" decoding="async" alt=""/>
                    <div v-else class="biz-cover biz-cover--empty w-full h-[180px]" aria-hidden="true"></div>
                    <div class="absolute bottom-0 left-0 right-0 bg-gradient-to-t from-black/80 to-transparent p-3 pt-8">
                      <h3
                          class="text-white text-[15px] font-medium leading-snug line-clamp-2"
                          :class="[{ 'group-hover:underline': !!entry.safeUrl }, { 'privacy-blur': privacyMode }]"
                      >
                        {{ entry.raw.title }}
                      </h3>
                    </div>
                  </component>

                  <div v-if="entry.raw.des" class="biz-hairline-b px-4 py-3 text-[13px] text-[var(--txt-2)]" :class="{ 'privacy-blur': privacyMode }">
                    {{ entry.raw.des }}
                  </div>

                  <div v-if="entry.raw.template_body && entry.raw.template_body !== entry.raw.des" class="biz-hairline-b px-4 py-2 text-[12px] text-[var(--txt-2)] whitespace-pre-wrap" :class="{ 'privacy-blur': privacyMode }">
                    {{ entry.raw.template_body }}
                  </div>

                  <div class="biz-hairline-b px-3 py-2 flex items-center justify-between gap-2 text-[11px] text-[var(--txt-3)] flex-wrap">
                    <span>{{ entry.displayTime }}</span>
                    <div class="flex items-center gap-1.5">
                      <button
                          type="button"
                          data-testid="biz-card-save-matter"
                          class="biz-card-action-btn key-glass key-glass-btn"
                          @click="openMatterDialogForMessage(entry.raw, 0)"
                      >
                        <span>存为事项</span>
                      </button>
                      <button
                          type="button"
                          data-testid="biz-card-save-library"
                          class="biz-card-action-btn key-glass key-glass-btn"
                          @click="openLibraryDialogForMessage(entry.raw, 0)"
                      >
                        <span>存入资料夹</span>
                      </button>
                    </div>
                  </div>
                </div>

                <div v-if="entry.subItems.length" class="flex flex-col">
                  <div
                      v-for="sub in entry.subItems"
                      :key="sub.key"
                      :data-biz-anchor="sub.anchor"
                      :data-search-original="isHighlightedAnchor(sub.anchor) ? 'true' : null"
                      tabindex="-1"
                      class="biz-subcard biz-hairline-t p-3"
                      :class="{ 'biz-item-highlighted': isHighlightedAnchor(sub.anchor) }"
                  >
                    <div class="flex items-center justify-between gap-3">
                      <component
                          :is="sub.safeUrl ? 'a' : 'div'"
                          :href="sub.safeUrl || undefined"
                          :target="sub.safeUrl ? '_blank' : undefined"
                          :rel="sub.safeUrl ? 'noopener noreferrer' : undefined"
                          class="flex-1 min-w-0 group"
                          :class="{ 'cursor-pointer': !!sub.safeUrl }"
                      >
                        <span
                            class="text-[14px] leading-snug line-clamp-2 text-[var(--txt-1)] block"
                            :class="[{ 'group-hover:underline': !!sub.safeUrl }, { 'privacy-blur': privacyMode }]"
                        >
                          {{ sub.raw.title }}
                        </span>
                        <span v-if="sub.raw.summary" class="text-[12px] text-[var(--txt-3)] line-clamp-1 mt-0.5 block" :class="{ 'privacy-blur': privacyMode }">
                          {{ sub.raw.summary }}
                        </span>
                      </component>
                      <img v-if="sub.coverUrl" :src="sub.coverUrl" class="biz-cover biz-subcard-thumb w-12 h-12 object-cover flex-shrink-0" loading="lazy" decoding="async" alt=""/>
                      <div v-else class="biz-cover biz-cover--empty biz-subcard-thumb w-12 h-12 flex-shrink-0" aria-hidden="true"></div>
                    </div>
                    <div class="mt-2 flex items-center justify-end gap-1.5">
                      <button
                          type="button"
                          data-testid="biz-subcard-save-matter"
                          class="biz-card-action-btn key-glass key-glass-btn"
                          @click="openMatterDialogForMessage(entry.raw, sub.articleIndex, sub.raw)"
                      >
                        <span>存为事项</span>
                      </button>
                      <button
                          type="button"
                          data-testid="biz-subcard-save-library"
                          class="biz-card-action-btn key-glass key-glass-btn"
                          @click="openLibraryDialogForMessage(entry.raw, sub.articleIndex, sub.raw)"
                      >
                        <span>存入资料夹</span>
                      </button>
                    </div>
                  </div>
                </div>
              </div>

            </div>
          </div>
        </div>
      </div>

      <div v-else class="flex-1 flex items-center justify-center">
        <div class="text-center">
          <div class="frosted-track w-20 h-20 mx-auto mb-5 rounded-[20px] flex items-center justify-center">
            <svg class="w-10 h-10 text-[var(--txt-3)]" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M19 20H5a2 2 0 01-2-2V6a2 2 0 012-2h10a2 2 0 012 2v1m2 13a2 2 0 01-2-2V7m2 13a2 2 0 002-2V9.5L18.5 7H20" />
            </svg>
          </div>
          <p class="text-sm text-[var(--txt-3)]">请选择一个服务号查看消息，或在上方跨公众号全文检索</p>
        </div>
      </div>
    </div>

    <RecordExportDialog
      v-if="exportDialogOpen && !suspended"
      :open="true"
      dataset="biz"
      :title="selectedBizAccount?.name || selectedBizAccount?.username || '服务号'"
      :account="selectedDbAccount || ''"
      :username="selectedBizAccount?.username || ''"
      :subject-name="selectedBizAccount?.name || selectedBizAccount?.username || ''"
      @close="exportDialogOpen = false"
    />

    <LibrarySaveDialog
      v-if="libraryDialogOpen && !suspended"
      :open="true"
      :account="selectedDbAccount || ''"
      :item="librarySaveItem"
      @close="closeLibraryDialog"
      @saved="handleLibrarySaved"
    />

    <MatterSaveDialog
      v-if="matterDialogOpen && matterSaveTarget && !suspended"
      :account="selectedDbAccount || ''"
      :source="matterSaveTarget.source"
      :title="matterSaveTarget.title"
      :context-note="matterSaveTarget.contextNote"
      @close="closeMatterDialog"
      @saved="handleMatterSaved"
      @locked="handleLockedEvent"
    />
  </div>
</template>

<script setup>
import { ref, shallowRef, computed, nextTick, onMounted, onUnmounted, watch } from 'vue'
import { storeToRefs } from 'pinia'

import { useApi } from '~/composables/useApi'
import { useDesktopSuspended } from '~/composables/useDesktopSuspended'
import { isAbortError } from '~/utils/abort'
import { useSearchDestination } from '~/composables/useSearchDestination'
import { useChatAccountsStore } from '~/stores/chatAccounts'
import { usePrivacyStore } from '~/stores/privacy'
import ErrorNotice from '~/components/ErrorNotice.vue'
import { defineNamedAsyncComponent } from '~/utils/asyncComponent'

const RecordExportDialog = defineNamedAsyncComponent('RecordExportDialog', () => import('~/components/RecordExportDialog.vue'))
const LibrarySaveDialog = defineNamedAsyncComponent('LibrarySaveDialog', () => import('~/components/library/LibrarySaveDialog.vue'))
const MatterSaveDialog = defineNamedAsyncComponent('MatterSaveDialog', () => import('~/components/chat/MatterSaveDialog.vue'))

const WECHAT_PAY_USERNAME = 'gh_3dfda90e39d6'
const DEFAULT_BIZ_SOURCE = 'auto'
const limit = 20
const searchLimit = 20
const BIZ_VISIBLE_CARDS_STEP = 10
const BIZ_VISIBLE_HITS_STEP = 20

const api = useApi()
const chatAccountsStore = useChatAccountsStore()
const { selectedAccount: selectedDbAccount } = storeToRefs(chatAccountsStore)
const { privacyMode } = storeToRefs(usePrivacyStore())
const suspended = useDesktopSuspended()
const destination = useSearchDestination('/biz', selectedDbAccount)

const accounts = shallowRef([])
const loadingAccounts = ref(false)
const accountsError = ref('')
const searchQuery = ref('')
const selectedBizAccount = ref(null)
const exportDialogOpen = ref(false)

const messages = shallowRef([])
const visibleMessageLimit = ref(BIZ_VISIBLE_CARDS_STEP)
const loadingMessages = ref(false)
const messagesError = ref('')
const locateError = ref('')
const offset = ref(0)
const hasMore = ref(true)
const viewingHistoricalWindow = ref(false)
const highlightedAnchor = ref('')
const messageListRef = ref(null)

// Cross-biz full-text search state
const contentSearchInput = ref('')
const contentSearchKind = ref('')
const searchOnlySelectedAccount = ref(false)
const contentSearchSubmitted = ref(false)
const contentSearchLoading = ref(false)
const contentSearchError = ref('')
const contentSearchStatus = ref('')
const contentSearchItems = shallowRef([])
const visibleSearchLimit = ref(BIZ_VISIBLE_HITS_STEP)
const contentSearchTotal = ref(0)
const contentSearchHasMore = ref(false)
const contentSearchNextOffset = ref(0)
const contentSearchCoverage = ref(null)
const contentSearchSnapshotGen = ref('')
const contentSearchCollapsed = ref(false)
let activeSearchParams = null

// Archive dialogs state
const libraryDialogOpen = ref(false)
const librarySaveItem = ref(null)
const matterDialogOpen = ref(false)
const matterSaveTarget = ref(null)
const archiveSuccessNotice = ref('')

// Generation counters & AbortControllers for stale async discard
let accountsGeneration = 0
let messagesGeneration = 0
let searchGeneration = 0
let accountsController = null
let messagesController = null
let searchController = null
let activeDestinationTarget = null

const matchedFieldLabels = {
  biz_name: '公众号名称',
  merchant: '商户',
  title: '标题',
  summary: '摘要',
  body: '卡片正文',
  url: '链接',
}

const itemKindLabels = {
  article: '文章',
  service_card: '服务通知',
  pay_record: '微信支付',
}

const itemKindLabel = (kind) => itemKindLabels[kind] || '公众号'
const formatMatchedFields = (fields) => (fields || []).map((f) => matchedFieldLabels[f] || f).join('、')
const formatTimestamp = (ts) => {
  const num = Number(ts || 0)
  if (!Number.isFinite(num) || num <= 0) return ''
  return new Date(num * 1000).toLocaleString()
}

const safeExternalUrl = (raw) => {
  const value = String(raw || '').trim()
  if (!value) return ''
  try {
    const parsed = new URL(value)
    return parsed.protocol === 'http:' || parsed.protocol === 'https:' ? parsed.href : ''
  } catch {
    return ''
  }
}

const isLockedError = (err) => Number(err?.status || err?.statusCode || err?.response?.status || 0) === 423

const errorMessage = (err, fallback) => {
  const detail = err?.data?.detail ?? err?.detail
  if (typeof detail === 'string' && detail.trim()) return detail.trim()
  if (detail && typeof detail === 'object' && detail.message) return String(detail.message)
  return err?.message || fallback
}

const getCurrentAccountParam = () => {
  const account = String(selectedDbAccount.value || '').trim()
  return account || undefined
}

const parseAnchorParts = (anchor) => {
  const match = /^biz:([^:]+):([^:]+):(\d+):(\d+)$/.exec(String(anchor || '').trim())
  if (!match) return null
  return {
    dbStem: match[1],
    tableName: match[2],
    localId: Number(match[3]),
    articleIndex: Number(match[4]),
  }
}

const subItemAnchor = (msg, articleIndex) => {
  if (msg?.db_stem && msg?.table_name && msg?.local_id != null) {
    return `biz:${msg.db_stem}:${msg.table_name}:${msg.local_id}:${articleIndex}`
  }
  const parsed = parseAnchorParts(msg?.anchor)
  if (parsed) {
    return `biz:${parsed.dbStem}:${parsed.tableName}:${parsed.localId}:${articleIndex}`
  }
  return ''
}

const isHighlightedAnchor = (anchor) => {
  if (!anchor || !highlightedAnchor.value) return false
  return String(anchor).toLowerCase() === String(highlightedAnchor.value).toLowerCase()
}

const abortAccounts = () => {
  accountsController?.abort()
  accountsController = null
}

const abortMessages = () => {
  messagesController?.abort()
  messagesController = null
}

const abortSearch = () => {
  searchController?.abort()
  searchController = null
}

const closeAllDialogs = () => {
  exportDialogOpen.value = false
  libraryDialogOpen.value = false
  librarySaveItem.value = null
  matterDialogOpen.value = false
  matterSaveTarget.value = null
}

const resetMessagesState = () => {
  abortMessages()
  messagesGeneration++
  messages.value = []
  visibleMessageLimit.value = BIZ_VISIBLE_CARDS_STEP
  messagesError.value = ''
  locateError.value = ''
  loadingMessages.value = false
  offset.value = 0
  hasMore.value = true
  viewingHistoricalWindow.value = false
  highlightedAnchor.value = ''
}

const clearContentSearch = () => {
  abortSearch()
  searchGeneration++
  contentSearchInput.value = ''
  contentSearchKind.value = ''
  searchOnlySelectedAccount.value = false
  contentSearchSubmitted.value = false
  contentSearchLoading.value = false
  contentSearchError.value = ''
  contentSearchStatus.value = ''
  contentSearchItems.value = []
  visibleSearchLimit.value = BIZ_VISIBLE_HITS_STEP
  contentSearchTotal.value = 0
  contentSearchHasMore.value = false
  contentSearchNextOffset.value = 0
  contentSearchCoverage.value = null
  contentSearchSnapshotGen.value = ''
  contentSearchCollapsed.value = false
  activeSearchParams = null
}

const purgeAllViewState = ({ clearQuery = true } = {}) => {
  abortAccounts()
  accountsGeneration++
  activeDestinationTarget = null
  loadingAccounts.value = false
  accounts.value = []
  accountsError.value = ''
  selectedBizAccount.value = null
  if (clearQuery) searchQuery.value = ''
  archiveSuccessNotice.value = ''
  closeAllDialogs()
  resetMessagesState()
  clearContentSearch()
}

const handleLockedEvent = (err) => {
  purgeAllViewState({ clearQuery: true })
  accountsError.value = errorMessage(err, '应用已锁定，请先在桌面端解锁')
}

const fetchAccounts = async ({ preserveSelection = true, silent = false } = {}) => {
  abortAccounts()
  const accountParam = getCurrentAccountParam()
  if (suspended.value || !accountParam) {
    accounts.value = []
    selectedBizAccount.value = null
    loadingAccounts.value = false
    return []
  }
  const token = ++accountsGeneration
  const controller = (accountsController = new AbortController())
  if (!silent) {
    loadingAccounts.value = true
    accountsError.value = ''
  }
  const previousUsername = preserveSelection ? String(selectedBizAccount.value?.username || '').trim() : ''
  try {
    const res = await api.listBizAccounts(
      { account: accountParam, source: DEFAULT_BIZ_SOURCE },
      { signal: controller.signal },
    )
    if (token !== accountsGeneration || controller.signal.aborted || suspended.value) return []
    if (res?.account && res.account !== accountParam) {
      throw new Error('公众号列表响应与当前账号不一致，请刷新重试。')
    }
    const nextAccounts = Array.isArray(res?.data) ? res.data : []
    accounts.value = nextAccounts

    if (previousUsername) {
      selectedBizAccount.value = nextAccounts.find((item) => item.username === previousUsername) || null
    } else if (!selectedBizAccount.value?.username) {
      selectedBizAccount.value = null
    }
    return nextAccounts
  } catch (err) {
    if (token !== accountsGeneration || isAbortError(err, controller)) return []
    if (isLockedError(err)) {
      handleLockedEvent(err)
      return []
    }
    if (!silent) {
      accounts.value = []
      selectedBizAccount.value = null
      accountsError.value = errorMessage(err, '获取服务号失败')
    }
    console.error('获取服务号失败:', err)
    return []
  } finally {
    if (accountsController === controller) accountsController = null
    if (token === accountsGeneration && !silent) loadingAccounts.value = false
  }
}

const displayMessages = computed(() => messages.value.map((msg) => {
  const rawSubs = Array.isArray(msg.content_list) && msg.content_list.length > 1 ? msg.content_list.slice(1) : []
  const subItems = rawSubs.map((sub, idx) => ({
    raw: sub,
    articleIndex: idx + 1,
    key: sub.anchor || `${msg.local_id}:${idx + 1}`,
    anchor: sub.anchor || subItemAnchor(msg, idx + 1),
    safeUrl: safeExternalUrl(sub.url),
    coverUrl: sub.cover ? api.getBizProxyImageUrl(sub.cover) : '',
  }))
  return {
    raw: msg,
    key: msg.anchor || `${msg.local_id}:${msg.create_time}`,
    safeUrl: safeExternalUrl(msg.url),
    coverUrl: msg.cover ? api.getBizProxyImageUrl(msg.cover) : '',
    merchantIconUrl: msg.merchant_icon ? api.getBizProxyImageUrl(msg.merchant_icon) : '',
    displayTime: msg.formatted_time || formatTimestamp(msg.create_time),
    subItems,
  }
}))

const visibleDisplayMessages = computed(() => (
  displayMessages.value.length <= visibleMessageLimit.value
    ? displayMessages.value
    : displayMessages.value.slice(0, visibleMessageLimit.value)
))

const displaySearchHits = computed(() => contentSearchItems.value.map((hit) => ({
  raw: hit,
  kindLabel: itemKindLabel(hit.item_kind),
  displayTime: hit.formatted_time || (hit.timestamp ? formatTimestamp(hit.timestamp) : ''),
  matchedText: hit.matched_fields?.length ? formatMatchedFields(hit.matched_fields) : '',
})))

const visibleSearchHits = computed(() => (
  displaySearchHits.value.length <= visibleSearchLimit.value
    ? displaySearchHits.value
    : displaySearchHits.value.slice(0, visibleSearchLimit.value)
))

const filteredAccounts = computed(() => {
  if (!searchQuery.value) return accounts.value
  const q = searchQuery.value.toLowerCase()
  return accounts.value.filter(
    (a) =>
      (a.name && a.name.toLowerCase().includes(q))
      || (a.username && a.username.toLowerCase().includes(q)),
  )
})

const selectAccount = async (account) => {
  if (suspended.value) return
  if (selectedBizAccount.value?.username === account.username && !viewingHistoricalWindow.value) return
  exportDialogOpen.value = false
  selectedBizAccount.value = account
  resetMessagesState()
  await loadMessages()
}

const reloadLatestMessages = async () => {
  if (!selectedBizAccount.value || suspended.value) return
  resetMessagesState()
  await loadMessages()
}

const loadMessages = async () => {
  if (suspended.value || loadingMessages.value || !hasMore.value || !selectedBizAccount.value) return
  const accountParam = getCurrentAccountParam()
  if (!accountParam) return

  abortMessages()
  const token = ++messagesGeneration
  const controller = (messagesController = new AbortController())
  loadingMessages.value = true
  messagesError.value = ''

  try {
    const username = selectedBizAccount.value.username
    const params = {
      account: accountParam,
      username,
      offset: offset.value,
      limit,
      source: DEFAULT_BIZ_SOURCE,
    }

    const res = username === WECHAT_PAY_USERNAME
      ? await api.listBizPayRecords(params, { signal: controller.signal })
      : await api.listBizMessages(params, { signal: controller.signal })

    if (token !== messagesGeneration || controller.signal.aborted || suspended.value) return
    if (res?.account && res.account !== accountParam) {
      throw new Error('消息响应与当前账号不一致，已丢弃。')
    }

    if (res && Array.isArray(res.data)) {
      if (res.data.length < limit) {
        hasMore.value = false
      }
      const hadMessages = messages.value.length > 0
      const known = new Set(messages.value.map((m) => m.anchor || `${m.local_id}:${m.create_time}`))
      const added = res.data.filter((m) => !known.has(m.anchor || `${m.local_id}:${m.create_time}`))
      if (added.length) {
        const nextList = hadMessages ? [...messages.value, ...added] : added
        messages.value = nextList
        if (hadMessages) visibleMessageLimit.value = nextList.length
      }
      offset.value += Number(res.scanned ?? limit)
      if (typeof res.hasMore === 'boolean') hasMore.value = res.hasMore
    }
  } catch (err) {
    if (token !== messagesGeneration || isAbortError(err, controller)) return
    if (isLockedError(err)) {
      handleLockedEvent(err)
      return
    }
    messagesError.value = errorMessage(err, '加载消息失败')
    console.error('加载消息失败:', err)
  } finally {
    if (messagesController === controller) messagesController = null
    if (token === messagesGeneration) loadingMessages.value = false
  }
}

const scrollToHighlightedAnchor = async (anchor) => {
  highlightedAnchor.value = anchor
  if (visibleMessageLimit.value < messages.value.length) {
    visibleMessageLimit.value = messages.value.length
  }
  await nextTick()
  const container = messageListRef.value || document
  const nodes = [...container.querySelectorAll('[data-biz-anchor]')]
  const targetNode = nodes.find(
    (el) => String(el.getAttribute('data-biz-anchor') || '').toLowerCase() === String(anchor || '').toLowerCase(),
  )
  if (!targetNode) return false
  targetNode.scrollIntoView?.({ block: 'center', inline: 'nearest' })
  targetNode.focus?.({ preventScroll: true })
  return true
}

const resolveTargetAccountObject = (username, fallbackName = '', fallbackType = 1) => {
  const existing = accounts.value.find((a) => a.username === username)
  if (existing) return existing
  return {
    username,
    name: fallbackName || (username === WECHAT_PAY_USERNAME ? '微信支付' : username),
    avatar: '',
    type: fallbackType,
    last_time: 0,
    formatted_last_time: '',
  }
}

const jumpToBizItem = async (target, { searchDestinationOriginal = null } = {}) => {
  const accountParam = getCurrentAccountParam()
  if (suspended.value || !accountParam) return

  const targetUsername = String(target?.username || '').trim()
  const parsedAnchor = parseAnchorParts(target?.anchor || target?.id)
  const targetLocalId = Number(target?.localId ?? target?.local_id ?? parsedAnchor?.localId ?? 0)
  const targetArticleIndex = Number(target?.articleIndex ?? target?.article_index ?? parsedAnchor?.articleIndex ?? 0)
  const targetDbStem = parsedAnchor?.dbStem || ''

  if (!targetUsername || !Number.isSafeInteger(targetLocalId) || targetLocalId < 1) {
    const msg = '目标公众号条目定位信息不完整，无法跳转。'
    locateError.value = msg
    if (searchDestinationOriginal) searchDestinationOriginal.error = msg
    return
  }

  exportDialogOpen.value = false
  selectedBizAccount.value = resolveTargetAccountObject(
    targetUsername,
    target?.biz_name || target?.conversation_name || '',
    target?.biz_type ?? 1,
  )
  resetMessagesState()

  const token = ++messagesGeneration
  const controller = (messagesController = new AbortController())
  loadingMessages.value = true
  messagesError.value = ''
  locateError.value = ''

  try {
    const params = {
      account: accountParam,
      username: targetUsername,
      limit,
      target_local_id: targetLocalId,
      ...(targetDbStem ? { target_db_stem: targetDbStem } : {}),
      source: DEFAULT_BIZ_SOURCE,
    }
    const res = targetUsername === WECHAT_PAY_USERNAME
      ? await api.listBizPayRecords(params, { signal: controller.signal })
      : await api.listBizMessages(params, { signal: controller.signal })

    if (token !== messagesGeneration || controller.signal.aborted || suspended.value) return
    if (res?.account && res.account !== accountParam) {
      throw new Error('消息响应与当前账号不一致，已停止定位。')
    }
    if (searchDestinationOriginal) {
      destination.verify(searchDestinationOriginal, res)
    }

    if (res?.targetFound === false || !Array.isArray(res?.data) || !res.data.length) {
      const msg = res?.message || '原文章或服务卡片已不在当前快照中，请返回重新查找。'
      locateError.value = msg
      if (searchDestinationOriginal) searchDestinationOriginal.error = msg
      return
    }

    messages.value = res.data
    visibleMessageLimit.value = Math.max(BIZ_VISIBLE_CARDS_STEP, res.data.length)
    const baseOffset = Number(res.windowOffset ?? 0)
    offset.value = baseOffset + Number(res.scanned ?? res.data.length)
    hasMore.value = typeof res.hasMore === 'boolean' ? res.hasMore : false
    viewingHistoricalWindow.value = !!res.hasNewer

    const targetRow = res.data.find((row) => Number(row.local_id) === targetLocalId)
    if (!targetRow) {
      const msg = '未能定位到目标公众号消息条目。'
      locateError.value = msg
      if (searchDestinationOriginal) searchDestinationOriginal.error = msg
      return
    }

    let resolvedAnchor = targetRow.anchor || ''
    if (targetArticleIndex > 0) {
      const subItem = (targetRow.content_list || []).find((sub) => Number(sub.article_index) === targetArticleIndex)
      if (!subItem) {
        const msg = '原多图文子文章已不在当前快照中。'
        locateError.value = msg
        if (searchDestinationOriginal) searchDestinationOriginal.error = msg
        return
      }
      resolvedAnchor = subItem.anchor || subItemAnchor(targetRow, targetArticleIndex)
    }

    if (!resolvedAnchor) {
      resolvedAnchor = String(target?.anchor || target?.id || '')
    }

    if (searchDestinationOriginal) {
      highlightedAnchor.value = resolvedAnchor
      await destination.focus(searchDestinationOriginal)
    } else {
      const focused = await scrollToHighlightedAnchor(resolvedAnchor)
      if (!focused) {
        locateError.value = '已加载目标公众号，但未能高亮对应卡片条目。'
      }
    }
  } catch (err) {
    if (token !== messagesGeneration || isAbortError(err, controller)) return
    if (isLockedError(err)) {
      handleLockedEvent(err)
      return
    }
    const msg = errorMessage(err, '定位公众号条目失败')
    locateError.value = msg
    if (searchDestinationOriginal) searchDestinationOriginal.error = msg
  } finally {
    if (messagesController === controller) messagesController = null
    if (token === messagesGeneration) loadingMessages.value = false
  }
}

const runContentSearch = async ({ append = false } = {}) => {
  const accountParam = getCurrentAccountParam()
  if (suspended.value || !accountParam) return

  const q = append ? activeSearchParams?.q : String(contentSearchInput.value || '').trim()
  if (!q) {
    contentSearchError.value = '请输入要检索的关键词。'
    contentSearchSubmitted.value = true
    return
  }
  if (q.split(/\s+/).filter(Boolean).length > 8) {
    contentSearchError.value = '每次最多输入 8 个空格分隔的关键词。'
    contentSearchSubmitted.value = true
    return
  }

  abortSearch()
  const token = ++searchGeneration
  const controller = (searchController = new AbortController())

  const params = append
    ? { ...activeSearchParams, offset: contentSearchNextOffset.value }
    : {
        q,
        account: accountParam,
        ...(contentSearchKind.value ? { item_kind: contentSearchKind.value } : {}),
        ...(searchOnlySelectedAccount.value && selectedBizAccount.value?.username
          ? { username: selectedBizAccount.value.username }
          : {}),
        offset: 0,
        limit: searchLimit,
        source: DEFAULT_BIZ_SOURCE,
      }

  if (!append) {
    activeSearchParams = params
    contentSearchItems.value = []
    contentSearchTotal.value = 0
    contentSearchHasMore.value = false
    contentSearchNextOffset.value = 0
    contentSearchCoverage.value = null
    contentSearchSnapshotGen.value = ''
    contentSearchStatus.value = ''
    contentSearchCollapsed.value = false
  }

  contentSearchSubmitted.value = true
  contentSearchLoading.value = true
  contentSearchError.value = ''

  try {
    const res = await api.searchBizMessages(params, { signal: controller.signal })
    if (token !== searchGeneration || controller.signal.aborted || suspended.value) return
    if (res?.account && res.account !== accountParam) {
      throw new Error('检索响应与当前账号不一致，已丢弃。')
    }
    if (append && contentSearchSnapshotGen.value && res?.snapshotGeneration && res.snapshotGeneration !== contentSearchSnapshotGen.value) {
      throw new Error('资料快照已变化，请重新发起全文检索。')
    }
    if (res?.has_more && Number(res?.next_offset ?? 0) <= params.offset) {
      throw new Error('检索分页位置未前进，请重新搜索。')
    }

    contentSearchStatus.value = res?.status || 'ready'
    contentSearchCoverage.value = res?.coverage || null
    contentSearchSnapshotGen.value = res?.snapshotGeneration || contentSearchSnapshotGen.value
    contentSearchTotal.value = Number(res?.total ?? 0)
    contentSearchHasMore.value = Boolean(res?.has_more)
    contentSearchNextOffset.value = Number(res?.next_offset ?? (params.offset + (res?.items?.length || 0)))
    const incoming = Array.isArray(res?.items) ? res.items : []
    if (append) {
      const known = new Set(contentSearchItems.value.map((item) => item.anchor))
      const nextHits = [...contentSearchItems.value, ...incoming.filter((item) => !known.has(item.anchor))]
      contentSearchItems.value = nextHits
      visibleSearchLimit.value = nextHits.length
    } else {
      contentSearchItems.value = incoming
      visibleSearchLimit.value = BIZ_VISIBLE_HITS_STEP
    }
  } catch (err) {
    if (token !== searchGeneration || isAbortError(err, controller)) return
    if (isLockedError(err)) {
      handleLockedEvent(err)
      return
    }
    contentSearchError.value = errorMessage(err, '跨公众号检索失败')
  } finally {
    if (searchController === controller) searchController = null
    if (token === searchGeneration) contentSearchLoading.value = false
  }
}

const submitContentSearch = () => runContentSearch({ append: false })
const loadMoreContentSearch = () => {
  if (!contentSearchHasMore.value || contentSearchLoading.value) return
  return runContentSearch({ append: true })
}

const locateSearchHit = async (hit) => {
  if (suspended.value) return
  contentSearchCollapsed.value = true
  await jumpToBizItem(hit)
}

const buildContextNote = ({ bizName, formattedTime, url }) => {
  const parts = [bizName, formattedTime].filter(Boolean)
  if (url) parts.push(url)
  return parts.join(' · ')
}

const openLibraryDialogWithPayload = ({ username, anchor, title }) => {
  if (suspended.value || !getCurrentAccountParam() || !username || !anchor) return
  archiveSuccessNotice.value = ''
  librarySaveItem.value = {
    kind: 'biz',
    title: String(title || '').slice(0, 200),
    source: { username, anchor },
  }
  libraryDialogOpen.value = true
}

const openMatterDialogWithPayload = ({ username, anchor, title, bizName, formattedTime, url }) => {
  if (suspended.value || !getCurrentAccountParam() || !username || !anchor) return
  archiveSuccessNotice.value = ''
  matterSaveTarget.value = {
    title: String(title || '').slice(0, 200),
    contextNote: buildContextNote({ bizName, formattedTime, url }),
    source: { username, anchor },
  }
  matterDialogOpen.value = true
}

const openLibraryDialogFromHit = (hit) => {
  openLibraryDialogWithPayload({
    username: hit.username,
    anchor: hit.anchor,
    title: hit.title,
  })
}

const openMatterDialogFromHit = (hit) => {
  openMatterDialogWithPayload({
    username: hit.username,
    anchor: hit.anchor,
    title: hit.title,
    bizName: hit.biz_name || hit.username,
    formattedTime: hit.formatted_time || formatTimestamp(hit.timestamp),
    url: hit.url || '',
  })
}

const openLibraryDialogForMessage = (msg, articleIndex = 0, subItem = null) => {
  const biz = selectedBizAccount.value
  if (!biz) return
  const anchor = articleIndex > 0
    ? (subItem?.anchor || subItemAnchor(msg, articleIndex))
    : (msg.anchor || subItemAnchor(msg, 0))
  const title = articleIndex > 0 ? (subItem?.title || msg.title) : msg.title
  openLibraryDialogWithPayload({
    username: biz.username,
    anchor,
    title,
  })
}

const openMatterDialogForMessage = (msg, articleIndex = 0, subItem = null) => {
  const biz = selectedBizAccount.value
  if (!biz) return
  const anchor = articleIndex > 0
    ? (subItem?.anchor || subItemAnchor(msg, articleIndex))
    : (msg.anchor || subItemAnchor(msg, 0))
  const title = articleIndex > 0 ? (subItem?.title || msg.title) : msg.title
  const url = articleIndex > 0 ? (subItem?.url || '') : (msg.url || '')
  const formattedTime = articleIndex > 0
    ? (subItem?.formatted_time || msg.formatted_time || formatTimestamp(msg.create_time))
    : (msg.formatted_time || formatTimestamp(msg.create_time))
  openMatterDialogWithPayload({
    username: biz.username,
    anchor,
    title,
    bizName: msg.biz_name || biz.name || biz.username,
    formattedTime,
    url,
  })
}

const closeLibraryDialog = () => {
  libraryDialogOpen.value = false
  librarySaveItem.value = null
}

const handleLibrarySaved = (saved) => {
  closeLibraryDialog()
  const label = saved?.title ? `「${saved.title}」` : '公众号条目'
  archiveSuccessNotice.value = `已将${label}存入本地资料夹。`
}

const closeMatterDialog = () => {
  matterDialogOpen.value = false
  matterSaveTarget.value = null
}

const handleMatterSaved = (saved) => {
  closeMatterDialog()
  const label = saved?.title ? `「${saved.title}」` : '公众号条目'
  archiveSuccessNotice.value = `已将${label}保存为事项。`
}

const handleScroll = (e) => {
  const target = e.target
  const remaining = target.scrollHeight - Math.abs(target.scrollTop) - target.clientHeight
  if (remaining < 240 && visibleMessageLimit.value < messages.value.length) {
    visibleMessageLimit.value = Math.min(messages.value.length, visibleMessageLimit.value + BIZ_VISIBLE_CARDS_STEP)
    return
  }
  if (remaining < 50) {
    loadMessages()
  }
}

const handleSearchScroll = (e) => {
  const target = e.target
  if (!target || visibleSearchLimit.value >= contentSearchItems.value.length) return
  if (target.scrollHeight - target.scrollTop - target.clientHeight < 120) {
    visibleSearchLimit.value = Math.min(contentSearchItems.value.length, visibleSearchLimit.value + BIZ_VISIBLE_HITS_STEP)
  }
}

const applySearchDestination = async (target) => {
  if (!target || suspended.value || activeDestinationTarget === target) return
  activeDestinationTarget = target
  if (!accounts.value.length && !loadingAccounts.value) {
    await fetchAccounts({ preserveSelection: false })
  }
  if (destination.target.value !== target || suspended.value) {
    if (activeDestinationTarget === target) activeDestinationTarget = null
    return
  }
  await jumpToBizItem(target, { searchDestinationOriginal: target })
}

watch(suspended, async (blocked, wasBlocked) => {
  if (blocked) {
    purgeAllViewState({ clearQuery: true })
    return
  }
  if (wasBlocked && !blocked && getCurrentAccountParam()) {
    await fetchAccounts({ preserveSelection: false })
    if (destination.target.value) {
      await applySearchDestination(destination.target.value)
    }
  }
}, { immediate: true, flush: 'sync' })

watch(selectedDbAccount, (next, prev) => {
  if (String(next || '').trim() === String(prev || '').trim()) return
  purgeAllViewState({ clearQuery: true })
  if (!String(next || '').trim() || suspended.value) return
  void (async () => {
    await fetchAccounts({ preserveSelection: false })
    if (destination.target.value) {
      await applySearchDestination(destination.target.value)
    }
  })()
}, { flush: 'sync' })

watch(() => destination.target.value, async (target) => {
  if (!target) {
    activeDestinationTarget = null
    return
  }
  if (suspended.value) return
  await applySearchDestination(target)
})

onMounted(async () => {
  if (suspended.value) return
  await chatAccountsStore.ensureLoaded()
  if (suspended.value) return
  if (!accounts.value.length && !loadingAccounts.value && getCurrentAccountParam()) {
    await fetchAccounts({ preserveSelection: false })
  }
  if (destination.target.value) {
    await applySearchDestination(destination.target.value)
  }
})

onUnmounted(() => {
  abortAccounts()
  abortMessages()
  abortSearch()
  accountsGeneration++
  messagesGeneration++
  searchGeneration++
  closeAllDialogs()
})
</script>

<style scoped>
/* v4 glass: shell gap + two floating islands; cards use bento, controls use key glass. */
.biz-workspace {
  --biz-hairline: color-mix(in srgb, var(--txt-3) 18%, transparent);
  --biz-danger: #b42318;
  --biz-warn: #8a5300;
  gap: 10px;
  padding: 10px;
  color: var(--txt-1);
  background: transparent; /* app.vue .theme-app-shell already paints --shell-bg */
}
html[data-theme='dark'] .biz-workspace {
  --biz-danger: #ff9b9b;
  --biz-warn: #f7d27a;
}

/* Keep sheen/grain pseudo layers under text nodes inside key-glass controls. */
.key-glass,
.key-send {
  isolation: isolate;
}
.key-glass::before,
.key-glass::after,
.key-send::before {
  z-index: -1;
}

.biz-hairline-b { border-bottom: 1px solid var(--biz-hairline); }
.biz-hairline-t { border-top: 1px solid var(--biz-hairline); }

.overflow-y-auto::-webkit-scrollbar {
  width: 5px;
}
.overflow-y-auto::-webkit-scrollbar-track {
  background: transparent;
}
.overflow-y-auto::-webkit-scrollbar-thumb {
  background-color: color-mix(in srgb, var(--txt-3) 32%, transparent);
  border-radius: 999px;
}

.biz-account-search {
  display: flex;
  align-items: center;
  min-height: 36px;
  padding: 0 6px;
  border-radius: 999px;
}
.biz-account-search :deep(.contact-search-input) {
  color: var(--txt-1);
}

.biz-account-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.biz-account-row {
  border-radius: 16px;
  transition: background-color 0.16s ease;
  content-visibility: auto;
  contain-intrinsic-size: auto 64px;
}
.biz-account-row:not(.biz-account-row--active):hover {
  background: color-mix(in srgb, var(--bento-bg) 70%, transparent);
}
.biz-account-row--pay {
  background: color-mix(in srgb, var(--track-bg) 70%, transparent);
}
.biz-account-row--active h3 {
  color: var(--accent);
  font-weight: 600;
}

.biz-avatar {
  border-radius: 12px;
  background: var(--track-bg);
}
.biz-avatar--fallback {
  color: #ffffff;
  background: var(--accent);
  box-shadow: 0 4px 10px color-mix(in srgb, var(--accent) 28%, transparent);
}

.biz-type-pill {
  padding: 1px 7px;
  border-radius: 999px;
  font-size: 10px;
  line-height: 1.5;
}
.biz-type-pill--service {
  color: var(--accent);
  background: color-mix(in srgb, var(--accent) 14%, transparent);
}
.biz-type-pill--official {
  color: #2f5fb3;
  background: rgba(64, 120, 220, 0.14);
}
.biz-type-pill--enterprise {
  color: var(--ai-accent);
  background: color-mix(in srgb, var(--ai-accent) 14%, transparent);
}
.biz-type-pill--unknown {
  color: var(--txt-3);
  background: var(--track-bg);
}
html[data-theme='dark'] .biz-type-pill--official {
  color: #a9c4f5;
  background: rgba(96, 133, 200, 0.22);
}

.biz-search-input {
  height: 36px;
  padding: 0 14px;
  border-radius: 999px;
  color: var(--txt-1);
  font-size: 13px;
  outline: none;
}
.biz-search-input::placeholder {
  color: var(--txt-3);
}
.biz-search-select {
  height: 36px;
  padding: 0 12px;
  border-radius: 999px;
  color: var(--txt-1);
  font-size: 12px;
}
.biz-search-input:focus-visible,
.biz-search-select:focus-visible,
.biz-action-btn:focus-visible,
.biz-card-action-btn:focus-visible,
.biz-export-button:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}
.biz-scope-toggle input {
  accent-color: var(--accent);
}

.biz-action-btn {
  height: 34px;
  padding: 0 14px;
  border-radius: 999px;
  color: var(--txt-1);
  font-size: 12px;
  cursor: pointer;
  white-space: nowrap;
}
.biz-action-btn:disabled,
.biz-card-action-btn:disabled {
  opacity: 0.55;
  cursor: default;
  transform: none;
}
.biz-action-btn--primary {
  color: #ffffff;
  font-weight: 600;
}

.biz-archive-notice {
  border: 1px solid color-mix(in srgb, var(--accent) 32%, transparent);
  border-radius: 12px;
  color: var(--accent);
  background: color-mix(in srgb, var(--accent) 12%, var(--bento-bg));
}
.biz-status-warn {
  color: var(--biz-warn);
}

.biz-search-hit-card {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 12px;
  border-radius: 15px;
  content-visibility: auto;
  contain-intrinsic-size: auto 84px;
}
.biz-search-hit-card--active {
  border-color: var(--accent);
  box-shadow: 0 0 0 1px var(--accent), 0 6px 18px color-mix(in srgb, var(--accent) 18%, transparent);
}

.biz-kind-pill {
  display: inline-block;
  font-size: 10px;
  padding: 1px 7px;
  border-radius: 999px;
  background: color-mix(in srgb, var(--accent) 14%, transparent);
  color: var(--accent);
  font-weight: 500;
}

.biz-card-action-btn {
  padding: 3px 10px;
  border-radius: 999px;
  color: var(--txt-1);
  font-size: 11px;
  line-height: 1.5;
  cursor: pointer;
  white-space: nowrap;
}
.biz-card-action-btn--primary {
  color: var(--accent);
  font-weight: 600;
}

.biz-card-slot {
  content-visibility: auto;
  contain-intrinsic-size: auto 420px;
}
.biz-card {
  border-radius: 18px;
  transition: box-shadow 0.2s ease, border-color 0.2s ease;
}
.biz-cover {
  background: var(--track-bg);
}
.biz-subcard {
  transition: background-color 0.16s ease;
}
.biz-subcard:hover {
  background: color-mix(in srgb, var(--track-bg) 55%, transparent);
}
.biz-subcard-thumb {
  border-radius: 10px;
  border: 1px solid var(--bento-border);
}
.biz-inset {
  border-radius: 12px;
  background: var(--track-bg);
}
.biz-link {
  color: var(--accent);
}
.biz-merchant-fallback {
  color: var(--accent);
  background: color-mix(in srgb, var(--accent) 16%, transparent);
}

.biz-item-highlighted {
  border-color: var(--accent);
  box-shadow: 0 0 0 2px var(--accent), 0 8px 22px color-mix(in srgb, var(--accent) 22%, transparent);
  background-color: color-mix(in srgb, var(--accent) 8%, var(--bento-bg));
}

.biz-export-button {
  display: grid;
  width: 34px;
  height: 34px;
  flex: 0 0 34px;
  place-items: center;
  border-radius: 999px;
  color: var(--txt-2);
  cursor: pointer;
  font-size: 13px;
}
.biz-export-button:hover {
  color: var(--accent);
}

/* Avoid live backdrop-filter and glass sheen/grain pseudo-layers on controls inside scrollable cards/lists and headers. */
.biz-card .key-glass,
.biz-search-hit-card .key-glass,
.biz-account-list .key-glass,
.biz-thread-header .key-glass,
.biz-search-bar .key-glass,
.biz-search-bar .key-send {
  -webkit-backdrop-filter: none;
  backdrop-filter: none;
  isolation: auto;
}
.biz-card .key-glass:not(.key-glass-accent),
.biz-search-hit-card .key-glass:not(.key-glass-accent),
.biz-account-list .key-glass:not(.key-glass-accent),
.biz-thread-header .key-glass:not(.key-glass-accent),
.biz-search-bar .key-glass:not(.key-glass-accent) {
  background: var(--bento-bg);
}
.biz-card .key-glass::before,
.biz-card .key-glass::after,
.biz-search-hit-card .key-glass::before,
.biz-search-hit-card .key-glass::after,
.biz-account-list .key-glass::before,
.biz-account-list .key-glass::after,
.biz-thread-header .key-glass::before,
.biz-thread-header .key-glass::after,
.biz-search-bar .key-glass::before,
.biz-search-bar .key-glass::after {
  display: none;
}
.biz-cover--empty {
  background: var(--track-bg);
}
.biz-workspace .privacy-blur,
.biz-workspace :deep(.privacy-blur) {
  transition: none;
}
</style>
