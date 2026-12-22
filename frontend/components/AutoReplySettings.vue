<template>
  <section class="auto-reply-settings" :aria-busy="loading">
    <div class="ar-heading" :data-reply-notice="notification && !noticeHistory ? '' : null">
      <div><h4>自动回复</h4><p>选择需要回复的群聊和个人，保存后生效。</p></div>
      <span class="ar-state" data-testid="auto-reply-state">状态：{{ runtime ? stateLabels[runtime.state] : '未加载' }}</span>
    </div>
    <div class="ar-account" data-testid="auto-reply-account">
      <label v-if="accountStore">数据账号
        <UiSelect :model-value="account" :options="accountOptions" :privacy-mode="privacyMode" label="自动回复数据账号" @update:model-value="accountStore.setSelectedAccount($event)" />
      </label>
      <p v-else :class="{ 'privacy-blur': privacyMode }">数据账号：{{ account || '未选择' }}</p>
      <button type="button" :disabled="loading || !!busy || !!mutationIssue || dirty || !account" @click="load">重新加载</button>
    </div>
    <p v-if="!account" class="ar-note">请先选择已解密的数据账号。</p>
    <p v-if="notification && notification.account !== account" class="ar-warning" role="status">提醒来自其他账号，请切换到 <span :class="{ 'privacy-blur': privacyMode }">{{ notification.account }}</span> 后核对。</p>
    <p v-if="loading" role="status">正在读取自动回复配置…</p>
    <p v-if="error" class="ais-feedback is-error" :class="{ 'privacy-blur': privacyMode }" role="alert">{{ error }}</p>
    <p v-if="notice" class="ais-feedback is-success" role="status">{{ notice }}</p>

    <div v-if="form && runtime" class="ar-content">
      <p v-if="runtime.active_account && runtime.active_account !== account" class="ar-warning" role="status">账号 <span :class="{ 'privacy-blur': privacyMode }">{{ runtime.active_account }}</span> 正在运行，请先切回该账号清空回复范围并应用。</p>
      <p v-if="runtime.error" class="ar-warning" :class="{ 'privacy-blur': privacyMode }" role="alert">{{ errorText(runtime.error) }}</p>
      <div class="ar-configuration">
        <fieldset :disabled="!!busy">
          <legend>回复内容</legend>
          <div class="ar-model"><span>{{ form.profile_id ? "本账号固定模型" : "跟随 AI 服务" }}</span><AgentModelPicker v-model="modelChoice" :fixed="!!form.profile_id" @follow="modelChoice = {}" @configure="emit('configure')" :profiles="profiles" :profiles-loading="false" :profiles-error="''" @refresh="refreshProfiles" /></div>
          <p class="ar-note">固定选择适用于本账号的自动回复和主动跟进。恢复跟随后，两者分别读取 AI 服务中的选择；切换 Agent 不影响这里。</p>
          <label>自定义指令<textarea v-model="form.system_prompt" :class="{ 'privacy-blur': privacyMode }" rows="3" maxlength="16000" placeholder="例如：用简短、自然的中文回答，不确定时说明。" /></label>
        </fieldset>

        <fieldset :disabled="!!busy">
          <legend>回复范围</legend>
          <div v-if="reception && !privacyMode" class="ar-assist">
            <strong>转介绍 · 单独设置自动接待</strong>
            <span>联系人 <bdi>{{ reception.session_id }}</bdi>。选中后仍需核对回复范围、模型和权限并确认应用。</span>
            <button type="button" :disabled="selectedSessionIds.includes(reception.session_id)" @click="selectedSessionIds = [...selectedSessionIds, reception.session_id]">
              {{ selectedSessionIds.includes(reception.session_id) ? '已选此联系人' : '选择此联系人' }}
            </button>
          </div>
          <UiSelect v-model="selectedSessionIds" :options="scopeOptions" :summary="scopeSummary" :privacy-mode="privacyMode" label="自动回复范围" placeholder="选择群聊或个人" multiple searchable search-placeholder="搜索群聊或个人" :disabled="!!busy" />
          <p class="ar-note">可单选、多选或全选。清空后保存即停止回复；以后新增的会话需再次选择。</p>
          <details v-if="form.sessions.length" class="ar-session-options" :open="!!pausedTarget">
            <summary>单独调整会话<span v-if="attentionCount"> · {{ attentionCount }} 个会话需处理</span></summary>
            <UiSelect v-model="editingSessionId" :options="sessionOptions" :privacy-mode="privacyMode" label="调整会话" placeholder="选择要调整的会话" searchable :disabled="!!busy" />
            <div v-if="editingSession" class="ar-session">
              <div class="ar-session-top"><strong :class="{ 'privacy-blur': privacyMode }">{{ sessionName(editingSession) }}</strong><span class="ar-state">{{ sessionLabel(editingSession) }}</span></div>
              <p class="ar-note">原生定向 ID：<code :class="{ 'privacy-blur': privacyMode }">{{ editingSession.session_id }}</code></p>
              <div class="ar-session-fields">
                <label>会话展示名称（可选）<input v-model.trim="editingSession.target_name" :class="{ 'privacy-blur': privacyMode }" maxlength="256" placeholder="留空时默认使用会话 ID" :aria-label="`${editingSession.session_id}展示名称`" /></label>
                <label v-if="editingSession.session_id.endsWith('@chatroom')">群聊触发<UiSelect :model-value="editingSession.group_trigger" :options="triggerOptions" :disabled="privacyMode || !editingSession.enabled" :label="`${sessionName(editingSession)}群聊触发`" @update:model-value="changeTrigger" /></label>
              </div>
              <p v-if="editingSession.session_id.endsWith('@chatroom') && (privacyMode || !editingSession.enabled)" class="ar-note">
                {{ privacyMode ? '退出隐私模式后可调整群聊触发条件。' : '加入回复范围后可调整群聊触发条件。' }}
              </p>
              <ReplyGroupMembers v-if="editingSession.enabled && editingSession.group_trigger === 'members' && !privacyMode && !suspended"
                :key="JSON.stringify([account, editingSessionId])" v-model="editingSession.group_members"
                :account="account" :room="editingSessionId" @roster="setGroupRoster" />
              <p class="ar-note">原生通道按会话 ID（wxid / @chatroom）后台精准定向发送，不依赖窗口名称定位或前台焦点。新添加的群默认仅 @ 我。</p>
              <label v-if="editingSession.enabled && !privacyMode" class="ar-check">
                <input v-model="editingSession.reuse_summary" type="checkbox" aria-label="复用长对话摘要" />
                <span>复用长对话摘要 · 保留最近 6 条背景原文，较早消息每 6 条整理一段。摘要使用草稿模型并计入用量，仅在本次运行中复用。</span>
              </label>
              <p v-if="!editingSession.enabled && !editingSession.session_id.endsWith('@chatroom')" class="ar-note">当前会话不在回复范围内。加入范围后可调整拟人回复。</p>
              <div v-else-if="!editingSession.session_id.endsWith('@chatroom') && !privacyMode" class="ar-assist">
                <label class="ar-check"><input type="checkbox" data-testid="assist-toggle" :checked="!!editingSession.assist" @change="toggleAssist($event.target.checked)"> 对此联系人开启拟人回复</label>
                <template v-if="editingSession.assist">
                  <p class="ar-note">连续消息合并处理。使用本人的表达画像，草稿与所选资料还会交给独立审查模型。发现风险或审查失败时，必须在下方手动审批。</p>
                  <ReplyModelSelect v-model="editingSession.assist.reviewer" :profiles="profiles" label="独立审查服务" />
                  <ReplyGuidance :key="editingSession.session_id" v-model="editingSession.assist.guidance" :account="account" :api="api" />
                  <label class="ar-check"><input v-model="editingSession.assist.use_memory" type="checkbox"> 参考已入库记忆（需解锁，命中内容会发送到草稿和审查服务）</label>
                  <label class="ar-check"><input type="checkbox" aria-label="主动跟进" :checked="editingSession.assist.follow_up"
                    @change="toggleFollowup($event.target.checked)"> 主动跟进 · 成功回复后没有新消息时，每人每天最多一次</label>
                  <template v-if="editingSession.assist.follow_up">
                    <div class="ar-follow">
                      <label>最短等待（小时）<input type="number" min="6" step="1" :value="followWindow.wait_hours"
                        @input="changeWindow('wait_hours', $event.target.valueAsNumber)" /></label>
                      <label>开始时间<input type="time" min="09:00" max="21:59" :value="followWindow.start"
                        @input="changeWindow('start', $event.target.value)" /></label>
                      <label>结束时间（不含）<input type="time" min="09:01" max="22:00" :value="followWindow.end"
                        @input="changeWindow('end', $event.target.value)" /></label>
                    </div>
                    <p class="ar-note">本地时间 · 至少等待 6 小时，限 09:00 至 22:00 前。
                      <button v-if="editingSession.assist.follow_window" type="button" @click="delete editingSession.assist.follow_window">恢复默认时段</button>
                    </p>
                    <p v-if="windowIssue(followWindow)" role="alert" class="ar-warning">{{ windowIssue(followWindow) }}</p>
                    <p v-else-if="!dirty" class="ar-note">{{ nextFollowup ? '下次最早可联系 · ' + formatDate(nextFollowup) : '暂无待跟进计划' }}</p>
                  </template>
                  <button type="button" :aria-expanded="showSources" @click="showSources = !showSources">
                    {{ showSources ? '收起关联资料' : '选择关联资料' }} · {{ editingSession.assist.sources.sessions.length }} 个会话
                  </button>
                  <p class="ar-note">朋友圈：{{ editingSession.assist.sources.moments ? '已选' : '不使用' }} · 图片：{{ imageMode[editingSession.assist.sources.images] }}</p>
                  <ReplySessionSources v-if="showSources" :key="editingSession.session_id" v-model="editingSession.assist.sources"
                    :account="account" :username="editingSession.session_id" :conversations="conversations" :profiles="profiles" />
                </template>
              </div>
              <p v-else-if="editingSession.assist" class="ar-note">隐私模式下隐藏拟人回复设置。</p>
              <p v-if="sessionState(editingSession.session_id)?.error" class="ar-warning" :class="{ 'privacy-blur': privacyMode }">{{ errorText(sessionState(editingSession.session_id).error) }}</p>
              <div v-if="sessionState(editingSession.session_id)?.status === 'paused'" class="ar-resume">
                <p v-if="!isSessionEnabled(editingSession.session_id)" class="ar-note">当前会话不在已保存的回复范围内；如需恢复，请先将其重新选入回复范围并保存。</p>
                <div v-else-if="sessionState(editingSession.session_id)?.error?.code === 'paused'" class="ar-feedback">
                  <span class="ar-note">模型服务已暂停新任务，请先前往「模型服务」确认恢复。</span>
                  <button type="button" @click="emit('configure')">前往模型服务</button>
                </div>
                <template v-else>
                  <label class="ar-check"><input v-model="resumeConfirmed[editingSession.session_id]" type="checkbox" :disabled="!!mutationIssue" :data-testid="`confirm-resume-${editingSession.session_id}`" />已处理暂停原因，并确认当前微信仍登录此数据账号</label>
                  <div class="ar-feedback">
                    <button v-if="!(sessionState(editingSession.session_id)?.catchup?.pending && sessionState(editingSession.session_id)?.catchup?.reset_only)" type="button" :disabled="!resumeConfirmed[editingSession.session_id] || dirty || !!mutationIssue || runtime.state === 'starting'" @click="resume(editingSession.session_id)">恢复会话</button>
                    <button v-if="sessionState(editingSession.session_id)?.catchup?.pending" type="button" data-testid="session-reset-baseline" :disabled="!resumeConfirmed[editingSession.session_id] || dirty || !!mutationIssue || privacyMode || runtime.state === 'starting'" @click="resume(editingSession.session_id, true)">放弃旧断点，从最新消息恢复</button>
                  </div>
                  <p v-if="sessionState(editingSession.session_id)?.catchup?.pending && sessionState(editingSession.session_id)?.catchup?.reset_only" class="ar-note">旧断点或来源观察记录已缺失，无法按旧位置补齐；请在微信核对后选择「放弃旧断点，从最新消息恢复」。</p>
                  <p v-if="sessionState(editingSession.session_id)?.catchup?.pending && privacyMode" class="ar-note">退出隐私模式后可放弃旧断点恢复。</p>
                  <p v-else-if="runtime.state === 'starting'" class="ar-note">正在启动，请等待启动完成后再恢复会话。</p>
                  <p v-else-if="dirty" class="ar-note">有未保存的配置修改；请先保存或撤销修改后再恢复会话。</p>
                </template>
                <p v-if="mutationIssue" class="ar-note">请在下方回复记录点击「刷新状态」，核对上次操作结果。</p>
              </div>
              <p v-if="sessionState(editingSession.session_id)?.status === 'needs_review'" class="ar-note">存在结果待核实（needs_review）记录：请先在下方核对本次发送，再恢复会话；旧批次绝不自动补发。</p>
            </div>
          </details>
        </fieldset>
      </div>

      <section v-if="needsStart" class="ar-runtime" aria-label="原生账号绑定确认">
        <p v-if="runtime.state === 'paused'" class="ar-warning">回复已暂停。处理原因后，请重新检测原生账号绑定并确认账号，再保存并应用。</p>
        <div class="ar-add-row"><UiSelect v-model="selectedWindow" :options="windowOptions" label="微信原生进程绑定" placeholder="检测后选择一个微信进程实例" :disabled="!!busy" /><button type="button" :disabled="!!busy" @click="findWindows">{{ busy === 'windows' ? '检测中…' : '检测原生绑定' }}</button></div>
        <p v-if="selectedBinding" class="ar-note" data-testid="auto-reply-binding-status">
          原生绑定状态：进程 PID {{ selectedBinding.pid }}
          <span v-if="selectedBinding.wechat_version"> · 微信 v{{ selectedBinding.wechat_version }}</span>
          <span v-if="selectedBinding.native_account_id"> · 原生账号已识别（<span :class="{ 'privacy-blur': privacyMode }">{{ selectedBinding.native_account_id }}</span>）</span>
          <span v-else> · 尚未执行只读自检，启用时将校对进程内活跃账号</span>
        </p>
        <p v-if="windowsChecked && !windows.length" class="ar-warning">未检测到可绑定的运行中微信进程。请启动受支持的 Windows 微信 4.x 客户端后重新检测。</p>
        <p class="ar-note">通过原生通道后台发送，无需切换或聚焦微信窗口；运行期间请勿切换微信登录账号。重启后需在此重新确认绑定并应用。</p>
        <label class="ar-check ar-consent"><input v-model="confirmed" type="checkbox" data-testid="confirm-start" :disabled="!!busy || !!mutationIssue" /><span>我确认数据账号「<strong :class="{ 'privacy-blur': privacyMode }">{{ account }}</strong>」与所选微信进程当前登录的原生账号一致，并允许向所选会话后台自动发送。</span></label>
      </section>
      <p v-if="attentionWarning" class="ar-warning">{{ attentionWarning }}</p>
      <div class="ar-save"><p class="ar-note">{{ applyReason || (dirty ? (needsStart && allSelectedBlocked ? '将先保存当前配置；所选会话仍需完成恢复或核对后再开启自动回复。' : '有未应用的修改；当前回复仍按已保存范围执行。') : '首次启用只处理新消息。断线后从上次确认的位置补读。') }}</p><button type="button" class="ar-primary" :disabled="!canApply" @click="applySettings">{{ busy === 'apply' ? '正在应用…' : '保存并应用' }}</button></div>

      <section v-if="!privateInbox" class="ar-history" aria-label="自动回复记录" :data-reply-notice="noticeHistory ? '' : null">
        <div class="ar-heading"><div><h4>回复记录</h4><p>回执语义区分服务端已受理（server_accepted）、本地已观测发出（local_outgoing_observed）与结果待核实（needs_review）；待核实记录绝不自动重发。</p></div><button type="button" :disabled="historyLoading || !!busy || !!refreshing" @click="refresh()">刷新状态</button><button type="button" :disabled="recordWritesBlocked || !history" @click="deleteHistory()">{{ busy === 'delete-all-history' ? '删除中…' : '一键删除' }}</button></div>
        <p v-if="mutationIssue" class="ar-warning" role="alert">无法确认操作结果。请点击「刷新状态」核对，不会自动重试。<span :class="{ 'privacy-blur': privacyMode }">{{ mutationIssue }}</span></p>
        <p v-if="historyNotice" class="ais-feedback is-success" role="status">{{ historyNotice }}</p>
        <div v-for="row in catchups" :key="row.session_id" class="ar-review">
          <strong>{{ row.catchup.pending ? (row.status === 'needs_review' ? '消息未接上 · 此会话待核实' : '消息未接上 · 此会话已暂停') : `已补读 ${row.catchup.count} 条消息` }}</strong>
          <p :class="{ 'privacy-blur': privacyMode }">{{ sessionName(row) }} · 上次确认 {{ row.catchup.confirmed?.join('、') || '尚无消息' }}</p>
          <p>{{ row.catchup.pending ? '待核对区间' : '核对区间' }} · {{ row.catchup.start ? formatDate(row.catchup.start) : '起点未知' }} 至 {{ row.catchup.end ? formatDate(row.catchup.end) : '最新位置未知' }}</p>
          <p v-if="row.catchup.pending && row.error" class="ar-warning" :class="{ 'privacy-blur': privacyMode }">{{ errorText(row.error) }}</p>
          <p v-if="row.catchup.pending && row.status === 'needs_review'" class="ar-note">存在结果待核实（needs_review）记录：请先在下方回复记录中完成人工核对后再恢复会话；旧批次绝不自动补发。</p>
          <p v-else-if="row.catchup.pending && !isSessionEnabled(row.session_id)" class="ar-note">当前会话不在已保存的回复范围内；如需恢复，请先将其重新选入回复范围并保存。</p>
          <p v-else-if="row.catchup.pending && privacyMode" class="ar-note">退出隐私模式后可核对并恢复会话。</p>
          <p v-else-if="row.catchup.pending && runtime.state === 'starting'" class="ar-note">正在启动，请等待启动完成后再恢复会话。</p>
          <p v-else-if="row.catchup.pending && dirty" class="ar-note">有未保存的配置修改；请先保存或撤销修改后再恢复会话。</p>
          <p v-if="row.catchup.pending && row.catchup.reset_only && row.status !== 'needs_review' && isSessionEnabled(row.session_id)" class="ar-note">旧断点或来源观察记录已缺失，无法按旧位置补齐；请在微信核对后选择「放弃旧断点，从最新消息恢复」。</p>
          <div v-if="row.catchup.pending" class="ar-feedback">
            <button v-if="!row.catchup.reset_only" type="button" :disabled="reviewUnavailable || dirty || privacyMode || row.status === 'needs_review' || !isSessionEnabled(row.session_id) || runtime.state === 'starting'"
              @click="recheck(row)">重新核对并恢复会话</button>
            <button type="button" data-testid="catchup-reset-baseline" :disabled="reviewUnavailable || dirty || privacyMode || row.status === 'needs_review' || !isSessionEnabled(row.session_id) || runtime.state === 'starting'"
              @click="recheck(row, true)">放弃旧断点，从最新消息恢复</button>
          </div>
        </div>
        <p v-if="refreshError || historyError" class="ar-warning" role="alert"><span :class="{ 'privacy-blur': privacyMode }">{{ [refreshError, historyError].filter(Boolean).join('；') }}</span>。请点击“刷新状态”重试。</p>
        <p v-if="approvalId || reviewId" role="status">
          {{ history && !history.items.length ? (approvalId ? '该审批提醒已过期或已处理，无法操作。' : '该回执已核对或已失效。') : '只显示本次选中的记录。' }}
          <button type="button" :disabled="recordWritesBlocked" @click="clearNoticeFilter">查看其他记录</button>
        </p>
        <div class="ar-filters"><UiSelect v-model="historySession" :options="historySessionOptions" :privacy-mode="privacyMode" :disabled="!!busy || historyLoading || !!approvalId || !!reviewId" label="记录会话筛选" /><UiSelect v-model="historyStatus" :options="historyStatusOptions" :disabled="!!busy || historyLoading || !!approvalId || !!reviewId" label="记录状态筛选" /></div>
        <p class="ar-note">每页最多 5 条。一键删除会清理当前账号所有会话、所有分页的可删除记录，不受筛选影响。删除仅移除本程序的历史记录，不会删除或撤回微信消息；正在处理或待核对的记录会保留。</p>
        <p v-if="historyLoading" role="status">正在读取记录…</p>
        <p v-else-if="!approvalId && !reviewId && history && !history.items.length" class="ar-empty">当前筛选下暂无回复记录。</p>
        <ol v-if="history" class="ar-records">
          <li v-for="attempt in history.items" :key="attempt.id">
            <div class="ar-record-heading"><strong :class="{ 'privacy-blur': privacyMode }">{{ attempt.target_name }}</strong><span>{{ attemptLabel(attempt) }}</span><time>{{ formatDate(attempt.created_at) }}</time><button v-if="deletableStatuses.has(attempt.status)" type="button" :disabled="recordWritesBlocked" @click="deleteHistory(attempt.id)">删除记录</button></div>
            <p v-if="attempt.follow_up" class="ar-note">静默跟进 · {{ attempt.day }}</p>
            <details v-if="attempt.summary_segments?.length && !privacyMode">
              <summary>会话摘要 · 新建 {{ attempt.summary_segments.filter(s => !s.reused).length }} 段，复用 {{ attempt.summary_segments.filter(s => s.reused).length }} 段</summary>
              <p v-for="part in attempt.summary_segments" :key="part.first" class="ar-note">
                {{ part.first }} 至 {{ part.last }} · {{ part.count }} 条 · {{ part.reused ? '复用' : '新建' }}{{ part.used === false ? '（超出草稿长度限制，未使用）' : '' }}
              </p>
            </details>
            <p v-if="attempt.reevaluation_of" class="ar-note">重新评估 · 原记录 {{ attempt.reevaluation_of }}</p>
            <p v-if="attempt.reevaluation_id" class="ar-note">已重新评估 · 新记录 {{ attempt.reevaluation_id }}</p>
            <div v-if="attempt.can_reevaluate && !privacyMode" class="ar-feedback">
              <button type="button" :disabled="reviewUnavailable || dirty || runtime.state !== 'running'"
                @click="mutate('reevaluate', { account, attempt_id: attempt.id, session_id: attempt.session_id })">重新评估</button>
              <span>核对最新消息后重新起草，须再次批准。{{ runtime.state !== 'running' ? '请先确认账号并启用自动回复。' : '' }}</span>
            </div>
            <div v-if="attempt.status === 'awaiting_approval' && !privacyMode && attempt.messages.length" class="ar-triggers">
              <p v-for="(message, index) in attempt.messages" :key="index">对方：{{ message.text }}</p>
            </div>
            <p v-if="attempt.draft && !(privacyMode && (attempt.protected_draft || attempt.status === 'awaiting_approval'))" class="ar-draft" :class="{ 'privacy-blur': privacyMode }">{{ attempt.draft }}</p>
            <p v-if="attempt.memory_cleared" class="ar-note">加密草稿已随联系人记忆清空。</p>
            <p v-if="attempt.draft_review" class="ar-note">{{ attempt.assisted ? '独立审查' : '人工审批' }}：{{ attempt.draft_review.issues.length ? attempt.draft_review.issues.map(key => riskLabels[key]).join('、') : '通过' }}{{ attempt.draft_review.error ? ' · ' + attempt.draft_review.error : '' }}{{ attempt.approved_at ? ' · 已人工确认' : '' }}</p>
            <p v-if="attempt.guidance?.card_ids" class="ar-note">知识包版本 {{ attempt.guidance.revision }} · 命中 {{ attempt.guidance.card_ids.length }} 张策略卡</p>
            <p v-if="attempt.background_truncated" class="ar-note">已按范围或预算截取背景，使用 {{ attempt.background_count }} 条。触发消息未截短。</p>
            <div v-if="attempt.status === 'awaiting_approval'" class="ar-review">
              <p>草稿尚未提交。请核对联系人、触发消息和全文；批准后仍会复核最新消息。</p>
              <ReplySources v-if="attempt.assisted && !privacyMode" :draft="attempt" :api="api"
                @busy="setSourceBusy(attempt.id, $event)"
                @disabled="historyNotice = '记忆已停用，原稿已取消。请使用最新资料重新生成。'; refresh()"
                @unknown="mutationIssue = $event" />
              <div class="ar-feedback">
                <button type="button" :disabled="reviewUnavailable || !!sourceBusy[attempt.id] || privacyMode || dirty || !attempt.draft" @click="decide(attempt, 'approve')">批准并发送</button>
                <button type="button" :disabled="reviewUnavailable || !!sourceBusy[attempt.id] || privacyMode" @click="decide(attempt, 'reject')">驳回草稿</button>
              </div>
            </div>
            <div v-if="attempt.assisted && attempt.status === 'completed' && !privacyMode" class="ar-feedback">
              <span>调整下次回复</span>
              <span v-for="tag in tags" :key="tag">
                <button type="button" :aria-pressed="!!attempt.feedback?.includes(tag)"
                  :disabled="reviewUnavailable || attempt.feedback?.includes(tag)" @click="giveFeedback(attempt, tag)">{{ tag }}</button>
                <button v-if="attempt.feedback?.includes(tag)" type="button" :disabled="reviewUnavailable"
                  :aria-label="`撤销「${attempt.target_name}」这条回复的「${tag}」反馈`" @click="giveFeedback(attempt, tag, true)">撤销</button>
              </span>
            </div>
            <p v-if="attempt.error" class="ar-warning" :class="{ 'privacy-blur': privacyMode }">{{ errorText(attempt.error) }}</p>
            <p v-if="attempt.review" class="ar-note">人工核对：{{ reviewLabels[attempt.review.conclusion] }}；旧批次不会重发。</p>
            <details v-if="!privacyMode || attempt.status !== 'awaiting_approval'">
              <summary>查看触发消息与提交证据</summary>
              <dl>
                <dt>模型</dt><dd>{{ attempt.model ? JSON.stringify(attempt.model) : '尚未调用模型' }}</dd>
                <dt>提交阶段</dt><dd>{{ submissionPhaseLabels[attempt.submission_phase] || attempt.submission_phase || '未记录提交阶段' }} · {{ attempt.submission_count }} 次提交</dd>
                <dt>回执证据</dt><dd data-testid="auto-reply-batch-evidence" :class="{ 'privacy-blur': privacyMode && !!attempt.evidence }">{{ attempt.evidence ? JSON.stringify(attempt.evidence) : attempt.segments?.length ? '无批次级回执，见下方分段回执。' : '尚无明确回执证据' }}</dd>
                <template v-if="attempt.segments?.length">
                  <dt>已记录的分段回执</dt>
                  <dd data-testid="auto-reply-segment-evidence">
                    <div v-for="(segment, index) in attempt.segments" :key="index">第 {{ index + 1 }} 段：{{ Object.hasOwn(submissionPhaseLabels, segment?.confirmation) ? submissionPhaseLabels[segment.confirmation] : '无法识别的分段回执' }}</div>
                  </dd>
                </template>
              </dl>
              <pre :class="{ 'privacy-blur': privacyMode }">{{ JSON.stringify(attempt.messages, null, 2) }}</pre>
            </details>
            <div v-if="attempt.status === 'needs_review'" class="ar-review">
              <p>请先在微信核对实际会话和正文。选择结论只结束或保留旧批，不会补发。</p>
              <p v-if="attempt.segments?.length" class="ar-note">分段回执不能证明整批已发出。若只发出了部分内容，或无法核实整批，请选「无法确定」。</p>
              <div class="ar-feedback"><button type="button" :disabled="reviewUnavailable" @click="review(attempt.id, 'sent')">已核对发出</button><button type="button" :disabled="reviewUnavailable" @click="review(attempt.id, 'not_sent')">已核对未发出</button><button type="button" :disabled="reviewUnavailable" @click="review(attempt.id, 'uncertain')">无法确定</button></div>
            </div>
          </li>
        </ol>
        <nav v-if="history" class="ar-pagination" aria-label="回复记录分页"><span>共 {{ history.total }} 条 · 第 {{ history.page }} 页</span><button type="button" :disabled="!!busy || historyLoading || history.page <= 1" @click="changePage(history.page - 1)">上一页</button><button type="button" :disabled="!!busy || historyLoading || history.page * history.page_size >= history.total" @click="changePage(history.page + 1)">下一页</button></nav>
      </section>
    </div>
    <AiChangeDialog ref="changeDialog" :privacy-mode="privacyMode" />
  </section>
