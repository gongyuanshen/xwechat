<template>
  <div
    ref="workspaceRef"
    class="message-input-workspace floating-input-capsule flex flex-col select-text"
    :style="{ height: `${inputHeight}px`, minHeight: dynamicMinHeight }"
  >
    <!-- Non-clipping liquid glass surface: popovers below stay outside its overflow clip -->
    <div class="input-glass-backdrop key-glass-surface" aria-hidden="true" />

    <!-- Top Draggable Resizer Handle -->
    <div
      class="chat-input-resizer h-1.5 w-full cursor-row-resize bg-transparent transition-colors select-none flex items-center justify-center group shrink-0"
      role="separator"
      tabindex="0"
      aria-orientation="horizontal"
      aria-label="调整输入框高度"
      :aria-valuenow="inputHeight"
      :aria-valuemin="MIN_HEIGHT"
      :aria-valuemax="MAX_HEIGHT"
      @pointerdown="startResize"
      @dblclick="resetHeight"
    >
      <div class="h-0.5 w-8 rounded-full transition-colors" />
    </div>

    <!-- Built-in WeChat Emoji Picker Popover (anchored to workspace so toolbar scroll never clips it) -->
    <WechatEmojiPicker
      v-if="emojiPickerOpen"
      @select="onSelectEmoji"
      @close="emojiPickerOpen = false"
    />
    <ScheduleSendPopover
      v-if="scheduleOpen"
      open
      :api="scheduleApi"
      :account="account"
      :username="contactUsername"
      :display-name="contactDisplayName"
      :is-group="isGroup"
      :privacy-mode="!!unref(state.privacyMode)"
      :seed-text="draftText"
      :seed-quote="pendingQuote"
      :seed-mentions="pendingMentions"
      :review-texts="sessionNeedsReviewOperations.map(op => op.content).filter(Boolean)"
      :focus-job-id="scheduleFocus"
      @close="scheduleOpen = false"
      @scheduled="onScheduled"
      @reviewed="onScheduleReviewed"
    />

    <!-- Group @Member Autocomplete Popover (never offers @所有人 / notify@all) -->
    <div
      v-if="mentionPickerOpen && isGroup"
      class="mention-picker-popover glass-modal-panel absolute bottom-[calc(100%+8px)] left-3 z-50 w-72 max-w-[90vw] rounded-[18px] overflow-hidden select-none"
      role="listbox"
      aria-label="选择要提醒的群成员"
      data-testid="mention-picker-popover"
      @click.stop
    >
      <div class="flex items-center justify-between border-b border-gray-100 dark:border-gray-800 px-3 py-1.5 text-[11px] text-gray-500 dark:text-gray-400">
        <span>选择群成员{{ mentionQuery ? `：${mentionQuery}` : '' }}</span>
        <span class="text-[10px] opacity-80">不支持 @所有人</span>
      </div>
      <div v-if="groupMembersLoading" class="px-3 py-3 text-xs text-gray-500">正在加载群成员…</div>
      <div v-else-if="groupMembersError" class="px-3 py-2 text-xs text-red-600 dark:text-red-400" role="alert">
        {{ groupMembersError }}
      </div>
      <div v-else-if="mentionCandidates.length === 0" class="px-3 py-3 text-xs text-gray-500">
        没有匹配的群成员
      </div>
      <div v-else class="max-h-56 overflow-y-auto py-1">
        <button
          v-for="(member, idx) in mentionCandidates"
          :key="member.memberId"
          type="button"
          role="option"
          :aria-selected="idx === mentionHighlightIndex"
          class="mention-picker-option w-full flex items-center gap-2 px-3 py-1.5 text-left text-xs transition-colors"
          :class="idx === mentionHighlightIndex
            ? 'mention-picker-option--active'
            : 'text-gray-800 dark:text-gray-200 hover:bg-gray-100 dark:hover:bg-gray-800'"
          :data-member-id="member.memberId"
          @mousedown.prevent="selectMentionMember(member)"
        >
          <span class="h-6 w-6 shrink-0 rounded overflow-hidden bg-gray-200 dark:bg-gray-700 flex items-center justify-center text-[10px] font-semibold text-gray-600 dark:text-gray-300">
            <img v-if="member.avatar" :src="member.avatar" :alt="member.displayName" class="h-full w-full object-cover" referrerpolicy="no-referrer" />
            <span v-else>{{ member.displayName.charAt(0) }}</span>
          </span>
          <span class="min-w-0 flex-1">
            <span class="block truncate font-medium">{{ member.displayName }}</span>
            <span v-if="member.username !== member.displayName" class="block truncate text-[10px] text-gray-400">{{ member.username }}</span>
          </span>
        </button>
      </div>
    </div>

    <!-- Session-Scoped Persistent needs_review Banner (preserved across session switches) -->
    <div
      v-if="sessionNeedsReviewOperations.length > 0"
      class="session-needs-review-banner mx-3 my-1 p-2 rounded border border-amber-300 dark:border-amber-700 bg-amber-50 dark:bg-amber-950/40 text-xs text-amber-900 dark:text-amber-200 shrink-0 space-y-1.5"
      role="status"
      data-testid="session-needs-review-banner"
    >
      <div
        v-for="op in sessionNeedsReviewOperations"
        :key="op.operationId || op.intentId || op.key"
        class="flex flex-wrap items-center justify-between gap-2"
        :data-operation-id="op.operationId"
      >
        <div class="min-w-0 flex-1">
          <span class="font-semibold">结果待核实（{{ op.errorCode || 'WECHAT_NATIVE_SEND_UNKNOWN' }}）：</span>
          <span>有消息已提交但结果未明，已禁止自动重发，请先在微信客户端确认。</span>
          <span v-if="op.reviewError" class="ml-1 text-red-600 dark:text-red-300">{{ op.reviewError }}</span>
        </div>
        <div class="flex shrink-0 items-center gap-1.5">
          <button
            type="button"
            class="rounded bg-emerald-600 px-2 py-0.5 text-[11px] font-medium text-white hover:bg-emerald-700 disabled:opacity-50"
            :disabled="!!op.reviewBusy || !op.operationId"
            data-testid="banner-review-observed-sent-btn"
            @click="reviewSessionOperation(op, 'observed_sent')"
          >
            {{ op.reviewBusy === 'observed_sent' ? '提交中…' : '我已在微信看到发出' }}
          </button>
          <button
            type="button"
            class="rounded border border-amber-500/60 bg-white dark:bg-transparent px-2 py-0.5 text-[11px] font-medium text-amber-900 dark:text-amber-200 hover:bg-amber-100 dark:hover:bg-amber-900/40 disabled:opacity-50"
            :disabled="!!op.reviewBusy || !op.operationId"
            data-testid="banner-review-confirmed-not-sent-btn"
            @click="reviewSessionOperation(op, 'confirmed_not_sent')"
          >
            {{ op.reviewBusy === 'confirmed_not_sent' ? '提交中…' : '确认未发出' }}
          </button>
        </div>
      </div>
    </div>

    <!-- Verbatim Transient Error Alert Banner (Debug-First / Let-It-Fail; cleared on session switch) -->
    <div
      v-if="errorInfo"
      class="chat-input-error-banner mx-3 my-1 p-2 rounded bg-red-50 dark:bg-red-950/40 border border-red-200 dark:border-red-800 text-xs text-red-700 dark:text-red-300 flex items-start justify-between gap-2 shadow-sm shrink-0"
      role="alert"
    >
      <div class="flex items-start gap-1.5 min-w-0">
        <span class="inline-block shrink-0 px-1 py-0.5 rounded font-mono font-bold text-[11px] bg-red-200/80 dark:bg-red-900/80 text-red-800 dark:text-red-200">
          {{ errorInfo.code }}
        </span>
        <span class="chat-input-error-message break-words">{{ errorInfo.message }}</span>
      </div>
      <button
        type="button"
        class="chat-input-error-dismiss shrink-0 text-red-400 hover:text-red-600 dark:hover:text-red-200 text-sm font-bold px-1 leading-none"
        title="关闭提示"
        aria-label="关闭错误提示"
        @click="errorInfo = null"
      >
        ×
      </button>
    </div>

    <div v-if="pendingAttachment" role="status" :class="`chat-input-${pendingAttachment.kind}-pending`" class="chat-input-pending-banner mx-3 my-1 p-2 rounded border border-amber-300 bg-amber-50 text-amber-900 dark:bg-amber-950/40 dark:text-amber-200 text-xs shrink-0">
      <p>附件发送结果待核对：请在微信「{{ pendingAttachment.display_name || pendingAttachment.username }}」中检查「{{ pendingAttachment.name }}」。后续附件已暂停，避免重复发送。</p>
      <div class="flex flex-wrap gap-3 mt-1">
        <button type="button" :class="`chat-input-${pendingAttachment.kind}-confirm`" class="underline disabled:opacity-40" :disabled="!attachmentTargetMatches || isSending" @click="confirmAttachmentSent">已在微信确认发送</button>
        <button type="button" :class="`chat-input-${pendingAttachment.kind}-retry-ready`" class="underline disabled:opacity-40" :disabled="!attachmentTargetMatches || isSending" @click="allowAttachmentRetry">已核对未发送，允许重试</button>
      </div>
      <details class="mt-1 max-h-20 overflow-y-auto">
        <summary class="cursor-pointer">查看原因</summary>
        <p class="break-words">{{ pendingAttachment.confirmation.code }}：{{ pendingAttachment.confirmation.message }}</p>
      </details>
    </div>

    <!-- Action Toolbar -->
    <div class="chat-input-toolbar flex items-center px-3 py-1 text-xs border-b border-gray-100 dark:border-gray-800/80 select-none shrink-0">
      <div class="chat-input-tools flex items-center gap-2">
        <button
          type="button"
          class="chat-input-btn-emoji inline-flex items-center gap-1 px-2 py-1 rounded-md text-xs text-gray-600 dark:text-gray-400 hover:bg-gray-100 dark:hover:bg-gray-800 disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
          :class="{ 'chat-input-tool-active': emojiPickerOpen }"
          :disabled="isDisabled || isSending"
          :aria-expanded="emojiPickerOpen"
          aria-label="微信默认表情"
          title="插入微信默认表情"
          data-testid="chat-input-btn-emoji"
          @click.stop="toggleEmojiPicker"
        >
          <svg class="chat-tool-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <circle cx="12" cy="12" r="9" />
            <path d="M8.5 14.5s1.3 2 3.5 2 3.5-2 3.5-2" />
            <circle cx="9" cy="10" r="0.8" fill="currentColor" />
            <circle cx="15" cy="10" r="0.8" fill="currentColor" />
          </svg>
          <span>表情</span>
        </button>

        <button
          type="button"
          class="chat-input-btn-schedule inline-flex items-center text-xs disabled:opacity-40 disabled:cursor-not-allowed"
          :disabled="isDisabled || isSending || isGeneratingAiReply"
          :aria-expanded="scheduleOpen"
          aria-haspopup="dialog"
          title="编排定时消息或查看当前会话的排程队列"
          data-testid="chat-input-btn-schedule"
          @click.stop="openSchedule()"
        >
          <svg class="chat-tool-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <circle cx="12" cy="12" r="9" /><path d="M12 7v5l3.5 2" />
          </svg>
          <span>定时 / 连发</span>
        </button>

        <button
          type="button"
          class="chat-input-btn-ai inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-xs font-medium disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
          :disabled="!canAiSuggest"
          :aria-busy="isGeneratingAiReply"
          title="根据最近上下文生成智能回复建议"
          @click="handleAiSuggest"
        >
          <svg v-if="isGeneratingAiReply" class="animate-spin h-3.5 w-3.5" viewBox="0 0 24 24" fill="none">
            <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4" />
            <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8v8H4z" />
          </svg>
          <svg v-else class="chat-tool-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m12 3 2.4 6.6L21 12l-6.6 2.4L12 21l-2.4-6.6L3 12l6.6-2.4L12 3Z" /></svg>
          <span>{{ isGeneratingAiReply ? '生成中...' : 'AI 建议' }}</span>
        </button>

        <button
          type="button"
          class="chat-input-btn-image inline-flex items-center gap-1 px-2 py-1 rounded-md text-xs text-gray-600 dark:text-gray-400 hover:bg-gray-100 dark:hover:bg-gray-800 disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
          disabled
          aria-disabled="true"
          :title="NATIVE_ATTACHMENT_UNSUPPORTED_NOTICE"
          @click="handlePickAttachment('image')"
        >
          <svg class="chat-tool-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="4" /><circle cx="8" cy="8" r="1.5" /><path d="m21 15-5-5L5 21" /></svg>
          <span>图片</span>
        </button>

        <button
          type="button"
          class="chat-input-btn-file inline-flex items-center gap-1 px-2 py-1 rounded-md text-xs text-gray-600 dark:text-gray-400 hover:bg-gray-100 dark:hover:bg-gray-800 disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
          disabled
          aria-disabled="true"
          :title="NATIVE_ATTACHMENT_UNSUPPORTED_NOTICE"
          @click="handlePickAttachment('file')"
        >
          <svg class="chat-tool-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m21 11-8.4 8.4a6 6 0 0 1-8.5-8.5l9-9a4 4 0 0 1 5.7 5.7l-9 9a2 2 0 0 1-2.8-2.8l8.4-8.4" /></svg>
          <span>文件</span>
        </button>

        <MessageRecognitionControl
          v-if="recognitionState"
          :state="recognitionState"
          compact
          @configure="state.configureRecognition()"
        />

        <AutoReplyControl
          :account="account"
          :session-id="contactUsername"
          :target-name="contactDisplayName"
          :group="isGroup"
        />

        <button
          type="button"
          class="chat-input-btn-clear inline-flex items-center gap-1 px-2 py-1 rounded-md text-xs text-gray-600 dark:text-gray-400 hover:bg-gray-100 dark:hover:bg-gray-800 disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
          :disabled="!canClear"
          title="清空输入框、引用、@提及与错误提示"
          @click="clearDraft"
        >
          <svg class="chat-tool-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7M14 10v7" /></svg>
          <span>清空</span>
        </button>
      </div>
    </div>

    <!-- Textarea & Send Button -->
    <div class="chat-input-body flex-1 flex flex-col min-h-0 relative px-3 py-1.5">
      <!-- Dismissible Private Quote Preview Bar -->
      <div
        v-if="pendingQuote && !isGroup"
        class="chat-quote-preview mb-1.5 flex items-center justify-between gap-2 rounded-lg px-2.5 py-1 text-xs text-gray-700 dark:text-gray-200 shrink-0"
        data-testid="quote-preview-bar"
      >
        <div class="min-w-0 flex-1 truncate">
          <span class="font-medium text-gray-900 dark:text-gray-100">引用 {{ pendingQuote.display_name }}：</span>
          <span class="text-gray-600 dark:text-gray-300">{{ pendingQuote.text }}</span>
        </div>
        <button
          type="button"
          class="shrink-0 rounded px-1 text-gray-400 hover:text-gray-700 dark:hover:text-gray-200 font-bold"
          aria-label="取消引用回复"
          title="取消引用"
          data-testid="quote-preview-dismiss"
          @click="clearQuote"
        >
          ×
        </button>
      </div>

      <!-- Active Group @Mentions Chips -->
      <div
        v-if="pendingMentions.length > 0 && isGroup"
        class="chat-mentions-bar mb-1.5 flex flex-wrap items-center gap-1.5 text-[11px] shrink-0"
        data-testid="active-mentions-bar"
      >
        <span class="text-gray-500 dark:text-gray-400">已提醒：</span>
        <span
          v-for="item in pendingMentions"
          :key="item.member_id"
          class="chat-mention-chip inline-flex items-center gap-1 rounded-full px-2 py-0.5 font-medium"
          :data-mention-id="item.member_id"
        >
          <span>@{{ item.display_name }}</span>
          <button
            type="button"
            class="hover:text-emerald-900 dark:hover:text-emerald-200 font-bold leading-none"
            :aria-label="`移除提醒 ${item.display_name}`"
            @click="removeMention(item.member_id)"
          >
            ×
          </button>
        </span>
      </div>

      <div v-if="selectedAttachments.length" class="chat-input-attachments max-h-32 overflow-y-auto shrink-0 mb-1" aria-label="待发送附件">
        <div v-for="attachment in selectedAttachments" :key="attachment.id" class="chat-input-attachment flex items-center gap-2 mb-1 text-xs">
          <img v-if="attachment.kind === 'image'" :src="attachment.previewDataUrl" :alt="attachment.name" class="chat-input-image-preview w-12 h-10 object-contain rounded border border-gray-200 dark:border-gray-700" />
          <svg v-else class="chat-input-file-preview h-8 w-8 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8l-6-6Z" /><path d="M14 2v6h6M8 13h8M8 17h5" /></svg>
          <div class="min-w-0 flex-1">
            <div class="chat-input-attachment-name truncate" :title="attachment.name">{{ attachment.name }}</div>
            <div class="chat-input-attachment-size text-gray-500">{{ formatFileSize(String(attachment.sizeBytes)) }}</div>
            <div class="text-gray-500 truncate">{{ attachmentTargetMatches ? `发送给 ${attachment.display_name || attachment.username}` : '附件属于原会话，请切回原会话或移除未发送项' }}</div>
          </div>
          <button type="button" :class="`chat-input-${attachment.kind}-remove`" class="chat-input-attachment-remove px-2 py-1 text-gray-500 disabled:opacity-40" :disabled="isSending || !!attachment.confirmation" :aria-label="`移除 ${attachment.name}`" @click="removeAttachment(attachment.id)">移除</button>
        </div>
        <p class="text-xs text-amber-700 dark:text-amber-300">{{ NATIVE_ATTACHMENT_UNSUPPORTED_NOTICE }}</p>
      </div>

      <textarea
        ref="textareaRef"
        v-model="draftText"
        aria-label="输入消息"
        class="chat-input-textarea flex-1 w-full resize-none outline-none bg-transparent text-sm text-gray-900 dark:text-gray-100 placeholder-gray-400 dark:placeholder-gray-500 disabled:opacity-60 disabled:cursor-not-allowed leading-relaxed overflow-y-auto"
        :placeholder="placeholderText"
        :disabled="isDisabled || isSending"
        rows="2"
        @input="onInput"
        @click="onTextareaCursorMove"
        @keyup="onTextareaKeyUp"
        @paste="onPaste"
        @keydown="onKeydown"
        @keydown.enter.exact="onEnter"
        @compositionstart="isComposing = true"
        @compositionend="isComposing = false"
      />

      <div class="chat-input-footer flex items-center justify-end gap-2 pt-1 pb-0.5 shrink-0">
        <div class="flex-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-gray-400 dark:text-gray-500" aria-live="polite">
          <AiPlanUsage v-if="draftUsesPlan" label="AI 建议使用 ChatGPT 套餐 · 管理用量 ↗" />
          <span>Enter 发送，Shift + Enter 换行</span>
          <span
            class="chat-input-attachment-notice text-amber-700 dark:text-amber-300"
            data-testid="native-attachment-notice"
          >{{ NATIVE_ATTACHMENT_UNSUPPORTED_NOTICE }}</span>
        </div>
        <button
          v-if="selectedAttachments.length"
          type="button"
          class="chat-input-btn-send-attachments px-3 py-1.5 rounded-md text-xs font-medium border disabled:opacity-40 disabled:cursor-not-allowed"
          disabled
          aria-disabled="true"
          :title="NATIVE_ATTACHMENT_UNSUPPORTED_NOTICE"
          @click="handleSendAttachment"
        >发送附件（{{ selectedAttachments.length }}）</button>
        <button
          type="button"
          class="chat-input-btn-send key-send inline-flex shrink-0 items-center justify-center gap-1.5 px-4 py-1.5 rounded-full text-xs font-semibold text-white disabled:opacity-40 disabled:cursor-not-allowed"
          :disabled="!canSend"
          :aria-busy="isSending"
          @click="handleSend"
        >
          <svg v-if="isSending" class="animate-spin h-3.5 w-3.5 text-white" viewBox="0 0 24 24" fill="none">
            <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4" />
            <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8v8H4z" />
          </svg>
          <span>{{ isSending ? '发送中...' : '发送' }}</span>
          <svg v-if="!isSending" class="chat-tool-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m22 2-7 20-4-9-9-4L22 2ZM22 2 11 13" /></svg>
        </button>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, ref, unref, watch, onDeactivated, onMounted, onUnmounted, nextTick } from 'vue'
