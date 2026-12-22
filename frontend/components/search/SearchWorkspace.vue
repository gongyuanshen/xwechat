<template>
  <main class="records-page unified-search-page" :class="{ embedded }">
    <div ref="scroll" class="records-page__scroll" data-search-scroll>
      <div class="records-page__frame">
        <header v-if="embedded" class="lookup-header">
          <h2>查找结果 <span :class="{ 'privacy-blur': privacyMode }">{{ query }}</span></h2>
          <button type="button" class="search-button" @click="$emit('close')">关闭查找</button>
        </header>
        <header v-else class="records-masthead">
          <div class="records-masthead__identity"><h1>搜索</h1></div>
          <button type="button" class="search-button" @click="navigateTo('/library')">打开本地资料夹</button>
        </header>
        <div class="search-views" role="group" aria-label="查看范围">
          <button type="button" :aria-pressed="view === 'all'" @click="changeView('all')">全部内容</button>
          <button type="button" :aria-pressed="view === 'attachments'" @click="changeView('attachments')">附件</button>
        </div>
        <p v-if="accounts.error" class="search-error privacy-content" :class="{ 'privacy-blur': privacyMode }" role="alert">{{ accounts.error }} <button type="button" class="search-button" @click="accounts.ensureLoaded({ force: true })">重试账号加载</button></p>
        <form class="search-form" @submit.prevent="search">
          <div v-if="!embedded" class="search-controls">
            <label class="search-account">账号<select :value="selectedAccount" :disabled="accounts.loading || suspended" :class="{ 'privacy-blur': privacyMode }" @change="accounts.setSelectedAccount($event.target.value)"><option v-if="!accountOptions.length" value="">{{ accounts.loading ? '正在加载…' : accounts.error ? '账号加载失败' : '暂无资料账号' }}</option><option v-for="account in accountOptions" :key="account" :value="account">{{ account }}</option></select></label>
            <label class="search-query">关键词<input v-model="query" :disabled="inactive" :class="{ 'privacy-blur': privacyMode }" type="search" :placeholder="view === 'attachments' ? '附件名称或已识别文字，留空浏览附件' : '例如：合同 付款'" autocomplete="off" aria-describedby="search-keyword-help" /></label>
            <button type="submit" class="search-button primary" :disabled="inactive || (view === 'attachments' && !hasChat)">{{ view === 'attachments' ? '查询附件' : '搜索' }}</button>
          </div>
          <p v-if="!embedded" id="search-keyword-help" class="search-help">空格分隔的词需全部命中，最多 8 个词。只搜索已有内容，提取与识别需手动执行。</p>
          <div class="search-dates"><label>开始日期<input v-model="startDate" type="date" :disabled="inactive" /></label><label>结束日期<input v-model="endDate" type="date" :disabled="inactive" /></label><button v-if="embedded" :disabled="inactive" type="submit" class="search-button primary">{{ view === 'attachments' ? '查询附件' : '搜索' }}</button></div>
        </form>
        <p v-if="formError" class="search-error" :class="{ 'privacy-blur': privacyMode }" role="alert">{{ formError }}</p>
        <p v-if="suspended" role="status">已暂停查找。</p>
        <p v-else-if="accounts.loading && !selectedAccount" class="search-state" role="status">正在加载资料账号…</p>
        <p v-else-if="!selectedAccount && !accounts.error" class="search-state">暂无应用资料账号。可导入微信账号，或从“备份应用资料”恢复资料。</p>
        <ContentSearchResults v-else-if="selectedAccount && view === 'all'" ref="panel" :account="selectedAccount" :q="query" :start="startDate" :end="endDate" :revision="revision" :embedded="embedded" :restored="restored" :key="epoch" @attachments="changeView('attachments', $event)" />
        <AttachmentBrowser v-else-if="hasChat" :embedded="embedded" ref="panel" :account="selectedAccount" :q="query" :start="startDate" :end="endDate" :revision="revision" :restored="restored" :initial-kind="attachmentKind" :key="epoch" />
        <p v-else-if="selectedAccount" class="search-state" role="status">该账号尚未导入聊天数据库，无法浏览聊天附件。切换到“全部内容”可搜索已恢复的资料与笔记；保存的附件副本可在本地资料夹中查看。</p>
      </div>
    </div>
  </main>
</template>

