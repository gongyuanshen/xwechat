import { flushPromises, mount } from '@vue/test-utils'
import { nextTick, reactive } from 'vue'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import NotificationSettings from '~/components/NotificationSettings.vue'

const stores = vi.hoisted(() => ({}))
vi.mock('~/stores/chatAccounts', () => ({ useChatAccountsStore: () => stores.accounts }))
vi.mock('~/stores/privacy', () => ({ usePrivacyStore: () => stores.privacy }))

const defaultSounds = () => ({
  groupMention: { preset: 'system', filePath: '' },
  keywordMatch: { preset: 'system', filePath: '' },
  pendingApproval: { preset: 'system', filePath: '' },
})
const defaultSoundStatuses = () => ({
  groupMention: { status: 'ok', code: 'OK', warning: '', fallbackToSystem: false },
  keywordMatch: { status: 'ok', code: 'OK', warning: '', fallbackToSystem: false },
  pendingApproval: { status: 'ok', code: 'OK', warning: '', fallbackToSystem: false },
})
const settings = (account, changes = {}) => {
  const baseSounds = defaultSounds()
  const mergedSounds = changes.sounds && typeof changes.sounds === 'object' && !Array.isArray(changes.sounds)
    ? {
        groupMention: { ...baseSounds.groupMention, ...(changes.sounds.groupMention || {}) },
        keywordMatch: { ...baseSounds.keywordMatch, ...(changes.sounds.keywordMatch || {}) },
        pendingApproval: { ...baseSounds.pendingApproval, ...(changes.sounds.pendingApproval || {}) },
      }
    : (Object.hasOwn(changes, 'sounds') ? changes.sounds : baseSounds)
  return {
    account, usesLegacyFilter: false, enabled: true, muted: false,
    mode: 'whitelist', whitelist: [], blacklist: [], keywordRules: [], groupOnlyAtMe: false,
    quietHoursEnabled: false, quietHoursStart: '23:00', quietHoursEnd: '08:00',
    hideBodyInBlurMode: true, style: 'popup', popupPosition: 'top-right', popupDurationMs: 5000,
    soundStatuses: defaultSoundStatuses(),
    ...changes,
    sounds: mergedSounds,
  }
}
const sessions = account => ({ status: 'success', account, sessions: [
  { username: account + '-peer', name: account + ' friend', isGroup: false },
  { username: account + '@chatroom', name: account + ' group', isGroup: true },
] })
let wrapper, desktop, api, listener, soundWarningListener
const byId = id => wrapper.find('[data-testid="' + id + '"]')
const start = async () => {
  wrapper = mount(NotificationSettings, {
    props: { isDesktopEnv: true, api },
    global: { stubs: { ErrorNotice: { props: ['message'], template: '<p>{{ message }}</p>' } } },
  })
  await flushPromises()
}

beforeEach(() => {
  vi.stubGlobal('process', { ...process, client: true })
  stores.accounts = reactive({ loaded: true, accounts: ['a', 'b'], selectedAccount: 'a' })
  stores.privacy = reactive({ privacyMode: false })
  api = { listChatSessions: vi.fn(async ({ account }) => sessions(account)) }
  desktop = window.wechatDesktop = {
    getNotificationSettings: vi.fn(async account => settings(account)),
    setNotificationSettings: vi.fn(async (account, patch) => settings(account, patch)),
    chooseNotificationSoundFile: vi.fn(async () => ({ canceled: true })),
    previewNotificationSound: vi.fn(async ({ rule, sound }) => ({
      played: true, silenced: false, silenceReason: '', rule, mode: sound?.preset === 'system' ? 'system' : 'preset',
      preset: sound?.preset || 'system', fallbackUsed: false, warning: '', code: 'OK',
    })),
    onNotificationSoundWarning: vi.fn(fn => { soundWarningListener = fn; return () => { soundWarningListener = null } }),
    onSettingsChanged: vi.fn(fn => { listener = fn; return () => { listener = null } }),
  }
})
afterEach(() => {
  wrapper?.unmount()
  delete window.wechatDesktop
  vi.unstubAllGlobals()
})

