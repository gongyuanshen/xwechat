import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import AgentChatScopePicker from '../components/chat/AgentChatScopePicker.vue'
import AiSidebar from '../components/chat/AiSidebar.vue'
import SavedChatSetsBar from '../components/chat/SavedChatSetsBar.vue'
import { usePrivacyStore } from '../stores/privacy'

const directory = [
  { username: 'friend', name: '小林' },
  { username: 'project@chatroom', name: '项目群' },
  { username: 'design@chatroom', name: '设计群' },
]

const createMockStore = (initial = {}) => {
  const byAccount = new Map(
    Object.entries(initial).map(([acc, list]) => [acc, list.map(item => ({ ...item, usernames: [...item.usernames] }))]),
  )
  let seq = 100
  const listFor = account => byAccount.get(account) || []

  const handleChatSets = (path, options = {}) => {
    const method = (options.method || 'GET').toUpperCase()
    if (path === '/chat-sets' && method === 'GET') {
      const account = options.query?.account
      return listFor(account).map(item => ({ ...item, usernames: [...item.usernames] }))
    }
    if (path === '/chat-sets' && method === 'POST') {
      const { account, name, usernames } = options.body
      const record = {
        id: `set_${++seq}`,
        account,
        name: name.trim(),
        usernames: [...new Set(usernames)],
        revision: 1,
        updated: 1_780_000_000 + seq,
      }
      byAccount.set(account, [record, ...listFor(account)])
      return { ...record, usernames: [...record.usernames] }
    }
    if (path.startsWith('/chat-sets/') && method === 'PUT') {
      const id = decodeURIComponent(path.slice('/chat-sets/'.length))
      const { account, name, usernames, revision } = options.body
      const current = listFor(account)
      const existing = current.find(item => item.id === id)
      if (!existing) throw new Error('会话组合不存在')
      if (revision != null && existing.revision !== revision) throw new Error('会话组合已被更新')
      const updated = {
        ...existing,
        name: name !== undefined ? name.trim() : existing.name,
        usernames: usernames !== undefined ? [...new Set(usernames)] : [...existing.usernames],
        revision: existing.revision + 1,
        updated: existing.updated + 1,
      }
      byAccount.set(account, [updated, ...current.filter(item => item.id !== id)])
      return { ...updated, usernames: [...updated.usernames] }
    }
    if (path.startsWith('/chat-sets/') && method === 'DELETE') {
      const id = decodeURIComponent(path.slice('/chat-sets/'.length))
      const account = options.query?.account
      const current = listFor(account)
      if (!current.some(item => item.id === id)) throw new Error('会话组合不存在')
      byAccount.set(account, current.filter(item => item.id !== id))
      return { status: 'success', deleted: true, id }
    }
    return null
  }

  return { byAccount, handleChatSets }
}

let wrapper, request, mockStore
beforeEach(() => {
  mockStore = createMockStore()
  request = vi.fn(async (path, options = {}) => {
    if (path === '/conversations') return directory
    if (path === '/chat-sets' || path.startsWith('/chat-sets/')) {
      return mockStore.handleChatSets(path, options)
    }
    return []
  })
  vi.stubGlobal('useAiApi', () => ({ request, events: () => () => {} }))
  vi.stubGlobal('useSettingsDialog', () => ({ openDialog: vi.fn() }))
})
afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  vi.unstubAllGlobals()
})

const open = async (modelValue = null) => {
  wrapper = mount(AgentChatScopePicker, { attachTo: document.body, props: { account: 'account', modelValue } })
  await wrapper.find('[aria-label="选择聊天范围"]').trigger('click')
  await flushPromises()
}
const click = async selector => { wrapper.find(selector).element.click(); await flushPromises() }
const options = () => wrapper.findAll('.agent-chat-scope-options input')

it('全账号范围勾选全部会话，并允许直接取消任意会话', async () => {
  await open()
  expect(options().map(input => input.element.checked)).toEqual([true, true, true])
  expect(options().every(input => !input.element.disabled)).toBe(true)
  await click('input[value="project@chatroom"]')
  expect(options().map(input => input.element.checked)).toEqual([true, false, true])
  const all = wrapper.find('[aria-label="所有聊天"]').element
  expect(all.checked).toBe(false)
  expect(all.indeterminate).toBe(true)
  await click('[aria-label="应用聊天范围"]')
  expect(wrapper.emitted('update:modelValue').at(-1)[0]).toEqual(['friend', 'design@chatroom'])
})

