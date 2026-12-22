<template>
  <div class="text-xs text-[var(--app-text-secondary)]">
    <p v-if="error" role="alert" class="text-[var(--app-danger-text,#b42318)]">{{ error }}</p>
    <template v-else>
      <MonthGrid label="朋友圈发帖日历" :month="month" :selected="selected" :counts="result?.counts || {}"
        :loading="!result" @month="emit('month', $event)" @select="emit('select', $event)" />
      <p role="status">{{ result ? `本月 ${result.total} 条 · ${result.activeDays} 天有动态` : '正在统计动态…' }}</p>
      <p v-if="result && (result.missingTime || result.unreadable)" class="mt-1">
        未归日：{{ result.missingTime }} 条无发帖时间，{{ result.unreadable }} 条记录不可读。
      </p>
    </template>
  </div>
</template>

<script setup>
import { ref, watch } from 'vue'
import MonthGrid from '~/components/MonthGrid.vue'

const props = defineProps({
  account: String, version: String, author: String, filters: Object, month: String, selected: String,
})
const emit = defineEmits(['month', 'select'])
const api = useApi()
const result = ref(null)
const error = ref('')

watch(() => [props.account, props.version, props.author, props.filters, props.month],
  async ([account, version, author, filters, value], _, onCleanup) => {
    const controller = new AbortController()
    const { signal } = controller
    onCleanup(() => controller.abort())
    result.value = null
    error.value = ''
    const [year, month] = value.split('-').map(Number)
    try {
      const data = await api.listSnsCalendar({
        account, year, month, source: 'decrypted', usernames: author ? [author] : [],
        ...(filters.post_id ? {} : filters), snapshot_version: version, signal,
      })
      if (signal.aborted) return
      if (data.account !== account || data.snapshotVersion !== version || data.year !== year || data.month !== month
        || !data.counts || !Number.isInteger(data.total) || !Number.isInteger(data.activeDays)) {
        throw new Error('朋友圈日历与当前时间线不一致，请刷新。')
      }
      result.value = data
    } catch (cause) {
      if (!signal.aborted) error.value = cause.message
    }
  }, { immediate: true })
</script>
