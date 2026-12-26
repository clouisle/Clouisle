'use client'

import * as React from 'react'
import { useLocale, useTranslations } from '@/lib/i18n'
import { ChevronDown, Clock, Plus, Trash2, UserRound, X } from 'lucide-react'

import {
  TODO_PRIORITIES,
  TODO_STATUSES,
  colslandTodoApi,
  type Todo,
  type TodoMember,
  type TodoPriority,
  type TodoProject,
  type TodoStatus,
  type TodoStatusHistoryEntry,
  type TodoSubtaskCandidate,
  type TodoUpdateInput,
} from '@/lib/api'
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { SubtaskProgress, TodoPersonAvatar, TodoProjectLogo } from './todo-metadata'
import { todoSheetClass } from './todo-sheet-layout'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import dynamic from '@/lib/dynamic'
import { cn, formatDate, formatDateTime } from '@/lib/utils'
import { TodoOptionLabel, TodoStatusDot } from './todo-option-label'
import { TodoDueDatePicker } from './todo-due-date-picker'
import {
  canEditTodoProject,
  isTodoOwner,
  subtasksOf,
} from '../_lib/todo-utils'

const TodoDescriptionEditor = dynamic(
  () => import('./todo-description-editor').then(module => module.TodoDescriptionEditor),
  { ssr: false },
)

const NO_PROJECT = '__none__'
const NO_ASSIGNEE = '__unassigned__'

interface TodoDetailSheetProps {
  open: boolean
  todo: Todo | null
  todos: Todo[]
  projects: TodoProject[]
  currentUserId: string | null
  onOpenChange: (open: boolean) => void
  onOpenTodo: (todo: Todo) => void
  onUpdated: (todo: Todo) => void
  onDeleted: (todoId: string) => void
  onRefresh: () => Promise<void>
}

