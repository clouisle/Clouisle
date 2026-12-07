import { describe, expect, test } from 'bun:test'
import type { BlockNoteEditor } from '@blocknote/core'
import { ySyncPluginKey } from 'y-prosemirror'
import * as Y from 'yjs'
import { beginIsolatedPreview } from './fork-preview'

interface FakeOptions {
  withView?: boolean
  withFragment?: boolean
  mismatch?: boolean
  withFork?: boolean
  noopFork?: boolean
  syncedFork?: boolean
}

function harness(options: FakeOptions = {}) {
  const mainDoc = new Y.Doc()
  const mainFragment = mainDoc.getXmlFragment('document-store')
  const forkDoc = new Y.Doc()
  const forkFragment = forkDoc.getXmlFragment('document-store')
  const stateKey = (ySyncPluginKey as unknown as { key: string }).key
  const merges: Array<{ keepChanges: boolean }> = []
  let current = { doc: options.mismatch ? forkDoc : mainDoc, type: mainFragment }
  const fork = {
    fork: () => {
      if (options.syncedFork) Y.applyUpdate(forkDoc, Y.encodeStateAsUpdate(mainDoc))
      if (!options.noopFork) current = { doc: forkDoc, type: forkFragment }
    },
    merge: (mergeOptions: { keepChanges: boolean }) => {
      merges.push(mergeOptions)
      current = { doc: mainDoc, type: mainFragment }
    },
  }
  const editor = {
    get prosemirrorView() {
      return options.withView === false ? null : { state: { [stateKey]: current } }
    },
    getExtension: (name: string) => {
      if (name === 'collaboration') return options.withFragment === false ? {} : { fragment: mainFragment }
      if (name === 'yForkDoc') return options.withFork === false ? undefined : fork
      return undefined
    },
  } as unknown as BlockNoteEditor
  return { editor, mainDoc, mainFragment, forkDoc, forkFragment, merges }
}

function writeTo(doc: Y.Doc, fragmentName: string, text: string) {
  const fragment = doc.getXmlFragment(fragmentName)
  const element = new Y.XmlElement('paragraph')
  const value = new Y.XmlText()
  value.insert(0, text)
  element.insert(0, [value])
  fragment.insert(fragment.length, [element])
}

describe('beginIsolatedPreview', () => {
  test('requires a mounted view with the provider document', () => {
    expect(beginIsolatedPreview(harness({ withView: false }).editor, () => undefined, () => undefined)).toBeNull()
    expect(beginIsolatedPreview(harness({ withFragment: false }).editor, () => undefined, () => undefined)).toBeNull()
    expect(beginIsolatedPreview(harness({ mismatch: true }).editor, () => undefined, () => undefined)).toBeNull()
    expect(beginIsolatedPreview(harness({ withFork: false }).editor, () => undefined, () => undefined)).toBeNull()
  })

  test('discards the fork when it never became active', () => {
    const { editor, merges } = harness({ noopFork: true })
    expect(beginIsolatedPreview(editor, () => undefined, () => undefined)).toBeNull()
    expect(merges).toEqual([{ keepChanges: false }])
  })

  test('discards the fork when applying the edit throws', () => {
    const { editor, merges } = harness()
    expect(beginIsolatedPreview(editor, () => { throw new Error('boom') }, () => undefined)).toBeNull()
    expect(merges).toEqual([{ keepChanges: false }])
  })

  test('commits the acknowledged update into the live document once', () => {
    const { editor, mainDoc, forkDoc, merges } = harness()
    let preview: ReturnType<typeof beginIsolatedPreview> = null
    preview = beginIsolatedPreview(editor, () => { writeTo(forkDoc, 'document-store', 'accepted') }, () => undefined)
    expect(preview).not.toBeNull()
    expect(preview!.update.length).toBeGreaterThan(0)

    const committed = Y.encodeStateAsUpdate(forkDoc)
    preview!.commit(committed)
    expect(merges).toEqual([{ keepChanges: false }])
    expect(mainDoc.getXmlFragment('document-store').toString()).toContain('accepted')

    // A second settlement is ignored.
    preview!.commit(new Uint8Array())
    preview!.rollback()
    expect(merges).toHaveLength(1)
  })

  test('rolls the fork back while keeping later edits', () => {
    const { editor, forkDoc, merges } = harness()
    const preview = beginIsolatedPreview(editor, () => { writeTo(forkDoc, 'document-store', 'discard me') }, () => { rolledBack += 1 })
    let rolledBack = 0
    expect(preview).not.toBeNull()
    preview!.rollback()
    expect(rolledBack).toBe(1)
    expect(merges).toEqual([{ keepChanges: true }])
    preview!.rollback()
    expect(rolledBack).toBe(1)
  })
})
