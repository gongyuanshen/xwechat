<template>
  <div
    class="media-preview-page h-screen w-full flex flex-col overflow-hidden bg-[#141414] text-white select-none"
    @wheel="onStageWheel"
  >
    <header class="media-preview-header flex flex-wrap items-center justify-between gap-2 border-b border-white/10 bg-black/75 px-3 py-2 flex-shrink-0">
      <div class="flex min-w-0 items-center gap-2">
        <span
          data-testid="media-preview-title"
          class="truncate text-[13px] font-medium text-white/90"
        >
          {{ clearedMessage ? '独立媒体预览窗口' : (conversationName || username || '媒体预览') }}
        </span>
        <span
          v-if="!clearedMessage && counterText"
          data-testid="media-preview-counter"
          class="rounded-full bg-white/10 px-2 py-0.5 text-[11px] tabular-nums text-white/80 flex-shrink-0"
        >
          {{ counterText }}
        </span>
        <span
          v-if="!clearedMessage && qualityBadgeText"
          data-testid="media-preview-quality-badge"
          class="rounded-full bg-[#07c160]/25 px-2 py-0.5 text-[11px] font-medium text-[#7bf0b2] flex-shrink-0"
        >
          {{ qualityBadgeText }}
        </span>
      </div>

      <div v-if="!clearedMessage && !errorMessage && currentItem" class="flex flex-wrap items-center gap-1">
        <template v-if="isImageLike">
          <button
            type="button"
            data-testid="media-preview-zoom-out"
            class="rounded-full px-2.5 py-1 text-[12px] text-white/90 transition hover:bg-white/15 disabled:opacity-40"
            :disabled="scale <= MIN_SCALE + 0.001"
            title="缩小（或向下滚轮）"
            @click="zoomOut"
          >
            -
          </button>
          <button
            type="button"
            data-testid="media-preview-zoom-reset"
            class="min-w-[52px] rounded-full px-2 py-1 text-[11px] tabular-nums text-white/90 transition hover:bg-white/15"
            title="重置缩放与旋转（或双击图片）"
            @click="resetTransform"
          >
            {{ scalePercentText }}
          </button>
          <button
            type="button"
            data-testid="media-preview-zoom-in"
            class="rounded-full px-2.5 py-1 text-[12px] text-white/90 transition hover:bg-white/15 disabled:opacity-40"
            :disabled="scale >= MAX_SCALE - 0.001"
            title="放大（或向上滚轮）"
            @click="zoomIn"
          >
            +
          </button>
          <div class="mx-1 h-4 w-px bg-white/15" />
          <button
            type="button"
            data-testid="media-preview-rotate-left"
            class="rounded-full px-2 py-1 text-[11px] text-white/90 transition hover:bg-white/15"
            title="逆时针旋转 90°"
            @click="rotateLeft"
          >
            左旋
          </button>
          <button
            type="button"
            data-testid="media-preview-rotate-right"
            class="rounded-full px-2 py-1 text-[11px] text-white/90 transition hover:bg-white/15"
            title="顺时针旋转 90°"
            @click="rotateRight"
          >
            右旋
          </button>
          <div class="mx-1 h-4 w-px bg-white/15" />
          <button
            type="button"
            data-testid="media-preview-copy-image"
            class="rounded-full px-2.5 py-1 text-[12px] text-white/90 transition hover:bg-white/15 disabled:opacity-40"
            :disabled="actionBusy || !activeDisplayUrl || imageLoading || !!imageError"
            title="复制当前图片到剪贴板"
            @click="onCopyImageClick"
          >
            复制图片
          </button>
        </template>

        <button
          type="button"
          data-testid="media-preview-save"
          class="rounded-full px-2.5 py-1 text-[12px] text-white/90 transition hover:bg-white/15 disabled:opacity-40"
          :disabled="saveDisabled"
          title="将当前媒体另存到本地"
          @click="onSaveMediaClick"
        >
          {{ saveButtonLabel }}
        </button>

        <div class="mx-1 h-4 w-px bg-white/15" />
        <button
          type="button"
          data-testid="media-preview-locate-message"
          class="rounded-full bg-[#07c160]/85 px-2.5 py-1 text-[12px] font-medium text-white transition hover:bg-[#07c160] disabled:cursor-not-allowed disabled:opacity-40"
          :disabled="locateBusy || !currentItem.messageId"
          :title="currentItem.messageId ? '在主窗口定位并高亮原消息气泡' : '当前媒体缺少原消息定位锚点'"
          @click="onLocateOriginalMessageClick"
        >
          {{ locateBusy ? '定位中...' : '定位原消息' }}
        </button>
      </div>
    </header>

    <main class="relative flex-1 min-h-0 flex items-center justify-center overflow-hidden">
      <div v-if="loading" role="status" data-testid="media-preview-loading" class="text-sm text-white/75 p-6">
        正在加载独立媒体预览...
      </div>

      <div
        v-else-if="clearedMessage"
        role="status"
        data-testid="media-preview-cleared"
        class="text-sm text-white/70 p-6 text-center max-w-md"
      >
        {{ clearedMessage }}
      </div>

      <div
        v-else-if="errorMessage"
        role="alert"
        data-testid="media-preview-error"
        class="text-sm text-red-300 p-6 text-center max-w-md"
      >
        {{ errorMessage }}
      </div>

      <template v-else-if="currentItem">
        <template v-if="isImageLike">
          <div
            v-if="imageLoading"
            role="status"
            data-testid="media-preview-image-loading"
            class="text-sm text-white/80"
          >
            正在读取图片…
          </div>
          <div
            v-else-if="imageError"
            role="alert"
            data-testid="media-preview-image-error"
            class="text-sm text-red-300 px-6 text-center max-w-md"
          >
            {{ imageError }}
          </div>
          <img
            v-else-if="activeDisplayUrl"
            data-testid="media-preview-image"
            :src="activeDisplayUrl"
            alt="独立窗口媒体预览"
            class="max-w-[92vw] max-h-[84vh] object-contain transition-transform duration-100 ease-out"
            :style="imageTransformStyle"
            draggable="false"
            @dblclick.stop="resetTransform"
          />
        </template>

        <template v-else-if="currentItem.kind === 'video'">
          <div class="flex max-w-[92vw] max-h-[84vh] flex-col items-center justify-center">
            <video
              ref="videoElementRef"
              data-testid="media-preview-video"
              :key="currentItem.url"
              :src="currentItem.url"
              :poster="currentItem.posterUrl || undefined"
              class="max-w-[92vw] max-h-[78vh] object-contain rounded bg-black"
              controls
              playsinline
              @error="onVideoError"
              @loadeddata="videoError = ''"
            />
            <div
              v-if="videoError"
              role="alert"
              data-testid="media-preview-video-error"
              class="mt-2 text-xs text-red-300 text-center"
            >
              {{ videoError }}
            </div>
          </div>
        </template>

        <button
          v-if="canSwitch"
          type="button"
          data-testid="media-preview-prev"
          class="absolute left-4 top-1/2 flex h-11 w-11 -translate-y-1/2 items-center justify-center rounded-full bg-black/45 text-white/85 shadow-lg transition hover:bg-black/70 hover:text-white"
          title="上一张（←）"
          @click="showPrev"
        >
          <svg class="h-6 w-6" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 19l-7-7 7-7" />
          </svg>
        </button>

        <button
          v-if="canSwitch"
          type="button"
          data-testid="media-preview-next"
          class="absolute right-4 top-1/2 flex h-11 w-11 -translate-y-1/2 items-center justify-center rounded-full bg-black/45 text-white/85 shadow-lg transition hover:bg-black/70 hover:text-white"
          title="下一张（→）"
          @click="showNext"
        >
          <svg class="h-6 w-6" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 5l7 7-7 7" />
          </svg>
        </button>
      </template>

      <div
        v-if="actionNotice"
        role="status"
        aria-live="polite"
        data-testid="media-preview-notice"
        class="absolute bottom-5 left-1/2 -translate-x-1/2 rounded-full bg-black/75 px-3.5 py-1.5 text-xs text-white shadow-lg"
      >
        {{ actionNotice }}
      </div>
      <div
        v-else-if="actionError"
        role="alert"
        data-testid="media-preview-action-error"
        class="absolute bottom-5 left-1/2 -translate-x-1/2 rounded-full bg-red-900/90 px-3.5 py-1.5 text-xs text-red-100 shadow-lg max-w-[90vw] truncate"
      >
        {{ actionError }}
      </div>
    </main>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import {
  formatPreviewImageSaveLabel,
  loadVerifiedChatImageAsset,
  resolveScopedLocalMediaApiUrl
} from '~/composables/chat/useChatMessages'
import {
  copyImageFromSource,
  inferExtensionFromUrl,
  saveMediaFromSource
} from '~/utils/chatMediaActions'
import { PRIVACY_MODE_KEY, readPrivacyMode } from '~/lib/privacy-mode'

