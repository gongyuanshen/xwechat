<template>
  <dialog ref="dialog" class="archive" aria-labelledby="archive-title" @cancel.prevent="close">
    <header>
      <h2 id="archive-title">批量归档附件</h2>
      <button type="button" @click="close">关闭</button>
    </header>
    <p>归档到本地资料夹，保留原消息链接。能读取不代表已核实原件，图片可能是缩略图。</p>
    <label>目标资料夹
      <select v-model="folder" :disabled="busy || started" :class="{ 'privacy-blur': privacyMode }">
        <option value="" disabled>请选择资料夹</option>
        <option v-for="item in folders" :key="item.id" :value="item.id">{{ item.name }}</option>
      </select>
    </label>
    <p v-if="error" role="alert" :class="{ 'privacy-blur': privacyMode }">{{ error }}</p>
    <p role="status">共 {{ rows.length }} 项 · 已保存 {{ count('saved') }} · 已定位 {{ count('located') }} · 失败 {{ failed.length }} · 待核对 {{ count('unknown') }}</p>
    <ol>
      <li v-for="row in rows" :key="row.item.username + ':' + row.item.id">
        <div :class="{ 'privacy-blur': privacyMode }">
          <strong>{{ row.item.name }}</strong>
          <p>{{ row.item.conversation_name }} · {{ new Date(row.item.create_time * 1000).toLocaleString() }}</p>
          <p v-if="row.detail">{{ row.detail }}</p>
        </div>
        <span :class="{ problem: failures.includes(row.state) || row.state === 'unknown', saved: row.state === 'saved' }">
          {{ labels[row.state] }}<template v-if="row.variant"> · {{ row.variant }}</template>
        </span>
      </li>
    </ol>
    <footer>
      <button v-if="busy" type="button" :disabled="stopping" @click="stopping = true">{{ stopping ? '处理完当前项即停止' : '停止后续任务' }}</button>
      <template v-else>
        <button v-if="count('pending')" type="button" :disabled="!folder" @click="run('check', ['pending'])">检查所选来源</button>
        <button v-if="count('unknown')" type="button" @click="run('check', ['unknown'])">核对落盘结果</button>
        <button v-if="failed.length" type="button" @click="run('copy', failures)">只重试失败项（{{ failed.length }}）</button>
        <button v-if="count('located')" type="button" class="primary" @click="run('copy', ['located'])">归档已定位项（{{ count('located') }}）</button>
        <button v-if="count('saved') === rows.length" type="button" class="primary" @click="close">完成</button>
      </template>
    </footer>
  </dialog>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { imageQuality } from '~/utils/chatMediaActions'
import { useLibraryApi } from '~/composables/useLibraryApi'
import { useDesktopSuspended } from '~/composables/useDesktopSuspended'

const props = defineProps({ account: String, items: Array, snapshot: String, privacyMode: Boolean })
const emit = defineEmits(['close'])
const api = useLibraryApi()
const suspended = useDesktopSuspended()
const dialog = ref(null), folders = ref([]), folder = ref(''), error = ref('')
const busy = ref(false), started = ref(false), stopping = ref(false)
const rows = ref(props.items.map(item => ({ item, state: 'pending', detail: '', variant: '' })))
const labels = { pending: '待检查', checking: '检查中', writing: '写入中', located: '已定位', saved: '已保存',
  unreadable: '不可读', missing: '丢失', unavailable: '来源不可用', failed: '未完成', unknown: '结果未知' }
const failures = ['missing', 'unreadable', 'unavailable', 'failed']
const failed = computed(() => rows.value.filter(row => failures.includes(row.state)))
const count = state => rows.value.filter(row => row.state === state).length
const message = e => typeof e.data?.detail === 'string' ? e.data.detail : e.data?.detail?.message || e.message
const controller = new AbortController()

function close() {
  controller.abort()
  dialog.value?.close()
  emit('close')
}
watch([() => props.account, () => props.snapshot, suspended], close, { flush: 'sync' })
onBeforeUnmount(() => controller.abort())
onMounted(async () => {
  if (suspended.value) return close()
  dialog.value.showModal()
  try {
    const list = await api.listFolders(props.account)
    if (controller.signal.aborted) return
    folders.value = list
    if (!list.length) error.value = '暂无资料夹，请先在资料库中新建资料夹。'
  } catch (e) {
    if (!controller.signal.aborted) error.value = message(e)
  }
})

async function run(action, states) {
  if (busy.value || !folder.value || suspended.value) return
  const { signal } = controller
  started.value = busy.value = true
  stopping.value = false
  try {
    for (const row of rows.value.filter(row => states.includes(row.state))) {
      if (signal.aborted || stopping.value) break
      const { username, id: anchor, create_time, kind: render_type } = row.item
      const checkingUnknown = row.state === 'unknown'
      row.state = action === 'check' ? 'checking' : 'writing'
      row.detail = row.variant = ''
      try {
        const result = await api.archiveAttachment(props.account, {
          folder_id: folder.value, source: { username, anchor, create_time, render_type },
          snapshot_generation: props.snapshot, action
        }, signal)
        if (signal.aborted) return
        if (result.account !== props.account || result.username !== username || result.anchor !== anchor ||
            result.folder_id !== folder.value || !['saved', 'located', 'missing', 'unavailable', 'unreadable'].includes(result.state) ||
            (result.state === 'saved' && !result.item_id) || (action === 'copy' && result.state === 'located')) {
          throw new Error('归档回执与所选附件不匹配。')
        }
        row.state = result.state
        row.detail = result.state === 'saved' ? '' : result.message
        if (result.state === 'located' || result.state === 'saved') {
          row.variant = render_type === 'image' ? imageQuality(result.image_variant) : ''
        }
      } catch (e) {
        if (signal.aborted) return
        row.state = action === 'copy' || checkingUnknown ? 'unknown' : 'failed'
        row.detail = message(e)
      }
    }
  } finally {
    busy.value = false
  }
}
</script>

<style scoped>
.archive { margin: auto; width: min(680px, 94vw); max-height: 88vh; padding: 22px; border: 1px solid var(--app-border); border-radius: 16px; color: var(--app-text-primary); background: var(--app-surface-bg); font-size: 14px; }
.archive[open] { display: flex; flex-direction: column; gap: 12px; }
.archive::backdrop { background: rgb(0 0 0 / 38%); }
header, footer, li, label { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
h2 { font-size: 18px; font-weight: 600; }
p { font-size: 13px; color: var(--app-text-secondary); }
ol { overflow-y: auto; min-height: 72px; }
li { border-top: 1px solid var(--app-border); padding: 10px 0; overflow-wrap: anywhere; }
li span { flex-shrink: 0; font-size: 13px; }
.problem, [role=alert] { color: var(--wx-red); }
.saved { color: var(--chat-accent); }
footer { justify-content: end; flex-wrap: wrap; gap: 8px; }
select, button { border: 1px solid var(--app-border); background: var(--app-surface-bg); padding: 7px 12px; border-radius: 8px; }
select { min-width: 0; flex: 1; }
button:disabled { opacity: .55; }
button.primary { background: var(--chat-accent); color: #fff; }
</style>
