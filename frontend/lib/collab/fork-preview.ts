'use client'

import type { BlockNoteEditor } from '@blocknote/core'
import { ySyncPluginKey } from 'y-prosemirror'
import * as Y from 'yjs'

/**
 * Run one local document change in an isolated Yjs fork.
 *
 * Nothing entered into the fork exists in the provider's live document, so no
 * ordinary update frame is sent. A caller can hand the returned delta to the
 * collaboration server (fenced intent) and apply the acknowledged update with
 * `commit`, or discard the change with `rollback`.
 */

interface YSyncState {
  doc: Y.Doc
  type: Y.XmlFragment
}

interface ForkController {
  fork: (options?: { initialUpdate?: Uint8Array }) => void
  merge: (options: { keepChanges: boolean }) => void
}

export interface IsolatedPreview {
  /** Fork-relative delta, safe to send as one isolated update. */
  update: Uint8Array
  /** Apply the server-committed update, then replay edits made after `apply`. */
  commit: (committed: Uint8Array) => void
  /** Keep later edits but undo the isolated change. */
  rollback: () => void
}

function syncStateOf(editor: BlockNoteEditor): YSyncState | null {
  const view = editor.prosemirrorView
  if (!view) return null
  return (ySyncPluginKey.getState(view.state) as YSyncState | undefined) ?? null
}

export function beginIsolatedPreview(
  editor: BlockNoteEditor,
  apply: () => void,
  onRollback: () => void,
): IsolatedPreview | null {
  const collaboration = editor.getExtension('collaboration') as
    | { fragment?: Y.XmlFragment }
    | undefined
  const mainFragment = collaboration?.fragment
  if (!mainFragment) return null
  const mainDoc = mainFragment.doc
  const before = syncStateOf(editor)
  if (!before || before.doc !== mainDoc) return null

  const fork = editor.getExtension('yForkDoc') as ForkController | undefined
  if (!fork) return null

  const mainStateVector = Y.encodeStateVector(mainDoc)
  fork.fork()
  const forked = syncStateOf(editor)
  if (!forked || forked.doc === mainDoc) {
    fork.merge({ keepChanges: false })
    return null
  }

  const forkDoc = forked.doc
  try {
    apply()
  } catch {
    fork.merge({ keepChanges: false })
    return null
  }

  const update = Y.encodeStateAsUpdate(forkDoc, mainStateVector)
  if (update.length === 0) {
    fork.merge({ keepChanges: false })
    return null
  }
  const postApplyStateVector = Y.encodeStateVector(forkDoc)
  let settled = false

  return {
    update,
    commit: committed => {
      if (settled) return
      settled = true
      // Later edits replay after the committed change so they keep their
      // causal dependency on the node the server accepted.
      const tail = Y.encodeStateAsUpdate(forkDoc, postApplyStateVector)
      fork.merge({ keepChanges: false })
      const live = syncStateOf(editor)
      if (!live) return
      Y.applyUpdate(live.doc, committed, ySyncPluginKey)
      if (tail.length > 0) Y.applyUpdate(live.doc, tail, ySyncPluginKey)
    },
    rollback: () => {
      if (settled) return
      settled = true
      fork.merge({ keepChanges: true })
      onRollback()
    },
  }
}
