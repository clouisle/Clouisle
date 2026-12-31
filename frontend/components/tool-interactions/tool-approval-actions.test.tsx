import { afterEach, expect, mock, test } from 'bun:test'
import React from 'react'
import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'

const decide = mock(async () => ({ status: 'ready' }))
const decideRequest = mock(async () => ({ status: 'ready' }))
const toastSuccess = mock(() => {})
const toastError = mock(() => {})

mock.module('@/lib/i18n', () => ({
  useTranslations: () => (key: string) => key,
  useLocale: () => 'en',
}))
mock.module('sonner', () => ({ toast: { success: toastSuccess, error: toastError } }))
mock.module('@/lib/api/tool-approvals', () => ({
  toolExecutionsApi: { decide },
  toolApprovalsApi: { decide: decideRequest },
}))

const { ToolApprovalActions } = await import('./tool-approval-actions')

globalThis.IS_REACT_ACT_ENVIRONMENT = true
// oxlint-disable-next-line typescript/no-redundant-type-constituents
let renderer: ReactTestRenderer | undefined

afterEach(() => {
  if (renderer) {
    act(() => {
      renderer?.unmount()
    })
    renderer = undefined
  }
  decide.mockClear()
  decideRequest.mockClear()
  toastSuccess.mockClear()
  toastError.mockClear()
})

function render(node: React.ReactElement) {
  act(() => {
    renderer = create(node)
  })
  return renderer!
}

function textOf(value: unknown): string {
  if (typeof value === 'string' || typeof value === 'number') return String(value)
  if (Array.isArray(value)) return value.map(textOf).join('')
  if (value && typeof value === 'object' && 'props' in (value as { props?: unknown })) {
    return textOf((value as { props: { children?: unknown } }).props.children)
  }
  return ''
}

/** The pressable whose visible label is ``label``. */
function button(root: ReactTestRenderer, label: string) {
  return root.root.findAll(
    item =>
      typeof item.props?.onClick === 'function' &&
      textOf(item.props?.children).includes(label),
  )[0]
}

test('approves the execution through the execution-level endpoint', async () => {
  const onResolved = mock(() => {})
  const tree = render(
    <ToolApprovalActions executionId="exec-1" onResolved={onResolved} />,
  )

  const approve = button(tree, 'approve')
  expect(approve).toBeDefined()
  await act(async () => {
    approve.props.onClick({ stopPropagation: () => {} })
  })

  expect(decide).toHaveBeenCalledTimes(1)
  const [executionId, input] = decide.mock.calls[0] as [string, Record<string, string>]
  expect(executionId).toBe('exec-1')
  expect(input.decision).toBe('approve')
  // One click records one decision.
  expect(input.idempotency_key).toBeTruthy()
  expect(onResolved).toHaveBeenCalled()
})

test('decides the exact request whose preview was displayed', async () => {
  const tree = render(<ToolApprovalActions executionId="exec-1" requestId="gate-1" />)
  await act(async () => {
    button(tree, 'approve').props.onClick({ stopPropagation: () => {} })
  })
  expect(decideRequest).toHaveBeenCalledWith('gate-1', expect.objectContaining({ decision: 'approve' }))
  expect(decide).not.toHaveBeenCalled()
})

test('reports a rejected decision without claiming success', async () => {
  decide.mockImplementationOnce(async () => {
    throw new Error('not-authored')
  })
  const onResolved = mock(() => {})
  const tree = render(
    <ToolApprovalActions executionId="exec-2" onResolved={onResolved} />,
  )

  const reject = button(tree, 'reject')
  expect(reject).toBeDefined()
  await act(async () => {
    reject.props.onClick({ stopPropagation: () => {} })
  })

  expect(toastError).toHaveBeenCalledWith('not-authored')
  expect(toastSuccess).not.toHaveBeenCalled()
  expect(onResolved).not.toHaveBeenCalled()
})

test('a decided request shows the outcome instead of usable buttons', () => {
  const tree = render(
    <ToolApprovalActions
      executionId="exec-3"
      subject="format_datetime"
      resolution={{
        status: 'approved',
        decided_by_id: 'user-1',
        decided_by_name: 'qaadmin',
        decided_at: '2026-12-01T05:00:00+00:00',
        pending_others: false,
      }}
    />,
  )

  // The message stays as the record of the request, so it must not keep
  // buttons that can no longer work.
  expect(button(tree, 'approve')).toBeUndefined()
  expect(button(tree, 'reject')).toBeUndefined()

  const outcome = tree.root.findAll(
    item => item.props?.['data-testid'] === 'tool-approval-outcome',
  )
  expect(outcome.length).toBe(1)
  const text = textOf(outcome[0].props.children)
  expect(text).toContain('statuses.approved')
  expect(text).toContain('format_datetime')
  expect(text).toContain('resolution.byDecider')
})

test('a gate still awaiting other approvers says so', () => {
  const tree = render(
    <ToolApprovalActions
      executionId="exec-4"
      resolution={{
        status: 'approved',
        decided_by_id: 'user-1',
        decided_by_name: 'qaadmin',
        decided_at: null,
        pending_others: true,
      }}
    />,
  )

  const outcome = tree.root.findAll(
    item => item.props?.['data-testid'] === 'tool-approval-outcome',
  )
  expect(textOf(outcome[0].props.children)).toContain('resolution.pendingOthers')
})
