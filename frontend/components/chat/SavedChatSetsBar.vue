<template>
  <section class="saved-chat-sets" aria-label="本地会话组合">
    <div class="saved-chat-sets__bar">
      <div class="saved-chat-sets__heading">
        <strong>本地会话组合</strong>
        <span v-if="sets.length" class="saved-chat-sets__count">{{ sets.length }}</span>
      </div>
      <div class="saved-chat-sets__bar-actions">
        <button
          type="button"
          class="saved-chat-sets__ghost-btn"
          aria-label="保存当前选择为会话组合"
          :disabled="disabled || saving || !account || creatableUsernames.length === 0"
          :title="creatableUsernames.length ? '将当前已选会话保存为本地复用组合' : '请先勾选至少 1 个会话'"
          @click="toggleCreate"
        >
          保存当前选择
        </button>
      </div>
    </div>

    <div v-if="loading" class="saved-chat-sets__status" role="status">正在加载本地会话组合…</div>

    <div v-if="displayError" class="saved-chat-sets__error" role="alert">
      <span>{{ displayError }}</span>
      <button
        v-if="error"
        type="button"
        class="saved-chat-sets__link-btn"
        aria-label="重试加载会话组合"
        :disabled="disabled || loading"
        @click="reload"
      >
        重试
      </button>
    </div>

    <div v-if="createOpen" class="saved-chat-sets__panel" data-testid="chat-set-create-panel">
      <div class="saved-chat-sets__panel-title">保存当前已选的 {{ creatableUsernames.length }} 个会话</div>
      <div class="saved-chat-sets__note">仅保存在本机当前账号，不会创建或修改微信群。</div>
      <div class="saved-chat-sets__inline-row">
        <input
          v-model="createName"
          type="text"
          :maxlength="MAX_CHAT_SET_NAME_LENGTH"
          placeholder="输入组合名称（1-48 字）"
          aria-label="新会话组合名称"
          :disabled="disabled || saving"
          @keydown.enter="onCreateEnter"
        />
        <button
          type="button"
          class="saved-chat-sets__primary-btn"
          aria-label="保存新会话组合"
          :disabled="disabled || saving || !createName.trim() || creatableUsernames.length === 0"
          @click="submitCreate"
        >
          {{ saving ? '保存中…' : '保存' }}
        </button>
        <button
          type="button"
          class="saved-chat-sets__ghost-btn"
          aria-label="取消新建会话组合"
          :disabled="saving"
          @click="cancelCreate"
        >
          取消
        </button>
      </div>
    </div>

    <div v-if="sets.length" class="saved-chat-sets__list" data-testid="chat-set-list">
      <div
        v-for="item in sets"
        :key="item.id"
        class="saved-chat-sets__item"
        :class="{ 'is-active': expandedSetId === item.id }"
      >
        <button
          type="button"
          class="saved-chat-sets__select-btn"
          :aria-label="`选择会话组合：${item.name}`"
          :aria-expanded="expandedSetId === item.id"
          :disabled="disabled"
          @click="toggleExpand(item)"
        >
          <span class="saved-chat-sets__set-name" :class="{ 'privacy-blur': privacyMode }">{{ item.name }}</span>
          <span class="saved-chat-sets__badge">{{ item.usernames.length }}</span>
        </button>
        <div class="saved-chat-sets__item-actions">
          <button
            type="button"
            class="saved-chat-sets__action-btn"
            :aria-label="`重命名会话组合：${item.name}`"
            :disabled="disabled || saving"
            @click="startRename(item)"
          >
            重命名
          </button>
          <button
            type="button"
            class="saved-chat-sets__action-btn"
            :aria-label="`编辑会话组合成员：${item.name}`"
            :disabled="disabled || saving"
            @click="startEditMembers(item)"
          >
            编辑成员
          </button>
          <button
            type="button"
            class="saved-chat-sets__action-btn saved-chat-sets__action-btn--danger"
            :aria-label="`删除会话组合：${item.name}`"
            :disabled="disabled || saving"
            @click="startDelete(item)"
          >
            删除
          </button>
        </div>
      </div>
    </div>
    <div v-else-if="!loading && !error && account && !createOpen" class="saved-chat-sets__empty">
      暂无已保存组合，勾选会话后可保存供聊天助手、批量总结和导出复用。
    </div>

    <div v-if="renamingSet" class="saved-chat-sets__panel" data-testid="chat-set-rename-panel">
      <div class="saved-chat-sets__panel-title">
        重命名组合：<span :class="{ 'privacy-blur': privacyMode }">{{ renamingSet.name }}</span>
      </div>
      <div class="saved-chat-sets__inline-row">
        <input
          v-model="renameValue"
          type="text"
          :maxlength="MAX_CHAT_SET_NAME_LENGTH"
          placeholder="输入新名称（1-48 字）"
          aria-label="修改会话组合名称"
          :disabled="disabled || saving"
          @keydown.enter="onRenameEnter"
        />
        <button
          type="button"
          class="saved-chat-sets__primary-btn"
          aria-label="保存会话组合名称"
          :disabled="disabled || saving || !renameValue.trim()"
          @click="submitRename"
        >
          保存名称
        </button>
        <button
          type="button"
          class="saved-chat-sets__ghost-btn"
          aria-label="取消重命名会话组合"
          :disabled="saving"
          @click="cancelRename"
        >
          取消
        </button>
      </div>
    </div>

    <div v-if="editingSet" class="saved-chat-sets__panel" data-testid="chat-set-edit-members-panel">
      <div class="saved-chat-sets__panel-head">
        <span class="saved-chat-sets__panel-title">
          编辑成员：<span :class="{ 'privacy-blur': privacyMode }">{{ editingSet.name }}</span>
        </span>
        <button
          v-if="creatableUsernames.length"
          type="button"
          class="saved-chat-sets__link-btn"
          aria-label="使用当前勾选替换组合成员"
          :disabled="disabled || saving"
          @click="replaceEditMembersWithSelected"
        >
          同步为当前勾选（{{ creatableUsernames.length }}）
        </button>
      </div>
      <div class="saved-chat-sets__note">修改组合仅影响今后使用，不会改变已有任务、对话、授权或自动回复范围。</div>
      <input
        v-model="editQuery"
        type="search"
        class="saved-chat-sets__search"
        placeholder="筛选成员或可添加会话"
        aria-label="筛选会话组合成员"
        :disabled="disabled || saving"
      />
      <div class="saved-chat-sets__member-list">
        <label
          v-for="entry in filteredEditEntries"
          :key="entry.username"
          class="saved-chat-sets__member-row"
        >
          <input
            type="checkbox"
            :data-edit-member="entry.username"
            :checked="editMembers.includes(entry.username)"
            :disabled="disabled || saving"
            :aria-label="`成员：${entry.name}`"
            @change="toggleEditMember(entry.username, $event.target.checked)"
          />
          <span class="saved-chat-sets__member-name" :class="{ 'privacy-blur': privacyMode }">{{ entry.name }}</span>
          <span class="saved-chat-sets__tag">{{ entry.isGroup ? '群聊' : '联系人' }}</span>
          <span v-if="entry.missing" class="saved-chat-sets__tag saved-chat-sets__tag--warn">已失效</span>
          <span v-else-if="!entry.supported" class="saved-chat-sets__tag saved-chat-sets__tag--warn">当前不支持</span>
        </label>
        <div v-if="!filteredEditEntries.length" class="saved-chat-sets__empty">没有匹配的会话</div>
      </div>
      <div v-if="editMembers.length === 0" class="saved-chat-sets__blocked" role="status">
        组合至少需保留 1 个会话。
      </div>
      <div class="saved-chat-sets__panel-actions">
        <button
          type="button"
          class="saved-chat-sets__ghost-btn"
          aria-label="取消编辑会话组合成员"
          :disabled="saving"
          @click="cancelEditMembers"
        >
          取消
        </button>
        <button
          type="button"
          class="saved-chat-sets__primary-btn"
          aria-label="保存会话组合成员"
          :disabled="disabled || saving || editMembers.length === 0"
          @click="submitEditMembers"
        >
          保存成员（{{ editMembers.length }}）
        </button>
      </div>
    </div>

    <div v-if="deletingSet" class="saved-chat-sets__panel saved-chat-sets__panel--danger" data-testid="chat-set-delete-panel">
      <div class="saved-chat-sets__panel-title">
        确认删除组合「<span :class="{ 'privacy-blur': privacyMode }">{{ deletingSet.name }}</span>」？
      </div>
      <div class="saved-chat-sets__note">仅删除本机保存的组合名单，不影响已有任务、对话、授权或微信群。</div>
      <div class="saved-chat-sets__panel-actions">
        <button
          type="button"
          class="saved-chat-sets__ghost-btn"
          aria-label="取消删除会话组合"
          :disabled="saving"
          @click="cancelDelete"
        >
          取消
        </button>
        <button
          type="button"
          class="saved-chat-sets__danger-btn"
          aria-label="确认删除会话组合"
          :disabled="disabled || saving"
          @click="confirmDelete"
        >
          确认删除
        </button>
      </div>
    </div>

    <div v-if="expandedSet" class="saved-chat-sets__panel saved-chat-sets__preview" data-testid="chat-set-preview-panel">
      <div class="saved-chat-sets__panel-head">
        <span class="saved-chat-sets__panel-title">
          确认展开名单：<span :class="{ 'privacy-blur': privacyMode }">{{ expandedSet.name }}</span>
        </span>
        <span class="saved-chat-sets__summary">
          有效 {{ effectiveValidSelection.length }}
          <template v-if="expansion.missing.length"> · 缺失 {{ expansion.missing.length }}</template>
          <template v-if="expansion.unsupported.length"> · 不支持 {{ expansion.unsupported.length }}</template>
        </span>
      </div>

      <div v-if="previewSelectableRows.length" class="saved-chat-sets__group" data-testid="chat-set-valid-list">
        <div class="saved-chat-sets__group-title">可用会话（可本次临时取消或添加，不修改已保存组合）</div>
        <div class="saved-chat-sets__member-list">
          <label
            v-for="item in previewSelectableRows"
            :key="item.username"
            class="saved-chat-sets__member-row"
          >
            <input
              type="checkbox"
              :data-preview-member="item.username"
              :checked="isPreviewMemberChecked(item.username)"
              :disabled="disabled"
              :aria-label="`本次应用：${item.name}`"
              @change="togglePreviewMember(item.username, $event.target.checked)"
            />
            <span class="saved-chat-sets__member-name" :class="{ 'privacy-blur': privacyMode }">{{ item.name }}</span>
            <span class="saved-chat-sets__tag">{{ item.isGroup ? '群聊' : '联系人' }}</span>
            <span v-if="item.temporary" class="saved-chat-sets__tag saved-chat-sets__tag--accent">本次临时</span>
          </label>
        </div>
      </div>

      <div v-if="addableCandidates.length" class="saved-chat-sets__temp-add">
        <select
          v-model="tempAddUsername"
          aria-label="临时添加会话"
          :class="{ 'privacy-blur': privacyMode }"
          :disabled="disabled"
        >
          <option value="">本次临时添加其他有效会话…</option>
          <option v-for="cand in addableCandidates" :key="cand.username" :value="cand.username">
            {{ cand.name }}（{{ cand.isGroup ? '群聊' : '联系人' }}）
          </option>
        </select>
        <button
          type="button"
          class="saved-chat-sets__ghost-btn"
          aria-label="添加到本次选择"
          :disabled="disabled || !tempAddUsername"
          @click="addTemporaryCandidate"
        >
          添加
        </button>
      </div>

      <div v-if="expansion.missing.length" class="saved-chat-sets__group saved-chat-sets__group--warn" data-testid="chat-set-missing-list">
        <div class="saved-chat-sets__group-title">已失效或不可访问（{{ expansion.missing.length }}，不会加入本次选择）</div>
        <ul class="saved-chat-sets__issue-list">
          <li v-for="item in expansion.missing" :key="item.username">
            <span class="saved-chat-sets__member-name" :class="{ 'privacy-blur': privacyMode }">{{ item.username }}</span>
            <span class="saved-chat-sets__issue-reason">{{ item.reason }}</span>
          </li>
        </ul>
      </div>

      <div v-if="expansion.unsupported.length" class="saved-chat-sets__group saved-chat-sets__group--warn" data-testid="chat-set-unsupported-list">
        <div class="saved-chat-sets__group-title">当前功能不支持（{{ expansion.unsupported.length }}，不会加入本次选择）</div>
        <ul class="saved-chat-sets__issue-list">
          <li v-for="item in expansion.unsupported" :key="item.username">
            <span class="saved-chat-sets__member-name" :class="{ 'privacy-blur': privacyMode }">{{ item.name }}</span>
            <span class="saved-chat-sets__issue-reason">{{ item.reason }}</span>
          </li>
        </ul>
      </div>

      <div
        v-if="effectiveValidSelection.length === 0"
        class="saved-chat-sets__blocked"
        role="status"
        data-testid="chat-set-empty-block"
      >
        没有可应用的有效会话，已阻止确认（不会扩大为全部会话）。
      </div>

      <div class="saved-chat-sets__panel-actions">
        <button
          type="button"
          class="saved-chat-sets__ghost-btn"
          aria-label="取消应用会话组合"
          @click="closeExpand"
        >
          取消
        </button>
        <button
          type="button"
          class="saved-chat-sets__primary-btn"
          aria-label="确认应用会话组合"
          :disabled="disabled || effectiveValidSelection.length === 0"
          @click="confirmApply"
        >
          确认应用（{{ effectiveValidSelection.length }}）
        </button>
      </div>
    </div>
  </section>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import {
  MAX_CHAT_SET_NAME_LENGTH,
  dedupeChatSetUsernames,
  expandChatSetMembers,
  normalizeChatSetCandidate,
  useSavedChatSets,
} from '~/composables/chat/useSavedChatSets'
import { isImeComposing } from '~/utils/ime'

