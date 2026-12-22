import { mount, flushPromises } from '@vue/test-utils';
import { ref } from 'vue';
import { beforeEach, afterEach, expect, it, vi } from 'vitest';
import LibraryDossier from '../components/library/LibraryDossier.vue';

const state = vi.hoisted(() => ({ api: null }));
vi.mock('~/composables/useLibraryApi', () => ({ useLibraryApi: () => state.api }));
const evidence = { id: 'item', kind: 'report', title: '论文结论', content: '新结论', notes: '核对笔记', tags: [], verified: false,
  source: null, report: { answer: '原始结论', citations: [], references: [] } };
const preview = () => ({ token: 'a'.repeat(64), folder_name: '论文投稿', previous_folder_name: '论文投稿', item_count: 1,
  versions: [{ id: 'v1', number: 1, name: '初稿', created_at: 1 }],
  changes: { added: [], removed: [], changed: [{ before: { ...evidence, content: '旧结论' }, after: evidence, fields: ['content'] }] } });
let wrapper;
beforeEach(() => {
  state.api = { getDossier: vi.fn(async () => preview()), saveVersion: vi.fn(), getVersion: vi.fn() };
  vi.stubGlobal('useState', () => ({ value: null }));
});
afterEach(() => { wrapper?.unmount(); vi.unstubAllGlobals(); });

it('compares report bodies and saves explicit human change notes with the reviewed token', async () => {
  state.api.saveVersion.mockResolvedValue({ number: 2 });
  wrapper = mount(LibraryDossier, { props: { account: 'a', folderId: 'folder', privacyMode: false } });
  await flushPromises();
  expect(wrapper.text()).toContain('旧结论');
  expect(wrapper.text()).toContain('新结论');
  await wrapper.find('[name="version-name"]').setValue('修订');
  await wrapper.find('[name="arrangements"]').setValue('延期至周一');
  await wrapper.find('[name="conclusions"]').setValue('修正原截止时间');
  await wrapper.find('form').trigger('submit');
  await flushPromises();
  expect(state.api.saveVersion).toHaveBeenCalledWith('a', 'folder', {
    name: '修订', arrangements: '延期至周一', conclusions: '修正原截止时间', expected_token: 'a'.repeat(64),
  });
  expect(wrapper.text()).toContain('已保存第 2 版');
});

it('keeps draft notes and shows a conflict without automatically retrying or accepting it', async () => {
  state.api.saveVersion.mockRejectedValue({ data: { detail: '资料已变化，请刷新变化对照' } });
  wrapper = mount(LibraryDossier, { props: { account: 'a', folderId: 'folder' } });
  await flushPromises();
  await wrapper.find('[name="version-name"]').setValue('修订');
  await wrapper.find('[name="arrangements"]').setValue('不要丢失');
  await wrapper.find('form').trigger('submit'); await flushPromises();
  expect(wrapper.find('[role="alert"]').text()).toContain('资料已变化');
  expect(wrapper.find('[name="arrangements"]').element.value).toBe('不要丢失');
  expect(state.api.saveVersion).toHaveBeenCalledTimes(1);
});

it('privacy mode masks attachment titles returned in version-save errors', async () => {
  state.api.saveVersion.mockRejectedValue({ data: { detail: '无法保存专题版本：附件副本“私人标题”缺失' } });
  wrapper = mount(LibraryDossier, { props: { account: 'a', folderId: 'folder', privacyMode: true } });
  await flushPromises();
  await wrapper.find('[name="version-name"]').setValue('修订');
  await wrapper.find('form').trigger('submit'); await flushPromises();
  expect(wrapper.find('[role="alert"]').text()).toContain('私人标题');
  expect(wrapper.find('[role="alert"]').classes()).toContain('privacy-blur');
});

