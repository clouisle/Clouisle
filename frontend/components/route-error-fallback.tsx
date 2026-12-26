'use client'

import { useRouteError } from 'react-router-dom'
import { AlertTriangle, Home, RotateCw } from 'lucide-react'
import { useTranslations } from '@/lib/i18n'
import { Button } from '@/components/ui/button'

/**
 * Router-level error boundary. React Router's default renders developer
 * diagnostics, so replace it with a styled fallback matching `not-found.tsx`.
 */
export function RouteErrorFallback() {
  const t = useTranslations('common')
  const tErrors = useTranslations('errors')
  const error = useRouteError()
  console.error(error)

  return (
    <div
      role="alert"
      className="flex min-h-svh flex-col items-center justify-center bg-gradient-to-b from-background to-muted/20 px-4 py-8"
    >
      <div className="max-w-md space-y-6 text-center">
        {/* Status icon with subtle ambient glow matching not-found.tsx */}
        <div className="relative mx-auto flex size-20 items-center justify-center rounded-2xl border bg-card shadow-xs">
          <AlertTriangle className="size-9 text-destructive" aria-hidden="true" />
          <div className="absolute inset-0 -z-10 rounded-2xl bg-destructive/10 blur-2xl" />
        </div>

        {/* Error heading and description */}
        <div className="space-y-2">
          <h1 className="text-2xl font-semibold tracking-tight">
            {t('loadFailed')}
          </h1>
          <p className="text-sm text-muted-foreground">
            {tErrors('backToWorkspace')}
          </p>
        </div>

        {/* Action buttons */}
        <div className="flex flex-col justify-center gap-3 pt-2 sm:flex-row">
          <Button
            variant="outline"
            className="gap-2"
            onClick={() => {
              window.location.href = '/app'
            }}
          >
            <Home className="size-4" aria-hidden="true" />
            {tErrors('goHome')}
          </Button>
          <Button
            className="gap-2"
            onClick={() => window.location.reload()}
          >
            <RotateCw className="size-4" aria-hidden="true" />
            {t('retry')}
          </Button>
        </div>
      </div>
    </div>
  )
}
