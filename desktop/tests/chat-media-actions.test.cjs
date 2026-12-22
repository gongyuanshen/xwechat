const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const vm = require('node:vm');
const { Readable } = require('node:stream');

const mediaActions = require('../src/chat-media-actions.cjs');

function createFixture(t, { invalidImage = false, canceled = false } = {}) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'xwechat-media-actions-'));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));

  const allowedRoot = path.join(dir, 'output');
  const outsideRoot = path.join(dir, 'outside');
  const saveDir = path.join(dir, 'saved');
  fs.mkdirSync(allowedRoot, { recursive: true });
  fs.mkdirSync(outsideRoot, { recursive: true });
  fs.mkdirSync(saveDir, { recursive: true });

  const writeFile = (root, name, content = 'valid-image-bytes') => {
    const full = path.join(root, name);
    fs.writeFileSync(full, content);
    return full;
  };

  const parentWindow = { webContents: {} };
  const event = { sender: parentWindow.webContents };
  const clipboardWrites = [];
  const dialogCalls = [];

  const clipboard = {
    writeImage(image) {
      clipboardWrites.push(image);
    },
  };

  const nativeImage = {
    createFromBuffer(buffer) {
      const text = Buffer.from(buffer).toString('utf8');
      return {
        buffer,
        isEmpty: () => invalidImage || text === 'corrupt-image',
        getSize: () => ({ width: 800, height: 600 }),
      };
    },
  };

  const defaultSaveTarget = path.join(saveDir, 'exported.png');
  const dialog = {
    async showSaveDialog(parent, options) {
      dialogCalls.push({ parent, options });
      if (canceled) return { canceled: true, filePath: '' };
      return { canceled: false, filePath: defaultSaveTarget };
    },
  };

  return {
    dir,
    allowedRoot,
    outsideRoot,
    saveDir,
    defaultSaveTarget,
    writeFile,
    parentWindow,
    event,
    clipboard,
    clipboardWrites,
    nativeImage,
    dialog,
    dialogCalls,
    backendOrigin: 'http://127.0.0.1:10392',
  };
}

test('a revoked lock generation cannot write clipboard or promote a temporary export', async t => {
  const f = createFixture(t);
  const error = new Error('stale lock generation');
  const sourcePath = f.writeFile(f.allowedRoot, 'private.png');
  await assert.rejects(mediaActions.copyImageToClipboard({
    ...f, options: { sourcePath }, allowedRoots: [f.allowedRoot],
    authorizeCommit() { throw error; },
  }), value => value === error);
  assert.deepEqual(f.clipboardWrites, []);
  let authorized = 0;
  await assert.rejects(mediaActions.saveMediaAs({
    ...f, options: { sourcePath }, allowedRoots: [f.allowedRoot],
    authorizeCommit() { if (++authorized === 2) throw error; },
  }), value => value === error);
  assert.equal(authorized, 2);
  assert.deepEqual(fs.readdirSync(f.saveDir), []);
});

test('copyImageToClipboard 从本机 /api/ URL 读取并写入剪贴板', async (t) => {
  const f = createFixture(t);
  const fetchedUrls = [];
  const fetchImpl = async (url) => {
    fetchedUrls.push(url);
    return {
      ok: true,
      status: 200,
      url,
      headers: new Map(),
      async arrayBuffer() {
        return Uint8Array.from(Buffer.from('png-binary-data')).buffer;
      },
    };
  };

  const res = await mediaActions.copyImageToClipboard({
    event: f.event,
    parentWindow: f.parentWindow,
    options: { sourceUrl: '/api/chat/media/image?account=acc1&md5=abc' },
    nativeImage: f.nativeImage,
    clipboard: f.clipboard,
    backendOrigin: f.backendOrigin,
    allowedRoots: [f.allowedRoot],
    fetchImpl,
  });

  assert.deepEqual(fetchedUrls, ['http://127.0.0.1:10392/api/chat/media/image?account=acc1&md5=abc']);
  assert.equal(f.clipboardWrites.length, 1);
  assert.deepEqual(res, { ok: true, width: 800, height: 600, bytes: 15 });
});

test('copyImageToClipboard 支持合法 bytes、dataUrl 与允许目录内的 sourcePath', async (t) => {
  const f = createFixture(t);
  const localFile = f.writeFile(f.allowedRoot, 'pic.png', 'local-png-bytes');

  const r1 = await mediaActions.copyImageToClipboard({
    event: f.event,
    parentWindow: f.parentWindow,
    options: { bytes: Uint8Array.from(Buffer.from('raw-bytes')).buffer },
    nativeImage: f.nativeImage,
    clipboard: f.clipboard,
    backendOrigin: f.backendOrigin,
  });
  assert.equal(r1.ok, true);
  assert.equal(r1.bytes, 9);

  const dataUrl = `data:image/png;base64,${Buffer.from('data-url-png').toString('base64')}`;
  const r2 = await mediaActions.copyImageToClipboard({
    event: f.event,
    parentWindow: f.parentWindow,
    options: { dataUrl },
    nativeImage: f.nativeImage,
    clipboard: f.clipboard,
    backendOrigin: f.backendOrigin,
  });
  assert.equal(r2.ok, true);
  assert.equal(r2.bytes, 12);

  const r3 = await mediaActions.copyImageToClipboard({
    event: f.event,
    parentWindow: f.parentWindow,
    options: { sourcePath: localFile },
    nativeImage: f.nativeImage,
    clipboard: f.clipboard,
    backendOrigin: f.backendOrigin,
    allowedRoots: [f.allowedRoot],
  });
  assert.equal(r3.ok, true);
  assert.equal(r3.bytes, 15);
  assert.equal(f.clipboardWrites.length, 3);
});

