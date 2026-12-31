import { afterEach, beforeEach, expect, mock, test } from 'bun:test'
import React from 'react'
import { act, create } from '@/test-utils/rtl-renderer'
import type { ReactTestRenderer } from '../../../test-utils/rtl-renderer'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

let teamRoles = new Map<string, string>()
let teamIdFromHook: string | undefined
const createDirectConversation = mock(async () => ({ id: 'conversation-1' }))
const openConversation = mock(() => {})
const toastError = mock(() => {})

mock.module('@/lib/i18n', () => ({
  useTranslations: (namespace: string) => (key: string) =>
    `${namespace}.${key}`,
}))
mock.module('sonner', () => ({ toast: { error: toastError } }))
mock.module('@/lib/api', () => ({
  imApi: { createDirectConversation },
}))
mock.module('@/lib/im/open-conversation', () => ({
  requestOpenConversation: openConversation,
}))
mock.module('@/hooks/use-team-roles', () => ({
  useTeamRoles: (teamId?: string) => {
    teamIdFromHook = teamId
    return teamRoles
  },
}))
mock.module('@/components/ui/hover-card', () => ({
  HoverCard: ({ children }: { children?: React.ReactNode }) =>
    React.createElement('div', null, children),
  HoverCardTrigger: ({
    render,
    children,
  }: {
    render?: React.ReactElement<{ children?: React.ReactNode }>
    children?: React.ReactNode
  }) =>
    render
      ? React.cloneElement(render, undefined, children)
      : React.createElement('span', null, children),
  HoverCardContent: ({ children }: { children?: React.ReactNode }) =>
    React.createElement('div', { 'data-testid': 'hover-content' }, children),
}))
mock.module('@/components/im/member-card-content', () => ({
  MemberCardContent: ({
    name,
    affiliation,
    statusLine,
    canMessage,
    sending,
    onSend,
    sendLabel,
  }: {
    name: string
    affiliation?: string
    statusLine?: string
    canMessage?: boolean
    sending?: boolean
    onSend?: () => void
    sendLabel: string
  }) =>
    React.createElement(
      'div',
      { 'data-testid': 'member-card' },
      React.createElement('span', { 'data-testid': 'member-name' }, name),
      affiliation
        ? React.createElement('span', { 'data-testid': 'affiliation' }, affiliation)
        : null,
      statusLine
        ? React.createElement('span', { 'data-testid': 'status' }, statusLine)
        : null,
      canMessage
        ? React.createElement(
            'button',
            {
              type: 'button',
              'data-testid': `send-${name}`,
              'aria-label': sendLabel,
              disabled: sending,
              onClick: onSend,
            },
            sending ? 'sending' : 'send',
          )
        : null,
    ),
}))

// Static import is impossible: the UI/API modules must be mocked first.
const { PresenceBar } = await import('./presence-bar')

interface User {
  id: string
  name: string
  color: string
}

function user(id: string, name = id, color = '#123456'): User {
  return { id, name, color }
}

function member(
  userId: string,
  role: 'owner' | 'editor' | 'viewer',
  avatarUrl: string | null = null,
) {
  return {
    id: `member-${userId}`,
    user_id: userId,
    username: userId,
    email: `${userId}@example.test`,
    avatar_url: avatarUrl,
    role,
    joined_at: '2026-01-01T00:00:00Z',
  }
}

let renderer: ReactTestRenderer | undefined

function mount(props: React.ComponentProps<typeof PresenceBar>) {
  renderer = create(<PresenceBar {...props} />)
}

afterEach(() => {
  if (renderer) act(() => renderer!.unmount())
  renderer = undefined
  mock.clearAllMocks()
})

beforeEach(() => {
  teamRoles = new Map()
  teamIdFromHook = undefined
  createDirectConversation.mockImplementation(async () => ({ id: 'conversation-1' }))
})

test('renders nothing without presence entries', () => {
  mount({ users: [] })
  expect(document.body.textContent).toBe('')
  expect(teamIdFromHook).toBeUndefined()
})

