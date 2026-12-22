<template>
    <transition name="sidebar-slide">
      <div v-if="timeSidebarOpen" class="time-sidebar">
        <div class="time-sidebar-header">
          <div class="time-sidebar-title">
            <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8 7V3m8 4V3M3 11h18" />
              <rect x="4" y="5" width="16" height="16" rx="2" ry="2" stroke-width="2" />
            </svg>
            <span>按日期定位</span>
          </div>
          <button
            type="button"
            class="time-sidebar-close"
            @click="closeTimeSidebar"
            title="关闭 (Esc)"
          >
            <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
        </div>

        <div class="time-sidebar-body">
          <div class="calendar-header">
            <button
              type="button"
              class="calendar-nav-btn"
              title="上个月"
              @click="prevTimeSidebarMonth"
            >
              <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 19l-7-7 7-7" />
              </svg>
            </button>
            <div class="calendar-month-label calendar-month-label-selects">
              <select
                v-model.number="timeSidebarYear"
                class="calendar-ym-select"
                title="选择年份"
                @change="onTimeSidebarYearMonthChange"
              >
                <option v-for="y in timeSidebarYearOptions" :key="y" :value="y">
                  {{ y }}年
                </option>
              </select>
              <select
                v-model.number="timeSidebarMonth"
                class="calendar-ym-select"
                title="选择月份"
                @change="onTimeSidebarYearMonthChange"
              >
                <option v-for="mm in 12" :key="mm" :value="mm">
                  {{ mm }}月
                </option>
              </select>
            </div>
            <button
              type="button"
              class="calendar-nav-btn"
              title="下个月"
              @click="nextTimeSidebarMonth"
            >
              <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 5l7 7-7 7" />
              </svg>
            </button>
          </div>

          <div v-if="timeSidebarError" class="time-sidebar-status time-sidebar-status-error" role="status">
            <ErrorNotice :message="timeSidebarError" compact />
            <button type="button" class="mt-2 rounded border border-current px-2 py-1" @click="retryTimeSidebarMonth">重试</button>
          </div>
          <div v-else class="time-sidebar-status">
            <span v-if="timeSidebarLoading">加载中...</span>
            <span v-else-if="timeSidebarReady">本月 {{ timeSidebarTotal }} 条消息，{{ timeSidebarActiveDays }} 天有聊天</span>
            <span v-else>尚未完成统计</span>
          </div>

          <div class="calendar-weekdays">
            <div v-for="w in timeSidebarWeekdays" :key="w" class="calendar-weekday">{{ w }}</div>
          </div>

          <div class="calendar-grid">
            <button
              v-for="cell in timeSidebarCalendarCells"
              :key="cell.key"
              type="button"
              class="calendar-day"
              :class="cell.className"
              :style="cell.style"
              :disabled="cell.disabled"
              :title="cell.title"
              @click="onTimeSidebarDayClick(cell)"
            >
              <span v-if="cell.day" class="calendar-day-number">{{ cell.day }}</span>
              <span v-if="cell.day" class="calendar-day-count">{{ cell.countText }}</span>
            </button>
          </div>

          <div class="time-sidebar-actions">
            <button
              type="button"
              class="time-sidebar-action-btn"
              :disabled="timeSidebarLoading || !selectedContact || isLoadingMessages"
              @click="jumpToConversationFirst"
              title="定位到会话最早消息附近"
            >
              跳转到顶部
            </button>
          </div>
        </div>
      </div>
    </transition>

    <!-- 右侧搜索侧边栏 -->
    <transition name="sidebar-slide">
      <div v-if="messageSearchOpen" class="search-sidebar">
          <!-- 侧边栏头部 -->
          <div class="search-sidebar-header">
            <div class="search-sidebar-title">
              <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z"/>
              </svg>
              <span>搜索聊天记录</span>
            </div>
            <button
              type="button"
              class="search-sidebar-close"
              @click="closeMessageSearch('close-button')"
              title="关闭搜索 (Esc)"
            >
              <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12"/>
              </svg>
            </button>
          </div>

          <!-- 搜索输入区域（整合所有筛选条件） -->
          <div class="search-sidebar-input-section">
            <div v-if="selectedContact" class="mb-2 flex flex-wrap items-center gap-2 text-xs" role="group" aria-label="浏览本会话">
              <span>浏览本会话</span>
              <button type="button" class="search-session-type-btn" :disabled="isLoadingMessages" @click="toggleTimeSidebar">按日期定位</button>
              <select
                v-model="messageTypeFilter"
                class="message-filter-select"
                aria-label="筛选本会话消息类型"
                :disabled="isLoadingMessages || searchContext.active"
                :title="searchContext.active ? '上下文模式下暂不可筛选' : '筛选本会话消息类型'"
              >
                <option v-for="opt in messageTypeFilterOptions" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
              </select>
            </div>
            <div class="search-session-type-row" role="group" aria-label="搜索方式">
              <button type="button" class="search-session-type-btn" :class="{'search-session-type-btn-active':messageSearchMode==='keyword'}" @click="changeSearchMode('keyword')">关键词</button>
              <button type="button" class="search-session-type-btn" :class="{'search-session-type-btn-active':messageSearchMode==='hybrid'}" @click="changeSearchMode('hybrid')">智能搜索</button>
              <button type="button" class="search-session-type-btn" @click="openLocalSearchSettings">本地检索设置</button>
            </div>
            <p v-if="messageSearchCoverage" class="px-1 py-2 text-[11px] text-[var(--app-text-secondary)]" role="status">{{ messageSearchCoverage }}</p>
            <!-- 第一行：范围 + 输入框 + 搜索按钮 -->
            <div class="search-input-combined" :class="{ 'search-input-combined-focused': searchInputFocused }">
              <!-- 左侧：范围切换 -->
              <div class="search-scope-inline">
                <button
                  type="button"
                  class="scope-inline-btn"
                  :class="{ 'scope-inline-btn-active': messageSearchScope === 'conversation' }"
                  :disabled="!selectedContact"
                  @click="messageSearchScope = 'conversation'"
                  title="当前会话"
                >
                  当前
                </button>
                <span class="scope-inline-divider">/</span>
                <button
                  type="button"
                  class="scope-inline-btn"
                  :class="{ 'scope-inline-btn-active': messageSearchScope === 'global' }"
                  @click="messageSearchScope = 'global'"
                  title="全部会话"
                >
                  全部
                </button>
              </div>

              <!-- 中间：搜索输入框 -->
              <input
                ref="messageSearchInputRef"
                v-model="messageSearchQuery"
                type="text"
                :placeholder="messageSearchMode === 'hybrid' ? '输入关键词或描述...' : '关键词可留空，按类型浏览...'"
                class="search-input-inline"
                :class="{ 'privacy-blur': privacyMode }"
                @focus="searchInputFocused = true"
                @blur="searchInputFocused = false"
                @keydown.enter.exact="onMessageSearchInputEnter($event, false)"
                @keydown.enter.shift="onMessageSearchInputEnter($event, true)"
                @keydown.escape="onMessageSearchInputEscape($event)"
              />

              <!-- 清除按钮 -->
                <button
                  v-if="messageSearchQuery"
                  type="button"
                  class="search-clear-inline"
                  @click="messageSearchQuery = ''; runMessageSearch({ reset: true, source: 'clear-button' })"
                >
                <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12"/>
                </svg>
              </button>

              <!-- 搜索按钮 -->
              <button
                type="button"
                class="search-btn-inline"
                :disabled="messageSearchLoading"
                @click="runMessageSearch({ reset: true, source: 'search-button' })"
              >
                <svg v-if="messageSearchLoading" class="animate-spin w-4 h-4" fill="none" viewBox="0 0 24 24">
                  <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle>
                  <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"></path>
                </svg>
                <svg v-else class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z"/>
                </svg>
              </button>
            </div>

            <div class="search-filters-row">
              <select v-model="messageSearchRenderType" class="search-filter-select w-full" aria-label="搜索消息类型">
                <option v-for="type in messageTypeFilterOptions" :key="type.value" :value="type.value === 'all' ? '' : type.value">{{ type.label }}</option>
              </select>
            </div>
            <!-- 第二行：筛选条件 -->
            <div class="search-filters-row">
              <!-- 时间范围 -->
              <select
                v-model="messageSearchRangeDays"
                class="search-filter-select search-filter-select-time"
                title="时间范围"
              >
                <option value="">不限时间</option>
                <option value="1">最近24小时</option>
                <option value="3">最近3天</option>
                <option value="7">最近7天</option>
                <option value="30">最近30天</option>
                <option value="90">最近3个月</option>
                <option value="180">最近半年</option>
                <option value="365">最近1年</option>
                <option v-if="Number(messageSearchRangeDays) > 0 && !['1','3','7','30','90','180','365'].includes(messageSearchRangeDays)" :value="messageSearchRangeDays">最近{{ messageSearchRangeDays }}天</option>
                <option value="custom">自定义...</option>
              </select>

              <!-- 发送者筛选 -->
              <div ref="messageSearchSenderDropdownRef" class="relative flex-1">
                <button
                  type="button"
                  class="search-filter-select w-full flex items-center justify-between gap-1 disabled:opacity-60 disabled:cursor-not-allowed"
                  title="按发送者筛选"
                  :disabled="messageSearchSenderDisabled"
                  @mousedown.stop
                  @click.stop.prevent="toggleMessageSearchSenderDropdown"
                >
                    <span class="flex items-center gap-1 min-w-0">
                      <span class="w-4 h-4 rounded overflow-hidden bg-gray-200 flex-shrink-0" :class="{ 'privacy-blur': privacyMode }">
                        <img
                          v-if="messageSearchSelectedSenderInfo?.avatar"
                          :src="messageSearchSelectedSenderInfo.avatar"
                          alt=""
                          class="w-full h-full object-cover"
                        />
                        <span v-else class="w-full h-full flex items-center justify-center text-[9px] text-gray-500">
                          {{ messageSearchSelectedSenderInitial }}
                        </span>
                      </span>
                      <span class="truncate" :class="{ 'privacy-blur': privacyMode }">{{ messageSearchSenderLabel }}</span>
                    </span>
                    <svg class="w-3.5 h-3.5 text-gray-400 flex-shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7"/>
                    </svg>
                  </button>

                <div
                  v-if="messageSearchSenderDropdownOpen"
                  class="chat-overlay-dropdown absolute left-0 right-0 mt-1 rounded-md z-50 overflow-hidden"
                >
                  <div class="p-2 border-b border-gray-100">
                    <input
                      ref="messageSearchSenderDropdownInputRef"
                      v-model="messageSearchSenderDropdownQuery"
                      type="text"
                      placeholder="搜索发送者"
                      class="w-full text-xs px-2 py-1.5 bg-gray-50 border border-gray-200 rounded-md outline-none focus:border-[#03C160] focus:ring-1 focus:ring-[#03C160]/20"
                      :class="{ 'privacy-blur': privacyMode }"
                    />
                  </div>

                  <div class="max-h-64 overflow-y-auto">
                    <button
                      type="button"
                      class="chat-overlay-option w-full flex items-center gap-2 px-2 py-1.5 text-left text-xs"
                      :class="!messageSearchSender ? 'chat-overlay-option--active' : ''"
                      @mousedown.stop
                      @click.stop.prevent="selectMessageSearchSender('')"
                    >
                      <span class="w-6 h-6 rounded-md overflow-hidden bg-gray-200 flex-shrink-0 flex items-center justify-center text-[10px] text-gray-500">
                        全
                      </span>
                      <span class="truncate">不限发送者</span>
                    </button>

                    <div v-if="messageSearchSenderLoading" class="px-2 py-3 text-xs text-gray-500">
                      加载中...
                    </div>
                    <ErrorNotice v-else-if="messageSearchSenderError" :message="messageSearchSenderError" compact class="px-2 py-3 text-xs text-red-500" />
                    <div v-else-if="filteredMessageSearchSenderOptions.length === 0" class="px-2 py-3 text-xs text-gray-500">
                      暂无发送者
                    </div>
                    <template v-else>
                      <button
                        v-for="s in filteredMessageSearchSenderOptions"
                        :key="s.username"
                        type="button"
                        class="chat-overlay-option w-full flex items-center gap-2 px-2 py-1.5 text-left text-xs"
                        :class="messageSearchSender === s.username ? 'chat-overlay-option--active' : ''"
                        @mousedown.stop
                        @click.stop.prevent="selectMessageSearchSender(s.username)"
                      >
                        <div class="w-6 h-6 rounded-md overflow-hidden bg-gray-300 flex-shrink-0" :class="{ 'privacy-blur': privacyMode }">
                          <img v-if="s.avatar" :src="s.avatar" :alt="(s.displayName || s.username) + '头像'" class="w-full h-full object-cover" />
                          <div v-else class="w-full h-full flex items-center justify-center text-white text-[10px] font-bold" style="background-color: #6B7280">
                            {{ String(s.displayName || s.username || '').charAt(0) }}
                          </div>
                        </div>
                        <div class="min-w-0 flex-1" :class="{ 'privacy-blur': privacyMode }">
                          <div class="truncate text-gray-800">{{ s.displayName || s.username }}</div>
                          <div class="truncate text-[10px] text-gray-400">{{ s.username }}</div>
                        </div>
                        <div class="text-[10px] text-gray-400 flex-shrink-0">{{ formatCount(s.count) }}</div>
                      </button>
                    </template>
                  </div>
                </div>
              </div>
            </div>

            <!-- 会话类型（仅全局搜索） -->
            <div v-if="messageSearchScope === 'global'" class="search-session-type-row">
              <button
                type="button"
                class="search-session-type-btn"
                :class="{ 'search-session-type-btn-active': !String(messageSearchSessionType || '').trim() }"
                @click="messageSearchSessionType = ''"
              >
                全部
              </button>
              <button
                type="button"
                class="search-session-type-btn"
                :class="{ 'search-session-type-btn-active': String(messageSearchSessionType || '') === 'group' }"
                @click="messageSearchSessionType = 'group'"
              >
                群聊
              </button>
              <button
                type="button"
                class="search-session-type-btn"
                :class="{ 'search-session-type-btn-active': String(messageSearchSessionType || '') === 'single' }"
                @click="messageSearchSessionType = 'single'"
              >
                单聊
              </button>
            </div>

            <!-- 自定义时间范围（当选择自定义时显示） -->
            <div v-if="messageSearchRangeDays === 'custom'" class="search-custom-date-row">
              <input
                v-model="messageSearchStartDate"
                type="date"
                class="search-date-input"
                title="开始日期"
              />
              <span class="search-date-separator">至</span>
              <input
                v-model="messageSearchEndDate"
                type="date"
                class="search-date-input"
                title="结束日期"
              />
            </div>
          </div>

          <!-- 搜索历史 -->
          <AsyncSavedSearches :account="selectedAccount" :range-days="messageSearchRangeDays" :get-criteria="getSavedSearchCriteria" :apply-criteria="applySavedSearch" />
          <p v-if="savedSearchFixedBounds && (savedSearchFixedBounds.start_time !== null || savedSearchFixedBounds.end_time !== null)" class="mx-3 my-1 text-xs text-[var(--app-text-secondary)]">已应用保存时的固定起止时间；修改日期后按所选日期搜索。</p>
          <div v-if="!messageSearchHasCriteria && searchHistory.length > 0" class="search-sidebar-history">
            <div class="sidebar-section-header">
              <span class="sidebar-section-title">搜索历史</span>
              <button type="button" class="sidebar-clear-btn" @click="clearSearchHistory">清空</button>
            </div>
            <div class="sidebar-history-list">
              <button
                v-for="(item, idx) in searchHistory"
                :key="idx"
                type="button"
                class="sidebar-history-item"
                :class="{ 'privacy-blur': privacyMode }"
                @click="applySearchHistory(item)"
              >
                <svg class="w-3.5 h-3.5 text-gray-400 flex-shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 8v4l3 3m6-3a9 9 0 11-18 0 9 9 0 0118 0z"/>
                </svg>
                <span class="truncate">{{ item }}</span>
              </button>
            </div>
          </div>

          <!-- 搜索状态 -->
          <div class="search-sidebar-status">
            <ErrorNotice v-if="messageSearchError" :message="messageSearchError" compact class="sidebar-status-error" />
            <div v-else-if="messageSearchHasCriteria" class="sidebar-status-info">
              <div class="flex items-center justify-between gap-2">
                <div class="min-w-0">
                  <template v-if="messageSearchBackendStatus === 'index_building'">
                    正在建立索引
                    <span v-if="messageSearchIndexProgressText" class="sidebar-status-detail">（{{ messageSearchIndexProgressText }}）</span>
                  </template>
                  <template v-else>
                    {{ messageSearchMode === 'hybrid' ? '召回' : '找到' }} <strong>{{ messageSearchTotal }}</strong> {{ messageSearchMode === 'hybrid' ? '条相关候选' : '条结果' }}
                  </template>
                </div>
                <button
                  type="button"
                  class="sidebar-index-btn"
                  :disabled="messageSearchIndexActionDisabled"
                  @click="onMessageSearchIndexAction"
                >
                  {{ messageSearchIndexActionText }}
                </button>
              </div>
              <div v-if="messageSearchBackendStatus !== 'index_building' && messageSearchIndexText" class="sidebar-status-detail mt-0.5">
                {{ messageSearchIndexText }}
              </div>
              <button v-if="minutesSearchCount" type="button" class="sidebar-index-btn mt-1.5" @click="$emit('open-search-minutes')">
                生成已加载的前 {{ minutesSearchCount }} 条结果纪要
              </button>
            </div>
          </div>

          <!-- 搜索结果列表 -->
          <div class="search-sidebar-results">
            <div v-if="messageSearchResults.length" class="sidebar-results-list">
              <div
                v-for="(hit, idx) in messageSearchResults"
                :key="hit.id + ':' + idx"
                class="sidebar-result-card"
                :class="{ 'sidebar-result-card-selected': idx === messageSearchSelectedIndex }"
                @pointerdown="onSearchHitPointerDown(hit, idx, $event)"
                @click.capture="onSearchHitClickCapture(hit, idx, $event)"
                @click="onSearchHitClick(hit, idx, $event)"
              >
                <div class="sidebar-result-row">
                  <div class="sidebar-result-avatar" :class="{ 'privacy-blur': isSearchHitBlurred(hit) }">
                    <img
                      v-if="getMessageSearchHitAvatarUrl(hit)"
                      :src="getMessageSearchHitAvatarUrl(hit)"
                      :alt="getMessageSearchHitAvatarAlt(hit)"
                      class="w-full h-full object-cover"
                    />
                    <div v-else class="sidebar-result-avatar-fallback">
                      {{ getMessageSearchHitAvatarInitial(hit) }}
                    </div>
                  </div>
                  <div class="sidebar-result-body" :class="{ 'privacy-blur': isSearchHitBlurred(hit) }">
                    <div class="sidebar-result-header">
                      <span v-if="messageSearchScope === 'global'" class="sidebar-result-contact">
                        {{ hit.conversationName || hit.username }}
                      </span>
                      <span class="sidebar-result-time">{{ formatMessageFullTime(hit.createTime) }}</span>
                    </div>
                    <button
                      v-if="hit.senderUsername"
                      type="button"
                      class="sidebar-result-sender sidebar-result-sender-clickable"
                      title="按此发送者筛选"
                      @mousedown.stop
                      @click.stop.prevent="onSearchResultSenderClick(hit, $event)"
                    >
                      {{ hit.senderDisplayName || hit.senderUsername || (hit.isSent ? '我' : '') }}
                    </button>
                    <div v-else class="sidebar-result-sender">
                      {{ hit.isSent ? '我' : '' }}
                    </div>
                    <div v-if="hit.matchMethods?.includes('semantic')" class="sidebar-result-content">{{ hit.snippet || hit.content || hit.title || '' }}</div>
                    <div v-else class="sidebar-result-content" v-html="highlightKeyword(hit.snippet || hit.content || hit.title || '', messageSearchQuery)"></div>
                    <span v-if="hit.matchMethods" class="text-[10px] text-[var(--app-accent)]">{{ hit.matchMethods.includes('semantic') ? (hit.matchMethods.includes('keyword') ? '关键词＋语义匹配' : '语义相关（按意思找到）') : '关键词匹配' }}</span>
                  </div>
                </div>
              </div>

              <!-- 加载更多 -->
              <div v-if="messageSearchHasMore" class="sidebar-load-more">
                <button
                  type="button"
                  class="sidebar-load-more-btn"
                  :disabled="messageSearchLoading"
                  @click="loadMoreSearchResults"
                >
                  {{ messageSearchLoading ? '加载中...' : '加载更多' }}
                </button>
              </div>
            </div>

            <!-- 索引构建中 -->
            <div v-else-if="messageSearchHasCriteria && !messageSearchLoading && !messageSearchError && messageSearchBackendStatus === 'index_building'" class="sidebar-empty-state">
              <svg class="sidebar-empty-icon" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M12 8v4l3 3m6-3a9 9 0 11-18 0 9 9 0 0118 0z"/>
              </svg>
              <div class="sidebar-empty-text">正在建立搜索索引</div>
              <div class="sidebar-empty-hint">首次建立索引会花一些时间，完成后会自动开始搜索</div>
              <div v-if="messageSearchIndexProgressText" class="sidebar-empty-hint mt-1">{{ messageSearchIndexProgressText }}</div>
            </div>

            <!-- 空状态 -->
            <div v-else-if="messageSearchHasCriteria && !messageSearchLoading && !messageSearchError && messageSearchBackendStatus !== 'index_building' && messageSearchTotal === 0" class="sidebar-empty-state">
              <svg class="sidebar-empty-icon" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M9.172 16.172a4 4 0 015.656 0M9 10h.01M15 10h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z"/>
              </svg>
              <div class="sidebar-empty-text">未找到相关消息</div>
              <div class="sidebar-empty-hint">尝试调整关键词或过滤条件</div>
            </div>

            <!-- 初始提示 -->
            <div v-else-if="!messageSearchHasCriteria && !searchHistory.length" class="sidebar-initial-state">
              <svg class="sidebar-initial-icon" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z"/>
              </svg>
              <div class="sidebar-initial-text">输入关键词，或选择消息类型浏览</div>
              <div class="sidebar-initial-hint">
                <kbd>Enter</kbd> 下一条 · <kbd>Shift+Enter</kbd> 上一条
              </div>
            </div>
          </div>
        </div>
      </transition>

    <!-- 图片预览弹窗 (全局固定定位) -->
    <div v-if="previewImageUrl || previewStatus"
      class="fixed inset-0 z-[13000] bg-black/90 flex items-center justify-center cursor-zoom-out overflow-hidden"
      title="滚轮缩放图片，双击重置"
      @click="closeImagePreview"
      @wheel.prevent.stop="onPreviewImageWheel"
    >
      <div
        class="relative max-w-[96vw] max-h-[96vh] flex items-center justify-center cursor-default"
        @click.stop
      >
        <p v-if="previewStatus" role="status" class="text-sm text-white">{{ previewStatus }}</p>
        <img
          v-else
          :src="previewImageUrl"
          alt="预览"
          class="max-w-[90vw] max-h-[90vh] object-contain select-none transition-transform duration-100 ease-out"
          :style="previewImageTransformStyle"
          draggable="false"
          @dblclick.stop="resetPreviewImageTransform"
        >
      </div>

      <button
        v-if="canSwitchPreviewImage"
        type="button"
        class="absolute left-4 top-1/2 flex h-12 w-12 -translate-y-1/2 items-center justify-center rounded-full bg-black/35 text-white/85 shadow-lg transition hover:bg-black/55 hover:text-white"
        title="上一张"
        @click.stop="showPrevPreviewImage"
      >
        <svg class="h-7 w-7" fill="none" stroke="currentColor" viewBox="0 0 24 24">
          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 19l-7-7 7-7" />
        </svg>
      </button>

      <button
        v-if="canSwitchPreviewImage"
        type="button"
        class="absolute right-4 top-1/2 flex h-12 w-12 -translate-y-1/2 items-center justify-center rounded-full bg-black/35 text-white/85 shadow-lg transition hover:bg-black/55 hover:text-white"
        title="下一张"
        @click.stop="showNextPreviewImage"
      >
        <svg class="h-7 w-7" fill="none" stroke="currentColor" viewBox="0 0 24 24">
          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 5l7 7-7 7" />
        </svg>
      </button>

      <div
        class="absolute top-4 left-1/2 -translate-x-1/2 flex w-max max-w-[96vw] flex-wrap justify-center items-center gap-1 rounded-2xl bg-black/70 px-2 py-1.5 text-white/90 shadow-lg"
        @click.stop
      >
        <span
          v-if="previewImageCounterText"
          class="min-w-[48px] px-2 text-center text-[12px] tabular-nums text-white/80"
        >
          {{ previewImageCounterText }}
        </span>
        <span
          v-if="previewQualityLabel"
          data-testid="lightbox-image-quality"
          class="rounded-full bg-white/15 px-2 py-0.5 text-[11px] text-white/95"
        >
          {{ previewQualityLabel }}
        </span>
        <div v-if="previewImageCounterText || previewQualityLabel" class="mx-1 h-5 w-px bg-white/20"></div>
        <button
          type="button"
          class="rounded-full px-2.5 py-1 text-[13px] hover:bg-white/15 transition-colors disabled:opacity-40"
          :disabled="previewImageScale <= 0.201"
          title="缩小（也可向下滚轮）"
          @click="zoomPreviewImageOut"
        >
          -
        </button>
        <button
          type="button"
          class="min-w-[56px] rounded-full px-2.5 py-1 text-[12px] tabular-nums hover:bg-white/15 transition-colors"
          title="重置缩放和旋转（也可双击图片）"
          @click="resetPreviewImageTransform"
        >
          {{ previewImageScaleText }}
        </button>
        <button
          type="button"
          class="rounded-full px-2.5 py-1 text-[13px] hover:bg-white/15 transition-colors disabled:opacity-40"
          :disabled="previewImageScale >= 7.999"
          title="放大（也可向上滚轮）"
          @click="zoomPreviewImageIn"
        >
          +
        </button>
        <div class="mx-1 h-5 w-px bg-white/20"></div>
        <button
          type="button"
          class="rounded-full p-1.5 hover:bg-white/15 transition-colors"
          title="逆时针旋转"
          @click="rotatePreviewImageLeft"
        >
          <svg class="w-4 h-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M4 7v6h6" />
            <path d="M5.6 13A7 7 0 1 0 8 5.1" />
          </svg>
        </button>
        <button
          type="button"
          class="rounded-full p-1.5 hover:bg-white/15 transition-colors"
          title="顺时针旋转"
          @click="rotatePreviewImageRight"
        >
          <svg class="w-4 h-4 scale-x-[-1]" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M4 7v6h6" />
            <path d="M5.6 13A7 7 0 1 0 8 5.1" />
          </svg>
        </button>
        <div class="mx-1 h-5 w-px bg-white/20"></div>
        <button
          type="button"
          data-testid="lightbox-copy-image"
          class="rounded-full px-2.5 py-1 text-[12px] hover:bg-white/15 transition-colors disabled:opacity-40"
          :disabled="mediaActionBusy || !previewImageUrl"
          title="复制图片到剪贴板"
          @click="onLightboxCopyImageClick"
        >
          复制图片
        </button>
        <button
          type="button"
          data-testid="lightbox-save-image"
          class="rounded-full px-2.5 py-1 text-[12px] hover:bg-white/15 transition-colors disabled:opacity-40"
          :disabled="mediaActionBusy || !previewImageUrl"
          title="将图片另存到本地"
          @click="onLightboxSaveImageClick"
        >
          {{ previewSaveLabel }}
        </button>
        <template v-if="canOpenMediaPreviewWindow">
          <div class="mx-1 h-5 w-px bg-white/20"></div>
          <button
            type="button"
            data-testid="lightbox-open-media-window"
            class="rounded-full px-2.5 py-1 text-[12px] hover:bg-white/15 transition-colors disabled:opacity-40"
            :disabled="mediaPreviewPopoutBusy || !previewImageItems?.length"
            title="在独立桌面窗口中打开以便对照聊天阅读"
            @click="onOpenMediaPreviewWindow('image')"
          >
            {{ mediaPreviewPopoutBusy ? '打开中...' : '独立窗口打开' }}
          </button>
        </template>
      </div>

      <div
        v-if="mediaActionNotice"
        role="status"
        aria-live="polite"
        data-testid="lightbox-media-notice"
        class="absolute bottom-6 left-1/2 -translate-x-1/2 rounded-full bg-black/70 px-3.5 py-1.5 text-xs text-white shadow-lg"
        @click.stop
      >
        {{ mediaActionNotice }}
      </div>

      <button 
        class="absolute top-4 right-4 text-white/80 hover:text-white p-2 rounded-full bg-black/30 hover:bg-black/50 transition-colors"
        @click="closeImagePreview">
        <svg class="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24">
          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12"/>
        </svg>
      </button>
    </div>

    <!-- 视频预览弹窗 (全局固定定位) -->
    <div
      v-if="previewVideoUrl"
      class="fixed inset-0 z-[13000] bg-black/90 flex items-center justify-center"
      @click="closeVideoPreview"
    >
      <div class="relative max-w-[92vw] max-h-[92vh] flex flex-col items-center overflow-y-auto" @click.stop>
        <video
          :key="previewVideoUrl"
          :src="previewVideoUrl"
          :poster="previewVideoPosterUrl"
          class="min-h-0 max-w-[90vw] max-h-[90vh] shrink object-contain"
          controls
          autoplay
          playsinline
          @loadedmetadata="onPreviewVideoReady"
          @loadeddata="onPreviewVideoReady"
          @canplay="onPreviewVideoReady"
          @error="onPreviewVideoError"
        ></video>
        <ErrorNotice
          v-if="previewVideoError"
          :message="previewVideoError"
          compact
          class="mt-3 shrink-0 text-xs text-red-200 text-center max-w-[90vw]"
        />
        <div
          v-if="canGenerateVideoPreview || previewVideoGenerating || previewVideoNotice"
          class="mt-3 max-w-[90vw] shrink-0 rounded-[10px] border border-[var(--chat-input-border)] bg-[var(--chat-input-bg)] px-4 py-3 text-sm text-[var(--app-text-primary)]"
          @click.stop
        >
          <p v-if="previewVideoNotice" role="status" aria-live="polite">{{ previewVideoNotice }}</p>
          <p class="mt-1 text-xs text-[var(--app-text-secondary)]">仅生成本地播放副本，原视频保持不变。</p>
          <button
            v-if="canGenerateVideoPreview"
            type="button"
            data-action="generate-video-preview"
            class="mt-3 rounded-[10px] bg-[var(--chat-accent)] px-3 py-2 text-[var(--chat-input-bg)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--chat-accent)]"
            @click="generateVideoPreview"
          >生成本地预览</button>
          <button
            v-if="previewVideoGenerating"
            type="button"
            data-action="cancel-video-preview"
            class="mt-3 rounded-[10px] border border-[var(--chat-input-border)] px-3 py-2 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--chat-accent)]"
            @click="cancelVideoPreviewGeneration"
          >取消生成</button>
        </div>
      </div>
      <div
        v-if="canOpenMediaPreviewWindow"
        class="absolute top-4 left-1/2 -translate-x-1/2 flex items-center gap-1 rounded-2xl bg-black/70 px-2.5 py-1.5 text-white/90 shadow-lg"
        @click.stop
      >
        <button
          type="button"
          data-testid="video-preview-open-media-window"
          class="rounded-full px-2.5 py-1 text-[12px] hover:bg-white/15 transition-colors disabled:opacity-40"
          :disabled="mediaPreviewPopoutBusy || !previewVideoUrl"
          title="在独立桌面窗口中播放以便对照聊天阅读"
          @click="onOpenMediaPreviewWindow('video')"
        >
          {{ mediaPreviewPopoutBusy ? '打开中...' : '独立窗口打开' }}
        </button>
      </div>
      <button
        class="absolute top-4 right-4 text-white/80 hover:text-white p-2 rounded-full bg-black/30 hover:bg-black/50 transition-colors"
        @click.stop="closeVideoPreview"
      >
        <svg class="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24">
          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12"/>
        </svg>
      </button>
    </div>

    <AsyncChatHistoryFloatingWindows v-if="Array.isArray(floatingWindows) && floatingWindows.length > 0" :state="state" />

    <div
      v-if="chatHistoryModalVisible"
      class="chat-history-modal-overlay fixed inset-0 z-50 bg-black/40 flex items-center justify-center"
      @click="closeChatHistoryModal"
    >
      <div
        class="chat-history-modal-panel w-[92vw] max-w-[560px] max-h-[80vh] rounded-xl shadow-xl overflow-hidden flex flex-col"
        @click.stop
      >
        <div class="chat-history-modal-header px-4 py-3 border-b flex items-center justify-between">
          <div class="flex items-center gap-2 min-w-0">
            <button
              v-if="chatHistoryModalStack.length"
              type="button"
              class="chat-history-modal-icon-btn p-2 rounded flex-shrink-0"
              @click="goBackChatHistoryModal"
              aria-label="返回"
              title="返回"
            >
              <svg class="chat-history-modal-icon w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 19l-7-7 7-7" />
              </svg>
            </button>
            <div class="chat-history-modal-title text-sm truncate">{{ chatHistoryModalTitle || '聊天记录' }}</div>
          </div>
          <button
            type="button"
            class="chat-history-modal-icon-btn p-2 rounded"
            @click="closeChatHistoryModal"
            aria-label="关闭"
            title="关闭"
          >
            <svg class="chat-history-modal-icon w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12"/>
            </svg>
          </button>
        </div>

        <ChatHistoryToolbar
          :keyword="modalForwardKeyword"
          :sender="modalForwardSender"
          :senders="modalForwardSenders"
          :total-count="modalForwardFilterResult.totalCount"
          :nested-count="modalForwardFilterResult.nestedCount"
          :has-filter="modalForwardFilterResult.hasFilter"
          :matched-count="modalForwardFilterResult.matchedCount"
          :active-match-index="modalForwardActiveMatchIndex"
          :privacy-mode="modalIsPrivacyMode"
          :can-popout="canOpenModalForwardPopout"
          :popout-busy="modalForwardPopoutBusy"
          @update:keyword="onModalForwardKeywordChange"
          @update:sender="onModalForwardSenderChange"
          @prev-match="stepModalForwardMatch(-1)"
          @next-match="stepModalForwardMatch(1)"
          @clear-filter="clearModalForwardFilter"
          @export-markdown="exportModalChatHistory('markdown')"
          @export-txt="exportModalChatHistory('txt')"
          @open-popout="openModalChatHistoryPopout"
        />

        <div ref="chatHistoryModalBodyRef" class="chat-history-modal-body flex-1 overflow-auto">
          <div v-if="!chatHistoryModalRecords.length" class="chat-history-modal-empty text-sm text-center py-10">
            没有可显示的聊天记录
          </div>
          <div
            v-else-if="modalForwardFilterResult.hasFilter && !modalForwardFilterResult.items.length"
            data-testid="forward-empty-match"
            class="chat-history-modal-empty text-sm text-center py-10"
          >
            没有匹配筛选条件的子消息
          </div>
          <template v-else>
            <div
              v-for="(node, idx) in modalForwardFilterResult.items"
              :key="node.record.id || node.path || idx"
              class="chat-history-modal-row px-4 py-3 flex gap-3 border-b"
              :class="{
                'chat-history-row--active-match': node.directMatch && node.matchIndex === modalForwardActiveMatchIndex
              }"
              :data-forward-path="node.path"
              :data-forward-match-index="node.directMatch ? node.matchIndex : undefined"
            >
              <div class="w-9 h-9 rounded-md overflow-hidden bg-gray-200 flex-shrink-0" :class="{ 'privacy-blur': privacyMode }">
                <img
                  v-if="node.record.senderAvatar"
                  :src="node.record.senderAvatar"
                  alt="头像"
                  class="w-full h-full object-cover"
                  referrerpolicy="no-referrer"
                  loading="lazy"
                  decoding="async"
                />
                <div v-else class="w-full h-full flex items-center justify-center text-xs font-bold text-gray-600">
                  {{ (node.record.senderDisplayName || node.record.sourcename || '?').charAt(0) }}
                </div>
              </div>

              <div class="min-w-0 flex-1" :class="{ 'privacy-blur': privacyMode }">
                <div class="flex items-start gap-2">
                  <div class="min-w-0 flex-1">
                    <div
                      v-if="node.sender"
                      class="chat-history-modal-sender text-xs leading-none truncate mb-1"
                    >
                      <ChatHistoryHighlightedText :text="node.sender" :keyword="modalForwardKeyword" />
                    </div>
                  </div>
                  <div v-if="node.record.fullTime || node.record.sourcetime" class="chat-history-modal-time text-xs flex-shrink-0 leading-none">
                    {{ node.record.fullTime || node.record.sourcetime }}
                  </div>
                </div>

                  <div class="mt-1">
                  <!-- 合并转发聊天记录（Chat History） -->
                  <template v-if="node.record.renderType === 'chatHistory'">
                    <div
                      class="wechat-chat-history-card wechat-special-card msg-radius cursor-pointer"
                      @click.stop="openNestedChatHistory(node.record)"
                    >
                      <div class="wechat-chat-history-body">
                        <div class="wechat-chat-history-title">
                          <ChatHistoryHighlightedText :text="node.record.title || '聊天记录'" :keyword="modalForwardKeyword" />
                        </div>
                        <div class="wechat-chat-history-preview" v-if="getChatHistoryPreviewLines(node.record).length">
                          <div
                            v-for="(line, lidx) in getChatHistoryPreviewLines(node.record)"
                            :key="lidx"
                            class="wechat-chat-history-line"
                          >
                            <ChatHistoryHighlightedText :text="line" :keyword="modalForwardKeyword" />
                          </div>
                        </div>
                      </div>
                      <div class="wechat-chat-history-bottom">
                        <span>聊天记录</span>
                      </div>
                    </div>
                    <ChatHistoryNestedMatches
                      v-if="node.matchedChildren && node.matchedChildren.length"
                      :items="node.matchedChildren"
                      :keyword="modalForwardKeyword"
                      :active-match-index="modalForwardActiveMatchIndex"
                    />
                  </template>

                  <!-- 链接卡片 -->
                  <div
                    v-else-if="node.record.renderType === 'link'"
                    class="wechat-link-card wechat-special-card msg-radius cursor-pointer"
                    @click.stop="openChatHistoryLinkWindow(node.record)"
                    @contextmenu="openMediaContextMenu($event, node.record, 'message')"
                  >
                    <div class="wechat-link-content">
                      <div class="wechat-link-title">
                        <ChatHistoryHighlightedText :text="node.record.title || node.record.content || node.record.url || '链接'" :keyword="modalForwardKeyword" />
                      </div>
                      <div v-if="node.record.content || node.record.preview" class="wechat-link-summary">
                        <div v-if="node.record.content" class="wechat-link-desc">
                          <ChatHistoryHighlightedText :text="node.record.content" :keyword="modalForwardKeyword" />
                        </div>
                        <div v-if="node.record.preview" class="wechat-link-thumb">
                          <img :src="node.record.preview" :alt="node.record.title || '链接预览'" class="wechat-link-thumb-img" referrerpolicy="no-referrer" loading="lazy" decoding="async" @error="onChatHistoryLinkPreviewError(node.record)" />
                        </div>
                      </div>
                    </div>
                    <div class="wechat-link-from">
                      <div class="wechat-link-from-avatar" :style="node.record._fromAvatarImgOk ? { background: '#fff', color: 'transparent' } : null" aria-hidden="true">
                        <span v-if="(!node.record.fromAvatar) || (!node.record._fromAvatarImgOk)">{{ getChatHistoryLinkFromAvatarText(node.record) || '\u200B' }}</span>
                        <img
                          v-if="node.record.fromAvatar && !node.record._fromAvatarImgError"
                          :src="node.record.fromAvatar"
                          alt=""
                          class="wechat-link-from-avatar-img"
                          referrerpolicy="no-referrer"
                          loading="lazy"
                          decoding="async"
                          @load="onChatHistoryFromAvatarLoad(node.record)"
                          @error="onChatHistoryFromAvatarError(node.record)"
                        />
                      </div>
                      <div class="wechat-link-from-name">{{ getChatHistoryLinkFromText(node.record) || '\u200B' }}</div>
                    </div>
                  </div>

                  <!-- 视频 -->
                  <div
                    v-else-if="node.record.renderType === 'video'"
                    class="msg-radius overflow-hidden relative bg-black/5 inline-block"
                    @contextmenu="openMediaContextMenu($event, node.record, 'video')"
                  >
                    <img
                      v-if="node.record.videoThumbUrl && !node.record._videoThumbError"
                      :src="node.record.videoThumbUrl"
                      alt="视频"
                      class="block w-[220px] max-w-[260px] h-auto max-h-[260px] object-cover"
                      @error="onChatHistoryVideoThumbError(node.record)"
                    />
                    <div v-else class="px-3 py-2 text-sm text-gray-700">{{ node.record.content || '[视频]' }}</div>

                    <button
                      v-if="node.record.videoUrl"
                      type="button"
                      class="absolute inset-0 flex items-center justify-center"
                      @click.stop="openVideoPreview(node.record.videoUrl, node.record.videoThumbUrl)"
                    >
                      <div class="w-12 h-12 rounded-full bg-black/45 flex items-center justify-center">
                        <svg class="w-6 h-6 text-white" fill="currentColor" viewBox="0 0 24 24"><path d="M8 5v14l11-7z"/></svg>
                      </div>
                    </button>
                    <div class="absolute inset-0 flex items-center justify-center" v-else-if="node.record.videoThumbUrl">
                      <div class="w-12 h-12 rounded-full bg-black/45 flex items-center justify-center">
                        <svg class="w-6 h-6 text-white" fill="currentColor" viewBox="0 0 24 24"><path d="M8 5v14l11-7z"/></svg>
                      </div>
                    </div>
                    <div
                      v-if="node.record.videoDuration"
                      class="absolute bottom-2 right-2 text-xs text-white bg-black/55 px-1.5 py-0.5 rounded"
                    >
                      {{ formatChatHistoryVideoDuration(node.record.videoDuration) }}
                    </div>
                  </div>

                  <!-- 图片 -->
                  <div
                    v-else-if="node.record.renderType === 'image'"
                    class="msg-radius overflow-hidden cursor-pointer inline-block"
                    @click="node.record.imageUrl && openImagePreview(node.record.imageUrl)"
                    @contextmenu="openMediaContextMenu($event, node.record, 'image')"
                  >
                    <img
                      v-if="node.record.imageUrl"
                      :src="node.record.imageUrl"
                      alt="图片"
                      class="max-w-[240px] max-h-[240px] object-cover hover:opacity-90 transition-opacity"
                    />
                    <div v-else class="px-3 py-2 text-sm text-gray-700">{{ node.record.content || '[图片]' }}</div>
                  </div>

                  <!-- 表情 -->
                  <div
                    v-else-if="node.record.renderType === 'emoji'"
                    class="inline-block"
                    :class="node.record.emojiUrl ? 'cursor-pointer' : ''"
                    @click="node.record.emojiUrl && openImagePreview(node.record.emojiUrl, null, 'emoji')"
                    @contextmenu="openMediaContextMenu($event, node.record, 'emoji')"
                  >
                    <img v-if="node.record.emojiUrl" :src="node.record.emojiUrl" alt="表情" class="w-24 h-24 object-contain hover:opacity-90 transition-opacity" />
                    <div v-else class="px-3 py-2 text-sm text-gray-700">{{ node.record.content || '[表情]' }}</div>
                  </div>

                  <!-- 引用（回复） -->
                  <div v-else-if="node.record.renderType === 'quote'" class="max-w-[420px]">
                    <div
                      class="px-2 text-xs text-neutral-700 rounded max-w-[404px] flex items-center bg-[#e1e1e1] cursor-pointer select-none"
                      @click="openChatHistoryQuote(node.record)"
                      @contextmenu="openMediaContextMenu($event, node.record.quoteMedia || node.record, node.record.quote?.kind || 'message')"
                    >
                      <div class="w-10 h-10 rounded overflow-hidden bg-neutral-300 flex-shrink-0 mr-2">
                        <img
                          v-if="node.record.quote?.thumbUrl && !node.record._quoteThumbError"
                          :src="node.record.quote.thumbUrl"
                          alt="引用"
                          class="w-full h-full object-cover"
                          @error="onChatHistoryQuoteThumbError(node.record)"
                        />
                        <div v-else class="w-full h-full flex items-center justify-center text-[10px] text-neutral-600">
                          {{ node.record.quote?.kind === 'video' ? '视频' : (node.record.quote?.kind === 'image' ? '图片' : '表情') }}
                        </div>
                      </div>
                      <div class="min-w-0 flex-1 py-2">
                        <div class="line-clamp-2">
                          <ChatHistoryHighlightedText
                            :text="node.record.quote?.label || (node.record.quote?.kind === 'video' ? '[视频]' : (node.record.quote?.kind === 'image' ? '[图片]' : '[表情]'))"
                            :keyword="modalForwardKeyword"
                          />
                        </div>
                      </div>
                      <div v-if="node.record.quote?.kind === 'video' && node.record.quote?.duration" class="ml-2 flex-shrink-0 text-[11px] text-neutral-600">
                        {{ formatChatHistoryVideoDuration(node.record.quote.duration) }}
                      </div>
                    </div>

                    <div
                      class="mt-1 text-sm text-gray-900 whitespace-pre-wrap break-words leading-relaxed"
                      @contextmenu="openMediaContextMenu($event, node.record, 'message')"
                    >
                      <span v-for="(seg, sidx) in parseTextWithEmoji(node.record.content)" :key="sidx">
                        <span v-if="seg.type === 'text'">
                          <ChatHistoryHighlightedText :text="seg.content" :keyword="modalForwardKeyword" />
                        </span>
                        <img v-else :src="seg.emojiSrc" :alt="seg.content" class="inline-block w-[1.25em] h-[1.25em] align-text-bottom mx-px">
                      </span>
                    </div>
                  </div>

                  <!-- 文本/其它 -->
                  <div
                    v-else
                    class="text-sm text-gray-900 whitespace-pre-wrap break-words leading-relaxed"
                    @contextmenu="openMediaContextMenu($event, node.record, 'message')"
                  >
                    <span v-for="(seg, sidx) in parseTextWithEmoji(node.record.content)" :key="sidx">
                      <span v-if="seg.type === 'text'">
                        <ChatHistoryHighlightedText :text="seg.content" :keyword="modalForwardKeyword" />
                      </span>
                      <img v-else :src="seg.emojiSrc" :alt="seg.content" class="inline-block w-[1.25em] h-[1.25em] align-text-bottom mx-px">
                    </span>
                  </div>
                </div>
              </div>
            </div>
          </template>
        </div>
      </div>
      </div>

    <div
      v-if="contextMenu.visible"
      ref="contextMenuElement"
      class="chat-context-menu fixed z-[12000] max-h-[calc(100vh-16px)] overflow-y-auto rounded-md text-sm"
      :style="{ left: contextMenu.x + 'px', top: contextMenu.y + 'px' }"
      @click.stop
    >
      <button
        v-if="canQuoteMessage(contextMenu.message)"
        data-testid="ctx-quote-message"
        class="chat-context-menu__item block w-full text-left px-3 py-2"
        type="button"
        @click="onQuoteMessageClick"
      >
        引用回复
      </button>
      <button
        v-if="canMentionMessageSender(contextMenu.message)"
        data-testid="ctx-mention-member"
        class="chat-context-menu__item block w-full text-left px-3 py-2"
        type="button"
        @click="onMentionMemberClick"
      >
        @Ta
      </button>
      <button
        class="chat-context-menu__item block w-full text-left px-3 py-2"
        type="button"
        @click="onCopyMessageTextClick"
      >
        复制文本
      </button>
      <button
        v-if="canCopyContextImage(contextMenu)"
        data-testid="ctx-copy-image"
        class="chat-context-menu__item block w-full text-left px-3 py-2"
        type="button"
        :disabled="mediaActionBusy"
        @click="onCopyContextImageClick"
      >
        复制图片
      </button>
      <button
        v-if="contextMenu.message?.renderType === 'file' && !contextMenu.message.isSent && canSaveLibraryMessage(contextMenu.message)"
        type="button" data-testid="ctx-verify-file" class="chat-context-menu__item block w-full text-left px-3 py-2"
        @click="onVerifyFile"
      >核对并另存</button>
      <button
        v-if="contextSaveTarget"
        data-testid="ctx-save-media"
        class="chat-context-menu__item block w-full text-left px-3 py-2"
        type="button"
        :disabled="mediaActionBusy"
        @click="onSaveContextMediaClick(contextSaveTarget)"
      >
        {{ contextSaveTarget.kind === 'image' ? '预览画质并另存' : contextSaveTarget.kind === 'video' ? '视频另存为...' : '另存为...' }}
      </button>
      <button
        v-if="contextCoverTarget"
        data-testid="ctx-save-video-cover"
        class="chat-context-menu__item block w-full text-left px-3 py-2"
        type="button"
        :disabled="mediaActionBusy"
        @click="onSaveContextMediaClick(contextCoverTarget)"
      >
        封面另存为...
      </button>
      <button
        class="chat-context-menu__item block w-full text-left px-3 py-2"
        type="button"
        @click="onCopyMessageJsonClick"
      >
        复制消息 JSON
      </button>
      <button
        v-if="contextMenu.message"
        data-testid="ctx-message-info"
        class="chat-context-menu__item block w-full text-left px-3 py-2"
        type="button"
        @click="onOpenMessageInfoClick"
      >
        查看消息信息
      </button>
      <button v-if="canSaveLibraryMessage(contextMenu.message)" class="chat-context-menu__item block w-full text-left px-3 py-2" type="button" @click="onSaveLibraryMessage('message')">保存原文到资料夹</button>
      <button v-if="canSaveLibraryMessage(contextMenu.message)" class="chat-context-menu__item block w-full text-left px-3 py-2" type="button" @click="onSaveMatter">保存事项 / 更新期限</button>
      <button v-if="canSaveLibraryMessage(contextMenu.message) && ['file', 'image', 'video'].includes(contextMenu.message.renderType)" class="chat-context-menu__item block w-full text-left px-3 py-2" type="button" @click="onSaveLibraryMessage('attachment')">保存附件副本到资料夹</button>
      <button
        v-if="contextMenu.message?.renderType === 'quote' && contextMenu.message?.quoteServerId"
        class="chat-context-menu__item block w-full text-left px-3 py-2"
        type="button"
        @click="onLocateQuotedMessageClick"
      >
        定位引用消息
      </button>
      <button
        v-if="canShowVoiceContextAction(contextMenu.message)"
        class="chat-context-menu__item block w-full text-left px-3 py-2"
        type="button"
        @click="onTranscribeVoiceClick"
      >
        本地转文字
      </button>
      <button
        class="chat-context-menu__item block w-full text-left px-3 py-2"
        type="button"
        :disabled="contextMenu.disabled"
        :class="contextMenu.disabled ? 'opacity-50 cursor-not-allowed' : ''"
        @click="onOpenFolderClick"
      >
        打开文件夹
      </button>

    </div>

    <div
      v-if="mediaActionNotice && !previewImageUrl"
      role="status"
      aria-live="polite"
      data-testid="chat-media-action-toast"
      class="fixed bottom-6 left-1/2 z-[12500] -translate-x-1/2 rounded-full bg-black/75 px-3.5 py-1.5 text-xs text-white shadow-lg"
    >
      {{ mediaActionNotice }}
    </div>

    <AsyncMessageInfoDialog
      v-if="inspectedMessage"
      :open="true"
      :message="inspectedMessage"
      :account="inspectedMessageAccount"
      :conversation-username="inspectedMessageConversation"
      @close="inspectedMessage = null"
    />
    <AsyncLibrarySaveDialog v-if="libraryMessageItem" :open="true" :account="libraryMessageAccount" :item="libraryMessageItem" @close="libraryMessageItem = null" @saved="libraryMessageItem = null" />
    <AsyncVerifyFileDialog v-if="fileSource" :account="fileSource.account" :source="fileSource.source"
      @close="fileSource = null" @saved="showMediaNotice($event); fileSource = null" />
    <AsyncMatterSaveDialog v-if="matterSource" :account="matterAccount" :source="matterSource" @close="matterSource = null" @saved="matterSource = null" />
    <!-- 导出弹窗 -->
    <AsyncChatExportDialog v-if="exportModalOpen" :state="state" />
