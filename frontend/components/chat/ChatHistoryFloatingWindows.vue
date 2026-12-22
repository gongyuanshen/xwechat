<template>
  <div
    v-for="win in floatingWindows"
    :key="win.id"
    class="fixed"
    :style="{ left: win.x + 'px', top: win.y + 'px', zIndex: win.zIndex }"
    @mousedown="focusFloatingWindow(win.id)"
  >
    <div
      class="chat-floating-window rounded-xl overflow-hidden flex flex-col"
      :style="{ width: win.width + 'px', height: win.height + 'px' }"
    >
      <div
        class="chat-floating-window__header px-3 py-2 flex items-center justify-between select-none cursor-move"
        @mousedown.stop="startFloatingWindowDrag(win.id, $event)"
        @touchstart.stop="startFloatingWindowDrag(win.id, $event)"
      >
        <div class="chat-floating-window__title text-sm truncate min-w-0">
          {{ win.title || (win.kind === 'link' ? '链接' : '聊天记录') }}
        </div>
        <button
          type="button"
          class="chat-floating-window__close p-2 rounded flex-shrink-0"
          aria-label="关闭"
          title="关闭"
          @click.stop="closeFloatingWindow(win.id)"
        >
          <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
          </svg>
        </button>
      </div>

      <ChatHistoryToolbar
        v-if="win.kind === 'chatHistory'"
        :keyword="getWindowView(win).keyword"
        :sender="getWindowView(win).sender"
        :senders="getWindowView(win).senders"
        :total-count="getWindowView(win).filterResult.totalCount"
        :nested-count="getWindowView(win).filterResult.nestedCount"
        :has-filter="getWindowView(win).filterResult.hasFilter"
        :matched-count="getWindowView(win).filterResult.matchedCount"
        :active-match-index="getWindowView(win).activeMatchIndex"
        :privacy-mode="isPrivacyMode"
        :can-popout="canOpenForwardPopout"
        :popout-busy="popoutBusyWinId === win.id"
        :export-disabled="!!win.loading"
        @update:keyword="setWindowKeyword(win, $event)"
        @update:sender="setWindowSender(win, $event)"
        @prev-match="stepWindowMatch(win, -1)"
        @next-match="stepWindowMatch(win, 1)"
        @clear-filter="clearWindowFilter(win)"
        @export-markdown="exportWindowRecords(win, 'markdown')"
        @export-txt="exportWindowRecords(win, 'txt')"
        @open-popout="openWindowInDesktopPopout(win)"
      />

      <div
        :ref="(el) => setWindowBodyRef(win.id, el)"
        class="chat-floating-window__body flex-1 overflow-auto"
      >
        <template v-if="win.kind === 'chatHistory'">
          <div v-if="win.loading" class="text-xs text-gray-500 text-center py-2">加载中...</div>
          <div v-if="!win.records || !win.records.length" class="text-sm text-gray-500 text-center py-10">
            没有可显示的聊天记录
          </div>
          <div
            v-else-if="getWindowView(win).filterResult.hasFilter && !getWindowView(win).filterResult.items.length"
            data-testid="forward-empty-match"
            class="text-sm text-gray-500 text-center py-10"
          >
            没有匹配筛选条件的子消息
          </div>
          <template v-else>
            <div
              v-for="(node, idx) in getWindowView(win).filterResult.items"
              :key="node.record.id || node.path || idx"
              class="chat-floating-window__row px-4 py-3 flex gap-3"
              :class="{
                'chat-history-row--active-match': node.directMatch && node.matchIndex === getWindowView(win).activeMatchIndex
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
                      class="text-xs text-gray-500 leading-none truncate mb-1"
                    >
                      <ChatHistoryHighlightedText :text="node.sender" :keyword="getWindowView(win).keyword" />
                    </div>
                  </div>
                  <div v-if="node.record.fullTime || node.record.sourcetime" class="text-xs text-gray-400 flex-shrink-0 leading-none">
                    {{ node.record.fullTime || node.record.sourcetime }}
                  </div>
                </div>

                <div class="mt-1">
                  <template v-if="node.record.renderType === 'chatHistory'">
                    <div
                      class="wechat-chat-history-card wechat-special-card msg-radius cursor-pointer"
                      @click.stop="openNestedChatHistory(node.record)"
                    >
                      <div class="wechat-chat-history-body">
                        <div class="wechat-chat-history-title">
                          <ChatHistoryHighlightedText :text="node.record.title || '聊天记录'" :keyword="getWindowView(win).keyword" />
                        </div>
                        <div v-if="getChatHistoryPreviewLines(node.record).length" class="wechat-chat-history-preview">
                          <div
                            v-for="(line, lineIndex) in getChatHistoryPreviewLines(node.record)"
                            :key="lineIndex"
                            class="wechat-chat-history-line"
                          >
                            <ChatHistoryHighlightedText :text="line" :keyword="getWindowView(win).keyword" />
                          </div>
                        </div>
                      </div>
                      <div class="wechat-chat-history-bottom"><span>聊天记录</span></div>
                    </div>
                    <ChatHistoryNestedMatches
                      v-if="node.matchedChildren && node.matchedChildren.length"
                      :items="node.matchedChildren"
                      :keyword="getWindowView(win).keyword"
                      :active-match-index="getWindowView(win).activeMatchIndex"
                    />
                  </template>

                  <LinkCard
                    v-else-if="node.record.renderType === 'link' && node.record.linkType === 'finder'"
                    :href="node.record.url"
                    :heading="node.record.title || node.record.content"
                    :preview="node.record.preview"
                    :from="node.record.from"
                    link-type="finder"
                    @preview-error="onChatHistoryLinkPreviewError(node.record)"
                    @contextmenu="openMediaContextMenu($event, node.record, 'message')"
                  />

                  <div
                    v-else-if="node.record.renderType === 'link'"
                    class="wechat-link-card wechat-special-card msg-radius cursor-pointer"
                    @click.stop="openChatHistoryLinkWindow(node.record)"
                    @contextmenu="openMediaContextMenu($event, node.record, 'message')"
                  >
                    <div class="wechat-link-content">
                      <div class="wechat-link-title">
                        <ChatHistoryHighlightedText :text="node.record.title || node.record.content || node.record.url || '链接'" :keyword="getWindowView(win).keyword" />
                      </div>
                      <div v-if="node.record.content || node.record.preview" class="wechat-link-summary">
                        <div v-if="node.record.content" class="wechat-link-desc">
                          <ChatHistoryHighlightedText :text="node.record.content" :keyword="getWindowView(win).keyword" />
                        </div>
                        <div v-if="node.record.preview" class="wechat-link-thumb">
                          <img
                            :src="node.record.preview"
                            :alt="node.record.title || '链接预览'"
                            class="wechat-link-thumb-img"
                            referrerpolicy="no-referrer"
                            loading="lazy"
                            decoding="async"
                            @error="onChatHistoryLinkPreviewError(node.record)"
                          />
                        </div>
                      </div>
                    </div>
                    <div class="wechat-link-from">
                      <div class="wechat-link-from-avatar" :style="node.record._fromAvatarImgOk ? { background: '#fff', color: 'transparent' } : null" aria-hidden="true">
                        <span v-if="!node.record.fromAvatar || !node.record._fromAvatarImgOk">{{ getChatHistoryLinkFromAvatarText(node.record) || '\u200B' }}</span>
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

                  <MessageContent
                    v-else-if="node.record.renderType === 'voice'"
                    :message="voiceRecordMessage(win, node.record, idx)"
                    :state="messageState"
                    :hide-type-footer="true"
                  />

                  <div
                    v-else-if="node.record.renderType === 'image'"
                    class="msg-radius overflow-hidden cursor-pointer inline-block"
                    @click="node.record.imageUrl && openImagePreview(node.record.imageUrl)"
                    @contextmenu="openMediaContextMenu($event, node.record, 'image')"
                  >
                    <img v-if="node.record.imageUrl" :src="node.record.imageUrl" alt="图片" class="max-w-[240px] max-h-[240px] object-cover hover:opacity-90 transition-opacity" />
                    <div v-else class="px-3 py-2 text-sm text-gray-700">{{ node.record.content || '[图片]' }}</div>
                  </div>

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
                      aria-label="播放视频"
                      @click.stop="openVideoPreview(node.record.videoUrl, node.record.videoThumbUrl)"
                    >
                      <span class="w-12 h-12 rounded-full bg-black/45 flex items-center justify-center">
                        <svg class="w-6 h-6 text-white" fill="currentColor" viewBox="0 0 24 24" aria-hidden="true"><path d="M8 5v14l11-7z" /></svg>
                      </span>
                    </button>
                    <div v-if="node.record.videoDuration" class="absolute bottom-2 right-2 text-xs text-white bg-black/55 px-1.5 py-0.5 rounded">
                      {{ formatChatHistoryVideoDuration(node.record.videoDuration) }}
                    </div>
                  </div>

                  <div
                    v-else
                    class="text-sm text-gray-900 whitespace-pre-wrap break-words leading-relaxed"
                    @contextmenu="openMediaContextMenu($event, node.record, 'message')"
                  >
                    <template v-for="(segment, segmentIndex) in recordTextSegments(node.record.content)" :key="segmentIndex">
                      <span v-if="segment.type === 'text'">
                        <ChatHistoryHighlightedText :text="segment.content" :keyword="getWindowView(win).keyword" />
                      </span>
                      <a
                        v-else-if="segment.type === 'link'"
                        class="chat-history-text-link"
                        :href="segment.url"
                        target="_blank"
                        rel="noopener noreferrer"
                        @click.prevent.stop="openRecordUrl(segment.url)"
                      ><ChatHistoryHighlightedText :text="segment.content" :keyword="getWindowView(win).keyword" /></a>
                      <img v-else :src="segment.emojiSrc" :alt="segment.content" class="inline-block w-[1.25em] h-[1.25em] align-text-bottom mx-px" />
                    </template>
                  </div>
                </div>
              </div>
            </div>
          </template>
        </template>

        <template v-else-if="win.kind === 'link'">
          <div class="p-4 space-y-3">
            <LinkCard
              v-if="win.linkType === 'finder'"
              :href="win.url"
              :heading="win.title || win.content"
              :preview="win.preview"
              :from="win.from"
              link-type="finder"
              @preview-error="onChatHistoryLinkPreviewError(win)"
              @contextmenu="openMediaContextMenu($event, win, 'message')"
            />
            <template v-else>
            <div
              class="wechat-link-card wechat-special-card msg-radius cursor-pointer"
              @click.stop="win.url && openRecordUrl(win.url)"
              @contextmenu="openMediaContextMenu($event, win, 'message')"
            >
              <div class="wechat-link-content">
                <div class="wechat-link-title">{{ win.title || win.url || '链接' }}</div>
                <div v-if="win.content || win.preview" class="wechat-link-summary">
                  <div v-if="win.content" class="wechat-link-desc">{{ win.content }}</div>
                  <div v-if="win.preview" class="wechat-link-thumb">
                    <img :src="win.preview" :alt="win.title || '链接预览'" class="wechat-link-thumb-img" referrerpolicy="no-referrer" loading="lazy" decoding="async" @error="onChatHistoryLinkPreviewError(win)" />
                  </div>
                </div>
              </div>
              <div class="wechat-link-from">
                <div class="wechat-link-from-avatar" :style="win._fromAvatarImgOk ? { background: '#fff', color: 'transparent' } : null" aria-hidden="true">
                  <span v-if="!win.fromAvatar || !win._fromAvatarImgOk">{{ getChatHistoryLinkFromAvatarText(win) || '\u200B' }}</span>
                  <img
                    v-if="win.fromAvatar && !win._fromAvatarImgError"
                    :src="win.fromAvatar"
                    alt=""
                    class="wechat-link-from-avatar-img"
                    referrerpolicy="no-referrer"
                    loading="lazy"
                    decoding="async"
                    @load="onChatHistoryFromAvatarLoad(win)"
                    @error="onChatHistoryFromAvatarError(win)"
                  />
                </div>
                <div class="wechat-link-from-name">{{ getChatHistoryLinkFromText(win) || '\u200B' }}</div>
              </div>
            </div>

            <div v-if="win.url" class="text-xs text-gray-500 break-all">{{ win.url }}</div>
            <div class="flex gap-2">
              <button
                class="px-3 py-1.5 text-sm rounded-md border border-gray-200 bg-white hover:bg-gray-50"
                type="button"
                :disabled="!win.url"
                :class="!win.url ? 'opacity-50 cursor-not-allowed' : ''"
                @click.stop="win.url && openRecordUrl(win.url)"
              >
                在浏览器打开
              </button>
              <button
                class="px-3 py-1.5 text-sm rounded-md border border-gray-200 bg-white hover:bg-gray-50"
                type="button"
                :disabled="!win.url"
                :class="!win.url ? 'opacity-50 cursor-not-allowed' : ''"
                @click.stop="win.url && copyRecordUrl(win.url)"
              >
                复制链接
              </button>
            </div>
            </template>
            <div v-if="win.loading" class="text-xs text-gray-500">解析中...</div>
          </div>
        </template>
      </div>
    </div>
  </div>
