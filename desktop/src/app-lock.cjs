'use strict';

const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const { EventEmitter } = require('node:events');
const { acceleratorIdentity, validateHotkeyAccelerator } = require('./desktop-settings.cjs');
const { REQUEST_HEADER, sealControlRequest, readControlReceipt } = require('./app-lock-transport.cjs');

const VAULT_FILE_VERSION = 1;
const KDF_ALGORITHM = 'pbkdf2-sha256';
const KDF_MIN_ITERATIONS = 600000;
const KDF_DEFAULT_ITERATIONS = 600000;
const KDF_SALT_BYTES = 32;
const KEY_BYTES = 32;
const GCM_IV_BYTES = 12;
const GCM_TAG_BYTES = 16;

const AAD_DEK_WRAP = 'xwechat-app-lock:v1|dek-wrap';
const AAD_RECOVERY_DEK_WRAP = 'xwechat-app-lock:v1|recovery-dek-wrap';
const AAD_CANARY = 'xwechat-app-lock:v1|canary';
const CANARY_PLAINTEXT = 'xwechat-app-lock-canary-v1';

const PASSWORD_MIN_LENGTH = 6;
const PASSWORD_MAX_LENGTH = 128;
const RECOVERY_QUESTION_MIN_LENGTH = 2;
const RECOVERY_QUESTION_MAX_LENGTH = 120;
const RECOVERY_ANSWER_MIN_LENGTH = 1;
const RECOVERY_ANSWER_MAX_LENGTH = 128;
const ALLOWED_IDLE_TIMEOUT_MINUTES = Object.freeze([0, 5, 15, 30]);
const DEFAULT_IDLE_CHECK_INTERVAL_MS = 5000;
const DEFAULT_POLICY = Object.freeze({
  lockOnStartup: true,
  idleTimeoutMinutes: 15,
  lockOnMinimizeToTray: false,
  lockHotkey: '',
});

const LOCKED_POPOUT_TITLE = '已锁定 - xwechat';
const RATE_LIMIT_FREE_ATTEMPTS = 5;

class AppLockError extends Error {
  constructor(code, message, details = {}) {
    super(String(message || '应用锁操作失败'));
    this.name = 'AppLockError';
    this.code = String(code || 'APP_LOCK_ERROR');
    this.retryAfterMs = Number(details.retryAfterMs || 0);
    this.remainingAttempts =
      details.remainingAttempts === undefined ? null : details.remainingAttempts;
  }
}

function assertUnsealedOutputDirectory(directory) {
  // These names are part of the persistent vault format owned by the Python backend.
  for (const name of ['.app_lock_vault_state.json', '.app_lock_migration.journal.json', '.app_lock_backups']) {
    try {
      fs.lstatSync(path.join(directory, name));
    } catch (err) {
      if (err.code === 'ENOENT') continue;
      throw err;
    }
    throw new AppLockError('APP_LOCK_OUTPUT_MOVE_BLOCKED', '输出目录包含应用锁记录，已阻止迁移');
  }
}

function nowIso(nowFn = Date.now) {
  return new Date(nowFn()).toISOString();
}

function zeroBuffer(buf) {
  if (Buffer.isBuffer(buf)) {
    buf.fill(0);
  }
}

function validatePasswordInput(password, label = '密码') {
  if (typeof password !== 'string' || password.length === 0) {
    throw new AppLockError('APP_LOCK_WEAK_PASSWORD', `请输入${label}`);
  }
  if (!password.trim()) {
    throw new AppLockError('APP_LOCK_WEAK_PASSWORD', `${label}不能仅包含空白字符`);
  }
  if (password.length < PASSWORD_MIN_LENGTH || password.length > PASSWORD_MAX_LENGTH) {
    throw new AppLockError(
      'APP_LOCK_WEAK_PASSWORD',
      `${label}长度需在 ${PASSWORD_MIN_LENGTH} 到 ${PASSWORD_MAX_LENGTH} 位之间`
    );
  }
  return password;
}

function validateRecoveryQuestion(question, label = '密保问题') {
  if (typeof question !== 'string') {
    throw new AppLockError('APP_LOCK_INVALID_RECOVERY', `请输入${label}`);
  }
  const trimmed = question.trim();
  if (!trimmed) {
    throw new AppLockError('APP_LOCK_INVALID_RECOVERY', `${label}不能为空`);
  }
  if (/[\x00-\x1f\x7f]/.test(trimmed)) {
    throw new AppLockError('APP_LOCK_INVALID_RECOVERY', `${label}包含不支持的控制字符`);
  }
  if (trimmed.length < RECOVERY_QUESTION_MIN_LENGTH || trimmed.length > RECOVERY_QUESTION_MAX_LENGTH) {
    throw new AppLockError(
      'APP_LOCK_INVALID_RECOVERY',
      `${label}长度需在 ${RECOVERY_QUESTION_MIN_LENGTH} 到 ${RECOVERY_QUESTION_MAX_LENGTH} 个字符之间`
    );
  }
  return trimmed;
}

function validateRecoveryAnswer(answer, label = '密保答案') {
  if (typeof answer !== 'string') {
    throw new AppLockError('APP_LOCK_INVALID_RECOVERY', `请输入${label}`);
  }
  const trimmed = answer.trim();
  if (!trimmed) {
    throw new AppLockError('APP_LOCK_INVALID_RECOVERY', `${label}不能为空`);
  }
  if (/\x00/.test(trimmed)) {
    throw new AppLockError('APP_LOCK_INVALID_RECOVERY', `${label}格式无效`);
  }
  if (trimmed.length < RECOVERY_ANSWER_MIN_LENGTH || trimmed.length > RECOVERY_ANSWER_MAX_LENGTH) {
    throw new AppLockError(
      'APP_LOCK_INVALID_RECOVERY',
      `${label}长度需在 ${RECOVERY_ANSWER_MIN_LENGTH} 到 ${RECOVERY_ANSWER_MAX_LENGTH} 个字符之间`
    );
  }
  return trimmed;
}

function validateStoredLockHotkey(raw) {
  if (raw === undefined || raw === null || raw === '') return '';
  if (typeof raw !== 'string') {
    throw new AppLockError('APP_LOCK_INVALID_POLICY', '锁屏快捷键必须为字符串');
  }
  const trimmed = raw.trim();
  if (!trimmed) return '';
  if (trimmed.length > 64 || /[\x00-\x1f\x7f]/.test(trimmed)) {
    throw new AppLockError('APP_LOCK_INVALID_POLICY', '锁屏快捷键格式无效');
  }
  const parts = trimmed.split('+').map((p) => p.trim());
  if (parts.length < 2) {
    throw new AppLockError(
      'APP_LOCK_INVALID_POLICY',
      '锁屏快捷键必须包含修饰键（例如 CommandOrControl+Shift+L）'
    );
  }
  return parts.join('+');
}

