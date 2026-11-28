'use client'

import * as React from 'react'
import { useLocale, useTranslations } from 'next-intl'
import { ArrowLeft, Clock, Folder, Plus, Trash2, UserRound } from 'lucide-react'

import {
  TODO_PRIORITIES,
  TODO_STATUSES,
  colslandTodoApi,
  type Todo,
  type TodoPriority,
  type TodoProject,
  type TodoStatus,
  type TodoStatusHistoryEntry,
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
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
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
import { Textarea } from '@/components/ui/textarea'
import { cn } from '@/lib/utils'
import { TodoOptionLabel, TodoStatusDot } from './todo-option-label'
import {
  canEditTodoProject,
  formatDateTime,
  isOwnTodo,
  subtasksOf,
} from '../_lib/todo-utils'

const NO_PROJECT = '__none__'

interface TodoDetailSheetProps {
  open: boolean
  teamId: string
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
  teamId,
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
  const [saving, setSaving] = React.useState(false)
  const [deleting, setDeleting] = React.useState(false)
  const [deleteOpen, setDeleteOpen] = React.useState(false)
  const [subtaskTitle, setSubtaskTitle] = React.useState('')
  const [addingSubtask, setAddingSubtask] = React.useState(false)
  const [history, setHistory] = React.useState<TodoStatusHistoryEntry[] | null>(null)
  const [historyLoading, setHistoryLoading] = React.useState(false)
  const [historyError, setHistoryError] = React.useState(false)
  const historyRequestRef = React.useRef(0)
  const todoId = todo?.id ?? null

  const loadHistory = React.useCallback(async () => {
    if (!open || !todoId) return
    const requestId = ++historyRequestRef.current
    setHistoryLoading(true)
    setHistoryError(false)
    try {
      const entries = await colslandTodoApi.getStatusHistory(teamId, todoId, {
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
  }, [open, teamId, todoId])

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

  React.useEffect(() => {
    if (!todo) return
    setTitle(todo.title)
    setDescription(todo.description ?? '')
    setStatus(todo.status)
    setPriority(todo.priority)
    setDueDate(todo.due_date ? todo.due_date.slice(0, 10) : '')
    setProjectId(todo.project_id ?? NO_PROJECT)
    setSubtaskTitle('')
  }, [todo])

  if (!todo) return null

  const canEdit = todo.can_edit
  const canEditProject = canEditTodoProject(todo, currentUserId)
  const ownTask = isOwnTodo(todo, currentUserId)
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
    projectOptions.push({ id: todo.project_id, name: todo.project_name })
  }

  const dirty =
    canEdit &&
    (title.trim() !== todo.title ||
      description.trim() !== (todo.description ?? '') ||
      status !== todo.status ||
      priority !== todo.priority ||
      dueDate !== (todo.due_date ? todo.due_date.slice(0, 10) : '') ||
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
    if (canEditProject && projectId !== (todo.project_id ?? NO_PROJECT)) {
      patch.project_id = projectId === NO_PROJECT ? null : projectId
    }
    if (Object.keys(patch).length === 0) return

    setSaving(true)
    try {
      const updated = await colslandTodoApi.update(teamId, todo.id, patch)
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
      await colslandTodoApi.remove(teamId, todo.id)
      setDeleteOpen(false)
      onDeleted(todo.id)
    } catch {
      // The API client owns the localized error toast.
    } finally {
      setDeleting(false)
    }
  }

  const addSubtask = async () => {
    const value = subtaskTitle.trim()
    if (!value || isSubtask) return
    setAddingSubtask(true)
    try {
      await colslandTodoApi.create(teamId, {
        title: value,
        parent_id: todo.id,
      })
      setSubtaskTitle('')
      await onRefresh()
    } catch {
      // The API client owns the localized error toast; keep the draft.
    } finally {
      setAddingSubtask(false)
    }
  }

  const startedAt = history?.findLast(entry => entry.status === 'in_progress')?.created_at
  const creator = history?.at(-1)?.previous_status === null ? history.at(-1)?.actor_name : null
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
          className="gap-0 overflow-hidden data-[side=right]:w-full data-[side=right]:sm:max-w-5xl"
          showCloseButton={false}
          data-testid="todo-detail-sheet"
        >
          <SheetHeader className="flex-row items-center gap-3 border-b px-4 py-2">
            <Button variant="ghost" size="icon-sm" onClick={() => onOpenChange(false)} aria-label={t('cancel')}>
              <ArrowLeft className="size-4" aria-hidden="true" />
            </Button>
            <SheetTitle className="flex min-w-0 items-center gap-2 text-sm">
              <Folder className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
              <span className="max-w-[40%] truncate text-muted-foreground">{todo.project_name || t('noProject')}</span>
              <span aria-hidden="true" className="text-muted-foreground">/</span>
              <span className="truncate">{todo.title}</span>
            </SheetTitle>
            <SheetDescription className="sr-only">{t('editTitle')}</SheetDescription>
          </SheetHeader>
          <div className="grid min-h-0 flex-1 grid-cols-1 overflow-y-auto md:grid-cols-[minmax(0,1fr)_18rem] md:grid-rows-[minmax(0,1fr)] md:overflow-hidden">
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
            <Label htmlFor="todo-detail-description" className="sr-only">{t('fieldDescription')}</Label>
            <Textarea
              id="todo-detail-description"
              className="field-sizing-content min-h-24 rounded-md border-transparent bg-transparent px-2 py-1 text-sm leading-relaxed shadow-none hover:bg-muted/30 disabled:opacity-100 dark:bg-transparent"
              value={description}
              onChange={event => setDescription(event.target.value)}
              disabled={!canEdit}
              placeholder={t('descriptionPlaceholder')}
              rows={5}
            />
          </div>

          </div>
          <aside className="min-w-0 space-y-2 border-t px-5 py-5 md:overflow-y-auto md:border-l md:border-t-0">
            <h2 className="mb-3 font-medium">{t('properties')}</h2>
            <div className="grid min-h-8 grid-cols-[5.5rem_minmax(0,1fr)] items-center gap-2 text-muted-foreground">
              <Label htmlFor="todo-detail-status">{t('fieldStatus')}</Label>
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
              <span>{t('fieldAssignee')}</span>
              <span className={propertyValueClass}>
                <UserRound className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                <span className="truncate">{todo.assignee_name || t('unassigned')}</span>
              </span>
            </div>
            {creator && (
              <div className="grid min-h-8 grid-cols-[5.5rem_minmax(0,1fr)] items-center gap-2 text-muted-foreground">
                <span>{t('fieldCreator')}</span>
                <span className={propertyValueClass}>
                  <UserRound className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                  <span className="truncate">{creator}</span>
                </span>
              </div>
            )}

            <div className="grid min-h-8 grid-cols-[5.5rem_minmax(0,1fr)] items-center gap-2 text-muted-foreground">
              <Label htmlFor="todo-detail-priority">{t('fieldPriority')}</Label>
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
              <span>{t('fieldStartedAt')}</span>
              <span className={propertyValueClass}>
                <Clock className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                {startedAt ? (
                  <time className="min-w-0" dateTime={startedAt}>{formatDateTime(startedAt, locale)}</time>
                ) : '—'}
              </span>
            </div>

            <div className="grid min-h-8 grid-cols-[5.5rem_minmax(0,1fr)] items-center gap-2 text-muted-foreground">
              <Label htmlFor="todo-detail-due">{t('fieldDueDate')}</Label>
              <Input
                id="todo-detail-due"
                type="date"
                className={propertyControlClass}
                value={dueDate}
                onChange={event => setDueDate(event.target.value)}
                disabled={!canEdit}
              />
            </div>

            <div className="grid min-h-8 grid-cols-[5.5rem_minmax(0,1fr)] items-center gap-2 text-muted-foreground">
              <Label htmlFor="todo-detail-project">{t('fieldProject')}</Label>
              {canEditProject ? (
                <Select
                  value={projectId}
                  onValueChange={value => setProjectId(value ?? NO_PROJECT)}
                >
                  <SelectTrigger id="todo-detail-project" className={propertyControlClass}>
                    <SelectValue className="min-w-0">
                      <span className="flex min-w-0 items-center gap-2">
                        <Folder className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                        <span className="truncate">
                          {projectId === NO_PROJECT
                            ? t('noProject')
                            : projectOptions.find(project => project.id === projectId)?.name ??
                              todo.project_name ?? t('noProject')}
                        </span>
                      </span>
                    </SelectValue>
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value={NO_PROJECT}>{t('noProject')}</SelectItem>
                    {projectOptions.map(project => (
                      <SelectItem key={project.id} value={project.id}>
                        {project.name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              ) : (
                <div className={propertyValueClass}>
                  <Folder className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                  {todo.project_name || t('noProject')}
                </div>
              )}
              {canEdit && !canEditProject && (
                <p className="col-span-2 text-[11px] text-muted-foreground">
                  {t('projectRestricted')}
                </p>
              )}
            </div>
          <section className="mt-4 space-y-2 border-t pt-3">
            <div className="flex items-center justify-between gap-2">
              <h3 className="text-sm font-medium">{t('subtasks')}</h3>
              {todo.subtask_total > 0 && (
                <Badge variant="outline">
                  {todo.subtask_completed}/{todo.subtask_total}
                </Badge>
              )}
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

            {!isSubtask && canEdit && (currentUserId === null || ownTask) && (
              <form
                className="flex items-center gap-2 pt-1"
                onSubmit={event => {
                  event.preventDefault()
                  void addSubtask()
                }}
              >
                <Input
                  value={subtaskTitle}
                  className="min-w-0 flex-1"
                  onChange={event => setSubtaskTitle(event.target.value)}
                  placeholder={t('subtaskPlaceholder')}
                  aria-label={t('newSubtask')}
                  maxLength={200}
                />
                <Button
                  type="submit"
                  className="shrink-0"
                  size="sm"
                  variant="outline"
                  disabled={!subtaskTitle.trim() || addingSubtask}
                >
                  <Plus className="mr-1 size-3.5" aria-hidden="true" />
                  {t('add')}
                </Button>
              </form>
            )}
            {isSubtask && (
              <p className="text-[11px] text-muted-foreground">{t('subtaskLimitHint')}</p>
            )}
          </section>

          <section className="mt-4 space-y-2 border-t pt-3" data-testid="todo-status-history">
            <h3 className="text-sm font-medium">{t('historyTitle')}</h3>

            {historyLoading || (!historyError && history === null) ? (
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
            )}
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
