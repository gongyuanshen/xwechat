<template>
  <div class="px-3.5 py-3 space-y-3" data-testid="mcp-client-scopes-panel">
    <div class="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
      <div class="min-w-0 flex-1">
        <div class="flex flex-wrap items-center gap-1.5">
          <span class="text-[13px] font-medium text-[var(--txt-1)]">客户端授权</span>
          <span class="rounded-full bg-[color-mix(in_srgb,var(--accent)_12%,transparent)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--accent)]">仅只读</span>
        </div>
        <div class="mt-0.5 text-[11px] leading-relaxed text-[var(--txt-3)]">
          为每个 MCP 客户端分别命名、发放独立凭据，并按账号、会话和只读工具限制访问范围。变更权限或撤销后，旧连接与旧分页游标立即失效。
        </div>
      </div>
      <div class="flex shrink-0 items-center gap-1.5">
        <button
          type="button"
          data-testid="mcp-clients-refresh-btn"
          class="rounded-full border key-glass key-glass-btn px-2 py-1 text-[12px] text-[var(--txt-1)] transition disabled:cursor-not-allowed disabled:opacity-50"
          :disabled="loading || actionBusy"
          @click="refresh"
        >
          {{ loading ? '读取中...' : '刷新' }}
        </button>
        <button
          type="button"
          data-testid="mcp-new-client-btn"
          class="rounded-full key-send px-2.5 py-1 text-[12px] font-medium text-white transition hover:brightness-95 disabled:cursor-not-allowed disabled:opacity-50"
          :disabled="loading || actionBusy || privacyMode || appLocked"
          @click="openCreateForm"
        >
          新建客户端
        </button>
      </div>
    </div>

    <div
      v-if="privacyMode"
      data-testid="mcp-privacy-mode-banner"
      class="rounded-[16px] border border-amber-200 bg-amber-50/80 px-3 py-2 text-[11px] leading-relaxed text-amber-900"
      role="status"
    >
      隐私模式已开启：界面内存中的临时明文凭据已清除，明文配置复制与凭据轮换暂不可用。
    </div>

    <div v-if="loadError" data-testid="mcp-clients-load-error" class="rounded-[16px] border border-red-200 bg-red-50/70 px-3 py-2.5">
      <ErrorNotice :message="loadError" compact manual class="text-[11px] text-red-700" />
      <button
        type="button"
        data-testid="mcp-clients-retry-btn"
        class="mt-2 rounded-full border border-red-300 bg-[var(--bento-bg)] px-2.5 py-1 text-[11px] font-medium text-red-700 hover:bg-red-50"
        @click="refresh"
      >
        重试读取客户端授权
      </button>
    </div>

    <!-- 旧共享凭据状态 -->
    <div
      v-if="!loadError && loaded"
      data-testid="mcp-legacy-status-banner"
      class="rounded-[16px] border px-3 py-2.5 text-[11px] leading-relaxed"
      :class="legacyTokenActive ? 'border-amber-200 bg-amber-50/80 text-amber-900' : 'frosted-track text-[var(--txt-2)]'"
    >
      <div class="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <div class="min-w-0 flex-1">
          <div class="flex flex-wrap items-center gap-1.5">
            <span class="font-medium text-[var(--txt-1)]">旧共享凭据状态</span>
            <span
              data-testid="mcp-legacy-status-badge"
              class="rounded-full px-1.5 py-0.5 text-[10px] font-medium"
              :class="legacyStatusBadgeClass"
            >
              {{ legacyStatusLabel }}
            </span>
          </div>
          <div class="mt-0.5">{{ legacyStatusDescription }}</div>
        </div>
        <div v-if="legacySharedTokenStatus === 'active_legacy'" class="flex shrink-0 flex-wrap gap-1.5">
          <button
            v-if="legacyTokenActive"
            type="button"
            data-testid="mcp-legacy-migrate-btn"
            class="rounded-full border border-amber-300 bg-[var(--bento-bg)] px-2 py-1 text-[11px] font-medium text-amber-900 transition hover:bg-amber-50 disabled:cursor-not-allowed disabled:opacity-50"
            :disabled="actionBusy || privacyMode || appLocked"
            @click="openMigrateForm"
          >
            迁移为客户端凭据
          </button>
          <button
            type="button"
            data-testid="mcp-legacy-disable-btn"
            class="rounded-full border border-red-200 bg-[var(--bento-bg)] px-2 py-1 text-[11px] font-medium text-red-700 transition hover:bg-red-50 disabled:cursor-not-allowed disabled:opacity-50"
            :disabled="actionBusy"
            @click="onDisableLegacyToken"
          >
            {{ legacyTokenActive ? '停用旧共享凭据' : '彻底清除旧共享凭据' }}
          </button>
        </div>
      </div>
    </div>

    <div v-if="actionMessage" data-testid="mcp-clients-action-message" class="rounded-[12px] bg-[color-mix(in_srgb,var(--accent)_12%,transparent)] px-2.5 py-1.5 text-[11px] text-[var(--accent)]" role="status">
      {{ actionMessage }}
    </div>
    <ErrorNotice v-if="actionError" :message="actionError" compact manual class="text-[11px] text-red-600" data-testid="mcp-clients-action-error" />

    <!-- 新签发的一次性 Token 提示 -->
    <div
      v-if="createdTokenInfo"
      data-testid="mcp-created-token-banner"
      class="rounded-[16px] border bento-card border-[color-mix(in_srgb,var(--accent)_32%,transparent)] px-3 py-2.5 space-y-2"
    >
      <div class="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
        <div class="min-w-0 flex-1">
          <div class="text-[12px] font-semibold text-[var(--accent)]">
            已为「{{ createdTokenInfo.name }}」签发一次性 Bearer Token
          </div>
          <div class="mt-0.5 text-[11px] text-[var(--txt-2)]">
            完整凭据仅显示这一次，关闭后服务端只保留哈希值，无法再次查看。
          </div>
        </div>
        <div class="flex shrink-0 flex-wrap gap-1.5">
          <button
            type="button"
            data-testid="mcp-copy-created-token"
            class="rounded-full border key-glass key-glass-accent key-glass-btn px-2 py-1 text-[11px] font-medium text-[var(--accent)]"
            @click="copyText('created-token', createdTokenInfo.token)"
          >
            {{ copiedKey === 'created-token' ? '已复制 Token' : '复制 Token' }}
          </button>
          <button
            type="button"
            data-testid="mcp-copy-created-prompt"
            class="rounded-full border key-glass key-glass-accent key-glass-btn px-2 py-1 text-[11px] font-medium text-[var(--accent)]"
            @click="copyText('created-prompt', buildClientPrompt(createdTokenInfo.token))"
          >
            {{ copiedKey === 'created-prompt' ? '已复制提示词' : '复制接入提示词' }}
          </button>
          <button
            type="button"
            data-testid="mcp-dismiss-created-token"
            class="rounded-full border key-glass key-glass-btn px-2 py-1 text-[11px] text-[var(--txt-2)]"
            @click="createdTokenInfo = null"
          >
            我已保存
          </button>
        </div>
      </div>
      <pre
        data-testid="mcp-created-token-value"
        class="max-h-[72px] overflow-auto rounded-[12px] frosted-track border px-2.5 py-2 text-[11px] text-[var(--txt-1)] whitespace-pre-wrap break-all"
      >{{ createdTokenInfo.token }}</pre>
    </div>

    <!-- 新建 / 编辑 / 迁移客户端表单 -->
    <div
      v-if="formOpen"
      data-testid="mcp-client-form"
      class="rounded-[16px] border bento-card p-3 space-y-3"
    >
      <div class="flex items-center justify-between gap-2">
        <div class="text-[12px] font-semibold text-[var(--txt-1)]">
          {{ formModeTitle }}
        </div>
        <button
          type="button"
          data-testid="mcp-client-cancel-btn"
          class="rounded-full border key-glass key-glass-btn px-2 py-0.5 text-[11px] text-[var(--txt-2)]"
          :disabled="actionBusy"
          @click="closeForm"
        >
          取消
        </button>
      </div>

      <div class="space-y-1">
        <label class="block text-[11px] font-medium text-[var(--txt-2)]" for="mcp-client-name-field">客户端名称</label>
        <input
          id="mcp-client-name-field"
          v-model="formName"
          data-testid="mcp-client-name-input"
          type="text"
          maxlength="100"
          placeholder="例如：Claude Desktop（项目 A 只读）"
          class="w-full rounded-full frosted-track border px-2.5 py-1.5 text-[12px] text-[var(--txt-1)] outline-none focus:border-[var(--accent)]"
        >
      </div>

      <!-- 账号与会话范围 -->
      <div class="space-y-2" data-testid="mcp-account-selector">
        <div class="flex items-center justify-between gap-2">
          <span class="text-[11px] font-medium text-[var(--txt-2)]">授权账号与会话范围</span>
          <span class="text-[10px] text-[var(--txt-3)]">默认仅允许选定会话（不勾选则无读取权限）</span>
        </div>

        <div v-if="accountOptions.length" class="flex flex-wrap gap-2">
          <label
            v-for="acc in accountOptions"
            :key="acc"
            class="inline-flex items-center gap-1.5 rounded-[12px] border px-2 py-1 text-[11px] cursor-pointer"
            :class="formAllowedAccounts.includes(acc) ? 'key-glass key-glass-accent text-[var(--accent)]' : 'border-[var(--bento-border)] bg-[var(--bento-bg)] text-[var(--txt-2)]'"
          >
            <input
              type="checkbox"
              :data-testid="`mcp-account-checkbox-${acc}`"
              :checked="formAllowedAccounts.includes(acc)"
              @change="toggleAccountSelection(acc, $event.target.checked)"
            >
            <span class="break-all">{{ acc }}</span>
          </label>
        </div>

        <div class="flex items-center gap-1.5">
          <input
            v-model="manualAccountInput"
            data-testid="mcp-manual-account-input"
            type="text"
            placeholder="手动输入账号 ID（如 wxid_xxx）"
            class="min-w-0 flex-1 rounded-full frosted-track border px-2 py-1 text-[11px] text-[var(--txt-1)] outline-none focus:border-[var(--accent)]"
            @keydown.enter="onManualAccountEnter"
          >
          <button
            type="button"
            data-testid="mcp-add-manual-account-btn"
            class="shrink-0 rounded-full border key-glass key-glass-btn px-2 py-1 text-[11px] text-[var(--txt-1)]"
            @click="addManualAccount"
          >
            添加账号
          </button>
        </div>

        <!-- 每个已选账号的会话范围配置 -->
        <div
          v-for="acc in formAllowedAccounts"
          :key="`scope-${acc}`"
          :data-testid="`mcp-account-scope-${acc}`"
          class="rounded-[16px] border bento-card p-2.5 space-y-2"
        >
          <div class="flex flex-wrap items-center justify-between gap-2">
            <span class="text-[11px] font-semibold text-[var(--txt-1)] break-all">{{ acc }}</span>
            <div class="flex items-center gap-2 text-[11px]">
              <label class="inline-flex items-center gap-1 cursor-pointer">
                <input
                  type="radio"
                  :name="`mcp-conv-mode-${acc}`"
                  :data-testid="`mcp-scope-mode-selected-${acc}`"
                  :checked="!formAllConversationsAccounts.includes(acc)"
                  @change="setAccountConversationMode(acc, 'selected')"
                >
                <span>仅指定会话</span>
              </label>
              <label class="inline-flex items-center gap-1 cursor-pointer">
                <input
                  type="radio"
                  :name="`mcp-conv-mode-${acc}`"
                  :data-testid="`mcp-scope-mode-all-${acc}`"
                  :checked="formAllConversationsAccounts.includes(acc)"
                  @change="setAccountConversationMode(acc, 'all')"
                >
                <span>该账号全部会话</span>
              </label>
            </div>
          </div>

          <div v-if="formAllConversationsAccounts.includes(acc)" class="text-[11px] text-[var(--txt-3)]">
            该客户端可读取账号 {{ acc }} 下的全部会话、搜索与统计信息（严格只读）。
          </div>

          <div v-else class="space-y-2">
            <div class="flex flex-wrap items-center gap-1.5">
              <input
                v-model="sessionFilterByAccount[acc]"
                :data-testid="`mcp-session-filter-${acc}`"
                type="text"
                placeholder="筛选会话名称或用户名..."
                class="min-w-0 flex-1 rounded-full frosted-track border px-2 py-1 text-[11px] outline-none focus:border-[var(--accent)]"
              >
              <button
                type="button"
                class="rounded-full border key-glass key-glass-btn px-2 py-1 text-[11px] text-[var(--txt-2)]"
                :disabled="sessionLoadingByAccount[acc]"
                @click="loadAccountSessions(acc, true)"
              >
                {{ sessionLoadingByAccount[acc] ? '加载中...' : '刷新会话' }}
              </button>
            </div>

            <div v-if="sessionErrorByAccount[acc]" :data-testid="`mcp-session-error-${acc}`" class="text-[11px] text-red-600">
              {{ sessionErrorByAccount[acc] }}
            </div>

            <div
              v-if="filteredSessionsForAccount(acc).length"
              class="max-h-[140px] overflow-auto rounded-[12px] border frosted-track divide-y divide-[color-mix(in_srgb,var(--txt-1)_8%,transparent)]"
            >
              <label
                v-for="item in filteredSessionsForAccount(acc)"
                :key="item.username"
                class="flex items-center gap-2 px-2 py-1.5 text-[11px] hover:bg-[color-mix(in_srgb,var(--accent)_7%,transparent)] cursor-pointer"
              >
                <input
                  type="checkbox"
                  :data-testid="`mcp-conv-checkbox-${acc}-${item.username}`"
                  :checked="isConversationSelected(acc, item.username)"
                  @change="toggleConversationSelection(acc, item.username, $event.target.checked)"
                >
                <span class="min-w-0 flex-1 truncate font-medium text-[var(--txt-1)]">{{ item.name || item.username }}</span>
                <span class="shrink-0 text-[10px] text-[var(--txt-3)]">{{ item.username }}</span>
              </label>
            </div>
            <div v-else-if="!sessionLoadingByAccount[acc] && !sessionErrorByAccount[acc]" class="text-[11px] text-[var(--txt-3)]">
              暂无可选会话列表，可直接手动添加会话 ID。
            </div>

            <div class="flex items-center gap-1.5">
              <input
                v-model="manualConvInputByAccount[acc]"
                :data-testid="`mcp-manual-conv-input-${acc}`"
                type="text"
                placeholder="手动输入会话 ID（如 wxid_peer 或 123@chatroom）"
                class="min-w-0 flex-1 rounded-full frosted-track border px-2 py-1 text-[11px] outline-none focus:border-[var(--accent)]"
                @keydown.enter="onManualConversationEnter($event, acc)"
              >
              <button
                type="button"
                :data-testid="`mcp-add-manual-conv-btn-${acc}`"
                class="shrink-0 rounded-full border key-glass key-glass-btn px-2 py-1 text-[11px] text-[var(--txt-2)]"
                @click="addManualConversation(acc)"
              >
                添加会话
              </button>
            </div>

            <div v-if="(formAllowedConversations[acc] || []).length" class="flex flex-wrap gap-1.5">
              <span
                v-for="conv in formAllowedConversations[acc]"
                :key="conv"
                class="inline-flex items-center gap-1 rounded-full bg-[color-mix(in_srgb,var(--accent)_12%,transparent)] px-2 py-0.5 text-[10px] text-[var(--accent)]"
              >
                <span>{{ conv }}</span>
                <button
                  type="button"
                  class="font-bold hover:text-red-700"
                  @click="toggleConversationSelection(acc, conv, false)"
                >
                  ×
                </button>
              </span>
            </div>
          </div>
        </div>
      </div>

      <!-- 只读工具权限 -->
      <div class="space-y-2" data-testid="mcp-tool-selector">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <span class="text-[11px] font-medium text-[var(--txt-2)]">
            允许的只读工具（已选 {{ formAllowedTools.length }} / {{ availableTools.length }}）
          </span>
          <div class="flex items-center gap-1.5">
            <button
              type="button"
              data-testid="mcp-tools-select-all"
              class="rounded-full border key-glass key-glass-btn px-2 py-0.5 text-[10px] text-[var(--txt-2)]"
              @click="selectAllTools"
            >
              全选只读工具
            </button>
            <button
              type="button"
              data-testid="mcp-tools-clear-all"
              class="rounded-full border key-glass key-glass-btn px-2 py-0.5 text-[10px] text-[var(--txt-2)]"
              @click="clearAllTools"
            >
              清空
            </button>
          </div>
        </div>

        <div class="max-h-[210px] overflow-auto rounded-[12px] border bento-card divide-y divide-[color-mix(in_srgb,var(--txt-1)_8%,transparent)]">
          <div v-for="group in toolGroups" :key="group.packageName" class="p-2 space-y-1.5">
            <label class="flex items-center gap-1.5 text-[11px] font-semibold text-[var(--txt-1)] cursor-pointer">
              <input
                type="checkbox"
                :data-testid="`mcp-pkg-checkbox-${group.packageName}`"
                :checked="isPackageAllSelected(group)"
                @change="togglePackageTools(group, $event.target.checked)"
              >
              <span>{{ group.packageName }}</span>
              <span class="text-[10px] font-normal text-[var(--txt-3)]">({{ selectedCountInPackage(group) }}/{{ group.tools.length }})</span>
            </label>
            <div class="grid grid-cols-1 gap-1 pl-4 sm:grid-cols-2">
              <label
                v-for="tool in group.tools"
                :key="tool.name"
                class="flex items-start gap-1.5 text-[10px] text-[var(--txt-2)] cursor-pointer"
                :title="tool.description"
              >
                <input
                  type="checkbox"
                  class="mt-0.5"
                  :data-testid="`mcp-tool-checkbox-${tool.name}`"
                  :checked="formAllowedTools.includes(tool.name)"
                  @change="toggleToolSelection(tool.name, $event.target.checked)"
                >
                <span class="break-all">{{ tool.name }}</span>
              </label>
            </div>
          </div>
        </div>
      </div>

      <div v-if="formMode === 'edit'" class="text-[11px] text-[var(--txt-3)]">
        提示：保存权限变更后会递增客户端权限版本，旧连接及旧分页游标将立即失效。
      </div>

      <ErrorNotice v-if="formError" :message="formError" compact manual class="text-[11px] text-red-600" data-testid="mcp-form-error" />

      <div class="flex items-center justify-end gap-2">
        <button
          type="button"
          class="rounded-full border key-glass key-glass-btn px-3 py-1 text-[12px] text-[var(--txt-2)]"
          :disabled="actionBusy"
          @click="closeForm"
        >
          取消
        </button>
        <button
          type="button"
          data-testid="mcp-client-submit-btn"
          class="rounded-full key-send px-3 py-1 text-[12px] font-medium text-white transition hover:brightness-95 disabled:cursor-not-allowed disabled:opacity-50"
          :disabled="actionBusy"
          @click="submitForm"
        >
          {{ submitButtonLabel }}
        </button>
      </div>
    </div>

    <!-- 客户端列表 -->
    <div v-if="!loadError && loaded" data-testid="mcp-client-list" class="space-y-2">
      <div
        v-if="!clients.length"
        data-testid="mcp-client-empty"
        class="rounded-[16px] border border-dashed border-[var(--bento-border)] bg-[var(--bento-bg)] px-3 py-4 text-center text-[11px] text-[var(--txt-3)]"
      >
        暂未创建独立 MCP 客户端。点击「新建客户端」或「迁移为客户端凭据」以启用按客户端隔离的只读授权。
      </div>

      <article
        v-for="client in clients"
        :key="client.client_id"
        :data-testid="`mcp-client-item-${client.client_id}`"
        class="rounded-[16px] border bento-card p-3 space-y-2"
        :class="client.status === 'revoked' ? 'opacity-70 bg-[var(--track-bg)]' : ''"
      >
        <div class="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
          <div class="min-w-0 flex-1 space-y-1">
            <div class="flex flex-wrap items-center gap-1.5">
              <span class="text-[12px] font-semibold text-[var(--txt-1)]">{{ client.name }}</span>
              <span
                class="rounded-full px-1.5 py-0.5 text-[10px] font-medium"
                :class="client.status === 'active' ? 'bg-[color-mix(in_srgb,var(--accent)_12%,transparent)] text-[var(--accent)]' : 'bg-red-50 text-red-700'"
              >
                {{ client.status === 'active' ? '生效中' : '已撤销' }}
              </span>
              <span class="rounded-full bg-[var(--track-bg)] px-1.5 py-0.5 text-[10px] text-[var(--txt-3)]">
                v{{ client.scope_revision }}
              </span>
              <span v-if="client.migrated_from_legacy" class="rounded-full bg-blue-50 px-1.5 py-0.5 text-[10px] text-blue-700">
                由旧凭据迁移
              </span>
            </div>
            <div class="text-[10px] text-[var(--txt-3)] font-mono">
              凭据前缀：{{ client.token_prefix }} · ID：{{ client.client_id }}
            </div>
          </div>
          <div v-if="client.status === 'active'" class="flex shrink-0 flex-wrap items-center gap-1.5">
            <button
              type="button"
              :data-testid="`mcp-client-snippet-toggle-${client.client_id}`"
              class="rounded-full border key-glass key-glass-accent key-glass-btn px-2 py-1 text-[11px] font-medium text-[var(--accent)] disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="actionBusy"
              @click="toggleSnippetPanel(client)"
            >
              {{ activeSnippetClientId === client.client_id ? '收起配置片段' : '复制配置片段' }}
            </button>
            <button
              type="button"
              :data-testid="`mcp-client-rotate-${client.client_id}`"
              class="rounded-full border border-amber-200 bg-[var(--bento-bg)] px-2 py-1 text-[11px] text-amber-800 hover:bg-amber-50 disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="actionBusy || privacyMode || appLocked"
              @click="requestRotateClient(client)"
            >
              轮换凭据
            </button>
            <button
              type="button"
              :data-testid="`mcp-client-edit-${client.client_id}`"
              class="rounded-full border key-glass key-glass-btn px-2 py-1 text-[11px] text-[var(--txt-1)] disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="actionBusy"
              @click="openEditForm(client)"
            >
              编辑权限
            </button>
            <button
              type="button"
              :data-testid="`mcp-client-revoke-${client.client_id}`"
              class="rounded-full border border-red-200 bg-[var(--bento-bg)] px-2 py-1 text-[11px] text-red-700 hover:bg-red-50 disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="actionBusy"
              @click="onRevokeClient(client)"
            >
              撤销
            </button>
          </div>
          <div v-else class="text-[10px] text-red-700">
            撤销时间：{{ client.revoked_at || client.updated_at }}
          </div>
        </div>

        <!-- 单客户端凭据轮换二次确认 -->
        <div
          v-if="client.status === 'active' && pendingRotateClientId === client.client_id"
          :data-testid="`mcp-rotate-confirm-${client.client_id}`"
          class="rounded-[16px] border border-amber-200 bg-amber-50/80 px-2.5 py-2 text-[11px] text-amber-950 space-y-2"
        >
          <div class="font-medium">
            确认轮换「{{ client.name }}」的只读凭据？
          </div>
          <div class="leading-relaxed text-amber-900">
            轮换后将立即生成新凭据并完整保留当前只读权限范围；该客户端的旧凭据和旧分页游标将立即失效，其他已授权 MCP 客户端不受影响。
          </div>
          <div class="flex items-center justify-end gap-1.5">
            <button
              type="button"
              :data-testid="`mcp-rotate-cancel-${client.client_id}`"
              class="rounded-full border border-amber-300 bg-[var(--bento-bg)] px-2 py-1 text-[11px] text-[var(--txt-2)]"
              :disabled="actionBusy"
              @click="cancelRotateClient"
            >
              取消
            </button>
            <button
              type="button"
              :data-testid="`mcp-rotate-confirm-btn-${client.client_id}`"
              class="rounded-full bg-amber-600 px-2.5 py-1 text-[11px] font-medium text-white hover:bg-amber-700 disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="actionBusy || privacyMode || appLocked"
              @click="confirmRotateClient(client)"
            >
              {{ rotatingClientId === client.client_id ? '轮换中...' : '确认轮换凭据' }}
            </button>
          </div>
        </div>

        <!-- 单客户端只读配置片段（默认脱敏预览，显式点击复制完整配置） -->
        <div
          v-if="client.status === 'active' && activeSnippetClientId === client.client_id"
          :data-testid="`mcp-snippet-panel-${client.client_id}`"
          class="rounded-[16px] border frosted-track p-2.5 space-y-2"
        >
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="flex flex-wrap items-center gap-1.5">
              <span class="text-[11px] font-semibold text-[var(--accent)]">只读配置片段</span>
              <span class="rounded-full bg-[color-mix(in_srgb,var(--accent)_12%,transparent)] px-1.5 py-0.5 text-[10px] font-mono text-[var(--accent)]">
                {{ snippetEndpointForClient(client) }}
              </span>
              <span class="rounded-full bg-[var(--track-bg)] px-1.5 py-0.5 text-[10px] text-[var(--txt-2)]">
                默认脱敏预览
              </span>
            </div>
            <button
              type="button"
              :data-testid="`mcp-snippet-close-${client.client_id}`"
              class="rounded-full border key-glass key-glass-btn px-2 py-0.5 text-[10px] text-[var(--txt-2)]"
              @click="activeSnippetClientId = ''"
            >
              收起
            </button>
          </div>

          <div class="flex flex-wrap items-center gap-1.5" role="tablist" aria-label="MCP 客户端配置格式">
            <button
              v-for="target in MCP_SNIPPET_TARGETS"
              :key="target.id"
              type="button"
              role="tab"
              :aria-selected="selectedSnippetTarget === target.id"
              :data-testid="`mcp-snippet-tab-${target.id}`"
              class="rounded-full border px-2 py-1 text-[11px] transition"
              :class="selectedSnippetTarget === target.id
                ? 'key-glass key-glass-accent font-medium text-[var(--accent)]'
                : 'border-[var(--bento-border)] bg-[var(--bento-bg)] text-[var(--txt-2)] hover:bg-[color-mix(in_srgb,var(--accent)_7%,transparent)]'"
              @click="selectedSnippetTarget = target.id"
            >
              {{ target.label }}
            </button>
            <span class="ml-auto text-[10px] text-[var(--txt-3)] font-mono">
              {{ currentSnippetTargetMeta.configFile }}
            </span>
          </div>

          <div
            v-if="snippetLoadingClientId === client.client_id"
            :data-testid="`mcp-snippet-loading-${client.client_id}`"
            class="py-2 text-[11px] text-[var(--txt-3)]"
          >
            正在生成脱敏配置预览...
          </div>
          <ErrorNotice
            v-else-if="snippetErrorByClientId[client.client_id]"
            :data-testid="`mcp-snippet-error-${client.client_id}`"
            :message="snippetErrorByClientId[client.client_id]"
            compact
            manual
            class="text-[11px] text-red-600"
          />
          <pre
            v-else
            :data-testid="`mcp-snippet-preview-${client.client_id}`"
            class="max-h-[180px] overflow-auto rounded-[12px] border bento-card px-2.5 py-2 text-[11px] leading-relaxed text-[var(--txt-1)] font-mono whitespace-pre"
          >{{ maskedSnippetTextForClient(client) }}</pre>

          <div
            v-if="privacyMode"
            data-testid="mcp-snippet-privacy-notice"
            class="text-[11px] text-amber-800"
          >
            隐私模式已开启，已清除并禁止复制包含明文凭据的配置片段。
          </div>
          <div
            v-else-if="appLocked"
            data-testid="mcp-snippet-lock-notice"
            class="text-[11px] text-red-700"
          >
            应用已锁定，已清除临时明文凭据，请先解锁后再操作。
          </div>
          <div
            v-else-if="!hasEphemeralSecret(client.client_id)"
            :data-testid="`mcp-snippet-rotate-needed-${client.client_id}`"
            class="text-[11px] leading-relaxed text-[var(--txt-3)]"
          >
            服务端仅保存凭据哈希，历史明文凭据无法恢复；当前预览仅用于确认格式与本机地址。如需一键复制包含完整凭据的配置，请先轮换该客户端凭据。
          </div>
          <div
            v-else
            class="text-[11px] leading-relaxed text-[var(--txt-2)]"
          >
            预览已脱敏，点击「复制配置片段」时才会将包含该客户端专属凭据的完整 JSON 写入剪贴板（关闭弹窗、锁屏、切换账号或开启隐私模式时将自动清除内存中的明文凭据）。
          </div>

          <div class="flex flex-wrap items-center justify-end gap-1.5">
            <button
              v-if="!hasEphemeralSecret(client.client_id) && !privacyMode && !appLocked"
              type="button"
              :data-testid="`mcp-snippet-trigger-rotate-${client.client_id}`"
              class="rounded-full border border-amber-300 bg-[var(--bento-bg)] px-2.5 py-1 text-[11px] font-medium text-amber-900 hover:bg-amber-50 disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="actionBusy"
              @click="requestRotateClient(client)"
            >
              轮换凭据以获取可复制配置
            </button>
            <button
              v-if="hasEphemeralSecret(client.client_id)"
              type="button"
              :data-testid="`mcp-snippet-clear-secret-${client.client_id}`"
              class="rounded-full border key-glass key-glass-btn px-2 py-1 text-[11px] text-[var(--txt-2)]"
              @click="clearClientEphemeralSecret(client.client_id)"
            >
              清除临时凭据
            </button>
            <button
              type="button"
              :data-testid="`mcp-snippet-copy-${client.client_id}`"
              class="rounded-full key-send px-2.5 py-1 text-[11px] font-medium text-white transition hover:brightness-95 disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="!canCopyFullSnippet(client)"
              @click="copyClientConfigSnippet(client)"
            >
              {{ copiedKey === `snippet-${client.client_id}-${selectedSnippetTarget}` ? '已复制配置片段' : '复制配置片段' }}
            </button>
          </div>
        </div>

        <div data-testid="mcp-client-scope-summary" class="rounded-[12px] frosted-track border px-2.5 py-2 text-[11px] text-[var(--txt-2)] space-y-1">
          <div class="font-medium text-[var(--txt-1)]">
            生效范围：{{ client.effective_scope?.summary || formatFallbackSummary(client) }}
          </div>
          <div v-if="client.allowed_accounts?.length" class="flex flex-wrap gap-1.5">
            <span
              v-for="acc in client.allowed_accounts"
              :key="`${client.client_id}-${acc}`"
              class="rounded-full border bento-card px-1.5 py-0.5 text-[10px] text-[var(--txt-2)]"
            >
              {{ acc }}：{{ formatAccountScopeDetail(client, acc) }}
            </span>
          </div>
          <div v-else class="text-[10px] text-[var(--txt-3)]">未授权任何账号</div>
        </div>
      </article>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useChatAccountsStore } from '~/stores/chatAccounts'
