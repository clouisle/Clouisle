'use client'

import { useRouteError } from 'react-router-dom'
import { useTranslations } from '@/lib/i18n'
import { Button } from '@/components/ui/button'

/**
 * Router-level error boundary. React Router's default renders developer
 * diagnostics, so replace it with the product's generic load-failure UI.
 */
export function RouteErrorFallback() {
  const t = useTranslations('common')
  const error = useRouteError()
  console.error(error)

  return (
    <div role="alert" className="flex min-h-screen flex-col items-center justify-center gap-4 bg-background p-6 text-center">
      <h1 className="text-2xl font-semibold">{t('loadFailed')}</h1>
      <Button onClick={() => window.location.reload()}>{t('retry')}</Button>
    </div>
  )
}
