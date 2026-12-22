<template>
  <section class="attachment-browser" aria-label="附件浏览与处理">
    <div class="attachment-filters frosted-track" aria-label="附件筛选">
      <label>搜索位置<select v-model="filters.search_in"><option value="all">名称与已提取正文</option><option value="name">名称</option><option value="body">仅已提取正文</option></select></label>
      <label>类型<select v-model="filters.kind"><option value="all">全部附件</option><option value="file">文件</option><option value="image">图片</option><option value="video">视频</option><option value="voice">语音</option></select></label>
      <label>会话<select v-model="filters.username" :disabled="filtersLoading" :class="{ 'privacy-blur': privacyMode }"><option value="">全部会话</option><option v-for="row in choices.conversations" :key="row.value" :value="row.value">{{ row.label }}</option></select></label>
      <label>发送者<select v-model="filters.sender" :disabled="filtersLoading" :class="{ 'privacy-blur': privacyMode }"><option value="">全部发送者</option><option v-for="row in choices.senders" :key="row.value" :value="row.value">{{ row.label }}</option></select></label>
    </div>
    <div v-if="isVoiceMode" class="voice-filters frosted-track" aria-label="语音筛选">
      <label>最小时长（秒）<input v-model="filters.min_duration" type="number" min="0" step="1" placeholder="不限" /></label>
      <label>最大时长（秒）<input v-model="filters.max_duration" type="number" min="0" step="1" placeholder="不限" /></label>
      <label>本地转写<select v-model="filters.has_local_transcript"><option value="">全部语音</option><option value="true">仅已有本地转写</option><option value="false">仅未本地转写</option></select></label>
    </div>
    <p v-if="filterError" class="attachment-error" :class="{ 'privacy-blur': privacyMode }" role="alert">{{ filterError }} <button type="button" class="attachment-button key-glass key-glass-btn" @click="loadFilters">重试筛选选项</button></p>
    <p v-else-if="filterStatus === 'index_building'" role="status" class="attachment-meta">会话和发送者筛选项正在准备，重新查询时会更新。</p>
    <div class="attachment-summary">
      <p v-if="isVoiceMode">语音浏览、试听与多格式导出均在本机完成，不会自动调用语音模型。<template v-if="coverage && coverage.total_voices != null">{{ coverage.message }} 当前筛选范围内共 {{ coverage.total_voices }} 条语音，本地 ASR 转写 {{ coverage.local_transcribed }} 条，微信原生转写 {{ coverage.native_transcribed }} 条，未转写 {{ coverage.untranscribed }} 条。</template></p>
      <p v-else>文档解析和 OCR 均在本机完成，不调用在线模型。PDF 识别包含扫描页和内嵌图片。<template v-if="coverage">{{ coverage.message }} 当前筛选范围内共 {{ coverage.total_files }} 个文件、{{ coverage.total_images }} 张图片，完整提取 {{ coverage.complete }} 项，部分提取 {{ coverage.partial }} 项。</template></p>
      <div class="attachment-actions">
        <button
          type="button"
          class="attachment-button attachment-accel-pill key-glass key-glass-btn"
          :class="`is-${ocrAccelPill.tone}`"
          data-testid="attachment-accel-pill"
          :title="ocrAccelPill.title"
          @click="settingsDialog.openLocalAcceleration()"
        >
          <span class="accel-pill-dot" aria-hidden="true" />
          <span>{{ ocrAccelPill.label }}</span>
        </button>
        <template v-if="!isVoiceMode">
          <template v-if="!extracting">
            <button type="button" class="attachment-button key-glass key-glass-btn" :disabled="!extractable.length || loading" @click="extractFiles(extractable)">提取当前页文件正文</button>
            <button type="button" class="attachment-button key-glass key-glass-btn" :disabled="!ocrExtractable.length || loading" @click="extractFiles(ocrExtractable, true)">识别当前页图片与 PDF 文字</button>
          </template>
          <button v-else type="button" class="attachment-button key-glass key-glass-btn" :disabled="stopRequested" @click="stopRequested = true">{{ stopRequested ? '等待当前附件完成…' : `停止后续${extractionAction}` }}</button>
        </template>
      </div>
    </div>
    <p v-if="notice" role="status" class="attachment-notice" :class="{ 'privacy-blur': privacyMode }">{{ notice }}</p>
    <p v-if="error" role="alert" class="attachment-error" :class="{ 'privacy-blur': privacyMode }">{{ error }} <button type="button" class="attachment-button key-glass key-glass-btn" @click="loadPage(failedOffset)">重试本页</button></p>
    <p v-if="status === 'index_building'" role="status" class="attachment-state">附件索引正在准备，请稍后点击“查询附件”刷新。</p>
    <p v-else-if="status === 'index_error'" role="alert" class="attachment-error" :class="{ 'privacy-blur': privacyMode }">{{ indexError || '附件索引准备失败，请重新查询查看状态。' }}</p>
    <p v-else-if="loading && !items.length" role="status" class="attachment-state">正在读取附件…</p>
    <p v-else-if="needsSearch" class="attachment-state">搜索或筛选条件已改变，点击上方“查询附件”查看结果。</p>
    <p v-else-if="!items.length && !error" class="attachment-state">{{ isVoiceMode ? '当前条件下没有语音消息。仅已完成本地 ASR 或微信原生转写的语音可命中关键词搜索。' : '当前条件下没有附件。尚未提取或识别文字的附件不会命中正文搜索。' }}</p>
    <div v-if="items.length" class="attachment-actions archive-selection">
      <label><input type="checkbox" :checked="selection.length === items.length" :indeterminate="selection.length > 0 && selection.length < items.length"
        :disabled="loading" @change="selection = $event.target.checked ? items.map(key) : []"> 全选本页</label>
      <button v-if="isVoiceMode" type="button" class="attachment-button key-glass key-glass-btn" :disabled="loading || !selectedVoiceItems.length" @click="openVoiceExport(selectedVoiceItems)">批量导出音频（{{ selectedVoiceItems.length }}）</button>
      <button v-else type="button" class="attachment-button key-glass key-glass-btn" :disabled="loading || !selection.length" @click="archiveOpen = true">批量归档（{{ selection.length }}）</button>
    </div>
    <AttachmentArchive v-if="archiveOpen" :account="account" :items="items.filter(item => selection.includes(key(item)))"
      :snapshot="snapshotGeneration" :privacy-mode="privacyMode" @close="archiveOpen = false" />
    <VoiceBatchExport v-if="voiceExportOpen" :account="selectedAccount" :items="voiceExportItems"
      :snapshot="snapshotGeneration" :privacy-mode="privacyMode" @close="closeVoiceExport" />
    <section v-if="items.length" aria-label="附件查询结果" class="attachment-results">
      <article v-for="item in items" :key="key(item)" :data-search-key="key(item)" class="attachment-row bento-card" :class="{ 'search-returned': returnedKey === key(item) }">
        <input v-model="selection" class="select-attachment" type="checkbox" :value="key(item)" :disabled="loading"
          :aria-label="privacyMode ? '选择附件' : `选择 ${item.name} · ${item.conversation_name} · ${formatDate(item.create_time)}`">
        <div class="attachment-kind" aria-hidden="true"><FileTypeIcon v-if="item.kind === 'file'" :file-name="item.name" /><ImageIcon v-else-if="item.kind === 'image'" :size="30" /><Mic v-else-if="item.kind === 'voice'" :size="28" /><Film v-else :size="30" /></div>
        <div class="attachment-copy" :class="{ 'privacy-blur': privacyMode }">
          <h2>{{ item.name }}</h2>
          <p class="attachment-meta">{{ kindName(item.kind) }}<template v-if="item.kind === 'voice' && item.voice?.duration_seconds"> · {{ item.voice.duration_seconds }}秒</template><template v-if="item.size != null"> · {{ formatFileSize(item.size) }}</template> · {{ item.conversation_name || item.username }} · {{ item.sender_name || item.sender }} · <time>{{ formatDate(item.create_time) }}</time></p>
          <template v-if="item.kind === 'voice'">
            <div class="voice-provenance-row">
              <span v-if="item.voice?.has_local_transcript" class="voice-badge voice-badge--local" data-transcript-provenance="local_asr">本地 ASR · {{ item.voice.local_transcript?.model_label || item.voice.transcript_model_label || item.voice.transcript_model }}</span>
              <span v-if="item.voice?.has_native_transcript" class="voice-badge voice-badge--native" data-transcript-provenance="wechat_native">微信原生转写</span>
              <span v-if="!item.voice?.has_local_transcript && !item.voice?.has_native_transcript" class="voice-badge voice-badge--none" data-transcript-provenance="none">暂无转写</span>
            </div>
            <p v-if="item.voice?.local_transcript?.text" class="attachment-snippet"><strong>本地 ASR 转写（{{ item.voice.local_transcript.model_label || item.voice.local_transcript.model }}）</strong><br />{{ item.voice.local_transcript.text }}</p>
            <p v-if="item.voice?.native_transcript?.text" class="attachment-snippet"><strong>微信原生转写</strong><br />{{ item.voice.native_transcript.text }}</p>
          </template>
          <template v-else-if="item.kind === 'file' || item.kind === 'image'">
            <p class="attachment-extraction">{{ extractionLabel(item) }}<span v-if="item.extraction?.message"> · {{ item.extraction.message }}</span></p>
            <p v-if="item.extraction?.extraction_method === 'local_ocr'" class="attachment-meta attachment-ocr-meta">
              <span
                v-if="item.extraction.runtime"
                class="ocr-runtime-pill"
                :class="`is-${accelerationRuntimeBadge(item.extraction.runtime).tone}`"
                data-testid="ocr-runtime-pill"
                :title="accelerationRuntimeBadge(item.extraction.runtime).detail"
              >
                {{ accelerationRuntimeBadge(item.extraction.runtime).label }}
              </span>
              <span>本地 OCR · {{ item.extraction.runtime ? accelerationRuntimeText(item.extraction.runtime) : '此历史结果未记录运行设备' }} · 请核对原图</span>
            </p>
            <p v-if="item.extraction?.text_excerpt" class="attachment-snippet"><strong>{{ item.extraction.extraction_method === 'local_ocr' ? '识别文字摘录' : '正文摘录' }}（已提取 {{ item.extraction.text_characters }} 字）</strong><br />{{ item.extraction.text_excerpt }}</p>
          </template>
          <p v-if="rowErrors[key(item)]" class="attachment-error" role="alert">{{ rowErrors[key(item)] }}</p>
        </div>
        <div class="attachment-actions">
          <template v-if="item.kind === 'voice'">
            <button type="button" class="attachment-button key-glass key-glass-btn" :disabled="loading" :aria-expanded="playingVoiceKey === key(item)" @click="toggleVoicePlayer(item)">{{ playingVoiceKey === key(item) ? '收起播放' : '试听' }}</button>
            <button type="button" class="attachment-button key-glass key-glass-btn" :disabled="loading" @click="openVoiceExport([item])">导出音频</button>
            <button type="button" class="attachment-button key-glass key-glass-btn" data-search-open :disabled="loading" @click="locate(item, $event.currentTarget.closest('article'))">原消息</button>
          </template>
          <template v-else>
            <button v-if="item.kind !== 'file'" type="button" class="attachment-button key-glass key-glass-btn" :disabled="loading" @click="openPreview(item, $event.currentTarget)">预览</button>
            <button type="button" class="attachment-button key-glass key-glass-btn" :disabled="loading || downloading === key(item)" @click="download(item)">{{ downloading === key(item) ? '正在下载…' : '下载' }}</button>
            <button type="button" class="attachment-button key-glass key-glass-btn" data-search-open :disabled="loading" @click="locate(item, $event.currentTarget.closest('article'))">原消息</button>
            <button type="button" class="attachment-button key-glass key-glass-btn" :disabled="loading" @click="saveItem(item)">加入资料夹</button>
            <button v-if="supportsDocumentText(item)" type="button" class="attachment-button key-glass key-glass-btn" :disabled="loading || extracting" @click="extractFiles([item], false, true)">提取正文</button>
            <button v-if="supportsOcr(item)" type="button" class="attachment-button key-glass key-glass-btn" :disabled="loading || extracting" @click="extractFiles([item], true, true)">{{ item.kind === 'file' && /\.pdf$/i.test(item.name) ? '识别 PDF 图片文字' : '识别图片文字' }}</button>
            <button v-if="item.extraction?.text_characters > 0" type="button" class="attachment-button key-glass key-glass-btn" :disabled="loading || extracting || (textLoading && textItem && key(textItem) === key(item))" :aria-expanded="!!textItem && key(textItem) === key(item)" @click="openText(item)">查看全文</button>
          </template>
        </div>
        <div v-if="item.kind === 'voice' && playingVoiceKey === key(item)" class="voice-inline-player" aria-label="语音在线试听">
          <audio controls preload="metadata" :src="api.voiceAudioUrl(selectedAccount, item)" @error="rowErrors[key(item)] = '语音无法试听。请检查本地语音数据库是否存在该条语音，或尝试导出查看具体错误。'" />
        </div>
        <section v-if="textItem && key(textItem) === key(item)" class="attachment-fulltext" aria-label="附件提取全文">
          <div class="attachment-actions">
            <template v-if="textResult">
              <button type="button" class="attachment-button key-glass key-glass-btn" :disabled="copyingText || !textResult.text" @click="copyText">{{ copyingText ? '正在复制…' : '复制全文' }}</button>
              <button type="button" class="attachment-button key-glass key-glass-btn" :disabled="!textResult.text" @click="exportText">导出 TXT</button>
              <button type="button" class="attachment-button key-glass key-glass-btn" :disabled="!textResult.complete || !textResult.text" @click="saveText">{{ textResult.extraction_method === 'local_ocr' ? '保存识别文字到资料夹' : '保存提取文字到资料夹' }}</button>
            </template>
            <button v-if="textError && !textResult && !textLoading" type="button" class="attachment-button key-glass key-glass-btn" @click="openText(item)">重试读取全文</button>
            <button type="button" class="attachment-button key-glass key-glass-btn" @click="closeText">关闭全文</button>
          </div>
          <p v-if="textLoading" class="attachment-meta" role="status">正在读取已提取的全文…</p>
          <template v-if="textResult">
            <p class="attachment-meta">{{ textResult.extraction_method === 'local_ocr' ? '本地OCR识别文字 · 请核对原图' : '本地文档提取文字' }}<span v-if="!textResult.complete"> · 部分结果，可复制或导出；完整提取后才能保存到资料夹。</span></p>
            <p v-if="textResult.extraction_method === 'local_ocr'" class="attachment-meta">运行设备：{{ textResult.runtime ? accelerationRuntimeText(textResult.runtime) : '此历史结果未记录运行设备' }}</p>
            <pre :class="{ 'privacy-blur': privacyMode }">{{ textResult.text }}</pre>
          </template>
          <p v-if="textError" class="attachment-error" :class="{ 'privacy-blur': privacyMode }" role="alert">{{ textError }}</p>
          <p v-if="textNotice" class="attachment-meta" role="status">{{ textNotice }}</p>
        </section>
      </article>
    </section>
    <div v-if="items.length" class="attachment-pagination"><button type="button" class="attachment-button key-glass key-glass-btn" :disabled="loading || offset === 0" @click="loadPage(Math.max(0, offset - PAGE_SIZE))">上一页</button><span>第 {{ Math.floor(offset / PAGE_SIZE) + 1 }} 页 · {{ items.length }} 项</span><button type="button" class="attachment-button key-glass key-glass-btn" :disabled="loading || !hasMore" @click="loadPage(nextOffset)">下一页</button></div>
    <Teleport to="body">
      <dialog v-if="preview" ref="previewSection" class="attachment-preview glass-modal-panel" aria-label="附件预览" @cancel.prevent="closePreview" @keydown.esc.stop.prevent="closePreview" @click="onPreviewBackdrop">
        <div class="attachment-preview-heading"><h2 :class="{ 'privacy-blur': privacyMode }">{{ preview.name }}</h2><button type="button" class="attachment-button key-glass key-glass-btn" autofocus @click="closePreview">关闭预览</button></div>
        <p v-if="preview.kind === 'image'" class="attachment-meta">预览使用本机当前可读取的图片，可能是缩略图，不保证原图。</p>
        <p v-if="previewError" class="attachment-error" role="alert">{{ previewError }}</p>
        <img v-if="preview.kind === 'image'" :key="key(preview)" :class="{ 'privacy-blur': privacyMode }" :src="api.contentUrl(selectedAccount, preview)" :alt="preview.name" @error="previewError = '图片无法预览。若尚未下载，请先在电脑版微信中打开并下载，再重试；若已下载仍无法预览，请点击“下载”查看具体错误。'" />
        <video v-else :key="key(preview)" :class="{ 'privacy-blur': privacyMode }" :src="api.contentUrl(selectedAccount, preview)" controls preload="metadata" @error="previewError = '视频无法预览。若尚未下载，请先在电脑版微信中打开并下载，再重试；若已下载仍无法预览，请点击“下载”查看具体错误。浏览器也可能不支持此视频编码，下载成功后可用本地播放器打开。'" />
      </dialog>
    </Teleport>
    <LibrarySaveDialog v-if="itemToSave" :open="true" :account="selectedAccount" :item="itemToSave" @close="itemToSave = null" @saved="onSaved" />
  </section>