import { useApi as defaultUseApi } from '~/composables/useApi'
import { formatFileSize } from '~/lib/chat/formatters'
import MessageRecognitionControl from '~/components/chat/MessageRecognitionControl.vue'
import AutoReplyControl from '~/components/chat/AutoReplyControl.vue'
import WechatEmojiPicker from '~/components/chat/WechatEmojiPicker.vue'
import ScheduleSendPopover from '~/components/chat/ScheduleSendPopover.vue'
import { defineNamedAsyncComponent } from '~/utils/asyncComponent'

const AiPlanUsage = defineNamedAsyncComponent('AiPlanUsage', () => import('../AiPlanUsage.vue'))
import { insertTextAtCursor } from '~/utils/wechatEmojis'
import {
  applyMentionInsertion,
  buildNativeQuotePayload,
  canonicalizeAccountId,
  createSessionDraftStore,
  filterGroupMembersForMention,
  findMentionTriggerAtCursor,
  generateIntentId,
  isGroupSession,
  makeSessionDraftKey,
  reconcileMentionsWithText,
  removeMentionFromDraft,
  validateSendGuard
} from '~/utils/nativeSendHelpers'
import {
  confirmedReviewOperation,
  extractSendErrorMeta,
  isExplicitSendRejection,
  isImmediateSyncConfirmation,
  mapBackendStatusToReceiptState
} from '~/utils/sendReceipt'
import { isImeComposing } from '~/utils/ime'

