import { afterEach, describe, expect, it, mock, spyOn } from 'bun:test'

import { api } from './client'
import { feishuAgentApi } from './feishu-agent'

afterEach(() => {
  mock.restore()
})

describe('feishuAgentApi requests', () => {
  it('reads the personal agent configuration and available agents', async () => {
    const preference = {
      enabled: true,
      is_enabled: true,
      linked: true,
      agent_id: 'agent-1',
      agent_name: 'Helper',
      agent_available: true,
    }
    const agents = [
      { id: 'agent-1', name: 'Helper', description: 'Does things', team_name: 'Team' },
    ]
    const get = spyOn(api, 'get')
      .mockResolvedValueOnce(preference)
      .mockResolvedValueOnce(agents)

    await expect(feishuAgentApi.config()).resolves.toBe(preference)
    await expect(feishuAgentApi.agents()).resolves.toBe(agents)

    expect(get).toHaveBeenNthCalledWith(1, '/feishu-agent/config')
    expect(get).toHaveBeenNthCalledWith(2, '/feishu-agent/agents')
  })

  it('links an agent and toggles the channel on the config endpoint', async () => {
    const put = spyOn(api, 'put').mockResolvedValue({})

    await feishuAgentApi.update('agent-2')
    await feishuAgentApi.update(null)
    await feishuAgentApi.setEnabled(false)

    expect(put).toHaveBeenNthCalledWith(1, '/feishu-agent/config', { agent_id: 'agent-2' })
    expect(put).toHaveBeenNthCalledWith(2, '/feishu-agent/config', { agent_id: null })
    expect(put).toHaveBeenNthCalledWith(3, '/feishu-agent/config', { is_enabled: false })
  })
})
