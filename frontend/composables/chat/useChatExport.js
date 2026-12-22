import { computed, onScopeDispose, ref, shallowRef, watch } from 'vue'
import { reportServerErrorFromResponse } from '~/lib/server-error-logging'
import { toUnixSeconds } from '~/lib/chat/formatters'
import { formatBytes } from '~/lib/format-bytes'
import {
  applyBrowserIncrement, assertNoPendingBrowserIncrement, browserDirectoryHasEntries,
  CHAT_EXPORT_BASELINE_FILE, NO_BROWSER_EXPORT_DIRECTORY, normalizeManagedPath, resolveBrowserDirectory, sha256Bytes,
  supportsBackgroundFolderExport, verifyBrowserExportReceipt, writeResponseToBrowserFile,
} from '~/lib/chat/browser-incremental-export'

export const isZipOnlyChatExportFormat = format =>
  format === 'weclone_csv' || format === 'compact_json' || format === 'chatlab_jsonl'
export const isDesktopExportRuntime = () =>
  typeof window !== 'undefined' && typeof window.wechatDesktop?.chooseDirectory === 'function'

const inProgress = job => job.status === 'queued' || job.status === 'running'

const checkImmediateJob = (job, { account, exportId, options }) => {
  if (typeof job?.exportId !== 'string' || !job.exportId.trim() || (exportId && job.exportId !== exportId)
    || job.account !== account || job.background !== false) {
    throw new Error('即时导出回执与当前账号或任务不符。')
  }
  if (!inProgress(job) && !['done', 'cancelled', 'error'].includes(job.status)) {
    throw new Error('即时导出回执中的任务状态无效。')
  }
  // The service only includes outputMode for folder exports.
  if (job.options?.privacyMode !== options.privacyMode || (options.outputMode === 'folder'
    ? job.options.outputMode !== 'folder'
    : Object.hasOwn(job.options, 'outputMode') && job.options.outputMode !== 'zip')) {
    throw new Error('即时导出回执的隐私设置或输出方式与请求不符。')
  }
  return job
}

