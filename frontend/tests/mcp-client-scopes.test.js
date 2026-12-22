import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import McpClientScopes from '~/components/McpClientScopes.vue'

const stores = vi.hoisted(() => ({}))
vi.mock('~/stores/chatAccounts', () => ({
  useChatAccountsStore: () => stores.accounts,
}))

const SAMPLE_TOOLS = [
  { name: 'wechat.core.list_accounts', package: 'wechat.core', description: 'List accounts', readOnly: true },
  { name: 'wechat.chat.list_sessions', package: 'wechat.chat', description: 'List sessions', readOnly: true },
  { name: 'wechat.chat.get_messages', package: 'wechat.chat', description: 'Get messages', readOnly: true },
  { name: 'wechat.chat.search_messages', package: 'wechat.chat', description: 'Search messages', readOnly: true },
]

function makeState(overrides = {}) {
  return {
    status: 'success',
    clients: [],
    legacy_shared_token_status: 'active_legacy',
    legacy_token_active: true,
    legacy_token_present: true,
    legacy_token_source: 'settings',
    available_tools: SAMPLE_TOOLS,
    available_accounts: ['wxid_acct_one'],
    ...overrides,
  }
}

function makeClient(overrides = {}) {
  return {
    client_id: 'mcpc_alpha01',
    name: 'Client A',
    token_prefix: 'xmcp_abcd1...9999',
    scope_revision: 1,
    status: 'active',
    allowed_accounts: ['wxid_acct_one'],
    allowed_conversations: { wxid_acct_one: ['wxid_alice'] },
    all_conversations_accounts: [],
    allowed_tools: ['wechat.chat.list_sessions', 'wechat.chat.get_messages'],
    effective_scope: {
      read_only: true,
      account_count: 1,
      all_conversations_account_count: 0,
      conversation_count: 1,
      tool_count: 2,
      packages: ['wechat.chat'],
      summary: '1 个账号 · 1 个指定会话 · 2 个只读工具',
    },
    created_at: '2026-12-15T10:00:00+00:00',
    updated_at: '2026-12-15T10:00:00+00:00',
    revoked_at: null,
    migrated_from_legacy: false,
    ...overrides,
  }
}

