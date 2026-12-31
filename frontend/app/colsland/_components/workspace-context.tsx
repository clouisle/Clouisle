'use client'

import * as React from 'react'
import { colslandApi, type FileTree, type ProjectDetail } from '@/lib/api'

interface WorkspaceContextValue {
  projectId: string
  project: ProjectDetail | null
  loading: boolean
  error: boolean
  canEdit: boolean
  canManage: boolean
  canManageTrash: boolean
  fileTree: FileTree | null
  selectedFolderId: string | null
  setSelectedFolderId: (folderId: string | null) => void
  refreshProject: (options?: { preserveOnError?: boolean }) => Promise<void>
  refreshFileTree: () => Promise<void>
}

const WorkspaceContext = React.createContext<WorkspaceContextValue | undefined>(
  undefined,
)

export function WorkspaceProvider({
  projectId,
  children,
}: {
  projectId: string
  children: React.ReactNode
}) {
  const [project, setProject] = React.useState<ProjectDetail | null>(null)
  const [fileTree, setFileTree] = React.useState<FileTree | null>(null)
  const [selectedFolderId, setSelectedFolderId] = React.useState<string | null>(
    null,
  )
  const [loading, setLoading] = React.useState(true)
  const [error, setError] = React.useState(false)

  const refreshProject = React.useCallback(
    async (options?: { preserveOnError?: boolean }) => {
      try {
        const data = await colslandApi.getProject(projectId)
        setProject(data)
        setError(false)
      } catch {
        if (!options?.preserveOnError) {
          setError(true)
        }
      }
    },
    [projectId],
  )

  const refreshFileTree = React.useCallback(async () => {
    try {
      const data = await colslandApi.getFileTree(projectId)
      setFileTree(data)
    } catch {
      // The project-level error state covers access failures.
    }
  }, [projectId])

  React.useEffect(() => {
    let active = true
    setLoading(true)
    setError(false)
    setProject(null)
    setFileTree(null)
    setSelectedFolderId(null)
    void Promise.all([refreshProject(), refreshFileTree()]).finally(() => {
      if (active) setLoading(false)
    })
    return () => {
      active = false
    }
  }, [projectId, refreshProject, refreshFileTree])

  const value = React.useMemo<WorkspaceContextValue>(
    () => ({
      projectId,
      project,
      loading,
      error,
      canEdit: project?.my_role === 'owner' || project?.my_role === 'editor',
      canManage: project?.my_role === 'owner',
      canManageTrash: project?.can_manage_trash === true,
      fileTree,
      selectedFolderId,
      setSelectedFolderId,
      refreshProject,
      refreshFileTree,
    }),
    [
      projectId,
      project,
      loading,
      error,
      fileTree,
      selectedFolderId,
      refreshProject,
      refreshFileTree,
    ],
  )

  return (
    <WorkspaceContext.Provider value={value}>
      {children}
    </WorkspaceContext.Provider>
  )
}

export function useWorkspace() {
  const context = React.useContext(WorkspaceContext)
  if (!context) throw new Error('useWorkspace must be used within WorkspaceProvider')
  return context
}