const props = defineProps({
  state: {
    type: Object,
    required: true
  },
  api: {
    type: Object,
    default: null
  }
})

// Resolve API service instance
const getApi = () => {
  if (props.api) return props.api
  if (props.state?.api) return props.state.api
  if (typeof globalThis !== 'undefined' && typeof globalThis.useApi === 'function') {
    return globalThis.useApi()
  }
  return defaultUseApi()
}

// Resizer constants & state
const MIN_HEIGHT = 100
const MAX_HEIGHT = 400
const DEFAULT_HEIGHT = 150
const STORAGE_KEY = 'ui.chat.input_height'
const NATIVE_ATTACHMENT_UNSUPPORTED_CODE = 'WECHAT_NATIVE_ATTACHMENT_UNSUPPORTED'
const NATIVE_ATTACHMENT_UNSUPPORTED_NOTICE = '原生注入发送暂不支持图片与文件，请直接在微信客户端发送'

const workspaceRef = ref(null)
const inputHeight = ref(DEFAULT_HEIGHT)
const textareaRef = ref(null)
const draftText = ref('')
const pendingQuote = ref(null)
const pendingMentions = ref([])
const isSending = ref(false)
const selectedAttachments = ref([])
const activeSuggestion = ref(null)
const isGeneratingAiReply = computed(() => activeSuggestion.value !== null)
const isComposing = ref(false)
const errorInfo = ref(null)
const emojiPickerOpen = ref(false)
const scheduleApi = computed(getApi)
const scheduleOpen = ref(false)
const scheduleFocus = ref('')

// Group @mention popover state
const mentionPickerOpen = ref(false)
const mentionQuery = ref('')
const mentionTriggerRange = ref(null)
const mentionHighlightIndex = ref(0)
const groupMembersList = ref([])
const groupMembersLoading = ref(false)
const groupMembersError = ref('')
const groupMembersCache = new Map()
let groupMembersFetchSeq = 0

// Per-session draft store keyed by `${account}::${username}`
const draftStore = props.state?.draftStore || createSessionDraftStore()

