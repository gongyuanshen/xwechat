import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent, h, nextTick, ref } from 'vue'
import { afterEach, expect, it, vi } from 'vitest'
import ChatOverlays from '~/components/chat/ChatOverlays.vue'
import { useChatEditing } from '~/composables/chat/useChatEditing'
import { useChatHistoryWindows } from '~/composables/chat/useChatHistoryWindows'
import { useChatMessages } from '~/composables/chat/useChatMessages'
import {
  MAX_IPC_PREVIEW_BYTES,
  copyImageFromSource,
  resolveMessageSaveTarget,
  saveMediaFromSource,
  verifiedDownloadBlob,
} from '~/utils/chatMediaActions'

let wrapper
const previousClient = process.client
afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  delete window.wechatDesktop
  process.client = previousClient
})

function setup() {
  process.client = true
  const saveMediaAs = vi.fn(async () => ({ ok: false, canceled: true }))
  window.wechatDesktop = { saveMediaAs }
  let state
  wrapper = mount(defineComponent({
    setup() {
      const props = {
        api: {}, suspended: ref(false), apiBase: '/api', selectedAccount: ref('account-a'), selectedContact: ref({ username: 'friend' }),
        privacyMode: ref(false), searchContext: ref({ active: false })
      }
      const messages = useChatMessages(props)
      state = {
        ...props, ...messages, ...useChatEditing(props),
        ...useChatHistoryWindows({ ...props, openImagePreview: messages.openImagePreview }),
        timeSidebarOpen: false, messageSearchOpen: false, exportModalOpen: false, chatHistoryModalVisible: false
      }
      return () => h(ChatOverlays, { state })
    }
  }), { global: { stubs: { ChatHistoryFloatingWindows: true }, config: { warnHandler: () => {} } } })
  return { state, saveMediaAs }
}

const videoUrl = '/api/chat/media/video?md5=abc'
const videoThumbUrl = '/api/chat/media/video_thumb?md5=def'

it('never returns a cover as a video or a video as a cover', () => {
  expect(resolveMessageSaveTarget({ renderType: 'video', videoThumbUrl })).toBeNull()
  expect(resolveMessageSaveTarget({ renderType: 'video', videoUrl }, { kind: 'video_thumb' })).toBeNull()
})

it('saves video and cover separately even when only the cover has a folder locator', async () => {
  const { state, saveMediaAs } = setup()
  const message = { renderType: 'video', videoUrl, videoThumbUrl, videoThumbMd5: 'def', serverIdStr: '123' }
  const open = async () => {
    state.openMediaContextMenu(new MouseEvent('contextmenu'), message, 'video')
    await nextTick()
    expect(state.contextMenu.value.kind).toBe('video_thumb')
  }
  await open()
  const video = wrapper.get('[data-testid="ctx-save-media"]')
  expect(video.text()).toContain('视频')
  expect(wrapper.get('[data-testid="ctx-save-video-cover"]').text()).toContain('封面')
  await video.trigger('click')
  await flushPromises()
  expect(saveMediaAs).toHaveBeenLastCalledWith({ kind: 'video', sourceUrl: videoUrl, defaultFileName: 'wechat_video_123.mp4' })
  delete message.videoUrl
  await open()
  expect(wrapper.find('[data-testid="ctx-save-media"]').exists()).toBe(false)
  await wrapper.get('[data-testid="ctx-save-video-cover"]').trigger('click')
  await flushPromises()
  expect(saveMediaAs).toHaveBeenLastCalledWith({ kind: 'image', sourceUrl: videoThumbUrl, defaultFileName: 'wechat_video_thumb_123.jpg' })
})

