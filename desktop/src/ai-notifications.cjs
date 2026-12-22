const fs = require('node:fs');
const path = require('node:path');
const http = require('node:http');
const { randomUUID } = require('node:crypto');
const { createNotificationSoundPlayer } = require('./notification-sounds.cjs');

const NATIVE_NOTIFICATION_LIMIT = 32;
const RECEIPT_TIMEOUT_MS = 5000;
const validKey = key => typeof key === 'string' && Boolean(key.trim()) && key.length <= 1024;
const SCHEDULE_EVENTS = '/api/chat/scheduled-sends/events';
const scheduleTitles = new Map([
  ['blocked', '定时发送已阻塞'], ['missed', '已错过定时发送'],
  ['needs_review', '定时发送结果待核实'], ['failed', '定时发送失败'],
]);
const replyTitles = new Map([
  ['approval', '拟人回复草稿待审批'], ['needs_review', '自动回复结果待核实'],
  ['paused', '自动回复已暂停'], ['account_changed', '自动回复账号或绑定已变化'],
]);

function validTarget(value) {
  if (value?.reply_id !== undefined) {
    return typeof value.reply_id === 'string' && /^[a-f0-9]{32}$/.test(value.reply_id)
      && typeof value.account === 'string' && /^[\w][\w.:-]{0,255}$/.test(value.account)
      && Object.keys(value).length === 2;
  }
  if (value?.scheduled_job_id !== undefined) {
    return typeof value.scheduled_job_id === 'string' && /^sched-[a-f0-9]{16}$/.test(value.scheduled_job_id)
      && typeof value.account === 'string' && /^[\w][\w.:-]{0,255}$/.test(value.account)
      && typeof value.username === 'string' && /^[\w][\w.:@-]{0,255}$/.test(value.username)
      && Object.keys(value).length === 3;
  }
  return value && typeof value.account === 'string'
    && ((/^[a-f0-9]{32}$/.test(value.task_id || '') && value.matter_id === undefined)
      || (/^[a-f0-9]{32}$/.test(value.matter_id || '') && value.task_id === undefined))
    && typeof (value.username || '') === 'string' && typeof (value.anchor || '') === 'string';
}

