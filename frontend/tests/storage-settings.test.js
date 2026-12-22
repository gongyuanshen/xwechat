import { mount, flushPromises } from '@vue/test-utils';
import { reactive, ref } from 'vue';
import { beforeEach, afterEach, it, expect, vi } from 'vitest';
import StorageSettings from '../components/StorageSettings.vue';

const state = vi.hoisted(() => ({ accounts: null, privacy: null }));
vi.mock('~/stores/chatAccounts', () => ({ useChatAccountsStore: () => state.accounts }));
vi.mock('~/stores/privacy', () => ({ usePrivacyStore: () => ({ privacyMode: state.privacy }) }));
vi.mock('pinia', () => ({ storeToRefs: store => store }));
let wrapper, request;
const summary = (account = 'account-a', bytes = 1024) => ({ account, total_bytes: 8192,
  categories: [{ id: 'databases', label: '数据库', bytes: 7168, files: 2, description: '聊天原文', locations: [{ path: `D:\\资料\\databases\\${account}`, kind: 'directory' }] }, { id: 'indexes', label: '搜索索引', bytes, files: 1, description: '可重建', locations: bytes ? [{ path: `D:\\资料\\databases\\${account}`, kind: 'directory' }] : [] }],
  cleanup: { category: 'search_index', available: bytes > 0, bytes, files: 1, reason: bytes ? '' : '没有可清理的搜索索引。' },
  snapshot_history: [],
  snapshot_retention: { keep: 3, pending: 0 },
  sync: { enabled: false, running: false, user_paused: false, refresh_available: false, unavailable_reason: '未绑定本机微信数据', phase: 'disabled' },
  shared: { bytes: 4096, description: '共享 AI 数据', locations: [{ path: 'D:\\资料\\ai', kind: 'directory' }] }, scope_note: '仅统计本应用管理的文件。' });
const button = text => wrapper.findAll('button').find(item => item.text() === text);
const open = async (active = true) => { wrapper = mount(StorageSettings, { props: { active } }); await flushPromises(); };
beforeEach(() => {
  state.accounts = reactive({ accounts: ['account-a', 'account-b'], selectedAccount: 'account-a', error: '' });
  state.privacy = ref(false);
  request = vi.fn(async () => summary());
  vi.stubGlobal('useApiBase', () => '/api'); vi.stubGlobal('$fetch', request);
});
afterEach(() => {
  wrapper?.unmount();
  delete window.wechatDesktop;
  vi.unstubAllGlobals();
});

