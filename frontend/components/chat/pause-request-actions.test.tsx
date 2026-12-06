import { afterEach, expect, mock, test } from 'bun:test'
import React from 'react'
import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'

const getPendingPauseRequest = mock(() => Promise.resolve(null))
const submitPauseRequest = mock(() => Promise.resolve({ pause_request_id: 'p', status: 'submitted' }))
const toastSuccess = mock()
const toastError = mock()
const variableForm = function VariableForm() {}

const tFn = (key: string) => key
mock.module('@/lib/i18n', () => ({ useTranslations: () => tFn, useLocale: () => 'en' }))
mock.module('lucide-react', () => ({
  Check: () => null,
  CirclePause: () => null,
  Loader2: () => null,
  X: () => null,
}))
mock.module('sonner', () => ({ toast: { success: toastSuccess, error: toastError } }))
mock.module('@/lib/api/workflows', () => ({ workflowsApi: { getPendingPauseRequest, submitPauseRequest } }))
mock.module('@/components/chat/variable-form', () => ({ VariableForm: variableForm }))
mock.module('@/components/ui/alert', () => ({
  Alert: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  AlertDescription: ({ children }: { children: React.ReactNode }) => <p>{children}</p>,
}))
mock.module('@/components/ui/button', () => ({
  Button: ({ children, ...props }: React.ButtonHTMLAttributes<HTMLButtonElement>) => <button {...props}>{children}</button>,
}))
mock.module('@/components/ui/textarea', () => ({
  Textarea: (props: React.TextareaHTMLAttributes<HTMLTextAreaElement>) => <textarea {...props} />,
}))

const { PauseRequestActions } = await import('./pause-request-actions')

globalThis.IS_REACT_ACT_ENVIRONMENT = true

const approvalRequest = {
  id: 'pr-1', node_id: 'pause-1', node_name: 'Approval', mode: 'approval' as const,
  title: 'Review', description: 'Check the quote', input_variables: [],
  workflow_name: 'Budget Flow', triggered_by_name: 'alice', triggered_at: '2026-01-01T00:00:00Z',
  approver_ids: ['u-1'], approver_names: ['alice'], can_submit: true,
}

const renderers: ReactTestRenderer[] = []
afterEach(() => {
  for (const renderer of renderers) act(() => renderer.unmount())
  renderers.length = 0
  getPendingPauseRequest.mockReset()
  submitPauseRequest.mockReset()
})

async function render(props: Record<string, unknown>) {
  let renderer: ReactTestRenderer
  await act(async () => {
    renderer = create(<PauseRequestActions workflowId="wf-1" runId="run-1" pauseRequestId="pr-1" {...props} />)
    await Promise.resolve()
  })
  renderers.push(renderer!)
  return renderer!
}

function buttons(renderer: ReactTestRenderer) {
  return renderer.root.findAllByType('button').map((node) => String(node.children.join('')))
}

test('controlled approval renders content and submits decision with comment', async () => {
  const onSubmit = mock(() => {})
  const renderer = await render({
    request: approvalRequest,
    values: {},
    onValuesChange: mock(),
    onSubmit,
    submitting: false,
    error: null,
  })

  expect(JSON.stringify(renderer.toJSON())).toContain('Check the quote')
  expect(JSON.stringify(renderer.toJSON())).toContain('Budget Flow')
  expect(JSON.stringify(renderer.toJSON())).toContain('pause.typeApproval')
  expect(JSON.stringify(renderer.toJSON())).toContain('pause.triggeredBy')
  expect(buttons(renderer).some((b) => b.includes('pause.approve'))).toBe(true)
  expect(buttons(renderer).some((b) => b.includes('pause.reject'))).toBe(true)

  await act(async () => {
    renderer.root.findAllByType('button').find((b) => String(b.children.join('')).includes('pause.approve'))!.props.onClick()
  })

  expect(onSubmit).toHaveBeenCalledWith({ decision: 'approved' }, '')
})

