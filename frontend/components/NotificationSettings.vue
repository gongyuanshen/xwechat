<template>
  <section data-testid="notification-settings-section">
    <div class="mb-2.5 flex items-center justify-between gap-2">
      <div class="text-[12px] font-bold tracking-widest text-[var(--txt-3)]">新消息通知</div>
      <button
        v-if="isDesktopEnv"
        type="button"
        data-testid="notif-test-btn"
        class="rounded-full key-glass key-glass-btn px-2.5 py-1 text-[11px] text-[var(--txt-1)] transition disabled:cursor-not-allowed disabled:opacity-50"
        :disabled="loading || saving || testing || !settings"
        @click="onSendTestNotification"
      >
        {{ testing ? '发送中...' : '发送测试通知' }}
      </button>
    </div>

    <div
      v-if="!isDesktopEnv"
      data-testid="notif-browser-notice"
      class="rounded-[18px] border border-amber-200 bg-amber-50 px-3.5 py-3 text-[12px] leading-relaxed text-amber-900"
    >
      新消息桌面弹窗通知与免打扰设置仅在桌面客户端中可用；当前为浏览器环境，无法调用系统通知与轻量浮窗。
    </div>

    <div
      v-else-if="loadError"
      data-testid="notif-load-error"
      class="rounded-[18px] border border-red-200 bg-red-50/70 px-3.5 py-3"
    >
      <ErrorNotice :message="loadError" compact manual class="text-[11px] text-red-700" />
      <button
        type="button"
        data-testid="notif-retry-load-btn"
        class="mt-2 rounded-full border border-red-300 bg-[var(--bento-bg)] px-2.5 py-1 text-[11px] font-medium text-red-700 hover:bg-red-50"
        @click="loadSettings"
      >
        重试读取通知设置
      </button>
    </div>

    <div
      v-else-if="loading && !settings"
      class="rounded-[18px] bento-card border px-3.5 py-6 text-center text-[12px] text-[var(--txt-3)]"
    >
      正在读取新消息通知设置...
    </div>

    <div
      v-else-if="settings"
      class="divide-y divide-[color-mix(in_srgb,var(--txt-1)_8%,transparent)] overflow-hidden rounded-[18px] bento-card border"
    >
      <!-- 主开关 -->
      <div class="px-3.5 py-3">
        <div class="flex items-center justify-between gap-3">
          <div class="min-w-0 flex-1">
            <div class="text-[13px] font-medium text-[var(--txt-1)]">启用新消息桌面通知</div>
            <div class="mt-0.5 text-[11px] text-[var(--txt-3)]">收到新的微信消息时提醒，点击通知可直接跳转对应会话（不包含历史同步消息）</div>
          </div>
          <button
            type="button"
            role="switch"
            data-testid="notif-enabled-switch"
            :aria-checked="settings.enabled"
            class="notif-switch shrink-0"
            :class="switchClass(settings.enabled, saving)"
            :disabled="saving"
            @click="patchSettings({ enabled: !settings.enabled })"
          >
            <span class="notif-switch-thumb" :class="settings.enabled ? 'translate-x-[20px]' : 'translate-x-0'" />
          </button>
        </div>
        <div v-if="settings.muted" class="mt-2 flex items-center justify-between gap-2 rounded-[12px] border border-amber-200 bg-amber-50 px-2.5 py-1.5 text-[11px] text-amber-900" data-testid="notif-muted-banner">
          <span>当前已通过系统托盘临时静音通知。</span>
          <button
            type="button"
            data-testid="notif-unmute-btn"
            class="shrink-0 font-medium underline"
            :disabled="saving"
            @click="patchSettings({ muted: false })"
          >
            取消静音
          </button>
        </div>
      </div>

      <!-- 过滤模式 + 双栏选择器 -->
      <div class="px-3.5 py-3 space-y-3">
        <div class="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
          <div class="min-w-0 flex-1">
            <div class="text-[13px] font-medium text-[var(--txt-1)]">通知范围模式</div>
            <div v-if="account" class="mt-0.5 break-all text-[11px] text-[var(--txt-3)]">
              仅对当前账号 <span :class="{ 'privacy-blur': privacy.privacyMode }">{{ account }}</span> 生效。切换账号后可分别设置名单。
            </div>
            <div v-else class="mt-0.5 text-[11px] text-[var(--txt-3)]">请先在聊天页选择账号，再设置通知范围。</div>
          </div>
          <div class="flex shrink-0 frosted-track gap-0.5 rounded-full border p-0.5" role="radiogroup" aria-label="通知范围模式">
            <button
              v-for="opt in modeOptions"
              :key="opt.value"
              type="button"
              role="radio"
              :data-testid="`notif-mode-${opt.value}`"
              :aria-checked="settings.mode === opt.value"
              class="rounded-full px-2.5 py-1 text-[12px] transition disabled:cursor-not-allowed disabled:opacity-50"
              :class="settings.mode === opt.value
                ? 'key-glass key-glass-accent font-medium text-[var(--accent)]'
                : 'text-[var(--txt-2)] hover:bg-[color-mix(in_srgb,var(--accent)_7%,transparent)]'"
              :disabled="saving || !settings.enabled || !account"
              @click="patchSettings({ mode: opt.value })"
            >
              {{ opt.label }}
            </button>
          </div>
        </div>

        <div v-if="account && settings.usesLegacyFilter" class="rounded-[12px] frosted-track p-2.5 text-[12px] text-[var(--txt-2)]">
          旧版规则仍生效，名单内容已隐藏。导入会复制旧黑白名单；直接选择上方模式会为当前账号另设规则，从空名单开始。
          <button type="button" data-testid="notif-import-legacy" class="font-medium text-[var(--accent)] underline"
            :disabled="saving" @click="patchSettings({ importLegacyFilter: true })">导入到当前账号</button>
        </div>
        <NotificationContactPicker
          v-else-if="account && settings.mode !== 'all'"
          :key="account + ':' + settings.mode"
          :account="account"
          :privacy-mode="privacy.privacyMode"
          :mode="settings.mode"
          :model-value="settings.mode === 'whitelist' ? settings.whitelist : settings.blacklist"
          :disabled="saving || !settings.enabled"
          :api="api"
          @update:model-value="onUpdateContactList"
        />
      </div>

      <NotificationKeywords
        v-if="account && !settings.usesLegacyFilter && !privacy.privacyMode" :key="account"
        :account="account" :api="api" :rules="settings.keywordRules"
        :disabled="saving" @change="patchSettings({ keywordRules: $event })"
      />

      <!-- 群聊仅 @我 -->
      <div class="px-3.5 py-3">
        <div class="flex items-center justify-between gap-3">
          <div class="min-w-0 flex-1">
            <div class="text-[13px] font-medium text-[var(--txt-1)]">群聊仅被 @我 时提醒</div>
            <div class="mt-0.5 text-[11px] text-[var(--txt-3)]">开启后，未设关键词的群聊仅在 @您本人时提醒</div>
          </div>
          <button
            type="button"
            role="switch"
            data-testid="notif-group-at-me-switch"
            :aria-checked="settings.groupOnlyAtMe"
            class="notif-switch shrink-0"
            :class="switchClass(settings.groupOnlyAtMe, saving || !settings.enabled)"
            :disabled="saving || !settings.enabled"
            @click="patchSettings({ groupOnlyAtMe: !settings.groupOnlyAtMe })"
          >
            <span class="notif-switch-thumb" :class="settings.groupOnlyAtMe ? 'translate-x-[20px]' : 'translate-x-0'" />
          </button>
        </div>
      </div>

      <!-- 分规则本地提醒音效 -->
      <div class="px-3.5 py-3 space-y-2.5" data-testid="notif-sounds-section">
        <div>
          <div class="text-[13px] font-medium text-[var(--txt-1)]">提醒音效</div>
          <div class="mt-0.5 text-[11px] text-[var(--txt-3)]">
            为不同优先级事件选择内置或本地 .wav / .ogg 提示音并支持本机试听；静音、免打扰时段或应用锁定时强制静默。
          </div>
        </div>

        <div class="space-y-2">
          <div
            v-for="rule in soundRuleOptions"
            :key="rule.key"
            :data-testid="`notif-sound-row-${rule.key}`"
            class="rounded-[15px] bento-card border px-3 py-2.5 space-y-2"
          >
            <div class="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
              <div class="min-w-0 flex-1">
                <div class="text-[12px] font-medium text-[var(--txt-1)]">{{ rule.label }}</div>
                <div class="mt-0.5 text-[11px] text-[var(--txt-3)]">{{ rule.description }}</div>
              </div>
              <div class="flex flex-wrap items-center gap-1.5 shrink-0">
                <select
                  :data-testid="`notif-sound-select-${rule.key}`"
                  :aria-label="`${rule.label}提示音`"
                  class="rounded-full frosted-track border px-2 py-1 text-[12px] text-[var(--txt-1)] outline-none focus:border-[var(--accent)] disabled:cursor-not-allowed disabled:opacity-50"
                  :value="ruleSound(rule.key).preset"
                  :disabled="saving || pickingSoundRule !== '' || previewingRule !== ''"
                  @change="onSoundPresetChange(rule.key, $event)"
                >
                  <option v-for="opt in soundPresetOptions" :key="opt.value" :value="opt.value">
                    {{ opt.label }}
                  </option>
                </select>
                <button
                  type="button"
                  :data-testid="`notif-sound-choose-${rule.key}`"
                  class="rounded-full key-glass key-glass-btn px-2 py-1 text-[11px] text-[var(--txt-1)] transition disabled:cursor-not-allowed disabled:opacity-50"
                  :disabled="saving || pickingSoundRule !== '' || previewingRule !== ''"
                  @click="onChooseSoundFile(rule.key)"
                >
                  {{ pickingSoundRule === rule.key ? '选择中...' : (ruleSound(rule.key).preset === 'custom' ? '更换文件' : '选择文件') }}
                </button>
                <button
                  type="button"
                  :data-testid="`notif-sound-preview-${rule.key}`"
                  class="rounded-full key-glass key-glass-btn px-2.5 py-1 text-[11px] font-medium text-[var(--txt-1)] transition disabled:cursor-not-allowed disabled:opacity-50"
                  :disabled="saving || pickingSoundRule !== '' || previewingRule !== ''"
                  @click="onPreviewSound(rule.key)"
                >
                  {{ previewingRule === rule.key ? '试听中...' : '试听' }}
                </button>
              </div>
            </div>

            <div
              v-if="ruleSound(rule.key).preset === 'custom' && ruleSound(rule.key).filePath"
              :data-testid="`notif-sound-file-${rule.key}`"
              :title="privacy.privacyMode ? '' : ruleSound(rule.key).filePath"
              class="truncate text-[11px] text-[var(--txt-2)]"
            >
              本地音频：{{ basenameOf(ruleSound(rule.key).filePath) }}
              <span class="text-[var(--txt-3)]" :class="{ 'privacy-blur': privacy.privacyMode }">（{{ ruleSound(rule.key).filePath }}）</span>
            </div>

            <div
              v-if="soundWarningFor(rule.key)"
              :data-testid="`notif-sound-warning-${rule.key}`"
              role="alert"
              class="flex flex-wrap items-center justify-between gap-2 rounded-[12px] border border-amber-300 bg-amber-50 px-2.5 py-1.5 text-[11px] text-amber-900"
            >
              <span class="min-w-0 flex-1 break-all">{{ soundWarningFor(rule.key) }}</span>
              <div class="flex items-center gap-2 shrink-0">
                <button
                  type="button"
                  class="font-medium underline"
                  :disabled="saving || pickingSoundRule !== ''"
                  @click="onChooseSoundFile(rule.key)"
                >
                  重新选择
                </button>
                <button
                  type="button"
                  :data-testid="`notif-sound-reset-${rule.key}`"
                  class="font-medium underline"
                  :disabled="saving || pickingSoundRule !== ''"
                  @click="onResetRuleSound(rule.key)"
                >
                  切回系统默认
                </button>
              </div>
            </div>

            <div
              v-if="soundFeedbackByRule[rule.key]"
              :data-testid="`notif-sound-feedback-${rule.key}`"
              role="status"
              class="text-[11px]"
              :class="soundFeedbackByRule[rule.key].silenced ? 'text-amber-700' : 'text-[var(--accent)]'"
            >
              {{ soundFeedbackByRule[rule.key].message }}
            </div>
          </div>
        </div>
      </div>

      <!-- 免打扰时段 -->
      <div class="px-3.5 py-3 space-y-2.5">
        <div class="flex items-center justify-between gap-3">
          <div class="min-w-0 flex-1">
            <div class="text-[13px] font-medium text-[var(--txt-1)]">免打扰时段</div>
            <div class="mt-0.5 text-[11px] text-[var(--txt-3)]">在指定时段内暂停弹出新消息提醒（支持跨午夜，如 23:00 至 08:00）</div>
          </div>
          <button
            type="button"
            role="switch"
            data-testid="notif-quiet-hours-switch"
            :aria-checked="settings.quietHoursEnabled"
            class="notif-switch shrink-0"
            :class="switchClass(settings.quietHoursEnabled, saving || !settings.enabled)"
            :disabled="saving || !settings.enabled"
            @click="patchSettings({ quietHoursEnabled: !settings.quietHoursEnabled })"
          >
            <span class="notif-switch-thumb" :class="settings.quietHoursEnabled ? 'translate-x-[20px]' : 'translate-x-0'" />
          </button>
        </div>

        <div v-if="settings.quietHoursEnabled" class="flex flex-wrap items-center gap-2 text-[12px]" data-testid="notif-quiet-hours-inputs">
          <label class="flex items-center gap-1.5 text-[var(--txt-2)]">
            <span>开始</span>
            <input
              v-model="quietStartDraft"
              type="time"
              data-testid="notif-quiet-start"
              class="rounded-full frosted-track border px-2 py-1 text-[12px] tabular-nums text-[var(--txt-1)] outline-none focus:border-[var(--accent)]"
              :disabled="saving || !settings.enabled"
            />
          </label>
          <span class="text-[var(--txt-3)]">至</span>
          <label class="flex items-center gap-1.5 text-[var(--txt-2)]">
            <span>结束</span>
            <input
              v-model="quietEndDraft"
              type="time"
              data-testid="notif-quiet-end"
              class="rounded-full frosted-track border px-2 py-1 text-[12px] tabular-nums text-[var(--txt-1)] outline-none focus:border-[var(--accent)]"
              :disabled="saving || !settings.enabled"
            />
          </label>
          <button
            type="button"
            data-testid="notif-quiet-apply-btn"
            class="rounded-full key-glass key-glass-btn px-2.5 py-1 text-[11px] text-[var(--txt-1)] disabled:cursor-not-allowed disabled:opacity-50"
            :disabled="saving || !settings.enabled"
            @click="applyQuietHours"
          >
            应用时段
          </button>
        </div>
        <div v-if="quietHoursError" class="text-[11px] text-red-600" role="alert" data-testid="notif-quiet-error">
          {{ quietHoursError }}
        </div>
      </div>

      <!-- 弹窗样式与 5 方位 -->
      <div class="px-3.5 py-3 space-y-2.5">
        <div class="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
          <div class="min-w-0 flex-1">
            <div class="text-[13px] font-medium text-[var(--txt-1)]">提醒呈现方式</div>
            <div class="mt-0.5 text-[11px] text-[var(--txt-3)]">Windows 系统通知只显示提醒；要看发送者和正文，请开启轻量浮窗。</div>
          </div>
          <select
            data-testid="notif-style-select"
            class="shrink-0 rounded-full frosted-track border px-2.5 py-1 text-[12px] text-[var(--txt-1)] outline-none focus:border-[var(--accent)]"
            :value="settings.style"
            :disabled="saving || !settings.enabled"
            @change="patchSettings({ style: $event.target.value })"
          >
            <option value="native">Windows 原生通知</option>
            <option value="popup">轻量浮窗</option>
            <option value="both">原生通知 + 轻量浮窗</option>
          </select>
        </div>

        <div class="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
          <div class="min-w-0 flex-1">
            <div class="text-[13px] font-medium text-[var(--txt-1)]">浮窗弹出位置</div>
            <div class="mt-0.5 text-[11px] text-[var(--txt-3)]">轻量浮窗在主屏工作区的显示方位（支持 5 个方位）</div>
          </div>
          <select
            data-testid="notif-position-select"
            class="shrink-0 rounded-full frosted-track border px-2.5 py-1 text-[12px] text-[var(--txt-1)] outline-none focus:border-[var(--accent)]"
            :value="settings.popupPosition"
            :disabled="saving || !settings.enabled"
            @change="patchSettings({ popupPosition: $event.target.value })"
          >
            <option v-for="pos in popupPositionOptions" :key="pos.value" :value="pos.value">
              {{ pos.label }}
            </option>
          </select>
        </div>
      </div>

      <!-- 模糊模式隐藏正文 -->
      <div class="px-3.5 py-3">
        <div class="flex items-center justify-between gap-3">
          <div class="min-w-0 flex-1">
            <div class="text-[13px] font-medium text-[var(--txt-1)]">模糊模式下隐藏预览</div>
            <div class="mt-0.5 text-[11px] text-[var(--txt-3)]">开启时，模糊模式下的轻量浮窗只显示“有新消息”。应用锁定时也不会显示预览。</div>
          </div>
          <button
            type="button"
            role="switch"
            data-testid="notif-hide-blur-switch"
            :aria-checked="settings.hideBodyInBlurMode"
            class="notif-switch shrink-0"
            :class="switchClass(settings.hideBodyInBlurMode, saving || !settings.enabled)"
            :disabled="saving || !settings.enabled"
            @click="patchSettings({ hideBodyInBlurMode: !settings.hideBodyInBlurMode })"
          >
            <span class="notif-switch-thumb" :class="settings.hideBodyInBlurMode ? 'translate-x-[20px]' : 'translate-x-0'" />
          </button>
        </div>
      </div>

      <div v-if="actionNotice || actionError" class="px-3.5 py-2.5">
        <div v-if="actionNotice" class="text-[11px] text-[var(--accent)]" role="status" data-testid="notif-notice">{{ actionNotice }}</div>
        <ErrorNotice v-if="actionError" :message="actionError" compact manual class="text-[11px] text-red-600" data-testid="notif-action-error" />
      </div>
    </div>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useChatAccountsStore } from '~/stores/chatAccounts'
