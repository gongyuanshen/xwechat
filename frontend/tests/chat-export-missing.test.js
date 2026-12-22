import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { babelParse, parse } from '@vue/compiler-sfc'
import { flushPromises, mount } from '@vue/test-utils'
import { nextTick, reactive, ref, toRefs } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ChatExportMissing from '~/components/chat/ChatExportMissing.vue'
import SearchReturnBar from '~/components/search/SearchReturnBar.vue'
import { useSearchVisit } from '~/composables/useSearchVisit'
import { createAiNavigationConsumer } from '~/utils/createAiNavigationConsumer'

const chatScript = parse(readFileSync(resolve('pages/chat/[[username]].vue'), 'utf8')).descriptor.scriptSetup.content
const chatDeclarations = babelParse(chatScript, { sourceType: 'module' }).program.body.flatMap(node => node.declarations || [])
const consumerCall = chatDeclarations.find(node => node.id.name === 'consumeAiNavigation').init
const locateSourceNode = consumerCall.arguments[0].properties.find(node => node.key.name === 'locateSource').value
const createChatLocateSource = new Function('searchState', 'locateAiSource', `return (${chatScript.slice(locateSourceNode.start, locateSourceNode.end)})`)

let api, chat, profiles, desktop, route, navigate, states
const wrappers = []
vi.mock('pinia', () => ({ storeToRefs: store => toRefs(store) }))
vi.mock('~/stores/applicationAccounts', () => ({ useApplicationAccountsStore: () => profiles }))
vi.mock('~/stores/chatAccounts', () => ({ useChatAccountsStore: () => chat }))
vi.mock('~/stores/privacy', () => ({ usePrivacyStore: () => reactive({ privacyMode: false }) }))
vi.mock('~/composables/useDesktopSuspended', () => ({ useDesktopSuspended: () => desktop }))
vi.mock('~/composables/useApi', () => ({ useApi: () => api }))

const sampleJob = (extra = {}) => ({
  exportId: 'exp-1',
  account: 'alice',
  status: 'done',
  missingDetailCount: 2,
  options: { privacyMode: false },
  ...extra,
})

function track(wrapper) {
  wrappers.push(wrapper)
  return wrapper
}

beforeEach(() => {
  states = {}
  route = reactive({ path: '/contacts' })
  navigate = vi.fn(async path => { route.path = path })
  chat = reactive({ selectedAccount: 'alice', setSelectedAccount: vi.fn(acc => { chat.selectedAccount = acc }) })
  profiles = reactive({ selectedAccount: 'alice', revisions: { alice: 0 } })
  desktop = ref(false)
  api = {
    chatExportMissing: vi.fn(async (_exportId, params) => {
      if (params.index != null) {
        return {
          account: 'alice',
          username: params.index === 31 ? '12345@chatroom' : 'wxid_friend_1',
          anchor: `message_0:Msg_${params.index}:${params.index}`,
          snapshotGeneration: 'gen-1',
        }
      }
      return {
        account: 'alice',
        exportId: 'exp-1',
        counts: { all: 35, missing: 2, read: 0, write: 33, other: 0 },
        items: params.offset === 30
          ? [
              { index: 30, category: 'write', conversation: 'wxid_friend_1', conversationName: '张总备注', kind: 'image', createTime: 1760000100, stage: 'write', reasonCode: 'WRITE_FAILED', errorCode: '13', errorText: 'denied' },
              { index: 31, category: 'write', conversation: '12345@chatroom', conversationName: '项目协作群', kind: 'file', createTime: 1760000200, stage: 'write', reasonCode: 'WRITE_FAILED', errorCode: '13', errorText: 'denied' },
            ]
          : [
              { index: 0, category: 'missing', conversation: 'wxid_friend_1', conversationName: '张总备注', kind: 'image', createTime: 1760000000, stage: 'resolve', reasonCode: 'SOURCE_NOT_FOUND', errorCode: '', errorText: '' },
              { index: 1, category: 'missing', conversation: 'wxid_prop_only', kind: 'video', createTime: 1760000010, stage: 'resolve', reasonCode: 'SOURCE_NOT_FOUND', errorCode: '', errorText: '' },
              { index: 2, category: 'missing', conversation: 'wxid_unknown_raw', kind: 'file', createTime: 1760000020, stage: 'resolve', reasonCode: 'SOURCE_NOT_FOUND', errorCode: '', errorText: '' },
            ],
      }
    }),
  }
  vi.stubGlobal('useState', (key, init) => states[key] ??= ref(init()))
  vi.stubGlobal('useRoute', () => route)
  vi.stubGlobal('navigateTo', navigate)
})

