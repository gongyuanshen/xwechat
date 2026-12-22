<template>
  <div class="ncp-root rounded-[8px] border border-[var(--app-border)] bg-[var(--app-surface-soft)] p-3" data-testid="notification-contact-picker">
    <div class="mb-2.5 flex flex-wrap items-center justify-between gap-2">
      <div class="min-w-0 flex-1">
        <div class="text-[12px] font-medium text-[var(--app-text-primary)]">{{ title }}</div>
        <div class="mt-0.5 text-[11px] text-[var(--app-text-muted)]">{{ subtitle }}</div>
      </div>
      <div class="flex shrink-0 items-center gap-1.5">
        <button
          type="button"
          data-testid="ncp-refresh-btn"
          class="rounded-[6px] border border-[var(--app-border)] bg-[var(--app-surface-bg)] px-2 py-1 text-[11px] text-[var(--app-text-primary)] transition hover:bg-[var(--app-neutral-btn-hover)] disabled:cursor-not-allowed disabled:opacity-50"
          :disabled="disabled || sessionsLoading"
          @click="loadSessions"
        >
          {{ sessionsLoading ? '读取中...' : '刷新列表' }}
        </button>
      </div>
    </div>

    <div class="grid grid-cols-1 gap-3 md:grid-cols-2">
      <!-- 左栏：可选联系人与群聊 -->
      <div class="flex flex-col rounded-[8px] border border-[var(--app-border)] bg-[var(--app-surface-bg)] p-2.5" data-testid="ncp-available-column">
        <div class="mb-2 flex items-center justify-between gap-2">
          <span class="text-[11px] font-semibold text-[var(--app-text-secondary)]">可选联系人与群聊</span>
          <div class="inline-flex overflow-hidden rounded-[5px] border border-[var(--app-border)] text-[10px]" role="tablist" aria-label="筛选会话类型">
            <button
              v-for="tab in filterTabs"
              :key="tab.value"
              type="button"
              role="tab"
              :data-testid="`ncp-filter-${tab.value}`"
              :aria-selected="kindFilter === tab.value"
              class="px-2 py-0.5 transition"
              :class="kindFilter === tab.value
                ? 'bg-[var(--app-surface-muted)] font-medium text-[var(--app-accent)]'
                : 'text-[var(--app-text-muted)] hover:bg-[var(--app-neutral-btn-hover)]'"
              @click="kindFilter = tab.value"
            >
              {{ tab.label }}
            </button>
          </div>
        </div>

        <input
          v-model="searchQuery"
          :class="{ 'privacy-blur': privacyMode }"
          type="text"
          data-testid="ncp-search-input"
          placeholder="搜索备注、昵称或 wxid / 群聊 ID..."
          class="w-full rounded-[6px] border border-[var(--app-border)] bg-[var(--app-surface-bg)] px-2.5 py-1.5 text-[11px] text-[var(--app-text-primary)] outline-none transition focus:border-[#07b75b] focus:ring-1 focus:ring-[#07b75b]/30"
          :disabled="disabled"
        />

        <div class="mt-2 h-[200px] overflow-y-auto scrollbar-custom">
          <div v-if="sessionsLoading" class="py-8 text-center text-[11px] text-[var(--app-text-muted)]">
            正在读取联系人与群聊列表...
          </div>
          <div v-else-if="sessionsError" class="space-y-2 py-2" data-testid="ncp-load-error">
            <ErrorNotice :message="sessionsError" compact manual class="text-[11px] text-red-600" />
            <button
              type="button"
              data-testid="ncp-retry-btn"
              class="rounded-[5px] border border-[var(--app-border)] bg-[var(--app-surface-bg)] px-2.5 py-1 text-[11px] text-[var(--app-text-primary)] hover:bg-[var(--app-neutral-btn-hover)]"
              @click="loadSessions"
            >
              重试读取
            </button>
          </div>
          <div v-else-if="filteredAvailableSessions.length === 0" class="py-8 text-center text-[11px] text-[var(--app-text-muted)]">
            没有匹配的联系人或群聊
          </div>
          <div v-else class="space-y-1">
            <button
              v-for="item in filteredAvailableSessions"
              :key="item.username"
              type="button"
              data-testid="ncp-available-item"
              :data-username="item.username"
              class="flex w-full items-center justify-between gap-2 rounded-[6px] px-2 py-1.5 text-left text-[11px] transition hover:bg-[var(--app-surface-soft)] disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="disabled"
              @click="addUsername(item.username)"
            >
              <span class="min-w-0 flex-1" :class="{ 'privacy-blur': privacyMode }">
                <span class="flex items-center gap-1.5">
                  <span class="truncate font-medium text-[var(--app-text-primary)]">{{ item.displayName }}</span>
                  <span
                    class="shrink-0 rounded px-1 py-0.2 text-[9px]"
                    :class="item.isGroup
                      ? 'bg-[#e7f3ff] text-[#1765ad]'
                      : 'bg-[var(--app-surface-muted)] text-[var(--app-text-muted)]'"
                  >{{ item.isGroup ? '群聊' : '好友' }}</span>
                </span>
                <span class="block truncate text-[10px] text-[var(--app-text-muted)]">{{ item.username }}</span>
              </span>
              <span class="shrink-0 rounded-[4px] border border-[var(--app-border)] px-1.5 py-0.5 text-[10px] text-[var(--app-accent)]">
                {{ mode === 'keywords' ? '选择' : '添加' }}
              </span>
            </button>
          </div>
        </div>

        <div v-if="mode !== 'keywords'" class="mt-2 flex items-center gap-1.5 border-t border-[var(--app-border-soft)] pt-2">
          <input
            v-model="manualInput"
            :class="{ 'privacy-blur': privacyMode }"
            type="text"
            data-testid="ncp-manual-input"
            placeholder="手动输入 wxid 或 @chatroom"
            class="min-w-0 flex-1 rounded-[5px] border border-[var(--app-border)] bg-[var(--app-surface-bg)] px-2 py-1 text-[11px] text-[var(--app-text-primary)] outline-none focus:border-[#07b75b]"
            :disabled="disabled"
            @keyup.enter="onAddManual"
          />
          <button
            type="button"
            data-testid="ncp-manual-add-btn"
            class="shrink-0 rounded-[5px] border border-[var(--app-border)] bg-[var(--app-surface-bg)] px-2 py-1 text-[11px] text-[var(--app-text-primary)] hover:bg-[var(--app-neutral-btn-hover)] disabled:cursor-not-allowed disabled:opacity-50"
            :disabled="disabled"
            @click="onAddManual"
          >
            添加
          </button>
        </div>
        <div v-if="manualError" class="mt-1 text-[10px] text-red-600" role="alert" data-testid="ncp-manual-error">
          {{ manualError }}
        </div>
      </div>

      <!-- 右栏：已选名单 -->
      <slot v-if="mode === 'keywords'" :sessions="sessionLookup" />
      <div v-else class="flex flex-col rounded-[8px] border border-[var(--app-border)] bg-[var(--app-surface-bg)] p-2.5" data-testid="ncp-selected-column">
        <div class="mb-2 flex items-center justify-between gap-2">
          <span class="text-[11px] font-semibold text-[var(--app-text-secondary)]">
            {{ selectedLabel }}（{{ selectedItems.length }}）
          </span>
          <button
            v-if="selectedItems.length > 0"
            type="button"
            data-testid="ncp-clear-btn"
            class="text-[11px] text-red-600 hover:underline disabled:cursor-not-allowed disabled:opacity-50"
            :disabled="disabled"
            @click="clearAll"
          >
            清空
          </button>
        </div>

        <div class="h-[240px] flex-1 overflow-y-auto scrollbar-custom">
          <div v-if="selectedItems.length === 0" class="py-10 text-center text-[11px] text-[var(--app-text-muted)]" data-testid="ncp-selected-empty">
            {{ emptySelectedText }}
          </div>
          <div v-else class="space-y-1">
            <div
              v-for="item in selectedItems"
              :key="item.username"
              data-testid="ncp-selected-item"
              :data-username="item.username"
              class="flex items-center justify-between gap-2 rounded-[6px] border border-[var(--app-border-soft)] bg-[var(--app-surface-soft)] px-2 py-1.5 text-[11px]"
            >
              <span class="min-w-0 flex-1" :class="{ 'privacy-blur': privacyMode }">
                <span class="flex items-center gap-1.5">
                  <span class="truncate font-medium text-[var(--app-text-primary)]">{{ item.displayName }}</span>
                  <span
                    class="shrink-0 rounded px-1 py-0.2 text-[9px]"
                    :class="item.isGroup
                      ? 'bg-[#e7f3ff] text-[#1765ad]'
                      : 'bg-[var(--app-surface-muted)] text-[var(--app-text-muted)]'"
                  >{{ item.isGroup ? '群聊' : '好友' }}</span>
                </span>
                <span v-if="item.displayName !== item.username" class="block truncate text-[10px] text-[var(--app-text-muted)]">{{ item.username }}</span>
              </span>
              <button
                type="button"
                data-testid="ncp-remove-item"
                class="shrink-0 rounded px-1.5 py-0.5 text-[11px] text-[var(--app-text-muted)] transition hover:bg-[var(--app-neutral-btn-hover)] hover:text-red-600 disabled:cursor-not-allowed disabled:opacity-50"
                :disabled="disabled"
                :aria-label="privacyMode ? '移除名单成员' : `移除 ${item.displayName}`"
                @click="removeUsername(item.username)"
              >
                移除
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = defineProps({
  account: { type: String, required: true },
  privacyMode: Boolean,
  modelValue: {
    type: Array,
    required: true,
  },
  mode: {
    type: String,
    required: true,
  },
  disabled: {
    type: Boolean,
    default: false,
  },
  api: {
    type: Object,
    default: null,
  },
})

