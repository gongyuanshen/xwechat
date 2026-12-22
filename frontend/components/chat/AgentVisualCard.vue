<template>
  <section
    class="agent-visual-card bento-card"
    :class="`is-${card.type}`"
    :data-card-type="card.type"
    role="region"
    :aria-label="privacyMode ? typeLabel : card.title"
  >
    <header class="agent-vc-header">
      <div class="agent-vc-heading">
        <span class="agent-vc-type-badge">{{ typeLabel }}</span>
        <h4 class="agent-vc-title" :class="{ 'privacy-blur': privacyMode }">{{ card.title }}</h4>
      </div>
      <p v-if="card.subtitle" class="agent-vc-subtitle" :class="{ 'privacy-blur': privacyMode }">{{ card.subtitle }}</p>
    </header>

    <div v-if="card.type === 'metrics'" class="agent-vc-metrics">
      <article
        v-for="(item, index) in card.items"
        :key="index"
        class="agent-vc-metric-item"
        data-card-item="metric"
      >
        <div class="agent-vc-metric-head">
          <span class="agent-vc-metric-label" :class="{ 'privacy-blur': privacyMode }">{{ item.label }}</span>
          <div class="agent-vc-sources">
            <button
              v-for="chip in item.chips"
              :key="chip.id"
              type="button"
              class="agent-ref agent-card-ref"
              :data-source="chip.id"
              aria-haspopup="dialog"
              aria-expanded="false"
              :aria-label="`查看来源 ${chip.number}`"
            >
              <img v-if="chip.avatar" :src="chip.avatar" alt="" loading="lazy" />
              <span>{{ chip.number }}</span>
            </button>
          </div>
        </div>
        <div class="agent-vc-metric-body">
          <strong class="agent-vc-metric-value" :class="{ 'privacy-blur': privacyMode }">
            {{ item.value }}<small v-if="item.unit" class="agent-vc-metric-unit">{{ item.unit }}</small>
          </strong>
          <span
            v-if="item.delta"
            class="agent-vc-metric-delta"
            :class="[item.trend ? `is-${item.trend}` : '', { 'privacy-blur': privacyMode }]"
          >{{ item.delta }}</span>
        </div>
        <p v-if="item.note" class="agent-vc-metric-note" :class="{ 'privacy-blur': privacyMode }">{{ item.note }}</p>
      </article>
    </div>

    <div v-else-if="card.type === 'comparison_table'" class="agent-vc-table-wrap">
      <table class="agent-vc-table">
        <thead>
          <tr>
            <th v-for="(column, colIdx) in card.columns" :key="colIdx" scope="col">
              <span :class="{ 'privacy-blur': privacyMode }">{{ column }}</span>
            </th>
            <th scope="col" class="agent-vc-source-col">来源</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(row, rowIdx) in card.rows" :key="rowIdx" data-card-item="row">
            <th scope="row">
              <span :class="{ 'privacy-blur': privacyMode }">{{ row.cells[0] }}</span>
            </th>
            <td v-for="(cell, cellIdx) in row.cells.slice(1)" :key="cellIdx">
              <span :class="{ 'privacy-blur': privacyMode }">{{ cell }}</span>
            </td>
            <td class="agent-vc-source-cell">
              <div class="agent-vc-sources">
                <button
                  v-for="chip in row.chips"
                  :key="chip.id"
                  type="button"
                  class="agent-ref agent-card-ref"
                  :data-source="chip.id"
                  aria-haspopup="dialog"
                  aria-expanded="false"
                  :aria-label="`查看来源 ${chip.number}`"
                >
                  <img v-if="chip.avatar" :src="chip.avatar" alt="" loading="lazy" />
                  <span>{{ chip.number }}</span>
                </button>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <div v-else-if="card.type === 'breakdown'" class="agent-vc-breakdown">
      <p v-if="card.total_label" class="agent-vc-breakdown-total" :class="{ 'privacy-blur': privacyMode }">{{ card.total_label }}</p>
      <ul class="agent-vc-breakdown-list">
        <li
          v-for="(item, index) in card.items"
          :key="index"
          class="agent-vc-breakdown-item"
          data-card-item="breakdown"
        >
          <div class="agent-vc-breakdown-head">
            <span class="agent-vc-breakdown-label" :class="{ 'privacy-blur': privacyMode }">{{ item.label }}</span>
            <span class="agent-vc-breakdown-meta" :class="{ 'privacy-blur': privacyMode }">
              {{ item.display_value }}<template v-if="item.display_value !== `${item.percent}%`"> · {{ item.percent }}%</template>
            </span>
            <div class="agent-vc-sources">
              <button
                v-for="chip in item.chips"
                :key="chip.id"
                type="button"
                class="agent-ref agent-card-ref"
                :data-source="chip.id"
                aria-haspopup="dialog"
                aria-expanded="false"
                :aria-label="`查看来源 ${chip.number}`"
              >
                <img v-if="chip.avatar" :src="chip.avatar" alt="" loading="lazy" />
                <span>{{ chip.number }}</span>
              </button>
            </div>
          </div>
          <div
            class="agent-vc-bar-track"
            role="progressbar"
            aria-valuemin="0"
            aria-valuemax="100"
            :aria-valuenow="safePercent(item.percent)"
            :aria-label="privacyMode ? '占比条' : `${item.label} ${safePercent(item.percent)}%`"
          >
            <div class="agent-vc-bar-fill" :style="{ width: `${safePercent(item.percent)}%` }" />
          </div>
          <p v-if="item.note" class="agent-vc-breakdown-note" :class="{ 'privacy-blur': privacyMode }">{{ item.note }}</p>
        </li>
      </ul>
    </div>

    <ol v-else-if="card.type === 'timeline'" class="agent-vc-timeline">
      <li
        v-for="(eventItem, index) in card.events"
        :key="index"
        class="agent-vc-timeline-item"
        :class="eventItem.status ? `is-${eventItem.status}` : ''"
        data-card-item="timeline"
      >
        <span class="agent-vc-timeline-dot" aria-hidden="true" />
        <div class="agent-vc-timeline-content">
          <div class="agent-vc-timeline-meta">
            <time class="agent-vc-timeline-time" :class="{ 'privacy-blur': privacyMode }">{{ eventItem.time }}</time>
            <span v-if="eventItem.actor" class="agent-vc-timeline-actor" :class="{ 'privacy-blur': privacyMode }">{{ eventItem.actor }}</span>
            <span v-if="statusLabel(eventItem.status)" class="agent-vc-timeline-status" :class="`is-${eventItem.status}`">{{ statusLabel(eventItem.status) }}</span>
            <div class="agent-vc-sources">
              <button
                v-for="chip in eventItem.chips"
                :key="chip.id"
                type="button"
                class="agent-ref agent-card-ref"
                :data-source="chip.id"
                aria-haspopup="dialog"
                aria-expanded="false"
                :aria-label="`查看来源 ${chip.number}`"
              >
                <img v-if="chip.avatar" :src="chip.avatar" alt="" loading="lazy" />
                <span>{{ chip.number }}</span>
              </button>
            </div>
          </div>
          <strong class="agent-vc-timeline-title" :class="{ 'privacy-blur': privacyMode }">{{ eventItem.title }}</strong>
          <p v-if="eventItem.detail" class="agent-vc-timeline-detail" :class="{ 'privacy-blur': privacyMode }">{{ eventItem.detail }}</p>
        </div>
      </li>
    </ol>

    <footer v-if="card.conclusions?.length" class="agent-vc-conclusions">
      <ul class="agent-vc-conclusion-list">
        <li
          v-for="(point, index) in card.conclusions"
          :key="index"
          class="agent-vc-conclusion-item"
          data-card-item="conclusion"
        >
          <span class="agent-vc-conclusion-text" :class="{ 'privacy-blur': privacyMode }">{{ point.text }}</span>
          <div class="agent-vc-sources">
            <button
              v-for="chip in point.chips"
              :key="chip.id"
              type="button"
              class="agent-ref agent-card-ref"
              :data-source="chip.id"
              aria-haspopup="dialog"
              aria-expanded="false"
              :aria-label="`查看来源 ${chip.number}`"
            >
              <img v-if="chip.avatar" :src="chip.avatar" alt="" loading="lazy" />
              <span>{{ chip.number }}</span>
            </button>
          </div>
        </li>
      </ul>
    </footer>
  </section>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  card: { type: Object, required: true },
  privacyMode: Boolean,
})

