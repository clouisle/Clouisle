import { expect, mock, test } from 'bun:test'

const jsx = (type: unknown, props: Record<string, unknown>) => ({ type, props })
const Textarea = function Textarea() {}

mock.module('react/jsx-runtime', () => ({ jsx, jsxs: jsx, Fragment: Symbol.for('react.fragment') }))
mock.module('@/components/ui/textarea', () => ({ Textarea }))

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

test('forwards the prompt value and edits as plain text', () => {
  const { tree, onChange } = render()

  expect(tree.type).toBe(Textarea)
  expect(tree.props).toMatchObject({
    value: 'Hello {{query',
    placeholder: 'Write a prompt',
  })
  expect(tree.props.className).toContain('custom')

  ;(tree.props.onChange as (event: { target: { value: string } }) => void)({ target: { value: 'Updated' } })
  expect(onChange).toHaveBeenCalledWith('Updated')
})

test('supports readOnly mode', () => {
  const tree = PromptEditor({
    value: 'Hello',
    onChange: mock(() => {}),
    readOnly: true,
  }) as unknown as EditorNode

  expect(tree.props.readOnly).toBe(true)
})
