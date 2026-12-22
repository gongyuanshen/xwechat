<template>
  <aside
    v-if="open"
    id="session-detail-drawer"
    class="session-detail-drawer resource-sidebar island island-drawer relative flex h-full w-[348px] min-w-[288px] max-w-[min(380px,92vw)] shrink-0 flex-col"
    aria-label="会话详情与统计"
    data-testid="session-detail-drawer"
  >
    <div v-if="showModeSwitch" class="session-detail-mode-switch px-3.5 pt-3">
      <div class="frosted-track grid grid-cols-2 gap-1 rounded-full p-1 text-xs" role="tablist" aria-label="右侧抽屉视图">
        <button
          type="button"
          role="tab"
          aria-selected="true"
          class="session-detail-mode-tab key-glass key-glass-accent rounded-full py-1.5 font-semibold"
          data-testid="drawer-tab-detail"
        >
          <span>会话详情</span>
        </button>
        <button
          type="button"
          role="tab"
          aria-selected="false"
          class="session-detail-mode-inactive rounded-full py-1.5 font-medium transition"
          data-testid="drawer-tab-ai"
          @click="$emit('switch-ai')"
        >
          <span>✨ AI 助手</span>
        </button>
      </div>
    </div>

    <div class="session-detail-header flex items-center justify-between gap-2 border-b px-4 py-3">
      <div class="min-w-0">
        <h3 class="text-sm font-semibold">会话详情与统计</h3>
        <p v-if="extraData?.generatedAt && !fastLoading && !displayExtraError" class="mt-0.5 flex items-center gap-1.5 text-[11px] opacity-65" data-testid="session-detail-generated-at">
          <span>统计于 {{ formatTimestamp(extraData.generatedAt) }}</span>
          <span v-if="extraData.cached" class="rounded-full bg-black/5 dark:bg-white/10 px-1.5 py-0.2 text-[10px]">缓存</span>
        </p>
      </div>
      <div class="flex items-center gap-1.5">
        <button
          type="button"
          class="session-detail-pill-btn key-glass key-glass-btn rounded-full px-2.5 py-1 text-xs transition disabled:opacity-45"
          :disabled="fastLoading || extraLoading || !account || !username"
          title="重新拉取最新统计"
          aria-label="刷新会话统计"
          data-testid="session-detail-refresh-btn"
          @click="refreshAll"
        >
          <span>{{ extraLoading ? '统计中…' : '刷新' }}</span>
        </button>
        <button
          type="button"
          class="session-detail-close-btn key-glass key-glass-btn flex h-7 w-7 items-center justify-center rounded-full text-sm transition"
          aria-label="关闭会话详情"
          title="关闭"
          data-testid="session-detail-close-btn"
          @click="$emit('close')"
        >
          <span>×</span>
        </button>
      </div>
    </div>

    <div class="min-h-0 flex-1 overflow-y-auto px-3.5 py-3 space-y-3.5">
      <div class="session-detail-actions grid grid-cols-2 gap-2 text-xs" role="group" aria-label="会话操作">
        <button type="button" class="key-glass key-glass-btn" :disabled="jumpDisabled" data-testid="session-detail-jump-first" @click="$emit('jump-first')"><span>定位首条消息</span></button>
        <button v-if="canPopout" type="button" class="key-glass key-glass-btn" data-testid="session-detail-popout-btn" @click="$emit('open-popout')"><span>独立窗口打开</span></button>
        <button type="button" class="key-glass key-glass-btn" @click="$emit('open-insights')"><span>聊天画像</span></button>
        <button v-if="minutesEnabled" type="button" class="key-glass key-glass-btn" @click="$emit('open-chat-minutes')"><span>生成聊天纪要</span></button>
        <button type="button" class="key-glass key-glass-btn" :disabled="exportDisabled" @click="$emit('open-export')"><span>导出所选聊天</span></button>
      </div>
      <!-- Phase 1: Fast Identity & Metadata Card -->
      <section class="session-detail-card bento-card rounded-[16px] p-3.5" data-testid="session-detail-fast-section">
        <div v-if="fastLoading && !fastData" class="space-y-2.5" data-testid="session-detail-fast-loading">
          <div class="flex items-center gap-3">
            <div class="h-12 w-12 rounded-xl bg-gray-200 dark:bg-gray-700 animate-pulse" />
            <div class="flex-1 space-y-2">
              <div class="h-4 w-2/3 rounded bg-gray-200 dark:bg-gray-700 animate-pulse" />
              <div class="h-3 w-1/2 rounded bg-gray-200 dark:bg-gray-700 animate-pulse" />
            </div>
          </div>
        </div>

        <div
          v-else-if="fastError"
          class="rounded-lg border border-red-200 dark:border-red-800 bg-red-50 dark:bg-red-950/40 p-2.5 text-xs text-red-700 dark:text-red-300 space-y-2"
          role="alert"
          data-testid="session-detail-fast-error"
        >
          <p class="break-words">{{ fastError }}</p>
          <button
            type="button"
            class="rounded border border-red-300 dark:border-red-700 px-2 py-0.5 text-[11px] font-medium hover:bg-red-100 dark:hover:bg-red-900/40"
            @click="loadFast()"
          >
            重试基本信息
          </button>
        </div>

        <template v-else-if="fastData">
          <div class="flex items-center gap-3">
            <SessionDetailPortrait
              :key="portraitRevision"
              :src="fastData.avatar"
              :name="resolvedDisplayName"
              :initial="resolvedDisplayName.charAt(0) || '?'"
              class="h-12 w-12 rounded-xl text-base text-gray-600 dark:text-gray-200"
              :class="{ 'privacy-blur': privacyMode }"
              data-testid="session-detail-main-avatar"
            />
            <div class="min-w-0 flex-1">
              <div class="flex items-center gap-1.5">
                <h4 class="truncate text-sm font-semibold" :class="{ 'privacy-blur': privacyMode }">
                  {{ resolvedDisplayName }}
                </h4>
                <span class="session-detail-type-badge shrink-0 rounded-full px-2 py-0.5 text-[10px] font-medium">
                  {{ resolvedIsGroup ? '群聊' : '私聊' }}
                </span>
              </div>
              <p class="mt-0.5 truncate text-xs opacity-65" :class="{ 'privacy-blur': privacyMode }">
                {{ fastData.wxid }}
              </p>
              <p v-if="fastData.alias && fastData.alias !== fastData.wxid" class="truncate text-xs opacity-65" :class="{ 'privacy-blur': privacyMode }">
                微信号：{{ fastData.alias }}
              </p>
              <p v-if="fastData.enterpriseName" class="session-detail-enterprise mt-0.5 truncate text-[11px]" :class="{ 'privacy-blur': privacyMode }">
                @{{ fastData.enterpriseName }}
              </p>
            </div>
          </div>

          <dl class="mt-3 space-y-1.5 border-t pt-2.5 text-xs">
            <div v-if="fastData.remark && fastData.remark !== resolvedDisplayName" class="flex justify-between gap-2">
              <dt class="opacity-60">备注</dt>
              <dd class="truncate font-medium" :class="{ 'privacy-blur': privacyMode }">{{ fastData.remark }}</dd>
            </div>
            <div v-if="fastData.nickname && fastData.nickname !== resolvedDisplayName" class="flex justify-between gap-2">
              <dt class="opacity-60">昵称</dt>
              <dd class="truncate font-medium" :class="{ 'privacy-blur': privacyMode }">{{ fastData.nickname }}</dd>
            </div>
            <div v-if="resolvedIsGroup && fastData.memberCount != null" class="flex justify-between gap-2">
              <dt class="opacity-60">群成员数</dt>
              <dd class="font-medium tabular-nums">{{ fastData.memberCount }} 人</dd>
            </div>
            <div v-if="!resolvedIsGroup && fastData.region" class="flex justify-between gap-2">
              <dt class="opacity-60">地区</dt>
              <dd class="truncate font-medium" :class="{ 'privacy-blur': privacyMode }">{{ fastData.region }}</dd>
            </div>
            <div v-if="!resolvedIsGroup && fastData.source" class="flex justify-between gap-2">
              <dt class="opacity-60">来源</dt>
              <dd class="truncate font-medium" :class="{ 'privacy-blur': privacyMode }">{{ fastData.source }}</dd>
            </div>
            <div v-if="fastData.firstMessageTimeText || fastData.firstMessageTime" class="flex items-center justify-between gap-2">
              <dt class="opacity-60">首条消息</dt>
              <dd class="font-medium tabular-nums">{{ fastData.firstMessageTimeText || formatTimestamp(fastData.firstMessageTime) }}</dd>
            </div>
            <div v-if="fastData.lastMessageTimeText || fastData.lastMessageTime" class="flex justify-between gap-2">
              <dt class="opacity-60">最近消息</dt>
              <dd class="font-medium tabular-nums">{{ fastData.lastMessageTimeText || formatTimestamp(fastData.lastMessageTime) }}</dd>
            </div>
          </dl>

          <div v-if="resolvedIsGroup && (fastData.announcementSummary || fastData.announcement)" class="mt-2.5 rounded-lg bg-black/[0.03] dark:bg-white/[0.04] p-2 text-xs">
            <div class="mb-1 text-[11px] font-medium opacity-65">群公告摘要</div>
            <p class="line-clamp-3 whitespace-pre-wrap break-words leading-5" :class="{ 'privacy-blur': privacyMode }">
              {{ fastData.announcementSummary || fastData.announcement }}
            </p>
          </div>

          <div v-if="canShowStyle" class="mt-3 flex flex-wrap gap-1.5">
            <button
              type="button"
              class="session-detail-pill-btn key-glass key-glass-btn rounded-full px-2.5 py-1 text-xs transition"
              :class="{ 'key-glass-accent is-active': styleOpen }"
              data-testid="reply-style-toggle"
              :aria-expanded="styleOpen"
              @click="styleOpen = !styleOpen; if (styleOpen) { memoryOpen = false; graphOpen = false }"
            >
              <span>{{ styleOpen ? '收起表达画像' : '我的表达画像' }}</span>
            </button>
            <button
              type="button"
              class="session-detail-pill-btn key-glass key-glass-btn rounded-full px-2.5 py-1 text-xs transition"
              :class="{ 'key-glass-accent is-active': memoryOpen }"
              data-testid="contact-memory-toggle"
              :aria-expanded="memoryOpen"
              @click="memoryOpen = !memoryOpen; if (memoryOpen) styleOpen = false"
            >
              <span>{{ memoryOpen ? '收起记忆' : '联系人记忆' }}</span>
            </button>
            <button
              type="button"
              class="session-detail-pill-btn key-glass key-glass-btn rounded-full px-2.5 py-1 text-xs transition"
              :class="{ 'key-glass-accent is-active': graphOpen }"
              data-testid="contact-relation-graph-toggle"
              :aria-expanded="graphOpen"
              @click="graphOpen = !graphOpen; if (graphOpen) styleOpen = false"
            >
              <span>{{ graphOpen ? '收起关系图' : '关系图' }}</span>
            </button>
          </div>
        </template>
      </section>

      <ReplyStylePanel
        v-if="styleOpen && canShowStyle"
        :key="JSON.stringify([account, username, extraData.selfUsername, fastData.snapshotGeneration])"
        :account="account"
        :owner="extraData.selfUsername"
        :username="username"
        :generation="fastData.snapshotGeneration"
        :groups="extraData.commonGroups"
      />
      <ContactMemoryPanel
        v-if="memoryOpen && canShowStyle"
        :key="JSON.stringify([account, username, extraData.selfUsername, fastData.snapshotGeneration])"
        :scope="{ account, username, owner: extraData.selfUsername, snapshotGeneration: fastData.snapshotGeneration }"
        @changed="onMemoryChanged"
        @locked="onPanelLocked"
      />
      <ContactRelationGraph
        v-if="graphOpen && canShowStyle"
        :key="JSON.stringify([account, username, extraData.selfUsername, fastData.snapshotGeneration])"
        :scope="{ account, username, owner: extraData.selfUsername, snapshotGeneration: fastData.snapshotGeneration }"
        :contact-name="resolvedDisplayName"
        :privacy-mode="privacyMode"
        :can-open-related-chat="canOpenRelatedChat"
        :invalidation="graphInvalidation"
        @open-chat="$emit('open-chat', $event)"
        @jump-message="(anchorId, label) => $emit('jump-shard', anchorId, label)"
        @locked="onPanelLocked"
      />

      <!-- Session Matters Card (Read-only + complete / jump to source) -->
      <section class="session-detail-card bento-card rounded-[16px] p-3.5 space-y-2" aria-label="本会话待办事项" data-testid="session-detail-matters-section">
        <div class="flex items-center justify-between gap-2">
          <div class="flex items-center gap-1.5 min-w-0">
            <h4 class="text-xs font-semibold opacity-75">本会话待办事项</h4>
            <span
              v-if="!privacyMode && !suspended && !mattersLocked && !mattersLoading && !mattersError"
              class="rounded-full bg-black/5 dark:bg-white/10 px-1.5 py-0.5 text-[10px] tabular-nums opacity-75"
              data-testid="session-detail-matters-count"
            >
              {{ sortedSessionMatters.length }} 项
            </span>
            <span
              v-if="!privacyMode && !suspended && !mattersLocked && overdueMatterCount > 0"
              class="rounded-full bg-red-100 dark:bg-red-950/60 px-1.5 py-0.5 text-[10px] font-medium text-red-700 dark:text-red-300 tabular-nums"
              data-testid="session-detail-matters-overdue-badge"
            >
              逾期 {{ overdueMatterCount }}
            </span>
          </div>
          <button
            v-if="!privacyMode && !suspended"
            type="button"
            class="session-detail-link-btn text-[11px] opacity-75 hover:opacity-100 disabled:opacity-40"
            :disabled="mattersLoading || !account || !username"
            data-testid="session-detail-matters-refresh-btn"
            @click="loadMatters()"
          >
            {{ mattersLoading ? '读取中…' : '刷新' }}
          </button>
        </div>

        <p v-if="privacyMode" class="text-xs opacity-65" data-testid="session-detail-matters-privacy">
          隐私模式已开启，已隐藏本会话待办事项。
        </p>

        <p v-else-if="suspended" class="text-xs opacity-65" role="status" data-testid="session-detail-matters-suspended">
          桌面已锁定或服务切换中，待办事项读取已暂停。
        </p>

        <div
          v-else-if="mattersLocked"
          class="rounded-lg border border-amber-200 dark:border-amber-800 bg-amber-50 dark:bg-amber-950/40 p-2.5 text-xs text-amber-800 dark:text-amber-200 space-y-1.5"
          role="alert"
          data-testid="session-detail-matters-locked"
        >
          <p class="break-words">{{ mattersError || '应用已锁定，待办事项读取已暂停。' }}</p>
          <button
            type="button"
            class="rounded border border-amber-300 dark:border-amber-700 px-2 py-0.5 text-[11px] font-medium hover:bg-amber-100 dark:hover:bg-amber-900/40"
            data-testid="session-detail-matters-retry-btn"
            @click="loadMatters()"
          >
            重新加载
          </button>
        </div>

        <div v-else-if="mattersLoading" class="space-y-2" role="status" data-testid="session-detail-matters-loading">
          <div class="text-xs opacity-65">正在加载本会话待办事项…</div>
          <div class="h-10 rounded-lg bg-gray-200 dark:bg-gray-700 animate-pulse" />
        </div>

        <div
          v-else-if="mattersError"
          class="rounded-lg border border-red-200 dark:border-red-800 bg-red-50 dark:bg-red-950/40 p-2.5 text-xs text-red-700 dark:text-red-300 space-y-2"
          role="alert"
          data-testid="session-detail-matters-error"
        >
          <p class="break-words" :class="{ 'privacy-blur': privacyMode }">{{ mattersError }}</p>
          <button
            type="button"
            class="rounded border border-red-300 dark:border-red-700 px-2 py-0.5 text-[11px] font-medium hover:bg-red-100 dark:hover:bg-red-900/40"
            data-testid="session-detail-matters-retry-btn"
            @click="loadMatters()"
          >
            重试待办事项
          </button>
        </div>

        <template v-else>
          <p
            v-if="matterActionError"
            class="rounded-lg border border-red-200 dark:border-red-800 bg-red-50 dark:bg-red-950/40 p-2 text-xs text-red-700 dark:text-red-300 break-words"
            role="alert"
            data-testid="session-detail-matters-action-error"
          >
            {{ matterActionError }}
          </p>
          <p v-if="sortedSessionMatters.length === 0" class="text-xs opacity-60" data-testid="session-detail-matters-empty">
            本会话暂无未完成事项
          </p>
          <ul v-else class="space-y-1.5" data-testid="session-detail-matters-list">
            <li
              v-for="item in sortedSessionMatters"
              :key="item.id"
              class="session-metric-tile bento-card rounded-[12px] p-2.5 text-xs space-y-1.5"
              :data-matter-id="item.id"
              data-testid="session-detail-matter-row"
            >
              <div class="flex items-start gap-2">
                <input
                  type="checkbox"
                  class="session-detail-checkbox mt-0.5 shrink-0 cursor-pointer"
                  :checked="false"
                  :disabled="!!completingMatterIds[item.id]"
                  :aria-label="`标记完成：${item.title}`"
                  data-testid="session-detail-matter-complete"
                  @change="completeMatter(item, $event)"
                />
                <div class="min-w-0 flex-1 space-y-0.5">
                  <div class="flex items-center gap-1.5">
                    <span
                      class="shrink-0 rounded-full px-1.5 py-0.2 text-[10px] font-medium"
                      :class="isMatterOverdue(item)
                        ? 'bg-red-100 text-red-700 dark:bg-red-950/60 dark:text-red-300'
                        : item.status === 'in_progress'
                          ? 'session-detail-type-badge'
                          : 'bg-black/5 dark:bg-white/10 opacity-75'"
                    >
                      {{ matterStatusLabel(item) }}
                    </span>
                    <span class="min-w-0 flex-1 break-words font-medium" :class="{ 'privacy-blur': privacyMode }">
                      {{ item.title }}
                    </span>
                  </div>
                  <div
                    class="text-[11px] tabular-nums"
                    :class="isMatterOverdue(item) ? 'text-red-600 dark:text-red-300 font-medium' : 'opacity-65'"
                  >
                    {{ formatMatterDue(item) }}
                  </div>
                </div>
              </div>
              <div class="flex items-center justify-end gap-2">
                <span v-if="completingMatterIds[item.id]" class="mr-auto text-[11px] opacity-65">正在更新…</span>
                <button
                  type="button"
                  class="session-detail-pill-btn key-glass key-glass-btn rounded-full px-2.5 py-0.5 text-[11px] transition disabled:opacity-45"
                  :disabled="!resolveMatterChatAnchor(item) || !!completingMatterIds[item.id]"
                  :title="resolveMatterChatAnchor(item) ? '定位本会话中的原消息气泡' : '该事项来源没有当前会话可定位的原消息锚点'"
                  data-testid="session-detail-matter-jump"
                  @click="jumpToMatterSource(item)"
                >
                  <span>跳回原消息</span>
                </button>
              </div>
            </li>
          </ul>
        </template>
      </section>

      <!-- Phase 2: Deep Stats (Abortable & Cached) -->
      <section class="space-y-3" data-testid="session-detail-extra-section">
        <div
          v-if="fastLoading || (extraLoading && (!extraData || displayExtraError))"
          class="session-detail-card bento-card rounded-[16px] p-3.5 space-y-2.5"
          data-testid="session-detail-extra-loading"
        >
          <div class="flex items-center justify-between text-xs opacity-70">
            <span>正在汇总深度统计与分片分布…</span>
            <span class="session-detail-spinner h-3.5 w-3.5 rounded-full border-2 border-t-transparent animate-spin" />
          </div>
          <div class="grid grid-cols-2 gap-2">
            <div class="h-14 rounded-lg bg-gray-200 dark:bg-gray-700 animate-pulse" />
            <div class="h-14 rounded-lg bg-gray-200 dark:bg-gray-700 animate-pulse" />
          </div>
          <div class="h-20 rounded-lg bg-gray-200 dark:bg-gray-700 animate-pulse" />
        </div>

        <div
          v-else-if="displayExtraError"
          class="rounded-xl border border-red-200 dark:border-red-800 bg-red-50 dark:bg-red-950/40 p-3 text-xs text-red-700 dark:text-red-300 space-y-2"
          role="alert"
          data-testid="session-detail-extra-error"
        >
          <p class="font-medium">深度统计加载失败</p>
          <p class="break-words">{{ displayExtraError }}</p>
          <button
            type="button"
            class="rounded border border-red-300 dark:border-red-700 px-2.5 py-1 text-[11px] font-medium hover:bg-red-100 dark:hover:bg-red-900/40"
            data-testid="session-detail-extra-retry-btn"
            @click="refreshAll"
          >
            重新统计
          </button>
        </div>

        <template v-else-if="extraData">
          <!-- Overview Numbers -->
          <div class="session-detail-card bento-card rounded-[16px] p-3.5 space-y-2.5">
            <div class="flex items-center justify-between">
              <h4 class="text-xs font-semibold opacity-75">消息体量与互动占比</h4>
              <span v-if="extraLoading" class="session-detail-accent-text text-[11px]">刷新中…</span>
            </div>
            <div class="grid grid-cols-2 gap-2">
              <button
                type="button"
                class="session-metric-tile bento-card rounded-[13px] p-2.5 text-left transition"
                title="查看本会话全部消息"
                data-testid="detail-metric-total"
                @click="$emit('open-messages')"
              >
                <div class="text-[11px] opacity-65">总消息数</div>
                <div class="mt-0.5 text-lg font-bold tabular-nums">{{ formatCount(extraData.totalMessages) }}</div>
              </button>
              <button
                type="button"
                class="session-metric-tile bento-card rounded-[13px] p-2.5 text-left transition disabled:opacity-60"
                data-testid="detail-metric-mine"
                :aria-pressed="isSenderActive(extraData.selfUsername)"
                :disabled="!extraData.myMessageCount && !isSenderActive(extraData.selfUsername)"
                :title="isSenderActive(extraData.selfUsername) ? '清除按人筛选' : '只看我的发言'"
                @click="toggleSenderFilter({ username: extraData.selfUsername, displayName: '我' })"
              >
                <div class="text-[11px] opacity-65">我的发言</div>
                <div class="mt-0.5 flex items-baseline gap-1.5">
                  <span class="text-lg font-bold tabular-nums">{{ formatCount(extraData.myMessageCount) }}</span>
                  <span class="session-detail-accent-text text-xs font-medium tabular-nums">{{ formatPercent(extraData.myMessageRatio) }}</span>
                </div>
              </button>
            </div>
            <div class="session-detail-progress-track h-1.5 w-full overflow-hidden rounded-full" aria-hidden="true">
              <div
                class="session-detail-progress-fill h-full rounded-full transition-[width]"
                :style="{ width: `${extraData.myMessageRatio * 100}%` }"
              />
            </div>
          </div>

          <details v-if="!resolvedIsGroup && replyStats" class="session-detail-card bento-card rounded-[16px] p-3.5 text-xs"
            :class="{ 'privacy-blur': privacyMode }" data-testid="session-reply-intervals">
            <summary class="cursor-pointer">
              <span class="font-semibold">回复间隔中位数</span>
              <span class="mt-2 grid grid-cols-2 gap-2">
                <span v-for="(label, side) in { mine: '我回复对方', theirs: '对方回复我' }" :key="side"
                  class="session-metric-tile bento-card rounded-[13px] p-2.5">
                  <span>{{ label }}</span>
                  <strong class="my-1 block text-base tabular-nums">{{ formatGap(replyStats[side].medianSeconds) }}</strong>
                  <span class="opacity-70">{{ formatCount(replyStats[side].samples) }} 个样本</span>
                </span>
              </span>
              <span v-if="replyStats.first" class="mt-2 block opacity-75">
                覆盖 {{ localDate(new Date(replyStats.first * 1000)) }} 至 {{ localDate(new Date(replyStats.last * 1000)) }}
              </span>
              <span v-if="replyStats.undated || replyStats.unknownSenders" class="mt-1 block">存在未计入的消息，展开查看</span>
            </summary>
            <p class="mt-2 leading-relaxed">合并本地分片并排除系统消息。从上一方最后一句到另一方第一句计一次，连续发言不重复计数。间隔不是已读时间。</p>
            <p v-if="replyStats.unknownSenders" class="mt-1">{{ formatTimestamp(replyStats.unknownFirst) }} 至
              {{ formatTimestamp(replyStats.unknownLast) }} 有 {{ replyStats.unknownSenders }} 条发言人未知，不跨这些消息计算。</p>
            <p v-if="replyStats.undated" class="mt-1">{{ replyStats.undated }} 条缺少时间，无法归入日期。</p>
            <p class="mt-1 opacity-75">仅限当前快照，不含未保存的聊天记录。</p>
          </details>

          <!-- Per-kind Breakdown (clickable -> chat filter) -->
          <div class="session-detail-card bento-card rounded-[16px] p-3.5 space-y-2">
            <div class="flex items-center justify-between">
              <h4 class="text-xs font-semibold opacity-75">分类统计（点击筛选）</h4>
            </div>
            <div class="grid grid-cols-3 gap-1.5" data-testid="session-detail-kind-grid">
              <button
                v-for="item in kindBreakdownItems"
                :key="item.key"
                type="button"
                class="session-kind-chip bento-card flex flex-col items-start rounded-[12px] px-2 py-1.5 text-left transition disabled:opacity-45"
                :disabled="item.count === 0"
                :aria-pressed="activeKindFilter === item.filterValue"
                :data-testid="`detail-kind-${item.key}`"
                :title="`筛选 ${item.label} 消息`"
                @click="$emit('filter-kind', item.filterValue)"
              >
                <span class="text-[11px] opacity-65">{{ item.label }}</span>
                <span class="text-xs font-semibold tabular-nums">{{ formatCount(item.count) }}</span>
              </button>
            </div>
          </div>

          <!-- Group Chat: Top Active Senders (clickable -> Phase A sender filter) -->
          <div
            v-if="resolvedIsGroup && Array.isArray(extraData.topSenders)"
            class="session-detail-card bento-card rounded-[16px] p-3.5 space-y-2"
            data-testid="session-detail-top-senders"
          >
            <div class="flex items-center justify-between">
              <h4 class="text-xs font-semibold opacity-75">活跃发言榜（点击只看 Ta）</h4>
              <button
                v-if="activeSenderFilter"
                type="button"
                class="session-detail-accent-text text-[11px] hover:underline"
                @click="$emit('filter-sender', null)"
              >
                清除按人筛选
              </button>
            </div>
            <p v-if="extraData.topSenders.length === 0" class="text-xs opacity-60">暂无发言记录</p>
            <div v-else class="space-y-1.5">
              <button
                v-for="(sender, idx) in extraData.topSenders"
                :key="sender.username || idx"
                type="button"
                class="session-sender-row flex w-full items-center gap-2 rounded-[12px] border px-2 py-1.5 text-left text-xs transition"
                :class="isSenderActive(sender.username) ? 'is-active' : ''"
                :data-sender-username="sender.username"
                data-testid="detail-top-sender-row"
                @click="toggleSenderFilter(sender)"
              >
                <span class="w-4 shrink-0 text-center text-[11px] font-semibold opacity-55 tabular-nums">{{ idx + 1 }}</span>
                <SessionDetailPortrait
                  :key="portraitRevision"
                  :src="sender.avatar"
                  :name="sender.displayName"
                  :initial="String(sender.displayName || sender.username || '?').charAt(0)"
                  class="h-6 w-6 rounded-md text-[10px]"
                  :class="{ 'privacy-blur': privacyMode }"
                  data-testid="session-detail-row-avatar"
                />
                <span class="min-w-0 flex-1 truncate" :class="{ 'privacy-blur': privacyMode }">
                  {{ sender.displayName || sender.username }}
                  <span v-if="sender.isSelf" class="session-detail-accent-text ml-1 text-[10px]">(我)</span>
                </span>
                <span class="shrink-0 tabular-nums text-[11px] opacity-75">
                  {{ formatCount(sender.count) }} · {{ formatPercent(sender.ratio) }}
                </span>
              </button>
            </div>
          </div>

          <!-- Private Chat: Common Groups -->
          <div
            v-if="!resolvedIsGroup && Array.isArray(extraData.commonGroups)"
            class="session-detail-card bento-card rounded-[16px] p-3.5 space-y-2"
            data-testid="session-detail-common-groups"
          >
            <div class="flex items-center justify-between">
              <h4 class="text-xs font-semibold opacity-75">共同群聊</h4>
              <span class="text-[11px] opacity-60 tabular-nums">{{ extraData.commonGroupCount ?? extraData.commonGroups.length }} 个</span>
            </div>
            <p v-if="extraData.commonGroups.length === 0" class="text-xs opacity-60">暂无共同群聊</p>
            <div v-else class="space-y-1">
              <button
                v-for="group in extraData.commonGroups"
                :key="group.username"
                type="button"
                class="flex w-full items-center gap-2 rounded-[12px] px-2 py-1.5 text-left text-xs transition hover:bg-black/[0.04] dark:hover:bg-white/[0.05]"
                :data-group-username="group.username"
                data-testid="detail-common-group-row"
                :disabled="!canOpenRelatedChat"
                @click="$emit('open-chat', { username: group.username, displayName: group.displayName, avatar: group.avatar, isGroup: true })"
              >
                <SessionDetailPortrait
                  :key="portraitRevision"
                  :src="group.avatar"
                  :name="group.displayName"
                  initial="群"
                  class="h-7 w-7 rounded-md text-[11px]"
                  :class="{ 'privacy-blur': privacyMode }"
                  data-testid="session-detail-row-avatar"
                />
                <span class="min-w-0 flex-1 truncate" :class="{ 'privacy-blur': privacyMode }">{{ group.displayName || group.username }}</span>
                <span v-if="group.memberCount != null" class="shrink-0 text-[11px] opacity-60 tabular-nums">{{ group.memberCount }}人</span>
              </button>
            </div>
          </div>

          <!-- Shard Distribution (message_*.db) -->
          <div
            v-if="Array.isArray(extraData.shardDistribution)"
            class="session-detail-card bento-card rounded-[16px] p-3.5 space-y-2"
            data-testid="session-detail-shards"
          >
            <div class="flex items-center justify-between">
              <h4 class="text-xs font-semibold opacity-75">数据库分片分布</h4>
              <span class="text-[11px] opacity-60 tabular-nums">{{ extraData.shardDistribution.length }} 个分片</span>
            </div>
            <p v-if="extraData.shardDistribution.length === 0" class="text-xs opacity-60">暂无分片分布数据</p>
            <div v-else class="space-y-2">
              <button
                v-for="shard in extraData.shardDistribution"
                type="button"
                :disabled="!shard.firstAnchorId"
                :title="shard.firstAnchorId ? '定位到该分片的首条消息' : '此分片缺少可定位的消息编号'"
                @click="$emit('jump-shard', shard.firstAnchorId, shard.dbName)"
                :key="`${shard.dbName}:${shard.tableName}`"
                class="session-shard-row block w-full space-y-1 rounded-[10px] text-left text-xs disabled:opacity-60"
                data-testid="detail-shard-row"
              >
                <div class="flex items-center justify-between gap-2">
                  <span class="truncate font-mono text-[11px]">{{ shard.dbName }}</span>
                  <span class="shrink-0 tabular-nums text-[11px] opacity-75">
                    {{ formatCount(shard.messageCount) }} 条 ({{ formatPercent(shard.ratio) }})
                  </span>
                </div>
                <div class="session-detail-progress-track h-1.5 w-full overflow-hidden rounded-full">
                  <div
                    class="session-detail-progress-fill h-full rounded-full"
                    :style="{ width: `${Math.max(2, Math.min(100, Number(shard.ratio || 0) * 100))}%` }"
                  />
                </div>
                <div v-if="shard.fileSizeBytes != null" class="text-[10px] opacity-55 tabular-nums">
                  分片大小：{{ formatBytes(shard.fileSizeBytes) }}
                  <span class="float-right">{{ shard.firstAnchorId ? '定位首条消息' : '无可用定位' }}</span>
                </div>
              </button>
            </div>
          </div>
        </template>
      </section>
    </div>
  </aside>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useApi } from '~/composables/useApi'
