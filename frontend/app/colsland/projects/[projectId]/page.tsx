'use client'

import * as React from 'react'
import { useRouter } from 'next/navigation'
import { useTranslations } from 'next-intl'
import { FilePlus2 } from 'lucide-react'
import { colslandApi } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { useWorkspace } from '@/app/colsland/_components/workspace-context'
import { flattenDocumentTree } from '@/app/colsland/_components/project-tree'

export default function ProjectIndexPage() {
  const t = useTranslations('platform.colslandWorkspace')
  const router = useRouter()
  const { projectId, project, fileTree, loading, canEdit, refreshFileTree } =
    useWorkspace()
  const [creating, setCreating] = React.useState(false)

  const documents = React.useMemo(
    () =>
      flattenDocumentTree(fileTree).sort(
        (left, right) =>
          new Date(right.updated_at).getTime() - new Date(left.updated_at).getTime(),
      ),
    [fileTree],
  )

  React.useEffect(() => {
    if (!loading && project && documents.length > 0) {
      router.replace(`/colsland/projects/${projectId}/documents/${documents[0].id}`)
    }
  }, [loading, project, documents, projectId, router])

  const createFirstDocument = async () => {
    setCreating(true)
    try {
      const document = await colslandApi.createDocument(projectId, {
        folder_id: null,
      })
      await refreshFileTree()
      router.replace(`/colsland/projects/${projectId}/documents/${document.id}`)
    } finally {
      setCreating(false)
    }
  }

  if (loading) {
    return (
      <div className="flex min-h-[60vh] items-center justify-center">
        <div className="h-40 w-full max-w-md animate-pulse rounded-2xl border bg-card" />
      </div>
    )
  }

  if (!project) return null

  if (documents.length > 0) {
    return (
      <div className="flex min-h-[60vh] items-center justify-center text-xs text-muted-foreground">
        {t('openingDocument')}
      </div>
    )
  }

  return (
    <div className="flex min-h-[60vh] flex-col items-center justify-center px-6 text-center">
      <p className="text-sm font-medium">{t('noDocumentsTitle')}</p>
      <p className="mt-1 max-w-sm text-xs text-muted-foreground">
        {t('noDocumentsDescription')}
      </p>
      {canEdit && (
        <Button className="mt-5" disabled={creating} onClick={() => void createFirstDocument()}>
          <FilePlus2 className="mr-2 size-4" aria-hidden="true" />
          {t('newDocument')}
        </Button>
      )}
    </div>
  )
}