const props = defineProps({
  account: { type: String, default: '' },
  candidates: { type: Array, default: () => [] },
  selected: { type: Array, default: () => [] },
  privacyMode: { type: Boolean, default: false },
  disabled: { type: Boolean, default: false },
})

const emit = defineEmits(['apply', 'error'])

const { sets, loading, saving, error, load, createSet, updateSet, deleteSet } = useSavedChatSets(
  () => props.account,
  { onError: message => emit('error', message) },
)

const localError = ref('')
const displayError = computed(() => localError.value || error.value)

const createOpen = ref(false)
const createName = ref('')

const renamingSetId = ref('')
const renameValue = ref('')

const editingSetId = ref('')
const editMembers = ref([])
const editQuery = ref('')

const deletingSetId = ref('')

const expandedSetId = ref('')
const removedFromPreview = ref([])
const tempAddedUsernames = ref([])
const tempAddUsername = ref('')

const normalizedCandidates = computed(() => {
  const seen = new Set()
  const list = []
  for (const raw of Array.isArray(props.candidates) ? props.candidates : []) {
    const cand = normalizeChatSetCandidate(raw)
    if (!cand || seen.has(cand.username)) continue
    seen.add(cand.username)
    list.push(cand)
  }
  return list
})

const candidateByUsername = computed(() => {
  const map = new Map()
  for (const cand of normalizedCandidates.value) {
    map.set(cand.username, cand)
  }
  return map
})

