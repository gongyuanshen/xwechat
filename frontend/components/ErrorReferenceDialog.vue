<template>
  <Teleport to="body">
    <dialog
      ref="panel"
      class="error-ref-dialog theme-scope rounded-[12px] border border-[var(--app-border)] bg-[var(--app-surface-bg)] text-[var(--app-text-primary)] shadow-2xl"
      aria-label="内置错误码排查指南"
      data-testid="error-reference-dialog"
      @cancel.prevent="closeErrorReference"
      @keydown.stop="onKeydown"
      @click.self="closeErrorReference"
    >
      <div class="flex max-h-[86vh] flex-col">
        <header class="flex items-start justify-between gap-3 border-b border-[var(--app-border-soft)] px-5 py-3.5">
          <div>
            <h2 class="text-[15px] font-bold">错误码速查与排查指南</h2>
            <p class="mt-0.5 text-[11px] text-[var(--app-text-muted)]">输入错误码或症状关键词。手册随应用提供，无需连接后端。</p>
          </div>
          <button type="button" aria-label="关闭排查指南" data-testid="error-ref-close-btn"
            class="h-7 w-7 shrink-0 rounded-md hover:bg-[var(--app-neutral-btn-hover)]" @click="closeErrorReference">×</button>
        </header>

        <div class="space-y-2.5 border-b border-[var(--app-border-soft)] bg-[var(--app-surface-soft)] px-5 py-3">
          <div class="flex items-center gap-2">
            <input ref="searchInput" v-model="searchQuery" type="search" aria-label="搜索错误码或症状" maxlength="180"
              data-testid="error-ref-search-input" placeholder="例如：快照 磁盘"
              class="min-w-0 flex-1 rounded-[7px] border border-[var(--app-border)] bg-[var(--app-surface-bg)] px-3 py-1.5 text-[12px] focus-visible:ring-1" />
            <button v-if="searchQuery || selectedCategory" type="button" data-testid="error-ref-clear-btn"
              class="shrink-0 rounded-[7px] border border-[var(--app-border)] px-2.5 py-1.5 text-[11px]" @click="resetFilters">清空筛选</button>
          </div>
          <div role="group" aria-label="错误分类" class="flex flex-wrap items-center gap-1.5">
            <button v-for="category in categories" :key="category.id" type="button"
              :data-testid="`error-ref-cat-${category.id || 'all'}`" :aria-pressed="selectedCategory === category.id"
              class="rounded-full border px-2.5 py-0.5 text-[11px]"
              :class="selectedCategory === category.id
                ? 'border-[#07b75b] bg-[#EAF8EF] font-medium text-[#078A45]'
                : 'border-[var(--app-border)] bg-[var(--app-surface-bg)] text-[var(--app-text-secondary)]'"
              @click="selectedCategory = category.id">{{ category.label }}（{{ category.count }}）</button>
          </div>
          <p class="sr-only" role="status">找到 {{ filteredItems.length }} 项</p>
        </div>

        <div ref="results" class="min-h-0 flex-1 space-y-3 overflow-y-auto px-5 py-4 scrollbar-custom">
          <p v-if="!filteredItems.length" data-testid="error-ref-empty"
            class="py-12 text-center text-[12px] text-[var(--app-text-muted)]">
            没有找到匹配条目。可清空筛选，或按故障现象搜索。
          </p>
          <article v-for="item in filteredItems" :key="item.code || item.title" :data-code="item.code"
            data-testid="error-ref-item" class="space-y-2 rounded-[10px] border border-[var(--app-border)] p-3.5">
            <div class="flex flex-wrap items-center gap-1.5">
              <code v-if="item.code" class="rounded bg-[var(--app-surface-muted)] px-1.5 py-0.5 font-mono text-[11px] font-semibold">{{ item.code }}</code>
              <span v-else class="text-[10px] text-[var(--app-text-muted)]">无固定错误码</span>
              <span class="rounded-full bg-[var(--app-surface-soft)] px-2 py-0.5 text-[10px] text-[var(--app-text-secondary)]">{{ item.categoryLabel }}</span>
              <span v-if="item.noAutoRetry" class="rounded-full border border-red-200 bg-red-50 px-2 py-0.5 text-[10px] text-red-700">不自动重试</span>
            </div>
            <h3 class="text-[13px] font-semibold">{{ item.title }}</h3>
            <p class="text-[12px] leading-relaxed text-[var(--app-text-secondary)]">{{ item.summary }}</p>
            <ol class="list-inside list-decimal space-y-0.5 rounded-[7px] bg-[var(--app-surface-soft)] p-2.5 text-[11px]">
              <li v-for="action in item.actions" :key="action">{{ action }}</li>
            </ol>
          </article>
        </div>
      </div>
    </dialog>
  </Teleport>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useErrorReference } from '~/composables/useErrorReference'
import { errorCategories, errorReferences, findErrorReferences } from '~/lib/error-reference'

const { request, closeErrorReference } = useErrorReference()
const panel = ref(null)
const searchInput = ref(null)
const results = ref(null)
const searchQuery = ref(request.value?.query ?? '')
const selectedCategory = ref('')
const categories = [{ id: '', label: '全部', count: errorReferences.length }, ...errorCategories]
const filteredItems = computed(() => findErrorReferences(searchQuery.value, selectedCategory.value))
let opener

function onKeydown(event) {
  if (event.key !== 'Escape' || event.isComposing) return
  event.preventDefault()
  closeErrorReference()
}

function resetFilters() {
  searchQuery.value = ''
  selectedCategory.value = ''
  searchInput.value.focus()
}

watch(request, next => {
  if (!next) return
  searchQuery.value = next.query
  selectedCategory.value = ''
  searchInput.value.focus()
})
watch([searchQuery, selectedCategory], () => { if (results.value) results.value.scrollTop = 0 })

onMounted(() => {
  opener = document.activeElement
  panel.value.showModal()
  searchInput.value.focus()
})
onBeforeUnmount(() => {
  panel.value.close()
  if (opener?.isConnected) opener.focus({ preventScroll: true })
})
</script>

<style scoped>
.error-ref-dialog {
  width: min(860px, calc(100% - 2rem));
  max-width: none;
  max-height: 90vh;
  margin: auto;
  padding: 0;
}
.error-ref-dialog::backdrop { background: rgb(0 0 0 / 45%); }
</style>