it('keeps emoji context actions on the displayed source', async () => {
  const { state, saveMediaAs } = setup()
  const copyImageToClipboard = vi.fn(async () => ({ ok: true }))
  window.wechatDesktop.copyImageToClipboard = copyImageToClipboard
  const emojiUrl = '/api/chat/media/emoji?md5=abc'
  const message = { renderType: 'emoji', emojiUrl, emojiMd5: 'abc', emojiRemoteUrl: 'https://example.invalid/emoji.gif' }
  for (const action of ['copy-image', 'save-media']) {
    state.openMediaContextMenu(new MouseEvent('contextmenu'), message, 'emoji')
    await nextTick()
    await wrapper.get(`[data-testid="ctx-${action}"]`).trigger('click')
    await flushPromises()
  }
  expect(copyImageToClipboard).toHaveBeenCalledWith({ sourceUrl: emojiUrl })
  expect(saveMediaAs).toHaveBeenCalledWith({ sourceUrl: emojiUrl, kind: 'emoji', defaultFileName: 'wechat_emoji_abc.gif' })
})

it('saves the current gallery item as an emoji, a photo or a forwarded emoji', async () => {
  const { state, saveMediaAs } = setup()
  const emojiUrl = '/api/chat/media/emoji?md5=abc'
  const imageUrl = '/photo.jpg'
  state.allMessages.value.friend = [{ renderType: 'emoji', emojiUrl }, { renderType: 'image', imageUrl }]
  const save = async (sourceUrl, kind, defaultFileName) => {
    await nextTick()
    await wrapper.get('[data-testid="lightbox-save-image"]').trigger('click')
    await flushPromises()
    expect(saveMediaAs).toHaveBeenLastCalledWith({ sourceUrl, kind, defaultFileName })
  }
  state.openImagePreview(emojiUrl)
  await save(emojiUrl, 'emoji', 'wechat_emoji.gif')
  state.showNextPreviewImage()
  await save(imageUrl, 'image', 'wechat_image.jpg')
  state.openChatHistoryQuote({ quote: { kind: 'emoji', url: '/forwarded.webp' } })
  await save('/forwarded.webp', 'emoji', 'wechat_emoji.webp')
})


it('uses only the bytes checked across chunk boundaries for browser downloads', async () => {
  const { createHash } = await import('node:crypto')
  const bytes = Buffer.alloc(1024 * 1024 + 3, 229)
  const digest = createHash('md5').update(bytes).digest('hex')
  const proof = { size: bytes.length, digest }
  const signal = new AbortController().signal
  const original = new File([bytes], '合同.pdf')
  const download = await verifiedDownloadBlob(original, proof, signal)
  expect(Buffer.compare(Buffer.from(await download.arrayBuffer()), bytes)).toBe(0)
  bytes[bytes.length - 1]++
  await expect(verifiedDownloadBlob(new File([bytes], '合同.pdf'), proof, signal)).rejects.toThrow('摘要')
  await expect(verifiedDownloadBlob(original, { ...proof, digest: null }, signal)).rejects.toThrow('无法核实')
  await expect(verifiedDownloadBlob(original, { ...proof, size: 1 }, signal)).rejects.toThrow('大小')
  await expect(verifiedDownloadBlob(original, proof, AbortSignal.abort())).rejects.toMatchObject({ name: 'AbortError' })
})

const pendingImages = () => {
  const requests = []
  vi.stubGlobal('fetch', vi.fn((url, { signal }) => new Promise(resolve => {
    requests.push({ url, signal, respond: (bytes, version, contentType = 'image/png') => resolve(new Response(bytes, {
      headers: { 'Content-Type': contentType, 'X-Image-Variant': version }
    })) })
  })))
  const release = vi.fn()
  const create = vi.fn(() => 'blob:picture')
  vi.stubGlobal('URL', class extends URL {
    static createObjectURL = create
    static revokeObjectURL = release
  })
  const gallery = [1, 2].map(i => ({ id: `message_0:Msg_1:${i}`, url: '/api/chat/media/image?account=account-a&username=friend&md5=shared' }))
  return { requests, release, create, gallery }
}