import { useApi } from '~/composables/useApi'
import { useApiBase } from '~/composables/useApiBase'
import {
  MCP_SNIPPET_TARGETS,
  buildMcpConfigSnippetJson,
  isAppLockedError,
  resolveLoopbackMcpEndpoint,
} from '~/utils/mcpConfigSnippets'
import { isImeComposing } from '~/utils/ime'

const props = defineProps({
  mcpEndpoint: {
    type: String,
    default: '',
  },
  localMcpEndpoint: {
    type: String,
    default: '',
  },
  open: {
    type: Boolean,
    default: true,
  },
  privacyMode: {
    type: Boolean,
    default: false,
  },
  fetchAdmin: {
    type: Function,
    default: null,
  },
  listSessions: {
    type: Function,
    default: null,
  },
})

const emit = defineEmits(['updated'])

const chatAccountsStore = useChatAccountsStore()

const loading = ref(false)
const loaded = ref(false)
const loadError = ref('')
const actionBusy = ref(false)
const actionError = ref('')
const actionMessage = ref('')

const clients = ref([])
const availableTools = ref([])
const availableAccounts = ref([])
const legacySharedTokenStatus = ref('active_legacy')
const legacyTokenActive = ref(true)

const createdTokenInfo = ref(null)
const copiedKey = ref('')
let copiedTimer = null
let loadSeq = 0
let snippetLoadSeq = 0
let sensitiveEpoch = 0
let removeAppLockListener = null

