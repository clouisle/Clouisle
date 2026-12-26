import { expect, mock, test } from 'bun:test'
import * as React from 'react'
import { act, create, type ReactTestRenderer } from 'react-test-renderer'
import type { ImMessage } from '@/lib/api/im'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

mock.module('@/lib/i18n', () => ({
  useTranslations: () => (key: string) => key,
}))
mock.module('@/lib/link', () => ({
  default: ({
    href,
    children,
    ...props
  }: React.PropsWithChildren<{ href: string }>) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}))
mock.module('streamdown', () => ({
  Streamdown: ({ children }: { children: React.ReactNode }) => (
    <div data-testid="streamdown">{children}</div>
  ),
}))

const { SystemNotificationCard } = await import('./system-notification-card')

function notice(overrides: Partial<ImMessage> = {}): ImMessage {
  return {
    id: 'msg-sys-1',
    conversation_id: 'conv-sys',
    seq: 1,
    content: '**密码即将过期**\n\n您的密码将在 7 天后过期。',
    msg_type: 'system_notice',
    payload: {
      type: 'password.expiring',
      title: '密码即将过期',
      body: '您的密码将在 7 天后过期。',
      level: 'medium',
      link_url: '/app/settings',
    },
    sender_id: null,
    created_at: '2026-12-26T00:00:00Z',
    ...overrides,
  }
}

test('renders structured header, body, and safe internal action link', async () => {
  let renderer!: ReactTestRenderer
  await act(async () => {
    renderer = create(<SystemNotificationCard message={notice()} />)
  })

  const json = JSON.stringify(renderer.toJSON())
  expect(json).toContain('systemNoticeCategoryPassword')
  expect(json).toContain('密码即将过期')
  expect(json).toContain('您的密码将在 7 天后过期。')
  expect(renderer.root.findByType('a').props.href).toBe('/app/settings')
  act(() => renderer.unmount())
})

test('splits legacy markdown title/body and blocks unsafe external link_url', async () => {
  let renderer!: ReactTestRenderer
  await act(async () => {
    renderer = create(
      <SystemNotificationCard
        message={notice({
          payload: {
            type: 'security.login_anomaly',
            level: 'high',
            link_url: '//evil.example.com',
          },
        })}
      />
    )
  })

  const json = JSON.stringify(renderer.toJSON())
  expect(json).toContain('systemNoticeCategorySecurity')
  expect(json).toContain('密码即将过期')
  expect(renderer.root.findAllByType('a')).toHaveLength(0)
  act(() => renderer.unmount())
})