// Local fallback store for per-session needs_review notices when mounted standalone without useChatMessages
const localNeedsReviewBySession = ref({})

const draftUsesPlan = computed(() => unref(props.state.draftUsesPlan))
const recognitionState = computed(() => unref(props.state.recognitionState))

// Computed helpers to extract data from props.state safely
const account = computed(() => {
  const acc = unref(props.state?.selectedAccount)
  if (!acc) return ''
  if (typeof acc === 'object') return String(acc.account || acc.username || '').trim()
  return String(acc).trim()
})

const selfUsername = computed(() => {
  const accObj = unref(props.state?.selectedAccount)
  if (accObj && typeof accObj === 'object' && accObj.selfUsername) {
    return String(accObj.selfUsername).trim()
  }
  const infoMap = unref(props.state?.chatAccounts?.accountInfoByName)
  const info = infoMap && account.value ? infoMap[account.value] : null
  if (info?.selfUsername) return String(info.selfUsername).trim()
  return canonicalizeAccountId(account.value)
})

const selfDisplayName = computed(() => {
  const infoMap = unref(props.state?.chatAccounts?.accountInfoByName)
  const info = infoMap && account.value ? infoMap[account.value] : null
  return String(info?.selfDisplayName || info?.displayName || '我').trim() || '我'
})

const contact = computed(() => unref(props.state?.selectedContact) || null)
const contactUsername = computed(() => contact.value?.username || '')
const contactDisplayName = computed(() => {
  return contact.value?.name || contact.value?.enterpriseName || contact.value?.remark || contact.value?.nickname || ''
})
const isGroup = computed(() => isGroupSession(contactUsername.value, contact.value))
const currentSessionKey = computed(() => makeSessionDraftKey(account.value, contactUsername.value))

const hasAccount = computed(() => !!account.value)
const hasContact = computed(() => !!contactUsername.value)
const isDisabled = computed(() => !hasAccount.value || !hasContact.value)

const sessionNeedsReviewOperations = computed(() => {
  const fromState = unref(props.state?.activeSessionNeedsReviewOperations)
  if (Array.isArray(fromState)) return fromState
  const key = currentSessionKey.value
  if (!key) return []
  const localList = localNeedsReviewBySession.value[key]
  return Array.isArray(localList) ? localList.filter((item) => item.receiptState === 'needs_review') : []
})

// Review may complete in the composer, a message bubble or a different window.
watch(sessionNeedsReviewOperations, (current, previous) => {
  const id = errorInfo.value?.reviewIntentId
  if (id && previous.some(op => op.intentId === id) && !current.some(op => op.intentId === id)) {
    errorInfo.value = null
  }
})

const dynamicMinHeight = computed(() => {
  if (pendingAttachment.value) return '320px'
  if (selectedAttachments.value.length) return '260px'
  if (sessionNeedsReviewOperations.value.length > 0 && pendingQuote.value) return '230px'
  if (sessionNeedsReviewOperations.value.length > 0) return '210px'
  return undefined
})

const placeholderText = computed(() => {
  if (!hasAccount.value) {
    return '未选择解密账号，请先在左侧选择账号'
  }
  if (!hasContact.value) {
    return '未选定会话，请从左侧选择联系人或群聊'
  }
  return isGroup.value ? '输入消息，键入 @ 提醒群成员，Enter 发送' : '输入消息，Enter 发送'
})

const canSend = computed(() => {
  const text = draftText.value.trim()
  return hasAccount.value && hasContact.value && !isSending.value && !!text &&
    !sessionNeedsReviewOperations.value.some(item => String(item.content || '').trim() === text)
})

const pendingAttachment = computed(() => selectedAttachments.value.find(attachment => attachment.confirmation))
const attachmentTargetMatches = computed(() => selectedAttachments.value.every(attachment => attachment.account === account.value && attachment.username === contactUsername.value))

const canAiSuggest = computed(() => {
  return hasAccount.value && hasContact.value && !isSending.value && !isGeneratingAiReply.value
})

const canClear = computed(() => {
  return hasAccount.value && hasContact.value && !isSending.value && (
    !!draftText.value
    || !!pendingQuote.value
    || pendingMentions.value.length > 0
    || !!errorInfo.value
  )
})

const mentionCandidates = computed(() => {
  if (!isGroup.value) return []
  const selectedIds = new Set(pendingMentions.value.map((item) => item.member_id))
  return filterGroupMembersForMention(groupMembersList.value, mentionQuery.value, {
    selfUsername: selfUsername.value,
    account: account.value
  }).filter((member) => !selectedIds.has(member.memberId))
})

const persistCurrentDraft = () => {
  if (!account.value || !contactUsername.value) return
  draftStore.save(account.value, contactUsername.value, {
    text: draftText.value,
    quote: pendingQuote.value,
    mentions: pendingMentions.value
  })
}

const closeMentionPicker = () => {
  mentionPickerOpen.value = false
  mentionQuery.value = ''
  mentionTriggerRange.value = null
  mentionHighlightIndex.value = 0
}

// Per-session draft switch handler (saves previous draft, restores next draft, clears transient error banner, preserves needs_review)
let prevSessionAccount = account.value
let prevSessionUsername = contactUsername.value

watch(
  [account, contactUsername],
  ([nextAccount, nextUsername]) => {
    if (prevSessionAccount && prevSessionUsername && (prevSessionAccount !== nextAccount || prevSessionUsername !== nextUsername)) {
      draftStore.save(prevSessionAccount, prevSessionUsername, {
        text: draftText.value,
        quote: pendingQuote.value,
        mentions: pendingMentions.value
      })
    }

    activeSuggestion.value = null
    const restored = draftStore.load(nextAccount, nextUsername)
    const nextIsGroup = isGroupSession(nextUsername, contact.value)
    draftText.value = restored.text
    pendingQuote.value = nextIsGroup ? null : restored.quote
    pendingMentions.value = nextIsGroup ? reconcileMentionsWithText(restored.text, restored.mentions) : []

    // Clear transient error banner on session switch (needs_review notices stay preserved per session).
    errorInfo.value = null
    scheduleOpen.value = false
    scheduleFocus.value = ''
    emojiPickerOpen.value = false
    closeMentionPicker()
    groupMembersError.value = ''
    groupMembersList.value = []

    prevSessionAccount = nextAccount
    prevSessionUsername = nextUsername
    void nextTick(() => resizeDraft())
  },
  { flush: 'sync', immediate: true }
)

// Auto-resizing textarea logic
const resizeDraft = () => {
  const textarea = textareaRef.value
  if (!textarea) return
  textarea.style.height = 'auto'
  textarea.style.height = `${Math.max(28, textarea.scrollHeight)}px`
}

const ensureGroupMembersLoaded = async () => {
  if (!isGroup.value || !account.value || !contactUsername.value) return
  const key = makeSessionDraftKey(account.value, contactUsername.value)
  if (groupMembersCache.has(key)) {
    groupMembersList.value = groupMembersCache.get(key)
    groupMembersError.value = ''
    return
  }
  const api = getApi()
  if (typeof api?.getChatGroupMembers !== 'function') {
    groupMembersList.value = []
    return
  }
  const seq = ++groupMembersFetchSeq
  const reqAccount = account.value
  const reqUsername = contactUsername.value
  groupMembersLoading.value = true
  groupMembersError.value = ''
  try {
    const resp = await api.getChatGroupMembers({
      account: reqAccount,
      username: reqUsername,
      limit: 200,
      offset: 0,
      include_stats: false
    })
    if (seq !== groupMembersFetchSeq || reqAccount !== account.value || reqUsername !== contactUsername.value) return
    if (!resp || typeof resp !== 'object' || !Array.isArray(resp.members)) {
      throw new Error('群成员列表响应格式无效')
    }
    const respAccount = typeof resp.account === 'string' ? resp.account.trim() : ''
    const respUsername = typeof resp.username === 'string' ? resp.username.trim() : ''
    if ((respAccount && respAccount !== reqAccount) || (respUsername && respUsername !== reqUsername)) {
      throw new Error('群成员列表响应与当前会话不匹配')
    }
    const members = resp.members
    groupMembersCache.set(key, members)
    if (groupMembersCache.size > 32) {
      const oldest = groupMembersCache.keys().next().value
      if (oldest) groupMembersCache.delete(oldest)
    }
    groupMembersList.value = members
  } catch (err) {
    if (seq !== groupMembersFetchSeq || reqAccount !== account.value || reqUsername !== contactUsername.value) return
    groupMembersList.value = []
    groupMembersError.value = err?.message || '群成员加载失败'
  } finally {
    if (seq === groupMembersFetchSeq) groupMembersLoading.value = false
  }
}