it('does not show an inherited list or query contacts until an explicit import or fresh mode', async () => {
  desktop.getNotificationSettings.mockResolvedValue(settings('a', { usesLegacyFilter: true }))
  desktop.setNotificationSettings.mockResolvedValue(settings('a', { whitelist: ['a-peer'] }))
  await start()
  expect(byId('notif-import-legacy').exists()).toBe(true)
  expect(byId('notification-contact-picker').exists()).toBe(false)
  expect(api.listChatSessions).not.toHaveBeenCalled()
  await byId('notif-import-legacy').trigger('click')
  await flushPromises()
  expect(desktop.setNotificationSettings).toHaveBeenCalledWith('a', { importLegacyFilter: true })
  expect(byId('ncp-selected-column').text()).toContain('a friend')
  expect(byId('ncp-available-column').text()).toContain('a group')
  stores.privacy.privacyMode = true
  await nextTick()
  expect(byId('ncp-selected-column').find('.privacy-blur').exists()).toBe(true)
  expect(byId('ncp-available-column').find('.privacy-blur').exists()).toBe(true)
})

it('cancels an old account list and clears typed IDs before loading the next account', async () => {
  let finish
  api.listChatSessions.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
  await start()
  const { signal } = api.listChatSessions.mock.calls[0][0]
  await byId('ncp-manual-input').setValue('a-only')
  stores.accounts.selectedAccount = 'b'
  await flushPromises()
  expect(signal.aborted).toBe(true)
  finish(sessions('a'))
  await flushPromises()
  expect(byId('ncp-manual-input').element.value).toBe('')
  expect(wrapper.text()).not.toContain('a friend')
  await byId('ncp-filter-group').trigger('click')
  await byId('ncp-available-item').trigger('click')
  await flushPromises()
  expect(desktop.setNotificationSettings).toHaveBeenCalledWith('b', { whitelist: ['b@chatroom'] })
  expect(byId('ncp-selected-column').text()).toContain('b group')
  listener({ notificationsMuted: true })
  await nextTick()
  expect(byId('notif-muted-banner').exists()).toBe(true)
})

it('discards late settings and save receipts, including after returning to the same account', async () => {
  let finishSave, finishRead
  desktop.setNotificationSettings.mockImplementationOnce(() => new Promise(resolve => { finishSave = resolve }))
  await start()
  await byId('ncp-available-item').trigger('click')
  desktop.getNotificationSettings.mockImplementationOnce(() => new Promise(resolve => { finishRead = resolve }))
  stores.accounts.selectedAccount = 'b'
  await nextTick()
  expect(byId('notification-contact-picker').exists()).toBe(false)
  stores.accounts.selectedAccount = 'a'
  await flushPromises()
  finishRead(settings('b', { whitelist: ['late-b'] }))
  finishSave(settings('a', { whitelist: ['stale-a'] }))
  listener({ notifications: settings('b', { whitelist: ['foreign-b'] }) })
  await flushPromises()
  expect(wrapper.text()).not.toMatch(/late-b|stale-a|foreign-b/)
  expect(byId('ncp-selected-empty').exists()).toBe(true)
  expect(byId('notif-mode-all').element.disabled).toBe(false)
})

it('rejects mismatched account data, malformed lists and invalid settings rather than showing empty results', async () => {
  api.listChatSessions.mockResolvedValueOnce(sessions('b')).mockResolvedValueOnce({ ...sessions('a'), sessions: [{}] })
  await start()
  expect(byId('ncp-load-error').text()).toContain('账号')
  expect(wrapper.text()).not.toContain('b friend')
  await byId('ncp-retry-btn').trigger('click')
  await flushPromises()
  expect(byId('ncp-load-error').text()).toContain('标识')
  desktop.getNotificationSettings.mockResolvedValueOnce(settings('b', { whitelist: null }))
  stores.accounts.selectedAccount = 'b'
  await flushPromises()
  expect(byId('notif-load-error').exists()).toBe(true)
  expect(byId('notification-contact-picker').exists()).toBe(false)
})