function validatePolicy(rawPolicy = {}, basePolicy = DEFAULT_POLICY) {
  if (rawPolicy === null || typeof rawPolicy !== 'object' || Array.isArray(rawPolicy)) {
    throw new AppLockError('APP_LOCK_INVALID_POLICY', '自动锁定策略必须为对象');
  }

  const allowedKeys = new Set([
    'lockOnStartup',
    'idleTimeoutMinutes',
    'lockOnMinimizeToTray',
    'lockHotkey',
  ]);
  for (const key of Object.keys(rawPolicy)) {
    if (!allowedKeys.has(key)) {
      throw new AppLockError('APP_LOCK_INVALID_POLICY', `未知的自动锁定策略字段：${key}`);
    }
  }

  const next = { ...basePolicy };

  if (Object.prototype.hasOwnProperty.call(rawPolicy, 'lockOnStartup')) {
    if (typeof rawPolicy.lockOnStartup !== 'boolean') {
      throw new AppLockError('APP_LOCK_INVALID_POLICY', 'lockOnStartup 必须为布尔值');
    }
    next.lockOnStartup = rawPolicy.lockOnStartup;
  }

  if (Object.prototype.hasOwnProperty.call(rawPolicy, 'idleTimeoutMinutes')) {
    const v = rawPolicy.idleTimeoutMinutes;
    if (typeof v !== 'number' || !Number.isInteger(v) || !ALLOWED_IDLE_TIMEOUT_MINUTES.includes(v)) {
      throw new AppLockError(
        'APP_LOCK_INVALID_POLICY',
        `空闲自动锁定时间无效，仅支持 ${ALLOWED_IDLE_TIMEOUT_MINUTES.join(' / ')} 分钟`
      );
    }
    next.idleTimeoutMinutes = v;
  }

  if (Object.prototype.hasOwnProperty.call(rawPolicy, 'lockOnMinimizeToTray')) {
    if (typeof rawPolicy.lockOnMinimizeToTray !== 'boolean') {
      throw new AppLockError('APP_LOCK_INVALID_POLICY', 'lockOnMinimizeToTray 必须为布尔值');
    }
    next.lockOnMinimizeToTray = rawPolicy.lockOnMinimizeToTray;
  }

  if (Object.prototype.hasOwnProperty.call(rawPolicy, 'lockHotkey')) {
    next.lockHotkey = validateStoredLockHotkey(rawPolicy.lockHotkey);
  }

  return next;
}

function deriveKek(password, saltBuffer, iterations = KDF_DEFAULT_ITERATIONS, minIterations = KDF_MIN_ITERATIONS) {
  if (typeof password !== 'string' || password.length === 0) {
    return Promise.reject(new AppLockError('APP_LOCK_INVALID_PASSWORD', '密码不能为空'));
  }
  if (!Buffer.isBuffer(saltBuffer) || saltBuffer.length < 16) {
    return Promise.reject(new AppLockError('APP_LOCK_VAULT_CORRUPT', '密钥派生盐值损坏'));
  }
  if (!Number.isInteger(iterations) || iterations < minIterations) {
    return Promise.reject(
      new AppLockError(
        'APP_LOCK_VAULT_CORRUPT',
        `PBKDF2 迭代次数不足（要求至少 ${minIterations} 次）`
      )
    );
  }
  return new Promise((resolve, reject) => {
    crypto.pbkdf2(password, saltBuffer, iterations, KEY_BYTES, 'sha256', (err, derivedKey) => {
      if (err) reject(err);
      else resolve(derivedKey);
    });
  });
}

function sealBuffer(plaintextBuf, keyBuf, aadText) {
  if (!Buffer.isBuffer(plaintextBuf)) {
    throw new TypeError('plaintextBuf must be a Buffer');
  }
  if (!Buffer.isBuffer(keyBuf) || keyBuf.length !== KEY_BYTES) {
    throw new TypeError('keyBuf must be a 32-byte Buffer');
  }
  const iv = crypto.randomBytes(GCM_IV_BYTES);
  const cipher = crypto.createCipheriv('aes-256-gcm', keyBuf, iv);
  if (aadText) {
    cipher.setAAD(Buffer.from(String(aadText), 'utf8'));
  }
  const ct = Buffer.concat([cipher.update(plaintextBuf), cipher.final()]);
  const tag = cipher.getAuthTag();
  return {
    alg: 'aes-256-gcm',
    iv: iv.toString('base64'),
    tag: tag.toString('base64'),
    ct: ct.toString('base64'),
  };
}

function decodeStrictBase64(value, label) {
  if (typeof value !== 'string' || !value.trim() || !/^[A-Za-z0-9+/=]+$/.test(value.trim())) {
    throw new AppLockError('APP_LOCK_VAULT_CORRUPT', `${label} Base64 格式损坏`);
  }
  return Buffer.from(value.trim(), 'base64');
}

function unsealBuffer(envelope, keyBuf, aadText, authErrorCode = 'APP_LOCK_VAULT_CORRUPT') {
  if (!envelope || typeof envelope !== 'object' || Array.isArray(envelope)) {
    throw new AppLockError('APP_LOCK_VAULT_CORRUPT', '加密封包缺失或格式损坏');
  }
  if (envelope.alg !== 'aes-256-gcm') {
    throw new AppLockError('APP_LOCK_VAULT_CORRUPT', '加密封包算法不受支持');
  }
  const iv = decodeStrictBase64(envelope.iv, 'IV');
  const tag = decodeStrictBase64(envelope.tag, 'Tag');
  const ct = decodeStrictBase64(envelope.ct, 'Ciphertext');
  if (iv.length !== GCM_IV_BYTES || tag.length !== GCM_TAG_BYTES) {
    throw new AppLockError('APP_LOCK_VAULT_CORRUPT', '加密封包 IV 或认证标签长度无效');
  }

  try {
    const decipher = crypto.createDecipheriv('aes-256-gcm', keyBuf, iv);
    if (aadText) {
      decipher.setAAD(Buffer.from(String(aadText), 'utf8'));
    }
    decipher.setAuthTag(tag);
    return Buffer.concat([decipher.update(ct), decipher.final()]);
  } catch (err) {
    throw new AppLockError(
      authErrorCode,
      authErrorCode === 'APP_LOCK_INVALID_PASSWORD'
        ? '应用锁密码错误'
        : authErrorCode === 'APP_LOCK_INVALID_RECOVERY_ANSWER'
          ? '密保答案错误'
          : '应用锁凭据库校验失败，数据可能已损坏或被篡改'
    );
  }
}

function writeFileAtomic(filePath, content) {
  const target = path.resolve(String(filePath));
  const dir = path.dirname(target);
  fs.mkdirSync(dir, { recursive: true });
  const tempPath = path.join(
    dir,
    `.${path.basename(target)}.tmp-${process.pid}-${Date.now()}-${crypto.randomBytes(4).toString('hex')}`
  );
  let fd = null;
  try {
    fd = fs.openSync(tempPath, 'wx');
    fs.writeFileSync(fd, content, { encoding: 'utf8' });
    fs.fsyncSync(fd);
    fs.closeSync(fd);
    fd = null;
    fs.renameSync(tempPath, target);
  } catch (err) {
    if (fd !== null) {
      try {
        fs.closeSync(fd);
      } catch {}
    }
    try {
      fs.rmSync(tempPath, { force: true });
    } catch {}
    throw err;
  }
}

function validateRecoveryRecord(raw, minIterations) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
    throw new AppLockError('APP_LOCK_VAULT_CORRUPT', '应用锁密保配置格式损坏');
  }
  let question;
  try {
    question = validateRecoveryQuestion(raw.question);
  } catch (err) {
    throw new AppLockError('APP_LOCK_VAULT_CORRUPT', `应用锁密保问题损坏：${err.message}`);
  }
  if (!raw.kdf || typeof raw.kdf !== 'object' || Array.isArray(raw.kdf)) {
    throw new AppLockError('APP_LOCK_VAULT_CORRUPT', '应用锁密保配置缺少 KDF 参数');
  }
  if (raw.kdf.alg !== KDF_ALGORITHM) {
    throw new AppLockError('APP_LOCK_VAULT_CORRUPT', `不支持的密保密钥派生算法：${raw.kdf.alg}`);
  }
  if (!Number.isInteger(raw.kdf.iterations) || raw.kdf.iterations < minIterations) {
    throw new AppLockError(
      'APP_LOCK_VAULT_CORRUPT',
      `应用锁密保 KDF 迭代次数无效或被篡改（必须 >= ${minIterations}）`
    );
  }
  const salt = decodeStrictBase64(raw.kdf.salt, 'Recovery KDF salt');
  if (salt.length < 16) {
    throw new AppLockError('APP_LOCK_VAULT_CORRUPT', '应用锁密保 KDF 盐值长度不足');
  }
  const wrapped = raw.wrappedDek;
  if (!wrapped || typeof wrapped !== 'object' || Array.isArray(wrapped) || wrapped.alg !== 'aes-256-gcm') {
    throw new AppLockError('APP_LOCK_VAULT_CORRUPT', '应用锁密保封装密钥格式损坏');
  }
  const iv = decodeStrictBase64(wrapped.iv, 'Recovery IV');
  const tag = decodeStrictBase64(wrapped.tag, 'Recovery Tag');
  const ct = decodeStrictBase64(wrapped.ct, 'Recovery Ciphertext');
  if (iv.length !== GCM_IV_BYTES || tag.length !== GCM_TAG_BYTES || ct.length === 0) {
    throw new AppLockError('APP_LOCK_VAULT_CORRUPT', '应用锁密保封装密钥参数长度无效');
  }
  return {
    question,
    kdf: {
      alg: KDF_ALGORITHM,
      iterations: raw.kdf.iterations,
      salt: raw.kdf.salt,
      keyLen: KEY_BYTES,
    },
    wrappedDek: {
      alg: wrapped.alg,
      iv: wrapped.iv,
      tag: wrapped.tag,
      ct: wrapped.ct,
    },
  };
}

