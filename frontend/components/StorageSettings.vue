<template>
  <div class="storage-settings">
    <div class="storage-toolbar">
      <label>微信账号
        <select v-model="account" :disabled="cleaning || syncPending || !accountNames.length" :class="{ 'privacy-blur': privacyMode }">
          <option v-if="!accountNames.length" value="">暂无已导入账号</option>
          <option v-for="name in accountNames" :key="name" :value="name">{{ name }}</option>
        </select>
      </label>
      <button type="button" :disabled="!account || loading || cleaning || syncPending" @click="scan()">{{ loading ? '正在统计…' : '刷新占用' }}</button>
    </div>
    <p v-if="accounts.error" class="storage-error" role="alert">{{ accounts.error }}</p>
    <p v-if="!account">请先导入或解密一个微信账号。</p>
    <p v-else-if="!attempted">进入本栏目后统计该账号的文件占用。</p>
    <p v-if="notice" class="storage-notice" role="status">{{ notice }}</p>
    <p v-if="error" class="storage-error" role="alert">{{ error }}</p>
    <div v-if="summary" :aria-busy="loading">
      <div class="storage-total"><span>账号文件合计</span><strong>{{ formatFileSize(summary.total_bytes) }}</strong></div>
      <p class="storage-note">{{ summary.scope_note }}</p>
      <dl class="storage-categories">
        <div v-for="row in summary.categories" :key="`${summary.account}:${row.id}`" class="storage-category">
          <dt>{{ row.label }}<small v-if="row.description">{{ row.description }}</small><StorageLocations :locations="row.locations" :privacy-mode="privacyMode" /></dt>
          <dd>{{ formatFileSize(row.bytes) }}<small>{{ row.files }} 个文件</small></dd>
        </div>
      </dl>
      <details v-if="summary.snapshot_history.length" class="storage-history">
        <summary>查看快照代次（{{ summary.snapshot_history.length }}）</summary>
        <p class="storage-note">列出已构建成功的快照。非当前快照仍可能被后台任务读取。这里显示文件大小，不代表清理后能释放的空间。</p>
        <ul class="storage-history-list">
          <li v-for="row in summary.snapshot_history" :key="row.id">
            <div>
              <strong>{{ row.active ? '当前快照' : '非当前快照' }}</strong>
              <small v-if="row.untracked && row.unowned">无发布记录 · 缺少归属元数据（ownership.json），自动与一键清理均会跳过，需核对后手动删除</small>
              <small v-else-if="row.untracked">无发布记录，默认不随自动清理删除（可在下方一键清理）</small>
              <small v-else-if="!row.active">已发布记录，由自动保留规则管理</small>
              <time v-if="row.observed_at" :datetime="row.observed_at">采集于 {{ formatObservedAt(row.observed_at) }}</time>
              <code>{{ row.id }}</code>
            </div>
            <span>{{ formatFileSize(row.bytes) }}<small>{{ row.files }} 个文件</small></span>
          </li>
        </ul>
      </details>
      <p v-else class="storage-note">尚无已构建成功的快照代次。</p>
      <div v-if="summary.snapshot_history.length || summary.snapshot_retention.pending || untrackedPending || untrackedUnowned" class="storage-retention">
        <p class="storage-note">自动保留最近 {{ summary.snapshot_retention.keep }} 代已发布快照。当前快照和使用中的快照不会清理。</p>
        <p v-if="untracked" class="storage-note">另有 {{ untracked }} 代没有发布记录（文件大小合计 {{ formatFileSize(untrackedLiveBytes) }}），自动保留清理不会删除；如需释放空间，可使用下方按钮单独清理（删除前会检查当前快照和正在读取的任务）。</p>
        <div v-if="untrackedUnowned" class="storage-unowned-guide">
          <p class="storage-note">另有 {{ untrackedUnowned }} 代无发布记录快照缺少归属元数据（ownership.json）<template v-if="untrackedUnownedBytes">（文件大小合计 {{ formatFileSize(untrackedUnownedBytes) }}）</template>，自动与一键清理均会跳过以防误删。</p>
          <p class="storage-note">手动删除位置：请先完全退出本应用，再展开下方「查看存放位置」打开快照目录（verified_snapshots），仅核对并删除以下对应的旧快照文件夹；切勿删除当前快照、已发布记录代次，也不要修改或删除 .snapshot-retention 中的 ledger.json。</p>
          <StorageLocations :key="`${summary.account}:unowned`" :locations="snapshotLocations" :privacy-mode="privacyMode" empty-text="暂未获取到快照目录路径" />
          <ul v-if="untrackedUnownedRows.length" class="storage-unowned-list">
            <li v-for="row in untrackedUnownedRows" :key="row.id">
              <code>{{ row.id }}</code>
              <span>{{ formatFileSize(row.bytes) }}（{{ row.files }} 个文件）</span>
            </li>
          </ul>
        </div>
        <p v-if="summary.snapshot_retention.pending" role="status">还有 {{ summary.snapshot_retention.pending }} 代文件待清理，仍计入占用。</p>
        <p v-if="untrackedPending" role="status">还有 {{ untrackedPending }} 代无发布记录旧快照待完成清理<template v-if="untrackedPendingBytes">（文件大小合计 {{ formatFileSize(untrackedPendingBytes) }}）</template>，仍计入占用。</p>
        <template v-if="confirming === 'snapshot_history'">
          <p class="storage-confirm">确认清理所选账号符合保留规则的历史快照？删除后无法恢复。</p>
          <div class="storage-actions"><button type="button" :disabled="loading || cleaning || syncPending" @click="clean">{{ cleaning ? '正在清理…' : '确认清理历史快照' }}</button><button type="button" :disabled="cleaning" @click="confirming = ''">取消</button></div>
        </template>
        <template v-else-if="confirming === 'untracked_snapshots' || cleaningCategory === 'untracked_snapshots'">
          <p class="storage-confirm">确认清理所选账号的 {{ untrackedTotal }} 代无发布记录旧快照（文件大小合计 {{ formatFileSize(untrackedBytes) }}）？删除前会自动跳过当前快照、已发布保留快照以及正在读取或构建中的任务；删除后无法恢复。</p>
          <div class="storage-actions">
            <button type="button" :disabled="loading || cleaning || syncPending" @click="cleanUntrackedSnapshots">
              {{ cleaning && cleaningCategory === 'untracked_snapshots' ? (cancelling ? '正在取消…' : '正在清理…') : '确认清理无发布记录的旧快照' }}
            </button>
            <button v-if="cleaning && cleaningCategory === 'untracked_snapshots'" type="button" :disabled="cancelling" @click="cancelActiveCleanup">
              {{ cancelling ? '正在取消…' : '取消清理' }}
            </button>
            <button v-else type="button" :disabled="cleaning" @click="confirming = ''">取消</button>
          </div>
        </template>
        <div v-else class="storage-actions">
          <button type="button" :disabled="loading || cleaning || syncPending" @click="confirming = 'snapshot_history'">立即清理历史快照…</button>
          <button v-if="untrackedTotal" type="button" :disabled="loading || cleaning || syncPending" @click="confirming = 'untracked_snapshots'">清理无发布记录的旧快照…</button>
        </div>
      </div>
      <div class="storage-shared"><span>共享数据（不计入账号合计）</span><strong>{{ formatFileSize(summary.shared.bytes) }}</strong><p>{{ summary.shared.description }}</p><StorageLocations :key="summary.account" :locations="summary.shared.locations" :privacy-mode="privacyMode" empty-text="尚无共享数据文件" /></div>
      <div class="storage-cleanup">
        <div class="storage-cleanup-heading"><strong>可重建的搜索索引</strong><span>{{ formatFileSize(summary.cleanup.bytes) }}</span></div>
        <p>此操作只清搜索索引。下次搜索需要重新建立索引。</p>
        <p v-if="summary.cleanup.reason" role="status">{{ summary.cleanup.reason }}</p>
        <div v-if="summary.sync.refresh_available" class="storage-sync">
          <template v-if="summary.sync.user_paused">
            <p>{{ summary.sync.running ? '同步任务尚未结束，结束前不能清理。请稍后刷新占用。' : '自动同步已暂停，清理后可在这里恢复。重新启动应用也会恢复默认同步行为。' }}</p>
            <button type="button" :disabled="loading || cleaning || syncPending || summary.sync.running" @click="setSyncPaused(false)">{{ syncPending ? '正在提交…' : '恢复自动同步' }}</button>
          </template>
          <template v-else-if="summary.sync.enabled || summary.sync.running">
            <p>自动同步会占用此账号。请先暂停，等待当前同步安全结束，再刷新占用并清理。</p>
            <button type="button" :disabled="loading || cleaning || syncPending" @click="setSyncPaused(true)">{{ syncPending ? '正在提交…' : '暂停自动同步' }}</button>
          </template>
        </div>
        <template v-if="confirming === 'search_index'">
          <p class="storage-confirm">确认清理所选账号的搜索索引？预计移除 {{ formatFileSize(summary.cleanup.bytes) }} 的索引文件。</p>
          <div class="storage-actions"><button type="button" :disabled="loading || cleaning || syncPending" @click="clean">{{ cleaning ? '正在清理…' : '确认清理' }}</button><button type="button" :disabled="cleaning" @click="confirming = ''">取消</button></div>
        </template>
        <button v-else type="button" :disabled="loading || cleaning || syncPending || !summary.cleanup.available" @click="confirming = 'search_index'">清理搜索索引…</button>
      </div>

      <section class="storage-caches" aria-label="可重建缓存与桌面界面缓存">
        <div class="storage-section-heading">
          <strong>全域缓存明细与安全清理</strong>
          <small class="storage-note">仅清理可自动重建的缓存，绝不删除原始快照、资料夹、事项、记忆与配置。</small>
        </div>
        <div v-for="item in backendCaches" :key="`${summary.account}:cache:${item.id}`" class="storage-cache-card" :data-cache-id="item.id">
          <div class="storage-cleanup-heading">
            <strong>{{ item.label }}</strong>
            <span class="storage-cache-size">{{ item.estimated ? '约 ' : '' }}{{ formatFileSize(item.bytes) }}<small v-if="cacheMetaText(item)">（{{ cacheMetaText(item) }}）</small></span>
          </div>
          <p class="storage-note">{{ item.description }}</p>
          <StorageLocations :locations="item.locations || []" :privacy-mode="privacyMode" empty-text="尚无本缓存文件" />
          <p v-if="item.reason" class="storage-note" role="status">{{ item.reason }}</p>
          <template v-if="confirming === item.id || cleaningCategory === item.id">
            <p class="storage-confirm">预计可释放{{ item.estimated ? '约 ' : ' ' }}{{ formatFileSize(item.bytes) }}。{{ item.safety_note || '可自动重建，不影响聊天、资料夹、事项与配置。' }}</p>
            <div class="storage-actions">
              <button type="button" :disabled="loading || cleaning || syncPending" @click="cleanCache(item)">
                {{ cleaning && cleaningCategory === item.id ? (cancelling ? '正在取消…' : '正在清理…') : `确认${item.action_label || '清理'}` }}
              </button>
              <button v-if="cleaning && cleaningCategory === item.id" type="button" :disabled="cancelling" @click="cancelActiveCleanup">
                {{ cancelling ? '正在取消…' : '取消清理' }}
              </button>
              <button v-else type="button" :disabled="cleaning" @click="confirming = ''">取消</button>
            </div>
          </template>
          <button v-else type="button" :disabled="loading || cleaning || syncPending || !item.available" @click="confirming = item.id">
            {{ item.action_label || '清理缓存' }}…
          </button>
        </div>

        <div class="storage-cache-card storage-desktop-cache" data-cache-id="desktop_browser_cache">
          <div class="storage-cleanup-heading">
            <strong>桌面界面缓存（Chromium HTTP/图片缓存）</strong>
            <span v-if="!desktopCacheSupported" class="storage-note">仅桌面端可用</span>
            <span v-else-if="desktopCacheLoading" class="storage-note">正在统计…</span>
            <span v-else-if="desktopCache" class="storage-cache-size">{{ formatFileSize(desktopCache.bytes) }}</span>
            <span v-else-if="desktopCacheError" class="storage-error">统计失败</span>
            <span v-else class="storage-note">尚未统计</span>
          </div>
          <template v-if="desktopCacheSupported">
            <p class="storage-note">Electron 浏览器 HTTP 与图片缓存（跨账号共享）；仅清理浏览器缓存，不影响登录状态、聊天记录、资料夹、事项与配置。</p>
            <p v-if="desktopCacheError" class="storage-error" role="alert">{{ desktopCacheError }}</p>
            <StorageLocations v-if="desktopCache?.locations?.length" :locations="desktopCache.locations" :privacy-mode="privacyMode" />
            <p v-if="desktopCache && desktopCache.bytes === 0" class="storage-note" role="status">没有可清理的桌面界面缓存。</p>
            <template v-if="confirming === 'desktop_browser_cache' || cleaningCategory === 'desktop_browser_cache'">
              <p class="storage-confirm">预计可释放 {{ formatFileSize(desktopCache?.bytes || 0) }}。可自动重建，仅清理浏览器 HTTP/图片缓存，不影响聊天、资料夹、事项与配置。</p>
              <div class="storage-actions">
                <button type="button" :disabled="loading || cleaning || syncPending || !desktopCache" @click="cleanDesktopCache">
                  {{ cleaning && cleaningCategory === 'desktop_browser_cache' ? (cancelling ? '正在取消…' : '正在清理…') : '确认清理桌面界面缓存' }}
                </button>
                <button v-if="cleaning && cleaningCategory === 'desktop_browser_cache'" type="button" :disabled="cancelling || !desktopCacheCancelSupported" @click="cancelActiveCleanup">
                  {{ cancelling ? '正在取消…' : '取消清理' }}
                </button>
                <button v-else type="button" :disabled="cleaning" @click="confirming = ''">取消</button>
              </div>
            </template>
            <button v-else type="button" :disabled="loading || cleaning || syncPending || desktopCacheLoading || !desktopCache || desktopCache.bytes <= 0" @click="confirming = 'desktop_browser_cache'">
              清理桌面界面缓存…
            </button>
          </template>
          <p v-else class="storage-note" role="status">桌面界面缓存仅桌面端可用；当前为网页环境，无法读取 Electron 浏览器缓存（不会以 0 B 冒充已统计）。</p>
        </div>

        <div v-for="model in backendModels" :key="`${summary.account}:model:${model.id}`" class="storage-model-card" :data-model-id="model.id">
          <div class="storage-cleanup-heading">
            <strong>{{ model.label }}</strong>
            <span class="storage-cache-size">{{ formatFileSize(model.bytes) }}<small v-if="model.files">（{{ model.files }} 个文件）</small></span>
          </div>
          <p class="storage-note">{{ model.description }}</p>
          <p v-if="model.installed_models?.length" class="storage-note">已下载模型：{{ model.installed_models.join('、') }}</p>
          <StorageLocations :locations="model.locations || []" :privacy-mode="privacyMode" empty-text="尚未下载本地 ASR 语音模型" />
        </div>
      </section>
    </div>
  </div>
