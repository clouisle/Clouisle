import { afterAll, afterEach, beforeAll, expect, mock, test } from 'bun:test'
import { GlobalRegistrator } from '@happy-dom/global-registrator'
import React, { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { NextIntlClientProvider } from '@/lib/i18n'
import type { BlockNoteEditor } from '@blocknote/core'
import platformMessages from '@/i18n/en/platform.json'
import * as mediaRowUpload from '@/lib/collab/media-row-upload'

const insertMediaRow = mock(async () => undefined)
mock.module('@/lib/collab/media-row-upload', () => ({
  ...mediaRowUpload,
  insertMediaRowFromFiles: insertMediaRow,
}))

const { RichEditor } = await import('./rich-editor')

beforeAll(() => { if (!GlobalRegistrator.isRegistered) GlobalRegistrator.register({ url: 'http://localhost' }) })
afterAll(async () => { if (GlobalRegistrator.isRegistered) await GlobalRegistrator.unregister() })

const roots: Root[] = []
afterEach(async () => {
  for (const root of roots.splice(0)) await act(async () => root.unmount())
  document.body.innerHTML = ''
})

async function mount() {
  globalThis.IS_REACT_ACT_ENVIRONMENT = true
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  roots.push(root)
  let editor: BlockNoteEditor | null = null
  await act(async () => root.render(
    <NextIntlClientProvider locale="en" timeZone="UTC" messages={platformMessages}>
      <RichEditor
        documentId="document-1"
        projectId="project-1"
        initialContent={[{ id: 'block-1', type: 'paragraph', content: '' }]}
        onEditorReady={value => { editor = value }}
      />
    </NextIntlClientProvider>,
  ))
  const surface = host.querySelector<HTMLElement>('[data-slot="context-menu-trigger"] > div')!
  return { host, surface, editor: editor as BlockNoteEditor | null }
}

function clipboard(files: File[] = [], text = '', html = '') {
  return {
    files,
    types: files.length ? ['Files'] : ['text/plain'],
    getData: (kind: string) => (kind === 'text/html' ? html : kind === 'text/plain' ? text : ''),
  }
}

function withClipboard<T extends Event>(event: T, data: ReturnType<typeof clipboard>): T {
  Object.defineProperty(event, 'clipboardData', { value: data })
  return event
}

function dropEvent(data: ReturnType<typeof clipboard>): DragEvent {
  const event = new DragEvent('drop', {
    bubbles: true, cancelable: true, clientX: 10, clientY: 10,
  })
  Object.defineProperty(event, 'dataTransfer', { value: data })
  return event
}

test('pastes an iframe tag as an embed block', async () => {
  const { host, surface, editor } = await mount()
  const event = withClipboard(new ClipboardEvent('paste', { bubbles: true, cancelable: true }), clipboard([], '', '<iframe src="https://example.com/watch"></iframe>'))
  await act(async () => { surface.dispatchEvent(event); await new Promise(resolve => setTimeout(resolve, 0)) })
  expect(event.defaultPrevented).toBe(true)
  expect(editor!.document.some(block => block.type === 'embed')).toBe(true)
  expect(host.querySelector('[data-content-type="embed"]')).not.toBeNull()
})

test('pastes a bare URL on an empty line as an embed block', async () => {
  const { surface, editor } = await mount()
  editor!.focus()
  const event = withClipboard(new ClipboardEvent('paste', { bubbles: true, cancelable: true }), clipboard([], 'https://example.com/page'))
  await act(async () => { surface.dispatchEvent(event); await new Promise(resolve => setTimeout(resolve, 0)) })
  expect(event.defaultPrevented).toBe(true)
  expect(editor!.document.some(block => block.type === 'embed')).toBe(true)
})

test('pastes several files as a media row and uploads them', async () => {
  insertMediaRow.mockClear()
  const { surface } = await mount()
  const event = withClipboard(new ClipboardEvent('paste', { bubbles: true, cancelable: true }), clipboard([
    new File(['a'], 'a.png', { type: 'image/png' }),
    new File(['b'], 'b.png', { type: 'image/png' }),
  ]))
  await act(async () => { surface.dispatchEvent(event); await new Promise(resolve => setTimeout(resolve, 0)) })
  expect(event.defaultPrevented).toBe(true)
  expect(insertMediaRow).toHaveBeenCalledTimes(1)
  expect(insertMediaRow.mock.calls[0]?.[1]).toHaveLength(2)
})

test('drops several files as a media row and ignores empty drops', async () => {
  insertMediaRow.mockClear()
  const { surface } = await mount()
  await act(async () => {
    surface.dispatchEvent(dropEvent(clipboard([])))
  })
  await act(async () => {
    surface.dispatchEvent(dropEvent(clipboard([
      new File(['a'], 'a.png', { type: 'image/png' }),
      new File(['b'], 'b.png', { type: 'image/png' }),
    ])))
    await new Promise(resolve => setTimeout(resolve, 0))
  })
  expect(insertMediaRow).toHaveBeenCalledTimes(1)
  expect(insertMediaRow.mock.calls[0]?.[1]).toHaveLength(2)
})
