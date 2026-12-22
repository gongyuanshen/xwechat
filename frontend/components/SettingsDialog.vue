<template>
  <div
    v-if="open"
    class="settings-dialog glass-modal-backdrop theme-scope fixed inset-0 z-[20000] flex items-center justify-center px-2 py-2 sm:px-4 sm:py-8"
    @click.self="handleClose"
  >
    <!-- 所有栏目共用尺寸，避免滚动更新当前栏目时弹窗跳动。 -->
    <div class="settings-dialog-panel glass-modal-panel flex h-[88vh] min-h-[380px] w-full max-w-[1000px] overflow-hidden rounded-[22px]">
      <!-- Sidebar -->
      <aside class="hidden settings-sidebar w-[168px] shrink-0 flex-col border-r sm:flex">
        <div class="mt-4 mb-2 flex items-center px-4 gap-2">
          <div class="settings-sidebar-icon flex h-6 w-6 items-center justify-center rounded-[8px]">
            <svg class="h-[15px] w-[15px]" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
              <path d="M10.325 4.317c.426-1.756 2.924-1.756 3.35 0a1.724 1.724 0 002.573 1.066c1.543-.94 3.31.826 2.37 2.37a1.724 1.724 0 001.065 2.572c1.756.426 1.756 2.924 0 3.35a1.724 1.724 0 00-1.066 2.573c.94 1.543-.826 3.31-2.37 2.37a1.724 1.724 0 00-2.572 1.065c-.426 1.756-2.924 1.756-3.35 0a1.724 1.724 0 00-2.573-1.066c-1.543.94-3.31-.826-2.37-2.37a1.724 1.724 0 00-1.065-2.572c-1.756-.426-1.756-2.924 0-3.35a1.724 1.724 0 001.066-2.573c-.94-1.543.826-3.31 2.37-2.37.996.608 2.296.07 2.572-1.065z" />
              <path d="M15 12a3 3 0 11-6 0 3 3 0 016 0z" />
            </svg>
          </div>
          <span class="settings-sidebar-title text-[14px] font-bold">设置</span>
        </div>

        <div class="flex-1 space-y-1 px-3 py-2 overflow-y-auto scrollbar-custom">
          <button
            v-for="item in settingNavItems"
            :key="item.key"
            type="button"
            class="settings-nav-item group relative flex w-full flex-col items-start rounded-[12px] px-3 py-2 text-left transition select-none"
            :class="activeSection === item.key ? 'settings-nav-item--active key-glass key-glass-accent' : ''"
            @click="focusSection(item.key)"
          >
            <span v-if="activeSection === item.key" class="settings-nav-active-bar" aria-hidden="true" />
            <div class="text-[12px]" :class="activeSection === item.key ? 'pl-1 font-semibold' : 'font-medium'">
              {{ item.label }}
            </div>
          </button>
        </div>
      </aside>

      <!-- Main Content -->
      <main class="relative flex min-w-0 flex-1 flex-col bg-transparent">
        <button
          type="button"
          class="settings-close-btn key-glass key-glass-btn absolute right-3 top-3 z-10 flex h-7 w-7 items-center justify-center rounded-full transition"
          title="关闭设置"
          @click="handleClose"
        >
          <svg class="h-[14px] w-[14px]" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true">
            <path d="M6 6l12 12M18 6L6 18" />
          </svg>
        </button>

        <header class="settings-main-header flex h-12 shrink-0 items-center px-4 sm:px-6">
          <div class="flex items-center gap-1.5">
            <svg class="h-[15px] w-[15px] opacity-75" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
              <path d="M10.325 4.317c.426-1.756 2.924-1.756 3.35 0a1.724 1.724 0 002.573 1.066c1.543-.94 3.31.826 2.37 2.37a1.724 1.724 0 001.065 2.572c1.756.426 1.756 2.924 0 3.35a1.724 1.724 0 00-1.066 2.573c.94 1.543-.826 3.31-2.37 2.37a1.724 1.724 0 00-2.572 1.065c-.426 1.756-2.924 1.756-3.35 0a1.724 1.724 0 00-2.573-1.066c-1.543.94-3.31-.826-2.37-2.37a1.724 1.724 0 00-1.065-2.572c-1.756-.426-1.756-2.924 0-3.35a1.724 1.724 0 001.066-2.573c-.94-1.543.826-3.31 2.37-2.37.996.608 2.296.07 2.572-1.065z" />
              <path d="M15 12a3 3 0 11-6 0 3 3 0 016 0z" />
            </svg>
            <h2 class="text-[13px] font-bold">{{ settingNavItems.find(i => i.key === activeSection)?.label || '设置' }}</h2>
          </div>
        </header>

        <div ref="contentScrollRef" class="settings-scroll-body scrollbar-custom flex-1 overflow-y-auto px-4 pb-8 pt-1 space-y-8 sm:px-6" @scroll.passive="onContentScroll">
          
          <div v-if="!isDesktopEnv" class="rounded-[12px] border border-amber-200/80 bg-amber-50/80 px-3 py-1.5 text-[11px] leading-relaxed text-amber-900">
            当前为浏览器环境：开机自启动/关闭窗口/防休眠守护/更新 不可用；默认打开页可正常设置；“后端端口”会尝试同步重启本机后端到新端口。
          </div>

          <section ref="appearanceSectionRef" data-testid="settings-appearance-section">
            <div class="settings-section-title mb-2.5 text-[12px] font-bold tracking-widest">外观与材质</div>

            <ErrorNotice
              v-if="appearanceErrorMessage"
              :message="appearanceErrorMessage"
              compact
              manual
              data-testid="appearance-error-notice"
              class="mb-2.5 text-[11px] text-red-600"
            />

            <div
              v-if="isReducedTransparency"
              role="status"
              data-testid="reduced-transparency-notice"
              class="settings-info-banner mb-2.5 flex flex-col gap-2 rounded-[12px] border px-3 py-2 text-[11px] leading-relaxed sm:flex-row sm:items-center sm:justify-between"
            >
              <span class="min-w-0 flex-1">{{ reducedTransparencyNoticeText }}</span>
              <button
                type="button"
                data-testid="reduced-transparency-quick-toggle"
                class="settings-btn-secondary voice-setting-focus shrink-0 self-start rounded-full border px-2.5 py-1 text-[11px] font-medium transition sm:self-center"
                @click="onToggleFollowSystemReducedTransparency(!followSystemReducedTransparency)"
              >
                {{ isReducedTransparencyLocked ? '改为应用内独立控制' : '开启跟随系统' }}
              </button>
            </div>

            <div class="bento-card rounded-[18px] p-4 space-y-4 text-xs">
              <!-- ① 窗口与面板底层 -->
              <div class="space-y-2" data-testid="appearance-base-surface-setting">
                <div class="flex flex-col gap-2.5 sm:flex-row sm:items-center sm:justify-between">
                  <div class="min-w-0 flex-1">
                    <div class="settings-item-title text-[13px] font-semibold">① 窗口与面板底层</div>
                    <div class="settings-item-desc mt-0.5 text-[11px] leading-relaxed">
                      默认磨砂通透底板（支持时结合 Win11 原生 Mica，否则使用内置柔光磨砂底板）；低配或偏好不透明时切纯色
                    </div>
                  </div>
                  <div
                    class="frosted-track inline-flex shrink-0 items-center rounded-full p-1"
                    role="radiogroup"
                    aria-label="窗口与面板底层"
                  >
                    <button
                      v-for="option in baseSurfaceChoices"
                      :key="option.value"
                      type="button"
                      role="radio"
                      :data-testid="`base-surface-${option.value}`"
                      :disabled="isReducedTransparencyLocked"
                      :aria-disabled="isReducedTransparencyLocked ? 'true' : undefined"
                      :aria-checked="selectedBaseSurface === option.value"
                      class="voice-setting-focus rounded-full px-3 py-1 text-[12px] transition disabled:cursor-not-allowed disabled:opacity-50"
                      :class="selectedBaseSurface === option.value
                        ? 'key-glass key-glass-accent settings-seg-btn--active font-semibold'
                        : 'settings-seg-btn'"
                      @click="onSelectBaseSurface(option.value)"
                    >
                      <span>{{ option.label }}</span>
                    </button>
                  </div>
                </div>
                <div
                  data-testid="desktop-material-status"
                  class="settings-material-status rounded-[10px] border px-2.5 py-1.5 text-[11px] leading-relaxed"
                >
                  {{ desktopMaterialStatusText }}
                </div>
                <div
                  data-testid="follow-reduced-transparency-setting"
                  class="flex items-center justify-between gap-3 pt-1"
                >
                  <div class="min-w-0 flex-1">
                    <div class="settings-item-title text-[12px] font-medium">跟随系统“降低透明度”</div>
                    <div class="settings-item-desc mt-0.5 text-[11px] leading-relaxed">
                      默认关闭，始终按本页底板与液态玻璃滑块独立生效；开启后将随 Windows“透明效果”开关临时降级为纯色底板与 0% 磨砂
                    </div>
                  </div>
                  <button
                    type="button"
                    role="switch"
                    data-testid="follow-reduced-transparency-switch"
                    :aria-checked="followSystemReducedTransparency"
                    aria-label="跟随系统“降低透明度”"
                    class="settings-switch shrink-0"
                    :class="switchTrackClass(followSystemReducedTransparency)"
                    @click="onToggleFollowSystemReducedTransparency(!followSystemReducedTransparency)"
                  >
                    <span class="settings-switch-thumb" :class="followSystemReducedTransparency ? 'translate-x-[20px]' : 'translate-x-0'" />
                  </button>
                </div>
              </div>

              <!-- ② 交互键与悬浮控件质感 -->
              <div class="settings-divider border-t pt-3.5 space-y-2.5" data-testid="appearance-key-liquidity-setting">
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <div class="min-w-0 flex-1">
                    <div class="settings-item-title text-[13px] font-semibold">② 交互键与悬浮控件质感</div>
                    <div
                      data-testid="key-liquidity-description"
                      class="settings-item-desc mt-0.5 text-[11px] leading-relaxed"
                    >
                      {{ keyLiquidityDescriptionText }}
                    </div>
                  </div>
                  <span
                    data-testid="key-liquidity-badge"
                    class="settings-accent-badge shrink-0 rounded-full px-2.5 py-0.5 text-[11px] font-semibold tabular-nums"
                  >
                    {{ keyLiquidityBadgeText }}
                  </span>
                </div>

                <div class="flex items-center gap-3 pt-1">
                  <span class="settings-item-secondary shrink-0 text-[11px] font-medium">底层磨砂</span>
                  <input
                    ref="keyLiquiditySliderRef"
                    type="range"
                    min="0"
                    max="100"
                    step="1"
                    :value="sliderKeyLiquidity"
                    :disabled="isReducedTransparencyLocked"
                    :aria-disabled="isReducedTransparencyLocked ? 'true' : undefined"
                    class="glass-slider flex-1"
                    aria-label="交互键与悬浮控件质感"
                    data-testid="key-liquidity-slider"
                    @input="onKeyLiquidityInput"
                    @change="onKeyLiquidityChange"
                  />
                  <span class="settings-item-secondary shrink-0 text-[11px] font-medium">透屏液态玻璃</span>
                </div>

                <div
                  v-if="isReducedTransparencyLocked"
                  data-testid="key-liquidity-locked-hint"
                  class="settings-item-desc text-[11px] leading-relaxed"
                >
                  当前因开启「跟随系统“降低透明度”」锁定为 0% 磨砂，关闭上方开关后即可自由调节（将恢复至已保存的 {{ displayedKeyLiquidity }}%）。
                </div>

                <div
                  data-testid="key-liquidity-preview-strip"
                  class="settings-keycap-preview-strip relative flex flex-wrap items-center justify-between gap-2 overflow-hidden rounded-[14px] border p-2.5"
                  :class="isDarkTheme ? 'settings-keycap-preview-strip--dark' : ''"
                >
                  <span class="settings-keycap-preview-label pl-1 text-xs font-medium">实时键帽透底预览</span>
                  <div class="flex flex-wrap items-center gap-1.5">
                    <button
                      type="button"
                      class="key-glass key-glass-btn rounded-full px-3 py-1 text-xs font-semibold"
                      style="color: var(--txt-1);"
                    >
                      <span>悬浮按钮</span>
                    </button>
                    <button
                      type="button"
                      class="key-glass key-glass-accent key-glass-btn rounded-full px-3 py-1 text-xs font-semibold"
                      style="color: var(--accent);"
                    >
                      <span>选中态</span>
                    </button>
                    <button
                      type="button"
                      class="key-send rounded-full px-3 py-1 text-xs font-semibold text-white"
                    >
                      <span>发送</span>
                    </button>
                  </div>
                </div>

                <div class="flex flex-wrap items-center justify-between gap-2 pt-0.5">
                  <button
                    v-for="preset in KEY_LIQUIDITY_PRESETS"
                    :key="preset.id"
                    type="button"
                    :data-testid="`key-liquidity-preset-${preset.id}`"
                    :data-preset-value="preset.value"
                    :disabled="isReducedTransparencyLocked"
                    :aria-pressed="!isReducedTransparencyLocked && displayedKeyLiquidity === preset.value"
                    class="voice-setting-focus rounded-full px-2.5 py-1 text-[11px] transition disabled:cursor-not-allowed disabled:opacity-50"
                    :class="!isReducedTransparencyLocked && displayedKeyLiquidity === preset.value
                      ? 'key-glass key-glass-accent settings-seg-btn--active font-semibold'
                      : 'bento-card settings-preset-btn hover:brightness-105'"
                    @click="onSelectKeyLiquidity(preset.value)"
                  >
                    <span>{{ preset.label }} ({{ preset.value }}%)</span>
                  </button>
                </div>
              </div>

              <!-- ③ 色彩外观与引用消息排版 -->
              <div class="settings-divider border-t pt-3.5 space-y-4">
                <div class="flex flex-col gap-2.5 sm:flex-row sm:items-center sm:justify-between" data-testid="appearance-theme-setting">
                  <div class="min-w-0 flex-1">
                    <div class="settings-item-title text-[13px] font-semibold">③ 色彩外观与引用消息排版</div>
                    <div class="settings-item-desc mt-0.5 text-[11px] leading-relaxed">
                      清霜冰川浅色 / 暮夜黑曜深色（气泡自动匹配玉瓷/黑曜磨砂）
                    </div>
                  </div>
                  <div
                    class="frosted-track inline-flex shrink-0 items-center rounded-full p-1"
                    role="radiogroup"
                    aria-label="色彩外观"
                  >
                    <button
                      type="button"
                      role="radio"
                      data-testid="appearance-theme-light"
                      :aria-checked="!isDarkTheme"
                      class="voice-setting-focus rounded-full px-3 py-1 text-[12px] transition"
                      :class="!isDarkTheme
                        ? 'key-glass key-glass-accent settings-seg-btn--active font-semibold'
                        : 'settings-seg-btn'"
                      @click="onSelectTheme('light')"
                    >
                      <span>清霜冰川浅色</span>
                    </button>
                    <button
                      type="button"
                      role="radio"
                      data-testid="appearance-theme-dark"
                      :aria-checked="isDarkTheme"
                      class="voice-setting-focus rounded-full px-3 py-1 text-[12px] transition"
                      :class="isDarkTheme
                        ? 'key-glass key-glass-accent settings-seg-btn--active font-semibold'
                        : 'settings-seg-btn'"
                      @click="onSelectTheme('dark')"
                    >
                      <span>暮夜黑曜深色</span>
                    </button>
                  </div>
                </div>

                <!-- 引用消息样式（从聊天与隐私迁入外观与材质） -->
                <div class="settings-divider border-t pt-3.5" data-testid="quote-layout-setting">
                  <div class="flex flex-col gap-2.5 sm:flex-row sm:items-center sm:justify-between">
                    <div class="min-w-0 flex-1">
                      <div class="settings-item-title text-[13px] font-medium">引用消息样式</div>
                      <div class="settings-item-desc mt-0.5 text-[11px] leading-relaxed">控制聊天记录中引用回复与原消息摘要的上下排布顺序，切换后立即生效</div>
                    </div>
                    <div class="frosted-track inline-flex w-full shrink-0 items-center rounded-full p-1 sm:w-auto" role="radiogroup" aria-label="引用消息样式">
                      <button
                        type="button"
                        role="radio"
                        data-testid="quote-layout-quote-top"
                        :aria-checked="quoteLayout === QUOTE_LAYOUT_QUOTE_TOP"
                        class="voice-setting-focus flex-1 rounded-full px-3 py-1 text-[12px] transition sm:flex-none"
                        :class="quoteLayout === QUOTE_LAYOUT_QUOTE_TOP
                          ? 'key-glass key-glass-accent settings-seg-btn--active font-semibold'
                          : 'settings-seg-btn'"
                        @click="onSelectQuoteLayout(QUOTE_LAYOUT_QUOTE_TOP)"
                      >
                        <span>引用在上</span>
                      </button>
                      <button
                        type="button"
                        role="radio"
                        data-testid="quote-layout-body-top"
                        :aria-checked="quoteLayout === QUOTE_LAYOUT_BODY_TOP"
                        class="voice-setting-focus flex-1 rounded-full px-3 py-1 text-[12px] transition sm:flex-none"
                        :class="quoteLayout === QUOTE_LAYOUT_BODY_TOP
                          ? 'key-glass key-glass-accent settings-seg-btn--active font-semibold'
                          : 'settings-seg-btn'"
                        @click="onSelectQuoteLayout(QUOTE_LAYOUT_BODY_TOP)"
                      >
                        <span>正文在上</span>
                      </button>
                    </div>
                  </div>

                  <div v-if="quoteLayoutActionError || quoteLayoutError" class="mt-2 flex flex-wrap items-center gap-2">
                    <ErrorNotice :message="quoteLayoutActionError || quoteLayoutError" compact manual class="text-[11px] text-red-600" />
                    <button
                      v-if="quoteLayoutCorrupt"
                      type="button"
                      data-testid="quote-layout-reset"
                      class="settings-btn-secondary rounded-full border px-2.5 py-0.5 text-[11px]"
                      @click="onResetCorruptQuoteLayout"
                    >
                      重置配置
                    </button>
                  </div>

                  <div
                    class="settings-quote-preview-box mt-3 rounded-[14px] border p-3"
                    data-testid="quote-layout-preview"
                    :data-layout="quoteLayout"
                  >
                    <div class="settings-item-desc mb-2 flex items-center justify-between text-[11px]">
                      <span>实时效果预览</span>
                      <span>{{ quoteLayout === QUOTE_LAYOUT_QUOTE_TOP ? '引用在上，正文在下' : '正文在上，引用在下' }}</span>
                    </div>
                    <div class="flex flex-col items-end gap-1.5">
                      <div
                        v-if="quoteLayout === QUOTE_LAYOUT_BODY_TOP"
                        data-testid="quote-preview-body"
                        class="settings-quote-preview-bubble px-3 py-1.5 text-[12px]"
                      >
                        收到，我准时参加！
                      </div>
                      <div
                        data-testid="quote-preview-quoted"
                        class="quote-well max-w-[280px] px-2.5 py-1.5 text-[11px]"
                      >
                        张三：明天下午 3 点产品评审别忘了
                      </div>
                      <div
                        v-if="quoteLayout === QUOTE_LAYOUT_QUOTE_TOP"
                        data-testid="quote-preview-body"
                        class="settings-quote-preview-bubble px-3 py-1.5 text-[12px]"
                      >
                        收到，我准时参加！
                      </div>
                    </div>
                  </div>
                </div>
              </div>
            </div>
          </section>

          <section ref="desktopSectionRef">
            <div class="settings-section-title mb-2.5 text-[12px] font-bold tracking-widest">桌面与运行</div>
            <div class="settings-card bento-card overflow-hidden rounded-[16px] divide-y">
              <div class="px-3.5 py-3">
                <div class="flex items-center justify-between gap-3">
                  <div class="min-w-0 flex-1">
                    <div class="text-[13px] font-medium text-[#222]">开机自启动</div>
                    <div class="mt-0.5 text-[11px] text-[#909090]">系统登录后自动启动桌面端应用</div>
                  </div>
                  <button
                    type="button"
                    role="switch"
                    :aria-checked="desktopAutoLaunch"
                    class="settings-switch shrink-0"
                    :class="switchTrackClass(desktopAutoLaunch, !isDesktopEnv || desktopAutoLaunchLoading)"
                    :disabled="!isDesktopEnv || desktopAutoLaunchLoading"
                    @click="toggleDesktopAutoLaunch"
                  >
                    <span class="settings-switch-thumb" :class="desktopAutoLaunch ? 'translate-x-[20px]' : 'translate-x-0'" />
                  </button>
                </div>
                <ErrorNotice v-if="desktopAutoLaunchError" :message="desktopAutoLaunchError" compact manual class="mt-1.5 text-[11px] text-red-600" />
              </div>

              <div class="px-3.5 py-3" data-testid="desktop-silent-start-setting">
                <div class="flex items-center justify-between gap-3">
                  <div class="min-w-0 flex-1">
                    <div class="text-[13px] font-medium text-[#222]">启动时静默最小化到托盘</div>
                    <div class="mt-0.5 text-[11px] text-[#909090]">启动后不弹出主窗口，直接驻留系统托盘运行</div>
                  </div>
                  <button
                    type="button"
                    role="switch"
                    data-testid="desktop-silent-start-switch"
                    :aria-checked="desktopSilentStart"
                    class="settings-switch shrink-0"
                    :class="switchTrackClass(desktopSilentStart, !isDesktopEnv || desktopSilentStartLoading)"
                    :disabled="!isDesktopEnv || desktopSilentStartLoading"
                    @click="toggleDesktopSilentStart"
                  >
                    <span class="settings-switch-thumb" :class="desktopSilentStart ? 'translate-x-[20px]' : 'translate-x-0'" />
                  </button>
                </div>
                <ErrorNotice v-if="desktopSilentStartError" :message="desktopSilentStartError" compact manual class="mt-1.5 text-[11px] text-red-600" />
              </div>

              <div class="px-3.5 py-3" data-testid="desktop-power-save-setting">
                <div class="flex items-center justify-between gap-3">
                  <div class="min-w-0 flex-1">
                    <div class="text-[13px] font-medium text-[#222]">任务运行期间阻止系统休眠</div>
                    <div class="mt-0.5 text-[11px] leading-relaxed text-[#909090]">
                      默认关闭。仅在未锁屏且存在运行中的自动回复、未到期定时发送或后台导出队列时防止应用挂起；锁屏、关闭开关或队列清空后立即释放。若系统仍休眠，仍严格遵守错过排期规则，不会自动补发。
                    </div>
                  </div>
                  <button
                    type="button"
                    role="switch"
                    data-testid="desktop-power-save-switch"
                    :aria-checked="desktopPreventSleep"
                    class="settings-switch shrink-0"
                    :class="switchTrackClass(desktopPreventSleep, !isDesktopEnv || desktopPowerSaveLoading)"
                    :disabled="!isDesktopEnv || desktopPowerSaveLoading"
                    @click="toggleDesktopPreventSleep"
                  >
                    <span class="settings-switch-thumb" :class="desktopPreventSleep ? 'translate-x-[20px]' : 'translate-x-0'" />
                  </button>
                </div>
                <div
                  data-testid="desktop-power-save-status"
                  class="mt-2 rounded-[6px] border px-2.5 py-2 text-[11px] leading-relaxed"
                  :class="desktopPowerSaveStatusBoxClass"
                >
                  <template v-if="!isDesktopEnv">
                    <div class="text-amber-800">仅桌面端可用：浏览器环境无法控制系统防休眠租约。</div>
                  </template>
                  <template v-else>
                    <div class="flex flex-wrap items-center justify-between gap-2">
                      <div class="flex flex-wrap items-center gap-1.5">
                        <span
                          data-testid="desktop-power-save-badge"
                          class="inline-flex items-center rounded-full px-2 py-0.5 text-[10px] font-medium"
                          :class="desktopPowerSaveBadgeClass"
                        >
                          {{ desktopPowerSaveBadgeLabel }}
                        </span>
                        <span class="tabular-nums text-[#666]" data-testid="desktop-power-save-lease-count">
                          当前防休眠租约：{{ desktopPowerSaveStatus.blockerCount }}
                        </span>
                      </div>
                      <button
                        type="button"
                        data-testid="desktop-power-save-refresh"
                        class="rounded-[5px] border border-[#e2e2e2] bg-white px-2 py-0.5 text-[11px] text-[#444] transition hover:bg-[#f7f7f7] disabled:cursor-not-allowed disabled:opacity-50"
                        :disabled="desktopPowerSaveLoading"
                        @click="refreshDesktopPowerSaveStatus"
                      >
                        {{ desktopPowerSaveLoading ? '检测中...' : '刷新状态' }}
                      </button>
                    </div>
                    <div class="mt-1 text-[#444]" data-testid="desktop-power-save-summary">
                      {{ desktopPowerSaveStatus.summary }}
                    </div>
                    <div
                      v-if="desktopPowerSaveStatus.reasons.length > 0"
                      data-testid="desktop-power-save-reasons"
                      class="mt-1.5 flex flex-wrap gap-1.5"
                    >
                      <span
                        v-for="reason in desktopPowerSaveStatus.reasons"
                        :key="reason"
                        class="settings-accent-badge rounded-full px-2 py-0.5 text-[10px] font-medium"
                      >
                        {{ reason }}
                      </span>
                    </div>
                  </template>
                </div>
                <ErrorNotice
                  v-if="desktopPowerSaveError || desktopPowerSaveStatus.lastError"
                  :message="desktopPowerSaveError || desktopPowerSaveStatus.lastError"
                  compact
                  manual
                  class="mt-1.5 text-[11px] text-red-600"
                  data-testid="desktop-power-save-error"
                />
              </div>

              <div class="px-3.5 py-3" data-testid="desktop-close-behavior-setting">
                <div class="flex items-center justify-between gap-3">
                  <div class="min-w-0 flex-1">
                    <div class="text-[13px] font-medium text-[#222]">关闭窗口行为</div>
                    <div class="mt-0.5 text-[11px] text-[#909090]">点击主窗口关闭按钮时：可选择每次询问、最小化到托盘或直接退出</div>
                  </div>
                  <select
                    data-testid="desktop-close-behavior-select"
                    class="settings-input shrink-0 rounded-[8px] border px-2.5 py-1 text-[12px] outline-none transition"
                    :disabled="!isDesktopEnv || desktopCloseBehaviorLoading"
                    :value="desktopCloseBehavior"
                    @change="onDesktopCloseBehaviorChange"
                  >
                    <option value="ask">每次询问</option>
                    <option value="tray">最小化到托盘</option>
                    <option value="quit">直接退出</option>
                  </select>
                </div>
                <ErrorNotice v-if="desktopCloseBehaviorError" :message="desktopCloseBehaviorError" compact manual class="mt-1.5 text-[11px] text-red-600" />
              </div>

              <div class="px-3.5 py-3" data-testid="desktop-global-hotkey-setting">
                <div class="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
                  <div class="min-w-0 flex-1">
                    <div class="text-[13px] font-medium text-[#222]">全局呼出 / 隐藏快捷键</div>
                    <div class="mt-0.5 text-[11px] text-[#909090]">任意窗口下快速显示或隐藏主窗口（默认不启用，避免占用系统热键；快捷键冲突时会显式报错）</div>
                  </div>
                  <div class="flex shrink-0 items-center gap-1.5">
                    <button
                      type="button"
                      data-testid="desktop-hotkey-record-btn"
                      class="min-w-[138px] rounded-[8px] border px-2.5 py-1 text-center text-[12px] font-mono transition disabled:cursor-not-allowed disabled:opacity-50"
                      :class="desktopHotkeyRecording
                        ? 'settings-accent-recording'
                        : 'settings-btn-secondary'"
                      :disabled="!isDesktopEnv || desktopGlobalHotkeyLoading"
                      @click="toggleDesktopHotkeyRecording"
                      @keydown="onDesktopHotkeyKeydown"
                    >
                      {{ desktopHotkeyRecording ? '请按下组合键...' : formatAcceleratorLabel(desktopGlobalHotkey) }}
                    </button>
                    <button
                      v-if="desktopGlobalHotkey"
                      type="button"
                      data-testid="desktop-hotkey-clear-btn"
                      class="settings-btn-secondary rounded-[8px] border px-2 py-1 text-[12px] transition disabled:cursor-not-allowed disabled:opacity-50"
                      :disabled="!isDesktopEnv || desktopGlobalHotkeyLoading"
                      @click="clearDesktopGlobalHotkey"
                    >
                      清除
                    </button>
                  </div>
                </div>
                <div v-if="desktopHotkeyRecording" class="settings-accent-text mt-1 text-[11px]">
                  请同时按下修饰键（Ctrl / Alt / Shift）与普通按键，按 Esc 取消录制。
                </div>
                <ErrorNotice
                  v-if="desktopGlobalHotkeyError"
                  :message="desktopGlobalHotkeyError"
                  compact
                  manual
                  class="mt-1.5 text-[11px] text-red-600"
                  data-testid="desktop-hotkey-error"
                />
              </div>

              <div class="px-3.5 py-3">
                <div class="flex items-center justify-between gap-3">
                  <div class="min-w-0 flex-1">
                    <div class="text-[13px] font-medium text-[#222]">有数据时默认进入聊天页</div>
                    <div class="mt-0.5 text-[11px] text-[#909090]">有已解密账号时，打开应用跳转到 /chat</div>
                  </div>
                  <button
                    type="button"
                    role="switch"
                    :aria-checked="desktopDefaultToChatWhenData"
                    class="settings-switch shrink-0"
                    :class="switchTrackClass(desktopDefaultToChatWhenData)"
                    @click="toggleDesktopDefaultToChat"
                  >
                    <span class="settings-switch-thumb" :class="desktopDefaultToChatWhenData ? 'translate-x-[20px]' : 'translate-x-0'" />
                  </button>
                </div>
              </div>

              <div class="flex flex-wrap items-center gap-3 px-3.5 py-3 text-[13px]">
                <button type="button" class="key-glass key-glass-btn rounded-full px-3.5 py-1.5 text-[12px] font-medium" style="color: var(--txt-1);" @click="openGuide">
                  <span>打开引导页</span>
                </button>
              </div>
            </div>
          </section>

          <section ref="advancedSectionRef">
            <div class="settings-section-title mb-2.5 text-[12px] font-bold tracking-widest">高级设置</div>
            <div class="settings-card bento-card overflow-hidden rounded-[16px] divide-y">
              <div class="px-3.5 py-3">
                <div class="flex flex-col gap-1.5 sm:flex-row sm:items-center sm:justify-between">
                  <div class="min-w-0 flex-1">
                    <div class="text-[13px] font-medium text-[#222]">后端端口</div>
                    <div class="mt-0.5 text-[11px] text-[#909090]">桌面端：重启内置后端并刷新；网页端：尝试切换端口</div>
                  </div>
                  <div class="flex shrink-0 items-center gap-1.5">
                    <input
                      v-model="desktopBackendPortInput"
                      type="number"
                      min="1"
                      max="65535"
                      class="settings-input w-16 rounded-[8px] border px-2 py-1 text-center text-[12px] tabular-nums outline-none transition"
                      :disabled="desktopBackendPortLoading || desktopBackendPortApplying"
                      @keyup.enter="onDesktopBackendPortApply"
                    />
                    <button
                      type="button"
                      class="rounded-[6px] border border-[#e2e2e2] bg-white px-2 py-1 text-[12px] text-[#222] transition hover:bg-[#f9f9f9] disabled:cursor-not-allowed disabled:opacity-50"
                      :disabled="desktopBackendPortLoading || desktopBackendPortApplying"
                      @click="onDesktopBackendPortApply"
                    >
                      {{ desktopBackendPortApplying ? '...' : '应用' }}
                    </button>
                    <button
                      type="button"
                      class="rounded-[6px] border border-[#e2e2e2] bg-white px-2 py-1 text-[12px] text-[#222] transition hover:bg-[#f9f9f9] disabled:cursor-not-allowed disabled:opacity-50"
                      :disabled="desktopBackendPortLoading || desktopBackendPortApplying"
                      @click="onDesktopBackendPortReset"
                    >
                      恢复默认
                    </button>
                  </div>
                </div>
                <ErrorNotice v-if="desktopBackendPortError" :message="desktopBackendPortError" compact manual class="mt-1.5 text-[11px] text-red-600" />
              </div>

              <div class="px-3.5 py-3">
                <div class="flex flex-col gap-2.5">
                  <div class="flex flex-col gap-1.5 sm:flex-row sm:items-center sm:justify-between">
                    <div class="min-w-0 flex-1">
                      <div class="text-[13px] font-medium text-[#222]">output 目录</div>
                      <div class="mt-0.5 text-[11px] text-[#909090] break-words">
                        当前：{{ desktopOutputDirText }}
                        <span class="ml-1 text-[#666]">{{ desktopOutputDirIsDefault ? '（默认位置）' : '（自定义位置）' }}</span>
                      </div>
                      <div class="mt-0.5 text-[11px] text-[#909090] break-words">默认：{{ desktopOutputDirDefaultText }}</div>
                      <div v-if="desktopOutputDirPendingText" class="mt-0.5 text-[11px] text-amber-700 break-words">
                        待应用：{{ desktopOutputDirPendingText }}
                      </div>
                      <div v-if="desktopOutputDirUnavailableReason" class="mt-1 text-[11px] text-amber-700 break-words">
                        {{ desktopOutputDirUnavailableReason }}
                      </div>
                    </div>
                    <button
                      type="button"
                      class="shrink-0 rounded-[6px] border border-[#e2e2e2] bg-white px-2 py-1 text-[12px] text-[#222] transition hover:bg-[#f9f9f9] disabled:cursor-not-allowed disabled:opacity-50"
                      :disabled="!isDesktopEnv || desktopOutputDirLoading || desktopOutputDirApplying"
                      @click="onDesktopOpenOutputDir"
                    >
                      打开当前 output
                    </button>
                  </div>
                  <div class="flex flex-col gap-1.5 sm:flex-row sm:items-center">
                    <input
                      v-model="desktopOutputDirInput"
                      type="text"
                      spellcheck="false"
                      class="settings-input min-w-0 flex-1 rounded-[8px] border px-2.5 py-1.5 text-[12px] outline-none transition"
                      :disabled="desktopOutputDirControlsDisabled"
                      :placeholder="desktopOutputDirCanChange ? '选择新的 output 目录' : '当前环境不支持修改 output 目录'"
                      @keyup.enter="onDesktopOutputDirApply"
                    />
                    <div class="flex shrink-0 items-center gap-1.5">
                      <button
                        type="button"
                        class="settings-btn-secondary rounded-[8px] border px-2 py-1 text-[12px] transition disabled:cursor-not-allowed disabled:opacity-50"
                        :disabled="desktopOutputDirControlsDisabled"
                        @click="onDesktopChooseOutputDir"
                      >
                        选择文件夹
                      </button>
                      <button
                        type="button"
                        class="settings-btn-secondary rounded-[8px] border px-2 py-1 text-[12px] transition disabled:cursor-not-allowed disabled:opacity-50"
                        :disabled="desktopOutputDirControlsDisabled"
                        @click="onDesktopOutputDirApply"
                      >
                        {{ desktopOutputDirApplying ? '迁移中...' : '应用' }}
                      </button>
                      <button
                        type="button"
                        class="settings-btn-secondary rounded-[8px] border px-2 py-1 text-[12px] transition disabled:cursor-not-allowed disabled:opacity-50"
                        :disabled="desktopOutputDirControlsDisabled"
                        @click="onDesktopOutputDirReset"
                      >
                        恢复默认
                      </button>
                    </div>
                  </div>
                  <div v-if="desktopOutputDirCanChange" class="text-[11px] text-[#909090]">
                    修改后会迁移整个 output 目录；如果目标目录已有内容，会先阻止并提示。
                  </div>
                  <div v-if="desktopOutputDirProgress" class="settings-accent-box rounded-[10px] border px-2.5 py-2">
                    <div class="settings-accent-text flex items-center justify-between gap-3 text-[11px]">
                      <div class="min-w-0 truncate">{{ desktopOutputDirProgressText }}</div>
                      <div class="shrink-0 tabular-nums">{{ desktopOutputDirProgressPercentText }}</div>
                    </div>
                    <div class="frosted-track mt-1.5 h-2 overflow-hidden rounded-full">
                      <div
                        class="h-full rounded-full bg-[var(--accent)] transition-[width] duration-200 ease-out"
                        :class="desktopOutputDirProgressIndeterminate ? 'animate-pulse' : ''"
                        :style="{ width: desktopOutputDirProgressBarWidth }"
                      />
                    </div>
                    <div v-if="desktopOutputDirProgressDetail" class="settings-item-desc mt-1 text-[10px] break-all">
                      {{ desktopOutputDirProgressDetail }}
                    </div>
                  </div>
                  <div v-if="desktopOutputDirMessage" class="settings-accent-box settings-accent-text rounded-[10px] border px-2.5 py-1.5 text-[11px] whitespace-pre-wrap">
                    {{ desktopOutputDirMessage }}
                  </div>
                </div>
                <ErrorNotice v-if="desktopOutputDirError" :message="desktopOutputDirError" compact manual class="mt-1.5 text-[11px] text-red-600" />
              </div>

              <div class="px-3.5 py-3">
                <div class="flex flex-col gap-1.5 sm:flex-row sm:items-center sm:justify-between">
                  <div class="min-w-0 flex-1">
                    <div class="text-[13px] font-medium text-[#222]">日志文件</div>
                    <div class="mt-0.5 text-[11px] text-[#909090] break-words" :class="{ 'privacy-blur': privacyMode }">{{ desktopLogFileText }}</div>
                  </div>
                  <button
                    type="button"
                    class="shrink-0 rounded-[6px] border border-[#e2e2e2] bg-white px-2 py-1 text-[12px] text-[#222] transition hover:bg-[#f9f9f9] disabled:cursor-not-allowed disabled:opacity-50"
                    :disabled="desktopLogFileLoading || desktopLogFileOpening"
                    @click="onOpenBackendLogFile"
                  >
                    {{ desktopLogFileOpening ? '打开中...' : '打开日志' }}
                  </button>
                </div>
                <ErrorNotice v-if="desktopLogFileError" :message="desktopLogFileError" :mask-message="privacyMode" compact manual class="mt-1.5 text-[11px] text-red-600" />
              </div>

              <LocalAccelerationSummaryRow v-if="open" :active="open" />
            </div>
          </section>

          <section ref="notificationsSectionRef">
            <NotificationSettings v-if="open && isSectionActive('notifications')" :is-desktop-env="isDesktopEnv" />
            <div v-else-if="open" class="settings-deferred-placeholder bento-card min-h-[140px] rounded-[16px] px-4 py-6 text-[12px]">
              滚动到此处或点击左侧“新消息通知”以加载配置…
            </div>
          </section>

          <section ref="storageSectionRef">
            <div class="mb-2.5 text-[12px] font-bold text-[#999] tracking-widest">磁盘占用</div>
            <StorageSettings v-if="open && isSectionActive('storage')" :active="open && settledSection === 'storage'" />
            <div v-else-if="open" class="settings-deferred-placeholder bento-card min-h-[120px] rounded-[16px] px-4 py-6 text-[12px]">
              滚动到此处或点击左侧“磁盘占用”以加载配置…
            </div>
          </section>

          <section ref="backupSectionRef">
            <div class="mb-2.5 text-[12px] font-bold text-[#999] tracking-widest">备份应用资料</div>
            <ApplicationBackupSettings v-if="open && isSectionActive('data-backup')" />
            <div v-else-if="open" class="settings-deferred-placeholder bento-card min-h-[180px] rounded-[16px] px-4 py-6 text-[12px]">
              滚动到此处或点击左侧“备份应用资料”以加载配置…
            </div>
          </section>

          <section ref="aiSectionRef" class="settings-section--ai">
            <AiSettings v-if="open && isSectionActive('ai')" :privacy-mode="privacyMode" />
            <div v-else-if="open" class="settings-deferred-placeholder bento-card min-h-[480px] rounded-[16px] px-4 py-8 text-[12px]">
              滚动到此处或点击左侧“AI 服务”以加载配置…
            </div>
          </section>

          <section ref="voiceSectionRef">
            <div class="mb-2.5 text-[12px] font-bold tracking-widest text-[var(--app-text-muted)]">语音转文字</div>
            <div v-if="open && isSectionActive('voice')" class="divide-y divide-[var(--app-border-soft)] overflow-hidden rounded-[10px] border border-[var(--app-border)] bg-[var(--app-surface-bg)]">
              <div class="px-3.5 py-3">
                <div class="flex flex-col gap-2.5 sm:flex-row sm:items-center sm:justify-between">
                  <div class="min-w-0 flex-1">
                    <div class="text-[13px] font-medium text-[var(--app-text-primary)]">推理设备</div>
                    <div class="mt-0.5 text-[11px] leading-relaxed text-[var(--app-text-muted)]">选择新模型时会匹配所需设备。Whisper 支持 GPU 失败后回退 CPU；Qwen GPU 不会自动切换模型。</div>
                  </div>
                  <div class="flex w-full shrink-0 overflow-hidden rounded-[6px] border border-[var(--app-border)] bg-[var(--app-surface-bg)] sm:w-auto" role="radiogroup" aria-label="语音转文字推理设备">
                    <button
                      type="button"
                      role="radio"
                      :aria-checked="voiceDevicePreference === 'cpu'"
                      class="voice-setting-focus flex-1 px-2.5 py-1.5 text-[12px] transition disabled:cursor-not-allowed disabled:opacity-50 sm:flex-none"
                      :class="voiceDevicePreference === 'cpu' ? 'bg-[var(--app-surface-muted)] text-[var(--app-accent)]' : 'text-[var(--app-text-secondary)] hover:bg-[var(--app-neutral-btn-hover)]'"
                      :disabled="voiceDeviceBusy || voiceDeviceLocked || !voiceSupportedDevices.includes('cpu')"
                      :title="voiceSupportedDevices.includes('cpu') ? '使用 CPU 识别' : '当前模型需要 GPU，请先选择 CPU 模型'"
                      @click="setVoiceDevice('cpu')"
                    >
                      CPU
                    </button>
                    <button
                      type="button"
                      role="radio"
                      :aria-checked="voiceDevicePreference === 'cuda'"
                      class="voice-setting-focus flex-1 border-l border-[var(--app-border)] px-2.5 py-1.5 text-[12px] transition disabled:cursor-not-allowed disabled:opacity-50 sm:flex-none"
                      :class="voiceDevicePreference === 'cuda' ? 'bg-[var(--app-surface-muted)] text-[var(--app-accent)]' : 'text-[var(--app-text-secondary)] hover:bg-[var(--app-neutral-btn-hover)]'"
                      :disabled="voiceDeviceBusy || voiceDeviceLocked || !voiceCudaAvailable || !voiceSupportedDevices.includes('cuda')"
                      :title="!voiceSupportedDevices.includes('cuda') ? '当前模型仅使用 CPU，请先选择 GPU 模型' : voiceCudaAvailable ? '使用 NVIDIA CUDA 加速' : (voiceCudaReason || '未检测到可用的 NVIDIA CUDA 设备')"
                      @click="setVoiceDevice('cuda')"
                    >
                      NVIDIA GPU
                    </button>
                  </div>
                </div>

                <div v-if="voiceStatusLoading" class="mt-2 text-[11px] text-[var(--app-text-muted)]">正在检测语音模型与运行环境...</div>
                <template v-else>
                  <div class="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-[var(--app-text-secondary)]">
                    <span>已选：{{ voiceDeviceLabel }}</span>
                    <span>实际：{{ voiceActiveDeviceLabel }}</span>
                  </div>
                  <div v-if="voiceFallbackReason" class="mt-1 text-[11px] leading-relaxed text-[var(--app-text-secondary)]">
                    {{ voiceFallbackReason }}
                  </div>
                  <div v-if="voiceDeviceLocked" class="mt-1 text-[11px] leading-relaxed text-[var(--app-text-secondary)]">
                    推理设备由启动环境变量固定，界面中的选项不可修改。
                  </div>
                </template>
                <ErrorNotice v-if="voiceDeviceError" :message="voiceDeviceError" compact manual class="mt-1.5 text-[11px] text-[var(--danger-color)]" />
              </div>

              <div class="px-3.5 py-3">
                <div class="flex flex-wrap items-start justify-between gap-2">
                  <div class="min-w-0 flex-1">
                    <div class="text-[13px] font-medium text-[var(--app-text-primary)]">语音识别模型</div>
                    <div class="mt-0.5 text-[11px] leading-relaxed text-[var(--app-text-muted)]">低配电脑选 CTC；无独显选 Qwen CPU；有 NVIDIA 显卡可选 Turbo 或 Qwen GPU。下载并选择模型后，语音在本机处理。</div>
                  </div>
                  <span class="shrink-0 rounded-full bg-[var(--app-surface-muted)] px-2 py-1 text-[10px] text-[var(--app-text-secondary)]">当前：{{ voiceModelText }}</span>
                </div>

                <div v-if="voiceStatusLoading" class="mt-3 grid gap-2 sm:grid-cols-2" aria-label="正在读取模型列表">
                  <div v-for="index in 4" :key="index" class="h-[134px] rounded-[9px] bg-[var(--app-surface-muted)]" />
                </div>
                <div v-else-if="voiceModels.length" id="voice-model-list" class="mt-3 grid gap-2.5 sm:grid-cols-2" role="list" aria-label="可用语音识别模型">
                  <article
                    v-for="model in voiceModels"
                    :key="model.id"
                    role="listitem"
                    class="flex min-h-[142px] min-w-0 flex-col rounded-[9px] border p-3 transition"
                    :class="model.selected ? 'border-[var(--app-accent)] bg-[var(--app-surface-soft)]' : 'border-[var(--app-border)] bg-[var(--app-surface-bg)] hover:border-[var(--app-accent)]'"
                    :data-voice-model="model.id"
                  >
                    <div class="flex items-start justify-between gap-2">
                      <div class="min-w-0">
                        <div class="flex flex-wrap items-center gap-1.5">
                          <span class="text-[13px] font-semibold text-[var(--app-text-primary)]">{{ model.name }}</span>
                          <span v-if="model.recommended" class="rounded-full bg-[var(--app-surface-muted)] px-1.5 py-0.5 text-[9px] font-medium text-[var(--app-accent)]">推荐</span>
                          <span v-if="model.selected" class="rounded-full bg-[var(--app-surface-muted)] px-1.5 py-0.5 text-[9px] font-medium text-[var(--app-accent)]">已选择</span>
                        </div>
                        <div class="mt-1 text-[10px] text-[var(--app-text-muted)]">{{ model.size }} · {{ model.speed }} · {{ model.quality }}</div>
                      </div>
                      <span class="shrink-0 text-[10px] font-medium" :class="voiceModelStateClass(model)">{{ voiceModelStateText(model) }}</span>
                    </div>

                    <div class="mt-1.5 line-clamp-2 text-[10px] leading-relaxed text-[var(--app-text-secondary)]">{{ model.description }}</div>
                    <div v-if="!model.runtimeAvailable" class="mt-1.5 text-[11px] leading-relaxed text-[var(--app-text-secondary)]">{{ model.runtimeReason }}</div>
                    <div v-if="isVoiceModelDownloading(model)" class="mt-2" data-voice-model-progress>
                      <div class="flex flex-wrap items-center justify-between gap-x-2 gap-y-0.5 text-[10px] leading-relaxed">
                        <span class="text-[var(--app-text-secondary)]">{{ voiceModelDownloadStageText(model) }}</span>
                        <span class="tabular-nums text-[var(--app-accent)]">{{ voiceModelDownloadProgressText(model) }}</span>
                      </div>
                      <div
                        class="mt-1 h-1.5 overflow-hidden rounded-full bg-[var(--app-surface-muted)]"
                        role="progressbar"
                        :aria-label="`${model.name} 模型下载进度`"
                        aria-valuemin="0"
                        aria-valuemax="100"
                        :aria-valuenow="voiceModelDownloadPercent(model)"
                        :aria-valuetext="voiceModelDownloadProgressText(model)"
                      >
                        <div
                          class="h-full rounded-full bg-[var(--app-accent)] transition-[width] duration-200 ease-out"
                          :style="{ width: `${voiceModelDownloadPercent(model)}%` }"
                        />
                      </div>
                    </div>
                    <div v-if="model.downloadError" class="mt-1 text-[10px] leading-relaxed text-[var(--danger-color)]">{{ model.downloadError }}</div>
                    <div v-else-if="!model.downloaded && !isVoiceModelDownloading(model) && model.reason" class="mt-1 line-clamp-2 text-[10px] leading-relaxed text-[var(--app-text-muted)]">{{ model.reason }}</div>
                    <div v-else-if="model.downloaded && !model.deletable" class="mt-1 text-[10px] leading-relaxed text-[var(--app-text-secondary)]">共享缓存可直接使用，但不会由本应用删除。</div>

                    <div class="mt-auto flex flex-wrap items-center justify-end gap-1.5 pt-2">
                      <button
                        v-if="model.downloaded && !model.selected"
                        type="button"
                        class="voice-setting-focus rounded-[5px] border border-[var(--app-border)] bg-[var(--app-surface-bg)] px-2 py-1 text-[10px] font-medium text-[var(--app-accent)] transition hover:bg-[var(--app-neutral-btn-hover)] disabled:cursor-not-allowed disabled:opacity-50"
                        :disabled="voiceModelLocked || !model.runtimeAvailable || isVoiceModelActionBusy(model.id)"
                        :title="voiceModelLocked ? '模型由启动环境变量固定' : !model.runtimeAvailable ? model.runtimeReason : `选择 ${model.name}`"
                        @click="selectVoiceModel(model)"
                      >
                        {{ isVoiceModelActionBusy(model.id, 'select') ? '选择中...' : '选择' }}
                      </button>
                      <button
                        v-if="!model.downloaded && !isVoiceModelDeletePending(model.id)"
                        type="button"
                        class="voice-setting-focus whitespace-nowrap rounded-[5px] bg-[var(--app-accent)] px-2 py-1 text-[10px] font-medium text-white transition hover:bg-[var(--app-accent-hover)] disabled:cursor-not-allowed disabled:opacity-40"
                        :disabled="!model.downloadable || isVoiceModelDownloading(model) || isVoiceModelActionBusy(model.id)"
                        :title="model.downloadable ? `下载 ${model.name}` : (model.reason || '当前无法下载')"
                        @click="startVoiceModelDownload(model)"
                      >
                        {{ voiceModelDownloadButtonText(model) }}
                      </button>
                      <button
                        v-if="canDeleteVoiceModel(model)"
                        type="button"
                        class="voice-setting-focus rounded-[5px] border border-[var(--app-border)] px-2 py-1 text-[10px] text-[var(--danger-color)] transition hover:bg-[var(--app-neutral-btn-hover)] disabled:cursor-not-allowed disabled:opacity-50"
                        :disabled="isVoiceModelDeletePending(model.id)"
                        :title="isVoiceModelDownloading(model) || isVoiceModelActionBusy(model.id, 'download') ? `停止下载并删除 ${model.name}` : `删除本机上的 ${model.name}`"
                        @click="removeVoiceModel(model)"
                      >
                        {{ isVoiceModelDeletePending(model.id) ? '删除中...' : (isVoiceModelDownloading(model) || isVoiceModelActionBusy(model.id, 'download') ? '停止并删除' : '删除') }}
                      </button>
                    </div>
                  </article>
                </div>
                <div v-else-if="!voiceDeviceError" class="mt-3 rounded-[8px] bg-[var(--app-surface-soft)] px-3 py-4 text-center text-[11px] text-[var(--app-text-muted)]">后端未返回可用模型列表。</div>

                <div v-if="voiceModelLocked" class="mt-2 text-[11px] leading-relaxed text-[var(--app-text-secondary)]">模型由 WECHAT_TOOL_WHISPER_MODEL 环境变量固定，界面中不可切换。</div>
                <div v-if="voiceModelMigrationMessage" role="status" class="mt-2 text-[11px] leading-relaxed text-[var(--app-text-secondary)]">{{ voiceModelMigrationMessage }}</div>
                <div v-if="voiceStatusReason" class="mt-2 text-[11px] leading-relaxed text-[var(--app-text-muted)]">{{ voiceStatusReason }}</div>
                <div v-if="voiceModelMessage" class="mt-2 text-[11px] text-[var(--app-accent)]">{{ voiceModelMessage }}</div>
                <ErrorNotice v-if="voiceModelError" :message="voiceModelError" compact manual class="mt-1.5 text-[11px] text-[var(--danger-color)]" />
              </div>

              <div class="px-3.5 py-3" data-testid="voice-transcript-global-delete">
                <div class="flex flex-col gap-2.5 sm:flex-row sm:items-center sm:justify-between">
                  <div class="min-w-0 flex-1">
                    <div class="text-[13px] font-medium text-[var(--app-text-primary)]">本项目转写数据</div>
                    <div class="mt-0.5 text-[11px] leading-relaxed text-[var(--app-text-muted)]">
                      删除所有账号中由本项目本地模型生成的转写文字。微信原生转写、原始语音和模型都会保留。
                    </div>
                  </div>
                  <button
                    type="button"
                    class="voice-setting-focus shrink-0 rounded-[6px] border border-[var(--app-border)] px-3 py-1.5 text-[11px] font-medium text-[var(--danger-color)] transition hover:bg-[var(--app-neutral-btn-hover)] disabled:cursor-not-allowed disabled:opacity-50"
                    :disabled="voiceTranscriptDeleteBusy"
                    :aria-busy="voiceTranscriptDeleteBusy"
                    @click="deleteAllProjectVoiceTranscripts"
                  >{{ voiceTranscriptDeleteBusy ? '正在删除…' : '删除全部本项目转写结果' }}</button>
                </div>
                <div v-if="voiceTranscriptDeleteMessage" class="mt-2 text-[11px] leading-relaxed text-[var(--app-accent)]" role="status">
                  {{ voiceTranscriptDeleteMessage }}
                </div>
                <div
                  v-if="voiceTranscriptDeleteWarning"
                  class="mt-2 text-[11px] leading-relaxed"
                  style="color: color-mix(in srgb, var(--warning-color) 70%, var(--app-text-primary));"
                  role="status"
                >
                  {{ voiceTranscriptDeleteWarning }}
                </div>
                <ErrorNotice v-if="voiceTranscriptDeleteError" :message="voiceTranscriptDeleteError" compact manual class="mt-1.5 text-[11px] text-[var(--danger-color)]" />
              </div>
            </div>
            <div v-else-if="open" class="settings-deferred-placeholder bento-card min-h-[200px] rounded-[16px] px-4 py-6 text-[12px]">
              滚动到此处或点击左侧“语音转文字”以加载配置…
            </div>
          </section>

          <section ref="mcpSectionRef">
            <div class="settings-section-title mb-2.5 text-[12px] font-bold tracking-widest">MCP 接入</div>
            <div v-if="open && isSectionActive('mcp')" class="settings-card bento-card overflow-hidden rounded-[16px] divide-y">
              <div class="px-3.5 py-3">
                <div class="flex items-center justify-between gap-3">
                  <div class="min-w-0 flex-1">
                    <div class="text-[13px] font-medium text-[#222]">允许局域网接入 MCP</div>
                    <div class="mt-0.5 text-[11px] leading-relaxed text-[#909090]">开启后后端监听 0.0.0.0，同一局域网内的其他设备可通过接入提示词中的地址接入。</div>
                    <div class="mt-0.5 text-[11px] leading-relaxed text-[#909090] break-all">当前地址：{{ mcpEndpoint }}</div>
                    <div v-if="mcpLanAccessMessage" class="settings-accent-text mt-1 text-[11px] leading-relaxed">{{ mcpLanAccessMessage }}</div>
                    <ErrorNotice v-if="mcpLanAccessError" :message="mcpLanAccessError" compact manual class="mt-1 text-[11px] leading-relaxed text-red-600" />
                  </div>
                  <button
                    type="button"
                    role="switch"
                    :aria-checked="mcpLanAccessEnabled"
                    class="settings-switch shrink-0"
                    :class="switchTrackClass(mcpLanAccessEnabled, mcpLanAccessLoading)"
                    :disabled="mcpLanAccessLoading"
                    @click="toggleMcpLanAccess"
                  >
                    <span class="settings-switch-thumb" :class="mcpLanAccessEnabled ? 'translate-x-[20px]' : 'translate-x-0'" />
                  </button>
                </div>
              </div>

              <McpClientScopes
                v-if="open && isSectionActive('mcp')"
                ref="mcpClientScopesRef"
                :mcp-endpoint="mcpEndpoint"
                :local-mcp-endpoint="mcpLocalEndpoint"
                :open="open"
                :privacy-mode="privacyMode"
                :fetch-admin="fetchAdminEndpoint"
                :list-sessions="api.listChatSessions"
                @updated="onMcpClientsUpdated"
              />
              <div v-else-if="open" class="settings-deferred-placeholder px-3.5 py-4 text-[12px]">
                滚动到此处或点击左侧“MCP 接入”以加载客户端授权…
              </div>

              <div class="px-3.5 py-3">
                <div class="flex flex-col gap-2">
                  <div class="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
                    <div class="min-w-0 flex-1">
                      <div class="flex flex-wrap items-center gap-1.5">
                        <span class="text-[13px] font-medium text-[#222]">MCP Token（旧共享凭据）</span>
                        <span
                          v-if="!mcpLegacyTokenActive"
                          class="settings-badge-muted rounded-full px-1.5 py-0.5 text-[10px] font-medium"
                        >已失效</span>
                      </div>
                      <div class="mt-0.5 text-[11px] leading-relaxed text-[#909090]">
                        {{ mcpLegacyTokenActive ? '旧共享 Bearer token（未启用独立客户端授权前可用）。' : '已启用客户端独立授权或已停用旧共享凭据，旧 Token 不可用于 /mcp，请在上方客户端授权中发放凭据。' }}
                      </div>
                      <ErrorNotice v-if="mcpTokenError" :message="mcpTokenError" compact manual class="mt-1 text-[11px] leading-relaxed text-red-600" />
                    </div>
                    <div class="flex shrink-0 gap-1.5">
                      <button
                        type="button"
                        class="rounded-[6px] border border-[#e2e2e2] bg-white px-2 py-1 text-[12px] text-[#222] transition hover:bg-[#f9f9f9] disabled:cursor-not-allowed disabled:opacity-50"
                        :disabled="mcpTokenLoading || !mcpLegacyTokenActive || !mcpToken"
                        @click="copyMcpText('token', mcpToken)"
                      >
                        {{ mcpCopiedKey === 'token' ? '已复制' : (mcpTokenLoading ? '加载中...' : '复制 Token') }}
                      </button>
                      <button
                        type="button"
                        class="rounded-[6px] border border-[#e2e2e2] bg-white px-2 py-1 text-[12px] text-[#222] transition hover:bg-[#f9f9f9] disabled:cursor-not-allowed disabled:opacity-50"
                        :disabled="mcpTokenLoading || !mcpLegacyTokenActive"
                        @click="resetMcpToken"
                      >
                        {{ mcpCopiedKey === 'token-reset' ? '已重置' : '重置' }}
                      </button>
                    </div>
                  </div>
                  <pre class="max-h-[92px] overflow-auto rounded-[6px] bg-[#f7f7f7] px-2.5 py-2 text-[11px] leading-relaxed text-[#333] scrollbar-custom whitespace-pre-wrap">{{ mcpTokenText }}</pre>
                </div>
              </div>

              <div class="px-3.5 py-3">
                <div class="flex flex-col gap-2">
                  <div class="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
                    <div class="min-w-0 flex-1">
                      <div class="text-[13px] font-medium text-[#222]">AI 接入提示词</div>
                      <div class="mt-0.5 text-[11px] leading-relaxed text-[#909090]">复制到 AI 客户端的系统提示词或连接说明里。</div>
                    </div>
                    <button
                      type="button"
                      class="shrink-0 rounded-[6px] border border-[#e2e2e2] bg-white px-2 py-1 text-[12px] text-[#222] transition hover:bg-[#f9f9f9]"
                      @click="copyMcpText('ai-prompt', mcpAiPrompt)"
                    >
                      {{ mcpCopiedKey === 'ai-prompt' ? '已复制' : '复制提示词' }}
                    </button>
                  </div>
                  <pre class="max-h-[220px] overflow-auto rounded-[6px] bg-[#f7f7f7] px-2.5 py-2 text-[11px] leading-relaxed text-[#333] scrollbar-custom whitespace-pre-wrap">{{ mcpAiPrompt }}</pre>
                </div>
              </div>

              <div class="px-3.5 py-3">
                <div class="flex flex-col gap-2">
                  <div class="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
                    <div class="min-w-0 flex-1">
                      <div class="text-[13px] font-medium text-[#222]">Skill Markdown</div>
                      <div class="mt-0.5 text-[11px] leading-relaxed text-[#909090]">单独复制到 AI 客户端的 skill 或知识配置。</div>
                      <ErrorNotice v-if="mcpSkillBundleError" :message="mcpSkillBundleError" compact manual class="mt-1 text-[11px] leading-relaxed text-red-600" />
                    </div>
                    <button
                      type="button"
                      class="shrink-0 rounded-[6px] border border-[#e2e2e2] bg-white px-2 py-1 text-[12px] text-[#222] transition hover:bg-[#f9f9f9]"
                      :disabled="mcpSkillBundleLoading"
                      @click="copyMcpText('skill', mcpSkillText)"
                    >
                      {{ mcpCopiedKey === 'skill' ? '已复制' : (mcpSkillBundleLoading ? '加载中...' : '复制 Skill') }}
                    </button>
                  </div>
                  <pre class="max-h-[420px] overflow-auto rounded-[6px] bg-[#f7f7f7] px-2.5 py-2 text-[11px] leading-relaxed text-[#333] scrollbar-custom whitespace-pre-wrap">{{ mcpSkillText }}</pre>
                </div>
              </div>
            </div>
            <div v-else-if="open" class="settings-deferred-placeholder bento-card min-h-[240px] rounded-[16px] px-4 py-6 text-[12px]">
              滚动到此处或点击左侧“MCP 接入”以加载配置…
            </div>
          </section>

          <section ref="keysSectionRef">
            <div class="mb-2.5 flex items-center justify-between gap-3">
              <div class="settings-section-title text-[12px] font-bold tracking-widest">数据库与密钥</div>
              <div v-if="open && isSectionActive('keys')" class="flex items-center gap-1.5">
                <select
                  v-if="keyAccountOptions.length > 1"
                  class="settings-input shrink-0 rounded-[8px] border px-2 py-1 text-[12px] outline-none transition"
                  :value="keysAccount"
                  :disabled="keysLoading"
                  @change="onKeysAccountChange"
                >
                  <option v-for="acc in keyAccountOptions" :key="acc" :value="acc">{{ acc }}</option>
                </select>
                <button
                  type="button"
                  class="settings-btn-secondary shrink-0 rounded-[8px] border px-2 py-1 text-[12px] transition disabled:cursor-not-allowed disabled:opacity-50"
                  :disabled="keysLoading"
                  @click="refreshSavedKeys"
                >
                  {{ keysLoading ? '读取中...' : '刷新' }}
                </button>
              </div>
            </div>
            <div v-if="open && isSectionActive('keys')" class="settings-card bento-card overflow-hidden rounded-[16px] divide-y">
              <div class="px-3.5 py-2.5 text-[11px] leading-relaxed text-[#909090]">
                这些密钥由本机自动获取，仅保存在本地，用于解密数据库和图片。请妥善保管，不要分享给他人。
              </div>

              <div v-for="item in keyRows" :key="item.key" class="px-3.5 py-3">
                <div class="flex flex-col gap-2">
                  <div class="flex items-start justify-between gap-2">
                    <div class="min-w-0 flex-1">
                      <div class="flex items-center gap-1.5">
                        <span class="text-[13px] font-medium text-[#222]">{{ item.label }}</span>
                        <span
                          v-if="item.verified"
                          class="settings-accent-badge inline-flex items-center rounded-full px-1.5 py-0.5 text-[10px] font-medium"
                        >已校验</span>
                      </div>
                      <div class="mt-0.5 text-[11px] leading-relaxed text-[#909090]">{{ item.hint }}</div>
                    </div>
                    <button
                      type="button"
                      class="shrink-0 rounded-[6px] border border-[#e2e2e2] bg-white px-2 py-1 text-[12px] text-[#222] transition hover:bg-[#f9f9f9] disabled:cursor-not-allowed disabled:opacity-50"
                      :disabled="!item.value"
                      @click="copyMcpText(item.key, item.value)"
                    >
                      {{ mcpCopiedKey === item.key ? '已复制' : '复制' }}
                    </button>
                  </div>
                  <pre class="max-h-[80px] overflow-auto rounded-[6px] bg-[#f7f7f7] px-2.5 py-2 text-[11px] leading-relaxed text-[#333] scrollbar-custom whitespace-pre-wrap break-all">{{ item.value || (keysLoaded ? '未获取到' : '—') }}</pre>
                </div>
              </div>

              <div v-if="keysError" class="px-3.5 py-3">
                <ErrorNotice :message="keysError" compact manual class="text-[11px] text-red-600" />
              </div>
            </div>
            <div v-else-if="open" class="settings-deferred-placeholder bento-card min-h-[160px] rounded-[16px] px-4 py-6 text-[12px]">
              滚动到此处或点击左侧“数据库与密钥”以加载配置…
            </div>
          </section>

          <section ref="chatDisplaySectionRef" data-testid="settings-chat-display-section">
            <div class="settings-section-title mb-2.5 text-[12px] font-bold tracking-widest">聊天与隐私</div>
            <div v-if="open && isSectionActive('chat-display')" class="settings-card bento-card divide-y overflow-hidden rounded-[16px]">
              <div class="px-3.5 py-3" data-testid="solitaire-threshold-setting">
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <label class="flex items-center gap-2 text-[13px] text-[var(--app-text-primary)]">
                    接龙超过
                    <input
                      type="number" min="2" step="1" aria-label="接龙折叠行数"
                      class="w-20 rounded-[6px] border border-[var(--app-border)] bg-[var(--app-surface-bg)] px-2 py-1"
                      :value="solitaireThresholdDraft"
                      @input="solitaireThresholdDraft = $event.target.value"
                      @change="onSolitaireThresholdChange($event.target.value)"
                    />
                    行时自动折叠
                  </label>
                  <button type="button" class="text-xs text-[var(--app-accent)] hover:underline" @click="onSolitaireThresholdChange(SOLITAIRE_COLLAPSE_LINE_THRESHOLD)">
                    恢复默认（{{ SOLITAIRE_COLLAPSE_LINE_THRESHOLD }} 行）
                  </button>
                </div>
                <ErrorNotice
                  v-if="solitaireActionError || solitaireThresholdError"
                  :message="solitaireActionError || solitaireThresholdError" compact manual class="mt-2 text-[11px] text-red-600"
                />
              </div>

              <!-- A5.2 联系人模糊模式 + 保持清晰联系人白名单 -->
              <div class="px-3.5 py-3" data-testid="privacy-blur-mode-setting">
                <div class="flex items-center justify-between gap-3">
                  <div class="min-w-0 flex-1">
                    <div class="text-[13px] font-medium text-[var(--app-text-primary)]">联系人模糊模式</div>
                    <div class="mt-0.5 text-[11px] leading-relaxed text-[var(--app-text-muted)]">模糊会话列表和搜索摘要，白名单联系人保持清晰。打开会话后可阅读文字正文，头像、群昵称和媒体仍会模糊。</div>
                  </div>
                  <button
                    type="button"
                    role="switch"
                    data-testid="privacy-blur-mode-switch"
                    :aria-checked="privacyMode"
                    class="settings-switch shrink-0"
                    :class="switchTrackClass(privacyMode)"
                    @click="togglePrivacyBlurMode"
                  >
                    <span class="settings-switch-thumb" :class="privacyMode ? 'translate-x-[20px]' : 'translate-x-0'" />
                  </button>
                </div>
              </div>

              <div class="px-3.5 py-3" data-testid="privacy-whitelist-setting">
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <div class="min-w-0 flex-1">
                    <div class="text-[13px] font-medium text-[var(--app-text-primary)]">保持清晰的联系人（模糊模式白名单）</div>
                    <div class="mt-0.5 text-[11px] leading-relaxed text-[var(--app-text-muted)]">开启模糊模式时，白名单内的联系人在会话列表与搜索摘要中保持清晰显示；按账号独立保存</div>
                  </div>
                  <div class="flex shrink-0 items-center gap-1.5">
                    <select
                      v-if="keyAccountOptions.length > 1"
                      class="rounded-[6px] border border-[var(--app-border)] bg-[var(--app-surface-bg)] px-2 py-1 text-[12px] text-[var(--app-text-primary)] outline-none"
                      aria-label="选择白名单所属账号"
                      :value="privacyWhitelistAccount"
                      @change="privacyWhitelistSelection = $event.target.value"
                    >
                      <option v-for="acc in keyAccountOptions" :key="acc" :value="acc">{{ acc }}</option>
                    </select>
                    <button
                      type="button"
                      class="rounded-[6px] border border-[var(--app-border)] bg-[var(--app-surface-bg)] px-2 py-1 text-[12px] text-[var(--app-text-primary)] transition hover:bg-[var(--app-neutral-btn-hover)] disabled:cursor-not-allowed disabled:opacity-50"
                      :disabled="privacySessionsLoading || !privacyWhitelistAccount"
                      @click="refreshPrivacyWhitelistSessions"
                    >
                      {{ privacySessionsLoading ? '读取中...' : '刷新会话' }}
                    </button>
                  </div>
                </div>

                <div v-if="whitelistCorrupt" class="mt-2.5 rounded-[8px] border border-red-200 bg-red-50/70 p-2.5" data-testid="privacy-whitelist-corrupt">
                  <ErrorNotice :message="whitelistError" compact manual class="text-[11px] text-red-700" />
                  <div class="mt-2 flex items-center justify-between gap-2">
                    <span class="text-[11px] text-red-700">为保护隐私，当前未应用损坏的白名单数据，也不会自动覆盖。</span>
                    <button
                      type="button"
                      data-testid="privacy-whitelist-reset"
                      class="shrink-0 rounded-[5px] border border-red-300 bg-white px-2.5 py-1 text-[11px] font-medium text-red-700 hover:bg-red-50"
                      @click="onResetCorruptWhitelist"
                    >
                      重置损坏配置
                    </button>
                  </div>
                </div>

                <template v-else>
                  <ErrorNotice
                    v-if="privacyWhitelistActionError || whitelistError"
                    :message="privacyWhitelistActionError || whitelistError"
                    compact
                    manual
                    class="mt-2 text-[11px] text-red-600"
                  />

                  <div class="mt-2.5">
                    <div class="flex items-center justify-between gap-2 text-[11px] text-[var(--app-text-secondary)]">
                      <span>已保持清晰：{{ currentWhitelistEntries.length }} 个联系人</span>
                      <button
                        v-if="currentWhitelistEntries.length > 0"
                        type="button"
                        data-testid="privacy-whitelist-clear"
                        class="text-[11px] text-red-600 hover:underline"
                        @click="onClearPrivacyWhitelist"
                      >
                        清空当前账号
                      </button>
                    </div>

                    <div v-if="currentWhitelistEntries.length > 0" class="mt-2 flex flex-wrap gap-1.5" data-testid="privacy-whitelist-list">
                      <span
                        v-for="entry in currentWhitelistEntries"
                        :key="entry.username"
                        class="inline-flex max-w-full items-center gap-1.5 rounded-full border border-[var(--app-border)] bg-[var(--app-surface-soft)] px-2.5 py-1 text-[11px] text-[var(--app-text-primary)]"
                      >
                        <span class="max-w-[140px] truncate font-medium">{{ entry.displayName }}</span>
                        <span v-if="entry.displayName !== entry.username" class="max-w-[110px] truncate text-[10px] text-[var(--app-text-muted)]">{{ entry.username }}</span>
                        <button
                          type="button"
                          data-testid="privacy-whitelist-remove"
                          class="ml-0.5 rounded-full px-1 text-[11px] text-[var(--app-text-muted)] hover:bg-[var(--app-neutral-btn-hover)] hover:text-red-600"
                          :aria-label="`移除 ${entry.displayName}`"
                          @click="onRemoveWhitelistContact(entry.username)"
                        >
                          ×
                        </button>
                      </span>
                    </div>
                    <div v-else class="mt-1.5 text-[11px] text-[var(--app-text-muted)]">
                      暂无保持清晰的联系人，可从下方会话列表选择或直接输入 wxid / 群聊 ID 添加。
                    </div>
                  </div>

                  <div class="mt-3 flex flex-col gap-1.5 sm:flex-row sm:items-center">
                    <input
                      v-model="privacyWhitelistManualInput"
                      type="text"
                      data-testid="privacy-whitelist-manual-input"
                      :disabled="!privacyWhitelistAccount"
                      placeholder="输入联系人 wxid 或群聊 ID（如 wxid_xxx）"
                      class="settings-input min-w-0 flex-1 rounded-[8px] border px-2.5 py-1.5 text-[12px] outline-none transition"
                      @keyup.enter="onAddManualWhitelistContact"
                    />
                    <button
                      type="button"
                      data-testid="privacy-whitelist-manual-add"
                      :disabled="!privacyWhitelistAccount"
                      class="shrink-0 rounded-[8px] border border-[var(--app-border)] bg-[var(--app-surface-bg)] px-3 py-1.5 text-[12px] font-medium text-[var(--app-text-primary)] transition hover:bg-[var(--app-neutral-btn-hover)]"
                      @click="onAddManualWhitelistContact"
                    >
                      添加到白名单
                    </button>
                  </div>

                  <div class="mt-3 rounded-[12px] border border-[var(--app-border-soft)] bg-[var(--app-surface-soft)] p-2.5">
                    <input
                      v-model="privacySessionFilter"
                      type="text"
                      data-testid="privacy-whitelist-search"
                      placeholder="筛选当前账号的会话联系人..."
                      class="settings-input w-full rounded-[8px] border px-2.5 py-1.5 text-[12px] outline-none transition"
                    />
                    <div v-if="privacySessionsLoading" class="py-3 text-center text-[11px] text-[var(--app-text-muted)]">
                      正在加载会话列表...
                    </div>
                    <ErrorNotice v-else-if="privacySessionsError || chatAccountsStore.error" :message="privacySessionsError || chatAccountsStore.error" compact manual class="mt-2 text-[11px] text-red-600" />
                    <div v-else-if="filteredPrivacySessions.length === 0" class="py-3 text-center text-[11px] text-[var(--app-text-muted)]">
                      {{ privacyWhitelistAccount ? '暂无可显示的匹配会话' : '未选择账号' }}
                    </div>
                    <div v-else class="mt-2 max-h-[180px] space-y-1 overflow-y-auto scrollbar-custom">
                      <button
                        v-for="session in filteredPrivacySessions"
                        :key="session.username"
                        type="button"
                        data-testid="privacy-whitelist-session-item"
                        class="flex w-full items-center justify-between gap-2 rounded-[8px] px-2 py-1.5 text-left text-[12px] transition hover:bg-[var(--app-surface-bg)]"
                        @click="onToggleWhitelistSession(session)"
                      >
                        <span class="min-w-0 flex-1">
                          <span class="block truncate font-medium text-[var(--app-text-primary)]">{{ session.displayName }}</span>
                          <span class="block truncate text-[10px] text-[var(--app-text-muted)]">{{ session.username }}</span>
                        </span>
                        <span
                          class="shrink-0 rounded-full px-2 py-0.5 text-[10px] font-medium"
                          :class="isContactWhitelisted(session.username, privacyWhitelistAccount)
                            ? 'settings-accent-badge'
                            : 'border border-[var(--app-border)] text-[var(--app-text-secondary)]'"
                        >
                          {{ isContactWhitelisted(session.username, privacyWhitelistAccount) ? '已保持清晰' : '保持清晰' }}
                        </span>
                      </button>
                    </div>
                  </div>
                </template>
              </div>
            </div>
            <div v-else-if="open" class="settings-deferred-placeholder bento-card min-h-[200px] rounded-[16px] px-4 py-6 text-[12px]">
              滚动到此处或点击左侧“聊天与隐私”以加载配置…
            </div>
          </section>

          <section ref="appLockSectionRef">
            <div class="settings-section-title mb-2.5 text-[12px] font-bold tracking-widest">应用锁</div>
            <div class="settings-card bento-card rounded-[16px] px-3.5 py-3 text-[12px] text-[#666]">
              <p>应用锁密码与密保问题在独立的桌面窗口中设置，可在其中启用、停用、修改密码或管理密保问题。</p>
              <button v-if="isDesktopEnv" type="button" data-testid="open-app-lock-settings"
                class="settings-btn-secondary mt-2 rounded-[8px] border px-3 py-1.5 disabled:opacity-50"
                :disabled="appLockSettingsOpening" @click="openAppLockSettings">
                {{ appLockSettingsOpening ? '正在打开…' : '打开应用锁设置' }}
              </button>
              <p v-else class="mt-1">仅桌面端可用。</p>
              <ErrorNotice v-if="appLockSettingsError" :message="appLockSettingsError" compact manual />
            </div>
          </section>

          <section ref="diagnosticsSectionRef">
            <DiagnosticsPanel v-if="open && isSectionActive('diagnostics')" :is-desktop-env="isDesktopEnv" @open-error-reference="openErrorReferenceGuide" />
            <div v-else-if="open" class="settings-deferred-placeholder bento-card min-h-[180px] rounded-[16px] px-4 py-6 text-[12px]">
              滚动到此处或点击左侧“诊断与性能”以加载配置…
            </div>
          </section>

          <section ref="snsSectionRef">
            <div class="settings-section-title mb-2.5 text-[12px] font-bold tracking-widest">朋友圈</div>
            <div class="settings-card bento-card overflow-hidden rounded-[16px] divide-y">
              <div class="px-3.5 py-3">
                <div class="flex items-center justify-between gap-3">
                  <div class="min-w-0 flex-1">
                    <div class="text-[13px] font-medium text-[#222]">朋友圈图片使用缓存</div>
                    <div class="mt-0.5 text-[11px] text-[#909090]">开启：下载解密失败时回退本地缓存（默认）；关闭：始终重新下载</div>
                  </div>
                  <button
                    type="button"
                    role="switch"
                    :aria-checked="snsUseCache"
                    class="settings-switch shrink-0"
                    :class="switchTrackClass(snsUseCache)"
                    @click="toggleSnsUseCache"
                  >
                    <span class="settings-switch-thumb" :class="snsUseCache ? 'translate-x-[20px]' : 'translate-x-0'" />
                  </button>
                </div>
              </div>
            </div>
          </section>

        </div>
      </main>
    </div>
  </div>
