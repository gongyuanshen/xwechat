export const useLocalAccelerationApi = () => {
  const api = useAiApi()
  return {
    status: (account, options = {}) => api.request(
      `/local-acceleration/status${account ? `?account=${encodeURIComponent(account)}` : ''}`,
      { timeout: 10_000, retry: 0, ...(options?.signal ? { signal: options.signal } : {}) },
    ),
    recheck: () => api.request('/local-acceleration/recheck', { method: 'POST', timeout: 15_000, retry: 0 }),
    validate: body => api.request('/local-acceleration/validate', { method: 'POST', body, timeout: 15_000, retry: 0 }),
    cancel: id => api.request(`/local-acceleration/validate/${encodeURIComponent(id)}/cancel`, { method: 'POST', timeout: 10_000, retry: 0 }),
    component: (backend, action, body, account) => api.request(`/local-acceleration/components/${backend}/${action}${account ? `?account=${encodeURIComponent(account)}` : ''}`, { method: 'POST', ...(body ? { body } : {}), timeout: 15_000, retry: 0 }),
    save: (feature, account, body) => api.request(feature === 'ocr' ? '/local-acceleration/ocr/settings' : `/local-search/settings?account=${encodeURIComponent(account)}`, { method: 'PUT', body, timeout: 15_000, retry: 0 }),
    events: (account, callback, after, onDisconnected) => api.localAccelerationEvents(account, callback, after, onDisconnected),
  }
}

export const accelerationBackendLabel = backend => ({ dml: 'AMD DirectML', cuda: 'NVIDIA CUDA', cpu: 'CPU' })[backend] || backend

export const formatDurationMs = ms => {
  if (typeof ms !== 'number' || !Number.isFinite(ms) || ms < 0) return ''
  if (ms < 1000) return `${Math.round(ms)} ms`
  if (ms < 10000) return `${(ms / 1000).toFixed(2)}s`
  return `${(ms / 1000).toFixed(1)}s`
}

export const accelerationGpuRatio = evidence => {
  if (!evidence) return null
  const gpu = Number(evidence.gpu_nodes)
  const cpu = Number(evidence.cpu_nodes)
  if (!Number.isFinite(gpu) || gpu <= 0) return null
  const safeCpu = Number.isFinite(cpu) && cpu > 0 ? cpu : 0
  if (safeCpu === 0) return { pct: 100, gpuNodes: gpu, cpuNodes: 0 }
  const pct = Math.min(99, Math.max(1, Math.round((gpu / (gpu + safeCpu)) * 100)))
  return { pct, gpuNodes: gpu, cpuNodes: safeCpu }
}

export const accelerationRuntimeText = runtime => {
  if (!runtime?.actual_device) return '尚未运行'
  const previous = runtime.active === false ? '上次运行：' : ''
  const elapsed = formatDurationMs(runtime.elapsed_ms)
  const duration = elapsed ? ` · ${elapsed}` : ''
  if (runtime.using_fallback) return `${previous}已改用 CPU${runtime.reason ? ` · ${runtime.reason}` : ''}${duration}`
  const device = runtime.device_name || ({ cpu: 'CPU', cuda: 'NVIDIA GPU', dml: 'AMD DirectML' })[runtime.actual_device] || runtime.actual_device
  let partition = ''
  if (runtime.actual_device !== 'cpu' && runtime.evidence?.cpu_nodes > 0) {
    const ratio = accelerationGpuRatio(runtime.evidence)
    partition = ratio ? ` · GPU 执行（${ratio.pct}% 算子在显卡）` : ' · GPU + 部分 CPU'
  }
  return `${previous}${device}${partition}${runtime.reason ? ` · ${runtime.reason}` : ''}${duration}`
}