</template>

<script setup>
import { computed, onUnmounted, ref, watch } from 'vue';
import { storeToRefs } from 'pinia';
import { useChatAccountsStore } from '~/stores/chatAccounts';
import { usePrivacyStore } from '~/stores/privacy';
import { formatFileSize as formatSmallFileSize } from '~/lib/chat/formatters';
import StorageLocations from './StorageLocations.vue';

const props = defineProps({ active: Boolean });
const accounts = useChatAccountsStore();
const { privacyMode } = storeToRefs(usePrivacyStore());
const accountNames = computed(() => accounts.accounts);
const account = ref(accounts.selectedAccount || accounts.accounts[0] || '');
const apiBase = useApiBase();
const base = `${apiBase}/storage`;
const formatFileSize = bytes => bytes === 0 ? '0 B' : bytes >= 1024 ** 3 ? `${(bytes / 1024 ** 3).toFixed(2)} GB` : formatSmallFileSize(bytes);
const observedAt = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium', timeStyle: 'short' });
const formatObservedAt = value => observedAt.format(new Date(value));
const summary = ref(null), loading = ref(false), cleaning = ref(false), confirming = ref('');
const cleaningCategory = ref(''), cancelling = ref(false);
const desktopCache = ref(null), desktopCacheLoading = ref(false), desktopCacheError = ref('');
const untracked = computed(() => {
  const reported = summary.value?.snapshot_retention?.untracked_count;
  if (typeof reported === 'number' && Number.isFinite(reported) && reported >= 0) return reported;
  return (summary.value?.snapshot_history || []).filter(row => row.untracked && !row.unowned).length;
});
const untrackedPending = computed(() => Number(summary.value?.snapshot_retention?.untracked_pending || 0));
const untrackedUnownedRows = computed(() =>
  (summary.value?.snapshot_history || []).filter(row => row.untracked && row.unowned)
);
const untrackedUnowned = computed(() => {
  const reported = summary.value?.snapshot_retention?.untracked_unowned_count;
  if (typeof reported === 'number' && Number.isFinite(reported) && reported >= 0) return reported;
  return untrackedUnownedRows.value.length;
});
const untrackedUnownedBytes = computed(() => {
  const reported = summary.value?.snapshot_retention?.untracked_unowned_bytes;
  if (typeof reported === 'number' && Number.isFinite(reported) && reported >= 0) return reported;
  return untrackedUnownedRows.value.reduce((acc, row) => acc + (row.bytes || 0), 0);
});
const snapshotLocations = computed(() => {
  const explicit = summary.value?.snapshot_retention?.locations;
  return Array.isArray(explicit) ? explicit : [];
});
const untrackedTotal = computed(() => untracked.value + untrackedPending.value);
const untrackedLiveBytes = computed(() => {
  const reported = summary.value?.snapshot_retention?.untracked_live_bytes;
  if (typeof reported === 'number' && Number.isFinite(reported) && reported >= 0) return reported;
  if (!untrackedPending.value) {
    const total = summary.value?.snapshot_retention?.untracked_bytes;
    if (typeof total === 'number' && Number.isFinite(total) && total >= 0) return total;
  }
  return (summary.value?.snapshot_history || []).filter(row => row.untracked && !row.unowned).reduce((acc, row) => acc + (row.bytes || 0), 0);
});
const untrackedPendingBytes = computed(() => {
  const reported = summary.value?.snapshot_retention?.untracked_pending_bytes;
  if (typeof reported === 'number' && Number.isFinite(reported) && reported >= 0) return reported;
  return 0;
});
const untrackedBytes = computed(() => {
  const reported = summary.value?.snapshot_retention?.untracked_bytes;
  if (typeof reported === 'number' && Number.isFinite(reported) && reported >= 0) return reported;
  return untrackedLiveBytes.value + untrackedPendingBytes.value;
});
const backendCaches = computed(() => Array.isArray(summary.value?.caches) ? summary.value.caches : []);
const backendModels = computed(() => Array.isArray(summary.value?.models) ? summary.value.models : []);
const syncPending = ref(false);
const attempted = ref(false), notice = ref(''), error = ref('');
let generation = 0, scanController, cleanupController, activeOperationId = '', activeCleanupOwner = '';