</template>

<script setup>
import { appConfirm } from '~/composables/useAppDialog'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { useChatAccountsStore } from '~/stores/chatAccounts'
import { usePrivacyStore } from '~/stores/privacy'
import { useDesktopSuspended } from '~/composables/useDesktopSuspended'
import { useVisibilityPolling } from '~/composables/useVisibilityPolling'
import ReplyModelSelect from './chat/ReplyModelSelect.vue'
import ReplyGuidance from './chat/ReplyGuidance.vue'
import ReplyGroupMembers from './chat/ReplyGroupMembers.vue'
import ReplySessionSources from './chat/ReplySessionSources.vue'
import ReplySources from './chat/ReplySources.vue'
import UiSelect from './UiSelect.vue'
import AgentModelPicker from './chat/AgentModelPicker.vue'
import AiChangeDialog from './AiChangeDialog.vue'
import { approveReplies, replyTargets, reviewChange } from '~/lib/ai-routing'
import '~/assets/css/agent.css'

const emit = defineEmits(['configure'])
const changeDialog = ref(null), routing = ref(null)

const props = defineProps({ account: { type: String, default: undefined }, api: { type: Object, default: null }, notification: Object })
const suspended = useDesktopSuspended()
const showSources = ref(false)
const imageMode = { off: '不使用', ocr: '本机 OCR', vision: '视觉模型' }
const riskLabels = { commitment: '交易或承诺', privacy: '隐私风险', tone: '语气偏差', fact: '事实依据不足', intent: '意图不明', review_unavailable: '审查未完成', specialist_manual: '专员要求逐条人工确认', reevaluation: '重新评估后须本人确认' }
const tags = ['不像我', '太正式', '不该追问', '意思理解错了']
const { privacyMode } = storeToRefs(usePrivacyStore())
const accountStore = props.account === undefined ? useChatAccountsStore() : null
const account = computed(() => props.account === undefined ? accountStore.selectedAccount || '' : props.account)
const accountOptions = computed(() => accountStore?.accounts.map(value => ({ value, label: accountStore.accountInfoByName[value]?.displayName || value })) || [])
const api = props.api || useAiApi()
const form = ref(null), saved = ref(''), runtime = ref(null), profiles = ref([]), conversations = ref([])
const loading = ref(false), busy = ref(''), error = ref(''), notice = ref(''), refreshError = ref('')
const windows = ref([]), windowsChecked = ref(false), selectedWindow = ref(''), confirmed = ref(false), resumeConfirmed = ref({}), editingSessionId = ref('')
const groupRosters = ref({})
const sourceBusy = ref({})
const history = ref(null), historyLoading = ref(false), historyError = ref(''), historyNotice = ref(''), historySession = ref(''), historyStatus = ref(''), page = ref(1)
const approvalId = ref(''), reviewId = ref('')
const privateInbox = computed(() => privacyMode.value && !!props.notification?.inbox)
const refreshing = ref(null), mutationIssue = ref('')
const recordWritesBlocked = computed(() => !!busy.value || historyLoading.value || !!mutationIssue.value)
const reviewUnavailable = computed(() => recordWritesBlocked.value || !!historyError.value)
let epoch = 0, historyRequest = 0, statusRequest = 0, historyController
const stateLabels = { off: '未运行', starting: '启动中', running: '运行中', paused: '暂停', needs_review: '待核实' }
const attemptLabels = { waiting_confirmation: '等待确认', collecting: '收集中', generating: '生成中', awaiting_approval: '待人工审批', pending: '待发送', submitting: '提交中', completed: '已完成', cancelled: '已取消', failed: '提交前失败', interrupted: '已中断', needs_review: '待核实' }
const deletableStatuses = new Set(['completed', 'cancelled', 'failed', 'interrupted'])
const submissionPhaseLabels = {
  intent_persisted: '提交意图已保存',
  local_queued: '本地已入队',
  server_accepted: '服务端已受理',
  local_outgoing_observed: '本地已观测发出',
  needs_review: '结果待核实',
  outcome_unknown: '结果待核实',
}
const reviewLabels = { sent: '已发出', not_sent: '未发出', uncertain: '无法确定' }
const triggerOptions = [{ value: 'mentions', label: '仅 @ 我' }, { value: 'members', label: '仅指定成员' }, { value: 'all', label: '全部新消息' }]
const errorText = value => typeof value === 'string' ? value : `${value.code}：${value.detail}`
const query = (path, current = account.value) => `/auto-reply/${path}?account=${encodeURIComponent(current)}`
const owned = (stamp, current) => stamp === epoch && current === account.value
const sanitizeSessionLabel = (targetName, sessionId) => {
  const cleaned = String(targetName ?? '').replace(/[\r\n\0]+/g, ' ').trim()
  if (cleaned) return cleaned
  const convName = String(conversations.value.find(item => item.username === sessionId)?.name || '').replace(/[\r\n\0]+/g, ' ').trim()
  return convName || String(sessionId || '').trim()
}
const defaultFollowWindow = { wait_hours: 6, start: '09:00', end: '22:00' }
const isDefaultFollowWindow = value => !!value && typeof value === 'object'
  && Object.keys(value).length === 3
  && value.wait_hours === defaultFollowWindow.wait_hours
  && value.start === defaultFollowWindow.start
  && value.end === defaultFollowWindow.end
