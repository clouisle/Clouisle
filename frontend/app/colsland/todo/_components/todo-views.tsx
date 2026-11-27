'use client'

import * as React from 'react'
import { useFormatter, useLocale, useNow, useTranslations } from 'next-intl'
import {
  ArrowDown,
  ArrowUp,
  Check,
  ChevronRight,
  CircleDashed,
  CornerDownRight,
  Folder,
  Plus,
} from 'lucide-react'

import type {
  Todo,
  TodoMember,
  TodoPriority,
  TodoProject,
  TodoSort,
  TodoStatus,
} from '@/lib/api'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { cn } from '@/lib/utils'
import {
  buildLanes,
  buildTodoDisplaySet,
  dueState,
  formatDateTime,
  formatDueDate,
  groupTodos,
  laneGroupForKey,
  type TodoFilters,
  type TodoPreferences,
  type TodoTableField,
} from '../_lib/todo-utils'

const STATUS_DOT: Record<TodoStatus, string> = {
  backlog: 'bg-neutral-400',
  todo: 'bg-sky-500',
  in_progress: 'bg-blue-600',
  blocked: 'bg-amber-500',
  done: 'bg-emerald-500',
  cancelled: 'bg-neutral-300',
}

const PRIORITY_CLASS: Record<TodoPriority, string> = {
  urgent: 'border-transparent bg-destructive/10 text-destructive',
  high: 'border-transparent bg-amber-500/10 text-amber-700 dark:text-amber-400',
  normal: 'border-transparent bg-muted text-muted-foreground',
  low: 'border-transparent bg-muted/60 text-muted-foreground',
}

const PRIORITY_SCALE: Record<TodoPriority, { level: number; color: string }> = {
  low: { level: 1, color: 'text-sky-500' },
  normal: { level: 2, color: 'text-amber-500' },
  high: { level: 3, color: 'text-amber-600 dark:text-amber-400' },
  urgent: { level: 3, color: 'text-destructive' },
}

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
  return (
    <span className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
      <span className={cn('size-2 rounded-full', STATUS_DOT[status])} aria-hidden="true" />
      {statusLabel(status)}
    </span>
  )
}

function PriorityBadge({ priority }: { priority: TodoPriority }) {
  const { priorityLabel } = useTodoLabels()
  return (
    <Badge variant="outline" className={cn('h-5 px-1.5 text-[11px]', PRIORITY_CLASS[priority])}>
      {priorityLabel(priority)}
    </Badge>
  )
}

function DueBadge({ todo }: { todo: Todo }) {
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
    <span className={cn('inline-flex items-center gap-1 text-xs', tone)}>
      {due.state === 'overdue' ? t('overdue') : due.formatted}
    </span>
  )
}

function SubtaskProgress({ todo }: { todo: Todo }) {
  const { t } = useTodoLabels()
  if (todo.subtask_total <= 0) return null
  const percent = Math.round((todo.subtask_completed / todo.subtask_total) * 100)
  return (
    <span className="flex min-w-0 items-center gap-1.5 text-xs text-muted-foreground">
      <span
        className="relative h-1 w-10 overflow-hidden rounded-full bg-muted"
        role="progressbar"
        aria-valuenow={percent}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-label={t('subtaskProgress', {
          completed: todo.subtask_completed,
          total: todo.subtask_total,
        })}
      >
        <span
          className="absolute inset-y-0 left-0 rounded-full bg-emerald-500"
          style={{ width: `${percent}%` }}
        />
      </span>
      <span className="whitespace-nowrap">
        {todo.subtask_completed}/{todo.subtask_total}
      </span>
    </span>
  )
}

