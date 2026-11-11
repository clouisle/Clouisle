import {
  BlockNoteSchema,
  defaultBlockSpecs,
  type PartialBlock,
} from '@blocknote/core'

import { embedBlockSpec } from './embed-view'
import { authenticatedMediaBlockSpecs } from './media-specs'
import { mediaRowSpec } from './media-row'

const documentBlockSpecs = {
  ...defaultBlockSpecs,
  ...authenticatedMediaBlockSpecs,
  mediaRow: mediaRowSpec,
  embed: embedBlockSpec,
} as typeof defaultBlockSpecs

export const SUPPORTED_BLOCK_TYPES = new Set(Object.keys(documentBlockSpecs))

export const documentSchema = BlockNoteSchema.create({
  blockSpecs: documentBlockSpecs,
})

/** Shared-type names used inside the document's Y.Doc. */
export const DOCUMENT_FRAGMENT = 'document-store'
export const DOCUMENT_META_KEY = 'document-meta'

export function unsupportedBlockTypes(
  content?: Record<string, unknown>[],
): string[] {
  const found = new Set<string>()
  const walk = (blocks?: Record<string, unknown>[]) => {
    for (const block of blocks ?? []) {
      const type = block?.type
      if (typeof type === 'string' && type && !SUPPORTED_BLOCK_TYPES.has(type)) {
        found.add(type)
      }
      const children = block?.children
      if (Array.isArray(children)) {
        walk(children as Record<string, unknown>[])
      }
    }
  }
  walk(content)
  return [...found]
}

export function blocksFromDocument(
  content?: Record<string, unknown>[],
): PartialBlock[] {
  return (content ?? []) as unknown as PartialBlock[]
}
