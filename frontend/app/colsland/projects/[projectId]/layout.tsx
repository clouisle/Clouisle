import type { Viewport } from 'next'
import type { ReactNode } from 'react'

import { AuthGuard } from '@/components/auth-guard'
import { TeamProvider } from '@/contexts/team-context'
import { WorkspaceFrame } from '@/app/colsland/_components/workspace-frame'
import { WorkspaceProvider } from '@/app/colsland/_components/workspace-context'

export const viewport: Viewport = {
  width: 'device-width',
  initialScale: 1,
  interactiveWidget: 'resizes-content',
}

export default async function ProjectWorkspaceLayout({
  children,
  params,
}: {
  children: ReactNode
  params: Promise<{ projectId: string }>
}) {
  const { projectId } = await params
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
