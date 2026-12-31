'use client'

import { useEffect } from 'react'
import { useRouter, useSearchParams } from '@/lib/navigation'
import { authApi } from '@/lib/api'
import { ApiError } from '@/lib/api/client'

export function LoginRedirect() {
  const router = useRouter()
  const searchParams = useSearchParams()

  useEffect(() => {
    let cancelled = false

    async function redirectIfAuthenticated() {
      const token = typeof window !== 'undefined' ? localStorage.getItem('access_token') : null
      if (!token) return

      try {
        await authApi.getCurrentUser({ skipAuthRedirect: true, silent: true })
        if (cancelled) return

        const redirect = searchParams?.get('redirect')
        router.replace(redirect || '/app')
      } catch (error) {
        if (
          typeof window !== 'undefined' &&
          error instanceof ApiError &&
          (error.code === 401 || error.code === 403)
        ) {
          localStorage.removeItem('access_token')
        }
      }
    }

    void redirectIfAuthenticated()

    return () => {
      cancelled = true
    }
  }, [router, searchParams])

  return null
}
