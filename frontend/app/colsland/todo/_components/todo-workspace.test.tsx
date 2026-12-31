import { afterEach, describe, expect, mock, spyOn, test } from 'bun:test'
import React from 'react'
import { NextIntlClientProvider } from '@/lib/i18n'

import { act, create } from '@/test-utils/rtl-renderer'
import type { ReactTestRenderer } from '../../../../test-utils/rtl-renderer'
import { fireEvent, within } from '@testing-library/react'
import {
  ApiError,
  authApi,
  colslandTodoApi,
  type Todo,
  type TodoListResponse,
  type User,
} from '@/lib/api'
import platformMessages from '@/i18n/en/platform.json'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

act(() => {
  const bootstrap = create(<div />)
  bootstrap.unmount()
})
// Base UI captures DOM availability at import time; initialize happy-dom first.
const { TodoWorkspace } = await import('./todo-workspace')

const testGlobals = globalThis as typeof globalThis & { localStorage: Storage }

let renderer: ReactTestRenderer | undefined
let setSearchParams: ((params: URLSearchParams) => void) | undefined
let currentSearchParams = new URLSearchParams()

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

mock.module('@/lib/navigation', () => ({
  useRouter: () => router,
  usePathname: () => '/colsland/todo',
  useSearchParams: () => currentSearchParams,
}))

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
    created_by_id: 'user-1',
    created_by_name: 'Ada',
    parent_id: null,
    updated_at: '2026-11-27T10:00:00Z',
    created_at: '2026-11-20T10:00:00Z',
    can_edit: true,
    can_delete: true,
    can_assign: false,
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
    can_view_system: false,
    managed_teams: [],
    has_tasks: false,
    ...overrides,
  }
}

function Harness({ initialQuery }: { initialQuery: string }) {
  const [params, setParams] = React.useState(
    () => new URLSearchParams(initialQuery),
  )
  // The workspace reads `useSearchParams()` on its first render, before any
  // child effect runs, so the shim value is published during render.
  currentSearchParams = params
  React.useEffect(() => {
    setSearchParams = setParams
  }, [setParams])
  return (
    <NextIntlClientProvider locale="en" timeZone="UTC" messages={platformMessages}>
      <TodoWorkspace />
    </NextIntlClientProvider>
  )
}

