import { afterAll, afterEach, beforeAll, expect, test } from 'bun:test'
import { GlobalRegistrator } from '@happy-dom/global-registrator'
import React, { act } from 'react'
import { createRoot } from 'react-dom/client'
import { NextIntlClientProvider } from '@/lib/i18n'
import * as Y from 'yjs'
import { BlockNoteEditor } from '@blocknote/core'
import * as BlockNoteYjs from '@blocknote/core/yjs'
import { YAttributionMarksExtension } from '@blocknote/core/y'
import { DOCUMENT_FRAGMENT, documentSchema } from '@/lib/collab/document-schema'
import { Awareness } from 'y-protocols/awareness'
import platformMessages from '@/i18n/en/platform.json'
import { colslandApi } from '@/lib/api'
import {
  buildHistoryAttributions,
  type HistoryUpdateEntry,
} from '@/lib/collab/history-attribution'
import type { HistoryEditSession } from '../../../lib/collab/history-attribution'
import {
  createHistoryDiffBridge,
  HistoryDiffExtension,
} from '@/lib/collab/history-diff-extension'
import { colorForUser } from '@/lib/collab/presence'
import {
  RichEditor,
  hideEmptyDeletedBlocks,
  mergeHistoryAttributionRuns,
} from './rich-editor'

beforeAll(() => {
  if (!GlobalRegistrator.isRegistered) GlobalRegistrator.register({ url: 'http://localhost' })
})
afterAll(async () => {
  if (GlobalRegistrator.isRegistered) await GlobalRegistrator.unregister()
})

const originals = {
  listDocumentHistorySessions: colslandApi.listDocumentHistorySessions,
  listDocumentCheckpoints: colslandApi.listDocumentCheckpoints,
  listDocumentVersionMarkers: colslandApi.listDocumentVersionMarkers,
  listMembers: colslandApi.listMembers,
  getDocumentHistoryState: colslandApi.getDocumentHistoryState,
  listDocumentHistoryUpdates: colslandApi.listDocumentHistoryUpdates,
  resolveDocumentHistoryTarget: colslandApi.resolveDocumentHistoryTarget,
}
afterEach(() => {
  Object.assign(colslandApi, originals)
})


interface DiffRendererExtension {
  renderDiff(snapshotBlocks: never[], baselineBlocks: never[]): void
}

function isDiffRendererExtension(value: unknown): value is DiffRendererExtension {
  return (
    typeof value === 'object'
    && value !== null
    && 'renderDiff' in value
    && typeof value.renderDiff === 'function'
  )
}

function renderAttributedDiff(replayComplete: boolean): string | null {
  const bridge = createHistoryDiffBridge()
  const editor = BlockNoteEditor.create({
    schema: documentSchema,
    extensions: [YAttributionMarksExtension(), HistoryDiffExtension({ bridge })],
  })
  const host = document.createElement('div')
  document.body.append(host)
  editor.mount(host)

  const doc = BlockNoteYjs.blocksToYDoc(
    editor,
    [
      {
        id: 'block-1',
        type: 'paragraph',
        props: {},
        content: [{ type: 'text', text: 'old', styles: {} }],
        children: [],
      },
    ] as never,
    DOCUMENT_FRAGMENT,
  )
  const baseline = Y.encodeStateAsUpdate(doc)
  let incremental: Uint8Array | null = null
  doc.on('update', (update: Uint8Array) => {
    incremental = update
  })
  let text: Y.XmlText | null = null
  const find = (node: Y.XmlFragment | Y.XmlElement) => {
    node.forEach(child => {
      if (text) return
      if (child instanceof Y.XmlText) text = child
      else if (child instanceof Y.XmlElement) find(child)
    })
  }
  find(doc.getXmlFragment(DOCUMENT_FRAGMENT))
  text!.insert(text!.length, ' new')
  const target = Y.encodeStateAsUpdate(doc)
  const attribution = buildHistoryAttributions(
    [
      {
        id: 2,
        operation_id: 'operation-1',
        update: btoa(String.fromCharCode(...(incremental as Uint8Array))),
        author: { id: 'user-1', username: 'Ada' },
        author_verified: true,
        attribution: 'client_declared',
      },
    ],
    { baselineThroughId: 0, targetThroughId: 5 },
  )
  bridge.setPrepared({
    baseline,
    target,
    attributions: attribution.contentMap,
    authorLabels: attribution.authorLabels,
    replayComplete,
  })
  const diff = editor.getExtension('diffVersioning')
  if (!isDiffRendererExtension(diff)) throw new Error('diff extension missing')
  diff.renderDiff([], [])
  const mark = editor.domElement.querySelector(
    'ins[data-user-ids], [data-type="attributes"][data-user-ids]',
  )
  const value = mark?.getAttribute('data-user-ids') ?? null
  editor.unmount?.()
  host.remove()
  return value
}

interface CollaborativeSession {
  ydoc: Y.Doc
  editor: BlockNoteEditor
  updates: Uint8Array[]
  close(): void
}

function openCollaborativeSession(
  state: Uint8Array,
  clientID: number,
  name: string,
): CollaborativeSession {
  const ydoc = new Y.Doc()
  // Distinct clients model a different tab/user while keeping authorship in the
  // history log; struct ids must never collide with the state being loaded.
  ydoc.clientID = clientID
  Y.applyUpdate(ydoc, state)
  const awareness = new Awareness(ydoc)
  const provider = {
    awareness,
    destroy: () => undefined,
    on: () => undefined,
    off: () => undefined,
  } as never
  const host = document.createElement('div')
  document.body.append(host)
  const editor = BlockNoteEditor.create(
    BlockNoteYjs.withCollaboration({
      schema: documentSchema,
      collaboration: {
        provider,
        fragment: ydoc.getXmlFragment(DOCUMENT_FRAGMENT),
        user: { name, color: '#3366ff' },
      },
    }) as never,
  )
  editor.mount(host)
  const updates: Uint8Array[] = []
  ydoc.on('update', (update: Uint8Array) => updates.push(update))
  return {
    ydoc,
    editor,
    updates,
    close() {
      editor.unmount?.()
      host.remove()
      awareness.destroy()
      ydoc.destroy()
    },
  }
}

function createParagraphBaseline(text: string): Uint8Array {
  const seed = BlockNoteEditor.create({ schema: documentSchema })
  const doc = BlockNoteYjs.blocksToYDoc(
    seed,
    [
      {
        id: 'baseline-block',
        type: 'paragraph',
        props: {},
        content: [{ type: 'text', text, styles: {} }],
        children: [],
      },
    ] as never,
    DOCUMENT_FRAGMENT,
  )
  try {
    return Y.encodeStateAsUpdate(doc)
  } finally {
    doc.destroy()
  }
}