it('keeps late A out of the displayed and saved B even for shared URLs and releases B on lock', async () => {
  const { state, saveMediaAs } = setup()
  const { requests, release, create, gallery } = pendingImages()
  const first = state.openImagePreview(gallery[0].url, gallery)
  const second = state.showNextPreviewImage()
  expect(requests[0].signal.aborted).toBe(true)
  expect(requests[1].url.searchParams.get('anchor')).toBe(gallery[1].id)
  requests[1].respond('B', 'thumbnail')
  await second
  requests[0].respond('A', 'original')
  await first
  expect(create).toHaveBeenCalledTimes(1)
  const save = wrapper.get('[data-testid="lightbox-save-image"]')
  expect(save.text()).toBe('保存缩略图')
  await save.trigger('click')
  await flushPromises()
  const [payload] = saveMediaAs.mock.calls[0]
  expect(new TextDecoder().decode(payload.bytes)).toBe('B')
  expect(payload.imageScope).toEqual({ account: 'account-a', username: 'friend' })
  state.suspended.value = true
  expect(release).toHaveBeenCalledWith('blob:picture')
  expect(state.previewImageAsset.value).toBeNull()
  expect(state.previewImageCount.value).toBe(0)
})

it.each(['close', 'lock', 'account', 'session'])('cancels image reads on %s even if the same scope returns', async kind => {
  const { state } = setup()
  const { requests, create, gallery } = pendingImages()
  const work = state.openImagePreview(gallery[0].url, gallery)
  if (kind === 'close') state.closeImagePreview()
  else if (kind === 'lock') { state.suspended.value = true; state.suspended.value = false }
  else if (kind === 'account') { state.selectedAccount.value = 'B'; state.selectedAccount.value = 'account-a' }
  else { state.selectedContact.value = { username: 'other' }; state.selectedContact.value = { username: 'friend' } }
  expect(requests[0].signal.aborted).toBe(true)
  requests[0].respond('A', 'original')
  await work
  expect(state.previewImageUrl.value).toBeNull()
  expect(create).not.toHaveBeenCalled()
})

it('stops a pending byte conversion before IPC and reports invalid version metadata', async () => {
  const { state, saveMediaAs } = setup()
  const { requests, gallery } = pendingImages()
  const work = state.openImagePreview(gallery[0].url, gallery)
  requests[0].respond('A', 'unknown')
  await work
  const save = wrapper.get('[data-testid="lightbox-save-image"]')
  expect(save.text()).toBe('保存图片（画质未知）')
  const saving = save.trigger('click')
  state.showNextPreviewImage()
  await saving
  requests[1].respond('B', 'guess')
  await flushPromises()
  expect(saveMediaAs).not.toHaveBeenCalled()
  expect(state.previewImageError.value).toContain('版本或格式无效')
  expect(save.element.disabled).toBe(true)
})

it('verifies local file downloads via VerifyFileDialog and blocks tampered replacements', async () => {
  const { createHash } = await import('node:crypto')
  const VerifyFileDialog = (await import('~/components/chat/VerifyFileDialog.vue')).default
  const bytes = Buffer.from('verified-resource-contract-content')
  const digest = createHash('md5').update(bytes).digest('hex')
  const proof = { account: 'account-a', username: 'friend', anchor: 'message_0:Msg_1:7', name: '合同.txt', size: bytes.length, digest, local: true, version: 'v1' }
  const responses = [
    new Response(JSON.stringify(proof), { headers: { 'Content-Type': 'application/json' } }),
    new Response(bytes, { headers: { 'Content-Disposition': "attachment; filename*=UTF-8''%E5%90%88%E5%90%8C.txt" } }),
    new Response(JSON.stringify(proof), { headers: { 'Content-Type': 'application/json' } }),
    new Response(Buffer.from('tampered-resource-contract-content'), { headers: { 'Content-Disposition': "attachment; filename*=UTF-8''%E5%90%88%E5%90%8C.txt" } }),
  ]
  vi.stubGlobal('useApiBase', () => '/api')
  vi.stubGlobal('useState', () => ref(false))
  vi.stubGlobal('$fetch', vi.fn(async () => JSON.parse(await responses.shift().text())))
  vi.stubGlobal('fetch', vi.fn(async () => responses.shift()))
  vi.stubGlobal('URL', class extends URL {
    static createObjectURL = vi.fn(() => 'blob:verified')
    static revokeObjectURL = vi.fn()
  })
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  if (!HTMLDialogElement.prototype.showModal) {
    HTMLDialogElement.prototype.showModal = function () { this.setAttribute('open', '') }
  }
  wrapper = mount(VerifyFileDialog, {
    props: { account: 'account-a', source: { username: 'friend', anchor: 'message_0:Msg_1:7' } },
    global: { stubs: { Teleport: true } },
  })
  await flushPromises()
  expect(wrapper.text()).toContain('已定位本机文件')
  await wrapper.get('button.primary').trigger('click')
  await flushPromises()
  expect(click).toHaveBeenCalledTimes(1)
  expect(wrapper.emitted('saved')).toHaveLength(1)

  await wrapper.get('button.primary').trigger('click')
  await flushPromises()
  expect(click).toHaveBeenCalledTimes(1)
  expect(wrapper.get('[role="alert"]').text()).toContain('摘要与原消息不符')
})