const normalizeAssist = assist => {
  const copy = JSON.parse(JSON.stringify(assist))
  if ('follow_window' in copy) {
    if (isDefaultFollowWindow(copy.follow_window)) delete copy.follow_window
    else if (copy.follow_window && typeof copy.follow_window === 'object') {
      const { wait_hours, start, end, ...rest } = copy.follow_window
      copy.follow_window = { wait_hours, start, end, ...rest }
    }
  }
  return copy
}
const configPayload = value => ({ account: value.account, version: value.version, profile_id: value.profile_id, profile_revision: value.profile_revision, model_id: value.model_id,
  system_prompt: value.system_prompt, reasoning_effort: value.reasoning_effort ?? null, thinking_mode: value.thinking_mode ?? null,
  thinking_budget: value.thinking_budget ?? null, sessions: value.sessions.map(({ session_id, target_name, enabled, group_trigger, group_members, reuse_summary, assist }) => ({
    session_id,
    target_name: sanitizeSessionLabel(target_name, session_id),
    enabled,
    group_trigger,
    ...(group_trigger === 'members' && { group_members: [...group_members] }),
    ...(reuse_summary && { reuse_summary }),
    ...(assist && { assist: normalizeAssist(assist) }),
  })) })
const checkedConfig = (value, current) => {
  if (value?.account !== current || !Number.isInteger(value.version) || !Array.isArray(value.sessions)) throw new Error('自动回复配置响应与当前账号不符或格式无效')
  for (const session of value.sessions) {
    if ('reuse_summary' in session && typeof session.reuse_summary !== 'boolean') throw new Error('摘要复用配置损坏')
    if (session.assist && 'follow_window' in session.assist && (!session.assist.follow_window || windowIssue(session.assist.follow_window))) {
      throw new Error('联系人跟进时段配置损坏，请核对设置。')
    }
    if (session.group_trigger === 'members' && (!Array.isArray(session.group_members) || !session.group_members.length)) {
      throw new Error('指定成员名单缺失，请核对群聊设置。')
    }
  }
  return configPayload(value)
}
const checkedStatus = (value, current) => {
  if (value?.account !== current || !Object.hasOwn(stateLabels, value.state) || !Array.isArray(value.sessions)) throw new Error('自动回复状态响应与当前账号不符或格式无效')
  return value
}
const checkedHistory = (value, current) => {
  if (!Array.isArray(value?.items) || !Number.isInteger(value.total) || !Number.isInteger(value.page) || !Number.isInteger(value.page_size)) throw new Error('自动回复记录响应格式无效')
  if (approvalId.value && value.items.some(item => item.id !== approvalId.value || item.status !== 'awaiting_approval'
      || (currentNotice.value?.inbox && item.draft_digest !== currentNotice.value.draft_digest))) {
    throw new Error('审批记录与本次提醒不一致')
  }
  if (reviewId.value && value.items.some(item => item.id !== reviewId.value || item.status !== 'needs_review')) {
    throw new Error('发送记录与本次核对目标不一致')
  }
  if (value.items.some(item => item.account !== current)) throw new Error('自动回复记录响应包含其他账号的数据，已停止展示')
  if (value.items.some(item => (item.status === 'awaiting_approval' && ((!item.assisted && !item.reevaluation_of) || !item.draft ||
        !Array.isArray(item.messages) || item.messages.some(msg => typeof msg.text !== 'string') ||
        !/^[a-f0-9]{64}$/.test(item.draft_digest) || item.submission_count !== 0 || !item.draft_review?.issues?.length)) ||
      (item.draft_review && (!Array.isArray(item.draft_review.issues) || item.draft_review.issues.some(key => !Object.hasOwn(riskLabels, key)))))) {
    throw new Error('草稿或审查回执格式无效')
  }
  return value
}
const dirty = computed(() => !!form.value && JSON.stringify(configPayload(form.value)) !== saved.value)
const savedSessions = computed(() => new Map((saved.value ? JSON.parse(saved.value).sessions : []).map(session => [session.session_id, session])))
const modelChoice = computed({ get: () => !form.value.profile_id ? routing.value?.effective.auto_reply || {} : ({ profile_id: form.value.profile_id, model_id: form.value.model_id, reasoning_effort: form.value.reasoning_effort, thinking_mode: form.value.thinking_mode, thinking_budget: form.value.thinking_budget }),
  set: choice => { form.value.profile_revision = choice.revision ?? null; for (const key of ['profile_id', 'model_id', 'reasoning_effort', 'thinking_mode', 'thinking_budget']) form.value[key] = choice[key] ?? (key.endsWith('_id') ? '' : null) } })