import { usePrivacyStore } from '~/stores/privacy'
import { activeNotificationAccount } from '~/utils/chatNavigation'
import { validateTimeHHMM } from '~/utils/hotkeyRecorder'
import NotificationKeywords from '~/components/NotificationKeywords.vue'
import NotificationContactPicker from '~/components/NotificationContactPicker.vue'

const props = defineProps({
  isDesktopEnv: {
    type: Boolean,
    default: false,
  },
  api: {
    type: Object,
    default: null,
  },
})

const modeOptions = [
  { value: 'all', label: '全部通知' },
  { value: 'whitelist', label: '仅白名单' },
  { value: 'blacklist', label: '黑名单屏蔽' },
]

const popupPositionOptions = [
  { value: 'bottom-right', label: '右下角' },
  { value: 'bottom-left', label: '左下角' },
  { value: 'top-right', label: '右上角' },
  { value: 'top-left', label: '左上角' },
  { value: 'top-center', label: '顶部居中' },
]

const soundRuleOptions = [
  { key: 'groupMention', label: '普通群提及', description: '群聊中有人 @ 我时播放' },
  { key: 'keywordMatch', label: '会话关键词命中', description: '命中高优先级会话关键词时播放' },
  { key: 'pendingApproval', label: '待审批自动回复', description: '自动回复生成草稿等待审批时播放' },
]

