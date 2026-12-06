'use client'

import * as React from 'react'
import { useTranslations } from '@/lib/i18n'
import {
  fetchAuthenticatedAssetBlob,
} from '@/components/chat/authenticated-asset'
import { FilePreviewPanel } from '@/components/file-preview/file-preview-panel'
import { getFilePreviewMode } from '@/components/file-preview/file-preview-types'
import { colslandApi, type ProjectAsset } from '@/lib/api'
import { absoluteMediaUrl } from '@/lib/collab/media'
import { useWorkspace } from './workspace-context'

export function AssetPreviewPanel({
  asset,
  onClose,
}: {
  asset: ProjectAsset | null
  onClose?: () => void
}) {
  const t = useTranslations('platform.colslandWorkspace')
  const { projectId } = useWorkspace()
  const mode = asset
    ? getFilePreviewMode({
        filename: asset.original_name,
        mimeType: asset.content_type,
      })
    : null
  const streamMode = mode === 'video' || mode === 'audio'
  const [streamUrl, setStreamUrl] = React.useState<string | null>(null)
  const [streamFailed, setStreamFailed] = React.useState(false)

  React.useEffect(() => {
    if (!asset || !streamMode) {
      setStreamUrl(null)
      return
    }
    let cancelled = false
    setStreamUrl(null)
    setStreamFailed(false)
    void colslandApi
      .getAssetMediaUrl(projectId, asset.asset_id || asset.id)
      .then(({ url }) => {
        if (!cancelled) setStreamUrl(absoluteMediaUrl(url))
      })
      .catch(() => {
        if (!cancelled) setStreamFailed(true)
      })
    return () => {
      cancelled = true
    }
  }, [asset, projectId, streamMode])

  const canStream = streamMode && !streamFailed

  const loadFile = React.useCallback(async () => {
    if (!asset) throw new Error('asset_missing')
    return fetchAuthenticatedAssetBlob(absoluteMediaUrl(asset.url))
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
      {file && canStream && !streamUrl && (
        <div className="flex min-h-40 items-center justify-center text-sm text-muted-foreground">
          {t('loadingPreview')}
        </div>
      )}
      {file && (!canStream || streamUrl) && (
        <div className="min-h-0 flex-1">
          <FilePreviewPanel
            file={file}
            loadFile={canStream ? undefined : loadFile}
            streamUrl={canStream ? streamUrl ?? undefined : undefined}
            maxPreviewBytes={50 * 1024 * 1024}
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
