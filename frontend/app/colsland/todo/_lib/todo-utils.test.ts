import { describe, expect, it } from 'bun:test'

import type { Todo } from '@/lib/api/colsland-todos'
import {
  buildTodoDisplaySet,
  canEditTodoProject,
  countActiveFilters,
  countByStatus,
  DEFAULT_TODO_FILTERS,
  dueState,
  formatDueDate,
  groupTodos,
  isTodoOwner,
  laneGroupForKey,
  loadTodoPreferences,
  localDateString,
  parseTodoFilters,
  preferenceStorageKey,
  saveTodoPreferences,
  toTodoListParams,
  todoFiltersToParams,
  type PreferencesStorage,
  type TodoFilters,
  defaultTodoPreferences,
} from './todo-utils'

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

function memoryStorage(): PreferencesStorage & { values: Map<string, string> } {
  const values = new Map<string, string>()
  return {
    values,
    getItem: key => values.get(key) ?? null,
    setItem: (key, value) => {
      values.set(key, value)
    },
  }
}

describe('todo URL state', () => {
  it('validates scopes, enums and repeated values with safe defaults', () => {
    const filters = parseTodoFilters(
      new URLSearchParams(
        'scope=team&team_id=team-1&member=user-2&q=plan&status=todo&status=bogus&status=todo&priority=urgent&priority=unknown&project_id=p1&project_id=p1&project_id=p2&due=week&sort=title&direction=asc',
      ),
    )
    expect(filters.scope).toBe('team')
    expect(filters.teamId).toBe('team-1')
    expect(filters.member).toBe('user-2')
    expect(filters.q).toBe('plan')
    expect(filters.status).toEqual(['todo'])
    expect(filters.priority).toEqual(['urgent'])
    expect(filters.projectId).toEqual(['p1', 'p2'])
    expect(filters.due).toBe('week')
    expect(filters.sort).toBe('title')
    expect(filters.direction).toBe('asc')

    const fallback = parseTodoFilters(
      new URLSearchParams('scope=team&due=someday&sort=nope&direction=sideways'),
    )
    expect(fallback.scope).toBe('mine')
    expect(fallback.teamId).toBeNull()
    expect(fallback.member).toBeNull()

    const system = parseTodoFilters(
      new URLSearchParams('scope=system&team_id=team-1&member=user-2'),
    )
    expect(system.scope).toBe('system')
    expect(system.teamId).toBeNull()
    expect(system.member).toBe('user-2')
    expect(fallback.due).toBeNull()
    expect(fallback.sort).toBe(DEFAULT_TODO_FILTERS.sort)
    expect(fallback.direction).toBe('desc')
  })

  it('serializes only non-default sort, repeated filters and local today', () => {
    const filters: TodoFilters = {
      scope: 'team',
      teamId: 'team-1',
      member: 'user-2',
      q: 'plan',
      status: ['todo', 'done'],
      priority: ['high'],
      projectId: ['p1', 'p2'],
      due: 'overdue',
      sort: 'due_date',
      direction: 'asc',
    }
    const params = todoFiltersToParams(filters, '2026-11-27')
    expect(params.get('scope')).toBe('team')
    expect(params.get('team_id')).toBe('team-1')
    expect(params.get('member')).toBe('user-2')
    expect(params.get('q')).toBe('plan')
    expect(params.getAll('status')).toEqual(['todo', 'done'])
    expect(params.getAll('priority')).toEqual(['high'])
    expect(params.getAll('project_id')).toEqual(['p1', 'p2'])
    expect(params.get('due')).toBe('overdue')
    expect(params.get('today')).toBe('2026-11-27')
    expect(params.get('sort')).toBe('due_date')
    expect(params.get('direction')).toBe('asc')

    const defaults = todoFiltersToParams(DEFAULT_TODO_FILTERS, '2026-11-27')
    expect(defaults.toString()).toBe('scope=mine')

    expect(localDateString(new Date(2026, 10, 7, 23, 30))).toBe('2026-11-07')
  })

  it('builds list params and counts active filter groups', () => {
    const filters: TodoFilters = {
      ...DEFAULT_TODO_FILTERS,
      q: ' plan ',
      status: ['todo'],
      priority: ['high'],
      projectId: ['p1'],
      due: 'today',
    }
    expect(toTodoListParams(filters, '2026-11-27')).toEqual({
      scope: 'mine',
      team_id: null,
      member: null,
      q: 'plan',
      status: ['todo'],
      priority: ['high'],
      project_id: ['p1'],
      due: 'today',
      today: '2026-11-27',
      sort: 'updated_at',
      direction: 'desc',
    })
    expect(countActiveFilters(filters)).toBe(5)
    expect(countActiveFilters(DEFAULT_TODO_FILTERS)).toBe(0)
  })
})