const appLocked = ref(false)
const activeSnippetClientId = ref('')
const selectedSnippetTarget = ref('claude_desktop')
const ephemeralSecretsByClientId = reactive({})
const snippetPreviewByClientId = reactive({})
const snippetLoadingClientId = ref('')
const snippetErrorByClientId = reactive({})
const pendingRotateClientId = ref('')
const rotatingClientId = ref('')

const formOpen = ref(false)
const formMode = ref('create') // 'create' | 'edit' | 'migrate'
const editingClientId = ref('')
const formName = ref('')
const formAllowedAccounts = ref([])
const formAllConversationsAccounts = ref([])
const formAllowedConversations = reactive({})
const formAllowedTools = ref([])
const formError = ref('')

const manualAccountInput = ref('')
const manualConvInputByAccount = reactive({})
const sessionFilterByAccount = reactive({})
const sessionsByAccount = reactive({})
const sessionLoadingByAccount = reactive({})
const sessionErrorByAccount = reactive({})
const sessionRequestSeqByAccount = {}

const requestAdmin = async (url, options = {}) => {
  if (typeof props.fetchAdmin === 'function') {
    return await props.fetchAdmin(url, options)
  }
  return await $fetch(url, {
    baseURL: useApiBase(),
    ...options,
  })
}

