import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ReplyStylePanel from '../components/chat/ReplyStylePanel.vue'
import ReplyDraftPreview from '../components/chat/ReplyDraftPreview.vue'
import { appDialog } from '~/composables/useAppDialog'

const request = vi.fn()
vi.mock('~/composables/useAiApi', () => ({ useAiApi: () => ({ request }) }))

const SCOPE_A = { account: 'acc-1', owner: 'owner-1', username: 'peer-1', snapshotGeneration: 'gen-1' }
const SCOPE_B = { account: 'acc-2', owner: 'owner-2', username: 'peer-2', snapshotGeneration: 'gen-2' }
const INITIAL_PREFS = { relationship: '同事', tone: '简短自然', phrasing: '少用感叹号', address: '小林', avoid: '不用全名' }
const CANDIDATE_PREFS = { relationship: '同事', tone: '口语直白', phrasing: '常说收到没问题', address: '林兄', avoid: '避免官腔' }

const SETTINGS = {
  profiles: [{ id: 'writer', name: '本地模型', model: 'qwen-local', revision: 2, saved_models: [] }],
  routing: {
    version: 1,
    effective: { preview: { profile_id: 'writer', model_id: 'qwen-local', revision: 2 } },
    errors: {},
  },
}
const CHATS = [
  { username: 'peer-1', name: '林一' },
  { username: 'peer-2', name: '陈二' },
  { username: 'peer-3', name: '未选张三' },
]

function deferred() {
  let resolve, reject
  const promise = new Promise((res, rej) => { resolve = res; reject = rej })
  return { promise, resolve, reject }
}

let wrapper
let savedStyle
let rollbackSnapshot
let extractState

beforeEach(() => {
  savedStyle = { version: 1, preferences: { ...INITIAL_PREFS } }
  rollbackSnapshot = null
  extractState = null
  request.mockReset()
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  vi.restoreAllMocks()
})

