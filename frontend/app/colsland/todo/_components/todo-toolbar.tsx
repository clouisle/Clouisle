'use client'

import * as React from 'react'
import { useTranslations } from '@/lib/i18n'
import {
  Check,
  Filter,
  LayoutGrid,
  List,
  Plus,
  Rows3,
  Search,
  Settings2,
  Table2,
  X,
} from 'lucide-react'

import {
  TODO_DUE_FILTERS,
  TODO_PRIORITIES,
  TODO_SORTS,
  TODO_STATUSES,
  type TodoDueFilter,
  type TodoMember,
  type TodoPriority,
  type TodoManagedTeam,
  type TodoProject,
  type TodoScope,
  type TodoSort,
  type TodoStatus,
} from '@/lib/api'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Separator } from '@/components/ui/separator'
import { Switch } from '@/components/ui/switch'
import {
  DEFAULT_CARD_FIELDS,
  DEFAULT_TABLE_FIELDS,
  toggleValue,
  type TodoCardField,
  type TodoFilters,
  type TodoListGroup,
  type TodoPreferences,
  type TodoSwimlaneGroup,
  type TodoTableField,
  type TodoView,
} from '../_lib/todo-utils'

const VIEW_OPTIONS: Array<{ value: TodoView; icon: React.ElementType }> = [
  { value: 'board', icon: LayoutGrid },
  { value: 'list', icon: List },
  { value: 'table', icon: Table2 },
  { value: 'swimlane', icon: Rows3 },
]

const LIST_GROUPS: TodoListGroup[] = ['none', 'status', 'assignee', 'project']
const SWIMLANE_GROUPS: TodoSwimlaneGroup[] = ['auto', 'assignee', 'project']
const CARD_FIELD_LABELS: Record<TodoCardField, string> = {
  priority: 'fieldPriority',
  assignee: 'fieldAssignee',
  due_date: 'fieldDueDate',
  project: 'fieldProject',
  subtasks: 'fieldSubtasks',
  description: 'fieldDescription',
}
const TABLE_FIELD_LABELS: Record<TodoTableField, string> = {
  status: 'fieldStatus',
  priority: 'fieldPriority',
  assignee: 'fieldAssignee',
  project: 'fieldProject',
  due_date: 'fieldDueDate',
  updated_at: 'fieldUpdated',
  subtasks: 'fieldSubtasks',
}

function SectionTitle({ children }: { children: React.ReactNode }) {
  return (
    <p className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
      {children}
    </p>
  )
}

function CheckRow({
  checked,
  label,
  onToggle,
}: {
  checked: boolean
  label: string
  onToggle: () => void
}) {
  return (
    <label className="flex cursor-pointer items-center gap-2 rounded-sm px-1 py-1 text-sm hover:bg-muted/60">
      <Checkbox checked={checked} onCheckedChange={onToggle} />
      <span className="min-w-0 flex-1 truncate">{label}</span>
    </label>
  )
}

interface TodoToolbarProps {
  filters: TodoFilters
  onFiltersChange: (patch: Partial<TodoFilters>) => void
  onClearFilters: () => void
  query: string
  onQueryChange: (value: string) => void
  members: TodoMember[]
  projects: TodoProject[]
  canViewTeam: boolean
  canViewSystem: boolean
  managedTeams: TodoManagedTeam[]
  preferences: TodoPreferences
  onPreferencesChange: (patch: Partial<TodoPreferences>) => void
  activeFilterCount: number
  hiddenStatusCount: number
  onRestoreHiddenStatuses: () => void
  onNewTask: () => void
}

