const fs = require('node:fs');
const path = require('node:path');
const { randomBytes } = require('node:crypto');

const formattedTypes = new Set(['docx', 'pdf']);
const filenameFor = (id, format) => id + '.' + format;
const samePath = (first, second) => process.platform === 'win32'
  ? first.toLowerCase() === second.toLowerCase() : first === second;
const invalidAccount = /[<>:"/\\|?*\x00-\x1f\x7f]|[. ]$|^\./u;
const reserved = /^(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)/iu;

function validateIdentity(account, id, format) {
  if (typeof account !== 'string' || !account || account.length > 255 || account.trim() !== account ||
      invalidAccount.test(account) || reserved.test(account) || /\.backup-\d{8}-\d{6}(?:-\d+)?$/iu.test(account)) {
    throw new Error('纪要账号标识无效。');
  }
  if (typeof id !== 'string' || !/^[a-f0-9]{32}$/u.test(id)) throw new Error('纪要编号无效。');
  if (!formattedTypes.has(format)) throw new Error('纪要格式无效。');
}

function directories(root, segments, { create = false } = {}) {
  let current = root;
  for (const segment of segments) {
    current = path.join(current, segment);
    if (create) {
      try { fs.mkdirSync(current); } catch (error) { if (error.code !== 'EEXIST') throw error; }
    }
    const stat = fs.lstatSync(current, { bigint: true });
    if (!stat.isDirectory() || stat.isSymbolicLink() || !samePath(current, fs.realpathSync.native(current))) {
      throw new Error('纪要目录包含链接或不是普通目录。');
    }
  }
  return current;
}

function accountScope(outputDir, account) {
  if (typeof outputDir !== 'string' || !path.isAbsolute(outputDir)) throw new Error('无法定位纪要输出目录。');
  const absolute = path.resolve(outputDir);
  const drive = path.parse(absolute).root;
  const segments = path.relative(drive, absolute).split(path.sep).filter(Boolean);
  const root = directories(drive, segments);
  const databases = directories(root, ['databases']);
  if (!fs.readdirSync(databases).includes(account)) throw new Error('找不到纪要所属的准确账号目录。');
  const accountPath = directories(databases, [account]);
  const stat = fs.lstatSync(accountPath, { bigint: true });
  return { root, accountPath, dev: stat.dev, ino: stat.ino };
}

function requireSameAccount(original, current) {
  if (current.accountPath !== original.accountPath || current.dev !== original.dev || current.ino !== original.ino) {
    throw new Error('纪要所属账号目录已变更，请重新生成。');
  }
}

const escaped = value => value.replace(/[&<>"']/gu, char => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
})[char]);