</template>

<script>
import { computed, defineComponent, nextTick, reactive, ref, watch } from 'vue'
import MessageContent from '~/components/chat/MessageContent.vue'
import LinkCard from '~/components/chat/LinkCard.vue'
import ChatHistoryToolbar from '~/components/chat/ChatHistoryToolbar.vue'
import ChatHistoryHighlightedText from '~/components/chat/ChatHistoryHighlightedText.vue'
import ChatHistoryNestedMatches from '~/components/chat/ChatHistoryNestedMatches.vue'
import { showErrorAlert } from '~/composables/useErrorNotice'
import { linkifyMessageSegments, openMessageExternalUrl } from '~/lib/chat/message-links'
import {
  collectChatHistorySenders,
  downloadChatHistoryExport,
  filterChatHistoryRecords,
  serializeForwardViewerPayload
} from '~/lib/chat/chat-history-tools'
import { useChatAccountsStore } from '~/stores/chatAccounts'

const readMaybeRef = (value) => {
  if (value && typeof value === 'object' && 'value' in value) return value.value
  return value
}

export default defineComponent({
  name: 'ChatHistoryFloatingWindows',
  components: {
    MessageContent,
    LinkCard,
    ChatHistoryToolbar,
    ChatHistoryHighlightedText,
    ChatHistoryNestedMatches
  },
  props: {
    state: { type: Object, required: true }
  },
  setup(props) {
    const filterStateByWinId = reactive({})
    const windowBodyRefs = new Map()
    const popoutBusyWinId = ref('')

    const isPrivacyMode = computed(() => Boolean(readMaybeRef(props.state?.privacyMode)))
    const canOpenForwardPopout = computed(() => (
      typeof window !== 'undefined'
      && typeof window.wechatDesktop?.openForwardViewerWindow === 'function'
      && window.wechatDesktop?.isForwardWindow !== true
    ))

    const ensureFilterState = (winId) => {
      const key = String(winId || '')
      if (!filterStateByWinId[key]) {
        filterStateByWinId[key] = {
          keyword: '',
          sender: '',
          activeMatchIndex: 0
        }
      }
      return filterStateByWinId[key]
    }

    const setWindowBodyRef = (winId, el) => {
      const key = String(winId || '')
      if (el) windowBodyRefs.set(key, el)
      else windowBodyRefs.delete(key)
    }

    const scrollMatchIntoView = (winId, matchIndex) => {
      if (matchIndex < 0) return
      const container = windowBodyRefs.get(String(winId || ''))
      if (!container || typeof container.querySelector !== 'function') return
      const target = container.querySelector(`[data-forward-match-index="${matchIndex}"]`)
      if (target && typeof target.scrollIntoView === 'function') {
        target.scrollIntoView({ block: 'nearest' })
      }
    }

    const windowViewsById = computed(() => {
      const list = readMaybeRef(props.state?.floatingWindows)
      const map = {}
      if (!Array.isArray(list)) return map
      for (const win of list) {
        if (!win || win.kind !== 'chatHistory') continue
        const key = String(win.id || '')
        const state = filterStateByWinId[key] || { keyword: '', sender: '', activeMatchIndex: 0 }
        const records = Array.isArray(win.records) ? win.records : []
        const senders = collectChatHistorySenders(records)
        const filterResult = filterChatHistoryRecords(records, {
          keyword: state.keyword,
          sender: state.sender
        })
        const activeMatchIndex = filterResult.matchedCount > 0
          ? Math.min(Math.max(0, state.activeMatchIndex), filterResult.matchedCount - 1)
          : -1
        map[key] = {
          keyword: state.keyword,
          sender: state.sender,
          senders,
          filterResult,
          activeMatchIndex
        }
      }
      return map
    })

    const EMPTY_WINDOW_VIEW = Object.freeze({
      keyword: '',
      sender: '',
      senders: [],
      filterResult: {
        hasFilter: false,
        keyword: '',
        sender: '',
        totalCount: 0,
        nestedCount: 0,
        matchedCount: 0,
        matches: [],
        items: []
      },
      activeMatchIndex: -1
    })

    const getWindowView = (win) => {
      const key = String(win?.id || '')
      return windowViewsById.value[key] || EMPTY_WINDOW_VIEW
    }

    const setWindowKeyword = (win, value) => {
      const state = ensureFilterState(win?.id)
      state.keyword = String(value ?? '')
      state.activeMatchIndex = 0
      const view = getWindowView(win)
      if (view.activeMatchIndex >= 0) {
        void nextTick(() => scrollMatchIntoView(win?.id, view.activeMatchIndex))
      }
    }

    const setWindowSender = (win, value) => {
      const state = ensureFilterState(win?.id)
      state.sender = String(value ?? '')
      state.activeMatchIndex = 0
      const view = getWindowView(win)
      if (view.activeMatchIndex >= 0) {
        void nextTick(() => scrollMatchIntoView(win?.id, view.activeMatchIndex))
      }
    }

    const stepWindowMatch = (win, delta) => {
      const state = ensureFilterState(win?.id)
      const view = getWindowView(win)
      const count = view.filterResult.matchedCount
      if (count <= 0) return
      const current = view.activeMatchIndex >= 0 ? view.activeMatchIndex : 0
      const next = (current + delta + count) % count
      state.activeMatchIndex = next
      void nextTick(() => scrollMatchIntoView(win?.id, next))
    }

    const clearWindowFilter = (win) => {
      const state = ensureFilterState(win?.id)
      state.keyword = ''
      state.sender = ''
      state.activeMatchIndex = 0
    }

    const resolveCurrentAccount = () => {
      const fromState = String(readMaybeRef(props.state?.selectedAccount) || '').trim()
      if (fromState) return fromState
      try {
        const store = useChatAccountsStore()
        return String(readMaybeRef(store?.selectedAccount) || '').trim()
      } catch {
        return ''
      }
    }

    const exportWindowRecords = (win, format) => {
      try {
        downloadChatHistoryExport({
          title: win?.title || '聊天记录',
          records: Array.isArray(win?.records) ? win.records : [],
          format,
          privacyMode: isPrivacyMode.value
        })
      } catch (error) {
        showErrorAlert(`导出失败：${error?.message || error}`)
      }
    }

    const openWindowInDesktopPopout = async (win) => {
      if (!canOpenForwardPopout.value || popoutBusyWinId.value) return
      const winId = String(win?.id || '')
      popoutBusyWinId.value = winId
      try {
        const account = resolveCurrentAccount()
        const payload = serializeForwardViewerPayload({
          account,
          title: win?.title || '聊天记录',
          info: win?.info,
          records: Array.isArray(win?.records) ? win.records : [],
          privacyMode: isPrivacyMode.value
        })
        await window.wechatDesktop.openForwardViewerWindow(payload)
      } catch (error) {
        showErrorAlert(`打开独立窗口失败：${error?.message || error}`)
      } finally {
        if (popoutBusyWinId.value === winId) popoutBusyWinId.value = ''
      }
    }

    watch(
      () => {
        const list = readMaybeRef(props.state?.floatingWindows)
        return Array.isArray(list) ? list.map((item) => String(item?.id || '')) : []
      },
      (ids) => {
        const active = new Set(ids)
        for (const key of Object.keys(filterStateByWinId)) {
          if (!active.has(key)) delete filterStateByWinId[key]
        }
      }
    )

    const recordTextSegments = (content) => {
      const parser = props.state?.parseTextWithEmoji
      const segments = typeof parser === 'function'
        ? parser(String(content || ''))
        : [{ type: 'text', content: String(content || '') }]
      return linkifyMessageSegments(segments)
    }

    const openRecordUrl = (url) => {
      if (typeof props.state?.openUrlInBrowser === 'function') {
        props.state.openUrlInBrowser(url)
        return
      }
      void openMessageExternalUrl(url)
    }

    const copyRecordUrl = async (url) => {
      try {
        await navigator.clipboard.writeText(String(url || ''))
      } catch (error) {
        showErrorAlert(`复制失败：${error.message}`)
      }
    }

    const voiceRecordMessage = (win, record, index) => {
      const transcript = String(record?.voiceTranscript || '').trim()
      return {
        ...record,
        id: String(record?.id || `${win?.id || 'chat-history'}-voice-${index}`),
        isSent: false,
        voiceRead: true,
        content: String(record?.content || '[语音]'),
        voiceTranscript: transcript,
        voiceTranscriptStatus: transcript
          ? 'success'
          : String(record?.voiceTranscriptStatus || 'idle').trim() || 'idle'
      }
    }

    return {
      ...props.state,
      // 合并转发浮窗只提供播放和已有转写，不在浮窗内发起新的转写任务。
      messageState: { ...props.state, transcribeVoiceLocally: undefined },
      isPrivacyMode,
      canOpenForwardPopout,
      popoutBusyWinId,
      setWindowBodyRef,
      getWindowView,
      setWindowKeyword,
      setWindowSender,
      stepWindowMatch,
      clearWindowFilter,
      exportWindowRecords,
      openWindowInDesktopPopout,
      recordTextSegments,
      openRecordUrl,
      copyRecordUrl,
      voiceRecordMessage
    }
  }
})
</script>

<style scoped>
.chat-history-text-link {
  color: #245fbd;
  cursor: pointer;
  overflow-wrap: anywhere;
  text-decoration: none;
}

.chat-history-text-link:hover {
  color: #174a99;
  text-decoration: underline;
  text-underline-offset: 2px;
}

.chat-history-row--active-match {
  outline: 2px solid #07c160;
  outline-offset: -2px;
  background-color: rgba(7, 193, 96, 0.08);
}
</style>
