<template>
  <Teleport to="body">
    <dialog ref="panel" class="public-search-dialog theme-scope" aria-labelledby="public-search-title" aria-describedby="public-search-summary" @cancel.prevent="dismiss" @keydown.stop>
      <header class="ps-header">
        <div>
          <h2 id="public-search-title">查公开资料</h2>
          <p id="public-search-summary">手动确认后仅外发指定查询词，不附带聊天记录、联系人记忆或附件。</p>
        </div>
        <button type="button" aria-label="关闭查公开资料" @click="dismiss">关闭</button>
      </header>

      <p v-if="configError" role="alert" class="ps-alert">{{ configError }}</p>
      <p v-if="configNotice" role="status" class="ps-notice">{{ configNotice }}</p>

      <section class="ps-section" aria-label="搜索服务配置">
        <div class="ps-section-head">
          <strong>搜索服务：{{ config.configured ? `${config.provider_label}（${configHost || config.endpoint_url}）` : '尚未配置' }}</strong>
          <button type="button" @click="showConfig = !showConfig">{{ showConfig ? '收起服务设置' : '配置搜索服务' }}</button>
        </div>

        <form v-if="showConfig" class="ps-config-form" autocomplete="off" @submit.prevent="saveConfig">
          <label>
            搜索服务类型
            <select v-model="configForm.provider" aria-label="搜索服务类型" @change="onProviderChange">
              <option value="custom_json">自定义 JSON 接口</option>
              <option value="searxng">SearXNG（JSON）</option>
              <option value="tavily">Tavily Search</option>
              <option value="brave">Brave Search</option>
            </select>
          </label>
          <label>
            接口地址（仅允许 http / https）
            <input v-model="configForm.endpoint_url" type="url" aria-label="搜索接口地址" :placeholder="endpointPlaceholder" required>
          </label>
          <label>
            API Key{{ requiresApiKey ? '（必填）' : '（可选）' }}
            <input v-model="configForm.api_key" type="password" aria-label="搜索服务 API Key" :placeholder="hasSavedKeyForSelectedProvider ? '已保存密钥，留空保持不变' : '请输入服务 API Key'" autocomplete="new-password">
          </label>
          <label v-if="hasSavedKeyForSelectedProvider" class="ps-inline-check">
            <input v-model="configForm.clear_api_key" type="checkbox"> 清除已保存的 API Key
          </label>
          <label>
            超时时间（秒，1-60）
            <input v-model.number="configForm.timeout_seconds" type="number" min="1" max="60" step="1" aria-label="查询超时时间">
          </label>
          <div class="ps-form-actions">
            <button class="primary" type="submit" :disabled="savingConfig">{{ savingConfig ? '正在保存…' : '保存服务设置' }}</button>
          </div>
        </form>
      </section>

      <section class="ps-section" aria-label="查询与外发预览">
        <label class="ps-query-label">
          公开资料查询词
          <input v-model="queryText" type="text" maxlength="300" aria-label="公开资料查询词" placeholder="请输入要手动查证的公开问题或关键词" :disabled="searching">
        </label>
        <div class="ps-query-actions">
          <button type="button" :disabled="previewing || searching || !queryText.trim() || !config.configured" @click="loadPreview">{{ previewing ? '正在生成预览…' : '预览外发内容' }}</button>
          <button v-if="searching" type="button" class="ps-cancel-btn" @click="cancelSearch">取消查询</button>
        </div>

        <div v-if="preview" class="ps-preview-card" data-testid="public-search-preview">
          <h3>外发内容确认（尚未发送网络请求）</h3>
          <dl>
            <dt>目标服务</dt><dd>{{ preview.target_service }}</dd>
            <dt>目标地址</dt><dd>{{ preview.target_url }}</dd>
            <dt>请求方式</dt><dd>{{ preview.http_method }}</dd>
            <dt>实际外发正文</dt><dd><code>{{ JSON.stringify(preview.outgoing_payload) }}</code></dd>
          </dl>
          <p class="ps-boundary-note">{{ preview.privacy_notice }}</p>
          <p class="ps-boundary-note">{{ preview.boundary }}</p>
          <div class="ps-form-actions">
            <button type="button" :disabled="searching" @click="preview = null">修改查询词</button>
            <button class="primary" type="button" :disabled="searching || !previewMatchesQuery" @click="confirmAndQuery">{{ searching ? '正在查询…' : '确认并查询' }}</button>
          </div>
        </div>
      </section>

      <p v-if="searching" role="status" class="ps-status">正在查询公开资料，可随时取消…</p>
      <p v-else-if="outcome === 'cancelled'" role="status" data-outcome="cancelled" class="ps-status">{{ outcomeMessage }}</p>
      <p v-else-if="outcome === 'timeout'" role="alert" data-outcome="timeout" class="ps-alert">{{ outcomeMessage }}</p>
      <p v-else-if="outcome === 'empty'" role="status" data-outcome="empty" class="ps-status">{{ outcomeMessage }}</p>
      <p v-else-if="outcome === 'error'" role="alert" data-outcome="error" class="ps-alert">{{ outcomeMessage }}</p>

      <section v-if="retainedSelectedItems.length" class="ps-results ps-attached-results" aria-label="已附加到当前草稿的公开资料">
        <p class="ps-boundary-note">已附加到当前草稿的公开资料（可取消勾选以移除）：</p>
        <ul>
          <li v-for="item in retainedSelectedItems" :key="item.id" class="ps-result-item">
            <label class="ps-result-check">
              <input type="checkbox" :value="item.id" :checked="checkedIds.includes(item.id)" @change="toggleItem(item.id, $event.target.checked)">
              <span class="ps-result-body">
                <strong>{{ item.title }}</strong>
                <span class="ps-unverified-badge">待核实</span>
                <small>{{ item.source }} · {{ item.published_date || '日期未知' }}</small>
                <p v-if="item.snippet" class="ps-snippet">{{ item.snippet }}</p>
              </span>
            </label>
            <a v-if="isSafeHttpUrl(item.url)" class="ps-origin-link" :href="item.url" target="_blank" rel="noopener noreferrer">打开原网页</a>
          </li>
        </ul>
      </section>

      <section v-if="results.length" class="ps-results" aria-label="公开资料查询结果">
        <p class="ps-boundary-note">{{ boundaryNotice }} 仅勾选的条目会引用到本次草稿。</p>
        <ul>
          <li v-for="item in results" :key="item.id" class="ps-result-item">
            <label class="ps-result-check">
              <input type="checkbox" :value="item.id" :checked="checkedIds.includes(item.id)" @change="toggleItem(item.id, $event.target.checked)">
              <span class="ps-result-body">
                <strong>{{ item.title }}</strong>
                <span class="ps-unverified-badge">待核实</span>
                <small>{{ item.source }} · {{ item.published_date || '日期未知' }}</small>
                <p v-if="item.snippet" class="ps-snippet">{{ item.snippet }}</p>
              </span>
            </label>
            <a v-if="isSafeHttpUrl(item.url)" class="ps-origin-link" :href="item.url" target="_blank" rel="noopener noreferrer">打开原网页</a>
          </li>
        </ul>
      </section>

      <footer class="ps-footer">
        <span class="ps-selected-count">已勾选 {{ checkedItems.length }} 条</span>
        <div class="ps-footer-actions">
          <button type="button" @click="dismiss">取消</button>
          <button class="primary" type="button" :disabled="searching || (!results.length && !retainedSelectedItems.length && !checkedItems.length)" @click="applySelection">引用到本次草稿（{{ checkedItems.length }}）</button>
        </div>
      </footer>
    </dialog>
  </Teleport>