function mockApi(overrides = {}) {
  request.mockImplementation(async (path, options = {}) => {
    if (overrides[path]) return overrides[path](path, options)
    const url = new URL(path, 'http://test')
    const body = options.body || {}
    if (url.pathname === '/settings') return structuredClone(SETTINGS)
    if (url.pathname === '/conversations') return structuredClone(CHATS)
    if (url.pathname === '/permissions') {
      return {
        ...options.query,
        targets: [{ profile_id: 'writer', revision: 2, recipient: 'http://127.0.0.1:8000/v1', granted: true }],
      }
    }
    if (url.pathname === '/knowledge/options') return { account: url.searchParams.get('account'), revision: 1, packs: [] }
    if (url.pathname === '/agent/specialists') return []
    if (url.pathname === '/insights/reply-style') {
      if (options.method === 'PUT') {
        savedStyle = { version: body.version + 1, preferences: { ...body.preferences } }
        return { ...body, ...savedStyle, can_rollback: !!rollbackSnapshot }
      }
      return {
        ...body,
        ...savedStyle,
        can_rollback: !!rollbackSnapshot,
        stats: { window: 200, samples: 5, has_more: false, polite: 1, casual: 3, average_length: 8.5, multiline: 0, with_emoji: 1, punctuation: [['，', 2]], phrases: [['收到', 2]] },
      }
    }
    if (url.pathname === '/insights/reply-style/extract/state') {
      return { ...body, extraction: structuredClone(extractState) }
    }
    if (url.pathname === '/insights/reply-style/extract/preview') {
      return {
        ...body,
        total_samples: 6,
        total_scanned: 14,
        per_session: body.sessions.map(s => ({ session: s, eligible_count: 3, scanned_count: 7, processed_count: 0, new_count: 3, revoked_or_removed_count: 0 })),
        stats: { window: 14, samples: 6, has_more: false, polite: 1, casual: 4, average_length: 9.2, multiline: 0, with_emoji: 0, punctuation: [], phrases: [['收到', 3]] },
        existing_extraction: structuredClone(extractState),
      }
    }
    if (url.pathname === '/insights/reply-style/extract') {
      extractState = {
        extraction_id: body.extraction_id || 'ext-1',
        sessions: [...body.sessions],
        start_time: body.start_time ?? null,
        end_time: body.end_time ?? null,
        relationship: body.relationship || '同事',
        status: 'completed',
        can_resume: false,
        processed_samples: 6,
        evicted_samples: body.mode === 'update' ? 1 : 0,
        newly_evicted: body.mode === 'update' ? 1 : 0,
        per_session: body.sessions.map(s => ({ session: s, completed: true, processed_count: 3, evicted_count: 0, scanned_count: 7, batches_analyzed: 1 })),
        candidate: { ...CANDIDATE_PREFS, relationship: body.relationship || '同事' },
        stats: { samples: 6 },
      }
      return { ...body, ...structuredClone(extractState) }
    }
    if (url.pathname === '/insights/reply-style/compare-preview') {
      return {
        ...body,
        question: body.question,
        current: { draft: '小林，明天下午两点可以。', version: savedStyle.version, preferences: { ...savedStyle.preferences } },
        candidate: { draft: '林兄，没问题，两点见！', preferences: { ...body.candidate }, extraction_id: body.extraction_id || null },
        writing: { version: savedStyle.version, preferences: { ...savedStyle.preferences } },
        evidence: [],
        truncated: false,
      }
    }
    if (url.pathname === '/insights/reply-style/adopt') {
      rollbackSnapshot = { previous_version: savedStyle.version, previous_preferences: { ...savedStyle.preferences } }
      savedStyle = { version: savedStyle.version + 1, preferences: { ...body.preferences } }
      return {
        ...body,
        version: savedStyle.version,
        preferences: { ...savedStyle.preferences },
        can_rollback: true,
        rollback_previous_version: rollbackSnapshot.previous_version,
        applied_targets: (body.target_usernames || [body.username]).map(u => ({ username: u, version: savedStyle.version, previous_version: rollbackSnapshot.previous_version })),
      }
    }
    if (url.pathname === '/insights/reply-style/rollback') {
      const prior = rollbackSnapshot.previous_preferences
      const prevVer = rollbackSnapshot.previous_version
      rollbackSnapshot = null
      savedStyle = { version: savedStyle.version + 1, preferences: { ...prior } }
      return {
        ...body,
        version: savedStyle.version,
        preferences: { ...savedStyle.preferences },
        restored_from_version: prevVer,
        can_rollback: false,
        rollback_previous_version: null,
      }
    }
    if (url.pathname === '/insights/reply-style/blind-test/pairs') {
      return {
        ...body,
        total: 1,
        pairs: [{
          pair_id: 'pair-1',
          prompt: { anchor: 'message_0:Msg_abc:3', identity: 's:103', time: 1780000020, sort_seq: 3, text: '那我们约咖啡吧，你喝什么？', truncated: false },
          reply: { anchor: 'message_0:Msg_abc:4', identity: 's:104', time: 1780000025, sort_seq: 4, length: 9 },
          prior_context_count: 2,
        }],
      }
    }
    if (url.pathname === '/insights/reply-style/blind-test') {
      return {
        ...body,
        test_id: 'blind-42',
        option_a: '好呀，我这边没问题！',
        option_b: '我喝美式少冰',
        prompt: { anchor: body.prompt_anchor, time: 1780000020, text: '那我们约咖啡吧，你喝什么？' },
        context_summary: {
          cutoff_time: 1780000020,
          cutoff_anchor: body.prompt_anchor,
          model: { profile_id: 'writer', profile_name: '本地模型', model_id: 'qwen-local' },
          direct_context_count: 2,
          related_context_count: 0,
          memory_hits_count: 0,
          style_included: false,
          excluded_sources: ['real_reply', 'post_prompt_messages', 'portraits', 'summaries', 'extracted_style'],
          truncated: false,
        },
      }
    }
    if (url.pathname === '/insights/reply-style/blind-test/reveal') {
      return {
        ...body,
        test_id: body.test_id,
        picked: body.picked,
        note: body.note || '',
        real_slot: 'B',
        generated_slot: 'A',
        picked_kind: body.picked === 'B' ? 'real' : 'generated',
        option_a: '好呀，我这边没问题！',
        option_b: '我喝美式少冰',
        context_summary: { cutoff_time: 1780000020 },
        revealed_at: 1790000000,
      }
    }
    throw new Error(`Unexpected request: ${path}`)
  })
}

const findButton = (root, label) => root.findAll('button').find(b => b.text().trim() === label)

