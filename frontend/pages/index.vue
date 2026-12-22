<template>
  <div class="landing-page theme-scope theme-page scrollbar-custom h-full min-h-0 overflow-auto">
    <main class="landing-content">
      <header class="landing-topbar">
        <div class="landing-brand">
          <div class="landing-brand-mark" aria-hidden="true">
            <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round">
              <path d="M6.5 6.5 17.5 17.5" />
              <path d="M17.5 6.5 6.5 17.5" />
            </svg>
          </div>
          <div class="landing-brand-text">
            <p class="landing-brand-name">xwechat</p>
            <p class="landing-brand-description">微信记录整理与备份</p>
          </div>
        </div>

        <div class="landing-privacy-pill">
          <ShieldCheck aria-hidden="true" :size="14" :stroke-width="2" />
          <span>全流程本地离线处理</span>
        </div>
      </header>

      <section class="landing-workspace" aria-labelledby="landing-title">
        <div class="landing-start">
          <div class="landing-start-main">
            <div class="landing-eyebrow">
              <span class="landing-eyebrow-dot" aria-hidden="true" />
              <span>本机数据向导</span>
            </div>

            <h1 id="landing-title">整理你的微信记录</h1>
            <p class="landing-description">
              从检测本机数据开始，自动完成目录发现与安全解密；<br class="hidden sm:inline" />也可以直接接入已有备份，随时回看与归档。
            </p>

            <ol class="landing-steps" aria-label="本机数据整理流程">
              <li class="landing-step-item">
                <span class="landing-step-badge"><Search aria-hidden="true" :size="15" :stroke-width="2" /></span>
                <span class="landing-step-meta">
                  <small>01</small>
                  <strong>检测</strong>
                </span>
              </li>
              <li class="landing-step-sep" aria-hidden="true">
                <ChevronRight :size="15" :stroke-width="1.8" />
              </li>
              <li class="landing-step-item">
                <span class="landing-step-badge"><LockKeyhole aria-hidden="true" :size="15" :stroke-width="2" /></span>
                <span class="landing-step-meta">
                  <small>02</small>
                  <strong>解密</strong>
                </span>
              </li>
              <li class="landing-step-sep" aria-hidden="true">
                <ChevronRight :size="15" :stroke-width="1.8" />
              </li>
              <li class="landing-step-item">
                <span class="landing-step-badge"><MessagesSquare aria-hidden="true" :size="15" :stroke-width="2" /></span>
                <span class="landing-step-meta">
                  <small>03</small>
                  <strong>查看</strong>
                </span>
              </li>
            </ol>

            <div class="landing-cta-row">
              <button type="button" class="landing-primary" @click="startDetection">
                <span>检测本机微信</span>
                <span class="landing-primary-arrow" aria-hidden="true">
                  <ArrowRight :size="17" :stroke-width="2.1" />
                </span>
              </button>
            </div>
          </div>

          <ul class="landing-highlights" aria-label="本地处理说明">
            <li>
              <HardDrive aria-hidden="true" :size="15" :stroke-width="1.9" />
              <span>只读解析本机目录，不修改微信原始文件</span>
            </li>
            <li>
              <ShieldCheck aria-hidden="true" :size="15" :stroke-width="1.9" />
              <span>数据留在你的设备中，支持检索、回看与导出</span>
            </li>
          </ul>
        </div>

        <nav class="landing-actions" aria-label="其他操作">
          <div class="landing-actions-heading">快捷入口</div>

          <NuxtLink to="/connection" class="landing-action landing-action--emerald">
            <span class="landing-action-badge" aria-hidden="true">
              <Search :size="19" :stroke-width="1.9" />
            </span>
            <div class="landing-action-copy">
              <h2>连接与数据准备</h2>
              <p>检查已有资料的读取、快照和发送状态</p>
            </div>
            <span class="landing-action-arrow" aria-hidden="true">
              <ArrowRight :size="16" :stroke-width="1.9" />
            </span>
          </NuxtLink>

          <NuxtLink to="/import" class="landing-action landing-action--teal">
            <span class="landing-action-badge" aria-hidden="true">
              <FolderInput :size="19" :stroke-width="1.9" />
            </span>
            <div class="landing-action-copy">
              <h2>导入备份</h2>
              <p>接入已有的本地备份目录</p>
            </div>
            <span class="landing-action-arrow" aria-hidden="true">
              <ArrowRight :size="16" :stroke-width="1.9" />
            </span>
          </NuxtLink>

          <NuxtLink to="/chat" class="landing-action landing-action--jade">
            <span class="landing-action-badge" aria-hidden="true">
              <MessagesSquare :size="19" :stroke-width="1.9" />
            </span>
            <div class="landing-action-copy">
              <h2>回看聊天</h2>
              <p>浏览会话，搜索需要的记录</p>
            </div>
            <span class="landing-action-arrow" aria-hidden="true">
              <ArrowRight :size="16" :stroke-width="1.9" />
            </span>
          </NuxtLink>

          <button type="button" class="landing-action landing-action--amber" aria-haspopup="dialog" @click="openExportDialog">
            <span class="landing-action-badge" aria-hidden="true">
              <Archive :size="19" :stroke-width="1.9" />
            </span>
            <div class="landing-action-copy">
              <h2>导出归档</h2>
              <p>打包账号的数据库与资源文件</p>
            </div>
            <span class="landing-action-arrow" aria-hidden="true">
              <ArrowRight :size="16" :stroke-width="1.9" />
            </span>
          </button>
        </nav>
      </section>
    </main>

    <LazyGlobalExportDialog v-if="exportDialogOpen" :open="exportDialogOpen" @close="closeExportDialog" />
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { Archive, ArrowRight, ChevronRight, FolderInput, HardDrive, LockKeyhole, MessagesSquare, Search, ShieldCheck } from '@lucide/vue'
import { useApi } from '~/composables/useApi'
import { DESKTOP_SETTING_DEFAULT_TO_CHAT_KEY, readLocalBoolSetting } from '~/lib/desktop-settings'

