import { mount, flushPromises } from "@vue/test-utils";
import { ref } from "vue";
import { beforeEach, afterEach, expect, it, vi } from "vitest";
import LibraryPage from "../pages/library.vue";
import { appDialog } from "~/composables/useAppDialog";
const state = vi.hoisted(() => ({ store: null, privacy: null }));
vi.mock("~/stores/chatAccounts", () => ({
  useChatAccountsStore: () => state.store,
}));
vi.mock("~/stores/applicationAccounts", () => ({ useApplicationAccountsStore: () => state.store }));
vi.mock("pinia", () => ({
  storeToRefs: (store) => store,
}));
vi.mock("~/stores/privacy", () => ({
  usePrivacyStore: () => ({ privacyMode: state.privacy }),
}));
let api, wrapper;
const item = {
  id: "item",
  folder_id: "folder",
  kind: "report",
  title: "报告",
  content: "原始回答",
  notes: "",
  tags: [],
  verified: false,
  updated_at: 1,
  report: {
    answer: "原始回答",
    citations: [{ username: "friend", anchor: "stable", text: "证据" }],
  },
};
beforeEach(() => {
  state.privacy = ref(false);
  state.store = { selectedAccount: ref("a"), accounts:['a','b'], chatAccounts:['a','b'], revisions:ref({}), ensureLoaded: vi.fn(), error: "", setSelectedAccount:vi.fn(value=>{state.store.selectedAccount.value=value}) };
  api = {
    listFolders: vi.fn(async () => [{ id: "folder", name: "资料" }]),
    listItems: vi.fn(async () => [item]),
    updateItem: vi.fn(),
    listSearches: vi.fn(async () => []),
  };
  vi.stubGlobal("useHead", vi.fn());
  vi.stubGlobal("useLibraryApi", () => api);
  vi.stubGlobal("useState", () => ref(null));
  vi.stubGlobal(
    "navigateTo",
    vi.fn(async () => true),
  );
});

it('opens a restored-only account and exposes its saved searches without pretending original chats exist', async () => {
  state.store.accounts=['zip-only']; state.store.selectedAccount.value='zip-only'; state.store.chatAccounts=[];
  api.listSearches.mockResolvedValue([{id:'search',name:'恢复搜索',criteria:{query:'合同',scope:'global'}}]);
  wrapper=mount(LibraryPage); await flushPromises();
  expect(api.listItems).toHaveBeenCalledWith('zip-only'); expect(wrapper.get('select[aria-label="应用资料账号"]').element.value).toBe('zip-only');
  expect(wrapper.text()).toContain('恢复搜索'); expect(wrapper.text()).toContain('合同');
  await wrapper.find('.item').trigger('click');
  await wrapper.findAll('button').find(button=>button.text().startsWith('原文 1')).trigger('click'); await flushPromises();
  expect(navigateTo).not.toHaveBeenCalled(); expect(wrapper.get('[role="alert"]').text()).toContain('导入对应账号的聊天数据');
});

