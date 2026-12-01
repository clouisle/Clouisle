import { afterEach, beforeEach, describe, expect, mock, test } from 'bun:test'
import { Window } from 'happy-dom'
import * as React from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { act } from 'react'

import { ApiAccessContent } from './_components/api-access-content'
import type { Agent } from '@/lib/api'

const messages: Record<string, string> = {
  'agents.apiAccess.title': 'API Access',
  'agents.apiAccess.description': 'Use this agent from your own code.',
  'agents.apiAccess.manageApiKeys': 'Manage API keys',
  'agents.apiAccess.draftWarningTitle': 'Draft agent',
  'agents.apiAccess.draftWarningDescription': 'Draft status only affects publishing and discovery.',
  'agents.apiAccess.endpoint': 'Endpoint',
  'agents.apiAccess.endpointDescription': 'Send streaming chat requests to this endpoint.',
  'agents.apiAccess.authentication': 'Authentication',
  'agents.apiAccess.authDescription': 'Use a Bearer JWT or API key.',
  'agents.apiAccess.requestBody': 'Request body',
  'agents.apiAccess.parameter': 'Parameter',
  'agents.apiAccess.type': 'Type',
  'agents.apiAccess.required': 'Required',
  'agents.apiAccess.paramDescription': 'Description',
  'agents.apiAccess.yes': 'Yes',
  'agents.apiAccess.no': 'No',
  'agents.apiAccess.params.message': 'User message',
  'agents.apiAccess.params.conversationId': 'Conversation id',
  'agents.apiAccess.params.variables': 'Variables',
  'agents.apiAccess.params.images': 'Images',
  'agents.apiAccess.params.fileUrls': 'File URLs',
  'agents.apiAccess.responseFormat': 'Response format',
  'agents.apiAccess.sseDescription': 'Responses are server-sent events.',
  'agents.apiAccess.event': 'Event',
  'agents.apiAccess.eventDescription': 'Description',
  'agents.apiAccess.messageEndExample': 'message_end example',
  'agents.apiAccess.codeExamples': 'Code examples',
  'agents.apiAccess.tabs.curl': 'cURL',
  'agents.apiAccess.tabs.python': 'Python',
  'agents.apiAccess.tabs.javascript': 'JavaScript',
  'agents.apiAccess.multiTurn.title': 'Multi-turn conversation',
  'agents.apiAccess.multiTurn.description': 'Reuse the conversation id.',
  'agents.apiAccess.multiTurn.step1Title': 'Start',
  'agents.apiAccess.multiTurn.step1Description': 'Start without conversation_id.',
  'agents.apiAccess.multiTurn.step2Title': 'Read id',
  'agents.apiAccess.multiTurn.step2Description': 'Read conversation_id from stream.',
  'agents.apiAccess.multiTurn.step3Title': 'Continue',
  'agents.apiAccess.multiTurn.step3Description': 'Send it on later requests.',
  'agents.apiAccess.agentVariables': 'Agent variables',
  'agents.apiAccess.variablesDescription': 'Include variables in the request.',
  'agents.apiAccess.variableName': 'Variable name',
  'agents.apiAccess.displayName': 'Display name',
  'agents.apiAccess.events.messageStart': 'Message started',
  'agents.apiAccess.events.ragStart': 'RAG started',
  'agents.apiAccess.events.ragContext': 'RAG context',
  'agents.apiAccess.events.reasoningStart': 'Reasoning started',
  'agents.apiAccess.events.reasoningDelta': 'Reasoning delta',
  'agents.apiAccess.events.reasoningEnd': 'Reasoning ended',
  'agents.apiAccess.events.contentDelta': 'Content delta',
  'agents.apiAccess.events.toolCall': 'Tool call',
  'agents.apiAccess.events.toolResult': 'Tool result',
  'agents.apiAccess.events.mediaResult': 'Media result',
  'agents.apiAccess.events.compressionStart': 'Compression started',
  'agents.apiAccess.events.compressionEnd': 'Compression ended',
  'agents.apiAccess.events.runStart': 'Run started',
  'agents.apiAccess.events.runStatus': 'Run status transition',
  'agents.apiAccess.events.inputAccepted': 'Input accepted',
  'agents.apiAccess.events.runEnd': 'Terminal event',
  'agents.apiAccess.runLifecycleTitle': 'Run Lifecycle Events',
  'agents.apiAccess.runLifecycleDescription': 'Agent chat runs are durable.',
  'agents.apiAccess.answerTitle': 'Submit Answers',
  'agents.apiAccess.answerDescription': 'When a run is waiting for user answers.',
  'agents.apiAccess.answerBody': 'Request body:',
  'agents.apiAccess.answerFields.toolCallId': 'Pending tool-call ID',
  'agents.apiAccess.answerFields.answers': 'ID-keyed answer map',
  'agents.apiAccess.answerFields.skipped': 'Explicitly skip every question',
  'agents.apiAccess.answerNote': 'The run must be in waiting status.',
  'common.copiedToClipboard': 'Copied',
}

