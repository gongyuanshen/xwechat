<template>
  <p v-if="error" role="alert" class="ar-warning">{{ error }}</p>
  <p v-else-if="!detail" role="status">正在核对共同群…</p>
  <ReplySources v-else v-model="sources" :profiles="profiles" :conversations="conversations"
    :groups="detail.commonGroups" :username="username" :owner="detail.selfUsername" />
</template>

<script setup>
import { ref, onMounted, onBeforeUnmount } from 'vue'
import { useApi } from '~/composables/useApi'
import ReplySources from './ReplySources.vue'

const props = defineProps({
  account: { type: String, required: true }, username: { type: String, required: true },
  profiles: { type: Array, required: true }, conversations: { type: Array, required: true }
})
const sources = defineModel({ type: Object, required: true })
const api = useApi(), controller = new AbortController()
const detail = ref(null), error = ref('')
onMounted(async () => {
  try {
    const data = await api.getChatSessionDetailExtra({
      account: props.account, username: props.username, source: 'auto', refresh: true, signal: controller.signal
    })
    if (controller.signal.aborted) return
    if (data?.status !== 'success' || data.account !== props.account || data.username !== props.username ||
        !data.selfUsername || data.isGroup || !Array.isArray(data.commonGroups)) throw new Error('会话身份或共同群响应无效')
    detail.value = data
  } catch (err) {
    if (!controller.signal.aborted) error.value = err.message
  }
})
onBeforeUnmount(() => controller.abort())
</script>