it('scans only when the storage section is opened and keeps shared data separate', async () => {
  await open(false); expect(request).not.toHaveBeenCalled();
  await wrapper.setProps({ active: true }); await flushPromises();
  expect(request).toHaveBeenCalledWith('/api/storage', expect.objectContaining({ query: { account: 'account-a' }, retry: 0 }));
  expect(wrapper.text()).toContain('共享 AI 数据'); expect(wrapper.text()).toContain('8.00 KB');
});
it('ignores an old account response and aborts its scan', async () => {
  let finish;
  request.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  await open(); const signal = request.mock.calls[0][1].signal;
  request.mockResolvedValue(summary('account-b'));
  await wrapper.find('select').setValue('account-b'); await flushPromises();
  finish({ ...summary(), scope_note: '旧账号内容' }); await flushPromises();
  expect(signal.aborted).toBe(true); expect(wrapper.text()).not.toContain('旧账号内容');
});
it('separates current and non-current snapshot sizes without offering deletion per row', async () => {
  const data = summary();
  data.snapshot_history = [
    { id: 'generation-current', active: true, untracked: false, bytes: 2048, files: 2, observed_at: '2026-12-11T08:30:00+00:00' },
    { id: 'generation-other', active: false, untracked: true, bytes: 1536, files: 1, observed_at: null },
  ];
  request.mockResolvedValue(data);
  await open();
  const history = wrapper.get('.storage-history');
  expect(history.get('summary').text()).toBe('查看快照代次（2）');
  const rows = history.findAll('li');
  expect(rows[0].text()).toContain('当前快照');
  expect(rows[0].text()).toContain('2.00 KB');
  expect(rows[0].get('time').attributes('datetime')).toBe('2026-12-11T08:30:00+00:00');
  expect(rows[1].text()).toContain('非当前快照');
  expect(rows[1].text()).toContain('无发布记录');
  expect(rows[0].text()).not.toContain('无发布记录');
  expect(wrapper.get('.storage-retention').text()).toContain('1 代没有发布记录');
  expect(rows[1].text()).toContain('1.50 KB');
  expect(rows[1].find('time').exists()).toBe(false);
  expect(history.findAll('button')).toHaveLength(0);
  expect(request).toHaveBeenCalledTimes(1);
});
it('confirms historical cleanup without pausing sync and displays deferred generations', async () => {
  const data = summary();
  data.snapshot_retention.pending = 1;
  data.sync = { ...data.sync, enabled: true, refresh_available: true, running: true };
  request.mockResolvedValueOnce(data);
  await open();
  expect(wrapper.text()).toContain('还有 1 代文件待清理');
  await button('立即清理历史快照…').trigger('click');
  expect(request).toHaveBeenCalledTimes(1);
  expect(wrapper.text()).toContain('删除后无法恢复');
  request.mockResolvedValueOnce({ removed_generations: [], deferred_generations: ['generation-queued'] });
  await button('确认清理历史快照').trigger('click'); await flushPromises();
  expect(request.mock.calls[1]).toEqual(['/api/storage/cleanup', expect.objectContaining({
    method: 'POST', body: { category: 'snapshot_history' }, query: { account: 'account-a' }, retry: 0,
  })]);
  expect(wrapper.text()).toContain('1 代仍在占用，留待下次清理');
  expect(wrapper.text()).not.toContain('已删除 0 代');
  expect(request).toHaveBeenCalledTimes(3);
});
it('requires explicit confirmation and refreshes after one successful cleanup request', async () => {
  await open(); await button('清理搜索索引…').trigger('click');
  expect(request).toHaveBeenCalledTimes(1); expect(wrapper.text()).toContain('下次搜索需要重新建立索引');
  request.mockResolvedValueOnce({ removed_bytes: 1024, removed_files: 1 }).mockResolvedValueOnce(summary('account-a', 0));
  await button('确认清理').trigger('click'); await flushPromises();
  expect(request.mock.calls[1]).toEqual(['/api/storage/cleanup', expect.objectContaining({ method: 'POST', body: { category: 'search_index' }, query: { account: 'account-a' }, retry: 0 })]);
  expect(wrapper.text()).toContain('已清理 1 个索引文件');
  expect(request).toHaveBeenCalledTimes(3);
});
it('reports partial failure without success and does not retry the deletion', async () => {
  await open(); await button('清理搜索索引…').trigger('click');
  request.mockRejectedValueOnce({ data: { detail: { message: '文件被占用', removed_bytes: 512, removed_files: 1 } } });
  await button('确认清理').trigger('click'); await flushPromises();
  expect(wrapper.text()).toContain('文件被占用'); expect(wrapper.text()).toContain('本次已删除 1 个文件');
  expect(wrapper.text()).not.toContain('已清理'); expect(request).toHaveBeenCalledTimes(2);
  expect(button('清理搜索索引…')).toBeUndefined();
});
it('shows a busy reason and disables cleanup', async () => {
  const data = summary(); data.cleanup.available = false; data.cleanup.reason = '账号有任务正在运行，请结束后刷新。';
  request.mockResolvedValue(data); await open();
  expect(wrapper.text()).toContain('账号有任务正在运行'); expect(button('清理搜索索引…').attributes('disabled')).toBeDefined();
});
it('preserves confirmed cleanup outcome if the subsequent statistics request fails', async () => {
  await open(); await button('清理搜索索引…').trigger('click');
  request.mockResolvedValueOnce({ removed_bytes: 1024, removed_files: 1 }).mockRejectedValueOnce(new Error('统计读取失败'));
  await button('确认清理').trigger('click'); await flushPromises();
  expect(wrapper.text()).toContain('已清理 1 个索引文件'); expect(wrapper.text()).toContain('统计读取失败');
});
it('does not treat a dropped response as successful or automatically repeat cleanup', async () => {
  await open(); await button('清理搜索索引…').trigger('click');
  request.mockRejectedValueOnce(new Error('连接已断开'));
  await button('确认清理').trigger('click'); await flushPromises();
  expect(wrapper.text()).toContain('清理结果未确认'); expect(wrapper.text()).toContain('刷新占用核对');
  expect(request).toHaveBeenCalledTimes(2); expect(wrapper.text()).not.toContain('已清理');
});
it('does not scan when there is no account and starts once accounts finish loading', async () => {
  state.accounts.accounts = []; state.accounts.selectedAccount = null;
  await open(); expect(request).not.toHaveBeenCalled();
  state.accounts.accounts = ['account-b']; request.mockResolvedValue(summary('account-b'));
  await flushPromises();
  expect(request).toHaveBeenCalledWith('/api/storage', expect.objectContaining({ query: { account: 'account-b' } }));
});
it('pauses synchronization only on request and offers explicit resume after cleanup', async () => {
  const running = summary(); running.sync = { enabled: true, running: false, user_paused: false, refresh_available: true, phase: 'waiting' };
  running.cleanup.available = false;
  request.mockResolvedValueOnce(running); await open();
  expect(request).toHaveBeenCalledTimes(1);
  const paused = summary(); paused.sync = { ...running.sync, enabled: false, user_paused: true, phase: 'stopped' };
  request.mockResolvedValueOnce({ account: 'account-a', user_paused: true }).mockResolvedValueOnce(paused);
  await button('暂停自动同步').trigger('click'); await flushPromises();
  expect(request.mock.calls[1]).toEqual(['/api/decrypt/snapshot-refresh/stop', expect.objectContaining({ method: 'POST', body: { account: 'account-a', user_paused: true }, retry: 0 })]);
  expect(button('恢复自动同步')).toBeDefined();
  request.mockResolvedValueOnce({ account: 'account-a', user_paused: false }).mockResolvedValueOnce(running);
  await button('恢复自动同步').trigger('click'); await flushPromises();
  expect(request.mock.calls[3]).toEqual(['/api/decrypt/snapshot-refresh/start', expect.objectContaining({ method: 'POST', body: { account: 'account-a', resume: true, interval_seconds: 30 }, retry: 0 })]);
  expect(request.mock.calls.filter(([url]) => url.endsWith('/cleanup'))).toHaveLength(0);
});
it('does not automatically repeat an unconfirmed pause command', async () => {
  const running = summary(); running.sync = { enabled: true, running: true, user_paused: false, refresh_available: true, phase: 'building' };
  request.mockResolvedValueOnce(running); await open(); request.mockRejectedValueOnce(new Error('连接中断'));
  await button('暂停自动同步').trigger('click'); await flushPromises();
  expect(wrapper.text()).toContain('操作结果未确认'); expect(request).toHaveBeenCalledTimes(2);
});

