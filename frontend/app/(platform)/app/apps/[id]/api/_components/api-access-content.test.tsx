import { afterEach, describe, expect, mock, test } from 'bun:test'
import React from 'react'
import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'

mock.module('next-intl', () => ({
  useTranslations: () => (key: string) => key,
}))
mock.module('lucide-react', () => ({
  Copy: () => <span data-icon="copy" />,
  Check: () => <span data-icon="check" />,
  ExternalLink: () => null,
  Key: () => null,
  AlertCircle: () => null,
}))
mock.module('sonner', () => ({ toast: { success: mock(() => {}) } }))
mock.module('@/components/ui/button', () => ({
  Button: ({ children, ...props }: React.ComponentProps<'button'>) => <button {...props}>{children}</button>,
}))
mock.module('@/components/ui/badge', () => ({
  Badge: ({ children }: React.PropsWithChildren) => <span>{children}</span>,
}))
mock.module('@/components/ui/alert', () => ({
  Alert: ({ children }: React.PropsWithChildren) => <div>{children}</div>,
  AlertDescription: ({ children }: React.PropsWithChildren) => <div>{children}</div>,
  AlertTitle: ({ children }: React.PropsWithChildren) => <strong>{children}</strong>,
}))
mock.module('@/components/ui/tabs', () => ({
  Tabs: ({ children }: React.PropsWithChildren) => <div>{children}</div>,
  TabsContent: ({ children }: React.PropsWithChildren) => <div>{children}</div>,
  TabsList: ({ children }: React.PropsWithChildren) => <div>{children}</div>,
  TabsTrigger: ({ children }: React.PropsWithChildren) => <button>{children}</button>,
}))
mock.module('@/components/permission-guard', () => ({
  PermissionGuard: ({ children }: React.PropsWithChildren) => <>{children}</>,
}))

const { ApiAccessContent } = await import('./api-access-content')

globalThis.IS_REACT_ACT_ENVIRONMENT = true
Object.assign(globalThis, { window: { location: { origin: 'https://app.example.test' } } })

const renderers: ReactTestRenderer[] = []
const originalApiUrl = process.env.NEXT_PUBLIC_API_URL

function render(agent: Record<string, unknown>) {
  let renderer: ReactTestRenderer
  act(() => {
    renderer = create(<ApiAccessContent agent={agent as never} />)
  })
  renderers.push(renderer!)
  return renderer!
}

function output(renderer: ReactTestRenderer) {
  return JSON.stringify(renderer.toJSON())
}

function codeText(renderer: ReactTestRenderer) {
  return renderer.root
    .findAllByType('code')
    .flatMap((node) => node.children.filter((child): child is string => typeof child === 'string'))
    .join('\n')
}

afterEach(() => {
  for (const renderer of renderers) act(() => renderer.unmount())
  renderers.length = 0
  if (originalApiUrl === undefined) delete process.env.NEXT_PUBLIC_API_URL
  else process.env.NEXT_PUBLIC_API_URL = originalApiUrl
})

test('the copied JavaScript handles split UTF-8 and rejects HTTP and run failures', async () => {
  const renderer = render({ id: 'agent-1', status: 'published', variables: [] })
  const example = renderer.root.findAllByType('code')
    .find(node => node.props.className === 'language-javascript')?.children.join('')
  expect(example).toBeDefined()
  const execute = new Function('fetch', 'console', `return (async () => { ${example} })()`)
  const log = mock(() => {})
  const stream = (text: string) => new Response(new ReadableStream({
    start(controller) {
      for (const byte of new TextEncoder().encode(text)) controller.enqueue(Uint8Array.of(byte))
      controller.close()
    },
  }))
  await execute(() => stream(': ping\r\n\r\ndata: {"type":"content_delta","content":"你好"}\r\n\r\ndata: {"type":"run_end","status":"completed"}\n\n'), { log })
  expect(log).toHaveBeenCalledWith({ type: 'content_delta', content: '你好' })
  await expect(execute(() => new Response('Denied', { status: 403 }), { log })).rejects.toThrow('HTTP 403: Denied')
  await expect(execute(() => stream('data: {"type":"run_end","status":"failed"}\n\n'), { log })).rejects.toThrow('Agent run ended: failed')
  await expect(execute(() => stream(': ping\n\n'), { log })).rejects.toThrow('Stream disconnected before run_end')
})