it('refreshes restored data and dossier history without discarding an unfinished local draft', async () => {
  wrapper=mount(LibraryPage,{global:{stubs:{LibraryDossier:{props:['revision'],template:'<div class="dossier-test" :data-revision="revision" />'}}}}); await flushPromises();
  await wrapper.findAll('.folder').find(button=>button.text()==='资料').trigger('click');
  const revision=wrapper.find('.dossier-test').attributes('data-revision');
  state.store.revisions.value={a:1}; await flushPromises();
  expect(wrapper.find('.dossier-test').attributes('data-revision')).not.toBe(revision);
  await wrapper.find('.item').trigger('click'); await wrapper.find('textarea').setValue('未保存的本机备注');
  api.listItems.mockResolvedValue([item,{...item,id:'restored',title:'新增报告'}]);
  state.store.revisions.value={a:2}; await flushPromises();
  expect(wrapper.text()).toContain('新增报告'); expect(wrapper.find('textarea').element.value).toBe('未保存的本机备注');
});
afterEach(() => {
  wrapper?.unmount();
  vi.unstubAllGlobals();
});
it('opens one requested saved item after switching to its restored-only account', async () => {
  const target = ref({ account: 'b', item_id: 'item' });
  vi.stubGlobal('useState', key => key === 'library-navigation-target' ? target : ref(null));
  state.store.chatAccounts = ['a'];
  wrapper = mount(LibraryPage); await flushPromises();
  expect(state.store.selectedAccount.value).toBe('b');
  expect(wrapper.find('.detail form').exists()).toBe(true);
  expect(wrapper.find('textarea').element.value).toBe('');
  expect(target.value).toBeNull();
});
it('reports a removed saved item and consumes its navigation only once', async () => {
  const target = ref({ account: 'a', item_id: 'removed' });
  vi.stubGlobal('useState', key => key === 'library-navigation-target' ? target : ref(null));
  wrapper = mount(LibraryPage); await flushPromises();
  expect(wrapper.get('[role=alert]').text()).toContain('资料不存在');
  expect(target.value).toBeNull(); expect(wrapper.find('.detail form').exists()).toBe(false);
});
it('does not discard an edited saved item when a navigation request is declined', async () => {
  const target = ref(null);
  vi.stubGlobal('useState', key => key === 'library-navigation-target' ? target : ref(null));
  const confirmSpy = vi.spyOn(appDialog, 'confirm').mockResolvedValue(false);
  wrapper = mount(LibraryPage); await flushPromises();
  await wrapper.find('.item').trigger('click'); await wrapper.find('textarea').setValue('未保存的备注');
  target.value = { account: 'b', item_id: 'item' }; await flushPromises();
  expect(state.store.selectedAccount.value).toBe('a');
  expect(wrapper.find('textarea').element.value).toBe('未保存的备注');
  expect(target.value).toBeNull();
  confirmSpy.mockRestore();
});
it('asks once before replacing an edited item with an explicitly selected saved source', async () => {
  const target = ref(null);
  vi.stubGlobal('useState', key => key === 'library-navigation-target' ? target : ref(null));
  const confirmSpy = vi.spyOn(appDialog, 'confirm').mockResolvedValue(true);
  wrapper = mount(LibraryPage); await flushPromises();
  await wrapper.find('.item').trigger('click'); await wrapper.find('textarea').setValue('未保存的备注');
  target.value = { account: 'a', item_id: 'item' }; await flushPromises();
  expect(confirmSpy).toHaveBeenCalledOnce();
  expect(wrapper.find('textarea').element.value).toBe('');
  confirmSpy.mockRestore();
});
it('does not reopen an old requested item after its load failed and the user refreshed later', async () => {
  const target = ref(null);
  vi.stubGlobal('useState', key => key === 'library-navigation-target' ? target : ref(null));
  wrapper = mount(LibraryPage); await flushPromises();
  api.listItems.mockRejectedValueOnce(new Error('资料读取失败'));
  target.value = { account: 'a', item_id: 'item' }; await flushPromises();
  expect(wrapper.get('[role=alert]').text()).toContain('资料读取失败');
  state.store.revisions.value = { a: 1 }; await flushPromises();
  expect(wrapper.find('.detail form').exists()).toBe(false);
});
it('discards a late saved-item response after the current account changes', async () => {
  const target = ref(null);
  vi.stubGlobal('useState', key => key === 'library-navigation-target' ? target : ref(null));
  wrapper = mount(LibraryPage); await flushPromises();
  let resolve;
  api.listItems.mockImplementationOnce(() => new Promise(done => { resolve = done; }));
  target.value = { account: 'a', item_id: 'item' }; await flushPromises();
  state.store.selectedAccount.value = 'b'; await flushPromises();
  resolve([{ ...item, title: '旧账号的资料' }]); await flushPromises();
  expect(wrapper.text()).not.toContain('旧账号的资料');
  expect(wrapper.find('.detail form').exists()).toBe(false);
});
it('rejected evidence navigation clears its current target and reports failure', async () => {
  const navigation = ref(null);
  vi.stubGlobal('useState', () => navigation);
  navigateTo.mockResolvedValue(false);
  wrapper = mount(LibraryPage);
  await flushPromises();
  await wrapper.find('.item').trigger('click');
  await wrapper.findAll('button').find(button => button.text().startsWith('原文 1')).trigger('click');
  await flushPromises();
  expect(navigation.value).toBeNull();
  expect(wrapper.find('[role=alert]').text()).toContain('未能打开聊天原消息');
});
it("page write failure preserves editable content and original evidence", async () => {
  api.updateItem.mockRejectedValue(new Error("磁盘不可写"));
  wrapper = mount(LibraryPage);
  await flushPromises();
  await wrapper.find(".item").trigger("click");
  await wrapper
    .findAll("button")
    .find((button) => button.text() === "编辑正文")
    .trigger("click");
  await wrapper.findAll("textarea")[1].setValue("改写回答");
  await wrapper.find(".detail form").trigger("submit");
  await flushPromises();
  expect(wrapper.text()).toContain("磁盘不可写");
  expect(wrapper.findAll("textarea")[1].element.value).toBe("改写回答");
  expect(wrapper.find(".detail details .agent-answer").text()).toContain(
    "原始回答",
  );
  expect(api.updateItem).toHaveBeenCalledWith(
    "a",
    "item",
    expect.objectContaining({
      content: "改写回答",
      verified: false,
      folder_id: "folder",
    }),
  );
});
it("page account switch clears old selection and ignores stale list result", async () => {
  let resolveOld;
  api.listItems
    .mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveOld = resolve;
        }),
    )
    .mockResolvedValueOnce([{ ...item, id: "new", title: "新账号资料" }]);
  wrapper = mount(LibraryPage);
  state.store.selectedAccount.value = "b";
  await flushPromises();
  resolveOld([item]);
  await flushPromises();
  expect(wrapper.text()).toContain("新账号资料");
  expect(wrapper.find(".detail form").exists()).toBe(false);
  expect(wrapper.find(".item strong").text()).toBe("新账号资料");
});