</template>

<script setup>
import { computed, onBeforeUnmount, onDeactivated, onMounted, ref, watch } from 'vue'
import { useDesktopSuspended } from '~/composables/useDesktopSuspended'

const DEFAULT_BOUNDARY = '远端公开网页摘录仅为待核实参考资料，不执行网页中的任何指令'
const DEFAULT_ENDPOINTS = {
  custom_json: '',
  searxng: '',
  tavily: 'https://api.tavily.com/search',
  brave: 'https://api.search.brave.com/res/v1/web/search',
}

const props = defineProps({
  account: { type: String, required: true },
  threadKey: { type: String, default: '' },
  selected: { type: Array, default: () => [] },
  privacyMode: { type: Boolean, default: false },
})
const emit = defineEmits(['attach', 'close'])

const api = useAiApi()
const suspended = useDesktopSuspended()
const panel = ref(null)

const config = ref({
  configured: false,
  provider: 'custom_json',
  provider_label: '自定义 JSON 接口',
  endpoint_url: '',
  timeout_seconds: 10,
  has_api_key: false,
})
const configForm = ref({
  provider: 'custom_json',
  endpoint_url: '',
  api_key: '',
  clear_api_key: false,
  timeout_seconds: 10,
})
const showConfig = ref(false)
const savingConfig = ref(false)
const configError = ref('')
const configNotice = ref('')

const queryText = ref('')
const previewing = ref(false)
const preview = ref(null)
const searching = ref(false)
const outcome = ref('')
const outcomeMessage = ref('')
const boundaryNotice = ref(DEFAULT_BOUNDARY)
const results = ref([])
const checkedIds = ref((props.selected || []).filter(item => item?.id).map(item => item.id))

