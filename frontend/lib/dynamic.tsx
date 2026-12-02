'use client'

import * as React from 'react'

type LoadedComponent<P> =
  | React.ComponentType<P>
  | { default: React.ComponentType<P> }

export interface DynamicOptions {
  ssr?: boolean
  loading?: () => React.ReactNode
}

/**
 * Next.js dynamic-import replacement. Code splitting still happens through the
 * loader; there is no server-rendering distinction in a static SPA.
 */
export default function dynamic<P extends Record<string, unknown>>(
  loader: () => Promise<LoadedComponent<P>>,
  options?: DynamicOptions,
) {
  const LazyComponent = React.lazy(async () => {
    const loaded = await loader()
    return typeof loaded === 'function' ? { default: loaded } : loaded
  })

  function DynamicComponent(props: P) {
    const fallback = options?.loading ? options.loading() : null
    return (
      <React.Suspense fallback={fallback}>
        <LazyComponent {...props} />
      </React.Suspense>
    )
  }

  return DynamicComponent
}