const soundPresetOptions = [
  { value: 'system', label: '系统默认' },
  { value: 'chime', label: '清脆和弦（内置）' },
  { value: 'ping', label: '明亮短音（内置）' },
  { value: 'urgent', label: '醒目提醒（内置）' },
  { value: 'custom', label: '自定义音频（.wav / .ogg）' },
]

const VALID_SOUND_PRESETS = new Set(soundPresetOptions.map(opt => opt.value))

const accounts = useChatAccountsStore()
const account = computed(() => activeNotificationAccount(accounts))
const privacy = usePrivacyStore()
const settings = ref(null)
const loading = ref(false)
const saving = ref(false)
const testing = ref(false)
const pickingSoundRule = ref('')
const previewingRule = ref('')
const loadError = ref('')
const actionError = ref('')
const actionNotice = ref('')
const quietStartDraft = ref('23:00')
const quietEndDraft = ref('08:00')
const quietHoursError = ref('')
const runtimeSoundWarnings = ref({})
const soundFeedbackByRule = ref({})
let removeSettingsListener = null
let removeSoundWarningListener = null
let scope = 0

function basenameOf(filePath) {
  const normalized = String(filePath || '').trim()
  if (!normalized) return ''
  const parts = normalized.split(/[\\/]/)
  return parts[parts.length - 1] || normalized
}