describe('todo display set', () => {
  const parent = todo({ id: 'parent', status: 'todo' })
  const child = todo({ id: 'child', parent_id: 'parent', status: 'done' })
  const orphan = todo({ id: 'orphan', parent_id: 'missing', status: 'blocked' })
  const standalone = todo({ id: 'standalone', status: 'in_progress' })

  it('shows subtasks as independent tasks when nesting is off', () => {
    const display = buildTodoDisplaySet([parent, child, orphan, standalone], false)
    expect(display.roots.map(item => item.id)).toEqual([
      'parent',
      'child',
      'orphan',
      'standalone',
    ])
    expect(display.visible.map(item => item.id)).toEqual([
      'parent',
      'child',
      'orphan',
      'standalone',
    ])
    expect(display.childrenByParent.size).toBe(0)
  })

  it('keeps a matching orphan child as a standalone root when expansion is on', () => {
    const display = buildTodoDisplaySet([parent, child, orphan, standalone], true)
    expect(display.roots.map(item => item.id)).toEqual([
      'parent',
      'orphan',
      'standalone',
    ])
    expect(display.visible.map(item => item.id)).toEqual([
      'parent',
      'child',
      'orphan',
      'standalone',
    ])
    expect(display.childrenByParent.get('parent')?.map(item => item.id)).toEqual([
      'child',
    ])
  })

  it('counts subtasks whether nested or not', () => {
    const collapsed = buildTodoDisplaySet([parent, child, orphan], false)
    expect(countByStatus(collapsed.visible).todo).toBe(1)
    expect(countByStatus(collapsed.visible).done).toBe(1)
    expect(countByStatus(collapsed.visible).blocked).toBe(1)

    const expanded = buildTodoDisplaySet([parent, child, orphan], true)
    const counts = countByStatus(expanded.visible)
    expect(counts.todo).toBe(1)
    expect(counts.done).toBe(1)
    expect(counts.blocked).toBe(1)
  })

  it('groups roots by project and places the unassigned project last', () => {
    const groups = groupTodos(
      [
        parent,
        child,
        todo({ id: 'project-a', project_id: 'a', project_name: 'Alpha' }),
        todo({ id: 'project-b', project_id: 'b', project_name: 'Beta' }),
      ],
      'project',
      [],
      [
        { id: 'a', name: 'Alpha' },
        { id: 'b', name: 'Beta' },
      ],
    )
    expect(groups.map(group => group.value)).toEqual([
      'Alpha',
      'Beta',
      null,
    ])
    expect(groups[0]?.todos.map(item => item.id)).toEqual(['project-a'])
  })
})

describe('due state', () => {
  const now = new Date(2026, 10, 27, 15, 0, 0)

  it('classifies local dates and excludes completed work from overdue', () => {
    expect(dueState(todo({ due_date: '2026-11-26' }), now)).toBe('overdue')
    expect(dueState(todo({ due_date: '2026-11-27' }), now)).toBe('today')
    expect(dueState(todo({ due_date: '2026-12-04' }), now)).toBe('week')
    expect(dueState(todo({ due_date: '2026-12-05' }), now)).toBe('later')
    expect(dueState(todo({ due_date: '2026-11-26', status: 'done' }), now)).toBe(
      'closed',
    )
    expect(
      dueState(todo({ due_date: '2026-11-26', status: 'cancelled' }), now),
    ).toBe('closed')
    expect(dueState(todo(), now)).toBe('none')
  })

  it('formats due dates without adding the current year', () => {
    expect(formatDueDate('2026-11-27', 'en', now)).toBe('Nov 27')
    expect(formatDueDate('2027-01-03', 'en', now)).toBe('Jan 3, 2027')
    expect(formatDueDate(null, 'en', now)).toBeNull()
  })
})

