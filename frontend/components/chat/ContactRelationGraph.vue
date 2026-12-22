<template>
  <section
    class="session-detail-card bento-card relation-graph space-y-3 rounded-[16px] p-3.5 text-xs leading-5"
    aria-label="联系人获准资料关系图"
    data-testid="contact-relation-graph"
    :aria-busy="loading || detailLoading"
    @keydown.esc="closeDetail"
  >
    <div class="flex items-center justify-between gap-2">
      <div class="min-w-0">
        <h4 class="font-semibold">关系图 / 关系列表</h4>
        <p class="text-[11px] opacity-65">仅展示当前联系人已获准的关联资料，不扫描通讯录</p>
      </div>
      <button
        type="button"
        class="rg-btn key-glass key-glass-btn shrink-0"
        :disabled="loading || detailLoading"
        data-testid="relation-graph-refresh"
        @click="loadGraph()"
      >
        <span>{{ loading ? '核对中…' : '刷新' }}</span>
      </button>
    </div>

    <p v-if="error" role="alert" class="rounded-lg border border-red-200 dark:border-red-800 bg-red-50 dark:bg-red-950/40 p-2 text-red-700 dark:text-red-300 break-words" data-testid="relation-graph-error">
      {{ error }}
    </p>
    <p v-if="loading && !graph" role="status" data-testid="relation-graph-loading">正在核对当前联系人的获准资料与权限…</p>

    <template v-if="graph">
      <div class="flex flex-wrap items-center gap-1.5 text-[11px] opacity-75" data-testid="relation-graph-summary">
        <span>已获准节点 {{ nodes.length }} 个</span>
        <span v-if="graph.memory_status === 'app_lock_required'" class="rounded bg-amber-500/15 px-1.5 py-0.5 text-amber-700 dark:text-amber-300">
          未开启应用锁（不展示加密记忆）
        </span>
      </div>

      <!-- Interactive SVG Relation Graph (reads directly from reactive `nodes` & `edges`) -->
      <div class="rg-canvas bento-card rounded-[14px] p-2">
        <svg
          :viewBox="`0 0 ${SVG_WIDTH} ${svgHeight}`"
          class="block h-auto w-full select-none"
          role="group"
          aria-label="联系人获准资料关系图"
          data-testid="relation-graph-svg"
        >
          <line
            v-for="edge in layoutEdges"
            :key="edge.id"
            :x1="edge.x1"
            :y1="edge.y1"
            :x2="edge.x2"
            :y2="edge.y2"
            class="rg-edge"
            :class="{ 'is-active': isSelected(edge.target.node) }"
            stroke-width="1.5"
          />

          <!-- Center contact node -->
          <g class="rg-center" data-testid="relation-graph-center">
            <circle :cx="centerPoint.x" :cy="centerPoint.y" r="28" class="rg-center-circle" />
            <text :x="centerPoint.x" :y="centerPoint.y - 4" text-anchor="middle" class="rg-center-kind">联系人</text>
            <text :x="centerPoint.x" :y="centerPoint.y + 11" text-anchor="middle" class="rg-center-label">
              {{ truncateLabel(centerLabel, 7) }}
            </text>
          </g>

          <!-- Connected authorized nodes -->
          <g
            v-for="(item, index) in layoutNodes"
            :key="nodeKey(item.node)"
            :ref="el => setSvgNodeRef(el, index)"
            class="rg-node"
            :class="[`is-${item.node.kind}`, { 'is-selected': isSelected(item.node) }]"
            role="button"
            tabindex="0"
            data-testid="relation-graph-svg-node"
            :data-node-kind="item.node.kind"
            :data-node-id="item.node.id"
            :data-node-state="item.node.state"
            :aria-label="nodeAriaLabel(item.node)"
            :aria-pressed="isSelected(item.node)"
            @click="inspectNode(item.node)"
            @keydown="onNodeKeydown($event, index, 'svg', item.node)"
          >
            <circle :cx="item.x" :cy="item.y" r="22" class="rg-node-circle" />
            <text :x="item.x" :y="item.y - 3" text-anchor="middle" class="rg-node-kind">{{ shortKindLabels[item.node.kind] }}</text>
            <text :x="item.x" :y="item.y + 10" text-anchor="middle" class="rg-node-label">{{ truncateLabel(item.node.label, 6) }}</text>
          </g>
        </svg>
        <p v-if="!nodes.length" class="mt-1 text-center text-[11px] opacity-65" data-testid="relation-graph-empty">
          当前联系人暂无已获准的关联群、已确认记忆或知识资料。
        </p>
      </div>

      <!-- Keyboard-accessible equivalent list (reads the exact same `nodes` payload) -->
      <div class="space-y-1.5">
        <div class="flex items-center justify-between text-[11px] opacity-70">
          <span class="font-medium">关系列表（支持 Tab / 方向键 / Enter）</span>
          <span>{{ nodes.length }} 项</span>
        </div>
        <ul
          v-if="nodes.length"
          role="list"
          aria-label="获准资料关系列表"
          class="max-h-56 space-y-1 overflow-y-auto"
          data-testid="relation-graph-list"
        >
          <li v-for="(node, index) in nodes" :key="nodeKey(node)">
            <button
              :ref="el => setListNodeRef(el, index)"
              type="button"
              class="rg-list-item bento-card flex w-full flex-col gap-0.5 rounded-[12px] px-2.5 py-1.5 text-left transition"
              :class="{ 'is-selected key-glass key-glass-accent': isSelected(node) }"
              data-testid="relation-graph-list-item"
              :data-node-kind="node.kind"
              :data-node-id="node.id"
              :data-node-state="node.state"
              :aria-pressed="isSelected(node)"
              :disabled="detailLoading"
              @click="inspectNode(node)"
              @keydown="onNodeKeydown($event, index, 'list', node)"
            >
              <div class="flex items-center justify-between gap-1.5">
                <span class="truncate font-medium">
                  <span class="rg-badge" :class="`is-${node.kind}`">{{ kindLabels[node.kind] }}</span>
                  {{ node.label }}
                </span>
                <span class="shrink-0 rounded px-1 py-0.5 text-[10px]" :class="node.state === 'used' ? 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300' : 'bg-slate-500/15 opacity-75'">
                  {{ stateLabels[node.state] }}
                </span>
              </div>
              <span class="truncate text-[11px] opacity-65">{{ node.basis }}</span>
            </button>
          </li>
        </ul>
      </div>

      <p v-if="detailLoading" role="status" data-testid="relation-graph-detail-loading">正在重新校验权限与原资料…</p>

      <!-- Live-verified node detail panel -->
      <div
        v-if="detail"
        class="rg-detail bento-card space-y-2 rounded-[14px] p-2.5"
        role="region"
        aria-label="获准资料详情"
        data-testid="relation-graph-detail"
      >
        <div class="flex items-start justify-between gap-2">
          <div class="min-w-0">
            <div class="flex flex-wrap items-center gap-1.5">
              <span class="rg-badge" :class="`is-${detail.kind}`">{{ kindLabels[detail.kind] }}</span>
              <strong class="break-words">{{ detail.label }}</strong>
            </div>
            <p class="mt-0.5 text-[11px] opacity-70">
              状态：{{ detail.validity_label }} · {{ stateLabels[detail.state] }}
            </p>
          </div>
          <button
            type="button"
            class="rg-btn key-glass key-glass-btn shrink-0 text-[11px]"
            data-testid="relation-graph-detail-close"
            @click="closeDetail"
          >
            <span>关闭</span>
          </button>
        </div>

        <p class="text-[11px] opacity-80" data-testid="relation-graph-detail-basis">
          关联依据：{{ detail.basis }}
        </p>
        <p class="break-all font-mono text-[10px] opacity-55">
          引用标识：{{ detail.kind }}:{{ detail.id }} · 版本 {{ shortVersion(detail.version) }}
        </p>

        <!-- Authorized common group detail -->
        <template v-if="detail.kind === 'session'">
          <div class="flex items-center justify-between gap-2">
            <span class="text-[11px] opacity-75">当前联系人在该群近期文字（共 {{ detail.messages.length }} 条）</span>
            <button
              v-if="canOpenRelatedChat && detail.can_open_chat"
              type="button"
              class="rg-btn key-glass key-glass-btn text-[11px]"
              :disabled="loading || detailLoading"
              data-testid="relation-graph-open-group"
              @click="openAuthorizedGroup"
            >
              <span>打开该群聊</span>
            </button>
          </div>
          <p v-if="!detail.messages.length" class="text-[11px] opacity-65">
            该获准共同群近期窗口内暂无当前联系人文字发言。
          </p>
          <ol v-else class="max-h-48 space-y-1.5 overflow-y-auto" data-testid="relation-graph-detail-messages">
            <li v-for="msg in detail.messages" :key="msg.id" class="rounded bg-black/[0.03] dark:bg-white/[0.05] p-1.5 break-words">
              <time class="block text-[10px] opacity-60">{{ formatTime(msg.time) }}</time>
              <p class="whitespace-pre-wrap">{{ msg.excerpt }}<span v-if="msg.truncated" class="opacity-60">…</span></p>
            </li>
          </ol>
        </template>

        <!-- Confirmed contact memory detail -->
        <template v-else-if="detail.kind === 'memory'">
          <p class="whitespace-pre-wrap break-words rounded bg-black/[0.03] dark:bg-white/[0.05] p-2" data-testid="relation-graph-detail-text">
            {{ detail.text }}
          </p>
          <p v-if="detail.due_at" class="text-[11px] opacity-75">截止时间：{{ formatTime(detail.due_at) }}</p>
          <div v-if="detail.original_message" class="space-y-1 rounded border p-2 text-[11px]" data-testid="relation-graph-original-message">
            <template v-if="detail.original_message.available">
              <div class="flex items-center justify-between gap-2">
                <span class="font-medium">可回看原消息 · {{ formatTime(detail.original_message.time) }}</span>
                <button
                  v-if="detail.original_message.can_jump && detail.original_message.anchor"
                  type="button"
                  class="rg-btn key-glass key-glass-btn text-[11px]"
                  :disabled="loading || detailLoading"
                  data-testid="relation-graph-jump-original"
                  @click="jumpToOriginalMessage"
                >
                  <span>定位原消息</span>
                </button>
              </div>
              <p class="whitespace-pre-wrap break-words opacity-85">{{ detail.original_message.excerpt }}</p>
            </template>
            <p v-else class="opacity-70">{{ detail.original_message.reason || '原消息当前不可定位' }}</p>
          </div>
        </template>

        <!-- Knowledge card detail -->
        <template v-else-if="detail.kind === 'knowledge'">
          <p class="text-[11px] opacity-75">所属知识包：{{ detail.pack_title }}</p>
          <p class="whitespace-pre-wrap break-words rounded bg-black/[0.03] dark:bg-white/[0.05] p-2" data-testid="relation-graph-detail-text">
            {{ detail.text }}
          </p>
        </template>

        <!-- Specialist detail -->
        <template v-else-if="detail.kind === 'specialist'">
          <p class="whitespace-pre-wrap break-words rounded bg-black/[0.03] dark:bg-white/[0.05] p-2" data-testid="relation-graph-detail-text">
            {{ detail.text }}
          </p>
        </template>
      </div>
    </template>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, onBeforeUpdate, onMounted, ref, watch } from 'vue'