/**
 * Baseline written as one text node per character with alternating bold, the
 * shape a document gets when it was typed in several transactions. The Yjs
 * items and format structs between them make per-character deletes and
 * inserts stay separate attribution ranges, exactly like real history data.
 */
function createStyledParagraphBaseline(text: string): Uint8Array {
  const seed = BlockNoteEditor.create({ schema: documentSchema })
  const content = Array.from(text).map((character, index) => ({
    type: 'text',
    text: character,
    styles: index % 2 === 0 ? { bold: true } : {},
  }))
  const doc = BlockNoteYjs.blocksToYDoc(
    seed,
    [
      {
        id: 'baseline-block',
        type: 'paragraph',
        props: {},
        content,
        children: [],
      },
    ] as never,
    DOCUMENT_FRAGMENT,
  )
  try {
    return Y.encodeStateAsUpdate(doc)
  } finally {
    doc.destroy()
  }
}

/** Let BlockNote finish the transaction it scheduled for the last dispatch. */
function settleEditor(): Promise<void> {
  return new Promise(resolve => setTimeout(resolve, 0))
}

function historyEntry(
  id: number,
  update: Uint8Array,
  userId: string,
  username: string,
  operationGroupId: string | null = null,
): HistoryUpdateEntry {
  return {
    id,
    operation_id: `operation-${id}`,
    operation_group_id: operationGroupId,
    update: btoa(String.fromCharCode(...update)),
    author: { id: userId, username },
    author_verified: true,
    attribution: 'client_declared',
  }
}

function renderPreview(
  baseline: Uint8Array,
  target: Uint8Array,
  entries: HistoryUpdateEntry[],
  session: HistoryEditSession | null = null,
): { root: HTMLElement; close(): void } {
  const attribution = buildHistoryAttributions(
    entries,
    {
      baselineThroughId: 0,
      targetThroughId: Number.MAX_SAFE_INTEGER,
    },
    { sessionGroupId: session?.sessionId ?? null },
  )
  const bridge = createHistoryDiffBridge()
  const editor = BlockNoteEditor.create({
    schema: documentSchema,
    extensions: [YAttributionMarksExtension(), HistoryDiffExtension({ bridge })],
  })
  const host = document.createElement('div')
  document.body.append(host)
  editor.mount(host)
  bridge.setPrepared({
    baseline,
    target,
    attributions: attribution.contentMap,
    authorLabels: attribution.authorLabels,
    replayComplete: true,
    session,
  })
  const diff = editor.getExtension('diffVersioning')
  if (!isDiffRendererExtension(diff)) throw new Error('diff extension missing')
  const snapshotDoc = new Y.Doc()
  const baselineDoc = new Y.Doc()
  try {
    Y.applyUpdate(snapshotDoc, target)
    Y.applyUpdate(baselineDoc, baseline)
    diff.renderDiff(
      BlockNoteYjs.yDocToBlocks(editor, snapshotDoc, DOCUMENT_FRAGMENT) as never[],
      BlockNoteYjs.yDocToBlocks(editor, baselineDoc, DOCUMENT_FRAGMENT) as never[],
    )
  } finally {
    snapshotDoc.destroy()
    baselineDoc.destroy()
  }
  hideEmptyDeletedBlocks(editor.domElement)
  mergeHistoryAttributionRuns(editor.domElement)
  return {
    root: editor.domElement,
    close() {
      editor.unmount?.()
      host.remove()
    },
  }
}

function attributionMarks(root: HTMLElement): HTMLElement[] {
  return [...root.querySelectorAll<HTMLElement>('ins[data-user-ids], del[data-user-ids]')]
}

/**
 * Replace every character in place with a separate delete/insert/format
 * transaction. This is what continuous editing produces: the history log keeps
 * raw transactions, and the diff renderer emits alternating del/ins marks per
 * character for the same author.
 */
async function replaceEveryCharacter(
  session: CollaborativeSession,
  replacement: string,
): Promise<void> {
  const view = session.editor.prosemirrorView
  for (let index = 0; index < replacement.length; index += 1) {
    let textStart = -1
    view.state.doc.descendants((node, position) => {
      if (node.isText && textStart < 0) textStart = position
    })
    expect(textStart).toBeGreaterThan(0)
    const from = textStart + index
    view.dispatch(view.state.tr.delete(from, from + 1))
    await settleEditor()
    view.dispatch(view.state.tr.insertText(replacement[index], from))
    await settleEditor()
    // Formatting after the insert splits the next insert range, just like a
    // rich-text transaction that carries the active marks.
    view.dispatch(
      view.state.tr.addMark(from, from + 1, view.state.schema.marks.bold.create()),
    )
    await settleEditor()
  }
}

function keptAttributionMarks(root: HTMLElement): HTMLElement[] {
  return attributionMarks(root).filter(
    mark => mark.dataset.colslandDiffMerged !== 'true',
  )
}

test('one multi-transaction block insertion keeps one label per paragraph', () => {
  // Real BlockNote insertBlocks transactions: each write produces nested
  // `div[data-type=attributes]` wrappers plus several `ins` for the same text.
  // The labels must collapse per paragraph, never across paragraphs.
  const baseline = createParagraphBaseline('Start')
  const session = openCollaborativeSession(baseline, 111_111, 'Ada')
  try {
    for (let index = 0; index < 5; index += 1) {
      session.editor.insertBlocks(
        [
          {
            type: 'paragraph',
            props: { textAlignment: index % 2 === 0 ? 'center' : 'left' },
            content: [{ type: 'text', text: `line${index}`, styles: {} }],
            children: [],
          },
        ] as never,
        session.editor.document[0],
        'after',
      )
    }
    const target = Y.encodeStateAsUpdate(session.ydoc)
    const entries = session.updates.map((update, index) =>
      historyEntry(index + 1, update, 'user-1', 'Ada'),
    )
    const preview = renderPreview(baseline, target, entries)
    try {
      const marks = attributionMarks(preview.root)
      // The renderer really splits the edit into repeated nested marks.
      expect(marks.length).toBeGreaterThan(5)
      const kept = keptAttributionMarks(preview.root)
      const blocks = new Set(
        kept.map(
          mark =>
            mark.querySelector('[data-node-type="blockContainer"]')
            ?? mark.closest('[data-node-type="blockContainer"]'),
        ),
      )
      expect(kept).toHaveLength(5)
      expect(blocks.size).toBe(5)
      for (const mark of kept) {
        const anchor = mark.querySelector(':scope > .bn-suggestion-mark')
        expect(anchor?.textContent).toMatch(/^line[0-4]$/)
        expect(anchor?.closest('[data-node-type="blockContainer"]')).not.toBeNull()
      }
    } finally {
      preview.close()
    }
  } finally {
    session.close()
  }
})

