import { afterAll, beforeAll, describe, expect, test } from 'bun:test'
import { GlobalRegistrator } from '@happy-dom/global-registrator'
import { BlockNoteEditor } from '@blocknote/core'

import { documentSchema } from './document-schema'
import { parseMarkdownBlocksWithMath } from './math'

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

  test('converts markdown formulas into math nodes while keeping block structure', () => {
    const editor = BlockNoteEditor.create({
      schema: documentSchema,
      initialContent: [{ id: 'start', type: 'paragraph', content: 'start' }],
    })
    const blocks = parseMarkdownBlocksWithMath(
      markdown => editor.tryParseMarkdownToBlocks(markdown),
      [
        '### 3.3 能量失配',
        '',
        '单发弹丸总能量为',
        '',
        '$$E_{\\text{tot}}=m c^{2}$$',
        '',
        '其中 $Q_{\\text{TNT}}=4.184$ 与 `$x$`，**粗体 $z$**。',
        '',
        '| col |',
        '| --- |',
        '| $y$ |',
        '',
        '```ts',
        'const price = "$5"',
        '```',
      ].join('\n'),
    )
    editor.insertBlocks(blocks, editor.document[0], 'after')

    const serialized = JSON.stringify(editor.document)
    expect(serialized).toContain('"type":"mathBlock"')
    expect(serialized).toContain('"latex":"E_{\\\\text{tot}}=m c^{2}"')
    expect(serialized).toContain('"type":"mathInline"')
    expect(serialized).toContain('"text":"$x$"')
    expect(serialized).toContain('"styles":{"code":true}')
    expect(serialized).toContain('"text":"const price = \\"$5\\""')
    expect(serialized).not.toContain('COLSMATHPLACEHOLDER')
    editor.unmount()
  })
})
