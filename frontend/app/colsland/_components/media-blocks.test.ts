import { afterAll, afterEach, beforeAll, describe, expect, test } from 'bun:test'
import { GlobalRegistrator } from '@happy-dom/global-registrator'
import { BlockNoteEditor } from '@blocknote/core'

import { colslandApi } from '@/lib/api'
import { documentSchema } from '@/lib/collab/document-schema'
import {
  revokeAllMediaUrls,
  setMediaContext,
} from '@/lib/collab/media'
import {
  setMediaOpenListener,
  type MediaOpenRequest,
} from '@/lib/collab/media-preview'

beforeAll(() => {
  if (!GlobalRegistrator.isRegistered) {
    GlobalRegistrator.register({ url: 'http://localhost' })
  }
})
afterAll(async () => {
  if (GlobalRegistrator.isRegistered) await GlobalRegistrator.unregister()
})
afterEach(() => {
  setMediaContext(null)
  setMediaOpenListener(null)
  revokeAllMediaUrls()
})

function waitFor(predicate: () => boolean, attempts = 50): Promise<void> {
  return new Promise((resolve, reject) => {
    let remaining = attempts
    const tick = () => {
      if (predicate()) return resolve()
      if (remaining-- <= 0) return reject(new Error('condition not met'))
      setTimeout(tick, 5)
    }
    tick()
  })
}

