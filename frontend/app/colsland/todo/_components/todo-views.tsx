'use client'

import * as React from 'react'
import { useLocale, useTranslations } from '@/lib/i18n'
import { SubtaskProgress, TodoPersonAvatar, TodoProjectLogo } from './todo-metadata'
import {
  ArrowDown,
  ArrowUp,
  CalendarIcon,
  ChevronDown,
  CircleDashed,
  CornerDownRight,
  Plus,
  UserRound,
} from 'lucide-react'

import type {
  Todo,
  TodoMember,
  TodoPriority,
  TodoProject,
  TodoSort,
  TodoStatus,
} from '@/lib/api'
import { TODO_STATUSES, colslandTodoApi } from '@/lib/api'
import { TodoOptionLabel, TodoStatusIcon } from './todo-option-label'
import { Button } from '@/components/ui/button'
import { ScrollFade } from '@/components/ui/scroll-fade'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { ContextMenu, ContextMenuTrigger, ContextMenuContent, ContextMenuItem, ContextMenuSeparator, ContextMenuSub, ContextMenuSubTrigger, ContextMenuSubContent } from '@/components/ui/context-menu'
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from '@/components/ui/alert-dialog'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { cn, formatDateTime } from '@/lib/utils'
import {
  buildLanes,
  buildTodoDisplaySet,
  dueState,
  formatDueDate,
  groupTodos,
  isTodoOwner,
  laneGroupForKey,
  type TodoFilters,
  type TodoPreferences,
  type TodoTableField,
} from '../_lib/todo-utils'

export interface TodoViewProps {
  todos: Todo[]
  filters: TodoFilters
  preferences: TodoPreferences
  members: TodoMember[]
  projects: TodoProject[]
  currentUserId: string | null
  movingId: string | null
  onOpen: (todo: Todo) => void
  onMove: (todoId: string, status: TodoStatus) => void
  onDeleted: (todoId: string) => void
  onCreateInColumn: ((status: TodoStatus) => void) | null
  onSetSort: (sort: TodoSort) => void
}

function useTodoLabels() {
  const t = useTranslations('platform.colslandTodo')
  const locale = useLocale()
  const statusLabel = (status: TodoStatus) => t(`status.${status}`)
  const priorityLabel = (priority: TodoPriority) => t(`priority.${priority}`)
  const dueLabel = (todo: Todo) => {
    const state = dueState(todo)
    const formatted = formatDueDate(todo.due_date, locale)
    if (!formatted) return null
    return { state, formatted }
  }
  return { t, locale, statusLabel, priorityLabel, dueLabel }
}

function StatusBadge({ status }: { status: TodoStatus }) {
  const { statusLabel } = useTodoLabels()
  return <TodoOptionLabel value={status}>{statusLabel(status)}</TodoOptionLabel>
}

function PriorityBadge({ priority }: { priority: TodoPriority }) {
  const { priorityLabel } = useTodoLabels()
  return <TodoOptionLabel value={priority}>{priorityLabel(priority)}</TodoOptionLabel>
}

function DueBadge({ todo, showIcon = false }: { todo: Todo; showIcon?: boolean }) {
  const { t, dueLabel } = useTodoLabels()
  const due = dueLabel(todo)
  if (!due) return null
  const tone =
    due.state === 'overdue'
      ? 'text-destructive'
      : due.state === 'today'
        ? 'text-amber-700 dark:text-amber-400'
        : 'text-muted-foreground'
  return (
    <span className={cn('inline-flex shrink-0 items-center gap-1 whitespace-nowrap text-xs', tone)}>
      {showIcon && <CalendarIcon className="size-3.5 shrink-0" aria-hidden="true" />}
      {due.formatted}
      {due.state === 'overdue' && <span className="sr-only"> · {t('overdue')}</span>}
    </span>
  )
}

function TodoAssignee({ name, avatarUrl, assigned = true, className }: { name: string; avatarUrl?: string | null; assigned?: boolean; className?: string }) {
  return (
    <span className="inline-flex min-w-0 items-center gap-1.5">
      {assigned ? (
        <TodoPersonAvatar name={name} avatarUrl={avatarUrl} />
      ) : (
        <UserRound className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
      )}
      <span className={cn('truncate', className)}>{name}</span>
    </span>
  )
}

