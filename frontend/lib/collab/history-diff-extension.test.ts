import { afterAll, beforeAll, expect, test } from 'bun:test'
import { GlobalRegistrator } from '@happy-dom/global-registrator'
import { BlockNoteEditor } from '@blocknote/core'
import { YAttributionMarksExtension } from '@blocknote/core/y'
import { documentSchema } from './document-schema'
import {
  createHistoryDiffBridge,
  normalizeBlockContainers,
  type PreparedHistoryDiff,
} from './history-diff-extension'
import { emptyHistoryContentMap, type HistoryEditSession } from './history-attribution'

beforeAll(() => {
  if (!GlobalRegistrator.isRegistered) {
    GlobalRegistrator.register({ url: 'http://localhost' })
  }
})
afterAll(async () => {
  if (GlobalRegistrator.isRegistered) await GlobalRegistrator.unregister()
})

const session: HistoryEditSession = {
  sessionId: 'session-1',
  baselineThroughId: 100,
  targetThroughId: 140,
  authorId: 'user-1',
  status: 'closed',
}

function prepared(value: HistoryEditSession | null): PreparedHistoryDiff {
  return {
    baseline: new Uint8Array(),
    target: new Uint8Array(),
    attributions: emptyHistoryContentMap(),
    authorLabels: { 'user-1': 'Ada' },
    replayComplete: true,
    session: value,
  }
}

test('keeps the session scope after the prepared diff is consumed', () => {
  const bridge = createHistoryDiffBridge()
  bridge.setPrepared(prepared(session))

  expect(bridge.getSession()).toBe(session)
  expect(bridge.resolveAuthor('user-1')).toBe('Ada')
  expect(bridge.takePrepared()?.session).toBe(session)
  // The preview keeps rendering the caption after the diff data is consumed.
  expect(bridge.takePrepared()).toBeNull()
  expect(bridge.getSession()).toBe(session)
  expect(bridge.resolveAuthor('user-1')).toBe('Ada')
})

test('notifies subscribers only when the displayed session changes', () => {
  const bridge = createHistoryDiffBridge()
  let calls = 0
  const unsubscribe = bridge.subscribe(() => {
    calls += 1
  })

  bridge.setPrepared(prepared(session))
  expect(calls).toBe(1)
  // Re-preparing the same session (e.g. after a failed render) is not a
  // visible change.
  bridge.setPrepared(prepared(session))
  expect(calls).toBe(1)

  bridge.setPrepared(prepared({ ...session, status: 'open' }))
  expect(calls).toBe(2)
  // A non-session comparison and an explicit document switch clear it.
  bridge.setPrepared(prepared(null))
  expect(calls).toBe(3)
  expect(bridge.getSession()).toBeNull()

  unsubscribe()
  bridge.setPrepared(prepared(session))
  expect(calls).toBe(3)
})

test('setPrepared(null) clears the session and the author labels', () => {
  const bridge = createHistoryDiffBridge()
  bridge.setPrepared(prepared(session))
  bridge.setPrepared(null)

  expect(bridge.getSession()).toBeNull()
  expect(bridge.resolveAuthor('user-1')).toBeUndefined()
})

/**
 * The diff renderer can put the replaced block content and its tombstone in the
 * same container (a paragraph turned into a file block, for instance). BlockNote
 * only allows one content node per container, so the preview must split them
 * before the editor applies the diff.
 */
function pmSchema() {
  const editor = BlockNoteEditor.create({
    schema: documentSchema,
    extensions: [YAttributionMarksExtension()],
  })
  return editor.pmSchema
}

test('a container that kept its replaced content becomes two blocks', () => {
  const schema = pmSchema()
  const deleted = schema.nodes.paragraph
    .create(null, schema.text('https://example.com/file'))
    .mark([schema.marks['y-attributed-delete'].create({ userIds: ['user-1'] })])
  const container = schema.nodes.blockContainer.create({ id: 'block-1' }, [
    deleted,
    schema.nodes.file.create({ url: 'https://example.com/file' }),
  ])
  const doc = schema.nodes.doc.create(null, [schema.nodes.blockGroup.create(null, [container])])

  const normalized = normalizeBlockContainers(doc)

  // `check()` is Prosemirror's schema validation: it throws on a container
  // with two content nodes, which is the shape that broke the preview.
  expect(() => normalized.check()).not.toThrow()
  const containers: string[][] = []
  normalized.descendants(node => {
    if (node.type.name !== 'blockContainer') return
    const children: string[] = []
    node.forEach(child => children.push(child.type.name))
    containers.push(children)
  })
  expect(containers).toEqual([['file'], ['paragraph']])
})

test('nested blocks stay with the live block, not with the tombstone', () => {
  const schema = pmSchema()
  const deleted = schema.nodes.paragraph
    .create(null, schema.text('old'))
    .mark([schema.marks['y-attributed-delete'].create({ userIds: ['user-1'] })])
  const nested = schema.nodes.blockGroup.create(null, [
    schema.nodes.blockContainer.create(
      { id: 'nested-1' },
      [schema.nodes.paragraph.create(null, schema.text('child'))],
    ),
  ])
  const container = schema.nodes.blockContainer.create({ id: 'block-1' }, [
    deleted,
    schema.nodes.paragraph.create(null, schema.text('new')),
    nested,
  ])
  const doc = schema.nodes.doc.create(null, [schema.nodes.blockGroup.create(null, [container])])

  const normalized = normalizeBlockContainers(doc)

  expect(() => normalized.check()).not.toThrow()
  const parents: string[] = []
  normalized.forEach(group => {
    group.forEach(node => {
      const children: string[] = []
      node.forEach(child => children.push(child.type.name))
      parents.push(children.join('+'))
    })
  })
  // The live paragraph keeps the block group; the tombstone becomes a sibling.
  expect(parents).toEqual(['paragraph+blockGroup', 'paragraph'])
})

test('a container without content promotes its nested blocks', () => {
  const schema = pmSchema()
  const nested = schema.nodes.blockGroup.create(null, [
    schema.nodes.blockContainer.create(
      { id: 'nested-1' },
      [schema.nodes.paragraph.create(null, schema.text('child'))],
    ),
  ])
  const container = schema.nodes.blockContainer.create({ id: 'block-1' }, [nested])
  const doc = schema.nodes.doc.create(null, [schema.nodes.blockGroup.create(null, [container])])

  const normalized = normalizeBlockContainers(doc)

  expect(() => normalized.check()).not.toThrow()
  const ids: string[] = []
  normalized.forEach(group => {
    group.forEach(node => ids.push(node.attrs.id))
  })
  expect(ids).toEqual(['nested-1'])
})