test('renders avatars, initials, overflow count and the full name label', () => {
  mount({
    users: [
      user('u1', 'Ada', '#111111'),
      user('u2', 'Bea', '#222222'),
      user('u3', 'Cy', '#333333'),
      user('u4', 'Di', '#444444'),
      user('u5', 'Eve', '#555555'),
      user('u6', 'Fay', '#666666'),
      user('u7', 'Gil', '#777777'),
    ],
    members: [member('u1', 'owner', 'https://media.test/ada.png')],
  })

  const bar = document.querySelector('span[aria-label]')!
  expect(bar.getAttribute('aria-label')).toBe('Ada, Bea, Cy, Di, Eve, Fay, Gil')
  expect(bar.querySelectorAll('img')).toHaveLength(1)
  expect(bar.querySelector('img')?.getAttribute('src')).toBe(
    'https://media.test/ada.png',
  )
  expect(bar.querySelectorAll('[data-testid="member-card"]')).toHaveLength(5)
  expect(bar.textContent).toContain('+2')
  expect(document.body.textContent).not.toContain('Fay')
})

test('resolves team roles first, then project roles and the member fallback', () => {
  teamRoles = new Map([['u1', 'admin']])
  mount({
    users: [
      user('u1', 'Ada'),
      user('u2', 'Bea'),
      user('u3', 'Cy'),
      user('u4', 'Di'),
      user('u5', 'Eve'),
    ],
    members: [
      member('u2', 'owner'),
      member('u3', 'editor'),
      member('u4', 'viewer'),
    ],
    projectTeamId: 'team-1',
    teamName: 'Design',
  })

  const affiliations = Array.from(
    document.querySelectorAll('[data-testid="affiliation"]'),
  ).map(node => node.textContent)
  expect(affiliations).toEqual([
    'Design · teams.roles.admin',
    'Design · platform.colslandWorkspace.roleOwner',
    'Design · platform.colslandWorkspace.roleEditor',
    'Design · platform.colslandWorkspace.roleViewer',
    'Design · platform.colslandWorkspace.mentionCardMember',
  ])
  expect(teamIdFromHook).toBe('team-1')
  expect(
    document.querySelectorAll('[data-testid="status"]')[0].textContent,
  ).toBe('platform.colslandWorkspace.presenceCardEditing')
})

test('starts a direct conversation and opens it', async () => {
  mount({
    users: [user('other', 'Other')],
    projectTeamId: 'team-1',
    currentUserId: 'me',
  })

  const send = document.querySelector<HTMLButtonElement>(
    '[data-testid="send-Other"]',
  )!
  expect(send.getAttribute('aria-label')).toBe(
    'platform.colslandWorkspace.mentionCardSendMessage',
  )

  await act(async () => send.click())

  expect(createDirectConversation).toHaveBeenCalledWith('other', {
    silent: true,
  })
  expect(openConversation).toHaveBeenCalledWith({
    conversationId: 'conversation-1',
  })
  expect(send.disabled).toBe(false)
})

test('ignores clicks without a team and hides messaging for the current user', () => {
  mount({
    users: [user('me', 'Me')],
    currentUserId: 'me',
  })

  expect(document.querySelector('[data-testid="send-Me"]')).toBeNull()
  expect(createDirectConversation).not.toHaveBeenCalled()
})

test('reports a failed conversation and never double-sends while pending', async () => {
  const pending = Promise.withResolvers<{ id: string }>()
  createDirectConversation.mockImplementationOnce(() => pending.promise)
  mount({
    users: [user('other', 'Other')],
    projectTeamId: 'team-1',
  })

  const send = document.querySelector<HTMLButtonElement>(
    '[data-testid="send-Other"]',
  )!
  await act(async () => send.click())
  expect(send.disabled).toBe(true)

  await act(async () => send.click())
  expect(createDirectConversation).toHaveBeenCalledTimes(1)

  await act(async () => {
    pending.reject(new Error('offline'))
    await new Promise(resolve => setTimeout(resolve, 0))
  })

  expect(toastError).toHaveBeenCalledWith(
    'platform.colslandWorkspace.mentionCardSendFailed',
  )
  expect(send.disabled).toBe(false)
})
