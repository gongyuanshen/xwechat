<template>
  <div
    class="message-row mb-4"
    :class="{
      'message-locate-highlight': (highlightServerIdStr && message.serverIdStr && highlightServerIdStr === message.serverIdStr)
        || (!!highlightMessageId && highlightMessageId === message.id)
    }"
    :data-server-id="message.serverIdStr || ''"
    :data-msg-id="message.id"
    :data-create-time="message.createTime"
  >
    <div v-if="showTimeDivider" class="flex justify-center mb-3">
      <div class="message-time-divider px-2.5 py-0.5 text-xs">
        {{ timeDivider }}
      </div>
    </div>

    <div v-if="message.renderType === 'system'" class="flex justify-center">
      <div class="message-time-divider px-2.5 py-0.5 text-xs">
        {{ message.content }}
        <span v-if="message.revokeOriginalStatus === 'unresolved'" class="ml-1">· 未匹配到已归档原文</span>
      </div>
    </div>

    <div v-else class="flex items-center" :class="message.isSent ? 'justify-end' : 'justify-start'">
      <div class="message-row-body flex items-start max-w-md" :class="message.isSent ? 'flex-row-reverse' : ''">
        <div
          ref="avatarAnchor"
          class="relative"
          @mouseenter="onMessageAvatarMouseEnter(message)"
          @mouseleave="onMessageAvatarMouseLeave"
        >
          <div class="message-avatar h-[34px] w-[34px] flex-shrink-0 overflow-hidden rounded-md bg-gray-300" :class="[message.isSent ? 'ml-2.5' : 'mr-2.5', { 'privacy-blur': privacyMode }]">
            <div v-if="message.avatar" class="w-full h-full">
              <img
                v-chat-lazy-src="message.avatar"
                :alt="message.sender + '的头像'"
                class="w-full h-full object-cover"
                loading="lazy"
                decoding="async"
                fetchpriority="low"
                referrerpolicy="no-referrer"
                v-chat-media-perf="'message-avatar'"
                @error="onAvatarError($event, message)"
              >
            </div>
            <div
              v-else
              class="w-full h-full flex items-center justify-center text-white text-xs font-bold"
              :style="{ backgroundColor: message.avatarColor || (message.isSent ? '#4B5563' : '#6B7280') }"
            >
              {{ message.sender.charAt(0) }}
            </div>
          </div>
        </div>

        <div
          ref="contentAnchor"
          class="message-content-column flex flex-col relative group"
          :class="message.isSent ? 'items-end' : 'items-start'"
          @contextmenu="openMediaContextMenu($event, message, 'message')"
        >
          <div v-if="message.isGroup && !message.isSent && message.senderDisplayName" class="message-sender-name flex min-w-0 items-center gap-2 text-[11px] mb-1" :class="{ 'privacy-blur': privacyMode }">
            <span class="truncate">{{ message.senderDisplayName }}</span>
            <span v-if="message.senderEnterpriseName" class="shrink-0 text-[#ff8000]">@{{ message.senderEnterpriseName }}</span>
          </div>
          <div
            class="absolute -top-6 z-10 rounded bg-black/70 text-white text-[10px] px-2 py-1 opacity-0 group-hover:opacity-100 transition-opacity pointer-events-none whitespace-nowrap"
            :class="[message.isSent ? 'right-0' : 'left-0', { 'privacy-blur': privacyMode }]"
          >
            {{ message.fullTime }}
          </div>

          <div
            class="flex items-end gap-1.5"
            :class="[message.isSent ? 'flex-row-reverse' : 'flex-row',
                     { 'privacy-blur': privacyMode && message.renderType !== 'text' && message.renderType !== 'quote' }]"
          >
            <MessageContent :message="message" :state="state" />
            <span
              v-if="message.isRevoked"
              class="inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-medium bg-red-50 text-red-600 border border-red-200/60 dark:bg-red-950/40 dark:text-red-400 dark:border-red-800/50 flex-shrink-0 select-none"
            >
              已撤回
            </span>
          </div>

          <AsyncSendReceiptCapsule
            v-if="message.isSent && sendReceipt"
            :class="{ 'privacy-blur': privacyMode }"
            :receipt="sendReceipt"
            :allow-resend="typeof state.manualResendOutgoing === 'function'"
            @review="onReceiptReview"
            @resend="onReceiptResend"
            @dismiss="onReceiptDismiss"
          />

          <AsyncMessageInsightLabel v-if="insightLabels && !message.isSent" :class="{ 'privacy-blur': privacyMode }" :message="message" :labels="insightLabels" />
        </div>
      </div>
    </div>

    <Teleport to="body">
      <div
        v-if="profileCardOpen"
        ref="profileHost"
        class="chat-contact-card-layer fixed z-[160] w-[400px] max-w-[92vw]"
        :style="profileCardStyle"
      >
        <AsyncContactProfileCard :state="state" />
      </div>
    </Teleport>
  </div>
