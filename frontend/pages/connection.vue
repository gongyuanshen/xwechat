<template>
  <main class="theme-scope theme-page min-h-full px-4 py-6 sm:px-8 sm:py-10" data-testid="connection-wizard">
    <div class="mx-auto max-w-4xl space-y-5">
      <header class="space-y-2">
        <NuxtLink to="/" class="text-sm text-[var(--app-text-secondary)] underline">返回首页</NuxtLink>
        <h1 class="text-2xl font-semibold text-[var(--app-text-primary)]">连接与数据准备</h1>
        <p class="text-sm text-[var(--app-text-secondary)]">首次使用可检测本机微信目录。已有资料可直接选择账号，分别检查读取、同步和发送状态。</p>
      </header>

      <section class="space-y-4 rounded-xl border border-[var(--app-border)] bg-[var(--app-surface-bg)] p-4 sm:p-6" aria-label="连接步骤">
        <Stepper :steps="steps" :current-step="-1" />
        <div class="flex flex-wrap items-center gap-3">
          <button type="button" class="connection-action" data-testid="connection-discover"
            :disabled="discovery.loading || opening" @click="discover">检测运行中的微信</button>
          <span role="status" class="text-sm text-[var(--app-text-secondary)]">
            <template v-if="discovery.loading">正在核对本机微信目录…</template>
            <template v-else-if="discovery.result">
              <template v-if="!discovery.result.running">当前 Windows 会话未发现微信，请启动并登录后重新检测。</template>
              <template v-else-if="!discovery.result.directories.length">微信正在运行，但未确认资料目录。请核对登录状态或手动选择目录。</template>
              <template v-else>发现 {{ discovery.result.directories.length }} 个候选目录。请核对后选择，仅预填路径，不切换账号。</template>
            </template>
          </span>
          <NuxtLink v-if="discovery.error || discovery.result" to="/detection-result" class="text-sm underline">手动选择目录</NuxtLink>
        </div>
        <ErrorNotice v-if="discovery.error" :message="discovery.error.message" :code="discovery.error.code"
          :mask-message="privacy.privacyMode" compact />
        <ul v-if="discovery.result?.directories.length" class="space-y-2">
          <li v-for="path in discovery.result.directories" :key="path" class="flex flex-wrap items-center gap-3">
            <span class="min-w-0 flex-1 break-all text-sm" :class="{ 'privacy-blur': privacy.privacyMode }">{{ path }}\db_storage</span>
            <button type="button" class="connection-action" data-testid="connection-use-directory" :disabled="opening"
              @click="useDirectory(path)">使用此目录</button>
          </li>
        </ul>
        <div class="flex flex-wrap items-center gap-3">
          <label for="connection-account" class="text-sm font-medium">资料账号</label>
          <select id="connection-account" v-model="selected" :disabled="accounts.loading || !!accounts.error || opening"
            class="min-w-36 rounded-md border border-[var(--app-border)] bg-[var(--app-surface-bg)] px-3 py-2 text-sm"
            :class="{ 'privacy-blur': privacy.privacyMode }">
            <option value="">请选择账号</option>
            <option v-for="name in accounts.accounts" :key="name" :value="name">{{ name }}</option>
          </select>
          <button type="button" class="connection-action" :disabled="accounts.loading || opening" @click="refreshAccounts">刷新账号列表</button>
          <NuxtLink to="/import" class="connection-action">导入已有备份</NuxtLink>
        </div>
        <ErrorNotice v-if="accounts.error" :message="accounts.error" :mask-message="privacy.privacyMode" compact />
        <p v-else-if="accounts.loading" role="status" class="text-sm">正在加载资料账号…</p>
        <p v-else-if="accounts.loaded && !accounts.accounts.length" class="text-sm" data-testid="connection-no-accounts">
          尚无资料账号。可从微信目录准备数据，也可导入已有备份。
        </p>
      </section>

      <div class="grid items-start gap-4 sm:grid-cols-2">
        <section class="connection-card" aria-labelledby="connection-reader" data-testid="connection-read">
          <div class="flex flex-wrap items-center gap-2">
            <h2 id="connection-reader" class="font-semibold">读取通道</h2>
            <span class="connection-badge" data-testid="connection-read-badge" role="status">{{ readLabel }}</span>
          </div>
          <ErrorNotice v-if="read.error || read.result?.refreshFailure"
            :message="(read.error ?? read.result.refreshFailure).message" :code="(read.error ?? read.result.refreshFailure).code"
            :mask-message="privacy.privacyMode" compact />
          <p v-if="read.result?.unavailableReason" class="text-sm text-[var(--app-text-secondary)]">{{ read.result.unavailableReason }}</p>
          <dl v-if="read.result" class="space-y-1 text-sm text-[var(--app-text-secondary)]">
            <div class="flex flex-wrap gap-2"><dt>密钥：</dt><dd><span data-testid="connection-key-result" role="status">{{ steps[1].subtitle }}</span></dd></div>
            <div class="flex flex-wrap gap-2"><dt>快照：</dt><dd>{{ steps[2].subtitle }}</dd></div>
          </dl>
          <p class="text-sm" data-testid="connection-listener">消息监听 · 持续同步：{{ listener }}</p>
          <ErrorNotice v-if="keyCheck.error" :message="keyCheck.error.message" :code="keyCheck.error.code"
            :mask-message="privacy.privacyMode" compact />
          <p v-if="keyCheck.result?.action" class="text-sm text-[var(--app-text-secondary)]">{{ keyCheck.result.action }}</p>
          <div class="flex flex-wrap gap-2">
            <button type="button" class="connection-action" data-testid="connection-check-read" :disabled="!account || accounts.loading || read.loading" @click="check('read')">重查读取状态</button>
            <button type="button" class="connection-action" data-testid="connection-check-key" :disabled="!canCheckKey || keyCheck.loading" @click="check('key')">校验已保存密钥</button>
            <button type="button" class="connection-action" data-testid="connection-open-chat" :disabled="!canOpenChat || opening" @click="openChat">查看聊天记录</button>
          </div>
          <ErrorNotice v-if="navigationError" :message="navigationError" :mask-message="privacy.privacyMode" compact />
        </section>

        <section class="connection-card" aria-labelledby="connection-sender" data-testid="connection-send">
          <div class="flex flex-wrap items-center gap-2">
            <h2 id="connection-sender" class="font-semibold">发送通道</h2>
            <span class="connection-badge" data-testid="connection-send-badge" role="status">{{ steps[3].subtitle }}</span>
          </div>
          <p class="text-sm text-[var(--app-text-secondary)]">读取发送状态只查看已有报告。通道自检会连接微信进程，不发消息。实际发送需要另行确认。</p>
          <ErrorNotice v-if="send.error" :message="send.error.message" :code="send.error.code" :mask-message="privacy.privacyMode" compact />
          <ErrorNotice v-else-if="send.result?.code" :message="send.result.action" :code="send.result.code" compact />
          <p v-else-if="send.result?.action" class="text-sm text-[var(--app-text-secondary)]">{{ send.result.action }}</p>
          <div class="flex flex-wrap gap-2">
            <button type="button" class="connection-action" data-testid="connection-check-send" :disabled="!account || send.loading || probe.loading || testing" @click="check('send')">读取发送状态</button>
            <button type="button" class="connection-action" data-testid="connection-probe" :disabled="!account || send.loading || probe.loading || testing" @click="check('probe')">自检（不发送）</button>
          </div>
          <p role="status" class="text-sm" data-testid="connection-probe-result">本次自检 · {{ probe.loading ? '检测中' : probe.error ? '检测失败' : probe.result?.subtitle ?? '未执行' }}</p>
          <ErrorNotice v-if="probe.error" message="自检阶段未取得有效报告，请核对登录账号与微信进程。" compact />
          <ConnectionSendTest v-if="account && !privacy.privacyMode" :key="account" :account="account"
            :checking="!!send.loading || !!probe.loading" @submitting="testing = $event" />
          <p v-else class="text-sm">实发回执 · {{ account ? '隐私模式下不可测试' : '请先选择账号' }}</p>
        </section>
      </div>
    </div>
  </main>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { isNavigationFailure } from 'vue-router'
