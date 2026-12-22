<template>
  <section data-testid="diagnostics-panel">
    <div class="mb-2.5 flex items-center justify-between gap-2">
      <div class="text-[12px] font-bold tracking-widest text-[var(--app-text-muted)]">诊断与性能采样</div>
      <button
        type="button"
        data-testid="diag-open-error-ref-btn"
        class="rounded-[6px] border border-[var(--app-border)] bg-[var(--app-surface-bg)] px-2.5 py-1 text-[11px] text-[var(--app-text-primary)] transition hover:bg-[var(--app-neutral-btn-hover)]"
        @click="emit('open-error-reference')"
      >
        打开错误码速查手册
      </button>
    </div>

    <div
      v-if="!isDesktopEnv"
      data-testid="diag-browser-notice"
      class="rounded-[10px] border border-amber-200 bg-amber-50 px-3.5 py-3 text-[12px] leading-relaxed text-amber-900"
    >
      脱敏诊断包和进程性能采样仅在桌面客户端可用。
    </div>

    <div
      v-else
      class="divide-y divide-[var(--app-border-soft)] overflow-hidden rounded-[10px] border border-[var(--app-border)] bg-[var(--app-surface-bg)]"
    >
      <!-- 脱敏诊断包导出 -->
      <div class="px-3.5 py-3" data-testid="diag-export-block">
        <div class="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
          <div class="min-w-0 flex-1">
            <div class="text-[13px] font-medium text-[var(--app-text-primary)]">导出脱敏诊断包</div>
            <div class="mt-0.5 text-[11px] leading-relaxed text-[var(--app-text-muted)]">
              只导出桌面事件计数、运行环境和快照耗时，不收录原始日志、聊天内容、账号、凭据或本机路径。
            </div>
          </div>
          <button
            type="button"
            data-testid="diag-export-btn"
            class="shrink-0 rounded-[6px] bg-[var(--app-accent)] px-3 py-1.5 text-[12px] font-medium text-white transition hover:bg-[var(--app-accent-hover)] disabled:cursor-not-allowed disabled:opacity-50"
            :disabled="exportingDiag"
            @click="onExportDiagnostics"
          >
            {{ exportingDiag ? '正在导出...' : '导出脱敏诊断包' }}
          </button>
        </div>

        <div
          v-if="diagResult"
          data-testid="diag-export-result"
          class="mt-2.5 rounded-[7px] border border-[#d8efe2] bg-[#f4fbf7] px-3 py-2 text-[11px] text-[#1b6b43] space-y-1"
        >
          <div class="font-medium">脱敏诊断包已导出</div>
          <div class="break-all" :class="{ 'privacy-blur': privacy.privacyMode }">保存路径：{{ diagResult.path }}</div>
          <div class="flex flex-wrap gap-x-3 gap-y-0.5 text-[10px] text-[#356c50]">
            <span v-if="diagResult.bytes != null">文件大小：{{ formatBytes(diagResult.bytes) }}</span>
            <span v-if="Array.isArray(diagResult.files)">包含条目：{{ diagResult.files.length }} 项</span>
            <span v-if="diagResult.backendIncluded === true">已包含后端诊断</span>
          </div>
          <div v-if="diagResult.backendIncluded === false" class="text-[11px] text-amber-800" data-testid="diag-backend-warning">
            后端诊断不可用，包内只有桌面运行信息和事件计数。
          </div>
        </div>

        <ErrorNotice v-if="diagError" :message="diagError" :mask-message="privacy.privacyMode" compact manual class="mt-2 text-[11px] text-red-600" data-testid="diag-export-error" />
      </div>

      <!-- 轻量性能采样器 -->
      <div class="px-3.5 py-3 space-y-3" data-testid="perf-sampler-block">
        <div class="flex items-center justify-between gap-3">
          <div class="min-w-0 flex-1">
            <div class="text-[13px] font-medium text-[var(--app-text-primary)]">卡顿与性能采样器</div>
            <div class="mt-0.5 text-[11px] leading-relaxed text-[var(--app-text-muted)]">
              记录主进程与渲染进程 CPU、驻留内存和主窗口长帧。报告包含采样期间后端已有的快照阶段耗时。
            </div>
          </div>
          <button
            type="button"
            role="switch"
            data-testid="perf-sampler-switch"
            aria-label="启用性能采样"
            :aria-checked="perfStatus?.enabled === true"
            class="diag-switch shrink-0"
            :class="switchClass(perfStatus?.enabled === true, toggleDisabled)"
            :disabled="toggleDisabled"
            @click="onTogglePerfSampler"
          >
            <span class="diag-switch-thumb" :class="perfStatus?.enabled ? 'translate-x-[20px]' : 'translate-x-0'" />
          </button>
        </div>
        <p v-if="!longFramesSupported" class="text-[11px] text-[var(--app-text-muted)]">当前环境不支持采集长帧，仍可采样 CPU 与内存。</p>

        <div v-if="perfLoadError" class="rounded-[7px] border border-red-200 bg-red-50/70 p-2.5" data-testid="perf-load-error">
          <ErrorNotice :message="perfLoadError" :mask-message="privacy.privacyMode" compact manual class="text-[11px] text-red-700" />
          <button
            type="button"
            data-testid="perf-retry-btn"
            class="mt-2 rounded-[5px] border border-red-300 bg-white px-2.5 py-1 text-[11px] font-medium text-red-700 hover:bg-red-50"
            @click="loadPerfStatus"
          >
            重试读取采样状态
          </button>
        </div>

        <div v-else-if="perfLoading && !perfStatus" class="text-[11px] text-[var(--app-text-muted)]">
          正在读取性能采样状态...
        </div>

        <div v-else-if="perfStatus" class="rounded-[8px] border border-[var(--app-border-soft)] bg-[var(--app-surface-soft)] p-3 space-y-2.5" data-testid="perf-status-card">
          <ErrorNotice v-if="perfStatus.failed" message="性能采样失败并已停止，请查看桌面日志后重试。" compact manual />
          <div class="grid grid-cols-2 gap-2 sm:grid-cols-4 text-[11px]">
            <div>
              <div class="text-[10px] text-[var(--app-text-muted)]">采样状态</div>
              <div class="mt-0.5 font-medium" :class="perfStatus.enabled ? 'text-[#078A45]' : 'text-[var(--app-text-secondary)]'">
                {{ perfStatus.enabled ? '采集中' : '未开启' }}
              </div>
            </div>
            <div>
              <div class="text-[10px] text-[var(--app-text-muted)]">已采集样本</div>
              <div class="mt-0.5 font-medium tabular-nums text-[var(--app-text-primary)]">{{ perfStatus.sampleCount }}</div>
            </div>
            <div>
              <div class="text-[10px] text-[var(--app-text-muted)]">长帧卡顿数</div>
              <div class="mt-0.5 font-medium tabular-nums text-[var(--app-text-primary)]">{{ perfStatus.longFrameCount }}</div>
            </div>
            <div>
              <div class="text-[10px] text-[var(--app-text-muted)]">开始时间</div>
              <div class="mt-0.5 truncate text-[var(--app-text-secondary)]">{{ perfStartedText }}</div>
            </div>
          </div>

          <div class="flex flex-wrap items-center gap-2 pt-1 border-t border-[var(--app-border-soft)]">
            <button
              type="button"
              data-testid="perf-export-btn"
              class="rounded-[6px] border border-[var(--app-border)] bg-[var(--app-surface-bg)] px-2.5 py-1 text-[11px] font-medium text-[var(--app-text-primary)] transition hover:bg-[var(--app-neutral-btn-hover)] disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="toggleDisabled || !perfStatus.sampleCount"
              @click="onExportPerfReport"
            >
              {{ perfExporting ? '导出中...' : '导出性能报告' }}
            </button>
            <button
              type="button"
              data-testid="perf-refresh-btn"
              class="rounded-[6px] border border-[var(--app-border)] bg-[var(--app-surface-bg)] px-2.5 py-1 text-[11px] text-[var(--app-text-secondary)] transition hover:bg-[var(--app-neutral-btn-hover)] disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="perfLoading || perfToggling"
              @click="loadPerfStatus"
            >
              刷新指标
            </button>
          </div>
        </div>

        <div
          v-if="perfExportResult"
          data-testid="perf-export-result"
          class="rounded-[7px] border border-[#d8efe2] bg-[#f4fbf7] px-3 py-2 text-[11px] text-[#1b6b43] space-y-0.5"
        >
          <div class="font-medium">性能采样报告已导出</div>
          <div class="break-all" :class="{ 'privacy-blur': privacy.privacyMode }">保存路径：{{ perfExportResult.path }}</div>
          <div v-if="perfExportResult.bytes != null" class="text-[10px] text-[#356c50]">
            文件大小：{{ formatBytes(perfExportResult.bytes) }}
          </div>
          <div v-if="perfExportResult.backendIncluded === false" class="text-[11px] text-amber-800">后端诊断不可用，报告中没有快照阶段耗时。</div>
        </div>

        <ErrorNotice v-if="perfActionError" :message="perfActionError" :mask-message="privacy.privacyMode" compact manual class="text-[11px] text-red-600" data-testid="perf-action-error" />
      </div>
    </div>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import ErrorNotice from '~/components/ErrorNotice.vue'
