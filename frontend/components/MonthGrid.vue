<template>
  <section class="month-grid" :aria-label="label">
    <div class="month-nav">
      <button type="button" aria-label="上个月" :disabled="month === '1971-01'" @click="shift(-1)">‹</button>
      <strong>{{ year }} 年 {{ number }} 月</strong>
      <button type="button" aria-label="下个月" :disabled="month === '9998-12'" @click="shift(1)">›</button>
      <button type="button" @click="emit('month', localDate().slice(0, 7))">本月</button>
    </div>
    <div class="days">
      <span v-for="weekday in '一二三四五六日'" :key="weekday" aria-hidden="true">{{ weekday }}</span>
      <template v-for="{ key, day, dateStr } in cells" :key="key">
        <button v-if="day" type="button" :aria-pressed="selected === dateStr" :data-day="dateStr"
          :aria-label="description(dateStr)" :title="description(dateStr)"
          :class="{ populated: counts[dateStr] }" :disabled="loading || (!allowEmpty && !counts[dateStr])"
          @click="emit('select', dateStr)">
          <span>{{ day }}</span><small>{{ loading ? '…' : counts[dateStr] || (incomplete ? '—' : '') }}</small>
        </button>
        <span v-else aria-hidden="true" />
      </template>
    </div>
  </section>
</template>
<script setup>
import { computed } from 'vue'
import { monthSlots } from '~/utils/monthSlots'
import { localDate } from '~/composables/useTimeMachine'
const props = defineProps({
  month: String, selected: String, label: String, counts: Object,
  loading: Boolean, incomplete: Boolean, allowEmpty: Boolean,
})
const emit = defineEmits(['month', 'select'])
const year = computed(() => Number(props.month.slice(0, 4)))
const number = computed(() => Number(props.month.slice(5)))
const cells = computed(() => monthSlots(year.value, number.value))
function shift(step) {
  emit('month', localDate(new Date(year.value, number.value - 1 + step, 1)).slice(0, 7))
}
function description(date) {
  if (props.loading) return date + ' 正在加载'
  const count = props.counts[date] || 0
  return `${date} ${props.incomplete ? '已确认 ' : ''}${count} 条${props.incomplete ? '，数据不完整' : ''}`
}
</script>
<style scoped>
.month-grid { color:var(--app-text-primary); min-width:0; }
.month-nav { display:flex; align-items:center; justify-content:space-between; margin-bottom:10px; gap:6px; }
.month-nav strong { font-size:14px; }
button { font:inherit; color:inherit; cursor:pointer; border-radius:7px; background:transparent; border:1px solid transparent; }
.month-nav button { min-width:28px; height:28px; padding:0 6px; border-color:var(--app-border); font-size:13px; }
.days { display:grid; grid-template-columns:repeat(7,minmax(0,1fr)); gap:3px; text-align:center; font-size:12px; }
.days > span { color:var(--app-text-secondary); }
.days button { padding:3px 0; min-width:0; display:flex; flex-direction:column; align-items:center; font-variant-numeric:tabular-nums; }
.days small { font-size:10px; line-height:14px; min-height:14px; }
.populated { background:rgba(7,193,96,.11); color:var(--app-accent); font-weight:600; }
button:disabled { opacity:.55; cursor:default; }
button:focus-visible,button:hover:not(:disabled) { border-color:var(--app-accent); }
button[aria-pressed=true] { background:#047857; color:white; }
</style>