const scopeOptions = computed(() => {
  const options = new Map(conversations.value.map(item => [item.username, { value: item.username, label: item.name || item.username, description: item.username.endsWith('@chatroom') ? '群聊' : '私聊' }]))
  for (const session of form.value?.sessions || []) {
    if (!options.has(session.session_id)) options.set(session.session_id, { value: session.session_id, label: session.target_name || session.session_id, description: '已保存的会话' })
  }
  return [...options.values()]
})
const selectedSessionIds = computed({
  get: () => form.value.sessions.filter(session => session.enabled).map(session => session.session_id),
  set: ids => {
    const selected = new Set(ids), existing = new Set(form.value.sessions.map(session => session.session_id))
    for (const session of form.value.sessions) {
      session.enabled = selected.has(session.session_id)
      const { assist } = session
      if (!session.enabled && session.group_trigger === 'members' && (!session.group_members.length || (membersChanged(session) && missingMembers(session).length))) {
        const previous = savedSessions.value.get(session.session_id)
        session.group_trigger = previous ? previous.group_trigger : 'mentions'
        if (previous?.group_members) session.group_members = [...previous.group_members]
        else delete session.group_members
        notice.value = '已撤销移出范围群聊中未填完整的成员设置。'
      }
      if (!session.enabled && assist && ((assist.follow_window && windowIssue(assist.follow_window)) ||
          (!assist.reviewer && !routing.value?.effective['auto_reply.review']) ||
          (assist.sources.images === 'vision' && !assist.sources.vision && routing.value?.errors['auto_reply.vision']))) {
        // A half-filled editor must never prevent stopping a running account.
        const previous = savedSessions.value.get(session.session_id)?.assist
        if (previous) session.assist = structuredClone(previous)
        else delete session.assist
        notice.value = '已撤销移出范围会话中未填完整的拟人回复设置。'
      }
    }
    for (const id of selected) {
      if (existing.has(id)) continue
      const item = conversations.value.find(item => item.username === id)
      form.value.sessions.push({ session_id: id, target_name: sanitizeSessionLabel(item?.name, id), enabled: true, group_trigger: 'mentions' })
    }
  },
})
const scopeSummary = computed(() => {
  const groups = selectedSessionIds.value.filter(id => id.endsWith('@chatroom')).length
  return selectedSessionIds.value.length ? `已选 ${groups} 个群聊、${selectedSessionIds.value.length - groups} 个私聊` : ''
})
const editingSession = computed(() => form.value?.sessions.find(session => session.session_id === editingSessionId.value))
function changeTrigger(value) {
  const session = editingSession.value
  if (session.group_trigger === value) return
  session.group_trigger = value
  if (value === 'members') session.group_members = []
  else delete session.group_members
}
function setGroupRoster({ account: rosterAccount, room, members }) {
  if (rosterAccount !== account.value || !room) return
  if (Array.isArray(members)) groupRosters.value = { ...groupRosters.value, [room]: new Set(members) }
  else if (room in groupRosters.value) {
    const next = { ...groupRosters.value }
    delete next[room]
    groupRosters.value = next
  }
}
const missingMembers = session => {
  if (session.group_trigger !== 'members') return []
  const roster = groupRosters.value[session.session_id]
  if (!roster) return []
  return (session.group_members || []).filter(id => !roster.has(id))
}
const membersChanged = session => {
  const previous = savedSessions.value.get(session.session_id)?.group_members
  const current = session.group_members || []
  if (!Array.isArray(previous)) return true
  return JSON.stringify([...previous].sort()) !== JSON.stringify([...current].sort())
}
const followWindow = computed(() => editingSession.value.assist.follow_window ?? { ...defaultFollowWindow })
const nextFollowup = computed(() => sessionState(editingSessionId.value)?.next_followup)
function toggleFollowup(enabled) {
  const { assist, session_id } = editingSession.value
  assist.follow_up = enabled
  if (!enabled && windowIssue(followWindow.value)) {
    const savedWindow = savedSessions.value.get(session_id)?.assist?.follow_window
    if (savedWindow) assist.follow_window = savedWindow
    else delete assist.follow_window
    notice.value = '已撤销未填完整的跟进时段，保留原设置。'
  }
}
function changeWindow(field, value) {
  const next = { ...followWindow.value, [field]: value }
  if (isDefaultFollowWindow(next)) delete editingSession.value.assist.follow_window
  else editingSession.value.assist.follow_window = next
}
function windowIssue({ wait_hours, start, end }) {
  if (!Number.isSafeInteger(wait_hours) || wait_hours < 6) return '最短等待须为至少 6 小时的整数。'
  if (![start, end].every(t => /^[0-2]\d:[0-5]\d$/.test(t))) return '请填写有效的开始时间和结束时间。'
  if (start < '09:00' || end > '22:00') return '跟进时段不能超出 09:00 至 22:00。'
  if (start >= end) return '开始时间必须早于结束时间。'
  return ''
}
function toggleAssist(enabled) {
  showSources.value = false
  if (!enabled) delete editingSession.value.assist
  else editingSession.value.assist = {
    reviewer: null, use_memory: false, follow_up: false,
    sources: { images: 'off', vision: null, moments: false, sessions: [] }
  }
}
const sessionState = id => runtime.value?.sessions.find(session => session.session_id === id)
const isSessionEnabled = id => !!savedSessions.value.get(id)?.enabled
const sessionOptions = computed(() => form.value.sessions.map(session => ({ value: session.session_id, label: sessionName(session), description: sessionLabel(session) })))
const pausedSessions = computed(() => runtime.value?.sessions.filter(session => session.status === 'paused') || [])
const reviewSessions = computed(() => runtime.value?.sessions.filter(session => session.status === 'needs_review') || [])
const attentionCount = computed(() => pausedSessions.value.length + reviewSessions.value.length)
const attentionWarning = computed(() => {
  const paused = pausedSessions.value.length
  const review = reviewSessions.value.length
  if (!paused && !review && runtime.value?.state !== 'needs_review') return ''
  if (paused && review) {
    return `有 ${paused} 个会话已暂停、${review} 个会话结果待核实（needs_review），请在“单独调整会话”或下方回复记录中处理。保存范围不会解除这些状态。`
  }
  if (review || runtime.value?.state === 'needs_review') {
    return review
      ? `有 ${review} 个会话结果待核实（needs_review），请在下方回复记录中完成人工核对后再恢复会话。保存范围不会解除这些状态。`
      : '存在结果待核实（needs_review）状态，请在下方回复记录中完成人工核对后再恢复会话。保存范围不会解除这些状态。'
  }
  return `有 ${paused} 个会话已暂停，请在下方回复记录或“单独调整会话”中处理。保存范围不会解除这些状态。`
})
const blockedSelectedSessions = computed(() => selectedSessionIds.value.filter(id => ['paused', 'needs_review'].includes(sessionState(id)?.status)))
const allSelectedBlocked = computed(() => selectedSessionIds.value.length > 0 && blockedSelectedSessions.value.length === selectedSessionIds.value.length)
const needsStart = computed(() => !!runtime.value && !!selectedSessionIds.value.length && ['off', 'paused'].includes(runtime.value.state))
const applyReason = computed(() => {
  if (!form.value || !runtime.value) return '请先加载配置。'
  for (const session of form.value.sessions) {
    if (session.group_trigger === 'members') {
      if (!session.group_members.length) return '请至少选择一位群成员。'
      if (missingMembers(session).length && (session.enabled || membersChanged(session))) {
        return '存在已不在当前群名单的指定成员，请先移除后再保存。'
      }
    }
    const issue = session.assist?.follow_window && windowIssue(session.assist.follow_window)
    if (issue) return issue
  }
  if (!selectedSessionIds.value.length) return ''
  if (mutationIssue.value) return '请先刷新状态，核对上次操作结果。'
  if (runtime.value.active_account && runtime.value.active_account !== account.value) return '请先停止其他账号的自动回复。'
  const settings = { profiles: profiles.value, routing: routing.value }
  try {
    replyTargets(settings, form.value, 'auto_reply')
    if (form.value.sessions.some(s => s.enabled && s.assist?.follow_up)) replyTargets(settings, form.value, 'followup')
  } catch (failure) { return failure.message }
  if (runtime.value.state === 'starting') return '正在启动，请稍后应用修改。'
  if (needsStart.value && allSelectedBlocked.value) {
    if (dirty.value) return ''
    const hasReview = blockedSelectedSessions.value.some(id => sessionState(id)?.status === 'needs_review')
    return hasReview
      ? '当前所选会话存在结果待核实（needs_review）记录，请先在下方回复记录中完成人工核对并恢复会话，再开启自动回复。'
      : '当前所选会话均处于暂停状态，请先在下方回复记录或“单独调整会话”中恢复至少一个会话，再检测原生绑定并开启自动回复。'
  }
  if (needsStart.value && !selectedWindow.value) return '请检测并选择微信原生进程绑定。'
  if (needsStart.value && !confirmed.value) return '应用前需要确认当前微信原生账号绑定。'
  return ''
})
const canApply = computed(() => !busy.value && !applyReason.value && (dirty.value || needsStart.value || (!selectedSessionIds.value.length && runtime.value.state !== 'off')))
const selectedBinding = computed(() => windows.value.find(window => String(window.hwnd) === selectedWindow.value) || null)
const windowOptions = computed(() => windows.value.map(window => {
  const parts = [`微信进程 ${window.pid}`, `句柄 ${window.hwnd}`]
  if (window.wechat_version) parts.push(`v${window.wechat_version}`)
  if (window.native_account_id) parts.push(`原生账号 ${window.native_account_id}`)
  return { value: String(window.hwnd), label: parts.join(' · ') }
}))
const historySessionOptions = computed(() => [{ value: '', label: '全部会话' }, ...(form.value?.sessions || []).map(session => ({ value: session.session_id, label: sessionName(session) }))])
const historyStatusOptions = [{ value: '', label: '全部状态' }, ...Object.entries(attemptLabels).map(([value, label]) => ({ value, label }))]
const sessionName = session => conversations.value.find(item => item.username === session.session_id)?.name || session.target_name || session.session_id
const catchups = computed(() => runtime.value?.sessions.filter(row => (row.catchup?.pending || row.catchup?.count > 0) &&
  (!historySession.value || row.session_id === historySession.value)) || [])
