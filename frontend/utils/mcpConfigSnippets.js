export const DEFAULT_MCP_PORT = 10392
export const DEFAULT_MCP_SERVER_NAME = 'xwechat'

export const MCP_SNIPPET_TARGETS = Object.freeze([
  Object.freeze({
    id: 'claude_desktop',
    label: 'Claude Desktop',
    configFile: 'claude_desktop_config.json',
  }),
  Object.freeze({
    id: 'cursor',
    label: 'Cursor',
    configFile: '~/.cursor/mcp.json',
  }),
  Object.freeze({
    id: 'codex',
    label: 'Codex',
    configFile: '~/.codex/config.toml (JSON)',
  }),
])

export function resolveLoopbackMcpEndpoint(endpoint, fallbackPort = DEFAULT_MCP_PORT) {
  let port = Number.isInteger(Number(fallbackPort)) && Number(fallbackPort) >= 1 && Number(fallbackPort) <= 65535
    ? Number(fallbackPort)
    : DEFAULT_MCP_PORT

  const raw = String(endpoint || '').trim()
  if (raw) {
    try {
      const parsed = new URL(raw)
      const parsedPort = Number(parsed.port)
      if (Number.isInteger(parsedPort) && parsedPort >= 1 && parsedPort <= 65535) {
        port = parsedPort
      }
    } catch {
      const match = raw.match(/:(\d{1,5})(?:\/|$)/)
      if (match) {
        const parsedPort = Number(match[1])
        if (Number.isInteger(parsedPort) && parsedPort >= 1 && parsedPort <= 65535) {
          port = parsedPort
        }
      }
    }
  }

  return `http://127.0.0.1:${port}/mcp`
}

export function maskMcpSnippetToken(tokenOrPrefix) {
  const text = String(tokenOrPrefix || '').trim()
  if (!text) return 'xmcp_****'
  if (text.includes('****')) return text

  let schemePrefix = ''
  const underscoreIdx = text.indexOf('_')
  if (underscoreIdx > 0 && underscoreIdx <= 10) {
    const head = text.slice(0, underscoreIdx)
    if (/^[A-Za-z0-9]+$/.test(head)) {
      schemePrefix = `${head}_`
    }
  }

  const ellipsisIdx = text.indexOf('...')
  if (ellipsisIdx !== -1) {
    const tail = text.slice(ellipsisIdx + 3).trim()
    return tail ? `${schemePrefix}****${tail.slice(-4)}` : `${schemePrefix}****`
  }

  if (text.length <= schemePrefix.length + 6) {
    return `${schemePrefix}****`
  }
  return `${schemePrefix}****${text.slice(-4)}`
}

export function buildMcpConfigSnippetObject(targetId, { endpoint, token, masked = false, serverName = DEFAULT_MCP_SERVER_NAME } = {}) {
  const safeEndpoint = resolveLoopbackMcpEndpoint(endpoint)
  const effectiveToken = masked ? maskMcpSnippetToken(token) : String(token || '').trim()
  const safeServer = String(serverName || '').trim() || DEFAULT_MCP_SERVER_NAME
  const authValue = `Bearer ${effectiveToken || 'xmcp_****'}`

  if (targetId === 'claude_desktop') {
    return {
      mcpServers: {
        [safeServer]: {
          command: 'npx',
          args: [
            '-y',
            'mcp-remote',
            safeEndpoint,
            '--header',
            `Authorization: ${authValue}`,
          ],
        },
      },
    }
  }

  if (targetId === 'cursor') {
    return {
      mcpServers: {
        [safeServer]: {
          url: safeEndpoint,
          headers: {
            Authorization: authValue,
          },
        },
      },
    }
  }

  if (targetId === 'codex') {
    return {
      mcp_servers: {
        [safeServer]: {
          url: safeEndpoint,
          http_headers: {
            Authorization: authValue,
          },
        },
      },
    }
  }

  throw new Error(`Unsupported MCP snippet target: ${targetId}`)
}

export function buildMcpConfigSnippetJson(targetId, options = {}) {
  return JSON.stringify(buildMcpConfigSnippetObject(targetId, options), null, 2)
}

export function isAppLockedError(err) {
  if (!err || typeof err !== 'object') return false
  const status = Number(err.status ?? err.statusCode ?? err.response?.status ?? 0)
  if (status === 423) return true
  const code = String(err.code || err.data?.code || err.response?._data?.code || '').trim()
  return code === 'APP_LOCK_LOCKED' || code === 'APP_LOCK_STARTUP_PENDING'
}
