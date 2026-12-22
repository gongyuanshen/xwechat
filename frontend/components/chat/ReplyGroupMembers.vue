<template>
  <div class="members">
    <UiSelect :model-value="modelValue" :options="options" label="指定发言成员" multiple searchable
      :disabled="loading || !!error" placeholder="选择群成员" search-placeholder="搜索昵称或账号"
      @update:model-value="emit('update:modelValue', $event)" />
    <button type="button" :disabled="loading" @click="load">{{ loading ? '读取中…' : '刷新名单' }}</button>
    <p v-if="error" role="alert">{{ error }}</p>
    <div v-else-if="loaded && !loading && missing.length" class="missing" role="alert">
      <p>以下成员不在当前名单，请逐个移除后保存：</p>
      <div class="missing-list">
        <button v-for="id in missing" :key="id" type="button" class="missing-tag"
          :aria-label="`移除已退群成员 ${id}`" @click="removeMissing(id)">
          <span>{{ id }}</span>
          <span class="missing-remove" aria-hidden="true">移除</span>
        </button>
      </div>
    </div>
    <p v-if="loaded && !loading && !error">{{ selected || '至少选择一位成员。' }} · 仅按实际发言账号触发，引用和提及不触发。</p>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useApi } from '~/composables/useApi'
import { filterGroupMembersForMention } from '~/utils/nativeSendHelpers'
import UiSelect from '../UiSelect.vue'

const props = defineProps({ account: String, room: String, modelValue: { type: Array, required: true } })
const emit = defineEmits(['update:modelValue', 'roster'])
const api = useApi()
const options = ref([]), loading = ref(false), loaded = ref(false), error = ref('')
const missing = computed(() => loaded.value && !loading.value && !error.value
  ? [...new Set(props.modelValue.filter(id => !options.value.some(o => o.value === id)))]
  : [])
const selected = computed(() => options.value.filter(o => props.modelValue.includes(o.value)).map(o => o.label + '（' + o.value + '）').join('、'))
const controller = new AbortController()
function removeMissing(id) {
  if (loading.value || error.value || !loaded.value) return
  const next = props.modelValue.filter(value => value !== id)
  if (next.length !== props.modelValue.length) emit('update:modelValue', next)
}
async function load() {
  loading.value = true
  loaded.value = false
  error.value = ''
  options.value = []
  const { account, room: username } = props
  emit('roster', { account, room: username, members: null })
  const members = []
  let generation, total
  try {
    do {
      const page = await api.getChatGroupMembers({ account, username, include_stats: false, limit: 2000,
        offset: members.length, signal: controller.signal })
      if (controller.signal.aborted) return
      if (page?.status !== 'success' || page.account !== account || page.username !== username ||
        !page.snapshotGeneration || !Number.isSafeInteger(page.filteredCount) || !Array.isArray(page.members) ||
        page.nextOffset !== members.length + page.members.length || page.nextOffset > page.filteredCount ||
        page.hasMore !== (page.nextOffset < page.filteredCount) || (page.hasMore && !page.members.length) ||
        (members.length && (generation !== page.snapshotGeneration || total !== page.filteredCount))) {
        throw new Error('群成员名单不完整或快照已变化，请刷新名单。')
      }
      generation = page.snapshotGeneration
      total = page.filteredCount
      members.push(...page.members)
    } while (members.length < total)
    if (members.some(m => !m?.username) || new Set(members.map(m => m.username)).size !== total) {
      throw new Error('群成员账号缺失或重复，请重新同步。')
    }
    options.value = filterGroupMembersForMention(members, '', { account })
      .map(m => ({ value: m.username, label: m.displayName, description: m.username }))
    loaded.value = true
    emit('roster', { account, room: username, members: options.value.map(o => o.value) })
  } catch (failure) {
    if (!controller.signal.aborted) error.value = failure.message
  } finally { loading.value = false }
}
onMounted(load)
onBeforeUnmount(() => controller.abort())
</script>

<style scoped>
.members { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 6px 10px; align-items: center; }
.members p { grid-column: 1 / -1; font-size: 12px; color: var(--ais-muted); overflow-wrap: anywhere; }
.members [role=alert] { color: var(--app-text-primary); font-weight: 600; }
.missing { grid-column: 1 / -1; display: grid; gap: 6px; padding: 8px 10px; border: 1px solid var(--ais-border); border-radius: 6px; background: var(--ais-soft); }
.missing p { color: inherit; font-weight: 600; margin: 0; }
.missing-list { display: flex; flex-wrap: wrap; gap: 6px; }
.missing-tag { display: inline-flex; align-items: center; gap: 6px; padding: 3px 8px; border: 1px solid var(--ais-border); border-radius: 999px; background: var(--ais-bg); color: var(--app-text-primary); font-size: 12px; font-weight: 500; cursor: pointer; overflow-wrap: anywhere; }
.missing-remove { color: var(--ais-muted); font-size: 11px; }
</style>
