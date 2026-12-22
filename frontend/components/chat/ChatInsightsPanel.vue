<script setup>
import { computed, getCurrentInstance, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, watch } from 'vue'
import { ArrowLeft, SlidersHorizontal, Heart, UserRound, Users, MessageCircle, FileText, Activity } from '@lucide/vue'
import { useThemeStore } from '~/stores/theme'
import InsightRadar from './InsightRadar.vue'
import InsightEvidence from './InsightEvidence.vue'
import MessageRecognitionControl from './MessageRecognitionControl.vue'

const props = defineProps({ state: { type: Object, required: true }, recognition: Object, contact: Object, locateSource: Function, privacyMode: Boolean, showSettings: Boolean })
const emit = defineEmits(['close', 'configure'])
const providedPinia = getCurrentInstance()?.appContext?.config?.globalProperties?.$pinia
const themeStore = providedPinia ? useThemeStore(providedPinia) : null
const panelRef = ref(null)
const isPanelActive = ref(false)
const domBaseSurface = ref(
  typeof document !== 'undefined' ? (document.documentElement?.dataset?.baseSurface || 'clear') : 'clear'
)
const domCompositor = ref(
  typeof document !== 'undefined' ? (document.documentElement?.dataset?.compositor || '') : ''
)
const isSolidSurface = computed(() => {
  const storeSurface = themeStore?.effectiveBaseSurface ?? themeStore?.baseSurface
  if (storeSurface) return storeSurface === 'solid'
  return domBaseSurface.value === 'solid'
})
const isSoftwareCompositing = computed(() => (
  themeStore?.isSoftwareCompositing === true || domCompositor.value === 'software'
))
let glintRafId = 0
let pendingGlintCoords = null
let glintBoundEl = null
let glintCachedRect = null
let surfaceAttrObserver = null

const invalidateGlintRect = () => {
  glintCachedRect = null
}
const flushGlint = () => {
  glintRafId = 0
  const el = panelRef.value
  const coords = pendingGlintCoords
  pendingGlintCoords = null
  if (!el || !coords) return
  el.style.setProperty('--mx', `${coords.x}px`)
  el.style.setProperty('--my', `${coords.y}px`)
}
const onPanelPointerEnter = () => {
  const el = panelRef.value
  glintCachedRect = el ? el.getBoundingClientRect() : null
}
const onPanelPointerMove = (event) => {
  const el = panelRef.value
  if (!el) return
  const rect = glintCachedRect || (glintCachedRect = el.getBoundingClientRect())
  pendingGlintCoords = { x: Math.round(event.clientX - rect.left), y: Math.round(event.clientY - rect.top) }
  if (!glintRafId && typeof requestAnimationFrame === 'function') {
    glintRafId = requestAnimationFrame(flushGlint)
  }
}
const onPanelPointerLeave = () => {
  if (glintRafId && typeof cancelAnimationFrame === 'function') {
    cancelAnimationFrame(glintRafId)
    glintRafId = 0
  }
  pendingGlintCoords = null
  glintCachedRect = null
  if (panelRef.value) {
    panelRef.value.style.removeProperty('--mx')
    panelRef.value.style.removeProperty('--my')
  }
}
const unbindGlintListener = () => {
  if (glintRafId && typeof cancelAnimationFrame === 'function') {
    cancelAnimationFrame(glintRafId)
    glintRafId = 0
  }
  pendingGlintCoords = null
  glintCachedRect = null
  if (glintBoundEl) {
    glintBoundEl.removeEventListener('pointerenter', onPanelPointerEnter)
    glintBoundEl.removeEventListener('pointermove', onPanelPointerMove)
    glintBoundEl.removeEventListener('pointerleave', onPanelPointerLeave)
    if (typeof window !== 'undefined') window.removeEventListener('resize', invalidateGlintRect)
    glintBoundEl.style.removeProperty('--mx')
    glintBoundEl.style.removeProperty('--my')
    glintBoundEl = null
  }
}
const syncGlintListener = () => {
  const el = panelRef.value
  if (!isPanelActive.value || !el || isSolidSurface.value || isSoftwareCompositing.value) {
    unbindGlintListener()
    return
  }
  if (glintBoundEl === el) return
  unbindGlintListener()
  el.addEventListener('pointerenter', onPanelPointerEnter, { passive: true })
  el.addEventListener('pointermove', onPanelPointerMove, { passive: true })
  el.addEventListener('pointerleave', onPanelPointerLeave, { passive: true })
  if (typeof window !== 'undefined') window.addEventListener('resize', invalidateGlintRect, { passive: true })
  glintBoundEl = el
}
const bindSurfaceAttrObserver = () => {
  if (surfaceAttrObserver || typeof MutationObserver === 'undefined' || typeof document === 'undefined') return
  const root = document.documentElement
  if (!root) return
  domBaseSurface.value = root.dataset?.baseSurface || 'clear'
  domCompositor.value = root.dataset?.compositor || ''
  surfaceAttrObserver = new MutationObserver(() => {
    domBaseSurface.value = root.dataset?.baseSurface || 'clear'
    domCompositor.value = root.dataset?.compositor || ''
  })
  surfaceAttrObserver.observe(root, { attributes: true, attributeFilter: ['data-base-surface', 'data-compositor'] })
}
const teardownGlint = () => {
  isPanelActive.value = false
  unbindGlintListener()
  surfaceAttrObserver?.disconnect()
  surfaceAttrObserver = null
}
watch([isSolidSurface, isSoftwareCompositing], syncGlintListener)
onMounted(() => {
  isPanelActive.value = true
  bindSurfaceAttrObserver()
  syncGlintListener()
})
onActivated(() => { isPanelActive.value = true; bindSurfaceAttrObserver(); syncGlintListener() })
onDeactivated(teardownGlint)
onBeforeUnmount(teardownGlint)
const { range,
  member, members, membersLoading, tasks, activeTask, labelsEnabled, loading, busy, error, running,
  includeHidden, historyConfirmation, historyNotice, removeHistory,
  profilesLoading, profilesError, modelChoice, loadProfiles, loadHistory, loadMembers, selectTask, create, cancel } = props.state