import Stepper from '~/components/Stepper.vue'
import ErrorNotice from '~/components/ErrorNotice.vue'
import ConnectionSendTest from '~/components/ConnectionSendTest.vue'
import { useDesktopSuspended } from '~/composables/useDesktopSuspended'
import { useApi } from '~/composables/useApi'
import { useChatAccountsStore } from '~/stores/chatAccounts'
import { usePrivacyStore } from '~/stores/privacy'
import { connectionSteps, keyConnectionEvidence, readConnectionEvidence, runningDirectories, sendConnectionEvidence } from '~/utils/connectionWizard'

useHead({ title: '连接与数据准备 - xwechat' })
const accounts = useChatAccountsStore()
const privacy = usePrivacyStore()
const api = useApi()
const router = useRouter()
const selected = ref('')
const suspended = useDesktopSuspended()
const account = computed(() => !suspended.value && !accounts.loading && !accounts.error && accounts.accounts.includes(selected.value) ? selected.value : '')
const read = ref({})
const send = ref({})
const probe = ref({}), testing = ref(false)
const keyCheck = ref({})
const discovery = ref({})
const checks = { read, send, probe, key: keyCheck }
const pending = { read: null, send: null, probe: null, key: null, discovery: null }
const opening = ref(false)
const navigationError = ref('')
const steps = computed(() => connectionSteps({ read: read.value, send: send.value, keyCheck: keyCheck.value, discovery: discovery.value }))
const readLabel = computed(() => {
  if (read.value.loading) return '检查中'
  if (read.value.error) return '检查失败'
  if (!read.value.result) return '未检查'
  return read.value.result.readable ? '本地可读' : '本地不可读'
})
const listener = computed(() => {
  if (read.value.error) return '状态读取失败'
  const state = read.value.result
  if (!state) return read.value.loading ? '检查中' : '未检查'
  if (!state.configured) return '无实时来源'
  if (state.refreshFailure) return '同步出错'
  return state.enabled ? (state.running ? '已开启，正在同步' : '已开启') : '未开启'
})
const canOpenChat = computed(() => !accounts.loading && read.value.result?.account === account.value && read.value.result.readable)
const canCheckKey = computed(() => !accounts.loading && read.value.result?.account === account.value &&
  read.value.result.configured && read.value.result.keyPresent)