let confirmingAction = false
const recheck = async (row, resetBaseline = false) => {
  if (busy.value || confirmingAction || reviewUnavailable.value || dirty.value || privacyMode.value
    || runtime.value?.state === 'starting'
    || row.status === 'needs_review' || !row.catchup?.pending || (!resetBaseline && row.catchup?.reset_only)
    || !isSessionEnabled(row.session_id)) return
  const stamp = epoch, current = account.value
  confirmingAction = true
  let confirmed = false
  try {
    const prompt = resetBaseline
      ? `确认已在微信中自行核对「${sessionName(row)}」的消息，且当前微信仍登录「${current}」？将放弃上次确认断点并从最新消息重新开始监听，不会补回或重发旧消息。`
      : `确认当前微信仍登录「${current}」，重新核对「${sessionName(row)}」的消息？补齐后将按最新对话恢复该会话。`
    confirmed = await appConfirm(prompt)
  } finally {
    confirmingAction = false
  }
  const latest = sessionState(row.session_id)
  if (!confirmed || !owned(stamp, current) || reviewUnavailable.value || dirty.value || privacyMode.value
    || runtime.value?.state === 'starting'
    || latest?.status !== 'paused' || !latest?.catchup?.pending || (!resetBaseline && latest?.catchup?.reset_only)
    || !isSessionEnabled(row.session_id)) return
  return mutate('resume', {
    account: current,
    session_id: row.session_id,
    confirmed: true,
    ...(resetBaseline && { reset_baseline: true }),
  })
}
const sessionLabel = session => {
  const state = sessionState(session.session_id)?.status
  const enabled = !!savedSessions.value.get(session.session_id)?.enabled
  let label
  if (state === 'needs_review') label = '待核实'
  else if (!enabled) label = state === 'paused' ? '未参与·暂停' : '未参与'
  else if (state === 'paused') label = '暂停'
  else if (runtime.value.state === 'off') label = '已选·未运行'
  else if (runtime.value.state !== 'running') label = stateLabels[runtime.value.state]
  else label = state === 'off' || !state ? '未运行' : stateLabels[state]
  if (session.enabled !== enabled) label += session.enabled ? '·待保存加入' : '·待保存取消'
  return label
}
const formatDate = value => new Date(value * 1000).toLocaleString('zh-CN', { hour12: false })
const attemptLabel = attempt => {
  if (attempt.status === 'needs_review') return '结果待核实（needs_review）'
  if (attempt.review?.conclusion === 'sent') return '人工核对已发出'
  if (attempt.review?.conclusion === 'not_sent') return '人工核对未发出'
  if (attempt.interrupted || attempt.evidence?.interrupted) {
    const count = attempt.segments?.length
    const total = attempt.evidence?.total_segments
    return count && count === attempt.evidence?.sent_count && Number.isInteger(total) && count < total
      ? `已中断，已确认 ${count}/${total} 段` : '已中断，请逐段核对'
  }
  if (attempt.evidence?.status && attempt.submission_phase && attempt.evidence.status !== attempt.submission_phase) {
    return '回执不一致，请核对'
  }
  const phase = attempt.evidence?.status || attempt.submission_phase
  if (phase === 'local_outgoing_observed') return '本地已观测发出'
  if (phase === 'server_accepted') return '服务端已受理'
  if (phase === 'local_queued') return '本地已入队'
  return attemptLabels[attempt.status] || attempt.status
}
const historyPath = current => {
  const params = new URLSearchParams({ account: current, page: page.value, page_size: 5 })
  if (historySession.value) params.set('session_id', historySession.value)
  if (historyStatus.value) params.set('status', historyStatus.value)
  if (approvalId.value) params.set('approval_id', approvalId.value)
  if (approvalId.value && currentNotice.value?.inbox) params.set('draft_digest', currentNotice.value.draft_digest)
  if (reviewId.value) params.set('review_id', reviewId.value)
  return '/auto-reply/history?' + params
}

