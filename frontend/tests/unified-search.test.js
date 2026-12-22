import { mount, flushPromises } from '@vue/test-utils';
import { reactive, ref } from 'vue';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import SearchPage from '../pages/search.vue';

const state = vi.hoisted(() => ({ accounts: null, privacy: null }));
vi.mock('~/stores/applicationAccounts', () => ({ useApplicationAccountsStore: () => state.accounts }));
vi.mock('~/stores/privacy', () => ({ usePrivacyStore: () => state.privacy }));
vi.mock('~/stores/chatAccounts', () => ({ useChatAccountsStore: () => ({ selectedAccount: 'a', setSelectedAccount: vi.fn() }) }));
vi.mock('pinia', () => ({ storeToRefs: store => store }));
let wrapper, navigation, fetch, route;
const sources = ['chat', 'documents', 'contacts', 'ocr', 'notes', 'favorites', 'sns'];
const row = (source, id = 'one') => ({ id, source, title: `${source}标题`, snippet: '<img src=x onerror=alert(1)> 合同 付款', matched_fields: ['content'], timestamp: 10, ...(source === 'notes' ? { library_item_id: id, folder_id: 'folder', folder_name: '项目资料', item_kind: 'report' } : { username: 'room', anchor: `db:t:${id}`, conversation_name: '项目群', sender: 'alice', sender_name: 'Alice' }) });
const result = (source, extra = {}) => ({ account: 'a', query: '合同', snapshotGeneration: 'snapshot-1', source, status: 'ready', items: [row(source)], has_more: false, next_offset: 1, coverage: { available: 8, searched: 8, message: '当前来源覆盖说明' }, elapsed_ms: 3.4, ...extra });
const group = source => wrapper.get(`[data-source="${source}"]`);
const submit = async (q = '合同') => { await wrapper.get('input[type=search]').setValue(q); await wrapper.get('form').trigger('submit'); await flushPromises(); };
const button = (scope, text) => scope.findAll('button').find(node => node.text() === text);
beforeEach(() => {
  state.accounts = { selectedAccount: ref('a'), revisions: ref({}), accounts: ['a', 'b'], chatAccounts: ['a'], error: '', loading: false, ensureLoaded: vi.fn(async () => true), setSelectedAccount: value => { state.accounts.selectedAccount.value = value; } };
  state.privacy = { privacyMode: ref(false) };
  navigation = { 'ai-navigation-target': ref(null), 'library-navigation-target': ref(null) };
  fetch = vi.fn(async (url, options) => result(options.query.source));
  vi.stubGlobal('$fetch', fetch); vi.stubGlobal('useApiBase', () => '/api');
  vi.stubGlobal('useHead', vi.fn()); vi.stubGlobal('useState', key => navigation[key] ??= ref(null));
  route = reactive({ query: {}, path: '/search' });
  vi.stubGlobal('useRoute', () => route);
  vi.stubGlobal('navigateTo', vi.fn(async target => { if (typeof target === 'object' && target.path === '/search') route.query = target.query; return true; }));
});
afterEach(() => { wrapper?.unmount(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });
const open = async () => { wrapper = mount(SearchPage); await flushPromises(); };

it('does not accept a term or dates that initial account hydration would erase', async () => {
  state.accounts.selectedAccount.value = '';
  state.accounts.loading = true;
  await open();
  expect(wrapper.text()).toContain('正在加载资料账号');
  expect(wrapper.text()).not.toContain('暂无应用资料账号');
  for (const field of wrapper.findAll('input, button[type=submit]')) expect(field.element.disabled).toBe(true);
  state.accounts.loading = false;
  state.accounts.selectedAccount.value = 'a';
  await flushPromises();
  expect(wrapper.get('input[type=search]').element.disabled).toBe(false);
  await submit();
  expect(fetch).toHaveBeenCalledTimes(7);
});

it('uses one shared form and account for both views, keeping restored-only attachments unavailable', async () => {
  await open();
  await wrapper.get('input[type=search]').setValue('合同 付款');
  state.accounts.selectedAccount.value = 'b'; await flushPromises();
  await button(wrapper, '附件').trigger('click'); await flushPromises();
  expect(wrapper.findAll('input[type=search]')).toHaveLength(1);
  expect(wrapper.get('input[type=search]').element.value).toBe('');
  expect(wrapper.text()).toContain('该账号尚未导入聊天数据库');
  expect(fetch).not.toHaveBeenCalled();
  await button(wrapper, '全部内容').trigger('click'); await flushPromises();
  await submit('合同 付款');
  expect(fetch.mock.calls.every(call => call[1].query.account === 'b')).toBe(true);
});

it('queries each selected source only after submission, shows provenance and renders snippets as text', async () => {
  await open(); expect(fetch).not.toHaveBeenCalled();
  await submit('合同 付款');
  expect(fetch).toHaveBeenCalledTimes(7);
  for (const source of sources) {
    const query = { account: 'a', q: '合同 付款', source, offset: 0, limit: 20 };
    if (source === 'ocr') query.images_only = true;
    expect(fetch).toHaveBeenCalledWith('/api/search', expect.objectContaining({ query, retry: 0, signal: expect.any(AbortSignal) }));
    expect(group(source).text()).toContain(`${source}标题`);
    expect(group(source).text()).toContain('当前来源覆盖说明');
    expect(group(source).find('img').exists()).toBe(false);
  }
  expect(group('chat').text()).toContain('项目群'); expect(group('notes').text()).toContain('项目资料');
});

it('keeps failure, unavailable, indexing, unknown coverage and successful empty results distinct', async () => {
  fetch.mockImplementation(async (url, { query }) => {
    if (query.source === 'chat') throw { data: { detail: { message: '聊天索引损坏' } } };
    if (query.source === 'documents') return result('documents', { status: 'unavailable', items: [], coverage: { available: null, searched: null, message: '尚未导入聊天数据' } });
    if (query.source === 'ocr') return result('ocr', { status: 'index_building', items: [], coverage: { available: null, searched: null, index: { upToDate: false }, message: '索引正在准备' } });
    return result('notes', { items: [] });
  });
  await open(); await submit();
  expect(group('chat').text()).toContain('聊天索引损坏'); expect(group('chat').text()).not.toContain('没有匹配');
  expect(group('documents').text()).toContain('尚未导入聊天数据'); expect(group('documents').text()).toContain('未知');
  expect(group('ocr').text()).toContain('索引正在准备'); expect(group('notes').text()).toContain('没有匹配');
  expect(group('ocr').text()).not.toContain('索引快照后还有更新');
});

it('appends only the requested source page and preserves loaded rows on explicit retry', async () => {
  fetch.mockImplementation(async (url, { query }) => result(query.source, query.source === 'chat' ? { has_more: true, next_offset: 20 } : {}));
  await open(); await submit();
  fetch.mockRejectedValueOnce(new Error('第二页读取失败'));
  await button(group('chat'), '加载更多').trigger('click'); await flushPromises();
  expect(group('chat').text()).toContain('chat标题'); expect(group('chat').text()).toContain('第二页读取失败');
  fetch.mockResolvedValueOnce(result('chat', { items: [row('chat', 'two')], next_offset: 21 }));
  await button(group('chat'), '重试此来源').trigger('click'); await flushPromises();
  expect(fetch.mock.calls.at(-1)[1].query.offset).toBe(20);
  expect(group('chat').findAll('.search-result')).toHaveLength(2);
  expect(group('notes').findAll('.search-result')).toHaveLength(1);
});

it('returns to an expanded file group with the loaded cursor, exact focus and no page-one query', async () => {
  const page = (from, count) => Array.from({ length: count }, (_, i) => row('documents', String(from + i)));
  fetch.mockImplementation(async (url, { query }) => result('documents', {
    items: page(query.offset + 1, 20), has_more: true, next_offset: query.offset + 20,
  }));
  await open();
  await wrapper.get('input[type=search]').setValue('青杉');
  await button(wrapper, '只看文件').trigger('click'); await flushPromises();
  expect(group('documents').findAll('article')).toHaveLength(3);
  await button(wrapper, '展开其余 17 条').trigger('click');
  await button(wrapper, '检索范围').trigger('click');
  await button(wrapper, '加载更多').trigger('click'); await flushPromises();
  await group('documents').findAll('[data-search-open]')[30].trigger('click');
  expect(navigation['ai-navigation-target'].value.anchor).toBe('db:t:31');
  wrapper.unmount();
  wrapper = mount(SearchPage, { attachTo: document.body }); await flushPromises();
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(group('documents').findAll('article')).toHaveLength(40);
  expect(button(wrapper, '检索范围').attributes('aria-expanded')).toBe('true');
  expect(wrapper.get('.search-returned [data-search-open]').element).toBe(document.activeElement);
  expect(wrapper.get('.search-returned').attributes('data-search-key')).toContain('"31"');
  await button(wrapper, '加载更多').trigger('click'); await flushPromises();
  expect(fetch.mock.calls.map(([, options]) => options.query.offset)).toEqual([0, 20, 40]);
});

it('does not splice another snapshot into an existing group', async () => {
  fetch.mockResolvedValueOnce(result('chat', { has_more: true, next_offset: 1 }));
  await open(); await submit();
  fetch.mockResolvedValueOnce(result('chat', { snapshotGeneration: 'snapshot-2', items: [row('chat', 'two')] }));
  await button(group('chat'), '加载更多').trigger('click'); await flushPromises();
  expect(group('chat').text()).toContain('资料快照已更换');
  expect(group('chat').findAll('article')).toHaveLength(1);
  expect(group('notes').text()).toContain('notes标题');
});

it('receives an exact account-scoped original for a contact, favorite, or string timeline ID', async () => {
  const targets = {
    contacts: { id: 'user2', username: 'user2' },
    favorites: { id: '1:9007199254740993', localId: 1, serverId: '9007199254740993' },
    sns: { id: '18446744073709551615', username: 'user3' },
  };
  fetch.mockImplementation(async (url, { query: { source } }) => result(source, {
    items: [{ ...row(source), ...targets[source] }],
  }));
  await open(); await submit();
  for (const [source, target] of Object.entries(targets)) {
    await group(source).get('[data-search-open]').trigger('click');
    expect(navigation['search-visit'].value).toMatchObject({
      path: '/' + source, account: 'a', target: { ...target, snapshotGeneration: 'snapshot-1' },
    });
  }
});

it.each(['query', 'source', 'account', 'revision', 'unmount'])('cancels %s changes and rejects a late prior result', async changed => {
  let resolve;
  fetch.mockImplementationOnce(() => new Promise(done => { resolve = done; }));
  await open(); await submit();
  const signal = fetch.mock.calls[0][1].signal;
  if (changed === 'query') await wrapper.get('input[type=search]').setValue('新条件');
  if (changed === 'source') await wrapper.get('input[value=chat]').setValue(false);
  if (changed === 'account') state.accounts.selectedAccount.value = 'b';
  if (changed === 'revision') state.accounts.revisions.value = { a: 1 };
  if (changed === 'unmount') wrapper.unmount();
  await flushPromises();
  expect(signal.aborted).toBe(true);
  resolve(result('chat', { items: [{ ...row('chat'), title: '旧查询秘密' }] })); await flushPromises();
  if (changed !== 'unmount') { expect(wrapper.text()).not.toContain('旧查询秘密'); expect(wrapper.findAll('.search-result')).toHaveLength(0); }
});

it('allows restored-only accounts and navigates with authoritative source identities', async () => {
  state.accounts.chatAccounts = []; await open(); await submit();
  await button(group('notes'), '打开资料').trigger('click');
  expect(navigation['library-navigation-target'].value).toEqual({ account: 'a', item_id: 'one' });
  expect(navigateTo).toHaveBeenCalledWith('/library');
  await button(group('chat'), '打开原消息').trigger('click');
  expect(navigation['ai-navigation-target'].value).toEqual({ kind: 'source', origin: 'search', account: 'a', username: 'room', anchor: 'db:t:one', signal: expect.any(AbortSignal), snapshotGeneration: 'snapshot-1' });
});

it('clears only a failed navigation target and displays private errors with private query and result text', async () => {
  state.privacy.privacyMode.value = true; await open(); await submit();
  navigateTo.mockRejectedValueOnce(new Error('私有来源无法打开'));
  await button(group('notes'), '打开资料').trigger('click'); await flushPromises();
  expect(navigation['library-navigation-target'].value).toBeNull();
  expect(wrapper.get('input[type=search]').classes()).toContain('privacy-blur');
  expect(group('notes').get('.search-result-copy').classes()).toContain('privacy-blur');
  expect(group('notes').get('[role=alert]').classes()).toContain('privacy-blur');
});

it('rejects empty query, excessive terms and reversed dates before any source request', async () => {
  await open(); await submit(''); expect(fetch).not.toHaveBeenCalled();
  await submit('1 2 3 4 5 6 7 8 9'); expect(fetch).not.toHaveBeenCalled();
  const dates = wrapper.findAll('input[type=date]'); await dates[0].setValue('2026-10-13'); await dates[1].setValue('2026-10-12');
  await submit(); expect(fetch).not.toHaveBeenCalled(); expect(wrapper.get('[role=alert]').text()).toContain('开始日期');
});

it('shows current extraction counts and index freshness without claiming full OCR coverage', async () => {
  fetch.mockImplementation(async (url, { query }) => result(query.source, { coverage: { available: 20, searched: 8, message: '仅查询有效缓存', index: { ready: true, upToDate: false }, counts: { complete: 5, partial: 3, no_text: 2, not_extracted: 7, stale: 3, document_text: 6, local_ocr: 4 } } }));
  await open(); await submit();
  expect(group('documents').text()).toContain('当前结果不覆盖全部最新消息');
  expect(group('documents').text()).toContain('范围内 20 项 · 可搜索内容 8 项');
  for (const text of ['完整提取 5', '部分提取 3', '未提取到文字 2', '尚未提取 7', '来源已变化 3', '文档提取 6', 'OCR 识别 4']) expect(group('documents').text()).toContain(text);
  expect(group('documents').text()).not.toContain('%');
});

it('labels revoked snapshots and every backend matched field using user-readable text', async () => {
  fetch.mockResolvedValue(result('chat', { items: [{ ...row('chat'), is_revoked: true, revoke_time: 15, matched_fields: ['url', 'quoteTitle', 'quoteContent', 'amount', 'extracted_text'] }] }));
  await open(); await submit();
  expect(group('chat').text()).toContain('已撤回');
  expect(group('chat').text()).toContain('链接、引用标题、引用正文、金额、已提取文字');
});

it('keeps scanned files in OCR when the Files group is not selected', async () => {
  await open();
  await wrapper.get('input[value=documents]').setValue(false);
  await submit();
  const ocr = fetch.mock.calls.find(call => call[1].query.source === 'ocr');
  expect(ocr[1].query).not.toHaveProperty('images_only');
});

it('submits dates and only chosen sources while keeping source loading states independent', async () => {
  let resolve;
  fetch.mockImplementationOnce(() => new Promise(done => { resolve = done; }));
  await open(); for (const source of ['documents', 'contacts', 'ocr', 'favorites', 'sns']) await wrapper.get(`input[value=${source}]`).setValue(false);
  const dates = wrapper.findAll('input[type=date]'); await dates[0].setValue('2026-10-01'); await dates[1].setValue('2026-10-02');
  await submit();
  expect(fetch.mock.calls.map(call => call[1].query.source)).toEqual(['chat', 'notes']);
  expect(fetch.mock.calls[0][1].query).toMatchObject({ start_time: new Date('2026-10-01T00:00:00').getTime() / 1000, end_time: new Date('2026-10-02T23:59:59').getTime() / 1000 });
  expect(group('chat').text()).toContain('正在查询'); expect(group('notes').text()).toContain('notes标题');
  resolve(result('chat')); await flushPromises();
});

it('keeps biz opt-in by default and jumps to /biz with exact official account anchor when selected', async () => {
  const bizHit = {
    id: 'biz:biz_message_0:Msg_travel:20:0',
    source: 'biz',
    anchor: 'biz:biz_message_0:Msg_travel:20:0',
    username: 'gh_airline_service',
    biz_name: '云端航旅服务',
    conversation_name: '云端航旅服务',
    item_kind: 'service_card',
    local_id: 20,
    article_index: 0,
    title: '航班行程与电子账单提醒',
    snippet: '航班号：MU5101 账单金额：￥1,280.00',
    matched_fields: ['title', 'body'],
    timestamp: 1750241300,
  };
  fetch.mockImplementation(async (url, { query }) => result(query.source, query.source === 'biz' ? { items: [bizHit] } : {}));
  await open();
  expect(wrapper.get('input[value=biz]').element.checked).toBe(false);
  await wrapper.get('input[value=biz]').setValue(true);
  await submit('账单');
  expect(fetch).toHaveBeenCalledTimes(8);
  expect(group('biz').text()).toContain('云端航旅服务');
  expect(group('biz').text()).toContain('服务通知');
  expect(group('biz').text()).toContain('标题、卡片正文');
  await group('biz').get('[data-search-open]').trigger('click');
  expect(navigation['search-visit'].value).toMatchObject({
    path: '/biz',
    account: 'a',
    target: {
      account: 'a',
      id: bizHit.id,
      username: 'gh_airline_service',
      localId: 20,
      articleIndex: 0,
      anchor: bizHit.anchor,
      snapshotGeneration: 'snapshot-1',
    },
  });
});
