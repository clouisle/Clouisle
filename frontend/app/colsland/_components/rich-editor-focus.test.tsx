import { afterAll, beforeAll, expect, test } from 'bun:test'
import { GlobalRegistrator } from '@happy-dom/global-registrator'
import React, { act } from 'react'
import { createRoot } from 'react-dom/client'
import { NextIntlClientProvider } from 'next-intl'
import platformMessages from '@/i18n/en/platform.json'
import type { BlockNoteEditor } from '@blocknote/core'
import { RichEditor } from './rich-editor'

beforeAll(() => { if (!GlobalRegistrator.isRegistered) GlobalRegistrator.register({ url: 'http://localhost' }) })
afterAll(async () => { if (GlobalRegistrator.isRegistered) await GlobalRegistrator.unregister() })

test('marks only the active block and clears the mark on blur', async () => {
  globalThis.IS_REACT_ACT_ENVIRONMENT = true
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  try {
    await act(async () => root.render(<NextIntlClientProvider locale="en" timeZone="UTC" messages={platformMessages}><RichEditor documentId="document-1" /></NextIntlClientProvider>))
    const editable = host.querySelector<HTMLElement>('.bn-editor')!
    await act(async () => editable.focus())
    const first = host.querySelector('[data-colsland-focused-block]')
    expect(first?.querySelector(':scope > .bn-block-content')).not.toBeNull()
    const id = first?.getAttribute('data-id')
    await act(async () => editable.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', shiftKey: true, bubbles: true, cancelable: true })))
    expect(host.querySelectorAll('[data-colsland-focused-block]')).toHaveLength(1)
    expect(host.querySelector('[data-colsland-focused-block]')?.getAttribute('data-id')).not.toBe(id)
    await act(async () => editable.blur())
    expect(host.querySelector('[data-colsland-focused-block]')).toBeNull()
  } finally {
    await act(async () => root.unmount())
    host.remove()
  }
})


test('Ctrl+Z undoes the last edit without leaving the editor', async () => {
  globalThis.IS_REACT_ACT_ENVIRONMENT = true
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  let editor: BlockNoteEditor | null = null
  try {
    await act(async () =>
      root.render(
        <NextIntlClientProvider locale="en" timeZone="UTC" messages={platformMessages}>
          <RichEditor
            documentId="document-undo"
            onEditorReady={value => {
              editor = value
            }}
          />
        </NextIntlClientProvider>,
      ),
    )
    const current = editor as BlockNoteEditor | null
    if (!current) throw new Error('editor missing')
    await act(async () => {
      current.insertInlineContent('abc')
    })
    await new Promise(resolve => setTimeout(resolve, 50))
    expect(current.prosemirrorView.state.doc.textContent).toContain('abc')

    await act(async () => {
      current.prosemirrorView.focus()
      current.domElement.dispatchEvent(
        new KeyboardEvent('keydown', {
          key: 'z',
          code: 'KeyZ',
          ctrlKey: true,
          bubbles: true,
          cancelable: true,
        }),
      )
    })
    await new Promise(resolve => setTimeout(resolve, 50))
    expect(current.prosemirrorView.state.doc.textContent).not.toContain('abc')

    // Cmd+Z (the macOS modifier) must behave the same way.
    await act(async () => {
      current.insertInlineContent('def')
    })
    await new Promise(resolve => setTimeout(resolve, 50))
    await act(async () => {
      current.prosemirrorView.focus()
      current.domElement.dispatchEvent(
        new KeyboardEvent('keydown', {
          key: 'z',
          code: 'KeyZ',
          metaKey: true,
          bubbles: true,
          cancelable: true,
        }),
      )
    })
    await new Promise(resolve => setTimeout(resolve, 50))
    expect(current.prosemirrorView.state.doc.textContent).not.toContain('def')
  } finally {
    await act(async () => root.unmount())
    host.remove()
  }
})


test('undo also works when focus has fallen back to the page body', async () => {
  globalThis.IS_REACT_ACT_ENVIRONMENT = true
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  let editor: BlockNoteEditor | null = null
  try {
    await act(async () =>
      root.render(
        <NextIntlClientProvider locale="en" timeZone="UTC" messages={platformMessages}>
          <RichEditor
            documentId="document-undo-body"
            onEditorReady={value => {
              editor = value
            }}
          />
        </NextIntlClientProvider>,
      ),
    )
    const current = editor as BlockNoteEditor | null
    if (!current) throw new Error('editor missing')
    await act(async () => {
      current.insertInlineContent('ghi')
    })
    await new Promise(resolve => setTimeout(resolve, 50))
    expect(current.prosemirrorView.state.doc.textContent).toContain('ghi')

    // Focus loss used to leave shortcuts without a listener.
    current.domElement.blur()
    expect(document.activeElement).toBe(document.body)
    document.body.dispatchEvent(
      new KeyboardEvent('keydown', {
        key: 'z',
        code: 'KeyZ',
        metaKey: true,
        bubbles: true,
        cancelable: true,
      }),
    )
    await new Promise(resolve => setTimeout(resolve, 50))
    expect(current.prosemirrorView.state.doc.textContent).not.toContain('ghi')
  } finally {
    await act(async () => root.unmount())
    host.remove()
  }
})