// ofetch skips its timeout when the caller supplies a cancellation signal.
const checkSignal = request => AbortSignal.any([request.signal, AbortSignal.timeout(15_000)])
const checkError = (signal, error) => signal.reason?.name === 'TimeoutError'
  ? new Error('连接检测超时，请检查 xwechat 后端是否仍在运行。', { cause: error })
  : error

async function discover() {
  pending.discovery?.abort()
  const request = new AbortController()
  const signal = checkSignal(request)
  pending.discovery = request
  discovery.value = { loading: true }
  try {
    const result = runningDirectories(await api.discoverWechat({ signal }))
    if (pending.discovery === request) discovery.value = { result }
  } catch (error) {
    if (pending.discovery === request) discovery.value = { error: checkError(signal, error) }
  } finally {
    if (pending.discovery === request) pending.discovery = null
  }
}

async function useDirectory(path) {
  if (opening.value || !discovery.value.result?.directories.includes(path)) return
  opening.value = true
  const selection = JSON.stringify({ data_dir: path })
  let stored = false
  try {
    sessionStorage.setItem('selectedAccount', selection)
    stored = true
    if (isNavigationFailure(await router.push('/decrypt'))) throw new Error('未能打开数据准备页')
  } catch (error) {
    discovery.value = { error }
    if (stored && sessionStorage.getItem('selectedAccount') === selection) sessionStorage.removeItem('selectedAccount')
  } finally { opening.value = false }
}

async function check(kind) {
  const owner = account.value
  if (!owner || (kind === 'key' && (!canCheckKey.value || keyCheck.value.loading))) return
  if (kind === 'read') clearKeyCheck()
  pending[kind]?.abort()
  const request = new AbortController()
  const signal = checkSignal(request)
  pending[kind] = request
  const isCurrent = () => pending[kind] === request && account.value === owner && !request.signal.aborted
  checks[kind].value = { loading: true }
  if (kind === 'probe') send.value = { loading: true }
  try {
    const params = { account: owner, signal }
    const result = kind === 'read'
      ? readConnectionEvidence(owner, ...await Promise.all([api.getChatAccountInfo(params), api.getSnapshotRefreshStatus(params)]))
      : kind === 'key' ? keyConnectionEvidence(owner, await api.checkSavedDatabaseKey(params))
        : sendConnectionEvidence(await (kind === 'probe' ? api.probeNativeSend(params) : api.getChatSendStatus(params)))
    if (isCurrent()) {
      checks[kind].value = { result }
      if (kind === 'probe') send.value = { result }
    }
  } catch (error) {
    if (isCurrent()) {
      checks[kind].value = { error: checkError(signal, error) }
      if (kind === 'probe') send.value = {}
    }
    request.abort()
  } finally {
    if (pending[kind] === request) pending[kind] = null
  }
}

function clearKeyCheck() {
  pending.key?.abort()
  pending.key = null
  keyCheck.value = {}
}

function cancelChecks() {
  pending.discovery?.abort()
  pending.discovery = null
  discovery.value = {}
  pending.read?.abort()
  pending.send?.abort()
  pending.probe?.abort()
  pending.read = pending.send = pending.probe = null
  clearKeyCheck()
}

watch(account, value => {
  cancelChecks()
  read.value = {}
  send.value = {}
  probe.value = {}
  testing.value = false
  navigationError.value = ''
  if (value) void check('read')
}, { flush: 'sync' })

function refreshAccounts() {
  cancelChecks()
  // Loading invalidates the account; only the account watcher starts its next read.
  return accounts.ensureLoaded({ force: true })
}

async function openChat() {
  if (!canOpenChat.value || opening.value) return
  const owner = account.value
  opening.value = true
  navigationError.value = ''
  try {
    accounts.setSelectedAccount(owner)
    if (isNavigationFailure(await router.push('/chat'))) throw new Error('未能打开聊天记录')
  } catch (error) {
    if (owner === account.value) navigationError.value = error.message
  } finally { opening.value = false }
}

onMounted(() => accounts.ensureLoaded())
onBeforeUnmount(cancelChecks)
</script>

<style scoped>
.connection-card { display: grid; justify-items: start; gap: .75rem; border: 1px solid var(--app-border); border-radius: .75rem; background: var(--app-surface-bg); padding: 1rem; }
.connection-badge { border-radius: 1rem; background: var(--app-surface-soft); padding: .2rem .6rem; color: var(--app-text-secondary); font-size: .75rem; }
.connection-action { border: 1px solid var(--app-border); border-radius: .4rem; padding: .4rem .65rem; background: var(--app-surface-soft); font-size: .875rem; }
.connection-action:hover:not(:disabled) { border-color: var(--app-accent); }
.connection-action:focus-visible { outline: 2px solid var(--app-accent); outline-offset: 2px; }
.connection-action:disabled { opacity: .5; }
</style>