test('empty text blocks keep spacing without labels while non-text changes stay labelled', () => {
  const baseline = createParagraphBaseline('Start')
  const session = openCollaborativeSession(baseline, 303_030, 'Ada')
  try {
    session.editor.insertBlocks([
      { id: 'empty-paragraph', type: 'paragraph', content: [] },
      { id: 'blank-paragraph', type: 'paragraph', content: ' \u200b ' },
      { id: 'empty-heading', type: 'heading', content: [] },
      { id: 'new-divider', type: 'divider' },
      { id: 'new-text', type: 'paragraph', content: 'Final text' },
    ], session.editor.document[0], 'after')
    const entries = session.updates.map((update, index) =>
      historyEntry(index + 1, update, 'user-1', 'Ada'),
    )
    const preview = renderPreview(baseline, Y.encodeStateAsUpdate(session.ydoc), entries)
    try {
      for (const id of ['empty-paragraph', 'blank-paragraph', 'empty-heading']) {
        const block = preview.root.querySelector(`[data-id="${id}"]`)
        expect(block).not.toBeNull()
        expect(keptAttributionMarks(preview.root).some(mark =>
          mark.contains(block) || block!.contains(mark),
        )).toBe(false)
      }
      const kept = keptAttributionMarks(preview.root)
      expect(kept.some(mark => mark.querySelector('[data-content-type="divider"]'))).toBe(true)
      expect(kept.some(mark => mark.textContent === 'Final text')).toBe(true)
    } finally {
      preview.close()
    }
  } finally {
    session.close()
  }
})

test('different authors keep both adjacent labels', () => {
  const baseline = createParagraphBaseline('Start')
  const first = openCollaborativeSession(baseline, 121_212, 'Ada')
  try {
    first.editor.insertInlineContent([{ type: 'text', text: 'A', styles: {} }])
    const afterFirst = Y.encodeStateAsUpdate(first.ydoc)
    const second = openCollaborativeSession(afterFirst, 131_313, 'Lin')
    try {
      second.editor.insertInlineContent([{ type: 'text', text: 'B', styles: {} }])
      const target = Y.encodeStateAsUpdate(second.ydoc)
      const entries = [
        ...first.updates.map((update, index) =>
          historyEntry(index + 1, update, 'user-1', 'Ada'),
        ),
        ...second.updates.map((update, index) =>
          historyEntry(first.updates.length + index + 1, update, 'user-2', 'Lin'),
        ),
      ]
      const preview = renderPreview(baseline, target, entries)
      try {
        const kept = keptAttributionMarks(preview.root)
        expect(kept).toHaveLength(2)
        expect(
          kept.map(mark => mark.dataset.userIds).sort((a, b) => (a ?? '').localeCompare(b ?? '')),
        ).toEqual([
          '["user-1"]',
          '["user-2"]',
        ])
        expect(kept.every(mark => mark.dataset.colslandDiffMerged === undefined)).toBe(true)
        // Each author's marks use that author's own presence colour, so two
        // people editing the same sentence are visually distinguishable.
        const colors = Object.fromEntries(
          kept.map(mark => {
            const target = mark.querySelector<HTMLElement>('.bn-suggestion-mark, .bn-suggestion-node')
            return [mark.dataset.userIds, target?.style.getPropertyValue('--colsland-diff-color') ?? '']
          }),
        )
        expect(colors).toEqual({
          '["user-1"]': colorForUser('user-1'),
          '["user-2"]': colorForUser('user-2'),
        })
        expect(colorForUser('user-1')).not.toBe(colorForUser('user-2'))
      } finally {
        preview.close()
      }
    } finally {
      second.close()
    }
  } finally {
    first.close()
  }
})

test('a deletion by another author keeps its own label next to an insertion', () => {
  const baseline = createParagraphBaseline('Start')
  const first = openCollaborativeSession(baseline, 141_414, 'Ada')
  try {
    first.editor.insertInlineContent([{ type: 'text', text: 'A', styles: {} }])
    const afterFirst = Y.encodeStateAsUpdate(first.ydoc)
    const second = openCollaborativeSession(afterFirst, 151_515, 'Lin')
    try {
      const view = second.editor.prosemirrorView
      let textStart = -1
      view.state.doc.descendants((node, position) => {
        if (node.isText && textStart < 0) textStart = position
      })
      const startIndex = view.state.doc.textContent.indexOf('Start')
      expect(startIndex).toBeGreaterThanOrEqual(0)
      expect(textStart).toBeGreaterThan(0)
      view.dispatch(
        view.state.tr.delete(
          textStart + startIndex,
          textStart + startIndex + 'Start'.length,
        ),
      )
      const target = Y.encodeStateAsUpdate(second.ydoc)
      const entries = [
        ...first.updates.map((update, index) =>
          historyEntry(index + 1, update, 'user-1', 'Ada'),
        ),
        ...second.updates.map((update, index) =>
          historyEntry(first.updates.length + index + 1, update, 'user-2', 'Lin'),
        ),
      ]
      const preview = renderPreview(baseline, target, entries)
      try {
        const kept = keptAttributionMarks(preview.root)
        const insertion = kept.find(mark => mark.tagName === 'INS')
        const deletion = kept.find(mark => mark.tagName === 'DEL')
        expect(insertion?.dataset.userIds).toBe('["user-1"]')
        expect(deletion?.dataset.userIds).toBe('["user-2"]')
        expect(deletion?.dataset.colslandDiffMerged).toBeUndefined()
      } finally {
        preview.close()
      }
    } finally {
      second.close()
    }
  } finally {
    first.close()
  }
})