it('clears old history and ignores a late response after account and folder switch', async () => {
  let resolveOld;
  state.api.getVersion.mockImplementation(() => new Promise(resolve => { resolveOld = resolve; }));
  wrapper = mount(LibraryDossier, { props: { account: 'a', folderId: 'folder' } });
  await flushPromises();
  await wrapper.find('[name="history-version"]').setValue('v1');
  await wrapper.setProps({ account: 'b', folderId: 'other' }); await flushPromises();
  resolveOld({ id: 'v1', number: 1, name: '私人旧版本', arrangements: '', conclusions: '', items: [evidence], changes: preview().changes });
  await flushPromises();
  expect(wrapper.text()).not.toContain('私人旧版本');
  expect(wrapper.find('[name="history-version"]').element.value).toBe('');
});

it('historical snapshots display their own evidence, notes and masked content with working source controls', async () => {
  state.api.getVersion.mockResolvedValue({ id: 'v1', number: 1, name: '初稿', folder_name: '论文投稿', created_at: 1,
    arrangements: '周五提交', conclusions: '待核对旧结论', previous_id: null,
    items: [{ ...evidence, kind: 'message', report: null, source: { username: 'friend', anchor: 'db:t:1' } }],
    changes: { added: [], removed: [], changed: [] } });
  wrapper = mount(LibraryDossier, { props: { account: 'a', folderId: 'folder', privacyMode: true } });
  await flushPromises();
  await wrapper.find('[name="history-version"]').setValue('v1'); await flushPromises();
  expect(wrapper.text()).toContain('周五提交');
  expect(wrapper.text()).toContain('待核对旧结论');
  await wrapper.findAll('button').find(button => button.text() === '此版本全部资料').trigger('click');
  expect(wrapper.find('.dossier-evidence pre').classes()).toContain('privacy-blur');
  const locate = wrapper.findAll('button').find(button => button.text() === '打开原消息');
  expect(locate.element.closest('.privacy-blur')).toBeNull();
  await locate.trigger('click');
  expect(wrapper.emitted('locate')[0][0]).toEqual({ username: 'friend', anchor: 'db:t:1' });
});

it('launches an account-scoped Agent question from the selected immutable version', async () => {
  const target = { value: null }, navigate = vi.fn(async () => true)
  vi.stubGlobal('useState', () => target); vi.stubGlobal('navigateTo', navigate)
  state.api.getVersion.mockResolvedValue({ id: 'v1', number: 1, name: '初稿', folder_name: '论文投稿', created_at: 1, arrangements: '', conclusions: '', items: [evidence], changes: { added: [], removed: [], changed: [] } })
  wrapper = mount(LibraryDossier, { props: { account: 'a', folderId: 'folder' } })
  await flushPromises()
  expect(wrapper.find('[aria-label="基于此版本提问"]').exists()).toBe(false)
  await wrapper.find('[name="history-version"]').setValue('v1'); await flushPromises()
  await wrapper.find('[aria-label="基于此版本提问"]').trigger('click'); await flushPromises()
  expect(target.value).toMatchObject({ account: 'a', folder_id: 'folder', version_id: 'v1', folder_name: '论文投稿', version_name: '初稿', version_number: 1 })
  expect(navigate).toHaveBeenCalledWith('/agent')
  vi.unstubAllGlobals()
})

it('downloads from the selected history version and exposes missing-copy errors without a retry', async () => {
  state.api.getVersion.mockResolvedValue({ id: 'v1', number: 1, name: '初稿', folder_name: '论文投稿', created_at: 1,
    arrangements: '', conclusions: '', previous_id: null,
    items: [{ ...evidence, kind: 'attachment', report: null, attachment: { name: '材料.pdf', preservation_note: '' } }],
    changes: { added: [], removed: [], changed: [] } });
  state.api.downloadVersionAttachment = vi.fn().mockRejectedValue(new Error('历史附件副本缺失'));
  wrapper = mount(LibraryDossier, { props: { account: 'a', folderId: 'folder' } });
  await flushPromises();
  await wrapper.find('[name="history-version"]').setValue('v1'); await flushPromises();
  await wrapper.findAll('button').find(button => button.text() === '此版本全部资料').trigger('click');
  await wrapper.findAll('button').find(button => button.text() === '下载附件副本').trigger('click'); await flushPromises();
  expect(state.api.downloadVersionAttachment).toHaveBeenCalledExactlyOnceWith('a', 'folder', 'v1', 'item');
  expect(wrapper.find('[role="alert"]').text()).toContain('历史附件副本缺失');
});

