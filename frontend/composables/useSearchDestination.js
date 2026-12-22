import { computed, nextTick } from 'vue'

export function useSearchDestination(path, account) {
  const visit = useState('search-visit', () => null)
  const target = computed(() => {
    const trip = visit.value
    return trip?.path === path && trip.account === account.value && !trip.controller.signal.aborted ? trip.target : null
  })
  function verify(original, response) {
    if (target.value !== original || !original.snapshotGeneration || response.account !== original.account ||
        response.snapshotGeneration !== original.snapshotGeneration) {
      throw new Error('账号或资料快照已变化，请返回重新查找。')
    }
  }
  async function focus(original) {
    await nextTick()
    if (target.value !== original) return
    const row = document.querySelector('[data-search-original]')
    if (!row) throw new Error('原条目未能显示，请返回重新查找。')
    row.scrollIntoView({ block: 'center', inline: 'nearest' })
    row.focus({ preventScroll: true })
  }
  return { target, verify, focus }
}
