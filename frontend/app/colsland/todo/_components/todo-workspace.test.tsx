import { afterEach, describe, expect, mock, spyOn, test } from 'bun:test'
import React from 'react'
import { NextIntlClientProvider } from 'next-intl'
import { AppRouterContext } from 'next/dist/shared/lib/app-router-context.shared-runtime'
import {
  PathnameContext,
  SearchParamsContext,
} from 'next/dist/shared/lib/hooks-client-context.shared-runtime'

import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'
import {
  ApiError,
  authApi,
  colslandTodoApi,
  teamsApi,
  type Todo,
  type TodoListResponse,
  type User,
  type UserTeamInfo,
} from '@/lib/api'
import { TeamProvider, useTeam } from '@/contexts/team-context'
import platformMessages from '@/i18n/en/platform.json'
import { TodoWorkspace } from './todo-workspace'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

const testGlobals = globalThis as typeof globalThis & { localStorage: Storage }

let renderer: ReactTestRenderer | undefined
let setSearchParams: ((params: URLSearchParams) => void) | undefined
let changeTeam: ((team: UserTeamInfo) => void) | undefined

const router = {
  back: mock(() => {}),
  forward: mock(() => {}),
  refresh: mock(() => {}),
  push: mock(() => {}),
  replace: mock((url: string) => {
    const query = url.includes('?') ? url.slice(url.indexOf('?') + 1) : ''
    setSearchParams?.(new URLSearchParams(query))
  }),
  prefetch: mock(() => Promise.resolve()),
}

function storage(): Storage {
  const values = new Map<string, string>()
  return {
    getItem: key => values.get(key) ?? null,
    setItem: (key, value) => {
      values.set(key, value)
    },
    removeItem: key => {
      values.delete(key)
    },
    clear: () => values.clear(),
    key: index => Array.from(values.keys())[index] ?? null,
    get length() {
      return values.size
    },
  }
}

function team(id: string, name: string): UserTeamInfo {
  return {
    id,
    name,
    description: null,
    avatar_url: null,
    role: 'owner',
    joined_at: '2026-01-01T00:00:00Z',
  }
}

function todo(overrides: Partial<Todo> = {}): Todo {
  return {
    id: 'todo-1',
    title: 'Existing task',
    description: null,
    status: 'todo',
    priority: 'normal',
    due_date: null,
    project_id: null,
    project_name: null,
    assignee_id: 'user-1',
    assignee_name: 'Ada',
    parent_id: null,
    updated_at: '2026-11-27T10:00:00Z',
    created_at: '2026-11-20T10:00:00Z',
    can_edit: true,
    can_delete: true,
    subtask_total: 0,
    subtask_completed: 0,
    ...overrides,
  }
}

function response(overrides: Partial<TodoListResponse> = {}): TodoListResponse {
  return {
    items: [],
    members: [{ id: 'user-1', name: 'Ada' }],
    projects: [],
    can_view_team: false,
    has_tasks: false,
    ...overrides,
  }
}

function TeamProbe() {
  const { setCurrentTeam } = useTeam()
  React.useEffect(() => { changeTeam = setCurrentTeam }, [setCurrentTeam])
  return null
}

function Harness({ initialQuery }: { initialQuery: string }) {
  const [params, setParams] = React.useState(
    () => new URLSearchParams(initialQuery),
  )
  React.useEffect(() => { setSearchParams = setParams }, [setParams])
  return (
    <NextIntlClientProvider locale="en" timeZone="UTC" messages={platformMessages}>
      <AppRouterContext.Provider value={router}>
        <PathnameContext.Provider value="/colsland/todo">
          <SearchParamsContext.Provider value={params}>
            <TeamProvider>
              <TeamProbe />
              <TodoWorkspace />
            </TeamProvider>
          </SearchParamsContext.Provider>
        </PathnameContext.Provider>
      </AppRouterContext.Provider>
    </NextIntlClientProvider>
  )
}

async function settle(times = 4) {
  for (let index = 0; index < times; index += 1) {
    await act(async () => {
      const { promise, resolve } = Promise.withResolvers<void>()
      setTimeout(resolve, 0)
      await promise
    })
  }
}