afterEach(() => {
  for (const wrapper of wrappers.splice(0)) wrapper.unmount()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe('ChatExportMissing 昵称展示、显式 origin 与返回导出任务', () => {
  it('优先展示联系人备注/群名，缺失服务端名称时回退 conversationNames，无映射才展示原标识', async () => {
    const wrapper = track(mount(ChatExportMissing, {
      props: {
        account: 'alice',
        job: sampleJob(),
        conversationNames: { wxid_prop_only: '本地映射昵称' },
      },
    }))
    await wrapper.get('button').trigger('click')
    await flushPromises()
    const rows = wrapper.findAll('li')
    expect(rows).toHaveLength(3)
    expect(rows[0].text()).toContain('张总备注')
    expect(rows[0].text()).not.toContain('wxid_friend_1')
    expect(rows[1].text()).toContain('本地映射昵称')
    expect(rows[1].text()).not.toContain('wxid_prop_only')
    expect(rows[2].text()).toContain('wxid_unknown_raw')
  })

  it('点击原消息写入 export-missing origin 与返回态，返回导出任务时恢复筛选、分页与滚动位置', async () => {
    const returnBar = track(mount(SearchReturnBar))
    const missing = track(mount(ChatExportMissing, {
      attachTo: document.body,
      props: { account: 'alice', job: sampleJob(), returnSource: 'jobs' },
    }))
    await missing.get('button').trigger('click')
    await flushPromises()

    await missing.get('select').setValue('write')
    await flushPromises()
    await missing.findAll('button').find(b => b.text() === '下一页').trigger('click')
    await flushPromises()
    const ul = missing.get('ul').element
    ul.scrollTop = 180

    const rowButtons = missing.findAll('li button')
    expect(rowButtons).toHaveLength(2)
    expect(missing.findAll('li')[1].text()).toContain('项目协作群')
    await rowButtons[1].trigger('click')
    await flushPromises()

    expect(missing.emitted('locate')).toHaveLength(1)
    expect(navigate).toHaveBeenCalledWith('/chat')
    expect(route.path).toBe('/chat')

    const { visit } = useSearchVisit()
    const navTarget = states['ai-navigation-target'].value
    expect(navTarget).toMatchObject({
      kind: 'source',
      origin: 'export-missing',
      account: 'alice',
      username: '12345@chatroom',
      anchor: 'message_0:Msg_31:31',
      snapshotGeneration: 'gen-1',
    })
    expect(navTarget.signal).toBeInstanceOf(AbortSignal)
    expect(visit.value.view).toBe('export-missing')
    expect(returnBar.get('button').text()).toContain('返回导出任务')

    // Simulate dialog closing after locate, then user clicking "返回导出任务".
    missing.unmount()
    const callsBeforeReturn = api.chatExportMissing.mock.calls.length
    await returnBar.get('button').trigger('click')
    await flushPromises()
    expect(route.path).toBe('/contacts')
    expect(visit.value.returning).toBe(true)

    const reopened = track(mount(ChatExportMissing, {
      attachTo: document.body,
      props: { account: 'alice', job: sampleJob(), returnSource: 'jobs' },
    }))
    await flushPromises()
    await nextTick()

    expect(api.chatExportMissing).toHaveBeenCalledTimes(callsBeforeReturn)
    expect(reopened.get('select').element.value).toBe('write')
    expect(reopened.text()).toContain('31–32 / 33')
    expect(reopened.text()).toContain('项目协作群')
    expect(reopened.get('ul').element.scrollTop).toBe(180)
    expect(reopened.findAll('li')[1].classes()).toContain('returned')
    expect(document.activeElement).toBe(reopened.findAll('li button')[1].element)
    expect(visit.value).toBeNull()
  })

  it('导出缺件定位失败不误报 AI 来源定位失败，而是通过返回条或导出缺件文案提示', async () => {
    const returnBar = track(mount(SearchReturnBar))
    const missing = track(mount(ChatExportMissing, {
      props: { account: 'alice', job: sampleJob(), returnSource: 'jobs' },
    }))
    await missing.get('button').trigger('click')
    await flushPromises()
    await missing.findAll('li button')[0].trigger('click')
    await flushPromises()

    const locateAi = vi.fn(async () => { throw new Error('不应进入 AI 定位') })
    const locateByAnchorId = vi.fn(async () => { throw new Error('快照已变更，原消息不在当前区间') })
    const showError = vi.fn()
    const diagnostic = vi.fn()
    const consume = createAiNavigationConsumer({
      navigation: states['ai-navigation-target'],
      account: ref('alice'),
      isActive: () => true,
      ensureLoaded: async () => {},
      selectAccount: () => {},
      waitForAccount: async () => {},
      showSourceChat: async () => {},
      openTask: () => {},
      locateSource: createChatLocateSource({ locateByAnchorId }, locateAi),
      diagnostic,
      showError,
    })

    await consume()
    await nextTick()
    expect(locateAi).not.toHaveBeenCalled()
    expect(diagnostic).not.toHaveBeenCalled()
    expect(locateByAnchorId).toHaveBeenCalledWith(expect.objectContaining({
      targetUsername: 'wxid_friend_1',
      anchorId: 'message_0:Msg_0:0',
      kind: 'export',
      label: '导出缺件来源',
      throwOnError: true,
      snapshotGeneration: 'gen-1',
    }))
    expect(showError).not.toHaveBeenCalled()
    expect(returnBar.get('[role="alert"]').text()).toContain('导出缺件原消息定位失败')
    expect(returnBar.get('[role="alert"]').text()).not.toContain('AI 来源定位失败')

    // Fallback path without AbortSignal still reports export-missing error, never AI error.
    const fallbackNav = ref({ kind: 'source', origin: 'export-missing', account: 'alice', username: 'wxid_friend_1', anchor: 'a:b:1' })
    const fallbackConsume = createAiNavigationConsumer({
      navigation: fallbackNav,
      account: ref('alice'),
      isActive: () => true,
      ensureLoaded: async () => {},
      selectAccount: () => {},
      waitForAccount: async () => {},
      showSourceChat: async () => {},
      openTask: () => {},
      locateSource: async () => { throw new Error('') },
      diagnostic,
      showError,
    })
    await fallbackConsume()
    expect(showError).toHaveBeenCalledWith('导出缺件来源定位失败。请返回导出任务后重新点击原消息定位。')
  })

  it('应用锁定或切换账号时中止导出缺件跳转并清除返回条', async () => {
    track(mount(SearchReturnBar))
    const missing = track(mount(ChatExportMissing, {
      props: { account: 'alice', job: sampleJob(), returnSource: 'jobs' },
    }))
    await missing.get('button').trigger('click')
    await flushPromises()
    await missing.findAll('li button')[0].trigger('click')
    await flushPromises()

    const { visit } = useSearchVisit()
    const signal = visit.value.target.signal
    expect(signal.aborted).toBe(false)
    desktop.value = true
    await nextTick()
    expect(signal.aborted).toBe(true)
    expect(visit.value).toBeNull()
    expect(states['ai-navigation-target'].value).toBeNull()
  })

  it('JSONL 流式导出的缺件条目展示消息序号与媒体引用序号并支持原消息定位', async () => {
    api.chatExportMissing.mockImplementationOnce(async () => ({
      account: 'alice',
      exportId: 'exp-jsonl',
      counts: { all: 1, missing: 1, read: 0, write: 0, other: 0 },
      items: [
        {
          index: 0,
          category: 'missing',
          conversation: 'wxid_friend_1',
          conversationName: '张总备注',
          kind: 'image',
          createTime: 1760000000,
          stage: 'resolve',
          reasonCode: 'SOURCE_NOT_FOUND',
          errorCode: '',
          errorText: '',
          messageSeq: 42,
          mediaRefSeq: 7,
        },
      ],
    }))
    const wrapper = track(mount(ChatExportMissing, {
      props: {
        account: 'alice',
        job: sampleJob({ exportId: 'exp-jsonl', missingDetailCount: 1, options: { format: 'chatlab_jsonl', privacyMode: false } }),
      },
    }))
    await wrapper.get('button').trigger('click')
    await flushPromises()
    const row = wrapper.get('li')
    expect(row.text()).toContain('消息 #42')
    expect(row.text()).toContain('引用 #7')
  })
})
