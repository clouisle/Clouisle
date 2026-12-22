'use client'

import * as React from 'react'
import Link from '@/lib/link'
import Image from '@/lib/image'
import { useRouter } from '@/lib/navigation'
import { useTranslations } from '@/lib/i18n'
import { Bot, ClipboardList, FileText, FolderKanban, Plus } from 'lucide-react'
import { useTeam } from '@/contexts/team-context'
import { useOptionalColslandTransition } from '@/components/layout/colsland-transition'
import { colslandApi, type Project } from '@/lib/api'
import {
  readRecentColslandDocuments,
  type RecentColslandDocument,
} from '@/lib/colsland-recent'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { ColslandProjectCardSkeleton } from './route-loading'

export function ProjectHome() {
  const t = useTranslations('platform.colslandWorkspace')
  const todoT = useTranslations('platform.colslandTodo')
  const botT = useTranslations('platform.colslandBot')
  const router = useRouter()
  const transition = useOptionalColslandTransition()
  const { teams, currentTeam, setCurrentTeam, isLoading: teamsLoading } = useTeam()
  const [projects, setProjects] = React.useState<Project[]>([])
  const [loading, setLoading] = React.useState(false)
  const [error, setError] = React.useState<string | null>(null)
  const [createOpen, setCreateOpen] = React.useState(false)
  const [name, setName] = React.useState('')
  const [description, setDescription] = React.useState('')
  const [creating, setCreating] = React.useState(false)
  const [recent, setRecent] = React.useState<RecentColslandDocument[]>([])

  React.useEffect(() => {
    setRecent(readRecentColslandDocuments())
  }, [])

  React.useEffect(() => {
    if (!transition) return
    transition.registerPage(true)
    return () => transition.registerPage(false)
  }, [transition])

  const loadProjects = React.useCallback(async () => {
    if (!currentTeam) {
      setProjects([])
      return
    }
    setLoading(true)
    setError(null)
    try {
      const data = await colslandApi.listProjects({
        team_id: currentTeam.id,
        page_size: 100,
      })
      setProjects(data.items)
    } catch {
      setError(t('loadFailed'))
    } finally {
      setLoading(false)
    }
  }, [currentTeam, t])

  React.useEffect(() => {
    void loadProjects()
  }, [loadProjects])

  const createProject = async () => {
    if (!currentTeam || !name.trim()) return
    setCreating(true)
    try {
      const project = await colslandApi.createProject({
        team_id: currentTeam.id,
        name: name.trim(),
        description: description.trim() || null,
      })
      setCreateOpen(false)
      setName('')
      setDescription('')
      router.push(`/colsland/projects/${project.id}`)
    } catch {
      // The shared API client already surfaces the localized error.
    } finally {
      setCreating(false)
    }
  }

  return (
    <main className="min-h-screen bg-background">
      <div className="flex w-full flex-col gap-8 px-8 pb-36 pt-14">
        <header className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <p className="text-xs font-medium uppercase tracking-[0.2em] text-muted-foreground">
              Colsland
            </p>
            <h1 className="mt-1 text-3xl font-semibold tracking-tight">{t('homeTitle')}</h1>
            <p className="mt-2 max-w-2xl text-sm text-muted-foreground">{t('homeSubtitle')}</p>
          </div>
          <div className="flex items-center gap-2">
            <Button variant="outline" render={<Link href="/colsland/bot" />} nativeButton={false}>
              <Bot className="mr-2 size-4" aria-hidden="true" />
              {botT('entry')}
            </Button>
            <Button variant="outline" render={<Link href="/colsland/todo" />} nativeButton={false}>
              <ClipboardList className="mr-2 size-4" aria-hidden="true" />
              {todoT('title')}
            </Button>
            {teams.length > 1 && (
              <Select
                value={currentTeam?.id}
                onValueChange={value => {
                  const team = teams.find(item => item.id === value)
                  if (team) setCurrentTeam(team)
                }}
              >
                <SelectTrigger className="w-44" aria-label={t('teamLabel')}>
                  <SelectValue>
                    {teams.find(team => team.id === currentTeam?.id)?.name ??
                      t('teamLabel')}
                  </SelectValue>
                </SelectTrigger>
                <SelectContent>
                  {teams.map(team => (
                    <SelectItem key={team.id} value={team.id}>
                      {team.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            )}
            <Button onClick={() => setCreateOpen(true)} disabled={!currentTeam}>
              <Plus className="mr-2 size-4" aria-hidden="true" />
              {t('newProject')}
            </Button>
          </div>
        </header>

        {recent.length > 0 && (
          <section aria-labelledby="colsland-recent-heading">
            <h2 id="colsland-recent-heading" className="text-sm font-medium">
              {t('recentDocuments')}
            </h2>
            <div className="mt-3 flex flex-wrap gap-2">
              {recent.map(item => (
                <Link
                  key={item.documentId}
                  href={`/colsland/projects/${item.projectId}/documents/${item.documentId}`}
                  className="flex max-w-full items-center gap-2 rounded-full border bg-card px-3 py-1.5 text-xs text-muted-foreground transition hover:text-foreground"
                >
                  <FileText className="size-3.5" aria-hidden="true" />
                  <span className="truncate">{item.title || t('untitled')}</span>
                  <span aria-hidden="true">·</span>
                  <span className="truncate">{item.projectName}</span>
                </Link>
              ))}
            </div>
          </section>
        )}

        <section aria-labelledby="colsland-projects-heading">
          <div className="flex items-center justify-between">
            <h2 id="colsland-projects-heading" className="text-sm font-medium">
              {t('projectsTitle')}
            </h2>
          </div>

          {teamsLoading || loading ? (
            <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
              {[0, 1, 2, 3].map(index => (
                <ColslandProjectCardSkeleton key={index} />
              ))}
            </div>
          ) : error ? (
            <div className="mt-4 rounded-2xl border border-dashed p-8 text-center text-sm text-muted-foreground">
              <p>{error}</p>
              <Button variant="outline" className="mt-3" onClick={() => void loadProjects()}>
                {t('retry')}
              </Button>
            </div>
          ) : projects.length === 0 ? (
            <div className="mt-4 flex flex-col items-center rounded-2xl border border-dashed px-6 py-14 text-center">
              <FolderKanban className="size-8 text-muted-foreground" aria-hidden="true" />
              <p className="mt-4 text-sm font-medium">{t('emptyTitle')}</p>
              <p className="mt-1 max-w-md text-xs text-muted-foreground">{t('emptyDescription')}</p>
              <Button className="mt-5" onClick={() => setCreateOpen(true)} disabled={!currentTeam}>
                <Plus className="mr-2 size-4" aria-hidden="true" />
                {t('newProject')}
              </Button>
            </div>
          ) : (
            <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
              {projects.map(project => (
                <Card
                  key={project.id}
                  size="sm"
                  className="group relative h-36 py-0! transition-shadow hover:shadow-md"
                >
                  <Link
                    href={`/colsland/projects/${project.id}`}
                    className="flex h-full flex-col justify-between px-2.5 py-3"
                  >
                    <div className="flex items-start gap-2">
                      <div className="relative flex size-8 shrink-0 items-center justify-center overflow-hidden rounded-lg bg-primary/10 text-primary">
                        {project.icon && /^(https?:\/\/|\/)/i.test(project.icon) ? (
                          <Image
                            src={project.icon}
                            alt=""
                            fill
                            unoptimized
                            className="object-cover"
                          />
                        ) : (
                          <FolderKanban className="size-4" aria-hidden="true" />
                        )}
                      </div>
                      <div className="min-w-0 flex-1">
                        <h3 className="truncate text-sm font-medium">{project.name}</h3>
                        <p className="mt-0.5 line-clamp-2 text-xs leading-relaxed text-muted-foreground">
                          {project.description || t('noDescription')}
                        </p>
                      </div>
                    </div>
                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-t pt-1.5 text-[11px] text-muted-foreground">
                      <span>{t('documentCount', { count: project.document_count })}</span>
                      <span>{t('assetCount', { count: project.asset_count })}</span>
                      <span>{t('memberCount', { count: project.member_count })}</span>
                      <span className="ml-auto rounded-full border px-2 py-0.5">
                        {project.my_role === 'owner'
                          ? t('roleOwner')
                          : project.my_role === 'editor'
                            ? t('roleEditor')
                            : t('roleViewer')}
                      </span>
                    </div>
                  </Link>
                </Card>
              ))}
            </div>
          )}
        </section>
      </div>

      <Dialog open={createOpen} onOpenChange={setCreateOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t('createTitle')}</DialogTitle>
            <DialogDescription>{t('createDescription')}</DialogDescription>
          </DialogHeader>
          <div className="space-y-4">
            <div className="space-y-1.5">
              <label htmlFor="colsland-project-name" className="text-sm font-medium">
                {t('projectName')}
              </label>
              <Input
                id="colsland-project-name"
                value={name}
                onChange={event => setName(event.target.value)}
                maxLength={100}
                autoFocus
                placeholder={t('projectNamePlaceholder')}
              />
            </div>
            <div className="space-y-1.5">
              <label htmlFor="colsland-project-description" className="text-sm font-medium">
                {t('projectDescription')}
              </label>
              <Textarea
                id="colsland-project-description"
                value={description}
                onChange={event => setDescription(event.target.value)}
                maxLength={500}
                rows={3}
              />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setCreateOpen(false)}>
              {t('cancel')}
            </Button>
            <Button onClick={() => void createProject()} disabled={!name.trim() || creating}>
              {creating ? t('creating') : t('create')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </main>
  )
}