mock.module('next-intl', () => ({
  useTranslations: (namespace: string) => (key: string) => messages[`${namespace}.${key}`] ?? key,
}))

const toastSuccess = mock(() => {})
mock.module('sonner', () => ({ toast: { success: toastSuccess } }))

globalThis.IS_REACT_ACT_ENVIRONMENT = true

const baseAgent = {
  id: 'agent-123',
  team: { id: 'team-1', name: 'Team' },
  name: 'Support bot',
  max_iterations: 3,
  hide_tool_calls: false,
  hide_message_actions: false,
  hide_reasoning: false,
  tools_config: [],
  variables: [],
  suggested_questions: [],
  knowledge_bases: [],

  enable_attachments: false,
  enable_user_input_request: false,
  enable_memory: false,
  enable_image_generation: false,
  enable_video_generation: false,
  rag_mode: 'vector',
  status: 'published',
  visibility: 'team',
  conversation_count: 0,
  message_count: 0,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
} satisfies Agent

let root: Root | null = null
let container: HTMLElement | null = null
let cleanupWindow: Window | null = null

async function renderApiContent(agent: Partial<Agent> = {}) {
  cleanupWindow = new Window({ url: 'https://app.example.test' })
  const { document, navigator } = cleanupWindow
  const writeText = mock(async () => {})
  Object.assign(globalThis, {
    window: cleanupWindow,
    document,
    navigator: {
      ...navigator,
      clipboard: { writeText },
    },
    HTMLElement: cleanupWindow.HTMLElement,
    SVGElement: cleanupWindow.SVGElement,
    MouseEvent: cleanupWindow.MouseEvent,
    // Base UI schedules animation-frame work; without these the render throws in Bun.
    requestAnimationFrame: cleanupWindow.requestAnimationFrame.bind(cleanupWindow),
    cancelAnimationFrame: cleanupWindow.cancelAnimationFrame.bind(cleanupWindow),
  })

  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)

  await act(async () => {
    root!.render(<ApiAccessContent agent={{ ...baseAgent, ...agent }} />)
  })

  return { container, document, writeText }
}

beforeEach(() => {
  delete process.env.NEXT_PUBLIC_API_URL
})
afterEach(async () => {
  if (root) {
    await act(async () => root!.unmount())
  }
  root = null
  container = null
  cleanupWindow?.close()
  cleanupWindow = null
  delete process.env.NEXT_PUBLIC_API_URL
  toastSuccess.mockClear()
})

