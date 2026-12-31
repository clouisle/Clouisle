import { afterEach, beforeEach, describe, expect, mock, spyOn, test } from 'bun:test'
import React from 'react'
import { NextIntlClientProvider } from '@/lib/i18n'

import { act, create } from '@/test-utils/rtl-renderer'
import type { ReactTestRenderer } from '../../../../test-utils/rtl-renderer'
import { colslandTodoApi, type TodoStatusHistoryEntry } from '@/lib/api'
import type { Todo } from '../../../../lib/api'
import platformMessages from '@/i18n/en/platform.json'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

mock.module('@/components/ui/avatar', () => ({
  Avatar: ({ children }: { children?: React.ReactNode }) => React.createElement('span', null, children),
  AvatarImage: ({ src }: { src?: string }) => React.createElement('img', { src }),
  AvatarFallback: () => null,
}))

const statusChangeHandlers: Array<(value: string) => void> = []

function passthrough(name: string) {
  return function Passthrough({
    children,
    ...props
  }: Record<string, unknown>) {
    delete props.render
    delete props.nativeButton
    return React.createElement('div', { ...props, 'data-mock': name }, children as React.ReactNode)
  }
}

function Button({
  children,
  ...props
}: Record<string, unknown>) {
  delete props.render
  delete props.nativeButton
  return React.createElement('button', props, children as React.ReactNode)
}

function Select({
  value,
  onValueChange,
  disabled,
  children,
}: {
  value?: string
  onValueChange?: (value: string) => void
  disabled?: boolean
  children?: React.ReactNode
}) {
  const index = statusChangeHandlers.length
  statusChangeHandlers.length += 1
  statusChangeHandlers[index] = onValueChange ?? (() => {})
  return React.createElement(
    'select',
    { value, disabled, onChange: () => {} },
    children,
  )
}

const SelectPart = passthrough('select-part')
const SelectItem = ({
  value,
  children,
}: {
  value?: string
  children?: React.ReactNode
}) => React.createElement('option', { value }, children)

mock.module('@/components/ui/sheet', () => ({
  Sheet: passthrough('sheet'),
  SheetContent: passthrough('sheet-content'),
  SheetDescription: passthrough('sheet-description'),
  SheetHeader: passthrough('sheet-header'),
  SheetTitle: passthrough('sheet-title'),
}))
mock.module('@/components/ui/button', () => ({ Button, buttonVariants: () => '' }))
mock.module('@/components/ui/badge', () => ({ Badge: passthrough('badge') }))
mock.module('@/components/ui/input', () => ({ Input: passthrough('input') }))
mock.module('@/components/ui/textarea', () => ({ Textarea: passthrough('textarea') }))
mock.module('@/components/ui/label', () => ({ Label: passthrough('label') }))
mock.module('@/components/ui/select', () => ({
  Select,
  SelectTrigger: SelectPart,
  SelectValue: SelectPart,
  SelectContent: SelectPart,
  SelectItem,
}))
const Empty = () => null
mock.module('@/components/ui/alert-dialog', () => ({
  AlertDialog: Empty,
  AlertDialogAction: Empty,
  AlertDialogCancel: Empty,
  AlertDialogContent: Empty,
  AlertDialogDescription: Empty,
  AlertDialogFooter: Empty,
  AlertDialogHeader: Empty,
  AlertDialogTitle: Empty,
}))

// Static import is impossible here: the UI primitives must be mocked before the
// component module (and its imports) are evaluated.
const { TodoDetailSheet } = await import('./todo-detail-sheet')

let renderer: ReactTestRenderer | undefined
let setShell:
  | ((update: (state: { open: boolean; todo: Todo | null }) => { open: boolean; todo: Todo | null }) => void)
  | undefined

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

function historyEntry(
  overrides: Partial<TodoStatusHistoryEntry> = {},
): TodoStatusHistoryEntry {
  return {
    id: 'history-1',
    previous_status: null,
    status: 'todo',
    actor_name: 'Ada',
    created_at: '2026-11-20T10:00:00Z',
    ...overrides,
  }
}