const creatableUsernames = computed(() => dedupeChatSetUsernames(props.selected))

const renamingSet = computed(() => sets.value.find(item => item.id === renamingSetId.value) || null)
const editingSet = computed(() => sets.value.find(item => item.id === editingSetId.value) || null)
const deletingSet = computed(() => sets.value.find(item => item.id === deletingSetId.value) || null)
const expandedSet = computed(() => sets.value.find(item => item.id === expandedSetId.value) || null)

const expansion = computed(() => {
  if (!expandedSet.value) {
    return { valid: [], unsupported: [], missing: [], byUsername: candidateByUsername.value }
  }
  return expandChatSetMembers(expandedSet.value.usernames, normalizedCandidates.value)
})

const previewSelectableRows = computed(() => {
  if (!expandedSet.value) return []
  const baseValid = expansion.value.valid.map(item => ({ ...item, temporary: false }))
  const baseIds = new Set(baseValid.map(item => item.username))
  const extras = []
  for (const username of tempAddedUsernames.value) {
    if (baseIds.has(username)) continue
    const cand = candidateByUsername.value.get(username)
    if (cand && cand.supported) {
      extras.push({ ...cand, temporary: true })
    }
  }
  return [...baseValid, ...extras]
})

const effectiveValidSelection = computed(() => {
  if (!expandedSet.value) return []
  const removed = new Set(removedFromPreview.value)
  const result = []
  for (const item of expansion.value.valid) {
    if (!removed.has(item.username)) result.push(item.username)
  }
  const existing = new Set(result)
  for (const username of tempAddedUsernames.value) {
    if (existing.has(username)) continue
    const cand = candidateByUsername.value.get(username)
    if (cand && cand.supported) {
      existing.add(username)
      result.push(username)
    }
  }
  return result
})