function presetLabel(preset) {
  return soundPresetOptions.find(opt => opt.value === preset)?.label || preset
}

function ruleLabel(ruleKey) {
  return soundRuleOptions.find(opt => opt.key === ruleKey)?.label || ruleKey
}

function ruleSound(ruleKey) {
  return settings.value?.sounds?.[ruleKey] || { preset: 'system', filePath: '' }
}

function soundWarningFor(ruleKey) {
  const runtimeWarning = runtimeSoundWarnings.value?.[ruleKey]
  if (runtimeWarning) return runtimeWarning
  const status = settings.value?.soundStatuses?.[ruleKey]
  if (status && status.status !== 'ok' && status.warning) return status.warning
  return ''
}

function isValidSoundsObject(rawSounds) {
  if (!rawSounds || typeof rawSounds !== 'object' || Array.isArray(rawSounds)) return false
  for (const rule of soundRuleOptions) {
    const entry = rawSounds[rule.key]
    if (!entry || typeof entry !== 'object' || Array.isArray(entry)) return false
    if (typeof entry.preset !== 'string' || !VALID_SOUND_PRESETS.has(entry.preset)) return false
    if (typeof entry.filePath !== 'string') return false
    if (entry.preset === 'custom') {
      const fp = entry.filePath.trim()
      if (!fp || !/\.(wav|ogg)$/i.test(fp)) return false
    } else if (entry.filePath !== '') {
      return false
    }
  }
  return true
}