test('controlled variables mode renders the shared form and empty-variable submit', async () => {
  const onSubmit = mock(() => {})
  const values = { price: 42 }
  const renderer = await render({
    request: { ...approvalRequest, mode: 'variables', input_variables: [{ name: 'price', type: 'number', required: true }] },
    values,
    onValuesChange: mock(),
    onSubmit,
    submitting: false,
    error: null,
  })

  const form = renderer.root.findAllByType(variableForm)[0]
  expect(form.props.values).toEqual(values)
  expect(form.props.submitLabel).toBe('pause.submit')
  await act(async () => { form.props.onSubmit() })
  expect(onSubmit).toHaveBeenCalledWith(values, '')

  const empty = await render({
    request: { ...approvalRequest, mode: 'variables', input_variables: [] },
    values: {},
    onValuesChange: mock(),
    onSubmit,
    submitting: false,
    error: null,
  })
  await act(async () => {
    empty.root.findAllByType('button').find((b) => String(b.children.join('')).includes('pause.submit'))!.props.onClick()
  })
  expect(onSubmit).toHaveBeenLastCalledWith({}, '')
})

test('variables-mode request shows its description like approval', async () => {
  const renderer = await render({
    request: {
      ...approvalRequest,
      mode: 'variables',
      description: '请填写预算金额，并上传支持文件。',
      input_variables: [{ name: 'price', type: 'number', required: true }],
    },
    values: {},
    onValuesChange: mock(),
    onSubmit: mock(),
    submitting: false,
    error: null,
  })

  expect(JSON.stringify(renderer.toJSON())).toContain('请填写预算金额，并上传支持文件。')
  expect(JSON.stringify(renderer.toJSON())).toContain('pause.typeInput')
})

test('require-all approval shows progress, submitted state and hides actions once submitted', async () => {
  const renderer = await render({
    request: {
      ...approvalRequest,
      require_all: true,
      approver_ids: ['u-a', 'u-b'],
      approver_names: ['alice', 'bob'],
      approvals: [
        { approver_id: 'u-a', username: 'alice', decision: 'approved', comment: null, submitted_at: null },
      ],
      already_submitted: true,
    },
    values: {},
    onValuesChange: mock(),
    onSubmit: mock(),
    submitting: false,
    error: null,
    canSubmit: false,
  })

  const json = JSON.stringify(renderer.toJSON())
  expect(json).toContain('pause.approvalProgress')
  expect(json).toContain('pause.alreadySubmitted')
  expect(json).toContain('pause.approverStatusApproved')
  expect(json).toContain('pause.approverStatusPending')
  // 当前用户已提交后，不再渲染操作按钮（审批未全部完成时由他人继续处理）
  expect(buttons(renderer).some((b) => b.includes('pause.approve'))).toBe(false)
  expect(buttons(renderer).some((b) => b.includes('pause.reject'))).toBe(false)

  // 未提交时仍显示通过/拒绝操作
  const actionable = await render({
    request: {
      ...approvalRequest,
      require_all: true,
      approver_ids: ['u-a', 'u-b'],
      approver_names: ['alice', 'bob'],
      approvals: [],
      already_submitted: false,
    },
    values: {},
    onValuesChange: mock(),
    onSubmit: mock(),
    submitting: false,
    error: null,
    canSubmit: true,
  })
  expect(buttons(actionable).some((b) => b.includes('pause.approve'))).toBe(true)
  expect(buttons(actionable).some((b) => b.includes('pause.reject'))).toBe(true)
  expect(JSON.stringify(actionable.toJSON())).toContain('pause.approvalProgress')
})

test('disables controls for non-approvers and shows the notice', async () => {
  const renderer = await render({
    request: approvalRequest,
    values: {},
    onValuesChange: mock(),
    onSubmit: mock(),
    submitting: false,
    error: null,
    canSubmit: false,
    approverNames: ['alice'],
  })

  for (const button of renderer.root.findAllByType('button')) {
    expect(button.props.disabled).toBe(true)
  }
  expect(JSON.stringify(renderer.toJSON())).toContain('pause.approversOnly')
})

