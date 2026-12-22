<template>
  <Teleport to="body">
    <dialog ref="panel" class="verify-file theme-scope" aria-labelledby="verify-heading" @cancel.prevent="cancel" @keydown.stop>
      <h2 id="verify-heading">核对并另存</h2>
      <p v-if="loading" role="status">正在核对原消息…</p>
      <template v-if="proof">
        <strong :class="{ 'privacy-blur': privacyMode }">{{ proof.name }}</strong>
        <dl>
          <dt>原件大小</dt><dd>{{ proof.size === null ? '未提供' : proof.size.toLocaleString() + ' 字节' }}</dd>
          <dt>MD5 摘要</dt><dd :class="{ 'privacy-blur': privacyMode }">{{ proof.digest || '缺少可信摘要' }}</dd>
        </dl>
        <p v-if="!proof.digest" role="alert">无法核实原件。仅凭文件名或大小不能确认内容相同。</p>
        <p v-else-if="proof.local">已定位本机文件。核对内容一致后才会另存。</p>
        <template v-else>
          <p>未找到本机文件，请选择已下载的副本。文件内容仅在本机核对。</p>
          <input v-if="!desktop" aria-label="选择已下载的副本" :class="{ 'privacy-blur': privacyMode }" type="file"
            :disabled="busy" @change="picked = $event.target.files[0]; error = ''" />
        </template>
      </template>
      <p v-if="error" role="alert" :class="{ 'privacy-blur': privacyMode }">{{ error }}</p>
      <footer>
        <button type="button" :disabled="busy && !!desktop" @click="cancel">取消</button>
        <button v-if="proof?.digest" type="button" class="primary" :disabled="busy || !(proof.local || desktop || picked)" @click="save">
          {{ busy ? '正在核对…' : desktop && !proof.local ? '选择副本并核对' : '核对并另存' }}
        </button>
      </footer>
    </dialog>
  </Teleport>
</template>

<script setup>
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useDesktopSuspended } from '~/composables/useDesktopSuspended'
import { useAttachmentsApi } from '~/composables/useAttachmentsApi'
import { usePrivacyText } from '~/composables/usePrivacyText'
import { saveAttachmentDownload } from '~/utils/attachmentDownload'
import { verifiedDownloadBlob } from '~/utils/chatMediaActions'

const props = defineProps({ account: { type: String, required: true }, source: { type: Object, required: true } })
const emit = defineEmits(['close', 'saved'])
const { privacyMode } = usePrivacyText()
const api = useAttachmentsApi(), desktop = window.wechatDesktop?.saveMediaAs
const panel = ref(null), proof = ref(null), picked = ref(null)
const error = ref(''), loading = ref(true), busy = ref(false)
const controller = new AbortController()
const { signal } = controller
const cancel = () => {
  if (busy.value && desktop) return
  controller.abort()
  emit('close')
}
watch(useDesktopSuspended(), locked => {
  if (locked) { controller.abort(); emit('close') }
}, { flush: 'sync', immediate: true })
onBeforeUnmount(() => controller.abort())

async function check() {
  const data = await api.fileCheck(props.account, props.source, signal)
  signal.throwIfAborted()
  if (data.account !== props.account || data.username !== props.source.username || data.anchor !== props.source.anchor ||
      !data.version || typeof data.local !== 'boolean' || (data.size !== null && (!Number.isSafeInteger(data.size) || data.size < 0))) {
    throw new Error('文件核对信息与当前消息不一致，请重新打开。')
  }
  return data
}
onMounted(async () => {
  if (signal.aborted) return
  panel.value.showModal()
  try { proof.value = await check() }
  catch (cause) { if (!signal.aborted) error.value = cause.data?.detail || cause.message }
  finally { loading.value = false }
})

async function save() {
  busy.value = true
  error.value = ''
  try {
    const { account, username, anchor, version } = proof.value
    if (desktop) {
      const result = await desktop({ kind: 'file', verifiedFile: { account, username, anchor, version } })
      if (signal.aborted || result?.canceled) return
      if (result?.ok !== true || !result.verified) throw new Error('未收到核对另存回执，请检查目标文件。')
      emit('saved', '原件已核对并另存')
    } else {
      const candidate = proof.value.local
        ? (await api.download(account, { username, id: anchor }, signal)).blob
        : picked.value
      const blob = await verifiedDownloadBlob(candidate, proof.value, signal)
      if ((await check()).version !== version) throw new Error('原消息或文件已变化，请重新核对')
      signal.throwIfAborted()
      saveAttachmentDownload({ blob, filename: proof.value.name })
      emit('saved', '原件已核对，已发起下载，请在浏览器中确认结果')
    }
  } catch (cause) {
    if (!signal.aborted) error.value = cause.data?.detail || cause.message
  } finally { busy.value = false }
}
</script>

<style scoped>
.verify-file { width:min(440px,92vw); margin:auto; background:var(--app-surface-bg); color:var(--app-text-primary); border:1px solid var(--app-border); border-radius:16px; padding:22px; font-size:14px; overflow-wrap:anywhere; }
.verify-file::backdrop { background:#0005; }
h2 { font-size:18px; font-weight:600; margin-bottom:14px; }
p, dl { margin:14px 0; color:var(--app-text-secondary); }
dl { display:grid; grid-template-columns:80px 1fr; gap:8px; font-size:13px; }
dd { font-variant-numeric:tabular-nums; }
[role=alert] { color:var(--danger-color,#b91c1c); }
footer { display:flex; gap:10px; justify-content:flex-end; margin-top:22px; }
button { padding:7px 16px; border:1px solid var(--app-border); border-radius:8px; }
.primary { background:var(--app-accent); color:white; }
button:disabled { opacity:.5; }
input { max-width:100%; }
</style>
