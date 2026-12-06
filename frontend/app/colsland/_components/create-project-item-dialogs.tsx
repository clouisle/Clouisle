'use client'

import * as React from 'react'
import { useTranslations } from '@/lib/i18n'
import {
  colslandApi,
  type FileTreeNode,
  type ProjectDocument,
  type ProjectFolder,
} from '@/lib/api'
import { collectFolderOptions } from '@/lib/colsland-tree'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'

function useFolderTarget(
  folders: FileTreeNode[],
  initialFolderId: string | null,
) {
  const t = useTranslations('platform.colslandWorkspace')
  const [targetFolderId, setTargetFolderId] = React.useState<string | null>(
    initialFolderId,
  )
  const options = React.useMemo(
    () => collectFolderOptions(folders),
    [folders],
  )
  const label = targetFolderId
    ? options.find(option => option.id === targetFolderId)?.label ??
      t('rootFolderName')
    : t('rootFolderName')

  return { targetFolderId, setTargetFolderId, options, label }
}

export function CreateFolderDialog({
  open,
  onOpenChange,
  projectId,
  folders,
  initialFolderId,
  onCreated,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  projectId: string
  folders: FileTreeNode[]
  initialFolderId: string | null
  onCreated: (folder: ProjectFolder) => Promise<void> | void
}) {
  const t = useTranslations('platform.colslandWorkspace')
  const [name, setName] = React.useState('')
  const [busy, setBusy] = React.useState(false)
  const { targetFolderId, setTargetFolderId, options, label } =
    useFolderTarget(folders, initialFolderId)

  React.useEffect(() => {
    if (!open) return
    setName('')
    setTargetFolderId(initialFolderId)
  }, [open, initialFolderId, setTargetFolderId])

  const submit = async () => {
    const folderName = name.trim()
    if (!folderName) return
    setBusy(true)
    try {
      const folder = await colslandApi.createFolder(
        projectId,
        folderName,
        targetFolderId,
      )
      onOpenChange(false)
      await onCreated(folder)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{t('newFolder')}</DialogTitle>
        </DialogHeader>
        <div className="space-y-3">
          <div className="space-y-1.5">
            <span className="text-xs font-medium">{t('folderName')}</span>
            <Input
              value={name}
              onChange={event => setName(event.target.value)}
              maxLength={100}
              autoFocus
              placeholder={t('folderName')}
              aria-label={t('folderName')}
              onKeyDown={event => {
                if (event.key === 'Enter') void submit()
              }}
            />
          </div>
          <div className="space-y-1.5">
            <span className="text-xs font-medium">{t('uploadTarget')}</span>
            <Select
              value={targetFolderId ?? '__root__'}
              onValueChange={value =>
                setTargetFolderId(value === '__root__' ? null : value)
              }
              disabled={busy}
            >
              <SelectTrigger className="w-full" aria-label={t('uploadTarget')}>
                <SelectValue>{label}</SelectValue>
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="__root__">{t('rootFolderName')}</SelectItem>
                {options.map(option => (
                  <SelectItem key={option.id} value={option.id}>
                    {option.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        </div>
        <DialogFooter>
          <Button
            variant="outline"
            disabled={busy}
            onClick={() => onOpenChange(false)}
          >
            {t('cancel')}
          </Button>
          <Button
            disabled={!name.trim() || busy}
            onClick={() => void submit()}
          >
            {t('create')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

export function CreateDocumentDialog({
  open,
  onOpenChange,
  projectId,
  folders,
  initialFolderId,
  onCreated,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  projectId: string
  folders: FileTreeNode[]
  initialFolderId: string | null
  onCreated: (document: ProjectDocument) => Promise<void> | void
}) {
  const t = useTranslations('platform.colslandWorkspace')
  const [title, setTitle] = React.useState('')
  const [busy, setBusy] = React.useState(false)
  const { targetFolderId, setTargetFolderId, options, label } =
    useFolderTarget(folders, initialFolderId)

  React.useEffect(() => {
    if (!open) return
    setTitle('')
    setTargetFolderId(initialFolderId)
  }, [open, initialFolderId, setTargetFolderId])

  const submit = async () => {
    setBusy(true)
    try {
      const document = await colslandApi.createDocument(projectId, {
        title: title.trim(),
        folder_id: targetFolderId,
      })
      onOpenChange(false)
      await onCreated(document)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{t('newDocument')}</DialogTitle>
        </DialogHeader>
        <div className="space-y-3">
          <div className="space-y-1.5">
            <span className="text-xs font-medium">{t('documentTitle')}</span>
            <Input
              value={title}
              onChange={event => setTitle(event.target.value)}
              maxLength={255}
              autoFocus
              placeholder={t('untitled')}
              aria-label={t('documentTitle')}
              onKeyDown={event => {
                if (event.key === 'Enter') void submit()
              }}
            />
          </div>
          <div className="space-y-1.5">
            <span className="text-xs font-medium">{t('uploadTarget')}</span>
            <Select
              value={targetFolderId ?? '__root__'}
              onValueChange={value =>
                setTargetFolderId(value === '__root__' ? null : value)
              }
              disabled={busy}
            >
              <SelectTrigger className="w-full" aria-label={t('uploadTarget')}>
                <SelectValue>{label}</SelectValue>
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="__root__">{t('rootFolderName')}</SelectItem>
                {options.map(option => (
                  <SelectItem key={option.id} value={option.id}>
                    {option.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        </div>
        <DialogFooter>
          <Button
            variant="outline"
            disabled={busy}
            onClick={() => onOpenChange(false)}
          >
            {t('cancel')}
          </Button>
          <Button disabled={busy} onClick={() => void submit()}>
            {t('create')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