import { useAiApi } from '~/composables/useAiApi'
import { useDesktopSuspended } from '~/composables/useDesktopSuspended'
import { useSettingsDialog } from '~/composables/useSettingsDialog'

const props = defineProps({
  scope: { type: Object, required: true },
  contactName: { type: String, default: '' },
  privacyMode: { type: Boolean, default: false },
  canOpenRelatedChat: { type: Boolean, default: true },
  invalidation: { type: Object, default: () => ({ seq: 0, action: '', id: null, revision: null }) },
})

const emit = defineEmits(['open-chat', 'jump-message', 'locked'])

const SVG_WIDTH = 312
const kindLabels = { session: '关联共同群', memory: '已确认记忆', knowledge: '知识条目', specialist: '沟通专员' }
const shortKindLabels = { session: '共同群', memory: '记忆', knowledge: '知识', specialist: '专员' }
const stateLabels = { used: '本次使用', unused: '已获准' }

const api = useAiApi()
const suspended = useDesktopSuspended()
let settingsOpen = null
try {
  const dialog = typeof globalThis.useSettingsDialog === 'function'
    ? globalThis.useSettingsDialog()
    : useSettingsDialog()
  if (dialog?.open && typeof dialog.open === 'object' && 'value' in dialog.open) {
    settingsOpen = dialog.open
  }
} catch {
  settingsOpen = null
}

