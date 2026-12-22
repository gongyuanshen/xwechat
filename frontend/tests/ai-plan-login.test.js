import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import AiPlanLogin from '../components/AiPlanLogin.vue'
import { notifyModels, usageUrl } from '../lib/ai-routing'
import { appDialog } from '~/composables/useAppDialog'

let root, request, status, open, finish, fail, deleted, alertSpy
const identity = (id, plan) => ({
  active: id, accounts: [{ id, account: id + '@example.invalid', signed_in: true, plan, generation: id + '-session' }],
})
const click = async text => {
  await root.findAll('button').find(b => b.text() === text).trigger('click')
  await flushPromises()
}
beforeEach(() => {
  status = { active: null, accounts: [] }
  deleted = false
  finish = null
  open = vi.fn(async () => ({ success: true }))
  vi.stubGlobal('wechatDesktop', { openExternalUrl: open })
  alertSpy = vi.spyOn(appDialog, 'alert').mockResolvedValue(undefined)
  let number = 0
  request = vi.fn(async (path, options = {}) => {
    if (path === '/chatgpt') return status
    if (path === '/chatgpt/login') return { attempt:String(++number), expires_at:Date.now()/1000 + 125 }
    if (path.startsWith('/chatgpt/login/')) {
      if (options.method === 'DELETE') { deleted = true; return status }
      return new Promise((resolve, reject) => {
        finish = resolve; fail = reject
        options.signal?.addEventListener('abort', () => reject(new Error('interrupted')), { once: true })
      })
    }
    if (path === '/chatgpt/alpha/models') return [{ id:'listed', name:'合成测试模型' }]
    if (path === '/chatgpt/profiles') return { id:'new' }
    if (path === '/chatgpt/alpha' && options.method === 'DELETE') {
      status = { active:null, accounts:[] }
      return { remote_revoked:false }
    }
    throw new Error('Unexpected path ' + path)
  })
  vi.stubGlobal('useAiApi', () => ({ request }))
})
afterEach(() => { root?.unmount(); vi.useRealTimers(); vi.restoreAllMocks(); vi.unstubAllGlobals() })

it('身份和套餐授权分开，只有已列出的模型能保存，断开时明确远端结果', async () => {
  root = mount(AiPlanLogin)
  await flushPromises()
  await click('Continue with ChatGPT')
  status = identity('alpha', false)
  finish(status); await flushPromises()
  expect(root.text()).toContain('仅已登录')
  expect(root.find('select').exists()).toBe(false)
  expect(request.mock.calls.some(([p]) => p.endsWith('/models'))).toBe(false)
  await click('授权使用套餐')
  expect(request.mock.calls.filter(([p]) => p === '/chatgpt/login').at(-1)[1].body)
    .toEqual({ connection_id: 'alpha', reconsent: true })
  status = identity('alpha', true)
  finish({ ...status, welcome: true }); await flushPromises()
  expect(alertSpy).toHaveBeenCalledTimes(1)
  expect(root.text()).toContain('合成测试模型')
  expect(root.get('select').element.value).toBe('')
  await root.get('select').setValue('listed')
  await click('保存模型')
  expect(request).toHaveBeenCalledWith('/chatgpt/profiles', { method: 'POST',
    body: { connection_id:'alpha', generation:'alpha-session', slug:'listed' } })
  expect(request.mock.calls.some(([p]) => p.startsWith('/settings') || p.startsWith('/test'))).toBe(false)
  expect(open).not.toHaveBeenCalled()
  await click('管理用量 ↗')
  expect(open).toHaveBeenCalledWith(usageUrl)
  await click('断开')
  expect(root.text()).toContain('未确认远端撤销')
  expect(root.find('select').exists()).toBe(false)
})

it('取消后迟到的登录结果不显示、不读列表', async () => {
  root = mount(AiPlanLogin); await flushPromises()
  await click('Continue with ChatGPT')
  await click('取消登录')
  expect(deleted).toBe(true)
  finish({ ...identity('late', true), welcome:true }); await flushPromises()
  expect(root.text()).toContain('已取消')
  expect(root.text()).not.toContain('late')
  expect(alertSpy).not.toHaveBeenCalled()
  expect(request.mock.calls.some(([p]) => p.endsWith('/models'))).toBe(false)
})