function TodoItemMenu({ todo, moving, onOpen, onMove, onDeleted, currentUserId, children, tableRow = false }: {
  todo: Todo
  moving: boolean
  onOpen: (todo: Todo) => void
  onMove: (todoId: string, status: TodoStatus) => void
  onDeleted: (todoId: string) => void
  currentUserId: string | null
  children: React.ReactNode
  tableRow?: boolean
}) {
  const { t } = useTodoLabels()
  const [deleteOpen, setDeleteOpen] = React.useState(false)
  const [deleting, setDeleting] = React.useState(false)
  const canDelete = todo.can_delete && (currentUserId === null || isTodoOwner(todo, currentUserId) || !todo.can_edit)

  return (
    <>
      <ContextMenu>
        {tableRow ? <ContextMenuTrigger render={children as React.ReactElement} /> : <ContextMenuTrigger render={<div />}>{children}</ContextMenuTrigger>}
        <ContextMenuContent>
          <ContextMenuItem onClick={() => onOpen(todo)}>{t('editTitle')}</ContextMenuItem>
          {todo.can_edit && (
            <ContextMenuSub>
              <ContextMenuSubTrigger disabled={moving}>{t('fieldStatus')}</ContextMenuSubTrigger>
              <ContextMenuSubContent>
                {TODO_STATUSES.map(status => (
                  <ContextMenuItem key={status} disabled={moving || status === todo.status} onClick={() => onMove(todo.id, status)}>
                    <TodoOptionLabel value={status}>{t(`status.${status}`)}</TodoOptionLabel>
                  </ContextMenuItem>
                ))}
              </ContextMenuSubContent>
            </ContextMenuSub>
          )}
          {canDelete && (
            <>
              <ContextMenuSeparator />
              <ContextMenuItem variant="destructive" onClick={() => setDeleteOpen(true)}>{t('delete')}</ContextMenuItem>
            </>
          )}
        </ContextMenuContent>
      </ContextMenu>
      <AlertDialog open={deleteOpen} onOpenChange={setDeleteOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t('deleteTitle')}</AlertDialogTitle>
            <AlertDialogDescription>{todo.parent_id ? t('deleteSubtaskDescription') : t('deleteDescription')}</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={deleting}>{t('cancel')}</AlertDialogCancel>
            <AlertDialogAction variant="destructive" disabled={deleting} onClick={event => {
              event.preventDefault()
              setDeleting(true)
              void colslandTodoApi.remove(todo.id).then(() => {
                setDeleteOpen(false)
                onDeleted(todo.id)
              }).catch(() => {
                // The API client surfaces the error; keep the confirmation open.
              }).finally(() => setDeleting(false))
            }}>{deleting ? t('deleting') : t('delete')}</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  )
}

