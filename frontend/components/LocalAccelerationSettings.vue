<template>
  <section class="acceleration-settings" aria-label="本地加速">
    <header v-if="!inDialog" class="las-heading">
      <div>
        <h3>本地加速</h3>
        <p>为本地模型选择运行设备。安装与验证完成后，从下一个工作单元生效。</p>
      </div>
      <button type="button" :disabled="!!pending || state?.hardware.status === 'detecting'" @click="act('recheck', api.recheck)">
        {{ state?.hardware.status === 'detecting' ? '正在检测…' : '重新检测显卡' }}
      </button>
    </header>

    <p v-if="error" class="las-banner is-error" role="alert">
      <span>{{ error }}</span>
      <button type="button" :disabled="!!pending" @click="refresh">刷新状态</button>
    </p>
    <p v-if="connectionError" class="las-banner is-note" role="status">
      <span>{{ connectionError }}</span>
      <button type="button" @click="refresh">刷新状态</button>
    </p>
    <p v-if="notice" class="las-banner is-notice" role="status">{{ notice }}</p>
    <p v-if="!state && !error" class="las-loading" role="status">正在读取本地加速状态…</p>

    <template v-if="state">
      <!-- 顶部总览卡 + 极简全局开关 (C) -->
      <section class="las-hero las-card" aria-label="硬件加速总览" data-testid="las-hero-card">
        <div class="las-hero-main">
          <div class="las-hero-copy">
            <div class="las-hero-title-row">
              <span class="las-status-dot" :class="`is-${summary?.tone || 'muted'}`" aria-hidden="true" />
              <strong class="las-hero-title">{{ heroTitle }}</strong>
              <span v-if="primaryGpu" class="las-pill is-neutral">{{ bytes(primaryGpu.dedicated_memory_bytes) }} 显存</span>
              <span v-if="summary" class="las-pill" :class="`is-${summary.tone}`" data-testid="las-hero-badge">{{ summary.badge }}</span>
            </div>
            <p class="las-hero-desc">{{ heroSubtitle }}</p>
          </div>

          <div v-if="canToggleGlobalMode" class="las-mode-switch" role="group" aria-label="硬件加速模式" data-testid="las-global-mode">
            <button
              type="button"
              class="las-mode-btn"
              :class="{ 'is-active': globalMode === 'auto' }"
              :aria-pressed="globalMode === 'auto'"
              :disabled="!!pending"
              data-testid="las-mode-auto"
              @click="applyGlobalMode('auto')"
            >
              自动加速
            </button>
            <button
              type="button"
              class="las-mode-btn"
              :class="{ 'is-active': globalMode === 'cpu' }"
              :aria-pressed="globalMode === 'cpu'"
              :disabled="!!pending"
              data-testid="las-mode-cpu"
              @click="applyGlobalMode('cpu')"
            >
              仅 CPU
            </button>
          </div>
          <button
            v-else-if="['error', 'unverified'].includes(state.hardware.status)"
            type="button"
            class="las-btn-secondary"
            :disabled="!!pending || state.hardware.status === 'detecting'"
            @click="act('recheck', api.recheck)"
          >
            重新检测显卡
          </button>
        </div>

        <p v-if="globalMode === 'custom'" class="las-hero-custom-note">
          当前各功能使用了自定义设备偏好；点击上方按钮可一键恢复“自动加速”或“仅 CPU”，或在下方“高级与故障排查”中单独调整。
        </p>

        <!-- 始终在顶部暴露硬件、CUDA 与组件错误，避免被折叠隐藏 -->
        <p v-if="['error', 'unsupported'].includes(state.hardware.status)" role="alert" class="las-inline-error">
          {{ state.hardware.status === 'unsupported' ? '当前系统不支持' : '检测失败' }}：{{ state.hardware.error }}
        </p>
        <p v-for="device in devicesWithCudaError" :key="`cuda-err-${device.identity}`" role="alert" class="las-inline-error">
          {{ device.name }} · CUDA 不可用：{{ device.cuda_error }}
        </p>
        <p v-for="item in componentErrors" :key="`comp-err-${item.backend}`" role="alert" class="las-inline-error">
          {{ backendLabel(item.backend) }}：{{ item.error }}
        </p>

        <!-- 匹配本机显卡的缺失组件或正在下载进度直接在此闭环 -->
        <div v-if="matchedComponentPrompt" class="las-quick-component" data-testid="las-quick-component">
          <div class="las-row">
            <div>
              <strong>{{ backendLabel(matchedComponentPrompt.backend) }} 加速组件</strong>
              <p class="las-note">
                {{ matchedComponentPrompt.component.installed
                  ? '组件已安装'
                  : `组件未安装 · ${bytes(matchedComponentPrompt.component.size)}` }}
                <template v-if="matchedComponentPrompt.component.reason"> · {{ matchedComponentPrompt.component.reason }}</template>
              </p>
            </div>
            <div class="las-actions">
              <button
                v-if="!matchedComponentPrompt.component.installed && !componentBusy(matchedComponentPrompt.component)"
                type="button"
                class="las-btn-primary"
                :disabled="!!pending || !matchedComponentPrompt.component.supported"
                @click="componentAction(matchedComponentPrompt.backend, 'download')"
              >
                {{ matchedComponentPrompt.component.job?.status === 'paused' ? '继续下载' : '下载组件' }}
              </button>
              <button
                v-if="componentBusy(matchedComponentPrompt.component)"
                type="button"
                :disabled="!!pending"
                @click="componentAction(matchedComponentPrompt.backend, 'pause')"
              >
                暂停
              </button>
            </div>
          </div>
          <div v-if="matchedComponentPrompt.component.job && matchedComponentPrompt.component.job.status !== 'done'" class="las-download">
            <p>{{ jobLabel(matchedComponentPrompt.component.job) }} · {{ bytes(matchedComponentPrompt.component.job.bytes) }} / {{ bytes(matchedComponentPrompt.component.job.total || matchedComponentPrompt.component.size) }}</p>
            <progress
              v-if="matchedComponentPrompt.component.job.total"
              :value="matchedComponentPrompt.component.job.bytes"
              :max="matchedComponentPrompt.component.job.total"
              :aria-label="`${backendLabel(matchedComponentPrompt.backend)}组件下载进度`"
            />
          </div>
        </div>
      </section>

      <!-- 核心加速功能生效状态卡（OCR + 本地检索） -->
      <section class="las-section" aria-label="功能与运行设备">
        <div class="las-section-head">
          <h4>生效状态</h4>
          <span class="las-note">仅作用于本地计算，修改从下一个工作单元生效</span>
        </div>

        <div class="las-feature-list">
          <article
            v-for="feature in managedFeatures"
            :key="feature.id"
            :data-feature="feature.id"
            class="las-feature-card las-card"
          >
            <div class="las-feature-top">
              <div class="las-feature-identity">
                <div class="las-feature-title-line">
                  <h5>{{ feature.name }}</h5>
                  <span class="las-model-tag">{{ feature.model?.name || '尚未选择模型' }}</span>
                </div>
                <p class="las-feature-hint">{{ featureBenefitHint(feature.id) }}</p>
              </div>
              <span class="las-pill" :class="`is-${featureBadge(feature).tone}`">{{ featureBadge(feature).label }}</span>
            </div>

            <!-- 实际运行 / 就绪状态 -->
            <div class="las-runtime-box" :class="`is-${featureRuntimeTone(feature)}`">
              <p class="las-runtime-line">
                <template v-if="feature.runtime?.actual_device">
                  {{ feature.runtime.active === false ? '' : '实际运行：' }}{{ accelerationRuntimeText(feature.runtime) }}
                  <span v-if="runtimeClock(feature.runtime)" class="las-runtime-time">· {{ runtimeClock(feature.runtime) }}</span>
                </template>
                <template v-else-if="featureReadyCandidate(feature) && feature.settings.device !== 'cpu' && !(feature.id === 'search' && !account)">
                  已就绪 · 下次运行优先使用 {{ featureReadyCandidate(feature).device.name }}
                  <span class="las-runtime-idle">（本次启动尚未运行）</span>
                </template>
                <template v-else-if="feature.settings.device === 'cpu'">
                  当前设为仅使用 CPU<span class="las-runtime-idle">（尚未运行）</span>
                </template>
                <template v-else>
                  实际运行：尚未运行
                </template>
              </p>

              <!-- 实测校验依据（算子占比与样本耗时） -->
              <p v-if="featureProofText(feature)" class="las-proof-line" data-testid="las-proof-line">
                {{ featureProofText(feature) }}
              </p>
            </div>

            <p v-if="feature.id === 'search' && !account" class="las-note las-feature-note">
              请先选择微信账号，再设置检索设备。
            </p>
            <p v-if="missingSelection(feature)" class="las-inline-error">
              已选 GPU 当前不可用，请在下方“高级与故障排查”中检查设备与验证状态。
            </p>

            <!-- 仅在正在验证、或存在未通过/失败候选时露出内联操作，避免已验证项重复堆砌 -->
            <div v-for="job in featureJobs(feature)" :key="job.id" class="las-row las-job">
              <span>正在验证 {{ backendLabel(job.backend) }}…</span>
              <button type="button" :disabled="!!pending" @click="act(`cancel:${job.id}`, () => api.cancel(job.id))">取消验证</button>
            </div>

            <div v-for="candidate in pendingCandidates(feature)" :key="candidate.value" class="las-action-strip">
              <div class="las-action-strip-copy">
                <span>{{ backendLabel(candidate.backend) }} · {{ candidate.device.name }}</span>
                <p>{{ validationBlocked(feature, candidate) || validationLabel(feature, candidate) }}</p>
              </div>
              <button
                type="button"
                class="las-btn-secondary"
                :disabled="!!pending || !!validationBlocked(feature, candidate) || validating(feature)"
                @click="validate(feature, candidate)"
              >
                验证 {{ backendLabel(candidate.backend) }}
              </button>
            </div>
          </article>
        </div>
      </section>

      <!-- 语音转文字轻提示条（不再占整块不可编辑功能卡） -->
      <div v-if="voiceFeature" data-feature="voice" class="las-voice-strip">
        <div class="las-voice-copy">
          <strong>{{ voiceFeature.name }}</strong>
          <span v-if="voiceFeature.model?.name" class="las-note">（{{ voiceFeature.model.name }}）</span>
          <span class="las-voice-sep">·</span>
          <span class="las-voice-runtime">实际运行：{{ accelerationRuntimeText(voiceFeature.runtime) }}</span>
          <span class="las-voice-sep">·</span>
          <span class="las-note">当前后端未接入 AMD；模型与设备偏好在“语音转文字”中设置</span>
        </div>
        <button v-if="inDialog" type="button" class="las-link-btn" @click="emit('open-voice-settings')">
          前往设置 →
        </button>
      </div>

      <!-- 底部折叠：高级与故障排查 (C) -->
      <details
        class="las-advanced las-card"
        data-testid="las-advanced"
        :open="advancedOpen"
        @toggle="advancedOpen = $event.target.open"
      >
        <summary class="las-advanced-summary">
          <div class="las-advanced-summary-copy">
            <strong>高级与故障排查</strong>
            <span>
              分功能指定设备 · 重新验证 · 全部显卡{{ excludedDevices.length ? `（含 ${excludedDevices.length} 个已忽略适配器）` : '' }} · 加速组件与离线导入
            </span>
          </div>
          <span class="las-advanced-toggle">{{ advancedOpen ? '收起' : '展开' }}</span>
        </summary>

        <div class="las-advanced-body">
          <!-- 1. 分功能设备覆盖与重新验证 -->
          <section class="las-adv-group" aria-label="分功能设备偏好">
            <div class="las-adv-head">
              <h5>分功能设备偏好与重新验证</h5>
              <span class="las-note">自动模式优先已验证 CUDA，其次 AMD DirectML；显式选择 GPU 故障时会停止任务。</span>
            </div>

            <div
              v-for="feature in managedFeatures"
              :key="`adv-${feature.id}`"
              :data-feature-control="feature.id"
              class="las-adv-feature"
            >
              <div class="las-row">
                <div>
                  <strong>{{ feature.name }}</strong>
                  <p class="las-note">{{ feature.model?.name || '尚未选择模型' }}</p>
                </div>
                <label class="las-choice">
                  <span>运行偏好</span>
                  <select
                    :aria-label="`${feature.name}运行偏好`"
                    :value="selection(feature.settings)"
                    :disabled="!!pending || (feature.id === 'search' && !account)"
                    @change="save(feature, $event.target.value)"
                  >
                    <option :value="selection({ device: 'auto' })">自动</option>
                    <option :value="selection({ device: 'cpu' })">CPU</option>
                    <option
                      v-for="candidate in candidates(feature)"
                      :key="candidate.value"
                      :value="candidate.value"
                      :data-backend="candidate.backend"
                      :disabled="!passed(feature, candidate)"
                    >
                      {{ backendLabel(candidate.backend) }} · {{ candidate.device.name }}{{ passed(feature, candidate) ? '' : '（需验证）' }}
                    </option>
                    <option v-if="missingSelection(feature)" :value="selection(feature.settings)" disabled>
                      已选 GPU 当前不可用，请检查设备与验证状态
                    </option>
                  </select>
                </label>
              </div>

              <div v-for="candidate in candidates(feature)" :key="`adv-val-${candidate.value}`" class="las-validation">
                <div>
                  <span>{{ backendLabel(candidate.backend) }} · {{ candidate.device.name }}</span>
                  <p>{{ validationBlocked(feature, candidate) || validationLabel(feature, candidate) }}</p>
                </div>
                <button
                  type="button"
                  :disabled="!!pending || !!validationBlocked(feature, candidate) || validating(feature)"
                  @click="validate(feature, candidate)"
                >
                  {{ passed(feature, candidate) ? `重新验证 ${backendLabel(candidate.backend)}` : `验证 ${backendLabel(candidate.backend)}` }}
                </button>
              </div>
            </div>
          </section>

          <!-- 2. 本机显卡完整清单（虚拟适配器分组收拢） -->
          <section class="las-adv-group" aria-label="本机显卡">
            <div class="las-row las-adv-head">
              <div>
                <h5>本机显卡</h5>
                <p class="las-note">更换显卡、升级驱动或解除故障隔离后，点击重新检测。</p>
              </div>
              <button
                type="button"
                :disabled="!!pending || state.hardware.status === 'detecting'"
                @click="act('recheck', api.recheck)"
              >
                {{ state.hardware.status === 'detecting' ? '正在检测…' : '重新检测显卡' }}
              </button>
            </div>

            <p v-if="state.hardware.status === 'detecting'" role="status" class="las-note">正在检测显卡…</p>
            <p v-else-if="state.hardware.status === 'unverified'" class="las-note">尚未检测显卡。</p>
            <p v-else-if="state.hardware.status === 'ready' && !state.hardware.devices.length" class="las-note">未发现显卡，可使用 CPU。</p>

            <ul v-if="eligibleDevices.length" class="las-devices">
              <li v-for="device in eligibleDevices" :key="device.identity || device.luid">
                <div>
                  <strong>{{ device.name }}</strong>
                  <span class="las-note"> · {{ bytes(device.dedicated_memory_bytes) }} 专用显存</span>
                </div>
                <p>已发现 · 驱动 {{ device.driver || '未知' }}</p>
                <p v-if="device.cuda_error" class="las-inline-error" role="alert">CUDA 不可用：{{ device.cuda_error }}</p>
              </li>
            </ul>

            <details v-if="excludedDevices.length" class="las-excluded" data-testid="las-excluded-devices">
              <summary>已自动忽略 {{ excludedDevices.length }} 个不参与加速的虚拟/软件适配器</summary>
              <ul class="las-devices is-compact">
                <li v-for="device in excludedDevices" :key="device.identity || device.luid || device.name">
                  <strong>{{ device.name }}</strong>
                  <span class="las-note"> · {{ exclusionLabel(device.exclusion_reason) }}</span>
                </li>
              </ul>
            </details>
          </section>

          <!-- 3. 加速组件与离线导入 -->
          <section class="las-adv-group" aria-label="加速组件">
            <div class="las-adv-head">
              <h5>加速组件与离线导入</h5>
              <span class="las-note">检索与 OCR 共用组件；组件安装完成后仍需验证当前模型。</span>
            </div>

            <article
              v-for="item in sortedComponents"
              :key="item.backend"
              :data-component="item.backend"
              class="las-component"
            >
              <div class="las-row">
                <div>
                  <div class="las-comp-title">
                    <strong>{{ backendLabel(item.backend) }}</strong>
                    <span v-if="item.matched" class="las-pill is-gpu">匹配本机显卡</span>
                  </div>
                  <p class="las-note">
                    {{ item.component.installed ? '组件已安装' : `组件未安装 · ${bytes(item.component.size)}` }}
                    <template v-if="item.component.reason"> · {{ item.component.reason }}</template>
                  </p>
                </div>
                <div class="las-actions">
                  <button
                    v-if="!item.component.installed && !componentBusy(item.component)"
                    type="button"
                    :disabled="!!pending || !item.component.supported"
                    @click="componentAction(item.backend, 'download')"
                  >
                    {{ item.component.job?.status === 'paused' ? '继续下载' : '下载组件' }}
                  </button>
                  <button
                    v-if="componentBusy(item.component)"
                    type="button"
                    :disabled="!!pending"
                    @click="componentAction(item.backend, 'pause')"
                  >
                    暂停
                  </button>
                  <button
                    type="button"
                    :disabled="!!pending || componentBusy(item.component) || !item.component.supported"
                    @click="importBackend = importBackend === item.backend ? '' : item.backend"
                  >
                    离线导入
                  </button>
                </div>
              </div>
              <p v-if="item.component.error" class="las-inline-error" role="alert">{{ item.component.error }}</p>
              <div v-if="item.component.job && item.component.job.status !== 'done'" class="las-download">
                <p>{{ jobLabel(item.component.job) }} · {{ bytes(item.component.job.bytes) }} / {{ bytes(item.component.job.total || item.component.size) }}</p>
                <progress
                  v-if="item.component.job.total"
                  :value="item.component.job.bytes"
                  :max="item.component.job.total"
                  :aria-label="`${backendLabel(item.backend)}组件下载进度`"
                />
                <p v-if="item.component.job.error" class="las-inline-error" role="alert">{{ item.component.job.error }}</p>
              </div>
              <form
                v-if="importBackend === item.backend"
                class="las-import"
                @submit.prevent="componentAction(item.backend, 'import', { path: importPath })"
              >
                <label>
                  本机组件文件目录
                  <input v-model.trim="importPath" required placeholder="填写 wheel 文件所在目录的完整路径" />
                </label>
                <button type="submit" :disabled="!!pending || !importPath || componentBusy(item.component)">校验并导入</button>
              </form>
            </article>
          </section>
        </div>
      </details>
    </template>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useChatAccountsStore } from '~/stores/chatAccounts'