function Harness({ initialTodo }: { initialTodo: Todo }) {
  const [shell, setState] = React.useState<{
    open: boolean
    todo: Todo | null
  }>({ open: true, todo: initialTodo })
  React.useEffect(() => { setShell = setState }, [])
  return (
    <NextIntlClientProvider locale="en" timeZone="UTC" messages={platformMessages}>
      <TodoDetailSheet
        open={shell.open}
        todo={shell.todo}
        todos={shell.todo ? [shell.todo] : []}
        projects={[]}
        currentUserId="user-1"
        onOpenChange={open => setState(previous => ({ ...previous, open }))}
        onOpenTodo={() => {}}
        onUpdated={() => {}}
        onDeleted={() => {}}
        onRefresh={async () => {}}
      />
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

function historyItems() {
  return Array.from(document.querySelectorAll('[data-testid="todo-status-history-item"]'))
}

function findButton(label: string) {
  return Array.from(document.querySelectorAll('button')).find(
    button => button.textContent?.trim() === label,
  )
}

beforeEach(() => {
  statusChangeHandlers.length = 0
})

afterEach(() => {
  if (renderer) act(() => renderer!.unmount())
  renderer = undefined
  setShell = undefined
  mock.restore()
})

async function mount(initialTodo = todo()) {
  await act(async () => {
    renderer = create(<Harness initialTodo={initialTodo} />)
  })
  await settle()
}

describe('TodoDetailSheet status history', () => {
  test('collapses and reopens the properties rail', async () => {
    spyOn(colslandTodoApi, 'getStatusHistory').mockResolvedValue([])
    await mount()
    const toggle = document.querySelector<HTMLButtonElement>(
      '[data-testid="todo-properties-toggle"]',
    )!

    expect(toggle.getAttribute('aria-expanded')).toBe('true')
    expect(document.querySelector('#todo-detail-status')).not.toBeNull()

    await act(async () => {
      toggle.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    expect(toggle.getAttribute('aria-expanded')).toBe('false')
    expect(document.querySelector('#todo-detail-status')).toBeNull()
    expect(document.querySelector('[data-testid="todo-status-history"]')).not.toBeNull()
    expect(document.body.textContent).toContain('Subtasks')

    await act(async () => {
      toggle.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    expect(toggle.getAttribute('aria-expanded')).toBe('true')
    expect(document.querySelector('#todo-detail-status')).not.toBeNull()
  })

  test('collapses and reopens the status history section', async () => {
    spyOn(colslandTodoApi, 'getStatusHistory').mockResolvedValue([
      historyEntry({ id: 'h1', status: 'todo', created_at: '2026-11-20T10:00:00Z' }),
    ])
    await mount()
    const toggle = document.querySelector<HTMLButtonElement>(
      '[data-testid="todo-history-toggle"]',
    )!

    expect(toggle.getAttribute('aria-expanded')).toBe('true')
    expect(historyItems().length).toBe(1)

    await act(async () => {
      toggle.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    expect(toggle.getAttribute('aria-expanded')).toBe('false')
    expect(historyItems().length).toBe(0)
    expect(document.querySelector('#todo-detail-status')).not.toBeNull()

    await act(async () => {
      toggle.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    expect(toggle.getAttribute('aria-expanded')).toBe('true')
    expect(historyItems().length).toBe(1)
  })

  test('resets status history expansion when switching todos or reopening the sheet', async () => {
    spyOn(colslandTodoApi, 'getStatusHistory').mockResolvedValue([
      historyEntry({ id: 'h1', status: 'todo', created_at: '2026-11-20T10:00:00Z' }),
    ])
    await mount(todo({ id: 'todo-1' }))
    const toggle = () =>
      document.querySelector<HTMLButtonElement>('[data-testid="todo-history-toggle"]')!

    await act(async () => {
      toggle().dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    expect(toggle().getAttribute('aria-expanded')).toBe('false')

    await act(async () => {
      setShell?.(() => ({ open: true, todo: todo({ id: 'todo-2', title: 'Second task' }) }))
    })
    await settle()
    expect(toggle().getAttribute('aria-expanded')).toBe('true')

    await act(async () => {
      toggle().dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    expect(toggle().getAttribute('aria-expanded')).toBe('false')

    await act(async () => {
      setShell?.(state => ({ ...state, open: false }))
    })
    await settle()
    await act(async () => {
      setShell?.(state => ({ ...state, open: true }))
    })
    await settle()
    expect(toggle().getAttribute('aria-expanded')).toBe('true')
  })

  test('searches existing tasks when opening the subtask picker', async () => {
    spyOn(colslandTodoApi, 'getStatusHistory').mockResolvedValue([])
    const search = spyOn(
      colslandTodoApi,
      'searchSubtaskCandidates',
    ).mockResolvedValue([{ id: 'child-1', title: 'Design notes', status: 'todo' }])
    await mount()

    await act(async () => {
      document
        .querySelector<HTMLButtonElement>('button[aria-label="Add subtask"]')
        ?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    await act(async () => {
      const { promise, resolve } = Promise.withResolvers<void>()
      setTimeout(() => resolve(), 300)
      await promise
    })
    expect(search).toHaveBeenCalledWith('todo-1', '', { silent: true })
  })

  test('renders entered statuses from oldest to newest with their times', async () => {
    const getHistory = spyOn(colslandTodoApi, 'getStatusHistory').mockResolvedValue([
      historyEntry({
        id: 'newest',
        previous_status: 'todo',
        status: 'done',
        actor_name: 'Grace Hopper',
        created_at: '2026-11-27T12:00:00Z',
      }),
      historyEntry({ id: 'oldest', status: 'todo', actor_name: 'Legacy Actor' }),
    ])

    await mount()
    expect(document.querySelector('#todo-detail-status')?.textContent).toContain('To do')
    expect(document.querySelector('option[value="todo"]')?.textContent).toBe('To do')
    expect(document.querySelector('#todo-detail-priority')?.textContent).toContain('Normal')
    expect(document.querySelector('option[value="normal"]')?.textContent).toBe('Normal')

    expect(getHistory).toHaveBeenCalledWith('todo-1', { silent: true })
    const items = historyItems()
    expect(items).toHaveLength(2)
    expect(items[0]?.querySelector('span:not([aria-hidden])')?.textContent).toBe('To do')
    expect(items[1]?.querySelector('span:not([aria-hidden])')?.textContent).toBe('Done')

    const times = document.querySelectorAll(
      '[data-testid="todo-status-history-item"] time',
    )
    expect(times[0]?.getAttribute('datetime')).toBe('2026-11-20T10:00:00Z')
    expect(times[1]?.getAttribute('datetime')).toBe('2026-11-27T12:00:00Z')
    expect(document.querySelector('aside')?.textContent).toContain('Created by')
    expect(document.querySelector('aside')?.textContent).toContain('Ada')
    expect(document.querySelector('aside')?.textContent).not.toContain(
      'Created byLegacy Actor',
    )
  })

  test('shows a loading state until the read settles', async () => {
    const pending = Promise.withResolvers<TodoStatusHistoryEntry[]>()
    spyOn(colslandTodoApi, 'getStatusHistory').mockReturnValue(pending.promise)

    await mount()
    expect(document.body.textContent).toContain('Loading status history')

    await act(async () => {
      pending.resolve([historyEntry()])
    })
    await settle()

    expect(document.body.textContent).not.toContain('Loading status history')
    expect(historyItems()).toHaveLength(1)
  })

  test('recovers from a history error and shows an older task’s creation node', async () => {
    spyOn(colslandTodoApi, 'getStatusHistory')
      .mockRejectedValueOnce(new Error('boom'))
      .mockResolvedValueOnce([])

    await mount()
    expect(document.body.textContent).toContain('Status history could not be loaded.')

    const retry = findButton('Retry')
    expect(retry).toBeDefined()
    await act(async () => {
      retry?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    await settle()

    expect(document.body.textContent).not.toContain(
      'Status history could not be loaded.',
    )
    expect(historyItems()).toHaveLength(1)
    expect(historyItems()[0]?.textContent).toContain('To do')
    expect(historyItems()[0]?.querySelector('time')?.dateTime).toBe('2026-11-20T10:00:00Z')
  })

  test('shows the earliest known prior status before a legacy transition', async () => {
    spyOn(colslandTodoApi, 'getStatusHistory').mockResolvedValue([
      historyEntry({ previous_status: 'todo', status: 'in_progress', created_at: '2026-11-27T12:00:00Z' }),
    ])
    await mount(todo({ status: 'in_progress' }))
    expect(historyItems().map(item => item.querySelector('span:not([aria-hidden])')?.textContent)).toEqual(['To do', 'In progress'])
    const properties = document.querySelector('aside')!
    expect(properties.textContent).toContain('Created at')
    const createdAtTime = properties.querySelector('time')!
    expect(createdAtTime.dateTime).toBe('2026-11-20T10:00:00Z')
    expect(createdAtTime.tabIndex).toBe(0)
    expect(createdAtTime.hasAttribute('title')).toBe(false)
    expect(createdAtTime.textContent).not.toContain(':')
    expect(properties.textContent).toContain('Ada')
  })

  test('ignores a stale response after switching tasks', async () => {
    const first = Promise.withResolvers<TodoStatusHistoryEntry[]>()
    const second = Promise.withResolvers<TodoStatusHistoryEntry[]>()
    const getHistory = spyOn(colslandTodoApi, 'getStatusHistory')
      .mockReturnValueOnce(first.promise)
      .mockReturnValueOnce(second.promise)

    await mount(todo({ id: 'todo-1', title: 'First task' }))

    await act(async () => {
      setShell?.(() => ({ open: true, todo: todo({ id: 'todo-2', title: 'Second task' }) }))
    })
    await settle()
    expect(getHistory).toHaveBeenLastCalledWith('todo-2', { silent: true })

    await act(async () => {
      second.resolve([historyEntry({ status: 'blocked' })])
    })
    await settle()
    expect(historyItems()[0]?.textContent).toContain('Blocked')

    await act(async () => {
      first.resolve([historyEntry({ status: 'cancelled' })])
    })
    await settle()
    expect(historyItems()[0]?.textContent).toContain('Blocked')
    expect(historyItems()).toHaveLength(1)
  })

  test('reloads history after a status edit and when reopening', async () => {
    const getHistory = spyOn(colslandTodoApi, 'getStatusHistory')
      .mockResolvedValueOnce([historyEntry()])
      .mockResolvedValueOnce([
        historyEntry({
          id: 'changed',
          previous_status: 'todo',
          status: 'done',
          created_at: '2026-11-27T12:00:00Z',
        }),
        historyEntry(),
      ])
      .mockResolvedValueOnce([
        historyEntry({
          id: 'changed',
          previous_status: 'todo',
          status: 'done',
          created_at: '2026-11-27T12:00:00Z',
        }),
        historyEntry(),
      ])
    const update = spyOn(colslandTodoApi, 'update').mockResolvedValue(
      todo({ status: 'done' }),
    )

    await mount()
    expect(historyItems()).toHaveLength(1)

    await act(async () => {
      statusChangeHandlers[0]?.('done')
    })
    await settle()
    const save = findButton('Save')
    await act(async () => {
      save?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    await settle()

    expect(update).toHaveBeenCalledWith('todo-1', { status: 'done' })
    expect(getHistory).toHaveBeenCalledTimes(2)
    expect(historyItems().at(-1)?.textContent).toContain('Done')

    await act(async () => {
      setShell?.(previous => ({ ...previous, open: false }))
    })
    await act(async () => {
      setShell?.(previous => ({ ...previous, open: true }))
    })
    await settle()

    expect(getHistory).toHaveBeenCalledTimes(3)
    expect(historyItems().at(-1)?.textContent).toContain('Done')
  })

  test('loads eligible assignees and saves assignment or clearing', async () => {
    spyOn(colslandTodoApi, 'getStatusHistory').mockResolvedValue([])
    const getAssignees = spyOn(colslandTodoApi, 'getAssignees').mockResolvedValue([
      { id: 'user-2', name: 'Grace' },
    ])
    const update = spyOn(colslandTodoApi, 'update').mockResolvedValue(
      todo({ can_assign: true }),
    )

    await mount(todo({ can_assign: true }))
    expect(getAssignees).toHaveBeenCalledWith('todo-1', { silent: true })
    expect(document.querySelector('#todo-detail-assignee')).not.toBeNull()
    expect(document.querySelector('#todo-detail-assignee')?.textContent).toContain(
      'Ada',
    )
    expect(document.querySelector('option[value="user-2"]')?.textContent).toBe(
      'Grace',
    )
    expect(document.querySelector('option[value="__unassigned__"]')).not.toBeNull()

    await act(async () => {
      statusChangeHandlers[1]?.('user-2')
    })
    await settle()
    expect(document.querySelector('#todo-detail-assignee')?.textContent).toContain(
      'Grace',
    )
    await act(async () => {
      findButton('Save')?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    await settle()
    expect(update).toHaveBeenCalledWith('todo-1', { assignee_id: 'user-2' })

    await act(async () => {
      statusChangeHandlers[1]?.('__unassigned__')
    })
    await settle()
    await act(async () => {
      findButton('Save')?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    await settle()
    expect(update).toHaveBeenLastCalledWith('todo-1', { assignee_id: null })
  })

  test('keeps an existing assignee selectable when no longer eligible', async () => {
    spyOn(colslandTodoApi, 'getStatusHistory').mockResolvedValue([])
    spyOn(colslandTodoApi, 'getAssignees').mockResolvedValue([
      { id: 'user-2', name: 'Grace' },
    ])

    await mount(
      todo({
        can_assign: true,
        assignee_id: 'user-9',
        assignee_name: 'Former Member',
      }),
    )

    expect(document.body.textContent).toContain('Former Member')
    expect(document.querySelector('option[value="user-9"]')?.textContent).toBe(
      'Former Member',
    )
  })

  test('renders an unassigned read-only assignee without fetching candidates', async () => {
    spyOn(colslandTodoApi, 'getStatusHistory').mockResolvedValue([])
    const getAssignees = spyOn(colslandTodoApi, 'getAssignees')

    await mount(todo({ assignee_id: null, assignee_name: null }))

    expect(getAssignees).not.toHaveBeenCalled()
    expect(document.querySelector('#todo-detail-assignee')).toBeNull()
    expect(document.querySelector('aside')?.textContent).toContain('Unassigned')
  })
})
