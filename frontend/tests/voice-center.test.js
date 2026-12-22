import { mount, flushPromises } from '@vue/test-utils';
import { computed, reactive, ref, watch } from 'vue';
import { getActivePinia } from 'pinia';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import AttachmentBrowser from '../components/search/AttachmentBrowser.vue';
import SearchWorkspace from '../components/search/SearchWorkspace.vue';
import { useApplicationAccountsStore } from '../stores/applicationAccounts';
import { useChatAccountsStore } from '../stores/chatAccounts';
import { saveAttachmentDownload } from '../utils/attachmentDownload';

const state = vi.hoisted(() => ({
  privacy: null,
  locked: null,
  api: null,
  openAcceleration: vi.fn(),
}));

vi.mock('~/composables/useDesktopSuspended', () => ({ useDesktopSuspended: () => state.locked }));
vi.mock('~/composables/useSettingsDialog', () => ({
  useSettingsDialog: () => ({ openLocalAcceleration: state.openAcceleration }),
}));
vi.mock('~/stores/privacy', () => ({ usePrivacyStore: () => state.privacy }));
vi.mock('~/composables/useAttachmentsApi', () => ({ useAttachmentsApi: () => state.api }));
vi.mock('~/utils/attachmentDownload', () => ({ saveAttachmentDownload: vi.fn() }));

let wrapper;
let navigation;
let states;

const makeVoice = (overrides = {}) => ({
  id: 'message_0:Msg_peer:201',
  username: 'wxid_peer',
  name: '语音消息 · 5秒',
  kind: 'voice',
  conversation_name: '林舟',
  sender: 'wxid_peer',
  sender_name: '林舟',
  create_time: 1750240800,
  size: null,
  voice: {
    server_id: '9007199254741001',
    duration_ms: 5000,
    duration_seconds: 5,
    has_local_transcript: true,
    has_native_transcript: false,
    transcript_source: 'local_asr',
    primary_transcript_source: 'local_asr',
    transcript_text: '季度预算审批已经通过',
    transcript_model: 'zipformer-small-ctc-int8',
    transcript_model_label: 'Zipformer CTC',
    local_transcript: {
      text: '季度预算审批已经通过',
      model: 'zipformer-small-ctc-int8',
      model_label: 'Zipformer CTC',
      language: 'zh',
      duration: 5.0,
      updated_at: 1750240900,
    },
    native_transcript: null,
  },
  ...overrides,
});

const fiveVoicesAcrossTwoSessions = () => [
  makeVoice(),
  makeVoice({
    id: 'message_0:Msg_peer:202',
    name: '语音消息 · 12秒',
    voice: {
      server_id: '9007199254741002',
      duration_ms: 12000,
      duration_seconds: 12,
      has_local_transcript: true,
      has_native_transcript: true,
      transcript_source: 'both',
      primary_transcript_source: 'local_asr',
      transcript_text: '明早九点项目复盘会议',
      transcript_model: 'turbo',
      transcript_model_label: 'Turbo',
      local_transcript: {
        text: '明早九点项目复盘会议',
        model: 'turbo',
        model_label: 'Turbo',
        language: 'zh',
        duration: 12.1,
        updated_at: 1750240910,
      },
      native_transcript: {
        text: '明早九点复盘原生文本',
        source: 'wechat_native',
        label: '微信原生转写',
      },
    },
  }),
  makeVoice({
    id: 'message_0:Msg_peer:203',
    name: '语音消息 · 25秒',
    voice: {
      server_id: '9007199254741003',
      duration_ms: 25000,
      duration_seconds: 25,
      has_local_transcript: false,
      has_native_transcript: true,
      transcript_source: 'wechat_native',
      primary_transcript_source: 'wechat_native',
      transcript_text: '合同盖章扫描件已发',
      transcript_model: 'wechat-native',
      transcript_model_label: '微信原生转写',
      local_transcript: null,
      native_transcript: {
        text: '合同盖章扫描件已发',
        source: 'wechat_native',
        label: '微信原生转写',
      },
    },
  }),
  makeVoice({
    id: 'message_0:Msg_other:204',
    username: 'wxid_other',
    conversation_name: '设计小组',
    sender: 'wxid_other',
    sender_name: '设计小组',
    name: '语音消息 · 8秒',
    voice: {
      server_id: '9007199254741004',
      duration_ms: 8000,
      duration_seconds: 8,
      has_local_transcript: false,
      has_native_transcript: false,
      transcript_source: 'none',
      primary_transcript_source: 'none',
      transcript_text: '',
      transcript_model: '',
      transcript_model_label: '',
      local_transcript: null,
      native_transcript: null,
    },
  }),
  makeVoice({
    id: 'message_0:Msg_other:205',
    username: 'wxid_other',
    conversation_name: '设计小组',
    sender: 'wxid_other',
    sender_name: '设计小组',
    name: '语音消息 · 45秒',
    voice: {
      server_id: '9007199254741005',
      duration_ms: 45000,
      duration_seconds: 45,
      has_local_transcript: false,
      has_native_transcript: false,
      transcript_source: 'none',
      primary_transcript_source: 'none',
      transcript_text: '',
      transcript_model: '',
      transcript_model_label: '',
      local_transcript: null,
      native_transcript: null,
    },
  }),
];

