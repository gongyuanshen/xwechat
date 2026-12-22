<template>
  <div class="contacts-page theme-scope theme-page h-screen flex overflow-hidden" style="background-color: var(--app-shell-bg)">
    <div class="flex-1 flex flex-col min-h-0" style="background-color: var(--app-shell-bg)">
      <div class="contacts-workspace">
          <aside class="contacts-directory" aria-label="通讯录">
            <header class="contacts-directory-heading">
              <h1>通讯录</h1>
              <span>共 {{ counts.total }} 位</span>
            </header>
            <div class="contacts-search">
              <div class="flex items-center gap-2">
                <div class="contact-search-wrapper flex-1" :class="{ 'privacy-blur': privacyMode }">
                  <svg class="contact-search-icon" fill="none" stroke="currentColor" viewBox="0 0 16 16">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M7.33333 12.6667C10.2789 12.6667 12.6667 10.2789 12.6667 7.33333C12.6667 4.38781 10.2789 2 7.33333 2C4.38781 2 2 4.38781 2 7.33333C2 10.2789 4.38781 12.6667 7.33333 12.6667Z" />
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M14 14L11.1 11.1" />
                  </svg>
                  <input v-model="searchKeyword" class="contact-search-input" type="search" aria-label="搜索联系人" placeholder="搜索联系人" />
                  <button v-if="searchKeyword" type="button" class="contact-search-clear" aria-label="清空联系人搜索" @click="searchKeyword = ''">
                    <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
                    </svg>
                  </button>
                </div>
              </div>
            </div>

            <div class="contacts-filters">
              <div class="grid grid-cols-2 gap-2">
                <label
                  v-for="card in contactFilterCards"
                  :key="card.key"
                  class="contact-type-filter-card"
                  :class="{ 'is-active': contactTypes[card.key] }"
                >
                  <input v-model="contactTypes[card.key]" type="checkbox" class="sr-only" />
                  <svg class="w-3.5 h-3.5 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path
                      v-for="path in card.iconPaths"
                      :key="path"
                      :d="path"
                      stroke-linecap="round"
                      stroke-linejoin="round"
                      stroke-width="1.8"
                    />
                  </svg>
                  <span class="min-w-0 flex-1 truncate text-xs font-medium">{{ card.label }}</span>
                  <span class="text-xs tabular-nums font-semibold">{{ card.count }}</span>
                </label>
              </div>
              <p class="contacts-filter-hint">分类可多选</p>
              <div class="contacts-label-toggle-row">
                <button
                  type="button"
                  class="contacts-label-toggle-btn"
                  :class="{ 'is-active': labelFilterOpen || !!activeLabelFilter?.labelId }"
                  :aria-expanded="labelFilterOpen"
                  data-testid="contacts-label-filter-toggle"
                  @click="toggleLabelFilterBar"
                >
                  {{ activeLabelFilter?.labelId ? `标签：${privacyMode ? '已隐藏' : activeLabelFilter.labelName}` : '按微信标签筛选' }}
                </button>
              </div>
              <ContactLabelFilterBar
                v-if="labelFilterOpen"
                :account="selectedAccount || ''"
                :privacy-mode="privacyMode"
                @filter="onLabelFilterChange"
                @export-label="onExportContactsByLabel"
              />
            </div>

            <div class="contacts-list" aria-label="联系人列表" @scroll.passive="onContactsScroll">
              <div v-if="loading" class="p-4 text-sm text-gray-500">加载中…</div>
              <ErrorNotice v-else-if="error" :message="error" :class="{ 'privacy-blur': privacyMode }" class="m-4" />
              <div v-else-if="sortedContacts.length === 0" class="p-4 text-sm text-gray-500">
                {{ activeLabelFilter?.labelId ? '该标签下暂无匹配联系人' : '暂无联系人' }}
              </div>
              <div v-else>
                <div v-for="group in visibleGroupedContacts" :key="group.key">
                  <div class="contact-group-heading">
                    {{ group.key }}
                  </div>
                  <button
                    v-for="contact in group.items"
                    :key="contact.username"
                    type="button"
                    class="contact-list-item"
                    :data-search-original="destination.target.value?.username === contact.username && selectedContact?.username === contact.username ? '' : undefined"
                    :class="{ 'is-selected': selectedContact?.username === contact.username }"
                    :aria-pressed="selectedContact?.username === contact.username"
                    :aria-label="`查看${contact.displayName}的资料`"
                    @click="selectContact(contact)"
                  >
                    <div class="w-10 h-10 rounded-md overflow-hidden bg-gray-300 shrink-0" :class="{ 'privacy-blur': privacyMode }">
                      <img
                        v-if="contact.avatar && !avatarBroken[avatarBrokenKey(contact)]"
                        :src="contact.avatar"
                        :alt="contact.displayName"
                        class="w-full h-full object-cover"
                        loading="lazy"
                        decoding="async"
                        referrerpolicy="no-referrer"
                        @error="markAvatarBroken(contact)"
                      />
                      <div v-else class="w-full h-full flex items-center justify-center text-white text-xs font-bold" style="background-color:#4B5563">{{ contact.displayName?.charAt(0) || '?' }}</div>
                    </div>
                    <div class="min-w-0 flex-1" :class="{ 'privacy-blur': privacyMode }">
                      <div class="text-sm text-gray-900 truncate">{{ contact.displayName }}</div>
                      <div class="text-xs text-gray-500 truncate">{{ contact.username }}</div>
                      <div class="text-[11px] text-gray-500 truncate" v-if="!['group', 'enterprise_group'].includes(contact.type) && (contact.region || contact.source)">
                        <span v-if="contact.region">地区：{{ contact.region }}</span>
                        <span v-if="contact.region && contact.source"> · </span>
                        <span
                          v-if="contact.source"
                          :title="contact.sourceScene != null ? `来源场景码：${contact.sourceScene}` : ''"
                        >来源：{{ contact.source }}</span>
                      </div>
                    </div>
                    <div class="contact-type-badge" :class="typeBadgeClass(contact)">
                      {{ typeLabel(contact) }}
                    </div>
                  </button>
                </div>
                <button
                  v-if="visibleContacts.length < sortedContacts.length"
                  type="button"
                  class="w-full px-3 py-3 text-xs text-gray-500 hover:text-gray-700 hover:bg-gray-50"
                  @click="showMoreContacts"
                >
                  加载更多（{{ visibleContacts.length }} / {{ sortedContacts.length }}）
                </button>
              </div>
            </div>
            <p class="contacts-directory-hint">点击头像或联系人，查看详细资料</p>
          </aside>

          <main class="contacts-detail-workspace">
            <nav class="contacts-view-switcher" aria-label="联系人视图">
              <button type="button" :aria-pressed="activeView === 'profile'" @click="activeView = 'profile'">好友资料</button>
              <button type="button" :aria-pressed="activeView === 'verification'" @click="activeView = 'verification'">好友验证</button>
              <span class="contacts-verification-count" aria-label="好友验证记录数">{{ friendVerificationTotal }}</span>
              <button type="button" :aria-pressed="activeView === 'changes'" @click="activeView = 'changes'">变更</button>
              <button type="button" :aria-pressed="activeView === 'export'" @click="activeView = 'export'">导出联系人</button>
            </nav>
            <div class="contacts-export-panel contacts-detail-scroll">
            <section v-show="activeView === 'profile'" class="contact-profile" data-testid="contact-profile" aria-label="联系人资料" :aria-busy="profileLoading">
              <div v-if="!selectedContact" class="contact-profile-empty">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path v-for="path in contactTypeIconPaths.user" :key="path" :d="path" stroke-linecap="round" stroke-linejoin="round" /></svg>
                <h2>选择一位联系人</h2>
                <p>点击左侧头像或联系人，查看详细资料。</p>
              </div>
              <template v-else>
                <header class="contact-profile-header">
                  <div class="contact-profile-avatar" :class="{ 'privacy-blur': privacyMode }">
                    <img v-if="profileIdentity.avatar && !avatarBroken[avatarBrokenKey(profileIdentity)]" :src="profileIdentity.avatar" :alt="profileIdentity.displayName" referrerpolicy="no-referrer" @error="markAvatarBroken(profileIdentity)" />
                    <span v-else>{{ profileIdentity.displayName?.charAt(0) || '?' }}</span>
                  </div>
                  <div class="contact-profile-identity" :class="{ 'privacy-blur': privacyMode }">
                    <div class="contact-profile-name">
                      <h2>{{ profileIdentity.displayName }}</h2>
                      <span class="contact-type-badge" :class="typeBadgeClass(profileIdentity)">{{ typeLabel(profileIdentity) }}</span>
                    </div>
                    <p v-if="profileIdentity.alias">微信号 {{ profileIdentity.alias }}</p>
                    <p v-if="profileIdentity.region">{{ profileIdentity.region }}</p>
                  </div>
                  <button type="button" class="contact-profile-chat" @click="openChatByUsername(selectedContact.username)">
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><path d="M21 11.5a8.4 8.4 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.4 8.4 0 0 1-3.8-.9L3 21l1.9-5.7a8.4 8.4 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.4 8.4 0 0 1 3.8-.9h.5a8.5 8.5 0 0 1 8 8v.5Z" stroke-linecap="round" stroke-linejoin="round" /></svg>
                    查看聊天记录
                  </button>
                </header>
                <div v-if="profileLoading" class="contact-profile-status" role="status">正在加载联系人资料…</div>
                <div v-else-if="profileError" class="contact-profile-status">
                  <ErrorNotice :message="profileError" :class="{ 'privacy-blur': privacyMode }" />
                  <button type="button" class="contact-profile-retry" @click="selectContact(selectedContact)">重新加载</button>
                </div>
                <div v-else-if="profileFound === false" class="contact-profile-status" role="status">
                  <p>本地未找到这位联系人的详细资料。</p>
                  <button type="button" class="contact-profile-retry" @click="selectContact(selectedContact)">重新加载</button>
                </div>
                <div v-else-if="contactProfile" class="contact-profile-details">
                  <h3>基础资料</h3>
                  <dl :class="{ 'privacy-blur': privacyMode }">
                    <div v-for="field in profileFields" :key="field.label" class="contact-profile-field">
                      <dt>{{ field.label }}</dt>
                      <dd :class="{ 'is-empty': !field.value }">{{ field.value || '未记录' }}</dd>
                    </div>
                  </dl>
                </div>
              </template>
            </section>
            <section v-show="activeView === 'verification'" class="contacts-verification-panel rounded-lg border border-[#e5e7eb] bg-white">
              <div class="flex items-center justify-between gap-3 border-b border-[#e5e7eb] px-4 py-2.5">
                <div>
                  <div class="text-[14px] font-medium text-[#111827]">好友验证</div>
                </div>
                <div class="flex items-center gap-2">
                  <button
                    v-if="selectedAccount && !privacyMode"
                    type="button" class="rounded-md border px-3 py-1.5 text-[13px] hover:bg-green-50 hover:text-green-800"
                    :aria-expanded="referralsOpen" @click="referralsOpen = !referralsOpen"
                  >转介绍</button>
                  <button
                    type="button"
                    class="flex h-8 w-8 items-center justify-center rounded-md border border-[#e5e7eb] bg-white text-[#4b5563] transition hover:border-[#86efac] hover:bg-[#f0fdf4] hover:text-[#047857]"
                    title="导出好友验证"
                    aria-label="导出好友验证"
                    @click="friendVerificationExportOpen = true"
                  >
                    <i class="fa-solid fa-file-export" aria-hidden="true"></i>
                  </button>
                  <div class="rounded-full bg-[#f0fdf4] px-2.5 py-1 text-[12px] font-semibold text-[#047857]">
                    {{ friendVerificationTotal }}
                  </div>
                </div>
              </div>

              <ReferralPanel
                v-if="referralsOpen && selectedAccount && !privacyMode" :key="selectedAccount"
                :account="selectedAccount" :owner="resolveAccountSelfUsername(selectedAccount, chatAccounts.accountInfoByName?.[selectedAccount])"
                @close="referralsOpen = false"
              />
              <div class="space-y-2.5 px-4 py-3">
                <div class="relative">
                  <svg class="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#9ca3af]" fill="none" stroke="currentColor" viewBox="0 0 16 16" aria-hidden="true">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M7.333 12.667A5.333 5.333 0 1 0 7.333 2a5.333 5.333 0 0 0 0 10.667ZM14 14l-2.9-2.9" />
                  </svg>
                  <input
                    v-model="friendVerificationKeyword"
                    type="text"
                    aria-label="搜索好友验证"
                    class="w-full rounded-md border border-[#e5e7eb] bg-white py-1.5 pl-9 pr-9 text-[13px] text-[#111827] outline-none transition placeholder:text-[#9ca3af] focus:border-[#07C160] focus:ring-2 focus:ring-[#07C160]/15"
                    placeholder="搜索验证内容、用户名、备注"
                  />
                  <button
                    v-if="friendVerificationKeyword"
                    type="button"
                    class="absolute right-2 top-1/2 flex h-6 w-6 -translate-y-1/2 items-center justify-center rounded-full text-[#9ca3af] transition hover:bg-[#f3f4f6] hover:text-[#4b5563]"
                    title="清空"
                    @click="friendVerificationKeyword = ''"
                  >
                    <svg class="h-3.5 w-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                      <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
                    </svg>
                  </button>
                </div>

                <div v-if="friendVerificationLoading && !friendVerifications.length" class="rounded-md border border-[#e5e7eb] bg-[#f9fafb] px-3 py-4 text-[13px] text-[#6b7280]">
                  正在加载好友验证记录…
                </div>
                <ErrorNotice v-else-if="friendVerificationError" :message="friendVerificationError" />
                <div v-else-if="!friendVerifications.length" class="rounded-md border border-[#e5e7eb] bg-[#f9fafb] px-3 py-4 text-[13px] text-[#6b7280]">
                  暂无好友验证记录
                </div>
                <div v-else class="space-y-1.5">
                  <article
                    v-for="item in friendVerifications"
                    :key="friendVerificationKey(item)"
                    class="cursor-pointer rounded-md border border-[#eef2f7] bg-white px-3 py-2 transition hover:border-[#dbeafe] hover:bg-[#fbfdff]"
                    title="点击跳转到会话"
                    @click="openChatByUsername(item.userName)"
                  >
                    <div class="flex items-start gap-3">
                      <div class="h-9 w-9 shrink-0 overflow-hidden rounded-md bg-[#e5e7eb]" :class="{ 'privacy-blur': privacyMode }">
                        <img
                          v-if="identityAvatar(friendVerificationContact(item)) && !avatarBroken[avatarBrokenKey(friendVerificationContact(item))]"
                          :src="identityAvatar(friendVerificationContact(item))"
                          :alt="friendVerificationDisplayName(item)"
                          class="h-full w-full object-cover"
                          loading="lazy"
                          decoding="async"
                          referrerpolicy="no-referrer"
                          @error="markAvatarBroken(friendVerificationContact(item))"
                        />
                        <div v-else class="flex h-full w-full items-center justify-center bg-[#07C160] text-xs font-bold text-white">
                          {{ identityFallback(friendVerificationDisplayName(item), friendVerificationContact(item)?.isGroup) }}
                        </div>
                      </div>
                      <div class="min-w-0 flex-1">
                        <div class="flex items-start justify-between gap-3">
                          <div class="min-w-0 flex-1" :class="{ 'privacy-blur': privacyMode }">
                            <div class="truncate text-[13px] font-medium text-[#111827]" :title="friendVerificationRawTitle(item)">
                              {{ friendVerificationDisplayName(item) }}
                            </div>
                            <div class="mt-0.5 truncate text-[12px] text-[#6b7280]">
                              {{ item.content || item.remark || '（无验证内容）' }}
                            </div>
                          </div>
                          <div class="flex shrink-0 flex-wrap items-center justify-end gap-1.5">
                            <span
                              v-if="friendAcceptBadge(item)"
                              class="shrink-0 rounded-full px-2 py-0.5 text-[11px] font-medium"
                              :class="friendAcceptBadge(item).badgeClass"
                              :data-testid="friendAcceptBadge(item).testId"
                            >
                              {{ friendAcceptBadge(item).label }}
                            </span>
                            <span class="shrink-0 rounded-full px-2 py-0.5 text-[11px] font-medium" :class="item.isSender ? 'bg-[#eff6ff] text-[#1d4ed8]' : 'bg-[#f0fdf4] text-[#047857]'">
                              {{ item.isSender ? '我发起' : '对方发起' }}<span v-if="item.timeText" class="ml-1 font-normal opacity-75">{{ item.timeText }}</span>
                            </span>
                            <button
                              v-if="canAcceptFriendVerification(item)"
                              type="button"
                              class="friend-accept-btn shrink-0 rounded-md bg-[#07C160] px-2.5 py-1 text-[11px] font-medium text-white transition hover:bg-[#06ad56] disabled:cursor-not-allowed disabled:opacity-50"
                              :disabled="isFriendAcceptBusy(item)"
                              :aria-busy="isFriendAcceptLoading(item)"
                              data-testid="friend-accept-btn"
                              @click.stop="openFriendAcceptConfirm(item)"
                            >
                              {{ isFriendAcceptLoading(item) ? '通过中…' : '通过验证' }}
                            </button>
                          </div>
                        </div>

                        <form
                          v-if="isFriendAcceptConfirming(item)"
                          class="mt-2 space-y-2.5 rounded-md border border-[#bbf7d0] bg-[#f0fdf4] px-3 py-2.5 text-[12px] text-[#166534]"
                          role="group"
                          aria-label="确认通过好友验证"
                          data-testid="friend-accept-confirm"
                          @click.stop
                          @submit.prevent="confirmAcceptFriendVerification(item)"
                        >
                          <div class="font-medium">
                            确认通过「<strong :class="{ 'privacy-blur': privacyMode }">{{ friendVerificationDisplayName(item) }}</strong>」的好友验证申请？
                          </div>

                          <div class="space-y-1">
                            <div class="flex items-center justify-between gap-2 text-[11px] text-[#166534]">
                              <label :for="`friend-accept-remark-${friendVerificationKey(item)}`" class="font-medium">
                                备注名（选填）
                              </label>
                              <span
                                class="tabular-nums"
                                :class="friendAcceptRemarkCharCount > FRIEND_ACCEPT_REMARK_MAX_CHARS ? 'font-semibold text-[#b91c1c]' : 'text-[#15803d]/80'"
                              >
                                {{ friendAcceptRemarkCharCount }}/{{ FRIEND_ACCEPT_REMARK_MAX_CHARS }}
                              </span>
                            </div>
                            <input
                              :id="`friend-accept-remark-${friendVerificationKey(item)}`"
                              v-model="friendAcceptForm.remark"
                              type="text"
                              class="w-full rounded border border-[#86efac] bg-white px-2.5 py-1.5 text-[12px] text-[#111827] outline-none transition placeholder:text-[#9ca3af] focus:border-[#07C160] focus:ring-2 focus:ring-[#07C160]/15 disabled:cursor-not-allowed disabled:opacity-60"
                              :class="{ 'privacy-blur': privacyMode }"
                              :placeholder="friendVerificationRemarkPlaceholder(item)"
                              :disabled="isFriendAcceptBusy(item)"
                              data-testid="friend-accept-remark-input"
                              @input="clearFriendAcceptValidationError"
                            />
                          </div>

                          <div class="space-y-1.5">
                            <div class="flex items-center justify-between gap-2 text-[11px] text-[#166534]">
                              <span class="font-medium">好友标签（选填）</span>
                              <span v-if="friendAcceptForm.labels.length" class="tabular-nums text-[#15803d]/80">
                                已选 {{ friendAcceptForm.labels.length }}/{{ FRIEND_ACCEPT_MAX_LABELS }}
                              </span>
                            </div>
                            <div
                              v-if="contactLabelsLoading"
                              class="rounded border border-[#bbf7d0] bg-white/80 px-2.5 py-1.5 text-[11px] text-[#4b5563]"
                              role="status"
                              data-testid="friend-accept-labels-loading"
                            >
                              正在加载好友标签…
                            </div>
                            <div
                              v-else-if="contactLabelsError"
                              class="flex flex-wrap items-center justify-between gap-2 rounded border border-[#fecaca] bg-[#fef2f2] px-2.5 py-1.5 text-[11px] text-[#b91c1c]"
                              role="alert"
                              data-testid="friend-accept-labels-error"
                            >
                              <span class="min-w-0 flex-1 break-words">{{ contactLabelsError }}</span>
                              <button
                                type="button"
                                class="shrink-0 rounded border border-[#fca5a5] bg-white px-2 py-0.5 text-[11px] font-medium text-[#b91c1c] hover:bg-[#fee2e2]"
                                data-testid="friend-accept-labels-retry"
                                @click.stop="loadContactLabels({ force: true })"
                              >
                                重新加载
                              </button>
                            </div>
                            <div
                              v-else-if="contactLabelsLoaded && !contactLabels.length"
                              class="text-[11px] text-[#4b5563]"
                              data-testid="friend-accept-labels-empty"
                            >
                              当前通讯录暂无已有标签
                            </div>
                            <div
                              v-else-if="contactLabelsLoaded && contactLabels.length"
                              class="flex flex-wrap gap-1.5"
                              role="group"
                              aria-label="选择好友标签"
                              data-testid="friend-accept-labels-list"
                            >
                              <label
                                v-for="label in contactLabels"
                                :key="label.id"
                                class="inline-flex cursor-pointer items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] transition select-none"
                                :class="[
                                  friendAcceptForm.labels.includes(label.id)
                                    ? 'border-[#07C160] bg-[#dcfce7] font-medium text-[#166534]'
                                    : 'border-[#d1d5db] bg-white text-[#374151] hover:border-[#86efac]',
                                  isFriendAcceptLabelDisabled(label.id) ? 'cursor-not-allowed opacity-50' : ''
                                ]"
                                :data-testid="`friend-accept-label-chip-${label.id}`"
                              >
                                <input
                                  v-model="friendAcceptForm.labels"
                                  type="checkbox"
                                  class="h-3 w-3 accent-[#07C160]"
                                  :value="label.id"
                                  :disabled="isFriendAcceptBusy(item) || isFriendAcceptLabelDisabled(label.id)"
                                  :data-testid="`friend-accept-label-checkbox-${label.id}`"
                                  @change="clearFriendAcceptValidationError"
                                />
                                <span :class="{ 'privacy-blur': privacyMode }">{{ label.name }}</span>
                              </label>
                            </div>
                          </div>

                          <p
                            v-if="friendAcceptForm.validationError"
                            class="rounded border border-[#fecaca] bg-[#fef2f2] px-2.5 py-1 text-[11px] text-[#b91c1c]"
                            role="alert"
                            data-testid="friend-accept-validation-error"
                          >
                            {{ friendAcceptForm.validationError }}
                          </p>

                          <div class="flex items-center justify-end gap-1.5 pt-0.5">
                            <button
                              type="button"
                              class="rounded bg-[#07C160] px-2.5 py-1 text-[11px] font-medium text-white hover:bg-[#06ad56] disabled:cursor-not-allowed disabled:opacity-50"
                              :disabled="isFriendAcceptBusy(item)"
                              data-testid="friend-accept-confirm-btn"
                              @click.stop="confirmAcceptFriendVerification(item)"
                            >
                              确认通过
                            </button>
                            <button
                              type="button"
                              class="rounded border border-[#d1d5db] bg-white px-2.5 py-1 text-[11px] font-medium text-[#374151] hover:bg-[#f9fafb]"
                              data-testid="friend-accept-cancel-btn"
                              @click.stop="cancelFriendAcceptConfirm"
                            >
                              取消
                            </button>
                          </div>
                        </form>

                        <p
                          v-if="friendAcceptFeedback(item)?.kind === 'success'"
                          class="mt-1.5 rounded border border-[#bbf7d0] bg-[#f0fdf4] px-2.5 py-1 text-[11px] text-[#047857]"
                          role="status"
                          :data-testid="friendAcceptFeedback(item).testId"
                          @click.stop
                        >
                          {{ friendAcceptFeedback(item).message }}
                        </p>
                        <p
                          v-else-if="friendAcceptFeedback(item)?.kind === 'needs_review'"
                          class="mt-1.5 rounded border border-[#fcd34d] bg-[#fffbeb] px-2.5 py-1 text-[11px] text-[#92400e]"
                          role="status"
                          data-testid="friend-accept-needs-review"
                          @click.stop
                        >
                          {{ friendAcceptFeedback(item).message }}
                        </p>
                        <p
                          v-else-if="friendAcceptFeedback(item)?.kind === 'error'"
                          class="mt-1.5 rounded border border-[#fecaca] bg-[#fef2f2] px-2.5 py-1 text-[11px] text-[#b91c1c]"
                          role="alert"
                          data-testid="friend-accept-error"
                          @click.stop
                        >
                          {{ friendAcceptFeedback(item).message }}
                        </p>
                      </div>
                    </div>
                  </article>

                  <button
                    v-if="friendVerificationHasMore"
                    type="button"
                    class="w-full rounded-md border border-[#e5e7eb] bg-white px-3 py-2 text-[12px] font-medium text-[#4b5563] transition hover:border-[#bbf7d0] hover:bg-[#f0fdf4] hover:text-[#047857] disabled:cursor-not-allowed disabled:opacity-60"
                    :disabled="friendVerificationLoading"
                    @click="loadMoreFriendVerifications"
                  >
                    {{ friendVerificationLoading ? '加载中…' : `加载更多（${friendVerifications.length} / ${friendVerificationTotal}）` }}
                  </button>
                </div>
              </div>
            </section>

            <section v-show="activeView === 'changes'" data-testid="contact-snapshot-changes-panel" aria-label="通讯录快照变更">
              <ContactSnapshotChanges
                v-if="hasVisitedChanges"
                :account="selectedAccount || ''"
                :active="activeView === 'changes'"
                :privacy-mode="privacyMode"
                @open-profile="openContactProfileFromChanges"
              />
            </section>

            <section v-if="hasVisitedExport" v-show="activeView === 'export'" class="app-export-embedded" aria-labelledby="contacts-export-title">
              <div class="app-export-panel contacts-export-title-panel">
                <header class="app-export-panel__header">
                  <div>
                    <h3 id="contacts-export-title">导出联系人</h3>
                    <p>导出范围由左侧联系人分类控制。</p>
                  </div>
                  <span class="app-export-badge">{{ exportFormat.toUpperCase() }}</span>
                </header>
              </div>

              <div class="app-export-panel contacts-export-controls">
                <div>
                  <div class="app-export-field__label">
                    <h4>导出格式</h4>
                    <span>选择结果文件类型</span>
                  </div>
                  <div class="app-export-format-grid">
                    <label
                      class="app-export-format-option"
                      :class="{ 'is-active': exportFormat === 'html' }"
                    >
                      <input v-model="exportFormat" type="radio" value="html" class="sr-only" />
                      <span class="app-export-format-option__code">HTML</span>
                      <span class="app-export-format-option__meta">可阅读网页</span>
                      <span class="app-export-radio-check" aria-hidden="true">
                        <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="m4 10 4 4 8-8" /></svg>
                      </span>
                    </label>
                    <label class="app-export-format-option" :class="{ 'is-active': exportFormat === 'json' }">
                      <input v-model="exportFormat" type="radio" value="json" class="sr-only" />
                      <span class="app-export-format-option__code">JSON</span>
                      <span class="app-export-format-option__meta">结构化数据</span>
                      <span class="app-export-radio-check" aria-hidden="true"><svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="m4 10 4 4 8-8" /></svg></span>
                    </label>
                    <label class="app-export-format-option" :class="{ 'is-active': exportFormat === 'txt' }">
                      <input v-model="exportFormat" type="radio" value="txt" class="sr-only" />
                      <span class="app-export-format-option__code">TXT</span>
                      <span class="app-export-format-option__meta">纯文本记录</span>
                      <span class="app-export-radio-check" aria-hidden="true"><svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="m4 10 4 4 8-8" /></svg></span>
                    </label>
                    <label class="app-export-format-option" :class="{ 'is-active': exportFormat === 'excel' }">
                      <input v-model="exportFormat" type="radio" value="excel" class="sr-only" />
                      <span class="app-export-format-option__code">Excel</span>
                      <span class="app-export-format-option__meta">表格工作簿</span>
                      <span class="app-export-radio-check" aria-hidden="true"><svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="m4 10 4 4 8-8" /></svg></span>
                    </label>
                    <label class="app-export-format-option" :class="{ 'is-active': exportFormat === 'vcf' }">
                      <input v-model="exportFormat" type="radio" value="vcf" class="sr-only" />
                      <span class="app-export-format-option__code">VCF</span>
                      <span class="app-export-format-option__meta">个人好友名片</span>
                      <span class="app-export-radio-check" aria-hidden="true"><svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="m4 10 4 4 8-8" /></svg></span>
                    </label>
                  </div>
                </div>

                <template v-if="exportFormat === 'vcf'">
                  <p v-if="privacyMode">请先退出隐私模式再预览名片。</p>
                  <p v-else-if="!selectedAccount || !contactTypes.friends">请先选择账号并在左侧勾选好友。</p>
                  <ContactCardSelection v-else-if="activeView === 'export'" :key="selectedAccount"
                    :account="selectedAccount" :keyword="searchKeyword" :busy="exporting"
                    @change="cardSelection = $event" @pending="pendingVcfCount = $event" />
                </template>
                <div class="app-export-field">
                  <div class="app-export-field__label">
                    <h4>保存目录</h4>
                    <span class="app-export-required">必选</span>
                  </div>
                  <div class="app-export-destination" :class="{ 'has-value': exportFolder }">
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 7.5h7l2-2h9v13H3z" /></svg>
                    <div class="app-export-destination__copy">
                      <strong :title="exportFolder || '尚未选择导出目录'">{{ exportFolder || '尚未选择导出目录' }}</strong>
                      <small>{{ exportFolder ? '导出完成后会写入此目录' : '开始导出前需要先完成此项' }}</small>
                    </div>
                    <button type="button" class="app-export-secondary-button" @click="chooseExportFolder">{{ exportFolder ? '更改' : '选择目录' }}</button>
                    <button v-if="exportFolder" type="button" class="app-export-icon-button app-export-icon-button--danger" title="清空目录" aria-label="清空导出目录" @click="clearExportFolderSelection">
                      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 7h16M9 7V4h6v3M7 7l1 13h8l1-13" /></svg>
                    </button>
                  </div>
                </div>

                <div v-if="exportMsg" class="app-export-result" :class="exportOk ? 'app-export-result--success' : 'app-export-result--error'">
                  <svg v-if="exportOk" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="m8 12 2.5 2.5L16 9" /></svg>
                  <svg v-else viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="M12 7v6M12 17h.01" /></svg>
                  <ErrorNotice v-if="!exportOk" :message="exportMsg" compact />
                  <span v-else role="status">{{ exportMsg }}</span>
                </div>
              </div>

              <footer class="app-export-footer">
                <div class="app-export-summary">
                  <span v-if="exportFormat === 'vcf'">名单 <strong>{{ cardSelection?.selected_usernames.length ?? 0 }} 人</strong><template v-if="!cardSelection && pendingVcfCount > 0">（已勾选 {{ pendingVcfCount }} 人，请先点击「预览已选」）</template></span>
                  <span v-else>范围 <strong>{{ selectedContactTypeCount }} 类</strong></span>
                  <span class="app-export-summary__separator"></span>
                  <span class="app-export-summary__path" :class="{ 'is-missing': !exportFolder }">{{ exportFolder || '尚未选择目录' }}</span>
                </div>
                <div class="app-export-footer__actions">
                  <button type="button" class="app-export-primary-button" :disabled="!canExport || exporting" @click="startExport">{{ exporting ? '导出中…' : '开始导出' }}</button>
                </div>
              </footer>
            </section>
            </div>
          </main>
      </div>
    </div>
    <RecordExportDialog
      v-if="friendVerificationExportOpen && !isSuspended"
      :open="friendVerificationExportOpen && !isSuspended"
      dataset="friend-verifications"
      title="好友验证"
      :account="selectedAccount || ''"
      :query="friendVerificationKeyword"
      :type-options="friendVerificationExportTypes"
      @close="friendVerificationExportOpen = false"
    />
  </div>