const addableCandidates = computed(() => {
  if (!expandedSet.value) return []
  const present = new Set(previewSelectableRows.value.map(item => item.username))
  return normalizedCandidates.value.filter(cand => cand.supported && !present.has(cand.username))
})

const filteredEditEntries = computed(() => {
  if (!editingSet.value) return []
  const entries = []
  const seen = new Set()
  for (const username of editingSet.value.usernames) {
    if (seen.has(username)) continue
    seen.add(username)
    const cand = candidateByUsername.value.get(username)
    entries.push(
      cand
        ? { ...cand, missing: false }
        : {
            username,
            name: username,
            displayName: username,
            isGroup: username.endsWith('@chatroom'),
            supported: false,
            reason: '',
            missing: true,
          },
    )
  }
  for (const cand of normalizedCandidates.value) {
    if (seen.has(cand.username)) continue
    seen.add(cand.username)
    entries.push({ ...cand, missing: false })
  }
  const keyword = editQuery.value.trim().toLowerCase()
  if (!keyword) return entries
  return entries.filter(entry =>
    `${entry.name} ${entry.displayName} ${entry.username}`.toLowerCase().includes(keyword),
  )
})

const closeAllPanels = () => {
  createOpen.value = false
  createName.value = ''
  renamingSetId.value = ''
  renameValue.value = ''
  editingSetId.value = ''
  editMembers.value = []
  editQuery.value = ''
  deletingSetId.value = ''
  expandedSetId.value = ''
  removedFromPreview.value = []
  tempAddedUsernames.value = []
  tempAddUsername.value = ''
  localError.value = ''
}

