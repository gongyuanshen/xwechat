<template>
  <div class="matter-shade" @click.self="emit('close')">
    <form ref="dialog" class="matter-dialog theme-scope" role="dialog" aria-modal="true" aria-labelledby="matter-save-title" tabindex="-1"
      @submit.prevent="save" @keydown.esc="onDialogEsc" @keydown.tab="trapFocus">
      <header><h2 id="matter-save-title">{{ dialogHeading }}</h2><button type="button" aria-label="关闭事项对话框" @click="emit('close')">关闭</button></header>
      <p v-if="contextNote" class="matter-muted" :class="{ 'privacy-blur': privacyMode }" data-testid="matter-save-context">{{ contextNote }}</p>
      <p v-if="loading" role="status">{{ loadingLabel }}</p>
      <p v-if="error" class="matter-error" :class="{ 'privacy-blur': privacyMode }" role="alert">{{ error }} <button v-if="!evidence && !suspended" type="button" @click="load">重新加载</button></p>
      <template v-if="evidence">
        <p class="matter-muted">{{ formatDate(evidence.create_time) }} · <span :class="{ 'privacy-blur': privacyMode }">{{ evidence.sender }}</span></p>
        <p v-if="provenanceSummary" class="matter-muted" :class="{ 'privacy-blur': privacyMode }" data-testid="matter-save-provenance">{{ provenanceSummary }}</p>
        <blockquote :class="{ 'privacy-blur': privacyMode }">{{ evidence.text }}</blockquote>
        <fieldset :disabled="busy">
          <label>操作<select v-model="mode"><option value="create">保存为新事项</option><option value="reschedule">作为已有事项的改期依据</option></select></label>
          <template v-if="mode === 'create'">
            <label>事项标题<input v-model="title" :class="{ 'privacy-blur': privacyMode }" maxlength="200" required /></label>
            <label>确认期限（可留空）<input v-model="due" type="datetime-local" /></label>
            <label class="matter-check"><input v-model="reminder" type="checkbox" />提前 15 分钟与准点提醒</label>
            <p class="matter-muted">期限由你确认；留空表示尚未安排。提醒需要设置期限，并保持 xwechat 运行。</p>
          </template>
          <template v-else>
            <label>选择要改期的事项<select v-model="matterId" :class="{ 'privacy-blur': privacyMode }" required><option value="" disabled>请选择未完成事项</option><option v-for="item in activeMatters" :key="item.id" :value="item.id">{{ item.title }}</option></select></label>
            <p v-if="!activeMatters.length" class="matter-muted">当前账号没有未完成事项，请先保存新事项。</p>
            <p v-if="selected" class="matter-muted">原期限：{{ selected.due_at === null ? '尚未安排' : formatDate(selected.due_at) }}</p>
            <label>确认新的期限<input v-model="due" type="datetime-local" required /></label>
            <p class="matter-muted">请核对上方原文确实对应此事项。确认后保留改期依据和原期限，取消尚未发出的旧提醒。</p>
          </template>
        </fieldset>
      </template>
      <footer><button type="button" @click="emit('close')">取消</button><button class="matter-primary" type="submit" :disabled="!canSave">{{ busy ? '正在保存…' : mode === 'create' ? '保存事项' : '确认更新期限' }}</button></footer>
    </form>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { usePrivacyStore } from '~/stores/privacy'