describe('ApiAccessContent', () => {
  test('shows endpoint, protocol events, and variables for a published agent', async () => {
    const { container } = await renderApiContent({
      variables: [
        { name: 'customer_id', type: 'text', required: true, label: 'Customer ID' },
        { name: 'vip', type: 'checkbox', required: false, label: null },
      ],
    })

    expect(container.textContent).toContain('API Access')
    expect(container.textContent).toContain('POST')
    expect(container.textContent).toContain('https://app.example.test/api/v1/agents/agent-123/chat/stream')
    expect(container.textContent).toContain('Authorization: Bearer YOUR_API_KEY')
    expect(container.textContent).toContain('message_end')
    expect(container.textContent).toContain('customer_id')
    expect(container.textContent).toContain('Customer ID')
    expect(container.textContent).toContain('user_message_id')
    expect(container.textContent).toContain('version_number')
    expect(container.textContent).not.toContain('Draft agent')
  })

  test('documents run lifecycle events and the answer endpoint', async () => {
    const { container } = await renderApiContent()
    const runEvents = Array.from(container.querySelectorAll('nav button')).find(node => node.textContent?.endsWith('/agents/{agent_id}/chat/runs/{run_id}/stream')) as HTMLButtonElement
    await act(async () => { runEvents.click() })

    expect(container.textContent).toContain('run_start')
    expect(container.textContent).toContain('run_start')
    expect(container.textContent).toContain('run_status')
    expect(container.textContent).toContain('run_end')
    const answers = Array.from(container.querySelectorAll('nav button')).find(node => node.textContent?.endsWith('/agents/{agent_id}/chat/runs/{run_id}/answers')) as HTMLButtonElement
    await act(async () => { answers.click() })
    expect(answers.getAttribute('aria-current')).toBe('true')
    expect(container.textContent).toContain('/api/v1/agents/agent-123/chat/runs/{run_id}/answers')
    expect(container.textContent).toContain('tool_call_id')
    expect(container.textContent).toContain('skipped')
  })

  test('uses the current origin for the answer endpoint', async () => {
    process.env.NEXT_PUBLIC_API_URL = 'https://api.example.test'
    const { container } = await renderApiContent()

    expect(container.textContent).toContain('https://app.example.test/api/v1/agents/agent-123/chat/runs/{run_id}/answers')

  })
  test('uses the current origin in endpoint and examples', async () => {
    process.env.NEXT_PUBLIC_API_URL = 'https://api.example.test'
    const { container } = await renderApiContent()

    expect(container.textContent).toContain('https://app.example.test/api/v1/agents/agent-123/chat/stream')
    expect(container.textContent).toContain('-X POST "https://app.example.test/api/v1/agents/agent-123/chat/stream"')

    delete process.env.NEXT_PUBLIC_API_URL
  })

  test('shows only the selected document in the details pane', async () => {
    const { container } = await renderApiContent()
    const request = Array.from(container.querySelectorAll('nav button')).find(node => node.textContent?.endsWith('/tool-approvals'))!
    expect(request.getAttribute('aria-current')).toBeNull()
    await act(async () => { (request as HTMLButtonElement).click() })
    expect(request.getAttribute('aria-current')).toBe('true')
    const headings = Array.from(container.querySelectorAll('section > h3')).filter(node => !node.closest('[hidden]'))
    expect(headings.map(node => node.textContent)).toEqual(['/tool-approvals'])
  })

  test('lists each approval endpoint as its own sidebar entry', async () => {
    const { container } = await renderApiContent()
    const items = Array.from(container.querySelectorAll('nav button')).map(node => node.textContent ?? '')
    for (const path of ['/tool-approvals', '/tool-executions', '/tool-executions/{execution_id}', '/tool-executions/{execution_id}/decision', '/tool-approvals/{request_id}/decision']) {
      expect(items.some(item => item.endsWith(path))).toBe(true)
    }
    const decision = Array.from(container.querySelectorAll('nav button')).find(node => node.textContent?.endsWith('/tool-executions/{execution_id}/decision')) as HTMLButtonElement
    await act(async () => { decision.click() })
    expect(container.querySelector('section:not([hidden])')?.textContent).toContain('/tool-executions/{execution_id}/decision')
  })

  test('explains draft access without claiming that publication gates the API', async () => {
    const { container } = await renderApiContent({ status: 'draft' })

    expect(container.textContent).toContain('Draft agent')
    expect(container.textContent).toContain('Draft status only affects publishing and discovery.')
    expect(container.textContent).toContain('Authorization: Bearer YOUR_API_KEY')
  })

  test('copies the nearest code block content', async () => {
    const originalSetTimeout = globalThis.setTimeout
    let timeoutCallback: (() => void) | undefined
    globalThis.setTimeout = ((callback: () => void) => { timeoutCallback = callback; return 1 }) as unknown as typeof globalThis.setTimeout
    try {
      const { document, writeText } = await renderApiContent()
      const authSection = Array.from(document.querySelectorAll('section:not([hidden])')).find(node => node.textContent?.includes('Authorization: Bearer YOUR_API_KEY'))
      const copyButton = authSection?.querySelector('button') as HTMLButtonElement

      await act(async () => {
        copyButton.click()
      })
      await act(async () => timeoutCallback!())

      expect(writeText).toHaveBeenCalledWith('Authorization: Bearer YOUR_API_KEY')
      expect(toastSuccess).toHaveBeenCalledWith('Copied')
    } finally {
      globalThis.setTimeout = originalSetTimeout
    }
  })
})
