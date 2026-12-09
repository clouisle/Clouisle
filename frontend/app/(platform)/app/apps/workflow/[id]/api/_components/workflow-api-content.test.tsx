import { afterEach, describe, expect, mock, test } from 'bun:test'
import React from 'react'
import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'

const writeText = mock(() => Promise.resolve())
const success = mock(() => {})
const open = mock(() => {})

Object.assign(globalThis, {
  navigator: { clipboard: { writeText } },
  window: { open, location: { origin: 'https://app.example.test' } },
})

mock.module('@/lib/i18n', () => ({
  useTranslations: () => (key: string) => key,
}))
mock.module('lucide-react', () => ({
  Copy: () => <span data-icon="copy" />,
  Check: () => <span data-icon="check" />,
  ExternalLink: () => null,
  Key: () => null,
  AlertCircle: () => null,
}))
mock.module('sonner', () => ({ toast: { success } }))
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
mock.module('../../../../../api-keys/_components/api-key-dialog', () => ({
  APIKeyDialog: ({ open }: { open: boolean }) => <div data-key-dialog={String(open)} />,
}))
mock.module('../../../../../api-keys/_components/show-key-dialog', () => ({
  ShowKeyDialog: () => null,
}))

const { WorkflowApiContent } = await import('./workflow-api-content')

globalThis.IS_REACT_ACT_ENVIRONMENT = true

const renderers: ReactTestRenderer[] = []
const originalSetTimeout = globalThis.setTimeout
const originalApiUrl = process.env.NEXT_PUBLIC_API_URL

function render(workflow: Record<string, unknown>) {
  let renderer: ReactTestRenderer
  act(() => {
    renderer = create(<WorkflowApiContent workflow={workflow as never} />)
  })
  renderers.push(renderer!)
  return renderer!
}

function output(renderer: ReactTestRenderer) {
  return JSON.stringify(renderer.toJSON())
}

afterEach(() => {
  for (const renderer of renderers) act(() => renderer.unmount())
  renderers.length = 0
  writeText.mockClear()
  success.mockClear()
  open.mockClear()
  globalThis.setTimeout = originalSetTimeout
  if (originalApiUrl === undefined) delete process.env.NEXT_PUBLIC_API_URL
  else process.env.NEXT_PUBLIC_API_URL = originalApiUrl
})

describe('WorkflowApiContent', () => {
  test('uses the current origin instead of the configured API URL', () => {
    process.env.NEXT_PUBLIC_API_URL = 'https://backend.example.test/api/v1'
    const rendered = output(render({ webhook_token: 'hook-token', variables: [] }))
    expect(rendered).toContain('https://app.example.test/api/v1/workflows/webhook/hook-token')
    expect(rendered).toContain('https://app.example.test/api/v1/workflows')
    expect(rendered).not.toContain('https://backend.example.test')
    expect(rendered).not.toContain('/api/v1/api/v1')
  })

  test('shows only the webhook configuration error when no token exists', () => {
    const renderer = render({ webhook_token: null, variables: [] })
    const rendered = output(renderer)

    expect(rendered).toContain('noWebhookTitle')
    expect(rendered).toContain('noWebhookDescription')
    expect(rendered).not.toContain('endpointDescription')
    expect(rendered).not.toContain('epUpload')
  })

  test('builds endpoint examples from the workflow token and variables', () => {
    process.env.NEXT_PUBLIC_API_URL = 'https://api.example.test'
    const renderer = render({
      webhook_token: 'hook-token',
      variables: [
        { name: 'query', type: 'text', required: true, description: 'Question' },
        { name: 'count', type: 'number', required: false },
        { name: 'report', type: 'file', required: true },
        { name: 'photos', type: 'images', required: false },
      ],
    })
    const rendered = output(renderer)

    expect(rendered).toContain('https://app.example.test/api/v1/workflows/webhook/hook-token')
    expect(rendered).toContain('/workflows/webhook/hook-token/upload/file')
    expect(rendered).toContain('file=@./report.pdf')
    expect(rendered).toContain('<data.url>')
    expect(rendered).toContain('Question')
    expect(rendered).toContain('required')
    const jsonExamples = renderer.root.findAllByProps({ className: 'language-json' })
    expect(jsonExamples.some((node) => node.children.join('').includes('"query": ""'))).toBe(true)
    expect(jsonExamples.some((node) => node.children.join('').includes('"count": 0'))).toBe(true)
    const payloads = jsonExamples.flatMap((node) => {
      const text = node.children.join('')
      return text.includes('"query": ""') ? [JSON.parse(text)] : []
    })
    expect(payloads).toContainEqual({ query: '', count: 0, report: '<data.url>', photos: ['<data.url>'] })
  })

  test('opens API key creation and copies a code sample with confirmation reset', async () => {
    let resetCopied: (() => void) | undefined
    globalThis.setTimeout = ((callback: () => void) => {
      resetCopied = callback
      return 0 as unknown as ReturnType<typeof setTimeout>
    }) as typeof setTimeout
    const renderer = render({ webhook_token: 'hook-token', variables: [] })
    const auth = renderer.root.findAllByType('button').find(button => String(button.children.join('')).endsWith('epTrigger'))!
    act(() => auth.props.onClick())
    expect(auth.props['aria-current']).toBe('true')
    const section = renderer.root.findAllByType('section').find(node =>
      !node.props.hidden && node.findAllByType('code').some(code => code.children.join('') === 'Authorization: Bearer YOUR_API_KEY')
    )!
    const createButton = renderer.root.findAllByType('button')
      .find(button => button.children.includes('createApiKey'))!
    act(() => createButton.props.onClick())
    expect(renderer.root.findAllByProps({ 'data-key-dialog': 'true' })).toHaveLength(1)

    const buttons = section.findAllByType('button')
    await act(async () => buttons[0].props.onClick())
    expect(writeText).toHaveBeenCalledWith('Authorization: Bearer YOUR_API_KEY')
    expect(success).toHaveBeenCalledWith('copiedToClipboard')
    expect(renderer.root.findAllByProps({ 'data-icon': 'check' })).toHaveLength(1)

    act(() => resetCopied?.())
    expect(renderer.root.findAllByProps({ 'data-icon': 'check' })).toHaveLength(0)
  })

  test('documents the pause node flow and its endpoints', () => {
    process.env.NEXT_PUBLIC_API_URL = 'https://api.example.test'
    const renderer = render({ webhook_token: 'hook-token', variables: [] })
    const rendered = output(renderer)

    // Section + flow steps
    expect(rendered).toContain('pauseNode')
    expect(rendered).toContain('pauseNodeDescription')
    expect(rendered).toContain('pauseFlowStep1')
    expect(rendered).toContain('pauseFlowStep2')
    expect(rendered).toContain('pauseFlowStep3')

    // workflow_waiting event documented in the SSE tables/example
    expect(rendered).toContain('workflow_waiting')
    expect(rendered).toContain('eventWorkflowWaiting')

    // Pause-request endpoints
    expect(rendered).toContain('pause-request')
    expect(rendered).toContain('pause-requests/')
    expect(rendered).toContain('{workflow_id}')
    expect(rendered).toContain('{run_id}')
    expect(rendered).toContain('{pause_request_id}')
    expect(rendered).toContain('/submit')

    // Response schema covers variable types and approval fields
    expect(rendered).toContain('input_variables')
    expect(rendered).toContain('files')
    expect(rendered).toContain('fileConfig')
    expect(rendered).toContain('can_submit')
    expect(rendered).toContain('require_all')
    expect(rendered).toContain('decision')
  })
})
