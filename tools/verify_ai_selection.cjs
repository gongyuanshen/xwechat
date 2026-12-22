// Exercise the same saved-model and scoped consent controls in both desktop fixtures.
const assert = require('node:assert/strict')

module.exports = async function selectAgent(page, account, profile, recipient) {
  assert.equal(profile.base_url, recipient)
  const config = page.locator('.settings-dialog-panel #ais-config')
  await config.getByLabel('授权及测试账号', { exact: true }).selectOption(account)
  await config.getByLabel('模型用途').selectOption('agent')
  const selection = config.locator('.ais-route-grid').nth(1).locator('select').nth(1)
  const value = JSON.stringify([profile.id, profile.model])
  const commit = page.waitForResponse(r => new URL(r.url()).pathname === '/api/ai/settings' && r.request().method() === 'PUT')
  await selection.selectOption(value)
  assert.equal((await commit).status(), 200)
  await page.waitForFunction(([el, target]) => el.value === target, [await selection.elementHandle(), value])
  const service = config.locator('.ais-line.ais-recipient').filter({ hasText: recipient })
  const approval = page.waitForEvent('dialog').then(async dialog => {
    const lines = dialog.message().split('\n')
    const valid = lines[0] === '微信账号：' + account + ' · Agent 对话' && lines.includes('接收方：' + recipient)
    if (valid) await dialog.accept()
    else await dialog.dismiss()
    assert.ok(valid, 'Unexpected account, purpose or recipient')
  })
  await Promise.all([approval, service.getByRole('button', { name: '确认授权' }).click()])
  await service.getByRole('button', { name: '撤销授权' }).waitFor()
}