it('shows main folder locations for each category and shared data without a second request', async () => {
  const data = summary();
  data.categories.push({ id: 'media', label: '媒体与附件', bytes: 1024, files: 2, locations: [{ path: 'D:\\资料\\databases\\account-a\\resource', kind: 'directory' }] });
  request.mockResolvedValue(data); await open();
  expect(wrapper.findAll('summary').map(item => item.text())).toEqual(['查看存放位置', '查看存放位置', '查看存放位置', '查看存放位置']);
  expect(wrapper.findAll('code').map(item => item.text())).toEqual([
    'D:\\资料\\databases\\account-a',
    'D:\\资料\\databases\\account-a',
    'D:\\资料\\databases\\account-a\\resource',
    'D:\\资料\\ai',
  ]);
  expect(wrapper.findAll('details').every(item => !item.element.open)).toBe(true);
  expect(wrapper.text()).toContain('文件夹'); expect(request).toHaveBeenCalledTimes(1);
});

it('shows an empty location state instead of inventing a directory', async () => {
  const data = summary('account-a', 0); data.shared.locations = [];
  request.mockResolvedValue(data); await open();
  expect(wrapper.text()).toContain('尚无本分类文件');
  expect(wrapper.text()).toContain('尚无共享数据文件');
  expect(wrapper.findAll('code')).toHaveLength(1);
});

it('copies the exact address and confirms only after the clipboard succeeds', async () => {
  let finish;
  const writeText = vi.fn(() => new Promise(resolve => { finish = resolve; }));
  vi.stubGlobal('navigator', { clipboard: { writeText } });
  await open(); await button('复制地址').trigger('click');
  expect(writeText).toHaveBeenCalledWith('D:\\资料\\databases\\account-a');
  expect(button('已复制')).toBeUndefined();
  finish(); await flushPromises();
  expect(button('已复制')).toBeDefined();
});

it('reports clipboard failure without a copied state or automatic retry', async () => {
  const writeText = vi.fn().mockRejectedValue(new Error('剪贴板被拒绝'));
  vi.stubGlobal('navigator', { clipboard: { writeText } });
  await open(); await button('复制地址').trigger('click'); await flushPromises();
  expect(wrapper.text()).toContain('无法复制地址：剪贴板被拒绝');
  expect(button('已复制')).toBeUndefined(); expect(writeText).toHaveBeenCalledTimes(1);
});

it('discards a late clipboard result when the account changes', async () => {
  let finish;
  vi.stubGlobal('navigator', { clipboard: { writeText: vi.fn(() => new Promise(resolve => { finish = resolve; })) } });
  await open(); await button('复制地址').trigger('click');
  request.mockResolvedValue(summary('account-b'));
  await wrapper.find('select').setValue('account-b'); await flushPromises();
  finish(); await flushPromises();
  expect(wrapper.findAll('code').map(item => item.text()).join('\n')).not.toContain('account-a');
  expect(button('已复制')).toBeUndefined();
});

it('keeps personal paths blurred in privacy mode', async () => {
  state.privacy.value = true;
  await open();
  expect(wrapper.findAll('.storage-location-address').every(item => item.classes().includes('privacy-blur'))).toBe(true);
});

const globalSummary = (account = 'account-a') => ({
  ...summary(account),
  caches_total_bytes: 12288,
  caches: [
    {
      id: 'ocr_cache',
      label: 'OCR 与文档抽取缓存',
      description: 'ai.sqlite3 内本账号的 local_media_text 文本抽取/OCR 缓存及其全文索引估算体积。',
      bytes: 4096,
      files: 1,
      records: 6,
      database_bytes: 65536,
      estimated: true,
      cleanable: true,
      available: true,
      reason: '',
      locations: [{ path: 'D:\\资料\\ai\\ai.sqlite3', kind: 'file' }],
      action_label: '清理 OCR/文档缓存',
      safety_note: '可自动重建，仅清理本账号的 OCR/文档正文缓存及对应搜索索引，不影响聊天、资料夹、事项、记忆与配置。',
    },
    {
      id: 'voice_transcript_cache',
      label: '本地语音转写缓存',
      description: '本账号语音转写缓存，不含已下载 ASR 模型。',
      bytes: 2048,
      files: 1,
      records: 3,
      estimated: false,
      cleanable: true,
      available: true,
      reason: '',
      locations: [{ path: `D:\\资料\\databases\\${account}\\_cache`, kind: 'directory' }],
      action_label: '清理语音转写缓存',
      safety_note: '可自动重建，不影响聊天、资料夹、事项与配置。',
    },
    {
      id: 'wrapped_cache',
      label: '年报渲染缓存',
      description: '年报渲染缓存，保留 private-chats.json。',
      bytes: 3072,
      files: 2,
      records: 0,
      estimated: false,
      cleanable: true,
      available: true,
      reason: '',
      locations: [{ path: `D:\\资料\\databases\\${account}\\_wrapped\\cache`, kind: 'directory' }],
      action_label: '清理年报渲染缓存',
      safety_note: '可自动重建，保留私聊排除设置，不影响聊天、资料夹、事项与配置。',
    },
    {
      id: 'export_temp_cache',
      label: '导出临时缓存',
      description: '仅导出中断残留的临时缓存，不含成品。',
      bytes: 3072,
      files: 2,
      records: 0,
      estimated: false,
      cleanable: true,
      available: true,
      reason: '',
      locations: [{ path: `D:\\资料\\exports\\${account}`, kind: 'directory' }],
      action_label: '清理导出临时缓存',
      safety_note: '可自动重建，绝不删除已导出成品、资料夹、事项与配置。',
    },
  ],
  models: [
    {
      id: 'asr_models',
      label: 'ASR 语音识别模型（共享·保留）',
      description: '已下载的 ASR 模型目录，不随缓存清理删除。',
      bytes: 29 * 1024 * 1024,
      files: 4,
      installed_models: ['zipformer-small-ctc-int8'],
      cleanable: false,
      locations: [{ path: 'D:\\资料\\voice_models', kind: 'directory' }],
    },
  ],
});

