'use client'

import { colslandApi } from '@/lib/api'
import { API_BASE_URL } from '@/lib/constants'
import { api } from '@/lib/api/client'

const MEDIA_PATH_PREFIX = '/api/v1/upload/files/'
const SIGNED_URL_REFRESH_MARGIN_MS = 60_000
const MAX_BLOB_ENTRIES = 32
const EMPTY_PIXEL =
  'data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw=='

export { EMPTY_PIXEL }

interface MediaContext {
  projectId: string
  canEdit: boolean
}

let mediaContext: MediaContext | null = null

export function setMediaContext(context: MediaContext | null): void {
  mediaContext = context
}

export function getMediaContext(): MediaContext | null {
  return mediaContext
}

/** Protected project media must be same-origin under the upload API. */
export function isAllowedMediaUrl(url: string): boolean {
  if (!url) return false
  try {
    const parsed = new URL(url, window.location.origin)
    return (
      parsed.origin === window.location.origin &&
      parsed.pathname.startsWith(MEDIA_PATH_PREFIX)
    )
  } catch {
    return false
  }
}

export const MEDIA_BLOCK_TYPES = new Set(['image', 'audio', 'video', 'file'])

export function collectExternalMediaUrls(
  content?: Record<string, unknown>[],
): string[] {
  const found = new Set<string>()
  const walk = (blocks?: Record<string, unknown>[]) => {
    for (const block of blocks ?? []) {
      if (
        block &&
        typeof block.type === 'string' &&
        MEDIA_BLOCK_TYPES.has(block.type)
      ) {
        const props = block.props
        const url =
          props && typeof props === 'object'
            ? (props as { url?: unknown }).url
            : undefined
        if (
          typeof url === 'string' &&
          /^https?:\/\//i.test(url) &&
          !isAllowedMediaUrl(url)
        ) {
          found.add(url)
        }
      }
      const children = block.children
      if (Array.isArray(children)) {
        walk(children as Record<string, unknown>[])
      }
    }
  }
  walk(content)
  return [...found]
}

interface SignedEntry {
  url: string
  expiresAt: number
}

const signedCache = new Map<string, SignedEntry>()

/**
 * Resolve a relative media URL against the configured API origin.
 *
 * In development the API may live on a different origin than the app; the
 * signed video URL must hit the backend directly so Range requests work
 * instead of being buffered by the Next.js rewrite proxy.
 */
export function absoluteMediaUrl(url: string, base = API_BASE_URL): string {
  if (!url || /^https?:\/\//i.test(url)) return url
  if (typeof window === 'undefined') return url
  try {
    const apiBase = new URL(base, window.location.origin)
    if (apiBase.origin === window.location.origin) return url
    return new URL(url, apiBase.origin).toString()
  } catch {
    return url
  }
}

export async function getSignedMediaUrl(
  assetId: string,
  { force = false }: { force?: boolean } = {},
): Promise<SignedEntry> {
  const context = mediaContext
  if (!context) throw new Error('Media context is not available')
  const cached = signedCache.get(assetId)
  if (
    !force &&
    cached &&
    cached.expiresAt * 1000 > Date.now() + SIGNED_URL_REFRESH_MARGIN_MS
  ) {
    return cached
  }
  const result = await colslandApi.getAssetMediaUrl(context.projectId, assetId)
  const entry = {
    url: absoluteMediaUrl(result.url),
    expiresAt: result.expires_at,
  }
  signedCache.set(assetId, entry)
  return entry
}

interface BlobEntry {
  url: string
  refs: number
}

const blobs = new Map<string, BlobEntry>()
const inFlight = new Map<string, Promise<string>>()

async function fetchBlob(url: string): Promise<string> {
  const response = await fetch(url, { headers: api.getAuthHeaders() })
  if (!response.ok) {
    throw new Error(`Media request failed: ${response.status}`)
  }
  return URL.createObjectURL(await response.blob())
}

/** Resolve a protected media URL into a blob URL backed by an auth header. */
export async function acquireMediaUrl(url: string): Promise<string> {
  const existing = blobs.get(url)
  if (existing) {
    existing.refs += 1
    return existing.url
  }
  let pending = inFlight.get(url)
  if (!pending) {
    pending = fetchBlob(url).finally(() => inFlight.delete(url))
    inFlight.set(url, pending)
  }
  const blobUrl = await pending
  const entry = blobs.get(url)
  if (entry) {
    entry.refs += 1
  } else {
    evictBlobs()
    blobs.set(url, { url: blobUrl, refs: 1 })
  }
  return blobUrl
}

export function releaseMediaUrl(url: string): void {
  const entry = blobs.get(url)
  if (!entry) return
  entry.refs = Math.max(0, entry.refs - 1)
}

function evictBlobs(): void {
  if (blobs.size < MAX_BLOB_ENTRIES) return
  for (const [key, entry] of blobs) {
    if (entry.refs <= 0) {
      URL.revokeObjectURL(entry.url)
      blobs.delete(key)
      return
    }
  }
}

export function revokeAllMediaUrls(): void {
  for (const entry of blobs.values()) URL.revokeObjectURL(entry.url)
  blobs.clear()
  inFlight.clear()
  signedCache.clear()
}

export function mediaUnavailableLabel(): string {
  const language =
    typeof document !== 'undefined' ? document.documentElement.lang : ''
  return language.startsWith('zh') ? '媒体不可用' : 'Media unavailable'
}

export function externalMediaBlockedLabel(): string {
  const language =
    typeof document !== 'undefined' ? document.documentElement.lang : ''
  return language.startsWith('zh')
    ? '外部媒体已禁用，可将其导入项目'
    : 'External media is disabled — import it into the project'
}