</template>

<script>
import { computed, defineComponent, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { isImeComposing } from '~/utils/ime'
import { hasBlockingModal, isEditableOrMediaKeyTarget } from '~/utils/modal'
import { defineNamedAsyncComponent } from '~/utils/asyncComponent'
import ChatHistoryToolbar from '~/components/chat/ChatHistoryToolbar.vue'
import ChatHistoryHighlightedText from '~/components/chat/ChatHistoryHighlightedText.vue'
import ChatHistoryNestedMatches from '~/components/chat/ChatHistoryNestedMatches.vue'
import { buildLibraryMessageSource, canSaveLibraryMessage } from '~/composables/chat/savedSearchCriteria'
import { formatPreviewImageSaveLabel } from '~/composables/chat/useChatMessages'
import { useApiBase } from '~/composables/useApiBase'
import { showErrorAlert } from '~/composables/useErrorNotice'
import { usePrivacyText } from '~/composables/usePrivacyText'
import {
  collectChatHistorySenders,
  downloadChatHistoryExport,
  filterChatHistoryRecords,
  serializeForwardViewerPayload
} from '~/lib/chat/chat-history-tools'
import {
  copyImageFromSource,
  inferExtensionFromUrl,
  resolveMessageImageSource,
  resolveMessageSaveTarget,
  saveMediaFromSource,
} from '~/utils/chatMediaActions'

const SavedSearches = defineNamedAsyncComponent('SavedSearches', () => import('~/components/library/SavedSearches.vue'))
const ChatHistoryFloatingWindows = defineNamedAsyncComponent('ChatHistoryFloatingWindows', () => import('~/components/chat/ChatHistoryFloatingWindows.vue'))
const LibrarySaveDialog = defineNamedAsyncComponent('LibrarySaveDialog', () => import('~/components/library/LibrarySaveDialog.vue'))
const VerifyFileDialog = defineNamedAsyncComponent('VerifyFileDialog', () => import('./VerifyFileDialog.vue'))
const MatterSaveDialog = defineNamedAsyncComponent('MatterSaveDialog', () => import('~/components/chat/MatterSaveDialog.vue'))
const MessageInfoDialog = defineNamedAsyncComponent('MessageInfoDialog', () => import('~/components/chat/MessageInfoDialog.vue'))
const ChatExportDialog = defineNamedAsyncComponent('ChatExportDialog', () => import('~/components/chat/ChatExportDialog.vue'))

const PREVIEW_IMAGE_MIN_SCALE = 0.2
const PREVIEW_IMAGE_MAX_SCALE = 8
const PREVIEW_IMAGE_WHEEL_STEP = 1.12
const IMAGE_MIME_EXTENSION_MAP = Object.freeze({
  'image/jpeg': 'jpg',
  'image/jpg': 'jpg',
  'image/png': 'png',
  'image/gif': 'gif',
  'image/webp': 'webp',
  'image/bmp': 'bmp',
  'image/x-ms-bmp': 'bmp',
  'image/avif': 'avif',
  'image/heic': 'heic',
  'image/heif': 'heif',
  'image/tiff': 'tiff',
  'image/svg+xml': 'svg',
  'image/x-icon': 'ico',
  'image/vnd.microsoft.icon': 'ico',
})

const extensionFromImageMime = (mime, fallbackExt = 'png') => {
  const normalized = String(mime || '').split(';', 1)[0].trim().toLowerCase()
  return Object.hasOwn(IMAGE_MIME_EXTENSION_MAP, normalized)
    ? IMAGE_MIME_EXTENSION_MAP[normalized]
    : fallbackExt
}
const SYSTEM_SENDER_USERNAMES = new Set([
  'weixin',
  'filehelper',
  'fmessage',
  'medianote',
  'floatbottle',
  'newsapp',
  'qmessage',
  'tmessage',
  'weibo',
  'qqmail',
  'lbsapp',
  'shakeapp',
  'system',
  'notify@all',
  '@all',
])

const clampPreviewImageScale = (value) => {
  const n = Number(value)
  if (!Number.isFinite(n)) return 1
  return Math.min(PREVIEW_IMAGE_MAX_SCALE, Math.max(PREVIEW_IMAGE_MIN_SCALE, n))
}

const readMaybeRef = (value) => {
  if (value && typeof value === 'object' && 'value' in value) return value.value
  return value
}

export default defineComponent({
  name: 'ChatOverlays',
  components: {
    AsyncSavedSearches: SavedSearches,
    AsyncVerifyFileDialog: VerifyFileDialog,
    AsyncLibrarySaveDialog: LibrarySaveDialog,
    AsyncMatterSaveDialog: MatterSaveDialog,
    AsyncMessageInfoDialog: MessageInfoDialog,
    AsyncChatExportDialog: ChatExportDialog,
    AsyncChatHistoryFloatingWindows: ChatHistoryFloatingWindows,
    ChatHistoryToolbar,
    ChatHistoryHighlightedText,
    ChatHistoryNestedMatches
  },
  props: {
    state: { type: Object, required: true },
    minutesSearchCount: { type: Number, default: 0 }
  },
  emits: ['quote-message', 'mention-member', 'open-search-minutes'],
  setup(props, { emit }) {
    const { isContactWhitelisted } = usePrivacyText()
    const libraryMessageItem = ref(null)
    const libraryMessageAccount = ref('')
    const fileSource = ref(null)
    const matterSource = ref(null)
    const matterAccount = ref('')
    const inspectedMessage = ref(null)
    const inspectedMessageAccount = ref('')
    const inspectedMessageConversation = ref('')
    const mediaActionBusy = ref(false)
    const mediaActionNotice = ref('')
    let mediaNoticeTimer = null

    const showMediaNotice = (text) => {
      mediaActionNotice.value = String(text || '').trim()
      if (mediaNoticeTimer) clearTimeout(mediaNoticeTimer)
      if (!mediaActionNotice.value) {
        mediaNoticeTimer = null
        return
      }
      mediaNoticeTimer = setTimeout(() => {
        mediaActionNotice.value = ''
        mediaNoticeTimer = null
      }, 2400)
    }

    const isGroupConversation = (contact, message) => {
      const contactUsername = String(contact?.username || '').trim()
      const msgUsername = String(message?.username || message?.chatUsername || '').trim()
      return Boolean(
        contact?.isGroup
        || contactUsername.endsWith('@chatroom')
        || message?.isGroup
        || msgUsername.endsWith('@chatroom')
      )
    }

    const canQuoteMessage = (message) => {
      if (!message || typeof message !== 'object') return false
      const contact = readMaybeRef(props.state?.selectedContact)
      if (isGroupConversation(contact, message)) return false
      if (message._optimistic || message.isRevoked) return false
      if (String(message.renderType || '').trim() === 'system') return false
      const localType = Number(message.localType ?? message.type ?? 0)
      if (localType !== 1) return false
      if (!String(message.content || '').trim()) return false
      if (!(Number(message.createTime || 0) > 0)) return false
      if (!(Number(message.localId || 0) > 0)) return false
      const serverId = String(message.serverIdStr || message.serverId || '').trim()
      return /^[1-9]\d*$/.test(serverId)
    }

    const canMentionMessageSender = (message) => {
      if (!message || typeof message !== 'object') return false
      const contact = readMaybeRef(props.state?.selectedContact)
      if (!isGroupConversation(contact, message)) return false
      if (message.isSent || message._optimistic) return false
      if (
        String(message.renderType || '').trim() === 'system'
        || Number(message.localType ?? message.type ?? 0) === 10000
      ) return false
      const senderUsername = String(message.senderUsername || '').trim()
      if (!senderUsername) return false
      const lower = senderUsername.toLowerCase()
      if (SYSTEM_SENDER_USERNAMES.has(lower) || lower.endsWith('@chatroom') || lower.startsWith('gh_')) {
        return false
      }
      const account = String(readMaybeRef(props.state?.selectedAccount) || '').trim().toLowerCase()
      const canonicalAccount = account.replace(/_[0-9a-f]{4}$/i, '')
      if (account && (lower === account || (canonicalAccount && lower === canonicalAccount))) return false
      return true
    }

    const onQuoteMessageClick = () => {
      const menu = readMaybeRef(props.state?.contextMenu)
      const message = menu?.message
      if (!canQuoteMessage(message)) return
      props.state?.closeContextMenu?.()
      emit('quote-message', message)
    }

    const onMentionMemberClick = () => {
      const menu = readMaybeRef(props.state?.contextMenu)
      const message = menu?.message
      if (!canMentionMessageSender(message)) return
      const senderUsername = String(message.senderUsername || '').trim()
      const displayName = String(message.senderDisplayName || message.sender || senderUsername).trim() || senderUsername
      props.state?.closeContextMenu?.()
      emit('mention-member', {
        memberId: senderUsername,
        username: senderUsername,
        displayName,
        avatar: String(message.avatar || '').trim(),
        message,
      })
    }

    const onOpenMessageInfoClick = () => {
      const menu = readMaybeRef(props.state?.contextMenu)
      const message = menu?.message
      if (!message) return
      const resolvedReceipt = message.sendReceipt || props.state?.getMessageSendReceipt?.(message) || null
      inspectedMessageAccount.value = String(readMaybeRef(props.state?.selectedAccount) || '').trim()
      inspectedMessageConversation.value = String(readMaybeRef(props.state?.selectedContact)?.username || '').trim()
      inspectedMessage.value = resolvedReceipt && !message.sendReceipt
        ? { ...message, sendReceipt: resolvedReceipt }
        : message
      props.state?.closeContextMenu?.()
    }

    const resolveApiBase = () => {
      const fromState = String(readMaybeRef(props.state?.apiBase) || '').trim()
      if (fromState) return fromState
      return useApiBase()
    }

    const canCopyContextImage = (menu) => {
      const resolvedMenu = readMaybeRef(menu)
      return Boolean(resolveMessageImageSource(resolvedMenu?.message, resolvedMenu?.kind))
    }

    const contextSaveTarget = computed(() => {
      const menu = readMaybeRef(props.state.contextMenu)
      return resolveMessageSaveTarget(menu.message, {
        // Folder lookup can use the cover's identifier even when the video URL is available.
        kind: menu.kind === 'video_thumb' ? 'video' : menu.kind,
        account: String(readMaybeRef(props.state?.selectedAccount) || '').trim(),
        conversationUsername: String(readMaybeRef(props.state?.selectedContact)?.username || '').trim(),
        apiBase: resolveApiBase(),
      })
    })

    const contextCoverTarget = computed(() => {
      const { message, kind } = readMaybeRef(props.state.contextMenu)
      if (message?.renderType !== 'video' && kind !== 'video' && kind !== 'video_thumb') return null
      return resolveMessageSaveTarget(message, { kind: 'video_thumb' })
    })

    const runCopyImage = async (sourceUrl, options = undefined) => {
      if (mediaActionBusy.value) return
      mediaActionBusy.value = true
      try {
        await copyImageFromSource(sourceUrl, options)
        if (options?.preview?.signal.aborted) return
        showMediaNotice('图片已复制到剪贴板')
      } catch (error) {
        if (!options?.preview?.signal.aborted) showErrorAlert(`复制图片失败：${error?.message || error}`)
      } finally {
        mediaActionBusy.value = false
      }
    }

    const runSaveMedia = async (target) => {
      if (mediaActionBusy.value || !target?.sourceUrl) return
      mediaActionBusy.value = true
      try {
        const result = await saveMediaFromSource(target)
        if (result?.canceled || target.preview?.signal.aborted) return
        showMediaNotice(result?.path ? `已保存至：${result.path}` : '已开始下载文件')
      } catch (error) {
        if (!target.preview?.signal.aborted) showErrorAlert(`另存为失败：${error?.message || error}`)
      } finally {
        mediaActionBusy.value = false
      }
    }

    const onCopyContextImageClick = async () => {
      const menu = readMaybeRef(props.state?.contextMenu)
      const sourceUrl = resolveMessageImageSource(menu?.message, menu?.kind)
      props.state?.closeContextMenu?.()
      if (!sourceUrl) return
      await runCopyImage(sourceUrl)
    }

    const onSaveContextMediaClick = async (target) => {
      const message = readMaybeRef(props.state.contextMenu).message
      props.state?.closeContextMenu?.()
      if (target?.kind === 'image' && message?.renderType !== 'video') {
        return props.state.openImagePreview(target.sourceUrl, null, 'image', message?.imageUrl ? message.id : '')
      }
      await runSaveMedia(target)
    }

    const onLightboxCopyImageClick = async () => {
      const url = String(readMaybeRef(props.state?.previewImageUrl) || '').trim()
      if (!url) return
      const item = readMaybeRef(props.state.previewImageItems)?.[readMaybeRef(props.state.previewImageIndex)]
      const preview = readMaybeRef(props.state.previewImageAsset)
      if (preview && (preview.id !== item?.id || preview.url !== url || preview.signal.aborted)) return
      await runCopyImage(url, preview ? { preview } : undefined)
    }

    const previewStatus = computed(() => readMaybeRef(props.state.previewImageLoading)
      ? '正在读取图片…' : readMaybeRef(props.state.previewImageError))
    const previewQualityLabel = computed(() => String(readMaybeRef(props.state.previewImageAsset)?.label || '').trim())
    const previewSaveLabel = computed(() => formatPreviewImageSaveLabel(previewQualityLabel.value))
    const canOpenMediaPreviewWindow = computed(() => (
      typeof window !== 'undefined'
      && typeof window.wechatDesktop?.openMediaPreviewWindow === 'function'
      && window.wechatDesktop?.isMediaPreviewWindow !== true
    ))
    const mediaPreviewPopoutBusy = ref(false)
    const onOpenMediaPreviewWindow = async (mode = 'image') => {
      if (!canOpenMediaPreviewWindow.value || mediaPreviewPopoutBusy.value) return
      if (typeof props.state?.buildMediaPreviewPayload !== 'function') {
        showErrorAlert('当前页面暂不支持独立媒体预览窗口')
        return
      }
      mediaPreviewPopoutBusy.value = true
      try {
        const payload = props.state.buildMediaPreviewPayload({ mode })
        await window.wechatDesktop.openMediaPreviewWindow(payload)
        if (mode === 'video') props.state?.closeVideoPreview?.()
        else props.state?.closeImagePreview?.()
      } catch (error) {
        showErrorAlert(`打开独立媒体预览窗口失败：${error?.message || error}`)
      } finally {
        mediaPreviewPopoutBusy.value = false
      }
    }
    const onLightboxSaveImageClick = async () => {
      const url = String(readMaybeRef(props.state?.previewImageUrl) || '').trim()
      if (!url) return
      const item = readMaybeRef(props.state.previewImageItems)?.[readMaybeRef(props.state.previewImageIndex)]
      const kind = item?.kind === 'emoji' ? 'emoji' : 'image'
      const preview = readMaybeRef(props.state.previewImageAsset)
      if (preview && (preview.id !== item?.id || preview.url !== url || preview.signal.aborted)) return
      const fallbackExt = kind === 'emoji' ? 'gif' : 'png'
      const ext = preview
        ? extensionFromImageMime(preview.blob?.type, fallbackExt)
        : inferExtensionFromUrl(url, fallbackExt)
      await runSaveMedia({
        sourceUrl: url,
        preview,
        kind,
        defaultFileName: `wechat_${kind}.${ext}`,
      })
    }

    const isSearchHitBlurred = (hit) => {
      if (!readMaybeRef(props.state?.privacyMode)) return false
      const account = String(readMaybeRef(props.state?.selectedAccount) || '').trim()
      const conversationUsername = String(
        hit?.username || readMaybeRef(props.state?.selectedContact)?.username || ''
      ).trim()
      if (!conversationUsername) return true
      return !isContactWhitelisted(conversationUsername, account)
    }

    const onVerifyFile = () => {
      mediaActionNotice.value = ''
      const menu = readMaybeRef(props.state.contextMenu)
      fileSource.value = {
        account: readMaybeRef(props.state.selectedAccount),
        source: buildLibraryMessageSource(readMaybeRef(props.state.selectedContact).username, menu.message)
      }
      props.state.closeContextMenu()
    }
    const onSaveMatter = () => {
      const menu = readMaybeRef(props.state.contextMenu)
      matterAccount.value = readMaybeRef(props.state.selectedAccount)
      matterSource.value = buildLibraryMessageSource(readMaybeRef(props.state.selectedContact).username, menu.message)
      props.state.closeContextMenu()
    }
    const onSaveLibraryMessage = (kind) => {
      const menu = readMaybeRef(props.state.contextMenu)
      libraryMessageAccount.value = readMaybeRef(props.state.selectedAccount)
      libraryMessageItem.value = {kind,source:buildLibraryMessageSource(readMaybeRef(props.state.selectedContact).username,menu.message)}
      props.state.closeContextMenu()
    }
    watch(() => readMaybeRef(props.state.selectedAccount), () => {libraryMessageItem.value = null}, {flush:'sync'})
    watch(() => readMaybeRef(props.state.selectedAccount), () => {matterSource.value = null}, {flush:'sync'})
    watch([() => readMaybeRef(props.state.selectedAccount), () => readMaybeRef(props.state.selectedContact)?.username],
      () => { inspectedMessage.value = fileSource.value = null }, { flush: 'sync' })
    const onMessageSearchInputEnter = (event, isShift) => {
      if (isImeComposing(event)) return
      event.preventDefault()
      if (isShift) {
        props.state.onSearchPrev?.()
      } else {
        props.state.runMessageSearch?.({ reset: true, source: 'input-enter' })
      }
    }

    const onMessageSearchInputEscape = (event) => {
      if (isImeComposing(event)) return
      event.preventDefault()
      event.stopPropagation()
      props.state.closeMessageSearch?.('input-escape')
    }

    const onLightboxKeydown = (event) => {
      if (event.defaultPrevented || isImeComposing(event)) return
      const previewUrl = readMaybeRef(props.state?.previewImageUrl)
      if (!previewUrl) return
      if (readMaybeRef(props.state?.librarySaveDialogOpen) || hasBlockingModal()) return
      if (isEditableOrMediaKeyTarget(event.target)) {
        return
      }
      if (event.ctrlKey || event.metaKey || event.altKey) return
      const key = String(event.key || '')
      if (key === 'ArrowLeft') {
        if (readMaybeRef(props.state?.canSwitchPreviewImage)) {
          event.preventDefault()
          event.stopPropagation()
          props.state.showPrevPreviewImage?.()
        }
      } else if (key === 'ArrowRight') {
        if (readMaybeRef(props.state?.canSwitchPreviewImage)) {
          event.preventDefault()
          event.stopPropagation()
          props.state.showNextPreviewImage?.()
        }
      } else if (key === '+' || key === '=') {
        event.preventDefault()
        event.stopPropagation()
        zoomPreviewImageIn()
      } else if (key === '-') {
        event.preventDefault()
        event.stopPropagation()
        zoomPreviewImageOut()
      } else if (key === '0') {
        event.preventDefault()
        event.stopPropagation()
        resetPreviewImageTransform()
      } else if (key.toLowerCase() === 'r') {
        event.preventDefault()
        event.stopPropagation()
        if (event.shiftKey) rotatePreviewImageLeft()
        else rotatePreviewImageRight()
      }
    }

    onMounted(() => {
      if (typeof window !== 'undefined') {
        window.addEventListener('keydown', onLightboxKeydown)
      }
    })

    onBeforeUnmount(() => {
      if (typeof window !== 'undefined') {
        window.removeEventListener('keydown', onLightboxKeydown)
      }
      if (mediaNoticeTimer) {
        clearTimeout(mediaNoticeTimer)
        mediaNoticeTimer = null
      }
    })
    const previewImageScale = ref(1)
    const previewImageRotation = ref(0)

    const resetPreviewImageTransform = () => {
      previewImageScale.value = 1
      previewImageRotation.value = 0
    }

    const setPreviewImageScale = (value) => {
      previewImageScale.value = Number(clampPreviewImageScale(value).toFixed(3))
    }

    const zoomPreviewImageBy = (factor) => {
      setPreviewImageScale(previewImageScale.value * Number(factor || 1))
    }

    const zoomPreviewImageIn = () => {
      zoomPreviewImageBy(PREVIEW_IMAGE_WHEEL_STEP)
    }

    const zoomPreviewImageOut = () => {
      zoomPreviewImageBy(1 / PREVIEW_IMAGE_WHEEL_STEP)
    }

    const onPreviewImageWheel = (event) => {
      const deltaY = Number(event?.deltaY || 0)
      if (!deltaY) return

      const direction = deltaY < 0 ? 1 : -1
      const steps = Math.min(4, Math.max(1, Math.abs(deltaY) / 120))
      zoomPreviewImageBy(Math.pow(PREVIEW_IMAGE_WHEEL_STEP, direction * steps))
    }

    const rotatePreviewImageLeft = () => {
      previewImageRotation.value = (previewImageRotation.value - 90) % 360
    }

    const rotatePreviewImageRight = () => {
      previewImageRotation.value = (previewImageRotation.value + 90) % 360
    }

    const previewImageTransformStyle = computed(() => ({
      transform: `rotate(${previewImageRotation.value}deg) scale(${previewImageScale.value})`,
      transformOrigin: 'center center'
    }))

    const previewImageScaleText = computed(() => `${Math.round(previewImageScale.value * 100)}%`)

    const canShowVoiceContextAction = (message) => {
      if (!message || String(message?.renderType || '').trim() !== 'voice' || readMaybeRef(props.state?.privacyMode)) {
        return false
      }
      const status = String(message?.voiceTranscriptStatus || 'idle').trim().toLowerCase()
      if (status === 'loading' || status === 'success' || String(message?.voiceTranscript || '').trim()) return false
      if (typeof props.state?.transcribeVoiceLocally !== 'function') return false
      if (readMaybeRef(props.state?.voiceTranscriptionStatusLoading) === true) return false
      return true
    }

    const onTranscribeVoiceClick = () => {
      const menuRef = props.state?.contextMenu
      const menu = menuRef && typeof menuRef === 'object' && 'value' in menuRef ? menuRef.value : menuRef
      const message = menu?.message
      const transcribe = props.state?.transcribeVoiceLocally
      if (!message || typeof transcribe !== 'function') return
      const status = String(message?.voiceTranscriptStatus || '').trim().toLowerCase()
      if (status === 'loading') return
      if (typeof props.state?.closeContextMenu === 'function') props.state.closeContextMenu()
      void transcribe(message, { force: status === 'error' })
    }

    const modalForwardKeyword = ref('')
    const modalForwardSender = ref('')
    const modalForwardRawActiveIndex = ref(0)
    const modalForwardPopoutBusy = ref(false)
    const chatHistoryModalBodyRef = ref(null)

    const modalIsPrivacyMode = computed(() => Boolean(readMaybeRef(props.state?.privacyMode)))
    const canOpenModalForwardPopout = computed(() => (
      typeof window !== 'undefined'
      && typeof window.wechatDesktop?.openForwardViewerWindow === 'function'
      && window.wechatDesktop?.isForwardWindow !== true
    ))
    const modalRecordsList = computed(() => {
      const list = readMaybeRef(props.state?.chatHistoryModalRecords)
      return Array.isArray(list) ? list : []
    })
    const modalForwardSenders = computed(() => collectChatHistorySenders(modalRecordsList.value))
    const modalForwardFilterResult = computed(() => filterChatHistoryRecords(modalRecordsList.value, {
      keyword: modalForwardKeyword.value,
      sender: modalForwardSender.value
    }))
    const modalForwardActiveMatchIndex = computed(() => {
      const count = modalForwardFilterResult.value.matchedCount
      if (count <= 0) return -1
      return Math.min(Math.max(0, modalForwardRawActiveIndex.value), count - 1)
    })

    const scrollModalMatchIntoView = (matchIndex) => {
      if (matchIndex < 0) return
      const container = chatHistoryModalBodyRef.value
      if (!container || typeof container.querySelector !== 'function') return
      const target = container.querySelector(`[data-forward-match-index="${matchIndex}"]`)
      if (target && typeof target.scrollIntoView === 'function') {
        target.scrollIntoView({ block: 'nearest' })
      }
    }

    const onModalForwardKeywordChange = (value) => {
      modalForwardKeyword.value = String(value ?? '')
      modalForwardRawActiveIndex.value = 0
      if (modalForwardActiveMatchIndex.value >= 0) {
        void nextTick(() => scrollModalMatchIntoView(modalForwardActiveMatchIndex.value))
      }
    }

    const onModalForwardSenderChange = (value) => {
      modalForwardSender.value = String(value ?? '')
      modalForwardRawActiveIndex.value = 0
      if (modalForwardActiveMatchIndex.value >= 0) {
        void nextTick(() => scrollModalMatchIntoView(modalForwardActiveMatchIndex.value))
      }
    }

    const stepModalForwardMatch = (delta) => {
      const count = modalForwardFilterResult.value.matchedCount
      if (count <= 0) return
      const current = modalForwardActiveMatchIndex.value >= 0 ? modalForwardActiveMatchIndex.value : 0
      const next = (current + delta + count) % count
      modalForwardRawActiveIndex.value = next
      void nextTick(() => scrollModalMatchIntoView(next))
    }

    const clearModalForwardFilter = () => {
      modalForwardKeyword.value = ''
      modalForwardSender.value = ''
      modalForwardRawActiveIndex.value = 0
    }

    const exportModalChatHistory = (format) => {
      try {
        downloadChatHistoryExport({
          title: String(readMaybeRef(props.state?.chatHistoryModalTitle) || '聊天记录'),
          records: modalRecordsList.value,
          format,
          privacyMode: modalIsPrivacyMode.value
        })
      } catch (error) {
        showErrorAlert(`导出失败：${error?.message || error}`)
      }
    }

    const openModalChatHistoryPopout = async () => {
      if (!canOpenModalForwardPopout.value || modalForwardPopoutBusy.value) return
      modalForwardPopoutBusy.value = true
      try {
        const payload = serializeForwardViewerPayload({
          account: String(readMaybeRef(props.state?.selectedAccount) || '').trim(),
          title: String(readMaybeRef(props.state?.chatHistoryModalTitle) || '聊天记录'),
          info: readMaybeRef(props.state?.chatHistoryModalInfo),
          records: modalRecordsList.value,
          privacyMode: modalIsPrivacyMode.value
        })
        await window.wechatDesktop.openForwardViewerWindow(payload)
      } catch (error) {
        showErrorAlert(`打开独立窗口失败：${error?.message || error}`)
      } finally {
        modalForwardPopoutBusy.value = false
      }
    }

    watch(
      [
        () => readMaybeRef(props.state?.chatHistoryModalVisible),
        () => readMaybeRef(props.state?.selectedAccount),
        () => readMaybeRef(props.state?.selectedContact)?.username
      ],
      () => {
        clearModalForwardFilter()
      },
      { flush: 'sync' }
    )

    watch(
      () => readMaybeRef(props.state.previewImageUrl),
      () => {
        resetPreviewImageTransform()
      }
    )

    return {
      ...props.state,
      modalForwardKeyword,
      modalForwardSender,
      modalForwardSenders,
      modalForwardFilterResult,
      modalForwardActiveMatchIndex,
      modalForwardPopoutBusy,
      modalIsPrivacyMode,
      canOpenModalForwardPopout,
      chatHistoryModalBodyRef,
      onModalForwardKeywordChange,
      onModalForwardSenderChange,
      stepModalForwardMatch,
      clearModalForwardFilter,
      exportModalChatHistory,
      openModalChatHistoryPopout,
      libraryMessageItem,
      libraryMessageAccount,
      matterSource,
      matterAccount,
      inspectedMessage,
      inspectedMessageAccount,
      inspectedMessageConversation,
      mediaActionBusy,
      mediaActionNotice,
      canQuoteMessage,
      canMentionMessageSender,
      onQuoteMessageClick,
      onMentionMemberClick,
      onOpenMessageInfoClick,
      canCopyContextImage,
      contextSaveTarget,
      contextCoverTarget,
      onCopyContextImageClick,
      onSaveContextMediaClick,
      onLightboxCopyImageClick,
      onLightboxSaveImageClick,
      previewStatus,
      previewQualityLabel,
      previewSaveLabel,
      canOpenMediaPreviewWindow,
      mediaPreviewPopoutBusy,
      onOpenMediaPreviewWindow,
      isSearchHitBlurred,
      onSaveMatter, fileSource, onVerifyFile, showMediaNotice,
      onSaveLibraryMessage,
      canSaveLibraryMessage,
      previewImageScale,
      previewImageRotation,
      previewImageTransformStyle,
      previewImageScaleText,
      resetPreviewImageTransform,
      zoomPreviewImageIn,
      zoomPreviewImageOut,
      onPreviewImageWheel,
      rotatePreviewImageLeft,
      rotatePreviewImageRight,
      onMessageSearchInputEnter,
      onMessageSearchInputEscape,
      canShowVoiceContextAction,
      onTranscribeVoiceClick,
    }
  }
})
</script>

<style scoped>
.chat-history-modal-row {
  content-visibility: auto;
  contain-intrinsic-size: auto 84px;
}

.chat-history-row--active-match {
  outline: 2px solid #07c160;
  outline-offset: -2px;
  background-color: rgba(7, 193, 96, 0.08);
}
</style>