</template>

<script setup>
import { onActivated, onDeactivated, shallowRef } from 'vue'
import { storeToRefs } from 'pinia'
import ContactCardSelection from '~/components/ContactCardSelection.vue'
import ContactLabelFilterBar from '~/components/ContactLabelFilterBar.vue'
import ContactSnapshotChanges from '~/components/ContactSnapshotChanges.vue'
import ReferralPanel from '~/components/ReferralPanel.vue'
import { useDesktopSuspended } from '~/composables/useDesktopSuspended'
import { useSearchDestination } from '~/composables/useSearchDestination'
import { resolveAccountSelfUsername } from '~/lib/account-avatar'
import { escapeHtml } from '~/lib/chat/formatters'
import { useChatAccountsStore } from '~/stores/chatAccounts'
import { usePrivacyStore } from '~/stores/privacy'
import { isAbortError } from '~/utils/abort'
import { defineNamedAsyncComponent } from '~/utils/asyncComponent'
import { extractSendErrorMeta, isExplicitSendRejection } from '~/utils/sendReceipt'

defineOptions({ name: 'ContactsPage' })

const RecordExportDialog = defineNamedAsyncComponent('RecordExportDialog', () => import('~/components/RecordExportDialog.vue'))

useHead({ title: '联系人 - xwechat' })