test('copyImageToClipboard 拒绝非法来源窗口、损坏图片、越界路径、危险协议与 HTTP 错误，绝不静默成功', async (t) => {
  const f = createFixture(t);
  const outsideFile = f.writeFile(f.outsideRoot, 'secret.png', 'secret');

  await assert.rejects(
    mediaActions.copyImageToClipboard({
      event: { sender: {} },
      parentWindow: f.parentWindow,
      options: { bytes: Uint8Array.from(Buffer.from('ok')).buffer },
      nativeImage: f.nativeImage,
      clipboard: f.clipboard,
      backendOrigin: f.backendOrigin,
    }),
    /请求来源不是合法的桌面聊天窗口/
  );

  await assert.rejects(
    mediaActions.copyImageToClipboard({
      event: { sender: undefined },
      parentWindow: {},
      options: { bytes: Uint8Array.from(Buffer.from('ok')).buffer },
      nativeImage: f.nativeImage,
      clipboard: f.clipboard,
      backendOrigin: f.backendOrigin,
    }),
    /请求来源不是合法的桌面聊天窗口/
  );

  await assert.rejects(
    mediaActions.copyImageToClipboard({
      event: f.event,
      parentWindow: { webContents: f.parentWindow.webContents, isDestroyed: () => true },
      options: { bytes: Uint8Array.from(Buffer.from('ok')).buffer },
      nativeImage: f.nativeImage,
      clipboard: f.clipboard,
      backendOrigin: f.backendOrigin,
    }),
    /请求来源不是合法的桌面聊天窗口/
  );

  await assert.rejects(
    mediaActions.copyImageToClipboard({
      event: f.event,
      parentWindow: f.parentWindow,
      options: { bytes: Uint8Array.from(Buffer.from('corrupt-image')).buffer },
      nativeImage: f.nativeImage,
      clipboard: f.clipboard,
      backendOrigin: f.backendOrigin,
    }),
    /解码失败/
  );

  await assert.rejects(
    mediaActions.copyImageToClipboard({
      event: f.event,
      parentWindow: f.parentWindow,
      options: { sourcePath: outsideFile },
      nativeImage: f.nativeImage,
      clipboard: f.clipboard,
      backendOrigin: f.backendOrigin,
      allowedRoots: [f.allowedRoot],
    }),
    /超出允许/
  );

  await assert.rejects(
    mediaActions.copyImageToClipboard({
      event: f.event,
      parentWindow: f.parentWindow,
      options: { sourceUrl: 'file:///C:/Windows/win.ini' },
      nativeImage: f.nativeImage,
      clipboard: f.clipboard,
      backendOrigin: f.backendOrigin,
    }),
    /不支持的媒体 URL 协议/
  );

  await assert.rejects(
    mediaActions.copyImageToClipboard({
      event: f.event,
      parentWindow: f.parentWindow,
      options: { sourceUrl: '/api/chat/media/image?md5=missing' },
      nativeImage: f.nativeImage,
      clipboard: f.clipboard,
      backendOrigin: f.backendOrigin,
      fetchImpl: async () => ({
        ok: false,
        status: 404,
        headers: { get: () => 'application/json' },
        async json() { return { detail: '图片未找到' }; },
      }),
    }),
    /HTTP 404.*图片未找到/
  );

  await assert.rejects(
    mediaActions.saveMediaAs({
      event: { sender: {} },
      parentWindow: f.parentWindow,
      options: { bytes: Uint8Array.from(Buffer.from('ok')).buffer },
      dialog: f.dialog,
      backendOrigin: f.backendOrigin,
    }),
    /请求来源不是合法的桌面聊天窗口/
  );

  await assert.rejects(
    mediaActions.saveMediaAs({
      event: f.event,
      parentWindow: { webContents: f.parentWindow.webContents, isDestroyed: () => true },
      options: { bytes: Uint8Array.from(Buffer.from('ok')).buffer },
      dialog: f.dialog,
      backendOrigin: f.backendOrigin,
    }),
    /请求来源不是合法的桌面聊天窗口/
  );

  assert.equal(f.clipboardWrites.length, 0);
  assert.equal(f.dialogCalls.length, 0);
});

test('saveMediaAs 流式保存 URL 媒体并按 kind 设置过滤器与安全文件名', async (t) => {
  const f = createFixture(t);
  const fetchImpl = async (url) => ({
    ok: true,
    status: 200,
    url,
    body: Readable.from([Buffer.from('video-chunk-1-'), Buffer.from('video-chunk-2')]),
  });

  const res = await mediaActions.saveMediaAs({
    event: f.event,
    parentWindow: f.parentWindow,
    options: {
      sourceUrl: '/api/chat/media/video?account=acc1&md5=vid1',
      kind: 'video',
      defaultFileName: '../unsafe:video?.mp4',
    },
    dialog: f.dialog,
    backendOrigin: f.backendOrigin,
    allowedRoots: [f.allowedRoot],
    fetchImpl,
  });

  assert.deepEqual(res, {
    ok: true,
    canceled: false,
    path: f.defaultSaveTarget,
    bytes: 27,
  });
  assert.equal(fs.readFileSync(f.defaultSaveTarget, 'utf8'), 'video-chunk-1-video-chunk-2');
  assert.equal(f.dialogCalls[0].options.title, '视频另存为');
  assert.equal(f.dialogCalls[0].options.defaultPath, 'unsafe_video_.mp4');
  assert.deepEqual(f.dialogCalls[0].options.filters[0].extensions, ['mp4', 'mov', 'm4v', 'mkv', 'avi']);
});

test('saveMediaAs 用户取消时不触发下载、不写入目标文件', async (t) => {
  const f = createFixture(t, { canceled: true });
  let fetched = false;
  const res = await mediaActions.saveMediaAs({
    event: f.event,
    parentWindow: f.parentWindow,
    options: { sourceUrl: '/api/chat/media/image?md5=abc', kind: 'image' },
    dialog: f.dialog,
    backendOrigin: f.backendOrigin,
    fetchImpl: async () => {
      fetched = true;
      throw new Error('取消后不应请求');
    },
  });

  assert.deepEqual(res, { ok: false, canceled: true });
  assert.equal(fetched, false);
  assert.equal(fs.existsSync(f.defaultSaveTarget), false);
});

test('saveMediaAs 下载失败时清理临时文件且不留下空目标文件', async (t) => {
  const f = createFixture(t);
  await assert.rejects(
    mediaActions.saveMediaAs({
      event: f.event,
      parentWindow: f.parentWindow,
      options: { sourceUrl: '/api/attachments/content?account=acc1&username=u1&anchor=m1', kind: 'file', defaultFileName: '合同.pdf' },
      dialog: f.dialog,
      backendOrigin: f.backendOrigin,
      fetchImpl: async () => ({
        ok: false,
        status: 404,
        headers: { get: () => 'application/json' },
        async json() { return { detail: '文件未下载到本地' }; },
      }),
    }),
    /HTTP 404.*文件未下载到本地/
  );

  assert.equal(fs.existsSync(f.defaultSaveTarget), false);
  assert.deepEqual(fs.readdirSync(f.saveDir), []);
});

