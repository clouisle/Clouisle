import * as React from 'react'
import { Outlet, ScrollRestoration } from 'react-router-dom'

import { Providers } from '@/components/providers'
import { Toaster } from '@/components/ui/sonner'
import { RouteLoadingFallback } from '@/components/route-loading-fallback'

/**
 * Single application root rendered inside the router: providers, scroll
 * restoration and the lazy-page suspense boundary. Providers live here so
 * anything they render can use router hooks.
 */
export default function RootRoute() {
  return (
    <Providers>
      <ScrollRestoration />
      <React.Suspense fallback={<RouteLoadingFallback />}>
        <Outlet />
      </React.Suspense>
      <div id="portal" className="fixed top-0 left-0 z-40" />
      <Toaster richColors position="top-center" offset={{ top: 72 }} mobileOffset={{ top: 72 }} />
    </Providers>
  )
}