</template>

<script setup>
import { computed, nextTick, onUnmounted, ref, watch } from 'vue';
import { storeToRefs } from 'pinia';
import { useSearchVisit } from '~/composables/useSearchVisit';
import { Image as ImageIcon, Film, Mic } from '@lucide/vue';
import FileTypeIcon from '~/components/chat/FileTypeIcon.vue';
import AttachmentArchive from './AttachmentArchive.vue';
import VoiceBatchExport from './VoiceBatchExport.vue';
import { defineNamedAsyncComponent } from '~/utils/asyncComponent';
import { useAttachmentsApi } from '~/composables/useAttachmentsApi';

const LibrarySaveDialog = defineNamedAsyncComponent('LibrarySaveDialog', () => import('~/components/library/LibrarySaveDialog.vue'));
import { useDesktopSuspended } from '~/composables/useDesktopSuspended';
import { useSettingsDialog } from '~/composables/useSettingsDialog';
import {
  accelerationRuntimeBadge,
  accelerationRuntimeText,
  formatDurationMs,
  summarizeAccelerationStatus,
  useLocalAccelerationApi,
} from '~/composables/useLocalAccelerationApi';
import { usePrivacyStore } from '~/stores/privacy';
import { formatFileSize } from '~/lib/chat/formatters';
import { saveAttachmentDownload } from '~/utils/attachmentDownload';