describe('Item 34: 个人表达风格提炼、并排试写、采用与回滚', () => {
  it('previews selected sessions, extracts, compares side-by-side without auto-applying, then adopts and rolls back cleanly', async () => {
    mockApi()
    const confirmSpy = vi.spyOn(appDialog, 'confirm').mockResolvedValue(true)

    wrapper = mount(ReplyStylePanel, {
      props: { account: SCOPE_A.account, owner: SCOPE_A.owner, username: SCOPE_A.username, generation: SCOPE_A.snapshotGeneration, groups: [] },
    })
    await flushPromises()
    expect(wrapper.text()).toContain('我和对方聊天时')

    // Open sample extractor
    await findButton(wrapper, '选择样本提炼风格').trigger('click')
    await flushPromises()

    // Select 2nd session (leaving peer-3 unselected)
    const sessionCheckboxes = wrapper.findAll('[aria-label="样本会话列表"] input[type="checkbox"]')
    expect(sessionCheckboxes).toHaveLength(3)
    await sessionCheckboxes[1].setValue(true)
    expect(sessionCheckboxes[2].element.checked).toBe(false)

    // Preview samples first (zero extraction or send calls)
    await findButton(wrapper, '预览样本数').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('有效本人文字样本：6 条')
    const previewCall = request.mock.calls.find(([p]) => p === '/insights/reply-style/extract/preview')
    expect(previewCall[1].body.sessions).toEqual(['peer-1', 'peer-2'])

    // Run extraction
    await findButton(wrapper, '提炼风格').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('口语直白')
    expect(wrapper.text()).toContain('林兄')

    // Saved preferences must STILL be the original until explicit adopt
    const addressInput = wrapper.findAll('fieldset input')[2]
    expect(addressInput.element.value).toBe('小林')

    // Side-by-side compare preview
    await wrapper.get('[aria-label="对比试写来信"]').setValue('明天下午方便对一下进度吗？')
    await findButton(wrapper, '并排试写对比').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('小林，明天下午两点可以。')
    expect(wrapper.text()).toContain('林兄，没问题，两点见！')
    expect(request.mock.calls.some(([p]) => p.includes('send') || p.includes('auto-reply'))).toBe(false)

    // Adopt explicitly -> updates saved preferences & exposes rollback
    await findButton(wrapper, '采用').trigger('click')
    await flushPromises()
    expect(confirmSpy).toHaveBeenCalled()
    expect(wrapper.findAll('fieldset input')[2].element.value).toBe('林兄')
    expect(findButton(wrapper, '回滚')).toBeDefined()

    // Rollback -> restores exact prior preferences cleanly
    await findButton(wrapper, '回滚').trigger('click')
    await flushPromises()
    expect(wrapper.findAll('fieldset input')[2].element.value).toBe('小林')
    expect(findButton(wrapper, '回滚')).toBeUndefined()
  })

  it('offers resume after an interrupted extraction and continues with the saved extraction_id', async () => {
    extractState = {
      extraction_id: 'ext-interrupted-7',
      sessions: ['peer-1', 'peer-2'],
      start_time: null,
      end_time: null,
      relationship: '同事',
      status: 'interrupted',
      can_resume: true,
      processed_samples: 3,
      evicted_samples: 0,
      per_session: [{ session: 'peer-1', completed: true, processed_count: 3, evicted_count: 0, scanned_count: 5, batches_analyzed: 1 }],
      candidate: null,
      stats: null,
    }
    mockApi()
    wrapper = mount(ReplyStylePanel, {
      props: { account: SCOPE_A.account, owner: SCOPE_A.owner, username: SCOPE_A.username, generation: SCOPE_A.snapshotGeneration, groups: [] },
    })
    await flushPromises()
    await findButton(wrapper, '选择样本提炼风格').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('已中断（可续做）')
    await findButton(wrapper, '继续提炼').trigger('click')
    await flushPromises()

    const resumeCall = request.mock.calls.find(([p, o]) => p === '/insights/reply-style/extract' && o?.body?.mode === 'resume')
    expect(resumeCall).toBeDefined()
    expect(resumeCall[1].body.extraction_id).toBe('ext-interrupted-7')
    expect(wrapper.text()).toContain('已完成')
  })

  it('restores date range on reload for resuming a date-ranged extraction and drops stale extraction_id when selection changes', async () => {
    const startTs = 1780000000
    const endTs = 1780086399
    extractState = {
      extraction_id: 'ext-ranged-9',
      sessions: ['peer-1', 'peer-2'],
      start_time: startTs,
      end_time: endTs,
      relationship: '同事',
      status: 'interrupted',
      can_resume: true,
      processed_samples: 2,
      evicted_samples: 0,
      per_session: [{ session: 'peer-1', completed: true, processed_count: 2, evicted_count: 0, scanned_count: 4, batches_analyzed: 1 }],
      candidate: null,
      stats: null,
    }
    mockApi()
    wrapper = mount(ReplyStylePanel, {
      props: { account: SCOPE_A.account, owner: SCOPE_A.owner, username: SCOPE_A.username, generation: SCOPE_A.snapshotGeneration, groups: [] },
    })
    await flushPromises()
    await findButton(wrapper, '选择样本提炼风格').trigger('click')
    await flushPromises()

    // Date inputs are restored from start_time/end_time on reload
    const startInput = wrapper.get('[aria-label="样本开始日期"]')
    const endInput = wrapper.get('[aria-label="样本结束日期"]')
    expect(startInput.element.value).toMatch(/^\d{4}-\d{2}-\d{2}$/)
    expect(endInput.element.value).toMatch(/^\d{4}-\d{2}-\d{2}$/)

    // Resume preserves exact saved start_time and end_time (no 409 range mismatch)
    await findButton(wrapper, '继续提炼').trigger('click')
    await flushPromises()
    const resumeCall = request.mock.calls.find(([p, o]) => p === '/insights/reply-style/extract' && o?.body?.mode === 'resume')
    expect(resumeCall[1].body.extraction_id).toBe('ext-ranged-9')
    expect(resumeCall[1].body.start_time).toBe(startTs)
    expect(resumeCall[1].body.end_time).toBe(endTs)

    // Changing selected sessions stops passing the unrelated extraction_id on preview
    const checkboxes = wrapper.findAll('[aria-label="样本会话列表"] input[type="checkbox"]')
    await checkboxes[1].setValue(false)
    await findButton(wrapper, '预览样本数').trigger('click')
    await flushPromises()
    const previewCall = request.mock.calls.find(([p]) => p === '/insights/reply-style/extract/preview')
    expect(previewCall[1].body.sessions).toEqual(['peer-1'])
    expect(previewCall[1].body.extraction_id).toBeUndefined()
  })
})