test('saveMediaAs 支持从允许目录流式复制本地文件，并拒绝越界路径而不弹对话框', async (t) => {
  const f = createFixture(t);
  const src = f.writeFile(f.allowedRoot, 'sticker.gif', 'GIF89a-fake-sticker');
  const outside = f.writeFile(f.outsideRoot, 'nope.gif', 'outside');

  await assert.rejects(
    mediaActions.saveMediaAs({
      event: f.event,
      parentWindow: f.parentWindow,
      options: { sourcePath: outside, kind: 'emoji' },
      dialog: f.dialog,
      backendOrigin: f.backendOrigin,
      allowedRoots: [f.allowedRoot],
    }),
    /超出允许/
  );
  assert.equal(f.dialogCalls.length, 0);

  const res = await mediaActions.saveMediaAs({
    event: f.event,
    parentWindow: f.parentWindow,
    options: { sourcePath: src, kind: 'emoji' },
    dialog: f.dialog,
    backendOrigin: f.backendOrigin,
    allowedRoots: [f.allowedRoot],
  });
  assert.equal(res.ok, true);
  assert.equal(fs.readFileSync(f.defaultSaveTarget, 'utf8'), 'GIF89a-fake-sticker');
});

test('preload 暴露 copyImageToClipboard 与 saveMediaAs 并转发至对应 IPC 频道', async () => {
  let api;
  const calls = [];
  const context = {
    process: { platform: 'win32', argv: [] },
    require: () => ({
      contextBridge: { exposeInMainWorld(_name, exposed) { api = exposed; } },
      ipcRenderer: {
        send() {},
        on() {},
        async invoke(channel, payload) {
          calls.push({ channel, payload });
          return { ok: true };
        },
      },
      webUtils: { getPathForFile: () => '' },
    }),
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../src/preload.cjs'), 'utf8'), context);
  assert.equal(typeof api.copyImageToClipboard, 'function');
  assert.equal(typeof api.saveMediaAs, 'function');

  await api.copyImageToClipboard({ sourceUrl: '/api/chat/media/image?md5=1' });
  await api.saveMediaAs({ sourceUrl: '/api/chat/media/video?md5=2', kind: 'video', defaultFileName: 'clip.mp4' });
  assert.deepEqual(calls, [
    { channel: 'media:copyImage', payload: { sourceUrl: '/api/chat/media/image?md5=1' } },
    { channel: 'media:saveAs', payload: { sourceUrl: '/api/chat/media/video?md5=2', kind: 'video', defaultFileName: 'clip.mp4' } },
  ]);
});


test('verified files compare staged bytes, reject replacements, and preserve the destination on failure or cancel', async t => {
  const f = createFixture(t);
  const ref = { account: 'test', username: 'friend', anchor: 'message_0:Msg_a:9', version: 'source-1' };
  const bytes = Buffer.alloc(1024 * 1024 + 31, 65);
  const digest = require('node:crypto').createHash('md5').update(bytes).digest('hex');
  const proof = { ...ref, digest, name: 'contract.txt', size: bytes.length, local: true };
  const picked = f.writeFile(f.outsideRoot, proof.name, bytes);
  const other = f.writeFile(f.allowedRoot, proof.name, Buffer.alloc(bytes.length, 66));
  const options = { kind: 'file', verifiedFile: ref };
  const attempt = (extra = {}) => mediaActions.saveMediaAs({ ...f, options, fetchImpl: async (url) => {
    const address = new URL(url);
    assert.equal(address.origin, f.backendOrigin);
    assert.equal(address.searchParams.get('anchor'), ref.anchor);
    if (address.pathname === '/api/attachments/file-check') return Response.json(proof);
    assert.equal(address.pathname, '/api/attachments/content');
    return new Response(bytes);
  }, ...extra });
  assert.equal((await attempt()).verified, true);
  assert.deepEqual(fs.readFileSync(f.defaultSaveTarget), bytes);
  fs.writeFileSync(f.defaultSaveTarget, 'keep');
  proof.local = false;
  f.dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [other] });
  await assert.rejects(attempt(), /摘要与原消息不符/);
  proof.digest = null;
  await assert.rejects(attempt(), /无法核实/);
  proof.digest = digest;
  f.dialog.showOpenDialog = async () => ({ canceled: true });
  assert.equal((await attempt()).canceled, true);
  f.dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [picked] });
  const dialog = { ...f.dialog, showSaveDialog: async () => {
    fs.renameSync(picked, picked + '.old');
    fs.writeFileSync(picked, bytes);
    return { filePath: f.defaultSaveTarget };
  } };
  await assert.rejects(attempt({ dialog }), /所选文件已变化/);
  proof.version = 'source-2';
  await assert.rejects(attempt(), /已变化/);
  proof.version = ref.version;
  proof.size++;
  await assert.rejects(attempt(), /大小/);
  proof.size--;
  await assert.rejects(attempt({ authorizeCommit: () => {
    if (fs.readdirSync(f.saveDir).length > 1) throw new Error('locked');
  } }), /locked/);
  assert.equal(fs.readFileSync(f.defaultSaveTarget, 'utf8'), 'keep');
  assert.deepEqual(fs.readdirSync(f.saveDir), ['exported.png']);
  assert.equal((await attempt()).verified, true);
  assert.deepEqual(fs.readFileSync(f.defaultSaveTarget), bytes);
});

const mainSource = fs.readFileSync(path.join(__dirname, '../src/main.cjs'), 'utf8');
function mainSection(start, end) {
  const first = mainSource.indexOf(start);
  const last = mainSource.indexOf(end, first);
  assert.ok(first >= 0 && last > first, `missing section ${start} -> ${end}`);
  return mainSource.slice(first, last);
}

