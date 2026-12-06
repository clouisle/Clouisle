import { afterEach, describe, expect, mock, test } from 'bun:test'
import * as React from 'react'
import { act, create, type ReactTestRenderer } from 'react-test-renderer'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

const toastError = mock(() => {})
const createDirectConversation = mock(async () => ({ id: 'conversation-9' }))
const requestOpenConversation = mock(() => {})
const roles = new Map<string, string>([['user-bob', 'owner']])

mock.module('@/lib/i18n', () => ({
  useTranslations: (namespace: string) => (key: string) => `${namespace}.${key}`,
}))
mock.module('sonner', () => ({ toast: { error: toastError } }))
mock.module('@/components/ui/hover-card', () => ({
  HoverCard: ({ children }: React.PropsWithChildren) => <div data-hover-card>{children}</div>,
  HoverCardTrigger: ({ children, render }: React.PropsWithChildren<{ render?: React.ReactElement }>) => (
    <div data-hover-trigger>{render ? React.cloneElement(render, {}, children) : children}</div>
  ),
  HoverCardContent: ({ children }: React.PropsWithChildren) => <div data-hover-content>{children}</div>,
}))
mock.module('@/lib/api', () => ({
  imApi: { createDirectConversation },
}))
mock.module('@/lib/collab/presence', () => ({
  colorForUser: (userId: string) => `color-${userId}`,
}))
mock.module('@/lib/im/open-conversation', () => ({ requestOpenConversation }))
mock.module('@/hooks/use-team-roles', () => ({
  useTeamRoles: () => roles,
}))
mock.module('@/components/ui/button', () => ({
  Button: ({ children, ...props }: React.PropsWithChildren<Record<string, unknown>>) => (
    <button {...props}>{children}</button>
  ),
}))
mock.module('@/lib/utils', () => ({
  cn: (...values: unknown[]) => values.filter(Boolean).join(' '),
}))

const { MentionMemberChip } = await import('./mention-member-chip')

const renderers: ReactTestRenderer[] = []

afterEach(() => {
  for (const renderer of renderers.splice(0)) act(() => renderer.unmount())
  toastError.mockClear()
  createDirectConversation.mockClear()
  requestOpenConversation.mockClear()
})

function render(element: React.ReactNode) {
  let renderer!: ReactTestRenderer
  act(() => {
    renderer = create(element)
  })
  renderers.push(renderer)
  return renderer
}

async function flush() {
  await act(async () => {
    await Promise.resolve()
    await Promise.resolve()
    await Promise.resolve()
  })
}

describe('MentionMemberChip', () => {
  test('renders the mention and a message action for another team member', () => {
    const renderer = render(
      <MentionMemberChip
        userId="user-bob"
        name="Bob"
        teamId="team-1"
        teamName="Team One"
        currentUserId="user-alice"
      />
    )

    const text = JSON.stringify(renderer.toJSON())
    expect(text).toContain('@')
    expect(text).toContain('Bob')
    expect(text).toContain('Team One · teams.roles.owner')
    const button = renderer.root.findByType('button')
    expect(button.props['aria-label']).toBe('platform.colslandWorkspace.mentionCardSendMessage')
  })

  test('starts a direct conversation and asks the message center to open it', async () => {
    const renderer = render(
      <MentionMemberChip userId="user-bob" name="Bob" teamId="team-1" currentUserId="user-alice" />
    )

    const button = renderer.root.findByType('button')
    await act(async () => {
      button.props.onClick()
    })
    await flush()

    expect(createDirectConversation).toHaveBeenCalledWith('team-1', 'user-bob', { silent: true })
    expect(requestOpenConversation).toHaveBeenCalledWith({
      conversationId: 'conversation-9',
      teamId: 'team-1',
    })
    expect(toastError).not.toHaveBeenCalled()
    expect(renderer.root.findByType('button').props.disabled).toBe(false)
  })

  test('reports a failed send and re-enables the action', async () => {
    createDirectConversation.mockRejectedValueOnce(new Error('offline') as never)
    const renderer = render(
      <MentionMemberChip userId="user-bob" name="Bob" teamId="team-1" currentUserId="user-alice" />
    )

    await act(async () => {
      renderer.root.findByType('button').props.onClick()
    })
    await flush()

    expect(requestOpenConversation).not.toHaveBeenCalled()
    expect(toastError).toHaveBeenCalledWith('platform.colslandWorkspace.mentionCardSendFailed')
    expect(renderer.root.findByType('button').props.disabled).toBe(false)
  })

  test('hides the message action for the current user and renders avatar or initials', () => {
    const ownChip = render(
      <MentionMemberChip userId="user-alice" name="Alice" teamId="team-1" currentUserId="user-alice" />
    )
    expect(ownChip.root.findAllByType('button')).toHaveLength(0)

    const avatarChip = render(
      <MentionMemberChip userId="user-bob" name="Bob" avatarUrl="/bob.png" />
    )
    expect(avatarChip.root.findAllByType('img')[0].props.src).toBe('/bob.png')

    const initialsChip = render(<MentionMemberChip userId="user-zoe" name="zoe" />)
    const initialNodes = initialsChip.root.findAll(
      node => typeof node.type === 'string' && node.props.style?.backgroundColor === 'color-user-zoe'
    )
    expect(initialNodes.length).toBe(2)
    expect(initialNodes[0].props.children).toBe('Z')
  })
})