it('keeps the typed ID and the last confirmed filter until a failed write is retried', async () => {
  desktop.setNotificationSettings.mockRejectedValueOnce(new Error('write failed'))
  await start()
  const input = byId('ncp-manual-input')
  await input.setValue('my-contact')
  await byId('ncp-manual-add-btn').trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain('write failed')
  expect(input.element.value).toBe('my-contact')
  expect(byId('ncp-selected-empty').exists()).toBe(true)
  expect(desktop.setNotificationSettings).toHaveBeenCalledTimes(1)
  await byId('ncp-manual-add-btn').trigger('click')
  await flushPromises()
  expect(byId('ncp-selected-column').text()).toContain('my-contact')
  expect(input.element.value).toBe('')
  expect(wrapper.text()).not.toContain('write failed')
})

it('does not display a rejected notification style as saved', async () => {
  desktop.setNotificationSettings.mockRejectedValueOnce(new Error('style rejected'))
  await start()
  await byId('notif-style-select').setValue('native')
  await flushPromises()
  expect(wrapper.text()).toContain('style rejected')
  expect(byId('notif-style-select').element.value).toBe('popup')
})

it('does not choose the first account or allow list changes before account validation', async () => {
  stores.accounts.loaded = false
  await start()
  expect(desktop.getNotificationSettings).toHaveBeenCalledWith('')
  expect(api.listChatSessions).not.toHaveBeenCalled()
  expect(byId('notif-mode-all').element.disabled).toBe(true)
  expect(byId('notification-contact-picker').exists()).toBe(false)
})

it('previews unsaved keywords locally, saves only the chosen session, and drops a late sample on account change', async () => {
  desktop.getNotificationSettings.mockImplementation(async account => settings(account, { mode: 'all' }))
  desktop.previewNotificationKeywords = vi.fn(async () => '[有人@我] [关键词：交付、清单] 合成来信')
  await start()
  await wrapper.findAll('button').find(node => node.text().includes('会话关键词')).trigger('click')
  await flushPromises()
  await wrapper.get('[data-username="a@chatroom"]').trigger('click')
  await wrapper.get('textarea[aria-label="会话关键词"]').setValue('交付\n清单')
  await wrapper.get('input[aria-label="样例来信"]').setValue('合成来信')
  await wrapper.get('fieldset input[type="checkbox"]').setValue(true)
  const action = label => wrapper.findAll('button').find(node => node.text() === label).trigger('click')
  await action('预览提醒')
  await flushPromises()
  expect(wrapper.text()).toContain('有人@我')
  expect(desktop.setNotificationSettings).not.toHaveBeenCalled()
  expect(desktop.previewNotificationKeywords).toHaveBeenCalledWith({
    account: 'a', username: 'a@chatroom', sample: '合成来信', mention: true, keywords: ['交付', '清单'] })
  await action('保存关键词')
  await flushPromises()
  expect(desktop.setNotificationSettings).toHaveBeenCalledWith('a', { keywordRules: [{ username: 'a@chatroom', keywords: ['交付', '清单'] }] })
  let finish
  desktop.previewNotificationKeywords.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
  await action('预览提醒')
  stores.accounts.selectedAccount = 'b'
  await flushPromises()
  finish('旧账号内容')
  await flushPromises()
  expect(wrapper.text()).not.toContain('旧账号内容')
  expect(wrapper.find('textarea[aria-label="会话关键词"]').exists()).toBe(false)
})