<script setup>
import { computed, nextTick, onMounted, ref, unref, watch } from 'vue';
import { restoreSearchPosition, useSearchVisit } from '~/composables/useSearchVisit';
import { storeToRefs } from 'pinia';
import { isNavigationFailure } from 'vue-router';
import ContentSearchResults from '~/components/search/ContentSearchResults.vue';
import AttachmentBrowser from '~/components/search/AttachmentBrowser.vue';
import { useApplicationAccountsStore } from '~/stores/applicationAccounts';
import { useChatAccountsStore } from '~/stores/chatAccounts';
import { usePrivacyStore } from '~/stores/privacy';
import '~/assets/css/record-pages.css';

const props = defineProps({ embedded: Boolean, term: String, chatAccount: String });
defineEmits(['close']);
const accounts = useApplicationAccountsStore(), { selectedAccount: profile, revisions } = storeToRefs(accounts);
const chat = useChatAccountsStore();
const { privacyMode } = storeToRefs(usePrivacyStore());
const route = useRoute();
const { visit, lookup, epoch, suspended, clear } = useSearchVisit();
const localView = ref(visit.value?.embedded && visit.value.returning ? visit.value.view : 'all');
const localAttachmentKind = ref('');
const view = computed(() => props.embedded ? localView.value : route.query.view === 'attachments' ? 'attachments' : 'all');
const attachmentKind = computed(() => props.embedded ? localAttachmentKind.value : route.query.kind === 'voice' ? 'voice' : '');
const fastChatAccount = computed(() => {
  if (props.embedded || suspended.value || view.value !== 'attachments') return '';
  if (profile.value || accounts.loaded || accounts.error) return '';
  if (!chat?.loaded || !Array.isArray(chat.accounts)) return '';
  const candidate = String(unref(chat.selectedAccount) || '').trim();
  return candidate && chat.accounts.includes(candidate) ? candidate : '';
});
const selectedAccount = computed(() => props.embedded ? props.chatAccount : (profile.value || fastChatAccount.value));
const accountOptions = computed(() => (accounts.accounts.length ? accounts.accounts : (fastChatAccount.value ? chat.accounts : [])));
const revision = computed(() => revisions.value[selectedAccount.value] || 0);
const hasChat = computed(() => accounts.chatAccounts.includes(selectedAccount.value) || Boolean(fastChatAccount.value && selectedAccount.value === fastChatAccount.value));
const inactive = computed(() => suspended.value || !selectedAccount.value || accounts.loading);
const canRestore = trip => trip && !!trip.embedded === props.embedded && trip.account === selectedAccount.value
  && trip.revision === revision.value && trip.view === view.value && (!props.embedded || trip.returning);
const restored = ref(canRestore(visit.value) ? visit.value : null);
const scroll = ref(null), panel = ref(null), formError = ref('');
const query = ref(props.embedded ? props.term : restored.value?.q || ''), startDate = ref(restored.value?.start || ''), endDate = ref(restored.value?.end || '');
watch(() => props.term, term => { query.value = term; });
watch([selectedAccount, revision, epoch], () => {
  clear(); restored.value = null;
  query.value = ''; startDate.value = ''; endDate.value = '';
}, { flush: 'sync' });
watch(view, () => { restored.value = null; });
watch([query, startDate, endDate, selectedAccount, view], () => { formError.value = ''; });

async function changeView(next, kind = '') {
  const targetKind = next === 'attachments' && kind === 'voice' ? 'voice' : '';
  if (next === view.value && targetKind === attachmentKind.value) return;
  if (props.embedded) { localAttachmentKind.value = targetKind; localView.value = next; return; }
  try {
    const nextQuery = next === 'attachments' ? (targetKind ? { view: next, kind: targetKind } : { view: next }) : {};
    const result = await navigateTo({ path: '/search', query: nextQuery }, { replace: true });
    if (result === false || isNavigationFailure(result)) throw new Error('未能切换搜索范围，请重试。');
  } catch (cause) { formError.value = cause.message; }
}
function search() {
  formError.value = '';
  if (inactive.value) {
    formError.value = suspended.value ? '已暂停查找。' : accounts.loading ? '正在加载资料账号…' : '请选择资料账号。';
    return;
  }
  if (view.value === 'attachments' && !hasChat.value) { formError.value = '该账号尚未导入聊天数据库，无法查询聊天附件。'; return; }
  if (query.value.trim().split(/\s+/).filter(Boolean).length > 8) { formError.value = '每次最多搜索 8 个词，请减少空格分隔的关键词。'; return; }
  if (startDate.value && endDate.value && startDate.value > endDate.value) { formError.value = '开始日期不能晚于结束日期。'; return; }
  scroll.value.scrollTop = 0;
  return panel.value.search();
}
defineExpose({ search });
onMounted(async () => {
  const saved = visit.value;
  if (!saved) {
    const request = lookup.value;
    const loaded = await accounts.ensureLoaded();
    if (props.embedded && loaded && request && lookup.value === request && request.account === selectedAccount.value) {
      if (profile.value !== request.account) accounts.setSelectedAccount(request.account);
      await nextTick();
      if (lookup.value === request) search();
    }
    return;
  }
  if (!accounts.loaded && !accounts.loading && !suspended.value) {
    void accounts.ensureLoaded();
  }
  await nextTick();
  if (visit.value !== saved || !scroll.value) return;
  try {
    if (!canRestore(saved) || restored.value !== saved) throw new Error('账号、资料或来源已变化，原查找结果已失效。');
    restoreSearchPosition(scroll.value, saved);
  } catch (cause) { formError.value = cause.message; }
  finally { restored.value = null; clear(); }
});
</script>

