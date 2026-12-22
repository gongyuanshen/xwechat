import { errorReferenceForCode } from '../lib/error-reference.js'

const STEP_TITLES = ['确认数据来源', '确认密钥状态', '校验快照读取', '检查发送通道']
const generationId = /^generation-[a-f0-9]{32}$/
const keySteps = {
  verified: { status: 'done', subtitle: '消息库与会话库首页已校验' },
  mismatch: { status: 'error', subtitle: '已保存密钥与库首页不匹配', action: '核对账号和数据来源，不要覆盖已有资料或分享密钥。' },
  missing_role: { status: 'warning', subtitle: '缺少消息库或会话库', action: '检查所选账号的原始目录是否完整。' },
  unsupported: { status: 'warning', subtitle: '库首页格式不受支持', action: '确认数据来源。已解密的备份请从“导入已有备份”打开。' },
}

export function runningDirectories(value) {
  const paths = value?.directories
  if (typeof value?.running !== 'boolean' || !Array.isArray(paths) || Object.keys(value).length !== 2 ||
      (!value.running && paths.length) || paths.some(path => typeof path !== 'string' ||
        !/^[a-z]:\\[^\\]/i.test(path) || path.slice(3).split('\\').some(part =>
          !part || /[. ]$/.test(part) || /[<>:"/|?*\x00-\x1f]/.test(part))) ||
      new Set(paths.map(path => path.toLowerCase())).size !== paths.length) {
    throw new Error('微信目录检测响应无效，请重新检测')
  }
  return value
}

export function readConnectionEvidence(account, info, refresh) {
  if (info?.status !== 'success' || info.account !== account ||
      typeof info.hasDecryptedDbs !== 'boolean' || typeof info.dbKeyPresent !== 'boolean' ||
      refresh?.account !== account || typeof refresh.refresh_available !== 'boolean' ||
      typeof refresh.running !== 'boolean' || typeof refresh.enabled !== 'boolean' ||
      (refresh.generation === null && (refresh.revision !== 0 || refresh.last_success_at !== null)) ||
      (refresh.generation !== null && (typeof refresh.generation !== 'string' || !generationId.test(refresh.generation) ||
        !Number.isSafeInteger(refresh.revision) || refresh.revision <= 0 ||
        typeof refresh.last_success_at !== 'string' || !Number.isFinite(Date.parse(refresh.last_success_at)))) ||
      (!refresh.refresh_available && (typeof refresh.unavailable_reason !== 'string' || !refresh.unavailable_reason.trim())) ||
      (refresh.error !== null && (typeof refresh.error?.message !== 'string' || !refresh.error.message.trim() ||
        (refresh.error.code != null && typeof refresh.error.code !== 'string')))) {
    throw new Error('读取通道响应缺少有效的账号或快照状态')
  }
  return {
    account,
    readable: info.hasDecryptedDbs,
    keyPresent: info.dbKeyPresent,
    published: refresh.generation !== null,
    configured: refresh.refresh_available,
    unavailableReason: refresh.refresh_available ? '' : refresh.unavailable_reason,
    running: refresh.running,
    enabled: refresh.enabled,
    refreshFailure: refresh.error ? { message: refresh.error.message, code: refresh.error.code } : null,
  }
}

export function sendConnectionEvidence(value) {
  if (typeof value?.running !== 'boolean' || typeof value.locked !== 'boolean' ||
      typeof value.window_found !== 'boolean' || typeof value.native?.ready !== 'boolean' ||
      typeof value.native.quarantined !== 'boolean' ||
      (value.native.error_code != null && (typeof value.native.error_code !== 'string' || !value.native.error_code.trim())) ||
      (value.native.account_matched !== null && typeof value.native.account_matched !== 'boolean')) {
    throw new Error('发送通道响应缺少有效的状态字段')
  }
  if (!value.running) return { status: 'warning', subtitle: '客户端未运行', action: '请启动微信并确认登录，再读取发送状态。' }
  if (value.locked) return { status: 'warning', subtitle: '系统已锁屏', action: '解锁 Windows 后再读取发送状态。' }
  if (!value.window_found) return { status: 'warning', subtitle: '未找到客户端窗口', action: '请打开微信主窗口，确认登录状态。' }
  if (value.native.quarantined || value.native.error_code) {
    const entry = errorReferenceForCode(value.native.quarantined ? 'WECHAT_NATIVE_PROCESS_QUARANTINED' : value.native.error_code)
    return entry?.category === 'sending'
      ? { status: 'error', subtitle: entry.title, code: entry.code, action: entry.actions[0] }
      : { status: 'error', subtitle: '通道报告错误', action: '请在设置中查看发送通道状态。' }
  }
  if (value.native.account_matched !== true) {
    return { status: 'warning', subtitle: value.native.account_matched === false ? '账号不匹配' : '账号尚未核对',
      action: '请核对微信登录账号和所选资料账号，在设置中查看通道状态。' }
  }
  if (value.native.abi_status !== 'supported') return { status: 'warning', subtitle: '版本适配尚未确认' }
  return value.native.ready ? { status: 'done', subtitle: '状态报告为可用' } : { status: 'warning', subtitle: '发送通道未就绪' }
}

export function keyConnectionEvidence(account, value) {
  const roles = value?.verified_roles
  if (!account || value?.account !== account || Object.keys(value).length !== 3 ||
      typeof value.status !== 'string' || !Object.hasOwn(keySteps, value.status) || !Array.isArray(roles) ||
      new Set(roles).size !== roles.length || [...roles].some(role => role !== 'message' && role !== 'session') ||
      (value.status === 'verified') !== (roles.length === 2)) {
    throw new Error('密钥校验响应缺少有效的账号、状态或库角色')
  }
  return keySteps[value.status]
}

export function connectionSteps({ read, send, keyCheck = {}, discovery = {} }) {
  const pending = subtitle => ({ status: 'pending', subtitle })
  let source = pending('选择目录或已有账号')
  let key = pending('尚未检查')
  let snapshot = pending('尚未检查')
  if (discovery.loading) source = { status: 'active', subtitle: '正在检测微信目录' }
  else if (discovery.error) source = { status: 'error', subtitle: '目录检测或选择失败' }
  else if (discovery.result && !discovery.result.directories.length) {
    source = { status: 'warning', subtitle: discovery.result.running ? '未确认资料目录' : '未发现运行中的微信' }
  }
  if (read.loading) {
    source = { status: 'active', subtitle: '正在读取账号资料' }
    snapshot = { status: 'active', subtitle: '正在查询快照状态' }
  } else if (read.error) {
    snapshot = { status: 'error', subtitle: '读取检查失败' }
  } else if (read.result) {
    const status = read.result
    source = status.configured
      ? { status: 'done', subtitle: '已绑定本机来源' }
      : { status: 'warning', subtitle: '无实时来源' }
    key = keyCheck.loading ? { status: 'active', subtitle: '正在校验数据库首页' } :
      keyCheck.error ? { status: 'error', subtitle: '密钥校验失败' } :
      keyCheck.result ?? { status: 'warning', subtitle: status.keyPresent ? '已保存，未重新校验' : '未报告已保存密钥' }
    if (status.refreshFailure) snapshot = { status: 'error', subtitle: status.readable ? '现有资料可读，同步失败' : '同步失败' }
    else if (status.running) snapshot = { status: 'active', subtitle: status.readable ? '现有资料可读，同步中' : '同步中，未确认可读' }
    else if (status.readable && status.published) snapshot = { status: 'done', subtitle: '本地可读，有快照发布记录' }
    else if (status.readable) snapshot = { status: 'warning', subtitle: '本地资料可读，未报告已发布快照' }
    else snapshot = { status: 'warning', subtitle: '未通过本地读取检查' }
  }
  const sending = send.loading ? { status: 'active', subtitle: '正在读取发送状态' } :
    send.error ? { status: 'error', subtitle: '发送状态读取失败' } : send.result ?? pending('未检查，与读取独立')
  return [source, key, snapshot, sending].map((step, index) => ({ ...step, title: STEP_TITLES[index] }))
}