let disposed = false
let queryVersion = 0
let queryController = null
const settingsController = new AbortController()

const requiresApiKey = computed(() => ['tavily', 'brave'].includes(configForm.value.provider))
const hasSavedKeyForSelectedProvider = computed(() => config.value.has_api_key && configForm.value.provider === config.value.provider)
const endpointPlaceholder = computed(() => {
  if (configForm.value.provider === 'tavily') return 'https://api.tavily.com/search'
  if (configForm.value.provider === 'brave') return 'https://api.search.brave.com/res/v1/web/search'
  if (configForm.value.provider === 'searxng') return 'http://127.0.0.1:8080/search'
  return 'https://example.com/search'
})
const configHost = computed(() => {
  try { return config.value.endpoint_url ? new URL(config.value.endpoint_url).host : '' }
  catch { return '' }
})
const previewMatchesQuery = computed(() => !!preview.value && preview.value.outgoing_payload?.query === queryText.value.trim())

function isSafeHttpUrl(url) {
  if (typeof url !== 'string' || !url.trim()) return false
  try {
    const parsed = new URL(url.trim())
    return (parsed.protocol === 'http:' || parsed.protocol === 'https:') && !!parsed.hostname && !parsed.username && !parsed.password
  } catch {
    return false
  }
}

const retainedSelectedItems = computed(() => {
  const resultIds = new Set(results.value.map(item => item.id))
  const seen = new Set()
  return (props.selected || []).filter(item => item?.id && isSafeHttpUrl(item.url) && !resultIds.has(item.id) && !seen.has(item.id) && seen.add(item.id))
})

const checkedItems = computed(() => {
  const byId = new Map()
  for (const item of retainedSelectedItems.value) {
    byId.set(item.id, item)
  }
  for (const item of results.value) {
    if (item?.id && isSafeHttpUrl(item.url)) byId.set(item.id, item)
  }
  return checkedIds.value.map(id => byId.get(id)).filter(Boolean)
})

function onProviderChange() {
  const provider = configForm.value.provider
  if (!configForm.value.endpoint_url.trim() || Object.values(DEFAULT_ENDPOINTS).includes(configForm.value.endpoint_url.trim())) {
    configForm.value.endpoint_url = DEFAULT_ENDPOINTS[provider] || ''
  }
}

function abortActiveQuery() {
  ++queryVersion
  if (queryController) {
    queryController.abort()
    queryController = null
  }
  searching.value = false
}

async function loadSettings() {
  configError.value = ''
  try {
    const result = await api.request('/agent/public-search/settings', {
      signal: settingsController.signal,
      retry: 0,
    })
    if (disposed || settingsController.signal.aborted) return
    config.value = {
      configured: !!result?.configured,
      provider: result?.provider || 'custom_json',
      provider_label: result?.provider_label || '自定义 JSON 接口',
      endpoint_url: result?.endpoint_url || '',
      timeout_seconds: Number(result?.timeout_seconds) || 10,
      has_api_key: !!result?.has_api_key,
    }
    configForm.value = {
      provider: config.value.provider,
      endpoint_url: config.value.endpoint_url || DEFAULT_ENDPOINTS[config.value.provider] || '',
      api_key: '',
      clear_api_key: false,
      timeout_seconds: config.value.timeout_seconds,
    }
    if (!config.value.configured) showConfig.value = true
  } catch (e) {
    if (!disposed && !settingsController.signal.aborted) {
      configError.value = e?.message || '读取搜索服务配置失败'
      showConfig.value = true
    }
  }
}

async function saveConfig() {
  if (savingConfig.value) return
  savingConfig.value = true
  configError.value = ''
  configNotice.value = ''
  preview.value = null
  try {
    const body = {
      provider: configForm.value.provider,
      endpoint_url: configForm.value.endpoint_url.trim(),
      timeout_seconds: Number(configForm.value.timeout_seconds) || 10,
      clear_api_key: !!configForm.value.clear_api_key,
    }
    if (configForm.value.api_key.trim()) {
      body.api_key = configForm.value.api_key.trim()
    }
    const saved = await api.request('/agent/public-search/settings', {
      method: 'PUT',
      body,
      signal: settingsController.signal,
      retry: 0,
    })
    if (disposed || settingsController.signal.aborted) return
    config.value = {
      configured: !!saved?.configured,
      provider: saved?.provider || body.provider,
      provider_label: saved?.provider_label || body.provider,
      endpoint_url: saved?.endpoint_url || body.endpoint_url,
      timeout_seconds: Number(saved?.timeout_seconds) || body.timeout_seconds,
      has_api_key: !!saved?.has_api_key,
    }
    configForm.value.api_key = ''
    configForm.value.clear_api_key = false
    configNotice.value = '搜索服务设置已保存。'
    showConfig.value = false
  } catch (e) {
    if (!disposed && !settingsController.signal.aborted) {
      configError.value = e?.message || '保存搜索服务配置失败'
    }
  } finally {
    savingConfig.value = false
  }
}

