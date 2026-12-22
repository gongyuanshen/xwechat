<template>
  <aside
    ref="panelRef"
    id="group-members-sidebar"
    class="resource-sidebar group-members-sidebar island island-drawer relative flex h-full shrink-0 flex-col"
    :style="{ width: `${panelWidth}px` }"
    aria-label="群成员"
  >
    <div
      class="group-members-resizer absolute left-0 top-0 bottom-0 z-10 w-2 cursor-col-resize touch-none"
      :class="{ 'is-resizing': resizing }"
      role="separator"
      tabindex="0"
      aria-label="调整群成员栏宽度"
      aria-orientation="vertical"
      :aria-valuemin="minWidth"
      :aria-valuemax="maxWidth"
      :aria-valuenow="panelWidth"
      title="拖动调整宽度"
      @pointerdown="startResize"
      @lostpointercapture="finishResize"
      @keydown="resizeKeyboard"
    />

    <div class="resource-sidebar-header border-b px-3.5 py-3">
      <div class="flex items-center justify-between gap-2">
        <h3 class="resource-sidebar-title text-sm font-medium">群成员</h3>
        <div class="flex items-center gap-1.5">
          <span
            v-if="totalCount !== null"
            class="group-members-total-pill rounded-full px-2 py-0.5 text-[11px] font-medium tabular-nums"
            data-testid="group-members-total"
          >
            共 {{ totalCount }} 人
          </span>
          <button
            type="button"
            class="group-members-export-trigger key-glass key-glass-btn rounded-full px-2.5 py-0.5 text-[11px] font-medium transition disabled:cursor-not-allowed disabled:opacity-45"
            :disabled="!account || !username || desktopSuspended"
            aria-label="导出成员名单"
            title="导出成员名单（CSV / JSON）"
            data-testid="group-members-export-btn"
            @click="openExportPreview"
          >
            <span>导出成员名单</span>
          </button>
        </div>
      </div>

      <div
        v-if="totalCount !== null || ownerCount > 0 || adminCount > 0 || searchActive"
        class="mt-1.5 flex flex-wrap items-center gap-1.5 text-[11px]"
        data-testid="group-members-summary"
      >
        <span
          v-if="ownerCount > 0"
          class="group-members-summary-pill group-members-summary-pill--owner"
          data-testid="group-members-owner-count"
        >
          群主 {{ ownerCount }}
        </span>
        <span
          v-if="adminCount > 0"
          class="group-members-summary-pill group-members-summary-pill--admin"
          data-testid="group-members-admin-count"
        >
          管理员 {{ adminCount }}
        </span>
        <span
          v-if="searchActive && displayedMatchCount !== null"
          class="resource-sidebar-muted tabular-nums"
          data-testid="group-members-match-count"
        >
          匹配 {{ displayedMatchCount }} 人
        </span>
      </div>

      <div class="relative mt-2.5">
        <svg
          class="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 resource-sidebar-muted"
          fill="none"
          stroke="currentColor"
          viewBox="0 0 16 16"
          aria-hidden="true"
        >
          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M7.333 12.667A5.333 5.333 0 1 0 7.333 2a5.333 5.333 0 0 0 0 10.667ZM14 14l-2.9-2.9" />
        </svg>
        <input
          v-model="searchKeyword"
          type="search"
          class="group-members-search-input frosted-track w-full rounded-full py-1.5 pl-8 pr-7 text-xs outline-none transition"
          :class="{ 'privacy-blur': privacyMode }"
          aria-label="搜索群成员"
          placeholder="搜索群昵称、备注、昵称、微信号"
          data-testid="group-members-search-input"
        />
        <button
          v-if="searchKeyword"
          type="button"
          class="absolute right-1.5 top-1/2 flex h-5 w-5 -translate-y-1/2 items-center justify-center rounded-full resource-sidebar-muted hover:bg-black/5"
          aria-label="清空群成员搜索"
          title="清空搜索"
          data-testid="group-members-search-clear"
          @click="searchKeyword = ''"
        >
          <svg class="h-3 w-3" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
          </svg>
        </button>
      </div>

      <div
        v-if="activeSenderUsername"
        class="group-members-active-filter mt-2 flex items-center justify-between gap-2 rounded-md border px-2 py-1 text-[11px]"
        data-testid="group-members-active-filter"
      >
        <span class="min-w-0 truncate" :class="{ 'privacy-blur': privacyMode }">
          只看：<strong>{{ activeSenderLabel }}</strong>
        </span>
        <button
          type="button"
          class="shrink-0 font-medium underline hover:opacity-80"
          data-testid="group-members-clear-filter"
          @click="emit('filter-sender', null)"
        >
          取消筛选
        </button>
      </div>
    </div>

    <div ref="scrollRef" class="min-h-0 flex-1 overflow-y-auto px-2.5 py-2 scrollbar-custom" @scroll.passive="onScroll">
      <div v-if="displayedMembers.length" class="space-y-1.5" role="list" aria-label="群成员列表">
        <div
          v-for="member in displayedMembers"
          :key="member.username"
          role="listitem"
          class="group-member-row bento-card group flex items-center gap-2 rounded-[14px] px-2.5 py-2 transition"
          :class="{ 'is-filtered': isMemberFiltered(member) }"
          :data-member-username="member.username"
          :data-filtered="isMemberFiltered(member) ? 'true' : 'false'"
          data-testid="group-member-row"
          @contextmenu.prevent="openMemberContextMenu($event, member)"
        >
          <div
            class="flex min-w-0 flex-1 items-center gap-2"
            :class="{ 'privacy-blur': privacyMode }"
            @mouseenter="onMemberMouseEnter($event, member)"
            @mouseleave="onMemberMouseLeave"
          >
            <div class="flex h-8 w-8 shrink-0 items-center justify-center overflow-hidden rounded-md bg-gray-200 text-xs font-medium text-gray-500">
              <img
                v-if="member.avatar && !brokenAvatars[member.username]"
                :src="member.avatar"
                :alt="member.displayName"
                class="h-full w-full object-cover"
                loading="lazy"
                referrerpolicy="no-referrer"
                @error="brokenAvatars[member.username] = true"
              />
              <span v-else>{{ member.displayName.charAt(0) }}</span>
            </div>

            <div class="min-w-0 flex-1">
              <div class="flex items-center gap-1 min-w-0">
                <span class="truncate text-xs font-medium" :title="member.displayName">{{ member.displayName }}</span>
                <span
                  v-if="member.isOwner"
                  class="group-member-badge group-member-badge--owner shrink-0"
                  data-testid="member-badge-owner"
                >
                  群主
                </span>
                <span
                  v-else-if="member.isAdmin"
                  class="group-member-badge group-member-badge--admin shrink-0"
                  data-testid="member-badge-admin"
                >
                  管理员
                </span>
                <span
                  v-if="isSelfMember(member)"
                  class="group-member-badge group-member-badge--self shrink-0"
                  data-testid="member-badge-self"
                >
                  我
                </span>
              </div>

              <div
                v-if="memberSecondaryText(member) || member.recentMessageCount30d !== null"
                class="mt-0.5 flex items-center gap-1.5 text-[10px] resource-sidebar-muted min-w-0"
              >
                <span
                  v-if="memberSecondaryText(member)"
                  class="min-w-0 truncate"
                  :title="memberSecondaryText(member)"
                >
                  {{ memberSecondaryText(member) }}
                </span>
                <span
                  v-if="member.recentMessageCount30d !== null"
                  class="shrink-0 tabular-nums"
                  :title="`近 ${statsWindowDays} 天群内发言 ${member.recentMessageCount30d} 条`"
                  data-testid="member-stats-30d"
                >
                  近{{ statsWindowDays }}天 {{ member.recentMessageCount30d }} 条
                </span>
              </div>
            </div>
          </div>

          <div class="flex shrink-0 items-center gap-1">
            <button
              type="button"
              class="group-member-action-btn key-glass key-glass-btn rounded-full px-2 py-0.5 text-[11px] font-medium transition disabled:cursor-not-allowed disabled:opacity-40"
              :disabled="!canMentionMember(member)"
              :aria-disabled="!canMentionMember(member)"
              :aria-label="`@${member.displayName}`"
              :title="canMentionMember(member) ? `在输入框 @${member.displayName}` : mentionDisabledReason(member)"
              data-testid="member-action-mention"
              @click.stop="triggerMentionMember(member)"
            >
              <span>@Ta</span>
            </button>
            <button
              type="button"
              class="group-member-action-btn key-glass key-glass-btn rounded-full px-2 py-0.5 text-[11px] font-medium transition"
              :class="{ 'is-active key-glass-accent': isMemberFiltered(member) }"
              :aria-pressed="isMemberFiltered(member)"
              :aria-label="isMemberFiltered(member) ? `取消只看${member.displayName}的消息` : `只看${member.displayName}的消息`"
              :title="isMemberFiltered(member) ? '取消只看 Ta 的消息' : '只看 Ta 的消息'"
              data-testid="member-action-filter"
              @click.stop="triggerFilterSender(member)"
            >
              <span>{{ isMemberFiltered(member) ? '取消' : '只看' }}</span>
            </button>
          </div>
        </div>
      </div>

      <div v-if="error" class="mt-3 space-y-2" data-testid="group-members-error">
        <ErrorNotice :message="error" compact class="text-xs" />
        <button
          type="button"
          class="group-member-retry-btn key-glass key-glass-btn w-full rounded-full px-3 py-1.5 text-xs font-medium transition"
          data-testid="group-members-retry"
          @click="retryLoad"
        >
          <span>重新加载</span>
        </button>
      </div>

      <div v-if="loading || searchDebounceTimer" class="resource-sidebar-muted py-4 text-center text-xs" data-testid="group-members-loading">
        加载中...
      </div>
      <div
        v-else-if="!displayedMembers.length && !error"
        class="resource-sidebar-muted py-6 text-center text-xs"
        data-testid="group-members-empty"
      >
        {{ searchActive ? '未找到匹配的群成员' : '暂无群成员' }}
      </div>
    </div>
  </aside>

  <Teleport to="body">
    <div v-if="memberProfileOpen" ref="profileHost" class="fixed z-[160] w-[400px] max-w-[92vw]" :style="profileStyle">
      <ContactProfileCard :state="state" />
    </div>
  </Teleport>

  <Teleport to="body">
    <div
      v-if="contextMenu.open && contextMenu.member"
      class="group-member-context-menu glass-modal-panel fixed z-[180] min-w-[152px] rounded-[14px] py-1"
      :style="{ left: `${contextMenu.x}px`, top: `${contextMenu.y}px` }"
      role="menu"
      aria-label="群成员操作菜单"
      data-testid="group-member-context-menu"
      @click.stop
    >
      <button
        type="button"
        role="menuitem"
        class="group-member-menu-item flex w-full items-center justify-between px-3 py-1.5 text-left text-xs disabled:cursor-not-allowed disabled:opacity-45"
        :disabled="!canMentionMember(contextMenu.member)"
        :title="canMentionMember(contextMenu.member) ? '' : mentionDisabledReason(contextMenu.member)"
        data-testid="group-member-menu-mention"
        @click="triggerMentionMember(contextMenu.member)"
      >
        <span>@Ta</span>
      </button>
      <button
        type="button"
        role="menuitem"
        class="group-member-menu-item flex w-full items-center justify-between px-3 py-1.5 text-left text-xs"
        data-testid="group-member-menu-filter"
        @click="triggerFilterSender(contextMenu.member)"
      >
        <span>{{ isMemberFiltered(contextMenu.member) ? '取消只看 Ta 的消息' : '只看 Ta 的消息' }}</span>
      </button>
    </div>
  </Teleport>

  <Teleport to="body">
    <div
      v-if="exportDialogOpen"
      class="group-members-export-backdrop glass-modal-backdrop fixed inset-0 z-[190] flex items-center justify-center p-4"
      role="presentation"
      data-testid="group-members-export-backdrop"
      @mousedown.self="closeExportDialog"
    >
      <section
        class="group-members-export-dialog glass-modal-panel w-full max-w-[440px] rounded-[20px]"
        role="dialog"
        aria-modal="true"
        aria-labelledby="group-members-export-title"
        data-testid="group-members-export-dialog"
        @mousedown.stop
      >
        <header class="flex items-center justify-between gap-2 border-b px-4 py-3">
          <div>
            <h4 id="group-members-export-title" class="text-sm font-semibold">导出群成员名单</h4>
            <p class="mt-0.5 text-[11px] resource-sidebar-muted">只读导出当前快照群成员台账（附 SHA-256 校验）</p>
          </div>
          <button
            type="button"
            class="flex h-7 w-7 items-center justify-center rounded-md resource-sidebar-muted hover:bg-black/5"
            aria-label="关闭导出预览"
            title="关闭"
            data-testid="group-members-export-close"
            @click="closeExportDialog"
          >
            <svg class="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
        </header>

        <div class="space-y-3 px-4 py-3 text-xs">
          <div
            v-if="exportPreviewLoading"
            class="rounded-lg border px-3 py-4 text-center resource-sidebar-muted"
            data-testid="group-members-export-preview-loading"
          >
            正在获取导出预览信息…
          </div>

          <dl
            v-else-if="exportPreview"
            class="group-members-export-preview space-y-1.5 rounded-lg border px-3 py-2.5"
            data-testid="group-members-export-preview"
          >
            <div class="flex items-center justify-between gap-2">
              <dt class="shrink-0 resource-sidebar-muted">当前群名</dt>
              <dd
                class="min-w-0 truncate font-medium"
                :title="exportPreview.groupName"
                data-testid="group-members-export-group-name"
              >
                {{ exportPreview.groupName }}
              </dd>
            </div>
            <div class="flex items-center justify-between gap-2">
              <dt class="shrink-0 resource-sidebar-muted">快照时间</dt>
              <dd
                class="min-w-0 truncate font-medium tabular-nums"
                :title="exportPreview.snapshotTime"
                data-testid="group-members-export-snapshot-time"
              >
                {{ formatSnapshotTime(exportPreview.snapshotTime) }}
              </dd>
            </div>
            <div class="flex items-center justify-between gap-2">
              <dt class="shrink-0 resource-sidebar-muted">成员总数</dt>
              <dd class="font-medium tabular-nums" data-testid="group-members-export-total-count">
                共 {{ exportPreview.totalCount }} 人
                <span v-if="exportPreview.ownerCount > 0 || exportPreview.adminCount > 0" class="font-normal resource-sidebar-muted">
                  （群主 {{ exportPreview.ownerCount }} · 管理员 {{ exportPreview.adminCount }}）
                </span>
              </dd>
            </div>
          </dl>

          <div
            v-if="privacyMode"
            class="group-members-export-privacy rounded-lg border px-3 py-2 text-[11px] leading-relaxed"
            data-testid="group-members-export-privacy-notice"
          >
            隐私模式已开启：导出文件将脱敏群名与成员展示名，并阻止明文导出 wxid、群昵称、通讯录备注、微信昵称与微信号。
          </div>

          <div class="space-y-1.5">
            <div class="text-[11px] font-medium resource-sidebar-muted">导出格式</div>
            <div class="grid grid-cols-2 gap-2" role="radiogroup" aria-label="选择导出格式">
              <button
                type="button"
                role="radio"
                class="group-members-export-format-btn rounded-lg border px-3 py-2 text-left transition"
                :class="{ 'is-active': exportFormat === 'csv' }"
                :aria-checked="exportFormat === 'csv'"
                :disabled="exporting"
                data-testid="group-members-export-format-csv"
                @click="exportFormat = 'csv'"
              >
                <div class="font-semibold">CSV 表格</div>
                <div class="mt-0.5 text-[10px] resource-sidebar-muted">UTF-8 BOM，兼容 Excel</div>
              </button>
              <button
                type="button"
                role="radio"
                class="group-members-export-format-btn rounded-lg border px-3 py-2 text-left transition"
                :class="{ 'is-active': exportFormat === 'json' }"
                :aria-checked="exportFormat === 'json'"
                :disabled="exporting"
                data-testid="group-members-export-format-json"
                @click="exportFormat = 'json'"
              >
                <div class="font-semibold">JSON 数据</div>
                <div class="mt-0.5 text-[10px] resource-sidebar-muted">含快照与 SHA-256 元信息</div>
              </button>
            </div>
          </div>

          <div v-if="canChooseDesktopDir" class="space-y-1.5" data-testid="group-members-export-dir-section">
            <div class="flex items-center justify-between text-[11px] resource-sidebar-muted">
              <span>保存目录（可选）</span>
              <button
                v-if="exportOutputDir"
                type="button"
                class="underline hover:opacity-80"
                :disabled="exporting"
                data-testid="group-members-export-clear-dir"
                @click="exportOutputDir = ''"
              >
                恢复默认下载
              </button>
            </div>
            <div class="flex items-center gap-2">
              <div
                class="group-members-export-dir-box min-w-0 flex-1 truncate rounded-md border px-2.5 py-1.5 text-[11px]"
                :title="exportOutputDir || '未指定目录，确认后直接下载文件'"
                data-testid="group-members-export-dir-value"
              >
                {{ exportOutputDir || '未指定目录，确认后直接下载文件' }}
              </div>
              <button
                type="button"
                class="group-member-retry-btn shrink-0 rounded-md border px-2.5 py-1.5 text-[11px] font-medium transition disabled:cursor-not-allowed disabled:opacity-45"
                :disabled="exporting || pickingExportDir"
                data-testid="group-members-export-choose-dir"
                @click="chooseExportDirectory"
              >
                {{ exportOutputDir ? '更改目录' : '选择目录' }}
              </button>
            </div>
          </div>

          <div v-if="exportError" class="space-y-2" data-testid="group-members-export-error">
            <ErrorNotice :message="exportError" compact class="text-xs" />
            <button
              v-if="!exportPreview && !exportPreviewLoading"
              type="button"
              class="group-member-retry-btn w-full rounded-md border px-2.5 py-1.5 text-xs font-medium transition"
              data-testid="group-members-export-preview-retry"
              @click="loadExportPreview"
            >
              重新获取预览
            </button>
          </div>

          <div
            v-if="exportResult"
            class="group-members-export-success space-y-1.5 rounded-lg border px-3 py-2 text-[11px]"
            role="status"
            data-testid="group-members-export-success"
          >
            <div class="font-medium">
              已导出 {{ exportResult.totalCount }} 人：{{ exportResult.outputPath || exportResult.fileName }}
            </div>
            <div class="break-all font-mono text-[10px] opacity-85" :title="exportResult.sha256">
              SHA-256: {{ exportResult.sha256 }}
            </div>
            <div v-if="exportResult.integrityManifestPath" class="break-all text-[10px] opacity-80">
              校验清单：{{ exportResult.integrityManifestPath }}
            </div>
            <button
              v-else-if="exportResult.checksums && exportResult.checksumsFileName"
              type="button"
              class="font-medium underline hover:opacity-80"
              data-testid="group-members-export-download-checksum"
              @click="downloadExportChecksums"
            >
              下载 SHA-256 校验清单（{{ exportResult.checksumsFileName }}）
            </button>
          </div>
        </div>

        <footer class="flex items-center justify-end gap-2 border-t px-4 py-3">
          <button
            type="button"
            class="group-member-retry-btn key-glass key-glass-btn rounded-full px-3.5 py-1.5 text-xs font-medium transition"
            data-testid="group-members-export-cancel"
            @click="closeExportDialog"
          >
            <span>{{ exporting ? '取消导出' : '关闭' }}</span>
          </button>
          <button
            type="button"
            class="group-members-export-confirm-btn key-send rounded-full px-4 py-1.5 text-xs font-medium text-white transition disabled:cursor-not-allowed disabled:opacity-45"
            :disabled="!canConfirmExport"
            data-testid="group-members-export-confirm"
            @click="confirmExport"
          >
            <span>{{ exporting ? '导出中…' : `确认导出 ${exportFormat.toUpperCase()}` }}</span>
          </button>
        </footer>
      </section>
    </div>
  </Teleport>