const MIN_SCALE = 0.2
const MAX_SCALE = 8
const WHEEL_STEP = 1.12
const IMAGE_MIME_EXTENSION_MAP = Object.freeze({
  'image/jpeg': 'jpg',
  'image/jpg': 'jpg',
  'image/png': 'png',
  'image/gif': 'gif',
  'image/webp': 'webp',
  'image/bmp': 'bmp',
  'image/x-ms-bmp': 'bmp',
  'image/avif': 'avif',
  'image/svg+xml': 'svg',
  'image/x-icon': 'ico',
  'image/vnd.microsoft.icon': 'ico'
})

const extensionFromImageMime = (mime, fallbackExt = 'png') => {
  const normalized = String(mime || '').split(';')[0].trim().toLowerCase()
  return IMAGE_MIME_EXTENSION_MAP[normalized] || fallbackExt
}

const loading = ref(true)
const errorMessage = ref('')
const clearedMessage = ref('')
const account = ref('')
const username = ref('')
const conversationName = ref('')
const items = ref([])
const currentIndex = ref(-1)
const scale = ref(1)
const rotation = ref(0)

const imageLoading = ref(false)
const imageError = ref('')
const activeDisplayUrl = ref('')
const previewImageAsset = shallowRef(null)
const videoError = ref('')
const videoElementRef = ref(null)