const syncMentionTriggerFromTextarea = () => {
  if (!isGroup.value || isDisabled.value || isSending.value) {
    closeMentionPicker()
    return
  }
  const textarea = textareaRef.value
  const cursorPos = textarea && Number.isInteger(textarea.selectionStart)
    ? textarea.selectionStart
    : draftText.value.length
  const trigger = findMentionTriggerAtCursor(draftText.value, cursorPos)
  if (!trigger) {
    closeMentionPicker()
    return
  }
  mentionTriggerRange.value = { start: trigger.start, end: trigger.end }
  mentionQuery.value = trigger.query
  mentionHighlightIndex.value = 0
  mentionPickerOpen.value = true
  void ensureGroupMembersLoaded()
}

const onInput = () => {
  if (pendingMentions.value.length > 0) {
    pendingMentions.value = reconcileMentionsWithText(draftText.value, pendingMentions.value)
  }
  persistCurrentDraft()
  resizeDraft()
  syncMentionTriggerFromTextarea()
}

const onTextareaCursorMove = () => {
  if (mentionPickerOpen.value) {
    syncMentionTriggerFromTextarea()
  }
}

const onTextareaKeyUp = (event) => {
  const navKeys = ['ArrowLeft', 'ArrowRight', 'Home', 'End']
  if (navKeys.includes(event?.key)) {
    syncMentionTriggerFromTextarea()
  }
}

// Quote reply handlers (private chat only; strictly forbids group chat or quote+mentions mix)
const setQuoteMessage = (message) => {
  if (!hasAccount.value || !hasContact.value) return false
  if (isGroup.value) {
    errorInfo.value = {
      code: 'WECHAT_NATIVE_INVALID_REQUEST',
      message: '原生引用回复仅支持私聊会话'
    }
    return false
  }
  if (pendingMentions.value.length > 0) {
    errorInfo.value = {
      code: 'WECHAT_NATIVE_INVALID_REQUEST',
      message: '不支持同时使用引用回复与群 @提醒'
    }
    return false
  }
  try {
    const payload = buildNativeQuotePayload(message, {
      account: account.value,
      selfUsername: selfUsername.value,
      selfDisplayName: selfDisplayName.value,
      contactUsername: contactUsername.value,
      contactDisplayName: contactDisplayName.value
    })
    pendingQuote.value = payload
    errorInfo.value = null
    persistCurrentDraft()
    void nextTick(() => textareaRef.value?.focus?.())
    return true
  } catch (err) {
    errorInfo.value = {
      code: String(err?.code || 'WECHAT_NATIVE_INVALID_REQUEST'),
      message: String(err?.message || '无法引用该消息')
    }
    return false
  }
}

const clearQuote = () => {
  pendingQuote.value = null
  persistCurrentDraft()
}

// Group @member selection (both popover and programmatic @Ta from ChatOverlays / GroupMembersSidebar)
const selectMentionMember = (member) => {
  if (!hasAccount.value || !hasContact.value) return false
  if (pendingQuote.value) {
    errorInfo.value = {
      code: 'WECHAT_NATIVE_INVALID_REQUEST',
      message: '不支持同时使用引用回复与群 @提醒'
    }
    return false
  }
  try {
    const { nextText, nextMentions, nextCursor } = applyMentionInsertion({
      text: draftText.value,
      mentions: pendingMentions.value,
      member,
      triggerStart: mentionTriggerRange.value?.start ?? null,
      cursorPos: mentionTriggerRange.value?.end ?? null,
      isGroup: isGroup.value,
      selfUsername: selfUsername.value,
      account: account.value
    })
    draftText.value = nextText
    pendingMentions.value = nextMentions
    errorInfo.value = null
    closeMentionPicker()
    persistCurrentDraft()
    void nextTick(() => {
      resizeDraft()
      const textarea = textareaRef.value
      if (textarea) {
        textarea.focus?.()
        if (typeof textarea.setSelectionRange === 'function') {
          textarea.setSelectionRange(nextCursor, nextCursor)
        }
      }
    })
    return true
  } catch (err) {
    closeMentionPicker()
    errorInfo.value = {
      code: String(err?.code || 'WECHAT_NATIVE_INVALID_REQUEST'),
      message: String(err?.message || '无法添加群 @提醒')
    }
    return false
  }
}

const removeMention = (memberId) => {
  const { nextText, nextMentions } = removeMentionFromDraft({
    text: draftText.value,
    mentions: pendingMentions.value,
    memberId
  })
  draftText.value = nextText
  pendingMentions.value = nextMentions
  persistCurrentDraft()
  void nextTick(() => {
    resizeDraft()
    textareaRef.value?.focus?.()
  })
}

const openSchedule = (jobId = '') => {
  closeMentionPicker()
  emojiPickerOpen.value = false
  scheduleFocus.value = jobId
  scheduleOpen.value = true
}

const onScheduled = ({ job, consumedSeed }) => {
  if (consumedSeed && job.account === account.value && job.username === contactUsername.value) clearDraft()
}

const onScheduleReviewed = job => {
  if (job.account !== account.value || job.username !== contactUsername.value) return
  const uncertain = job.segment_results.find(item => item.status === 'outcome_unknown')
  if (uncertain) props.state.notifySendReceiptChanged?.(job.account, job.username, uncertain.intent_id)
  void props.state.loadSessionSendOperations?.(job.account, job.username)
}

watch(() => unref(props.state.pendingScheduleCommand), target => {
  if (target?.account === account.value && target.username === contactUsername.value) {
    openSchedule(target.scheduled_job_id)
  }
})

// Emoji picker handlers (A5.1)
const toggleEmojiPicker = () => {
  if (isDisabled.value || isSending.value) return
  emojiPickerOpen.value = !emojiPickerOpen.value
  if (emojiPickerOpen.value) closeMentionPicker()
}

const onSelectEmoji = (code) => {
  if (isDisabled.value || isSending.value) return
  const textarea = textareaRef.value
  const start = textarea && Number.isInteger(textarea.selectionStart) ? textarea.selectionStart : draftText.value.length
  const end = textarea && Number.isInteger(textarea.selectionEnd) ? textarea.selectionEnd : start
  const { nextText, nextCursor } = insertTextAtCursor(draftText.value, code, start, end)
  draftText.value = nextText
  if (pendingMentions.value.length > 0) {
    pendingMentions.value = reconcileMentionsWithText(draftText.value, pendingMentions.value)
  }
  emojiPickerOpen.value = false
  persistCurrentDraft()
  void nextTick(() => {
    resizeDraft()
    const el = textareaRef.value
    if (el) {
      el.focus?.()
      if (typeof el.setSelectionRange === 'function') {
        el.setSelectionRange(nextCursor, nextCursor)
      }
    }
  })
}

// Watch programmatic commands from ChatOverlays / GroupMembersSidebar via chatState
watch(
  () => unref(props.state?.pendingQuoteCommand),
  (cmd) => {
    if (cmd && cmd.message) {
      setQuoteMessage(cmd.message)
    }
  }
)

watch(
  () => unref(props.state?.pendingMentionCommand),
  (cmd) => {
    if (cmd && cmd.member) {
      selectMentionMember(cmd.member)
    }
  }
)

// Drag Resizer Handlers
let startY = 0
let startHeight = 0

const onPointerMove = (e) => {
  const deltaY = startY - e.clientY
  inputHeight.value = Math.max(MIN_HEIGHT, Math.min(MAX_HEIGHT, startHeight + deltaY))
}