import { useMattersApi } from '~/composables/useMattersApi'
import { localDate } from '~/composables/useTimeMachine'
import { useDesktopSuspended } from '~/composables/useDesktopSuspended'
import { isAbortError } from '~/utils/abort'
import SessionDetailPortrait from './SessionDetailPortrait.vue'
import ContactMemoryPanel from './ContactMemoryPanel.vue'
import ContactRelationGraph from './ContactRelationGraph.vue'
import ReplyStylePanel from './ReplyStylePanel.vue'

const KIND_SPECS = Object.freeze([
  { key: 'text', label: '文本', filterValue: 'text' },
  { key: 'image', label: '图片', filterValue: 'image' },
  { key: 'video', label: '视频', filterValue: 'video' },
  { key: 'emoji', label: '表情', filterValue: 'emoji' },
  { key: 'voice', label: '语音', filterValue: 'voice' },
  { key: 'file', label: '文件', filterValue: 'file' },
  { key: 'link', label: '链接', filterValue: 'link' },
  { key: 'transfer', label: '转账', filterValue: 'transfer' },
  { key: 'redPacket', label: '红包', filterValue: 'redPacket' },
  { key: 'call', label: '通话', filterValue: 'voip' },
  { key: 'quote', label: '引用', filterValue: 'quote' },
  { key: 'location', label: '位置', filterValue: 'location' }
])