const fetchAccountSessions = async (params) => {
  if (typeof props.listSessions === 'function') {
    return await props.listSessions(params)
  }
  return await useApi().listChatSessions(params)
}

const extractErrorMessage = (err, fallback) => {
  const detail = err?.data?.detail || err?.response?._data?.detail || err?.message
  return String(detail || fallback)
}

const loopbackEndpoint = computed(() =>
  resolveLoopbackMcpEndpoint(props.localMcpEndpoint || props.mcpEndpoint),
)

const currentSnippetTargetMeta = computed(() =>
  MCP_SNIPPET_TARGETS.find(item => item.id === selectedSnippetTarget.value) || MCP_SNIPPET_TARGETS[0],
)

const clearClientEphemeralSecret = (clientId) => {
  const id = String(clientId || '').trim()
  if (!id) return
  delete ephemeralSecretsByClientId[id]
  if (createdTokenInfo.value?.clientId === id) {
    createdTokenInfo.value = null
  }
}

const clearCopiedState = () => {
  copiedKey.value = ''
  if (copiedTimer) {
    clearTimeout(copiedTimer)
    copiedTimer = null
  }
}

const clearSensitiveMcpMemory = () => {
  sensitiveEpoch += 1
  loadSeq += 1
  snippetLoadSeq += 1
  loading.value = false
  createdTokenInfo.value = null
  for (const key of Object.keys(ephemeralSecretsByClientId)) {
    delete ephemeralSecretsByClientId[key]
  }
  for (const key of Object.keys(snippetPreviewByClientId)) {
    delete snippetPreviewByClientId[key]
  }
  for (const key of Object.keys(snippetErrorByClientId)) {
    delete snippetErrorByClientId[key]
  }
  activeSnippetClientId.value = ''
  pendingRotateClientId.value = ''
  snippetLoadingClientId.value = ''
  clearCopiedState()
}