it('collapses internal consecutive whitespace and deduplicates keywords before preview and save', async () => {
  desktop.getNotificationSettings.mockImplementation(async account => settings(account, { mode: 'all' }))
  desktop.previewNotificationKeywords = vi.fn(async () => '[关键词：项目 交付] 项目 交付')
  await start()
  await wrapper.findAll('button').find(node => node.text().includes('会话关键词')).trigger('click')
  await flushPromises()
  await wrapper.get('[data-username="a-peer"]').trigger('click')
  await wrapper.get('textarea[aria-label="会话关键词"]').setValue('  项目   交付  \n项目 交付\n急件\u3000\u3000确认')
  await wrapper.get('input[aria-label="样例来信"]').setValue('项目  交付')
  const action = label => wrapper.findAll('button').find(node => node.text() === label).trigger('click')
  await action('预览提醒')
  await flushPromises()
  expect(desktop.previewNotificationKeywords).toHaveBeenCalledWith({
    account: 'a', username: 'a-peer', sample: '项目  交付', mention: false, keywords: ['项目 交付', '急件 确认'],
  })
  await action('保存关键词')
  await flushPromises()
  expect(desktop.setNotificationSettings).toHaveBeenCalledWith('a', {
    keywordRules: [{ username: 'a-peer', keywords: ['项目 交付', '急件 确认'] }],
  })
})

it('configures per-rule preset and custom local audio files, previews locally, and resets on picker cancel', async () => {
  let currentSounds = defaultSounds()
  desktop.getNotificationSettings.mockImplementation(async account => settings(account, { sounds: currentSounds }))
  desktop.setNotificationSettings.mockImplementation(async (account, patch) => {
    if (patch.sounds) {
      currentSounds = {
        ...currentSounds,
        ...Object.fromEntries(Object.entries(patch.sounds).map(([k, v]) => [k, { ...currentSounds[k], ...v }])),
      }
    }
    return settings(account, { ...patch, sounds: currentSounds })
  })
  await start()

  expect(byId('notif-sounds-section').exists()).toBe(true)
  expect(byId('notif-sound-row-groupMention').text()).toContain('普通群提及')
  expect(byId('notif-sound-row-keywordMatch').text()).toContain('会话关键词命中')
  expect(byId('notif-sound-row-pendingApproval').text()).toContain('待审批自动回复')

  // Select distinct built-in presets for keywordMatch & pendingApproval
  await byId('notif-sound-select-keywordMatch').setValue('ping')
  await flushPromises()
  expect(desktop.setNotificationSettings).toHaveBeenCalledWith('a', {
    sounds: { keywordMatch: { preset: 'ping', filePath: '' } },
  })

  await byId('notif-sound-select-pendingApproval').setValue('urgent')
  await flushPromises()
  expect(desktop.setNotificationSettings).toHaveBeenCalledWith('a', {
    sounds: { pendingApproval: { preset: 'urgent', filePath: '' } },
  })

  // Selecting custom and canceling file picker restores previous preset cleanly
  desktop.chooseNotificationSoundFile.mockResolvedValueOnce({ canceled: true })
  await byId('notif-sound-select-groupMention').setValue('custom')
  await flushPromises()
  expect(byId('notif-sound-select-groupMention').element.value).toBe('system')

  // Choosing a valid local .wav file saves custom path and displays filename
  desktop.chooseNotificationSoundFile.mockResolvedValueOnce({
    canceled: false,
    filePath: 'C:\\sounds\\mention.wav',
    fileName: 'mention.wav',
    ext: '.wav',
    sizeBytes: 2048,
  })
  await byId('notif-sound-choose-groupMention').trigger('click')
  await flushPromises()
  expect(desktop.setNotificationSettings).toHaveBeenCalledWith('a', {
    sounds: { groupMention: { preset: 'custom', filePath: 'C:\\sounds\\mention.wav' } },
  })
  expect(byId('notif-sound-file-groupMention').text()).toContain('mention.wav')

  // Privacy mode blurs the full custom path
  stores.privacy.privacyMode = true
  await nextTick()
  expect(byId('notif-sound-file-groupMention').find('.privacy-blur').exists()).toBe(true)
  stores.privacy.privacyMode = false
  await nextTick()

  // Local preview button calls IPC with current rule config and displays confirmation
  await byId('notif-sound-preview-groupMention').trigger('click')
  await flushPromises()
  expect(desktop.previewNotificationSound).toHaveBeenCalledWith({
    account: 'a',
    rule: 'groupMention',
    sound: { preset: 'custom', filePath: 'C:\\sounds\\mention.wav' },
  })
  expect(byId('notif-sound-feedback-groupMention').text()).toContain('mention.wav')
})

