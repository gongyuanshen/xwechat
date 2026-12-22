<template>
  <div class="forward-viewer-page h-screen w-full flex flex-col overflow-hidden bg-[var(--app-surface-soft,#f7f7f7)] text-[var(--app-text-primary,#1f2937)]">
    <header class="forward-viewer-header px-4 py-2.5 border-b border-[var(--app-border,#e5e7eb)] bg-[var(--app-surface-bg,#ffffff)] flex items-center justify-between gap-3 flex-shrink-0">
      <div class="min-w-0 flex-1">
        <h1
          data-testid="forward-viewer-title"
          class="text-sm font-semibold truncate"
          :class="{ 'privacy-blur': effectivePrivacyMode }"
        >
          {{ clearedMessage ? '合并转发独立窗口' : (title || '聊天记录') }}
        </h1>
        <p class="text-[11px] text-[var(--app-text-muted,#6b7280)] truncate">
          合并转发子记录（不含顶层消息锚点）· 独立只读对照窗口
        </p>
      </div>
      <div v-if="effectivePrivacyMode" data-testid="forward-viewer-privacy-badge" class="text-[11px] px-2 py-0.5 rounded bg-amber-100 text-amber-800 flex-shrink-0">
        隐私模式已开启
      </div>
    </header>

    <div v-if="loading" role="status" class="flex-1 flex items-center justify-center text-sm text-gray-500 p-6">
      正在加载合并转发记录...
    </div>

    <div v-else-if="clearedMessage" role="status" data-testid="forward-viewer-cleared" class="flex-1 flex items-center justify-center text-sm text-gray-500 p-6 text-center">
      {{ clearedMessage }}
    </div>

    <div v-else-if="errorMessage" role="alert" data-testid="forward-viewer-error" class="flex-1 flex items-center justify-center text-sm text-red-600 p-6 text-center">
      {{ errorMessage }}
    </div>

    <template v-else>
      <ChatHistoryToolbar
        :keyword="keyword"
        :sender="sender"
        :senders="senders"
        :total-count="filterResult.totalCount"
        :nested-count="filterResult.nestedCount"
        :has-filter="filterResult.hasFilter"
        :matched-count="filterResult.matchedCount"
        :active-match-index="activeMatchIndex"
        :privacy-mode="effectivePrivacyMode"
        :can-popout="false"
        @update:keyword="onKeywordChange"
        @update:sender="onSenderChange"
        @prev-match="stepMatch(-1)"
        @next-match="stepMatch(1)"
        @clear-filter="clearFilter"
        @export-markdown="onExport('markdown')"
        @export-txt="onExport('txt')"
      />

      <div ref="bodyRef" class="forward-viewer-body flex-1 overflow-auto">
        <div v-if="!records.length" class="text-sm text-gray-500 text-center py-10">
          没有可显示的聊天记录
        </div>
        <div
          v-else-if="filterResult.hasFilter && !filterResult.items.length"
          data-testid="forward-empty-match"
          class="text-sm text-gray-500 text-center py-10"
        >
          没有匹配筛选条件的子消息
        </div>
        <template v-else>
          <div
            v-for="(node, idx) in filterResult.items"
            :key="node.record.id || node.path || idx"
            class="forward-viewer-row px-4 py-3 flex gap-3 border-b border-[var(--app-border,#e5e7eb)]"
            :class="{ 'chat-history-row--active-match': node.directMatch && node.matchIndex === activeMatchIndex }"
            :data-forward-path="node.path"
            :data-forward-match-index="node.directMatch ? node.matchIndex : undefined"
          >
            <div class="w-9 h-9 rounded-md overflow-hidden bg-gray-200 flex-shrink-0" :class="{ 'privacy-blur': effectivePrivacyMode }">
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
                {{ (node.sender || '?').charAt(0) }}
              </div>
            </div>

            <div class="min-w-0 flex-1" :class="{ 'privacy-blur': effectivePrivacyMode }">
              <div class="flex items-start gap-2">
                <div class="min-w-0 flex-1">
                  <div v-if="node.sender" class="text-xs text-gray-500 leading-none truncate mb-1">
                    <ChatHistoryHighlightedText :text="node.sender" :keyword="keyword" />
                  </div>
                </div>
                <div v-if="node.time" class="text-xs text-gray-400 flex-shrink-0 leading-none">
                  {{ node.time }}
                </div>
              </div>

              <div class="mt-1">
                <template v-if="node.renderType === 'chatHistory'">
                  <button
                    type="button"
                    class="wechat-chat-history-card wechat-special-card msg-radius text-left w-full max-w-[420px] cursor-pointer"
                    :data-testid="`forward-nested-toggle-${node.path}`"
                    @click="toggleNestedExpand(node.path)"
                  >
                    <div class="wechat-chat-history-body">
                      <div class="wechat-chat-history-title">
                        <ChatHistoryHighlightedText :text="node.title || '聊天记录'" :keyword="keyword" />
                      </div>
                      <div v-if="node.previewLines.length" class="wechat-chat-history-preview">
                        <div
                          v-for="(line, lineIdx) in node.previewLines"
                          :key="lineIdx"
                          class="wechat-chat-history-line"
                        >
                          <ChatHistoryHighlightedText :text="line" :keyword="keyword" />
                        </div>
                      </div>
                    </div>
                    <div class="wechat-chat-history-bottom flex items-center justify-between">
                      <span>聊天记录（{{ node.children.length }} 条子记录）</span>
                      <span v-if="node.children.length" class="text-[11px] opacity-75">
                        {{ isNestedExpanded(node.path) ? '收起' : '展开' }}
                      </span>
                    </div>
                  </button>

                  <ChatHistoryNestedMatches
                    v-if="node.matchedChildren && node.matchedChildren.length"
                    :items="node.matchedChildren"
                    :keyword="keyword"
                    :active-match-index="activeMatchIndex"
                  />
                  <ChatHistoryNestedMatches
                    v-else-if="isNestedExpanded(node.path) && node.children.length"
                    :items="toExpandedNestedItems(node.children)"
                    :keyword="keyword"
                    :active-match-index="-1"
                  />
                </template>

                <div
                  v-else-if="node.renderType === 'link'"
                  class="rounded-lg border border-gray-200 bg-white px-3 py-2 text-xs space-y-1 max-w-[440px]"
                >
                  <div class="font-medium text-gray-900">
                    <ChatHistoryHighlightedText :text="node.title || node.content || node.url || '链接'" :keyword="keyword" />
                  </div>
                  <div v-if="node.content && node.content !== node.title" class="text-gray-600">
                    <ChatHistoryHighlightedText :text="node.content" :keyword="keyword" />
                  </div>
                  <div class="flex items-center justify-between gap-2 text-[11px] text-gray-400">
                    <span v-if="node.from" class="truncate">{{ node.from }}</span>
                    <button
                      v-if="node.url && node.record.linkType !== 'finder'"
                      type="button"
                      class="text-blue-600 hover:underline flex-shrink-0"
                      @click="openExternal(node.url)"
                    >
                      外部打开
                    </button>
                  </div>
                </div>

                <div v-else-if="node.renderType === 'voice'" class="text-sm text-gray-900">
                  <span>[语音{{ node.record.voiceDuration ? ` ${node.record.voiceDuration}秒` : '' }}]</span>
                  <div v-if="node.voiceTranscript" class="mt-1 text-xs text-gray-700 whitespace-pre-wrap break-words">
                    <ChatHistoryHighlightedText :text="node.voiceTranscript" :keyword="keyword" />
                  </div>
                </div>

                <div v-else-if="node.renderType === 'image'" class="inline-block">
                  <img
                    v-if="node.record.imageUrl"
                    :src="node.record.imageUrl"
                    alt="图片"
                    class="max-w-[240px] max-h-[240px] rounded object-cover"
                  />
                  <div v-else class="text-sm text-gray-700">{{ node.content || '[图片]' }}</div>
                </div>

                <div v-else-if="node.renderType === 'video'" class="text-sm text-gray-700">
                  [视频{{ node.record.videoDuration ? ` ${node.record.videoDuration}秒` : '' }}]
                </div>

                <div v-else-if="node.renderType === 'emoji'" class="inline-block">
                  <img
                    v-if="node.record.emojiUrl"
                    :src="node.record.emojiUrl"
                    alt="表情"
                    class="w-24 h-24 object-contain"
                  />
                  <div v-else class="text-sm text-gray-700">{{ node.content || '[表情]' }}</div>
                </div>

                <div v-else-if="node.renderType === 'quote'" class="space-y-1 max-w-[440px]">
                  <div class="px-2 py-1 text-xs text-neutral-700 rounded bg-black/5">
                    [引用] <ChatHistoryHighlightedText :text="node.quoteLabel || '[引用消息]'" :keyword="keyword" />
                  </div>
                  <div class="text-sm text-gray-900 whitespace-pre-wrap break-words leading-relaxed">
                    <ChatHistoryHighlightedText :text="node.content" :keyword="keyword" />
                  </div>
                </div>

                <div v-else class="text-sm text-gray-900 whitespace-pre-wrap break-words leading-relaxed">
                  <template v-for="(seg, segIdx) in linkifyText(node.content)" :key="segIdx">
                    <span v-if="seg.type === 'text'">
                      <ChatHistoryHighlightedText :text="seg.content" :keyword="keyword" />
                    </span>
                    <button
                      v-else-if="seg.type === 'link'"
                      type="button"
                      class="forward-viewer-link"
                      @click="openExternal(seg.url)"
                    >
                      <ChatHistoryHighlightedText :text="seg.content" :keyword="keyword" />
                    </button>
                  </template>
                </div>
              </div>
            </div>
          </div>
        </template>
      </div>
    </template>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import ChatHistoryToolbar from '~/components/chat/ChatHistoryToolbar.vue'