function createMainMediaIpcHarness(t, {
  activeAccount = 'acc1',
  activeChat = { account: 'acc1', username: 'main-peer' },
  popoutTarget = { account: 'acc1', username: 'group@chatroom' },
  fetchImpl,
} = {}) {
  const f = createFixture(t);
  const handlers = new Map();
  const rawHandlers = new Map();
  const logs = [];
  const fetchedUrls = [];
  const uiOrigin = 'http://127.0.0.1:10392';
  const mainFrame = { url: `${uiOrigin}/chat/main-peer` };
  const mainWindow = {
    id: 1,
    webContents: { mainFrame },
    isDestroyed: () => false,
  };
  const popoutFrame = {
    url: `${uiOrigin}/chat/${encodeURIComponent(popoutTarget.username)}?popout=1&account=${encodeURIComponent(popoutTarget.account)}`,
  };
  let popoutDestroyed = false;
  const popoutWindow = {
    id: 2,
    webContents: { mainFrame: popoutFrame },
    __sessionAccount: popoutTarget.account,
    __sessionUsername: popoutTarget.username,
    isDestroyed: () => popoutDestroyed,
  };
  const unknownFrame = { url: `${uiOrigin}/chat/unknown` };
  const unknownWebContents = { mainFrame: unknownFrame };

  let currentAccount = activeAccount;
  let currentChat = { ...activeChat };
  let appLocked = false;
  let onFetch = null;
  let onSaveDialog = null;

  const defaultFetch = async (url, init) => {
    fetchedUrls.push(url);
    if (onFetch) await onFetch(url, init);
    if (fetchImpl) return fetchImpl(url, init);
    return {
      ok: true,
      status: 200,
      url,
      headers: new Map(),
      async arrayBuffer() {
        return Uint8Array.from(Buffer.from('fetched-image-bytes')).buffer;
      },
    };
  };

  const dialog = {
    async showOpenDialog(parent, options) {
      f.dialogCalls.push({ kind: 'open', parent, options });
      return { canceled: true, filePaths: [] };
    },
    async showSaveDialog(parent, options) {
      f.dialogCalls.push({ kind: 'save', parent, options });
      if (onSaveDialog) await onSaveDialog(parent, options);
      return { canceled: false, filePath: f.defaultSaveTarget };
    },
  };

  const context = {
    URL,
    Buffer,
    ipcMain: { handle: (channel, fn) => handlers.set(channel, fn), on() {} },
    mainWindow,
    windowManager: {
      getPopoutWindows: () => (popoutDestroyed ? [] : [popoutWindow]),
    },
    getDesktopUiUrl: () => `${uiOrigin}/`,
    formatHostForUrl: (host) => host,
    getBackendAccessHost: () => '127.0.0.1',
    getBackendPort: () => 10392,
    resolveOutputDir: () => f.allowedRoot,
    resolveDataDir: () => f.allowedRoot,
    chatNotifications: {
      getActiveAccount: () => currentAccount,
      getActiveChat: () => currentChat,
    },
    appLock: { isLocked: () => appLocked },
    screenLocked: false,
    desktopLockEpoch: 0,
    chatMinutesScopeEpoch: 0,
    isQuitting: false,
    outputDirChangeInProgress: false,
    nativeImage: f.nativeImage,
    clipboard: f.clipboard,
    dialog,
    copyImageToClipboard: (args) => mediaActions.copyImageToClipboard({ ...args, fetchImpl: defaultFetch }),
    saveMediaAs: (args) => mediaActions.saveMediaAs({ ...args, fetchImpl: defaultFetch }),
    logMain: (message) => logs.push(message),
    renderPendingChatMinutesPdf() {},
    cancelPendingChatMinutesPdf() {},
  };

  vm.createContext(context);
  vm.runInContext(
    mainSection('function isTrustedDesktopFrame(', 'async function getBackendDiagnostics(')
      + mainSection('function registerWindowIpc()', 'function chatMinutesAccess(')
      + mainSection('function registerOrdinaryWindowIpc(', 'async function ensureBackendReadyWithFallback('),
    context
  );
  context.registerChatNotificationIpc = () => {};
  context.registerDiagnosticsIpc = () => {};
  context.registerWindowIpc();
  context.registerOrdinaryWindowIpc({
    handle: (channel, fn) => rawHandlers.set(channel, fn),
    on() {},
  });

  const mainEvent = { sender: mainWindow.webContents, senderFrame: mainFrame };
  const popoutEvent = { sender: popoutWindow.webContents, senderFrame: popoutFrame };
  const unknownEvent = { sender: unknownWebContents, senderFrame: unknownFrame };

  return {
    f,
    context,
    logs,
    fetchedUrls,
    mainWindow,
    popoutWindow,
    mainFrame,
    popoutFrame,
    mainEvent,
    popoutEvent,
    unknownEvent,
    copyImage: (event, options) => handlers.get('media:copyImage')(event, options),
    saveAs: (event, options) => handlers.get('media:saveAs')(event, options),
    rawCopyImage: (event, options) => rawHandlers.get('media:copyImage')(event, options),
    rawSaveAs: (event, options) => rawHandlers.get('media:saveAs')(event, options),
    setActiveAccount(next) { currentAccount = next; },
    setActiveChat(next) { currentChat = { ...next }; },
    setAppLocked(next) { appLocked = next; },
    setPopoutDestroyed(next) { popoutDestroyed = next; },
    setOnFetch(fn) { onFetch = fn; },
    setOnSaveDialog(fn) { onSaveDialog = fn; },
  };
}

test('main IPC media:copyImage and media:saveAs succeed for main window and anchor dialogs on mainWindow', async (t) => {
  const h = createMainMediaIpcHarness(t);
  const localFile = h.f.writeFile(h.f.allowedRoot, 'main-pic.png', 'main-file-bytes');

  const copyRes = await h.copyImage(h.mainEvent, {
    sourceUrl: '/api/chat/media/image?account=acc1&md5=m1',
  });
  assert.equal(copyRes.ok, true);
  assert.equal(h.f.clipboardWrites.length, 1);

  const copyScoped = await h.copyImage(h.mainEvent, {
    bytes: Uint8Array.from(Buffer.from('scoped-main')).buffer,
    imageScope: { account: 'acc1', username: 'main-peer' },
  });
  assert.equal(copyScoped.ok, true);
  assert.equal(h.f.clipboardWrites.length, 2);

  const copyPath = await h.copyImage(h.mainEvent, { sourcePath: localFile });
  assert.equal(copyPath.ok, true);
  assert.equal(h.f.clipboardWrites.length, 3);

  const saveRes = await h.saveAs(h.mainEvent, {
    bytes: Uint8Array.from(Buffer.from('main-save-bytes')).buffer,
    kind: 'image',
    defaultFileName: 'main.png',
    imageScope: { account: 'acc1', username: 'main-peer' },
  });
  assert.equal(saveRes.ok, true);
  assert.equal(h.f.dialogCalls.at(-1).parent, h.mainWindow);
  assert.equal(fs.readFileSync(h.f.defaultSaveTarget, 'utf8'), 'main-save-bytes');

  // Mismatched main-window scope or mid-flight chat switch must reject
  await assert.rejects(
    h.copyImage(h.mainEvent, {
      bytes: Uint8Array.from(Buffer.from('wrong-chat')).buffer,
      imageScope: { account: 'acc1', username: 'other-peer' },
    }),
    /账号、会话或资料已变化/
  );
  h.setOnFetch(() => { h.context.chatMinutesScopeEpoch += 1; });
  await assert.rejects(
    h.copyImage(h.mainEvent, {
      sourceUrl: '/api/chat/media/image?account=acc1&md5=m2&username=main-peer',
      account: 'acc1',
      username: 'main-peer',
    }),
    /账号、会话或资料已变化/
  );
  assert.equal(h.f.clipboardWrites.length, 3);
});

