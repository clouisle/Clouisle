import { expect, mock, test } from 'bun:test'
import type { ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'

mock.module('react-router-dom', () => ({
  Outlet: () => <main data-outlet="" />,
  ScrollRestoration: () => <div data-scroll-restoration="" />,
}))
mock.module('@/components/providers', () => ({
  Providers: ({ children }: { children: ReactNode }) => <section data-providers="">{children}</section>,
}))
mock.module('@/components/ui/sonner', () => ({
  Toaster: () => <div data-toaster="" />,
}))
mock.module('@/components/route-loading-fallback', () => ({
  RouteLoadingFallback: () => <div data-loading="" />,
}))

// Dynamic import: mock.module() registrations above must take effect first.
const { default: RootRoute } = await import('./root-route')

test('root route composes providers, scroll restoration, outlet and toaster', () => {
  const html = renderToStaticMarkup(<RootRoute />)

  expect(html).toContain('data-providers=""')
  expect(html).toContain('data-scroll-restoration=""')
  expect(html).toContain('data-outlet=""')
  expect(html).toContain('data-toaster=""')
  expect(html).toContain('id="portal"')
})