import ChatHistoryHighlightedText from '~/components/chat/ChatHistoryHighlightedText.vue'
import ChatHistoryNestedMatches from '~/components/chat/ChatHistoryNestedMatches.vue'
import { showErrorAlert } from '~/composables/useErrorNotice'
import { linkifyMessageSegments, openMessageExternalUrl } from '~/lib/chat/message-links'
import {
  collectChatHistorySenders,
  downloadChatHistoryExport,
  filterChatHistoryRecords
} from '~/lib/chat/chat-history-tools'
import { PRIVACY_MODE_KEY, readPrivacyMode } from '~/lib/privacy-mode'

const loading = ref(true)
const errorMessage = ref('')
const clearedMessage = ref('')
const title = ref('')
const records = ref([])
const privacyMode = ref(false)
const keyword = ref('')
const sender = ref('')
const rawActiveMatchIndex = ref(0)
const expandedPaths = ref(new Set())
const bodyRef = ref(null)

let loadEpoch = 0
const cleanupFns = []

const effectivePrivacyMode = computed(() => Boolean(privacyMode.value))
const senders = computed(() => collectChatHistorySenders(records.value))
const filterResult = computed(() => filterChatHistoryRecords(records.value, {
  keyword: keyword.value,
  sender: sender.value
}))
const activeMatchIndex = computed(() => {
  const count = filterResult.value.matchedCount
  if (count <= 0) return -1
  return Math.min(Math.max(0, rawActiveMatchIndex.value), count - 1)
})