async function load() {
  const stamp = ++epoch, current = account.value
  historyController?.abort()
  historyRequest++; statusRequest++; refreshing.value = null; mutationIssue.value = ''
  historyLoading.value = false; historyError.value = ''
  form.value = null; runtime.value = null; history.value = null; busy.value = ''; error.value = ''; notice.value = ''; refreshError.value = ''; historyNotice.value = ''
  windows.value = []; windowsChecked.value = false; selectedWindow.value = ''; confirmed.value = false; resumeConfirmed.value = {}; editingSessionId.value = ''; groupRosters.value = {}; sourceBusy.value = {}
  page.value = 1; historySession.value = ''; historyStatus.value = ''; approvalId.value = ''; reviewId.value = ''; loading.value = !!current
  if (!current || suspended.value) { loading.value = false; return }
  focusNotice()
  void loadHistory()
  try {
    const [configuration, settings, chats] = await Promise.all([
      api.request(query('config', current)), api.request('/settings'),
      api.request(`/conversations?account=${encodeURIComponent(current)}`), refreshStatus(stamp, current),
    ])
    if (!owned(stamp, current)) return
    const next = checkedConfig(configuration, current)
    if (!Array.isArray(settings?.profiles) || !Array.isArray(chats)) throw new Error('模型服务或会话名单响应格式无效')
    form.value = next; saved.value = JSON.stringify(next); profiles.value = settings.profiles; routing.value = settings.routing; conversations.value = chats
  } catch (failure) { if (owned(stamp, current)) error.value = failure.message }
  finally { if (owned(stamp, current)) loading.value = false }
}

async function refreshProfiles() {
  const stamp = epoch, current = account.value
  try {
    const value = await api.request('/settings')
    if (!owned(stamp, current)) return
    if (!Array.isArray(value?.profiles)) throw new Error('模型服务响应格式无效')
    profiles.value = value.profiles
    routing.value = value.routing
  } catch (failure) { if (owned(stamp, current)) error.value = failure.message }
}