it('shows desktop-only notice in web mode without faking 0 B for Chromium cache', async () => {
  request.mockResolvedValue(globalSummary());
  await open();
  const desktopCard = wrapper.get('[data-cache-id="desktop_browser_cache"]');
  expect(desktopCard.text()).toContain('仅桌面端可用');
  expect(desktopCard.text()).not.toContain('清理桌面界面缓存…');
  expect(desktopCard.find('.storage-cache-size').exists()).toBe(false);
});

it('displays backend caches, protected ASR models, and desktop Chromium cache separately', async () => {
  const getDesktopCacheStats = vi.fn().mockResolvedValue({
    supported: true,
    category: 'desktop_browser_cache',
    bytes: 5 * 1024 * 1024,
    locations: [{ path: 'C:\\Users\\demo\\AppData\\Roaming\\xwechat\\Cache', kind: 'directory' }],
    measuredAt: '2026-12-16T05:30:00.000Z',
  });
  window.wechatDesktop = {
    getDesktopCacheStats,
    clearDesktopCache: vi.fn(),
    cancelDesktopCacheCleanup: vi.fn(),
  };
  request.mockResolvedValue(globalSummary());
  await open();

  expect(getDesktopCacheStats).toHaveBeenCalledTimes(1);
  expect(wrapper.get('[data-cache-id="ocr_cache"]').text()).toContain('约 4.00 KB');
  expect(wrapper.get('[data-cache-id="ocr_cache"]').text()).toContain('6 条记录');
  expect(wrapper.get('[data-cache-id="voice_transcript_cache"]').text()).toContain('2.00 KB');
  expect(wrapper.get('[data-cache-id="wrapped_cache"]').text()).toContain('3.00 KB');
  expect(wrapper.get('[data-cache-id="export_temp_cache"]').text()).toContain('3.00 KB');
  expect(wrapper.get('[data-cache-id="desktop_browser_cache"]').text()).toContain('5.00 MB');

  const modelCard = wrapper.get('[data-model-id="asr_models"]');
  expect(modelCard.text()).toContain('29.00 MB');
  expect(modelCard.text()).toContain('zipformer-small-ctc-int8');
  expect(modelCard.findAll('button').filter(b => b.text().includes('清理'))).toHaveLength(0);
});

it('confirms safety note before cleaning OCR cache and refreshes statistics afterward', async () => {
  request.mockResolvedValueOnce(globalSummary());
  await open();

  await button('清理 OCR/文档缓存…').trigger('click');
  expect(request).toHaveBeenCalledTimes(1);
  const card = wrapper.get('[data-cache-id="ocr_cache"]');
  expect(card.text()).toContain('预计可释放约 4.00 KB');
  expect(card.text()).toContain('可自动重建');
  expect(card.text()).toContain('不影响聊天、资料夹、事项、记忆与配置');

  const clearedSummary = globalSummary();
  clearedSummary.caches[0].bytes = 0;
  clearedSummary.caches[0].records = 0;
  clearedSummary.caches[0].available = false;
  request
    .mockResolvedValueOnce({
      status: 'success',
      cancelled: false,
      removed_records: 6,
      before_bytes: 65536,
      after_bytes: 16384,
      freed_bytes: 49152,
    })
    .mockResolvedValueOnce(clearedSummary);

  await button('确认清理 OCR/文档缓存').trigger('click');
  await flushPromises();

  expect(request.mock.calls[1][0]).toBe('/api/storage/cleanup');
  expect(request.mock.calls[1][1]).toEqual(expect.objectContaining({
    method: 'POST',
    query: { account: 'account-a' },
    body: expect.objectContaining({ category: 'ocr_cache', operation_id: expect.any(String) }),
    retry: 0,
  }));
  expect(wrapper.text()).toContain('已清理 6 条 OCR/文档缓存');
  expect(wrapper.text()).toContain('实际回收 48.00 KB');
  expect(request).toHaveBeenCalledTimes(3);
  expect(button('清理 OCR/文档缓存…').attributes('disabled')).toBeDefined();
});

it('supports cancelling an in-flight backend cache cleanup and refreshes stats', async () => {
  let finishCleanup;
  request.mockResolvedValueOnce(globalSummary());
  await open();

  await button('清理年报渲染缓存…').trigger('click');
  request.mockImplementationOnce(() => new Promise(resolve => { finishCleanup = resolve; }));
  await button('确认清理年报渲染缓存').trigger('click');
  await flushPromises();

  const opId = request.mock.calls[1][1].body.operation_id;
  expect(opId).toBeTruthy();

  request.mockResolvedValueOnce({ status: 'success', cancelled: true, operation_id: opId });
  await button('取消清理').trigger('click');
  await flushPromises();

  expect(request.mock.calls[2]).toEqual(['/api/storage/cleanup/cancel', expect.objectContaining({
    method: 'POST',
    query: { account: 'account-a' },
    body: { operation_id: opId },
    retry: 0,
  })]);

  request.mockResolvedValueOnce(globalSummary());
  finishCleanup({ status: 'cancelled', cancelled: true, removed_files: 1, removed_bytes: 1024 });
  await flushPromises();

  expect(wrapper.text()).toContain('已取消清理年报渲染缓存');
  expect(wrapper.text()).toContain('取消前已移除 1 个文件');
  expect(request).toHaveBeenCalledTimes(4);
});