it('shows explicit warnings for missing custom sound files, silenced preview, runtime fallback, and allows one-click reset', async () => {
  const brokenWarning = '自定义提示音文件不存在或已被删除（gone.wav），已回退为系统默认提示音'
  desktop.getNotificationSettings.mockResolvedValue(settings('a', {
    sounds: {
      groupMention: { preset: 'custom', filePath: 'C:\\sounds\\gone.wav' },
      keywordMatch: { preset: 'ping', filePath: '' },
      pendingApproval: { preset: 'urgent', filePath: '' },
    },
    soundStatuses: {
      ...defaultSoundStatuses(),
      groupMention: { status: 'missing', code: 'FILE_NOT_FOUND', warning: brokenWarning, fallbackToSystem: true },
    },
  }))
  await start()

  // Missing file warning shown immediately upon load
  expect(byId('notif-sound-warning-groupMention').exists()).toBe(true)
  expect(byId('notif-sound-warning-groupMention').text()).toContain(brokenWarning)

  // Silenced preview (mute / DND) shows silence feedback without claiming playback
  desktop.previewNotificationSound.mockResolvedValueOnce({
    played: false,
    silenced: true,
    silenceReason: 'quiet_hours',
    rule: 'keywordMatch',
    fallbackUsed: false,
    warning: '',
    message: '当前处于免打扰时段（23:00–08:00），已保持静默未播放试听音效。',
  })
  await byId('notif-sound-preview-keywordMatch').trigger('click')
  await flushPromises()
  expect(byId('notif-sound-feedback-keywordMatch').text()).toContain('免打扰时段')

  // Runtime warning event from desktop surfaces immediately on the affected rule
  soundWarningListener({
    rule: 'pendingApproval',
    warning: '自定义提示音文件无法读取（approval.ogg），已回退为系统默认提示音',
    fallbackToSystem: true,
  })
  await nextTick()
  expect(byId('notif-sound-warning-pendingApproval').text()).toContain('approval.ogg')

  // One-click reset switches broken rule back to system default and clears warning
  desktop.setNotificationSettings.mockResolvedValueOnce(settings('a', {
    sounds: {
      groupMention: { preset: 'system', filePath: '' },
      keywordMatch: { preset: 'ping', filePath: '' },
      pendingApproval: { preset: 'urgent', filePath: '' },
    },
  }))
  await byId('notif-sound-reset-groupMention').trigger('click')
  await flushPromises()
  expect(desktop.setNotificationSettings).toHaveBeenCalledWith('a', {
    sounds: { groupMention: { preset: 'system', filePath: '' } },
  })
  expect(byId('notif-sound-warning-groupMention').exists()).toBe(false)
})

it('rejects malformed sounds payload and drops late preview responses after switching accounts', async () => {
  desktop.getNotificationSettings.mockResolvedValueOnce(settings('a', {
    sounds: { groupMention: { preset: 'custom', filePath: 'C:\\bad.mp3' } },
  }))
  await start()
  expect(byId('notif-load-error').exists()).toBe(true)

  // Reload valid settings and verify stale preview response is discarded on account change
  desktop.getNotificationSettings.mockImplementation(async account => settings(account))
  await byId('notif-retry-load-btn').trigger('click')
  await flushPromises()

  let finishPreview
  desktop.previewNotificationSound.mockImplementationOnce(() => new Promise(resolve => { finishPreview = resolve }))
  await byId('notif-sound-preview-keywordMatch').trigger('click')
  stores.accounts.selectedAccount = 'b'
  await flushPromises()
  finishPreview({
    played: true,
    silenced: false,
    rule: 'keywordMatch',
    fallbackUsed: true,
    warning: '旧账号的过期警告',
  })
  await flushPromises()
  expect(wrapper.text()).not.toContain('旧账号的过期警告')
})