function TodoCard({
  todo,
  preferences,
  showAssignee,
  moving,
  onOpen,
  onMove,
  onDeleted,
  currentUserId,
}: {
  todo: Todo
  preferences: TodoPreferences
  showAssignee: boolean
  moving: boolean
  onOpen: (todo: Todo) => void
  onMove: (todoId: string, status: TodoStatus) => void
  onDeleted: (todoId: string) => void
  currentUserId: string | null
}) {
  const { t } = useTodoLabels()
  const [dragging, setDragging] = React.useState(false)
  const draggable = todo.can_edit
  const fields = preferences.cardFields
  const showOwner = showAssignee || fields.includes('assignee')
  const assignee = todo.assignee_name || t('unassigned')
  const showProject = fields.includes('project') && Boolean(todo.project_name)
  const showDueDate = fields.includes('due_date') && Boolean(todo.due_date)
  const showProgress = fields.includes('subtasks') && todo.subtask_total > 0

  return (
    <TodoItemMenu todo={todo} moving={moving} onOpen={onOpen} onMove={onMove} onDeleted={onDeleted} currentUserId={currentUserId}>
    <article
      role="button"
      tabIndex={0}
      draggable={draggable}
      aria-grabbed={draggable ? dragging : undefined}
      data-todo-id={todo.id}
      onClick={() => onOpen(todo)}
      onKeyDown={event => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault()
          onOpen(todo)
        }
      }}
      onDragStart={event => {
        if (!draggable) {
          event.preventDefault()
          return
        }
        event.dataTransfer.effectAllowed = 'move'
        event.dataTransfer.setData('text/plain', todo.id)
        setDragging(true)
      }}
      onDragEnd={() => setDragging(false)}
      className={cn(
        'shrink-0 cursor-pointer space-y-2 rounded-lg border-[0.5px] bg-card px-2.5 py-3 text-left shadow-sm outline-none transition',
        'hover:border-foreground/20 focus-visible:ring-[3px] focus-visible:ring-ring/50',
        dragging && 'opacity-40',
        moving && 'animate-pulse',
        !todo.can_edit && 'cursor-default',
      )}
    >
      <div className="flex items-start gap-2">
        <h3 className="flex min-w-0 flex-1 items-start gap-1.5 text-base font-semibold leading-snug">
          <TodoStatusIcon status={todo.status} className="mt-0.5" />
          {todo.parent_id && (
            <CornerDownRight
              className="mt-0.5 size-3.5 shrink-0 text-muted-foreground"
              aria-hidden="true"
            />
          )}
          <span className="min-w-0 flex-1 wrap-break-word">{todo.title}</span>
        </h3>
        {showOwner && (
          <Tooltip>
          <TooltipTrigger render={<span className="shrink-0" role="img" aria-label={assignee}>
            {todo.assignee_id ? (
              <TodoPersonAvatar name={assignee} avatarUrl={todo.assignee_avatar_url} />
            ) : (
              <UserRound className="size-4 text-muted-foreground" aria-hidden="true" />
            )}
          </span>} />
          <TooltipContent>{assignee}</TooltipContent>
          </Tooltip>
        )}
      </div>

      {fields.includes('description') && todo.description && (
        <p className="line-clamp-2 text-xs text-muted-foreground">{todo.description}</p>
      )}
      {(showDueDate || showProject || showProgress || fields.includes('priority')) && (
        <footer className="flex flex-wrap items-center gap-x-3 gap-y-2 text-xs">
          <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
            {fields.includes('priority') && <PriorityBadge priority={todo.priority} />}
            {showDueDate && (
              <span className="inline-flex items-center rounded bg-muted/60 px-2 py-0.5 font-medium">
                <DueBadge todo={todo} showIcon />
              </span>
            )}
            {showProject && (
              <span className="inline-flex max-w-full items-center gap-1.5 rounded bg-muted px-2 py-0.5 text-xs font-medium text-muted-foreground">
                <TodoProjectLogo icon={todo.project_icon} />
                <span className="truncate">{todo.project_name}</span>
              </span>
            )}
            {showProgress && <SubtaskProgress todo={todo} />}
          </div>
        </footer>
      )}
    </article>
    </TodoItemMenu>
  )
}

function TodoColumn({
  status,
  todos,
  preferences,
  showAssignee,
  movingId,
  onOpen,
  onMove,
  onDeleted,
  currentUserId,
  onCreate,
  canCreate,
  className,
}: {
  status: TodoStatus
  todos: Todo[]
  preferences: TodoPreferences
  showAssignee: boolean
  movingId: string | null
  onOpen: (todo: Todo) => void
  onMove: (todoId: string, status: TodoStatus) => void
  onDeleted: (todoId: string) => void
  currentUserId: string | null
  onCreate: ((status: TodoStatus) => void) | null
  canCreate: boolean
  className?: string
}) {
  const { t, statusLabel } = useTodoLabels()
  const [dragOver, setDragOver] = React.useState(false)
  const columnTodos = todos.filter(todo => todo.status === status)

  return (
    <section
      className={cn(
        'flex min-h-0 flex-col rounded-2xl border border-transparent bg-muted/40 p-3',
        dragOver && 'border-primary/60 bg-primary/5',
        className,
      )}
      aria-label={statusLabel(status)}
      data-todo-column={status}
      onDragOver={event => {
        if (!event.dataTransfer.types.includes('text/plain')) return
        event.preventDefault()
        event.dataTransfer.dropEffect = 'move'
        if (!dragOver) setDragOver(true)
      }}
      onDragLeave={event => {
        if (event.currentTarget.contains(event.relatedTarget as Node | null)) return
        setDragOver(false)
      }}
      onDrop={event => {
        event.preventDefault()
        setDragOver(false)
        const todoId = event.dataTransfer.getData('text/plain')
        if (todoId) onMove(todoId, status)
      }}
    >
      <header className="flex shrink-0 items-center gap-2 px-1 pb-2 pt-1">
        <h2 className="text-sm font-medium"><StatusBadge status={status} /></h2>
        <span className="text-xs text-muted-foreground">{columnTodos.length}</span>
        {canCreate && onCreate && (
          <Tooltip>
          <TooltipTrigger render={<Button
            type="button"
            variant="ghost"
            size="icon-sm"
            className="ml-auto size-6"
            aria-label={t('addInColumn', { status: statusLabel(status) })}
            onClick={() => onCreate(status)}
          >
            <Plus className="size-3.5" />
          </Button>} />
          <TooltipContent>{t('addInColumn', { status: statusLabel(status) })}</TooltipContent>
          </Tooltip>
        )}
      </header>

      <ScrollFade
        axis="y"
        className="flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto overscroll-y-contain"
      >
        {columnTodos.length === 0 ? (
          <p className="grid flex-1 place-items-center rounded-md border border-dashed px-2 py-4 text-center text-xs text-muted-foreground">
            {t('emptyColumn')}
          </p>
        ) : (
          columnTodos.map(todo => (
            <TodoCard
              key={todo.id}
              todo={todo}
              preferences={preferences}
              showAssignee={showAssignee}
              moving={movingId === todo.id}
              onOpen={onOpen}
              onMove={onMove}
              onDeleted={onDeleted}
              currentUserId={currentUserId}
            />
          ))
        )}
      </ScrollFade>
    </section>
  )
}

