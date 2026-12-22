<template>
  <section class="app-export-field" aria-label="个人好友名片">
    <div class="app-export-field__label">
      <h4>{{ preview ? '确认导出名单' : '勾选个人好友' }} · 已选 {{ ids.length }} 人</h4>
      <div class="flex items-center gap-2">
        <button
          v-if="!preview"
          type="button"
          class="app-export-secondary-button"
          :disabled="busy || !selectableFilteredCards.length"
          @click="toggleSelectAllFiltered"
        >
          {{ allFilteredSelected ? '取消全选当前列表' : '全选当前列表' }}
        </button>
        <button type="button" class="app-export-secondary-button" :disabled="busy || !ids.length" @click="toggle">
          {{ preview ? '修改名单' : '预览已选' }}
        </button>
      </div>
    </div>
    <ErrorNotice v-if="error" :message="error" compact />
    <p v-else-if="loading" role="status">正在读取联系人…</p>
    <p v-else-if="!cards.length">没有匹配的个人好友</p>
    <template v-else>
      <p v-if="!preview && ids.length" role="status" class="text-xs text-[var(--app-text-secondary)]">
        已勾选 {{ ids.length }} 人，尚未确认预览，底部名单仍显示 0 人且「开始导出」暂不可用；请点击「预览已选」确认最终名单后再导出<template v-if="hiddenSelectedCount">（含当前筛选外已选 {{ hiddenSelectedCount }} 人，切换搜索词会保留已选）</template>。
      </p>
      <ErrorNotice v-if="selectionError" :message="selectionError" compact />
      <p v-if="!visible.length" class="py-2 text-sm text-[var(--app-text-secondary)]">当前搜索条件下没有匹配的个人好友</p>
      <div v-else class="max-h-48 overflow-y-auto text-sm">
        <label v-for="card in visible" :key="card.username" class="flex items-start gap-3 py-2 border-b border-[var(--app-border)]">
          <input
            v-if="!preview"
            v-model="ids"
            type="checkbox"
            :value="card.username"
            :disabled="busy || getPhoneState(card).hasError"
            class="mt-1"
          />
          <span class="w-1/3 break-all"><strong>{{ card.name }}</strong><small class="block">{{ card.username }}</small></span>
          <span class="flex-1 whitespace-pre-wrap break-all">{{ card.remark || '无备注' }}</span>
          <span class="w-1/4 break-all">
            <template v-if="getPhoneState(card).hasError">
              <span class="block">{{ card.phone }}</span>
              <small role="alert" class="block text-red-600">{{ getPhoneState(card).phoneError }}</small>
            </template>
            <template v-else-if="getPhoneState(card).phones.length">
              <span v-for="phone in getPhoneState(card).phones" :key="phone" class="block">{{ phone }}</span>
            </template>
            <template v-else>无电话</template>
          </span>
        </label>
      </div>
    </template>
    <small v-if="!error && cards.length">导出姓名、备注和可用电话。未提供电话时留空，不以微信号代替。</small>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useDesktopSuspended } from '~/composables/useDesktopSuspended'

const props = defineProps({ account: String, keyword: String, busy: Boolean })
const emit = defineEmits(['change', 'pending'])
const api = useApi()
const suspended = useDesktopSuspended()
const loading = ref(false)
const error = ref('')
const selectionError = ref('')
const cards = ref([])
const ids = ref([])
const preview = ref(false)
let previewId
const VCARD_PHONE_DELIMITER_RE = /[,，;；、\r\n]+/
const VCARD_PHONE_FRAGMENT_RE = /^\+?[0-9() .-]*[0-9][0-9() .-]*$/
const EMPTY_PHONE_STATE = Object.freeze({ phones: [], invalidPhones: [], phoneError: '', hasError: false })

function parseCardPhoneState(card) {
  if (Array.isArray(card?.phones) && Array.isArray(card?.invalidPhones)) {
    const phones = card.phones.map(item => String(item || '').trim()).filter(Boolean)
    const invalidPhones = card.invalidPhones.map(item => String(item || '').trim()).filter(Boolean)
    const hasError = invalidPhones.length > 0 || card?.phoneValid === false || !!String(card?.phoneError || '').trim()
    const phoneError = String(card?.phoneError || '').trim()
      || (invalidPhones.length ? `电话字段包含无效号码片段：${invalidPhones.join('、')}` : (hasError ? '电话字段格式不正确' : ''))
    return { phones, invalidPhones, phoneError, hasError }
  }
  const raw = String(card?.phone || '').trim()
  if (!raw) return EMPTY_PHONE_STATE
  const parts = raw.split(VCARD_PHONE_DELIMITER_RE).map(part => part.trim()).filter(Boolean)
  if (!parts.length) {
    return {
      phones: [],
      invalidPhones: [raw],
      phoneError: `电话字段包含无效号码片段：${raw}`,
      hasError: true,
    }
  }
  const phones = []
  const seenValid = new Set()
  const invalidPhones = []
  const seenInvalid = new Set()
  for (const fragment of parts) {
    if (VCARD_PHONE_FRAGMENT_RE.test(fragment)) {
      if (!seenValid.has(fragment)) {
        seenValid.add(fragment)
        phones.push(fragment)
      }
    } else if (!seenInvalid.has(fragment)) {
      seenInvalid.add(fragment)
      invalidPhones.push(fragment)
    }
  }
  const phoneError = invalidPhones.length ? `电话字段包含无效号码片段：${invalidPhones.join('、')}` : ''
  return { phones, invalidPhones, phoneError, hasError: invalidPhones.length > 0 }
}