const reportLocalError = (message) => {
  localError.value = message
  emit('error', message)
}

const reload = () => {
  localError.value = ''
  void load()
}

const toggleCreate = () => {
  if (props.disabled || saving.value || !props.account || !creatableUsernames.value.length) return
  if (createOpen.value) {
    cancelCreate()
    return
  }
  closeAllPanels()
  createOpen.value = true
}

const cancelCreate = () => {
  createOpen.value = false
  createName.value = ''
  localError.value = ''
}

const onCreateEnter = (event) => {
  if (isImeComposing(event)) return
  event.preventDefault()
  void submitCreate()
}

const onRenameEnter = (event) => {
  if (isImeComposing(event)) return
  event.preventDefault()
  void submitRename()
}

const submitCreate = async () => {
  if (props.disabled || saving.value) return
  const cleaned = createName.value.trim()
  if (!cleaned || cleaned.length > MAX_CHAT_SET_NAME_LENGTH) {
    reportLocalError(`组合名称需为 1-${MAX_CHAT_SET_NAME_LENGTH} 个非空字符`)
    return
  }
  if (!creatableUsernames.value.length) {
    reportLocalError('请先勾选至少 1 个会话再保存组合')
    return
  }
  localError.value = ''
  try {
    await createSet({ name: cleaned, usernames: creatableUsernames.value })
    cancelCreate()
  } catch {
    // Error state and event already reported by useSavedChatSets.
  }
}

const toggleExpand = (item) => {
  if (props.disabled) return
  if (expandedSetId.value === item.id) {
    closeExpand()
    return
  }
  closeAllPanels()
  expandedSetId.value = item.id
  removedFromPreview.value = []
  tempAddedUsernames.value = []
  tempAddUsername.value = ''
}

const closeExpand = () => {
  expandedSetId.value = ''
  removedFromPreview.value = []
  tempAddedUsernames.value = []
  tempAddUsername.value = ''
  localError.value = ''
}

const isPreviewMemberChecked = (username) => {
  if (tempAddedUsernames.value.includes(username)) return true
  return !removedFromPreview.value.includes(username)
}

const togglePreviewMember = (username, checked) => {
  if (props.disabled) return
  const inBase = expansion.value.valid.some(item => item.username === username)
  if (inBase) {
    if (checked) {
      removedFromPreview.value = removedFromPreview.value.filter(u => u !== username)
    } else if (!removedFromPreview.value.includes(username)) {
      removedFromPreview.value = [...removedFromPreview.value, username]
    }
    return
  }
  if (!checked) {
    tempAddedUsernames.value = tempAddedUsernames.value.filter(u => u !== username)
  } else if (!tempAddedUsernames.value.includes(username)) {
    tempAddedUsernames.value = [...tempAddedUsernames.value, username]
  }
}

