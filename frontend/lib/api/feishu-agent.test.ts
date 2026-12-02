import { expect, mock, test } from 'bun:test'

const get = mock(async (url: string) => ({ url }))
const put = mock(async (url: string, body: unknown) => ({ url, body }))

mock.module('./client', () => ({ api: { get, put } }))

// Dynamic import: mock.module() registrations above must take effect first.
const { feishuAgentApi } = await import('./feishu-agent')

test('reads and updates the Feishu agent preference', async () => {
  await expect(feishuAgentApi.config()).resolves.toEqual({ url: '/feishu-agent/config' })
  await expect(feishuAgentApi.agents()).resolves.toEqual({ url: '/feishu-agent/agents' })
  await expect(feishuAgentApi.update('agent-1')).resolves.toEqual({
    url: '/feishu-agent/config',
    body: { agent_id: 'agent-1' },
  })
  await expect(feishuAgentApi.setEnabled(false)).resolves.toEqual({
    url: '/feishu-agent/config',
    body: { is_enabled: false },
  })
})