const actionBusy = ref(false)
const locateBusy = ref(false)
const actionNotice = ref('')
const actionError = ref('')

let loadEpoch = 0
let activeRequest = null
let noticeTimer = null
const cleanupFns = []

const currentItem = computed(() => {
  const list = items.value
  const idx = currentIndex.value
  if (!Array.isArray(list) || idx < 0 || idx >= list.length) return null
  return list[idx] || null
})

const isImageLike = computed(() => {
  const kind = currentItem.value?.kind
  return kind === 'image' || kind === 'emoji'
})

const canSwitch = computed(() => items.value.length > 1)
const counterText = computed(() => (
  items.value.length > 0 && currentIndex.value >= 0
    ? `${currentIndex.value + 1} / ${items.value.length}`
    : ''
))

const qualityBadgeText = computed(() => {
  if (!currentItem.value) return ''
  if (currentItem.value.kind === 'video') return '视频'
  if (currentItem.value.kind === 'emoji') return '表情'
  return String(previewImageAsset.value?.label || '').trim()
})

const saveButtonLabel = computed(() => {
  if (!currentItem.value) return '另存为'
  if (currentItem.value.kind === 'video') return '保存视频'
  if (currentItem.value.kind === 'emoji') return '保存表情'
  return formatPreviewImageSaveLabel(previewImageAsset.value?.label)
})

const saveDisabled = computed(() => {
  if (actionBusy.value || !currentItem.value) return true
  if (isImageLike.value) return imageLoading.value || !!imageError.value || !activeDisplayUrl.value
  return !currentItem.value.url
})

const scalePercentText = computed(() => `${Math.round(scale.value * 100)}%`)
const imageTransformStyle = computed(() => ({
  transform: `rotate(${rotation.value}deg) scale(${scale.value})`,
  transformOrigin: 'center center'
}))

const clearNoticeTimer = () => {
  if (noticeTimer) {
    clearTimeout(noticeTimer)
    noticeTimer = null
  }
}

const showNotice = (text) => {
  actionError.value = ''
  actionNotice.value = String(text || '').trim()
  clearNoticeTimer()
  if (actionNotice.value) {
    noticeTimer = setTimeout(() => {
      actionNotice.value = ''
      noticeTimer = null
    }, 2600)
  }
}

const showActionError = (text) => {
  clearNoticeTimer()
  actionNotice.value = ''
  actionError.value = String(text || '').trim()
}

const resetTransform = () => {
  scale.value = 1
  rotation.value = 0
}

const setScale = (next) => {
  const numeric = Number(next)
  const clamped = Number.isFinite(numeric)
    ? Math.min(MAX_SCALE, Math.max(MIN_SCALE, numeric))
    : 1
  scale.value = Number(clamped.toFixed(3))
}

const zoomIn = () => setScale(scale.value * WHEEL_STEP)
const zoomOut = () => setScale(scale.value / WHEEL_STEP)
const rotateLeft = () => { rotation.value = (rotation.value - 90) % 360 }
const rotateRight = () => { rotation.value = (rotation.value + 90) % 360 }

