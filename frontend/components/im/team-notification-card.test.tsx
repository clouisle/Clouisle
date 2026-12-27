import { afterEach, beforeEach, expect, mock, test } from 'bun:test'
import * as React from 'react'
import { act, create, type ReactTestRenderer } from 'react-test-renderer'

import type { ImMessage } from '@/lib/api/im'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

const setCurrentTeam = mock(() => {})
const toastSuccess = mock(() => {})
let currentTeamId = 'team-1'

mock.module('@/lib/i18n', () => ({
  useTranslations: () => (key: string, values?: Record<string, string>) => {
    if (!values) return key
    return Object.entries(values).reduce(
      (text, [name, value]) => text.replace(`{${name}}`, value),
      key
    )
  },
}))
mock.module('sonner', () => ({
  toast: { success: toastSuccess },
}))
mock.module('streamdown', () => ({
  Streamdown: ({ children }: { children: React.ReactNode }) => (
    <div data-testid="streamdown">{children}</div>
  ),
}))
mock.module('@/components/ui/hover-card', () => ({
  HoverCard: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  HoverCardTrigger: ({ render }: { render?: React.ReactNode }) => render ?? null,
  HoverCardContent: ({ children }: { children: React.ReactNode }) => (
    <div data-testid="hover-card-content">{children}</div>
  ),
}))
mock.module('@/components/im/mention-member-chip', () => ({
  MentionMemberChip: ({ name }: { name: string }) => (
    <span data-testid="mention-member-chip">{name}</span>
  ),
}))
mock.module('@/contexts/team-context', () => ({
  useOptionalTeam: () => ({
    teams: [
      { id: 'team-1', name: 'YUNHAI' },
      { id: 'team-2', name: 'Research Team' },
    ],
    currentTeam: { id: currentTeamId, name: currentTeamId },
    isLoading: false,
    setCurrentTeam,
    refreshTeams: mock(async () => {}),
  }),
}))

const { TeamNotificationCard } = await import('./team-notification-card')

function teamMessage(overrides: Partial<ImMessage> = {}): ImMessage {
  return {
    id: 'msg-1',
    conversation_id: 'conv-sys',
    seq: 1,
    content: '**新成员加入**\n\n**长相思兮长相忆** 已加入团队，角色为 **member**。',
    msg_type: 'system_notice',
    payload: {
      type: 'team.member_added',
      title: '新成员加入',
      body: '**长相思兮长相忆** 已加入团队，角色为 **member**。',
      team_id: 'team-2',
      team_name: 'Research Team',
      presentation: { kind: 'card', card_type: 'team_notice', version: 1 },
    },
    sender_id: null,
    created_at: '2026-12-19T01:02:00Z',
    ...overrides,
  }
}

function textOf(node: unknown): string {
  if (typeof node === 'string' || typeof node === 'number') return String(node)
  const children = (node as { children?: unknown[] } | null)?.children
  return Array.isArray(children) ? children.map(textOf).join('') : ''
}

beforeEach(() => {
  currentTeamId = 'team-1'
  setCurrentTeam.mockClear()
  toastSuccess.mockClear()
})

afterEach(() => {
  setCurrentTeam.mockClear()
  toastSuccess.mockClear()
})

test('renders a team card and switches to another team on click', async () => {
  let renderer!: ReactTestRenderer
  await act(async () => {
    renderer = create(
      <TeamNotificationCard
        message={teamMessage()}
        context={{ teamId: 'team-2', teamName: 'Research Team' }}
      />
    )
  })

  expect(textOf(renderer.root)).toContain('Research Team')
  expect(textOf(renderer.root)).toContain('新成员加入')
  expect(textOf(renderer.root)).toContain('长相思兮长相忆')

  const switchButton = renderer.root.findByProps({ 'data-testid': 'team-notice-switch' })
  expect(switchButton.props.title).toBe('teamNoticeSwitchTeam')
  act(() => {
    switchButton.props.onClick({ stopPropagation() {} })
  })
  expect(setCurrentTeam).toHaveBeenCalledWith({ id: 'team-2', name: 'Research Team' })
  expect(toastSuccess).toHaveBeenCalledTimes(1)

  act(() => renderer.unmount())
})

test('shows the current team without a switch action', async () => {
  currentTeamId = 'team-2'
  let renderer!: ReactTestRenderer
  await act(async () => {
    renderer = create(
      <TeamNotificationCard
        message={teamMessage()}
        context={{ teamId: 'team-2', teamName: 'Research Team' }}
      />
    )
  })

  expect(
    renderer.root.findAll((node) => node.props['data-testid'] === 'team-notice-switch')
  ).toHaveLength(0)
  expect(textOf(renderer.root)).toContain('Research Team')
  act(() => renderer.unmount())
})

test('uses fallback icons for unknown and team-prefixed notification types', async () => {
  for (const type of ['team.custom', 'custom.notice']) {
    const message = teamMessage()
    message.payload = { ...(message.payload ?? {}), type }
    let renderer!: ReactTestRenderer
    await act(async () => {
      renderer = create(
        <TeamNotificationCard
          message={message}
          context={{ teamId: 'team-2', teamName: 'Research Team' }}
        />
      )
    })
    expect(textOf(renderer.root)).toContain('Research Team')
    act(() => renderer.unmount())
  }
})