const props = defineProps({
  open: { type: Boolean, default: false },
  account: { type: String, default: '' },
  username: { type: String, default: '' },
  contact: { type: Object, default: null },
  snapshotGeneration: String,
  privacyMode: { type: Boolean, default: false },
  activeSenderFilter: { type: String, default: '' },
  activeKindFilter: { type: String, default: '' },
  canPopout: { type: Boolean, default: false },
  minutesEnabled: Boolean,
  jumpDisabled: Boolean,
  exportDisabled: Boolean,
  canOpenRelatedChat: { type: Boolean, default: true },
  showModeSwitch: { type: Boolean, default: false },
  api: { type: Object, default: null },
  mattersApi: { type: Object, default: null }
})

const emit = defineEmits(['close', 'switch-ai', 'filter-kind', 'filter-sender', 'open-chat', 'open-insights', 'open-chat-minutes', 'open-export', 'open-messages', 'jump-first', 'jump-shard', 'open-popout'])

const api = props.api ?? useApi()
const getMattersApi = () => props.mattersApi ?? useMattersApi()
const drawerInstanceId = `session-detail-${Math.random().toString(36).slice(2)}`

const fastData = ref(null)
const fastLoading = ref(false)
const fastError = ref('')

const extraData = ref(null)
const extraLoading = ref(false)
const extraError = ref('')
const sessionMatters = ref([])
const mattersLoading = ref(false)
const mattersError = ref('')
const matterActionError = ref('')
const mattersLocked = ref(false)
const completingMatterIds = ref({})
const matterClock = ref(Date.now())
const portraitRevision = ref(0)
const styleOpen = ref(false)
const memoryOpen = ref(false)
const graphOpen = ref(false)
const graphInvalidation = ref({ seq: 0, action: '', id: null, revision: null })
const suspended = useDesktopSuspended()
const displayExtraError = computed(() => {
  if (extraError.value) return extraError.value
  if (extraData.value && ((fastData.value && fastData.value.snapshotGeneration !== extraData.value.snapshotGeneration)
    || (props.snapshotGeneration && props.snapshotGeneration !== extraData.value.snapshotGeneration))) {
    return '聊天快照在读取期间已更新，请刷新会话详情。'
  }
  return ''
})