const onStageWheel = (event) => {
  if (!isImageLike.value || clearedMessage.value || errorMessage.value || !activeDisplayUrl.value) return
  const deltaY = Number(event?.deltaY || 0)
  if (!deltaY) return
  event.preventDefault()
  const direction = deltaY < 0 ? 1 : -1
  const steps = Math.min(4, Math.max(1, Math.abs(deltaY) / 120))
  setScale(scale.value * Math.pow(WHEEL_STEP, direction * steps))
}

const releaseActiveImage = () => {
  if (activeRequest) {
    activeRequest.abort()
    activeRequest = null
  }
  if (previewImageAsset.value?.url) {
    URL.revokeObjectURL(previewImageAsset.value.url)
  }
  previewImageAsset.value = null
  activeDisplayUrl.value = ''
  imageLoading.value = false
  imageError.value = ''
  videoError.value = ''
}

const clearAllContent = (reason = '独立媒体预览窗口内容已清空。') => {
  loadEpoch += 1
  releaseActiveImage()
  if (videoElementRef.value && typeof videoElementRef.value.pause === 'function') {
    videoElementRef.value.pause()
  }
  clearNoticeTimer()
  loading.value = false
  account.value = ''
  username.value = ''
  conversationName.value = ''
  items.value = []
  currentIndex.value = -1
  resetTransform()
  actionNotice.value = ''
  actionError.value = ''
  errorMessage.value = ''
  clearedMessage.value = String(reason || '独立媒体预览窗口内容已清空。')
}

const selectItem = async (nextIndex) => {
  releaseActiveImage()
  resetTransform()
  actionError.value = ''

  const list = items.value
  if (!Array.isArray(list) || nextIndex < 0 || nextIndex >= list.length) {
    currentIndex.value = -1
    return
  }

  currentIndex.value = nextIndex
  const item = list[nextIndex]
  const scopedUrl = resolveScopedLocalMediaApiUrl(item.url, {
    account: account.value,
    username: username.value,
    apiBase: '/api',
    allowVideoPreview: item.kind === 'video'
  })
  if (!scopedUrl) {
    imageError.value = '媒体地址不是当前会话的本机 /api/ 媒体接口，已拒绝加载。'
    videoError.value = imageError.value
    return
  }

  if (item.kind === 'video') {
    videoError.value = ''
    return
  }

  if (item.kind === 'emoji') {
    activeDisplayUrl.value = scopedUrl
    return
  }

  const epoch = loadEpoch
  const controller = new AbortController()
  activeRequest = controller
  imageLoading.value = true
  try {
    const loaded = await loadVerifiedChatImageAsset({
      item: { ...item, url: scopedUrl },
      account: account.value,
      username: username.value,
      apiBase: '/api',
      signal: controller.signal
    })
    if (controller.signal.aborted || epoch !== loadEpoch || currentIndex.value !== nextIndex) {
      if (loaded?.asset?.url) URL.revokeObjectURL(loaded.asset.url)
      return
    }
    if (!loaded.isLocalImage || !loaded.asset) {
      throw new Error('图片地址不是受信任的本机图片接口')
    }
    previewImageAsset.value = loaded.asset
    activeDisplayUrl.value = loaded.asset.url
  } catch (error) {
    if (!controller.signal.aborted && epoch === loadEpoch && currentIndex.value === nextIndex) {
      imageError.value = error?.message || '读取图片失败'
    }
  } finally {
    if (activeRequest === controller) activeRequest = null
    if (!controller.signal.aborted && epoch === loadEpoch) {
      imageLoading.value = false
    }
  }
}

const showPrev = () => {
  if (!canSwitch.value) return
  const next = (currentIndex.value - 1 + items.value.length) % items.value.length
  void selectItem(next)
}

const showNext = () => {
  if (!canSwitch.value) return
  const next = (currentIndex.value + 1) % items.value.length
  void selectItem(next)
}