</template>

<script setup>
import { appConfirm } from '~/composables/useAppDialog'
import { storeToRefs } from 'pinia'
import { DESKTOP_SETTING_DEFAULT_TO_CHAT_KEY, SNS_SETTING_USE_CACHE_KEY, readLocalBoolSetting, writeLocalBoolSetting } from '~/lib/desktop-settings'
import { writeApiBaseOverride } from '~/lib/api-settings'
import { invalidateApiBaseCache } from '~/composables/useApiBase'
import { showErrorAlert } from '~/composables/useErrorNotice'
import { reportServerErrorFromError } from '~/lib/server-error-logging'
import { useChatAccountsStore } from '~/stores/chatAccounts'
import { useThemeStore } from '~/stores/theme'
import {
  BASE_SURFACE_OPTIONS,
  DEFAULT_BASE_SURFACE,
  DEFAULT_FOLLOW_SYSTEM_REDUCED_TRANSPARENCY,
  DEFAULT_KEY_LIQUIDITY,
  KEY_LIQUIDITY_PRESETS,
  describeKeyLiquidity,
} from '~/lib/ui-appearance'
import { usePrivacyStore } from '~/stores/privacy'
import { usePrivacyText } from '~/composables/usePrivacyText'
import { SOLITAIRE_COLLAPSE_LINE_THRESHOLD, setSolitaireThreshold, solitaireLineThreshold, solitaireThresholdError } from '~/utils/solitaire'
import {
  QUOTE_LAYOUT_BODY_TOP,
  QUOTE_LAYOUT_QUOTE_TOP,
  useQuoteLayout,
} from '~/utils/quoteLayout'
import { notifyProjectVoiceTranscriptsInvalidated } from '~/lib/voice-transcript-invalidation'
import { useErrorReference } from '~/composables/useErrorReference'
import { useSettingsDialog } from '~/composables/useSettingsDialog'
import { formatAcceleratorLabel, keyboardEventToAccelerator } from '~/utils/hotkeyRecorder'
import { formatBytes } from '~/lib/format-bytes'
import { isImeComposing } from '~/utils/ime'
import { hasBlockingModal, SETTINGS_SUB_MODAL_SELECTOR } from '~/utils/modal'
import { defineNamedAsyncComponent } from '~/utils/asyncComponent'
import StorageSettings from '~/components/StorageSettings.vue'
import ApplicationBackupSettings from '~/components/ApplicationBackupSettings.vue'
import LocalAccelerationSummaryRow from '~/components/LocalAccelerationSummaryRow.vue'