<style scoped>
.unified-search-page .records-page__scroll { overflow-y: auto; }
.unified-search-page .records-page__frame { height: auto; min-height: 100%; overflow: visible; padding: 0 24px 24px; }
.unified-search-page .records-masthead { margin: 0 -24px 20px; }
.unified-search-page { container: lookup / inline-size; min-width:0; }
.embedded { padding:0; flex:1; }
.embedded .records-page__frame { padding:0 20px 16px; border:none; border-radius:0; }
.lookup-header { display:flex; align-items:center; justify-content:space-between; gap:12px; padding:18px 0 8px; }
.lookup-header h2 { display:flex; align-items:baseline; gap:10px; min-width:0; white-space:nowrap; font-size:18px; font-weight:600; }
.lookup-header h2 span { font-size:14px; color:var(--app-text-secondary); font-weight:400; overflow:hidden; text-overflow:ellipsis; }
.embedded .search-views { margin-bottom:12px; }
.embedded .search-dates { margin-bottom:12px; gap:8px; }
.embedded .search-dates label { flex:0 1 144px; }
.search-views { display: flex; gap: 20px; margin-bottom: 20px; border-bottom: 1px solid var(--app-border); }
.search-views button { padding: 8px 2px 12px; font-size: 14px; border-bottom: 2px solid transparent; color: var(--app-text-secondary); }
.search-views button[aria-pressed=true] { color: var(--app-text-primary); border-color: var(--app-accent); font-weight: 600; }
.search-controls { display: flex; align-items: end; gap: 12px; flex-wrap: wrap; }
.search-form label { display: grid; gap: 6px; min-width: 0; font-size: 12px; }
.search-account { flex: 1 1 180px; }
.search-query { flex: 3 1 300px; }
.search-form :is(input[type=search], input[type=date], select) { width: 100%; min-width: 0; height: 38px; padding: 7px 10px; border: 1px solid var(--app-border); border-radius: 7px; background: var(--app-surface-bg); color: var(--app-text-primary); caret-color: var(--app-accent); }
.search-button { min-height: 36px; padding: 7px 12px; border: 1px solid var(--app-border); border-radius: 7px; color: var(--app-text-primary); background: var(--app-surface-bg); font-size: 13px; white-space: nowrap; cursor: pointer; }
.search-button:hover:not(:disabled) { background: var(--app-surface-muted); }
.search-button:disabled { opacity: .55; cursor: default; }
.search-button.primary { background: var(--chat-accent); color: var(--chat-input-bg); border-color: var(--chat-accent); }
.search-button.primary:hover:not(:disabled) { background: var(--chat-accent-hover); }
.unified-search-page :is(button, input, select):focus-visible { outline: 2px solid var(--app-accent); outline-offset: 2px; }
.search-help, .search-dates p { font-size: 12px; line-height: 1.7; color: var(--app-text-secondary); }
.search-help { margin: 8px 0 14px; }
.search-dates { display: flex; gap: 12px; align-items: end; flex-wrap: wrap; margin-bottom: 20px; }
.search-dates label { flex: 0 1 170px; }
.search-dates p { margin: 0 0 8px; }
.search-state { padding: 14px 0; font-size: 13px; line-height: 1.7; color: var(--app-text-secondary); }
.search-error { font-size: 13px; color: var(--danger-color, #b91c1c); line-height: 1.7; overflow-wrap: anywhere; }
@container lookup (max-width: 620px) {
  .unified-search-page .records-page__frame { padding: 0 16px 16px; }
  .unified-search-page .records-masthead { margin: 0 -16px 16px; gap: 10px; }
  .search-controls .primary { width: 100%; }
  .search-query { flex-basis: 100%; }
  .search-dates label, .embedded .search-dates label { flex: 1 1 114px; }
  .search-form input[type=date] { padding-inline:4px; }
}
</style>