it('cleans and cancels desktop Chromium cache via desktop IPC and reports stats errors truthfully', async () => {
  let finishDesktopClean;
  const getDesktopCacheStats = vi.fn()
    .mockResolvedValueOnce({
      supported: true,
      category: 'desktop_browser_cache',
      bytes: 2 * 1024 * 1024,
      locations: [{ path: 'C:\\Users\\demo\\Cache', kind: 'directory' }],
      measuredAt: '2026-12-16T05:30:00.000Z',
    })
    .mockResolvedValueOnce({
      supported: true,
      category: 'desktop_browser_cache',
      bytes: 2 * 1024 * 1024,
      locations: [{ path: 'C:\\Users\\demo\\Cache', kind: 'directory' }],
      measuredAt: '2026-12-16T05:31:00.000Z',
    })
    .mockResolvedValueOnce({
      supported: true,
      category: 'desktop_browser_cache',
      bytes: 0,
      locations: [{ path: 'C:\\Users\\demo\\Cache', kind: 'directory' }],
      measuredAt: '2026-12-16T05:32:00.000Z',
    });
  const clearDesktopCache = vi.fn()
    .mockImplementationOnce(() => new Promise(resolve => { finishDesktopClean = resolve; }))
    .mockResolvedValueOnce({
      status: 'success',
      category: 'desktop_browser_cache',
      beforeBytes: 2 * 1024 * 1024,
      afterBytes: 0,
      freedBytes: 2 * 1024 * 1024,
      cancelled: false,
      note: '已清理桌面界面缓存。',
    });
  const cancelDesktopCacheCleanup = vi.fn().mockResolvedValue({ cancelled: true });

  window.wechatDesktop = { getDesktopCacheStats, clearDesktopCache, cancelDesktopCacheCleanup };
  request.mockResolvedValue(globalSummary());
  await open();

  // First test cancellation during desktop cache cleanup.
  await button('清理桌面界面缓存…').trigger('click');
  await button('确认清理桌面界面缓存').trigger('click');
  await flushPromises();
  const reqId = clearDesktopCache.mock.calls[0][0].requestId;
  expect(reqId).toBeTruthy();

  await button('取消清理').trigger('click');
  await flushPromises();
  expect(cancelDesktopCacheCleanup).toHaveBeenCalledWith({ requestId: reqId });

  finishDesktopClean({
    status: 'cancelled',
    category: 'desktop_browser_cache',
    beforeBytes: 2 * 1024 * 1024,
    afterBytes: 2 * 1024 * 1024,
    freedBytes: 0,
    cancelled: true,
    note: '已取消清理桌面界面缓存。',
  });
  await flushPromises();
  expect(wrapper.text()).toContain('已取消清理桌面界面缓存');

  // Next test full desktop cache cleanup and refreshed 0 B state.
  await button('清理桌面界面缓存…').trigger('click');
  await button('确认清理桌面界面缓存').trigger('click');
  await flushPromises();
  expect(wrapper.text()).toContain('已清理桌面界面缓存，释放 2.00 MB');
  expect(getDesktopCacheStats).toHaveBeenCalledTimes(3);
  expect(button('清理桌面界面缓存…').attributes('disabled')).toBeDefined();

  // Verify desktop stats error surfaces alert instead of faking 0 B.
  getDesktopCacheStats.mockRejectedValueOnce(new Error('应用已锁定'));
  await button('刷新占用').trigger('click');
  await flushPromises();
  const desktopCard = wrapper.get('[data-cache-id="desktop_browser_cache"]');
  expect(desktopCard.text()).toContain('桌面界面缓存统计失败：应用已锁定');
  expect(desktopCard.text()).toContain('统计失败');
  expect(button('清理桌面界面缓存…').attributes('disabled')).toBeDefined();
});

it('surfaces exact locked-file failure paths without claiming success or retrying', async () => {
  request.mockResolvedValueOnce(globalSummary());
  await open();
  await button('清理导出临时缓存…').trigger('click');
  request
    .mockRejectedValueOnce({
      data: {
        detail: {
          code: 'storage_cleanup_failed',
          message: '清理导出临时缓存失败（locked.part）：文件正被占用',
          removed_files: 1,
          removed_bytes: 1024,
          failures: [{ path: 'D:\\资料\\exports\\account-a\\locked.part', reason: '文件正被占用' }],
        },
      },
    })
    .mockResolvedValueOnce(globalSummary());

  await button('确认清理导出临时缓存').trigger('click');
  await flushPromises();

  expect(wrapper.text()).toContain('清理导出临时缓存失败（locked.part）：文件正被占用');
  expect(wrapper.text()).toContain('D:\\资料\\exports\\account-a\\locked.part');
  expect(wrapper.text()).toContain('本次已删除 1 个文件');
  expect(wrapper.text()).not.toContain('已清理导出临时缓存');
  // 1 initial scan + 1 cleanup attempt + 1 refresh after partial failure (no cleanup retry).
  expect(request.mock.calls.filter(([url]) => url.endsWith('/cleanup'))).toHaveLength(1);
});

it('aborts in-flight scan/cleanup and clears displayed stats when desktop locks', async () => {
  let notifyLock = null;
  const onAppLockChanged = vi.fn(cb => {
    notifyLock = cb;
    cb(false);
    return vi.fn();
  });
  const cancelDesktopCacheCleanup = vi.fn().mockResolvedValue({ cancelled: true });
  window.wechatDesktop = {
    getDesktopCacheStats: vi.fn().mockResolvedValue({
      supported: true,
      category: 'desktop_browser_cache',
      bytes: 1024 * 1024,
      locations: [{ path: 'C:\\Users\\demo\\Cache', kind: 'directory' }],
      measuredAt: '2026-12-16T05:30:00.000Z',
    }),
    clearDesktopCache: vi.fn(() => new Promise(() => {})),
    cancelDesktopCacheCleanup,
    onAppLockChanged,
  };
  request.mockResolvedValue(globalSummary());
  await open();

  await button('清理桌面界面缓存…').trigger('click');
  await button('确认清理桌面界面缓存').trigger('click');
  await flushPromises();
  expect(wrapper.find('.storage-total').exists()).toBe(true);

  notifyLock(true);
  await flushPromises();

  expect(cancelDesktopCacheCleanup).toHaveBeenCalledTimes(1);
  expect(wrapper.find('.storage-total').exists()).toBe(false);
});

