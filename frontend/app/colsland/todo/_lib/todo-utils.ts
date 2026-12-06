import { formatDate } from '@/lib/utils'
import {
  TODO_DUE_FILTERS,
  TODO_PRIORITIES,
  TODO_SORTS,
  TODO_STATUSES,
  type Todo,
  type TodoDirection,
  type TodoDueFilter,
  type TodoListParams,
  type TodoMember,
  type TodoPriority,
  type TodoProject,
  type TodoScope,
  type TodoSort,
  type TodoStatus,
} from '@/lib/api/colsland-todos'

export interface TodoFilters {
  scope: TodoScope
  teamId: string | null
  member: string | null
  q: string
  status: TodoStatus[]
  priority: TodoPriority[]
  projectId: string[]
  due: TodoDueFilter | null
  sort: TodoSort
  direction: TodoDirection
}

export const DEFAULT_TODO_FILTERS: TodoFilters = {
  scope: 'mine',
  teamId: null,
  member: null,
  q: '',
  status: [],
  priority: [],
  projectId: [],
  due: null,
  sort: 'updated_at',
  direction: 'desc',
}

export type TodoView = 'board' | 'list' | 'table' | 'swimlane'
export type TodoListGroup = 'none' | 'status' | 'assignee' | 'project'
export type TodoSwimlaneGroup = 'auto' | 'assignee' | 'project'
export type TodoCardField =
  | 'priority'
  | 'assignee'
  | 'due_date'
  | 'project'
  | 'subtasks'
  | 'description'
export type TodoTableField =
  | 'status'
  | 'priority'
  | 'assignee'
  | 'project'
  | 'due_date'
  | 'updated_at'
  | 'subtasks'

export interface TodoPreferences {
  view: TodoView
  listGroup: TodoListGroup
  swimlaneGroup: TodoSwimlaneGroup
  visibleStatuses: TodoStatus[]
  cardFields: TodoCardField[]
  tableFields: TodoTableField[]
  showSubtasks: boolean
}

export const DEFAULT_CARD_FIELDS: TodoCardField[] = [
  'priority',
  'assignee',
  'due_date',
  'project',
  'subtasks',
]

export const DEFAULT_TABLE_FIELDS: TodoTableField[] = [
  'status',
  'priority',
  'assignee',
  'project',
  'due_date',
  'updated_at',
  'subtasks',
]

export function defaultTodoView(): TodoView {
  if (typeof window === 'undefined') return 'board'
  if (typeof window.matchMedia !== 'function') return 'board'
  return window.matchMedia('(max-width: 767px)').matches ? 'list' : 'board'
}

export function defaultTodoPreferences(): TodoPreferences {
  return {
    view: defaultTodoView(),
    listGroup: 'status',
    swimlaneGroup: 'auto',
    visibleStatuses: [...TODO_STATUSES],
    cardFields: [...DEFAULT_CARD_FIELDS],
    tableFields: [...DEFAULT_TABLE_FIELDS],
    showSubtasks: false,
  }
}

const TODO_VIEWS: TodoView[] = ['board', 'list', 'table', 'swimlane']
const LIST_GROUPS: TodoListGroup[] = ['none', 'status', 'assignee', 'project']
const SWIMLANE_GROUPS: TodoSwimlaneGroup[] = ['auto', 'assignee', 'project']

function isOneOf<T extends string>(value: unknown, options: readonly T[]): value is T {
  return typeof value === 'string' && (options as readonly string[]).includes(value)
}

function unique<T extends string>(values: T[], allowed: readonly T[]): T[] {
  return Array.from(new Set(values)).filter(value => isOneOf(value, allowed))
}

/**
 * Preferences are personal. The same board/list/table layout follows the user
 * across personal, team and system scopes instead of being duplicated per
 * team.
 */
export function preferenceStorageKey(userId: string): string {
  return `colsland-todo-preferences:${userId}`
}

export interface PreferencesStorage {
  getItem: (key: string) => string | null
  setItem: (key: string, value: string) => void
}

function browserStorage(): PreferencesStorage | null {
  if (typeof window === 'undefined' || !window.localStorage) return null
  return window.localStorage
}

