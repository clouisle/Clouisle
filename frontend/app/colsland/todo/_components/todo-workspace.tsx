'use client'

import * as React from 'react'
import Link from '@/lib/link'
import { usePathname, useRouter, useSearchParams } from '@/lib/navigation'
import { useTranslations } from '@/lib/i18n'
import { ArrowLeft, ListTodo, Plus, RefreshCw } from 'lucide-react'
import { useOptionalColslandTransition } from '@/components/layout/colsland-transition'

import {
  TODO_STATUSES,
  ApiError,
  authApi,
  colslandTodoApi,
  type Todo,
  type TodoListResponse,
  type TodoSort,
  type TodoStatus,
} from '@/lib/api'
import { Button } from '@/components/ui/button'
import { ScrollFade } from '@/components/ui/scroll-fade'
import { Skeleton } from '@/components/ui/skeleton'
import { TodoCreateDialog } from './todo-create-dialog'
import { TodoDetailSheet } from './todo-detail-sheet'
import { TodoToolbar } from './todo-toolbar'
import { TodoViewRenderer } from './todo-views'
import {
  buildTodoDisplaySet,
  countActiveFilters,
  countByStatus,
  defaultTodoPreferences,
  loadTodoPreferences,
  parseTodoFilters,
  saveTodoPreferences,
  toTodoListParams,
  todoFiltersToParams,
  type TodoFilters,
  type TodoPreferences,
} from '../_lib/todo-utils'

const EMPTY_DATA: TodoListResponse = {
  items: [],
  members: [],
  projects: [],
  can_view_team: false,
  can_view_system: false,
  managed_teams: [],
  has_tasks: false,
}

function scopeKeyOf(filters: TodoFilters): string {
  return [
    filters.scope,
    filters.scope === 'team' ? filters.teamId ?? '' : '',
    filters.scope === 'mine' ? '' : filters.member ?? '',
  ].join(':')
}

