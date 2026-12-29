/**
 * Utility functions to convert backend Message format to frontend ChatMessage format
 * Supports: text, images, files, reasoning, tool calls, RAG context
 */

import type {
  ChatMessage,
  MessagePart,
  TextPart,
  ImagePart,
  FilePart,
  ReasoningPart,
  ToolCallPart,
  ToolResultPart,
  TaskPart,
  SourceDocumentPart,
  SourceUrlPart,
} from '@/components/chat'
import { isSourcePart } from '@/components/chat'
import {
  inferToolResultIsError,
  extractToolCitationSources,
  parseToolResultOutput,
  shouldDisplayMediaResultInBody,
} from '@/lib/utils/tool-result'

/**
 * Backend Message format (from API response)
 */
export interface BackendMessageStep {
  id: string
  role: 'user' | 'assistant' | 'system' | 'tool'
  content: string
  tool_calls?: Array<{
    id: string
    name: string
    display_name?: string
    arguments: Record<string, unknown>
  }> | null
  tool_call_id?: string | null
  tool_name?: string | null
  reasoning_content?: string | null
  duration_ms?: number | null
  created_at: string
  round_index?: number
  round_role?: 'user_input' | 'assistant_final' | 'assistant_step' | 'tool_result' | null
  iteration_index?: number | null
}

export interface BackendMessage {
  id: string
  conversation_id: string
  role: 'user' | 'assistant' | 'system' | 'tool'
  content: string
  // Attachments (for user messages)
  images?: Array<{
    type: string
    url: string
  }> | null
  file_urls?: Array<{
    filename: string
    url: string
    size: number
    mime_type: string
  }> | null
  // Tool calls (for assistant messages)
  tool_calls?: Array<{
    id: string
    name: string
    display_name?: string
    arguments: Record<string, unknown>
  }> | null
  tool_call_id?: string | null
  tool_name?: string | null
  // Reasoning (for assistant messages with CoT)
  reasoning_content?: string | null
  // RAG context
  rag_context?: Array<{
    citation_id?: string
    document_id: string
    document_name: string
    content: string
    kb_id?: string
    kb_name?: string
    score?: number
  }> | null
  // Metadata
  model_used?: string | null
  token_usage?: {
    prompt: number
    completion: number
    cache_read?: number
    cache_creation?: number
    total_input?: number
  } | null
  duration_ms?: number | null
  first_token_ms?: number | null
  is_manually_stopped?: boolean | null
  round_status?: 'completed' | 'steered' | 'output_truncated' | 'max_iterations_reached' | 'manually_stopped' | 'error' | null
  /** Associated AgentRun ID when recorded for this canonical assistant message. */
  run_id?: string | null
  /** Durable BotActivity linked to a task_callback timeline message. */
  linked_activity_id?: string | null
  /** Terminal failure error code/type persisted with the failed run. */
  error_code?: string | null
  /** Terminal failure reason persisted with the failed run. */
  error_message?: string | null
  /** Full operator diagnostic detail (present only on admin / agent log surfaces). */
  error_detail?: string | null
  steps?: BackendMessageStep[] | null
  compression_events?: Array<{ timestamp: string; payload: Record<string, unknown> }> | null
  created_at: string
  // Version info
  parent_id?: string | null
  is_active?: boolean
  version_number?: number
  version_count?: number
}

function appendStoppedPart(parts: MessagePart[]): MessagePart[] {
  return parts.some((part) => part.type === 'stopped') ? parts : [...parts, { type: 'stopped' }]
}

function appendIterationCapReachedPart(parts: MessagePart[]): MessagePart[] {
  return parts.some((part) => part.type === 'iteration-cap-reached')
    ? parts
    : [...parts, { type: 'iteration-cap-reached' }]
}

function appendTruncatedPart(parts: MessagePart[]): MessagePart[] {
  return parts.some((part) => part.type === 'truncated')
    ? parts
    : [...parts, { type: 'truncated' }]
}