export function loadTodoPreferences(
  userId: string,
  storage: PreferencesStorage | null = browserStorage(),
): TodoPreferences {
  const fallback = defaultTodoPreferences()
  if (!storage) return fallback
  try {
    const raw = storage.getItem(preferenceStorageKey(userId))
    if (!raw) return fallback
    const parsed = JSON.parse(raw) as (Partial<TodoPreferences> & { listLayoutVersion?: number }) | null
    if (!parsed || typeof parsed !== 'object') return fallback
    return {
      view: isOneOf(parsed.view, TODO_VIEWS) ? parsed.view : fallback.view,
      listGroup: isOneOf(parsed.listGroup, LIST_GROUPS) &&
        (parsed.listGroup !== 'none' || parsed.listLayoutVersion === 1)
        ? parsed.listGroup
        : fallback.listGroup,
      swimlaneGroup: isOneOf(parsed.swimlaneGroup, SWIMLANE_GROUPS)
        ? parsed.swimlaneGroup
        : fallback.swimlaneGroup,
      visibleStatuses: Array.isArray(parsed.visibleStatuses)
        ? unique(parsed.visibleStatuses, TODO_STATUSES)
        : fallback.visibleStatuses,
      cardFields: Array.isArray(parsed.cardFields)
        ? unique(parsed.cardFields, DEFAULT_CARD_FIELDS)
        : fallback.cardFields,
      tableFields: Array.isArray(parsed.tableFields)
        ? unique(parsed.tableFields, DEFAULT_TABLE_FIELDS)
        : fallback.tableFields,
      showSubtasks:
        typeof parsed.showSubtasks === 'boolean'
          ? parsed.showSubtasks
          : fallback.showSubtasks,
    }
  } catch {
    return fallback
  }
}

export function saveTodoPreferences(
  userId: string,
  preferences: TodoPreferences,
  storage: PreferencesStorage | null = browserStorage(),
): void {
  if (!storage) return
  try {
    storage.setItem(
      preferenceStorageKey(userId),
      JSON.stringify({ ...preferences, listLayoutVersion: 1 }),
    )
  } catch {
    // Storage can be unavailable in private mode; preferences stay in memory.
  }
}

function parseList<T extends string>(
  params: URLSearchParams,
  key: string,
  allowed: readonly T[],
): T[] {
  return unique(
    params.getAll(key).filter((value): value is T => isOneOf(value, allowed)),
    allowed,
  )
}

export function parseTodoFilters(params: URLSearchParams): TodoFilters {
  const rawScope = params.get('scope')
  const rawTeamId = params.get('team_id')
  // Team scope is only meaningful with an explicit managed team; otherwise
  // fall back to the personal view the caller always owns.
  const scope: TodoScope =
    rawScope === 'team' && rawTeamId
      ? 'team'
      : rawScope === 'system'
        ? 'system'
        : 'mine'
  const due = params.get('due')
  const sort = params.get('sort')
  const direction = params.get('direction')

  return {
    scope,
    teamId: scope === 'team' ? rawTeamId : null,
    member: scope === 'mine' ? null : params.get('member'),
    q: params.get('q') ?? '',
    status: parseList(params, 'status', TODO_STATUSES),
    priority: parseList(params, 'priority', TODO_PRIORITIES),
    projectId: Array.from(
      new Set(params.getAll('project_id').filter(Boolean)),
    ),
    due: isOneOf(due, TODO_DUE_FILTERS) ? due : null,
    sort: isOneOf(sort, TODO_SORTS) ? sort : DEFAULT_TODO_FILTERS.sort,
    direction: direction === 'asc' || direction === 'desc'
      ? direction
      : DEFAULT_TODO_FILTERS.direction,
  }
}

export function localDateString(date: Date = new Date()): string {
  const year = date.getFullYear()
  const month = `${date.getMonth() + 1}`.padStart(2, '0')
  const day = `${date.getDate()}`.padStart(2, '0')
  return `${year}-${month}-${day}`
}

