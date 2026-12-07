import React from 'react'
import { afterEach, describe, expect, mock, test } from 'bun:test'
import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'

const refresh = mock(async () => undefined)
const respond = mock(async () => ({ id: 'interaction-1', outcome: 'accept' }))
const toastSuccess = mock(() => undefined)
let hookState: Record<string, unknown> = {}

mock.module('@/lib/i18n', () => ({
  useTranslations: () => (key: string) => key,
}))
mock.module('sonner', () => ({ toast: { success: toastSuccess, error: mock(() => undefined) } }))
mock.module('lucide-react', () => ({
  RefreshCw: () => <span data-icon="refresh" />,
  ServerCog: () => <span data-icon="server" />,
}))
mock.module('@/components/ui/button', () => ({
  Button: ({ children, ...props }: React.PropsWithChildren<Record<string, unknown>>) => (
    <button {...props}>{children}</button>
  ),
}))
mock.module('@/components/tool-interactions', () => ({
  InteractionRequestCard: ({
    interaction,
    onRespond,
  }: {
    interaction: { id: string }
    onRespond: (id: string, input: Record<string, unknown>) => Promise<unknown>
  }) => (
    <div data-testid={`card-${interaction.id}`}>
      <button
        data-action="respond"
        onClick={() => void onRespond(interaction.id, {
          action: 'accept',
          content: null,
          idempotency_key: 'key',
        })}
      >
        respond
      </button>
    </div>
  ),
}))
mock.module('@/hooks/use-run-interactions', () => ({
  useRunInteractions: () => hookState,
}))
mock.module('@/lib/utils', () => ({
  cn: (...values: unknown[]) => values.filter(Boolean).join(' '),
}))

// Dynamic import is required: mock.module must be registered before the panel
// module binds its hooks and UI imports.
const { RunInteractionPanel } = await import('./run-interaction-panel')

globalThis.IS_REACT_ACT_ENVIRONMENT = true

const renderers: ReactTestRenderer[] = []

afterEach(() => {
  for (const renderer of renderers.splice(0)) act(() => renderer.unmount())
  toastSuccess.mockClear()
  refresh.mockClear()
  respond.mockClear()
})

async function flush() {
  await act(async () => {
    await Promise.resolve()
    await Promise.resolve()
  })
}

function renderPanel(onRefreshRun?: () => void | Promise<void>) {
  let renderer!: ReactTestRenderer
  act(() => {
    renderer = create(<RunInteractionPanel runId="run-1" onRefreshRun={onRefreshRun} />)
  })
  renderers.push(renderer)
  return renderer
}

function withInteraction(error: Error | null = null) {
  hookState = {
    interactions: [{ id: 'interaction-1', status: 'pending' }],
    isLoading: false,
    error,
    refresh,
    respond,
  }
}

describe('RunInteractionPanel outcomes', () => {
  test('announces declined and cancelled responses', async () => {
    withInteraction()
    const renderer = renderPanel()
    await flush()

    respond.mockResolvedValueOnce({ id: 'interaction-1', outcome: 'decline' } as never)
    await act(async () => {
      renderer.root.findAllByProps({ 'data-action': 'respond' })[0].props.onClick()
    })
    await flush()
    expect(toastSuccess).toHaveBeenLastCalledWith('declinedToast')

    respond.mockResolvedValueOnce({ id: 'interaction-1', outcome: 'cancel' } as never)
    await act(async () => {
      renderer.root.findAllByProps({ 'data-action': 'respond' })[0].props.onClick()
    })
    await flush()
    expect(toastSuccess).toHaveBeenLastCalledWith('cancelledToast')
  })

  test('keeps the durable response when refreshing the run fails', async () => {
    withInteraction()
    const onRefreshRun = mock(async () => {
      throw new Error('refresh failed')
    })
    const renderer = renderPanel(onRefreshRun)
    await flush()

    respond.mockResolvedValueOnce({ id: 'interaction-1', outcome: 'accept' } as never)
    await act(async () => {
      renderer.root.findAllByProps({ 'data-action': 'respond' })[0].props.onClick()
    })
    await flush()

    expect(onRefreshRun).toHaveBeenCalled()
    expect(toastSuccess).toHaveBeenCalledWith('acceptedToast')
    expect(JSON.stringify(renderer.toJSON())).toContain('card-interaction-1')
  })

  test('offers retry and manual refresh controls while showing an error', async () => {
    withInteraction(new Error('offline'))
    const renderer = renderPanel()
    await flush()

    const buttons = renderer.root.findAllByType('button')
    expect(buttons.length).toBeGreaterThanOrEqual(3)
    const retry = buttons.find(button => collectText(button.props.children) === 'retry')
    expect(retry).toBeDefined()

    await act(async () => retry?.props.onClick())
    await flush()
    expect(refresh).toHaveBeenCalledTimes(1)

    const refreshButton = buttons[0]
    await act(async () => refreshButton.props.onClick())
    await flush()
    expect(refresh).toHaveBeenCalledTimes(2)
  })
})

function collectText(children: unknown): string {
  if (typeof children === 'string' || typeof children === 'number') return String(children)
  if (Array.isArray(children)) return children.map(collectText).join('')
  if (React.isValidElement<{ children?: unknown }>(children)) {
    return collectText(children.props.children)
  }
  return ''
}
