import { NodeSelection, type EditorState, type Transaction } from '@tiptap/pm/state'

/**
 * Media blocks that link to the file detail page need a deliberate second
 * click: the first click only selects the block, so readers can move the
 * cursor into media without being navigated away.
 */

let armedKey: string | null = null

export function resetArmedMedia(): void {
  armedKey = null
}

export function armOrOpenMedia(
  key: string,
  select: () => void,
  open: () => void,
): void {
  if (armedKey === key) {
    armedKey = null
    open()
    return
  }
  armedKey = key
  select()
}

interface EditorViewLike {
  state: EditorState
  dispatch: (transaction: Transaction) => void
  focus?: () => void
}

interface CursorEditor {
  setTextCursorPosition(id: string, placement?: 'start' | 'end'): void
}

function editorView(editor: unknown): EditorViewLike | null {
  if (typeof editor !== 'object' || editor === null) return null
  if (!('prosemirrorView' in editor)) return null
  const view = editor.prosemirrorView
  if (typeof view !== 'object' || view === null) return null
  if (!('state' in view) || !('dispatch' in view)) return null
  return view as EditorViewLike
}

function hasCursorApi(editor: unknown): editor is CursorEditor {
  return (
    typeof editor === 'object' &&
    editor !== null &&
    'setTextCursorPosition' in editor &&
    typeof editor.setTextCursorPosition === 'function'
  )
}

/** Select the whole media block without opening its detail page. */
export function selectEditorBlock(editor: unknown, blockId: string): boolean {
  if (hasCursorApi(editor)) {
    try {
      editor.setTextCursorPosition(blockId, 'end')
      return true
    } catch {
      // Fall through to the ProseMirror selection, which also works for
      // atomic blocks that cannot host a text cursor.
    }
  }
  const view = editorView(editor)
  if (!view) return false
  let position: number | null = null
  view.state.doc.descendants((node, offset) => {
    if (position !== null) return false
    if (node.type.name === 'blockContainer' && node.attrs.id === blockId) {
      position = offset
      return false
    }
    return true
  })
  if (position === null) return false
  try {
    view.dispatch(
      view.state.tr.setSelection(NodeSelection.create(view.state.doc, position)),
    )
    view.focus?.()
    return true
  } catch {
    return false
  }
}

/** Select a block's content node (e.g. an atomic result block) for highlighting. */
export function selectEditorBlockNode(editor: unknown, blockId: string): boolean {
  const view = editorView(editor)
  if (!view) return false
  let position: number | null = null
  view.state.doc.descendants((node, offset) => {
    if (position !== null) return false
    if (node.type.name === 'blockContainer' && node.attrs.id === blockId) {
      position = offset + 1
      return false
    }
    return true
  })
  if (position === null) return false
  try {
    view.dispatch(
      view.state.tr.setSelection(NodeSelection.create(view.state.doc, position)),
    )
    return true
  } catch {
    return false
  }
}
