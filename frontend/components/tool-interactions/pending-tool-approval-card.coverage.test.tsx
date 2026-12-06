import React from 'react'
import { afterEach, describe, expect, mock, spyOn, test } from 'bun:test'
import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'

const getExecution = mock(async () => ({
  id: 'execution-1',
  status: 'awaiting_approval',
  operation: 'delete_event',
  connection_account_label: 'work@example.com',
  parameters_preview: { event_id: 'evt-1' },
}))
const decideExecution = mock(async () => ({ decision: { id: 'd-1' }, execution_status: 'ready' }))
const toastSuccess = mock(() => {})
const toastError = mock(() => {})

mock.module('sonner', () => ({
  toast: { success: toastSuccess, error: toastError },
}))
mock.module('@/lib/i18n', () => ({
  useTranslations: () => (key: string) => key,
}))
mock.module('@/lib/link', () => ({
  default: ({ href, children }: React.PropsWithChildren<{ href: string }>) => <a href={href}>{children}</a>,
}))
mock.module('lucide-react', () => ({
  Loader2: () => <span data-icon="loader" />,
  RefreshCw: () => <span data-icon="refresh" />,
  ShieldCheck: () => <span data-icon="shield" />,
}))
mock.module('@/lib/utils', () => ({
  cn: (...values: unknown[]) => values.filter(Boolean).join(' '),
}))
mock.module('@/components/ui/badge', () => ({
  Badge: ({ children, ...props }: React.PropsWithChildren<Record<string, unknown>>) => (
    <span data-badge {...props}>{children}</span>
  ),
}))
mock.module('@/components/ui/button', () => ({
  Button: ({ children, ...props }: React.PropsWithChildren<Record<string, unknown>>) => (
    <button {...props}>{children}</button>
  ),
}))
mock.module('@/lib/api', () => ({
  toolExecutionsApi: { get: getExecution, decide: decideExecution },
}))

// Dynamic import is required: mock.module must be registered before the card
// module binds its API and UI imports.
const { PendingToolApprovalCard } = await import('./pending-tool-approval-card')

globalThis.IS_REACT_ACT_ENVIRONMENT = true

const renderers: ReactTestRenderer[] = []

afterEach(() => {
  for (const renderer of renderers.splice(0)) act(() => renderer.unmount())
  toastSuccess.mockClear()
  toastError.mockClear()
  decideExecution.mockClear()
  getExecution.mockClear()
})

async function flush() {
  await act(async () => {
    await Promise.resolve()
    await Promise.resolve()
    await Promise.resolve()
  })
}

function renderCard(onRefreshRun?: () => void | Promise<void>) {
  let renderer!: ReactTestRenderer
  act(() => {
    renderer = create(
      <PendingToolApprovalCard executionId="execution-1" onRefreshRun={onRefreshRun} compact />
    )
  })
  renderers.push(renderer)
  return renderer
}

function collectText(children: unknown): string {
  if (typeof children === 'string' || typeof children === 'number') return String(children)
  if (Array.isArray(children)) return children.map(collectText).join('')
  if (React.isValidElement<{ children?: unknown }>(children)) return collectText(children.props.children)
  return ''
}

