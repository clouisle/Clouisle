'use client'

import * as React from 'react'
import Link from 'next/link'
import { usePathname, useRouter, useSearchParams } from 'next/navigation'
import { useTranslations } from 'next-intl'
import { ArrowLeft, ListTodo, Plus, RefreshCw } from 'lucide-react'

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
import { useTeam } from '@/contexts/team-context'
import { Button } from '@/components/ui/button'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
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
  has_tasks: false,
}

export function TodoWorkspace() {
  const t = useTranslations('platform.colslandTodo')
  const router = useRouter()
  const pathname = usePathname()
  const searchParams = useSearchParams()
  const { teams, currentTeam, setCurrentTeam, isLoading: teamsLoading } = useTeam()

  const searchKey = searchParams.toString()
  const filters = React.useMemo(
    () => parseTodoFilters(new URLSearchParams(searchKey)),
    [searchKey],
  )

  const [currentUserId, setCurrentUserId] = React.useState<string | null>(null)
  const [preferences, setPreferences] = React.useState<TodoPreferences>(
    () => defaultTodoPreferences(),
  )
  const [preferencesKey, setPreferencesKey] = React.useState<string | null>(null)
  const [data, setData] = React.useState<TodoListResponse>(EMPTY_DATA)
  const [dataTeamId, setDataTeamId] = React.useState<string | null>(null)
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
  const previousTeamRef = React.useRef<string | null>(null)
  const pendingResetTeamIdRef = React.useRef<string | null>(null)
  const activeTeamRef = React.useRef<string | null>(currentTeam?.id ?? null)
  activeTeamRef.current = currentTeam?.id ?? null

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
      if (next.scope !== 'member') next.member = null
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
    if (!currentUserId || !currentTeam) {
      setPreferencesKey(null)
      return
    }
    const key = `${currentUserId}:${currentTeam.id}`
    setPreferences(loadTodoPreferences(currentUserId, currentTeam.id))
    setPreferencesKey(key)
  }, [currentUserId, currentTeam])

  React.useEffect(() => {
    if (!preferencesKey || !currentUserId || !currentTeam) return
    if (preferencesKey !== `${currentUserId}:${currentTeam.id}`) return
    saveTodoPreferences(currentUserId, currentTeam.id, preferences)
  }, [preferences, preferencesKey, currentUserId, currentTeam])

  const updatePreferences = React.useCallback(
    (patch: Partial<TodoPreferences>) => {
      setPreferences(previous => ({ ...previous, ...patch }))
    },
    [],
  )

  const updateFiltersRef = React.useRef(updateFilters)
  updateFiltersRef.current = updateFilters

  React.useEffect(() => {
    const teamId = currentTeam?.id ?? null
    const previous = previousTeamRef.current
    if (previous && teamId && previous !== teamId) {
      pendingResetTeamIdRef.current = teamId
      setData(EMPTY_DATA)
      setDataTeamId(null)
      setLoaded(false)
      setSelectedId(null)
      setDetailTodos(null)
      setCreateOpen(false)
      setCreateStatus('todo')
      setQuery('')
      updateFiltersRef.current({
        scope: 'mine',
        member: null,
        projectId: [],
        q: '',
      })
    }
    previousTeamRef.current = teamId
  }, [currentTeam?.id])

  const loadTodos = React.useCallback(async () => {
    if (!currentTeam) {
      setData(EMPTY_DATA)
      setDataTeamId(null)
      setLoaded(true)
      setError(false)
      return
    }
    const teamId = currentTeam.id
    const pendingReset = pendingResetTeamIdRef.current === teamId
    const requestFilters = pendingReset
      ? { ...filters, scope: 'mine' as const, member: null, projectId: [], q: '' }
      : filters
    if (
      pendingReset &&
      filters.scope === 'mine' &&
      !filters.member &&
      filters.projectId.length === 0 &&
      !filters.q
    ) {
      pendingResetTeamIdRef.current = null
    }

    const requestId = ++requestIdRef.current
    setRefreshing(true)
    setError(false)
    try {
      const response = await colslandTodoApi.list(
        teamId,
        toTodoListParams(requestFilters),
        { silent: true },
      )
      if (requestId !== requestIdRef.current || activeTeamRef.current !== teamId) {
        return
      }
      setData(response)
      setDataTeamId(teamId)
      setLoaded(true)
    } catch (fetchError) {
      if (requestId !== requestIdRef.current || activeTeamRef.current !== teamId) {
        return
      }
      setData(EMPTY_DATA)
      setDataTeamId(teamId)
      setError(true)
      setLoaded(true)
      const forbidden =
        fetchError instanceof ApiError &&
        (fetchError.code === 403 ||
          fetchError.code === 1004 ||
          fetchError.code === 6730 ||
          (fetchError.code >= 3000 && fetchError.code < 4000))
      if (forbidden && requestFilters.scope !== 'mine') {
        updateFiltersRef.current({ scope: 'mine', member: null })
      }
    } finally {
      if (requestId === requestIdRef.current) setRefreshing(false)
    }
  }, [currentTeam, filters])

  const detailRequestRef = React.useRef(0)

  const loadDetailTodos = React.useCallback(async () => {
    const teamId = currentTeam?.id
    if (!teamId || !selectedId) {
      setDetailTodos(null)
      return
    }
    const requestId = ++detailRequestRef.current
    try {
      const response = await colslandTodoApi.list(
        teamId,
        {
          scope: filters.scope,
          member: filters.scope === 'member' ? filters.member : null,
          sort: 'updated_at',
          direction: 'desc',
        },
        { silent: true },
      )
      if (requestId !== detailRequestRef.current || activeTeamRef.current !== teamId) {
        return
      }
      setDetailTodos(response.items)
    } catch {
      if (requestId !== detailRequestRef.current) return
      setDetailTodos(null)
    }
  }, [currentTeam, filters.scope, filters.member, selectedId])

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
    currentTeam && dataTeamId === currentTeam.id ? data : EMPTY_DATA

  React.useEffect(() => {
    if (!loaded || refreshing || dataTeamId !== currentTeam?.id) return
    if (!activeData.can_view_team && filters.scope !== 'mine') {
      updateFilters({ scope: 'mine', member: null })
      return
    }
    if (
      filters.scope === 'member' &&
      filters.member &&
      activeData.members.length > 0 &&
      !activeData.members.some(member => member.id === filters.member)
    ) {
      updateFilters({ scope: 'mine', member: null })
    }
  }, [
    loaded,
    refreshing,
    activeData,
    dataTeamId,
    currentTeam?.id,
    filters.scope,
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

  const handleUpdated = React.useCallback(
    (teamId: string, updated: Todo) => {
      if (activeTeamRef.current !== teamId) return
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
      if (!currentTeam) return
      const teamId = currentTeam.id
      const todo = activeData.items.find(item => item.id === todoId)
      if (!todo || !todo.can_edit || todo.status === status) return
      setMovingId(todoId)
      try {
        await colslandTodoApi.update(teamId, todoId, { status })
        if (activeTeamRef.current === teamId) await refreshAll()
      } catch {
        // The API client already surfaced the error; the server state stands.
      } finally {
        setMovingId(null)
      }
    },
    [activeData.items, currentTeam, refreshAll],
  )

  const removeTodo = React.useCallback(
    (todoId: string) => {
      setSelectedId(null)
      setDetailTodos(null)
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

  const createInColumn =
    filters.scope === 'member'
      ? null
      : (status: TodoStatus) => openCreate(status)

  if (!teamsLoading && !currentTeam) {
    return (
      <main className="flex min-h-screen flex-col items-center justify-center gap-4 bg-background px-6 text-center">
        <ListTodo className="size-8 text-muted-foreground" aria-hidden="true" />
        <div>
          <h1 className="text-lg font-semibold">{t('title')}</h1>
          <p className="mt-1 text-sm text-muted-foreground">{t('noTeam')}</p>
        </div>
        <Button
          render={<Link href="/teams" />}
          nativeButton={false}
          variant="outline"
        >
          {t('manageTeams')}
        </Button>
      </main>
    )
  }

  return (
    <main className="min-h-screen bg-background" aria-busy={refreshing}>
      <div className="mx-auto w-full max-w-[1600px] px-4 pb-24 pt-6 sm:px-6 lg:px-8">
        <header className="mb-5 flex flex-wrap items-start justify-between gap-4">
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

          {teams.length > 1 && (
            <Select
              value={currentTeam?.id ?? ''}
              onValueChange={value => {
                const team = teams.find(item => item.id === value)
                if (team) setCurrentTeam(team)
              }}
            >
              <SelectTrigger className="w-48" aria-label={t('teamLabel')}>
                <SelectValue>
                  {teams.find(team => team.id === currentTeam?.id)?.name ??
                    t('teamLabel')}
                </SelectValue>
              </SelectTrigger>
              <SelectContent align="end">
                {teams.map(team => (
                  <SelectItem key={team.id} value={team.id}>
                    {team.name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          )}
        </header>

        {(!loaded ||
          teamsLoading ||
          (Boolean(currentTeam) && dataTeamId !== currentTeam?.id)) && (
          <div className="space-y-3" role="status" aria-label={t('loading')}>
            <div className="h-9 w-full max-w-xl animate-pulse rounded-md bg-muted" />
            <div className="grid gap-3 md:grid-cols-3">
              {[0, 1, 2].map(index => (
                <div
                  key={index}
                  className="h-64 animate-pulse rounded-xl border bg-card"
                />
              ))}
            </div>
          </div>
        )}

        {loaded && error && dataTeamId === currentTeam?.id && (
          <div className="flex flex-col items-center gap-3 rounded-xl border border-dashed px-6 py-16 text-center">
            <p className="text-sm font-medium">{t('loadFailed')}</p>
            <Button variant="outline" onClick={() => void refreshAll()}>
              <RefreshCw className="mr-1.5 size-4" aria-hidden="true" />
              {t('retry')}
            </Button>
          </div>
        )}

        {loaded &&
          currentTeam &&
          dataTeamId === currentTeam.id &&
          !error && (
          <div className="space-y-4">
            <TodoToolbar
              filters={filters}
              onFiltersChange={updateFilters}
              onClearFilters={clearFilters}
              query={query}
              onQueryChange={setQuery}
              members={activeData.members}
              projects={activeData.projects}
              canViewTeam={activeData.can_view_team}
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
              <div className="flex flex-col items-center gap-3 rounded-xl border border-dashed px-6 py-16 text-center">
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
                onCreateInColumn={createInColumn}
                onSetSort={setSort}
              />
            )}
          </div>
        )}
      </div>

      {currentTeam && (
        <>
          <TodoCreateDialog
            open={createOpen}
            teamId={currentTeam.id}
            defaultStatus={createStatus}
            projects={activeData.projects}
            onOpenChange={setCreateOpen}
            onCreated={() => refreshAll()}
          />
          <TodoDetailSheet
            open={Boolean(selectedTodo)}
            teamId={currentTeam.id}
            todo={selectedTodo}
            todos={detailPool}
            projects={activeData.projects}
            currentUserId={currentUserId}
            onOpenChange={open => {
              if (!open) setSelectedId(null)
            }}
            onOpenTodo={todo => setSelectedId(todo.id)}
            onUpdated={updated => handleUpdated(currentTeam.id, updated)}
            onDeleted={removeTodo}
            onRefresh={refreshAll}
          />
        </>
      )}
    </main>
  )
}
