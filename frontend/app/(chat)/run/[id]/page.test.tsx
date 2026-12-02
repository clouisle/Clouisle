import { expect, mock, test } from 'bun:test'

const jsx = (type: unknown, props: Record<string, unknown>) => ({ type, props })
let currentId = 'run-1'
let searchParams = new URLSearchParams()

function Loader2() {}
function AgentRunPage() {}
function WorkflowRunPage() {}

mock.module('react/jsx-runtime', () => ({ jsx, jsxs: jsx, Fragment: Symbol.for('react.fragment') }))
mock.module('react/jsx-dev-runtime', () => ({
  jsxDEV: jsx,
  Fragment: Symbol.for('react.fragment'),
}))
mock.module('@/lib/navigation', () => ({
  useSearchParams: () => searchParams,
  useParams: () => ({ id: currentId }),
}))
mock.module('lucide-react', () => ({ Loader2 }))
mock.module('./_components/agent-run-page', () => ({ AgentRunPage }))
mock.module('./_components/workflow-run-page', () => ({ WorkflowRunPage }))

const { default: UnifiedRunPage } = await import('./page')

test('defaults to the Agent runner for missing or invalid types', () => {
  currentId = 'agent-1'
  searchParams = new URLSearchParams('type=invalid')
  const tree = UnifiedRunPage() as {
    type: unknown
    props: Record<string, unknown>
  }

  expect(tree.type).toBe(AgentRunPage)
  expect(tree.props.id).toBe('agent-1')
})

test('dispatches workflow routes without interpreting debug parameters', () => {
  currentId = 'workflow-1'
  searchParams = new URLSearchParams('type=workflow&debug=true')
  const tree = UnifiedRunPage() as {
    type: unknown
    props: Record<string, unknown>
  }

  expect(tree.type).toBe(WorkflowRunPage)
  expect(tree.props).toEqual({ id: 'workflow-1' })
})
