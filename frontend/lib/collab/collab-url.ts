import { API_BASE_URL } from '@/lib/constants'

/**
 * Collaboration WebSocket endpoint.
 *
 * It lives under the normal API prefix, so the existing `/api` proxy (Next
 * rewrites in development, the ingress in production) also forwards the
 * WebSocket upgrade. No separate service or port is involved.
 */
export function resolveCollabUrl(): string {
  const configured = process.env.NEXT_PUBLIC_COLLAB_URL?.trim()
  if (configured) {
    return configured.replace(/\/+$/, '')
  }

  const base = `${API_BASE_URL.replace(/\/+$/, '')}/colsland/collab`
  if (/^https?:\/\//.test(base)) {
    return base.replace(/^http/, 'ws')
  }
  if (typeof window === 'undefined') {
    return ''
  }
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  return `${protocol}//${window.location.host}${base}`
}