const { listChatAccounts } = useApi()
const router = useRouter()
const exportDialogOpen = ref(false)

// Capture the initial render in setup, before hydration ends. Later visits to Home are intentional.
let startupPending = useNuxtApp().isHydrating
onBeforeRouteLeave(() => { startupPending = false })

onMounted(async () => {
  if (!startupPending || !readLocalBoolSetting(DESKTOP_SETTING_DEFAULT_TO_CHAT_KEY, true)) return

  try {
    const resp = await listChatAccounts()
    const accounts = resp?.accounts || []
    if (startupPending && accounts.length) await router.replace('/chat')
  } catch (error) {
    console.warn('启动时自动进入聊天页失败：', error)
  }
})

const openExportDialog = () => {
  exportDialogOpen.value = true
}

const closeExportDialog = () => {
  exportDialogOpen.value = false
}

const startDetection = async () => {
  await navigateTo('/detection-result')
}
</script>

<style scoped>
.landing-page {
  position: relative;
  padding-inline: clamp(20px, 4.5vw, 56px);
  color: var(--txt-1, var(--app-text-primary));
  background:
    radial-gradient(62% 54% at 14% 12%, rgba(28, 192, 122, 0.13) 0%, transparent 66%),
    radial-gradient(48% 50% at 88% 82%, rgba(42, 168, 198, 0.11) 0%, transparent 68%),
    radial-gradient(40% 38% at 78% 14%, rgba(214, 152, 68, 0.07) 0%, transparent 64%);
}

html[data-theme='dark'] .landing-page {
  background:
    radial-gradient(62% 54% at 14% 12%, rgba(36, 184, 122, 0.14) 0%, transparent 66%),
    radial-gradient(48% 50% at 88% 82%, rgba(30, 140, 168, 0.12) 0%, transparent 68%),
    radial-gradient(40% 38% at 78% 14%, rgba(214, 148, 72, 0.08) 0%, transparent 64%);
}

.landing-content {
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 20px;
  width: min(100%, 1020px);
  min-height: 100%;
  margin-inline: auto;
  padding-block: clamp(24px, 4vh, 44px);
}

.landing-topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}

.landing-brand {
  display: flex;
  align-items: center;
  gap: 13px;
}

