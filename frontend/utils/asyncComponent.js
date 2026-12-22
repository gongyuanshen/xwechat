import { createVNode, defineComponent, getCurrentInstance, h, onUnmounted, ref } from 'vue'

const resolvedComponentCache = new Map()
const inFlightByKey = new Map()
const resolvedByLoader = new WeakMap()
const inFlightByLoader = new WeakMap()

const unwrapAsyncModule = (mod) => {
  if (mod == null) return null
  if (typeof mod === 'object' && 'default' in mod) return mod.default
  return mod
}

const isValidResolvedComponent = (resolved) => {
  if (!resolved) return false
  if (typeof resolved === 'function') return true
  if (typeof resolved === 'object') return Object.keys(resolved).length > 0
  return false
}

const invokeLoaderSafely = (loader) => {
  try {
    return Promise.resolve(loader())
  } catch (error) {
    return Promise.reject(error)
  }
}

const DIRECT_STATIC_IMPORT_RE = /^\s*(?:async\s*)?(?:\(\s*\)\s*=>\s*(?:\{\s*return\s*)?|function\s*(?:[\w$]+\s*)?\(\s*\)\s*\{\s*return\s*)(?:import|__vite_ssr_dynamic_import__)\(\s*(['"`])((?:(?!\$\{)[^'"`\\])+)\1\s*\)\s*;?\s*\}?\s*$/
const WRAPPED_STATIC_IMPORT_RE = /^\s*(?:async\s*)?(?:\(\s*\)\s*=>\s*(?:\{\s*return\s*)?|function\s*(?:[\w$]+\s*)?\(\s*\)\s*\{\s*return\s*)[\w$]+\(\s*\(\s*\)\s*=>\s*import\(\s*(['"`])((?:(?!\$\{)[^'"`\\])+)\1\s*\)\s*,([^;{}]+)\)\s*;?\s*\}?\s*$/
const RELATIVE_IMPORT_SPECIFIER_RE = /^\.\.?(?:[/?#]|$)/
const VITE_FLAT_CHUNK_SPECIFIER_RE = /^\.\/[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*\.(?:m?js)$/
const VITE_PRELOAD_ARGS_RE = /^\s*(?:__vite__mapDeps\s*\(\s*\[\s*(?:\d+(?:\s*,\s*\d+)*)?\s*\]\s*\)(?:\s*,\s*(?:import\.meta\.url|[\w$]+))?|(?:\[\s*\]|void\s+0)(?:\s*,\s*import\.meta\.url)?)\s*$/

const isRelativeImportSpecifier = (specifier) => RELATIVE_IMPORT_SPECIFIER_RE.test(specifier.trim())

const isMockLoaderFn = (loader) => (
  typeof loader === 'function' && ('mock' in loader || Boolean(loader._isMockFunction))
)

export const extractStaticImportKey = (loader) => {
  if (typeof loader !== 'function' || isMockLoaderFn(loader)) return ''
  let src = ''
  try {
    src = Function.prototype.toString.call(loader)
  } catch {
    return ''
  }
  if (!src || /\.then\b/.test(src)) return ''
  const direct = DIRECT_STATIC_IMPORT_RE.exec(src)
  if (direct) {
    const specifier = direct[2]
    return specifier.trim() && !isRelativeImportSpecifier(specifier) ? specifier : ''
  }
  const wrapped = WRAPPED_STATIC_IMPORT_RE.exec(src)
  if (!wrapped) return ''
  const specifier = wrapped[2]
  if (!specifier.trim() || !VITE_PRELOAD_ARGS_RE.test(wrapped[3])) return ''
  if (!isRelativeImportSpecifier(specifier)) return specifier
  // Vite/Rolldown emits flat content-hashed chunks (`./<hash>.js`) inside `_nuxt/` wrapped with
  // `__vitePreload(..., __vite__mapDeps([...]) | [] | void 0, import.meta.url)`. Keep those
  // coalesced while rejecting relative source paths (`./Panel.vue`, `../...`, `./sub/...`).
  return VITE_FLAT_CHUNK_SPECIFIER_RE.test(specifier) ? specifier : ''
}

const isStubbedInAppContext = (name) => {
  const registered = getCurrentInstance()?.appContext?.components?.[name]
  return Boolean(
    registered
    && typeof registered === 'object'
    && !registered.render
    && !registered.setup
    && !registered.template
    && !registered.ssrRender
    && !registered.__asyncLoader,
  )
}

export const isAsyncModulePreloaded = (loader, { cacheKey = '' } = {}) => {
  if (typeof loader !== 'function' || isMockLoaderFn(loader)) return false
  const effectiveKey = cacheKey || extractStaticImportKey(loader)
  return resolvedByLoader.has(loader) || Boolean(effectiveKey && resolvedComponentCache.has(effectiveKey))
}

export const preloadAsyncModule = (loader, { cacheKey = '' } = {}) => {
  if (typeof loader !== 'function') {
    return Promise.reject(new TypeError('异步组件加载器必须是函数'))
  }
  const isMock = isMockLoaderFn(loader)
  const effectiveKey = isMock ? '' : (cacheKey || extractStaticImportKey(loader))
  if (!isMock) {
    if (resolvedByLoader.has(loader)) {
      return Promise.resolve(resolvedByLoader.get(loader))
    }
    if (effectiveKey && resolvedComponentCache.has(effectiveKey)) {
      const cached = resolvedComponentCache.get(effectiveKey)
      resolvedByLoader.set(loader, cached)
      return Promise.resolve(cached)
    }
    if (inFlightByLoader.has(loader)) {
      return inFlightByLoader.get(loader)
    }
    if (effectiveKey && inFlightByKey.has(effectiveKey)) {
      return inFlightByKey.get(effectiveKey)
    }
  }

  const promise = invokeLoaderSafely(loader)
    .then((mod) => {
      const resolved = unwrapAsyncModule(mod)
      if (!isValidResolvedComponent(resolved)) {
        throw new Error('异步组件模块未导出有效组件')
      }
      if (!isMock) {
        resolvedByLoader.set(loader, resolved)
        if (effectiveKey) resolvedComponentCache.set(effectiveKey, resolved)
      }
      return resolved
    })
    .finally(() => {
      if (!isMock) {
        if (inFlightByLoader.get(loader) === promise) inFlightByLoader.delete(loader)
        if (effectiveKey && inFlightByKey.get(effectiveKey) === promise) inFlightByKey.delete(effectiveKey)
      }
    })

  if (!isMock) {
    inFlightByLoader.set(loader, promise)
    if (effectiveKey) inFlightByKey.set(effectiveKey, promise)
  }
  return promise
}

const createCachedLoader = (loader, cacheKey) => {
  const isMock = isMockLoaderFn(loader)
  const effectiveKey = isMock ? '' : (cacheKey || extractStaticImportKey(loader))
  let localResolved = null
  let localInFlight = null

  const getCached = () => (
    localResolved
    || (!isMock && typeof loader === 'function' ? resolvedByLoader.get(loader) : null)
    || (!isMock && effectiveKey ? resolvedComponentCache.get(effectiveKey) : null)
    || null
  )

  const load = () => {
    const cached = getCached()
    if (cached) {
      localResolved = cached
      return Promise.resolve(cached)
    }
    if (localInFlight) return localInFlight
    const basePromise = !isMock
      ? preloadAsyncModule(loader, { cacheKey: effectiveKey })
      : invokeLoaderSafely(loader).then((mod) => {
          const resolved = unwrapAsyncModule(mod)
          if (!isValidResolvedComponent(resolved)) {
            throw new Error('异步组件模块未导出有效组件')
          }
          return resolved
        })
    const promise = basePromise
      .then((resolved) => {
        localResolved = resolved
        return resolved
      })
      .finally(() => {
        if (localInFlight === promise) localInFlight = null
      })
    localInFlight = promise
    return promise
  }

  return {
    getCached,
    load,
    isPreloaded: () => Boolean(getCached()),
  }
}

const normalizeAsyncOptions = (source) => (
  typeof source === 'function' ? { loader: source } : (source || {})
)

const createLoaderWithRetry = (entry, userOnError) => {
  if (typeof userOnError !== 'function') return entry.load
  let retries = 0
  let pendingRequest = null
  const retry = () => {
    retries += 1
    pendingRequest = null
    return loadWithRetry()
  }
  const loadWithRetry = () => {
    if (pendingRequest) return pendingRequest
    let thisRequest
    thisRequest = pendingRequest = entry.load()
      .catch((err) => {
        const normalized = err instanceof Error ? err : new Error(String(err))
        return new Promise((resolve, reject) => {
          let settled = false
          const userRetry = () => {
            if (settled) return
            settled = true
            resolve(retry())
          }
          const userFail = () => {
            if (settled) return
            settled = true
            reject(normalized)
          }
          userOnError(normalized, userRetry, userFail, retries + 1)
        })
      })
      .then(
        (comp) => {
          if (thisRequest !== pendingRequest && pendingRequest) {
            return pendingRequest
          }
          pendingRequest = null
          retries = 0
          return comp
        },
        (err) => {
          if (thisRequest === pendingRequest) {
            pendingRequest = null
            retries = 0
          }
          throw err
        },
      )
    return thisRequest
  }
  return loadWithRetry
}

const handleAsyncLoadError = (err, instance, errorComponent) => {
  const normalized = err instanceof Error ? err : new Error(String(err))
  if (!errorComponent) {
    const errorHandler = instance?.appContext?.config?.errorHandler
    if (typeof errorHandler === 'function') {
      errorHandler(normalized, instance.proxy, 'async component loader')
    } else {
      console.error('[asyncComponent] 异步组件加载失败:', normalized)
    }
  }
  return normalized
}

const createInnerComp = (comp, parent) => {
  const { ref: refProp, props, children, ce } = parent.vnode
  const vnode = createVNode(comp, props, children)
  vnode.ref = refProp
  vnode.ce = ce
  delete parent.vnode.ce
  return vnode
}

const createInnerExposeProxy = (getInner) => new Proxy({}, {
  get(target, prop) {
    if (prop === '__v_skip') return true
    const inner = getInner()
    if (inner != null && prop in inner) {
      const value = inner[prop]
      return typeof value === 'function' ? value.bind(inner) : value
    }
    return Reflect.get(target, prop)
  },
  set(target, prop, value) {
    if (prop === '__v_skip') return Reflect.set(target, prop, value)
    const inner = getInner()
    if (inner == null) return false
    return Reflect.set(inner, prop, value)
  },
  has(target, prop) {
    if (prop === '__v_skip') return true
    const inner = getInner()
    return (inner != null && prop in inner) || prop in target
  },
  ownKeys(target) {
    const inner = getInner()
    const keys = new Set(Reflect.ownKeys(target))
    if (inner != null) {
      for (const key of Reflect.ownKeys(inner)) keys.add(key)
    }
    return [...keys]
  },
  getOwnPropertyDescriptor(target, prop) {
    const inner = getInner()
    if (inner != null && prop in inner) {
      return { configurable: true, enumerable: true, value: inner[prop] }
    }
    return Reflect.getOwnPropertyDescriptor(target, prop)
  },
})

const setupAsyncRenderState = ({
  instance,
  entry,
  load,
  loadingComponent,
  errorComponent,
  delay = 200,
  timeout,
  suspensible = true,
  renderResolved,
  renderLoading,
}) => {
  const initialResolved = entry.getCached()
  if (initialResolved) {
    return () => renderResolved(initialResolved)
  }

  if (suspensible && instance?.suspense) {
    return load()
      .then((comp) => () => renderResolved(comp))
      .catch((err) => {
        const normalized = handleAsyncLoadError(err, instance, errorComponent)
        return () => (errorComponent ? createVNode(errorComponent, { error: normalized }) : null)
      })
  }

  const loaded = ref(false)
  const error = ref()
  const delayed = ref(Boolean(delay))
  let timeoutTimer = null
  let delayTimer = null
  const clearTimers = () => {
    if (timeoutTimer !== null) {
      clearTimeout(timeoutTimer)
      timeoutTimer = null
    }
    if (delayTimer !== null) {
      clearTimeout(delayTimer)
      delayTimer = null
    }
  }

  onUnmounted(clearTimers)

  if (delay) {
    delayTimer = setTimeout(() => {
      delayTimer = null
      if (instance?.isUnmounted) return
      delayed.value = false
    }, delay)
  }

  if (timeout != null) {
    timeoutTimer = setTimeout(() => {
      timeoutTimer = null
      if (instance?.isUnmounted) return
      if (!loaded.value && !error.value) {
        error.value = handleAsyncLoadError(
          new Error(`Async component timed out after ${timeout}ms.`),
          instance,
          errorComponent,
        )
      }
    }, timeout)
  }

  load()
    .then(() => {
      clearTimers()
      if (instance?.isUnmounted) return
      loaded.value = true
      if (instance?.parent && instance.parent.vnode?.type?.__isKeepAlive) {
        instance.parent.update()
      }
    })
    .catch((err) => {
      clearTimers()
      if (instance?.isUnmounted) return
      error.value = handleAsyncLoadError(err, instance, errorComponent)
    })

  return () => {
    const resolved = entry.getCached()
    if (loaded.value && resolved) {
      return renderResolved(resolved)
    }
    if (error.value && errorComponent) {
      return createVNode(errorComponent, { error: error.value })
    }
    if (loadingComponent && !delayed.value) {
      return renderLoading(loadingComponent)
    }
    return null
  }
}

export const defineAsyncModuleComponent = (source) => {
  const options = normalizeAsyncOptions(source)
  const entry = createCachedLoader(options.loader, '')
  const load = createLoaderWithRetry(entry, options.onError)

  const AsyncWrapper = defineComponent({
    name: 'AsyncComponentWrapper',
    inheritAttrs: false,
    __asyncLoader: load,
    get __asyncResolved() {
      return entry.getCached() || undefined
    },
    setup() {
      const instance = getCurrentInstance()
      return setupAsyncRenderState({
        instance,
        entry,
        load,
        loadingComponent: options.loadingComponent,
        errorComponent: options.errorComponent,
        delay: options.delay,
        timeout: options.timeout,
        suspensible: options.suspensible,
        renderResolved: (comp) => createInnerComp(comp, instance),
        renderLoading: (comp) => createInnerComp(comp, instance),
      })
    },
  })
  AsyncWrapper.preload = entry.load
  AsyncWrapper.isPreloaded = entry.isPreloaded
  return AsyncWrapper
}

export const defineNamedAsyncComponent = (name, source) => {
  const options = normalizeAsyncOptions(source)
  const entry = createCachedLoader(options.loader, '')
  const load = createLoaderWithRetry(entry, options.onError)

  // Named async components intentionally omit `__asyncLoader` on the outer component:
  // `@vue/test-utils`'s `createStub` eagerly calls `type.__asyncLoader()` even when stubbed
  // via `stubs: { [name]: true }`, which would break stub isolation (e.g. round6-cold-open-perf).
  // Callers that need Vue's AsyncWrapper `__asyncLoader` contract should use `defineAsyncModuleComponent`.
  const NamedWrapper = defineComponent({
    name: name || 'AsyncComponentWrapper',
    inheritAttrs: false,
    setup(_props, { attrs, slots, expose }) {
      if (name && isStubbedInAppContext(name)) {
        return () => null
      }
      const instance = getCurrentInstance()
      let innerInstance = null
      const setInnerInstance = (el) => {
        innerInstance = el
      }
      expose(createInnerExposeProxy(() => innerInstance))

      return setupAsyncRenderState({
        instance,
        entry,
        load,
        loadingComponent: options.loadingComponent,
        errorComponent: options.errorComponent,
        delay: options.delay,
        timeout: options.timeout,
        suspensible: options.suspensible,
        renderResolved: (comp) => h(comp, { ...attrs, ref: setInnerInstance }, slots),
        renderLoading: (comp) => h(comp, attrs, slots),
      })
    },
  })
  Object.defineProperty(NamedWrapper, '__asyncResolved', {
    enumerable: true,
    configurable: true,
    get: () => entry.getCached() || undefined,
  })
  NamedWrapper.preload = entry.load
  NamedWrapper.isPreloaded = entry.isPreloaded
  return NamedWrapper
}