import { usePrivacyStore } from '~/stores/privacy'

const props = defineProps({
  isDesktopEnv: {
    type: Boolean,
    default: false,
  },
})

const emit = defineEmits(['open-error-reference'])
const privacy = usePrivacyStore()

const exportingDiag = ref(false)
const diagResult = ref(null)
const diagError = ref('')

const perfStatus = ref(null)
const perfLoading = ref(false)
const perfToggling = ref(false)
const perfExporting = ref(false)
const perfLoadError = ref('')
const perfActionError = ref('')
const perfExportResult = ref(null)
const longFramesSupported = ref(false)
const toggleDisabled = computed(() => perfLoading.value || perfToggling.value || perfExporting.value || !!perfLoadError.value)
let statusRequest = 0
let unsubscribeSettings

const switchClass = (enabled, disabled = false) => {
  if (disabled) return enabled ? 'bg-[#07b75b] opacity-50 cursor-not-allowed' : 'bg-[#d0d0d0] opacity-50 cursor-not-allowed'
  return enabled ? 'bg-[#07b75b] hover:brightness-95' : 'bg-[#d0d0d0] hover:brightness-95'
}

const formatBytes = (value) => {
  const n = Number(value || 0)
  if (!Number.isFinite(n) || n <= 0) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB']
  let current = n
  let idx = 0
  while (current >= 1024 && idx < units.length - 1) {
    current /= 1024
    idx += 1
  }
  return `${current.toFixed(idx === 0 ? 0 : 1)} ${units[idx]}`
}