/**
 * Per-step reasoning duration. The backend never persisted duration_ms on
 * round step messages (it is always NULL), so fall back to wall-clock deltas:
 * - non-last assistant steps: delta to the NEXT assistant step's created_at
 *   (the immediate next entry is wrong — an assistant step is followed
 *   milliseconds later by its own tool_result);
 * - last assistant step: delta to the round end. The final message is either
 *   created at round end (non-streaming flow) or pre-created at round start
 *   with duration_ms covering the whole round (streaming flow).
 */
function stepReasoningDurationMs(
  step: BackendMessageStep,
  sortedSteps: BackendMessageStep[],
  stepIndex: number,
  message: BackendMessage
): number | undefined {
  if (step.duration_ms != null) return step.duration_ms
  const start = new Date(step.created_at).getTime()
  if (!Number.isFinite(start)) return undefined

  for (let j = stepIndex + 1; j < sortedSteps.length; j++) {
    if (sortedSteps[j].role !== 'assistant') continue
    const end = new Date(sortedSteps[j].created_at).getTime()
    if (!Number.isFinite(end) || end <= start) return undefined
    return end - start
  }

  // Last assistant step: anchor at the round end.
  const finalCreated = new Date(message.created_at).getTime()
  if (!Number.isFinite(finalCreated)) return undefined
  const roundEnd = finalCreated > start
    ? finalCreated
    : message.duration_ms != null
      ? finalCreated + message.duration_ms
      : finalCreated
  if (roundEnd <= start) return undefined
  return roundEnd - start
}

function buildAssistantStepParts(step: BackendMessageStep, durationMs?: number): MessagePart[] {
  const parts: MessagePart[] = []

  if (step.reasoning_content) {
    parts.push({
      type: 'reasoning',
      text: step.reasoning_content,
      state: 'done',
      duration: durationMs,
    } as ReasoningPart)
  }

  if (step.content) {
    parts.push({
      type: 'text',
      text: step.content,
      state: 'done',
    } as TextPart)
  }

  if (step.tool_calls && Array.isArray(step.tool_calls)) {
    for (const tc of step.tool_calls) {
      parts.push({
        type: 'tool-call',
        toolCallId: tc.id,
        toolName: tc.name,
        toolDisplayName: tc.display_name,
        input: tc.arguments || {},
        state: 'done',
      } as ToolCallPart)
    }
  }

  return parts
}
function appendToolResultCitations(parts: MessagePart[]): MessagePart[] {
  const knownSourceIds = new Set(
    parts.filter(isSourcePart).map((part) => part.sourceId).filter(Boolean)
  )
  const citationParts: Array<SourceUrlPart | SourceDocumentPart> = []
  for (const part of parts) {
    if (part.type !== 'tool-result') continue
    for (const source of extractToolCitationSources(part.toolName, part.output)) {
      if (knownSourceIds.has(source.citationId)) continue
      knownSourceIds.add(source.citationId)
      if (source.type === 'url' && source.url) {
        citationParts.push({
          type: 'source-url',
          sourceId: source.citationId,
          url: source.url,
          title: source.title,
          snippet: source.content,
        })
      } else if (source.type === 'document') {
        citationParts.push({
          type: 'source-document',
          sourceId: source.citationId,
          documentId: source.documentId,
          documentName: source.title,
          content: source.content || '',
          metadata: source.metadata,
        })
      }
    }
  }
  return citationParts.length > 0 ? [...parts, ...citationParts] : parts
}

/** Stable key for deduplicating citation source parts across split segments. */
function citationSourceKey(part: SourceUrlPart | SourceDocumentPart): string {
  if (part.sourceId) return `id:${part.sourceId}`
  return part.type === 'source-url'
    ? `url:${part.url}`
    : `document:${part.documentId ?? part.documentName ?? part.content}`
}

interface LegacySteeringCut {
  step: BackendMessageStep
  /**
   * Index into the assistant parts where the steering step sits. Resolved
   * from created_at once all assistant parts are built.
   */
  partIndex: number
}

