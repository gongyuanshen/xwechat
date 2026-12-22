<template>
  <transition name="sidebar-slide">
    <aside
      v-if="voiceSidebarOpen"
      class="resource-sidebar voice-transcription-sidebar island island-drawer flex h-full flex-shrink-0 flex-col"
      aria-label="语音转文字"
    >
      <div class="resource-sidebar-header flex items-center gap-1.5 border-b px-3.5 py-3">
        <div class="min-w-0 flex-1">
          <div class="resource-sidebar-title flex items-center gap-2 text-sm font-medium">
            <svg class="resource-sidebar-icon h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <rect x="8" y="3" width="8" height="12" rx="4" />
              <path d="M5 11a7 7 0 0 0 14 0M12 18v3M9 21h6" />
            </svg>
            <span>语音转文字</span>
          </div>
          <div class="resource-sidebar-muted mt-0.5 text-[11px]">批量转写当前账号语音</div>
        </div>
        <button
          type="button"
          class="resource-sidebar-close key-glass key-glass-btn rounded-full p-1.5 transition-colors"
          :disabled="voicePanelBusy"
          title="刷新状态"
          aria-label="刷新语音转文字状态"
          @click="refreshVoicePanel"
        >
          <svg class="h-4 w-4" :class="{ 'animate-spin': voicePanelBusy || voiceTranscriptionStatusLoading }" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true">
            <path stroke-linecap="round" stroke-linejoin="round" d="M20 6v5h-5M4 18v-5h5M6.1 9A7 7 0 0 1 18 6l2 5M17.9 15A7 7 0 0 1 6 18l-2-5" />
          </svg>
        </button>
        <button
          type="button"
          class="resource-sidebar-close key-glass key-glass-btn rounded-full p-1.5 transition-colors"
          title="关闭"
          aria-label="关闭语音转文字面板"
          @click="closeVoiceSidebar"
        >
          <svg class="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
          </svg>
        </button>
      </div>

      <div class="min-h-0 flex-1 space-y-0 overflow-y-auto px-4 py-1 scrollbar-custom">
        <div v-if="voicePanelError" class="voice-panel-alert" role="alert">{{ voicePanelError }}</div>

        <section class="voice-panel-section bento-card" aria-labelledby="voice-model-title">
          <div class="flex items-start justify-between gap-2">
            <div>
              <h3 id="voice-model-title" class="voice-panel-heading">识别模型</h3>
              <p class="voice-panel-muted mt-0.5">模型保存在本机</p>
            </div>
            <span class="voice-status-badge" :class="voiceStatus.modelReady ? 'is-ready' : 'is-missing'">
              {{ voiceStatus.modelReady ? '模型已就绪' : '模型未下载' }}
            </span>
          </div>

          <label class="mt-2 block text-[11px] font-medium" for="voice-model-select">当前模型</label>
          <select
            id="voice-model-select"
            class="voice-model-select frosted-track mt-1 w-full rounded-[10px] px-2.5 py-1.5 text-xs outline-none"
            :value="voiceCurrentModel"
            :disabled="voicePanelBusy || voiceBatchActive || voiceModelLocked || !voiceSelectableModels.length"
            @change="onModelChange"
          >
            <option
              v-if="voiceCurrentModel && (!voiceCurrentModelInfo || !voiceCurrentModelInfo.downloaded)"
              :value="voiceCurrentModel"
              disabled
            >
              {{ voiceCurrentModelInfo?.name || voiceCurrentModel }} · 未下载
            </option>
            <option v-for="model in voiceSelectableModels" :key="model.id" :value="model.id" :disabled="model.runtimeAvailable === false">
              {{ model.name || model.id }} · {{ model.runtimeAvailable === false ? '缺少运行组件' : '已下载' }}
            </option>
          </select>
          <div class="mt-1.5 flex items-start justify-between gap-2">
            <p v-if="voiceCurrentModelInfo" class="voice-panel-muted min-w-0 text-[11px]">
              {{ voiceCurrentModelInfo.size || '' }}
              <span v-if="voiceCurrentModelInfo.quality"> · {{ voiceCurrentModelInfo.quality }}</span>
              <span v-if="voiceCurrentModelInfo.speed"> · {{ voiceCurrentModelInfo.speed }}</span>
            </p>
            <button
              type="button"
              class="voice-model-settings shrink-0 text-[11px] font-medium"
              @click="openVoiceModelSettings"
            >下载或管理模型</button>
          </div>
          <p v-if="voiceModelLocked" class="voice-panel-warning mt-1.5 text-[11px]">模型由启动环境变量固定，请在设置中查看当前状态。</p>
          <p v-if="!voiceStatus.available && voiceStatus.reason" class="voice-panel-warning mt-1.5 text-[11px]">
            {{ voiceStatus.reason }}
          </p>
        </section>

        <section class="voice-panel-section bento-card" aria-labelledby="voice-device-title">
          <div class="flex items-center justify-between gap-2">
            <div>
              <h3 id="voice-device-title" class="voice-panel-heading">推理设备</h3>
              <p class="voice-panel-muted mt-0.5">{{ voiceModelSerial ? '设备由所选模型决定' : 'CUDA 失败自动回退 CPU' }}</p>
            </div>
            <span class="voice-panel-device-label">{{ voiceActiveDeviceLabel }}</span>
          </div>
          <div class="voice-device-switch frosted-track mt-2 grid grid-cols-2 gap-1 rounded-full p-1" role="radiogroup" aria-label="推理设备">
            <button
              type="button"
              class="voice-device-cpu rounded-full px-2 py-1.5 text-[11px] font-medium"
              :class="{ 'is-active key-glass key-glass-accent': voiceRequestedDevice === 'cpu' }"
              :aria-checked="voiceRequestedDevice === 'cpu'"
              :disabled="voicePanelBusy || voiceBatchActive || voiceDeviceLocked || !voiceSupportedDevices.includes('cpu')"
              role="radio"
              @click="setVoicePanelDevice('cpu')"
            ><span>CPU</span></button>
            <button
              type="button"
              class="voice-device-cuda rounded-full px-2 py-1.5 text-[11px] font-medium"
              :class="{ 'is-active key-glass key-glass-accent': voiceRequestedDevice === 'cuda' }"
              :aria-checked="voiceRequestedDevice === 'cuda'"
              :disabled="voicePanelBusy || voiceBatchActive || voiceDeviceLocked || !voiceCudaAvailable || !voiceSupportedDevices.includes('cuda')"
              role="radio"
              @click="setVoicePanelDevice('cuda')"
            ><span>NVIDIA GPU</span></button>
          </div>
          <p class="voice-panel-muted mt-1.5 truncate" :title="voiceCudaDeviceName || voiceStatus.cuda?.reason || ''">
            {{ voiceCudaAvailable ? (voiceCudaDeviceName || '已检测到可用 NVIDIA GPU') : (voiceStatus.cuda?.reason || '未检测到可用 NVIDIA GPU') }}
          </p>
          <p v-if="voiceDeviceLocked" class="voice-panel-warning mt-1.5 text-[11px]">推理设备由启动环境变量固定，无法在这里切换。</p>
        </section>

        <section class="voice-panel-section bento-card" aria-labelledby="voice-batch-title">
          <div class="flex items-start justify-between gap-2">
            <div>
              <h3 id="voice-batch-title" class="voice-panel-heading">全部语音</h3>
              <p class="voice-panel-muted mt-0.5">保留已有转写，缺失部分使用本地模型</p>
            </div>
            <div class="flex flex-wrap items-center justify-end gap-1">
              <span v-if="voiceBatchActualConcurrency" class="voice-status-badge is-concurrency">并发 {{ voiceBatchActualConcurrency }}</span>
              <span class="voice-status-badge" :class="voiceBatchActive ? 'is-running' : ''">{{ voiceBatchStatusLabel }}</span>
            </div>
          </div>

          <div class="mt-2 flex items-start justify-between gap-2">
            <label for="voice-batch-concurrency" class="voice-panel-muted font-medium">并发线程数</label>
            <div class="min-w-0 text-right">
              <div class="flex items-center justify-end gap-1.5">
                <input
                  id="voice-batch-concurrency"
                  class="voice-concurrency-select frosted-track h-7 w-14 rounded-[10px] px-1.5 text-center text-[11px] tabular-nums outline-none"
                  type="number"
                  min="0"
                  step="1"
                  inputmode="numeric"
                  :value="voiceBatchConcurrencyDraft"
                  :disabled="voicePanelBusy || voiceBatchActive || voiceModelSerial"
                  :aria-invalid="voiceBatchConcurrencyError ? 'true' : 'false'"
                  :aria-describedby="voiceBatchConcurrencyError ? 'voice-batch-concurrency-hint voice-batch-concurrency-error' : 'voice-batch-concurrency-hint'"
                  title="0 自动，输入正整数"
                  @input="onConcurrencyInput"
                  @blur="commitConcurrencyDraft"
                  @keydown.enter.prevent="commitConcurrencyDraft"
                >
                <span id="voice-batch-concurrency-hint" class="voice-panel-muted">{{ voiceModelSerial ? '此模型逐条识别，控制内存占用' : '0 自动，输入正整数' }}</span>
              </div>
              <p v-if="voiceBatchConcurrencyError" id="voice-batch-concurrency-error" class="voice-concurrency-error mt-1 text-[10px]" role="alert">
                {{ voiceBatchConcurrencyError }}
              </p>
            </div>
          </div>

          <template v-if="voiceBatchHasProgress">
            <div class="mt-3 flex items-center justify-between text-[11px]">
              <span>{{ voiceBatchCompleted }} / {{ voiceBatchTotal }}</span>
              <span>{{ voiceBatchPercent }}%</span>
            </div>
            <div
              class="voice-progress mt-1 h-1.5 overflow-hidden rounded-full"
              role="progressbar"
              aria-label="批量语音转写进度"
              :aria-valuemin="0"
              :aria-valuemax="100"
              :aria-valuenow="voiceBatchPercent"
            >
              <div class="voice-progress-bar h-full rounded-full" :style="{ width: `${voiceBatchPercent}%` }" />
            </div>
            <div class="mt-2 grid grid-cols-3 gap-1.5 text-center">
              <div class="voice-stat bento-card"><strong>{{ voiceBatchProject }}</strong><span>本项目转写</span></div>
              <div class="voice-stat bento-card"><strong>{{ voiceBatchNative }}</strong><span>微信原生转写</span></div>
              <div class="voice-stat bento-card"><strong>{{ voiceBatchFailed }}</strong><span>失败</span></div>
            </div>
          </template>
          <p v-else class="voice-panel-muted mt-2">仅处理当前账号中尚无文字的语音。</p>

          <p v-if="voiceBatchJob?.error" class="voice-panel-warning mt-2 text-[11px]">{{ voiceBatchJob.error }}</p>
          <p v-if="voiceBatchJob?.warning" class="voice-panel-warning mt-2 text-[11px]">{{ voiceBatchJob.warning }}</p>

          <button
            v-if="voiceBatchActive"
            type="button"
            class="voice-batch-cancel key-glass key-glass-btn mt-3 w-full rounded-full px-3 py-1.5 text-xs font-medium transition-colors"
            :disabled="voicePanelBusy"
            @click="cancelVoiceBatch"
          ><span>取消批量转写</span></button>
          <button
            v-else
            type="button"
            class="voice-batch-start key-send mt-3 w-full rounded-full px-3 py-1.5 text-xs font-medium text-white transition-colors"
            :disabled="voicePanelBusy || !voiceStatus.available"
            @click="onStartVoiceBatch()"
          ><span>{{ voiceBatchStatus === 'done' ? '再次扫描全部语音' : '本地批量转文字' }}</span></button>
        </section>
      </div>
    </aside>
  </transition>
