<template>
  <div class="ai-settings" :inert="dialogStep ? true : undefined">
    <header class="ais-heading">
      <div class="ais-heading-icon"><WandSparkles :size="16" :stroke-width="1.8" aria-hidden="true" /></div>
      <div><h3>AI 服务</h3><p>管理 AI 模型、本地搜索与对话体验。</p></div>
      <span class="ais-local"><Lock :size="16" :stroke-width="1.8" aria-hidden="true" /> {{ activeTab==='local' ? '搜索在本机运行' : '密钥本机保存' }}</span>
    </header>

    <div class="ais-tabs frosted-track" role="tablist" aria-label="AI 服务页面">
      <button v-for="tab in settingsTabs" :key="tab.id" :id="`ais-${tab.id}-tab`" type="button" role="tab"
        :class="activeTab === tab.id ? 'key-glass key-glass-accent' : ''" :aria-selected="activeTab === tab.id" :aria-controls="`ais-${tab.id}`" :tabindex="activeTab===tab.id ? 0 : -1"
        @click="activeTab=tab.id" @keydown="navigateTabs($event,tab.id)">
        <component :is="tab.icon" :size="16" :stroke-width="1.8" aria-hidden="true" /><span class="ais-tab-copy"><strong>{{ tab.label }}</strong><small>{{ tab.hint }}</small></span>
      </button>
    </div>
    <LocalSearchSettings v-if="activeTab === 'local'" account-wide id="ais-local" role="tabpanel" aria-labelledby="ais-local-tab" @manage-acceleration="settingsDialog.openLocalAcceleration()" />
    <div v-if="activeTab === 'auto-reply'" id="ais-auto-reply" role="tabpanel" aria-labelledby="ais-auto-reply-tab">
      <NativeSendStatusPanel />
      <AutoReplySettings @configure="activeTab='config'" :notification="settingsDialog.replyTarget?.value" />
    </div>
    <p v-if="error" role="alert" class="ais-feedback is-error">{{ error }}</p>
    <p v-if="notice" role="status" class="ais-feedback is-success"><CircleCheck :size="16" :stroke-width="1.8" aria-hidden="true" />{{ notice }}</p>

    <div id="ais-config" v-show="activeTab === 'config'" role="tabpanel" aria-labelledby="ais-config-tab">
      <div class="ais-profilebar">
        <div><h4>已保存的服务</h4><p class="ais-muted">统一管理默认模型、功能选模和内容外发权限。</p></div>
        <button type="button" class="ais-add" :disabled="busy" @click="startNew"><Plus :size="16" :stroke-width="1.8" aria-hidden="true" />新增服务</button>
      </div>
      <p v-if="catalogNotice" role="status" class="ais-muted">{{ catalogNotice }}</p>
      <div class="ais-service-list">
        <button v-for="p in profiles" :key="p.id" type="button" class="ais-service-card bento-card" :disabled="busy" :aria-label="`${p.provider === 'chatgpt' ? '移除' : '编辑'} ${p.name}`" @click="p.provider === 'chatgpt' ? remove(p) : edit(p)">
          <AiProviderIcon :provider="p.provider" />
          <span class="ais-service-copy"><strong>{{ p.name }}</strong><small>{{ p.model }}</small><small v-if="p.context_window">上下文 {{ formatNumber(p.context_window) }} tokens</small></span>
          <span v-if="p.vision" class="ais-tag">支持图片</span><span v-if="p.provider === 'chatgpt'">移除模型</span><ChevronRight v-else :size="16" :stroke-width="1.8" aria-hidden="true" />
        </button>
        <button v-for="p in unavailable" :key="p.id" type="button" class="ais-service-card bento-card" :disabled="busy" :aria-label="`移除 ${p.name}`" @click="remove(p)">
          <span class="ais-service-copy"><strong>{{ p.name }} · {{ p.model }}</strong><small>不可用：{{ p.unavailable }}</small></span>
          <span>移除模型</span>
        </button>
        <div v-if="!profiles.length && !unavailable?.length" class="ais-empty"><Plug :size="16" :stroke-width="1.8" aria-hidden="true" /><h4>连接你的第一个 AI 服务</h4><p>选择本机服务、API 服务，或在下方登录 ChatGPT。</p></div>
      </div>
      <p class="ais-footnote">密钥仅保存在本机。分析内容将发送至你选择的服务。</p>

      <AiPlanLogin :privacy-mode="privacyMode" />
      <AiRouting v-if="routing" :privacy-mode="privacyMode" ref="routingPanel" :profiles="profiles" :routing="routing" :busy="busy" @change="setBinding" @tested="action(loadAudit)" />
      <section ref="networkDiagSection" class="ais-block ais-network-diag bento-card" data-testid="ai-network-diagnostics" aria-label="本地回环与系统代理预检">
        <div class="ais-line ais-network-diag-head">
          <div>
            <h4>本地回环与系统代理预检</h4>
            <p class="ais-muted">只读检测 127.0.0.1 本地回环是否被系统代理或 TUN 劫持，以及目标服务网络连通性；不会修改系统代理，也不会发起模型推理。</p>
          </div>
          <span class="ais-tag">只读 · 零模型调用</span>
        </div>
        <div class="ais-network-diag-controls">
          <label class="ais-network-diag-target">
            <span>预检目标</span>
            <select v-model="networkDiagProfileId" :disabled="networkDiagLoading || desktopSuspended" aria-label="预检目标服务" data-testid="ai-network-diag-target">
              <option value="">仅检测本地回环与系统代理</option>
              <option v-for="p in profiles" :key="p.id" :value="p.id">{{ p.name }} · {{ p.model }}</option>
            </select>
          </label>
          <div class="ais-network-diag-actions">
            <button type="button" class="ais-diag-run-btn key-send" :disabled="networkDiagLoading || desktopSuspended" data-testid="ai-network-diag-run" @click="runNetworkDiagnostics">
              <LoaderCircle v-if="networkDiagLoading" class="agent-icon-spin" :size="14" :stroke-width="1.8" aria-hidden="true" />
              <RefreshCw v-else :size="14" :stroke-width="1.8" aria-hidden="true" />
              {{ networkDiagLoading ? '预检中…' : '开始预检' }}
            </button>
            <button v-if="networkDiagLoading" type="button" data-testid="ai-network-diag-cancel" @click="cancelNetworkDiagnostics">取消预检</button>
          </div>
        </div>
        <p v-if="desktopSuspended" class="ais-muted" data-testid="ai-network-diag-locked">桌面已锁定或服务正在切换，网络预检已暂停并清空旧结果。</p>
        <p v-if="networkDiagError" role="alert" class="ais-feedback is-error" data-testid="ai-network-diag-error">{{ networkDiagError }}</p>
        <div v-if="networkDiagResult" class="ais-network-diag-report" data-testid="ai-network-diag-report" role="status">
          <div class="ais-diag-summary" :class="`is-${networkDiagResult.overall_status}`" data-testid="ai-network-diag-summary">
            <strong>{{ networkDiagStatusLabel(networkDiagResult.overall_status) }}</strong>
            <span>{{ networkDiagResult.summary }}</span>
          </div>
          <div class="ais-diag-card bento-card" data-testid="ai-network-diag-loopback">
            <div class="ais-diag-card-head">
              <strong>本地回环（127.0.0.1）状态</strong>
              <span class="ais-diag-pill" :class="`is-${loopbackTone(networkDiagResult.loopback?.status)}`">{{ loopbackStatusLabel(networkDiagResult.loopback?.status) }}</span>
            </div>
            <p>{{ networkDiagResult.loopback?.message }}</p>
            <dl class="ais-diag-kv">
              <div><dt>探测地址</dt><dd class="ais-mono">{{ networkDiagResult.loopback?.url }}</dd></div>
              <div><dt>代理拦截</dt><dd>{{ networkDiagResult.loopback?.would_use_proxy ? `是（${networkDiagResult.loopback?.intercepting_source || '代理'}：${networkDiagResult.loopback?.intercepting_proxy || '未知'}）` : '否（直连或已绕过）' }}</dd></div>
              <div><dt>NO_PROXY 覆盖回环</dt><dd>{{ networkDiagResult.proxy_env?.no_proxy_covers_loopback ? '是' : '否' }}</dd></div>
              <div v-if="networkDiagResult.loopback?.direct_probe"><dt>直连回环</dt><dd>{{ networkDiagResult.loopback.direct_probe.summary }}</dd></div>
              <div v-if="networkDiagResult.loopback?.proxy_probe"><dt>经代理回环</dt><dd>{{ networkDiagResult.loopback.proxy_probe.summary }}</dd></div>
            </dl>
          </div>
          <div class="ais-diag-card bento-card" data-testid="ai-network-diag-proxies">
            <div class="ais-diag-card-head">
              <strong>生效代理环境变量与系统代理（已脱敏）</strong>
              <span class="ais-diag-pill" :class="networkDiagResult.proxy_env?.has_active_proxy ? 'is-warning' : 'is-ok'">{{ networkDiagResult.proxy_env?.has_active_proxy ? '检测到代理配置' : '未配置代理' }}</span>
            </div>
            <ul class="ais-diag-env-list">
              <li v-for="item in (networkDiagResult.proxy_env?.variables || [])" :key="item.name">
                <code class="ais-mono">{{ item.name }}</code>
                <span class="ais-mono">{{ item.present ? item.value : '未设置' }}</span>
                <span v-if="item.credentials_redacted" class="ais-tag">凭据已脱敏</span>
              </li>
            </ul>
            <p v-if="networkDiagResult.proxy_env?.system_proxy_error" class="ais-feedback is-error">{{ networkDiagResult.proxy_env.system_proxy_error }}</p>
            <div v-else-if="systemProxyEntries.length" class="ais-diag-sys-proxies">
              <small class="ais-muted">系统代理：</small>
              <span v-for="[scheme, val] in systemProxyEntries" :key="scheme" class="ais-mono">{{ scheme.toUpperCase() }}={{ val }}</span>
            </div>
          </div>
          <div class="ais-diag-card bento-card" data-testid="ai-network-diag-tun">
            <div class="ais-diag-card-head">
              <strong>TUN / 虚拟网卡与 DNS 检测</strong>
              <span class="ais-diag-pill" :class="networkDiagResult.tun?.tun_detected ? 'is-warning' : 'is-ok'">{{ networkDiagResult.tun?.tun_detected ? '发现 TUN/虚拟网卡特征' : '未发现异常' }}</span>
            </div>
            <p>{{ networkDiagResult.tun?.message }}</p>
            <p v-if="networkDiagResult.tun?.interfaces?.length" class="ais-muted">匹配网卡：<span class="ais-mono">{{ networkDiagResult.tun.interfaces.join('、') }}</span></p>
          </div>
          <div v-if="networkDiagResult.target" class="ais-diag-card bento-card" data-testid="ai-network-diag-target-result">
            <div class="ais-diag-card-head">
              <strong>目标 AI 服务端点连通性</strong>
              <span class="ais-diag-pill" :class="`is-${targetTone(networkDiagResult.target.status)}`">{{ targetStatusLabel(networkDiagResult.target.status) }}</span>
            </div>
            <p>{{ networkDiagResult.target.message }}</p>
            <dl class="ais-diag-kv">
              <div><dt>脱敏地址</dt><dd class="ais-mono" :class="{ 'privacy-blur': privacyMode }">{{ networkDiagResult.target.url }}</dd></div>
              <div><dt>DNS 归类</dt><dd>{{ dnsClassLabel(networkDiagResult.target.dns_class) }}</dd></div>
              <div><dt>直连探测</dt><dd>{{ networkDiagResult.target.direct_probe?.summary }}</dd></div>
              <div v-if="networkDiagResult.target.proxy_probe"><dt>经代理探测</dt><dd>{{ networkDiagResult.target.proxy_probe.summary }}</dd></div>
            </dl>
          </div>
          <div v-if="networkDiagResult.tips?.length" class="ais-diag-card bento-card" data-testid="ai-network-diag-tips">
            <strong>排查建议</strong>
            <ul class="ais-diag-tips">
              <li v-for="(tip, idx) in networkDiagResult.tips" :key="idx">{{ tip }}</li>
            </ul>
          </div>
        </div>
      </section>
      <Teleport to="body">
      <div v-if="dialogStep" class="ais-dialog-overlay" @pointerdown="onBackdropPointerDown" @pointerup="onBackdropPointerUp" @pointercancel="backdropPressed = false" @click="onBackdropClick" @keydown.stop="onDialogKeydown">
      <section ref="dialogPanel" class="ai-settings ais-dialog" :class="{ 'ais-provider-picker': dialogStep === 'providers' }" role="dialog" aria-modal="true" aria-labelledby="ais-dialog-title" tabindex="-1">
        <header class="ais-dialog-heading"><div><h3 id="ais-dialog-title">{{ dialogStep === 'providers' ? '选择 AI 服务' : editId ? '编辑 AI 服务' : '添加 AI 服务' }}</h3><p>{{ dialogStep === 'providers' ? '选择服务商，也可以连接兼容接口的自定义服务。' : '连接服务后，从上游获取并选择可用模型。' }}</p></div><button type="button" class="ais-icon-button" aria-label="关闭服务弹窗" :disabled="busy" @click="closeDialog"><X :size="16" :stroke-width="1.8" aria-hidden="true" /></button></header>
        <template v-if="dialogStep === 'providers'">
          <label class="ais-provider-search"><span class="ais-sr-only">搜索 AI 服务</span><Search :size="16" :stroke-width="1.8" aria-hidden="true" /><input v-model="providerSearch" type="search" placeholder="搜索服务名称，例如：谷歌、千问、火山" /></label>
          <div class="ais-provider-grid">
            <button v-for="p in filteredPresets" :key="p.provider" type="button" class="ais-provider-choice" @click="chooseProvider(p.provider)"><AiProviderIcon :provider="p.provider" /><span><strong>{{ providerInfo(p.provider)?.label || p.name }}</strong><small>{{ providerInfo(p.provider)?.caption || providerHint(p.provider) }}</small></span><ChevronRight :size="16" :stroke-width="1.8" aria-hidden="true" /></button>
          </div>
          <div v-if="!filteredPresets.length" class="ais-empty" role="status"><p>没有匹配的 AI 服务，试试其他名称。</p><button type="button" @click="providerSearch = ''">清空搜索</button></div>
        </template>
        <template v-else>
        <p v-if="error" role="alert" class="ais-feedback is-error">{{ error }}</p>
        <p v-if="notice" role="status" class="ais-feedback is-success">{{ notice }}</p>
      <form class="ais-editor" :inert="busy" @submit.prevent="save">
        <div class="ais-editor-heading">
          <div class="ais-selected-provider"><AiProviderIcon :provider="form.provider" /><div><h4>{{ presets.find(p => p.provider === form.provider)?.name || form.provider }}</h4><span>{{ providerHint(form.provider) }}</span></div></div>
          <button type="button" class="ais-change-provider" :disabled="busy" @click="showProviders">更换服务商</button>
        </div>
        <div class="ais-form-body">
          <div class="ais-connection">
          <div class="ais-fields">
            <label>配置名称<input v-model.trim="form.name" required maxlength="80" placeholder="例如：日常总结" /></label>
            <label>接口协议<UiSelect v-model="form.protocol" label="接口协议" :options="protocolOptions" /></label>
          </div>
          <div class="ais-fields ais-address-row">
            <label>API 地址<input v-model.trim="form.base_url" class="ais-mono" required type="url" placeholder="https://…" @blur="autoFetchModels" /></label>
          </div>
          <label class="ais-key-label"><span>API 密钥 <span v-if="editId && form.has_key && !key" class="ais-tag">已保存</span></span><input v-model="key" type="password" autocomplete="new-password" :placeholder="editId && !credentialsReset ? '留空保留已有密钥' : '输入 API 密钥，本地服务可留空'" @blur="autoFetchModels" /></label>
          <div v-if="isLocalService" class="ais-local-guide">
            <strong>连接本机模型</strong>
            <p v-if="form.provider === 'lmstudio'">在 LM Studio 下载并加载模型，在 Developer 中启动 Local Server，核对端口（默认 1234）。</p>
            <p v-else-if="form.provider === 'ollama'">在 Ollama 中先下载模型并运行服务，核对端口（默认 11434）。</p>
            <p v-else>在外部管理器启动兼容服务，填入其 API 地址和协议。</p>
            <p>按需填写密钥 → 从上游获取 → 选择模型 → 保存后测试。权重由外部软件管理。本机地址不保证离线，管理器也可能转发至云端。</p>
          </div>

          </div>
          <div class="ais-model-config">
          <div class="ais-model-section">
            <div class="ais-section-heading">
              <div><h5>使用模型</h5><span v-if="models.length && !modelError">已从上游获取 {{ models.length }} 个模型</span><span v-else>模型列表直接来自你的服务商</span></div>
              <button type="button" class="ais-refresh" :disabled="busy || modelsLoading || !form.base_url" @click="getModels"><LoaderCircle v-if="modelsLoading" class="agent-icon-spin" :size="16" :stroke-width="1.8" aria-hidden="true" /><RefreshCw v-else :size="16" :stroke-width="1.8" aria-hidden="true" />{{ modelsLoading ? '获取中…' : '从上游获取' }}</button>
            </div>
            <p v-if="modelError" role="alert" class="ais-feedback is-error">{{ modelError }}</p>
            <p v-if="metadataError" role="alert" class="ais-feedback is-error">{{ metadataError }}</p>
            <template v-if="!manualModel">
              <div class="ais-model-controls">
                <UiSelect v-model="form.model" label="选择模型" mono searchable search-placeholder="搜索模型" :disabled="modelsLoading || !models.length" :options="modelOptions" :placeholder="modelsLoading ? '正在加载模型…' : models.length ? '请选择模型' : isLocalService ? '启动本地服务后，从上游获取模型' : '填写密钥后，从上游获取模型'" @change="selectModel" />
              </div>
            </template>
            <label v-else>模型名称<input v-model.trim="form.model" class="ais-mono" required placeholder="上游不支持获取列表时手动填写" @blur="fetchMetadata" /></label>
            <label class="ais-manual"><input v-model="manualModel" type="checkbox" />手动输入（备用）</label>
            <div v-if="missingModels.length" class="ais-feedback is-error" role="alert">
              其他已保存模型未出现在列表：{{ missingModels.join('、') }}。重新获取或移除后再保存。
              <button type="button" @click="form.saved_models = form.saved_models.filter(id => !missingModels.includes(id))">移除缺失项</button>
            </div>
            <details v-if="models.some(m => m !== form.model)">
              <summary>同一服务另存其他模型</summary>
              <label v-for="id in models.filter(m => m !== form.model)" :key="id" class="ais-manual">
                <input v-model="form.saved_models" type="checkbox" :value="id" />{{ id }}
              </label>
            </details>
            <div class="ais-section-heading"><h5>模型能力</h5><button v-if="hasOverrides" type="button" class="ais-refresh" @click="restoreAutomatic">恢复自动识别</button></div>
            <p class="ais-muted">模型能力将自动识别，你也可以按需调整。</p>
            <label>模型上下文窗口（tokens） · {{ capabilitySource('context_window') }}<input v-model.number="form.context_window" type="number" min="4096" max="10000000" placeholder="自动识别，或手动填写" @input="setOverride('context_window', $event.target.value ? Number($event.target.value) : null)" /></label>
          </div>

          <label class="ais-vision">
            <span class="ais-vision-icon"><ImageIcon :size="16" :stroke-width="1.8" aria-hidden="true" /></span>
            <span class="ais-vision-copy"><strong>此模型支持图片理解</strong><small>{{ capabilitySource('vision') }} · 可手动调整，用于图片与扫描文档。</small></span>
            <input v-model="form.vision" class="ais-switch" type="checkbox" role="switch" @change="setOverride('vision', $event.target.checked)" />
          </label>
          <details class="ais-capability-options"><summary>其他能力与参数</summary>
            <label>最大输出（tokens） · {{ capabilitySource('max_output_tokens') }}<input :value="form.model_overrides.max_output_tokens ?? selectedMetadata?.limit?.output ?? ''" type="number" min="1" max="10000000" placeholder="自动识别，或手动填写" @input="setOverride('max_output_tokens', $event.target.value ? Number($event.target.value) : null)" /></label>
            <label v-for="field in editableCapabilities" :key="field.key">{{ field.label }}<UiSelect :model-value="overrideChoice(field.key)" :label="field.label" :options="capabilityOptions(field.key)" @update:model-value="setOverride(field.key, $event === 'auto' ? null : $event === 'yes')" /></label>
            <label>原生推理等级 · {{ capabilitySource('reasoning_efforts') }}
              <input aria-label="供应商确认的原生推理等级" :value="(form.model_overrides.reasoning_efforts ?? selectedMetadata?.reasoning_efforts ?? []).join(', ')" maxlength="800" placeholder="例如：low, high, max" @change="setReasoningEfforts($event.target.value)" />
              <small class="ais-muted">仅填写供应商已确认支持的等级，用逗号分隔；留空恢复自动识别。</small>
            </label>
            <AiModelMetadata v-if="selectedMetadata" :metadata="selectedMetadata" />
            <p v-else class="ais-muted">暂未获取到参考参数，使用上方手动配置。</p>
          </details>
          </div>
        </div>
        <footer class="ais-editor-footer">
          <button v-if="editId" type="button" class="ais-icon-button ais-delete" :disabled="busy" title="删除配置" aria-label="删除配置" @click="remove()"><Trash2 :size="16" :stroke-width="1.8" aria-hidden="true" /></button><span v-else>密钥仅保存在本机</span>
          <div><button type="button" :disabled="busy || !editId" title="检查已保存的服务能否正常响应；修改配置后请先保存" @click="test">前往测试连接</button><button class="ais-primary key-send" :disabled="busy || modelsLoading || missingModels.length || !form.model || (!manualModel && !models.includes(form.model))"><Check :size="16" :stroke-width="1.8" aria-hidden="true" />保存配置</button></div>
        </footer>
      </form>
      <p class="ais-footnote">测试使用已保存的配置，修改后请先保存。测试会产生少量用量，可在「用量记录」查看。</p>
        </template>
      </section>
      </div>
      </Teleport>
    </div>

    <AiChangeDialog ref="changeDialog" :privacy-mode="privacyMode" />
    <div id="ais-usage" v-show="activeTab === 'usage'" role="tabpanel" aria-labelledby="ais-usage-tab">
      <AiPlanUsage label="管理 ChatGPT 套餐用量 ↗" />
      <AiUsageTrends v-if="activeTab === 'usage'" :features="routing?.features" :revision="auditRevision" :privacy-mode="privacyMode" />
      <h4>所有账号 · 累计用量</h4>
      <div class="ais-metrics">
        <div><span>累计调用</span><strong>{{ formatNumber(usage?.calls) }}<small>次</small></strong></div>
        <div><span>输入 tokens</span><strong>{{ formatNumber(usage?.input_tokens) }}</strong></div>
        <div><span>输出 tokens</span><strong>{{ formatNumber(usage?.output_tokens) }}</strong></div>
      </div>
      <div class="ais-audit-toolbar"><div><h4>调用明细</h4><p>所有账号 · 失败 {{ usage?.failed_calls || 0 }} 次 · 用量未知 {{ usage?.unknown_usage_calls || 0 }} 次</p></div><div><button type="button" :disabled="busy" @click="action(() => loadAudit(true))"><RefreshCw :size="16" :stroke-width="1.8" aria-hidden="true" />刷新</button><button type="button" :disabled="!audit.length" @click="exportAudit"><Download :size="16" :stroke-width="1.8" aria-hidden="true" />导出已加载记录</button><button type="button" :disabled="busy || !audit.length" @click="auditRemoval = {}"><Trash2 :size="16" :stroke-width="1.8" aria-hidden="true" />清空明细</button></div></div>
      <div v-if="auditRemoval" class="ais-audit-confirm" role="group" aria-label="调用明细移除确认">
        <p v-if="auditRemoval.id">从明细列表移除 {{ auditRemoval.model || auditRemoval.profile_name || auditRemoval.profile_id }} 的这条调用记录？明细列表包含所有账号。</p>
        <p v-else>清空所有账号的已结束调用明细？运行中记录会保留。</p>
        <p>仅从明细列表移除，累计用量、任务统计和聊天分析结果保留。</p>
        <div><button type="button" :disabled="busy" @click="removeAudit">{{ auditRemoval.id ? '确认删除' : '确认清空' }}</button><button type="button" :disabled="busy" @click="auditRemoval = null">取消</button></div>
      </div>
      <div class="ais-table-wrap">
        <table v-if="audit.length" class="ais-audit-table"><thead><tr><th>模型 / 时间</th><th>状态</th><th>用量</th><th>操作</th></tr></thead>
          <tbody><tr v-for="r in audit" :key="r.id">
            <td>
              <strong :title="r.model">{{ r.model || r.profile_name || r.profile_id }}</strong>
              <small v-if="r.feature">{{ routing?.features[r.feature]?.label || r.feature }} · {{ modelRoles[r.role] || r.role }} · {{ triggers[r.source] || r.source }}</small>
              <small>{{ r.started_at ? new Date(r.started_at * 1000).toLocaleString() : '历史记录' }}</small>
              <details><summary>查看详情</summary><div class="ais-audit-detail">
                <div>{{ r.profile_name || r.profile_id }}<template v-if="r.profile_revision"> · 版本 {{ r.profile_revision }}</template></div>
                <div v-if="r.recipient_host">{{ r.recipient_host }}</div>
                <div v-if="r.connection_id" :class="{ 'privacy-blur': privacyMode }">ChatGPT 套餐 · {{ r.connection_id.slice(0, 8) }}</div>
                <div v-if="r.response_model">服务返回模型：{{ r.response_model }}</div>
                <div v-if="r.account" :class="{ 'privacy-blur': privacyMode }">微信账号：{{ r.account }}</div>
                <div v-if="r.task_id">任务：{{ r.task_id }}</div>
                <div v-if="r.attempt">第 {{ r.attempt }} 次尝试<template v-if="r.image_count"> · 图片 {{ r.image_count }} 张</template></div>
                <div v-if="r.error_code">原因：{{ r.error_code }}</div>
                <div v-if="r.request_id">请求：{{ r.request_id }}</div>
              </div></details>
            </td>
            <td><span class="ais-status" :class="'status-' + (r.status || 'unknown')">{{ statusLabel(r.status) }}</span><small v-if="r.http_status">HTTP {{ r.http_status }}</small></td>
            <td class="ais-token-cell"><span>输入 {{ r.usage_known === false ? '未知' : (r.usage?.input_tokens ?? '未知') }}</span><span>输出 {{ r.usage_known === false ? '未知' : (r.usage?.output_tokens ?? '未知') }}</span></td>
            <td><button type="button" :disabled="busy || r.status === 'running'" :title="r.status === 'running' ? '运行中的调用明细不能移除' : '仅从明细列表移除'" @click="auditRemoval = r">删除</button></td>
          </tr></tbody></table>
        <div v-else class="ais-empty"><ChartBar :size="16" :stroke-width="1.8" aria-hidden="true" /><h4>暂无调用明细</h4><p>新的模型调用会显示在这里，已移除的明细仍计入累计用量。</p></div>
      </div>
      <button v-if="hasMoreAudit" type="button" class="ais-load-more" :disabled="busy" @click="action(() => loadAudit(false))">加载更多</button>
      <p class="ais-footnote">每次重试单独记录，费用以服务商账单为准。审计不包含密钥和聊天正文。</p>
    </div>
  </div>