const voicePage = (items = fiveVoicesAcrossTwoSessions(), extra = {}) => ({
  account: 'account-a',
  snapshotGeneration: 'snap-1',
  status: 'success',
  items,
  coverage: {
    message: '语音中心展示本地已解密语音。',
    total_voices: 5,
    local_transcribed: 2,
    native_transcribed: 2,
    untranscribed: 2,
  },
  has_more: false,
  next_offset: items.length,
  ...extra,
});

const button = (text) => wrapper.findAll('button').find((node) => node.text() === text);

const mountVoiceCenter = async (props = {}) => {
  const host = document.createElement('div');
  document.body.appendChild(host);
  wrapper = mount(AttachmentBrowser, {
    props: { account: 'account-a', initialKind: 'voice', ...props },
    attachTo: host,
    global: {
      plugins: [getActivePinia()],
      stubs: { LibrarySaveDialog: true },
    },
  });
  await flushPromises();
};

beforeEach(() => {
  state.privacy = { privacyMode: ref(false) };
  state.locked = ref(false);
  state.openAcceleration.mockClear();
  saveAttachmentDownload.mockClear();
  state.api = {
    list: vi.fn(async (account) => voicePage(fiveVoicesAcrossTwoSessions(), { account })),
    filters: vi.fn(async () => ({
      status: 'success',
      conversations: [
        { value: 'wxid_peer', label: '林舟' },
        { value: 'wxid_other', label: '设计小组' },
      ],
      senders: [{ value: 'wxid_peer', label: '林舟' }],
    })),
    extract: vi.fn(),
    text: vi.fn(),
    download: vi.fn(),
    contentUrl: vi.fn(() => '/content'),
    voiceAudioUrl: vi.fn((account, item) => `/api/attachments/voice/audio?account=${account}&anchor=${encodeURIComponent(item.id)}`),
    downloadVoiceAudio: vi.fn(),
    exportVoiceBatch: vi.fn(),
    downloadVoiceExport: vi.fn(),
  };
  navigation = ref(null);
  states = { 'ai-navigation-target': navigation };
  vi.stubGlobal('computed', computed);
  vi.stubGlobal('watch', watch);
  vi.stubGlobal('useApiBase', () => '/api');
  vi.stubGlobal('useState', (key, init) => (states[key] ??= ref(typeof init === 'function' ? init() : null)));
  vi.stubGlobal('navigateTo', vi.fn(async () => true));
});

