import { afterEach, describe, expect, it, mock, spyOn } from 'bun:test'

import { api } from './client'
import {
  buildTodoQuery,
  colslandTodoApi,
  type Todo,
  type TodoListResponse,
} from './colsland-todos'

afterEach(() => {
  mock.restore()
})

function queryValues(query: string) {
  return new URLSearchParams(query)
}

describe('buildTodoQuery', () => {
  it('defaults to personal tasks without a team or assignee filter', () => {
    const params = queryValues(buildTodoQuery())
    expect(params.get('scope')).toBe('mine')
    expect(params.has('team_id')).toBe(false)
    expect(params.has('member')).toBe(false)
  })

  it('scopes team queries to one managed team with optional member and filters', () => {
    const query = buildTodoQuery({
      scope: 'team',
      team_id: 'team-1',
      member: 'user-2',
      q: '  launch  ',
      status: ['todo', 'done'],
      priority: ['high', 'urgent'],
      project_id: ['project-1', 'project-2'],
      due: 'overdue',
      today: '2026-11-27',
      sort: 'due_date',
      direction: 'asc',
    })
    const params = queryValues(query)

    expect(params.get('scope')).toBe('team')
    expect(params.get('team_id')).toBe('team-1')
    expect(params.get('member')).toBe('user-2')
    expect(params.get('q')).toBe('launch')
    expect(params.getAll('status')).toEqual(['todo', 'done'])
    expect(params.getAll('priority')).toEqual(['high', 'urgent'])
    expect(params.getAll('project_id')).toEqual(['project-1', 'project-2'])
    expect(params.get('due')).toBe('overdue')
    expect(params.get('today')).toBe('2026-11-27')
    expect(params.get('sort')).toBe('due_date')
    expect(params.get('direction')).toBe('asc')
  })

  it('keeps system scope team-free and drops team/member values elsewhere', () => {
    const system = queryValues(
      buildTodoQuery({ scope: 'system', team_id: 'team-1', member: 'user-2' }),
    )
    expect(system.get('scope')).toBe('system')
    expect(system.has('team_id')).toBe(false)
    expect(system.get('member')).toBe('user-2')

    const mine = queryValues(
      buildTodoQuery({ scope: 'mine', team_id: 'team-1', member: 'user-2', q: '   ' }),
    )
    expect(mine.get('scope')).toBe('mine')
    expect(mine.has('team_id')).toBe(false)
    expect(mine.has('member')).toBe(false)
    expect(mine.has('q')).toBe(false)
    expect(mine.has('today')).toBe(false)

    const team = queryValues(buildTodoQuery({ scope: 'team', status: [] }))
    expect(team.get('scope')).toBe('team')
    expect(team.has('team_id')).toBe(false)
    expect(team.has('status')).toBe(false)
  })
})