it.each([
  ['image/svg+xml', 'wechat_image.svg'],
  ['image/svg+xml; charset=utf-8', 'wechat_image.svg'],
  ['image/x-icon', 'wechat_image.ico'],
  ['image/vnd.microsoft.icon', 'wechat_image.ico'],
  ['image/jpeg', 'wechat_image.jpg'],
  ['image/webp', 'wechat_image.webp'],
  ['image/avif', 'wechat_image.avif'],
  ['image/x-custom+weird', 'wechat_image.png'],
])('maps lightbox preview MIME %s to default filename %s via allowlist', async (mimeType, expectedFileName) => {
  const { state, saveMediaAs } = setup()
  const { requests, gallery } = pendingImages()
  const work = state.openImagePreview(gallery[0].url, gallery)
  requests[0].respond('<svg/>', 'original', mimeType)
  await work
  await nextTick()
  await wrapper.get('[data-testid="lightbox-save-image"]').trigger('click')
  await flushPromises()
  expect(saveMediaAs).toHaveBeenCalledTimes(1)
  expect(saveMediaAs.mock.calls[0][0].defaultFileName).toBe(expectedFileName)
})

it('offloads chunked browser verification to Web Worker, terminates on completion/abort, and surfaces Worker errors explicitly', async () => {
  const { createHash } = await import('node:crypto')
  const { handleVerifyWorkerMessage } = await import('~/utils/chatMediaHash.worker')
  const bytes = Buffer.alloc(1024 * 1024 + 17, 173)
  const digest = createHash('md5').update(bytes).digest('hex')
  const proof = { size: bytes.length, digest }
  const original = new File([bytes], 'large-archive.bin')

  // 1) Happy path via Web Worker executing the real worker handler across chunk boundaries
  let createdWorkers = 0
  let terminatedWorkers = 0
  class FakeWorker {
    constructor(url, opts) {
      createdWorkers++
      this.url = url
      this.opts = opts
      this.onmessage = null
      this.onerror = null
      this.onmessageerror = null
    }
    postMessage(data) {
      queueMicrotask(() => {
        void handleVerifyWorkerMessage({ data }, (reply) => {
          this.onmessage?.({ data: reply })
        })
      })
    }
    terminate() {
      terminatedWorkers++
    }
  }
  vi.stubGlobal('Worker', FakeWorker)

  const verified = await verifiedDownloadBlob(original, proof, new AbortController().signal, { chunkSize: 256 * 1024 })
  expect(createdWorkers).toBe(1)
  expect(terminatedWorkers).toBe(1)
  expect(Buffer.compare(Buffer.from(await verified.arrayBuffer()), bytes)).toBe(0)

  // 2) Digest mismatch from Worker is explicitly rejected (never swallowed)
  const tampered = Buffer.from(bytes)
  tampered[tampered.length - 1] ^= 0xff
  await expect(
    verifiedDownloadBlob(new File([tampered], 'large-archive.bin'), proof, new AbortController().signal),
  ).rejects.toThrow('摘要与原消息不符')
  expect(terminatedWorkers).toBe(2)

  // 3) AbortSignal immediately terminates an in-flight Worker
  const controller = new AbortController()
  let abortTerminated = false
  class HangingWorker {
    postMessage() {}
    terminate() { abortTerminated = true }
  }
  vi.stubGlobal('Worker', HangingWorker)
  const pending = verifiedDownloadBlob(original, proof, controller.signal)
  controller.abort()
  await expect(pending).rejects.toMatchObject({ name: 'AbortError' })
  expect(abortTerminated).toBe(true)

  // 4) Worker initialization error rejects explicitly (no silent fallback masking failure)
  vi.stubGlobal('Worker', class BrokenInitWorker {
    constructor() { throw new Error('CSP blocked module worker') }
  })
  await expect(
    verifiedDownloadBlob(original, proof, new AbortController().signal),
  ).rejects.toThrow('无法启动文件校验后台线程：CSP blocked module worker')

  // 5) Worker runtime onerror rejects explicitly and terminates Worker
  let errorTerminated = false
  class RuntimeErrorWorker {
    postMessage() {
      queueMicrotask(() => {
        this.onerror?.({ message: 'worker script crashed' })
      })
    }
    terminate() { errorTerminated = true }
  }
  vi.stubGlobal('Worker', RuntimeErrorWorker)
  await expect(
    verifiedDownloadBlob(original, proof, new AbortController().signal),
  ).rejects.toThrow('文件校验后台线程异常：worker script crashed')
  expect(errorTerminated).toBe(true)
})

