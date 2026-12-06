import { afterAll, beforeAll, expect, test } from 'bun:test'
import { GlobalRegistrator } from '@happy-dom/global-registrator'
import { BlockNoteEditor } from '@blocknote/core'

import { documentSchema } from '@/lib/collab/document-schema'
import {
  contextBlockId,
  embedSourceFromBlock,
  mediaTargetFromBlock,
  selectionPositions,
} from './editor-context-menu'

beforeAll(() => {
  if (!GlobalRegistrator.isRegistered) {
    GlobalRegistrator.register({ url: 'http://localhost' })
  }
})
afterAll(async () => {
  if (GlobalRegistrator.isRegistered) await GlobalRegistrator.unregister()
})

function mountEditor() {
  const editor = BlockNoteEditor.create({
    schema: documentSchema,
    initialContent: [
      {
        id: 'parent',
        type: 'paragraph',
        content: 'Parent text',
        children: [
          { id: 'child', type: 'paragraph', content: 'Child text' },
        ],
      },
      { id: 'second', type: 'paragraph', content: 'Keep me' },
    ] as never,
  })
  const host = document.createElement('div')
  document.body.append(host)
  editor.mount(host)
  return {
    editor,
    host,
    close() {
      editor.unmount?.()
      host.remove()
    },
  }
}

function textNodeOf(host: HTMLElement, text: string): Text {
  const walker = document.createTreeWalker(host, NodeFilter.SHOW_TEXT)
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    if (node.textContent?.includes(text)) return node as Text
  }
  throw new Error(`text not found: ${text}`)
}

test('a nested block is the delete target, not its parent', () => {
  const mounted = mountEditor()
  try {
    const child = mounted.host.querySelector('[data-node-type="blockContainer"][data-id="child"]')
    expect(child).not.toBeNull()
    const paragraph = child!.querySelector('[data-content-type="paragraph"]')
    expect(paragraph).not.toBeNull()

    expect(contextBlockId(paragraph)).toBe('child')
    // Clicking the block padding still resolves the enclosing block.
    expect(contextBlockId(child)).toBe('child')
    expect(contextBlockId(mounted.host)).toBeNull()
    expect(contextBlockId(null)).toBeNull()
  } finally {
    mounted.close()
  }
})

test('a selection maps to the document range it covers', () => {
  const mounted = mountEditor()
  try {
    const text = textNodeOf(mounted.host, 'Keep me')
    const range = document.createRange()
    range.setStart(text, 0)
    range.setEnd(text, 4)

    const view = mounted.editor.prosemirrorView
    const positions = selectionPositions(view, range)
    expect(positions).not.toBeNull()

    const { from, to } = positions!
    expect(view.state.doc.textBetween(from, to)).toBe('Keep')
    view.dispatch(view.state.tr.delete(from, to))
    expect(view.state.doc.textContent).toContain(' me')
    expect(view.state.doc.textContent).not.toContain('Keep')
  } finally {
    mounted.close()
  }
})

test('an unaddressable or collapsed selection has nothing to delete', () => {
  const mounted = mountEditor()
  try {
    const text = textNodeOf(mounted.host, 'Keep me')
    const collapsed = document.createRange()
    collapsed.setStart(text, 2)
    collapsed.collapse(true)
    expect(selectionPositions(mounted.editor.prosemirrorView, collapsed)).toBeNull()

    const detached = document.createRange()
    detached.selectNodeContents(document.createElement('div'))
    expect(selectionPositions(mounted.editor.prosemirrorView, detached)).toBeNull()
  } finally {
    mounted.close()
  }
})

test('the block under the pointer is removable and leaves the document valid', () => {
  const mounted = mountEditor()
  try {
    const second = mounted.host.querySelector('[data-node-type="blockContainer"][data-id="second"]')
    expect(second).not.toBeNull()
    const blockId = contextBlockId(second!.querySelector('[data-content-type]'))
    expect(blockId).toBe('second')

    mounted.editor.removeBlocks([blockId!])
    expect(mounted.editor.document.some(block => block.id === 'second')).toBe(false)
    expect(mounted.editor.document.some(block => block.id === 'parent')).toBe(true)
    // Removing the remaining blocks still leaves an editable document.
    mounted.editor.removeBlocks([mounted.editor.document[0]])
    expect(mounted.editor.document.length).toBeGreaterThan(0)
  } finally {
    mounted.close()
  }
})

test('only media blocks with a real source are viewable from the menu', () => {
  const empty = document.createElement('div')
  empty.setAttribute('data-content-type', 'video')
  expect(mediaTargetFromBlock(empty)).toBeNull()

  const paragraph = document.createElement('div')
  paragraph.setAttribute('data-content-type', 'paragraph')
  paragraph.setAttribute('data-url', '/api/v1/upload/files/a.png')
  expect(mediaTargetFromBlock(paragraph)).toBeNull()

  const file = document.createElement('div')
  file.setAttribute('data-content-type', 'file')
  file.setAttribute('data-name', 'a.pdf')
  file.setAttribute('data-asset-id', 'asset-1')
  expect(mediaTargetFromBlock(file)).toEqual({
    url: '',
    name: 'a.pdf',
    mime: '',
    assetId: 'asset-1',
  })

  expect(mediaTargetFromBlock(null)).toBeNull()
})

test('an embed block exposes its source URL to the context menu', () => {
  const embed = document.createElement('div')
  embed.setAttribute('data-content-type', 'embed')
  embed.setAttribute('data-url', ' https://example.com/page ')
  expect(embedSourceFromBlock(embed)).toBe('https://example.com/page')

  expect(embedSourceFromBlock(document.createElement('div'))).toBeNull()
  embed.removeAttribute('data-url')
  expect(embedSourceFromBlock(embed)).toBeNull()
})