.landing-brand-mark {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 42px;
  height: 42px;
  border-radius: 13px;
  color: #ffffff;
  background: linear-gradient(138deg, #24ce86 0%, #0e8d59 100%);
  border: 1px solid rgba(255, 255, 255, 0.42);
  box-shadow:
    0 10px 22px rgba(14, 138, 88, 0.28),
    0 2px 6px rgba(14, 102, 66, 0.16),
    inset 0 1.5px 0 rgba(255, 255, 255, 0.46);
  flex-shrink: 0;
}

html[data-theme='dark'] .landing-brand-mark {
  border-color: rgba(176, 255, 224, 0.28);
  box-shadow:
    0 10px 24px rgba(0, 0, 0, 0.42),
    0 0 18px rgba(42, 198, 132, 0.22),
    inset 0 1.5px 0 rgba(210, 255, 236, 0.34);
}

.landing-brand-text {
  min-width: 0;
}

.landing-brand-name {
  font-size: 18px;
  font-weight: 700;
  line-height: 1.25;
  letter-spacing: -0.02em;
  color: var(--txt-1, var(--app-text-primary));
}

.landing-brand-description {
  margin-top: 2px;
  color: var(--txt-2, var(--app-text-secondary));
  font-size: 12.5px;
  line-height: 1.4;
}

.landing-privacy-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 13px;
  border-radius: 999px;
  border: 1px solid var(--island-border, var(--app-border));
  background: var(--bento-bg, rgba(255, 255, 255, 0.72));
  color: var(--txt-2, var(--app-text-secondary));
  font-size: 12px;
  font-weight: 500;
  box-shadow: 0 4px 12px rgba(16, 86, 66, 0.06), inset 0 1px 0 var(--rim-top, rgba(255, 255, 255, 0.85));
}