import {
  useLocalAccelerationApi,
  accelerationBackendLabel,
  accelerationGpuRatio,
  accelerationRuntimeText,
  formatDurationMs,
  summarizeAccelerationStatus,
} from '~/composables/useLocalAccelerationApi'
import { useVisibilityPolling } from '~/composables/useVisibilityPolling'

const props = defineProps({
  active: { type: Boolean, default: true },
  inDialog: { type: Boolean, default: false },
  initialSnapshot: { type: Object, default: null },
})
const emit = defineEmits(['open-voice-settings', 'snapshot'])

const accounts = useChatAccountsStore()
const api = useLocalAccelerationApi()
const account = computed(() => accounts.selectedAccount?.value ?? accounts.selectedAccount ?? '')

const initialSnapshotJson = props.initialSnapshot ? JSON.stringify(props.initialSnapshot) : ''
const state = ref(initialSnapshotJson ? JSON.parse(initialSnapshotJson) : null)
const error = ref('')
const notice = ref('')
const pending = ref('')
const connectionError = ref('')
const importBackend = ref('')
const importPath = ref('')
const advancedOpen = ref(false)

let scope = 0
let stopEvents
let refreshTask
let refreshQueued = false
let statusController = null
let lastSnapshotJson = initialSnapshotJson

const polling = useVisibilityPolling(() => {
  if (props.active) void refresh()
}, 5000)

