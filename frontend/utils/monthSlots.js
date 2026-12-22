// Six Monday-first weeks, shared by chat, tasks and Moments.
export function monthSlots(year, month) {
  const days = new Date(year, month, 0).getDate()
  const offset = (new Date(year, month - 1, 1).getDay() + 6) % 7
  const prefix = `${year}-${String(month).padStart(2, '0')}`
  return Array.from({ length: 42 }, (_, index) => {
    const day = index - offset + 1
    if (day < 1 || day > days) return { key: `e:${year}-${month}:${index}`, day: '', dateStr: '' }
    const dateStr = `${prefix}-${String(day).padStart(2, '0')}`
    return { key: dateStr, day: String(day), dateStr }
  })
}