it('a failed Agent navigation clears its published version target and displays the real error', async () => {
  const target = ref(null)
  vi.stubGlobal('useState', () => target); vi.stubGlobal('navigateTo', vi.fn().mockRejectedValue(new Error('助手页面加载失败')))
  state.api.getVersion.mockResolvedValue({ id: 'v1', number: 1, name: '初稿', folder_name: '论文投稿', created_at: 1, arrangements: '', conclusions: '', items: [evidence], changes: { added: [], removed: [], changed: [] } })
  wrapper = mount(LibraryDossier, { props: { account: 'a', folderId: 'folder' } })
  await flushPromises(); await wrapper.find('[name="history-version"]').setValue('v1'); await flushPromises()
  await wrapper.find('[aria-label="基于此版本提问"]').trigger('click'); await flushPromises()
  expect(target.value).toBeNull()
  expect(wrapper.find('[role="alert"]').text()).toContain('助手页面加载失败')
});


const topicSearch = { id: 'first', name: '项目', criteria: { retrieval_mode: 'keyword', scope: 'global',
  session_type: 'single', query: '项目', relative_days: 7 } };
const topicButton = text => wrapper.findAll('button').find(el => el.text() === text);
async function openTopic(searches) {
  state.api.getDossier.mockResolvedValue({ ...preview(), search_id: 'first' });
  state.api.listSearches = vi.fn(async () => searches);
  wrapper = mount(LibraryDossier, { props: { account: 'a', folderId: 'folder', privacyMode: false } });
  await flushPromises();
  await topicButton('主题归档 · 检查新匹配').trigger('click');
  await flushPromises();
}
it('freezes rolling keyword dates, separates changes from new records and requires explicit selection', async () => {
  const source = { username: 'friend', anchor: 'msg:table:1', text: 'new text', create_time: 100 };
  const page = { account: 'a', folder_id: 'folder', search_id: 'first', scanned: 20, complete: true,
    token: 'key', as_of: 120000, start: 0, end: 120000, has_more: true, offset: 0,
    candidates: [{ signature: 'new', source, changed: false }, { signature: 'edit', source: { ...source, text: 'edited' }, changed: true }] };
  state.api.checkTopic = vi.fn().mockResolvedValueOnce(page)
    .mockResolvedValueOnce({ ...page, candidates: page.candidates.slice(1) })
    .mockResolvedValueOnce({ ...page, offset: 20, has_more: false, complete: false, candidates: [] });
  await openTopic([topicSearch]);
  await topicButton('检查新匹配').trigger('click');
  await flushPromises();
  expect(wrapper.get('.topic-matches').text()).toContain('未归档 1 · 原文变化 1');
  await wrapper.get('.topic-matches input').setValue(true);
  expect(topicButton('下一页').element.disabled).toBe(true);
  await topicButton('归档所选原文（1）').trigger('click');
  await flushPromises();
  expect(state.api.checkTopic.mock.calls[1][2]).toEqual({ search_id: 'first', token: 'key', as_of: 120000, limit: 20, offset: 0, selected: ['new'] });
  await topicButton('下一页').trigger('click');
  await flushPromises();
  expect(state.api.checkTopic.mock.calls[2][2]).toEqual({ search_id: 'first', token: 'key', as_of: 120000, limit: 20, offset: 20 });
  expect(wrapper.get('.topic-matches').text()).toContain('索引覆盖不完整');
  expect(state.api.saveVersion).not.toHaveBeenCalled();
});
it('requires relinking a deleted or hybrid saved search and never mutates it automatically', async () => {
  await openTopic([{ ...topicSearch, criteria: { retrieval_mode: 'hybrid' } }]);
  expect(wrapper.get('.topic-matches').text()).toContain('请重新选择');
  expect(topicButton('检查新匹配').element.disabled).toBe(true);
  expect(wrapper.findAll('.topic-matches select option')).toHaveLength(1);
});