test('main IPC media:copyImage and media:saveAs succeed for a valid popout window and anchor save dialogs on the popout', async (t) => {
  const bytes = Buffer.from('verified-popout-file-bytes');
  const digest = require('node:crypto').createHash('md5').update(bytes).digest('hex');
  const ref = { account: 'acc1', username: 'group@chatroom', anchor: 'message_0:Msg_g:7', version: 'v1' };
  let verifiedLocal = true;
  const h = createMainMediaIpcHarness(t, {
    fetchImpl: async (url) => {
      const parsed = new URL(url);
      if (parsed.pathname === '/api/attachments/file-check') {
        return Response.json({ ...ref, digest, name: 'spec.txt', size: bytes.length, local: verifiedLocal });
      }
      if (parsed.pathname === '/api/attachments/content') {
        return new Response(bytes);
      }
      return {
        ok: true,
        status: 200,
        url,
        headers: new Map(),
        async arrayBuffer() {
          return Uint8Array.from(Buffer.from('popout-image-bytes')).buffer;
        },
      };
    },
  });

  // Main window switching active chat must NOT block popout media actions for the pinned session
  h.context.chatMinutesScopeEpoch += 3;

  // 1) Popout copyImage via scoped /api/ URL (URL-encoded @chatroom)
  const copyUrlRes = await h.copyImage(h.popoutEvent, {
    sourceUrl: '/api/chat/media/image?account=acc1&md5=abc&username=group%40chatroom',
  });
  assert.equal(copyUrlRes.ok, true);
  assert.equal(copyUrlRes.bytes, 'popout-image-bytes'.length);

  // 2) Popout copyImage via bytes + explicit imageScope and top-level { account, username }
  const copyScopeRes = await h.copyImage(h.popoutEvent, {
    bytes: Uint8Array.from(Buffer.from('popout-bytes-1')).buffer,
    imageScope: { account: 'acc1', username: 'group@chatroom' },
  });
  assert.equal(copyScopeRes.ok, true);

  const copyTopLevelScopeRes = await h.copyImage(h.popoutEvent, {
    bytes: Uint8Array.from(Buffer.from('popout-bytes-2')).buffer,
    account: 'acc1',
    username: 'group@chatroom',
  });
  assert.equal(copyTopLevelScopeRes.ok, true);

  // 3) Popout copyImage via lightbox blob bytes (no explicit scope field)
  const copyLightboxRes = await h.copyImage(h.popoutEvent, {
    bytes: Uint8Array.from(Buffer.from('popout-lightbox')).buffer,
  });
  assert.equal(copyLightboxRes.ok, true);
  assert.equal(h.f.clipboardWrites.length, 4);

  // 4) Popout saveAs via lightbox imageScope anchors dialog on popoutWindow
  const saveImgRes = await h.saveAs(h.popoutEvent, {
    bytes: Uint8Array.from(Buffer.from('popout-saved-img')).buffer,
    kind: 'image',
    defaultFileName: 'popout.png',
    imageScope: { account: 'acc1', username: 'group@chatroom' },
  });
  assert.equal(saveImgRes.ok, true);
  assert.equal(h.f.dialogCalls.at(-1).parent, h.popoutWindow);
  assert.equal(fs.readFileSync(h.f.defaultSaveTarget, 'utf8'), 'popout-saved-img');

  // 5) Popout saveAs via matching /api/ sourceUrl anchors dialog on popoutWindow
  const saveUrlRes = await h.saveAs(h.popoutEvent, {
    sourceUrl: '/api/chat/media/image?account=acc1&md5=abc&username=group%40chatroom',
    kind: 'image',
    defaultFileName: 'popout-url.png',
  });
  assert.equal(saveUrlRes.ok, true);
  assert.equal(h.f.dialogCalls.at(-1).parent, h.popoutWindow);
  assert.equal(fs.readFileSync(h.f.defaultSaveTarget, 'utf8'), 'popout-image-bytes');

  // 6) Popout saveAs via verifiedFile anchors dialog on popoutWindow (both local and non-local open dialog)
  const saveVerifiedRes = await h.saveAs(h.popoutEvent, {
    kind: 'file',
    verifiedFile: ref,
  });
  assert.equal(saveVerifiedRes.ok, true);
  assert.equal(saveVerifiedRes.verified, true);
  assert.equal(h.f.dialogCalls.at(-1).parent, h.popoutWindow);
  assert.deepEqual(fs.readFileSync(h.f.defaultSaveTarget), bytes);

  verifiedLocal = false;
  const nonLocalRes = await h.saveAs(h.popoutEvent, {
    kind: 'file',
    verifiedFile: ref,
  });
  assert.deepEqual(nonLocalRes, { ok: false, canceled: true });
  assert.equal(h.f.dialogCalls.at(-1).kind, 'open');
  assert.equal(h.f.dialogCalls.at(-1).parent, h.popoutWindow);
});

