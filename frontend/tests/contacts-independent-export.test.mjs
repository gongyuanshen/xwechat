import test from 'node:test'
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import vm from 'node:vm'

const source = readFileSync(new URL('../pages/contacts.vue', import.meta.url), 'utf8')
const base64Start = source.indexOf('const exportContentBase64 =')
const start = source.indexOf('const writeWebExportFile =')
const end = source.indexOf('\nconst exportContactsInWeb =', start)
const webEnd = source.indexOf('\n  const fmt = String(exportFormat.value', end)
const handler = source.slice(start, end)
const vcfWebExportModule = `${source.slice(base64Start, webEnd)}\n  throw new Error('unexpected non-vcf format')\n}`

async function writeWithSeal(sealed) {
  const written = new Map()
  let calls = 0
  const context = {
    exportFolderHandle: { value: { async getFileHandle(name) {
      assert.equal(typeof name, 'string', 'export attempted an absent signature filename')
      return { async createWritable() { return {
        async write(content) { written.set(name, content) }, async close() {},
      } } }
    } } },
    $fetch: async () => { calls += 1; return sealed }, apiBase: '',
    exportContentBase64: async content => Buffer.from(content).toString('base64'),
    exportContentFromBase64: content => Buffer.from(content, 'base64').toString(),
  }
  vm.createContext(context)
  await vm.runInContext(`${handler}\nwriteWebExportFile({fileName: 'contacts.json', content: 'payload'})`, context)
  return { written, calls }
}

async function runWebVcfExport({
  vcardResult,
  vcardError = null,
  keyword = '多号',
  selection = { preview_id: 'preview-hash-001', selected_usernames: ['wxid_multi'] },
  contactTypes = { friends: true },
}) {
  const written = new Map()
  const vcardRequests = []
  const sealRequests = []
  const context = {
    TextEncoder,
    Uint8Array,
    btoa: str => Buffer.from(str, 'binary').toString('base64'),
    atob: str => Buffer.from(str, 'base64').toString('binary'),
    crypto: { randomUUID: () => '12345678-aaaa-bbbb-cccc-000000000000' },
    selectedAccount: { value: 'wxid_owner' },
    searchKeyword: { value: keyword },
    exportFolder: { value: '浏览器目录：vcf-out' },
    exportFolderHandle: { value: { async getFileHandle(name) {
      return { async createWritable() { return {
        async write(content) { written.set(name, content) }, async close() {},
      } } }
    } } },
    apiBase: '/api',
    safeExportPart: value => String(value || '').trim(),
    buildExportTimestamp: () => '20261216_080000',
    buildContactTypePayload: () => contactTypes,
    api: {
      async contactVcards(payload) {
        vcardRequests.push(JSON.parse(JSON.stringify(payload)))
        if (vcardError) throw vcardError
        return vcardResult
      },
    },
    $fetch: async (url, options) => {
      sealRequests.push({ url, options: JSON.parse(JSON.stringify(options)) })
      const rawBytes = Buffer.from(options.body.content_base64, 'base64')
      const digest = createHash('sha256').update(rawBytes).digest('hex')
      return {
        integrityFormat: 'xwechat-sha256',
        checksumsFileName: `${options.body.file_name}.checksums.json`,
        checksums: JSON.stringify({
          format: 'xwechat-sha256',
          files: [{ path: options.body.file_name, size: rawBytes.length, sha256: digest }],
        }),
        protectedContentBase64: rawBytes.toString('base64'),
      }
    },
    selection,
    assertCurrent: () => {},
  }
  vm.createContext(context)
  try {
    const result = await vm.runInContext(
      `${vcfWebExportModule}\nexportContactsInWeb(selection, assertCurrent)`,
      context,
    )
    return { result, error: null, written, vcardRequests, sealRequests }
  } catch (error) {
    return { result: null, error, written, vcardRequests, sealRequests }
  }
}

test('browser independent export writes payload and checksum without signature files', async () => {
  const result = await writeWithSeal({ integrityFormat: 'xwechat-sha256',
    checksumsFileName: 'contacts.json.checksums.json', checksums: '{"format":"xwechat-sha256"}' })
  assert.deepEqual([...result.written.keys()], ['contacts.json', 'contacts.json.checksums.json'])
  assert.equal(result.written.get('contacts.json'), 'payload')
  assert.equal(result.calls, 1)
})

