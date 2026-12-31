import { afterEach, describe, expect, mock, spyOn, test } from 'bun:test'
import React from 'react'
import { NextIntlClientProvider } from '@/lib/i18n'

import { act, create } from '@/test-utils/rtl-renderer'
import type { ReactTestRenderer } from '../../../../test-utils/rtl-renderer'
import { colslandTodoApi, authApi, type Todo, type TodoListResponse, type User } from '@/lib/api'
import platformMessages from '@/i18n/en/platform.json'
import { TodoWorkspace } from './todo-workspace'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

mock.module('@/components/ui/sheet', () => ({
  Sheet: ({ open, children }: { open?: boolean; children?: React.ReactNode }) =>
    open ? React.createElement('div', { 'data-sheet': 'open' }, children) : null,
  SheetContent: ({ children }: { children?: React.ReactNode }) => React.createElement('div', null, children),
  SheetHeader: ({ children }: { children?: React.ReactNode }) => React.createElement('div', null, children),
  SheetTitle: ({ children }: { children?: React.ReactNode }) => React.createElement('h2', null, children),
  SheetDescription: ({ children }: { children?: React.ReactNode }) => React.createElement('p', null, children),
  SheetFooter: ({ children }: { children?: React.ReactNode }) => React.createElement('div', null, children),
}))

const testGlobals = globalThis as typeof globalThis & { localStorage: Storage }

const todoMessages = platformMessages.platform.colslandTodo
const label = (key: string): string =>
  key.split('.').reduce<unknown>(
    (node, part) => (node && typeof node === 'object' ? (node as Record<string, unknown>)[part] : undefined),
    todoMessages,
  ) as string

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
  const [params, setParams] = React.useState(() => new URLSearchParams(initialQuery))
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

async function mount(initialQuery = 'scope=mine', seededPreferences?: Record<string, string>) {
  testGlobals.localStorage = storage()
  for (const [key, value] of Object.entries(seededPreferences ?? {})) {
    testGlobals.localStorage.setItem(key, value)
  }
  spyOn(authApi, 'getCurrentUser').mockResolvedValue({ id: 'user-1', username: 'Ada' } as User)
  await act(async () => {
    renderer = create(<Harness initialQuery={initialQuery} />)
  })
  await settle()
}

function clickByLabel(ariaLabel: string) {
  const button = document.querySelector(`[aria-label="${ariaLabel}"]`) as HTMLElement
  expect(button).not.toBeNull()
  act(() => button.click())
}

describe('TodoWorkspace sorting and view preferences', () => {
  test('sorts by a table column and toggles the direction on repeat', async () => {
    spyOn(colslandTodoApi, 'list').mockResolvedValue(
      response({ items: [todo()], has_tasks: true }),
    )
    await mount('scope=mine', {
      'colsland-todo-preferences:user-1': JSON.stringify({ view: 'table' }),
    })

    const titleHeader = () =>
      Array.from(document.querySelectorAll('th button')).find(
        button => button.textContent?.trim() === 'Title',
      ) as HTMLElement
    expect(titleHeader()).not.toBeNull()

    act(() => titleHeader().click())
    await settle()
    let lastCall = router.replace.mock.calls.at(-1)?.[0] as string
    expect(lastCall).toContain('sort=title')
    expect(lastCall).toContain('direction=asc')

    act(() => titleHeader().click())
    await settle()
    lastCall = router.replace.mock.calls.at(-1)?.[0] as string
    expect(lastCall).toContain('sort=title')
    expect(lastCall).not.toContain('direction=asc')
  })

  test('changes the view and persists the preference', async () => {
    spyOn(colslandTodoApi, 'list').mockResolvedValue(
      response({ items: [todo()], has_tasks: true }),
    )
    await mount('scope=mine')

    clickByLabel('Table')
    await settle()
    expect(document.querySelector('table')).not.toBeNull()
    expect(
      testGlobals.localStorage.getItem('colsland-todo-preferences:user-1'),
    ).toContain('table')
  })
})

