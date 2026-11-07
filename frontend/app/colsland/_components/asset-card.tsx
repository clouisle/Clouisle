'use client'

import * as React from 'react'
import { useTranslations } from 'next-intl'
import {
  ChevronDown,
  ChevronRight,
  Download,
  File as FileIcon,
  FileArchive,
  FileImage,
  FileSpreadsheet,
  FileText,
  Folder,
  FolderOpen,
  FolderPlus,
  Pencil,
  Presentation,
  Trash2,
  Upload,
} from 'lucide-react'
import { colslandApi, type AssetTreeNode, type ProjectAsset } from '@/lib/api'
import {
  downloadAuthenticatedAsset,
  fetchAuthenticatedAssetBlob,
} from '@/components/chat/authenticated-asset'
import { FilePreviewPanel } from '@/components/file-preview/file-preview-panel'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { FloatingCard } from './floating-card'
import { useWorkspace } from './workspace-context'

declare global {
  interface Window {
    __colslandDraggedFolder?: string
    __colslandDraggedAsset?: string
  }
}

function formatSize(size: number): string {
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / (1024 * 1024)).toFixed(1)} MB`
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

function findFolderPath(
  folders: AssetTreeNode[],
  folderId: string | null,
  trail: AssetTreeNode[] = [],
): AssetTreeNode[] {
  if (folderId === null) return trail
  for (const folder of folders) {
    if (folder.id === folderId) return [...trail, folder]
    const found = findFolderPath(folder.children, folderId, [...trail, folder])
    if (found.length) return found
  }
  return []
}

function AssetPreviewDialog({
  asset,
  onOpenChange,
}: {
  asset: ProjectAsset | null
  onOpenChange: (open: boolean) => void
}) {
  const t = useTranslations('platform.colslandWorkspace')
  const loadFile = React.useCallback(async () => {
    if (!asset) throw new Error('asset_missing')
    return fetchAuthenticatedAssetBlob(asset.url)
  }, [asset])
  const file = asset
    ? {
        filename: asset.original_name,
        url: asset.url,
        mimeType: asset.content_type,
        size: asset.size,
      }
    : null

  return (
    <Dialog open={Boolean(asset)} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-5xl p-0">
        {file && (
          <div className="h-[78vh]">
            <FilePreviewPanel
              file={file}
              loadFile={loadFile}
              onClose={() => onOpenChange(false)}
              labels={{
                title: t('previewTitle'),
                loading: t('loadingPreview'),
                unavailable: t('previewUnsupported'),
                loadError: t('previewFailed'),
                tooLarge: t('previewTooLarge'),
                download: t('download'),
                close: t('close'),
              }}
            />
          </div>
        )}
      </DialogContent>
    </Dialog>
  )
}

function FolderNode({
  folder,
  depth,
  selectedId,
  expanded,
  onToggle,
  onSelect,
  onDropItem,
}: {
  folder: AssetTreeNode
  depth: number
  selectedId: string | null
  expanded: Set<string>
  onToggle: (id: string) => void
  onSelect: (id: string) => void
  onDropItem: (folderId: string | null) => void
}) {
  const isOpen = expanded.has(folder.id)
  const hasChildren = folder.children.length > 0
  return (
    <li>
      <div
        className={`flex items-center gap-1 rounded-lg pr-1 ${selectedId === folder.id ? 'bg-accent text-accent-foreground' : 'hover:bg-accent/50'}`}
        style={{ paddingLeft: `${depth * 12}px` }}
        draggable
        onDragStart={event => {
          event.dataTransfer.setData('text/colsland-folder', folder.id)
          window.__colslandDraggedFolder = folder.id
          window.__colslandDraggedAsset = undefined
        }}
        onDragOver={event => event.preventDefault()}
        onDrop={event => {
          event.preventDefault()
          event.stopPropagation()
          onDropItem(folder.id)
        }}
      >
        <button
          type="button"
          className="p-1"
          aria-label={isOpen ? 'collapse' : 'expand'}
          onClick={() => onToggle(folder.id)}
        >
          {hasChildren ? (
            isOpen ? (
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
          onClick={() => onSelect(folder.id)}
        >
          {isOpen ? (
            <FolderOpen className="size-3.5 shrink-0" aria-hidden="true" />
          ) : (
            <Folder className="size-3.5 shrink-0" aria-hidden="true" />
          )}
          <span className="truncate text-xs">{folder.name}</span>
          <span className="ml-auto pr-1 text-[10px] text-muted-foreground">
            {folder.asset_count}
          </span>
        </button>
      </div>
      {isOpen && hasChildren && (
        <ul>
          {folder.children.map(child => (
            <FolderNode
              key={child.id}
              folder={child}
              depth={depth + 1}
              selectedId={selectedId}
              expanded={expanded}
              onToggle={onToggle}
              onSelect={onSelect}
              onDropItem={onDropItem}
            />
          ))}
        </ul>
      )}
    </li>
  )
}

export function AssetCard({
  open,
  onOpenChange,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const t = useTranslations('platform.colslandWorkspace')
  const {
    projectId,
    assetTree,
    selectedFolderId,
    setSelectedFolderId,
    canEdit,
    refreshAssetTree,
  } = useWorkspace()
  const [expanded, setExpanded] = React.useState<Set<string>>(new Set())
  const [assets, setAssets] = React.useState<ProjectAsset[]>([])
  const [loading, setLoading] = React.useState(false)
  const [creatingFolder, setCreatingFolder] = React.useState(false)
  const [folderName, setFolderName] = React.useState('')
  const [preview, setPreview] = React.useState<ProjectAsset | null>(null)
  const [busy, setBusy] = React.useState(false)
  const fileInput = React.useRef<HTMLInputElement>(null)

  const loadAssets = React.useCallback(async () => {
    setLoading(true)
    try {
      const data = await colslandApi.listAssets(projectId, {
        folder_id: selectedFolderId,
        page_size: 100,
      })
      setAssets(data.items)
    } catch {
      setAssets([])
    } finally {
      setLoading(false)
    }
  }, [projectId, selectedFolderId])

  React.useEffect(() => {
    void loadAssets()
  }, [loadAssets])

  const folders = assetTree?.folders ?? []
  const path = findFolderPath(folders, selectedFolderId)

  const toggle = (id: string) => {
    setExpanded(current => {
      const next = new Set(current)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  const dropItem = async (targetFolderId: string | null) => {
    if (!canEdit) return
    const draggedFolder = window.__colslandDraggedFolder
    const draggedAsset = window.__colslandDraggedAsset
    window.__colslandDraggedFolder = undefined
    window.__colslandDraggedAsset = undefined
    try {
      if (draggedFolder) {
        if (draggedFolder === targetFolderId) return
        await colslandApi.updateFolder(projectId, draggedFolder, {
          parent_id: targetFolderId,
        })
      } else if (draggedAsset) {
        await colslandApi.moveAsset(projectId, draggedAsset, targetFolderId)
      } else {
        return
      }
      await Promise.all([refreshAssetTree(), loadAssets()])
    } catch {
      // API client surfaces the error.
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
      await refreshAssetTree()
      setExpanded(current => new Set(current).add(folder.id))
      setSelectedFolderId(folder.id)
    } finally {
      setBusy(false)
    }
  }

  const renameFolder = async () => {
    if (!selectedFolderId) return
    const current = path[path.length - 1]
    const name = window.prompt(t('renameFolderPrompt'), current?.name ?? '')
    if (!name?.trim()) return
    await colslandApi.updateFolder(projectId, selectedFolderId, { name: name.trim() })
    await refreshAssetTree()
  }

  const deleteFolder = async () => {
    if (!selectedFolderId) return
    const current = path[path.length - 1]
    const recursive = Boolean(current && current.asset_count > 0) || Boolean(current?.children.length)
    if (!window.confirm(t('deleteFolderConfirm', { name: current?.name ?? '' }))) return
    await colslandApi.deleteFolder(projectId, selectedFolderId, recursive)
    setSelectedFolderId(current?.parent_id ?? null)
    await refreshAssetTree()
  }

  const upload = async (files: FileList | null) => {
    if (!files?.length) return
    setBusy(true)
    try {
      for (const file of Array.from(files)) {
        await colslandApi.uploadAsset(projectId, file, selectedFolderId)
      }
      await Promise.all([refreshAssetTree(), loadAssets()])
    } finally {
      setBusy(false)
      if (fileInput.current) fileInput.current.value = ''
    }
  }

  const deleteAsset = async (asset: ProjectAsset) => {
    if (!window.confirm(t('deleteAssetConfirm', { name: asset.original_name }))) return
    await colslandApi.deleteAsset(projectId, asset.id)
    await Promise.all([refreshAssetTree(), loadAssets()])
  }

  return (
    <FloatingCard
      title={t('assetsTitle')}
      icon={<FolderOpen className="size-4 text-muted-foreground" aria-hidden="true" />}
      open={open}
      onOpenChange={onOpenChange}
    >
      <div className="space-y-3">
        <div
          className="flex items-center justify-between gap-2 rounded-lg border border-dashed px-2 py-1.5 text-[11px]"
          onDragOver={event => event.preventDefault()}
          onDrop={event => {
            event.preventDefault()
            void dropItem(null)
          }}
        >
          <button type="button" className="truncate text-left" onClick={() => setSelectedFolderId(null)}>
            {t('projectRoot')}
          </button>
          {canEdit && (
            <div className="flex shrink-0 items-center gap-0.5">
              <Button
                variant="ghost"
                size="icon"
                aria-label={t('newFolder')}
                onClick={() => setCreatingFolder(value => !value)}
              >
                <FolderPlus className="size-3.5" aria-hidden="true" />
              </Button>
              <Button
                variant="ghost"
                size="icon"
                aria-label={t('uploadAsset')}
                disabled={busy}
                onClick={() => fileInput.current?.click()}
              >
                <Upload className="size-3.5" aria-hidden="true" />
              </Button>
            </div>
          )}
        </div>
        <input
          ref={fileInput}
          type="file"
          multiple
          className="hidden"
          onChange={event => void upload(event.target.files)}
        />

        {creatingFolder && (
          <div className="flex gap-1.5">
            <Input
              value={folderName}
              onChange={event => setFolderName(event.target.value)}
              placeholder={t('folderName')}
              aria-label={t('folderName')}
              className="h-8 text-xs"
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

        {path.length > 0 && (
          <div className="flex items-center gap-1 text-[11px] text-muted-foreground">
            <button type="button" onClick={() => setSelectedFolderId(null)}>
              {t('projectRoot')}
            </button>
            {path.map(folder => (
              <React.Fragment key={folder.id}>
                <span aria-hidden="true">/</span>
                <button type="button" onClick={() => setSelectedFolderId(folder.id)}>
                  {folder.name}
                </button>
              </React.Fragment>
            ))}
            {canEdit && (
              <span className="ml-auto flex gap-0.5">
                <Button variant="ghost" size="icon" aria-label={t('renameFolder')} onClick={() => void renameFolder()}>
                  <Pencil className="size-3" aria-hidden="true" />
                </Button>
                <Button variant="ghost" size="icon" aria-label={t('deleteFolder')} onClick={() => void deleteFolder()}>
                  <Trash2 className="size-3" aria-hidden="true" />
                </Button>
              </span>
            )}
          </div>
        )}

        <ul className="space-y-0.5">
          {folders.map(folder => (
            <FolderNode
              key={folder.id}
              folder={folder}
              depth={0}
              selectedId={selectedFolderId}
              expanded={expanded}
              onToggle={toggle}
              onSelect={setSelectedFolderId}
              onDropItem={folderId => void dropItem(folderId)}
            />
          ))}
        </ul>

        <div className="border-t pt-2">
          {loading ? (
            <p className="py-3 text-center text-[11px] text-muted-foreground">{t('loadingAssets')}</p>
          ) : assets.length === 0 ? (
            <p className="py-3 text-center text-[11px] text-muted-foreground">{t('assetsEmpty')}</p>
          ) : (
            <ul className="space-y-0.5">
              {assets.map(asset => {
                const Icon = assetIcon(asset.content_type)
                return (
                  <li
                    key={asset.id}
                    className="group flex items-center gap-2 rounded-lg px-1.5 py-1.5 hover:bg-accent/50"
                    draggable
                    onDragStart={() => {
                      window.__colslandDraggedAsset = asset.id
                      window.__colslandDraggedFolder = undefined
                    }}
                  >
                    <Icon className="size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
                    <button
                      type="button"
                      className="min-w-0 flex-1 text-left"
                      onClick={() => setPreview(asset)}
                    >
                      <span className="block truncate text-xs">{asset.original_name}</span>
                      <span className="block text-[10px] text-muted-foreground">
                        {formatSize(asset.size)}
                      </span>
                    </button>
                    <Button
                      variant="ghost"
                      size="icon"
                      aria-label={t('download')}
                      onClick={() => void downloadAuthenticatedAsset(asset.url, asset.original_name)}
                    >
                      <Download className="size-3.5" aria-hidden="true" />
                    </Button>
                    {canEdit && (
                      <Button
                        variant="ghost"
                        size="icon"
                        aria-label={t('deleteAsset')}
                        className="opacity-0 transition group-hover:opacity-100 focus-visible:opacity-100"
                        onClick={() => void deleteAsset(asset)}
                      >
                        <Trash2 className="size-3.5" aria-hidden="true" />
                      </Button>
                    )}
                  </li>
                )
              })}
            </ul>
          )}
        </div>
      </div>
      <AssetPreviewDialog asset={preview} onOpenChange={() => setPreview(null)} />
    </FloatingCard>
  )
}
