const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const vm = require('node:vm');
const { asMinutesHtml, asReportHtml, exportReportPdf, openMinutesArtifact, renderMinutesPdf } = require('../src/chat-minutes.cjs');

const account = 'wxid_minutes_fixture';
const id = 'a'.repeat(32);
const pdf = Buffer.from('%PDF-1.7\nisolated test bytes');
const docxSignature = Buffer.from('PK\x03\x04isolated test bytes', 'binary');
const document = {
  title: '中文聊天纪要',
  scope: '最近 2 条消息',
  overview: '输入字面文本 <img src="https://invalid.example/私密"> & 不加载。',
  sections: [{ title: '下一步', points: [{ text: '按计划继续。', sources: ['消息 1：我', '消息 2：对方'] }] }],
};

function fixture(t) {
  const outputDir = fs.mkdtempSync(path.join(os.tmpdir(), 'xwechat-minutes-test-'));
  const dbAccount = path.join(outputDir, 'databases', account);
  const directory = path.join(outputDir, 'exports', account, 'minutes');
  fs.mkdirSync(dbAccount, { recursive: true });
  t.after(() => fs.rmSync(outputDir, { recursive: true, force: true }));
  return { outputDir, dbAccount, directory };
}

function printer({ print = () => pdf, load = () => {}, inspect = () => {} } = {}) {
  const windows = [];
  class BrowserWindow {
    constructor(options) {
      this.options = options;
      this.destroyed = false;
      this.webContents = {
        session: { webRequest: { onBeforeRequest: (filter, block) => { Object.assign(this, { filter, block }); } } },
        setWindowOpenHandler: handler => { this.windowHandler = handler; },
        on: (name, handler) => { if (name === 'will-navigate') this.navigationHandler = handler; },
        printToPDF: async options => { inspect(this, options); return print(); },
      };
      windows.push(this);
    }
    isDestroyed() { return this.destroyed; }
    destroy() { this.destroyed = true; }
    async loadURL(url) { this.url = url; return load(); }
  }
  return { BrowserWindow, windows };
}

