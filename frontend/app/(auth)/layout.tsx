'use client'

import { AuthLayoutShell } from './_components/auth-layout-shell'
import { useSiteSettings } from '@/contexts/site-settings-context'
import { useTranslations } from '@/lib/i18n'
import type { AuthPageLayout } from '@/lib/api/site-settings'
import { Outlet } from 'react-router-dom'

function normalizeAuthPageLayout(value: string | undefined): AuthPageLayout {
  return value === 'split' ? 'split' : 'centered'
}

export default function AuthLayout({
  children,
}: {
  children?: React.ReactNode
}) {
  const t = useTranslations('auth')
  const { settings, loading } = useSiteSettings()

  // The server-rendered layout used to wait for public settings, so defer the
  // shell until the browser has them rather than flashing default branding.
  if (loading) return null

  return (
    <AuthLayoutShell
      layout={normalizeAuthPageLayout(settings.auth_page_layout)}
      previewImageAlt={t('previewImageAlt', { siteName: settings.site_name })}
      brandingSettings={{
        site_name: settings.site_name,
        site_description: settings.site_description,
        site_icon: settings.site_icon,
        theme_branding_display: settings.theme_branding_display,
      }}
      legalSettings={{
        icp_record_number: settings.icp_record_number,
        icp_record_url: settings.icp_record_url,
        terms_enabled: settings.terms_enabled,
        terms_url: settings.terms_url,
        terms_text: settings.terms_text,
        privacy_enabled: settings.privacy_enabled,
        privacy_url: settings.privacy_url,
        privacy_text: settings.privacy_text,
      }}
    >
      {children ?? <Outlet />}
    </AuthLayoutShell>
  )
}
