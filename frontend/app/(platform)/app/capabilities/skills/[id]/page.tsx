'use client'

import { useEffect } from 'react'
import { useParams, useRouter } from '@/lib/navigation'
import { SkillDetailClient } from '@/components/skill-detail-client'
import { useTeam } from '@/contexts/team-context'

export default function PlatformSkillDetailPage() {
  const { id = '' } = useParams<{ id: string }>()
  const router = useRouter()
  const { currentTeam, isLoading } = useTeam()

  useEffect(() => {
    if (!isLoading && !currentTeam?.id) {
      router.push('/app/capabilities?tab=skills')
    }
  }, [currentTeam?.id, isLoading, router])

  if (isLoading || !currentTeam?.id) {
    return null
  }

  return (
    <div className="h-full overflow-auto px-8 py-6">
      <SkillDetailClient
        skillId={id}
        mode="platform"
        backHref="/app/capabilities?tab=skills"
        teamId={currentTeam?.id}
      />
    </div>
  )
}
