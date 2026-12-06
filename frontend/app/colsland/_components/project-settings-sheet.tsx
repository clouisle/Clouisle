'use client'

import * as React from 'react'
import { useTranslations } from '@/lib/i18n'
import { Bot, FolderKanban, Trash2, UserPlus } from 'lucide-react'
import { useWorkspace } from './workspace-context'
import { colslandApi, teamsApi, type AvailableAgent, type ProjectRole } from '@/lib/api'
import type { TeamMember } from '@/lib/api/teams'
import { Button } from '@/components/ui/button'
import { ImageUpload } from '@/components/ui/image-upload'
import { Input } from '@/components/ui/input'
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

export function ProjectSettingsSheet({
  open,
  onOpenChange,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const t = useTranslations('platform.colslandWorkspace')
  const { project, canManage, refreshProject } = useWorkspace()
  const [teamMembers, setTeamMembers] = React.useState<TeamMember[]>([])
  const [availableAgents, setAvailableAgents] = React.useState<AvailableAgent[]>([])
  const [selectedUserId, setSelectedUserId] = React.useState('')
  const [selectedAgentId, setSelectedAgentId] = React.useState('')
  const [memberSearch, setMemberSearch] = React.useState('')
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

  if (!project) return null

  const memberCandidates = teamMembers.filter(
    member =>
      !project.members.some(item => item.user_id === member.user_id) &&
      (!memberSearch.trim() ||
        member.username.toLowerCase().includes(memberSearch.trim().toLowerCase()) ||
        member.email.toLowerCase().includes(memberSearch.trim().toLowerCase())),
  )

  const selectedMember = teamMembers.find(
    member => member.user_id === selectedUserId,
  )
  const selectedAgent = availableAgents.find(
    agent => agent.id === selectedAgentId,
  )
  const roleLabel = (role: string) =>
    role === 'owner'
      ? t('roleOwner')
      : role === 'editor'
        ? t('roleEditor')
        : t('roleViewer')

  const run = async (action: () => Promise<unknown>) => {
    setBusy(true)
    try {
      await action()
      await Promise.all([refreshProject(), load()])
    } catch {
      // The API client surfaces the localized error.
    } finally {
      setBusy(false)
    }
  }

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent className="w-full sm:max-w-lg">
        <SheetHeader>
          <SheetTitle>{t('projectSettings')}</SheetTitle>
          <SheetDescription>{project.name}</SheetDescription>
        </SheetHeader>

        {canManage && (
          <section className="space-y-2 px-4" aria-labelledby="project-logo-heading">
            <h3 id="project-logo-heading" className="text-sm font-medium">{t('projectLogo')}</h3>
            <ImageUpload
              value={project.icon && /^(https?:\/\/|\/)/i.test(project.icon) ? project.icon : undefined}
              onChange={url => void run(() => colslandApi.updateProject(project.id, { icon: url || null }))}
              category="icons"
              previewSize="sm"
              placeholder={<FolderKanban className="size-6 text-muted-foreground" aria-hidden="true" />}
              autoCleanup={false}
              disabled={busy}
            />
          </section>
        )}

        <Tabs defaultValue="members" className="mt-6 px-4">
          <TabsList className="grid w-full grid-cols-2">
            <TabsTrigger value="members">
              {t('membersTab', { count: project.members.length })}
            </TabsTrigger>
            <TabsTrigger value="agents">
              {t('agentsTab', { count: project.agents.length })}
            </TabsTrigger>
          </TabsList>

          <TabsContent value="members" className="mt-4 space-y-4">
            {canManage && (
              <div className="space-y-2 rounded-xl border p-3">
                <p className="text-xs font-medium">{t('addMember')}</p>
                <Input
                  value={memberSearch}
                  onChange={event => setMemberSearch(event.target.value)}
                  placeholder={t('searchTeamMembers')}
                  aria-label={t('searchTeamMembers')}
                />
                <div className="flex gap-2">
                  <Select value={selectedUserId} onValueChange={value => setSelectedUserId(value ?? '')}>
                    <SelectTrigger className="min-w-0 flex-1" aria-label={t('selectTeamMember')}>
                      <SelectValue>
                        {selectedMember?.username ?? t('selectTeamMember')}
                      </SelectValue>
                    </SelectTrigger>
                    <SelectContent>
                      {memberCandidates.map(member => (
                        <SelectItem key={member.user_id} value={member.user_id}>
                          {member.username} · {member.email}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  <Button
                    disabled={!selectedUserId || busy}
                    onClick={() =>
                      void run(async () => {
                        await colslandApi.addMembers(project.id, [selectedUserId], 'editor')
                        setSelectedUserId('')
                      })
                    }
                  >
                    <UserPlus className="mr-1.5 size-4" aria-hidden="true" />
                    {t('add')}
                  </Button>
                </div>
              </div>
            )}

            <ul className="divide-y rounded-xl border">
              {project.members.map(member => (
                <li key={member.id} className="flex items-center gap-3 p-3">
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-sm font-medium">{member.username}</p>
                    <p className="truncate text-[11px] text-muted-foreground">{member.email}</p>
                  </div>
                  {canManage ? (
                    <>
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
                        <SelectTrigger className="w-28" aria-label={t('memberRole')}>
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
                        aria-label={t('removeMember')}
                        disabled={busy}
                        onClick={() =>
                          void run(() =>
                            colslandApi.removeMember(project.id, member.user_id),
                          )
                        }
                      >
                        <Trash2 className="size-4" aria-hidden="true" />
                      </Button>
                    </>
                  ) : (
                    <span className="text-xs text-muted-foreground">
                      {roleLabel(member.role)}
                    </span>
                  )}
                </li>
              ))}
            </ul>
          </TabsContent>

          <TabsContent value="agents" className="mt-4 space-y-4">
            {canManage && availableAgents.length > 0 && (
              <div className="flex gap-2 rounded-xl border p-3">
                <Select value={selectedAgentId} onValueChange={value => setSelectedAgentId(value ?? '')}>
                  <SelectTrigger className="min-w-0 flex-1" aria-label={t('selectAgent')}>
                    <SelectValue>
                      {selectedAgent?.name ?? t('selectAgent')}
                    </SelectValue>
                  </SelectTrigger>
                  <SelectContent>
                    {availableAgents.map(agent => (
                      <SelectItem key={agent.id} value={agent.id}>
                        {agent.name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <Button
                  disabled={!selectedAgentId || busy}
                  onClick={() =>
                    void run(async () => {
                      await colslandApi.addAgents(project.id, [selectedAgentId])
                      setSelectedAgentId('')
                    })
                  }
                >
                  {t('add')}
                </Button>
              </div>
            )}

            <ul className="divide-y rounded-xl border">
              {project.agents.length === 0 && (
                <li className="p-4 text-xs text-muted-foreground">{t('noAgents')}</li>
              )}
              {project.agents.map(agent => (
                <li key={agent.id} className="flex items-center gap-3 p-3">
                  <Bot className="size-4 text-muted-foreground" aria-hidden="true" />
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-sm font-medium">{agent.name}</p>
                    <p className="truncate text-[11px] text-muted-foreground">
                      {agent.status === 'published' ? t('agentPublished') : t('agentOffline')}
                    </p>
                  </div>
                  {canManage && (
                    <Button
                      variant="ghost"
                      size="icon"
                      aria-label={t('removeAgent')}
                      disabled={busy}
                      onClick={() =>
                        void run(() =>
                          colslandApi.removeAgent(project.id, agent.agent_id),
                        )
                      }
                    >
                      <Trash2 className="size-4" aria-hidden="true" />
                    </Button>
                  )}
                </li>
              ))}
            </ul>
          </TabsContent>
        </Tabs>
      </SheetContent>
    </Sheet>
  )
}
