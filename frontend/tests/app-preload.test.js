import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, storeToRefs } from 'pinia'
import { KeepAlive, Suspense, computed, defineComponent, h, isReactive, nextTick, onActivated, onBeforeUnmount, onDeactivated, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '~/app.vue'
import AppPreloadIndicator from '~/components/AppPreloadIndicator.vue'
import {
  APP_DIALOG_LOADERS,
  CHAT_PANEL_LOADERS,
  DEFAULT_APP_PRELOAD_TASKS,
  createAppPreloadController,
  resetAppPreloadForTests,
  useAppPreload,
} from '~/composables/useAppPreload'
import { resolveHoverPreloadIntent, useChatWarmup } from '~/composables/chat/useChatWarmup'
import {
  defineAsyncModuleComponent,
  defineNamedAsyncComponent,
  extractStaticImportKey,
  isAsyncModulePreloaded,
  preloadAsyncModule,
} from '~/utils/asyncComponent'
import { useThemeStore } from '~/stores/theme'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const readFrontendFile = (relPath) => fs.readFileSync(path.join(__dirname, '..', relPath), 'utf8')

const deferred = () => {
  let resolve
  let reject
  const promise = new Promise((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

describe('asyncComponent preloading & cache coalescing', () => {
  it('deduplicates concurrent preloadAsyncModule calls and makes first mount synchronous when preloaded', async () => {
    let calls = 0
    const gate = deferred()
    const RealComp = defineComponent({
      name: 'PreloadedSyncTarget',
      props: ['title'],
      setup(props) {
        return () => h('section', { 'data-testid': 'sync-target' }, `ready:${props.title}`)
      },
    })
    const sharedLoader = () => {
      calls += 1
      return gate.promise.then(() => ({ default: RealComp }))
    }

    expect(isAsyncModulePreloaded(sharedLoader)).toBe(false)
    const p1 = preloadAsyncModule(sharedLoader)
    const p2 = preloadAsyncModule(sharedLoader)
    expect(p1).toBe(p2)
    expect(calls).toBe(1)

    gate.resolve()
    const resolved = await p1
    expect(resolved).toBe(RealComp)
    expect(isAsyncModulePreloaded(sharedLoader)).toBe(true)

    // Mounting a defineNamedAsyncComponent bound to the same sharedLoader resolves synchronously on first render!
    const NamedAsync = defineNamedAsyncComponent('PreloadedSyncTarget', sharedLoader)
    expect(NamedAsync.isPreloaded()).toBe(true)

    const wrapper = mount(defineComponent({
      render: () => h(NamedAsync, { title: 'instant' }),
    }))
    try {
      // Notice: NO await flushPromises() needed — synchronous first render!
      expect(wrapper.get('[data-testid="sync-target"]').text()).toBe('ready:instant')
      expect(calls).toBe(1)
    } finally {
      wrapper.unmount()
    }
  })

  it('does not cache failed preloads and allows clean retry on subsequent preload or mount', async () => {
    let attempt = 0
    const Target = defineComponent({
      name: 'RetryableTarget',
      render: () => h('div', { 'data-testid': 'retry-ok' }, 'ok'),
    })
    const flakyLoader = () => {
      attempt += 1
      if (attempt === 1) return Promise.reject(new Error('network blip'))
      return Promise.resolve({ default: Target })
    }

    const AsyncComp = defineNamedAsyncComponent('RetryableTarget', flakyLoader)
    await expect(AsyncComp.preload()).rejects.toThrow('network blip')
    expect(AsyncComp.isPreloaded()).toBe(false)
    expect(isAsyncModulePreloaded(flakyLoader)).toBe(false)

    // Retry succeeds and caches cleanly
    await expect(AsyncComp.preload()).resolves.toBe(Target)
    expect(AsyncComp.isPreloaded()).toBe(true)
    expect(attempt).toBe(2)

    const wrapper = mount(AsyncComp)
    try {
      expect(wrapper.get('[data-testid="retry-ok"]').text()).toBe('ok')
      expect(attempt).toBe(2)
    } finally {
      wrapper.unmount()
    }
  })

  it('rejects invalid non-function loaders and empty module exports without caching', async () => {
    await expect(preloadAsyncModule(null)).rejects.toThrow(TypeError)
    const emptyLoader = () => Promise.resolve({})
    await expect(preloadAsyncModule(emptyLoader)).rejects.toThrow('异步组件模块未导出有效组件')
    expect(isAsyncModulePreloaded(emptyLoader)).toBe(false)

    const ModTarget = defineComponent({
      props: ['label'],
      setup(props, { expose }) {
        expose({ ping: () => `ok:${props.label}` })
        return () => h('span', { 'data-testid': 'mod-sync-target' }, `mod:${props.label}`)
      },
    })
    let modCalls = 0
    const modLoader = () => {
      modCalls += 1
      return Promise.resolve({ default: ModTarget })
    }
    const AsyncMod = defineAsyncModuleComponent(modLoader)
    expect(AsyncMod.isPreloaded()).toBe(false)
    await AsyncMod.preload()
    expect(AsyncMod.isPreloaded()).toBe(true)
    expect(modCalls).toBe(1)

    // Mounting defineAsyncModuleComponent after preload renders SYNCHRONOUSLY on first frame with expose intact!
    let modRef = null
    const modWrapper = mount(defineComponent({
      render: () => h(AsyncMod, { label: 'instant', ref: (el) => { modRef = el } }),
    }))
    try {
      expect(modWrapper.get('[data-testid="mod-sync-target"]').text()).toBe('mod:instant')
      expect(modRef?.ping?.()).toBe('ok:instant')
      expect(modCalls).toBe(1)
    } finally {
      modWrapper.unmount()
    }
  })

  it('never collides distinct closure loaders that share identical Function.prototype.toString()', async () => {
    const CompA = defineComponent({ name: 'ClosureA', render: () => h('div', { 'data-testid': 'closure' }, 'A') })
    const CompB = defineComponent({ name: 'ClosureB', render: () => h('div', { 'data-testid': 'closure' }, 'B') })
    const makeClosureLoader = (comp) => () => Promise.resolve({ default: comp })

    const AsyncA = defineAsyncModuleComponent(makeClosureLoader(CompA))
    const AsyncB = defineAsyncModuleComponent(makeClosureLoader(CompB))
    const resolvedA = await AsyncA.preload()
    const resolvedB = await AsyncB.preload()
    expect(resolvedA).toBe(CompA)
    expect(resolvedB).toBe(CompB)

    const wA = mount(defineComponent({ render: () => h(AsyncA) }))
    const wB = mount(defineComponent({ render: () => h(AsyncB) }))
    try {
      expect(wA.get('[data-testid="closure"]').text()).toBe('A')
      expect(wB.get('[data-testid="closure"]').text()).toBe('B')
    } finally {
      wA.unmount()
      wB.unmount()
    }
  })

  it('supports Vue AsyncWrapper contract (__asyncLoader/__asyncResolved, template ref, findComponent({ name }).props) in both unpreloaded and preloaded paths', async () => {
    const gate = deferred()
    let calls = 0
    let mounts = 0
    let unmounts = 0
    const InnerEchoPanel = defineComponent({
      name: 'EchoTestPanel',
      props: ['title'],
      emits: ['selected'],
      setup(props, { emit, expose }) {
        onMounted(() => { mounts += 1 })
        onUnmounted(() => { unmounts += 1 })
        expose({
          prepareCapture: () => `captured:${props.title}`,
        })
        return () => h('div', {
          'data-testid': 'echo-test-panel',
          onClick: () => emit('selected', props.title),
        }, props.title)
      },
    })
    const loader = () => {
      calls += 1
      return gate.promise.then(() => ({ default: InnerEchoPanel }))
    }

    // 1. Unpreloaded path inside a <script setup>-like parent whose setupState binding matches inner name
    const AsyncPanel = defineAsyncModuleComponent(loader)
    expect(typeof AsyncPanel.__asyncLoader).toBe('function')
    expect(AsyncPanel.__asyncResolved).toBeUndefined()

    const title = ref('first-title')
    const capRef = ref(null)
    const onSelected = vi.fn()
    const UnpreloadedHost = defineComponent({
      setup() {
        return {
          EchoTestPanel: AsyncPanel,
          title,
          capRef,
          onSelected,
        }
      },
      render() {
        return h(this.EchoTestPanel, {
          ref: 'capRef',
          title: this.title,
          onSelected: this.onSelected,
        })
      },
    })

    const w1 = mount(UnpreloadedHost)
    try {
      expect(calls).toBe(1)
      expect(capRef.value).toBeNull()
      expect(AsyncPanel.__asyncResolved).toBeUndefined()

      // Calling __asyncLoader() while mount load is in-flight deduplicates and can be awaited (wrapped/index.vue contract)
      const waitLoader = AsyncPanel.__asyncLoader()
      expect(calls).toBe(1)
      gate.resolve()
      await waitLoader
      await nextTick()

      expect(AsyncPanel.__asyncResolved).toBe(InnerEchoPanel)
      expect(capRef.value?.prepareCapture?.()).toBe('captured:first-title')
      const found = w1.findComponent({ name: 'EchoTestPanel' })
      expect(found.exists()).toBe(true)
      expect(found.props('title')).toBe('first-title')
      await w1.get('[data-testid="echo-test-panel"]').trigger('click')
      expect(onSelected).toHaveBeenCalledWith('first-title')

      // Reactive prop updates patch in place without remounting
      title.value = 'updated-title'
      await nextTick()
      expect(mounts).toBe(1)
      expect(unmounts).toBe(0)
      expect(w1.findComponent({ name: 'EchoTestPanel' }).props('title')).toBe('updated-title')
      expect(capRef.value?.prepareCapture?.()).toBe('captured:updated-title')
    } finally {
      w1.unmount()
    }
    expect(capRef.value).toBeNull()
    expect(unmounts).toBe(1)

    // 2. Preloaded path (new defineAsyncModuleComponent sharing the preloaded loader) renders synchronously with ref + props
    const PreloadedPanel = defineAsyncModuleComponent(loader)
    expect(PreloadedPanel.isPreloaded()).toBe(true)
    expect(PreloadedPanel.__asyncResolved).toBe(InnerEchoPanel)

    const syncRef = ref(null)
    const PreloadedHost = defineComponent({
      setup() {
        return { EchoTestPanel: PreloadedPanel, syncRef }
      },
      render() {
        return h(this.EchoTestPanel, { ref: 'syncRef', title: 'sync-title' })
      },
    })
    const w2 = mount(PreloadedHost)
    try {
      // NO await needed — synchronous first frame!
      expect(calls).toBe(1)
      expect(syncRef.value?.prepareCapture?.()).toBe('captured:sync-title')
      expect(w2.findComponent({ name: 'EchoTestPanel' }).props('title')).toBe('sync-title')
    } finally {
      w2.unmount()
    }
  })

  it('extracts static import specifiers safely across dev and minified prod formats while rejecting dynamic/closure loaders', () => {
    const makeRealFn = (source) => new Function(`return (${source})`)()
    expect(extractStaticImportKey(CHAT_PANEL_LOADERS.TodayOverviewPopover)).toContain('TodayOverviewPopover.vue')
    expect(extractStaticImportKey(makeRealFn('() => import("~/components/chat/TodayOverviewPopover.vue")')))
      .toBe('~/components/chat/TodayOverviewPopover.vue')
    expect(extractStaticImportKey(makeRealFn('() => __vite_ssr_dynamic_import__("/components/chat/TodayOverviewPopover.vue")')))
      .toBe('/components/chat/TodayOverviewPopover.vue')
    expect(extractStaticImportKey(makeRealFn('()=>Ke(()=>import(`./DPj9eNrL.js`),__vite__mapDeps([0,1,2]),baseUrl)')))
      .toBe('./DPj9eNrL.js')
    expect(extractStaticImportKey(makeRealFn('() => Promise.resolve({ default: comp })'))).toBe('')
    expect(extractStaticImportKey(makeRealFn('() => import(`./${name}.vue`)'))).toBe('')
    expect(extractStaticImportKey(makeRealFn('() => import(dynamicPath)'))).toBe('')
    expect(extractStaticImportKey(makeRealFn('() => import("./A.js").then(wrap)'))).toBe('')
    expect(extractStaticImportKey(makeRealFn('() => { count += 1; return import("./A.js") }'))).toBe('')
  })

  it('excludes relative ./ and ../ import paths from global cache keys so distinct anonymous ./Panel.vue loaders never collide', async () => {
    const makeRealFn = (source) => new Function(`return (${source})`)()
    const makeEsmFn = async (source) => (
      await import(/* @vite-ignore */ `data:text/javascript,${encodeURIComponent(`export default (${source})`)}`)
    ).default

    // Direct relative paths (./, ../, ., .., plus query/hash forms) and non-Vite wrappers must return '' (WeakMap<loader> fallback)
    expect(extractStaticImportKey(makeRealFn("() => import('./Panel.vue')"))).toBe('')
    expect(extractStaticImportKey(makeRealFn("() => import('../Panel.vue')"))).toBe('')
    expect(extractStaticImportKey(makeRealFn("() => import('./nested/Panel.vue')"))).toBe('')
    expect(extractStaticImportKey(makeRealFn("() => import('../shared/Panel.vue')"))).toBe('')
    expect(extractStaticImportKey(makeRealFn("() => import('.')"))).toBe('')
    expect(extractStaticImportKey(makeRealFn("() => import('..')"))).toBe('')
    expect(extractStaticImportKey(makeRealFn("() => import('.?raw')"))).toBe('')
    expect(extractStaticImportKey(makeRealFn("() => import('..?raw')"))).toBe('')
    expect(extractStaticImportKey(makeRealFn("() => import('.#frag')"))).toBe('')
    expect(extractStaticImportKey(makeRealFn("() => import('..#frag')"))).toBe('')
    expect(extractStaticImportKey(makeRealFn("() => import('./Panel.vue?raw')"))).toBe('')
    expect(extractStaticImportKey(makeRealFn("() => __vite_ssr_dynamic_import__('./Panel.vue')"))).toBe('')
    expect(extractStaticImportKey(makeRealFn("() => __vite_ssr_dynamic_import__('../Panel.vue')"))).toBe('')
    expect(extractStaticImportKey(makeRealFn("() => import('./DPj9eNrL.js')"))).toBe('')
    expect(extractStaticImportKey(makeRealFn("() => customWrap(() => import('./Panel.vue'), opts)"))).toBe('')
    expect(extractStaticImportKey(makeRealFn("() => customWrap(() => import('./DPj9eNrL.js'), opts)"))).toBe('')
    expect(extractStaticImportKey(makeRealFn("() => customWrap(() => import('./DPj9eNrL.js'), [], opts)"))).toBe('')
    expect(extractStaticImportKey(makeRealFn("() => customWrap(() => import('./DPj9eNrL.js'), void 0, opts)"))).toBe('')
    expect(extractStaticImportKey(makeRealFn("() => Ke(() => import('./Panel.vue'), __vite__mapDeps([0,1]), baseUrl)"))).toBe('')
    expect(extractStaticImportKey(makeRealFn("() => Ke(() => import('../DPj9eNrL.js'), __vite__mapDeps([0,1]), baseUrl)"))).toBe('')
    expect(extractStaticImportKey(makeRealFn("() => Ke(() => import('./sub/DPj9eNrL.js'), __vite__mapDeps([0,1]), baseUrl)"))).toBe('')

    // Reject disguised relative specifiers (query/hash ending in .js, dotfiles) and wrapped calls with trailing chains/side effects
    expect(extractStaticImportKey(makeRealFn("() => Ke(() => import('./Panel.vue?foo=.js'), __vite__mapDeps([0]), baseUrl)"))).toBe('')
    expect(extractStaticImportKey(makeRealFn("() => Ke(() => import('./Panel.vue#.js'), __vite__mapDeps([0]), baseUrl)"))).toBe('')
    expect(extractStaticImportKey(makeRealFn("() => Ke(() => import('./..js'), __vite__mapDeps([0]), baseUrl)"))).toBe('')
    expect(extractStaticImportKey(makeRealFn("() => Ke(() => import('./.hidden.js'), __vite__mapDeps([0]), baseUrl)"))).toBe('')
    expect(extractStaticImportKey(await makeEsmFn("() => Ke(() => import('./DPj9eNrL.js'), __vite__mapDeps([0]), import.meta.url).catch(fallback)"))).toBe('')
    expect(extractStaticImportKey(await makeEsmFn("() => Ke(() => import('./DPj9eNrL.js'), __vite__mapDeps([0]), import.meta.url).finally(cleanup)"))).toBe('')
    expect(extractStaticImportKey(await makeEsmFn("() => { return Ke(() => import('./DPj9eNrL.js'), __vite__mapDeps([0]), import.meta.url), sideEffect() }"))).toBe('')
    expect(extractStaticImportKey(await makeEsmFn("() => Ke(() => import('./DPj9eNrL.js'), __vite__mapDeps([0]), import.meta.url) || fallback()"))).toBe('')
    expect(extractStaticImportKey(makeRealFn("() => Ke(() => import('./DPj9eNrL.js'), __vite__mapDeps([0]), sideEffect(x))"))).toBe('')
    expect(extractStaticImportKey(makeRealFn("() => Ke(() => import('./DPj9eNrL.js'), __vite__mapDeps(dynamicArr), baseUrl)"))).toBe('')
    expect(extractStaticImportKey(await makeEsmFn("() => Ke(() => import('./DPj9eNrL.js'), [], import.meta.url, extra)"))).toBe('')
    expect(extractStaticImportKey(await makeEsmFn("() => Ke(() => import('/_nuxt/DPj9eNrL.js'), __vite__mapDeps([0]), import.meta.url).catch(fallback)"))).toBe('')

    // Canonical alias/absolute prefixes and flat Vite/Rolldown preload chunks (2-arg & 3-arg) remain supported
    expect(extractStaticImportKey(makeRealFn("() => import('@/components/chat/Panel.vue')"))).toBe('@/components/chat/Panel.vue')
    expect(extractStaticImportKey(makeRealFn("() => import('/components/chat/Panel.vue')"))).toBe('/components/chat/Panel.vue')
    expect(extractStaticImportKey(makeRealFn('()=>Ke(()=>import(`/_nuxt/DPj9eNrL.js`),__vite__mapDeps([0,1]),baseUrl)'))).toBe('/_nuxt/DPj9eNrL.js')
    expect(extractStaticImportKey(makeRealFn('()=>Ke(()=>import(`./DPj9eNrL.js`),[])'))).toBe('./DPj9eNrL.js')
    expect(extractStaticImportKey(makeRealFn('()=>Ke(()=>import(`./DPj9eNrL.js`),void 0)'))).toBe('./DPj9eNrL.js')
    expect(extractStaticImportKey(await makeEsmFn('()=>Ke(()=>import(`./DPj9eNrL.js`),[],import.meta.url)'))).toBe('./DPj9eNrL.js')
    expect(extractStaticImportKey(await makeEsmFn('()=>Ke(()=>import(`./DPj9eNrL.js`),void 0,import.meta.url)'))).toBe('./DPj9eNrL.js')
    expect(extractStaticImportKey(await makeEsmFn('()=>Ke(()=>import(`./-c5lkcuX.js`),__vite__mapDeps([0]),import.meta.url)'))).toBe('./-c5lkcuX.js')
    expect(extractStaticImportKey(await makeEsmFn('()=>Ke(()=>import(`./chatMediaHash.worker-BVf0lkiU.js`),__vite__mapDeps([0]),import.meta.url)'))).toBe('./chatMediaHash.worker-BVf0lkiU.js')

    // End-to-end cache isolation: two distinct anonymous functions with './Panel.vue' must not collide in-flight or after resolution
    const CompA = defineComponent({ name: 'RelPanelA', render: () => h('div', { 'data-testid': 'rel-panel' }, 'dir-a') })
    const CompB = defineComponent({ name: 'RelPanelB', render: () => h('div', { 'data-testid': 'rel-panel' }, 'dir-b') })
    const gateA = deferred()
    const gateB = deferred()
    let callsA = 0
    let callsB = 0
    const makeRelLoader = (impl) => new Function(
      '__vite_ssr_dynamic_import__',
      "return () => __vite_ssr_dynamic_import__('./Panel.vue')",
    )(impl)

    const loaderA = makeRelLoader(() => {
      callsA += 1
      return gateA.promise.then(() => ({ default: CompA }))
    })
    const loaderB = makeRelLoader(() => {
      callsB += 1
      return gateB.promise.then(() => ({ default: CompB }))
    })

    expect(loaderA).not.toBe(loaderB)
    expect(extractStaticImportKey(loaderA)).toBe('')
    expect(extractStaticImportKey(loaderB)).toBe('')

    const inFlightA = preloadAsyncModule(loaderA)
    const inFlightB = preloadAsyncModule(loaderB)
    expect(inFlightA).not.toBe(inFlightB)
    expect(callsA).toBe(1)
    expect(callsB).toBe(1)

    gateA.resolve()
    expect(await inFlightA).toBe(CompA)
    expect(isAsyncModulePreloaded(loaderA)).toBe(true)
    expect(isAsyncModulePreloaded(loaderB)).toBe(false)

    gateB.resolve()
    expect(await inFlightB).toBe(CompB)
    expect(isAsyncModulePreloaded(loaderB)).toBe(true)

    // Same loader reference still hits WeakMap<loader> without re-invoking loader
    expect(await preloadAsyncModule(loaderA)).toBe(CompA)
    expect(await preloadAsyncModule(loaderB)).toBe(CompB)
    expect(callsA).toBe(1)
    expect(callsB).toBe(1)

    const AsyncA = defineNamedAsyncComponent('RelPanelA', loaderA)
    const AsyncB = defineNamedAsyncComponent('RelPanelB', loaderB)
    const wA = mount(defineComponent({ render: () => h(AsyncA) }))
    const wB = mount(defineComponent({ render: () => h(AsyncB) }))
    try {
      expect(wA.get('[data-testid="rel-panel"]').text()).toBe('dir-a')
      expect(wB.get('[data-testid="rel-panel"]').text()).toBe('dir-b')
    } finally {
      wA.unmount()
      wB.unmount()
    }

    // Canonical absolute path still coalesces across distinct anonymous loaders
    const SharedComp = defineComponent({ name: 'CanonicalSharedPanel', render: () => h('div', 'shared') })
    let sharedCalls = 0
    const makeCanonicalLoader = (impl) => new Function(
      '__vite_ssr_dynamic_import__',
      "return () => __vite_ssr_dynamic_import__('/components/__test__/CanonicalSharedPanel.vue')",
    )(impl)
    const canonicalA = makeCanonicalLoader(() => {
      sharedCalls += 1
      return Promise.resolve({ default: SharedComp })
    })
    const canonicalB = makeCanonicalLoader(() => {
      sharedCalls += 1
      return Promise.resolve({ default: CompB })
    })
    expect(await preloadAsyncModule(canonicalA)).toBe(SharedComp)
    expect(isAsyncModulePreloaded(canonicalB)).toBe(true)
    expect(await preloadAsyncModule(canonicalB)).toBe(SharedComp)
    expect(sharedCalls).toBe(1)
  })

  it('keeps defineNamedAsyncComponent exposed ref raw (markRaw) and forwards property writes to inner instance', async () => {
    const gate = deferred()
    let innerNote = 'initial'
    const InnerSearch = defineComponent({
      name: 'SearchWorkspaceInner',
      setup(_props, { expose }) {
        const searchCalls = ref(0)
        expose({
          search: () => {
            searchCalls.value += 1
            return `searched:${innerNote}:${searchCalls.value}`
          },
          get note() {
            return innerNote
          },
          set note(val) {
            innerNote = val
          },
        })
        return () => h('section', { 'data-testid': 'search-inner' }, innerNote)
      },
    })
    const NamedAsync = defineNamedAsyncComponent('SearchWorkspaceTarget', () => gate.promise.then(() => ({ default: InnerSearch })))

    const lookupPanel = ref(null)
    const Host = defineComponent({
      setup() {
        return { lookupPanel }
      },
      render() {
        return h(NamedAsync, { ref: 'lookupPanel' })
      },
    })
    const wrapper = mount(Host)
    try {
      // Even before inner resolves, Vue ref() must NOT double-wrap exposeProxy in reactive()
      expect(isReactive(lookupPanel.value)).toBe(false)
      gate.resolve()
      await flushPromises()
      await nextTick()

      expect(isReactive(lookupPanel.value)).toBe(false)
      expect(lookupPanel.value.search()).toBe('searched:initial:1')
      lookupPanel.value.note = 'updated-via-ref'
      expect(lookupPanel.value.note).toBe('updated-via-ref')
      expect(innerNote).toBe('updated-via-ref')
      expect(lookupPanel.value.search()).toBe('searched:updated-via-ref:2')
    } finally {
      wrapper.unmount()
    }
  })

  it('coalesces concurrent calls during async onError retry backoff and clears delay/timeout timers once load settles', async () => {
    vi.useFakeTimers()
    try {
      let attempts = 0
      const onErrorCalls = []
      const RetryTarget = defineComponent({
        name: 'RetryBackoffTarget',
        render: () => h('div', { 'data-testid': 'retry-backoff-ok' }, 'ok'),
      })
      const LoadingTarget = defineComponent({
        name: 'RetryBackoffLoading',
        render: () => h('div', 'loading'),
      })
      const AsyncRetry = defineAsyncModuleComponent({
        loader: () => {
          attempts += 1
          if (attempts === 1) return Promise.reject(new Error('first-fail'))
          return Promise.resolve({ default: RetryTarget })
        },
        loadingComponent: LoadingTarget,
        delay: 200,
        timeout: 5000,
        onError(error, retry, fail, attempt) {
          onErrorCalls.push({ message: error.message, attempt })
          if (attempt <= 1) {
            setTimeout(() => retry(), 50)
          } else {
            fail()
          }
        },
      })

      // First call fails and enters 50ms backoff; second concurrent caller during backoff must coalesce!
      const p1 = AsyncRetry.__asyncLoader()
      await vi.advanceTimersByTimeAsync(10)
      expect(attempts).toBe(1)
      expect(onErrorCalls).toHaveLength(1)

      const p2 = AsyncRetry.__asyncLoader()
      await vi.advanceTimersByTimeAsync(5)
      expect(attempts).toBe(1)
      expect(onErrorCalls).toHaveLength(1)

      await vi.advanceTimersByTimeAsync(50)
      const [r1, r2] = await Promise.all([p1, p2])
      expect(r1).toBe(RetryTarget)
      expect(r2).toBe(RetryTarget)
      expect(attempts).toBe(2)
      expect(onErrorCalls).toHaveLength(1)

      // Separate unpreloaded mount with delay + timeout: settling load must clear pending timers immediately!
      const settleGate = deferred()
      const AsyncTimerCheck = defineAsyncModuleComponent({
        loader: () => settleGate.promise.then(() => ({ default: RetryTarget })),
        loadingComponent: LoadingTarget,
        delay: 200,
        timeout: 5000,
      })
      const w = mount(defineComponent({ render: () => h(AsyncTimerCheck) }))
      try {
        expect(vi.getTimerCount()).toBe(2)
        settleGate.resolve()
        await flushPromises()
        expect(w.get('[data-testid="retry-backoff-ok"]').text()).toBe('ok')
        expect(vi.getTimerCount()).toBe(0)
      } finally {
        w.unmount()
      }
    } finally {
      vi.useRealTimers()
    }
  })

  it('preserves KeepAlive state, lifecycle hooks, and template ref across toggles and works inside Suspense', async () => {
    const gate = deferred()
    let mounts = 0
    let activations = 0
    let deactivations = 0
    const KeptInner = defineComponent({
      name: 'KeptAsyncInner',
      setup(_props, { expose }) {
        const counter = ref(1)
        onMounted(() => { mounts += 1 })
        onActivated(() => { activations += 1 })
        onDeactivated(() => { deactivations += 1 })
        expose({
          bump: () => { counter.value += 1; return counter.value },
          read: () => counter.value,
        })
        return () => h('div', { 'data-testid': 'kept-inner' }, `count:${counter.value}`)
      },
    })
    const OtherTab = defineComponent({
      name: 'OtherStaticTab',
      render: () => h('div', { 'data-testid': 'other-tab' }, 'other'),
    })
    const AsyncKept = defineAsyncModuleComponent(() => gate.promise.then(() => ({ default: KeptInner })))

    const showKept = ref(true)
    const keptRef = ref(null)
    const KeepAliveHost = defineComponent({
      setup() {
        return { showKept, keptRef }
      },
      render() {
        return h(KeepAlive, { include: ['KeptAsyncInner'] }, {
          default: () => (this.showKept ? h(AsyncKept, { ref: 'keptRef' }) : h(OtherTab)),
        })
      },
    })
    const wKeep = mount(KeepAliveHost)
    try {
      gate.resolve()
      await AsyncKept.__asyncLoader()
      await nextTick()
      await flushPromises()

      expect(mounts).toBe(1)
      expect(keptRef.value?.bump?.()).toBe(2)
      await nextTick()
      expect(wKeep.get('[data-testid="kept-inner"]').text()).toBe('count:2')

      // Deactivate by switching to OtherTab, then reactivate -> must keep state without remounting and restore ref!
      showKept.value = false
      await nextTick()
      expect(wKeep.get('[data-testid="other-tab"]').text()).toBe('other')
      expect(deactivations).toBe(1)

      showKept.value = true
      await nextTick()
      expect(mounts).toBe(1)
      expect(activations).toBeGreaterThanOrEqual(2)
      expect(wKeep.get('[data-testid="kept-inner"]').text()).toBe('count:2')
      expect(keptRef.value?.read?.()).toBe(2)
    } finally {
      wKeep.unmount()
    }

    // Suspense integration (wait for load -> expose ref, and errorComponent fallback on reject)
    const suspGate = deferred()
    const SuspInner = defineComponent({
      name: 'SuspAsyncInner',
      setup(_props, { expose }) {
        expose({ ping: () => 'from-suspense' })
        return () => h('span', { 'data-testid': 'susp-inner' }, 'susp-ready')
      },
    })
    const AsyncSusp = defineAsyncModuleComponent(() => suspGate.promise.then(() => ({ default: SuspInner })))
    const suspRef = ref(null)
    const wSusp = mount(defineComponent({
      setup() {
        return { suspRef }
      },
      render() {
        return h(Suspense, null, {
          default: () => h(AsyncSusp, { ref: 'suspRef' }),
          fallback: () => h('span', { 'data-testid': 'susp-fallback' }, 'loading-susp'),
        })
      },
    }))
    try {
      expect(wSusp.get('[data-testid="susp-fallback"]').text()).toBe('loading-susp')
      suspGate.resolve()
      await flushPromises()
      await nextTick()
      expect(wSusp.get('[data-testid="susp-inner"]').text()).toBe('susp-ready')
      expect(suspRef.value?.ping?.()).toBe('from-suspense')
    } finally {
      wSusp.unmount()
    }
  })

  it('supports wrapped/index.vue delayed async readiness pattern (await __asyncLoader() + nextTick() -> template ref expose methods)', async () => {
    const chunkGate = deferred()
    const selectionCalls = []
    const captureCalls = []
    const DelayedExperience = defineComponent({
      name: 'DelayedEchoExperience',
      props: ['scene'],
      setup(props, { expose }) {
        expose({
          setSelection: (sel) => selectionCalls.push({ scene: props.scene, sel }),
          prepareCapture: async () => {
            captureCalls.push(props.scene)
            return 'canvas-ready'
          },
        })
        return () => h('div', { 'data-testid': 'delayed-experience' }, `scene:${props.scene}`)
      },
    })
    const EchoExperience = defineAsyncModuleComponent(() => chunkGate.promise.then(() => ({ default: DelayedExperience })))

    const activeIndex = ref(3)
    const experienceEl = ref(null)
    const Host = defineComponent({
      setup() {
        return { EchoExperience, activeIndex, experienceEl }
      },
      render() {
        return h(this.EchoExperience, { ref: 'experienceEl', scene: this.activeIndex })
      },
    })
    const wrapper = mount(Host)
    try {
      // Chunk still pending: simulate wrapped/index.vue reload() reading restore + prepareScene() export wait
      expect(experienceEl.value).toBeNull()
      const restoreTask = (async () => {
        if (typeof experienceEl.value?.setSelection !== 'function' && typeof EchoExperience.__asyncLoader === 'function') {
          await EchoExperience.__asyncLoader()
          await nextTick()
        }
        experienceEl.value?.setSelection?.({ hour: 21 })
      })()
      const exportTask = (async () => {
        if (typeof experienceEl.value?.prepareCapture !== 'function' && typeof EchoExperience.__asyncLoader === 'function') {
          await EchoExperience.__asyncLoader()
          await nextTick()
        }
        if (typeof experienceEl.value?.prepareCapture !== 'function') {
          throw new Error('三维年度场景尚未就绪')
        }
        return experienceEl.value.prepareCapture()
      })()

      chunkGate.resolve()
      await restoreTask
      await expect(exportTask).resolves.toBe('canvas-ready')
      expect(selectionCalls).toEqual([{ scene: 3, sel: { hour: 21 } }])
      expect(captureCalls).toEqual([3])
    } finally {
      wrapper.unmount()
    }
  })
})

describe('createAppPreloadController tiered scheduling, hover boost, pause/resume & error transparency', () => {
  beforeEach(() => {
    vi.useFakeTimers()
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.restoreAllMocks()
  })

  it('validates task specs at boundary and handles empty task lists cleanly', async () => {
    expect(() => createAppPreloadController({ tasks: 'invalid' })).toThrow(TypeError)
    expect(() => createAppPreloadController({ tasks: [{ id: '', label: 'A', loader: () => {} }] })).toThrow(TypeError)
    expect(() => createAppPreloadController({
      tasks: [
        { id: 'dup', label: 'A', loader: () => Promise.resolve({ default: {} }) },
        { id: 'dup', label: 'B', loader: () => Promise.resolve({ default: {} }) },
      ],
    })).toThrow(RangeError)
    expect(() => createAppPreloadController({ tasks: [{ id: 'x', label: 'X', loader: null }] })).toThrow(TypeError)

    const empty = createAppPreloadController({ tasks: [], autoHideDelayMs: 500 })
    expect(empty.totalCount.value).toBe(0)
    expect(empty.percent.value).toBe(100)
    await empty.start({ initialDelayMs: 0 })
    expect(empty.phase.value).toBe('ready')
    expect(empty.visible.value).toBe(true)
    vi.advanceTimersByTime(500)
    expect(empty.visible.value).toBe(false)
  })

  it('runs startup tasks before idle tasks with controlled concurrency, updates progress, and auto-hides on ready', async () => {
    const order = []
    const gates = {
      a: deferred(),
      b: deferred(),
      c: deferred(),
      d: deferred(),
    }
    const makeComp = (name) => defineComponent({ name, render: () => h('div', name) })
    const controller = createAppPreloadController({
      initialDelayMs: 100,
      startupConcurrency: 2,
      autoHideDelayMs: 1500,
      tasks: [
        { id: 'a', component: 'A', label: '模块 A', stage: 'startup', loader: () => { order.push('a'); return gates.a.promise.then(() => ({ default: makeComp('A') })) } },
        { id: 'b', component: 'B', label: '模块 B', stage: 'startup', loader: () => { order.push('b'); return gates.b.promise.then(() => ({ default: makeComp('B') })) } },
        { id: 'c', component: 'C', label: '模块 C', stage: 'startup', loader: () => { order.push('c'); return gates.c.promise.then(() => ({ default: makeComp('C') })) } },
        { id: 'd', component: 'D', label: '模块 D', stage: 'idle', loader: () => { order.push('d'); return gates.d.promise.then(() => ({ default: makeComp('D') })) } },
      ],
    })

    expect(controller.phase.value).toBe('idle')
    expect(controller.visible.value).toBe(false)

    const runPromise = controller.start()
    // Before initialDelayMs, nothing starts yet
    vi.advanceTimersByTime(50)
    expect(order).toEqual([])
    expect(controller.phase.value).toBe('idle')

    // After initialDelayMs, first 2 startup tasks launch in parallel
    vi.advanceTimersByTime(60)
    await Promise.resolve()
    expect(controller.phase.value).toBe('loading')
    expect(controller.visible.value).toBe(true)
    expect(order).toEqual(['a', 'b'])
    expect(controller.percent.value).toBe(0)

    gates.a.resolve()
    await vi.advanceTimersByTimeAsync(10)
    expect(controller.completedCount.value).toBe(1)
    expect(controller.percent.value).toBe(25)
    expect(order).toEqual(['a', 'b', 'c']) // c starts only after a slot frees; idle d still waits!

    gates.b.resolve()
    gates.c.resolve()
    await vi.advanceTimersByTimeAsync(60)
    expect(order).toEqual(['a', 'b', 'c', 'd'])
    expect(controller.completedCount.value).toBe(3)
    expect(controller.percent.value).toBe(75)

    gates.d.resolve()
    await runPromise
    expect(controller.phase.value).toBe('ready')
    expect(controller.percent.value).toBe(100)
    expect(controller.visible.value).toBe(true)
    expect(controller.totalDurationMs.value).toBeTypeOf('number')

    vi.advanceTimersByTime(1500)
    expect(controller.visible.value).toBe(false)
  })

  it('supports hover prioritize() ahead of queue without duplicate loads and supports pause/resume', async () => {
    const calls = { a: 0, b: 0, idleTask: 0 }
    const gates = { a: deferred(), b: deferred(), idleTask: deferred() }
    const mk = (name) => defineComponent({ name, render: () => h('div', name) })
    const controller = createAppPreloadController({
      initialDelayMs: 0,
      startupConcurrency: 1,
      autoHideDelayMs: 1000,
      tasks: [
        { id: 'a', component: 'CompA', label: 'A', stage: 'startup', loader: () => { calls.a += 1; return gates.a.promise.then(() => ({ default: mk('A') })) } },
        { id: 'b', component: 'CompB', label: 'B', stage: 'startup', loader: () => { calls.b += 1; return gates.b.promise.then(() => ({ default: mk('B') })) } },
        { id: 'idle-task', component: 'CompIdle', label: 'Idle', stage: 'idle', loader: () => { calls.idleTask += 1; return gates.idleTask.promise.then(() => ({ default: mk('Idle') })) } },
      ],
    })

    const runPromise = controller.start()
    await Promise.resolve()
    expect(calls).toEqual({ a: 1, b: 0, idleTask: 0 })

    // User hovers idle task -> immediately prioritized ahead of b!
    const pHover1 = controller.prioritize('CompIdle')
    const pHover2 = controller.prioritize('idle-task')
    expect(calls.idleTask).toBe(1) // deduplicated!
    gates.idleTask.resolve()
    expect(await pHover1).toBe(true)
    expect(await pHover2).toBe(true)
    expect(controller.completedCount.value).toBe(1)

    // Pause while a is in-flight -> b must NOT start when a completes
    controller.pause()
    expect(controller.phase.value).toBe('paused')
    gates.a.resolve()
    await runPromise
    expect(calls.b).toBe(0)
    expect(controller.phase.value).toBe('paused')
    expect(controller.completedCount.value).toBe(2)

    // Resume -> finishes b and skips already-loaded idle-task
    controller.resume()
    await vi.advanceTimersByTimeAsync(20)
    expect(calls.b).toBe(1)
    gates.b.resolve()
    await vi.advanceTimersByTimeAsync(60)
    expect(calls.idleTask).toBe(1)
    expect(controller.phase.value).toBe('ready')
    expect(controller.completedCount.value).toBe(3)
    expect(await controller.prioritize('non-existent')).toBe(false)
  })

  it('surfaces preload failures honestly without hiding error state and retries only failed tasks', async () => {
    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {})
    let okCalls = 0
    let flakyCalls = 0
    let resolverCalls = 0
    const mk = (name) => defineComponent({ name, render: () => h('div', name) })
    const controller = createAppPreloadController({
      initialDelayMs: 0,
      startupConcurrency: 2,
      autoHideDelayMs: 500,
      tasks: [
        { id: 'ok', label: '正常模块', stage: 'startup', loader: () => { okCalls += 1; return Promise.resolve({ default: mk('Ok') }) } },
        {
          id: 'flaky',
          label: '故障模块',
          stage: 'startup',
          loader: () => {
            flakyCalls += 1
            if (flakyCalls === 1) return Promise.reject(new Error('chunk fetch 500'))
            return Promise.resolve({ default: mk('Flaky') })
          },
        },
      ],
    })
    controller.registerTaskResolver('ok', () => { resolverCalls += 1 })

    const runPromise = controller.start()
    await vi.advanceTimersByTimeAsync(50)
    await runPromise

    expect(controller.phase.value).toBe('error')
    expect(controller.completedCount.value).toBe(1)
    expect(controller.failedCount.value).toBe(1)
    expect(controller.percent.value).toBe(50) // NOT 100% when 1 of 2 failed!
    expect(controller.failedTasks.value).toEqual([{ id: 'flaky', label: '故障模块', error: 'chunk fetch 500' }])
    expect(resolverCalls).toBe(1)
    expect(warnSpy).toHaveBeenCalled()

    // Error indicator must NOT auto-hide
    vi.advanceTimersByTime(5000)
    expect(controller.visible.value).toBe(true)

    // Retry re-runs ONLY flaky task, not ok
    const retryPromise = controller.retryFailed()
    await vi.advanceTimersByTimeAsync(50)
    await retryPromise
    expect(okCalls).toBe(1)
    expect(flakyCalls).toBe(2)
    expect(controller.phase.value).toBe('ready')
    expect(controller.percent.value).toBe(100)
    expect(controller.failedCount.value).toBe(0)
  })

  it('does not wedge tasks in loading status when stop() interrupts an in-flight load or when prioritize() is called after stop()', async () => {
    const mk = (name) => defineComponent({ name, render: () => h('div', name) })
    const g1 = deferred()
    let bCalls = 0
    let resolverCalls = 0
    const controller = createAppPreloadController({
      initialDelayMs: 0,
      startupConcurrency: 1,
      tasks: [
        { id: 'a', label: 'A', stage: 'startup', loader: () => g1.promise.then(() => ({ default: mk('A') })) },
        { id: 'b', label: 'B', stage: 'startup', loader: () => { bCalls += 1; return Promise.resolve({ default: mk('B') }) } },
      ],
    })
    controller.registerTaskResolver('a', () => { resolverCalls += 1 })

    const firstRun = controller.start()
    await Promise.resolve()
    expect(controller.tasks[0].status).toBe('loading')

    // Stop while task a is in-flight, and also call prioritize('b') while stopped
    controller.stop()
    expect(await controller.prioritize('b')).toBe(false)
    expect(bCalls).toBe(0)
    expect(controller.tasks[1].status).toBe('pending')

    // Task a resolves while stopped -> because its extra resolver was skipped, it resets to pending (NOT stuck at loading)
    g1.resolve()
    await firstRun
    await flushPromises()
    expect(controller.tasks[0].status).toBe('pending')
    expect(resolverCalls).toBe(0)

    // Restarting finishes cleanly to ready and runs task a's resolver + task b
    const secondRun = controller.start()
    await vi.advanceTimersByTimeAsync(100)
    await secondRun
    expect(controller.phase.value).toBe('ready')
    expect(controller.completedCount.value).toBe(2)
    expect(resolverCalls).toBe(1)
    expect(bCalls).toBe(1)
  })

  it('recovers cleanly from same-tick pause() + resume() while a worker is waiting in waitSlice without deadlocking', async () => {
    const mk = (name) => defineComponent({ name, render: () => h('div', name) })
    const g1 = deferred()
    const controller = createAppPreloadController({
      initialDelayMs: 0,
      startupConcurrency: 1,
      tasks: [
        { id: 't1', label: 'T1', stage: 'startup', loader: () => g1.promise.then(() => ({ default: mk('T1') })) },
        { id: 't2', label: 'T2', stage: 'idle', loader: () => Promise.resolve({ default: mk('T2') }) },
      ],
    })

    const runPromise = controller.start()
    await Promise.resolve()
    g1.resolve()
    await Promise.resolve()
    await Promise.resolve()
    await vi.advanceTimersByTimeAsync(5) // worker is now awaiting waitSlice('idle') (40ms timer)

    // Rapid lock -> unlock in the same tick before activeRunPromise exits
    controller.pause()
    expect(controller.phase.value).toBe('paused')
    const resumePromise = controller.resume()
    expect(controller.phase.value).toBe('loading')

    await vi.advanceTimersByTimeAsync(150)
    await Promise.all([runPromise, resumePromise])
    expect(controller.phase.value).toBe('ready')
    expect(controller.completedCount.value).toBe(2)
    expect(controller.tasks.map((t) => t.status)).toEqual(['loaded', 'loaded'])
  })

  it('clears pre-start paused state when start() is called explicitly and warns without throwing if logDebug fails', async () => {
    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {})
    const logDebug = vi.fn(() => {
      throw new Error('ipc closed')
    })
    window.wechatDesktop = { logDebug }
    const mk = (name) => defineComponent({ name, render: () => h('div', name) })
    const controller = createAppPreloadController({
      initialDelayMs: 0,
      startupConcurrency: 2,
      autoHideDelayMs: 500,
      tasks: [
        { id: 't1', label: 'T1', stage: 'startup', loader: () => Promise.resolve({ default: mk('T1') }) },
        { id: 't2', label: 'T2', stage: 'idle', loader: () => Promise.resolve({ default: mk('T2') }) },
      ],
    })
    try {
      // Pause called before start() (e.g. lock screen on non-workspace route)
      controller.pause()
      expect(controller.phase.value).toBe('idle')

      // Explicit start() must clear paused and complete all tasks rather than deadlocking in 'paused'
      const runPromise = controller.start()
      await vi.advanceTimersByTimeAsync(100)
      await runPromise

      expect(controller.phase.value).toBe('ready')
      expect(controller.completedCount.value).toBe(2)
      expect(controller.percent.value).toBe(100)
      expect(logDebug).toHaveBeenCalledTimes(1)
      expect(warnSpy).toHaveBeenCalledWith('[app-preload] 写入调试日志失败:', expect.any(Error))

      // Subsequent pause + resume after already ready must NOT re-log complete
      controller.pause()
      await controller.resume()
      expect(controller.phase.value).toBe('ready')
      expect(logDebug).toHaveBeenCalledTimes(1)

      vi.advanceTimersByTime(500)
      expect(controller.visible.value).toBe(false)
    } finally {
      delete window.wechatDesktop
    }
  })

  it('recovers from same-tick pause()/stop() + start() during initialDelayMs without deadlocking on cancelled delay', async () => {
    const mk = (name) => defineComponent({ name, render: () => h('div', name) })
    const controller = createAppPreloadController({
      initialDelayMs: 300,
      startupConcurrency: 2,
      autoHideDelayMs: 500,
      tasks: [
        { id: 't1', label: 'T1', stage: 'startup', loader: () => Promise.resolve({ default: mk('T1') }) },
        { id: 't2', label: 'T2', stage: 'idle', loader: () => Promise.resolve({ default: mk('T2') }) },
      ],
    })

    // Start, then during initialDelayMs call pause() and start() in the SAME tick
    const first = controller.start()
    vi.advanceTimersByTime(50)
    controller.pause()
    expect(controller.phase.value).toBe('paused')
    const second = controller.start()

    await vi.advanceTimersByTimeAsync(500)
    await Promise.all([first, second])
    expect(controller.phase.value).toBe('ready')
    expect(controller.completedCount.value).toBe(2)
  })

  it('does not double-log complete when prioritize() finishes all tasks before initialDelayMs expires, and preserves error totalDurationMs across pause/resume', async () => {
    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {})
    const logDebug = vi.fn()
    window.wechatDesktop = { logDebug }
    const mk = (name) => defineComponent({ name, render: () => h('div', name) })
    try {
      const c1 = createAppPreloadController({
        initialDelayMs: 300,
        autoHideDelayMs: 500,
        tasks: [
          { id: 'only', label: 'Only', stage: 'startup', loader: () => Promise.resolve({ default: mk('Only') }) },
        ],
      })
      const run1 = c1.start()
      vi.advanceTimersByTime(50)
      await c1.prioritize('only')
      expect(c1.phase.value).toBe('ready')
      expect(logDebug).toHaveBeenCalledTimes(1)

      // When the initial 300ms delay later expires, finalizeRunState must NOT re-log complete!
      await vi.advanceTimersByTimeAsync(350)
      await run1
      expect(logDebug).toHaveBeenCalledTimes(1)

      // Error phase: pause() + resume() after a long pause must NOT overwrite totalDurationMs
      const c2 = createAppPreloadController({
        initialDelayMs: 0,
        tasks: [
          { id: 'bad', label: 'Bad', stage: 'startup', loader: () => Promise.reject(new Error('boom')) },
        ],
      })
      await c2.start()
      expect(c2.phase.value).toBe('error')
      const originalDuration = c2.totalDurationMs.value
      expect(originalDuration).toBeTypeOf('number')

      vi.advanceTimersByTime(60_000)
      c2.pause()
      await c2.resume()
      expect(c2.phase.value).toBe('error')
      expect(c2.totalDurationMs.value).toBe(originalDuration)
      expect(warnSpy).toHaveBeenCalled()
    } finally {
      delete window.wechatDesktop
    }
  })
})

describe('AppPreloadIndicator UI', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    setActivePinia(createPinia())
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.restoreAllMocks()
  })

  it('renders spinner, progress bar, error retry, dismiss, and auto-hide cleanly', async () => {
    vi.spyOn(console, 'warn').mockImplementation(() => {})
    const g1 = deferred()
    let g2Attempts = 0
    let g2Gate = deferred()
    const mk = (n) => defineComponent({ name: n, render: () => h('div', n) })

    const controller = createAppPreloadController({
      initialDelayMs: 0,
      startupConcurrency: 1,
      autoHideDelayMs: 1200,
      tasks: [
        { id: 't1', label: '查本会话与媒体预览', stage: 'startup', loader: () => g1.promise.then(() => ({ default: mk('T1') })) },
        {
          id: 't2',
          label: '会话详情与统计',
          stage: 'startup',
          loader: () => {
            g2Attempts += 1
            if (g2Attempts === 1) return Promise.reject(new Error('load failed'))
            return g2Gate.promise.then(() => ({ default: mk('T2') }))
          },
        },
      ],
    })

    const wrapper = mount(AppPreloadIndicator, {
      props: { controller },
    })
    try {
      // Idle -> hidden
      expect(wrapper.find('[data-testid="app-preload-indicator"]').exists()).toBe(false)

      const runPromise = controller.start()
      await nextTick()

      // Loading -> shows spinner, progressbar, current task label, 0/2 · 0%
      const card = wrapper.get('[data-testid="app-preload-indicator"]')
      expect(card.attributes('data-phase')).toBe('loading')
      expect(card.attributes('role')).toBe('status')
      expect(wrapper.find('[data-testid="app-preload-spinner"]').exists()).toBe(true)
      expect(wrapper.get('[data-testid="app-preload-text"]').text()).toContain('查本会话与媒体预览')
      expect(wrapper.get('[data-testid="app-preload-metrics"]').text()).toBe('0/2 · 0%')
      expect(wrapper.get('[data-testid="app-preload-progressbar"]').attributes('aria-valuenow')).toBe('0')

      // Resolve t1 -> t2 fails -> error state with retry button
      g1.resolve()
      await vi.advanceTimersByTimeAsync(30)
      await runPromise
      await nextTick()

      expect(wrapper.get('[data-testid="app-preload-indicator"]').attributes('data-phase')).toBe('error')
      expect(wrapper.get('[data-testid="app-preload-indicator"]').attributes('role')).toBe('alert')
      expect(wrapper.get('[data-testid="app-preload-text"]').text()).toContain('部分功能预加载失败（1 项）')
      expect(wrapper.get('[data-testid="app-preload-text"]').text()).toContain('会话详情与统计')
      expect(wrapper.get('[data-testid="app-preload-metrics"]').text()).toBe('1/2 · 50%')
      expect(wrapper.find('[data-testid="app-preload-retry"]').exists()).toBe(true)

      // Reduced motion from active Pinia theme store propagates reactively
      const themeStore = useThemeStore()
      themeStore.reducedMotion = true
      await nextTick()
      expect(wrapper.get('[data-testid="app-preload-indicator"]').classes()).toContain('is-reduced-motion')

      // Click retry -> resumes loading -> resolves -> ready -> auto-hides
      await wrapper.get('[data-testid="app-preload-retry"]').trigger('click')
      await nextTick()
      expect(wrapper.get('[data-testid="app-preload-indicator"]').attributes('data-phase')).toBe('loading')
      g2Gate.resolve()
      await vi.advanceTimersByTimeAsync(30)
      await flushPromises()
      await nextTick()

      expect(wrapper.get('[data-testid="app-preload-indicator"]').attributes('data-phase')).toBe('ready')
      expect(wrapper.get('[data-testid="app-preload-text"]').text()).toContain('常用功能已预加载')
      expect(wrapper.get('[data-testid="app-preload-metrics"]').text()).toBe('2/2 · 100%')

      // Manual dismiss hides immediately
      await wrapper.get('[data-testid="app-preload-dismiss"]').trigger('click')
      await nextTick()
      expect(wrapper.find('[data-testid="app-preload-indicator"]').exists()).toBe(false)
    } finally {
      wrapper.unmount()
    }
  })

  it('mounts cleanly without an active Pinia instance (no silent catch fallback and no Vue injection warning)', async () => {
    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {})
    setActivePinia(undefined)
    const mk = (n) => defineComponent({ name: n, render: () => h('div', n) })
    const gate = deferred()
    const controller = createAppPreloadController({
      initialDelayMs: 0,
      tasks: [
        { id: 't1', label: '独立模块', stage: 'startup', loader: () => gate.promise.then(() => ({ default: mk('Solo') })) },
      ],
    })
    const wrapper = mount(AppPreloadIndicator, {
      props: { controller },
    })
    try {
      const runPromise = controller.start()
      await nextTick()
      const card = wrapper.get('[data-testid="app-preload-indicator"]')
      expect(card.attributes('data-phase')).toBe('loading')
      expect(card.classes()).not.toContain('is-reduced-motion')
      expect(warnSpy).not.toHaveBeenCalled()
      gate.resolve()
      await vi.advanceTimersByTimeAsync(20)
      await runPromise
    } finally {
      wrapper.unmount()
    }
  })
})

