import { afterAll, beforeAll, describe, expect, test } from 'bun:test'
import { GlobalRegistrator } from '@happy-dom/global-registrator'
import { BlockNoteEditor } from '@blocknote/core'
import { blocksToYDoc, yDocToBlocks } from '@blocknote/core/yjs'
import * as Y from 'yjs'

import {
  blocksFromDocument,
  DOCUMENT_FRAGMENT,
  documentSchema,
  unsupportedBlockTypes,
} from './document-schema'
import { mentionInlineSpec } from './mention'

beforeAll(() => {
  if (!GlobalRegistrator.isRegistered) {
    GlobalRegistrator.register({ url: 'http://localhost' })
  }
})
afterAll(async () => {
  if (GlobalRegistrator.isRegistered) await GlobalRegistrator.unregister()
})

describe('collaborative document seeding', () => {
  test('legacy blocks must be written into the collaboration fragment', () => {
    const editor = BlockNoteEditor.create({ schema: documentSchema })
    const seed = blocksToYDoc(
      editor,
      [{ type: 'paragraph', content: 'seed text' }],
      DOCUMENT_FRAGMENT,
    )
    const ydoc = new Y.Doc()
    Y.applyUpdate(ydoc, Y.encodeStateAsUpdate(seed))

    expect(ydoc.getXmlFragment(DOCUMENT_FRAGMENT).length).toBe(1)
    const blocks = yDocToBlocks(editor, ydoc, DOCUMENT_FRAGMENT)
    expect(JSON.stringify(blocks)).toContain('seed text')
  })

  test('seeds media blocks with their asset reference', () => {
    const editor = BlockNoteEditor.create({ schema: documentSchema })
    const assetId = '8f3a2f7e-4c2b-4f1e-9b7a-1d2c3b4a5e6f'
    const seed = blocksToYDoc(
      editor,
      [
        {
          type: 'image',
          props: {
            url: '/api/v1/upload/files/projects/2026/11/a.png',
            assetId,
            caption: 'diagram',
          },
        },
      ],
      DOCUMENT_FRAGMENT,
    )
    const ydoc = new Y.Doc()
    Y.applyUpdate(ydoc, Y.encodeStateAsUpdate(seed))

    expect(ydoc.getXmlFragment(DOCUMENT_FRAGMENT).length).toBe(1)
    const blocks = yDocToBlocks(editor, ydoc, DOCUMENT_FRAGMENT)
    const serialized = JSON.stringify(blocks)
    expect(serialized).toContain(assetId)
    expect(serialized).toContain('diagram')
  })

  test('seeds a media row block with its items', () => {
    const editor = BlockNoteEditor.create({ schema: documentSchema })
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
      },
    ]
    const seed = blocksToYDoc(
      editor,
      [{ type: 'mediaRow', props: { items: JSON.stringify(items) } }],
      DOCUMENT_FRAGMENT,
    )
    const ydoc = new Y.Doc()
    Y.applyUpdate(ydoc, Y.encodeStateAsUpdate(seed))

    const blocks = yDocToBlocks(editor, ydoc, DOCUMENT_FRAGMENT)
    expect(JSON.stringify(blocks)).toContain('mediaRow')
    expect(JSON.stringify(blocks)).toContain('asset-2')
  })

  test('blocksToYDoc defaults to a different fragment', () => {
    const editor = BlockNoteEditor.create({ schema: documentSchema })
    const seed = blocksToYDoc(editor, [{ type: 'paragraph', content: 'x' }])
    const ydoc = new Y.Doc()
    Y.applyUpdate(ydoc, Y.encodeStateAsUpdate(seed))

    expect(ydoc.getXmlFragment(DOCUMENT_FRAGMENT).length).toBe(0)
  })
})

describe('unsupported block detection', () => {
  test('accepts media blocks now that they are registered', () => {
    expect(
      unsupportedBlockTypes([
        { type: 'paragraph' },
        { type: 'image', props: { url: '/api/v1/upload/files/projects/2026/11/a.png' } },
        { type: 'toggleListItem', children: [{ type: 'video' }] },
        { type: 'mediaRow', props: { items: '[]' } },
      ]),
    ).toEqual([])
  })

  test('reports block types missing from the schema', () => {
    expect(
      unsupportedBlockTypes([
        { type: 'paragraph' },
        { type: 'customWidget' },
      ]),
    ).toEqual(['customWidget'])
  })

  test('accepts text-only documents', () => {
    expect(
      unsupportedBlockTypes([
        { type: 'heading', content: 'Title' },
        { type: 'paragraph', content: 'Body' },
      ]),
    ).toEqual([])
  })
})

describe('legacy block conversion', () => {
  test('passes stored blocks through and treats missing content as empty', () => {
    const blocks = [{ id: 'b1', type: 'paragraph', content: 'hello' }]
    expect(blocksFromDocument(blocks)).toBe(blocks)
    expect(blocksFromDocument(undefined)).toEqual([])
  })
})

describe('mention inline content', () => {
  const mention = {
    mentionId: '33333333-3333-4333-8333-333333333333',
    userId: '44444444-4444-4444-8444-444444444444',
    label: 'Ada',
  }

  test('round-trips mention identity and label through Yjs', () => {
    const editor = BlockNoteEditor.create({ schema: documentSchema })
    const seed = blocksToYDoc(
      editor,
      [
        {
          type: 'paragraph',
          content: [{ type: 'mention', props: mention }],
        },
      ] as never,
      DOCUMENT_FRAGMENT,
    )
    const ydoc = new Y.Doc()
    Y.applyUpdate(ydoc, Y.encodeStateAsUpdate(seed))

    const blocks = yDocToBlocks(editor, ydoc, DOCUMENT_FRAGMENT)
    const serialized = JSON.stringify(blocks)
    expect(serialized).toContain('"type":"mention"')
    expect(serialized).toContain(mention.mentionId)
    expect(serialized).toContain(mention.userId)
    expect(serialized).toContain(mention.label)
  })

  test('exports mentions as plain @name text', () => {
    const implementation = mentionInlineSpec.implementation
    const toExternalHTML = implementation.toExternalHTML as unknown as (
      inlineContent: { type: string; props: Record<string, string> },
      editor: unknown,
    ) => { dom: HTMLElement | DocumentFragment } | undefined
    const output = toExternalHTML({ type: 'mention', props: mention }, null)
    expect(output?.dom.textContent).toBe('@Ada')
  })

  test('plain @text and pasted HTML never become a mention node', () => {
    const editor = BlockNoteEditor.create({ schema: documentSchema })
    const seed = blocksToYDoc(
      editor,
      [{ type: 'paragraph', content: '@Ada hello' }],
      DOCUMENT_FRAGMENT,
    )
    const ydoc = new Y.Doc()
    Y.applyUpdate(ydoc, Y.encodeStateAsUpdate(seed))
    const blocks = yDocToBlocks(editor, ydoc, DOCUMENT_FRAGMENT)
    expect(JSON.stringify(blocks)).not.toContain('"type":"mention"')

    const implementation = mentionInlineSpec.implementation
    const parse = implementation.parse as unknown as (
      el: HTMLElement,
    ) => unknown
    expect(parse(document.createElement('span'))).toBeUndefined()
  })
})