it('streams >8 MB lightbox images via loopback /api/ without IPC byte cloning and preserves <=8 MB byte fallback', async () => {
  const { state, saveMediaAs } = setup()
  const copyImageToClipboard = vi.fn(async () => ({ ok: true, width: 4000, height: 3000, bytes: 12 * 1024 * 1024 }))
  saveMediaAs.mockResolvedValue({ ok: true, canceled: false, path: 'D:\\saved\\hd.png', bytes: 12 * 1024 * 1024 })
  window.wechatDesktop.copyImageToClipboard = copyImageToClipboard

  const largeArrayBufferSpy = vi.fn(async () => {
    throw new Error('large loopback preview must never call blob.arrayBuffer()')
  })
  const largeBlob = {
    size: 12 * 1024 * 1024,
    type: 'image/png',
    arrayBuffer: largeArrayBufferSpy,
  }
  const smallBlob = new Blob(['SMALL-IMG'], { type: 'image/png' })
  const gallery = [
    { id: 'message_0:Msg_1:10', url: '/api/chat/media/image?account=account-a&username=friend&md5=hd12m' },
    { id: 'message_0:Msg_1:11', url: '/api/chat/media/image?account=account-a&username=friend&md5=small' },
  ]
  const blobs = [
    { blob: largeBlob, variant: 'original' },
    { blob: smallBlob, variant: 'standard' },
  ]
  vi.stubGlobal('fetch', vi.fn(async () => {
    const next = blobs.shift()
    return {
      ok: true,
      status: 200,
      headers: new Headers({ 'Content-Type': 'image/png', 'X-Image-Variant': next.variant }),
      async blob() { return next.blob },
    }
  }))
  vi.stubGlobal('URL', class extends URL {
    static createObjectURL = vi.fn(() => 'blob:lightbox-hd')
    static revokeObjectURL = vi.fn()
  })

  await state.openImagePreview(gallery[0].url, gallery)
  await flushPromises()
  const expectedApiUrl = '/api/chat/media/image?account=account-a&username=friend&md5=hd12m&anchor=message_0%3AMsg_1%3A10'
  expect(state.previewImageAsset.value.apiUrl).toBe(expectedApiUrl)
  expect(state.previewImageAsset.value.variant).toBe('original')

  // 1) Large (>8 MB) lightbox copy sends sourceUrl + expectedImageVariant + imageScope, 0 bytes over IPC
  await wrapper.get('[data-testid="lightbox-copy-image"]').trigger('click')
  await flushPromises()
  expect(largeArrayBufferSpy).not.toHaveBeenCalled()
  expect(copyImageToClipboard).toHaveBeenCalledTimes(1)
  const copyPayload = copyImageToClipboard.mock.calls[0][0]
  expect(copyPayload).toEqual({
    sourceUrl: expectedApiUrl,
    expectedImageVariant: 'original',
    imageScope: { account: 'account-a', username: 'friend' },
  })
  expect(copyPayload).not.toHaveProperty('bytes')

  // 2) Large (>8 MB) lightbox save sends sourceUrl + expectedImageVariant + imageScope, 0 bytes over IPC
  await wrapper.get('[data-testid="lightbox-save-image"]').trigger('click')
  await flushPromises()
  expect(largeArrayBufferSpy).not.toHaveBeenCalled()
  expect(saveMediaAs).toHaveBeenCalledTimes(1)
  const savePayload = saveMediaAs.mock.calls[0][0]
  expect(savePayload).toEqual({
    sourceUrl: expectedApiUrl,
    expectedImageVariant: 'original',
    kind: 'image',
    defaultFileName: 'wechat_image.png',
    imageScope: { account: 'account-a', username: 'friend' },
  })
  expect(savePayload).not.toHaveProperty('bytes')

  // 3) Variant drift error from main process must surface explicitly and never retry with bytes
  saveMediaAs.mockRejectedValueOnce(new Error('图片版本已变化（预期 original，实际 thumbnail），请重新预览后再操作'))
  await expect(saveMediaFromSource({
    sourceUrl: 'blob:lightbox-hd',
    kind: 'image',
    defaultFileName: 'wechat_image.png',
    preview: state.previewImageAsset.value,
  })).rejects.toThrow(/图片版本已变化/)
  expect(largeArrayBufferSpy).not.toHaveBeenCalled()
  expect(saveMediaAs).toHaveBeenCalledTimes(2)

  // 4) Small (<=8 MB) lightbox copy keeps byte-exact bytes + imageScope payload
  await state.showNextPreviewImage()
  await flushPromises()
  await wrapper.get('[data-testid="lightbox-copy-image"]').trigger('click')
  await flushPromises()
  const smallCopyPayload = copyImageToClipboard.mock.calls[1][0]
  expect(new TextDecoder().decode(smallCopyPayload.bytes)).toBe('SMALL-IMG')
  expect(smallCopyPayload.imageScope).toEqual({ account: 'account-a', username: 'friend' })
  expect(smallCopyPayload).not.toHaveProperty('sourceUrl')
})