test('web VCF export preserves multi-phone CRLF/UTF-8 bytes identically to backend output and seals SHA-256', async () => {
  const backendVcf = [
    'BEGIN:VCARD',
    'VERSION:4.0',
    'UID:urn:uuid:11111111-2222-5333-8444-555555555555',
    'FN:多号好友🌿',
    'NOTE:中文备注\\,分号\\;换行\\n第二行',
    'TEL;VALUE=text:13800138000',
    'TEL;VALUE=text:13900139000',
    'TEL;VALUE=text:+86 137-0013-7000',
    'END:VCARD',
    '',
  ].join('\r\n')
  const expectedBytes = Buffer.from(backendVcf, 'utf8')
  const expectedSha256 = createHash('sha256').update(expectedBytes).digest('hex')

  const { result, error, written, vcardRequests, sealRequests } = await runWebVcfExport({
    vcardResult: { account: 'wxid_owner', count: 1, content: backendVcf },
  })
  assert.equal(error, null)

  assert.deepEqual(vcardRequests, [{
    preview_id: 'preview-hash-001',
    selected_usernames: ['wxid_multi'],
    account: 'wxid_owner',
    source: 'auto',
    keyword: '多号',
    contact_types: { friends: true },
  }])
  assert.equal(sealRequests.length, 1)
  assert.equal(sealRequests[0].url, '/chat/contacts/export/seal')

  const vcfFileName = 'contacts_wxid_owner_20261216_080000_12345678.vcf'
  const checksumsFileName = `${vcfFileName}.checksums.json`
  assert.deepEqual([...written.keys()], [vcfFileName, checksumsFileName])
  assert.equal(result.count, 1)
  assert.equal(result.outputPath, `浏览器目录：vcf-out/${vcfFileName}`)

  const writtenBytes = Buffer.from(written.get(vcfFileName))
  assert.equal(Buffer.compare(writtenBytes, expectedBytes), 0)
  const manifest = JSON.parse(written.get(checksumsFileName))
  assert.deepEqual(manifest.files, [{ path: vcfFileName, size: expectedBytes.length, sha256: expectedSha256 }])
})

test('web VCF export rejects invalid phone 422 from backend without writing files or sealing', async () => {
  const { result, error, written, sealRequests } = await runWebVcfExport({
    vcardError: new Error('所选好友的电话字段格式不正确：错号好友（电话字段包含无效号码片段：bad-phone），请核对后重新选择。'),
  })
  assert.equal(result, null)
  assert.match(error?.message || '', /电话字段包含无效号码片段：bad-phone/)
  assert.equal(written.size, 0)
  assert.equal(sealRequests.length, 0)
})

test('web VCF export forwards selection.keyword instead of active searchKeyword for cross-keyword selections', async () => {
  const vcf = [
    'BEGIN:VCARD',
    'VERSION:4.0',
    'UID:urn:uuid:11111111-2222-5333-8444-555555555551',
    'FN:张三',
    'END:VCARD',
    'BEGIN:VCARD',
    'VERSION:4.0',
    'UID:urn:uuid:11111111-2222-5333-8444-555555555552',
    'FN:李四',
    'END:VCARD',
    '',
  ].join('\r\n')
  const { result, error, written, vcardRequests } = await runWebVcfExport({
    keyword: '李',
    selection: {
      preview_id: 'cross-kw-preview',
      selected_usernames: ['wxid_zhang', 'wxid_li'],
      keyword: '',
    },
    vcardResult: { account: 'wxid_owner', count: 2, content: vcf },
  })
  assert.equal(error, null)
  assert.equal(result.count, 2)
  assert.deepEqual(vcardRequests, [{
    preview_id: 'cross-kw-preview',
    selected_usernames: ['wxid_zhang', 'wxid_li'],
    keyword: '',
    account: 'wxid_owner',
    source: 'auto',
    contact_types: { friends: true },
  }])
  const vcfFileName = 'contacts_wxid_owner_20261216_080000_12345678.vcf'
  assert.equal(Buffer.compare(Buffer.from(written.get(vcfFileName)), Buffer.from(vcf, 'utf8')), 0)
})
