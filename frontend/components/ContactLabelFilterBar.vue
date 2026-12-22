<template>
  <section class="contact-label-filter-bar" aria-label="按微信标签筛选">
    <div class="contact-label-filter-bar__row">
      <label class="contact-label-filter-bar__field">
        <span class="contact-label-filter-bar__title">微信标签</span>
        <select
          class="contact-label-filter-bar__select"
          :class="{ 'privacy-blur': privacyMode }"
          :value="selectedLabelId"
          :disabled="!account || labelsLoading"
          aria-label="按微信标签筛选联系人"
          @change="onSelectLabel($event.target.value)"
        >
          <option value="">全部联系人（不按标签筛选）</option>
          <option v-for="label in labels" :key="label.id" :value="label.id">
            {{ privacyMode ? `标签 #${label.id}` : label.name }}
          </option>
        </select>
      </label>
      <button
        v-if="selectedLabelId"
        type="button"
        class="contact-label-filter-bar__btn"
        @click="clearSelection"
      >
        清除
      </button>
    </div>

    <p v-if="labelsLoading" class="contact-label-filter-bar__status" role="status">正在读取微信标签…</p>
    <p v-else-if="labelsError" class="contact-label-filter-bar__error" role="alert">
      {{ privacyMode ? '无法读取微信标签，请稍后重试。' : labelsError }}
      <button type="button" class="contact-label-filter-bar__link" @click="loadLabels">重试</button>
    </p>
    <p v-else-if="labelsLoaded && !labels.length" class="contact-label-filter-bar__status">
      当前账号暂无已读取的微信标签。
    </p>

    <div v-if="selectedLabelId" class="contact-label-filter-bar__summary">
      <p v-if="memberStatus === 'loading'" class="contact-label-filter-bar__status" role="status">
        正在核实标签成员与可导出私聊…
      </p>
      <p v-else-if="memberStatus === 'unsupported_schema'" class="contact-label-filter-bar__warning" role="alert">
        {{ memberError || '当前 contact.db 的标签成员结构未受支持，未从好友申请或陌生人表推断成员。' }}
      </p>
      <p v-else-if="memberStatus === 'read_failed' || memberStatus === 'incomplete'" class="contact-label-filter-bar__error" role="alert">
        {{ privacyMode ? '读取标签成员失败，请重新尝试。' : memberError }}
        <button type="button" class="contact-label-filter-bar__link" @click="reloadSelectedLabel">重试</button>
      </p>
      <p v-else-if="memberStatus === 'empty_label'" class="contact-label-filter-bar__status" role="status">
        该标签下暂无联系人成员（0 人）。
      </p>
      <div v-else-if="memberStatus === 'ok'" class="contact-label-filter-bar__ready">
        <p class="contact-label-filter-bar__metrics" role="status">
          共 <strong>{{ memberSummary.totalMembers }}</strong> 位成员 ·
          可导出私聊 <strong>{{ memberSummary.eligibleTotal }}</strong> ·
          已排除 <strong>{{ memberSummary.excludedTotal }}</strong>
        </p>
        <div class="contact-label-filter-bar__actions">
          <button
            type="button"
            class="contact-label-filter-bar__btn contact-label-filter-bar__btn--primary"
            :disabled="memberSummary.eligibleTotal === 0 || !memberSummary.complete"
            @click="emitExportLabel"
          >
            按标签导出私聊（{{ memberSummary.eligibleTotal }}）
          </button>
        </div>
        <details v-if="memberSummary.excludedMembers.length" class="contact-label-filter-bar__excluded">
          <summary>查看 {{ memberSummary.excludedMembers.length }} 位不可导出原因</summary>
          <ul>
            <li v-for="item in memberSummary.excludedMembers" :key="item.username">
              <span :class="{ 'privacy-blur': privacyMode }">{{ privacyMode ? '已隐藏联系人' : item.displayName }}</span>
              <small>{{ item.excludeReasonLabel || item.excludeReason }}</small>
            </li>
          </ul>
        </details>
      </div>
    </div>
  </section>
</template>

<script setup>
import { onScopeDispose, ref, watch } from 'vue'

const props = defineProps({
  account: { type: String, default: '' },
  privacyMode: { type: Boolean, default: false },
})