const onPointerUp = () => {
  if (typeof window !== 'undefined') {
    window.removeEventListener('pointermove', onPointerMove)
    window.removeEventListener('pointerup', onPointerUp)
  }
  try {
    localStorage.setItem(STORAGE_KEY, String(inputHeight.value))
  } catch {}
}

const startResize = (e) => {
  startY = e.clientY
  startHeight = inputHeight.value
  if (typeof window !== 'undefined') {
    window.addEventListener('pointermove', onPointerMove)
    window.addEventListener('pointerup', onPointerUp)
  }
}

const resetHeight = () => {
  inputHeight.value = DEFAULT_HEIGHT
  try {
    localStorage.setItem(STORAGE_KEY, String(DEFAULT_HEIGHT))
  } catch {}
}

// Keyboard handling (mention popover navigation + Escape dismiss + Enter/Shift+Enter guard)
const onKeydown = (e) => {
  if (isImeComposing(e) || isComposing.value) return
  if (mentionPickerOpen.value && isGroup.value) {
    const count = mentionCandidates.value.length
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      if (count > 0) mentionHighlightIndex.value = (mentionHighlightIndex.value + 1) % count
      return
    }
    if (e.key === 'ArrowUp') {
      e.preventDefault()
      if (count > 0) mentionHighlightIndex.value = (mentionHighlightIndex.value - 1 + count) % count
      return
    }
    if (e.key === 'Tab' && count > 0) {
      e.preventDefault()
      selectMentionMember(mentionCandidates.value[mentionHighlightIndex.value] || mentionCandidates.value[0])
      return
    }
    if (e.key === 'Escape') {
      e.preventDefault()
      e.stopPropagation()
      closeMentionPicker()
      return
    }
  }
  if (e.key === 'Escape' && emojiPickerOpen.value) {
    e.preventDefault()
    e.stopPropagation()
    emojiPickerOpen.value = false
  }
}

// Keyboard Enter & IME Guard
const onEnter = (e) => {
  if (isImeComposing(e) || isComposing.value) {
    return
  }
  if (mentionPickerOpen.value && isGroup.value && mentionCandidates.value.length > 0) {
    e.preventDefault()
    selectMentionMember(mentionCandidates.value[mentionHighlightIndex.value] || mentionCandidates.value[0])
    return
  }
  e.preventDefault()
  void handleSend()
}

// Local fallback tracker for needs_review when mounted standalone
const recordLocalNeedsReview = (targetAccount, targetUsername, item) => {
  const key = makeSessionDraftKey(targetAccount, targetUsername)
  if (!key) return
  const existing = Array.isArray(localNeedsReviewBySession.value[key]) ? localNeedsReviewBySession.value[key] : []
  const filtered = existing.filter((entry) => entry.intentId !== item.intentId && (!item.operationId || entry.operationId !== item.operationId))
  localNeedsReviewBySession.value = {
    ...localNeedsReviewBySession.value,
    [key]: [...filtered, item]
  }
}

const reviewSessionOperation = async (op, resolution) => {
  if (!op || !op.operationId) return
  if (typeof props.state?.reviewSendOperation === 'function') {
    try {
      await props.state.reviewSendOperation({
        account: op.account || account.value,
        username: op.username || contactUsername.value,
        operationId: op.operationId,
        intentId: op.intentId,
        resolution
      })
    } catch {
      // Inline error is already attached to op.reviewError by useChatMessages.
    }
    return
  }

  // Standalone fallback
  const api = getApi()
  if (typeof api?.reviewChatSendOperation !== 'function') return
  const targetAccount = op.account || account.value
  const targetUsername = op.username || contactUsername.value
  const key = makeSessionDraftKey(targetAccount, targetUsername)
  const updateLocal = (patch) => {
    const list = Array.isArray(localNeedsReviewBySession.value[key]) ? localNeedsReviewBySession.value[key] : []
    localNeedsReviewBySession.value = {
      ...localNeedsReviewBySession.value,
      [key]: list.map((item) => (item.operationId === op.operationId ? { ...item, ...patch } : item))
    }
  }
  updateLocal({ reviewBusy: resolution, reviewError: '' })
  try {
    const resp = await api.reviewChatSendOperation(op.operationId, { resolution })
    const reviewed = confirmedReviewOperation(resp, {
      account: targetAccount, username: targetUsername, operationId: op.operationId, intentId: op.intentId, resolution
    })
    const nextState = mapBackendStatusToReceiptState({ status: reviewed.status, resolution })
    updateLocal({ receiptState: nextState, reviewResolution: resolution, reviewBusy: '', reviewError: '' })
  } catch (err) {
    const meta = extractSendErrorMeta(err, '提交人工核销失败')
    updateLocal({ reviewBusy: '', reviewError: meta.code ? `${meta.code}：${meta.message}` : meta.message })
  }
}

const triggerPostSendSync = () => {
  if (typeof props.state?.snapshotRefresh?.refreshOnce === 'function') {
    void props.state.snapshotRefresh.refreshOnce()
    return
  }
  if (typeof props.state?.refreshChatFromWechat === 'function') {
    void props.state.refreshChatFromWechat()
    return
  }
  if (typeof props.state?.refreshSelectedMessages === 'function') {
    props.state.refreshSelectedMessages()
  }
}

const executeSend = async ({
  targetAccount,
  targetUsername,
  targetDisplayName,
  text,
  quote = null,
  mentions = [],
  clearComposerOnSuccess = true,
  previousFailedKey = ''
}) => {
  const targetIsGroup = isGroupSession(targetUsername, contact.value)
  const reconciledMentions = targetIsGroup ? reconcileMentionsWithText(text, mentions) : []
  const guard = validateSendGuard({
    text,
    quote,
    mentions: reconciledMentions,
    isGroup: targetIsGroup
  })
  if (!guard.ok) {
    errorInfo.value = { code: guard.code, message: guard.message }
    return false
  }

  const intentId = generateIntentId()
  isSending.value = true
  errorInfo.value = null
  emojiPickerOpen.value = false
  closeMentionPicker()

  props.state?.registerOptimisticOutgoing?.({
    account: targetAccount,
    username: targetUsername,
    intentId,
    content: text,
    quote,
    mentions: reconciledMentions
  })
  props.state?.updateOptimisticOutgoing?.(targetAccount, targetUsername, intentId, {
    receiptState: 'waiting_receipt',
    stage: 'native.submitting'
  })

  let submitted = false
  try {
    const api = getApi()
    const payload = {
      account: targetAccount,
      username: targetUsername,
      display_name: targetDisplayName || null,
      content: text,
      intent_id: intentId
    }
    if (quote) {
      payload.quote = { ...quote }
    }
    if (reconciledMentions.length > 0) {
      payload.mentions = reconciledMentions.map((m) => ({
        member_id: m.member_id,
        display_name: m.display_name
      }))
    }

    submitted = true
    const receipt = await api.sendChatMessage(payload)
    if (!isImmediateSyncConfirmation(receipt)) {
      throw Object.assign(new Error('后端未返回终结回执，请先核实本次发送结果'), {
        code: 'WECHAT_SEND_UNCONFIRMED', needs_review: true
      })
    }

    const nextReceiptState = mapBackendStatusToReceiptState({
      status: receipt.status,
      confirmation: receipt.confirmation
    })
    props.state?.updateOptimisticOutgoing?.(targetAccount, targetUsername, intentId, {
      operationId: String(receipt.operation_id || ''),
      serverMessageId: String(receipt.server_message_id || ''),
      localId: Number(receipt.local_id || 0),
      receiptState: nextReceiptState,
      stage: String(receipt.confirmation || receipt.status),
      errorCode: '',
      errorMessage: ''
    })
    props.state?.notifySendReceiptChanged?.(targetAccount, targetUsername, intentId)

    if (previousFailedKey) {
      props.state?.dismissOptimisticOutgoing?.(targetAccount, targetUsername, previousFailedKey)
    }

    // Debug-First / Let-It-Fail: Draft is ONLY cleared on successful send!
    if (clearComposerOnSuccess && targetAccount === account.value && targetUsername === contactUsername.value) {
      draftText.value = ''
      pendingQuote.value = null
      pendingMentions.value = []
      draftStore.clear(targetAccount, targetUsername)
      await nextTick()
      resizeDraft()
      textareaRef.value?.focus?.()
    } else if (clearComposerOnSuccess) {
      draftStore.clear(targetAccount, targetUsername)
    }

    triggerPostSendSync()
    return true
  } catch (err) {
    // Debug-First / Let-It-Fail: Draft is strictly PRESERVED on error. NEVER cleared!
    const meta = extractSendErrorMeta(err, '发送消息失败')
    const needsReview = meta.needsReview || (submitted && !isExplicitSendRejection(err))
    if (needsReview) {
      const reviewEntry = {
        key: `optimistic:${intentId}`,
        intentId,
        operationId: meta.operationId,
        account: targetAccount,
        username: targetUsername,
        content: text,
        quote,
        mentions: reconciledMentions,
        receiptState: 'needs_review',
        stage: meta.stage || 'outcome_unknown',
        errorCode: meta.code,
        errorMessage: meta.message,
        reviewBusy: '',
        reviewError: ''
      }
      if (typeof props.state?.updateOptimisticOutgoing === 'function') {
        props.state.updateOptimisticOutgoing(targetAccount, targetUsername, intentId, {
          operationId: meta.operationId,
          receiptState: 'needs_review',
          stage: meta.stage || 'outcome_unknown',
          errorCode: meta.code,
          errorMessage: meta.message
        })
        if (!meta.operationId && typeof props.state?.loadSessionSendOperations === 'function') {
          void props.state.loadSessionSendOperations(targetAccount, targetUsername)
        }
      } else {
        recordLocalNeedsReview(targetAccount, targetUsername, reviewEntry)
      }
    } else {
      props.state?.updateOptimisticOutgoing?.(targetAccount, targetUsername, intentId, {
        operationId: meta.operationId,
        receiptState: 'rejected',
        stage: meta.stage || 'send.rejected',
        errorCode: meta.code,
        errorMessage: meta.message
      })
    }
    if (needsReview || meta.operationId) {
      props.state?.notifySendReceiptChanged?.(targetAccount, targetUsername, intentId)
    }

    if (targetAccount === account.value && targetUsername === contactUsername.value) {
      errorInfo.value = {
        code: meta.code,
        message: meta.message,
        reviewIntentId: needsReview ? intentId : null
      }
    }
    return false
  } finally {
    isSending.value = false
  }
}

