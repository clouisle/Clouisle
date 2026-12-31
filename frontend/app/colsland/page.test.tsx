import { afterEach, describe, expect, mock, spyOn, test } from 'bun:test'
import React from 'react'
import { NextIntlClientProvider } from '@/lib/i18n'
import { act, create } from '@/test-utils/rtl-renderer'
import type { ReactTestRenderer } from '../../test-utils/rtl-renderer'
import { authApi, colslandApi, teamsApi, type User } from '@/lib/api'
import platformMessages from '@/i18n/en/platform.json'
import commonMessages from '@/i18n/en/common.json'
import ColslandPage from './page'

mock.module('@/lib/navigation', () => ({
  useRouter: () => router,
  usePathname: () => '/colsland',
  useSearchParams: () => new URLSearchParams(),
}))

const router = { back: mock(() => {}), forward: mock(() => {}), refresh: mock(() => {}), push: mock(() => {}), replace: mock(() => {}), prefetch: mock(() => Promise.resolve()) }
let renderer: ReactTestRenderer | undefined

globalThis.IS_REACT_ACT_ENVIRONMENT = true

function storage(): Storage {
  const values = new Map<string, string>()
  return {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => { values.set(key, value) },
    removeItem: (key: string) => { values.delete(key) },
    clear: () => values.clear(),
    key: (index: number) => Array.from(values.keys())[index] ?? null,
    get length() { return values.size },
  }
}

function renderPage() {
  return create(
    <NextIntlClientProvider
      locale="en"
      timeZone="UTC"
      messages={{ ...platformMessages, common: commonMessages.common }}
    >
      <ColslandPage />
    </NextIntlClientProvider>,
  )
}

afterEach(() => {
  if (renderer) act(() => renderer!.unmount())
  renderer = undefined
  mock.restore()
  router.replace.mockClear()
  delete (globalThis as { localStorage?: Storage }).localStorage
})

describe('Colsland project home', () => {
  test('keeps the route behind auth', async () => {
    globalThis.localStorage = storage()
    await act(async () => {
      renderer = renderPage()
    })
    expect(router.replace).toHaveBeenCalledWith('/login?redirect=%2Fcolsland')
    expect(document.querySelector('main[aria-busy="true"]')).not.toBeNull()
    expect(document.querySelector('a[href="/colsland/todo"]')).toBeNull()
    expect(document.querySelector('a[href="/colsland/bot"]')).toBeNull()
  })

  test('lists projects for the current team after authentication', async () => {
    globalThis.localStorage = storage()
    globalThis.localStorage.setItem('access_token', 'token')
    const currentUser = {} as User // AuthGuard only checks presence for this render.
    spyOn(authApi, 'getCurrentUser').mockResolvedValue(currentUser)
    spyOn(teamsApi, 'getMyTeams').mockResolvedValue([
      { id: 'team-1', name: 'Platform', description: null, avatar_url: null, role: 'member', joined_at: new Date().toISOString() },
      { id: 'team-2', name: 'Demo Team', description: null, avatar_url: null, role: 'member', joined_at: new Date().toISOString() },
    ])
    spyOn(colslandApi, 'listProjects').mockResolvedValue({
      items: [{
        id: 'project-1',
        team: { id: 'team-1', name: 'Platform' },
        name: 'Launch plan',
        description: 'Q4 launch',
        icon: null,
        my_role: 'owner',
        member_count: 1,
        agent_count: 0,
        document_count: 2,
        asset_count: 3,
        created_by: null,
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
      }],
      total: 1,
      page: 1,
      page_size: 100,
    })

    await act(async () => {
      renderer = renderPage()
      await Promise.resolve()
      await Promise.resolve()
    })

    expect(document.querySelector('main')).not.toBeNull()
    expect(document.querySelector('a[href="/colsland/todo"]')).not.toBeNull()
    expect(document.querySelector('a[href="/colsland/bot"]')).not.toBeNull()
    expect(document.body.textContent).toContain('Launch plan')
    expect(document.body.textContent).toContain('Q4 launch')
    expect(document.body.textContent).toContain('Platform')
    expect(document.body.textContent).not.toContain('team-1')
  })
})