test('main IPC rejects spoofed cross-session popout requests for both media:copyImage and media:saveAs', async (t) => {
  const h = createMainMediaIpcHarness(t, {
    fetchImpl: async (url) => ({
      ok: true,
      status: 200,
      url: 'http://127.0.0.1:10392/api/chat/media/image?account=acc2&username=victim&md5=secret',
      headers: new Map(),
      async arrayBuffer() {
        return Uint8Array.from(Buffer.from('redirected-secret')).buffer;
      },
    }),
  });
  const localFile = h.f.writeFile(h.f.allowedRoot, 'other-account.png', 'secret-local');
  const rawBytes = () => Uint8Array.from(Buffer.from('ok-image')).buffer;

  const spoofedPayloads = [
    // Mismatched account / username in imageScope
    { bytes: rawBytes(), imageScope: { account: 'acc2', username: 'group@chatroom' } },
    { bytes: rawBytes(), imageScope: { account: 'acc1', username: 'other-user' } },
    // Mismatched account / username in top-level options (or partial scope)
    { bytes: rawBytes(), account: 'acc2', username: 'group@chatroom' },
    { bytes: rawBytes(), account: 'acc1', username: 'other-user' },
    { bytes: rawBytes(), account: 'acc1' },
    // Mismatched account / username / missing username / param pollution in backend /api/ sourceUrl
    { sourceUrl: '/api/chat/media/image?account=acc2&username=group%40chatroom&md5=1' },
    { sourceUrl: '/api/chat/media/image?account=acc1&username=other-user&md5=1' },
    { sourceUrl: '/api/chat/media/image?account=acc1&md5=1' },
    { sourceUrl: '/api/chat/media/image?account=acc1&account=acc2&username=group%40chatroom&md5=1' },
    { sourceUrl: 'http://127.0.0.1:10392/api/chat/media/image?account=acc1&username=other-user&md5=1' },
    { sourceUrl: 'http://localhost:10392/api/chat/media/image?account=acc1&username=group%40chatroom&md5=1' },
    { sourceUrl: '/api/../secret?account=acc1&username=group%40chatroom' },
    // Arbitrary sourcePath is forbidden from popout windows
    { sourcePath: localFile },
  ];

  for (const payload of spoofedPayloads) {
    await assert.rejects(h.copyImage(h.popoutEvent, payload), /账号、会话或资料已变化|不支持按本地路径|仅允许访问本机 \/api\//);
    await assert.rejects(h.saveAs(h.popoutEvent, { ...payload, kind: 'image' }), /账号、会话或资料已变化|不支持按本地路径|仅允许访问本机 \/api\//);
  }
  assert.equal(h.fetchedUrls.length, 0, 'spoofed requests must fail before fetching');
  assert.equal(h.f.dialogCalls.length, 0, 'spoofed requests must fail before opening dialogs');

  // Spoofed verifiedFile cross-session in media:saveAs
  await assert.rejects(
    h.saveAs(h.popoutEvent, {
      kind: 'file',
      verifiedFile: { account: 'acc1', username: 'other-user', anchor: 'm:1:1', version: 'v1' },
    }),
    /账号、会话或资料已变化/
  );
  await assert.rejects(
    h.saveAs(h.popoutEvent, {
      kind: 'file',
      verifiedFile: { account: 'acc2', username: 'group@chatroom', anchor: 'm:1:1', version: 'v1' },
    }),
    /账号、会话或资料已变化/
  );

  // External URL redirecting to another session's backend /api/ URL must be blocked before writing
  await assert.rejects(
    h.copyImage(h.popoutEvent, { sourceUrl: 'https://cdn.example/redirect.png' }),
    /账号、会话或资料已变化/
  );
  await assert.rejects(
    h.saveAs(h.popoutEvent, { sourceUrl: 'https://cdn.example/redirect.png', kind: 'image' }),
    /账号、会话或资料已变化/
  );

  // Active account switched away from the popout's pinned account must block popout actions
  h.setActiveAccount('acc2');
  await assert.rejects(h.copyImage(h.popoutEvent, { bytes: rawBytes() }), /账号、会话或资料已变化/);
  await assert.rejects(h.saveAs(h.popoutEvent, { bytes: rawBytes(), kind: 'image' }), /账号、会话或资料已变化/);
  h.setActiveAccount('acc1');

  // Popout frame navigated to another session pathname must be rejected
  h.popoutFrame.url = 'http://127.0.0.1:10392/chat/other-user?popout=1&account=acc1';
  assert.throws(() => h.copyImage(h.popoutEvent, { bytes: rawBytes() }), /受信任/);
  assert.throws(() => h.saveAs(h.popoutEvent, { bytes: rawBytes(), kind: 'image' }), /受信任/);

  assert.equal(h.f.clipboardWrites.length, 0);
  assert.equal(fs.existsSync(h.f.defaultSaveTarget), false);
});

test('main IPC rejects unknown webContents, untrusted frames, and lock-screen states (entry and mid-flight)', async (t) => {
  const h = createMainMediaIpcHarness(t);
  const rawBytes = () => Uint8Array.from(Buffer.from('locked-check')).buffer;

  // Unknown webContents & untrusted subframe / origin
  for (const badEvent of [
    h.unknownEvent,
    { sender: h.mainWindow.webContents, senderFrame: { url: h.mainFrame.url } },
    { sender: h.popoutWindow.webContents, senderFrame: { url: h.popoutFrame.url } },
    { sender: {}, senderFrame: h.mainFrame },
  ]) {
    assert.throws(() => h.copyImage(badEvent, { bytes: rawBytes() }), /受信任/);
    assert.throws(() => h.saveAs(badEvent, { bytes: rawBytes(), kind: 'image' }), /受信任/);
    await assert.rejects(h.rawCopyImage(badEvent, { bytes: rawBytes() }), /桌面聊天窗口/);
    await assert.rejects(h.rawSaveAs(badEvent, { bytes: rawBytes(), kind: 'image' }), /桌面聊天窗口/);
    assert.throws(() => h.context.requireChatToolWindow(badEvent), /桌面聊天窗口/);
  }

  // Screen lock rejects both main and popout windows
  h.context.screenLocked = true;
  for (const ev of [h.mainEvent, h.popoutEvent]) {
    assert.throws(() => h.copyImage(ev, { bytes: rawBytes() }), /已锁定/);
    assert.throws(() => h.saveAs(ev, { bytes: rawBytes(), kind: 'image' }), /已锁定/);
    assert.throws(() => h.context.requireChatToolWindow(ev), /已解锁/);
  }
  h.context.screenLocked = false;

  // App lock rejects both main and popout windows
  h.setAppLocked(true);
  for (const ev of [h.mainEvent, h.popoutEvent]) {
    assert.throws(() => h.copyImage(ev, { bytes: rawBytes() }), /已锁定/);
    assert.throws(() => h.saveAs(ev, { bytes: rawBytes(), kind: 'image' }), /已锁定/);
    assert.throws(() => h.context.requireChatToolWindow(ev), /已解锁/);
  }
  h.setAppLocked(false);

  // Mid-flight lock during popout copyImage fetch must not write clipboard
  h.setOnFetch(() => {
    h.context.desktopLockEpoch += 1;
    h.setAppLocked(true);
  });
  await assert.rejects(
    h.copyImage(h.popoutEvent, { sourceUrl: '/api/chat/media/image?account=acc1&username=group%40chatroom&md5=1' }),
    /已锁定/
  );
  h.setOnFetch(null);
  h.setAppLocked(false);

  // Mid-flight lock during popout saveAs dialog must not write target file
  h.setOnSaveDialog(() => {
    h.context.desktopLockEpoch += 1;
    h.context.screenLocked = true;
  });
  await assert.rejects(
    h.saveAs(h.popoutEvent, {
      bytes: rawBytes(),
      kind: 'image',
      imageScope: { account: 'acc1', username: 'group@chatroom' },
    }),
    /已锁定/
  );
  h.setOnSaveDialog(null);
  h.context.screenLocked = false;

  // Mid-flight popout window close during saveAs dialog must not write target file
  h.setOnSaveDialog(() => { h.setPopoutDestroyed(true); });
  await assert.rejects(
    h.saveAs(h.popoutEvent, {
      bytes: rawBytes(),
      kind: 'image',
      imageScope: { account: 'acc1', username: 'group@chatroom' },
    }),
    /已解锁|已失效|受信任/
  );

  assert.equal(h.f.clipboardWrites.length, 0);
  assert.deepEqual(fs.readdirSync(h.f.saveDir), []);
});

test('saveMediaAs 与 copyImageToClipboard 走本机 loopback /api/ 流式通道处理大于跨 IPC 上限的媒体，且拒绝超大内存回退', async (t) => {
  const f = createFixture(t);
  const limit = mediaActions.MAX_IPC_PREVIEW_BYTES;
  assert.ok(limit > 0 && limit < mediaActions.MAX_CLIPBOARD_IMAGE_BYTES);
  assert.equal(mediaActions.MAX_CLIPBOARD_IMAGE_BYTES, 50 * 1024 * 1024);

  // 1) Save a 12 MB payload (> MAX_IPC_PREVIEW_BYTES) via loopback /api/ Web ReadableStream without buffering via arrayBuffer()
  const chunkSize = 1024 * 1024;
  const totalChunks = 12;
  const totalSize = chunkSize * totalChunks;
  let streamChunksRead = 0;
  let arrayBufferCalled = false;
  const expectedHash = require('node:crypto').createHash('sha256');
  for (let i = 0; i < totalChunks; i += 1) {
    expectedHash.update(Buffer.alloc(chunkSize, i + 1));
  }
  const expectedDigest = expectedHash.digest('hex');

  const saveStreamRes = await mediaActions.saveMediaAs({
    event: f.event,
    parentWindow: f.parentWindow,
    options: {
      sourceUrl: '/api/chat/media/video?account=acc1&md5=large-stream-12m',
      kind: 'video',
      defaultFileName: 'large_12m.mp4',
    },
    dialog: f.dialog,
    backendOrigin: f.backendOrigin,
    fetchImpl: async (url) => ({
      ok: true,
      status: 200,
      url,
      headers: new Map([['content-length', String(totalSize)]]),
      body: new ReadableStream({
        pull(controller) {
          if (streamChunksRead >= totalChunks) {
            controller.close();
            return;
          }
          controller.enqueue(new Uint8Array(Buffer.alloc(chunkSize, streamChunksRead + 1)));
          streamChunksRead += 1;
        },
      }),
      async arrayBuffer() {
        arrayBufferCalled = true;
        throw new Error('streaming save must not call response.arrayBuffer()');
      },
    }),
  });

  assert.equal(saveStreamRes.ok, true);
  assert.equal(saveStreamRes.bytes, totalSize);
  assert.equal(streamChunksRead, totalChunks);
  assert.equal(arrayBufferCalled, false);
  const savedHash = require('node:crypto')
    .createHash('sha256')
    .update(fs.readFileSync(f.defaultSaveTarget))
    .digest('hex');
  assert.equal(savedHash, expectedDigest);

  // 2) Copy a 10 MB image (> MAX_IPC_PREVIEW_BYTES, <= 50 MB clipboard limit) via loopback /api/ chunked stream
  const copyChunks = 10;
  const copyBytes = copyChunks * chunkSize;
  const copyStreamRes = await mediaActions.copyImageToClipboard({
    event: f.event,
    parentWindow: f.parentWindow,
    options: { sourceUrl: '/api/chat/media/image?account=acc1&md5=large-img-10m' },
    nativeImage: f.nativeImage,
    clipboard: f.clipboard,
    backendOrigin: f.backendOrigin,
    fetchImpl: async (url) => ({
      ok: true,
      status: 200,
      url,
      headers: new Map([['content-length', String(copyBytes)]]),
      body: Readable.from(Array.from({ length: copyChunks }, () => Buffer.alloc(chunkSize, 0x42))),
      async arrayBuffer() {
        throw new Error('streaming copy must not call response.arrayBuffer() when body is a Node Readable');
      },
    }),
  });
  assert.equal(copyStreamRes.ok, true);
  assert.equal(copyStreamRes.bytes, copyBytes);
  assert.equal(f.clipboardWrites.length, 1);

  // 3) Oversized IPC bytes / dataUrl (> MAX_IPC_PREVIEW_BYTES, including 50 MB) must be rejected BEFORE dialog/clipboard
  const oversizedBytes = new Uint8Array(limit + 1).buffer;
  const dialogsBefore = f.dialogCalls.length;
  const clipsBefore = f.clipboardWrites.length;
  await assert.rejects(
    mediaActions.copyImageToClipboard({
      event: f.event,
      parentWindow: f.parentWindow,
      options: { bytes: oversizedBytes },
      nativeImage: f.nativeImage,
      clipboard: f.clipboard,
      backendOrigin: f.backendOrigin,
    }),
    /跨进程传输上限.*\/api\//
  );
  await assert.rejects(
    mediaActions.saveMediaAs({
      event: f.event,
      parentWindow: f.parentWindow,
      options: { bytes: oversizedBytes, kind: 'image', defaultFileName: 'too-big.png' },
      dialog: f.dialog,
      backendOrigin: f.backendOrigin,
    }),
    /跨进程传输上限.*\/api\//
  );

  // Oversized base64 dataUrl rejected before decoding buffer or opening save dialog
  const oversizedDataUrl = `data:image/png;base64,${'A'.repeat(Math.ceil(((limit + 3) * 4) / 3))}`;
  await assert.rejects(
    mediaActions.copyImageToClipboard({
      event: f.event,
      parentWindow: f.parentWindow,
      options: { dataUrl: oversizedDataUrl },
      nativeImage: f.nativeImage,
      clipboard: f.clipboard,
      backendOrigin: f.backendOrigin,
    }),
    /跨进程传输上限.*\/api\//
  );
  await assert.rejects(
    mediaActions.saveMediaAs({
      event: f.event,
      parentWindow: f.parentWindow,
      options: { dataUrl: oversizedDataUrl, kind: 'image' },
      dialog: f.dialog,
      backendOrigin: f.backendOrigin,
    }),
    /跨进程传输上限.*\/api\//
  );
  assert.equal(f.dialogCalls.length, dialogsBefore);
  assert.equal(f.clipboardWrites.length, clipsBefore);
});

test('loopback /api/ 流式通道严格校验 expectedImageVariant、拒绝来源冲突并保留 main/popout 作用域校验', async (t) => {
  let responseVariant = 'original';
  let bodyCanceled = false;
  const h = createMainMediaIpcHarness(t, {
    fetchImpl: async (url, init) => {
      const headers = new Map();
      if (responseVariant !== null) headers.set('X-Image-Variant', responseVariant);
      return {
        ok: true,
        status: 200,
        url,
        headers,
        body: new ReadableStream({
          start(controller) {
            controller.enqueue(new Uint8Array(Buffer.from('loopback-original-image')));
            controller.close();
          },
          cancel() {
            bodyCanceled = true;
          },
        }),
        _init: init,
      };
    },
  });
  const oversized = new Uint8Array(mediaActions.MAX_IPC_PREVIEW_BYTES + 1024).buffer;

  // 1) Matching expectedImageVariant succeeds for both copy and save via loopback /api/ stream on popout window
  const copyRes = await h.copyImage(h.popoutEvent, {
    sourceUrl: '/api/chat/media/image?account=acc1&username=group%40chatroom&md5=hd-original',
    expectedImageVariant: 'original',
    imageScope: { account: 'acc1', username: 'group@chatroom' },
  });
  assert.equal(copyRes.ok, true);
  assert.equal(copyRes.bytes, 'loopback-original-image'.length);
  assert.equal(h.fetchedUrls.at(-1), 'http://127.0.0.1:10392/api/chat/media/image?account=acc1&username=group%40chatroom&md5=hd-original');

  const saveRes = await h.saveAs(h.popoutEvent, {
    sourceUrl: '/api/chat/media/image?account=acc1&username=group%40chatroom&md5=hd-original',
    expectedImageVariant: 'original',
    imageScope: { account: 'acc1', username: 'group@chatroom' },
    kind: 'image',
    defaultFileName: 'hd.png',
  });
  assert.equal(saveRes.ok, true);
  assert.equal(fs.readFileSync(h.f.defaultSaveTarget, 'utf8'), 'loopback-original-image');
  fs.unlinkSync(h.f.defaultSaveTarget);

  // 2) Variant drift (e.g. expected original, backend returned thumbnail) must abort copy and save immediately
  const clipsBeforeDrift = h.f.clipboardWrites.length;
  responseVariant = 'thumbnail';
  bodyCanceled = false;
  await assert.rejects(
    h.copyImage(h.popoutEvent, {
      sourceUrl: '/api/chat/media/image?account=acc1&username=group%40chatroom&md5=hd-original',
      expectedImageVariant: 'original',
      imageScope: { account: 'acc1', username: 'group@chatroom' },
    }),
    /图片版本已变化.*original.*thumbnail/
  );
  assert.equal(bodyCanceled, true);
  assert.equal(h.f.clipboardWrites.length, clipsBeforeDrift);

  bodyCanceled = false;
  await assert.rejects(
    h.saveAs(h.popoutEvent, {
      sourceUrl: '/api/chat/media/image?account=acc1&username=group%40chatroom&md5=hd-original',
      expectedImageVariant: 'original',
      imageScope: { account: 'acc1', username: 'group@chatroom' },
      kind: 'image',
    }),
    /图片版本已变化.*original.*thumbnail/
  );
  assert.equal(bodyCanceled, true);
  assert.equal(fs.existsSync(h.f.defaultSaveTarget), false);
  assert.deepEqual(fs.readdirSync(h.f.saveDir), []);

  // Missing or unknown X-Image-Variant response header must also abort
  responseVariant = null;
  await assert.rejects(
    h.copyImage(h.popoutEvent, {
      sourceUrl: '/api/chat/media/image?account=acc1&username=group%40chatroom&md5=hd-original',
      expectedImageVariant: 'original',
      imageScope: { account: 'acc1', username: 'group@chatroom' },
    }),
    /图片版本元数据缺失或无效/
  );
  responseVariant = 'original';

  // Invalid expectedImageVariant or non-sourceUrl pairing rejects before dialog/fetch
  const dialogsBeforeInvalid = h.f.dialogCalls.length;
  const fetchesBeforeInvalid = h.fetchedUrls.length;
  await assert.rejects(
    h.saveAs(h.mainEvent, {
      sourceUrl: '/api/chat/media/image?account=acc1&username=main-peer&md5=1',
      expectedImageVariant: 'bogus',
      kind: 'image',
    }),
    /图片版本校验参数无效/
  );
  await assert.rejects(
    h.saveAs(h.mainEvent, {
      bytes: Uint8Array.from(Buffer.from('small')).buffer,
      expectedImageVariant: 'original',
      kind: 'image',
    }),
    /expectedImageVariant 仅适用于 URL 流式读取/
  );
  assert.equal(h.f.dialogCalls.length, dialogsBeforeInvalid);
  assert.equal(h.fetchedUrls.length, fetchesBeforeInvalid);

  // 3) Strict single-source conflict rejection restored: sourceUrl + bytes ALWAYS rejects (even for loopback /api/)
  await assert.rejects(
    h.copyImage(h.mainEvent, {
      sourceUrl: '/api/chat/media/image?account=acc1&username=main-peer&md5=conflict',
      bytes: Uint8Array.from(Buffer.from('small-ok')).buffer,
    }),
    /媒体来源参数冲突/
  );
  await assert.rejects(
    h.saveAs(h.mainEvent, {
      sourceUrl: '/api/chat/media/image?account=acc1&username=main-peer&md5=conflict',
      bytes: Uint8Array.from(Buffer.from('small-ok')).buffer,
      kind: 'image',
    }),
    /媒体来源参数冲突/
  );

  // 4) Oversized bytes (> 8 MB) without loopback URL are rejected for both main and popout windows
  await assert.rejects(
    h.copyImage(h.mainEvent, { bytes: oversized }),
    /跨进程传输上限.*\/api\//
  );
  await assert.rejects(
    h.saveAs(h.popoutEvent, { bytes: oversized, kind: 'image', imageScope: { account: 'acc1', username: 'group@chatroom' } }),
    /跨进程传输上限.*\/api\//
  );

  // 5) Cross-session loopback URL and unauthorized sender are still rejected
  await assert.rejects(
    h.copyImage(h.popoutEvent, {
      sourceUrl: '/api/chat/media/image?account=acc1&username=victim-peer&md5=spoof',
      expectedImageVariant: 'original',
    }),
    /账号、会话或资料已变化/
  );
  assert.throws(
    () => h.copyImage(h.unknownEvent, {
      sourceUrl: '/api/chat/media/image?account=acc1&md5=unauth',
      expectedImageVariant: 'original',
    }),
    /受信任/
  );
});
