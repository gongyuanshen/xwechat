<template>
  <div class="grid min-w-0 gap-2">
    <button type="button" class="rounded border px-2 py-1 text-left" :aria-expanded="open" @click="toggle">
      {{ open ? '收起' : '选择' }}沟通专员与知识包 · {{ specialist ? '1 位专员' : '无专员' }} / {{ packs.length }} 个包
    </button>
    <div v-if="open" class="grid min-w-0 gap-2">
      <p v-if="error" role="alert" class="text-red-600">{{ error }}</p>
      <p v-if="loading" role="status">正在加载当前账号的配置…</p>
      <template v-else-if="catalog">
        <label class="grid min-w-0 gap-1">沟通专员
          <select v-model="specialist" class="w-full min-w-0 rounded border bg-transparent px-2 py-1">
            <option :value="null">不使用专员</option>
            <option v-for="p in catalog.specialists" :key="p.id" :value="p.id" :disabled="!preview && p.approval === 'preview'">
              {{ p.title }} · {{ levels[p.approval] }} · {{ p.goal }}
            </option>
          </select>
        </label>
        <p v-if="specialist && !selected" role="alert">已选专员不可用，请重新选择。</p>
        <p v-else-if="selected" class="break-words">{{ selected.relationship }} · {{ selected.goal }}<br>禁区：{{ selected.boundaries }}</p>
        <p v-if="!catalog.specialists.length" class="opacity-75">可在 AI 助手中创建专员。</p>
        <fieldset class="flex min-w-0 flex-wrap gap-2">
          <legend>沟通知识包 · 版本 {{ catalog.revision }}</legend>
          <label v-for="pack in available" :key="pack.id" class="flex items-center gap-1">
            <input v-model="packs" type="checkbox" :value="pack.id">{{ pack.title }}{{ pack.enabled ? '' : '（已停用，请移除）' }}
          </label>
          <span v-if="!available.length" class="opacity-75">请先在本地资料夹启用知识包。</span>
        </fieldset>
        <p class="opacity-75">专员设置和按当前版本匹配的至多 3 张策略卡会交给{{ preview ? '试写模型' : '草稿及独立审查模型' }}。{{ preview ? '试写不会发送消息。' : '专员不能跳过独立审查。' }}</p>
      </template>
      <div class="flex gap-3">
        <button type="button" class="underline" :disabled="loading" @click="load">刷新选择</button>
        <button v-if="choice" type="button" class="underline" @click="choice = undefined">清空选择</button>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'

const props = defineProps({ account: { type: String, required: true }, api: { type: Object, required: true }, preview: Boolean })
const choice = defineModel({ type: Object })
const levels = { preview: '仅试写', manual: '逐条人工确认', review: '独立审查通过后可发' }
const open = ref(false), loading = ref(false), error = ref(''), catalog = ref(null)
const set = (pack_ids, specialist_id) => { choice.value = pack_ids.length || specialist_id ? { pack_ids, specialist_id } : undefined }
const packs = computed({ get: () => choice.value?.pack_ids ?? [], set: ids => set(ids, specialist.value) })
const specialist = computed({ get: () => choice.value?.specialist_id ?? null, set: id => set(packs.value, id) })
const selected = computed(() => catalog.value.specialists.find(p => p.id === specialist.value))
const available = computed(() => catalog.value.packs.filter(p => p.enabled || packs.value.includes(p.id)))
let controller
watch(() => props.account, () => {
  controller?.abort()
  open.value = false
  catalog.value = null
  error.value = ''
})
onBeforeUnmount(() => controller?.abort())
function toggle() {
  open.value = !open.value
  if (open.value) load()
}
async function load() {
  controller?.abort()
  controller = new AbortController()
  const options = { retry: 0, signal: controller.signal }
  const query = '?account=' + encodeURIComponent(props.account)
  loading.value = true
  error.value = ''
  catalog.value = null
  try {
    const [index, specialists] = await Promise.all([
      props.api.request('/knowledge/options' + query, options),
      props.api.request('/agent/specialists' + query, options),
    ])
    if (options.signal.aborted) return
    if (index?.account !== props.account || !Number.isSafeInteger(index.revision) || index.revision < 0 ||
        !Array.isArray(index.packs) || !index.packs.every(p => p?.id && p.title && typeof p.enabled === 'boolean') ||
        !Array.isArray(specialists) || !specialists.every(p => p?.id && p.title && p.goal && p.relationship && p.boundaries && Object.hasOwn(levels, p.approval))) {
      throw new Error('知识包或专员响应与当前账号不符或格式无效')
    }
    catalog.value = { ...index, specialists }
    if (packs.value.some(id => !index.packs.some(p => p.id === id))) error.value = '有知识包不存在，请清空后重新选择。'
  } catch (e) {
    if (!options.signal.aborted) error.value = e.message
  } finally {
    if (!options.signal.aborted) loading.value = false
  }
}
</script>