</template>

<script setup>
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, shallowRef, unref, watch } from 'vue'
import { useApi } from '~/composables/useApi'
import { resolveAccountSelfUsername } from '~/lib/account-avatar'
import { useAgentPanelResize } from '~/composables/useAgentPanelResize'
import { isImeComposing } from '~/utils/ime'
import { isAbortError } from '~/utils/abort'
import { hasBlockingModal, TOP_PRIORITY_MODAL_SELECTOR } from '~/utils/modal'
import { defineNamedAsyncComponent } from '~/utils/asyncComponent'
import ErrorNotice from '~/components/ErrorNotice.vue'

const ContactProfileCard = defineNamedAsyncComponent('ContactProfileCard', () => import('~/components/chat/ContactProfileCard.vue'))

const PAGE_SIZE = 200
const REMOTE_SEARCH_DEBOUNCE_MS = 180

const SYSTEM_USERNAMES = new Set([
  'filehelper',
  'fmessage',
  'floatbottle',
  'medianote',
  'newsapp',
  'qmessage',
  'qqmail',
  'tmessage',
  'brandsessionholder',
  'brandservicesessionholder',
  'notifymessage',
  'opencustomerservicemsg',
  'notification_messages',
  'userexperience_alarm',
  'weixin',
  'weibo',
  'qqsafe',
  'mphelper',
])

