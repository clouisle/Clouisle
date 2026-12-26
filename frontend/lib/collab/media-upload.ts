import { colslandApi, type ProjectAsset } from '@/lib/api'
import { ApiError } from '@/lib/api/client'

export interface MediaBlockUpdate {
  props: {
    url: string
    name: string
    assetId: string
  }
}

let uploadListener: (() => void) | null = null

export function setMediaUploadListener(listener: (() => void) | null): void {
  uploadListener = listener
}

export function notifyMediaUploaded(): void {
  uploadListener?.()
}

export async function uploadProjectAsset(
  projectId: string,
  file: File,
  documentId?: string | null,
): Promise<ProjectAsset> {
  return colslandApi.uploadAsset(projectId, file, undefined, {
    silent: true,
    documentId,
  })
}

/**
 * Upload a file through the project asset API and return a BlockNote update.
 *
 * BlockNote treats a non-string `uploadFile` result as the complete
 * `updateBlock` payload, so it must be shaped as `{ props: ... }`.
 */
export async function uploadProjectMedia(
  projectId: string,
  file: File,
  documentId?: string | null,
): Promise<MediaBlockUpdate> {
  const asset = await uploadProjectAsset(projectId, file, documentId)
  return {
    props: {
      url: asset.url,
      name: asset.original_name,
      assetId: asset.asset_id,
    },
  }
}

export function uploadErrorMessage(error: unknown, fallback: string): string {
  if (!(error instanceof ApiError)) return fallback
  const data = error.data as
    | { allowed?: string[]; max_size?: number }
    | undefined
  if (typeof data?.max_size === 'number') {
    return `${error.message} (≤ ${Math.round(data.max_size / 1024 / 1024)} MB)`
  }
  if (data?.allowed?.length) {
    return `${error.message}: ${data.allowed.join(', ')}`
  }
  return error.message || fallback
}

export function uploadFallbackLabel(): string {
  const language =
    typeof document !== 'undefined' ? document.documentElement.lang : ''
  return language.startsWith('zh') ? '上传失败' : 'Upload failed'
}