it('网页先超时可立即重开，先作废旧请求并保持原来的账号和授权意图', async () => {
  status = identity('alpha', false)
  root = mount(AiPlanLogin)
  await flushPromises()
  await click('授权使用套餐')
  expect(root.get('[role=timer]').text()).toContain('本机')
  expect(root.text()).toContain('网页已超时')
  const stale = finish
  await click('重新发起登录')
  const logins = request.mock.calls.filter(([p]) => p.startsWith('/chatgpt/login'))
  expect(logins.map(([p, o]) => [p, o.method])).toEqual([
    ['/chatgpt/login', 'POST'], ['/chatgpt/login/1', 'POST'], ['/chatgpt/login/1', 'DELETE'],
    ['/chatgpt/login', 'POST'], ['/chatgpt/login/2', 'POST'],
  ])
  expect(logins[0][1].body).toEqual({ connection_id:'alpha', reconsent:true })
  expect(logins[3][1].body).toEqual(logins[0][1].body)
  stale(identity('wrong', true))
  await flushPromises()
  expect(root.text()).not.toContain('wrong')
  expect(root.find('[role=timer]').exists()).toBe(true)
  status = identity('alpha', true)
  finish(status)
  await flushPromises()
  expect(root.text()).toContain('合成测试模型')
  expect(root.find('[role=timer]').exists()).toBe(false)
  expect(request.mock.calls.filter(([p]) => p.endsWith('/models'))).toHaveLength(1)
})

it('按后端截止时间计时，超时后显示原因并释放登录按钮，不自动重开', async () => {
  vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval'] })
  root = mount(AiPlanLogin)
  await flushPromises()
  await click('Continue with ChatGPT')
  expect(root.get('[role=timer]').text()).toContain('2:05')
  await vi.advanceTimersByTimeAsync(5000)
  expect(root.get('[role=timer]').text()).toContain('2:00')
  fail(new Error('本机等待浏览器回调超时。'))
  await flushPromises()
  expect(root.get('[role=alert]').text()).toContain('回调超时')
  expect(root.get('.plan-login').element.disabled).toBe(false)
  expect(root.find('[role=timer]').exists()).toBe(false)
  expect(vi.getTimerCount()).toBe(0)
  expect(request.mock.calls.filter(([p]) => p === '/chatgpt/login')).toHaveLength(1)
})

it('本机倒计时归零后允许完成身份核验，服务一直不返回则明确报错并清理', async () => {
  vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval'] })
  root = mount(AiPlanLogin)
  await flushPromises()
  await click('Continue with ChatGPT')
  await vi.advanceTimersByTimeAsync(125000)
  expect(root.get('[role=timer]').text()).toContain('正在确认登录结果')
  expect(deleted).toBe(false)
  await vi.advanceTimersByTimeAsync(120000)
  await flushPromises()
  expect(root.get('[role=alert]').text()).toContain('未能及时确认')
  expect(root.get('.plan-login').element.disabled).toBe(false)
  expect(deleted).toBe(true)
  expect(vi.getTimerCount()).toBe(0)
})

it('旧版服务缺少截止时间时提示版本错误并结束请求', async () => {
  root = mount(AiPlanLogin)
  await flushPromises()
  request.mockResolvedValueOnce({ attempt:'1' })
  await click('Continue with ChatGPT')
  expect(root.get('[role=alert]').text()).toContain('截止时间')
  expect(deleted).toBe(true)
  expect(root.find('[role=timer]').exists()).toBe(false)
})

it('关闭设置时终止本次登录，未返回的启动请求也不留下监听器', async () => {
  root = mount(AiPlanLogin)
  await flushPromises()
  let release
  request.mockImplementationOnce(() => new Promise(resolve => { release = resolve }))
  await click('Continue with ChatGPT')
  root.unmount()
  root = null
  release({ attempt:'1', expires_at:Date.now()/1000+125 })
  await flushPromises()
  expect(deleted).toBe(true)
  expect(request.mock.calls.some(([p, o]) => p === '/chatgpt/login/1' && o.method === 'POST')).toBe(false)
})

