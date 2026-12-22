import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { webcrypto } from 'node:crypto'
import { applyBrowserIncrement, CHAT_EXPORT_BASELINE_FILE, saveQueuedBrowserIncrement, sha256Bytes } from '../lib/chat/browser-incremental-export'

const PENDING = '.wechat-chat-export-pending-job1'
const encode = value => new TextEncoder().encode(value)
const missing = () => new DOMException('no file', 'NotFoundError')

class Folder {
  constructor(name, writes = [], prefix = '') {
    this.name = name
    this.kind = 'directory'
    this.writes = writes
    this.files = new Map()
    this.children = new Map()
    this.prefix = prefix
  }
  async getDirectoryHandle(name, { create = false } = {}) {
    if (this.files.has(name)) throw new DOMException('not a directory', 'TypeMismatchError')
    if (!this.children.has(name)) {
      if (!create) throw missing()
      this.children.set(name, new Folder(name, this.writes, this.prefix + name + '/'))
      this.writes.push('mkdir:' + this.prefix + name)
    }
    return this.children.get(name)
  }
  async getFileHandle(name, { create = false } = {}) {
    if (this.children.has(name)) throw new DOMException('not a file', 'TypeMismatchError')
    if (!this.files.has(name)) {
      if (!create) throw missing()
      this.files.set(name, new Uint8Array())
      this.onCreateFile?.(name)
    }
    return {
      getFile: async () => new Blob([this.files.get(name)]),
      createWritable: async () => {
        const chunks = []
        return {
          write: async bytes => { chunks.push(Buffer.from(bytes)) },
          close: async () => {
            this.writes.push('write:' + this.prefix + name)
            this.files.set(name, Buffer.concat(chunks))
          },
          abort: async () => {},
        }
      },
    }
  }
  async *values() {
    yield* this.files.values()
    yield* this.children.values()
  }
  async *entries() {
    for (const name of this.files.keys()) yield [name, { name, kind: 'file' }]
    yield* this.children
  }
  async removeEntry(name) {
    const child = this.children.get(name)
    if (child) {
      if (child.children.size || child.files.size) throw new DOMException('not empty', 'InvalidModificationError')
      this.children.delete(name)
    } else if (!this.files.delete(name)) throw missing()
    this.writes.push('delete:' + this.prefix + name)
  }
  async text(name) {
    return (await (await this.getFileHandle(name)).getFile()).text()
  }
}

beforeEach(() => {
  vi.stubGlobal('crypto', webcrypto)
  vi.stubGlobal('navigator', { locks: { request: vi.fn(async (_name, _options, callback) => callback()) } })
})
afterEach(() => vi.unstubAllGlobals())

const fixture = async ({ old = null, failCommit = false, receipt, failMedia = false, unchanged = {},
  path = 'media/image/photo', layout, baselineLayout = layout } = {}) => {
  const parent = new Folder('Downloads')
  const root = await parent.getDirectoryHandle('archive', { create: true })
  const data = encode('abcd')
  const next = encode(JSON.stringify({ files: { [path]: {}, ...unchanged }, config: { directoryLayout: baselineLayout } }))
  const dataSha = await sha256Bytes(data)
  const resultSha = await sha256Bytes(next)
  const previousSha = old ? await sha256Bytes(old) : null
  if (old) root.files.set(CHAT_EXPORT_BASELINE_FILE, old)
  const files = [{ fileId: 'img', path, size: data.byteLength, sha256: dataSha }]
  const manifest = {
    folderName: 'archive',
    files,
    stale: [],
    state: { fileId: 'base', path: CHAT_EXPORT_BASELINE_FILE, size: next.byteLength, sha256: resultSha, unchanged: false },
    previousBaselineSha256: previousSha,
    resultBaselineSha256: resultSha,
    ...(layout === undefined ? {} : { directoryLayout: layout }),
  }
  const fetcher = vi.fn(async (url, options) => {
    const pathname = new URL(url, 'http://localhost').pathname
    expect(url).toContain('?account=owner')
    if (pathname.endsWith('/files')) return Response.json({ manifest })
    if (pathname.endsWith('/files/base')) return new Response(next)
    if (pathname.endsWith('/files/img')) return new Response(failMedia ? encode('dcba') : data)
    if (!pathname.endsWith('/commit')) throw new Error('unexpected request: ' + url)
    expect(options.method).toBe('POST')
    expect(JSON.parse(options.body)).toEqual({ state_sha256: resultSha })
    expect(await root.text(CHAT_EXPORT_BASELINE_FILE)).toBe(new TextDecoder().decode(next))
    expect(root.children.has(PENDING)).toBe(false)
    root.writes.push('commit')
    if (failCommit) return new Response(null, { status: 502 })
    return receipt ?? Response.json({ status: 'success' })
  })
  vi.stubGlobal('fetch', fetcher)
  const controller = new AbortController()
  const save = (selected = parent, signal = controller.signal) => saveQueuedBrowserIncrement({
    apiBase: '/api', account: 'owner', exportId: 'job1', selected, signal,
  })
  parent.writes.length = 0
  return { root, manifest, parent, save, fetcher, controller, allowCommit: () => { failCommit = false; receipt = undefined } }
}

