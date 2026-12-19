'use client'

import * as React from 'react'
import Link from '@/lib/link'
import { useTranslations } from '@/lib/i18n'
import { useCanPerform } from '@/components/permission-guard'
import { integrationsApi, type Integration } from '@/lib/api/admin/integrations'
import { Skeleton } from '@/components/ui/skeleton'
import type { EmailSettings } from '@/lib/api/site-settings'
import { EmailSettingsTab } from '../_components'

export default function EmailIntegrationPage() {
  const t = useTranslations('siteSettings')
  const { canPerform } = useCanPerform()
  const [settings, setSettings] = React.useState<EmailSettings | null>(null)
  const [integration, setIntegration] = React.useState<Integration | null>(null)

  React.useEffect(() => {
    void Promise.all([integrationsApi.getEmail(), integrationsApi.list()])
      .then(([email, instances]) => {
        setSettings(email)
        setIntegration(instances.find((instance) => instance.provider_type === 'email') ?? null)
      })
      .catch(() => {
        // API interceptor handles backend errors.
      })
  }, [])

  return <div className="space-y-6">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h1 className="text-2xl font-semibold">{t('integrations.email')}</h1>
      <Link href="/site-settings/integrations">{t('integrations.back')}</Link>
    </div>
    {settings
      ? <EmailSettingsTab
          settings={settings}
          onSettingsChange={setSettings}
          canUpdate={canPerform('admin:integrations:settings:update')}
          credentialsConfigured={integration?.credentials_configured}
        />
      : (
        <div className="space-y-4 rounded-xl border p-6" aria-busy="true">
          <Skeleton className="h-6 w-36" />
          <Skeleton className="h-4 w-64" />
          <div className="space-y-3 pt-2">
            <Skeleton className="h-10 w-full" />
            <Skeleton className="h-10 w-full" />
            <Skeleton className="h-10 w-full" />
          </div>
        </div>
      )}
  </div>
}