test('self-managed full mode loads, submits and resolves', async () => {
  getPendingPauseRequest.mockImplementationOnce(async () => approvalRequest)
  submitPauseRequest.mockImplementationOnce(async () => ({ pause_request_id: 'pr-1', status: 'submitted' }))
  const onResolved = mock(() => {})
  const renderer = await render({ onResolved })

  await act(async () => { await Promise.resolve() })
  await act(async () => { await Promise.resolve() })
  expect(buttons(renderer).some((b) => b.includes('pause.approve'))).toBe(true)

  await act(async () => {
    renderer.root.findAllByType('button').find((b) => String(b.children.join('')).includes('pause.approve'))!.props.onClick()
  })
  await act(async () => { await Promise.resolve() })

  expect(submitPauseRequest).toHaveBeenCalledWith('wf-1', 'run-1', 'pr-1', { decision: 'approved' }, '')
  expect(toastSuccess).toHaveBeenCalledWith('pause.submitted')
  expect(onResolved).toHaveBeenCalled()
})

test('self-managed compact approval shows buttons and submits', async () => {
  getPendingPauseRequest.mockImplementationOnce(async () => approvalRequest)
  submitPauseRequest.mockImplementationOnce(async () => ({ pause_request_id: 'pr-1', status: 'submitted' }))
  const renderer = await render({ variant: 'compact' })

  await act(async () => { await Promise.resolve() })
  await act(async () => { await Promise.resolve() })
  expect(buttons(renderer).some((b) => b.includes('pause.approve'))).toBe(true)

  await act(async () => {
    renderer.root.findAllByType('button').find((b) => String(b.children.join('')).includes('pause.approve'))!.props.onClick({ stopPropagation: mock() })
  })
  await act(async () => { await Promise.resolve() })

  expect(submitPauseRequest).toHaveBeenCalledWith('wf-1', 'run-1', 'pr-1', { decision: 'approved' }, '')
})


test('self-managed compact approval keeps retry controls after a submission error', async () => {
  getPendingPauseRequest.mockImplementationOnce(async () => approvalRequest)
  submitPauseRequest.mockImplementationOnce(async () => { throw new Error('network') })
  const renderer = await render({ variant: 'compact' })

  await act(async () => { await Promise.resolve() })
  await act(async () => { await Promise.resolve() })
  await act(async () => {
    renderer.root.findAllByType('button').find((b) => String(b.children.join('')).includes('pause.approve'))!.props.onClick({ stopPropagation: mock() })
  })
  await act(async () => { await Promise.resolve() })

  expect(buttons(renderer).some((button) => button.includes('pause.approve'))).toBe(true)
  expect(toastError).toHaveBeenCalledWith('pause.submitError')
})

test('self-managed compact variables routes to the run page', async () => {
  getPendingPauseRequest.mockImplementationOnce(async () => ({
    ...approvalRequest, mode: 'variables', input_variables: [{ name: 'price', type: 'number', required: true }],
  }))
  const renderer = await render({ variant: 'compact' })

  await act(async () => { await Promise.resolve() })
  await act(async () => { await Promise.resolve() })

  const link = renderer.root.findAll((node) => node.type === 'a')[0]
  expect(link).toBeDefined()
  expect(link.props.href).toBe('/run/wf-1?type=workflow&run=run-1')
})

test('self-managed load failure surfaces the error instead of the form', async () => {
  getPendingPauseRequest.mockImplementationOnce(async () => { throw new Error('offline') })
  const onResolved = mock(() => {})
  const renderer = await render({ onResolved })

  await act(async () => { await Promise.resolve() })
  await act(async () => { await Promise.resolve() })

  expect(JSON.stringify(renderer.toJSON())).toContain('pause.loadError')
  expect(buttons(renderer).some((b) => b.includes('pause.approve'))).toBe(false)
})