</template>

<script setup>
import { appConfirm } from '~/composables/useAppDialog'
import { ChartBar, ChartNoAxesColumn, Check, ChevronRight, CircleCheck, Download, Image as ImageIcon, LoaderCircle, Lock, Plug, Plus, RefreshCw, Search, Trash2, WandSparkles, X } from '@lucide/vue'
import { ref, reactive, computed, watch, nextTick, onMounted, onBeforeUnmount } from 'vue'
import AiRouting from './AiRouting.vue'
import AiPlanUsage from './AiPlanUsage.vue'
import AiPlanLogin from './AiPlanLogin.vue'
import AiChangeDialog from './AiChangeDialog.vue'
import { changeModels, notifyModels, modelRoles } from '../lib/ai-routing'
import AiProviderIcon from './AiProviderIcon.vue'
import AiModelMetadata from './AiModelMetadata.vue'
import UiSelect from './UiSelect.vue'
import { isImeComposing } from '~/utils/ime'
import { defineNamedAsyncComponent } from '~/utils/asyncComponent'

const AiUsageTrends = defineNamedAsyncComponent('AiUsageTrends', () => import('./AiUsageTrends.vue'))
const LocalSearchSettings = defineNamedAsyncComponent('LocalSearchSettings', () => import('./LocalSearchSettings.vue'))
const AutoReplySettings = defineNamedAsyncComponent('AutoReplySettings', () => import('./AutoReplySettings.vue'))
const NativeSendStatusPanel = defineNamedAsyncComponent('NativeSendStatusPanel', () => import('./NativeSendStatusPanel.vue'))
import { hasBlockingModal, SUB_DIALOG_HIGHER_MODAL_SELECTOR } from '~/utils/modal'
import '~/assets/css/ai-settings.css'
defineProps({ privacyMode: Boolean })
const activeTab = ref('config')
const settingsTabs = [
  {id:'config',label:'模型服务',hint:'连接与模型配置',icon:Plug},
  {id:'local',label:'本地检索',hint:'按意思查找聊天',icon:Search},
  {id:'auto-reply',label:'自动回复',hint:'指定聊天自动发送',icon:WandSparkles},
  {id:'usage',label:'用量记录',hint:'调用明细与消耗',icon:ChartNoAxesColumn},
]
function navigateTabs(event,id){
  if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return
  event.preventDefault()
  const index=settingsTabs.findIndex(tab=>tab.id===id)
  const next=event.key==='Home'?0:event.key==='End'?settingsTabs.length-1:(index+(event.key==='ArrowRight'?1:-1)+settingsTabs.length)%settingsTabs.length
  activeTab.value=settingsTabs[next].id
  nextTick(()=>document.getElementById(`ais-${activeTab.value}-tab`)?.focus())
}
const settingsDialog = useSettingsDialog()
watch(() => settingsDialog.replyTarget?.value, value => { if (value) activeTab.value = 'auto-reply' })
const localSettingsTarget = settingsDialog.focusTarget || ref('')
// 服务连接结果不带入本地检索、Agent 或审计页面。
watch(activeTab, () => { error.value = ''; notice.value = ''; auditRemoval.value = null })
watch(localSettingsTarget, target => {
  if (target === 'local-search') activeTab.value = 'local'
  if (target === 'auto-reply') activeTab.value = 'auto-reply'
  if (target === 'network-diagnostics') {
    activeTab.value = 'config'
    nextTick(() => networkDiagSection.value?.scrollIntoView?.({ block: 'nearest' }))
  }
}, { immediate: true })
const formatNumber = (value) => Number(value || 0).toLocaleString('zh-CN')
const protocolOptions = [{ value: 'openai', label: 'OpenAI 兼容' }, { value: 'anthropic', label: 'Claude Messages' }]
const providerPresentation = {
  deepseek: { hint: 'DeepSeek 官方接口', aliases: '深度求索' },
  xiaomi: { caption: '小米 MiMo 开放平台', hint: '小米官方 OpenAI 兼容接口', aliases: '小米 MiMo' },
  claude: { hint: 'Claude Messages 接口', aliases: 'Anthropic' },
  kimi: { hint: 'Moonshot 兼容接口', aliases: '月之暗面' },
  openai: { hint: 'OpenAI 官方接口', aliases: 'ChatGPT GPT' },
  gemini: { label: 'Gemini', caption: 'Google AI Studio', hint: 'Google AI Studio 兼容接口', aliases: '谷歌' },
  qwen: { label: '通义千问', caption: '阿里云百炼', hint: '阿里云百炼 · 国内通用接口', aliases: '通义 千问 阿里 DashScope' },
  zhipu: { caption: '智谱开放平台', hint: '智谱开放平台 · 国内通用接口', aliases: '智谱 GLM BigModel' },
  doubao: { label: '豆包', caption: '火山方舟', hint: '火山方舟 · 国内通用接口', aliases: '字节 火山引擎 Volcengine Ark' },
  siliconflow: { caption: 'SiliconCloud', hint: '硅基流动 · 国内模型服务', aliases: 'SiliconCloud' },
  openrouter: { caption: '多模型聚合服务', hint: '聚合多个服务商的模型', aliases: '' },
  groq: { hint: 'Groq 官方兼容接口', aliases: '' },
  ollama: { caption: '本地模型服务', hint: '本地模型 · 默认端口 11434', aliases: '本机 local' },
  lmstudio: { caption: '本地模型服务', hint: '本地模型 · 默认端口 1234', aliases: '本机 local' },
  custom: { hint: '自定义地址与接口协议', aliases: '兼容' },
}
const providerInfo = provider => providerPresentation[provider === 'anthropic' ? 'claude' : provider]
const providerHint = provider => providerInfo(provider)?.hint || '连接模型服务'
const providerSearch = ref('')
const filteredPresets = computed(() => {
  const query = providerSearch.value.trim().toLowerCase()
  return presets.value.filter(p => `${p.name} ${p.provider} ${providerHint(p.provider)} ${providerInfo(p.provider)?.aliases || ''}`.toLowerCase().includes(query))
    .sort((a, b) => Number(a.provider === 'custom') - Number(b.provider === 'custom'))
})
const dialogStep = ref(''), dialogPanel = ref(null)
let returnFocus = null
let backdropPressed = false
// 拖选文字时，浏览器可能把弹窗内按下、遮罩上松开的 click 派发到遮罩。
// 只有按下和松开都发生在遮罩上的主键点击才关闭弹窗。
const onBackdropPointerDown = event => {
  backdropPressed = event.button === 0 && event.isPrimary !== false && event.target === event.currentTarget
}
const onBackdropPointerUp = event => {
  backdropPressed = backdropPressed && event.target === event.currentTarget
}
const onBackdropClick = event => {
  const shouldClose = backdropPressed && event.target === event.currentTarget
  backdropPressed = false
  if (shouldClose) closeDialog()
}
const focusDialog = () => nextTick(() => dialogPanel.value?.focus())
const closeDialog = () => {
  if (busy.value) return
  backdropPressed = false
  dialogStep.value = ''; key.value = ''; error.value = ''
  invalidateModels()
  nextTick(() => { if (returnFocus?.isConnected) returnFocus.focus() })
}
const showProviders = () => { providerSearch.value = ''; dialogStep.value = 'providers'; focusDialog() }
const startNew = () => { returnFocus = document.activeElement; reset(); error.value = ''; notice.value = ''; showProviders() }
const chooseProvider = provider => {
  form.provider = provider; applyPreset(); dialogStep.value = 'edit'; focusDialog()
  if (isLocalService.value && provider !== 'custom') autoFetchModels()
}
const onDialogKeydown = event => {
  if (isImeComposing(event)) return
  if (event.key === 'Escape') {
    if (event.defaultPrevented || hasBlockingModal(SUB_DIALOG_HIGHER_MODAL_SELECTOR)) return
    event.preventDefault()
    event.stopPropagation()
    closeDialog()
    return
  }
  if (event.key !== 'Tab') return
  const nodes = [...dialogPanel.value.querySelectorAll('button:not(:disabled), input:not(:disabled), [tabindex="0"]')]
  const first = nodes[0], last = nodes.at(-1)
  if (!first) { event.preventDefault(); return }
  if (event.shiftKey && (document.activeElement === first || document.activeElement === dialogPanel.value)) { event.preventDefault(); last.focus() }
  else if (!event.shiftKey && (document.activeElement === last || document.activeElement === dialogPanel.value)) { event.preventDefault(); first.focus() }
}
const onDocumentEscKeydown = event => {
  if (!dialogStep.value || event?.key !== 'Escape' || event.defaultPrevented || isImeComposing(event)) return
  if (hasBlockingModal(SUB_DIALOG_HIGHER_MODAL_SELECTOR)) return
  event.preventDefault()
  event.stopPropagation()
  closeDialog()
}
const api = useAiApi()
const profiles = ref([]), unavailable = ref([]), presets = ref([]), models = ref([]), editId = ref(''), key = ref('')
const busy = ref(false), error = ref(''), notice = ref(''), usage = ref(null)
const routing = ref(null), routingPanel = ref(null), changeDialog = ref(null)
const change = patch => changeModels(api.request, { version: routing.value.version, ...patch }, rows => changeDialog.value.ask(rows))
const setBinding = patch => action(async () => {
  if (!await change(patch)) return
  await load()
  notice.value = '模型选择已保存'
})
const audit = ref([]), hasMoreAudit = ref(false), auditRemoval = ref(null)
const auditRevision = ref(0)
const triggers = {
  user: '手动', timer: '到点执行', threshold: '达到条数', manual_rule: '立即执行规则',
  manual_retry: '手动重试', confirmed: '确认旧任务', incoming: '收到消息', followup: '主动跟进',
}
const statusLabel = (status) => ({ success: '成功', failed: '失败', cancelled: '已取消', interrupted: '已中断', running: '执行中' }[status] || '未知状态')
const loadAudit = async (reset = true) => {
  const rows = await api.request(`/usage/records?limit=50&offset=${reset ? 0 : audit.value.length}`)
  audit.value = reset ? rows : [...audit.value, ...rows]; hasMoreAudit.value = rows.length === 50
  usage.value = await api.request('/usage')
}
const removeAudit = () => action(async () => {
  const path = auditRemoval.value.id ? `/usage/records/${encodeURIComponent(auditRemoval.value.id)}` : '/usage/records'
  const result = await api.request(path, { method: 'DELETE' })
  auditRevision.value++
  await loadAudit(true)
  auditRemoval.value = null
  notice.value = `已从明细列表移除 ${result.removed} 条记录，累计统计保留。`
})
const exportAudit = () => {
  const url = URL.createObjectURL(new Blob([JSON.stringify(audit.value, null, 2)], { type: 'application/json' }))
  const link = document.createElement('a'); link.href = url; link.download = 'ai-usage-audit.json'; link.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
const blank = () => ({ provider: 'deepseek', name: 'DeepSeek', protocol: 'openai', base_url: 'https://api.deepseek.com/v1', model: '', saved_models: [], vision: false, context_window: null, model_overrides: {} })
const form = reactive(blank())
// 切换预设后明确清空凭据，不让后端复用原配置的密钥。
const credentialsReset = ref(false)
const isLocalService = computed(() => {
  if (!['ollama', 'lmstudio', 'custom'].includes(form.provider)) return false
  try { return ['localhost', '127.0.0.1', '[::1]'].includes(new URL(form.base_url).hostname) } catch { return false }
})
const manualModel = ref(false), modelDetails = ref([]), modelError = ref(''), modelsLoading = ref(false)
const manualMetadata = ref(null), metadataError = ref(''), catalogNotice = ref(''), catalogId = ref(null)
const missingModels = computed(() => fetchedSignature.value
  ? form.saved_models.filter(id => id !== form.model && !models.value.includes(id)) : [])
const selectedMetadata = computed(() => {
  const detail = modelDetails.value.find(x => x.id === form.model && x.source)
  return detail || (manualMetadata.value?.id === form.model ? manualMetadata.value : null)
})
const hasOverrides = computed(() => Object.values(form.model_overrides).some(value => value != null))
const editableCapabilities = [{key:'tool_call',label:'工具调用'},{key:'structured_output',label:'结构化输出'},{key:'reasoning',label:'推理'},{key:'temperature',label:'温度参数'},{key:'attachment',label:'附件输入'}]
const overrideChoice = key => form.model_overrides[key] == null ? 'auto' : form.model_overrides[key] ? 'yes' : 'no'
const capabilityOptions = key => [{value:'auto',label:`自动（${selectedMetadata.value?.[key] === true ? '支持' : selectedMetadata.value?.[key] === false ? '不支持' : '未知'}）`},{value:'yes',label:'支持'},{value:'no',label:'不支持'}]
const capabilitySource = key => {
  if (form.model_overrides[key] != null) return '手动设置'
  const known = key === 'context_window' ? selectedMetadata.value?.limit?.context : key === 'max_output_tokens' ? selectedMetadata.value?.limit?.output : selectedMetadata.value?.[key]
  return known == null ? '未识别' : '自动识别'
}
const setOverride = (key, value) => {
  if (value == null) { delete form.model_overrides[key]; selectModel() }
  else form.model_overrides[key] = value
}
const setReasoningEfforts = value => {
  const levels = [...new Set(value.split(/[,，\s]+/).map(level => level.trim()).filter(Boolean))]
  setOverride('reasoning_efforts', levels.length ? levels : null)
}
const restoreAutomatic = async () => {
  form.model_overrides = {}; form.context_window = null; form.vision = false
  await fetchMetadata(); selectModel(false)
}
let metadataRequest = 0
const fetchMetadata = async () => {
  const request = ++metadataRequest
  metadataError.value = ''
  if (!form.model) { manualMetadata.value = null; return }
  try {
    const params = new URLSearchParams({ provider: form.provider, model: form.model, base_url: form.base_url, protocol: form.protocol })
    const data = await api.request(`/model-metadata?${params}`)
    if (request !== metadataRequest) return
    manualMetadata.value = data.metadata || null
    if (manualMetadata.value) selectModel()
  } catch (cause) {
    if (request !== metadataRequest) return
    manualMetadata.value = null
    metadataError.value = '读取模型能力失败：' + cause.message
  }
}
watch(() => form.model, () => { metadataRequest++; manualMetadata.value = null; metadataError.value = ''; form.context_window = null; form.vision = false; form.model_overrides = {} }, { flush: 'sync' })
const modelOptions = computed(() => {
  const options = models.value.map(model => ({ value: model, label: model, description: modelDetails.value.find(x => x.id === model)?.vision === true ? '支持图片理解' : '' }))
  if (form.model && !options.some(option => option.value === form.model)) options.unshift({ value: form.model, label: form.model, description: models.value.includes(form.model) ? '当前选择' : '未在上游列表中确认', disabled: true })
  return options
})
let modelRequest = 0
const fetchedSignature = ref('')
const discoverySignature = () => JSON.stringify([editId.value, form.base_url, form.protocol, key.value])
const invalidateModels = () => {
  modelRequest++; metadataRequest++; manualMetadata.value = null; modelsLoading.value = false; models.value = []; modelDetails.value = []
  modelError.value = ''; metadataError.value = ''; fetchedSignature.value = ''; catalogId.value = null
}
watch([editId, () => form.base_url, () => form.protocol, key], () => {
  invalidateModels(); form.model = ''; form.saved_models = []; form.vision = false
}, { flush: 'sync' })
let reloadNeeded = false, disposed = false
onBeforeUnmount(() => { disposed = true; modelRequest++; metadataRequest++; key.value = '' })
const action = async (fn) => {
  if (busy.value) return
  busy.value = true; error.value = ''; notice.value = ''
  try { await fn() } catch (e) { error.value = e.message }
  finally {
    busy.value = false
    if (reloadNeeded && !disposed) void reload()
  }
}
const load = async () => {
  reloadNeeded = false
  const data = await api.request('/settings')
  catalogNotice.value = data.catalog_notice
  profiles.value = data.profiles; unavailable.value = data.unavailable_profiles; presets.value = data.presets; routing.value = data.routing
  await loadAudit()
}
const reset = () => { invalidateModels(); editId.value = ''; key.value = ''; credentialsReset.value = false; manualModel.value = false; Object.assign(form, blank()) }
const edit = (p) => {
  if (!dialogStep.value) returnFocus = document.activeElement
  dialogStep.value = 'edit'; error.value = ''; notice.value = ''; focusDialog()
  invalidateModels(); editId.value = p.id; key.value = ''; credentialsReset.value = false; manualModel.value = false
  Object.assign(form, p); form.model = p.model; form.vision = p.vision
  form.model_overrides = { ...(p.model_overrides || {}) }; form.saved_models = [...(p.saved_models || [])]
  manualMetadata.value = p.automatic_metadata || p.model_metadata || null
  void getModels()
}
const applyPreset = () => {
  const p = presets.value.find(x => x.provider === form.provider)
  key.value = ''; credentialsReset.value = true; form.has_key = false; manualModel.value = false
  if (p) Object.assign(form, { provider: p.provider, name: p.name, protocol: p.protocol, base_url: p.base_url })
  invalidateModels(); form.model = ''; form.saved_models = []; form.vision = false
}
const save = () => action(async () => {
  if (!form.model) throw new Error('请选择模型，或在手动输入中填写模型 ID。')
  if (modelsLoading.value || missingModels.value.length || (!manualModel.value && !models.value.includes(form.model))) {
    throw new Error('请先核对服务的模型列表。')
  }
  if (manualModel.value) {
    await fetchMetadata()
    if (metadataError.value) return
  }
  const body = Object.fromEntries(Object.keys(blank()).map(k => [k, form[k]]))
  body.context_window = form.context_window === '' ? null : form.context_window
  body.saved_models = form.saved_models.filter(id => id !== body.model)
  if (catalogId.value) body.catalog_id = catalogId.value
  if (manualModel.value) body.manual_model = true
  body.api_key = key.value.trim() || (editId.value && !credentialsReset.value ? null : '')
  if (editId.value) {
    if (!await change({ profile_id: editId.value, revision: form.revision, profile: body })) return
  } else {
    await api.request('/profiles', { method: 'POST', body })
    notifyModels()
  }
  await load(); key.value = ''; dialogStep.value = ''; invalidateModels(); notice.value = '配置已保存'
  nextTick(() => returnFocus?.isConnected && returnFocus.focus())
})
const selectModel = (keepSaved = true) => {
  const detail = selectedMetadata.value || modelDetails.value.find(x => x.id === form.model)
  const saved = profiles.value.find(x => x.id === editId.value)
  const sameSaved = keepSaved && saved?.model === form.model && saved?.base_url === form.base_url && saved?.protocol === form.protocol
  form.vision = form.model_overrides.vision ?? (typeof detail?.vision === 'boolean' ? detail.vision : (sameSaved && saved.model_overrides?.vision == null ? saved.vision : false))
  form.context_window = form.model_overrides.context_window ?? detail?.limit?.context ?? (sameSaved && saved.model_overrides?.context_window == null ? saved.context_window : null) ?? null
}
const getModels = async () => {
  if (busy.value || modelsLoading.value) return
  const request = ++modelRequest, signature = discoverySignature()
  modelsLoading.value = true; modelError.value = ''
  models.value = []; modelDetails.value = []; catalogId.value = null; fetchedSignature.value = ''
  try {
    const data = await api.request('/models', { method: 'POST', body: { provider: form.provider, base_url: form.base_url, protocol: form.protocol, api_key: key.value.trim() || (credentialsReset.value ? '' : null), profile_id: editId.value } })
    // 切换配置或修改凭据后，迟到的响应不能覆盖当前模型列表。
    if (request !== modelRequest) return
    if (!Array.isArray(data.models) || !Array.isArray(data.model_details)) throw new Error('模型列表返回格式无效。')
    models.value = data.models; modelDetails.value = data.model_details; fetchedSignature.value = signature
    catalogId.value = data.catalog_id; catalogNotice.value = data.notice
    if (!models.value.length) { modelError.value = '上游没有返回可用模型，可重试或使用手动输入。'; return }
    if (form.model && !models.value.includes(form.model)) {
      modelError.value = '已保存模型未出现在上游列表中，请重新选择，或启用手动输入保留。'
    } else {
      selectModel()
    }
  } catch (e) {
    if (request === modelRequest) modelError.value = isLocalService.value ? `${e.message}。请检查本地服务是否已启动、地址和端口是否正确；启用鉴权时请填写密钥，也可使用手动输入。` : e.message
  } finally {
    if (request === modelRequest) modelsLoading.value = false
  }
}
const autoFetchModels = () => {
  if (!form.base_url || modelsLoading.value || fetchedSignature.value === discoverySignature()) return
  if (!key.value.trim() && !(editId.value && !credentialsReset.value) && form.provider !== 'custom' && !isLocalService.value) return
  void getModels()
}
const test = async () => {
  const saved = profiles.value.find(p => p.id === editId.value)
  closeDialog()
  await nextTick()
  await routingPanel.value.openTest(saved)
}
const remove = profile => action(async () => {
  const selected = profile || profiles.value.find(p => p.id === editId.value)
  if (!(await appConfirm('移除已保存模型 ' + selected.name + ' · ' + selected.model + '？引用的功能需要重新选模。', { danger: true }))) return
  if (!await change({ profile_id: selected.id, revision: selected.revision, delete: true })) return
  reset(); await load(); dialogStep.value = ''; notice.value = '配置已删除'
  nextTick(() => document.querySelector('.ais-add')?.focus())
})
const reload = () => {
  if (busy.value) { reloadNeeded = true; return }
  return action(load)
}

const networkDiagSection = ref(null)
const networkDiagProfileId = ref('')
const networkDiagLoading = ref(false)
const networkDiagError = ref('')
const networkDiagResult = ref(null)
const desktopLocked = ref(false)
const desktopBackendChanging = ref(false)
const desktopSuspended = computed(() => desktopLocked.value || desktopBackendChanging.value)
let networkDiagController = null
let networkDiagSeq = 0
let removeLockListener = null
let removeBackendChangingListener = null

const systemProxyEntries = computed(() =>
  Object.entries(networkDiagResult.value?.proxy_env?.system_proxies || {}).filter(([, val]) => Boolean(val)),
)
const networkDiagStatusLabel = status => ({ ok: '检测通过', warning: '发现代理或 TUN 风险', error: '检测到代理拦截或连接异常' }[status] || '检测完成')
const loopbackStatusLabel = status => ({
  ok: '正常直连',
  proxy_intercepted: '被代理接管',
  proxy_intercepted_unreachable: '被不可达代理拦截',
  direct_unreachable: '直连不可达',
  tun_dns_hijacked: 'DNS/TUN 劫持',
}[status] || '未知状态')
const loopbackTone = status => status === 'ok' ? 'ok' : status === 'proxy_intercepted' ? 'warning' : 'error'
const targetStatusLabel = status => ({
  ok: '可达',
  proxy_intercepted: '本机地址被代理拦截',
  proxy_required: '直连失败·需经代理',
  proxy_unreachable: '代理不可达·直连正常',
  unreachable: '不可达',
  tun_warning: '经 TUN 可达',
}[status] || '未知状态')
const targetTone = status => status === 'ok' ? 'ok' : ['proxy_intercepted', 'proxy_unreachable', 'tun_warning'].includes(status) ? 'warning' : 'error'
const dnsClassLabel = value => ({
  loopback: '本机回环',
  private: '局域网/私网',
  fake_ip_198_18: 'Fake-IP 虚拟网段（198.18.0.0/15）',
  public: '公网地址',
  unresolved: '未能解析',
}[value] || value || '未知')

const clearNetworkDiagnostics = () => {
  networkDiagSeq++
  networkDiagController?.abort()
  networkDiagController = null
  networkDiagLoading.value = false
  networkDiagError.value = ''
  networkDiagResult.value = null
}

const cancelNetworkDiagnostics = () => {
  networkDiagSeq++
  networkDiagController?.abort()
  networkDiagController = null
  networkDiagLoading.value = false
}

const runNetworkDiagnostics = async () => {
  if (desktopSuspended.value || networkDiagLoading.value) return
  const ticket = ++networkDiagSeq
  networkDiagController?.abort()
  const controller = new AbortController()
  networkDiagController = controller
  networkDiagLoading.value = true
  networkDiagError.value = ''
  try {
    const body = networkDiagProfileId.value ? { profile_id: networkDiagProfileId.value } : {}
    const report = await api.request('/diagnostics/network', {
      method: 'POST',
      body,
      signal: controller.signal,
    })
    if (ticket !== networkDiagSeq || desktopSuspended.value) return
    if (!report || typeof report !== 'object' || report.read_only !== true || report.model_inference_called !== false) {
      throw new Error('网络预检返回格式无效，请刷新后重试。')
    }
    networkDiagResult.value = report
  } catch (cause) {
    if (ticket !== networkDiagSeq || controller.signal.aborted) return
    if (cause?.status === 423 || cause?.statusCode === 423) {
      networkDiagResult.value = null
    }
    networkDiagError.value = cause?.message || '本地回环与系统代理预检失败'
  } finally {
    if (ticket === networkDiagSeq) {
      networkDiagLoading.value = false
      if (networkDiagController === controller) networkDiagController = null
    }
  }
}

watch(desktopSuspended, blocked => {
  if (blocked) clearNetworkDiagnostics()
}, { flush: 'sync' })

watch(profiles, list => {
  if (networkDiagProfileId.value && !list.some(p => p.id === networkDiagProfileId.value)) {
    networkDiagProfileId.value = ''
  }
})

onMounted(() => {
  const desktop = typeof window !== 'undefined' ? window.wechatDesktop : null
  if (typeof desktop?.onAppLockChanged === 'function') {
    removeLockListener = desktop.onAppLockChanged(value => { desktopLocked.value = Boolean(value) })
  }
  if (typeof desktop?.onBackendChanging === 'function') {
    removeBackendChangingListener = desktop.onBackendChanging(value => { desktopBackendChanging.value = Boolean(value) })
  }
  window.addEventListener('xwechat:ai-routing-changed', reload)
  if (typeof document !== 'undefined') document.addEventListener('keydown', onDocumentEscKeydown)
  return reload()
})
onBeforeUnmount(() => {
  removeLockListener?.()
  removeBackendChangingListener?.()
  clearNetworkDiagnostics()
  window.removeEventListener('xwechat:ai-routing-changed', reload)
  if (typeof document !== 'undefined') document.removeEventListener('keydown', onDocumentEscKeydown)
})
</script>

<style scoped>
.ais-tabs { grid-template-columns: repeat(4, minmax(0, 1fr)); }
@container (max-width: 700px) { .ais-tabs { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
.ai-settings .ais-audit-toolbar, .ai-settings .ais-audit-toolbar > div:last-child { flex-wrap: wrap; }
.ai-settings .ais-audit-table th:first-child { width: 36%; }
.ai-settings .ais-audit-table th:last-child { width: 80px; }
.ai-settings .ais-audit-confirm { display: grid; gap: 8px; padding: 12px 14px; margin-bottom: 12px; border: 1px solid var(--ais-line); border-radius: 15px; background: var(--ais-soft); box-shadow: inset 0 1.5px 4px rgba(16, 62, 50, 0.08); overflow-wrap: anywhere; }
.ai-settings .ais-audit-confirm > div { display: flex; flex-wrap: wrap; gap: 8px; }
.ais-network-diag { margin-top: 16px; display: grid; gap: 12px; padding: 14px 16px; border-radius: 18px; }
.ais-network-diag-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
.ais-network-diag-head h4 { font-size: 13px; font-weight: 600; margin-bottom: 3px; }
.ais-network-diag-controls { display: flex; align-items: flex-end; gap: 10px; flex-wrap: wrap; }
.ais-network-diag-target { flex: 1 1 220px; }
.ais-network-diag-actions { display: flex; gap: 8px; flex-wrap: wrap; }
.ai-settings .ais-diag-run-btn { color: #ffffff; font-weight: 600; }
.ai-settings .ais-diag-run-btn:hover:not(:disabled) { filter: brightness(1.05); }
.ais-network-diag-report { display: grid; gap: 10px; }
.ais-diag-summary { display: flex; flex-direction: column; gap: 3px; padding: 10px 14px; border-radius: 15px; border: 1px solid var(--ais-border); overflow-wrap: anywhere; }
.ais-diag-summary.is-ok { background: var(--ais-accent-soft); border-color: var(--ais-accent-line); color: var(--ais-green); }
.ais-diag-summary.is-warning { background: #fff9eb; border-color: #f3d793; color: #8c5a00; }
.ais-diag-summary.is-error { background: #fff1ee; border-color: #f2c0b8; color: #b33e37; }
.ais-diag-card { display: grid; gap: 6px; padding: 12px 14px; border-radius: 15px; overflow-wrap: anywhere; }
.ais-diag-card-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.ais-diag-pill { font-size: 10px; padding: 2px 7px; border-radius: 999px; font-weight: 500; }
.ais-diag-pill.is-ok { background: var(--ais-accent-soft); color: var(--ais-green); }
.ais-diag-pill.is-warning { background: #fef3d6; color: #8c5a00; }
.ais-diag-pill.is-error { background: #ffe4df; color: #b33e37; }
.ais-diag-kv { display: grid; gap: 4px; margin: 2px 0 0; }
.ais-diag-kv > div { display: grid; grid-template-columns: 120px minmax(0, 1fr); gap: 8px; font-size: 11px; }
.ais-diag-kv dt { color: var(--ais-muted); }
.ais-diag-kv dd { margin: 0; overflow-wrap: anywhere; }
.ais-diag-env-list { list-style: none; padding: 0; margin: 0; display: grid; gap: 4px; }
.ais-diag-env-list li { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 11px; }
.ais-diag-env-list code { min-width: 96px; color: var(--ais-muted); }
.ais-diag-sys-proxies { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 11px; }
.ais-diag-tips { margin: 0; padding-left: 18px; display: grid; gap: 4px; font-size: 11px; }
html[data-theme="dark"] .ais-diag-summary.is-warning, html[data-theme="dark"] .ais-diag-pill.is-warning { background: #3f3218; color: #f5cd79; border-color: #6b5222; }
html[data-theme="dark"] .ais-diag-summary.is-error, html[data-theme="dark"] .ais-diag-pill.is-error { background: #422b2b; color: #ffa59c; border-color: #6f3b38; }
</style>