const props = defineProps({
  account: { type: String, required: true },
  username: { type: String, required: true },
  privacyMode: { type: Boolean, default: false },
  state: { type: Object, required: true },
  activeSenderFilter: { type: String, default: '' },
})

const emit = defineEmits(['mention-member', 'filter-sender'])

const api = useApi()
const panelRef = ref(null)
const {
  width: panelWidth,
  minimum: minWidth,
  maximum: maxWidth,
  resizing,
  start: startResize,
  finish: finishResize,
  keyboard: resizeKeyboard,
} = useAgentPanelResize(panelRef, ref(false), {
  storageKey: 'chat-group-members-width',
  defaultWidth: 300,
  minWidth: 240,
})

const scrollRef = ref(null)
const searchKeyword = ref('')
const members = ref([])
const unfilteredMembers = ref([])
const brokenAvatars = reactive({})
const loading = ref(false)
const error = ref('')
const hasMore = ref(true)
const totalCount = ref(null)
const filteredCount = ref(null)
const ownerCount = ref(null)
const adminCount = ref(null)
const statsWindowDays = ref(30)

let nextOffset = 0
let unfilteredHasMore = true
let unfilteredNextOffset = 0
let snapshotGeneration = null
let activeRemoteKeyword = ''
let activeController = null
let requestSeq = 0
const searchDebounceTimer = shallowRef(null)
const desktopLocked = ref(false)
const desktopBackendChanging = ref(false)
const desktopSuspended = computed(() => desktopLocked.value || desktopBackendChanging.value)
let offDesktopLock = null
let offDesktopBackendChanging = null

