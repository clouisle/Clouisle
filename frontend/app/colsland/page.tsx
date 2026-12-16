'use client'

import { AuthGuard } from '@/components/auth-guard'
import { TeamProvider } from '@/contexts/team-context'
import { ProjectHome } from './_components/project-home'
import { ColslandHomeLoading } from './_components/route-loading'

export default function ColslandPage() {
  return (
    <AuthGuard fallback={<ColslandHomeLoading />}>
      <TeamProvider>
        <ProjectHome />
      </TeamProvider>
    </AuthGuard>
  )
}
