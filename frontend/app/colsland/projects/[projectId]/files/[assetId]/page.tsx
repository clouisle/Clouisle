'use client'

import { useParams } from '@/lib/navigation'
import { useTranslations } from '@/lib/i18n'
import { AssetPreviewPanel } from '@/app/colsland/_components/asset-preview-panel'
import { useWorkspace } from '@/app/colsland/_components/workspace-context'
import { Skeleton } from '@/components/ui/skeleton'
import { findProjectAsset } from '@/lib/colsland-tree'

export default function ProjectFilePage() {
  const t = useTranslations('platform.colslandWorkspace')
  const params = useParams()
  const assetId = typeof params?.assetId === 'string' ? params.assetId : ''
  const { fileTree, loading } = useWorkspace()
  const asset = findProjectAsset(fileTree, assetId)

  if (loading) {
    return <Skeleton className="h-full min-h-40 rounded-xl" />
  }

  if (!asset) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
        {t('fileUnavailable')}
      </div>
    )
  }

  return (
    <div className="h-full min-h-0">
      <AssetPreviewPanel asset={asset} />
    </div>
  )
}