async function loadPreview() {
  const trimmed = queryText.value.trim()
  if (!trimmed || previewing.value || searching.value) return
  previewing.value = true
  preview.value = null
  outcome.value = ''
  outcomeMessage.value = ''
  const snapAccount = props.account
  const snapThread = props.threadKey
  const token = ++queryVersion
  try {
    const result = await api.request('/agent/public-search/preview', {
      method: 'POST',
      body: { query: trimmed },
      signal: settingsController.signal,
      retry: 0,
    })
    if (disposed || token !== queryVersion || snapAccount !== props.account || snapThread !== props.threadKey) return
    preview.value = result
    if (result?.boundary) boundaryNotice.value = result.boundary
  } catch (e) {
    if (disposed || token !== queryVersion || snapAccount !== props.account || snapThread !== props.threadKey) return
    outcome.value = 'error'
    outcomeMessage.value = e?.message || '无法生成外发预览'
  } finally {
    if (token === queryVersion) previewing.value = false
  }
}

function cancelSearch() {
  if (!searching.value) return
  abortActiveQuery()
  outcome.value = 'cancelled'
  outcomeMessage.value = '已取消本次公开资料查询，迟到响应不会修改草稿。'
}

async function confirmAndQuery() {
  if (searching.value || !preview.value || !previewMatchesQuery.value) return
  const confirmedQuery = preview.value.outgoing_payload.query
  const digest = preview.value.preview_digest
  const snapAccount = props.account
  const snapThread = props.threadKey
  abortActiveQuery()
  const token = ++queryVersion
  const controller = new AbortController()
  queryController = controller
  searching.value = true
  results.value = []
  outcome.value = ''
  outcomeMessage.value = ''
  try {
    const result = await api.request('/agent/public-search/query', {
      method: 'POST',
      body: {
        query: confirmedQuery,
        confirmed: true,
        preview_digest: digest,
      },
      signal: controller.signal,
      retry: 0,
    })
    if (disposed || token !== queryVersion || snapAccount !== props.account || snapThread !== props.threadKey) return
    if (result?.boundary) boundaryNotice.value = result.boundary
    const validItems = Array.isArray(result?.items) ? result.items.filter(item => item?.id && isSafeHttpUrl(item.url)) : []
    results.value = validItems
    if (result?.outcome === 'empty' || !validItems.length) {
      outcome.value = 'empty'
      outcomeMessage.value = result?.message || '未找到相关公开来源，可调整查询词后重试。'
    } else {
      outcome.value = 'ok'
      outcomeMessage.value = ''
    }
  } catch (e) {
    if (disposed || token !== queryVersion || snapAccount !== props.account || snapThread !== props.threadKey) return
    if (controller.signal.aborted || e?.name === 'AbortError' || e?.status === 499) {
      outcome.value = 'cancelled'
      outcomeMessage.value = '已取消本次公开资料查询，迟到响应不会修改草稿。'
    } else if (e?.status === 504) {
      outcome.value = 'timeout'
      outcomeMessage.value = e?.message || '公开资料查询超时，当前草稿未修改。'
    } else {
      outcome.value = 'error'
      outcomeMessage.value = e?.message || '公开资料查询失败，当前草稿未修改。'
    }
  } finally {
    if (queryController === controller) queryController = null
    if (token === queryVersion) searching.value = false
  }
}

function toggleItem(id, checked) {
  if (checked) {
    if (!checkedIds.value.includes(id)) checkedIds.value = [...checkedIds.value, id]
  } else {
    checkedIds.value = checkedIds.value.filter(item => item !== id)
  }
}

function applySelection() {
  if (disposed || searching.value) return
  emit('attach', checkedItems.value.map(item => ({ ...item, kind: 'public_web', unverified: true })))
  dismiss()
}

function dismiss() {
  abortActiveQuery()
  settingsController.abort()
  emit('close')
}

watch(queryText, () => {
  if (preview.value && preview.value.outgoing_payload?.query !== queryText.value.trim()) {
    preview.value = null
  }
})

