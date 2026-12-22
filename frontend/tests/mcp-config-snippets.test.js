import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, shallowMount } from '@vue/test-utils'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { createPinia, setActivePinia } from 'pinia'
import SettingsDialog from '~/components/SettingsDialog.vue'
import { usePrivacyStore } from '~/stores/privacy'
import {
  MCP_SNIPPET_TARGETS,
  buildMcpConfigSnippetJson,
  isAppLockedError,
  maskMcpSnippetToken,
  resolveLoopbackMcpEndpoint,
} from '~/utils/mcpConfigSnippets'

describe('mcpConfigSnippets utility', () => {
  it('forces loopback 127.0.0.1 endpoint while preserving effective backend port', () => {
    expect(resolveLoopbackMcpEndpoint('http://127.0.0.1:10392/mcp')).toBe('http://127.0.0.1:10392/mcp')
    expect(resolveLoopbackMcpEndpoint('http://192.168.1.88:10392/mcp')).toBe('http://127.0.0.1:10392/mcp')
    expect(resolveLoopbackMcpEndpoint('http://0.0.0.0:18443/mcp')).toBe('http://127.0.0.1:18443/mcp')
    expect(resolveLoopbackMcpEndpoint('http://localhost:19001/mcp')).toBe('http://127.0.0.1:19001/mcp')
    expect(resolveLoopbackMcpEndpoint('')).toBe('http://127.0.0.1:10392/mcp')
  })

  it('masks raw tokens and stored prefixes without exposing secret body', () => {
    const raw = 'xmcp_super_secret_token_payload_7890'
    const masked = maskMcpSnippetToken(raw)
    expect(masked).toBe('xmcp_****7890')
    expect(masked).not.toContain('super_secret')
    expect(maskMcpSnippetToken('xmcp_abcd1...9999')).toBe('xmcp_****9999')
    expect(maskMcpSnippetToken('')).toBe('xmcp_****')
  })

  it('generates valid standard JSON snippets for Claude Desktop, Cursor, and Codex with loopback URL only', () => {
    const raw = 'xmcp_client_a_only_token_5678'
    expect(MCP_SNIPPET_TARGETS.map(item => item.id)).toEqual(['claude_desktop', 'cursor', 'codex'])

    for (const target of MCP_SNIPPET_TARGETS) {
      const maskedText = buildMcpConfigSnippetJson(target.id, {
        endpoint: 'http://192.168.1.77:18443/mcp',
        token: raw,
        masked: true,
      })
      const fullText = buildMcpConfigSnippetJson(target.id, {
        endpoint: 'http://192.168.1.77:18443/mcp',
        token: raw,
        masked: false,
      })

      expect(maskedText).not.toContain(raw)
      expect(maskedText).toContain('xmcp_****5678')
      expect(maskedText).not.toContain('192.168.1.77')
      expect(fullText).not.toContain('192.168.1.77')
      expect(fullText).toContain('http://127.0.0.1:18443/mcp')
      expect(fullText).toContain(raw)

      const maskedObj = JSON.parse(maskedText)
      const fullObj = JSON.parse(fullText)

      if (target.id === 'claude_desktop') {
        expect(fullObj).toEqual({
          mcpServers: {
            xwechat: {
              command: 'npx',
              args: [
                '-y',
                'mcp-remote',
                'http://127.0.0.1:18443/mcp',
                '--header',
                `Authorization: Bearer ${raw}`,
              ],
            },
          },
        })
        expect(maskedObj.mcpServers.xwechat.args[4]).toBe('Authorization: Bearer xmcp_****5678')
      } else if (target.id === 'cursor') {
        expect(fullObj).toEqual({
          mcpServers: {
            xwechat: {
              url: 'http://127.0.0.1:18443/mcp',
              headers: {
                Authorization: `Bearer ${raw}`,
              },
            },
          },
        })
        expect(maskedObj.mcpServers.xwechat.headers.Authorization).toBe('Bearer xmcp_****5678')
      } else {
        expect(fullObj).toEqual({
          mcp_servers: {
            xwechat: {
              url: 'http://127.0.0.1:18443/mcp',
              http_headers: {
                Authorization: `Bearer ${raw}`,
              },
            },
          },
        })
        expect(maskedObj.mcp_servers.xwechat.http_headers.Authorization).toBe('Bearer xmcp_****5678')
      }
    }
  })

  it('detects HTTP 423 and APP_LOCK_LOCKED errors reliably', () => {
    expect(isAppLockedError({ status: 423 })).toBe(true)
    expect(isAppLockedError({ statusCode: 423 })).toBe(true)
    expect(isAppLockedError({ response: { status: 423 } })).toBe(true)
    expect(isAppLockedError({ data: { code: 'APP_LOCK_LOCKED' } })).toBe(true)
    expect(isAppLockedError({ code: 'APP_LOCK_STARTUP_PENDING' })).toBe(true)
    expect(isAppLockedError({ status: 500, data: { code: 'INTERNAL' } })).toBe(false)
    expect(isAppLockedError(null)).toBe(false)
  })
})

describe('SettingsDialog MCP section wiring', () => {
  let wrapper = null

  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it('passes loopback-only localMcpEndpoint and reactive privacyMode to McpClientScopes even when LAN MCP is enabled', async () => {
    setActivePinia(createPinia())
    localStorage.clear()
    process.client = true

    const fetchMock = vi.fn(async (url) => {
      if (url === '/admin/mcp-access') {
        return {
          enabled: true,
          host: '0.0.0.0',
          port: 18443,
          accessHost: '192.168.1.99',
          mcpEndpoint: 'http://192.168.1.99:18443/mcp',
        }
      }
      if (url === '/admin/port') {
        return { port: 18443 }
      }
      return {}
    })
    const apiMock = {
      listChatSessions: vi.fn(async () => ({ status: 'success', account: '', sessions: [] })),
      getVoiceTranscriptionStatus: vi.fn(async () => ({ models: [] })),
      getSavedKeys: vi.fn(async () => ({ keys: {} })),
    }
    for (const [name, value] of Object.entries({
      computed,
      nextTick,
      onBeforeUnmount,
      onMounted,
      ref,
      watch,
      useApi: () => apiMock,
      useApiBase: () => '/api',
      $fetch: fetchMock,
    })) {
      vi.stubGlobal(name, value)
    }

    const McpClientScopesStub = {
      name: 'McpClientScopes',
      props: ['mcpEndpoint', 'localMcpEndpoint', 'open', 'privacyMode'],
      template: '<div data-testid="mcp-scopes-stub" />',
    }

    wrapper = shallowMount(SettingsDialog, {
      props: { open: true },
      global: {
        stubs: {
          ErrorNotice: { props: ['message'], template: '<div role="alert">{{ message }}</div>' },
          AiSettings: true,
          LocalAccelerationSettings: true,
          StorageSettings: true,
          ApplicationBackupSettings: true,
          NotificationSettings: true,
          DiagnosticsPanel: true,
          McpClientScopes: McpClientScopesStub,
        },
      },
    })
    await flushPromises()

    const stub = wrapper.findComponent(McpClientScopesStub)
    expect(stub.exists()).toBe(true)
    expect(stub.props('mcpEndpoint')).toBe('http://192.168.1.99:18443/mcp')
    expect(stub.props('localMcpEndpoint')).toBe('http://127.0.0.1:18443/mcp')
    expect(stub.props('privacyMode')).toBe(false)

    const privacyStore = usePrivacyStore()
    privacyStore.set(true)
    await nextTick()
    expect(stub.props('privacyMode')).toBe(true)
  })
})