it('only offers untracked snapshot cleanup when untracked or pending discard generations exist, confirms, and reports deferred', async () => {
  // Without untracked snapshots, the dedicated cleanup button is hidden.
  const cleanData = summary();
  cleanData.snapshot_history = [
    { id: 'generation-current', active: true, untracked: false, bytes: 2048, files: 2, observed_at: '2026-12-11T08:30:00+00:00' },
  ];
  cleanData.snapshot_retention = { keep: 3, pending: 0, untracked_count: 0, untracked_bytes: 0, untracked_pending: 0 };
  request.mockResolvedValueOnce(cleanData);
  await open();
  expect(button('清理无发布记录的旧快照…')).toBeUndefined();
  wrapper.unmount();

  // With untracked snapshots, requires explicit confirmation and reports removed + deferred truthfully.
  const data = summary();
  data.snapshot_history = [
    { id: 'generation-current', active: true, untracked: false, bytes: 2048, files: 2, observed_at: '2026-12-11T08:30:00+00:00' },
    { id: 'generation-u1', active: false, untracked: true, bytes: 4096, files: 3, observed_at: null },
    { id: 'generation-u2', active: false, untracked: true, bytes: 4096, files: 3, observed_at: null },
  ];
  data.snapshot_retention = { keep: 3, pending: 0, untracked_count: 2, untracked_bytes: 8192, untracked_pending: 0 };
  request.mockResolvedValueOnce(data);
  await open();

  expect(wrapper.get('.storage-retention').text()).toContain('另有 2 代没有发布记录');
  expect(wrapper.get('.storage-retention').text()).toContain('8.00 KB');
  await button('清理无发布记录的旧快照…').trigger('click');
  expect(request).toHaveBeenCalledTimes(2);
  expect(wrapper.text()).toContain('跳过当前快照、已发布保留快照以及正在读取或构建中的任务');

  const refreshed = summary();
  refreshed.snapshot_history = [data.snapshot_history[0], data.snapshot_history[2]];
  refreshed.snapshot_retention = { keep: 3, pending: 0, untracked_count: 1, untracked_bytes: 4096, untracked_pending: 0 };
  request
    .mockResolvedValueOnce({
      status: 'success',
      cancelled: false,
      removed_generations: ['generation-u1'],
      deferred_generations: ['generation-u2'],
      removed_files: 3,
      removed_bytes: 4096,
    })
    .mockResolvedValueOnce(refreshed);

  await button('确认清理无发布记录的旧快照').trigger('click');
  await flushPromises();

  expect(request.mock.calls[2][0]).toBe('/api/storage/cleanup');
  expect(request.mock.calls[2][1]).toEqual(expect.objectContaining({
    method: 'POST',
    query: { account: 'account-a' },
    body: expect.objectContaining({ category: 'untracked_snapshots', operation_id: expect.any(String) }),
    retry: 0,
  }));
  expect(wrapper.text()).toContain('已清理 1 代无发布记录的旧快照');
  expect(wrapper.text()).toContain('1 代仍在读取或被占用，已保留');
  expect(request).toHaveBeenCalledTimes(4);
});

it('supports cancelling untracked snapshot cleanup, retrying pending discards, and reporting partial failures without retry', async () => {
  let finishCleanup;
  const pendingData = summary();
  pendingData.snapshot_history = [
    { id: 'generation-current', active: true, untracked: false, bytes: 2048, files: 2, observed_at: null },
  ];
  pendingData.snapshot_retention = { keep: 3, pending: 0, untracked_count: 0, untracked_bytes: 3072, untracked_pending: 1 };
  request.mockResolvedValueOnce(pendingData);
  await open();

  expect(wrapper.text()).toContain('还有 1 代无发布记录旧快照待完成清理');
  await button('清理无发布记录的旧快照…').trigger('click');
  request.mockImplementationOnce(() => new Promise(resolve => { finishCleanup = resolve; }));
  await button('确认清理无发布记录的旧快照').trigger('click');
  await flushPromises();

  const opId = request.mock.calls[1][1].body.operation_id;
  request.mockResolvedValueOnce({ status: 'success', cancelled: true, operation_id: opId });
  await button('取消清理').trigger('click');
  await flushPromises();

  expect(request.mock.calls[2]).toEqual(['/api/storage/cleanup/cancel', expect.objectContaining({
    method: 'POST',
    query: { account: 'account-a' },
    body: { operation_id: opId },
    retry: 0,
  })]);

  request.mockResolvedValueOnce(pendingData);
  finishCleanup({
    status: 'cancelled',
    cancelled: true,
    removed_generations: ['generation-u1'],
    deferred_generations: [],
    removed_files: 3,
    removed_bytes: 3072,
  });
  await flushPromises();
  expect(wrapper.text()).toContain('已取消清理无发布记录的旧快照（取消前已删除 1 代');

  // Partial failure must preserve error, report removed generations, and never auto-retry.
  await button('清理无发布记录的旧快照…').trigger('click');
  request
    .mockRejectedValueOnce({
      data: {
        detail: {
          code: 'snapshot_cleanup_failed',
          message: '权限不足',
          removed_generations: ['generation-u1'],
          deferred_generations: ['generation-u2'],
          removed_bytes: 2048,
          removed_files: 2,
        },
      },
    })
    .mockResolvedValueOnce(pendingData);

  await button('确认清理无发布记录的旧快照').trigger('click');
  await flushPromises();
  expect(wrapper.text()).toContain('权限不足');
  expect(wrapper.text()).toContain('本次已删除 1 代');
  expect(wrapper.text()).toContain('另有 1 代仍在占用已保留');
  expect(wrapper.text()).not.toContain('已清理 1 代');
  expect(request.mock.calls.filter(([url]) => url.endsWith('/cleanup'))).toHaveLength(2);
});