const handleAdminError = (err, fallback) => {
  if (isAppLockedError(err)) {
    appLocked.value = true
    clearSensitiveMcpMemory()
  }
  return extractErrorMessage(err, fallback)
}

const hasEphemeralSecret = (clientId) => {
  const entry = ephemeralSecretsByClientId[String(clientId || '').trim()]
  return Boolean(entry && typeof entry.token === 'string' && entry.token.trim())
}

const storeClientEphemeralSecret = (clientId, token, configSnippets = null) => {
  const id = String(clientId || '').trim()
  const rawToken = String(token || '').trim()
  if (!id || !rawToken) return
  const endpoint = resolveLoopbackMcpEndpoint(configSnippets?.endpoint || loopbackEndpoint.value)
  ephemeralSecretsByClientId[id] = {
    token: rawToken,
    endpoint,
    snippets: configSnippets?.snippets && typeof configSnippets.snippets === 'object'
      ? configSnippets.snippets
      : null,
  }
  delete snippetPreviewByClientId[id]
  delete snippetErrorByClientId[id]
}

const snippetEndpointForClient = (client) => {
  const id = String(client?.client_id || '').trim()
  const secretEntry = ephemeralSecretsByClientId[id]
  if (secretEntry?.endpoint) return resolveLoopbackMcpEndpoint(secretEntry.endpoint)
  const previewEntry = snippetPreviewByClientId[id]
  if (previewEntry?.endpoint) return resolveLoopbackMcpEndpoint(previewEntry.endpoint)
  return loopbackEndpoint.value
}

const maskedSnippetTextForClient = (client) => {
  const id = String(client?.client_id || '').trim()
  const targetId = selectedSnippetTarget.value
  const secretEntry = ephemeralSecretsByClientId[id]
  if (secretEntry) {
    const serverMasked = secretEntry.snippets?.[targetId]?.masked_json
    if (typeof serverMasked === 'string' && serverMasked.trim()) {
      return serverMasked
    }
    return buildMcpConfigSnippetJson(targetId, {
      endpoint: secretEntry.endpoint || loopbackEndpoint.value,
      token: secretEntry.token,
      masked: true,
    })
  }
  const previewEntry = snippetPreviewByClientId[id]
  const serverPreview = previewEntry?.snippets?.[targetId]?.masked_json
  if (typeof serverPreview === 'string' && serverPreview.trim()) {
    return serverPreview
  }
  return buildMcpConfigSnippetJson(targetId, {
    endpoint: previewEntry?.endpoint || loopbackEndpoint.value,
    token: client?.token_prefix || '',
    masked: true,
  })
}

const canCopyFullSnippet = (client) => {
  if (!client || client.status !== 'active') return false
  if (props.privacyMode || appLocked.value) return false
  if (snippetLoadingClientId.value === client.client_id) return false
  if (snippetErrorByClientId[client.client_id]) return false
  return hasEphemeralSecret(client.client_id)
}

const loadClientSnippetPreview = async (client) => {
  const id = String(client?.client_id || '').trim()
  if (!id) return
  const seq = ++snippetLoadSeq
  const reqEpoch = sensitiveEpoch
  snippetLoadingClientId.value = id
  snippetErrorByClientId[id] = ''
  try {
    const resp = await requestAdmin(`/admin/mcp-clients/${encodeURIComponent(id)}/config-snippets`)
    if (seq !== snippetLoadSeq || reqEpoch !== sensitiveEpoch || !props.open) return
    const configSnippets = resp?.config_snippets
    if (!configSnippets || typeof configSnippets !== 'object' || !configSnippets.snippets) {
      throw new Error('后端返回的 MCP 配置片段数据结构无效')
    }
    snippetPreviewByClientId[id] = {
      endpoint: resolveLoopbackMcpEndpoint(configSnippets.endpoint || loopbackEndpoint.value),
      snippets: configSnippets.snippets,
    }
  } catch (err) {
    if (seq !== snippetLoadSeq) return
    snippetErrorByClientId[id] = handleAdminError(err, '读取 MCP 配置片段失败')
  } finally {
    if (seq === snippetLoadSeq && snippetLoadingClientId.value === id) {
      snippetLoadingClientId.value = ''
    }
  }
}

const toggleSnippetPanel = (client) => {
  const id = String(client?.client_id || '').trim()
  if (!id || client.status !== 'active') return
  if (activeSnippetClientId.value === id) {
    activeSnippetClientId.value = ''
    return
  }
  actionError.value = ''
  activeSnippetClientId.value = id
  if (!hasEphemeralSecret(id)) {
    void loadClientSnippetPreview(client)
  }
}