const exportDialogOpen = ref(false)
const exportFormat = ref('csv')
const exportPreview = ref(null)
const exportPreviewLoading = ref(false)
const exporting = ref(false)
const pickingExportDir = ref(false)
const exportOutputDir = ref('')
const exportError = ref('')
const exportResult = ref(null)
let exportController = null
let exportRequestSeq = 0

const canChooseDesktopDir = computed(() => (
  typeof window !== 'undefined' && typeof window.wechatDesktop?.chooseDirectory === 'function'
))

const canConfirmExport = computed(() => (
  Boolean(exportPreview.value)
  && !exportPreviewLoading.value
  && !exporting.value
  && !desktopSuspended.value
  && Boolean(props.account && props.username)
))

const isAppLockedError = (err) => Boolean(
  err && (
    err.status === 423
    || err.statusCode === 423
    || err.response?.status === 423
    || err.code === 'APP_LOCK_LOCKED'
    || err.data?.code === 'APP_LOCK_LOCKED'
    || err.code === 'APP_LOCK_STARTUP_PENDING'
    || err.data?.code === 'APP_LOCK_STARTUP_PENDING'
  )
)

const formatSnapshotTime = (rawValue) => {
  const text = String(rawValue || '').trim()
  if (!text) return '未知'
  const parsed = new Date(text)
  if (Number.isNaN(parsed.getTime())) return text
  const pad = (n) => String(n).padStart(2, '0')
  return `${parsed.getFullYear()}-${pad(parsed.getMonth() + 1)}-${pad(parsed.getDate())} `
    + `${pad(parsed.getHours())}:${pad(parsed.getMinutes())}:${pad(parsed.getSeconds())}`
}

const decodeBase64Bytes = (value) => {
  const binary = atob(String(value || ''))
  const bytes = new Uint8Array(binary.length)
  for (let i = 0; i < binary.length; i += 1) {
    bytes[i] = binary.charCodeAt(i)
  }
  return bytes
}

const triggerBrowserDownload = ({ fileName, bytes, mimeType }) => {
  if (typeof Blob === 'undefined' || typeof URL === 'undefined' || typeof URL.createObjectURL !== 'function' || typeof document === 'undefined') {
    throw new Error('当前环境不支持浏览器文件下载')
  }
  const blob = new Blob([bytes], { type: mimeType || 'application/octet-stream' })
  const objectUrl = URL.createObjectURL(blob)
  try {
    const link = document.createElement('a')
    link.href = objectUrl
    link.download = fileName
    link.style.display = 'none'
    document.body?.appendChild?.(link)
    link.click()
    link.remove?.()
  } finally {
    URL.revokeObjectURL(objectUrl)
  }
}

const cancelExportRequest = () => {
  exportController?.abort()
  exportController = null
  exportRequestSeq += 1
  exportPreviewLoading.value = false
  exporting.value = false
}

const resetExportState = ({ closeDialog = true, clearDir = false } = {}) => {
  cancelExportRequest()
  if (closeDialog) exportDialogOpen.value = false
  exportPreview.value = null
  exportError.value = ''
  exportResult.value = null
  if (clearDir) exportOutputDir.value = ''
}

const loadExportPreview = async () => {
  const expectedAccount = String(props.account || '').trim()
  const expectedUsername = String(props.username || '').trim()
  const expectedPrivacy = Boolean(props.privacyMode)
  if (!expectedAccount || !expectedUsername || desktopSuspended.value) return

  cancelExportRequest()
  const controller = new AbortController()
  exportController = controller
  const seq = ++exportRequestSeq
  exportPreviewLoading.value = true
  exportPreview.value = null
  exportError.value = ''
  exportResult.value = null

  try {
    const resp = await api.previewGroupMembersExport({
      account: expectedAccount,
      username: expectedUsername,
      include_stats: true,
      privacy_mode: expectedPrivacy,
    }, controller.signal)

    if (
      seq !== exportRequestSeq
      || controller.signal.aborted
      || desktopSuspended.value
      || expectedAccount !== String(props.account || '').trim()
      || expectedUsername !== String(props.username || '').trim()
      || expectedPrivacy !== Boolean(props.privacyMode)
    ) {
      return
    }

    if (
      resp?.status !== 'success'
      || typeof resp.groupName !== 'string'
      || !resp.groupName.trim()
      || typeof resp.snapshotGeneration !== 'string'
      || !resp.snapshotGeneration.trim()
      || typeof resp.snapshotTime !== 'string'
      || !resp.snapshotTime.trim()
      || !isCount(resp.totalCount)
      || !isCount(resp.ownerCount)
      || !isCount(resp.adminCount)
      || typeof resp.previewId !== 'string'
      || !resp.previewId.trim()
      || Boolean(resp.privacyMode) !== expectedPrivacy
    ) {
      throw new Error('群成员导出预览响应格式无效')
    }
    if (!expectedPrivacy && (resp.account !== expectedAccount || resp.username !== expectedUsername)) {
      throw new Error('群成员导出预览与当前账号或群聊不匹配')
    }

    exportPreview.value = resp
  } catch (err) {
    if (seq !== exportRequestSeq || controller.signal.aborted || isAbortError(err)) return
    if (isAppLockedError(err)) {
      resetExportState({ closeDialog: true, clearDir: false })
      error.value = err?.message || '应用已锁定，已取消群成员导出，请解锁后重试。'
      return
    }
    exportError.value = err?.message || '获取群成员导出预览失败'
  } finally {
    if (seq === exportRequestSeq) {
      exportPreviewLoading.value = false
    }
  }
}