function isLegacySteeringStep(step: BackendMessageStep): boolean {
  return (step.role === 'user' || step.round_role === 'user_input')
    && Boolean(step.content?.trim())
}

interface LegacySteeringTimelineItem {
  message?: ChatMessage
  steeringStep?: BackendMessageStep
}

/**
 * Restored legacy steering rows were persisted as user steps nested inside the
 * assistant row. Split the assistant parts at each step boundary so the steer
 * appears where it interrupted the run instead of before the whole row.
 *
 * Parts are built in sorted step order, so a cut index captured while walking
 * the steps stays valid on the finished parts array (final text, reasoning,
 * markers, and citations are all appended after the steps).
 */
function splitAssistantAtLegacySteering(
  message: ChatMessage,
  cuts: LegacySteeringCut[]
): LegacySteeringTimelineItem[] | null {
  if (cuts.length === 0) return null
  const parts = message.parts

  // Assistant part intervals interleaved with the steering steps that followed
  // them. Empty intervals (two steers in a row, or a steer before any assistant
  // part) produce no assistant message. Tool calls and their results are
  // always appended in the same step iteration, so a cut can never split them.
  const intervals: Array<{ start: number; end: number }> = []
  const ordered: LegacySteeringTimelineItem[] = []
  let start = 0
  for (const cut of cuts) {
    const index = Math.min(cut.partIndex, parts.length)
    if (index > start) {
      intervals.push({ start, end: index })
      ordered.push({})
    }
    ordered.push({ steeringStep: cut.step })
    start = index
  }
  if (start < parts.length) {
    intervals.push({ start, end: parts.length })
    ordered.push({})
  }
  if (intervals.length === 0) {
    // The row has no renderable parts of its own (for example only the nested
    // steering steps). Keep the row after the restored steers instead of
    // dropping it inside the split path.
    ordered.push({ message })
    return ordered
  }

  let intervalIndex = 0
  for (const item of ordered) {
    if (item.steeringStep) continue
    const interval = intervals[intervalIndex]
    const isLast = intervalIndex === intervals.length - 1
    item.message = {
      ...message,
      // The final segment keeps the canonical row ID so regenerate, version
      // switching, and scroll anchoring target the real backend message.
      // Earlier synthetic segments get stable IDs so keys survive reloads.
      id: isLast
        ? message.id
        : `${message.id}:legacy-steer-segment-${intervalIndex}`,
      parts: parts.slice(interval.start, interval.end),
      metadata: isLast ? message.metadata : { readOnly: true },
      versionNumber: isLast ? message.versionNumber : undefined,
      versionCount: isLast ? message.versionCount : undefined,
    }
    intervalIndex++
  }
  return ordered
}

function buildLegacySteeringMessage(step: BackendMessageStep): ChatMessage {
  const createdAt = Date.parse(step.created_at)
  return {
    id: step.id,
    role: 'user',
    parts: [{ type: 'text', text: step.content.trim(), state: 'done' } as TextPart],
    createdAt: Number.isFinite(createdAt) ? new Date(createdAt) : undefined,
    // Not a canonical user turn: the edit endpoint branches on row creation
    // time and would keep the already-persisted answer instead of replacing
    // the selected input. Restored rows stay read-only.
    metadata: { readOnly: true },
  }
}

/**
 * Convert a backend Message to a frontend ChatMessage
 * Handles all message parts: text, images, files, reasoning, tool calls, RAG context
 */
