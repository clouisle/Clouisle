'use client'

import * as React from 'react'
import {
  useLocation,
  useNavigate,
  useParams as useRouteParams,
  useSearchParams as useRouteSearchParams,
} from 'react-router-dom'

export interface NavigateOptions {
  scroll?: boolean
}

export interface AppRouter {
  push: (href: string, options?: NavigateOptions) => void
  replace: (href: string, options?: NavigateOptions) => void
  back: () => void
  forward: () => void
  refresh: () => void
}

/**
 * Browser-navigation facade that mirrors the subset of the Next.js router the
 * application already uses. Kept as a module of function exports so tests can
 * spy on or mock it exactly like the previous `next/navigation` module.
 */
export function useRouter(): AppRouter {
  const navigate = useNavigate()

  return React.useMemo<AppRouter>(() => ({
    push: (href, options) => {
      void navigate(href, { preventScrollReset: options?.scroll === false })
    },
    replace: (href, options) => {
      void navigate(href, { replace: true, preventScrollReset: options?.scroll === false })
    },
    back: () => navigate(-1),
    forward: () => navigate(1),
    refresh: () => {
      if (typeof window !== 'undefined') window.location.reload()
    },
  }), [navigate])
}

export function usePathname(): string {
  return useLocation().pathname
}

export function useSearchParams(): URLSearchParams {
  const [searchParams] = useRouteSearchParams()
  return searchParams
}

export function useParams<T extends Record<string, string | undefined> = Record<string, string | undefined>>(): T {
  return useRouteParams() as T
}