import { useMattersApi } from '~/composables/useMattersApi'
import { useDesktopSuspended } from '~/composables/useDesktopSuspended'
import { isAbortError } from '~/utils/abort'
import { isImeComposing } from '~/utils/ime'
import { hasBlockingModal, TOP_PRIORITY_MODAL_SELECTOR } from '~/utils/modal'
const props = defineProps({
  account: { type: String, required: true },
  source: { type: Object, required: true },
  title: { type: String, default: '' },
  matterId: { type: String, default: '' },
  contextNote: { type: String, default: '' },
})
const emit = defineEmits(['close', 'saved', 'locked'])
const api = useMattersApi(), { privacyMode } = storeToRefs(usePrivacyStore())
const suspended = useDesktopSuspended()
const evidence = ref(null), matters = ref([]), mode = ref('create'), title = ref(''), due = ref(''), reminder = ref(false), matterId = ref('')
const error = ref(''), loading = ref(false), busy = ref(false), dialog = ref(null)
const activeMatters = computed(() => matters.value.filter(item => item.status !== 'done'))
const selected = computed(() => activeMatters.value.find(item => item.id === matterId.value))
const sourceKind = computed(() => {
  const kind = String(props.source?.source_kind || evidence.value?.source_kind || '').trim()
  if (kind === 'favorite' || kind === 'biz') return kind
  const anchor = String(props.source?.anchor || evidence.value?.anchor || '').toLowerCase()
  if (anchor.startsWith('favorite:')) return 'favorite'
  if (anchor.startsWith('biz:')) return 'biz'
  return 'chat'
})
const dialogHeading = computed(() => ({
  favorite: '从微信收藏保存事项',
  biz: '从公众号/服务号保存事项',
  chat: '从原消息保存事项',
})[sourceKind.value])
const loadingLabel = computed(() => ({
  favorite: '正在核对微信收藏…',
  biz: '正在核对公众号内容…',
  chat: '正在核对原消息…',
})[sourceKind.value])
const provenanceSummary = computed(() => {
  if (!evidence.value) return ''
  if (sourceKind.value === 'favorite') {
    const parts = [`微信收藏 · ${evidence.value.type_label || '收藏'}`]
    if (evidence.value.favorite_id) parts.push(`编号 ${evidence.value.favorite_id}`)
    if (evidence.value.url) parts.push(evidence.value.url)
    return parts.join(' · ')
  }
  if (sourceKind.value === 'biz') {
    const parts = [`公众号 / 服务号 · ${evidence.value.biz_name || evidence.value.sender || evidence.value.username}`]
    if (evidence.value.url) parts.push(evidence.value.url)
    return parts.join(' · ')
  }
  return ''
})
const canSave = computed(() => !loading.value && !busy.value && evidence.value && (mode.value === 'create'
  ? title.value.trim() && (!reminder.value || due.value) : selected.value && due.value))