const phoneStateByUsername = computed(() => {
  const map = new Map()
  for (const card of cards.value) {
    map.set(card.username, parseCardPhoneState(card))
  }
  return map
})

function getPhoneState(card) {
  return phoneStateByUsername.value.get(card?.username) || EMPTY_PHONE_STATE
}

const selectedIdSet = computed(() => new Set(ids.value))

const filteredCards = computed(() => {
  const kw = String(props.keyword || '').trim().toLowerCase()
  if (!kw) return cards.value
  return cards.value.filter(card => {
    const state = getPhoneState(card)
    return [card.name, card.remark, card.username, card.phone, ...state.phones]
      .some(value => String(value || '').toLowerCase().includes(kw))
  })
})

const selectableFilteredCards = computed(() => filteredCards.value.filter(card => !getPhoneState(card).hasError))

const allFilteredSelected = computed(() => (
  selectableFilteredCards.value.length > 0
  && selectableFilteredCards.value.every(card => selectedIdSet.value.has(card.username))
))

const hiddenSelectedCount = computed(() => {
  if (preview.value || !ids.value.length) return 0
  const filteredSet = new Set(filteredCards.value.map(card => card.username))
  return ids.value.filter(id => !filteredSet.has(id)).length
})

const visible = computed(() => {
  if (!preview.value) return filteredCards.value
  return cards.value.filter(card => selectedIdSet.value.has(card.username))
})

function toggleSelectAllFiltered() {
  selectionError.value = ''
  const selectableIds = selectableFilteredCards.value.map(card => card.username)
  if (!selectableIds.length) return
  if (allFilteredSelected.value) {
    const removeSet = new Set(selectableIds)
    ids.value = ids.value.filter(id => !removeSet.has(id))
  } else {
    const next = new Set(ids.value)
    for (const id of selectableIds) next.add(id)
    ids.value = cards.value.map(card => card.username).filter(id => next.has(id))
  }
}

function toggle() {
  selectionError.value = ''
  const nextPreview = !preview.value
  if (nextPreview) {
    const selected = selectedIdSet.value
    const invalid = cards.value.filter(card => selected.has(card.username) && getPhoneState(card).hasError)
    if (invalid.length) {
      selectionError.value = invalid.map(card => `${card.name}：${getPhoneState(card).phoneError}`).join('；')
      emit('change', null)
      return
    }
  }
  preview.value = nextPreview
  emit('change', preview.value ? {
    preview_id: previewId,
    selected_usernames: visible.value.map(row => row.username),
    keyword: '',
  } : null)
}

watch(ids, () => {
  selectionError.value = ''
})

watch([ids, preview], () => {
  emit('pending', preview.value ? 0 : ids.value.length)
}, { immediate: true, flush: 'sync' })

watch(() => props.keyword, () => {
  if (preview.value) {
    preview.value = false
    emit('change', null)
  }
})

watch([() => props.account, suspended], async ([account, paused], _, cleanup) => {
  cards.value = []
  ids.value = []
  preview.value = false
  error.value = ''
  selectionError.value = ''
  emit('change', null)
  emit('pending', 0)
  if (paused || !account) return
  const controller = new AbortController()
  cleanup(() => controller.abort())
  loading.value = true
  try {
    const result = await api.contactVcards({ account, keyword: '' }, controller.signal)
    if (controller.signal.aborted) return
    if (result.account !== account || !Array.isArray(result.cards) || !result.previewId) {
      throw new Error('名片预览与当前账号不符或数据不完整。')
    }
    cards.value = result.cards
    previewId = result.previewId
  } catch (cause) {
    if (!controller.signal.aborted) error.value = cause.message
  } finally {
    if (!controller.signal.aborted) loading.value = false
  }
}, { immediate: true, flush: 'sync' })
onBeforeUnmount(() => {
  emit('change', null)
  emit('pending', 0)
})
</script>