vi.mock("~/composables/useLibraryApi", () => ({
  useLibraryApi: () => globalThis.useLibraryApi(),
}));
it("pending save disables editing and dirty content blocks stale export", async () => {
  let resolveSave;
  api.updateItem.mockImplementation(
    () =>
      new Promise((resolve) => {
        resolveSave = resolve;
      }),
  );
  wrapper = mount(LibraryPage);
  await flushPromises();
  await wrapper.find(".item").trigger("click");
  await wrapper
    .findAll("button")
    .find((button) => button.text() === "编辑正文")
    .trigger("click");
  await wrapper.findAll("textarea")[1].setValue("编辑后的回答");
  expect(wrapper.text()).toContain("请先保存修改，再导出当前资料");
  const exportButton = wrapper
    .findAll("button")
    .find((button) => button.text() === "导出 Markdown");
  expect(exportButton.attributes("disabled")).toBeDefined();
  await wrapper.find(".detail form").trigger("submit");
  expect(wrapper.find("fieldset").attributes("disabled")).toBeDefined();
  resolveSave({ ...item, content: "编辑后的回答", user_edited: true });
  await flushPromises();
  expect(wrapper.find("fieldset").attributes("disabled")).toBeUndefined();
  expect(wrapper.find(".detail form .agent-answer").text()).toContain(
    "编辑后的回答",
  );
});

it("saved reports render copied citations and readable coverage without internal ids", async () => {
  const source = "1234567890abcdef12345678";
  api.listItems.mockResolvedValue([
    {
      ...item,
      content: `回答 [[${source}]]`,
      report: {
        answer: `原始回答 [[${source}]]`,
        citations: [
          {
            source,
            username: "friend",
            anchor: "stable",
            text: "证据",
            sender: "好友",
          },
        ],
        references: [],
        query_scope: ["friend"],
        time_range: { start: 100, end: 200 },
        coverage_state: "partial",
        read_count: 5,
        timezone_offset: 28800,
        model_metadata: { profile: { model: "test-model" } },
        coverage_warnings: ["部分范围仍未读取"],
      },
    },
  ]);
  wrapper = mount(LibraryPage);
  await flushPromises();
  await wrapper.find(".item").trigger("click");
  expect(wrapper.find(".detail form .agent-answer").text()).not.toContain(
    source,
  );
  expect(wrapper.find(".detail details .agent-answer").text()).not.toContain(
    source,
  );
  expect(wrapper.find(".report-summary").text()).toContain(
    "仅覆盖部分范围 · 已读取 5 条",
  );
  expect(wrapper.find(".report-summary").text()).toContain("test-model");
  expect(wrapper.find(".report-summary").text()).toContain(
    "1970/01/01 08:01 至 1970/01/01 08:03",
  );
  expect(wrapper.text()).toContain("部分范围仍未读取");
  expect(wrapper.findAll("textarea")).toHaveLength(1);
  expect(wrapper.find(".library-layout").classes()).toContain("has-detail");
  await wrapper.find(".detail-back").trigger("click");
  expect(wrapper.find(".library-layout").classes()).not.toContain("has-detail");
});
it("back to list retains dirty report when discard is declined", async () => {
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
  wrapper = mount(LibraryPage);
  await flushPromises();
  await wrapper.find(".item").trigger("click");
  await wrapper
    .findAll("button")
    .find((button) => button.text() === "编辑正文")
    .trigger("click");
  await wrapper.findAll("textarea")[1].setValue("未保存内容");
  await wrapper.find(".detail-back").trigger("click");
  expect(wrapper.find(".library-layout").classes()).toContain("has-detail");
  expect(wrapper.findAll("textarea")[1].element.value).toBe("未保存内容");
  confirm.mockRestore();
});
it('shows a saved attachment and its preservation boundary, with source-independent download errors', async () => {
  api.listItems.mockResolvedValue([{ ...item, kind: 'attachment', report: null, source: { username: 'friend', anchor: 'stable' }, attachment: { name: '备份.png', kind: 'image', size: 42, preservation_note: '可能为缩略图，不保证原图。' } }]);
  api.attachmentUrl = vi.fn(() => '/saved-image');
  api.downloadAttachment = vi.fn().mockRejectedValue(new Error('副本文件读取失败'));
  wrapper = mount(LibraryPage); await flushPromises();
  await wrapper.find('.item').trigger('click');
  expect(wrapper.text()).toContain('附件副本');
  expect(wrapper.text()).toContain('可能为缩略图，不保证原图');
  expect(wrapper.text()).toContain('附件文件请单独下载');
  await wrapper.findAll('button').find(button => button.text() === '预览附件副本').trigger('click');
  expect(wrapper.find('.saved-attachment img').attributes('src')).toBe('/saved-image');
  await wrapper.findAll('button').find(button => button.text() === '下载附件副本').trigger('click'); await flushPromises();
  expect(api.downloadAttachment).toHaveBeenCalledWith('a', 'item');
  expect(wrapper.text()).toContain('副本文件读取失败');
});

