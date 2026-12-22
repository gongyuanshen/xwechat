<template>
  <div
    class="send-receipt-capsule inline-flex flex-col items-end gap-1 mt-1 max-w-full"
    :data-receipt-state="stateMeta.key"
    data-testid="send-receipt-capsule"
  >
    <div class="relative inline-flex items-center gap-1.5 group/receipt">
      <button
        type="button"
        class="receipt-pill inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium leading-tight select-none transition-colors"
        :class="toneClasses"
        :title="tooltipSummary"
        :aria-expanded="detailExpanded"
        data-testid="send-receipt-pill"
        @click.stop="detailExpanded = !detailExpanded"
      >
        <span
          v-if="stateMeta.tone === 'pending'"
          class="inline-block h-2 w-2 rounded-full bg-current animate-pulse"
          aria-hidden="true"
        />
        <span
          v-else
          class="inline-block h-1.5 w-1.5 rounded-full bg-current"
          aria-hidden="true"
        />
        <span>{{ stateMeta.label }}</span>
        <span
          v-if="receipt.errorCode"
          class="font-mono text-[10px] opacity-80"
          data-testid="send-receipt-error-code"
        >
          {{ receipt.errorCode }}
        </span>
      </button>

      <!-- Hover / Expanded stage & error detail popover -->
      <div
        class="receipt-detail-card text-left text-[11px] rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-[#232624] text-gray-700 dark:text-gray-200 shadow-md px-2.5 py-2 w-64 max-w-[85vw] z-30"
        :class="detailExpanded ? 'block mt-1' : 'hidden group-hover/receipt:block absolute right-0 top-[calc(100%+4px)]'"
        role="tooltip"
        data-testid="send-receipt-detail"
      >
        <div class="font-semibold text-gray-900 dark:text-gray-100">{{ stateMeta.label }}</div>
        <p class="mt-0.5 text-gray-600 dark:text-gray-300 leading-relaxed">{{ stateMeta.description }}</p>
        <dl class="mt-1.5 space-y-0.5 text-[10px] text-gray-500 dark:text-gray-400">
          <div v-if="receipt.stage" class="flex justify-between gap-2">
            <dt class="shrink-0">阶段</dt>
            <dd class="font-mono truncate">{{ receipt.stage }}</dd>
          </div>
          <div v-if="receipt.operationId" class="flex justify-between gap-2">
            <dt class="shrink-0">操作 ID</dt>
            <dd class="font-mono truncate" :title="receipt.operationId">{{ receipt.operationId }}</dd>
          </div>
          <div v-if="receipt.intentId" class="flex justify-between gap-2">
            <dt class="shrink-0">意图 ID</dt>
            <dd class="font-mono truncate" :title="receipt.intentId">{{ receipt.intentId }}</dd>
          </div>
          <div v-if="receipt.serverMessageId" class="flex justify-between gap-2">
            <dt class="shrink-0">服务端 ID</dt>
            <dd class="font-mono truncate">{{ receipt.serverMessageId }}</dd>
          </div>
          <div v-if="receipt.errorCode" class="flex justify-between gap-2 text-red-600 dark:text-red-400">
            <dt class="shrink-0">错误码</dt>
            <dd class="font-mono truncate">{{ receipt.errorCode }}</dd>
          </div>
        </dl>
        <p
          v-if="receipt.errorMessage"
          class="mt-1 break-words text-[11px] text-red-600 dark:text-red-400"
        >
          {{ receipt.errorMessage }}
        </p>
      </div>
    </div>

    <button v-if="detailExpanded && receipt.errorCode" type="button" data-testid="send-receipt-error-guide"
      class="text-[11px] text-[var(--app-text-secondary)] underline" @click.stop="openErrorReference(receipt.errorCode)">
      查看排查指南
    </button>

    <!-- Inline manual review actions for outcome_unknown / needs_review -->
    <div
      v-if="stateMeta.key === 'needs_review'"
      class="receipt-review-box rounded-lg border border-amber-300 dark:border-amber-700 bg-amber-50/90 dark:bg-amber-950/50 px-2.5 py-2 text-[11px] text-amber-900 dark:text-amber-200 max-w-sm"
      role="region"
      aria-label="发送结果人工核销"
      data-testid="send-receipt-review-actions"
    >
      <p class="leading-relaxed">
        消息已提交但结果未明，已禁止自动重发。请先在微信客户端确认是否已发出：
      </p>
      <p v-if="receipt.reviewError" class="mt-1 text-red-600 dark:text-red-300" role="alert">
        {{ receipt.reviewError }}
      </p>
      <div class="mt-1.5 flex flex-wrap items-center gap-1.5">
        <button
          type="button"
          class="rounded border border-emerald-600/40 bg-emerald-600 px-2 py-0.5 text-[11px] font-medium text-white hover:bg-emerald-700 disabled:opacity-50"
          :disabled="!!receipt.reviewBusy || !receipt.operationId"
          data-testid="review-observed-sent-btn"
          @click.stop="$emit('review', { resolution: 'observed_sent' })"
        >
          {{ receipt.reviewBusy === 'observed_sent' ? '提交中…' : '我已在微信看到发出' }}
        </button>
        <button
          type="button"
          class="rounded border border-amber-500/50 bg-white dark:bg-transparent px-2 py-0.5 text-[11px] font-medium text-amber-900 dark:text-amber-200 hover:bg-amber-100 dark:hover:bg-amber-900/40 disabled:opacity-50"
          :disabled="!!receipt.reviewBusy || !receipt.operationId"
          data-testid="review-confirmed-not-sent-btn"
          @click.stop="$emit('review', { resolution: 'confirmed_not_sent' })"
        >
          {{ receipt.reviewBusy === 'confirmed_not_sent' ? '提交中…' : '确认未发出' }}
        </button>
      </div>
      <p v-if="!receipt.operationId" class="mt-1 text-[10px] opacity-80">
        正在关联操作账本记录，请稍候或点击顶部刷新。
      </p>
    </div>

    <!-- Rejected / confirmed_not_sent actions (NEVER auto-resends; dismiss stays available even when redacted ledger op has no plaintext) -->
    <div
      v-else-if="stateMeta.key === 'rejected'"
      class="flex flex-wrap items-center justify-end gap-2 text-[11px]"
      data-testid="send-receipt-manual-actions"
    >
      <span v-if="receipt.reviewResolution === 'confirmed_not_sent'" class="text-gray-500 dark:text-gray-400">
        已核实未发出（未自动重发）
      </span>
      <button
        v-if="canManualResend"
        type="button"
        class="rounded border border-[#07c160]/50 px-2 py-0.5 text-[11px] font-medium text-[#07c160] hover:bg-[#07c160]/10 disabled:opacity-50"
        :disabled="!!receipt.resending"
        data-testid="manual-resend-btn"
        @click.stop="$emit('resend')"
      >
        {{ receipt.resending ? '重发中…' : '手动重新发送' }}
      </button>
      <button
        type="button"
        class="text-gray-400 hover:text-gray-600 dark:hover:text-gray-200 px-1"
        data-testid="dismiss-receipt-btn"
        @click.stop="$emit('dismiss')"
      >
        移除
      </button>
    </div>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { getReceiptStateMeta } from '~/utils/sendReceipt'