const emit = defineEmits(['filter', 'export-label'])

const api = typeof useApi === 'function' ? useApi() : {}
const labels = ref([])
const labelsLoading = ref(false)
const labelsLoaded = ref(false)
const labelsError = ref('')

const selectedLabelId = ref('')
const memberStatus = ref('all') // 'all' | 'loading' | 'ok' | 'empty_label' | 'unsupported_schema' | 'read_failed' | 'incomplete'
const memberError = ref('')
const memberSummary = ref({
  labelId: '',
  labelName: '',
  totalMembers: 0,
  eligibleTotal: 0,
  excludedTotal: 0,
  members: [],
  eligibleTargets: [],
  excludedMembers: [],
  usernames: [],
  labelPreviewVersion: '',
  snapshotGeneration: '',
  complete: true,
})

let labelsRequestId = 0
let labelsController = null
let membersRequestId = 0
let membersController = null

const emptyFilterPayload = () => ({
  labelId: '',
  labelName: '',
  status: 'all',
  usernames: [],
  eligibleUsernames: [],
  totalMembers: 0,
  eligibleTotal: 0,
  excludedTotal: 0,
  members: [],
  eligibleTargets: [],
  excludedMembers: [],
  labelPreviewVersion: '',
  snapshotGeneration: '',
  complete: true,
})

const abortMembers = () => {
  membersRequestId += 1
  membersController?.abort()
  membersController = null
}

const resetMembersState = ({ notify = false } = {}) => {
  abortMembers()
  selectedLabelId.value = ''
  memberStatus.value = 'all'
  memberError.value = ''
  memberSummary.value = emptyFilterPayload()
  if (notify) emit('filter', emptyFilterPayload())
}

const resetAllState = ({ notify = false } = {}) => {
  labelsRequestId += 1
  labelsController?.abort()
  labelsController = null
  labels.value = []
  labelsLoading.value = false
  labelsLoaded.value = false
  labelsError.value = ''
  resetMembersState({ notify })
}

const loadLabels = async () => {
  const currentAccount = String(props.account || '').trim()
  if (!currentAccount) {
    resetAllState({ notify: true })
    return
  }
  labelsController?.abort()
  const controller = new AbortController()
  labelsController = controller
  const requestId = ++labelsRequestId
  labelsLoading.value = true
  labelsError.value = ''
  try {
    if (typeof api.listContactLabels !== 'function') {
      throw new Error('当前客户端不支持读取微信标签接口')
    }
    const resp = await api.listContactLabels({
      account: currentAccount,
      source: 'decrypted',
      signal: controller.signal,
    })
    if (requestId !== labelsRequestId || controller.signal.aborted
      || String(props.account || '').trim() !== currentAccount) return
    if (!resp || !Array.isArray(resp.labels)) {
      throw new Error('微信标签列表响应格式无效')
    }
    if (resp.account != null && String(resp.account).trim() !== currentAccount) {
      throw new Error('微信标签列表与当前账号不匹配')
    }
    const seen = new Set()
    const normalized = []
    for (const item of resp.labels) {
      const id = String(item?.id ?? '').trim()
      const name = String(item?.name ?? '').trim()
      if (!id || !name || seen.has(id)) continue
      seen.add(id)
      normalized.push({ id, name, sortOrder: Number(item?.sortOrder ?? 0) || 0 })
    }
    normalized.sort((a, b) => a.sortOrder - b.sortOrder)
    labels.value = normalized
    labelsLoaded.value = true
  } catch (error) {
    if (requestId !== labelsRequestId || controller.signal.aborted
      || String(props.account || '').trim() !== currentAccount) return
    labels.value = []
    labelsLoaded.value = false
    labelsError.value = error?.message || '读取微信标签失败'
  } finally {
    if (requestId === labelsRequestId) {
      labelsLoading.value = false
    }
  }
}