export function TodoDetailSheet({
  open,
  todo,
  todos,
  projects,
  currentUserId,
  onOpenChange,
  onOpenTodo,
  onUpdated,
  onDeleted,
  onRefresh,
}: TodoDetailSheetProps) {
  const t = useTranslations('platform.colslandTodo')
  const locale = useLocale()
  const [title, setTitle] = React.useState('')
  const [description, setDescription] = React.useState('')
  const [status, setStatus] = React.useState<TodoStatus>('todo')
  const [priority, setPriority] = React.useState<TodoPriority>('normal')
  const [dueDate, setDueDate] = React.useState('')
  const [projectId, setProjectId] = React.useState<string>(NO_PROJECT)
  const [assigneeId, setAssigneeId] = React.useState<string>(NO_ASSIGNEE)
  const [assignees, setAssignees] = React.useState<TodoMember[] | null>(null)
  const [assigneesLoading, setAssigneesLoading] = React.useState(false)
  const [assigneesError, setAssigneesError] = React.useState(false)
  const assigneeRequestRef = React.useRef(0)
  const [saving, setSaving] = React.useState(false)
  const [deleting, setDeleting] = React.useState(false)
  const [deleteOpen, setDeleteOpen] = React.useState(false)
  const [subtaskPickerOpen, setSubtaskPickerOpen] = React.useState(false)
  const [subtaskQuery, setSubtaskQuery] = React.useState('')
  const [subtaskCandidates, setSubtaskCandidates] = React.useState<TodoSubtaskCandidate[] | null>(null)
  const [subtaskSearching, setSubtaskSearching] = React.useState(false)
  const [subtaskSearchError, setSubtaskSearchError] = React.useState(false)
  const [attachingSubtask, setAttachingSubtask] = React.useState(false)
  const subtaskRequestRef = React.useRef(0)
  const [history, setHistory] = React.useState<TodoStatusHistoryEntry[] | null>(null)
  const [historyLoading, setHistoryLoading] = React.useState(false)
  const [historyError, setHistoryError] = React.useState(false)
  const [propertiesOpen, setPropertiesOpen] = React.useState(true)
  const [historyOpen, setHistoryOpen] = React.useState(true)
  const historyRequestRef = React.useRef(0)
  const todoId = todo?.id ?? null
  const canAssign = Boolean(todo?.can_assign && !todo.parent_id)
  const canAddSubtask = Boolean(
    todo &&
      !todo.parent_id &&
      todo.can_edit &&
      (currentUserId === null || todo.created_by_id === currentUserId),
  )

  const loadAssignees = React.useCallback(async () => {
    if (!open || !todoId || !canAssign) return
    const requestId = ++assigneeRequestRef.current
    setAssigneesLoading(true)
    setAssigneesError(false)
    try {
      const people = await colslandTodoApi.getAssignees(todoId, {
        silent: true,
      })
      if (requestId !== assigneeRequestRef.current) return
      setAssignees(people)
    } catch {
      if (requestId !== assigneeRequestRef.current) return
      setAssignees([])
      setAssigneesError(true)
    } finally {
      if (requestId === assigneeRequestRef.current) setAssigneesLoading(false)
    }
  }, [open, todoId, canAssign])

  React.useEffect(() => {
    if (!open || !todoId || !canAssign) {
      assigneeRequestRef.current += 1
      setAssignees(null)
      setAssigneesLoading(false)
      setAssigneesError(false)
      return
    }
    void loadAssignees()
  }, [open, todoId, canAssign, loadAssignees])

  const loadHistory = React.useCallback(async () => {
    if (!open || !todoId) return
    const requestId = ++historyRequestRef.current
    setHistoryLoading(true)
    setHistoryError(false)
    try {
      const entries = await colslandTodoApi.getStatusHistory(todoId, {
        silent: true,
      })
      if (requestId !== historyRequestRef.current) return
      setHistory(entries)
    } catch {
      if (requestId !== historyRequestRef.current) return
      setHistory([])
      setHistoryError(true)
    } finally {
      if (requestId === historyRequestRef.current) setHistoryLoading(false)
    }
  }, [open, todoId])

  React.useEffect(() => {
    if (!open || !todoId) {
      historyRequestRef.current += 1
      setHistory(null)
      setHistoryLoading(false)
      setHistoryError(false)
      return
    }
    void loadHistory()
  }, [open, todoId, loadHistory])

  const loadSubtaskCandidates = React.useCallback(async () => {
    if (!open || !todoId || !canAddSubtask) return
    const requestId = ++subtaskRequestRef.current
    setSubtaskSearching(true)
    setSubtaskSearchError(false)
    try {
      const candidates = await colslandTodoApi.searchSubtaskCandidates(
        todoId,
        subtaskQuery,
        { silent: true },
      )
      if (requestId !== subtaskRequestRef.current) return
      setSubtaskCandidates(candidates)
    } catch {
      if (requestId !== subtaskRequestRef.current) return
      setSubtaskCandidates([])
      setSubtaskSearchError(true)
    } finally {
      if (requestId === subtaskRequestRef.current) setSubtaskSearching(false)
    }
  }, [open, todoId, canAddSubtask, subtaskQuery])

  React.useEffect(() => {
    if (!subtaskPickerOpen || !canAddSubtask) return
    const timer = setTimeout(() => {
      void loadSubtaskCandidates()
    }, 250)
    return () => clearTimeout(timer)
  }, [subtaskPickerOpen, canAddSubtask, loadSubtaskCandidates])

  React.useEffect(() => {
    if (!open) return
    setPropertiesOpen(true)
    setHistoryOpen(true)
  }, [open, todoId])

  React.useEffect(() => {
    if (!todo) return
    setTitle(todo.title)
    setDescription(todo.description ?? '')
    setStatus(todo.status)
    setPriority(todo.priority)
    setDueDate(todo.due_date ? todo.due_date.slice(0, 10) : '')
    setProjectId(todo.project_id ?? NO_PROJECT)
    setAssigneeId(todo.assignee_id ?? NO_ASSIGNEE)
    setSubtaskPickerOpen(false)
    setSubtaskQuery('')
    setSubtaskCandidates(null)
  }, [todo])

  if (!todo) return null

  const canEdit = todo.can_edit
  const canEditProject = canEditTodoProject(todo, currentUserId)
  const ownTask = isTodoOwner(todo, currentUserId)
  const children = subtasksOf(todos, todo.id)
  const isSubtask = Boolean(todo.parent_id)
  const canDelete =
    todo.can_delete && (currentUserId === null || ownTask || !canEdit)
  const projectOptions = [...projects]
  if (
    todo.project_id &&
    todo.project_name &&
    !projectOptions.some(project => project.id === todo.project_id)
  ) {
    projectOptions.push({ id: todo.project_id, name: todo.project_name, icon: todo.project_icon })
  }
  const selectedProject = projectOptions.find(project => project.id === projectId)
  const assigneeOptions = [...(assignees ?? [])]
  if (
    todo.assignee_id &&
    !assigneeOptions.some(person => person.id === todo.assignee_id)
  ) {
    // Existing assignments may no longer be eligible for new assignment; keep
    // them selectable so opening the sheet never silently clears them.
    assigneeOptions.unshift({
      id: todo.assignee_id,
      name: todo.assignee_name ?? '',
    })
  }
  const selectedAssignee =
    assigneeId === NO_ASSIGNEE
      ? null
      : assigneeOptions.find(person => person.id === assigneeId) ?? {
          id: assigneeId,
          name: todo.assignee_name ?? '',
        }
  const selectedAssigneeName =
    assigneeId === NO_ASSIGNEE
      ? t('unassigned')
      : selectedAssignee?.name || t('unassigned')

  const dirty =
    canEdit &&
    (title.trim() !== todo.title ||
      description.trim() !== (todo.description ?? '') ||
      status !== todo.status ||
      priority !== todo.priority ||
      dueDate !== (todo.due_date ? todo.due_date.slice(0, 10) : '') ||
      (canAssign && assigneeId !== (todo.assignee_id ?? NO_ASSIGNEE)) ||
      (canEditProject && projectId !== (todo.project_id ?? NO_PROJECT)))

  const save = async () => {
    if (!canEdit || !title.trim() || !dirty) return
    const patch: TodoUpdateInput = {}
    if (title.trim() !== todo.title) patch.title = title.trim()
    if (description.trim() !== (todo.description ?? '')) {
      patch.description = description.trim() || null
    }
    if (status !== todo.status) patch.status = status
    if (priority !== todo.priority) patch.priority = priority
    if (dueDate !== (todo.due_date ? todo.due_date.slice(0, 10) : '')) {
      patch.due_date = dueDate || null
    }
    if (canAssign && assigneeId !== (todo.assignee_id ?? NO_ASSIGNEE)) {
      patch.assignee_id = assigneeId === NO_ASSIGNEE ? null : assigneeId
    }
    if (canEditProject && projectId !== (todo.project_id ?? NO_PROJECT)) {
      patch.project_id = projectId === NO_PROJECT ? null : projectId
    }
    if (Object.keys(patch).length === 0) return

    setSaving(true)
    try {
      const updated = await colslandTodoApi.update(todo.id, patch)
      onUpdated(updated)
      if (patch.status) void loadHistory()
    } catch {
      // The API client owns the localized error toast; keep the form open.
    } finally {
      setSaving(false)
    }
  }

  const remove = async () => {
    setDeleting(true)
    try {
      await colslandTodoApi.remove(todo.id)
      setDeleteOpen(false)
      onDeleted(todo.id)
    } catch {
      // The API client owns the localized error toast.
    } finally {
      setDeleting(false)
    }
  }

  const attachSubtask = async (candidateId: string) => {
    setAttachingSubtask(true)
    try {
      await colslandTodoApi.attachSubtask(todo.id, candidateId)
      setSubtaskPickerOpen(false)
      setSubtaskQuery('')
      setSubtaskCandidates(null)
      await onRefresh()
    } catch {
      // The API client owns the localized error toast.
    } finally {
      setAttachingSubtask(false)
    }
  }

  const createdAtLabel = formatDateTime(todo.created_at, locale)
  const createdAtDateLabel = formatDate(todo.created_at, locale)
  const propertyValueClass = 'flex min-h-8 min-w-0 items-center gap-2 border border-transparent px-2.5 text-sm text-foreground'
  const propertyControlClass = 'h-8 w-full border-transparent bg-transparent px-2.5 shadow-none hover:bg-muted/50 dark:bg-transparent'

  const timeline = history?.toReversed()
  if (timeline && (timeline.length === 0 || timeline[0].previous_status !== null)) {
    timeline.unshift({
      id: 'creation',
      previous_status: null,
      status: timeline[0]?.previous_status ?? todo.status,
      actor_name: '',
      created_at: todo.created_at,
    })
  }

  return (
    <>
      <Sheet open={open} onOpenChange={onOpenChange}>
        <SheetContent
          className={todoSheetClass}
          showCloseButton={false}
          data-testid="todo-detail-sheet"
        >
          <SheetHeader className="flex-row items-center gap-3 border-b px-4 py-2">
            <SheetTitle className="flex min-w-0 flex-1 items-center gap-2 text-sm">
              <TodoProjectLogo icon={todo.project_icon} />
              <span className="max-w-[40%] truncate text-muted-foreground">{todo.project_name || t('noProject')}</span>
              <span aria-hidden="true" className="text-muted-foreground">/</span>
              <span className="truncate">{todo.title}</span>
            </SheetTitle>
            <SheetDescription className="sr-only">{t('editTitle')}</SheetDescription>
            <Button variant="ghost" size="icon-sm" onClick={() => onOpenChange(false)} aria-label={t('cancel')}>
              <X className="size-4" aria-hidden="true" />
            </Button>
          </SheetHeader>
          <div className="grid min-h-0 flex-1 grid-cols-1 overflow-y-auto md:grid-cols-[minmax(0,1fr)_20rem] md:grid-rows-[minmax(0,1fr)] md:overflow-hidden">
            <div className="min-w-0 space-y-5 px-5 py-6 md:overflow-y-auto md:px-8 md:py-8">

          {!canEdit && (
            <p className="rounded-md bg-muted px-3 py-2 text-xs text-muted-foreground">
              {t('readOnly')}
            </p>
          )}
          {canEdit && !ownTask && !isSubtask && (
            <p className="rounded-md bg-muted px-3 py-2 text-xs text-muted-foreground">
              {t('adminEditHint')}
            </p>
          )}

          <div className="space-y-1.5">
            <Label htmlFor="todo-detail-title" className="sr-only">{t('fieldTitle')}</Label>
            <Input
              id="todo-detail-title"
              className="h-auto rounded-md border-transparent bg-transparent px-2 py-1 text-xl font-semibold shadow-none hover:bg-muted/30 disabled:opacity-100 md:text-2xl dark:bg-transparent"
              value={title}
              onChange={event => setTitle(event.target.value)}
              disabled={!canEdit}
              maxLength={200}
              data-testid="todo-detail-title"
            />
          </div>

          <div className="space-y-1.5">
            <TodoDescriptionEditor
              key={JSON.stringify([todo.id, todo.description, open])}
              initialMarkdown={todo.description ?? ''}
              editable={canEdit}
              onChange={setDescription}
            />
          </div>

          </div>
          <aside className="min-w-0 space-y-2 border-t px-5 py-5 md:overflow-y-auto md:border-l md:border-t-0">
            <div className="mb-3">
              <button
                type="button"
                className="inline-flex cursor-pointer items-center gap-1 font-medium"
                aria-expanded={propertiesOpen}
                data-testid="todo-properties-toggle"
                onClick={() => setPropertiesOpen(value => !value)}
              >
                {t('properties')}
                <ChevronDown
                  className={cn('size-3.5 text-muted-foreground transition-transform', !propertiesOpen && '-rotate-90')}
                  aria-hidden="true"
                />
              </button>
            </div>
            {propertiesOpen && (
            <>
            <div className="grid min-h-8 grid-cols-[5.5rem_minmax(0,1fr)] items-center gap-2 text-muted-foreground">
              <label htmlFor="todo-detail-status">{t('fieldStatus')}</label>
              <Select
                value={status}
                onValueChange={value => setStatus(value as TodoStatus)}
                disabled={!canEdit}
              >
                <SelectTrigger
                  id="todo-detail-status"
                  className={propertyControlClass}
                  data-testid="todo-detail-status"
                >
                  <SelectValue><TodoOptionLabel value={status}>{t(`status.${status}`)}</TodoOptionLabel></SelectValue>
                </SelectTrigger>
                <SelectContent>
                  {TODO_STATUSES.map(option => (
                    <SelectItem key={option} value={option}>
                      <TodoOptionLabel value={option}>{t(`status.${option}`)}</TodoOptionLabel>
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="grid min-h-8 grid-cols-[5.5rem_minmax(0,1fr)] items-center gap-2 text-muted-foreground">
              {canAssign ? (
                <label htmlFor="todo-detail-assignee">{t('fieldAssignee')}</label>
              ) : (
                <span>{t('fieldAssignee')}</span>
              )}
              {canAssign ? (
                <div className="min-w-0">
                  <Select
                    value={assigneeId}
                    onValueChange={value => setAssigneeId(value ?? NO_ASSIGNEE)}
                    disabled={assigneesLoading}
                  >
                    <SelectTrigger
                      id="todo-detail-assignee"
                      className={propertyControlClass}
                      data-testid="todo-detail-assignee"
                    >
                      <SelectValue>
                        <span className="flex min-w-0 items-center gap-2">
                          {selectedAssignee ? (
                            <TodoPersonAvatar name={selectedAssigneeName} avatarUrl={selectedAssignee.avatar_url} />
                          ) : (
                            <UserRound className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                          )}
                          <span className="truncate">{selectedAssigneeName}</span>
                        </span>
                      </SelectValue>
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value={NO_ASSIGNEE}>{t('unassigned')}</SelectItem>
                      {assigneeOptions.map(person => (
                        <SelectItem key={person.id} value={person.id}>
                          <span className="inline-flex min-w-0 items-center gap-2">
                            <TodoPersonAvatar name={person.name} avatarUrl={person.avatar_url} />
                            <span className="truncate">{person.name || t('unassigned')}</span>
                          </span>
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  {assigneesError && (
                    <p className="px-2.5 text-[11px] text-muted-foreground">
                      {t('assigneesLoadFailed')}{' '}
                      <button
                        type="button"
                        className="underline underline-offset-2 hover:text-foreground"
                        onClick={() => void loadAssignees()}
                      >
                        {t('retry')}
                      </button>
                    </p>
                  )}
                </div>
              ) : (
                <span className={propertyValueClass}>
                  {todo.assignee_id ? (
                    <TodoPersonAvatar name={todo.assignee_name || t('unassigned')} avatarUrl={todo.assignee_avatar_url} />
                  ) : (
                    <UserRound className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                  )}
                  <span className="truncate">{todo.assignee_name || t('unassigned')}</span>
                </span>
              )}
            </div>
            {todo.created_by_name && (
              <div className="grid min-h-8 grid-cols-[5.5rem_minmax(0,1fr)] items-center gap-2 text-muted-foreground">
                <span>{t('fieldCreator')}</span>
                <span className={propertyValueClass}>
                  {todo.created_by_id ? (
                    <TodoPersonAvatar name={todo.created_by_name ?? ''} avatarUrl={todo.created_by_avatar_url} />
                  ) : (
                    <UserRound className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                  )}
                  <span className="truncate">{todo.created_by_name}</span>
                </span>
              </div>
            )}

            <div className="grid min-h-8 grid-cols-[5.5rem_minmax(0,1fr)] items-center gap-2 text-muted-foreground">
              <label htmlFor="todo-detail-priority">{t('fieldPriority')}</label>
              <Select
                value={priority}
                onValueChange={value => setPriority(value as TodoPriority)}
                disabled={!canEdit}
              >
                <SelectTrigger id="todo-detail-priority" className={propertyControlClass}>
                  <SelectValue><TodoOptionLabel value={priority}>{t(`priority.${priority}`)}</TodoOptionLabel></SelectValue>
                </SelectTrigger>
                <SelectContent>
                  {TODO_PRIORITIES.map(option => (
                    <SelectItem key={option} value={option}>
                      <TodoOptionLabel value={option}>{t(`priority.${option}`)}</TodoOptionLabel>
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            <div className="grid min-h-8 grid-cols-[5.5rem_minmax(0,1fr)] items-center gap-2 text-muted-foreground">
              <span>{t('fieldCreatedAt')}</span>
              <span className={propertyValueClass}>
                <Clock className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                <Tooltip>
                  <TooltipTrigger
                    render={
                      <time className="min-w-0 truncate" dateTime={todo.created_at} tabIndex={0}>
                        {createdAtDateLabel}
                      </time>
                    }
                  />
                  <TooltipContent>{createdAtLabel}</TooltipContent>
                </Tooltip>
              </span>
            </div>

            <div className="grid min-h-8 grid-cols-[5.5rem_minmax(0,1fr)] items-center gap-2 text-muted-foreground">
              <label htmlFor="todo-detail-due">{t('fieldDueDate')}</label>
              <TodoDueDatePicker id="todo-detail-due" className={propertyControlClass}
                value={dueDate} onChange={setDueDate} disabled={!canEdit} />
            </div>

            <div className="grid min-h-8 grid-cols-[5.5rem_minmax(0,1fr)] items-center gap-2 text-muted-foreground">
              <label htmlFor={canEditProject ? 'todo-detail-project' : undefined}>{t('fieldProject')}</label>
              {canEditProject ? (
                <Select
                  value={projectId}
                  onValueChange={value => setProjectId(value ?? NO_PROJECT)}
                >
                  <SelectTrigger id="todo-detail-project" className={propertyControlClass}>
                    <SelectValue className="min-w-0">
                      <span className="flex min-w-0 items-center gap-2">
                        <TodoProjectLogo icon={selectedProject?.icon} />
                        <span className="truncate">{selectedProject?.name ?? t('noProject')}</span>
                      </span>
                    </SelectValue>
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value={NO_PROJECT}>{t('noProject')}</SelectItem>
                    {projectOptions.map(project => (
                      <SelectItem key={project.id} value={project.id}>
                        <span className="inline-flex min-w-0 items-center gap-2">
                          <TodoProjectLogo icon={project.icon} />
                          <span className="truncate">{project.name}</span>
                          {project.team_name && (
                            <span className="truncate text-xs text-muted-foreground">
                              {project.team_name}
                            </span>
                          )}
                        </span>
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              ) : (
                <div className={propertyValueClass}>
                  <TodoProjectLogo icon={todo.project_icon} />
                  {todo.project_name || t('noProject')}
                </div>
              )}
              {canEdit && !canEditProject && (
                <p className="col-span-2 text-[11px] text-muted-foreground">
                  {t('projectRestricted')}
                </p>
              )}
            </div>
          </>
          )}
          <section className="mt-4 space-y-2 border-t pt-3">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-1">
                <h3 className="text-sm font-medium">{t('subtasks')}</h3>
                {canAddSubtask && (
                  <Popover
                    open={subtaskPickerOpen}
                    onOpenChange={next => {
                      setSubtaskPickerOpen(next)
                      if (!next) {
                        setSubtaskQuery('')
                        setSubtaskCandidates(null)
                      }
                    }}
                  >
                    <Tooltip>
                      <TooltipTrigger
                        render={
                          <span className={attachingSubtask ? 'inline-flex cursor-not-allowed' : 'inline-flex'}>
                            <PopoverTrigger
                              render={
                                <Button
                                  type="button"
                                  size="icon-sm"
                                  variant="ghost"
                                  className="size-6"
                                  aria-label={t('newSubtask')}
                                  disabled={attachingSubtask}
                                />
                              }
                            >
                              <Plus className="size-3.5" aria-hidden="true" />
                            </PopoverTrigger>
                          </span>
                        }
                      />
                      <TooltipContent>{t('newSubtask')}</TooltipContent>
                    </Tooltip>
                    <PopoverContent align="start" className="w-80 max-w-[calc(100vw-2rem)] p-0">
                      <div className="border-b p-2">
                        <Input
                          autoFocus
                          value={subtaskQuery}
                          onChange={event => setSubtaskQuery(event.target.value)}
                          placeholder={t('subtaskSearchPlaceholder')}
                          aria-label={t('subtaskSearchPlaceholder')}
                        />
                      </div>
                      <div className="max-h-64 overflow-y-auto p-1">
                        {subtaskSearching || (!subtaskSearchError && subtaskCandidates === null) ? (
                          <p className="px-2 py-3 text-xs text-muted-foreground" role="status">
                            {t('historyLoading')}
                          </p>
                        ) : subtaskSearchError ? (
                          <div className="space-y-2 px-2 py-3">
                            <p className="text-xs text-muted-foreground">{t('subtaskSearchFailed')}</p>
                            <Button type="button" size="sm" variant="outline" onClick={() => void loadSubtaskCandidates()}>
                              {t('retry')}
                            </Button>
                          </div>
                        ) : !subtaskCandidates || subtaskCandidates.length === 0 ? (
                          <p className="px-2 py-3 text-xs text-muted-foreground">{t('subtaskNoMatches')}</p>
                        ) : (
                          subtaskCandidates.map(candidate => (
                            <button
                              key={candidate.id}
                              type="button"
                              className="flex w-full items-center gap-2 rounded-sm px-2 py-1.5 text-left text-sm hover:bg-muted/60 disabled:opacity-50"
                              disabled={attachingSubtask}
                              onClick={() => void attachSubtask(candidate.id)}
                            >
                              <TodoStatusDot status={candidate.status} className="size-2 shrink-0" />
                              <span className="min-w-0 flex-1 truncate">{candidate.title}</span>
                              <span className="shrink-0 text-xs text-muted-foreground">
                                {t(`status.${candidate.status}`)}
                              </span>
                            </button>
                          ))
                        )}
                      </div>
                    </PopoverContent>
                  </Popover>
                )}
              </div>
              <SubtaskProgress todo={todo} />
            </div>

            {children.length === 0 ? (
              <p className="text-xs text-muted-foreground">
                {todo.subtask_total > 0
                  ? t('subtasksPartiallyHidden')
                  : t('noSubtasks')}
              </p>
            ) : (
              <ul className="space-y-1">
                {children.map(child => (
                  <li key={child.id}>
                    <button
                      type="button"
                      className="flex w-full items-center gap-2 rounded-sm px-1 py-1 text-left text-sm hover:bg-muted/60"
                      onClick={() => onOpenTodo(child)}
                    >
                      <span
                        className={cn(
                          'size-1.5 shrink-0 rounded-full',
                          child.status === 'done' ? 'bg-emerald-500' : 'bg-neutral-400',
                        )}
                        aria-hidden="true"
                      />
                      <span
                        className={cn(
                          'min-w-0 flex-1 truncate',
                          child.status === 'done' && 'text-muted-foreground line-through',
                        )}
                      >
                        {child.title}
                      </span>
                      <span className="shrink-0 text-xs text-muted-foreground">
                        {t(`status.${child.status}`)}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            )}

            {children.length > 0 && children.length < todo.subtask_total && (
              <p className="text-[11px] text-muted-foreground">
                {t('subtasksPartiallyHidden')}
              </p>
            )}

            {isSubtask && (
              <p className="text-[11px] text-muted-foreground">{t('subtaskLimitHint')}</p>
            )}
          </section>

          <section className="mt-4 space-y-2 border-t pt-3" data-testid="todo-status-history">
            <h3 className="text-sm font-medium">
              <button
                type="button"
                className="inline-flex cursor-pointer items-center gap-1 font-medium"
                aria-expanded={historyOpen}
                data-testid="todo-history-toggle"
                onClick={() => setHistoryOpen(value => !value)}
              >
                {t('historyTitle')}
                <ChevronDown
                  className={cn('size-3.5 text-muted-foreground transition-transform', !historyOpen && '-rotate-90')}
                  aria-hidden="true"
                />
              </button>
            </h3>

            {historyOpen && (historyLoading || (!historyError && history === null) ? (
              <p className="text-xs text-muted-foreground" role="status">
                {t('historyLoading')}
              </p>
            ) : historyError ? (
              <div className="space-y-2">
                <p className="text-xs text-muted-foreground">
                  {t('historyLoadFailed')}
                </p>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  onClick={() => void loadHistory()}
                >
                  {t('retry')}
                </Button>
              </div>
            ) : (
              <ol>
                {timeline?.map(entry => (
                  <li
                    key={entry.id}
                    className="relative flex flex-wrap items-baseline justify-between gap-x-2 gap-y-0.5 pb-4 pl-5 last:pb-0 before:absolute before:top-2 before:-bottom-2 before:left-[3px] before:w-px before:bg-border last:before:hidden"
                    data-testid="todo-status-history-item"
                  >
                    <TodoStatusDot status={entry.status} className="absolute top-1.5 left-0 size-[7px]" />
                    <TodoOptionLabel value={entry.status}>{t(`status.${entry.status}`)}</TodoOptionLabel>
                    <time className="text-xs text-muted-foreground" dateTime={entry.created_at}>
                      {formatDateTime(entry.created_at, locale)}
                    </time>
                  </li>
                ))}
              </ol>
            ))}
          </section>
          </aside>
          </div>
          <footer className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-t bg-background px-4 py-3">
            <div className="flex items-center gap-2">
              {canDelete && (
                <Button
                  type="button"
                  variant="ghost"
                  className="text-destructive hover:text-destructive"
                  onClick={() => setDeleteOpen(true)}
                  data-testid="todo-detail-delete"
                >
                  <Trash2 className="mr-1.5 size-4" aria-hidden="true" />
                  {t('delete')}
                </Button>
              )}
            </div>
            <div className="flex items-center gap-2">
              <Button
                type="button"
                variant="outline"
                onClick={() => onOpenChange(false)}
              >
                {t('cancel')}
              </Button>
              <Button
                type="button"
                onClick={() => void save()}
                disabled={!dirty || saving || !title.trim()}
                data-testid="todo-detail-save"
              >
                {saving ? t('saving') : t('save')}
              </Button>
            </div>
          </footer>
        </SheetContent>
      </Sheet>

      <AlertDialog open={deleteOpen} onOpenChange={setDeleteOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t('deleteTitle')}</AlertDialogTitle>
            <AlertDialogDescription>
              {isSubtask ? t('deleteSubtaskDescription') : t('deleteDescription')}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={deleting}>{t('cancel')}</AlertDialogCancel>
            <AlertDialogAction
              variant="destructive"
              disabled={deleting}
              onClick={event => {
                event.preventDefault()
                void remove()
              }}
            >
              {deleting ? t('deleting') : t('delete')}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  )
}