export function TodoWorkspace() {
  const t = useTranslations('platform.colslandTodo')
  const transition = useOptionalColslandTransition()
  const router = useRouter()
  const pathname = usePathname()
  const searchParams = useSearchParams()

  const searchKey = searchParams.toString()
  const filters = React.useMemo(
    () => parseTodoFilters(new URLSearchParams(searchKey)),
    [searchKey],
  )
  const currentScopeKey = scopeKeyOf(filters)

  const [currentUserId, setCurrentUserId] = React.useState<string | null>(null)
  const [preferences, setPreferences] = React.useState<TodoPreferences>(
    () => defaultTodoPreferences(),
  )
  const [preferencesKey, setPreferencesKey] = React.useState<string | null>(null)
  const [data, setData] = React.useState<TodoListResponse>(EMPTY_DATA)
  const [dataScopeKey, setDataScopeKey] = React.useState<string | null>(null)
  const [loaded, setLoaded] = React.useState(false)
  const [refreshing, setRefreshing] = React.useState(false)
  const [error, setError] = React.useState(false)
  const [query, setQuery] = React.useState(filters.q)
  const [selectedId, setSelectedId] = React.useState<string | null>(null)
  const [detailTodos, setDetailTodos] = React.useState<Todo[] | null>(null)
  const [movingId, setMovingId] = React.useState<string | null>(null)
  const [createOpen, setCreateOpen] = React.useState(false)
  const [createStatus, setCreateStatus] = React.useState<TodoStatus>('todo')

  const requestIdRef = React.useRef(0)
  const activeScopeRef = React.useRef(currentScopeKey)
  activeScopeRef.current = currentScopeKey

  React.useEffect(() => {
    if (!transition) return
    transition.registerPage(true)
    return () => transition.registerPage(false)
  }, [transition])

  React.useEffect(() => {
    let active = true
    authApi
      .getCurrentUser({ skipAuthRedirect: true, silent: true })
      .then(user => {
        if (active) setCurrentUserId(user.id)
      })
      .catch(() => {
        // AuthGuard owns the session failure path.
      })
    return () => {
      active = false
    }
  }, [])

  const updateFilters = React.useCallback(
    (patch: Partial<TodoFilters>) => {
      const next: TodoFilters = {
        ...parseTodoFilters(new URLSearchParams(searchKey)),
        ...patch,
      }
      if (next.scope === 'mine') {
        next.teamId = null
        next.member = null
      }
      if (next.scope !== 'team') next.teamId = null
      const params = todoFiltersToParams(next)
      const nextQuery = params.toString()
      router.replace(nextQuery ? `${pathname}?${nextQuery}` : pathname, {
        scroll: false,
      })
    },
    [pathname, router, searchKey],
  )

  React.useEffect(() => {
    setQuery(filters.q)
  }, [filters.q])

  React.useEffect(() => {
    if (query === filters.q) return
    const timer = window.setTimeout(() => {
      updateFilters({ q: query })
    }, 300)
    return () => window.clearTimeout(timer)
  }, [query, filters.q, updateFilters])

  React.useEffect(() => {
    if (!currentUserId) {
      setPreferencesKey(null)
      return
    }
    setPreferences(loadTodoPreferences(currentUserId))
    setPreferencesKey(currentUserId)
  }, [currentUserId])

  React.useEffect(() => {
    if (!preferencesKey || !currentUserId) return
    saveTodoPreferences(currentUserId, preferences)
  }, [preferences, preferencesKey, currentUserId])

  const updatePreferences = React.useCallback(
    (patch: Partial<TodoPreferences>) => {
      setPreferences(previous => ({ ...previous, ...patch }))
    },
    [],
  )

  const updateFiltersRef = React.useRef(updateFilters)
  updateFiltersRef.current = updateFilters

  // Switching personal/team/system scope (or the team/member inside it) must
  // never keep another scope's tasks, selection or create draft on screen
  // while the new request is in flight.
  React.useEffect(() => {
    requestIdRef.current += 1
    setData(EMPTY_DATA)
    setDataScopeKey(null)
    setLoaded(false)
    setError(false)
    setRefreshing(false)
    setSelectedId(null)
    setDetailTodos(null)
    setMovingId(null)
    setCreateOpen(false)
    setCreateStatus('todo')
  }, [currentScopeKey])

  const loadTodos = React.useCallback(async () => {
    if (filters.scope === 'team' && !filters.teamId) {
      setData(EMPTY_DATA)
      setDataScopeKey(null)
      setLoaded(true)
      setError(false)
      return
    }
    const requestScopeKey = currentScopeKey
    const requestId = ++requestIdRef.current
    setRefreshing(true)
    setError(false)
    try {
      const response = await colslandTodoApi.list(
        toTodoListParams(filters),
        { silent: true },
      )
      if (
        requestId !== requestIdRef.current ||
        activeScopeRef.current !== requestScopeKey
      ) {
        return
      }
      setData(response)
      setDataScopeKey(requestScopeKey)
      setLoaded(true)
    } catch (fetchError) {
      if (
        requestId !== requestIdRef.current ||
        activeScopeRef.current !== requestScopeKey
      ) {
        return
      }
      setData(EMPTY_DATA)
      setDataScopeKey(requestScopeKey)
      setError(true)
      setLoaded(true)
      const forbidden =
        fetchError instanceof ApiError &&
        (fetchError.code === 403 ||
          fetchError.code === 1004 ||
          fetchError.code === 6730 ||
          (fetchError.code >= 3000 && fetchError.code < 4000))
      if (forbidden && filters.scope !== 'mine') {
        updateFiltersRef.current({ scope: 'mine', teamId: null, member: null })
      }
    } finally {
      if (requestId === requestIdRef.current) setRefreshing(false)
    }
  }, [filters, currentScopeKey])

  const detailRequestRef = React.useRef(0)

  const loadDetailTodos = React.useCallback(async () => {
    if (!selectedId) {
      setDetailTodos(null)
      return
    }
    if (filters.scope === 'team' && !filters.teamId) {
      setDetailTodos(null)
      return
    }
    const requestScopeKey = currentScopeKey
    const requestId = ++detailRequestRef.current
    try {
      const response = await colslandTodoApi.list(
        {
          scope: filters.scope,
          team_id: filters.scope === 'team' ? filters.teamId : null,
          member: filters.scope === 'mine' ? null : filters.member,
          sort: 'updated_at',
          direction: 'desc',
        },
        { silent: true },
      )
      if (
        requestId !== detailRequestRef.current ||
        activeScopeRef.current !== requestScopeKey
      ) {
        return
      }
      setDetailTodos(response.items)
    } catch {
      if (requestId !== detailRequestRef.current) return
      setDetailTodos(null)
    }
  }, [
    currentScopeKey,
    filters.scope,
    filters.teamId,
    filters.member,
    selectedId,
  ])

  React.useEffect(() => {
    void loadDetailTodos()
  }, [loadDetailTodos])

  const loadTodosRef = React.useRef(loadTodos)
  loadTodosRef.current = loadTodos
  const loadDetailTodosRef = React.useRef(loadDetailTodos)
  loadDetailTodosRef.current = loadDetailTodos
  const refreshAll = React.useCallback(async () => {
    await Promise.all([loadTodosRef.current(), loadDetailTodosRef.current()])
  }, [])

  React.useEffect(() => {
    void loadTodos()
  }, [loadTodos])

  const activeData =
    dataScopeKey === currentScopeKey ? data : EMPTY_DATA

  React.useEffect(() => {
    if (!loaded || refreshing || dataScopeKey !== currentScopeKey) return
    const onTeamScope = filters.scope === 'team'
    const teamAllowed =
      activeData.can_view_team &&
      Boolean(filters.teamId) &&
      activeData.managed_teams.some(team => team.id === filters.teamId)
    if (onTeamScope && !teamAllowed) {
      updateFilters({ scope: 'mine', teamId: null, member: null })
      return
    }
    if (filters.scope === 'system' && !activeData.can_view_system) {
      updateFilters({ scope: 'mine', teamId: null, member: null })
      return
    }
    if (
      filters.scope !== 'mine' &&
      filters.member &&
      activeData.members.length > 0 &&
      !activeData.members.some(member => member.id === filters.member)
    ) {
      updateFilters({ member: null })
    }
  }, [
    loaded,
    refreshing,
    activeData,
    dataScopeKey,
    currentScopeKey,
    filters.scope,
    filters.teamId,
    filters.member,
    updateFilters,
  ])

  const detailPool = detailTodos ?? activeData.items
  const selectedTodo = React.useMemo(
    () =>
      activeData.items.find(todo => todo.id === selectedId) ??
      detailTodos?.find(todo => todo.id === selectedId) ??
      null,
    [activeData.items, detailTodos, selectedId],
  )
  const selectionRef = React.useRef({ selectedId, selectedTodo })
  selectionRef.current = { selectedId, selectedTodo }

  const handleUpdated = React.useCallback(
    (updated: Todo) => {
      setData(previous => ({
        ...previous,
        items: previous.items.map(todo =>
          todo.id === updated.id ? updated : todo,
        ),
      }))
      setDetailTodos(previous =>
        previous
          ? previous.map(todo => (todo.id === updated.id ? updated : todo))
          : previous,
      )
      void refreshAll()
    },
    [refreshAll],
  )

  const moveTodo = React.useCallback(
    async (todoId: string, status: TodoStatus) => {
      const todo = activeData.items.find(item => item.id === todoId)
      if (!todo || !todo.can_edit || todo.status === status) return
      setMovingId(todoId)
      try {
        await colslandTodoApi.update(todoId, { status })
        await refreshAll()
      } catch {
        // The API client already surfaced the error; the server state stands.
      } finally {
        setMovingId(null)
      }
    },
    [activeData.items, refreshAll],
  )

  const removeTodo = React.useCallback(
    (todoId: string) => {
      const latest = selectionRef.current
      if (
        latest.selectedId === todoId ||
        latest.selectedTodo?.parent_id === todoId
      ) {
        setSelectedId(null)
        setDetailTodos(null)
      } else {
        setDetailTodos(previous =>
          previous
            ? previous.filter(
                todo => todo.id !== todoId && todo.parent_id !== todoId,
              )
            : previous,
        )
      }
      setData(previous => ({
        ...previous,
        items: previous.items.filter(
          todo => todo.id !== todoId && todo.parent_id !== todoId,
        ),
      }))
      void refreshAll()
    },
    [refreshAll],
  )

  const setSort = React.useCallback(
    (sort: TodoSort) => {
      const nextDirection =
        filters.sort === sort
          ? filters.direction === 'asc'
            ? 'desc'
            : 'asc'
          : sort === 'title'
            ? 'asc'
            : 'desc'
      updateFilters({ sort, direction: nextDirection })
    },
    [filters.sort, filters.direction, updateFilters],
  )

  const display = React.useMemo(
    () => buildTodoDisplaySet(activeData.items, preferences.showSubtasks),
    [activeData.items, preferences.showSubtasks],
  )
  const statusCounts = React.useMemo(
    () => countByStatus(display.visible),
    [display.visible],
  )
  const usesStatusColumns =
    preferences.view === 'board' || preferences.view === 'swimlane'
  const hiddenStatusCount = usesStatusColumns
    ? TODO_STATUSES.filter(
        status => !preferences.visibleStatuses.includes(status),
      ).reduce((total, status) => total + statusCounts[status], 0)
    : 0
  const activeFilterCount = countActiveFilters(filters)

  const clearFilters = React.useCallback(() => {
    updateFilters({ q: '', status: [], priority: [], projectId: [], due: null })
  }, [updateFilters])

  const openCreate = React.useCallback((status: TodoStatus = 'todo') => {
    setCreateStatus(status)
    setCreateOpen(true)
  }, [])

  // Column creation is hidden when an admin filters the board down to another
  // member: the new task is created by the admin, starts unassigned, and so
  // would not appear in that member's view without an explicit assignment.
  const createInColumn =
    filters.member && filters.member !== currentUserId
      ? null
      : (status: TodoStatus) => openCreate(status)

  return (
    <main className="h-screen overflow-hidden bg-background" aria-busy={refreshing}>
      <div className="flex h-full w-full flex-col px-8 pb-4 pt-6">
        <header className="mb-5 flex shrink-0 flex-wrap items-start justify-between gap-4">
          <div className="min-w-0">
            <Link
              href="/colsland"
              className="inline-flex items-center gap-1 text-xs text-muted-foreground transition hover:text-foreground"
            >
              <ArrowLeft className="size-3.5" aria-hidden="true" />
              {t('backToProjects')}
            </Link>
            <h1 className="mt-2 text-2xl font-semibold tracking-tight sm:text-3xl">
              {t('title')}
            </h1>
            <p className="mt-1 max-w-2xl text-sm text-muted-foreground">
              {t('subtitle')}
            </p>
          </div>
        </header>

        {(!loaded || dataScopeKey !== currentScopeKey) && (
          <div className="space-y-3" role="status" aria-label={t('loading')}>
            <Skeleton className="h-9 w-full max-w-xl" />
            <div className="grid gap-3 md:grid-cols-3">
              {[0, 1, 2].map(index => (
                <Skeleton
                  key={index}
                  className="h-64 rounded-xl border"
                />
              ))}
            </div>
          </div>
        )}

        {loaded && error && dataScopeKey === currentScopeKey && (
          <div className="flex min-h-0 flex-1 flex-col items-center justify-center gap-3 overflow-y-auto rounded-xl border border-dashed px-6 text-center">
            <p className="text-sm font-medium">{t('loadFailed')}</p>
            <Button variant="outline" onClick={() => void refreshAll()}>
              <RefreshCw className="mr-1.5 size-4" aria-hidden="true" />
              {t('retry')}
            </Button>
          </div>
        )}

        {loaded && dataScopeKey === currentScopeKey && !error && (
          <div className="flex min-h-0 flex-1 flex-col gap-4">
            <TodoToolbar
              filters={filters}
              onFiltersChange={updateFilters}
              onClearFilters={clearFilters}
              query={query}
              onQueryChange={setQuery}
              members={activeData.members}
              projects={activeData.projects}
              canViewTeam={activeData.can_view_team}
              canViewSystem={activeData.can_view_system}
              managedTeams={activeData.managed_teams}
              preferences={preferences}
              onPreferencesChange={updatePreferences}
              activeFilterCount={activeFilterCount}
              hiddenStatusCount={hiddenStatusCount}
              onRestoreHiddenStatuses={() =>
                updatePreferences({ visibleStatuses: [...TODO_STATUSES] })
              }
              onNewTask={() => openCreate()}
            />

            {activeData.items.length === 0 ? (
              <div className="flex min-h-0 flex-1 flex-col items-center justify-center gap-3 overflow-y-auto rounded-xl border border-dashed px-6 text-center">
                <ListTodo
                  className="size-8 text-muted-foreground"
                  aria-hidden="true"
                />
                <div>
                  <h2 className="text-sm font-semibold">
                    {activeData.has_tasks ? t('emptyFilteredTitle') : t('emptyTitle')}
                  </h2>
                  <p className="mt-1 text-sm text-muted-foreground">
                    {activeData.has_tasks
                      ? t('emptyFilteredDescription')
                      : t('emptyDescription')}
                  </p>
                </div>
                <div className="flex flex-wrap items-center justify-center gap-2">
                  {activeData.has_tasks && activeFilterCount > 0 && (
                    <Button variant="outline" onClick={clearFilters}>
                      {t('clearFilters')}
                    </Button>
                  )}
                  <Button onClick={() => openCreate()}>
                    <Plus className="mr-1.5 size-4" aria-hidden="true" />
                    {t('newTask')}
                  </Button>
                </div>
              </div>
            ) : (
              <ScrollFade
                axis="x"
                className="flex min-h-0 flex-1 flex-col overflow-auto"
              >
              <TodoViewRenderer
                todos={activeData.items}
                filters={filters}
                preferences={preferences}
                members={activeData.members}
                projects={activeData.projects}
                currentUserId={currentUserId}
                movingId={movingId}
                onOpen={todo => setSelectedId(todo.id)}
                onMove={(todoId, status) => void moveTodo(todoId, status)}
                onDeleted={removeTodo}
                onCreateInColumn={createInColumn}
                onSetSort={setSort}
              />
              </ScrollFade>
            )}
          </div>
        )}
      </div>

      <TodoCreateDialog
        open={createOpen}
        defaultStatus={createStatus}
        projects={activeData.projects}
        onOpenChange={setCreateOpen}
        onCreated={() => refreshAll()}
      />
      <TodoDetailSheet
        open={Boolean(selectedTodo)}
        todo={selectedTodo}
        todos={detailPool}
        projects={activeData.projects}
        currentUserId={currentUserId}
        onOpenChange={open => {
          if (!open) setSelectedId(null)
        }}
        onOpenTodo={todo => setSelectedId(todo.id)}
        onUpdated={handleUpdated}
        onDeleted={removeTodo}
        onRefresh={refreshAll}
      />
    </main>
  )
}
