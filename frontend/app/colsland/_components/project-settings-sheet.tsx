'use client'

import * as React from 'react'
import { useRouter } from '@/lib/navigation'
import { enUS, zhCN } from 'date-fns/locale'
import { useLocale, useTranslations } from '@/lib/i18n'
import {
  Bot,
  CalendarIcon,
  Check,
  FolderKanban,
  Loader2,
  Pencil,
  Plus,
  Search,
  Trash2,
  UserPlus,
} from 'lucide-react'
import { useWorkspace } from './workspace-context'
import { useDebounce } from '@/hooks/use-debounce'
import {
  ApiError,
  colslandApi,
  teamsApi,
  type AvailableAgent,
  type ProjectCustomProperty,
  type ProjectPropertyType,
  type ProjectRole,
} from '@/lib/api'
import type { TeamMember } from '@/lib/api/teams'
import { cn, formatDate } from '@/lib/utils'
import { dueDateOnly, localDateString } from '../todo/_lib/todo-utils'
import { Avatar, AvatarFallback, AvatarImage } from '@/components/ui/avatar'
import { Button } from '@/components/ui/button'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { Calendar } from '@/components/ui/calendar'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { ImageUpload } from '@/components/ui/image-upload'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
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
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'

const MAX_CUSTOM_PROPERTIES = 50
const PROJECT_CONFLICT_CODE = 6731

function isImageUrl(value?: string | null): value is string {
  return Boolean(value && /^(https?:\/\/|\/)/i.test(value))
}

function getInitials(name: string): string {
  const parts = name.split(/[\s._-]+/).filter(Boolean)
  const chars = parts.slice(0, 2).map(part => Array.from(part)[0] ?? '')
  return chars.join('').toLocaleUpperCase() || '?'
}

function formatDateTime(value: string): string {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  const pad = (num: number) => String(num).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}

