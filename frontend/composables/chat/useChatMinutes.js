import { useAiApi } from '~/composables/useAiApi'
import { approveModels, savedTargets } from '~/lib/ai-routing'
import { computed, onScopeDispose, ref, shallowRef, watch } from 'vue'
import { showErrorAlert } from '~/composables/useErrorNotice'
import { readAttachmentDownload, saveAttachmentDownload } from '~/utils/attachmentDownload'

const MINUTES_PATH = '/api/chat/minutes'
const MINUTES_ID = /^[a-f0-9]{32}$/
const LOOPBACK = new Set(['127.0.0.1', 'localhost', '[::1]'])

const localPage = () => typeof window !== 'undefined' && LOOPBACK.has(window.location.hostname)

const fetchMinutes = async (path, options) => {
  const response = await fetch(MINUTES_PATH + path, { ...options, redirect: 'error' })
  if (!response.ok) {
    const body = response.headers.get('content-type')?.includes('application/json') ? await response.json() : null
    const detail = typeof body?.detail === 'string' ? body.detail : body?.detail?.message
    const error = new Error(detail || '聊天纪要请求失败（' + response.status + '）')
    error.status = response.status
    throw error
  }
  return response
}

const validateDocument = (value) => {
  const text = (item) => typeof item === 'string'
  if (!value || ![value.title, value.scope, value.overview].every(text) || !Array.isArray(value.sections) ||
    !value.sections.every(section => text(section?.title) && Array.isArray(section.points) &&
      section.points.every(point => text(point?.text) && Array.isArray(point.sources) && point.sources.every(text)))) {
    throw new Error('纪要响应缺少有效的文档内容')
  }
  return value
}

export const showMinutesPrint = (value) => {
  const popup = window.open('', '_blank', 'popup')
  if (!popup) throw new Error('浏览器阻止了打印窗口，请允许本站打开窗口后再试。')
  try {
    popup.opener = null
    const doc = popup.document
    doc.title = value.title
    doc.documentElement.lang = 'zh-CN'
    const add = (parent, tag, text, className) => {
      const node = doc.createElement(tag)
      if (className) node.className = className
      if (text !== undefined) node.textContent = text
      parent.append(node)
      return node
    }
    const policy = doc.createElement('meta')
    policy.httpEquiv = 'Content-Security-Policy'
    policy.content = "default-src 'none'; style-src 'unsafe-inline'"
    doc.head.append(policy)
    add(doc.head, 'style', '@page{size:A4;margin:22mm}body{font:12pt/1.65 "Microsoft YaHei","PingFang SC",sans-serif;color:#1f2937}h1{font-size:20pt;margin:0 0 .25em}h2{font-size:14pt;break-after:avoid;margin:1.1em 0 .2em}p,li{overflow-wrap:anywhere;white-space:pre-wrap}li{margin:.35em 0}.scope,.sources{color:#4b5563;font-size:10pt}.sources{margin:.15em 0 .5em}')
    add(doc.body, 'h1', value.title)
    add(doc.body, 'p', value.scope, 'scope')
    add(doc.body, 'p', value.overview)
    for (const section of value.sections) {
      add(doc.body, 'h2', section.title)
      const list = add(doc.body, 'ul')
      for (const point of section.points) {
        const item = add(list, 'li', point.text)
        for (const source of point.sources) add(item, 'p', source, 'sources')
      }
    }
    popup.addEventListener('afterprint', () => popup.close(), { once: true })
    popup.focus()
    popup.print()
    return popup
  } catch (error) {
    popup.close()
    throw error
  }
}

