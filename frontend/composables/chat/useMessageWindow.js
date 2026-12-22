import { computed, nextTick, onMounted, onScopeDispose, ref, shallowRef, unref, watch } from 'vue'
import { buildMessageWindowLayout, messageWindowItems, messageWindowSpan } from '~/lib/chat/message-window-layout'

const WINDOW_THRESHOLD = 96
const OVERSCAN = 480
const ROW = '[data-message-window-key]'
const paint = () => new Promise(resolve => requestAnimationFrame(resolve))

export const useMessageWindow = (state, body) => {
  const value = key => unref(state[key])
  const rows = computed(() => value('renderMessages'))
  const scope = computed(() => JSON.stringify([value('selectedAccount'), value('selectedContact')?.username]))
  const heights = shallowRef(new Map())
  const viewport = shallowRef({ start: 0, height: 640 })
  const focus = ref('')
  const selection = shallowRef([])
  const drag = shallowRef([])
  const disclosures = shallowRef(new Set())
  const requested = shallowRef(new Map())
  const elements = new Map()
  let dragging = false
  let observer
  let width
  let syncedTop
  let cachedOrigin
  let scrollCallbackRaf = 0
  let pendingScrollEvent = null
  let atEnd = false
  let revision = 0

  const layout = computed(() => buildMessageWindowLayout(rows.value, heights.value))
  const windowed = computed(() => rows.value.length > WINDOW_THRESHOLD)
  let lastVisibilitySpan = null
  const visibilitySpan = computed(() => {
    const next = windowed.value
      ? messageWindowSpan(
          layout.value,
          viewport.value.start - OVERSCAN,
          viewport.value.start + viewport.value.height + OVERSCAN
        )
      : [0, rows.value.length]
    if (lastVisibilitySpan && lastVisibilitySpan[0] === next[0] && lastVisibilitySpan[1] === next[1]) {
      return lastVisibilitySpan
    }
    lastVisibilitySpan = next
    return next
  })
  const rowRange = (keys, current) => {
    const indices = keys.map(key => current.indices.get(key)).filter(index => index !== undefined)
    return indices.length ? [Math.min(...indices), Math.max(...indices) + 1] : null
  }
  const items = computed(() => {
    const current = layout.value
    const spans = [visibilitySpan.value]
    for (const keys of [selection.value, drag.value]) {
      const span = rowRange(keys, current)
      if (span) spans.push(span)
    }
    const pins = new Set([...requested.value.values(), ...disclosures.value, focus.value])
    const voices = new Set(value('pendingVoiceStarts')?.values())
    if (value('playingVoiceId')) voices.add(value('playingVoiceId'))
    const group = value('activeImageGroupTransitionKey')
    if (voices.size || group) {
      for (const { message } of rows.value) {
        if ((voices.size && (voices.has(String(message.id)) || voices.has(state.getQuoteVoiceId?.(message)))) ||
            (group && message.imageGroupKey === group)) pins.add(String(message.id))
      }
    }
    for (const key of pins) {
      const index = current.indices.get(key)
      if (index !== undefined) spans.push([index, index + 1])
    }
    return messageWindowItems(current, spans)
  })

  const cancelScrollCallbackRaf = () => {
    if (scrollCallbackRaf) {
      if (typeof cancelAnimationFrame === 'function') cancelAnimationFrame(scrollCallbackRaf)
      scrollCallbackRaf = 0
    }
    pendingScrollEvent = null
  }
  const invalidateOrigin = () => { cachedOrigin = undefined }
  const origin = container => {
    if (cachedOrigin !== undefined) return cachedOrigin
    cachedOrigin = body.value.getBoundingClientRect().top -
      container.getBoundingClientRect().top + container.scrollTop - container.clientTop
    return cachedOrigin
  }
  const followEnd = () => atEnd && !requested.value.size && !value('positioningMessage') &&
    !value('searchContext')?.active && !value('imageGroupTransitioning')
  const sync = () => {
    const container = value('messageContainerRef')
    if (!container || !body.value || !container.clientHeight) return
    syncedTop = container.scrollTop
    const height = container.clientHeight
    atEnd = container.scrollHeight - syncedTop - height <= 2
    if (!windowed.value) {
      if (viewport.value.height !== height) viewport.value = { start: 0, height }
      return
    }
    const start = syncedTop - origin(container)
    if (viewport.value.start !== start || viewport.value.height !== height) viewport.value = { start, height }
  }
  const onScroll = event => {
    // Chromium can scroll to its own anchor after reflow, before ResizeObserver runs.
    const pane = event.currentTarget
    // An already measured scroll can arrive after another image grows. Only a new position
    // should change the reader's tail preference before the next resize callback.
    const samePane = width === undefined || (pane.clientWidth === width && pane.clientHeight === viewport.value.height)
    if (samePane && pane.scrollTop !== syncedTop) sync()
    if (dragging) {
      const current = layout.value
      const [start, end] = visibilitySpan.value
      const span = rowRange([...drag.value, current.keys[start], current.keys[end - 1]], current)
      if (span) drag.value = [current.keys[span[0]], current.keys[span[1] - 1]]
    }
    if (typeof requestAnimationFrame === 'function') {
      pendingScrollEvent = {
        type: event?.type || 'scroll',
        target: event?.target || pane,
        currentTarget: pane,
      }
      if (!scrollCallbackRaf) {
        scrollCallbackRaf = requestAnimationFrame(() => {
          scrollCallbackRaf = 0
          const nextEvent = pendingScrollEvent
          pendingScrollEvent = null
          if (nextEvent) state.onMessageScroll(nextEvent)
        })
      }
      return
    }
    return state.onMessageScroll(event)
  }

  watch(
    () => [Boolean(value('hasMoreMessages')), Boolean(value('sendOperationsError'))],
    () => { invalidateOrigin() }
  )

  // Position is defined by a row key, not the changing total height of history.
  watch([scope, layout], ([accountConversation, current], [previousScope, previous]) => {
    invalidateOrigin()
    const container = value('messageContainerRef')
    const version = ++revision
    // A fully mounted list has no estimated spacer to compensate. Let its existing
    // DOM scroll behavior and explicit history paging own the viewport.
    if ((previous.keys.length <= WINDOW_THRESHOLD && current.keys.length <= WINDOW_THRESHOLD) ||
        accountConversation !== previousScope || !container?.clientHeight || !body.value ||
        !previous.keys.length || !current.keys.length || requested.value.size || value('imageGroupTransitioning')) return
    const start = container.scrollTop - origin(container)
    const [first] = messageWindowSpan(previous, start, start + 1)
    const key = previous.keys[first]
    const index = current.indices.get(key)
    if (index === undefined) return
    const prepended = current.indices.get(previous.keys[0]) > 0
    const padding = Number.parseFloat(getComputedStyle(container).paddingBottom) || 0
    // A wider pane may already be shorter than the previous virtual layout.
    const atBottom = followEnd() || start + container.clientHeight >= previous.total + padding - 2
    if (current.offsets[index] === previous.offsets[first] && (!atBottom || current.total === previous.total)) return
    const scrollTop = container.scrollTop
    nextTick(() => {
      if (version !== revision || accountConversation !== scope.value ||
          container !== value('messageContainerRef') || !body.value || requested.value.size ||
          Math.abs(container.scrollTop - scrollTop) > 2) return
      container.scrollTop = atBottom && !prepended ? container.scrollHeight
        : origin(container) + current.offsets[index] + start - previous.offsets[first]
      sync()
    })
  })

  const releaseDrag = () => {
    dragging = false
    captureSelection()
    drag.value = []
  }
  const ownerKey = node => (node?.nodeType === 1 ? node : node?.parentElement)
    ?.closest(ROW)?.getAttribute('data-message-window-key') || ''
  const captureSelection = () => {
    const selected = document.getSelection()
    const container = value('messageContainerRef')
    if (!selected || selected.isCollapsed || !container?.contains(selected.anchorNode) ||
        !container.contains(selected.focusNode)) {
      selection.value = []
      return
    }
    selection.value = [ownerKey(selected.anchorNode), ownerKey(selected.focusNode)]
  }
  const startDrag = event => {
    if (event.button === 0 && ownerKey(event.target) &&
        !event.target.closest?.('button, a, input, textarea, select, [contenteditable], audio, video')) {
      dragging = true
      const [start, end] = visibilitySpan.value
      drag.value = [layout.value.keys[start], layout.value.keys[end - 1]]
    }
  }
  const onFocus = event => {
    focus.value = ownerKey(event.type === 'focusout' ? event.relatedTarget : event.target)
  }
  const onDisclosure = event => {
    if (!event.target.closest?.('details, [data-testid="solitaire-toggle"]')) return
    const key = ownerKey(event.target)
    const accountConversation = scope.value
    nextTick(() => {
      if (!key || accountConversation !== scope.value) return
      const expanded = elements.get(key)?.querySelector('details[open], [data-testid="solitaire-toggle"][aria-expanded="true"]')
      const next = new Set(disclosures.value)
      if (expanded) next.add(key)
      else next.delete(key)
      disclosures.value = next
    })
  }
  const rowElement = (key, element) => {
    const old = elements.get(key)
    if (old === element) return
    if (old) observer?.unobserve(old)
    if (element) {
      elements.set(key, element)
      observer?.observe(element)
    } else {
      elements.delete(key)
    }
  }
  const bridge = {
    controlsScroll: () => windowed.value,
    async mountForScroll(key) {
      const current = layout.value
      const index = current.indices.get(key)
      if (index === undefined) return null
      const id = Symbol()
      requested.value = new Map(requested.value).set(id, key)
      const [start, end] = visibilitySpan.value
      const container = value('messageContainerRef')
      if (windowed.value && (index < start || index >= end) && container?.clientHeight && body.value) {
        // Bring in the target's neighboring rows so their real heights are measured
        // before the caller requests the exact DOM scroll and verifies visibility.
        invalidateOrigin()
        container.scrollTop = origin(container) + current.offsets[index] - container.clientHeight / 2
        sync()
        await nextTick()
        await paint()
        await paint()
      }
      await nextTick()
      return () => {
        sync()
        const next = new Map(requested.value)
        next.delete(id)
        requested.value = next
      }
    }
  }
  watch(scope, () => {
    ++revision
    cancelScrollCallbackRaf()
    invalidateOrigin()
    syncedTop = undefined
    atEnd = false
    heights.value = new Map()
    requested.value = new Map()
    disclosures.value = new Set()
    dragging = false
    drag.value = selection.value = []
    focus.value = ''
  }, { flush: 'sync' })

  onMounted(() => {
    const container = value('messageContainerRef')
    if (state.messageWindow) state.messageWindow.value = bridge
    observer = new ResizeObserver(entries => {
      const newWidth = container.clientWidth
      // A cached conversation temporarily has no viewport; the width did not change.
      if (!newWidth || !container.clientHeight) return
      invalidateOrigin()
      const currentHeights = heights.value
      const resized = width !== undefined && newWidth !== width
      // Reflow has already changed scrollHeight. Use the position before the pane resized.
      const paneResized = resized || viewport.value.height !== container.clientHeight
      let contentResized = false
      let measured = resized ? new Map() : null
      width = newWidth
      // Mounted rows are measured together; a width change invalidates offscreen measurements.
      for (const element of resized ? elements.values() : entries.map(entry => entry.target)) {
        const key = element.getAttribute('data-message-window-key')
        if (!key || elements.get(key) !== element) continue
        const height = element.offsetHeight
        const prevHeight = resized ? undefined : currentHeights.get(key)
        // A late media decode can grow a mounted row without resizing the pane.
        if (!windowed.value && height > 0 && prevHeight !== undefined && prevHeight !== height) contentResized = true
        if (height > 0 && (resized || prevHeight !== height)) {
          if (!measured) measured = new Map(currentHeights)
          measured.set(key, height)
        }
      }
      if ((paneResized || contentResized) && followEnd()) state.scrollToBottom()
      if (measured && (!resized || measured.size !== currentHeights.size ||
          [...measured].some(([key, height]) => currentHeights.get(key) !== height))) {
        heights.value = measured
      }
      sync()
    })
    observer.observe(container)
    observer.observe(body.value)
    for (const element of elements.values()) observer.observe(element)
    document.addEventListener('selectionchange', captureSelection)
    window.addEventListener('pointerup', releaseDrag)
    window.addEventListener('pointercancel', releaseDrag)
    sync()
  })
  onScopeDispose(() => {
    ++revision
    cancelScrollCallbackRaf()
    if (state.messageWindow?.value === bridge) state.messageWindow.value = null
    observer?.disconnect()
    if (typeof document !== 'undefined') {
      document.removeEventListener('selectionchange', captureSelection)
      window.removeEventListener('pointerup', releaseDrag)
      window.removeEventListener('pointercancel', releaseDrag)
    }
  })

  return { items, rows, windowed, rowElement, onScroll, startDrag, onFocus, onDisclosure }
}