</template>

<script>
import { computed, defineComponent, onBeforeUnmount, ref, toRef, unref, watch } from 'vue'
import MessageContent from '~/components/chat/MessageContent.vue'
import { defineNamedAsyncComponent } from '~/utils/asyncComponent'

const ContactProfileCard = defineNamedAsyncComponent('ContactProfileCard', () => import('~/components/chat/ContactProfileCard.vue'))
const MessageInsightLabel = defineNamedAsyncComponent('MessageInsightLabel', () => import('~/components/chat/MessageInsightLabel.vue'))
const SendReceiptCapsule = defineNamedAsyncComponent('SendReceiptCapsule', () => import('~/components/chat/SendReceiptCapsule.vue'))

export default defineComponent({
  name: 'MessageItem',
  components: {
    AsyncContactProfileCard: ContactProfileCard,
    MessageContent,
    AsyncMessageInsightLabel: MessageInsightLabel,
    AsyncSendReceiptCapsule: SendReceiptCapsule
  },
  props: {
    state: { type: Object, required: true },
    message: { type: Object, required: true },
    showTimeDivider: { type: Boolean, default: false },
    timeDivider: { type: String, default: '' }
  },
  setup(props) {
    const messageRef = toRef(props, 'message')
    const avatarAnchor = ref(null)
    const contentAnchor = ref(null)
    const profileHost = ref(null)
    const initialProfileCardStyle = () => ({ visibility: 'hidden', left: '0px', top: '0px' })
    const profileCardStyle = ref(initialProfileCardStyle())
    const GAP = 8
    const MARGIN = 8
    // 等于 ContactProfileCard .contact-card-body 的 680px 最大高度加上下各 1px 边框
    const CARD_MAX = 682
    let profileObserver = null
    let observedProfileBody = null

    const avatarCardOpen = computed(() => (
      !!unref(props.state?.contactProfileCardOpen)
      && String(unref(props.state?.contactProfileCardMessageId) ?? '') === String(messageRef.value?.id ?? '')
    ))
    const mentionCardOpen = computed(() => (
      typeof props.state?.isMentionContactProfileCardForMessage === 'function'
      && !!props.state.isMentionContactProfileCardForMessage(messageRef.value)
    ))
    const profileCardOpen = computed(() => avatarCardOpen.value || mentionCardOpen.value)

    const positionProfileCard = () => {
      const host = profileHost.value
      const anchorEl = mentionCardOpen.value ? contentAnchor.value : avatarAnchor.value
      if (!host || !anchorEl?.isConnected || typeof window === 'undefined') return

      const bounds = {
        top: MARGIN,
        bottom: window.innerHeight - MARGIN,
        left: MARGIN,
        right: window.innerWidth - MARGIN
      }
      const listEl = anchorEl.closest('.message-list')
      if (listEl) {
        const listRect = listEl.getBoundingClientRect()
        bounds.top = Math.max(bounds.top, listRect.top)
        bounds.bottom = Math.min(bounds.bottom, listRect.bottom)
        bounds.left = Math.max(bounds.left, listRect.left + MARGIN)
        bounds.right = Math.min(bounds.right, listRect.right - MARGIN)
      }

      const anchor = anchorEl.getBoundingClientRect()
      if (anchor.bottom < bounds.top || anchor.top > bounds.bottom) {
        props.state?.closeContactProfileCard?.()
        return
      }

      const body = host.querySelector('.contact-card-body')
      if (profileObserver && body && body !== observedProfileBody) {
        if (observedProfileBody) profileObserver.unobserve(observedProfileBody)
        profileObserver.observe(body)
        observedProfileBody = body
      }
      const natural = Math.min(CARD_MAX, body ? body.scrollHeight + 2 : host.offsetHeight)
      const width = host.offsetWidth
      const below = bounds.bottom - anchor.bottom - GAP
      const above = anchor.top - bounds.top - GAP
      const placeBelow = below >= natural || below >= above
      const space = Math.max(120, placeBelow ? below : above)
      const height = Math.min(natural, space)
      const rawTop = placeBelow ? anchor.bottom + GAP : anchor.top - GAP - height
      const top = Math.max(MARGIN, Math.min(rawTop, window.innerHeight - MARGIN - height))
      const preferredLeft = messageRef.value?.isSent ? anchor.right - width : anchor.left
      const left = Math.max(bounds.left, Math.min(preferredLeft, bounds.right - width))

      const next = {
        left: `${Math.round(left)}px`,
        top: `${Math.round(top)}px`,
        '--contact-profile-max-height': `${Math.max(0, Math.floor(space) - 2)}px`
      }
      const current = profileCardStyle.value
      if (
        current.visibility !== undefined
        || current.left !== next.left
        || current.top !== next.top
        || current['--contact-profile-max-height'] !== next['--contact-profile-max-height']
      ) {
        profileCardStyle.value = next
      }
    }

    const stopProfileCardPositioning = () => {
      profileObserver?.disconnect()
      profileObserver = null
      observedProfileBody = null
      if (typeof window !== 'undefined') {
        window.removeEventListener('scroll', positionProfileCard, true)
        window.removeEventListener('resize', positionProfileCard)
      }
    }

    watch(profileHost, (el) => {
      stopProfileCardPositioning()
      if (!el) {
        profileCardStyle.value = initialProfileCardStyle()
        return
      }
      if (typeof ResizeObserver === 'function') {
        profileObserver = new ResizeObserver(positionProfileCard)
        profileObserver.observe(el)
        const body = el.querySelector('.contact-card-body')
        if (body) {
          profileObserver.observe(body)
          observedProfileBody = body
        }
      }
      positionProfileCard()
      if (typeof window !== 'undefined') {
        window.addEventListener('scroll', positionProfileCard, { capture: true, passive: true })
        window.addEventListener('resize', positionProfileCard)
      }
    }, { flush: 'post' })

    watch(mentionCardOpen, () => {
      if (profileHost.value) positionProfileCard()
    }, { flush: 'post' })

    onBeforeUnmount(stopProfileCardPositioning)

    const sendReceipt = computed(() => {
      const msg = messageRef.value
      if (!msg?.isSent) return null
      if (typeof props.state?.getMessageSendReceipt === 'function') {
        return props.state.getMessageSendReceipt(msg)
      }
      return msg._optimistic ? (msg._sendReceipt || null) : null
    })

    const onReceiptReview = async ({ resolution }) => {
      const receipt = sendReceipt.value
      if (!receipt || typeof props.state?.reviewSendOperation !== 'function') return
      try {
        await props.state.reviewSendOperation({
          account: receipt.account,
          username: receipt.username,
          operationId: receipt.operationId,
          intentId: receipt.intentId,
          resolution
        })
      } catch {
        // Error state is surfaced inline on SendReceiptCapsule via receipt.reviewError.
      }
    }

    const onReceiptResend = () => {
      const receipt = sendReceipt.value
      if (!receipt || typeof props.state?.manualResendOutgoing !== 'function') return
      void props.state.manualResendOutgoing(receipt)
    }

    const onReceiptDismiss = () => {
      const receipt = sendReceipt.value
      if (!receipt || typeof props.state?.dismissOptimisticOutgoing !== 'function') return
      props.state.dismissOptimisticOutgoing(
        receipt.account,
        receipt.username,
        receipt.key || receipt.intentId || receipt.operationId
      )
    }

    return {
      ...props.state,
      avatarAnchor,
      contentAnchor,
      profileHost,
      profileCardOpen,
      profileCardStyle,
      insightLabels: toRef(props.state, 'insightLabels'),
      message: messageRef,
      sendReceipt,
      onReceiptReview,
      onReceiptResend,
      onReceiptDismiss,
      showTimeDivider: toRef(props, 'showTimeDivider'),
      timeDivider: toRef(props, 'timeDivider')
    }
  }
})
</script>

<style scoped>
.chat-contact-card {
  background-color: #f8faf8;
  border: 1px solid #d4dad5;
  color: var(--app-text-primary);
  box-shadow: none;
}

html[data-theme='dark'] .chat-contact-card {
  background-color: #292d2a;
  border-color: #414842;
  box-shadow: none;
}
</style>