let fastController = null
let extraController = null
let mattersController = null
let requestSeq = 0
let mattersSeq = 0

const isLockedError = (error) => Number(error?.status || error?.statusCode || error?.response?.status || 0) === 423

const extractErrorMessage = (error, fallback) => {
  const code = String(error?.code || error?.detail?.code || error?.data?.detail?.code || '').trim()
  const raw = error?.message || error?.detail?.message || error?.data?.detail?.message || fallback
  const msg = String(raw || fallback).trim()
  return code && !msg.includes(code) ? `${code}：${msg}` : msg
}

const extractMatterError = (error, fallback) => {
  if (typeof error?.data?.detail === 'string' && error.data.detail.trim()) {
    return error.data.detail.trim()
  }
  return extractErrorMessage(error, fallback)
}

const abortFast = () => {
  const ctrl = fastController
  fastController = null
  if (ctrl && !ctrl.signal.aborted) {
    ctrl.abort()
  }
}

const abortExtra = () => {
  const ctrl = extraController
  extraController = null
  if (ctrl && !ctrl.signal.aborted) {
    ctrl.abort()
  }
}

const abortMatters = () => {
  const ctrl = mattersController
  mattersController = null
  if (ctrl && !ctrl.signal.aborted) {
    ctrl.abort()
  }
}