const graph = ref(null)
const detail = ref(null)
const selectedKey = ref('')
const loading = ref(false)
const detailLoading = ref(false)
const error = ref('')

const svgNodeRefs = ref([])
const listNodeRefs = ref([])

let loadController = null
let detailController = null
let requestSeq = 0

const nodeKey = node => `${node.kind}:${node.id}`
const isSelected = node => selectedKey.value === nodeKey(node)
const nodes = computed(() => graph.value?.nodes || [])
const edges = computed(() => graph.value?.edges || [])
const centerLabel = computed(() => graph.value?.center?.label || props.contactName || props.scope.username)
const svgHeight = computed(() => (nodes.value.length > 6 ? 256 : 224))
const centerPoint = computed(() => ({ x: SVG_WIDTH / 2, y: svgHeight.value / 2 }))

const layoutNodes = computed(() => {
  const list = nodes.value
  const total = list.length
  const { x: cx, y: cy } = centerPoint.value
  const radius = total > 6 ? 94 : 80
  return list.map((node, idx) => {
    const angle = -Math.PI / 2 + (2 * Math.PI * idx) / Math.max(1, total)
    return {
      node,
      x: Math.round(cx + radius * Math.cos(angle)),
      y: Math.round(cy + radius * Math.sin(angle)),
    }
  })
})