const applyContext = async (context) => {
  const epoch = ++loadEpoch
  releaseActiveImage()
  clearedMessage.value = ''
  errorMessage.value = ''
  actionNotice.value = ''
  actionError.value = ''

  if (!context || typeof context !== 'object' || !Array.isArray(context.items) || !context.items.length) {
    loading.value = false
    errorMessage.value = '未能读取有效的媒体预览内容。'
    return
  }
  if (context.privacyMode || readPrivacyMode(false)) {
    clearAllContent('隐私模式已开启，已清空媒体预览内容。')
    return
  }

  const nextAccount = String(context.account || '').trim()
  const nextUsername = String(context.username || '').trim()
  if (!nextAccount || !nextUsername) {
    loading.value = false
    errorMessage.value = '媒体预览缺少有效的账号或会话标识。'
    return
  }

  const normalizedItems = []
  for (const raw of context.items) {
    const kind = String(raw?.kind || '').trim().toLowerCase()
    const scopedUrl = resolveScopedLocalMediaApiUrl(raw?.url, {
      account: nextAccount,
      username: nextUsername,
      apiBase: '/api',
      allowVideoPreview: kind === 'video'
    })
    if (!scopedUrl) {
      loading.value = false
      errorMessage.value = '检测到非本机或跨会话的媒体地址，已拒绝加载。'
      return
    }
    const rawPoster = String(raw?.posterUrl || '').trim()
    const scopedPoster = kind === 'video' && rawPoster
      ? resolveScopedLocalMediaApiUrl(rawPoster, { account: nextAccount, username: nextUsername, apiBase: '/api' })
      : ''
    if (kind === 'video' && rawPoster && !scopedPoster) {
      loading.value = false
      errorMessage.value = '检测到非本机或跨会话的视频封面地址，已拒绝加载。'
      return
    }
    normalizedItems.push({
      id: String(raw?.id || scopedUrl),
      kind,
      url: scopedUrl,
      posterUrl: scopedPoster,
      messageId: String(raw?.messageId || '').trim(),
      label: String(raw?.label || '').trim(),
      defaultFileName: String(raw?.defaultFileName || '').trim(),
      createTime: Number(raw?.createTime || 0)
    })
  }

  const idx = Number.isInteger(context.currentIndex)
    ? Math.min(Math.max(0, context.currentIndex), normalizedItems.length - 1)
    : 0

  if (epoch !== loadEpoch) return
  account.value = nextAccount
  username.value = nextUsername
  conversationName.value = String(context.conversationName || nextUsername).trim()
  items.value = normalizedItems
  loading.value = false
  await selectItem(idx)
}

const onCopyImageClick = async () => {
  if (actionBusy.value || !currentItem.value || !isImageLike.value) return
  const displayUrl = activeDisplayUrl.value
  if (!displayUrl) return
  const preview = currentItem.value.kind === 'image' ? previewImageAsset.value : null
  if (preview && (preview.id !== currentItem.value.id || preview.url !== displayUrl || preview.signal.aborted)) {
    return
  }
  actionBusy.value = true
  actionError.value = ''
  try {
    await copyImageFromSource(displayUrl, preview ? { preview } : undefined)
    if (preview?.signal.aborted) return
    showNotice('图片已复制到剪贴板')
  } catch (error) {
    if (!preview?.signal.aborted) {
      showActionError(`复制图片失败：${error?.message || error}`)
    }
  } finally {
    actionBusy.value = false
  }
}

const onSaveMediaClick = async () => {
  if (actionBusy.value || !currentItem.value) return
  const item = currentItem.value
  const kind = item.kind
  const preview = kind === 'image' ? previewImageAsset.value : null
  const sourceUrl = kind === 'image' ? activeDisplayUrl.value : item.url
  if (!sourceUrl) return
  if (preview && (preview.id !== item.id || preview.url !== sourceUrl || preview.signal.aborted)) {
    return
  }
  const fallbackExt = kind === 'video' ? 'mp4' : kind === 'emoji' ? 'gif' : 'png'
  const ext = preview
    ? extensionFromImageMime(preview.blob?.type, fallbackExt)
    : inferExtensionFromUrl(sourceUrl, fallbackExt)
  const defaultFileName = item.defaultFileName || `wechat_${kind}.${ext}`

  actionBusy.value = true
  actionError.value = ''
  try {
    const result = await saveMediaFromSource({
      sourceUrl,
      preview: preview || undefined,
      kind,
      defaultFileName
    })
    if (result?.canceled || preview?.signal.aborted) return
    showNotice(result?.path ? `已保存至：${result.path}` : '已保存媒体文件')
  } catch (error) {
    if (!preview?.signal.aborted) {
      showActionError(`另存为失败：${error?.message || error}`)
    }
  } finally {
    actionBusy.value = false
  }
}