describe('useChatWarmup hover prefetch & safe idle backend warmup', () => {
  beforeEach(() => {
    vi.useFakeTimers()
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.restoreAllMocks()
  })

  it('resolves hover/focus preload intents for all chat toolbar and detail triggers', () => {
    const container = document.createElement('div')
    container.innerHTML = `
      <div data-testid="session-list-header-actions">
        <button data-testid="today-overview-trigger"><span>今日概览</span></button>
        <button><span>消息回顾</span></button>
      </div>
      <input aria-label="统一搜索" />
      <button aria-label="从这段聊天提问"><span>提问</span></button>
      <button aria-label="语音转文字"><svg></svg></button>
      <button aria-label="媒体资源"><svg></svg></button>
      <button title="查本会话 (Ctrl+F)"><span>查本会话</span></button>
      <button data-testid="chat-session-detail-btn"><span>详情</span></button>
      <button aria-controls="group-members-sidebar"></button>
      <div data-testid="session-detail-drawer">
        <button data-testid="drawer-tab-ai"><span>AI 助手</span></button>
        <button><span>聊天画像</span></button>
        <button><span>生成聊天纪要</span></button>
      </div>
      <div class="message-list"><img src="/img.png" /></div>
      <button aria-label="无关按钮">其他</button>
    `
    expect(resolveHoverPreloadIntent(container.querySelector('[data-testid="chat-session-detail-btn"] span'))).toEqual({ taskId: 'session-detail', dataWarmup: 'session-detail' })
    expect(resolveHoverPreloadIntent(container.querySelector('button[aria-label="语音转文字"] svg'))).toEqual({ taskId: 'voice-sidebar', dataWarmup: 'voice-status' })
    expect(resolveHoverPreloadIntent(container.querySelector('button[aria-label="媒体资源"]'))).toEqual({ taskId: 'resource-sidebar', dataWarmup: null })
    expect(resolveHoverPreloadIntent(container.querySelector('button[title*="查本会话"] span'))).toEqual({ taskId: 'chat-overlays', dataWarmup: null })
    expect(resolveHoverPreloadIntent(container.querySelector('button[aria-label="从这段聊天提问"]'))).toEqual({ taskId: 'chat-agent', dataWarmup: null })
    expect(resolveHoverPreloadIntent(container.querySelector('[data-testid="drawer-tab-ai"]'))).toEqual({ taskId: 'chat-agent', dataWarmup: null })
    expect(resolveHoverPreloadIntent(container.querySelector('button[aria-controls="group-members-sidebar"]'))).toEqual({ taskId: 'group-members', dataWarmup: null })
    expect(resolveHoverPreloadIntent(container.querySelector('input[aria-label="统一搜索"]'))).toEqual({ taskId: 'search-workspace', dataWarmup: null })
    expect(resolveHoverPreloadIntent(container.querySelector('[data-testid="today-overview-trigger"] span'))).toEqual({ taskId: 'today-overview', dataWarmup: null })
    expect(resolveHoverPreloadIntent(container.querySelectorAll('[data-testid="session-list-header-actions"] button')[1])).toEqual({ taskId: 'message-review', dataWarmup: null })
    expect(resolveHoverPreloadIntent(container.querySelectorAll('[data-testid="session-detail-drawer"] button')[1])).toEqual({ taskId: 'chat-insights', dataWarmup: null })
    expect(resolveHoverPreloadIntent(container.querySelectorAll('[data-testid="session-detail-drawer"] button')[2])).toEqual({ taskId: 'chat-minutes', dataWarmup: null })
    expect(resolveHoverPreloadIntent(container.querySelector('.message-list img'))).toEqual({ taskId: 'chat-overlays', dataWarmup: null })
    expect(resolveHoverPreloadIntent(container.querySelector('button[aria-label="无关按钮"]'))).toBeNull()
  })

  it('triggers immediate chunk prioritize + debounced data warmup on hover, ignores child pointerout, warms on idle, and aborts on switch/lock/drawer-open', async () => {
    const signals = []
    const api = {
      getChatSessionDetailExtra: vi.fn(async ({ signal }) => {
        signals.push({ kind: 'extra', signal })
        return { status: 'success' }
      }),
    }
    const refreshVoiceTranscriptionStatus = vi.fn(async () => ({ available: true }))
    const prioritize = vi.fn(async () => true)

    const active = ref(true)
    const ready = ref(true)
    const suspended = ref(false)
    const syncing = ref(true) // starts syncing -> idle & SQLite hover warmup must WAIT!
    const loadingContacts = ref(false)
    const loadingMessages = ref(false)
    const detailDrawerOpen = ref(false)
    const selectedAccount = ref('acc_1')
    const selectedContact = ref({ username: 'wxid_peer_1' })
    const snapshotGeneration = ref('generation-11111111111111111111111111111111')

    const Host = defineComponent({
      setup() {
        const rootRef = ref(null)
        useChatWarmup({
          rootRef,
          active,
          ready,
          suspended,
          syncing,
          loadingContacts,
          loadingMessages,
          detailDrawerOpen,
          selectedAccount,
          selectedContact,
          snapshotGeneration,
          api,
          refreshVoiceTranscriptionStatus,
          preload: { prioritize },
          hoverDataDelayMs: 100,
          idleWarmupDelayMs: 500,
        })
        return () => h('div', { ref: rootRef }, [
          h('button', { 'data-testid': 'chat-session-detail-btn' }, [h('span', { class: 'detail-lbl' }, '详情')]),
          h('button', { 'aria-label': '语音转文字' }, [h('span', { class: 'voice-lbl' }, '语音')]),
          h('button', { title: '查本会话 (Ctrl+F)' }, '查本会话'),
        ])
      },
    })

    const wrapper = mount(Host, { attachTo: document.body })
    try {
      // While syncing=true, idle warmup does NOT fire and detail hover only prioritizes chunk (no SQLite scan)
      await vi.advanceTimersByTimeAsync(1000)
      expect(api.getChatSessionDetailExtra).not.toHaveBeenCalled()
      await wrapper.get('[data-testid="chat-session-detail-btn"]').trigger('pointerover')
      expect(prioritize).toHaveBeenCalledWith('session-detail')
      await vi.advanceTimersByTimeAsync(150)
      expect(api.getChatSessionDetailExtra).not.toHaveBeenCalled()
      await wrapper.get('[data-testid="chat-session-detail-btn"]').trigger('pointerout')

      // Hovering voice button immediately prioritizes chunk; leaving before 100ms cancels voice data warmup
      const voiceBtn = wrapper.get('button[aria-label="语音转文字"]')
      const voiceLbl = wrapper.get('.voice-lbl')
      await voiceBtn.trigger('pointerover')
      expect(prioritize).toHaveBeenCalledWith('voice-sidebar')
      await vi.advanceTimersByTimeAsync(50)
      await voiceBtn.trigger('pointerout')
      await vi.advanceTimersByTimeAsync(100)
      expect(refreshVoiceTranscriptionStatus).not.toHaveBeenCalled()

      // Moving pointer from button onto its child <span> (pointerout with relatedTarget inside same button) MUST NOT cancel debounce!
      await voiceBtn.trigger('pointerover')
      await vi.advanceTimersByTimeAsync(50)
      voiceBtn.element.dispatchEvent(new MouseEvent('pointerout', { bubbles: true, relatedTarget: voiceLbl.element }))
      await vi.advanceTimersByTimeAsync(60)
      expect(refreshVoiceTranscriptionStatus).toHaveBeenCalledTimes(1)

      // Once syncing ends, idle warmup runs ONCE after 500ms (single cancellable detail-extra call)
      syncing.value = false
      await nextTick()
      await vi.advanceTimersByTimeAsync(550)
      await flushPromises()
      expect(api.getChatSessionDetailExtra).toHaveBeenCalledTimes(1)

      // Hovering detail button for same (account, username, generation) does NOT re-call detail-extra (deduplicated!)
      await wrapper.get('[data-testid="chat-session-detail-btn"]').trigger('pointerover')
      expect(prioritize).toHaveBeenCalledWith('session-detail')
      await vi.advanceTimersByTimeAsync(150)
      expect(api.getChatSessionDetailExtra).toHaveBeenCalledTimes(1)

      // Switching contact starts a new idle warmup, which aborts cleanly if detail drawer opens mid-flight!
      const pendingExtra = deferred()
      api.getChatSessionDetailExtra.mockImplementationOnce(({ signal }) => {
        signals.push({ kind: 'extra-2', signal })
        return pendingExtra.promise
      })
      selectedContact.value = { username: 'wxid_peer_2' }
      await nextTick()
      await vi.advanceTimersByTimeAsync(550)
      await flushPromises()
      expect(api.getChatSessionDetailExtra).toHaveBeenCalledTimes(2)
      const secondExtraSignal = signals.at(-1).signal
      expect(secondExtraSignal.aborted).toBe(false)

      // User opens SessionDetailDrawer -> warmup request aborts immediately so real drawer has full priority!
      detailDrawerOpen.value = true
      await nextTick()
      expect(secondExtraSignal.aborted).toBe(true)

      // New snapshot generation invalidates cache key and warms cleanly once drawer closes
      detailDrawerOpen.value = false
      snapshotGeneration.value = 'generation-22222222222222222222222222222222'
      await nextTick()
      await vi.advanceTimersByTimeAsync(550)
      await flushPromises()
      expect(api.getChatSessionDetailExtra).toHaveBeenCalledTimes(3)

      // Locking app prevents any further hover or idle warmup
      suspended.value = true
      await nextTick()
      prioritize.mockClear()
      await wrapper.get('button[title*="查本会话"]').trigger('pointerover')
      expect(prioritize).not.toHaveBeenCalled()
    } finally {
      wrapper.unmount()
    }
  })

  it('does not schedule idle warmup on mount when detailDrawerOpen is already true', async () => {
    const api = {
      getChatSessionDetailExtra: vi.fn(async () => ({ status: 'success' })),
    }
    const Host = defineComponent({
      setup() {
        const rootRef = ref(null)
        useChatWarmup({
          rootRef,
          active: ref(true),
          ready: ref(true),
          suspended: ref(false),
          syncing: ref(false),
          loadingContacts: ref(false),
          loadingMessages: ref(false),
          detailDrawerOpen: ref(true),
          selectedAccount: ref('acc_1'),
          selectedContact: ref({ username: 'wxid_peer_open' }),
          snapshotGeneration: ref('generation-open'),
          api,
          idleWarmupDelayMs: 40,
        })
        return () => h('div', { ref: rootRef })
      },
    })
    const wrapper = mount(Host)
    try {
      await vi.advanceTimersByTimeAsync(200)
      await flushPromises()
      expect(api.getChatSessionDetailExtra).not.toHaveBeenCalled()
    } finally {
      wrapper.unmount()
    }
  })

  it('does not leak private account/username strings in warmup failure logs and clears error after later success', async () => {
    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {})
    const api = {
      getChatSessionDetailExtra: vi.fn()
        .mockRejectedValueOnce(new Error('db failed for wxid_secret_peer'))
        .mockResolvedValueOnce({ status: 'success' }),
    }
    const snapshotGeneration = ref('generation-33333333333333333333333333333333')
    let warmupApi = null
    const Host = defineComponent({
      setup() {
        const rootRef = ref(null)
        warmupApi = useChatWarmup({
          rootRef,
          active: ref(true),
          ready: ref(true),
          suspended: ref(false),
          syncing: ref(false),
          loadingContacts: ref(false),
          loadingMessages: ref(false),
          selectedAccount: ref('acc_secret'),
          selectedContact: ref({ username: 'wxid_secret_peer' }),
          snapshotGeneration,
          api,
          idleWarmupDelayMs: 50,
        })
        return () => h('div', { ref: rootRef })
      },
    })
    const wrapper = mount(Host)
    try {
      await vi.advanceTimersByTimeAsync(100)
      await flushPromises()
      expect(warnSpy).toHaveBeenCalled()
      expect(JSON.stringify(warnSpy.mock.calls)).not.toContain('wxid_secret_peer')
      expect(JSON.stringify(warnSpy.mock.calls)).not.toContain('acc_secret')
      expect(warmupApi.lastWarmupError.value).toBe('会话详情缓存预热失败')

      // Next snapshot generation succeeds and clears lastWarmupError
      snapshotGeneration.value = 'generation-44444444444444444444444444444444'
      await nextTick()
      await vi.advanceTimersByTimeAsync(100)
      await flushPromises()
      expect(warmupApi.lastWarmupError.value).toBe('')
    } finally {
      wrapper.unmount()
    }
  })

  it('deduplicates concurrent in-flight detail-extra warmups across idle and hover triggers and cleans up on abort/error', async () => {
    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {})
    const gates = []
    const signals = []
    const api = {
      getChatSessionDetailExtra: vi.fn(({ signal }) => {
        const g = deferred()
        gates.push(g)
        signals.push(signal)
        return g.promise
      }),
    }
    const detailDrawerOpen = ref(false)
    const selectedContact = ref({ username: 'wxid_dedup_1' })
    const snapshotGeneration = ref('generation-dedup-1')
    let warmupApi = null

    const Host = defineComponent({
      setup() {
        const rootRef = ref(null)
        warmupApi = useChatWarmup({
          rootRef,
          active: ref(true),
          ready: ref(true),
          suspended: ref(false),
          syncing: ref(false),
          loadingContacts: ref(false),
          loadingMessages: ref(false),
          detailDrawerOpen,
          selectedAccount: ref('acc_dedup'),
          selectedContact,
          snapshotGeneration,
          api,
          hoverDataDelayMs: 60,
          idleWarmupDelayMs: 120,
        })
        return () => h('div', { ref: rootRef }, [
          h('button', { 'data-testid': 'chat-session-detail-btn' }, '详情'),
        ])
      },
    })

    const wrapper = mount(Host, { attachTo: document.body })
    try {
      // 1. Idle warmup starts first (in-flight); hovering detail button must NOT issue a second concurrent request
      await vi.advanceTimersByTimeAsync(130)
      expect(api.getChatSessionDetailExtra).toHaveBeenCalledTimes(1)
      expect(warmupApi.inFlightDetailKeys.size).toBe(1)

      const detailBtn = wrapper.get('[data-testid="chat-session-detail-btn"]')
      await detailBtn.trigger('pointerover')
      await vi.advanceTimersByTimeAsync(100)
      expect(api.getChatSessionDetailExtra).toHaveBeenCalledTimes(1)

      // 2. Opening drawer aborts in-flight warmup -> inFlightDetailKeys clears immediately even before promise settles
      detailDrawerOpen.value = true
      await nextTick()
      expect(signals[0].aborted).toBe(true)
      expect(warmupApi.inFlightDetailKeys.size).toBe(0)

      // 3. Closing drawer on same session -> hover warmup starts first, then idle warmup fires while hover is in-flight -> deduplicated!
      detailDrawerOpen.value = false
      await nextTick()
      await detailBtn.trigger('pointerout')
      await detailBtn.trigger('pointerover')
      await vi.advanceTimersByTimeAsync(70)
      expect(api.getChatSessionDetailExtra).toHaveBeenCalledTimes(2)
      expect(warmupApi.inFlightDetailKeys.size).toBe(1)

      // Re-hovering while still in-flight must NOT abort or duplicate
      await detailBtn.trigger('pointerout')
      await detailBtn.trigger('pointerover')
      await vi.advanceTimersByTimeAsync(100)
      expect(api.getChatSessionDetailExtra).toHaveBeenCalledTimes(2)
      expect(signals[1].aborted).toBe(false)

      // 4. Rejecting in-flight request clears inFlightDetailKeys so a later retry succeeds
      gates[1].reject(new Error('transient read error'))
      await flushPromises()
      expect(warmupApi.inFlightDetailKeys.size).toBe(0)
      expect(warnSpy).toHaveBeenCalled()

      await detailBtn.trigger('pointerout')
      await detailBtn.trigger('pointerover')
      await vi.advanceTimersByTimeAsync(70)
      expect(api.getChatSessionDetailExtra).toHaveBeenCalledTimes(3)
      gates[2].resolve({ status: 'success' })
      await flushPromises()
      expect(warmupApi.inFlightDetailKeys.size).toBe(0)
      expect(warmupApi.warmedDetailKeys.has('acc_dedup::wxid_dedup_1::generation-dedup-1')).toBe(true)
    } finally {
      wrapper.unmount()
    }
  })
})