const api = useApi()
const apiBase = useApiBase()

const chatAccounts = useChatAccountsStore()
const { selectedAccount } = storeToRefs(chatAccounts)
const destination = useSearchDestination('/contacts', selectedAccount)
const isSuspended = useDesktopSuspended()

const privacyStore = usePrivacyStore()
const { privacyMode } = storeToRefs(privacyStore)

const searchKeyword = ref('')

const contactTypes = reactive({
  friends: true,
  groups: false,
  enterpriseFriends: false,
  enterpriseGroups: false,
  officials: false,
  services: false,
  formerFriends: false,
  blocked: false,
})

const contacts = shallowRef([])
const avatarBroken = reactive({})
const CONTACTS_RENDER_BATCH_SIZE = 80
const visibleContactLimit = ref(CONTACTS_RENDER_BATCH_SIZE)
const counts = reactive({
  friends: 0,
  groups: 0,
  enterpriseFriends: 0,
  enterpriseGroups: 0,
  officials: 0,
  services: 0,
  formerFriends: 0,
  blocked: 0,
  total: 0,
})

const loading = ref(false)
const error = ref('')

const exportFormat = ref('json')
const cardSelection = ref(null)
const pendingVcfCount = ref(0)
const includeAvatarLink = ref(true)
const exportFolder = ref('')
const exportFolderHandle = ref(null)
const exporting = ref(false)
const exportMsg = ref('')
const exportOk = ref(false)

const friendVerificationKeyword = ref('')
const friendVerifications = shallowRef([])
const friendVerificationTotal = ref(0)
const friendVerificationExportOpen = ref(false)
const friendVerificationExportTypes = [
  { value: 'incoming', label: '对方发起', icon: 'fa-arrow-down' },
  { value: 'outgoing', label: '我发起', icon: 'fa-arrow-up' },
]
const friendVerificationHasMore = ref(false)
const friendVerificationLoading = ref(false)
const friendVerificationError = ref('')
const FRIEND_VERIFICATION_PAGE_SIZE = 20
const FRIEND_ACCEPT_REMARK_MAX_CHARS = 128
const FRIEND_ACCEPT_REMARK_MAX_UTF8_BYTES = 512
const FRIEND_ACCEPT_MAX_LABELS = 20
const FRIEND_ACCEPT_LABEL_MAX_CHARS = 64
const FRIEND_ACCEPT_CTRL_CHAR_RE = /[\x00-\x1f\x7f]/
const friendAcceptStates = reactive({})
const confirmingRequestId = ref('')
const acceptingRequestId = ref('')
let friendAcceptEpoch = 0

const friendAcceptForm = reactive({
  remark: '',
  labels: [],
  validationError: '',
})
const contactLabels = ref([])
const contactLabelsLoading = ref(false)
const contactLabelsLoaded = ref(false)
const contactLabelsError = ref('')
let contactLabelsRequestId = 0
let contactLabelsController = null

const activeView = ref('profile')
const hasVisitedChanges = ref(false)
const hasVisitedExport = ref(false)
watch(activeView, (view) => {
  if (view === 'changes') hasVisitedChanges.value = true
  if (view === 'export') hasVisitedExport.value = true
}, { immediate: true, flush: 'sync' })
const labelFilterOpen = ref(false)
const activeLabelFilter = ref(null)
const referralsOpen = ref(false)
watch([activeView, privacyMode], () => { referralsOpen.value = false }, { flush: 'sync' })
const selectedContact = ref(null)
const contactProfile = ref(null)
const profileLoading = ref(false)
const profileError = ref('')
const profileFound = ref(null)
let profileController = null

// The list supplies the selected identity while the detail request is pending.
const profileIdentity = computed(() => contactProfile.value ?? selectedContact.value)
const profileFields = computed(() => {
  const contact = contactProfile.value
  if (!contact) return []
  const fields = [
    { label: '用户名', value: contact.username },
    { label: '昵称', value: contact.nickname },
    { label: '备注', value: contact.remark },
    { label: '微信号', value: contact.alias },
    { label: '地区', value: contact.region },
    { label: '类型', value: typeLabel(contact) },
    { label: '添加来源', value: contact.source },
  ]
  if (contact.addTimeText) fields.push({ label: '添加时间', value: contact.addTimeText })
  fields.push({ label: '个性签名', value: contact.signature })
  return fields
})

const resetContactProfile = () => {
  profileController?.abort()
  profileController = null
  pendingProfileReloadOnActivate = false
  selectedContact.value = null
  contactProfile.value = null
  profileLoading.value = false
  profileError.value = ''
  profileFound.value = null
}

const selectContact = async (contact, original = null) => {
  if (unmounted || isSuspended.value) return
  profileController?.abort()
  const controller = new AbortController()
  profileController = controller
  const account = selectedAccount.value
  selectedContact.value = contact
  activeView.value = 'profile'
  contactProfile.value = null
  profileFound.value = null
  profileError.value = ''
  profileLoading.value = true

  try {
    const response = await api.getChatContactProfile({
      account,
      username: contact.username,
      source: original ? 'decrypted' : 'auto',
      signal: controller.signal,
    })
    if (unmounted || isSuspended.value || profileController !== controller) return
    if (original) {
      destination.verify(original, response)
      if (!response.found) throw new Error('该联系人的资料已不存在。')
    }
    if (response.account !== account || typeof response.found !== 'boolean'
      || (response.found && response.contact?.username !== contact.username)) {
      throw new Error('联系人资料响应与当前账号或联系人不匹配')
    }
    profileFound.value = response.found
    if (response.found) {
      // The list distinguishes former friends and official subscription/service accounts.
      contactProfile.value = {
        ...response.contact,
        type: contact.type,
        officialAccountKind: contact.officialAccountKind,
      }
    }
  } catch (e) {
    if (unmounted || isSuspended.value || profileController !== controller || isAbortError(e, controller)) return
    const statusCode = Number(e?.status || e?.statusCode || e?.response?.status || 0)
    if (statusCode === 423) {
      clearContactsPageState()
      profileError.value = typeof e?.data?.detail === 'string' ? e.data.detail : (e?.message || '应用已锁定，请解锁后重试。')
      return
    }
    profileError.value = e?.message || '加载联系人资料失败'
  } finally {
    if (!unmounted && profileController === controller) profileLoading.value = false
  }
}

const avatarBrokenKey = (contact) => `${selectedAccount.value || ''}::${contact?.username || ''}`

const markAvatarBroken = (contact) => {
  const key = avatarBrokenKey(contact)
  if (key) avatarBroken[key] = true
}

const looksLikeRawId = (value) => {
  const text = String(value || '').trim()
  return !!(
    text.startsWith('wxid_') ||
    text.endsWith('@chatroom') ||
    /^\d{5,}@chatroom$/i.test(text)
  )
}

