'use client'

import * as React from 'react'
import { useParams, useRouter } from '@/lib/navigation'
import { useTranslations } from '@/lib/i18n'
import {
  ChevronDown,
  ChevronRight,
  Download,
  FilePlus2,
  FileText,
  Folder,
  FolderOpen,
  FolderPlus,
  Pencil,
  RotateCcw,
  Trash2,
  Upload,
} from 'lucide-react'
import { FileTypeIcon } from '@/components/file-type-icon'
import {
  colslandApi,
  type FileTreeNode,
  type ProjectAsset,
  type ProjectDocumentSummary,
  type TrashData,
  type TrashFolder,
} from '@/lib/api'
import { downloadAuthenticatedAsset } from '@/components/chat/authenticated-asset'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import {
  SidebarContent,
  SidebarHeader,
  useSidebar,
} from '@/components/ui/sidebar'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { UploadAssetsDialog } from './upload-assets-dialog'
import {
  CreateDocumentDialog,
  CreateFolderDialog,
} from './create-project-item-dialogs'
import { ConfirmDialog } from './confirm-dialog'
import { useWorkspace } from './workspace-context'

declare global {
  interface Window {
    __colslandDraggedFolder?: string
    __colslandDraggedDocument?: string
    __colslandDraggedAsset?: string
  }
}

const TREE_LOADING_ROW_WIDTHS = ['w-36', 'w-24', 'w-40', 'w-20', 'w-28']

function collectFolderIds(folders: FileTreeNode[]): string[] {
  return folders.flatMap(folder => [
    folder.id,
    ...collectFolderIds(folder.children),
  ])
}