const layoutEdges = computed(() => {
  const byKey = new Map(layoutNodes.value.map(item => [nodeKey(item.node), item]))
  const { x: cx, y: cy } = centerPoint.value
  return edges.value
    .map(edge => {
      const target = byKey.get(`${edge.to_kind}:${edge.to_id}`)
      if (!target) return null
      return { id: edge.id, x1: cx, y1: cy, x2: target.x, y2: target.y, target }
    })
    .filter(Boolean)
})

const setSvgNodeRef = (el, index) => {
  if (el) svgNodeRefs.value[index] = el
}
const setListNodeRef = (el, index) => {
  if (el) listNodeRefs.value[index] = el
}

const truncateLabel = (value, max) => {
  const text = String(value || '')
  return text.length > max ? `${text.slice(0, max - 1)}…` : text
}
const shortVersion = value => {
  const text = String(value ?? '')
  return text.length > 12 ? `${text.slice(0, 12)}…` : text
}
const formatTime = value => {
  if (!Number.isFinite(value)) return '—'
  return new Date(value * 1000).toLocaleString('zh-CN', { hour12: false })
}
const nodeAriaLabel = node => `${kindLabels[node.kind]}：${node.label}，${stateLabels[node.state]}，${node.basis}`

const validVersion = value =>
  (typeof value === 'string' && value.trim().length > 0) || (Number.isSafeInteger(value) && value >= 0)

