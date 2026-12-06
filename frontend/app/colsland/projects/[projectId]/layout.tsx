import type { ReactNode } from 'react'

import { useParams } from '@/lib/navigation'
import { AuthGuard } from '@/components/auth-guard'
import { TeamProvider } from '@/contexts/team-context'
import { WorkspaceFrame } from '@/app/colsland/_components/workspace-frame'
import { WorkspaceProvider } from '@/app/colsland/_components/workspace-context'

export default function ProjectWorkspaceLayout({
  children,
}: {
  children?: ReactNode
}) {
  const params = useParams()
  const projectId = typeof params?.projectId === 'string' ? params.projectId : ''
  return (
    <AuthGuard>
      <TeamProvider>
        <WorkspaceProvider projectId={projectId}>
          <WorkspaceFrame>{children}</WorkspaceFrame>
        </WorkspaceProvider>
      </TeamProvider>
    </AuthGuard>
  )
}