const addTemporaryCandidate = () => {
  if (props.disabled) return
  const username = tempAddUsername.value
  if (!username) return
  const cand = candidateByUsername.value.get(username)
  if (!cand || !cand.supported) return
  if (expansion.value.valid.some(item => item.username === username)) {
    removedFromPreview.value = removedFromPreview.value.filter(u => u !== username)
  } else if (!tempAddedUsernames.value.includes(username)) {
    tempAddedUsernames.value = [...tempAddedUsernames.value, username]
  }
  tempAddUsername.value = ''
}

const confirmApply = () => {
  if (props.disabled || effectiveValidSelection.value.length === 0) return
  const confirmed = [...effectiveValidSelection.value]
  closeExpand()
  emit('apply', confirmed)
}

const startRename = (item) => {
  if (props.disabled || saving.value) return
  closeAllPanels()
  renamingSetId.value = item.id
  renameValue.value = item.name
}

const cancelRename = () => {
  renamingSetId.value = ''
  renameValue.value = ''
  localError.value = ''
}

const submitRename = async () => {
  if (props.disabled || saving.value || !renamingSet.value) return
  const cleaned = renameValue.value.trim()
  if (!cleaned || cleaned.length > MAX_CHAT_SET_NAME_LENGTH) {
    reportLocalError(`组合名称需为 1-${MAX_CHAT_SET_NAME_LENGTH} 个非空字符`)
    return
  }
  localError.value = ''
  try {
    await updateSet(renamingSet.value.id, {
      name: cleaned,
      revision: renamingSet.value.revision,
    })
    cancelRename()
  } catch {
    // Handled by useSavedChatSets.
  }
}

const startEditMembers = (item) => {
  if (props.disabled || saving.value) return
  closeAllPanels()
  editingSetId.value = item.id
  editMembers.value = [...item.usernames]
  editQuery.value = ''
}

const cancelEditMembers = () => {
  editingSetId.value = ''
  editMembers.value = []
  editQuery.value = ''
  localError.value = ''
}

const toggleEditMember = (username, checked) => {
  if (checked) {
    if (!editMembers.value.includes(username)) {
      editMembers.value = [...editMembers.value, username]
    }
  } else {
    editMembers.value = editMembers.value.filter(u => u !== username)
  }
}

const replaceEditMembersWithSelected = () => {
  if (!creatableUsernames.value.length) return
  editMembers.value = [...creatableUsernames.value]
}

const submitEditMembers = async () => {
  if (props.disabled || saving.value || !editingSet.value) return
  const deduped = dedupeChatSetUsernames(editMembers.value)
  if (!deduped.length) {
    reportLocalError('组合至少需保留 1 个会话')
    return
  }
  localError.value = ''
  try {
    await updateSet(editingSet.value.id, {
      usernames: deduped,
      revision: editingSet.value.revision,
    })
    cancelEditMembers()
  } catch {
    // Handled by useSavedChatSets.
  }
}

const startDelete = (item) => {
  if (props.disabled || saving.value) return
  closeAllPanels()
  deletingSetId.value = item.id
}

const cancelDelete = () => {
  deletingSetId.value = ''
  localError.value = ''
}

const confirmDelete = async () => {
  if (props.disabled || saving.value || !deletingSet.value) return
  localError.value = ''
  try {
    await deleteSet(deletingSet.value.id)
    cancelDelete()
  } catch {
    // Handled by useSavedChatSets.
  }
}

watch(() => props.account, () => {
  closeAllPanels()
}, { flush: 'sync' })

watch(() => props.account, (nextAccount) => {
  if (nextAccount && String(nextAccount).trim()) {
    void load()
  }
}, { immediate: true })
</script>

