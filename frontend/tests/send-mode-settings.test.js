import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import SendModeSettings from '../components/SendModeSettings.vue'

let wrapper
afterEach(() => wrapper?.unmount())

const make = (mode = 'standard', saveResult) => {
  const api = {
    getChatSendMode: vi.fn().mockResolvedValue({ mode }),
    setChatSendMode: vi.fn().mockImplementation(async next => saveResult ?? { mode: next, button_position_cached: true }),
  }
  wrapper = mount(SendModeSettings, { props: { api } })
  return api
}

describe('发送模式设置', () => {
  it('默认显示默认模式，保存按钮不可用，不显示静默说明', async () => {
    make()
    await flushPromises()
    expect(wrapper.find('[data-testid="send-mode-standard"]').element.checked).toBe(true)
    expect(wrapper.find('[data-testid="send-mode-save"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-testid="send-mode-silent-note"]').exists()).toBe(false)
  })

  it('选择最小化静默后显示限制说明并保存', async () => {
    const api = make()
    await flushPromises()
    await wrapper.find('[data-testid="send-mode-silent"]').setValue()
    const note = wrapper.find('[data-testid="send-mode-silent-note"]')
    expect(note.exists()).toBe(true)
    expect(note.text()).toContain('只发送文字')
    expect(note.text()).toContain('同一时间只能服务一个会话')
    await wrapper.find('[data-testid="send-mode-save"]').trigger('click')
    await flushPromises()
    expect(api.setChatSendMode).toHaveBeenCalledWith('minimized_silent')
    expect(wrapper.text()).toContain('发送模式已保存')
  })

  it('按钮位置未缓存时提示先还原再最小化', async () => {
    make('standard', { mode: 'minimized_silent', button_position_cached: false })
    await flushPromises()
    await wrapper.find('[data-testid="send-mode-silent"]').setValue()
    await wrapper.find('[data-testid="send-mode-save"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('还原一次')
  })

  it('响应模式与所选不一致时报错且不更新已保存值', async () => {
    make('standard', { mode: 'standard' })
    await flushPromises()
    await wrapper.find('[data-testid="send-mode-silent"]').setValue()
    await wrapper.find('[data-testid="send-mode-save"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[role="alert"]').exists()).toBe(true)
  })

  it('非法模式响应报错', async () => {
    make('bogus')
    await flushPromises()
    expect(wrapper.find('[role="alert"]').text()).toContain('格式无效')
  })
})
