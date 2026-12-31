import { afterEach, describe, expect, mock, test } from 'bun:test'
import React from 'react'
import { NextIntlClientProvider } from '@/lib/i18n'

import { act, create } from '@/test-utils/rtl-renderer'
import type { ReactTestRenderer } from '../../../../test-utils/rtl-renderer'
import platformMessages from '@/i18n/en/platform.json'
import type { Todo, TodoMember, TodoProject } from '@/lib/api/colsland-todos'
import {
  DEFAULT_TODO_FILTERS,
  defaultTodoPreferences,
  type TodoCardField,
  type TodoFilters,
  type TodoListGroup,
  type TodoPreferences,
  type TodoTableField,
} from '../_lib/todo-utils'
import { TodoList, TodoSwimlanes, TodoTable, TodoViewRenderer } from './todo-views'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

mock.module('@/components/ui/avatar', () => ({
  Avatar: ({ children }: { children?: React.ReactNode }) => React.createElement('span', null, children),
  AvatarImage: ({ src }: { src?: string }) => React.createElement('img', { src }),
  AvatarFallback: ({ children }: { children?: React.ReactNode }) => React.createElement('span', null, children),
}))

const todoMessages = platformMessages.platform.colslandTodo
const label = (key: string): string =>
  key.split('.').reduce<unknown>(
    (node, part) => (node && typeof node === 'object' ? (node as Record<string, unknown>)[part] : undefined),
    todoMessages,
  ) as string

let renderer: ReactTestRenderer | undefined

afterEach(() => {
  if (renderer) act(() => renderer!.unmount())
  renderer = undefined
})

function todo(overrides: Partial<Todo> = {}): Todo {
  return {
    id: 'todo-1',
    title: 'Ship release',
    description: 'Cut the release candidate',
    status: 'todo',
    priority: 'high',
    due_date: '2026-01-15T00:00:00Z',
    project_id: 'proj-1',
    project_name: 'Apollo',
    assignee_id: 'user-1',
    assignee_name: 'Ada Lovelace',
    created_by_id: 'user-1',
    created_by_name: 'Ada Lovelace',
    parent_id: null,
    updated_at: '2026-11-27T10:00:00Z',
    created_at: '2026-11-20T10:00:00Z',
    can_edit: true,
    can_delete: true,
    can_assign: false,
    subtask_total: 2,
    subtask_completed: 1,
    ...overrides,
  }
}

const members: TodoMember[] = [
  { id: 'user-1', name: 'Ada Lovelace' },
  { id: 'user-2', name: 'Grace Hopper' },
]
const projects: TodoProject[] = [{ id: 'proj-1', name: 'Apollo' }]

interface RenderProps {
  todos: Todo[]
  filters?: TodoFilters
  preferences?: Partial<TodoPreferences>
  onOpen?: (todo: Todo) => void
  onMove?: (todoId: string, status: Todo['status']) => void
  onSetSort?: (sort: Parameters<typeof defaultTodoPreferences>['sort']) => void
}

function renderView(
  view: 'list' | 'table' | 'swimlane' | 'board',
  { todos, filters = DEFAULT_TODO_FILTERS, preferences, onOpen, onMove, onSetSort }: RenderProps,
) {
  const props = {
    todos,
    filters,
    preferences: { ...defaultTodoPreferences(), view, ...preferences },
    members,
    projects,
    currentUserId: 'user-1',
    movingId: null,
    onOpen: onOpen ?? (() => {}),
    onMove: onMove ?? (() => {}),
    onDeleted: () => {},
    onCreateInColumn: null,
    onSetSort: onSetSort ?? (() => {}),
  }
  const element =
    view === 'list' ? (
      <TodoList {...props} />
    ) : view === 'table' ? (
      <TodoTable {...props} />
    ) : view === 'swimlane' ? (
      <TodoSwimlanes {...props} />
    ) : (
      <TodoViewRenderer {...props} />
    )
  act(() => {
    renderer = create(
      <NextIntlClientProvider locale="en" timeZone="UTC" messages={platformMessages}>
        {element}
      </NextIntlClientProvider>,
    )
  })
}