function useShowAssignee(filters: TodoFilters, currentUserId: string | null) {
  return filters.scope !== 'mine' || currentUserId === null
}

export function TodoBoard({
  todos,
  filters,
  preferences,
  currentUserId,
  movingId,
  onOpen,
  onMove,
  onDeleted,
  onCreateInColumn,
}: TodoViewProps) {
  const display = buildTodoDisplaySet(todos, preferences.showSubtasks)
  const showAssignee = useShowAssignee(filters, currentUserId)

  return (
      <ScrollFade
        axis="x"
        className="flex min-h-0 flex-1 gap-3 overflow-x-auto pb-3"
      >
        {preferences.visibleStatuses.map(status => (
          <TodoColumn
            key={status}
            status={status}
            todos={display.visible}
            preferences={preferences}
            showAssignee={showAssignee}
            movingId={movingId}
            onOpen={onOpen}
            onMove={onMove}
            onDeleted={onDeleted}
            currentUserId={currentUserId}
            onCreate={onCreateInColumn}
            canCreate={onCreateInColumn !== null}
            className="min-w-[240px] flex-1"
          />
        ))}
      </ScrollFade>
  )
}

export function TodoSwimlanes({
  todos,
  filters,
  preferences,
  members,
  projects,
  currentUserId,
  movingId,
  onOpen,
  onMove,
  onDeleted,
}: TodoViewProps) {
  const { t } = useTodoLabels()
  const laneBy = laneGroupForKey(preferences, filters.scope)
  const display = buildTodoDisplaySet(todos, preferences.showSubtasks)
  const lanes = buildLanes(display.visible, laneBy, members, projects)
  const showAssignee = laneBy !== 'assignee' || filters.scope !== 'mine'

  if (lanes.length === 0) {
    return (
      <p className="grid flex-1 place-items-center rounded-lg border border-dashed px-4 text-center text-sm text-muted-foreground">
        {t('emptyColumn')}
      </p>
    )
  }

  return (
    <ScrollFade axis="y" className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto">
      {lanes.map(lane => {
        const label =
          lane.kind === 'status'
            ? t(`status.${String(lane.value)}`)
            : lane.kind === 'project'
              ? lane.value ?? t('noProjectLane')
              : lane.value ?? t('unassigned')
        return (
          <section
            key={lane.key}
            aria-label={label}
            data-todo-lane={lane.key}
            className="flex min-h-60 shrink-0 flex-col"
          >
            <header className="mb-2 flex items-center gap-2">
              <h2 className="text-sm font-semibold">{label}</h2>
              <span className="text-xs text-muted-foreground">{lane.todos.length}</span>
            </header>
            <ScrollFade
              axis="x"
              className="flex flex-1 gap-3 overflow-x-auto pb-3"
            >
              {preferences.visibleStatuses.map(status => (
                <TodoColumn
                  key={status}
                  status={status}
                  todos={lane.todos}
                  preferences={preferences}
                  showAssignee={showAssignee}
                  movingId={movingId}
                  onOpen={onOpen}
                  onMove={onMove}
                  onDeleted={onDeleted}
                  currentUserId={currentUserId}
                  onCreate={null}
                  canCreate={false}
                  className="min-w-[240px] flex-1"
                />
              ))}
            </ScrollFade>
          </section>
        )
      })}
    </ScrollFade>
  )
}