const identityDisplayName = (contact, fallback = '未知用户') => {
  const c = contact && typeof contact === 'object' ? contact : {}
  const rawUsername = String(c.username || '').trim()
  const candidates = [c.displayName, c.name, c.nickname, c.remark]
  for (const value of candidates) {
    const text = String(value || '').trim()
    if (!text) continue
    if (text !== rawUsername && !looksLikeRawId(text)) return text
  }
  const fb = String(fallback || '').trim()
  if (fb && !looksLikeRawId(fb)) return fb
  return c.isGroup ? '未知群聊' : '未知用户'
}

const identityAvatar = (contact) => {
  return String(contact?.avatar || contact?.avatarUrl || '').trim()
}

const identityFallback = (name, isGroup = false) => {
  if (isGroup) return '群'
  const text = String(name || '').trim()
  return text ? text.charAt(0) : '用'
}

const friendVerificationContact = (item) => {
  return item?.contact && typeof item.contact === 'object'
    ? item.contact
    : { username: String(item?.userName || '').trim(), displayName: '', avatar: '', isGroup: false }
}

const friendVerificationDisplayName = (item) => {
  return identityDisplayName(friendVerificationContact(item), item?.remark || '未知用户')
}

const friendVerificationNicknameHint = (item) => {
  const contact = friendVerificationContact(item)
  const rawUsername = String(contact.username || item?.userName || '').trim()
  for (const value of [contact.nickname, contact.displayName, contact.name]) {
    const text = String(value || '').trim()
    if (text && text !== rawUsername && !looksLikeRawId(text)) return text
  }
  return friendVerificationDisplayName(item)
}

const friendVerificationRemarkPlaceholder = (item) => {
  const nickname = friendVerificationNicknameHint(item)
  return nickname ? `备注名（默认：${nickname}）` : '输入备注名（选填）'
}

const utf8ByteLength = (text) => {
  if (typeof TextEncoder === 'function') {
    return new TextEncoder().encode(text).length
  }
  return unescape(encodeURIComponent(text)).length
}

const friendAcceptRemarkCharCount = computed(() => Array.from(String(friendAcceptForm.remark || '').trim()).length)

const clearFriendAcceptValidationError = () => {
  if (friendAcceptForm.validationError) friendAcceptForm.validationError = ''
}

const isFriendAcceptLabelDisabled = (labelId) => {
  return (
    friendAcceptForm.labels.length >= FRIEND_ACCEPT_MAX_LABELS
    && !friendAcceptForm.labels.includes(labelId)
  )
}

const resetFriendAcceptForm = () => {
  friendAcceptForm.remark = ''
  friendAcceptForm.labels = []
  friendAcceptForm.validationError = ''
}

const resetContactLabelsState = () => {
  contactLabelsRequestId += 1
  contactLabelsController?.abort()
  contactLabelsController = null
  contactLabels.value = []
  contactLabelsLoading.value = false
  contactLabelsLoaded.value = false
  contactLabelsError.value = ''
}

const loadContactLabels = async (options = {}) => {
  const currentAccount = String(selectedAccount.value || '').trim()
  if (!currentAccount) {
    resetContactLabelsState()
    return
  }
  if (!options.force && (contactLabelsLoaded.value || contactLabelsLoading.value)) return

  contactLabelsController?.abort()
  const controller = new AbortController()
  contactLabelsController = controller
  const requestId = ++contactLabelsRequestId
  contactLabelsLoading.value = true
  contactLabelsError.value = ''

  try {
    if (typeof api.listContactLabels !== 'function') {
      throw new Error('当前客户端不支持读取好友标签接口')
    }
    const resp = await api.listContactLabels({
      account: currentAccount,
      source: 'auto',
      signal: controller.signal,
    })
    if (requestId !== contactLabelsRequestId || controller.signal.aborted
      || String(selectedAccount.value || '').trim() !== currentAccount) return

    if (!resp || typeof resp !== 'object' || !Array.isArray(resp.labels)) {
      throw new Error('好友标签响应格式无效')
    }
    if (resp.account != null && String(resp.account).trim() !== currentAccount) {
      throw new Error('好友标签响应与当前账号不匹配')
    }

    const normalized = []
    const seen = new Set()
    for (const entry of resp.labels) {
      if (!entry || typeof entry !== 'object') {
        throw new Error('好友标签数据包含无效项')
      }
      const id = String(entry.id ?? '').trim()
      const name = String(entry.name ?? '').trim()
      if (!id || !name) {
        throw new Error('好友标签数据缺少有效编号或名称')
      }
      if (seen.has(id)) continue
      seen.add(id)
      const sortOrder = Number(entry.sortOrder ?? 0)
      normalized.push({
        id,
        name,
        sortOrder: Number.isFinite(sortOrder) ? sortOrder : 0,
      })
    }
    normalized.sort((a, b) => a.sortOrder - b.sortOrder)
    contactLabels.value = normalized
    contactLabelsLoaded.value = true
  } catch (e) {
    if (requestId !== contactLabelsRequestId || controller.signal.aborted
      || String(selectedAccount.value || '').trim() !== currentAccount) return
    contactLabels.value = []
    contactLabelsLoaded.value = false
    contactLabelsError.value = e?.message || '加载好友标签失败'
  } finally {
    if (requestId === contactLabelsRequestId) {
      contactLabelsLoading.value = false
    }
  }
}

const validateFriendAcceptInput = ({ remark, labels }) => {
  const rawRemark = String(remark ?? '')
  const trimmedRemark = rawRemark.trim()
  if (FRIEND_ACCEPT_CTRL_CHAR_RE.test(rawRemark)) {
    return { ok: false, error: '备注名不能包含换行或控制字符' }
  }
  if (Array.from(trimmedRemark).length > FRIEND_ACCEPT_REMARK_MAX_CHARS) {
    return { ok: false, error: `备注名不能超过 ${FRIEND_ACCEPT_REMARK_MAX_CHARS} 个字符` }
  }
  if (utf8ByteLength(trimmedRemark) > FRIEND_ACCEPT_REMARK_MAX_UTF8_BYTES) {
    return { ok: false, error: `备注名超出 ${FRIEND_ACCEPT_REMARK_MAX_UTF8_BYTES} 字节长度限制` }
  }

  const rawLabels = Array.isArray(labels) ? labels : []
  const cleanedLabels = []
  const seen = new Set()
  for (const rawId of rawLabels) {
    const id = String(rawId ?? '').trim()
    if (!id) continue
    if (id.length > FRIEND_ACCEPT_LABEL_MAX_CHARS || id.includes(',') || FRIEND_ACCEPT_CTRL_CHAR_RE.test(id)) {
      return { ok: false, error: '所选好友标签包含无效格式' }
    }
    if (seen.has(id)) continue
    seen.add(id)
    cleanedLabels.push(id)
  }
  if (cleanedLabels.length > FRIEND_ACCEPT_MAX_LABELS) {
    return { ok: false, error: `最多只能选择 ${FRIEND_ACCEPT_MAX_LABELS} 个好友标签` }
  }

  return { ok: true, remark: trimmedRemark, labels: cleanedLabels }
}

const friendVerificationRawTitle = (item) => {
  const username = String(item?.userName || '').trim()
  const name = friendVerificationDisplayName(item)
  return username ? `${name} · ${username}` : name
}

const friendVerificationKey = (item) => {
  const reqId = String(item?.requestId || '').trim()
  return reqId || `${item?.timestamp}-${item?.userName}-${item?.type}-${item?.scene}`
}

const isPendingFriendRequest = (item) => {
  if (!item || item.isSender) return false
  if (Number(item.type) !== 37) return false
  if (item.isPending === false) return false
  return Boolean(String(item.requestId || '').trim() && String(item.fingerprint || '').trim())
}

const friendAcceptState = (item) => {
  const reqId = String(item?.requestId || '').trim()
  return reqId ? friendAcceptStates[reqId] || null : null
}

const canAcceptFriendVerification = (item) => {
  if (!isPendingFriendRequest(item) || !String(item.userName || '').trim()) return false
  const status = friendAcceptState(item)?.status
  return !['server_accepted', 'confirmed_contact', 'needs_review'].includes(status)
}

const isFriendAcceptLoading = (item) => {
  const reqId = String(item?.requestId || '').trim()
  return !!reqId && acceptingRequestId.value === reqId
}

const isFriendAcceptBusy = () => {
  return !selectedAccount.value || !!acceptingRequestId.value
}

const isFriendAcceptConfirming = (item) => {
  const reqId = String(item?.requestId || '').trim()
  return !!reqId && confirmingRequestId.value === reqId && canAcceptFriendVerification(item)
}

const friendAcceptBadge = (item) => {
  const state = friendAcceptState(item)
  if (state?.status === 'confirmed_contact') {
    return { label: '已通过', badgeClass: 'bg-[#dcfce7] text-[#166534]', testId: 'friend-accept-badge-confirmed' }
  }
  if (state?.status === 'server_accepted') {
    return { label: '服务端已受理', badgeClass: 'bg-[#ecfdf5] text-[#047857]', testId: 'friend-accept-badge-accepted' }
  }
  if (state?.status === 'needs_review') {
    return { label: '待核对', badgeClass: 'bg-[#fef3c7] text-[#92400e]', testId: 'friend-accept-badge-needs-review' }
  }
  if (isPendingFriendRequest(item)) {
    return { label: '待通过', badgeClass: 'bg-[#fef9c3] text-[#854d0e]', testId: 'friend-accept-badge-pending' }
  }
  if (item?.verificationState === 'accepted' || item?.verificationState === 'added') {
    return { label: '已添加', badgeClass: 'bg-[#f3f4f6] text-[#4b5563]', testId: 'friend-accept-badge-existing' }
  }
  if (item?.verificationState === 'expired') {
    return { label: '已过期', badgeClass: 'bg-[#f3f4f6] text-[#6b7280]', testId: 'friend-accept-badge-expired' }
  }
  return null
}

const friendAcceptFeedback = (item) => {
  const state = friendAcceptState(item)
  if (!state) return null
  if (state.status === 'confirmed_contact') {
    return {
      kind: 'success',
      testId: 'friend-accept-confirmed',
      message: '已通过好友验证，对方已在通讯录中确认为好友。',
    }
  }
  if (state.status === 'server_accepted') {
    return {
      kind: 'success',
      testId: 'friend-accept-server-accepted',
      message: '已通过好友验证（服务端已受理），等待微信本地同步联系人。',
    }
  }
  if (state.status === 'needs_review') {
    const suffix = state.detail ? `：${state.detail}` : ''
    return {
      kind: 'needs_review',
      message: `结果待核对（${state.errorCode || 'WECHAT_FRIEND_OUTCOME_UNKNOWN'}）：请先在微信客户端确认是否已成为好友，系统不会自动重试${suffix}`,
    }
  }
  if (state.status === 'error') {
    return {
      kind: 'error',
      message: state.errorCode ? `${state.errorCode}：${state.message}` : state.message,
    }
  }
  return null
}

const resetFriendAcceptState = () => {
  friendAcceptEpoch += 1
  confirmingRequestId.value = ''
  acceptingRequestId.value = ''
  resetFriendAcceptForm()
  for (const key of Object.keys(friendAcceptStates)) {
    delete friendAcceptStates[key]
  }
}

const openFriendAcceptConfirm = (item) => {
  if (!canAcceptFriendVerification(item) || isFriendAcceptBusy()) return
  const reqId = String(item.requestId || '').trim()
  if (!reqId) return
  if (confirmingRequestId.value !== reqId) {
    resetFriendAcceptForm()
  }
  confirmingRequestId.value = reqId
  if (!contactLabelsLoaded.value && !contactLabelsLoading.value) {
    void loadContactLabels()
  }
}

const cancelFriendAcceptConfirm = () => {
  confirmingRequestId.value = ''
  resetFriendAcceptForm()
}

