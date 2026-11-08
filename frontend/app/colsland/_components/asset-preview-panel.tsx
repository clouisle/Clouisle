'use client'

import * as React from 'react'
import { useTranslations } from 'next-intl'
import {
  fetchAuthenticatedAssetBlob,
} from '@/components/chat/authenticated-asset'
import { FilePreviewPanel } from '@/components/file-preview/file-preview-panel'
import type { ProjectAsset } from '@/lib/api'

export function AssetPreviewPanel({
  asset,
  onClose,
}: {
  asset: ProjectAsset | null
  onClose?: () => void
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
    <div className="flex h-full min-h-0 flex-col">
      {file && (
        <div className="min-h-0 flex-1">
          <FilePreviewPanel
            file={file}
            loadFile={loadFile}
            onClose={onClose}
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
    </div>
  )
}