const openExportPreview = () => {
  if (!props.account || !props.username || desktopSuspended.value) return
  closeMemberContextMenu()
  props.state?.closeContactProfileCard?.()
  exportDialogOpen.value = true
  void loadExportPreview()
}

const closeExportDialog = () => {
  resetExportState({ closeDialog: true, clearDir: false })
}

const chooseExportDirectory = async () => {
  if (!canChooseDesktopDir.value || exporting.value || pickingExportDir.value || desktopSuspended.value) return
  const expectedAccount = String(props.account || '').trim()
  const expectedUsername = String(props.username || '').trim()
  pickingExportDir.value = true
  exportError.value = ''
  try {
    const picked = await window.wechatDesktop.chooseDirectory({ title: '选择群成员导出目录' })
    if (
      desktopSuspended.value
      || !exportDialogOpen.value
      || expectedAccount !== String(props.account || '').trim()
      || expectedUsername !== String(props.username || '').trim()
    ) {
      return
    }
    if (picked && !picked.canceled && Array.isArray(picked.filePaths) && picked.filePaths[0]) {
      exportOutputDir.value = String(picked.filePaths[0]).trim()
    }
  } catch (err) {
    if (exportDialogOpen.value && !desktopSuspended.value) {
      exportError.value = err?.message || '选择保存目录失败'
    }
  } finally {
    pickingExportDir.value = false
  }
}

const confirmExport = async () => {
  if (!canConfirmExport.value) return
  const preview = exportPreview.value
  const expectedAccount = String(props.account || '').trim()
  const expectedUsername = String(props.username || '').trim()
  const expectedPrivacy = Boolean(props.privacyMode)
  const expectedFormat = exportFormat.value === 'json' ? 'json' : 'csv'
  const chosenDir = String(exportOutputDir.value || '').trim()

  cancelExportRequest()
  const controller = new AbortController()
  exportController = controller
  const seq = ++exportRequestSeq
  exporting.value = true
  exportError.value = ''
  exportResult.value = null

  try {
    const resp = await api.exportGroupMembers({
      account: expectedAccount,
      username: expectedUsername,
      format: expectedFormat,
      include_stats: true,
      privacy_mode: expectedPrivacy,
      preview_id: preview.previewId,
      ...(chosenDir ? { output_dir: chosenDir } : {}),
    }, controller.signal)

    if (
      seq !== exportRequestSeq
      || controller.signal.aborted
      || desktopSuspended.value
      || expectedAccount !== String(props.account || '').trim()
      || expectedUsername !== String(props.username || '').trim()
      || expectedPrivacy !== Boolean(props.privacyMode)
    ) {
      return
    }

    if (
      resp?.status !== 'success'
      || resp.format !== expectedFormat
      || Boolean(resp.privacyMode) !== expectedPrivacy
      || resp.integrityFormat !== 'xwechat-sha256'
      || typeof resp.sha256 !== 'string'
      || !/^[0-9a-f]{64}$/i.test(resp.sha256)
      || typeof resp.fileName !== 'string'
      || !resp.fileName.trim()
      || !isCount(resp.totalCount)
    ) {
      throw new Error('群成员导出响应校验失败')
    }
    if (!expectedPrivacy && (resp.account !== expectedAccount || resp.username !== expectedUsername)) {
      throw new Error('群成员导出结果与当前账号或群聊不匹配')
    }

    if (chosenDir) {
      if (!resp.outputPath || !resp.integrityManifestPath) {
        throw new Error('群成员导出未确认写入路径或 SHA-256 校验清单')
      }
    } else {
      const bytes = typeof resp.contentBase64 === 'string' && resp.contentBase64
        ? decodeBase64Bytes(resp.contentBase64)
        : (typeof resp.content === 'string' ? new TextEncoder().encode(resp.content) : null)
      if (!bytes) {
        throw new Error('群成员导出缺少可下载内容')
      }
      triggerBrowserDownload({
        fileName: resp.fileName,
        bytes,
        mimeType: resp.mimeType || (expectedFormat === 'json' ? 'application/json; charset=utf-8' : 'text/csv; charset=utf-8'),
      })
    }

    exportResult.value = resp
  } catch (err) {
    if (seq !== exportRequestSeq || controller.signal.aborted || isAbortError(err)) return
    if (isAppLockedError(err)) {
      resetExportState({ closeDialog: true, clearDir: false })
      error.value = err?.message || '应用已锁定，已取消群成员导出，请解锁后重试。'
      return
    }
    exportError.value = err?.message || '群成员名单导出失败'
  } finally {
    if (seq === exportRequestSeq) {
      exporting.value = false
    }
  }
}

const downloadExportChecksums = () => {
  const result = exportResult.value
  if (!result?.checksums || !result?.checksumsFileName || desktopSuspended.value) return
  try {
    triggerBrowserDownload({
      fileName: result.checksumsFileName,
      bytes: new TextEncoder().encode(result.checksums),
      mimeType: 'application/json; charset=utf-8',
    })
  } catch (err) {
    exportError.value = err?.message || '下载校验清单失败'
  }
}

const cancelSearchDebounce = () => {
  clearTimeout(searchDebounceTimer.value)
  searchDebounceTimer.value = null
}

const profileHost = ref(null)
const profileStyle = ref({})
const memberCardPrefix = computed(() => `group-member:${props.username}:`)
const memberProfileOpen = computed(() => (
  unref(props.state?.contactProfileCardOpen)
  && String(unref(props.state?.contactProfileCardMessageId)).startsWith(memberCardPrefix.value)
))
let memberAnchor = null
let profileObserver = null

const contextMenu = ref({
  open: false,
  x: 0,
  y: 0,
  member: null,
})

const activeSenderUsername = computed(() => {
  const fromProp = String(props.activeSenderFilter || '').trim()
  if (fromProp) return fromProp
  return String(unref(props.state?.senderFilterUsername) || '').trim()
})

const activeSenderLabel = computed(() => {
  const target = activeSenderUsername.value
  if (!target) return ''
  const matched = members.value.find((m) => m.username === target)
    || unfilteredMembers.value.find((m) => m.username === target)
  if (matched?.displayName) return matched.displayName
  const fromState = String(unref(props.state?.senderFilterDisplayName) || '').trim()
  return fromState || target
})

const canonicalSelfUsername = computed(() => resolveAccountSelfUsername(
  props.account, props.state.chatAccounts?.accountInfoByName?.[props.account]
))