function isValidSoundStatuses(rawStatuses) {
  if (rawStatuses === undefined) return true
  if (!rawStatuses || typeof rawStatuses !== 'object' || Array.isArray(rawStatuses)) return false
  for (const rule of soundRuleOptions) {
    const entry = rawStatuses[rule.key]
    if (entry === undefined) continue
    if (!entry || typeof entry !== 'object' || Array.isArray(entry)) return false
    if (typeof entry.status !== 'string' || typeof entry.warning !== 'string') return false
  }
  return true
}

const switchClass = (enabled, disabled = false) => {
  if (disabled) return enabled ? 'bg-[var(--accent)] opacity-50 cursor-not-allowed' : 'bg-[var(--track-bg)] opacity-50 cursor-not-allowed'
  return enabled ? 'bg-[var(--accent)] hover:brightness-95' : 'bg-[var(--track-bg)] hover:brightness-95'
}

function applySettings(raw) {
  if (raw?.account !== account.value) throw new Error('通知设置与当前账号不一致')
  const flags = ['enabled', 'muted', 'usesLegacyFilter', 'groupOnlyAtMe', 'quietHoursEnabled', 'hideBodyInBlurMode']
  if (flags.some(key => typeof raw[key] !== 'boolean') || !Array.isArray(raw.keywordRules) ||
      !modeOptions.some(opt => opt.value === raw.mode) ||
      !['whitelist', 'blacklist'].every(key => Array.isArray(raw[key]) &&
        raw[key].every(id => typeof id === 'string' && id.trim()) && (!raw.usesLegacyFilter || !raw[key].length)) ||
      !validateTimeHHMM(raw.quietHoursStart) || !validateTimeHHMM(raw.quietHoursEnd) || raw.quietHoursStart === raw.quietHoursEnd ||
      !['native', 'popup', 'both'].includes(raw.style) || !popupPositionOptions.some(opt => opt.value === raw.popupPosition) ||
      !Number.isInteger(raw.popupDurationMs) || raw.popupDurationMs < 1500 || raw.popupDurationMs > 30000 ||
      !isValidSoundsObject(raw.sounds) || !isValidSoundStatuses(raw.soundStatuses)) {
    throw new Error('桌面端返回的新消息通知配置格式无效')
  }
  settings.value = raw
  quietStartDraft.value = raw.quietHoursStart
  quietEndDraft.value = raw.quietHoursEnd
  const nextWarnings = { ...runtimeSoundWarnings.value }
  for (const rule of soundRuleOptions) {
    if (raw.soundStatuses?.[rule.key]?.status === 'ok' || raw.sounds[rule.key].preset !== 'custom') {
      delete nextWarnings[rule.key]
    }
  }
  runtimeSoundWarnings.value = nextWarnings
}