export function convertBackendMessage(
  message: BackendMessage,
  legacySteeringCuts?: LegacySteeringCut[]
): ChatMessage | null {
  // Skip tool role messages (they are represented via tool_result parts in assistant messages)
  if (message.role === 'tool' || message.role === 'system') {
    return null
  }

  const hasRenderableAssistantContent = Boolean(
    message.content ||
    message.reasoning_content ||
    (message.tool_calls && message.tool_calls.length > 0) ||
    (message.compression_events && message.compression_events.length > 0) ||
    (message.steps && message.steps.length > 0) ||
    message.is_manually_stopped ||
    message.round_status === 'output_truncated' ||
    message.round_status === 'error'
  )

  if (message.role === 'assistant' && !hasRenderableAssistantContent) {
    return null
  }

  let parts: MessagePart[] = []

  if (message.role === 'user') {
    // User message: text + images + files
    if (message.content) {
      parts.push({
        type: 'text',
        text: message.content,
        state: 'done',
      } as TextPart)
    }

    // Add images
    if (message.images && Array.isArray(message.images)) {
      for (const img of message.images) {
        parts.push({
          type: 'image',
          url: img.url,
        } as ImagePart)
      }
    }

    // Add files
    if (message.file_urls && Array.isArray(message.file_urls)) {
      for (const file of message.file_urls) {
        parts.push({
          type: 'file',
          filename: file.filename,
          url: file.url,
          size: file.size,
          mimeType: file.mime_type,
        } as FilePart)
      }
    }
  } else if (message.role === 'assistant') {
    // Assistant message: step traces first, then final reasoning/text
    // Note: RAG context is stored with user messages and attached in convertBackendMessages()

    const compressionEvents = [...(message.compression_events || [])].sort((a, b) => Date.parse(a.timestamp) - Date.parse(b.timestamp))
    // Compression parts are timestamped, so a steer cut must be able to land
    // after one that precedes it. Boundaries inside a tool call/result pair
    // must not become cuts, which is why only top-level insertions record one.
    const compressionEnds: Array<{ endIndex: number; createdAt: number }> = []
    const appendCompressionBefore = (timestamp: number, allowCut = false) => {
      while (compressionEvents.length && Date.parse(compressionEvents[0].timestamp) <= timestamp) {
        const event = compressionEvents.shift()!
        parts.push({ type: 'task', taskType: 'compression', state: 'completed', info: event.payload })
        if (allowCut) {
          compressionEnds.push({
            endIndex: parts.length,
            createdAt: Date.parse(event.timestamp),
          })
        }
      }
    }
    if (message.steps && Array.isArray(message.steps) && message.steps.length > 0) {
      const sortedSteps = message.steps
        .map((step, index) => ({ step, index }))
        .sort((a, b) => {
          const roundDelta = (a.step.round_index ?? Number.MAX_SAFE_INTEGER)
            - (b.step.round_index ?? Number.MAX_SAFE_INTEGER)
          if (roundDelta !== 0) return roundDelta

          const aCreatedAt = Date.parse(a.step.created_at)
          const bCreatedAt = Date.parse(b.step.created_at)
          if (Number.isFinite(aCreatedAt) && Number.isFinite(bCreatedAt) && aCreatedAt !== bCreatedAt) {
            return aCreatedAt - bCreatedAt
          }
          if (Number.isFinite(aCreatedAt) !== Number.isFinite(bCreatedAt)) {
            return Number.isFinite(aCreatedAt) ? -1 : 1
          }
          return a.index - b.index
        })
        .map(({ step }) => step)

      const toolResultEntries = sortedSteps.flatMap((step, index) => (
        step.role === 'tool' && step.tool_call_id
          ? [{ step, index, consumed: false }]
          : []
      ))
      const takeToolResult = (toolCallId: string, assistantStepIndex: number) => {
        const entry = toolResultEntries.find((candidate) => (
          !candidate.consumed
          && candidate.step.tool_call_id === toolCallId
          && candidate.index > assistantStepIndex
        )) ?? toolResultEntries.find((candidate) => (
          !candidate.consumed && candidate.step.tool_call_id === toolCallId
        ))
        if (!entry) return undefined
        entry.consumed = true
        return entry.step
      }

      // Part boundary at which each assistant step (and the tool result that
      // belongs to it) ends. Legacy steering rows were persisted with a
      // round_index offset, so the sorted step order cannot be trusted to
      // place a steer: resolve its cut from created_at instead.
      const assistantStepEnds: Array<{ endIndex: number; createdAt: number }> = []

      for (let i = 0; i < sortedSteps.length; i++) {
        appendCompressionBefore(Date.parse(sortedSteps[i].created_at), true)
        const step = sortedSteps[i]
        if (step.role !== 'assistant') {
          if (legacySteeringCuts && isLegacySteeringStep(step)) {
            legacySteeringCuts.push({ step, partIndex: parts.length })
          }
          continue
        }
        const stepParts = buildAssistantStepParts(
          step,
          stepReasoningDurationMs(step, sortedSteps, i, message)
        )
        for (const part of stepParts) {
          parts.push(part)
          if (part.type === 'tool-call') {
            const toolResultMsg = takeToolResult(part.toolCallId, i)
            if (toolResultMsg) {
              appendCompressionBefore(Date.parse(toolResultMsg.created_at))
              const parsedOutput = parseToolResultOutput(toolResultMsg.content)
              const isError = inferToolResultIsError(parsedOutput)
              if (part.state !== 'error' && isError) {
                part.state = 'error'
              }
              if (shouldDisplayMediaResultInBody(parsedOutput)) {
                parts.push({
                  type: 'media-result',
                  output: parsedOutput,
                })
              } else {
                parts.push({
                  type: 'tool-result',
                  toolCallId: part.toolCallId,
                  toolName: toolResultMsg.tool_name || part.toolName,
                  output: parsedOutput,
                  isError,
                } as ToolResultPart)
              }
            }
          }
        }
        assistantStepEnds.push({
          endIndex: parts.length,
          createdAt: Date.parse(step.created_at),
        })
      }

      // Trailing compression events are appended after the last step; include
      // them before resolving cuts so a steer that follows them stays after.
      appendCompressionBefore(Infinity, true)

      if (legacySteeringCuts && legacySteeringCuts.length > 0) {
        // A steer belongs after the last assistant step whose created_at
        // precedes it, regardless of the step sort order. Boundaries are
        // monotonically increasing, so this is the last built predecessor's
        // endIndex. Fall back to the sorted position when any timestamp is
        // invalid.
        const stepsEnd = parts.length
        const chronologyEnds = [...assistantStepEnds, ...compressionEnds]
        const canCompareByTime = chronologyEnds.every((entry) => Number.isFinite(entry.createdAt))
        for (const cut of legacySteeringCuts) {
          const steerTime = Date.parse(cut.step.created_at)
          let cutIndex = cut.partIndex
          if (canCompareByTime && Number.isFinite(steerTime)) {
            cutIndex = 0
            for (const entry of chronologyEnds) {
              if (entry.createdAt < steerTime) cutIndex = Math.max(cutIndex, entry.endIndex)
            }
          }
          cut.partIndex = Math.min(cutIndex, stepsEnd)
        }
        // The splitter consumes cuts in array order, and timestamp order can
        // disagree with the legacy sorted-step order. Order by resolved
        // boundary (stable for equal boundaries) so multiple steers render in
        // their true sequence.
        legacySteeringCuts.sort((a, b) => a.partIndex - b.partIndex)
      }
    }
    appendCompressionBefore(Infinity)

    if (message.reasoning_content) {
      parts.push({
        type: 'reasoning',
        text: message.reasoning_content,
        state: 'done',
        duration: message.duration_ms ?? undefined,
      } as ReasoningPart)
    }

    const contentToAdd = message.content

    if (contentToAdd) {
      parts.push({
        type: 'text',
        text: contentToAdd,
        state: 'done',
      } as TextPart)
    }

    if (message.tool_calls && Array.isArray(message.tool_calls)) {
      for (const tc of message.tool_calls) {
        parts.push({
          type: 'tool-call',
          toolCallId: tc.id,
          toolName: tc.name,
          toolDisplayName: tc.display_name,
          input: tc.arguments || {},
          state: 'done',
        } as ToolCallPart)
      }
    }
  }
  if (message.role === 'assistant') {
    parts = appendToolResultCitations(parts)
  }

  let finalParts = parts
  if (message.role === 'assistant' && message.round_status === 'output_truncated') {
    finalParts = appendTruncatedPart(finalParts)
  }
  if (message.role === 'assistant' && message.round_status === 'max_iterations_reached') {
    finalParts = appendIterationCapReachedPart(finalParts)
  }
  if (message.role === 'assistant' && message.is_manually_stopped) {
    finalParts = appendStoppedPart(finalParts)
  }

  // Reconstruct the streaming metadata (usage/timing) from persisted fields so
  // historical messages show the same token-stats popover as fresh ones.
  let metadata: Record<string, unknown> | undefined
  if (message.role === 'assistant') {
    metadata = {
      isManuallyStopped: Boolean(message.is_manually_stopped),
      isError: message.round_status === 'error',
      // Finalized rounds carry a status string; a still-running history row
      // has no round_status yet, which lets the reconnect path tell the two
      // apart. Omit the key rather than emitting null/undefined.
      ...(message.round_status ? { roundStatus: message.round_status } : {}),
      preservedPartialProgress: message.round_status === 'error' && Boolean(
        message.reasoning_content ||
        (message.steps && message.steps.length > 0)
      ),
      errorMessage: message.round_status === 'error'
        ? (message.error_message || message.content || undefined)
        : undefined,
      ...(message.run_id ? { runId: message.run_id } : {}),
      ...(message.round_status === 'error' && message.error_code ? { errorCode: message.error_code } : {}),
      ...(message.round_status === 'error' && message.error_detail ? { errorDetail: message.error_detail } : {}),
    }
    const usage = message.token_usage
      ? {
          prompt_tokens: message.token_usage.prompt ?? 0,
          completion_tokens: message.token_usage.completion ?? 0,
          total_tokens: (message.token_usage.prompt ?? 0) + (message.token_usage.completion ?? 0),
          cache_read_tokens: message.token_usage.cache_read ?? 0,
          cache_creation_tokens: message.token_usage.cache_creation ?? 0,
          total_input_tokens: message.token_usage.total_input ?? message.token_usage.prompt ?? 0,
        }
      : undefined
    if (usage) {
      const durationMs = message.duration_ms
      metadata.usage = usage
      // The renderer types timing.duration_ms as a number; omit the key when
      // the backend did not persist a duration instead of emitting null.
      const timing: Record<string, unknown> = {
        first_token_ms: message.first_token_ms ?? null,
        // tokens_per_second is not persisted; recompute it the same way the
        // streaming message_end event does (round(completion / duration)).
        tokens_per_second: usage.completion_tokens > 0 && durationMs && durationMs > 0
          ? Math.round((usage.completion_tokens / (durationMs / 1000)) * 10) / 10
          : null,
      }
      if (durationMs != null) {
        timing.duration_ms = durationMs
      }
      metadata.timing = timing
    }
  }
  if (message.linked_activity_id) {
    metadata = {
      ...(metadata ?? {}),
      linkedActivityId: message.linked_activity_id,
    }
  }

  return {
    id: message.id,
    role: message.role as 'user' | 'assistant',
    parts: finalParts,
    createdAt: new Date(message.created_at),
    metadata,
    versionNumber: message.version_number,
    versionCount: message.version_count,
  }
}

