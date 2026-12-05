<template>
  <section class="send-mode-settings" :aria-busy="busy">
    <h4>发送模式</h4>
    <p v-if="error" class="ais-feedback is-error" role="alert">{{ error }}</p>
    <p v-if="notice" class="ais-feedback is-success" role="status">{{ notice }}</p>
    <fieldset :disabled="busy || loading">
      <label class="sm-option"><input v-model="mode" type="radio" value="standard" data-testid="send-mode-standard" />默认</label>
      <label class="sm-option"><input v-model="mode" type="radio" value="minimized_silent" data-testid="send-mode-silent" />最小化静默</label>
    </fieldset>
    <div v-if="mode === 'minimized_silent'" class="sm-note" data-testid="send-mode-silent-note">
      <p>最小化静默模式的使用条件：</p>
      <ul>
        <li>只发送文字；图片和文件发送会被拒绝。</li>
        <li>发送前请先在微信里打开目标会话，再把微信最小化；窗口不是最小化时发送会被拒绝。</li>
        <li>只对微信当前打开的会话生效，不会自动切换会话；会话不一致时拒绝发送。</li>
        <li>自动回复同一时间只能服务一个会话；你在微信里切到别的会话时，回复会暂停或被拒绝。</li>
        <li>仅验证过微信 4.1.15.13；窗口大小改变后，需要把微信还原一次再最小化。</li>
      </ul>
    </div>
    <div class="sm-save">
      <button type="button" class="ar-primary" :disabled="busy || loading || !dirty" data-testid="send-mode-save" @click="save">{{ busy ? '保存中…' : '保存发送模式' }}</button>
    </div>
  </section>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'

const props = defineProps({ api: { type: Object, default: null } })
const api = props.api || useApi()
const MODES = ['standard', 'minimized_silent']
const mode = ref('standard'), saved = ref('standard')
const loading = ref(true), busy = ref(false), error = ref(''), notice = ref('')
const dirty = computed(() => mode.value !== saved.value)

async function load() {
  loading.value = true; error.value = ''
  try {
    const value = await api.getChatSendMode()
    if (!MODES.includes(value?.mode)) throw new Error('发送模式响应格式无效')
    mode.value = saved.value = value.mode
  } catch (failure) { error.value = failure.message || '读取发送模式失败' }
  finally { loading.value = false }
}

async function save() {
  if (!dirty.value || busy.value) return
  busy.value = true; error.value = ''; notice.value = ''
  try {
    const value = await api.setChatSendMode(mode.value)
    if (value?.mode !== mode.value) throw new Error('保存响应与所选发送模式不一致')
    saved.value = value.mode
    notice.value = value.mode === 'minimized_silent' && !value.button_position_cached
      ? '已切换为最小化静默。尚未记录发送按钮位置：请把微信窗口还原一次（打开目标会话），再最小化。'
      : '发送模式已保存。'
  } catch (failure) { error.value = failure.message || '保存发送模式失败' }
  finally { busy.value = false }
}

onMounted(load)
</script>

<style scoped>
.send-mode-settings { display: grid; gap: 10px; margin-bottom: 18px; }
.send-mode-settings fieldset { border: 0; padding: 0; margin: 0; display: flex; gap: 18px; }
.sm-option { display: inline-flex; align-items: center; gap: 6px; }
.sm-note { font-size: 12px; opacity: 0.85; }
.sm-note ul { margin: 4px 0 0; padding-left: 18px; }
</style>