function verifyResponse(data, expectedSelected = null) {
  if (!data || typeof data !== 'object') throw new Error('关系图响应格式无效')
  for (const field of ['account', 'owner', 'username', 'snapshotGeneration']) {
    if (data[field] !== props.scope[field]) throw new Error('关系图与当前账号、联系人或快照不匹配')
  }
  if (!Number.isSafeInteger(data.lock_epoch) || data.lock_epoch < 0) {
    throw new Error('关系图锁状态版本无效')
  }
  if (typeof data.memory_revision !== 'string' || !/^(?:[a-f0-9]{32})?$/.test(data.memory_revision)) {
    throw new Error('关系图记忆版本无效')
  }
  if (data.center?.kind !== 'contact' || data.center?.username !== props.scope.username || !String(data.center?.label || '').trim()) {
    throw new Error('关系图中心联系人标识无效')
  }
  if (!Array.isArray(data.nodes) || !Array.isArray(data.edges)) {
    throw new Error('关系图节点或连线列表无效')
  }
  const seen = new Set()
  for (const node of data.nodes) {
    if (
      !node
      || !Object.hasOwn(kindLabels, node.kind)
      || typeof node.id !== 'string' || !node.id.trim()
      || !validVersion(node.version)
      || !Object.hasOwn(stateLabels, node.state)
      || typeof node.label !== 'string' || !node.label.trim()
      || typeof node.basis !== 'string' || !node.basis.trim()
      || node.validity !== 'valid'
    ) {
      throw new Error('关系图节点格式无效')
    }
    const key = nodeKey(node)
    if (seen.has(key)) throw new Error('关系图存在重复节点')
    seen.add(key)
  }
  for (const edge of data.edges) {
    if (!edge || typeof edge.id !== 'string' || !seen.has(`${edge.to_kind}:${edge.to_id}`)) {
      throw new Error('关系图连线引用无效')
    }
  }
  if (expectedSelected) {
    const d = data.detail
    if (
      !d
      || d.kind !== expectedSelected.kind
      || d.id !== expectedSelected.id
      || d.validity !== 'valid'
      || !validVersion(d.version)
      || !Object.hasOwn(stateLabels, d.state)
      || typeof d.basis !== 'string' || !d.basis.trim()
    ) {
      throw new Error('关系图节点详情与所选资料不匹配')
    }
    if (d.kind === 'session' && !Array.isArray(d.messages)) {
      throw new Error('关联共同群原消息响应无效')
    }
    if (d.kind !== 'session' && typeof d.text !== 'string') {
      throw new Error('获准资料详情内容无效')
    }
  } else if (data.detail !== null) {
    throw new Error('关系图列表响应不应附带未选中的详情')
  }
}

function abortLoad() {
  const ctrl = loadController
  loadController = null
  if (ctrl && !ctrl.signal.aborted) ctrl.abort()
}

function abortDetail() {
  const ctrl = detailController
  detailController = null
  if (ctrl && !ctrl.signal.aborted) ctrl.abort()
}

function closeDetail() {
  abortDetail()
  detailLoading.value = false
  detail.value = null
  selectedKey.value = ''
}

function purgeAll() {
  requestSeq += 1
  abortLoad()
  abortDetail()
  loading.value = false
  detailLoading.value = false
  graph.value = null
  detail.value = null
  selectedKey.value = ''
  error.value = ''
  svgNodeRefs.value = []
  listNodeRefs.value = []
}

function purgeNodes(predicate) {
  if (!graph.value) return
  const remainingNodes = graph.value.nodes.filter(node => !predicate(node))
  const remainingKeys = new Set(remainingNodes.map(nodeKey))
  const remainingEdges = graph.value.edges.filter(edge => remainingKeys.has(`${edge.to_kind}:${edge.to_id}`))
  graph.value = { ...graph.value, nodes: remainingNodes, edges: remainingEdges }
  if (detail.value && !remainingKeys.has(nodeKey(detail.value))) {
    detail.value = null
    selectedKey.value = ''
  } else if (selectedKey.value && !remainingKeys.has(selectedKey.value)) {
    selectedKey.value = ''
  }
}

async function loadGraph({ preserveError = false } = {}) {
  if (props.privacyMode || suspended.value) {
    purgeAll()
    return
  }
  abortLoad()
  abortDetail()
  detailLoading.value = false
  detail.value = null
  selectedKey.value = ''
  const seq = ++requestSeq
  const ctrl = new AbortController()
  loadController = ctrl
  loading.value = true
  if (!preserveError) error.value = ''
  try {
    const data = await api.request('/auto-reply/relation-graph', {
      method: 'POST',
      retry: 0,
      signal: ctrl.signal,
      body: { ...props.scope },
    })
    if (seq !== requestSeq || ctrl.signal.aborted || props.privacyMode || suspended.value) return
    verifyResponse(data, null)
    graph.value = data
  } catch (err) {
    if (seq !== requestSeq || ctrl.signal.aborted) return
    if (err.status === 423) {
      purgeAll()
      error.value = err.message || '应用已锁定，关系图已清除'
      emit('locked')
      return
    }
    graph.value = null
    detail.value = null
    selectedKey.value = ''
    error.value = err.message || '读取联系人关系图失败'
  } finally {
    if (loadController === ctrl) {
      loadController = null
      loading.value = false
    }
  }
}