describe('TodoWorkspace board interactions', () => {
  test('moves an editable card to another column and refreshes', async () => {
    const list = spyOn(colslandTodoApi, 'list').mockResolvedValue(
      response({ items: [todo({ id: 'draggable' })], has_tasks: true }),
    )
    const update = spyOn(colslandTodoApi, 'update').mockResolvedValue(
      todo({ id: 'draggable', status: 'done' }),
    )
    await mount('scope=mine')

    const card = document.querySelector('[data-todo-id="draggable"]') as HTMLElement
    const dataTransfer = {
      types: ['text/plain'],
      dropEffect: 'none',
      setData: () => {},
      getData: () => 'draggable',
    }
    act(() => {
      card.dispatchEvent(
        Object.assign(new window.Event('dragstart', { bubbles: true }), { dataTransfer }),
      )
    })
    act(() => {
      document.querySelector('[data-todo-column="done"]')!.dispatchEvent(
        Object.assign(new window.Event('drop', { bubbles: true, cancelable: true }), { dataTransfer }),
      )
    })
    await settle()

    expect(update).toHaveBeenCalledWith('draggable', { status: 'done' })
    expect(list.mock.calls.length).toBeGreaterThan(1)
  })

  test('ignores drops for read-only cards and drops into the current column', async () => {
    spyOn(colslandTodoApi, 'list').mockResolvedValue(
      response({
        items: [
          todo({ id: 'readonly', can_edit: false }),
          todo({ id: 'already-done', status: 'done' }),
        ],
        has_tasks: true,
      }),
    )
    const update = spyOn(colslandTodoApi, 'update').mockResolvedValue(todo())
    await mount('scope=mine')

    const dataTransfer = {
      types: ['text/plain'],
      dropEffect: 'none',
      setData: () => {},
      getData: () => 'readonly',
    }
    act(() => {
      document.querySelector('[data-todo-column="done"]')!.dispatchEvent(
        Object.assign(new window.Event('drop', { bubbles: true, cancelable: true }), { dataTransfer }),
      )
    })
    await settle()

    act(() => {
      document.querySelector('[data-todo-column="done"]')!.dispatchEvent(
        Object.assign(new window.Event('drop', { bubbles: true, cancelable: true }), {
          dataTransfer: { ...dataTransfer, getData: () => 'already-done' },
        }),
      )
    })
    await settle()

    expect(update).not.toHaveBeenCalled()
  })
})

describe('TodoWorkspace creation and filtering', () => {
  test('opens the create dialog from the toolbar and from a column', async () => {
    spyOn(colslandTodoApi, 'list').mockResolvedValue(
      response({ items: [todo()], has_tasks: true }),
    )
    await mount('scope=mine')

    const newTask = document.querySelector('[data-testid="todo-new-task"]') as HTMLElement
    act(() => newTask.click())
    await settle()
    expect(document.querySelector('[data-sheet="open"]')).not.toBeNull()
    expect(document.body.textContent).toContain(label('createTitle'))
  })

  test('opens a column-specific create dialog', async () => {
    spyOn(colslandTodoApi, 'list').mockResolvedValue(
      response({ items: [todo()], has_tasks: true }),
    )
    await mount('scope=mine')

    const addButton = document.querySelector('[data-todo-column="blocked"] button[aria-label]') as HTMLElement
    expect(addButton).not.toBeNull()
    act(() => addButton.click())
    await settle()
    expect(document.querySelector('[data-sheet="open"]')).not.toBeNull()
    expect(document.body.textContent).toContain(label('createTitle'))
  })

  test('clears filters from the empty filtered state', async () => {
    spyOn(colslandTodoApi, 'list').mockResolvedValue(
      response({ items: [], has_tasks: true }),
    )
    await mount('scope=mine&status=todo')

    const clear = Array.from(document.querySelectorAll('button')).find(
      button => button.textContent?.trim() === 'Clear filters',
    ) as HTMLElement
    expect(clear).not.toBeNull()
    act(() => clear.click())
    await settle()

    const lastCall = router.replace.mock.calls.at(-1)?.[0] as string
    expect(lastCall).not.toContain('status=')
    expect(lastCall).not.toContain('q=')
  })

})
