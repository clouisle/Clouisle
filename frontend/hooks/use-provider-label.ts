'use client'

import { useTranslations } from '@/lib/i18n'

import { resolveProviderLabel } from '@/lib/model-provider'

export function useProviderLabel() {
  const t = useTranslations('models')
  return (provider: string, displayName?: string | null) => resolveProviderLabel(t, provider, displayName)
}