it.each([
  ['local_ocr', '本地 OCR 识别文字', 'paddleocr', 2],
  ['document_text', '本地文档提取文字', null, 0],
])('shows saved %s full text and provenance while keeping the body read-only', async (method, label, engine, units) => {
  const record = { ...item, kind: 'extracted_text', title: '扫描件.pdf', content: `全文开头\n${'已识别文字'.repeat(300)}\n全文结尾`, report: null,
    source: { username: 'friend', anchor: 'stable', text: '扫描件.pdf', sender: '好友', create_time: 1, render_type: 'file' },
    extraction: { status: 'complete', complete: true, extraction_method: method, ocr_engine: engine, ocr_units: units,
      file_hash: 'b'.repeat(64), version: 2, cache_token: 'a'.repeat(64), updated: 1 } };
  api.listItems.mockResolvedValue([record]);
  api.updateItem.mockResolvedValue({ ...record, notes: '核对后备注' });
  api.exportItem = vi.fn().mockRejectedValue(new Error('导出文件写入失败'));
  wrapper = mount(LibraryPage); await flushPromises();
  expect(wrapper.find('.item').text()).toContain('识别/提取文字');
  await wrapper.find('.item').trigger('click');
  expect(wrapper.find('.detail h2').text()).toBe('识别/提取文字');
  expect(wrapper.find('.detail pre').text()).toBe(record.content);
  expect(wrapper.find('.extraction-summary').text()).toContain(label);
  expect(wrapper.find('.extraction-summary').text()).toContain('提取流程已完成');
  expect(wrapper.find('.extraction-source').text()).toBe('原消息：扫描件.pdf');
  if (engine) {
    expect(wrapper.find('.extraction-summary').text()).toContain('paddleocr');
    expect(wrapper.find('.extraction-summary').text()).toContain('识别 2 个图片部件');
  } else expect(wrapper.find('.extraction-summary').text()).not.toContain('OCR 引擎');
  expect(wrapper.findAll('textarea')).toHaveLength(1);
  expect(wrapper.findAll('button').some(button => button.text() === '编辑正文')).toBe(false);
  await wrapper.find('textarea').setValue('核对后备注');
  await wrapper.find('.detail form').trigger('submit'); await flushPromises();
  expect(api.updateItem).toHaveBeenCalledWith('a', 'item', { folder_id: 'folder', verified: false, title: '扫描件.pdf', notes: '核对后备注', tags: [] });
  state.privacy.value = true; await flushPromises();
  expect(wrapper.find('.detail pre').classes()).toContain('privacy-blur');
  expect(wrapper.find('.extraction-source').classes()).toContain('privacy-blur');
  for (const [text, format] of [['导出 Markdown', 'markdown'], ['导出 HTML', 'html']]) {
    const button = wrapper.findAll('button').find(button => button.text() === text);
    expect(button.element.closest('.privacy-blur')).toBeNull();
    await button.trigger('click'); await flushPromises();
    expect(api.exportItem).toHaveBeenLastCalledWith('a', 'item', format);
    expect(wrapper.find('[role=alert]').text()).toContain('导出文件写入失败');
  }
  await wrapper.findAll('button').find(button => button.text() === '打开原消息').trigger('click'); await flushPromises();
  expect(globalThis.navigateTo).toHaveBeenCalledWith('/chat');
});
it.each(['item', 'folder'])('removes the deleted %s from the interface while preserving the cleanup failure', async kind => {
  vi.spyOn(appDialog, 'confirm').mockResolvedValue(true);
  const failure = { data: { detail: { code: 'library_cleanup_failed', record_deleted: true, message: '记录已删除，但附件文件清理失败' } } };
  api.deleteItem = vi.fn().mockRejectedValue(failure);
  api.deleteFolder = vi.fn().mockRejectedValue(failure);
  wrapper = mount(LibraryPage); await flushPromises();
  await wrapper.findAll('.folder').find(button => button.text() === '资料').trigger('click');
  await wrapper.find('.item').trigger('click');
  await wrapper.findAll('button').find(button => button.text() === (kind === 'item' ? '删除副本' : '删除资料夹')).trigger('click'); await flushPromises();
  expect(wrapper.find('.item').exists()).toBe(false);
  expect(wrapper.find('.detail form').exists()).toBe(false);
  expect(wrapper.text()).toContain('记录已删除，但附件文件清理失败');
  if (kind === 'folder') expect(wrapper.findAll('.folder')).toHaveLength(1);
});

