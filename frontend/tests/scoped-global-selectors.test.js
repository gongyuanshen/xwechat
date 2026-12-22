import { readdirSync, readFileSync } from 'node:fs'
import { join, relative, resolve } from 'node:path'
import { compileStyle, parse } from '@vue/compiler-sfc'
import { describe, expect, it } from 'vitest'

const FRONTEND_ROOT = resolve(__dirname, '..')
const IGNORED_DIRS = new Set(['node_modules', '.nuxt', '.output', 'dist', '.git'])

function walkVueFiles(dir, out = []) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    if (IGNORED_DIRS.has(entry.name)) continue
    const full = join(dir, entry.name)
    if (entry.isDirectory()) walkVueFiles(full, out)
    else if (entry.name.endsWith('.vue')) out.push(full)
  }
  return out
}

describe('Vue SFC <style scoped> selector integrity', () => {
  it('compiles all active .vue SFCs without :global(...) trailing-selector stripping', () => {
    const vueFiles = walkVueFiles(FRONTEND_ROOT)
    expect(vueFiles.length).toBeGreaterThan(100)

    const violations = []
    for (const filePath of vueFiles) {
      const rel = relative(FRONTEND_ROOT, filePath).replaceAll('\\', '/')
      const source = readFileSync(filePath, 'utf8')
      const { descriptor, errors: parseErrors } = parse(source, { filename: rel })
      if (parseErrors.length) {
        violations.push(`${rel}: SFC parse errors: ${parseErrors.map(e => e.message).join('; ')}`)
        continue
      }

      for (let i = 0; i < descriptor.styles.length; i += 1) {
        const styleBlock = descriptor.styles[i]
        if (!styleBlock.scoped) continue

        // Strip CSS comments before checking for `:global(...) <trailing>` patterns that
        // @vue/compiler-sfc silently truncates to the global ancestor alone.
        const commentFree = styleBlock.content.replace(/\/\*[\s\S]*?\*\//g, '')
        const trailingGlobalMatch = commentFree.match(/:global\([^)]*\)\s*[^\s{,)]+/)
        if (trailingGlobalMatch) {
          violations.push(
            `${rel} (style #${i}): scoped :global(...) with trailing selector "${trailingGlobalMatch[0].trim()}" gets stripped by @vue/compiler-sfc`
          )
        }

        const compiled = compileStyle({
          source: styleBlock.content,
          filename: rel,
          id: 'data-v-audit',
          scoped: true,
        })
        if (compiled.errors?.length) {
          violations.push(`${rel} (style #${i}): compileStyle errors: ${compiled.errors.join('; ')}`)
        }
        // Guard against leaking bare theme/root selectors without any trailing local target
        // (what @vue/compiler-sfc emits when it truncates `:global(html[data-theme='dark']) .local`).
        for (const line of compiled.code.split(/\r?\n/)) {
          const openBrace = line.indexOf('{')
          if (openBrace < 0) continue
          const selectorList = line.slice(0, openBrace).trim()
          if (!selectorList || selectorList.startsWith('@')) continue
          for (const rawSel of selectorList.split(',')) {
            const sel = rawSel.trim()
            if (/^(?:html\[data-theme[^\]]*\]|\.dark|\.agent-panel\.is-page-empty)$/.test(sel)) {
              violations.push(`${rel} (style #${i}): compiled scoped CSS leaked bare global selector "${sel}"`)
            }
          }
        }
      }
    }

    expect(violations).toEqual([])
  })
})