const AiSettings = defineNamedAsyncComponent('AiSettings', () => import('~/components/AiSettings.vue'))
const NotificationSettings = defineNamedAsyncComponent('NotificationSettings', () => import('~/components/NotificationSettings.vue'))
const DiagnosticsPanel = defineNamedAsyncComponent('DiagnosticsPanel', () => import('~/components/DiagnosticsPanel.vue'))
const McpClientScopes = defineNamedAsyncComponent('McpClientScopes', () => import('~/components/McpClientScopes.vue'))

const props = defineProps({
  open: {
    type: Boolean,
    default: false,
  },
  focusTarget: {
    type: String,
    default: '',
  },
  replyTarget: Object,
})

const emit = defineEmits(['close'])
const themeStore = useThemeStore()
function openGuide() {
  handleClose()
  return navigateTo('/')
}
const api = useApi()
const { openErrorReference } = useErrorReference()
const { openLocalAcceleration } = useSettingsDialog()
const openErrorReferenceGuide = () => openErrorReference('')

const settingNavItems = [
  { key: 'appearance', label: '外观与材质', hint: '底层材质 / 交互键质感 / 主题 / 引用排版' },
  { key: 'desktop', label: '桌面与运行', hint: '启动 / 窗口 / 防休眠 / 快捷键' },
  { key: 'advanced', label: '高级设置', hint: '端口 / 输出目录 / 日志 / 本地加速' },
  { key: 'notifications', label: '新消息通知', hint: '黑白名单 / 免打扰 / 浮窗' },
  { key: 'storage', label: '磁盘占用', hint: '账号文件 / 索引清理' },
  { key: 'data-backup', label: '备份应用资料', hint: '应用资料 / 补回缺失资料' },
  { key: 'ai', label: 'AI 服务', hint: '模型 / 密钥 / 默认能力' },
  { key: 'voice', label: '语音转文字', hint: 'CPU / NVIDIA GPU' },
  { key: 'mcp', label: 'MCP 接入', hint: '局域网 / 客户端授权 / Skill' },
  { key: 'keys', label: '数据库与密钥', hint: '密钥查看 / 复制' },
  { key: 'chat-display', label: '聊天与隐私', hint: '接龙折叠 / 模糊白名单' },
  { key: 'app-lock', label: '应用锁', hint: '管理本地密码' },
  { key: 'diagnostics', label: '诊断与性能', hint: '脱敏日志 / 卡顿采样 / 错误码' },
  { key: 'sns', label: '朋友圈', hint: '图片缓存策略' },
]