export function todoFiltersToParams(
  filters: TodoFilters,
  today: string = localDateString(),
): URLSearchParams {
  const params = new URLSearchParams()
  params.set('scope', filters.scope)
  if (filters.scope === 'team' && filters.teamId) {
    params.set('team_id', filters.teamId)
  }
  if (filters.scope !== 'mine' && filters.member) {
    params.set('member', filters.member)
  }
  if (filters.q.trim()) params.set('q', filters.q.trim())
  for (const status of filters.status) params.append('status', status)
  for (const priority of filters.priority) params.append('priority', priority)
  for (const projectId of filters.projectId) {
    params.append('project_id', projectId)
  }
  if (filters.due) {
    params.set('due', filters.due)
    params.set('today', today)
  }
  if (filters.sort !== DEFAULT_TODO_FILTERS.sort) params.set('sort', filters.sort)
  if (filters.direction !== DEFAULT_TODO_FILTERS.direction) {
    params.set('direction', filters.direction)
  }
  return params
}

export function toTodoListParams(
  filters: TodoFilters,
  today: string = localDateString(),
): TodoListParams {
  return {
    scope: filters.scope,
    team_id: filters.scope === 'team' ? filters.teamId : null,
    member: filters.scope === 'mine' ? null : filters.member,
    q: filters.q.trim() || undefined,
    status: filters.status,
    priority: filters.priority,
    project_id: filters.projectId,
    due: filters.due,
    today: filters.due ? today : undefined,
    sort: filters.sort,
    direction: filters.direction,
  }
}

export function countActiveFilters(filters: TodoFilters): number {
  return (
    (filters.q.trim() ? 1 : 0) +
    (filters.status.length ? 1 : 0) +
    (filters.priority.length ? 1 : 0) +
    (filters.projectId.length ? 1 : 0) +
    (filters.due ? 1 : 0)
  )
}

export function subtasksOf(todos: Todo[], parentId: string): Todo[] {
  return todos.filter(todo => todo.parent_id === parentId)
}

export function countByStatus(todos: Todo[]): Record<TodoStatus, number> {
  const counts = Object.fromEntries(
    TODO_STATUSES.map(status => [status, 0]),
  ) as Record<TodoStatus, number>
  for (const todo of todos) {
    counts[todo.status] = (counts[todo.status] ?? 0) + 1
  }
  return counts
}

export interface TodoGroup {
  key: string
  kind: 'status' | 'assignee' | 'project' | 'none'
  value: string | null
  todos: Todo[]
}

export interface TodoDisplaySet {
  /** Rows/cards shown at the root level. */
  roots: Todo[]
  /** Subtasks grouped beneath their displayed parent. */
  childrenByParent: Map<string, Todo[]>
  /** Every task the current view may display, preserving server order. */
  visible: Todo[]
}

/**
 * Split the filtered list into display rows.
 *
 * With subtask display off, every subtask is hidden and only top-level tasks
 * remain. With it on, a subtask whose parent was filtered out becomes a
 * standalone root, while a subtask with a visible parent nests beneath it.
 * Every view consumes `visible` so boards, lists, tables and swimlanes agree on
 * the displayed set for a given expansion setting.
 */
export function buildTodoDisplaySet(
  todos: Todo[],
  showSubtasks: boolean,
): TodoDisplaySet {
  // A subtask is a task with a parent, not a hidden child. When nesting is
  // off it is listed on its own; nesting only changes how the list shows it.
  if (!showSubtasks) {
    return { roots: [...todos], childrenByParent: new Map(), visible: [...todos] }
  }
  const ids = new Set(todos.map(todo => todo.id))
  const roots: Todo[] = []
  const childrenByParent = new Map<string, Todo[]>()
  for (const todo of todos) {
    if (todo.parent_id && ids.has(todo.parent_id)) {
      const siblings = childrenByParent.get(todo.parent_id) ?? []
      siblings.push(todo)
      childrenByParent.set(todo.parent_id, siblings)
    } else {
      roots.push(todo)
    }
  }
  return { roots, childrenByParent, visible: todos }
}

function byStatus(todos: Todo[]): TodoGroup[] {
  return TODO_STATUSES.map(status => ({
    key: `status:${status}`,
    kind: 'status' as const,
    value: status,
    todos: todos.filter(todo => todo.status === status),
  }))
}

