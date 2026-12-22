import { describe, expect, it, vi } from 'vitest'
import { appDialog } from '~/composables/useAppDialog'
import { agentModelSelection } from '../lib/agent-model-selection'
import { agentSettings, approvals } from './fixtures/agent-routing'

const choice = { profile_id: 'a', model_id: 'saved', revision: 1 }
const data = agentSettings([{ id: 'a', model: 'saved' }], choice)

describe('只使用已保存的功能模型', () => {
  it.each(['agent', 'library'])('只更新 %s，保留独立思考设置和版本，不改全局默认', async feature => {
    const request = vi.fn(async path => path === '/settings/preview' ? { proof: 'ticket', impacts: [] } : data)
    const selection = agentModelSelection(request)
    await selection.load()
    const next = { ...choice, thinking_budget: 2048 }
    await selection.choose(feature, next)
    expect(request.mock.calls.at(-1)[0]).toBe('/settings')
    expect(request.mock.calls.at(-2)).toEqual(['/settings', { method: 'PUT',
      body: { bindings: { [feature]: next }, version: 1, proof: 'ticket', resume: [] } }])
    await selection.choose(feature, null)
    expect(request.mock.calls.at(-2)[1].body.bindings).toEqual({ [feature]: null })
  })

  it('迟到读取不覆盖新版本，保存冲突不得使用未提交的选择', async () => {
    let finish
    const request = vi.fn().mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
      .mockResolvedValueOnce(data).mockRejectedValueOnce(new Error('版本冲突'))
    const selection = agentModelSelection(request)
    const slow = selection.load()
    await selection.load()
    finish(agentSettings([])); await slow
    expect(selection.state.routing.effective.agent).toEqual(choice)
    await selection.choose('agent', { ...choice, thinking_mode: 'disabled' })
    await expect(selection.approve('a', 'agent', () => true)).rejects.toThrow('版本冲突')
    expect(selection.state.routing.effective.agent).toEqual(choice)
  })

  it('授权回包属于另一个微信账号时不进入确认或提交', async () => {
    const request = vi.fn(async path => path === '/settings' ? data : approvals({ account: 'b', feature: 'agent' }, 'a'))
    const selection = agentModelSelection(request)
    await selection.load()
    await expect(selection.approve('a', 'agent', () => true)).rejects.toThrow('账号或功能不一致')
    expect(request).toHaveBeenCalledTimes(2)
  })

  it('取消视觉接收方授权或切号，不批准问题', async () => {
    const scoped = agentSettings(data.profiles, choice)
    scoped.routing.effective['agent.vision'] = { ...choice, profile_id: 'vision' }
    const targets = approvals({ account: 'a', feature: 'agent' }, 'a', 'vision')
    Object.assign(targets.targets[1], { granted: false, recipient: 'images' })
    const request = vi.fn(async path => path === '/settings' ? scoped : targets)
    const selection = agentModelSelection(request)
    await selection.load()
    const confirmSpy = vi.spyOn(appDialog, 'confirm').mockResolvedValue(false)
    try {
      expect(await selection.approve('a', 'agent', () => true)).toBeNull()
      expect(confirmSpy).toHaveBeenCalledTimes(1)
      expect(await selection.approve('b', 'agent', () => false)).toBeNull()
      expect(request).toHaveBeenCalledTimes(2)
    } finally { vi.restoreAllMocks() }
  })
})
