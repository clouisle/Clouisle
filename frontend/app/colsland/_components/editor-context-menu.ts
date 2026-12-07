/**
 * Right-click target resolution for the Colsland editor menu.
 *
 * The menu acts on the block under the pointer and on the selected text. Both
 * must be resolved from the live DOM at menu-open time: by the time an entry is
 * clicked the browser has already moved or cleared the selection.
 */

/** Innermost block container under a pointer target; null outside the editor. */
export function contextBlockId(target: Element | null): string | null {
  const block = target?.closest('[data-node-type="blockContainer"]')
  return block?.getAttribute('data-id') ?? null
}

interface DocumentPositionView {
  posAtDOM(node: Node, offset: number): number
}

/**
 * Document positions of a DOM selection, or null when it cannot be addressed.
 * A range outside the document (or a collapsed one) has nothing to delete.
 */
export function selectionPositions(
  view: DocumentPositionView,
  range: Range,
): { from: number; to: number } | null {
  try {
    const from = view.posAtDOM(range.startContainer, range.startOffset)
    const to = view.posAtDOM(range.endContainer, range.endOffset)
    return to > from ? { from, to } : null
  } catch {
    return null
  }
}

export interface ContextMediaTarget {
  url: string
  name: string
  mime: string
  assetId: string
}

const MEDIA_CONTENT_TYPES = new Set(['file', 'image', 'video', 'audio'])

/**
 * Source URL of an embed block under the pointer. Embed renders expose it as
 * `data-url`, mirroring the media blocks' contract.
 */
export function embedSourceFromBlock(block: Element | null): string | null {
  if (!block || block.getAttribute('data-content-type') !== 'embed') return null
  const url = (block.getAttribute('data-url') ?? '').trim()
  return url || null
}

/**
 * Media source of a block under the pointer. Custom media renders must expose
 * `data-url`/`data-name`/`data-asset-id`; the menu has no other way to find
 * the file, so a block without them is not offered as viewable media.
 */
export function mediaTargetFromBlock(
  block: Element | null,
): ContextMediaTarget | null {
  if (!block) return null
  const contentType = block.getAttribute('data-content-type') ?? ''
  if (!MEDIA_CONTENT_TYPES.has(contentType)) return null
  const url = block.getAttribute('data-url') ?? ''
  const assetId = block.getAttribute('data-asset-id') ?? ''
  if (!url && !assetId) return null
  const mime =
    contentType === 'image'
      ? 'image/*'
      : contentType === 'video'
        ? 'video/*'
        : contentType === 'audio'
          ? 'audio/*'
          : ''
  return {
    url,
    name: block.getAttribute('data-name') ?? '',
    mime,
    assetId,
  }
}