async function settle(times = 4) {
  for (let index = 0; index < times; index += 1) {
    await act(async () => {
      const { promise, resolve } = Promise.withResolvers<void>()
      setTimeout(() => resolve(), 0)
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
  currentSearchParams = new URLSearchParams()
})

async function mount(
  initialQuery = 'scope=mine',
  seededPreferences?: Record<string, string>,
) {
  Object.defineProperty(globalThis, 'localStorage', {
    value: storage(),
    configurable: true,
    writable: true,
  })
  for (const [key, value] of Object.entries(seededPreferences ?? {})) {
    testGlobals.localStorage.setItem(key, value)
  }
  spyOn(authApi, 'getCurrentUser').mockResolvedValue({
    id: 'user-1',
    username: 'Ada',
  } as User)
  await act(async () => {
    renderer = create(<Harness initialQuery={initialQuery} />)
  })
  await settle()
}

describe('TodoWorkspace personal scope', () => {
  test('loads personal tasks without a team provider or team selection', async () => {
    const list = spyOn(colslandTodoApi, 'list').mockResolvedValue(
      response({ items: [todo()], has_tasks: true }),
    )
    await mount('scope=mine')

    expect(list).toHaveBeenCalledTimes(1)
    expect(list.mock.calls[0]?.[0]).toMatchObject({
      scope: 'mine',
      team_id: null,
      member: null,
    })
    expect(document.body.textContent).toContain('Existing task')
    expect(document.body.textContent).not.toContain('Join or create a team')
    // Personal tasks never expose a team picker.
    expect(document.querySelector('[aria-label="Team"]')).toBeNull()
  })

  test('restores personal preferences without a team-specific key', async () => {
    spyOn(colslandTodoApi, 'list').mockResolvedValue(response())
    await mount('scope=mine', {
      'colsland-todo-preferences:user-1': JSON.stringify({ view: 'list' }),
    })

    expect(
      document.querySelector('[aria-label="List"]')?.getAttribute('aria-pressed'),
    ).toBe('true')
    expect(
      testGlobals.localStorage.getItem('colsland-todo-preferences:user-1'),
    ).not.toBeNull()
    expect(
      testGlobals.localStorage.getItem('colsland-todo-preferences:user-1:team-1'),
    ).toBeNull()
  })

  test('clears stale personal tasks when a later fetch fails', async () => {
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
})

describe('TodoWorkspace task deletion', () => {
  test('keeps the open task when a different task is deleted', async () => {
    let deletedId: string | null = null
    const tasks = [
      todo({ id: 'task-a', title: 'Selected task' }),
      todo({ id: 'task-b', title: 'Other task' }),
    ]
    spyOn(colslandTodoApi, 'list').mockImplementation(async () =>
      response({
        items: tasks.filter(task => task.id !== deletedId),
        has_tasks: true,
      }),
    )
    const remove = spyOn(colslandTodoApi, 'remove').mockImplementation(
      async todoId => {
        deletedId = todoId
        return { id: todoId }
      },
    )
    await mount('scope=mine')

    await act(async () => {
      ;(document.querySelector('[data-todo-id="task-a"]') as HTMLElement).click()
    })
    await settle()
    const titleInput = () =>
      document.querySelector(
        '[data-testid="todo-detail-title"]',
      ) as HTMLInputElement | null
    expect(titleInput()?.value).toBe('Selected task')

    const card = document.querySelector('[data-todo-id="task-b"]') as HTMLElement
    const trigger =
      card.closest('[data-slot="context-menu-trigger"]') ?? card
    await act(async () => {
      fireEvent.contextMenu(trigger, { button: 2, clientX: 20, clientY: 20 })
    })
    const page = within(document.body)
    await act(async () => {
      fireEvent.click(page.getByRole('menuitem', { name: 'Delete' }))
    })
    const dialog = page.getByRole('alertdialog')
    await act(async () => {
      fireEvent.click(within(dialog).getByRole('button', { name: 'Delete' }))
    })
    await settle()

    expect(remove).toHaveBeenCalledWith('task-b')
    expect(document.querySelector('[data-todo-id="task-b"]')).toBeNull()
    expect(titleInput()?.value).toBe('Selected task')
  })

  test('closes the detail sheet when the selected task is deleted', async () => {
    let deletedId: string | null = null
    const tasks = [todo({ id: 'task-a', title: 'Selected task' })]
    spyOn(colslandTodoApi, 'list').mockImplementation(async () =>
      response({
        items: tasks.filter(task => task.id !== deletedId),
        has_tasks: true,
      }),
    )
    spyOn(colslandTodoApi, 'remove').mockImplementation(async todoId => {
      deletedId = todoId
      return { id: todoId }
    })
    await mount('scope=mine')

    const card = document.querySelector('[data-todo-id="task-a"]') as HTMLElement
    await act(async () => {
      card.click()
    })
    await settle()
    expect(document.querySelector('[data-testid="todo-detail-title"]')).not.toBeNull()

    const trigger = card.closest('[data-slot="context-menu-trigger"]') ?? card
    await act(async () => {
      fireEvent.contextMenu(trigger, { button: 2, clientX: 20, clientY: 20 })
    })
    const page = within(document.body)
    await act(async () => {
      fireEvent.click(page.getByRole('menuitem', { name: 'Delete' }))
    })
    const dialog = page.getByRole('alertdialog')
    await act(async () => {
      fireEvent.click(within(dialog).getByRole('button', { name: 'Delete' }))
    })
    await settle()

    expect(document.querySelector('[data-todo-id="task-a"]')).toBeNull()
    expect(document.querySelector('[data-testid="todo-detail-title"]')).toBeNull()
  })
})

describe('TodoWorkspace admin scopes', () => {
  test('recovers to personal tasks when the team is not managed', async () => {
    const list = spyOn(colslandTodoApi, 'list').mockResolvedValue(response())
    await mount('scope=team&team_id=team-1')
    await settle()

    expect(list.mock.calls[0]?.[0]).toMatchObject({
      scope: 'team',
      team_id: 'team-1',
    })
    const lastCall = router.replace.mock.calls.at(-1)?.[0]
    expect(lastCall).toContain('scope=mine')
    expect(lastCall).not.toContain('team_id=')
    expect(list.mock.calls.at(-1)?.[0]).toMatchObject({ scope: 'mine' })
  })

  test('recovers to personal tasks when the backend denies the team scope', async () => {
    const list = spyOn(colslandTodoApi, 'list')
      .mockRejectedValueOnce(new ApiError(6730, 'todo access denied'))
      .mockResolvedValue(response())
    await mount('scope=team&team_id=team-1')
    await settle()

    expect(router.replace).toHaveBeenCalled()
    expect(list.mock.calls.at(-1)?.[0]).toMatchObject({ scope: 'mine' })
    expect(document.body.textContent).toContain('Todo')
  })

  test('drops system scope for callers without the system capability', async () => {
    const list = spyOn(colslandTodoApi, 'list').mockResolvedValue(response())
    await mount('scope=system')
    await settle()

    expect(list.mock.calls[0]?.[0]).toMatchObject({ scope: 'system' })
    expect(router.replace.mock.calls.at(-1)?.[0]).toContain('scope=mine')
    expect(list.mock.calls.at(-1)?.[0]).toMatchObject({ scope: 'mine' })
  })

  test('renders system-wide tasks and forwards the optional person filter', async () => {
    const list = spyOn(colslandTodoApi, 'list').mockResolvedValue(
      response({
        items: [todo({ id: 'system-task', title: 'Grace system task' })],
        members: [
          { id: 'user-1', name: 'Ada' },
          { id: 'user-2', name: 'Grace' },
        ],
        can_view_system: true,
        has_tasks: true,
      }),
    )
    await mount('scope=system&member=user-2')

    expect(list.mock.calls[0]?.[0]).toMatchObject({
      scope: 'system',
      team_id: null,
      member: 'user-2',
    })
    expect(document.body.textContent).toContain('Grace system task')
    expect(document.querySelector('[aria-label="Team"]')).toBeNull()
    expect(document.querySelector('[aria-label="Member"]')).not.toBeNull()
    expect(router.replace).not.toHaveBeenCalledWith('scope=mine')
  })
})

describe('TodoWorkspace scope transitions', () => {
  test('switching from a team scope to personal drops team and member state', async () => {
    const list = spyOn(colslandTodoApi, 'list').mockImplementation(
      async params =>
        response({
          items: [
            todo({
              id: `${params.scope}-task`,
              title: `${params.scope} task`,
            }),
          ],
          members: [
            { id: 'user-1', name: 'Ada' },
            { id: 'user-2', name: 'Grace' },
          ],
          can_view_team: true,
          managed_teams: [{ id: 'team-1', name: 'Platform' }],
          has_tasks: true,
        }),
    )
    await mount('scope=team&team_id=team-1&member=user-2')
    expect(document.body.textContent).toContain('team task')

    await act(async () => {
      setSearchParams?.(new URLSearchParams('scope=mine'))
    })
    await settle()

    expect(list.mock.calls.at(-1)?.[0]).toMatchObject({
      scope: 'mine',
      team_id: null,
      member: null,
    })
    expect(document.body.textContent).not.toContain('team task')
    expect(document.body.textContent).toContain('mine task')
  })

  test('switching managed teams clears the previous team content and member', async () => {
    const list = spyOn(colslandTodoApi, 'list').mockImplementation(
      async params =>
        response({
          items: [
            todo({
              id: `${params.team_id}-task`,
              title: `${params.team_id} task`,
            }),
          ],
          members: [{ id: 'user-1', name: 'Ada' }],
          can_view_team: true,
          managed_teams: [
            { id: 'team-1', name: 'Platform' },
            { id: 'team-2', name: 'Demo' },
          ],
          has_tasks: true,
        }),
    )
    await mount('scope=team&team_id=team-1')
    expect(document.body.textContent).toContain('team-1 task')
    expect(document.querySelector('[aria-label="Team"]')).not.toBeNull()
    expect(document.querySelector('[aria-label="Member"]')).not.toBeNull()

    await act(async () => {
      setSearchParams?.(new URLSearchParams('scope=team&team_id=team-2'))
    })
    await settle()

    expect(list.mock.calls.at(-1)?.[0]).toMatchObject({
      scope: 'team',
      team_id: 'team-2',
      member: null,
    })
    expect(document.body.textContent).not.toContain('team-1 task')
    expect(document.body.textContent).toContain('team-2 task')
  })

  test('ignores a slow response from the previous scope', async () => {
    const first = Promise.withResolvers<TodoListResponse>()
    const second = Promise.withResolvers<TodoListResponse>()
    const list = spyOn(colslandTodoApi, 'list')
      .mockReturnValueOnce(first.promise)
      .mockReturnValueOnce(second.promise)
    await mount('scope=mine')

    await act(async () => {
      setSearchParams?.(new URLSearchParams('scope=system'))
    })
    await settle()

    await act(async () => {
      second.resolve(
        response({
          items: [todo({ id: 'system', title: 'System task' })],
          can_view_system: true,
          has_tasks: true,
        }),
      )
    })
    await settle()
    expect(document.body.textContent).toContain('System task')

    await act(async () => {
      first.resolve(
        response({
          items: [todo({ id: 'personal', title: 'Stale personal task' })],
          has_tasks: true,
        }),
      )
    })
    await settle()

    expect(document.body.textContent).not.toContain('Stale personal task')
    expect(document.body.textContent).toContain('System task')
    expect(list.mock.calls).toHaveLength(2)
  })
})