it('rejects >8 MB pure-memory blob without loopback apiUrl before calling arrayBuffer or IPC', async () => {
  const copyImageToClipboard = vi.fn(async () => ({ ok: true }))
  const saveMediaAs = vi.fn(async () => ({ ok: true, canceled: false }))
  window.wechatDesktop = { copyImageToClipboard, saveMediaAs }
  const arrayBufferSpy = vi.fn(async () => new ArrayBuffer(0))
  const hugeMemoryBlob = {
    size: MAX_IPC_PREVIEW_BYTES + 1,
    type: 'image/png',
    arrayBuffer: arrayBufferSpy,
  }
  vi.stubGlobal('fetch', vi.fn(async () => ({
    ok: true,
    status: 200,
    headers: new Headers({ 'Content-Type': 'image/png' }),
    async blob() { return hugeMemoryBlob },
  })))

  await expect(copyImageFromSource('blob:memory-only-large')).rejects.toThrow(/跨进程传输上限.*\/api\//)
  await expect(saveMediaFromSource({
    sourceUrl: 'blob:memory-only-large',
    kind: 'image',
    defaultFileName: 'memory.png',
  })).rejects.toThrow(/跨进程传输上限.*\/api\//)

  expect(arrayBufferSpy).not.toHaveBeenCalled()
  expect(copyImageToClipboard).not.toHaveBeenCalled()
  expect(saveMediaAs).not.toHaveBeenCalled()
})