describe('ApiAccessContent approvals', () => {
  test('uses the current origin instead of the configured API URL', () => {
    process.env.NEXT_PUBLIC_API_URL = 'https://backend.example.test/api/v1'
    const rendered = output(render({ id: 'agent-1', name: 'Support', status: 'published', variables: [] }))
    expect(rendered).toContain('https://app.example.test/api/v1/agents/agent-1/chat/stream')
    expect(rendered).toContain('https://app.example.test/api/v1/tool-approvals')
    expect(rendered).not.toContain('https://backend.example.test')
    expect(rendered).not.toContain('/api/v1/api/v1')
  })

  test('documents the approval pause using the original tool arguments', () => {
    const renderer = render({ id: 'agent-1', name: 'Support', status: 'published', variables: [] })
    const rendered = output(renderer)
    const codes = codeText(renderer)

    expect(rendered).toContain('approval.title')
    expect(rendered).toContain('approval.pauseTitle')
    expect(rendered).toContain('approval.waitingPayload')
    expect(codes).toContain('tool_approval')
    expect(codes).toContain('execution_id')
    expect(codes).toContain('"task_id":"T-42"')
    expect(codes).not.toContain('"arguments":{"interaction_kind"')
  })

  test('documents discovery, both decision endpoints and the decision contract', () => {
    process.env.NEXT_PUBLIC_API_URL = 'https://api.example.test'
    const renderer = render({ id: 'agent-1', name: 'Support', status: 'published', variables: [] })
    const rendered = output(renderer)
    const codes = codeText(renderer)

    expect(rendered).toContain('https://app.example.test/api/v1/tool-approvals?page=1&page_size=20')
    expect(rendered).toContain('https://app.example.test/api/v1/tool-executions?run_id={run_id}&status=awaiting_approval')
    expect(rendered).toContain('https://app.example.test/api/v1/tool-executions/{execution_id}')
    expect(rendered).toContain('https://app.example.test/api/v1/tool-executions/{execution_id}/decision')
    expect(rendered).toContain('https://app.example.test/api/v1/tool-approvals/{request_id}/decision')
    expect(rendered).toContain('https://app.example.test/api/v1/agents/agent-1/chat/runs/{run_id}/stream?after_sequence={sequence}')
    expect(rendered).toContain('approval.viewResponse')
    expect(rendered).toContain('approval.decisionBody')
    expect(rendered).toContain('approval.decisionResponse')
    expect(codes).toContain('"status": "awaiting_approval"')
    expect(codes).toContain('"parameters_preview"')
    expect(codes).toContain('"decision": "approve"')
    expect(codes).toContain('"idempotency_key": "decision-2026-10-28-0001"')
    expect(codes).toContain('"execution_status": "ready"')
    expect(codes).toContain('"remaining_approvals": 0')
    expect(rendered).toContain('approval.previewNote')
    expect(rendered).toContain('approval.resumeDescription')
  })

  test('lets an API key decide and resume its own Agent run', () => {
    process.env.NEXT_PUBLIC_API_URL = 'https://api.example.test'
    const renderer = render({ id: 'agent-1', name: 'Support', status: 'published', variables: [] })
    const rendered = output(renderer)
    const codes = codeText(renderer)

    expect(rendered).toContain('approval.apiKeyTitle')
    expect(rendered).toContain('approval.apiKeyDescription')
    expect(rendered).toContain('approval.apiKeyWaitLabel')
    expect(rendered).toContain('approval.apiKeyViewLabel')
    expect(rendered).toContain('approval.apiKeyDecisionLabel')
    expect(rendered).toContain('approval.apiKeyResumeLabel')
    expect(rendered).toContain('approval.apiKeyScopeNote')
    expect(codes).toContain('$CHAT/runs')
    expect(codes).toContain('.pending_tool_input.execution_id')
    expect(codes).toContain('$API_BASE/tool-executions/$EXECUTION_ID')
    expect(codes).toContain('/tool-executions/$EXECUTION_ID/decision')
    expect(codes).toContain('$STREAM_URL?after_sequence=$LAST_SEQUENCE')
  })

  test('states that workflows never request tool approval', () => {
    const renderer = render({ id: 'agent-1', name: 'Support', status: 'published', variables: [] })
    const rendered = output(renderer)

    expect(rendered).toContain('approval.workflowTitle')
    expect(rendered).toContain('approval.workflowDescription')
  })

  test('keeps the ask_user answers endpoint distinct from approvals', () => {
    const renderer = render({ id: 'agent-1', name: 'Support', status: 'published', variables: [] })
    const rendered = output(renderer)

    expect(rendered).toContain('/chat/runs/{run_id}/answers')
    expect(rendered).toContain('answerNote')
    expect(rendered).not.toContain('/chat/runs/{run_id}/answers/decision')
  })
})
