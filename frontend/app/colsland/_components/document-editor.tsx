'use client'

import * as React from 'react'
import { useTranslations } from 'next-intl'
import { AlertTriangle, Check, Loader2, RotateCcw } from 'lucide-react'
import { colslandApi, type ProjectDocument } from '@/lib/api'
import { ApiError } from '@/lib/api/client'
import { api } from '@/lib/api/client'
import { rememberColslandDocument } from '@/lib/colsland-recent'
import { findFolderPath, flattenDocumentTree } from '@/lib/colsland-tree'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { RichEditor } from './rich-editor'
import { useWorkspace } from './workspace-context'

type SaveState = 'saved' | 'dirty' | 'saving' | 'error' | 'conflict'

interface ConflictData {
  current_revision: number
  updated_at: string
  updated_by: string | null
}

const SAVE_DEBOUNCE_MS = 1000
const DOCUMENT_CONFLICT_CODE = 6708

export function DocumentEditor({ documentId }: { documentId: string }) {
  const t = useTranslations('platform.colslandWorkspace')
  const { projectId, project, canEdit, fileTree } = useWorkspace()
  const [doc, setDoc] = React.useState<ProjectDocument | null>(null)
  const [title, setTitle] = React.useState('')
  const [loading, setLoading] = React.useState(true)
  const [saveState, setSaveState] = React.useState<SaveState>('saved')
  const [conflict, setConflict] = React.useState<ConflictData | null>(null)
  const [lastSavedAt, setLastSavedAt] = React.useState<Date | null>(null)
  const [editorKey, setEditorKey] = React.useState(0)
  const [editingTitle, setEditingTitle] = React.useState(false)

  const contentRef = React.useRef<Record<string, unknown>[]>([])
  const titleRef = React.useRef('')
  const revisionRef = React.useRef(0)
  const dirtyRef = React.useRef(false)
  const savingRef = React.useRef(false)
  const pendingRef = React.useRef(false)
  const conflictRef = React.useRef(false)
  const timerRef = React.useRef<ReturnType<typeof setTimeout> | undefined>(undefined)

  const loadDocument = React.useCallback(async () => {
    setLoading(true)
    try {
      const data = await colslandApi.getDocument(projectId, documentId)
      setDoc(data)
      setTitle(data.title)
      titleRef.current = data.title
      contentRef.current = data.content
      revisionRef.current = data.revision
      dirtyRef.current = false
      conflictRef.current = false
      setSaveState('saved')
      setConflict(null)
      setEditorKey(key => key + 1)
      rememberColslandDocument({
        projectId,
        projectName: project?.name ?? '',
        documentId,
        title: data.title,
      })
      if (project?.name) {
        document.title = data.title ? `${data.title} · ${project.name}` : project.name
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

  const persist = React.useCallback(
    async (revisionOverride?: number) => {
      if (!canEdit || !doc) return
      if (conflictRef.current && revisionOverride === undefined) return
      if (savingRef.current) {
        pendingRef.current = true
        return
      }
      clearTimeout(timerRef.current)
      timerRef.current = undefined
      savingRef.current = true
      setSaveState('saving')
      let conflicted = false
      try {
        const saved = await colslandApi.saveDocument(projectId, documentId, {
          title: titleRef.current,
          content: contentRef.current,
          revision: revisionOverride ?? revisionRef.current,
        })
        revisionRef.current = saved.revision
        dirtyRef.current = false
        setSaveState('saved')
        setLastSavedAt(new Date())
        setDoc(current => (current ? { ...current, revision: saved.revision } : current))
        if (saved.title) {
          document.title = project?.name
            ? `${saved.title} · ${project.name}`
            : saved.title
        }
      } catch (error) {
        if (error instanceof ApiError && error.code === DOCUMENT_CONFLICT_CODE) {
          conflicted = true
          conflictRef.current = true
          setConflict((error.data as ConflictData) ?? null)
          setSaveState('conflict')
        } else {
          setSaveState('error')
        }
      } finally {
        savingRef.current = false
        if (pendingRef.current && !conflicted) {
          pendingRef.current = false
          timerRef.current = setTimeout(() => void persist(), 200)
        }
      }
    },
    [canEdit, doc, projectId, documentId, project?.name],
  )

  const scheduleSave = React.useCallback(() => {
    dirtyRef.current = true
    if (conflictRef.current) return
    setSaveState(current => (current === 'conflict' ? current : 'dirty'))
    clearTimeout(timerRef.current)
    timerRef.current = setTimeout(() => void persist(), SAVE_DEBOUNCE_MS)
  }, [persist])

  React.useEffect(() => {
    const onPageHide = () => {
      if (!dirtyRef.current || !doc) return
      const token = window.localStorage.getItem('access_token')
      void fetch(
        `${api.getBaseUrl()}/colsland/projects/${projectId}/documents/${documentId}`,
        {
          method: 'PUT',
          headers: {
            'Content-Type': 'application/json',
            ...(token ? { Authorization: `Bearer ${token}` } : {}),
          },
          body: JSON.stringify({
            title: titleRef.current,
            content: contentRef.current,
            revision: revisionRef.current,
          }),
          keepalive: true,
        },
      )
    }
    const onBeforeUnload = (event: BeforeUnloadEvent) => {
      if (dirtyRef.current || saveState === 'error') {
        event.preventDefault()
        event.returnValue = ''
      }
    }
    window.addEventListener('pagehide', onPageHide)
    window.addEventListener('beforeunload', onBeforeUnload)
    return () => {
      window.removeEventListener('pagehide', onPageHide)
      window.removeEventListener('beforeunload', onBeforeUnload)
      clearTimeout(timerRef.current)
      timerRef.current = undefined
    }
  }, [doc, projectId, documentId, saveState])

  const reloadLatest = async () => {
    await loadDocument()
  }

  const overwrite = async () => {
    try {
      const latest = await colslandApi.getDocument(projectId, documentId)
      revisionRef.current = latest.revision
      conflictRef.current = false
      setConflict(null)
      await persist(latest.revision)
    } catch {
      setSaveState('error')
    }
  }

  if (loading) {
    return (
      <div className="flex min-h-[60vh] items-center justify-center">
        <Loader2 className="size-5 animate-spin text-muted-foreground" aria-hidden="true" />
      </div>
    )
  }

  if (!doc) {
    return (
      <div className="mx-auto flex min-h-[60vh] max-w-md flex-col items-center justify-center gap-3 px-6 text-center">
        <p className="text-sm font-medium">{t('documentUnavailable')}</p>
      </div>
    )
  }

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
        <span
          className="max-w-48 truncate"
          title={project?.name}
        >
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
        {editingTitle && canEdit ? (
          <Input
            autoFocus
            aria-label={t('documentTitle')}
            placeholder={t('untitled')}
            value={title}
            maxLength={255}
            onChange={event => {
              const value = event.target.value
              setTitle(value)
              titleRef.current = value
              scheduleSave()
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
            disabled={!canEdit}
            onClick={() => setEditingTitle(true)}
            title={canEdit ? t('editDocumentTitle') : title || t('untitled')}
            className="max-w-[min(60vw,28rem)] truncate rounded px-1 py-0.5 text-left transition-colors enabled:hover:bg-accent enabled:hover:text-accent-foreground"
          >
            {title || t('untitled')}
          </button>
        )}
        {!canEdit && (
          <span className="rounded-full border px-2 py-0.5">{t('readOnly')}</span>
        )}
        <span className="ml-auto inline-flex items-center gap-1.5">
          {saveState === 'saving' && (
            <>
              <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
              {t('saving')}
            </>
          )}
          {saveState === 'saved' && (
            <>
              <Check className="size-3.5" aria-hidden="true" />
              {lastSavedAt ? t('savedAt', { time: lastSavedAt.toLocaleTimeString() }) : t('saved')}
            </>
          )}
          {saveState === 'dirty' && t('unsavedChanges')}
          {saveState === 'error' && (
            <>
              <AlertTriangle className="size-3.5 text-destructive" aria-hidden="true" />
              {t('saveFailed')}
              <Button variant="ghost" size="sm" onClick={() => void persist()}>
                <RotateCcw className="mr-1 size-3" aria-hidden="true" />
                {t('retry')}
              </Button>
            </>
          )}
        </span>
      </div>

      {saveState === 'conflict' && (
        <div className="mb-6 rounded-xl border border-amber-500/40 bg-amber-500/10 p-4 text-xs text-amber-800 dark:text-amber-200">
          <p className="font-medium">{t('saveConflictTitle')}</p>
          <p className="mt-1">{t('saveConflictDescription')}</p>
          {conflict?.updated_by && (
            <p className="mt-1 opacity-80">
              {t('saveConflictBy', {
                user: conflict.updated_by,
                time: new Date(conflict.updated_at).toLocaleString(),
              })}
            </p>
          )}
          <div className="mt-3 flex flex-wrap gap-2">
            <Button variant="outline" size="sm" onClick={() => void reloadLatest()}>
              {t('reloadLatest')}
            </Button>
            <Button size="sm" onClick={() => void overwrite()}>
              {t('overwrite')}
            </Button>
          </div>
        </div>
      )}

      <RichEditor
        key={`${documentId}-${editorKey}`}
        documentId={documentId}
        initialContent={doc.content}
        editable={canEdit}
        onChange={content => {
          contentRef.current = content
          scheduleSave()
        }}
      />
    </section>
  )
}