const confirmAcceptFriendVerification = async (item) => {
  if (!canAcceptFriendVerification(item) || isFriendAcceptBusy()) return
  const currentAccount = String(selectedAccount.value || '').trim()
  const reqId = String(item.requestId || '').trim()
  const username = String(item.userName || '').trim()
  const fp = String(item.fingerprint || '').trim()
  if (!currentAccount) return

  const validated = validateFriendAcceptInput({
    remark: friendAcceptForm.remark,
    labels: friendAcceptForm.labels,
  })
  if (!validated.ok) {
    friendAcceptForm.validationError = validated.error
    return
  }

  const payload = {
    account: currentAccount,
    request_id: reqId,
    fingerprint: fp,
  }
  if (validated.remark) payload.remark = validated.remark
  if (validated.labels.length > 0) payload.labels = validated.labels

  const epoch = friendAcceptEpoch
  confirmingRequestId.value = ''
  resetFriendAcceptForm()
  acceptingRequestId.value = reqId
  friendAcceptStates[reqId] = { status: 'loading' }

  try {
    const resp = await api.acceptFriendVerification(payload)
    if (epoch !== friendAcceptEpoch || String(selectedAccount.value || '').trim() !== currentAccount) return

    const resultState = resp?.state
    const accepted = resultState === 'confirmed_contact' || resultState === 'server_accepted'
    if (resp?.request_id !== reqId || resp.username !== username
        || (resp.account !== undefined && resp.account !== currentAccount)
        || typeof resp.operation_id !== 'string' || !resp.operation_id.trim()
        || (resultState !== 'outcome_unknown' && resp.needs_review) || (accepted && resp.error_code)) {
      throw new Error('好友验证回执与本次申请不一致')
    }
    if (accepted) {
      friendAcceptStates[reqId] = { status: resultState, operationId: resp.operation_id }
      void loadContacts({ force: true })
    } else if (resultState === 'outcome_unknown') {
      friendAcceptStates[reqId] = {
        status: 'needs_review',
        errorCode: String(resp?.error_code || 'WECHAT_FRIEND_OUTCOME_UNKNOWN'),
        detail: String(resp?.detail || ''),
      }
    } else if (resultState === 'not_attempted') {
      friendAcceptStates[reqId] = {
        status: 'error',
        errorCode: String(resp?.error_code || 'NOT_ATTEMPTED'),
        message: String(resp?.detail || '好友通过未执行，请检查微信状态后重试'),
      }
    } else {
      friendAcceptStates[reqId] = {
        status: 'needs_review',
        errorCode: 'WECHAT_FRIEND_OUTCOME_UNKNOWN',
        detail: '后端未返回明确状态，请先在微信客户端确认',
      }
    }
  } catch (e) {
    if (epoch !== friendAcceptEpoch || String(selectedAccount.value || '').trim() !== currentAccount) return
    const { code, message, needsReview } = extractSendErrorMeta(e, '通过好友验证失败')
    if (code === 'WECHAT_FRIEND_OUTCOME_UNKNOWN' || needsReview || !isExplicitSendRejection(e)) {
      friendAcceptStates[reqId] = {
        status: 'needs_review',
        errorCode: code === 'SEND_ERROR' ? 'WECHAT_FRIEND_OUTCOME_UNKNOWN' : code,
        detail: message,
      }
    } else {
      friendAcceptStates[reqId] = {
        status: 'error',
        errorCode: code,
        message,
      }
    }
  } finally {
    if (epoch === friendAcceptEpoch && acceptingRequestId.value === reqId) {
      acceptingRequestId.value = ''
    }
  }
}

const openChatByUsername = (username) => {
  const u = String(username || '').trim()
  if (!u) return
  void navigateTo(`/chat/${encodeURIComponent(u)}`)
}

const openContactProfileFromChanges = ({ account, item } = {}) => {
  const currentAccount = String(selectedAccount.value || '').trim()
  const username = String(item?.username || '').trim()
  if (!currentAccount || !username || account !== currentAccount || !item?.inCurrentSnapshot) return
  const existing = contacts.value.find((contact) => contact.username === username)
  const target = existing || {
    username,
    displayName: String(item.displayName || username),
    nickname: String(item.currentNickname || ''),
    remark: String(item.currentRemark || ''),
    alias: String(item.alias || ''),
    type: String(item.contactType || 'friend'),
    officialAccountKind: String(item.officialAccountKind || ''),
    avatar: '',
  }
  void selectContact(target)
}

const contactTypeIconPaths = {
  user: [
    'M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8Z',
    'M4.5 20a7.5 7.5 0 0 1 15 0',
  ],
  users: [
    'M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8Z',
    'M2.5 20a6.5 6.5 0 0 1 13 0',
    'M17 11a3 3 0 1 0 0-6',
    'M17.5 20a5 5 0 0 0-3-4.6',
  ],
  message: [
    'M5 6.5h14v10H8l-3 3v-13Z',
  ],
  userX: [
    'M11 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8Z',
    'M3.5 20a7.5 7.5 0 0 1 11.2-6.5',
    'M17 14l4 4',
    'M21 14l-4 4',
  ],
}

const contactFilterCards = computed(() => [
  { key: 'friends', label: '好友', count: counts.friends, iconPaths: contactTypeIconPaths.user },
  { key: 'groups', label: '群聊', count: counts.groups, iconPaths: contactTypeIconPaths.users },
  { key: 'enterpriseFriends', label: '企微好友', count: counts.enterpriseFriends, iconPaths: contactTypeIconPaths.user },
  { key: 'enterpriseGroups', label: '企微群', count: counts.enterpriseGroups, iconPaths: contactTypeIconPaths.users },
  { key: 'officials', label: '公众号', count: counts.officials, iconPaths: contactTypeIconPaths.message },
  { key: 'services', label: '服务号', count: counts.services, iconPaths: contactTypeIconPaths.message },
  { key: 'formerFriends', label: '曾经的好友', count: counts.formerFriends, iconPaths: contactTypeIconPaths.userX },
  { key: 'blocked', label: '黑名单', count: counts.blocked, iconPaths: contactTypeIconPaths.userX },
])

const typeLabel = (contactOrType) => {
  const contact = typeof contactOrType === 'string' ? null : contactOrType
  const type = typeof contactOrType === 'string' ? contactOrType : contactOrType?.type
  if (type === 'friend') return '好友'
  if (type === 'group') return '群聊'
  if (type === 'enterprise_friend') return '企微好友'
  if (type === 'enterprise_group') return '企微群'
  if (type === 'official') {
    if (contact?.officialAccountKind === 'service') return '服务号'
    if (contact?.officialAccountKind === 'enterprise') return '企业号'
    return '公众号'
  }
  if (type === 'former_friend') return '曾经的好友'
  if (type === 'blocked') return '黑名单'
  return '其他'
}

const typeBadgeClass = (contactOrType) => {
  const contact = typeof contactOrType === 'string' ? null : contactOrType
  const type = typeof contactOrType === 'string' ? contactOrType : contactOrType?.type
  if (type === 'friend') return 'bg-blue-100 text-blue-700'
  if (type === 'group') return 'bg-green-100 text-green-700'
  if (type === 'enterprise_friend' || type === 'enterprise_group') return 'bg-orange-100 text-orange-700'
  if (type === 'official') {
    if (contact?.officialAccountKind === 'service') return 'bg-amber-100 text-amber-700'
    return 'bg-orange-100 text-orange-700'
  }
  if (type === 'former_friend') return 'bg-purple-100 text-purple-700'
  if (type === 'blocked') return 'bg-red-100 text-red-700'
  return 'bg-gray-100 text-gray-600'
}

const normalizeContactGroupKey = (value) => {
  const key = String(value || '').trim().toUpperCase()
  if (key.length === 1 && key >= 'A' && key <= 'Z') return key
  return '#'
}

const buildContactSortKey = (contact) => {
  const pinyinKey = String(contact?.pinyinKey || '').trim().toLowerCase()
  if (pinyinKey) return pinyinKey
  const nameKey = String(contact?.displayName || '').trim().toLowerCase()
  if (nameKey) return nameKey
  return String(contact?.username || '').trim().toLowerCase()
}

const toggleLabelFilterBar = () => {
  labelFilterOpen.value = !labelFilterOpen.value
  if (!labelFilterOpen.value) {
    activeLabelFilter.value = null
  }
}

const onLabelFilterChange = (payload) => {
  if (!payload || !payload.labelId || payload.status === 'all') {
    activeLabelFilter.value = null
    return
  }
  if (payload.status === 'ok') {
    const usernames = new Set(
      (Array.isArray(payload.usernames) ? payload.usernames : [])
        .map((u) => String(u || '').trim())
        .filter(Boolean),
    )
    activeLabelFilter.value = {
      labelId: String(payload.labelId),
      labelName: String(payload.labelName || payload.labelId),
      status: 'ok',
      usernames,
    }
    if (selectedContact.value && !usernames.has(selectedContact.value.username)) {
      resetContactProfile()
    }
    resetVisibleContacts()
    return
  }
  if (payload.status === 'empty_label') {
    activeLabelFilter.value = {
      labelId: String(payload.labelId),
      labelName: String(payload.labelName || payload.labelId),
      status: 'empty_label',
      usernames: new Set(),
    }
    resetContactProfile()
    resetVisibleContacts()
    return
  }
  activeLabelFilter.value = {
    labelId: String(payload.labelId),
    labelName: String(payload.labelName || payload.labelId),
    status: String(payload.status || 'loading'),
    usernames: null,
  }
}

const onExportContactsByLabel = (payload) => {
  const currentAccount = String(selectedAccount.value || '').trim()
  const targetAccount = String(payload?.account || '').trim()
  const labelId = String(payload?.labelId || '').trim()
  if (!currentAccount || !labelId || targetAccount !== currentAccount) return
  try {
    if (typeof sessionStorage !== 'undefined') {
      sessionStorage.setItem(
        'xwechat:pending-export-label',
        JSON.stringify({ account: targetAccount, labelId }),
      )
    }
  } catch {}
  void navigateTo({ path: '/chat', query: { account: targetAccount, exportLabel: labelId } })
}

const filteredContacts = computed(() => {
  const list = Array.isArray(contacts.value) ? contacts.value : []
  const filter = activeLabelFilter.value
  if (!filter || !filter.labelId) return list
  if (filter.status === 'empty_label') return []
  if (filter.status === 'ok' && filter.usernames instanceof Set) {
    return list.filter((contact) => filter.usernames.has(String(contact?.username || '')))
  }
  return list
})

const PURE_LOWER_ALNUM_RE = /^[0-9a-z]*$/

const CONTACT_SORT_COLLATOR = typeof Intl !== 'undefined' && typeof Intl.Collator === 'function'
  ? new Intl.Collator('zh-CN')
  : null

const compareContactSortText = (a, b) => (
  CONTACT_SORT_COLLATOR ? CONTACT_SORT_COLLATOR.compare(a, b) : a.localeCompare(b)
)

const sortedContacts = computed(() => {
  const list = filteredContacts.value
  const rows = list.map((contact) => {
    const sortKey = buildContactSortKey(contact)
    return {
      contact,
      groupKey: normalizeContactGroupKey(contact?.pinyinInitial),
      sortKey,
      asciiSort: PURE_LOWER_ALNUM_RE.test(sortKey),
      usernameKey: String(contact?.username || '').trim().toLowerCase(),
    }
  })

  rows.sort((a, b) => {
    if (a.groupKey !== b.groupKey) {
      if (a.groupKey === '#') return 1
      if (b.groupKey === '#') return -1
      return a.groupKey < b.groupKey ? -1 : 1
    }
    const cmpKey = a.asciiSort && b.asciiSort
      ? (a.sortKey < b.sortKey ? -1 : (a.sortKey > b.sortKey ? 1 : 0))
      : compareContactSortText(a.sortKey, b.sortKey)
    if (cmpKey !== 0) return cmpKey
    return a.usernameKey < b.usernameKey ? -1 : (a.usernameKey > b.usernameKey ? 1 : 0)
  })

  return rows.map((row) => row.contact)
})

const groupContacts = (list) => {
  const groups = []
  for (const contact of Array.isArray(list) ? list : []) {
    const groupKey = normalizeContactGroupKey(contact?.pinyinInitial)
    const last = groups[groups.length - 1]
    if (!last || last.key !== groupKey) {
      groups.push({ key: groupKey, items: [contact] })
    } else {
      last.items.push(contact)
    }
  }
  return groups
}

const visibleContacts = computed(() => sortedContacts.value.slice(0, visibleContactLimit.value))

const visibleGroupedContacts = computed(() => groupContacts(visibleContacts.value))

const resetVisibleContacts = () => {
  visibleContactLimit.value = CONTACTS_RENDER_BATCH_SIZE
}

const showMoreContacts = () => {
  visibleContactLimit.value = Math.min(
    sortedContacts.value.length,
    visibleContactLimit.value + CONTACTS_RENDER_BATCH_SIZE,
  )
}

const onContactsScroll = (event) => {
  const el = event?.target
  if (!el || visibleContactLimit.value >= sortedContacts.value.length) return
  if (el.scrollTop + el.clientHeight >= el.scrollHeight - 240) {
    showMoreContacts()
  }
}

const isDesktopExportRuntime = () => {
  return !!(process.client && window?.wechatDesktop?.chooseDirectory)
}

const isWebDirectoryPickerSupported = () => {
  return !!(process.client && typeof window.showDirectoryPicker === 'function')
}

const ensureWebExportWritePermission = async () => {
  const handle = exportFolderHandle.value
  if (!handle || typeof handle.getFileHandle !== 'function') {
    throw new Error('请先选择浏览器导出目录')
  }
  if (typeof handle.requestPermission !== 'function') return

  let permission = 'prompt'
  try {
    permission = await handle.requestPermission({ mode: 'readwrite' })
  } catch {
    throw new Error('无法获得导出目录写入权限，请点击“更改”重新选择目录，并在弹窗中允许写入')
  }
  if (permission !== 'granted') {
    throw new Error('未获得导出目录写入权限，请点击“更改”重新选择目录，并在弹窗中允许写入')
  }
}

const hasSelectedContactTypes = computed(() => {
  return !!(
    contactTypes.friends ||
    contactTypes.groups ||
    contactTypes.enterpriseFriends ||
    contactTypes.enterpriseGroups ||
    contactTypes.officials ||
    contactTypes.services ||
    contactTypes.formerFriends ||
    contactTypes.blocked
  )
})

const selectedContactTypeCount = computed(() => {
  return [
    contactTypes.friends,
    contactTypes.groups,
    contactTypes.enterpriseFriends,
    contactTypes.enterpriseGroups,
    contactTypes.officials,
    contactTypes.services,
    contactTypes.formerFriends,
    contactTypes.blocked,
  ].filter(Boolean).length
})

const buildContactIncludeParams = () => {
  return {
    include_friends: !!contactTypes.friends,
    include_groups: !!contactTypes.groups,
    include_enterprise_friends: !!contactTypes.enterpriseFriends,
    include_enterprise_groups: !!contactTypes.enterpriseGroups,
    include_officials: !!(contactTypes.officials || contactTypes.services),
    include_official_subscriptions: !!contactTypes.officials,
    include_official_services: !!contactTypes.services,
    include_former_friends: !!contactTypes.formerFriends,
    include_blocked: !!contactTypes.blocked,
  }
}

