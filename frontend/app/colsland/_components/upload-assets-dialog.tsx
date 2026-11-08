'use client'

import * as React from 'react'
import { useTranslations } from 'next-intl'
import { FileText, Loader2, Upload, X } from 'lucide-react'
import { toast } from 'sonner'
import { colslandApi, type FileTreeNode } from '@/lib/api'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Progress } from '@/components/ui/progress'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'

const MAX_FILE_SIZE_MB = 50
const MAX_FILE_SIZE_BYTES = MAX_FILE_SIZE_MB * 1024 * 1024
const UPLOAD_GROUPS = [
  { key: 'uploadGroupPdf', extensions: ['.pdf'] },
  { key: 'uploadGroupWord', extensions: ['.doc', '.docx'] },
  { key: 'uploadGroupExcel', extensions: ['.xls', '.xlsx', '.csv'] },
  { key: 'uploadGroupPowerpoint', extensions: ['.ppt', '.pptx'] },
  {
    key: 'uploadGroupImages',
    extensions: ['.jpg', '.jpeg', '.png', '.gif', '.webp', '.svg', '.ico'],
  },
  {
    key: 'uploadGroupText',
    extensions: ['.txt', '.md', '.html', '.htm', '.json'],
  },
] as const
const ACCEPTED_EXTENSIONS = UPLOAD_GROUPS.flatMap(
  group => group.extensions as readonly string[],
)

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

function validateFile(file: File): string | null {
  const extension = `.${file.name.split('.').pop()?.toLowerCase() ?? ''}`
  if (!ACCEPTED_EXTENSIONS.includes(extension)) {
    return `unsupported:${extension}`
  }
  if (file.size > MAX_FILE_SIZE_BYTES) {
    return `too-large:${MAX_FILE_SIZE_MB}`
  }
  return null
}

interface FolderOption {
  id: string
  label: string
}

function collectFolderOptions(
  folders: FileTreeNode[],
  trail: string[] = [],
): FolderOption[] {
  return folders.flatMap(folder => {
    const path = [...trail, folder.name]
    return [
      { id: folder.id, label: path.join(' / ') },
      ...collectFolderOptions(folder.children, path),
    ]
  })
}