const clearMatters = ({ locked = false, errorMessage = '' } = {}) => {
  mattersSeq += 1
  abortMatters()
  sessionMatters.value = []
  mattersLoading.value = false
  mattersError.value = errorMessage
  matterActionError.value = ''
  mattersLocked.value = locked
  completingMatterIds.value = {}
}

const abortFastAndExtra = () => {
  requestSeq += 1
  abortFast()
  abortExtra()
  fastLoading.value = false
  extraLoading.value = false
}

const abortAll = () => {
  abortFastAndExtra()
  mattersSeq += 1
  abortMatters()
  mattersLoading.value = false
}

const resolvedIsGroup = computed(() => {
  if (typeof fastData.value?.isGroup === 'boolean') return fastData.value.isGroup
  if (typeof extraData.value?.isGroup === 'boolean') return extraData.value.isGroup
  if (typeof props.contact?.isGroup === 'boolean') return props.contact.isGroup
  return String(props.username || '').trim().endsWith('@chatroom')
})
const canShowStyle = computed(() => fastData.value && extraData.value && !displayExtraError.value &&
  !resolvedIsGroup.value && !suspended.value && !props.privacyMode && props.username !== extraData.value.selfUsername)

const resolvedDisplayName = computed(() => {
  return String(
    fastData.value?.displayName
    || fastData.value?.remark
    || fastData.value?.nickname
    || props.contact?.name
    || props.username
    || ''
  ).trim() || '未知会话'
})