const copyClientConfigSnippet = async (client) => {
  if (!canCopyFullSnippet(client)) return
  const id = String(client.client_id || '').trim()
  const targetId = selectedSnippetTarget.value
  const secretEntry = ephemeralSecretsByClientId[id]
  if (!secretEntry?.token) return
  const fullJson = buildMcpConfigSnippetJson(targetId, {
    endpoint: secretEntry.endpoint || loopbackEndpoint.value,
    token: secretEntry.token,
    masked: false,
  })
  await copyText(`snippet-${id}-${targetId}`, fullJson)
}

const requestRotateClient = (client) => {
  if (!client || client.status !== 'active') return
  if (props.privacyMode || appLocked.value) return
  actionError.value = ''
  actionMessage.value = ''
  pendingRotateClientId.value = String(client.client_id || '')
}

const cancelRotateClient = () => {
  pendingRotateClientId.value = ''
}

const confirmRotateClient = async (client) => {
  const id = String(client?.client_id || '').trim()
  if (!id || props.privacyMode || appLocked.value) return
  actionError.value = ''
  actionMessage.value = ''
  const reqEpoch = sensitiveEpoch
  actionBusy.value = true
  rotatingClientId.value = id
  try {
    const resp = await requestAdmin(`/admin/mcp-clients/${encodeURIComponent(id)}/rotate`, {
      method: 'POST',
    })
    if (createdTokenInfo.value?.clientId === id) {
      createdTokenInfo.value = null
    }
    pendingRotateClientId.value = ''
    if (reqEpoch !== sensitiveEpoch || !props.open || appLocked.value) {
      return
    }
    const rotatedClient = resp?.client && typeof resp.client === 'object' ? resp.client : null
    if (rotatedClient) {
      clients.value = clients.value.map(item => (item.client_id === id ? rotatedClient : item))
    }
    const rotatedToken = String(resp?.token || '').trim()
    const rotatedName = rotatedClient?.name || client.name
    const rotatedRevision = rotatedClient?.scope_revision || ''
    if (rotatedToken && !props.privacyMode) {
      storeClientEphemeralSecret(id, rotatedToken, resp?.config_snippets || null)
      activeSnippetClientId.value = id
      actionMessage.value = `已为「${rotatedName}」轮换凭据（版本 v${rotatedRevision}），旧凭据与旧分页游标已立即失效。配置预览已脱敏，点击「复制配置片段」可复制完整配置。`
    }
    await refresh()
  } catch (err) {
    if (reqEpoch !== sensitiveEpoch || !props.open) return
    actionError.value = handleAdminError(err, '轮换客户端凭据失败')
  } finally {
    actionBusy.value = false
    if (rotatingClientId.value === id) {
      rotatingClientId.value = ''
    }
  }
}

const emitStateUpdate = () => {
  emit('updated', {
    legacySharedTokenStatus: legacySharedTokenStatus.value,
    legacyTokenActive: legacyTokenActive.value,
    activeClientCount: clients.value.filter(c => c.status === 'active').length,
    totalClientCount: clients.value.length,
  })
}

const accountOptions = computed(() => {
  const merged = [
    ...(availableAccounts.value || []),
    ...(Array.isArray(chatAccountsStore?.accounts) ? chatAccountsStore.accounts : []),
    ...(formAllowedAccounts.value || []),
  ]
  const out = []
  const seen = new Set()
  for (const item of merged) {
    const acc = String(item || '').trim()
    if (!acc || seen.has(acc)) continue
    seen.add(acc)
    out.push(acc)
  }
  return out
})

const toolGroups = computed(() => {
  const byPkg = new Map()
  for (const tool of availableTools.value) {
    const pkg = String(tool.package || 'wechat').trim() || 'wechat'
    if (!byPkg.has(pkg)) byPkg.set(pkg, [])
    byPkg.get(pkg).push(tool)
  }
  return Array.from(byPkg.entries())
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([packageName, tools]) => ({ packageName, tools }))
})

const legacyStatusLabel = computed(() => {
  if (legacySharedTokenStatus.value === 'migrated') return '已迁移（已失效）'
  if (legacySharedTokenStatus.value === 'disabled') return '已停用（已失效）'
  if (!legacyTokenActive.value) return '已被客户端授权拦截'
  return '旧共享模式生效中'
})

const legacyStatusBadgeClass = computed(() => {
  if (legacyTokenActive.value) return 'bg-amber-200/80 text-amber-950'
  if (legacySharedTokenStatus.value === 'active_legacy') return 'bg-amber-100 text-amber-900'
  return 'bg-[color-mix(in_srgb,var(--accent)_12%,transparent)] text-[var(--accent)]'
})

const legacyStatusDescription = computed(() => {
  if (legacySharedTokenStatus.value === 'migrated') {
    return '旧共享 Token 已迁移至独立客户端并停用，无法再通过旧入口绕过客户端范围限制。'
  }
  if (legacySharedTokenStatus.value === 'disabled') {
    return '旧共享 Token 已停用，所有 MCP 请求必须使用已授权的独立客户端 Token。'
  }
  if (!legacyTokenActive.value) {
    return '当前已存在独立客户端凭据，/mcp 入口已拒绝旧共享 Token；建议点击按钮彻底清除本地旧凭据。'
  }
  return '旧共享 Token 拥有全部账号与会话的只读权限。建议迁移为受控的独立客户端凭据，或直接停用。'
})

const formModeTitle = computed(() => {
  if (formMode.value === 'edit') return '编辑 MCP 客户端权限'
  if (formMode.value === 'migrate') return '迁移旧共享凭据为独立客户端'
  return '新建 MCP 客户端'
})

const submitButtonLabel = computed(() => {
  if (actionBusy.value) return '保存中...'
  if (formMode.value === 'edit') return '保存权限变更'
  if (formMode.value === 'migrate') return '确认迁移并签发新凭据'
  return '创建并签发凭据'
})

const resetFormState = () => {
  editingClientId.value = ''
  formName.value = ''
  formAllowedAccounts.value = []
  formAllConversationsAccounts.value = []
  for (const key of Object.keys(formAllowedConversations)) {
    delete formAllowedConversations[key]
  }
  formAllowedTools.value = availableTools.value.map(t => t.name)
  formError.value = ''
  manualAccountInput.value = ''
}

const openCreateForm = () => {
  actionError.value = ''
  actionMessage.value = ''
  resetFormState()
  formMode.value = 'create'
  if (accountOptions.value.length === 1) {
    toggleAccountSelection(accountOptions.value[0], true)
  }
  formOpen.value = true
}

const openMigrateForm = () => {
  actionError.value = ''
  actionMessage.value = ''
  resetFormState()
  formMode.value = 'migrate'
  formName.value = '已迁移 MCP 客户端'
  if (accountOptions.value.length === 1) {
    toggleAccountSelection(accountOptions.value[0], true)
  }
  formOpen.value = true
}

const openEditForm = (client) => {
  actionError.value = ''
  actionMessage.value = ''
  resetFormState()
  formMode.value = 'edit'
  editingClientId.value = String(client.client_id || '')
  formName.value = String(client.name || '')
  formAllowedAccounts.value = [...(client.allowed_accounts || [])]
  formAllConversationsAccounts.value = [...(client.all_conversations_accounts || [])]
  const convMap = client.allowed_conversations || {}
  for (const acc of formAllowedAccounts.value) {
    formAllowedConversations[acc] = [...(convMap[acc] || [])]
    if (!formAllConversationsAccounts.value.includes(acc)) {
      void loadAccountSessions(acc, false)
    }
  }
  formAllowedTools.value = [...(client.allowed_tools || [])]
  formOpen.value = true
}

const closeForm = () => {
  formOpen.value = false
  formError.value = ''
}