function TodoCard({
  todo,
  preferences,
  showAssignee,
  moving,
  onOpen,
}: {
  todo: Todo
  preferences: TodoPreferences
  showAssignee: boolean
  moving: boolean
  onOpen: (todo: Todo) => void
}) {
  const { t } = useTodoLabels()
  const [dragging, setDragging] = React.useState(false)
  const draggable = todo.can_edit
  const format = useFormatter()
  const now = useNow()
  const fields = preferences.cardFields
  const showOwner = showAssignee || fields.includes('assignee')
  const assignee = todo.assignee_name || t('unassigned')
  const updatedAt = new Date(todo.updated_at)
  const relativeUpdate = format.relativeTime(updatedAt, now)
  const showProject = fields.includes('project') && Boolean(todo.project_name)
  const showDueDate = fields.includes('due_date') && Boolean(todo.due_date)
  const showProgress = fields.includes('subtasks') && todo.subtask_total > 0

  return (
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
        'cursor-pointer space-y-2 rounded-lg border-[0.5px] bg-card px-2.5 py-3 text-left shadow-sm outline-none transition',
        'hover:border-foreground/20 focus-visible:ring-[3px] focus-visible:ring-ring/50',
        dragging && 'opacity-40',
        moving && 'animate-pulse',
        !todo.can_edit && 'cursor-default',
      )}
      title={todo.can_edit ? t('dragHint') : t('dragDisabled')}
    >
      {fields.includes('priority') && (
        <div className="flex min-h-5 items-center gap-1.5 text-xs text-muted-foreground">
          <svg
            viewBox="0 0 16 16"
            fill="currentColor"
            className={cn('size-3.5 shrink-0', PRIORITY_SCALE[todo.priority].color)}
            aria-hidden="true"
          >
            {[6, 9, 12].map((height, index) => (
              <rect
                key={height}
                x={2 + index * 4.25}
                y={14 - height}
                width={3.5}
                height={height}
                rx={1}
                opacity={index < PRIORITY_SCALE[todo.priority].level ? 1 : 0.35}
              />
            ))}
          </svg>
          {t(`priority.${todo.priority}`)}
        </div>
      )}
      <h3 className="flex min-w-0 items-start gap-1.5 text-base font-semibold leading-snug">
        {todo.parent_id && (
          <CornerDownRight
            className="mt-0.5 size-3.5 shrink-0 text-muted-foreground"
            aria-hidden="true"
          />
        )}
        <span className="min-w-0 flex-1 wrap-break-word">{todo.title}</span>
      </h3>

      {fields.includes('description') && todo.description && (
        <p className="line-clamp-2 text-xs text-muted-foreground">{todo.description}</p>
      )}
      {(showProject || showDueDate || showProgress) && (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          {showProject && (
            <span className="inline-flex max-w-full items-center gap-1.5 rounded-full bg-muted px-2 py-0.5 text-xs text-muted-foreground">
              <Folder className="size-3.5 shrink-0" aria-hidden="true" />
              <span className="truncate">{todo.project_name}</span>
            </span>
          )}
          {showDueDate && <DueBadge todo={todo} />}
          {showProgress && <SubtaskProgress todo={todo} />}
        </div>
      )}
      <footer className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1 text-xs">
        {showOwner && (
          <span className="inline-flex min-w-0 items-center gap-1.5">
            <span className="grid size-6 shrink-0 place-items-center rounded-full bg-muted font-medium" aria-hidden="true">
              {assignee.slice(0, assignee.codePointAt(0)! > 0xffff ? 2 : 1).toLocaleUpperCase()}
            </span>
            <span className="truncate">{assignee}</span>
          </span>
        )}
        <time className="ml-auto whitespace-nowrap text-muted-foreground" dateTime={todo.updated_at} title={format.dateTime(updatedAt, { dateStyle: 'medium', timeStyle: 'short' })}>
          {t('fieldUpdated')} · {relativeUpdate}
        </time>
      </footer>
    </article>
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
        'flex min-h-40 flex-col rounded-2xl border border-transparent bg-muted/40 p-3',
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
      <header className="flex items-center gap-2 px-1 pb-2 pt-1">
        {status === 'done' ? (
          <span className="grid size-4 place-items-center rounded-full bg-blue-600 text-white" aria-hidden="true">
            <Check className="size-3" strokeWidth={3} />
          </span>
        ) : (
          <span className={cn('size-2 rounded-full', STATUS_DOT[status])} aria-hidden="true" />
        )}
        <h2 className="text-sm font-medium">{statusLabel(status)}</h2>
        <span className="text-xs text-muted-foreground">{columnTodos.length}</span>
        {canCreate && onCreate && (
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            className="ml-auto size-6"
            aria-label={t('addInColumn', { status: statusLabel(status) })}
            title={t('addInColumn', { status: statusLabel(status) })}
            onClick={() => onCreate(status)}
          >
            <Plus className="size-3.5" />
          </Button>
        )}
      </header>

      <div className="flex flex-1 flex-col gap-2">
        {columnTodos.length === 0 ? (
          <p className="rounded-md border border-dashed px-2 py-4 text-center text-xs text-muted-foreground">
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
            />
          ))
        )}
      </div>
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
  onCreateInColumn,
}: TodoViewProps) {
  const display = buildTodoDisplaySet(todos, preferences.showSubtasks)
  const showAssignee = useShowAssignee(filters, currentUserId)

  return (
    <div className="space-y-2">
      <div className="flex snap-x gap-3 overflow-x-auto pb-3">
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
            onCreate={onCreateInColumn}
            canCreate={onCreateInColumn !== null}
            className="w-[280px] shrink-0 snap-start"
          />
        ))}
      </div>
    </div>
  )
}