const backendLabel = accelerationBackendLabel
const bytes = value => value == null ? '大小未知' : value < 1024 ** 2 ? `${Math.ceil(value / 1024)} KB` : value < 1024 ** 3 ? `${(value / 1024 ** 2).toFixed(1)} MB` : `${(value / 1024 ** 3).toFixed(1)} GB`
const exclusionLabel = reason => ({ virtual_adapter: '虚拟适配器，不参与加速', software_adapter: '软件渲染器，不参与加速', render_unsupported: '不支持模型渲染计算' })[reason] || reason
const selection = settings => JSON.stringify({ device: settings.device, device_identity: ['cuda', 'dml'].includes(settings.device) ? settings.device_identity : null })

const summary = computed(() => summarizeAccelerationStatus(state.value))
const allDevices = computed(() => state.value?.hardware?.devices || [])
const eligibleDevices = computed(() => allDevices.value.filter(device => device.eligible))
const excludedDevices = computed(() => allDevices.value.filter(device => !device.eligible))
const primaryGpu = computed(() => eligibleDevices.value[0] || null)
const devicesWithCudaError = computed(() => eligibleDevices.value.filter(device => device.cuda_error))

const managedFeatures = computed(() => {
  const list = (state.value?.features || []).filter(item => ['ocr', 'search'].includes(item.id))
  // OCR 是最直观的显卡提速场景，优先排在前面
  return [...list].sort((a, b) => (a.id === 'ocr' ? -1 : b.id === 'ocr' ? 1 : 0))
})
const voiceFeature = computed(() => (state.value?.features || []).find(item => item.id === 'voice') || null)

