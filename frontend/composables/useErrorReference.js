import { ref } from 'vue'
import { errorReferenceQuery } from '~/lib/error-reference'

const standaloneRequest = ref(null)

export const useErrorReference = () => {
  const request = typeof useState === 'function' ? useState('error-reference-request', () => null) : standaloneRequest

  const openErrorReference = (code = '', message = '') => {
    request.value = { query: errorReferenceQuery(code, message) }
  }

  const closeErrorReference = () => {
    request.value = null
  }

  return {
    request,
    openErrorReference,
    closeErrorReference,
  }
}