const EAGER_SETTINGS_SECTIONS = ['appearance', 'desktop', 'advanced']
const resolveFocusTargetSection = (rawTarget) => {
  const focusTarget = String(rawTarget || '').trim()
  if (focusTarget === 'appearance' || focusTarget === 'quote-layout') return 'appearance'
  if (focusTarget === 'desktop') return 'desktop'
  if (focusTarget === 'advanced' || focusTarget === 'local-acceleration') return 'advanced'
  if (focusTarget === 'notifications') return 'notifications'
  if (focusTarget === 'storage') return 'storage'
  if (focusTarget === 'data-backup') return 'data-backup'
  if (focusTarget === 'ai' || focusTarget === 'auto-reply' || focusTarget === 'local-search' || focusTarget === 'network-diagnostics') return 'ai'
  if (focusTarget === 'voice') return 'voice'
  if (focusTarget === 'mcp') return 'mcp'
  if (focusTarget === 'keys') return 'keys'
  if (focusTarget === 'chat-display' || focusTarget === 'privacy') return 'chat-display'
  if (focusTarget === 'app-lock') return 'app-lock'
  if (focusTarget === 'diagnostics') return 'diagnostics'
  if (focusTarget === 'sns') return 'sns'
  return ''
}

const createInitialActivatedSections = (focusTarget = '') => {
  const next = new Set(EAGER_SETTINGS_SECTIONS)
  const targetKey = resolveFocusTargetSection(focusTarget)
  if (targetKey) next.add(targetKey)
  return next
}

const supportsSectionObserver = () =>
  typeof IntersectionObserver === 'function'
  && typeof document !== 'undefined'
  && Number(document.documentElement?.getBoundingClientRect?.().height || 0) > 0
const deferBelowFold = ref(supportsSectionObserver())
const activatedSections = ref(createInitialActivatedSections(props.focusTarget))
const loadedSections = new Set()
let sectionIntersectionObserver = null

const isSectionActive = (key) => {
  if (!props.open) return false
  if (!deferBelowFold.value) return true
  return activatedSections.value.has(key)
}

const activeSection = ref(settingNavItems[0].key)
const settledSection = ref(settingNavItems[0].key)
const contentScrollRef = ref(null)
const appearanceSectionRef = ref(null)
const desktopSectionRef = ref(null)
const advancedSectionRef = ref(null)
const notificationsSectionRef = ref(null)
const storageSectionRef = ref(null)
const backupSectionRef = ref(null)
const voiceSectionRef = ref(null)
const aiSectionRef = ref(null)
const mcpSectionRef = ref(null)
const keysSectionRef = ref(null)
const chatDisplaySectionRef = ref(null)
const appLockSectionRef = ref(null)
const diagnosticsSectionRef = ref(null)
const snsSectionRef = ref(null)

const isDesktopEnv = ref(false)
const keyLiquiditySliderRef = ref(null)
const baseSurfaceActionError = ref('')
const keyLiquidityActionError = ref('')
const followReducedTransparencyActionError = ref('')
const appearanceErrorMessage = computed(() => {
  const storeMessage = String(themeStore.appearanceError || '').trim()
  const parts = storeMessage ? [storeMessage] : []
  for (const actionError of [
    baseSurfaceActionError.value,
    keyLiquidityActionError.value,
    followReducedTransparencyActionError.value,
  ]) {
    const trimmed = String(actionError || '').trim()
    if (!trimmed || parts.includes(trimmed)) continue
    parts.push(trimmed)
  }
  return parts.join('；')
})
watch(() => themeStore.appearanceErrorClearCount, () => {
  baseSurfaceActionError.value = ''
  keyLiquidityActionError.value = ''
  followReducedTransparencyActionError.value = ''
})
const selectedBaseSurface = computed(() => {
  const value = themeStore.baseSurface
  return BASE_SURFACE_OPTIONS.includes(value) ? value : DEFAULT_BASE_SURFACE
})
const pendingKeyLiquidity = ref(null)
const displayedKeyLiquidity = computed(() => {
  const raw = pendingKeyLiquidity.value !== null ? pendingKeyLiquidity.value : themeStore.keyLiquidity
  if (raw === null || raw === undefined || raw === '') return DEFAULT_KEY_LIQUIDITY
  const n = Number(raw)
  return Number.isFinite(n) ? Math.max(0, Math.min(100, Math.round(n))) : DEFAULT_KEY_LIQUIDITY
})
const isReducedTransparency = computed(() => Boolean(themeStore.reducedTransparency))
const followSystemReducedTransparency = computed(() => (
  typeof themeStore.followSystemReducedTransparency === 'boolean'
    ? themeStore.followSystemReducedTransparency
    : DEFAULT_FOLLOW_SYSTEM_REDUCED_TRANSPARENCY
))
const isReducedTransparencyLocked = computed(() => {
  if (typeof themeStore.reducedTransparencyApplied === 'boolean') {
    return themeStore.reducedTransparencyApplied
  }
  return isReducedTransparency.value && followSystemReducedTransparency.value
})
const sliderKeyLiquidity = computed(() => (
  isReducedTransparencyLocked.value ? 0 : displayedKeyLiquidity.value
))
const reducedTransparencyNoticeText = computed(() => {
  if (isReducedTransparencyLocked.value) {
    return '已随系统“降低透明度”临时关闭透明效果：检测到 Windows / 系统已关闭“透明效果”，底层面板已临时切为纯色、交互键滑块锁定在 0% 磨砂（已保留您的偏好设置）。'
  }
  if (selectedBaseSurface.value === 'solid') {
    return '检测到系统已关闭透明效果，当前按应用内设置显示，可开启跟随（当前底层为纯色底板，交互键液态玻璃滑块可自由调节）。'
  }
  return '检测到系统已关闭透明效果，当前按应用内设置显示，可开启跟随（通透底板已改用内置柔光磨砂底板，交互键液态玻璃滑块可自由调节）。'
})
const isDarkTheme = computed(() => {
  if (typeof themeStore.isDark === 'boolean') return themeStore.isDark
  return themeStore.theme === 'dark'
})
const baseSurfaceChoices = computed(() => {
  const labels = { solid: '纯色', clear: '通透底板' }
  return ['solid', 'clear']
    .filter((option) => BASE_SURFACE_OPTIONS.includes(option))
    .map((value) => ({ value, label: labels[value] || value }))
})
const isSoftwareCompositing = computed(() => Boolean(themeStore.isSoftwareCompositing))
const keyLiquidityDescriptionText = computed(() => (
  isSoftwareCompositing.value
    ? '当前为软件合成模式，悬浮顶栏/输入框为防滚字透底保持不透明缎面，其余悬浮按钮、侧栏胶囊、会话选中项与分段开关随滑块调节（开启 GPU 加速后悬浮顶栏/输入框亦支持透底玻璃）'
    : '独立控制悬浮按钮、导航选中胶囊、悬浮顶栏/输入框与分段开关：最左与底层磨砂一致，最右为最通透的液态玻璃'
))
const keyLiquidityBadgeText = computed(() => {
  if (isReducedTransparencyLocked.value) {
    return `${describeKeyLiquidity(0)}（随系统锁定 · 已保存 ${displayedKeyLiquidity.value}%）`
  }
  return describeKeyLiquidity(displayedKeyLiquidity.value)
})
const desktopMaterialStatusText = computed(() => {
  if (isReducedTransparencyLocked.value) {
    if (selectedBaseSurface.value === 'solid') {
      return '系统已开启“降低透明度”，当前以纯色不透明运行（已保存底层偏好：纯色；关闭下方「跟随系统“降低透明度”」后可恢复自由切换与液态玻璃调节）。'
    }
    return '系统已开启“降低透明度”，当前临时以纯色不透明运行（已保留「通透底板」偏好；关闭下方「跟随系统“降低透明度”」后将恢复内置柔光磨砂底板）。'
  }
  if (selectedBaseSurface.value === 'solid') {
    return '当前模式：纯色不透明底板（零透明开销）。'
  }
  if (isReducedTransparency.value) {
    return '检测到系统已关闭透明效果，当前未跟随系统，已改用应用内置冰川青玉柔光底板（不受 Windows 透明开关限制）。'
  }
  const status = themeStore.desktopMaterialStatus
  if (isDesktopEnv.value && status) {
    if (status.supported && status.mode === 'mica') {
      return '桌面材质实时状态：Windows 11 原生 Mica 已生效。'
    }
    if (status.supported) {
      return `桌面材质实时状态：系统支持原生 Mica（当前模式：${status.mode || 'none'}）。`
    }
    return '当前系统不支持原生 Mica，已自动启用冰川青玉柔光底板。'
  }
  if (status && status.supported === false) {
    return '当前系统不支持原生 Mica，已自动启用冰川青玉柔光底板。'
  }
  return '通透底板已启用：已自动使用冰川青玉柔光底板。'
})
let keyLiquidityRafId = 0
let keyLiquidityPersistTimer = null
let keyLiquidityQueuedValue = null

const cancelKeyLiquidityTimers = () => {
  if (keyLiquidityRafId) {
    if (typeof cancelAnimationFrame === 'function') cancelAnimationFrame(keyLiquidityRafId)
    keyLiquidityRafId = 0
  }
  if (keyLiquidityPersistTimer) {
    clearTimeout(keyLiquidityPersistTimer)
    keyLiquidityPersistTimer = null
  }
}

let baseSurfaceActionSeq = 0

const readThemeErrorRevision = (domain) => {
  const rev = themeStore.appearanceErrorRevisions?.[domain]
  return typeof rev === 'number' ? rev : null
}

const readDesktopMaterialSyncSeq = () => {
  const seq = themeStore.desktopMaterialSyncSeq
  return typeof seq === 'number' ? seq : null
}

const syncKeyLiquiditySliderDom = () => {
  if (keyLiquiditySliderRef.value && pendingKeyLiquidity.value === null) {
    keyLiquiditySliderRef.value.value = String(sliderKeyLiquidity.value)
  }
}

const applyKeyLiquidity = (value, { persist = true } = {}) => {
  const prevRev = readThemeErrorRevision('keyLiquidity')
  try {
    if (typeof themeStore.setKeyLiquidity === 'function') {
      themeStore.setKeyLiquidity(Number(value), { persist })
    }
    if (persist) {
      keyLiquidityActionError.value = ''
    }
    return ''
  } catch (error) {
    const handledByStore = prevRev !== null && readThemeErrorRevision('keyLiquidity') !== prevRev
    const message = error?.message || '更新交互键质感失败'
    keyLiquidityActionError.value = handledByStore ? '' : message
    syncKeyLiquiditySliderDom()
    return message
  }
}

const flushPendingKeyLiquidity = () => {
  const queued = keyLiquidityQueuedValue
  cancelKeyLiquidityTimers()
  keyLiquidityQueuedValue = null
  pendingKeyLiquidity.value = null
  if (queued !== null) {
    return applyKeyLiquidity(queued, { persist: true })
  }
  return ''
}

watch(isReducedTransparencyLocked, (locked) => {
  if (locked) {
    flushPendingKeyLiquidity()
  }
})