describe('authenticated media blocks', () => {
  test('renders multiple files left-to-right in one block', async () => {
    setMediaContext({ projectId: 'project-1', canEdit: true })
    const expiresAt = Math.floor(Date.now() / 1000) + 3600
    const original = colslandApi.getAssetMediaUrl
    colslandApi.getAssetMediaUrl = async (_projectId, assetId) => ({
      url: `/signed/${assetId}?sig=x`,
      expires_at: expiresAt,
    })
    try {
      const editor = BlockNoteEditor.create({ schema: documentSchema })
      const element = document.createElement('div')
      document.body.appendChild(element)
      editor.mount(element)
      try {
        const items = [
          {
            url: '/api/v1/upload/files/projects/2026/11/a.png',
            name: 'a.png',
            assetId: 'asset-1',
            mime: 'image/png',
            kind: 'image',
          },
          {
            url: '/api/v1/upload/files/projects/2026/11/b.pdf',
            name: 'b.pdf',
            assetId: 'asset-2',
            mime: 'application/pdf',
            kind: 'file',
            size: 8704,
          },
        ]
        editor.insertBlocks(
          [{ type: 'mediaRow', props: { items: JSON.stringify(items) } }],
          editor.document[0],
          'after',
        )

        await waitFor(() => {
          const img = element.querySelector(
            '.colsland-media-row-item img',
          ) as HTMLImageElement | null
          return Boolean(img?.getAttribute('src')?.includes('/signed/asset-1'))
        })
        const row = element.querySelector('.colsland-media-row')
        expect(row?.querySelectorAll('.colsland-media-row-item')).toHaveLength(2)
        const icon = row?.querySelector(
          '.colsland-media-row-file-card svg',
        )
        expect(icon?.classList.contains('lucide-file-type')).toBe(true)
        expect(
          row?.querySelector('.colsland-media-row-file-size')?.textContent,
        ).toBe('8.5 KB')
      } finally {
        editor.unmount()
        element.remove()
      }
    } finally {
      colslandApi.getAssetMediaUrl = original
    }
  })

  test('uses the knowledge-base icon inside file blocks', async () => {
    setMediaContext({ projectId: 'project-1', canEdit: true })
    const original = colslandApi.getAssetMediaUrl
    colslandApi.getAssetMediaUrl = async () => ({
      url: '/signed/file?sig=x',
      expires_at: Math.floor(Date.now() / 1000) + 3600,
    })
    try {
      const editor = BlockNoteEditor.create({ schema: documentSchema })
      const element = document.createElement('div')
      document.body.appendChild(element)
      editor.mount(element)
      try {
        editor.insertBlocks(
          [
            {
              type: 'file',
              props: {
                url: '/api/v1/upload/files/projects/2026/11/a.pdf',
                name: 'a.pdf',
                assetId: 'asset-file',
              },
            },
          ],
          editor.document[0],
          'after',
        )
        await waitFor(() => {
          const icon = element.querySelector('.bn-file-icon svg')
          return Boolean(icon?.getAttribute('class')?.includes('lucide-file-type'))
        })
      } finally {
        editor.unmount()
        element.remove()
      }
    } finally {
      colslandApi.getAssetMediaUrl = original
    }
  })

  test('clicking a file block opens the preview request', async () => {
    setMediaContext({ projectId: 'project-1', canEdit: true })
    const requests: MediaOpenRequest[] = []
    setMediaOpenListener(request => requests.push(request))
    const original = colslandApi.getAssetMediaUrl
    colslandApi.getAssetMediaUrl = async () => ({
      url: '/signed/file?sig=x',
      expires_at: Math.floor(Date.now() / 1000) + 3600,
    })
    try {
      const editor = BlockNoteEditor.create({ schema: documentSchema })
      const element = document.createElement('div')
      document.body.appendChild(element)
      editor.mount(element)
      try {
        editor.insertBlocks(
          [
            {
              type: 'file',
              props: {
                url: '/api/v1/upload/files/projects/2026/11/a.pdf',
                name: 'a.pdf',
                assetId: 'asset-file',
              },
            },
          ],
          editor.document[0],
          'after',
        )
        await waitFor(() => Boolean(element.querySelector('.bn-file-icon svg')))
        const target = element.querySelector(
          '[data-content-type="file"] .bn-file-name-with-icon',
        ) as HTMLElement | null
        target?.click()
        expect(requests).toHaveLength(1)
        expect(requests[0].name).toBe('a.pdf')
        expect(requests[0].url).toContain('/upload/files/projects/2026/11/a.pdf')
      } finally {
        editor.unmount()
        element.remove()
      }
    } finally {
      colslandApi.getAssetMediaUrl = original
    }
  })

  test('clicking a row item opens the preview request', async () => {
    setMediaContext({ projectId: 'project-1', canEdit: true })
    const requests: MediaOpenRequest[] = []
    setMediaOpenListener(request => requests.push(request))
    const editor = BlockNoteEditor.create({ schema: documentSchema })
    const element = document.createElement('div')
    document.body.appendChild(element)
    editor.mount(element)
    try {
      const items = [
        {
          url: '/api/v1/upload/files/projects/2026/11/b.pdf',
          name: 'b.pdf',
          assetId: 'asset-2',
          mime: 'application/pdf',
          kind: 'file',
        },
      ]
      editor.insertBlocks(
        [{ type: 'mediaRow', props: { items: JSON.stringify(items) } } as never],
        editor.document[0],
        'after',
      )
      const card = element.querySelector(
        '.colsland-media-row-file-card',
      ) as HTMLButtonElement | null
      card?.click()
      expect(requests).toHaveLength(1)
      expect(requests[0].name).toBe('b.pdf')
    } finally {
      editor.unmount()
      element.remove()
    }
  })

  test('resolves a signed URL into the rendered image', async () => {
    setMediaContext({ projectId: 'project-1', canEdit: true })
    const signed = {
      url: '/api/v1/upload/files/projects/2026/11/a.png?exp=1&sig=x',
      expires_at: Math.floor(Date.now() / 1000) + 3600,
    }
    const original = colslandApi.getAssetMediaUrl
    colslandApi.getAssetMediaUrl = async () => signed
    try {
      const editor = BlockNoteEditor.create({ schema: documentSchema })
      const element = document.createElement('div')
      document.body.appendChild(element)
      editor.mount(element)
      try {
        editor.insertBlocks(
          [
            {
              type: 'image',
              props: {
                url: '/api/v1/upload/files/projects/2026/11/a.png',
                assetId: 'asset-1',
                caption: 'diagram',
              },
            },
          ],
          editor.document[0],
          'after',
        )
        await waitFor(() => {
          const img = element.querySelector('img')
          return Boolean(img?.getAttribute('src')?.includes('sig=x'))
        })
        expect(element.textContent).toContain('diagram')
      } finally {
        editor.unmount()
        element.remove()
      }
    } finally {
      colslandApi.getAssetMediaUrl = original
    }
  })
})
