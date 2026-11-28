'use client'

import * as React from 'react'
import { useTranslations } from 'next-intl'

import {
  TODO_PRIORITIES,
  TODO_STATUSES,
  colslandTodoApi,
  type Todo,
  type TodoPriority,
  type TodoProject,
  type TodoStatus,
} from '@/lib/api'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Textarea } from '@/components/ui/textarea'
import { TodoOptionLabel } from './todo-option-label'

const NO_PROJECT = '__none__'

interface TodoCreateDialogProps {
  open: boolean
  teamId: string
  defaultStatus: TodoStatus
  projects: TodoProject[]
  onOpenChange: (open: boolean) => void
  onCreated: (todo: Todo) => void | Promise<void>
}

export function TodoCreateDialog({
  open,
  teamId,
  defaultStatus,
  projects,
  onOpenChange,
  onCreated,
}: TodoCreateDialogProps) {
  const t = useTranslations('platform.colslandTodo')
  const [title, setTitle] = React.useState('')
  const [description, setDescription] = React.useState('')
  const [status, setStatus] = React.useState<TodoStatus>(defaultStatus)
  const [priority, setPriority] = React.useState<TodoPriority>('normal')
  const [dueDate, setDueDate] = React.useState('')
  const [projectId, setProjectId] = React.useState<string>(NO_PROJECT)
  const [creating, setCreating] = React.useState(false)

  React.useEffect(() => {
    if (!open) return
    setTitle('')
    setDescription('')
    setStatus(defaultStatus)
    setPriority('normal')
    setDueDate('')
    setProjectId(NO_PROJECT)
  }, [open, defaultStatus])

  const create = async () => {
    if (!title.trim()) return
    setCreating(true)
    try {
      const todo = await colslandTodoApi.create(teamId, {
        title: title.trim(),
        description: description.trim() || null,
        status,
        priority,
        due_date: dueDate || null,
        project_id: projectId === NO_PROJECT ? null : projectId,
      })
      onOpenChange(false)
      await onCreated(todo)
    } catch {
      // The API client owns the localized error toast; keep the dialog open.
    } finally {
      setCreating(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{t('createTitle')}</DialogTitle>
          <DialogDescription>{t('createDescription')}</DialogDescription>
        </DialogHeader>

        <form
          className="space-y-3"
          onSubmit={event => {
            event.preventDefault()
            void create()
          }}
        >
          <div className="space-y-1.5">
            <Label htmlFor="todo-create-title">{t('fieldTitle')}</Label>
            <Input
              id="todo-create-title"
              value={title}
              onChange={event => setTitle(event.target.value)}
              placeholder={t('titlePlaceholder')}
              autoFocus
              maxLength={200}
              required
            />
          </div>

          <div className="space-y-1.5">
            <Label htmlFor="todo-create-description">{t('fieldDescription')}</Label>
            <Textarea
              id="todo-create-description"
              value={description}
              onChange={event => setDescription(event.target.value)}
              placeholder={t('descriptionPlaceholder')}
              rows={3}
            />
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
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
              <Input
                id="todo-create-due"
                type="date"
                value={dueDate}
                onChange={event => setDueDate(event.target.value)}
              />
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="todo-create-project">{t('fieldProject')}</Label>
              <Select value={projectId} onValueChange={value => setProjectId(value ?? NO_PROJECT)}>
                <SelectTrigger id="todo-create-project" className="w-full">
                  <SelectValue>
                    {projectId === NO_PROJECT
                      ? t('noProject')
                      : projects.find(project => project.id === projectId)?.name ??
                        t('noProject')}
                  </SelectValue>
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={NO_PROJECT}>{t('noProject')}</SelectItem>
                  {projects.map(project => (
                    <SelectItem key={project.id} value={project.id}>
                      {project.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          </div>

          <DialogFooter>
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
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