export function TodoToolbar({
  filters,
  onFiltersChange,
  onClearFilters,
  query,
  onQueryChange,
  members,
  projects,
  canViewTeam,
  canViewSystem,
  managedTeams,
  preferences,
  onPreferencesChange,
  activeFilterCount,
  hiddenStatusCount,
  onRestoreHiddenStatuses,
  onNewTask,
}: TodoToolbarProps) {
  const t = useTranslations('platform.colslandTodo')
  const selectedMember = members.find(member => member.id === filters.member)
  const canSwitchScope = canViewTeam || canViewSystem
  const allMembersValue = '__all__'

  const scopeLabel =
    filters.scope === 'system'
      ? t('scopeSystem')
      : filters.scope === 'team'
        ? t('scopeTeam')
        : t('scopeMine')

  const changeScope = (value: TodoScope | null) => {
    if (value === null || value === filters.scope) return
    if (value === 'team') {
      onFiltersChange({
        scope: 'team',
        teamId: filters.teamId ?? managedTeams[0]?.id ?? null,
        member: null,
      })
      return
    }
    if (value === 'system') {
      onFiltersChange({ scope: 'system', teamId: null, member: null })
      return
    }
    onFiltersChange({ scope: 'mine', teamId: null, member: null })
  }

  const sortLabel = (sort: TodoSort) => {
    if (sort === 'created_at') return t('sortCreated')
    if (sort === 'title') return t('sortTitle')
    if (sort === 'due_date') return t('sortDue')
    if (sort === 'priority') return t('sortPriority')
    if (sort === 'status') return t('sortStatus')
    return t('sortUpdated')
  }

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        {canSwitchScope ? (
          <Select value={filters.scope} onValueChange={changeScope}>
            <SelectTrigger className="h-9 w-auto min-w-36 gap-2" aria-label={t('scopeLabel')}>
              <SelectValue>{scopeLabel}</SelectValue>
            </SelectTrigger>
            <SelectContent align="start">
              <SelectItem value="mine">{t('scopeMine')}</SelectItem>
              {canViewTeam && <SelectItem value="team">{t('scopeTeam')}</SelectItem>}
              {canViewSystem && (
                <SelectItem value="system">{t('scopeSystem')}</SelectItem>
              )}
            </SelectContent>
          </Select>
        ) : (
          <span className="rounded-md border bg-muted/40 px-3 py-1.5 text-sm">
            {t('scopeMine')}
          </span>
        )}

        {filters.scope === 'team' && managedTeams.length > 0 && (
          <Select
            value={filters.teamId ?? managedTeams[0]?.id ?? ''}
            onValueChange={value =>
              onFiltersChange({ teamId: value || null, member: null })
            }
          >
            <SelectTrigger className="h-9 w-auto min-w-40" aria-label={t('teamLabel')}>
              <SelectValue>
                {managedTeams.find(team => team.id === filters.teamId)?.name ??
                  managedTeams[0]?.name ??
                  t('teamLabel')}
              </SelectValue>
            </SelectTrigger>
            <SelectContent align="start">
              {managedTeams.map(team => (
                <SelectItem key={team.id} value={team.id}>
                  {team.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        )}

        {filters.scope !== 'mine' && members.length > 0 && (
          <Select
            value={filters.member ?? allMembersValue}
            onValueChange={value =>
              onFiltersChange({
                member: value === allMembersValue ? null : value || null,
              })
            }
          >
            <SelectTrigger className="h-9 w-auto min-w-40" aria-label={t('memberLabel')}>
              <SelectValue>
                {selectedMember?.name ??
                  (filters.scope === 'system'
                    ? t('allPeople')
                    : t('allMembers'))}
              </SelectValue>
            </SelectTrigger>
            <SelectContent align="start">
              <SelectItem value={allMembersValue}>
                {filters.scope === 'system' ? t('allPeople') : t('allMembers')}
              </SelectItem>
              {members.map(member => (
                <SelectItem key={member.id} value={member.id}>
                  {member.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        )}

        <div className="relative min-w-48 flex-1 sm:max-w-72">
          <Search
            className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
            aria-hidden="true"
          />
          <Input
            value={query}
            onChange={event => onQueryChange(event.target.value)}
            placeholder={t('searchPlaceholder')}
            aria-label={t('searchPlaceholder')}
            className="h-9 pl-8"
          />
          {query && (
            <button
              type="button"
              aria-label={t('clearSearch')}
              className="absolute right-2 top-1/2 -translate-y-1/2 rounded p-1 text-muted-foreground hover:text-foreground"
              onClick={() => onQueryChange('')}
            >
              <X className="size-3.5" />
            </button>
          )}
        </div>

        <Popover>
          <PopoverTrigger
            render={
              <Button variant="outline" className="h-9 gap-2" data-testid="todo-filter-trigger" />
            }
          >
            <Filter className="size-4" aria-hidden="true" />
            {t('filters')}
            {activeFilterCount > 0 && (
              <Badge variant="secondary" className="px-1.5">
                {activeFilterCount}
              </Badge>
            )}
          </PopoverTrigger>
          <PopoverContent align="start" className="w-80 space-y-3 p-3">
            <div className="flex items-center justify-between">
              <SectionTitle>{t('filters')}</SectionTitle>
              <Button
                variant="ghost"
                size="sm"
                className="h-7 px-2 text-xs"
                onClick={onClearFilters}
                disabled={activeFilterCount === 0}
              >
                {t('clearFilters')}
              </Button>
            </div>

            <div className="space-y-1">
              <SectionTitle>{t('fieldStatus')}</SectionTitle>
              <div className="grid grid-cols-2 gap-x-2">
                {TODO_STATUSES.map(status => (
                  <CheckRow
                    key={status}
                    checked={filters.status.includes(status)}
                    label={t(`status.${status}`)}
                    onToggle={() =>
                      onFiltersChange({
                        status: toggleValue<TodoStatus>(filters.status, status),
                      })
                    }
                  />
                ))}
              </div>
            </div>

            <Separator />

            <div className="space-y-1">
              <SectionTitle>{t('fieldPriority')}</SectionTitle>
              <div className="grid grid-cols-2 gap-x-2">
                {TODO_PRIORITIES.map(priority => (
                  <CheckRow
                    key={priority}
                    checked={filters.priority.includes(priority)}
                    label={t(`priority.${priority}`)}
                    onToggle={() =>
                      onFiltersChange({
                        priority: toggleValue<TodoPriority>(filters.priority, priority),
                      })
                    }
                  />
                ))}
              </div>
            </div>

            {projects.length > 0 && (
              <>
                <Separator />
                <div className="space-y-1">
                  <SectionTitle>{t('fieldProject')}</SectionTitle>
                  <div className="max-h-40 space-y-0.5 overflow-y-auto pr-1">
                    {projects.map(project => (
                      <CheckRow
                        key={project.id}
                        checked={filters.projectId.includes(project.id)}
                        label={project.name}
                        onToggle={() =>
                          onFiltersChange({
                            projectId: toggleValue(filters.projectId, project.id),
                          })
                        }
                      />
                    ))}
                  </div>
                </div>
              </>
            )}

            <Separator />

            <div className="space-y-1">
              <SectionTitle>{t('fieldDueDate')}</SectionTitle>
              <div className="grid gap-0.5">
                {TODO_DUE_FILTERS.map(due => (
                  <button
                    key={due}
                    type="button"
                    className="flex items-center gap-2 rounded-sm px-1 py-1 text-left text-sm hover:bg-muted/60"
                    onClick={() =>
                      onFiltersChange({
                        due: filters.due === due ? null : (due as TodoDueFilter),
                      })
                    }
                  >
                    <span className="flex size-4 items-center justify-center">
                      {filters.due === due && <Check className="size-3.5" />}
                    </span>
                    <span>{t(`due.${due}`)}</span>
                  </button>
                ))}
              </div>
            </div>
          </PopoverContent>
        </Popover>

        <div className="ml-auto flex flex-wrap items-center gap-2">
          <div
            className="flex items-center gap-0.5 rounded-md border p-0.5"
            role="group"
            aria-label={t('viewLabel')}
          >
            {VIEW_OPTIONS.map(({ value, icon: Icon }) => (
              <Tooltip key={value}>
                <TooltipTrigger
                  render={
                    <Button
                      type="button"
                      variant={preferences.view === value ? 'secondary' : 'ghost'}
                      size="icon-sm"
                      aria-label={t(`view.${value}`)}
                      aria-pressed={preferences.view === value}
                      onClick={() => onPreferencesChange({ view: value })}
                    >
                      <Icon className="size-4" aria-hidden="true" />
                    </Button>
                  }
                />
                <TooltipContent>{t(`view.${value}`)}</TooltipContent>
              </Tooltip>
            ))}
          </div>

          <Popover>
            <PopoverTrigger
              render={
                <Button variant="outline" className="h-9 gap-2" data-testid="todo-display-trigger" />
              }
            >
              <Settings2 className="size-4" aria-hidden="true" />
              {t('display')}
            </PopoverTrigger>
            <PopoverContent align="end" className="max-h-[70vh] w-80 space-y-3 overflow-y-auto p-3">
              <SectionTitle>{t('viewLabel')}</SectionTitle>
              <div className="grid grid-cols-2 gap-1">
                {VIEW_OPTIONS.map(({ value, icon: Icon }) => (
                  <Button
                    key={value}
                    type="button"
                    variant={preferences.view === value ? 'secondary' : 'ghost'}
                    size="sm"
                    className="justify-start gap-2"
                    onClick={() => onPreferencesChange({ view: value })}
                  >
                    <Icon className="size-4" aria-hidden="true" />
                    {t(`view.${value}`)}
                  </Button>
                ))}
              </div>

              <Separator />

              <div className="space-y-1">
                <SectionTitle>{t('sortBy')}</SectionTitle>
                <div className="flex items-center gap-2">
                  <Select
                    value={filters.sort}
                    onValueChange={value =>
                      onFiltersChange({ sort: value as TodoSort })
                    }
                  >
                    <SelectTrigger className="h-8 flex-1" aria-label={t('sortBy')}>
                      <SelectValue>{sortLabel(filters.sort)}</SelectValue>
                    </SelectTrigger>
                    <SelectContent>
                      {TODO_SORTS.map(sort => (
                        <SelectItem key={sort} value={sort}>
                          {sortLabel(sort)}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="h-8"
                    onClick={() =>
                      onFiltersChange({
                        direction: filters.direction === 'asc' ? 'desc' : 'asc',
                      })
                    }
                  >
                    {filters.direction === 'asc' ? t('ascending') : t('descending')}
                  </Button>
                </div>
              </div>

              {preferences.view === 'list' && (
                <div className="space-y-1">
                  <SectionTitle>{t('groupBy')}</SectionTitle>
                  <Select
                    value={preferences.listGroup}
                    onValueChange={value =>
                      onPreferencesChange({ listGroup: value as TodoListGroup })
                    }
                  >
                    <SelectTrigger className="h-8 w-full" aria-label={t('groupBy')}>
                      <SelectValue>
                        {t(`group.${preferences.listGroup}`)}
                      </SelectValue>
                    </SelectTrigger>
                    <SelectContent>
                      {LIST_GROUPS.map(group => (
                        <SelectItem key={group} value={group}>
                          {t(`group.${group}`)}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
              )}

              {preferences.view === 'swimlane' && (
                <div className="space-y-1">
                  <SectionTitle>{t('swimlaneBy')}</SectionTitle>
                  <Select
                    value={preferences.swimlaneGroup}
                    onValueChange={value =>
                      onPreferencesChange({
                        swimlaneGroup: value as TodoSwimlaneGroup,
                      })
                    }
                  >
                    <SelectTrigger className="h-8 w-full" aria-label={t('swimlaneBy')}>
                      <SelectValue>
                        {preferences.swimlaneGroup === 'auto'
                          ? t('swimlaneAuto')
                          : t(`swimlane.${preferences.swimlaneGroup}`)}
                      </SelectValue>
                    </SelectTrigger>
                    <SelectContent>
                      {SWIMLANE_GROUPS.map(group => (
                        <SelectItem key={group} value={group}>
                          {group === 'auto'
                            ? t('swimlaneAuto')
                            : t(`swimlane.${group}`)}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
              )}

              <Separator />

              {(preferences.view === 'board' ||
                preferences.view === 'swimlane') && (
                <>
                  <div className="space-y-1">
                    <SectionTitle>{t('visibleColumns')}</SectionTitle>
                    <div className="grid grid-cols-2 gap-x-2">
                      {TODO_STATUSES.map(status => (
                        <CheckRow
                          key={status}
                          checked={preferences.visibleStatuses.includes(status)}
                          label={t(`status.${status}`)}
                          onToggle={() =>
                            onPreferencesChange({
                              visibleStatuses: toggleValue<TodoStatus>(
                                preferences.visibleStatuses,
                                status,
                              ),
                            })
                          }
                        />
                      ))}
                    </div>
                    {hiddenStatusCount > 0 && (
                      <div className="flex items-center justify-between gap-2 rounded-md bg-muted/60 px-2 py-1.5 text-xs">
                        <span>{t('hiddenTasks', { count: hiddenStatusCount })}</span>
                        <Button
                          variant="link"
                          size="sm"
                          className="h-auto px-0 text-xs"
                          onClick={onRestoreHiddenStatuses}
                        >
                          {t('restoreColumns')}
                        </Button>
                      </div>
                    )}
                  </div>

                  <Separator />
                </>
              )}

              <div className="space-y-1">
                <SectionTitle>
                  {preferences.view === 'table' ? t('tableFields') : t('cardFields')}
                </SectionTitle>
                <div className="grid grid-cols-2 gap-x-2">
                  {preferences.view === 'table'
                    ? DEFAULT_TABLE_FIELDS.map(field => (
                        <CheckRow
                          key={field}
                          checked={preferences.tableFields.includes(field)}
                          label={t(TABLE_FIELD_LABELS[field])}
                          onToggle={() =>
                            onPreferencesChange({
                              tableFields: toggleValue(preferences.tableFields, field),
                            })
                          }
                        />
                      ))
                    : DEFAULT_CARD_FIELDS.map(field => (
                        <CheckRow
                          key={field}
                          checked={preferences.cardFields.includes(field)}
                          label={t(CARD_FIELD_LABELS[field])}
                          onToggle={() =>
                            onPreferencesChange({
                              cardFields: toggleValue(preferences.cardFields, field),
                            })
                          }
                        />
                      ))}
                </div>
              </div>

              <Separator />

              <label className="flex items-center justify-between gap-3 text-sm">
                <span>{t('showSubtasks')}</span>
                <Switch
                  checked={preferences.showSubtasks}
                  onCheckedChange={checked =>
                    onPreferencesChange({ showSubtasks: checked })
                  }
                />
              </label>
            </PopoverContent>
          </Popover>

          <Button onClick={onNewTask} data-testid="todo-new-task">
            <Plus className="mr-1.5 size-4" aria-hidden="true" />
            {t('newTask')}
          </Button>
        </div>
      </div>

      {filters.scope !== 'mine' && selectedMember && (
        <p className="text-xs text-muted-foreground">
          {t('viewingMemberHint', { name: selectedMember.name })}
        </p>
      )}
      {filters.scope === 'team' && !selectedMember && (
        <p className="text-xs text-muted-foreground">{t('viewingTeamHint')}</p>
      )}
      {filters.scope === 'system' && !selectedMember && (
        <p className="text-xs text-muted-foreground" aria-live="polite">
          {t('viewingSystemHint')}
        </p>
      )}
      {(preferences.view === 'board' ||
        preferences.view === 'swimlane') &&
        hiddenStatusCount > 0 && (
        <div className="flex flex-wrap items-center gap-2 rounded-md border border-dashed bg-muted/40 px-3 py-2 text-xs text-muted-foreground">
          <span>{t('hiddenTasks', { count: hiddenStatusCount })}</span>
          <Button
            variant="link"
            size="sm"
            className="h-auto px-0 text-xs"
            onClick={onRestoreHiddenStatuses}
          >
            {t('restoreColumns')}
          </Button>
        </div>
      )}
      <p className="sr-only" aria-live="polite">
        {preferences.view === 'board' || preferences.view === 'swimlane'
          ? t('dragHint')
          : ''}
      </p>
    </div>
  )
}
