// 协调跨页面消息来源和已有任务通知；账号加载、聊天定位复用聊天页的现有流程。
export const createAiNavigationConsumer = ({ navigation, account, isActive, ensureLoaded, selectAccount, waitForAccount, showSourceChat, openTask, openScheduled, locateSource, diagnostic, showError }) => {
  let pendingTarget = null
  return async () => {
    const target = navigation.value
    if (!isActive() || !target || target.matter_id || pendingTarget === target) return
    pendingTarget = target
    const isWrapped = target.origin === 'wrapped'
    const fromSearch = target.origin === 'search'
    const fromExport = target.origin === 'export-missing'
    const fromReturnVisit = fromSearch || fromExport
    const initialAccount = account.value
    const component = target.kind === 'source' ? 'source' : 'notification'
    const currentTarget = () => isActive() && navigation.value === target && !target.signal?.aborted
    const currentAccount = () => currentTarget() && account.value === target.account
    if (!isWrapped && !fromExport) diagnostic('navigation.started', { task_id: target.task_id, component })
    try {
      await ensureLoaded()
      if (!currentTarget()) return
      if (fromReturnVisit && initialAccount && account.value !== initialAccount && account.value !== target.account) {
        navigation.value = null
        return
      }
      if (target.account !== account.value) selectAccount(target.account)
      await waitForAccount()
      if (!currentAccount()) return
      if (target.scheduled_job_id) await openScheduled(target)
      else if (target.kind === 'source') await showSourceChat()
      else openTask(target.task_id || '')
      if (!currentAccount()) return
      if (target.username && target.anchor) {
        const found = await locateSource(target)
        if (!currentAccount()) return
        if (found === false || (fromReturnVisit && found !== true)) throw new Error('未定位到来源消息')
      }
      if (!currentAccount()) return
      navigation.value = null
      if (!isWrapped && !fromExport) diagnostic('navigation.finished', { task_id: target.task_id, component })
    } catch (error) {
      if (!currentAccount()) return
      if (!isWrapped && !fromExport) diagnostic('navigation.failed', { task_id: target.task_id, component })
      if (fromReturnVisit && target.signal) {
        target.error = fromExport ? `导出缺件原消息定位失败：${error.message}` : `未定位到原消息：${error.message}`
        navigation.value = null
        return
      }
      const retryMessage = target.scheduled_job_id
        ? '请在原会话中打开定时 / 连发队列。'
        : isWrapped
          ? '请返回年度总结后重新点击来源定位。'
          : fromExport
            ? '请返回导出任务后重新点击原消息定位。'
            : fromSearch
              ? '请返回搜索后重新点击来源定位。'
              : '请返回 AI 助手后重新点击来源定位。'
      const fallbackMessage = isWrapped ? '年度总结来源定位失败' : fromExport ? '导出缺件来源定位失败' : 'AI 来源定位失败'
      showError(`${error?.message || fallbackMessage}。${retryMessage}`)
    } finally {
      if (pendingTarget === target) pendingTarget = null
    }
  }
}