function asMinutesHtml(document) {
  let chars = 0;
  let points = 0;
  const shape = (value, keys) => {
    if (!value || typeof value !== 'object' || Array.isArray(value) ||
        Object.keys(value).length !== keys.length || !keys.every(key => Object.hasOwn(value, key))) {
      throw new Error('纪要数据结构无效。');
    }
  };
  const text = (value, max) => {
    if (typeof value !== 'string' || !value.trim() || value.length > max ||
        /[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/u.test(value)) {
      throw new Error('纪要文本为空、含非法字符或超过长度限制。');
    }
    chars += value.length;
    if (chars > 131072) throw new Error('纪要内容超过长度限制。');
    return escaped(value);
  };
  shape(document, ['title', 'scope', 'overview', 'sections']);
  const title = text(document.title, 160);
  const scope = text(document.scope, 500);
  const overview = text(document.overview, 10000);
  if (!Array.isArray(document.sections) || document.sections.length > 16) throw new Error('纪要章节数量无效。');
  const sections = document.sections.map(section => {
    shape(section, ['title', 'points']);
    const heading = text(section.title, 160);
    if (!Array.isArray(section.points) || !section.points.length || (points += section.points.length) > 96) {
      throw new Error('纪要要点数量无效。');
    }
    const items = section.points.map(point => {
      shape(point, ['text', 'sources']);
      if (!Array.isArray(point.sources) || !point.sources.length || point.sources.length > 8) {
        throw new Error('纪要要点的来源数量无效。');
      }
      return '<li><p>' + text(point.text, 10000) + '</p><p class="sources">来源：' +
        point.sources.map(source => text(source, 500)).join('；') + '</p></li>';
    });
    return '<section><h2>' + heading + '</h2><ul>' + items.join('') + '</ul></section>';
  });
  return '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">' +
    '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; base-uri \'none\'; form-action \'none\'">' +
    '<title>' + title + '</title><style>' +
    '@page{size:A4;margin:19mm 20mm} body{margin:0;color:#17232b;font:11pt/1.6 "Microsoft YaHei","PingFang SC",SimSun,"Noto Sans CJK SC",sans-serif}' +
    'h1,h2{line-height:1.3;break-after:avoid;overflow-wrap:anywhere} h1{font-size:21pt;margin:0 0 8pt} h2{font-size:14pt;margin:18pt 0 7pt} ' +
    'p{margin:0 0 7pt;white-space:pre-wrap;overflow-wrap:anywhere;orphans:2;widows:2} .scope,.sources{color:#44545d;font-size:9.5pt} ' +
    '.scope{margin-bottom:16pt} ul{padding-left:17pt;margin:0} li{padding-left:2pt;margin:0 0 7pt} li>p{margin:0 0 3pt} .sources{break-before:avoid}' +
    '</style></head><body><main><h1>' + title + '</h1><p class="scope">' + scope +
    '</p><section><h2>概览</h2><p>' + overview + '</p></section>' + sections.join('') + '</main></body></html>';
}

const CONTROL_CHAR_RE = /[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/u;
const MAX_REPORT_TOTAL_CHARS = 524288;
const MAX_REPORT_HTML_BYTES = 1500000;

function sanitizePdfFilename(filename) {
  const raw = typeof filename === 'string' ? filename.trim() : '';
  const base = path.basename(raw)
    .replace(/[<>:"/\\|?*\x00-\x1f\x7f]/gu, '_')
    .replace(/^\.+/u, '')
    .replace(/[. ]+$/u, '')
    .slice(0, 120);
  const stem = base.replace(/\.pdf$/iu, '').replace(/[. ]+$/u, '');
  const safeStem = !stem || reserved.test(stem) ? '报告导出' : stem;
  return safeStem + '.pdf';
}

function asReportHtml(document) {
  let chars = 0;
  const shape = (value, keys) => {
    if (!value || typeof value !== 'object' || Array.isArray(value) ||
        Object.keys(value).length !== keys.length || !keys.every(key => Object.hasOwn(value, key))) {
      throw new Error('报告导出数据结构无效。');
    }
  };
  const checkText = (value, max, { required = false } = {}) => {
    if (typeof value !== 'string' || (required && !value.trim()) || value.length > max || CONTROL_CHAR_RE.test(value)) {
      throw new Error('报告导出文本无效、含非法字符或超过长度限制。');
    }
    chars += value.length;
    if (chars > MAX_REPORT_TOTAL_CHARS) throw new Error('报告导出内容超过长度限制。');
    return escaped(value);
  };

  shape(document, ['title', 'subtitle', 'edit_notice', 'warnings', 'metadata', 'sections', 'citations', 'references']);
  const title = checkText(document.title, 300, { required: true });
  const subtitle = checkText(document.subtitle, 500);
  const editNotice = checkText(document.edit_notice, 500);

  if (!Array.isArray(document.warnings) || document.warnings.length > 64) {
    throw new Error('报告提醒数量无效。');
  }
  const warnings = document.warnings.map(item => checkText(item, 2000, { required: true }));

  if (!Array.isArray(document.metadata) || document.metadata.length > 64) {
    throw new Error('报告元数据数量无效。');
  }
  const metadata = document.metadata.map(entry => {
    shape(entry, ['label', 'value']);
    return {
      label: checkText(entry.label, 120, { required: true }),
      value: checkText(entry.value, 4000),
    };
  });

  if (!Array.isArray(document.sections) || document.sections.length > 32) {
    throw new Error('报告章节数量无效。');
  }
  const sections = document.sections.map(section => {
    shape(section, ['title', 'body']);
    return {
      title: checkText(section.title, 200, { required: true }),
      body: checkText(section.body, MAX_REPORT_TOTAL_CHARS),
    };
  });

  if (!Array.isArray(document.citations) || document.citations.length > 500) {
    throw new Error('报告引用数量无效。');
  }
  const citations = document.citations.map(citation => {
    shape(citation, ['number', 'conversation', 'sender', 'time', 'text', 'anchor', 'source_id', 'account']);
    if (!Number.isInteger(citation.number) || citation.number < 1) {
      throw new Error('报告引用编号无效。');
    }
    return {
      number: citation.number,
      conversation: checkText(citation.conversation, 500),
      sender: checkText(citation.sender, 500),
      time: checkText(citation.time, 200),
      text: checkText(citation.text, 20000),
      anchor: checkText(citation.anchor, 500),
      source_id: checkText(citation.source_id, 200),
      account: checkText(citation.account, 255),
    };
  });

  if (!Array.isArray(document.references) || document.references.length > 500) {
    throw new Error('报告参考项数量无效。');
  }
  const references = document.references.map(ref => {
    shape(ref, ['label', 'kind', 'detail']);
    return {
      label: checkText(ref.label, 500, { required: true }),
      kind: checkText(ref.kind, 100),
      detail: checkText(ref.detail, 4000),
    };
  });

  const parts = ['<header class="doc-header"><h1>' + title + '</h1>'];
  if (subtitle) parts.push('<p class="subtitle">' + subtitle + '</p>');
  parts.push('</header>');

  if (editNotice) {
    parts.push('<div class="callout edit-notice"><p>' + editNotice + '</p></div>');
  }

  if (warnings.length) {
    parts.push(
      '<section class="callout warning-box"><h2>覆盖与核对提醒</h2><ul>' +
      warnings.map(warning => '<li>' + warning + '</li>').join('') +
      '</ul></section>'
    );
  }

  if (metadata.length) {
    parts.push(
      '<section class="meta-section"><h2>范围与信息</h2><dl class="meta-grid">' +
      metadata.map(entry => '<div class="meta-row"><dt>' + entry.label + '</dt><dd>' + (entry.value || '—') + '</dd></div>').join('') +
      '</dl></section>'
    );
  }

  for (const section of sections) {
    if (!section.body && !section.title) continue;
    parts.push(
      '<section class="body-section"><h2>' + section.title + '</h2>' +
      '<p class="body-text">' + (section.body || '（无）') + '</p></section>'
    );
  }

  if (citations.length) {
    const items = citations.map(c => {
      const headerPieces = ['[' + c.number + ']'];
      if (c.conversation) headerPieces.push(c.conversation);
      if (c.sender) headerPieces.push(c.sender);
      if (c.time) headerPieces.push(c.time);
      const metaPieces = [];
      if (c.account) metaPieces.push('账号：' + c.account);
      if (c.anchor) metaPieces.push('定位：' + c.anchor);
      if (c.source_id) metaPieces.push('来源编号：' + c.source_id);
      return '<li class="citation-item">' +
        '<p class="citation-head">' + headerPieces.join(' · ') + '</p>' +
        (c.text ? '<p class="citation-text">' + c.text + '</p>' : '') +
        (metaPieces.length ? '<p class="citation-meta">' + metaPieces.join(' ｜ ') + '</p>' : '') +
        '</li>';
    });
    parts.push(
      '<section class="citations-section"><h2>原消息引用证据（共 ' + citations.length + ' 条）</h2>' +
      '<ol class="citation-list">' + items.join('') + '</ol></section>'
    );
  }

  if (references.length) {
    const refItems = references.map(ref => {
      const head = ref.kind ? ref.label + '（' + ref.kind + '）' : ref.label;
      return '<li class="reference-item"><p class="reference-head">' + head + '</p>' +
        (ref.detail ? '<p class="reference-detail">' + ref.detail + '</p>' : '') + '</li>';
    });
    parts.push(
      '<section class="references-section"><h2>相关引用与参考</h2>' +
      '<ul class="reference-list">' + refItems.join('') + '</ul></section>'
    );
  }

  const html = '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">' +
    '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; base-uri \'none\'; form-action \'none\'">' +
    '<title>' + title + '</title><style>' +
    '@page{size:A4;margin:18mm 19mm}' +
    'body{margin:0;color:#17232b;font:10.5pt/1.65 "Microsoft YaHei","PingFang SC",SimSun,"Noto Sans CJK SC",sans-serif}' +
    'h1,h2{line-height:1.35;break-after:avoid;overflow-wrap:anywhere}' +
    'h1{font-size:19pt;margin:0 0 6pt;color:#0f172a}' +
    'h2{font-size:13pt;margin:16pt 0 7pt;padding-bottom:3pt;border-bottom:1px solid #d9e2ec;color:#102a43}' +
    'p{margin:0 0 7pt;white-space:pre-wrap;overflow-wrap:anywhere;orphans:2;widows:2}' +
    '.subtitle{color:#486581;font-size:9.5pt;margin:0 0 12pt}' +
    '.callout{border-radius:4pt;padding:8pt 10pt;margin:0 0 10pt;break-inside:avoid}' +
    '.edit-notice{background:#f0f4f8;border-left:3pt solid #334e68;color:#243b53;font-size:9.5pt}' +
    '.edit-notice p{margin:0}' +
    '.warning-box{background:#fff8eb;border:1px solid #f0b429;border-left:3pt solid #d97706;color:#7c2d12}' +
    '.warning-box h2{font-size:11pt;margin:0 0 4pt;padding:0;border:0;color:#92400e}' +
    '.warning-box ul{margin:0;padding-left:15pt} .warning-box li{margin:2pt 0;font-size:9.5pt}' +
    '.meta-grid{margin:0;display:grid;gap:4pt}' +
    '.meta-row{display:flex;gap:8pt;font-size:9.5pt;line-height:1.5;break-inside:avoid}' +
    '.meta-row dt{flex:0 0 84pt;font-weight:700;color:#334e68;margin:0}' +
    '.meta-row dd{flex:1;margin:0;color:#17232b;white-space:pre-wrap;overflow-wrap:anywhere}' +
    '.citation-list,.reference-list{margin:0;padding:0;list-style:none}' +
    '.citation-item,.reference-item{border:1px solid #d9e2ec;border-radius:4pt;padding:7pt 9pt;margin:0 0 7pt;break-inside:avoid}' +
    '.citation-head,.reference-head{font-weight:700;font-size:9.5pt;color:#102a43;margin:0 0 3pt}' +
    '.citation-text,.reference-detail{font-size:10pt;margin:0 0 3pt}' +
    '.citation-meta{font-size:8.5pt;color:#627d98;margin:0}' +
    '</style></head><body><main>' + parts.join('') + '</main></body></html>';

  if (Buffer.byteLength(html, 'utf8') > MAX_REPORT_HTML_BYTES) {
    throw new Error('报告导出 HTML 超过 PDF 渲染大小限制。');
  }
  return html;
}

async function renderHtmlToPdfBuffer({ BrowserWindow, html, authorizeCommit, invalidPdfMessage }) {
  authorizeCommit();
  const window = new BrowserWindow({
    show: false,
    webPreferences: {
      javascript: false, nodeIntegration: false, sandbox: true, contextIsolation: true,
      partition: 'chat-minutes',
    },
  });
  let buffer;
  try {
    const contents = window.webContents;
    contents.setWindowOpenHandler(() => ({ action: 'deny' }));
    contents.on('will-navigate', event => event.preventDefault());
    contents.session.webRequest.onBeforeRequest({ urls: ['<all_urls>'] },
      ({ url }, callback) => callback({ cancel: !url.startsWith('data:') }));
    await window.loadURL('data:text/html;charset=UTF-8;base64,' + Buffer.from(html).toString('base64'));
    authorizeCommit();
    buffer = await contents.printToPDF({ pageSize: 'A4', preferCSSPageSize: true, generateTaggedPDF: true });
  } finally {
    if (!window.isDestroyed()) window.destroy();
  }
  if (!Buffer.isBuffer(buffer) || buffer.length < 6 || buffer.length > 32 * 1024 * 1024 ||
      buffer.subarray(0, 5).toString('ascii') !== '%PDF-') {
    throw new Error(invalidPdfMessage);
  }
  return buffer;
}

async function renderMinutesPdf({ BrowserWindow, outputDir, account, id, document, authorizeCommit, onPublished }) {
  validateIdentity(account, id, 'pdf');
  const html = asMinutesHtml(document);
  const scope = accountScope(outputDir, account);
  const buffer = await renderHtmlToPdfBuffer({
    BrowserWindow, html, authorizeCommit, invalidPdfMessage: '浏览器未生成有效的 PDF 纪要。',
  });
  authorizeCommit();
  requireSameAccount(scope, accountScope(outputDir, account));
  const parts = ['exports', account, 'minutes'];
  const directory = directories(scope.root, parts, { create: true });
  const directoryStat = fs.lstatSync(directory, { bigint: true });
  const temp = path.join(directory, '.minutes-' + randomBytes(16).toString('hex') + '.tmp');
  const filename = filenameFor(id, 'pdf');
  const target = path.join(directory, filename);
  const handle = await fs.promises.open(temp, 'wx', 0o600);
  try {
    try {
      await handle.writeFile(buffer);
      await handle.sync();
    } finally {
      await handle.close();
    }
    authorizeCommit();
    requireSameAccount(scope, accountScope(outputDir, account));
    const latest = fs.lstatSync(directories(scope.root, parts), { bigint: true });
    if (latest.dev !== directoryStat.dev || latest.ino !== directoryStat.ino) {
      throw new Error('纪要输出目录已变更，请重新生成。');
    }
    // Exclusive publication keeps any existing artifact intact; no rename-overwrite fallback.
    fs.linkSync(temp, target);
    onPublished?.();
  } catch (error) {
    if (error.code === 'EEXIST') throw new Error('该编号的纪要已存在，原文件未改动。', { cause: error });
    throw error;
  } finally {
    fs.rmSync(temp, { force: true });
  }
  return { filename };
}

async function exportReportPdf({ BrowserWindow, dialog, parentWindow, filename, document, authorizeCommit }) {
  authorizeCommit();
  const html = asReportHtml(document);
  const defaultPath = sanitizePdfFilename(filename || document.title);
  const dialogResult = await dialog.showSaveDialog(parentWindow, {
    title: '导出 PDF',
    defaultPath,
    filters: [{ name: 'PDF 文档', extensions: ['pdf'] }],
  });
  authorizeCommit();
  if (dialogResult?.canceled) {
    return { ok: false, canceled: true };
  }
  const targetPath = String(dialogResult?.filePath || '').trim();
  if (!targetPath || !path.isAbsolute(targetPath)) {
    throw new Error('保存目标路径无效。');
  }
  const targetDir = path.dirname(targetPath);
  const dirStat = fs.statSync(targetDir);
  if (!dirStat.isDirectory()) {
    throw new Error('保存目录不可用。');
  }
  try {
    const existing = fs.lstatSync(targetPath);
    if (existing.isSymbolicLink() || !existing.isFile()) {
      throw new Error('保存目标不是普通文件，已取消写入。');
    }
  } catch (error) {
    if (error?.code !== 'ENOENT') throw error;
  }

  const buffer = await renderHtmlToPdfBuffer({
    BrowserWindow, html, authorizeCommit, invalidPdfMessage: '浏览器未生成有效的 PDF 报告。',
  });
  authorizeCommit();

  const tempPath = path.join(targetDir, '.xwechat-report-' + randomBytes(12).toString('hex') + '.tmp');
  const handle = await fs.promises.open(tempPath, 'wx', 0o600);
  try {
    try {
      await handle.writeFile(buffer);
      await handle.sync();
    } finally {
      await handle.close();
    }
    authorizeCommit();
    try {
      const latest = fs.lstatSync(targetPath);
      if (latest.isSymbolicLink() || !latest.isFile()) {
        throw new Error('保存目标不是普通文件，已取消写入。');
      }
    } catch (error) {
      if (error?.code !== 'ENOENT') throw error;
    }
    await fs.promises.rename(tempPath, targetPath);
  } finally {
    fs.rmSync(tempPath, { force: true });
  }
  return { ok: true, canceled: false, filename: path.basename(targetPath), bytes: buffer.length };
}

async function openMinutesArtifact({ shell, outputDir, account, id, format, authorizeCommit }) {
  validateIdentity(account, id, format);
  authorizeCommit();
  const scope = accountScope(outputDir, account);
  const directory = directories(scope.root, ['exports', account, 'minutes']);
  const filename = path.join(directory, filenameFor(id, format));
  const file = fs.lstatSync(filename, { bigint: true });
  if (!file.isFile() || file.isSymbolicLink() || file.nlink !== 1n ||
      !samePath(filename, fs.realpathSync.native(filename))) {
    throw new Error('纪要不是原目录中的普通文件。');
  }
  const prefix = Buffer.alloc(5);
  const fd = fs.openSync(filename, 'r');
  try {
    const current = fs.fstatSync(fd, { bigint: true });
    const marker = format === 'pdf' ? '%PDF-' : 'PK\x03\x04';
    if (file.dev !== current.dev || file.ino !== current.ino ||
        fs.readSync(fd, prefix, 0, marker.length, 0) !== marker.length ||
        prefix.subarray(0, marker.length).toString('ascii') !== marker) {
      throw new Error('纪要文件内容与所选格式不符。');
    }
  } finally {
    fs.closeSync(fd);
  }
  authorizeCommit();
  const current = fs.lstatSync(filename, { bigint: true });
  if (file.dev !== current.dev || file.ino !== current.ino || current.nlink !== 1n ||
      !samePath(filename, fs.realpathSync.native(filename))) {
    throw new Error('纪要文件在打开前已变更。');
  }
  const error = await shell.openPath(filename);
  if (error) throw new Error('无法打开纪要：' + error);
  return true;
}

module.exports = { asMinutesHtml, asReportHtml, exportReportPdf, openMinutesArtifact, renderMinutesPdf };