const buildContactTypePayload = () => {
  return {
    friends: !!contactTypes.friends,
    groups: !!contactTypes.groups,
    enterprise_friends: !!contactTypes.enterpriseFriends,
    enterprise_groups: !!contactTypes.enterpriseGroups,
    officials: !!(contactTypes.officials || contactTypes.services),
    official_subscriptions: !!contactTypes.officials,
    official_services: !!contactTypes.services,
    former_friends: !!contactTypes.formerFriends,
    blocked: !!contactTypes.blocked,
  }
}

const buildContactsLoadKey = () => JSON.stringify({
  account: String(selectedAccount.value || ''),
  keyword: String(searchKeyword.value || ''),
  ...buildContactIncludeParams(),
})

watch([exportFormat, cardSelection, buildContactsLoadKey, privacyMode], () => {
  exportOk.value = false
  exportMsg.value = ''
}, { flush: 'sync' })

const canExport = computed(() => {
  if (exportFormat.value === 'vcf' && (!cardSelection.value || privacyMode.value || !contactTypes.friends)) return false
  const hasExportTarget = isDesktopExportRuntime()
    ? !!exportFolder.value
    : !!exportFolderHandle.value
  return !!selectedAccount.value && hasExportTarget && hasSelectedContactTypes.value
})

const safeExportPart = (value) => {
  const cleaned = String(value || '').trim().replace(/[^0-9A-Za-z._-]+/g, '_').replace(/^[._-]+|[._-]+$/g, '')
  return cleaned || 'account'
}

const buildExportTimestamp = () => {
  const now = new Date()
  const pad = (n) => String(n).padStart(2, '0')
  return `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}_${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`
}

