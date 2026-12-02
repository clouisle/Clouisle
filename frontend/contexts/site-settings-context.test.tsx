import { afterEach, describe, expect, mock, spyOn, test } from 'bun:test'
import React from 'react'
import { NextIntlClientProvider } from '@/lib/i18n'
import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'

import { siteSettingsApi, type PublicSiteSettings } from '@/lib/api'
import { SiteSettingsProvider, useSiteSettings } from './site-settings-context'
import ChatLayout from '@/app/(chat)/layout'
import { useDocumentMetadata } from '@/lib/document-title'

mock.module('@/components/watermark/global-watermark', () => ({ GlobalWatermark: () => null }))

globalThis.IS_REACT_ACT_ENVIRONMENT = true

const settings = (site_name: string, site_icon = '') => ({
  site_name,
  site_icon,
  theme_mode: 'system',
} as PublicSiteSettings)

const captured = { current: undefined as ReturnType<typeof useSiteSettings> | undefined }
function Consumer() {
  const value = useSiteSettings()
  React.useEffect(() => {
    captured.current = value
  }, [value])
  return null
}

const latest = () => captured.current!

function Harness({ children }: React.PropsWithChildren) {
  return (
    <NextIntlClientProvider locale="en" timeZone="UTC" messages={{ platform: { admin: 'Admin', home: { description: 'Home' } } }}>
      <SiteSettingsProvider>{children}</SiteSettingsProvider>
    </NextIntlClientProvider>
  )
}

const fakeDocument = () => {
  return {
    title: '',
    documentElement: { style: { setProperty() {}, removeProperty() {} } },
    querySelector: () => ({ setAttribute() {} }),
  }
}

const flush = async () => {
  await act(async () => {
    await Promise.resolve()
  })
}

afterEach(() => {
  mock.restore()
  delete (globalThis as { document?: Document }).document
})

describe('SiteSettingsProvider', () => {
  test('exposes loading, then applies successful settings and document metadata', async () => {
    const document = fakeDocument()
    globalThis.document = document as unknown as Document
    const request = Promise.withResolvers<PublicSiteSettings>()
    spyOn(siteSettingsApi, 'getPublic').mockReturnValue(request.promise)

    let renderer: ReactTestRenderer
    await act(() => {
      renderer = create(<Harness><Consumer /></Harness>)
    })
    expect(latest().loading).toBe(true)
    expect(latest().settings.site_name).toBe('Clouisle')

    request.resolve(settings('Acme', '/acme.svg'))
    await flush()
    expect(latest().loading).toBe(false)
    expect(latest().settings.site_name).toBe('Acme')
    expect(document.title).toBe('Acme - Admin')
    act(() => renderer!.unmount())
  })

  test('keeps defaults and finishes loading on error', async () => {
    globalThis.document = fakeDocument() as unknown as Document
    const error = new Error('offline')
    spyOn(siteSettingsApi, 'getPublic').mockRejectedValue(error)
    const consoleError = spyOn(console, 'error').mockImplementation(() => {})

    let renderer: ReactTestRenderer
    await act(async () => {
      renderer = create(<Harness><Consumer /></Harness>)
    })

    expect(latest().loading).toBe(false)
    expect(latest().settings.site_name).toBe('Clouisle')
    expect(consoleError).toHaveBeenCalledWith('Failed to load site settings:', error)
    act(() => renderer!.unmount())
  })

  test('loads settings once on a direct chat visit in StrictMode and allows an explicit refresh', async () => {
    const document = fakeDocument()
    globalThis.document = document as unknown as Document
    const getPublic = spyOn(siteSettingsApi, 'getPublic')
      .mockResolvedValueOnce(settings('First'))
      .mockResolvedValueOnce(settings('Second', '/second.svg'))

    function ChatContent() {
      useDocumentMetadata({ title: 'Agent chat' })
      return <Consumer />
    }

    let renderer: ReactTestRenderer
    await act(async () => {
      renderer = create(
        <React.StrictMode>
          <Harness><ChatLayout><ChatContent /></ChatLayout></Harness>
        </React.StrictMode>,
      )
    })
    expect(latest().settings.site_name).toBe('First')
    expect(getPublic).toHaveBeenCalledTimes(1)
    await act(() => latest().refresh())

    expect(latest().settings.site_name).toBe('Second')
    expect(latest().loading).toBe(false)
    expect(document.title).toBe('Agent chat')
    expect(getPublic).toHaveBeenCalledTimes(2)
    act(() => renderer!.unmount())
  })
})
