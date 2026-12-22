import { unref } from 'vue'
import { isNavigationFailure, NavigationFailureType } from 'vue-router'
import { useChatAccountsStore } from '~/stores/chatAccounts'

// Only the explicit trip from a result to its source owns a return position.
// Object identity distinguishes two visits even when their query strings match.
export const useSearchVisit = () => {
  const visit = useState('search-visit', () => null)
  const lookup = useState('chat-lookup', () => null)
  const epoch = useState('search-epoch', () => 0)
  const suspended = useState('search-suspended', () => false)
  const chat = useChatAccountsStore()
  const navigation = useState('ai-navigation-target', () => null)
  const library = useState('library-navigation-target', () => null)
  const clear = () => {
    if (!visit.value) return
    const { target, controller } = visit.value
    controller.abort()
    if (navigation.value === target) navigation.value = null
    if (library.value === target) library.value = null
    visit.value = null
  }
  const open = async ({ props, view, data, row, path, target }) => {
    clear()
    const controller = new AbortController()
    const { account, revision, q, start, end, embedded } = props
    if (suspended.value) throw new Error('应用已锁定或正在切换资料。')
    // Opening an original is the only action that may switch chat accounts.
    // Never do this in an asynchronous page-load callback.
    if (path !== '/library' && unref(chat.selectedAccount) !== account) chat.setSelectedAccount(account)
    const scroll = row?.closest?.('[data-search-scroll]') || null
    const key = row?.dataset?.searchKey ?? data?.key ?? ''
    const top = row ? row.getBoundingClientRect().top - (scroll?.getBoundingClientRect().top ?? 0) : (data?.top ?? 0)
    visit.value = { account, revision, q, start, end, view, data, path, target, controller, embedded,
      returning: false, key, top }
    const trip = visit.value
    if (path === '/chat') {
      if (embedded) lookup.value = null
      navigation.value = { ...target, signal: controller.signal }
      trip.target = navigation.value
      if (embedded) return
    } else if (path === '/library') library.value = target
    else if (path === '/sns' && embedded) {
      trip.target = { ...target, signal: controller.signal }
      return
    }
    try {
      const result = await navigateTo(path)
      if (result === false || (isNavigationFailure(result) && !isNavigationFailure(result, NavigationFailureType.duplicated))) {
        throw new Error('未能打开来源，请重新点击。')
      }
    } catch (cause) {
      if (visit.value !== trip) return
      clear()
      throw cause
    }
  }
  return { visit, lookup, epoch, suspended, clear, open }
}

export function restoreSearchPosition(scroll, trip) {
  const row = [...scroll.querySelectorAll('[data-search-key]')].find(node => node.dataset.searchKey === trip.key)
  if (!row) throw new Error('刚才查看的条目已不在结果中，请重新查询。')
  scroll.scrollTop += row.getBoundingClientRect().top - scroll.getBoundingClientRect().top - trip.top
  row.querySelector('[data-search-open]').focus({ preventScroll: true })
}