async function refreshStatus(stamp = epoch, current = account.value) {
  const requestId = ++statusRequest
  const currentRead = () => owned(stamp, current) && requestId === statusRequest
  try {
    const value = await api.request(query('status', current))
    if (!currentRead()) return false
    runtime.value = checkedStatus(value, current)
    return true
  } catch (failure) {
    if (currentRead()) throw failure
    return false
  }
}
async function loadHistory() {
  const stamp = epoch, current = account.value, requestId = ++historyRequest
  historyController?.abort()
  if (privateInbox.value || suspended.value) { history.value = null; historyLoading.value = false; return }
  historyController = new AbortController()
  const options = { signal: historyController.signal, retry: 0 }
  historyLoading.value = true
  try {
    let value = await api.request(historyPath(current), options)
    if (!owned(stamp, current) || requestId !== historyRequest) return
    let next = checkedHistory(value, current)
    const lastPage = Math.max(1, Math.ceil(next.total / next.page_size))
    if (next.page > lastPage) {
      page.value = lastPage
      value = await api.request(historyPath(current), options)
      if (!owned(stamp, current) || requestId !== historyRequest) return
      next = checkedHistory(value, current)
    }
    history.value = next; historyError.value = ''
    return true
  } catch (failure) {
    if (owned(stamp, current) && requestId === historyRequest) {
      if (approvalId.value || reviewId.value) history.value = null
      historyError.value = failure.message
    }
  }
  finally { if (owned(stamp, current) && requestId === historyRequest) historyLoading.value = false }
}
async function refresh(manual = true) {
  if (!form.value || refreshing.value || busy.value || (!manual && mutationIssue.value)) return
  const stamp = epoch, current = account.value
  const run = Symbol(), reconcile = manual && !!mutationIssue.value
  refreshing.value = run; refreshError.value = ''
  const historyRead = reconcile || (!historyLoading.value && (manual || !historyError.value)) ? loadHistory() : null
  try {
    const statusRead = await refreshStatus(stamp, current)
    if (reconcile && statusRead && await historyRead && owned(stamp, current) && refreshing.value === run) mutationIssue.value = ''
  }
  catch (failure) { if (owned(stamp, current) && refreshing.value === run) refreshError.value = failure.message }
  finally { if (refreshing.value === run) refreshing.value = null }
}
async function applySettings() {
  if (!canApply.value || confirmingAction) return
  const stamp = epoch, current = account.value
  const target = reception.value
  const receiving = target && selectedSessionIds.value.includes(target.session_id)
  if (receiving) {
    if (privacyMode.value) return
    confirmingAction = true
    let confirmed = false
    try {
      confirmed = await appConfirm('确认从「' + current + '」为「' + target.session_id +
        '」开启自动接待？本次应用的完整回复范围：\n' + selectedSessionIds.value.join('、'))
    } finally {
      confirmingAction = false
    }
    if (!confirmed) return
  }
  if (!owned(stamp, current) || !canApply.value || (receiving && (privacyMode.value || reception.value !== target))) return
  const shouldStart = needsStart.value && !allSelectedBlocked.value
  const shouldStop = !selectedSessionIds.value.length && runtime.value.state !== 'off'
  const binding = shouldStart ? { ...windows.value.find(window => String(window.hwnd) === selectedWindow.value) } : null
  let stopped = false
  busy.value = 'apply'; error.value = ''; notice.value = ''
  try {
    if (selectedSessionIds.value.length && !await approveReplies(api.request,
      { profiles: profiles.value, routing: routing.value }, form.value, () => owned(stamp, current))) return
    if (receiving) {
      if (!owned(stamp, current) || privacyMode.value || reception.value !== target) return
      const result = await api.request('/referrals/reception', { method: 'POST', retry: 0, body: {
        account: current, id: target.reply_id, revision: target.revision, username: target.session_id, confirmed: true,
      } })
      if (!owned(stamp, current) || privacyMode.value || reception.value !== target) return
      if (result?.account !== current || result.id !== target.reply_id || result.revision !== target.revision ||
          result.username !== target.session_id) throw new Error('新好友接待核对结果与所选联系人不符')
    }
    if (shouldStop) {
      const state = await api.request('/auto-reply/stop', { method: 'POST', body: { account: current }, retry: 0 })
      if (!owned(stamp, current)) return
      runtime.value = checkedStatus(state, current); stopped = true
    }
    if (dirty.value) {
      let body = configPayload(form.value)
      if (body.sessions.some(s => s.enabled && savedSessions.value.get(s.session_id)?.enabled)) {
        body = await reviewChange(api.request, '/auto-reply/config', body,
          rows => changeDialog.value.ask(rows), () => owned(stamp, current))
        if (!body) return
      }
      const value = await api.request('/auto-reply/config', { method: 'PUT', body, retry: 0 })
      if (!owned(stamp, current)) return
      form.value = checkedConfig(value, current); saved.value = JSON.stringify(form.value)
    }
    if (shouldStart) {
      const state = await api.request('/auto-reply/start', { method: 'POST', body: { account: current, binding, confirmed: true }, retry: 0 })
      if (!owned(stamp, current)) return
      runtime.value = checkedStatus(state, current)
    }
    confirmed.value = false
    await refreshStatus(stamp, current)
    if (owned(stamp, current)) {
      notice.value = needsStart.value && !shouldStart
        ? (allSelectedBlocked.value
          ? '配置已保存；当前所选会话仍处于暂停或待核实状态，请先完成处理后再检测绑定并开启自动回复。'
          : '配置已保存；请检测原生绑定并确认后点击「保存并应用」开启自动回复。')
        : `设置已应用；当前状态：${stateLabels[runtime.value.state]}。`
    }
  } catch (failure) {
    if (!owned(stamp, current)) return
    error.value = `${stopped ? '回复已停止，但设置未能应用：' : '应用未完成：'}${failure.message}`
    confirmed.value = false
    // 配置可能已持久化，而后续基线或启动失败。读取事实，不回滚、不重试提交。
    try {
      const [configuration, state] = await Promise.all([api.request(query('config', current)), api.request(query('status', current))])
      if (!owned(stamp, current)) return
      const next = checkedConfig(configuration, current), nextState = checkedStatus(state, current)
      form.value = next; saved.value = JSON.stringify(next); runtime.value = nextState
    } catch (readFailure) {
      if (owned(stamp, current)) {
        error.value += `；无法核对当前状态：${readFailure.message}。请重新加载。`
        form.value = null; runtime.value = null; saved.value = ''
      }
    }
  } finally { if (owned(stamp, current)) busy.value = '' }
}
async function findWindows() {
  if (busy.value) return
  const stamp = epoch, current = account.value
  busy.value = 'windows'; error.value = ''; selectedWindow.value = ''; confirmed.value = false
  try {
    const value = await api.request(query('windows', current), { retry: 0 })
    if (!owned(stamp, current)) return
    if (!Array.isArray(value?.windows)) throw new Error('微信原生进程绑定列表响应格式无效')
    windows.value = value.windows; windowsChecked.value = true
  } catch (failure) { if (owned(stamp, current)) error.value = failure.message }
  finally { if (owned(stamp, current)) busy.value = '' }
}
async function mutate(kind, body) {
  if (busy.value || mutationIssue.value) return
  const stamp = epoch, current = account.value
  busy.value = kind; error.value = ''; notice.value = ''; historyNotice.value = ''
  statusRequest++; refreshing.value = null
  confirmed.value = false; resumeConfirmed.value = {}
  try {
    const state = await api.request(`/auto-reply/${kind}`, { method: 'POST', body, retry: 0 })
    if (!owned(stamp, current)) return
    if (kind === 'reevaluate') {
      if (state?.receipt?.id !== body.attempt_id || state.receipt.account !== current || !state.receipt.reevaluation_id) {
        throw new Error('重新评估记录与当前账号或原回复不匹配')
      }
      notice.value = '已创建关联任务。新草稿需单独审批。'
    }
    if (kind === 'approval' || kind === 'feedback') {
      if (state?.receipt?.id !== body.attempt_id || state.receipt.account !== current ||
          (kind === 'approval' ? state.receipt.decision !== body.decision :
            !Array.isArray(state.receipt.feedback) || state.receipt.feedback.includes(body.tag) === !!body.undo)) {
        throw new Error('操作回执与当前账号或回复不匹配，请刷新核对')
      }
      notice.value = kind === 'feedback' ? (body.undo ? `已撤销这条回复的「${body.tag}」反馈。` : '已记录该联系人的反馈。') : body.decision === 'approve'
        ? '已批准，请以实际发送回执为准。' : '草稿已驳回。'
    }
    runtime.value = checkedStatus(state, current)
    if (kind === 'resume') {
      notice.value = runtime.value.state === 'running'
        ? '会话已恢复。'
        : allSelectedBlocked.value
          ? '会话暂停已解除；所选会话中仍有其他暂停或待核实项，请全部处理后再检测原生绑定并点击「保存并应用」。'
          : '会话暂停已解除；当前自动回复仍未运行，请检测并选择微信原生进程绑定、勾选确认后点击「保存并应用」开启。'
    }
    refreshError.value = ''
    await loadHistory()
  } catch (failure) { if (owned(stamp, current)) mutationIssue.value = `详情：${String(failure?.message ?? failure)}` }
  finally { if (owned(stamp, current)) busy.value = '' }
}
const review = (attemptId, conclusion) => {
  if (reviewUnavailable.value || !history.value?.items.some(attempt => attempt.id === attemptId && attempt.status === 'needs_review')) return
  return mutate('review', { account: account.value, attempt_id: attemptId, conclusion })
}
function setSourceBusy(attemptId, active) {
  const next = { ...sourceBusy.value }
  if (active) next[attemptId] = true
  else delete next[attemptId]
  sourceBusy.value = next
}
const decide = async (attempt, decision) => {
  if (reviewUnavailable.value || sourceBusy.value[attempt.id] || privacyMode.value || attempt.status !== 'awaiting_approval' || confirmingAction) return
  const stamp = epoch, current = account.value
  if (decision === 'approve') {
    confirmingAction = true
    let confirmed = false
    try {
      confirmed = await appConfirm('确认向「' + attempt.target_name + '」（' + attempt.session_id + '）发送这条草稿？\n\n' + attempt.draft)
    } finally {
      confirmingAction = false
    }
    if (!confirmed) return
  }
  if (!owned(stamp, current) || reviewUnavailable.value || sourceBusy.value[attempt.id] || privacyMode.value) return
  return mutate('approval', { account: current, attempt_id: attempt.id, session_id: attempt.session_id,
    draft_digest: attempt.draft_digest, decision })
}
const giveFeedback = (attempt, tag, undo = false) => {
  if (reviewUnavailable.value || privacyMode.value || attempt.status !== 'completed') return
  return mutate('feedback', { account: account.value, attempt_id: attempt.id, session_id: attempt.session_id, tag, ...(undo && { undo }) })
}
async function deleteHistory(attemptId) {
  if (recordWritesBlocked.value || confirmingAction) return
  const all = attemptId === undefined
  const confirmation = all
    ? '一键删除当前账号所有会话、所有分页中可删除的回复记录？此操作不受当前筛选影响，正在处理和待核对的记录会保留。仅从本程序的回复历史中移除，不会删除或撤回微信消息。'
    : '删除这条回复记录？仅从本程序的回复历史中移除，不会删除或撤回微信消息。'
  const stamp = epoch, current = account.value
  confirmingAction = true
  let confirmed = false
  try {
    confirmed = await appConfirm(confirmation)
  } finally {
    confirmingAction = false
  }
  if (!confirmed) return
  if (!owned(stamp, current) || recordWritesBlocked.value) return
  busy.value = all ? 'delete-all-history' : 'delete-history'; historyError.value = ''; historyNotice.value = ''
  try {
    const value = await api.request(query(all ? 'history' : `history/${encodeURIComponent(attemptId)}`, current), { method: 'DELETE', retry: 0 })
    if (!owned(stamp, current)) return
    if (all) {
      if (value?.account !== current || !Number.isInteger(value.deleted_count) || value.deleted_count < 0) throw new Error('批量删除回复记录的响应与当前账号不符或数量无效')
      historyNotice.value = value.deleted_count ? `已删除 ${value.deleted_count} 条回复记录。` : '当前账号没有可删除的回复记录。'
      page.value = 1
    } else if (value?.account !== current || value.id !== attemptId || value.deleted !== true) throw new Error('删除回复记录的响应与当前账号或记录不符')
    history.value = null
    await loadHistory()
  } catch (failure) { if (owned(stamp, current)) historyError.value = failure.message }
  finally { if (owned(stamp, current)) busy.value = '' }
}
const resume = async (sessionId, resetBaseline = false) => {
  const initial = sessionState(sessionId)
  if (busy.value || confirmingAction || !resumeConfirmed.value[sessionId] || dirty.value || !!mutationIssue.value
    || runtime.value?.state === 'starting'
    || !isSessionEnabled(sessionId) || initial?.status !== 'paused' || initial?.error?.code === 'paused'
    || (resetBaseline ? !initial?.catchup?.pending : (initial?.catchup?.pending && initial?.catchup?.reset_only))) return
  const stamp = epoch, current = account.value
  if (resetBaseline) {
    if (privacyMode.value) return
    const session = form.value?.sessions.find(item => item.session_id === sessionId)
    confirmingAction = true
    let confirmed = false
    try {
      confirmed = await appConfirm(`确认已在微信中自行核对「${session ? sessionName(session) : sessionId}」的消息，且当前微信仍登录「${current}」？将放弃上次确认断点并从最新消息重新开始监听，不会补回或重发旧消息。`)
    } finally {
      confirmingAction = false
    }
    const latest = sessionState(sessionId)
    if (!confirmed || !owned(stamp, current) || busy.value || dirty.value || !!mutationIssue.value || privacyMode.value
      || runtime.value?.state === 'starting'
      || !resumeConfirmed.value[sessionId] || !isSessionEnabled(sessionId)
      || latest?.status !== 'paused' || latest?.error?.code === 'paused' || !latest?.catchup?.pending) return
  }
  return mutate('resume', {
    account: current,
    session_id: sessionId,
    confirmed: true,
    ...(resetBaseline && { reset_baseline: true }),
  })
}
const changePage = next => { page.value = next; loadHistory() }
watch([historySession, historyStatus, approvalId, reviewId, privateInbox], () => {
  page.value = 1
  if (form.value) loadHistory()
})
watch(selectedWindow, () => { confirmed.value = false })
const currentNotice = computed(() => !suspended.value && props.notification?.account === account.value ? props.notification : null)
const reception = computed(() => currentNotice.value?.reply_stage === 'reception' ? currentNotice.value : null)
const pausedTarget = computed(() => currentNotice.value?.reply_stage === 'paused' && currentNotice.value.inbox ? currentNotice.value.session_id : '')
const noticeStatus = computed(() => ({ approval: 'awaiting_approval', needs_review: 'needs_review' })[currentNotice.value?.reply_stage] || '')
const noticeHistory = computed(() => Boolean(noticeStatus.value && form.value && runtime.value))
function clearNoticeFilter() {
  approvalId.value = ''
  reviewId.value = ''
  historySession.value = ''
  historyStatus.value = ''
}
function focusNotice() {
  const next = noticeStatus.value === 'awaiting_approval' ? currentNotice.value.reply_id : ''
  const review = noticeStatus.value === 'needs_review' && currentNotice.value.inbox ? currentNotice.value.reply_id : ''
  if (approvalId.value !== next || reviewId.value !== review) {
    historyRequest++
    history.value = null
    approvalId.value = next
    reviewId.value = review
  }
  if (!currentNotice.value) return
  if (pausedTarget.value) editingSessionId.value = pausedTarget.value
  page.value = 1
  historySession.value = currentNotice.value.inbox ? currentNotice.value.session_id : ''
  historyStatus.value = noticeStatus.value
}
watch(() => props.notification, focusNotice)
// Let the filter watcher start its read before the status refresh checks historyLoading.
watch(() => props.notification, () => {
  if (currentNotice.value && form.value) refresh(false)
}, { flush: 'post' })
watch(editingSessionId, () => { showSources.value = false })
const polling = useVisibilityPolling(() => {
  if (!suspended.value && !refreshError.value) void refresh(false)
}, 5000)
watch([account, suspended], load, { immediate: true, flush: 'sync' })
onMounted(() => { polling.start() })
onBeforeUnmount(() => { epoch++; historyController?.abort(); polling.stop() })
</script>

