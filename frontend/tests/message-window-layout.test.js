import { expect, it } from 'vitest'
import { buildMessageWindowLayout, messageWindowItems, messageWindowSpan } from '~/lib/chat/message-window-layout'

const messages = count => Array.from({ length: count }, (_, i) => ({ message: { id: i }, showTimeDivider: i === 0 }))

it('reserves measured heights by message identity and estimates the rest after a prepend', () => {
  const rows = messages(3)
  const measured = new Map([['1', 135]])
  const prefix = { message: { id: 'old' }, showTimeDivider: true }
  rows[0].showTimeDivider = false
  const layout = buildMessageWindowLayout([prefix, ...rows], measured)
  expect(layout.keys).toEqual(['old', '0', '1', '2'])
  expect(layout.indices.get('1')).toBe(2)
  expect(layout.offsets).toEqual([0, 116, 188, 323, 395])
  expect(layout.total).toBe(395)
  expect(buildMessageWindowLayout(rows, new Map()).offsets).toEqual([0, 72, 144, 216])
})

it('finds intersections without including rows touching an exact viewport boundary', () => {
  const layout = buildMessageWindowLayout(messages(3), new Map())
  expect(messageWindowSpan(layout, 116, 188)).toEqual([1, 2])
  expect(messageWindowSpan(layout, 115.5, 116.5)).toEqual([0, 2])
  expect(messageWindowSpan(layout, -40, 1)).toEqual([0, 1])
  expect(messageWindowSpan(layout, 260, 400)).toEqual([3, 3])
  expect(messageWindowSpan(layout, 130, 130)).toEqual([1, 1])
  const empty = buildMessageWindowLayout([], new Map())
  expect(messageWindowSpan(empty, -10, 20)).toEqual([0, 0])
  expect(messageWindowItems(empty, [[0, 0]])).toEqual([])
})

it('keeps disjoint pinned rows mounted without expanding the main rendered window', () => {
  const layout = buildMessageWindowLayout(messages(1000), new Map())
  const visible = messageWindowSpan(layout, layout.offsets[200], layout.offsets[208])
  const items = messageWindowItems(layout, [visible, [3, 4], [207, 209], [992, 994], [993, 995]])
  const rows = items.filter(x => 'index' in x).map(x => x.index)
  expect(rows).toEqual([3, 200, 201, 202, 203, 204, 205, 206, 207, 208, 992, 993, 994])
  expect(items.filter(x => 'height' in x).map(x => x.key)).toEqual(['gap:0', 'gap:4', 'gap:209', 'gap:995'])
  expect(items.reduce((size, item) => size + (item.height ?? (layout.offsets[item.index + 1] - layout.offsets[item.index])), 0))
    .toBe(layout.total)
})
