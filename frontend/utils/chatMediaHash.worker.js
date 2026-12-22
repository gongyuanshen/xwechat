export const MEDIA_HASH_CHUNK_SIZE = 512 * 1024

let cachedMd5Module = null

async function loadMd5() {
  if (!cachedMd5Module) {
    const mod = await import('node-forge/lib/md5.js')
    cachedMd5Module = mod.default || mod
  }
  return cachedMd5Module
}

// MD5 here is the checksum recorded in the file message, not a signature.
export async function verifyFileBlobChunks(
  candidate,
  proof,
  signal,
  { chunkSize = MEDIA_HASH_CHUNK_SIZE } = {},
) {
  signal?.throwIfAborted?.()
  if (!proof || !/^[0-9a-f]{32}$/.test(String(proof.digest || ''))) {
    throw new Error('缺少可信摘要，无法核实原件')
  }
  if (!candidate || typeof candidate.size !== 'number' || typeof candidate.slice !== 'function') {
    throw new Error('待核对的文件内容无效，已停止保存')
  }
  if (proof.size !== null && proof.size !== undefined && candidate.size !== proof.size) {
    throw new Error('文件大小与原消息不符，已停止保存')
  }
  const effectiveChunkSize = Number.isInteger(chunkSize) && chunkSize > 0 ? chunkSize : MEDIA_HASH_CHUNK_SIZE
  const md5 = await loadMd5()
  const digest = md5.create()
  const chunks = []
  let totalBytes = 0
  for (let offset = 0; offset < candidate.size; offset += effectiveChunkSize) {
    signal?.throwIfAborted?.()
    const bytes = new Uint8Array(await candidate.slice(offset, offset + effectiveChunkSize).arrayBuffer())
    signal?.throwIfAborted?.()
    for (let i = 0; i < bytes.length; i += 16384) {
      digest.update(String.fromCharCode(...bytes.subarray(i, i + 16384)))
    }
    totalBytes += bytes.byteLength
    // A picked File can be replaced. Keep only a snapshot of exactly the bytes hashed.
    chunks.push(new Blob([bytes]))
  }
  signal?.throwIfAborted?.()
  if (proof.size !== null && proof.size !== undefined && totalBytes !== proof.size) {
    throw new Error('文件大小与原消息不符，已停止保存')
  }
  if (digest.digest().toHex() !== proof.digest) {
    throw new Error('文件摘要与原消息不符，已停止保存')
  }
  return new Blob(chunks, { type: 'application/octet-stream' })
}

export async function handleVerifyWorkerMessage(event, postMessage) {
  const payload = event?.data
  const id = payload?.id
  try {
    const blob = await verifyFileBlobChunks(payload?.candidate, payload?.proof, undefined, {
      chunkSize: payload?.chunkSize,
    })
    postMessage({ id, ok: true, blob })
  } catch (err) {
    postMessage({
      id,
      ok: false,
      name: err?.name || 'Error',
      error: err?.message || '文件摘要核对失败，已停止保存',
    })
  }
}

const isDedicatedWorker =
  typeof DedicatedWorkerGlobalScope !== 'undefined'
  && typeof self !== 'undefined'
  && self instanceof DedicatedWorkerGlobalScope

if (isDedicatedWorker) {
  self.addEventListener('message', (event) => {
    void handleVerifyWorkerMessage(event, (message) => self.postMessage(message))
  })
}