const matchedBackends = computed(() => {
  const set = new Set()
  for (const device of eligibleDevices.value) {
    if (device.vendor === 'nvidia') set.add('cuda')
    if (device.vendor === 'amd') set.add('dml')
  }
  return set
})

const sortedComponents = computed(() => {
  const entries = Object.entries(state.value?.components || {}).map(([backend, component]) => ({
    backend,
    component,
    matched: matchedBackends.value.has(backend),
  }))
  return entries.sort((a, b) => Number(b.matched) - Number(a.matched))
})

const componentErrors = computed(() => sortedComponents.value
  .map(item => ({ backend: item.backend, error: item.component.error || item.component.job?.error || '' }))
  .filter(item => item.error))

const matchedComponentPrompt = computed(() => {
  const target = sortedComponents.value.find(item => item.matched && (!item.component.installed || componentBusy(item.component) || item.component.job?.status === 'paused'))
  return target || null
})

const heroTitle = computed(() => {
  if (!state.value) return ''
  if (primaryGpu.value && state.value.hardware.status === 'ready') return primaryGpu.value.name
  return summary.value?.title || '本地硬件加速'
})

const heroSubtitle = computed(() => {
  if (!state.value) return ''
  if (primaryGpu.value && state.value.hardware.status === 'ready') {
    const parts = [`驱动 ${primaryGpu.value.driver || '未知'}`]
    const matchedBackend = primaryGpu.value.vendor === 'nvidia' ? 'cuda' : primaryGpu.value.vendor === 'amd' ? 'dml' : ''
    if (matchedBackend && state.value.components?.[matchedBackend]?.installed) {
      parts.push(`${backendLabel(matchedBackend)} 组件已就绪`)
    }
    if (excludedDevices.value.length) {
      parts.push(`已自动忽略 ${excludedDevices.value.length} 个虚拟/软件适配器`)
    }
    return parts.join(' · ')
  }
  return summary.value?.detail || ''
})

