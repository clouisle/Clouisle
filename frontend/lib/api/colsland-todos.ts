import { api } from './client'

export const TODO_STATUSES = [
  'backlog',
  'todo',
  'in_progress',
  'blocked',
  'done',
  'cancelled',
] as const

export type TodoStatus = (typeof TODO_STATUSES)[number]

export const TODO_PRIORITIES = ['none', 'urgent', 'high', 'normal', 'low'] as const

export type TodoPriority = (typeof TODO_PRIORITIES)[number]

export const TODO_DUE_FILTERS = ['overdue', 'today', 'week', 'none'] as const

export type TodoDueFilter = (typeof TODO_DUE_FILTERS)[number]

export const TODO_SORTS = [
  'updated_at',
  'created_at',
  'title',
  'due_date',
  'priority',
  'status',
] as const

export type TodoSort = (typeof TODO_SORTS)[number]

export type TodoDirection = 'asc' | 'desc'

/**
 * Todo visibility scopes.
 *
 * `mine` is personal and needs neither a team nor project access. `team`
 * requires a managed `team_id`, and `system` is only available to system
 * administrators. A single member can be layered on top of `team`/`system`
 * through the `member` filter.
 */
export type TodoScope = 'mine' | 'team' | 'system'

export interface Todo {
  id: string
  title: string
  description: string | null
  status: TodoStatus
  priority: TodoPriority
  due_date: string | null
  project_id: string | null
  project_name: string | null
  project_icon?: string | null
  assignee_id: string | null
  assignee_name: string | null
  assignee_avatar_url?: string | null
  created_by_id: string | null
  created_by_name: string | null
  created_by_avatar_url?: string | null
  parent_id: string | null
  updated_at: string
  created_at: string
  can_edit: boolean
  can_delete: boolean
  /**
   * Whether the caller may set or clear the assignee. Only the creator, a
   * team admin of the parent's project, or a system admin qualifies, and only
   * on top-level tasks; the eligible candidate list comes from
   * `getAssignees`.
   */
  can_assign: boolean
  subtask_total: number
  subtask_completed: number
}

export interface TodoStatusHistoryEntry {
  id: string
  previous_status: TodoStatus | null
  status: TodoStatus
  actor_name: string
  created_at: string
}
export interface TodoMember {
  id: string
  name: string
  avatar_url?: string | null
}

export interface TodoSubtaskCandidate {
  id: string
  title: string
  status: TodoStatus
}

export interface TodoProject {
  id: string
  name: string
  icon?: string | null
  team_id?: string | null
  team_name?: string | null
}

export interface TodoManagedTeam {
  id: string
  name: string
}

export interface TodoListResponse {
  items: Todo[]
  members: TodoMember[]
  projects: TodoProject[]
  can_view_team: boolean
  can_view_system: boolean
  managed_teams: TodoManagedTeam[]
  has_tasks: boolean
}

export interface TodoListParams {
  scope?: TodoScope
  team_id?: string | null
  member?: string | null
  q?: string
  status?: readonly TodoStatus[]
  priority?: readonly TodoPriority[]
  project_id?: readonly string[]
  due?: TodoDueFilter | null
  today?: string
  sort?: TodoSort
  direction?: TodoDirection
}

export interface TodoCreateInput {
  title: string
  description?: string | null
  status?: TodoStatus
  priority?: TodoPriority
  due_date?: string | null
  project_id?: string | null
  parent_id?: string | null
  /**
   * Optional assignment made while creating a top-level task. Eligible
   * candidates come from `getAssigneesForProject`; `null` leaves the task
   * unassigned. A subtask inherits its parent's assignee and rejects any
   * explicit value.
   */
  assignee_id?: string | null
}

export interface TodoUpdateInput {
  title?: string
  description?: string | null
  status?: TodoStatus
  priority?: TodoPriority
  due_date?: string | null
  project_id?: string | null
  /**
   * Only accepted for callers the detail's `can_assign` allows; subtasks
   * reject it. `null` clears the assignment.
   */
  assignee_id?: string | null
}

export function buildTodoQuery(params: TodoListParams = {}): string {
  const search = new URLSearchParams()
  const append = (key: string, value: string | null | undefined) => {
    if (value !== null && value !== undefined && value !== '') {
      search.append(key, value)
    }
  }

  const scope = params.scope ?? 'mine'
  append('scope', scope)
  if (scope === 'team') append('team_id', params.team_id)
  if (scope !== 'mine') append('member', params.member)
  append('q', params.q?.trim())
  for (const status of params.status ?? []) append('status', status)
  for (const priority of params.priority ?? []) append('priority', priority)
  for (const projectId of params.project_id ?? []) append('project_id', projectId)
  append('due', params.due)
  append('today', params.today)
  append('sort', params.sort)
  append('direction', params.direction)

  return search.toString()
}

const base = '/colsland/todos'

export const colslandTodoApi = {
  list(params: TodoListParams = {}, options: { silent?: boolean } = {}) {
    const query = buildTodoQuery(params)
    const url = `${base}${query ? `?${query}` : ''}`
    return options.silent
      ? api.get<TodoListResponse>(url, { silent: true })
      : api.get<TodoListResponse>(url)
  },

  create(input: TodoCreateInput) {
    return api.post<Todo>(base, input)
  },

  get(todoId: string) {
    return api.get<Todo>(`${base}/${encodeURIComponent(todoId)}`)
  },

  /**
   * Assignment candidates for a task that does not exist yet. With no
   * project the only candidate is the caller, matching a personal task's
   * creator-only assignment; with a project id it is the eligible same-team
   * members.
   */
  getAssigneesForProject(
    projectId: string | null,
    options: { silent?: boolean } = {},
  ) {
    const query = projectId
      ? `?project_id=${encodeURIComponent(projectId)}`
      : ''
    const url = `${base}/assignees${query}`
    return options.silent
      ? api.get<TodoMember[]>(url, { silent: true })
      : api.get<TodoMember[]>(url)
  },

  getAssignees(todoId: string, options: { silent?: boolean } = {}) {
    const url = `${base}/${encodeURIComponent(todoId)}/assignees`
    return options.silent
      ? api.get<TodoMember[]>(url, { silent: true })
      : api.get<TodoMember[]>(url)
  },

  getStatusHistory(todoId: string, options: { silent?: boolean } = {}) {
    const url = `${base}/${encodeURIComponent(todoId)}/status-history`
    return options.silent
      ? api.get<TodoStatusHistoryEntry[]>(url, { silent: true })
      : api.get<TodoStatusHistoryEntry[]>(url)
  },

  searchSubtaskCandidates(
    todoId: string,
    q: string,
    options: { silent?: boolean } = {},
  ) {
    const query = q.trim() ? `?q=${encodeURIComponent(q.trim())}` : ''
    const url = `${base}/${encodeURIComponent(todoId)}/subtask-candidates${query}`
    return options.silent
      ? api.get<TodoSubtaskCandidate[]>(url, { silent: true })
      : api.get<TodoSubtaskCandidate[]>(url)
  },

  attachSubtask(parentId: string, todoId: string) {
    return api.post<Todo>(
      `${base}/${encodeURIComponent(parentId)}/subtasks`,
      { todo_id: todoId },
    )
  },

  update(todoId: string, input: TodoUpdateInput) {
    return api.patch<Todo>(`${base}/${encodeURIComponent(todoId)}`, input)
  },

  remove(todoId: string) {
    return api.delete<{ id: string }>(`${base}/${encodeURIComponent(todoId)}`)
  },
}
