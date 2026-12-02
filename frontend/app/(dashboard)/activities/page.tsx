'use client'

import { RoutePermissionGuard } from '@/components/auth/permission-guard'
import { Header } from '@/components/layout/header'
import { useTranslations } from '@/lib/i18n'
import { useDocumentMetadata } from '@/lib/document-title'
import { ActivitiesClient } from './_components/activities-client'

export default function ActivitiesPage() {
  const t = useTranslations('activities')
  useDocumentMetadata({ title: t('title'), description: t('description') })

  return (
    <RoutePermissionGuard>
      <div className="flex h-full flex-col">
        <Header />
        <div className="flex flex-1 flex-col gap-4 overflow-auto p-4">
          <ActivitiesClient />
        </div>
      </div>
    </RoutePermissionGuard>
  )
}
