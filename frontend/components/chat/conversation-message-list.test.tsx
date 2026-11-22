import { describe, expect, mock, test } from 'bun:test'
import type { ReactNode } from 'react'

const jsx = (type: unknown, props: Record<string, unknown>) => ({ type, props })

mock.module('react/jsx-runtime', () => ({ jsx, jsxs: jsx, Fragment: Symbol.for('react.fragment') }))
mock.module('react/jsx-dev-runtime', () => ({ jsxDEV: jsx, Fragment: Symbol.for('react.fragment') }))
mock.module('./message', () => ({
  Message: ({ message, ...props }: { message: { id: string }; children?: ReactNode }) => ({
    type: 'message',
    props: { message, ...props },
  }),
}))

const { ConversationMessageList } = await import('./conversation-message-list')

type Tree = { props: Record<string, unknown> }

function render(props: React.ComponentProps<typeof ConversationMessageList>) {
  return ConversationMessageList(props) as Tree
}

describe('ConversationMessageList', () => {
  test('renders each message read-only with the shared display flags', () => {
    const messages = [
      { id: 'user-1', role: 'user' as const, parts: [{ type: 'text' as const, text: 'Hello' }] },
      { id: 'assistant-1', role: 'assistant' as const, parts: [{ type: 'text' as const, text: 'Hi' }] },
    ]
    const tree = render({
      messages,
      hideToolCalls: true,
      hideMessageActions: true,
      hideReasoning: true,
      hideCitations: true,
      conversationId: 'conversation-1',
      className: 'custom-class',
    })
    const content = JSON.stringify(tree.props.children)

    expect(tree.props.className).toContain('flex-1 overflow-y-auto')
    expect(tree.props.className).toContain('custom-class')
    expect(content).toContain('user-1')
    expect(content).toContain('assistant-1')
    expect(content).toContain('"hideToolCalls":true')
    expect(content).toContain('"hideMessageActions":true')
    expect(content).toContain('"hideReasoning":true')
    expect(content).toContain('"hideCitations":true')
    expect(content).toContain('"conversationId":"conversation-1"')
  })

  test('renders an empty list without message items', () => {
    const tree = render({ messages: [] })

    expect(JSON.stringify(tree.props.children)).not.toContain('"type":"message"')
  })
})
