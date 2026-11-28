import { afterEach, describe, expect, mock, test } from 'bun:test'
import React from 'react'
import { NextIntlClientProvider } from 'next-intl'

import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'
import platformMessages from '@/i18n/en/platform.json'
import type { Todo } from '@/lib/api/colsland-todos'
import {
  DEFAULT_TODO_FILTERS,
  defaultTodoPreferences,
  type TodoCardField,
  type TodoFilters,
} from '../_lib/todo-utils'
import { TodoBoard } from './todo-views'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

mock.module('@/components/ui/avatar', () => ({
  Avatar: ({ children }: { children?: React.ReactNode }) => React.createElement('span', null, children),
  AvatarImage: ({ src }: { src?: string }) => React.createElement('img', { src }),
  AvatarFallback: ({ children }: { children?: React.ReactNode }) => React.createElement('span', null, children),
}))

let renderer: ReactTestRenderer | undefined

afterEach(() => {
  if (renderer) act(() => renderer!.unmount())
  renderer = undefined
})

function todo(overrides: Partial<Todo> = {}): Todo {
  return {
    id: 'todo-1',
    title: 'Ship release',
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

function renderBoard({
  todos,
  filters = DEFAULT_TODO_FILTERS,
  showSubtasks = false,
  cardFields = defaultTodoPreferences().cardFields,
}: {
  todos: Todo[]
  filters?: TodoFilters
  showSubtasks?: boolean
  cardFields?: TodoCardField[]
}) {
  const board = (
    <NextIntlClientProvider locale="en" timeZone="UTC" messages={platformMessages}>
      <TodoBoard
        todos={todos}
        filters={filters}
        preferences={{
          ...defaultTodoPreferences(),
          view: 'board',
          showSubtasks,
          cardFields,
        }}
        members={[]}
        projects={[]}
        currentUserId="user-1"
        movingId={null}
        onOpen={() => {}}
        onMove={() => {}}
        onCreateInColumn={null}
        onSetSort={() => {}}
      />
    </NextIntlClientProvider>
  )
  act(() => { renderer = create(board) })
}

describe('todo board permissions and subtask visibility', () => {
  test('only editable cards are draggable', () => {
    renderBoard({
      todos: [
        todo({ id: 'editable', title: 'Editable' }),
        todo({ id: 'readonly', title: 'Read only', can_edit: false }),
      ],
    })

    const editable = document.querySelector('[data-todo-id="editable"]')
    const readonly = document.querySelector('[data-todo-id="readonly"]')
    expect(editable?.getAttribute('draggable')).toBe('true')
    expect(readonly?.getAttribute('draggable')).toBe('false')
  })

  test('keeps assignee visible for team scopes even when the field is disabled', () => {
    renderBoard({
      filters: { ...DEFAULT_TODO_FILTERS, scope: 'team', teamId: 'team-1' },
      cardFields: ['priority'],
      todos: [todo({ id: 'assigned', assignee_name: 'Grace Hopper' })],
    })

    expect(document.body.textContent).toContain('Grace Hopper')
  })

  test('renders unassigned cards without an assignee name', () => {
    renderBoard({
      filters: { ...DEFAULT_TODO_FILTERS, scope: 'team', teamId: 'team-1' },
      cardFields: ['assignee'],
      todos: [
        todo({ id: 'unassigned', assignee_id: null, assignee_name: null }),
      ],
    })

    expect(document.body.textContent).toContain('Unassigned')
  })

  test('shows assignee avatars when configured', () => {
    renderBoard({
      filters: { ...DEFAULT_TODO_FILTERS, scope: 'all' },
      todos: [todo({ id: 'avatar', assignee_avatar_url: '/avatars/ada.png' })],
    })

    const image = document.querySelector('[data-todo-id="avatar"] img')
    expect(image?.getAttribute('src')).toBe('/avatars/ada.png')
  })

  test('shows expanded subtasks but hides them when expansion is off', () => {
    const parent = todo({ id: 'parent', title: 'Parent task' })
    const child = todo({ id: 'child', title: 'Nested child', parent_id: 'parent' })
    const orphan = todo({ id: 'orphan', title: 'Orphan child', parent_id: 'missing' })

    renderBoard({ todos: [parent, child, orphan], showSubtasks: true })
    expect(document.querySelector('[data-todo-id="child"]')).not.toBeNull()
    expect(document.querySelector('[data-todo-id="orphan"]')).not.toBeNull()

    act(() => renderer!.unmount())
    renderer = undefined

    renderBoard({ todos: [parent, child, orphan], showSubtasks: false })
    expect(document.querySelector('[data-todo-id="parent"]')).not.toBeNull()
    expect(document.querySelector('[data-todo-id="child"]')).toBeNull()
    expect(document.querySelector('[data-todo-id="orphan"]')).toBeNull()
  })
})
