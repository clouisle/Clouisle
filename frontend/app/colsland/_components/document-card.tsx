'use client'

import * as React from 'react'
import { useParams, useRouter } from 'next/navigation'
import { useTranslations } from 'next-intl'
import { FilePlus2, FileText, RotateCcw, Trash2 } from 'lucide-react'
import { colslandApi, type ProjectDocumentSummary } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { FloatingCard } from './floating-card'
import { useWorkspace } from './workspace-context'

export function DocumentCard({
  open,
  onOpenChange,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const t = useTranslations('platform.colslandWorkspace')
  const router = useRouter()
  const params = useParams<{ documentId?: string }>()
  const { projectId, documents, canEdit, refreshDocuments } = useWorkspace()
  const [trash, setTrash] = React.useState(false)
  const [trashDocuments, setTrashDocuments] = React.useState<ProjectDocumentSummary[]>([])
  const [busy, setBusy] = React.useState(false)

  const loadTrash = React.useCallback(async () => {
    const data = await colslandApi.listDocuments(projectId, {
      trash: true,
      page_size: 100,
    })
    setTrashDocuments(data.items)
  }, [projectId])

  React.useEffect(() => {
    if (trash) void loadTrash()
  }, [trash, loadTrash])

  const createDocument = async () => {
    setBusy(true)
    try {
      const document = await colslandApi.createDocument(projectId, '')
      await refreshDocuments()
      router.push(`/colsland/projects/${projectId}/documents/${document.id}`)
    } catch {
      // API client surfaces the localized error.
    } finally {
      setBusy(false)
    }
  }

  const deleteDocument = async (document: ProjectDocumentSummary) => {
    if (!window.confirm(t('deleteDocumentConfirm', { title: document.title || t('untitled') }))) {
      return
    }
    await colslandApi.deleteDocument(projectId, document.id)
    await refreshDocuments()
    if (params?.documentId === document.id) {
      router.push(`/colsland/projects/${projectId}`)
    }
  }

  const restoreDocument = async (document: ProjectDocumentSummary) => {
    await colslandApi.restoreDocument(projectId, document.id)
    await Promise.all([refreshDocuments(), loadTrash()])
  }

  const items = trash ? trashDocuments : documents

  return (
    <FloatingCard
      title={t('documentsTitle')}
      icon={<FileText className="size-4 text-muted-foreground" aria-hidden="true" />}
      open={open}
      onOpenChange={onOpenChange}
    >
      <div className="space-y-3">
        <div className="flex items-center justify-between gap-2">
          <div className="flex gap-1 rounded-lg border p-0.5 text-[11px]">
            <button
              type="button"
              className={`rounded px-2 py-1 ${trash ? 'text-muted-foreground' : 'bg-accent text-accent-foreground'}`}
              onClick={() => setTrash(false)}
            >
              {t('documentsTitle')}
            </button>
            <button
              type="button"
              className={`rounded px-2 py-1 ${trash ? 'bg-accent text-accent-foreground' : 'text-muted-foreground'}`}
              onClick={() => setTrash(true)}
            >
              {t('trashTitle')}
            </button>
          </div>
          {!trash && canEdit && (
            <Button size="sm" disabled={busy} onClick={() => void createDocument()}>
              <FilePlus2 className="mr-1.5 size-3.5" aria-hidden="true" />
              {t('newDocument')}
            </Button>
          )}
        </div>

        <ul className="space-y-1">
          {items.length === 0 && (
            <li className="rounded-lg border border-dashed p-4 text-center text-[11px] text-muted-foreground">
              {trash ? t('trashEmpty') : t('documentsEmpty')}
            </li>
          )}
          {items.map(document => {
            const active = !trash && params?.documentId === document.id
            return (
              <li key={document.id} className="group flex items-center gap-1">
                <button
                  type="button"
                  onClick={() =>
                    !trash &&
                    router.push(
                      `/colsland/projects/${projectId}/documents/${document.id}`,
                    )
                  }
                  className={`min-w-0 flex-1 rounded-lg px-2 py-2 text-left transition ${active ? 'bg-accent text-accent-foreground' : 'hover:bg-accent/60'}`}
                >
                  <span className="block truncate text-xs font-medium">
                    {document.title || t('untitled')}
                  </span>
                  <span className="mt-0.5 block truncate text-[10px] text-muted-foreground">
                    {new Date(document.updated_at).toLocaleString()}
                  </span>
                </button>
                {trash ? (
                  <Button
                    variant="ghost"
                    size="icon"
                    aria-label={t('restoreDocument')}
                    onClick={() => void restoreDocument(document)}
                  >
                    <RotateCcw className="size-3.5" aria-hidden="true" />
                  </Button>
                ) : (
                  canEdit && (
                    <Button
                      variant="ghost"
                      size="icon"
                      aria-label={t('deleteDocument')}
                      className="opacity-0 transition group-hover:opacity-100 focus-visible:opacity-100"
                      onClick={() => void deleteDocument(document)}
                    >
                      <Trash2 className="size-3.5" aria-hidden="true" />
                    </Button>
                  )
                )}
              </li>
            )
          })}
        </ul>
      </div>
    </FloatingCard>
  )
}