const clearAllContent = (reason = '合并转发独立窗口内容已清空。') => {
  loadEpoch += 1
  loading.value = false
  title.value = ''
  records.value = []
  keyword.value = ''
  sender.value = ''
  rawActiveMatchIndex.value = 0
  expandedPaths.value = new Set()
  errorMessage.value = ''
  clearedMessage.value = String(reason || '合并转发独立窗口内容已清空。')
}

const scrollMatchIntoView = (matchIndex) => {
  if (matchIndex < 0) return
  const container = bodyRef.value
  if (!container || typeof container.querySelector !== 'function') return
  const target = container.querySelector(`[data-forward-match-index="${matchIndex}"]`)
  if (target && typeof target.scrollIntoView === 'function') {
    target.scrollIntoView({ block: 'nearest' })
  }
}

const onKeywordChange = (value) => {
  keyword.value = String(value ?? '')
  rawActiveMatchIndex.value = 0
  if (activeMatchIndex.value >= 0) {
    void nextTick(() => scrollMatchIntoView(activeMatchIndex.value))
  }
}

const onSenderChange = (value) => {
  sender.value = String(value ?? '')
  rawActiveMatchIndex.value = 0
  if (activeMatchIndex.value >= 0) {
    void nextTick(() => scrollMatchIntoView(activeMatchIndex.value))
  }
}

const stepMatch = (delta) => {
  const count = filterResult.value.matchedCount
  if (count <= 0) return
  const current = activeMatchIndex.value >= 0 ? activeMatchIndex.value : 0
  const next = (current + delta + count) % count
  rawActiveMatchIndex.value = next
  void nextTick(() => scrollMatchIntoView(next))
}