</template>

<script>
import { computed, defineComponent, ref, watch } from 'vue'

const readMaybeRef = (value) => {
  if (value && typeof value === 'object' && 'value' in value) return value.value
  return value
}

const activeBatchStatuses = new Set(['queued', 'running'])

export default defineComponent({
  name: 'VoiceTranscriptionSidebar',
  props: {
    state: { type: Object, required: true }
  },
  setup(props) {
    const voiceStatus = computed(() => readMaybeRef(props.state.voiceTranscriptionStatus) || {})
    const voiceModels = computed(() => Array.isArray(voiceStatus.value.models) ? voiceStatus.value.models : [])
    const voiceModelSerial = computed(() => !!voiceStatus.value.backend && voiceStatus.value.backend !== 'whisper')
    const voiceSupportedDevices = computed(() => voiceStatus.value.supportedDevices || ['cpu', 'cuda'])
    const voiceSelectableModels = computed(() => voiceModels.value.filter((model) => model?.downloaded === true))
    const voiceCurrentModel = computed(() => String(voiceStatus.value.model || '').trim())
    const voiceCurrentModelInfo = computed(() => {
      return voiceModels.value.find((model) => String(model?.id || '') === voiceCurrentModel.value) || null
    })
    const voiceRequestedDevice = computed(() => {
      const device = String(voiceStatus.value.requestedDevice || voiceStatus.value.device || 'cpu').toLowerCase()
      return device === 'cuda' ? 'cuda' : 'cpu'
    })
    const voiceCudaAvailable = computed(() => voiceStatus.value.cuda?.available === true)
    const voiceCudaDeviceName = computed(() => {
      const devices = Array.isArray(voiceStatus.value.cuda?.devices) ? voiceStatus.value.cuda.devices : []
      return String(devices[0]?.name || '').trim()
    })
    const voiceModelLocked = computed(() => String(voiceStatus.value.modelSettingSource || '') === 'env')
    const voiceDeviceLocked = computed(() => String(voiceStatus.value.deviceSource || '') === 'env')
    const voiceActiveDeviceLabel = computed(() => {
      const active = String(voiceStatus.value.activeDevice || '').toLowerCase()
      if (active === 'cuda') return 'NVIDIA GPU'
      if (active === 'cpu') return 'CPU'
      return voiceRequestedDevice.value === 'cuda' ? 'NVIDIA GPU' : 'CPU'
    })

    const voiceBatchJob = computed(() => readMaybeRef(props.state.voiceBatchJob) || { status: 'idle' })
    const voiceBatchStatus = computed(() => String(voiceBatchJob.value.status || 'idle').toLowerCase())
    const voiceBatchActive = computed(() => activeBatchStatuses.has(voiceBatchStatus.value))
    const normalizeVoiceBatchConcurrency = (value) => {
      const concurrency = Number(value)
      return Number.isInteger(concurrency) && concurrency >= 0 ? concurrency : 0
    }
    const voiceBatchConcurrency = computed(() => normalizeVoiceBatchConcurrency(readMaybeRef(props.state.voiceBatchConcurrency)))
    const voiceBatchConcurrencyDraft = ref('0')
    const voiceBatchConcurrencyError = ref('')
    const voiceBatchConcurrencyBadInput = ref(false)
    const voiceBatchActualConcurrency = computed(() => normalizeVoiceBatchConcurrency(voiceBatchJob.value.concurrency))
    const voiceBatchTotal = computed(() => Math.max(0, Number(voiceBatchJob.value.total || 0)))
    const voiceBatchCompleted = computed(() => Math.max(0, Number(voiceBatchJob.value.completed || 0)))
    const voiceBatchPercent = computed(() => Math.min(100, Math.max(0, Number(voiceBatchJob.value.percent || 0))))
    const voiceBatchSuccess = computed(() => Math.max(0, Number(voiceBatchJob.value.success || 0)))
    const voiceBatchNative = computed(() => Math.max(0, Number(voiceBatchJob.value.native || 0)))
    const voiceBatchProject = computed(() => Math.max(0, voiceBatchSuccess.value - voiceBatchNative.value))
    const voiceBatchFailed = computed(() => Math.max(0, Number(voiceBatchJob.value.failed || 0)))
    const voiceBatchHasProgress = computed(() => voiceBatchTotal.value > 0 || voiceBatchActive.value || voiceBatchStatus.value === 'done')
    const voiceBatchStatusLabel = computed(() => ({
      idle: '未开始',
      queued: '排队中',
      running: '转换中',
      done: '已完成',
      cancelled: '已取消',
      error: '失败'
    })[voiceBatchStatus.value] || voiceBatchStatus.value)

    const onModelChange = (event) => {
      const model = String(event?.target?.value || '').trim()
      if (voiceSelectableModels.value.some((item) => String(item?.id || '') === model)) {
        props.state.setVoicePanelModel?.(model)
      }
    }

    const parseConcurrencyDraft = (value) => {
      const draft = String(value ?? '').trim()
      if (!draft) return { valid: true, value: 0 }
      const concurrency = Number(draft)
      return Number.isInteger(concurrency) && concurrency >= 0
        ? { valid: true, value: concurrency }
        : { valid: false, value: null }
    }

    const syncConcurrencyDraft = (value) => {
      voiceBatchConcurrencyDraft.value = String(normalizeVoiceBatchConcurrency(value))
      voiceBatchConcurrencyError.value = ''
      voiceBatchConcurrencyBadInput.value = false
    }

    watch(voiceBatchConcurrency, syncConcurrencyDraft, { immediate: true })
    watch(voiceBatchJob, (job) => {
      if (job && Object.prototype.hasOwnProperty.call(job, 'requestedConcurrency')) {
        syncConcurrencyDraft(job.requestedConcurrency)
      }
    }, { immediate: true })

    const onConcurrencyInput = (event) => {
      voiceBatchConcurrencyDraft.value = String(event?.target?.value ?? '')
      voiceBatchConcurrencyBadInput.value = event?.target?.validity?.badInput === true
      if (!voiceBatchConcurrencyBadInput.value && parseConcurrencyDraft(voiceBatchConcurrencyDraft.value).valid) {
        voiceBatchConcurrencyError.value = ''
      }
    }

    const commitConcurrencyDraft = (event) => {
      if (voiceBatchActive.value || readMaybeRef(props.state.voicePanelBusy)) return false
      const parsed = parseConcurrencyDraft(voiceBatchConcurrencyDraft.value)
      if (voiceBatchConcurrencyBadInput.value || event?.target?.validity?.badInput === true || !parsed.valid) {
        voiceBatchConcurrencyError.value = '不支持：请输入 0 或正整数'
        return false
      }
      voiceBatchConcurrencyDraft.value = String(parsed.value)
      if (event?.target) event.target.value = String(parsed.value)
      voiceBatchConcurrencyError.value = ''
      voiceBatchConcurrencyBadInput.value = false
      props.state.setVoiceBatchConcurrency?.(parsed.value)
      return true
    }

    const onStartVoiceBatch = () => {
      if (!commitConcurrencyDraft()) return
      props.state.startVoiceBatch?.()
    }

    return {
      ...props.state,
      voiceStatus,
      voiceModels,
      voiceModelSerial,
      voiceSupportedDevices,
      voiceSelectableModels,
      voiceCurrentModel,
      voiceCurrentModelInfo,
      voiceRequestedDevice,
      voiceCudaAvailable,
      voiceCudaDeviceName,
      voiceModelLocked,
      voiceDeviceLocked,
      voiceActiveDeviceLabel,
      voiceBatchJob,
      voiceBatchStatus,
      voiceBatchActive,
      voiceBatchConcurrency,
      voiceBatchConcurrencyDraft,
      voiceBatchConcurrencyError,
      voiceBatchActualConcurrency,
      voiceBatchTotal,
      voiceBatchCompleted,
      voiceBatchPercent,
      voiceBatchSuccess,
      voiceBatchNative,
      voiceBatchProject,
      voiceBatchFailed,
      voiceBatchHasProgress,
      voiceBatchStatusLabel,
      onModelChange,
      onConcurrencyInput,
      commitConcurrencyDraft,
      onStartVoiceBatch
    }
  }
})
</script>