function createPropertyId(): string {
  return typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
    ? crypto.randomUUID()
    : `prop-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
}

type EditingPropertyTarget = {
  id: string
  occurrence: number
  hadDuplicateId: boolean
  originalUpdatedAt: string
  key: string
  type: ProjectPropertyType
  rawInput: string
  value: string | string[] | null
}

function isSamePropertyContent(
  prop: ProjectCustomProperty,
  target: EditingPropertyTarget,
): boolean {
  if (prop.key !== target.key || prop.type !== target.type) return false
  if (Array.isArray(prop.value) && Array.isArray(target.value)) {
    return (
      prop.value.length === target.value.length &&
      prop.value.every((item, idx) => item === target.value![idx])
    )
  }
  return prop.value === target.value
}

function resolveEditingTargetIndex(
  properties: ProjectCustomProperty[],
  target: EditingPropertyTarget,
  currentUpdatedAt: string,
): { index: number; isDuplicate: boolean } {
  const matchingIndices: number[] = []
  properties.forEach((item, idx) => {
    if (item.id === target.id) matchingIndices.push(idx)
  })
  if (matchingIndices.length === 0) {
    return { index: -1, isDuplicate: false }
  }
  if (matchingIndices.length === 1) {
    const onlyIndex = matchingIndices[0]
    if (
      target.hadDuplicateId &&
      currentUpdatedAt !== target.originalUpdatedAt &&
      !isSamePropertyContent(properties[onlyIndex], target)
    ) {
      return { index: -1, isDuplicate: false }
    }
    return { index: onlyIndex, isDuplicate: false }
  }
  if (currentUpdatedAt === target.originalUpdatedAt) {
    const index = matchingIndices[target.occurrence]
    return { index: index ?? -1, isDuplicate: index !== undefined }
  }
  const contentMatches = matchingIndices.filter(idx =>
    isSamePropertyContent(properties[idx], target),
  )
  return contentMatches.length === 1
    ? { index: contentMatches[0], isDuplicate: true }
    : { index: -1, isDuplicate: true }
}

export function ProjectSettingsSheet({
  open,
  onOpenChange,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const t = useTranslations('platform.colslandWorkspace')
  const locale = useLocale()
  const router = useRouter()
  const { project, canManage, refreshProject } = useWorkspace()
  const [teamMembers, setTeamMembers] = React.useState<TeamMember[]>([])
  const [availableAgents, setAvailableAgents] = React.useState<AvailableAgent[]>([])
  const [selectedUserIds, setSelectedUserIds] = React.useState<string[]>([])
  const [selectedAgentIds, setSelectedAgentIds] = React.useState<string[]>([])
  const [memberSearch, setMemberSearch] = React.useState('')
  const [agentSearch, setAgentSearch] = React.useState('')
  const [memberListQuery, setMemberListQuery] = React.useState('')
  const [agentListQuery, setAgentListQuery] = React.useState('')
  const debouncedMemberSearch = useDebounce(memberSearch, 250)
  const debouncedAgentSearch = useDebounce(agentSearch, 250)
  const debouncedMemberListQuery = useDebounce(memberListQuery, 250)
  const debouncedAgentListQuery = useDebounce(agentListQuery, 250)
  const [editingField, setEditingField] = React.useState<'name' | 'description' | null>(null)
  const [name, setName] = React.useState('')
  const [description, setDescription] = React.useState('')
  const [savingInfo, setSavingInfo] = React.useState(false)
  const [addMemberOpen, setAddMemberOpen] = React.useState(false)
  const [addAgentOpen, setAddAgentOpen] = React.useState(false)
  const [addPropertyOpen, setAddPropertyOpen] = React.useState(false)
  const [editingTarget, setEditingTarget] = React.useState<EditingPropertyTarget | null>(null)
  const [propertyError, setPropertyError] = React.useState<string | null>(null)
  const [propertyKey, setPropertyKey] = React.useState('')
  const [propertyType, setPropertyType] = React.useState<ProjectPropertyType>('text')
  const [propertyValue, setPropertyValue] = React.useState('')
  const [propertyDateOpen, setPropertyDateOpen] = React.useState(false)
  const [deleteOpen, setDeleteOpen] = React.useState(false)
  const [confirmName, setConfirmName] = React.useState('')
  const [deleting, setDeleting] = React.useState(false)
  const [busy, setBusy] = React.useState(false)

  const load = React.useCallback(async () => {
    if (!project) return
    const [team, agents] = await Promise.all([
      teamsApi.getTeam(project.team.id),
      colslandApi.listAvailableAgents(project.id),
    ])
    setTeamMembers(team.members)
    setAvailableAgents(agents)
  }, [project])

  React.useEffect(() => {
    if (open) void load()
  }, [open, load])

  const lastResetKeyRef = React.useRef<string | null>(null)

  React.useEffect(() => {
    if (!open || !project) {
      lastResetKeyRef.current = null
      return
    }
    if (lastResetKeyRef.current === project.id) return
    lastResetKeyRef.current = project.id
    setName(project.name)
    setDescription(project.description ?? '')
    setEditingField(null)
    setAddMemberOpen(false)
    setSelectedUserIds([])
    setMemberSearch('')
    setMemberListQuery('')
    setAgentListQuery('')
    setAddAgentOpen(false)
    setSelectedAgentIds([])
    setAgentSearch('')
    setAddPropertyOpen(false)
    setEditingTarget(null)
    setPropertyError(null)
    setPropertyKey('')
    setPropertyType('text')
    setPropertyValue('')
    setPropertyDateOpen(false)
    setDeleteOpen(false)
    setConfirmName('')
  }, [open, project])

  if (!project) return null

  const trimmedName = name.trim()
  const trimmedDescription = description.trim()
  const hasNameChanged = trimmedName !== project.name
  const hasDescriptionChanged = trimmedDescription !== (project.description ?? '')
  const canConfirmDelete = confirmName === project.name
  const propertyLimitReached = (project.custom_properties ?? []).length >= MAX_CUSTOM_PROPERTIES
  const isBusy = busy || savingInfo || deleting

  const memberCandidates = teamMembers.filter(
    member =>
      !project.members.some(item => item.user_id === member.user_id) &&
      (!debouncedMemberSearch.trim() ||
        member.username.toLowerCase().includes(debouncedMemberSearch.trim().toLowerCase()) ||
        member.email.toLowerCase().includes(debouncedMemberSearch.trim().toLowerCase())),
  )

  const filteredMembers = project.members.filter(member => {
    const query = debouncedMemberListQuery.trim().toLowerCase()
    if (!query) return true
    return (
      member.username.toLowerCase().includes(query) ||
      member.email.toLowerCase().includes(query)
    )
  })

  const filteredAgents = project.agents.filter(agent => {
    const query = debouncedAgentListQuery.trim().toLowerCase()
    if (!query) return true
    return agent.name.toLowerCase().includes(query)
  })

  const agentCandidates = availableAgents.filter(agent => {
    const query = debouncedAgentSearch.trim().toLowerCase()
    if (!query) return true
    return agent.name.toLowerCase().includes(query)
  })

  const roleLabel = (role: string) =>
    role === 'owner'
      ? t('roleOwner')
      : role === 'editor'
        ? t('roleEditor')
        : t('roleViewer')

  const run = async (action: () => Promise<unknown>): Promise<boolean> => {
    setBusy(true)
    try {
      await action()
    } catch (error) {
      // On optimistic-lock conflict (409), refresh the project softly so the
      // sheet stays mounted and preserves pending dialog input for retry.
      if (error instanceof ApiError && error.code === PROJECT_CONFLICT_CODE) {
        await Promise.all([
          refreshProject({ preserveOnError: true }),
          load(),
        ]).catch(() => {})
      }
      // The API client surfaces the localized error.
      setBusy(false)
      return false
    }
    await Promise.all([
      refreshProject({ preserveOnError: true }),
      load(),
    ]).catch(() => {})
    setBusy(false)
    return true
  }

  const restoreEditTriggerFocus = (field: 'name' | 'description') => {
    window.requestAnimationFrame(() => {
      document
        .querySelector<HTMLButtonElement>(`[data-edit-field="${field}"]`)
        ?.focus()
    })
  }

  const cancelEdit = (field?: 'name' | 'description') => {
    setName(project.name)
    setDescription(project.description ?? '')
    setEditingField(null)
    if (field) restoreEditTriggerFocus(field)
  }

  const saveName = async () => {
    if (!trimmedName || !hasNameChanged) return
    setSavingInfo(true)
    try {
      await colslandApi.updateProject(project.id, { name: trimmedName })
      await refreshProject()
      setEditingField(null)
      restoreEditTriggerFocus('name')
    } catch {
      // The API client surfaces the localized error.
    } finally {
      setSavingInfo(false)
    }
  }

  const saveDescription = async () => {
    if (!hasDescriptionChanged) return
    setSavingInfo(true)
    try {
      await colslandApi.updateProject(project.id, {
        description: trimmedDescription || null,
      })
      await refreshProject()
      setEditingField(null)
      restoreEditTriggerFocus('description')
    } catch {
      // The API client surfaces the localized error.
    } finally {
      setSavingInfo(false)
    }
  }

  const customProperties = project.custom_properties ?? []
  const propertyTypeLabel = (type: ProjectPropertyType) =>
    type === 'date'
      ? t('propertyTypeDate')
      : type === 'tags'
        ? t('propertyTypeTags')
        : t('propertyTypeText')

  const resetPropertyForm = () => {
    setEditingTarget(null)
    setPropertyError(null)
    setPropertyKey('')
    setPropertyType('text')
    setPropertyValue('')
    setPropertyDateOpen(false)
  }

  const openEditProperty = (prop: ProjectCustomProperty, index: number) => {
    const matchingIndices: number[] = []
    customProperties.forEach((item, itemIndex) => {
      if (item.id === prop.id) matchingIndices.push(itemIndex)
    })
    const rawInput = Array.isArray(prop.value) ? prop.value.join(', ') : (prop.value ?? '')
    setEditingTarget({
      id: prop.id,
      occurrence: matchingIndices.indexOf(index),
      hadDuplicateId: matchingIndices.length > 1,
      originalUpdatedAt: project.updated_at,
      key: prop.key,
      type: prop.type,
      rawInput,
      value: prop.value,
    })
    setPropertyError(null)
    setPropertyKey(prop.key)
    setPropertyType(prop.type)
    setPropertyValue(rawInput)
    setPropertyDateOpen(false)
    setAddPropertyOpen(true)
  }

  const handleSaveProperty = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const trimmedKey = propertyKey.trim()
    const isEditing = editingTarget !== null
    if (!trimmedKey || (!isEditing && propertyLimitReached)) return
    setPropertyError(null)
    const resolved = isEditing
      ? resolveEditingTargetIndex(customProperties, editingTarget, project.updated_at)
      : { index: -1, isDuplicate: false }
    if (isEditing && resolved.index === -1) {
      setPropertyError(t('propertyNotFound'))
      return
    }
    const isUnchangedValue =
      isEditing &&
      propertyType === editingTarget.type &&
      propertyValue === editingTarget.rawInput
    const nextValue: string | string[] | null = isUnchangedValue
      ? editingTarget.value
      : propertyType === 'tags'
        ? propertyValue
            .split(/[,，]/)
            .map(item => item.trim())
            .filter(Boolean)
        : propertyValue.trim() || null
    const nextProp: ProjectCustomProperty = {
      id: isEditing && !resolved.isDuplicate ? editingTarget.id : createPropertyId(),
      key: trimmedKey,
      type: propertyType,
      value: nextValue,
    }
    const nextProperties = isEditing
      ? customProperties.map((item, itemIndex) => (itemIndex === resolved.index ? nextProp : item))
      : [...customProperties, nextProp]
    const saved = await run(() =>
      colslandApi.updateProject(project.id, {
        custom_properties: nextProperties,
        expected_updated_at: project.updated_at,
      }),
    )
    if (saved) {
      setAddPropertyOpen(false)
      resetPropertyForm()
    }
  }

  const handleRemoveProperty = (index: number) => {
    const nextProperties = customProperties.filter((_, itemIndex) => itemIndex !== index)
    void run(() =>
      colslandApi.updateProject(project.id, {
        custom_properties: nextProperties,
        expected_updated_at: project.updated_at,
      }),
    )
  }

  const handleDeleteProject = async () => {
    if (!canConfirmDelete) return
    setDeleting(true)
    try {
      await colslandApi.deleteProject(project.id, confirmName)
      setDeleteOpen(false)
      onOpenChange(false)
      router.push('/colsland')
    } catch {
      // The API client surfaces the localized error.
    } finally {
      setDeleting(false)
    }
  }

  return (
    <>
      <Sheet open={open} onOpenChange={onOpenChange}>
        <SheetContent className="flex w-full flex-col gap-0 p-0 sm:max-w-lg">
          <SheetHeader className="shrink-0 border-b px-6 py-4">
            <SheetTitle>{t('projectSettings')}</SheetTitle>
            <SheetDescription>{project.name}</SheetDescription>
          </SheetHeader>

          <Tabs defaultValue="general" className="flex min-h-0 flex-1 flex-col">
            <div className="shrink-0 px-6 pt-4">
              <TabsList className="grid w-full grid-cols-3">
                <TabsTrigger value="general">{t('generalTab')}</TabsTrigger>
                <TabsTrigger value="members">
                  {t('membersTab', { count: project.members.length })}
                </TabsTrigger>
                <TabsTrigger value="agents">
                  {t('agentsTab', { count: project.agents.length })}
                </TabsTrigger>
              </TabsList>
            </div>

            <TabsContent
              value="general"
              className="mt-0 flex min-h-0 flex-1 flex-col overflow-y-auto px-6 py-5"
            >
              <div className="flex-1 space-y-6">
                <div className="flex items-start gap-4">
                  <div className="shrink-0">
                    {canManage ? (
                      <ImageUpload
                        value={isImageUrl(project.icon) ? project.icon : undefined}
                        onChange={url => void run(() => colslandApi.updateProject(project.id, { icon: url || null }))}
                        category="icons"
                        previewSize="sm"
                        placeholder={<FolderKanban className="size-6 text-muted-foreground" aria-hidden="true" />}
                        autoCleanup={false}
                        disabled={isBusy}
                      />
                    ) : (
                      <Avatar className="size-16 rounded-xl border bg-muted/40 after:hidden">
                        {isImageUrl(project.icon) && (
                          <AvatarImage src={project.icon} alt="" className="rounded-[inherit] object-cover" />
                        )}
                        <AvatarFallback className="rounded-[inherit] bg-transparent">
                          <FolderKanban className="size-6 text-muted-foreground" aria-hidden="true" />
                        </AvatarFallback>
                      </Avatar>
                    )}
                  </div>

                  <div className="min-w-0 flex-1 space-y-1">
                    <p className="text-xs font-medium text-muted-foreground">{t('projectName')}</p>
                    {editingField === 'name' && canManage ? (
                      <form
                        onSubmit={event => {
                          event.preventDefault()
                          void saveName()
                        }}
                        className="space-y-2"
                      >
                        <Input
                          id="colsland-settings-project-name"
                          aria-label={t('projectName')}
                          value={name}
                          onChange={event => setName(event.target.value)}
                          onKeyDown={event => {
                            if (event.key === 'Escape') {
                              event.stopPropagation()
                              cancelEdit('name')
                            }
                          }}
                          maxLength={100}
                          autoFocus
                          placeholder={t('projectNamePlaceholder')}
                          disabled={isBusy}
                        />
                        <div className="flex items-center justify-end gap-1.5">
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            disabled={isBusy}
                            onClick={() => cancelEdit('name')}
                          >
                            {t('cancel')}
                          </Button>
                          <Button
                            type="submit"
                            size="sm"
                            disabled={!trimmedName || !hasNameChanged || isBusy}
                          >
                            {savingInfo && <Loader2 className="mr-1.5 size-3.5 animate-spin" aria-hidden="true" />}
                            {savingInfo ? t('saving') : t('save')}
                          </Button>
                        </div>
                      </form>
                    ) : canManage ? (
                      <button
                        type="button"
                        data-edit-field="name"
                        disabled={isBusy}
                        onClick={() => {
                          setName(project.name)
                          setEditingField('name')
                        }}
                        className="group flex w-full items-center gap-2 rounded-lg px-2 py-1.5 -mx-2 text-left transition hover:bg-muted/60 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring disabled:opacity-50"
                      >
                        <span className="truncate text-base font-semibold tracking-tight">
                          {project.name}
                        </span>
                        <Pencil
                          className="size-3.5 shrink-0 text-muted-foreground opacity-0 transition group-hover:opacity-100 group-focus-visible:opacity-100"
                          aria-hidden="true"
                        />
                      </button>
                    ) : (
                      <p className="truncate py-1 text-base font-semibold tracking-tight">
                        {project.name}
                      </p>
                    )}
                    <p className="text-xs text-muted-foreground">{project.team.name}</p>
                  </div>
                </div>

                <div className="space-y-1.5 border-t pt-5">
                  <p className="text-xs font-medium text-muted-foreground">{t('projectDescription')}</p>
                  {editingField === 'description' && canManage ? (
                    <form
                      onSubmit={event => {
                        event.preventDefault()
                        void saveDescription()
                      }}
                      className="space-y-2"
                    >
                      <Textarea
                        id="colsland-settings-project-description"
                        aria-label={t('projectDescription')}
                        value={description}
                        onChange={event => setDescription(event.target.value)}
                        onKeyDown={event => {
                          if (event.key === 'Escape') {
                            event.stopPropagation()
                            cancelEdit('description')
                          }
                        }}
                        maxLength={500}
                        rows={4}
                        autoFocus
                        placeholder={t('noDescription')}
                        disabled={isBusy}
                      />
                      <div className="flex items-center justify-end gap-1.5">
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          disabled={isBusy}
                          onClick={() => cancelEdit('description')}
                        >
                          {t('cancel')}
                        </Button>
                        <Button
                          type="submit"
                          size="sm"
                          disabled={!hasDescriptionChanged || isBusy}
                        >
                          {savingInfo && <Loader2 className="mr-1.5 size-3.5 animate-spin" aria-hidden="true" />}
                          {savingInfo ? t('saving') : t('save')}
                        </Button>
                      </div>
                    </form>
                  ) : canManage ? (
                    <button
                      type="button"
                      data-edit-field="description"
                      disabled={isBusy}
                      onClick={() => {
                        setDescription(project.description ?? '')
                        setEditingField('description')
                      }}
                      className="group flex w-full items-start justify-between gap-3 rounded-lg px-2 py-2 -mx-2 text-left transition hover:bg-muted/60 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring disabled:opacity-50"
                    >
                      <span
                        className={cn(
                          'whitespace-pre-wrap break-words text-sm leading-relaxed',
                          !project.description && 'text-muted-foreground',
                        )}
                      >
                        {project.description || t('noDescription')}
                      </span>
                      <Pencil
                        className="mt-1 size-3.5 shrink-0 text-muted-foreground opacity-0 transition group-hover:opacity-100 group-focus-visible:opacity-100"
                        aria-hidden="true"
                      />
                    </button>
                  ) : (
                    <p
                      className={cn(
                        'whitespace-pre-wrap break-words py-1 text-sm leading-relaxed',
                        !project.description && 'text-muted-foreground',
                      )}
                    >
                      {project.description || t('noDescription')}
                    </p>
                  )}
                </div>

                <div className="space-y-3 border-t pt-5">
                  <div className="flex items-center justify-between">
                    <p className="text-xs font-medium text-muted-foreground">{t('propertiesTitle')}</p>
                    {canManage && (
                      <Tooltip>
                        <TooltipTrigger
                          render={
                            <span className={isBusy || propertyLimitReached ? 'inline-flex cursor-not-allowed' : 'inline-flex'}>
                              <Button
                                type="button"
                                variant="ghost"
                                size="icon"
                                data-add-trigger="property"
                                aria-label={t('addProperty')}
                                className="size-7 text-muted-foreground hover:text-foreground"
                                disabled={isBusy || propertyLimitReached}
                                onClick={() => {
                                  resetPropertyForm()
                                  setAddPropertyOpen(true)
                                }}
                              >
                                <Plus className="size-3.5" aria-hidden="true" />
                              </Button>
                            </span>
                          }
                        />
                        <TooltipContent>{t('addProperty')}</TooltipContent>
                      </Tooltip>
                    )}
                  </div>
                  {canManage && propertyLimitReached && (
                    <p className="text-xs text-muted-foreground">
                      {t('propertyLimitReached', { max: MAX_CUSTOM_PROPERTIES })}
                    </p>
                  )}
                  <dl className="space-y-2.5 text-sm">
                    <div className="flex items-center gap-4">
                      <dt className="w-24 shrink-0 truncate text-xs text-muted-foreground">
                        {t('createdAtLabel')}
                      </dt>
                      <dd className="min-w-0 flex-1 truncate text-xs tabular-nums text-foreground">
                        {formatDateTime(project.created_at)}
                      </dd>
                    </div>
                    <div className="flex items-center gap-4">
                      <dt className="w-24 shrink-0 truncate text-xs text-muted-foreground">
                        {t('updatedAtLabel')}
                      </dt>
                      <dd className="min-w-0 flex-1 truncate text-xs tabular-nums text-foreground">
                        {formatDateTime(project.updated_at)}
                      </dd>
                    </div>
                    {customProperties.map((prop, index) => (
                      <div key={`${prop.id}-${index}`} className="group flex items-start gap-4">
                        <dt className="w-24 shrink-0 truncate pt-0.5 text-xs text-muted-foreground" title={prop.key}>
                          {prop.key}
                        </dt>
                        <dd className="min-w-0 flex-1">
                          {prop.type === 'tags' ? (
                            Array.isArray(prop.value) && prop.value.length > 0 ? (
                              <div className="flex flex-wrap gap-1">
                                {prop.value.map((tag, tagIndex) => (
                                  <span
                                    key={`${tag}-${tagIndex}`}
                                    className="rounded-md bg-muted px-2 py-0.5 text-[11px] font-medium text-foreground"
                                  >
                                    {tag}
                                  </span>
                                ))}
                              </div>
                            ) : (
                              <span className="text-xs text-muted-foreground">{t('propertyEmptyValue')}</span>
                            )
                          ) : (
                            <span
                              className={cn(
                                'block text-xs',
                                prop.type === 'date'
                                  ? 'truncate tabular-nums'
                                  : 'whitespace-pre-wrap break-words leading-relaxed',
                                !prop.value && 'text-muted-foreground',
                              )}
                            >
                              {typeof prop.value === 'string' && prop.value
                                ? prop.value
                                : t('propertyEmptyValue')}
                            </span>
                          )}
                        </dd>
                        {canManage && (
                          <div className="flex shrink-0 items-center gap-0.5 transition [@media(hover:hover)]:opacity-0 [@media(hover:hover)]:group-hover:opacity-100 focus-within:opacity-100">
                            <Button
                              type="button"
                              variant="ghost"
                              size="icon"
                              aria-label={t('editProperty')}
                              className="size-6 shrink-0 text-muted-foreground hover:text-foreground"
                              disabled={isBusy}
                              onClick={() => openEditProperty(prop, index)}
                            >
                              <Pencil className="size-3" aria-hidden="true" />
                            </Button>
                            <Button
                              type="button"
                              variant="ghost"
                              size="icon"
                              aria-label={t('removeProperty')}
                              className="size-6 shrink-0 text-muted-foreground hover:bg-destructive/10 hover:text-destructive"
                              disabled={isBusy}
                              onClick={() => handleRemoveProperty(index)}
                            >
                              <Trash2 className="size-3" aria-hidden="true" />
                            </Button>
                          </div>
                        )}
                      </div>
                    ))}
                  </dl>
                </div>
              </div>

              {canManage && (
                <div className="mt-8 flex justify-end border-t pt-4">
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    disabled={isBusy}
                    className="text-destructive hover:bg-destructive/10 hover:text-destructive"
                    onClick={() => {
                      setConfirmName('')
                      setDeleteOpen(true)
                    }}
                  >
                    <Trash2 className="mr-1.5 size-4" aria-hidden="true" />
                    {t('deleteProject')}
                  </Button>
                </div>
              )}
            </TabsContent>

            <TabsContent
              value="members"
              className="mt-0 flex min-h-0 flex-1 flex-col"
            >
              <div className="shrink-0 flex items-center gap-2 px-6 pt-4 pb-2">
                <div className="relative min-w-0 flex-1">
                  <Search
                    className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground"
                    aria-hidden="true"
                  />
                  <Input
                    value={memberListQuery}
                    onChange={event => setMemberListQuery(event.target.value)}
                    placeholder={t('searchMembers')}
                    aria-label={t('searchMembers')}
                    className="h-9 pl-8 text-sm"
                  />
                </div>
                {canManage && (
                  <Tooltip>
                    <TooltipTrigger
                      render={
                        <span className={isBusy ? 'inline-flex shrink-0 cursor-not-allowed' : 'inline-flex shrink-0'}>
                          <Button
                            type="button"
                            variant="ghost"
                            size="icon"
                            data-add-trigger="member"
                            aria-label={t('addMember')}
                            className="size-9 shrink-0"
                            disabled={isBusy}
                            onClick={() => {
                              setMemberSearch('')
                              setSelectedUserIds([])
                              setAddMemberOpen(true)
                            }}
                          >
                            <UserPlus className="size-4" aria-hidden="true" />
                          </Button>
                        </span>
                      }
                    />
                    <TooltipContent>{t('addMember')}</TooltipContent>
                  </Tooltip>
                )}
              </div>
              <div className="min-h-0 flex-1 overflow-y-auto px-6 py-2">
                {filteredMembers.length === 0 ? (
                  <div className="flex flex-col items-center justify-center rounded-xl border border-dashed px-4 py-10 text-center">
                    <Search className="size-6 text-muted-foreground/70" aria-hidden="true" />
                    <p className="mt-2 text-xs text-muted-foreground">{t('noMatchingMembers')}</p>
                  </div>
                ) : (
                  <ul className="divide-y divide-border/60">
                  {filteredMembers.map(member => (
                    <li
                      key={member.id}
                      className="flex items-center gap-3 rounded-lg px-2 py-2.5 -mx-2 transition hover:bg-muted/40"
                    >
                      <Avatar className="size-8 shrink-0">
                        {isImageUrl(member.avatar_url) && (
                          <AvatarImage src={member.avatar_url} alt="" className="object-cover" />
                        )}
                        <AvatarFallback className="bg-muted text-xs font-medium text-foreground">
                          {getInitials(member.username)}
                        </AvatarFallback>
                      </Avatar>
                      <div className="min-w-0 flex-1">
                        <p className="truncate text-sm font-medium">{member.username}</p>
                        <p className="truncate text-xs text-muted-foreground">{member.email}</p>
                      </div>
                      {canManage ? (
                        <div className="flex shrink-0 items-center gap-1">
                          <Select
                            value={member.role}
                            onValueChange={value =>
                              void run(() =>
                                colslandApi.updateMemberRole(
                                  project.id,
                                  member.user_id,
                                  value as ProjectRole,
                                ),
                              )
                            }
                          >
                            <SelectTrigger className="h-8 w-24 text-xs" aria-label={t('memberRole')}>
                              <SelectValue>{roleLabel(member.role)}</SelectValue>
                            </SelectTrigger>
                            <SelectContent>
                              <SelectItem value="owner">{t('roleOwner')}</SelectItem>
                              <SelectItem value="editor">{t('roleEditor')}</SelectItem>
                              <SelectItem value="viewer">{t('roleViewer')}</SelectItem>
                            </SelectContent>
                          </Select>
                          <Button
                            variant="ghost"
                            size="icon"
                            className="size-8 text-muted-foreground hover:bg-destructive/10 hover:text-destructive"
                            aria-label={t('removeMember')}
                            disabled={isBusy}
                            onClick={() =>
                              void run(() =>
                                colslandApi.removeMember(project.id, member.user_id),
                              )
                            }
                          >
                            <Trash2 className="size-3.5" aria-hidden="true" />
                          </Button>
                        </div>
                      ) : (
                        <span className="shrink-0 rounded-full bg-muted px-2.5 py-0.5 text-[11px] font-medium text-muted-foreground">
                          {roleLabel(member.role)}
                        </span>
                      )}
                    </li>
                  ))}
                </ul>
                )}
              </div>
            </TabsContent>

            <TabsContent
              value="agents"
              className="mt-0 flex min-h-0 flex-1 flex-col"
            >
              <div className="shrink-0 flex items-center gap-2 px-6 pt-4 pb-2">
                <div className="relative min-w-0 flex-1">
                  <Search
                    className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground"
                    aria-hidden="true"
                  />
                  <Input
                    value={agentListQuery}
                    onChange={event => setAgentListQuery(event.target.value)}
                    placeholder={t('searchAgents')}
                    aria-label={t('searchAgents')}
                    className="h-9 pl-8 text-sm"
                  />
                </div>
                {canManage && availableAgents.length > 0 && (
                  <Tooltip>
                    <TooltipTrigger
                      render={
                        <span className={isBusy ? 'inline-flex shrink-0 cursor-not-allowed' : 'inline-flex shrink-0'}>
                          <Button
                            type="button"
                            variant="ghost"
                            size="icon"
                            data-add-trigger="agent"
                            aria-label={t('addAgent')}
                            className="size-9 shrink-0"
                            disabled={isBusy}
                            onClick={() => {
                              setSelectedAgentIds([])
                              setAgentSearch('')
                              setAddAgentOpen(true)
                            }}
                          >
                            <Plus className="size-4" aria-hidden="true" />
                          </Button>
                        </span>
                      }
                    />
                    <TooltipContent>{t('addAgent')}</TooltipContent>
                  </Tooltip>
                )}
              </div>
              <div className="min-h-0 flex-1 overflow-y-auto px-6 py-2">
                {project.agents.length === 0 ? (
                  <div className="flex flex-col items-center justify-center rounded-xl border border-dashed px-4 py-10 text-center">
                    <Bot className="size-6 text-muted-foreground/70" aria-hidden="true" />
                    <p className="mt-2 text-xs text-muted-foreground">{t('noAgents')}</p>
                  </div>
                ) : filteredAgents.length === 0 ? (
                  <div className="flex flex-col items-center justify-center rounded-xl border border-dashed px-4 py-10 text-center">
                    <Search className="size-6 text-muted-foreground/70" aria-hidden="true" />
                    <p className="mt-2 text-xs text-muted-foreground">{t('noMatchingAgents')}</p>
                  </div>
                ) : (
                  <ul className="divide-y divide-border/60">
                    {filteredAgents.map(agent => {
                      const published = agent.status === 'published'
                      const displayIcon = (agent.icon || agent.avatar_url || '').trim()
                      return (
                        <li
                          key={agent.id}
                          className="flex items-center gap-3 rounded-lg px-2 py-2.5 -mx-2 transition hover:bg-muted/40"
                        >
                          <Avatar className="size-8 shrink-0 rounded-lg after:hidden">
                            {isImageUrl(displayIcon) && (
                              <AvatarImage src={displayIcon} alt="" className="rounded-[inherit] object-cover" />
                            )}
                            <AvatarFallback className="rounded-[inherit] bg-muted text-base leading-none text-muted-foreground">
                              {displayIcon && !isImageUrl(displayIcon) ? (
                                <span aria-hidden="true">{displayIcon}</span>
                              ) : (
                                <Bot className="size-4" aria-hidden="true" />
                              )}
                            </AvatarFallback>
                          </Avatar>
                          <div className="min-w-0 flex-1">
                            <p className="truncate text-sm font-medium">{agent.name}</p>
                            <p className="mt-0.5 flex items-center gap-1.5 text-xs text-muted-foreground">
                              <span
                                className={cn(
                                  'size-1.5 shrink-0 rounded-full',
                                  published ? 'bg-emerald-500' : 'bg-muted-foreground/40',
                                )}
                                aria-hidden="true"
                              />
                              <span className="truncate">
                                {published ? t('agentPublished') : t('agentOffline')}
                              </span>
                            </p>
                          </div>
                          {canManage && (
                            <Button
                              variant="ghost"
                              size="icon"
                              className="size-8 shrink-0 text-muted-foreground hover:bg-destructive/10 hover:text-destructive"
                              aria-label={t('removeAgent')}
                              disabled={isBusy}
                              onClick={() =>
                                void run(() =>
                                  colslandApi.removeAgent(project.id, agent.agent_id),
                                )
                              }
                            >
                              <Trash2 className="size-3.5" aria-hidden="true" />
                            </Button>
                          )}
                        </li>
                      )
                    })}
                  </ul>
                )}
              </div>
            </TabsContent>
          </Tabs>
        </SheetContent>
      </Sheet>

      <Dialog
        open={addMemberOpen}
        onOpenChange={nextOpen => {
          if (busy) return
          setAddMemberOpen(nextOpen)
          if (!nextOpen) {
            setMemberSearch('')
            setSelectedUserIds([])
          }
        }}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t('addMember')}</DialogTitle>
          </DialogHeader>
          <div className="space-y-3">
            <div className="flex items-center gap-2">
              <div className="relative min-w-0 flex-1">
                <Search
                  className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground"
                  aria-hidden="true"
                />
                <Input
                  value={memberSearch}
                  onChange={event => setMemberSearch(event.target.value)}
                  placeholder={t('searchTeamMembers')}
                  aria-label={t('searchTeamMembers')}
                  autoFocus
                  className="h-9 pl-8"
                />
              </div>
              <Button
                type="button"
                className="h-9 shrink-0"
                disabled={selectedUserIds.length === 0 || isBusy}
                onClick={async () => {
                  const saved = await run(() =>
                    colslandApi.addMembers(project.id, selectedUserIds, 'editor'),
                  )
                  if (saved) {
                    setSelectedUserIds([])
                    setMemberSearch('')
                    setAddMemberOpen(false)
                  }
                }}
              >
                {busy && <Loader2 className="mr-1.5 size-4 animate-spin" aria-hidden="true" />}
                {selectedUserIds.length > 0 ? `${t('add')} (${selectedUserIds.length})` : t('add')}
              </Button>
            </div>

            {memberCandidates.length === 0 ? (
              <div className="flex flex-col items-center justify-center rounded-lg border border-dashed px-4 py-8 text-center">
                <Search className="size-5 text-muted-foreground/70" aria-hidden="true" />
                <p className="mt-2 text-xs text-muted-foreground">{t('noMatchingMembers')}</p>
              </div>
            ) : (
              <ul
                role="group"
                aria-label={t('selectTeamMember')}
                className="max-h-64 space-y-0.5 overflow-y-auto pr-1"
              >
                {memberCandidates.map(member => {
                  const selected = selectedUserIds.includes(member.user_id)
                  return (
                    <li key={member.user_id}>
                      <button
                        type="button"
                        aria-pressed={selected}
                        data-candidate-member={member.user_id}
                        disabled={isBusy}
                        onClick={() =>
                          setSelectedUserIds(prev =>
                            selected
                              ? prev.filter(id => id !== member.user_id)
                              : [...prev, member.user_id],
                          )
                        }
                        className={cn(
                          'flex w-full items-center gap-3 rounded-lg px-2.5 py-2 text-left transition hover:bg-muted/60 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring disabled:opacity-50',
                          selected && 'bg-muted',
                        )}
                      >
                        <Avatar className="size-8 shrink-0">
                          {isImageUrl(member.avatar_url) && (
                            <AvatarImage src={member.avatar_url} alt="" className="object-cover" />
                          )}
                          <AvatarFallback className="bg-background text-xs font-medium text-foreground">
                            {getInitials(member.username)}
                          </AvatarFallback>
                        </Avatar>
                        <div className="min-w-0 flex-1">
                          <p className="truncate text-sm font-medium">{member.username}</p>
                          <p className="truncate text-xs text-muted-foreground">{member.email}</p>
                        </div>
                        {selected && (
                          <Check className="size-4 shrink-0 text-primary" aria-hidden="true" />
                        )}
                      </button>
                    </li>
                  )
                })}
              </ul>
            )}
          </div>
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={isBusy}
              onClick={() => {
                setAddMemberOpen(false)
                setMemberSearch('')
                setSelectedUserIds([])
              }}
            >
              {t('cancel')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog
        open={addAgentOpen}
        onOpenChange={nextOpen => {
          if (busy) return
          setAddAgentOpen(nextOpen)
          if (!nextOpen) {
            setAgentSearch('')
            setSelectedAgentIds([])
          }
        }}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t('addAgent')}</DialogTitle>
          </DialogHeader>
          <div className="space-y-3">
            <div className="flex items-center gap-2">
              <div className="relative min-w-0 flex-1">
                <Search
                  className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground"
                  aria-hidden="true"
                />
                <Input
                  value={agentSearch}
                  onChange={event => setAgentSearch(event.target.value)}
                  placeholder={t('searchAgents')}
                  aria-label={t('searchAgents')}
                  autoFocus
                  className="h-9 pl-8"
                />
              </div>
              <Button
                type="button"
                className="h-9 shrink-0"
                disabled={selectedAgentIds.length === 0 || isBusy}
                onClick={async () => {
                  const saved = await run(() =>
                    colslandApi.addAgents(project.id, selectedAgentIds),
                  )
                  if (saved) {
                    setSelectedAgentIds([])
                    setAgentSearch('')
                    setAddAgentOpen(false)
                  }
                }}
              >
                {busy && <Loader2 className="mr-1.5 size-4 animate-spin" aria-hidden="true" />}
                {selectedAgentIds.length > 0 ? `${t('add')} (${selectedAgentIds.length})` : t('add')}
              </Button>
            </div>

            {agentCandidates.length === 0 ? (
              <div className="flex flex-col items-center justify-center rounded-lg border border-dashed px-4 py-8 text-center">
                <Search className="size-5 text-muted-foreground/70" aria-hidden="true" />
                <p className="mt-2 text-xs text-muted-foreground">{t('noMatchingAgents')}</p>
              </div>
            ) : (
              <ul
                role="group"
                aria-label={t('selectAgent')}
                className="max-h-64 space-y-0.5 overflow-y-auto pr-1"
              >
                {agentCandidates.map(agent => {
                  const selected = selectedAgentIds.includes(agent.id)
                  const displayIcon = (agent.icon || agent.avatar_url || '').trim()
                  return (
                    <li key={agent.id}>
                      <button
                        type="button"
                        aria-pressed={selected}
                        data-candidate-agent={agent.id}
                        disabled={isBusy}
                        onClick={() =>
                          setSelectedAgentIds(prev =>
                            selected
                              ? prev.filter(id => id !== agent.id)
                              : [...prev, agent.id],
                          )
                        }
                        className={cn(
                          'flex w-full items-center gap-3 rounded-lg px-2.5 py-2 text-left transition hover:bg-muted/60 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring disabled:opacity-50',
                          selected && 'bg-muted',
                        )}
                      >
                        <Avatar className="size-8 shrink-0 rounded-lg after:hidden">
                          {isImageUrl(displayIcon) && (
                            <AvatarImage src={displayIcon} alt="" className="rounded-[inherit] object-cover" />
                          )}
                          <AvatarFallback className="rounded-[inherit] bg-background text-base leading-none text-muted-foreground">
                            {displayIcon && !isImageUrl(displayIcon) ? (
                              <span aria-hidden="true">{displayIcon}</span>
                            ) : (
                              <Bot className="size-4" aria-hidden="true" />
                            )}
                          </AvatarFallback>
                        </Avatar>
                        <span className="min-w-0 flex-1 truncate text-sm font-medium">
                          {agent.name}
                        </span>
                        {selected && (
                          <Check className="size-4 shrink-0 text-primary" aria-hidden="true" />
                        )}
                      </button>
                    </li>
                  )
                })}
              </ul>
            )}
          </div>
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={isBusy}
              onClick={() => {
                setAddAgentOpen(false)
                setAgentSearch('')
                setSelectedAgentIds([])
              }}
            >
              {t('cancel')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog
        open={addPropertyOpen}
        onOpenChange={nextOpen => {
          if (busy) return
          setAddPropertyOpen(nextOpen)
          if (!nextOpen) {
            resetPropertyForm()
          }
        }}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{editingTarget !== null ? t('editProperty') : t('addProperty')}</DialogTitle>
          </DialogHeader>
          <form onSubmit={event => void handleSaveProperty(event)} className="space-y-4">
            {propertyError && (
              <p role="alert" className="text-xs text-destructive">
                {propertyError}
              </p>
            )}
            <div className="space-y-1.5">
              <label htmlFor="colsland-property-key" className="text-sm font-medium">
                {t('propertyKey')}
              </label>
              <Input
                id="colsland-property-key"
                aria-label={t('propertyKey')}
                value={propertyKey}
                onChange={event => setPropertyKey(event.target.value)}
                placeholder={t('propertyKeyPlaceholder')}
                maxLength={50}
                autoFocus
                disabled={isBusy}
              />
            </div>
            <div className="space-y-1.5">
              <label htmlFor="colsland-property-type" className="text-sm font-medium">
                {t('propertyType')}
              </label>
              <Select
                value={propertyType}
                onValueChange={value => {
                  setPropertyType((value as ProjectPropertyType) || 'text')
                  setPropertyValue('')
                }}
              >
                <SelectTrigger id="colsland-property-type" className="w-full" aria-label={t('propertyType')}>
                  <SelectValue>{propertyTypeLabel(propertyType)}</SelectValue>
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="text">{t('propertyTypeText')}</SelectItem>
                  <SelectItem value="date">{t('propertyTypeDate')}</SelectItem>
                  <SelectItem value="tags">{t('propertyTypeTags')}</SelectItem>
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1.5">
              <label htmlFor="colsland-property-value" className="text-sm font-medium">
                {t('propertyValue')}
              </label>
              {propertyType === 'date' ? (
                (() => {
                  const selectedDate = dueDateOnly(propertyValue) ?? undefined
                  const selectDate = (date: Date | undefined) => {
                    setPropertyValue(date ? localDateString(date) : '')
                    setPropertyDateOpen(false)
                  }
                  return (
                    <Popover open={propertyDateOpen} onOpenChange={setPropertyDateOpen}>
                      <PopoverTrigger
                        render={
                          <Button
                            id="colsland-property-value"
                            type="button"
                            variant="outline"
                            disabled={isBusy}
                            className="w-full min-w-0 justify-start gap-2 px-2.5 font-normal"
                          />
                        }
                      >
                        <CalendarIcon className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                        <span className={cn('truncate', !selectedDate && 'text-muted-foreground')}>
                          {selectedDate ? formatDate(selectedDate, locale) : t('propertyEmptyValue')}
                        </span>
                      </PopoverTrigger>
                      <PopoverContent
                        align="start"
                        className="w-auto max-w-[calc(100vw-2rem)] p-0"
                        aria-label={t('propertyValue')}
                      >
                        <Calendar
                          mode="single"
                          selected={selectedDate}
                          defaultMonth={selectedDate}
                          onSelect={selectDate}
                          locale={locale.startsWith('zh') ? zhCN : enUS}
                        />
                        {selectedDate && (
                          <div className="flex justify-end border-t p-2">
                            <Button type="button" size="sm" variant="ghost" onClick={() => selectDate(undefined)}>
                              {t('propertyEmptyValue')}
                            </Button>
                          </div>
                        )}
                      </PopoverContent>
                    </Popover>
                  )
                })()
              ) : (
                <Input
                  id="colsland-property-value"
                  type="text"
                  aria-label={t('propertyValue')}
                  value={propertyValue}
                  onChange={event => setPropertyValue(event.target.value)}
                  placeholder={propertyType === 'tags' ? t('propertyTagsPlaceholder') : undefined}
                  disabled={isBusy}
                />
              )}
            </div>
            <DialogFooter>
              <Button
                type="button"
                variant="outline"
                disabled={isBusy}
                onClick={() => {
                  setAddPropertyOpen(false)
                  resetPropertyForm()
                }}
              >
                {t('cancel')}
              </Button>
              <Button
                type="submit"
                disabled={!propertyKey.trim() || (editingTarget === null && propertyLimitReached) || isBusy}
              >
                {busy && <Loader2 className="mr-1.5 size-4 animate-spin" aria-hidden="true" />}
                {editingTarget !== null ? t('save') : t('add')}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      <Dialog
        open={deleteOpen}
        onOpenChange={nextOpen => {
          if (deleting) return
          setDeleteOpen(nextOpen)
          if (!nextOpen) setConfirmName('')
        }}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t('deleteProjectConfirmTitle')}</DialogTitle>
            <DialogDescription>
              {t('deleteProjectConfirmHint', { name: project.name })}
            </DialogDescription>
          </DialogHeader>
          <p className="text-xs leading-relaxed text-muted-foreground">
            {t('deleteProjectDescription')}
          </p>
          <Input
            id="colsland-delete-project-confirm"
            aria-label={t('deleteProjectConfirmHint', { name: project.name })}
            value={confirmName}
            onChange={event => setConfirmName(event.target.value)}
            placeholder={project.name}
            autoFocus
            disabled={deleting}
          />
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={deleting}
              onClick={() => {
                setDeleteOpen(false)
                setConfirmName('')
              }}
            >
              {t('cancel')}
            </Button>
            <Button
              type="button"
              variant="destructive"
              disabled={!canConfirmDelete || deleting}
              onClick={() => void handleDeleteProject()}
            >
              {deleting && <Loader2 className="mr-1.5 size-4 animate-spin" aria-hidden="true" />}
              {deleting ? t('deleting') : t('deleteProject')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  )
}