export function ProjectTree() {
  const t = useTranslations('platform.colslandWorkspace')
  const router = useRouter()
  const params = useParams()
  const { isMobile, setOpenMobile } = useSidebar()
  const activeDocumentId = typeof params?.documentId === 'string' ? params.documentId : null
  const activeAssetId = typeof params?.assetId === 'string' ? params.assetId : null
  const routeFolderId = typeof params?.folderId === 'string' ? params.folderId : null
  const {
    projectId,
    fileTree,
    loading,
    selectedFolderId,
    setSelectedFolderId,
    canEdit,
    canManageTrash,
    refreshFileTree,
  } = useWorkspace()

  const [expanded, setExpanded] = React.useState<Set<string>>(new Set())
  const [expandedDocs, setExpandedDocs] = React.useState<Set<string>>(new Set())
  const [folderDialogOpen, setFolderDialogOpen] = React.useState(false)
  const [documentDialogOpen, setDocumentDialogOpen] = React.useState(false)
  const [trashOpen, setTrashOpen] = React.useState(false)
  const [trashData, setTrashData] = React.useState<TrashData | null>(null)
  const [confirmRequest, setConfirmRequest] = React.useState<{
    title: string
    description: string
    confirmLabel: string
    onConfirm: () => Promise<void>
  } | null>(null)
  const [renamingFolder, setRenamingFolder] = React.useState<FileTreeNode | null>(null)
  const [renameValue, setRenameValue] = React.useState('')
  const [renameBusy, setRenameBusy] = React.useState(false)
  const [uploadOpen, setUploadOpen] = React.useState(false)

  React.useEffect(() => {
    if (!loading && routeFolderId) setSelectedFolderId(routeFolderId)
  }, [routeFolderId, loading, setSelectedFolderId])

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

  const deleteFolder = (folder: FileTreeNode) => {
    const recursive =
      folder.children.length + folder.asset_count + folder.document_count > 0
    setConfirmRequest({
      title: t('moveToTrash'),
      description: t('deleteFolderConfirm', { name: folder.name }),
      confirmLabel: t('moveToTrash'),
      onConfirm: async () => {
        await colslandApi.deleteFolder(projectId, folder.id, recursive)
        if (selectedFolderId === folder.id) {
          setSelectedFolderId(folder.parent_id ?? null)
        }
        await refresh()
      },
    })
  }

  const deleteDocument = (document: ProjectDocumentSummary) => {
    setConfirmRequest({
      title: t('moveToTrash'),
      description: t('deleteDocumentConfirm', {
        title: document.title || t('untitled'),
      }),
      confirmLabel: t('moveToTrash'),
      onConfirm: async () => {
        await colslandApi.deleteDocument(projectId, document.id)
        await refresh()
        if (activeDocumentId === document.id) {
          router.push(`/colsland/projects/${projectId}`)
        }
      },
    })
  }

  const deleteAsset = async (asset: ProjectAsset) => {
    let usage: number
    try {
      usage = (await colslandApi.getAssetUsage(projectId, asset.asset_id))
        .document_count
    } catch {
      usage = 0
    }
    setConfirmRequest({
      title: t('moveToTrash'),
      description:
        usage > 0
          ? t('deleteAssetUsedConfirm', {
              name: asset.original_name,
              count: usage,
            })
          : t('deleteAssetConfirm', { name: asset.original_name }),
      confirmLabel: t('moveToTrash'),
      onConfirm: async () => {
        await colslandApi.deleteAsset(projectId, asset.id)
        await refresh()
        if (activeAssetId === asset.id) {
          router.push(`/colsland/projects/${projectId}`)
        }
      },
    })
  }

  const purgeFolder = (folder: TrashFolder) => {
    setConfirmRequest({
      title: t('permanentDelete'),
      description: t('permanentDeleteFolderConfirm', { name: folder.path }),
      confirmLabel: t('permanentDelete'),
      onConfirm: async () => {
        await colslandApi.purgeTrashFolder(projectId, folder.id)
        setTrashData(current =>
          current
            ? {
                ...current,
                folders: current.folders.filter(item => item.id !== folder.id),
              }
            : current,
        )
        await refresh()
      },
    })
  }

  const purgeDocument = (document: ProjectDocumentSummary) => {
    setConfirmRequest({
      title: t('permanentDelete'),
      description: t('permanentDeleteDocumentConfirm', {
        title: document.title || t('untitled'),
      }),
      confirmLabel: t('permanentDelete'),
      onConfirm: async () => {
        await colslandApi.purgeTrashDocument(projectId, document.id)
        setTrashData(current =>
          current
            ? {
                ...current,
                documents: current.documents.filter(
                  item => item.id !== document.id,
                ),
              }
            : current,
        )
      },
    })
  }

  const purgeAsset = (asset: ProjectAsset) => {
    setConfirmRequest({
      title: t('permanentDelete'),
      description: t('permanentDeleteAssetConfirm', {
        name: asset.original_name,
      }),
      confirmLabel: t('permanentDelete'),
      onConfirm: async () => {
        await colslandApi.purgeTrashAsset(projectId, asset.id)
        setTrashData(current =>
          current
            ? {
                ...current,
                assets: current.assets.filter(item => item.id !== asset.id),
              }
            : current,
        )
        await refresh()
      },
    })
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
    setTrashData(null)
    const data = await colslandApi.getTrash(projectId)
    setTrashData(data)
  }

  const restoreDocument = async (document: ProjectDocumentSummary) => {
    await colslandApi.restoreDocument(projectId, document.id)
    setTrashData(current =>
      current
        ? {
            ...current,
            documents: current.documents.filter(item => item.id !== document.id),
          }
        : current,
    )
    await refresh()
  }

  const restoreFolder = async (folderId: string) => {
    await colslandApi.restoreFolder(projectId, folderId)
    setTrashData(current =>
      current
        ? {
            ...current,
            folders: current.folders.filter(item => item.id !== folderId),
          }
        : current,
    )
    await refresh()
  }

  const restoreAsset = async (assetId: string) => {
    await colslandApi.restoreAsset(projectId, assetId)
    setTrashData(current =>
      current
        ? {
            ...current,
            assets: current.assets.filter(item => item.id !== assetId),
          }
        : current,
    )
    await refresh()
  }

  const renderDocument = (document: ProjectDocumentSummary, depth: number) => {
    const active = !activeAssetId && activeDocumentId === document.id
    const attachedAssets = document.assets ?? []
    const hasAssets = attachedAssets.length > 0
    const isExpanded = expandedDocs.has(document.id)
    const toggleDoc = () => {
      setExpandedDocs(current => {
        const next = new Set(current)
        if (next.has(document.id)) next.delete(document.id)
        else next.add(document.id)
        return next
      })
    }
    return (
      <React.Fragment key={`document-${document.id}`}>
        <li
          draggable={canEdit}
          onDragStart={() => {
            window.__colslandDraggedDocument = document.id
            window.__colslandDraggedFolder = undefined
            window.__colslandDraggedAsset = undefined
          }}
          className={`group/row flex cursor-pointer items-center gap-1 rounded-lg pr-1 ${active ? 'bg-accent text-accent-foreground' : 'hover:bg-accent/50'}`}
          style={{ paddingLeft: `${depth * 14 + (hasAssets ? 6 : 22)}px` }}
        >
          {hasAssets && (
            <button
              type="button"
              aria-label={isExpanded ? t('collapse') : t('expand')}
              aria-expanded={isExpanded}
              className="inline-flex size-4 shrink-0 items-center justify-center rounded text-muted-foreground hover:bg-accent"
              onClick={event => {
                event.stopPropagation()
                toggleDoc()
              }}
            >
              {isExpanded ? (
                <ChevronDown className="size-3" aria-hidden="true" />
              ) : (
                <ChevronRight className="size-3" aria-hidden="true" />
              )}
            </button>
          )}
          <button
            type="button"
            className="flex min-w-0 flex-1 cursor-pointer items-center gap-1.5 py-1.5 text-left"
            onClick={() => {
              if (isMobile) setOpenMobile(false)
              router.push(`/colsland/projects/${projectId}/documents/${document.id}`)
            }}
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
        {hasAssets && isExpanded && (
          <li className="list-none">
            <ul className="space-y-0.5">
              {attachedAssets.map(asset => renderAsset(asset, depth + 1))}
            </ul>
          </li>
        )}
      </React.Fragment>
    )
  }

  const renderAsset = (asset: ProjectAsset, depth: number) => {
    const active = activeAssetId === asset.id
    return (
      <li
        key={`asset-${asset.id}`}
        draggable={canEdit}
        onDragStart={() => {
          window.__colslandDraggedAsset = asset.id
          window.__colslandDraggedFolder = undefined
          window.__colslandDraggedDocument = undefined
        }}
        className={`group/row flex cursor-pointer items-center gap-1 rounded-lg pr-1 ${active ? 'bg-accent text-accent-foreground' : 'hover:bg-accent/50'}`}
        style={{ paddingLeft: `${depth * 14 + 22}px` }}
      >
        <button
          type="button"
          className="flex min-w-0 flex-1 cursor-pointer items-center gap-1.5 py-1.5 text-left"
          onClick={() => {
            if (isMobile) setOpenMobile(false)
            router.push(`/colsland/projects/${projectId}/files/${asset.id}`)
          }}
        >
          <FileTypeIcon
            filename={asset.original_name}
            mimeType={asset.content_type}
            className="size-3.5 shrink-0"
          />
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
    const selected = selectedFolderId === folder.id || routeFolderId === folder.id
    return (
      <li key={`folder-${folder.id}`}>
        <div
          className={`group/folder flex cursor-pointer items-center gap-1 rounded-lg pr-1 ${selected ? 'bg-accent text-accent-foreground' : 'hover:bg-accent/50'}`}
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
            className="cursor-pointer p-1"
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
            className="flex min-w-0 flex-1 cursor-pointer items-center gap-1.5 py-1.5 text-left"
            onClick={() => {
              setSelectedFolderId(folder.id)
              if (isMobile) setOpenMobile(false)
              router.push(`/colsland/projects/${projectId}/folders/${folder.id}`)
            }}
          >
            {open ? (
              <FolderOpen className="size-3.5 shrink-0" aria-hidden="true" />
            ) : (
              <Folder className="size-3.5 shrink-0" aria-hidden="true" />
            )}
            <span className="truncate text-xs">{folder.name}</span>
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
      <SidebarHeader className="h-12 shrink-0 gap-0 px-2 py-0">
        <div className="flex h-full items-center gap-1">
          {loading ? (
            <div className="flex items-center gap-1" aria-hidden="true">
              {[0, 1, 2].map(index => (
                <Skeleton key={index} className="size-7 rounded-md" />
              ))}
            </div>
          ) : (
            <>
              {canEdit && (
                <>
                  <Tooltip>
                    <TooltipTrigger
                      render={
                        <Button
                          variant="ghost"
                          size="icon"
                          aria-label={t('newDocument')}
                          onClick={() => setDocumentDialogOpen(true)}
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
                          onClick={() => setFolderDialogOpen(true)}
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
              {canManageTrash && (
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
              )}
            </>
          )}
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
        {loading ? (
          <div className="space-y-1 pt-1" aria-hidden="true">
            {TREE_LOADING_ROW_WIDTHS.map((width, index) => (
              <div key={index} className="flex items-center gap-2 px-1 py-1.5">
                <Skeleton className="size-4 shrink-0 rounded" />
                <Skeleton className={`h-3.5 ${width}`} />
              </div>
            ))}
          </div>
        ) : !hasFiles ? (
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

      <Dialog open={trashOpen} onOpenChange={setTrashOpen}>
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>{t('trashTitle')}</DialogTitle>
          </DialogHeader>
          {!trashData ? (
            <p className="py-6 text-center text-xs text-muted-foreground">
              {t('trashLoading')}
            </p>
          ) : trashData.folders.length +
              trashData.documents.length +
              trashData.assets.length ===
            0 ? (
            <p className="py-6 text-center text-xs text-muted-foreground">
              {t('trashEmpty')}
            </p>
          ) : (
            <div className="max-h-[60vh] space-y-4 overflow-y-auto">
              {trashData.folders.length > 0 && (
                <section>
                  <h3 className="mb-1.5 text-xs font-medium">
                    {t('trashFolders')}
                  </h3>
                  <ul className="divide-y rounded-lg border">
                    {trashData.folders.map(folder => (
                      <li key={folder.id} className="flex items-center gap-2 p-2">
                        <Folder
                          className="size-3.5 shrink-0 text-muted-foreground"
                          aria-hidden="true"
                        />
                        <div className="min-w-0 flex-1">
                          <p className="truncate text-xs">{folder.path}</p>
                          <p className="text-[10px] text-muted-foreground">
                            {t('trashFolderSummary', {
                              folders: folder.folder_count,
                              documents: folder.document_count,
                              files: folder.asset_count,
                            })}
                          </p>
                        </div>
                        <Button
                          variant="ghost"
                          size="icon"
                          aria-label={t('restoreFolder')}
                          onClick={() => void restoreFolder(folder.id)}
                        >
                          <RotateCcw className="size-3.5" aria-hidden="true" />
                        </Button>
                        <Button
                          variant="ghost"
                          size="icon"
                          aria-label={t('permanentDelete')}
                          className="text-destructive hover:bg-destructive/10 hover:text-destructive"
                          onClick={() => purgeFolder(folder)}
                        >
                          <Trash2 className="size-3.5" aria-hidden="true" />
                        </Button>
                      </li>
                    ))}
                  </ul>
                </section>
              )}

              {trashData.documents.length > 0 && (
                <section>
                  <h3 className="mb-1.5 text-xs font-medium">
                    {t('trashDocuments')}
                  </h3>
                  <ul className="divide-y rounded-lg border">
                    {trashData.documents.map(document => (
                      <li
                        key={document.id}
                        className="flex items-center gap-2 p-2"
                      >
                        <FileText
                          className="size-3.5 shrink-0 text-muted-foreground"
                          aria-hidden="true"
                        />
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
                        <Button
                          variant="ghost"
                          size="icon"
                          aria-label={t('permanentDelete')}
                          className="text-destructive hover:bg-destructive/10 hover:text-destructive"
                          onClick={() => purgeDocument(document)}
                        >
                          <Trash2 className="size-3.5" aria-hidden="true" />
                        </Button>
                      </li>
                    ))}
                  </ul>
                </section>
              )}

              {trashData.assets.length > 0 && (
                <section>
                  <h3 className="mb-1.5 text-xs font-medium">
                    {t('trashAssets')}
                  </h3>
                  <ul className="divide-y rounded-lg border">
                    {trashData.assets.map(asset => (
                      <li key={asset.id} className="flex items-center gap-2 p-2">
                        <FileTypeIcon
                          filename={asset.original_name}
                          mimeType={asset.content_type}
                          className="size-3.5 shrink-0"
                        />
                        <span className="min-w-0 flex-1 truncate text-xs">
                          {asset.original_name}
                        </span>
                        <Button
                          variant="ghost"
                          size="icon"
                          aria-label={t('restoreAsset')}
                          onClick={() => void restoreAsset(asset.id)}
                        >
                          <RotateCcw className="size-3.5" aria-hidden="true" />
                        </Button>
                        <Button
                          variant="ghost"
                          size="icon"
                          aria-label={t('permanentDelete')}
                          className="text-destructive hover:bg-destructive/10 hover:text-destructive"
                          onClick={() => purgeAsset(asset)}
                        >
                          <Trash2 className="size-3.5" aria-hidden="true" />
                        </Button>
                      </li>
                    ))}
                  </ul>
                </section>
              )}
            </div>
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

      <CreateFolderDialog
        open={folderDialogOpen}
        onOpenChange={setFolderDialogOpen}
        projectId={projectId}
        folders={folders}
        initialFolderId={selectedFolderId}
        onCreated={async folder => {
          setExpanded(current => new Set(current).add(folder.id))
          setSelectedFolderId(folder.id)
          await refresh()
        }}
      />

      <CreateDocumentDialog
        open={documentDialogOpen}
        onOpenChange={setDocumentDialogOpen}
        projectId={projectId}
        folders={folders}
        initialFolderId={selectedFolderId}
        onCreated={async document => {
          await refresh()
          router.push(`/colsland/projects/${projectId}/documents/${document.id}`)
        }}
      />

      <ConfirmDialog
        open={Boolean(confirmRequest)}
        onOpenChange={open => {
          if (!open) setConfirmRequest(null)
        }}
        title={confirmRequest?.title ?? ''}
        description={confirmRequest?.description ?? ''}
        confirmLabel={confirmRequest?.confirmLabel ?? t('permanentDelete')}
        onConfirm={confirmRequest?.onConfirm ?? (async () => {})}
      />
    </>
  )
}
