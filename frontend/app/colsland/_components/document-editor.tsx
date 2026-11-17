'use client'

import * as React from 'react'
import { useRouter, useSearchParams } from 'next/navigation'
import { useTranslations } from 'next-intl'
import { AlertTriangle, Check, History, Loader2 } from 'lucide-react'
import type { BlockNoteEditor } from '@blocknote/core'
import { toast } from 'sonner'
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
  setMediaOpenListener,
  type MediaOpenRequest,
} from '@/lib/collab/media-preview'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { RichEditor } from './rich-editor'
import { PresenceBar } from './presence-bar'
import { useWorkspace } from './workspace-context'

const SNAPSHOT_DEBOUNCE_MS = 10_000
const MENTION_HIGHLIGHT_MS = 2_400
const MENTION_RENDER_TIMEOUT_MS = 3_000
const UUID_PATTERN =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

/** Only a well-formed uuid from the route may drive the lookup. */
function normalizeMentionId(value: string | null): string | null {
  if (!value) return null
  const normalized = value.trim().toLowerCase()
  return UUID_PATTERN.test(normalized) ? normalized : null
}

/**
 * Find the rendered mention node by comparing `dataset.mentionId` directly.
 * The id must never be interpolated into a selector.
 */
function findMentionNode(
  root: HTMLElement,
  mentionId: string,
): HTMLElement | null {
  const nodes = root.querySelectorAll<HTMLElement>('[data-mention-id]')
  for (const node of nodes) {
    if (node.dataset.mentionId?.toLowerCase() === mentionId) return node
  }
  return null
}

/** Briefly outline and focus a mention without changing editor state. */
function highlightMention(node: HTMLElement): () => void {
  const previousTabIndex = node.getAttribute('tabindex')
  const previousOutline = node.style.outline
  const previousOutlineOffset = node.style.outlineOffset

  node.setAttribute('tabindex', '-1')
  node.style.outline = '2px solid var(--primary)'
  node.style.outlineOffset = '2px'
  node.focus({ preventScroll: true })
  node.scrollIntoView({ behavior: 'smooth', block: 'center' })

  const timer = window.setTimeout(() => {
    node.style.outline = previousOutline
    node.style.outlineOffset = previousOutlineOffset
    if (previousTabIndex === null) node.removeAttribute('tabindex')
    else node.setAttribute('tabindex', previousTabIndex)
  }, MENTION_HIGHLIGHT_MS)

  return () => {
    window.clearTimeout(timer)
    node.style.outline = previousOutline
    node.style.outlineOffset = previousOutlineOffset
    if (previousTabIndex === null) node.removeAttribute('tabindex')
    else node.setAttribute('tabindex', previousTabIndex)
  }
}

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
  const searchParams = useSearchParams()
  const mentionTargetId = React.useMemo(
    () => normalizeMentionId(searchParams.get('mention')),
    [searchParams],
  )
  const mentionNotFoundMessage = mentionTargetId ? t('mentionNotFound') : ''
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
  const editorSectionRef = React.useRef<HTMLElement | null>(null)
  const [editorReady, setEditorReady] = React.useState(false)
  const handledMentionRef = React.useRef<string | null>(null)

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
    setEditorReady(true)
  }, [])

  // Jump to a mention from a notification link once collaboration has synced
  // and BlockNote has rendered the document. The node is found by scanning
  // rendered mentions and comparing ids, never by building a selector.
  React.useEffect(() => {
    if (!mentionTargetId || !collab.synced || !editorReady) return
    const root = editorSectionRef.current ?? editorRef.current?.domElement
    if (!root) return

    const handleKey = `${documentId}:${mentionTargetId}`
    if (handledMentionRef.current === handleKey) return

    let cancelled = false
    let settled = false
    let observer: MutationObserver | null = null
    let timeout: ReturnType<typeof setTimeout> | null = null
    let restoreHighlight: (() => void) | null = null

    const stopWatching = () => {
      observer?.disconnect()
      observer = null
      if (timeout) {
        clearTimeout(timeout)
        timeout = null
      }
    }

    const reveal = (node: HTMLElement) => {
      settled = true
      stopWatching()
      handledMentionRef.current = handleKey
      restoreHighlight = highlightMention(node)
    }

    const scan = () => {
      if (cancelled || settled) return
      const node = findMentionNode(root, mentionTargetId)
      if (node) reveal(node)
    }

    scan()
    if (!cancelled && !settled) {
      // Blocks can finish rendering a frame or two after the provider sync.
      observer = new MutationObserver(scan)
      observer.observe(root, { childList: true, subtree: true })
      timeout = setTimeout(() => {
        if (cancelled || settled) return
        settled = true
        stopWatching()
        handledMentionRef.current = handleKey
        toast.error(mentionNotFoundMessage)
      }, MENTION_RENDER_TIMEOUT_MS)
    }

    return () => {
      cancelled = true
      stopWatching()
      restoreHighlight?.()
    }
  }, [
    mentionTargetId,
    mentionNotFoundMessage,
    collab.synced,
    editorReady,
    documentId,
  ])

  const historyActionRef = React.useRef<(() => void) | null>(null)
  const onHistoryAction = React.useCallback((open: (() => void) | null) => {
    historyActionRef.current = open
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
  if (collab.error === 'upgrade-required') {
    return (
      <div className="mx-auto flex min-h-[60vh] w-full max-w-md flex-col items-center justify-center gap-3 px-6 text-center">
        <AlertTriangle
          className="size-5 text-destructive"
          aria-hidden="true"
        />
        <p className="text-sm font-medium">{t('collabUpgradeRequired')}</p>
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
    <section
      ref={editorSectionRef}
      className="mx-auto w-full max-w-4xl px-5 pb-36 pt-14 sm:px-12 sm:pt-16"
    >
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
          <Button
            variant="ghost"
            size="sm"
            aria-label={t('history')}
            title={t('history')}
            onClick={() => historyActionRef.current?.()}
          >
            <History className="mr-1 size-3.5" aria-hidden="true" />
            {t('history')}
          </Button>
          <PresenceBar
            users={collab.users}
            members={project?.members}
            projectTeamId={project?.team?.id}
            teamName={project?.team?.name}
            currentUserId={user?.id}
          />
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
        projectTeamId={project?.team?.id}
        projectTeamName={project?.team?.name}
        editable={editable}
        onEditorReady={onEditorReady}
        onAssetUploaded={onAssetUploaded}
        onHistoryAction={onHistoryAction}
        collaboration={{
          ydoc: collab.ydoc,
          provider: collab.provider,
          user: {
            name: user.username,
            color: colorForUser(user.id),
          },
          onVersionBoundary: collab.endLocalTransactionGroup,
          deliverMention: collab.mentionsEnabled ? collab.deliverMention : undefined,
          mentionBarrier: collab.mentionsEnabled ? collab.mentionBarrier : undefined,
          synced: collab.synced,
        }}
        onChange={onContentChange}
      />





    </section>
  )
}
