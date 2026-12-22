<template>
  <Teleport to="body">
    <dialog ref="dialog" class="ai-settings change-dialog" :aria-labelledby="title" @keydown.stop @cancel.prevent="finish(null)">
      <h3 :id="title">确认后台模型变更</h3>
      <p>勾选后仅继续已授权的新任务。未勾选的功能将暂停，旧任务一律等待单独确认。</p>
      <p class="ais-muted">本机接口也可能转发至云端。云端处理可能收费，ChatGPT 会使用本人套餐。此操作不会授予内容外发或微信发送权限。</p>
      <section v-for="row in impacts" :key="row.id">
        <label><input v-model="resume" type="checkbox" :value="row.id" :disabled="!row.can_resume" />
          <strong>{{ row.label }}</strong>
          <span :class="{ 'privacy-blur': privacyMode }">{{ row.account }}</span>
          <span>本次转入等待 {{ row.count }} 项</span>
          <span v-if="row.waiting">已有 {{ row.waiting }} 项等待确认</span>
        </label>
        <div v-for="(list, index) in [row.previous, row.proposed]" :key="index">
          <b>{{ index ? '变更后' : '原目标' }}</b>
          <p v-for="(item, i) in list" :key="i">
            {{ roles[item.role] }} · {{ item.name }} {{ item.model }} {{ item.recipient }}
            <span v-if="item.error || !item.permission" class="is-error">{{ item.error || '未授权' }}</span>
          </p>
        </div>
      </section>
      <footer><button type="button" autofocus @click="finish(null)">取消</button>
        <button type="button" class="ais-primary" @click="finish([...resume])">确认切换</button></footer>
    </dialog>
  </Teleport>
</template>
<script setup>
import { onBeforeUnmount, ref, useId } from 'vue'
import { modelRoles as roles } from '../lib/ai-routing'
import '~/assets/css/ai-settings.css'
defineProps({ privacyMode: Boolean })
const title = useId()
const dialog = ref(null), resume = ref([]), impacts = ref([])
let resolve
function ask(rows) {
  impacts.value = rows
  resume.value = []
  dialog.value.showModal()
  return new Promise(done => { resolve = done })
}
function finish(value) {
  dialog.value?.close()
  resolve?.(value)
  resolve = null
}
onBeforeUnmount(() => finish(null))
defineExpose({ ask })
</script>
<style scoped>
.change-dialog { width:min(92vw, 560px); max-height:82vh; margin:auto; background:var(--ais-bg); color:var(--ais-text); border:1px solid var(--ais-border); padding:22px; border-radius:16px; font-size:13px; overflow-wrap:anywhere }
.change-dialog::backdrop { background:#10182060 }
h3, p { margin-bottom:8px !important }
section { display:grid; gap:8px; padding:14px 0; border-top:1px solid var(--ais-border) }
.change-dialog section label { flex-direction:row; font-size:13px }
section label, footer { display:flex; align-items:center; gap:8px; flex-wrap:wrap }
footer { justify-content:flex-end }
.is-error { display:block; color:var(--app-danger,#c14343) }
</style>
