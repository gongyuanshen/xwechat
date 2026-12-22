export function buildMessageWindowLayout(rows, heights) {
  const keys = []
  const indices = new Map()
  const offsets = [0]
  let total = 0
  for (const row of rows) {
    const key = String(row.message.id)
    indices.set(key, keys.length)
    keys.push(key)
    total += heights.get(key) ?? (row.showTimeDivider ? 116 : 72)
    offsets.push(total)
  }
  return { keys, indices, offsets, total }
}

function boundary(offsets, height, afterEqual = false) {
  let low = 0
  let high = offsets.length
  while (low < high) {
    const middle = Math.floor((low + high) / 2)
    if (offsets[middle] < height || (afterEqual && offsets[middle] === height)) low = middle + 1
    else high = middle
  }
  return low
}

export function messageWindowSpan(layout, start, end) {
  const top = Math.min(layout.total, Math.max(0, start))
  const bottom = Math.min(layout.total, Math.max(top, end))
  const first = boundary(layout.offsets, top, true) - 1
  return [first, bottom > top ? boundary(layout.offsets, bottom) : first]
}

export function messageWindowItems(layout, spans) {
  const { keys, offsets } = layout
  const items = []
  const gap = (start, end) => {
    if (start < end) items.push({ key: 'gap:' + start, height: offsets[end] - offsets[start] })
  }
  let cursor = 0
  for (const [rawStart, rawEnd] of [...spans].sort(([a], [b]) => a - b)) {
    const start = Math.max(cursor, rawStart)
    const end = Math.min(keys.length, rawEnd)
    if (start >= end) continue
    gap(cursor, start)
    for (let index = start; index < end; index++) items.push({ key: 'message:' + keys[index], messageId: keys[index], index })
    cursor = end
  }
  gap(cursor, keys.length)
  return items
}