const escapeCsvCell = (value) => {
  const text = String(value == null ? '' : value)
  if (/[",\n\r]/.test(text)) return `"${text.replace(/"/g, '""')}"`
  return text
}

const renderContactHtmlValue = (value) => {
  const text = String(value == null ? '' : value).trim()
  return text ? escapeHtml(text) : '<span class="empty-value">未填写</span>'
}

const contactHtmlIdentityFields = [['username', '用户名'], ['displayName', '显示名称']]
const contactHtmlDetailFields = [
  ['remark', '备注'],
  ['nickname', '昵称'],
  ['alias', '微信号'],
  ['region', '地区'],
  ['source', '来源'],
]

const renderContactHtmlCard = (row, includeAvatar) => {
  const displayName = [row?.displayName, row?.remark, row?.nickname, row?.username]
    .map((value) => String(value || '').trim())
    .find(Boolean) || '未命名联系人'
  const initial = Array.from(displayName)[0]?.toUpperCase() || '?'
  const rawAvatarUrl = includeAvatar ? String(row?.avatarLink || '').trim() : ''
  const avatarUrl = /^https?:\/\//i.test(rawAvatarUrl) ? rawAvatarUrl : ''
  const avatarImage = avatarUrl
    ? `<span class="contact-avatar fallback">${escapeHtml(initial)}</span><img class="contact-avatar" src="${escapeHtml(avatarUrl)}" alt="${escapeHtml(displayName)}的头像" loading="lazy" referrerpolicy="no-referrer" onerror="this.hidden=true">`
    : `<span class="contact-avatar fallback">${escapeHtml(initial)}</span>`
  const identity = contactHtmlIdentityFields.map(([key, label]) => (
    `<div class="contact-field"><span>${escapeHtml(label)}</span><b>${renderContactHtmlValue(row?.[key])}</b></div>`
  )).join('')
  const details = contactHtmlDetailFields.map(([key, label]) => (
    `<div class="contact-field"><span>${escapeHtml(label)}</span><b>${renderContactHtmlValue(row?.[key])}</b></div>`
  )).join('')

  return `<article class="contact-card">
  <div class="contact-head"><figure><div class="avatar-frame">${avatarImage}</div></figure><div class="identity-fields">${identity}</div></div>
  <div class="contact-details">${details}</div>
</article>`
}

const buildContactsHtmlDocument = async ({ account, contacts, includeAvatar }) => {
  const cards = contacts.map((row) => renderContactHtmlCard(row, includeAvatar)).join('\n')
  const content = cards
    ? `<section class="contact-grid">${cards}</section>`
    : '<div class="empty-state">没有符合条件的联系人</div>'
  const styles = await $fetch('/chat/contacts/export/style', {
    baseURL: apiBase,
    responseType: 'text',
  })
  return `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>联系人导出</title><style>${styles}</style></head><body><div class="records-page"><main class="records-frame"><header class="masthead"><div><h1>联系人</h1><span class="count">共<strong>${contacts.length}</strong>个联系人</span></div><div class="export-meta">账号 ${escapeHtml(account)}</div></header><div class="section-bar"><strong>全部联系人</strong><span>已显示 ${contacts.length} 个</span></div>${content}</main></div></body></html>`
}

const numberFrom = (...values) => {
  for (const value of values) {
    const n = Number(value)
    if (Number.isFinite(n)) return n
  }
  return 0
}

const resetCounts = () => {
  counts.friends = 0
  counts.groups = 0
  counts.enterpriseFriends = 0
  counts.enterpriseGroups = 0
  counts.officials = 0
  counts.services = 0
  counts.formerFriends = 0
  counts.blocked = 0
  counts.total = 0
}

const applyCounts = (source = {}) => {
  counts.friends = numberFrom(source.friends, source.private)
  counts.groups = numberFrom(source.groups, source.group)
  counts.enterpriseFriends = numberFrom(source.enterpriseFriends)
  counts.enterpriseGroups = numberFrom(source.enterpriseGroups)
  counts.officials = numberFrom(source.officialSubscriptions, source.official_subscription, source.officials)
  counts.services = numberFrom(source.services, source.officialServices, source.official_service)
  counts.formerFriends = numberFrom(source.formerFriends, source.former_friends, source.former_friend)
  counts.blocked = numberFrom(source.blocked)
  counts.total = numberFrom(
    source.total,
    counts.friends + counts.groups + counts.enterpriseFriends + counts.enterpriseGroups + counts.officials + counts.services + counts.formerFriends + counts.blocked,
  )
}

const buildExportContactsPayload = async () => {
  const resp = await api.listChatContacts({
    account: selectedAccount.value,
    source: 'auto',
    keyword: searchKeyword.value || '',
    ...buildContactIncludeParams(),
  })
  const contactsList = Array.isArray(resp?.contacts) ? resp.contacts : []
  const exportContacts = contactsList.map((item) => {
    const row = {
      username: String(item?.username || ''),
      displayName: String(item?.displayName || ''),
      remark: String(item?.remark || ''),
      nickname: String(item?.nickname || ''),
      alias: String(item?.alias || ''),
      type: String(item?.type || ''),
      officialAccountKind: String(item?.officialAccountKind || ''),
      officialAccountType: item?.officialAccountType == null ? '' : String(item?.officialAccountType),
      region: String(item?.region || ''),
      country: String(item?.country || ''),
      province: String(item?.province || ''),
      city: String(item?.city || ''),
      source: String(item?.source || ''),
      sourceScene: item?.sourceScene == null ? '' : String(item?.sourceScene),
    }
    if (includeAvatarLink.value) {
      row.avatarLink = String(item?.avatarLink || item?.avatar || '')
    }
    return row
  })

  return {
    account: String(selectedAccount.value || ''),
    count: exportContacts.length,
    contacts: exportContacts,
  }
}

const exportContentBase64 = async (content) => {
  const bytes = typeof content === 'string'
    ? new TextEncoder().encode(content)
    : new Uint8Array(await content.arrayBuffer())
  const chunks = []
  for (let offset = 0; offset < bytes.length; offset += 0x8000) {
    chunks.push(String.fromCharCode(...bytes.subarray(offset, offset + 0x8000)))
  }
  return btoa(chunks.join(''))
}

const exportContentFromBase64 = (value) => {
  const binary = atob(String(value || ''))
  const bytes = new Uint8Array(binary.length)
  for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index)
  return bytes
}

const writeWebExportFile = async ({ fileName, content, seal = true, assertCurrent }) => {
  if (!exportFolderHandle.value || typeof exportFolderHandle.value.getFileHandle !== 'function') {
    throw new Error('未选择浏览器导出目录')
  }
  const sealed = seal
    ? await $fetch('/chat/contacts/export/seal', {
        baseURL: apiBase,
        method: 'POST',
        body: {
          file_name: fileName,
          content_base64: await exportContentBase64(content),
        },
      })
    : null
  if (seal && (sealed?.integrityFormat !== 'xwechat-sha256' || sealed.checksumsFileName !== fileName + '.checksums.json' || !sealed.checksums)) {
    throw new Error('未收到有效的导出校验文件。')
  }
  assertCurrent?.()
  const fileHandle = await exportFolderHandle.value.getFileHandle(fileName, { create: true })
  const writable = await fileHandle.createWritable()
  await writable.write(sealed?.protectedContentBase64 ? exportContentFromBase64(sealed.protectedContentBase64) : content)
  await writable.close()
  if (sealed) {
    await writeWebExportFile({ fileName: sealed.checksumsFileName, content: sealed.checksums, seal: false, assertCurrent })
  }
}

const exportContactsInWeb = async (selection, assertCurrent) => {
  if (selection) {
    const account = selectedAccount.value
    const result = await api.contactVcards({
      ...selection,
      account,
      source: 'auto',
      keyword: selection.keyword !== undefined ? String(selection.keyword) : (searchKeyword.value || ''),
      contact_types: buildContactTypePayload(),
    })
    assertCurrent()
    if (account !== result.account || result.count !== selection.selected_usernames.length || typeof result.content !== 'string' || !result.content) {
      throw new Error('导出内容与预览名单不一致。')
    }
    const fileName = `contacts_${safeExportPart(account)}_${buildExportTimestamp()}_${crypto.randomUUID().slice(0, 8)}.vcf`
    await writeWebExportFile({ fileName, content: result.content, assertCurrent })
    return { count: result.count, outputPath: `${exportFolder.value}/${fileName}` }
  }
  const fmt = String(exportFormat.value || 'json').toLowerCase()
  if (!['html', 'json', 'txt', 'excel', 'csv'].includes(fmt)) {
    throw new Error('不支持的导出格式')
  }
  if (!exportFolderHandle.value) {
    throw new Error('请先选择导出目录')
  }

  const payload = await buildExportContactsPayload()
  const extension = fmt === 'excel' ? 'xlsx' : fmt
  const fileName = `contacts_${safeExportPart(payload.account)}_${buildExportTimestamp()}.${extension}`
  const columns = [
    ['username', '用户名'],
    ['displayName', '显示名称'],
    ['remark', '备注'],
    ['nickname', '昵称'],
    ['alias', '微信号'],
    ['type', '类型'],
    ['officialAccountKind', '公众号类型'],
    ['officialAccountType', '公众号类型码'],
    ['region', '地区'],
    ['country', '国家/地区码'],
    ['province', '省份'],
    ['city', '城市'],
    ['source', '来源'],
    ['sourceScene', '来源场景码'],
  ]
  if (includeAvatarLink.value) {
    columns.push(['avatarLink', '头像链接'])
  }

  if (fmt === 'json') {
    const jsonPayload = {
      exportedAt: new Date().toISOString().replace(/\.\d{3}Z$/, 'Z'),
      account: payload.account,
      count: payload.count,
      filters: {
        keyword: String(searchKeyword.value || ''),
        contactTypes: {
          ...buildContactTypePayload(),
        },
        includeAvatarLink: !!includeAvatarLink.value,
      },
      contacts: payload.contacts,
    }
    await writeWebExportFile({ fileName, content: JSON.stringify(jsonPayload, null, 2) })
  } else if (fmt === 'csv') {
    const lines = [columns.map(([, label]) => escapeCsvCell(label)).join(',')]
    for (const row of payload.contacts) {
      lines.push(columns.map(([key]) => escapeCsvCell(row[key])).join(','))
    }
    await writeWebExportFile({ fileName, content: `\uFEFF${lines.join('\n')}` })
  } else if (fmt === 'txt') {
    const lines = ['联系人导出', `账号: ${payload.account}`, `数量: ${payload.count}`, '']
    for (const [index, row] of payload.contacts.entries()) {
      const details = columns
        .map(([key, label]) => `${label}: ${String(row?.[key] == null ? '' : row[key])}`)
        .filter((value) => !value.endsWith(': '))
      lines.push(`[${index + 1}] ${details.join(' | ')}`)
    }
    await writeWebExportFile({ fileName, content: `${lines.join('\n')}\n` })
  } else if (fmt === 'html') {
    const document = await buildContactsHtmlDocument({
      account: payload.account,
      contacts: payload.contacts,
      includeAvatar: !!includeAvatarLink.value,
    })
    await writeWebExportFile({ fileName, content: document })
  } else {
    const { createXlsxBlob } = await import('~/lib/xlsx-export')
    await writeWebExportFile({
      fileName,
      content: createXlsxBlob({
        sheetName: '联系人',
        headers: columns.map(([, label]) => label),
        rows: payload.contacts.map((row) => columns.map(([key]) => row?.[key] == null ? '' : row[key]))
      })
    })
  }

  return {
    count: payload.count,
    outputPath: `${exportFolder.value}/${fileName}`,
  }
}

const loadAccounts = async ({ force = false } = {}) => {
  await chatAccounts.ensureLoaded({ force: Boolean(force) })
}

let contactsLoadRequestId = 0
let contactsLoadInFlightKey = ''
let contactsLoadInFlightPromise = null
let lastContactsLoadKey = ''
let lastLoadedAccount = ''
let contactsController = null
let friendVerificationController = null
let initialized = false
let pageActive = true
let pendingReloadOnActivate = false
let pendingProfileReloadOnActivate = false
let unmounted = false

const clearContactsPageState = () => {
  if (keywordTimer) {
    clearTimeout(keywordTimer)
    keywordTimer = null
  }
  if (friendVerificationKeywordTimer) {
    clearTimeout(friendVerificationKeywordTimer)
    friendVerificationKeywordTimer = null
  }
  contactsController?.abort()
  contactsController = null
  friendVerificationController?.abort()
  friendVerificationController = null
  resetContactProfile()
  contactsLoadRequestId += 1
  contactsLoadInFlightKey = ''
  contactsLoadInFlightPromise = null
  lastContactsLoadKey = ''
  lastLoadedAccount = ''
  contacts.value = []
  resetVisibleContacts()
  error.value = ''
  loading.value = false
  resetCounts()
  friendVerificationRequestId += 1
  resetFriendVerifications()
  friendVerificationLoading.value = false
  resetFriendAcceptState()
  resetContactLabelsState()
  activeLabelFilter.value = null
  labelFilterOpen.value = false
  friendVerificationExportOpen.value = false
  referralsOpen.value = false
  cardSelection.value = null
  pendingVcfCount.value = 0
  exportMsg.value = ''
  exportOk.value = false
  for (const key of Object.keys(avatarBroken)) delete avatarBroken[key]
}

const loadContacts = async (options = {}) => {
  if (unmounted || isSuspended.value) {
    if (!unmounted) clearContactsPageState()
    return
  }
  if (!selectedAccount.value) {
    contactsController?.abort()
    contactsController = null
    contactsLoadRequestId += 1
    contactsLoadInFlightPromise = null
    contactsLoadInFlightKey = ''
    contacts.value = []
    resetVisibleContacts()
    resetCounts()
    lastContactsLoadKey = ''
    return
  }

  const loadKey = buildContactsLoadKey()
  if (!options.force && contactsLoadInFlightPromise && contactsLoadInFlightKey === loadKey) {
    return contactsLoadInFlightPromise.catch(() => {})
  }
  if (!options.force && lastContactsLoadKey === loadKey) {
    return
  }

  contactsController?.abort()
  const controller = new AbortController()
  contactsController = controller
  const requestId = ++contactsLoadRequestId
  loading.value = true
  error.value = ''

  const promise = (async () => {
    const resp = await api.listChatContacts({
      account: selectedAccount.value,
      source: options.original ? 'decrypted' : 'auto',
      keyword: searchKeyword.value || '',
      refresh: Boolean(options.force),
      signal: controller.signal,
      ...buildContactIncludeParams(),
    })
    if (unmounted || isSuspended.value || controller.signal.aborted || requestId !== contactsLoadRequestId) return
    if (options.original) destination.verify(options.original, resp)
    if (!Array.isArray(resp?.contacts)) throw new Error('联系人列表响应无效。')
    contacts.value = resp.contacts
    if (selectedContact.value && !contacts.value.some(contact => contact.username === selectedContact.value.username)) {
      resetContactProfile()
    }
    resetVisibleContacts()
    applyCounts(resp?.counts || {})
    lastContactsLoadKey = loadKey
    lastLoadedAccount = String(selectedAccount.value || '')
  })()

  contactsLoadInFlightKey = loadKey
  contactsLoadInFlightPromise = promise

  try {
    await promise
  } catch (e) {
    if (!unmounted && !isSuspended.value && !isAbortError(e, controller) && requestId === contactsLoadRequestId) {
      const statusCode = Number(e?.status || e?.statusCode || e?.response?.status || 0)
      if (statusCode === 423) {
        clearContactsPageState()
        error.value = typeof e?.data?.detail === 'string' ? e.data.detail : (e?.message || '应用已锁定，请解锁后重试。')
        return
      }
      contacts.value = []
      resetVisibleContacts()
      resetCounts()
      error.value = e?.message || '加载联系人失败'
    }
  } finally {
    if (contactsController === controller) contactsController = null
    if (contactsLoadInFlightPromise === promise) {
      contactsLoadInFlightPromise = null
      contactsLoadInFlightKey = ''
    }
    if (!unmounted && requestId === contactsLoadRequestId) {
      loading.value = false
    }
  }
}

let friendVerificationRequestId = 0

const resetFriendVerifications = () => {
  friendVerifications.value = []
  friendVerificationTotal.value = 0
  friendVerificationHasMore.value = false
  friendVerificationError.value = ''
}

const loadFriendVerifications = async (options = {}) => {
  if (unmounted || isSuspended.value) {
    if (!unmounted) clearContactsPageState()
    return
  }
  if (!selectedAccount.value) {
    friendVerificationController?.abort()
    friendVerificationController = null
    friendVerificationRequestId += 1
    resetFriendVerifications()
    friendVerificationLoading.value = false
    return
  }

  const append = !!options.append
  friendVerificationController?.abort()
  const controller = new AbortController()
  friendVerificationController = controller
  const requestId = ++friendVerificationRequestId
  friendVerificationLoading.value = true
  friendVerificationError.value = ''

  try {
    const resp = await api.listFriendVerifications({
      account: selectedAccount.value,
      q: friendVerificationKeyword.value || '',
      limit: FRIEND_VERIFICATION_PAGE_SIZE,
      offset: append ? friendVerifications.value.length : 0,
      signal: controller.signal,
    })
    if (unmounted || isSuspended.value || controller.signal.aborted || requestId !== friendVerificationRequestId) return
    const items = Array.isArray(resp?.items) ? resp.items : []
    friendVerifications.value = append ? [...friendVerifications.value, ...items] : items
    friendVerificationTotal.value = Number(resp?.total || 0)
    friendVerificationHasMore.value = !!resp?.hasMore
  } catch (e) {
    if (!unmounted && !isSuspended.value && !isAbortError(e, controller) && requestId === friendVerificationRequestId) {
      const statusCode = Number(e?.status || e?.statusCode || e?.response?.status || 0)
      if (statusCode === 423) {
        clearContactsPageState()
        friendVerificationError.value = typeof e?.data?.detail === 'string' ? e.data.detail : (e?.message || '应用已锁定，请解锁后重试。')
        return
      }
      if (!append) friendVerifications.value = []
      friendVerificationTotal.value = append ? friendVerificationTotal.value : 0
      friendVerificationHasMore.value = false
      friendVerificationError.value = e?.message || '加载好友验证记录失败'
    }
  } finally {
    if (friendVerificationController === controller) friendVerificationController = null
    if (!unmounted && requestId === friendVerificationRequestId) {
      friendVerificationLoading.value = false
    }
  }
}

const loadMoreFriendVerifications = () => {
  return loadFriendVerifications({ append: true })
}

let keywordTimer = null
watch(() => searchKeyword.value, () => {
  if (unmounted || isSuspended.value) return
  if (!pageActive) {
    pendingReloadOnActivate = true
    return
  }
  if (keywordTimer) clearTimeout(keywordTimer)
  keywordTimer = setTimeout(() => {
    void loadContacts()
  }, 250)
})

watch(() => [
  selectedAccount.value,
  contactTypes.friends,
  contactTypes.groups,
  contactTypes.enterpriseFriends,
  contactTypes.enterpriseGroups,
  contactTypes.officials,
  contactTypes.services,
  contactTypes.formerFriends,
  contactTypes.blocked,
], () => {
  if (!initialized || unmounted || isSuspended.value) return
  if (!pageActive) {
    pendingReloadOnActivate = true
    return
  }
  void loadContacts()
})

let friendVerificationKeywordTimer = null
watch(() => friendVerificationKeyword.value, () => {
  if (unmounted || isSuspended.value) return
  if (!pageActive) {
    pendingReloadOnActivate = true
    return
  }
  if (friendVerificationKeywordTimer) clearTimeout(friendVerificationKeywordTimer)
  friendVerificationKeywordTimer = setTimeout(() => {
    void loadFriendVerifications()
  }, 250)
})

watch(() => selectedAccount.value, () => {
  if (!initialized) return
  clearContactsPageState()
  if (unmounted || isSuspended.value) return
  if (!pageActive) {
    pendingReloadOnActivate = true
    return
  }
  void loadFriendVerifications()
}, { flush: 'sync' })

watch(isSuspended, (suspended, prevSuspended) => {
  if (suspended) {
    clearContactsPageState()
    if (!pageActive) pendingReloadOnActivate = true
    return
  }
  if (prevSuspended && !suspended && initialized && !unmounted) {
    clearContactsPageState()
    if (!pageActive) {
      pendingReloadOnActivate = true
      return
    }
    void (async () => {
      const hadAccount = Boolean(selectedAccount.value)
      if (!hadAccount) {
        await loadAccounts({ force: true })
        if (unmounted || !pageActive || isSuspended.value) return
      }
      if (!selectedAccount.value) return
      void loadContacts({ force: hadAccount })
      if (hadAccount) {
        void loadFriendVerifications()
      }
    })()
  }
}, { flush: 'sync' })

const chooseExportFolder = async () => {
  exportMsg.value = ''
  exportOk.value = false
  try {
    if (!process.client) {
      exportMsg.value = '当前环境不支持选择导出目录'
      return
    }

    if (isDesktopExportRuntime()) {
      const result = await window.wechatDesktop.chooseDirectory({ title: '选择导出目录' })
      if (result && !result.canceled && Array.isArray(result.filePaths) && result.filePaths.length > 0) {
        exportFolder.value = String(result.filePaths[0] || '')
        exportFolderHandle.value = null
      }
      return
    }

    if (isWebDirectoryPickerSupported()) {
      const handle = await window.showDirectoryPicker({ mode: 'readwrite' })
      if (handle) {
        exportFolderHandle.value = handle
        exportFolder.value = `浏览器目录：${String(handle.name || '已选择')}`
      }
      return
    }

    exportMsg.value = '当前浏览器不支持目录选择，请使用桌面端或 Chromium 新版浏览器'
  } catch (e) {
    exportMsg.value = e?.message || '选择文件夹失败'
    exportOk.value = false
  }
}

const clearExportFolderSelection = () => {
  exportFolder.value = ''
  exportFolderHandle.value = null
  exportMsg.value = ''
  exportOk.value = false
}

const startExport = async () => {
  if (unmounted || isSuspended.value) return
  exportMsg.value = ''
  exportOk.value = false

  if (!canExport.value) {
    exportMsg.value = '请先选择账号、导出目录，并在左侧至少勾选一种联系人类型'
    return
  }

  const selection = cardSelection.value
  const folder = exportFolderHandle.value
  const format = exportFormat.value
  const account = selectedAccount.value
  const assertCurrent = () => {
    if (unmounted || isSuspended.value) throw new Error('应用已锁定，导出已中止。')
    if (account !== selectedAccount.value || format !== exportFormat.value || folder !== exportFolderHandle.value ||
        selection !== cardSelection.value) throw new Error('账号、名单或保存目录已变化，请重新确认。')
  }
  exporting.value = true
  try {
    const desktopRuntime = isDesktopExportRuntime()
    if (!desktopRuntime) {
      await ensureWebExportWritePermission()
    }
    assertCurrent()
    const resp = desktopRuntime
      ? await api.exportChatContacts({
          ...selection,
          account: selectedAccount.value,
          source: 'auto',
          output_dir: exportFolder.value,
          format: exportFormat.value,
          include_avatar_link: includeAvatarLink.value,
          keyword: format === 'vcf' && selection?.keyword !== undefined ? String(selection.keyword) : (searchKeyword.value || ''),
          contact_types: buildContactTypePayload()
        })
      : await exportContactsInWeb(selection, assertCurrent)
    assertCurrent()
    if (selection && (resp?.count !== selection.selected_usernames.length || !resp.outputPath ||
        (desktopRuntime && (resp.account !== account || resp.status !== 'success')))) {
      throw new Error('导出结果未确认，请检查保存目录。')
    }
    exportOk.value = true
    exportMsg.value = `导出成功：${resp?.outputPath || ''}\n共 ${Number(resp?.count || 0)} 个联系人`
  } catch (e) {
    exportOk.value = false
    if (!unmounted && !isSuspended.value && account === selectedAccount.value && selection === cardSelection.value) {
      exportMsg.value = isAbortError(e) ? '已取消导出' : e?.message || '导出失败'
    }
  } finally {
    if (!unmounted) exporting.value = false
  }
}

const loadContactsAndFocusDestination = async (original) => {
  await loadContacts({ original })
  if (unmounted || !pageActive || isSuspended.value) return
  if (original && original === destination.target.value && !error.value) {
    const index = sortedContacts.value.findIndex(contact => contact.username === original.username)
    if (index < 0) error.value = '该联系人已不在当前账号的好友列表中。'
    else {
      visibleContactLimit.value = Math.max(visibleContactLimit.value, index + 1)
      await selectContact(sortedContacts.value[index], original)
      if (unmounted || !pageActive || isSuspended.value) return
      if (!profileError.value && selectedContact.value?.username === original.username) {
        try { await destination.focus(original) }
        catch (cause) { if (!unmounted && !isSuspended.value) profileError.value = cause.message }
      }
    }
  }
}

onMounted(async () => {
  privacyStore.init()
  const original = destination.target.value
  await loadAccounts()
  if (unmounted) return
  initialized = true
  if (isSuspended.value) {
    clearContactsPageState()
    return
  }
  if (!pageActive) {
    pendingReloadOnActivate = true
    return
  }
  if (original && destination.target.value !== original) return
  await loadContactsAndFocusDestination(original)
  if (unmounted || !pageActive || isSuspended.value) return
  await loadFriendVerifications()
})

onActivated(() => {
  if (unmounted) return
  pageActive = true
  if (!initialized) return
  if (isSuspended.value) {
    clearContactsPageState()
    pendingReloadOnActivate = true
    return
  }
  const original = destination.target.value
  const currentAccount = String(selectedAccount.value || '')
  const accountChanged = currentAccount !== lastLoadedAccount
  if (original) {
    pendingReloadOnActivate = false
    void (async () => {
      if (!selectedAccount.value) {
        await loadAccounts()
        if (unmounted || !pageActive || isSuspended.value) return
      }
      if (destination.target.value !== original) return
      await loadContactsAndFocusDestination(original)
      if (unmounted || !pageActive || isSuspended.value) return
      if (accountChanged || !friendVerifications.value.length) {
        await loadFriendVerifications()
      }
    })()
    return
  }
  if (pendingReloadOnActivate || accountChanged) {
    pendingReloadOnActivate = false
    const shouldReloadProfile = !accountChanged && pendingProfileReloadOnActivate
    pendingProfileReloadOnActivate = false
    void (async () => {
      if (!selectedAccount.value) {
        await loadAccounts({ force: true })
        if (unmounted || !pageActive || isSuspended.value) return
      }
      if (!selectedAccount.value) return
      await loadContacts({ force: true })
      if (unmounted || !pageActive || isSuspended.value) return
      if (shouldReloadProfile && selectedContact.value && !contactProfile.value) {
        void selectContact(selectedContact.value)
      }
      await loadFriendVerifications()
    })()
    return
  }
  if (pendingProfileReloadOnActivate) {
    pendingProfileReloadOnActivate = false
    if (selectedContact.value && !contactProfile.value) {
      void selectContact(selectedContact.value)
    }
  }
})

onDeactivated(() => {
  pageActive = false
  if (keywordTimer || friendVerificationKeywordTimer || contactsController || friendVerificationController) {
    pendingReloadOnActivate = true
  }
  if (profileController) {
    pendingProfileReloadOnActivate = true
  }
  if (keywordTimer) {
    clearTimeout(keywordTimer)
    keywordTimer = null
  }
  if (friendVerificationKeywordTimer) {
    clearTimeout(friendVerificationKeywordTimer)
    friendVerificationKeywordTimer = null
  }
  contactsController?.abort()
  contactsController = null
  friendVerificationController?.abort()
  friendVerificationController = null
  profileController?.abort()
  profileController = null
  profileLoading.value = false
  contactLabelsController?.abort()
  contactLabelsController = null
  friendVerificationExportOpen.value = false
  referralsOpen.value = false
  labelFilterOpen.value = false
})

onUnmounted(() => {
  unmounted = true
  pageActive = false
  contactsController?.abort()
  contactsController = null
  friendVerificationController?.abort()
  friendVerificationController = null
  resetContactProfile()
  resetFriendAcceptState()
  resetContactLabelsState()
  contactsLoadRequestId += 1
  friendVerificationRequestId += 1
  clearTimeout(keywordTimer)
  clearTimeout(friendVerificationKeywordTimer)
})
</script>

<style scoped>
.contacts-page { container: contacts / inline-size; }
.contacts-workspace {
  display: grid;
  grid-template-columns: clamp(300px, 29vw, 370px) minmax(0, 1fr);
  gap: 24px;
  flex: 1;
  min-height: 0;
  padding: 18px 24px;
  color: var(--app-text-primary);
}

.contacts-directory,
.contacts-detail-workspace {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
}

.contacts-directory {
  border-right: 1px solid var(--app-border);
  padding-right: 20px;
}

.contacts-directory-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-height: 46px;
  margin-bottom: 12px;
}

.contacts-directory-heading h1 {
  font-size: 22px;
  font-weight: 650;
  color: var(--session-list-name);
}

.contacts-directory-heading > span,
.contacts-filter-hint,
.contacts-directory-hint {
  color: var(--session-list-meta);
  font-size: 12px;
}

.contacts-directory-heading > span {
  font-variant-numeric: tabular-nums;
}

.contacts-filters {
  padding: 14px 0 12px;
  border-bottom: 1px solid var(--app-border);
}

.contacts-filter-hint { margin-top: 8px; }
.contacts-label-toggle-row { margin-top: 8px; }
.contacts-label-toggle-btn {
  width: 100%;
  border: 1px solid var(--app-border);
  border-radius: 6px;
  padding: 5px 10px;
  font-size: 12px;
  text-align: left;
  color: var(--app-text-secondary);
  background: var(--app-surface-bg);
  cursor: pointer;
}
.contacts-label-toggle-btn:hover,
.contacts-label-toggle-btn.is-active {
  border-color: var(--chat-accent);
  color: var(--chat-accent);
  background: var(--session-list-item-selected);
}
.contacts-directory-hint { padding: 12px 0 0; text-align: center; }
.contacts-list { flex: 1; min-height: 0; overflow-y: auto; }
.contacts-list,
.contacts-detail-scroll {
  scrollbar-width: thin;
  scrollbar-color: var(--scrollbar-thumb) var(--scrollbar-track);
}

.contact-group-heading {
  padding: 8px 10px 4px;
  color: var(--session-list-meta);
  font-size: 12px;
  font-weight: 600;
}

.contact-list-item {
  display: flex;
  align-items: center;
  gap: 12px;
  width: 100%;
  min-height: 84px;
  padding: 12px 10px;
  border: 0;
  border-radius: 10px;
  text-align: left;
  cursor: pointer;
  content-visibility: auto;
  contain-intrinsic-size: auto 84px;
}

.contact-list-item:hover { background: var(--session-list-item-hover); }
.contact-list-item.is-selected {
  background: var(--session-list-item-selected);
  box-shadow: inset 3px 0 var(--chat-accent);
}

.contact-type-badge {
  flex-shrink: 0;
  padding: 3px 8px;
  border-radius: 6px;
  font-size: 12px;
  white-space: nowrap;
}

.contact-type-badge.bg-blue-100 {
  background: var(--session-list-item-selected);
  color: var(--chat-accent);
}

.contacts-view-switcher {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
  min-height: 58px;
  margin-bottom: 16px;
  border-bottom: 1px solid var(--app-border);
}

.contacts-view-switcher > button {
  align-self: stretch;
  padding: 12px 16px;
  border-bottom: 3px solid transparent;
  font-size: 15px;
  font-weight: 550;
  color: var(--app-text-secondary);
  white-space: nowrap;
  cursor: pointer;
}

.contacts-view-switcher > button:hover { background: var(--chat-subtle-bg); }
.contacts-view-switcher > button[aria-pressed='true'] {
  border-bottom-color: var(--chat-accent);
  color: var(--chat-accent);
  font-weight: 650;
}

.contacts-verification-count {
  margin-left: -16px;
  margin-right: 8px;
  pointer-events: none;
  color: var(--session-list-meta);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}

.contacts-view-switcher > button:nth-of-type(2) { padding-right: 24px; }
.contacts-detail-scroll { flex: 1; min-height: 0; overflow-y: auto; padding-right: 4px; }
.contacts-export-panel.contacts-detail-scroll { background: transparent; box-shadow: none; }

.contact-profile {
  overflow: hidden;
  border: 1px solid var(--app-border);
  border-radius: 14px;
  background: var(--app-surface-bg);
}

.contact-profile-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 12px;
  min-height: 360px;
  padding: 32px;
  text-align: center;
  color: var(--app-text-secondary);
}

.contact-profile-empty > svg { width: 44px; height: 44px; color: var(--chat-accent); }
.contact-profile-empty h2 { font-size: 18px; font-weight: 600; color: var(--app-text-primary); }
.contact-profile-empty p { font-size: 14px; }

.contact-profile-header {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 20px;
  margin: 0 26px;
  padding: 30px 0;
  border-bottom: 1px solid var(--app-border);
}

.contact-profile-avatar {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 88px;
  height: 88px;
  flex-shrink: 0;
  border-radius: 14px;
  overflow: hidden;
  background: var(--chat-subtle-bg);
  color: var(--chat-accent);
  font-size: 30px;
}

.contact-profile-avatar img { width: 100%; height: 100%; object-fit: cover; }
.contact-profile-identity { flex: 1; min-width: min(160px, 100%); overflow-wrap: anywhere; }
.contact-profile-name { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; }
.contact-profile-name h2 { font-size: 24px; font-weight: 650; line-height: 1.4; color: var(--session-list-name); }
.contact-profile-identity p { margin-top: 8px; font-size: 14px; color: var(--app-text-secondary); }

.contact-profile-chat,
.contact-profile-retry {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  min-height: 42px;
  padding: 10px 16px;
  border-radius: 8px;
  font-size: 14px;
  font-weight: 550;
  white-space: nowrap;
  cursor: pointer;
}

.contact-profile-chat { background: var(--chat-accent); color: var(--chat-input-bg); }
.contact-profile-chat:hover { background: var(--chat-accent-hover); }
.contact-profile-chat svg { width: 19px; height: 19px; }
.contact-profile-retry { margin-top: 14px; border: 1px solid var(--app-border); color: var(--chat-accent); }
.contact-profile-retry:hover { background: var(--chat-subtle-bg); }
.contact-profile-status { padding: 24px 26px; font-size: 14px; color: var(--app-text-secondary); }
.contact-profile-details { padding: 22px 26px 18px; }
.contact-profile-details h3 { margin-bottom: 12px; font-size: 16px; font-weight: 650; }

.contact-profile-field {
  display: grid;
  grid-template-columns: 108px minmax(0, 1fr);
  gap: 16px;
  padding: 15px 0;
  border-bottom: 1px solid var(--app-border-subtle);
  font-size: 14px;
  line-height: 1.6;
}

.contact-profile-field:last-child { border-bottom: 0; }
.contact-profile-field dt,
.contact-profile-field .is-empty { color: var(--app-text-secondary); }
.contact-profile-field dd { margin: 0; overflow-wrap: anywhere; white-space: pre-wrap; user-select: text; }

.contacts-workspace button:focus-visible,
.contact-type-filter-card:has(input:focus-visible) {
  outline: 2px solid var(--chat-focus-ring);
  outline-offset: -2px;
}

.contacts-export-title-panel .app-export-panel__header {
  margin-bottom: 0;
}

.contacts-export-controls .app-export-format-grid {
  grid-template-columns: repeat(auto-fit, minmax(108px, 1fr));
}

.contacts-export-controls {
  display: grid;
  gap: 16px;
}

.contact-type-filter-card {
  min-width: 0;
  height: 38px;
  border-radius: 6px;
  border: 1px solid var(--app-border);
  background: var(--app-surface-bg);
  color: var(--app-text-secondary);
  padding: 0 10px;
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  cursor: pointer;
  user-select: none;
}

.contact-type-filter-card:hover {
  border-color: var(--chat-accent);
  background: var(--session-list-item-hover);
  color: var(--app-text-primary);
}

.contact-type-filter-card.is-active {
  border-color: var(--chat-accent);
  background: var(--session-list-item-selected);
  color: var(--chat-accent);
}

.contact-type-filter-card.is-active:hover {
  background: var(--session-list-item-selected-hover);
}

@container contacts (max-width: 982px) {
  .contacts-workspace { gap: 16px; padding: 12px 16px; grid-template-columns: 300px minmax(0, 1fr); }
  .contacts-directory { padding-right: 14px; }
  .contact-profile-header { gap: 16px; margin: 0 20px; padding: 24px 0; }
  .contact-profile-details { padding: 18px 20px; }
  .contact-profile-chat { margin-left: auto; }
  .contacts-view-switcher { gap: 0; }
  .contacts-view-switcher > button { padding-left: 12px; padding-right: 12px; }
}

@container contacts (max-width: 732px) {
  .contacts-workspace { grid-template-columns: minmax(0, 1fr); grid-template-rows: minmax(260px, 42%) minmax(0, 1fr); gap: 12px; }
  .contacts-directory { border-right: 0; border-bottom: 1px solid var(--app-border); padding: 0; }
  .contacts-directory-heading { min-height: 30px; margin-bottom: 8px; }
  .contacts-filters { padding: 8px 0; }
  .contacts-filters > div { grid-template-columns: repeat(4, minmax(0, 1fr)); }
  .contact-type-filter-card { padding: 0 6px; gap: 4px; }
  .contact-type-filter-card > svg { display: none; }
  .contacts-filter-hint, .contacts-directory-hint { display: none; }
  .contacts-view-switcher { min-height: 44px; margin-bottom: 12px; }
  .contact-profile-empty { min-height: 240px; }
}

@container contacts (max-width: 412px) {
  .contacts-workspace { padding: 8px; }
  .contacts-filters > div { gap: 4px; }
  .contact-type-filter-card { gap: 2px; }
  .contact-type-filter-card > span { font-size: 11px; }
  .contact-profile-field { grid-template-columns: 72px minmax(0, 1fr); gap: 12px; }
  .contact-profile-avatar { width: 64px; height: 64px; }
  .contact-profile-name h2 { font-size: 20px; }
  .contacts-view-switcher > button { padding-left: 8px; padding-right: 8px; font-size: 14px; }
}
</style>
