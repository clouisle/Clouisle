import { Outlet } from 'react-router-dom'

import { useParams } from '@/lib/navigation'
import { AuthGuard } from '@/components/auth-guard'
import { TeamProvider } from '@/contexts/team-context'
import { WorkspaceFrame } from '@/app/colsland/_components/workspace-frame'
import { WorkspaceProvider } from '@/app/colsland/_components/workspace-context'
import { ColslandWorkspaceLoading } from '@/app/colsland/_components/route-loading'

export default function ProjectWorkspaceLayout() {
  const params = useParams()
  const projectId = typeof params?.projectId === 'string' ? params.projectId : ''
  return (
    <AuthGuard fallback={<ColslandWorkspaceLoading />}>
      <TeamProvider>
        <WorkspaceProvider projectId={projectId}>
          <WorkspaceFrame>
            <Outlet />
          </WorkspaceFrame>
        </WorkspaceProvider>
      </TeamProvider>
    </AuthGuard>
  )
}
