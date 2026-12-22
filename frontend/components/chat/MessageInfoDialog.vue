<template>
  <div
    v-if="open && message"
    class="message-info-overlay fixed inset-0 z-[14000] flex items-center justify-center bg-black/45 px-3 py-4"
    role="dialog"
    aria-modal="true"
    aria-labelledby="message-info-dialog-title"
    data-testid="message-info-dialog"
    @click.self="emit('close')"
  >
    <div
      class="message-info-panel flex max-h-[84vh] w-full max-w-[600px] flex-col overflow-hidden rounded-xl border border-[var(--app-border)] bg-[var(--app-surface-bg)] text-[var(--app-text-primary)] shadow-2xl"
      @click.stop
    >
      <div class="flex items-center justify-between gap-3 border-b border-[var(--app-border-soft)] px-4 py-3">
        <div class="min-w-0">
          <h3 id="message-info-dialog-title" class="truncate text-[14px] font-semibold">消息信息</h3>
          <p class="mt-0.5 truncate text-[11px] text-[var(--app-text-muted)]">{{ info.typeSummary }}</p>
        </div>
        <button
          type="button"
          class="flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-[var(--app-text-muted)] transition hover:bg-[var(--app-surface-muted)] hover:text-[var(--app-text-primary)]"
          aria-label="关闭消息信息"
          title="关闭 (Esc)"
          @click="emit('close')"
        >
          <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
            <path d="M6 6l12 12M18 6L6 18" />
          </svg>
        </button>
      </div>

      <div class="flex-1 space-y-3 overflow-y-auto px-4 py-3 text-[12px]">
        <!-- 基本信息 -->
        <section class="rounded-lg border border-[var(--app-border-soft)] bg-[var(--app-surface-soft)] p-3">
          <div class="mb-2 text-[11px] font-semibold text-[var(--app-text-muted)]">基础标识</div>
          <dl class="grid grid-cols-[108px_minmax(0,1fr)] gap-x-3 gap-y-1.5">
            <dt class="text-[var(--app-text-muted)]">消息类型</dt>
            <dd class="break-all font-medium" data-testid="msg-info-type">{{ info.typeSummary }}</dd>

            <dt class="text-[var(--app-text-muted)]">子类型</dt>
            <dd class="break-all" data-testid="msg-info-subtype">{{ info.subType }}</dd>

            <dt class="text-[var(--app-text-muted)]">localId</dt>
            <dd class="break-all font-mono" data-testid="msg-info-local-id">{{ info.localId }}</dd>

            <dt class="text-[var(--app-text-muted)]">serverId</dt>
            <dd class="break-all font-mono" data-testid="msg-info-server-id">{{ info.serverId }}</dd>

            <dt class="text-[var(--app-text-muted)]">记录 ID</dt>
            <dd class="break-all font-mono text-[11px]">{{ info.id }}</dd>

            <dt class="text-[var(--app-text-muted)]">精确时间</dt>
            <dd class="break-all font-mono" data-testid="msg-info-timestamp">{{ info.exactTimestamp }}</dd>
          </dl>
        </section>

        <!-- 发送者与会话 -->
        <section class="rounded-lg border border-[var(--app-border-soft)] bg-[var(--app-surface-soft)] p-3">
          <div class="mb-2 text-[11px] font-semibold text-[var(--app-text-muted)]">发送者与会话</div>
          <dl class="grid grid-cols-[108px_minmax(0,1fr)] gap-x-3 gap-y-1.5">
            <dt class="text-[var(--app-text-muted)]">发送方向</dt>
            <dd>{{ info.direction }}</dd>

            <dt class="text-[var(--app-text-muted)]">发送者名称</dt>
            <dd class="break-all">{{ info.senderName }}</dd>

            <dt class="text-[var(--app-text-muted)]">发送者 wxid</dt>
            <dd class="break-all font-mono" data-testid="msg-info-sender-wxid">{{ info.senderWxid }}</dd>

            <dt class="text-[var(--app-text-muted)]">所属会话</dt>
            <dd class="break-all font-mono">{{ info.conversationUsername }}</dd>
          </dl>
        </section>

        <!-- 发送回执状态 -->
        <section
          v-if="info.receipt"
          class="rounded-lg border border-[var(--app-border-soft)] bg-[var(--app-surface-soft)] p-3"
          data-testid="msg-info-receipt"
        >
          <div class="mb-2 text-[11px] font-semibold text-[var(--app-text-muted)]">发送回执状态</div>
          <dl class="grid grid-cols-[108px_minmax(0,1fr)] gap-x-3 gap-y-1.5">
            <dt class="text-[var(--app-text-muted)]">当前状态</dt>
            <dd class="font-medium">{{ info.receipt.label || info.receipt.stateRaw }}</dd>

            <template v-if="info.receipt.operationId">
              <dt class="text-[var(--app-text-muted)]">operationId</dt>
              <dd class="break-all font-mono">{{ info.receipt.operationId }}</dd>
            </template>

            <template v-if="info.receipt.intentId">
              <dt class="text-[var(--app-text-muted)]">intentId</dt>
              <dd class="break-all font-mono">{{ info.receipt.intentId }}</dd>
            </template>

            <template v-if="info.receipt.errorCode">
              <dt class="text-[var(--app-text-muted)]">错误码</dt>
              <dd class="break-all font-mono text-red-600">{{ info.receipt.errorCode }}</dd>
            </template>

            <template v-if="info.receipt.errorMessage">
              <dt class="text-[var(--app-text-muted)]">错误说明</dt>
              <dd class="break-words text-red-600">{{ info.receipt.errorMessage }}</dd>
            </template>
          </dl>
        </section>

        <!-- 撤回信息 -->
        <section
          v-if="info.revokeInfo"
          class="rounded-lg border border-[var(--app-border-soft)] bg-[var(--app-surface-soft)] p-3"
          data-testid="msg-info-revoke"
        >
          <div class="mb-2 text-[11px] font-semibold text-[var(--app-text-muted)]">撤回归档</div>
          <dl class="grid grid-cols-[108px_minmax(0,1fr)] gap-x-3 gap-y-1.5">
            <dt class="text-[var(--app-text-muted)]">撤回时间</dt>
            <dd class="font-mono">{{ info.revokeInfo.revokeTimeText }}</dd>
            <template v-if="info.revokeInfo.revokedServerId">
              <dt class="text-[var(--app-text-muted)]">撤回 serverId</dt>
              <dd class="font-mono">{{ info.revokeInfo.revokedServerId }}</dd>
            </template>
          </dl>
        </section>

        <!-- 媒体与本地路径 -->
        <section
          v-if="inspectableMedia || info.mediaIdentifiers.length"
          class="rounded-lg border border-[var(--app-border-soft)] bg-[var(--app-surface-soft)] p-3"
          data-testid="msg-info-media"
        >
          <div class="mb-2 text-[11px] font-semibold text-[var(--app-text-muted)]">媒体与本地路径</div>
          <dl class="grid grid-cols-[108px_minmax(0,1fr)] gap-x-3 gap-y-1.5">
            <template v-if="inspectableMedia">
              <dt class="text-[var(--app-text-muted)]">本地 / .dat 路径</dt>
              <dd class="break-all font-mono text-[11px]" data-testid="msg-info-local-path" aria-live="polite">
                <ErrorNotice v-if="pathError" :message="pathError" compact manual class="text-red-600" />
                <template v-else>{{ pathLoading ? '正在查找…' : localPath || '未找到本地文件' }}</template>
              </dd>
            </template>
            <template v-for="item in info.mediaIdentifiers" :key="item.label">
              <dt class="text-[var(--app-text-muted)]">{{ item.label }}</dt>
              <dd class="break-all font-mono text-[11px]">{{ item.value }}</dd>
            </template>
          </dl>
        </section>

        <!-- 语音信息 -->
        <section
          v-if="info.voiceInfo"
          class="rounded-lg border border-[var(--app-border-soft)] bg-[var(--app-surface-soft)] p-3"
          data-testid="msg-info-voice"
        >
          <div class="mb-2 text-[11px] font-semibold text-[var(--app-text-muted)]">语音元数据</div>
          <dl class="grid grid-cols-[108px_minmax(0,1fr)] gap-x-3 gap-y-1.5">
            <dt class="text-[var(--app-text-muted)]">语音时长</dt>
            <dd data-testid="msg-info-voice-duration">{{ info.voiceInfo.durationText }}</dd>
            <template v-if="info.voiceInfo.transcriptStatus">
              <dt class="text-[var(--app-text-muted)]">转写状态</dt>
              <dd>{{ info.voiceInfo.transcriptStatus }}</dd>
            </template>
            <template v-if="info.voiceInfo.transcriptModel">
              <dt class="text-[var(--app-text-muted)]">转写来源</dt>
              <dd>{{ info.voiceInfo.transcriptModel }}</dd>
            </template>
            <template v-if="info.voiceInfo.transcript">
              <dt class="text-[var(--app-text-muted)]">转写文本</dt>
              <dd class="whitespace-pre-wrap break-words">{{ info.voiceInfo.transcript }}</dd>
            </template>
          </dl>
        </section>

        <!-- 表情元数据 -->
        <section
          v-if="info.emojiInfo"
          class="rounded-lg border border-[var(--app-border-soft)] bg-[var(--app-surface-soft)] p-3"
          data-testid="msg-info-emoji"
        >
          <div class="mb-2 text-[11px] font-semibold text-[var(--app-text-muted)]">表情元数据</div>
          <dl class="grid grid-cols-[108px_minmax(0,1fr)] gap-x-3 gap-y-1.5">
            <dt class="text-[var(--app-text-muted)]">表情 MD5</dt>
            <dd class="break-all font-mono text-[11px]" data-testid="msg-info-emoji-md5">{{ info.emojiInfo.md5 }}</dd>
            <template v-if="info.emojiInfo.localUrl">
              <dt class="text-[var(--app-text-muted)]">本地资源 URL</dt>
              <dd class="break-all font-mono text-[11px]">{{ info.emojiInfo.localUrl }}</dd>
            </template>
            <template v-if="info.emojiInfo.remoteUrl">
              <dt class="text-[var(--app-text-muted)]">远端 URL</dt>
              <dd class="break-all font-mono text-[11px]">{{ info.emojiInfo.remoteUrl }}</dd>
            </template>
          </dl>
        </section>

        <!-- 可折叠原始 JSON -->
        <section class="rounded-lg border border-[var(--app-border-soft)] bg-[var(--app-surface-soft)] p-3">
          <div class="flex items-center justify-between gap-2">
            <button
              type="button"
              class="flex items-center gap-1.5 text-[12px] font-medium text-[var(--app-text-primary)] hover:text-[var(--app-accent)]"
              data-testid="msg-info-json-toggle"
              :aria-expanded="rawJsonOpen ? 'true' : 'false'"
              @click="rawJsonOpen = !rawJsonOpen"
            >
              <span>{{ rawJsonOpen ? '收起原始 JSON' : '展开原始 JSON' }}</span>
            </button>
            <button
              type="button"
              class="rounded border border-[var(--app-border)] bg-[var(--app-surface-bg)] px-2 py-0.5 text-[11px] text-[var(--app-text-primary)] transition hover:bg-[var(--app-neutral-btn-hover)]"
              data-testid="msg-info-copy-json"
              @click="onCopyRawJson"
            >
              {{ jsonCopied ? '已复制' : '复制 JSON' }}
            </button>
          </div>
          <ErrorNotice v-if="copyError" :message="copyError" compact manual class="mt-2 text-[11px] text-red-600" />
          <pre
            v-if="rawJsonOpen"
            data-testid="msg-info-raw-json"
            class="mt-2 max-h-[260px] overflow-auto rounded-md border border-[var(--app-border-soft)] bg-[var(--app-surface-bg)] p-2.5 font-mono text-[11px] leading-relaxed text-[var(--app-text-secondary)] whitespace-pre-wrap break-all"
          >{{ info.rawJson }}</pre>
        </section>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import ErrorNotice from '~/components/ErrorNotice.vue'