/**
 * Convert an array of backend messages to frontend ChatMessages
 * Filters out tool and system messages, handles tool results by attaching to previous assistant message
 * RAG context is stored with user messages but displayed with the following assistant response
 */
export function convertBackendMessages(messages: BackendMessage[]): ChatMessage[] {
  const result: ChatMessage[] = []

  // Rounds persisted before mid-run steering split into canonical user messages
  // stored steering text as a noncanonical user step nested in the assistant
  // round. Restore those steps as standalone user messages. Deduplicate by
  // message row ID, never by text: the same text may legitimately be submitted
  // in distinct turns.
  const topLevelMessageIds = new Set(messages.map((message) => message.id))

  // Keep every legacy result so repeated call IDs are consumed by occurrence.
  const toolResults = new Map<string, BackendMessage[]>()
  for (const msg of messages) {
    if (msg.role === 'tool' && msg.tool_call_id) {
      const results = toolResults.get(msg.tool_call_id) ?? []
      results.push(msg)
      toolResults.set(msg.tool_call_id, results)
    }
  }
  const takeLegacyToolResult = (toolCallId: string): BackendMessage | undefined => {
    const results = toolResults.get(toolCallId)
    const result = results?.shift()
    if (results && results.length === 0) toolResults.delete(toolCallId)
    return result
  }

  // Track RAG context and user query to attach to the following assistant message
  let pendingRagContext: BackendMessage['rag_context'] = null
  let pendingRagQuery: string | undefined = undefined
  const aggregateRagContext = (
    contexts: BackendMessage['rag_context']
  ): BackendMessage['rag_context'] => {
    if (!contexts || contexts.length === 0) return contexts

    const map = new Map<string, { ctx: NonNullable<BackendMessage['rag_context']>[number]; contents: string[]; score?: number }>()
    const order: string[] = []

    for (const ctx of contexts) {
      const key = `${ctx.kb_id || ''}:${ctx.document_id || ctx.document_name || ''}`
      if (!map.has(key)) {
        map.set(key, {
          ctx: { ...ctx },
          contents: [],
          score: typeof ctx.score === 'number' ? ctx.score : undefined,
        })
        order.push(key)
      }
      const entry = map.get(key)!
      if (typeof ctx.content === 'string' && ctx.content.trim()) {
        entry.contents.push(ctx.content)
      }
      if (typeof ctx.score === 'number') {
        entry.score = entry.score == null ? ctx.score : Math.max(entry.score, ctx.score)
      }
    }

    return order.map((key) => {
      const entry = map.get(key)!
      return {
        ...entry.ctx,
        score: entry.score,
        content: entry.contents.join('\n\n'),
      }
    })
  }

  // Attach the retrieval context captured from the preceding user row to the
  // assistant response it started. Runs once per assistant row so a legacy
  // steering split cannot attach the same context twice.
  const attachPendingRagContext = (target: ChatMessage) => {
    if (!pendingRagContext || pendingRagContext.length === 0) return
    const sources = pendingRagContext.map((ctx) => ({
      type: 'source-document',
      sourceId: ctx.citation_id || ctx.document_id,
      documentId: ctx.document_id,
      documentName: ctx.document_name,
      content: ctx.content,
      metadata: {
        kb_id: ctx.kb_id,
        kb_name: ctx.kb_name,
        score: ctx.score,
      },
    } as SourceDocumentPart))
    const ragTaskPart: TaskPart = {
      type: 'task',
      taskType: 'rag',
      state: 'completed',
      info: {
        count: sources.length,
        query: pendingRagQuery,
        contexts: pendingRagContext,
      },
    }
    const hasExistingRagTask = target.parts.some(
      (part) => part.type === 'task' && (part as TaskPart).taskType === 'rag'
    )
    const nonSourceParts = target.parts.filter((part) => !isSourcePart(part))
    const existingSources = target.parts.filter(isSourcePart)
    const existingSourceIds = new Set(existingSources.map((s) => s.sourceId).filter(Boolean))
    const deduplicatedSources = sources.filter((s) => !s.sourceId || !existingSourceIds.has(s.sourceId))
    target.parts = [
      ...(hasExistingRagTask ? [] : [ragTaskPart]),
      ...nonSourceParts,
      ...existingSources,
      ...deduplicatedSources,
    ]
    pendingRagContext = null
    pendingRagQuery = undefined
  }

  for (const message of messages) {
    if (message.role === 'tool' || message.role === 'system') {
      continue
    }

    // Capture RAG context from user messages
    if (message.role === 'user' && message.rag_context && Array.isArray(message.rag_context)) {
      pendingRagContext = aggregateRagContext(message.rag_context)
      pendingRagQuery = message.content
    }
    const legacySteeringCuts: LegacySteeringCut[] = []
    const chatMessage = convertBackendMessage(
      message,
      message.role === 'assistant' ? legacySteeringCuts : undefined
    )
    if (!chatMessage) continue

    // Restored rows are deduplicated by message row ID, never by text, so the
    // same text submitted in distinct turns stays visible.
    const activeSteeringCuts: LegacySteeringCut[] = []
    for (const cut of legacySteeringCuts) {
      if (topLevelMessageIds.has(cut.step.id)) continue
      topLevelMessageIds.add(cut.step.id)
      activeSteeringCuts.push(cut)
    }

    // If assistant message, add pending RAG context from previous user message
    if (message.role === 'assistant') {
      // Legacy flat tool-call message compatibility path
      if (
        (!message.steps || message.steps.length === 0) &&
        message.tool_calls &&
        Array.isArray(message.tool_calls)
      ) {
        const partsWithResults: MessagePart[] = []

        for (const part of chatMessage.parts) {
          partsWithResults.push(part)

          if (part.type === 'tool-call') {
            const toolCallPart = part as ToolCallPart
            const toolResultMsg = takeLegacyToolResult(toolCallPart.toolCallId)
            if (toolResultMsg) {
              const parsedOutput = parseToolResultOutput(toolResultMsg.content)
              const isError = inferToolResultIsError(parsedOutput)
              if (toolCallPart.state !== 'error' && isError) {
                toolCallPart.state = 'error'
              }
              if (shouldDisplayMediaResultInBody(parsedOutput)) {
                partsWithResults.push({
                  type: 'media-result',
                  output: parsedOutput,
                })
              } else {
                partsWithResults.push({
                  type: 'tool-result',
                  toolCallId: toolCallPart.toolCallId,
                  toolName: toolResultMsg.tool_name || toolCallPart.toolName,
                  output: parsedOutput,
                  isError,
                } as ToolResultPart)
              }
            }
          }
        }

        chatMessage.parts = partsWithResults
      }

      const timeline = splitAssistantAtLegacySteering(chatMessage, activeSteeringCuts)
      if (timeline) {
        let ragAttached = false
        const segments: ChatMessage[] = []
        for (const item of timeline) {
          if (item.steeringStep) {
            result.push(buildLegacySteeringMessage(item.steeringStep))
            continue
          }
          if (!item.message) continue
          // Retrieval belongs to the initial round, i.e. the first segment.
          if (!ragAttached) {
            attachPendingRagContext(item.message)
            ragAttached = true
          }
          item.message.parts = appendToolResultCitations(item.message.parts)
          segments.push(item.message)
          result.push(item.message)
        }
        // The round's final answer lives in the last segment, but its
        // [[cite:...]] markers still reference the RAG sources attached to the
        // original user turn. The renderer resolves citation sources within a
        // single message, so carry every segment's sources to the later
        // segments (it filters them to the IDs the text actually cites). The
        // retrieval task itself stays on the first segment.
        if (segments.length > 1) {
          const sourcesByKey = new Map<string, SourceUrlPart | SourceDocumentPart>()
          for (const segment of segments) {
            for (const part of segment.parts) {
              if (isSourcePart(part)) sourcesByKey.set(citationSourceKey(part), part)
            }
          }
          for (const segment of segments.slice(1)) {
            const existingKeys = new Set(
              segment.parts.filter(isSourcePart).map((part) => citationSourceKey(part))
            )
            const missingSources = [...sourcesByKey.entries()]
              .filter(([key]) => !existingKeys.has(key))
              .map(([, part]) => part)
            if (missingSources.length > 0) {
              segment.parts = [...segment.parts, ...missingSources]
            }
          }
        }
        continue
      }

      attachPendingRagContext(chatMessage)
      chatMessage.parts = appendToolResultCitations(chatMessage.parts)
    }

    result.push(chatMessage)
  }

  return result
}

/**
 * Type guard to check if an object is a BackendMessage
 */
export function isBackendMessage(obj: unknown): obj is BackendMessage {
  return (
    typeof obj === 'object' &&
    obj !== null &&
    'id' in obj &&
    'role' in obj &&
    'content' in obj
  )
}
