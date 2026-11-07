'use client'

import { AuthGuard } from '@/components/auth-guard'
import { TeamProvider } from '@/contexts/team-context'
import { ProjectHome } from './_components/project-home'

export default function ColslandPage() {
  return (
    <AuthGuard>
      <TeamProvider>
        <ProjectHome />
      </TeamProvider>
    </AuthGuard>
  )
}