import { useAttachmentsApi } from '~/composables/useAttachmentsApi'
import { buildMessageInspectorData } from '~/utils/messageInfo'
import { isImeComposing } from '~/utils/ime'
import { hasBlockingModal, TOP_PRIORITY_MODAL_SELECTOR } from '~/utils/modal'

const props = defineProps({
  open: {
    type: Boolean,
    default: false,
  },
  message: {
    type: Object,
    default: null,
  },
  account: {
    type: String,
    default: '',
  },
  conversationUsername: {
    type: String,
    default: '',
  },
})

const emit = defineEmits(['close'])

const rawJsonOpen = ref(false)
const jsonCopied = ref(false)
const copyError = ref('')
const attachments = useAttachmentsApi()
const inspectableMedia = computed(() => ['image', 'video', 'file', 'emoji'].includes(props.message?.renderType))
const localPath = ref(null)
const pathLoading = ref(false)
const pathError = ref('')
let copiedTimer = null

const info = computed(() => buildMessageInspectorData(props.message, {
  account: props.account,
  conversationUsername: props.conversationUsername,
}))

watch(
  [() => props.open, () => props.account, () => props.conversationUsername, () => props.message?.id,
    () => props.message?.serverIdStr, () => props.message?.createTime, () => props.message?.renderType],
  async ([open, account, username, anchor, serverId, createTime, renderType], _, onCleanup) => {
    rawJsonOpen.value = false
    jsonCopied.value = false
    copyError.value = ''
    localPath.value = null
    pathError.value = ''
    pathLoading.value = false
    if (!open || !inspectableMedia.value) return
    if (!account || !username || !anchor || props.message._optimistic) {
      pathError.value = '缺少原消息标识，无法查找本地文件'
      return
    }
    const controller = new AbortController()
    onCleanup(() => controller.abort())
    pathLoading.value = true
    try {
      const data = await attachments.localPath(account, { username, anchor }, controller.signal)
      if (controller.signal.aborted) return
      if (data?.account !== account || data.username !== username || data.anchor !== anchor ||
          data.renderType !== renderType || data.createTime !== createTime || data.serverIdStr !== (serverId === '0' ? '' : serverId)) {
        throw new Error('本地媒体与当前消息不匹配')
      }
      if (data.localMediaPath !== null && (typeof data.localMediaPath !== 'string' || !data.localMediaPath.trim())) {
        throw new Error('本地媒体路径响应无效')
      }
      localPath.value = data.localMediaPath
    } catch (error) {
      if (!controller.signal.aborted) {
        const detail = error?.data?.detail
        pathError.value = typeof detail === 'string' ? detail : error?.message || '读取本地媒体路径失败'
      }
    } finally {
      if (!controller.signal.aborted) pathLoading.value = false
    }
  },
  { immediate: true }
)

