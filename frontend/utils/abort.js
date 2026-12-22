export const isAbortError = (error, controller = null) => Boolean(
  controller?.signal?.aborted
  || error?.name === 'AbortError'
  || error?.cause?.name === 'AbortError'
  || error?.message === 'This operation was aborted'
)
