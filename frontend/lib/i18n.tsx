'use client'

import * as React from 'react'
import { IntlProvider, type AbstractIntlMessages } from 'use-intl'
import { defaultLocale, type Locale } from '@/i18n/config'
import { loadMessages } from '@/i18n/messages'

// The standalone use-intl runtime is the same core next-intl shipped, so ICU
// messages, rich text, raw values, `has`, missing-key fallbacks and the
// generated message types keep their existing behavior.
export { createTranslator, useLocale, useTranslations } from 'use-intl'

const defaultMessages = loadMessages(defaultLocale) as AbstractIntlMessages

export function NextIntlClientProvider({
  children,
  locale = defaultLocale,
  messages = defaultMessages,
  timeZone = 'UTC',
  now,
  formats,
}: {
  children: React.ReactNode
  locale?: Locale
  messages?: AbstractIntlMessages
  timeZone?: string
  now?: Date
  formats?: Record<string, unknown>
}) {
  return (
    <IntlProvider
      locale={locale}
      messages={messages}
      timeZone={timeZone}
      now={now}
      formats={formats as never}
    >
      {children}
    </IntlProvider>
  )
}
