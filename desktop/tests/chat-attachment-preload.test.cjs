const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { EventEmitter } = require('node:events');

function preloadApi(argv = []) {
  let api;
  const calls = [];
  const ipc = new EventEmitter();
  const diskFile = new File(['disk'], '报告.pdf');
  const context = {
    process: { platform: 'win32', argv },
    require: () => ({
      contextBridge: { exposeInMainWorld(_name, exposed) { api = exposed; } },
      ipcRenderer: { on: ipc.on.bind(ipc), send() {}, async invoke(channel, entries) {
        calls.push({ channel, entries });
        return { canceled: false, attachments: [] };
      } },
      webUtils: { getPathForFile(file) {
        if (!(file instanceof File)) throw new TypeError('Expected a File');
        return file === diskFile ? 'C:\\报告.pdf' : '';
      } },
    }),
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../src/preload.cjs'), 'utf8'), context);
  return { api, calls, diskFile, ipc };
}

for (const [channel, subscribe] of [['app:backend-changing', 'onBackendChanging'], ['app:lock-changed', 'onAppLockChanged']]) {
  test(`${channel} reaches a late-mounted chat in both window types`, () => {
    for (const argv of [[], ['--xwechat-session-window']]) {
      const { api, ipc } = preloadApi(argv);
      ipc.emit(channel, {}, true);
      const states = [];
      const remove = api[subscribe](active => states.push(active));
      assert.throws(() => ipc.emit(channel, {}, 'not-a-boolean'), /Invalid/);
      ipc.emit(channel, {}, false);
      remove();
      ipc.emit(channel, {}, true);
      assert.deepEqual(states, [true, false]);
    }
  });
}

test('a failing consumer cannot prevent the remaining lock subscribers from suspending', () => {
  const { api, ipc } = preloadApi([]);
  const values = [];
  api.onAppLockChanged(active => { if (active) throw new Error('listener failure'); });
  api.onAppLockChanged(active => values.push(active));
  assert.throws(() => ipc.emit('app:lock-changed', {}, true), /listener/);
  assert.deepEqual(values, [false, true]);
});

test('a session preload exposes a fixed target and chat tools but no main-window administration', async () => {
  const { api, calls } = preloadApi(['--xwechat-session-window']);
  assert.equal(api.isSessionWindow, true);
  await api.getSessionWindowContext();
  assert.equal(calls[0].channel, 'window:getSessionContext');
  assert.equal(typeof api.importChatAttachments, 'function');
  assert.equal(typeof api.copyImageToClipboard, 'function');
  assert.equal(typeof api.saveMediaAs, 'function');
  const copyPayload = { sourceUrl: '/api/chat/media/image?account=a&username=u&md5=1' };
  const savePayload = { sourceUrl: '/api/chat/media/video?account=a&username=u&md5=2', kind: 'video', defaultFileName: 'clip.mp4' };
  await api.copyImageToClipboard(copyPayload);
  await api.saveMediaAs(savePayload);
  assert.deepEqual(calls.slice(1), [
    { channel: 'media:copyImage', entries: copyPayload },
    { channel: 'media:saveAs', entries: savePayload },
  ]);
  for (const name of ['setActiveAccount', 'openSessionChatWindow', 'setBackendPort', 'setOutputDir', 'appLock',
    'renderChatMinutesPdf', 'cancelChatMinutesPdf', 'openChatMinutes', 'getNotificationSettings',
    'setNotificationSettings', 'previewNotificationKeywords', 'sendTestNotification', 'setGlobalHotkey', 'openAppLockSettings']) {
    assert.equal(api[name], undefined, name);
  }
});

test('main preload delegates cancellation to its fixed narrow IPC', async () => {
  const { api, calls } = preloadApi();
  const payload = { account: 'fixture', id: 'c'.repeat(32) };
  await api.cancelChatMinutesPdf(payload);
  assert.deepEqual(calls, [{ channel: 'chat:cancelMinutesPdf', entries: payload }]);
});

test('preload 接受 File 数组，磁盘文件传原生路径，虚拟截图传真实字节而非 DOM File', async () => {
  const { api, calls, diskFile } = preloadApi();
  assert.equal(typeof api.importChatAttachments, 'function');
  const screenshot = new File(['screenshot'], '截图.png', { type: 'image/png' });
  await api.importChatAttachments([diskFile, screenshot]);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].channel, 'chat:importAttachments');
  assert.equal(calls[0].entries[0].path, 'C:\\报告.pdf');
  assert.equal(calls[0].entries[1].name, '截图.png');
  assert.equal(Buffer.from(calls[0].entries[1].bytes).toString(), 'screenshot');
  assert.equal(calls[0].entries[1] instanceof File, false);
});

test('preload 拒绝伪造 File，不调用 IPC 或将异常伪装为空附件', async () => {
  const { api, calls } = preloadApi();
  assert.equal(typeof api.importChatAttachments, 'function');
  await assert.rejects(api.importChatAttachments([{ name: 'fake.png', path: 'C:\\secret.png' }]), /Expected a File/);
  assert.equal(calls.length, 0);
});