const configurableFeatures = computed(() => managedFeatures.value.filter(f => f.id === 'ocr' || Boolean(account.value)))
const canToggleGlobalMode = computed(() => state.value?.hardware?.status === 'ready' && eligibleDevices.value.length > 0 && configurableFeatures.value.length > 0)
const globalMode = computed(() => {
  const list = configurableFeatures.value
  if (!list.length) return 'auto'
  if (list.every(f => f.settings?.device === 'auto')) return 'auto'
  if (list.every(f => f.settings?.device === 'cpu')) return 'cpu'
  return 'custom'
})

const candidates = feature => ['search', 'ocr'].includes(feature.id)
  ? (feature.supported_backends || [])
    .filter(backend => ['cuda', 'dml'].includes(backend))
    .flatMap(backend => eligibleDevices.value
      .filter(device => device.vendor === (backend === 'cuda' ? 'nvidia' : 'amd'))
      .map(device => ({ backend, device, value: selection({ device: backend, device_identity: device.identity }) })))
  : []

const validation = (feature, candidate) => (feature.validations || []).find(item => item.backend === candidate.backend && item.device_identity === candidate.device.identity)
const validationBlocked = (feature, candidate) => state.value.hardware.status !== 'ready' ? '请先重新检测显卡。'
  : candidate.backend === 'cuda' && candidate.device.cuda_index == null ? candidate.device.cuda_error || '无法确定 NVIDIA CUDA 设备编号，请重新检测。'
    : !feature.model ? '请先选择并安装当前模型。'
    : feature.id === 'search' && !account.value ? '请先选择微信账号。'
      : !state.value.components?.[candidate.backend]?.installed ? `请先安装 ${backendLabel(candidate.backend)} 组件。` : ''
const passed = (feature, candidate) => !validationBlocked(feature, candidate) && validation(feature, candidate)?.status === 'passed'
const validationLabel = (feature, candidate) => {
  const record = validation(feature, candidate)
  return `${({ unverified: '当前模型尚未验证', validating: '当前模型正在验证', passed: '当前模型已通过验证', failed: '当前模型验证失败', cancelled: '验证已取消' })[record?.status || 'unverified']}${record?.reason ? ` · ${record.reason}` : ''}`
}
const missingSelection = feature => ['cuda', 'dml'].includes(feature.settings?.device) && !candidates(feature).some(item => item.value === selection(feature.settings))
const featureJobs = feature => (state.value?.jobs || []).filter(job => job.feature === feature.id && job.model === feature.model?.id && ['queued', 'running', 'validating'].includes(job.status))
const validating = feature => featureJobs(feature).length > 0
const componentBusy = component => ['queued', 'running', 'pausing'].includes(component?.job?.status)
const jobLabel = job => ({ queued: '等待下载', running: '正在处理组件', paused: '已暂停', error: '组件处理失败', cancelled: '已取消' })[job.status] || job.stage || job.status

const featureReadyCandidate = feature => candidates(feature).find(candidate => passed(feature, candidate)) || null
const pendingCandidates = feature => {
  if (feature.settings?.device === 'cpu') return []
  return candidates(feature).filter(candidate => !passed(feature, candidate))
}

const featureBenefitHint = id => id === 'ocr'
  ? '图片与扫描 PDF 文字识别：GPU 提速最明显（通常快数倍至十余倍）'
  : '聊天语义索引与检索：大批量建索引时受益明显，轻查询与 CPU 接近'

const featureBadge = feature => {
  if (feature.id === 'search' && !account.value) return { tone: 'muted', label: '需先选账号' }
  if (validating(feature)) return { tone: 'active', label: '验证中' }
  if (feature.runtime?.active && feature.runtime?.actual_device && feature.runtime.actual_device !== 'cpu') {
    return { tone: 'gpu', label: 'GPU 运行中' }
  }
  if (feature.runtime?.using_fallback) return { tone: 'warning', label: '已回退 CPU' }
  if (feature.settings?.device === 'cpu') return { tone: 'muted', label: '仅 CPU' }
  if (missingSelection(feature)) return { tone: 'warning', label: '设备不可用' }
  if (featureReadyCandidate(feature)) return { tone: 'gpu', label: 'GPU 已就绪' }
  const all = candidates(feature)
  if (!all.length) return { tone: 'muted', label: 'CPU' }
  if (all.some(c => validation(feature, c)?.status === 'failed')) return { tone: 'warning', label: '验证失败' }
  if (all.every(c => !state.value?.components?.[c.backend]?.installed)) return { tone: 'attention', label: '待安装组件' }
  return { tone: 'attention', label: '待验证' }
}

const featureRuntimeTone = feature => {
  if (feature.runtime?.using_fallback) return 'warning'
  if (feature.runtime?.actual_device && feature.runtime.actual_device !== 'cpu') return 'gpu'
  if (!feature.runtime?.actual_device && featureReadyCandidate(feature) && feature.settings?.device !== 'cpu') return 'ready'
  return 'muted'
}