const nonblank = value => typeof value === 'string' && value.trim().length > 0
const count = value => Number.isSafeInteger(value) && value >= 0
const ratio = value => Number.isFinite(value) && value >= 0 && value <= 1
const validReplies = stats => stats === null || (
  count(stats?.undated) && count(stats.unknownSenders) &&
  [stats.mine, stats.theirs].every(item => count(item?.samples) && (item.samples === 0
    ? item.medianSeconds === null : Number.isFinite(item.medianSeconds) && item.medianSeconds >= 0)) &&
  (stats.first === null ? stats.last === null && !stats.mine.samples && !stats.theirs.samples
    : count(stats.first) && stats.first > 0 && count(stats.last) && stats.last >= stats.first) &&
  (stats.unknownSenders === 0 || (count(stats.unknownFirst) && count(stats.unknownLast) && stats.unknownLast >= stats.unknownFirst))
)
const hasValidStats = data => (
  validReplies(data.replyIntervals) &&
  nonblank(data.snapshotGeneration) && nonblank(data.selfUsername) &&
  count(data.totalMessages) && count(data.myMessageCount) && data.myMessageCount <= data.totalMessages &&
  ratio(data.myMessageRatio) && KIND_SPECS.every(({ key }) => count(data.kindCounts?.[key])) &&
  Array.isArray(data.commonGroups) && data.commonGroups.every(group => nonblank(group?.username)) &&
  Array.isArray(data.topSenders) && data.topSenders.every(sender =>
    nonblank(sender?.username) && count(sender.count) && ratio(sender.ratio)) &&
  Array.isArray(data.shardDistribution) && data.shardDistribution.every(shard =>
    nonblank(shard?.dbName) && nonblank(shard.tableName) && count(shard.messageCount) &&
    count(shard.fileSizeBytes) && ratio(shard.ratio) && (shard.firstAnchorId === null || nonblank(shard.firstAnchorId)))
)

const kindBreakdownItems = computed(() => KIND_SPECS.map(spec => ({
  ...spec,
  count: extraData.value.kindCounts[spec.key]
})))

const formatCount = value => value.toLocaleString('zh-CN')

const formatPercent = (ratio) => {
  const pct = ratio * 100
  return pct > 0 && pct < 0.1 ? '<0.1%' : `${pct.toFixed(1)}%`
}

const replyStats = computed(() => extraData.value?.replyIntervals)
const formatGap = seconds => {
  if (seconds === null) return '暂无样本'
  if (seconds < 60) return `${seconds} 秒`
  const minutes = Math.floor(seconds / 60)
  return `${minutes} 分钟` + (seconds % 60 ? ` ${seconds % 60} 秒` : '')
}

const formatTimestamp = (value) => {
  if (value === null || value === undefined || value === '') return '—'
  let ms
  if (typeof value === 'number') {
    ms = value < 1e12 ? value * 1000 : value
  } else {
    const num = Number(value)
    ms = Number.isFinite(num) && String(value).trim() !== '' ? (num < 1e12 ? num * 1000 : num) : Date.parse(String(value))
  }
  if (!Number.isFinite(ms)) return String(value)
  return new Date(ms).toLocaleString('zh-CN', { hour12: false })
}