const loadAccountSessions = async (account, force = false) => {
  const acc = String(account || '').trim()
  if (!acc) return
  if (!force && Array.isArray(sessionsByAccount[acc]) && sessionsByAccount[acc].length > 0) return

  const reqSeq = (sessionRequestSeqByAccount[acc] || 0) + 1
  sessionRequestSeqByAccount[acc] = reqSeq
  sessionLoadingByAccount[acc] = true
  sessionErrorByAccount[acc] = ''
  try {
    const resp = await fetchAccountSessions({ account: acc, limit: 200, include_hidden: false, include_official: true })
    if (sessionRequestSeqByAccount[acc] !== reqSeq) return
    const list = Array.isArray(resp?.sessions) ? resp.sessions : Array.isArray(resp?.items) ? resp.items : null
    if (!list) {
      throw new Error('会话列表返回格式无效')
    }
    sessionsByAccount[acc] = list
      .filter(item => item && typeof item.username === 'string' && item.username.trim())
      .map(item => ({
        username: item.username.trim(),
        name: String(item.name || item.displayName || item.username).trim(),
      }))
  } catch (err) {
    if (sessionRequestSeqByAccount[acc] !== reqSeq) return
    sessionErrorByAccount[acc] = handleAdminError(err, `读取账号 ${acc} 会话列表失败，可手动输入会话 ID`)
  } finally {
    if (sessionRequestSeqByAccount[acc] === reqSeq) {
      sessionLoadingByAccount[acc] = false
    }
  }
}

const toggleAccountSelection = (account, checked) => {
  const acc = String(account || '').trim()
  if (!acc) return
  if (checked) {
    if (!formAllowedAccounts.value.includes(acc)) {
      formAllowedAccounts.value = [...formAllowedAccounts.value, acc]
    }
    if (!Array.isArray(formAllowedConversations[acc])) {
      formAllowedConversations[acc] = []
    }
    if (!formAllConversationsAccounts.value.includes(acc)) {
      void loadAccountSessions(acc, false)
    }
  } else {
    formAllowedAccounts.value = formAllowedAccounts.value.filter(a => a !== acc)
    formAllConversationsAccounts.value = formAllConversationsAccounts.value.filter(a => a !== acc)
    delete formAllowedConversations[acc]
  }
}

const addManualAccount = () => {
  const acc = String(manualAccountInput.value || '').trim()
  if (!acc) return
  manualAccountInput.value = ''
  toggleAccountSelection(acc, true)
}

const setAccountConversationMode = (account, mode) => {
  const acc = String(account || '').trim()
  if (!acc) return
  if (mode === 'all') {
    if (!formAllConversationsAccounts.value.includes(acc)) {
      formAllConversationsAccounts.value = [...formAllConversationsAccounts.value, acc]
    }
  } else {
    formAllConversationsAccounts.value = formAllConversationsAccounts.value.filter(a => a !== acc)
    if (!Array.isArray(formAllowedConversations[acc])) {
      formAllowedConversations[acc] = []
    }
    void loadAccountSessions(acc, false)
  }
}

const isConversationSelected = (account, username) => {
  const list = formAllowedConversations[account]
  return Array.isArray(list) && list.includes(username)
}

const toggleConversationSelection = (account, username, checked) => {
  const acc = String(account || '').trim()
  const conv = String(username || '').trim()
  if (!acc || !conv) return
  const current = Array.isArray(formAllowedConversations[acc]) ? formAllowedConversations[acc] : []
  if (checked) {
    if (!current.includes(conv)) {
      formAllowedConversations[acc] = [...current, conv]
    }
  } else {
    formAllowedConversations[acc] = current.filter(u => u !== conv)
  }
}

const addManualConversation = (account) => {
  const acc = String(account || '').trim()
  const conv = String(manualConvInputByAccount[acc] || '').trim()
  if (!acc || !conv) return
  manualConvInputByAccount[acc] = ''
  toggleConversationSelection(acc, conv, true)
}

const onManualAccountEnter = (event) => {
  if (isImeComposing(event)) return
  event.preventDefault()
  addManualAccount()
}

const onManualConversationEnter = (event, account) => {
  if (isImeComposing(event)) return
  event.preventDefault()
  addManualConversation(account)
}

const filteredSessionsForAccount = (account) => {
  const list = Array.isArray(sessionsByAccount[account]) ? sessionsByAccount[account] : []
  const kw = String(sessionFilterByAccount[account] || '').trim().toLowerCase()
  if (!kw) return list
  return list.filter(item =>
    item.username.toLowerCase().includes(kw) || item.name.toLowerCase().includes(kw),
  )
}

const selectedCountInPackage = (group) => group.tools.filter(t => formAllowedTools.value.includes(t.name)).length
const isPackageAllSelected = (group) => group.tools.length > 0 && selectedCountInPackage(group) === group.tools.length

const togglePackageTools = (group, checked) => {
  const names = group.tools.map(t => t.name)
  if (checked) {
    const next = new Set([...formAllowedTools.value, ...names])
    formAllowedTools.value = Array.from(next)
  } else {
    const drop = new Set(names)
    formAllowedTools.value = formAllowedTools.value.filter(name => !drop.has(name))
  }
}

const toggleToolSelection = (toolName, checked) => {
  if (checked) {
    if (!formAllowedTools.value.includes(toolName)) {
      formAllowedTools.value = [...formAllowedTools.value, toolName]
    }
  } else {
    formAllowedTools.value = formAllowedTools.value.filter(name => name !== toolName)
  }
}

const selectAllTools = () => {
  formAllowedTools.value = availableTools.value.map(t => t.name)
}

const clearAllTools = () => {
  formAllowedTools.value = []
}

const buildScopePayload = () => {
  const allowedAccounts = [...formAllowedAccounts.value]
  const allConvs = formAllConversationsAccounts.value.filter(acc => allowedAccounts.includes(acc))
  const allowedConversations = {}
  for (const acc of allowedAccounts) {
    if (allConvs.includes(acc)) continue
    const list = Array.isArray(formAllowedConversations[acc]) ? formAllowedConversations[acc].filter(Boolean) : []
    if (list.length) {
      allowedConversations[acc] = [...list]
    }
  }
  return {
    name: String(formName.value || '').trim(),
    allowed_accounts: allowedAccounts,
    allowed_conversations: allowedConversations,
    all_conversations_accounts: allConvs,
    allowed_tools: [...formAllowedTools.value],
  }
}

const submitForm = async () => {
  formError.value = ''
  actionError.value = ''
  actionMessage.value = ''

  const payload = buildScopePayload()
  if (!payload.name) {
    formError.value = '请输入客户端名称。'
    return
  }

  actionBusy.value = true
  const reqEpoch = sensitiveEpoch
  try {
    let resp
    if (formMode.value === 'edit') {
      resp = await requestAdmin(`/admin/mcp-clients/${encodeURIComponent(editingClientId.value)}`, {
        method: 'PUT',
        body: payload,
      })
      formOpen.value = false
      if (reqEpoch !== sensitiveEpoch || !props.open || appLocked.value) return
      actionMessage.value = `已更新「${resp?.client?.name || payload.name}」的只读权限（版本 v${resp?.client?.scope_revision || ''}），旧分页游标已失效。`
    } else if (formMode.value === 'migrate') {
      resp = await requestAdmin('/admin/mcp-clients/legacy-migrate', {
        method: 'POST',
        body: payload,
      })
      formOpen.value = false
      if (reqEpoch !== sensitiveEpoch || !props.open || appLocked.value) return
      if (resp?.token && !props.privacyMode) {
        const createdId = String(resp?.client?.client_id || '')
        createdTokenInfo.value = {
          clientId: createdId,
          name: resp?.client?.name || payload.name,
          token: resp.token,
        }
        if (createdId) {
          storeClientEphemeralSecret(createdId, resp.token, resp?.config_snippets || null)
        }
        actionMessage.value = '旧共享凭据已迁移并停用，请立即复制保存新签发的客户端 Token。'
      }
    } else {
      resp = await requestAdmin('/admin/mcp-clients', {
        method: 'POST',
        body: payload,
      })
      formOpen.value = false
      if (reqEpoch !== sensitiveEpoch || !props.open || appLocked.value) return
      if (resp?.token && !props.privacyMode) {
        const createdId = String(resp?.client?.client_id || '')
        createdTokenInfo.value = {
          clientId: createdId,
          name: resp?.client?.name || payload.name,
          token: resp.token,
        }
        if (createdId) {
          storeClientEphemeralSecret(createdId, resp.token, resp?.config_snippets || null)
        }
        actionMessage.value = `已创建客户端「${resp?.client?.name || payload.name}」，请立即复制保存一次性 Token。`
      }
    }
    await refresh()
  } catch (err) {
    if (reqEpoch !== sensitiveEpoch || !props.open) return
    formError.value = handleAdminError(err, '保存客户端授权失败')
  } finally {
    actionBusy.value = false
  }
}