describe('浏览器后台增量文件提交', () => {
  it.each(['', '{', '{}', '{"status":"error"}'])('HTTP 200 无有效回执时保留目录，手动重试只重新确认：%s', async body => {
    const { root, save, allowCommit } = await fixture({ receipt: new Response(body) })
    await expect(save()).rejects.toThrow('保存确认未完成')
    expect(root.writes.filter(entry => entry === 'commit')).toHaveLength(1)
    allowCommit()
    root.writes.length = 0
    await save()
    expect(root.writes).toEqual(['commit'])
  })

  it.each([
    ['by-type', 'texts/report_123456789a.html'],
    ['by-type', 'images/image.png'],
    ['root-by-conversation', 'chat-report_123456789a.html'],
    ['by-conversation', 'conversations/report_123456789a/media/images/image.png'],
  ])('验证并保存布局 %s 的受管理路径 %s', async (layout, path) => {
    const { root, save } = await fixture({ layout, path })
    await save(root)
    expect(root.writes).toContain('write:archive/' + path)
    expect(root.writes.at(-1)).toBe('commit')
  })

  it('在写文件前拒绝目录布局与基线不一致或任意根目录文件', async () => {
    const wrong = await fixture({ layout: 'by-type', baselineLayout: 'by-conversation' })
    await expect(wrong.save(wrong.root)).rejects.toThrow('目录布局与任务不一致')
    expect(wrong.root.writes).toEqual([])
    const unsafe = await fixture({ layout: 'root-by-conversation', path: 'personal-notes.html' })
    await expect(unsafe.save(unsafe.root)).rejects.toThrow('清单无效')
    expect(unsafe.root.writes).toEqual([])
    const old = await fixture({ path: 'chat-report_123456789a.html' })
    await expect(old.save(old.root)).rejects.toThrow('清单无效')
    expect(old.root.writes).toEqual([])
  })

  it('首次写入时先标记任务，最后写基线并以实际 SHA 提交；丢确认后只重发确认', async () => {
    const { allowCommit, fetcher, root, save } = await fixture({ failCommit: true })
    await expect(save()).rejects.toThrow('502')
    expect(root.writes).toEqual([
      'mkdir:archive/' + PENDING,
      'mkdir:archive/' + PENDING + '/new-0',
      'mkdir:archive/media',
      'mkdir:archive/media/image',
      'write:archive/media/image/photo',
      'mkdir:archive/' + PENDING + '/state',
      'write:archive/' + CHAT_EXPORT_BASELINE_FILE,
      'delete:archive/' + PENDING + '/new-0',
      'delete:archive/' + PENDING + '/state',
      'delete:archive/' + PENDING,
      'commit',
    ])
    allowCommit()
    root.writes.length = 0
    await save(root)
    expect(root.writes).toEqual(['commit'])
    expect(fetcher.mock.calls.filter(([url]) => url.includes('/files/img?'))).toHaveLength(1)
    expect(navigator.locks.request).toHaveBeenCalledTimes(2)
  })

  it.each(['valid', 'rolled back baseline', 'replaced file', 'missing directory', 'pending marker'])(
    '只确认模式读回原结果，不下载文件，不改写目录：%s', async scenario => {
      const { parent, root, save, manifest } = await fixture()
      await save()
      if (scenario === 'rolled back baseline') root.files.delete(CHAT_EXPORT_BASELINE_FILE)
      if (scenario === 'replaced file') {
        const image = await (await root.getDirectoryHandle('media')).getDirectoryHandle('image')
        image.files.set('photo', encode('dcba'))
      }
      if (scenario === 'missing directory') parent.children.delete(root.name)
      if (scenario === 'pending marker') await root.getDirectoryHandle(PENDING, { create: true })
      root.writes.length = 0
      const readFile = vi.fn().mockRejectedValue(new Error('must not download in confirm-only mode'))
      const confirm = vi.fn().mockResolvedValue()
      const retry = applyBrowserIncrement({
        manifest, exportId: 'job1', selected: parent, signal: new AbortController().signal,
        readFile, confirm, confirmOnly: true,
      })
      if (scenario === 'valid') {
        await retry
        expect(confirm).toHaveBeenCalledExactlyOnceWith(manifest.resultBaselineSha256)
      } else {
        await expect(retry).rejects.toThrow(/未重新确认|未找到原来的增量目录/)
        expect(confirm).not.toHaveBeenCalled()
      }
      expect(root.writes).toEqual([])
      expect(readFile).not.toHaveBeenCalled()
    },
  )

  it('拒绝同名目录的新基线，以及初次保存时非空但无基线的目录', async () => {
    const { root, save } = await fixture({ old: encode('{"files":{}}') })
    root.files.set(CHAT_EXPORT_BASELINE_FILE, encode('{"files":{},"updatedAt":"newer"}'))
    await expect(save(root)).rejects.toThrow('基线已变更')
    expect(root.writes).toEqual([])
    const fresh = await fixture()
    fresh.root.files.set('notes.txt', encode('user file'))
    await expect(fresh.save()).rejects.toThrow('必须为空')
    expect(fresh.root.writes).toEqual([])
  })

  it('拒绝覆盖未受管理的已有文件，不删除旧基线没有记录的路径', async () => {
    const { manifest, root, save } = await fixture({ old: encode('{"files":{}}') })
    const media = await root.getDirectoryHandle('media', { create: true })
    const image = await media.getDirectoryHandle('image', { create: true })
    image.files.set('photo', encode('user'))
    root.writes.length = 0
    await expect(save(root)).rejects.toThrow('未受管理')
    manifest.stale = ['media/image/some-other-photo']
    await expect(save(root)).rejects.toThrow('旧基线未记录')
    expect(await image.text('photo')).toBe('user')
    expect(root.writes).toEqual([])
  })

  it('旧基线的受管理文件如果被替换成目录，不会删除这个目录', async () => {
    const { manifest, root, save } = await fixture({ old: encode('{"files":{"media/image/stale":{}}}') })
    manifest.stale = ['media/image/stale']
    const media = await root.getDirectoryHandle('media', { create: true })
    const image = await media.getDirectoryHandle('image', { create: true })
    const userDir = await image.getDirectoryHandle('stale', { create: true })
    root.writes.length = 0
    await expect(save(root)).rejects.toThrow('not a file')
    expect(await image.getDirectoryHandle('stale')).toBe(userDir)
    expect(root.writes).toEqual([])
  })

  it('相同长度的坏附件不会写入；重选已部分写入的目录只认领同一任务和确切摘要', async () => {
    const bad = await fixture({ failMedia: true })
    await expect(bad.save()).rejects.toThrow('文件校验失败')
    expect(bad.root.writes).toEqual(['mkdir:archive/' + PENDING])
    expect(bad.root.files.has(CHAT_EXPORT_BASELINE_FILE)).toBe(false)

    const { root, save } = await fixture()
    const media = await root.getDirectoryHandle('media', { create: true })
    const image = await media.getDirectoryHandle('image', { create: true })
    image.files.set('photo', encode('abcd'))
    const other = '.wechat-chat-export-pending-other'
    await root.getDirectoryHandle(other, { create: true })
    await expect(save(root)).rejects.toThrow('另一个')
    await root.removeEntry(other)
    const marker = await root.getDirectoryHandle(PENDING, { create: true })
    await marker.getDirectoryHandle('new-0', { create: true })
    image.files.set('photo', encode('dcba'))
    await expect(save(root)).rejects.toThrow('未受管理')
    image.files.set('photo', encode('abcd'))
    await save(root)
    expect(root.children.has(PENDING)).toBe(false)
  })

  it('没有对应写入意图的空文件不会被认领，未知任务标记内容不会被删除', async () => {
    const { root, save } = await fixture()
    const marker = await root.getDirectoryHandle(PENDING, { create: true })
    const media = await root.getDirectoryHandle('media', { create: true })
    const image = await media.getDirectoryHandle('image', { create: true })
    image.files.set('photo', new Uint8Array())
    await expect(save()).rejects.toThrow('未受管理')
    const unrelated = await marker.getDirectoryHandle('unrelated', { create: true })
    await expect(save()).rejects.toThrow('未知内容')
    expect(await marker.getDirectoryHandle('unrelated')).toBe(unrelated)
    expect(await image.text('photo')).toBe('')
  })

  it('附件及首次基线在创建占位文件时被中止，重新选择同目录可继续', async () => {
    const { root, save, controller } = await fixture()
    const media = await root.getDirectoryHandle('media', { create: true })
    const image = await media.getDirectoryHandle('image', { create: true })
    const ownMarker = await root.getDirectoryHandle(PENDING, { create: true })
    image.onCreateFile = () => controller.abort()
    await expect(save(root)).rejects.toMatchObject({ name: 'AbortError' })
    expect(await image.text('photo')).toBe('')
    expect(ownMarker.children.has('new-0')).toBe(true)
    expect(root.files.has(CHAT_EXPORT_BASELINE_FILE)).toBe(false)

    const next = new AbortController()
    root.onCreateFile = (name) => {
      if (name === CHAT_EXPORT_BASELINE_FILE) next.abort()
    }
    await expect(save(root, next.signal)).rejects.toMatchObject({ name: 'AbortError' })
    expect(await root.text(CHAT_EXPORT_BASELINE_FILE)).toBe('')
    expect(ownMarker.children.has('state')).toBe(true)
    expect(await image.text('photo')).toBe('abcd')

    await save(root, new AbortController().signal)
    expect(root.children.has(PENDING)).toBe(false)
    expect(await root.text(CHAT_EXPORT_BASELINE_FILE)).not.toBe('')
  })

  it('目录已保存但资产被替换为同长度文件时不发送确认', async () => {
    const { root, fetcher, save } = await fixture({ failCommit: true })
    await expect(save()).rejects.toThrow('502')
    const media = await root.getDirectoryHandle('media')
    ;(await media.getDirectoryHandle('image')).files.set('photo', encode('dcba'))
    await expect(save(root)).rejects.toThrow('不完整')
    expect(fetcher.mock.calls.filter(([url]) => url.includes('/commit?'))).toHaveLength(1)
  })

  it('未变更的受管理文件缺失或尺寸不符时，不确认候选目录，也不重新下载', async () => {
    const { root, fetcher, save } = await fixture({
      old: encode('{"files":{"index.html":{"size":4}}}'),
      failCommit: true,
      unchanged: { 'index.html': { size: 4 } },
    })
    await expect(save()).rejects.toThrow('未重写的受管理文件')
    expect(root.children.has(PENDING)).toBe(false)
    expect(root.writes).toEqual([])

    root.files.set('index.html', encode('keep'))
    await expect(save()).rejects.toThrow('502')
    root.files.set('index.html', encode('wrong size'))
    await expect(save()).rejects.toThrow('未重写的受管理文件')
    expect(fetcher.mock.calls.filter(([url]) => url.includes('/files/img?'))).toHaveLength(1)
    expect(fetcher.mock.calls.filter(([url]) => url.includes('/commit?'))).toHaveLength(1)
  })
})


it('attributes denied writes to the exact file and skips a verified prior write on retry', async () => {
  const { root, fetcher, save } = await fixture()
  const original = Folder.prototype.getFileHandle
  const deny = vi.spyOn(Folder.prototype, 'getFileHandle').mockImplementation(async function (name, options) {
    const handle = await original.call(this, name, options)
    if (name === 'photo' && options?.create) {
      handle.createWritable = async () => { throw new DOMException('denied', 'NotAllowedError') }
    }
    return handle
  })
  try {
    await expect(save()).rejects.toMatchObject({ browserWrite: { fileId: 'img', message: 'denied' } })
  } finally {
    deny.mockRestore()
  }
  const folder = await (await root.getDirectoryHandle('media')).getDirectoryHandle('image')
  folder.files.set('photo', encode('abcd'))
  fetcher.mockClear()
  await save()
  expect(fetcher.mock.calls.some(([url]) => url.includes('/files/img'))).toBe(false)
  expect(root.writes).toContain('commit')
})