function createAiNotifications({ Notification, platform = process.platform, getPort, dataDir, navigate,
  diagnostics = { record() {} }, isLocked = () => false, getSettings = null, soundPlayer = null,
  nowFn = () => Date.now(), onSoundWarning = () => {}, log = () => {} }) {
  let stopped = false, pendingTarget = null;
  let backendChanging = false;
  const fallbackSoundPlayer = soundPlayer
    ? null
    : createNotificationSoundPlayer({ isLocked, log, diagnostics });
  const statePath = path.join(dataDir, 'ai-notifications.json');
  const accepted = new Set();
  const pending = new Map();
  const activeNotifications = new Set();
  let dirty = false;
  let receiptStoreFailed = false;
  let presentationGeneration = 0;
  const closeAccepted = notification => {
    activeNotifications.delete(notification);
    try { notification.close?.(); }
    catch { diagnostics.record('notification.failed', { reason_code: 'rejected' }); }
  };
  const invalidatePresentation = () => {
    ++presentationGeneration;
    pendingTarget = null;
    // Closing a queued Windows notification can detach its delegate without cancelling delivery.
    for (const item of activeNotifications) closeAccepted(item);
  };
  try {
    const value = JSON.parse(fs.readFileSync(statePath, 'utf8'));
    // Legacy keys were stored before show(); they cannot prove native acceptance.
    if (!(Array.isArray(value) && value.every(validKey))) {
      if (value?.version !== 2 || !Array.isArray(value.accepted) || !value.accepted.every(validKey)) {
        throw new Error('invalid native receipt format');
      }
      for (const key of value.accepted) accepted.add(key);
    }
  } catch (error) {
    if (error.code !== 'ENOENT') {
      receiptStoreFailed = true;
      log(`[ai-notifications] native receipt file unreadable; reminders left pending (${error.code || 'invalid receipt'})`);
      diagnostics.record('notification.failed', { reason_code: 'parse' });
    }
  }
  const save = metadata => {
    if (!dirty) return true;
    try {
      fs.mkdirSync(dataDir, { recursive: true });
      const temp = `${statePath}.tmp`;
      fs.writeFileSync(temp, JSON.stringify({ version: 2, accepted: [...accepted].slice(-10000) }));
      fs.renameSync(temp, statePath);
      dirty = false;
      return true;
    } catch (error) {
      log(`[ai-notifications] could not persist a native receipt; ACK withheld (${error.code || 'write failure'})`);
      diagnostics.record('notification.failed', { ...metadata, reason_code: 'rejected' });
      return false;
    }
  };
  const acknowledge = (event, port, metadata) => {
    if (stopped || backendChanging || !port || port !== getPort()) return;
    const body = JSON.stringify({ account: event.account, unique_key: event.unique_key });
    const base = event.body.target.scheduled_job_id ? SCHEDULE_EVENTS : '/api/ai/events';
    const req = http.request({ hostname: '127.0.0.1', port, path: `${base}/${event.id}/ack`, method: 'POST', agent: false, timeout: 5000,
      headers: { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(body) } }, res => {
      res.resume(); diagnostics.record(res.statusCode >= 200 && res.statusCode < 300 ? 'notification.ack' : 'notification.ack_failed', { ...metadata, http_status: res.statusCode });
    });
    req.on('error', () => diagnostics.record('notification.ack_failed', { ...metadata, reason_code: 'network' })); req.on('timeout', () => req.destroy(new Error('timeout'))); req.end(body);
  };
  const dispatch = (event, port = getPort(), scheduled = false) => {
    if (stopped || backendChanging || receiptStoreFailed || event?.kind !== 'notification') return;
    const target = event.body?.target;
    const key = event.unique_key;
    const reply = Boolean(target?.reply_id);
    if (!Number.isSafeInteger(event.id) || event.id < 1 || !validTarget(target) || !target.account.trim() ||
        target.account.length > 256 || event.account !== target.account || !validKey(key) ||
        scheduled !== Boolean(target.scheduled_job_id) ||
        (reply ? !replyTitles.has(event.body.stage) || key !== `reply:${event.body.stage}:${target.reply_id}`
               : key.startsWith('reply:')) ||
        (scheduled ? !scheduleTitles.has(event.body.stage) || key !== `schedule:${target.scheduled_job_id}:${event.id}`
                   : key.startsWith('schedule:'))) {
      diagnostics.record('sse.invalid', { component: 'notification', reason_code: 'parse' });
      return;
    }
    const metadata = { event_id: event.id, task_id: target.task_id };
    const matter = Boolean(target.matter_id);
    const advance = matter && event.body.stage === 'advance';
    if (matter && (advance ? !Number.isSafeInteger(event.body.expires_at) :
        event.body.stage !== undefined || event.body.expires_at !== undefined)) {
      diagnostics.record('sse.invalid', { component: 'notification', reason_code: 'matter_reminder' });
      return;
    }
    const expired = () => advance && event.body.expires_at <= Date.now() / 1000;
    if (expired()) return;
    if (accepted.has(key)) {
      diagnostics.record('notification.duplicate', metadata);
      if (save(metadata)) acknowledge(event, port, metadata);
      return;
    }
    const queued = pending.get(key);
    if (queued) {
      if (queued.id === event.id && queued.account === event.account) queued.port = port;
      else diagnostics.record('sse.invalid', { component: 'notification', reason_code: 'stale' });
      return;
    }
    if (pending.size >= NATIVE_NOTIFICATION_LIMIT) {
      diagnostics.record('notification.failed', { ...metadata, reason_code: 'overflow' });
      return;
    }
    let notification;
    const forgetPending = () => {
      const item = pending.get(key);
      if (!item || item.notification !== notification) return false;
      clearTimeout(item.timer);
      pending.delete(key);
      return true;
    };
    try {
      if (!Notification.isSupported()) { diagnostics.record('notification.unsupported', metadata); return; }
      const locked = Boolean(isLocked());
      const soundRule = reply && event.body.stage === 'approval' ? 'pendingApproval' : null;
      const settings = typeof getSettings === 'function' ? getSettings() : null;
      const soundIntegrationActive = Boolean(
        soundPlayer ||
        (settings && typeof settings === 'object' && (
          settings.muted === true ||
          settings.quietHoursEnabled === true ||
          (settings.sounds && typeof settings.sounds === 'object')
        ))
      );
      const activePlayer = soundIntegrationActive ? (soundPlayer || fallbackSoundPlayer) : null;
      const soundPlan = activePlayer
        ? activePlayer.prepareRuleSound(soundRule, settings || {}, {
            now: new Date(nowFn()),
            checkEnabled: false,
          })
        : null;
      const nativeSilent = Boolean(
        soundPlan && (soundPlan.silenced || soundPlan.mode === 'preset' || soundPlan.mode === 'custom')
      );
      // Windows can retain hidden toasts in Action Center, so only hand it fixed text.
      const content = locked ? { title: 'xwechat', body: '有新提醒' }
        : reply ? { title: replyTitles.get(event.body.stage), body: '打开自动回复设置核对详情' }
        : scheduled ? { title: scheduleTitles.get(event.body.stage), body: '打开排程队列查看并处理' }
        : matter ? { title: advance ? '事项即将到期' : '事项已到期', body: '打开事项面板查看并更新状态' }
        : platform === 'win32' ? { title: 'AI 提醒', body: '打开 xwechat 查看提醒' }
        : { title: String(event.body.title || 'AI 提醒').slice(0, 120), body: String(event.body.body || '').slice(0, 240) };
      if (reply && !locked && platform === 'win32') {
        // Action Center needs Electron's notification tag on the toast body, not a chat or draft ID.
        content.id = randomUUID();
        const audioXml = nativeSilent ? '<audio silent="true"/>' : '';
        content.toastXml = `<toast launch="type=click&amp;tag=${content.id}"><visual><binding template="ToastGeneric">` +
          `<text>${content.title}</text><text>${content.body}</text></binding></visual>${audioXml}</toast>`;
      }
      if (nativeSilent) content.silent = true;
      notification = new Notification(content);
      const presentation = presentationGeneration;
      const timer = setTimeout(() => {
        // Missing receipt is not rejection: keep the pending entry and any late callback.
        diagnostics.record('notification.failed', { ...metadata, reason_code: 'timeout' });
      }, RECEIPT_TIMEOUT_MS);
      timer.unref();
      const receipt = { notification, timer, id: event.id, account: event.account, port };
      pending.set(key, receipt);
      notification.once('show', () => {
        if (!forgetPending()) return;
        if (expired()) {
          closeAccepted(notification);
          diagnostics.record('response.stale', { ...metadata, component: 'notification', reason_code: 'stale' });
          return;
        }
        diagnostics.record('notification.shown', metadata);
        accepted.add(key);
        dirty = true;
        if (stopped || presentation !== presentationGeneration) closeAccepted(notification);
        else {
          activeNotifications.add(notification);
          if (activeNotifications.size > NATIVE_NOTIFICATION_LIMIT) closeAccepted(activeNotifications.values().next().value);
          if (soundPlan && activePlayer) {
            const currentSettings = typeof getSettings === 'function' ? getSettings() : settings;
            void Promise.resolve(
              activePlayer.playPlan(soundPlan, {
                nativeSoundActive: !nativeSilent,
                now: new Date(nowFn()),
                settings: currentSettings || {},
                checkEnabled: false,
              })
            ).then(soundResult => {
              if (soundResult?.fallbackUsed && soundResult.warning) {
                if (soundPlan.fallbackUsed) {
                  diagnostics.record('notification.failed', {
                    ...metadata,
                    component: 'notification',
                    reason_code: soundPlan.code === 'INVALID_AUDIO_HEADER' ? 'parse' : 'missing',
                  });
                }
                onSoundWarning({
                  rule: soundRule,
                  warning: soundResult.warning,
                  filePath: soundResult.filePath || soundPlan.filePath || '',
                  code: soundResult.code || soundPlan.code || 'SOUND_FALLBACK',
                  fallbackToSystem: true,
                });
              }
            }).catch(() => {
              diagnostics.record('notification.failed', { ...metadata, component: 'notification', reason_code: 'rejected' });
            });
          }
        }
        if (save(metadata)) acknowledge(event, receipt.port, metadata);
      });
      notification.on('click', async () => {
        if (!activeNotifications.delete(notification) || expired() || locked || stopped || presentation !== presentationGeneration || isLocked()) return;
        diagnostics.record('notification.clicked', metadata);
        const destination = reply ? { ...target, reply_stage: event.body.stage } : target;
        pendingTarget = destination;
        try { await navigate(destination); }
        catch {
          if (pendingTarget === destination) pendingTarget = null;
          diagnostics.record('navigation.failed', metadata);
        }
      });
      notification.on('close', () => {
        // On Windows a dismissed banner may still have an actionable history item.
        if (platform !== 'win32') activeNotifications.delete(notification);
      });
      notification.once('failed', () => {
        forgetPending();
        activeNotifications.delete(notification);
        diagnostics.record('notification.failed', metadata);
      });
      diagnostics.record('notification.requested', metadata);
      notification.show();
    } catch {
      forgetPending();
      diagnostics.record('notification.failed', metadata);
    }
  };
  // A scheduler reconnect must not replay or invalidate the independent matter stream.
  function subscription(url) {
    let request = null, reconnectTimer = null, disconnected = false;
    const closeStream = () => {
      clearTimeout(reconnectTimer);
      reconnectTimer = null;
      const old = request;
      request = null;
      old?.destroy();
    };
    const reconnect = req => {
      if (stopped || request !== req) return;
      if (!disconnected) diagnostics.record('sse.disconnected', { component: 'notification' });
      disconnected = true;
      if (!reconnectTimer) reconnectTimer = setTimeout(() => { reconnectTimer = null; connect(); }, 3000);
    };
    const connect = () => {
      if (stopped || backendChanging || receiptStoreFailed) return;
      let buffer = '';
      const port = getPort();
      const req = http.get({ hostname: '127.0.0.1', port, path: url, headers: { Accept: 'text/event-stream' } }, response => {
        if (request !== req) { response.resume(); return; }
        if (response.statusCode !== 200) { response.resume(); reconnect(req); return; }
        diagnostics.record(disconnected ? 'sse.recovered' : 'sse.open', { component: 'notification' }); disconnected = false;
        response.setEncoding('utf8');
        response.on('data', chunk => {
          if (request !== req) return;
          buffer += chunk.replace(/\r\n/g, '\n');
          if (buffer.length > 1024 * 1024) { req.destroy(); return; }
          let end;
          while ((end = buffer.indexOf('\n\n')) >= 0) {
            const frame = buffer.slice(0, end); buffer = buffer.slice(end + 2);
            const data = frame.split('\n').filter(line => line.startsWith('data:')).map(line => line.slice(5).trim()).join('\n');
            if (data) { try { dispatch(JSON.parse(data), port, url === SCHEDULE_EVENTS); } catch { diagnostics.record('sse.invalid', { component: 'notification', reason_code: 'parse' }); } }
          }
        });
        response.on('end', () => reconnect(req)); response.on('error', () => reconnect(req));
      });
      request = req;
      req.on('error', () => reconnect(req));
      req.on('close', () => reconnect(req));
    };
    return { connect, closeStream };
  }
  const streams = [subscription('/api/ai/events?notifications=true'), subscription(SCHEDULE_EVENTS)];
  const connect = () => streams.forEach(stream => stream.connect());
  const closeStream = () => streams.forEach(stream => stream.closeStream());
  function setBackendChanging(active) {
    if (stopped || backendChanging === active) return;
    backendChanging = active;
    if (active) {
      closeStream();
      invalidatePresentation();
      // Even a reused port needs a matching replay from the replacement backend.
      for (const item of pending.values()) item.port = null;
    } else connect();
  }
  return { start: connect, setBackendChanging, stop: () => {
      stopped = true;
      closeStream();
      fallbackSoundPlayer?.stop?.();
      for (const item of pending.values()) clearTimeout(item.timer);
      invalidatePresentation();
    },
    invalidatePresentation,
    takeTarget: () => { const value = pendingTarget; pendingTarget = null; return value; },
    setPendingTarget: (target) => { if (validTarget(target)) pendingTarget = target; },
    dispatch };
}
module.exports = { createAiNotifications, validTarget };