async function loadSettings() {
  if (!props.isDesktopEnv || !process.client || typeof window === 'undefined') return
  const request = ++scope
  settings.value = null
  saving.value = testing.value = false
  pickingSoundRule.value = ''
  previewingRule.value = ''
  runtimeSoundWarnings.value = {}
  soundFeedbackByRule.value = {}
  actionError.value = actionNotice.value = quietHoursError.value = ''
  const bridge = window.wechatDesktop
  if (typeof bridge?.getNotificationSettings !== 'function') {
    settings.value = null
    loadError.value = '当前桌面端未提供新消息通知配置接口，请升级桌面客户端。'
    return
  }
  loading.value = true
  loadError.value = ''
  try {
    const raw = await bridge.getNotificationSettings(account.value)
    if (request === scope) applySettings(raw)
  } catch (err) {
    if (request !== scope) return
    settings.value = null
    loadError.value = err?.message || '读取新消息通知设置失败'
  } finally {
    if (request === scope) loading.value = false
  }
}

async function patchSettings(patch) {
  if (!settings.value || saving.value) return
  const request = scope
  const bridge = window.wechatDesktop
  if (typeof bridge?.setNotificationSettings !== 'function') {
    actionError.value = '当前桌面端未提供保存通知设置的接口'
    return
  }
  saving.value = true
  actionError.value = ''
  actionNotice.value = ''
  try {
    const updated = await bridge.setNotificationSettings(account.value, patch)
    if (request === scope) applySettings(updated)
  } catch (err) {
    if (request !== scope) return
    actionError.value = err?.message || '保存新消息通知设置失败'
  } finally {
    if (request === scope) saving.value = false
  }
}