// Send Message Handler
const handleSend = async () => {
  // Synchronous concurrency lock check
  if (isSending.value) return
  if (!canSend.value) return

  const content = draftText.value.trim()
  if (!content) return

  await executeSend({
    targetAccount: account.value,
    targetUsername: contactUsername.value,
    targetDisplayName: contactDisplayName.value || null,
    text: draftText.value,
    quote: pendingQuote.value,
    mentions: pendingMentions.value,
    clearComposerOnSuccess: true
  })
}

// Explicit Manual Resend Handler (ONLY triggered by user click after confirmed_not_sent or pre-commit rejection; generates a fresh UUID intent_id)
const manualResendOutgoing = async (receiptItem) => {
  if (isSending.value || !receiptItem) return false
  if (receiptItem.receiptState === 'needs_review') return false
  const text = String(receiptItem.content || '')
  if (!text.trim()) return false
  return await executeSend({
    targetAccount: receiptItem.account || account.value,
    targetUsername: receiptItem.username || contactUsername.value,
    targetDisplayName: contactDisplayName.value || null,
    text,
    quote: receiptItem.quote || null,
    mentions: Array.isArray(receiptItem.mentions) ? receiptItem.mentions : [],
    clearComposerOnSuccess: false,
    previousFailedKey: receiptItem.key || receiptItem.intentId || ''
  })
}

const showAttachmentUnsupportedError = () => {
  errorInfo.value = {
    code: NATIVE_ATTACHMENT_UNSUPPORTED_CODE,
    message: NATIVE_ATTACHMENT_UNSUPPORTED_NOTICE
  }
}

const showAttachmentError = (err, kind) => {
  const code = err.code || err.data?.code || (typeof err.detail === 'object' ? err.detail?.code : '') || `${kind.toUpperCase()}_SEND_ERROR`
  const message = err.message || err.detail || err.data?.detail || String(err)
  errorInfo.value = {
    code: String(code),
    message: typeof message === 'object' ? (message.message || message.detail || JSON.stringify(message)) : String(message)
  }
}

const onPaste = (event) => {
  const files = Array.from(event.clipboardData?.files || [])
  if (!files.length) return
  event.preventDefault()
  showAttachmentUnsupportedError()
}

const handlePickAttachment = () => {
  showAttachmentUnsupportedError()
}

const removeAttachment = (id) => {
  if (isSending.value) return
  selectedAttachments.value = selectedAttachments.value.filter(attachment => attachment.id !== id || attachment.confirmation)
}

const confirmAttachmentSent = () => {
  if (!pendingAttachment.value || !attachmentTargetMatches.value || isSending.value) return
  selectedAttachments.value = selectedAttachments.value.filter(attachment => attachment.id !== pendingAttachment.value.id)
  if (typeof props.state?.refreshSelectedMessages === 'function') {
    props.state.refreshSelectedMessages()
  }
}

const allowAttachmentRetry = () => {
  if (!pendingAttachment.value || !attachmentTargetMatches.value || isSending.value) return
  delete pendingAttachment.value.confirmation
}

const handleSendAttachment = async () => {
  if (isSending.value) return
  if (!selectedAttachments.value.length) {
    showAttachmentUnsupportedError()
    return
  }
  const attachment = selectedAttachments.value[0]
  isSending.value = true
  errorInfo.value = null
  try {
    const api = getApi()
    const target = {
      account: attachment.account || account.value,
      username: attachment.username || contactUsername.value,
      display_name: attachment.display_name ?? (contactDisplayName.value || null)
    }
    const invoke = attachment.kind === 'image' ? api?.sendChatImage : api?.sendChatFile
    if (typeof invoke !== 'function') {
      showAttachmentUnsupportedError()
      return
    }
    await (attachment.kind === 'image'
      ? invoke({ ...target, image_path: attachment.path })
      : invoke({ ...target, file_path: attachment.path }))
    showAttachmentUnsupportedError()
  } catch (err) {
    showAttachmentError(err, attachment.kind || 'attachment')
  } finally {
    isSending.value = false
  }
}

// AI Reply Suggestion Handler
const handleAiSuggest = async () => {
  if (!canAiSuggest.value) return
  const request = Symbol()
  activeSuggestion.value = request
  errorInfo.value = null

  try {
    const api = getApi()
    const res = await api.getAiSuggestedReply({
      account: account.value,
      username: contactUsername.value,
      display_name: contactDisplayName.value || null,
      count: 10,
    }, () => activeSuggestion.value === request)

    if (activeSuggestion.value !== request || res === null) return
    if (typeof res?.suggestion !== 'string' || !res.suggestion.trim()) {
      throw new Error('AI 建议未返回有效的回复草稿')
    }
    draftText.value = res.suggestion
    if (pendingMentions.value.length > 0) {
      pendingMentions.value = reconcileMentionsWithText(draftText.value, pendingMentions.value)
    }
    persistCurrentDraft()
    await nextTick()
    if (activeSuggestion.value !== request) return
    resizeDraft()
    textareaRef.value?.focus?.()
  } catch (err) {
    if (activeSuggestion.value !== request) return
    const code = err.code || err.data?.code || (typeof err.detail === 'object' ? err.detail?.code : '') || 'AI_SUGGEST_ERROR'
    const message = err.message || err.detail || err.data?.detail || '获取 AI 建议失败'
    errorInfo.value = {
      code: String(code),
      message: typeof message === 'object' ? (message.message || message.detail || JSON.stringify(message)) : String(message)
    }
  } finally {
    if (activeSuggestion.value === request) activeSuggestion.value = null
  }
}

