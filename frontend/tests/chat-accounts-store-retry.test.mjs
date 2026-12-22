import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import vm from 'node:vm'

const source = await readFile(new URL('../stores/chatAccounts.js', import.meta.url), 'utf8')

const createRef = (value) => ({ value })

const createStoreHarness = (fetchAccounts) => {
  let requestCount = 0
  const context = vm.createContext({
    computed: (getter) => ({
      get value() {
        return getter()
      },
    }),
    defineStore: (_name, setup) => setup,
    localStorage: {
      getItem: () => null,
      removeItem: () => {},
      setItem: () => {},
    },
    process: { client: true },
    window: {},
    ref: createRef,
    useApiBase: () => '',
    watch: () => {},
    $fetch: async (url, options) => {
      requestCount += 1
      if (fetchAccounts) return fetchAccounts(url, options)
      if (requestCount === 1) throw new Error('临时不可用')
      return { accounts: ['wxid_demo'], default_account: 'wxid_demo' }
    },
  })

  const executable = source
    .replace(/^import .*$/m, '')
    .replace('export const useChatAccountsStore', 'const useChatAccountsStore')
    .concat('\nthis.store = useChatAccountsStore()')
  vm.runInContext(executable, context)

  return {
    get requestCount() {
      return requestCount
    },
    store: context.store,
  }
}

test('账号请求限时且不自动补发，超时显示错误而非空账号', async () => {
  let options
  const harness = createStoreHarness((_url, opts) => {
    options = opts
    throw new Error('network error', { cause: new DOMException('timeout', 'TimeoutError') })
  })
  await harness.store.ensureLoaded()
  assert.equal(options.retry, 0)
  assert.equal(options.timeout, 15000)
  assert.equal(harness.requestCount, 1)
  assert.equal(harness.store.loading.value, false)
  assert.equal(harness.store.loaded.value, false)
  assert.match(harness.store.error.value, /账号.*超时.*后端/)
})

test('手动刷新成功后，先前请求超时不会清除已选的账号', async () => {
  let fail
  const harness = createStoreHarness(() => fail ? { accounts: ['new'] } : new Promise((_, reject) => { fail = reject }))
  const old = harness.store.ensureLoaded()
  await harness.store.ensureLoaded({ force: true })
  fail(new Error('旧请求超时'))
  await old
  assert.equal(harness.store.selectedAccount.value, 'new')
  assert.equal(harness.store.loaded.value, true)
  assert.equal(harness.store.error.value, '')
})

test('缺失或损坏的账号列表不会被当作账号已删除', async () => {
  for (const resp of [{}, { accounts: null }, { accounts: ['new', ''] }, { accounts: [123] }]) {
    const harness = createStoreHarness(() => resp)
    await harness.store.ensureLoaded()
    assert.equal(harness.store.loaded.value, false)
    assert.match(harness.store.error.value, /账号列表/)
  }
})

test('账号列表首次加载失败后可以由 ensureLoaded 重试', async () => {
  const harness = createStoreHarness()

  await harness.store.ensureLoaded()
  assert.equal(harness.requestCount, 1)
  assert.equal(harness.store.loaded.value, false)
  assert.deepEqual(Array.from(harness.store.accounts.value), [])
  assert.equal(harness.store.error.value, '临时不可用')

  await harness.store.ensureLoaded()
  assert.equal(harness.requestCount, 2)
  assert.equal(harness.store.loaded.value, true)
  assert.deepEqual(Array.from(harness.store.accounts.value), ['wxid_demo'])
  assert.equal(harness.store.selectedAccount.value, 'wxid_demo')
  assert.equal(harness.store.error.value, '')
})
