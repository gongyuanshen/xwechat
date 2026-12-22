const ownedMatter = (item, account, id, revision) => {
  if (item?.account !== account || typeof item?.id !== 'string' || !item.id ||
      !Number.isSafeInteger(item.revision) || item.revision < 1 ||
      (id !== undefined && item.id !== id) || (revision !== undefined && item.revision !== revision)) {
    throw new Error('事项响应与当前账号、事项或版本不一致，请刷新列表核对。')
  }
  return item
}

export const useMattersApi = () => {
  const base = `${useApiBase()}/matters`
  const request = (path, account, options = {}) => {
    const { query: extraQuery, ...rest } = options
    const query = extraQuery ? { account, ...extraQuery } : { account }
    return $fetch(`${base}${path}`, { ...rest, query, retry: 0 })
  }
  return {
    list: async (account, { signal, username } = {}) => {
      const hasUsername = username !== undefined && username !== null
      const targetUsername = hasUsername ? String(username).trim() : ''
      if (hasUsername && !targetUsername) {
        throw new Error('会话标识无效，请刷新后核对。')
      }
      const options = {}
      if (signal !== undefined) options.signal = signal
      if (targetUsername) options.query = { username: targetUsername }
      const items = await request('', account, options)
      if (!Array.isArray(items)) throw new Error('事项响应不是列表，请刷新后核对。')
      const owned = items.map(item => ownedMatter(item, account))
      if (targetUsername && owned.some(item => item?.source?.username !== targetUsername)) {
        throw new Error('事项响应与当前会话不一致，请刷新列表核对。')
      }
      return owned
    },
    get: async (account, id, { signal } = {}) =>
      ownedMatter(await request(`/${encodeURIComponent(id)}`, account, signal !== undefined ? { signal } : {}), account, id),
    source: async (account, source, { signal } = {}) => {
      const result = await request('/source', account, {
        method: 'POST',
        body: source,
        ...(signal !== undefined ? { signal } : {}),
      })
      if (result?.username !== source.username || typeof result?.anchor !== 'string' ||
          result.anchor.toLowerCase() !== source.anchor.toLowerCase()) {
        throw new Error('事项响应与请求的原消息不一致，请重新核对。')
      }
      return result
    },
    create: async (account, body) =>
      ownedMatter(await request('', account, { method: 'POST', body }), account, undefined, 1),
    update: async (account, id, body) =>
      ownedMatter(await request(`/${encodeURIComponent(id)}`, account, { method: 'PATCH', body }), account, id, body.revision + 1),
    reschedule: async (account, id, body) =>
      ownedMatter(await request(`/${encodeURIComponent(id)}/reschedule`, account, { method: 'POST', body }), account, id, body.revision + 1),
  }
}