const isSelfMember = (member) => {
  if (!member) return false
  if (member.isSelf === true) return true
  const memberUsername = String(member.username || '').trim()
  if (!memberUsername) return false
  const selfAccount = String(props.account || '').trim()
  if (selfAccount && memberUsername === selfAccount) return true
  return Boolean(canonicalSelfUsername.value && memberUsername === canonicalSelfUsername.value)
}

const isSystemMember = (member) => {
  const username = String(member?.username || '').trim().toLowerCase()
  if (!username) return true
  if (username === 'notify@all' || username.endsWith('@chatroom') || username.startsWith('gh_')) return true
  return SYSTEM_USERNAMES.has(username)
}

const canMentionMember = (member) => {
  if (!member) return false
  if (isSelfMember(member) || isSystemMember(member)) return false
  const username = String(member.username || '').trim()
  const displayName = String(member.displayName || username).replace(/\x00/g, '').trim()
  return Boolean(username && displayName)
}

const mentionDisabledReason = (member) => {
  if (isSelfMember(member)) return '不能 @ 自己'
  if (String(member?.username || '').trim().toLowerCase() === 'notify@all') return '禁止使用 @所有人'
  return '系统账号不支持 @ 提醒'
}

const isMemberFiltered = (member) => {
  const target = activeSenderUsername.value
  return Boolean(target && member?.username && target === member.username)
}

const isCount = value => Number.isSafeInteger(value) && value >= 0

const normalizeMember = (raw) => {
  if (typeof raw?.username !== 'string' || !raw.username.trim() ||
      (raw.recentMessageCount30d !== null && !isCount(raw.recentMessageCount30d))) {
    throw new Error('群成员标识或发言数无效')
  }
  const username = raw.username.trim()
  const groupNickname = String(raw?.groupNickname || '').trim()
  const remark = String(raw?.remark || '').trim()
  const nickname = String(raw?.nickname || '').trim()
  const alias = String(raw?.alias || '').trim()
  const displayName = String(
    raw?.displayName || groupNickname || remark || nickname || alias || username
  ).trim() || username
  const roleRaw = String(raw?.role || '').trim().toLowerCase()
  const isOwner = raw?.isOwner === true || roleRaw === 'owner'
  const isAdmin = !isOwner && (raw?.isAdmin === true || roleRaw === 'admin')
  const role = isOwner ? 'owner' : (isAdmin ? 'admin' : 'member')
  return {
    username,
    displayName,
    groupNickname,
    remark,
    nickname,
    alias,
    avatar: String(raw?.avatar || '').trim(),
    role,
    isOwner,
    isAdmin,
    isSelf: raw?.isSelf === true,
    recentMessageCount30d: raw.recentMessageCount30d,
    pinyinKey: String(raw?.pinyinKey || '').trim(),
  }
}

const memberSecondaryText = (member) => {
  if (!member) return ''
  const primary = member.displayName
  const extras = []
  if (member.groupNickname && member.groupNickname !== primary) extras.push(`群昵称 ${member.groupNickname}`)
  if (member.remark && member.remark !== primary) extras.push(`备注 ${member.remark}`)
  if (member.nickname && member.nickname !== primary && member.nickname !== member.remark) {
    extras.push(`昵称 ${member.nickname}`)
  }
  if (extras.length) return extras.join(' · ')
  if (member.alias && member.alias !== primary) return member.alias
  if (member.username && member.username !== primary) return member.username
  return ''
}

const matchesMemberKeyword = (member, normalizedKeyword) => {
  if (!normalizedKeyword) return true
  return [
    member.displayName,
    member.groupNickname,
    member.remark,
    member.nickname,
    member.alias,
    member.username,
    member.pinyinKey,
  ].some((field) => String(field || '').toLowerCase().includes(normalizedKeyword))
}

const searchActive = computed(() => Boolean(String(searchKeyword.value || '').trim()))

const displayedMembers = computed(() => {
  const kw = String(searchKeyword.value || '').trim().toLowerCase()
  if (!kw) return members.value
  if (activeRemoteKeyword.toLowerCase() === kw) return members.value
  return members.value.filter((member) => matchesMemberKeyword(member, kw))
})

const displayedMatchCount = computed(() => {
  if (!searchActive.value) return totalCount.value
  if (loading.value || error.value || searchDebounceTimer.value) return null
  const kw = String(searchKeyword.value || '').trim().toLowerCase()
  if (activeRemoteKeyword.toLowerCase() === kw && typeof filteredCount.value === 'number') {
    return filteredCount.value
  }
  return displayedMembers.value.length
})

const updateProfilePosition = () => {
  if (!profileHost.value || !memberAnchor) return
  const card = profileHost.value.getBoundingClientRect()
  profileStyle.value = {
    left: `${Math.max(8, memberAnchor.left - card.width - 8)}px`,
    top: `${Math.max(8, Math.min(memberAnchor.top, window.innerHeight - card.height - 8))}px`,
  }
}

watch(profileHost, (element) => {
  profileObserver?.disconnect()
  if (!element) return
  updateProfilePosition()
  if (typeof ResizeObserver === 'function') {
    profileObserver = new ResizeObserver(updateProfilePosition)
    profileObserver.observe(element)
  }
})

const onMemberMouseEnter = (event, member) => {
  if (contextMenu.value.open) return
  const cardId = memberCardPrefix.value + member.username
  if (unref(props.state?.contactProfileCardMessageId) !== cardId) {
    props.state?.closeContactProfileCard?.()
  }
  memberAnchor = event.currentTarget.getBoundingClientRect()
  updateProfilePosition()
  props.state?.onMessageAvatarMouseEnter?.({
    id: cardId,
    senderUsername: member.username,
    senderDisplayName: member.displayName,
    avatar: member.avatar,
    isGroup: false,
  })
}

const onMemberMouseLeave = () => {
  props.state?.onMessageAvatarMouseLeave?.()
}

const closeMemberContextMenu = () => {
  if (!contextMenu.value.open) return
  contextMenu.value = { open: false, x: 0, y: 0, member: null }
}

const openMemberContextMenu = (event, member) => {
  props.state?.closeContactProfileCard?.()
  const vw = typeof window !== 'undefined' ? window.innerWidth : 1280
  const vh = typeof window !== 'undefined' ? window.innerHeight : 720
  const x = Math.max(8, Math.min(Number(event?.clientX || 0), vw - 170))
  const y = Math.max(8, Math.min(Number(event?.clientY || 0), vh - 96))
  contextMenu.value = { open: true, x, y, member }
}

const triggerMentionMember = (member) => {
  closeMemberContextMenu()
  if (!canMentionMember(member)) return
  const username = String(member.username || '').trim()
  const displayName = String(member.displayName || username).replace(/\x00/g, '').trim() || username
  emit('mention-member', {
    memberId: username,
    username,
    displayName,
    avatar: String(member.avatar || '').trim(),
  })
}

const triggerFilterSender = (member) => {
  closeMemberContextMenu()
  const username = String(member?.username || '').trim()
  if (!username) return
  if (isMemberFiltered(member)) {
    emit('filter-sender', null)
    return
  }
  emit('filter-sender', {
    username,
    displayName: String(member.displayName || username).trim() || username,
    avatar: String(member.avatar || '').trim(),
  })
}