export function UploadAssetsDialog({
  open,
  onOpenChange,
  projectId,
  initialFolderId,
  folders,
  onUploaded,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  projectId: string
  initialFolderId: string | null
  folders: FileTreeNode[]
  onUploaded: () => Promise<void>
}) {
  const t = useTranslations('platform.colslandWorkspace')
  const [files, setFiles] = React.useState<File[]>([])
  const [dragOver, setDragOver] = React.useState(false)
  const [uploading, setUploading] = React.useState(false)
  const [progress, setProgress] = React.useState(0)
  const [targetFolderId, setTargetFolderId] = React.useState<string | null>(
    initialFolderId,
  )
  const fileInput = React.useRef<HTMLInputElement>(null)
  const folderOptions = React.useMemo(
    () => collectFolderOptions(folders),
    [folders],
  )
  const selectedFolderLabel = targetFolderId
    ? folderOptions.find(folder => folder.id === targetFolderId)?.label ??
      t('rootFolderName')
    : t('rootFolderName')
  const supportedTypes = UPLOAD_GROUPS.map(
    group => `${t(group.key)} (${group.extensions.join(', ')})`,
  ).join(' · ')

  React.useEffect(() => {
    if (open) setTargetFolderId(initialFolderId)
  }, [open, initialFolderId])

  React.useEffect(() => {
    if (open) return
    setFiles([])
    setProgress(0)
  }, [open])

  const addFiles = (selected: FileList | null) => {
    if (!selected?.length) return
    const accepted: File[] = []
    const rejected: string[] = []
    for (const file of Array.from(selected)) {
      const error = validateFile(file)
      if (error?.startsWith('unsupported:')) {
        rejected.push(t('unsupportedFileType', { type: error.split(':')[1] }))
      } else if (error?.startsWith('too-large:')) {
        rejected.push(t('fileTooLarge', { size: `${MAX_FILE_SIZE_MB} MB` }))
      } else {
        accepted.push(file)
      }
    }
    if (rejected.length) toast.error(rejected.join('\n'))
    if (accepted.length) {
      setFiles(current => {
        const names = new Set(current.map(file => `${file.name}:${file.size}`))
        return [
          ...current,
          ...accepted.filter(file => !names.has(`${file.name}:${file.size}`)),
        ]
      })
    }
  }

  const upload = async () => {
    if (!files.length) return
    setUploading(true)
    setProgress(0)
    let uploaded = 0
    for (let index = 0; index < files.length; index += 1) {
      try {
        await colslandApi.uploadAsset(projectId, files[index], targetFolderId)
        uploaded += 1
      } catch {
        // The shared API client already surfaced the per-file error.
      }
      setProgress(((index + 1) / files.length) * 100)
    }
    setUploading(false)

    if (uploaded > 0) {
      toast.success(t('uploadSuccess', { count: uploaded }))
      onOpenChange(false)
      await onUploaded()
    }
    if (uploaded < files.length) {
      toast.error(
        t('uploadPartial', {
          uploaded,
          failed: files.length - uploaded,
        }),
      )
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>{t('uploadTitle')}</DialogTitle>
          <DialogDescription>{t('uploadDescription')}</DialogDescription>
        </DialogHeader>

        <div className="space-y-1.5">
          <span className="text-xs font-medium">{t('uploadTarget')}</span>
          <Select
            value={targetFolderId ?? '__root__'}
            onValueChange={value =>
              setTargetFolderId(value === '__root__' ? null : value)
            }
            disabled={uploading}
          >
            <SelectTrigger className="w-full" aria-label={t('uploadTarget')}>
              <SelectValue>{selectedFolderLabel}</SelectValue>
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="__root__">{t('rootFolderName')}</SelectItem>
              {folderOptions.map(folder => (
                <SelectItem key={folder.id} value={folder.id}>
                  {folder.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>

        <div
          className={`cursor-pointer rounded-xl border-2 border-dashed p-8 text-center transition-colors ${
            dragOver
              ? 'border-primary bg-primary/5'
              : 'border-muted-foreground/25 hover:border-muted-foreground/50'
          }`}
          onDragOver={event => {
            event.preventDefault()
            setDragOver(true)
          }}
          onDragLeave={event => {
            event.preventDefault()
            setDragOver(false)
          }}
          onDrop={event => {
            event.preventDefault()
            setDragOver(false)
            addFiles(event.dataTransfer.files)
          }}
          onClick={() => fileInput.current?.click()}
        >
          <Upload className="mx-auto size-9 text-muted-foreground" aria-hidden="true" />
          <p className="mt-3 text-sm">{t('uploadDropHint')}</p>
          <p className="mt-1 text-xs text-muted-foreground">
            {t('uploadSupportedLabel', { types: supportedTypes })}
          </p>
          <p className="text-xs text-muted-foreground">
            {t('uploadMaxSize', { size: `${MAX_FILE_SIZE_MB} MB` })}
          </p>
        </div>

        <input
          ref={fileInput}
          type="file"
          multiple
          accept={ACCEPTED_EXTENSIONS.join(',')}
          className="hidden"
          onChange={event => {
            addFiles(event.target.files)
            if (fileInput.current) fileInput.current.value = ''
          }}
        />

        {files.length > 0 && (
          <ul className="max-h-52 space-y-1 overflow-y-auto">
            {files.map(file => (
              <li
                key={`${file.name}:${file.size}`}
                className="flex items-center gap-2 rounded-lg border bg-muted/40 px-2 py-1.5"
              >
                <FileText className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                <span className="min-w-0 flex-1 truncate text-xs">{file.name}</span>
                <span className="shrink-0 text-[11px] text-muted-foreground">
                  {formatSize(file.size)}
                </span>
                <Button
                  variant="ghost"
                  size="icon"
                  aria-label={t('removeFile')}
                  disabled={uploading}
                  onClick={() => setFiles(current => current.filter(item => item !== file))}
                >
                  <X className="size-3.5" aria-hidden="true" />
                </Button>
              </li>
            ))}
          </ul>
        )}

        {uploading && (
          <div className="space-y-1.5">
            <Progress value={progress} />
            <p className="text-center text-[11px] text-muted-foreground">
              {t('uploading')} ({Math.round(progress)}%)
            </p>
          </div>
        )}

        <DialogFooter>
          <Button variant="outline" disabled={uploading} onClick={() => onOpenChange(false)}>
            {t('cancel')}
          </Button>
          <Button disabled={!files.length || uploading} onClick={() => void upload()}>
            {uploading ? (
              <>
                <Loader2 className="mr-2 size-4 animate-spin" aria-hidden="true" />
                {t('uploading')}
              </>
            ) : (
              <>
                <Upload className="mr-2 size-4" aria-hidden="true" />
                {t('uploadAction', { count: files.length })}
              </>
            )}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
