'use client'

import * as React from 'react'
import { useTranslations } from 'next-intl'
import {
  fetchAuthenticatedAssetBlob,
} from '@/components/chat/authenticated-asset'
import { FilePreviewPanel } from '@/components/file-preview/file-preview-panel'
import { Dialog, DialogContent } from '@/components/ui/dialog'
import type { ProjectAsset } from '@/lib/api'

export function AssetPreviewDialog({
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
