<template>
  <div v-if="visit && atDestination" class="search-return">
    <button type="button" @click="back"><ArrowLeft :size="16" />{{ returnLabels[visit.view] || '返回查找结果' }}</button>
    <span v-if="visit.target.error || error" role="alert" :class="{ 'privacy-blur': privacyMode }">{{ error || visit.target.error }}</span>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { ArrowLeft } from '@lucide/vue'
import { storeToRefs } from 'pinia'
import { isNavigationFailure, NavigationFailureType } from 'vue-router'
import { useSearchVisit } from '~/composables/useSearchVisit'
import { useDesktopSuspended } from '~/composables/useDesktopSuspended'
import { useApplicationAccountsStore } from '~/stores/applicationAccounts'
import { useChatAccountsStore } from '~/stores/chatAccounts'
import { usePrivacyStore } from '~/stores/privacy'

const { visit, lookup, epoch, suspended, clear } = useSearchVisit()
const { privacyMode } = storeToRefs(usePrivacyStore())
const accounts = useApplicationAccountsStore()
const chat = useChatAccountsStore()
const error = ref('')
const route = useRoute()
const returnLabels = {
  review: '返回消息回顾',
  calls: '返回通话记录',
  payments: '返回转账与红包',
  revokes: '返回撤回记录',
  favorites: '返回收藏',
  library: '返回本地资料夹',
  matters: '返回事项状态面板',
  'export-missing': '返回导出任务',
  'sns-interactions': '返回与我有关',
}
const returnPath = computed(() => {
  const trip = visit.value
  if (!trip) return '/search'
  if (trip.view === 'calls') return '/calls'
  if (trip.view === 'payments') return '/payments'
  if (trip.view === 'revokes') return '/revokes'
  if (trip.view === 'favorites') return '/favorites'
  if (trip.view === 'library') return '/library'
  if (trip.view === 'matters') return '/matters'
  if (trip.view === 'export-missing') return trip.data?.returnPath || '/chat'
  if (trip.view === 'sns-interactions') return '/sns'
  return '/search'
})
const normalizePath = value => {
  try { return decodeURIComponent(String(value || '')) } catch { return String(value || '') }
}
const atDestination = computed(() => {
  if (!visit.value) return false
  const current = normalizePath(route.path)
  const dest = normalizePath(visit.value.path)
  return current === dest || current.startsWith(dest + '/')
})
watch(useDesktopSuspended(), value => {
  suspended.value = value
  if (value) { clear(); lookup.value = null; epoch.value++ }
}, { flush: 'sync', immediate: true })
watch(() => chat.selectedAccount, account => {
  if (visit.value && account !== visit.value.account) clear()
}, { flush: 'sync' })
watch([() => accounts.selectedAccount, () => accounts.revisions], () => {
  const trip = visit.value
  if (trip && (accounts.selectedAccount !== trip.account || (accounts.revisions[trip.account] || 0) !== trip.revision)) clear()
}, { flush: 'sync' })
watch(() => route.path, path => {
  if (visit.value?.returning && path.startsWith('/chat')) return
  if (!atDestination.value && (visit.value?.embedded || path.replace(/\/$/, '') !== returnPath.value.replace(/\/$/, ''))) clear()
})
watch(visit, trip => {
  error.value = ''
  if (trip && trip.revision == null) trip.revision = accounts.revisions[trip.account] || 0
}, { flush: 'sync' })
async function back() {
  const trip = visit.value
  try {
    if (trip.view === 'sns-interactions') {
      trip.returning = true
      return
    }
    if (trip.view === 'export-missing') {
      trip.returning = true
      const targetPath = trip.data?.returnPath || '/chat'
      if (trip.data?.source === 'jobs' && targetPath && route.path !== targetPath) {
        const result = await navigateTo(targetPath)
        if (result === false || (isNavigationFailure(result) && !isNavigationFailure(result, NavigationFailureType.duplicated))) {
          throw new Error('未能返回导出任务，请重试。')
        }
      }
      return
    }
    if (trip.embedded) {
      trip.returning = true
      if (trip.path !== '/chat') {
        const result = await navigateTo('/chat')
        if (result === false || isNavigationFailure(result)) throw new Error('未能返回聊天页，请重试。')
      }
      if (visit.value === trip) lookup.value = { account: trip.account, q: trip.q, view: trip.view }
      return
    }
    const result = await navigateTo(trip.view === 'attachments' ? '/search?view=attachments' : returnPath.value)
    if (result === false || isNavigationFailure(result)) throw new Error('未能返回查找结果，请重试。')
    if (visit.value === trip && (trip.view === 'library' || trip.view === 'matters')) clear()
  } catch (cause) {
    if (visit.value === trip) { trip.returning = false; error.value = cause.message }
  }
}
</script>

<style scoped>
.search-return { display:flex; align-items:center; gap:12px; flex:none; padding:6px 16px; background:var(--app-surface-muted); color:var(--app-text-primary); border-bottom:1px solid var(--app-border); font-size:13px; }
.search-return button { display:inline-flex; align-items:center; gap:6px; min-height:30px; white-space:nowrap; font-weight:600; }
.search-return button:hover { text-decoration:underline; }
.search-return [role=alert] { color:var(--danger-color,#b91c1c); overflow-wrap:anywhere; }
</style>