it.each(['report', 'message', 'image', 'video'])('privacy mode covers saved %s content without obscuring its operations', async kind => {
  const record = { ...item, notes: '私人备注', tags: ['私人标签'], source: { username: 'friend', anchor: 'stable' } };
  if (kind === 'message') Object.assign(record, { kind: 'message', report: null });
  if (['image', 'video'].includes(kind)) Object.assign(record, { kind: 'attachment', report: null,
    attachment: { name: `私人附件.${kind === 'image' ? 'png' : 'mp4'}`, kind, size: 42 } });
  api.listItems.mockResolvedValue([record]);
  api.attachmentUrl = vi.fn(() => '/saved-media');
  wrapper = mount(LibraryPage); await flushPromises();
  await wrapper.find('.item').trigger('click');
  if (['image', 'video'].includes(kind)) await wrapper.findAll('button').find(button => button.text() === '预览附件副本').trigger('click');
  const sensitive = ['.item strong', '.item small:last-child', '.detail input:not([type="checkbox"])', '.detail textarea',
    ...(kind === 'report' ? ['.detail form .agent-answer', '.detail details .agent-answer']
      : ['.detail pre', ...(kind === 'message' ? [] : ['.saved-attachment strong', `.saved-attachment ${kind === 'image' ? 'img' : 'video'}`])])];
  const sensitiveElements = () => {
    const folder = wrapper.findAll('.folder').at(-1).element;
    const citation = kind === 'report' ? wrapper.findAll('button').find(button => button.text().includes('原文 1')).element : null;
    return [...sensitive.map(selector => wrapper.find(selector).element), folder.querySelector('span') || folder,
      ...(citation ? [citation.querySelector('span') || citation] : [])];
  };
  for (const element of sensitiveElements()) expect(element.closest('.privacy-blur')).toBeNull();
  state.privacy.value = true; await flushPromises();
  for (const element of sensitiveElements()) expect(element.closest('.privacy-blur'), element.outerHTML).not.toBeNull();
  for (const control of [wrapper.find('.folder'), wrapper.find('.detail-back'), wrapper.findAll('button').find(button => button.text() === '导出 Markdown')]) {
    expect(control.element.closest('.privacy-blur')).toBeNull();
    expect(control.attributes('disabled')).toBeUndefined();
  }
  state.privacy.value = false; await flushPromises();
  for (const element of sensitiveElements()) expect(element.closest('.privacy-blur')).toBeNull();
});

it('fetches full item detail via api.getItem when list items omit content, guards stale responses on switch/account/lock, and shows explicit errors', async () => {
  const summaryA = {
    id: 'sum-a', folder_id: 'folder', kind: 'report', title: '摘要报告甲',
    notes: '备注甲', tags: ['标签'], verified: false, updated_at: 1,
    content_preview: '摘要预览…', content_length: 5000, content_omitted: true,
    source: null, report: { citations: [] },
  };
  const summaryB = {
    id: 'sum-b', folder_id: 'folder', kind: 'message', title: '摘要消息乙',
    notes: '', tags: [], verified: true, updated_at: 2,
    content_preview: '乙预览', content_length: 1200, content_omitted: true,
    source: { username: 'friend', anchor: 'db:t:2' }, report: null,
  };
  const fullA = {
    ...summaryA, content_omitted: false, content: '完整报告甲正文',
    report: { answer: '完整报告甲正文', citations: [{ username: 'friend', anchor: 'db:t:1', text: '证据甲' }], references: [] },
  };
  const fullB = { ...summaryB, content_omitted: false, content: '完整消息乙正文' };

  let emitAppLock = null;
  window.wechatDesktop = {
    onAppLockChanged: (cb) => { emitAppLock = cb; return () => { emitAppLock = null; }; },
    onBackendChanging: () => () => {},
  };

  try {
    // 1) Switching selection while first detail request is in flight discards late A and renders B.
    let resolveA, resolveB;
    api.listItems.mockResolvedValue([summaryA, summaryB]);
    api.getItem = vi.fn()
      .mockImplementationOnce(() => new Promise((r) => { resolveA = r; }))
      .mockImplementationOnce(() => new Promise((r) => { resolveB = r; }));

    wrapper = mount(LibraryPage);
    await flushPromises();
    const buttons = wrapper.findAll('.item');
    await buttons[0].trigger('click');
    expect(wrapper.text()).toContain('正在加载资料详情');
    await buttons[1].trigger('click');
    resolveB(fullB);
    await flushPromises();
    expect(wrapper.find('.detail pre').text()).toBe('完整消息乙正文');
    // Late A arrives after B was selected — must be ignored!
    resolveA(fullA);
    await flushPromises();
    expect(wrapper.find('.detail pre').text()).toBe('完整消息乙正文');
    expect(wrapper.text()).not.toContain('完整报告甲正文');

    // 2) Locking while detail fetch is in flight discards late detail response.
    let resolveLocked;
    api.getItem.mockImplementationOnce(() => new Promise((r) => { resolveLocked = r; }));
    await buttons[0].trigger('click');
    emitAppLock(true);
    await flushPromises();
    resolveLocked(fullA);
    await flushPromises();
    expect(wrapper.find('.detail form').exists()).toBe(false);
    expect(wrapper.text()).not.toContain('完整报告甲正文');

    // 3) Detail fetch failure displays explicit alert instead of degrading to empty content.
    emitAppLock(false);
    await flushPromises();
    api.getItem.mockRejectedValueOnce(new Error('详情读取失败：磁盘 I/O 错误'));
    await buttons[0].trigger('click');
    await flushPromises();
    expect(wrapper.find('.detail form').exists()).toBe(false);
    expect(wrapper.get('[role="alert"]').text()).toContain('详情读取失败：磁盘 I/O 错误');

    // 4) Switching account while detail fetch is in flight discards late response from old account.
    let resolveOldAcc;
    api.getItem.mockImplementationOnce(() => new Promise((r) => { resolveOldAcc = r; }));
    await buttons[0].trigger('click');
    api.listItems.mockResolvedValueOnce([]);
    state.store.selectedAccount.value = 'b';
    await flushPromises();
    resolveOldAcc(fullA);
    await flushPromises();
    expect(wrapper.find('.detail form').exists()).toBe(false);
    expect(wrapper.text()).not.toContain('完整报告甲正文');
  } finally {
    delete window.wechatDesktop;
  }
});