const settingsOpen = ref(props.showSettings), memberPickerOpen = ref(false)
const portrait = computed(() => activeTask.value?.portrait)
const isGroup = computed(() => Boolean(props.contact?.isGroup || props.contact?.username?.endsWith('@chatroom')))
const groupOverview = computed(() => isGroup.value && !member.value)
const subjectName = computed(() => member.value ? members.value.find(item => item.username === member.value)?.displayName || member.value : props.contact?.name || props.contact?.username)
const modelName = computed(() => modelChoice.value.model_id || '未设置画像模型')
const resultModel = computed(() => activeTask.value?.model?.model || modelName.value)
const coverage = computed(() => activeTask.value?.coverage)
const memberRead = computed(() => activeTask.value?.read_scope === 'member')
const peerRead = computed(() => activeTask.value?.read_scope === 'peer')
const readSubject = computed(() => memberRead.value ? '成员' : peerRead.value ? '对方' : null)
const taskSubject = computed(() => {
  const id = activeTask.value?.member_username
  return isGroup.value ? id ? members.value.find(item => item.username === id)?.displayName || id : '群整体' : subjectName.value
})
// 升级前私聊及成员任务也分析全会话文本；进度必须按保存的任务范围解释。
const analysisText = computed(() => ['member', 'peer'].includes(activeTask.value?.analysis_scope) ? coverage.value?.target_text : coverage.value?.text)
const portraitFailed = computed(() => activeTask.value?.status === 'failed' && activeTask.value.error?.phase === 'portrait')
const reuseProgress = computed(() => {
  const progress = activeTask.value?.progress
  return progress?.reused === undefined ? null : `其中复用 ${progress.reused} 条，新识别 ${progress.analyzed - progress.reused} 条`
})
const legacyMemberTask = computed(() => Boolean(activeTask.value?.member_username && activeTask.value.analysis_scope === undefined))
const legacyPeerTask = computed(() => Boolean(activeTask.value && !isGroup.value && (activeTask.value.analysis_scope === undefined || activeTask.value.analysis_scope === 'conversation')))
const mbtiAxes = ['EI', 'SN', 'TF', 'JP']
const formatDate = value => new Date(value * 1000).toLocaleString()
const inputDate = value => {
  const date = new Date(value * 1000)
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}T${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}:${String(date.getSeconds()).padStart(2, '0')}`
}
const changeDate = (key, event) => { range[key] = Math.floor(new Date(event.target.value).getTime() / 1000) }
const statuses = { queued: '等待分析', running: '分析中', completed: '已完成', failed: '分析失败', cancelled: '已取消' }
const failureStatuses = { reading: '消息读取失败', labels: '消息标签识别失败', portrait: '画像生成失败' }
const taskStatus = task => task.status === 'failed' ? failureStatuses[task.error?.phase] || statuses.failed : statuses[task.status]
const traitNames = { energy: '活力', humor: '幽默', calm: '平静', initiative: '主动', care: '关怀', closeness: '亲近' }
const mbtiType = computed(() => {
  const axes = portrait.value?.mbti
  if (!axes || Object.values(axes).some(v => v.score === null || v.score === 50)) return null
  return ['EI', 'SN', 'TF', 'JP'].map(key => key[axes[key].score > 50 ? 0 : 1]).join('')
})
const toggleMembers = () => { memberPickerOpen.value = !memberPickerOpen.value; if (memberPickerOpen.value) void loadMembers() }
const locate = async source => {
  const taskId = activeTask.value.id
  error.value = ''
  try {
    const reference = activeTask.value.references.find(item => item.source === source)
    if (!reference) throw new Error('画像来源缺少消息定位信息')
    if (!props.locateSource) throw new Error('消息定位接口未连接')
    const found = await props.locateSource(reference)
    if (activeTask.value?.id !== taskId) return
    if (found === false) throw new Error('未定位到来源消息')
    emit('close')
  } catch (err) { if (activeTask.value?.id === taskId) error.value = `${err.message}${err.diagnostic_id ? ` · 诊断 ${err.diagnostic_id}` : ''}` }
}
</script>
<template>
  <section ref="panelRef" class="chat-insights-panel island island-chat" aria-label="聊天画像">
    <header class="dashboard-header relative z-10">
      <div class="dashboard-title"><Users v-if="isGroup" :size="18" /><UserRound v-else :size="18" /><strong :class="{ 'privacy-blur': privacyMode }">{{ contact?.name || contact?.username }}</strong><span class="model-badge frosted-track" :title="resultModel">{{ resultModel }} · {{ groupOverview ? '群聊画像' : '聊天画像' }}</span></div>
      <button type="button" class="insight-btn key-glass key-glass-btn" aria-label="画像分析设置" :aria-expanded="settingsOpen" @click="settingsOpen = !settingsOpen"><span class="btn-inner"><SlidersHorizontal :size="14" />分析设置</span></button>
      <button type="button" class="insight-btn key-glass key-glass-btn" aria-label="返回聊天" @click="emit('close')"><span class="btn-inner"><ArrowLeft :size="14" />返回聊天</span></button>
    </header>
    <div class="insights-scroll relative z-10">
      <p v-if="error" role="alert" class="error">{{ error }}</p>
      <section class="analysis-launch bento-card" aria-label="分析对象与启动">
        <div class="launch-target" :class="{ 'privacy-blur': privacyMode }">
          <strong>分析对象</strong>
          <button v-if="isGroup" type="button" class="insight-btn key-glass key-glass-btn" aria-label="选择分析对象" :disabled="busy || running" :aria-expanded="memberPickerOpen" @click="toggleMembers"><span class="btn-inner"><Users :size="14" />{{ member ? subjectName : '群整体' }} · 选择对象</span></button>
          <span v-else>{{ subjectName }}</span>
          <p class="muted">{{ member ? '只读取并分析该成员在所选时段内的消息，标签和画像均属于该成员。' : isGroup ? '读取所选时段内全部群成员的消息，分析群体交流。' : '只读取并分析对方在所选时段内发送的消息，本人消息不进入本任务。' }}</p>
        </div>
        <div v-if="isGroup && memberPickerOpen" class="member-picker" :class="{ 'privacy-blur': privacyMode }"><label>选择群整体或单个成员<select v-model="member" :disabled="membersLoading || busy || running" aria-label="画像分析对象"><option value="">群整体</option><option v-for="item in members" :key="item.username" :value="item.username">{{ item.displayName }}（{{ item.username }}）</option></select></label><p v-if="membersLoading" role="status">正在读取已发言成员…</p><button type="button" class="insight-btn key-glass key-glass-btn" :disabled="membersLoading || busy || running" @click="loadMembers"><span>刷新成员</span></button></div>
        <div class="launch-actions" :class="{ 'privacy-blur': privacyMode }">
          <button class="start-analysis key-send" type="button" :disabled="busy || running || membersLoading || profilesLoading || !modelChoice.profile_id" @click="create()"><span>{{ busy ? '提交中…' : running ? '正在分析' : activeTask ? '重新分析（复用已完成标签）' : '开始分析' }} · {{ groupOverview ? '群整体' : subjectName }}</span></button>
          <button type="button" class="insight-btn key-glass key-glass-btn" aria-label="从头重算全部消息" :disabled="busy || running || membersLoading || profilesLoading || !modelChoice.profile_id" @click="create(true)"><span>从头重算全部消息</span></button>
          <button v-if="running" type="button" class="insight-btn key-glass key-glass-btn" :disabled="busy" @click="cancel"><span>取消分析</span></button>
        </div>
        <p class="muted">默认复用符合当前设置的已保存标签，其余消息重新识别；最终画像仍根据所选范围内的全部材料重新整理。如需结合新增对话重新判断已有标签，请从头重算全部所选消息。</p>
        <p v-if="running || busy" class="muted">本次对象已固定，取消当前分析后再切换对象。</p>
        <small>{{ formatDate(range.start) }} — {{ formatDate(range.end) }} · {{ modelName }}<button type="button" class="insight-btn key-glass key-glass-btn" @click="settingsOpen = !settingsOpen"><span>调整时间与模型</span></button></small>
      </section>
      <div class="insight-overview bento-card" :class="{ 'privacy-blur': privacyMode }" role="status">
        <span><i class="status-dot" />{{ readSubject ? `已读取${readSubject}消息` : '已扫描会话消息' }}：<b>{{ coverage?.total ?? '—' }}</b></span>
        <span>{{ groupOverview ? '群聊文本' : member ? '目标成员文本' : '对方文本' }}：<b>{{ coverage?.target_text ?? '—' }}</b></span>
        <span>消息标签：<b>{{ activeTask ? `${activeTask.progress.analyzed} / ${analysisText ?? '—'}` : '—' }}</b> 条文本</span>
        <span v-if="reuseProgress" class="label-reuse">{{ reuseProgress }}</span>
        <span>状态：<b>{{ activeTask ? taskStatus(activeTask) : loading ? '读取中' : '尚未分析' }}</b></span>
        <button v-if="running" type="button" class="insight-btn key-glass key-glass-btn" :disabled="busy" @click="cancel"><span>取消分析</span></button>
      </div>
      <p v-if="activeTask" class="range-caption" :class="{ 'privacy-blur': privacyMode }">统计范围：{{ formatDate(activeTask.start) }} — {{ formatDate(activeTask.end) }}（结束不含）</p>
      <p v-if="peerRead" class="analysis-scope muted">本次仅读取并分析 {{ taskSubject }} 发送的消息，本人消息不进入本任务。</p>
      <p v-else-if="memberRead" class="analysis-scope muted">本次仅读取并分析 {{ taskSubject }} 的消息，其他成员不进入本任务。</p>
      <p v-else-if="activeTask?.analysis_scope === 'member'" class="analysis-scope muted">此历史任务扫描过全会话，模型仅分析所选成员的文本；重新分析将只读取该成员消息。</p>
      <p v-else-if="legacyMemberTask" class="analysis-scope muted">此历史任务的分析范围为全会话文本；重新分析将仅处理所选成员文本。</p>
      <p v-else-if="legacyPeerTask" class="analysis-scope muted">此历史任务分析了双方文本，计数保留当时的实际范围；重新分析将只读取并分析对方消息。</p>
      <p v-if="portraitFailed" class="portrait-failure muted" :class="{ 'privacy-blur': privacyMode }">已保存消息标签 {{ activeTask.progress.analyzed }} / {{ analysisText ?? '—' }} 条；{{ activeTask.error.code === 'INSIGHT_MODEL_REFUSED' ? '画像生成被模型服务拒绝' : '画像生成失败' }}。已保存的标签仍可查看；使用相同模型和分析范围重新分析时，可复用符合当前设置的标签。</p>
      <p v-if="activeTask?.error" role="alert" class="error">{{ activeTask.error.code }}：{{ activeTask.error.message }} · 诊断：{{ activeTask.error.diagnostic_id }}</p>
      <details class="analysis-settings bento-card" :open="settingsOpen" @toggle="settingsOpen = $event.target.open">
        <summary>分析设置与历史</summary>
      <div class="analysis-controls">
        <div class="section-heading"><h3>画像 · {{ modelName }}</h3>
          <button type="button" class="insight-btn key-glass key-glass-btn" @click="$emit('configure')"><span>AI 服务</span></button>
          <button type="button" class="insight-btn key-glass key-glass-btn" :disabled="profilesLoading" @click="loadProfiles"><span>刷新模型</span></button>
        </div>
        <p v-if="profilesError" role="alert" class="error">{{ profilesError }}</p>
        <MessageRecognitionControl v-if="recognition" :state="recognition" @configure="$emit('configure')" />
        <div class="date-range"><label>开始（含）<input type="datetime-local" step="1" aria-label="画像开始时间" :disabled="busy || running" :value="inputDate(range.start)" @change="changeDate('start', $event)" required /></label><label>结束（不含）<input type="datetime-local" step="1" aria-label="画像结束时间" :disabled="busy || running" :value="inputDate(range.end)" @change="changeDate('end', $event)" required /></label></div>
        <small>默认最近七天；点击开始后才调用模型。画像仅表示选定文本中的交流倾向。</small>
      </div>
      <label class="tag-toggle"><input v-model="labelsEnabled" type="checkbox" aria-label="显示消息情绪与意图标签" />显示消息情绪与意图标签<small>仅显示保存结果</small></label>
      <section class="history">
        <div class="section-heading"><h3>分析历史</h3><button type="button" class="insight-btn key-glass key-glass-btn" :disabled="loading || busy || running" @click="loadHistory"><span>{{ loading ? '加载中…' : '刷新' }}</span></button></div>
        <label class="history-view"><input v-model="includeHidden" type="checkbox" aria-label="查看保留画像结果" :disabled="loading || busy || running" @change="loadHistory" />查看保留结果</label>
        <select :value="tasks.some(task => task.id === activeTask?.id) ? activeTask.id : ''" :disabled="busy || running" aria-label="画像分析历史" @change="selectTask($event.target.value)"><option value="" disabled>选择已保存任务</option><option v-for="task in tasks" :key="task.id" :value="task.id">{{ formatDate(task.created) }} · {{ taskStatus(task) }} · {{ task.model?.model || task.selected_model?.model_id }}{{ task.history_hidden ? ' · 已移除' : '' }}</option></select>
        <p v-if="!loading && !tasks.length" class="muted">{{ includeHidden ? '该对象暂无保存结果。' : '该对象暂无历史入口。' }}</p>
        <p v-if="activeTask?.history_hidden" class="muted">当前结果的历史入口已移除，画像、消息标签与原文依据仍可查看。</p>
        <div class="history-actions"><button type="button" class="insight-btn key-glass key-glass-btn" aria-label="移除当前分析记录" :disabled="busy || running || !activeTask || activeTask.history_hidden" @click="historyConfirmation = 'single'"><span>移除当前记录</span></button><button type="button" class="insight-btn key-glass key-glass-btn" aria-label="清空画像分析历史" :disabled="busy || !tasks.length" @click="historyConfirmation = 'all'"><span>清空历史</span></button></div>
        <div v-if="historyConfirmation" class="history-confirmation" role="group" aria-label="确认移除分析历史">
          <p>{{ historyConfirmation === 'all' ? '清空当前聊天、分析对象和所选记录同一来源下的已结束历史记录（包含该方式下的所有模型）？运行中的任务会保留。' : '移除当前分析记录？' }}</p>
          <p>仅移除历史入口，消息标签、画像与原文依据仍保留。</p>
          <div class="history-actions"><button type="button" class="insight-btn key-glass key-glass-btn" aria-label="确认移除分析历史" :disabled="busy" @click="removeHistory(historyConfirmation === 'all')"><span>确认移除</span></button><button type="button" class="insight-btn key-glass key-glass-btn" aria-label="取消移除分析历史" :disabled="busy" @click="historyConfirmation = ''"><span>取消</span></button></div>
        </div>
        <p v-if="historyNotice" role="status">{{ historyNotice }}</p>
      </section>
      <section v-if="activeTask" class="task-detail" :class="{ 'privacy-blur': privacyMode }">
        <div class="section-heading"><h3>{{ taskStatus(activeTask) }}</h3><button v-if="running" type="button" class="insight-btn key-glass key-glass-btn" :disabled="busy" @click="cancel"><span>取消分析</span></button></div>
        <p role="status">分析对象：{{ taskSubject }} · 消息标签 {{ activeTask.progress.analyzed }} / {{ analysisText ?? '—' }} 条文本</p>
        <p v-if="reuseProgress" class="label-reuse muted">{{ reuseProgress }}</p>
        <p class="muted">{{ activeTask.stage }} · {{ readSubject ? `已读取${readSubject}消息` : '已扫描' }} {{ activeTask.progress.read }} · 批次 {{ activeTask.progress.batches }}</p>
        <p class="muted">{{ formatDate(activeTask.start) }} — {{ formatDate(activeTask.end) }}<br />数据源：{{ activeTask.data_source }} · 模型：{{ activeTask.model?.model || activeTask.selected_model?.model_id }}</p>
        <p v-if="activeTask.context_budget" class="muted">上下文预算 {{ activeTask.context_budget.window.toLocaleString() }} · 压缩阈值 {{ activeTask.context_budget.compression_at.toLocaleString() }} · 已压缩 {{ activeTask.context_budget.compressions }} 次（UTF-8 保守估算）<br />{{ activeTask.context_budget.source === 'user_assumed' ? '用户指定，未经服务商确认' : '容量来自模型元数据' }}</p>
        <p v-if="activeTask.coverage" class="muted">{{ readSubject ? `${readSubject}消息` : '会话消息' }} {{ activeTask.coverage.total }} · {{ readSubject ? `${readSubject}文本` : '会话文本' }} {{ activeTask.coverage.text }} · 跳过 {{ activeTask.coverage.skipped }}<template v-if="!readSubject"> · {{ member ? '目标成员文本' : '目标文本' }} {{ activeTask.coverage.target_text }} · 会话发言人数 {{ activeTask.coverage.participants }}</template></p>
        <p v-if="activeTask.error" role="alert" class="error">{{ activeTask.error.code }}：{{ activeTask.error.message }}<br />诊断：{{ activeTask.error.diagnostic_id }}</p>
        <p v-if="['failed', 'cancelled'].includes(activeTask.status)" class="muted">勾选上方「显示消息情绪与意图标签」，可在聊天消息下方查看已保存的标签；重新分析会创建新任务，默认复用符合当前设置的标签。</p>
      </section>
      </details>
      <section class="portrait-hero bento-card" :class="{ 'privacy-blur': privacyMode }">
        <div class="subject-identity">
          <img v-if="contact?.avatar && !member" class="subject-avatar" :src="contact.avatar" :alt="subjectName" referrerpolicy="no-referrer" />
          <div v-else class="subject-avatar avatar-placeholder"><Users v-if="groupOverview" :size="28" /><UserRound v-else :size="28" /></div>
          <div><h2>{{ subjectName }}</h2><p>{{ groupOverview ? '群体交流 · 所选时段' : '人格属性 · 聊天推测' }} <b v-if="!groupOverview">{{ mbtiType || '证据不足' }}</b></p><small v-if="member">{{ contact?.name }} · 群成员画像</small></div>
        </div>
        <div v-if="!isGroup" class="affinity-score bento-card">
          <div class="section-heading"><h3><Heart :size="14" />亲近倾向</h3><strong>{{ portrait?.affinity?.score ?? '证据不足' }}</strong></div>
          <template v-if="portrait?.affinity && portrait.affinity.score !== null"><meter min="0" max="100" :value="portrait.affinity.score" aria-label="对方对本人的亲近倾向" /><div class="scale-labels"><span>0</span><span>对方对本人的聊天表现</span><span>100</span></div><details><summary>依据与说明</summary><InsightEvidence :text="portrait.affinity.reason" :sources="portrait.affinity.sources" @locate="locate" /></details></template>
          <p v-else class="muted">有足够交流线索时显示，分数不代表真实关系。</p>
        </div>
        <div v-else-if="member" class="group-stats"><div><b>{{ coverage?.target_text ?? '—' }}</b><span>成员文本</span></div><div><b>{{ activeTask?.progress.analyzed ?? '—' }}</b><span>消息标签</span></div><div v-if="memberRead"><b>{{ coverage?.skipped ?? '—' }}</b><span>跳过的非文本</span></div></div>
        <div v-else class="group-stats"><div><b>{{ coverage?.participants ?? '—' }}</b><span>发言人数</span></div><div><b>{{ coverage?.target_text ?? '—' }}</b><span>群聊文本</span></div><div><b>{{ coverage?.skipped ?? '—' }}</b><span>跳过消息</span></div></div>
      </section>
      <div v-if="!portrait" class="empty-portrait"><p>{{ running ? '正在分析所选文本，完成后显示画像。' : activeTask ? '本任务没有生成画像，可在分析设置中查看详情或重新分析。' : '尚无当前对象的画像，选择时间范围后开始本地分析。' }}</p><button type="button" class="insight-btn key-glass key-glass-btn" @click="settingsOpen = true"><span>打开分析设置</span></button></div>
      <div class="portrait-grid" :class="{ 'privacy-blur': privacyMode }">
        <section v-if="!groupOverview" class="portrait-card bento-card mbti-card">
          <div class="card-heading"><h3><UserRound :size="15" />MBTI · 聊天推测</h3><small>{{ mbtiType || '证据不足' }} · 聊天倾向</small></div>
          <div v-for="axis in mbtiAxes" :key="axis" class="mbti-axis" :data-mbti-axis="axis"><span>{{ axis }}</span><template v-if="portrait?.mbti && portrait.mbti[axis].score !== null"><p>{{ axis[0] }} {{ portrait.mbti[axis].score }}% · {{ axis[1] }} {{ 100 - portrait.mbti[axis].score }}%</p><meter min="0" max="100" :value="portrait.mbti[axis].score" :aria-label="`${axis[0]} / ${axis[1]} 聊天倾向`" /></template><p v-else class="muted">证据不足</p></div>
          <details><summary>依据与说明</summary><p>完整类型：{{ mbtiType || '证据不足' }}</p><small>分数高表示 E / S / T / J，50 表示无倾向。至少需要 100 条目标本人文本；聊天文本推断不能替代人格测量。</small><template v-if="portrait?.mbti"><div v-for="axis in mbtiAxes" :key="axis" class="score"><strong>{{ axis }}</strong><InsightEvidence :text="portrait.mbti[axis].reason" :sources="portrait.mbti[axis].sources" @locate="locate" /></div></template></details>
        </section>
        <section v-else class="portrait-card bento-card group-atmosphere">
          <div class="card-heading"><h3><Users :size="15" />群聊氛围</h3><small>群体交流</small></div>
          <InsightEvidence v-if="portrait?.mood" v-bind="portrait.mood" @locate="locate" /><p v-else class="muted">情绪证据不足</p>
          <h4>交流特点</h4><template v-if="portrait?.communication.length"><InsightEvidence v-for="(item, i) in portrait.communication" :key="i" v-bind="item" @locate="locate" /></template><p v-else class="muted">证据不足</p>
          <small>描述所选文本的群体表现，不推断群体人格或私人关系。</small>
        </section>
        <section class="portrait-card bento-card radar-card"><div class="card-heading"><h3><Activity :size="15" />互动风格</h3><small>聊天表现</small></div><InsightRadar v-if="portrait" :traits="portrait.traits" /><p v-else class="card-empty">完成分析后显示六维特征</p><details v-if="portrait"><summary>六维特征依据</summary><div v-for="(value, key) in portrait.traits" :key="key" class="score"><strong>{{ traitNames[key] }}：{{ value.score === null ? '证据不足' : value.score }}</strong><InsightEvidence :text="value.reason" :sources="value.sources" @locate="locate" /></div></details></section>
        <section class="portrait-card bento-card topics-card"><div class="card-heading"><h3><MessageCircle :size="15" />常见话题</h3><small>{{ resultModel }}画像</small></div><div v-if="portrait?.topics.length" class="topic-tags"><details v-for="(item, i) in portrait.topics" :key="i" class="topic-tag frosted-track"><summary>{{ item.text }}</summary><InsightEvidence v-bind="item" @locate="locate" /></details></div><p v-else class="muted">尚无足够话题证据</p></section>
        <section class="portrait-card bento-card summary-card"><div class="card-heading"><h3><FileText :size="15" />画像摘要</h3><small>{{ groupOverview ? '群整体摘要' : '人物摘要' }}</small></div><div v-if="portrait" class="summary-quote quote-well"><InsightEvidence v-bind="portrait.summary" @locate="locate" /></div><p v-else class="muted">完成分析后显示摘要</p><small v-if="activeTask" class="updated-at">{{ resultModel }} · {{ formatDate(activeTask.created) }}</small></section>
        <section v-if="portrait && !groupOverview" class="portrait-card bento-card communication-card"><div class="card-heading"><h3><MessageCircle :size="15" />交流特点与情绪</h3></div><InsightEvidence v-for="(item, i) in portrait.communication" :key="i" v-bind="item" @locate="locate" /><h4>情绪</h4><InsightEvidence v-if="portrait.mood" v-bind="portrait.mood" @locate="locate" /><p v-else class="muted">证据不足</p></section>
        <section v-if="portrait?.uncertain.length" class="portrait-card bento-card uncertainty-card"><div class="card-heading"><h3>依据与局限</h3></div><ul><li v-for="(item, i) in portrait.uncertain" :key="i">{{ item }}</li></ul></section>
      </div>

    </div>
  </section>
</template>
<style scoped>
.chat-insights-panel { container-type: inline-size; display: flex; flex: 1; flex-direction: column; width: 100%; min-width: 0; min-height: 0; border-radius: 20px; color: var(--txt-1, #132921); font-size: 12px; line-height: 1.65; }
.dashboard-header { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; padding: 16px 22px; border-bottom: 1px solid var(--hairline, rgba(22, 70, 56, 0.09)); }
.dashboard-title { display: flex; align-items: center; flex: 1; gap: 10px; min-width: 120px; } .dashboard-title strong { font-size: 15px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--txt-1, #132921); } .dashboard-title>svg, h3>svg { color: var(--accent, #0e8254); flex-shrink: 0; }
.model-badge { overflow: hidden; text-overflow: ellipsis; max-width: 45%; border-radius: 999px; padding: 2px 10px; font-size: 10px; white-space: nowrap; color: var(--txt-2, #466359); }
.btn-inner { display: inline-flex; align-items: center; justify-content: center; gap: 6px; white-space: nowrap; }
.dashboard-header button, .subject-picker>button { display: inline-flex; align-items: center; justify-content: center; gap: 6px; white-space: nowrap; }
.insights-scroll { overflow-y: auto; min-height: 0; flex: 1; padding: 18px 22px 24px; scrollbar-width: thin; }
.insight-overview { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px 20px; padding: 12px 16px; margin-bottom: 16px; border-radius: 16px; color: var(--txt-2, #466359); }
.insight-overview b { color: var(--txt-1, #132921); } .status-dot { display: inline-block; width: 7px; height: 7px; border-radius: 50%; background: var(--accent, #0e8254); margin-right: 7px; }
.range-caption { color: var(--txt-3, #69837a); font-size: 10px; margin: -7px 0 14px; }
.portrait-hero { display: flex; align-items: center; justify-content: space-between; gap: 24px; padding: 22px; margin-bottom: 16px; border-radius: 18px; }
.subject-identity { display: flex; align-items: center; gap: 16px; min-width: 0; flex: 1; } .subject-identity>div:last-child { min-width: 0; } h2 { margin: 0 0 3px; font-size: 19px; overflow-wrap: anywhere; color: var(--txt-1, #132921); } .subject-identity p { margin: 0; font-size: 11px; color: var(--txt-2, #466359); } .subject-identity p b { margin-left: 5px; color: var(--txt-1, #132921); }
.subject-avatar { width: 58px; height: 58px; flex-shrink: 0; border-radius: 14px; object-fit: cover; border: 2px solid var(--accent, #0e8254); } .avatar-placeholder { display: grid; place-items: center; background: var(--accent-soft, rgba(18, 158, 104, 0.14)); color: var(--accent, #0e8254); }
.affinity-score { flex: 1; min-width: 0; padding: 12px 16px; border-radius: 15px; } .affinity-score strong { color: var(--accent, #0e8254); font-size: 18px; } .scale-labels { display: flex; justify-content: space-between; color: var(--txt-3, #69837a); font-size: 10px; margin-top: 5px; }
.group-stats { display: flex; justify-content: space-around; gap: 28px; } .group-stats div { display: flex; flex-direction: column; text-align: center; } .group-stats b { font-size: 23px; color: var(--accent, #0e8254); } .group-stats span { color: var(--txt-3, #69837a); }
.analysis-launch { margin-bottom: 16px; padding: 16px 18px; border-radius: 18px; }
.launch-target { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; } .launch-target button { display: inline-flex; align-items: center; gap: 6px; max-width: 100%; overflow-wrap: anywhere; } .launch-target p { flex-basis: 100%; margin: 0; }
.launch-actions { display: flex; flex-wrap: wrap; gap: 8px; margin: 12px 0 8px; } .launch-actions .start-analysis { flex: 1; min-width: 0; overflow-wrap: anywhere; } .analysis-launch>small { overflow-wrap: anywhere; display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.member-picker { margin-top: 8px; max-width: 620px; display: flex; flex-direction: column; gap: 8px; } fieldset { border: 0; padding: 0; margin: 0; min-width: 0; }
.portrait-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; } .portrait-card { min-width: 0; border-radius: 18px; padding: 16px 18px; }
.card-heading { display: flex; justify-content: space-between; flex-wrap: wrap; align-items: center; gap: 6px; padding-bottom: 9px; margin-bottom: 12px; border-bottom: 1px solid var(--hairline, rgba(22, 70, 56, 0.09)); } .card-heading h3 { margin: 0; } .card-heading small { font-size: 10px; }
.mbti-axis { margin-bottom: 15px; } .mbti-axis>span { font-size: 10px; color: var(--txt-3, #69837a); } .mbti-axis p { margin: 2px 0 5px; font-size: 11px; }
meter { display: block; width: 100%; height: 7px; border: 0; border-radius: 999px; background: var(--track-bg, rgba(202, 228, 220, 0.46)); } meter::-webkit-meter-bar { height: 7px; border: 1px solid var(--hairline, rgba(22, 70, 56, 0.09)); border-radius: 999px; background: var(--track-bg, rgba(202, 228, 220, 0.46)); } meter::-webkit-meter-optimum-value { background: linear-gradient(90deg, #24a8d6, var(--accent, #0e8254)); border-radius: 999px; } meter::-moz-meter-bar { background: linear-gradient(90deg, #24a8d6, var(--accent, #0e8254)); border-radius: 999px; }
.topic-tags { display: flex; flex-wrap: wrap; align-items: flex-start; gap: 8px; } .topic-tag { max-width: 100%; border-radius: 999px; padding: 4px 11px; } .topic-tag summary { color: inherit; overflow-wrap: anywhere; } .topic-tag[open] { width: 100%; border-radius: 14px; padding: 8px 12px; }
.summary-quote { border-left: 3px solid var(--accent, #0e8254); border-radius: 11px; padding: 8px 12px; background: var(--quote-well-bg, rgba(255, 255, 255, 0.44)); } .updated-at { display: block; margin-top: 20px; } .topics-card, .summary-card { min-height: 160px; }
details>summary { cursor: pointer; color: var(--accent, #0e8254); font-size: 11px; font-weight: 500; } details[open]>summary { margin-bottom: 10px; } .empty-portrait { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 10px; padding: 10px 0 18px; } .card-empty { min-height: 260px; display: grid; place-items: center; color: var(--txt-3, #69837a); }
.analysis-settings { margin-bottom: 16px; padding: 14px 18px; border-radius: 18px; } .analysis-settings>summary { font-size: 12px; }
.history-view { display: inline-flex; flex-direction: row; justify-content: flex-start; align-items: center; gap: 6px; margin-bottom: 8px; } .history-view input { width: auto; margin: 0; } .history-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 8px; } .history-confirmation { margin-top: 10px; padding: 12px; border: 1px solid var(--hairline, rgba(22, 70, 56, 0.09)); border-radius: 14px; background: var(--track-bg, rgba(202, 228, 220, 0.46)); }
button, input, select { font: inherit; color: inherit; }
.insight-btn { border-radius: 999px; padding: 5px 12px; cursor: pointer; color: var(--txt-1, #132921); font-weight: 500; }
button:disabled { opacity: .48; cursor: default; }
button:focus-visible, input:focus-visible, select:focus-visible { outline: 2px solid var(--accent, #0e8254); outline-offset: 2px; }
.analysis-controls { display: flex; flex-direction: column; gap: 12px; }
label { display: flex; flex-direction: column; gap: 4px; } input:not([type=checkbox]), select { display: block; min-width: 0; width: 100%; box-sizing: border-box; border: 1px solid var(--bento-border, rgba(255, 255, 255, 0.92)); background: var(--track-bg, rgba(202, 228, 220, 0.46)); color: var(--txt-1, #132921); border-radius: 12px; padding: 7px 10px; }
.date-range { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.start-analysis { border-radius: 999px; color: #ffffff; padding: 9px 16px; font-weight: 600; cursor: pointer; }
small, .muted { color: var(--txt-3, #69837a); font-size: 11px; } .tag-toggle { flex-direction: row; flex-wrap: wrap; align-items: center; gap: 6px; margin: 18px 0; } .tag-toggle small { width: 100%; }
.history, .task-detail { border-top: 1px solid var(--hairline, rgba(22, 70, 56, 0.09)); padding-top: 12px; margin-top: 16px; } h3 { display: flex; align-items: center; gap: 7px; margin: 0 0 8px; font-size: 12px; font-weight: 600; color: var(--txt-1, #132921); } h4 { margin: 20px 0 8px; color: var(--txt-1, #132921); } .section-heading { overflow-wrap: anywhere; display: flex; justify-content: space-between; align-items: center; gap: 8px; } .section-heading button { font-size: 11px; }
html[data-theme='dark'] .error { color: #fda29b; }
.error { color: var(--danger-color, #dc2626); overflow-wrap: anywhere; white-space: pre-wrap; } .score { padding: 8px 0; border-bottom: 1px solid var(--hairline, rgba(22, 70, 56, 0.09)); } p { overflow-wrap: anywhere; } ul { padding-left: 18px; }
@container (max-width: 680px) { .portrait-grid { grid-template-columns: 1fr; } .portrait-hero { flex-direction: column; align-items: stretch; padding: 16px; gap: 16px; } .dashboard-header { padding: 12px; gap: 8px; } .dashboard-title { width: 100%; flex: auto; } .insights-scroll { padding: 12px; } .date-range { grid-template-columns: 1fr; } .group-stats { gap: 14px; } }
</style>
