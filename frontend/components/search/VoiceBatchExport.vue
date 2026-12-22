<template>
  <dialog ref="dialog" class="voice-export-dialog glass-modal-panel" aria-labelledby="voice-export-title" @cancel.prevent="close">
    <header>
      <h2 id="voice-export-title">批量导出语音音频</h2>
      <button type="button" class="key-glass key-glass-btn" @click="close"><span>关闭</span></button>
    </header>
    <p>将所选语音解码并打包导出为所选音频格式；若存在本地 ASR 或微信原生转写，可同时输出同名 .txt 伴随文本。单项失败不阻断其余语音，切号、取消或锁屏将立即中止未开始项。</p>
    <div class="voice-export-options">
      <label>音频格式
        <select v-model="format" class="frosted-track" :disabled="busy || started">
          <option value="wav">WAV (.wav · 无损通用)</option>
          <option value="mp3">MP3 (.mp3 · 需本机 ffmpeg)</option>
        </select>
      </label>
      <label class="voice-export-checkbox">
        <input v-model="includeTranscript" type="checkbox" :disabled="busy || started" />
        同时导出 .txt 转写伴随文件（含来源标注）
      </label>
    </div>
    <p v-if="error" role="alert" :class="{ 'privacy-blur': privacyMode }">{{ error }}</p>
    <p v-if="notice" role="status" :class="{ 'privacy-blur': privacyMode }">{{ notice }}</p>
    <p role="status" class="voice-export-summary">共 {{ rows.length }} 条 · 已导出 {{ count('exported') }} · 失败 {{ count('failed') }} · 已中止 {{ count('aborted') }} · 伴随文本 {{ transcriptCount }}</p>
    <ol>
      <li v-for="row in rows" :key="row.item.username + ':' + row.item.id" class="bento-card">
        <div :class="{ 'privacy-blur': privacyMode }">
          <strong>{{ row.item.name }}</strong>
          <p>{{ row.item.conversation_name || row.item.username }} · {{ new Date(row.item.create_time * 1000).toLocaleString() }}</p>
          <p v-if="row.audioFile">文件：{{ row.audioFile }}<template v-if="row.transcriptFile"> + {{ row.transcriptFile }}</template></p>
          <p v-if="row.detail">{{ row.detail }}</p>
        </div>
        <span class="voice-export-state" :class="{ problem: row.state === 'failed' || row.state === 'aborted', exported: row.state === 'exported' }">
          {{ labels[row.state] }}
        </span>
      </li>
    </ol>
    <footer>
      <button v-if="busy" type="button" class="key-glass key-glass-btn" :disabled="stopping" @click="requestStop"><span>{{ stopping ? '正在中止后续导出…' : '停止后续导出' }}</span></button>
      <template v-else>
        <button v-if="count('pending')" type="button" class="primary key-send" @click="run(['pending'])"><span>开始导出（{{ count('pending') }}）</span></button>
        <button v-if="count('failed')" type="button" class="key-glass key-glass-btn" @click="run(['failed'])"><span>只重试失败项（{{ count('failed') }}）</span></button>
        <button v-if="exportId && count('exported') > 0" type="button" class="primary key-send" :disabled="downloading" @click="downloadBundle"><span>{{ downloading ? '正在下载导出包…' : `下载导出包（${count('exported')} 条）` }}</span></button>
        <button v-if="count('exported') === rows.length" type="button" class="key-glass key-glass-btn" @click="close"><span>完成</span></button>
      </template>
    </footer>
  </dialog>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useAttachmentsApi } from '~/composables/useAttachmentsApi';
import { useDesktopSuspended } from '~/composables/useDesktopSuspended';
import { saveAttachmentDownload } from '~/utils/attachmentDownload';

const props = defineProps({
  account: { type: String, required: true },
  items: { type: Array, required: true },
  snapshot: { type: String, default: '' },
  privacyMode: Boolean,
});
const emit = defineEmits(['close']);
const api = useAttachmentsApi();
const suspended = useDesktopSuspended();

const dialog = ref(null);
const format = ref('wav');
const includeTranscript = ref(true);
const busy = ref(false);
const started = ref(false);
const stopping = ref(false);
const downloading = ref(false);
const exportId = ref('');
const error = ref('');
const notice = ref('');
const rows = ref(props.items.map((item) => ({
  item,
  state: 'pending',
  detail: '',
  audioFile: '',
  transcriptFile: '',
  transcriptSource: '',
})));