describe('colslandTodoApi', () => {
  it('lists tasks without a team path and appends the query', async () => {
    const get = spyOn(api, 'get').mockResolvedValue({
      items: [],
      members: [],
      projects: [],
      can_view_team: false,
      can_view_system: false,
      managed_teams: [],
      has_tasks: false,
    } satisfies TodoListResponse)

    await colslandTodoApi.list()
    expect(get).toHaveBeenCalledWith('/colsland/todos?scope=mine')

    await colslandTodoApi.list({ scope: 'team', team_id: 'team-1', status: ['todo'] })
    expect(get).toHaveBeenLastCalledWith(
      '/colsland/todos?scope=team&team_id=team-1&status=todo',
    )

    await colslandTodoApi.list({ scope: 'mine' }, { silent: true })
    expect(get).toHaveBeenLastCalledWith('/colsland/todos?scope=mine', {
      silent: true,
    })
  })

  it('reads status history with an encoded id and optional silence', async () => {
    const get = spyOn(api, 'get').mockResolvedValue([])

    await colslandTodoApi.getStatusHistory('todo/1', { silent: true })
    expect(get).toHaveBeenCalledWith(
      '/colsland/todos/todo%2F1/status-history',
      { silent: true },
    )

    await colslandTodoApi.getStatusHistory('todo-1')
    expect(get).toHaveBeenLastCalledWith('/colsland/todos/todo-1/status-history')
  })

  it('reads eligible assignees with an encoded id and optional silence', async () => {
    const get = spyOn(api, 'get').mockResolvedValue([
      { id: 'user-2', name: 'Grace' },
    ])

    await colslandTodoApi.getAssignees('todo/1', { silent: true })
    expect(get).toHaveBeenCalledWith('/colsland/todos/todo%2F1/assignees', {
      silent: true,
    })

    await colslandTodoApi.getAssignees('todo-1')
    expect(get).toHaveBeenLastCalledWith('/colsland/todos/todo-1/assignees')
  })

  it('reads create-time assignees for a project and for personal tasks', async () => {
    const get = spyOn(api, 'get').mockResolvedValue([
      { id: 'user-2', name: 'Grace' },
    ])

    await colslandTodoApi.getAssigneesForProject('project/1', { silent: true })
    expect(get).toHaveBeenCalledWith(
      '/colsland/todos/assignees?project_id=project%2F1',
      { silent: true },
    )

    await colslandTodoApi.getAssigneesForProject(null)
    expect(get).toHaveBeenLastCalledWith('/colsland/todos/assignees')
  })

  it('searches and attaches existing tasks as subtasks', async () => {
    const get = spyOn(api, 'get').mockResolvedValue([])
    const post = spyOn(api, 'post').mockResolvedValue({ id: 'child-1' })

    await colslandTodoApi.searchSubtaskCandidates('parent-1', ' design ', {
      silent: true,
    })
    await colslandTodoApi.searchSubtaskCandidates('parent-1', '', {
      silent: true,
    })
    await colslandTodoApi.attachSubtask('parent-1', 'child-1')

    expect(get).toHaveBeenNthCalledWith(
      1,
      '/colsland/todos/parent-1/subtask-candidates?q=design',
      { silent: true },
    )
    expect(get).toHaveBeenNthCalledWith(
      2,
      '/colsland/todos/parent-1/subtask-candidates',
      { silent: true },
    )
    expect(post).toHaveBeenCalledWith('/colsland/todos/parent-1/subtasks', {
      todo_id: 'child-1',
    })
  })

  it('creates, reads, updates and deletes a single personal task', async () => {
    const todo = { id: 'todo-1' } as Todo
    const get = spyOn(api, 'get').mockResolvedValue(todo)
    const post = spyOn(api, 'post').mockResolvedValue(todo)
    const patch = spyOn(api, 'patch').mockResolvedValue(todo)
    const remove = spyOn(api, 'delete').mockResolvedValue({ id: 'todo-1' })

    await colslandTodoApi.get('todo-1')
    await colslandTodoApi.create({
      title: 'Draft',
      status: 'todo',
      parent_id: null,
    })
    await colslandTodoApi.update('todo-1', { status: 'done' })
    await colslandTodoApi.update('todo-1', { assignee_id: null })
    await colslandTodoApi.update('todo-1', { assignee_id: 'user-2' })
    await colslandTodoApi.remove('todo-1')

    expect(get).toHaveBeenCalledWith('/colsland/todos/todo-1')
    expect(post).toHaveBeenCalledWith('/colsland/todos', {
      title: 'Draft',
      status: 'todo',
      parent_id: null,
    })
    expect(patch).toHaveBeenCalledWith('/colsland/todos/todo-1', {
      status: 'done',
    })
    expect(patch).toHaveBeenCalledWith('/colsland/todos/todo-1', {
      assignee_id: null,
    })
    expect(patch).toHaveBeenCalledWith('/colsland/todos/todo-1', {
      assignee_id: 'user-2',
    })
    expect(remove).toHaveBeenCalledWith('/colsland/todos/todo-1')
  })
})
