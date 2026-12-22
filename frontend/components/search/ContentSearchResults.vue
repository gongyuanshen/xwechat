<template>
  <section class="content-search-results">
    <div class="search-shortcuts">
      <button type="button" :aria-pressed="selectedSources.length === sourceOptions.length" @click="choose(allSources)">全部来源</button>
      <button type="button" :aria-pressed="selectedSources.length === 1 && selectedSources[0] === 'documents'" @click="choose(['documents'])">只看文件</button>
      <button type="button" :aria-pressed="selectedSources.length === 1 && selectedSources[0] === 'voice'" @click="choose(['voice'])">只看语音转写</button>
      <button type="button" :aria-expanded="filtersOpen" @click="filtersOpen = !filtersOpen">选择来源 · {{ selectedSources.length }}</button>
    </div>
    <fieldset v-show="filtersOpen" class="search-sources">
      <legend>搜索来源</legend>
      <label v-for="source in sourceOptions" :key="source.id"><input v-model="selectedSources" type="checkbox" :value="source.id" />{{ source.label }}</label>
    </fieldset>
    <p v-if="formError" class="search-error" :class="{ 'privacy-blur': privacyMode }" role="alert">{{ formError }}</p>
    <p v-if="!submitted" class="search-state" role="status">{{ notice || '输入关键词，查找本地内容（默认七类，可按需勾选语音转写或公众号）。仅搜索已有内容，不自动提取文件、识别图片或调用模型。' }}</p>
    <div v-else class="search-groups">
      <section v-for="{ source, group, visibleRows } in activeSources" :key="source.id" :data-source="source.id" class="search-group" :aria-busy="group.loading" :aria-label="source.label">
        <header class="search-group-heading">
          <h2>{{ source.label }}</h2>
          <span v-if="group.items.length" class="search-meta">{{ group.items.length }}{{ group.result.has_more ? '+' : '' }} 条</span>
          <span v-if="source.id === 'contacts'" class="search-meta">好友 · 不限日期</span>
          <button v-if="source.id === 'documents' || source.id === 'ocr'" type="button" class="search-link" @click="$emit('attachments')">查看与处理附件</button>
          <button v-else-if="source.id === 'voice'" type="button" class="search-link" @click="$emit('attachments', 'voice')">进入语音中心</button>
          <button v-if="group.result?.status === 'ready'" type="button" class="search-link" :aria-expanded="group.coverageOpen" @click="group.coverageOpen = !group.coverageOpen">检索范围</button>
        </header>
        <template v-if="group.result">
          <div v-show="group.coverageOpen || group.result.status !== 'ready'">
            <p class="search-coverage" :class="{ 'privacy-blur': privacyMode }">范围内 {{ count(group.result.coverage.available) }} 项 · 可搜索内容 {{ count(group.result.coverage.searched) }} 项。{{ group.result.coverage.message }} · {{ formatElapsed(group.result.elapsed_ms) }} ms</p>
            <ul v-if="visibleCountEntries(group.result.coverage.counts).length" class="search-extraction-counts" :aria-label="source.id === 'voice' ? '语音转写覆盖情况' : '附件文字覆盖情况'"><li v-for="[key, label] in visibleCountEntries(group.result.coverage.counts)" :key="key">{{ label }} {{ count(group.result.coverage.counts[key]) }}</li></ul>
          </div>
          <p v-if="group.result.coverage.identity_warning" class="search-coverage-warning" :class="{ 'privacy-blur': privacyMode }" role="alert">{{ group.result.coverage.identity_warning }}</p>
          <p v-if="group.result.status === 'ready' && group.result.coverage.index?.upToDate === false" class="search-coverage-warning" role="status">索引快照后还有更新，当前结果不覆盖全部最新消息。</p>
          <p v-if="incomplete(group.result.coverage.counts, source.id)" class="search-meta" role="status">{{ source.id === 'voice' ? '部分语音尚未完成本地 ASR 转写，未转写语音不在本组检索范围内。' : source.id === 'documents' ? '部分文件正文未提取、提取不完整或已失效，仍可按文件名查找。' : '部分图片文字未识别、识别不完整或已失效。' }}</p>
          <p v-if="group.result.status !== 'ready'" class="search-state" :class="{ 'search-error': group.result.status === 'index_error' }" :role="group.result.status === 'index_error' ? 'alert' : 'status'">{{ statusLabels[group.result.status] }}</p>
        </template>
        <p v-if="group.loading" class="search-state" role="status">{{ group.items.length ? '正在加载更多…' : '正在查询此来源…' }}</p>
        <p v-if="group.error" class="search-error" role="alert"><span :class="{ 'privacy-blur': privacyMode }">{{ group.error }}</span> <button type="button" class="search-button" :disabled="group.loading" @click="loadSource(source.id, group.failedOffset)">重试此来源</button></p>
        <p v-if="group.actionError" class="search-error" :class="{ 'privacy-blur': privacyMode }" role="alert">{{ group.actionError }}</p>
        <p v-if="group.result?.status === 'ready' && !group.loading && !group.error && !group.items.length" class="search-state">当前已检索范围内没有匹配结果。</p>
        <article v-for="{ item, rowKey, rowSnippet } in visibleRows" :key="rowKey" :data-search-key="rowKey" class="search-result" :class="{ 'search-returned': returnedKey === rowKey }">
          <div class="search-result-copy" :class="{ 'privacy-blur': source.id === 'chat' ? shouldBlurContact(item.username, account) : privacyMode }">
            <h3>{{ item.title }}</h3>
            <p class="search-meta">
              <template v-if="source.id === 'notes'">{{ item.folder_name }} · {{ kindLabels[item.item_kind] || item.item_kind }} · </template>
              <template v-else-if="source.id === 'contacts'">{{ item.username }}</template>
              <template v-else-if="source.id === 'sns'">{{ item.username }} · </template>
              <template v-else-if="source.id === 'biz'">{{ item.biz_name || item.conversation_name || item.username }} · {{ bizItemKindLabels[item.item_kind] || '公众号' }} · </template>
              <template v-else-if="item.anchor">{{ item.conversation_name }} · <template v-if="item.sender && item.sender !== item.username">{{ item.sender_name || item.sender }} · </template></template>
              <time v-if="item.timestamp != null">{{ formatDate(item.timestamp) }}</time>
              <span v-if="item.is_revoked" class="search-revoked"> · 已撤回<template v-if="item.revoke_time">（{{ formatDate(item.revoke_time) }}）</template></span>
            </p>
            <p v-if="rowSnippet" class="search-snippet">{{ rowSnippet }}</p>
            <p class="search-match">命中{{ matchLabel(item) }}<template v-if="source.id === 'voice'"> · 本地 ASR（{{ item.transcript_model_label || item.transcript_model || '未知模型' }}）<template v-if="item.duration_seconds"> · {{ item.duration_seconds }}秒</template></template><template v-if="source.id === 'ocr' || item.extraction?.extraction_method === 'local_ocr'"> · OCR 识别文字，请核对原图</template><template v-if="item.extraction?.status === 'partial' || item.extraction?.complete === false"> · 仅提取了部分内容</template></p>
          </div>
          <button type="button" data-search-open class="search-button" @click="openResult(source, item, $event.currentTarget.closest('article'))">{{ source.action }}</button>
        </article>
        <button v-if="group.items.length > previewSize" type="button" class="search-link" :aria-expanded="group.expanded" @click="group.expanded = !group.expanded">{{ group.expanded ? '收起' : '展开其余 ' + (group.items.length - previewSize) + ' 条' }}</button>
        <button v-if="group.result?.has_more && !group.error && (group.items.length <= previewSize || group.expanded)" type="button" class="search-button search-more" :disabled="group.loading" @click="loadSource(source.id, group.result.next_offset)">加载更多</button>
        <button v-else-if="group.result && group.result.status !== 'ready' && !group.error" type="button" class="search-button search-more" :disabled="group.loading" @click="loadSource(source.id, 0)">重新查询此来源</button>
      </section>
    </div>
  </section>