import { useErrorReference } from '~/composables/useErrorReference'

const props = defineProps({
  receipt: {
    type: Object,
    required: true
  },
  allowResend: {
    type: Boolean,
    default: true
  }
})

defineEmits(['review', 'resend', 'dismiss'])
const { openErrorReference } = useErrorReference()

const detailExpanded = ref(false)
const stateMeta = computed(() => getReceiptStateMeta(props.receipt?.receiptState))

const canManualResend = computed(() => {
  if (!props.allowResend) return false
  if (stateMeta.value.key !== 'rejected') return false
  return !!String(props.receipt?.content || '').trim()
})

const tooltipSummary = computed(() => {
  const parts = [stateMeta.value.label]
  if (props.receipt?.stage) parts.push(`阶段: ${props.receipt.stage}`)
  if (props.receipt?.errorCode) parts.push(`错误码: ${props.receipt.errorCode}`)
  if (props.receipt?.errorMessage) parts.push(props.receipt.errorMessage)
  return parts.join(' · ')
})

const toneClasses = computed(() => {
  switch (stateMeta.value.tone) {
    case 'success':
      return 'border-emerald-200 bg-emerald-50 text-emerald-700 dark:border-emerald-800/70 dark:bg-emerald-950/50 dark:text-emerald-300'
    case 'warning':
      return 'border-amber-300 bg-amber-50 text-amber-800 dark:border-amber-700 dark:bg-amber-950/50 dark:text-amber-200'
    case 'danger':
      return 'border-red-200 bg-red-50 text-red-700 dark:border-red-800/70 dark:bg-red-950/50 dark:text-red-300'
    case 'info':
      return 'border-sky-200 bg-sky-50 text-sky-700 dark:border-sky-800/70 dark:bg-sky-950/50 dark:text-sky-300'
    default:
      return 'border-gray-200 bg-gray-50 text-gray-600 dark:border-gray-700 dark:bg-gray-800/70 dark:text-gray-300'
  }
})
</script>
