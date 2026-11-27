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
  it('maps the member scope to the member id and repeats list filters', () => {
    const query = buildTodoQuery({
      scope: 'member',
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

    expect(params.get('scope')).toBe('user-2')
    expect(params.has('member')).toBe(false)
    expect(params.get('q')).toBe('launch')
    expect(params.getAll('status')).toEqual(['todo', 'done'])
    expect(params.getAll('priority')).toEqual(['high', 'urgent'])
    expect(params.getAll('project_id')).toEqual(['project-1', 'project-2'])
    expect(params.get('due')).toBe('overdue')
    expect(params.get('today')).toBe('2026-11-27')
    expect(params.get('sort')).toBe('due_date')
    expect(params.get('direction')).toBe('asc')
  })

  it('keeps mine and all scopes literal and drops blank values', () => {
    const mine = queryValues(buildTodoQuery({ scope: 'mine', q: '   ' }))
    expect(mine.get('scope')).toBe('mine')
    expect(mine.has('q')).toBe(false)
    expect(mine.has('today')).toBe(false)

    const all = queryValues(buildTodoQuery({ scope: 'all', status: [] }))
    expect(all.get('scope')).toBe('all')
    expect(all.has('status')).toBe(false)
  })
})

describe('colslandTodoApi', () => {
  it('lists tasks with the encoded team id and no query when empty', async () => {
    const get = spyOn(api, 'get').mockResolvedValue({
      items: [],
      members: [],
      projects: [],
      can_view_team: false,
      has_tasks: false,
    } satisfies TodoListResponse)

    await colslandTodoApi.list('team 1')
    expect(get).toHaveBeenCalledWith('/colsland/todos/team%201')

    await colslandTodoApi.list('team-1', { scope: 'all', status: ['todo'] })
    expect(get).toHaveBeenLastCalledWith(
      '/colsland/todos/team-1?scope=all&status=todo',
    )

    await colslandTodoApi.list('team-1', { scope: 'mine' }, { silent: true })
    expect(get).toHaveBeenLastCalledWith('/colsland/todos/team-1?scope=mine', {
      silent: true,
    })
  })

  it('reads status history with encoded ids and optional silence', async () => {
    const get = spyOn(api, 'get').mockResolvedValue([])

    await colslandTodoApi.getStatusHistory('team 1', 'todo/1', { silent: true })
    expect(get).toHaveBeenCalledWith(
      '/colsland/todos/team%201/todo%2F1/status-history',
      { silent: true },
    )

    await colslandTodoApi.getStatusHistory('team-1', 'todo-1')
    expect(get).toHaveBeenLastCalledWith(
      '/colsland/todos/team-1/todo-1/status-history',
    )
  })

  it('creates, reads, updates and deletes a single task', async () => {
    const todo = { id: 'todo-1' } as Todo
    const get = spyOn(api, 'get').mockResolvedValue(todo)
    const post = spyOn(api, 'post').mockResolvedValue(todo)
    const patch = spyOn(api, 'patch').mockResolvedValue(todo)
    const remove = spyOn(api, 'delete').mockResolvedValue({ id: 'todo-1' })

    await colslandTodoApi.get('team-1', 'todo-1')
    await colslandTodoApi.create('team-1', {
      title: 'Draft',
      status: 'todo',
      parent_id: null,
    })
    await colslandTodoApi.update('team-1', 'todo-1', { status: 'done' })
    await colslandTodoApi.remove('team-1', 'todo-1')

    expect(get).toHaveBeenCalledWith('/colsland/todos/team-1/todo-1')
    expect(post).toHaveBeenCalledWith('/colsland/todos/team-1', {
      title: 'Draft',
      status: 'todo',
      parent_id: null,
    })
    expect(patch).toHaveBeenCalledWith('/colsland/todos/team-1/todo-1', {
      status: 'done',
    })
    expect(remove).toHaveBeenCalledWith('/colsland/todos/team-1/todo-1')
  })
})