<style scoped>
.resource-sidebar.voice-transcription-sidebar.island-drawer {
  width: 344px;
  max-width: min(380px, 42vw);
  background: var(--drawer-bg, var(--app-surface-bg, #f5faf8));
  border: 1px solid var(--island-border, var(--app-border, #dce7e2));
  border-radius: 20px;
  color: var(--txt-1, var(--app-text-primary, #132921));
}

.voice-transcription-sidebar .resource-sidebar-header {
  background: transparent;
  border-bottom-color: var(--hairline, var(--island-border, #dce7e2));
}

.voice-transcription-sidebar .resource-sidebar-title {
  color: var(--txt-1, var(--app-text-primary, #132921));
}

.voice-transcription-sidebar .resource-sidebar-icon {
  color: var(--accent, var(--app-accent));
}

.voice-transcription-sidebar .resource-sidebar-muted {
  color: var(--txt-2, var(--app-text-secondary, #466359));
}

.voice-panel-section {
  border: 0;
  border-bottom: 1px solid var(--hairline, var(--island-border, #dce7e2));
  border-radius: 0;
  background: transparent;
  padding: 12px 0;
}

.voice-panel-section.bento-card {
  border: 1px solid var(--bento-border, var(--island-border, #dce7e2));
  border-radius: 16px;
  background: var(--bento-bg, rgba(255, 255, 255, 0.68));
  box-shadow: var(--bento-shadow, 0 6px 18px rgba(20, 108, 84, 0.07)), inset 0 1.5px 0 var(--rim-top, rgba(255, 255, 255, 0.9));
  padding: 12px 13px;
  margin: 10px 0;
}

.voice-model-settings {
  color: var(--accent, var(--app-accent));
}

.voice-model-settings:hover {
  opacity: 0.85;
}

.voice-panel-heading {
  color: var(--txt-1, var(--app-text-primary, #132921));
  font-size: 13px;
  font-weight: 600;
}

.voice-panel-muted {
  color: var(--txt-2, var(--app-text-secondary, #466359));
  font-size: 11px;
  line-height: 1.45;
}

.voice-panel-warning {
  color: var(--ai-accent, #b5611a);
  line-height: 1.5;
}

.voice-panel-alert {
  border: 1px solid rgb(239 68 68 / 25%);
  border-radius: 12px;
  background: rgb(239 68 68 / 8%);
  color: var(--danger-color, #dc2626);
  padding: 8px 10px;
  font-size: 11px;
}

.voice-status-badge {
  flex: none;
  border-radius: 999px;
  background: var(--track-bg, rgba(202, 228, 220, 0.46));
  color: var(--txt-2, #466359);
  padding: 2px 8px;
  font-size: 10px;
  line-height: 1.4;
}

.voice-status-badge.is-ready,
.voice-status-badge.is-running {
  background: var(--accent-soft, rgba(18, 158, 104, 0.14));
  color: var(--accent, #0e8254);
}

.voice-status-badge.is-missing {
  background: color-mix(in srgb, var(--ai-accent, #b5611a) 15%, transparent);
  color: var(--ai-accent, #b5611a);
}

.voice-status-badge.is-concurrency {
  background: var(--accent-soft, rgba(18, 158, 104, 0.14));
  color: var(--accent, #0e8254);
}

.voice-model-select,
.voice-concurrency-select {
  color: var(--txt-1, var(--app-text-primary, #132921));
}

.voice-model-select:focus,
.voice-concurrency-select:focus {
  border-color: var(--accent, #0e8254);
  box-shadow: 0 0 0 2px var(--accent-soft, rgba(18, 158, 104, 0.14));
}

.voice-concurrency-select:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

.voice-concurrency-select[aria-invalid='true'] {
  border-color: var(--danger-color, #dc2626);
}

.voice-concurrency-error {
  color: var(--danger-color, #dc2626);
}

.voice-panel-device-label {
  color: var(--txt-3, #69837a);
  font-size: 10px;
}

.voice-device-switch button {
  color: var(--txt-2, #466359);
  transition: color 0.18s ease, background 0.18s ease;
}

.voice-device-switch button:hover:not(:disabled) {
  color: var(--txt-1, #132921);
}

.voice-device-switch button.is-active {
  color: var(--accent, #0e8254);
  font-weight: 600;
}

.voice-device-switch button:disabled {
  cursor: not-allowed;
  opacity: 0.45;
}

.voice-progress {
  background: var(--track-bg, rgba(202, 228, 220, 0.46));
}

.voice-progress-bar {
  background: var(--accent, #0e8254);
  transition: width 180ms ease;
}

.voice-stat {
  display: flex;
  flex-direction: column;
  gap: 2px;
  border-radius: 12px;
  padding: 6px 4px;
}

.voice-stat strong {
  color: var(--txt-1, #132921);
  font-size: 12px;
}

.voice-stat span {
  color: var(--txt-3, #69837a);
  font-size: 9px;
  line-height: 1.3;
}

.voice-batch-start:disabled,
.voice-batch-cancel:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

.voice-batch-cancel {
  border-color: rgb(239 68 68 / 35%);
  color: var(--danger-color, #dc2626);
}

.voice-batch-cancel:hover:not(:disabled) {
  background: rgb(239 68 68 / 10%);
}

html[data-theme='dark'] .voice-panel-alert,
html[data-theme='dark'] .voice-batch-cancel {
  color: #fca5a5;
}

@media (max-width: 1100px) {
  .resource-sidebar.voice-transcription-sidebar.island-drawer {
    position: absolute;
    inset: 0 0 0 auto;
    z-index: 40;
    width: min(344px, 100%);
    max-width: 100%;
    box-shadow: var(--island-shadow, 0 12px 32px rgba(20, 118, 88, 0.08)), -16px 0 36px rgb(15 23 42 / 18%);
    overscroll-behavior: contain;
  }
}

</style>
