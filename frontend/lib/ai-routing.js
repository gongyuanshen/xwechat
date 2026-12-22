import { appConfirm } from '~/composables/useAppDialog'

export const modelRoles = { text: '文本', vision: '视觉', review: '审查' }
export const usageUrl = 'https://chatgpt.com/settings/usage'

// Windows share only invalidations, never account, model or authorization data.
const channel = typeof window !== 'undefined' && window.BroadcastChannel
  ? new window.BroadcastChannel('xwechat:ai') : null
const invalidate = kind => window.dispatchEvent(new Event('xwechat:ai-' + kind + '-changed'))
if (channel) channel.onmessage = ({ data }) => {
  if (data === 'routing' || data === 'permissions') invalidate(data)
}
export function notifyModels(kind = 'routing') {
  channel?.postMessage(kind)
  invalidate(kind)
}

export const savedTargets = profiles => profiles.flatMap(p => [p.model, ...(p.saved_models || [])].map(model => ({
  key: JSON.stringify([p.id, model]),
  label: `${p.name} · ${model}`,
  choice: { profile_id: p.id, model_id: model, revision: p.revision },
  profile: p,
})))

export const usesPlan = (profiles, ...ids) => profiles.some(p => p.provider === 'chatgpt' && ids.includes(p.id))

export const targetKey = choice => choice?.profile_id ? JSON.stringify([choice.profile_id, choice.model_id]) : ''

export async function reviewChange(request, path, body, confirm, current) {
  const preview = await request(path + '/preview', { method: 'POST', body })
  if (current && !current()) return null
  const resume = preview.impacts.length ? await confirm(preview.impacts) : []
  if (resume === null || (current && !current())) return null
  return { ...body, proof: preview.proof, resume }
}

export async function changeModels(request, body, confirm) {
  const reviewed = await reviewChange(request, '/settings', body, confirm)
  if (!reviewed) return null
  const result = await request('/settings', { method: 'PUT', body: reviewed })
  notifyModels()
  return result
}

export function disclosureText(item) {
  return [`微信账号：${item.account} · ${item.label}`, `接收方：${item.recipient}`,
    `处理内容：${item.disclosure}。若启用图片理解，还会发送图片或扫描页。分段、合并及审查沿用此授权。`,
    item.plan ? '使用本人 ChatGPT 套餐或相关额度，不是 API 余额。' :
      (item.loopback ? '这是本机接口，不代表离线推理；管理器可能转发至云端并计费。' : '云端处理可能按服务商标准收费。'),
    '授权适用于此账号下该功能的所有联系人和群聊，不包含微信发送权限。可在 AI 服务撤销。'].join('\n\n')
}

export async function allowRecipient(request, item) {
  if (item.restriction) throw new Error(item.restriction)
  if (item.granted) return true
  if (!(await appConfirm(disclosureText(item) + '\n\n允许此功能向上述服务发送内容？'))) return false
  const { account, feature, profile_id, revision, recipient } = item
  await request('/permissions', { method: 'POST', body: { account, feature, profile_id, revision, recipient } })
  notifyModels('permissions')
  return true
}

export async function permissionsFor(request, account, feature) {
  const access = await request('/permissions', { query: { account, feature } })
  if (access.account !== account || access.feature !== feature || !Array.isArray(access.targets)) {
    throw new Error('授权记录与本次账号或功能不一致，请刷新。')
  }
  return { ...access, targets: access.targets.map(item => ({ ...item, account, feature })) }
}

// Resolve the confirmation against the exact version the user saw. Never retry a business POST.
export async function approveModels(request, account, feature, choices, current) {
  const { targets } = await permissionsFor(request, account, feature)
  const seen = new Set()
  for (const choice of choices) {
    if (!current()) return false
    const item = targets.find(t => t.profile_id === choice.profile_id && t.revision === choice.revision)
    if (!item) throw new Error('服务已变更，请刷新模型设置。')
    if (!seen.has(item.recipient) && !await allowRecipient(request, item)) return false
    seen.add(item.recipient)
  }
  return current()
}

export function configuredTarget({ profiles, routing }, key, ref, label, reuse) {
  if (!ref) {
    if (routing?.errors[key]) throw new Error(routing.errors[key])
    const choice = routing?.effective[key] || reuse
    if (!choice) throw new Error('请在设置 → AI 服务选择' + label + '模型。')
    return choice
  }
  const p = profiles.find(p => p.id === ref.id && p.revision === ref.revision)
  if (!p || (ref.model_id && ![p.model, ...(p.saved_models || [])].includes(ref.model_id))) {
    throw new Error(label + '服务已变更，请重新选择。')
  }
  return { profile_id: ref.id, revision: ref.revision, model_id: ref.model_id || p.model }
}

export function replyTargets(settings, config, feature) {
  const text = configuredTarget(settings, feature, config.profile_id && {
    id: config.profile_id, revision: config.profile_revision, model_id: config.model_id,
  }, '草稿')
  const choices = [text]
  for (const { enabled, assist } of config.sessions) {
    if (!enabled || !assist || (feature === 'followup' && !assist.follow_up)) continue
    const reviewer = configuredTarget(settings, feature + '.review', assist.reviewer, '审查')
    if (targetKey(reviewer) === targetKey(text)) throw new Error('请选择与草稿不同的独立审查模型。')
    choices.push(reviewer)
    if (assist.sources.images === 'vision') {
      choices.push(configuredTarget(settings, feature + '.vision', assist.sources.vision, '视觉', text))
    }
  }
  return choices
}

export async function approveReplies(request, settings, config, current) {
  if (!await approveModels(request, config.account, 'auto_reply', replyTargets(settings, config, 'auto_reply'), current)) return false
  if (!config.sessions.some(s => s.enabled && s.assist?.follow_up)) return true
  return approveModels(request, config.account, 'followup', replyTargets(settings, config, 'followup'), current)
}