const labels = {
  pending: '待导出',
  exporting: '导出中',
  exported: '已导出',
  failed: '失败',
  aborted: '已中止',
};
const count = (state) => rows.value.filter((row) => row.state === state).length;
const transcriptCount = computed(() => rows.value.filter((row) => row.state === 'exported' && Boolean(row.transcriptFile)).length);
const isLockedStatus = (e) => (
  e?.status === 423
  || e?.statusCode === 423
  || e?.response?.status === 423
  || e?.data?.code === 'APP_LOCK_LOCKED'
  || e?.data?.detail?.code === 'APP_LOCK_LOCKED'
);
const message = (e) => {
  if (typeof e?.data?.detail === 'string') return e.data.detail;
  return e?.data?.detail?.detail || e?.data?.detail?.message || e?.data?.message || e?.message || '导出失败';
};

let runGeneration = 0;
let controller = new AbortController();

function close() {
  runGeneration++;
  controller.abort();
  busy.value = false;
  stopping.value = false;
  downloading.value = false;
  exportId.value = '';
  error.value = '';
  notice.value = '';
  dialog.value?.close();
  emit('close');
}

function requestStop() {
  stopping.value = true;
}

watch([() => props.account, () => props.snapshot, () => Boolean(suspended?.value)], () => {
  close();
}, { flush: 'sync' });

onBeforeUnmount(() => {
  runGeneration++;
  controller.abort();
});

onMounted(() => {
  if (suspended?.value) return close();
  dialog.value?.showModal?.();
});

async function run(states) {
  if (busy.value || suspended?.value) return;
  controller = new AbortController();
  const { signal } = controller;
  const token = runGeneration;
  const account = props.account;
  started.value = true;
  busy.value = true;
  stopping.value = false;
  error.value = '';
  notice.value = '';

  const targets = rows.value.filter((row) => states.includes(row.state));
  const abortRemaining = (fromIndex, reason) => {
    for (const remaining of targets.slice(fromIndex)) {
      remaining.state = 'aborted';
      remaining.detail = reason;
    }
  };

  try {
    for (let i = 0; i < targets.length; i++) {
      if (signal.aborted || stopping.value || suspended?.value || token !== runGeneration) {
        abortRemaining(i, stopping.value ? '已停止后续导出。' : '已中止未开始的导出。');
        break;
      }
      const row = targets[i];
      row.state = 'exporting';
      row.detail = '';
      row.audioFile = '';
      row.transcriptFile = '';
      row.transcriptSource = '';
      try {
        const result = await api.exportVoiceBatch(
          account,
          {
            format: format.value,
            include_transcript: includeTranscript.value,
            items: [{ username: row.item.username, anchor: row.item.id }],
            snapshot_generation: props.snapshot || '',
            ...(exportId.value ? { export_id: exportId.value } : {}),
            privacy_mode: Boolean(props.privacyMode),
          },
          signal,
        );
        if (signal.aborted || suspended?.value || token !== runGeneration) return;
        if (result.account !== account || !Array.isArray(result.items) || result.items.length !== 1) {
          throw new Error('语音导出回执与当前账号或所选条目不匹配。');
        }
        if (result.export_id) exportId.value = result.export_id;
        const entry = result.items[0];
        if (entry.status === 'exported') {
          row.state = 'exported';
          row.audioFile = entry.audio_file || '';
          row.transcriptFile = entry.transcript_file || '';
          row.transcriptSource = entry.transcript_source || 'none';
        } else if (entry.status === 'aborted') {
          row.state = 'aborted';
          row.detail = entry.error || '导出已中止。';
          abortRemaining(i + 1, '导出已中止，未开始处理。');
          break;
        } else {
          row.state = 'failed';
          row.detail = entry.error || '该条语音导出失败。';
        }
      } catch (e) {
        if (signal.aborted || suspended?.value || token !== runGeneration) return;
        const detail = message(e);
        if (isLockedStatus(e)) {
          error.value = detail || '应用已锁定，已立即中止未开始的语音导出。';
          exportId.value = '';
          abortRemaining(i, '应用已锁定，导出已中止。');
          break;
        }
        const status = e?.status ?? e?.statusCode ?? e?.response?.status;
        if (status === 409) {
          error.value = detail;
          row.state = 'failed';
          row.detail = detail;
          abortRemaining(i + 1, '快照或导出批次已失效，未开始处理。');
          break;
        }
        row.state = 'failed';
        row.detail = detail;
      }
    }
    if (token === runGeneration && !signal.aborted && !suspended?.value) {
      if (stopping.value) {
        notice.value = `已停止后续导出：已导出 ${count('exported')} 条，失败 ${count('failed')} 条，已中止 ${count('aborted')} 条。`;
      } else if (!error.value) {
        notice.value = `导出完成：成功 ${count('exported')} 条，失败 ${count('failed')} 条。`;
      }
    }
  } finally {
    if (token === runGeneration) busy.value = false;
  }
}

