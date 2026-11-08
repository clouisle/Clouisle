'use client'

import * as React from 'react'
import { useParams, useRouter } from 'next/navigation'
import { useTranslations } from 'next-intl'
import {
  ChevronDown,
  ChevronRight,
  Download,
  File as FileIcon,
  FileArchive,
  FileImage,
  FilePlus2,
  FileSpreadsheet,
  FileText,
  Folder,
  FolderOpen,
  FolderPlus,
  Pencil,
  Presentation,
  RotateCcw,
  Trash2,
  Upload,
} from 'lucide-react'
import {
  colslandApi,
  type FileTreeNode,
  type ProjectAsset,
  type ProjectDocumentSummary,
} from '@/lib/api'
import { downloadAuthenticatedAsset } from '@/components/chat/authenticated-asset'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { SidebarContent, SidebarHeader, SidebarTrigger } from '@/components/ui/sidebar'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { AssetPreviewDialog } from './asset-preview-dialog'
import { UploadAssetsDialog } from './upload-assets-dialog'
import { useWorkspace } from './workspace-context'

declare global {
  interface Window {
    __colslandDraggedFolder?: string
    __colslandDraggedDocument?: string
    __colslandDraggedAsset?: string
  }
}

function collectFolderIds(folders: FileTreeNode[]): string[] {
  return folders.flatMap(folder => [
    folder.id,
    ...collectFolderIds(folder.children),
  ])
}

function assetIcon(contentType: string) {
  if (contentType.startsWith('image/')) return FileImage
  if (contentType.includes('spreadsheet') || contentType.includes('csv')) return FileSpreadsheet
  if (contentType.includes('presentation')) return Presentation
  if (contentType.includes('zip') || contentType.includes('compressed')) return FileArchive
  if (contentType.includes('pdf') || contentType.startsWith('text/') || contentType.includes('word')) {
    return FileText
  }
  return FileIcon
}