function TodoListRow({
  todo,
  preferences,
  showAssignee,
  onOpen,
}: {
  todo: Todo
  preferences: TodoPreferences
  showAssignee: boolean
  onOpen: (todo: Todo) => void
}) {
  const { t } = useTodoLabels()
  return (
    <div
      role="button"
      tabIndex={0}
      onClick={() => onOpen(todo)}
      onKeyDown={event => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault()
          onOpen(todo)
        }
      }}
      className="flex min-h-10 cursor-pointer items-center gap-3 rounded-md px-4 py-2 text-left outline-none transition hover:bg-muted/40 focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring/60"
      data-todo-id={todo.id}
    >
      {preferences.cardFields.includes('priority') && <PriorityBadge priority={todo.priority} />}
      <div className="min-w-0 flex-1">
        <p className="truncate text-sm">
          {todo.title}
        </p>
        {preferences.cardFields.includes('description') && todo.description && (
          <p className="mt-0.5 line-clamp-1 text-xs text-muted-foreground">
            {todo.description}
          </p>
        )}
      </div>
      <div className="flex min-w-0 max-w-[55%] shrink-0 flex-wrap items-center justify-end gap-x-3 gap-y-1 text-xs text-muted-foreground sm:gap-x-5">
        {preferences.listGroup !== 'status' && (
          <span className="inline-flex items-center rounded bg-muted px-2 py-0.5 font-medium">
            <StatusBadge status={todo.status} />
          </span>
        )}
        {preferences.cardFields.includes('subtasks') && <SubtaskProgress todo={todo} />}
        {preferences.cardFields.includes('project') && todo.project_name && (
          <span className="hidden min-w-0 items-center gap-1.5 rounded bg-muted px-2 py-0.5 text-xs font-medium text-muted-foreground sm:inline-flex">
            <TodoProjectLogo icon={todo.project_icon} />
            <span className="max-w-32 truncate">{todo.project_name}</span>
          </span>
        )}
        {preferences.cardFields.includes('due_date') && todo.due_date && (
          <span className="inline-flex items-center rounded bg-muted/60 px-2 py-0.5 font-medium">
            <DueBadge todo={todo} showIcon />
          </span>
        )}
        {(showAssignee || preferences.cardFields.includes('assignee')) && (
          <TodoAssignee name={todo.assignee_name || t('unassigned')} avatarUrl={todo.assignee_avatar_url} assigned={Boolean(todo.assignee_id)} className="max-w-24" />
        )}
      </div>
    </div>
  )
}

export function TodoList({
  todos,
  filters,
  preferences,
  members,
  projects,
  currentUserId,
  movingId,
  onOpen,
  onMove,
  onDeleted,
}: TodoViewProps) {
  const { t } = useTodoLabels()
  const display = buildTodoDisplaySet(todos, preferences.showSubtasks)
  const groups = groupTodos(display.roots, preferences.listGroup, members, projects)
  const showAssignee = useShowAssignee(filters, currentUserId)
  const [collapsedGroups, setCollapsedGroups] = React.useState<Set<string>>(() => new Set())

  const renderRow = (todo: Todo, depth: number) => (
    <React.Fragment key={todo.id}>
      <div className={cn(depth > 0 && 'pl-8')}>
        <TodoItemMenu todo={todo} moving={movingId === todo.id} onOpen={onOpen} onMove={onMove} onDeleted={onDeleted} currentUserId={currentUserId}>
        <TodoListRow
          todo={todo}
          preferences={preferences}
          showAssignee={showAssignee}
          onOpen={onOpen}
        />
        </TodoItemMenu>
      </div>
      {preferences.showSubtasks &&
        (display.childrenByParent.get(todo.id) ?? []).map(child => renderRow(child, depth + 1))}
    </React.Fragment>
  )

  return (
    <div className="space-y-4">
      {groups.map(group => {
        const label =
          group.kind === 'status'
            ? t(`status.${String(group.value)}`)
            : group.kind === 'assignee'
              ? group.value ?? t('unassigned')
              : group.kind === 'project'
                ? group.value ?? t('noProjectLane')
                : null
        const collapsed = collapsedGroups.has(group.key)
        return (
          <section key={group.key} aria-label={label ?? undefined}>
            {label && (
              <h2>
                <button
                  type="button"
                  aria-expanded={!collapsed}
                  className="flex w-full cursor-pointer items-center gap-2 rounded-lg bg-muted/70 px-4 py-3 text-left text-sm font-semibold hover:bg-muted"
                  onClick={() => setCollapsedGroups(previous => {
                    const next = new Set(previous)
                    if (!next.delete(group.key)) next.add(group.key)
                    return next
                  })}
                >
                  <ChevronDown className={cn('size-4 text-muted-foreground', collapsed && '-rotate-90')} aria-hidden="true" />
                  {group.kind === 'status'
                    ? <StatusBadge status={group.value as TodoStatus} />
                    : label}
                  <span className="text-xs font-normal text-muted-foreground">{group.todos.length}</span>
                </button>
              </h2>
            )}
            {!collapsed && (group.todos.length > 0 ? (
              <div className="py-1">{group.todos.map(todo => renderRow(todo, 0))}</div>
            ) : (
              <p className="py-6 text-center text-sm text-muted-foreground">{t('emptyColumn')}</p>
            ))}
          </section>
        )
      })}
    </div>
  )
}

