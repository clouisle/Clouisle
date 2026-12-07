'use client'

import { ThemeProvider as AppThemeProvider, type ThemeProviderProps } from '@/lib/theme'

export function ThemeProvider(props: ThemeProviderProps) {
  return <AppThemeProvider {...props} />
}
