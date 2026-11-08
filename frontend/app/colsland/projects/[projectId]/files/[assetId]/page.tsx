'use client'

import { useParams } from 'next/navigation'
import { useTranslations } from 'next-intl'
import { AssetPreviewPanel } from '@/app/colsland/_components/asset-preview-panel'
import { useWorkspace } from '@/app/colsland/_components/workspace-context'
import { flattenAssets } from '@/lib/colsland-tree'

export default function ProjectFilePage() {
  const t = useTranslations('platform.colslandWorkspace')
  const params = useParams()
  const assetId = typeof params?.assetId === 'string' ? params.assetId : ''
  const { fileTree, loading } = useWorkspace()
  const asset = flattenAssets(fileTree).find(item => item.id === assetId) ?? null

  if (loading) {
    return <div className="h-full min-h-40 animate-pulse rounded-xl bg-muted/30" />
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
