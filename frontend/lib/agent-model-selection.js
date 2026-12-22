import { reactive } from 'vue'
import { approveModels, changeModels } from './ai-routing'

// Only committed choices can start a turn. A delayed refresh cannot overwrite a newer version.
export function agentModelSelection(request) {
  const state = reactive({ routing: null, profiles: [], loading: false, saving: false, error: '', notice: '' })
  let ticket = 0, pending
  const load = () => {
    const current = ++ticket
    state.loading = true
    state.error = ''
    pending = request('/settings', { timeout: 12000 }).then(data => {
      if (ticket !== current) return
      if (!Array.isArray(data.profiles) || !data.routing?.effective) throw new Error('模型配置返回格式异常')
      state.profiles = data.profiles
      state.routing = data.routing
    }).catch(error => {
      if (ticket !== current) return
      state.routing = null
      state.profiles = []
      state.error = '模型列表加载失败：' + error.message
    }).finally(() => { if (ticket === current) state.loading = false })
    return pending
  }
  const choose = async (feature, value) => {
    if (state.saving || state.loading || !state.routing) return
    state.saving = true
    state.notice = ''
    try {
      const body = { version: state.routing.version, bindings: { [feature]: value } }
      const prior = ticket
      await changeModels(request, body, () => { throw new Error('此切换涉及后台任务，请前往 AI 服务确认。') })
      await (prior === ticket ? load() : pending)
    } catch (error) {
      state.notice = '模型选择未保存：' + error.message
    } finally { state.saving = false }
  }
  const approve = async (account, feature, current) => {
    if (state.loading) await pending
    if (!current()) return null
    if (state.saving) throw new Error('模型选择正在保存，请稍后发送。')
    if (state.error || state.notice) throw new Error(state.error || state.notice)
    const routing = state.routing
    const choice = routing.effective[feature]
    const visual = feature + '.vision'
    if (!choice || routing.errors[visual]) throw new Error(routing.errors[feature] || routing.errors[visual] || '请先在 AI 服务中选择模型。')
    const choices = [choice, routing.effective[visual]].filter(Boolean)
    const valid = () => current() && routing === state.routing && !state.loading && !state.saving
    if (!await approveModels(request, account, feature, choices, valid)) return null
    return { selected_model: { ...choice }, routing_version: routing.version }
  }
  return { state, load, choose, approve }
}