test('non-contiguous edits by the same author each keep a label', () => {
  const baseline = createParagraphBaseline('Start')
  const first = openCollaborativeSession(baseline, 161_616, 'Ada')
  try {
    first.editor.insertInlineContent([{ type: 'text', text: 'A', styles: {} }])
    const afterFirst = Y.encodeStateAsUpdate(first.ydoc)
    const second = openCollaborativeSession(afterFirst, 171_717, 'Ada')
    try {
      const view = second.editor.prosemirrorView
      view.dispatch(
        view.state.tr.insertText('Z', view.state.doc.content.size - 1),
      )
      const target = Y.encodeStateAsUpdate(second.ydoc)
      const entries = [
        ...first.updates.map((update, index) =>
          historyEntry(index + 1, update, 'user-1', 'Ada'),
        ),
        ...second.updates.map((update, index) =>
          historyEntry(first.updates.length + index + 1, update, 'user-1', 'Ada'),
        ),
      ]
      const preview = renderPreview(baseline, target, entries)
      try {
        const kept = keptAttributionMarks(preview.root)
        // "A" before and "Z" after the untouched "Start" text: the unchanged
        // text between them means both runs need their own label.
        expect(kept).toHaveLength(2)
        expect(kept.every(mark => mark.textContent?.includes('Start') !== true)).toBe(true)
        expect(preview.root.textContent).toContain('AStartZ')
      } finally {
        preview.close()
      }
    } finally {
      second.close()
    }
  } finally {
    first.close()
  }
})

test('a continuous per-character replacement by one author keeps one label', async () => {
  // Real collaboration transactions: each character is deleted, re-inserted
  // and re-formatted in separate Yjs updates. The diff renderer therefore
  // emits alternating del/ins marks per character for the same author, which
  // used to draw one chip per character.
  const baseline = createStyledParagraphBaseline('旧文本内容')
  const session = openCollaborativeSession(baseline, 181_818, 'Ada')
  try {
    await settleEditor()
    const baselineUpdates = session.updates.length
    await replaceEveryCharacter(session, '新章节段落')
    const target = Y.encodeStateAsUpdate(session.ydoc)
    const entries = session.updates
      .slice(baselineUpdates)
      .map((update, index) => historyEntry(index + 1, update, 'user-1', 'Ada'))
    const preview = renderPreview(baseline, target, entries)
    try {
      const marks = attributionMarks(preview.root)
      // The renderer really fragments the replacement into an alternating
      // sequence instead of one insert plus one delete.
      expect(marks.length).toBeGreaterThan(4)
      expect(marks.some(mark => mark.tagName === 'INS')).toBe(true)
      const deletions = marks.filter(mark => mark.tagName === 'DEL')
      expect(deletions.length).toBeGreaterThan(0)

      const kept = keptAttributionMarks(preview.root)
      expect(kept).toHaveLength(1)
      expect(kept[0].tagName).toBe('INS')
      expect(kept[0].dataset.userIds).toBe('["user-1"]')
      const chip = kept[0].querySelector(
        '.bn-suggestion-mark, .bn-suggestion-node',
      )
      expect(chip?.getAttribute('data-colsland-diff-kind')).toBe('both')
      // Deleted text is still rendered with its own strikethrough mark; only
      // the duplicate chip was removed.
      expect(deletions.every(mark => mark.dataset.colslandDiffMerged === 'true')).toBe(true)
      expect(preview.root.textContent).toContain('旧')
      expect(preview.root.textContent).toContain('新')
    } finally {
      preview.close()
    }
  } finally {
    session.close()
  }
})

test('a replacement cluster does not swallow an adjacent other author', async () => {
  const baseline = createStyledParagraphBaseline('旧文本内容')
  const first = openCollaborativeSession(baseline, 191_919, 'Ada')
  try {
    await settleEditor()
    const firstBaselineUpdates = first.updates.length
    // The same real per-character replacement as above, so the cluster is
    // made of alternating del/ins marks of one author.
    await replaceEveryCharacter(first, '新章节段落')
    const afterFirst = Y.encodeStateAsUpdate(first.ydoc)
    const firstEntries = first.updates
      .slice(firstBaselineUpdates)
      .map((update, index) => historyEntry(index + 1, update, 'user-1', 'Ada'))
    const second = openCollaborativeSession(afterFirst, 202_020, 'Lin')
    try {
      await settleEditor()
      const secondBaselineUpdates = second.updates.length
      const view = second.editor.prosemirrorView
      let textStart = -1
      view.state.doc.descendants((node, position) => {
        if (node.isText && textStart < 0) textStart = position
      })
      expect(textStart).toBeGreaterThan(0)
      // Insert directly after the rewritten text: adjacent, but another author.
      view.dispatch(
        view.state.tr.insertText(
          'B',
          textStart + view.state.doc.textContent.length,
        ),
      )
      await settleEditor()
      const target = Y.encodeStateAsUpdate(second.ydoc)
      const entries = [
        ...firstEntries,
        ...second.updates
          .slice(secondBaselineUpdates)
          .map((update, index) =>
            historyEntry(
              firstEntries.length + index + 1,
              update,
              'user-2',
              'Lin',
            ),
          ),
      ]
      const preview = renderPreview(baseline, target, entries)
      try {
        const kept = keptAttributionMarks(preview.root)
        expect(kept).toHaveLength(2)
        expect(
          kept.map(mark => mark.dataset.userIds).sort((a, b) => (a ?? '').localeCompare(b ?? '')),
        ).toEqual([
          '["user-1"]',
          '["user-2"]',
        ])
        const adaChip = kept
          .find(mark => mark.dataset.userIds === '["user-1"]')
          ?.querySelector('.bn-suggestion-mark, .bn-suggestion-node')
        expect(adaChip?.getAttribute('data-colsland-diff-kind')).toBe('both')
        expect(preview.root.textContent.endsWith('B')).toBe(true)
      } finally {
        preview.close()
      }
    } finally {
      second.close()
    }
  } finally {
    first.close()
  }
})

test('a session hides content its editor added and deleted again', async () => {
  const baseline = createParagraphBaseline('Start')
  const session = openCollaborativeSession(baseline, 212_121, 'Ada')
  try {
    await settleEditor()
    session.editor.insertInlineContent([{ type: 'text', text: 'Temp', styles: {} }])
    await settleEditor()

    const view = session.editor.prosemirrorView
    let textStart = -1
    view.state.doc.descendants((node, position) => {
      if (node.isText && textStart < 0) textStart = position
    })
    const tempStart = view.state.doc.textContent.indexOf('Temp')
    expect(tempStart).toBeGreaterThanOrEqual(0)
    expect(textStart).toBeGreaterThan(0)
    view.dispatch(
      view.state.tr.delete(
        textStart + tempStart,
        textStart + tempStart + 'Temp'.length,
      ),
    )
    await settleEditor()
    session.editor.insertInlineContent([{ type: 'text', text: 'Keep', styles: {} }])
    await settleEditor()

    const target = Y.encodeStateAsUpdate(session.ydoc)
    const entries = session.updates.map((update, index) =>
      historyEntry(index + 1, update, 'user-1', 'Ada', 'session-1'),
    )
    const preview = renderPreview(baseline, target, entries, {
      sessionId: 'session-1',
      baselineThroughId: 0,
      targetThroughId: Number.MAX_SAFE_INTEGER,
      authorId: 'user-1',
      status: 'closed',
    })
    try {
      // Net effect: Temp never existed at the session start and is gone now,
      // so neither its insertion nor its deletion may be drawn.
      expect(preview.root.textContent).not.toContain('Temp')
      expect(preview.root.textContent).toContain('Keep')
      expect([...preview.root.querySelectorAll('del')]).toHaveLength(0)
      const kept = keptAttributionMarks(preview.root)
      expect(kept).toHaveLength(1)
      expect(kept[0].tagName).toBe('INS')
      expect(kept[0].dataset.userIds).toBe('["user-1"]')
      expect(kept[0].textContent).toContain('Keep')
    } finally {
      preview.close()
    }
  } finally {
    session.close()
  }
})