it('exports Word on web, clearly hides desktop-only PDF without silent fallback, and exports PDF via desktop IPC with lock/privacy/account guards', async () => {
  const docxBlob = new Blob([new Uint8Array([0x50, 0x4b, 0x03, 0x04])], {
    type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  });
  const pdfDoc = {
    title: '报告',
    subtitle: 'AI 报告 · 账号：a · 待人工核验',
    edit_notice: '正文编辑标识：当前正文已由人工编辑',
    warnings: ['部分范围仍有未读取的消息'],
    metadata: [{ label: '查询范围', value: '1 个聊天：好友' }],
    sections: [{ title: '正文内容', body: '内容' }],
    citations: [
      { number: 1, conversation: '好友', sender: '好友', time: '2026-12-10 09:00:00', text: '证据', anchor: 'stable', source_id: '1'.repeat(24), account: 'a' },
    ],
    references: [],
  };
  api.exportItem = vi.fn(async (_account, _id, format) => {
    if (format === 'docx') return docxBlob;
    if (format === 'pdf') return new Blob([JSON.stringify({ filename: '报告.pdf', document: pdfDoc })], { type: 'application/json' });
    return new Blob(['text']);
  });
  const createUrl = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:mock-docx');
  const revokeUrl = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
  const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});

  // 1) Web mode (no window.wechatDesktop): Word button works, PDF button hidden with explicit hint, no silent downgrade
  delete window.wechatDesktop;
  wrapper = mount(LibraryPage);
  await flushPromises();
  await wrapper.find('.item').trigger('click');
  expect(wrapper.findAll('button').some(b => b.text() === '导出 Word')).toBe(true);
  expect(wrapper.findAll('button').some(b => b.text() === '导出 PDF')).toBe(false);
  expect(wrapper.text()).toContain('导出 PDF 仅桌面端支持');

  await wrapper.findAll('button').find(b => b.text() === '导出 Word').trigger('click');
  await flushPromises();
  expect(api.exportItem).toHaveBeenCalledWith('a', 'item', 'docx');
  expect(clickSpy).toHaveBeenCalledTimes(1);

  // Calling exportFile('pdf') directly on web never falls back to HTML or invokes api.exportItem
  api.exportItem.mockClear();
  wrapper.vm.exportFile('pdf');
  await flushPromises();
  expect(api.exportItem).not.toHaveBeenCalled();
  expect(wrapper.get('[role="alert"]').text()).toContain('仅桌面端支持');
  wrapper.unmount();

  // 2) Desktop mode: shows PDF button, invokes exportReportPdf IPC, handles cancel/error/privacy/lock/account switch
  let emitLock = null;
  const exportReportPdf = vi.fn().mockResolvedValue({ ok: true, canceled: false, filename: '报告.pdf', bytes: 1234 });
  window.wechatDesktop = {
    exportReportPdf,
    onAppLockChanged: (cb) => { emitLock = cb; return () => { emitLock = null; }; },
    onBackendChanging: () => () => {},
  };
  try {
    wrapper = mount(LibraryPage);
    await flushPromises();
    await wrapper.find('.item').trigger('click');
    const pdfBtn = wrapper.findAll('button').find(b => b.text() === '导出 PDF');
    expect(pdfBtn).toBeTruthy();
    expect(wrapper.text()).not.toContain('导出 PDF 仅桌面端支持');

    // Happy path PDF export
    await pdfBtn.trigger('click');
    await flushPromises();
    expect(api.exportItem).toHaveBeenCalledWith('a', 'item', 'pdf');
    expect(exportReportPdf).toHaveBeenCalledWith({ account: 'a', filename: '报告.pdf', document: pdfDoc });
    expect(wrapper.find('[role="status"]').text()).toContain('已导出 报告.pdf');

    // Privacy mode blocks PDF export explicitly without calling backend or desktop IPC
    api.exportItem.mockClear();
    exportReportPdf.mockClear();
    state.privacy.value = true;
    await flushPromises();
    await pdfBtn.trigger('click');
    await flushPromises();
    expect(api.exportItem).not.toHaveBeenCalled();
    expect(exportReportPdf).not.toHaveBeenCalled();
    expect(wrapper.get('[role="alert"]').text()).toContain('隐私模式下暂不能导出 PDF');
    state.privacy.value = false;
    await flushPromises();

    // User cancel produces no error alert
    exportReportPdf.mockResolvedValueOnce({ ok: false, canceled: true });
    await pdfBtn.trigger('click');
    await flushPromises();
    expect(wrapper.find('[role="alert"]').exists()).toBe(false);

    // Desktop IPC failure surfaces explicit error
    exportReportPdf.mockRejectedValueOnce(new Error('桌面 PDF 渲染失败'));
    await pdfBtn.trigger('click');
    await flushPromises();
    expect(wrapper.get('[role="alert"]').text()).toContain('桌面 PDF 渲染失败');

    // Dirty state disables Word and PDF buttons
    await wrapper.find('textarea').setValue('未保存备注');
    expect(wrapper.findAll('button').find(b => b.text() === '导出 Word').attributes('disabled')).toBeDefined();
    expect(wrapper.findAll('button').find(b => b.text() === '导出 PDF').attributes('disabled')).toBeDefined();
    await wrapper.find('textarea').setValue('');

    // Locking mid-flight discards late backend payload without calling desktop PDF IPC
    let resolveLatePdf;
    api.exportItem.mockImplementationOnce(() => new Promise(resolve => { resolveLatePdf = resolve; }));
    exportReportPdf.mockClear();
    await pdfBtn.trigger('click');
    emitLock(true);
    await flushPromises();
    resolveLatePdf(new Blob([JSON.stringify({ filename: '报告.pdf', document: pdfDoc })], { type: 'application/json' }));
    await flushPromises();
    expect(exportReportPdf).not.toHaveBeenCalled();
    emitLock(false);
    await flushPromises();

    // Account switch mid-flight discards late backend payload without calling desktop PDF IPC
    let resolveOldAccPdf;
    api.exportItem.mockImplementationOnce(() => new Promise(resolve => { resolveOldAccPdf = resolve; }));
    exportReportPdf.mockClear();
    await pdfBtn.trigger('click');
    api.listItems.mockResolvedValueOnce([]);
    state.store.selectedAccount.value = 'b';
    await flushPromises();
    resolveOldAccPdf(new Blob([JSON.stringify({ filename: '报告.pdf', document: pdfDoc })], { type: 'application/json' }));
    await flushPromises();
    expect(exportReportPdf).not.toHaveBeenCalled();
  } finally {
    delete window.wechatDesktop;
    createUrl.mockRestore();
    revokeUrl.mockRestore();
    clickSpy.mockRestore();
  }
});

