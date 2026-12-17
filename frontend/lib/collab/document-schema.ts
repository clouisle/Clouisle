import {
  BlockNoteSchema,
  defaultBlockSpecs,
  defaultInlineContentSpecs,
  type PartialBlock,
} from '@blocknote/core'

import { embedBlockSpec } from './embed-view'
import { authenticatedMediaBlockSpecs } from './media-specs'
import { mediaRowSpec } from './media-row'
import { agentMentionInlineSpec } from './agent-mention'
import { agentTaskBlockSpec } from './agent-task'
import { mathBlockSpec, mathInlineSpec } from './math'
import { mentionInlineSpec } from './mention'

const documentBlockSpecs = {
  ...defaultBlockSpecs,
  ...authenticatedMediaBlockSpecs,
  mediaRow: mediaRowSpec,
  embed: embedBlockSpec,
  agentTask: agentTaskBlockSpec,
  mathBlock: mathBlockSpec,
} as typeof defaultBlockSpecs

export const SUPPORTED_BLOCK_TYPES = new Set(Object.keys(documentBlockSpecs))

// The custom inline spec is registered at runtime; the cast keeps the rest of
// the editor typed against BlockNote's default inline schema, mirroring how
// custom block specs are declared above. Call sites that insert mentions pass
// the partial inline content through the schema-agnostic entry point.
const documentInlineContentSpecs = {
  ...defaultInlineContentSpecs,
  mention: mentionInlineSpec,
  agentMention: agentMentionInlineSpec,
  mathInline: mathInlineSpec,
} as typeof defaultInlineContentSpecs

export const documentSchema = BlockNoteSchema.create({
  blockSpecs: documentBlockSpecs,
  inlineContentSpecs: documentInlineContentSpecs,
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
