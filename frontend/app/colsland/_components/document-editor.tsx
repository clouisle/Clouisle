'use client'

import * as React from 'react'
import { useRouter } from 'next/navigation'
import { useTranslations } from 'next-intl'
import { AlertTriangle, Check, Loader2, Upload } from 'lucide-react'
import type { BlockNoteEditor } from '@blocknote/core'
import { colslandApi, type ProjectDocument } from '@/lib/api'
import { rememberColslandDocument } from '@/lib/colsland-recent'
import {
  findFolderPath,
  flattenAssets,
  flattenDocumentTree,
} from '@/lib/colsland-tree'
import { usePermissions } from '@/hooks/use-permissions'
import { useCollaborativeDocument } from '@/lib/collab/use-collaborative-document'
import { colorForUser } from '@/lib/collab/presence'
import { collectExternalMediaUrls } from '@/lib/collab/media'
import {
  insertMediaRowFromFiles,
  type TargetBlock,
} from '@/lib/collab/media-row-upload'
import {
  setMediaOpenListener,
  type MediaOpenRequest,
} from '@/lib/collab/media-preview'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { RichEditor } from './rich-editor'
import { PresenceBar } from './presence-bar'
import { useWorkspace } from './workspace-context'

const SNAPSHOT_DEBOUNCE_MS = 10_000

interface BlockLike {
  id: string
  props: Record<string, unknown>
  children?: BlockLike[]
}

function rewriteMediaUrl(
  editor: BlockNoteEditor,
  oldUrl: string,
  newUrl: string,
  assetId: string,
): void {
  const visit = (blocks: BlockLike[]) => {
    for (const block of blocks) {
      if (block.props?.url === oldUrl) {
        const update = { props: { url: newUrl, assetId } }
        editor.updateBlock(
          block.id,
          update as unknown as Parameters<typeof editor.updateBlock>[1],
        )
      }
      if (block.children?.length) visit(block.children)
    }
  }
  visit(editor.document as unknown as BlockLike[])
}