test.each([false, true])('retained history replay hides IME text (new block: %s)', async newBlock => {
  const baseline = createParagraphBaseline('Start')
  const session = openCollaborativeSession(baseline, 292_929, 'Ada')
  const replay = new Y.Doc({ gc: false })
  try {
    await settleEditor()
    if (newBlock) {
      session.editor.insertBlocks([
        { type: 'paragraph', content: "hong'shu'shou" },
      ], session.editor.document[0], 'before')
    } else {
      session.editor.insertInlineContent([{ type: 'text', text: "hong'shu'shou", styles: {} }])
    }
    await settleEditor()
    const view = session.editor.prosemirrorView
    let textStart = -1
    view.state.doc.descendants((node, position) => {
      if (node.isText && textStart < 0) textStart = position
    })
    const start = textStart + view.state.doc.textContent.indexOf("hong'shu'shou")
    view.dispatch(view.state.tr.insertText('红酥手', start, start + "hong'shu'shou".length))
    await settleEditor()
    let offset = start + '红酥手'.length
    for (const [pinyin, committed] of [[",huang'teng'jiu", '，黄藤酒'], ["man'cheng'chun'se", '满城春色']]) {
      for (let length = 1; length <= pinyin.length; length += 1) {
        view.dispatch(view.state.tr.insertText(pinyin.slice(0, length), offset, offset + length - 1))
        await settleEditor()
      }
      view.dispatch(view.state.tr.insertText(committed, offset, offset + pinyin.length))
      await settleEditor()
      offset += committed.length
    }
    let oldPosition = -1
    view.state.doc.descendants((node, position) => {
      if (node.isText && node.text?.includes('Start')) {
        oldPosition = position + node.text.indexOf('Start')
      }
    })
    expect(oldPosition).toBeGreaterThan(0)
    view.dispatch(view.state.tr.insertText('新', oldPosition + 1, oldPosition + 2))
    await settleEditor()

    // Storage replays the log without GC, unlike the live editor's snapshot.
    Y.applyUpdate(replay, baseline)
    for (const update of session.updates) Y.applyUpdate(replay, update)
    const target = Y.encodeStateAsUpdate(replay)
    const entries = session.updates.map((update, index) =>
      historyEntry(index + 1, update, 'user-1', 'Ada', 'session-1'),
    )
    for (const scope of [null, {
      sessionId: 'session-1',
      baselineThroughId: 0,
      targetThroughId: Number.MAX_SAFE_INTEGER,
      authorId: 'user-1',
      status: 'closed' as const,
    }]) {
      const preview = renderPreview(baseline, target, entries, scope)
      try {
        expect(preview.root.textContent).not.toMatch(/hong|huang|man|'/)
        const deleted = [...preview.root.querySelectorAll<HTMLElement>('del')]
        expect(deleted.map(mark => mark.textContent).join('')).toBe('t')
        expect(deleted.every(mark => mark.dataset.userIds === '["user-1"]')).toBe(true)
        const live = preview.root.cloneNode(true) as HTMLElement
        for (const deletion of live.querySelectorAll('del')) deletion.remove()
        expect(live.textContent).toBe('红酥手，黄藤酒满城春色S新art')
        const insertion = preview.root.querySelector<HTMLElement>('ins')
        expect(insertion?.textContent).toContain('红酥手')
        expect(insertion?.dataset.userIds).toBe('["user-1"]')
      } finally {
        preview.close()
      }
    }
  } finally {
    replay.destroy()
    session.close()
  }
})

test('a session hides a deletion its editor immediately restored', async () => {
  const baseline = createParagraphBaseline('Start')
  const session = openCollaborativeSession(baseline, 222_222, 'Ada')
  try {
    await settleEditor()
    const view = session.editor.prosemirrorView
    let textStart = -1
    view.state.doc.descendants((node, position) => {
      if (node.isText && textStart < 0) textStart = position
    })
    const startIndex = view.state.doc.textContent.indexOf('Start')
    expect(startIndex).toBeGreaterThanOrEqual(0)
    expect(textStart).toBeGreaterThan(0)
    view.dispatch(
      view.state.tr.delete(textStart + startIndex, textStart + startIndex + 'Start'.length),
    )
    await settleEditor()
    // Undo of a deletion re-inserts the same text next to the tombstone; the
    // document is unchanged at the session end.
    view.dispatch(view.state.tr.insertText('Start', textStart + startIndex))
    await settleEditor()

    const target = Y.encodeStateAsUpdate(session.ydoc)
    const entries = session.updates.map((update, index) =>
      historyEntry(index + 1, update, 'user-1', 'Ada', 'session-1'),
    )
    const preview = renderPreview(baseline, target, entries, {
      sessionId: 'session-1',
      baselineThroughId: 0,
      targetThroughId: Number.MAX_SAFE_INTEGER,
      authorId: 'user-1',
      status: 'closed',
    })
    try {
      expect(preview.root.textContent?.match(/Start/g) ?? []).toHaveLength(1)
      // Neither the tombstone copy nor the restored copy is a change.
      expect(attributionMarks(preview.root)).toHaveLength(0)
    } finally {
      preview.close()
    }
  } finally {
    session.close()
  }
})

test('a session only highlights its own editor, not a concurrent one', async () => {
  const baseline = createParagraphBaseline('Start')
  const first = openCollaborativeSession(baseline, 232_323, 'Ada')
  try {
    await settleEditor()
    first.editor.insertInlineContent([{ type: 'text', text: 'A', styles: {} }])
    await settleEditor()
    const afterFirst = Y.encodeStateAsUpdate(first.ydoc)
    const firstEntries = first.updates.map((update, index) =>
      historyEntry(index + 1, update, 'user-1', 'Ada', 'session-1'),
    )

    const second = openCollaborativeSession(afterFirst, 242_424, 'Lin')
    try {
      await settleEditor()
      second.editor.insertInlineContent([{ type: 'text', text: 'B', styles: {} }])
      await settleEditor()
      const target = Y.encodeStateAsUpdate(second.ydoc)
      const entries = [
        ...firstEntries,
        ...second.updates.map((update, index) =>
          historyEntry(firstEntries.length + index + 1, update, 'user-2', 'Lin', 'session-2'),
        ),
      ]
      const preview = renderPreview(baseline, target, entries, {
        sessionId: 'session-1',
        baselineThroughId: 0,
        targetThroughId: Number.MAX_SAFE_INTEGER,
        authorId: 'user-1',
        status: 'closed',
      })
      try {
        const kept = keptAttributionMarks(preview.root)
        expect(kept).toHaveLength(1)
        expect(kept[0].tagName).toBe('INS')
        expect(kept[0].dataset.userIds).toBe('["user-1"]')
        expect(kept[0].textContent).toContain('A')
        // Lin's concurrent insertion stays in the document as plain content:
        // it is neither hidden nor attributed to the session's editor.
        expect(preview.root.textContent).toContain('B')
        expect(preview.root.textContent).toContain('A')
        expect([...preview.root.querySelectorAll('ins, del')]).toHaveLength(1)
      } finally {
        preview.close()
      }
    } finally {
      second.close()
    }
  } finally {
    first.close()
  }
})

test("a session excludes the same editor's other interleaved session", async () => {
  const baseline = createParagraphBaseline('Start')
  const session = openCollaborativeSession(baseline, 252_525, 'Ada')
  try {
    await settleEditor()
    session.editor.insertInlineContent([{ type: 'text', text: 'A', styles: {} }])
    await settleEditor()
    const otherSessionStart = session.updates.length
    // The same user's second tab writes with its own operation group; the
    // rows land between the selected session's updates.
    session.editor.insertInlineContent([{ type: 'text', text: 'B', styles: {} }])
    await settleEditor()
    const selectedSessionAgain = session.updates.length
    session.editor.insertInlineContent([{ type: 'text', text: 'C', styles: {} }])
    await settleEditor()

    const target = Y.encodeStateAsUpdate(session.ydoc)
    const entries = session.updates.map((update, index) => {
      const group =
        index < otherSessionStart
          ? 'session-a'
          : index < selectedSessionAgain
            ? 'session-b'
            : 'session-a'
      return historyEntry(index + 1, update, 'user-1', 'Ada', group)
    })
    const preview = renderPreview(baseline, target, entries, {
      sessionId: 'session-a',
      baselineThroughId: 0,
      targetThroughId: Number.MAX_SAFE_INTEGER,
      authorId: 'user-1',
      status: 'closed',
    })
    try {
      const kept = keptAttributionMarks(preview.root)
      expect(kept).toHaveLength(2)
      expect(kept.every(mark => mark.tagName === 'INS')).toBe(true)
      expect(kept.every(mark => mark.dataset.userIds === '["user-1"]')).toBe(true)
      const marked = kept.map(mark => mark.textContent ?? '').join('')
      expect(marked).toContain('A')
      expect(marked).toContain('C')
      // The other tab's update is by the same user but a different session:
      // its text stays in the document and must not become this session's.
      expect(marked).not.toContain('B')
      expect(preview.root.textContent).toContain('B')
    } finally {
      preview.close()
    }
  } finally {
    session.close()
  }
})

test('a session hides a whole-block deletion its editor undid', async () => {
  const seed = BlockNoteEditor.create({ schema: documentSchema })
  const baselineDoc = BlockNoteYjs.blocksToYDoc(
    seed,
    [
      {
        id: 'block-1',
        type: 'paragraph',
        props: {},
        content: [{ type: 'text', text: 'First', styles: {} }],
        children: [],
      },
      {
        id: 'block-2',
        type: 'paragraph',
        props: {},
        content: [{ type: 'text', text: 'Second', styles: {} }],
        children: [],
      },
    ] as never,
    DOCUMENT_FRAGMENT,
  )
  const baseline = Y.encodeStateAsUpdate(baselineDoc)
  baselineDoc.destroy()

  const session = openCollaborativeSession(baseline, 282_828, 'Ada')
  try {
    await settleEditor()
    session.editor.removeBlocks([session.editor.document[1]])
    await settleEditor()
    expect(session.editor.undo()).toBe(true)
    await settleEditor()

    const target = Y.encodeStateAsUpdate(session.ydoc)
    const entries = session.updates.map((update, index) =>
      historyEntry(index + 1, update, 'user-1', 'Ada', 'session-1'),
    )
    const preview = renderPreview(baseline, target, entries, {
      sessionId: 'session-1',
      baselineThroughId: 0,
      targetThroughId: Number.MAX_SAFE_INTEGER,
      authorId: 'user-1',
      status: 'closed',
    })
    try {
      expect(preview.root.textContent?.match(/Second/g) ?? []).toHaveLength(1)
      // Both the block tombstone and the restored copy net to zero.
      expect(keptAttributionMarks(preview.root)).toHaveLength(0)
    } finally {
      preview.close()
    }
  } finally {
    session.close()
  }
})

test('empty deleted blocks are omitted while deleted content keeps a mask', async () => {
  const seed = BlockNoteEditor.create({ schema: documentSchema })
  const baselineDoc = BlockNoteYjs.blocksToYDoc(
    seed,
    [
      {
        id: 'block-1',
        type: 'paragraph',
        props: {},
        content: [{ type: 'text', text: 'Start', styles: {} }],
        children: [],
      },
      {
        id: 'block-2',
        type: 'paragraph',
        props: {},
        content: [{ type: 'text', text: 'Gone', styles: {} }],
        children: [],
      },
      {
        id: 'empty-1',
        type: 'paragraph',
        props: {},
        content: [],
        children: [],
      },
    ] as never,
    DOCUMENT_FRAGMENT,
  )
  const baseline = Y.encodeStateAsUpdate(baselineDoc)
  baselineDoc.destroy()

  const session = openCollaborativeSession(baseline, 333_333, 'Ada')
  try {
    await settleEditor()
    session.editor.removeBlocks(
      session.editor.document.filter(
        block => block.id === 'block-2' || block.id === 'empty-1',
      ),
    )
    await settleEditor()

    const target = Y.encodeStateAsUpdate(session.ydoc)
    const entries = session.updates.map((update, index) =>
      historyEntry(index + 1, update, 'user-1', 'Ada'),
    )
    const preview = renderPreview(baseline, target, entries)
    try {
      // An empty tombstone only produced a placeholder; it is not rendered.
      expect(preview.root.querySelector('[data-id="empty-1"]')).toBeNull()
      // Deleted content stays visible under a block-level mask.
      const masked = preview.root.querySelector('del[data-inline="false"]')
      expect(masked).not.toBeNull()
      expect(masked?.textContent).toContain('Gone')
      // The author/action chip stays anchored on the deletion node; the mask
      // is only a background layer.
      const labelNode = masked?.querySelector(':scope > .bn-suggestion-node')
      expect(labelNode).not.toBeNull()
      expect(labelNode?.getAttribute('data-colsland-diff-merged')).toBeNull()
      expect(preview.root.textContent).toContain('Start')
    } finally {
      preview.close()
    }
  } finally {
    session.close()
  }
})

test('a deleted media block keeps a masked tombstone instead of vanishing', async () => {
  const seed = BlockNoteEditor.create({ schema: documentSchema })
  const baselineDoc = BlockNoteYjs.blocksToYDoc(
    seed,
    [
      {
        id: 'block-1',
        type: 'paragraph',
        props: {},
        content: [{ type: 'text', text: 'Start', styles: {} }],
        children: [],
      },
      {
        id: 'file-1',
        type: 'file',
        props: {
          url: '/api/v1/upload/files/projects/2026/11/a.pdf',
          name: 'a.pdf',
          assetId: 'asset-task-file',
        },
        children: [],
      },
    ] as never,
    DOCUMENT_FRAGMENT,
  )
  const baseline = Y.encodeStateAsUpdate(baselineDoc)
  baselineDoc.destroy()

  const session = openCollaborativeSession(baseline, 343_434, 'Ada')
  try {
    await settleEditor()
    session.editor.removeBlocks(
      session.editor.document.filter(block => block.id === 'file-1'),
    )
    await settleEditor()

    const target = Y.encodeStateAsUpdate(session.ydoc)
    const entries = session.updates.map((update, index) =>
      historyEntry(index + 1, update, 'user-1', 'Ada'),
    )
    const preview = renderPreview(baseline, target, entries)
    try {
      const tombstone = preview.root.querySelector('del[data-inline="false"]')
      // A media node has no children and no text; it must still count as
      // content so the deletion produces a visible masked tombstone.
      expect(tombstone).not.toBeNull()
      expect(tombstone?.hasAttribute('data-colsland-empty-deleted')).toBe(false)
      expect(
        tombstone?.querySelector('[data-content-type="file"], .bn-file-block-content-wrapper'),
      ).not.toBeNull()
    } finally {
      preview.close()
    }
  } finally {
    session.close()
  }
})

test('a deleted embed block keeps a masked tombstone', async () => {
  const seed = BlockNoteEditor.create({ schema: documentSchema })
  const baselineDoc = BlockNoteYjs.blocksToYDoc(
    seed,
    [
      {
        id: 'block-1',
        type: 'paragraph',
        props: {},
        content: [{ type: 'text', text: 'Start', styles: {} }],
        children: [],
      },
      {
        id: 'embed-1',
        type: 'embed',
        props: { url: 'https://example.com/page', title: '' },
        children: [],
      },
    ] as never,
    DOCUMENT_FRAGMENT,
  )
  const baseline = Y.encodeStateAsUpdate(baselineDoc)
  baselineDoc.destroy()

  const session = openCollaborativeSession(baseline, 353_535, 'Ada')
  try {
    await settleEditor()
    session.editor.removeBlocks(
      session.editor.document.filter(block => block.id === 'embed-1'),
    )
    await settleEditor()

    const target = Y.encodeStateAsUpdate(session.ydoc)
    const entries = session.updates.map((update, index) =>
      historyEntry(index + 1, update, 'user-1', 'Ada'),
    )
    const preview = renderPreview(baseline, target, entries)
    try {
      for (
        let attempt = 0;
        attempt < 100 && !preview.root.querySelector('.colsland-embed-card');
        attempt += 1
      ) {
        await new Promise(resolve => setTimeout(resolve, 0))
      }
      // The editor's MutationObserver re-runs this after React mounts the block
      // content; mirror that here before checking the tombstone.
      hideEmptyDeletedBlocks(preview.root)
      const tombstone = preview.root.querySelector('del[data-inline="false"]')
      expect(tombstone).not.toBeNull()
      expect(tombstone?.hasAttribute('data-colsland-empty-deleted')).toBe(false)
      expect(tombstone?.querySelector('.colsland-embed-card')).not.toBeNull()
    } finally {
      preview.close()
    }
  } finally {
    session.close()
  }
})

test('a complete replay carries the verified user id', () => {
  expect(renderAttributedDiff(true)).toBe('["user-1"]')
})

test('an incomplete replay drops every attribution to unknown', () => {
  // A gap could hide a conflicting/forwarded operation; no author is trusted.
  expect(renderAttributedDiff(false)).toBe('[]')
})

test('opens the version history sidebar from the parent toolbar action', async () => {
  const stateRequests: Array<string | number | undefined> = []
  let openHistory: (() => void) | null = null
  const seed = BlockNoteEditor.create({ schema: documentSchema })
  const baselineDoc = BlockNoteYjs.blocksToYDoc(
    seed,
    [
      {
        id: 'block-1',
        type: 'paragraph',
        props: {},
        content: [{ type: 'text', text: 'old text', styles: {} }],
        children: [],
      },
    ] as never,
    DOCUMENT_FRAGMENT,
  )
  const baselineState = Y.encodeStateAsUpdate(baselineDoc)
  let incrementalUpdate: Uint8Array | null = null
  baselineDoc.on('update', update => {
    incrementalUpdate = update
  })
  type XmlContainer = Y.XmlFragment | Y.XmlElement
  const findText = (node: XmlContainer): Y.XmlText | null => {
    let found: Y.XmlText | null = null
    node.forEach(child => {
      if (found) return
      found =
        child instanceof Y.XmlText
          ? child
          : findText(child as XmlContainer)
    })
    return found
  }
  const textNode = findText(baselineDoc.getXmlFragment(DOCUMENT_FRAGMENT))
  expect(textNode).not.toBeNull()
  textNode?.insert(textNode.length, ' new')
  const someIncrementalUpdate = incrementalUpdate
  expect(someIncrementalUpdate).not.toBeNull()
  const targetState = Y.encodeStateAsUpdate(baselineDoc)
  const toBase64 = (bytes: Uint8Array) => btoa(String.fromCharCode(...bytes))
  colslandApi.listDocumentHistorySessions = (async () => ({
    items: [
      {
        id: 'group:ada',
        operation_group_id: 'ada-session',
        author: { id: 'user-1', username: 'Ada', email: 'ada@example.com' },
        attribution: 'client_declared',
        author_verified: true,
        legacy: false,
        start_update_id: 101,
        end_update_id: 200,
        through_update_id: 200,
        update_count: 1,
        byte_size: 4,
        started_at: '2026-01-02T10:04:00Z',
        ended_at: '2026-01-02T10:04:00Z',
        status: 'closed',
        status_known: true,
      },
    ],
    has_more: false,
    next_before_id: null,
    total_sessions: 1,
    through_update_id: 200,
    latest_update_id: 200,
  })) as typeof colslandApi.listDocumentHistorySessions
  colslandApi.listDocumentCheckpoints = (async () => []) as typeof colslandApi.listDocumentCheckpoints
  colslandApi.listDocumentVersionMarkers = (async () => []) as typeof colslandApi.listDocumentVersionMarkers
  colslandApi.listMembers = (async () => []) as typeof colslandApi.listMembers
  colslandApi.getDocumentHistoryState = (async (_project, _document, at) => {
    stateRequests.push(at)
    return {
      bytes: at === 100 ? baselineState : targetState,
      updateId: Number(at),
    }
  }) as typeof colslandApi.getDocumentHistoryState
  colslandApi.listDocumentHistoryUpdates = (async () => ({
    items: [
      {
        id: 200,
        operation_id: 'operation-1',
        update: toBase64(someIncrementalUpdate as Uint8Array),
        author: { id: 'user-1', username: 'Ada', email: 'ada@example.com' },
        author_verified: true,
        operation_group_id: 'ada-session',
        created_at: '2026-01-02T10:04:00Z',
      },
    ],
    has_more: false,
    next_after_id: null,
  })) as typeof colslandApi.listDocumentHistoryUpdates
  colslandApi.resolveDocumentHistoryTarget = (async () => ({
    through_update_id: 200,
  })) as typeof colslandApi.resolveDocumentHistoryTarget

  globalThis.IS_REACT_ACT_ENVIRONMENT = true
  const ydoc = new Y.Doc()
  const awareness = new Awareness(ydoc)
  const provider = { awareness, destroy: () => undefined, on: () => undefined, off: () => undefined } as never
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  try {
    await act(async () => {
      root.render(
        <NextIntlClientProvider locale="en" timeZone="UTC" messages={platformMessages}>
          <RichEditor
            documentId="document-1"
            projectId="project-1"
            collaboration={{
              ydoc,
              provider,
              user: { name: 'Ada', color: '#3366ff' },
            }}
            onHistoryAction={open => {
              openHistory = open
            }}
          />
        </NextIntlClientProvider>,
      )
    })

    expect(openHistory).not.toBeNull()
    await act(async () => {
      openHistory?.()
      await new Promise(resolve => setTimeout(resolve, 20))
    })
    expect(host.querySelector('[data-testid="history-back"]')).not.toBeNull()
    expect(host.querySelector('[data-testid="history-timeline"]')).not.toBeNull()
    // The preview is read-only: edits on the forked doc are discarded by
    // merge({ keepChanges: false }), so the surface must not accept input.
    expect(
      host.querySelector<HTMLElement>('.ProseMirror')?.getAttribute('contenteditable'),
    ).toBe('false')
    const previewStyle = host.querySelector<HTMLElement>('.colsland-history-preview')?.style
    const insertLabel = previewStyle?.getPropertyValue('--colsland-diff-insert-label') ?? ''
    // CSS `content` requires a <string> token; JSON.stringify is that syntax.
    expect(insertLabel).toBe('"Added"')
    expect(JSON.parse(insertLabel)).toBe('Added')
    const toggle = host.querySelector('[data-testid="history-timeline"] [role="switch"]')
    expect(toggle?.getAttribute('aria-checked')).toBe('true')
    const timeline = host.querySelector('[data-testid="history-timeline"]')
    const records = timeline?.querySelectorAll('button') ?? []
    await act(async () => {
      records[1]?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
      await new Promise(resolve => setTimeout(resolve, 0))
    })
    expect(stateRequests).toContain(200)
    expect(host.querySelector('[data-testid="history-position"]')?.textContent).toContain('2 / 2')
    await act(async () => {
      await new Promise(resolve => setTimeout(resolve, 20))
    })
    expect(host.querySelector('ins[data-user-ids], del[data-user-ids]')).not.toBeNull()
    expect(
      host.querySelector('ins[data-user-ids] > .bn-suggestion-mark, del[data-user-ids] > .bn-suggestion-mark'),
    ).not.toBeNull()
    expect(
      host
        .querySelector<HTMLElement>('.colsland-history-preview')
        ?.style.getPropertyValue('--colsland-diff-author'),
    ).toContain('Unknown editor')
    const authoredMark = host.querySelector<HTMLElement>(
      'ins[data-user-ids] > .bn-suggestion-mark, ins[data-user-ids] > .bn-suggestion-node',
    )
    expect(authoredMark?.dataset.colslandDiffAuthor).toBe('Ada')
    const back = host.querySelector<HTMLButtonElement>('[data-testid="history-back"]')
    await act(async () => back?.click())
    expect(host.querySelector('[data-testid="history-back"]')).toBeNull()
    expect(
      host.querySelector<HTMLElement>('.ProseMirror')?.getAttribute('contenteditable'),
    ).toBe('true')
  } finally {
    await act(async () => root.unmount())
    host.remove()
    awareness.destroy()
    ydoc.destroy()
  }
})

test('empty deletion tombstones are hidden, contentful ones keep the mask', () => {
  const root = document.createElement('div')
  root.innerHTML =
    '<del data-inline="false" data-user-ids="[]"><span class="bn-suggestion-node bn-suggestion-node--delete"><div class="bn-block-content" data-content-type="paragraph"><p><br></p></div></span></del>'
    + '<del data-inline="false" data-user-ids="[]"><span class="bn-suggestion-node bn-suggestion-node--delete"><div class="bn-block-content" data-content-type="paragraph"><p>Gone</p></div></span></del>'
    + '<del data-inline="false" data-user-ids="[]"><span class="bn-suggestion-node bn-suggestion-node--delete"><div class="colsland-media-view"><img alt=""></div></span></del>'

  hideEmptyDeletedBlocks(root)

  const wrappers = [...root.querySelectorAll('del')]
  expect(wrappers[0].hasAttribute('data-colsland-empty-deleted')).toBe(true)
  expect(wrappers[1].hasAttribute('data-colsland-empty-deleted')).toBe(false)
  expect(wrappers[2].hasAttribute('data-colsland-empty-deleted')).toBe(false)
})