it('saved reports render identical citation-bound visual cards in library.vue, jump to original messages without submitting form, and safely degrade XSS/malformed cards', async () => {
  delete window.__libraryGenuiXss;
  const srcA = 'a'.repeat(24);
  const srcB = 'b'.repeat(24);
  const bogusId = 'f'.repeat(24);
  const cardCitations = [
    { source: srcA, username: 'project_group', name: '项目群', sender: '林舟', anchor: 'msg_a', time: 1700000001, text: '项目群报价 12800 元' },
    { source: srcB, username: 'vendor_a', name: '供应商甲', sender: '陈青', anchor: 'msg_b', time: 1700000002, text: '供应商甲确认周五交付' },
  ];
  const validCardsBody = [
    '报告概览如下：',
    '```xwechat-card\n' + JSON.stringify({
      type: 'metrics',
      title: '归档核心指标',
      items: [
        { label: '最终报价', value: '12,800', unit: '元', sources: [`[[source:${srcA}]]`] },
        { label: '交付承诺', value: '周五前', sources: [`[[source:${srcB}]]`] },
      ],
    }) + '\n```',
    '```xwechat-card\n' + JSON.stringify({
      type: 'timeline',
      title: '归档时间轴',
      events: [
        { time: '2026-03-10', title: '确认报价', status: 'confirmed', sources: [`[[source:${srcA}]]`] },
        { time: '2026-03-11', title: '确认交付', status: 'pending', sources: [`[[source:${srcB}]]`] },
      ],
    }) + '\n```',
  ].join('\n\n');
  const xssReportBody = [
    '```xwechat-card\n' + JSON.stringify({
      type: 'metrics',
      title: '<script>window.__libraryGenuiXss=1</script>恶意报告',
      items: [
        { label: '核对项', value: '100', sources: [`[[source:${srcA}]]`, `[[source:${bogusId}]]`] },
      ],
    }) + '\n```',
  ].join('\n');

  const validReportItem = {
    ...item,
    id: 'report-visual',
    title: '可视化归档报告',
    content: validCardsBody,
    report: {
      answer: validCardsBody,
      citations: cardCitations,
      references: [],
    },
  };
  const xssReportItem = {
    ...item,
    id: 'report-xss',
    title: '恶意降级报告',
    content: xssReportBody,
    report: {
      answer: xssReportBody,
      citations: cardCitations,
      references: [],
    },
  };

  let emitLock = null;
  window.wechatDesktop = {
    onAppLockChanged: cb => { emitLock = cb; return () => { emitLock = null; }; },
    onBackendChanging: () => () => {},
  };
  const navState = ref(null);
  vi.stubGlobal('useState', key => (key === 'ai-navigation-target' ? navState : ref(null)));
  api.listItems.mockResolvedValue([validReportItem, xssReportItem]);

  try {
    wrapper = mount(LibraryPage, { attachTo: document.body });
    await flushPromises();

    // 1) Open valid visual-card saved report -> both main view and original answer details render identical visual cards
    await wrapper.findAll('.item')[0].trigger('click');
    await flushPromises();
    const mainCards = wrapper.findAll('.detail form .agent-visual-card');
    const origCards = wrapper.findAll('.detail details .agent-visual-card');
    expect(mainCards).toHaveLength(2);
    expect(origCards).toHaveLength(2);
    expect(mainCards.map(c => c.attributes('data-card-type'))).toEqual(['metrics', 'timeline']);
    expect(origCards.map(c => c.attributes('data-card-type'))).toEqual(['metrics', 'timeline']);

    // Clicking a card citation chip inside <form> does NOT submit updateItem, opens preview, and locates original message
    const timelineChip = wrapper.find(`.detail form .agent-visual-card[data-card-type="timeline"] button.agent-card-ref[data-source="${srcB}"]`);
    expect(timelineChip.attributes('type')).toBe('button');
    timelineChip.element.getBoundingClientRect = () => ({ top: 100, bottom: 124, left: 100, right: 124 });
    await timelineChip.trigger('click');
    await flushPromises();
    expect(api.updateItem).not.toHaveBeenCalled();
    expect(wrapper.find('.agent-citation-preview').text()).toContain('供应商甲确认周五交付');

    // Locking app immediately closes open card preview in library.vue
    emitLock(true);
    await flushPromises();
    expect(wrapper.find('.agent-citation-preview').exists()).toBe(false);
    emitLock(false);
    await flushPromises();

    // Reopen and locate original message -> navigates to /chat with exact bound source
    await timelineChip.trigger('click');
    await flushPromises();
    await wrapper.find('.agent-citation-locate').trigger('click');
    await flushPromises();
    expect(navState.value).toMatchObject({ kind: 'source', account: 'a', source: srcB, username: 'vendor_a', anchor: 'msg_b' });
    expect(globalThis.navigateTo).toHaveBeenCalledWith('/chat');

    // Privacy mode covers visual cards in saved report
    state.privacy.value = true;
    await flushPromises();
    expect(wrapper.find('.detail form .agent-vc-title').element.closest('.privacy-blur')).not.toBeNull();
    state.privacy.value = false;
    await flushPromises();

    // 2) Open XSS / bogus-citation saved report -> 0 scripts executed, cleanly degrades to Markdown with clickable valid citation
    await wrapper.findAll('.item')[1].trigger('click');
    await flushPromises();
    expect(wrapper.findAll('.detail form .agent-visual-card')).toHaveLength(0);
    expect(wrapper.find('.detail form script').exists()).toBe(false);
    expect(window.__libraryGenuiXss).toBeUndefined();
    expect(wrapper.find('.detail form .agent-answer').text()).toContain('[来源待核实]');
    expect(wrapper.find('.detail form .agent-answer').text()).not.toContain(bogusId);
    const fallbackBtn = wrapper.find(`.detail form button.agent-ref[data-source="${srcA}"]`);
    expect(fallbackBtn.exists()).toBe(true);
    fallbackBtn.element.getBoundingClientRect = () => ({ top: 100, bottom: 124, left: 100, right: 124 });
    await fallbackBtn.trigger('click');
    await flushPromises();
    expect(wrapper.find('.agent-citation-preview').text()).toContain('项目群报价 12800 元');

    // 3) Dossier view (LibraryDossier -> LibraryDossierEvidence -> AgentAnswer) inherits agentAnswerGuard for lock teardown
    api.getDossier = vi.fn(async () => ({
      folder_name: '资料',
      item_count: 1,
      token: 'tok-1',
      search_id: null,
      versions: [],
      previous_folder_name: null,
      changes: { added: [validReportItem], removed: [], changed: [] },
    }));
    await wrapper.findAll('.folder').find(b => b.text() === '资料').trigger('click');
    await flushPromises();
    const dossierChip = wrapper.find(`.dossier-panel .agent-visual-card button.agent-card-ref[data-source="${srcA}"]`);
    expect(dossierChip.exists()).toBe(true);
    dossierChip.element.getBoundingClientRect = () => ({ top: 100, bottom: 124, left: 100, right: 124 });
    await dossierChip.trigger('click');
    await flushPromises();
    expect(wrapper.find('.dossier-panel .agent-citation-preview').exists()).toBe(true);
    emitLock(true);
    await flushPromises();
    expect(wrapper.find('.dossier-panel .agent-citation-preview').exists()).toBe(false);
    emitLock(false);
    await flushPromises();
  } finally {
    delete window.wechatDesktop;
  }
});