const TYPE_LABELS = Object.freeze({
  metrics: '指标卡',
  comparison_table: '多会话对比',
  breakdown: '占比分布',
  timeline: '时间轴',
})

const STATUS_LABELS = Object.freeze({
  confirmed: '已确认',
  pending: '待确认',
  changed: '已变更',
  cancelled: '已取消',
  info: '说明',
})

const typeLabel = computed(() => TYPE_LABELS[props.card?.type] || '结构化卡片')
const statusLabel = status => STATUS_LABELS[status] || ''
const safePercent = value => {
  const num = Number(value)
  if (!Number.isFinite(num)) return 0
  return Math.max(0, Math.min(100, Math.round(num * 10) / 10))
}
</script>

<style scoped>
.agent-visual-card {
  margin: 14px 0;
  padding: 14px;
  border-radius: 16px;
  color: var(--txt-1, var(--app-text-primary, #132921));
  font-size: 13px;
  line-height: 1.55;
}
.agent-vc-header {
  margin-bottom: 12px;
}
.agent-vc-heading {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.agent-vc-type-badge {
  flex: none;
  padding: 1px 8px;
  border-radius: 999px;
  background: var(--accent-soft, rgba(18, 158, 104, 0.14));
  color: var(--accent, #0e8254);
  font-size: 11px;
  font-weight: 500;
}
.agent-vc-title {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  color: var(--txt-1, var(--app-text-primary, #132921));
  overflow-wrap: anywhere;
}
.agent-vc-subtitle {
  margin: 4px 0 0;
  font-size: 12px;
  color: var(--txt-2, var(--app-text-secondary, #466359));
  overflow-wrap: anywhere;
}
.agent-vc-sources {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px;
  flex-shrink: 0;
}
.agent-vc-metrics {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 10px;
}
.agent-vc-metric-item {
  padding: 10px 12px;
  border: 1px solid var(--bento-border, var(--island-border, #dce7e2));
  border-radius: 12px;
  background: color-mix(in srgb, var(--bento-bg, #ffffff) 78%, var(--track-bg, rgba(202, 228, 220, 0.46)));
  min-width: 0;
}
.agent-vc-metric-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 6px;
}
.agent-vc-metric-label {
  font-size: 12px;
  color: var(--txt-2, var(--app-text-secondary, #466359));
  overflow-wrap: anywhere;
}
.agent-vc-metric-body {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 6px;
}
.agent-vc-metric-value {
  font-size: 18px;
  font-weight: 650;
  font-variant-numeric: tabular-nums;
  color: var(--txt-1, var(--app-text-primary, #132921));
  overflow-wrap: anywhere;
}
.agent-vc-metric-unit {
  margin-left: 2px;
  font-size: 12px;
  font-weight: 400;
  color: var(--txt-3, var(--app-text-secondary, #69837a));
}
.agent-vc-metric-delta {
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 999px;
  background: color-mix(in srgb, var(--txt-2, #466359) 12%, transparent);
  color: var(--txt-2, var(--app-text-secondary, #466359));
}
.agent-vc-metric-delta.is-up {
  background: var(--accent-soft, rgba(18, 158, 104, 0.14));
  color: var(--accent, #0e8254);
}
.agent-vc-metric-delta.is-down {
  background: color-mix(in srgb, var(--app-danger, #b95039) 14%, transparent);
  color: var(--app-danger, #b95039);
}
.agent-vc-metric-note {
  margin: 6px 0 0;
  font-size: 12px;
  color: var(--txt-3, var(--app-text-secondary, #69837a));
  overflow-wrap: anywhere;
}
.agent-vc-table-wrap {
  overflow-x: auto;
  scrollbar-width: thin;
  border-radius: 11px;
  border: 1px solid var(--hairline, var(--island-border, #dce7e2));
}
.agent-vc-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}
.agent-vc-table th,
.agent-vc-table td {
  padding: 7px 9px;
  border: 1px solid var(--hairline, var(--island-border, #dce7e2));
  text-align: left;
  vertical-align: top;
  overflow-wrap: anywhere;
}
.agent-vc-table thead th {
  background: var(--track-bg, rgba(202, 228, 220, 0.46));
  color: var(--txt-1, var(--app-text-primary, #132921));
  font-weight: 600;
  white-space: nowrap;
}
.agent-vc-table tbody th {
  font-weight: 500;
}
.agent-vc-source-col,
.agent-vc-source-cell {
  white-space: nowrap;
  width: 1%;
}
.agent-vc-breakdown-total {
  margin: 0 0 8px;
  font-size: 12px;
  color: var(--txt-2, var(--app-text-secondary, #466359));
}
.agent-vc-breakdown-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 10px;
}
.agent-vc-breakdown-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 10px;
  margin-bottom: 5px;
}
.agent-vc-breakdown-label {
  font-weight: 500;
  margin-right: auto;
  color: var(--txt-1, var(--app-text-primary, #132921));
  overflow-wrap: anywhere;
}
.agent-vc-breakdown-meta {
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  color: var(--txt-2, var(--app-text-secondary, #466359));
}
.agent-vc-bar-track {
  height: 8px;
  border-radius: 999px;
  background: var(--track-bg, rgba(202, 228, 220, 0.46));
  box-shadow: var(--track-shadow, inset 0 1.5px 4px rgba(16, 62, 50, 0.09));
  overflow: hidden;
}
.agent-vc-bar-fill {
  height: 100%;
  border-radius: 999px;
  background: var(--accent, #0e8254);
}
.agent-vc-breakdown-note {
  margin: 4px 0 0;
  font-size: 12px;
  color: var(--txt-3, var(--app-text-secondary, #69837a));
  overflow-wrap: anywhere;
}
.agent-vc-timeline {
  list-style: none;
  margin: 0;
  padding: 0 0 0 14px;
  border-left: 2px solid var(--hairline, var(--island-border, #dce7e2));
  display: grid;
  gap: 12px;
}
.agent-vc-timeline-item {
  position: relative;
}
.agent-vc-timeline-dot {
  position: absolute;
  left: -20px;
  top: 6px;
  width: 10px;
  height: 10px;
  border-radius: 50%;
  background: var(--accent, #0e8254);
  border: 2px solid var(--bento-bg, #ffffff);
}
.agent-vc-timeline-item.is-pending .agent-vc-timeline-dot {
  background: var(--ai-accent, #b5611a);
}
.agent-vc-timeline-item.is-cancelled .agent-vc-timeline-dot {
  background: var(--app-danger, #b95039);
}
.agent-vc-timeline-item.is-changed .agent-vc-timeline-dot {
  background: #2563eb;
}
.agent-vc-timeline-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  font-size: 12px;
  color: var(--txt-2, var(--app-text-secondary, #466359));
}
.agent-vc-timeline-time {
  font-variant-numeric: tabular-nums;
}
.agent-vc-timeline-status {
  padding: 0 6px;
  border-radius: 999px;
  font-size: 11px;
  background: var(--track-bg, rgba(202, 228, 220, 0.46));
  color: var(--txt-2, #466359);
}
.agent-vc-timeline-status.is-confirmed {
  background: var(--accent-soft, rgba(18, 158, 104, 0.14));
  color: var(--accent, #0e8254);
}
.agent-vc-timeline-status.is-pending {
  background: color-mix(in srgb, var(--ai-accent, #b5611a) 15%, transparent);
  color: var(--ai-accent, #b5611a);
}
.agent-vc-timeline-status.is-cancelled {
  background: color-mix(in srgb, var(--app-danger, #b95039) 15%, transparent);
  color: var(--app-danger, #b95039);
}
.agent-vc-timeline-status.is-changed {
  background: rgba(37, 99, 235, 0.14);
  color: #2563eb;
}
.agent-vc-timeline-title {
  display: block;
  margin-top: 3px;
  font-size: 13px;
  font-weight: 600;
  color: var(--txt-1, var(--app-text-primary, #132921));
  overflow-wrap: anywhere;
}
.agent-vc-timeline-detail {
  margin: 3px 0 0;
  font-size: 12px;
  color: var(--txt-2, var(--app-text-secondary, #466359));
  overflow-wrap: anywhere;
}
.agent-vc-conclusions {
  margin-top: 12px;
  padding-top: 10px;
  border-top: 1px solid var(--hairline, var(--island-border, #dce7e2));
}
.agent-vc-conclusion-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 6px;
}
.agent-vc-conclusion-item {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 6px;
  font-size: 12px;
}
.agent-vc-conclusion-text {
  color: var(--txt-1, var(--app-text-primary, #132921));
  overflow-wrap: anywhere;
}
</style>
