const GROUPS = [
  ['setup', '连接与数据准备', [
    ['WECHAT_DISCOVERY_UNSUPPORTED', '运行目录检测仅支持 Windows', '当前系统不支持检测运行目录。', ['手动选择资料目录，或导入已有备份。']],
    ['WECHAT_DISCOVERY_DENIED', '无法核对微信目录', '当前用户没有读取目录信息的权限。两个应用的 Windows 权限级别（UAC）可能不同。', ['确认两个应用在同一 Windows 用户会话中以普通权限运行，然后重新检测。']],
    ['WECHAT_DISCOVERY_CHANGED', '微信进程发生变化', '检测期间客户端退出或重启，之前的目录不能作为当前结果。', ['等待登录完成后重新检测。']],
    ['WECHAT_DISCOVERY_FAILED', '微信目录检测未完成', 'Windows 未能返回完整的目录检测结果。', ['确认当前用户会话可用，再手动重新检测或选择资料目录。']],
    [null, '未找到可导入的数据', '先确认选择的是自己的账号资料或完整的 xwechat 备份，不要把单个数据库当成备份包。', ['返回数据准备页，重新选择对应账号的目录或备份。']],
    [null, '密钥扫描失败或密钥不匹配', '检查账号与数据来源是否一致。微信未登录时，先回到微信确认登录状态。', ['不要在反馈中粘贴密钥。已有解密备份时，可使用导入备份入口。']],
    ['saved_key_check_invalid_account', '未指定有效的资料账号', '校验需要明确选择一个账号。', ['刷新账号列表，重新选择要检查的账号。']],
    ['saved_key_check_account_unavailable', '资料账号不可用', '后端无法打开所选账号的资料。', ['刷新账号列表，确认该账号的资料仍在当前数据目录中。']],
    ['saved_key_check_binding_unavailable', '缺少来源或已保存密钥', '本机来源与已保存密钥未能对应到所选账号。', ['重查读取状态。导入的备份可以直接浏览，不需要校验本机密钥。']],
    ['saved_key_check_source_changed', '校验期间来源发生变化', '来源或已保存密钥发生变化，本次检查结果已失效。', ['核对账号和目录，重查读取状态后再手动校验。']],
    ['saved_key_check_invalid_source', '本机来源不符合读取条件', '无法确认绑定目录及文件的身份或完整性。', ['核对原始目录是否被移动、替换或改成链接，不要把其他账号的文件复制进来。']],
    ['saved_key_check_read_failed', '数据库首页读取失败', '读取失败不代表密钥错误。', ['确认原始文件仍可访问且当前用户有读取权限，再手动校验。']],
    ['saved_key_check_key_store_failed', '已保存密钥读取失败', '密钥存储无法读取，不能据此判定密钥不存在。', ['保留现有凭据和备份，检查数据目录读取权限与应用锁状态。']],
  ]],
  ['snapshot', '快照与同步', [
    ['snapshot_build_failed', '快照构建失败', '新的快照未通过构建或校验，不能将候选文件当作可用快照。', ['记录提示中的阶段，检查数据来源、读取权限及剩余磁盘空间。', '保留已有快照，修复原因后重新构建。']],
    ['snapshot_refresh_failed', '快照同步失败', '同步可能在读取、构建、发布或归档阶段停止。仅凭此码不能判断有没有发布新版本。', ['先看提示中的失败阶段和最近成功时间。', '检查来源读取权限、磁盘空间及 xwechat 输出目录是否只读。处理后再重试同步。']],
    ['NEW_MESSAGE_DETECTION_FAILED', '新消息检测未完成', '这是快照发布后的检测故障，不表示快照发布失败；相关桌面通知可能缺失。', ['打开会话核对最新消息，并导出脱敏诊断用于排查检测阶段。']],
  ]],
  ['chat', '会话与本地存储', [
    ['SESSION_DETAIL_INVALID_USERNAME', '会话标识无效', '当前入口没有提供可用的会话标识。', ['回到会话列表，从实际会话重新打开详情。']],
    ['SESSION_DETAIL_CONTACT_DB_MISSING', '缺少联系人数据库', '选定账号的当前数据来源中缺少会话详情所需的数据。', ['检查账号是否选对，重新导入完整的备份或同步该账号。']],
    ['SESSION_DETAIL_MESSAGE_DB_MISSING', '缺少消息分片', '当前账号没有可供会话统计使用的消息分片。', ['重新核对导入内容；不要将另一账号的分片复制过来。']],
    ['SESSION_DETAIL_CONTACT_DB_CORRUPT', '联系人数据库不可读', '联系人表缺失、结构不受支持，或数据库无法读取。', ['保留原文件，使用可验证的备份或重新生成该账号的快照。']],
    ['SESSION_DETAIL_MESSAGE_DB_CORRUPT', '消息分片不可读', '至少一个消息分片缺少统计所需结构或无法读取，当前数量不可信。', ['保留原文件，检查导入或同步是否完整，再重新打开会话详情。']],
    ['SESSION_DETAIL_SESSION_DB_CORRUPT', '会话索引不可读', '无法从会话索引补齐基本资料。', ['确认使用同一版完整备份，不要混用不同快照的数据库。']],
    ['SESSION_DETAIL_CANCELLED', '会话统计已取消', '切换账号、会话或关闭页面会取消不再需要的统计。', ['需要结果时，在目标会话重新打开详情。']],
    ['storage_busy', '资料正在使用', '账号还有同步、读取或运行中的任务，当前不能清理。', ['让任务完成或在其入口正常停止，再重试清理。']],
    ['storage_cleanup_failed', '本地资料清理未完成', '清理中途失败，不应假定所有文件都已删除。', ['先刷新存储列表，核对实际剩余内容与提示，再决定是否继续。']],
  ]],
  ['sending', '发送与好友', [
    ['WECHAT_NATIVE_UNAVAILABLE', '发送组件不可用', '运行环境不可用或组件完整性校验失败。', ['检查 xwechat 安装是否完整，保留版本号和脱敏诊断包。']],
    ['WECHAT_NATIVE_IDENTITY_FAILED', '无法确认登录账号', '检测到的客户端无法唯一对应到所选资料账号。', ['确认微信已登录，并核对登录账号和所选资料账号。候选目录不代表账号已匹配。']],
    ['WECHAT_NATIVE_ACCOUNT_CHANGED', '登录账号不匹配', '微信登录账号和所选资料账号不一致，操作已中止。', ['核对账号，重新选择对应的资料账号后再读取状态。']],
    ['WECHAT_NATIVE_ABI_UNSUPPORTED', '微信版本暂不支持', '当前版本不在已支持的版本范围内。', ['在设置中核对微信版本和适配状态。已有本地资料仍可单独查看。']],
    ['WECHAT_NATIVE_ABI_UNVERIFIED', '版本适配未通过校验', '当前客户端的版本适配尚未通过验证。', ['记录微信和 xwechat 版本，在设置中导出脱敏诊断包。']],
    ['WECHAT_NATIVE_PROCESS_QUARANTINED', '发送通道已隔离', '上次清理未安全完成，当前微信进程已被隔离。', ['先核对上次操作的实际结果。正常重启微信后再核对账号和通道状态。'], true],
    ['WECHAT_NATIVE_BUSY', '发送通道忙', '其他操作仍在处理中。', ['等待已有操作结束，查看回执再决定下一步，不要重复提交。']],
    ['WECHAT_NATIVE_ATTACHMENT_UNSUPPORTED', '当前入口不能发送附件', '当前发送入口不支持图片或文件。', ['保留草稿；需要发送附件时，在微信客户端手动处理。']],
    ['WECHAT_NATIVE_SEND_REJECTED', '发送请求被拒绝', '微信服务端明确拒绝了此次发送。', ['保留草稿，核对微信中的会话状态和拒绝提示。']],
    ['WECHAT_NATIVE_SEND_UNKNOWN', '消息发送结果未明', '结果未知不是成功，也不是确认未发出。', ['到微信客户端核对实际结果，再回到回执选择对应的人工核销结果。'], true],
    ['WECHAT_FRIEND_REQUEST_CHANGED', '好友申请已变化', '申请可能已处理、已移除或内容已经变化。', ['刷新好友申请列表，核对最新状态，不要重复提交旧申请。']],
    ['WECHAT_FRIEND_OUTCOME_UNKNOWN', '好友通过结果未明', '目前无法确认好友请求是否已处理。', ['先在微信客户端核对好友状态；没有确认结果前，不要重复提交。'], true],
    ['WECHAT_NATIVE_INVALID_REQUEST', '操作参数无效', '请求格式不符合要求或包含不支持的操作。', ['核对当前会话、输入内容及操作类型。保留草稿和错误码。']],
    ['WECHAT_NATIVE_OPERATION_NOT_FOUND', '未找到操作记录', '未找到对应的发送操作，不能据此判断消息是否送达。', ['核对当前账号和会话，在微信中确认实际结果。'], true],
    ['WECHAT_NATIVE_OPERATION_NOT_REVIEWABLE', '操作不处于待核实状态', '当前记录不允许人工核销。', ['刷新回执，核对操作最新状态，不要重复核销。']],
  ]],
  ['desktop', '桌面与安装', [
    [null, '安装或启动失败', '安装提示和启动报错不一定附带固定错误码。', ['记录失败阶段与应用版本。应用可打开时，在设置中导出脱敏诊断包。']],
    ['ERR_NAVIGATION_TIMEOUT', '桌面页面加载超时', '桌面窗口没有在规定时间内加载完页面。', ['确认后端已就绪后重试；如果反复超时，正常退出并重新启动 xwechat。']],
    ['NOTIFICATION_DELIVERY_FAILED', '桌面通知未确认显示', '通知呈现失败，不代表对应消息没有到达。', ['检查 Windows 的通知权限、专注模式及 xwechat 通知设置。']],
  ]],
  ['lock', '应用锁', [
    ['APP_LOCK_LOCKED', '应用仍锁定', '当前操作需要应用解锁。', ['先在 xwechat 锁屏界面解锁，再返回原操作。']],
    ['APP_LOCK_INVALID_PASSWORD', '应用锁密码不正确', '这里只接受设置应用锁时使用的密码，不一定是 Windows 或微信密码。', ['重新核对输入法和大小写，按锁屏界面提示重试。']],
    ['APP_LOCK_RATE_LIMITED', '应用锁暂时限制重试', '连续失败后，应用会暂时限制尝试。', ['等锁屏上的倒计时结束，再输入正确的应用锁密码。']],
    ['APP_LOCK_VAULT_CORRUPT', '应用锁凭据库无法验证', '凭据库读取或校验失败，删除文件不能恢复其中的凭据。', ['保留加密凭据库和现有备份，不覆盖或清空文件。']],
    ['APP_LOCK_MIGRATION_FAILED', '凭据迁移失败', '应用锁启用、关闭或改密未完成，请以错误提示为准。', ['保留现有凭据库与备份，根据迁移提示排查，不手工删改库文件。']],
    ['APP_LOCK_MEMORY_RETAINED', '仍有加密联系人记忆', '保留记忆时无法关闭应用锁。', ['在私聊详情的联系人记忆中按需导出加密快照，再清空各联系人的记忆。']],
    ['APP_LOCK_MIGRATION_INCOMPLETE', '凭据迁移尚未完成', '应用发现上一次迁移留下待处理状态。', ['保留现有文件；先处理界面提示的迁移状态，不反复切换应用锁。']],
  ]],
]

