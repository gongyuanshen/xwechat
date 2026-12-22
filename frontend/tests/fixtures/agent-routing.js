export const agentSettings = (profiles, selection) => ({
  profiles: profiles.map(p => ({ revision: 1, ...p })),
  routing: { version: 1, errors: {}, bindings: {}, effective: selection ? {
    agent: { revision: 1, ...selection }, library: { revision: 1, ...selection },
  } : {} },
})

export const approvals = (scope, ...profiles) => ({ ...scope, targets: profiles.map(profile_id => ({
  profile_id, revision: 1, recipient: 'fixture', granted: true,
})) })

export function agentModelFixture(profiles, initial) {
  let version = 1, current = initial
  return (path, options) => {
    if (path === '/permissions') return approvals(options.query, ...profiles.map(p => p.id))
    if (path === '/settings/preview') return { proof: String(version), impacts: [] }
    if (options.method === 'PUT') {
      if (options.body.proof !== String(version)) throw new Error('Synthetic selection is out of date')
      current = options.body.bindings.agent
      return { version: ++version }
    }
    const view = agentSettings(profiles, initial)
    view.routing.version = version
    if (current) {
      view.routing.bindings.agent = { revision: 1, ...current }
      view.routing.effective.agent = view.routing.bindings.agent
    }
    return view
  }
}
