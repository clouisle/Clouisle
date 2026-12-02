import * as React from 'react'
import { createRoot } from 'react-dom/client'
import { RouterProvider } from 'react-router-dom'
import type { AbstractIntlMessages } from 'use-intl'

import { NextIntlClientProvider } from '@/lib/i18n'
import { loadMessages, resolveInitialLocale } from '@/i18n/messages'
import { router } from '@/app/router'
import '@/app/globals.css'

const locale = resolveInitialLocale()
if (typeof document !== 'undefined') document.documentElement.lang = locale

const container = document.getElementById('root')

if (!container) {
  throw new Error('Root element not found')
}

const app = (
  <NextIntlClientProvider locale={locale} messages={loadMessages(locale) as AbstractIntlMessages}>
    <RouterProvider router={router} />
  </NextIntlClientProvider>
)

// StrictMode's double-invoked effects can replay one-time SSO callbacks in
// development, so it stays out of production builds.
createRoot(container).render(
  import.meta.env.DEV ? <React.StrictMode>{app}</React.StrictMode> : app,
)
