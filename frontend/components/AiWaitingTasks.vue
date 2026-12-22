<template>
  <details @toggle="load" ref="panel">
    <summary>等待确认的旧任务{{ rows ? ' · ' + rows.length : '' }}</summary>
    <p>仅处理你确认的原始范围。不会重发已提交或发送结果不明的消息。</p>
    <button type="button" :disabled="busy" @click="load">刷新列表</button>
    <p v-if="error" role="alert" class="ais-feedback is-error">{{ error }}</p>
    <p v-if="rows && !rows.length" class="ais-muted">当前账号没有等待确认的模型任务。</p>
    <div v-for="row in rows" :key="row.id" class="ais-recipient">
      <div :class="{ 'privacy-blur': privacyMode }">
        <b>{{ row.label }} · {{ row.account }}</b>
        <p>{{ row.scope }}</p>
      </div>
      <p>原模型：{{ row.original }}</p>
      <p v-if="row.destination">拟使用：{{ row.destination }}</p>
      <p v-if="row.error" role="alert">{{ row.error }}</p>
      <div class="ais-held-actions">
        <button type="button" :disabled="busy || !!row.error" @click="restore(row)">确认处理此项</button>
        <button type="button" :disabled="busy" @click="restore(row, true)">放弃此项</button>
      </div>
    </div>
  </details>
</template>
<script setup>
import { ref, watch, onMounted, onBeforeUnmount } from 'vue'
import { notifyModels } from '../lib/ai-routing'
import { appConfirm } from '~/composables/useAppDialog'
const props = defineProps({ account: String, version: Number, privacyMode: Boolean })
const { request } = useAiApi()
const rows = ref(null), error = ref(''), busy = ref(false), panel = ref(null)
let ticket = 0
let unmounted = false
let confirmingRestore = false
async function load() {
  if (!panel.value?.open || busy.value) return
  const id = ++ticket
  error.value = ''; rows.value = null
  try {
    const data = await request('/waiting', { query: { account: props.account } })
    if (ticket === id) rows.value = data
  } catch (cause) { if (ticket === id) error.value = cause.message }
}
async function restore(row, discard = false) {
  if (busy.value || confirmingRestore || unmounted) return
  const currentAccount = props.account
  const promptText = discard
    ? row.account + ' · ' + row.scope + '\n放弃这项旧任务？此操作不会发送消息。'
    : `${row.account} · ${row.label}\n${row.scope}\n确认交给 ${row.destination} 处理？可能产生费用或消耗套餐。`
  confirmingRestore = true
  let ok = false
  try {
    ok = await appConfirm(promptText, { danger: discard })
  } finally {
    confirmingRestore = false
  }
  if (!ok || unmounted || props.account !== currentAccount || busy.value) return
  busy.value = true; error.value = ''; ticket++
  try {
    await request('/waiting/confirm', { method: 'POST', body: { account: props.account, kind: row.kind, id: row.id, proof: row.proof, discard } })
    busy.value = false
    notifyModels('permissions')
  } catch (cause) { error.value = cause.message }
  finally { busy.value = false }
}
watch(() => props.version, load)
onMounted(() => window.addEventListener('xwechat:ai-permissions-changed', load))
onBeforeUnmount(() => {
  unmounted = true
  window.removeEventListener('xwechat:ai-permissions-changed', load)
  ticket++
})
</script>