it('displays exact normal-message count after anti-revoke exclusion and keeps next page when page one has zero normal hits', async () => {
  const source = (n) => ({ username: 'friend', anchor: `message_0:Msg_peer:${n}`, text: `正常消息 ${n}`, create_time: 100 + n });
  const basePage = { account: 'a', folder_id: 'folder', search_id: 'first', token: 'key', as_of: 120000, start: 0, end: 120000 };
  state.api.checkTopic = vi.fn()
    .mockResolvedValueOnce({ ...basePage, offset: 0, scanned: 3, complete: true, has_more: false,
      candidates: [1, 2, 3].map(n => ({ signature: `sig-${n}`, source: source(n), changed: false })) })
    .mockResolvedValueOnce({ ...basePage, offset: 0, scanned: 0, complete: true, has_more: true, candidates: [] })
    .mockResolvedValueOnce({ ...basePage, offset: 0, scanned: 0, complete: true, has_more: false, candidates: [] });
  await openTopic([topicSearch]);
  await topicButton('检查新匹配').trigger('click');
  await flushPromises();
  expect(wrapper.get('.topic-matches').text()).toContain('本页匹配 3 条 · 未归档 3 · 原文变化 0');
  expect(wrapper.get('.topic-matches').text()).not.toContain('索引覆盖不完整');

  await topicButton('检查新匹配').trigger('click');
  await flushPromises();
  expect(wrapper.get('.topic-matches').text()).toContain('本页匹配 0 条 · 未归档 0 · 原文变化 0');
  expect(wrapper.get('.topic-matches').text()).not.toContain('此范围没有匹配的消息');
  expect(topicButton('下一页').element.disabled).toBe(false);

  await topicButton('检查新匹配').trigger('click');
  await flushPromises();
  expect(wrapper.get('.topic-matches').text()).toContain('此范围没有匹配的消息');
});

it('displays resolved conversation and group sender names instead of raw wxid or @chatroom in TopicMatches', async () => {
  const convSearch = {
    id: 'first',
    name: '设计群专题',
    conversation_name: '项目核心群',
    criteria: {
      retrieval_mode: 'keyword',
      scope: 'conversation',
      username: '99887766@chatroom',
      session_type: '',
      query: '排期',
      relative_days: 7,
    },
  };
  const groupSource = {
    username: '99887766@chatroom',
    anchor: 'message_0:Msg_group:10',
    text: '周五确认排期',
    sender: 'wxid_linzhou',
    create_time: 1700000000,
  };
  const directSource = {
    username: 'wxid_linzhou',
    anchor: 'message_0:Msg_peer:11',
    text: '私聊排期确认',
    sender: 'wxid_linzhou',
    create_time: 1700000100,
  };
  state.api.checkTopic = vi.fn().mockResolvedValue({
    account: 'a',
    folder_id: 'folder',
    search_id: 'first',
    conversation_name: '项目核心群',
    scanned: 2,
    complete: true,
    token: 'tok-names',
    as_of: 1700000200,
    start: 1699395400,
    end: 1700000200,
    has_more: false,
    offset: 0,
    candidates: [
      { signature: 'sig-group', source: groupSource, changed: false, conversation_name: '项目核心群', sender_name: '林舟' },
      { signature: 'sig-direct', source: directSource, changed: false, conversation_name: '林舟' },
    ],
  });

  await openTopic([convSearch]);
  const panel = wrapper.get('.topic-matches');
  // Scope line resolves conversation_name before clicking check.
  expect(panel.text()).toContain('项目核心群');
  expect(panel.text()).not.toContain('99887766@chatroom');

  await topicButton('检查新匹配').trigger('click');
  await flushPromises();

  expect(panel.text()).toContain('项目核心群 · 林舟');
  expect(panel.text()).toContain('林舟 ·');
  expect(panel.text()).not.toContain('99887766@chatroom');
  expect(panel.text()).not.toContain('wxid_linzhou');

  // Locating original message still emits raw source with stable username/anchor.
  await panel.findAll('button').find(btn => btn.text() === '原消息').trigger('click');
  expect(wrapper.emitted('locate')[0][0]).toEqual(groupSource);
});

