import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import vm from 'node:vm'
import { parse } from '@vue/compiler-sfc'

const source = readFileSync(new URL('../pages/index.vue', import.meta.url), 'utf8')
const script = parse(source).descriptor.scriptSetup.content.replace(/^import .*$/gm, '')
const settings = readFileSync(new URL('../lib/desktop-settings.js', import.meta.url), 'utf8')
  .replace(/^export /gm, '')

const runStartup = async ({ stored = null, accounts = ['ready-account'], fails = false, initial = true, leave = false } = {}) => {
  let mounted
  let beforeLeave
  let accountRequests = 0
  const nuxt = { isHydrating: initial }
  let contextAvailable = true
  const paths = []
  const warnings = []
  const router = { replace: async path => paths.push(path) }
  const getRouter = () => {
    if (!contextAvailable) throw new Error('Nuxt 上下文不可用')
    return router
  }
  vm.runInNewContext(`${settings}\n${script}`, {
    process: { client: true }, window: {},
    localStorage: { getItem: () => stored },
    ref: value => ({ value }),
    onMounted: callback => { mounted = callback },
    useNuxtApp: () => nuxt,
    onBeforeRouteLeave: callback => { beforeLeave = callback },
    useRouter: getRouter,
    navigateTo: path => getRouter().replace(path),
    console: { warn: (...args) => warnings.push(args) },
    useApi: () => ({ listChatAccounts: async () => {
      accountRequests++
      await Promise.resolve()
      // 模拟异步请求结束后，组合式函数不再能获取组件上下文。
      contextAvailable = false
      if (fails) throw new Error('账号服务暂时不可用')
      return { accounts }
    } }),
  })
  nuxt.isHydrating = false
  const pending = mounted()
  if (leave) beforeLeave?.()
  await pending
  return { paths, warnings, accountRequests }
}

test('没有本地设置时，账号请求结束后仍能直接跳转到回看页', async () => {
  const result = await runStartup()
  assert.deepEqual(result.paths, ['/chat'])
  assert.equal(result.warnings.length, 0)
})

test('手动关闭或没有账号时不自动跳转', async () => {
  for (const options of [{ stored: 'false' }, { accounts: [] }]) {
    assert.deepEqual((await runStartup(options)).paths, [])
  }
})

test('有账号且开启启动偏好时，手动返回首页不再查询或跳回聊天', async () => {
  const result = await runStartup({ stored: 'true', initial: false })
  assert.deepEqual(result.paths, [])
  assert.equal(result.accountRequests, 0)
})

test('启动查询期间用户离开首页，迟到的账号响应不覆盖用户导航', async () => {
  const result = await runStartup({ leave: true })
  assert.equal(result.accountRequests, 1)
  assert.deepEqual(result.paths, [])
})

test('账号请求失败时留在首页并记录原因', async () => {
  const result = await runStartup({ fails: true })
  assert.deepEqual(result.paths, [])
  assert.equal(result.warnings.length, 1)
})
