import { afterAll, expect, mock, test } from 'bun:test'
import { BlockNoteEditor } from '@blocknote/core'
import { blocksToYDoc } from '@blocknote/core/yjs'
import * as Y from 'yjs'

import { colslandApi } from '@/lib/api'
import { DOCUMENT_FRAGMENT, documentSchema } from './document-schema'
import { createHistoryVersionStorage } from './version-storage'

const restoreCalls: Array<{ through_update_id: number; marker_id?: string | null }> = []
const events: string[] = []
const replaceBlocks = mock(() => {
  events.push('replace')
})
const merge = mock(() => undefined)

const originalState = colslandApi.getDocumentHistoryState
const originalRestore = colslandApi.recordDocumentRestore

afterAll(() => {
  colslandApi.getDocumentHistoryState = originalState
  colslandApi.recordDocumentRestore = originalRestore
})

test('restore applies the target blocks to the live editor and records the operation', async () => {
  const schemaEditor = BlockNoteEditor.create({ schema: documentSchema })
  const targetDoc = blocksToYDoc(
    schemaEditor,
    [{ id: 'block-1', type: 'paragraph', props: {}, content: [], children: [] }] as never,
    DOCUMENT_FRAGMENT,
  )
  const targetState = Y.encodeStateAsUpdate(targetDoc)

  colslandApi.getDocumentHistoryState = async () => ({
    bytes: targetState,
    updateId: 42,
  })
  colslandApi.recordDocumentRestore = async (_project, _document, input) => {
    restoreCalls.push(input)
    return input
  }

  const editor = schemaEditor
  editor.replaceBlocks = replaceBlocks as never
  editor.getExtension = (() => ({ merge })) as never

  const storage = createHistoryVersionStorage({
    projectId: 'project-1',
    documentId: 'doc-1',
    getEditor: () => editor,
    onVersionBoundary: () => events.push('boundary'),
  })

  const result = await storage.restore('v1|marker|marker-1|42')

  expect(result).toEqual({ ok: true, value: undefined })
  // Restoring must end the previous edit session before the restore update is
  // produced, so its Yjs transaction starts a fresh operation group.
  expect(events).toEqual(['boundary', 'replace'])
  expect(replaceBlocks).toHaveBeenCalledTimes(1)
  const blocks = replaceBlocks.mock.calls[0]?.[1] as Array<{ id: string; type: string }>
  expect(blocks.map(block => ({ id: block.id, type: block.type }))).toEqual([
    { id: 'block-1', type: 'paragraph' },
  ])
  expect(merge).toHaveBeenCalledWith({ keepChanges: true })
  expect(restoreCalls).toEqual([{ through_update_id: 42, marker_id: 'marker-1' }])

  targetDoc.destroy()
})