export const errorCategories = GROUPS.map(([id, label, items]) => ({ id, label, count: items.length }))
export const errorReferences = GROUPS.flatMap(([category, categoryLabel, items]) =>
  items.map(([code, title, summary, actions, noAutoRetry]) => ({ code, title, summary, actions, noAutoRetry, category, categoryLabel })))

const knownCodes = new Map(errorReferences.filter(item => item.code).map(item => [item.code.toUpperCase(), item]))
export const errorReferenceForCode = code => knownCodes.get(code.toUpperCase())
const structuredCode = /^(?:WECHAT_(?:NATIVE|FRIEND)|APP_LOCK|SESSION_DETAIL|SNAPSHOT|KEY_SCAN|SYNC|PACKAGING|NOTIFICATION|ERR)_[A-Z0-9]+(?:_[A-Z0-9]+)*$/

export function errorReferenceQuery(code = '', message = '') {
  const explicit = String(code ?? '').trim()
  if (explicit) return errorReferenceForCode(explicit)?.code || (explicit.length <= 96 && structuredCode.test(explicit) ? explicit : '')
  for (const [token] of String(message).matchAll(/\b[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+\b/g)) {
    const item = errorReferenceForCode(token)
    if (item) return item.code
  }
  return ''
}

export function findErrorReferences(query, category) {
  const tokens = query.trim().toLowerCase().split(/\s+/).filter(Boolean)
  const exact = errorReferenceForCode(query.trim())
  return errorReferences.filter(item => (!category || item.category === category) && (
    exact ? item === exact : tokens.every(token => [
      item.code, item.title, item.summary, item.categoryLabel, ...item.actions,
    ].some(value => value?.toLowerCase().includes(token)))
  ))
}