describe('PendingToolApprovalCard refresh and status branches', () => {
  test('resumes the run when an external decision changes the status', async () => {
    getExecution.mockResolvedValueOnce({
      id: 'execution-1',
      status: 'succeeded',
      operation: 'delete_event',
      parameters_preview: {},
    } as never)
    const onRefreshRun = mock(async () => {})
    const renderer = renderCard(onRefreshRun)
    await flush()

    const text = JSON.stringify(renderer.toJSON())
    expect(text).toContain('executionStatuses.succeeded')
    expect(text).not.toContain('approvalDescription')
    expect(onRefreshRun).toHaveBeenCalledTimes(1)
    expect(renderer.root.findAllByProps({ 'data-testid': 'approval-card-approve-btn' })).toHaveLength(0)
    expect(text).toContain('refreshStatus')
  })

  test('manually refreshes the execution and the owning run', async () => {
    const onRefreshRun = mock(async () => {})
    const renderer = renderCard(onRefreshRun)
    await flush()

    const refresh = renderer.root.findAllByType('button').find(button =>
      collectText(button.props.children).includes('refreshStatus')
    )
    await act(async () => {
      refresh?.props.onClick()
      await Promise.resolve()
      await Promise.resolve()
    })

    expect(getExecution).toHaveBeenCalledTimes(2)
    expect(onRefreshRun).toHaveBeenCalled()

    const failingRefresh = mock(async () => {
      throw new Error('refresh failed')
    })
    getExecution.mockResolvedValue({ id: 'execution-1', status: 'awaiting_approval' } as never)
    const second = renderCard(failingRefresh)
    await flush()
    const retry = second.root.findAllByType('button').find(button =>
      collectText(button.props.children).includes('refreshStatus')
    )
    await act(async () => {
      retry?.props.onClick()
      await Promise.resolve()
      await Promise.resolve()
    })
    expect(failingRefresh).toHaveBeenCalled()
  })

  test('surfaces a load error and clears it after a successful refresh', async () => {
    getExecution
      .mockRejectedValueOnce(new Error('offline') as never)
      .mockResolvedValueOnce({
        id: 'execution-1',
        status: 'awaiting_approval',
        operation: 'delete_event',
        parameters_preview: {},
      } as never)
    const renderer = renderCard()
    await flush()

    expect(JSON.stringify(renderer.toJSON())).toContain('offline')
    const refresh = renderer.root.findAllByType('button').find(button =>
      collectText(button.props.children).includes('refreshStatus')
    )
    await act(async () => {
      refresh?.props.onClick()
      await Promise.resolve()
      await Promise.resolve()
    })
    expect(JSON.stringify(renderer.toJSON())).not.toContain('offline')
    expect(JSON.stringify(renderer.toJSON())).toContain('executionStatuses.awaiting_approval')
  })

  test('reports a failed decision and re-enables the actions', async () => {
    decideExecution.mockRejectedValueOnce(new Error('decision failed') as never)
    const renderer = renderCard()
    await flush()

    const approve = renderer.root.findAllByProps({ 'data-testid': 'approval-card-approve-btn' })[0]
    await act(async () => {
      approve.props.onClick()
      await Promise.resolve()
      await Promise.resolve()
    })

    expect(toastError).toHaveBeenCalledWith('decision failed')
    expect(
      renderer.root.findAllByProps({ 'data-testid': 'approval-card-approve-btn' })[0].props.disabled
    ).toBe(false)
  })

  test('marks terminal failures and cancelled executions as destructive', async () => {
    getExecution.mockResolvedValueOnce({
      id: 'execution-1',
      status: 'failed',
      operation: 'delete_event',
      parameters_preview: {},
    } as never)
    const renderer = renderCard()
    await flush()

    const badge = renderer.root.findAllByProps({ 'data-badge': true })[0]
    expect(badge.props.variant).toBe('destructive')
    expect(JSON.stringify(renderer.toJSON())).toContain('executionStatuses.failed')
  })

  test('polls while the execution is awaiting approval', async () => {
    const intervalCallbacks: Array<() => void> = []
    const setInterval = spyOn(globalThis, 'setInterval').mockImplementation(((
      callback: () => void
    ) => {
      intervalCallbacks.push(callback)
      return 1 as unknown as never
    }) as typeof setInterval)
    const clearInterval = spyOn(globalThis, 'clearInterval').mockImplementation(() => {})

    const renderer = renderCard()
    await flush()
    expect(intervalCallbacks.length).toBeGreaterThan(0)

    getExecution.mockResolvedValueOnce({
      id: 'execution-1',
      status: 'awaiting_approval',
      operation: 'delete_event',
      parameters_preview: {},
    } as never)
    await act(async () => {
      intervalCallbacks[0]()
      await Promise.resolve()
      await Promise.resolve()
    })
    expect(getExecution).toHaveBeenCalledTimes(2)

    act(() => renderer.unmount())
    expect(clearInterval).toHaveBeenCalled()
    setInterval.mockRestore()
    clearInterval.mockRestore()
  })
})
