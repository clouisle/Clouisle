import React from 'react'
import { afterEach, describe, expect, mock, test } from 'bun:test'
import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'
import type { RunInteraction, RunInteractionResponseInput } from '@/lib/api'

mock.module('@/lib/i18n', () => ({
  useTranslations: () => (key: string, values?: Record<string, unknown>) =>
    values?.field ? `${key}:${typeof values.field === 'object' ? JSON.stringify(values.field) : String(values.field as string | number | boolean)}` : key,
}))
mock.module('lucide-react', () => ({
  AlertTriangle: () => <span data-icon="warning" />,
  ExternalLink: () => <span data-icon="external" />,
  Loader2: () => <span data-icon="loader" />,
}))
mock.module('@/lib/utils', () => ({
  cn: (...values: unknown[]) => values.filter(Boolean).join(' '),
}))
mock.module('@/lib/utils/idempotency', () => ({
  createIdempotencyKey: (prefix: string) => `${prefix}-fixed`,
}))
mock.module('@/components/ui/card', () => ({
  Card: ({ children, ...props }: React.PropsWithChildren<Record<string, unknown>>) => <div {...props}>{children}</div>,
  CardContent: ({ children, ...props }: React.PropsWithChildren<Record<string, unknown>>) => <div {...props}>{children}</div>,
}))
mock.module('@/components/ui/badge', () => ({
  Badge: ({ children }: React.PropsWithChildren) => <span data-badge>{children}</span>,
}))
mock.module('@/components/ui/button', () => ({
  Button: ({ children, render, ...props }: React.PropsWithChildren<Record<string, unknown>>) => {
    if (render && React.isValidElement(render)) {
      return React.cloneElement(render, props, children)
    }
    return <button {...props}>{children}</button>
  },
}))
mock.module('@/lib/api', () => ({
  getElicitationUrl: (payload: { mode: string; url?: string }) =>
    payload.mode === 'url' && payload.url && /^https?:\/\//.test(payload.url) ? payload.url : null,
}))

// Dynamic import is required: mock.module must be registered before the card
// module binds its API and UI imports.
const { InteractionRequestCard } = await import('./interaction-request-card')

globalThis.IS_REACT_ACT_ENVIRONMENT = true

const renderers: ReactTestRenderer[] = []

afterEach(() => {
  for (const renderer of renderers.splice(0)) act(() => renderer.unmount())
})

function baseInteraction(overrides: Partial<RunInteraction>): RunInteraction {
  return {
    id: 'interaction-1',
    kind: 'elicitation',
    status: 'pending',
    run_kind: 'agent',
    run_id: 'run-1',
    execution_id: 'execution-1',
    tool_id: 'tool-1',
    tool_call_id: 'call-1',
    tool_name: 'mcp_tool',
    team_id: 'team-1',
    payload: {
      mode: 'form',
      message: 'Please confirm',
      requested_schema: { type: 'object', properties: {} },
    },
    audience: { user_ids: ['user-1'], roles: [] },
    expires_at: null,
    responded_at: null,
    responded_by_id: null,
    outcome: null,
    response: null,
    created_at: '2026-10-26T00:00:00Z',
    ...overrides,
  }
}

function renderCard(
  interaction: RunInteraction,
  onRespond: (id: string, input: RunInteractionResponseInput) => Promise<unknown>
) {
  let renderer!: ReactTestRenderer
  act(() => {
    renderer = create(<InteractionRequestCard interaction={interaction} onRespond={onRespond} />)
  })
  renderers.push(renderer)
  return renderer
}

async function flush() {
  await act(async () => {
    await Promise.resolve()
    await Promise.resolve()
  })
}

function textOfNode(node: { props: Record<string, unknown> }): string {
  return collectText(node.props.children)
}

function collectText(children: unknown): string {
  if (typeof children === 'string' || typeof children === 'number') return String(children)
  if (Array.isArray(children)) return children.map(collectText).join('')
  if (React.isValidElement<{ children?: unknown }>(children)) {
    return collectText(children.props.children)
  }
  return ''
}

function buttonByText(renderer: ReactTestRenderer, text: string) {
  return renderer.root.findAllByType('button').find(button => textOfNode(button).includes(text))
}

const richForm: RunInteraction['payload'] = {
  mode: 'form',
  message: 'Fill the form',
  requested_schema: {
    type: 'object',
    required: ['count', 'payload'],
    properties: {
      enabled: { type: 'boolean', title: 'Enabled' },
      choice: { type: 'string', enum: ['one', 'two'], default: 'two' },
      payload: { type: 'object', title: 'Payload' },
      count: { type: 'number' },
      note: { type: 'string', description: 'Optional note' },
    },
  },
}