const loadLabelMembers = async (labelId) => {
  const currentAccount = String(props.account || '').trim()
  const cleanId = String(labelId || '').trim()
  if (!currentAccount || !cleanId) {
    resetMembersState({ notify: true })
    return
  }
  abortMembers()
  const controller = new AbortController()
  membersController = controller
  const requestId = ++membersRequestId
  const matchedLabel = labels.value.find((item) => item.id === cleanId)
  const labelName = matchedLabel?.name || cleanId

  memberStatus.value = 'loading'
  memberError.value = ''
  emit('filter', {
    ...emptyFilterPayload(),
    labelId: cleanId,
    labelName,
    status: 'loading',
    complete: false,
  })

  const pageSize = 200
  let offset = 0
  const allMembers = []
  const seenUsernames = new Set()
  let firstVersion = ''
  let snapshotGeneration = ''
  let totalMembers = 0
  let eligibleTotal = 0
  let excludedTotal = 0
  let membershipStatus = 'ok'
  let resolvedLabelName = labelName

  try {
    if (typeof api.listContactLabelMembers !== 'function') {
      throw new Error('当前客户端不支持读取微信标签成员接口')
    }
    while (true) {
      const resp = await api.listContactLabelMembers({
        account: currentAccount,
        labelId: cleanId,
        source: 'decrypted',
        include_hidden: true,
        include_official: false,
        limit: pageSize,
        offset,
        signal: controller.signal,
      })
      if (requestId !== membersRequestId || controller.signal.aborted
        || String(props.account || '').trim() !== currentAccount) return
      if (!resp || typeof resp !== 'object' || !Array.isArray(resp.members)) {
        throw Object.assign(new Error('标签成员响应格式无效'), { code: 'read_failed' })
      }
      if (resp.account != null && String(resp.account).trim() !== currentAccount) {
        throw Object.assign(new Error('标签成员响应与当前账号不匹配'), { code: 'read_failed' })
      }
      const pageVersion = String(resp.labelPreviewVersion || '').trim()
      if (!firstVersion) {
        firstVersion = pageVersion
        snapshotGeneration = String(resp.snapshotGeneration || '').trim()
        totalMembers = Number(resp.totalMembers ?? 0)
        eligibleTotal = Number(resp.eligibleTotal ?? 0)
        excludedTotal = Number(resp.excludedTotal ?? 0)
        membershipStatus = String(resp.membershipStatus || 'ok')
        if (resp.label?.name) resolvedLabelName = String(resp.label.name)
      } else if (pageVersion && pageVersion !== firstVersion) {
        throw Object.assign(
          new Error('分页读取期间标签成员或快照已变化，请重新读取。'),
          { code: 'incomplete' }
        )
      }
      for (const item of resp.members) {
        const uname = String(item?.username || '').trim()
        if (!uname || seenUsernames.has(uname)) continue
        seenUsernames.add(uname)
        allMembers.push(item)
      }
      if (!resp.hasMore) break
      if (resp.members.length === 0) {
        throw Object.assign(new Error('标签成员分页响应未前进，已停止读取。'), { code: 'incomplete' })
      }
      offset += resp.members.length
    }

    const eligibleTargets = allMembers.filter((item) => !!item.eligible)
    const excludedMembers = allMembers.filter((item) => !item.eligible)
    const status = membershipStatus === 'empty_label' || totalMembers === 0 ? 'empty_label' : 'ok'
    const payload = {
      labelId: cleanId,
      labelName: resolvedLabelName,
      status,
      usernames: allMembers.map((item) => item.username),
      eligibleUsernames: eligibleTargets.map((item) => item.username),
      totalMembers,
      eligibleTotal,
      excludedTotal,
      members: allMembers,
      eligibleTargets,
      excludedMembers,
      labelPreviewVersion: firstVersion,
      snapshotGeneration,
      complete: true,
    }
    memberStatus.value = status
    memberSummary.value = payload
    emit('filter', payload)
  } catch (error) {
    if (requestId !== membersRequestId || controller.signal.aborted
      || String(props.account || '').trim() !== currentAccount) return
    const code = String(error?.code || error?.detail?.code || '').trim()
    const statusCode = Number(error?.status || error?.statusCode || 0)
    const nextStatus = code === 'unsupported_schema' || statusCode === 422
      ? 'unsupported_schema'
      : (code === 'incomplete' || offset > 0 ? 'incomplete' : 'read_failed')
    memberStatus.value = nextStatus
    memberError.value = error?.message || '读取标签成员失败'
    const payload = {
      ...emptyFilterPayload(),
      labelId: cleanId,
      labelName: resolvedLabelName,
      status: nextStatus,
      complete: false,
    }
    memberSummary.value = payload
    emit('filter', payload)
  }
}