const onLocateOriginalMessageClick = async () => {
  if (locateBusy.value || !currentItem.value?.messageId) return
  const api = typeof window !== 'undefined' ? window.wechatDesktop : null
  if (typeof api?.locateMediaPreviewMessage !== 'function') {
    showActionError('当前桌面环境不支持定位原消息')
    return
  }
  const epoch = loadEpoch
  locateBusy.value = true
  actionError.value = ''
  try {
    await api.locateMediaPreviewMessage({
      account: account.value,
      username: username.value,
      messageId: currentItem.value.messageId
    })
    if (epoch !== loadEpoch) return
    showNotice('已在主窗口定位原消息')
  } catch (error) {
    if (epoch === loadEpoch) {
      showActionError(`定位原消息失败：${error?.message || error}`)
    }
  } finally {
    locateBusy.value = false
  }
}

const onVideoError = () => {
  videoError.value = '视频加载失败，可能是本机视频文件缺失或当前环境不支持该编码。'
}

const onKeyDown = (event) => {
  if (clearedMessage.value || errorMessage.value || !currentItem.value) return
  if (event.key === 'ArrowLeft') {
    if (canSwitch.value) {
      event.preventDefault()
      showPrev()
    }
  } else if (event.key === 'ArrowRight') {
    if (canSwitch.value) {
      event.preventDefault()
      showNext()
    }
  } else if (isImageLike.value && (event.key === '+' || event.key === '=')) {
    event.preventDefault()
    zoomIn()
  } else if (isImageLike.value && event.key === '-') {
    event.preventDefault()
    zoomOut()
  } else if (isImageLike.value && event.key === '0') {
    event.preventDefault()
    resetTransform()
  } else if (isImageLike.value && event.key.toLowerCase() === 'r') {
    event.preventDefault()
    if (event.shiftKey) rotateLeft()
    else rotateRight()
  }
}

const onStorageEvent = (event) => {
  if (event?.key === PRIVACY_MODE_KEY && readPrivacyMode(false)) {
    clearAllContent('隐私模式已开启，已清空媒体预览内容。')
  }
}

onMounted(async () => {
  const api = typeof window !== 'undefined' ? window.wechatDesktop : null
  if (!api || api.isMediaPreviewWindow !== true || typeof api.getMediaPreviewContext !== 'function') {
    loading.value = false
    errorMessage.value = '此页面仅用于桌面端独立媒体预览窗口，请在聊天图片或视频预览中点击「独立窗口打开」。'
    return
  }

  const removeLock = api.onAppLockChanged?.((locked) => {
    if (locked) clearAllContent('应用已锁定，已清空媒体预览内容。')
  })
  if (typeof removeLock === 'function') cleanupFns.push(removeLock)

  const removeBackend = api.onBackendChanging?.((changing) => {
    if (changing) clearAllContent('后端正在切换，已清空媒体预览内容。')
  })
  if (typeof removeBackend === 'function') cleanupFns.push(removeBackend)

  const removeClear = api.onMediaPreviewClear?.((payload) => {
    const reason = String(payload?.reason || '').trim()
    if (reason === 'privacy-changed') {
      clearAllContent('隐私模式状态已变更，已清空媒体预览内容。')
    } else if (reason === 'account-changed') {
      clearAllContent('主窗口账号已切换，已清空媒体预览内容。')
    } else if (reason === 'lock') {
      clearAllContent('应用已锁定，已清空媒体预览内容。')
    } else {
      clearAllContent('媒体预览上下文已失效，已清空内容。')
    }
  })
  if (typeof removeClear === 'function') cleanupFns.push(removeClear)

  const removeContext = api.onMediaPreviewContext?.((nextContext) => {
    void applyContext(nextContext)
  })
  if (typeof removeContext === 'function') cleanupFns.push(removeContext)

  if (typeof window !== 'undefined') {
    window.addEventListener('keydown', onKeyDown)
    window.addEventListener('storage', onStorageEvent)
    cleanupFns.push(() => window.removeEventListener('keydown', onKeyDown))
    cleanupFns.push(() => window.removeEventListener('storage', onStorageEvent))
  }

  const epoch = ++loadEpoch
  try {
    const context = await api.getMediaPreviewContext()
    if (epoch !== loadEpoch) return
    await applyContext(context)
  } catch (error) {
    if (epoch !== loadEpoch) return
    loading.value = false
    errorMessage.value = `加载独立媒体预览窗口失败：${error?.message || error}`
  }
})

onBeforeUnmount(() => {
  clearAllContent('窗口已关闭。')
  while (cleanupFns.length) {
    const fn = cleanupFns.pop()
    try {
      fn?.()
    } catch (error) {
      console.error('清理独立媒体预览窗口监听器失败:', error)
    }
  }
})
</script>