function validateVaultRecord(raw, minIterations) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
    throw new AppLockError('APP_LOCK_VAULT_CORRUPT', '应用锁配置文件根节点必须为 JSON 对象');
  }
  if (raw.version !== VAULT_FILE_VERSION) {
    throw new AppLockError('APP_LOCK_VAULT_CORRUPT', `不支持的应用锁配置版本：${raw.version}`);
  }
  if (raw.enabled !== true) {
    throw new AppLockError('APP_LOCK_VAULT_CORRUPT', '应用锁配置文件 enabled 状态损坏');
  }
  const keyId = String(raw.keyId || '').trim();
  if (!/^[A-Za-z0-9_-]{8,64}$/.test(keyId)) {
    throw new AppLockError('APP_LOCK_VAULT_CORRUPT', '应用锁配置文件缺少合法的 keyId');
  }
  if (!raw.kdf || typeof raw.kdf !== 'object') {
    throw new AppLockError('APP_LOCK_VAULT_CORRUPT', '应用锁配置文件缺少 KDF 参数');
  }
  if (raw.kdf.alg !== KDF_ALGORITHM) {
    throw new AppLockError('APP_LOCK_VAULT_CORRUPT', `不支持的密钥派生算法：${raw.kdf.alg}`);
  }
  if (!Number.isInteger(raw.kdf.iterations) || raw.kdf.iterations < minIterations) {
    throw new AppLockError(
      'APP_LOCK_VAULT_CORRUPT',
      `应用锁 KDF 迭代次数无效或被篡改（必须 >= ${minIterations}）`
    );
  }
  const salt = decodeStrictBase64(raw.kdf.salt, 'KDF salt');
  if (salt.length < 16) {
    throw new AppLockError('APP_LOCK_VAULT_CORRUPT', '应用锁 KDF 盐值长度不足');
  }
  if (!raw.wrappedDek || typeof raw.wrappedDek !== 'object') {
    throw new AppLockError('APP_LOCK_VAULT_CORRUPT', '应用锁配置文件缺少封装密钥（wrappedDek）');
  }
  if (!raw.canary || typeof raw.canary !== 'object') {
    throw new AppLockError('APP_LOCK_VAULT_CORRUPT', '应用锁配置文件缺少校验金丝雀（canary）');
  }

  let policy;
  try {
    policy = validatePolicy(raw.policy || {}, DEFAULT_POLICY);
  } catch (err) {
    throw new AppLockError('APP_LOCK_VAULT_CORRUPT', `应用锁自动锁定策略损坏：${err.message}`);
  }

  // Old pending migrations must still match the previous record exactly on rollback.
  const legacy = raw.hello;
  if (legacy !== undefined && (typeof legacy?.enabled !== 'boolean' ||
      (legacy.enabled && (!legacy.wrappedDek || typeof legacy.wrappedDek !== 'object' || Array.isArray(legacy.wrappedDek))))) {
    throw new AppLockError('APP_LOCK_VAULT_CORRUPT', '应用锁旧版密钥封装记录损坏');
  }

  const recovery = raw.recovery !== undefined
    ? validateRecoveryRecord(raw.recovery, minIterations)
    : undefined;

  return {
    version: VAULT_FILE_VERSION,
    enabled: true,
    keyId,
    kdf: {
      alg: KDF_ALGORITHM,
      iterations: raw.kdf.iterations,
      salt: raw.kdf.salt,
      keyLen: KEY_BYTES,
    },
    wrappedDek: raw.wrappedDek,
    canary: raw.canary,
    policy,
    ...(recovery !== undefined && { recovery }),
    ...(legacy !== undefined && { hello: legacy }),
    updatedAt: String(raw.updatedAt || ''),
  };
}

function cooldownMsForFailures(failedAttempts) {
  if (failedAttempts >= 10) return 5 * 60 * 1000;
  if (failedAttempts >= 8) return 2 * 60 * 1000;
  if (failedAttempts >= RATE_LIMIT_FREE_ATTEMPTS) return 30 * 1000;
  return 0;
}