const loadMembers = async ({ reset = false, keyword = activeRemoteKeyword } = {}) => {
  const trimmedKeyword = String(keyword || '').trim()
  if (!reset && (loading.value || error.value || !hasMore.value || searchDebounceTimer.value)) return
  if (!props.account || !props.username) return

  if (reset) {
    cancelSearchDebounce()
    activeController?.abort()
    activeController = new AbortController()
    activeRemoteKeyword = trimmedKeyword
    members.value = []
    filteredCount.value = null
    nextOffset = 0
    hasMore.value = true
  } else if (!activeController || activeController.signal.aborted) {
    activeController = new AbortController()
  }

  const controller = activeController
  const seq = ++requestSeq
  const expectedAccount = String(props.account).trim()
  const expectedUsername = String(props.username).trim()
  loading.value = true
  error.value = ''

  try {
    const params = {
      account: expectedAccount,
      username: expectedUsername,
      limit: PAGE_SIZE,
      offset: reset ? 0 : nextOffset,
      include_stats: true,
      signal: controller.signal,
    }
    if (trimmedKeyword) params.keyword = trimmedKeyword

    const result = await api.getChatGroupMembers(params)
    if (seq !== requestSeq || controller.signal.aborted) return
    if (expectedAccount !== String(props.account).trim() || expectedUsername !== String(props.username).trim()) {
      return
    }
    if (result?.status !== 'success' || !Array.isArray(result.members) ||
        ![result.totalCount, result.ownerCount, result.adminCount, result.filteredCount, result.nextOffset].every(isCount) ||
        typeof result.hasMore !== 'boolean' || result.statsWindowDays !== 30 ||
        typeof result.snapshotGeneration !== 'string' || !result.snapshotGeneration.trim()) {
      throw new Error('群成员响应格式无效')
    }
    if (result.account !== expectedAccount) {
      throw new Error('群成员响应与当前账号不匹配')
    }
    if (result.username !== expectedUsername) {
      throw new Error('群成员响应与当前群聊不匹配')
    }
    if (snapshotGeneration !== null && result.snapshotGeneration !== snapshotGeneration) {
      clearMemberPages()
      if (!reset) throw new Error('群成员快照已更新，请重新加载')
    }
    snapshotGeneration = result.snapshotGeneration

    const incoming = result.members.map(normalizeMember)
    const seen = new Set(members.value.map((item) => item.username))
    const merged = [...members.value]
    for (const item of incoming) {
      if (seen.has(item.username)) continue
      seen.add(item.username)
      merged.push(item)
    }

    members.value = merged
    hasMore.value = result.hasMore
    nextOffset = result.nextOffset
    totalCount.value = result.totalCount
    ownerCount.value = result.ownerCount
    adminCount.value = result.adminCount
    statsWindowDays.value = result.statsWindowDays

    if (trimmedKeyword) {
      filteredCount.value = result.filteredCount
    } else {
      filteredCount.value = null
      unfilteredMembers.value = merged
      unfilteredHasMore = result.hasMore
      unfilteredNextOffset = nextOffset
    }

    if (seq === requestSeq) {
      loading.value = false
    }

    await nextTick()
    const el = scrollRef.value
    if (
      seq === requestSeq
      && !controller.signal.aborted
      && !error.value
      && hasMore.value
      && incoming.length > 0
      && el
      && el.clientHeight > 0
      && el.scrollHeight <= el.clientHeight
    ) {
      void loadMembers({ reset: false, keyword: trimmedKeyword })
    }
  } catch (err) {
    if (seq !== requestSeq || controller.signal.aborted) return
    error.value = err?.message || '群成员加载失败'
  } finally {
    if (seq === requestSeq) {
      loading.value = false
    }
  }
}

const retryLoad = () => {
  const kw = searchKeyword.value.trim()
  void loadMembers({ reset: true, keyword: kw })
}

const resetAll = () => {
  cancelSearchDebounce()
  activeController?.abort()
  activeController = null
  requestSeq += 1
  resetExportState({ closeDialog: true, clearDir: true })
  searchKeyword.value = ''
  activeRemoteKeyword = ''
  loading.value = false
  error.value = ''
  clearMemberPages()
}

const clearMemberPages = () => {
  closeMemberContextMenu()
  props.state?.closeContactProfileCard?.()
  snapshotGeneration = null
  members.value = []
  unfilteredMembers.value = []
  for (const key of Object.keys(brokenAvatars)) {
    delete brokenAvatars[key]
  }
  hasMore.value = true
  totalCount.value = null
  filteredCount.value = null
  ownerCount.value = null
  adminCount.value = null
  statsWindowDays.value = 30
  nextOffset = 0
  unfilteredHasMore = true
  unfilteredNextOffset = 0
}

watch(() => searchKeyword.value.trim(), (trimmed) => {
  closeMemberContextMenu()
  props.state?.closeContactProfileCard?.()
  cancelSearchDebounce()
  if (!unfilteredHasMore) return
  if (activeRemoteKeyword) {
    activeController?.abort()
    requestSeq += 1
    loading.value = false
    error.value = ''
    activeRemoteKeyword = ''
    filteredCount.value = null
    members.value = unfilteredMembers.value
    hasMore.value = unfilteredHasMore
    nextOffset = unfilteredNextOffset
    if (!trimmed && !members.value.length) {
      void loadMembers({ reset: true, keyword: '' })
    }
  }
  if (!trimmed) return
  searchDebounceTimer.value = setTimeout(() => {
    searchDebounceTimer.value = null
    if (unfilteredHasMore) void loadMembers({ reset: true, keyword: trimmed })
  }, REMOTE_SEARCH_DEBOUNCE_MS)
})

watch(exportFormat, () => {
  exportError.value = ''
  exportResult.value = null
})

watch(exportOutputDir, () => {
  exportError.value = ''
  exportResult.value = null
})

watch([() => props.account, () => props.username], () => {
  resetAll()
  void loadMembers({ reset: true, keyword: '' })
})

watch(() => props.privacyMode, () => {
  if (!exportDialogOpen.value) {
    resetExportState({ closeDialog: false, clearDir: false })
    return
  }
  resetExportState({ closeDialog: false, clearDir: false })
  if (!desktopSuspended.value) {
    void loadExportPreview()
  }
})

watch(desktopSuspended, (suspended) => {
  if (!suspended) return
  cancelSearchDebounce()
  activeController?.abort()
  activeController = null
  requestSeq += 1
  loading.value = false
  resetExportState({ closeDialog: true, clearDir: false })
})

const onScroll = (event) => {
  closeMemberContextMenu()
  props.state?.closeContactProfileCard?.()
  const el = event.currentTarget
  if (el.scrollHeight - el.scrollTop - el.clientHeight < 120) {
    void loadMembers()
  }
}

watch(resizing, async (active) => {
  closeMemberContextMenu()
  props.state?.closeContactProfileCard?.()
  if (active) return
  await nextTick()
  const el = scrollRef.value
  if (el && el.clientHeight > 0 && el.scrollHeight <= el.clientHeight && hasMore.value && !loading.value && !error.value) {
    void loadMembers({ reset: false, keyword: activeRemoteKeyword })
  }
})