</template>

<script setup>
import { computed, onUnmounted, ref, watch } from 'vue';
import { useSearchVisit } from '~/composables/useSearchVisit';
import { usePrivacyText } from '~/composables/usePrivacyText';
import { useUnifiedSearchApi } from '~/composables/useUnifiedSearchApi';

const props = defineProps({ account: { type: String, required: true }, q: { type: String, default: '' }, start: { type: String, default: '' }, end: { type: String, default: '' }, revision: { type: Number, default: 0 }, embedded: Boolean, restored: Object });
defineEmits(['attachments']);
const { privacyMode, shouldBlurContact } = usePrivacyText(), api = useUnifiedSearchApi();
const { open } = useSearchVisit();
const previewSize = 3;
const sourceOptions = [
  { id: 'chat', label: '聊天记录', path: '/chat', action: '打开原消息' },
  { id: 'documents', label: '文件', path: '/chat', action: '打开原消息' },
  { id: 'contacts', label: '联系人', path: '/contacts', action: '打开联系人' },
  { id: 'ocr', label: '图片文字', path: '/chat', action: '打开原消息' },
  { id: 'notes', label: '本地资料', path: '/library', action: '打开资料' },
  { id: 'favorites', label: '微信收藏', path: '/favorites', action: '打开收藏' },
  { id: 'sns', label: '朋友圈', path: '/sns', action: '打开动态' },
  { id: 'voice', label: '语音转写', path: '/chat', action: '打开原消息', optional: true },
  { id: 'biz', label: '公众号', path: '/biz', action: '打开公众号', optional: true },
];
const defaultSources = sourceOptions.filter(source => !source.optional).map(source => source.id);
const allSources = sourceOptions.map(source => source.id);
const rowMetaCache = new WeakMap();
const getRowMeta = (item) => {
  if (item && typeof item === 'object') {
    const cached = rowMetaCache.get(item);
    if (cached) return cached;
  }
  const meta = {
    item,
    rowKey: JSON.stringify([item.source, item.username, item.id]),
    rowSnippet: item.snippet.split('\n').filter(line => line && line !== item.title && line !== item.username).join('\n'),
  };
  if (item && typeof item === 'object') rowMetaCache.set(item, meta);
  return meta;
};
const incomplete = (counts, sourceId) => {
  if (!counts) return false;
  if (sourceId === 'voice') return counts.not_transcribed > 0;
  return counts.partial > 0 || counts.not_extracted > 0 || counts.stale > 0;
};
function matchLabel(item) {
  if (item.source === 'documents' && item.matched_fields.includes('extracted_text')) {
    return item.matched_fields.includes('filename') ? '文件名和正文' : '正文';
  }
  return item.matched_fields.map(field => fieldLabels[field] || field).join('、');
}
const statusLabels = { unavailable: '此来源暂不可用，请查看上方覆盖说明。', index_building: '索引正在准备，完成后可重新查询此来源。', index_error: '索引准备失败，请查看上方原因并重试。' };
const fieldLabels = { filename: '文件名', username: '账号', nickname: '昵称', remark: '备注', alias: '微信号', region: '地区', source: '来源', attachments: '附件信息', contentDesc: '动态文字', title: '标题', content: '正文', notes: '备注', tags: '标签', url: '链接', quoteTitle: '引用标题', quoteContent: '引用正文', amount: '金额', extracted_text: '已提取文字', voice_transcript: '语音转写', biz_name: '公众号名称', merchant: '商户', summary: '摘要', body: '卡片正文' };
const countLabels = { complete: '完整提取', partial: '部分提取', no_text: '未提取到文字', not_extracted: '尚未提取', stale: '来源已变化', document_text: '文档提取', local_ocr: 'OCR 识别', local_asr: '本地 ASR 转写', not_transcribed: '尚未转写' };
const visibleCountEntries = counts => counts ? Object.entries(countLabels).filter(([k]) => Object.prototype.hasOwnProperty.call(counts, k)) : [];
const kindLabels = { message: '聊天原文', report: 'AI 报告', attachment: '附件副本', extracted_text: '识别/提取文字', favorite: '微信收藏', biz: '公众号资料' };
const bizItemKindLabels = { article: '文章', service_card: '服务通知', pay_record: '微信支付' };
const selectedSources = ref(props.restored?.data.sources ?? defaultSources);
const filtersOpen = ref(props.restored?.data.filtersOpen ?? !props.embedded);
const returnedKey = ref(props.restored?.key || '');
const groups = ref(props.restored?.data.groups ?? {}), submitted = ref(!!props.restored), formError = ref(''), notice = ref('');
const activeSources = computed(() => sourceOptions.filter(source => groups.value[source.id]).map(source => {
  const group = groups.value[source.id];
  const slice = group.expanded ? group.items : group.items.slice(0, previewSize);
  return { source, group, visibleRows: slice.map(getRowMeta) };
}));
const controllers = new Map();
let generation = 0, submittedQuery = props.restored?.data.query;
function choose(sources) {
  selectedSources.value = sources;
  if (props.q.trim()) return search();
}
const message = cause => typeof cause.data?.detail === 'string' ? cause.data.detail : cause.data?.detail?.message || cause.message;
const count = value => value === null ? '未知' : value.toLocaleString();
const formatElapsed = value => value.toLocaleString(undefined, { maximumFractionDigits: 1 });
const formatDate = value => new Date(value * 1000).toLocaleString();

