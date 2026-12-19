'use client'

import * as React from 'react'
import { useTranslations } from '@/lib/i18n'
import Link from '@/lib/link'
import { Skeleton } from '@/components/ui/skeleton'
import { Check, ChevronsUpDown, Users, Settings } from 'lucide-react'
import { useTeam } from '@/contexts/team-context'
import { usePermissions } from '@/hooks/use-permissions'
import { Avatar, AvatarFallback, AvatarImage } from '@/components/ui/avatar'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'

export function TeamSwitcher() {
  const t = useTranslations('platform')
  const { teams, currentTeam, isLoading, setCurrentTeam } = useTeam()
  const { hasPermission, isSuperuser } = usePermissions()

  // 获取团队名称首字母
  const getInitials = (name: string) => {
    return name
      .split(' ')
      .map((n) => n[0])
      .join('')
      .toUpperCase()
      .slice(0, 2)
  }

  if (isLoading) {
    return (
      <Button variant="ghost" size="sm" className="gap-2 h-8 px-2" disabled>
        <Skeleton className="h-5 w-5 rounded" />
        <span className="text-muted-foreground">...</span>
      </Button>
    )
  }

  if (!currentTeam) {
    return null
  }
  const isTeamAdmin = currentTeam.role === 'owner' || currentTeam.role === 'admin'
  const canManageCurrentTeam = isSuperuser || (isTeamAdmin && hasPermission('team:manage'))
  const canAccessAdminTeams = isSuperuser || hasPermission('admin:team:read')
  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        render={(props) => (
          <Button {...props} variant="ghost" size="sm" className="gap-2 h-8 px-2 cursor-pointer">
            <Avatar className="h-6 w-6 rounded">
              <AvatarImage src={currentTeam.avatar_url || undefined} alt={currentTeam.name} />
              <AvatarFallback className="rounded text-xs">
                {getInitials(currentTeam.name)}
              </AvatarFallback>
            </Avatar>
            <span className="max-w-24 sm:max-w-28 md:max-w-32 lg:max-w-40 xl:max-w-56 truncate font-medium hidden sm:inline">
              {currentTeam.name}
            </span>
            <ChevronsUpDown className="h-3.5 w-3.5 opacity-50" />
          </Button>
        )}
      />
      <DropdownMenuContent align="start" className="w-[220px]">
        <div className="px-2 py-1.5 text-xs font-medium text-muted-foreground">
          {t('teams')}
        </div>
        {teams.map((team) => (
          <DropdownMenuItem
            key={team.id}
            onClick={() => setCurrentTeam(team)}
            className="gap-2 cursor-pointer"
          >
            <Avatar className="h-5 w-5 rounded">
              <AvatarImage src={team.avatar_url || undefined} alt={team.name} />
              <AvatarFallback className="rounded text-[10px]">
                {getInitials(team.name)}
              </AvatarFallback>
            </Avatar>
            <span className="flex-1 truncate">{team.name}</span>
            {team.id === currentTeam.id && (
              <Check className="h-4 w-4 text-primary" />
            )}
          </DropdownMenuItem>
        ))}
        {canManageCurrentTeam && <DropdownMenuSeparator />}
        {canManageCurrentTeam && (
          <DropdownMenuItem
            render={(props) => (
              <Link {...props} href="/app/team">
                <Settings className="h-4 w-4" />
                {t('manageCurrentTeam')}
              </Link>
            )}
          />
        )}
        {canAccessAdminTeams && (
          <DropdownMenuItem
            render={(props) => (
              <Link {...props} href="/teams">
                <Users className="h-4 w-4" />
                {t('manageTeams')}
              </Link>
            )}
          />
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