const getDesktopBridge = () => (typeof window !== 'undefined' ? window.wechatDesktop : null);
const desktopCacheSupported = computed(() => {
  const bridge = getDesktopBridge();
  return Boolean(
    bridge &&
    typeof bridge.getDesktopCacheStats === 'function' &&
    typeof bridge.clearDesktopCache === 'function'
  );
});
const desktopCacheCancelSupported = computed(() => {
  const bridge = getDesktopBridge();
  return Boolean(bridge && typeof bridge.cancelDesktopCacheCleanup === 'function');
});

const nextOperationId = prefix => `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
const message = e => typeof e?.data?.detail === 'string'
  ? e.data.detail
  : e?.data?.detail?.message || e?.data?.detail?.detail || e?.message || String(e || '操作失败');

function formatFailures(detail) {
  const failures = Array.isArray(detail?.failures) ? detail.failures : [];
  if (!failures.length) return '';
  return ' 失败详情：' + failures.map(item => `${item.path || ''}（${item.reason || '未知错误'}）`).join('；');
}

function cacheMetaText(item) {
  const parts = [];
  if (item.records > 0) parts.push(`${item.records} 条记录`);
  if (item.files > 0 && item.id !== 'ocr_cache') parts.push(`${item.files} 个文件`);
  return parts.join(' · ');
}

function abortInFlightCleanup() {
  const opId = activeOperationId;
  const cat = cleaningCategory.value;
  const owner = activeCleanupOwner;
  activeOperationId = '';
  activeCleanupOwner = '';
  if (opId && cat === 'desktop_browser_cache') {
    const bridge = getDesktopBridge();
    if (typeof bridge?.cancelDesktopCacheCleanup === 'function') {
      Promise.resolve(bridge.cancelDesktopCacheCleanup({ requestId: opId })).catch(cancelError => {
        console.warn('[storage] desktop cache cleanup cancel failed:', cancelError);
      });
    }
  } else if (opId && owner) {
    Promise.resolve($fetch(`${base}/cleanup/cancel`, {
      method: 'POST', query: { account: owner }, body: { operation_id: opId }, retry: 0,
    })).catch(cancelError => {
      console.warn('[storage] backend cache cleanup cancel failed:', cancelError);
    });
  }
  cleanupController?.abort();
  cleanupController = null;
}

const stopLockWatch = typeof getDesktopBridge()?.onAppLockChanged === 'function'
  ? getDesktopBridge().onAppLockChanged(locked => {
      if (!locked) return;
      generation++;
      scanController?.abort();
      abortInFlightCleanup();
      loading.value = false;
      cleaning.value = false;
      cleaningCategory.value = '';
      cancelling.value = false;
      confirming.value = '';
      summary.value = null;
      desktopCache.value = null;
      desktopCacheLoading.value = false;
      desktopCacheError.value = '';
    })
  : null;

watch(accountNames, names => {
  if (!names.includes(account.value)) account.value = names[0] || '';
});
watch(account, () => {
  generation++;
  scanController?.abort();
  abortInFlightCleanup();
  loading.value = false;
  cleaning.value = false;
  cleaningCategory.value = '';
  cancelling.value = false;
  summary.value = null;
  desktopCache.value = null;
  desktopCacheLoading.value = false;
  desktopCacheError.value = '';
  confirming.value = '';
  attempted.value = false;
  notice.value = '';
  error.value = '';
  if (props.active && account.value) scan();
}, { flush: 'sync' });
watch(() => props.active, active => {
  if (active && account.value && !attempted.value) scan();
}, { immediate: true });

async function refreshDesktopCacheStats(token) {
  const bridge = getDesktopBridge();
  if (!bridge || typeof bridge.getDesktopCacheStats !== 'function') {
    desktopCache.value = null;
    desktopCacheLoading.value = false;
    desktopCacheError.value = '';
    return;
  }
  desktopCacheLoading.value = true;
  desktopCacheError.value = '';
  try {
    const stats = await bridge.getDesktopCacheStats();
    if (token !== generation) return;
    if (!stats || typeof stats.bytes !== 'number' || !Number.isFinite(stats.bytes) || stats.bytes < 0) {
      throw new Error('桌面界面缓存统计返回了无效结果');
    }
    desktopCache.value = stats;
  } catch (e) {
    if (token !== generation) return;
    desktopCache.value = null;
    desktopCacheError.value = `桌面界面缓存统计失败：${message(e)}`;
  } finally {
    if (token === generation) desktopCacheLoading.value = false;
  }
}

async function scan({ preserveError = false } = {}) {
  scanController?.abort();
  const controller = new AbortController(); scanController = controller;
  const token = ++generation, owner = account.value;
  loading.value = true; attempted.value = true;
  if (!preserveError) error.value = '';
  confirming.value = '';
  const desktopTask = desktopCacheSupported.value ? refreshDesktopCacheStats(token) : Promise.resolve();
  try {
    const result = await $fetch(base, { query: { account: owner }, signal: controller.signal, retry: 0 });
    if (token === generation) summary.value = result;
  } catch (e) {
    if (token === generation && !controller.signal.aborted) { error.value = message(e); summary.value = null; }
  } finally {
    await desktopTask;
    if (token === generation) loading.value = false;
  }
}

async function clean() {
  if (!confirming.value || cleaning.value) return;
  const owner = account.value, token = generation, category = confirming.value;
  cleaning.value = true; cleaningCategory.value = category; error.value = ''; notice.value = '';
  let completed = false;
  try {
    const result = await $fetch(`${base}/cleanup`, { method: 'POST', query: { account: owner }, body: { category }, retry: 0 });
    if (token !== generation) return;
    if (category === 'snapshot_history') {
      const removed = result.removed_generations.length, deferred = result.deferred_generations.length;
      notice.value = removed ? `已删除 ${removed} 代历史快照。` : deferred ? '' : '没有符合条件的历史快照。';
      if (deferred) notice.value += `${deferred} 代仍在占用，留待下次清理。`;
    } else {
      notice.value = `已清理 ${result.removed_files} 个索引文件，共 ${formatFileSize(result.removed_bytes)}。实际释放空间以文件系统为准。`;
    }
    completed = true;
  } catch (e) {
    if (token !== generation) return;
    const detail = e.data?.detail;
    error.value = e.data ? message(e) : `清理结果未确认：${e.message}。请刷新占用核对后再操作。`;
    if (detail?.removed_files > 0) error.value += ` 本次已删除 ${detail.removed_files} 个文件，共 ${formatFileSize(detail.removed_bytes)}；其余文件未完成清理。`;
    if (detail?.removed_generations?.length) error.value += ` 本次已删除 ${detail.removed_generations.length} 代；其余未确认清理完成。`;
    summary.value = null;
  } finally {
    if (token === generation) {
      cleaning.value = false;
      cleaningCategory.value = '';
      confirming.value = '';
    }
  }
  if (completed) await scan();
}

async function cleanUntrackedSnapshots() {
  if (cleaning.value) return;
  const owner = account.value, token = generation, category = 'untracked_snapshots';
  const operationId = nextOperationId('untracked-snapshots');
  const controller = new AbortController();
  cleanupController = controller;
  activeOperationId = operationId;
  activeCleanupOwner = owner;
  cleaning.value = true;
  cleaningCategory.value = category;
  cancelling.value = false;
  error.value = '';
  notice.value = '';
  let completed = false;
  let partialFailure = false;
  try {
    const result = await $fetch(`${base}/cleanup`, {
      method: 'POST',
      query: { account: owner },
      body: { category, operation_id: operationId },
      signal: controller.signal,
      retry: 0,
    });
    if (token !== generation) return;
    const removed = Array.isArray(result?.removed_generations) ? result.removed_generations.length : 0;
    const deferred = Array.isArray(result?.deferred_generations) ? result.deferred_generations.length : 0;
    if (result?.status === 'cancelled' || result?.cancelled) {
      if (removed > 0) {
        const suffix = deferred ? `；${deferred} 代仍在占用已保留` : '';
        notice.value = `已取消清理无发布记录的旧快照（取消前已删除 ${removed} 代，移除 ${result.removed_files || 0} 个文件，文件大小合计 ${formatFileSize(result.removed_bytes || 0)}${suffix}）。`;
      } else if (deferred > 0) {
        notice.value = `已取消清理无发布记录的旧快照（${deferred} 代仍在占用已保留）。`;
      } else {
        notice.value = '已取消清理无发布记录的旧快照。';
      }
    } else {
      notice.value = removed
        ? `已清理 ${removed} 代无发布记录的旧快照（移除 ${result.removed_files || 0} 个文件，文件大小合计 ${formatFileSize(result.removed_bytes || 0)}；实际释放空间以文件系统为准）。`
        : deferred
          ? ''
          : '没有可清理的无发布记录旧快照。';
      if (deferred) {
        notice.value += `${deferred} 代仍在读取或被占用，已保留，请稍后重试。`;
      }
    }
    completed = true;
  } catch (e) {
    if (token !== generation) return;
    if (controller.signal.aborted) {
      error.value = '已中断清理无发布记录的旧快照，清理结果未确认，请刷新占用核对。';
      summary.value = null;
    } else if (!e?.data) {
      error.value = `清理结果未确认：${message(e)}。请刷新占用核对后再操作。`;
      summary.value = null;
    } else {
      const detail = e.data?.detail;
      error.value = message(e);
      const removedCount = Array.isArray(detail?.removed_generations) ? detail.removed_generations.length : 0;
      const deferredCount = Array.isArray(detail?.deferred_generations) ? detail.deferred_generations.length : 0;
      if (removedCount) {
        const sizeNote = detail.removed_bytes > 0 ? `（文件大小合计 ${formatFileSize(detail.removed_bytes)}）` : '';
        error.value += ` 本次已删除 ${removedCount} 代${sizeNote}；其余未确认清理完成。`;
        partialFailure = true;
      }
      if (deferredCount) {
        error.value += removedCount
          ? ` 另有 ${deferredCount} 代仍在占用已保留。`
          : ` 有 ${deferredCount} 代仍在占用已保留。`;
      }
      if (!partialFailure) {
        summary.value = null;
      }
    }
  } finally {
    if (cleanupController === controller) cleanupController = null;
    if (activeOperationId === operationId) { activeOperationId = ''; activeCleanupOwner = ''; }
    if (token === generation) {
      cleaning.value = false;
      cleaningCategory.value = '';
      cancelling.value = false;
      confirming.value = '';
    }
  }
  if (completed) await scan();
  else if (partialFailure) await scan({ preserveError: true });
}

async function cleanCache(item) {
  if (!item?.id || cleaning.value) return;
  const owner = account.value, token = generation, category = item.id;
  const operationId = nextOperationId(`cache-${category}`);
  const controller = new AbortController();
  cleanupController = controller;
  activeOperationId = operationId;
  activeCleanupOwner = owner;
  cleaning.value = true;
  cleaningCategory.value = category;
  cancelling.value = false;
  error.value = '';
  notice.value = '';
  let completed = false;
  let partialFailure = false;
  try {
    const result = await $fetch(`${base}/cleanup`, {
      method: 'POST',
      query: { account: owner },
      body: { category, operation_id: operationId },
      signal: controller.signal,
      retry: 0,
    });
    if (token !== generation) return;
    if (result?.status === 'cancelled' || result?.cancelled) {
      const partial = result.removed_files > 0
        ? `（取消前已移除 ${result.removed_files} 个文件，共 ${formatFileSize(result.removed_bytes || 0)}）`
        : '';
      notice.value = `已取消清理${item.label}${partial}。`;
    } else if (category === 'ocr_cache') {
      notice.value = `已清理 ${result.removed_records || 0} 条 OCR/文档缓存，ai.sqlite3 实际回收 ${formatFileSize(result.freed_bytes || 0)}（清理前 ${formatFileSize(result.before_bytes || 0)} → 清理后 ${formatFileSize(result.after_bytes || 0)}）。`;
    } else if (category === 'voice_transcript_cache') {
      notice.value = `已清理 ${result.removed_records || 0} 条语音转写缓存（${result.removed_files || 0} 个文件，释放 ${formatFileSize(result.freed_bytes ?? result.removed_bytes ?? 0)}）。`;
    } else {
      notice.value = `已清理${item.label} ${result.removed_files || 0} 个文件，释放 ${formatFileSize(result.freed_bytes ?? result.removed_bytes ?? 0)}。`;
    }
    completed = true;
  } catch (e) {
    if (token !== generation) return;
    if (controller.signal.aborted) {
      error.value = `已中断清理${item.label}，清理结果未确认，请刷新占用核对。`;
    } else {
      const detail = e?.data?.detail;
      error.value = e?.data ? message(e) : `清理结果未确认：${message(e)}。请刷新占用核对后再操作。`;
      if (detail?.removed_files > 0) {
        error.value += ` 本次已删除 ${detail.removed_files} 个文件，共 ${formatFileSize(detail.removed_bytes || 0)}；其余文件未完成清理。`;
        partialFailure = true;
      } else if (detail?.removed_records > 0) {
        error.value += ` 本次已删除 ${detail.removed_records} 条记录。`;
        partialFailure = true;
      }
      error.value += formatFailures(detail);
    }
  } finally {
    if (cleanupController === controller) cleanupController = null;
    if (activeOperationId === operationId) { activeOperationId = ''; activeCleanupOwner = ''; }
    if (token === generation) {
      cleaning.value = false;
      cleaningCategory.value = '';
      cancelling.value = false;
      confirming.value = '';
    }
  }
  if (completed) await scan();
  else if (partialFailure) await scan({ preserveError: true });
}

async function cleanDesktopCache() {
  const bridge = getDesktopBridge();
  if (!bridge || typeof bridge.clearDesktopCache !== 'function' || cleaning.value) return;
  const token = generation;
  const requestId = nextOperationId('desktop-cache');
  activeOperationId = requestId;
  activeCleanupOwner = account.value;
  cleaning.value = true;
  cleaningCategory.value = 'desktop_browser_cache';
  cancelling.value = false;
  error.value = '';
  notice.value = '';
  let completed = false;
  try {
    const result = await bridge.clearDesktopCache({ requestId });
    if (token !== generation) return;
    if (result?.status === 'cancelled' || result?.cancelled) {
      notice.value = result.note || '已取消清理桌面界面缓存。';
    } else {
      notice.value = `已清理桌面界面缓存，释放 ${formatFileSize(result?.freedBytes || 0)}（清理前 ${formatFileSize(result?.beforeBytes || 0)} → 清理后 ${formatFileSize(result?.afterBytes || 0)}）。`;
    }
    completed = true;
  } catch (e) {
    if (token !== generation) return;
    error.value = `清理桌面界面缓存失败：${message(e)}`;
  } finally {
    if (activeOperationId === requestId) { activeOperationId = ''; activeCleanupOwner = ''; }
    if (token === generation) {
      cleaning.value = false;
      cleaningCategory.value = '';
      cancelling.value = false;
      confirming.value = '';
    }
  }
  if (completed) await scan();
}

async function cancelActiveCleanup() {
  if (!cleaning.value || cancelling.value || !activeOperationId) return;
  const token = generation;
  const opId = activeOperationId;
  const cat = cleaningCategory.value;
  const owner = activeCleanupOwner || account.value;
  cancelling.value = true;
  try {
    if (cat === 'desktop_browser_cache') {
      const bridge = getDesktopBridge();
      if (typeof bridge?.cancelDesktopCacheCleanup === 'function') {
        await bridge.cancelDesktopCacheCleanup({ requestId: opId });
      }
    } else {
      const res = await $fetch(`${base}/cleanup/cancel`, {
        method: 'POST',
        query: { account: owner },
        body: { operation_id: opId },
        retry: 0,
      });
      if (token === generation && activeOperationId === opId && res && res.cancelled === false) {
        cancelling.value = false;
      }
    }
  } catch (e) {
    if (token === generation && activeOperationId === opId) {
      error.value = `取消清理请求失败：${message(e)}`;
      cleanupController?.abort();
    }
  }
}

async function setSyncPaused(paused) {
  const owner = account.value, token = generation;
  syncPending.value = true; confirming.value = ''; error.value = ''; notice.value = '';
  let completed = false;
  try {
    await $fetch(`${apiBase}/decrypt/snapshot-refresh/${paused ? 'stop' : 'start'}`, {
      method: 'POST', body: paused ? { account: owner, user_paused: true } : { account: owner, resume: true, interval_seconds: 30 }, retry: 0,
    });
    if (token !== generation) return;
    notice.value = paused ? '已提交暂停请求，等待当前同步安全结束后即可清理。' : '已提交恢复请求，同步进度由后台继续处理。';
    completed = true;
  } catch (e) {
    if (token !== generation) return;
    error.value = e.data ? message(e) : `操作结果未确认：${e.message}。请刷新占用核对同步状态。`;
    summary.value = null;
  } finally { syncPending.value = false; }
  if (completed) await scan();
}
onUnmounted(() => { generation++; stopLockWatch?.(); scanController?.abort(); abortInFlightCleanup(); });
</script>

<style scoped>
.storage-settings { color: var(--txt-1, var(--app-text-primary, #222)); font-size: 12px; line-height: 1.65; }
.storage-toolbar { display: flex; align-items: end; justify-content: space-between; gap: 12px; flex-wrap: wrap; margin-bottom: 16px; }
.storage-toolbar label { display: grid; gap: 5px; min-width: 0; flex: 1; max-width: 360px; }
.storage-settings select, .storage-settings button { min-height: 32px; border: 1px solid var(--app-border, #dfe4df); border-radius: 6px; background: var(--app-surface-bg, #fff); padding: 5px 10px; font: inherit; color: inherit; }
.storage-settings select { width: 100%; min-width: 0; }
.storage-settings button { cursor: pointer; white-space: nowrap; }
.storage-settings button:hover:not(:disabled) { background: var(--app-neutral-btn-hover, #f1f5f2); }
.storage-settings button:disabled { opacity: .5; cursor: not-allowed; }
.storage-settings button:focus-visible, .storage-settings select:focus-visible { outline: 2px solid var(--app-accent, #079b57); outline-offset: 2px; }
.storage-settings p { margin: 8px 0; overflow-wrap: anywhere; }
.storage-total, .storage-cleanup-heading { display: flex; justify-content: space-between; align-items: baseline; gap: 12px; }
.storage-total strong { font-size: 22px; font-weight: 600; font-variant-numeric: tabular-nums; }
.storage-note, .storage-shared p, .storage-category small { color: var(--app-text-secondary, #666); font-size: 11px; }
.storage-categories { margin-top: 14px; }
.storage-category { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 12px; padding: 10px 0; border-bottom: 1px solid var(--app-border, #e4e8e4); }
.storage-category dd { margin: 0; text-align: right; font-variant-numeric: tabular-nums; }
.storage-category small { display: block; }
.storage-history summary { width: fit-content; cursor: pointer; font-weight: 600; }
.storage-history summary:focus-visible { outline: 2px solid var(--app-accent, #079b57); outline-offset: 2px; }
.storage-history-list { max-height: 240px; overflow-y: auto; margin: 0; padding: 0; list-style: none; }
.storage-history-list li { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 12px; padding: 8px 0; border-bottom: 1px solid var(--app-border, #e4e8e4); }
.storage-history-list :is(time, code, small) { display: block; color: var(--app-text-secondary, #666); overflow-wrap: anywhere; }
.storage-history-list li > span { text-align: right; font-variant-numeric: tabular-nums; }
.storage-unowned-guide { margin: 8px 0; padding: 10px 12px; border: 1px solid var(--app-border, #dfe4df); border-radius: 6px; background: var(--app-surface-soft, transparent); }
.storage-unowned-list { margin: 8px 0 0; padding: 0; list-style: none; display: grid; gap: 4px; max-height: 200px; overflow-y: auto; }
.storage-unowned-list li { display: flex; justify-content: space-between; align-items: baseline; gap: 12px; font-size: 11px; color: var(--app-text-secondary, #666); }
.storage-unowned-list code { flex: 1; min-width: 0; overflow-wrap: anywhere; user-select: text; color: var(--txt-1, var(--app-text-primary, #222)); }
.storage-unowned-list span { white-space: nowrap; font-variant-numeric: tabular-nums; }
.storage-shared { margin: 14px 0 20px; }
.storage-shared strong { margin-left: 10px; font-weight: 500; font-variant-numeric: tabular-nums; }
.storage-cleanup { padding: 14px; border: 1px solid var(--app-border, #dfe4df); border-radius: 8px; }
.storage-caches { display: grid; gap: 12px; margin-top: 16px; }
.storage-section-heading { display: grid; gap: 2px; }
.storage-cache-card, .storage-model-card { padding: 12px 14px; border: 1px solid var(--app-border, #dfe4df); border-radius: 8px; }
.storage-cache-size { font-variant-numeric: tabular-nums; font-weight: 500; }
.storage-cache-size small { color: var(--app-text-secondary, #666); font-weight: 400; }
.storage-sync { margin: 12px 0; }
.storage-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; }
.storage-confirm { font-weight: 600; }
.storage-error { color: var(--app-danger-text, #b42318); }
.storage-notice { font-weight: 500; }
</style>