describe('todo list view', () => {
  test('groups by status and collapses and expands a group', () => {
    renderView('list', {
      todos: [todo({ id: 'a' }), todo({ id: 'b', status: 'done', title: 'Done task' })],
      preferences: { listGroup: 'status' as TodoListGroup },
    })

    const headers = Array.from(document.querySelectorAll('section > h2 > button'))
    expect(headers.length).toBeGreaterThan(0)

    const todoHeader = headers.find(header => header.textContent?.includes(label('status.todo'))) as HTMLElement
    expect(todoHeader.getAttribute('aria-expanded')).toBe('true')
    act(() => todoHeader.click())
    expect(todoHeader.getAttribute('aria-expanded')).toBe('false')
    expect(document.querySelector('[data-todo-id="a"]')).toBeNull()

    act(() => todoHeader.click())
    expect(todoHeader.getAttribute('aria-expanded')).toBe('true')
    expect(document.querySelector('[data-todo-id="a"]')).not.toBeNull()
  })

  test('renders empty groups with a placeholder', () => {
    renderView('list', {
      todos: [todo({ id: 'a', status: 'blocked' })],
      preferences: { listGroup: 'status' as TodoListGroup },
    })
    expect(document.body.textContent).toContain(label('emptyColumn'))
  })

  test('groups by assignee and project with fallback labels', () => {
    renderView('list', {
      todos: [
        todo({ id: 'a' }),
        todo({ id: 'b', assignee_id: null, assignee_name: null, project_id: null, project_name: null }),
        todo({ id: 'c', assignee_id: 'user-2', assignee_name: 'Grace Hopper' }),
      ],
      preferences: { listGroup: 'assignee' as TodoListGroup },
    })
    expect(document.body.textContent).toContain('Ada Lovelace')
    expect(document.body.textContent).toContain(label('unassigned'))
    expect(document.body.textContent).toContain('Grace Hopper')
  })

  test('groups by project and labels tasks without a project', () => {
    renderView('list', {
      todos: [todo({ id: 'a' }), todo({ id: 'b', project_id: null, project_name: null })],
      preferences: { listGroup: 'project' as TodoListGroup },
    })
    expect(document.body.textContent).toContain('Apollo')
    expect(document.body.textContent).toContain(label('noProjectLane'))
  })

  test('renders ungrouped rows without group headers', () => {
    renderView('list', {
      todos: [todo({ id: 'a' })],
      preferences: { listGroup: 'none' as TodoListGroup },
    })
    expect(document.querySelectorAll('section > h2 > button')).toHaveLength(0)
    expect(document.querySelector('[data-todo-id="a"]')).not.toBeNull()
  })

  test('nests subtasks under their parent when enabled', () => {
    renderView('list', {
      todos: [
        todo({ id: 'parent' }),
        todo({ id: 'child', parent_id: 'parent', title: 'Nested child' }),
        todo({ id: 'orphan', parent_id: 'missing', title: 'Orphan' }),
      ],
      preferences: { listGroup: 'none' as TodoListGroup, showSubtasks: true },
    })
    const child = document.querySelector('[data-todo-id="child"]') as HTMLElement
    expect(child).not.toBeNull()
    expect(child.closest('.pl-8')).not.toBeNull()
    expect(document.querySelector('[data-todo-id="orphan"]')?.closest('.pl-8')).toBeNull()
  })

  test('shows card fields and opens a task on click and keyboard', () => {
    const opened: string[] = []
    renderView('list', {
      todos: [todo({ id: 'a', assignee_avatar_url: '/avatars/ada.png' })],
      preferences: {
        listGroup: 'status' as TodoListGroup,
        cardFields: ['priority', 'description', 'subtasks', 'project', 'due_date', 'assignee'] as TodoCardField[],
      },
      onOpen: openedTodo => opened.push(openedTodo.id),
    })

    const row = document.querySelector('[data-todo-id="a"]') as HTMLElement
    expect(row.textContent).toContain('Ship release')
    expect(row.textContent).toContain('Cut the release candidate')
    expect(row.textContent).toContain('Apollo')
    expect(row.textContent).toContain('1/2')
    expect(row.querySelector('img')?.getAttribute('src')).toBe('/avatars/ada.png')

    act(() => row.click())
    act(() => row.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Enter', bubbles: true })))
    act(() => row.dispatchEvent(new window.KeyboardEvent('keydown', { key: ' ', bubbles: true })))
    act(() => row.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Tab', bubbles: true })))
    expect(opened).toEqual(['a', 'a', 'a'])
  })
})

describe('todo board drag interactions', () => {
  test('renders the board through the view renderer and drags cards between columns', () => {
    const moved: Array<[string, string]> = []
    renderView('board', {
      todos: [
        todo({ id: 'editable' }),
        todo({ id: 'readonly', can_edit: false, title: 'Read only' }),
      ],
      onMove: (todoId, status) => moved.push([todoId, status]),
    })

    const editable = document.querySelector('[data-todo-id="editable"]') as HTMLElement
    const readonly = document.querySelector('[data-todo-id="readonly"]') as HTMLElement
    const dataTransfer = {
      types: ['text/plain'],
      dropEffect: 'none',
      setData: () => {},
      getData: () => 'editable',
    }

    act(() => {
      editable.dispatchEvent(
        Object.assign(new window.Event('dragstart', { bubbles: true }), {
          dataTransfer: { ...dataTransfer, setData: () => {} },
        }),
      )
    })
    expect(editable.getAttribute('aria-grabbed')).toBe('true')

    const prevented: boolean[] = []
    act(() => {
      document.querySelector('[data-todo-column="done"]')!.dispatchEvent(
        Object.assign(new window.Event('dragover', { bubbles: true, cancelable: true }), {
          dataTransfer: { ...dataTransfer, setData: () => {} },
        }),
      )
    })
    act(() => {
      document.querySelector('[data-todo-column="done"]')!.dispatchEvent(
        Object.assign(new window.Event('drop', { bubbles: true, cancelable: true }), {
          dataTransfer: { ...dataTransfer, setData: () => {} },
        }),
      )
    })
    expect(moved).toEqual([['editable', 'done']])

    act(() => {
      editable.dispatchEvent(new window.Event('dragend', { bubbles: true }))
    })
    expect(editable.getAttribute('aria-grabbed')).toBe('false')

    act(() => {
      readonly.dispatchEvent(
        Object.assign(new window.Event('dragstart', { bubbles: true, cancelable: true }), {
          dataTransfer: { ...dataTransfer, setData: () => {} },
          preventDefault: () => prevented.push(true),
        }),
      )
    })
    expect(readonly.getAttribute('aria-grabbed')).toBeNull()
    expect(prevented).toEqual([true])
  })
})

describe('todo table view', () => {
  const tableFields: TodoTableField[] = [
    'status',
    'priority',
    'assignee',
    'project',
    'due_date',
    'updated_at',
    'subtasks',
  ]

  test('renders every configured field and sorts by a column', () => {
    const sorts: string[] = []
    renderView('table', {
      todos: [todo({ id: 'a' }), todo({ id: 'b', status: 'done', title: 'Done task' })],
      preferences: { tableFields },
      onSetSort: sort => sorts.push(sort),
    })

    const headers = Array.from(document.querySelectorAll('th button'))
    for (const header of headers) {
      act(() => (header as HTMLElement).click())
    }
    expect(sorts).toContain('title')
    expect(sorts).toContain('status')
    expect(sorts).toContain('updated_at')

    const row = document.querySelector('[data-todo-id="a"]') as HTMLElement
    expect(row.textContent).toContain('Ship release')
    expect(row.textContent).toContain('Apollo')
    expect(row.textContent).toContain('Ada Lovelace')
    expect(row.textContent).toContain('1/2')
  })

  test('opens a row on click and keyboard', () => {
    const opened: string[] = []
    renderView('table', {
      todos: [todo({ id: 'a' })],
      preferences: { tableFields: ['status'] },
      onOpen: openedTodo => opened.push(openedTodo.id),
    })

    const row = document.querySelector('[data-todo-id="a"]') as HTMLElement
    act(() => row.click())
    act(() => row.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Enter', bubbles: true })))
    act(() => row.dispatchEvent(new window.KeyboardEvent('keydown', { key: ' ', bubbles: true })))
    expect(opened).toEqual(['a', 'a', 'a'])
  })

  test('renders nested subtask rows with their fields', () => {
    const opened: string[] = []
    renderView('table', {
      todos: [todo({ id: 'parent' }), todo({ id: 'child', parent_id: 'parent', title: 'Child task' })],
      preferences: { tableFields, showSubtasks: true },
      onOpen: openedTodo => opened.push(openedTodo.id),
    })

    const child = document.querySelector('[data-todo-id="child"]') as HTMLElement
    expect(child).not.toBeNull()
    expect(child.textContent).toContain('Child task')
    expect(child.textContent).toContain(label('status.todo'))
    act(() => child.click())
    act(() => child.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Enter', bubbles: true })))
    expect(opened).toEqual(['child', 'child'])
  })

  test('falls back to unassigned and no-project text', () => {
    renderView('table', {
      todos: [todo({ id: 'a', assignee_id: null, assignee_name: null, project_id: null, project_name: null })],
      preferences: { tableFields: ['assignee', 'project'] },
    })
    expect(document.body.textContent).toContain(label('unassigned'))
    expect(document.body.textContent).toContain(label('noProject'))
  })
})

describe('todo swimlane view', () => {
  test('groups lanes by project for the personal scope', () => {
    renderView('swimlane', {
      todos: [
        todo({ id: 'a' }),
        todo({ id: 'b', project_id: null, project_name: null }),
      ],
      filters: { ...DEFAULT_TODO_FILTERS, scope: 'mine' },
    })

    const laneLabels = Array.from(document.querySelectorAll('[data-todo-lane]')).map(
      lane => lane.getAttribute('data-todo-lane'),
    )
    expect(laneLabels).toContain('project:proj-1')
    expect(laneLabels).toContain('project:none')
    expect(document.body.textContent).toContain(label('noProjectLane'))
  })

  test('groups lanes by assignee for team scopes', () => {
    renderView('swimlane', {
      todos: [todo({ id: 'a' }), todo({ id: 'b', assignee_id: null, assignee_name: null })],
      filters: { ...DEFAULT_TODO_FILTERS, scope: 'team', teamId: 'team-1' },
    })

    expect(document.body.textContent).toContain('Ada Lovelace')
    expect(document.body.textContent).toContain(label('unassigned'))
    expect(document.querySelectorAll('[data-todo-lane]').length).toBe(2)
  })

  test('shows a placeholder when there are no lanes', () => {
    renderView('swimlane', { todos: [] })
    expect(document.body.textContent).toContain(label('emptyColumn'))
    expect(document.querySelectorAll('[data-todo-lane]')).toHaveLength(0)
  })

  test('opens tasks and moves them between columns', () => {
    const opened: string[] = []
    const moved: Array<[string, string]> = []
    renderView('swimlane', {
      todos: [todo({ id: 'a' })],
      onOpen: openedTodo => opened.push(openedTodo.id),
      onMove: (todoId, status) => moved.push([todoId, status]),
    })

    const card = document.querySelector('[data-todo-id="a"]') as HTMLElement
    act(() => card.click())
    expect(opened).toEqual(['a'])

    const column = document.querySelector('[data-todo-column="done"]') as HTMLElement
    const dataTransfer = {
      types: ['text/plain'],
      dropEffect: 'none',
      getData: () => 'a',
    }
    act(() => {
      column.dispatchEvent(Object.assign(new window.Event('drop', { bubbles: true }), { dataTransfer }))
    })
    expect(moved).toEqual([['a', 'done']])
  })
})