const props = defineProps({ account: { type: String, required: true }, q: { type: String, default: '' }, start: { type: String, default: '' }, end: { type: String, default: '' }, revision: { type: Number, default: 0 }, embedded: Boolean, restored: Object, initialKind: { type: String, default: '' } });
const selectedAccount = computed(() => props.account);
const selection = ref([]), archiveOpen = ref(false);
const voiceExportOpen = ref(false), voiceExportItems = ref([]), playingVoiceKey = ref('');
const { privacyMode } = storeToRefs(usePrivacyStore());
const suspended = useDesktopSuspended();
const api = useAttachmentsApi();
const settingsDialog = useSettingsDialog();
const { open } = useSearchVisit();
const returnedKey = ref(''), snapshotGeneration = ref('');
const PAGE_SIZE = 40;
const defaults = () => ({ search_in: 'all', kind: props.initialKind === 'voice' ? 'voice' : 'file', username: '', sender: '', min_duration: '', max_duration: '', has_local_transcript: '' });
const filters = ref(defaults()), choices = ref({ conversations: [], senders: [] });
const items = ref([]), coverage = ref(null), error = ref(''), filterError = ref(''), notice = ref('');
const loading = ref(false), filtersLoading = ref(false), filterStatus = ref(''), needsSearch = ref(false), status = ref(''), indexError = ref('');
const offset = ref(0), nextOffset = ref(0), failedOffset = ref(0), hasMore = ref(false), rowErrors = ref({});
const preview = ref(null), previewError = ref(''), itemToSave = ref(null), downloading = ref('');
const textItem = ref(null), textResult = ref(null), textLoading = ref(false), textError = ref(''), textNotice = ref(''), copyingText = ref(false);
const previewSection = ref(null);
const extracting = ref(false), stopRequested = ref(false), extractionAction = ref('提取');
const accelSnapshot = ref(settingsDialog?.getAccelerationSnapshot?.(selectedAccount.value) || null), accelError = ref('');
let accelRequestId = 0, accelController = null, accelLoadedAccount = '';
function abortAccelerationRequest() {
  accelController?.abort();
  accelController = null;
}
async function refreshAcceleration() {
  if (typeof useAiApi !== 'function' || suspended?.value) return;
  abortAccelerationRequest();
  const token = ++accelRequestId;
  const current = selectedAccount.value;
  if (!current) return;
  const controller = typeof AbortController === 'function' ? new AbortController() : null;
  accelController = controller;
  try {
    const result = await useLocalAccelerationApi().status(current, controller ? { signal: controller.signal } : {});
    if (token !== accelRequestId) return;
    accelSnapshot.value = result;
    accelLoadedAccount = current;
    settingsDialog?.setAccelerationSnapshot?.(current, result);
    accelError.value = '';
  } catch (e) {
    if (e?.aborted || e?.name === 'AbortError' || controller?.signal?.aborted) return;
    if (token !== accelRequestId) return;
    accelLoadedAccount = current;
    accelError.value = e?.message || '加速状态读取失败';
  } finally {
    if (accelController === controller) accelController = null;
  }
}
function ensureAccelerationLoaded() {
  const current = selectedAccount.value;
  if (!current || suspended?.value) return;
  const cached = settingsDialog?.getAccelerationSnapshot?.(current) || null;
  if (cached) {
    accelSnapshot.value = cached;
    accelLoadedAccount = current;
    accelError.value = '';
    return;
  }
  if (accelLoadedAccount === current && (accelSnapshot.value || accelError.value)) return;
  void refreshAcceleration();
}
const ocrAccelPill = computed(() => {
  if (accelError.value) {
    return { tone: 'error', label: '本地加速 · 读取失败', title: `读取本地加速状态失败：${accelError.value}（点击管理）` };
  }
  const summary = summarizeAccelerationStatus(accelSnapshot.value, { featureId: 'ocr' });
  if (!summary) {
    return { tone: 'muted', label: '本地加速', title: '点击查看或管理本地硬件加速' };
  }
  if (extracting.value && extractionAction.value === '识别' && summary.tone === 'gpu') {
    return { tone: 'gpu', label: `GPU 识别中 · ${summary.gpuName || '显卡'}`, title: `${summary.title} · ${summary.detail}` };
  }
  return { tone: summary.tone, label: summary.pill, title: `${summary.title} · ${summary.detail}（点击管理）` };
});
if (settingsDialog?.accelerationSnapshot) {
  watch(settingsDialog.accelerationSnapshot, (entry) => {
    if (entry && entry.account === String(selectedAccount.value || '') && entry.data) {
      accelSnapshot.value = entry.data;
      accelLoadedAccount = String(selectedAccount.value || '');
      accelError.value = '';
    }
  });
}
watch(selectedAccount, (next) => {
  abortAccelerationRequest();
  accelLoadedAccount = '';
  const cached = settingsDialog?.getAccelerationSnapshot?.(next) || null;
  accelSnapshot.value = cached;
  accelError.value = '';
  if (cached) accelLoadedAccount = String(next || '');
}, { immediate: true });
if (settingsDialog?.accelerationOpen) {
  watch(settingsDialog.accelerationOpen, (open, previous) => {
    if (previous && !open) void refreshAcceleration();
  });
}
let generation = 0, filterGeneration = 0, previewTrigger, syncingKindScope = false;
let inFlightFilterKey = '', scopeLoadedFilterKey = '';
let listController, filterController, extractionController, downloadController, textController;
const currentFilterKey = () => `${selectedAccount.value || ''}:${props.revision}:${filters.value.kind === 'voice' ? 'voice' : 'all'}`;
const key = (item) => `${item.username}:${item.id}`;
const isLockedError = (e) => e?.status === 423 || e?.statusCode === 423 || e?.response?.status === 423 || e?.data?.code === 'APP_LOCK_LOCKED';
const message = (e) => typeof e.data?.detail === 'string' ? e.data.detail : e.data?.detail?.detail || e.data?.detail?.message || e.message;
const kindName = (kind) => ({ file: '文件', image: '图片', video: '视频', voice: '语音' })[kind];
const isVoiceMode = computed(() => filters.value.kind === 'voice');
const selectedVoiceItems = computed(() => items.value.filter((item) => item.kind === 'voice' && selection.value.includes(key(item))));
const extractionLabel = (item) => item.extraction?.extraction_method === 'local_ocr' || item.kind === 'image'
  ? ({ complete: '文字已识别', partial: '文字部分识别', unsupported: '格式不支持', no_text: '未识别出文字' })[item.extraction?.status] || '文字未识别'
  : ({ not_extracted: '正文未提取', complete: '正文已提取', partial: '正文部分提取', unsupported: '格式不支持', no_text: '没有可提取正文' })[item.extraction?.status] || '正文未提取';