describe('McpClientScopes.vue', () => {
  let wrapper
  let fetchAdmin
  let listSessions
  let writeTextMock

  const byId = id => wrapper.find(`[data-testid="${id}"]`)

  const mountPanel = async (props = {}) => {
    wrapper = mount(McpClientScopes, {
      props: {
        mcpEndpoint: 'http://127.0.0.1:10392/mcp',
        open: true,
        fetchAdmin,
        listSessions,
        ...props,
      },
      global: {
        stubs: {
          ErrorNotice: { props: ['message'], template: '<p data-stub="error">{{ message }}</p>' },
        },
      },
    })
    await flushPromises()
    return wrapper
  }

  beforeEach(() => {
    stores.accounts = reactive({
      loaded: true,
      accounts: ['wxid_acct_one'],
      selectedAccount: 'wxid_acct_one',
    })
    writeTextMock = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText: writeTextMock },
      configurable: true,
    })
    listSessions = vi.fn(async ({ account }) => ({
      status: 'success',
      account,
      sessions: [
        { username: 'wxid_alice', name: 'Alice Zhang' },
        { username: 'wxid_bob', name: 'Bob Li' },
      ],
    }))
    fetchAdmin = vi.fn(async () => makeState())
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    vi.restoreAllMocks()
  })

  it('creates a named read-only client scoped to one chat, shows one-time token and updates effective scope', async () => {
    let state = makeState()
    fetchAdmin = vi.fn(async (url, options = {}) => {
      if (url === '/admin/mcp-clients' && (!options.method || options.method === 'GET')) {
        return state
      }
      if (url === '/admin/mcp-clients' && options.method === 'POST') {
        const created = makeClient({
          name: options.body.name,
          allowed_accounts: options.body.allowed_accounts,
          allowed_conversations: options.body.allowed_conversations,
          all_conversations_accounts: options.body.all_conversations_accounts,
          allowed_tools: options.body.allowed_tools,
        })
        state = makeState({
          clients: [created],
          legacy_shared_token_status: 'active_legacy',
          legacy_token_active: false,
        })
        return {
          status: 'success',
          client: created,
          token: 'xmcp_onetime_secret_token_value_123456',
          legacy_shared_token_status: 'active_legacy',
          legacy_token_active: false,
        }
      }
      throw new Error(`Unexpected call: ${url}`)
    })

    await mountPanel()
    expect(byId('mcp-legacy-status-badge').text()).toContain('旧共享模式生效中')
    expect(byId('mcp-client-empty').exists()).toBe(true)

    // Open create form -> auto-selects the single available account and loads its sessions
    await byId('mcp-new-client-btn').trigger('click')
    await flushPromises()
    expect(listSessions).toHaveBeenCalledWith(expect.objectContaining({ account: 'wxid_acct_one' }))

    await byId('mcp-client-name-input').setValue('Client A')
    await byId('mcp-conv-checkbox-wxid_acct_one-wxid_alice').setValue(true)
    await byId('mcp-tools-clear-all').trigger('click')
    await byId('mcp-tool-checkbox-wechat.chat.list_sessions').setValue(true)
    await byId('mcp-tool-checkbox-wechat.chat.get_messages').setValue(true)

    await byId('mcp-client-submit-btn').trigger('click')
    await flushPromises()

    const createCall = fetchAdmin.mock.calls.find(([u, opt]) => u === '/admin/mcp-clients' && opt?.method === 'POST')
    expect(createCall).toBeTruthy()
    expect(createCall[1].body).toEqual({
      name: 'Client A',
      allowed_accounts: ['wxid_acct_one'],
      allowed_conversations: { wxid_acct_one: ['wxid_alice'] },
      all_conversations_accounts: [],
      allowed_tools: ['wechat.chat.list_sessions', 'wechat.chat.get_messages'],
    })

    // One-time token banner appears and supports clipboard copy + dismiss
    expect(byId('mcp-created-token-banner').exists()).toBe(true)
    expect(byId('mcp-created-token-value').text()).toBe('xmcp_onetime_secret_token_value_123456')
    await byId('mcp-copy-created-token').trigger('click')
    expect(writeTextMock).toHaveBeenCalledWith('xmcp_onetime_secret_token_value_123456')
    await byId('mcp-dismiss-created-token').trigger('click')
    expect(byId('mcp-created-token-banner').exists()).toBe(false)

    // Client card shows effective scope summary and legacy token is now blocked
    expect(byId('mcp-client-item-mcpc_alpha01').text()).toContain('wxid_alice')
    expect(byId('mcp-client-item-mcpc_alpha01').text()).not.toContain('wxid_bob')
    expect(byId('mcp-legacy-status-badge').text()).toContain('已被客户端授权拦截')

    const emitted = wrapper.emitted('updated')
    expect(emitted[emitted.length - 1][0]).toMatchObject({
      legacyTokenActive: false,
      activeClientCount: 1,
    })
  })

  it('edits scope (bumping revision) and revokes an individual client', async () => {
    let client = makeClient()
    let state = makeState({ clients: [client], legacy_token_active: false })

    fetchAdmin = vi.fn(async (url, options = {}) => {
      if (url === '/admin/mcp-clients' && (!options.method || options.method === 'GET')) {
        return state
      }
      if (url === '/admin/mcp-clients/mcpc_alpha01' && options.method === 'PUT') {
        client = makeClient({
          ...client,
          ...options.body,
          scope_revision: 2,
          effective_scope: {
            ...client.effective_scope,
            conversation_count: 2,
            summary: '1 个账号 · 2 个指定会话 · 2 个只读工具',
          },
        })
        state = makeState({ clients: [client], legacy_token_active: false })
        return { status: 'success', client, legacy_shared_token_status: 'active_legacy', legacy_token_active: false }
      }
      if (url === '/admin/mcp-clients/mcpc_alpha01/revoke' && options.method === 'POST') {
        client = { ...client, status: 'revoked', scope_revision: 3, revoked_at: '2026-12-15T11:00:00+00:00' }
        state = makeState({ clients: [client], legacy_token_active: false })
        return { status: 'success', client, legacy_shared_token_status: 'active_legacy', legacy_token_active: false }
      }
      throw new Error(`Unexpected call: ${url}`)
    })

    await mountPanel()
    await byId('mcp-client-edit-mcpc_alpha01').trigger('click')
    await flushPromises()
    await byId('mcp-conv-checkbox-wxid_acct_one-wxid_bob').setValue(true)
    await byId('mcp-client-submit-btn').trigger('click')
    await flushPromises()

    expect(byId('mcp-client-item-mcpc_alpha01').text()).toContain('v2')
    expect(byId('mcp-client-item-mcpc_alpha01').text()).toContain('wxid_bob')

    await byId('mcp-client-revoke-mcpc_alpha01').trigger('click')
    await flushPromises()

    expect(byId('mcp-client-item-mcpc_alpha01').text()).toContain('已撤销')
    expect(byId('mcp-client-item-mcpc_alpha01').text()).toContain('v3')
    expect(byId('mcp-client-edit-mcpc_alpha01').exists()).toBe(false)
    expect(byId('mcp-client-revoke-mcpc_alpha01').exists()).toBe(false)
  })

  it('migrates and disables the legacy shared token cleanly', async () => {
    let state = makeState()
    fetchAdmin = vi.fn(async (url, options = {}) => {
      if (url === '/admin/mcp-clients' && (!options.method || options.method === 'GET')) {
        return state
      }
      if (url === '/admin/mcp-clients/legacy-migrate' && options.method === 'POST') {
        const migrated = makeClient({
          client_id: 'mcpc_migrated',
          name: options.body.name,
          migrated_from_legacy: true,
        })
        state = makeState({
          clients: [migrated],
          legacy_shared_token_status: 'migrated',
          legacy_token_active: false,
        })
        return {
          status: 'success',
          client: migrated,
          token: 'xmcp_migrated_token_999999',
          legacy_shared_token_status: 'migrated',
          legacy_token_active: false,
        }
      }
      if (url === '/admin/mcp-clients/legacy-disable' && options.method === 'POST') {
        state = makeState({
          clients: [],
          legacy_shared_token_status: 'disabled',
          legacy_token_active: false,
        })
        return {
          status: 'success',
          legacy_shared_token_status: 'disabled',
          legacy_token_active: false,
        }
      }
      throw new Error(`Unexpected call: ${url}`)
    })

    await mountPanel()
    await byId('mcp-legacy-migrate-btn').trigger('click')
    await flushPromises()
    await byId('mcp-client-name-input').setValue('Migrated Desktop')
    await byId('mcp-conv-checkbox-wxid_acct_one-wxid_alice').setValue(true)
    await byId('mcp-client-submit-btn').trigger('click')
    await flushPromises()

    expect(byId('mcp-created-token-value').text()).toBe('xmcp_migrated_token_999999')
    expect(byId('mcp-legacy-status-badge').text()).toContain('已迁移（已失效）')
    expect(byId('mcp-legacy-migrate-btn').exists()).toBe(false)

    // Closing Settings clears the one-time token banner so raw token never lingers on reopen
    await wrapper.setProps({ open: false })
    expect(byId('mcp-created-token-banner').exists()).toBe(false)
    await wrapper.setProps({ open: true })
    await flushPromises()
    expect(byId('mcp-created-token-banner').exists()).toBe(false)

    // Test standalone disable path on a fresh mount
    wrapper.unmount()
    state = makeState()
    await mountPanel()
    await byId('mcp-legacy-disable-btn').trigger('click')
    await flushPromises()
    expect(byId('mcp-legacy-status-badge').text()).toContain('已停用（已失效）')
  })

  it('surfaces load, session-fetch, and validation errors without falling back to open defaults', async () => {
    fetchAdmin = vi.fn().mockRejectedValueOnce(new Error('RuntimeSettingsError: corrupt settings'))
    await mountPanel()
    expect(byId('mcp-clients-load-error').text()).toContain('corrupt settings')
    expect(byId('mcp-client-empty').exists()).toBe(false)

    // Retry succeeds, then session load fails -> shows explicit error and allows manual conversation entry
    fetchAdmin.mockResolvedValueOnce(makeState())
    listSessions.mockRejectedValueOnce(new Error('session.db unreadable'))
    await byId('mcp-clients-retry-btn').trigger('click')
    await flushPromises()

    await byId('mcp-new-client-btn').trigger('click')
    await flushPromises()
    expect(byId('mcp-session-error-wxid_acct_one').text()).toContain('session.db unreadable')
    // Must stay in 'selected' mode (never auto-switches to 'all')
    expect(byId('mcp-scope-mode-selected-wxid_acct_one').element.checked).toBe(true)

    // Submitting empty client name surfaces clear validation error without calling POST
    await byId('mcp-client-submit-btn').trigger('click')
    expect(byId('mcp-form-error').text()).toContain('请输入客户端名称')
    expect(fetchAdmin.mock.calls.filter(([, opt]) => opt?.method === 'POST')).toHaveLength(0)
  })

  it('shows masked preview for existing client, rotates credential with confirmation, and copies loopback-only Claude Desktop / Cursor / Codex JSON on click', async () => {
    let clientA = makeClient({
      client_id: 'mcpc_alpha01',
      name: 'Client A',
      token_prefix: 'xmcp_oldaa...1111',
      scope_revision: 1,
    })
    const clientB = makeClient({
      client_id: 'mcpc_beta02',
      name: 'Client B',
      token_prefix: 'xmcp_betab...2222',
      scope_revision: 1,
      allowed_conversations: { wxid_acct_one: ['wxid_bob'] },
    })
    let state = makeState({ clients: [clientA, clientB], legacy_token_active: false })
    const rotatedSecretA = 'xmcp_rotated_secret_client_a_9876'

    fetchAdmin = vi.fn(async (url, options = {}) => {
      if (url === '/admin/mcp-clients' && (!options.method || options.method === 'GET')) {
        return state
      }
      if (url === '/admin/mcp-clients/mcpc_alpha01/config-snippets' && (!options.method || options.method === 'GET')) {
        return {
          status: 'success',
          client: clientA,
          config_snippets: {
            endpoint: 'http://127.0.0.1:18443/mcp',
            loopback_only: true,
            read_only: true,
            has_secret: false,
            requires_rotation_for_secret: true,
            masked_token: 'xmcp_****1111',
            snippets: {
              claude_desktop: {
                id: 'claude_desktop',
                label: 'Claude Desktop',
                config_file: 'claude_desktop_config.json',
                masked_json: JSON.stringify({
                  mcpServers: {
                    xwechat: {
                      command: 'npx',
                      args: ['-y', 'mcp-remote', 'http://127.0.0.1:18443/mcp', '--header', 'Authorization: Bearer xmcp_****1111'],
                    },
                  },
                }, null, 2),
              },
              cursor: {
                id: 'cursor',
                label: 'Cursor',
                config_file: '~/.cursor/mcp.json',
                masked_json: JSON.stringify({
                  mcpServers: {
                    xwechat: {
                      url: 'http://127.0.0.1:18443/mcp',
                      headers: { Authorization: 'Bearer xmcp_****1111' },
                    },
                  },
                }, null, 2),
              },
              codex: {
                id: 'codex',
                label: 'Codex',
                config_file: '~/.codex/config.toml (JSON)',
                masked_json: JSON.stringify({
                  mcp_servers: {
                    xwechat: {
                      url: 'http://127.0.0.1:18443/mcp',
                      http_headers: { Authorization: 'Bearer xmcp_****1111' },
                    },
                  },
                }, null, 2),
              },
            },
          },
        }
      }
      if (url === '/admin/mcp-clients/mcpc_alpha01/rotate' && options.method === 'POST') {
        clientA = {
          ...clientA,
          token_prefix: 'xmcp_rotat...9876',
          scope_revision: 2,
        }
        state = makeState({ clients: [clientA, clientB], legacy_token_active: false })
        return {
          status: 'success',
          client: clientA,
          token: rotatedSecretA,
          previous_scope_revision: 1,
          config_snippets: {
            endpoint: 'http://127.0.0.1:18443/mcp',
            loopback_only: true,
            read_only: true,
            has_secret: true,
            requires_rotation_for_secret: false,
            masked_token: 'xmcp_****9876',
            snippets: {
              claude_desktop: {
                id: 'claude_desktop',
                label: 'Claude Desktop',
                config_file: 'claude_desktop_config.json',
                masked_json: JSON.stringify({
                  mcpServers: {
                    xwechat: {
                      command: 'npx',
                      args: ['-y', 'mcp-remote', 'http://127.0.0.1:18443/mcp', '--header', 'Authorization: Bearer xmcp_****9876'],
                    },
                  },
                }, null, 2),
              },
              cursor: {
                id: 'cursor',
                label: 'Cursor',
                config_file: '~/.cursor/mcp.json',
                masked_json: JSON.stringify({
                  mcpServers: {
                    xwechat: {
                      url: 'http://127.0.0.1:18443/mcp',
                      headers: { Authorization: 'Bearer xmcp_****9876' },
                    },
                  },
                }, null, 2),
              },
              codex: {
                id: 'codex',
                label: 'Codex',
                config_file: '~/.codex/config.toml (JSON)',
                masked_json: JSON.stringify({
                  mcp_servers: {
                    xwechat: {
                      url: 'http://127.0.0.1:18443/mcp',
                      http_headers: { Authorization: 'Bearer xmcp_****9876' },
                    },
                  },
                }, null, 2),
              },
            },
          },
        }
      }
      throw new Error(`Unexpected call: ${url}`)
    })

    // Pass LAN endpoint to verify snippet panel still enforces loopback-only 127.0.0.1
    await mountPanel({ mcpEndpoint: 'http://192.168.1.88:18443/mcp' })

    // Open snippet panel on existing Client A (no volatile secret yet) -> fetches masked preview & disables full copy
    await byId('mcp-client-snippet-toggle-mcpc_alpha01').trigger('click')
    await flushPromises()
    expect(byId('mcp-snippet-panel-mcpc_alpha01').exists()).toBe(true)
    const initialPreview = byId('mcp-snippet-preview-mcpc_alpha01').text()
    expect(initialPreview).toContain('xmcp_****1111')
    expect(initialPreview).toContain('http://127.0.0.1:18443/mcp')
    expect(initialPreview).not.toContain('192.168.1.88')
    expect(JSON.parse(initialPreview).mcpServers.xwechat.args[2]).toBe('http://127.0.0.1:18443/mcp')
    expect(byId('mcp-snippet-copy-mcpc_alpha01').attributes('disabled')).toBeDefined()
    expect(byId('mcp-snippet-rotate-needed-mcpc_alpha01').exists()).toBe(true)

    // Trigger rotation -> confirmation appears explaining old credential & cursors stop immediately
    await byId('mcp-snippet-trigger-rotate-mcpc_alpha01').trigger('click')
    expect(byId('mcp-rotate-confirm-mcpc_alpha01').text()).toContain('旧凭据和旧分页游标将立即失效')
    expect(byId('mcp-rotate-confirm-mcpc_alpha01').text()).toContain('其他已授权 MCP 客户端不受影响')

    // Cancelling confirmation does NOT call rotate endpoint
    await byId('mcp-rotate-cancel-mcpc_alpha01').trigger('click')
    expect(byId('mcp-rotate-confirm-mcpc_alpha01').exists()).toBe(false)
    expect(fetchAdmin.mock.calls.filter(([u]) => u.endsWith('/rotate'))).toHaveLength(0)

    // Trigger again and confirm rotation
    await byId('mcp-client-rotate-mcpc_alpha01').trigger('click')
    await byId('mcp-rotate-confirm-btn-mcpc_alpha01').trigger('click')
    await flushPromises()

    expect(byId('mcp-client-item-mcpc_alpha01').text()).toContain('v2')
    expect(byId('mcp-client-item-mcpc_beta02').text()).toContain('v1')

    // Preview updates to NEW masked token and NEVER displays plaintext rotated token in DOM
    const rotatedPreview = byId('mcp-snippet-preview-mcpc_alpha01').text()
    expect(rotatedPreview).toContain('xmcp_****9876')
    expect(rotatedPreview).not.toContain(rotatedSecretA)
    expect(wrapper.text()).not.toContain(rotatedSecretA)
    expect(writeTextMock).not.toHaveBeenCalled()

    // Explicit click copies valid full JSON for Claude Desktop, Cursor, and Codex
    await byId('mcp-snippet-copy-mcpc_alpha01').trigger('click')
    expect(writeTextMock).toHaveBeenCalledTimes(1)
    const claudeCopied = JSON.parse(writeTextMock.mock.calls[0][0])
    expect(claudeCopied.mcpServers.xwechat.args).toContain('http://127.0.0.1:18443/mcp')
    expect(claudeCopied.mcpServers.xwechat.args).toContain(`Authorization: Bearer ${rotatedSecretA}`)

    await byId('mcp-snippet-tab-cursor').trigger('click')
    expect(byId('mcp-snippet-preview-mcpc_alpha01').text()).toContain('xmcp_****9876')
    expect(byId('mcp-snippet-preview-mcpc_alpha01').text()).not.toContain(rotatedSecretA)
    await byId('mcp-snippet-copy-mcpc_alpha01').trigger('click')
    const cursorCopied = JSON.parse(writeTextMock.mock.calls[1][0])
    expect(cursorCopied).toEqual({
      mcpServers: {
        xwechat: {
          url: 'http://127.0.0.1:18443/mcp',
          headers: { Authorization: `Bearer ${rotatedSecretA}` },
        },
      },
    })

    await byId('mcp-snippet-tab-codex').trigger('click')
    expect(byId('mcp-snippet-preview-mcpc_alpha01').text()).toContain('xmcp_****9876')
    expect(byId('mcp-snippet-preview-mcpc_alpha01').text()).not.toContain(rotatedSecretA)
    await byId('mcp-snippet-copy-mcpc_alpha01').trigger('click')
    const codexCopied = JSON.parse(writeTextMock.mock.calls[2][0])
    expect(codexCopied).toEqual({
      mcp_servers: {
        xwechat: {
          url: 'http://127.0.0.1:18443/mcp',
          http_headers: { Authorization: `Bearer ${rotatedSecretA}` },
        },
      },
    })
  })

  it('clears volatile plaintext secrets from UI memory on dialog close, privacy mode, account change, and app lock (423 & desktop event)', async () => {
    let clientA = makeClient({ client_id: 'mcpc_alpha01', name: 'Client A', scope_revision: 1 })
    let state = makeState({ clients: [clientA], legacy_token_active: false })
    let rotateCounter = 0
    let lockListener = null
    const unsubscribeLock = vi.fn()
    window.wechatDesktop = {
      onAppLockChanged: vi.fn((cb) => {
        lockListener = cb
        return unsubscribeLock
      }),
    }

    let nextRotateReject = null
    fetchAdmin = vi.fn(async (url, options = {}) => {
      if (url === '/admin/mcp-clients' && (!options.method || options.method === 'GET')) {
        return state
      }
      if (url === '/admin/mcp-clients/mcpc_alpha01/config-snippets') {
        return {
          status: 'success',
          client: clientA,
          config_snippets: {
            endpoint: 'http://127.0.0.1:10392/mcp',
            loopback_only: true,
            read_only: true,
            has_secret: false,
            requires_rotation_for_secret: true,
            masked_token: 'xmcp_****0000',
            snippets: {
              claude_desktop: {
                id: 'claude_desktop',
                label: 'Claude Desktop',
                config_file: 'claude_desktop_config.json',
                masked_json: '{"mcpServers":{"xwechat":{"command":"npx","args":["-y","mcp-remote","http://127.0.0.1:10392/mcp","--header","Authorization: Bearer xmcp_****0000"]}}}',
              },
              cursor: {
                id: 'cursor',
                label: 'Cursor',
                config_file: '~/.cursor/mcp.json',
                masked_json: '{"mcpServers":{"xwechat":{"url":"http://127.0.0.1:10392/mcp","headers":{"Authorization":"Bearer xmcp_****0000"}}}}',
              },
              codex: {
                id: 'codex',
                label: 'Codex',
                config_file: '~/.codex/config.toml (JSON)',
                masked_json: '{"mcp_servers":{"xwechat":{"url":"http://127.0.0.1:10392/mcp","http_headers":{"Authorization":"Bearer xmcp_****0000"}}}}',
              },
            },
          },
        }
      }
      if (url === '/admin/mcp-clients/mcpc_alpha01/rotate' && options.method === 'POST') {
        if (nextRotateReject) {
          const err = nextRotateReject
          nextRotateReject = null
          throw err
        }
        rotateCounter += 1
        clientA = { ...clientA, scope_revision: 1 + rotateCounter, token_prefix: `xmcp_rot${rotateCounter}...${1000 + rotateCounter}` }
        state = makeState({ clients: [clientA], legacy_token_active: false })
        return {
          status: 'success',
          client: clientA,
          token: `xmcp_secret_round_${rotateCounter}_token_${1000 + rotateCounter}`,
        }
      }
      throw new Error(`Unexpected call: ${url}`)
    })

    const rotateOnce = async () => {
      await byId('mcp-client-rotate-mcpc_alpha01').trigger('click')
      await byId('mcp-rotate-confirm-btn-mcpc_alpha01').trigger('click')
      await flushPromises()
      expect(byId('mcp-snippet-panel-mcpc_alpha01').exists()).toBe(true)
      expect(byId('mcp-snippet-copy-mcpc_alpha01').attributes('disabled')).toBeUndefined()
    }

    try {
      await mountPanel()

      // 1. Dialog close clears volatile secret
      await rotateOnce()
      await wrapper.setProps({ open: false })
      expect(byId('mcp-snippet-panel-mcpc_alpha01').exists()).toBe(false)
      await wrapper.setProps({ open: true })
      await flushPromises()
      await byId('mcp-client-snippet-toggle-mcpc_alpha01').trigger('click')
      await flushPromises()
      expect(byId('mcp-snippet-copy-mcpc_alpha01').attributes('disabled')).toBeDefined()

      // 2. Privacy mode clears volatile secret and blocks rotate & copy
      await rotateOnce()
      await wrapper.setProps({ privacyMode: true })
      expect(byId('mcp-privacy-mode-banner').exists()).toBe(true)
      expect(byId('mcp-snippet-panel-mcpc_alpha01').exists()).toBe(false)
      expect(byId('mcp-client-rotate-mcpc_alpha01').attributes('disabled')).toBeDefined()
      await wrapper.setProps({ privacyMode: false })
      await byId('mcp-client-snippet-toggle-mcpc_alpha01').trigger('click')
      await flushPromises()
      expect(byId('mcp-snippet-copy-mcpc_alpha01').attributes('disabled')).toBeDefined()

      // 3. Account change clears volatile secret
      await rotateOnce()
      stores.accounts.selectedAccount = 'wxid_acct_two'
      await flushPromises()
      expect(byId('mcp-snippet-panel-mcpc_alpha01').exists()).toBe(false)
      await byId('mcp-client-snippet-toggle-mcpc_alpha01').trigger('click')
      await flushPromises()
      expect(byId('mcp-snippet-copy-mcpc_alpha01').attributes('disabled')).toBeDefined()

      // 4. Desktop app lock push event clears volatile secret & disables rotate
      await rotateOnce()
      expect(typeof lockListener).toBe('function')
      lockListener(true)
      await flushPromises()
      expect(byId('mcp-snippet-panel-mcpc_alpha01').exists()).toBe(false)
      expect(byId('mcp-client-rotate-mcpc_alpha01').attributes('disabled')).toBeDefined()
      lockListener(false)
      await flushPromises()
      await byId('mcp-client-snippet-toggle-mcpc_alpha01').trigger('click')
      await flushPromises()
      expect(byId('mcp-snippet-copy-mcpc_alpha01').attributes('disabled')).toBeDefined()

      // 5. HTTP 423 APP_LOCK_LOCKED response clears existing volatile secret & shows lock error
      await rotateOnce()
      nextRotateReject = Object.assign(new Error('应用已锁定，请先在桌面端解锁'), {
        status: 423,
        data: { code: 'APP_LOCK_LOCKED', detail: '应用已锁定，请先在桌面端解锁' },
      })
      await byId('mcp-client-rotate-mcpc_alpha01').trigger('click')
      await byId('mcp-rotate-confirm-btn-mcpc_alpha01').trigger('click')
      await flushPromises()
      expect(byId('mcp-snippet-panel-mcpc_alpha01').exists()).toBe(false)
      expect(byId('mcp-clients-action-error').text()).toContain('应用已锁定')
      expect(byId('mcp-client-rotate-mcpc_alpha01').attributes('disabled')).toBeDefined()
    } finally {
      wrapper?.unmount()
      wrapper = null
      delete window.wechatDesktop
    }
    expect(unsubscribeLock).toHaveBeenCalledTimes(1)
  })

  it('isolates per-client copy secrets, hides controls on revoked clients, and drops late rotate secrets after close', async () => {
    const clientA = makeClient({ client_id: 'mcpc_alpha01', name: 'Client A', scope_revision: 1 })
    const clientB = makeClient({ client_id: 'mcpc_beta02', name: 'Client B', scope_revision: 1 })
    const clientRevoked = makeClient({ client_id: 'mcpc_revoked03', name: 'Revoked Client', status: 'revoked', revoked_at: '2026-12-15T12:00:00+00:00' })
    const state = makeState({ clients: [clientA, clientB, clientRevoked], legacy_token_active: false })

    let resolveLateRotate = null
    let rotateCalls = 0
    fetchAdmin = vi.fn(async (url, options = {}) => {
      if (url === '/admin/mcp-clients' && (!options.method || options.method === 'GET')) {
        return state
      }
      if (url === '/admin/mcp-clients/mcpc_alpha01/rotate' && options.method === 'POST') {
        rotateCalls += 1
        if (rotateCalls === 1) {
          return { status: 'success', client: { ...clientA, scope_revision: 2 }, token: 'xmcp_only_client_a_secret_1111' }
        }
        return await new Promise((resolve) => {
          resolveLateRotate = resolve
        })
      }
      if (url === '/admin/mcp-clients/mcpc_beta02/rotate' && options.method === 'POST') {
        return { status: 'success', client: { ...clientB, scope_revision: 2 }, token: 'xmcp_only_client_b_secret_2222' }
      }
      if (url === '/admin/mcp-clients/mcpc_alpha01/config-snippets') {
        return {
          status: 'success',
          client: clientA,
          config_snippets: {
            endpoint: 'http://127.0.0.1:10392/mcp',
            loopback_only: true,
            read_only: true,
            has_secret: false,
            requires_rotation_for_secret: true,
            masked_token: 'xmcp_****1111',
            snippets: {
              claude_desktop: { id: 'claude_desktop', label: 'Claude Desktop', config_file: 'claude_desktop_config.json', masked_json: '{"mcpServers":{"xwechat":{"command":"npx","args":["-y","mcp-remote","http://127.0.0.1:10392/mcp","--header","Authorization: Bearer xmcp_****1111"]}}}' },
              cursor: { id: 'cursor', label: 'Cursor', config_file: '~/.cursor/mcp.json', masked_json: '{"mcpServers":{"xwechat":{"url":"http://127.0.0.1:10392/mcp","headers":{"Authorization":"Bearer xmcp_****1111"}}}}' },
              codex: { id: 'codex', label: 'Codex', config_file: '~/.codex/config.toml (JSON)', masked_json: '{"mcp_servers":{"xwechat":{"url":"http://127.0.0.1:10392/mcp","http_headers":{"Authorization":"Bearer xmcp_****1111"}}}}' },
            },
          },
        }
      }
      throw new Error(`Unexpected call: ${url}`)
    })

    await mountPanel()

    // Revoked client must NOT expose snippet or rotate actions
    expect(byId('mcp-client-snippet-toggle-mcpc_revoked03').exists()).toBe(false)
    expect(byId('mcp-client-rotate-mcpc_revoked03').exists()).toBe(false)

    // Rotate both Client A and Client B -> copying Client A's snippet contains ONLY A's token, never B's
    await byId('mcp-client-rotate-mcpc_alpha01').trigger('click')
    await byId('mcp-rotate-confirm-btn-mcpc_alpha01').trigger('click')
    await flushPromises()
    await byId('mcp-client-rotate-mcpc_beta02').trigger('click')
    await byId('mcp-rotate-confirm-btn-mcpc_beta02').trigger('click')
    await flushPromises()

    await byId('mcp-client-snippet-toggle-mcpc_alpha01').trigger('click')
    await byId('mcp-snippet-tab-cursor').trigger('click')
    await byId('mcp-snippet-copy-mcpc_alpha01').trigger('click')
    expect(writeTextMock).toHaveBeenCalledTimes(1)
    const copiedA = writeTextMock.mock.calls[0][0]
    expect(copiedA).toContain('xmcp_only_client_a_secret_1111')
    expect(copiedA).not.toContain('xmcp_only_client_b_secret_2222')

    // Start a second rotation for Client A, close dialog BEFORE it resolves -> late secret MUST be dropped
    await byId('mcp-client-rotate-mcpc_alpha01').trigger('click')
    const pendingClick = byId('mcp-rotate-confirm-btn-mcpc_alpha01').trigger('click')
    await flushPromises()
    expect(typeof resolveLateRotate).toBe('function')

    await wrapper.setProps({ open: false })
    resolveLateRotate({
      status: 'success',
      client: { ...clientA, scope_revision: 3 },
      token: 'xmcp_late_leaked_secret_9999',
    })
    await pendingClick
    await flushPromises()

    // Reopen dialog -> late secret must NOT be present in memory or copyable
    await wrapper.setProps({ open: true })
    await flushPromises()
    await byId('mcp-client-snippet-toggle-mcpc_alpha01').trigger('click')
    await flushPromises()
    expect(byId('mcp-snippet-copy-mcpc_alpha01').attributes('disabled')).toBeDefined()
    expect(wrapper.text()).not.toContain('xmcp_late_leaked_secret_9999')
  })

  it('surfaces explicit clipboard unavailability and rejection errors while clearing copied state', async () => {
    const clientA = makeClient({ client_id: 'mcpc_alpha01', name: 'Client A', scope_revision: 1 })
    const state = makeState({ clients: [clientA], legacy_token_active: false })
    fetchAdmin = vi.fn(async (url, options = {}) => {
      if (url === '/admin/mcp-clients' && (!options.method || options.method === 'GET')) {
        return state
      }
      if (url === '/admin/mcp-clients/mcpc_alpha01/rotate' && options.method === 'POST') {
        return {
          status: 'success',
          client: { ...clientA, scope_revision: 2 },
          token: 'xmcp_clipboard_test_secret_4321',
        }
      }
      throw new Error(`Unexpected call: ${url}`)
    })

    await mountPanel()
    await byId('mcp-client-rotate-mcpc_alpha01').trigger('click')
    await byId('mcp-rotate-confirm-btn-mcpc_alpha01').trigger('click')
    await flushPromises()

    // 1. Successful copy sets copied state
    await byId('mcp-snippet-copy-mcpc_alpha01').trigger('click')
    await flushPromises()
    expect(byId('mcp-snippet-copy-mcpc_alpha01').text()).toBe('已复制配置片段')

    // 2. Subsequent clipboard rejection clears copied state and surfaces real reason (never '请手动选中复制')
    writeTextMock.mockRejectedValueOnce(new Error('Clipboard permission denied'))
    await byId('mcp-snippet-copy-mcpc_alpha01').trigger('click')
    await flushPromises()
    expect(byId('mcp-snippet-copy-mcpc_alpha01').text()).toBe('复制配置片段')
    expect(byId('mcp-clients-action-error').text()).toContain('Clipboard permission denied')
    expect(byId('mcp-clients-action-error').text()).not.toContain('手动选中复制')

    // 3. Missing navigator.clipboard API fails explicitly without faking copied state
    Object.defineProperty(navigator, 'clipboard', {
      value: undefined,
      configurable: true,
    })
    await byId('mcp-snippet-copy-mcpc_alpha01').trigger('click')
    await flushPromises()
    expect(byId('mcp-snippet-copy-mcpc_alpha01').text()).toBe('复制配置片段')
    expect(byId('mcp-clients-action-error').text()).toContain('不支持剪贴板写入')
  })

  it('prevents pre-lock in-flight refresh from clearing appLocked and suppresses trailing refresh/actionMessage after close or lock', async () => {
    const clientA = makeClient({ client_id: 'mcpc_alpha01', name: 'Client A', scope_revision: 1 })
    const state = makeState({ clients: [clientA], legacy_token_active: false })
    let lockListener = null
    window.wechatDesktop = {
      onAppLockChanged: vi.fn((cb) => {
        lockListener = cb
        return vi.fn()
      }),
    }

    let resolvePendingRefresh = null
    let resolvePendingRotate = null
    let resolvePendingCreate = null
    let getCount = 0

    fetchAdmin = vi.fn(async (url, options = {}) => {
      if (url === '/admin/mcp-clients' && (!options.method || options.method === 'GET')) {
        getCount += 1
        if (getCount === 2) {
          return await new Promise((resolve) => {
            resolvePendingRefresh = resolve
          })
        }
        return state
      }
      if (url === '/admin/mcp-clients/mcpc_alpha01/rotate' && options.method === 'POST') {
        return await new Promise((resolve) => {
          resolvePendingRotate = resolve
        })
      }
      if (url === '/admin/mcp-clients' && options.method === 'POST') {
        return await new Promise((resolve) => {
          resolvePendingCreate = resolve
        })
      }
      throw new Error(`Unexpected call: ${url}`)
    })

    try {
      await mountPanel()
      expect(getCount).toBe(1)

      // 1. Start a refresh, then fire desktop lock BEFORE refresh resolves -> stale 200 must NOT clear appLocked
      await byId('mcp-clients-refresh-btn').trigger('click')
      await flushPromises()
      expect(getCount).toBe(2)
      expect(typeof resolvePendingRefresh).toBe('function')

      lockListener(true)
      await flushPromises()
      expect(byId('mcp-client-rotate-mcpc_alpha01').attributes('disabled')).toBeDefined()
      expect(byId('mcp-new-client-btn').attributes('disabled')).toBeDefined()

      resolvePendingRefresh(state)
      await flushPromises()
      expect(byId('mcp-client-rotate-mcpc_alpha01').attributes('disabled')).toBeDefined()
      expect(byId('mcp-new-client-btn').attributes('disabled')).toBeDefined()

      // Unlock explicitly via desktop event -> explicit refresh works cleanly
      lockListener(false)
      await flushPromises()
      expect(byId('mcp-client-rotate-mcpc_alpha01').attributes('disabled')).toBeUndefined()

      // 2. Late rotate resolving AFTER lock must NOT store secret, set actionMessage, or fire trailing refresh
      const getsBeforeRotate = getCount
      await byId('mcp-client-rotate-mcpc_alpha01').trigger('click')
      const rotatePromise = byId('mcp-rotate-confirm-btn-mcpc_alpha01').trigger('click')
      await flushPromises()
      expect(typeof resolvePendingRotate).toBe('function')

      lockListener(true)
      await flushPromises()
      resolvePendingRotate({
        status: 'success',
        client: { ...clientA, scope_revision: 2 },
        token: 'xmcp_locked_late_rotate_9999',
      })
      await rotatePromise
      await flushPromises()

      expect(getCount).toBe(getsBeforeRotate)
      expect(byId('mcp-clients-action-message').exists()).toBe(false)
      expect(byId('mcp-snippet-panel-mcpc_alpha01').exists()).toBe(false)
      expect(wrapper.text()).not.toContain('xmcp_locked_late_rotate_9999')

      // 3. Unlock, start create, close dialog BEFORE create resolves -> no stale actionMessage or trailing refresh
      lockListener(false)
      await flushPromises()
      const getsBeforeCreate = getCount
      await byId('mcp-new-client-btn').trigger('click')
      await flushPromises()
      await byId('mcp-client-name-input').setValue('Closed Mid-Flight')
      const createPromise = byId('mcp-client-submit-btn').trigger('click')
      await flushPromises()
      expect(typeof resolvePendingCreate).toBe('function')

      await wrapper.setProps({ open: false })
      resolvePendingCreate({
        status: 'success',
        client: makeClient({ client_id: 'mcpc_late02', name: 'Closed Mid-Flight' }),
        token: 'xmcp_closed_late_create_8888',
      })
      await createPromise
      await flushPromises()

      expect(getCount).toBe(getsBeforeCreate)
      expect(byId('mcp-clients-action-message').exists()).toBe(false)
      expect(byId('mcp-created-token-banner').exists()).toBe(false)
      expect(wrapper.text()).not.toContain('xmcp_closed_late_create_8888')
    } finally {
      wrapper?.unmount()
      wrapper = null
      delete window.wechatDesktop
    }
  })
})
