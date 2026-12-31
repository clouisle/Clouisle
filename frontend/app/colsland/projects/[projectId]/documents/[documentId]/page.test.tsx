import { afterEach, describe, expect, mock, test } from 'bun:test'
import React from 'react'
import { act, create } from '@/test-utils/rtl-renderer'
import type { ReactTestRenderer } from '../../../../../../test-utils/rtl-renderer'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

let params: Record<string, string | string[]> = {}

mock.module('@/lib/navigation', () => ({ useParams: () => params }))
mock.module('@/app/colsland/_components/document-editor', () => ({
  DocumentEditor: ({ documentId }: { documentId: string }) =>
    React.createElement('div', { 'data-testid': 'document-editor' }, `document:${documentId}`),
}))

// Static import cannot work: Bun's mock.module registrations above must run first.
const { default: ProjectDocumentPage } = await import('./page')

let renderer: ReactTestRenderer | undefined

function renderPage() {
  act(() => {
    renderer = create(React.createElement(ProjectDocumentPage))
  })
}

afterEach(() => {
  if (renderer) act(() => renderer!.unmount())
  renderer = undefined
  params = {}
})

describe('ProjectDocumentPage', () => {
  test('passes the document id from the route to the editor', () => {
    params = { projectId: 'project-1', documentId: 'document-9' }
    renderPage()

    const editor = document.querySelector('[data-testid="document-editor"]')
    expect(editor?.textContent).toBe('document:document-9')
  })

  test('falls back to an empty id for non-string route params', () => {
    params = { projectId: 'project-1', documentId: ['a', 'b'] }
    renderPage()

    const editor = document.querySelector('[data-testid="document-editor"]')
    expect(editor?.textContent).toBe('document:')
  })
})