.landing-privacy-pill svg {
  color: var(--accent, #0e8254);
  flex-shrink: 0;
}

.landing-workspace {
  display: grid;
  grid-template-columns: minmax(0, 1.12fr) minmax(0, 1fr);
  overflow: hidden;
  border-radius: 24px;
  border: 1px solid var(--island-border, var(--app-border));
  background: var(--modal-bg, rgba(249, 253, 251, 0.94));
  box-shadow:
    0 24px 60px rgba(14, 72, 60, 0.11),
    0 4px 14px rgba(14, 72, 60, 0.05),
    inset 0 1.5px 0 var(--rim-top, rgba(255, 255, 255, 0.9));
}

html[data-theme='dark'] .landing-workspace {
  box-shadow:
    0 24px 64px rgba(0, 0, 0, 0.44),
    0 4px 16px rgba(0, 0, 0, 0.24),
    inset 0 1.5px 0 var(--rim-top, rgba(255, 255, 255, 0.16));
}

.landing-start {
  position: relative;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 28px;
  padding: 40px 42px 34px;
  background:
    radial-gradient(92% 78% at 0% 0%, rgba(28, 192, 122, 0.09) 0%, transparent 62%),
    linear-gradient(165deg, rgba(255, 255, 255, 0.52) 0%, rgba(244, 251, 248, 0.18) 100%);
}

html[data-theme='dark'] .landing-start {
  background:
    radial-gradient(92% 78% at 0% 0%, rgba(76, 212, 150, 0.10) 0%, transparent 62%),
    linear-gradient(165deg, rgba(36, 56, 48, 0.34) 0%, rgba(20, 33, 28, 0.10) 100%);
}

.landing-eyebrow {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 4px 11px;
  border-radius: 999px;
  background: var(--accent-soft, rgba(18, 158, 104, 0.14));
  color: var(--accent, #0e8254);
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.02em;
}

.landing-eyebrow-dot {
  width: 6px;
  height: 6px;
  border-radius: 999px;
  background: var(--accent, #0e8254);
  box-shadow: 0 0 0 3px rgba(18, 158, 104, 0.18);
}

.landing-start h1 {
  margin-top: 16px;
  font-size: clamp(28px, 3vw, 34px);
  font-weight: 700;
  line-height: 1.28;
  letter-spacing: -0.028em;
  color: var(--txt-1, var(--app-text-primary));
  text-wrap: balance;
}

.landing-description {
  margin-top: 12px;
  color: var(--txt-2, var(--app-text-secondary));
  font-size: 14.5px;
  line-height: 1.75;
}

.landing-steps {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  margin-block: 26px 28px;
  padding: 10px 12px;
  border-radius: 16px;
  border: 1px solid var(--hairline, rgba(22, 70, 56, 0.09));
  background: var(--track-bg, rgba(202, 228, 220, 0.38));
  box-shadow: var(--track-shadow, inset 0 1.5px 4px rgba(16, 62, 50, 0.07));
}

.landing-step-item {
  display: flex;
  align-items: center;
  gap: 9px;
  min-width: 0;
  flex: 1;
  padding: 7px 10px;
  border-radius: 12px;
  background: var(--bento-bg, rgba(255, 255, 255, 0.78));
  border: 1px solid var(--bento-border, rgba(255, 255, 255, 0.92));
  box-shadow: 0 2px 6px rgba(16, 78, 58, 0.05);
}

.landing-step-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  border-radius: 9px;
  background: var(--accent-soft, rgba(18, 158, 104, 0.14));
  color: var(--accent, #0e8254);
  flex-shrink: 0;
}

.landing-step-meta {
  display: flex;
  flex-direction: column;
  min-width: 0;
  line-height: 1.2;
}

.landing-step-meta small {
  font-size: 10px;
  font-weight: 600;
  letter-spacing: 0.06em;
  color: var(--txt-3, #69837a);
}

.landing-step-meta strong {
  margin-top: 1px;
  font-size: 13px;
  font-weight: 600;
  color: var(--txt-1, #132921);
}

.landing-step-sep {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: var(--txt-3, #69837a);
  opacity: 0.75;
  flex-shrink: 0;
}

.landing-cta-row {
  display: flex;
  align-items: center;
  gap: 12px;
}

.landing-primary {
  display: inline-flex;
  align-items: center;
  justify-content: space-between;
  gap: 18px;
  min-width: 212px;
  min-height: 50px;
  padding: 6px 8px 6px 22px;
  border-radius: 14px;
  border: 1px solid rgba(255, 255, 255, 0.36);
  background: linear-gradient(135deg, #1dc27c 0%, #0d8956 100%);
  color: #ffffff;
  font-size: 15px;
  font-weight: 600;
  letter-spacing: 0.01em;
  white-space: nowrap;
  cursor: pointer;
  box-shadow:
    0 12px 26px rgba(14, 134, 86, 0.30),
    0 2px 6px rgba(14, 100, 64, 0.18),
    inset 0 1.5px 0 rgba(255, 255, 255, 0.38);
  transition: transform 180ms cubic-bezier(0.22, 1, 0.36, 1), box-shadow 180ms ease, filter 180ms ease;
}

.landing-primary:hover {
  transform: translateY(-1.5px);
  filter: brightness(1.04);
  box-shadow:
    0 16px 32px rgba(14, 134, 86, 0.36),
    0 4px 10px rgba(14, 100, 64, 0.20),
    inset 0 1.5px 0 rgba(255, 255, 255, 0.48);
}

.landing-primary:active {
  transform: translateY(0) scale(0.985);
}

.landing-primary-arrow {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 34px;
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.18);
  transition: transform 180ms cubic-bezier(0.22, 1, 0.36, 1), background-color 180ms ease;
}

.landing-primary:hover .landing-primary-arrow {
  transform: translateX(2px);
  background: rgba(255, 255, 255, 0.26);
}

.landing-highlights {
  display: flex;
  flex-direction: column;
  gap: 9px;
  padding-top: 20px;
  border-top: 1px solid var(--hairline, rgba(22, 70, 56, 0.09));
}

.landing-highlights li {
  display: flex;
  align-items: center;
  gap: 9px;
  font-size: 12.5px;
  line-height: 1.5;
  color: var(--txt-2, var(--app-text-secondary));
}

.landing-highlights svg {
  color: var(--accent, #0e8254);
  opacity: 0.88;
  flex-shrink: 0;
}

.landing-actions {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 24px 26px 26px;
  border-left: 1px solid var(--hairline, rgba(22, 70, 56, 0.09));
  background: var(--drawer-bg, rgba(242, 250, 246, 0.56));
}

.landing-actions-heading {
  padding-inline: 4px;
  margin-bottom: 2px;
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.06em;
  color: var(--txt-3, #69837a);
}

.landing-action {
  display: flex;
  align-items: center;
  gap: 14px;
  width: 100%;
  min-height: 82px;
  padding: 15px 16px;
  border-radius: 16px;
  border: 1px solid var(--bento-border, rgba(255, 255, 255, 0.9));
  background: var(--bento-bg, rgba(255, 255, 255, 0.78));
  box-shadow:
    var(--bento-shadow, 0 6px 16px rgba(18, 96, 74, 0.06)),
    inset 0 1px 0 var(--rim-top, rgba(255, 255, 255, 0.86));
  text-align: left;
  text-decoration: none;
  color: inherit;
  cursor: pointer;
  transition: transform 180ms cubic-bezier(0.22, 1, 0.36, 1), border-color 180ms ease, box-shadow 180ms ease, background-color 180ms ease;
}

.landing-action:hover {
  transform: translateY(-1.5px);
  border-color: color-mix(in srgb, var(--accent, #0e8254) 36%, var(--bento-border, #dce7e2));
  box-shadow:
    0 12px 26px rgba(16, 108, 78, 0.11),
    0 2px 6px rgba(16, 86, 66, 0.05),
    inset 0 1px 0 var(--rim-top, rgba(255, 255, 255, 0.92));
}

html[data-theme='dark'] .landing-action:hover {
  background: rgba(42, 64, 56, 0.82);
  box-shadow:
    0 12px 28px rgba(0, 0, 0, 0.36),
    inset 0 1px 0 rgba(255, 255, 255, 0.14);
}

.landing-action:active {
  transform: translateY(0) scale(0.99);
}

.landing-action-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 42px;
  height: 42px;
  border-radius: 12px;
  flex-shrink: 0;
  transition: transform 180ms cubic-bezier(0.22, 1, 0.36, 1);
}

.landing-action:hover .landing-action-badge {
  transform: scale(1.04);
}

.landing-action--emerald .landing-action-badge {
  background: rgba(16, 163, 104, 0.13);
  color: #0e8756;
}

.landing-action--teal .landing-action-badge {
  background: rgba(20, 148, 174, 0.13);
  color: #0f7a92;
}

.landing-action--jade .landing-action-badge {
  background: rgba(34, 176, 114, 0.14);
  color: #158255;
}

.landing-action--amber .landing-action-badge {
  background: rgba(208, 128, 38, 0.13);
  color: #b5661a;
}

html[data-theme='dark'] .landing-action--emerald .landing-action-badge {
  background: rgba(76, 212, 150, 0.16);
  color: #5ee0a4;
}

html[data-theme='dark'] .landing-action--teal .landing-action-badge {
  background: rgba(72, 198, 224, 0.16);
  color: #6bd5eb;
}

html[data-theme='dark'] .landing-action--jade .landing-action-badge {
  background: rgba(84, 218, 154, 0.16);
  color: #6ee4ae;
}

html[data-theme='dark'] .landing-action--amber .landing-action-badge {
  background: rgba(244, 194, 132, 0.16);
  color: #f4c284;
}

.landing-action-copy {
  flex: 1;
  min-width: 0;
}

.landing-action h2 {
  font-size: 15px;
  font-weight: 600;
  line-height: 1.4;
  color: var(--txt-1, var(--app-text-primary));
}

.landing-action p {
  margin-top: 3px;
  color: var(--txt-2, var(--app-text-secondary));
  font-size: 12.5px;
  line-height: 1.55;
}

.landing-action-arrow {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  border-radius: 999px;
  color: var(--txt-3, #69837a);
  background: transparent;
  flex-shrink: 0;
  transition: transform 180ms cubic-bezier(0.22, 1, 0.36, 1), color 180ms ease, background-color 180ms ease;
}

.landing-action:hover .landing-action-arrow {
  transform: translateX(3px);
  color: var(--accent, #0e8254);
  background: var(--accent-soft, rgba(18, 158, 104, 0.12));
}

.landing-primary:focus-visible,
.landing-action:focus-visible {
  outline: 2px solid var(--accent, var(--chat-focus-ring));
  outline-offset: 3px;
}

@media (max-width: 820px) {
  .landing-content { gap: 18px; padding-block: 24px; }
  .landing-workspace { grid-template-columns: 1fr; }
  .landing-start { padding: 28px 24px; gap: 22px; }
  .landing-actions { padding: 20px; border-left: 0; border-top: 1px solid var(--hairline, var(--app-border)); }
  .landing-primary { width: 100%; }
}

@media (max-width: 500px) {
  .landing-steps { flex-direction: column; align-items: stretch; }
  .landing-step-sep { display: none; }
}

@media (prefers-reduced-motion: reduce) {
  .landing-primary,
  .landing-primary-arrow,
  .landing-action,
  .landing-action-badge,
  .landing-action-arrow {
    transition: none;
  }
}
</style>