const formatDate = value => new Date(value * 1000).toLocaleString()
const errorText = value => typeof value?.data?.detail === 'string' ? value.data.detail : (value?.message || '操作失败')
const isLockedError = value => Number(value?.status || value?.statusCode || value?.response?.status || 0) === 423
let generation = 0, previousFocus, loadController = null
const abortLoad = () => { loadController?.abort(); loadController = null }
const load = async () => {
  abortLoad()
  if (suspended.value) return
  const token = ++generation, account = props.account
  const controller = loadController = new AbortController()
  evidence.value = null; matters.value = []; mode.value = 'create'; title.value = props.title; due.value = ''; reminder.value = false; matterId.value = ''; error.value = ''; loading.value = true; busy.value = false
  try {
    const [source, items] = await Promise.all([
      api.source(account, { username: props.source.username, anchor: props.source.anchor }, { signal: controller.signal }),
      api.list(account, { signal: controller.signal }),
    ])
    if (token !== generation || controller.signal.aborted) return
    evidence.value = source; matters.value = items
    if (props.matterId) { mode.value = 'reschedule'; matterId.value = props.matterId }
    if (!props.title) title.value = source.text.slice(0, 200)
  } catch (e) {
    if (token !== generation || isAbortError(e, controller)) return
    if (isLockedError(e)) {
      evidence.value = null; matters.value = []
      error.value = errorText(e)
      emit('locked', e)
      return
    }
    error.value = errorText(e)
  } finally {
    if (loadController === controller) loadController = null
    if (token === generation) loading.value = false
  }
}
watch(suspended, blocked => {
  if (!blocked) return
  abortLoad()
  generation++
  error.value = busy.value ? '保存结果未确认，请先在事项列表中核对，避免重复保存。' : '桌面已锁定或服务已切换，请重新核对原消息。'
  evidence.value = null; matters.value = []; busy.value = false; loading.value = false
}, { immediate: true, flush: 'sync' })
watch(() => [props.account, props.source.username, props.source.anchor, props.matterId], load, { immediate: true })
watch([mode, matterId], () => { due.value = '' })
const save = async () => {
  if (!canSave.value) return
  const token = generation, account = props.account
  busy.value = true; error.value = ''
  try {
    const dueAt = due.value ? Math.floor(new Date(due.value).getTime() / 1000) : null
    const result = mode.value === 'create'
      ? await api.create(account, { title: title.value.trim(), source: evidence.value, due_at: dueAt, reminder_enabled: reminder.value })
      : await api.reschedule(account, selected.value.id, { revision: selected.value.revision, due_at: dueAt, source: evidence.value, confirmed: true })
    if (token !== generation) return
    if (typeof window !== 'undefined' && typeof CustomEvent === 'function') {
      window.dispatchEvent(new CustomEvent('xwechat:matters-changed', {
        detail: { account, username: result?.source?.username || evidence.value?.username || '', id: result?.id || '' },
      }))
    }
    emit('saved', result); emit('close')
  } catch (e) {
    if (token === generation) {
      if (isLockedError(e)) {
        generation++
        evidence.value = null; matters.value = []; busy.value = false
        error.value = errorText(e)
        emit('locked', e)
        return
      }
      error.value = errorText(e)
    }
  } finally { if (token === generation) busy.value = false }
}
const onDialogEsc = event => {
  if (event.defaultPrevented || isImeComposing(event) || hasBlockingModal(TOP_PRIORITY_MODAL_SELECTOR)) return
  event.preventDefault()
  event.stopPropagation()
  emit('close')
}
const onDocumentKeydown = event => {
  if (event?.key !== 'Escape' || event.defaultPrevented || isImeComposing(event)) return
  if (hasBlockingModal(TOP_PRIORITY_MODAL_SELECTOR)) return
  event.preventDefault()
  event.stopPropagation()
  emit('close')
}
onMounted(async () => {
  if (typeof document !== 'undefined') document.addEventListener('keydown', onDocumentKeydown)
  previousFocus = document.activeElement
  await nextTick()
  dialog.value?.focus()
})
onUnmounted(() => {
  if (typeof document !== 'undefined') document.removeEventListener('keydown', onDocumentKeydown)
  abortLoad()
  generation++
  previousFocus?.focus()
})
const trapFocus = event => {
  const controls = [...dialog.value.querySelectorAll('button,input,select')].filter(el => !el.matches(':disabled'))
  const first = controls[0], last = controls[controls.length - 1]
  if (event.shiftKey && (document.activeElement === first || document.activeElement === dialog.value)) { event.preventDefault(); last.focus() }
  else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus() }
}
</script>

<style scoped>
.matter-shade{position:fixed;inset:0;z-index:10000;background:rgb(0 0 0 / .38);display:flex;align-items:center;justify-content:center;padding:20px}
.matter-dialog{background:var(--app-surface-bg);color:var(--app-text-primary);border:1px solid var(--app-border);border-radius:12px;width:560px;max-width:100%;max-height:90vh;overflow:auto;padding:24px;font-size:14px;line-height:1.65}
header,footer{display:flex;align-items:center;justify-content:space-between;gap:12px}h2{font-size:18px;font-weight:650;margin:0}footer{justify-content:flex-end;margin-top:24px}
label{display:grid;gap:6px;margin:14px 0}input,select,button{font:inherit;color:inherit;background:var(--app-surface-bg);border:1px solid var(--app-border);border-radius:6px;padding:8px 10px}input,select{width:100%;min-width:0}button{white-space:nowrap;cursor:pointer}button:hover{background:var(--app-surface-muted)}button:disabled{opacity:.5;cursor:default}button:focus-visible,input:focus-visible,select:focus-visible{outline:2px solid var(--app-accent);outline-offset:2px}
fieldset{border:0;padding:0;margin:0;min-width:0}.matter-check{display:flex;align-items:center;gap:8px}.matter-check input{width:auto}.matter-primary{background:var(--chat-accent);color:var(--chat-input-bg)}.matter-primary:hover{background:var(--chat-accent-hover)}.matter-muted{color:var(--app-text-secondary);font-size:13px}.matter-error{color:var(--danger-color,#b91c1c)}blockquote{margin:16px 0;padding:12px;background:var(--app-surface-muted);white-space:pre-wrap;overflow-wrap:anywhere;max-height:200px;overflow:auto}
@media(max-width:600px){.matter-shade{padding:12px}.matter-dialog{padding:18px}}
</style>
