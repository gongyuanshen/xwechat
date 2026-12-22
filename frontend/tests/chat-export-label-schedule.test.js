import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { computed, effectScope, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import ContactLabelFilterBar from '~/components/ContactLabelFilterBar.vue'
import ChatExportDialog from '~/components/chat/ChatExportDialog.vue'
import ChatExportJobs from '~/components/ChatExportJobs.vue'
import ChatExportSchedulePanel from '~/components/ChatExportSchedulePanel.vue'
import { useChatExport } from '~/composables/chat/useChatExport'
import { useApi } from '~/composables/useApi'
import { usePrivacyStore } from '~/stores/privacy'

const wrappers = []
const scopes = []
let originalClient

const errorNotice = { props: ['message'], template: '<div role="alert">{{ message }}</div>' }

const mountTracked = (component, options = {}) => {
  const wrapper = mount(component, {
    ...options,
    global: {
      ...(options.global || {}),
      stubs: { ErrorNotice: errorNotice, ...(options.global?.stubs || {}) },
    },
  })
  wrappers.push(wrapper)
  return wrapper
}

const make12MembersResponse = () => {
  const eligible = [
    { username: 'wxid_vip_01', displayName: '张三', name: '张三', isGroup: false, eligible: true, excludeReason: null, excludeReasonLabel: '' },
    { username: 'wxid_vip_02', displayName: '张三', name: '张三', isGroup: false, eligible: true, excludeReason: null, excludeReasonLabel: '' },
    { username: 'wxid_vip_03', displayName: '李四', name: '李四', isGroup: false, eligible: true, excludeReason: null, excludeReasonLabel: '' },
    { username: 'wxid_vip_04', displayName: '王五', name: '王五', isGroup: false, eligible: true, excludeReason: null, excludeReasonLabel: '' },
    { username: 'wxid_vip_05', displayName: '赵六', name: '赵六', isGroup: false, eligible: true, excludeReason: null, excludeReasonLabel: '' },
    { username: 'wxid_vip_06', displayName: '钱七', name: '钱七', isGroup: false, eligible: true, excludeReason: null, excludeReasonLabel: '' },
    { username: 'wxid_vip_07', displayName: '孙八', name: '孙八', isGroup: false, eligible: true, excludeReason: null, excludeReasonLabel: '' },
    { username: 'wxid_vip_08', displayName: '周九', name: '周九', isGroup: false, eligible: true, excludeReason: null, excludeReasonLabel: '' },
    { username: 'wxid_vip_09', displayName: '吴十', name: '吴十', isGroup: false, eligible: true, excludeReason: null, excludeReasonLabel: '' },
  ]
  const excluded = [
    { username: 'vip_room@chatroom', displayName: 'VIP群', name: 'VIP群', isGroup: true, eligible: false, excludeReason: 'group_chat', excludeReasonLabel: '群聊不参与按标签导出私聊' },
    { username: 'wxid_no_chat', displayName: '无聊天', name: '无聊天', isGroup: false, eligible: false, excludeReason: 'no_chat_history', excludeReasonLabel: '暂无可导出的本地私聊记录' },
    { username: 'gh_official', displayName: '服务号', name: '服务号', isGroup: false, eligible: false, excludeReason: 'official_account', excludeReasonLabel: '公众号（未包含公众号会话）' },
  ]
  return {
    members: [...eligible, ...excluded],
    eligible,
    excluded,
  }
}

beforeEach(() => {
  originalClient = process.client
  process.client = false
  vi.stubGlobal('useApiBase', () => '/api')
  vi.stubGlobal('useApi', useApi)
  for (const [name, value] of Object.entries({ computed, onBeforeUnmount, onMounted, watch })) {
    vi.stubGlobal(name, value)
  }
})

afterEach(() => {
  for (const wrapper of wrappers.splice(0)) wrapper.unmount()
  for (const scope of scopes.splice(0)) scope.stop()
  process.client = originalClient
  usePrivacyStore().privacyMode = false
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe('Item 17: ContactLabelFilterBar 联系人标签筛选栏', () => {
  it('区分 ok / empty_label / unsupported_schema / read_failed / 分页中断，并支持隐私模式与切号中止', async () => {
    const { members, eligible, excluded } = make12MembersResponse()
    const listContactLabels = vi.fn().mockResolvedValue({
      status: 'success',
      account: 'acct-a',
      labels: [
        { id: '1', name: 'VIP客户', sortOrder: 1 },
        { id: '2', name: '空标签', sortOrder: 2 },
        { id: '3', name: '异常结构标签', sortOrder: 3 },
        { id: '4', name: '读失败标签', sortOrder: 4 },
        { id: '5', name: '第二页失败标签', sortOrder: 5 },
      ],
    })
    const listContactLabelMembers = vi.fn(async ({ account, labelId, offset = 0 }) => {
      if (labelId === '1') {
        const page1 = offset === 0
        const slice = page1 ? members.slice(0, 6) : members.slice(6)
        return {
          status: 'success',
          account,
          label: { id: '1', name: 'VIP客户' },
          membershipStatus: 'ok',
          totalMembers: 12,
          eligibleTotal: 9,
          excludedTotal: 3,
          labelPreviewVersion: 'ver-12-members',
          snapshotGeneration: 'legacy',
          hasMore: page1,
          members: slice,
        }
      }
      if (labelId === '2') {
        return {
          status: 'success',
          account,
          label: { id: '2', name: '空标签' },
          membershipStatus: 'empty_label',
          totalMembers: 0,
          eligibleTotal: 0,
          excludedTotal: 0,
          labelPreviewVersion: 'ver-empty',
          snapshotGeneration: 'legacy',
          hasMore: false,
          members: [],
        }
      }
      if (labelId === '3') {
        throw Object.assign(new Error('contact 表缺少受支持的标签成员字段'), { status: 422, code: 'unsupported_schema' })
      }
      if (labelId === '4') {
        throw Object.assign(new Error('contact.db 读取失败'), { status: 500, code: 'read_failed' })
      }
      if (labelId === '5') {
        if (offset === 0) {
          return {
            status: 'success',
            account,
            label: { id: '5', name: '第二页失败标签' },
            membershipStatus: 'ok',
            totalMembers: 12,
            eligibleTotal: 9,
            excludedTotal: 3,
            labelPreviewVersion: 'ver-page2',
            snapshotGeneration: 'legacy',
            hasMore: true,
            members: members.slice(0, 5),
          }
        }
        throw Object.assign(new Error('第二页读取失败'), { status: 500, code: 'read_failed' })
      }
      return { members: [], hasMore: false }
    })

    vi.stubGlobal('useApi', () => ({ listContactLabels, listContactLabelMembers }))
    const wrapper = mountTracked(ContactLabelFilterBar, {
      props: { account: 'acct-a', privacyMode: false },
    })
    await flushPromises()

    // Select label 1 -> paginates 2 pages and emits full deduplicated 12 members & 9 eligible.
    await wrapper.get('select').setValue('1')
    await flushPromises()
    expect(wrapper.text()).toContain('共 12 位成员')
    expect(wrapper.text()).toContain('可导出私聊 9')
    expect(wrapper.text()).toContain('已排除 3')
    const filterEvents = wrapper.emitted('filter')
    const lastOk = filterEvents.at(-1)[0]
    expect(lastOk.status).toBe('ok')
    expect(lastOk.usernames).toHaveLength(12)
    expect(lastOk.eligibleUsernames).toEqual(eligible.map(m => m.username))
    expect(lastOk.excludedMembers).toHaveLength(excluded.length)

    // Emit export-label with exact verified payload.
    await wrapper.findAll('button').find(b => b.text().includes('按标签导出私聊')).trigger('click')
    const exportEv = wrapper.emitted('export-label')[0][0]
    expect(exportEv.labelId).toBe('1')
    expect(exportEv.usernames).toEqual(eligible.map(m => m.username))
    expect(exportEv.labelPreviewVersion).toBe('ver-12-members')

    // Empty label -> distinct empty_label status.
    await wrapper.get('select').setValue('2')
    await flushPromises()
    expect(wrapper.text()).toContain('暂无联系人成员')
    expect(wrapper.emitted('filter').at(-1)[0].status).toBe('empty_label')

    // Unsupported schema (422) -> distinct warning.
    await wrapper.get('select').setValue('3')
    await flushPromises()
    expect(wrapper.text()).toContain('缺少受支持的标签成员字段')
    expect(wrapper.emitted('filter').at(-1)[0].status).toBe('unsupported_schema')

    // Read failed (500) -> explicit error.
    await wrapper.get('select').setValue('4')
    await flushPromises()
    expect(wrapper.text()).toContain('contact.db 读取失败')
    expect(wrapper.emitted('filter').at(-1)[0].status).toBe('read_failed')

    // Page 2 failure -> incomplete (not treated as ok!).
    await wrapper.get('select').setValue('5')
    await flushPromises()
    expect(wrapper.text()).toContain('第二页读取失败')
    expect(wrapper.emitted('filter').at(-1)[0].status).toBe('incomplete')

    // Privacy mode masks label names.
    await wrapper.setProps({ privacyMode: true })
    await flushPromises()
    expect(wrapper.text()).not.toContain('VIP客户')
    expect(wrapper.text()).toContain('标签 #1')
  })
})

describe('Item 17 + Item 16: ChatExportDialog 标签筛选、追加/仅保留、分页失败拦截与会话组合复用', () => {
  it('12 去重成员中 3 不合格、取消 2 位后提交精确 7 ID；区分追加与仅保留匹配项；第二页失败阻断提交；挂载 SavedChatSetsBar', async () => {
    const { members, eligible } = make12MembersResponse()
    const outsidePreselected = { username: 'wxid_initial_other', name: '原预选好友', displayName: '原预选好友', isGroup: false }
    const groupTarget = { username: 'team_a@chatroom', name: '项目群A', displayName: '项目群A', isGroup: true }
    const groupTarget2 = { username: 'team_b@chatroom', name: '项目群B', displayName: '项目群B', isGroup: true }
    const allTargets = [outsidePreselected, groupTarget, groupTarget2, ...eligible]

    let failSecondPage = false
    const api = {
      getChatExportTargets: vi.fn().mockResolvedValue({ targets: allTargets }),
      listContactLabels: vi.fn().mockResolvedValue({
        status: 'success',
        account: 'acct-a',
        labels: [{ id: '1', name: 'VIP客户', sortOrder: 1 }],
      }),
      listContactLabelMembers: vi.fn(async ({ offset = 0 }) => {
        if (offset === 0) {
          return {
            status: 'success',
            account: 'acct-a',
            label: { id: '1', name: 'VIP客户' },
            membershipStatus: 'ok',
            totalMembers: 12,
            filteredTotal: 12,
            eligibleTotal: 9,
            excludedTotal: 3,
            labelPreviewVersion: 'sha256-label-v1',
            snapshotGeneration: 'legacy',
            hasMore: true,
            members: members.slice(0, 6),
          }
        }
        if (failSecondPage) {
          throw new Error('网络中断：第二页加载失败')
        }
        return {
          status: 'success',
          account: 'acct-a',
          label: { id: '1', name: 'VIP客户' },
          membershipStatus: 'ok',
          totalMembers: 12,
          filteredTotal: 12,
          eligibleTotal: 9,
          excludedTotal: 3,
          labelPreviewVersion: 'sha256-label-v1',
          snapshotGeneration: 'legacy',
          hasMore: false,
          members: members.slice(6),
        }
      }),
      createChatExport: vi.fn().mockResolvedValue({
        status: 'success',
        job: {
          exportId: 'job-label-7',
          account: 'acct-a',
          status: 'done',
          background: false,
          options: { privacyMode: false, outputMode: 'zip' },
        },
      }),
      createChatExportSchedule: vi.fn().mockResolvedValue({
        status: 'success',
        schedule: { planId: 'plan-1', revision: 1, scheduleTime: '09:30' },
      }),
    }

    // Stub useAiApi for Item 16 <SavedChatSetsBar> inside ChatExportDialog!
    const aiApi = vi.fn(async (path) => {
      if (path.startsWith('/chat-sets')) {
        return [
          {
            id: 'set-1',
            account: 'acct-a',
            name: '项目核心组',
            usernames: ['team_a@chatroom', 'team_b@chatroom', 'wxid_vip_01', 'wxid_missing_gone'],
            revision: 1,
            updated: 1760000000,
          },
        ]
      }
      return []
    })
    vi.stubGlobal('useAiApi', () => ({ request: aiApi }))

    const scope = effectScope()
    scopes.push(scope)
    const selectedAccount = ref('acct-a')
    const selectedContact = ref(outsidePreselected)
    const privacyMode = ref(false)
    const state = scope.run(() =>
      useChatExport({
        api,
        apiBase: ref('/api'),
        contacts: ref(allTargets),
        selectedAccount,
        selectedContact,
        privacyMode,
      })
    )
    state.exportFolderHandle.value = { name: 'exports' }
    state.exportFolder.value = '浏览器目录：exports'
    state.openExportModal()
    await flushPromises()

    const wrapper = mountTracked(ChatExportDialog, {
      props: { state: { ...state, privacyMode, selectedContact } },
    })
    await flushPromises()

    // Verify reused-directory old-file notice is visible.
    expect(wrapper.text()).toContain('复用已有目录可能保留旧文件')

    // 1. Select label '1' -> shows 12 members, 9 eligible, 3 excluded, AND highlights initial preselected chat outside filter!
    await wrapper.get('select[aria-label="选择微信标签筛选导出私聊"]').setValue('1')
    await flushPromises()
    expect(wrapper.text()).toContain('标签成员 12 位')
    expect(wrapper.text()).toContain('可导出私聊 9 个')
    expect(wrapper.text()).toContain('已排除 3 位')
    const outsideBox = wrapper.get('[data-testid="label-outside-selections"]')
    expect(outsideBox.text()).toContain('原预选好友')
    expect(outsideBox.text()).toContain('初始预选')

    // 2. Click "追加" -> keeps initial preselection + adds 9 label matches = 10 selected.
    await wrapper.findAll('button').find(b => b.text() === '追加').trigger('click')
    await flushPromises()
    expect(state.exportSelectedUsernames.value).toHaveLength(10)
    expect(state.exportSelectedUsernames.value).toContain('wxid_initial_other')
    expect(state.exportActiveLabelContext.value.selectionMode).toBe('add')

    // 3. Click "仅保留匹配项" -> drops unrelated preselection, leaving exact 9 eligible direct chats!
    await wrapper.findAll('button').find(b => b.text() === '仅保留匹配项').trigger('click')
    await flushPromises()
    expect(state.exportSelectedUsernames.value).toEqual(eligible.map(m => m.username))
    expect(state.exportSelectedUsernames.value).not.toContain('wxid_initial_other')
    expect(state.exportActiveLabelContext.value.selectionMode).toBe('replace')

    // 4. Manually uncheck 2 eligible members -> exact 7 IDs in final list (keeping both duplicate-named 张三!).
    state.toggleExportContactSelection('wxid_vip_08')
    state.toggleExportContactSelection('wxid_vip_09')
    await flushPromises()
    const finalList = wrapper.get('[data-testid="export-final-selection"]')
    expect(finalList.text()).toContain('最终导出名单（7）')
    expect(finalList.text()).toContain('wxid_vip_01')
    expect(finalList.text()).toContain('wxid_vip_02')

    // Submit -> exact 7 IDs, scope='selected', label_id='1', label_preview_version='sha256-label-v1'.
    await state.startChatExport({ background: false })
    expect(api.createChatExport).toHaveBeenCalledTimes(1)
    const sent = api.createChatExport.mock.calls[0][0]
    expect(sent.scope).toBe('selected')
    expect(sent.usernames).toEqual(eligible.slice(0, 7).map(m => m.username))
    expect(sent.label_id).toBe('1')
    expect(sent.label_preview_version).toBe('sha256-label-v1')
    expect(sent.label_selection_mode).toBe('replace')
    expect(sent.label_preview_complete).toBe(true)

    // 5. Simulate page-2 failure -> blocks confirmation and does NOT call createChatExport again.
    failSecondPage = true
    await state.selectExportLabel('1')
    await flushPromises()
    expect(state.exportLabelStatus.value).toBe('incomplete')
    await state.startChatExport({ background: false })
    expect(api.createChatExport).toHaveBeenCalledTimes(1)
    expect(state.exportError.value).toContain('第二页加载失败')

    // 6. Verify Item 16 <SavedChatSetsBar> mounted inside ChatExportDialog works identically!
    expect(wrapper.text()).toContain('本地会话组合')
    expect(wrapper.text()).toContain('项目核心组')
    await wrapper.get('button[aria-label="选择会话组合：项目核心组"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('wxid_missing_gone')
    await wrapper.findAll('button').find(b => b.text().includes('确认应用')).trigger('click')
    await flushPromises()
    expect(state.exportScope.value).toBe('selected')
    expect(state.exportSelectedUsernames.value).toEqual(['team_a@chatroom', 'team_b@chatroom', 'wxid_vip_01'])
    expect(state.exportActiveLabelContext.value).toBeNull()

    // 7. Verify Item 18 opt-in schedule creation after verified manual native-folder export!
    vi.stubGlobal('wechatDesktop', { chooseDirectory: vi.fn() })
    state.exportFolder.value = 'G:\\Exports\\Team'
    state.exportJob.value = {
      exportId: 'native-done-1',
      account: 'acct-a',
      status: 'done',
      folderPath: 'G:\\Exports\\Team',
      folderName: 'Team',
      options: {
        outputMode: 'folder',
        format: 'json',
        usernames: ['wxid_vip_01'],
        messageTypes: ['text'],
      },
    }
    const createdSched = await state.createScheduleFromVerifiedBaseline('09:30')
    expect(createdSched.schedule.planId).toBe('plan-1')
    expect(api.createChatExportSchedule).toHaveBeenCalledWith(
      expect.objectContaining({
        account: 'acct-a',
        source_export_id: 'native-done-1',
        output_dir: 'G:\\Exports\\Team',
        usernames: ['wxid_vip_01'],
        schedule_time: '09:30',
      })
    )
  })
})

describe('Item 18: ChatExportJobs 与 ChatExportSchedulePanel 定时增量计划管理', () => {
  it('展示 7 种运行状态、下次时间、修改/暂停/恢复/删除计划，并处理错过补跑/跳过与结果未知核对', async () => {
    const planBase = {
      planId: 'plan-alpha',
      revision: 2,
      account: 'account-a',
      source: 'decrypted',
      scope: 'selected',
      usernames: ['wxid_friend_1', 'wxid_friend_2'],
      conversationCount: 2,
      options: { format: 'json', folderName: '客户增量备份' },
      targetPath: 'G:\\Exports\\客户增量备份',
      selectedDir: 'G:\\Exports',
      targetIdentity: [1, 100],
      lastVerifiedBaselineSha256: 'a'.repeat(64),
      scheduleTime: '09:00',
      enabled: true,
      nextDueSlot: '2026-12-16T09:00',
      nextDueAt: 1797411600,
      hasUncertainTarget: true,
      uncertainRunId: 'r-uncertain',
      pendingMissedCount: 1,
      lastRun: {
        runId: 'r-uncertain',
        planId: 'plan-alpha',
        planRevision: 2,
        account: 'account-a',
        scheduledLocalSlot: '2026-12-15T09:00',
        status: 'uncertain',
        needsDecision: false,
        needsReconcile: true,
        errorMessage: '提交中断，目录 G:\\Exports\\客户增量备份 未能验证',
      },
      recentRuns: [
        { runId: 'r-q', planRevision: 2, scheduledLocalSlot: '2026-12-15T08:00', status: 'queued', needsDecision: false },
        { runId: 'r-r', planRevision: 2, scheduledLocalSlot: '2026-12-15T08:10', status: 'running', needsDecision: false },
        { runId: 'r-vc', planRevision: 2, scheduledLocalSlot: '2026-12-15T08:20', status: 'verified_change', needsDecision: false },
        { runId: 'r-u', planRevision: 2, scheduledLocalSlot: '2026-12-15T08:30', status: 'unchanged', needsDecision: false },
        { runId: 'r-m', planRevision: 2, scheduledLocalSlot: '2026-12-15T08:40', status: 'missed', needsDecision: true, errorMessage: '设备休眠错过时点' },
        { runId: 'r-f', planRevision: 2, scheduledLocalSlot: '2026-12-15T08:50', status: 'failed', needsDecision: false, errorMessage: '目录基线已变更' },
        { runId: 'r-uncertain', planRevision: 2, scheduledLocalSlot: '2026-12-15T09:00', status: 'uncertain', needsDecision: false, needsReconcile: true, errorMessage: '提交中断' },
      ],
    }

    let currentPlans = [structuredClone(planBase)]
    const request = vi.fn(async (url, options = {}) => {
      if (url === '/chat/exports') return { jobs: [], concurrency: 1 }
      if (url === '/chat/exports/schedules' && (!options.method || options.method === 'GET')) {
        if (options.query?.account === 'account-foreign') {
          return { schedules: [{ ...planBase, account: 'other-account' }] }
        }
        return { schedules: currentPlans }
      }
      if (url === '/chat/exports/schedules/plan-alpha/pause') {
        currentPlans[0].enabled = false
        return { status: 'success', schedule: currentPlans[0] }
      }
      if (url === '/chat/exports/schedules/plan-alpha/resume') {
        currentPlans[0].enabled = true
        return { status: 'success', schedule: currentPlans[0] }
      }
      if (url === '/chat/exports/schedules/plan-alpha' && options.method === 'PUT') {
        currentPlans[0].scheduleTime = options.body.schedule_time
        currentPlans[0].revision += 1
        return { status: 'success', schedule: currentPlans[0] }
      }
      if (url === '/chat/exports/schedules/plan-alpha/runs/r-m/resolve') {
        currentPlans[0].pendingMissedCount = 0
        currentPlans[0].recentRuns[4].missedResolution = options.body.action === 'skip' ? 'skipped' : 'run_now'
        currentPlans[0].recentRuns[4].needsDecision = false
        return { status: 'success', run: currentPlans[0].recentRuns[4] }
      }
      if (url === '/chat/exports/schedules/plan-alpha/runs/r-uncertain/resolve') {
        currentPlans[0].hasUncertainTarget = false
        currentPlans[0].recentRuns[6].status = 'verified_change'
        return { status: 'success', run: currentPlans[0].recentRuns[6] }
      }
      if (url === '/chat/exports/schedules/plan-alpha/runs') {
        return { runs: currentPlans[0].recentRuns, total: 7 }
      }
      if (url === '/chat/exports/schedules/plan-alpha' && options.method === 'DELETE') {
        currentPlans = []
        return { status: 'success', planId: 'plan-alpha' }
      }
      return { status: 'success' }
    })
    vi.stubGlobal('$fetch', request)

    const wrapper = mountTracked(ChatExportJobs, { props: { account: 'account-a' } })
    await flushPromises()
    // Default tab is 后台任务 and only queried /chat/exports.
    expect(request).toHaveBeenCalledTimes(1)

    // Switch to 定时增量计划 tab.
    await wrapper.findAll('button[role="tab"]').find(b => b.text() === '定时增量计划').trigger('click')
    await flushPromises()

    // All 7 distinct run statuses are visibly rendered.
    for (const label of ['排队中', '运行中', '已验证有变更', '无变更', '已错过', '失败', '结果未知']) {
      expect(wrapper.text()).toContain(label)
    }
    expect(wrapper.text()).toContain('固定 2 个会话')
    expect(wrapper.text()).toContain('删除计划不会删除已导出的文件')
    expect(wrapper.text()).toContain('已阻止后续定时写入')

    // Privacy mode masks target path and error details.
    usePrivacyStore().privacyMode = true
    await wrapper.vm.$nextTick()
    expect(wrapper.text()).not.toContain('G:\\Exports\\客户增量备份')
    expect(wrapper.text()).toContain('目标目录已按隐私模式隐藏')
    usePrivacyStore().privacyMode = false
    await wrapper.vm.$nextTick()

    // Pause -> Resume -> Edit time (verify plan badge uses semantic data-status='enabled' / 'paused').
    expect(wrapper.get('[data-testid="schedule-plan-status"]').attributes('data-status')).toBe('enabled')
    expect(wrapper.get('[data-testid="schedule-last-status"]').attributes('data-status')).toBe('uncertain')
    await wrapper.findAll('button').find(b => b.text() === '暂停计划').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('已暂停')
    expect(wrapper.get('[data-testid="schedule-plan-status"]').attributes('data-status')).toBe('paused')
    await wrapper.findAll('button').find(b => b.text() === '恢复计划').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('已启用')
    expect(wrapper.get('[data-testid="schedule-plan-status"]').attributes('data-status')).toBe('enabled')

    await wrapper.findAll('button').find(b => b.text() === '修改时间').trigger('click')
    await wrapper.get('input[aria-label="修改定时时间"]').setValue('10:45')
    await wrapper.findAll('button').find(b => b.text() === '保存时间').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('每日 10:45')

    // Missed slot explicit decision (立即补跑) and Uncertain verify (核对提交回执).
    await wrapper.findAll('button').find(b => b.text() === '立即补跑').trigger('click')
    await flushPromises()
    expect(request).toHaveBeenCalledWith(
      '/chat/exports/schedules/plan-alpha/runs/r-m/resolve',
      expect.objectContaining({ method: 'POST', body: { account: 'account-a', action: 'run_now' } })
    )
    await wrapper.findAll('button').find(b => b.text() === '核对提交回执').trigger('click')
    await flushPromises()
    expect(request).toHaveBeenCalledWith(
      '/chat/exports/schedules/plan-alpha/runs/r-uncertain/resolve',
      expect.objectContaining({ method: 'POST', body: { account: 'account-a', action: 'verify' } })
    )

    // Delete schedule removes plan record (never deletes files).
    await wrapper.findAll('button').find(b => b.text() === '删除计划').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('已删除定时计划，已导出的目录与文件保持不变')

    // Foreign-account schedule response is rejected explicitly.
    const panel = mountTracked(ChatExportSchedulePanel, { props: { account: 'account-foreign' } })
    await flushPromises()
    expect(panel.get('[role="alert"]').text()).toContain('其他账号')
  })

  it('回归：按标签打开或目标异步加载不覆盖已选名单，全选/切范围清除标签上下文，定时基线严格绑定原任务', async () => {
    const { members, eligible } = make12MembersResponse()
    let resolveTargets
    const deferredTargets = new Promise((resolve) => { resolveTargets = resolve })
    const extraChat = { username: 'wxid_extra_chat', name: '其他好友', displayName: '其他好友', isGroup: false }
    const api = {
      getChatExportTargets: vi.fn().mockReturnValue(deferredTargets),
      listContactLabels: vi.fn().mockResolvedValue({
        status: 'success',
        account: 'acct-a',
        labels: [{ id: '1', name: 'VIP客户', sortOrder: 1 }],
      }),
      listContactLabelMembers: vi.fn().mockResolvedValue({
        status: 'success',
        account: 'acct-a',
        label: { id: '1', name: 'VIP客户' },
        membershipStatus: 'ok',
        totalMembers: 12,
        filteredTotal: 12,
        eligibleTotal: 9,
        excludedTotal: 3,
        labelPreviewVersion: 'sha256-label-v2',
        snapshotGeneration: 'legacy',
        hasMore: false,
        members,
      }),
      createChatExport: vi.fn().mockResolvedValue({
        status: 'success',
        job: { exportId: 'j1', account: 'acct-a', status: 'done', background: false, options: { privacyMode: false, outputMode: 'zip' } },
      }),
    }

    const scope = effectScope()
    scopes.push(scope)
    const state = scope.run(() =>
      useChatExport({
        api,
        apiBase: ref('/api'),
        contacts: ref([extraChat, ...eligible]),
        selectedAccount: ref('acct-a'),
        selectedContact: ref(null),
        privacyMode: ref(false),
      })
    )

    // 1. Open with labelId while no selectedContact & targets still loading -> does NOT auto-select all!
    state.openExportModal({ labelId: '1' })
    await flushPromises()
    expect(state.exportSelectedUsernames.value).toEqual([])
    state.applyExportLabelReplace()
    expect(state.exportSelectedUsernames.value).toEqual(eligible.map(m => m.username))
    // Now late getChatExportTargets finishes -> MUST NOT clobber the label selection with extraChat!
    resolveTargets({ targets: [extraChat, ...eligible] })
    await flushPromises()
    expect(state.exportSelectedUsernames.value).toEqual(eligible.map(m => m.username))
    expect(state.exportSelectedUsernames.value).not.toContain('wxid_extra_chat')

    // 2. Clicking "全选结果" (which adds extraChat outside label) clears exportActiveLabelContext so submit won't 409.
    expect(state.exportActiveLabelContext.value).not.toBeNull()
    state.toggleExportFilteredContactsSelection()
    expect(state.exportActiveLabelContext.value).toBeNull()
    expect(state.exportSelectedUsernames.value).toContain('wxid_extra_chat')

    // Also onExportListScopeChange clears exportActiveLabelContext.
    state.applyExportLabelReplace()
    expect(state.exportActiveLabelContext.value).not.toBeNull()
    state.onExportListScopeChange('singles')
    expect(state.exportActiveLabelContext.value).toBeNull()

    // 3. exportVerifiedScheduleBaseline strictly binds job.folderPath and job.options.usernames (ignoring post-export edits).
    state.exportFolder.value = 'G:\\Changed\\LaterFolder'
    state.exportSelectedUsernames.value = ['wxid_mutated_checkbox']
    state.exportJob.value = {
      exportId: 'job-folder-1',
      account: 'acct-a',
      status: 'done',
      folderPath: 'G:\\Verified\\OriginalFolder',
      folderName: 'OriginalFolder',
      options: { outputMode: 'folder', format: 'json', usernames: ['wxid_vip_01'], messageTypes: ['text'] },
    }
    expect(state.exportVerifiedScheduleBaseline.value.outputDir).toBe('G:\\Verified\\OriginalFolder')
    expect(state.exportVerifiedScheduleBaseline.value.usernames).toEqual(['wxid_vip_01'])
    // Missing job.options.usernames returns null (never falls back to checkbox edits).
    state.exportJob.value = {
      exportId: 'job-folder-2',
      account: 'acct-a',
      status: 'done',
      folderPath: 'G:\\Verified\\OriginalFolder',
      options: { outputMode: 'folder', format: 'json' },
    }
    expect(state.exportVerifiedScheduleBaseline.value).toBeNull()
  })
})