export const accelerationRuntimeBadge = runtime => {
  if (!runtime?.actual_device) {
    return { tone: 'idle', label: '尚未运行', detail: '尚未运行' }
  }
  const detail = accelerationRuntimeText(runtime)
  const elapsed = formatDurationMs(runtime.elapsed_ms)
  if (runtime.using_fallback) {
    return { tone: 'fallback', label: elapsed ? `已回退 CPU · ${elapsed}` : '已回退 CPU', detail }
  }
  if (runtime.actual_device !== 'cpu') {
    const ratio = accelerationGpuRatio(runtime.evidence)
    const ratioPart = ratio && ratio.cpuNodes > 0 ? ` ${ratio.pct}%` : ''
    const base = `GPU${ratioPart}`
    return { tone: 'gpu', label: elapsed ? `${base} · ${elapsed}` : `${base} 加速`, detail }
  }
  return { tone: 'cpu', label: elapsed ? `CPU · ${elapsed}` : 'CPU', detail }
}

export const summarizeAccelerationStatus = (snapshot, { featureId = '' } = {}) => {
  if (!snapshot) return null
  const hardware = snapshot.hardware || {}
  const devices = Array.isArray(hardware.devices) ? hardware.devices : []
  const eligible = devices.filter(d => d.eligible)
  const components = snapshot.components || {}
  const features = Array.isArray(snapshot.features) ? snapshot.features : []
  const jobs = Array.isArray(snapshot.jobs) ? snapshot.jobs : []
  const scopedFeatures = featureId
    ? features.filter(item => item.id === featureId)
    : features.filter(item => ['ocr', 'search'].includes(item.id))

  if (hardware.status === 'error') {
    return {
      tone: 'error',
      badge: '检测失败',
      pill: '本地加速 · 检测失败',
      title: '显卡检测失败',
      detail: hardware.error || '请重新检测本机显卡',
      gpuName: '',
    }
  }
  if (hardware.status === 'unsupported') {
    return {
      tone: 'muted',
      badge: '仅 CPU',
      pill: '本地加速 · 仅 CPU',
      title: '当前平台使用 CPU 运行',
      detail: hardware.error || '当前系统不支持本地 GPU 加速',
      gpuName: '',
    }
  }
  if (hardware.status === 'detecting' || hardware.status === 'unverified') {
    return {
      tone: 'muted',
      badge: hardware.status === 'detecting' ? '检测中' : '未检测',
      pill: hardware.status === 'detecting' ? '正在检测显卡…' : '本地加速',
      title: hardware.status === 'detecting' ? '正在检测本机显卡…' : '尚未检测显卡',
      detail: '检测完成后将显示可用加速状态',
      gpuName: '',
    }
  }

  const matchedForFeature = feature => {
    const backends = (feature.supported_backends || []).filter(b => ['cuda', 'dml'].includes(b))
    return backends.flatMap(backend => eligible
      .filter(d => d.vendor === (backend === 'cuda' ? 'nvidia' : 'amd'))
      .map(device => ({ backend, device })))
  }

  const allCandidates = scopedFeatures.flatMap(f => matchedForFeature(f).map(c => ({ feature: f, ...c })))
  const primaryGpu = allCandidates[0]?.device || eligible[0] || null
  const gpuName = primaryGpu?.name || ''

  if (!eligible.length || (featureId && !allCandidates.length)) {
    return {
      tone: 'muted',
      badge: 'CPU',
      pill: '本地加速 · CPU',
      title: '当前使用 CPU 运行',
      detail: eligible.length ? '当前功能暂未接入本机显卡，自动使用 CPU' : '未发现可参与本地加速的独立显卡',
      gpuName,
    }
  }

  const allCpuMode = scopedFeatures.length > 0 && scopedFeatures.every(f => f.settings?.device === 'cpu')
  if (allCpuMode) {
    return {
      tone: 'muted',
      badge: '仅 CPU',
      pill: '本地加速 · 仅 CPU',
      title: '已切换为仅使用 CPU',
      detail: `已发现 ${gpuName}，需要时可重新开启自动加速`,
      gpuName,
    }
  }

  const activeGpuFeature = scopedFeatures.find(f => f.runtime?.active && f.runtime?.actual_device && f.runtime.actual_device !== 'cpu')
  if (activeGpuFeature) {
    const activeName = activeGpuFeature.runtime.device_name || gpuName
    return {
      tone: 'gpu',
      badge: 'GPU 运行中',
      pill: `GPU 加速中 · ${activeName}`,
      title: activeName,
      detail: `${activeGpuFeature.name}正在使用显卡执行`,
      gpuName: activeName,
    }
  }

  const fallbackFeature = scopedFeatures.find(f => f.runtime?.using_fallback)
  if (fallbackFeature) {
    return {
      tone: 'warning',
      badge: '已回退 CPU',
      pill: '本地加速 · 已回退 CPU',
      title: `${gpuName} 已回退 CPU`,
      detail: fallbackFeature.runtime?.reason || '上次执行发生显卡异常，已自动回退 CPU',
      gpuName,
    }
  }

  const busyComponent = allCandidates.find(c => ['queued', 'running', 'pausing'].includes(components[c.backend]?.job?.status))
  const busyValidation = jobs.find(j => ['queued', 'running', 'validating'].includes(j.status) && (!featureId || j.feature === featureId))
  if (busyComponent || busyValidation) {
    const label = busyComponent ? `正在准备 ${accelerationBackendLabel(busyComponent.backend)} 组件` : `正在验证 ${accelerationBackendLabel(busyValidation.backend)}`
    return {
      tone: 'active',
      badge: '准备中',
      pill: `本地加速 · ${busyValidation ? '验证中' : '安装中'}`,
      title: gpuName,
      detail: label,
      gpuName,
    }
  }

  const componentError = allCandidates.map(c => components[c.backend]?.error || components[c.backend]?.job?.error).find(Boolean)
  const cudaError = allCandidates.find(c => c.backend === 'cuda' && c.device.cuda_index == null)?.device.cuda_error
  if (componentError || cudaError) {
    return {
      tone: 'error',
      badge: '需要处理',
      pill: '本地加速 · 需检查',
      title: gpuName,
      detail: componentError || cudaError,
      gpuName,
    }
  }

  const passedFeatures = scopedFeatures.filter(f => matchedForFeature(f).some(c => {
    if (!components[c.backend]?.installed) return false
    if (c.backend === 'cuda' && c.device.cuda_index == null) return false
    return (f.validations || []).some(v => v.backend === c.backend && v.device_identity === c.device.identity && v.status === 'passed')
  }))
  if (passedFeatures.length) {
    const names = passedFeatures.map(f => f.id === 'ocr' ? 'OCR' : '本地检索').join('与')
    return {
      tone: 'gpu',
      badge: 'GPU 已就绪',
      pill: `GPU 已就绪 · ${gpuName}`,
      title: gpuName,
      detail: `${names}已验证就绪 · 自动优先使用显卡`,
      gpuName,
    }
  }

  const missingComponent = allCandidates.find(c => !components[c.backend]?.installed)
  if (missingComponent) {
    const backendText = accelerationBackendLabel(missingComponent.backend)
    return {
      tone: 'attention',
      badge: '可启用 GPU',
      pill: '可启用 GPU 加速',
      title: gpuName,
      detail: `安装 ${backendText} 组件后自动加速 OCR 与本地检索`,
      gpuName,
    }
  }

  const failedValidation = scopedFeatures
    .flatMap(f => (f.validations || []).filter(v => v.status === 'failed'))
    .find(Boolean)
  if (failedValidation) {
    return {
      tone: 'warning',
      badge: '验证失败',
      pill: '本地加速 · 验证失败',
      title: gpuName,
      detail: failedValidation.reason || '模型验证未通过，当前将使用 CPU',
      gpuName,
    }
  }

  return {
    tone: 'attention',
    badge: '待验证',
    pill: 'GPU 待验证',
    title: gpuName,
    detail: '组件已就绪，完成模型验证后自动生效',
    gpuName,
  }
}