export const useChatExport = ({ api, apiBase, contacts, selectedAccount, selectedContact, privacyMode }) => {
  const exportModalOpen = ref(false)
  const isExportCreating = ref(false)
  const exportError = ref('')
  const exportQueuedNotice = ref('')
  let panelEpoch = 0
  const browserFolderTarget = shallowRef(null)
  const exportFolderConfirmOnly = computed(() => !!browserFolderTarget.value?.savedManifest)
  let activeBrowserSave = null
  let autoSaveAttemptedFor = ''
  let pendingCreate = null

  const exportScope = ref('selected')
  const exportFormat = ref('html')
  const exportOutputMode = ref('zip')
  const exportDirectoryLayout = ref('')
  const exportResetBaseline = ref(false)
  const exportBaselineStatus = ref('unknown')
  const exportHtmlPageSize = ref(1000)
  const exportTranscribeVoice = ref(false)
  const exportDownloadRemoteMedia = ref(false)
  const exportExtractImageKeys = ref(false)
  const exportMessageTypeOptions = [
    { value: 'text', label: '文本' },
    { value: 'image', label: '图片' },
    { value: 'emoji', label: '表情' },
    { value: 'video', label: '视频' },
    { value: 'voice', label: '语音' },
    { value: 'chatHistory', label: '聊天记录' },
    { value: 'transfer', label: '转账' },
    { value: 'redPacket', label: '红包' },
    { value: 'file', label: '文件' },
    { value: 'link', label: '链接' },
    { value: 'quote', label: '引用' },
    { value: 'system', label: '系统' },
    { value: 'voip', label: '通话' }
  ]
  const exportMessageTypes = ref(exportMessageTypeOptions.map((item) => item.value))
  const exportMessageTypeValues = exportMessageTypeOptions.map((item) => item.value)
  const areAllExportMessageTypesSelected = computed(() => {
    const selected = new Set((Array.isArray(exportMessageTypes.value) ? exportMessageTypes.value : []).map((item) => String(item || '').trim()).filter(Boolean))
    return exportMessageTypeValues.length > 0 && exportMessageTypeValues.every((value) => selected.has(value))
  })
  const toggleAllExportMessageTypes = () => {
    exportMessageTypes.value = areAllExportMessageTypesSelected.value ? [] : exportMessageTypeValues.slice()
  }

  const exportStartLocal = ref('')
  const exportEndLocal = ref('')
  const exportFileName = ref('')
  const exportFolder = ref('')
  const exportFolderHandle = shallowRef(null)
  const folderPicker = shallowRef(null)
  const exportSaveBusy = ref(false)
  const exportFolderSelectionBusy = computed(() => !!folderPicker.value || isExportCreating.value || exportSaveBusy.value)
  const exportSaveMsg = ref('')
  const exportSaveError = ref('')
  const exportWriteFailure = ref(null)
  const exportSaveState = ref('idle')
  const exportSaveBytesWritten = ref(0)
  const exportSaveBytesTotal = ref(0)
  const exportCancelRequested = ref(false)
  const privacyAccountToken = (value) => {
    let hash = 0x811c9dc5
    const text = String(value || '')
    for (let index = 0; index < text.length; index += 1) {
      hash ^= text.charCodeAt(index)
      hash = Math.imul(hash, 0x01000193) >>> 0
    }
    return hash.toString(16).padStart(8, '0')
  }
  const exportFolderNamePreview = computed(() => {
    const account = String(selectedAccount.value || '账号').trim() || '账号'
    if (privacyMode.value) return `微信聊天记录_隐私_${privacyAccountToken(account)}`
    return `微信聊天记录_${account}`.replace(/[<>:"/\\|?*\x00-\x1f]/g, '_').slice(0, 96)
  })
  const isIncrementalFolderMode = computed(() => exportOutputMode.value === 'folder')

  const exportSearchQuery = ref('')
  const exportListTab = ref('all')
  const exportSelectedUsernames = ref([])
  const exportInitialSelectedUsername = ref('')
  const exportTargetContacts = ref([])
  const exportTargetsLoading = ref(false)
  const exportTargetsLoaded = ref(false)
  const exportTargetsError = ref('')
  const exportIncludeHidden = ref(true)
  const exportIncludeOfficial = ref(false)

  const exportContactLabels = ref([])
  const exportContactLabelsLoading = ref(false)
  const exportContactLabelsError = ref('')
  const exportSelectedLabelId = ref('')
  const exportLabelStatus = ref('idle')
  const exportLabelError = ref('')
  const exportLabelPreview = ref(null)
  const exportActiveLabelContext = ref(null)
  let labelsAbortController = null
  let labelMembersAbortController = null
  let labelMembersRequestId = 0
  let selectionMutationSeq = 0
  let modalOpenedWithLabelId = false

  const exportJob = ref(null)
  let progressReader = null

  const clamp01 = (value) => Math.min(1, Math.max(0, value))
  const asNumber = (value) => {
    const next = Number(value)
    return Number.isFinite(next) ? next : 0
  }
  const resetExportSaveFeedback = () => {
    exportSaveMsg.value = ''
    exportSaveError.value = ''
    exportWriteFailure.value = null
    exportSaveState.value = 'idle'
    exportSaveBytesWritten.value = 0
    exportSaveBytesTotal.value = 0
  }

  const exportOverallPercent = computed(() => {
    const job = exportJob.value
    const progress = job?.progress || {}
    const total = asNumber(progress.conversationsTotal)
    const done = asNumber(progress.conversationsDone)
    if (total <= 0) return 0

    const currentTotal = asNumber(progress.currentConversationMessagesTotal)
    const currentDone = asNumber(progress.currentConversationMessagesExported)
    const currentFraction = currentTotal > 0 ? clamp01(currentDone / currentTotal) : 0
    const overall = clamp01((done + (job?.status === 'running' ? currentFraction : 0)) / total)
    return Math.round(overall * 100)
  })

  const exportCurrentPercent = computed(() => {
    const progress = exportJob.value?.progress || {}
    const total = asNumber(progress.currentConversationMessagesTotal)
    const done = asNumber(progress.currentConversationMessagesExported)
    if (total <= 0) return null
    return Math.round(clamp01(done / total) * 100)
  })
  const exportBackendZipPath = computed(() => {
    return String(exportJob.value?.zipPath || '').trim()
  })
  const exportSaveProgressText = computed(() => {
    if (exportSaveState.value !== 'saving') return ''
    if (String(exportJob.value?.options?.outputMode || '') === 'folder') {
      if (exportFolderConfirmOnly.value) return '正在核对目录并确认保存'
      const progress = exportSaveBytesTotal.value > 0
        ? `（${formatBytes(exportSaveBytesWritten.value)} / ${formatBytes(exportSaveBytesTotal.value)}）`
        : ''
      return `正在增量更新目录：${exportFolderNamePreview.value}${progress}`
    }
    const fileName = guessExportZipName(exportJob.value)
    if (exportSaveBytesTotal.value > 0) {
      return `正在保存到浏览器目录：${fileName}（${formatBytes(exportSaveBytesWritten.value)} / ${formatBytes(exportSaveBytesTotal.value)}）`
    }
    return `正在保存到浏览器目录：${fileName}（${formatBytes(exportSaveBytesWritten.value)}）`
  })

  const normalizeExportSelectedUsernames = (list) => {
    const seen = new Set()
    return (Array.isArray(list) ? list : []).reduce((acc, item) => {
      const username = String(item || '').trim()
      if (!username || seen.has(username)) return acc
      seen.add(username)
      acc.push(username)
      return acc
    }, [])
  }

  const normalizeExportTargetContact = (item) => {
    const username = String(item?.username || '').trim()
    const name = String(item?.name || item?.displayName || username).trim() || username
    return {
      ...item,
      username,
      name,
      displayName: name,
      avatar: String(item?.avatar || '').trim(),
      isGroup: item?.isGroup != null ? !!item.isGroup : username.endsWith('@chatroom'),
      isHidden: !!item?.isHidden,
      inSessionList: item?.inSessionList == null ? true : !!item.inSessionList
    }
  }

  const getLocalExportContacts = () => {
    return (Array.isArray(contacts.value) ? contacts.value : [])
      .map(normalizeExportTargetContact)
      .filter((contact) => !!contact.username)
  }

  const getExportBaseContacts = () => {
    if (exportTargetsLoaded.value) return exportTargetContacts.value
    return getLocalExportContacts()
  }

  const getExportFilteredContacts = ({ tab = exportListTab.value, query = exportSearchQuery.value } = {}) => {
    const normalizedQuery = String(query || '').trim().toLowerCase()
    let list = getExportBaseContacts()

    const normalizedTab = String(tab || 'all')
    if (normalizedTab === 'current') {
      const currentUsername = String(selectedContact.value?.username || '').trim()
      if (!currentUsername) {
        list = []
      } else {
        const found = list.find((contact) => String(contact?.username || '').trim() === currentUsername)
        list = [found || normalizeExportTargetContact(selectedContact.value)].filter((contact) => !!contact?.username)
      }
    }
    if (normalizedTab === 'groups') list = list.filter((contact) => !!contact?.isGroup)
    if (normalizedTab === 'singles') list = list.filter((contact) => !contact?.isGroup)

    if (!normalizedQuery) return list
    return list.filter((contact) => {
      const name = String(contact?.name || '').toLowerCase()
      const username = String(contact?.username || '').toLowerCase()
      return name.includes(normalizedQuery) || username.includes(normalizedQuery)
    })
  }

  const exportFilteredContacts = computed(() => {
    return getExportFilteredContacts()
  })

  const exportContactCounts = computed(() => {
    const list = getExportBaseContacts()
    const total = list.length
    const groups = list.filter((contact) => !!contact?.isGroup).length
    return {
      current: selectedContact.value?.username ? 1 : 0,
      total,
      groups,
      singles: total - groups
    }
  })

  const exportSelectedUsernameSet = computed(() => {
    return new Set(normalizeExportSelectedUsernames(exportSelectedUsernames.value))
  })

  const setExportSelectedUsernames = (list, { userInitiated = false } = {}) => {
    if (userInitiated) selectionMutationSeq += 1
    exportSelectedUsernames.value = normalizeExportSelectedUsernames(list)
  }

  const exportContactDirectoryMap = computed(() => {
    const map = new Map()
    for (const item of getExportBaseContacts()) {
      if (item?.username && !map.has(item.username)) map.set(item.username, item)
    }
    const previewMembers = Array.isArray(exportLabelPreview.value?.members) ? exportLabelPreview.value.members : []
    for (const item of previewMembers) {
      const normalized = normalizeExportTargetContact(item)
      if (normalized.username && !map.has(normalized.username)) map.set(normalized.username, normalized)
    }
    if (selectedContact.value?.username) {
      const normalized = normalizeExportTargetContact(selectedContact.value)
      if (normalized.username && !map.has(normalized.username)) map.set(normalized.username, normalized)
    }
    return map
  })

  const exportFinalSelectedContacts = computed(() => {
    const directory = exportContactDirectoryMap.value
    return normalizeExportSelectedUsernames(exportSelectedUsernames.value).map((username) => {
      const found = directory.get(username)
      if (found) return found
      return {
        username,
        name: username,
        displayName: username,
        avatar: '',
        isGroup: username.endsWith('@chatroom'),
        isHidden: false,
        inSessionList: false,
      }
    })
  })

  const exportPreselectedOutsideLabel = computed(() => {
    const preview = exportLabelPreview.value
    if (!preview || !exportSelectedLabelId.value) return []
    const eligibleSet = new Set(
      (Array.isArray(preview.eligibleTargets) ? preview.eligibleTargets : [])
        .map((item) => String(item?.username || '').trim())
        .filter(Boolean)
    )
    const initialUsername = String(exportInitialSelectedUsername.value || '').trim()
    return exportFinalSelectedContacts.value
      .filter((item) => !eligibleSet.has(item.username))
      .map((item) => ({
        ...item,
        isInitial: !!initialUsername && item.username === initialUsername,
      }))
  })

  const abortExportLabelRequests = () => {
    labelsAbortController?.abort()
    labelsAbortController = null
    labelMembersRequestId += 1
    labelMembersAbortController?.abort()
    labelMembersAbortController = null
  }

  const resetExportLabelState = () => {
    abortExportLabelRequests()
    exportSelectedLabelId.value = ''
    exportLabelStatus.value = 'idle'
    exportLabelError.value = ''
    exportLabelPreview.value = null
    exportActiveLabelContext.value = null
  }

  const clearExportLabelFilter = () => {
    resetExportLabelState()
  }

  const loadExportContactLabels = async () => {
    const account = String(selectedAccount.value || '').trim()
    const epoch = panelEpoch
    if (!account || typeof api?.listContactLabels !== 'function') {
      exportContactLabels.value = []
      exportContactLabelsError.value = ''
      exportContactLabelsLoading.value = false
      return
    }
    labelsAbortController?.abort()
    const controller = new AbortController()
    labelsAbortController = controller
    exportContactLabelsLoading.value = true
    exportContactLabelsError.value = ''
    try {
      const resp = await api.listContactLabels({
        account,
        source: 'decrypted',
        signal: controller.signal,
      })
      if (panelEpoch !== epoch || controller.signal.aborted
        || String(selectedAccount.value || '').trim() !== account) return
      if (!resp || !Array.isArray(resp.labels)) {
        throw new Error('微信标签列表格式无效')
      }
      if (resp.account != null && String(resp.account).trim() !== account) {
        throw new Error('微信标签列表与当前账号不匹配')
      }
      const seen = new Set()
      const normalized = []
      for (const item of resp.labels) {
        const id = String(item?.id ?? '').trim()
        const name = String(item?.name ?? '').trim()
        if (!id || !name || seen.has(id)) continue
        seen.add(id)
        normalized.push({ id, name, sortOrder: Number(item?.sortOrder ?? 0) || 0 })
      }
      normalized.sort((a, b) => a.sortOrder - b.sortOrder)
      exportContactLabels.value = normalized
    } catch (error) {
      if (panelEpoch !== epoch || controller.signal.aborted
        || String(selectedAccount.value || '').trim() !== account) return
      exportContactLabels.value = []
      exportContactLabelsError.value = error?.message || '读取微信标签失败'
    } finally {
      if (panelEpoch === epoch && labelsAbortController === controller) {
        exportContactLabelsLoading.value = false
      }
    }
  }

  const selectExportLabel = async (labelId, options = {}) => {
    const cleanId = String(labelId ?? '').trim()
    const account = String(selectedAccount.value || '').trim()
    const epoch = panelEpoch
    exportSelectedLabelId.value = cleanId
    exportActiveLabelContext.value = null
    if (!cleanId || !account) {
      resetExportLabelState()
      return
    }
    if (typeof api?.listContactLabelMembers !== 'function') {
      exportLabelStatus.value = 'read_failed'
      exportLabelError.value = '当前客户端不支持读取微信标签成员接口'
      exportLabelPreview.value = null
      return
    }
    labelMembersAbortController?.abort()
    const controller = new AbortController()
    labelMembersAbortController = controller
    const requestId = ++labelMembersRequestId
    exportLabelStatus.value = 'loading'
    exportLabelError.value = ''
    exportLabelPreview.value = null

    const includeHidden = options.includeHidden != null ? !!options.includeHidden : !!exportIncludeHidden.value
    const includeOfficial = options.includeOfficial != null ? !!options.includeOfficial : !!exportIncludeOfficial.value
    const filterQuery = options.q != null ? String(options.q).trim() : String(exportSearchQuery.value || '').trim()
    const chatType = options.chatType
      || (exportListTab.value === 'groups' || exportListTab.value === 'singles' ? exportListTab.value : 'all')
    const pageSize = Number.isInteger(options.pageSize) && options.pageSize > 0 ? options.pageSize : 200

    let offset = 0
    const allMembers = []
    const seen = new Set()
    let previewVersion = ''
    let snapshotGeneration = ''
    let labelMeta = null
    let totalMembers = 0
    let filteredTotal = 0
    let eligibleTotal = 0
    let excludedTotal = 0
    let excludedByReason = {}
    let membershipStatus = 'ok'

    try {
      while (true) {
        const resp = await api.listContactLabelMembers({
          account,
          labelId: cleanId,
          source: 'decrypted',
          include_hidden: includeHidden,
          include_official: includeOfficial,
          q: filterQuery || undefined,
          chat_type: chatType,
          limit: pageSize,
          offset,
          signal: controller.signal,
        })
        if (requestId !== labelMembersRequestId || panelEpoch !== epoch || controller.signal.aborted
          || String(selectedAccount.value || '').trim() !== account) return
        if (!resp || typeof resp !== 'object' || !Array.isArray(resp.members)) {
          throw Object.assign(new Error('标签成员预览响应格式无效'), { code: 'read_failed' })
        }
        if (resp.account != null && String(resp.account).trim() !== account) {
          throw Object.assign(new Error('标签成员预览响应与当前账号不匹配'), { code: 'read_failed' })
        }
        const pageVersion = String(resp.labelPreviewVersion || '').trim()
        if (!previewVersion) {
          previewVersion = pageVersion
          snapshotGeneration = String(resp.snapshotGeneration || '').trim()
          labelMeta = resp.label || { id: cleanId, name: cleanId }
          totalMembers = Number(resp.totalMembers ?? 0)
          filteredTotal = Number(resp.filteredTotal ?? totalMembers)
          eligibleTotal = Number(resp.eligibleTotal ?? 0)
          excludedTotal = Number(resp.excludedTotal ?? 0)
          excludedByReason = resp.excludedByReason && typeof resp.excludedByReason === 'object' ? resp.excludedByReason : {}
          membershipStatus = String(resp.membershipStatus || 'ok')
        } else if (pageVersion && pageVersion !== previewVersion) {
          throw Object.assign(
            new Error('分页读取期间标签成员或快照已发生变化，请重新预览。'),
            { code: 'incomplete' }
          )
        }
        for (const member of resp.members) {
          const uname = String(member?.username || '').trim()
          if (!uname || seen.has(uname)) continue
          seen.add(uname)
          allMembers.push(member)
        }
        if (!resp.hasMore) break
        if (resp.members.length === 0) {
          throw Object.assign(new Error('标签成员分页响应未前进，已阻止确认。'), { code: 'incomplete' })
        }
        offset += resp.members.length
      }

      const eligibleTargets = allMembers.filter((item) => !!item.eligible)
      const excludedMembers = allMembers.filter((item) => !item.eligible)
      const status = membershipStatus === 'empty_label' || totalMembers === 0 ? 'empty_label' : 'ok'
      exportLabelPreview.value = {
        label: labelMeta || { id: cleanId, name: cleanId },
        totalMembers,
        filteredTotal,
        eligibleTotal,
        excludedTotal,
        excludedByReason,
        members: allMembers,
        eligibleTargets,
        excludedMembers,
        snapshotGeneration,
        labelPreviewVersion: previewVersion,
        complete: true,
        filters: {
          includeHidden,
          includeOfficial,
          q: filterQuery,
          chatType,
        },
      }
      exportLabelStatus.value = status
    } catch (error) {
      if (requestId !== labelMembersRequestId || panelEpoch !== epoch || controller.signal.aborted
        || String(selectedAccount.value || '').trim() !== account) return
      const code = String(error?.code || error?.detail?.code || '').trim()
      const statusCode = Number(error?.status || error?.statusCode || 0)
      const nextStatus = code === 'unsupported_schema' || statusCode === 422
        ? 'unsupported_schema'
        : (code === 'incomplete' || offset > 0 ? 'incomplete' : 'read_failed')
      exportLabelStatus.value = nextStatus
      exportLabelError.value = error?.message || '读取标签成员失败'
      exportLabelPreview.value = {
        label: labelMeta || { id: cleanId, name: cleanId },
        totalMembers,
        filteredTotal,
        eligibleTotal,
        excludedTotal,
        excludedByReason,
        members: allMembers,
        eligibleTargets: allMembers.filter((item) => !!item.eligible),
        excludedMembers: allMembers.filter((item) => !item.eligible),
        snapshotGeneration,
        labelPreviewVersion: '',
        complete: false,
        filters: {
          includeHidden,
          includeOfficial,
          q: filterQuery,
          chatType,
        },
      }
    }
  }

  const applyExportLabelSelection = (mode = 'replace') => {
    const preview = exportLabelPreview.value
    if (!preview || !preview.complete || exportLabelStatus.value !== 'ok') {
      exportError.value = '标签成员尚未完整加载，请先重新预览标签。'
      return
    }
    const eligibleUsernames = preview.eligibleTargets
      .map((item) => String(item?.username || '').trim())
      .filter(Boolean)
    if (eligibleUsernames.length === 0) {
      exportError.value = '当前标签下没有可导出的私聊会话。'
      return
    }
    exportError.value = ''
    exportScope.value = 'selected'
    const normalizedMode = mode === 'add' ? 'add' : 'replace'
    if (normalizedMode === 'replace') {
      setExportSelectedUsernames(eligibleUsernames, { userInitiated: true })
    } else {
      setExportSelectedUsernames([
        ...normalizeExportSelectedUsernames(exportSelectedUsernames.value),
        ...eligibleUsernames,
      ], { userInitiated: true })
    }
    exportActiveLabelContext.value = {
      labelId: String(preview.label?.id || exportSelectedLabelId.value),
      labelName: String(preview.label?.name || ''),
      labelPreviewVersion: String(preview.labelPreviewVersion || ''),
      selectionMode: normalizedMode,
      filterQuery: String(preview.filters?.q || ''),
      chatType: String(preview.filters?.chatType || 'all'),
      includeHidden: preview.filters?.includeHidden !== false,
      includeOfficial: !!preview.filters?.includeOfficial,
      complete: true,
      eligibleUsernames,
    }
  }

  const applyExportLabelReplace = () => applyExportLabelSelection('replace')
  const applyExportLabelAdd = () => applyExportLabelSelection('add')

  const applySavedChatSetSelection = (usernames) => {
    const cleaned = normalizeExportSelectedUsernames(usernames)
    if (!cleaned.length) return
    exportActiveLabelContext.value = null
    exportSelectedLabelId.value = ''
    exportLabelStatus.value = 'idle'
    exportLabelError.value = ''
    exportLabelPreview.value = null
    exportScope.value = 'selected'
    setExportSelectedUsernames(cleaned, { userInitiated: true })
    exportError.value = ''
  }

  const getExportFilteredUsernames = (tab = exportListTab.value) => {
    return getExportFilteredContacts({ tab })
      .map((contact) => String(contact?.username || '').trim())
      .filter(Boolean)
  }

  const selectExportFilteredContacts = (tab = exportListTab.value) => {
    setExportSelectedUsernames(getExportFilteredUsernames(tab))
  }

  const clearExportFilteredContacts = (tab = exportListTab.value) => {
    const removeSet = new Set(getExportFilteredUsernames(tab))
    if (removeSet.size === 0) return
    setExportSelectedUsernames(
      normalizeExportSelectedUsernames(exportSelectedUsernames.value)
        .filter((username) => !removeSet.has(username))
    )
  }

  const isExportFilteredContactsAllSelected = (tab = exportListTab.value) => {
    const usernames = getExportFilteredUsernames(tab)
    if (usernames.length === 0) return false
    return usernames.every((username) => exportSelectedUsernameSet.value.has(username))
  }

  const areExportFilteredContactsAllSelected = computed(() => {
    return isExportFilteredContactsAllSelected(exportListTab.value)
  })

  const toggleExportFilteredContactsSelection = () => {
    const usernames = getExportFilteredUsernames(exportListTab.value)
    if (usernames.length === 0) return
    if (areExportFilteredContactsAllSelected.value) {
      selectionMutationSeq += 1
      clearExportFilteredContacts(exportListTab.value)
      return
    }
    if (exportActiveLabelContext.value) {
      const eligible = new Set(exportActiveLabelContext.value.eligibleUsernames || [])
      if (usernames.some((username) => !eligible.has(username))) {
        exportActiveLabelContext.value = null
      }
    }
    setExportSelectedUsernames([
      ...normalizeExportSelectedUsernames(exportSelectedUsernames.value),
      ...usernames
    ], { userInitiated: true })
  }

  const onExportListTabClick = (tab) => {
    const nextTab = String(tab || 'all')
    const isSameTab = String(exportListTab.value || 'all') === nextTab
    exportListTab.value = nextTab
    exportActiveLabelContext.value = null
    selectionMutationSeq += 1

    if (isSameTab) {
      if (isExportFilteredContactsAllSelected(nextTab)) {
        clearExportFilteredContacts(nextTab)
      } else {
        selectExportFilteredContacts(nextTab)
      }
      return
    }

    selectExportFilteredContacts(nextTab)
  }

  const isExportContactSelected = (username) => {
    return exportSelectedUsernameSet.value.has(String(username || '').trim())
  }

  const toggleExportContactSelection = (username) => {
    const normalizedUsername = String(username || '').trim()
    if (!normalizedUsername) return
    const selected = normalizeExportSelectedUsernames(exportSelectedUsernames.value)
    if (selected.includes(normalizedUsername)) {
      setExportSelectedUsernames(selected.filter((item) => item !== normalizedUsername), { userInitiated: true })
      return
    }
    if (exportActiveLabelContext.value) {
      const eligible = new Set(exportActiveLabelContext.value.eligibleUsernames || [])
      const excluded = new Set(
        (Array.isArray(exportLabelPreview.value?.excludedMembers) ? exportLabelPreview.value.excludedMembers : [])
          .map((item) => String(item?.username || '').trim())
          .filter(Boolean)
      )
      if (excluded.has(normalizedUsername)) {
        exportActiveLabelContext.value = null
      } else if (exportActiveLabelContext.value.selectionMode === 'replace' && !eligible.has(normalizedUsername)) {
        exportActiveLabelContext.value = {
          ...exportActiveLabelContext.value,
          selectionMode: 'add',
        }
      }
    }
    setExportSelectedUsernames([...selected, normalizedUsername], { userInitiated: true })
  }

  const removeExportSelectedUsername = (username) => {
    const normalizedUsername = String(username || '').trim()
    if (!normalizedUsername) return
    setExportSelectedUsernames(
      normalizeExportSelectedUsernames(exportSelectedUsernames.value).filter((item) => item !== normalizedUsername),
      { userInitiated: true }
    )
  }

  const onExportListScopeChange = (tab) => {
    const nextTab = String(tab || 'all')
    exportActiveLabelContext.value = null
    selectionMutationSeq += 1
    exportScope.value = 'selected'
    exportListTab.value = nextTab
    selectExportFilteredContacts(nextTab)
  }

  const onExportBatchScopeClick = (tab) => {
    const nextTab = String(tab || 'all')
    exportActiveLabelContext.value = null
    selectionMutationSeq += 1
    exportListTab.value = nextTab
    exportScope.value = nextTab === 'groups' || nextTab === 'singles' ? nextTab : 'all'
    selectExportFilteredContacts(nextTab)
  }

  const onExportCustomScopeClick = () => {
    exportScope.value = 'selected'
    if (exportSelectedUsernames.value.length === 0) {
      selectExportFilteredContacts(exportListTab.value)
    }
  }

  const loadExportTargets = async ({ selectFiltered = false } = {}) => {
    const account = selectedAccount.value
    const epoch = panelEpoch
    if (!account) return
    const mutationSeqAtStart = selectionMutationSeq
    const selectedBeforeLoad = normalizeExportSelectedUsernames(exportSelectedUsernames.value)
    const filteredBeforeLoad = getExportFilteredUsernames(exportListTab.value)
    const selectedWasCurrentFiltered =
      filteredBeforeLoad.length > 0 &&
      filteredBeforeLoad.length === selectedBeforeLoad.length &&
      filteredBeforeLoad.every((username) => selectedBeforeLoad.includes(username))
    exportTargetsLoading.value = true
    exportTargetsError.value = ''
    try {
      const response = await api.getChatExportTargets({
        account,
        source: 'auto',
        include_hidden: true,
        include_official: false
      })
      if (panelEpoch !== epoch) return
      const selectedNow = normalizeExportSelectedUsernames(exportSelectedUsernames.value)
      const selectionChangedWhileLoading =
        selectionMutationSeq !== mutationSeqAtStart
        || selectedNow.length !== selectedBeforeLoad.length
        || selectedNow.some((username, idx) => username !== selectedBeforeLoad[idx])
      const filteredNowBeforeLoad = getExportFilteredUsernames(exportListTab.value)
      const selectedNowMatchesPreloadFilter =
        filteredBeforeLoad.length > 0 &&
        filteredBeforeLoad.length === selectedNow.length &&
        filteredBeforeLoad.every((username) => selectedNow.includes(username))
      const selectedNowMatchesCurrentFilter =
        filteredNowBeforeLoad.length > 0 &&
        filteredNowBeforeLoad.length === selectedNow.length &&
        filteredNowBeforeLoad.every((username) => selectedNow.includes(username))
      const targets = Array.isArray(response?.targets) ? response.targets : []
      exportTargetContacts.value = targets
        .map(normalizeExportTargetContact)
        .filter((contact) => !!contact.username)
      exportTargetsLoaded.value = true
      const blockAutoOverwrite =
        selectionChangedWhileLoading
        || !!exportActiveLabelContext.value
        || modalOpenedWithLabelId
        || !!exportSelectedLabelId.value
      if (
        !blockAutoOverwrite
        && (selectFiltered || selectedWasCurrentFiltered || selectedNowMatchesPreloadFilter || selectedNowMatchesCurrentFilter)
      ) {
        selectExportFilteredContacts(exportListTab.value)
      }
    } catch (error) {
      if (panelEpoch !== epoch) return
      exportTargetsLoaded.value = false
      exportTargetContacts.value = []
      exportTargetsError.value = error?.message || '加载导出范围失败'
      if (!exportError.value) {
        exportError.value = `加载导出范围失败：${exportTargetsError.value}`
      }
    } finally {
      if (panelEpoch === epoch) exportTargetsLoading.value = false
    }
  }

  const isWebDirectoryPickerSupported = () => {
    return !!(process.client && typeof window.showDirectoryPicker === 'function')
  }

  const hasWebExportFolder = computed(() => {
    return !!(isWebDirectoryPickerSupported() && exportFolderHandle.value)
  })

  const chooseExportFolder = async () => {
    if (exportFolderSelectionBusy.value) return
    const epoch = panelEpoch
    const selection = Symbol()
    folderPicker.value = selection
    exportError.value = ''
    try {
      if (!process.client) {
        exportError.value = '当前环境不支持选择导出目录'
        return
      }

      if (isDesktopExportRuntime()) {
        const result = await window.wechatDesktop.chooseDirectory({ title: '选择导出目录' })
        if (panelEpoch !== epoch) return
        if (result && !result.canceled && Array.isArray(result.filePaths) && result.filePaths.length > 0) {
          resetExportSaveFeedback()
          exportFolder.value = String(result.filePaths[0] || '').trim()
          exportFolderHandle.value = null
          exportBaselineStatus.value = 'auto'
        }
        return
      }

      if (isWebDirectoryPickerSupported()) {
        let handle
        try {
          handle = await window.showDirectoryPicker({ mode: 'readwrite' })
        } catch (error) {
          if (error?.name !== 'AbortError') throw error
          if (panelEpoch === epoch) exportError.value = NO_BROWSER_EXPORT_DIRECTORY
          return
        }
        if (panelEpoch !== epoch) return
        if (handle) {
          resetExportSaveFeedback()
          exportFolderHandle.value = handle
          exportFolder.value = `浏览器目录：${String(handle.name || '已选择')}`
          exportBaselineStatus.value = 'unknown'
          if (exportOutputMode.value !== 'folder') return
          try {
            const root = await getBrowserChatExportRoot({ create: false, selected: handle })
            const baseline = root && (await readBaselineFromRoot(root)).baseline
            if (panelEpoch !== epoch || exportFolderHandle.value !== handle) return
            exportBaselineStatus.value = baseline?.invalid ? 'invalid' : (baseline ? 'ready' : 'new')
          } catch (error) {
            if (panelEpoch !== epoch || exportFolderHandle.value !== handle) return
            resetExportFolderSelection()
            exportError.value = `读取所选目录失败：${error.message}`
          }
        }
        return
      }

      exportError.value = '当前浏览器不支持目录选择，请使用桌面端或 Chromium 新版浏览器'
    } catch (error) {
      if (panelEpoch !== epoch) return
      exportError.value = error?.message || '选择导出目录失败'
    } finally {
      if (folderPicker.value === selection) folderPicker.value = null
    }
  }

  const readBaselineFromRoot = async (root) => {
    if (!root || typeof root.getFileHandle !== 'function') return { found: false, baseline: null }
    let handle
    try {
      handle = await root.getFileHandle(CHAT_EXPORT_BASELINE_FILE)
    } catch (error) {
      if (error?.name === 'NotFoundError') return { found: false, baseline: null }
      throw error
    }
    const file = await handle.getFile()
    const text = await file.text()
    let baseline
    try {
      baseline = JSON.parse(text)
    } catch (error) {
      if (!(error instanceof SyntaxError)) throw error
      return { found: true, baseline: { invalid: true } }
    }
    if (!baseline || typeof baseline !== 'object' || Array.isArray(baseline)) {
      return { found: true, baseline: { invalid: true } }
    }
    return { found: true, baseline, file }
  }

  const browserBaselineMatchesSelection = (baseline, account, folderName) => {
    if (!baseline || typeof baseline !== 'object' || baseline.invalid) return false
    const accountMatches = String(baseline.account || '') === String(account || '')
      || (!String(baseline.account || '') && Boolean(baseline.accountFingerprint))
    return accountMatches
      && String(baseline.folderName || '') === String(folderName || '')
  }

  const getBrowserChatExportRoot = async ({
    create = true, selected = exportFolderHandle.value,
    account = selectedAccount.value, folderName = exportFolderNamePreview.value,
  } = {}) => {
    if (!selected || typeof selected.getDirectoryHandle !== 'function') return null
    const direct = await readBaselineFromRoot(selected)
    if (
      String(selected.name || '') === String(folderName || '')
      || (direct.found && browserBaselineMatchesSelection(direct.baseline, account, folderName))
    ) {
      return selected
    }
    try {
      return await selected.getDirectoryHandle(folderName, { create: false })
    } catch (error) {
      if (error?.name !== 'NotFoundError') throw error
      return create ? await selected.getDirectoryHandle(folderName, { create: true }) : null
    }
  }

  const findMissingBrowserManagedFiles = async (root, baseline) => {
    const files = baseline?.files && typeof baseline.files === 'object' ? baseline.files : {}
    const missing = []
    for (const [rawPath, metadata] of Object.entries(files)) {
      const path = normalizeManagedPath(rawPath)
      if (!path) continue
      const parts = path.split('/')
      try {
        const parent = await resolveBrowserDirectory(root, parts.slice(0, -1), { create: false })
        const handle = await parent.getFileHandle(parts.at(-1), { create: false })
        const file = await handle.getFile()
        const expectedSize = Number(metadata?.size)
        if (Number.isFinite(expectedSize) && expectedSize >= 0 && Number(file.size) !== expectedSize) missing.push(path)
      } catch (error) {
        if (error?.name === 'NotFoundError' || error?.name === 'TypeMismatchError') {
          missing.push(path)
          continue
        }
        throw error
      }
    }
    return [...new Set(missing)].sort()
  }

  const saveIncrementalChatExportToBrowser = async (target, selected, signal, onBytes) => {
    const { exportId } = target
    const base = `${apiBase}/chat/exports/${encodeURIComponent(exportId)}`
    let manifest = target.savedManifest
    const confirmOnly = Boolean(manifest)
    if (!confirmOnly) {
      const response = await fetch(base + '/files', { signal })
      if (!response.ok) throw new Error(`读取增量文件清单失败（${response.status}）`)
      const { manifest: staged } = await response.json()
      signal.throwIfAborted()
      const { files, state } = staged
      manifest = {
        ...staged,
        previousBaselineSha256: target.baselineSha256,
        resultBaselineSha256: state.unchanged ? target.baselineSha256 : state.sha256,
      }
      exportSaveBytesTotal.value = files.reduce(
        (sum, item) => sum + asNumber(item?.size),
        state.unchanged ? 0 : asNumber(state.size)
      )
    }
    await applyBrowserIncrement({
      manifest, exportId, selected, signal, onBytes, confirmOnly,
      readFile: async id => {
        const response = await fetch(base + '/files/' + encodeURIComponent(id), { signal })
        if (!response.ok) throw new Error(`下载增量文件失败（${response.status}）`)
        return response.arrayBuffer()
      },
      confirm: async () => {
        // Acknowledgement may be lost after the server has already cleared its staged files.
        if (!confirmOnly) browserFolderTarget.value = { ...target, savedManifest: manifest }
        try {
          const commit = await fetch(base + '/commit', { method: 'POST', signal })
          if (!commit.ok) throw new Error(`HTTP ${commit.status}`)
          await verifyBrowserExportReceipt(commit)
        } catch (error) {
          signal.throwIfAborted()
          throw new Error(`目录已核对，但保存确认未完成（${error.message}）。重试将重新核对原目录，不会改写文件。`, { cause: error })
        }
      },
    })
    return { manifest, confirmOnly }
  }

  const guessExportZipName = (job) => {
    const raw = String(job?.zipPath || '').trim()
    if (raw) {
      const name = raw.replace(/\\/g, '/').split('/').pop()
      if (name && name.toLowerCase().endsWith('.zip')) return name
    }
    const exportId = String(job?.exportId || '').trim() || 'export'
    return `wechat_chat_export_${exportId}.zip`
  }

  const getExportDownloadUrl = (exportId) => {
    return `${apiBase}/chat/exports/${encodeURIComponent(String(exportId || ''))}/download`
  }

  const saveExportToSelectedFolder = async (options = {}) => {
    if (activeBrowserSave || folderPicker.value) return
    const autoSave = !!options?.auto
    exportError.value = ''
    resetExportSaveFeedback()
    if (!process.client || !isWebDirectoryPickerSupported()) {
      exportError.value = '当前环境不支持保存到浏览器目录'
      return
    }
    const handle = exportFolderHandle.value
    if (!handle || typeof handle.getFileHandle !== 'function') {
      exportError.value = '请先选择浏览器导出目录'
      return
    }

    const job = exportJob.value
    const exportId = job?.exportId
    if (!exportId || job.status !== 'done') {
      exportError.value = '导出任务尚未完成'
      return
    }
    const account = selectedAccount.value
    const target = browserFolderTarget.value
    const attempt = { controller: new AbortController(), unredacted: job.options?.privacyMode !== true }
    const signal = attempt.controller.signal
    const isCurrent = () => activeBrowserSave === attempt && selectedAccount.value === account &&
      exportJob.value?.exportId === exportId
    const onBytes = count => { if (isCurrent()) exportSaveBytesWritten.value += count }

    activeBrowserSave = attempt
    autoSaveAttemptedFor = String(exportId)
    exportSaveBusy.value = true
    exportSaveState.value = 'saving'
    try {
      if (job.account && job.account !== account) throw new Error('导出任务不属于当前账号。')
      if (privacyMode.value && attempt.unredacted) throw new Error('隐私模式下不能保存未脱敏的导出。')
      if (job.options?.outputMode === 'folder') {
        if (!target || target.exportId !== exportId || target.account !== account) {
          throw new Error('缺少此任务原来选择的浏览器目录。')
        }
        if (handle !== target.selected && !(await target.selected.isSameEntry(handle))) {
          throw new Error('此增量任务只能写入原目录。请重新选择原目录，或为新目录创建任务。')
        }
        signal.throwIfAborted()
        const { manifest, confirmOnly } = await saveIncrementalChatExportToBrowser(target, handle, signal, onBytes)
        if (!isCurrent()) return
        const stats = manifest?.stats || {}
        exportSaveState.value = 'success'
        exportBaselineStatus.value = 'ready'
        const folderName = manifest?.folderName || target.folderName
        exportSaveMsg.value = confirmOnly
          ? `增量目录已确认：${folderName}\n已核对原目录，未重新写入文件。`
          : `增量目录已更新：${folderName}\n新写 ${stats.filesChanged || 0} 个文件，复用 ${stats.filesReused || 0} 个文件。`
        return
      }
      const url = getExportDownloadUrl(exportId)
      const fileName = guessExportZipName(job)
      const response = await fetch(url, { signal })
      if (!isCurrent()) return
      if (!response.ok) {
        await reportServerErrorFromResponse(response, {
          method: 'GET',
          requestUrl: url,
          message: `下载导出文件失败（${response.status}）`,
          source: 'chat.exportDownload'
        })
        throw new Error(`下载导出文件失败（${response.status}）`)
      }
      exportSaveBytesTotal.value = asNumber(response.headers.get('Content-Length'))
      await writeResponseToBrowserFile(handle, fileName, response, { signal, onBytes })
      if (!isCurrent()) return
      exportSaveState.value = 'success'
      exportSaveMsg.value = autoSave
        ? `浏览器目录自动保存成功：${fileName}`
        : `浏览器目录保存成功：${fileName}`
    } catch (error) {
      attempt.controller.abort()
      if (!isCurrent()) return
      exportSaveState.value = 'error'
      exportWriteFailure.value = error.browserWrite || null
      exportSaveError.value = exportFolderConfirmOnly.value ? error.message : `浏览器目录保存失败：${error.message}`
    } finally {
      if (activeBrowserSave === attempt) {
        activeBrowserSave = null
        exportSaveBusy.value = false
      }
    }
  }

  const stopBrowserSave = () => {
    const attempt = activeBrowserSave
    activeBrowserSave = null
    attempt?.controller.abort()
    exportSaveBusy.value = false
  }

  const stopExportPolling = () => {
    const reader = progressReader
    if (!reader) return
    progressReader = null
    reader.source?.close()
    clearTimeout(reader.timer)
    reader.request?.abort()
  }

  const startExportPolling = () => {
    stopExportPolling()
    const original = exportJob.value
    if (!inProgress(original)) return
    const { exportId } = original
    // Reopening the same job creates a new reader. Ignore callbacks from its predecessor.
    const reader = {}
    progressReader = reader
    const fail = (message) => {
      if (progressReader !== reader) return
      stopExportPolling()
      exportError.value = `导出进度中断：${message} 请重新打开导出面板核对原任务。`
    }
    const update = (job) => {
      const next = checkImmediateJob(job, original)
      exportJob.value = next
      if (!inProgress(next)) stopExportPolling()
    }

    if (typeof EventSource === 'undefined') {
      reader.request = new AbortController()
      const poll = async () => {
        try {
          const response = await api.getChatExport(exportId, { signal: reader.request.signal })
          if (progressReader !== reader) return
          if (response?.status !== 'success') throw new Error('未收到任务状态回执。')
          update(response.job)
          if (progressReader === reader) reader.timer = setTimeout(poll, 1200)
        } catch (error) {
          fail(error.message)
        }
      }
      reader.timer = setTimeout(poll, 1200)
      return
    }

    try {
      reader.source = new EventSource(`${apiBase}/chat/exports/${encodeURIComponent(exportId)}/events`)
    } catch (error) {
      fail(error.message)
      return
    }
    reader.source.onmessage = (event) => {
      if (progressReader !== reader) return
      try {
        update(JSON.parse(event.data))
      } catch (error) {
        fail(error instanceof SyntaxError ? '收到无效的进度数据。' : error.message)
      }
    }
    reader.source.onerror = () => fail('进度连接已断开。')
  }

  const openExportModal = (options = {}) => {
    panelEpoch += 1
    folderPicker.value = null
    exportModalOpen.value = true
    exportError.value = ''
    exportQueuedNotice.value = ''
    exportTargetsError.value = ''
    exportTargetsLoaded.value = false
    exportTargetContacts.value = []
    exportCancelRequested.value = false
    exportSearchQuery.value = ''
    exportListTab.value = 'all'
    exportSelectedUsernames.value = []
    exportInitialSelectedUsername.value = String(selectedContact.value?.username || '').trim()
    exportIncludeHidden.value = true
    exportIncludeOfficial.value = false
    resetExportLabelState()
    exportStartLocal.value = ''
    exportEndLocal.value = ''
    exportMessageTypes.value = exportMessageTypeValues.slice()
    exportFormat.value = 'html'
    exportOutputMode.value = 'zip'
    exportDirectoryLayout.value = ''
    exportResetBaseline.value = false
    exportBaselineStatus.value = exportFolder.value ? 'auto' : 'unknown'
    exportHtmlPageSize.value = 1000
    exportTranscribeVoice.value = false
    exportDownloadRemoteMedia.value = false
    exportExtractImageKeys.value = false
    const openedLabelId = String(options?.labelId || '').trim()
    modalOpenedWithLabelId = Boolean(openedLabelId)
    selectionMutationSeq = 0
    const defaultListTab = selectedContact.value?.username ? 'current' : 'all'
    exportScope.value = 'selected'
    exportListTab.value = defaultListTab
    if (!modalOpenedWithLabelId) {
      selectExportFilteredContacts(defaultListTab)
    }
    loadExportTargets({ selectFiltered: !modalOpenedWithLabelId })
    loadExportContactLabels()
    if (openedLabelId) {
      selectExportLabel(openedLabelId)
    }
    if (exportJob.value) startExportPolling()
  }

  const closeExportModal = () => {
    panelEpoch += 1
    abortExportLabelRequests()
    stopExportPolling()
    folderPicker.value = null
    exportModalOpen.value = false
    exportError.value = ''
    exportQueuedNotice.value = ''
  }

  const consumePendingExportLabel = (accountValue) => {
    const account = String(accountValue || '').trim()
    if (!process.client || !account || typeof window === 'undefined') return
    let targetLabelId = ''
    try {
      const raw = window.sessionStorage?.getItem('xwechat:pending-export-label')
      if (raw) {
        const parsed = JSON.parse(raw)
        if (parsed && String(parsed.account || '').trim() === account && String(parsed.labelId || '').trim()) {
          targetLabelId = String(parsed.labelId).trim()
          window.sessionStorage.removeItem('xwechat:pending-export-label')
        }
      }
    } catch {
      // Ignore unavailable storage in restricted test runtimes.
    }
    if (!targetLabelId && typeof window.location?.search === 'string' && window.location.search.includes('exportLabel=')) {
      const params = new URLSearchParams(window.location.search)
      const qAccount = String(params.get('account') || '').trim()
      const qLabel = String(params.get('exportLabel') || '').trim()
      if (qLabel && (!qAccount || qAccount === account)) {
        targetLabelId = qLabel
      }
    }
    if (targetLabelId) {
      openExportModal({ labelId: targetLabelId })
    }
  }

  watch(selectedAccount, (nextAccount) => {
    stopBrowserSave()
    browserFolderTarget.value = null
    autoSaveAttemptedFor = ''
    exportCancelRequested.value = false
    pendingCreate = null
    isExportCreating.value = false
    resetExportFolderSelection()
    resetExportLabelState()
    exportContactLabels.value = []
    exportContactLabelsError.value = ''
    closeExportModal()
    exportJob.value = null
    exportTargetsLoaded.value = false
    exportTargetsLoading.value = false
    exportTargetContacts.value = []
    exportSelectedUsernames.value = []
    exportInitialSelectedUsername.value = ''
    consumePendingExportLabel(nextAccount)
  }, { flush: 'sync' })
  consumePendingExportLabel(selectedAccount.value)
  onScopeDispose(() => {
    panelEpoch += 1
    abortExportLabelRequests()
    stopBrowserSave()
    stopExportPolling()
  })
  watch(privacyMode, enabled => {
    if (!enabled || !activeBrowserSave?.unredacted) return
    stopBrowserSave()
    exportSaveState.value = 'error'
    exportSaveError.value = '已停止保存：隐私模式下不能保存未脱敏的导出。'
  }, { flush: 'sync' })

  const resetExportFolderSelection = () => {
    exportFolder.value = ''
    exportFolderHandle.value = null
    exportBaselineStatus.value = 'unknown'
    exportResetBaseline.value = false
    resetExportSaveFeedback()
  }
  const clearExportFolderSelection = () => {
    if (!exportFolderSelectionBusy.value) resetExportFolderSelection()
  }

  watch(exportScope, (scope, previousScope) => {
    if (scope !== 'selected' || previousScope === 'selected') return
    if (exportSelectedUsernames.value.length > 0) return
    selectExportFilteredContacts(exportListTab.value)
  })

  watch(
    () => ({
      exportId: String(exportJob.value?.exportId || ''),
      status: String(exportJob.value?.status || ''),
      selecting: !!folderPicker.value,
    }),
    async ({ exportId, status, selecting }) => {
      if (status !== 'queued' && status !== 'running') {
        exportCancelRequested.value = false
      }
      if (!process.client || status !== 'done' || !exportId || selecting) return
      if (!hasWebExportFolder.value) return
      if (autoSaveAttemptedFor === exportId) return
      if (exportSaveBusy.value) return
      await saveExportToSelectedFolder({ auto: true })
    }
  )

  const startChatExport = async (options = {}) => {
    if (pendingCreate || folderPicker.value || exportSaveBusy.value) return
    exportError.value = ''
    exportQueuedNotice.value = ''
    exportCancelRequested.value = false
    const background = options.background === true
    const account = selectedAccount.value
    const epoch = panelEpoch
    if (!account) {
      exportError.value = '未选择账号'
      return
    }

    const format = exportFormat.value
    const outputMode = exportOutputMode.value
    const directoryLayout = exportDirectoryLayout.value
    const folderMode = outputMode === 'folder'
    const privacy = !!privacyMode.value
    const folderName = folderMode ? exportFolderNamePreview.value : null
    const desktop = isDesktopExportRuntime()
    const nativeFolderJob = background && folderMode && desktop
    const selected = exportFolderHandle.value
    if (background && folderMode && !desktop && !supportsBackgroundFolderExport()) {
      exportError.value = '后台导出目前仅支持 ZIP 全量。'
      return
    }
    if (nativeFolderJob && exportResetBaseline.value) {
      exportError.value = '重置基线需要立即更新，不能加入桌面后台队列。请选择「开始更新」或取消重置。'
      return
    }
    const zipOnly = isZipOnlyChatExportFormat(format)
    if (zipOnly && outputMode !== 'zip') {
      exportError.value = '当前格式仅支持 ZIP 全量导出，请更改输出方式。'
      return
    }

    const requestedRepairUsernames = Array.isArray(options?.repairUsernames)
      ? options.repairUsernames.map((item) => String(item || '').trim()).filter(Boolean)
      : []
    const requestedMediaRecheckUsernames = Array.isArray(options?.recheckUsernames)
      ? options.recheckUsernames.map((item) => String(item || '').trim()).filter(Boolean)
      : []
    const requestedActionUsernames = requestedRepairUsernames.length
      ? requestedRepairUsernames
      : requestedMediaRecheckUsernames
    let scope = requestedActionUsernames.length ? 'selected' : exportScope.value
    let usernames = []
    if (requestedActionUsernames.length) {
      usernames = [...new Set(requestedActionUsernames)]
    } else if (scope === 'current') {
      scope = 'selected'
      if (selectedContact.value?.username) {
        usernames = [selectedContact.value.username]
      }
    } else if (scope === 'selected') {
      usernames = Array.isArray(exportSelectedUsernames.value) ? exportSelectedUsernames.value.filter(Boolean) : []
    } else if (scope !== 'all' && scope !== 'groups' && scope !== 'singles') {
      scope = 'selected'
      usernames = Array.isArray(exportSelectedUsernames.value) ? exportSelectedUsernames.value.filter(Boolean) : []
    }

    if (scope === 'selected' && (!usernames || usernames.length === 0)) {
      exportError.value = '请选择至少一个会话'
      return
    }
    const labelCtx = !requestedActionUsernames.length && scope === 'selected'
      ? exportActiveLabelContext.value
      : null
    if (
      !requestedActionUsernames.length
      && exportSelectedLabelId.value
      && ['loading', 'incomplete', 'unsupported_schema', 'read_failed'].includes(exportLabelStatus.value)
    ) {
      exportError.value = exportLabelError.value || '当前标签成员预览未完整加载或不可用，请重新预览或清除标签筛选。'
      return
    }
    if (labelCtx && !labelCtx.complete) {
      exportError.value = '标签成员列表未完整加载，请重新预览后再导出。'
      return
    }

    const desktopFolder = desktop ? String(exportFolder.value || '').trim() : ''
    const hasWebFolder = !desktop && !!selected
    if ((!background || folderMode) && !desktopFolder && !hasWebFolder) {
      exportError.value = '请先选择导出目录'
      return
    }

    const startTime = toUnixSeconds(exportStartLocal.value)
    const endTime = toUnixSeconds(exportEndLocal.value)
    if (startTime && endTime && startTime > endTime) {
      exportError.value = '时间范围不合法：开始时间不能晚于结束时间'
      return
    }

    const messageTypes = Array.isArray(exportMessageTypes.value) ? exportMessageTypes.value.filter(Boolean) : []
    if (messageTypes.length === 0) {
      exportError.value = '请至少勾选一个消息类型'
      return
    }

    const selectedTypeSet = new Set(messageTypes.map((item) => String(item || '').trim()))
    const mediaKindSet = new Set()
    if (selectedTypeSet.has('chatHistory')) {
      mediaKindSet.add('image')
      mediaKindSet.add('emoji')
      mediaKindSet.add('video')
      mediaKindSet.add('video_thumb')
      mediaKindSet.add('voice')
      mediaKindSet.add('file')
    }
    if (selectedTypeSet.has('image') || selectedTypeSet.has('link')) mediaKindSet.add('image')
    if (selectedTypeSet.has('emoji')) mediaKindSet.add('emoji')
    if (selectedTypeSet.has('video')) {
      mediaKindSet.add('video')
      mediaKindSet.add('video_thumb')
    }
    if (selectedTypeSet.has('voice')) mediaKindSet.add('voice')
    if (selectedTypeSet.has('file')) mediaKindSet.add('file')

    const mediaKinds = Array.from(mediaKindSet)
    const includeMedia = !privacy && mediaKinds.length > 0
    const transcribeVoice = !privacy && selectedTypeSet.has('voice') && !!exportTranscribeVoice.value
    const downloadRemoteMedia = format === 'html' && !!exportDownloadRemoteMedia.value && !privacy
    const extractImageKeys = !zipOnly && includeMedia && mediaKindSet.has('image') && !!exportExtractImageKeys.value
    if (background && (transcribeVoice || downloadRemoteMedia || extractImageKeys)) {
      exportError.value = '后台导出只能使用已有的本地数据。请取消勾选语音转写、远程缩略图或获取图片密钥。'
      return
    }

    const creation = {}
    pendingCreate = creation
    isExportCreating.value = true
    try {
      let baseline = null
      let baselineSha256 = null
      let missingFiles = []
      if (folderMode && !desktop) {
        const root = await getBrowserChatExportRoot({ create: false, selected, account, folderName })
        if (root) {
          await assertNoPendingBrowserIncrement(root)
          const current = await readBaselineFromRoot(root)
          baseline = current.baseline
          if (baseline?.invalid) throw new Error('无法读取增量基线。请选择正确的目录。')
          if (!current.file && await browserDirectoryHasEntries(root)) {
            throw new Error('目标增量目录非空但缺少基线，请选择新目录；为保护用户文件，不能在原目录直接重建。')
          }
          if (current.file) {
            baselineSha256 = await sha256Bytes(await current.file.arrayBuffer())
            missingFiles = await findMissingBrowserManagedFiles(root, baseline)
          }
        }
        if (panelEpoch !== epoch || privacyMode.value !== privacy) return
        exportBaselineStatus.value = baseline ? (missingFiles.length ? 'repair' : 'ready') : 'new'
      }
      if (transcribeVoice) {
        const status = await api.getVoiceTranscriptionStatus()
        if (!status?.available) {
          throw new Error(String(status?.reason || '本地语音模型当前不可用，请检查模型配置。'))
        }
      }
      if (panelEpoch !== epoch || !!privacyMode.value !== privacy) return
      const response = await api.createChatExport({
        account,
        source: 'auto',
        scope,
        usernames,
        format,
        start_time: startTime,
        end_time: endTime,
        include_hidden: labelCtx
          ? !!labelCtx.includeHidden
          : (scope === 'all' || scope === 'groups' || scope === 'singles'),
        include_official: labelCtx ? !!labelCtx.includeOfficial : false,
        message_types: messageTypes,
        include_media: includeMedia,
        media_kinds: mediaKinds,
        download_remote_media: downloadRemoteMedia,
        allow_process_key_extract: extractImageKeys,
        html_page_size: Math.max(0, Math.floor(Number(exportHtmlPageSize.value || 1000))),
        output_dir: (!background || nativeFolderJob) && desktop ? desktopFolder : null,
        privacy_mode: privacy,
        file_name: folderMode ? null : (exportFileName.value || null),
        transcribe_voice: transcribeVoice,
        output_mode: outputMode,
        ...(format !== 'weclone_csv' && directoryLayout ? { directory_layout: directoryLayout } : {}),
        folder_name: folderName,
        baseline: folderMode ? baseline : null,
        missing_files: folderMode ? missingFiles : [],
        reset_baseline: folderMode && !!exportResetBaseline.value,
        repair_usernames: requestedRepairUsernames,
        recheck_media: !!options?.recheckMedia,
        ...(background ? { background: true } : {}),
        ...(background && folderMode && !desktop ? { baseline_sha256: baselineSha256 } : {}),
        ...(labelCtx
          ? {
              label_id: labelCtx.labelId,
              label_preview_version: labelCtx.labelPreviewVersion,
              label_selection_mode: labelCtx.selectionMode,
              label_filter_query: labelCtx.filterQuery || null,
              label_chat_type: labelCtx.chatType || 'all',
              label_preview_complete: true,
            }
          : {}),
      })

      if (selectedAccount.value !== account || panelEpoch !== epoch) return
      if (background) {
        if (response?.status !== 'success' || !response.job?.exportId || response.job.background !== true
          || response.job.account !== account) {
          throw new Error('未收到当前账号的后台任务回执，请在「聊天导出任务」中核对是否已创建。')
        }
        if (nativeFolderJob) {
          exportQueuedNotice.value = '已加入后台队列。任务会直接更新所选目录，可在「更多 → 导出任务」查看进度。'
        } else if (folderMode) {
          exportQueuedNotice.value = '已加入后台队列。准备好后，在「更多 → 导出任务」选择原目录并保存。'
        } else {
          exportQueuedNotice.value = '已加入后台队列。可关闭此窗口，在「更多 → 导出任务」查看进度和下载。'
        }
        return
      }
      if (response?.status !== 'success') throw new Error('即时导出创建回执无效，任务状态未确认。')
      const job = checkImmediateJob(response.job, { account, options: { privacyMode: privacy, outputMode } })
      // A reopened panel or a rejected create request still belongs to the previous save.
      resetExportSaveFeedback()
      browserFolderTarget.value = folderMode && !desktop ? { exportId: job.exportId, selected, account, folderName, baselineSha256 } : null
      exportJob.value = job
      startExportPolling()
    } catch (error) {
      if (panelEpoch === epoch) exportError.value = error?.message || '创建导出任务失败'
    } finally {
      if (pendingCreate === creation) {
        pendingCreate = null
        isExportCreating.value = false
      }
    }
  }

  const cancelCurrentExport = async () => {
    const job = exportJob.value
    if (!job || !inProgress(job) || exportCancelRequested.value) return
    const { exportId } = job
    const account = selectedAccount.value
    const epoch = panelEpoch
    const isCurrent = () => panelEpoch === epoch && selectedAccount.value === account
      && exportJob.value?.exportId === exportId && inProgress(exportJob.value)

    exportError.value = ''
    exportCancelRequested.value = true
    try {
      const receipt = await api.cancelChatExport(exportId)
      if (!isCurrent()) return
      if (receipt?.status !== 'success') throw new Error('未收到有效的导出取消回执。')
      const response = await api.getChatExport(exportId)
      if (!isCurrent()) return
      if (response?.status !== 'success') throw new Error('无法确认当前导出任务的取消状态。')
      exportJob.value = checkImmediateJob(response.job, job)
      if (!inProgress(exportJob.value)) stopExportPolling()
    } catch (error) {
      if (!isCurrent()) return
      exportCancelRequested.value = false
      exportError.value = error?.message || '取消导出失败'
    }
  }

  const repairIncrementalConversations = async () => {
    const usernames = (Array.isArray(exportJob.value?.repairCandidates) ? exportJob.value.repairCandidates : [])
      .map((item) => String(item?.username || '').trim())
      .filter(Boolean)
    if (!usernames.length) return
    await startChatExport({ repairUsernames: usernames })
  }

  const recheckIncrementalMedia = async () => {
    const usernames = (Array.isArray(exportJob.value?.unresolvedMedia?.conversations)
      ? exportJob.value.unresolvedMedia.conversations
      : [])
      .map((item) => String(item?.username || '').trim())
      .filter(Boolean)
    if (!usernames.length) return
    await startChatExport({
      recheckMedia: true,
      recheckUsernames: [...new Set(usernames)]
    })
  }

  const exportVerifiedScheduleBaseline = computed(() => {
    const job = exportJob.value
    if (!job || job.status !== 'done' || job.options?.outputMode !== 'folder') return null
    const folderPath = String(job.folderPath || '').trim()
    if (!folderPath) return null
    const usernames = normalizeExportSelectedUsernames(job.options?.usernames)
    if (!usernames.length) return null
    return {
      account: String(job.account || selectedAccount.value || '').trim(),
      sourceExportId: String(job.exportId || '').trim(),
      outputDir: folderPath,
      targetPath: folderPath,
      folderName: String(job.folderName || job.options?.folderName || exportFolderNamePreview.value || '').trim(),
      usernames,
      format: String(job.options?.format || exportFormat.value || 'html'),
      startTime: job.options?.startTime ?? null,
      endTime: job.options?.endTime ?? null,
      messageTypes: Array.isArray(job.options?.messageTypes) ? job.options.messageTypes : [],
      includeMedia: job.options?.includeMedia !== false,
      mediaKinds: Array.isArray(job.options?.mediaKinds) ? job.options.mediaKinds : [],
      htmlPageSize: Number(job.options?.htmlPageSize ?? 1000),
      privacyMode: !!job.options?.privacyMode,
      directoryLayout: job.options?.directoryLayout ?? null,
    }
  })

  const exportScheduleSaving = ref(false)
  const exportScheduleNotice = ref('')
  const exportScheduleError = ref('')

  const createScheduleFromVerifiedBaseline = async (scheduleTime) => {
    const draft = exportVerifiedScheduleBaseline.value
    exportScheduleError.value = ''
    exportScheduleNotice.value = ''
    if (!draft) {
      exportScheduleError.value = '请先完成一次本地桌面增量目录导出并验证基线。'
      return null
    }
    const cleanTime = String(scheduleTime || '').trim()
    if (!/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(cleanTime)) {
      exportScheduleError.value = '请选择有效的本地时间（HH:MM）。'
      return null
    }
    if (typeof api?.createChatExportSchedule !== 'function') {
      exportScheduleError.value = '当前客户端不支持定时增量导出接口。'
      return null
    }
    exportScheduleSaving.value = true
    try {
      const response = await api.createChatExportSchedule({
        account: draft.account,
        source_export_id: draft.sourceExportId || null,
        output_dir: draft.outputDir,
        folder_name: draft.folderName || null,
        usernames: draft.usernames,
        format: draft.format,
        start_time: draft.startTime,
        end_time: draft.endTime,
        message_types: draft.messageTypes,
        include_media: draft.includeMedia,
        media_kinds: draft.mediaKinds,
        html_page_size: draft.htmlPageSize,
        privacy_mode: draft.privacyMode,
        directory_layout: draft.directoryLayout,
        schedule_time: cleanTime,
        enabled: true,
      })
      exportScheduleNotice.value = `已保存每日 ${cleanTime} 定时增量导出计划（固定 ${draft.usernames.length} 个会话，仅桌面应用运行时执行）。`
      return response
    } catch (error) {
      exportScheduleError.value = error?.message || '保存定时增量导出计划失败。'
      return null
    } finally {
      exportScheduleSaving.value = false
    }
  }

  return {
    selectedAccount,
    exportModalOpen,
    isExportCreating,
    exportError,
    exportQueuedNotice,
    exportScope,
    exportFormat,
    exportOutputMode,
    exportDirectoryLayout,
    exportResetBaseline,
    exportBaselineStatus,
    exportFolderNamePreview,
    isIncrementalFolderMode,
    exportHtmlPageSize,
    exportTranscribeVoice,
    exportDownloadRemoteMedia,
    exportExtractImageKeys,
    exportMessageTypeOptions,
    exportMessageTypes,
    areAllExportMessageTypesSelected,
    toggleAllExportMessageTypes,
    exportStartLocal,
    exportEndLocal,
    exportFileName,
    exportFolder,
    exportFolderHandle,
    exportFolderSelectionBusy,
    exportSaveBusy,
    exportSaveMsg,
    exportSaveError,
    exportWriteFailure,
    exportSaveState,
    exportFolderConfirmOnly,
    exportSaveProgressText,
    exportBackendZipPath,
    exportCancelRequested,
    exportSearchQuery,
    exportListTab,
    exportSelectedUsernames,
    exportInitialSelectedUsername,
    exportTargetContacts,
    exportFinalSelectedContacts,
    exportPreselectedOutsideLabel,
    exportIncludeHidden,
    exportIncludeOfficial,
    exportContactLabels,
    exportContactLabelsLoading,
    exportContactLabelsError,
    exportSelectedLabelId,
    exportLabelStatus,
    exportLabelError,
    exportLabelPreview,
    exportActiveLabelContext,
    exportVerifiedScheduleBaseline,
    exportScheduleSaving,
    exportScheduleNotice,
    exportScheduleError,
    createScheduleFromVerifiedBaseline,
    areExportFilteredContactsAllSelected,
    exportJob,
    exportOverallPercent,
    exportCurrentPercent,
    exportTargetsLoading,
    exportTargetsLoaded,
    exportTargetsError,
    exportFilteredContacts,
    exportContactCounts,
    toggleExportFilteredContactsSelection,
    onExportListScopeChange,
    onExportBatchScopeClick,
    onExportCustomScopeClick,
    onExportListTabClick,
    isExportContactSelected,
    toggleExportContactSelection,
    removeExportSelectedUsername,
    loadExportContactLabels,
    selectExportLabel,
    applyExportLabelReplace,
    applyExportLabelAdd,
    clearExportLabelFilter,
    applySavedChatSetSelection,
    hasWebExportFolder,
    chooseExportFolder,
    clearExportFolderSelection,
    getExportDownloadUrl,
    saveExportToSelectedFolder,
    openExportModal,
    closeExportModal,
    startChatExport,
    repairIncrementalConversations,
    recheckIncrementalMedia,
    cancelCurrentExport,
    stopExportPolling
  }
}