const perfStartedText = computed(() => {
  const raw = perfStatus.value?.startedAt
  if (!raw) return '—'
  const d = new Date(raw)
  if (Number.isNaN(d.getTime())) return String(raw)
  return d.toLocaleTimeString()
})

function validatePerfStatus(raw) {
  if (typeof raw?.enabled !== 'boolean' || typeof raw.failed !== 'boolean' ||
      !Number.isSafeInteger(raw.sampleCount) || raw.sampleCount < 0 ||
      !Number.isSafeInteger(raw.longFrameCount) || raw.longFrameCount < 0 ||
      (raw.startedAt !== null && (typeof raw.startedAt !== 'string' || !Number.isFinite(Date.parse(raw.startedAt)))) ||
      (raw.enabled && raw.startedAt === null)) {
    throw new Error('性能采样器状态响应格式无效')
  }
  return raw
}

function requireSavedReport(value) {
  if (value?.ok !== true || typeof value.path !== 'string' || !value.path ||
      !Number.isSafeInteger(value.bytes) || value.bytes <= 0 || typeof value.backendIncluded !== 'boolean') {
    throw new Error('桌面端未确认文件已经保存')
  }
  return value
}

async function loadPerfStatus() {
  if (!props.isDesktopEnv || !process.client || typeof window === 'undefined') return
  const bridge = window.wechatDesktop
  if (typeof bridge?.getPerfSamplerStatus !== 'function') {
    perfStatus.value = null
    perfLoadError.value = '当前桌面端未提供性能采样器接口，请升级桌面客户端。'
    return
  }
  const request = ++statusRequest
  perfLoading.value = true
  perfLoadError.value = ''
  try {
    const status = await bridge.getPerfSamplerStatus()
    if (request !== statusRequest) return
    perfStatus.value = validatePerfStatus(status)
  } catch (err) {
    if (request !== statusRequest) return
    perfStatus.value = null
    perfLoadError.value = err?.message || '读取性能采样状态失败'
  } finally {
    if (request === statusRequest) perfLoading.value = false
  }
}

