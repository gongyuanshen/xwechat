import { mount } from '@vue/test-utils'
import { defineComponent, h, nextTick, ref } from 'vue'
import { afterEach, expect, it, vi } from 'vitest'
import MessageList from '~/components/chat/MessageList.vue'
import { useChatMessages } from '~/composables/chat/useChatMessages'

let wrapper
afterEach(() => {
  wrapper?.unmount()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

const rect = (top, height) => ({ top, height, bottom: top + height })
const ids = (start, length) => Array.from({ length }, (_, i) => start + i)
const tick = async () => { await nextTick(); await nextTick() }

async function setup(length = 320) {
  const resized = new Map()
  const onMessageScroll = vi.fn()
  const searchContext = ref({ active: false })
  let viewportWidth = 640
  let viewportHeight = 288
  let scrollTop = 0
  const observed = new Set()
  let entries
  class Observer {
    constructor(callback) { entries = callback }
    observe(el) { observed.add(el) }
    unobserve(el) { observed.delete(el) }
    disconnect() { observed.clear() }
  }
  vi.stubGlobal('ResizeObserver', Observer)
  let state
  let contact
  const toRows = numbers => numbers.map(i => state.normalizeMessage({
    id: 'm' + i, content: '正文 ' + i, createTime: 1000 + i, renderType: 'text',
  }))
  wrapper = mount(defineComponent({
    setup() {
      contact = ref({ username: 'bench' })
      const account = ref('bench')
      state = useChatMessages({
        api: {}, apiBase: '/api', selectedAccount: account, selectedContact: contact,
        privacyMode: ref(false), searchContext
      })
      state.allMessages.value.bench = toRows(ids(0, length))
      return () => h(MessageList, { state: { ...state, selectedAccount: account, selectedContact: contact, searchContext, onMessageScroll } })
    }
  }), { attachTo: document.body, global: {
    stubs: { ErrorNotice: true, MessageItem: defineComponent({
      props: ['message', 'showTimeDivider'],
      render() { return h('div', { 'data-msg-id': this.message.id }, [this.message.content, h('button', '行操作')]) },
    }) },
  } })
  const container = wrapper.get('.message-list').element
  const body = wrapper.get('[data-message-window-body]').element
  const height = element => element.hasAttribute('data-message-window-spacer') ? Number.parseFloat(element.style.height)
    : resized.get(element.dataset.messageWindowKey) ?? (element.dataset.messageWindowKey === state.renderMessages.value[0]?.message.id ? 116 : 72)
  const y = row => {
    let total = 0
    for (const element of body.children) {
      if (element === row) break
      total += height(element)
    }
    return total
  }
  Object.defineProperties(container, {
    clientHeight: { get: () => viewportHeight }, clientWidth: { get: () => viewportWidth },
    scrollHeight: { get: () => [...body.children].reduce((total, el) => total + height(el), 0) },
    scrollTop: {
      get: () => scrollTop,
      set: value => { scrollTop = Math.max(0, Math.min(value, container.scrollHeight - viewportHeight)) },
    },
  })
  vi.spyOn(window.HTMLElement.prototype, 'offsetHeight', 'get').mockImplementation(function () { return height(this) })
  vi.spyOn(window.HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function () {
    if (this === container) return rect(0, 288)
    if (this === body) return rect(-container.scrollTop, container.scrollHeight)
    const row = this.closest('[data-message-window-key]')
    return row ? rect(y(row) - container.scrollTop, height(row)) : rect(0, 0)
  })
  vi.spyOn(window.HTMLElement.prototype, 'scrollIntoView').mockImplementation(function () {
    container.scrollTop = y(this.closest('[data-message-window-key]')) - 108
    container.dispatchEvent(new Event('scroll'))
  })
  const at = async top => {
    container.scrollTop = top
    container.dispatchEvent(new Event('scroll'))
    await tick()
  }
  const row = id => wrapper.find(`[data-message-window-key="${id}"]`)
  const count = () => wrapper.findAll('[data-message-window-key]').length
  const resize = async (id, size) => {
    resized.set(id, size)
    entries([{ target: row(id).element }])
    await tick()
  }
  const resizePane = async (width, height, anchoredTop) => {
    viewportWidth = width
    viewportHeight = height
    if (anchoredTop !== undefined) {
      container.scrollTop = anchoredTop
      container.dispatchEvent(new Event('scroll'))
    }
    entries([{ target: container }])
    await tick()
  }
  await at(0)
  return { state, contact, searchContext, container, at, row, count, resize, resizePane, toRows, observed, onMessageScroll, resized }
}

it('windows 320 messages and scrolls an offscreen target into the actual viewport before reporting success', async () => {
  const list = await setup()
  expect(list.count()).toBeLessThan(20)
  expect(list.row('m245').exists()).toBe(false)
  expect(list.container.scrollHeight).toBe(320 * 72 + 44)
  expect(await list.state.scrollToMessageId('m245')).toBe(true)
  await tick()
  expect(list.row('m245').element.getBoundingClientRect().top).toBe(108)
  expect(list.count()).toBeLessThan(22)
  expect(list.onMessageScroll).toHaveBeenCalled()
  expect(await list.state.scrollToMessageId('not-loaded')).toBe(false)
})

it('maintains the same visible row on history prepend and on variable-height media growth above it', async () => {
  const list = await setup()
  await list.at(150 * 72 + 44)
  const anchor = list.row('m150').element
  expect(anchor.getBoundingClientRect().top).toBe(0)
  list.state.allMessages.value.bench = [...list.toRows([-2, -1]), ...list.state.allMessages.value.bench]
  await tick()
  expect(list.row('m150').element).toBe(anchor)
  expect(anchor.getBoundingClientRect().top).toBe(0)
  await list.resize('m149', 178)
  expect(anchor.getBoundingClientRect().top).toBe(0)
  expect(list.count()).toBeLessThan(22)
})

it('expands an offscreen grouped image by the hidden member id and proves its row is visible', async () => {
  const list = await setup()
  const group = {
    renderType: 'image', imageGroupType: 'chat-image', imageGroupCount: 2,
    imageGroupId: '12345678-abcd-abcd-abcd-000000000001'
  }
  for (const i of [158, 159]) Object.assign(list.state.allMessages.value.bench[i], group)
  await tick()
  expect(list.state.renderMessages.value.some(row => row.message.id === 'm159')).toBe(false)
  expect(await list.state.scrollToMessageId('m159')).toBe(true)
  expect(list.row('m159').element.getBoundingClientRect().top).toBe(108)
})

it('retains a measured offscreen row when a cached route temporarily has no viewport', async () => {
  const list = await setup()
  await list.resize('m0', 496)
  await list.at(150 * 72 + 44 + 380)
  const previous = list.container.scrollTop
  expect(list.row('m0').exists()).toBe(false)
  expect(list.row('m150').element.getBoundingClientRect().top).toBe(0)
  await list.resizePane(0, 0)
  await list.resizePane(640, 288)
  expect(list.container.scrollTop).toBe(previous)
  expect(list.row('m150').element.getBoundingClientRect().top).toBe(0)
})

it.each([40, 320])('keeps the end of %i messages visible on resize without pulling a reader out of history', async length => {
  const list = await setup(length)
  const { container } = list
  await list.resizePane(640, 288)
  await list.at(container.scrollHeight - container.clientHeight)
  list.resized.set('m' + (length - 2), 170)
  await list.resizePane(420, 288, container.scrollTop + 30)
  expect(container.scrollTop).toBe(container.scrollHeight - container.clientHeight)
  await list.resizePane(420, 180)
  expect(container.scrollTop).toBe(container.scrollHeight - container.clientHeight)
  await list.at(260)
  await list.resizePane(640, 288)
  expect(container.scrollTop).toBe(260)
})

it('follows late media growth in mounted lists only while already reading the tail', async () => {
  const list = await setup(40)
  const { container } = list
  await list.resizePane(640, 288)
  await list.resize('m38', 96)
  await list.at(container.scrollHeight - container.clientHeight)
  await list.resize('m38', 144)
  expect(container.scrollTop).toBe(container.scrollHeight - container.clientHeight)
  await list.at(260)
  await list.resize('m38', 190)
  expect(container.scrollTop).toBe(260)
})

it('keeps the tail when a second image grows before the first resize scroll event arrives', async () => {
  const list = await setup(40)
  const { container } = list
  await list.resizePane(640, 288)
  await list.resize('m37', 96)
  await list.resize('m38', 96)
  await list.at(container.scrollHeight - container.clientHeight)
  await list.resize('m37', 100)
  list.resized.set('m38', 144)
  // Chromium dispatches the scroll already applied above before the second ResizeObserver.
  container.dispatchEvent(new Event('scroll'))
  await list.resize('m38', 144)
  expect(container.scrollTop).toBe(container.scrollHeight - container.clientHeight)
  list.resized.set('m38', 192)
  const previous = container.scrollTop - 40
  await list.at(previous)
  await list.resize('m38', 192)
  expect(container.scrollTop).toBe(previous)
})

it('keeps the virtual tail pinned when reflow shrinks rows above and below the first visible key', async () => {
  const list = await setup()
  const { container } = list
  await list.resizePane(640, 288)
  await list.at(container.scrollHeight - container.clientHeight)
  await list.resize('m315', 152)
  await list.resize('m318', 128)
  await list.at(container.scrollHeight - container.clientHeight)
  list.resized.set('m315', 120)
  list.resized.set('m318', 112)
  await list.resizePane(800, 288)
  expect(container.scrollTop).toBe(container.scrollHeight - container.clientHeight)
})

it('leaves search context and explicit message positioning in control of the viewport', async () => {
  const list = await setup(40)
  const { container } = list
  await list.resizePane(640, 288)
  list.searchContext.value.active = true
  await list.at(container.scrollHeight - container.clientHeight)
  const position = container.scrollTop
  await list.resizePane(640, 240)
  expect(container.scrollTop).toBe(position)
  list.searchContext.value.active = false
  list.state.positioningMessage.value = { id: 'm39' }
  await list.at(container.scrollHeight - container.clientHeight)
  const target = container.scrollTop
  await list.resizePane(640, 180)
  expect(container.scrollTop).toBe(target)
})

it('does not shift an explicitly positioned short history slice when its already-mounted rows are first measured', async () => {
  const list = await setup(71)
  list.resized.set('m0', 916)
  expect(await list.state.scrollToMessageId('m35')).toBe(true)
  await list.resize('m0', 916)
  expect(list.row('m35').element.getBoundingClientRect().top).toBe(108)
  expect(list.state.messageWindow.value.controlsScroll()).toBe(false)
})

it('retains focused, selected and playing rows when the main window moves', async () => {
  const list = await setup()
  const first = list.row('m0').element
  const other = list.row('m1').element
  const text = first.querySelector('[data-msg-id]').firstChild
  const lastText = other.querySelector('[data-msg-id]').firstChild
  const selection = vi.spyOn(document, 'getSelection').mockReturnValue({ isCollapsed: false, anchorNode: text, focusNode: lastText })
  document.dispatchEvent(new Event('selectionchange'))
  const focus = other.querySelector('button')
  focus.focus()
  let startPlayback
  const started = new Promise(resolve => { startPlayback = resolve })
  const audio = { play: () => started }
  list.state.setVoiceRef('m2', audio)
  const playback = list.state.playVoice({ id: 'm2' })
  await list.at(200 * 72 + 44)
  expect(list.row('m0').exists()).toBe(true)
  expect(list.row('m1').exists()).toBe(true)
  expect(list.row('m2').exists()).toBe(true)
  expect(list.count()).toBeLessThan(24)
  startPlayback()
  await playback
  expect(list.state.playingVoiceId.value).toBe('m2')
  selection.mockReturnValue({ isCollapsed: true })
  document.dispatchEvent(new Event('selectionchange'))
  focus.blur()
  audio.onended()
  await tick()
  expect(list.row('m0').exists()).toBe(false)
  expect(list.row('m1').exists()).toBe(false)
  expect(list.row('m2').exists()).toBe(false)
  expect(list.observed.has(first)).toBe(false)
})