async function verifyNodeLive(node) {
  if (!graph.value || !node || props.privacyMode || suspended.value) return null
  abortLoad()
  abortDetail()
  loading.value = false
  const seq = ++requestSeq
  const ctrl = new AbortController()
  detailController = ctrl
  detailLoading.value = true
  selectedKey.value = nodeKey(node)
  error.value = ''
  const selection = { kind: node.kind, id: node.id, version: node.version }
  try {
    const data = await api.request('/auto-reply/relation-graph', {
      method: 'POST',
      retry: 0,
      signal: ctrl.signal,
      body: {
        ...props.scope,
        lock_epoch: graph.value.lock_epoch,
        memory_revision: graph.value.memory_revision,
        selected: selection,
      },
    })
    if (seq !== requestSeq || ctrl.signal.aborted || props.privacyMode || suspended.value) return null
    verifyResponse(data, selection)
    graph.value = data
    detail.value = data.detail
    return data.detail
  } catch (err) {
    if (seq !== requestSeq || ctrl.signal.aborted) return null
    detail.value = null
    selectedKey.value = ''
    if (err.status === 423) {
      purgeAll()
      error.value = err.message || '应用已锁定，关系图已清除'
      emit('locked')
      return null
    }
    if (err.status === 403 || err.status === 409) {
      // Immediately purge the invalidated node from both SVG & list, then refresh live graph.
      purgeNodes(item => item.kind === node.kind && item.id === node.id)
      error.value = err.message || '所选资料授权或版本已失效，已从关系图移除'
      void loadGraph({ preserveError: true })
      return null
    }
    detail.value = null
    error.value = err.message || '核对节点原资料失败'
    return null
  } finally {
    if (detailController === ctrl) {
      detailController = null
      detailLoading.value = false
    }
  }
}

async function inspectNode(node) {
  detail.value = null
  await verifyNodeLive(node)
}

async function openAuthorizedGroup() {
  const current = detail.value
  if (!current || current.kind !== 'session') return
  const verified = await verifyNodeLive(current)
  if (!verified || verified.kind !== 'session') return
  if (!verified.can_open_chat || !verified.chat) {
    detail.value = null
    selectedKey.value = ''
    error.value = '该关联群聊当前不可打开'
    return
  }
  emit('open-chat', { username: verified.chat, displayName: verified.label, isGroup: true })
}

async function jumpToOriginalMessage() {
  const current = detail.value
  if (!current || current.kind !== 'memory') return
  const verified = await verifyNodeLive(current)
  if (!verified || verified.kind !== 'memory') return
  const orig = verified.original_message
  if (!orig || !orig.available || !orig.can_jump || !orig.anchor) {
    error.value = orig?.reason || '原消息已不可定位，无法跳转'
    return
  }
  emit('jump-message', orig.anchor, '关系图来源')
}

function onNodeKeydown(event, index, surface, node) {
  const total = nodes.value.length
  if (!total) return
  if (event.key === 'Enter' || event.key === ' ') {
    event.preventDefault()
    void inspectNode(node)
    return
  }
  if (event.key === 'Escape') {
    event.preventDefault()
    closeDetail()
    return
  }
  let nextIndex = null
  if (event.key === 'ArrowDown' || event.key === 'ArrowRight') nextIndex = (index + 1) % total
  else if (event.key === 'ArrowUp' || event.key === 'ArrowLeft') nextIndex = (index - 1 + total) % total
  else if (event.key === 'Home') nextIndex = 0
  else if (event.key === 'End') nextIndex = total - 1
  if (nextIndex !== null) {
    event.preventDefault()
    const pool = surface === 'svg' ? svgNodeRefs.value : listNodeRefs.value
    pool[nextIndex]?.focus?.()
  }
}

watch(
  () => props.invalidation?.seq,
  seq => {
    if (!seq) return
    const action = props.invalidation?.action || ''
    const targetId = props.invalidation?.id
    if (action === 'locked') {
      purgeAll()
      error.value = '应用已锁定，关系图已清除。'
      return
    }
    abortDetail()
    detailLoading.value = false
    if (action === 'reject' && targetId != null) {
      if (detail.value?.kind === 'memory') {
        detail.value = null
        selectedKey.value = ''
      }
      purgeNodes(item => item.kind === 'memory' && item.id === String(targetId))
    } else if (action === 'clear') {
      if (detail.value?.kind === 'memory') {
        detail.value = null
        selectedKey.value = ''
      }
      purgeNodes(item => item.kind === 'memory')
    } else {
      detail.value = null
      selectedKey.value = ''
    }
    void loadGraph()
  },
  { flush: 'sync' },
)