export function ProjectTree() {
  const t = useTranslations('platform.colslandWorkspace')
  const commonT = useTranslations('common')
  const router = useRouter()
  const params = useParams()
  const activeDocumentId = typeof params?.documentId === 'string' ? params.documentId : null
  const {
    projectId,
    fileTree,
    selectedFolderId,
    setSelectedFolderId,
    canEdit,
    refreshFileTree,
  } = useWorkspace()

  const [expanded, setExpanded] = React.useState<Set<string>>(new Set())
  const [creatingFolder, setCreatingFolder] = React.useState(false)
  const [folderName, setFolderName] = React.useState('')
  const [preview, setPreview] = React.useState<ProjectAsset | null>(null)
  const [trashOpen, setTrashOpen] = React.useState(false)
  const [trashDocuments, setTrashDocuments] = React.useState<ProjectDocumentSummary[]>([])
  const [renamingFolder, setRenamingFolder] = React.useState<FileTreeNode | null>(null)
  const [renameValue, setRenameValue] = React.useState('')
  const [renameBusy, setRenameBusy] = React.useState(false)
  const [busy, setBusy] = React.useState(false)
  const [uploadOpen, setUploadOpen] = React.useState(false)

  React.useEffect(() => {
    if (!fileTree) return
    setExpanded(current => {
      if (current.size > 0) return current
      return new Set(collectFolderIds(fileTree.folders))
    })
  }, [fileTree])

  const folders = fileTree?.folders ?? []

  const refresh = async () => {
    await refreshFileTree()
  }

  const createDocument = async () => {
    setBusy(true)
    try {
      const document = await colslandApi.createDocument(projectId, {
        folder_id: selectedFolderId,
      })
      await refresh()
      router.push(`/colsland/projects/${projectId}/documents/${document.id}`)
    } finally {
      setBusy(false)
    }
  }

  const createFolder = async () => {
    const name = folderName.trim()
    if (!name) return
    setBusy(true)
    try {
      const folder = await colslandApi.createFolder(projectId, name, selectedFolderId)
      setFolderName('')
      setCreatingFolder(false)
      setExpanded(current => new Set(current).add(folder.id))
      setSelectedFolderId(folder.id)
      await refresh()
    } finally {
      setBusy(false)
    }
  }

  const openRenameFolder = (folder: FileTreeNode) => {
    setRenamingFolder(folder)
    setRenameValue(folder.name)
  }

  const submitRenameFolder = async () => {
    if (!renamingFolder) return
    const name = renameValue.trim()
    if (!name) return
    setRenameBusy(true)
    try {
      await colslandApi.updateFolder(projectId, renamingFolder.id, { name })
      setRenamingFolder(null)
      await refresh()
    } finally {
      setRenameBusy(false)
    }
  }

  const deleteFolder = async (folder: FileTreeNode) => {
    const recursive =
      folder.children.length + folder.asset_count + folder.document_count > 0
    if (!window.confirm(t('deleteFolderConfirm', { name: folder.name }))) return
    await colslandApi.deleteFolder(projectId, folder.id, recursive)
    if (selectedFolderId === folder.id) {
      setSelectedFolderId(folder.parent_id ?? null)
    }
    await refresh()
  }

  const deleteDocument = async (document: ProjectDocumentSummary) => {
    if (!window.confirm(t('deleteDocumentConfirm', { title: document.title || t('untitled') }))) {
      return
    }
    await colslandApi.deleteDocument(projectId, document.id)
    await refresh()
    if (activeDocumentId === document.id) {
      router.push(`/colsland/projects/${projectId}`)
    }
  }

  const deleteAsset = async (asset: ProjectAsset) => {
    if (!window.confirm(t('deleteAssetConfirm', { name: asset.original_name }))) return
    await colslandApi.deleteAsset(projectId, asset.id)
    await refresh()
  }

  const moveDragged = async (targetFolderId: string | null) => {
    if (!canEdit) return
    const dragFolder = window.__colslandDraggedFolder
    const dragDocument = window.__colslandDraggedDocument
    const dragAsset = window.__colslandDraggedAsset
    window.__colslandDraggedFolder = undefined
    window.__colslandDraggedDocument = undefined
    window.__colslandDraggedAsset = undefined
    try {
      if (dragFolder) {
        if (dragFolder === targetFolderId) return
        await colslandApi.updateFolder(projectId, dragFolder, {
          parent_id: targetFolderId,
        })
      } else if (dragDocument) {
        await colslandApi.moveDocument(projectId, dragDocument, targetFolderId)
      } else if (dragAsset) {
        await colslandApi.moveAsset(projectId, dragAsset, targetFolderId)
      } else {
        return
      }
      await refresh()
    } catch {
      // API client surfaces the validation error.
    }
  }

  const openTrash = async () => {
    setTrashOpen(true)
    const data = await colslandApi.listDocuments(projectId, {
      trash: true,
      page_size: 100,
    })
    setTrashDocuments(data.items)
  }

  const restoreDocument = async (document: ProjectDocumentSummary) => {
    await colslandApi.restoreDocument(projectId, document.id)
    setTrashDocuments(current => current.filter(item => item.id !== document.id))
    await refresh()
  }

  const renderDocument = (document: ProjectDocumentSummary, depth: number) => {
    const active = activeDocumentId === document.id
    return (
      <li
        key={`document-${document.id}`}
        draggable={canEdit}
        onDragStart={() => {
          window.__colslandDraggedDocument = document.id
          window.__colslandDraggedFolder = undefined
          window.__colslandDraggedAsset = undefined
        }}
        className={`group/row flex items-center gap-1 rounded-lg pr-1 ${active ? 'bg-accent text-accent-foreground' : 'hover:bg-accent/50'}`}
        style={{ paddingLeft: `${depth * 14 + 22}px` }}
      >
        <button
          type="button"
          className="flex min-w-0 flex-1 items-center gap-1.5 py-1.5 text-left"
          onClick={() =>
            router.push(`/colsland/projects/${projectId}/documents/${document.id}`)
          }
        >
          <FileText className="size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
          <span className="truncate text-xs">{document.title || t('untitled')}</span>
        </button>
        {canEdit && (
          <Button
            variant="ghost"
            size="icon"
            aria-label={t('deleteDocument')}
            className="text-destructive opacity-0 transition group-hover/row:opacity-100 focus-visible:opacity-100 hover:bg-destructive/10 hover:text-destructive"
            onClick={() => void deleteDocument(document)}
          >
            <Trash2 className="size-3" aria-hidden="true" />
          </Button>
        )}
      </li>
    )
  }

  const renderAsset = (asset: ProjectAsset, depth: number) => {
    const Icon = assetIcon(asset.content_type)
    return (
      <li
        key={`asset-${asset.id}`}
        draggable={canEdit}
        onDragStart={() => {
          window.__colslandDraggedAsset = asset.id
          window.__colslandDraggedFolder = undefined
          window.__colslandDraggedDocument = undefined
        }}
        className="group/row flex items-center gap-1 rounded-lg pr-1 hover:bg-accent/50"
        style={{ paddingLeft: `${depth * 14 + 22}px` }}
      >
        <button
          type="button"
          className="flex min-w-0 flex-1 items-center gap-1.5 py-1.5 text-left"
          onClick={() => setPreview(asset)}
        >
          <Icon className="size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
          <span className="truncate text-xs">{asset.original_name}</span>
        </button>
        <Button
          variant="ghost"
          size="icon"
          aria-label={t('download')}
          className="opacity-0 transition group-hover/row:opacity-100 focus-visible:opacity-100"
          onClick={() => void downloadAuthenticatedAsset(asset.url, asset.original_name)}
        >
          <Download className="size-3" aria-hidden="true" />
        </Button>
        {canEdit && (
          <Button
            variant="ghost"
            size="icon"
            aria-label={t('deleteAsset')}
            className="text-destructive opacity-0 transition group-hover/row:opacity-100 focus-visible:opacity-100 hover:bg-destructive/10 hover:text-destructive"
            onClick={() => void deleteAsset(asset)}
          >
            <Trash2 className="size-3" aria-hidden="true" />
          </Button>
        )}
      </li>
    )
  }

  const renderFolder = (folder: FileTreeNode, depth: number): React.ReactNode => {
    const open = expanded.has(folder.id)
    const selected = selectedFolderId === folder.id
    const count = folder.asset_count + folder.document_count
    return (
      <li key={`folder-${folder.id}`}>
        <div
          className={`group/folder flex items-center gap-1 rounded-lg pr-1 ${selected ? 'bg-accent text-accent-foreground' : 'hover:bg-accent/50'}`}
          style={{ paddingLeft: `${depth * 14}px` }}
          draggable={canEdit}
          onDragStart={event => {
            event.dataTransfer.setData('text/colsland-folder', folder.id)
            window.__colslandDraggedFolder = folder.id
            window.__colslandDraggedDocument = undefined
            window.__colslandDraggedAsset = undefined
          }}
          onDragOver={event => event.preventDefault()}
          onDrop={event => {
            event.preventDefault()
            event.stopPropagation()
            void moveDragged(folder.id)
          }}
        >
          <button
            type="button"
            className="p-1"
            aria-label={open ? t('collapseFolder') : t('expandFolder')}
            onClick={() =>
              setExpanded(current => {
                const next = new Set(current)
                if (next.has(folder.id)) next.delete(folder.id)
                else next.add(folder.id)
                return next
              })
            }
          >
            {folder.children.length + folder.documents.length + folder.assets.length > 0 ? (
              open ? (
                <ChevronDown className="size-3.5" aria-hidden="true" />
              ) : (
                <ChevronRight className="size-3.5" aria-hidden="true" />
              )
            ) : (
              <span className="block size-3.5" />
            )}
          </button>
          <button
            type="button"
            className="flex min-w-0 flex-1 items-center gap-1.5 py-1.5 text-left"
            onClick={() => setSelectedFolderId(folder.id)}
          >
            {open ? (
              <FolderOpen className="size-3.5 shrink-0" aria-hidden="true" />
            ) : (
              <Folder className="size-3.5 shrink-0" aria-hidden="true" />
            )}
            <span className="truncate text-xs">{folder.name}</span>
            {count > 0 && (
              <span className="ml-auto pr-1 text-[10px] text-muted-foreground">
                {count}
              </span>
            )}
          </button>
          {canEdit && (
            <span className="flex opacity-0 transition group-hover/folder:opacity-100 focus-within:opacity-100">
              <Button
                variant="ghost"
                size="icon"
                aria-label={t('renameFolder')}
                onClick={() => openRenameFolder(folder)}
              >
                <Pencil className="size-3" aria-hidden="true" />
              </Button>
              <Button
                variant="ghost"
                size="icon"
                aria-label={t('deleteFolder')}
                className="text-destructive hover:bg-destructive/10 hover:text-destructive"
                onClick={() => void deleteFolder(folder)}
              >
                <Trash2 className="size-3" aria-hidden="true" />
              </Button>
            </span>
          )}
        </div>
        {open && (
          <ul>
            {folder.children.map(child => renderFolder(child, depth + 1))}
            {folder.documents.map(document => renderDocument(document, depth + 1))}
            {folder.assets.map(asset => renderAsset(asset, depth + 1))}
          </ul>
        )}
      </li>
    )
  }

  const hasFiles = fileTree
    ? fileTree.folders.length > 0 ||
      fileTree.root.documents.length > 0 ||
      fileTree.root.assets.length > 0
    : false

  return (
    <>
      <SidebarHeader className="h-12 shrink-0 justify-center gap-0 border-b px-2 py-0">
        <div className="flex h-full items-center justify-center gap-1">
          {canEdit && (
            <>
              <Tooltip>
                <TooltipTrigger
                  render={
                    <Button
                      variant="ghost"
                      size="icon"
                      aria-label={t('newDocument')}
                      disabled={busy}
                      onClick={() => void createDocument()}
                    >
                      <FilePlus2 className="size-4" aria-hidden="true" />
                    </Button>
                  }
                />
                <TooltipContent>{t('newDocument')}</TooltipContent>
              </Tooltip>
              <Tooltip>
                <TooltipTrigger
                  render={
                    <Button
                      variant="ghost"
                      size="icon"
                      aria-label={t('newFolder')}
                      onClick={() => setCreatingFolder(value => !value)}
                    >
                      <FolderPlus className="size-4" aria-hidden="true" />
                    </Button>
                  }
                />
                <TooltipContent>{t('newFolder')}</TooltipContent>
              </Tooltip>
              <Tooltip>
                <TooltipTrigger
                  render={
                    <Button
                      variant="ghost"
                      size="icon"
                      aria-label={t('uploadAsset')}
                      onClick={() => setUploadOpen(true)}
                    >
                      <Upload className="size-4" aria-hidden="true" />
                    </Button>
                  }
                />
                <TooltipContent>{t('uploadAsset')}</TooltipContent>
              </Tooltip>
            </>
          )}
          <Tooltip>
            <TooltipTrigger
              render={
                <Button
                  variant="ghost"
                  size="icon"
                  aria-label={t('trashTitle')}
                  onClick={() => void openTrash()}
                >
                  <Trash2 className="size-4" aria-hidden="true" />
                </Button>
              }
            />
            <TooltipContent>{t('trashTitle')}</TooltipContent>
          </Tooltip>
          <Tooltip>
            <TooltipTrigger render={<SidebarTrigger className="shrink-0" />} />
            <TooltipContent>{commonT('toggleSidebar')}</TooltipContent>
          </Tooltip>
        </div>
      </SidebarHeader>

      <SidebarContent
        className="p-2"
        onDragOver={event => event.preventDefault()}
        onDrop={event => {
          event.preventDefault()
          void moveDragged(null)
        }}
      >
        {creatingFolder && (
          <div className="flex gap-1.5 px-1 pb-1">
            <Input
              value={folderName}
              onChange={event => setFolderName(event.target.value)}
              placeholder={t('folderName')}
              aria-label={t('folderName')}
              className="h-8 text-xs"
              autoFocus
              onKeyDown={event => {
                if (event.key === 'Enter') void createFolder()
                if (event.key === 'Escape') setCreatingFolder(false)
              }}
            />
            <Button size="sm" disabled={!folderName.trim() || busy} onClick={() => void createFolder()}>
              {t('create')}
            </Button>
          </div>
        )}

        {!hasFiles ? (
          <p className="px-2 py-6 text-center text-[11px] text-muted-foreground">
            {t('filesEmpty')}
          </p>
        ) : (
          <ul>
            {folders.map(folder => renderFolder(folder, 0))}
            {(fileTree?.root.documents ?? []).map(document => renderDocument(document, 0))}
            {(fileTree?.root.assets ?? []).map(asset => renderAsset(asset, 0))}
          </ul>
        )}
      </SidebarContent>

      <AssetPreviewDialog asset={preview} onOpenChange={() => setPreview(null)} />

      <Dialog open={trashOpen} onOpenChange={setTrashOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t('trashTitle')}</DialogTitle>
          </DialogHeader>
          {trashDocuments.length === 0 ? (
            <p className="py-6 text-center text-xs text-muted-foreground">{t('trashEmpty')}</p>
          ) : (
            <ul className="divide-y rounded-lg border">
              {trashDocuments.map(document => (
                <li key={document.id} className="flex items-center gap-2 p-2">
                  <span className="min-w-0 flex-1 truncate text-xs">
                    {document.title || t('untitled')}
                  </span>
                  <Button
                    variant="ghost"
                    size="icon"
                    aria-label={t('restoreDocument')}
                    onClick={() => void restoreDocument(document)}
                  >
                    <RotateCcw className="size-3.5" aria-hidden="true" />
                  </Button>
                </li>
              ))}
            </ul>
          )}
        </DialogContent>
      </Dialog>

      <Dialog
        open={Boolean(renamingFolder)}
        onOpenChange={open => {
          if (!open) setRenamingFolder(null)
        }}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t('renameFolder')}</DialogTitle>
          </DialogHeader>
          <Input
            value={renameValue}
            onChange={event => setRenameValue(event.target.value)}
            placeholder={t('renameFolderPrompt')}
            aria-label={t('renameFolderPrompt')}
            autoFocus
            maxLength={100}
            onKeyDown={event => {
              if (event.key === 'Enter') void submitRenameFolder()
            }}
          />
          <DialogFooter>
            <Button variant="outline" onClick={() => setRenamingFolder(null)}>
              {t('cancel')}
            </Button>
            <Button
              disabled={!renameValue.trim() || renameBusy}
              onClick={() => void submitRenameFolder()}
            >
              {t('save')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <UploadAssetsDialog
        open={uploadOpen}
        onOpenChange={setUploadOpen}
        projectId={projectId}
        initialFolderId={selectedFolderId}
        folders={folders}
        onUploaded={refresh}
      />
    </>
  )
}