it('取消未获确认时保留错误，不自动发起新登录', async () => {
  root = mount(AiPlanLogin)
  await flushPromises()
  await click('Continue with ChatGPT')
  request.mockRejectedValueOnce(new Error('未能结束上次登录'))
  await click('重新发起登录')
  expect(root.get('[role=alert]').text()).toContain('未能结束上次登录')
  expect(request.mock.calls.filter(([p]) => p === '/chatgpt/login')).toHaveLength(1)
  expect(root.get('.plan-login').element.disabled).toBe(false)
})

it('另一窗口切号时，旧连接的慢列表不能覆盖新账号或继续保存', async () => {
  status = identity('alpha', true)
  let release
  const base = request.getMockImplementation()
  request.mockImplementation((path, opts) => path === '/chatgpt/alpha/models'
    ? new Promise(resolve => { release = resolve }) : base(path, opts))
  root = mount(AiPlanLogin); await flushPromises()
  await click('刷新模型')
  status = identity('beta', true)
  notifyModels()
  release([{id:'stale', name:'旧账号模型'}]); await flushPromises()
  expect(root.text()).toContain('beta@example.invalid')
  expect(root.text()).not.toContain('旧账号模型')
  expect(root.get('select').element.value).toBe('')
})

it('区分当前、非当前连接与过期状态，断开按钮只作用于所在行', async () => {
  status = identity('beta', true)
  status.accounts.push(...identity('alpha', true).accounts,
    { id:'old', account:'expired@example.invalid', signed_in:false, blocked:'login_expired', blocked_detail:'登录已过期，请重新登录。' })
  root = mount(AiPlanLogin); await flushPromises()
  const rows = root.findAll('.plan-account')
  expect(rows[0].text()).toContain('当前连接 · 套餐已授权')
  expect(rows[1].text()).toContain('非当前连接 · 套餐已授权')
  expect(rows[2].text()).toContain('登录已过期')
  await rows[1].findAll('button')[1].trigger('click')
  expect(request).toHaveBeenCalledWith('/chatgpt/alpha', { method:'DELETE' })
})

it('连接状态读取失败不得显示可用或发起推理', async () => {
  request.mockRejectedValueOnce(new Error('凭据读取失败'))
  root = mount(AiPlanLogin); await flushPromises()
  expect(root.get('[role=alert]').text()).toBe('凭据读取失败')
  expect(root.find('select').exists()).toBe(false)
  expect(request).toHaveBeenCalledTimes(1)
})

it('授权后模型目录出错必须显示原因，不能沿用前一次目录', async () => {
  root = mount(AiPlanLogin); await flushPromises()
  await click('Continue with ChatGPT')
  status = identity('alpha', true)
  request.mockRejectedValueOnce(new Error('上游拒绝读取模型列表'))
  finish(status); await flushPromises()
  expect(root.get('[role=alert]').text()).toBe('上游拒绝读取模型列表')
  expect(root.findAll('option')).toHaveLength(1)
  expect(root.text()).not.toContain('已保存模型')
})

it('达到套餐限额时提示管理用量，系统浏览器打开失败不能静默吞掉', async () => {
  status = identity('alpha', false)
  status.accounts[0].blocked = 'subscription_sharing_usage_limit_exceeded'
  status.accounts[0].blocked_detail = '请求达到当前用量限制，请检查 ChatGPT 用量。'
  open.mockResolvedValueOnce({ success: false })
  root = mount(AiPlanLogin); await flushPromises()
  expect(root.text()).toContain('当前用量限制')
  expect(root.find('select').exists()).toBe(false)
  await click('管理用量 ↗')
  expect(root.get('[role=alert]').text()).toContain('打开 ChatGPT 用量管理失败')
  expect(open).toHaveBeenCalledTimes(1)
  expect(request).toHaveBeenCalledTimes(1)
})