afterEach(() => {
  if (renderer) act(() => renderer!.unmount())
  renderer = undefined
  mock.restore()
  router.replace.mockClear()
  setSearchParams = undefined
  changeTeam = undefined
})

async function mount(initialQuery = 'scope=mine') {
  testGlobals.localStorage = storage()
  spyOn(authApi, 'getCurrentUser').mockResolvedValue({
    id: 'user-1',
    username: 'Ada',
  } as User)
  spyOn(teamsApi, 'getMyTeams').mockResolvedValue([
    team('team-1', 'Platform'),
    team('team-2', 'Demo'),
  ])
  await act(async () => {
    renderer = create(<Harness initialQuery={initialQuery} />)
  })
  await settle()
}

describe('TodoWorkspace scope recovery', () => {
  test('recovers to my tasks when a member scope is not authorized', async () => {
    const list = spyOn(colslandTodoApi, 'list').mockResolvedValue(response())
    await mount('scope=member&member=user-2')
    await settle()

    expect(list).toHaveBeenCalled()
    expect(list.mock.calls[0]?.[0]).toBe('team-1')
    expect(list.mock.calls[0]?.[1]?.scope).toBe('member')
    expect(router.replace).toHaveBeenCalled()
    const lastCall = router.replace.mock.calls.at(-1)?.[0]
    expect(lastCall).toContain('scope=mine')
    expect(lastCall).not.toContain('member=')
    expect(list.mock.calls.at(-1)?.[1]?.scope).toBe('mine')
  })

  test('recovers to my tasks when the backend denies the requested scope', async () => {
    const list = spyOn(colslandTodoApi, 'list')
      .mockRejectedValueOnce(new ApiError(6730, 'todo access denied'))
      .mockResolvedValue(response())
    await mount('scope=member&member=user-2')
    await settle()

    expect(router.replace).toHaveBeenCalled()
    expect(list.mock.calls.at(-1)?.[1]?.scope).toBe('mine')
    expect(document.body.textContent).toContain('Todo')
  })

  test('clears stale tasks when a later fetch fails', async () => {
    const list = spyOn(colslandTodoApi, 'list')
      .mockResolvedValueOnce(response({ items: [todo()], has_tasks: true }))
      .mockRejectedValueOnce(new ApiError(500, 'boom'))
    await mount('scope=mine')
    expect(document.body.textContent).toContain('Existing task')

    await act(async () => {
      setSearchParams?.(new URLSearchParams('scope=mine&sort=title'))
    })
    await settle()
    expect(list).toHaveBeenCalledTimes(2)

    expect(document.body.textContent).not.toContain('Existing task')
    expect(document.body.textContent).toContain('Tasks could not be loaded.')
  })

  test('switching teams clears member/project scope and stale content', async () => {
    const list = spyOn(colslandTodoApi, 'list').mockImplementation(async teamId =>
      response({
        items: [todo({ id: `${teamId}-task`, title: `${teamId} task` })],
        members: [
          { id: 'user-1', name: 'Ada' },
          { id: 'user-2', name: 'Grace' },
        ],
        can_view_team: true,
        has_tasks: true,
      }),
    )
    router.replace.mockClear()
    await mount('scope=member&member=user-2&project_id=p1')
    expect(document.body.textContent).toContain('team-1 task')

    await act(async () => {
      changeTeam?.(team('team-2', 'Demo'))
    })
    await settle()

    const resetCall = router.replace.mock.calls
      .map(call => call[0])
      .find(url => url.includes('scope=mine'))
    expect(resetCall).toBeDefined()
    expect(resetCall).not.toContain('member=')
    expect(resetCall).not.toContain('project_id=')
    expect(list.mock.calls.at(-1)?.[0]).toBe('team-2')
    expect(list.mock.calls.at(-1)?.[1]?.scope).toBe('mine')
    expect(list.mock.calls.at(-1)?.[1]?.project_id).toEqual([])
    expect(document.body.textContent).not.toContain('team-1 task')
    expect(document.body.textContent).toContain('team-2 task')
  })
})