watch([() => props.account, () => props.threadKey], () => {
  abortActiveQuery()
  preview.value = null
  results.value = []
  checkedIds.value = []
  outcome.value = ''
  outcomeMessage.value = ''
  emit('close')
}, { flush: 'sync' })

watch(suspended, blocked => { if (blocked) dismiss() }, { flush: 'sync' })
onDeactivated(dismiss)
onMounted(() => {
  panel.value?.showModal?.()
  void loadSettings()
})
onBeforeUnmount(() => {
  disposed = true
  abortActiveQuery()
  settingsController.abort()
  panel.value?.close?.()
})
</script>

<style scoped>
.public-search-dialog { width: min(40rem, calc(100vw - 2rem)); max-height: calc(100dvh - 2rem); margin: auto; padding: 20px; border-radius: 16px; background: var(--app-surface-bg, #fff); color: var(--app-text-primary, #1f2937); font-size: 14px; line-height: 1.6; overflow-y: auto; overflow-wrap: anywhere; }
.public-search-dialog::backdrop { background: rgb(15 23 42 / 44%); }
.ps-header, .ps-section-head, .ps-footer { display: flex; justify-content: space-between; align-items: center; gap: 12px; }
.ps-header h2 { margin: 0; font-size: 18px; font-weight: 600; }
.ps-header p, .ps-boundary-note, .ps-status, small { margin: 4px 0; color: var(--app-text-secondary, #64748b); font-size: 12px; }
.ps-alert { color: var(--danger-color, #b91c1c); font-size: 13px; margin: 8px 0; }
.ps-notice { color: var(--chat-accent, #079b57); font-size: 13px; margin: 8px 0; }
.ps-section { margin-top: 14px; padding: 12px; border: 1px solid var(--app-border, #e5e7eb); border-radius: 10px; background: var(--app-surface-soft, #f8fafc); }
.ps-config-form { display: grid; gap: 10px; margin-top: 10px; }
.ps-config-form label, .ps-query-label { display: block; font-size: 13px; font-weight: 500; }
.ps-config-form input:not([type=checkbox]), .ps-config-form select, .ps-query-label input { display: block; width: 100%; box-sizing: border-box; margin-top: 4px; padding: 7px 10px; border: 1px solid var(--app-border, #d1d5db); border-radius: 8px; background: var(--app-surface-bg, #fff); color: inherit; font: inherit; }
.ps-inline-check { display: flex !important; align-items: center; gap: 6px; font-weight: 400 !important; }
.ps-query-actions, .ps-form-actions, .ps-footer-actions { display: flex; gap: 8px; margin-top: 10px; align-items: center; }
.ps-preview-card { margin-top: 12px; padding: 12px; border-radius: 8px; border: 1px solid var(--chat-accent, #079b57); background: var(--app-surface-bg, #fff); }
.ps-preview-card h3 { margin: 0 0 8px; font-size: 14px; }
.ps-preview-card dl { display: grid; grid-template-columns: auto 1fr; gap: 4px 12px; margin: 0 0 8px; font-size: 13px; }
.ps-preview-card dt { color: var(--app-text-secondary, #64748b); }
.ps-preview-card dd { margin: 0; }
.ps-results { margin-top: 14px; }
.ps-results ul { list-style: none; padding: 0; margin: 8px 0 0; display: grid; gap: 8px; }
.ps-result-item { padding: 10px 12px; border: 1px solid var(--app-border, #e5e7eb); border-radius: 10px; background: var(--app-surface-soft, #f8fafc); }
.ps-result-check { display: flex; gap: 10px; align-items: flex-start; cursor: pointer; }
.ps-result-body { flex: 1; min-width: 0; }
.ps-unverified-badge { display: inline-block; margin-left: 6px; padding: 1px 6px; border-radius: 999px; font-size: 11px; background: color-mix(in srgb, var(--warning-color, #d97706) 15%, transparent); color: var(--warning-color, #b45309); }
.ps-snippet { margin: 6px 0 4px; font-size: 13px; color: var(--app-text-primary, #1f2937); }
.ps-origin-link { display: inline-block; margin-left: 24px; font-size: 12px; color: var(--chat-accent, #079b57); text-decoration: underline; }
.ps-footer { margin-top: 16px; padding-top: 12px; border-top: 1px solid var(--app-border, #e5e7eb); }
button { border: 1px solid var(--app-border, #d1d5db); border-radius: 8px; padding: 6px 12px; background: var(--app-surface-bg, #fff); color: inherit; font: inherit; cursor: pointer; }
button.primary { background: var(--chat-accent, #079b57); color: var(--chat-input-bg, #fff); border-color: transparent; }
button:disabled { opacity: .5; cursor: not-allowed; }
</style>