it('取消全选后可以单选群聊，再多选联系人，输出真实会话 ID', async () => {
  await open()
  await click('[aria-label="所有聊天"]')
  expect(options().every(input => !input.element.checked)).toBe(true)
  expect(wrapper.find('[aria-label="应用聊天范围"]').element.disabled).toBe(true)
  await click('input[value="project@chatroom"]')
  expect(options().map(input => input.element.checked)).toEqual([false, true, false])
  await click('input[value="friend"]')
  expect(options().map(input => input.element.checked)).toEqual([true, true, false])
  await click('[aria-label="应用聊天范围"]')
  expect(wrapper.emitted('update:modelValue').at(-1)[0]).toEqual(['project@chatroom', 'friend'])
})

it('搜索仅过滤显示，全选覆盖所有会话并恢复全账号范围', async () => {
  await open(['friend'])
  await wrapper.find('[aria-label="搜索聊天范围"]').setValue('项目')
  expect(options()).toHaveLength(1)
  expect(options()[0].element.checked).toBe(false)
  await click('[aria-label="所有聊天"]')
  expect(options()[0].element.checked).toBe(true)
  await wrapper.find('[aria-label="搜索聊天范围"]').setValue('')
  expect(options().every(input => input.element.checked)).toBe(true)
  await click('[aria-label="应用聊天范围"]')
  expect(wrapper.emitted('update:modelValue').at(-1)[0]).toBeNull()
})

it('恢复固定范围，不因手动选齐当前列表而扩大为全账号', async () => {
  const saved = ['friend']
  await open(saved)
  expect(options().map(input => input.element.checked)).toEqual([true, false, false])
  await click('input[value="project@chatroom"]')
  await click('input[value="design@chatroom"]')
  expect(wrapper.find('[aria-label="所有聊天"]').element.checked).toBe(true)
  await click('[aria-label="应用聊天范围"]')
  expect(wrapper.emitted('update:modelValue').at(-1)[0]).toEqual(['friend', 'project@chatroom', 'design@chatroom'])
  expect(saved).toEqual(['friend'])
})