function invalidate(reason) {
  generation++;
  returnedKey.value = '';
  for (const controller of controllers.values()) controller.abort();
  controllers.clear(); groups.value = {}; submitted.value = false; submittedQuery = null; formError.value = ''; notice.value = reason;
}
watch([() => props.q, selectedSources, () => props.start, () => props.end], () => invalidate('搜索条件已改变，请重新提交查询。'), { deep: true, flush: 'sync' });
watch(() => props.account, () => invalidate('账号已改变，请重新提交查询。'), { flush: 'sync' });
watch(() => props.revision, () => invalidate('资料已恢复，原搜索结果已失效，请重新提交查询。'), { flush: 'sync' });

async function search() {
  invalidate('');
  const text = props.q.trim();
  if (!text) { formError.value = '请输入要查找的关键词。'; return; }
  if (text.split(/\s+/).length > 8) { formError.value = '每次最多搜索 8 个词，请减少空格分隔的关键词。'; return; }
  if (!props.account) { formError.value = '请选择资料账号。'; return; }
  if (!selectedSources.value.length) { formError.value = '请至少选择一个搜索来源。'; return; }
  const start = props.start ? Math.floor(new Date(`${props.start}T00:00:00`).getTime() / 1000) : null;
  const end = props.end ? Math.floor(new Date(`${props.end}T23:59:59`).getTime() / 1000) : null;
  if (start !== null && end !== null && start > end) { formError.value = '开始日期不能晚于结束日期。'; return; }
  submittedQuery = { account: props.account, q: text, ...(start === null ? {} : { start_time: start }), ...(end === null ? {} : { end_time: end }) };
  for (const source of selectedSources.value) groups.value[source] = { items: [], result: null, expanded: false, coverageOpen: false, loading: false, error: '', actionError: '', failedOffset: 0 };
  submitted.value = true;
  await Promise.all(selectedSources.value.map(source => loadSource(source, 0)));
}
async function loadSource(source, offset) {
  const token = generation, group = groups.value[source], { account, ...parameters } = submittedQuery;
  controllers.get(source)?.abort();
  const controller = new AbortController(); controllers.set(source, controller);
  const current = () => token === generation && controllers.get(source) === controller;
  group.loading = true; group.error = ''; group.failedOffset = offset;
  try {
    if (source === 'ocr' && selectedSources.value.includes('documents')) parameters.images_only = true;
    const result = await api.search(account, { ...parameters, source, offset, limit: 20 }, controller.signal);
    if (!current()) return;
    if (result?.account !== account || result.source !== source) throw new Error('搜索结果与当前账号或来源不匹配');
    if (offset && group.result.snapshotGeneration !== result.snapshotGeneration) throw new Error('资料快照已更换，请重新搜索。');
    if (offset && result.status !== 'ready') throw new Error(result.coverage.message);
    if (result.has_more && result.next_offset <= offset) throw new Error('搜索分页位置未前进。');
    if (offset) group.expanded = true;
    group.result = result;
    group.items = result.status === 'ready' ? (offset ? [...group.items, ...result.items] : result.items) : [];
  } catch (cause) {
    if (current() && !controller.signal.aborted) group.error = message(cause);
  } finally {
    if (current()) group.loading = false;
  }
}
async function openResult(source, item, row) {
  const token = generation, group = groups.value[source.id], account = submittedQuery.account;
  const snapshotGeneration = group.result.snapshotGeneration;
  const target = source.path === '/library' ? { account, item_id: item.library_item_id }
    : source.path === '/chat' ? { kind: 'source', origin: 'search', account, username: item.username, anchor: item.anchor, snapshotGeneration }
    : source.path === '/biz' ? { account, id: item.id, username: item.username, localId: item.local_id, articleIndex: item.article_index ?? 0, anchor: item.anchor || item.id, snapshotGeneration }
    : { account, id: item.id, username: item.username, localId: item.localId, serverId: item.serverId, snapshotGeneration };
  group.actionError = '';
  const data = { sources: selectedSources.value, filtersOpen: filtersOpen.value, groups: groups.value, query: submittedQuery };
  try {
    await open({ props, view: 'all', data, row, path: source.path, target });
  } catch (cause) {
    if (token === generation) group.actionError = message(cause);
  }
}
defineExpose({ search });
onUnmounted(() => {
  for (const group of Object.values(groups.value)) {
    if (group.loading) { group.loading = false; group.error = '离开时已停止查询，可单独重试。'; }
  }
  invalidate('');
});
</script>

