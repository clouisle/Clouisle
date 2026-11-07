'use client'

import * as React from 'react'
import {
  colslandApi,
  type AssetTree,
  type ProjectDetail,
  type ProjectDocumentSummary,
} from '@/lib/api'

interface WorkspaceContextValue {
  projectId: string
  project: ProjectDetail | null
  loading: boolean
  error: boolean
  canEdit: boolean
  canManage: boolean
  documents: ProjectDocumentSummary[]
  assetTree: AssetTree | null
  selectedFolderId: string | null
  setSelectedFolderId: (folderId: string | null) => void
  refreshProject: () => Promise<void>
  refreshDocuments: () => Promise<void>
  refreshAssetTree: () => Promise<void>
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
  const [documents, setDocuments] = React.useState<ProjectDocumentSummary[]>([])
  const [assetTree, setAssetTree] = React.useState<AssetTree | null>(null)
  const [selectedFolderId, setSelectedFolderId] = React.useState<string | null>(
    null,
  )
  const [loading, setLoading] = React.useState(true)
  const [error, setError] = React.useState(false)

  const refreshProject = React.useCallback(async () => {
    try {
      const data = await colslandApi.getProject(projectId)
      setProject(data)
      setError(false)
    } catch {
      setError(true)
    }
  }, [projectId])

  const refreshDocuments = React.useCallback(async () => {
    try {
      const data = await colslandApi.listDocuments(projectId, { page_size: 100 })
      setDocuments(data.items)
    } catch {
      // The project-level error state covers access failures.
    }
  }, [projectId])

  const refreshAssetTree = React.useCallback(async () => {
    try {
      const data = await colslandApi.getAssetTree(projectId)
      setAssetTree(data)
    } catch {
      // Assets are optional on first paint.
    }
  }, [projectId])

  React.useEffect(() => {
    let active = true
    setLoading(true)
    setError(false)
    setProject(null)
    setDocuments([])
    setAssetTree(null)
    setSelectedFolderId(null)
    Promise.all([refreshProject(), refreshDocuments(), refreshAssetTree()]).finally(
      () => {
        if (active) setLoading(false)
      },
    )
    return () => {
      active = false
    }
  }, [projectId, refreshProject, refreshDocuments, refreshAssetTree])

  const value = React.useMemo<WorkspaceContextValue>(
    () => ({
      projectId,
      project,
      loading,
      error,
      canEdit: project?.my_role === 'owner' || project?.my_role === 'editor',
      canManage: project?.my_role === 'owner',
      documents,
      assetTree,
      selectedFolderId,
      setSelectedFolderId,
      refreshProject,
      refreshDocuments,
      refreshAssetTree,
    }),
    [
      projectId,
      project,
      loading,
      error,
      documents,
      assetTree,
      selectedFolderId,
      refreshProject,
      refreshDocuments,
      refreshAssetTree,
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