describe('Item 35: 盲测本人历史回复与模型试写', () => {
  it('shows model and exact cutoff before confirmation, hides answer key pre-reveal, reveals accurately, and never mutates style/memory/auto-reply', async () => {
    mockApi()
    wrapper = mount(ReplyDraftPreview, {
      props: { scope: SCOPE_A, version: 1, groups: [] },
    })
    await flushPromises()

    // Switch to blind test tab
    await findButton(wrapper, '历史盲测').trigger('click')
    await flushPromises()

    // Pair list hides the real reply text before blind test
    expect(wrapper.text()).toContain('那我们约咖啡吧，你喝什么？')
    expect(wrapper.text()).toContain('message_0:Msg_abc:3')
    expect(wrapper.text()).toContain('本地模型 · qwen-local')
    expect(wrapper.text()).not.toContain('我喝美式少冰')

    // Button disabled until explicit confirmation
    const startBtn = findButton(wrapper, '开始盲测')
    expect(startBtn.element.disabled).toBe(true)

    // Confirm and start blind test
    await wrapper.find('[aria-label="盲测前确认范围"] input[type="checkbox"]').setValue(true)
    expect(startBtn.element.disabled).toBe(false)
    await startBtn.trigger('click')
    await flushPromises()

    // Pre-reveal displays ONLY Option A and Option B with zero answer keys
    expect(wrapper.text()).toContain('候选 A')
    expect(wrapper.text()).toContain('候选 B')
    expect(wrapper.text()).toContain('好呀，我这边没问题！')
    expect(wrapper.text()).toContain('我喝美式少冰')
    expect(wrapper.text()).not.toContain('已揭晓')
    expect(wrapper.text()).not.toContain('模型试写草稿')

    // Pick B, add feedback note, and reveal
    await wrapper.find('input[name="blind-choice"][value="B"]').setValue(true)
    await wrapper.get('[aria-label="盲测备注"]').setValue('B 更自然')
    await findButton(wrapper, '提交选择并揭晓').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('已揭晓：您选择了 候选 B（本人历史回复）')
    expect(wrapper.text()).toContain('候选 A · 模型试写草稿')
    expect(wrapper.text()).toContain('候选 B · 本人历史回复')
    expect(wrapper.text()).toContain('B 更自然')

    // Assert zero mutations to reply-style, contact-memory, auto-reply, or send paths
    const paths = request.mock.calls.map(([p, o]) => `${o?.method || 'GET'} ${p}`)
    expect(paths.some(p => p.startsWith('PUT /insights/reply-style'))).toBe(false)
    expect(paths.some(p => p.includes('/contact-memory'))).toBe(false)
    expect(paths.some(p => p.includes('/auto-reply'))).toBe(false)
    expect(paths.some(p => p.includes('/send'))).toBe(false)
  })

  it('aborts in-flight blind test on cancel and discards late response', async () => {
    const pending = deferred()
    let capturedSignal = null
    mockApi({
      '/insights/reply-style/blind-test': (_path, options) => {
        capturedSignal = options.signal
        return pending.promise
      },
    })

    wrapper = mount(ReplyDraftPreview, {
      props: { scope: SCOPE_A, version: 1, groups: [] },
    })
    await flushPromises()
    await findButton(wrapper, '历史盲测').trigger('click')
    await flushPromises()

    await wrapper.find('[aria-label="盲测前确认范围"] input[type="checkbox"]').setValue(true)
    await findButton(wrapper, '开始盲测').trigger('click')
    await flushPromises()

    expect(capturedSignal).not.toBeNull()
    expect(capturedSignal.aborted).toBe(false)

    // Cancel in-flight request
    await findButton(wrapper, '取消').trigger('click')
    expect(capturedSignal.aborted).toBe(true)

    // Late response arrives after cancel -> must be discarded!
    pending.resolve({
      ...SCOPE_A,
      test_id: 'late-cancelled',
      option_a: 'LATE_CANCELLED_OPTION_A',
      option_b: 'LATE_CANCELLED_OPTION_B',
      context_summary: { cutoff_time: 1780000020, direct_context_count: 1, related_context_count: 0, memory_hits_count: 0 },
    })
    await flushPromises()

    expect(wrapper.text()).not.toContain('LATE_CANCELLED_OPTION_A')
    expect(wrapper.text()).not.toContain('LATE_CANCELLED_OPTION_B')
  })

  it('aborts in-flight blind test on account/contact switch and discards late response from previous scope', async () => {
    const pendingA = deferred()
    let signalA = null
    mockApi({
      '/insights/reply-style/blind-test': (_path, options) => {
        if (options.body.account === SCOPE_A.account) {
          signalA = options.signal
          return pendingA.promise
        }
        return Promise.resolve({
          ...options.body,
          test_id: 'blind-b',
          option_a: 'ACCOUNT_B_OPTION_A',
          option_b: 'ACCOUNT_B_OPTION_B',
          context_summary: { cutoff_time: 1780000020, direct_context_count: 0, related_context_count: 0, memory_hits_count: 0 },
        })
      },
    })

    wrapper = mount(ReplyDraftPreview, {
      props: { scope: SCOPE_A, version: 1, groups: [] },
    })
    await flushPromises()
    await findButton(wrapper, '历史盲测').trigger('click')
    await flushPromises()

    await wrapper.find('[aria-label="盲测前确认范围"] input[type="checkbox"]').setValue(true)
    await findButton(wrapper, '开始盲测').trigger('click')
    await flushPromises()
    expect(signalA.aborted).toBe(false)

    // Switch account & contact while A's request is in flight -> aborts synchronously via flush:'sync'!
    const propUpdate = wrapper.setProps({ scope: SCOPE_B })
    await propUpdate
    expect(signalA.aborted).toBe(true)
    await flushPromises()

    // Resolve stale A response late -> must NEVER render inside B!
    pendingA.resolve({
      ...SCOPE_A,
      test_id: 'late-account-a',
      option_a: 'STALE_ACCOUNT_A_LEAK',
      option_b: 'STALE_ACCOUNT_A_LEAK_B',
      context_summary: { cutoff_time: 1780000020, direct_context_count: 1, related_context_count: 0, memory_hits_count: 0 },
    })
    await flushPromises()

    expect(wrapper.text()).not.toContain('STALE_ACCOUNT_A_LEAK')
    expect(wrapper.text()).not.toContain('STALE_ACCOUNT_A_LEAK_B')
  })
})