// Clear Draft Handler
const clearDraft = () => {
  if (isSending.value) return
  draftText.value = ''
  pendingQuote.value = null
  pendingMentions.value = []
  errorInfo.value = null
  closeMentionPicker()
  emojiPickerOpen.value = false
  draftStore.clear(account.value, contactUsername.value)
  nextTick(() => {
    resizeDraft()
    textareaRef.value?.focus?.()
  })
}

const onDocumentClick = (event) => {
  if (!emojiPickerOpen.value && !mentionPickerOpen.value) return
  const root = workspaceRef.value
  if (root && event?.target && root.contains(event.target)) return
  emojiPickerOpen.value = false
  closeMentionPicker()
}

// The floating capsule overlays the message stream; publish its occupied height so the
// stream padding and jump-to-bottom button never sit underneath it.
const CAPSULE_BOTTOM_GAP = 12
let capsuleObserver = null
const publishCapsuleHeight = () => {
  const root = workspaceRef.value
  const pane = root?.closest?.('.island-chat, .conversation-pane')
  if (!pane) return
  const height = root.offsetHeight
  if (!height) return
  const list = pane.querySelector('.message-list')
  const pinnedToEnd = !!list && list.clientHeight > 0 && list.scrollHeight - list.scrollTop - list.clientHeight < 8
  pane.style.setProperty('--composer-occupied-height', `${height + CAPSULE_BOTTOM_GAP}px`)
  if (pinnedToEnd) list.scrollTop = list.scrollHeight
}

// Lifecycle Hooks
onMounted(() => {
  try {
    const saved = localStorage.getItem(STORAGE_KEY)
    if (saved) {
      const parsed = Number.parseInt(saved, 10)
      if (!Number.isNaN(parsed)) {
        inputHeight.value = Math.max(MIN_HEIGHT, Math.min(MAX_HEIGHT, parsed))
      }
    }
  } catch {}
  if (typeof document !== 'undefined') {
    document.addEventListener('click', onDocumentClick)
  }
  if (typeof props.state?.registerManualResendHandler === 'function') {
    props.state.registerManualResendHandler(manualResendOutgoing)
  }
  publishCapsuleHeight()
  if (typeof ResizeObserver === 'function' && workspaceRef.value) {
    capsuleObserver = new ResizeObserver(publishCapsuleHeight)
    capsuleObserver.observe(workspaceRef.value)
  }
})

onUnmounted(() => {
  activeSuggestion.value = null
  capsuleObserver?.disconnect()
  capsuleObserver = null
  if (typeof window !== 'undefined') {
    window.removeEventListener('pointermove', onPointerMove)
    window.removeEventListener('pointerup', onPointerUp)
  }
  if (typeof document !== 'undefined') {
    document.removeEventListener('click', onDocumentClick)
  }
  if (typeof props.state?.registerManualResendHandler === 'function') {
    props.state.registerManualResendHandler(null)
  }
})

onDeactivated(() => {
  activeSuggestion.value = null
  scheduleOpen.value = false
  onPointerUp()
  emojiPickerOpen.value = false
  closeMentionPicker()
})

defineExpose({
  draftText,
  pendingQuote,
  pendingMentions,
  selectedAttachments,
  isSending,
  isGeneratingAiReply,
  errorInfo,
  inputHeight,
  emojiPickerOpen,
  mentionPickerOpen,
  mentionCandidates,
  sessionNeedsReviewOperations,
  draftStore,
  handleSend,
  manualResendOutgoing,
  reviewSessionOperation,
  setQuoteMessage,
  clearQuote,
  selectMentionMember,
  removeMention,
  onSelectEmoji,
  handlePickAttachment,
  handleSendAttachment,
  handleAiSuggest,
  clearDraft,
  resizeDraft
})
</script>

<style scoped>
.message-input-workspace {
  min-height: min-content;
}
.message-input-workspace:focus-within > .input-glass-backdrop { border-color: color-mix(in srgb, var(--accent, var(--chat-focus-ring)) 46%, transparent); }
.chat-input-resizer { border-radius: 22px 22px 0 0; }
.chat-input-resizer > div { background: var(--hairline, var(--chat-input-border)); }
.chat-input-resizer:hover { background: transparent; }
.chat-input-resizer:hover > div { background: var(--accent, var(--chat-focus-ring)); }
.chat-input-toolbar { min-height: 38px; padding: 3px 10px 7px; overflow-x: hidden; border-color: var(--hairline, var(--app-border-subtle)); }
.chat-input-tools { gap: 4px 6px; flex-wrap: wrap; white-space: nowrap; }
.chat-input-tools > * { flex-shrink: 0; max-width: 100%; }
.chat-input-footer .plan-usage { color: var(--app-text-secondary); }
.chat-input-body { min-height: min-content; }
.chat-input-tools > button { height: 28px; gap: 6px; border-radius: 9px; padding: 4px 8px; color: var(--app-text-secondary); }
.chat-input-tools > button:hover:not(:disabled), .chat-input-tools > .chat-input-tool-active { color: var(--accent, var(--chat-accent)); background: var(--accent-soft, var(--chat-subtle-bg)); }
.chat-input-tools > .chat-input-btn-ai { color: var(--ai-accent, var(--chat-ai-text)); background: var(--ai-pill-bg, var(--chat-ai-bg)); border-radius: 999px; padding-right: 11px; padding-left: 11px; }
.chat-input-tools > .chat-input-btn-ai:hover:not(:disabled) { color: var(--ai-accent, var(--chat-ai-text)); background: var(--ai-pill-bg, var(--chat-ai-bg)); filter: brightness(.97); }
.chat-tool-icon { width: 15px; height: 15px; flex-shrink: 0; }
.chat-input-body { padding: 9px 14px 10px; }
.chat-input-textarea { background: transparent; color: var(--txt-1, var(--app-text-primary)); caret-color: var(--accent, var(--chat-focus-ring)); font-size: 14px; line-height: 1.65; }
.chat-input-textarea::placeholder { color: var(--txt-3, var(--chat-sender-name)); }
.chat-input-footer { padding-top: 5px; }
.chat-input-footer > div { color: var(--txt-2, var(--app-text-secondary)); }
.chat-input-btn-send { min-width: 78px; height: 32px; gap: 8px; border-radius: 999px; }
.chat-input-btn-send-attachments { border-color: var(--accent, var(--chat-accent)); color: var(--accent, var(--chat-accent)); border-radius: 999px; }
.chat-input-btn-send-attachments:hover:not(:disabled) { background: var(--accent-soft, var(--chat-subtle-bg)); }
.chat-quote-preview { border-left: 3px solid var(--accent, var(--chat-accent)); background: var(--quote-well-bg, var(--quote-bubble-bg)); color: var(--txt-2, var(--quote-bubble-text)); box-shadow: var(--quote-well-shadow, none); }
.chat-mention-chip { color: var(--accent, var(--chat-accent)); background: var(--accent-soft, var(--chat-subtle-bg)); }
.mention-picker-option--active { color: var(--accent, var(--chat-accent)); background: var(--accent-soft, var(--chat-subtle-bg)); }
.chat-input-tools > button:focus-visible, .chat-input-footer button:focus-visible, .chat-input-resizer:focus-visible { outline: 2px solid var(--chat-focus-ring); outline-offset: 2px; }
@container (max-width: 1120px) {
  .chat-input-tools { min-width: 0; flex-wrap: wrap; gap: 4px 5px; }
  .chat-input-tools > button { padding-inline: 7px; }
  .chat-input-tools > .chat-input-btn-ai { padding-inline: 9px; }
}
@container (max-width: 900px) {
  .chat-input-tools { min-width: 0; flex-wrap: wrap; gap: 3px; }
  .chat-input-tools > .auto-reply-control { max-width: 100%; }
  .chat-input-tools > button, .chat-input-tools > .chat-input-btn-ai { padding-inline: 6px; }
  .chat-input-tools > button > span { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
}
@container (max-width: 480px) {
  .chat-input-body { padding-right: 10px; padding-left: 10px; }
  .chat-input-footer { flex-wrap: wrap; }
  .chat-input-footer > div { font-size: 10px; }
}
</style>