async function onTogglePerfSampler() {
  if (!props.isDesktopEnv || !perfStatus.value || toggleDisabled.value) return
  const bridge = window.wechatDesktop
  if (typeof bridge?.setPerfSamplerEnabled !== 'function') {
    perfActionError.value = '当前桌面端不支持切换性能采样器'
    return
  }
  perfToggling.value = true
  perfActionError.value = ''
  try {
    const nextEnabled = !perfStatus.value.enabled
    const status = validatePerfStatus(await bridge.setPerfSamplerEnabled(nextEnabled))
    if (status.enabled !== nextEnabled) throw new Error('桌面端未确认性能采样开关已切换')
    perfStatus.value = status
    if (nextEnabled) perfExportResult.value = null
  } catch (err) {
    await loadPerfStatus()
    perfActionError.value = err?.message || '切换性能采样器失败'
  } finally {
    perfToggling.value = false
  }
}

async function onExportDiagnostics() {
  if (!props.isDesktopEnv || exportingDiag.value) return
  const bridge = window.wechatDesktop
  if (typeof bridge?.exportDiagnostics !== 'function') {
    diagError.value = '当前桌面端未提供诊断包导出接口'
    return
  }
  exportingDiag.value = true
  diagError.value = ''
  diagResult.value = null
  try {
    const res = await bridge.exportDiagnostics()
    if (!res || typeof res !== 'object') {
      throw new Error('诊断包导出未返回有效结果')
    }
    if (res.canceled === true) return
    diagResult.value = requireSavedReport(res)
  } catch (err) {
    diagError.value = err?.message || '导出脱敏诊断包失败'
  } finally {
    exportingDiag.value = false
  }
}

async function onExportPerfReport() {
  if (!props.isDesktopEnv || perfExporting.value) return
  const bridge = window.wechatDesktop
  if (typeof bridge?.exportPerfReport !== 'function') {
    perfActionError.value = '当前桌面端未提供性能报告导出接口'
    return
  }
  perfExporting.value = true
  perfActionError.value = ''
  perfExportResult.value = null
  try {
    const res = await bridge.exportPerfReport()
    if (!res || typeof res !== 'object') {
      throw new Error('性能报告导出未返回有效结果')
    }
    if (res.canceled === true) return
    perfExportResult.value = requireSavedReport(res)
  } catch (err) {
    perfActionError.value = err?.message || '导出性能采样报告失败'
  } finally {
    perfExporting.value = false
  }
}

onMounted(() => {
  longFramesSupported.value = window.PerformanceObserver?.supportedEntryTypes?.includes('long-animation-frame') === true
  if (props.isDesktopEnv) {
    unsubscribeSettings = window.wechatDesktop?.onSettingsChanged?.(patch => {
      if (typeof patch?.perfSamplerEnabled === 'boolean' && !perfToggling.value) void loadPerfStatus()
    })
  }
  void loadPerfStatus()
})
onBeforeUnmount(() => {
  statusRequest++
  unsubscribeSettings?.()
})
</script>

<style scoped>
.diag-switch {
  width: 44px;
  height: 24px;
  border-radius: 999px;
  padding: 2px;
  transition: background-color 0.16s ease, opacity 0.16s ease, filter 0.16s ease;
}

.diag-switch-thumb {
  display: block;
  height: 20px;
  width: 20px;
  border-radius: 999px;
  background: #fff;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.24);
  transition: transform 0.16s ease;
}
</style>
