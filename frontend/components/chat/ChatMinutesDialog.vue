<template>
  <Teleport to="body">
    <dialog
      ref="panel"
      class="minutes-dialog theme-scope rounded-xl bg-[var(--app-surface-bg)] text-[var(--app-text-primary)] shadow-xl"
      aria-labelledby="chat-minutes-title"
      aria-describedby="chat-minutes-scope"
      @cancel.prevent="$emit('close')"
      @keydown.stop
    >
      <header class="flex items-start justify-between gap-4 border-b border-[var(--app-border-soft)] px-5 py-4">
        <div class="min-w-0">
          <h2 id="chat-minutes-title" class="text-base font-semibold">聊天纪要</h2>
          <p id="chat-minutes-scope" class="mt-1 text-sm text-[var(--app-text-secondary)]">{{ scope }}</p>
        </div>
        <button type="button" aria-label="关闭聊天纪要" class="minutes-close shrink-0 rounded-lg" @click="$emit('close')">
          <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><path d="m6 6 12 12M18 6 6 18"/></svg>
        </button>
      </header>

      <form class="space-y-4 px-5 py-4" :aria-busy="!!busy" @submit.prevent="$emit('generate')">
        <p class="text-sm leading-relaxed text-[var(--app-text-secondary)]">
          将所选消息文本、发言人、时间和引用编号交给所选服务整理，不包含附件。使用前请核对文档里的要点及消息来源。
        </p>
        <div v-if="!result" class="minutes-fields">
          <label class="min-w-0">
            <span class="mb-1.5 block text-sm font-medium">纪要模型</span>
            <select
              class="minutes-select w-full rounded-lg border border-[var(--app-border)] bg-[var(--app-input-bg,var(--app-surface-bg))] px-3 py-2 text-sm"
              :value="modelId"
              :disabled="!!busy || !profiles.length"
              @change="$emit('update:modelId', $event.target.value)"
            >
              <option value="">请选择</option>
              <option v-for="profile in profiles" :key="profile.id" :value="profile.id">
                {{ profile.name }}（{{ profile.model }}）
              </option>
            </select>
          </label>
          <label>
            <span class="mb-1.5 block text-sm font-medium">文件格式</span>
            <select
              class="minutes-select w-full rounded-lg border border-[var(--app-border)] bg-[var(--app-input-bg,var(--app-surface-bg))] px-3 py-2 text-sm"
              :value="format"
              :disabled="!!busy"
              @change="$emit('update:format', $event.target.value)"
            >
              <option value="docx">Word (.docx)</option>
              <option value="pdf">PDF (.pdf)</option>
            </select>
          </label>
        </div>
        <p v-if="selected" class="text-sm text-[var(--app-text-secondary)] [overflow-wrap:anywhere]">
          {{ selected.name }} · {{ selected.model }}
          <AiPlanUsage v-if="selected.plan" />
        </p>
        <p v-if="busy === 'models'" role="status" class="text-sm text-[var(--app-text-secondary)]">正在读取纪要模型…</p>
        <p v-else-if="busy === 'generate'" role="status" class="text-sm text-[var(--app-text-secondary)]">纪要模型正在整理所选消息…</p>
        <p v-else-if="busy === 'save-pdf'" role="status" class="text-sm text-[var(--app-text-secondary)]">正在保存本地 PDF…</p>
        <p v-else-if="!profiles.length && !error" class="text-sm text-[var(--app-text-secondary)]">
          尚未配置纪要模型。请在设置 → AI 服务保存模型，再打开此窗口。
        </p>
        <p v-if="result" role="status" class="minutes-result rounded-lg bg-[var(--app-surface-soft)] p-3 text-sm">
          <template v-if="result.document">纪要已就绪，可打印或由浏览器另存为 PDF。</template>
          <template v-else>纪要已保存：{{ result.filename }}</template>
        </p>
        <ErrorNotice v-if="error" :message="error" compact />

        <div class="flex flex-wrap justify-end gap-2 pt-1">
          <button type="button" class="minutes-action minutes-cancel rounded-lg border border-[var(--app-border)] px-4 py-2 text-sm" @click="$emit('close')">
            {{ busy === 'generate' || busy === 'save-pdf' ? '取消' : '关闭' }}
          </button>
          <button v-if="result" type="button" class="minutes-primary minutes-action rounded-lg px-4 py-2 text-sm font-medium" :disabled="!!busy" @click="$emit('open-output')">
            {{ busy === 'open' ? '处理中…' : outputLabel }}
          </button>
          <button v-else type="submit" class="minutes-primary minutes-action rounded-lg px-4 py-2 text-sm font-medium" :disabled="!!busy || !modelId">
            生成纪要
          </button>
        </div>
      </form>
    </dialog>
  </Teleport>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import AiPlanUsage from '../AiPlanUsage.vue'
import ErrorNotice from '~/components/ErrorNotice.vue'

const props = defineProps({
  scope: { type: String, required: true },
  profiles: { type: Array, required: true },
  modelId: { type: String, required: true },
  format: { type: String, required: true },
  busy: { type: String, required: true },
  result: { type: Object, default: null },
  error: { type: String, required: true },
  outputLabel: { type: String, required: true }
})
defineEmits(['close', 'generate', 'open-output', 'update:modelId', 'update:format'])

const selected = computed(() => props.profiles.find(profile => profile.id === props.modelId))
const panel = ref(null)
let opener
onMounted(() => {
  opener = document.activeElement
  panel.value.showModal()
})
onBeforeUnmount(() => {
  panel.value.close()
  if (opener?.isConnected) opener.focus({ preventScroll: true })
})
</script>

<style scoped>
.minutes-dialog { width: min(34rem, calc(100vw - 2rem)); max-height: calc(100dvh - 2rem); padding: 0; }
.minutes-dialog::backdrop { background: rgb(15 23 42 / 44%); }
.minutes-fields { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 9rem); gap: 12px; }
.minutes-close { display: grid; place-items: center; width: 2rem; height: 2rem; }
.minutes-close:hover, .minutes-cancel:hover { background: var(--app-neutral-btn-hover); }
.minutes-primary { color: var(--chat-input-bg); background: var(--chat-accent); }
.minutes-primary:enabled:hover { background: var(--chat-accent-hover); }
.minutes-action:disabled, .minutes-select:disabled { opacity: .56; cursor: not-allowed; }
.minutes-result { overflow-wrap: anywhere; }
.minutes-action:focus-visible, .minutes-select:focus-visible, .minutes-close:focus-visible { outline: 2px solid var(--chat-focus-ring); outline-offset: 2px; }
@media (max-width: 425px) { .minutes-fields { grid-template-columns: 1fr; } }
</style>