function onUpdateContactList(nextList) {
  if (!settings.value) return
  if (settings.value.mode === 'whitelist') {
    void patchSettings({ whitelist: nextList })
  } else if (settings.value.mode === 'blacklist') {
    void patchSettings({ blacklist: nextList })
  }
}

function applyQuietHours() {
  quietHoursError.value = ''
  const start = String(quietStartDraft.value || '').trim()
  const end = String(quietEndDraft.value || '').trim()
  if (!validateTimeHHMM(start) || !validateTimeHHMM(end)) {
    quietHoursError.value = '免打扰时间格式无效，请使用 HH:MM（如 23:00）'
    return
  }
  if (start === end) {
    quietHoursError.value = '免打扰开始时间与结束时间不能相同'
    return
  }
  void patchSettings({ quietHoursStart: start, quietHoursEnd: end })
}

function clearRuleFeedback(ruleKey) {
  if (!soundFeedbackByRule.value[ruleKey]) return
  const next = { ...soundFeedbackByRule.value }
  delete next[ruleKey]
  soundFeedbackByRule.value = next
}

async function onSoundPresetChange(ruleKey, event) {
  if (!settings.value || saving.value) return
  const selectEl = event?.target
  const nextPreset = String(selectEl?.value || '')
  clearRuleFeedback(ruleKey)
  if (nextPreset === 'custom') {
    const saved = await onChooseSoundFile(ruleKey)
    if (!saved && selectEl) {
      selectEl.value = ruleSound(ruleKey).preset
    }
    return
  }
  await patchSettings({ sounds: { [ruleKey]: { preset: nextPreset, filePath: '' } } })
  if (selectEl) {
    selectEl.value = ruleSound(ruleKey).preset
  }
}

async function onChooseSoundFile(ruleKey) {
  if (!props.isDesktopEnv || !process.client || typeof window === 'undefined' || !settings.value || saving.value || pickingSoundRule.value) {
    return false
  }
  const bridge = window.wechatDesktop
  if (typeof bridge?.chooseNotificationSoundFile !== 'function') {
    actionError.value = '当前桌面端未提供选择提示音文件接口'
    return false
  }
  const request = scope
  pickingSoundRule.value = ruleKey
  actionError.value = ''
  actionNotice.value = ''
  clearRuleFeedback(ruleKey)
  try {
    const chosen = await bridge.chooseNotificationSoundFile()
    if (request !== scope) return false
    if (!chosen || chosen.canceled) return false
    if (typeof chosen.filePath !== 'string' || !chosen.filePath.trim()) {
      throw new Error('桌面端未返回有效的本地音频文件路径')
    }
    pickingSoundRule.value = ''
    await patchSettings({ sounds: { [ruleKey]: { preset: 'custom', filePath: chosen.filePath } } })
    if (request !== scope) return false
    return !actionError.value
  } catch (err) {
    if (request === scope) actionError.value = err?.message || '选择提示音文件失败'
    return false
  } finally {
    if (request === scope && pickingSoundRule.value === ruleKey) {
      pickingSoundRule.value = ''
    }
  }
}

async function onResetRuleSound(ruleKey) {
  clearRuleFeedback(ruleKey)
  await patchSettings({ sounds: { [ruleKey]: { preset: 'system', filePath: '' } } })
}