it('displays separate live/pending sizes, hides button for unowned-only untracked snapshots, surfaces 423 lock detail, and keeps newer cleanup state intact when a stale cleanup settles', async () => {
  // 1) Only unowned legacy untracked snapshot: show honest skip notice and NO misleading cleanup button.
  const unownedOnly = summary();
  unownedOnly.snapshot_history = [
    { id: 'generation-current', active: true, untracked: false, bytes: 2048, files: 2, observed_at: null },
    { id: 'generation-legacy-unowned', active: false, untracked: true, bytes: 4096, files: 2, observed_at: null },
  ];
  unownedOnly.snapshot_retention = {
    keep: 3, pending: 0, untracked_count: 0, untracked_bytes: 0,
    untracked_live_bytes: 0, untracked_pending: 0, untracked_pending_bytes: 0, untracked_unowned_count: 1,
  };
  request.mockResolvedValueOnce(unownedOnly);
  await open();
  expect(wrapper.text()).toContain('缺少归属元数据（ownership.json）');
  expect(button('清理无发布记录的旧快照…')).toBeUndefined();
  wrapper.unmount();

  // 2) Mixed live (4 KB) + pending (2 KB) untracked: live note shows 4 KB, pending shows 2 KB, confirm shows 6 KB.
  const mixed = summary();
  mixed.snapshot_history = [
    { id: 'generation-current', active: true, untracked: false, bytes: 2048, files: 2, observed_at: null },
    { id: 'generation-u1', active: false, untracked: true, bytes: 4096, files: 2, observed_at: null },
  ];
  mixed.snapshot_retention = {
    keep: 3, pending: 0, untracked_count: 1, untracked_bytes: 6144,
    untracked_live_bytes: 4096, untracked_pending: 1, untracked_pending_bytes: 2048, untracked_unowned_count: 0,
  };
  request.mockResolvedValueOnce(mixed);
  await open();
  const retentionText = wrapper.get('.storage-retention').text();
  expect(retentionText).toContain('另有 1 代没有发布记录（文件大小合计 4.00 KB）');
  expect(retentionText).toContain('还有 1 代无发布记录旧快照待完成清理（文件大小合计 2.00 KB）');

  await button('清理无发布记录的旧快照…').trigger('click');
  expect(wrapper.get('.storage-confirm').text()).toContain('2 代无发布记录旧快照（文件大小合计 6.00 KB）');

  // 3) HTTP 423 vault locked error (detail.detail) displays the localized lock message.
  request.mockRejectedValueOnce({
    data: { detail: { code: 'APP_LOCK_LOCKED', detail: '应用已锁定，已中止清理操作。' } },
  });
  await button('确认清理无发布记录的旧快照').trigger('click');
  await flushPromises();
  expect(wrapper.text()).toContain('应用已锁定，已中止清理操作。');
  wrapper.unmount();

  // 4) Stale aborted cleanup settling after lock/unlock must NOT clobber a newly started cleanup's state.
  let notifyLock = null;
  let rejectFirst;
  let resolveSecond;
  window.wechatDesktop = {
    onAppLockChanged: vi.fn(cb => {
      notifyLock = cb;
      cb(false);
      return vi.fn();
    }),
  };
  request.mockResolvedValueOnce(mixed);
  await open();
  await button('清理无发布记录的旧快照…').trigger('click');
  request.mockImplementationOnce(() => new Promise((_res, rej) => { rejectFirst = rej; }));
  await button('确认清理无发布记录的旧快照').trigger('click');
  await flushPromises();

  // App locks -> cancels first cleanup & clears state.
  request.mockResolvedValueOnce({ status: 'success', cancelled: true }); // /cleanup/cancel
  notifyLock(true);
  await flushPromises();

  // App unlocks, user rescans and starts a second cleanup while the first promise hasn't rejected yet.
  request.mockResolvedValueOnce(mixed);
  await button('刷新占用').trigger('click');
  await flushPromises();
  await button('清理无发布记录的旧快照…').trigger('click');
  request.mockImplementationOnce(() => new Promise(res => { resolveSecond = res; }));
  await button('确认清理无发布记录的旧快照').trigger('click');
  await flushPromises();
  expect(button('取消清理')).toBeDefined();

  // Now the stale first cleanup finally rejects — must NOT clear cleaning state of second cleanup!
  rejectFirst(new Error('Aborted'));
  await flushPromises();
  expect(button('取消清理')).toBeDefined();
  expect(button('正在清理…')).toBeDefined();

  // Complete second cleanup cleanly.
  request.mockResolvedValueOnce(summary());
  resolveSecond({
    status: 'success',
    cancelled: false,
    removed_generations: ['generation-u1'],
    deferred_generations: [],
    removed_files: 2,
    removed_bytes: 4096,
  });
  await flushPromises();
  expect(wrapper.text()).toContain('已清理 1 代无发布记录的旧快照');
});