const emit = defineEmits(['update:modelValue'])

const api = props.api || useApi()

const filterTabs = [
  { value: 'all', label: '全部' },
  { value: 'contact', label: '联系人' },
  { value: 'group', label: '群聊' },
]

const kindFilter = ref('all')
const searchQuery = ref('')
const manualInput = ref('')
const manualError = ref('')
const sessions = ref([])
const sessionsLoading = ref(false)
const sessionsError = ref('')
let request

const isWhitelist = computed(() => props.mode !== 'blacklist')
const title = computed(() => props.mode === 'keywords' ? '选择会话' : (isWhitelist.value ? '白名单（仅提醒以下联系人与群聊）' : '黑名单（屏蔽以下联系人与群聊通知）'))
const subtitle = computed(() => props.mode === 'keywords' ? '选择好友或群聊后设置关键词，按账号分别保存。' : (
  isWhitelist.value
    ? '从左侧添加需要弹出通知的好友或群聊；留空则不会触发任何通知。'
    : '从左侧添加需要静默屏蔽的好友或群聊，其余会话正常通知。'
))
const selectedLabel = computed(() => (isWhitelist.value ? '已加入白名单' : '已加入黑名单'))
const emptySelectedText = computed(() => (isWhitelist.value ? '尚未添加任何白名单对象' : '尚未添加任何屏蔽对象'))