async function onPreviewSound(ruleKey) {
  if (!props.isDesktopEnv || !process.client || typeof window === 'undefined' || !settings.value || saving.value || previewingRule.value) {
    return
  }
  const bridge = window.wechatDesktop
  if (typeof bridge?.previewNotificationSound !== 'function') {
    actionError.value = '当前桌面端未提供提醒音效试听接口'
    return
  }
  const request = scope
  previewingRule.value = ruleKey
  actionError.value = ''
  actionNotice.value = ''
  clearRuleFeedback(ruleKey)
  try {
    const current = ruleSound(ruleKey)
    const result = await bridge.previewNotificationSound({
      account: account.value,
      rule: ruleKey,
      sound: { preset: current.preset, filePath: current.filePath },
    })
    if (request !== scope) return
    if (result?.fallbackUsed && result.warning) {
      runtimeSoundWarnings.value = { ...runtimeSoundWarnings.value, [ruleKey]: result.warning }
    } else if (result?.played && !result?.fallbackUsed) {
      const nextWarnings = { ...runtimeSoundWarnings.value }
      delete nextWarnings[ruleKey]
      runtimeSoundWarnings.value = nextWarnings
    }
    if (result?.silenced) {
      soundFeedbackByRule.value = {
        ...soundFeedbackByRule.value,
        [ruleKey]: {
          silenced: true,
          message: result.message || '当前处于静音或免打扰时段，未播放试听音效。',
        },
      }
      return
    }
    if (!result?.played) {
      throw new Error(result?.message || '未确认提醒音效试听结果')
    }
    const label = result.fallbackUsed
      ? '系统默认（回退）'
      : current.preset === 'custom'
        ? basenameOf(current.filePath)
        : presetLabel(current.preset)
    soundFeedbackByRule.value = {
      ...soundFeedbackByRule.value,
      [ruleKey]: {
        silenced: false,
        message: `已试听「${ruleLabel(ruleKey)}」提示音：${label}`,
      },
    }
  } catch (err) {
    if (request === scope) actionError.value = err?.message || '试听提醒音效失败'
  } finally {
    if (request === scope && previewingRule.value === ruleKey) {
      previewingRule.value = ''
    }
  }
}

async function onSendTestNotification() {
  if (!props.isDesktopEnv || !process.client || typeof window === 'undefined') return
  const bridge = window.wechatDesktop
  if (typeof bridge?.sendTestNotification !== 'function') {
    actionError.value = '当前桌面端未提供测试通知接口'
    return
  }
  testing.value = true
  const request = scope
  actionError.value = ''
  actionNotice.value = ''
  try {
    const { nativeAccepted, popupShown } = await bridge.sendTestNotification(account.value)
    if (request !== scope) return
    const confirmed = []
    if (nativeAccepted) confirmed.push('系统已接收原生测试通知')
    if (popupShown) confirmed.push('应用测试浮窗已打开')
    if (!confirmed.length) throw new Error('桌面端未返回测试通知回执')
    actionNotice.value = `${confirmed.join('，')}。请检查通知是否可见。`
  } catch (err) {
    if (request === scope) actionError.value = err?.message || '发送测试通知失败'
  } finally {
    if (request === scope) testing.value = false
  }
}

watch(account, loadSettings, { flush: 'sync' })
onMounted(() => {
  void loadSettings()
  if (props.isDesktopEnv && typeof window !== 'undefined' && typeof window.wechatDesktop?.onSettingsChanged === 'function') {
    removeSettingsListener = window.wechatDesktop.onSettingsChanged((payload) => {
      if (typeof payload?.notificationsMuted === 'boolean') {
        if (loading.value || saving.value) void loadSettings()
        else if (settings.value) settings.value.muted = payload.notificationsMuted
      }
    })
  }
  if (props.isDesktopEnv && typeof window !== 'undefined' && typeof window.wechatDesktop?.onNotificationSoundWarning === 'function') {
    removeSoundWarningListener = window.wechatDesktop.onNotificationSoundWarning((payload) => {
      if (payload && typeof payload.rule === 'string' && typeof payload.warning === 'string' && payload.warning.trim()) {
        runtimeSoundWarnings.value = {
          ...runtimeSoundWarnings.value,
          [payload.rule]: payload.warning.trim(),
        }
      }
    })
  }
})

onBeforeUnmount(() => {
  ++scope
  if (typeof removeSettingsListener === 'function') {
    removeSettingsListener()
    removeSettingsListener = null
  }
  if (typeof removeSoundWarningListener === 'function') {
    removeSoundWarningListener()
    removeSoundWarningListener = null
  }
})
</script>

<style scoped>
.notif-switch {
  width: 44px;
  height: 24px;
  border-radius: 999px;
  padding: 2px;
  box-shadow: inset 0 1px 3px rgba(14, 58, 46, 0.18);
  transition: background-color 0.16s ease, opacity 0.16s ease, filter 0.16s ease;
}

.notif-switch-thumb {
  display: block;
  height: 20px;
  width: 20px;
  border-radius: 999px;
  background: #fff;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.24);
  transition: transform 0.16s ease;
}
</style>
