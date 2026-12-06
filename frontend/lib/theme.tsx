'use client'

import * as React from 'react'

export type Theme = 'light' | 'dark' | 'system'
export type ResolvedTheme = 'light' | 'dark'

const STORAGE_KEY = 'theme'
const DARK_QUERY = '(prefers-color-scheme: dark)'
const ALL_THEMES: Theme[] = ['light', 'dark', 'system']

export interface ThemeProviderProps {
  children: React.ReactNode
  /** Stored preference when the user has not chosen yet. */
  defaultTheme?: Theme
  /** Pin the page to one theme (embed surfaces). Disables persistence. */
  forcedTheme?: ResolvedTheme
  /** Offer and honour the `system` preference. */
  enableSystem?: boolean
  storageKey?: string
  /** Accepted for compatibility with the previous provider; class is always used. */
  attribute?: string
  /** Accepted for compatibility with the previous provider. */
  disableTransitionOnChange?: boolean
}

interface ThemeContextValue {
  theme: Theme
  resolvedTheme: ResolvedTheme
  systemTheme: ResolvedTheme
  themes: Theme[]
  setTheme: (theme: Theme) => void
}

const ThemeContext = React.createContext<ThemeContextValue | undefined>(undefined)

function systemTheme(): ResolvedTheme {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    return 'light'
  }
  return window.matchMedia(DARK_QUERY).matches ? 'dark' : 'light'
}

function readStoredTheme(storageKey: string, fallback: Theme): Theme {
  if (typeof window === 'undefined') return fallback
  try {
    const stored = window.localStorage.getItem(storageKey)
    if (stored === 'light' || stored === 'dark' || stored === 'system') return stored
  } catch {
    // Private mode / blocked storage: fall back to the default.
  }
  return fallback
}

function applyTheme(resolved: ResolvedTheme) {
  if (typeof document === 'undefined') return
  const root = document.documentElement
  root.classList.remove('light', 'dark')
  root.classList.add(resolved)
  root.style.colorScheme = resolved
}

/**
 * Theme runtime for the static SPA.
 *
 * `next-themes` renders an inline `<script>` to avoid a flash before hydration,
 * which a client-only React root cannot execute (React warns and drops it).
 * The first paint is handled by the inline script in `index.html`; this provider
 * owns the reactive state and the `useTheme()` contract used across the app.
 */
export function ThemeProvider({
  children,
  defaultTheme = 'system',
  forcedTheme,
  enableSystem = true,
  storageKey = STORAGE_KEY,
}: ThemeProviderProps) {
  const fallbackTheme = enableSystem ? defaultTheme : defaultTheme === 'system' ? 'light' : defaultTheme
  const [theme, setThemeState] = React.useState<Theme>(() =>
    forcedTheme ?? readStoredTheme(storageKey, fallbackTheme),
  )
  const [system, setSystem] = React.useState<ResolvedTheme>(() => systemTheme())

  React.useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
      return
    }
    const media = window.matchMedia(DARK_QUERY)
    const onChange = () => setSystem(media.matches ? 'dark' : 'light')
    media.addEventListener?.('change', onChange)
    return () => media.removeEventListener?.('change', onChange)
  }, [])

  React.useEffect(() => {
    if (!forcedTheme) {
      setThemeState(readStoredTheme(storageKey, fallbackTheme))
    }
  }, [forcedTheme, storageKey, fallbackTheme])

  const activeTheme: Theme = forcedTheme ?? theme
  const resolvedTheme: ResolvedTheme = activeTheme === 'system' ? system : activeTheme

  React.useEffect(() => {
    applyTheme(resolvedTheme)
  }, [resolvedTheme])

  const setTheme = React.useCallback(
    (next: Theme) => {
      if (forcedTheme) return
      try {
        window.localStorage.setItem(storageKey, next)
      } catch {
        // Storage may be unavailable; the in-memory preference still applies.
      }
      setThemeState(next)
    },
    [forcedTheme, storageKey],
  )

  const value = React.useMemo<ThemeContextValue>(
    () => ({
      theme: activeTheme,
      resolvedTheme,
      systemTheme: system,
      themes: enableSystem ? ALL_THEMES : ['light', 'dark'],
      setTheme,
    }),
    [activeTheme, resolvedTheme, system, enableSystem, setTheme],
  )

  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>
}

export function useTheme(): ThemeContextValue {
  return (
    React.useContext(ThemeContext) ?? {
      theme: 'system',
      resolvedTheme: 'light',
      systemTheme: 'light',
      themes: ALL_THEMES,
      setTheme: () => undefined,
    }
  )
}