test('typed document uses literal text and an offline style, and rejects added markup fields', () => {
  const html = asMinutesHtml(document);
  assert.match(html, /中文聊天纪要/u);
  assert.match(html, /&lt;img src=&quot;https:\/\/invalid\.example\/私密&quot;&gt; &amp;/u);
  assert.doesNotMatch(html, /<img|<script|<a /u);
  assert.match(html, /default-src 'none'/u);
  assert.match(html, /@page\{size:A4/u);
  assert.throws(() => asMinutesHtml({ ...document, html: '<script />' }), /结构/u);
  assert.throws(() => asMinutesHtml({ ...document, sections: [{ title: '要点', points: [{ text: 'x', sources: [] }] }] }), /来源/u);
});

test('uses a hidden sandboxed renderer, denies navigation/network, and exclusively publishes the PDF', async t => {
  const { outputDir, directory } = fixture(t);
  const { BrowserWindow, windows } = printer({
    inspect(win, options) {
      assert.deepEqual(options, { pageSize: 'A4', preferCSSPageSize: true, generateTaggedPDF: true });
      assert.equal(win.options.show, false);
      assert.deepEqual(win.options.webPreferences, {
        javascript: false, nodeIntegration: false, sandbox: true, contextIsolation: true, partition: 'chat-minutes',
      });
      assert.equal(win.windowHandler().action, 'deny');
      assert.deepEqual(win.filter, { urls: ['<all_urls>'] });
      let cancelled = false;
      win.block({ url: 'https://invalid.example/' }, result => { cancelled = result.cancel; });
      assert.equal(cancelled, true);
      win.block({ url: 'file:///secret.xml' }, result => { cancelled = result.cancel; });
      assert.equal(cancelled, true);
      win.block({ url: 'data:text/html;charset=UTF-8base64,' }, result => { cancelled = result.cancel; });
      assert.equal(cancelled, false);
      let navigated = true;
      win.navigationHandler({ preventDefault: () => { navigated = false; } });
      assert.equal(navigated, false);
      assert.ok(win.url.startsWith('data:text/html;charset=UTF-8;base64,'));
      assert.match(Buffer.from(win.url.split(',')[1], 'base64').toString(), /中文聊天纪要/u);
    },
  });
  const options = { BrowserWindow, outputDir, account, id, document, authorizeCommit() {} };
  assert.deepEqual(await renderMinutesPdf(options), { filename: id + '.pdf' });
  assert.deepEqual(fs.readFileSync(path.join(directory, id + '.pdf')), pdf);
  fs.writeFileSync(path.join(directory, id + '.pdf'), 'keep first file');
  await assert.rejects(renderMinutesPdf(options), /原文件未改动/u);
  assert.equal(fs.readFileSync(path.join(directory, id + '.pdf'), 'utf8'), 'keep first file');
  assert.deepEqual(fs.readdirSync(directory), [id + '.pdf']);
  assert.equal(windows.length, 2);
  assert.ok(windows.every(win => win.destroyed));
});

test('revocation after rendering and load failure destroy the renderer and write nothing', async t => {
  const { outputDir, directory } = fixture(t);
  let revoked = false;
  const printer1 = printer({ print: () => { revoked = true; return pdf; } });
  await assert.rejects(renderMinutesPdf({
    BrowserWindow: printer1.BrowserWindow, outputDir, account, id, document,
    authorizeCommit() { if (revoked) throw new Error('epoch revoked'); },
  }), /epoch revoked/u);
  const printer2 = printer({ load: () => { throw new Error('renderer load failed'); } });
  await assert.rejects(renderMinutesPdf({
    BrowserWindow: printer2.BrowserWindow, outputDir, account, id, document, authorizeCommit() {},
  }), /renderer load failed/u);
  assert.ok([printer1.windows[0], printer2.windows[0]].every(win => win.destroyed));
  assert.equal(fs.existsSync(directory), false);
});

test('rejects changed account ownership, unknown accounts, traversal, and junction targets', async t => {
  const { outputDir, dbAccount } = fixture(t);
  const { BrowserWindow, windows } = printer({
    print() {
      fs.renameSync(dbAccount, dbAccount + '-renamed');
      fs.mkdirSync(dbAccount);
      return pdf;
    },
  });
  const options = { BrowserWindow, outputDir, account, id, document, authorizeCommit() {} };
  await assert.rejects(renderMinutesPdf({ ...options, id: '../' + id }), /编号/u);
  await assert.rejects(renderMinutesPdf({ ...options, account: account.toUpperCase() }), /准确账号/u);
  assert.equal(windows.length, 0);
  await assert.rejects(renderMinutesPdf(options), /账号目录已变更/u);
  assert.ok(windows[0].destroyed);
  assert.equal(fs.existsSync(path.join(outputDir, 'exports')), false);

  const unrelated = path.join(outputDir, 'unrelated');
  fs.mkdirSync(unrelated);
  fs.symlinkSync(unrelated, path.join(outputDir, 'exports'), process.platform === 'win32' ? 'junction' : 'dir');
  await assert.rejects(renderMinutesPdf({ ...options, BrowserWindow: printer().BrowserWindow }), /链接/u);
  assert.deepEqual(fs.readdirSync(unrelated), []);
});

test('native open accepts only the managed filename with a matching signature, and rechecks access', async t => {
  const { outputDir, directory } = fixture(t);
  fs.mkdirSync(directory, { recursive: true });
  const filename = path.join(directory, id + '.docx');
  fs.writeFileSync(filename, docxSignature);
  let requested = [];
  const shell = { async openPath(target) { requested.push(target); return ''; } };
  const options = { shell, outputDir, account, id, format: 'docx', authorizeCommit() {} };
  assert.equal(await openMinutesArtifact(options), true);
  assert.deepEqual(requested, [filename]);
  await assert.rejects(openMinutesArtifact({ ...options, format: 'cmd' }), /格式/u);
  await assert.rejects(openMinutesArtifact({ ...options, shell: { openPath: async () => 'no file handler' } }), /no file handler/u);
  requested = [];
  let checks = 0;
  await assert.rejects(openMinutesArtifact({ ...options,
    authorizeCommit() { if (++checks > 1) throw new Error('epoch revoked'); },
  }), /epoch revoked/u);
  assert.deepEqual(requested, []);
  fs.writeFileSync(filename, pdf);
  await assert.rejects(openMinutesArtifact(options), /内容与所选格式/u);
  const outer = path.join(outputDir, 'outside.docx');
  fs.writeFileSync(outer, docxSignature);
  fs.unlinkSync(filename);
  fs.linkSync(outer, filename);
  await assert.rejects(openMinutesArtifact(options), /普通文件/u);
  assert.deepEqual(requested, []);
});

test('main scope authorization detects ABA account switching, app lock, privacy, and migration', () => {
  const source = fs.readFileSync(path.join(__dirname, '../src/main.cjs'), 'utf8');
  const first = source.indexOf('function chatMinutesAccess(');
  const last = source.indexOf('function registerOrdinaryWindowIpc(', first);
  assert.ok(first > 0 && last > first);
  const context = {
    desktopLockEpoch: 0, chatMinutesScopeEpoch: 0, mainWindow: {}, isTrustedDesktopFrame: event => event.trusted,
    screenLocked: false, privacyModeEnabled: false, isQuitting: false, outputDirChangeInProgress: false,
    resolveOutputDir: () => '/fixture/out', loadDesktopSettings: () => ({ pendingOutputDir: null }),
    chatNotifications: { getActiveAccount: () => account },
    requireCurrentDesktopAccess(epoch) { if (epoch !== context.desktopLockEpoch) throw new Error('old lock epoch'); },
  };
  vm.createContext(context);
  vm.runInContext(source.slice(first, last), context);
  const start = () => context.chatMinutesAccess({ trusted: true }, account).authorizeCommit;
  assert.throws(() => context.chatMinutesAccess({ trusted: false }, account), /失效/u);
  const oldAccount = start();
  context.chatMinutesScopeEpoch += 2;
  assert.throws(oldAccount, /账号重新发起/u);
  const oldLock = start();
  context.desktopLockEpoch++;
  assert.throws(oldLock, /old lock epoch/u);
  context.privacyModeEnabled = true;
  assert.throws(start, /隐私模式/u);
  context.privacyModeEnabled = false;
  const oldOutput = start();
  context.outputDirChangeInProgress = true;
  assert.throws(oldOutput, /迁移/u);
});

test('cancellation only fences matching pending PDF work before publication', async () => {
  const source = fs.readFileSync(path.join(__dirname, '../src/main.cjs'), 'utf8');
  const first = source.indexOf('async function renderPendingChatMinutesPdf(');
  const last = source.indexOf('function registerOrdinaryWindowIpc(', first);
  assert.ok(first > 0 && last > first);
  const pendingChatMinutesPdfs = new Map();
  const event = { senderFrame: {} };
  const payload = { account, id, document };
  const identity = { account, id };
  let checkpoints;
  let resume;
  const context = {
    pendingChatMinutesPdfs, BrowserWindow: {},
    chatMinutesAccess: () => ({ outputDir: '/test/out', authorizeCommit() {} }),
    renderMinutesPdf(options) {
      checkpoints = options;
      return new Promise(resolve => { resume = resolve; });
    },
  };
  vm.createContext(context);
  vm.runInContext(source.slice(first, last), context);
  const render = () => context.renderPendingChatMinutesPdf(event, payload);
  const cancel = (sender = event, target = identity) => context.cancelPendingChatMinutesPdf(sender, target);
  assert.equal(cancel(), false);
  const old = render();
  assert.equal(cancel({ senderFrame: {} }), false);
  assert.equal(cancel(event, { account: 'other', id }), false);
  assert.equal(cancel(event, { account, id: 'b'.repeat(32) }), false);
  await assert.rejects(render(), /正在生成/u);
  assert.equal(cancel(), true);
  assert.equal(cancel(), false);
  assert.throws(() => checkpoints.authorizeCommit(), /已取消/u);
  resume();
  await old;
  assert.equal(pendingChatMinutesPdfs.size, 0);

  const next = render();
  assert.doesNotThrow(() => checkpoints.authorizeCommit());
  checkpoints.onPublished();
  assert.equal(cancel(), false);
  assert.doesNotThrow(() => checkpoints.authorizeCommit());
  resume({ filename: id + '.pdf' });
  assert.deepEqual(await next, { filename: id + '.pdf' });
  assert.equal(cancel(), false);
  assert.equal(pendingChatMinutesPdfs.size, 0);
});

const reportDocument = {
  title: '季度项目复盘报告',
  subtitle: 'AI 报告 · 账号：wxid_minutes_fixture · 已人工核验',
  edit_notice: '正文编辑标识：当前正文已由人工编辑，原始 AI 分析回答保留在下方「原始分析回答」章节。',
  warnings: ['部分范围仍有未读取的消息，当前回答仅依据已读取资料。'],
  metadata: [
    { label: '查询范围', value: '2 个聊天：林舟、设计小组' },
    { label: '覆盖状态', value: '仅覆盖部分范围 · 已读取 24 条' },
  ],
  sections: [
    { title: '正文内容', body: '修订结论：确认进度，literal <img src="https://evil.example/x"> & 安全转义。' },
    { title: '原始分析回答', body: '原始回答正文。' },
  ],
  citations: [
    {
      number: 1, conversation: '林舟', sender: '林舟', time: '2026-12-10 09:00:00',
      text: '第一条原文引用', anchor: 'message_0:Msg_a:1', source_id: '1'.repeat(24), account,
    },
    {
      number: 2, conversation: '设计小组', sender: '陈青', time: '2026-12-10 09:10:00',
      text: '第二条原文引用', anchor: 'message_0:Msg_b:2', source_id: '2'.repeat(24), account,
    },
    {
      number: 3, conversation: '林舟', sender: '我', time: '2026-12-10 09:20:00',
      text: '第三条原文引用 <script>alert(1)</script>', anchor: 'message_0:Msg_a:3', source_id: '3'.repeat(24), account,
    },
  ],
  references: [
    { label: '外部参考', kind: '公开资料依据（待核实）', detail: 'https://example.test/ref' },
  ],
};

test('asReportHtml renders title, warnings, edit badge, 3 numbered citations with strict CSP and escaping', () => {
  const html = asReportHtml(reportDocument);
  assert.match(html, /季度项目复盘报告/u);
  assert.match(html, /当前正文已由人工编辑/u);
  assert.match(html, /部分范围仍有未读取的消息/u);
  assert.match(html, /原消息引用证据（共 3 条）/u);
  assert.match(html, /\[1\] · 林舟 · 林舟/u);
  assert.match(html, /\[2\] · 设计小组 · 陈青/u);
  assert.match(html, /\[3\] · 林舟 · 我/u);
  assert.match(html, /&lt;img src=&quot;https:\/\/evil\.example\/x&quot;&gt; &amp;/u);
  assert.match(html, /&lt;script&gt;alert\(1\)&lt;\/script&gt;/u);
  assert.doesNotMatch(html, /<img|<script|<a /u);
  assert.match(html, /default-src 'none'/u);
  assert.match(html, /@page\{size:A4/u);
  assert.match(html, /Microsoft YaHei/u);

  assert.throws(() => asReportHtml({ ...reportDocument, html: '<script />' }), /结构/u);
  assert.throws(() => asReportHtml({ ...reportDocument, title: '含非法\x00字符' }), /非法字符/u);
  assert.throws(() => asReportHtml({
    ...reportDocument,
    citations: [{ ...reportDocument.citations[0], number: 0 }],
  }), /编号/u);
});

test('exportReportPdf saves PDF via sandboxed hidden BrowserWindow, honors cancel, and fences lock revocation', async t => {
  const { outputDir } = fixture(t);
  const targetFile = path.join(outputDir, '季度项目复盘报告.pdf');
  const parentWindow = { id: 'main' };

  // 1) Happy path
  let dialogArgs = null;
  const { BrowserWindow, windows } = printer({
    inspect(win, options) {
      assert.deepEqual(options, { pageSize: 'A4', preferCSSPageSize: true, generateTaggedPDF: true });
      assert.equal(win.options.show, false);
      assert.deepEqual(win.options.webPreferences, {
        javascript: false, nodeIntegration: false, sandbox: true, contextIsolation: true, partition: 'chat-minutes',
      });
      assert.equal(win.windowHandler().action, 'deny');
      let blocked = false;
      win.block({ url: 'https://evil.example/leak' }, res => { blocked = res.cancel; });
      assert.equal(blocked, true);
      assert.ok(win.url.startsWith('data:text/html;charset=UTF-8;base64,'));
      const decoded = Buffer.from(win.url.split(',')[1], 'base64').toString('utf8');
      assert.match(decoded, /季度项目复盘报告/u);
      assert.match(decoded, /原消息引用证据（共 3 条）/u);
    },
  });
  const dialog = {
    async showSaveDialog(win, options) {
      dialogArgs = { win, options };
      return { canceled: false, filePath: targetFile };
    },
  };
  const saved = await exportReportPdf({
    BrowserWindow, dialog, parentWindow, filename: '季度项目复盘报告.pdf', document: reportDocument, authorizeCommit() {},
  });
  assert.deepEqual(saved, { ok: true, canceled: false, filename: '季度项目复盘报告.pdf', bytes: pdf.length });
  assert.equal(dialogArgs.win, parentWindow);
  assert.equal(dialogArgs.options.defaultPath, '季度项目复盘报告.pdf');
  assert.deepEqual(fs.readFileSync(targetFile), pdf);
  assert.equal(windows.length, 1);
  assert.ok(windows[0].destroyed);
  assert.equal(fs.readdirSync(outputDir).filter(name => name.endsWith('.tmp')).length, 0);

  // 2) User cancels Save Dialog -> never spawns BrowserWindow or writes
  const cancelPrinter = printer();
  const canceled = await exportReportPdf({
    BrowserWindow: cancelPrinter.BrowserWindow,
    dialog: { showSaveDialog: async () => ({ canceled: true, filePath: '' }) },
    parentWindow,
    filename: 'ignored.pdf',
    document: reportDocument,
    authorizeCommit() {},
  });
  assert.deepEqual(canceled, { ok: false, canceled: true });
  assert.equal(cancelPrinter.windows.length, 0);

  // 3) Lock revocation during printToPDF destroys hidden window and writes nothing
  const lockedTarget = path.join(outputDir, 'locked-should-not-exist.pdf');
  let locked = false;
  const lockPrinter = printer({ print: () => { locked = true; return pdf; } });
  await assert.rejects(exportReportPdf({
    BrowserWindow: lockPrinter.BrowserWindow,
    dialog: { showSaveDialog: async () => ({ canceled: false, filePath: lockedTarget }) },
    parentWindow,
    filename: 'locked.pdf',
    document: reportDocument,
    authorizeCommit() { if (locked) throw new Error('lock epoch revoked'); },
  }), /lock epoch revoked/u);
  assert.equal(lockPrinter.windows.length, 1);
  assert.ok(lockPrinter.windows[0].destroyed);
  assert.equal(fs.existsSync(lockedTarget), false);

  // 4) Non-%PDF- output fails explicitly and writes nothing
  const invalidTarget = path.join(outputDir, 'invalid-output.pdf');
  const badPrinter = printer({ print: () => Buffer.from('<html>not pdf</html>') });
  await assert.rejects(exportReportPdf({
    BrowserWindow: badPrinter.BrowserWindow,
    dialog: { showSaveDialog: async () => ({ canceled: false, filePath: invalidTarget }) },
    parentWindow,
    filename: 'bad.pdf',
    document: reportDocument,
    authorizeCommit() {},
  }), /有效的 PDF 报告/u);
  assert.ok(badPrinter.windows[0].destroyed);
  assert.equal(fs.existsSync(invalidTarget), false);
});

test('main exportPendingReportPdf enforces main window origin, lock epoch, privacy, migration, concurrency, and restored accounts', async () => {
  const source = fs.readFileSync(path.join(__dirname, '../src/main.cjs'), 'utf8');
  const first = source.indexOf('async function exportPendingReportPdf(');
  const last = source.indexOf('function registerOrdinaryWindowIpc(', first);
  assert.ok(first > 0 && last > first);

  let releaseExport;
  let capturedOptions = null;
  const context = {
    desktopLockEpoch: 0,
    chatMinutesScopeEpoch: 0,
    reportPdfExportInProgress: false,
    mainWindow: { id: 'main' },
    BrowserWindow: {},
    dialog: {},
    screenLocked: false,
    privacyModeEnabled: false,
    isQuitting: false,
    outputDirChangeInProgress: false,
    isTrustedDesktopFrame: event => Boolean(event?.trusted),
    loadDesktopSettings: () => ({ pendingOutputDir: null }),
    requireCurrentDesktopAccess(epoch) {
      if (epoch !== context.desktopLockEpoch) throw new Error('old lock epoch');
    },
    exportReportPdf(options) {
      capturedOptions = options;
      return new Promise(resolve => { releaseExport = resolve; });
    },
  };
  vm.createContext(context);
  vm.runInContext(source.slice(first, last), context);

  const trusted = { trusted: true };
  // Reject invalid payload / account / untrusted frame
  await assert.rejects(context.exportPendingReportPdf(trusted, null), /参数无效/u);
  await assert.rejects(context.exportPendingReportPdf(trusted, { account: '  ', filename: 'a.pdf', document: reportDocument }), /账号标识/u);
  await assert.rejects(context.exportPendingReportPdf({ trusted: false }, { account: 'zip-only-account', filename: 'a.pdf', document: reportDocument }), /主窗口/u);

  // Privacy mode blocks export
  context.privacyModeEnabled = true;
  await assert.rejects(context.exportPendingReportPdf(trusted, { account: 'zip-only-account', filename: 'a.pdf', document: reportDocument }), /隐私模式/u);
  context.privacyModeEnabled = false;

  // Migration blocks export
  context.outputDirChangeInProgress = true;
  await assert.rejects(context.exportPendingReportPdf(trusted, { account: 'zip-only-account', filename: 'a.pdf', document: reportDocument }), /迁移/u);
  context.outputDirChangeInProgress = false;

  // Restored-only account succeeds; concurrent re-entry rejected; lock & scope epoch revocation detected
  const inflight = context.exportPendingReportPdf(trusted, {
    account: 'zip-only-account', filename: '复盘.pdf', document: reportDocument,
  });
  await assert.rejects(context.exportPendingReportPdf(trusted, {
    account: 'zip-only-account', filename: '复盘.pdf', document: reportDocument,
  }), /正在导出 PDF/u);
  assert.doesNotThrow(() => capturedOptions.authorizeCommit());

  context.chatMinutesScopeEpoch++;
  assert.throws(() => capturedOptions.authorizeCommit(), /账号或隐私状态已变更/u);
  context.desktopLockEpoch++;
  assert.throws(() => capturedOptions.authorizeCommit(), /old lock epoch/u);

  releaseExport({ ok: true, canceled: false, filename: '复盘.pdf', bytes: 20 });
  assert.deepEqual(await inflight, { ok: true, canceled: false, filename: '复盘.pdf', bytes: 20 });
  assert.equal(context.reportPdfExportInProgress, false);

  // Verify preload exposes exportReportPdf only on main window, and main registers library:exportReportPdf outside sessionChannels
  const preloadSource = fs.readFileSync(path.join(__dirname, '../src/preload.cjs'), 'utf8');
  assert.match(preloadSource, /exportReportPdf:\s*\(payload\)\s*=>\s*ipcRenderer\.invoke\("library:exportReportPdf",\s*payload\)/u);
  const sessionBlockStart = source.indexOf('const sessionChannels = new Set([');
  const sessionBlockEnd = source.indexOf(']);', sessionBlockStart);
  assert.ok(sessionBlockStart > 0 && sessionBlockEnd > sessionBlockStart);
  assert.doesNotMatch(source.slice(sessionBlockStart, sessionBlockEnd), /library:exportReportPdf/u);
});