const onCopyRawJson = async () => {
  copyError.value = ''
  jsonCopied.value = false
  try {
    if (typeof navigator === 'undefined' || typeof navigator.clipboard?.writeText !== 'function') {
      throw new Error('当前环境不支持剪贴板写入')
    }
    await navigator.clipboard.writeText(info.value.rawJson)
    jsonCopied.value = true
    if (copiedTimer) clearTimeout(copiedTimer)
    copiedTimer = setTimeout(() => {
      jsonCopied.value = false
      copiedTimer = null
    }, 1600)
  } catch (error) {
    copyError.value = `复制失败：${error?.message || error}`
  }
}

const onKeydown = (event) => {
  if (!props.open || !props.message || event?.key !== 'Escape' || event.defaultPrevented || isImeComposing(event)) return
  if (hasBlockingModal(TOP_PRIORITY_MODAL_SELECTOR)) return
  event.preventDefault()
  event.stopPropagation()
  emit('close')
}

onMounted(() => {
  if (typeof document !== 'undefined') {
    document.addEventListener('keydown', onKeydown)
  }
})

onBeforeUnmount(() => {
  if (typeof document !== 'undefined') {
    document.removeEventListener('keydown', onKeydown)
  }
  if (copiedTimer) {
    clearTimeout(copiedTimer)
    copiedTimer = null
  }
})
</script>