<style scoped>
.search-meta, .search-coverage, .search-match { font-size: 12px; line-height: 1.7; color: var(--app-text-secondary); }
.search-sources input { accent-color: var(--app-accent); }
.search-button { min-height: 36px; padding: 7px 12px; border: 1px solid var(--app-border); border-radius: 7px; color: var(--app-text-primary); background: var(--app-surface-bg); font-size: 13px; white-space: nowrap; cursor: pointer; }
.search-button:hover:not(:disabled) { background: var(--app-surface-muted); }
.search-button:disabled { opacity: .55; cursor: default; }
.search-button:focus-visible, .search-sources input:focus-visible { outline: 2px solid var(--app-accent); outline-offset: 2px; }
.search-sources { display: flex; gap: 8px 22px; flex-wrap: wrap; padding: 0; margin: 20px 0 14px; border: 0; }
.search-sources legend { margin-bottom: 6px; font-size: 12px; color: var(--app-text-secondary); }
.search-sources label { display: flex; align-items: center; gap: 7px; min-height: 30px; font-size: 12px; }
.search-shortcuts { display:flex; flex-wrap:wrap; gap:6px; margin:6px 0 14px; }
.search-shortcuts button { font-size:13px; border-radius:7px; background:var(--app-surface-muted); padding:6px 10px; }
.search-shortcuts [aria-pressed=true] { background:var(--sidebar-rail-active-bg); color:var(--sidebar-rail-icon-active-color); font-weight:600; }
.search-link { color:var(--chat-accent); font-size:12px; padding:6px 0; }
.search-link:hover { text-decoration:underline; }
.search-result:hover { background:var(--app-surface-muted); }
.search-result.search-returned { background:var(--sidebar-rail-active-bg); }
.search-group-heading .search-link:first-of-type { margin-left:auto; }
.search-state { padding: 14px 0; font-size: 13px; color: var(--app-text-secondary); }
.search-error { font-size: 13px; color: var(--danger-color, #b91c1c); line-height: 1.7; overflow-wrap: anywhere; }
.search-group { border-top: 1px solid var(--app-border); padding: 10px 0; }
.search-group-heading { display: flex; align-items: center; gap: 6px 12px; flex-wrap: wrap; }
.search-group h2 { margin: 0; font-size: 17px; font-weight: 600; }
.search-coverage { margin: 8px 0 16px; overflow-wrap: anywhere; }
.search-coverage-warning { margin: 8px 0 12px; font-size: 13px; color: var(--app-text-primary); }
.search-extraction-counts { display: flex; flex-wrap: wrap; gap: 5px 18px; list-style: none; padding: 0; margin: 8px 0 16px; font-size: 12px; color: var(--app-text-secondary); font-variant-numeric: tabular-nums; }
.search-revoked { color: var(--app-text-primary); }
.search-result { display: flex; gap: 12px; align-items: center; padding: 8px 10px; border-radius:8px; content-visibility: auto; contain-intrinsic-size: auto 96px; }
.search-result-copy { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.search-result h3 { font-size: 14px; font-weight: 600; margin: 0 0 5px; }
.search-meta, .search-match { margin: 4px 0; }
.search-snippet { white-space: pre-line; line-height: 1.5; font-size: 13px; max-width: 76ch; }
.search-more { margin: 8px 12px; }
@container lookup (max-width: 420px) {
  .search-result { flex-direction: column; align-items: start; gap: 8px; }
}
</style>