export function TodoSwimlanes({
  todos,
  filters,
  preferences,
  members,
  projects,
  movingId,
  onOpen,
  onMove,
}: TodoViewProps) {
  const { t } = useTodoLabels()
  const laneBy = laneGroupForKey(preferences, filters.scope)
  const display = buildTodoDisplaySet(todos, preferences.showSubtasks)
  const lanes = buildLanes(display.visible, laneBy, members, projects)
  const showAssignee = laneBy !== 'assignee' || filters.scope !== 'mine'

  if (lanes.length === 0) {
    return (
      <p className="rounded-lg border border-dashed px-4 py-10 text-center text-sm text-muted-foreground">
        {t('emptyColumn')}
      </p>
    )
  }

  return (
    <div className="space-y-4">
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
          >
            <header className="mb-2 flex items-center gap-2">
              <h2 className="text-sm font-semibold">{label}</h2>
              <span className="text-xs text-muted-foreground">{lane.todos.length}</span>
            </header>
            <div className="flex gap-3 overflow-x-auto pb-3">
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
                  onCreate={null}
                  canCreate={false}
                  className="w-[260px] shrink-0"
                />
              ))}
            </div>
          </section>
        )
      })}
    </div>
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
      className="flex cursor-pointer items-center gap-3 border-b px-3 py-2.5 text-left outline-none transition last:border-b-0 hover:bg-muted/40 focus-visible:bg-muted/40 focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring/60"
      data-todo-id={todo.id}
    >
      <span
        className={cn('size-2 shrink-0 rounded-full', STATUS_DOT[todo.status])}
        aria-hidden="true"
      />
      <div className="min-w-0 flex-1">
        <p className={cn('truncate text-sm', todo.status === 'done' && 'text-muted-foreground line-through')}>
          {todo.title}
        </p>
        {preferences.cardFields.includes('description') && todo.description && (
          <p className="mt-0.5 line-clamp-1 text-xs text-muted-foreground">
            {todo.description}
          </p>
        )}
      </div>
      <div className="flex shrink-0 items-center gap-2">
        {preferences.listGroup === 'none' && <StatusBadge status={todo.status} />}
        {preferences.cardFields.includes('priority') && (
          <PriorityBadge priority={todo.priority} />
        )}
        {preferences.cardFields.includes('subtasks') && <SubtaskProgress todo={todo} />}
        {preferences.cardFields.includes('due_date') && <DueBadge todo={todo} />}
        {(showAssignee || preferences.cardFields.includes('assignee')) && (
          <span className="max-w-24 truncate text-xs text-muted-foreground">
            {todo.assignee_name || t('unassigned')}
          </span>
        )}
        {preferences.cardFields.includes('project') && todo.project_name && (
          <span className="hidden max-w-28 truncate text-xs text-muted-foreground md:inline">
            {todo.project_name}
          </span>
        )}
        <ChevronRight className="size-4 text-muted-foreground" aria-hidden="true" />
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
  onOpen,
}: TodoViewProps) {
  const { t } = useTodoLabels()
  const display = buildTodoDisplaySet(todos, preferences.showSubtasks)
  const groups = groupTodos(display.roots, preferences.listGroup, members, projects)
  const showAssignee = useShowAssignee(filters, currentUserId)

  const renderRow = (todo: Todo, depth: number) => (
    <React.Fragment key={todo.id}>
      <div className={cn(depth > 0 && 'pl-8')}>
        <TodoListRow
          todo={todo}
          preferences={preferences}
          showAssignee={showAssignee}
          onOpen={onOpen}
        />
      </div>
      {preferences.showSubtasks &&
        (display.childrenByParent.get(todo.id) ?? []).map(child => renderRow(child, depth + 1))}
    </React.Fragment>
  )

  return (
    <div className="space-y-4">
      {groups
        .filter(group => group.kind === 'none' || group.todos.length > 0)
        .map(group => {
        const label =
          group.kind === 'status'
            ? t(`status.${String(group.value)}`)
            : group.kind === 'assignee'
              ? group.value ?? t('unassigned')
              : group.kind === 'project'
                ? group.value ?? t('noProjectLane')
                : null
        return (
          <section key={group.key} aria-label={label ?? undefined}>
            {label && (
              <header className="mb-1 flex items-center gap-2 px-1">
                <h2 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                  {label}
                </h2>
                <span className="text-xs text-muted-foreground">{group.todos.length}</span>
              </header>
            )}
            <div className="overflow-hidden rounded-lg border bg-card">
              {group.todos.map(todo => renderRow(todo, 0))}
            </div>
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
      className="inline-flex items-center gap-1 text-left hover:text-foreground"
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
  onOpen,
  onSetSort,
}: TodoViewProps) {
  const { t, locale, statusLabel } = useTodoLabels()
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
                      {field === 'status' && <StatusBadge status={todo.status} />}
                      {field === 'priority' && <PriorityBadge priority={todo.priority} />}
                      {field === 'assignee' &&
                        (todo.assignee_name || t('unassigned'))}
                      {field === 'project' &&
                        (todo.project_name || t('noProject'))}
                      {field === 'due_date' && <DueBadge todo={todo} />}
                      {field === 'updated_at' && (
                        <span className="text-xs text-muted-foreground">
                          {formatDateTime(todo.updated_at, locale)}
                        </span>
                      )}
                      {field === 'subtasks' && <SubtaskProgress todo={todo} />}
                    </TableCell>
                  ))}
                </TableRow>
                {preferences.showSubtasks &&
                  children.map(child => (
                    <TableRow
                      key={child.id}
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
                          {field === 'status' && statusLabel(child.status)}
                          {field === 'priority' && <PriorityBadge priority={child.priority} />}
                          {field === 'assignee' && (child.assignee_name || t('unassigned'))}
                          {field === 'project' && (child.project_name || t('noProject'))}
                          {field === 'due_date' && <DueBadge todo={child} />}
                          {field === 'updated_at' && formatDateTime(child.updated_at, locale)}
                          {field === 'subtasks' && null}
                        </TableCell>
                      ))}
                    </TableRow>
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