test('self-managed full-mode submission failure keeps the form and reports the error', async () => {
  getPendingPauseRequest.mockImplementationOnce(async () => approvalRequest)
  submitPauseRequest.mockImplementationOnce(async () => { throw new Error('network') })
  const onResolved = mock(() => {})
  const renderer = await render({ onResolved })

  await act(async () => { await Promise.resolve() })
  await act(async () => { await Promise.resolve() })
  await act(async () => {
    renderer.root.findAllByType('button').find((b) => String(b.children.join('')).includes('pause.approve'))!.props.onClick()
  })
  await act(async () => { await Promise.resolve() })

  expect(JSON.stringify(renderer.toJSON())).toContain('pause.submitError')
  expect(toastError).toHaveBeenCalledWith('pause.submitError')
  expect(onResolved).not.toHaveBeenCalled()
})

test('self-managed require-all partial submission reports pending and keeps waiting', async () => {
  getPendingPauseRequest.mockImplementationOnce(async () => ({
    ...approvalRequest,
    require_all: true,
    approver_ids: ['u-a', 'u-b'],
    approver_names: ['alice', 'bob'],
    approvals: [],
    already_submitted: false,
  }))
  submitPauseRequest.mockImplementationOnce(async () => ({ pause_request_id: 'pr-1', status: 'pending' }))
  const onResolved = mock(() => {})
  const renderer = await render({ onResolved })

  await act(async () => { await Promise.resolve() })
  await act(async () => { await Promise.resolve() })
  await act(async () => {
    renderer.root.findAllByType('button').find((b) => String(b.children.join('')).includes('pause.approve'))!.props.onClick()
  })
  await act(async () => { await Promise.resolve() })

  expect(submitPauseRequest).toHaveBeenCalled()
  expect(toastSuccess).toHaveBeenCalledWith('pause.submittedWaiting')
  expect(onResolved).toHaveBeenCalled()
})

test('require-all submission sends the comment with the decision', async () => {
  const onSubmit = mock(() => {})
  const renderer = await render({
    request: {
      ...approvalRequest,
      require_all: true,
      approver_ids: ['u-a', 'u-b'],
      approver_names: ['alice', 'bob'],
      approvals: [],
      already_submitted: false,
    },
    values: {},
    onValuesChange: mock(),
    onSubmit,
    submitting: false,
    error: null,
    canSubmit: true,
  })

  // 填写审批意见后提交
  await act(async () => {
    renderer.root.findAllByType('textarea')[0].props.onChange({ target: { value: '同意，请继续' } })
  })
  await act(async () => {
    renderer.root.findAllByType('button').find((b) => String(b.children.join('')).includes('pause.reject'))!.props.onClick()
  })

  expect(onSubmit).toHaveBeenCalledWith({ decision: 'rejected' }, '同意，请继续')
})

test('shows the owner-admin-only notice when no approver names exist', async () => {
  const renderer = await render({
    request: approvalRequest,
    values: {},
    onValuesChange: mock(),
    onSubmit: mock(),
    submitting: false,
    error: null,
    canSubmit: false,
    approverNames: [],
  })

  expect(JSON.stringify(renderer.toJSON())).toContain('pause.ownerAdminOnly')
  for (const button of renderer.root.findAllByType('button')) {
    expect(button.props.disabled).toBe(true)
  }
})

test('submitting state disables actions and renders the full-mode error alert', async () => {
  const renderer = await render({
    request: approvalRequest,
    values: {},
    onValuesChange: mock(),
    onSubmit: mock(),
    submitting: true,
    error: 'pause.submitError',
  })

  expect(JSON.stringify(renderer.toJSON())).toContain('pause.submitError')
  for (const button of renderer.root.findAllByType('button')) {
    expect(button.props.disabled).toBe(true)
  }
})

test('self-managed with no pending request renders nothing', async () => {
  // afterEach 的 mockReset 会清掉默认实现，这里显式声明返回 null
  getPendingPauseRequest.mockImplementation(async () => null)
  const renderer = await render({ onResolved: mock(() => {}) })

  await act(async () => { await Promise.resolve() })
  await act(async () => { await Promise.resolve() })

  expect(JSON.stringify(renderer.toJSON())).toBe('null')
})
