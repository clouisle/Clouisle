import type { BlockNoteEditor } from '@blocknote/core'
import { toast } from 'sonner'

import { getMediaContext } from './media'
import {
  mediaKindFromMime,
  parseMediaRowItems,
  type MediaRowItem,
} from './media-row'
import {
  notifyMediaUploaded,
  uploadErrorMessage,
  uploadFallbackLabel,
  uploadProjectAsset,
} from './media-upload'

export interface TargetBlock {
  id: string
  type: string
  props: Record<string, unknown>
}

export function blockAtCoords(
  editor: BlockNoteEditor,
  x: number,
  y: number,
): TargetBlock | null {
  const view = editor.prosemirrorView
  if (!view) return null
  const position = view.posAtCoords({ left: x, top: y })?.pos
  if (position == null) return null
  const resolved = view.state.doc.resolve(position)
  for (let depth = resolved.depth; depth > 0; depth -= 1) {
    const id = resolved.node(depth).attrs?.id
    if (typeof id === 'string') {
      const block = editor.getBlock(id)
      if (block) return block as unknown as TargetBlock
    }
  }
  return null
}

/** Upload files and place them in one media row (appending to an existing one). */
export async function insertMediaRowFromFiles(
  editor: BlockNoteEditor,
  files: File[],
  target: TargetBlock,
  documentId?: string | null,
): Promise<void> {
  const context = getMediaContext()
  if (!context?.canEdit || !context.projectId || files.length === 0) return

  const results = await Promise.allSettled(
    files.map(file => uploadProjectAsset(context.projectId, file, documentId)),
  )
  const items: MediaRowItem[] = []
  const errors: unknown[] = []
  for (const result of results) {
    if (result.status === 'fulfilled') {
      const asset = result.value
      items.push({
        url: asset.url,
        name: asset.original_name,
        assetId: asset.asset_id,
        mime: asset.content_type,
        kind: mediaKindFromMime(asset.content_type),
        size: asset.size,
      })
    } else {
      errors.push(result.reason)
    }
  }
  if (errors.length > 0) {
    const suffix = errors.length > 1 ? ` (+${errors.length - 1})` : ''
    toast.error(
      `${uploadErrorMessage(errors[0], uploadFallbackLabel())}${suffix}`,
    )
  }
  if (items.length === 0) return

  if (target.type === 'mediaRow') {
    const existing = parseMediaRowItems(target.props.items)
    editor.updateBlock(target.id, {
      props: { items: JSON.stringify([...existing, ...items]) },
    })
  } else {
    const blocks = [
      { type: 'mediaRow', props: { items: JSON.stringify(items) } },
    ]
    editor.insertBlocks(
      blocks as unknown as Parameters<BlockNoteEditor['insertBlocks']>[0],
      target.id,
      'after',
    )
  }
  notifyMediaUploaded()
}