it('distinguishes unowned untracked snapshots in history and shows verified_snapshots manual deletion guide with StorageLocations and safety preconditions', async () => {
  const writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal('navigator', { clipboard: { writeText } });

  const data = summary();
  data.snapshot_history = [
    { id: 'generation-current000000000000000000000000', active: true, untracked: false, unowned: false, bytes: 2048, files: 2, observed_at: '2026-12-11T08:30:00+00:00' },
    { id: 'generation-published0000000000000000000000', active: false, untracked: false, unowned: false, bytes: 2048, files: 2, observed_at: '2026-12-10T08:30:00+00:00' },
    { id: 'generation-cleanable0000000000000000000000', active: false, untracked: true, unowned: false, bytes: 3072, files: 2, observed_at: null },
    { id: 'generation-unowned000000000000000000000000', active: false, untracked: true, unowned: true, bytes: 5120, files: 3, observed_at: null },
  ];
  data.snapshot_retention = {
    keep: 3,
    pending: 0,
    untracked_count: 1,
    untracked_bytes: 3072,
    untracked_live_bytes: 3072,
    untracked_pending: 0,
    untracked_pending_bytes: 0,
    untracked_unowned_count: 1,
    untracked_unowned_bytes: 5120,
    locations: [{ path: 'D:\\资料\\verified_snapshots', kind: 'directory' }],
  };
  request.mockResolvedValueOnce(data);
  await open();

  // 1) History rows clearly distinguish active, published, cleanable untracked, and unowned untracked.
  const historyRows = wrapper.get('.storage-history').findAll('li');
  expect(historyRows).toHaveLength(4);
  expect(historyRows[0].text()).not.toContain('无发布记录');
  expect(historyRows[1].text()).not.toContain('无发布记录');
  expect(historyRows[1].text()).toContain('已发布记录，由自动保留规则管理');
  expect(historyRows[2].text()).toContain('可在下方一键清理');
  expect(historyRows[2].text()).not.toContain('需核对后手动删除');
  expect(historyRows[3].text()).toContain('缺少归属元数据（ownership.json）');
  expect(historyRows[3].text()).toContain('需核对后手动删除');

  // 2) Manual deletion guide shows verified_snapshots via StorageLocations, lists ONLY unowned generation IDs, and states safety rules.
  const guide = wrapper.get('.storage-unowned-guide');
  expect(guide.text()).toContain('另有 1 代无发布记录快照缺少归属元数据（ownership.json）（文件大小合计 5.00 KB）');
  expect(guide.text()).toContain('先完全退出本应用');
  expect(guide.text()).toContain('切勿删除当前快照、已发布记录代次');
  expect(guide.text()).toContain('ledger.json');
  expect(guide.text()).toContain('D:\\资料\\verified_snapshots');

  const unownedList = guide.get('.storage-unowned-list');
  expect(unownedList.text()).toContain('generation-unowned000000000000000000000000');
  expect(unownedList.text()).toContain('5.00 KB');
  expect(unownedList.text()).not.toContain('generation-current000000000000000000000000');
  expect(unownedList.text()).not.toContain('generation-published0000000000000000000000');
  expect(unownedList.text()).not.toContain('generation-cleanable0000000000000000000000');

  // 3) Reused StorageLocations copy button and privacy blur both work inside the manual deletion guide.
  await guide.get('button').trigger('click');
  await flushPromises();
  expect(writeText).toHaveBeenCalledWith('D:\\资料\\verified_snapshots');
  expect(guide.get('button').text()).toBe('已复制');

  state.privacy.value = true;
  await flushPromises();
  expect(guide.get('.storage-location-address').classes()).toContain('privacy-blur');
});

it('keeps an active unowned legacy snapshot protected without offering manual deletion for it', async () => {
  // 1) Active legacy snapshot missing ownership.json alone must NOT show manual deletion guide.
  const activeOnly = summary();
  activeOnly.snapshot_history = [
    { id: 'generation-activelegacy0000000000000000000', active: true, untracked: false, unowned: true, bytes: 4096, files: 2, observed_at: null },
  ];
  activeOnly.snapshot_retention = {
    keep: 3, pending: 0, untracked_count: 0, untracked_bytes: 0,
    untracked_live_bytes: 0, untracked_pending: 0, untracked_pending_bytes: 0,
    untracked_unowned_count: 0, untracked_unowned_bytes: 0,
    locations: [{ path: 'D:\\资料\\verified_snapshots', kind: 'directory' }],
  };
  request.mockResolvedValueOnce(activeOnly);
  await open();

  expect(wrapper.find('.storage-unowned-guide').exists()).toBe(false);
  expect(button('清理无发布记录的旧快照…')).toBeUndefined();
  const activeRow = wrapper.get('.storage-history').findAll('li')[0];
  expect(activeRow.text()).toContain('当前快照');
  expect(activeRow.text()).not.toContain('需核对后手动删除');
  expect(activeRow.text()).not.toContain('无发布记录');
  wrapper.unmount();

  // 2) Active unowned + untracked unowned together: manual deletion list must include ONLY the untracked one.
  const mixed = summary();
  mixed.snapshot_history = [
    { id: 'generation-activelegacy0000000000000000000', active: true, untracked: false, unowned: true, bytes: 4096, files: 2, observed_at: null },
    { id: 'generation-oldunowned000000000000000000000', active: false, untracked: true, unowned: true, bytes: 2048, files: 1, observed_at: null },
  ];
  mixed.snapshot_retention = {
    keep: 3, pending: 0, untracked_count: 0, untracked_bytes: 0,
    untracked_live_bytes: 0, untracked_pending: 0, untracked_pending_bytes: 0,
    untracked_unowned_count: 1, untracked_unowned_bytes: 2048,
    locations: [{ path: 'D:\\资料\\verified_snapshots', kind: 'directory' }],
  };
  request.mockResolvedValueOnce(mixed);
  await open();

  const unownedList = wrapper.get('.storage-unowned-list');
  expect(unownedList.text()).toContain('generation-oldunowned000000000000000000000');
  expect(unownedList.text()).not.toContain('generation-activelegacy0000000000000000000');
});