const onSelectBaseSurface = async (surface) => {
  if (isReducedTransparencyLocked.value) return
  flushPendingKeyLiquidity()
  const seq = ++baseSurfaceActionSeq
  const prevRev = readThemeErrorRevision('baseSurface')
  const prevSyncSeq = readDesktopMaterialSyncSeq()
  try {
    if (typeof themeStore.setBaseSurface === 'function') {
      await themeStore.setBaseSurface(surface)
    }
    if (seq === baseSurfaceActionSeq) {
      baseSurfaceActionError.value = ''
    }
  } catch (error) {
    if (seq === baseSurfaceActionSeq) {
      const currentSyncSeq = readDesktopMaterialSyncSeq()
      const supersededByNewerSync = prevSyncSeq !== null && currentSyncSeq !== null && currentSyncSeq > prevSyncSeq + 1
      const handledByStore = prevRev !== null && readThemeErrorRevision('baseSurface') !== prevRev
      baseSurfaceActionError.value = (handledByStore || supersededByNewerSync)
        ? ''
        : (error?.message || '更新底层面板材质失败')
    }
  }
}

const onToggleFollowSystemReducedTransparency = (nextValue) => {
  flushPendingKeyLiquidity()
  const prevRev = readThemeErrorRevision('followSystemReducedTransparency')
  try {
    if (typeof themeStore.setFollowSystemReducedTransparency === 'function') {
      themeStore.setFollowSystemReducedTransparency(Boolean(nextValue))
    }
    followReducedTransparencyActionError.value = ''
  } catch (error) {
    const handledByStore = prevRev !== null && readThemeErrorRevision('followSystemReducedTransparency') !== prevRev
    followReducedTransparencyActionError.value = handledByStore ? '' : (error?.message || '更新系统降低透明度跟随设置失败')
  }
}

const onSelectKeyLiquidity = (value) => {
  if (isReducedTransparencyLocked.value) return
  cancelKeyLiquidityTimers()
  keyLiquidityQueuedValue = null
  pendingKeyLiquidity.value = null
  applyKeyLiquidity(value, { persist: true })
}

const onKeyLiquidityInput = (event) => {
  if (isReducedTransparencyLocked.value) return
  const nextVal = Number(event?.target?.value)
  if (!Number.isFinite(nextVal)) return
  const clamped = Math.max(0, Math.min(100, Math.round(nextVal)))
  pendingKeyLiquidity.value = clamped
  keyLiquidityQueuedValue = clamped

  const applyPreview = () => {
    keyLiquidityRafId = 0
    if (keyLiquidityQueuedValue !== null) {
      applyKeyLiquidity(keyLiquidityQueuedValue, { persist: false })
    }
  }
  if (typeof requestAnimationFrame === 'function') {
    if (!keyLiquidityRafId) {
      keyLiquidityRafId = requestAnimationFrame(applyPreview)
    }
  } else {
    applyPreview()
  }

  if (keyLiquidityPersistTimer) clearTimeout(keyLiquidityPersistTimer)
  keyLiquidityPersistTimer = setTimeout(() => {
    keyLiquidityPersistTimer = null
    flushPendingKeyLiquidity()
  }, 180)
}

const onKeyLiquidityChange = (event) => {
  if (isReducedTransparencyLocked.value) return
  const raw = event?.target?.value
  cancelKeyLiquidityTimers()
  keyLiquidityQueuedValue = null
  pendingKeyLiquidity.value = null
  applyKeyLiquidity(raw, { persist: true })
}
const onSelectTheme = (nextTheme) => {
  if (typeof themeStore.setTheme === 'function') {
    themeStore.setTheme(nextTheme)
  } else if (typeof themeStore.set === 'function') {
    themeStore.set(nextTheme)
  }
}

const appLockSettingsOpening = ref(false)
const appLockSettingsError = ref('')
const openAppLockSettings = async () => {
  if (!isDesktopEnv.value || appLockSettingsOpening.value) return
  appLockSettingsError.value = ''
  appLockSettingsOpening.value = true
  try {
    await window.wechatDesktop.openAppLockSettings()
  } catch (error) {
    appLockSettingsError.value = error.message
  } finally {
    appLockSettingsOpening.value = false
  }
}
const desktopDefaultToChatWhenData = ref(true)

const snsUseCache = ref(true)

const desktopAutoLaunch = ref(false)
const desktopAutoLaunchLoading = ref(false)
const desktopAutoLaunchError = ref('')

const desktopSilentStart = ref(false)
const desktopSilentStartLoading = ref(false)
const desktopSilentStartError = ref('')

const desktopPreventSleep = ref(false)
const desktopPowerSaveLoading = ref(false)
const desktopPowerSaveError = ref('')
const desktopPowerSaveStatus = ref({
  enabled: false,
  holding: false,
  blockerCount: 0,
  state: 'disabled',
  reasons: [],
  activeTasks: [],
  summary: '未开启：默认允许系统按电源计划自动休眠',
  lastCheckedAt: null,
  lastError: '',
})
let removeDesktopPowerSaveStatusListener = null

const desktopPowerSaveBadgeLabel = computed(() => {
  const s = desktopPowerSaveStatus.value
  if (!desktopPreventSleep.value || s.state === 'disabled') return '未开启'
  if (s.holding || s.state === 'active') return '保活中'
  if (s.state === 'locked') return '锁定已释放'
  if (s.state === 'backend_stopped') return '后端未运行'
  if (s.state === 'error') return '检测异常'
  return '已开启 · 待机'
})

const desktopPowerSaveBadgeClass = computed(() => {
  const s = desktopPowerSaveStatus.value
  if (!desktopPreventSleep.value || s.state === 'disabled') return 'settings-badge-muted'
  if (s.holding || s.state === 'active') return 'settings-accent-badge'
  if (s.state === 'locked' || s.state === 'backend_stopped') return 'bg-amber-100 text-amber-800'
  if (s.state === 'error') return 'bg-red-100 text-red-700'
  return 'settings-badge-muted'
})

const desktopPowerSaveStatusBoxClass = computed(() => {
  if (!isDesktopEnv.value) return 'border-amber-200 bg-amber-50/70'
  const s = desktopPowerSaveStatus.value
  if (s.holding || s.state === 'active') return 'settings-accent-box'
  if (s.state === 'error') return 'border-red-200 bg-red-50/60'
  return 'settings-material-status'
})

const desktopCloseBehavior = ref('tray')
const desktopCloseBehaviorLoading = ref(false)
const desktopCloseBehaviorError = ref('')

const desktopGlobalHotkey = ref('')
const desktopGlobalHotkeyLoading = ref(false)
const desktopGlobalHotkeyError = ref('')
const desktopHotkeyRecording = ref(false)
let removeDesktopSettingsChangedListener = null

const desktopBackendPortInput = ref('')
const desktopBackendPortLoading = ref(false)
const desktopBackendPortApplying = ref(false)
const desktopBackendPortError = ref('')
const desktopBackendPortDefault = ref(10392)

const desktopOutputDir = ref('')
const desktopOutputDirDefault = ref('')
const desktopOutputDirInput = ref('')
const desktopOutputDirPending = ref('')
const desktopOutputDirLoading = ref(false)
const desktopOutputDirApplying = ref(false)
const desktopOutputDirError = ref('')
const desktopOutputDirMessage = ref('')
const desktopOutputDirIsDefault = ref(true)
const desktopOutputDirCanChange = ref(true)
const desktopOutputDirUnavailableReason = ref('')
const desktopOutputDirProgress = ref(null)
let removeDesktopOutputDirProgressListener = null
const desktopOutputDirText = computed(() => {
  if (!isDesktopEnv.value) return '仅桌面端可用'
  const v = String(desktopOutputDir.value || '').trim()
  return v || '—'
})
const desktopOutputDirDefaultText = computed(() => {
  if (!isDesktopEnv.value) return '仅桌面端可用'
  const v = String(desktopOutputDirDefault.value || '').trim()
  return v || '—'
})
const desktopOutputDirPendingText = computed(() => {
  const v = String(desktopOutputDirPending.value || '').trim()
  return v || ''
})
const desktopOutputDirProgressPercent = computed(() => {
  const n = Number(desktopOutputDirProgress.value?.percent || 0)
  if (!Number.isFinite(n) || n < 0) return 0
  return Math.max(0, Math.min(100, Math.round(n)))
})
const desktopOutputDirProgressPercentText = computed(() => `${desktopOutputDirProgressPercent.value}%`)
const desktopOutputDirProgressText = computed(() => {
  const text = String(desktopOutputDirProgress.value?.message || '').trim()
  return text || '正在迁移 output 目录'
})
const desktopOutputDirProgressIndeterminate = computed(() => {
  const stage = String(desktopOutputDirProgress.value?.stage || '').trim()
  return stage === 'preparing' || stage === 'scanning' || stage === 'rolling-back' || stage === 'restarting'
})
const desktopOutputDirProgressBarWidth = computed(() => {
  if (!desktopOutputDirProgress.value) return '0%'
  if (desktopOutputDirProgressIndeterminate.value) return '28%'
  return `${Math.max(6, desktopOutputDirProgressPercent.value)}%`
})
const desktopOutputDirProgressDetail = computed(() => {
  const progress = desktopOutputDirProgress.value
  if (!progress) return ''

  const parts = []
  const bytesTotal = Number(progress.bytesTotal || 0)
  const bytesTransferred = Number(progress.bytesTransferred || 0)
  const itemsTotal = Number(progress.itemsTotal || 0)
  const itemsTransferred = Number(progress.itemsTransferred || 0)

  if (bytesTotal > 0) {
    parts.push(`${formatBytes(bytesTransferred)} / ${formatBytes(bytesTotal)}`)
  } else if (itemsTotal > 0) {
    parts.push(`${Math.min(itemsTransferred, itemsTotal)} / ${itemsTotal} 项`)
  }

  const currentFile = String(progress.currentFile || '').trim()
  if (currentFile) {
    parts.push(currentFile)
  }

  return parts.join(' · ')
})
const desktopOutputDirControlsDisabled = computed(() => (
  !isDesktopEnv.value || !desktopOutputDirCanChange.value || desktopOutputDirLoading.value || desktopOutputDirApplying.value
))

const desktopLogFilePath = ref('')
const desktopLogFileLoading = ref(false)
const desktopLogFileOpening = ref(false)
const desktopLogFileError = ref('')
const desktopLogFileText = computed(() => {
  const v = String(desktopLogFilePath.value || '').trim()
  return v || '—'
})

// 数据库与图片密钥（展示 + 复制）
const chatAccountsStore = useChatAccountsStore()
const { accounts: keyAccounts, selectedAccount: keySelectedAccount } = storeToRefs(chatAccountsStore)
const keysAccount = ref('')
const keysLoading = ref(false)
const keysError = ref('')
const keysLoaded = ref(false)
const dbKey = ref('')
const imageXorKey = ref('')
const imageAesKey = ref('')
const imageKeyVerified = ref(false)

const keyAccountOptions = computed(() => {
  const list = Array.isArray(keyAccounts.value) ? keyAccounts.value : []
  return list.map((v) => String(v || '').trim()).filter(Boolean)
})

const privacyStore = usePrivacyStore()
privacyStore?.init?.()
const {
  privacyMode,
  whitelistCorrupt,
  whitelistError,
  getWhitelistEntries,
  isContactWhitelisted,
  addWhitelistContact,
  removeWhitelistContact,
  toggleWhitelistContact,
  clearWhitelist,
  resetCorruptWhitelist,
} = usePrivacyText()
const {
  quoteLayout,
  quoteLayoutCorrupt,
  quoteLayoutError,
  setQuoteLayout,
  resetCorruptQuoteLayout,
} = useQuoteLayout()

const solitaireActionError = ref('')
const solitaireThresholdDraft = ref(solitaireLineThreshold.value)
watch([solitaireLineThreshold, () => props.open], ([value]) => {
  solitaireThresholdDraft.value = value
  solitaireActionError.value = ''
})
const onSolitaireThresholdChange = value => {
  try {
    setSolitaireThreshold(value)
    solitaireThresholdDraft.value = solitaireLineThreshold.value
    solitaireActionError.value = ''
  } catch (error) {
    solitaireActionError.value = `未保存接龙折叠行数：${error.message}`
  }
}

const quoteLayoutActionError = ref('')
const privacyWhitelistSelection = ref('')
const privacyWhitelistAccount = computed(() => {
  const accounts = keyAccountOptions.value
  if (accounts.includes(privacyWhitelistSelection.value)) return privacyWhitelistSelection.value
  if (accounts.includes(keySelectedAccount.value)) return keySelectedAccount.value
  return accounts[0] || ''
})
const privacyWhitelistManualInput = ref('')
const privacyWhitelistActionError = ref('')
const privacySessionFilter = ref('')
const privacySessions = ref([])
const privacySessionsLoading = ref(false)
const privacySessionsError = ref('')
let privacySessionsController

const currentWhitelistEntries = computed(() => privacyWhitelistAccount.value ? getWhitelistEntries(privacyWhitelistAccount.value) : [])

const filteredPrivacySessions = computed(() => {
  const keyword = String(privacySessionFilter.value || '').trim().toLowerCase()
  const list = Array.isArray(privacySessions.value) ? privacySessions.value : []
  if (!keyword) return list.slice(0, 80)
  return list
    .filter((item) => {
      const hay = `${item.displayName || ''} ${item.username || ''}`.toLowerCase()
      return hay.includes(keyword)
    })
    .slice(0, 80)
})

const togglePrivacyBlurMode = () => {
  if (typeof privacyStore?.set === 'function') {
    privacyStore.set(!privacyMode.value)
  } else {
    privacyMode.value = !privacyMode.value
  }
}

const onSelectQuoteLayout = (nextLayout) => {
  quoteLayoutActionError.value = ''
  try {
    setQuoteLayout(nextLayout)
  } catch (error) {
    quoteLayoutActionError.value = error?.message || '保存引用消息样式设置失败'
  }
}

const onResetCorruptQuoteLayout = () => {
  quoteLayoutActionError.value = ''
  try {
    resetCorruptQuoteLayout()
  } catch (error) {
    quoteLayoutActionError.value = error?.message || '重置引用消息样式设置失败'
  }
}

const refreshPrivacyWhitelistSessions = async () => {
  const account = privacyWhitelistAccount.value
  privacySessionsController?.abort()
  const controller = new AbortController()
  privacySessionsController = controller
  privacySessionsLoading.value = true
  privacySessionsError.value = ''
  try {
    const resp = await api.listChatSessions({ account, limit: 200, signal: controller.signal })
    if (controller.signal.aborted) return
    if (resp?.status !== 'success' || resp.account !== account || !Array.isArray(resp.sessions)) {
      throw new Error('会话列表响应无效，请检查当前账号后刷新')
    }
    privacySessions.value = resp.sessions.map(item => {
      if (typeof item?.username !== 'string' || !item.username.trim() || typeof item.name !== 'string') {
        throw new Error('会话列表响应无效：缺少联系人标识或名称')
      }
      return { username: item.username.trim(), displayName: item.name.trim() || item.username }
    })
  } catch (error) {
    if (controller.signal.aborted) return
    privacySessions.value = []
    privacySessionsError.value = error?.message || '读取会话列表失败'
  } finally {
    if (!controller.signal.aborted) privacySessionsLoading.value = false
  }
}

watch([() => props.open, privacyWhitelistAccount, () => isSectionActive('chat-display')], ([open, account, sectionActive]) => {
  privacySessionsController?.abort()
  privacySessionsLoading.value = false
  privacySessions.value = []
  privacySessionsError.value = ''
  privacyWhitelistManualInput.value = ''
  privacySessionFilter.value = ''
  privacyWhitelistActionError.value = ''
  if (process.client && open && account && sectionActive) void refreshPrivacyWhitelistSessions()
}, { immediate: true, flush: 'sync' })

const onAddManualWhitelistContact = () => {
  privacyWhitelistActionError.value = ''
  const raw = String(privacyWhitelistManualInput.value || '').trim()
  try {
    const matched = privacySessions.value.find(
      (item) => item.username.toLowerCase() === raw.toLowerCase()
    )
    addWhitelistContact(
      matched ? { username: matched.username, displayName: matched.displayName } : raw,
      privacyWhitelistAccount.value
    )
    privacyWhitelistManualInput.value = ''
  } catch (error) {
    privacyWhitelistActionError.value = error?.message || '添加白名单联系人失败'
  }
}

const onRemoveWhitelistContact = (username) => {
  privacyWhitelistActionError.value = ''
  try {
    removeWhitelistContact(username, privacyWhitelistAccount.value)
  } catch (error) {
    privacyWhitelistActionError.value = error?.message || '移除白名单联系人失败'
  }
}

const onToggleWhitelistSession = (session) => {
  privacyWhitelistActionError.value = ''
  try {
    toggleWhitelistContact(
      { username: session.username, displayName: session.displayName },
      privacyWhitelistAccount.value
    )
  } catch (error) {
    privacyWhitelistActionError.value = error?.message || '更新白名单失败'
  }
}

const onClearPrivacyWhitelist = () => {
  privacyWhitelistActionError.value = ''
  try {
    clearWhitelist(privacyWhitelistAccount.value)
  } catch (error) {
    privacyWhitelistActionError.value = error?.message || '清空白名单失败'
  }
}

const onResetCorruptWhitelist = () => {
  privacyWhitelistActionError.value = ''
  try {
    resetCorruptWhitelist()
  } catch (error) {
    privacyWhitelistActionError.value = error?.message || '重置白名单配置失败'
  }
}

const keyRows = computed(() => [
  {
    key: 'db-key',
    label: '数据库密钥',
    hint: '解密微信数据库（SQLCipher）用的密钥。',
    value: dbKey.value,
    verified: false,
  },
  {
    key: 'image-xor-key',
    label: '图片 XOR 密钥',
    hint: '解密 .dat 图片第一层的单字节异或值。',
    value: imageXorKey.value,
    verified: false,
  },
  {
    key: 'image-aes-key',
    label: '图片 AES 密钥',
    hint: '解密 .dat 图片第二层的 AES 密钥。',
    value: imageAesKey.value,
    verified: imageKeyVerified.value && !!imageAesKey.value,
  },
])

const voiceStatusLoading = ref(false)
const voiceDeviceBusy = ref(false)
const voiceDeviceError = ref('')
const voiceDevicePreference = ref('cpu')
const voiceDeviceSource = ref('default')
const voiceActiveDevice = ref('')
const voiceModel = ref('zipformer-small-ctc-int8')
const voiceModels = ref([])
const voiceSupportedDevices = ref(['cpu', 'cuda'])
const voiceModelSource = ref('default')
const voiceModelAction = ref({ id: '', type: '' })
const voiceModelDeletePendingIds = ref([])
const voiceModelError = ref('')
const voiceModelMessage = ref('')
const voiceModelMigrationMessage = ref('')
const voiceTranscriptDeleteBusy = ref(false)
const voiceTranscriptDeleteError = ref('')
const voiceTranscriptDeleteMessage = ref('')
const voiceTranscriptDeleteWarning = ref('')
const voiceStatusReason = ref('')
const voiceCuda = ref(null)
const voiceFallbackReason = ref('')
let voiceModelDownloadTimer = null
const voiceModelDownloadGenerations = new Map()
const voiceModelDownloadStartPromises = new Map()
const voiceDeviceLocked = computed(() => voiceDeviceSource.value === 'env')
const voiceModelLocked = computed(() => voiceModelSource.value === 'env')
const voiceCudaAvailable = computed(() => !!voiceCuda.value?.available)
const voiceCudaReason = computed(() => String(voiceCuda.value?.reason || '').trim())
const voiceModelText = computed(() => voiceModels.value.find(model => model.id === voiceModel.value)?.name || voiceModel.value || 'zipformer-small-ctc-int8')
const voiceDeviceLabel = computed(() => voiceDevicePreference.value === 'cuda' ? 'NVIDIA GPU' : 'CPU')
const voiceCudaDeviceLabels = computed(() => {
  const devices = Array.isArray(voiceCuda.value?.devices) ? voiceCuda.value.devices : []
  return devices.map((item) => String(item?.name || '').trim()).filter(Boolean)
})
const voiceActiveDeviceLabel = computed(() => {
  if (voiceActiveDevice.value === 'cuda') return voiceCudaDeviceLabels.value.join('、') || 'NVIDIA GPU'
  if (voiceActiveDevice.value === 'cpu') return 'CPU'
  return '尚未运行'
})

const mcpLanAccessEnabled = ref(false)
const mcpLanAccessLoading = ref(false)
const mcpLanAccessError = ref('')
const mcpLanAccessMessage = ref('')
const mcpToken = ref('')
const mcpTokenLoading = ref(false)
const mcpTokenError = ref('')
const mcpLegacyTokenActive = ref(true)
const mcpLegacySharedTokenStatus = ref('active_legacy')
const mcpClientScopesRef = ref(null)
const mcpSkillBundleText = ref('')
const mcpSkillBundleLoading = ref(false)
const mcpSkillBundleError = ref('')
const mcpCopiedKey = ref('')
const mcpAccessHost = ref('')
const mcpAccessEndpoint = ref('')
let mcpCopiedTimer = null

const mcpPortText = computed(() => {
  const n = Number(String(desktopBackendPortInput.value || '').trim())
  if (Number.isInteger(n) && n >= 1 && n <= 65535) return String(n)
  return '10392'
})

const mcpLocalEndpoint = computed(() => `http://127.0.0.1:${mcpPortText.value}/mcp`)

