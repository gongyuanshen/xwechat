<template>
  <div v-if="isDesktop" class="desktop-titlebar theme-scope" @dblclick="toggleMaximize">
    <div class="desktop-titlebar-left">
      <div class="desktop-titlebar-brand">
        <span class="desktop-titlebar-mark" aria-hidden="true">x</span>
        <span class="desktop-titlebar-title">xwechat</span>
      </div>
      <FluidStatusPill v-if="showFluidStatus" />
      <span v-if="themeError" role="alert" class="desktop-titlebar-error">{{ themeError }}</span>
    </div>
    <div class="flex-1" />

    <div v-if="!usesNativeWindowControls" class="desktop-titlebar-controls">
      <button
        class="desktop-titlebar-btn"
        type="button"
        aria-label="最小化"
        title="最小化"
        @click="minimize"
      >
        <span class="desktop-titlebar-icon desktop-titlebar-icon-minimize" />
      </button>

      <button
        class="desktop-titlebar-btn"
        type="button"
        aria-label="最大化"
        title="最大化"
        @click="toggleMaximize"
      >
        <span class="desktop-titlebar-icon desktop-titlebar-icon-maximize" />
      </button>

      <button
        class="desktop-titlebar-btn desktop-titlebar-btn-close"
        type="button"
        :aria-label="closeButtonTitle"
        :title="closeButtonTitle"
        @click="closeWindow"
      >
        <span class="desktop-titlebar-icon desktop-titlebar-icon-close" />
      </button>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import FluidStatusPill from '~/components/FluidStatusPill.vue'
import { useThemeStore } from '~/stores/theme'

const props = defineProps({
  showStatus: {
    type: Boolean,
    default: true,
  },
})

// Keep SSR/client initial DOM consistent; enable desktop titlebar after mount.
const isDesktop = ref(false)
const isChildWindow = ref(false)
const usesNativeWindowControls = ref(false)
const themeStore = useThemeStore()
const themeError = ref('')
const closeBehavior = ref('')
let removeSettingsListener = null

const showFluidStatus = computed(() => isDesktop.value && !isChildWindow.value && props.showStatus)

const closeButtonTitle = computed(() => {
  const mode = String(closeBehavior.value || '').toLowerCase()
  if (mode === 'tray') return '关闭（最小化到托盘）'
  if (mode === 'quit' || mode === 'exit') return '关闭（直接退出）'
  if (mode === 'ask') return '关闭（询问关闭方式）'
  return '关闭'
})

onMounted(async () => {
  const api = window?.wechatDesktop
  isDesktop.value = !!api
  isChildWindow.value = Boolean(
    api?.isSessionWindow || api?.isForwardWindow || api?.isMediaPreviewWindow,
  )
  usesNativeWindowControls.value = api?.windowControlsMode === 'overlay'
  if (usesNativeWindowControls.value) {
    watch(() => themeStore.theme, async (theme, _, onCleanup) => {
      let current = true
      onCleanup(() => { current = false })
      try {
        const applied = await api.setTitleBarTheme(theme)
        if (current) themeError.value = applied === true ? '' : '标题栏主题未应用'
      } catch (error) {
        if (!current) return
        themeError.value = '标题栏主题同步失败'
        console.error('[DesktopTitleBar] failed to apply theme:', error)
      }
    }, { immediate: true })
  }
  if (!api?.isMediaPreviewWindow && typeof api?.getWindowMaterialStatus === 'function') {
    void Promise.resolve(themeStore.refreshDesktopMaterialStatus?.()).catch(() => {})
  }
  if (typeof api?.getCloseBehavior === 'function') {
    try {
      closeBehavior.value = String((await api.getCloseBehavior()) || '').trim().toLowerCase()
    } catch (err) {
      console.warn('[DesktopTitleBar] failed to read close behavior:', err)
    }
  }
  const subscribeSettings = typeof api?.onSettingsChanged === 'function'
    ? api.onSettingsChanged
    : (typeof api?.onDesktopSettingsChanged === 'function' ? api.onDesktopSettingsChanged : null)
  if (subscribeSettings) {
    removeSettingsListener = subscribeSettings((payload) => {
      if (typeof payload?.closeBehavior === 'string') {
        closeBehavior.value = payload.closeBehavior.trim().toLowerCase()
      }
      if (typeof payload?.windowBaseSurface === 'string' && !api?.isMediaPreviewWindow) {
        void Promise.resolve(themeStore.refreshDesktopMaterialStatus?.()).catch(() => {})
      }
    })
  }
})

