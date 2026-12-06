import { expect, mock, test } from 'bun:test'

const jsx = (type: unknown, props: Record<string, unknown>) => ({ type, props })
const promptVariableEditor = function PromptVariableEditor() {}
const messageSquare = function MessageSquare() {}

mock.module('react', () => ({
  useCallback: (callback: unknown) => callback,
  useMemo: (factory: () => unknown) => factory(),
}))
mock.module('react/jsx-runtime', () => ({ jsx, jsxs: jsx, Fragment: Symbol.for('react.fragment') }))
mock.module('react/jsx-dev-runtime', () => ({ jsxDEV: jsx, Fragment: Symbol.for('react.fragment') }))
mock.module('@/lib/i18n', () => ({
  useTranslations: () => (key: string) => key,
}))
mock.module('lucide-react', () => ({ MessageSquare: messageSquare }))
mock.module('@/components/prompt-variable-editor', () => ({ PromptVariableEditor: promptVariableEditor }))

const { PromptEditor } = await import('./prompt-editor')

type EditorNode = { type: unknown, props: Record<string, unknown> }

function render(value = 'Hello {{query') {
  const onChange = mock(() => {})
  const tree = PromptEditor({
    value,
    onChange,
    placeholder: 'Write a prompt',
    className: 'custom',
  }) as unknown as EditorNode
  return { tree, onChange }
}

test('forwards the prompt and exposes only the system query variable', () => {
  const { tree, onChange } = render()

  expect(tree.type).toBe(promptVariableEditor)
  expect(tree.props).toMatchObject({
    value: 'Hello {{query',
    placeholder: 'Write a prompt',
    className: 'custom',
    groupMode: 'system-user',
    systemGroupLabel: 'systemVariables',
    allowCreateVariable: false,
    showUndefinedWarnings: false,
  })
  expect(tree.props.variables).toEqual([
    { ref: 'query', name: 'query', label: 'systemVars.query', isSystem: true, icon: messageSquare },
  ])
  expect(tree.props.userGroupLabel).toBeUndefined()
  expect(tree.props.onCreateVariable).toBeUndefined()
  expect(tree.props.onUndefinedVariableClick).toBeUndefined()

  ;(tree.props.onChange as (value: string) => void)('Updated')
  expect(onChange).toHaveBeenCalledWith('Updated')
})

test('supports readOnly mode', () => {
  const tree = PromptEditor({
    value: 'Hello',
    onChange: mock(() => {}),
    readOnly: true,
  }) as unknown as EditorNode

  expect(tree.props.readOnly).toBe(true)
  expect(tree.props.allowCreateVariable).toBe(false)
  expect(tree.props.showUndefinedWarnings).toBe(false)
})