const formatBytes = (n) => {
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`
  return `${(n / (1024 * 1024 * 1024)).toFixed(2)} GB`
}

const isSenderActive = (senderUsername) => {
  const cur = String(props.activeSenderFilter || '').trim()
  return !!cur && cur === String(senderUsername || '').trim()
}

const toggleSenderFilter = (sender) => {
  const senderUsername = String(sender?.username || '').trim()
  if (!senderUsername) return
  if (isSenderActive(senderUsername)) {
    emit('filter-sender', null)
    return
  }
  emit('filter-sender', {
    username: senderUsername,
    displayName: String(sender?.displayName || senderUsername).trim() || senderUsername,
    avatar: String(sender?.avatar || '').trim()
  })
}

const loadFast = async (seqOverride = null) => {
  const reqAccount = String(props.account || '').trim()
  const reqUsername = String(props.username || '').trim()
  if (!props.open || !reqAccount || !reqUsername) return
  const seq = seqOverride ?? requestSeq
  abortFast()
  const controller = new AbortController()
  fastController = controller
  fastLoading.value = true
  fastError.value = ''
  try {
    const resp = await api.getChatSessionDetailFast({
      account: reqAccount,
      username: reqUsername,
      source: 'auto',
      signal: controller.signal
    })
    if (seq !== requestSeq || controller.signal.aborted) return
    if (resp?.status !== 'success' || !nonblank(resp.snapshotGeneration) || !nonblank(resp.wxid)) {
      throw new Error('会话基本信息响应无效')
    }
    if (resp.account !== reqAccount || resp.username !== reqUsername) {
      throw new Error('会话基本信息与当前会话不匹配')
    }
    fastData.value = resp
  } catch (error) {
    if (seq !== requestSeq || isAbortError(error, controller)) return
    fastData.value = null
    fastError.value = extractErrorMessage(error, '加载会话基本信息失败')
  } finally {
    if (fastController === controller) {
      fastController = null
      fastLoading.value = false
    }
  }
}

const loadExtra = async ({ refresh = false, seqOverride = null } = {}) => {
  const reqAccount = String(props.account || '').trim()
  const reqUsername = String(props.username || '').trim()
  if (!props.open || !reqAccount || !reqUsername) return
  const seq = seqOverride ?? requestSeq
  abortExtra()
  const controller = new AbortController()
  extraController = controller
  extraLoading.value = true
  extraError.value = ''
  try {
    const resp = await api.getChatSessionDetailExtra({
      account: reqAccount,
      username: reqUsername,
      source: 'auto',
      refresh: !!refresh,
      signal: controller.signal
    })
    if (seq !== requestSeq || controller.signal.aborted) return
    if (resp?.status !== 'success' || !hasValidStats(resp)) {
      throw new Error('会话深度统计响应无效')
    }
    if (resp.account !== reqAccount || resp.username !== reqUsername) {
      throw new Error('会话深度统计与当前会话不匹配')
    }
    extraData.value = resp
  } catch (error) {
    if (seq !== requestSeq || isAbortError(error, controller)) return
    extraData.value = null
    extraError.value = extractErrorMessage(error, '加载会话深度统计失败')
  } finally {
    if (extraController === controller) {
      extraController = null
      extraLoading.value = false
    }
  }
}

const loadAll = ({ refresh = false } = {}) => {
  abortFastAndExtra()
  if (refresh) portraitRevision.value += 1
  if (!props.open || !String(props.account || '').trim() || !String(props.username || '').trim()) {
    fastData.value = null
    extraData.value = null
    fastError.value = ''
    extraError.value = ''
    return
  }
  const seq = requestSeq
  if (!refresh) {
    fastData.value = null
    extraData.value = null
  }
  void loadFast(seq)
  void loadExtra({ refresh, seqOverride: seq })
}

const onMemoryChanged = (payload = {}) => {
  graphInvalidation.value = {
    seq: graphInvalidation.value.seq + 1,
    action: String(payload.action || ''),
    id: payload.id != null ? String(payload.id) : null,
    revision: typeof payload.revision === 'string' ? payload.revision : null,
  }
}

const onPanelLocked = () => {
  styleOpen.value = memoryOpen.value = graphOpen.value = false
  clearMatters({ locked: true, errorMessage: '应用已锁定，待办事项读取已暂停。' })
  graphInvalidation.value = {
    seq: graphInvalidation.value.seq + 1,
    action: 'locked',
    id: null,
    revision: null,
  }
}

const isValidSessionMatter = (item, account, username) => !!(
  item && typeof item === 'object'
  && item.account === account
  && nonblank(item.id)
  && Number.isSafeInteger(item.revision) && item.revision >= 1
  && typeof item.title === 'string'
  && ['todo', 'in_progress', 'done'].includes(item.status)
  && item.source && typeof item.source === 'object' && item.source.username === username
  && (item.due_at === null || (typeof item.due_at === 'number' && Number.isFinite(item.due_at)))
)

const isMatterOverdue = item => item.status !== 'done' && item.due_at !== null && item.due_at * 1000 < matterClock.value
const matterStatusLabel = item => (isMatterOverdue(item) ? '已逾期' : (item.status === 'in_progress' ? '进行中' : '待办'))
const formatMatterDue = item => (item.due_at === null
  ? '尚未安排期限'
  : `${isMatterOverdue(item) ? '已逾期 · ' : '期限 · '}${formatTimestamp(item.due_at)}`)

const sortedSessionMatters = computed(() => [...sessionMatters.value].sort((a, b) => {
  const aOverdue = isMatterOverdue(a) ? 0 : 1
  const bOverdue = isMatterOverdue(b) ? 0 : 1
  if (aOverdue !== bOverdue) return aOverdue - bOverdue
  const aHasDue = a.due_at !== null ? 0 : 1
  const bHasDue = b.due_at !== null ? 0 : 1
  if (aHasDue !== bHasDue) return aHasDue - bHasDue
  if (a.due_at !== null && b.due_at !== null && a.due_at !== b.due_at) return a.due_at - b.due_at
  return Number(b.updated_at || 0) - Number(a.updated_at || 0)
}))

const overdueMatterCount = computed(() => sessionMatters.value.filter(isMatterOverdue).length)

const loadMatters = async () => {
  const reqAccount = String(props.account || '').trim()
  const reqUsername = String(props.username || '').trim()
  if (!props.open || !reqAccount || !reqUsername || props.privacyMode || suspended.value) {
    clearMatters()
    return
  }
  mattersSeq += 1
  const seq = mattersSeq
  abortMatters()
  const controller = new AbortController()
  mattersController = controller
  mattersLoading.value = true
  mattersError.value = ''
  matterActionError.value = ''
  mattersLocked.value = false
  matterClock.value = Date.now()
  try {
    const resp = await getMattersApi().list(reqAccount, { signal: controller.signal, username: reqUsername })
    if (seq !== mattersSeq || controller.signal.aborted || !props.open || props.privacyMode || suspended.value
      || String(props.account || '').trim() !== reqAccount || String(props.username || '').trim() !== reqUsername) {
      return
    }
    if (!Array.isArray(resp) || resp.some(item => !isValidSessionMatter(item, reqAccount, reqUsername))) {
      throw new Error('本会话待办事项响应无效或与当前会话不匹配')
    }
    matterClock.value = Date.now()
    sessionMatters.value = resp.filter(item => item.status !== 'done')
  } catch (error) {
    if (seq !== mattersSeq || isAbortError(error, controller)) return
    if (isLockedError(error)) {
      clearMatters({ locked: true, errorMessage: extractMatterError(error, '应用已锁定，待办事项读取已暂停') })
      return
    }
    sessionMatters.value = []
    mattersError.value = extractMatterError(error, '加载本会话待办事项失败')
  } finally {
    if (mattersController === controller) {
      mattersController = null
    }
    if (seq === mattersSeq) {
      mattersLoading.value = false
    }
  }
}

const completeMatter = async (item, event) => {
  const reqAccount = String(props.account || '').trim()
  const reqUsername = String(props.username || '').trim()
  if (!item?.id || !reqAccount || !reqUsername || props.privacyMode || suspended.value || mattersLocked.value || completingMatterIds.value[item.id]) {
    if (event?.target) event.target.checked = false
    return
  }
  const seq = mattersSeq
  matterActionError.value = ''
  completingMatterIds.value = { ...completingMatterIds.value, [item.id]: true }
  try {
    const updated = await getMattersApi().update(reqAccount, item.id, { revision: item.revision, status: 'done' })
    if (seq !== mattersSeq || !props.open || props.privacyMode || suspended.value
      || String(props.account || '').trim() !== reqAccount || String(props.username || '').trim() !== reqUsername) {
      return
    }
    if (!isValidSessionMatter(updated, reqAccount, reqUsername) || updated.id !== item.id || updated.status !== 'done') {
      throw new Error('事项更新响应与当前事项不匹配，请刷新核对')
    }
    sessionMatters.value = sessionMatters.value.filter(current => current.id !== item.id)
    if (typeof window !== 'undefined' && typeof CustomEvent === 'function') {
      window.dispatchEvent(new CustomEvent('xwechat:matters-changed', {
        detail: { account: reqAccount, username: reqUsername, id: item.id, origin: drawerInstanceId },
      }))
    }
  } catch (error) {
    if (event?.target) event.target.checked = false
    if (seq !== mattersSeq) return
    if (isLockedError(error)) {
      clearMatters({ locked: true, errorMessage: extractMatterError(error, '应用已锁定，待办事项操作已暂停') })
      return
    }
    matterActionError.value = extractMatterError(error, '更新事项状态失败，请重试')
  } finally {
    if (seq === mattersSeq) {
      const next = { ...completingMatterIds.value }
      delete next[item.id]
      completingMatterIds.value = next
    }
  }
}

const resolveMatterChatAnchor = (item) => {
  const source = item?.source
  if (!source || typeof source !== 'object') return ''
  const anchor = String(source.anchor || '').trim()
  const lower = anchor.toLowerCase()
  if (source.source_kind === 'favorite' || source.source_kind === 'biz' || lower.startsWith('favorite:') || lower.startsWith('biz:')) {
    const oc = source.original_chat
    const reqUsername = String(props.username || '').trim()
    if (oc && typeof oc === 'object' && String(oc.username || '').trim() === reqUsername) {
      return String(oc.anchor || '').trim()
    }
    return ''
  }
  return anchor
}

const jumpToMatterSource = (item) => {
  const anchor = resolveMatterChatAnchor(item)
  if (!anchor || props.privacyMode || suspended.value || mattersLocked.value) return
  emit('jump-shard', anchor, '待办事项来源')
}

const onMattersChanged = (event) => {
  const detail = event?.detail
  if (detail?.origin === drawerInstanceId) return
  const reqAccount = String(props.account || '').trim()
  const reqUsername = String(props.username || '').trim()
  if (!props.open || !reqAccount || !reqUsername || props.privacyMode || suspended.value) return
  if (detail?.account && detail.account !== reqAccount) return
  if (detail?.username && detail.username !== reqUsername) return
  void loadMatters()
}

const refreshAll = () => {
  if (graphOpen.value) {
    graphInvalidation.value = {
      seq: graphInvalidation.value.seq + 1,
      action: 'refresh',
      id: null,
      revision: null,
    }
  }
  loadAll({ refresh: true })
  void loadMatters()
}

watch([() => props.privacyMode, suspended], () => { styleOpen.value = memoryOpen.value = graphOpen.value = false }, { flush: 'sync' })

watch(
  [() => props.open, () => props.account, () => props.username, () => props.privacyMode, suspended],
  () => {
    clearMatters()
  },
  { flush: 'sync' }
)

watch(
  [() => props.open, () => props.account, () => props.username, () => props.privacyMode, suspended],
  () => {
    if (props.open && String(props.account || '').trim() && String(props.username || '').trim() && !props.privacyMode && !suspended.value) {
      void loadMatters()
    } else {
      clearMatters()
    }
  },
  { immediate: true }
)

watch(
  [() => props.open, () => props.account, () => props.username, () => props.snapshotGeneration],
  () => {
    styleOpen.value = memoryOpen.value = graphOpen.value = false
    loadAll({ refresh: false })
  },
  { immediate: true }
)

onMounted(() => {
  if (typeof window !== 'undefined') {
    window.addEventListener('xwechat:matters-changed', onMattersChanged)
  }
})

onBeforeUnmount(() => {
  if (typeof window !== 'undefined') {
    window.removeEventListener('xwechat:matters-changed', onMattersChanged)
  }
  clearMatters()
  abortAll()
})

defineExpose({
  fastData,
  extraData,
  fastLoading,
  extraLoading,
  fastError,
  extraError,
  sessionMatters,
  mattersLoading,
  mattersError,
  loadMatters,
  refreshAll,
  abortAll
})
</script>

<style scoped>
.session-detail-drawer.resource-sidebar.island-drawer {
  background: var(--drawer-bg, var(--app-surface-bg, #f5faf8));
  border: 1px solid var(--island-border, var(--app-border, #dce7e2));
  border-radius: 20px;
  color: var(--txt-1, var(--app-text-primary, #132921));
}
.session-detail-drawer--overlay {
  position: absolute;
  inset: 0 0 0 auto;
  z-index: 40;
  box-shadow: var(--island-shadow, 0 12px 32px rgba(20, 118, 88, 0.08)), -12px 0 36px rgba(10, 42, 34, 0.18);
}
.session-detail-mode-tab {
  color: var(--txt-1, #132921);
}
.session-detail-mode-inactive {
  color: var(--txt-2, #466359);
}
.session-detail-mode-inactive:hover {
  color: var(--txt-1, #132921);
}
.session-detail-header {
  background: transparent;
  border-bottom-color: var(--hairline, var(--island-border, #dce7e2));
}
.session-detail-actions button {
  border-radius: 999px;
  padding: 7px 10px;
  color: var(--txt-1, #132921);
  font-weight: 500;
}
.session-detail-actions button:hover:not(:disabled) {
  color: var(--accent, #0e8254);
}
.session-detail-actions button:disabled {
  opacity: 0.45;
}
.session-detail-pill-btn {
  color: var(--txt-1, #132921);
}
.session-detail-pill-btn:hover:not(:disabled),
.session-detail-pill-btn.is-active {
  color: var(--accent, #0e8254);
}
.session-detail-close-btn {
  color: var(--txt-2, #466359);
}
.session-detail-close-btn:hover {
  color: var(--txt-1, #132921);
}
.session-detail-link-btn:hover:not(:disabled) {
  color: var(--accent, #0e8254);
}
.session-detail-type-badge {
  background: var(--accent-soft, rgba(18, 158, 104, 0.14));
  color: var(--accent, #0e8254);
}
.session-detail-enterprise {
  color: var(--ai-accent, #b5611a);
}
.session-detail-accent-text {
  color: var(--accent, #0e8254);
}
.session-detail-checkbox {
  accent-color: var(--accent, #0e8254);
}
.session-detail-spinner {
  border-color: var(--accent, #0e8254);
  border-top-color: transparent;
}
.session-detail-progress-track {
  background: var(--track-bg, rgba(202, 228, 220, 0.46));
}
.session-detail-progress-fill {
  background: var(--accent, #0e8254);
}
.session-detail-card dl {
  border-top-color: var(--hairline, var(--island-border, #dce7e2));
}
.session-metric-tile,
.session-kind-chip {
  background: color-mix(in srgb, var(--bento-bg, #ffffff) 78%, var(--track-bg, rgba(202, 228, 220, 0.46)));
  border: 1px solid var(--bento-border, var(--island-border, #dce7e2));
}
.session-metric-tile:hover:not(:disabled),
.session-kind-chip:hover:not(:disabled) {
  border-color: var(--accent, #0e8254);
}
.session-metric-tile[aria-pressed='true'],
.session-kind-chip[aria-pressed='true'] {
  border-color: var(--accent, #0e8254);
  background: var(--accent-soft, rgba(18, 158, 104, 0.14));
}
.session-sender-row {
  border-color: transparent;
}
.session-sender-row:hover {
  border-color: var(--bento-border, var(--island-border, #dce7e2));
  background: color-mix(in srgb, var(--bento-bg, #ffffff) 50%, transparent);
}
.session-sender-row.is-active {
  border-color: var(--accent, #0e8254);
  background: var(--accent-soft, rgba(18, 158, 104, 0.14));
}
.session-shard-row:enabled:hover {
  color: var(--accent, #0e8254);
}
</style>