describe('app.vue & chat page preload wiring invariants', () => {
  afterEach(() => {
    resetAppPreloadForTests()
    delete window.wechatDesktop
    delete process.client
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it('wires all ChatPage lazy panels to canonical CHAT_PANEL_LOADERS and initializes useChatWarmup', () => {
    const chatSrc = readFrontendFile('pages/chat/[[username]].vue')
    for (const key of [
      'ResourceSidebar',
      'VoiceTranscriptionSidebar',
      'QuickSwitcher',
      'ChatOverlays',
      'MessageReview',
      'SearchWorkspace',
      'GroupMembersSidebar',
      'SessionDetailDrawer',
      'ChatAgentPanel',
      'ChatInsightsPanel',
      'ChatMinutesDialog',
    ]) {
      expect(chatSrc).toContain(`CHAT_PANEL_LOADERS.${key}`)
      expect(typeof CHAT_PANEL_LOADERS[key]).toBe('function')
    }
    const sessionPanelSrc = readFrontendFile('components/chat/SessionListPanel.vue')
    expect(sessionPanelSrc).toContain('CHAT_PANEL_LOADERS.TodayOverviewPopover')
    expect(typeof CHAT_PANEL_LOADERS.TodayOverviewPopover).toBe('function')
    expect(typeof APP_DIALOG_LOADERS.SettingsDialog).toBe('function')
    expect(typeof APP_DIALOG_LOADERS.GlobalSearchDialog).toBe('function')
    expect(chatSrc).toContain('useChatWarmup(')
    expect(DEFAULT_APP_PRELOAD_TASKS.length).toBe(14)

    // Guard against empty catch {} regressions in preload modules
    expect(readFrontendFile('composables/useAppPreload.js')).not.toMatch(/catch\s*\{\s*\}/)
    expect(readFrontendFile('components/AppPreloadIndicator.vue')).not.toMatch(/catch\s*\{\s*\}/)
  })

  it('hides AppPreloadIndicator in standalone child windows and setup routes, and shows it on main workspace routes', async () => {
    process.client = true
    resetAppPreloadForTests()
    const states = {}
    const route = reactive({ path: '/connection', query: {} })
    for (const [k, v] of Object.entries({
      computed,
      ref,
      watch,
      onMounted,
      onBeforeUnmount,
      storeToRefs,
      useState: (key, init) => (states[key] ??= ref(init())),
      useRoute: () => route,
      useRouter: () => ({ currentRoute: ref(route), push: vi.fn(), beforeEach: vi.fn(() => vi.fn()) }),
      useSettingsDialog: () => ({
        open: ref(false),
        focusTarget: ref(''),
        replyTarget: ref(null),
        accelerationOpen: ref(false),
        openDialog: vi.fn(),
        closeLocalAcceleration: vi.fn(),
        closeDialog: vi.fn(),
      }),
      useApiBase: () => '/api',
      $fetch: vi.fn().mockResolvedValue({ accounts: ['acc_1'], chat_accounts: ['acc_1'] }),
      navigateTo: vi.fn(),
    })) {
      vi.stubGlobal(k, v)
    }

    const StubEmpty = defineComponent({ render: () => null })
    const mountApp = () => mount(App, {
      global: {
        plugins: [createPinia()],
        components: {
          SidebarRail: StubEmpty,
          DesktopTitleBar: StubEmpty,
          SearchReturnBar: StubEmpty,
          NuxtPage: defineComponent({ inheritAttrs: false, render: () => h('main', 'page') }),
        },
      },
    })

    // Setup route (/connection) -> indicator stays hidden and preload does not start
    let wrapper = mountApp()
    await flushPromises()
    expect(wrapper.findComponent(AppPreloadIndicator).exists()).toBe(false)
    expect(useAppPreload().phase.value).toBe('idle')
    wrapper.unmount()

    // Standalone popout window -> indicator stays hidden
    route.path = '/chat/wxid_peer'
    window.wechatDesktop = { __brand: 'xwechat', isSessionWindow: true }
    wrapper = mountApp()
    await flushPromises()
    expect(wrapper.findComponent(AppPreloadIndicator).exists()).toBe(false)
    wrapper.unmount()

    // Main window on /chat -> AppPreloadIndicator mounts cleanly; navigating to /wrapped pauses & hides it
    delete window.wechatDesktop
    wrapper = mountApp()
    await flushPromises()
    expect(wrapper.findComponent(AppPreloadIndicator).exists()).toBe(true)

    route.path = '/wrapped'
    await nextTick()
    expect(wrapper.findComponent(AppPreloadIndicator).exists()).toBe(false)
    expect(useAppPreload().phase.value).toBe('paused')
    wrapper.unmount()
  })

  it('does not deadlock in paused state after lock -> unlock on setup route before entering /chat', async () => {
    vi.useFakeTimers()
    process.client = true
    resetAppPreloadForTests()
    const states = {}
    const route = reactive({ path: '/connection', query: {} })
    const lockListeners = new Set()
    window.wechatDesktop = {
      __brand: 'xwechat',
      onAppLockChanged: (cb) => {
        lockListeners.add(cb)
        return () => { lockListeners.delete(cb) }
      },
    }
    const emitLock = (locked) => {
      for (const listener of [...lockListeners]) listener(locked)
    }
    for (const [k, v] of Object.entries({
      computed,
      ref,
      watch,
      onMounted,
      onBeforeUnmount,
      storeToRefs,
      useState: (key, init) => (states[key] ??= ref(init())),
      useRoute: () => route,
      useRouter: () => ({ currentRoute: ref(route), push: vi.fn(), beforeEach: vi.fn(() => vi.fn()) }),
      useSettingsDialog: () => ({
        open: ref(false),
        focusTarget: ref(''),
        replyTarget: ref(null),
        accelerationOpen: ref(false),
        openDialog: vi.fn(),
        closeLocalAcceleration: vi.fn(),
        closeDialog: vi.fn(),
      }),
      useApiBase: () => '/api',
      $fetch: vi.fn().mockResolvedValue({ accounts: ['acc_1'], chat_accounts: ['acc_1'] }),
      navigateTo: vi.fn(),
    })) {
      vi.stubGlobal(k, v)
    }

    const StubEmpty = defineComponent({ render: () => null })
    const wrapper = mount(App, {
      global: {
        plugins: [createPinia()],
        components: {
          SidebarRail: StubEmpty,
          DesktopTitleBar: StubEmpty,
          SearchReturnBar: StubEmpty,
          NuxtPage: defineComponent({ inheritAttrs: false, render: () => h('main', 'page') }),
        },
      },
    })
    try {
      await flushPromises()
      const preload = useAppPreload()
      expect(wrapper.findComponent(AppPreloadIndicator).exists()).toBe(false)
      expect(preload.phase.value).toBe('idle')
      expect(lockListeners.size).toBeGreaterThan(0)

      // Lock desktop while on /connection, then unlock while still on /connection
      emitLock(true)
      await nextTick()
      expect(preload.phase.value).toBe('idle')

      emitLock(false)
      await nextTick()
      expect(preload.phase.value).toBe('idle')

      // Navigate into /chat -> showPreloadIndicator becomes true and preload runs instead of deadlocking at 'paused'
      const startSpy = vi.spyOn(preload, 'start')
      route.path = '/chat'
      await nextTick()
      expect(wrapper.findComponent(AppPreloadIndicator).exists()).toBe(true)
      expect(startSpy).toHaveBeenCalledTimes(1)

      vi.advanceTimersByTime(400)
      await Promise.resolve()
      expect(preload.phase.value).not.toBe('paused')
      expect(['loading', 'ready']).toContain(preload.phase.value)
    } finally {
      wrapper.unmount()
      vi.useRealTimers()
    }
  })

  it('restarts singleton preload cleanly when App remounts on /connection after a prior stop() left phase paused', async () => {
    vi.useFakeTimers()
    process.client = true
    resetAppPreloadForTests()
    const states = {}
    const route = reactive({ path: '/chat', query: {} })
    for (const [k, v] of Object.entries({
      computed,
      ref,
      watch,
      onMounted,
      onBeforeUnmount,
      storeToRefs,
      useState: (key, init) => (states[key] ??= ref(init())),
      useRoute: () => route,
      useRouter: () => ({ currentRoute: ref(route), push: vi.fn(), beforeEach: vi.fn(() => vi.fn()) }),
      useSettingsDialog: () => ({
        open: ref(false),
        focusTarget: ref(''),
        replyTarget: ref(null),
        accelerationOpen: ref(false),
        openDialog: vi.fn(),
        closeLocalAcceleration: vi.fn(),
        closeDialog: vi.fn(),
      }),
      useApiBase: () => '/api',
      $fetch: vi.fn().mockResolvedValue({ accounts: ['acc_1'], chat_accounts: ['acc_1'] }),
      navigateTo: vi.fn(),
    })) {
      vi.stubGlobal(k, v)
    }

    const StubEmpty = defineComponent({ render: () => null })
    const mountApp = () => mount(App, {
      global: {
        plugins: [createPinia()],
        components: {
          SidebarRail: StubEmpty,
          DesktopTitleBar: StubEmpty,
          SearchReturnBar: StubEmpty,
          NuxtPage: defineComponent({ inheritAttrs: false, render: () => h('main', 'page') }),
        },
      },
    })

    let w1 = null
    let w2 = null
    try {
      // Mount 1 on /chat -> navigate to /wrapped (paused) -> unmount (stop() leaves stopped=true & phase='paused')
      w1 = mountApp()
      await flushPromises()
      route.path = '/wrapped'
      await nextTick()
      const preload = useAppPreload()
      expect(preload.phase.value).toBe('paused')
      w1.unmount()
      w1 = null

      // Mount 2 on /connection (showPreloadIndicator=false), then navigate to /chat -> must NOT stay stuck in paused!
      route.path = '/connection'
      w2 = mountApp()
      await flushPromises()
      route.path = '/chat'
      await nextTick()
      vi.advanceTimersByTime(400)
      await Promise.resolve()
      expect(preload.phase.value).not.toBe('paused')
      expect(['loading', 'ready']).toContain(preload.phase.value)
    } finally {
      w1?.unmount()
      w2?.unmount()
      vi.useRealTimers()
    }
  })
})