<style scoped>
.ar-assist { display: grid; gap: 9px; min-width: 0; padding: 12px; background: var(--ais-bg); border: 1px solid var(--ais-border); border-radius: 8px; }
.ar-follow { display: grid; grid-template-columns: repeat(auto-fit, minmax(130px, 1fr)); gap: 10px; }
.ar-assist :deep(select) { max-width: 100%; min-width: 0; color: var(--ais-text); background: var(--ais-bg); }
.ar-assist :deep(label:has(> input[type="checkbox"])) { flex-direction: row; align-items: center; }
.ar-feedback { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; font-size: 12px; }
.ar-triggers { max-height: 9em; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; font-size: 12px; color: var(--ais-muted); }
.ar-feedback button[aria-pressed="true"] { color: var(--ais-green); border-color: currentColor; opacity: 1; }
.auto-reply-settings { display: grid; gap: 18px; color: var(--ais-text); }
.ar-content { display: grid; gap: 18px; }
.ar-heading, .ar-account, .ar-save, .ar-record-heading, .ar-session-top, .ar-pagination { display: flex; align-items: center; gap: 10px; }
.ar-heading > div:first-child, .ar-account > :first-child, .ar-save > p, .ar-session-top > :first-child { flex: 1; min-width: 0; }
.ar-heading h4 { font-size: 14px; font-weight: 650; }
.ar-heading p, .ar-note { color: var(--ais-muted); font-size: 11px; line-height: 1.6; }
.ar-heading p { margin-top: 4px; }
.ar-state { flex: none; border: 1px solid var(--ais-border); border-radius: 6px; padding: 3px 7px; font-size: 11px; white-space: nowrap; }
.auto-reply-settings fieldset { border: 0; padding: 0; margin: 0 0 18px; display: grid; gap: 12px; min-width: 0; }
.auto-reply-settings legend { font-size: 13px; font-weight: 650; padding: 0 0 10px; }
.auto-reply-settings textarea { resize: vertical; min-height: 86px; width: 100%; padding: 9px 10px; border: 1px solid var(--ais-border); border-radius: 6px; font: inherit; line-height: 1.6; color: var(--ais-text); background: var(--ais-bg); }
.auto-reply-settings textarea:focus-visible { outline: 2px solid var(--ais-green); outline-offset: 2px; }
.ar-model, .ar-add-row, .ar-filters { display: flex; align-items: center; gap: 10px; }
.ar-model { flex-wrap: wrap; }
.ar-model :deep(.agent-selection-popover) { left: 0; right: auto; top: calc(100% + 6px); bottom: auto; }
.ar-add-row > :first-child { flex: 1; min-width: 0; }
.ar-add-row > button { flex: none; }
.ar-filters > * { flex: 1; min-width: 0; }
.ar-session { padding: 12px 0; border-bottom: 1px solid var(--ais-border); display: grid; gap: 9px; }
.ar-session-options > summary { cursor: pointer; color: var(--ais-muted); font-size: 12px; }
.ar-session-options > .ui-select { margin-top: 12px; }
.auto-reply-settings .ar-check { display: flex; flex-direction: row; align-items: flex-start; gap: 8px; font-size: 12px; line-height: 1.6; }
.ar-check input { flex: none; margin-top: 3px; }
.ar-check strong { overflow-wrap: anywhere; }
.ar-session-fields { display: grid; grid-template-columns: minmax(0, 1fr) minmax(130px, .6fr); gap: 12px; }
.ar-session-fields > :only-child { grid-column: 1 / -1; }
.ar-resume { display: grid; gap: 8px; justify-items: start; }
.ar-runtime, .ar-history { padding-top: 18px; border-top: 1px solid var(--ais-border); display: grid; gap: 12px; }
.auto-reply-settings .ar-primary { background: var(--ais-green); color: var(--ais-bg); border-color: var(--ais-green); }
.ar-consent { padding: 10px 0; }
.ar-warning { color: var(--app-text-primary); background: var(--ais-soft); padding: 8px 10px; border: 1px solid var(--ais-border); border-radius: 6px; overflow-wrap: anywhere; }
.ar-empty { padding: 16px 0; color: var(--ais-muted); }
.ar-records { list-style: none; padding: 0; margin: 0; }
.ar-records > li { padding: 13px 0; border-bottom: 1px solid var(--ais-border); display: grid; gap: 8px; }
.ar-record-heading { flex-wrap: wrap; font-size: 11px; }
.ar-record-heading strong { font-size: 12px; }
.ar-record-heading time { margin-left: auto; color: var(--ais-muted); font-variant-numeric: tabular-nums; }
.ar-draft { white-space: pre-wrap; overflow-wrap: anywhere; }
.ar-records summary { cursor: pointer; color: var(--ais-muted); font-size: 11px; }
.ar-records pre, .ar-records dd { white-space: pre-wrap; overflow-wrap: anywhere; font-size: 11px; margin: 5px 0 10px; }
.ar-records dt { margin-top: 8px; font-weight: 600; font-size: 11px; }
.ar-review { display: grid; gap: 8px; background: var(--ais-soft); padding: 10px; border-radius: 6px; }
.ar-pagination { justify-content: flex-end; font-size: 11px; font-variant-numeric: tabular-nums; }
@container (max-width: 520px) {
  .ar-session-fields { grid-template-columns: 1fr; }
  .ar-heading, .ar-save, .ar-account { flex-wrap: wrap; }
  .ar-heading > div:first-child, .ar-save > p { flex-basis: 100%; }
  .ar-session-top { flex-wrap: wrap; }
}
</style>