async function downloadBundle() {
  if (!exportId.value || downloading.value || suspended?.value) return;
  const token = runGeneration;
  const account = props.account;
  const currentExportId = exportId.value;
  downloading.value = true;
  error.value = '';
  try {
    const response = await api.downloadVoiceExport(account, currentExportId, controller.signal);
    if (token !== runGeneration || controller.signal.aborted || suspended?.value) return;
    saveAttachmentDownload(response);
    notice.value = `已开始下载导出包：${response.filename}`;
  } catch (e) {
    if (token === runGeneration && !controller.signal.aborted && !suspended?.value) {
      if (isLockedStatus(e)) {
        exportId.value = '';
      }
      error.value = message(e);
    }
  } finally {
    if (token === runGeneration) downloading.value = false;
  }
}
</script>

<style scoped>
/* v4 glass modal: .glass-modal-panel (tailwind.css) owns background/blur/border/radius/shadow
 * across clear/solid/dark; this block only sizes the dialog and its content. */
.voice-export-dialog {
  --voice-danger: #b42318;
  margin: auto;
  width: min(700px, 94vw);
  max-height: 88vh;
  padding: 22px;
  color: var(--txt-1);
  font-size: 14px;
}
html[data-theme='dark'] .voice-export-dialog {
  --voice-danger: #ff9b9b;
}
.voice-export-dialog[open] {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.voice-export-dialog::backdrop {
  background: var(--modal-backdrop, rgba(12, 30, 24, 0.34));
}

/* Keep sheen/grain pseudo layers under button text. */
.key-glass,
.key-send {
  isolation: isolate;
}
.key-glass::before,
.key-glass::after,
.key-send::before {
  z-index: -1;
}

header, footer, li {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.voice-export-options {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px 18px;
}
.voice-export-options label {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
}
.voice-export-checkbox input {
  accent-color: var(--accent);
}
h2 {
  font-size: 18px;
  font-weight: 600;
}
p {
  font-size: 13px;
  color: var(--txt-2);
}
.voice-export-summary {
  color: var(--txt-1);
  font-variant-numeric: tabular-nums;
}
ol {
  display: flex;
  flex-direction: column;
  gap: 8px;
  overflow-y: auto;
  min-height: 72px;
  padding: 2px;
}
li {
  border-radius: 15px;
  padding: 10px 14px;
  overflow-wrap: anywhere;
}
li strong {
  color: var(--txt-1);
}
.voice-export-state {
  flex-shrink: 0;
  padding: 2px 10px;
  border-radius: 999px;
  font-size: 12px;
  color: var(--txt-2);
  background: var(--track-bg);
}
.problem, [role=alert] {
  color: var(--voice-danger);
}
.voice-export-state.problem {
  background: color-mix(in srgb, var(--voice-danger) 14%, transparent);
  font-weight: 600;
}
.voice-export-state.exported {
  color: var(--accent);
  background: color-mix(in srgb, var(--accent) 14%, transparent);
  font-weight: 600;
}
footer {
  justify-content: end;
  flex-wrap: wrap;
  gap: 8px;
}
select {
  min-height: 34px;
  padding: 6px 12px;
  border-radius: 999px;
  color: var(--txt-1);
}
button {
  min-height: 34px;
  padding: 6px 14px;
  border-radius: 999px;
  color: var(--txt-1);
  font-size: 13px;
}
button:disabled {
  opacity: .55;
  cursor: not-allowed;
  transform: none;
}
button.primary {
  color: #ffffff;
  font-weight: 600;
}
:is(select, button):focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}
</style>