const runtimeClock = runtime => {
  const ts = Number(runtime?.updated)
  if (!Number.isFinite(ts) || ts <= 0) return ''
  try {
    return new Date(ts * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
  } catch {
    return ''
  }
}

const featureProofText = feature => {
  const candidate = featureReadyCandidate(feature)
  if (!candidate) return ''
  const evidence = validation(feature, candidate)?.evidence
  if (!evidence) return ''
  const parts = []
  const ratio = accelerationGpuRatio(evidence)
  if (ratio) {
    parts.push(ratio.cpuNodes > 0
      ? `校验实测：${ratio.pct}% 算子由显卡执行（${ratio.gpuNodes} GPU / ${ratio.cpuNodes} CPU）`
      : `校验实测：100% 算子由显卡执行（${ratio.gpuNodes} GPU）`)
  }
  const gpuMs = Number(evidence.gpu_sample_ms)
  const cpuMs = Number(evidence.cpu_sample_ms)
  if (Number.isFinite(gpuMs) && gpuMs > 0 && Number.isFinite(cpuMs) && cpuMs > 0) {
    if (cpuMs > gpuMs * 1.15) {
      parts.push(`样本提速约 ${(cpuMs / gpuMs).toFixed(1)}×（CPU ${formatDurationMs(cpuMs)} → GPU ${formatDurationMs(gpuMs)}）`)
    } else {
      parts.push(`校验样本 CPU ${formatDurationMs(cpuMs)} / GPU ${formatDurationMs(gpuMs)}（轻样本接近，大批量更稳）`)
    }
  } else if (Number.isFinite(Number(evidence.sample_ms)) && Number(evidence.sample_ms) > 0) {
    parts.push(`校验样本单次识别 ${formatDurationMs(Number(evidence.sample_ms))} · 精度与 CPU 基线一致`)
  }
  return parts.join(' · ')
}

function buildFeatureSaveBody(feature, choice) {
  const fields = ['enabled', 'model', 'usernames', 'days', 'start', 'end', 'device', 'device_id', 'device_identity', 'auto_update', 'read_batch_size', 'agent_global']
  const config = feature.id === 'search'
    ? Object.fromEntries(fields.filter(key => key in feature.settings).map(key => [key, feature.settings[key]]))
    : {}
  if (config.agent_global) config.usernames = []
  return { ...config, ...choice }
}

function abortStatusRequest() {
  statusController?.abort()
  statusController = null
}

function refresh() {
  refreshQueued = true
  if (refreshTask) return refreshTask
  const current = account.value
  const stamp = scope
  const task = Promise.resolve().then(async () => {
    // Merge an event burst; events received during a request require one fresh snapshot.
    while (refreshQueued && stamp === scope) {
      refreshQueued = false
      const controller = typeof AbortController === 'function' ? new AbortController() : null
      statusController = controller
      try {
        const result = await api.status(current, controller ? { signal: controller.signal } : {})
        if (stamp === scope) {
          const serialized = JSON.stringify(result)
          if (serialized !== lastSnapshotJson) {
            state.value = result
            lastSnapshotJson = serialized
          }
          error.value = ''
          emit('snapshot', { account: current, data: result })
        }
      } catch (cause) {
        if (cause?.aborted || cause?.name === 'AbortError' || controller?.signal?.aborted) {
          if (stamp !== scope) return
          continue
        }
        if (stamp === scope) error.value = cause?.message || '读取本地加速状态失败'
      } finally {
        if (statusController === controller) statusController = null
      }
    }
  }).finally(() => {
    if (refreshTask === task) refreshTask = null
  })
  refreshTask = task
  return task
}

async function act(key, action, message = '') {
  if (pending.value) return
  const stamp = scope
  pending.value = key
  error.value = ''
  notice.value = ''
  try {
    await action()
    if (stamp === scope) {
      await refresh()
      if (stamp === scope) notice.value = message
    }
  } catch (cause) {
    if (stamp === scope) error.value = cause.message
  } finally {
    if (stamp === scope) pending.value = ''
  }
}

function validate(feature, candidate) {
  return act(`validate:${feature.id}`, () => api.validate({
    feature: feature.id,
    backend: candidate.backend,
    device_identity: candidate.device.identity,
    ...(feature.id === 'search' ? { account: account.value } : {}),
  }))
}

function save(feature, value) {
  const choice = JSON.parse(value)
  const body = buildFeatureSaveBody(feature, choice)
  return act(`save:${feature.id}`, () => api.save(feature.id, account.value, body), '运行偏好已保存，从下一个工作单元生效。')
}

function applyGlobalMode(mode) {
  const targets = configurableFeatures.value.filter(feature => feature.settings?.device !== mode || feature.settings?.device_identity !== null)
  if (!targets.length) return
  const currentAccount = account.value
  const choice = { device: mode, device_identity: null }
  const label = mode === 'auto' ? '已切换为自动加速，从下一个工作单元生效。' : '已切换为仅使用 CPU，从下一个工作单元生效。'
  return act(`global:${mode}`, async () => {
    for (const feature of targets) {
      await api.save(feature.id, currentAccount, buildFeatureSaveBody(feature, choice))
    }
  }, label)
}

function componentAction(backend, action, body) {
  const stamp = scope
  return act(`${backend}:${action}`, async () => {
    await api.component(backend, action, body, account.value)
    if (action === 'import' && stamp === scope) {
      importBackend.value = ''
      importPath.value = ''
    }
  })
}

function stopWatching() {
  stopEvents?.()
  stopEvents = undefined
  polling.stop()
}

watch([account, () => props.active], async ([current, active], [previousAccount], onCleanup) => {
  let stopped = false
  onCleanup(() => {
    stopped = true
    stopWatching()
  })
  // Scrolling or toggling keeps loaded data; only an account change clears its snapshot.
  const isInitialMount = previousAccount === undefined
  if (!isInitialMount && current !== previousAccount) {
    scope++
    abortStatusRequest()
    refreshTask = null
    refreshQueued = false
    state.value = null
    lastSnapshotJson = ''
    pending.value = ''
    error.value = ''
    notice.value = ''
    connectionError.value = ''
    importBackend.value = ''
    importPath.value = ''
  } else if (isInitialMount) {
    scope++
  }
  if (!active) return
  const stamp = scope
  await refresh()
  if (stopped || stamp !== scope) return
  stopEvents = api.events(
    current,
    event => {
      if (!stopped && stamp === scope && (!event.account || event.account === current)) {
        connectionError.value = ''
        refresh()
      }
    },
    state.value?.event_cursor || 0,
    () => {
      if (!stopped && stamp === scope) connectionError.value = '状态连接已中断，可点击“刷新状态”重新读取。'
    },
  )
  // Voice exposes snapshots without acceleration events.
  polling.start()
}, { immediate: true })

onBeforeUnmount(() => {
  scope++
  abortStatusRequest()
  stopWatching()
})
</script>

<style scoped>
.acceleration-settings {
  color: var(--app-text-primary);
  font-size: 12px;
  line-height: 1.6;
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.las-card {
  background: var(--app-surface-bg);
  border: 1px solid var(--app-border);
}
.acceleration-settings :is(h3, h4, h5, p) { margin: 0; }
.acceleration-settings h3 { font-size: 16px; font-weight: 650; }
.acceleration-settings h4 { font-size: 13px; font-weight: 650; }
.acceleration-settings h5 { font-size: 13px; font-weight: 600; }
.acceleration-settings p { color: var(--app-text-secondary); overflow-wrap: anywhere; }

.las-heading,
.las-row,
.las-section-head,
.las-feature-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.las-heading { align-items: flex-start; }

.las-loading { padding: 12px 0; }
.las-note { font-size: 11px; color: var(--app-text-secondary); }

.las-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 9px 12px;
  border-radius: 12px;
  font-size: 12px;
  border: 1px solid var(--app-border);
  background: var(--app-surface-soft);
}
.las-banner.is-error {
  color: var(--danger-color, #c43d35);
  border-color: color-mix(in srgb, var(--danger-color, #c43d35) 35%, transparent);
  background: color-mix(in srgb, var(--danger-color, #c43d35) 8%, transparent);
}
.las-banner.is-notice {
  color: var(--app-accent, #079b57);
  border-color: color-mix(in srgb, var(--app-accent, #079b57) 30%, transparent);
  background: color-mix(in srgb, var(--app-accent, #079b57) 8%, transparent);
}

.las-hero {
  border-radius: 16px;
  padding: 16px 18px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.las-hero-main {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}
.las-hero-copy { min-width: 0; flex: 1; }
.las-hero-title-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.las-hero-title { font-size: 14px; font-weight: 650; }
.las-hero-desc { margin-top: 4px; font-size: 11px; }
.las-hero-custom-note { font-size: 11px; color: var(--app-text-secondary); }

.las-status-dot {
  width: 9px;
  height: 9px;
  border-radius: 999px;
  flex: none;
  background: var(--app-text-muted, #98a2b3);
}
.las-status-dot.is-gpu {
  background: var(--app-accent, #07b75b);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--app-accent, #07b75b) 20%, transparent);
}
.las-status-dot.is-active,
.las-status-dot.is-attention,
.las-status-dot.is-warning {
  background: #d97706;
  box-shadow: 0 0 0 3px rgba(217, 119, 6, 0.18);
}
.las-status-dot.is-error {
  background: var(--danger-color, #cb4b43);
  box-shadow: 0 0 0 3px rgba(203, 75, 67, 0.18);
}

.las-pill {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 550;
  white-space: nowrap;
  border: 1px solid transparent;
}
.las-pill.is-gpu {
  color: #078a45;
  background: color-mix(in srgb, #07b75b 13%, transparent);
  border-color: color-mix(in srgb, #07b75b 28%, transparent);
}
.las-pill.is-active,
.las-pill.is-attention,
.las-pill.is-warning {
  color: #b45309;
  background: rgba(245, 158, 11, 0.14);
  border-color: rgba(245, 158, 11, 0.3);
}
.las-pill.is-error {
  color: var(--danger-color, #c43d35);
  background: rgba(203, 75, 67, 0.12);
  border-color: rgba(203, 75, 67, 0.3);
}
.las-pill.is-muted,
.las-pill.is-neutral {
  color: var(--app-text-secondary);
  background: var(--app-surface-soft);
  border-color: var(--app-border-soft);
}
:global([data-theme='dark'] .las-pill.is-gpu) { color: #64d49c; }
:global([data-theme='dark'] .las-pill.is-active),
:global([data-theme='dark'] .las-pill.is-attention),
:global([data-theme='dark'] .las-pill.is-warning) { color: #fbbf24; }

.las-mode-switch {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  padding: 3px;
  border-radius: 999px;
  background: var(--app-surface-soft);
  border: 1px solid var(--app-border-soft);
  flex: none;
}
.las-mode-btn {
  border: 0 !important;
  background: transparent !important;
  min-height: 28px !important;
  padding: 4px 12px !important;
  border-radius: 999px !important;
  font-size: 12px;
  color: var(--app-text-secondary);
}
.las-mode-btn.is-active {
  background: color-mix(in srgb, var(--app-accent, #07b75b) 14%, var(--app-surface-bg)) !important;
  color: var(--app-accent, #078a45);
  font-weight: 600;
}

.las-quick-component {
  padding-top: 12px;
  border-top: 1px solid var(--app-border-soft);
}

.las-inline-error {
  color: var(--danger-color, #c43d35) !important;
  font-size: 11px;
  padding: 6px 10px;
  border-radius: 8px;
  background: color-mix(in srgb, var(--danger-color, #c43d35) 8%, transparent);
}

.las-section { display: flex; flex-direction: column; gap: 10px; }
.las-feature-list { display: flex; flex-direction: column; gap: 10px; }
.las-feature-card {
  border-radius: 16px;
  padding: 14px 16px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.las-feature-identity { min-width: 0; }
.las-feature-title-line { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.las-model-tag {
  font-size: 11px;
  color: var(--app-text-secondary);
  background: var(--app-surface-soft);
  padding: 1px 7px;
  border-radius: 6px;
}
.las-feature-hint { margin-top: 3px; font-size: 11px; }
.las-feature-note { margin-top: 2px; }

.las-runtime-box {
  padding: 9px 12px;
  border-radius: 10px;
  background: var(--app-surface-soft);
  border: 1px solid var(--app-border-soft);
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.las-runtime-box.is-gpu,
.las-runtime-box.is-ready {
  background: color-mix(in srgb, #07b75b 7%, var(--app-surface-soft));
  border-color: color-mix(in srgb, #07b75b 22%, var(--app-border-soft));
}
.las-runtime-box.is-warning {
  background: rgba(245, 158, 11, 0.08);
  border-color: rgba(245, 158, 11, 0.28);
}
.las-runtime-line {
  color: var(--app-text-primary) !important;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}
.las-runtime-time,
.las-runtime-idle {
  color: var(--app-text-secondary);
  font-size: 11px;
}
.las-proof-line {
  font-size: 11px;
  color: var(--app-text-secondary);
  font-variant-numeric: tabular-nums;
}

.las-action-strip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding-top: 10px;
  border-top: 1px solid var(--app-border-soft);
}
.las-action-strip-copy { min-width: 0; }
.las-action-strip-copy span { font-size: 12px; font-weight: 500; }
.las-action-strip-copy p { font-size: 11px; margin-top: 2px; }

.las-voice-strip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 14px;
  border-radius: 12px;
  background: var(--app-surface-soft);
  border: 1px solid var(--app-border-soft);
  font-size: 11px;
}
.las-voice-copy { display: flex; flex-wrap: wrap; align-items: center; gap: 4px; min-width: 0; }
.las-voice-sep { color: var(--app-text-muted); }
.las-voice-runtime { color: var(--app-text-primary); }
.las-link-btn {
  border: 0 !important;
  background: transparent !important;
  color: var(--app-accent, #078a45) !important;
  padding: 4px 6px !important;
  min-height: 26px !important;
  font-size: 11px;
  font-weight: 550;
}

.las-advanced {
  border-radius: 16px;
  overflow: hidden;
}
.las-advanced-summary {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 13px 16px;
  cursor: pointer;
  list-style: none;
}
.las-advanced-summary::-webkit-details-marker { display: none; }
.las-advanced-summary-copy { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.las-advanced-summary-copy strong { font-size: 13px; font-weight: 600; }
.las-advanced-summary-copy span { font-size: 11px; color: var(--app-text-secondary); }
.las-advanced-toggle {
  flex: none;
  font-size: 11px;
  font-weight: 550;
  color: var(--app-accent, #078a45);
  padding: 4px 10px;
  border-radius: 999px;
  border: 1px solid var(--app-border);
  background: var(--app-surface-bg);
}
.las-advanced-body {
  border-top: 1px solid var(--app-border-soft);
  padding: 14px 16px 16px;
  display: flex;
  flex-direction: column;
  gap: 20px;
}
.las-adv-group { display: flex; flex-direction: column; gap: 10px; }
.las-adv-head { display: flex; flex-direction: column; gap: 2px; }
.las-adv-head.las-row { flex-direction: row; align-items: center; }

.las-adv-feature,
.las-component {
  padding: 12px 0;
  border-top: 1px solid var(--app-border-soft);
}
.las-adv-feature:first-of-type,
.las-component:first-of-type { padding-top: 8px; }
.las-comp-title { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }

.las-devices {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.las-devices li {
  padding: 8px 10px;
  border-radius: 10px;
  background: var(--app-surface-soft);
  border: 1px solid var(--app-border-soft);
}
.las-devices.is-compact li {
  padding: 6px 10px;
  font-size: 11px;
}
.las-excluded {
  font-size: 11px;
  color: var(--app-text-secondary);
}
.las-excluded summary {
  cursor: pointer;
  padding: 4px 0;
}
.las-excluded .las-devices { margin-top: 6px; }

.las-actions { display: flex; gap: 8px; flex-wrap: wrap; }
.acceleration-settings :is(button, select, input) {
  font: inherit;
  color: inherit;
  border: 1px solid var(--app-border);
  border-radius: 8px;
  background: var(--app-surface-bg);
  padding: 6px 10px;
  min-height: 32px;
}
.acceleration-settings button { cursor: pointer; white-space: nowrap; flex: none; }
.acceleration-settings button:hover { background: var(--app-surface-soft); }
.acceleration-settings .las-btn-primary {
  background: var(--app-accent, #079b57);
  border-color: var(--app-accent, #079b57);
  color: #fff;
  font-weight: 550;
}
.acceleration-settings .las-btn-primary:hover { filter: brightness(0.96); background: var(--app-accent, #079b57); }
.acceleration-settings :disabled { opacity: 0.5; cursor: not-allowed; }
.acceleration-settings :is(button, select, input, summary):focus-visible { outline: 2px solid var(--app-accent); outline-offset: 2px; }

.las-choice {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 200px;
  max-width: 60%;
  font-size: 11px;
}
.las-choice select { max-width: 100%; font-size: 12px; }

.las-validation {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-top: 10px;
  padding-top: 10px;
  border-top: 1px dashed var(--app-border-soft);
}
.las-validation p { font-size: 11px; margin-top: 2px; }

.las-job { margin-top: 6px; font-size: 12px; }
.las-download { margin-top: 8px; font-variant-numeric: tabular-nums; font-size: 11px; }
.las-download progress { width: 100%; height: 6px; margin-top: 6px; accent-color: var(--app-accent); }

.las-import { display: flex; align-items: flex-end; gap: 10px; margin-top: 10px; }
.las-import label { display: flex; flex-direction: column; gap: 5px; flex: 1; min-width: 0; font-size: 11px; }
.las-import input { min-width: 0; width: 100%; }

@media (max-width: 560px) {
  .las-heading,
  .las-row,
  .las-validation,
  .las-action-strip,
  .las-voice-strip {
    align-items: flex-start;
    flex-wrap: wrap;
  }
  .las-choice { width: 100%; max-width: none; }
  .las-import { flex-wrap: wrap; }
  .las-import label { flex-basis: 100%; }
}
</style>
