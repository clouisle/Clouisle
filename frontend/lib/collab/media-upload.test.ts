import { afterEach, describe, expect, test } from 'bun:test'

import { colslandApi, type ProjectAsset } from '@/lib/api'
import { uploadProjectMedia } from './media-upload'

const original = colslandApi.uploadAsset

afterEach(() => {
  colslandApi.uploadAsset = original
})

describe('project media upload', () => {
  test('returns a BlockNote update payload, not a bare props record', async () => {
    const calls: unknown[] = []
    colslandApi.uploadAsset = (async (
      projectId: string,
      file: File,
      folderId?: string | null,
      options?: { silent?: boolean },
    ) => {
      calls.push({ projectId, name: file.name, folderId, options })
      return {
        id: 'link-1',
        asset_id: 'asset-1',
        url: '/api/v1/upload/files/projects/2026/11/a.png',
        original_name: 'a.png',
      } as ProjectAsset
    }) as typeof colslandApi.uploadAsset

    const update = await uploadProjectMedia(
      'project-1',
      new File(['x'], 'a.png', { type: 'image/png' }),
    )

    expect(update).toEqual({
      props: {
        url: '/api/v1/upload/files/projects/2026/11/a.png',
        name: 'a.png',
        assetId: 'asset-1',
      },
    })
    expect(calls).toEqual([
      {
        projectId: 'project-1',
        name: 'a.png',
        folderId: undefined,
        options: { silent: true },
      },
    ])
  })
})