const mcpEndpoint = computed(() => {
  const reported = String(mcpAccessEndpoint.value || '').trim()
  if (/^https?:\/\//i.test(reported)) return reported
  const reportedHost = String(mcpAccessHost.value || '').trim()
  if (reportedHost) return `http://${reportedHost}:${mcpPortText.value}/mcp`
  if (!process.client || typeof window === 'undefined') return `http://127.0.0.1:${mcpPortText.value}/mcp`
  const apiBase = useApiBase()
  if (/^https?:\/\//i.test(apiBase)) {
    try {
      const u = new URL(apiBase)
      return `${u.origin}/mcp`
    } catch {}
  }
  const protocol = window.location?.protocol === 'https:' ? 'https:' : 'http:'
  const host = String(window.location?.hostname || '127.0.0.1').trim() || '127.0.0.1'
  return `${protocol}//${host}:${mcpPortText.value}/mcp`
})

const applyMcpAccessInfo = (resp) => {
  if (!resp || typeof resp !== 'object') return
  const accessHost = String(resp.accessHost || resp.access_host || '').trim()
  const endpoint = String(resp.mcpEndpoint || resp.mcp_endpoint || '').trim()
  if (accessHost) mcpAccessHost.value = accessHost
  if (/^https?:\/\//i.test(endpoint)) mcpAccessEndpoint.value = endpoint
}

const mcpSkillFallback = [
  '# xwechat MCP Copilot',
  '',
  'Use xwechat MCP like an investigator: start broad, resolve fuzzy targets, then fetch only the context needed to answer.',
  '',
  'Core rules:',
  '1. Start with initialize and tools/list.',
  '2. Prefer compact mobile facade tools before low-level tools.',
  '3. Keep limits small, page results, and expand only when needed.',
  '4. Use returned URLs for media and exports instead of inlining binary content.',
].join('\n')
const mcpAiPrompt = computed(() => [
  '你现在可以通过 xwechat MCP 访问本机微信数据。',
  `MCP endpoint: ${mcpEndpoint.value}`,
  `Authorization: Bearer ${mcpLegacyTokenActive.value ? (mcpToken.value || '<MCP_TOKEN>') : '<CLIENT_BEARER_TOKEN>'}`,
  '',
  '接入要求：',
  '1. 使用 JSON-RPC 2.0 POST 到 MCP endpoint，Content-Type 为 application/json，并带上 Authorization Bearer token。',
  '2. 先调用 initialize，再用 tools/list 分页读取工具 schema。',
  '3. 工具调用使用 tools/call，优先读取 result.structuredContent。',
  '4. 不要一次性请求大结果；按下方 skill 的分页和上下文预算逐步扩展。',
  '5. 媒体、导出和 SSE 进度按返回 URL 在 App 侧加载，不要让模型内联二进制内容。',
].join('\n'))
const mcpSkillText = computed(() => mcpSkillBundleText.value || mcpSkillFallback)
const mcpTokenText = computed(() => {
  if (!mcpLegacyTokenActive.value) {
    if (mcpLegacySharedTokenStatus.value === 'migrated') return '旧共享凭据已迁移并失效，请在上方客户端授权中使用独立客户端 Token。'
    if (mcpLegacySharedTokenStatus.value === 'disabled') return '旧共享凭据已停用，请在上方客户端授权中使用独立客户端 Token。'
    return '已启用客户端独立授权，旧共享凭据已在 /mcp 停用。'
  }
  return mcpToken.value || '加载中...'
})

const switchTrackClass = (enabled, disabled = false) => {
  if (disabled) return enabled ? 'settings-switch--on opacity-50 cursor-not-allowed' : 'settings-switch--off opacity-50 cursor-not-allowed'
  return enabled ? 'settings-switch--on hover:brightness-95' : 'settings-switch--off hover:brightness-95'
}

const applyDesktopOutputDirProgress = (progress) => {
  if (!progress || progress.active === false) {
    desktopOutputDirProgress.value = null
    return
  }
  desktopOutputDirProgress.value = { ...progress }
}

const refreshDesktopOutputDirProgress = async () => {
  if (!process.client || typeof window === 'undefined') return
  if (!window.wechatDesktop?.getOutputDirChangeProgress) return
  try {
    const progress = await window.wechatDesktop.getOutputDirChangeProgress()
    applyDesktopOutputDirProgress(progress)
  } catch (error) {
    console.warn('[settings] 读取数据目录迁移进度失败:', error)
  }
}

const sectionElements = computed(() => [
  { key: 'appearance', el: appearanceSectionRef.value },
  { key: 'desktop', el: desktopSectionRef.value },
  { key: 'advanced', el: advancedSectionRef.value },
  { key: 'notifications', el: notificationsSectionRef.value },
  { key: 'storage', el: storageSectionRef.value },
  { key: 'data-backup', el: backupSectionRef.value },
  { key: 'ai', el: aiSectionRef.value },
  { key: 'voice', el: voiceSectionRef.value },
  { key: 'mcp', el: mcpSectionRef.value },
  { key: 'keys', el: keysSectionRef.value },
  { key: 'chat-display', el: chatDisplaySectionRef.value },
  { key: 'app-lock', el: appLockSectionRef.value },
  { key: 'diagnostics', el: diagnosticsSectionRef.value },
  { key: 'sns', el: snsSectionRef.value },
])

// 平滑滚动经过磁盘占用时会触发加载，改变后续栏目的位置。
let stopSectionFollow = null
let contentScrollRafId = 0
let settledSectionTimer = null
const clearSettledSectionTimer = () => {
  if (settledSectionTimer) {
    clearTimeout(settledSectionTimer)
    settledSectionTimer = null
  }
}
const scheduleSettledSectionSync = () => {
  clearSettledSectionTimer()
  settledSectionTimer = setTimeout(() => {
    settledSectionTimer = null
    if (settledSection.value !== activeSection.value) {
      settledSection.value = activeSection.value
    }
  }, 260)
}
const cancelContentScrollRaf = () => {
  if (!contentScrollRafId) return
  if (typeof cancelAnimationFrame === 'function') cancelAnimationFrame(contentScrollRafId)
  contentScrollRafId = 0
}
const focusSection = (key, followReply = false, subAnchorSelector = '') => {
  cancelContentScrollRaf()
  clearSettledSectionTimer()
  stopSectionFollow?.()
  activateSection(key)
  const scrollHost = contentScrollRef.value
  const target = sectionElements.value.find(item => item.key === key)?.el
  activeSection.value = key
  settledSection.value = key
  if (!scrollHost || !target) return

  const targetSelector = subAnchorSelector || (followReply ? '[data-reply-notice]' : '')
  let focused = null
  let mutationObserver = null
  const align = () => {
    // Async section children (e.g. AiSettings / AutoReplySettings) may not have mounted the
    // sub-anchor yet; scroll the section into view immediately so content-visibility renders it,
    // then refine alignment once the sub-anchor appears.
    const subAnchor = targetSelector ? target.querySelector(targetSelector) : null
    const anchor = subAnchor || target
    if (!anchor) return
    if (subAnchor && mutationObserver) {
      mutationObserver.disconnect()
      mutationObserver = null
    }
    if (focused !== anchor) {
      anchor.tabIndex = -1
      anchor.focus({ preventScroll: true })
      focused = anchor
    }
    const targetTop = scrollHost.scrollTop + anchor.getBoundingClientRect().top - scrollHost.getBoundingClientRect().top
    scrollHost.scrollTo({ top: Math.max(0, targetTop - 10), behavior: 'auto' })
  }
  align()
  const userEvents = ['wheel', 'touchstart', 'pointerdown', 'keydown']
  const resizeObserver = typeof ResizeObserver === 'function' ? new ResizeObserver(align) : null
  if (targetSelector && !target.querySelector(targetSelector) && typeof MutationObserver === 'function') {
    mutationObserver = new MutationObserver(() => {
      if (target.querySelector(targetSelector)) align()
    })
    mutationObserver.observe(target, { childList: true, subtree: true })
  }
  if (!resizeObserver && !mutationObserver) return
  const stop = () => {
    resizeObserver?.disconnect()
    mutationObserver?.disconnect()
    mutationObserver = null
    for (const name of userEvents) scrollHost.removeEventListener(name, stop)
    stopSectionFollow = null
  }
  for (const name of userEvents) scrollHost.addEventListener(name, stop, { passive: true })
  if (resizeObserver) {
    for (const section of sectionElements.value) if (section.el) resizeObserver.observe(section.el)
  }
  stopSectionFollow = stop
}

const scrollToFocusTarget = () => {
  const focusTarget = String(props.focusTarget || '').trim()
  if (focusTarget === 'local-acceleration') {
    focusSection('advanced')
    openLocalAcceleration()
    return
  }
  const sectionKey = resolveFocusTargetSection(focusTarget)
  if (!sectionKey) {
    stopSectionFollow?.()
    updateActiveSectionFromScroll({ immediate: true })
    return
  }
  if (focusTarget === 'voice') return focusSection('voice')
  if (focusTarget === 'quote-layout') return focusSection('appearance', false, '[data-testid="quote-layout-setting"]')
  if (focusTarget === 'auto-reply') return focusSection('ai', !!props.replyTarget)
  if (focusTarget === 'network-diagnostics') return focusSection('ai', false, '[data-testid="ai-network-diagnostics"]')
  return focusSection(sectionKey)
}

const updateActiveSectionFromScroll = ({ immediate = false } = {}) => {
  if (stopSectionFollow) return
  const scrollHost = contentScrollRef.value
  if (!scrollHost) return
  if (scrollHost.scrollTop <= 0) {
    if (activeSection.value !== settingNavItems[0].key) activeSection.value = settingNavItems[0].key
    if (immediate) {
      clearSettledSectionTimer()
      settledSection.value = activeSection.value
    } else {
      scheduleSettledSectionSync()
    }
    return
  }
  const hostTop = scrollHost.getBoundingClientRect().top
  let current = settingNavItems[0].key
  for (const section of sectionElements.value) {
    if (!section.el) continue
    if (section.el.getBoundingClientRect().top - hostTop <= 120) current = section.key
    else break
  }
  if (activeSection.value !== current) activeSection.value = current
  if (immediate) {
    clearSettledSectionTimer()
    settledSection.value = activeSection.value
  } else {
    scheduleSettledSectionSync()
  }
}

const onContentScroll = () => {
  if (stopSectionFollow) return
  clearSettledSectionTimer()
  if (typeof requestAnimationFrame !== 'function') {
    updateActiveSectionFromScroll()
    return
  }
  if (contentScrollRafId) return
  contentScrollRafId = requestAnimationFrame(() => {
    contentScrollRafId = 0
    updateActiveSectionFromScroll()
  })
}

const handleClose = () => {
  emit('close')
}

const onEscKeydown = (event) => {
  if (!props.open || event?.key !== 'Escape' || event.defaultPrevented || isImeComposing(event)) return
  if (hasBlockingModal(SETTINGS_SUB_MODAL_SELECTOR)) return
  event.preventDefault()
  event.stopPropagation()
  if (desktopHotkeyRecording.value) {
    desktopHotkeyRecording.value = false
    return
  }
  handleClose()
}

const fetchAdminEndpoint = async (url, options = {}) => {
  const apiBase = useApiBase()
  try {
    return await $fetch(url, {
      baseURL: apiBase,
      ...options,
    })
  } catch (e) {
    await reportServerErrorFromError(e, {
      method: options?.method || 'GET',
      requestUrl: url,
      source: 'SettingsDialog',
      apiBase,
    })
    throw e
  }
}

const waitForBackendHealth = async (timeoutMs = 30_000) => {
  if (!process.client || typeof window === 'undefined') return
  const apiBase = useApiBase()
  const healthUrl = `${String(apiBase || '').replace(/\/api\/?$/, '')}/api/health`
  const startedAt = Date.now()
  while (true) {
    try {
      const r = await fetch(healthUrl, { method: 'GET' })
      if (r && r.status < 500) return
    } catch {}
    if (Date.now() - startedAt > timeoutMs) throw new Error(`后端启动超时：${healthUrl}`)
    await new Promise((resolve) => setTimeout(resolve, 400))
  }
}

const normalizeVoiceModelDownloadPercent = (value) => {
  const percent = Number(value)
  return Number.isFinite(percent) ? Math.max(0, Math.min(100, Math.round(percent))) : 0
}

const normalizeVoiceModelDownloadBytes = (value) => {
  const bytes = Number(value)
  return Number.isFinite(bytes) ? Math.max(0, bytes) : 0
}

const isVoiceModelDeletePending = (modelId) => voiceModelDeletePendingIds.value.includes(String(modelId || '').trim())

const setVoiceModelDeletePending = (modelId, pending) => {
  const id = String(modelId || '').trim()
  if (!id) return
  const ids = new Set(voiceModelDeletePendingIds.value)
  if (pending) ids.add(id)
  else ids.delete(id)
  voiceModelDeletePendingIds.value = [...ids]
}

const voiceModelDownloadGeneration = (modelId) => voiceModelDownloadGenerations.get(String(modelId || '').trim()) || 0

const invalidateVoiceModelDownload = (modelId) => {
  const id = String(modelId || '').trim()
  const generation = voiceModelDownloadGeneration(id) + 1
  voiceModelDownloadGenerations.set(id, generation)
  return generation
}

const canDeleteVoiceModel = (model) => !!model?.id && (
  model.deletable
  || isVoiceModelDownloading(model)
  || isVoiceModelActionBusy(model.id, 'download')
  || isVoiceModelDeletePending(model.id)
)

const applyVoiceTranscriptionStatus = (status) => {
  if (!status || typeof status !== 'object') return
  const requestedDevice = String(status.requestedDevice || status.device || 'cpu').trim().toLowerCase()
  voiceDevicePreference.value = requestedDevice === 'cuda' ? 'cuda' : 'cpu'
  voiceDeviceSource.value = String(status.deviceSource || 'default').trim() || 'default'
  voiceActiveDevice.value = String(status.activeDevice || '').trim().toLowerCase()
  voiceSupportedDevices.value = Array.isArray(status.supportedDevices) ? status.supportedDevices : ['cpu', 'cuda']
  voiceModelMigrationMessage.value = String(status.modelMigrationMessage || '')
  voiceModel.value = String(status.model || 'zipformer-small-ctc-int8').trim() || 'zipformer-small-ctc-int8'
  voiceModelSource.value = String(status.modelSettingSource || 'default').trim() || 'default'
  voiceModels.value = (Array.isArray(status.models) ? status.models : []).map((item) => {
    const id = String(item?.id || '').trim()
    const deleting = isVoiceModelDeletePending(id)
    const downloaded = !deleting && item?.downloaded === true
    let downloadStatus = String(item?.downloadStatus || 'idle').trim().toLowerCase()
    if (deleting) downloadStatus = 'idle'
    // A completed job describes the last download attempt, not the current files.
    if ((!downloaded && downloadStatus === 'done') || (downloaded && downloadStatus === 'error')) {
      downloadStatus = 'idle'
    }
    return {
      id,
      name: String(item?.name || id).trim() || id,
      size: String(item?.size || '大小未知').trim(),
      speed: String(item?.speed || '速度未知').trim(),
      quality: String(item?.quality || '质量未知').trim(),
      description: String(item?.description || '').trim(),
      recommended: item?.recommended === true,
      runtimeAvailable: item?.runtimeAvailable !== false,
      runtimeReason: String(item?.runtimeReason || '缺少运行组件，请更新应用或选择其他模型。'),
      selected: item?.selected === true || id === voiceModel.value,
      downloaded,
      downloadable: item?.downloadable !== false,
      managed: item?.managed === true,
      deletable: item?.deletable !== false,
      source: String(item?.source || '').trim(),
      reason: String(item?.reason || '').trim(),
      downloadStatus,
      downloadError: downloadStatus === 'error' ? String(item?.downloadError || '').trim() : '',
      downloadJobId: ['queued', 'running'].includes(downloadStatus)
        ? String(item?.downloadJobId || '').trim()
        : '',
      downloadPercent: normalizeVoiceModelDownloadPercent(item?.downloadPercent),
      downloadedBytes: normalizeVoiceModelDownloadBytes(item?.downloadedBytes),
      totalBytes: normalizeVoiceModelDownloadBytes(item?.totalBytes),
      downloadStage: String(item?.downloadStage || '').trim(),
    }
  }).filter((item) => item.id)
  voiceStatusReason.value = String(status.reason || '').trim()
  voiceCuda.value = status.cuda && typeof status.cuda === 'object' ? status.cuda : null
  voiceFallbackReason.value = String(status.fallbackReason || '').trim()
  scheduleVoiceModelDownloadPolling()
}

const isVoiceModelDownloading = (model) => ['queued', 'running'].includes(String(model?.downloadStatus || '').toLowerCase())

const voiceModelDownloadPercent = (model) => normalizeVoiceModelDownloadPercent(model?.downloadPercent)

const voiceModelDownloadStageText = (model) => {
  if (String(model?.downloadStatus || '').toLowerCase() === 'queued') return '等待下载'
  const stage = String(model?.downloadStage || '').trim().toLowerCase()
  if (/prepar|metadata|resolv/.test(stage)) return '准备下载'
  if (/final|install|validat|verify/.test(stage)) return '正在校验模型'
  return '正在下载'
}

const voiceModelDownloadProgressText = (model) => {
  const percent = voiceModelDownloadPercent(model)
  const downloadedBytes = normalizeVoiceModelDownloadBytes(model?.downloadedBytes)
  const totalBytes = normalizeVoiceModelDownloadBytes(model?.totalBytes)
  if (totalBytes > 0) return `${percent}% · ${formatBytes(downloadedBytes)} / ${formatBytes(totalBytes)}`
  if (downloadedBytes > 0) return `${formatBytes(downloadedBytes)} 已下载`
  return voiceModelDownloadStageText(model)
}

const voiceModelDownloadButtonText = (model) => {
  if (isVoiceModelDownloading(model)) {
    const stage = voiceModelDownloadStageText(model)
    return normalizeVoiceModelDownloadBytes(model?.totalBytes) > 0
      ? `${stage} ${voiceModelDownloadPercent(model)}%`
      : stage
  }
  if (isVoiceModelActionBusy(model?.id, 'download')) return '准备下载...'
  return '下载'
}

const isVoiceModelActionBusy = (modelId, type = '') => {
  const action = voiceModelAction.value
  if (!type) return !!action.id
  return action.id === String(modelId || '') && action.type === type
}

const voiceModelStateText = (model) => {
  const status = String(model?.downloadStatus || '').toLowerCase()
  if (status === 'queued') return '等待下载'
  if (status === 'running') return `正在下载 ${voiceModelDownloadPercent(model)}%`
  if (model?.downloaded) return model?.source === 'external-cache' ? '共享缓存' : '已下载'
  if (status === 'error') return '下载失败'
  return model?.downloadable ? '未下载' : '不可用'
}

const voiceModelStateClass = (model) => {
  const status = String(model?.downloadStatus || '').toLowerCase()
  if (isVoiceModelDownloading(model) || model?.downloaded) return 'text-[var(--app-accent)]'
  if (status === 'error') return 'text-[var(--danger-color)]'
  return 'text-[var(--app-text-muted)]'
}

const updateVoiceModelDownload = (modelId, job) => {
  const id = String(modelId || '').trim()
  if (isVoiceModelDeletePending(id)) return
  const status = String(job?.status || 'idle').trim().toLowerCase()
  const active = ['queued', 'running'].includes(status)
  voiceModels.value = voiceModels.value.map((model) => model.id === id
    ? {
        ...model,
        downloadStatus: status,
        downloadError: String(job?.error || '').trim(),
        downloadJobId: active ? String(job?.jobId || model.downloadJobId || '').trim() : '',
        downloadPercent: normalizeVoiceModelDownloadPercent(job?.percent),
        downloadedBytes: normalizeVoiceModelDownloadBytes(job?.downloadedBytes),
        totalBytes: normalizeVoiceModelDownloadBytes(job?.totalBytes),
        downloadStage: String(job?.stage || '').trim(),
      }
    : model)
}

const clearVoiceModelDownloadState = (modelId) => {
  const id = String(modelId || '').trim()
  voiceModels.value = voiceModels.value.map((model) => model.id === id
    ? {
        ...model,
        downloaded: false,
        downloadStatus: 'idle',
        downloadError: '',
        downloadJobId: '',
        downloadPercent: 0,
        downloadedBytes: 0,
        totalBytes: 0,
        downloadStage: '',
      }
    : model)
}

const clearVoiceModelDownloadPolling = () => {
  if (!voiceModelDownloadTimer) return
  clearTimeout(voiceModelDownloadTimer)
  voiceModelDownloadTimer = null
}

const pollVoiceModelDownloads = async () => {
  const active = voiceModels.value.filter((model) => (
    isVoiceModelDownloading(model)
    && model.downloadJobId
    && !isVoiceModelDeletePending(model.id)
  ))
  if (!active.length) return

  let terminalJobSeen = false
  await Promise.all(active.map(async (model) => {
    const generation = voiceModelDownloadGeneration(model.id)
    try {
      const job = await api.getVoiceTranscriptionModelDownload(model.downloadJobId)
      if (generation !== voiceModelDownloadGeneration(model.id) || isVoiceModelDeletePending(model.id)) return
      updateVoiceModelDownload(model.id, job)
      terminalJobSeen ||= ['done', 'error'].includes(String(job?.status || '').toLowerCase())
    } catch (e) {
      if (generation !== voiceModelDownloadGeneration(model.id) || isVoiceModelDeletePending(model.id)) return
      const message = e?.message || `读取 ${model.name} 下载状态失败`
      voiceModelError.value = message
      updateVoiceModelDownload(model.id, { status: 'error', error: message })
    }
  }))

  if (terminalJobSeen) {
    try {
      applyVoiceTranscriptionStatus(await api.getVoiceTranscriptionStatus())
    } catch (e) {
      voiceModelError.value = e?.message || '刷新模型状态失败'
    }
  }
  scheduleVoiceModelDownloadPolling()
}

function scheduleVoiceModelDownloadPolling() {
  if (voiceModelDownloadTimer || !props.open) return
  if (!voiceModels.value.some((model) => (
    isVoiceModelDownloading(model)
    && model.downloadJobId
    && !isVoiceModelDeletePending(model.id)
  ))) return
  voiceModelDownloadTimer = setTimeout(async () => {
    voiceModelDownloadTimer = null
    await pollVoiceModelDownloads()
  }, 1000)
}

const startVoiceModelDownload = async (model) => {
  if (!model?.id || !model.downloadable || isVoiceModelDownloading(model) || isVoiceModelActionBusy(model.id)) return
  const generation = voiceModelDownloadGeneration(model.id)
  voiceModelAction.value = { id: model.id, type: 'download' }
  voiceModelError.value = ''
  voiceModelMessage.value = ''
  const startRequest = api.downloadVoiceTranscriptionModel(model.id)
  voiceModelDownloadStartPromises.set(model.id, startRequest)
  try {
    const job = await startRequest
    if (generation !== voiceModelDownloadGeneration(model.id) || isVoiceModelDeletePending(model.id)) return
    updateVoiceModelDownload(model.id, job)
    voiceModelMessage.value = `${model.name} 已加入下载队列。`
    scheduleVoiceModelDownloadPolling()
  } catch (e) {
    if (generation !== voiceModelDownloadGeneration(model.id) || isVoiceModelDeletePending(model.id)) return
    voiceModelError.value = e?.message || `下载 ${model.name} 失败`
  } finally {
    if (voiceModelDownloadStartPromises.get(model.id) === startRequest) {
      voiceModelDownloadStartPromises.delete(model.id)
    }
    if (isVoiceModelActionBusy(model.id, 'download')) voiceModelAction.value = { id: '', type: '' }
  }
}

const selectVoiceModel = async (model) => {
  if (!model?.id || !model.downloaded || !model.runtimeAvailable || model.selected || voiceModelLocked.value || isVoiceModelActionBusy(model.id)) return
  const generation = voiceModelDownloadGeneration(model.id)
  voiceModelAction.value = { id: model.id, type: 'select' }
  voiceModelError.value = ''
  voiceModelMessage.value = ''
  try {
    const resp = await api.setVoiceTranscriptionModel(model.id)
    if (generation !== voiceModelDownloadGeneration(model.id) || isVoiceModelDeletePending(model.id)) return
    applyVoiceTranscriptionStatus(resp?.configuration || resp)
  } catch (e) {
    if (generation !== voiceModelDownloadGeneration(model.id) || isVoiceModelDeletePending(model.id)) return
    voiceModelError.value = e?.message || `选择 ${model.name} 失败`
  } finally {
    if (isVoiceModelActionBusy(model.id, 'select')) voiceModelAction.value = { id: '', type: '' }
  }
}

let settingsUnmounted = false
let confirmingVoiceAction = false

const removeVoiceModel = async (model) => {
  if (!canDeleteVoiceModel(model) || isVoiceModelDeletePending(model.id) || confirmingVoiceAction || settingsUnmounted) return
  const stoppingDownload = isVoiceModelDownloading(model) || isVoiceModelActionBusy(model.id, 'download')
  const confirmMessage = stoppingDownload
    ? `确定停止 ${model.name} 模型的下载并删除已下载的临时文件吗？`
    : `确定删除本机上的 ${model.name} 模型吗？需要时可重新下载。`
  confirmingVoiceAction = true
  let confirmed = false
  try {
    confirmed = await appConfirm(confirmMessage, { danger: true })
  } finally {
    confirmingVoiceAction = false
  }
  if (!confirmed || settingsUnmounted || !props.open || !canDeleteVoiceModel(model) || isVoiceModelDeletePending(model.id)) return

  invalidateVoiceModelDownload(model.id)
  setVoiceModelDeletePending(model.id, true)
  voiceModelAction.value = { id: model.id, type: 'delete' }
  voiceModelError.value = ''
  voiceModelMessage.value = ''
  clearVoiceModelDownloadPolling()
  clearVoiceModelDownloadState(model.id)
  scheduleVoiceModelDownloadPolling()
  try {
    const pendingStart = voiceModelDownloadStartPromises.get(model.id)
    if (pendingStart) {
      try {
        await pendingStart
      } catch {}
    }
    const result = await api.deleteVoiceTranscriptionModel(model.id)
    try {
      applyVoiceTranscriptionStatus(await api.getVoiceTranscriptionStatus())
    } catch (e) {
      voiceModelError.value = e?.message || '模型已删除，但刷新模型状态失败'
    }
    const freedBytes = Number(result?.freedBytes || 0)
    voiceModelMessage.value = freedBytes > 0
      ? `已删除 ${model.name}，释放 ${formatBytes(freedBytes)}。`
      : `${model.name} 的本地缓存已清理。`
  } catch (e) {
    setVoiceModelDeletePending(model.id, false)
    try {
      applyVoiceTranscriptionStatus(await api.getVoiceTranscriptionStatus())
    } catch (refreshError) {
      console.warn('[settings] 语音模型删除失败后刷新状态失败:', refreshError)
    }
    voiceModelError.value = e?.message || `删除 ${model.name} 失败`
  } finally {
    setVoiceModelDeletePending(model.id, false)
    if (isVoiceModelActionBusy(model.id, 'delete')) voiceModelAction.value = { id: '', type: '' }
    scheduleVoiceModelDownloadPolling()
  }
}

const voiceTranscriptDeleteErrorMessage = (error) => {
  const detail = error?.data?.detail || error?.detail
  const code = String(detail?.code || error?.code || '').trim().toLowerCase()
  const status = Number(error?.statusCode || error?.status || error?.response?.status || 0)
  if (code === 'batch_busy' || status === 409) {
    return '仍有账号正在批量转写，请先完成或取消后重试。'
  }
  if (detail && typeof detail === 'object') {
    return String(detail.message || '删除全部本项目转写结果失败')
  }
  return String(detail || error?.message || '删除全部本项目转写结果失败')
}

const deleteAllProjectVoiceTranscripts = async () => {
  if (voiceTranscriptDeleteBusy.value || confirmingVoiceAction || settingsUnmounted) return
  const confirmation = '此操作不可撤销：将删除所有账号中由本项目本地模型生成的全部转写文字。微信原生转写、原始语音和已下载模型都会保留。确定继续吗？'
  confirmingVoiceAction = true
  let confirmed = false
  try {
    confirmed = await appConfirm(confirmation, { danger: true })
  } finally {
    confirmingVoiceAction = false
  }
  if (!confirmed || settingsUnmounted || !props.open || voiceTranscriptDeleteBusy.value) return

  voiceTranscriptDeleteBusy.value = true
  voiceTranscriptDeleteError.value = ''
  voiceTranscriptDeleteMessage.value = ''
  voiceTranscriptDeleteWarning.value = ''
  try {
    const result = await api.deleteAllVoiceTranscriptionCache()
    notifyProjectVoiceTranscriptsInvalidated(result)

    const accountsScanned = Math.max(0, Number(result?.accountsScanned || 0))
    const accountsChanged = Math.max(0, Number(result?.accountsChanged || 0))
    const deletedMessages = Math.max(0, Number(result?.deletedMessages || 0))
    const failures = Array.isArray(result?.failures) ? result.failures.length : 0
    const summary = `已扫描 ${accountsScanned} 个账号，其中 ${accountsChanged} 个账号删除了 ${deletedMessages} 条本项目转写结果。`
    if (String(result?.status || '').toLowerCase() === 'partial' || failures > 0) {
      const failureSummary = failures > 0 ? `另有 ${failures} 个账号未能清理。` : '部分账号未能清理。'
      voiceTranscriptDeleteWarning.value = `部分清理完成：${summary}${failureSummary}微信原生转写、原始语音和模型均已保留。`
    } else {
      voiceTranscriptDeleteMessage.value = `${summary}微信原生转写、原始语音和模型均已保留。`
    }
  } catch (error) {
    voiceTranscriptDeleteError.value = voiceTranscriptDeleteErrorMessage(error)
  } finally {
    voiceTranscriptDeleteBusy.value = false
  }
}

const refreshVoiceTranscriptionStatus = async () => {
  if (!process.client || typeof window === 'undefined') return
  voiceStatusLoading.value = true
  voiceDeviceError.value = ''
  voiceModelError.value = ''
  try {
    applyVoiceTranscriptionStatus(await api.getVoiceTranscriptionStatus())
  } catch (e) {
    voiceDeviceError.value = e?.message || '读取语音转文字运行状态失败'
  } finally {
    voiceStatusLoading.value = false
  }
}

const setVoiceDevice = async (device) => {
  const next = String(device || '').trim().toLowerCase()
  if (!['cpu', 'cuda'].includes(next) || voiceDeviceBusy.value || voiceDeviceLocked.value) return
  if (next === 'cuda' && !voiceCudaAvailable.value) return

  voiceDeviceBusy.value = true
  voiceDeviceError.value = ''
  try {
    const resp = await api.setVoiceTranscriptionDevice(next)
    applyVoiceTranscriptionStatus(resp?.configuration || resp)
  } catch (e) {
    await refreshVoiceTranscriptionStatus()
    voiceDeviceError.value = e?.message || '设置语音转文字推理设备失败'
  } finally {
    voiceDeviceBusy.value = false
  }
}

const copyMcpText = async (key, text) => {
  if (!process.client || typeof window === 'undefined') return
  const value = String(text || '').trim()
  if (!value) return
  mcpCopiedKey.value = ''
  try {
    await navigator.clipboard.writeText(value)
    mcpCopiedKey.value = key
    if (mcpCopiedTimer) clearTimeout(mcpCopiedTimer)
    mcpCopiedTimer = setTimeout(() => {
      if (mcpCopiedKey.value === key) mcpCopiedKey.value = ''
    }, 1600)
  } catch (error) {
    showErrorAlert(`复制失败：${error.message}`)
  }
}

const refreshSavedKeys = async () => {
  if (!process.client || typeof window === 'undefined') return
  keysLoading.value = true
  keysError.value = ''
  try {
    try {
      await chatAccountsStore.ensureLoaded?.()
    } catch (loadError) {
      console.warn('[settings] 读取密钥前刷新账号列表失败:', loadError)
    }
    const account = String(keysAccount.value || keySelectedAccount.value || '').trim()
    keysAccount.value = account
    const resp = await api.getSavedKeys(account ? { account } : {})
    const keys = (resp && resp.keys) || {}
    dbKey.value = String(keys.db_key || '').trim()
    imageXorKey.value = String(keys.image_xor_key || '').trim()
    imageAesKey.value = String(keys.image_aes_key || '').trim()
    imageKeyVerified.value = keys.image_key_verified === true
    keysLoaded.value = true
  } catch (e) {
    keysError.value = e?.message || '读取密钥失败'
  } finally {
    keysLoading.value = false
  }
}

const onKeysAccountChange = async (event) => {
  keysAccount.value = String(event?.target?.value || '').trim()
  await refreshSavedKeys()
}

const refreshMcpLanAccess = async () => {
  if (!process.client || typeof window === 'undefined') return
  mcpLanAccessLoading.value = true
  mcpLanAccessError.value = ''
  try {
    if (window.wechatDesktop?.getMcpLanAccess) {
      const resp = await window.wechatDesktop.getMcpLanAccess()
      mcpLanAccessEnabled.value = !!resp?.enabled
      applyMcpAccessInfo(resp)
      return
    }
    const resp = await fetchAdminEndpoint('/admin/mcp-access')
    mcpLanAccessEnabled.value = !!resp?.enabled
    applyMcpAccessInfo(resp)
  } catch (e) {
    mcpLanAccessError.value = e?.message || '读取 MCP 接入状态失败'
  } finally {
    mcpLanAccessLoading.value = false
  }
}

const onMcpClientsUpdated = (state) => {
  if (!state || typeof state !== 'object') return
  if (typeof state.legacySharedTokenStatus === 'string') {
    mcpLegacySharedTokenStatus.value = state.legacySharedTokenStatus
  }
  if (typeof state.legacyTokenActive === 'boolean') {
    mcpLegacyTokenActive.value = state.legacyTokenActive
    if (!state.legacyTokenActive) {
      mcpToken.value = ''
    }
  }
}

const refreshMcpToken = async () => {
  if (!process.client || typeof window === 'undefined') return
  mcpTokenLoading.value = true
  mcpTokenError.value = ''
  try {
    const resp = await fetchAdminEndpoint('/admin/mcp-token')
    if (typeof resp?.legacy_shared_token_status === 'string') {
      mcpLegacySharedTokenStatus.value = resp.legacy_shared_token_status
    }
    if (typeof resp?.legacy_token_active === 'boolean') {
      mcpLegacyTokenActive.value = resp.legacy_token_active
    }
    if (resp?.legacy_token_active === false) {
      mcpToken.value = ''
      return
    }
    const token = String(resp?.token || '').trim()
    if (!token) throw new Error('MCP token is empty')
    mcpToken.value = token
  } catch (e) {
    mcpTokenError.value = e?.message || '读取 MCP Token 失败'
  } finally {
    mcpTokenLoading.value = false
  }
}

const resetMcpToken = async () => {
  if (!process.client || typeof window === 'undefined') return
  mcpTokenLoading.value = true
  mcpTokenError.value = ''
  try {
    const resp = await fetchAdminEndpoint('/admin/mcp-token/reset', { method: 'POST' })
    const token = String(resp?.token || '').trim()
    if (!token) throw new Error('MCP token is empty')
    mcpToken.value = token
    mcpCopiedKey.value = 'token-reset'
    if (mcpCopiedTimer) clearTimeout(mcpCopiedTimer)
    mcpCopiedTimer = setTimeout(() => {
      if (mcpCopiedKey.value === 'token-reset') mcpCopiedKey.value = ''
    }, 1600)
    await refreshMcpSkillBundle()
  } catch (e) {
    mcpTokenError.value = e?.message || '重置 MCP Token 失败'
  } finally {
    mcpTokenLoading.value = false
  }
}

const refreshMcpSkillBundle = async () => {
  if (!process.client || typeof window === 'undefined') return
  mcpSkillBundleLoading.value = true
  mcpSkillBundleError.value = ''
  try {
    let resp = null
    try {
      resp = await fetchAdminEndpoint('/admin/mcp-skill-bundle')
    } catch {
      if (mcpLegacyTokenActive.value) {
        if (!mcpToken.value) await refreshMcpToken()
        resp = await $fetch('/mcp/skill/bundle', {
          baseURL: mcpEndpoint.value.replace(/\/mcp$/, ''),
          headers: mcpToken.value ? { Authorization: `Bearer ${mcpToken.value}` } : {},
        })
      } else {
        throw new Error('读取 skill 失败')
      }
    }
    const bundleText = String(resp?.bundleText || '').trim()
    if (!bundleText) throw new Error('Skill bundle is empty')
    mcpSkillBundleText.value = bundleText
  } catch (e) {
    mcpSkillBundleError.value = e?.message || '读取 skill 失败，当前显示内置精简版'
    if (!mcpSkillBundleText.value) mcpSkillBundleText.value = ''
  } finally {
    mcpSkillBundleLoading.value = false
  }
}

const setMcpLanAccess = async (enabled) => {
  if (!process.client || typeof window === 'undefined') return
  mcpLanAccessLoading.value = true
  mcpLanAccessError.value = ''
  mcpLanAccessMessage.value = ''
  const previous = mcpLanAccessEnabled.value
  mcpLanAccessEnabled.value = !!enabled
  try {
    if (window.wechatDesktop?.setMcpLanAccess) {
      const resp = await window.wechatDesktop.setMcpLanAccess(!!enabled)
      mcpLanAccessEnabled.value = !!resp?.enabled
      applyMcpAccessInfo(resp)
      mcpLanAccessMessage.value = resp?.changed ? 'MCP 局域网接入已更新，后端已重启。' : 'MCP 局域网接入状态未变化。'
      await refreshMcpSkillBundle()
      return
    }

    const resp = await fetchAdminEndpoint('/admin/mcp-access', {
      method: 'POST',
      body: { enabled: !!enabled },
    })
    mcpLanAccessEnabled.value = !!resp?.enabled
    applyMcpAccessInfo(resp)
    mcpLanAccessMessage.value = resp?.changed ? 'MCP 局域网接入已更新，正在等待后端重启。' : 'MCP 局域网接入状态未变化。'
    if (resp?.changed) {
      await waitForBackendHealth(30_000)
      await refreshMcpLanAccess()
      mcpLanAccessMessage.value = 'MCP 局域网接入已更新，后端已恢复。'
    }
    await refreshMcpSkillBundle()
  } catch (e) {
    mcpLanAccessEnabled.value = previous
    await refreshMcpLanAccess()
    mcpLanAccessError.value = e?.message || '设置 MCP 接入状态失败'
  } finally {
    mcpLanAccessLoading.value = false
  }
}

const toggleMcpLanAccess = async () => {
  if (mcpLanAccessLoading.value) return
  await setMcpLanAccess(!mcpLanAccessEnabled.value)
}

const refreshDesktopAutoLaunch = async () => {
  if (!process.client || typeof window === 'undefined') return
  if (!window.wechatDesktop?.getAutoLaunch) return
  desktopAutoLaunchLoading.value = true
  desktopAutoLaunchError.value = ''
  try {
    desktopAutoLaunch.value = !!(await window.wechatDesktop.getAutoLaunch())
  } catch (e) {
    desktopAutoLaunchError.value = e?.message || '读取开机自启动状态失败'
  } finally {
    desktopAutoLaunchLoading.value = false
  }
}

const setDesktopAutoLaunch = async (enabled) => {
  if (!process.client || typeof window === 'undefined') return
  if (!window.wechatDesktop?.setAutoLaunch) return
  desktopAutoLaunchLoading.value = true
  desktopAutoLaunchError.value = ''
  try {
    desktopAutoLaunch.value = !!(await window.wechatDesktop.setAutoLaunch(!!enabled))
  } catch (e) {
    await refreshDesktopAutoLaunch()
    desktopAutoLaunchError.value = e?.message || '设置开机自启动失败'
  } finally {
    desktopAutoLaunchLoading.value = false
  }
}

const refreshDesktopSilentStart = async () => {
  if (!process.client || typeof window === 'undefined') return
  if (!window.wechatDesktop?.getSilentStart) return
  desktopSilentStartLoading.value = true
  desktopSilentStartError.value = ''
  try {
    const value = await window.wechatDesktop.getSilentStart()
    if (typeof value !== 'boolean') throw new Error('静默启动状态无效')
    desktopSilentStart.value = value
  } catch (e) {
    desktopSilentStartError.value = e?.message || '读取静默启动设置失败'
  } finally {
    desktopSilentStartLoading.value = false
  }
}

const setDesktopSilentStart = async (enabled) => {
  if (!process.client || typeof window === 'undefined') return
  if (!window.wechatDesktop?.setSilentStart) return
  desktopSilentStartLoading.value = true
  desktopSilentStartError.value = ''
  try {
    const value = await window.wechatDesktop.setSilentStart(enabled)
    if (typeof value !== 'boolean') throw new Error('静默启动设置回执无效')
    desktopSilentStart.value = value
  } catch (e) {
    await refreshDesktopSilentStart()
    desktopSilentStartError.value = e?.message || '设置静默启动失败'
  } finally {
    desktopSilentStartLoading.value = false
  }
}

const applyDesktopPowerSaveStatus = (raw) => {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
    throw new Error('防休眠守护状态数据无效')
  }
  const enabled = Boolean(raw.enabled)
  const holding = Boolean(raw.holding)
  const blockerCount = Number.isInteger(raw.blockerCount) && raw.blockerCount >= 0
    ? raw.blockerCount
    : (holding ? 1 : 0)
  const reasons = Array.isArray(raw.reasons)
    ? raw.reasons.map(item => String(item || '').trim()).filter(Boolean)
    : []
  const activeTasks = Array.isArray(raw.activeTasks) ? raw.activeTasks : []
  const state = String(raw.state || (enabled ? (holding ? 'active' : 'idle') : 'disabled')).trim()
  const summary = String(raw.summary || '').trim() || (
    enabled
      ? (holding ? '保活中（防止应用挂起）' : '已开启，当前无活跃后台任务（未占用防休眠租约）')
      : '未开启：默认允许系统按电源计划自动休眠'
  )
  desktopPreventSleep.value = enabled
  desktopPowerSaveStatus.value = {
    enabled,
    holding,
    blockerCount,
    state,
    reasons,
    activeTasks,
    summary,
    lastCheckedAt: raw.lastCheckedAt || null,
    lastError: String(raw.lastError || '').trim(),
  }
}

const refreshDesktopPowerSaveStatus = async () => {
  if (!process.client || typeof window === 'undefined') return
  if (!window.wechatDesktop?.getPowerSaveStatus) return
  desktopPowerSaveLoading.value = true
  desktopPowerSaveError.value = ''
  try {
    const status = await window.wechatDesktop.getPowerSaveStatus()
    applyDesktopPowerSaveStatus(status)
  } catch (e) {
    desktopPowerSaveError.value = e?.message || '读取防休眠守护状态失败'
  } finally {
    desktopPowerSaveLoading.value = false
  }
}

const setDesktopPreventSleep = async (enabled) => {
  if (!process.client || typeof window === 'undefined') return
  if (!window.wechatDesktop?.setPreventSleepDuringActiveTasks) return
  desktopPowerSaveLoading.value = true
  desktopPowerSaveError.value = ''
  try {
    const status = await window.wechatDesktop.setPreventSleepDuringActiveTasks(Boolean(enabled))
    applyDesktopPowerSaveStatus(status)
  } catch (e) {
    await refreshDesktopPowerSaveStatus()
    desktopPowerSaveError.value = e?.message || '更新防休眠守护开关失败'
  } finally {
    desktopPowerSaveLoading.value = false
  }
}

const toggleDesktopPreventSleep = async () => {
  if (!isDesktopEnv.value || desktopPowerSaveLoading.value) return
  await setDesktopPreventSleep(!desktopPreventSleep.value)
}

const normalizeCloseBehaviorValue = (value) => {
  const v = String(value || '').trim().toLowerCase()
  if (v === 'ask') return 'ask'
  if (v === 'quit' || v === 'exit') return 'quit'
  if (v === 'tray') return 'tray'
  throw new Error('关闭窗口行为无效')
}

const refreshDesktopCloseBehavior = async () => {
  if (!process.client || typeof window === 'undefined') return
  if (!window.wechatDesktop?.getCloseBehavior) return
  desktopCloseBehaviorLoading.value = true
  desktopCloseBehaviorError.value = ''
  try {
    const v = await window.wechatDesktop.getCloseBehavior()
    desktopCloseBehavior.value = normalizeCloseBehaviorValue(v)
  } catch (e) {
    desktopCloseBehaviorError.value = e?.message || '读取关闭窗口行为失败'
  } finally {
    desktopCloseBehaviorLoading.value = false
  }
}

const setDesktopCloseBehavior = async (behavior) => {
  if (!process.client || typeof window === 'undefined') return
  if (!window.wechatDesktop?.setCloseBehavior) return
  desktopCloseBehaviorLoading.value = true
  desktopCloseBehaviorError.value = ''
  try {
    const v = await window.wechatDesktop.setCloseBehavior(normalizeCloseBehaviorValue(behavior))
    desktopCloseBehavior.value = normalizeCloseBehaviorValue(v)
  } catch (e) {
    await refreshDesktopCloseBehavior()
    desktopCloseBehaviorError.value = e?.message || '设置关闭窗口行为失败'
  } finally {
    desktopCloseBehaviorLoading.value = false
  }
}

const refreshDesktopGlobalHotkey = async () => {
  if (!process.client || typeof window === 'undefined') return
  if (!window.wechatDesktop?.getGlobalHotkey) return
  desktopGlobalHotkeyLoading.value = true
  desktopGlobalHotkeyError.value = ''
  try {
    const res = await window.wechatDesktop.getGlobalHotkey()
    desktopGlobalHotkey.value = String(res?.hotkey || '').trim()
    if (res?.error) {
      desktopGlobalHotkeyError.value = String(res.error)
    }
  } catch (e) {
    desktopGlobalHotkeyError.value = e?.message || '读取全局快捷键状态失败'
  } finally {
    desktopGlobalHotkeyLoading.value = false
  }
}

const setDesktopGlobalHotkey = async (accelerator) => {
  if (!process.client || typeof window === 'undefined') return
  if (!window.wechatDesktop?.setGlobalHotkey) return
  desktopGlobalHotkeyLoading.value = true
  desktopGlobalHotkeyError.value = ''
  try {
    const res = await window.wechatDesktop.setGlobalHotkey(String(accelerator || '').trim())
    desktopGlobalHotkey.value = String(res?.hotkey || '').trim()
    if (res?.error) {
      desktopGlobalHotkeyError.value = String(res.error)
    } else if (desktopGlobalHotkey.value && res?.registered === false) {
      desktopGlobalHotkeyError.value = `快捷键 ${formatAcceleratorLabel(desktopGlobalHotkey.value)} 注册失败，可能与其他应用冲突`
    }
  } catch (e) {
    await refreshDesktopGlobalHotkey()
    desktopGlobalHotkeyError.value = e?.message || '设置全局快捷键失败（可能与其他应用冲突）'
  } finally {
    desktopGlobalHotkeyLoading.value = false
  }
}

const toggleDesktopSilentStart = async () => {
  if (!isDesktopEnv.value || desktopSilentStartLoading.value) return
  await setDesktopSilentStart(!desktopSilentStart.value)
}

const toggleDesktopHotkeyRecording = () => {
  if (!isDesktopEnv.value || desktopGlobalHotkeyLoading.value) return
  desktopGlobalHotkeyError.value = ''
  desktopHotkeyRecording.value = !desktopHotkeyRecording.value
}

const onDesktopHotkeyKeydown = async (event) => {
  if (!desktopHotkeyRecording.value) return
  event.preventDefault()
  event.stopPropagation()
  if (event.key === 'Escape') {
    desktopHotkeyRecording.value = false
    return
  }
  const parsed = keyboardEventToAccelerator(event)
  if (!parsed.ok) {
    desktopGlobalHotkeyError.value = parsed.error
    return
  }
  desktopHotkeyRecording.value = false
  await setDesktopGlobalHotkey(parsed.accelerator)
}

const clearDesktopGlobalHotkey = async () => {
  desktopHotkeyRecording.value = false
  await setDesktopGlobalHotkey('')
}

const refreshDesktopBackendPort = async () => {
  if (!process.client || typeof window === 'undefined') return
  desktopBackendPortLoading.value = true
  desktopBackendPortError.value = ''
  try {
    const info = window.wechatDesktop?.getBackendPort
      ? { port: await window.wechatDesktop.getBackendPort() }
      : await fetchAdminEndpoint('/admin/port')
    const port = Number(info.port)
    if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error('后端返回了无效的端口')
    desktopBackendPortInput.value = String(port)
    if (info.default_port != null) desktopBackendPortDefault.value = Number(info.default_port)
  } catch (e) {
    desktopBackendPortError.value = e?.message || '读取后端端口失败'
  } finally {
    desktopBackendPortLoading.value = false
  }
}

const refreshDesktopOutputDir = async () => {
  if (!process.client || typeof window === 'undefined') return
  if (!window.wechatDesktop?.getOutputDir && !window.wechatDesktop?.getOutputDirInfo) return
  desktopOutputDirLoading.value = true
  desktopOutputDirError.value = ''
  try {
    if (window.wechatDesktop?.getOutputDirInfo) {
      const info = await window.wechatDesktop.getOutputDirInfo()
      desktopOutputDir.value = String(info?.path || '').trim()
      desktopOutputDirDefault.value = String(info?.defaultPath || '').trim()
      desktopOutputDirPending.value = String(info?.pendingPath || '').trim()
      desktopOutputDirIsDefault.value = !!info?.isDefault
      desktopOutputDirCanChange.value = info?.canChange !== false
      desktopOutputDirUnavailableReason.value = String(info?.changeUnavailableReason || '').trim()
      desktopOutputDirInput.value = desktopOutputDir.value || desktopOutputDirDefault.value
      if (info?.lastError) {
        desktopOutputDirError.value = String(info.lastError || '').trim()
      }
      return
    }

    const v = await window.wechatDesktop.getOutputDir()
    desktopOutputDir.value = String(v || '').trim()
    desktopOutputDirDefault.value = desktopOutputDir.value
    desktopOutputDirPending.value = ''
    desktopOutputDirIsDefault.value = true
    desktopOutputDirCanChange.value = false
    desktopOutputDirUnavailableReason.value = '当前桌面环境不支持修改 output 目录'
    desktopOutputDirInput.value = desktopOutputDir.value
  } catch (e) {
    desktopOutputDirError.value = e?.message || '读取 output 目录失败'
  } finally {
    desktopOutputDirLoading.value = false
  }
}

const onDesktopOpenOutputDir = async () => {
  if (!process.client || typeof window === 'undefined') return
  if (!window.wechatDesktop?.openOutputDir) return
  desktopOutputDirLoading.value = true
  desktopOutputDirError.value = ''
  try {
    const res = await window.wechatDesktop.openOutputDir()
    if (res?.path) desktopOutputDir.value = String(res.path || '').trim()
  } catch (e) {
    desktopOutputDirError.value = e?.message || '打开 output 目录失败'
  } finally {
    desktopOutputDirLoading.value = false
  }
}

const onDesktopChooseOutputDir = async () => {
  if (!process.client || typeof window === 'undefined') return
  if (!window.wechatDesktop?.chooseDirectory) return
  desktopOutputDirError.value = ''
  desktopOutputDirMessage.value = ''
  try {
    const result = await window.wechatDesktop.chooseDirectory({ title: '选择新的 output 目录' })
    if (result && !result.canceled && Array.isArray(result.filePaths) && result.filePaths.length > 0) {
      desktopOutputDirInput.value = String(result.filePaths[0] || '').trim()
    }
  } catch (e) {
    desktopOutputDirError.value = e?.message || '选择 output 目录失败'
  }
}

const applyDesktopOutputDir = async (nextDir) => {
  if (!process.client || typeof window === 'undefined') return
  if (!window.wechatDesktop?.setOutputDir) {
    desktopOutputDirError.value = '当前桌面环境不支持修改 output 目录'
    return
  }
  if (!desktopOutputDirCanChange.value) {
    desktopOutputDirError.value = desktopOutputDirUnavailableReason.value || '当前环境不支持修改 output 目录'
    return
  }
  desktopOutputDirApplying.value = true
  desktopOutputDirError.value = ''
  desktopOutputDirMessage.value = ''
  desktopOutputDirProgress.value = null
  try {
    const res = await window.wechatDesktop.setOutputDir(String(nextDir ?? '').trim())
    if (res?.success !== true) throw new Error(res?.error || '修改 output 目录失败：桌面应用未返回成功状态')
    await refreshDesktopOutputDir()
    desktopOutputDirMessage.value = String(
      res?.message || (res?.changed === false ? 'output 目录未变化' : 'output 目录已更新')
    ).trim()
  } catch (e) {
    await refreshDesktopOutputDir()
    desktopOutputDirError.value = e?.message || '修改 output 目录失败'
  } finally {
    desktopOutputDirApplying.value = false
  }
}

const onDesktopOutputDirApply = async () => {
  await applyDesktopOutputDir(desktopOutputDirInput.value)
}

const onDesktopOutputDirReset = async () => {
  desktopOutputDirInput.value = desktopOutputDirDefault.value
  await applyDesktopOutputDir('')
}

const refreshBackendLogFileInfo = async () => {
  if (!process.client || typeof window === 'undefined') return
  desktopLogFileLoading.value = true
  desktopLogFileError.value = ''
  try {
    const resp = await fetchAdminEndpoint('/admin/log-file')
    desktopLogFilePath.value = String(resp?.path || '').trim()
  } catch (e) {
    desktopLogFileError.value = e?.message || '读取日志文件失败'
  } finally {
    desktopLogFileLoading.value = false
  }
}

const onOpenBackendLogFile = async () => {
  if (!process.client || typeof window === 'undefined') return
  desktopLogFileOpening.value = true
  desktopLogFileError.value = ''
  try {
    const resp = await fetchAdminEndpoint('/admin/log-file/open', { method: 'POST' })
    if (resp?.path) desktopLogFilePath.value = String(resp.path || '').trim()
  } catch (e) {
    desktopLogFileError.value = e?.message || '打开日志文件失败'
  } finally {
    desktopLogFileOpening.value = false
  }
}

const applyDesktopBackendPort = async () => {
  if (!process.client || typeof window === 'undefined') return
  const raw = String(desktopBackendPortInput.value || '').trim()
  const n = Number(raw)
  if (!Number.isInteger(n) || n < 1 || n > 65535) {
    desktopBackendPortError.value = '端口无效：请输入 1-65535 的整数'
    return
  }
  desktopBackendPortApplying.value = true
  desktopBackendPortError.value = ''
  try {
    if (window.wechatDesktop?.setBackendPort) {
      await window.wechatDesktop.setBackendPort(n)
      return
    }

    const info = await fetchAdminEndpoint('/admin/port')
    const currentBackendPort = Number(info.port)
    if (!Number.isInteger(currentBackendPort) || currentBackendPort < 1 || currentBackendPort > 65535) {
      throw new Error('后端返回了无效的端口')
    }
    const uiPort = (() => {
      const rawPort = String(window.location?.port || '').trim()
      if (rawPort) return Number(rawPort)
      return window.location?.protocol === 'https:' ? 443 : 80
    })()
    const isUiServedByBackend = !!(currentBackendPort && uiPort === currentBackendPort)

    await fetchAdminEndpoint('/admin/port', {
      method: 'POST',
      body: { port: n },
    })

    let protocol = String(window.location?.protocol || 'http:')
    if (protocol !== 'http:' && protocol !== 'https:') protocol = 'http:'
    const host = String(window.location?.hostname || '').trim() || '127.0.0.1'
    const nextOrigin = `${protocol}//${host}:${n}`
    writeApiBaseOverride(`${nextOrigin}/api`)
    invalidateApiBaseCache()

    const waitForHealth = async (healthUrl, timeoutMs = 30_000) => {
      const startedAt = Date.now()
      while (true) {
        try {
          const r = await fetch(healthUrl, { method: 'GET' })
          if (r && r.status < 500) return
        } catch {}
        if (Date.now() - startedAt > timeoutMs) throw new Error(`后端启动超时：${healthUrl}`)
        await new Promise((r) => setTimeout(r, 300))
      }
    }
    await waitForHealth(`${nextOrigin}/api/health`, 30_000)

    if (isUiServedByBackend) {
      const nextUrl = new URL(window.location.href)
      nextUrl.port = String(n)
      window.location.href = nextUrl.toString()
      return
    }

    window.location.reload()
  } catch (e) {
    await refreshDesktopBackendPort()
    desktopBackendPortError.value = e?.message || '设置后端端口失败（若为网页端，请确认后端为本机启动且允许重启）'
  } finally {
    desktopBackendPortApplying.value = false
  }
}

const toggleDesktopAutoLaunch = async () => {
  if (!isDesktopEnv.value || desktopAutoLaunchLoading.value) return
  await setDesktopAutoLaunch(!desktopAutoLaunch.value)
}

const onDesktopCloseBehaviorChange = async (ev) => {
  const v = String(ev?.target?.value || '').trim()
  await setDesktopCloseBehavior(v)
}

const onDesktopBackendPortApply = async () => {
  await applyDesktopBackendPort()
}

const onDesktopBackendPortReset = async () => {
  desktopBackendPortInput.value = String(desktopBackendPortDefault.value || 10392)
  await applyDesktopBackendPort()
}

const toggleDesktopDefaultToChat = () => {
  const next = !desktopDefaultToChatWhenData.value
  desktopDefaultToChatWhenData.value = next
  writeLocalBoolSetting(DESKTOP_SETTING_DEFAULT_TO_CHAT_KEY, next)
}

const toggleSnsUseCache = () => {
  const next = !snsUseCache.value
  snsUseCache.value = next
  writeLocalBoolSetting(SNS_SETTING_USE_CACHE_KEY, next)
}

const loadSettingsSectionData = (key) => {
  if (!process.client || typeof window === 'undefined' || !props.open) return Promise.resolve()
  if (loadedSections.has(key)) return Promise.resolve()
  loadedSections.add(key)

  const tasks = []
  if (key === 'appearance') {
    if (isDesktopEnv.value && typeof window.wechatDesktop?.getWindowMaterialStatus === 'function' && typeof themeStore.refreshDesktopMaterialStatus === 'function') {
      tasks.push(themeStore.refreshDesktopMaterialStatus())
    }
  } else if (key === 'desktop') {
    if (isDesktopEnv.value) {
      tasks.push(refreshDesktopAutoLaunch())
      tasks.push(refreshDesktopSilentStart())
      tasks.push(refreshDesktopPowerSaveStatus())
      tasks.push(refreshDesktopCloseBehavior())
      tasks.push(refreshDesktopGlobalHotkey())
    }
  } else if (key === 'advanced') {
    tasks.push(refreshDesktopBackendPort())
    tasks.push(refreshBackendLogFileInfo())
    if (isDesktopEnv.value) {
      tasks.push(refreshDesktopOutputDir())
      tasks.push(refreshDesktopOutputDirProgress())
    }
  } else if (key === 'voice') {
    tasks.push(refreshVoiceTranscriptionStatus())
  } else if (key === 'mcp') {
    tasks.push(
      Promise.allSettled([
        refreshMcpLanAccess(),
        refreshMcpToken(),
      ]).then(() => {
        // skill bundle 依赖 token / access host；先让弹窗可交互，再后台补齐这块文本。
        if (props.open && !settingsUnmounted && isSectionActive('mcp')) {
          return refreshMcpSkillBundle()
        }
      }),
    )
  } else if (key === 'keys') {
    tasks.push(refreshSavedKeys())
  }

  return tasks.length ? Promise.allSettled(tasks) : Promise.resolve()
}

function activateSection(key) {
  if (!key) return
  if (!activatedSections.value.has(key)) {
    const next = new Set(activatedSections.value)
    next.add(key)
    activatedSections.value = next
  }
  if (props.open) {
    void loadSettingsSectionData(key)
  }
}

const disconnectSectionObserver = () => {
  sectionIntersectionObserver?.disconnect()
  sectionIntersectionObserver = null
}

const setupSectionObserver = () => {
  disconnectSectionObserver()
  if (!props.open) return
  const scrollHost = contentScrollRef.value
  const hasViewportLayout = Boolean(scrollHost && Number(scrollHost.clientHeight || 0) > 0)
  if (!supportsSectionObserver() || !hasViewportLayout) {
    deferBelowFold.value = false
    return
  }
  deferBelowFold.value = true
  const keyByElement = new WeakMap()
  const observer = new IntersectionObserver((entries) => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue
      const key = keyByElement.get(entry.target)
      if (!key) continue
      observer.unobserve(entry.target)
      activateSection(key)
    }
  }, { root: scrollHost, rootMargin: '120px 0px' })

  for (const section of sectionElements.value) {
    if (!section.el || activatedSections.value.has(section.key)) continue
    keyByElement.set(section.el, section.key)
    observer.observe(section.el)
  }
  sectionIntersectionObserver = observer
}