const onDocumentClick = () => {
  closeMemberContextMenu()
}

const onDocumentKeyDown = (event) => {
  if (event?.key !== 'Escape' || event.defaultPrevented || isImeComposing(event)) return
  if (hasBlockingModal(TOP_PRIORITY_MODAL_SELECTOR)) return
  if (exportDialogOpen.value) {
    event.preventDefault()
    event.stopPropagation()
    closeExportDialog()
    return
  }
  if (contextMenu.value.open) {
    event.preventDefault()
    event.stopPropagation()
    closeMemberContextMenu()
  }
}

onMounted(() => {
  const desktop = typeof window !== 'undefined' ? window.wechatDesktop : null
  if (typeof desktop?.onAppLockChanged === 'function') {
    offDesktopLock = desktop.onAppLockChanged((value) => {
      desktopLocked.value = Boolean(value)
    })
  }
  if (typeof desktop?.onBackendChanging === 'function') {
    offDesktopBackendChanging = desktop.onBackendChanging((value) => {
      desktopBackendChanging.value = Boolean(value)
    })
  }
  if (typeof document !== 'undefined') {
    document.addEventListener('click', onDocumentClick)
    document.addEventListener('keydown', onDocumentKeyDown)
  }
  void loadMembers({ reset: true, keyword: '' })
})

onUnmounted(() => {
  offDesktopLock?.()
  offDesktopBackendChanging?.()
  offDesktopLock = null
  offDesktopBackendChanging = null
  if (typeof document !== 'undefined') {
    document.removeEventListener('click', onDocumentClick)
    document.removeEventListener('keydown', onDocumentKeyDown)
  }
  cancelSearchDebounce()
  activeController?.abort()
  resetExportState({ closeDialog: true, clearDir: true })
  profileObserver?.disconnect()
  closeMemberContextMenu()
  props.state?.closeContactProfileCard?.()
})
</script>

<style scoped>
.resource-sidebar.group-members-sidebar.island-drawer {
  background: var(--drawer-bg, var(--app-surface-bg, #f5faf8));
  border: 1px solid var(--island-border, var(--app-border, #dce7e2));
  border-radius: 20px;
  color: var(--txt-1, var(--app-text-primary, #132921));
}

.group-members-sidebar .resource-sidebar-header {
  background: transparent;
  border-bottom-color: var(--hairline, var(--island-border, #dce7e2));
}

.group-members-sidebar .resource-sidebar-title {
  color: var(--txt-1, var(--app-text-primary, #132921));
}

.group-members-sidebar .resource-sidebar-muted {
  color: var(--txt-2, var(--app-text-secondary, #466359));
}

.group-members-resizer:hover,
.group-members-resizer.is-resizing {
  background: var(--accent-soft, rgba(18, 158, 104, 0.14));
}

.group-members-total-pill {
  background-color: var(--track-bg, rgba(202, 228, 220, 0.46));
  color: var(--txt-1, #132921);
}

.group-members-summary-pill {
  display: inline-flex;
  align-items: center;
  border-radius: 9999px;
  padding: 1px 7px;
  font-size: 10px;
  font-weight: 500;
}

.group-members-summary-pill--owner,
.group-member-badge--owner {
  background-color: color-mix(in srgb, var(--ai-accent, #b5611a) 15%, transparent);
  color: var(--ai-accent, #b5611a);
}

.group-members-summary-pill--admin,
.group-member-badge--admin {
  background-color: var(--accent-soft, rgba(18, 158, 104, 0.14));
  color: var(--accent, #0e8254);
}

.group-member-badge {
  border-radius: 999px;
  padding: 0 5px;
  font-size: 10px;
  font-weight: 600;
  line-height: 16px;
}

.group-member-badge--self {
  background-color: var(--track-bg, rgba(202, 228, 220, 0.46));
  color: var(--txt-2, #466359);
}

.group-members-search-input {
  color: var(--txt-1, #132921);
}

.group-members-search-input:focus {
  border-color: var(--accent, #0e8254);
  box-shadow: 0 0 0 2px var(--accent-soft, rgba(18, 158, 104, 0.14));
}

.group-members-active-filter {
  border-color: color-mix(in srgb, var(--accent, #0e8254) 35%, transparent);
  background-color: var(--accent-soft, rgba(18, 158, 104, 0.14));
  color: var(--accent, #0e8254);
}

.group-member-row {
  content-visibility: auto;
  contain-intrinsic-size: auto 56px;
}

.group-member-row:hover {
  border-color: color-mix(in srgb, var(--accent, #0e8254) 40%, var(--bento-border, #dce7e2));
}

.group-member-row.is-filtered {
  border-color: var(--accent, #0e8254);
  background-color: var(--accent-soft, rgba(18, 158, 104, 0.14));
}

.group-member-action-btn {
  color: var(--txt-1, #132921);
}

.group-member-action-btn:hover:not(:disabled) {
  color: var(--accent, #0e8254);
}

.group-member-action-btn.is-active {
  color: var(--accent, #0e8254);
  font-weight: 600;
}

.group-member-retry-btn,
.group-members-export-trigger {
  color: var(--txt-1, #132921);
}

.group-member-retry-btn:hover:not(:disabled),
.group-members-export-trigger:hover:not(:disabled) {
  color: var(--accent, #0e8254);
}

.group-member-context-menu {
  border-radius: 14px;
  color: var(--txt-1, #132921);
}

.group-member-menu-item:hover:not(:disabled) {
  background-color: var(--accent-soft, rgba(18, 158, 104, 0.14));
  color: var(--accent, #0e8254);
}

.group-members-export-dialog {
  color: var(--txt-1, #132921);
}

.group-members-export-dialog header,
.group-members-export-dialog footer {
  border-color: var(--hairline, var(--island-border, #dce7e2));
}

.group-members-export-preview,
.group-members-export-dir-box {
  border-color: var(--bento-border, var(--island-border, #dce7e2));
  background: var(--bento-bg, rgba(255, 255, 255, 0.68));
}

.group-members-export-privacy {
  border-color: color-mix(in srgb, var(--ai-accent, #b5611a) 40%, transparent);
  background-color: color-mix(in srgb, var(--ai-accent, #b5611a) 12%, transparent);
  color: var(--ai-accent, #b5611a);
}

.group-members-export-format-btn {
  border-color: var(--bento-border, var(--island-border, #dce7e2));
  background: var(--bento-bg, rgba(255, 255, 255, 0.68));
  color: var(--txt-1, #132921);
}

.group-members-export-format-btn.is-active {
  border-color: var(--accent, #0e8254);
  background: var(--accent-soft, rgba(18, 158, 104, 0.14));
}

.group-members-export-success {
  border-color: color-mix(in srgb, var(--accent, #0e8254) 40%, transparent);
  background-color: var(--accent-soft, rgba(18, 158, 104, 0.14));
  color: var(--accent, #0e8254);
}
</style>