onBeforeUnmount(() => {
  if (typeof removeSettingsListener === 'function') {
    removeSettingsListener()
    removeSettingsListener = null
  }
})

const minimize = () => {
  window.wechatDesktop?.minimize?.()
}

const toggleMaximize = () => {
  window.wechatDesktop?.toggleMaximize?.()
}

const closeWindow = () => {
  window.wechatDesktop?.close?.()
}
</script>

<style scoped>
.desktop-titlebar {
  position: relative;
  z-index: 30;
  height: var(--desktop-titlebar-height, 36px);
  background: transparent;
  display: flex;
  align-items: center;
  flex-shrink: 0;
  padding-left: 12px;

  /* Allow dragging the window from the title bar area */
  -webkit-app-region: drag;
  user-select: none;
}

.desktop-titlebar-left {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
  height: 100%;
}

.desktop-titlebar-brand {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.desktop-titlebar-mark {
  width: 20px;
  height: 20px;
  border-radius: 6px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  font-weight: 700;
  line-height: 1;
  color: #ffffff;
  background: linear-gradient(135deg, #1cc07a, #0e8856);
  box-shadow: 0 2px 6px rgba(14, 136, 86, 0.28);
}

.desktop-titlebar-title {
  font-size: 12px;
  font-weight: 600;
  letter-spacing: -0.01em;
  color: var(--txt-1, var(--app-text-primary));
}

.desktop-titlebar-error {
  -webkit-app-region: no-drag;
  font-size: 12px;
  color: var(--danger-color, #dc2626);
  white-space: nowrap;
}

.desktop-titlebar-controls {
  display: flex;
  align-items: stretch;

  /* Ensure buttons remain clickable */
  -webkit-app-region: no-drag;
}

.desktop-titlebar-btn {
  width: var(--desktop-titlebar-btn-width, 46px);
  height: var(--desktop-titlebar-height, 36px);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  background: transparent;
  border: 0;
  padding: 0;
  margin: 0;
  cursor: default;
}

.desktop-titlebar-btn:hover {
  background: transparent;
}

.desktop-titlebar-btn:active {
  background: transparent;
}

.desktop-titlebar-btn-close:hover {
  background: transparent;
}

.desktop-titlebar-btn-close:active {
  background: transparent;
}

.desktop-titlebar-icon {
  display: inline-block;
  width: 12px;
  height: 12px;
  position: relative;
}

.desktop-titlebar-icon-minimize::before {
  content: "";
  position: absolute;
  left: 1px;
  right: 1px;
  /* Optical centering: the glyph was anchored to the bottom, so it looked low. */
  top: 5px;
  height: 1px;
  background: var(--desktop-titlebar-icon);
}

.desktop-titlebar-icon-maximize::before {
  content: "";
  position: absolute;
  left: 2px;
  top: 2px;
  right: 2px;
  bottom: 2px;
  border: 1px solid var(--desktop-titlebar-icon);
  box-sizing: border-box;
}

.desktop-titlebar-icon-close::before,
.desktop-titlebar-icon-close::after {
  content: "";
  position: absolute;
  left: 1px;
  right: 1px;
  top: 50%;
  height: 1px;
  background: var(--desktop-titlebar-icon);
  transform-origin: center;
}

.desktop-titlebar-icon-close::before {
  transform: translateY(-50%) rotate(45deg);
}

.desktop-titlebar-icon-close::after {
  transform: translateY(-50%) rotate(-45deg);
}

.desktop-titlebar-btn-close:hover .desktop-titlebar-icon-close::before,
.desktop-titlebar-btn-close:hover .desktop-titlebar-icon-close::after {
  background: #e81123;
}
</style>