const refreshSettingsDialogData = async () => {
  if (!process.client || typeof window === 'undefined' || !props.open) return
  const keys = deferBelowFold.value
    ? [...activatedSections.value]
    : settingNavItems.map(item => item.key)
  await Promise.allSettled(keys.map(key => loadSettingsSectionData(key)))
}

watch([() => props.open, () => props.focusTarget, () => props.replyTarget], ([isOpen, nextFocusTarget], [wasOpen]) => {
  if (!isOpen) {
    disconnectSectionObserver()
    loadedSections.clear()
    deferBelowFold.value = supportsSectionObserver()
    activatedSections.value = createInitialActivatedSections('')
    flushPendingKeyLiquidity()
    cancelContentScrollRaf()
    clearSettledSectionTimer()
    settledSection.value = settingNavItems[0].key
    stopSectionFollow?.()
    clearVoiceModelDownloadPolling()
    return
  }
  if (!wasOpen) {
    loadedSections.clear()
    activatedSections.value = createInitialActivatedSections(nextFocusTarget)
  } else {
    const targetKey = resolveFocusTargetSection(nextFocusTarget)
    if (targetKey) activateSection(targetKey)
  }
  setupSectionObserver()
  // 数据加载完成时可能已选了其他栏目，定位只跟随打开和显式跳转。
  if (!wasOpen) void refreshSettingsDialogData()
  scrollToFocusTarget()
}, { flush: 'post' })

