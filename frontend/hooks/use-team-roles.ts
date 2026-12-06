'use client'

import * as React from 'react'

import { teamsApi, type TeamMember } from '@/lib/api'

const CACHE_MS = 60_000
const cache = new Map<
  string,
  { promise: Promise<Map<string, TeamMember['role']>>; at: number }
>()

function loadRoles(teamId: string): Promise<Map<string, TeamMember['role']>> {
  const cached = cache.get(teamId)
  if (cached && Date.now() - cached.at < CACHE_MS) return cached.promise
  const promise = teamsApi
    .getTeam(teamId)
    .then(team => new Map(team.members.map(member => [member.user_id, member.role] as const)))
    .catch(() => {
      cache.delete(teamId)
      return new Map<string, TeamMember['role']>()
    })
  cache.set(teamId, { promise, at: Date.now() })
  return promise
}

/**
 * Resolve each team member's team role for profile cards.
 *
 * The project roster only carries the project role, so this fetches the team
 * once and shares the result across the presence bar and mention cards.
 * Failures leave the caller's fallback label in place.
 */
export function useTeamRoles(teamId?: string) {
  const [roles, setRoles] = React.useState<Map<string, TeamMember['role']>>(
    new Map(),
  )

  React.useEffect(() => {
    if (!teamId) return
    let cancelled = false
    void loadRoles(teamId).then(result => {
      if (!cancelled) setRoles(result)
    })
    return () => {
      cancelled = true
    }
  }, [teamId])

  return roles
}