export const useChatMinutes = ({ selectedAccount, selectedContact, privacyMode, active, isPopoutMode }) => {
  const request = shallowRef(null)
  const ai = useAiApi()
  const profiles = shallowRef([])
  const modelId = ref('')
  const format = ref('docx')
  const result = shallowRef(null)
  const busy = ref('')
  const error = ref('')
  const selectionError = ref('')
  const username = computed(() => selectedContact.value?.username || '')
  const canOpenMinutes = computed(() => localPage() && active.value && !privacyMode.value && !isPopoutMode.value &&
    Boolean(selectedAccount.value && username.value))
  const hasDesktop = () => typeof window.wechatDesktop?.openChatMinutes === 'function'
  const isCurrent = (context) => request.value === context && canOpenMinutes.value &&
    context.account === selectedAccount.value && context.username === username.value && !context.controller.signal.aborted

  const cancelDesktopPdf = async (account, id) => {
    try {
      // A false result may mean publication already won. Never delete or report a confirmed cancellation.
      await window.wechatDesktop.cancelChatMinutesPdf({ account, id })
    } catch {
      showErrorAlert('未能确认取消本地 PDF。已保存的文件不会自动删除。')
    }
  }

  let printWindow
  const close = ({ hostRevoked = false } = {}) => {
    const context = request.value
    if (context?.pdfId) {
      const id = context.pdfId
      context.pdfId = null
      // The host advances its publication epoch before notifying a lock.
      if (!hostRevoked) void cancelDesktopPdf(context.account, id)
    }
    context?.controller.abort()
    request.value = null
    profiles.value = []
    selectionError.value = ''
    result.value = null
    error.value = ''
    busy.value = ''
    printWindow?.close()
    printWindow = null
  }
  const recordError = (context, cause) => {
    if (!isCurrent(context)) return
    if (cause.status === 423) {
      close()
      return
    }
    error.value = cause instanceof Error ? cause.message : String(cause)
  }

  const open = async (search) => {
    if (!canOpenMinutes.value) return
    close()
    const context = {
      account: selectedAccount.value,
      username: username.value,
      controller: new AbortController(),
      ...(search ? { search } : {})
    }
    request.value = context
    modelId.value = ''
    format.value = 'docx'
    busy.value = 'models'
    try {
      const payload = await (await fetchMinutes('/models', { signal: context.controller.signal })).json()
      if (!Array.isArray(payload?.profiles) || !payload.profiles.every(profile =>
        typeof profile?.id === 'string' && profile.id &&
        typeof profile.name === 'string' && typeof profile.model === 'string' && Number.isInteger(profile.revision))) {
        throw new Error('纪要模型列表响应无效')
      }
      if (!isCurrent(context)) return
      profiles.value = savedTargets(payload.profiles).map(({ key, choice, profile }) => ({
        id: profile.model === choice.model_id ? profile.id : key, name: profile.name, model: choice.model_id, plan: profile.plan, choice
      }))
      if (payload.effective) {
        const match = profiles.value.find(p => p.choice.profile_id === payload.effective.profile_id &&
          p.choice.revision === payload.effective.revision && p.model === payload.effective.model_id)
        if (!match) throw new Error('纪要模型已变更，请重新选择。')
        profiles.value.unshift({ ...match, id: 'follow', name: '跟随纪要设置 · ' + match.name, choice: payload.effective })
        modelId.value = 'follow'
      } else if (payload.error) selectionError.value = payload.error
    } catch (cause) {
      recordError(context, cause)
    } finally {
      if (isCurrent(context)) busy.value = ''
    }
  }

  const generate = async () => {
    const context = request.value
    const selected = profiles.value.find(profile => profile.id === modelId.value)
    if (!context || !isCurrent(context) || busy.value || result.value || !selected || !['docx', 'pdf'].includes(format.value)) return
    const { account, username, search, controller } = context
    const selectedFormat = format.value
    error.value = ''
    busy.value = 'generate'
    try {
      if (!await approveModels(ai.request, account, 'minutes', [selected.choice],
        () => isCurrent(context) && modelId.value === selected.id)) return
      // fetch never retries this POST; a missing response is not a completed export.
      const response = await fetchMinutes('', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        signal: controller.signal,
        body: JSON.stringify({ account, username, selected_model: selected.choice, follow: selected.id === 'follow', format: selectedFormat, ...(search ? { search } : {}) })
      })
      const payload = await response.json()
      if (!isCurrent(context)) return
      if (typeof payload?.id !== 'string' || !MINUTES_ID.test(payload.id)) {
        throw new Error('后端没有返回有效的纪要文件标识')
      }
      const filename = payload.id + '.' + selectedFormat
      if (payload.filename !== filename) throw new Error('后端返回的纪要文件名与文件标识不一致')
      const saved = { id: payload.id, filename, format: selectedFormat }
      if (selectedFormat === 'pdf') {
        const document = validateDocument(payload.document)
        if (hasDesktop()) {
          if (typeof window.wechatDesktop.renderChatMinutesPdf !== 'function' ||
            typeof window.wechatDesktop.cancelChatMinutesPdf !== 'function') throw new Error('桌面 PDF 接口不可用')
          busy.value = 'save-pdf'
          context.pdfId = saved.id
          const rendered = await window.wechatDesktop.renderChatMinutesPdf({ account, id: saved.id, document })
          if (!isCurrent(context)) return
          if (rendered?.filename !== filename) throw new Error('桌面端未确认指定的 PDF 已保存')
        } else {
          saved.document = document
        }
      }
      result.value = saved
    } catch (cause) {
      recordError(context, cause)
    } finally {
      context.pdfId = null
      if (isCurrent(context)) busy.value = ''
    }
  }

  const openOutput = async () => {
    const context = request.value
    const saved = result.value
    if (!context || !isCurrent(context) || !saved || busy.value) return
    error.value = ''
    busy.value = 'open'
    try {
      if (hasDesktop()) {
        const opened = await window.wechatDesktop.openChatMinutes({ account: context.account, id: saved.id, format: saved.format })
        if (opened !== true) throw new Error('桌面端没有确认文件已打开')
      } else if (saved.document) {
        printWindow?.close()
        printWindow = showMinutesPrint(saved.document)
      } else {
        const params = new URLSearchParams({ account: context.account })
        const response = await fetchMinutes('/' + saved.id + '/download?' + params, { signal: context.controller.signal })
        const file = await readAttachmentDownload(response)
        if (isCurrent(context)) saveAttachmentDownload(file)
      }
    } catch (cause) {
      recordError(context, cause)
    } finally {
      if (isCurrent(context)) busy.value = ''
    }
  }

  const outputLabel = computed(() => {
    if (!result.value) return ''
    if (hasDesktop()) return result.value.format === 'pdf' ? '打开 PDF' : '打开 Word'
    return result.value.format === 'pdf' ? '打印或另存 PDF' : '下载 Word'
  })

  watch([selectedAccount, username, privacyMode, active, isPopoutMode], () => close(), { flush: 'sync' })
  const stopRevocation = typeof window !== 'undefined'
    ? window.wechatDesktop?.onChatMinutesAccessRevoked?.(() => close({ hostRevoked: true })) : undefined
  onScopeDispose(() => {
    close()
    stopRevocation?.()
  })

  return { canOpenMinutes, request, profiles, modelId, format, result, busy,
    error: computed(() => error.value || (!modelId.value ? selectionError.value : '')), outputLabel, open, close, generate, openOutput }
}