const clearFilter = () => {
  keyword.value = ''
  sender.value = ''
  rawActiveMatchIndex.value = 0
}

const toggleNestedExpand = (path) => {
  const next = new Set(expandedPaths.value)
  if (next.has(path)) next.delete(path)
  else next.add(path)
  expandedPaths.value = next
}

const isNestedExpanded = (path) => expandedPaths.value.has(path)

const toExpandedNestedItems = (children) => (
  Array.isArray(children)
    ? children.map((child) => ({
      ...child,
      directMatch: false,
      matchIndex: -1,
      matchedChildren: child.children?.length ? toExpandedNestedItems(child.children) : []
    }))
    : []
)

const linkifyText = (content) => linkifyMessageSegments([{ type: 'text', content: String(content || '') }])

const openExternal = (url) => {
  void openMessageExternalUrl(url)
}

const onExport = (format) => {
  if (clearedMessage.value || !records.value.length) return
  try {
    downloadChatHistoryExport({
      title: title.value || '聊天记录',
      records: records.value,
      format,
      privacyMode: effectivePrivacyMode.value
    })
  } catch (error) {
    showErrorAlert(`导出失败：${error?.message || error}`)
  }
}

const syncPrivacyFromStorage = (event) => {
  if (!event || event.key === PRIVACY_MODE_KEY) {
    privacyMode.value = readPrivacyMode(false)
  }
}

onMounted(async () => {
  const api = typeof window !== 'undefined' ? window.wechatDesktop : null
  if (!api || api.isForwardWindow !== true || typeof api.getForwardViewerContext !== 'function') {
    loading.value = false
    errorMessage.value = '此页面仅用于桌面端独立合并转发窗口，网页端请在聊天合并转发浮窗内查看、检索与导出。'
    return
  }

  const removeLock = api.onAppLockChanged?.((locked) => {
    if (locked) clearAllContent('应用已锁定，已清空合并转发内容。')
  })
  if (typeof removeLock === 'function') cleanupFns.push(removeLock)

  const removeBackend = api.onBackendChanging?.((changing) => {
    if (changing) clearAllContent('后端正在切换，已清空合并转发内容。')
  })
  if (typeof removeBackend === 'function') cleanupFns.push(removeBackend)

  const removeClear = api.onForwardViewerClear?.(() => {
    clearAllContent('账号或锁屏状态已变更，已清空合并转发内容。')
  })
  if (typeof removeClear === 'function') cleanupFns.push(removeClear)

  const removePrivacy = api.onForwardViewerPrivacyChanged?.((enabled) => {
    privacyMode.value = Boolean(enabled)
  })
  if (typeof removePrivacy === 'function') cleanupFns.push(removePrivacy)

  if (typeof window !== 'undefined') {
    window.addEventListener('storage', syncPrivacyFromStorage)
    cleanupFns.push(() => window.removeEventListener('storage', syncPrivacyFromStorage))
  }

  const epoch = ++loadEpoch
  try {
    const context = await api.getForwardViewerContext()
    if (epoch !== loadEpoch) return
    if (!context || !Array.isArray(context.records)) {
      throw new Error('未能读取有效的合并转发记录。')
    }
    title.value = String(context.title || '聊天记录')
    records.value = context.records
    privacyMode.value = Boolean(context.privacyMode || readPrivacyMode(false))
    loading.value = false
  } catch (error) {
    if (epoch !== loadEpoch) return
    loading.value = false
    errorMessage.value = `加载合并转发内容失败：${error?.message || error}`
  }
})

onBeforeUnmount(() => {
  clearAllContent('窗口已关闭。')
  while (cleanupFns.length) {
    const fn = cleanupFns.pop()
    try { fn?.() } catch {}
  }
})
</script>

<style scoped>
.forward-viewer-link {
  color: #245fbd;
  cursor: pointer;
  overflow-wrap: anywhere;
  text-decoration: underline;
  text-underline-offset: 2px;
  background: transparent;
  border: 0;
  padding: 0;
  font: inherit;
}

.forward-viewer-row {
  content-visibility: auto;
  contain-intrinsic-size: auto 84px;
}

.chat-history-row--active-match {
  outline: 2px solid #07c160;
  outline-offset: -2px;
  background-color: rgba(7, 193, 96, 0.08);
}
</style>