describe('本地可复用会话组合 (Item 16)', () => {
  it('支持新建、重命名、编辑成员和删除，并在聊天助手范围中展开 2 群 + 1 好友', async () => {
    await open(['project@chatroom', 'design@chatroom', 'friend'])

    // Create saved chat set from current selection (2 groups + 1 friend).
    await click('[aria-label="保存当前选择为会话组合"]')
    await wrapper.find('[aria-label="新会话组合名称"]').setValue('核心工作组')
    await click('[aria-label="保存新会话组合"]')
    expect(wrapper.find('[data-testid="chat-set-list"]').text()).toContain('核心工作组')

    // Rename saved set.
    await click('[aria-label="重命名会话组合：核心工作组"]')
    await wrapper.find('[aria-label="修改会话组合名称"]').setValue('交付核心组')
    await click('[aria-label="保存会话组合名称"]')
    expect(wrapper.find('[data-testid="chat-set-list"]').text()).toContain('交付核心组')
    expect(wrapper.find('[data-testid="chat-set-list"]').text()).not.toContain('核心工作组')

    // Edit members: remove design@chatroom, verify save works; then add design@chatroom back.
    await click('[aria-label="编辑会话组合成员：交付核心组"]')
    await wrapper.find('input[data-edit-member="design@chatroom"]').setValue(false)
    await click('[aria-label="保存会话组合成员"]')
    expect(wrapper.find('[aria-label="选择会话组合：交付核心组"]').text()).toContain('2')

    await click('[aria-label="编辑会话组合成员：交付核心组"]')
    await wrapper.find('input[data-edit-member="design@chatroom"]').setValue(true)
    await click('[aria-label="保存会话组合成员"]')
    expect(wrapper.find('[aria-label="选择会话组合：交付核心组"]').text()).toContain('3')

    // Reset current selection to all chats, then expand and confirm the saved set.
    await click('[aria-label="所有聊天"]')
    await click('[aria-label="选择会话组合：交付核心组"]')
    const validList = wrapper.find('[data-testid="chat-set-valid-list"]')
    expect(validList.text()).toContain('项目群')
    expect(validList.text()).toContain('设计群')
    expect(validList.text()).toContain('小林')
    await click('[aria-label="确认应用会话组合"]')

    // Confirming saved set keeps explicit IDs (never widens to null / all chats).
    await click('[aria-label="应用聊天范围"]')
    expect(wrapper.emitted('update:modelValue').at(-1)[0]).toEqual([
      'project@chatroom',
      'friend',
      'design@chatroom',
    ])

    // Re-open and delete the set with explicit inline confirmation.
    await click('[aria-label="选择聊天范围"]')
    await click('[aria-label="删除会话组合：交付核心组"]')
    expect(wrapper.find('[data-testid="chat-set-delete-panel"]').text()).toContain('不影响已有任务')
    await click('[aria-label="确认删除会话组合"]')
    expect(wrapper.find('[data-testid="chat-set-list"]').exists()).toBe(false)
  })

  it('展开时明确标出缺失和不支持会话（含原因），支持本次临时增删且不修改已保存组合', async () => {
    mockStore = createMockStore({
      acc1: [
        {
          id: 'set_mixed',
          account: 'acc1',
          name: '混合检查组',
          usernames: ['project@chatroom', 'design@chatroom', 'friend', 'gone_chat', 'gh_official'],
          revision: 1,
          updated: 1_780_000_001,
        },
      ],
    })
    const candidates = [
      { username: 'project@chatroom', name: '项目群', isGroup: true, supported: true },
      { username: 'design@chatroom', name: '设计群', isGroup: true, supported: true },
      { username: 'friend', name: '小林', isGroup: false, supported: true },
      { username: 'extra_friend', name: '小周', isGroup: false, supported: true },
      {
        username: 'gh_official',
        name: '某公众号',
        isGroup: false,
        supported: false,
        reason: '当前功能仅支持群聊和个人好友',
      },
    ]

    wrapper = mount(SavedChatSetsBar, {
      attachTo: document.body,
      props: { account: 'acc1', candidates, selected: ['friend'], privacyMode: false, disabled: false },
    })
    await flushPromises()

    await click('[aria-label="选择会话组合：混合检查组"]')
    expect(wrapper.find('[data-testid="chat-set-valid-list"]').text()).toContain('项目群')
    expect(wrapper.find('[data-testid="chat-set-valid-list"]').text()).toContain('设计群')
    expect(wrapper.find('[data-testid="chat-set-valid-list"]').text()).toContain('小林')

    const missingPanel = wrapper.find('[data-testid="chat-set-missing-list"]')
    expect(missingPanel.exists()).toBe(true)
    expect(missingPanel.text()).toContain('gone_chat')
    expect(missingPanel.text()).toContain('未找到该会话')

    const unsupportedPanel = wrapper.find('[data-testid="chat-set-unsupported-list"]')
    expect(unsupportedPanel.exists()).toBe(true)
    expect(unsupportedPanel.text()).toContain('某公众号')
    expect(unsupportedPanel.text()).toContain('当前功能仅支持群聊和个人好友')

    // One-time temporary remove (design@chatroom) and one-time temporary add (extra_friend).
    await wrapper.find('input[data-preview-member="design@chatroom"]').setValue(false)
    await wrapper.find('[aria-label="临时添加会话"]').setValue('extra_friend')
    await click('[aria-label="添加到本次选择"]')
    expect(wrapper.find('[data-testid="chat-set-valid-list"]').text()).toContain('小周')
    expect(wrapper.find('[data-testid="chat-set-valid-list"]').text()).toContain('本次临时')

    await click('[aria-label="确认应用会话组合"]')
    expect(wrapper.emitted('apply')).toEqual([[['project@chatroom', 'friend', 'extra_friend']]])
    // Must not issue any PUT mutation for one-time temporary edits.
    expect(request.mock.calls.some(([, opts]) => (opts?.method || '').toUpperCase() === 'PUT')).toBe(false)

    // Re-opening still reflects the original unmodified saved set.
    await click('[aria-label="选择会话组合：混合检查组"]')
    expect(wrapper.find('input[data-preview-member="design@chatroom"]').element.checked).toBe(true)
    expect(wrapper.find('input[data-preview-member="extra_friend"]').exists()).toBe(false)
  })

  it('无有效会话或临时清空全部成员时阻止确认，永不扩大为全部会话', async () => {
    mockStore = createMockStore({
      acc1: [
        {
          id: 'set_dead',
          account: 'acc1',
          name: '全失效组合',
          usernames: ['missing_only', 'blocked_chat'],
          revision: 1,
          updated: 1_780_000_001,
        },
        {
          id: 'set_one',
          account: 'acc1',
          name: '单人组合',
          usernames: ['friend'],
          revision: 1,
          updated: 1_780_000_002,
        },
      ],
    })
    const candidates = [
      { username: 'friend', name: '小林', isGroup: false, supported: true },
      { username: 'blocked_chat', name: '受限会话', isGroup: false, supported: false, reason: '当前导出不支持' },
    ]

    wrapper = mount(SavedChatSetsBar, {
      attachTo: document.body,
      props: { account: 'acc1', candidates, selected: [], privacyMode: false, disabled: false },
    })
    await flushPromises()

    // Case 1: Only missing + unsupported -> blocked immediately.
    await click('[aria-label="选择会话组合：全失效组合"]')
    expect(wrapper.find('[data-testid="chat-set-empty-block"]').text()).toContain('不会扩大为全部会话')
    const confirmBtn = wrapper.find('[aria-label="确认应用会话组合"]')
    expect(confirmBtn.element.disabled).toBe(true)
    await confirmBtn.trigger('click')
    expect(wrapper.emitted('apply')).toBeUndefined()

    // Case 2: Temporarily unchecking all valid members -> blocked immediately.
    await click('[aria-label="选择会话组合：单人组合"]')
    expect(wrapper.find('[aria-label="确认应用会话组合"]').element.disabled).toBe(false)
    await wrapper.find('input[data-preview-member="friend"]').setValue(false)
    expect(wrapper.find('[data-testid="chat-set-empty-block"]').exists()).toBe(true)
    expect(wrapper.find('[aria-label="确认应用会话组合"]').element.disabled).toBe(true)
    expect(wrapper.emitted('apply')).toBeUndefined()
  })

  it('切换账号时立即清空状态并中止旧账号在途请求，迟到响应不会跨号显示，且支持隐私遮蔽', async () => {
    let releaseAccountA
    let signalA = null
    request.mockImplementation((path, options = {}) => {
      if (path === '/chat-sets' && options.query?.account === 'acc-a') {
        signalA = options.signal
        return new Promise(resolve => {
          releaseAccountA = () =>
            resolve([
              {
                id: 'set_a',
                account: 'acc-a',
                name: 'A 机密组合',
                usernames: ['friend'],
                revision: 1,
                updated: 1_780_000_001,
              },
            ])
        })
      }
      if (path === '/chat-sets' && options.query?.account === 'acc-b') {
        return Promise.resolve([
          {
            id: 'set_b',
            account: 'acc-b',
            name: 'B 公开组合',
            usernames: ['project@chatroom'],
            revision: 1,
            updated: 1_780_000_002,
          },
        ])
      }
      return Promise.resolve([])
    })

    wrapper = mount(SavedChatSetsBar, {
      attachTo: document.body,
      props: {
        account: 'acc-a',
        candidates: directory,
        selected: ['friend'],
        privacyMode: true,
        disabled: false,
      },
    })
    await flushPromises()
    expect(signalA).not.toBeNull()
    expect(signalA.aborted).toBe(false)

    // Switch account while acc-a request is still pending.
    await wrapper.setProps({ account: 'acc-b' })
    expect(signalA.aborted).toBe(true)
    await flushPromises()

    // Late response from acc-a arrives after switching to acc-b.
    releaseAccountA()
    await flushPromises()

    expect(wrapper.text()).not.toContain('A 机密组合')
    expect(wrapper.text()).toContain('B 公开组合')
    expect(wrapper.find('.saved-chat-sets__set-name').classes()).toContain('privacy-blur')

    // Privacy blur also applies inside expanded member list.
    await click('[aria-label="选择会话组合：B 公开组合"]')
    expect(wrapper.find('[data-testid="chat-set-valid-list"] .saved-chat-sets__member-name').classes()).toContain('privacy-blur')
  })

  it('在批量总结入口展开同一 2 群 + 1 好友组合并冻结明确会话 ID，后续编辑组合不影响已提交任务', async () => {
    const primary = { profile_id: 'saved', revision: 1, model_id: 'text-model' }
    const routing = {
      version: 1,
      bindings: { default: primary },
      errors: {},
      features: { summary: { label: '总结', vision: false } },
      effective: { summary: primary, alert: primary, schedule: primary },
    }
    mockStore = createMockStore({
      acc: [
        {
          id: 'set_shared',
          account: 'acc',
          name: '三入口共用组合',
          usernames: ['project@chatroom', 'design@chatroom', 'friend'],
          revision: 1,
          updated: 1_780_000_010,
        },
      ],
    })
    let createdTask = null
    request.mockImplementation(async (path, options = {}) => {
      if (path === '/chat-sets' || path.startsWith('/chat-sets/')) {
        return mockStore.handleChatSets(path, options)
      }
      if (path === '/conversations') return directory
      if (path === '/settings') return { routing, profiles: [], presets: [] }
      if (path === '/permissions') {
        return {
          ...options.query,
          targets: [{ ...primary, granted: true, id: 'consent', recipient: 'http://127.0.0.1/v1' }],
          grants: [],
        }
      }
      if (path === '/tasks' && options.method === 'POST') {
        createdTask = {
          ...options.body,
          id: 'task_frozen',
          range: { ...options.body.range, end: 100 },
          results: [],
          status: 'completed',
          stage: '已完成',
          progress: 100,
        }
        return createdTask
      }
      if (path === '/tasks/task_frozen') return createdTask
      return []
    })

    usePrivacyStore().set(false)
    wrapper = mount(AiSidebar, {
      attachTo: document.body,
      props: { account: 'acc', contact: { username: 'friend', name: '小林' }, contacts: directory },
    })
    await flushPromises()

    await wrapper.findAll('button').find(b => b.text() === '批量总结').trigger('click')
    await flushPromises()

    await click('[aria-label="选择会话组合：三入口共用组合"]')
    const validText = wrapper.find('[data-testid="chat-set-valid-list"]').text()
    expect(validText).toContain('项目群')
    expect(validText).toContain('设计群')
    expect(validText).toContain('小林')
    await click('[aria-label="确认应用会话组合"]')

    await wrapper.find('.ai-submit').trigger('click')
    await flushPromises()

    const submitCall = request.mock.calls.find(([p, o]) => p === '/tasks' && o?.method === 'POST')
    expect(submitCall).toBeTruthy()
    expect(submitCall[1].body.conversations).toEqual(['project@chatroom', 'design@chatroom', 'friend'])

    // Re-expand composer and edit the saved set to remove one member; the created task stays frozen.
    await wrapper.find('.ai-new-summary').trigger('click')
    await flushPromises()
    await click('[aria-label="编辑会话组合成员：三入口共用组合"]')
    await wrapper.find('input[data-edit-member="design@chatroom"]').setValue(false)
    await click('[aria-label="保存会话组合成员"]')
    expect(createdTask.conversations).toEqual(['project@chatroom', 'design@chatroom', 'friend'])
  })

  it('后端返回损坏或跨账号数据时明确报错并发出 error 事件', async () => {
    request.mockImplementation(async (path) => {
      if (path === '/chat-sets') {
        return [
          {
            id: 'foreign',
            account: 'other-account',
            name: '异常归属',
            usernames: ['friend'],
            revision: 1,
            updated: 100,
          },
        ]
      }
      return []
    })
    wrapper = mount(SavedChatSetsBar, {
      attachTo: document.body,
      props: { account: 'acc1', candidates: directory, selected: [] },
    })
    await flushPromises()

    expect(wrapper.find('[role="alert"]').text()).toContain('账号归属不匹配')
    expect(wrapper.emitted('error')?.at(-1)?.[0]).toContain('账号归属不匹配')
    expect(wrapper.find('[data-testid="chat-set-list"]').exists()).toBe(false)
  })

  it('无账号挂载或接口未初始化时不崩溃，并明确提示错误', async () => {
    vi.unstubAllGlobals()
    wrapper = mount(SavedChatSetsBar, {
      attachTo: document.body,
      props: { account: '', candidates: directory, selected: [] },
    })
    await flushPromises()
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)

    await wrapper.setProps({ account: 'acc1' })
    await flushPromises()
    expect(wrapper.find('[role="alert"]').text()).toContain('本地会话组合接口暂不可用')
  })

  it('空态页面中按输入区上方真实视口空间限制弹层最大高度，避免顶部裁切到视口外', async () => {
    const host = document.createElement('div')
    host.className = 'agent-panel is-page is-page-empty'
    host.innerHTML = '<div class="agent-main"><header class="agent-header"></header><div class="agent-composer"></div></div>'
    document.body.appendChild(host)
    const header = host.querySelector('.agent-header')
    const composer = host.querySelector('.agent-composer')
    header.getBoundingClientRect = () => ({ top: 0, bottom: 64, left: 0, right: 1280, width: 1280, height: 64 })
    composer.getBoundingClientRect = () => ({ top: 400, bottom: 536, left: 170, right: 1110, width: 940, height: 136 })

    try {
      wrapper = mount(AgentChatScopePicker, {
        attachTo: composer,
        props: { account: 'account', modelValue: null },
      })
      await wrapper.find('[aria-label="选择聊天范围"]').trigger('click')
      await flushPromises()
      const popover = wrapper.find('.agent-chat-scope-popover')
      expect(popover.exists()).toBe(true)
      // Available space above composer (top=400, bottom=calc(100%-3px) -> 403) below header+12 (76) = 327px.
      expect(popover.element.style.maxHeight).toBe('327px')
    } finally {
      host.remove()
    }
  })
})
