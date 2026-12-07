'use client'

import * as React from 'react'
import dynamic from '@/lib/dynamic'
import { useTranslations } from '@/lib/i18n'
import { UserRound, X } from 'lucide-react'

import {
  TODO_PRIORITIES,
  TODO_STATUSES,
  colslandTodoApi,
  type Todo,
  type TodoMember,
  type TodoPriority,
  type TodoProject,
  type TodoStatus,
} from '@/lib/api'
import { Button } from '@/components/ui/button'
import {
  Sheet,
  SheetContent,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { todoSheetClass, todoSheetBodyClass } from './todo-sheet-layout'
import { TodoOptionLabel } from './todo-option-label'
import { TodoDueDatePicker } from './todo-due-date-picker'
import { TodoProjectLogo, TodoPersonAvatar } from './todo-metadata'

const TodoDescriptionEditor = dynamic(
  () => import('./todo-description-editor').then(module => module.TodoDescriptionEditor),
  { ssr: false },
)

const NO_PROJECT = '__none__'
const NO_ASSIGNEE = '__unassigned__'

interface TodoCreateDialogProps {
  open: boolean
  defaultStatus: TodoStatus
  projects: TodoProject[]
  onOpenChange: (open: boolean) => void
  onCreated: (todo: Todo) => void | Promise<void>
}

export function TodoCreateDialog({
  open,
  defaultStatus,
  projects,
  onOpenChange,
  onCreated,
}: TodoCreateDialogProps) {
  const t = useTranslations('platform.colslandTodo')
  const [title, setTitle] = React.useState('')
  const [description, setDescription] = React.useState('')
  const [status, setStatus] = React.useState<TodoStatus>(defaultStatus)
  const [priority, setPriority] = React.useState<TodoPriority>('none')
  const [dueDate, setDueDate] = React.useState('')
  const [projectId, setProjectId] = React.useState<string>(NO_PROJECT)
  const [assigneeId, setAssigneeId] = React.useState<string>(NO_ASSIGNEE)
  const [assignees, setAssignees] = React.useState<TodoMember[] | null>(null)
  const [assigneesLoading, setAssigneesLoading] = React.useState(false)
  const [assigneesError, setAssigneesError] = React.useState(false)
  const assigneeRequestRef = React.useRef(0)
  const [creating, setCreating] = React.useState(false)
  const assigneeProjectId = projectId === NO_PROJECT ? null : projectId

  const loadAssignees = React.useCallback(async () => {
    if (!open) return
    const requestId = ++assigneeRequestRef.current
    setAssigneesLoading(true)
    setAssigneesError(false)
    try {
      const people = await colslandTodoApi.getAssigneesForProject(
        assigneeProjectId,
        { silent: true },
      )
      if (requestId !== assigneeRequestRef.current) return
      setAssignees(people)
    } catch {
      if (requestId !== assigneeRequestRef.current) return
      setAssignees([])
      setAssigneesError(true)
    } finally {
      if (requestId === assigneeRequestRef.current) setAssigneesLoading(false)
    }
  }, [open, assigneeProjectId])

  React.useEffect(() => {
    if (!open) {
      assigneeRequestRef.current += 1
      setAssignees(null)
      setAssigneesLoading(false)
      setAssigneesError(false)
      return
    }
    void loadAssignees()
  }, [open, loadAssignees])

  React.useEffect(() => {
    if (!open) return
    setTitle('')
    setDescription('')
    setStatus(defaultStatus)
    setPriority('none')
    setDueDate('')
    setProjectId(NO_PROJECT)
    setAssigneeId(NO_ASSIGNEE)
  }, [open, defaultStatus])

  const create = async () => {
    if (!title.trim()) return
    setCreating(true)
    try {
      const todo = await colslandTodoApi.create({
        title: title.trim(),
        description: description.trim() || null,
        status,
        priority,
        due_date: dueDate || null,
        project_id: projectId === NO_PROJECT ? null : projectId,
        assignee_id: assigneeId === NO_ASSIGNEE ? null : assigneeId,
      })
      onOpenChange(false)
      await onCreated(todo)
    } catch {
      // The API client owns the localized error toast; keep the dialog open.
    } finally {
      setCreating(false)
    }
  }

  const selectedProject = projects.find(project => project.id === projectId)
  const assigneeOptions = assignees ?? []
  const selectedAssignee =
    assigneeId === NO_ASSIGNEE
      ? null
      : assigneeOptions.find(person => person.id === assigneeId) ?? null
  const selectedAssigneeName = selectedAssignee?.name || t('unassigned')

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent className={todoSheetClass} showCloseButton={false}>
        <SheetHeader className="flex shrink-0 flex-row items-center gap-2 border-b px-4 py-2">
          <SheetTitle className="flex-1">{t('createTitle')}</SheetTitle>
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            aria-label={t('cancel')}
            onClick={() => onOpenChange(false)}
          >
            <X className="size-4" aria-hidden="true" />
          </Button>
        </SheetHeader>
        <form
          className="flex min-h-0 flex-1 flex-col"
          onSubmit={event => {
            event.preventDefault()
            void create()
          }}
        >
          <div className={todoSheetBodyClass}>
            <div className="min-w-0 space-y-5 px-5 py-6 md:overflow-y-auto md:px-8 md:py-8">
          <div className="space-y-1.5">
            <Label htmlFor="todo-create-title" className="sr-only">{t('fieldTitle')}</Label>
            <Input
              id="todo-create-title"
              className="h-auto rounded-md border-transparent bg-transparent px-2 py-1 text-xl font-semibold shadow-none hover:bg-muted/30 md:text-2xl dark:bg-transparent"
              value={title}
              onChange={event => setTitle(event.target.value)}
              placeholder={t('titlePlaceholder')}
              autoFocus
              maxLength={200}
              required
            />
          </div>

              {open && <TodoDescriptionEditor initialMarkdown="" editable onChange={setDescription} />}
            </div>
            <aside className="min-w-0 space-y-3 border-t px-5 py-5 md:overflow-y-auto md:border-l md:border-t-0">
              <h2 className="mb-3 text-sm font-medium">{t('properties')}</h2>
            <div className="space-y-1.5">
              <Label htmlFor="todo-create-status">{t('fieldStatus')}</Label>
              <Select value={status} onValueChange={value => setStatus(value as TodoStatus)}>
                <SelectTrigger id="todo-create-status" className="w-full">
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

            <div className="space-y-1.5">
              <Label htmlFor="todo-create-priority">{t('fieldPriority')}</Label>
              <Select
                value={priority}
                onValueChange={value => setPriority(value as TodoPriority)}
              >
                <SelectTrigger id="todo-create-priority" className="w-full">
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

            <div className="space-y-1.5">
              <Label htmlFor="todo-create-due">{t('fieldDueDate')}</Label>
              <TodoDueDatePicker id="todo-create-due" value={dueDate} onChange={setDueDate} />
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="todo-create-project">{t('fieldProject')}</Label>
              <Select
                value={projectId}
                onValueChange={value => {
                  const next = value ?? NO_PROJECT
                  if (next === projectId) return
                  setProjectId(next)
                  // Candidates depend on project access, so a previous pick
                  // can no longer be valid.
                  setAssigneeId(NO_ASSIGNEE)
                }}
              >
                <SelectTrigger id="todo-create-project" className="w-full">
                  <SelectValue>
                    <span className="inline-flex min-w-0 items-center gap-2">
                      <TodoProjectLogo icon={selectedProject?.icon} />
                      <span className="truncate">{selectedProject?.name ?? t('noProject')}</span>
                    </span>
                  </SelectValue>
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={NO_PROJECT}>{t('noProject')}</SelectItem>
                  {projects.map(project => (
                    <SelectItem key={project.id} value={project.id}>
                      <span className="inline-flex items-center gap-2"><TodoProjectLogo icon={project.icon} />{project.name}</span>
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="todo-create-assignee">{t('fieldAssignee')}</Label>
              <Select
                value={assigneeId}
                onValueChange={value => setAssigneeId(value ?? NO_ASSIGNEE)}
                disabled={assigneesLoading}
              >
                <SelectTrigger id="todo-create-assignee" className="w-full">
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
            </aside>
          </div>

          <footer className="flex shrink-0 justify-end gap-2 border-t bg-background px-4 py-3">
            <Button
              type="button"
              variant="outline"
              onClick={() => onOpenChange(false)}
              disabled={creating}
            >
              {t('cancel')}
            </Button>
            <Button type="submit" disabled={creating || !title.trim()}>
              {creating ? t('creating') : t('create')}
            </Button>
          </footer>
        </form>
      </SheetContent>
    </Sheet>
  )
}
