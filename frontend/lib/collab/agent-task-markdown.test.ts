import { afterAll, beforeAll, describe, expect, test } from 'bun:test'
import { GlobalRegistrator } from '@happy-dom/global-registrator'
import { BlockNoteEditor } from '@blocknote/core'

import { documentSchema } from './document-schema'

beforeAll(() => {
  if (!GlobalRegistrator.isRegistered) {
    GlobalRegistrator.register({ url: 'http://localhost' })
  }
})
afterAll(async () => {
  if (GlobalRegistrator.isRegistered) await GlobalRegistrator.unregister()
})

describe('agent result markdown conversion', () => {
  test('keeps headings, code blocks and tables instead of flattening', () => {
    const editor = BlockNoteEditor.create({ schema: documentSchema })
    const blocks = editor.tryParseMarkdownToBlocks(
      '# Summary\n\n```ts\nconst value = 1\n```\n\n| a | b |\n| --- | --- |\n| 1 | 2 |\n',
    )
    const types = blocks.map(block => block.type)
    expect(types).toContain('heading')
    expect(types).toContain('codeBlock')
    expect(types).toContain('table')
    editor.unmount()
  })

  test('plain prose still returns paragraph blocks', () => {
    const editor = BlockNoteEditor.create({ schema: documentSchema })
    const blocks = editor.tryParseMarkdownToBlocks('First paragraph.\n\nSecond paragraph.')
    expect(blocks.map(block => block.type)).toEqual(['paragraph', 'paragraph'])
    editor.unmount()
  })
})