onMounted(() => {
  if (process.client && typeof window !== 'undefined') {
    const isElectron = /electron/i.test(String(navigator.userAgent || ''))
    isDesktopEnv.value = isElectron && !!window.wechatDesktop
    document.addEventListener('keydown', onEscKeydown)
    if (window.wechatDesktop?.onOutputDirChangeProgress) {
      removeDesktopOutputDirProgressListener = window.wechatDesktop.onOutputDirChangeProgress((progress) => {
        applyDesktopOutputDirProgress(progress)
      })
    }
    if (window.wechatDesktop?.onSettingsChanged) {
      removeDesktopSettingsChangedListener = window.wechatDesktop.onSettingsChanged((payload) => {
        if (payload?.closeBehavior !== undefined) {
          try {
            desktopCloseBehavior.value = normalizeCloseBehaviorValue(payload.closeBehavior)
          } catch (error) {
            desktopCloseBehaviorError.value = error.message
          }
        }
        if (typeof payload?.silentStart === 'boolean') desktopSilentStart.value = payload.silentStart
        if (typeof payload?.preventSleepDuringActiveTasks === 'boolean') {
          desktopPreventSleep.value = payload.preventSleepDuringActiveTasks
        }
        if (payload?.windowBaseSurface !== undefined && typeof themeStore.refreshDesktopMaterialStatus === 'function') {
          themeStore.refreshDesktopMaterialStatus().catch((error) => {
            console.warn('刷新桌面材质状态失败:', error)
          })
        }
      })
    }
    if (window.wechatDesktop?.onPowerSaveStatusChanged) {
      removeDesktopPowerSaveStatusListener = window.wechatDesktop.onPowerSaveStatusChanged((status) => {
        try {
          applyDesktopPowerSaveStatus(status)
        } catch (error) {
          desktopPowerSaveError.value = error?.message || '同步防休眠守护状态失败'
        }
      })
    }
  }

  desktopDefaultToChatWhenData.value = readLocalBoolSetting(DESKTOP_SETTING_DEFAULT_TO_CHAT_KEY, true)
  snsUseCache.value = readLocalBoolSetting(SNS_SETTING_USE_CACHE_KEY, true)

  if (props.open) {
    activatedSections.value = createInitialActivatedSections(props.focusTarget)
    setupSectionObserver()
    void refreshSettingsDialogData()
    scrollToFocusTarget()
  }
})

onBeforeUnmount(() => {
  settingsUnmounted = true
  disconnectSectionObserver()
  privacySessionsController?.abort()
  flushPendingKeyLiquidity()
  cancelContentScrollRaf()
  clearSettledSectionTimer()
  stopSectionFollow?.()
  if (!process.client || typeof window === 'undefined') return
  document.removeEventListener('keydown', onEscKeydown)
  if (mcpCopiedTimer) {
    clearTimeout(mcpCopiedTimer)
    mcpCopiedTimer = null
  }
  clearVoiceModelDownloadPolling()
  if (typeof removeDesktopOutputDirProgressListener === 'function') {
    removeDesktopOutputDirProgressListener()
    removeDesktopOutputDirProgressListener = null
  }
  if (typeof removeDesktopSettingsChangedListener === 'function') {
    removeDesktopSettingsChangedListener()
    removeDesktopSettingsChangedListener = null
  }
  if (typeof removeDesktopPowerSaveStatusListener === 'function') {
    removeDesktopPowerSaveStatusListener()
    removeDesktopPowerSaveStatusListener = null
  }
})
</script>

<style scoped>
.settings-dialog-panel {
  color: var(--txt-1, var(--app-text-primary, #132921));
}

.settings-scroll-body {
  overflow-anchor: auto;
}

.settings-scroll-body > section {
  contain: layout style;
  content-visibility: auto;
  contain-intrinsic-size: auto 260px;
}

.settings-section--ai {
  min-height: 760px;
}

.settings-deferred-placeholder {
  color: var(--txt-3, var(--app-text-muted, #69837a));
}

.settings-sidebar {
  background: var(--rail-well-bg, rgba(200, 228, 220, 0.46));
  border-color: var(--hairline, var(--island-border, rgba(22, 70, 56, 0.09)));
}

.settings-sidebar-icon {
  background: var(--accent-soft, rgba(18, 158, 104, 0.14));
  color: var(--accent, #0e8254);
}

.settings-sidebar-title,
.settings-main-header,
.settings-item-title {
  color: var(--txt-1, var(--app-text-primary, #132921));
}

.settings-item-secondary {
  color: var(--txt-2, var(--app-text-secondary, #466359));
}

.settings-section-title,
.settings-item-desc {
  color: var(--txt-3, var(--app-text-muted, #69837a));
}

.settings-nav-item {
  color: var(--txt-2, var(--app-text-secondary, #466359));
}

.settings-nav-item:hover:not(.settings-nav-item--active) {
  background: rgba(255, 255, 255, 0.24);
  color: var(--txt-1, var(--app-text-primary, #132921));
}

.settings-nav-item--active {
  color: var(--accent, #0e8254);
}

.settings-nav-active-bar {
  position: absolute;
  left: 4px;
  top: 8px;
  bottom: 8px;
  width: 3px;
  border-radius: 999px;
  background: var(--accent, #0e8254);
  z-index: 2;
}

.settings-close-btn {
  color: var(--txt-2, var(--app-text-secondary, #466359));
}

.settings-close-btn:hover {
  color: var(--txt-1, var(--app-text-primary, #132921));
}

.settings-card > * + * {
  border-color: var(--hairline, var(--app-border-soft, rgba(22, 70, 56, 0.09)));
}

.settings-divider {
  border-color: var(--hairline, var(--app-border-soft, rgba(22, 70, 56, 0.09)));
}

.settings-seg-btn {
  color: var(--txt-2, var(--app-text-secondary, #466359));
}

.settings-seg-btn:hover {
  color: var(--txt-1, var(--app-text-primary, #132921));
}

.settings-seg-btn--active {
  color: var(--accent, #0e8254);
}

.settings-preset-btn {
  color: var(--txt-2, var(--app-text-secondary, #466359));
}

.settings-accent-badge {
  background: var(--accent-soft, rgba(18, 158, 104, 0.14));
  color: var(--accent, #0e8254);
}

.settings-accent-text {
  color: var(--accent, #0e8254);
}

.settings-accent-box {
  border-color: var(--accent-soft, rgba(18, 158, 104, 0.24));
  background: var(--accent-soft, rgba(18, 158, 104, 0.10));
}

.settings-accent-recording {
  border-color: var(--accent, #0e8254);
  background: var(--accent-soft, rgba(18, 158, 104, 0.14));
  color: var(--accent, #0e8254);
}

.settings-badge-muted {
  background: var(--track-bg, rgba(202, 228, 220, 0.46));
  color: var(--txt-2, var(--app-text-secondary, #466359));
}

.settings-info-banner {
  border-color: var(--accent-soft, rgba(18, 158, 104, 0.24));
  background: var(--accent-soft, rgba(18, 158, 104, 0.10));
  color: var(--txt-1, var(--app-text-primary, #132921));
}

.settings-material-status {
  border-color: var(--hairline, var(--app-border-soft, rgba(22, 70, 56, 0.09)));
  background: var(--track-bg, rgba(202, 228, 220, 0.26));
  color: var(--txt-2, var(--app-text-secondary, #466359));
}

.settings-input {
  border-color: var(--bento-border, var(--app-border, #dce7e2));
  background: var(--bento-bg, var(--app-surface-bg, rgba(255, 255, 255, 0.68)));
  color: var(--txt-1, var(--app-text-primary, #132921));
}

.settings-input:focus {
  border-color: var(--accent, #0e8254);
  box-shadow: 0 0 0 2px var(--accent-soft, rgba(18, 158, 104, 0.18));
}

.settings-btn-secondary {
  border-color: var(--bento-border, var(--app-border, #dce7e2));
  background: var(--bento-bg, var(--app-surface-bg, rgba(255, 255, 255, 0.68)));
  color: var(--txt-1, var(--app-text-primary, #132921));
}

.settings-btn-secondary:hover:not(:disabled) {
  border-color: var(--accent, #0e8254);
  color: var(--accent, #0e8254);
}

.settings-keycap-preview-strip {
  border-color: var(--island-border, rgba(255, 255, 255, 0.86));
  background:
    radial-gradient(circle at 18% 24%, rgba(20, 166, 198, 0.30) 0%, transparent 48%),
    radial-gradient(circle at 82% 76%, rgba(22, 174, 124, 0.26) 0%, transparent 50%),
    repeating-linear-gradient(
      135deg,
      rgba(14, 132, 142, 0.22) 0px,
      rgba(14, 132, 142, 0.22) 10px,
      rgba(255, 255, 255, 0.45) 10px,
      rgba(255, 255, 255, 0.45) 22px
    ),
    linear-gradient(125deg, #c8eef6 0%, #e2f8f1 50%, #c2e7f7 100%);
}

.settings-keycap-preview-strip--dark {
  background:
    radial-gradient(circle at 18% 24%, rgba(42, 186, 218, 0.30) 0%, transparent 48%),
    radial-gradient(circle at 82% 76%, rgba(36, 198, 138, 0.28) 0%, transparent 50%),
    repeating-linear-gradient(
      135deg,
      rgba(64, 214, 174, 0.22) 0px,
      rgba(64, 214, 174, 0.22) 10px,
      rgba(6, 16, 14, 0.32) 10px,
      rgba(6, 16, 14, 0.32) 22px
    ),
    linear-gradient(125deg, #0b2421 0%, #103242 52%, #0d2b24 100%);
}

.settings-keycap-preview-label {
  color: var(--txt-1, var(--app-text-primary, #132921));
}

.settings-quote-preview-box {
  border-color: var(--bento-border, var(--app-border-soft, rgba(255, 255, 255, 0.92)));
  background: var(--chat-bg, var(--app-surface-soft, rgba(251, 254, 253, 0.60)));
}

.settings-quote-preview-bubble {
  border-radius: 16px 16px 6px 16px;
  background: var(--sent-bg, linear-gradient(155deg, rgba(204, 246, 224, 0.86) 0%, rgba(174, 236, 206, 0.72) 100%));
  color: var(--sent-txt, #0f2e22);
  border: 1px solid var(--sent-border, rgba(255, 255, 255, 0.82));
  outline: 1px solid var(--sent-outer-line, rgba(16, 128, 86, 0.14));
  box-shadow: var(--sent-shadow, 0 8px 22px rgba(18, 126, 86, 0.13), inset 0 1.5px 0 rgba(255, 255, 255, 0.88));
}

.voice-setting-focus:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: 2px;
}

.settings-switch {
  width: 44px;
  height: 24px;
  border-radius: 999px;
  padding: 2px;
  transition: background-color 0.16s ease, opacity 0.16s ease, filter 0.16s ease;
}

.settings-switch--on {
  background-color: var(--accent, #0e8254);
}

.settings-switch--off {
  background-color: var(--track-bg, rgba(164, 194, 184, 0.55));
}

.settings-switch-thumb {
  display: block;
  height: 20px;
  width: 20px;
  border-radius: 999px;
  background: #fff;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.24);
  transition: transform 0.16s ease;
}

/* 自定义右侧滚动条 */
.scrollbar-custom::-webkit-scrollbar {
  width: 6px;
  height: 6px;
}
.scrollbar-custom::-webkit-scrollbar-track {
  background: transparent;
}
.scrollbar-custom::-webkit-scrollbar-thumb {
  background: rgba(88, 126, 112, 0.24);
  border-radius: 8px;
}
.scrollbar-custom::-webkit-scrollbar-thumb:hover {
  background: rgba(88, 126, 112, 0.38);
}
</style>
