import { GlobalRegistrator } from '@happy-dom/global-registrator'
import { afterAll, afterEach, beforeAll, describe, expect, test } from 'bun:test'
import { BlockNoteEditor } from '@blocknote/core'

import { colslandApi, type ProjectAsset } from '@/lib/api'
import { documentSchema } from './document-schema'
import { setMediaContext } from './media'
import { insertMediaRowFromFiles } from './media-row-upload'

const originalUpload = colslandApi.uploadAsset

beforeAll(() => {
  if (!GlobalRegistrator.isRegistered) {
    GlobalRegistrator.register({ url: 'http://localhost' })
  }
})
afterAll(async () => {
  if (GlobalRegistrator.isRegistered) await GlobalRegistrator.unregister()
})
afterEach(() => {
  colslandApi.uploadAsset = originalUpload
  setMediaContext(null)
})

function file(name: string, type: string): File {
  return new File(['x'], name, { type })
}

function mockUpload(assets: ProjectAsset[]) {
  let index = 0
  colslandApi.uploadAsset = (async () => {
    const asset = assets[Math.min(index, assets.length - 1)]
    index += 1
    return asset
  }) as typeof colslandApi.uploadAsset
}

function asset(id: string, name: string, type: string): ProjectAsset {
  return {
    id: `link-${id}`,
    asset_id: id,
    url: `/api/v1/upload/files/projects/2026/11/${name}`,
    original_name: name,
    content_type: type,
    size: 1,
    created_at: new Date().toISOString(),
  } as ProjectAsset
}

describe('media row uploads', () => {
  test('multiple files become one row with all items', async () => {
    setMediaContext({ projectId: 'project-1', canEdit: true })
    mockUpload([
      asset('asset-1', 'a.png', 'image/png'),
      asset('asset-2', 'b.pdf', 'application/pdf'),
    ])
    const editor = BlockNoteEditor.create({ schema: documentSchema })
    const target = editor.document[0]

    await insertMediaRowFromFiles(editor, [file('a.png', 'image/png'), file('b.pdf', 'application/pdf')], target)

    const rows = editor.document.filter(block => block.type === 'mediaRow')
    expect(rows).toHaveLength(1)
    const items = JSON.parse((rows[0].props as { items: string }).items)
    expect(items).toHaveLength(2)
    expect(items[0].assetId).toBe('asset-1')
    expect(items[1].assetId).toBe('asset-2')
    expect(items[1].kind).toBe('file')
  })

  test('a single file dropped onto an existing row is appended', async () => {
    setMediaContext({ projectId: 'project-1', canEdit: true })
    mockUpload([asset('asset-3', 'c.png', 'image/png')])
    const editor = BlockNoteEditor.create({ schema: documentSchema })
    editor.insertBlocks(
      [
        {
          type: 'mediaRow',
          props: {
            items: JSON.stringify([
              {
                url: '/api/v1/upload/files/projects/2026/11/a.png',
                name: 'a.png',
                assetId: 'asset-1',
                mime: 'image/png',
                kind: 'image',
              },
            ]),
          },
        },
      ] as never,
      editor.document[0],
      'after',
    )
    const row = editor.document.find(block => block.type === 'mediaRow')
    expect(row).toBeTruthy()

    await insertMediaRowFromFiles(editor, [file('c.png', 'image/png')], row as never)

    const rows = editor.document.filter(block => block.type === 'mediaRow')
    expect(rows).toHaveLength(1)
    const items = JSON.parse((rows[0].props as { items: string }).items)
    expect(items).toHaveLength(2)
  })
})