const selectedSet = computed(() => new Set(props.modelValue))

const sessionLookup = computed(() => {
  const map = new Map()
  for (const item of sessions.value) {
    map.set(item.username, item)
  }
  return map
})

const selectedItems = computed(() => {
  return props.modelValue.map(username => sessionLookup.value.get(username) || {
    username, displayName: username, isGroup: username.endsWith('@chatroom'),
  })
})

const filteredAvailableSessions = computed(() => {
  const keyword = String(searchQuery.value || '').trim().toLowerCase()
  return sessions.value
    .filter((item) => !selectedSet.value.has(item.username))
    .filter((item) => {
      if (kindFilter.value === 'group') return item.isGroup
      if (kindFilter.value === 'contact') return !item.isGroup
      return true
    })
    .filter((item) => {
      if (!keyword) return true
      return `${item.displayName} ${item.username}`.toLowerCase().includes(keyword)
    })
})

async function loadSessions() {
  if (!process.client || typeof window === 'undefined') return
  if (typeof api?.listChatSessions !== 'function') {
    sessionsError.value = '当前环境缺少会话列表接口，无法加载联系人'
    sessions.value = []
    return
  }

  request?.abort()
  request = new AbortController()
  const { signal } = request
  sessionsLoading.value = true
  sessionsError.value = ''
  try {
    const resp = await api.listChatSessions({ account: props.account, limit: 300, signal })
    if (signal.aborted) return
    if (resp?.status !== 'success' || resp.account !== props.account || !Array.isArray(resp.sessions)) {
      throw new Error('会话列表响应无效，请检查当前账号后刷新')
    }
    sessions.value = resp.sessions.map(item => {
      if (typeof item?.username !== 'string' || !item.username.trim() || typeof item.name !== 'string' || typeof item.isGroup !== 'boolean') {
        throw new Error('会话列表响应无效：缺少联系人标识、名称或类型')
      }
      const username = item.username.trim()
      return { username, displayName: item.name.trim() || username, isGroup: item.isGroup }
    })
  } catch (err) {
    if (signal.aborted) return
    sessions.value = []
    sessionsError.value = err?.message || '读取联系人与群聊列表失败'
  } finally {
    if (!signal.aborted) sessionsLoading.value = false
  }
}

function addUsername(username) {
  if (props.disabled) return
  const normalized = String(username || '').trim()
  if (!normalized) return
  if (selectedSet.value.has(normalized)) return
  emit('update:modelValue', [...selectedSet.value, normalized])
}

function removeUsername(username) {
  if (props.disabled) return
  const normalized = String(username || '').trim()
  emit('update:modelValue', [...selectedSet.value].filter((item) => item !== normalized))
}

function clearAll() {
  if (props.disabled) return
  emit('update:modelValue', [])
}

function onAddManual() {
  manualError.value = ''
  const raw = String(manualInput.value || '').trim()
  if (!raw) {
    manualError.value = '请输入有效的联系人 wxid 或群聊 ID'
    return
  }
  if (/\s/.test(raw)) {
    manualError.value = '联系人或群聊 ID 不能包含空格'
    return
  }
  if (selectedSet.value.has(raw)) {
    manualError.value = '该对象已在列表中'
    return
  }
  addUsername(raw)
}

watch(selectedSet, (saved, previous) => {
  const id = manualInput.value.trim()
  if (saved.has(id) && !previous.has(id)) manualInput.value = ''
})

onMounted(loadSessions)
onBeforeUnmount(() => request?.abort())
</script>