function createAppLockManager({
  vaultFilePath,
  getBackendOrigin = () => 'http://127.0.0.1:10392',
  getBackendControl = () => '',
  getOutputDir = () => '',
  runOfflineMigration = null,
  resumeAfterOfflineMigration = null,
  fetchImpl = globalThis.fetch,
  powerMonitor = null,
  globalShortcut = null,
  getReservedAccelerators = () => [],
  getPopoutWindows = () => [],
  onLockStateChange = null,
  onBackendSessionUnknown = null,
  nowFn = () => Date.now(),
  idleCheckIntervalMs = DEFAULT_IDLE_CHECK_INTERVAL_MS,
  kdfIterations = KDF_DEFAULT_ITERATIONS,
  minKdfIterations = KDF_MIN_ITERATIONS,
  writeFileImpl = writeFileAtomic,
  unlinkFileImpl = (p) => fs.rmSync(p, { force: true }),
  log = () => {},
} = {}) {
  if (!vaultFilePath) {
    throw new TypeError('vaultFilePath is required');
  }
  const effectiveMinIterations = Number.isInteger(minKdfIterations) ? minKdfIterations : KDF_MIN_ITERATIONS;
  const effectiveKdfIterations = Math.max(effectiveMinIterations, Number(kdfIterations || KDF_DEFAULT_ITERATIONS));
  const resolvedVaultPath = path.resolve(String(vaultFilePath));
  const pendingVaultPath = `${resolvedVaultPath}.migration.json`;
  const emitter = new EventEmitter();

  let vault = null;
  let pendingMigration = null;
  let migrationControl = '';
  let corrupt = false;
  let corruptError = '';
  let locked = false;
  let lockReason = '';
  let activeDek = null; // Buffer kept ONLY in main-process memory while unlocked
  let backendSynced = false;
  let backendError = '';
  let controlCounter = 0;
  let backendGeneration = 0;
  let lockGeneration = 0;
  let sessionBlocked = true;
  let coldUnlockTimeoutMs;
  let sessionOperation = Promise.resolve();
  let hotkeyError = '';
  let registeredHotkey = null;

  let failedAttempts = 0;
  let lockedUntilMs = 0;
  let idleTimer = null;
  let disposed = false;

  const savedPopoutTitles = new WeakMap();
  const contentProtectedPopouts = new WeakSet();

  if (typeof onLockStateChange === 'function') {
    emitter.on('stateChanged', onLockStateChange);
  }

  function clearActiveDek() {
    if (activeDek) {
      zeroBuffer(activeDek);
      activeDek = null;
    }
  }

  function readLocalRecord(file) {
    let entry;
    try {
      entry = fs.lstatSync(file);
    } catch (err) {
      if (err.code === 'ENOENT') return undefined;
      throw err;
    }
    if (!entry.isFile()) throw new AppLockError('APP_LOCK_VAULT_CORRUPT', '应用锁配置不是常规文件');
    return JSON.parse(fs.readFileSync(file, 'utf8').replace(/^\uFEFF/, ''));
  }

  function outputIdentity() {
    const dir = getOutputDir();
    return dir ? fs.realpathSync.native(dir) : '';
  }

  function loadVaultFromDisk() {
    vault = pendingMigration = null;
    corrupt = false;
    corruptError = '';
    backendSynced = false;
    try {
      const record = readLocalRecord(resolvedVaultPath);
      if (record !== undefined) vault = validateVaultRecord(record, effectiveMinIterations);
      const pending = readLocalRecord(pendingVaultPath);
      if (pending !== undefined) {
        if (!pending || pending.version !== 1 || pending.outputDir !== outputIdentity()) {
          throw new AppLockError('APP_LOCK_VAULT_CORRUPT', '凭据迁移记录损坏或属于其他输出目录');
        }
        const previous = pending.previous === null ? null : validateVaultRecord(pending.previous, effectiveMinIterations);
        const next = pending.next === null ? null : validateVaultRecord(pending.next, effectiveMinIterations);
        if ((!previous && !next) || previous?.keyId === next?.keyId ||
            ![previous, next].some(record => JSON.stringify(vault) === JSON.stringify(record))) {
          throw new AppLockError('APP_LOCK_VAULT_CORRUPT', '凭据迁移记录与当前桌面配置不一致');
        }
        pendingMigration = { previous, next };
      }
      locked = Boolean(vault || pendingMigration);
      lockReason = pendingMigration ? 'migration' : locked ? 'startup' : '';
    } catch (err) {
      corrupt = true;
      corruptError = err?.message || '应用锁配置文件已损坏或被篡改';
      locked = true;
      lockReason = 'corrupt';
      backendSynced = false;
      clearActiveDek();
    }
  }

  function getRateLimitSnapshot() {
    const now = nowFn();
    const retryAfterMs = lockedUntilMs > now ? lockedUntilMs - now : 0;
    const remainingAttempts =
      failedAttempts < RATE_LIMIT_FREE_ATTEMPTS
        ? RATE_LIMIT_FREE_ATTEMPTS - failedAttempts
        : 0;
    return {
      failedAttempts,
      remainingAttempts,
      lockedUntilMs: retryAfterMs > 0 ? lockedUntilMs : 0,
      retryAfterMs,
    };
  }

  function getState() {
    return {
      enabled: Boolean(vault?.enabled || pendingMigration) || corrupt,
      locked: Boolean(locked),
      corrupt: Boolean(corrupt),
      corruptError: String(corruptError || ''),
      lockReason: String(lockReason || ''),
      policy: vault ? { ...vault.policy } : { ...DEFAULT_POLICY },
      hasRecovery: Boolean(vault?.recovery),
      recoveryQuestion: vault?.recovery ? vault.recovery.question : '',
      hotkeyError: String(hotkeyError || ''),
      rateLimit: getRateLimitSnapshot(),
      keyId: vault ? vault.keyId : '',
      backendSynced: Boolean(backendSynced),
      migrationPending: Boolean(pendingMigration),
      backendError: String(backendError || ''),
      updatedAt: vault ? vault.updatedAt : '',
    };
  }

  function applyPopoutMasking(isNowLocked) {
    let popouts;
    try {
      popouts = getPopoutWindows();
    } catch {
      log('[app-lock] cannot enumerate session windows for masking');
      return;
    }
    for (const win of popouts) {
      if (isNowLocked && !savedPopoutTitles.has(win)) {
        try {
          savedPopoutTitles.set(win, win.getTitle());
        } catch {
          log('[app-lock] cannot read session title');
        }
      }
      try {
        if (isNowLocked) win.setTitle(LOCKED_POPOUT_TITLE);
        else if (savedPopoutTitles.has(win)) {
          win.setTitle(savedPopoutTitles.get(win));
          savedPopoutTitles.delete(win);
        }
      } catch {
        log(`[app-lock] cannot ${isNowLocked ? 'mask' : 'restore'} session title`);
      }
      try {
        if (isNowLocked) {
          win.setContentProtection(true);
          contentProtectedPopouts.add(win);
        } else if (contentProtectedPopouts.has(win)) {
          win.setContentProtection(false);
          contentProtectedPopouts.delete(win);
        }
      } catch {
        log(`[app-lock] cannot ${isNowLocked ? 'enable' : 'release'} session content protection`);
      }
    }
  }

  function broadcastState() {
    const state = getState();
    applyPopoutMasking(state.enabled && state.locked);
    emitter.emit('stateChanged', state);
    return state;
  }

  async function callBackend(endpointPath, { method = 'POST', body = undefined, keyId = '', timeoutMs = 5000 } = {}) {
    if (typeof fetchImpl !== 'function') {
      throw new AppLockError('APP_LOCK_BACKEND_UNREACHABLE', '当前环境缺少 HTTP 客户端，无法连接本地后端');
    }
    const origin = new URL(getBackendOrigin());
    const control = getBackendControl();
    if (origin.protocol !== 'http:' || origin.hostname !== '127.0.0.1' || origin.username || origin.password ||
        origin.pathname !== '/' || origin.search || origin.hash || typeof control !== 'string' || !/^[a-f0-9]{64}$/.test(control)) {
      throw new AppLockError('APP_LOCK_CONTROL_FORBIDDEN', '本地后端的应用锁控制连接未配置');
    }
    const url = `${origin.origin}${endpointPath}`;
    const packet = sealControlRequest(control, ++controlCounter, method, endpointPath, body);
    let response;
    try {
      response = await fetchImpl(url, {
        method,
        redirect: 'error',
        signal: AbortSignal.timeout(timeoutMs),
        headers: { [REQUEST_HEADER]: packet },
      });
    } catch (err) {
      throw new AppLockError('APP_LOCK_BACKEND_UNREACHABLE', `无法连接本地后端凭据服务：${err?.message || err}`);
    }

    let payload;
    try {
      payload = await readControlReceipt(control, packet, response);
    } catch (err) {
      throw new AppLockError('APP_LOCK_BACKEND_UNVERIFIED', '本地后端未提供有效的应用锁回执', { cause: err });
    }

    if (!response.ok) {
      const code = String(payload?.code || (response.status === 409 ? 'APP_LOCK_VAULT_CORRUPT' : 'APP_LOCK_BACKEND_ERROR'));
      const detail = String(payload?.detail || `后端凭据服务返回 HTTP ${response.status}`);
      throw new AppLockError(code, detail);
    }
    if (endpointPath.endsWith('/session/shutdown')) {
      if (payload?.ok !== true || payload.accepted !== true) {
        throw new AppLockError('APP_LOCK_BACKEND_ERROR', '后端未确认退出请求');
      }
      return payload;
    }
    const status = method === 'GET' ? payload : payload?.status;
    const hasStatus = typeof status?.enabled === 'boolean' && typeof status.locked === 'boolean' &&
      typeof status.corrupt === 'boolean' && typeof status.key_id === 'string';
    const confirmed = hasStatus && (method === 'GET' || payload?.ok === true && !status.corrupt && status.migration_incomplete !== true &&
      (endpointPath.endsWith('/session/lock') ? status.enabled && status.locked && status.key_id === keyId :
      endpointPath.endsWith('/vault/recover') ? ['none', 'rolled_back', 'committed'].includes(payload.recovery) &&
        status.enabled === status.locked && (status.enabled ? /^[A-Za-z0-9_-]{8,64}$/.test(status.key_id) : status.key_id === '') :
      endpointPath.endsWith('/startup/approve') ? !status.enabled && !status.locked && !status.key_id :
        status.enabled && !status.locked && status.key_id === body?.key_id));
    if (!confirmed) {
      throw new AppLockError('APP_LOCK_BACKEND_ERROR', '后端未确认应用锁目标状态');
    }
    return payload;
  }

  function queueSessionOperation(run) {
    const result = sessionOperation.then(run, run);
    sessionOperation = result;
    return result;
  }

  function assertCurrentSession(connection, intent = lockGeneration) {
    if (disposed || connection !== backendGeneration || intent !== lockGeneration) {
      throw new AppLockError('APP_LOCK_OPERATION_SUPERSEDED', '后端连接或锁定状态已变更，请重新操作');
    }
  }

  function setLocalLocked(reason) {
    ++lockGeneration;
    clearActiveDek();
    locked = true;
    lockReason = reason;
    backendSynced = false;
    stopIdleTimer();
  }

  function backendDisconnected(reason = backendError) {
    ++backendGeneration;
    sessionBlocked = true;
    coldUnlockTimeoutMs = undefined;
    backendSynced = false;
    backendError = reason;
    if (vault?.enabled || pendingMigration || corrupt) setLocalLocked('backend_disconnected');
    return broadcastState();
  }

  async function failUnconfirmedSession(err, connection) {
    if (disposed || connection !== backendGeneration) return;
    backendDisconnected(err.message);
    if (onBackendSessionUnknown) await onBackendSessionUnknown(err);
  }

  function backgroundLock(reason) {
    void lock(reason).catch(err => log(`[app-lock] ${reason} lock failed: ${err.message}`));
  }

  function unregisterLockHotkey() {
    adoptLockHotkey(null);
  }

  function prepareLockHotkey(nextHotkey) {
    let desired;
    try {
      if (typeof nextHotkey !== 'string') throw new TypeError('锁屏快捷键必须为字符串');
      desired = validateHotkeyAccelerator(nextHotkey);
    } catch (error) {
      throw new AppLockError('APP_LOCK_INVALID_POLICY', error.message);
    }
    if (!desired) return null;
    if (!desired.includes('+')) {
      throw new AppLockError('APP_LOCK_INVALID_POLICY', '锁屏快捷键必须包含修饰键');
    }
    const identity = acceleratorIdentity(desired);
    if (getReservedAccelerators().some(key => acceleratorIdentity(key) === identity)) {
      throw new AppLockError('APP_LOCK_HOTKEY_CONFLICT', `锁屏快捷键 ${desired} 与应用内置快捷方式或显示/隐藏窗口快捷键冲突`);
    }
    if (registeredHotkey?.identity === identity) return registeredHotkey;
    const prepared = { accelerator: desired, identity };
    let ok;
    try {
      ok = globalShortcut.register(desired, () => {
        if (registeredHotkey === prepared) backgroundLock('hotkey');
      });
    } catch (err) {
      throw new AppLockError('APP_LOCK_HOTKEY_CONFLICT', `注册锁屏快捷键 ${desired} 失败：${err.message}`);
    }
    if (!ok) {
      throw new AppLockError('APP_LOCK_HOTKEY_CONFLICT', `锁屏快捷键 ${desired} 已被系统或其他应用占用，请更换组合键`);
    }
    return prepared;
  }

  function adoptLockHotkey(prepared) {
    const previous = registeredHotkey;
    registeredHotkey = prepared;
    hotkeyError = '';
    if (previous && previous !== prepared) {
      try {
        globalShortcut.unregister(previous.accelerator);
      } catch (error) {
        hotkeyError = `锁定快捷键已更新，但无法释放旧快捷键 ${previous.accelerator}：${error.message}`;
        log(`[app-lock] ${hotkeyError}`);
      }
    }
  }

  function stopIdleTimer() {
    if (idleTimer !== null) {
      clearInterval(idleTimer);
      idleTimer = null;
    }
  }

  function checkIdleTick() {
    if (disposed || corrupt || !vault?.enabled || locked) return;
    const timeoutMin = vault.policy.idleTimeoutMinutes;
    if (!timeoutMin) return;
    try {
      const seconds = powerMonitor.getSystemIdleTime();
      if (!Number.isFinite(seconds) || seconds < 0) throw new Error('系统返回了无效的空闲时间');
      if (seconds >= timeoutMin * 60) backgroundLock('idle');
    } catch (error) {
      log(`[app-lock] cannot read system idle time: ${error.message}`);
      backgroundLock('idle_monitor_error');
    }
  }

  function refreshIdleTimer() {
    stopIdleTimer();
    if (disposed || corrupt || !vault?.enabled || locked) return;
    if (!vault.policy.idleTimeoutMinutes) return;
    idleTimer = setInterval(checkIdleTick, Math.max(50, Number(idleCheckIntervalMs || DEFAULT_IDLE_CHECK_INTERVAL_MS)));
    if (typeof idleTimer.unref === 'function') {
      idleTimer.unref();
    }
  }

  function assertNotCorrupt() {
    if (corrupt) {
      throw new AppLockError(
        'APP_LOCK_VAULT_CORRUPT',
        corruptError || '应用锁配置文件已损坏，已拒绝操作以保护原数据'
      );
    }
  }

  function assertNotRateLimited() {
    const now = nowFn();
    if (lockedUntilMs > now) {
      const retryAfterMs = lockedUntilMs - now;
      const secs = Math.max(1, Math.ceil(retryAfterMs / 1000));
      throw new AppLockError(
        'APP_LOCK_RATE_LIMITED',
        `密码错误次数过多，请在 ${secs} 秒后重试`,
        { retryAfterMs, remainingAttempts: 0 }
      );
    }
  }

  function recordUnlockFailure() {
    failedAttempts += 1;
    const cooldown = cooldownMsForFailures(failedAttempts);
    if (cooldown > 0) {
      lockedUntilMs = nowFn() + cooldown;
    }
    const snap = getRateLimitSnapshot();
    broadcastState();
    return snap;
  }

  function resetRateLimit() {
    failedAttempts = 0;
    lockedUntilMs = 0;
  }

  async function verifyPasswordAndUnwrapDek(password) {
    assertNotCorrupt();
    if (!vault || !vault.enabled) {
      throw new AppLockError('APP_LOCK_NOT_ENABLED', '当前未启用应用锁');
    }
    assertNotRateLimited();
    if (typeof password !== 'string' || password.length === 0) {
      throw new AppLockError('APP_LOCK_INVALID_PASSWORD', '请输入应用锁密码');
    }

    const currentVault = vault;
    const connection = backendGeneration;
    const intent = lockGeneration;
    const salt = decodeStrictBase64(currentVault.kdf.salt, 'KDF salt');
    const kek = await deriveKek(password, salt, currentVault.kdf.iterations, effectiveMinIterations);
    let dek;
    try {
      assertCurrentSession(connection, intent);
      dek = unsealBuffer(currentVault.wrappedDek, kek, AAD_DEK_WRAP, 'APP_LOCK_INVALID_PASSWORD');
    } catch (err) {
      zeroBuffer(kek);
      if (err instanceof AppLockError && err.code === 'APP_LOCK_INVALID_PASSWORD') {
        const snap = recordUnlockFailure();
        if (snap.retryAfterMs > 0) {
          const secs = Math.max(1, Math.ceil(snap.retryAfterMs / 1000));
          throw new AppLockError(
            'APP_LOCK_RATE_LIMITED',
            `应用锁密码错误，尝试次数过多，请在 ${secs} 秒后重试`,
            { retryAfterMs: snap.retryAfterMs, remainingAttempts: 0 }
          );
        }
        throw new AppLockError(
          'APP_LOCK_INVALID_PASSWORD',
          `应用锁密码错误（还可尝试 ${snap.remainingAttempts} 次）`,
          { remainingAttempts: snap.remainingAttempts }
        );
      }
      throw err;
    }
    zeroBuffer(kek);

    if (dek.length !== KEY_BYTES) {
      zeroBuffer(dek);
      throw new AppLockError('APP_LOCK_VAULT_CORRUPT', '解封后的加密密钥长度异常');
    }

    try {
      const canary = unsealBuffer(currentVault.canary, dek, AAD_CANARY, 'APP_LOCK_VAULT_CORRUPT').toString('utf8');
      if (canary !== CANARY_PLAINTEXT) {
        throw new AppLockError('APP_LOCK_VAULT_CORRUPT', '应用锁金丝雀校验值不匹配');
      }
    } catch (err) {
      zeroBuffer(dek);
      throw err;
    }

    return dek;
  }

  async function buildRecoveryRecord(dek, question, answer) {
    const normalizedQuestion = validateRecoveryQuestion(question);
    const normalizedAnswer = validateRecoveryAnswer(answer);
    const recoverySalt = crypto.randomBytes(KDF_SALT_BYTES);
    const recoveryKek = await deriveKek(
      normalizedAnswer,
      recoverySalt,
      effectiveKdfIterations,
      effectiveMinIterations
    );
    let wrappedDek;
    try {
      wrappedDek = sealBuffer(dek, recoveryKek, AAD_RECOVERY_DEK_WRAP);
    } finally {
      zeroBuffer(recoveryKek);
    }
    return {
      question: normalizedQuestion,
      kdf: {
        alg: KDF_ALGORITHM,
        iterations: effectiveKdfIterations,
        salt: recoverySalt.toString('base64'),
        keyLen: KEY_BYTES,
      },
      wrappedDek,
    };
  }

  async function verifyRecoveryAnswerAndUnwrapDek(answer) {
    assertNotCorrupt();
    if (!vault || !vault.enabled) {
      throw new AppLockError('APP_LOCK_NOT_ENABLED', '当前未启用应用锁');
    }
    if (!vault.recovery) {
      throw new AppLockError('APP_LOCK_RECOVERY_NOT_CONFIGURED', '当前尚未设置密保问题，无法通过密保修改密码');
    }
    assertNotRateLimited();
    const normalizedAnswer = typeof answer === 'string' ? answer.trim() : '';
    if (!normalizedAnswer) {
      throw new AppLockError('APP_LOCK_INVALID_RECOVERY_ANSWER', '请输入密保答案');
    }

    const currentVault = vault;
    const connection = backendGeneration;
    const intent = lockGeneration;
    const salt = decodeStrictBase64(currentVault.recovery.kdf.salt, 'Recovery KDF salt');
    const recoveryKek = await deriveKek(
      normalizedAnswer,
      salt,
      currentVault.recovery.kdf.iterations,
      effectiveMinIterations
    );
    let dek;
    try {
      assertCurrentSession(connection, intent);
      dek = unsealBuffer(
        currentVault.recovery.wrappedDek,
        recoveryKek,
        AAD_RECOVERY_DEK_WRAP,
        'APP_LOCK_INVALID_RECOVERY_ANSWER'
      );
    } catch (err) {
      zeroBuffer(recoveryKek);
      if (err instanceof AppLockError && err.code === 'APP_LOCK_INVALID_RECOVERY_ANSWER') {
        const snap = recordUnlockFailure();
        if (snap.retryAfterMs > 0) {
          const secs = Math.max(1, Math.ceil(snap.retryAfterMs / 1000));
          throw new AppLockError(
            'APP_LOCK_RATE_LIMITED',
            `密保答案错误，尝试次数过多，请在 ${secs} 秒后重试`,
            { retryAfterMs: snap.retryAfterMs, remainingAttempts: 0 }
          );
        }
        throw new AppLockError(
          'APP_LOCK_INVALID_RECOVERY_ANSWER',
          `密保答案错误（还可尝试 ${snap.remainingAttempts} 次）`,
          { remainingAttempts: snap.remainingAttempts }
        );
      }
      throw err;
    }
    zeroBuffer(recoveryKek);

    if (dek.length !== KEY_BYTES) {
      zeroBuffer(dek);
      throw new AppLockError('APP_LOCK_VAULT_CORRUPT', '解封后的加密密钥长度异常');
    }

    try {
      const canary = unsealBuffer(currentVault.canary, dek, AAD_CANARY, 'APP_LOCK_VAULT_CORRUPT').toString('utf8');
      if (canary !== CANARY_PLAINTEXT) {
        throw new AppLockError('APP_LOCK_VAULT_CORRUPT', '应用锁金丝雀校验值不匹配');
      }
    } catch (err) {
      zeroBuffer(dek);
      throw err;
    }

    return dek;
  }

  function captureMigrationIntent(authorize) {
    assertNotCorrupt();
    if (pendingMigration) throw new AppLockError('APP_LOCK_MIGRATION_PENDING', '上一次凭据迁移尚未恢复，请重新打开应用');
    if (!runOfflineMigration) throw new AppLockError('APP_LOCK_MAINTENANCE_UNAVAILABLE', '当前未连接凭据维护进程');
    authorize?.();
    return { previous: vault, connection: backendGeneration, intent: lockGeneration, authorize };
  }

  function promoteMigrationVault(selected) {
    if (selected) writeFileImpl(resolvedVaultPath, JSON.stringify(selected, null, 2));
    else unlinkFileImpl(resolvedVaultPath);
    unlinkFileImpl(pendingVaultPath);
    vault = selected;
    pendingMigration = null;
    migrationControl = '';
    resetRateLimit();
  }

  function commitVaultMigration({ previous, connection, intent, authorize }, next, body) {
    return queueSessionOperation(async () => {
      assertCurrentSession(connection, intent);
      if (pendingMigration || previous !== vault) {
        throw new AppLockError('APP_LOCK_MIGRATION_PENDING', '凭据迁移状态已变更，请重新打开应用');
      }
      authorize?.();
      if (body.mode === 'unseal') {
        const status = await callBackend('/api/app-lock/status', { method: 'GET' });
        assertCurrentSession(connection, intent);
        authorize?.();
        if (!status.enabled || status.locked || status.corrupt || status.key_id !== previous.keyId ||
            typeof status.memory_retained !== 'boolean') {
          throw new AppLockError('APP_LOCK_BACKEND_ERROR', '无法确认加密联系人记忆状态，未停用应用锁。');
        }
        if (status.memory_retained) {
          throw new AppLockError('APP_LOCK_MEMORY_RETAINED', '仍有加密联系人记忆。请先在私聊详情中按需导出并清空记忆，再关闭应用锁。');
        }
      }
      writeFileImpl(pendingVaultPath, JSON.stringify({ version: 1, outputDir: outputIdentity(), previous, next }, null, 2));
      pendingMigration = { previous, next };
      migrationControl = getBackendControl();
      setLocalLocked('migration');
      sessionBlocked = true;
      const pending = pendingMigration;
      broadcastState();
      try {
        await runOfflineMigration(body);
      } catch (err) {
        backendError = err.message;
        broadcastState();
        throw err;
      }
      if (disposed || pending !== pendingMigration) {
        throw new AppLockError('APP_LOCK_OPERATION_SUPERSEDED', '凭据维护已结束，但当前桌面会话已变更');
      }
      // Confirm with a newly spawned ordinary backend outside this queue.
      return { enabled: Boolean(next), keyId: next?.keyId ?? '' };
    });
  }

  async function completeVaultMigration(intent, next, body) {
    const expected = await commitVaultMigration(intent, next, body);
    // Startup confirmation uses sessionOperation itself, so it must run after commit releases it.
    return resumeAfterOfflineMigration ? resumeAfterOfflineMigration(expected) : expected;
  }

  async function enable({ password, recoveryQuestion, recoveryAnswer } = {}, authorize) {
    const migration = captureMigrationIntent(authorize);
    if (vault && vault.enabled) {
      throw new AppLockError('APP_LOCK_ALREADY_ENABLED', '应用锁已启用，请使用修改密码功能');
    }
    validatePasswordInput(password, '应用锁密码');
    const normalizedQuestion = validateRecoveryQuestion(recoveryQuestion);
    const normalizedAnswer = validateRecoveryAnswer(recoveryAnswer);
    const dek = crypto.randomBytes(KEY_BYTES);
    const keyId = crypto.randomBytes(8).toString('hex');
    const salt = crypto.randomBytes(KDF_SALT_BYTES);

    try {
      const kek = await deriveKek(password, salt, effectiveKdfIterations, effectiveMinIterations);
      let wrappedDek;
      try {
        wrappedDek = sealBuffer(dek, kek, AAD_DEK_WRAP);
      } finally {
        zeroBuffer(kek);
      }
      const canary = sealBuffer(Buffer.from(CANARY_PLAINTEXT, 'utf8'), dek, AAD_CANARY);
      const recovery = await buildRecoveryRecord(dek, normalizedQuestion, normalizedAnswer);

      const nextVault = {
        version: VAULT_FILE_VERSION,
        enabled: true,
        keyId,
        kdf: {
          alg: KDF_ALGORITHM,
          iterations: effectiveKdfIterations,
          salt: salt.toString('base64'),
          keyLen: KEY_BYTES,
        },
        wrappedDek,
        canary,
        policy: { ...DEFAULT_POLICY },
        recovery,
        updatedAt: nowIso(nowFn),
      };

      const dekB64 = dek.toString('base64');
      return await completeVaultMigration(migration, nextVault, {
        mode: 'seal', new_key_b64: dekB64, new_key_id: keyId,
      });
    } finally {
      zeroBuffer(dek);
    }
  }

  async function disable({ password } = {}, authorize) {
    const migration = captureMigrationIntent(authorize);
    const currentDek = await verifyPasswordAndUnwrapDek(password);
    try {
      return await completeVaultMigration(migration, null, {
        mode: 'unseal',
        current_key_b64: currentDek.toString('base64'),
        current_key_id: migration.previous.keyId,
      });
    } finally {
      zeroBuffer(currentDek);
    }
  }

  async function changePassword({ currentPassword, newPassword, recoveryQuestion, recoveryAnswer } = {}, authorize) {
    const migration = captureMigrationIntent(authorize);
    validatePasswordInput(newPassword, '新密码');
    if (currentPassword === newPassword) {
      throw new AppLockError('APP_LOCK_WEAK_PASSWORD', '新密码不能与当前密码相同');
    }
    const normalizedQuestion = validateRecoveryQuestion(recoveryQuestion);
    const normalizedAnswer = validateRecoveryAnswer(recoveryAnswer);

    const oldDek = await verifyPasswordAndUnwrapDek(currentPassword);
    const previousVault = migration.previous;
    const newDek = crypto.randomBytes(KEY_BYTES);
    const newKeyId = crypto.randomBytes(8).toString('hex');
    const newSalt = crypto.randomBytes(KDF_SALT_BYTES);

    try {
      const newKek = await deriveKek(newPassword, newSalt, effectiveKdfIterations, effectiveMinIterations);
      let wrappedDek;
      try {
        wrappedDek = sealBuffer(newDek, newKek, AAD_DEK_WRAP);
      } finally {
        zeroBuffer(newKek);
      }
      const recovery = await buildRecoveryRecord(newDek, normalizedQuestion, normalizedAnswer);
      const nextVault = {
        version: VAULT_FILE_VERSION,
        enabled: true,
        policy: previousVault.policy,
        keyId: newKeyId,
        kdf: {
          alg: KDF_ALGORITHM, iterations: effectiveKdfIterations, salt: newSalt.toString('base64'), keyLen: KEY_BYTES,
        },
        wrappedDek,
        canary: sealBuffer(Buffer.from(CANARY_PLAINTEXT, 'utf8'), newDek, AAD_CANARY),
        recovery,
        updatedAt: nowIso(nowFn),
      };
      const outcome = await completeVaultMigration(migration, nextVault, {
        mode: 'rekey',
        current_key_b64: oldDek.toString('base64'),
        current_key_id: previousVault.keyId,
        new_key_b64: newDek.toString('base64'),
        new_key_id: newKeyId,
      });
      resetRateLimit();
      return outcome;
    } finally {
      zeroBuffer(oldDek);
      zeroBuffer(newDek);
    }
  }

  async function resetPasswordWithRecovery({ recoveryAnswer, newPassword } = {}, authorize) {
    const migration = captureMigrationIntent(authorize);
    validatePasswordInput(newPassword, '新密码');
    const normalizedAnswer = validateRecoveryAnswer(recoveryAnswer);

    const oldDek = await verifyRecoveryAnswerAndUnwrapDek(normalizedAnswer);
    const previousVault = migration.previous;
    const newDek = crypto.randomBytes(KEY_BYTES);
    const newKeyId = crypto.randomBytes(8).toString('hex');
    const newSalt = crypto.randomBytes(KDF_SALT_BYTES);

    try {
      const newKek = await deriveKek(newPassword, newSalt, effectiveKdfIterations, effectiveMinIterations);
      let wrappedDek;
      try {
        wrappedDek = sealBuffer(newDek, newKek, AAD_DEK_WRAP);
      } finally {
        zeroBuffer(newKek);
      }
      const recovery = await buildRecoveryRecord(newDek, previousVault.recovery.question, normalizedAnswer);
      const nextVault = {
        version: VAULT_FILE_VERSION,
        enabled: true,
        policy: previousVault.policy,
        keyId: newKeyId,
        kdf: {
          alg: KDF_ALGORITHM, iterations: effectiveKdfIterations, salt: newSalt.toString('base64'), keyLen: KEY_BYTES,
        },
        wrappedDek,
        canary: sealBuffer(Buffer.from(CANARY_PLAINTEXT, 'utf8'), newDek, AAD_CANARY),
        recovery,
        updatedAt: nowIso(nowFn),
      };
      const outcome = await completeVaultMigration(migration, nextVault, {
        mode: 'rekey',
        current_key_b64: oldDek.toString('base64'),
        current_key_id: previousVault.keyId,
        new_key_b64: newDek.toString('base64'),
        new_key_id: newKeyId,
      });
      resetRateLimit();
      return outcome;
    } finally {
      zeroBuffer(oldDek);
      zeroBuffer(newDek);
    }
  }

  async function setRecovery({ currentPassword, recoveryQuestion, recoveryAnswer } = {}, authorize) {
    assertNotCorrupt();
    if (!vault || !vault.enabled) {
      throw new AppLockError('APP_LOCK_NOT_ENABLED', '请先启用应用锁后再设置密保问题');
    }
    if (locked) {
      throw new AppLockError('APP_LOCK_LOCKED', '请先解锁应用后再设置密保问题');
    }
    if (disposed || !backendSynced || pendingMigration) {
      throw new AppLockError('APP_LOCK_OPERATION_SUPERSEDED', '应用锁状态已变更，请重新打开设置');
    }
    authorize?.();
    const normalizedQuestion = validateRecoveryQuestion(recoveryQuestion);
    const normalizedAnswer = validateRecoveryAnswer(recoveryAnswer);

    const connection = backendGeneration;
    const intent = lockGeneration;
    const previousVault = vault;
    const currentDek = await verifyPasswordAndUnwrapDek(currentPassword);
    try {
      const recovery = await buildRecoveryRecord(currentDek, normalizedQuestion, normalizedAnswer);
      return await queueSessionOperation(async () => {
        assertCurrentSession(connection, intent);
        if (disposed || !backendSynced || pendingMigration || locked || vault !== previousVault) {
          throw new AppLockError('APP_LOCK_OPERATION_SUPERSEDED', '应用锁状态已变更，请重新打开设置');
        }
        authorize?.();
        const nextVault = { ...previousVault, recovery, updatedAt: nowIso(nowFn) };
        writeFileImpl(resolvedVaultPath, JSON.stringify(nextVault, null, 2));
        vault = nextVault;
        resetRateLimit();
        return broadcastState();
      });
    } finally {
      zeroBuffer(currentDek);
    }
  }

  async function completeUnlockWithDek(dek, connection, intent, currentVault, authorize) {
    try {
      return await queueSessionOperation(async () => {
        assertCurrentSession(connection, intent);
        if (sessionBlocked) throw new AppLockError('APP_LOCK_BACKEND_UNREACHABLE', '本地后端尚未完成应用锁核对');
        if (currentVault !== vault) throw new AppLockError('APP_LOCK_OPERATION_SUPERSEDED', '应用锁配置已变更，请重新操作');
        authorize?.();
        try {
          await callBackend('/api/app-lock/session/unlock', {
            body: { key_b64: dek.toString('base64'), key_id: currentVault.keyId },
            timeoutMs: coldUnlockTimeoutMs,
          });
        } catch (err) {
          await failUnconfirmedSession(err, connection);
          throw err;
        }
        assertCurrentSession(connection, intent);
        try {
          authorize?.();
        } catch (err) {
          await failUnconfirmedSession(err, connection);
          throw err;
        }
        coldUnlockTimeoutMs = undefined;
        clearActiveDek();
        activeDek = dek;
        locked = false;
        lockReason = '';
        backendSynced = true;
        backendError = '';
        resetRateLimit();
        try {
          adoptLockHotkey(prepareLockHotkey(vault.policy.lockHotkey));
        } catch (error) {
          hotkeyError = error.message;
          log(`[app-lock] ${hotkeyError}`);
        }
        refreshIdleTimer();
        return broadcastState();
      });
    } finally {
      if (activeDek !== dek) zeroBuffer(dek);
    }
  }

  async function unlock({ password } = {}, authorize) {
    const connection = backendGeneration;
    const intent = lockGeneration;
    const currentVault = vault;
    const dek = await verifyPasswordAndUnwrapDek(password);
    return completeUnlockWithDek(dek, connection, intent, currentVault, authorize);
  }

  async function lock(reason = 'manual') {
    assertNotCorrupt();
    if (!vault || !vault.enabled) {
      return getState();
    }
    const connection = backendGeneration;
    const keyId = vault.keyId;
    setLocalLocked(reason);
    const intent = lockGeneration;
    const result = queueSessionOperation(async () => {
      assertCurrentSession(connection);
      try {
        await callBackend('/api/app-lock/session/lock', { body: {}, keyId });
      } catch (err) {
        await failUnconfirmedSession(err, connection);
        throw err;
      }
      assertCurrentSession(connection, intent);
      backendSynced = true;
      backendError = '';
      return broadcastState();
    });
    broadcastState();
    return result;
  }

  async function updatePolicy(patch = {}) {
    assertNotCorrupt();
    if (!vault || !vault.enabled) {
      throw new AppLockError('APP_LOCK_NOT_ENABLED', '请先启用应用锁后再调整锁定策略');
    }
    if (locked) {
      throw new AppLockError('APP_LOCK_LOCKED', '请先解锁应用后再修改锁定策略');
    }

    if (disposed || !backendSynced || pendingMigration) {
      throw new AppLockError('APP_LOCK_OPERATION_SUPERSEDED', '应用锁状态已变更，请重新打开设置');
    }
    const nextPolicy = validatePolicy(patch, vault.policy);
    if (Object.hasOwn(patch, 'lockOnStartup')) {
      throw new AppLockError('APP_LOCK_INVALID_POLICY', '已启用应用锁时，每次启动都需要解锁');
    }
    const hasHotkey = Object.hasOwn(patch, 'lockHotkey');
    const nextVault = { ...vault, policy: nextPolicy, updatedAt: nowIso(nowFn) };
    const prepared = hasHotkey ? prepareLockHotkey(patch.lockHotkey) : registeredHotkey;
    try {
      writeFileImpl(resolvedVaultPath, JSON.stringify(nextVault, null, 2));
    } catch (error) {
      if (prepared && prepared !== registeredHotkey) {
        try {
          globalShortcut.unregister(prepared.accelerator);
        } catch (cleanupError) {
          throw new Error(`${error.message}；同时无法释放候选快捷键：${cleanupError.message}`, {
            cause: new AggregateError([error, cleanupError]),
          });
        }
      }
      throw error;
    }
    vault = nextVault;
    if (hasHotkey) adoptLockHotkey(prepared);
    refreshIdleTimer();
    return broadcastState();
  }

  function confirmBackendStartup({ timeoutMs, expected } = {}) {
    const connection = backendGeneration;
    return queueSessionOperation(async () => {
      assertCurrentSession(connection);
      assertNotCorrupt();
      if (pendingMigration && migrationControl && migrationControl === getBackendControl()) {
        throw new AppLockError('APP_LOCK_MIGRATION_NEEDS_RESTART', '上次迁移的后端进程尚未更换，拒绝判断迁移结果');
      }
      let status = await callBackend('/api/app-lock/status', { method: 'GET' });
      assertCurrentSession(connection);
      if (status.migration_incomplete === true) {
        ({ status } = await callBackend('/api/app-lock/vault/recover', { timeoutMs }));
        assertCurrentSession(connection);
      }
      if (expected && (status.enabled !== expected.enabled || status.key_id !== expected.keyId)) {
        throw new AppLockError('APP_LOCK_MIGRATION_OUTCOME_MISMATCH', '新后端未确认预期的凭据迁移结果');
      }
      if (pendingMigration && !status.corrupt && status.migration_incomplete !== true && status.enabled === status.locked) {
        const selected = [pendingMigration.previous, pendingMigration.next].find(record =>
          status.enabled === Boolean(record) && status.key_id === (record?.keyId ?? ''));
        if (selected !== undefined) {
          promoteMigrationVault(selected);
        }
      }
      if (pendingMigration || status.corrupt || status.migration_incomplete === true ||
          status.enabled !== Boolean(vault?.enabled) || status.key_id !== (vault?.keyId ?? '') ||
          (!status.enabled && status.locked)) {
        throw new AppLockError('APP_LOCK_VAULT_MISMATCH', '桌面与后端的凭据库状态不一致，已阻止启动');
      }
      if (status.enabled) {
        setLocalLocked('startup');
        broadcastState();
        if (!status.locked) await callBackend('/api/app-lock/session/lock', { body: {}, keyId: status.key_id });
        assertCurrentSession(connection);
        coldUnlockTimeoutMs = timeoutMs;
        sessionBlocked = false;
        backendSynced = true;
        backendError = '';
        return broadcastState();
      }
      await callBackend('/api/app-lock/startup/approve', { timeoutMs });
      assertCurrentSession(connection);
      sessionBlocked = false;
      backendSynced = true;
      backendError = '';
      locked = false;
      lockReason = '';
      return broadcastState();
    });
  }

  async function handleMinimizeToTray() {
    if (corrupt || !vault?.enabled || locked) return false;
    if (!vault.policy?.lockOnMinimizeToTray) return false;
    await lock('minimize_to_tray');
    return true;
  }

  function reloadFromDisk() {
    backendDisconnected('');
    stopIdleTimer();
    unregisterLockHotkey();
    loadVaultFromDisk();
    return broadcastState();
  }

  function dispose() {
    disposed = true;
    stopIdleTimer();
    unregisterLockHotkey();
    clearActiveDek();
    emitter.removeAllListeners();
  }

  // Initial synchronous vault inspection (fail-closed if corrupt).
  loadVaultFromDisk();

  return {
    isLocked: () => Boolean(locked),
    isEnabled: () => Boolean(vault?.enabled || pendingMigration || corrupt),
    isCorrupt: () => Boolean(corrupt),
    getState,
    reloadFromDisk,
    enable,
    disable,
    changePassword,
    resetPasswordWithRecovery,
    setRecovery,
    unlock,
    lock,
    lockForSystemSession() {
      if (vault?.enabled && !sessionBlocked) return lock('screen_lock');
      ++lockGeneration;
    },
    requestBackendShutdown: () => callBackend('/api/app-lock/session/shutdown'),
    updatePolicy,
    backendDisconnected,
    confirmBackendStartup,
    handleMinimizeToTray,
    checkIdleTick,
    onLockStateChange(listener) {
      emitter.on('stateChanged', listener);
      return () => emitter.removeListener('stateChanged', listener);
    },
    dispose,
  };
}

module.exports = {
  VAULT_FILE_VERSION,
  KDF_ALGORITHM,
  KDF_MIN_ITERATIONS,
  KDF_DEFAULT_ITERATIONS,
  ALLOWED_IDLE_TIMEOUT_MINUTES,
  DEFAULT_POLICY,
  LOCKED_POPOUT_TITLE,
  AppLockError,
  assertUnsealedOutputDirectory,
  validatePolicy,
  validatePasswordInput,
  validateRecoveryQuestion,
  validateRecoveryAnswer,
  deriveKek,
  sealBuffer,
  unsealBuffer,
  createAppLockManager,
};