<style scoped>
.saved-chat-sets {
  margin: 0 0 10px;
  padding: 9px 10px;
  border: 1px solid var(--app-border, #e2e6ea);
  border-radius: 8px;
  background: var(--app-surface-soft, #f7f8fa);
  color: var(--app-text-primary, #25352d);
  font-size: 12px;
  line-height: 1.45;
}

.saved-chat-sets__bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.saved-chat-sets__heading {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.saved-chat-sets__heading strong {
  font-size: 12px;
  font-weight: 600;
}

.saved-chat-sets__count,
.saved-chat-sets__badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 18px;
  height: 18px;
  padding: 0 5px;
  border-radius: 999px;
  background: color-mix(in srgb, var(--app-accent, #079b57) 14%, transparent);
  color: var(--app-accent, #079b57);
  font-size: 11px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.saved-chat-sets__status,
.saved-chat-sets__empty,
.saved-chat-sets__note {
  margin-top: 6px;
  color: var(--app-text-secondary, #6b7680);
  font-size: 11px;
}

.saved-chat-sets__error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: 6px;
  padding: 6px 8px;
  border-radius: 6px;
  background: #fff2f1;
  color: #b42318;
  font-size: 11px;
}

.saved-chat-sets__list {
  display: flex;
  flex-direction: column;
  gap: 5px;
  margin-top: 8px;
  max-height: 140px;
  overflow-y: auto;
  scrollbar-width: thin;
}

.saved-chat-sets__item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  padding: 4px 6px;
  border: 1px solid var(--app-border, #e2e6ea);
  border-radius: 6px;
  background: var(--app-surface-bg, #fff);
}

.saved-chat-sets__item.is-active {
  border-color: var(--app-accent, #079b57);
}

.saved-chat-sets__select-btn {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: 1;
  min-width: 0;
  padding: 2px 4px;
  border: 0;
  background: transparent;
  color: inherit;
  font: inherit;
  text-align: left;
  cursor: pointer;
}

.saved-chat-sets__select-btn:hover:not(:disabled) {
  color: var(--app-accent, #079b57);
}

.saved-chat-sets__set-name,
.saved-chat-sets__member-name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.saved-chat-sets__item-actions {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}

.saved-chat-sets__action-btn,
.saved-chat-sets__link-btn {
  padding: 2px 5px;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: var(--app-text-secondary, #6b7680);
  font-size: 11px;
  cursor: pointer;
  white-space: nowrap;
}

.saved-chat-sets__action-btn:hover:not(:disabled),
.saved-chat-sets__link-btn:hover:not(:disabled) {
  background: color-mix(in srgb, var(--app-accent, #079b57) 10%, transparent);
  color: var(--app-accent, #079b57);
}

.saved-chat-sets__action-btn--danger:hover:not(:disabled) {
  background: #fff2f1;
  color: #b42318;
}

.saved-chat-sets .saved-chat-sets__ghost-btn,
.saved-chat-sets .saved-chat-sets__primary-btn,
.saved-chat-sets .saved-chat-sets__danger-btn {
  padding: 4px 9px;
  border-radius: 6px;
  font-size: 11px;
  font-weight: 500;
  cursor: pointer;
  white-space: nowrap;
}

.saved-chat-sets .saved-chat-sets__ghost-btn {
  border: 1px solid var(--app-border, #d8dee4);
  background: var(--app-surface-bg, #fff);
  color: inherit;
}

.saved-chat-sets .saved-chat-sets__ghost-btn:hover:not(:disabled) {
  background: var(--app-surface-soft, #f0f4f2);
}

.saved-chat-sets .saved-chat-sets__primary-btn {
  border: 1px solid var(--app-accent, #079b57);
  background: var(--app-accent, #079b57);
  color: #fff;
}

.saved-chat-sets .saved-chat-sets__primary-btn:hover:not(:disabled) {
  background: color-mix(in srgb, var(--app-accent, #079b57) 88%, #000);
  color: #fff;
}

.saved-chat-sets .saved-chat-sets__danger-btn {
  border: 1px solid #d92d20;
  background: #d92d20;
  color: #fff;
}

.saved-chat-sets .saved-chat-sets__danger-btn:hover:not(:disabled) {
  background: #b42318;
  color: #fff;
}

.saved-chat-sets button:disabled {
  opacity: 0.48;
  cursor: not-allowed;
}

.saved-chat-sets__panel {
  margin-top: 8px;
  padding: 8px;
  border: 1px solid var(--app-border, #d8dee4);
  border-radius: 7px;
  background: var(--app-surface-bg, #fff);
}

.saved-chat-sets__panel--danger {
  border-color: #f1c0bc;
}

.saved-chat-sets__panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.saved-chat-sets__panel-title {
  font-size: 12px;
  font-weight: 600;
}

.saved-chat-sets__summary {
  font-size: 11px;
  color: var(--app-text-secondary, #6b7680);
  font-variant-numeric: tabular-nums;
}

.saved-chat-sets__inline-row,
.saved-chat-sets__temp-add {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 7px;
}

.saved-chat-sets__inline-row input,
.saved-chat-sets__search,
.saved-chat-sets__temp-add select {
  flex: 1;
  min-width: 0;
  height: 30px;
  padding: 4px 8px;
  border: 1px solid var(--app-border, #d8dee4);
  border-radius: 6px;
  background: var(--app-surface-bg, #fff);
  color: inherit;
  font-size: 12px;
  box-sizing: border-box;
}

.saved-chat-sets__search {
  width: 100%;
  margin-top: 6px;
}

.saved-chat-sets__group {
  margin-top: 8px;
}

.saved-chat-sets__group-title {
  font-size: 11px;
  font-weight: 600;
  color: var(--app-text-secondary, #6b7680);
  margin-bottom: 4px;
}

.saved-chat-sets__group--warn .saved-chat-sets__group-title {
  color: #9a5b00;
}

.saved-chat-sets__member-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
  max-height: 132px;
  overflow-y: auto;
  padding: 4px;
  border: 1px solid var(--app-border, #e2e6ea);
  border-radius: 6px;
  scrollbar-width: thin;
}

.saved-chat-sets__member-row {
  display: flex !important;
  flex-direction: row !important;
  align-items: center;
  gap: 6px;
  margin: 0 !important;
  padding: 3px 4px;
  cursor: pointer;
}

.saved-chat-sets__member-row input[type='checkbox'] {
  width: 14px;
  height: 14px;
  margin: 0;
  flex-shrink: 0;
}

.saved-chat-sets__tag {
  flex-shrink: 0;
  padding: 1px 5px;
  border-radius: 4px;
  background: var(--app-surface-soft, #f0f2f5);
  color: var(--app-text-secondary, #6b7680);
  font-size: 10px;
}

.saved-chat-sets__tag--accent {
  background: color-mix(in srgb, var(--app-accent, #079b57) 14%, transparent);
  color: var(--app-accent, #079b57);
}

.saved-chat-sets__tag--warn {
  background: #fff8e8;
  color: #9a5b00;
}

.saved-chat-sets__issue-list {
  list-style: none;
  margin: 0;
  padding: 4px 6px;
  border: 1px solid #f2d79a;
  border-radius: 6px;
  background: #fffcf3;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.saved-chat-sets__issue-list li {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  font-size: 11px;
}

.saved-chat-sets__issue-reason {
  color: #8a5a00;
  flex-shrink: 0;
}

.saved-chat-sets__blocked {
  margin-top: 8px;
  padding: 6px 8px;
  border-radius: 6px;
  background: #fff8e8;
  color: #8a5a00;
  font-size: 11px;
}

.saved-chat-sets__panel-actions {
  display: flex;
  justify-content: flex-end;
  gap: 6px;
  margin-top: 8px;
}

html[data-theme='dark'] .saved-chat-sets,
.dark .saved-chat-sets {
  background: #252b2e;
  border-color: #383e42;
  color: #e4ece7;
}

html[data-theme='dark'] .saved-chat-sets__item,
html[data-theme='dark'] .saved-chat-sets__panel,
html[data-theme='dark'] .saved-chat-sets__ghost-btn,
html[data-theme='dark'] .saved-chat-sets__inline-row input,
html[data-theme='dark'] .saved-chat-sets__search,
html[data-theme='dark'] .saved-chat-sets__temp-add select,
.dark .saved-chat-sets__item,
.dark .saved-chat-sets__panel,
.dark .saved-chat-sets__ghost-btn,
.dark .saved-chat-sets__inline-row input,
.dark .saved-chat-sets__search,
.dark .saved-chat-sets__temp-add select {
  background: #1f2427;
  border-color: #3c4449;
  color: #e4ece7;
}

html[data-theme='dark'] .saved-chat-sets__issue-list,
html[data-theme='dark'] .saved-chat-sets__blocked,
.dark .saved-chat-sets__issue-list,
.dark .saved-chat-sets__blocked {
  background: #332a17;
  border-color: #5b481f;
  color: #f3d286;
}

html[data-theme='dark'] .saved-chat-sets__issue-reason,
.dark .saved-chat-sets__issue-reason {
  color: #f3d286;
}
</style>