describe('preferences', () => {
  it('stores preferences per user across every scope and restores validated values', () => {
    const storage = memoryStorage()
    expect(preferenceStorageKey('user-1')).toBe(
      'colsland-todo-preferences:user-1',
    )
    saveTodoPreferences(
      'user-1',
      {
        ...defaultTodoPreferences(),
        view: 'table',
        visibleStatuses: ['todo', 'done'],
        tableFields: ['status', 'priority'],
        showSubtasks: true,
      },
      storage,
    )
    const restored = loadTodoPreferences('user-1', storage)
    expect(restored.view).toBe('table')
    expect(restored.visibleStatuses).toEqual(['todo', 'done'])
    expect(restored.tableFields).toEqual(['status', 'priority'])
    expect(restored.showSubtasks).toBe(true)

    expect(loadTodoPreferences('user-2', storage)).toEqual(
      defaultTodoPreferences(),
    )
  })

  it('upgrades the old ungrouped default without losing an explicit new choice', () => {
    const storage = memoryStorage()
    storage.setItem(preferenceStorageKey('user-1'), JSON.stringify({ view: 'list', listGroup: 'none' }))
    const migrated = loadTodoPreferences('user-1', storage)
    expect(migrated.view).toBe('list')
    expect(migrated.listGroup).toBe('status')
    saveTodoPreferences('user-1', { ...migrated, listGroup: 'none' }, storage)
    expect(loadTodoPreferences('user-1', storage).listGroup).toBe('none')
  })

  it('falls back when stored data is corrupt or contains unknown options', () => {
    const storage = memoryStorage()
    storage.setItem(preferenceStorageKey('user-1'), '{not json')
    expect(loadTodoPreferences('user-1', storage)).toEqual(
      defaultTodoPreferences(),
    )

    storage.setItem(
      preferenceStorageKey('user-1'),
      JSON.stringify({
        view: 'timeline',
        visibleStatuses: ['todo', 'nope'],
        cardFields: ['priority', 'nope'],
      }),
    )
    const restored = loadTodoPreferences('user-1', storage)
    expect(restored.view).toBe(defaultTodoPreferences().view)
    expect(restored.visibleStatuses).toEqual(['todo'])
    expect(restored.cardFields).toEqual(['priority'])
  })
})

describe('permissions and lanes', () => {
  it('only allows project edits on your own top-level task', () => {
    expect(canEditTodoProject(todo(), 'user-1')).toBe(true)
    expect(canEditTodoProject(todo({ parent_id: 'parent' }), 'user-1')).toBe(false)
    expect(canEditTodoProject(todo(), 'user-2')).toBe(false)
    expect(canEditTodoProject(todo({ can_edit: false }), 'user-1')).toBe(false)
    expect(canEditTodoProject(todo(), null)).toBe(false)
    // Being assigned the task does not transfer ownership from its creator.
    expect(
      canEditTodoProject(
        todo({ assignee_id: 'user-2', assignee_name: 'Grace' }),
        'user-2',
      ),
    ).toBe(false)
    expect(
      canEditTodoProject(
        todo({ assignee_id: 'user-2', assignee_name: 'Grace' }),
        'user-1',
      ),
    ).toBe(true)
  })

  it('treats the creator as owner regardless of assignment', () => {
    expect(isTodoOwner(todo(), 'user-1')).toBe(true)
    expect(isTodoOwner(todo({ assignee_id: null, assignee_name: null }), 'user-1')).toBe(true)
    expect(
      isTodoOwner(
        todo({ assignee_id: 'user-1', assignee_name: 'Ada', created_by_id: 'user-2' }),
        'user-1',
      ),
    ).toBe(false)
    expect(
      isTodoOwner(todo({ created_by_id: null, assignee_id: 'user-1' }), 'user-1'),
    ).toBe(false)
    expect(isTodoOwner(todo(), null)).toBe(false)
  })

  it('groups unassigned tasks under a null-labeled assignee group', () => {
    const groups = groupTodos(
      [
        todo({ assignee_id: null, assignee_name: null }),
        todo({ id: 'todo-2', assignee_id: 'user-2', assignee_name: 'Grace' }),
      ],
      'assignee',
      [{ id: 'user-2', name: 'Grace' }],
      [],
    )

    const unassigned = groups.find(group => group.key === 'assignee:unassigned')
    expect(unassigned?.kind).toBe('assignee')
    expect(unassigned?.value).toBeNull()
    expect(unassigned?.todos).toHaveLength(1)
    expect(groups.find(group => group.key === 'assignee:user-2')?.value).toBe('Grace')
  })

  it('defaults swimlanes to people for team scope and projects otherwise', () => {
    const preferences = defaultTodoPreferences()
    expect(laneGroupForKey(preferences, 'team')).toBe('assignee')
    expect(laneGroupForKey(preferences, 'system')).toBe('assignee')
    expect(laneGroupForKey(preferences, 'mine')).toBe('project')
    expect(
      laneGroupForKey({ ...preferences, swimlaneGroup: 'assignee' }, 'mine'),
    ).toBe('assignee')
  })
})