const SORTABLE_FIELDS: Partial<Record<TodoTableField, TodoSort>> = {
  status: 'status',
  priority: 'priority',
  due_date: 'due_date',
  updated_at: 'updated_at',
}

function SortHeader({
  label,
  sort,
  activeSort,
  direction,
  onSetSort,
}: {
  label: string
  sort: TodoSort
  activeSort: TodoSort
  direction: 'asc' | 'desc'
  onSetSort: (sort: TodoSort) => void
}) {
  const active = activeSort === sort
  const Icon = direction === 'asc' ? ArrowUp : ArrowDown
  return (
    <button
      type="button"
      className="inline-flex cursor-pointer items-center gap-1 text-left hover:text-foreground"
      onClick={() => onSetSort(sort)}
    >
      {label}
      {active && <Icon className="size-3" aria-hidden="true" />}
    </button>
  )
}

export function TodoTable({
  todos,
  preferences,
  filters,
  currentUserId,
  movingId,
  onOpen,
  onMove,
  onDeleted,
  onSetSort,
}: TodoViewProps) {
  const { t, locale } = useTodoLabels()
  const display = buildTodoDisplaySet(todos, preferences.showSubtasks)
  const items = display.roots
  const showAssignee = useShowAssignee(filters, currentUserId)
  const fields: TodoTableField[] =
    showAssignee && !preferences.tableFields.includes('assignee')
      ? [...preferences.tableFields, 'assignee']
      : preferences.tableFields

  return (
    <div className="rounded-lg border bg-card">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>
              <SortHeader
                label={t('fieldTitle')}
                sort="title"
                activeSort={filters.sort}
                direction={filters.direction}
                onSetSort={onSetSort}
              />
            </TableHead>
            {fields.map(field => {
              const sort = SORTABLE_FIELDS[field]
              const label =
                field === 'status'
                  ? t('fieldStatus')
                  : field === 'priority'
                    ? t('fieldPriority')
                    : field === 'assignee'
                      ? t('fieldAssignee')
                      : field === 'project'
                        ? t('fieldProject')
                        : field === 'due_date'
                          ? t('fieldDueDate')
                          : field === 'updated_at'
                            ? t('fieldUpdated')
                            : t('fieldSubtasks')
              return (
                <TableHead key={field} className={field === 'assignee' && !showAssignee ? 'hidden md:table-cell' : undefined}>
                  {sort ? (
                    <SortHeader
                      label={label}
                      sort={sort}
                      activeSort={filters.sort}
                      direction={filters.direction}
                      onSetSort={onSetSort}
                    />
                  ) : (
                    label
                  )}
                </TableHead>
              )
            })}
          </TableRow>
        </TableHeader>
        <TableBody>
          {items.map(todo => {
            const children = display.childrenByParent.get(todo.id) ?? []
            return (
              <React.Fragment key={todo.id}>
                <TodoItemMenu todo={todo} moving={movingId === todo.id} onOpen={onOpen} onMove={onMove} onDeleted={onDeleted} currentUserId={currentUserId} tableRow>
                <TableRow
                  className="cursor-pointer"
                  tabIndex={0}
                  onClick={() => onOpen(todo)}
                  onKeyDown={event => {
                    if (event.key === 'Enter' || event.key === ' ') {
                      event.preventDefault()
                      onOpen(todo)
                    }
                  }}
                  data-todo-id={todo.id}
                >
                  <TableCell className="max-w-72">
                    <span
                      className={cn(
                        'block truncate font-medium',
                        todo.status === 'done' && 'text-muted-foreground line-through',
                      )}
                    >
                      {todo.title}
                    </span>
                  </TableCell>
                  {fields.map(field => (
                    <TableCell
                      key={field}
                      className={cn(
                        'whitespace-nowrap',
                        field === 'assignee' && !showAssignee && 'hidden md:table-cell',
                      )}
                    >
                      {field === 'status' && <span className="inline-flex rounded bg-muted px-2 py-0.5 font-medium"><StatusBadge status={todo.status} /></span>}
                      {field === 'priority' && <PriorityBadge priority={todo.priority} />}
                      {field === 'assignee' &&
                        (todo.assignee_name || t('unassigned'))}
                      {field === 'project' && <span className="inline-flex items-center gap-1.5 rounded bg-muted px-2 py-0.5 text-xs font-medium text-muted-foreground"><TodoProjectLogo icon={todo.project_icon} />{todo.project_name || t('noProject')}</span>}
                      {field === 'due_date' && todo.due_date && <span className="inline-flex rounded bg-muted/60 px-2 py-0.5 font-medium"><DueBadge todo={todo} showIcon /></span>}
                      {field === 'updated_at' && (
                        <span className="text-xs text-muted-foreground">
                          {formatDateTime(todo.updated_at, locale)}
                        </span>
                      )}
                      {field === 'subtasks' && <SubtaskProgress todo={todo} />}
                    </TableCell>
                  ))}
                </TableRow>
                </TodoItemMenu>
                {preferences.showSubtasks &&
                  children.map(child => (
                    <TodoItemMenu key={child.id} todo={child} moving={movingId === child.id} onOpen={onOpen} onMove={onMove} onDeleted={onDeleted} currentUserId={currentUserId} tableRow>
                    <TableRow
                      className="cursor-pointer bg-muted/20"
                      tabIndex={0}
                      onClick={() => onOpen(child)}
                      onKeyDown={event => {
                        if (event.key === 'Enter' || event.key === ' ') {
                          event.preventDefault()
                          onOpen(child)
                        }
                      }}
                      data-todo-id={child.id}
                    >
                      <TableCell className="max-w-72 pl-8">
                        <span className="flex items-center gap-1.5 truncate text-sm">
                          <CircleDashed className="size-3 text-muted-foreground" aria-hidden="true" />
                          {child.title}
                        </span>
                      </TableCell>
                      {fields.map(field => (
                        <TableCell key={field} className="whitespace-nowrap text-xs text-muted-foreground">
                          {field === 'status' && <span className="inline-flex rounded bg-muted px-2 py-0.5 font-medium"><StatusBadge status={child.status} /></span>}
                          {field === 'priority' && <PriorityBadge priority={child.priority} />}
                          {field === 'assignee' && (child.assignee_name || t('unassigned'))}
                          {field === 'project' && <span className="inline-flex items-center gap-1.5 rounded bg-muted px-2 py-0.5 text-xs font-medium text-muted-foreground"><TodoProjectLogo icon={child.project_icon} />{child.project_name || t('noProject')}</span>}
                          {field === 'due_date' && child.due_date && <span className="inline-flex rounded bg-muted/60 px-2 py-0.5 font-medium"><DueBadge todo={child} showIcon /></span>}
                          {field === 'updated_at' && formatDateTime(child.updated_at, locale)}
                          {field === 'subtasks' && null}
                        </TableCell>
                      ))}
                    </TableRow>
                    </TodoItemMenu>
                  ))}
              </React.Fragment>
            )
          })}
        </TableBody>
      </Table>
    </div>
  )
}

export function TodoViewRenderer(props: TodoViewProps) {
  const view = props.preferences.view
  if (view === 'list') return <TodoList {...props} />
  if (view === 'table') return <TodoTable {...props} />
  if (view === 'swimlane') return <TodoSwimlanes {...props} />
  return <TodoBoard {...props} />
}