if (settingsOpen) {
  watch(
    settingsOpen,
    (isOpen, wasOpen) => {
      if (wasOpen && !isOpen) {
        closeDetail()
        if (!props.privacyMode && !suspended.value) {
          void loadGraph()
        }
      }
    },
    { flush: 'sync' },
  )
}

watch(
  [
    () => props.scope.account,
    () => props.scope.owner,
    () => props.scope.username,
    () => props.scope.snapshotGeneration,
    () => props.privacyMode,
    suspended,
  ],
  () => {
    purgeAll()
    if (!props.privacyMode && !suspended.value) {
      void loadGraph()
    }
  },
  { flush: 'sync' },
)

onBeforeUpdate(() => {
  svgNodeRefs.value = []
  listNodeRefs.value = []
})

onMounted(() => {
  void loadGraph()
})

onBeforeUnmount(() => {
  purgeAll()
})

defineExpose({
  graph,
  detail,
  loadGraph,
  inspectNode,
  purgeAll,
})
</script>

<style scoped>
.relation-graph {
  color: var(--txt-1, var(--app-text-primary, #132921));
}
.rg-btn {
  border-radius: 999px;
  padding: 2px 9px;
  color: var(--txt-1, inherit);
}
.rg-btn:enabled:hover {
  color: var(--accent, #0e8254);
}
.rg-btn:disabled {
  opacity: 0.45;
}
.rg-canvas,
.rg-detail,
.rg-list-item {
  border-color: var(--bento-border, var(--island-border, #dce7e2));
}
.rg-edge {
  stroke: color-mix(in srgb, var(--txt-3, #69837a) 50%, transparent);
}
.rg-edge.is-active {
  stroke: var(--accent, #0e8254);
  stroke-width: 2.2;
}
.rg-center-circle {
  fill: var(--accent-soft, rgba(18, 158, 104, 0.14));
  stroke: var(--accent, #0e8254);
  stroke-width: 2;
}
.rg-center-kind,
.rg-node-kind {
  font-size: 9px;
  fill: currentColor;
  opacity: 0.72;
}
.rg-center-label,
.rg-node-label {
  font-size: 10px;
  font-weight: 600;
  fill: currentColor;
}
.rg-node {
  cursor: pointer;
  outline: none;
}
.rg-node:focus .rg-node-circle,
.rg-node.is-selected .rg-node-circle {
  stroke-width: 2.6;
}
.rg-node-circle {
  stroke-width: 1.5;
}
.rg-node.is-session .rg-node-circle {
  fill: var(--accent-soft, rgba(18, 158, 104, 0.14));
  stroke: var(--accent, #0e8254);
}
.rg-node.is-memory .rg-node-circle {
  fill: rgba(37, 99, 235, 0.12);
  stroke: #2563eb;
}
.rg-node.is-knowledge .rg-node-circle {
  fill: color-mix(in srgb, var(--ai-accent, #b5611a) 14%, transparent);
  stroke: var(--ai-accent, #b5611a);
}
.rg-node.is-specialist .rg-node-circle {
  fill: rgba(124, 58, 237, 0.12);
  stroke: #7c3aed;
}
.rg-list-item:not(.is-selected):hover:not(:disabled) {
  border-color: var(--accent, #0e8254);
}
.rg-badge {
  display: inline-block;
  margin-right: 4px;
  border-radius: 999px;
  padding: 0 5px;
  font-size: 10px;
  font-weight: 500;
}
.rg-badge.is-session {
  background: var(--accent-soft, rgba(18, 158, 104, 0.14));
  color: var(--accent, #0e8254);
}
.rg-badge.is-memory {
  background: rgba(37, 99, 235, 0.14);
  color: #2563eb;
}
.rg-badge.is-knowledge {
  background: color-mix(in srgb, var(--ai-accent, #b5611a) 14%, transparent);
  color: var(--ai-accent, #b5611a);
}
.rg-badge.is-specialist {
  background: rgba(124, 58, 237, 0.14);
  color: #7c3aed;
}
</style>