const onSelectLabel = (value) => {
  const clean = String(value || '').trim()
  selectedLabelId.value = clean
  if (!clean) {
    resetMembersState({ notify: true })
    return
  }
  loadLabelMembers(clean)
}

const clearSelection = () => {
  resetMembersState({ notify: true })
}

const reloadSelectedLabel = () => {
  if (selectedLabelId.value) loadLabelMembers(selectedLabelId.value)
}

const emitExportLabel = () => {
  if (memberStatus.value !== 'ok' || !memberSummary.value.complete || !memberSummary.value.eligibleTargets.length) return
  emit('export-label', {
    account: String(props.account || '').trim(),
    labelId: memberSummary.value.labelId,
    labelName: memberSummary.value.labelName,
    usernames: memberSummary.value.eligibleTargets.map((item) => item.username),
    eligibleTargets: memberSummary.value.eligibleTargets.slice(),
    totalMembers: memberSummary.value.totalMembers,
    eligibleTotal: memberSummary.value.eligibleTotal,
    excludedTotal: memberSummary.value.excludedTotal,
    labelPreviewVersion: memberSummary.value.labelPreviewVersion,
    snapshotGeneration: memberSummary.value.snapshotGeneration,
  })
}

watch(
  () => String(props.account || '').trim(),
  (nextAccount) => {
    resetAllState({ notify: true })
    if (nextAccount) loadLabels()
  },
  { immediate: true, flush: 'sync' }
)

onScopeDispose(() => {
  labelsController?.abort()
  membersController?.abort()
})
</script>

<style scoped>
.contact-label-filter-bar {
  padding: 8px 12px;
  border-bottom: 1px solid var(--app-border);
  background: var(--app-surface-bg);
  font-size: 12px;
}
.contact-label-filter-bar__row {
  display: flex;
  align-items: center;
  gap: 6px;
}
.contact-label-filter-bar__field {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: 1 1 auto;
  min-width: 0;
}
.contact-label-filter-bar__title {
  color: var(--app-text-secondary);
  white-space: nowrap;
  font-weight: 500;
}
.contact-label-filter-bar__select {
  flex: 1 1 auto;
  min-width: 0;
  border: 1px solid var(--app-border);
  border-radius: 6px;
  padding: 4px 8px;
  font-size: 12px;
  background: var(--app-surface-bg);
  color: var(--app-text-primary);
}
.contact-label-filter-bar__btn {
  border: 1px solid var(--app-border);
  border-radius: 6px;
  padding: 4px 8px;
  font-size: 12px;
  background: var(--app-surface-bg);
  color: var(--app-text-primary);
  cursor: pointer;
  white-space: nowrap;
}
.contact-label-filter-bar__btn--primary {
  border-color: var(--app-accent);
  color: var(--app-accent);
  font-weight: 500;
}
.contact-label-filter-bar__btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.contact-label-filter-bar__summary {
  margin-top: 6px;
}
.contact-label-filter-bar__status {
  margin: 4px 0 0;
  color: var(--app-text-secondary);
}
.contact-label-filter-bar__warning {
  margin: 4px 0 0;
  color: #8a5a00;
}
.contact-label-filter-bar__error {
  margin: 4px 0 0;
  color: #b42318;
}
.contact-label-filter-bar__link {
  margin-left: 6px;
  border: 0;
  padding: 0;
  background: transparent;
  color: inherit;
  text-decoration: underline;
  cursor: pointer;
  font-size: inherit;
}
.contact-label-filter-bar__ready {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.contact-label-filter-bar__metrics {
  margin: 0;
  color: var(--app-text-secondary);
}
.contact-label-filter-bar__actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.contact-label-filter-bar__excluded {
  color: var(--app-text-secondary);
}
.contact-label-filter-bar__excluded ul {
  margin: 4px 0 0;
  padding-left: 16px;
}
.contact-label-filter-bar__excluded li {
  display: flex;
  justify-content: space-between;
  gap: 8px;
}
</style>