const formattedDateCache = new Map();
const formatDate = (value) => {
  const cached = formattedDateCache.get(value);
  if (cached !== undefined) return cached;
  const text = new Date(value * 1000).toLocaleString();
  if (formattedDateCache.size >= 2000) formattedDateCache.clear();
  formattedDateCache.set(value, text);
  return text;
};
const supportsDocumentText = (item) => item.kind === 'file' && /\.(txt|md|csv|pdf|docx|xlsx|pptx)$/i.test(item.name);
const extractable = computed(() => items.value.filter((item) => supportsDocumentText(item) && !['complete', 'unsupported', 'no_text'].includes(item.extraction?.status)));
const supportsOcr = (item) => item.kind === 'image' || (item.kind === 'file' && /\.(pdf|png|jpe?g|webp|bmp|tiff?)$/i.test(item.name));
const ocrExtractable = computed(() => items.value.filter((item) => supportsOcr(item) && item.extraction?.extraction_method !== 'local_ocr'));
function closeVoiceExport() {
  voiceExportOpen.value = false;
  voiceExportItems.value = [];
}
function openVoiceExport(targets) {
  if (!targets?.length || suspended?.value) return;
  voiceExportItems.value = [...targets];
  voiceExportOpen.value = true;
}
function toggleVoicePlayer(item) {
  if (suspended?.value) return;
  const k = key(item);
  delete rowErrors.value[k];
  playingVoiceKey.value = playingVoiceKey.value === k ? '' : k;
}
function invalidate() {
  generation++;
  archiveOpen.value = false; closeVoiceExport(); playingVoiceKey.value = ''; selection.value = [];
  listController?.abort(); extractionController?.abort(); downloadController?.abort();
  closeText();
  loading.value = false; extracting.value = false; stopRequested.value = false; downloading.value = '';
  closePreview(); itemToSave.value = null; notice.value = ''; rowErrors.value = {};
}
function clearResults() {
  returnedKey.value = ''; snapshotGeneration.value = '';
  invalidate(); items.value = []; coverage.value = null; status.value = ''; error.value = ''; indexError.value = '';
  offset.value = 0; nextOffset.value = 0; failedOffset.value = 0; hasMore.value = false; needsSearch.value = true;
}
watch(() => Boolean(suspended?.value), (locked) => {
  if (locked) {
    accelRequestId++;
    abortAccelerationRequest();
    accelError.value = '';
    clearResults();
    filterGeneration++;
    inFlightFilterKey = '';
    scopeLoadedFilterKey = '';
    filterController?.abort();
    choices.value = { conversations: [], senders: [] };
    filterError.value = '';
    filterStatus.value = '';
    filtersLoading.value = false;
  }
}, { flush: 'sync' });
watch(filters, clearResults, { deep: true, flush: 'sync' });
watch(() => filters.value.kind === 'voice', (nowVoice, prevVoice) => {
  if (syncingKindScope || nowVoice === prevVoice) return;
  filters.value.username = '';
  filters.value.sender = '';
  scopeLoadedFilterKey = '';
  choices.value = { conversations: [], senders: [] };
  filterError.value = '';
  filterStatus.value = '';
  if (selectedAccount.value && !suspended?.value) loadFilters({ fromScopeSwitch: true });
}, { flush: 'sync' });
watch(() => [props.q, props.start, props.end], clearResults, { flush: 'sync' });
watch(() => props.initialKind, (nextKind) => {
  if (nextKind === 'voice' && filters.value.kind !== 'voice') {
    syncingKindScope = true;
    try { filters.value.kind = 'voice'; filters.value.username = ''; filters.value.sender = ''; }
    finally { syncingKindScope = false; }
    if (selectedAccount.value && !suspended?.value) search();
  }
});
watch(() => [props.account, props.revision], ([account], previous) => {
  if (!previous && props.restored) {
    const page = props.restored.data;
    syncingKindScope = true;
    try { filters.value = { ...defaults(), ...page.filters }; }
    finally { syncingKindScope = false; }
    choices.value = page.choices; filterError.value = page.filterError;
    items.value = page.items; coverage.value = page.coverage; status.value = 'success'; needsSearch.value = false;
    offset.value = page.offset; nextOffset.value = page.nextOffset; hasMore.value = page.hasMore;
    returnedKey.value = props.restored.key; snapshotGeneration.value = page.snapshotGeneration;
    if (account && !suspended?.value) ensureAccelerationLoaded();
    return;
  }
  clearResults(); filterGeneration++; inFlightFilterKey = ''; scopeLoadedFilterKey = ''; filterController?.abort(); choices.value = { conversations: [], senders: [] }; filterError.value = ''; filterStatus.value = ''; filtersLoading.value = false;
  if (!previous || account !== previous[0]) {
    syncingKindScope = true;
    try { filters.value = defaults(); }
    finally { syncingKindScope = false; }
  }
  if (account && !suspended?.value) {
    const initialLoad = search();
    void Promise.resolve(initialLoad).finally(() => {
      if (selectedAccount.value === account && !suspended?.value) ensureAccelerationLoaded();
    });
  }
}, { immediate: true, flush: 'sync' });
async function loadFilters({ fromScopeSwitch = false } = {}) {
  const account = selectedAccount.value;
  if (!account || suspended?.value) return;
  const requestKey = currentFilterKey();
  if (filtersLoading.value && inFlightFilterKey === requestKey) return;
  filterController?.abort(); filterController = new AbortController();
  const token = ++filterGeneration;
  inFlightFilterKey = requestKey;
  scopeLoadedFilterKey = '';
  filtersLoading.value = true; filterError.value = '';
  try {
    const result = filters.value.kind === 'voice'
      ? await api.filters(account, filterController.signal, 'voice')
      : await api.filters(account, filterController.signal);
    if (token !== filterGeneration || suspended?.value) return;
    filterStatus.value = result.status;
    if (result.status === 'index_error') filterError.value = result.message || result.index?.build?.error || '筛选项索引准备失败，请重试。';
    else {
      choices.value = result;
      if (fromScopeSwitch && result.status === 'success') scopeLoadedFilterKey = requestKey;
    }
  }
  catch (e) {
    if (token === filterGeneration && !filterController.signal.aborted && !suspended?.value) {
      if (isLockedError(e)) {
        choices.value = { conversations: [], senders: [] };
        filterStatus.value = '';
      }
      filterError.value = message(e);
    }
  }
  finally {
    if (token === filterGeneration) {
      filtersLoading.value = false;
      inFlightFilterKey = '';
    }
  }
}
function parseDurationBound(raw, label) {
  const text = String(raw ?? '').trim();
  if (!text) return null;
  if (!/^\d+$/.test(text)) throw new Error(`${label}必须为非负整数（秒）。`);
  return Number.parseInt(text, 10);
}
function query() {
  const values = filters.value;
  const start = props.start ? Math.floor(new Date(`${props.start}T00:00:00`).getTime() / 1000) : null;
  const end = props.end ? Math.floor(new Date(`${props.end}T23:59:59`).getTime() / 1000) : null;
  if (start !== null && end !== null && start > end) throw new Error('开始日期不能晚于结束日期。');
  const params = { q: props.q.trim(), search_in: values.search_in, kind: values.kind, username: values.username, sender: values.sender, ...(start === null ? {} : { start_time: start }), ...(end === null ? {} : { end_time: end }) };
  if (values.kind === 'voice') {
    const minDuration = parseDurationBound(values.min_duration, '最小时长');
    const maxDuration = parseDurationBound(values.max_duration, '最大时长');
    if (minDuration !== null && maxDuration !== null && minDuration > maxDuration) throw new Error('最小时长不能大于最大时长。');
    if (minDuration !== null) params.min_duration = minDuration;
    if (maxDuration !== null) params.max_duration = maxDuration;
    if (values.has_local_transcript === 'true') params.has_local_transcript = true;
    else if (values.has_local_transcript === 'false') params.has_local_transcript = false;
  }
  return params;
}
function search() {
  const requestKey = currentFilterKey();
  if (scopeLoadedFilterKey === requestKey && filterStatus.value === 'success' && !filterError.value) {
    scopeLoadedFilterKey = '';
  } else if (!(filtersLoading.value && inFlightFilterKey === requestKey)) {
    loadFilters();
  }
  return loadPage(0, null);
}
async function loadPage(pageOffset, previousSnapshot = snapshotGeneration.value) {
  invalidate();
  const token = generation, account = selectedAccount.value;
  if (!account || suspended?.value) return;
  const controller = new AbortController(); listController = controller;
  error.value = ''; status.value = ''; failedOffset.value = pageOffset; loading.value = true; needsSearch.value = false;
  try {
    const result = await api.list(account, { ...query(), offset: pageOffset, limit: PAGE_SIZE }, controller.signal);
    if (token !== generation || suspended?.value) return;
    if (result.account !== account) throw new Error('附件列表与当前账号不匹配');
    if (previousSnapshot && previousSnapshot !== result.snapshotGeneration) throw new Error('资料快照已更换，请重新查询附件。');
    returnedKey.value = ''; snapshotGeneration.value = result.snapshotGeneration;
    items.value = result.items; coverage.value = result.coverage; status.value = result.status;
    indexError.value = result.message || result.index?.build?.error || ''; offset.value = pageOffset; nextOffset.value = result.next_offset; hasMore.value = result.has_more;
  } catch (e) {
    if (token === generation && !controller.signal.aborted && !suspended?.value) {
      if (isLockedError(e)) {
        clearResults();
        needsSearch.value = false;
      }
      error.value = message(e);
    }
  }
  finally { if (token === generation) loading.value = false; }
}
async function openPreview(item, trigger) {
  const token = generation;
  previewTrigger = trigger; previewError.value = ''; preview.value = item;
  await nextTick();
  if (token !== generation || preview.value !== item) return;
  previewSection.value.showModal();
}
function closePreview() {
  previewSection.value?.close(); preview.value = null; previewError.value = '';
  if (previewTrigger?.isConnected) previewTrigger.focus({ preventScroll: true });
  previewTrigger = null;
}
function onPreviewBackdrop(event) {
  if (event.target !== previewSection.value) return;
  const rect = previewSection.value.getBoundingClientRect();
  if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) closePreview();
}
function saveItem(item) { itemToSave.value = { kind: 'attachment', source: { username: item.username, anchor: item.id }, title: item.name }; }
function onSaved() { notice.value = itemToSave.value.kind === 'extracted_text' ? '文字及出处已保存到本地资料夹。' : '附件副本已保存到本地资料夹。'; itemToSave.value = null; }
function closeText() {
  textController?.abort(); textItem.value = null; textResult.value = null; textLoading.value = false;
  textError.value = ''; textNotice.value = ''; copyingText.value = false;
}
async function openText(item) {
  closeText();
  const controller = new AbortController(); textController = controller;
  const token = generation, account = selectedAccount.value;
  textItem.value = item; textLoading.value = true;
  try {
    const result = await api.text(account, { username: item.username, anchor: item.id }, controller.signal);
    if (token !== generation || controller.signal.aborted) return;
    textResult.value = result;
  } catch (e) { if (token === generation && !controller.signal.aborted) textError.value = message(e); }
  finally { if (token === generation && !controller.signal.aborted) textLoading.value = false; }
}
async function copyText() {
  const token = generation, controller = textController;
  textError.value = ''; textNotice.value = ''; copyingText.value = true;
  try {
    if (!navigator.clipboard?.writeText) throw new Error('当前浏览器无法使用剪贴板，请手动选择全文复制或导出 TXT。');
    await navigator.clipboard.writeText(textResult.value.text);
    if (token === generation && !controller.signal.aborted) textNotice.value = '全文已复制。';
  } catch (e) { if (token === generation && !controller.signal.aborted) textError.value = message(e); }
  finally { if (token === generation && !controller.signal.aborted) copyingText.value = false; }
}
function exportText() {
  textError.value = ''; textNotice.value = '';
  try { saveAttachmentDownload({ blob: new Blob([textResult.value.text], { type: 'text/plain;charset=utf-8' }), filename: `${textItem.value.name}.txt`.replace(/[<>:"/\\|?*\x00-\x1f]/g, '_') }); }
  catch (e) { textError.value = message(e); }
}
function saveText() {
  const item = textItem.value;
  itemToSave.value = { kind: 'extracted_text', source: { username: item.username, anchor: item.id }, cache_token: textResult.value.cache_token,
    title: `${item.name} · ${textResult.value.extraction_method === 'local_ocr' ? '识别文字' : '提取文字'}` };
}
async function download(item) {
  downloadController?.abort(); const controller = new AbortController(); downloadController = controller;
  const token = generation, account = selectedAccount.value; downloading.value = key(item); delete rowErrors.value[key(item)];
  try {
    const response = await api.download(account, item, controller.signal);
    if (token !== generation || controller.signal.aborted) return;
    saveAttachmentDownload(response);
  } catch (e) { if (token === generation && !controller.signal.aborted) rowErrors.value[key(item)] = message(e); }
  finally { if (token === generation && downloadController === controller) downloading.value = ''; }
}
async function locate(item, row) {
  const token = generation;
  const target = { kind: 'source', origin: 'search', account: selectedAccount.value, username: item.username, anchor: item.id, snapshotGeneration: snapshotGeneration.value };
  const data = { filters: filters.value, choices: choices.value, filterError: filterError.value,
    items: items.value, coverage: coverage.value, offset: offset.value, nextOffset: nextOffset.value,
    hasMore: hasMore.value, snapshotGeneration: snapshotGeneration.value };
  try { await open({ props, view: 'attachments', data, row, path: '/chat', target }); }
  catch (e) { if (token === generation) rowErrors.value[key(item)] = message(e); }
}
async function extractFiles(files, ocr = false, showText = false) {
  const targets = [...files], token = generation, account = selectedAccount.value;
  if (textItem.value && targets.some(item => key(item) === key(textItem.value))) closeText();
  const controller = new AbortController(); extractionController = controller;
  extracting.value = true; stopRequested.value = false; extractionAction.value = ocr ? '识别' : '提取';
  const batchStarted = typeof performance !== 'undefined' ? performance.now() : Date.now();
  let completed = 0, failed = 0;
  try {
    for (const item of targets) {
      if (stopRequested.value || token !== generation) break;
      notice.value = `正在${extractionAction.value} ${completed + failed + 1} / ${targets.length}：${item.name}`;
      delete rowErrors.value[key(item)];
      try {
        const result = await api.extract(account, { username: item.username, anchor: item.id, ...(ocr ? { ocr: true } : {}) }, controller.signal);
        if (token !== generation) return;
        item.extraction = result; completed++;
        if (showText && result.text_characters > 0) await openText(item);
      } catch (e) {
        if (token !== generation || controller.signal.aborted) return;
        rowErrors.value[key(item)] = message(e); failed++;
      }
    }
    if (token === generation) {
      const elapsedMs = (typeof performance !== 'undefined' ? performance.now() : Date.now()) - batchStarted;
      const elapsedNote = ocr && completed > 0 ? `，共耗时 ${formatDurationMs(elapsedMs)}` : '';
      notice.value = `${stopRequested.value ? `已停止后续${extractionAction.value}。` : `${extractionAction.value}结束。`}处理 ${completed} 项，失败 ${failed} 项${elapsedNote}。重新查询可更新正文搜索结果。`;
    }
  } finally { if (token === generation) extracting.value = false; }
}
defineExpose({ search });
onUnmounted(() => { accelRequestId++; abortAccelerationRequest(); invalidate(); filterGeneration++; inFlightFilterKey = ''; scopeLoadedFilterKey = ''; filterController?.abort(); });
</script>

<style scoped>
/* v4 glass: frosted filter tracks, bento result rows, key-glass actions. */
.attachment-browser {
  --attachment-hairline: color-mix(in srgb, var(--txt-3) 18%, transparent);
  --attachment-danger: #b42318;
  min-width: 0;
  color: var(--txt-1);
}
html[data-theme='dark'] .attachment-browser,
html[data-theme='dark'] .attachment-preview {
  --attachment-danger: #ff9b9b;
}

/* Keep sheen/grain pseudo layers under button text. */
.key-glass {
  isolation: isolate;
}
.key-glass::before,
.key-glass::after {
  z-index: -1;
}

.attachment-summary, .attachment-meta, .attachment-extraction, .attachment-pagination { color: var(--txt-2); font-size: 13px; }
.attachment-filters,
.voice-filters { display: flex; align-items: end; flex-wrap: wrap; gap: 12px; padding: 12px 14px 14px; border-radius: 18px; }
.attachment-filters { margin-bottom: 4px; }
.voice-filters { margin-top: 8px; }
.attachment-filters label { display: grid; gap: 6px; font-size: 12px; color: var(--txt-2); min-width: 0; flex: 1 1 150px; }
.voice-filters label { display: grid; gap: 6px; font-size: 12px; color: var(--txt-2); min-width: 0; flex: 0 1 180px; }
.attachment-filters select,
.voice-filters input,
.voice-filters select { width: 100%; min-width: 0; height: 36px; padding: 6px 12px; border: 1px solid var(--bento-border); border-radius: 999px; color: var(--txt-1); background: var(--bento-bg); }
.voice-filters input::placeholder { color: var(--txt-3); }
.voice-provenance-row { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 6px; }
.voice-badge { display: inline-flex; align-items: center; padding: 2px 9px; border-radius: 999px; font-size: 12px; border: 1px solid var(--attachment-hairline); color: var(--txt-2); background: var(--track-bg); }
.voice-badge--local { border-color: color-mix(in srgb, var(--accent) 45%, transparent); color: var(--accent); background: color-mix(in srgb, var(--accent) 12%, transparent); font-weight: 600; }
.voice-badge--native { border-color: color-mix(in srgb, var(--ai-accent) 45%, transparent); color: var(--txt-1); background: color-mix(in srgb, var(--ai-accent) 12%, transparent); }
.voice-inline-player { grid-column: 2 / -1; margin-top: 6px; }
.voice-inline-player audio { width: min(460px, 100%); height: 36px; }
.attachment-button { border-radius: 999px; padding: 6px 13px; font-size: 13px; white-space: nowrap; color: var(--txt-1); }
.attachment-accel-pill { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; }
.accel-pill-dot { width: 7px; height: 7px; border-radius: 999px; flex: none; background: var(--txt-3); }
.attachment-accel-pill.is-gpu { color: #078a45; border-color: color-mix(in srgb, #07b75b 35%, transparent); }
.attachment-accel-pill.is-gpu .accel-pill-dot { background: #07b75b; box-shadow: 0 0 0 3px color-mix(in srgb, #07b75b 20%, transparent); }
.attachment-accel-pill.is-attention .accel-pill-dot,
.attachment-accel-pill.is-active .accel-pill-dot,
.attachment-accel-pill.is-warning .accel-pill-dot { background: #d97706; }
.attachment-accel-pill.is-error { color: var(--attachment-danger); }
.attachment-accel-pill.is-error .accel-pill-dot { background: var(--attachment-danger); }
.attachment-ocr-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.ocr-runtime-pill { display: inline-flex; align-items: center; padding: 1px 8px; border-radius: 999px; font-size: 11px; font-weight: 600; font-variant-numeric: tabular-nums; border: 1px solid var(--attachment-hairline); background: var(--track-bg); color: var(--txt-2); }
.ocr-runtime-pill.is-gpu { color: #078a45; border-color: color-mix(in srgb, #07b75b 32%, transparent); background: color-mix(in srgb, #07b75b 12%, transparent); }
.ocr-runtime-pill.is-fallback { color: #b45309; border-color: rgba(245, 158, 11, 0.35); background: rgba(245, 158, 11, 0.14); }
html[data-theme='dark'] .attachment-accel-pill.is-gpu,
html[data-theme='dark'] .ocr-runtime-pill.is-gpu { color: #64d49c; }
html[data-theme='dark'] .ocr-runtime-pill.is-fallback { color: #fbbf24; }
.attachment-button:disabled { opacity: .5; cursor: not-allowed; transform: none; }
.attachment-filters :focus-visible, .voice-filters :focus-visible, .attachment-button:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.attachment-summary { display: flex; align-items: center; justify-content: space-between; gap: 14px; padding: 16px 0; }
.attachment-summary p { max-width: 70ch; }
.attachment-actions { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.archive-selection { padding-bottom: 12px; gap: 14px; font-size: 13px; }
.archive-selection input, .select-attachment { accent-color: var(--accent); vertical-align: middle; }
.select-attachment { margin-top: 10px; width: 16px; height: 16px; }
.attachment-results { display: flex; flex-direction: column; gap: 10px; }
/* 列表卡片内操作按钮无需逐项实时 backdrop-filter，避免 200+ 合成层卡顿 */
.attachment-results .key-glass {
  -webkit-backdrop-filter: none;
  backdrop-filter: none;
}
.attachment-row { display: grid; grid-template-columns: 16px 42px minmax(0, 1fr) auto; align-items: start; gap: 16px; padding: 16px 18px; border-radius: 16px; content-visibility: auto; contain-intrinsic-size: auto 130px; }
.attachment-row.search-returned { background: color-mix(in srgb, var(--accent) 10%, var(--bento-bg)); box-shadow: inset 3px 0 var(--accent), 0 6px 18px color-mix(in srgb, var(--accent) 14%, transparent); }
.attachment-kind { padding-top: 4px; color: var(--accent); }
.attachment-kind :deep(.wechat-file-icon) { width: 34px; height: 40px; }
.attachment-copy h2, .attachment-preview h2 { font-size: 15px; font-weight: 600; overflow-wrap: anywhere; }
.attachment-meta { margin-top: 5px; line-height: 1.7; overflow-wrap: anywhere; }
.attachment-extraction { margin-top: 5px; }
.attachment-snippet { margin-top: 8px; font-size: 13px; line-height: 1.7; white-space: pre-wrap; overflow-wrap: anywhere; display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 3; overflow: hidden; }
.attachment-fulltext { grid-column: 2 / -1; min-width: 0; padding: 14px; border-radius: 15px; background: var(--track-bg); border: 1px solid var(--attachment-hairline); }
.attachment-fulltext pre { margin-top: 10px; max-height: 50vh; overflow-y: auto; white-space: pre-wrap; overflow-wrap: anywhere; font-family: inherit; font-size: 13px; line-height: 1.8; }
.attachment-error { color: var(--attachment-danger); margin: 10px 0; font-size: 13px; font-weight: 500; overflow-wrap: anywhere; }
.attachment-state { padding: 32px 0; color: var(--txt-2); }
.attachment-notice { padding: 10px 0; font-size: 13px; color: var(--accent); }
.attachment-pagination { display: flex; gap: 14px; align-items: center; justify-content: center; padding: 20px 0; }
.attachment-preview { width: min(900px, calc(100vw - 32px)); max-width: none; max-height: calc(100dvh - 32px); margin: auto; padding: 20px; color: var(--txt-1); overflow: auto; overscroll-behavior: contain; scrollbar-color: var(--txt-3) transparent; }
.attachment-preview::backdrop { background: rgba(14, 34, 28, .55); }
.attachment-preview .attachment-error { color: var(--attachment-danger); }
.attachment-preview-heading { display: flex; justify-content: space-between; gap: 16px; align-items: center; margin-bottom: 14px; }
.attachment-preview img, .attachment-preview video { display: block; margin: 12px auto 0; max-width: 100%; max-height: 65vh; object-fit: contain; border-radius: 12px; }
@container lookup (max-width: 940px) {
  .attachment-row { grid-template-columns: 16px 36px minmax(0, 1fr); gap: 12px; }
  .attachment-row > .attachment-actions { grid-column: 3; }
}
@container lookup (max-width: 680px) {
  .attachment-summary { align-items: start; flex-direction: column; }
  .attachment-filters label { flex-basis: calc(50% - 12px); }
  .attachment-filters select { padding-inline: 6px; }
  .attachment-pagination { gap: 8px; flex-wrap: wrap; }
}
</style>