afterEach(() => {
  wrapper?.unmount();
  wrapper = undefined;
  document.body.innerHTML = '';
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('Voice Center UI (Batch 7 Item 27)', () => {
  it('renders 5 cross-session voices with explicit provenance badges, duration validation, and inline playback lifecycle', async () => {
    await mountVoiceCenter();
    expect(wrapper.findAll('.attachment-row')).toHaveLength(5);
    expect(wrapper.text()).toContain('共 5 条语音，本地 ASR 转写 2 条，微信原生转写 2 条，未转写 2 条');

    const rows = wrapper.findAll('.attachment-row');
    expect(rows[0].get('[data-transcript-provenance="local_asr"]').text()).toContain('Zipformer CTC');
    expect(rows[1].get('[data-transcript-provenance="local_asr"]').text()).toContain('Turbo');
    expect(rows[1].get('[data-transcript-provenance="wechat_native"]').text()).toContain('微信原生转写');
    expect(rows[2].get('[data-transcript-provenance="wechat_native"]').text()).toContain('微信原生转写');
    expect(rows[3].get('[data-transcript-provenance="none"]').text()).toContain('暂无转写');

    // No audio elements preloaded before user clicks 试听
    expect(wrapper.findAll('audio')).toHaveLength(0);

    // Inline playback switches cleanly between rows and surfaces explicit audio errors
    await rows[0].findAll('button').find((b) => b.text() === '试听').trigger('click');
    await flushPromises();
    expect(wrapper.findAll('audio')).toHaveLength(1);
    expect(wrapper.get('audio').attributes('src')).toContain('Msg_peer%3A201');
    await wrapper.get('audio').trigger('error');
    expect(rows[0].get('[role=alert]').text()).toContain('语音无法试听');

    // Switching playback to row 2 unmounts row 1 audio
    await rows[1].findAll('button').find((b) => b.text() === '试听').trigger('click');
    await flushPromises();
    expect(wrapper.findAll('audio')).toHaveLength(1);
    expect(wrapper.get('audio').attributes('src')).toContain('Msg_peer%3A202');

    // Account switch immediately clears active audio player and stale state
    await wrapper.setProps({ account: 'account-b' });
    await flushPromises();
    expect(wrapper.findAll('audio')).toHaveLength(0);

    // Invalid duration bounds rejected before sending request
    await wrapper.findAll('.voice-filters input')[0].setValue('30');
    await wrapper.findAll('.voice-filters input')[1].setValue('10');
    state.api.list.mockClear();
    await wrapper.vm.search();
    await flushPromises();
    expect(state.api.list).not.toHaveBeenCalled();
    expect(wrapper.get('[role=alert]').text()).toContain('最小时长不能大于最大时长');
  });

  it('batch exports selected voices to mp3/wav + .txt with partial failure isolation, retry, and ZIP download', async () => {
    state.api.exportVoiceBatch
      .mockResolvedValueOnce({
        status: 'completed',
        export_id: 'a'.repeat(32),
        account: 'account-a',
        format: 'mp3',
        items: [{ username: 'wxid_peer', anchor: 'message_0:Msg_peer:201', status: 'exported', audio_file: '001.mp3', transcript_file: '001.txt', transcript_source: 'local_asr', error: '' }],
      })
      .mockResolvedValueOnce({
        status: 'failed',
        export_id: 'a'.repeat(32),
        account: 'account-a',
        format: 'mp3',
        items: [{ username: 'wxid_other', anchor: 'message_0:Msg_other:205', status: 'failed', audio_file: null, transcript_file: null, transcript_source: 'none', error: '本地语音数据库中未找到该语音音频数据。' }],
      })
      .mockResolvedValueOnce({
        status: 'completed',
        export_id: 'a'.repeat(32),
        account: 'account-a',
        format: 'mp3',
        items: [{ username: 'wxid_peer', anchor: 'message_0:Msg_peer:202', status: 'exported', audio_file: '002.mp3', transcript_file: '002.txt', transcript_source: 'both', error: '' }],
      })
      .mockResolvedValueOnce({
        status: 'completed',
        export_id: 'a'.repeat(32),
        account: 'account-a',
        format: 'mp3',
        items: [{ username: 'wxid_other', anchor: 'message_0:Msg_other:205', status: 'exported', audio_file: '003.mp3', transcript_file: null, transcript_source: 'none', error: '' }],
      });
    state.api.downloadVoiceExport.mockResolvedValue({
      blob: new Blob(['zip-bytes'], { type: 'application/zip' }),
      filename: 'voices_20261216_mp3.zip',
    });

    await mountVoiceCenter();
    const checkboxes = wrapper.findAll('.select-attachment');
    await checkboxes[0].setValue(true);
    await checkboxes[4].setValue(true);
    await checkboxes[1].setValue(true);
    await button('批量导出音频（3）').trigger('click');
    await flushPromises();

    const dialog = wrapper.get('dialog.voice-export-dialog');
    await dialog.get('select').setValue('mp3');
    await button('开始导出（3）').trigger('click');
    await flushPromises();

    expect(state.api.exportVoiceBatch).toHaveBeenCalledTimes(3);
    expect(state.api.exportVoiceBatch.mock.calls[0][1]).toMatchObject({ format: 'mp3', include_transcript: true, snapshot_generation: 'snap-1' });
    expect(state.api.exportVoiceBatch.mock.calls[1][1]).toMatchObject({ export_id: 'a'.repeat(32) });
    expect(dialog.text()).toContain('已导出 2');
    expect(dialog.text()).toContain('失败 1');
    expect(dialog.text()).toContain('本地语音数据库中未找到该语音音频数据');

    // Retry only the failed item
    await button('只重试失败项（1）').trigger('click');
    await flushPromises();
    expect(state.api.exportVoiceBatch).toHaveBeenCalledTimes(4);
    expect(dialog.text()).toContain('已导出 3');
    expect(dialog.text()).toContain('失败 0');

    // Download the accumulated ZIP archive
    await button('下载导出包（3 条）').trigger('click');
    await flushPromises();
    expect(state.api.downloadVoiceExport).toHaveBeenCalledWith('account-a', 'a'.repeat(32), expect.any(AbortSignal));
    expect(saveAttachmentDownload).toHaveBeenCalledOnce();
  });

  it.each(['stop', 'lock', 'switch', 'http423'])('immediately aborts unstarted voice export items on %s', async (reason) => {
    let resolveFirst;
    state.api.exportVoiceBatch.mockImplementationOnce(
      () => new Promise((resolve, reject) => {
        resolveFirst = { resolve, reject };
      }),
    );

    await mountVoiceCenter();
    await wrapper.get('.archive-selection input').setValue(true);
    await button('批量导出音频（5）').trigger('click');
    await flushPromises();
    await button('开始导出（5）').trigger('click');

    const signal = state.api.exportVoiceBatch.mock.calls[0][2];
    if (reason === 'stop') {
      await button('停止后续导出').trigger('click');
      resolveFirst.resolve({
        status: 'completed',
        export_id: 'b'.repeat(32),
        account: 'account-a',
        format: 'wav',
        items: [{ username: 'wxid_peer', anchor: 'message_0:Msg_peer:201', status: 'exported', audio_file: '001.wav', transcript_file: '001.txt', transcript_source: 'local_asr', error: '' }],
      });
      await flushPromises();
      expect(state.api.exportVoiceBatch).toHaveBeenCalledTimes(1);
      expect(wrapper.get('dialog.voice-export-dialog').text()).toContain('已导出 1');
      expect(wrapper.get('dialog.voice-export-dialog').text()).toContain('已中止 4');
      expect(button('下载导出包（1 条）')).toBeDefined();
    } else if (reason === 'http423') {
      resolveFirst.reject({ status: 423, data: { code: 'APP_LOCK_LOCKED', detail: '应用已锁定' } });
      await flushPromises();
      expect(state.api.exportVoiceBatch).toHaveBeenCalledTimes(1);
      expect(wrapper.get('dialog.voice-export-dialog').text()).toContain('应用已锁定');
      expect(wrapper.get('dialog.voice-export-dialog').text()).toContain('已中止 5');
      expect(button('下载导出包（1 条）')).toBeUndefined();
    } else {
      if (reason === 'lock') state.locked.value = true;
      if (reason === 'switch') await wrapper.setProps({ account: 'account-b' });
      await flushPromises();
      expect(signal.aborted).toBe(true);
      resolveFirst.resolve({
        status: 'completed',
        export_id: 'c'.repeat(32),
        account: 'account-a',
        format: 'wav',
        items: [{ username: 'wxid_peer', anchor: 'message_0:Msg_peer:201', status: 'exported', audio_file: '001.wav', transcript_file: null, transcript_source: 'none', error: '' }],
      });
      await flushPromises();
      expect(state.api.exportVoiceBatch).toHaveBeenCalledTimes(1);
      expect(wrapper.find('dialog.voice-export-dialog').exists()).toBe(false);
      if (reason === 'lock') {
        expect(wrapper.findAll('.attachment-row')).toHaveLength(0);
      }
    }
  });

  it('masks voice metadata, transcripts, and batch export rows in privacy mode', async () => {
    state.privacy.privacyMode.value = true;
    await mountVoiceCenter();
    const copy = wrapper.find('.attachment-copy');
    expect(copy.classes()).toContain('privacy-blur');
    await wrapper.findAll('.select-attachment')[0].setValue(true);
    await button('批量导出音频（1）').trigger('click');
    await flushPromises();
    expect(wrapper.get('dialog.voice-export-dialog li > div').classes()).toContain('privacy-blur');
  });

  it('supports optional voice source in SearchWorkspace without changing default 7 sources and jumps to Voice Center', async () => {
    const route = reactive({ path: '/search', query: {} });
    const searchFetch = vi.fn(async (url, { query } = {}) => {
      if (url === '/api/library/accounts') {
        return { accounts: ['account-a'], chat_accounts: ['account-a'] };
      }
      if (url === '/api/search') {
        const items = query.source === 'voice'
          ? [{
              id: 'message_0:Msg_peer:201',
              source: 'voice',
              title: '语音消息 · 5秒',
              snippet: '季度预算审批已经通过',
              matched_fields: ['voice_transcript'],
              timestamp: 1750240800,
              username: 'wxid_peer',
              anchor: 'message_0:Msg_peer:201',
              conversation_name: '林舟',
              sender: 'wxid_peer',
              sender_name: '林舟',
              server_id: '9007199254741001',
              duration_seconds: 5,
              transcript_source: 'local_asr',
              transcript_model: 'zipformer-small-ctc-int8',
              transcript_model_label: 'Zipformer CTC',
            }]
          : [];
        return {
          account: query.account,
          query: query.q,
          source: query.source,
          status: 'ready',
          snapshotGeneration: 'snap-1',
          items,
          has_more: false,
          next_offset: items.length,
          coverage: query.source === 'voice'
            ? { available: 5, searched: 2, counts: { local_asr: 2, no_text: 0, not_transcribed: 3 }, message: '仅搜索已完成本地 ASR 缓存' }
            : { available: 1, searched: 1, message: '默认来源说明' },
          elapsed_ms: 2.1,
        };
      }
      throw new Error(`Unexpected $fetch URL: ${url}`);
    });
    vi.stubGlobal('computed', computed);
    vi.stubGlobal('watch', watch);
    vi.stubGlobal('useApiBase', () => '/api');
    vi.stubGlobal('useRoute', () => route);
    vi.stubGlobal('$fetch', searchFetch);
    vi.stubGlobal('navigateTo', vi.fn(async (target) => {
      if (typeof target === 'object' && target.path === '/search') route.query = target.query;
      return true;
    }));

    const chatStore = useChatAccountsStore();
    chatStore.setSelectedAccount('account-a');
    const appAccounts = useApplicationAccountsStore();
    await appAccounts.ensureLoaded({ force: true });

    wrapper = mount(SearchWorkspace, { global: { plugins: [getActivePinia()] } });
    await flushPromises();

    // Default submit calls exactly the 7 default sources (no 'voice')
    await wrapper.get('input[type=search]').setValue('预算');
    await wrapper.get('form').trigger('submit');
    await flushPromises();
    const firstBatch = searchFetch.mock.calls.filter(([u]) => u === '/api/search').map(([, o]) => o.query.source);
    expect(firstBatch).toHaveLength(7);
    expect(firstBatch).not.toContain('voice');

    // Clicking 只看语音转写 searches source='voice' and resolves exact anchor jump
    await button('只看语音转写').trigger('click');
    await flushPromises();
    const voiceGroup = wrapper.get('[data-source="voice"]');
    expect(voiceGroup.text()).toContain('Zipformer CTC');
    expect(voiceGroup.text()).toContain('本地 ASR 转写 2');
    expect(voiceGroup.text()).toContain('尚未转写 3');

    await voiceGroup.get('[data-search-open]').trigger('click');
    await flushPromises();
    expect(navigation.value).toMatchObject({
      kind: 'source',
      origin: 'search',
      account: 'account-a',
      username: 'wxid_peer',
      anchor: 'message_0:Msg_peer:201',
      snapshotGeneration: 'snap-1',
    });

    // Clicking 进入语音中心 opens AttachmentBrowser directly in kind='voice'
    await button('进入语音中心').trigger('click');
    await flushPromises();
    expect(route.query).toEqual({ view: 'attachments', kind: 'voice' });
    expect(wrapper.find('.attachment-browser').exists()).toBe(true);
    expect(state.api.list).toHaveBeenLastCalledWith(
      'account-a',
      expect.objectContaining({ kind: 'voice' }),
      expect.any(AbortSignal),
    );
  });

  it('immediately reloads conversation/sender choices and resets selection when crossing voice kind boundary, and clears stale choices on 423', async () => {
    state.api.filters.mockImplementation(async (_account, _signal, kind) => (
      kind === 'voice'
        ? {
            status: 'success',
            conversations: [{ value: 'wxid_voice_only', label: '语音专属会话' }],
            senders: [{ value: 'wxid_voice_sender', label: '语音发送者' }],
          }
        : {
            status: 'success',
            conversations: [{ value: 'wxid_file_only', label: '文件专属会话' }],
            senders: [{ value: 'wxid_file_sender', label: '文件发送者' }],
          }
    ));
    state.api.list.mockResolvedValue({
      account: 'account-a',
      snapshotGeneration: 'snap-1',
      status: 'success',
      items: [],
      coverage: { message: '覆盖说明', total_files: 0, total_images: 0, complete: 0, partial: 0 },
      has_more: false,
      next_offset: 0,
    });

    await mountVoiceCenter({ initialKind: '' });
    const selects = wrapper.findAll('.attachment-filters select');
    expect(selects[1].element.value).toBe('file');
    expect(selects[2].text()).toContain('文件专属会话');
    await selects[2].setValue('wxid_file_only');
    await selects[3].setValue('wxid_file_sender');

    // Switch file -> voice WITHOUT clicking search: immediately refreshes voice filters and clears old username/sender
    state.api.filters.mockClear();
    state.api.list.mockClear();
    await selects[1].setValue('voice');
    await flushPromises();

    expect(state.api.list).not.toHaveBeenCalled();
    expect(state.api.filters).toHaveBeenCalledTimes(1);
    expect(state.api.filters).toHaveBeenCalledWith('account-a', expect.any(AbortSignal), 'voice');
    expect(selects[2].element.value).toBe('');
    expect(selects[3].element.value).toBe('');
    expect(selects[2].text()).toContain('语音专属会话');
    expect(selects[2].text()).not.toContain('文件专属会话');

    // Switch voice -> file WITHOUT clicking search: immediately refreshes non-voice filters
    state.api.filters.mockClear();
    await selects[2].setValue('wxid_voice_only');
    await selects[1].setValue('file');
    await flushPromises();

    expect(state.api.filters).toHaveBeenCalledTimes(1);
    expect(state.api.filters).toHaveBeenCalledWith('account-a', expect.any(AbortSignal));
    expect(selects[2].element.value).toBe('');
    expect(selects[2].text()).toContain('文件专属会话');

    // HTTP 423 during loadFilters clears stale choices so private names cannot linger
    state.api.filters.mockRejectedValueOnce({ status: 423, data: { code: 'APP_LOCK_LOCKED', detail: '应用已锁定' } });
    await selects[1].setValue('voice');
    await flushPromises();
    expect(selects[2].text()).not.toContain('文件专属会话');
    expect(selects[2].text()).not.toContain('语音专属会话');
    expect(wrapper.get('[role=alert]').text()).toContain('应用已锁定');
  });
});