describe('InteractionRequestCard form branches', () => {
  test('edits boolean, enum and json fields and accepts typed content', async () => {
    const onRespond = mock(async () => ({}))
    const renderer = renderCard(baseInteraction({ payload: richForm }), onRespond)

    const checkbox = renderer.root.findAllByType('input').find(input => input.props.type === 'checkbox')
    const select = renderer.root.findAllByType('select')[0]
    const textarea = renderer.root.findAllByType('textarea')[0]
    const count = renderer.root.findAllByType('input').find(input => input.props.type === 'number')

    act(() => checkbox?.props.onChange({ target: { checked: false } }))
    act(() => select?.props.onChange({ target: { value: 'one' } }))
    act(() => textarea?.props.onChange({ target: { value: '{"a":1}' } }))
    act(() => count?.props.onChange({ target: { value: '3' } }))

    act(() => buttonByText(renderer, 'accept')?.props.onClick())
    await flush()

    expect(onRespond).toHaveBeenCalledWith('interaction-1', {
      action: 'accept',
      content: { enabled: false, choice: 'one', payload: { a: 1 }, count: 3 },
      idempotency_key: 'interaction-accept-fixed',
    })
    expect(JSON.stringify(renderer.toJSON())).toContain('responseRecorded')
  })

  test('shows validation messages for invalid numbers and JSON', async () => {
    const onRespond = mock(async () => ({}))
    const renderer = renderCard(baseInteraction({ payload: richForm }), onRespond)

    const textarea = renderer.root.findAllByType('textarea')[0]
    const count = renderer.root.findAllByType('input').find(input => input.props.type === 'number')
    act(() => textarea?.props.onChange({ target: { value: '{oops' } }))
    act(() => count?.props.onChange({ target: { value: 'not-a-number' } }))
    act(() => buttonByText(renderer, 'accept')?.props.onClick())
    await flush()

    expect(onRespond).not.toHaveBeenCalled()
    const text = JSON.stringify(renderer.toJSON())
    expect(text).toContain('invalidNumber:count')
    expect(text).toContain('invalidJson:Payload')
  })

  test('clears a field error when its value becomes valid', async () => {
    const onRespond = mock(async () => ({}))
    const renderer = renderCard(baseInteraction({ payload: richForm }), onRespond)

    const count = renderer.root.findAllByType('input').find(input => input.props.type === 'number')
    act(() => count?.props.onChange({ target: { value: 'bad' } }))
    act(() => buttonByText(renderer, 'accept')?.props.onClick())
    await flush()
    expect(JSON.stringify(renderer.toJSON())).toContain('invalidNumber:count')

    act(() => count?.props.onChange({ target: { value: '5' } }))
    expect(JSON.stringify(renderer.toJSON())).not.toContain('invalidNumber:count')
  })

  test('reports a failed response and stays actionable', async () => {
    const onRespond = mock(async () => {
      throw new Error('network down')
    })
    const renderer = renderCard(
      baseInteraction({
        payload: {
          mode: 'form',
          requested_schema: { type: 'object', properties: {} },
        },
      }),
      onRespond
    )

    await act(async () => buttonByText(renderer, 'accept')?.props.onClick())
    await flush()

    expect(JSON.stringify(renderer.toJSON())).toContain('network down')
    expect(buttonByText(renderer, 'decline')?.props.disabled).toBe(false)
  })

  test('falls back to the localized response-failure message', async () => {
    const onRespond = mock(async () => {
      throw new Error('')
    })
    const renderer = renderCard(
      baseInteraction({ payload: { mode: 'form', requested_schema: { type: 'object', properties: {} } } }),
      onRespond
    )

    await act(async () => buttonByText(renderer, 'accept')?.props.onClick())
    await flush()

    expect(JSON.stringify(renderer.toJSON())).toContain('responseFailed')
  })
})

describe('InteractionRequestCard sampling and status presentation', () => {
  test('renders structured sampling messages and model preferences', () => {
    const renderer = renderCard(
      baseInteraction({
        kind: 'sampling',
        payload: {
          mode: 'sampling',
          system_prompt: 'Be concise',
          messages: [
            { role: 'user', content: ['first', { text: 'second' }, { kind: 'file' }] },
            { role: 'assistant', content: { text: 'object content' } },
          ],
          max_tokens: 64,
          model_preferences: { hints: ['fast'] },
        },
      }),
      mock(async () => ({}))
    )

    const text = JSON.stringify(renderer.toJSON())
    expect(text).toContain('first')
    expect(text).toContain('second')
    expect(text).toContain('kind')
    expect(text).toContain('object content')
    expect(text).toContain('modelPreferences')
    expect(renderer.root.findAllByType('details')).toHaveLength(1)
  })

  test('uses the empty system prompt fallback and renders expiry', () => {
    const renderer = renderCard(
      baseInteraction({
        kind: 'sampling',
        expires_at: '2026-11-30T10:00:00Z',
        payload: {
          mode: 'sampling',
          system_prompt: '',
          messages: [],
          max_tokens: 8,
          model_preferences: null,
        },
      }),
      mock(async () => ({}))
    )

    const text = JSON.stringify(renderer.toJSON())
    expect(text).toContain('noSystemPrompt')
    expect(text).toContain('expiresAt')
  })

  test('reports non-pending statuses including connection loss', () => {
    const responded = renderCard(
      baseInteraction({ status: 'expired' }),
      mock(async () => ({}))
    )
    expect(JSON.stringify(responded.toJSON())).toContain('statuses.expired')
    expect(responded.root.findAllByType('button')).toHaveLength(0)

    const lost = renderCard(
      baseInteraction({ status: 'connection_lost' }),
      mock(async () => ({}))
    )
    expect(JSON.stringify(lost.toJSON())).toContain('connectionLostNotice')
  })

  test('renders secret fields as disabled inputs and blocks acceptance', () => {
    const renderer = renderCard(
      baseInteraction({
        payload: {
          mode: 'form',
          requested_schema: {
            type: 'object',
            properties: { api_token: { type: 'string' } },
          },
        },
      }),
      mock(async () => ({}))
    )

    const password = renderer.root.findAllByType('input')[0]
    expect(password.props.type).toBe('password')
    expect(password.props.disabled).toBe(true)
    expect(buttonByText(renderer, 'accept')?.props.disabled).toBe(true)
  })
})