const onRevokeClient = async (client) => {
  actionError.value = ''
  actionMessage.value = ''
  const reqEpoch = sensitiveEpoch
  actionBusy.value = true
  try {
    await requestAdmin(`/admin/mcp-clients/${encodeURIComponent(client.client_id)}/revoke`, {
      method: 'POST',
    })
    clearClientEphemeralSecret(client.client_id)
    delete snippetPreviewByClientId[client.client_id]
    delete snippetErrorByClientId[client.client_id]
    if (activeSnippetClientId.value === client.client_id) {
      activeSnippetClientId.value = ''
    }
    if (pendingRotateClientId.value === client.client_id) {
      pendingRotateClientId.value = ''
    }
    if (formOpen.value && formMode.value === 'edit' && editingClientId.value === client.client_id) {
      formOpen.value = false
    }
    if (reqEpoch !== sensitiveEpoch || !props.open || appLocked.value) return
    actionMessage.value = `已撤销客户端「${client.name}」，原连接和分页游标已立即失效。`
    await refresh()
  } catch (err) {
    if (reqEpoch !== sensitiveEpoch || !props.open) return
    actionError.value = handleAdminError(err, '撤销客户端失败')
  } finally {
    actionBusy.value = false
  }
}

const onDisableLegacyToken = async () => {
  actionError.value = ''
  actionMessage.value = ''
  const reqEpoch = sensitiveEpoch
  actionBusy.value = true
  try {
    await requestAdmin('/admin/mcp-clients/legacy-disable', { method: 'POST' })
    if (reqEpoch !== sensitiveEpoch || !props.open || appLocked.value) return
    actionMessage.value = '旧共享 MCP 凭据已停用。'
    await refresh()
  } catch (err) {
    if (reqEpoch !== sensitiveEpoch || !props.open) return
    actionError.value = handleAdminError(err, '停用旧共享凭据失败')
  } finally {
    actionBusy.value = false
  }
}

const refresh = async () => {
  if (!props.open) return
  const seq = ++loadSeq
  const reqEpoch = sensitiveEpoch
  loading.value = true
  loadError.value = ''
  try {
    const resp = await requestAdmin('/admin/mcp-clients')
    if (seq !== loadSeq || reqEpoch !== sensitiveEpoch || !props.open) return
    if (!resp || !Array.isArray(resp.clients) || !Array.isArray(resp.available_tools)) {
      throw new Error('后端返回的 MCP 客户端授权数据结构无效')
    }
    appLocked.value = false
    clients.value = resp.clients
    const activeIds = new Set(resp.clients.filter(item => item.status === 'active').map(item => item.client_id))
    for (const key of Object.keys(ephemeralSecretsByClientId)) {
      if (!activeIds.has(key)) {
        clearClientEphemeralSecret(key)
      }
    }
    if (activeSnippetClientId.value && !activeIds.has(activeSnippetClientId.value)) {
      activeSnippetClientId.value = ''
    }
    if (pendingRotateClientId.value && !activeIds.has(pendingRotateClientId.value)) {
      pendingRotateClientId.value = ''
    }
    availableTools.value = resp.available_tools
    availableAccounts.value = Array.isArray(resp.available_accounts) ? resp.available_accounts : []
    legacySharedTokenStatus.value = String(resp.legacy_shared_token_status || 'active_legacy')
    legacyTokenActive.value = Boolean(resp.legacy_token_active)
    loaded.value = true
    emitStateUpdate()
  } catch (err) {
    if (seq !== loadSeq || reqEpoch !== sensitiveEpoch || !props.open) return
    loadError.value = handleAdminError(err, '读取 MCP 客户端授权失败')
  } finally {
    if (seq === loadSeq) {
      loading.value = false
    }
  }
}

const buildClientPrompt = (token) => {
  const endpoint = String(props.mcpEndpoint || 'http://127.0.0.1:10392/mcp').trim()
  return [
    '你现在可以通过 xwechat MCP 只读访问授权范围内的微信数据。',
    `MCP endpoint: ${endpoint}`,
    `Authorization: Bearer ${token}`,
    '',
    '接入要求：',
    '1. 使用 JSON-RPC 2.0 POST 到 MCP endpoint，并带上该客户端专属 Authorization Bearer token。',
    '2. 先调用 initialize 和 tools/list，仅调用已授权的只读工具。',
    '3. 分页时原样传回服务端签发的 nextCursor；权限变更后旧游标会失效，需重新查询。',
  ].join('\n')
}

const copyText = async (key, text) => {
  const value = String(text || '')
  if (!value) return
  actionError.value = ''
  if (props.privacyMode || appLocked.value) {
    clearCopiedState()
    actionError.value = props.privacyMode
      ? '隐私模式已开启，禁止复制明文凭据。'
      : '应用已锁定，请先解锁后再操作。'
    return
  }
  if (typeof navigator === 'undefined' || typeof navigator.clipboard?.writeText !== 'function') {
    clearCopiedState()
    actionError.value = '当前环境不支持剪贴板写入，无法复制配置或凭据。'
    return
  }
  const reqEpoch = sensitiveEpoch
  try {
    await navigator.clipboard.writeText(value)
    if (reqEpoch !== sensitiveEpoch || !props.open || props.privacyMode || appLocked.value) {
      clearCopiedState()
      return
    }
    copiedKey.value = key
    if (copiedTimer) clearTimeout(copiedTimer)
    copiedTimer = setTimeout(() => {
      if (copiedKey.value === key) copiedKey.value = ''
    }, 1800)
  } catch (err) {
    clearCopiedState()
    const reason = String(err?.message || '').trim()
    actionError.value = reason ? `写入剪贴板失败：${reason}` : '写入剪贴板失败，请检查系统剪贴板权限。'
  }
}

const formatAccountScopeDetail = (client, acc) => {
  if (Array.isArray(client.all_conversations_accounts) && client.all_conversations_accounts.includes(acc)) {
    return '全部会话'
  }
  const convs = client.allowed_conversations?.[acc] || []
  if (!convs.length) return '0 个会话'
  if (convs.length <= 3) return convs.join('、')
  return `${convs.slice(0, 3).join('、')} 等 ${convs.length} 个会话`
}

const formatFallbackSummary = (client) => {
  const accCount = (client.allowed_accounts || []).length
  const toolCount = (client.allowed_tools || []).length
  return `${accCount} 个账号 · ${toolCount} 个只读工具`
}

watch(() => props.open, (isOpen) => {
  if (isOpen) {
    void refresh()
  } else {
    clearSensitiveMcpMemory()
  }
}, { flush: 'sync' })

watch(() => props.privacyMode, (enabled) => {
  if (enabled) {
    clearSensitiveMcpMemory()
  }
}, { flush: 'sync' })

watch(() => chatAccountsStore?.selectedAccount, (nextAccount, prevAccount) => {
  if (nextAccount !== prevAccount) {
    clearSensitiveMcpMemory()
  }
}, { flush: 'sync' })

onMounted(() => {
  if (typeof window !== 'undefined' && typeof window.wechatDesktop?.onAppLockChanged === 'function') {
    removeAppLockListener = window.wechatDesktop.onAppLockChanged((locked) => {
      appLocked.value = Boolean(locked)
      if (locked) {
        clearSensitiveMcpMemory()
        actionError.value = '应用已锁定，已清除界面中的临时明文凭据，请先在桌面端解锁。'
      }
    })
  }
  if (props.open) {
    void refresh()
  }
})

onBeforeUnmount(() => {
  if (typeof removeAppLockListener === 'function') {
    removeAppLockListener()
    removeAppLockListener = null
  }
  clearSensitiveMcpMemory()
})

defineExpose({ refresh, clearSensitiveMcpMemory })
</script>