export function DocumentEditor({ documentId }: { documentId: string }) {
  const t = useTranslations('platform.colslandWorkspace')
  const router = useRouter()
  const { projectId, project, fileTree, refreshFileTree } = useWorkspace()
  const { user } = usePermissions()
  const [doc, setDoc] = React.useState<ProjectDocument | null>(null)
  const [title, setTitle] = React.useState('')
  const [loading, setLoading] = React.useState(true)
  const [editingTitle, setEditingTitle] = React.useState(false)
  const [externalMedia, setExternalMedia] = React.useState<string[]>([])
  const [importingMedia, setImportingMedia] = React.useState<string | null>(
    null,
  )

  const editorRef = React.useRef<BlockNoteEditor | null>(null)
  const uploadInputRef = React.useRef<HTMLInputElement | null>(null)

  const collab = useCollaborativeDocument({
    projectId,
    documentId,
    document: doc,
    currentUser: {
      id: user?.id ?? '',
      username: user?.username ?? '',
    },
  })

  const loadDocument = React.useCallback(async () => {
    setLoading(true)
    try {
      const data = await colslandApi.getDocument(projectId, documentId)
      setDoc(data)
      setTitle(data.title)
      rememberColslandDocument({
        projectId,
        projectName: project?.name ?? '',
        documentId,
        title: data.title,
      })
      if (project?.name) {
        document.title = data.title
          ? `${data.title} · ${project.name}`
          : project.name
      }
    } catch {
      setDoc(null)
    } finally {
      setLoading(false)
    }
  }, [projectId, documentId, project?.name])

  React.useEffect(() => {
    void loadDocument()
  }, [loadDocument])

  React.useEffect(() => {
    if (!doc) return
    setExternalMedia(collectExternalMediaUrls(doc.content))
  }, [doc])

  React.useEffect(() => {
    if (!collab.title) return
    setTitle(collab.title)
    if (project?.name) {
      document.title = collab.title
        ? `${collab.title} · ${project.name}`
        : project.name
    }
  }, [collab.title, project?.name])

  const snapshotTimer = React.useRef<ReturnType<typeof setTimeout> | undefined>(
    undefined,
  )
  const pendingContent = React.useRef<Record<string, unknown>[] | null>(null)

  const flushSnapshot = React.useCallback(() => {
    const content = pendingContent.current
    pendingContent.current = null
    if (!content) return
    void colslandApi
      .saveDocumentSnapshot(projectId, documentId, content)
      .catch(() => {
        // The JSON snapshot is derived data; the Yjs log is authoritative.
      })
  }, [projectId, documentId])

  const onContentChange = React.useCallback(
    (content: Record<string, unknown>[]) => {
      pendingContent.current = content
      setExternalMedia(collectExternalMediaUrls(content))
      clearTimeout(snapshotTimer.current)
      snapshotTimer.current = setTimeout(flushSnapshot, SNAPSHOT_DEBOUNCE_MS)
    },
    [flushSnapshot],
  )

  React.useEffect(
    () => () => {
      clearTimeout(snapshotTimer.current)
      flushSnapshot()
    },
    [flushSnapshot],
  )

  const onEditorReady = React.useCallback((editor: BlockNoteEditor) => {
    editorRef.current = editor
  }, [])

  React.useEffect(() => {
    setMediaOpenListener((request: MediaOpenRequest) => {
      const target = flattenAssets(fileTree).find(
        item =>
          item.id === request.assetId ||
          item.asset_id === request.assetId ||
          (request.url ? item.url === request.url : false),
      )
      if (!target) return
      router.push(`/colsland/projects/${projectId}/files/${target.id}`)
    })
    return () => setMediaOpenListener(null)
  }, [projectId, router, fileTree])

  const onAssetUploaded = React.useCallback(() => {
    void refreshFileTree()
  }, [refreshFileTree])

  const uploadManyFiles = React.useCallback(
    async (event: React.ChangeEvent<HTMLInputElement>) => {
      const files = Array.from(event.target.files ?? [])
      event.target.value = ''
      const editor = editorRef.current
      if (!editor || files.length === 0) return
      const target = editor.getTextCursorPosition()
        .block as unknown as TargetBlock
      await insertMediaRowFromFiles(editor, files, target)
    },
    [],
  )

  const importMedia = React.useCallback(
    async (url: string) => {
      setImportingMedia(url)
      try {
        const asset = await colslandApi.importAssetFromUrl(projectId, url)
        const editor = editorRef.current
        if (editor) {
          rewriteMediaUrl(editor, url, asset.url, asset.asset_id)
        }
        setExternalMedia(current => current.filter(item => item !== url))
        await refreshFileTree()
      } finally {
        setImportingMedia(null)
      }
    },
    [projectId, refreshFileTree],
  )

  if (loading) {
    return (
      <div className="flex min-h-[60vh] items-center justify-center">
        <Loader2
          className="size-5 animate-spin text-muted-foreground"
          aria-hidden="true"
        />
      </div>
    )
  }

  if (!doc || collab.error === 'unavailable') {
    return (
      <div className="mx-auto flex min-h-[60vh] w-full max-w-md flex-col items-center justify-center gap-3 px-6 text-center">
        <p className="text-sm font-medium">{t('documentUnavailable')}</p>
      </div>
    )
  }

  if (collab.error === 'unsupported') {
    return (
      <div className="mx-auto flex min-h-[60vh] w-full max-w-lg flex-col items-center justify-center gap-3 px-6 text-center">
        <AlertTriangle
          className="size-5 text-destructive"
          aria-hidden="true"
        />
        <p className="text-sm font-medium">{t('collabUnsupportedTitle')}</p>
        <p className="text-xs text-muted-foreground">
          {t('collabUnsupportedDescription', {
            types: collab.unsupportedBlocks.join(', '),
          })}
        </p>
      </div>
    )
  }

  if (collab.error === 'failed') {
    return (
      <div className="mx-auto flex min-h-[60vh] w-full max-w-md flex-col items-center justify-center gap-3 px-6 text-center">
        <AlertTriangle
          className="size-5 text-destructive"
          aria-hidden="true"
        />
        <p className="text-sm font-medium">{t('collabLoadFailed')}</p>
      </div>
    )
  }

  if (!collab.ydoc || !collab.provider || !user) {
    return (
      <div className="flex min-h-[60vh] items-center justify-center gap-2 text-sm text-muted-foreground">
        <Loader2 className="size-4 animate-spin" aria-hidden="true" />
        {t('openingDocument')}
      </div>
    )
  }

  const editable = collab.canEdit
  const treeDocument = flattenDocumentTree(fileTree).find(
    item => item.id === documentId,
  )
  const folderPath = findFolderPath(
    fileTree?.folders ?? [],
    treeDocument?.folder_id ?? doc.folder_id ?? null,
  )

  return (
    <section className="mx-auto w-full max-w-4xl px-5 pb-36 pt-14 sm:px-12 sm:pt-16">
      <div className="mb-6 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        <span className="max-w-48 truncate" title={project?.name}>
          {project?.name}
        </span>
        {folderPath.map(folder => (
          <React.Fragment key={folder.id}>
            <span aria-hidden="true">/</span>
            <span className="max-w-40 truncate" title={folder.name}>
              {folder.name}
            </span>
          </React.Fragment>
        ))}
        <span aria-hidden="true">/</span>
        {editingTitle && editable ? (
          <Input
            autoFocus
            aria-label={t('documentTitle')}
            placeholder={t('untitled')}
            value={title}
            maxLength={255}
            onChange={event => {
              const value = event.target.value
              setTitle(value)
              collab.setTitle(value)
            }}
            onBlur={() => setEditingTitle(false)}
            onKeyDown={event => {
              if (event.key === 'Enter') event.currentTarget.blur()
              if (event.key === 'Escape') setEditingTitle(false)
            }}
            className="h-7 w-[min(60vw,22rem)] rounded-md border bg-background px-1.5 text-xs shadow-none"
          />
        ) : (
          <button
            type="button"
            disabled={!editable}
            onClick={() => setEditingTitle(true)}
            title={editable ? t('editDocumentTitle') : title || t('untitled')}
            className="max-w-[min(60vw,28rem)] truncate rounded px-1 py-0.5 text-left transition-colors enabled:hover:bg-accent enabled:hover:text-accent-foreground"
          >
            {title || t('untitled')}
          </button>
        )}
        {!editable && (
          <span className="rounded-full border px-2 py-0.5">{t('readOnly')}</span>
        )}
        <span className="ml-auto inline-flex items-center gap-2.5">
          {editable && (
            <>
              <Button
                variant="ghost"
                size="sm"
                onClick={() => uploadInputRef.current?.click()}
              >
                <Upload className="mr-1 size-3.5" aria-hidden="true" />
                {t('uploadFiles')}
              </Button>
              <input
                ref={uploadInputRef}
                type="file"
                multiple
                hidden
                onChange={event => void uploadManyFiles(event)}
              />
            </>
          )}
          <PresenceBar users={collab.users} />
          <span className="inline-flex items-center gap-1.5">
            {collab.status === 'disconnected' ? (
              <>
                <AlertTriangle
                  className="size-3.5 text-destructive"
                  aria-hidden="true"
                />
                {t('collabOffline')}
              </>
            ) : collab.status === 'connected' && collab.synced ? (
              <>
                <Check className="size-3.5" aria-hidden="true" />
                {t('collabSynced')}
              </>
            ) : (
              <>
                <Loader2
                  className="size-3.5 animate-spin"
                  aria-hidden="true"
                />
                {collab.status === 'connected'
                  ? t('collabConnecting')
                  : t('collabReconnecting')}
              </>
            )}
          </span>
        </span>
      </div>

      {editable && externalMedia.length > 0 && (
        <div className="mb-6 rounded-xl border border-amber-500/40 bg-amber-500/10 p-4 text-xs text-amber-800 dark:text-amber-200">
          <p className="font-medium">
            {t('externalMediaTitle', { count: externalMedia.length })}
          </p>
          <p className="mt-1">{t('externalMediaDescription')}</p>
          <div className="mt-3 flex flex-col gap-2">
            {externalMedia.map(url => (
              <div key={url} className="flex items-center gap-2">
                <span className="min-w-0 flex-1 truncate" title={url}>
                  {url}
                </span>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={importingMedia === url}
                  onClick={() => void importMedia(url)}
                >
                  {importingMedia === url
                    ? t('importingMedia')
                    : t('importMedia')}
                </Button>
              </div>
            ))}
          </div>
        </div>
      )}

      <RichEditor
        key={`${documentId}-collab`}
        documentId={documentId}
        title={title}
        projectId={projectId}
        editable={editable}
        onEditorReady={onEditorReady}
        onAssetUploaded={onAssetUploaded}
        collaboration={{
          ydoc: collab.ydoc,
          provider: collab.provider,
          user: {
            name: user.username,
            color: colorForUser(user.id),
          },
          onVersionBoundary: collab.endLocalTransactionGroup,
        }}
        onChange={onContentChange}
      />





    </section>
  )
}