it('displays favorite and biz provenance in dossier versions and locates original_chat only when verified', async () => {
  const favBacked = {
    id: 'fav-backed',
    kind: 'favorite',
    title: '合同条款收藏',
    content: '周五前签署合同',
    notes: '',
    tags: ['项目'],
    verified: true,
    report: null,
    source: {
      source_kind: 'favorite',
      favorite_id: '1:9007199254740993111',
      local_id: 1,
      server_id: '9007199254740993111',
      type_label: '文本',
      username: 'wxid_peer',
      anchor: 'favorite:1:9007199254740993111',
      sender: '林舟',
      create_time: 1700000900,
      render_type: 'favorite',
      text: '周五前签署合同',
      original_chat: { username: 'wxid_peer', anchor: 'message_0:Msg_peer:5', server_id: '9007199254740993501' },
    },
  };
  const favNoteOnly = {
    id: 'fav-note',
    kind: 'favorite',
    title: '独立评审笔记',
    content: '核对红线清单',
    notes: '',
    tags: [],
    verified: false,
    report: null,
    source: {
      source_kind: 'favorite',
      favorite_id: '5:9007199254740993115',
      local_id: 5,
      server_id: '9007199254740993115',
      type_label: '笔记',
      username: 'favorite:5:9007199254740993115',
      anchor: 'favorite:5:9007199254740993115',
      sender: '我',
      create_time: 1700000860,
      render_type: 'favorite',
      text: '核对红线清单',
    },
  };
  const bizItem = {
    id: 'biz-art',
    kind: 'biz',
    title: '效率周刊精选',
    content: '本地知识库实践指南',
    notes: '',
    tags: [],
    verified: false,
    report: null,
    source: {
      source_kind: 'biz',
      username: 'gh_demo',
      anchor: 'biz:biz_message_0:Msg_gh_demo:42:0',
      biz_name: '效率周刊',
      local_id: 42,
      article_index: 0,
      sender: '效率周刊',
      create_time: 1700000700,
      render_type: 'biz_article',
      text: '本地知识库实践指南',
      url: 'https://mp.weixin.qq.com/s/demo',
    },
  };
  state.api.getVersion.mockResolvedValue({
    id: 'v1', number: 1, name: '归档首版', folder_name: '专题', created_at: 1,
    arrangements: '', conclusions: '', previous_id: null,
    items: [favBacked, favNoteOnly, bizItem],
    changes: { added: [favBacked, favNoteOnly, bizItem], removed: [], changed: [] },
  });
  wrapper = mount(LibraryDossier, { props: { account: 'a', folderId: 'folder', privacyMode: false } });
  await flushPromises();
  await wrapper.find('[name="history-version"]').setValue('v1');
  await flushPromises();
  await wrapper.findAll('button').find(btn => btn.text() === '此版本全部资料').trigger('click');

  const cards = wrapper.findAll('.dossier-evidence');
  expect(cards).toHaveLength(3);
  expect(cards[0].text()).toContain('微信收藏');
  expect(cards[0].text()).toContain('1:9007199254740993111');
  expect(cards[1].text()).toContain('5:9007199254740993115');
  expect(cards[2].text()).toContain('公众号 / 服务号');
  expect(cards[2].text()).toContain('效率周刊');

  // Only the chat-backed favorite renders "打开原消息", and it emits original_chat (not synthetic favorite: anchor).
  expect(cards[1].findAll('button').some(b => b.text() === '打开原消息')).toBe(false);
  expect(cards[2].findAll('button').some(b => b.text() === '打开原消息')).toBe(false);
  await cards[0].findAll('button').find(b => b.text() === '打开原消息').trigger('click');
  expect(wrapper.emitted('locate')[0][0]).toEqual({ username: 'wxid_peer', anchor: 'message_0:Msg_peer:5' });
});