function byMember(todos: Todo[], members: TodoMember[]): TodoGroup[] {
  const names = new Map(members.map(member => [member.id, member.name]))
  const groups = new Map<string, TodoGroup>()
  for (const todo of todos) {
    const key = todo.assignee_id || 'unassigned'
    let group = groups.get(key)
    if (!group) {
      group = {
        key: `assignee:${key}`,
        kind: 'assignee',
        value: names.get(key) ?? todo.assignee_name ?? null,
        todos: [],
      }
      groups.set(key, group)
    }
    group.todos.push(todo)
  }
  return Array.from(groups.values())
}

function byProject(todos: Todo[], projects: TodoProject[]): TodoGroup[] {
  const names = new Map(projects.map(project => [project.id, project.name]))
  const groups = new Map<string, TodoGroup>()
  for (const todo of todos) {
    const key = todo.project_id ?? 'none'
    let group = groups.get(key)
    if (!group) {
      group = {
        key: `project:${key}`,
        kind: 'project',
        value: todo.project_id
          ? names.get(todo.project_id) ?? todo.project_name ?? null
          : null,
        todos: [],
      }
      groups.set(key, group)
    }
    group.todos.push(todo)
  }
  const ordered = Array.from(groups.values())
  return ordered.sort((a, b) => {
    if (a.value === null) return 1
    if (b.value === null) return -1
    return a.value.localeCompare(b.value)
  })
}

export function groupTodos(
  todos: Todo[],
  group: TodoListGroup,
  members: TodoMember[],
  projects: TodoProject[],
): TodoGroup[] {
  if (group === 'status') return byStatus(todos)
  if (group === 'assignee') return byMember(todos, members)
  if (group === 'project') return byProject(todos, projects)
  return [
    {
      key: 'none',
      kind: 'none',
      value: null,
      todos,
    },
  ]
}

export function laneGroupForKey(
  prefs: TodoPreferences,
  scope: TodoScope,
): 'assignee' | 'project' {
  if (prefs.swimlaneGroup !== 'auto') return prefs.swimlaneGroup
  return scope === 'mine' ? 'project' : 'assignee'
}

export function buildLanes(
  todos: Todo[],
  laneBy: 'assignee' | 'project',
  members: TodoMember[],
  projects: TodoProject[],
): TodoGroup[] {
  return laneBy === 'assignee'
    ? byMember(todos, members)
    : byProject(todos, projects)
}

export type DueState = 'overdue' | 'today' | 'week' | 'later' | 'none' | 'closed'

export function dueDateOnly(value: string | null): Date | null {
  if (!value) return null
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(value)
  if (!match) return null
  return new Date(
    Number(match[1]),
    Number(match[2]) - 1,
    Number(match[3]),
    12,
    0,
    0,
    0,
  )
}

export function dueState(todo: Todo, now: Date = new Date()): DueState {
  const due = dueDateOnly(todo.due_date)
  if (!due) return 'none'
  if (todo.status === 'done' || todo.status === 'cancelled') return 'closed'
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate(), 12)
  if (due.getTime() < today.getTime()) return 'overdue'
  if (due.getTime() === today.getTime()) return 'today'
  const week = new Date(today)
  week.setDate(week.getDate() + 7)
  if (due.getTime() <= week.getTime()) return 'week'
  return 'later'
}

export function formatDueDate(
  value: string | null,
  locale: string,
  now: Date = new Date(),
): string | null {
  const due = dueDateOnly(value)
  if (!due) return null
  return formatDate(due, locale, '-', { withYear: due.getFullYear() !== now.getFullYear() })
}

export function isTodoOwner(todo: Todo, userId: string | null): boolean {
  // The creator owns the task; assignment does not transfer ownership.
  return Boolean(userId && todo.created_by_id === userId)
}

export function canEditTodoProject(
  todo: Todo,
  userId: string | null,
): boolean {
  return todo.can_edit && !todo.parent_id && isTodoOwner(todo, userId)
}

export function toggleValue<T>(values: T[], value: T): T[] {
  return values.includes(value)
    ? values.filter(item => item !== value)
    : [...values, value]
}
