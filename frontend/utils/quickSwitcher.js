// Pure filtering, scoring, and navigation helpers for Ctrl+K quick session switcher.

function normalizeText(value) {
  return String(value || '').trim().toLowerCase()
}

function scoreContactMatch(contact, query) {
  if (!query) return 1
  const name = normalizeText(contact?.name)
  const remark = normalizeText(contact?.remark)
  const nickname = normalizeText(contact?.nickname)
  const username = normalizeText(contact?.username || contact?.id)
  const enterprise = normalizeText(contact?.enterpriseName)
  const lastMessage = normalizeText(contact?.lastMessage)

  if (name === query || remark === query || nickname === query || username === query) return 100
  if (name.startsWith(query) || remark.startsWith(query) || nickname.startsWith(query)) return 80
  if (username.startsWith(query) || enterprise.startsWith(query)) return 65
  if (name.includes(query) || remark.includes(query) || nickname.includes(query)) return 50
  if (enterprise.includes(query) || username.includes(query)) return 35
  if (lastMessage.includes(query)) return 20
  return 0
}

export function filterQuickSwitcherContacts(contacts, rawQuery = '', { limit = 50 } = {}) {
  const list = Array.isArray(contacts) ? contacts : []
  const query = normalizeText(rawQuery)
  if (!query) {
    return list.slice(0, Math.max(1, Number(limit) || 50))
  }

  const scored = []
  for (let index = 0; index < list.length; index += 1) {
    const contact = list[index]
    if (!contact) continue
    const score = scoreContactMatch(contact, query)
    if (score <= 0) continue
    scored.push({ contact, score, index })
  }

  scored.sort((a, b) => {
    if (b.score !== a.score) return b.score - a.score
    const topDiff = Number(!!b.contact.isTop) - Number(!!a.contact.isTop)
    if (topDiff !== 0) return topDiff
    return a.index - b.index
  })

  return scored.slice(0, Math.max(1, Number(limit) || 50)).map((entry) => entry.contact)
}

export function stepQuickSwitcherIndex(currentIndex, count, delta) {
  const total = Number(count) || 0
  if (total <= 0) return -1
  const cur = Number.isInteger(currentIndex) && currentIndex >= 0 && currentIndex < total ? currentIndex : 0
  return (cur + delta + total) % total
}
