'use client'

import { useState, useCallback, useRef, useMemo, useEffect } from 'react'
import { useTranslations } from '@/lib/i18n'
import { convertBackendMessages, type BackendMessage } from '@/lib/utils/message-converter'
import {
  agentsApi,
  publicAgentsApi,
  parseSSEStream,
  type ChatRequest,
  type ChatImageContent,
  type ChatFileContent,
  type ChatFileUrl,
  type MessageVersion,
  type SSEEventType,
  type SSEMessageStart,
  type SSEContentDelta,
  type SSERagContext,
  type SSEMessageEnd,
  type SSEToolCall,
  type SSEToolProgress,
  type SSEToolResult,
  type SSEMediaResult,
} from '@/lib/api'
import type {
  AgentRunAnswerInput,
  AgentRunEventOut,
  AgentRunSnapshot,
  AgentRunStartOut,
  AgentRunStatus,
  AgentRunStatusOut,
  ConversationState,
  WorkflowAssetRef,
} from '@/lib/api/agents'
import type {
  ChatMessage,
  MessagePart,
  TextPart,
  ReasoningPart,
  SourceDocumentPart,
  SourceUrlPart,
  TaskPart,
  ToolCallPart,
  ToolResultPart,
  McpToolCallPart,
  McpToolResultPart,
  MediaResultPart,
} from '@/components/chat'
import { getErrorMessage as getApiErrorMessage } from '@/lib/api/client'
import {
  getPendingAskUserToolCallId as derivePendingAskUserToolCallId,
  getPendingToolApproval,
  type PendingToolApproval,
} from '@/lib/chat/pending-approval'
import { extractToolCitationSources, parseToolResultOutput, shouldDisplayMediaResultInBody } from '@/lib/utils/tool-result'

export type ChatStatus = 'idle' | 'loading' | 'streaming' | 'error'

export interface ChatError {
  code?: number
  message: string
  msgKey?: string  // i18n key for the error message
  quotaType?: string
}

export interface UseChatOptions {
  /** Agent ID */
  agentId: string
  /** Initial conversation ID (for continuing a conversation) */
  conversationId?: string
  /** Variables to pass to the agent */
  variables?: Record<string, unknown>
  /** Callback when conversation ID changes (new conversation created) */
  onConversationChange?: (conversationId: string) => void
  /** Callback when error occurs */
  onError?: (error: ChatError) => void
  /** Callback when message streaming starts */
  onStreamStart?: () => void
  /** Callback when message streaming ends */
  onStreamEnd?: () => void
  /** Injectable chat streaming API (defaults to agentsApi) */
  api?: ChatStreamApi
  /** Initial messages (e.g. embed greeting) */
  initialMessages?: ChatMessage[]
  /** A connected conversation feed signals external changes to this hook. */
  conversationStatePush?: boolean
}

// Re-export for convenience
export type { ChatImageContent, ChatFileContent, ChatFileUrl }

interface ConversationHistory {
  messages: ChatMessage[]
  activeRunId?: string | null
  updatedAt?: string
}

/** Injectable chat streaming API for the platform and API-key embed surfaces. */
export interface ChatStreamApi {
  chatStream(agentId: string, request: ChatRequest): { stream: Promise<Response>; abort: () => void }
  getConversation(conversationId: string): Promise<ConversationHistory>
  getConversationState?(conversationId: string): Promise<ConversationState>
  editMessageStream(agentId: string, messageId: string, content: string): { stream: Promise<Response>; abort: () => void }
  regenerateStream(agentId: string, messageId: string, variables: Record<string, unknown>): { stream: Promise<Response>; abort: () => void }
  getMessageVersions(agentId: string, messageId: string): Promise<MessageVersion[]>
  switchMessageVersion(agentId: string, messageId: string, versionId: string): Promise<void>
  startRun?(agentId: string, request: ChatRequest): Promise<AgentRunStartOut>
  streamRun?(agentId: string, runId: string, afterSequence?: number, knownSequence?: number, streamEpoch?: string): { stream: Promise<Response>; abort: () => void }
  getRunStatus?(agentId: string, runId: string): Promise<AgentRunStatusOut>
  getRunSnapshot?(agentId: string, runId: string): Promise<AgentRunSnapshot>
  getRunEvents?(agentId: string, runId: string, afterSequence?: number): Promise<AgentRunEventOut[]>
  postRunInput?(
    agentId: string,
    runId: string,
    body: { delivery: 'steer' | 'follow_up' | 'auto'; content?: string; request_id?: string }
  ): Promise<AgentRunStatusOut>
  postRunAnswer?(agentId: string, runId: string, body: AgentRunAnswerInput): Promise<AgentRunStatusOut>
  stopRun?(agentId: string, runId: string): Promise<AgentRunStatusOut>
}


const defaultChatApi: ChatStreamApi = {
  chatStream: (agentId, request) => agentsApi.chatStream(agentId, request),
  startRun: agentsApi.startRun
    ? (agentId, request) => agentsApi.startRun!(agentId, request)
    : undefined,
  streamRun: agentsApi.streamRun
    ? (agentId, runId, afterSequence, knownSequence, streamEpoch) =>
      streamEpoch
        ? agentsApi.streamRun!(agentId, runId, afterSequence, knownSequence, streamEpoch)
        : knownSequence
          ? agentsApi.streamRun!(agentId, runId, afterSequence, knownSequence)
          : agentsApi.streamRun!(agentId, runId, afterSequence)
    : undefined,
  getConversation: async (conversationId) => {
    const data = await agentsApi.getConversation(conversationId)
    return { messages: convertBackendMessages(data.messages as BackendMessage[]), activeRunId: data.active_run_id, updatedAt: data.updated_at }
  },
  getConversationState: agentsApi.getConversationState
    ? (conversationId) => agentsApi.getConversationState!(conversationId)
    : undefined,
  editMessageStream: (agentId, messageId, content) => agentsApi.editMessageStream(agentId, messageId, content),
  regenerateStream: (agentId, messageId, variables) => agentsApi.regenerateStream(agentId, messageId, variables),
  getMessageVersions: (agentId, messageId) => agentsApi.getMessageVersions(agentId, messageId),
  switchMessageVersion: async (agentId, messageId, versionId) => {
    await agentsApi.switchMessageVersion(agentId, messageId, versionId)
  },
  getRunStatus: (agentId, runId) => publicAgentsApi.getRunStatus(agentId, runId),
  getRunSnapshot: (agentId, runId) => publicAgentsApi.getRunSnapshot(agentId, runId),
  getRunEvents: (agentId, runId, afterSequence) => publicAgentsApi.getRunEvents(agentId, runId, afterSequence),
  postRunInput: (agentId, runId, body) => publicAgentsApi.postRunInput(agentId, runId, body),
  postRunAnswer: (agentId, runId, body) => publicAgentsApi.postRunAnswer(agentId, runId, body),
  stopRun: (agentId, runId) => publicAgentsApi.stopRun(agentId, runId),
}

export interface UseChatReturn {
  /** Current messages */
  messages: ChatMessage[]
  /** Current status */
  status: ChatStatus
  /** Current error (if any) */
  error: ChatError | null
  /** Current conversation ID */
  conversationId: string | null
  /** Whether currently loading or streaming */
  isLoading: boolean
  /** Whether currently streaming */
  isStreaming: boolean
  /** Durable run identity when the active stream is backed by AgentRun. */
  runId: string | null
  /** Latest server-authoritative run status. */
  runStatus: AgentRunStatus | null
  /** Tool call id of the ask_user interaction the server is waiting on. */
  pendingAskUserToolCallId: string | null
  /** Durable tool execution the server is waiting to have approved. */
  pendingToolApproval: PendingToolApproval | null
  /** Currently queued inputs (e.g. user instructions) waiting to be accepted by the run */
  pendingRunInputs: Array<{ content: string; requestId: string }>
  sendMessage: (message: string, images?: ChatImageContent[], fileUrls?: ChatFileUrl[], variableAssetIds?: string[], workflowAssetRefs?: WorkflowAssetRef[]) => Promise<void>
  /** Submit one structured answer result for the waiting ask_user interaction. */
  submitAskUser: (toolCallId: string, answer: Omit<AgentRunAnswerInput, 'tool_call_id'>) => Promise<void>
  /** Regenerate (retry) a message by ID */
  regenerate: (messageId: string) => Promise<void>
  /** Edit a user message and regenerate the downstream response */
  editMessage: (messageId: string, content: string) => Promise<void>
  /** Switch to a different version of a message */
  switchVersion: (messageId: string, versionIndex: number) => Promise<void>
  /** Stop current streaming run after the server emits its terminal event. */
  stop: () => Promise<void>
  /** Replay buffered events for the current conversation's active run. */
  reconnect: () => void
  refreshConversationState: () => void
  /** Record history already loaded by the page so discovery never refetches it. */
  primeConversationState: (conversationId: string, state: ConversationHistory) => void
  /** Reset chat (clear messages and conversation) */
  reset: () => void
  /** Set messages (for loading history) */
  setMessages: React.Dispatch<React.SetStateAction<ChatMessage[]>>
  /** Set conversation ID (for loading history) */
  setConversationId: React.Dispatch<React.SetStateAction<string | null>>
}

/**
 * Hook for managing chat state with an agent
 */
export function useChat(options: UseChatOptions): UseChatReturn {
  const {
    agentId,
    conversationId: initialConversationId,
    variables = {},
    onConversationChange,
    onError,
    onStreamStart,
    onStreamEnd,
    api: overrideApi,
    initialMessages = [],
    conversationStatePush = false,
  } = options

  const api = useMemo(() => overrideApi ?? defaultChatApi, [overrideApi])
  const runApi = useMemo(() => {
    const useDefaultRunControls = api === defaultChatApi
    return {
      startRun: api.startRun?.bind(api),
      streamRun: api.streamRun?.bind(api),
      getRunStatus: api.getRunStatus?.bind(api) ?? (useDefaultRunControls ? publicAgentsApi.getRunStatus : undefined),
      getRunSnapshot: api.getRunSnapshot?.bind(api) ?? (useDefaultRunControls ? publicAgentsApi.getRunSnapshot : undefined),
      getRunEvents: api.getRunEvents?.bind(api) ?? (useDefaultRunControls ? publicAgentsApi.getRunEvents : undefined),
      postRunInput: api.postRunInput?.bind(api) ?? (useDefaultRunControls ? publicAgentsApi.postRunInput : undefined),
      postRunAnswer: api.postRunAnswer?.bind(api) ?? (useDefaultRunControls ? publicAgentsApi.postRunAnswer : undefined),
      stopRun: api.stopRun?.bind(api) ?? (useDefaultRunControls ? publicAgentsApi.stopRun : undefined),
    }
  }, [api])

  const tError = useTranslations('errors')
  const tAuth = useTranslations('auth')
  const [messages, setMessages] = useState<ChatMessage[]>(initialMessages)
  const [status, setStatus] = useState<ChatStatus>('idle')
  const [error, setError] = useState<ChatError | null>(null)
  const [conversationId, setConversationIdState] = useState<string | null>(initialConversationId ?? null)
  const [runId, setRunId] = useState<string | null>(null)
  const [runStatus, setRunStatus] = useState<AgentRunStatus | null>(null)
  const [pendingAskUserToolCallId, setPendingAskUserToolCallIdState] = useState<string | null>(null)
  const [pendingToolApproval, setPendingToolApproval] = useState<PendingToolApproval | null>(null)

  const messagesRef = useRef(messages)
  messagesRef.current = messages
  const statusRef = useRef<ChatStatus>(status)
  const conversationIdRef = useRef<string | null>(conversationId)
  const runIdRef = useRef<string | null>(null)
  const runStatusRef = useRef<AgentRunStatus | null>(null)
  const pendingAskUserToolCallIdRef = useRef<string | null>(null)
  const lastSequenceRef = useRef(0)
  const knownSequenceRef = useRef(0)
  const streamEpochRef = useRef<string | null>(null)
  const appliedSequenceKeysRef = useRef(new Set<string>())
  const subscriptionAbortRef = useRef<(() => void) | null>(null)
  // Tracks whether a content subscription is currently consuming events, as
  // opposed to a session left on screen after its stream failed or ended.
  const subscriptionLiveRef = useRef(false)
  // onStreamEnd settles one run, not one assistant round. Steering opens a
  // second session for the same run, so remember which streams already ended.
  const endedStreamKeysRef = useRef(new Set<string>())
  const abortRef = useRef<(() => void) | null>(null)
  const connectionEpochRef = useRef(0)
  const reconnectGenerationRef = useRef(0)
  const subscriptionGenerationRef = useRef(0)
  const previousConversationRef = useRef<string | null>(conversationId)
  const activeRunConversationRef = useRef<string | null>(conversationId)
  const activeSessionRef = useRef<AssistantStreamSession | null>(null)
  const sessionsByRunRef = useRef(new Map<string, AssistantStreamSession>())
  const sessionsByMessageRef = useRef(new Map<string, AssistantStreamSession>())
  const replayedFinishedMessageIdsRef = useRef(new Set<string>())
  const replayRebuildMessageRef = useRef<string | null>(null)
  const pendingRunInputsRef = useRef<PendingRunInput[]>([])
  const flushPendingInputsRef = useRef<(runId: string) => void>(() => undefined)
  const [pendingInputsState, setPendingInputsState] = useState<Array<{ content: string; requestId: string }>>([])
  const terminalRunsRef = useRef(new Set<string>())
  const runStartWaiterRef = useRef<RunStartWaiter | null>(null)

  const streamingStateRef = useRef<StreamingState>(emptyStreamingState())
  const scheduledStreamingFlushRef = useRef<
    | { id: number; type: 'frame' }
    | { id: ReturnType<typeof setTimeout>; type: 'timeout' }
    | null
  >(null)

  const isLoading = status === 'loading' || status === 'streaming'
  const isStreaming = status === 'streaming'

  const setCurrentStatus = useCallback((next: ChatStatus) => {
    statusRef.current = next
    setStatus(next)
  }, [])

  const setCurrentRunStatus = useCallback((next: AgentRunStatus | null) => {
    runStatusRef.current = next
    setRunStatus(next)
  }, [])

  const setPendingAskUserToolCallId = useCallback((next: string | null) => {
    pendingAskUserToolCallIdRef.current = next
    setPendingAskUserToolCallIdState(next)
  }, [])


  const resolveRunEnd = useCallback((targetRunId: string) => {
    terminalRunsRef.current.add(targetRunId)
  }, [])
  const resolveRunStart = useCallback((session: AssistantStreamSession, nextRunId: string) => {
    const waiter = runStartWaiterRef.current
    if (!waiter || waiter.session !== session) return
    waiter.resolve(nextRunId)
    runStartWaiterRef.current = null
  }, [])

  const setConversationId = useCallback((next: React.SetStateAction<string | null>) => {
    setConversationIdState((current) => {
      const resolved = typeof next === 'function'
        ? (next as (value: string | null) => string | null)(current)
        : next
      conversationIdRef.current = resolved
      return resolved
    })
  }, [])

  const cancelScheduledStreamingFlush = useCallback(() => {
    const scheduled = scheduledStreamingFlushRef.current
    if (!scheduled) return
    if (scheduled.type === 'frame') {
      window.cancelAnimationFrame(scheduled.id)
    } else {
      globalThis.clearTimeout(scheduled.id)
    }
    scheduledStreamingFlushRef.current = null
  }, [])

  const resetStreamingState = useCallback(() => {
    streamingStateRef.current = emptyStreamingState()
  }, [])

  const storeRunSnapshot = useCallback((conversation = activeRunConversationRef.current) => {
    const activeRunId = runIdRef.current
    if (!agentId || !conversation || !activeRunId) return
    saveRunSnapshot(agentId, conversation, {
      runId: activeRunId,
      lastSequence: Math.max(lastSequenceRef.current, knownSequenceRef.current),
      ...(streamEpochRef.current ? { streamEpoch: streamEpochRef.current } : {}),
    })
  }, [agentId])

  const clearStoredRunSnapshot = useCallback((conversation = activeRunConversationRef.current) => {
    if (!agentId || !conversation) return
    removeRunSnapshot(agentId, conversation)
  }, [agentId])

  const trackRun = useCallback((nextRunId: string, conversation?: string | null) => {
    if (runIdRef.current !== nextRunId) {
      runIdRef.current = nextRunId
      lastSequenceRef.current = 0
      knownSequenceRef.current = 0
      streamEpochRef.current = null
      appliedSequenceKeysRef.current.clear()
      replayedFinishedMessageIdsRef.current.clear()
      endedStreamKeysRef.current.clear()
      setRunId(nextRunId)
    }
    if (conversation) {
      activeRunConversationRef.current = conversation
    }
    for (const pending of pendingRunInputsRef.current) {
      if (!pending.runId) pending.runId = nextRunId
    }
    queueMicrotask(() => {
      if (runIdRef.current === nextRunId) flushPendingInputsRef.current(nextRunId)
    })
  }, [])

  const syncStreamingState = useCallback((session: AssistantStreamSession) => {
    streamingStateRef.current = {
      assistantMessageId: session.displayMessageId,
      visibleMessageId: session.displayMessageId,
      backendMessageId: session.backendMessageId,
      segments: session.state.segments,
      reasoningBlocks: session.state.reasoningBlocks,
      currentReasoningIndex: session.state.currentReasoningIndex,
      ragSources: session.state.ragSources,
      taskState: session.state.taskState,
    }
  }, [])

  const renderSession = useCallback((session: AssistantStreamSession, streaming: boolean, endData?: SSEMessageEnd) => {
    const messageId = session.displayMessageId
    if (!messageId) return
    const parts = buildMessageParts(
      session.state.segments,
      session.state.ragSources,
      streaming
    )
    setMessages((previous) => {
      const message = previous.find((item) => item.id === messageId)
      const next: ChatMessage = {
        ...(message ?? { id: messageId, role: 'assistant', createdAt: new Date() }),
        parts,
        metadata: {
          ...message?.metadata,
          ...(streaming
            ? { isLoading: true }
            : {
                isLoading: false,
                isManuallyStopped: false,
                isError: false,
                errorMessage: undefined,
                preservedPartialProgress: undefined,
                ...(endData ? { usage: endData.usage, timing: endData.timing } : {}),
              }),
        },
      }
      return message ? previous.map((item) => item.id === messageId ? next : item) : [...previous, next]
    })
  }, [])

  const scheduleSessionRender = useCallback((session: AssistantStreamSession) => {
    if (scheduledStreamingFlushRef.current) return
    const flush = () => {
      scheduledStreamingFlushRef.current = null
      renderSession(session, true)
    }
    if (typeof window !== 'undefined' && 'requestAnimationFrame' in window) {
      const id = window.requestAnimationFrame(flush)
      scheduledStreamingFlushRef.current = { id, type: 'frame' }
      return
    }
    const id = globalThis.setTimeout(flush, 16)
    scheduledStreamingFlushRef.current = { id, type: 'timeout' }
  }, [renderSession])

  const ensureSession = useCallback((
    messageId: string | null,
    runIdForSession?: string,
    regeneratedSourceId?: string | null,
    canonicalVersion?: { versionNumber?: number | null; versionCount?: number | null },
  ) => {
    const existingMessage = messageId ? messagesRef.current.find((message) => message.id === messageId) : undefined
    const regeneratedSource = !existingMessage && regeneratedSourceId
      ? messagesRef.current.find((message) => message.id === regeneratedSourceId && message.role === 'assistant')
      : undefined
    const lastMessage = messagesRef.current[messagesRef.current.length - 1]
    const adoptablePlaceholderId = !existingMessage
      && runIdForSession
      && lastMessage?.role === 'assistant'
      && (lastMessage.id === `assistant-run-${runIdForSession}` || (lastMessage.metadata?.isLoading && lastMessage.parts.length === 0))
      ? lastMessage.id
      : null

    const adoptedMessage = adoptablePlaceholderId ? lastMessage : existingMessage
    const effectiveDisplayId = adoptablePlaceholderId ?? messageId
    const resolvedVersionNumber = adoptedMessage?.versionNumber ?? canonicalVersion?.versionNumber
    const resolvedVersionCount = adoptedMessage?.versionCount ?? canonicalVersion?.versionCount
    const sessionConversationId = activeRunConversationRef.current ?? conversationIdRef.current

    if (messageId) {
      const existingByMessage = sessionsByMessageRef.current.get(messageId)
      if (existingByMessage && (!runIdForSession || existingByMessage.runId === runIdForSession)) {
        existingByMessage.reloadAfterTerminal = true
        if (sessionConversationId) existingByMessage.conversationId = sessionConversationId
        if (resolvedVersionNumber != null) existingByMessage.versionNumber = resolvedVersionNumber
        if (resolvedVersionCount != null) existingByMessage.versionCount = resolvedVersionCount
        activeSessionRef.current = existingByMessage
        if (runIdForSession) sessionsByRunRef.current.set(runIdForSession, existingByMessage)
        syncStreamingState(existingByMessage)
        return existingByMessage
      }
    }

    let inheritedReloadAfterTerminal = true
    if (runIdForSession) {
      const existing = sessionsByRunRef.current.get(runIdForSession)
      if (existing) {
        inheritedReloadAfterTerminal = Boolean(existing.reloadAfterTerminal)
        const isNextRound = Boolean(
          messageId
          && existing.backendMessageId
          && existing.backendMessageId !== messageId
          && existing.receivedMessageEnd
        )
        if (!isNextRound && (!messageId || !existing.backendMessageId || existing.backendMessageId === messageId)) {
          existing.reloadAfterTerminal = true
          if (sessionConversationId) existing.conversationId = sessionConversationId
          if (effectiveDisplayId && existing.displayMessageId !== effectiveDisplayId) {
            existing.displayMessageId = effectiveDisplayId
          }
          if (messageId && existing.backendMessageId !== messageId) {
            existing.backendMessageId = messageId
          }
          if (resolvedVersionNumber != null) existing.versionNumber = resolvedVersionNumber
          if (resolvedVersionCount != null) existing.versionCount = resolvedVersionCount
          if (adoptedMessage && existing.state.segments.length === 0 && adoptedMessage.parts.length > 0) {
            existing.state = createAssistantStreamStateFromParts(adoptedMessage.parts)
          }
          if (messageId) sessionsByMessageRef.current.set(messageId, existing)
          activeSessionRef.current = existing
          syncStreamingState(existing)
          return existing
        }
      }
    }

    if (!effectiveDisplayId) return null

    const session: AssistantStreamSession = {
      mode: 'reconnect',
      displayMessageId: effectiveDisplayId,
      backendMessageId: messageId,
      keepDisplayIdOnStart: Boolean(adoptablePlaceholderId),
      reloadAfterTerminal: inheritedReloadAfterTerminal,
      state: adoptedMessage ? createAssistantStreamStateFromParts(adoptedMessage.parts) : createAssistantStreamState(),
      versionNumber: resolvedVersionNumber ?? 1,
      versionCount: resolvedVersionCount ?? 1,
      receivedTerminalEvent: false,
      receivedMessageEnd: false,
      endNotified: false,
      runId: runIdForSession,
      conversationId: sessionConversationId ?? undefined,
    }
    setMessages((previous) => {
      if (!previous.some((message) => message.id === effectiveDisplayId)) {
        if (regeneratedSource) {
          return previous.map((message) => message.id === regeneratedSource.id
            ? {
                ...message,
                id: effectiveDisplayId,
                parts: [],
                versionNumber: resolvedVersionNumber ?? undefined,
                versionCount: resolvedVersionCount ?? undefined,
                metadata: { isLoading: true, isManuallyStopped: false },
              }
            : message)
        }
        return [...previous, {
          id: effectiveDisplayId,
          role: 'assistant',
          parts: [],
          ...(resolvedVersionNumber != null ? { versionNumber: resolvedVersionNumber } : {}),
          ...(resolvedVersionCount != null ? { versionCount: resolvedVersionCount } : {}),
          createdAt: new Date(),
          metadata: { isLoading: true, isManuallyStopped: false },
        }]
      }
      return previous.map((message) => (
        message.id === effectiveDisplayId
          ? {
              ...message,
              ...(resolvedVersionNumber != null ? { versionNumber: resolvedVersionNumber } : {}),
              ...(resolvedVersionCount != null ? { versionCount: resolvedVersionCount } : {}),
              metadata: { ...message.metadata, isLoading: true, isManuallyStopped: false },
            }
          : message
      ))
    })
    activeSessionRef.current = session
    if (runIdForSession) sessionsByRunRef.current.set(runIdForSession, session)
    if (messageId) sessionsByMessageRef.current.set(messageId, session)
    syncStreamingState(session)
    return session
  }, [syncStreamingState])

  const initialConversationRef = useRef<string | null>(initialConversationId ?? null)
  const loadedHistory = useRef<{
    conversationId: string
    updatedAt?: string
    activeRunId?: string | null
  } | null>(null)
  const reloadConversationMessages = useCallback(async (
    targetConversationId = conversationIdRef.current,
    isCurrent?: () => boolean,
    prefetched?: ConversationHistory,
    preserveTransientState = true,
  ): Promise<ChatMessage[] | undefined> => {
    if (!targetConversationId) return
    const {
      messages: convertedMessages,
      updatedAt,
      activeRunId,
    } = prefetched ?? await api.getConversation(targetConversationId)
    if (isCurrent && !isCurrent()) return
    if (updatedAt && conversationIdRef.current === targetConversationId) {
      loadedHistory.current = { conversationId: targetConversationId, updatedAt, activeRunId }
    }
    const currentById = new Map(messagesRef.current.map((message) => [message.id, message]))
    const transientKeys = ['runId', 'errorCode', 'errorMessage', 'errorDetail', 'preservedPartialProgress', 'isManuallyStopped', 'runInputState', 'runInputKind', 'runInputSequence']
    const nextMessages = convertedMessages.map((message) => {
      const previous = currentById.get(message.id)
      if (!preserveTransientState) {
        if (previous && areChatMessagesEqual(previous, message)) return previous
        return message
      }
      if (!previous?.metadata) {
        if (previous && areChatMessagesEqual(previous, message)) return previous
        return message
      }
      // A recovery placeholder is not authoritative: let an error reported by
      // the reloaded history row win instead of copying the placeholder over it.
      const previousIsRecoveryOnly = previous.metadata.runRecoveryUnavailable === true
      const transientMetadata = Object.fromEntries(
        transientKeys
          .filter((key) => {
            if (previousIsRecoveryOnly && (key === 'errorMessage' || key === 'errorCode' || key === 'errorDetail')) return false
            const value = previous.metadata?.[key]
            return value !== undefined && value !== false && value !== null
          })
          .map((key) => [key, previous.metadata?.[key]])
      )
      if (previous.metadata.isError === true && !previousIsRecoveryOnly) transientMetadata.isError = true
      const resolvedMessage = Object.keys(transientMetadata).length > 0
        ? { ...message, metadata: { ...message.metadata, ...transientMetadata } }
        : message
      if (previous && areChatMessagesEqual(previous, resolvedMessage)) return previous
      return resolvedMessage
    })
    if (preserveTransientState) {
      for (const previous of messagesRef.current) {
        const failedRunConversationId = previous.metadata?.failedRunConversationId
        if (previous.id.startsWith('assistant-run-') && failedRunConversationId !== targetConversationId) continue
        const failedRunAnchorMessageId = previous.metadata?.failedRunAnchorMessageId
        const anchorIndex = typeof failedRunAnchorMessageId === 'string'
          ? convertedMessages.findIndex((message) => message.id === failedRunAnchorMessageId)
          : -1
        const branchStillCurrent = anchorIndex === convertedMessages.length - 1
          || (typeof failedRunAnchorMessageId !== 'string' && convertedMessages.length === 0)
        const belongsToTargetRun = previous.id.startsWith('assistant-run-')
          && failedRunConversationId === targetConversationId
          && branchStillCurrent
        if (
          previous.metadata?.isError
          && !nextMessages.some((message) => message.id === previous.id)
          && (isValidUUID(previous.id) || belongsToTargetRun)
        ) {
          nextMessages.push(previous)
        }
      }
    }
    if (
      nextMessages.length === messagesRef.current.length &&
      nextMessages.every((msg, idx) => msg === messagesRef.current[idx])
    ) {
      return nextMessages
    }
    setMessages(nextMessages)
    return nextMessages
  }, [api])

  const notifyStreamEnd = useCallback((session: AssistantStreamSession) => {
    if (session.endNotified) return
    session.endNotified = true
    const streamKey = session.runId ?? session.displayMessageId
    if (streamKey) {
      if (endedStreamKeysRef.current.has(streamKey)) return
      endedStreamKeysRef.current.add(streamKey)
    }
    onStreamEnd?.()
  }, [onStreamEnd])

  const finishAssistantMessage = useCallback((session: AssistantStreamSession, data: SSEMessageEnd = {} as SSEMessageEnd) => {
    cancelScheduledStreamingFlush()
    finalizeStreamingState(session.state)
    const endData = data as SSEMessageEnd & { version_number?: number; version_count?: number }
    const previousMessageId = session.displayMessageId
    const nextMessageId = session.keepDisplayIdOnStart && session.backendMessageId
      ? session.backendMessageId
      : session.displayMessageId
    if (!previousMessageId || !nextMessageId) return

    session.versionNumber = endData.version_number ?? session.versionNumber
    session.versionCount = endData.version_count ?? session.versionCount
    const parts = buildMessageParts(
      session.state.segments,
      session.state.ragSources,
      false
    )
    setMessages((previous) => previous.map((message) => (
      message.id === previousMessageId
        ? {
            ...message,
            id: nextMessageId,
            parts,
            versionNumber: session.versionNumber,
            versionCount: session.versionCount,
            metadata: {
              ...message.metadata,
              isLoading: false,
              isManuallyStopped: false,
              isError: false,
              errorMessage: undefined,
              preservedPartialProgress: undefined,
              usage: endData.usage,
              timing: endData.timing,
            },
          }
        : message
    )))
    session.displayMessageId = nextMessageId
    session.receivedMessageEnd = true
    session.receivedTerminalEvent = true
    syncStreamingState(session)
  }, [cancelScheduledStreamingFlush, syncStreamingState])

  const markAssistantStopped = useCallback((session: AssistantStreamSession) => {
    cancelScheduledStreamingFlush()
    finalizeStreamingState(session.state)
    const messageId = session.displayMessageId || session.backendMessageId
    if (!messageId) return
    const stoppedParts = appendStoppedPart(buildMessageParts(
      session.state.segments,
      session.state.ragSources,
      false
    ))
    setMessages((previous) => previous.map((message) => (
      message.id === messageId
        ? {
            ...message,
            parts: stoppedParts,
            metadata: { ...message.metadata, isLoading: false, isManuallyStopped: true },
          }
        : message
    )))
    session.receivedTerminalEvent = true
    syncStreamingState(session)
  }, [cancelScheduledStreamingFlush, syncStreamingState])

  const markAssistantError = useCallback((session: AssistantStreamSession, chatError: ChatError) => {
    cancelScheduledStreamingFlush()
    if (session.state.taskState.compression === 'running') {
      session.state.taskState.compression = 'error'
      updateLatestTimelineTask(session.state.segments, 'compression', 'error')
    }
    const messageId = session.displayMessageId || session.backendMessageId
    const errorText = getErrorMessage(chatError, tError, tAuth)
    const { parts, preservedProgress } = buildErroredMessageParts({
      ...session.state,
      errorText,
    })
    const failedRunContext = messageId?.startsWith('assistant-run-')
      ? {
          failedRunConversationId: session.conversationId,
          failedRunAnchorMessageId: [...messagesRef.current].reverse().find((message) => message.role === 'user')?.id,
        }
      : {}
    if (messageId) {
      setMessages((previous) => previous.map((message) => (
        message.id === messageId
          ? {
              ...message,
              parts,
              metadata: {
                ...message.metadata,
                isLoading: false,
                isError: true,
                errorMessage: errorText,
                errorCode: chatError.code,
                ...(chatError.msgKey === 'runRecoveryUnavailable' ? { runRecoveryUnavailable: true } : {}),
                ...(session.runId ? { runId: session.runId } : {}),
                preservedPartialProgress: preservedProgress,
                ...failedRunContext,
              },
            }
          : message
      )))
    }
    session.receivedTerminalEvent = true
    syncStreamingState(session)
  }, [cancelScheduledStreamingFlush, syncStreamingState, tAuth, tError])

  const reconcileOptimisticUserMessage = useCallback((
    session: AssistantStreamSession,
    persistedUserMessageId: string,
  ) => {
    const optimisticUserMessageId = session.optimisticUserMessageId
    if (!optimisticUserMessageId) return

    session.optimisticUserMessageId = persistedUserMessageId
    setMessages((previous) => previous.map((message) => {
      if (message.id !== optimisticUserMessageId) return message
      const metadata = { ...message.metadata }
      delete metadata.pendingPersistence
      return {
        ...message,
        id: persistedUserMessageId,
        metadata: Object.keys(metadata).length > 0 ? metadata : undefined,
      }
    }))
  }, [])

  const clearSessionsForRun = useCallback((targetRunId: string) => {
    sessionsByRunRef.current.delete(targetRunId)
    for (const [msgId, mappedSession] of sessionsByMessageRef.current.entries()) {
      if (mappedSession.runId === targetRunId) {
        sessionsByMessageRef.current.delete(msgId)
      }
    }
    replayedFinishedMessageIdsRef.current.clear()
  }, [])

  const markRunInputAccepted = useCallback((data: Record<string, unknown>) => {
    const kind = data.kind === 'follow_up' ? 'follow_up' : 'steer'
    const content = typeof data.content === 'string' ? data.content : ''
    const requestId = typeof data.request_id === 'string' ? data.request_id : undefined
    const requestIds = Array.isArray(data.request_ids)
      ? data.request_ids.filter((value): value is string => typeof value === 'string')
      : []
    const userMessageId = typeof data.user_message_id === 'string' ? data.user_message_id : undefined
    const nextAssistantMessageId = typeof data.message_id === 'string' ? data.message_id : undefined
    const createdAtRaw = typeof data.created_at === 'string' ? data.created_at : undefined

    const acceptedRequestIds = new Set(requestIds)
    if (requestId) acceptedRequestIds.add(requestId)
    const pendingBefore = pendingRunInputsRef.current
    const pendingAfter = pendingBefore.filter((input) => (
      input.requestId && acceptedRequestIds.size > 0
        ? !acceptedRequestIds.has(input.requestId)
        : !(input.kind === kind && input.content === content)
    ))
    if (pendingAfter.length !== pendingBefore.length) {
      pendingRunInputsRef.current = pendingAfter
      setPendingInputsState(pendingRunInputsRef.current.map((i) => ({ content: i.content, requestId: i.requestId })))
    }

    if (!content.trim()) return

    const resolvedUserId = userMessageId
      ?? (requestId ? `user-input-${requestId}` : `user-input-${kind}-${typeof data.sequence === 'number' || typeof data.sequence === 'string' ? String(data.sequence) : String(Date.now())}`)

    setMessages((previous) => {
      if (previous.some((msg) => msg.id === resolvedUserId)) {
        return previous
      }
      const parsedDate = createdAtRaw ? new Date(createdAtRaw) : new Date()
      const createdAt = Number.isNaN(parsedDate.getTime()) ? new Date() : parsedDate
      const nextUserMessage: ChatMessage = {
        id: resolvedUserId,
        role: 'user',
        parts: [{ type: 'text', text: content }],
        createdAt,
      }
      if (nextAssistantMessageId) {
        const assistantIdx = previous.findIndex((msg) => msg.id === nextAssistantMessageId)
        if (assistantIdx >= 0) {
          return [
            ...previous.slice(0, assistantIdx),
            nextUserMessage,
            ...previous.slice(assistantIdx),
          ]
        }
      }
      return [...previous, nextUserMessage]
    })
  }, [setMessages])

  const reconcileResyncedRun = useCallback(async (targetRunId: string | null) => {
    const targetConversationId = activeRunConversationRef.current
    if (!targetConversationId) return
    // The recovery belongs to the run that resynced. If the user starts a new
    // run in this conversation while the detail request is in flight, that run
    // owns the transcript, cursor, and status; this stale response must not
    // overwrite them.
    const observedRunId = runIdRef.current
    const isCurrent = () => (
      conversationIdRef.current === targetConversationId
      && runIdRef.current === observedRunId
    )
    let detail: ConversationHistory
    try {
      detail = await api.getConversation(targetConversationId)
    } catch {
      return
    }
    if (!isCurrent()) return
    if (targetRunId && detail.activeRunId === targetRunId) {
      // The run is still active but its prefix cannot be replayed. Keep the
      // recovery error and run identity; the feed's terminal update triggers
      // another authoritative read.
      return
    }
    try {
      await reloadConversationMessages(targetConversationId, isCurrent, detail)
    } catch {
      return
    }
    if (!isCurrent()) return
    if (targetRunId) clearSessionsForRun(targetRunId)
    if (!targetRunId || runIdRef.current === targetRunId) {
      runIdRef.current = null
      setRunId(null)
      setCurrentRunStatus(null)
      if (targetRunId) {
        // Clear only the recovery placeholder. A run failure reported by the
        // authoritative history row keeps its error marker.
        setMessages((previous) => previous.map((message) => (
          message.metadata?.runId === targetRunId && message.metadata?.runRecoveryUnavailable === true
            ? {
                ...message,
                metadata: {
                  ...message.metadata,
                  runRecoveryUnavailable: undefined,
                  isError: false,
                  errorMessage: undefined,
                  errorCode: undefined,
                },
              }
            : message
        )))
      }
    }
    clearStoredRunSnapshot(targetConversationId)
    setPendingAskUserToolCallId(null)
    setPendingToolApproval(null)
    setCurrentStatus('idle')
    setError(null)
  }, [
    api,
    clearSessionsForRun,
    clearStoredRunSnapshot,
    reloadConversationMessages,
    setCurrentRunStatus,
    setCurrentStatus,
    setPendingAskUserToolCallId,
  ])

  const applyIncomingEvent = useCallback((rawEvent: { event: string; data: unknown }, providedSession?: AssistantStreamSession) => {
    const event = normalizeStreamEvent(rawEvent)
    if (event.event === 'resync_required') {
      const session = providedSession ?? activeSessionRef.current
      const recoveryError: ChatError = { message: tError('runRecoveryUnavailable'), msgKey: 'runRecoveryUnavailable' }
      if (session) markAssistantError(session, recoveryError)
      setError(recoveryError)
      onError?.(recoveryError)
      setCurrentStatus('idle')
      subscriptionAbortRef.current?.()
      subscriptionAbortRef.current = null
      subscriptionLiveRef.current = false
      activeSessionRef.current = null
      void reconcileResyncedRun(session?.runId ?? runIdRef.current)
      return
    }
    const eventMessageId = event.envelope?.message_id ?? getEventMessageId(event)
    let session = (eventMessageId ? sessionsByMessageRef.current.get(eventMessageId) : undefined)
      ?? providedSession
      ?? (event.envelope?.run_id ? sessionsByRunRef.current.get(event.envelope.run_id) : undefined)
      ?? activeSessionRef.current
    const envelope = event.envelope

    if (envelope) {
      const rawEnvelope = envelope as unknown as Record<string, unknown>
      const eventEpoch = typeof rawEnvelope.stream_epoch === 'string'
        ? String(rawEnvelope.stream_epoch)
        : null
      // Only an epoch change within the same run is a recovery condition.
      // A new run legitimately starts with a fresh epoch before trackRun has
      // reset the previous run's state.
      const isTrackedRun = runIdRef.current !== null && runIdRef.current === envelope.run_id
      if (isTrackedRun && eventEpoch && streamEpochRef.current && eventEpoch !== streamEpochRef.current) {
        const recoveryError: ChatError = { message: tError('runRecoveryUnavailable'), msgKey: 'runRecoveryUnavailable' }
        if (session) markAssistantError(session, recoveryError)
        setError(recoveryError)
        subscriptionAbortRef.current?.()
        subscriptionLiveRef.current = false
        return
      }
      const currentRunId = runIdRef.current
      if (currentRunId && currentRunId !== envelope.run_id) {
        lastSequenceRef.current = 0
        appliedSequenceKeysRef.current.clear()
      }
      trackRun(envelope.run_id)
      if (eventEpoch) streamEpochRef.current = eventEpoch
      const sequenceKey = `${envelope.run_id}:${envelope.sequence}`
      if (appliedSequenceKeysRef.current.has(sequenceKey)) return
      if (lastSequenceRef.current !== 0 && envelope.sequence <= lastSequenceRef.current) return
      appliedSequenceKeysRef.current.add(sequenceKey)
      lastSequenceRef.current = Math.max(lastSequenceRef.current, envelope.sequence)
      knownSequenceRef.current = Math.max(knownSequenceRef.current, envelope.sequence)
      if (session) {
        session.runId = envelope.run_id
        sessionsByRunRef.current.set(envelope.run_id, session)
        activeSessionRef.current = session
        resolveRunStart(session, envelope.run_id)
      }
    } else if (event.event === 'run_start') {
      const eventRunId = typeof event.data === 'object' && event.data && typeof (event.data as Record<string, unknown>).run_id === 'string'
        ? (event.data as Record<string, unknown>).run_id as string
        : null
      if (eventRunId) {
        trackRun(eventRunId)
        if (session) {
          session.runId = eventRunId
          sessionsByRunRef.current.set(eventRunId, session)
          resolveRunStart(session, eventRunId)
        }
      }
    }

    if (session?.runId) resolveRunStart(session, session.runId)

    const data = (event.data && typeof event.data === 'object' ? event.data : {}) as Record<string, unknown>
    if (event.event === 'run_start' || event.event === 'run_status') {
      const nextStatus = data.status as AgentRunStatus | undefined
      if (nextStatus) {
        setCurrentRunStatus(nextStatus)
        if (isActiveRunStatus(nextStatus)) {
          setCurrentStatus('streaming')
        } else if (nextStatus === 'waiting') {
          setCurrentStatus('idle')
        }
      }
      if (nextStatus === 'waiting') {
        const pendingId = typeof data.pending_tool_call_id === 'string'
          ? data.pending_tool_call_id
          : null
        const pendingInput = data.pending_tool_input
          && typeof data.pending_tool_input === 'object'
          && !Array.isArray(data.pending_tool_input)
          ? Object.fromEntries(Object.entries(data.pending_tool_input))
          : null
        const pendingState = {
          status: 'waiting',
          pending_tool_call_id: pendingId,
          pending_tool_name: typeof data.pending_tool_name === 'string' ? data.pending_tool_name : null,
          pending_tool_input: pendingInput,
        }
        // Approval-bound pauses reuse pending_tool_* but are not answerable.
        const approval = getPendingToolApproval(pendingState)
        setPendingToolApproval(approval)
        const askUserId = approval ? null : derivePendingAskUserToolCallId(pendingState)
        setPendingAskUserToolCallId(askUserId)
        if (askUserId) {
          const targetSession = session ?? activeSessionRef.current
          if (targetSession && markSegmentAskUserPending(targetSession.state, askUserId)) {
            syncStreamingState(targetSession)
            renderSession(targetSession, true)
          }
        }
      } else {
        setPendingAskUserToolCallId(null)
        setPendingToolApproval(null)
      }
      storeRunSnapshot()
      return
    }

    if (event.event === 'input_accepted') {
      markRunInputAccepted(data)
      storeRunSnapshot()
      return
    }

    if (eventMessageId && replayedFinishedMessageIdsRef.current.has(eventMessageId)) {
      storeRunSnapshot()
      return
    }

    if (!session && eventMessageId) {
      session = ensureSession(eventMessageId, envelope?.run_id)
    }

    if (event.event === 'message_start') {
      const startData = {
        ...data,
        ...(eventMessageId ? { message_id: eventMessageId } : {}),
      } as SSEMessageStart & {
        edited_message_id?: string
        edited_version_number?: number
        edited_version_count?: number
        version_number?: number
        version_count?: number
      }
      if (
        session
        && eventMessageId
        && session.backendMessageId
        && session.backendMessageId !== eventMessageId
      ) {
        if (session.receivedMessageEnd) {
          session = ensureSession(eventMessageId, envelope?.run_id ?? session.runId)
        } else {
          const existingLoaded = messagesRef.current.find((message) => message.id === eventMessageId)
          if (existingLoaded && !existingLoaded.metadata?.isLoading) {
            replayedFinishedMessageIdsRef.current.add(eventMessageId)
            storeRunSnapshot()
            return
          }
          session = ensureSession(eventMessageId, envelope?.run_id ?? session.runId)
        }
      }
      if (!session) return
      // A cursor stored on its own cannot describe the in-memory projection.
      // When replay starts from the beginning, replace the active message's
      // persisted partial projection instead of appending its deltas twice.
      if (eventMessageId && replayRebuildMessageRef.current === eventMessageId) {
        replayRebuildMessageRef.current = null
        session.state = createAssistantStreamState()
        session.receivedMessageEnd = false
        session.receivedTerminalEvent = false
        syncStreamingState(session)
        renderSession(session, true)
      }
      const startVersionNumber = typeof startData.version_number === 'number' ? startData.version_number : undefined
      const startVersionCount = typeof startData.version_count === 'number' ? startData.version_count : undefined
      if (startVersionNumber !== undefined) session.versionNumber = startVersionNumber
      if (startVersionCount !== undefined) session.versionCount = startVersionCount
      const nextConversationId = startData.conversation_id
      if (nextConversationId) {
        session.conversationId = nextConversationId
        activeRunConversationRef.current = nextConversationId
        if (conversationIdRef.current !== nextConversationId) {
          setConversationId(nextConversationId)
          onConversationChange?.(nextConversationId)
        }
      }
      if (startData.user_message_id) {
        reconcileOptimisticUserMessage(session, startData.user_message_id)
      }
      const sourceMessageId = session.sourceMessageId
      if (sourceMessageId && startData.edited_message_id) {
        setMessages((previous) => previous.map((message) => (
          message.id === sourceMessageId
            ? {
                ...message,
                id: startData.edited_message_id ?? message.id,
                versionNumber: startData.edited_version_number ?? message.versionNumber,
                versionCount: startData.edited_version_count ?? message.versionCount,
              }
            : message
        )))
        session.sourceMessageId = startData.edited_message_id
      }
      if (startData.message_id) {
        const nextMessageId = startData.message_id
        session.backendMessageId = nextMessageId
        sessionsByMessageRef.current.set(nextMessageId, session)
        if (!session.keepDisplayIdOnStart) {
          const previousMessageId = session.displayMessageId
          session.displayMessageId = nextMessageId
          setMessages((previous) => {
            if (!previousMessageId) {
              return previous.some((message) => message.id === nextMessageId)
                ? previous
                : [...previous, {
                    id: nextMessageId,
                    role: 'assistant',
                    parts: [],
                    ...(startVersionNumber !== undefined ? { versionNumber: startVersionNumber } : {}),
                    ...(startVersionCount !== undefined ? { versionCount: startVersionCount } : {}),
                    createdAt: new Date(),
                    metadata: { isLoading: true, isManuallyStopped: false },
                  }]
            }
            return previous.map((message) => (
              message.id === previousMessageId
                ? {
                    ...message,
                    id: nextMessageId,
                    ...(startVersionNumber !== undefined ? { versionNumber: startVersionNumber } : {}),
                    ...(startVersionCount !== undefined ? { versionCount: startVersionCount } : {}),
                  }
                : message
            ))
          })
        } else if ((startVersionNumber !== undefined || startVersionCount !== undefined) && session.displayMessageId) {
          const targetDisplayId = session.displayMessageId
          setMessages((previous) => previous.map((message) => (
            message.id === targetDisplayId
              ? {
                  ...message,
                  ...(startVersionNumber !== undefined ? { versionNumber: startVersionNumber } : {}),
                  ...(startVersionCount !== undefined ? { versionCount: startVersionCount } : {}),
                }
              : message
          )))
        }
      }
      syncStreamingState(session)
      storeRunSnapshot()
      return
    }

    if (event.event === 'message_end') {
      if (session) finishAssistantMessage(session, data as unknown as SSEMessageEnd)
      storeRunSnapshot()
      return
    }

    if (event.event === 'error') {
      if (session) {
        const chatError: ChatError = {
          code: typeof data.code === 'number' ? data.code : undefined,
          message: typeof data.msg === 'string' ? data.msg : '',
          quotaType: typeof data.quota_type === 'string' ? data.quota_type : undefined,
        }
        onError?.(chatError)
        markAssistantError(session, chatError)
      }
      storeRunSnapshot()
      return
    }

    if (event.event === 'run_end') {
      const terminalStatus = data.status as AgentRunStatus | undefined
      const terminalRunId = envelope?.run_id ?? runIdRef.current
      const terminalSession = (eventMessageId ? sessionsByMessageRef.current.get(eventMessageId) : undefined)
        ?? (terminalRunId ? sessionsByRunRef.current.get(terminalRunId) : undefined)
        ?? session
        ?? (eventMessageId ? ensureSession(eventMessageId, envelope?.run_id) : null)
      if (terminalSession) {
        const terminalConversationId = terminalSession.conversationId
        if (terminalStatus === 'stopped') {
          markAssistantStopped(terminalSession)
        } else if (terminalStatus === 'failed' || terminalStatus === 'interrupted') {
          if (terminalStatus === 'interrupted' || !terminalSession.receivedTerminalEvent) {
            markAssistantError(terminalSession, {
              message: typeof data.msg === 'string' ? data.msg : 'Run failed',
            })
          }
        } else if (!terminalSession.receivedMessageEnd) {
          finishAssistantMessage(terminalSession)
        }
        if (terminalSession.reloadAfterTerminal && terminalConversationId && terminalStatus !== 'failed' && terminalStatus !== 'interrupted') {
          void reloadConversationMessages(
            terminalConversationId,
            () => conversationIdRef.current === terminalConversationId,
          ).catch(() => undefined)
        }
        notifyStreamEnd(terminalSession)
      }

      if (terminalStatus) setCurrentRunStatus(terminalStatus)
      if (terminalRunId) {
        resolveRunEnd(terminalRunId)
        clearStoredRunSnapshot()
        clearSessionsForRun(terminalRunId)
        if (activeSessionRef.current === terminalSession) activeSessionRef.current = null
      }
      setPendingAskUserToolCallId(null)
      setPendingToolApproval(null)
      setCurrentStatus('idle')
      if (!envelope || envelope.run_id === runIdRef.current) {
        runIdRef.current = null
        setRunId(null)
        subscriptionLiveRef.current = false
      }
      resetStreamingState()
      return
    }

    if (!session) return
    const changed = applyAssistantStreamEvent(session.state, { event: event.event, data: event.data })
    syncStreamingState(session)
    if (changed) {
      if (event.event === 'content_delta' || event.event === 'reasoning_delta') {
        scheduleSessionRender(session)
      } else {
        renderSession(session, true)
      }
    }
    storeRunSnapshot()
  }, [
    ensureSession,
    finishAssistantMessage,
    markAssistantError,
    markAssistantStopped,
    markRunInputAccepted,
    notifyStreamEnd,
    onConversationChange,
    onError,
    reconcileResyncedRun,
    reconcileOptimisticUserMessage,
    reloadConversationMessages,
    renderSession,
    resetStreamingState,
    scheduleSessionRender,
    setConversationId,
    setCurrentRunStatus,
    setCurrentStatus,
    setPendingAskUserToolCallId,
    storeRunSnapshot,
    syncStreamingState,
    trackRun,
    resolveRunEnd,
    resolveRunStart,
    clearSessionsForRun,
    clearStoredRunSnapshot,
    tError,
  ])

  const startSubscription = useCallback((targetRunId: string, retryAttempt = 0) => {
    subscriptionAbortRef.current?.()
    const subscriptionGeneration = ++subscriptionGenerationRef.current
    subscriptionLiveRef.current = true
    let cancelled = false
    let timer: NodeJS.Timeout | number | null = null
    let streamAbort: (() => void) | null = null
    let receivedEvent = false
    const isCurrentSubscription = () => (
      !cancelled
      && subscriptionGenerationRef.current === subscriptionGeneration
      && runIdRef.current === targetRunId
    )
    const scheduleRetry = () => {
      if (!isCurrentSubscription() || !isReconnectableRunStatus(runStatusRef.current)) return
      const attempt = receivedEvent ? 0 : retryAttempt
      const delay = Math.min(30000, 1000 * 2 ** Math.min(attempt, 5))
      timer = globalThis.setTimeout(() => {
        timer = null
        if (isCurrentSubscription()) startSubscription(targetRunId, attempt + 1)
      }, delay * (0.8 + Math.random() * 0.4))
    }
    const reconcileAfterDisconnect = async (finalReadAttempt = 0) => {
      if (!isCurrentSubscription()) return
      try {
        const current = await runApi.getRunStatus?.(agentId, targetRunId)
        if (!isCurrentSubscription()) return
        if (current && !isReconnectableRunStatus(current.status)) {
          const targetConversationId = activeRunConversationRef.current
          const session = sessionsByRunRef.current.get(targetRunId) ?? activeSessionRef.current
          const isCurrent = () => isCurrentSubscription() && conversationIdRef.current === targetConversationId
          setCurrentRunStatus(current.status)
          if (session && (current.status === 'failed' || current.status === 'interrupted')) {
            markAssistantError(session, { message: current.error_message || 'Run failed' })
          } else if (session && current.status === 'stopped') {
            markAssistantStopped(session)
          }
          if (targetConversationId && current.status !== 'failed' && current.status !== 'interrupted') {
            try {
              await reloadConversationMessages(targetConversationId, isCurrent)
            } catch {
              // A partial reply or loading placeholder must not become final
              // just because the closing history read failed. Retry it on a
              // bounded backoff, preserving the cursor and session meanwhile.
              if (!isCurrentSubscription()) return
              if (finalReadAttempt < 3) {
                timer = globalThis.setTimeout(() => {
                  timer = null
                  if (isCurrentSubscription()) void reconcileAfterDisconnect(finalReadAttempt + 1)
                }, 500 * 2 ** finalReadAttempt)
                return
              }
              setCurrentStatus('idle')
              return
            }
          }
          if (!isCurrent()) return
          if (session) notifyStreamEnd(session)
          clearStoredRunSnapshot(targetConversationId)
          clearSessionsForRun(targetRunId)
          activeSessionRef.current = null
          runIdRef.current = null
          setRunId(null)
          setPendingAskUserToolCallId(null)
          setPendingToolApproval(null)
          setCurrentStatus('idle')
          resetStreamingState()
          return
        }
      } catch {
        // The stream may still be alive while the status endpoint is unavailable.
      }
      scheduleRetry()
    }
    subscriptionAbortRef.current = () => {
      cancelled = true
      subscriptionLiveRef.current = false
      if (timer) globalThis.clearTimeout(timer)
      timer = null
      streamAbort?.()
      streamAbort = null
    }

    if (runApi.streamRun) {
      try {
        const source = streamEpochRef.current
          ? runApi.streamRun(
            agentId,
            targetRunId,
            lastSequenceRef.current,
            knownSequenceRef.current,
            streamEpochRef.current,
          )
          : knownSequenceRef.current > 0
            ? runApi.streamRun(agentId, targetRunId, lastSequenceRef.current, knownSequenceRef.current)
            : runApi.streamRun(agentId, targetRunId, lastSequenceRef.current)
        streamAbort = source.abort
        const consumeSubscription = async () => {
          try {
            const response = await source.stream
            if (!isCurrentSubscription()) return
            if (!response.ok) throw new Error(`Run stream failed (${response.status})`)
            for await (const event of parseSSEStream(response)) {
              if (!isCurrentSubscription()) return
              receivedEvent = true
              applyIncomingEvent(event)
            }
            if (isCurrentSubscription()) subscriptionLiveRef.current = false
            await reconcileAfterDisconnect()
          } catch {
            if (isCurrentSubscription()) subscriptionLiveRef.current = false
            await reconcileAfterDisconnect()
          }
        }
        void consumeSubscription()
        return
      } catch {
        // Fall through to replay polling when a custom stream adapter cannot subscribe.
      }
    }

    const poll = async () => {
      if (!isCurrentSubscription() || !runApi.getRunEvents) return
      try {
        const events = await runApi.getRunEvents(agentId, targetRunId, lastSequenceRef.current)
        if (!isCurrentSubscription()) return
        for (const event of events) {
          if (!isCurrentSubscription()) return
          applyIncomingEvent({ event: event.type, data: event })
        }
      } catch {
        // Keep the durable run alive. The next focus or polling turn retries the replay endpoint.
      }
      if (!isCurrentSubscription()) return
      if (!isReconnectableRunStatus(runStatusRef.current)) {
        subscriptionLiveRef.current = false
        return
      }
      timer = globalThis.setTimeout(() => {
        timer = null
        if (isCurrentSubscription()) void poll()
      }, 1000)
    }

    void poll()
  }, [agentId, applyIncomingEvent, clearSessionsForRun, clearStoredRunSnapshot, markAssistantError, markAssistantStopped, notifyStreamEnd, reloadConversationMessages, resetStreamingState, runApi, setCurrentRunStatus, setCurrentStatus, setPendingAskUserToolCallId])

  const disconnectLocalSubscription = useCallback(() => {
    connectionEpochRef.current += 1
    reconnectGenerationRef.current += 1
    subscriptionGenerationRef.current += 1
    subscriptionLiveRef.current = false
    subscriptionAbortRef.current?.()
    subscriptionAbortRef.current = null
    abortRef.current?.()
    abortRef.current = null
    cancelScheduledStreamingFlush()
  }, [cancelScheduledStreamingFlush])

  const reconnectToRun = useCallback(async (
    targetConversationId = conversationIdRef.current,
    checkState = false,
    trustPrimedHistory = false,
  ) => {
    const generation = ++reconnectGenerationRef.current
    if (!agentId || !targetConversationId || !runApi.getRunStatus) return
    const currentRunId = activeRunConversationRef.current === targetConversationId
      ? runIdRef.current
      : null
    const primed = trustPrimedHistory && loadedHistory.current?.conversationId === targetConversationId
      ? loadedHistory.current
      : null
    let stored: StoredRunSnapshot | null = currentRunId
      ? { runId: currentRunId, lastSequence: lastSequenceRef.current, streamEpoch: streamEpochRef.current }
      : primed
        ? (primed.activeRunId ? { runId: primed.activeRunId, lastSequence: 0 } : null)
        : getStoredRunSnapshot(agentId, targetConversationId)
    if (!stored) {
      const isCurrent = () => reconnectGenerationRef.current === generation
        && conversationIdRef.current === targetConversationId
        && (!checkState || (!runIdRef.current && statusRef.current === 'idle'))
      if (primed) {
        // The page just loaded this inactive conversation, so a switch needs
        // no extra status round trip.
        return
      }
      if (
        initialConversationRef.current === targetConversationId
        && loadedHistory.current?.conversationId !== targetConversationId
      ) {
        // Consumers without a page-level history loader (the run page) pass
        // the initial conversation as an option and expect it hydrated once.
        try {
          await reloadConversationMessages(targetConversationId, isCurrent)
        } catch {
          return
        }
        if (!isCurrent()) return
      }
      if (!api.getConversationState) {
        // Legacy adapter without a state endpoint: fall back to the detail,
        // which remains the only way to discover the conversation's run.
        try {
          const conversation = await api.getConversation(targetConversationId)
          if (!isCurrent()) return
          await reloadConversationMessages(targetConversationId, isCurrent, conversation)
          if (!isCurrent() || !conversation.activeRunId) return
          stored = { runId: conversation.activeRunId, lastSequence: 0 }
        } catch {
          return
        }
      } else {
        // Discovery is a status read, never a second history load: the page
        // has already fetched (and primed) this conversation's messages.
        try {
          const state = await api.getConversationState(targetConversationId)
          if (!isCurrent()) return
          if (!state.active_run_id) {
            const loaded = loadedHistory.current
            const stale = !loaded
              || loaded.conversationId !== targetConversationId
              || Boolean(state.updated_at && loaded.updatedAt !== state.updated_at)
            if (checkState && stale) {
              try {
                await reloadConversationMessages(targetConversationId, isCurrent)
              } catch {
                return
              }
              if (!isCurrent()) return
            }
            if (state.updated_at && loadedHistory.current?.conversationId !== targetConversationId) {
              loadedHistory.current = {
                conversationId: targetConversationId,
                updatedAt: state.updated_at,
                activeRunId: state.active_run_id,
              }
            }
            return
          }
          stored = { runId: state.active_run_id, lastSequence: 0 }
        } catch {
          return
        }
      }
    }

    // If a live session is already active and streaming for this exact run,
    // don't create a duplicate placeholder.  This happens when the
    // startRun-triggered setConversationId fires the conversationId effect
    // before any SSE events have populated sessionsByRunRef.  We intentionally
    // check only activeSessionRef here (not sessionsByRunRef) so that a
    // legitimate switch-back to this conversation still reconnects after the
    // session was cleared during the outward switch.
    if (activeSessionRef.current?.runId === stored.runId && subscriptionLiveRef.current) return

    // sessionStorage contains only a cursor, not the state it describes.
    // Rebuild from the buffered beginning whenever the previous session has
    // been detached. Retrying a still-connected session keeps its live state.
    clearSessionsForRun(stored.runId)
    trackRun(stored.runId, targetConversationId)
    const isCurrentReconnect = () => (
      reconnectGenerationRef.current === generation
      && conversationIdRef.current === targetConversationId
      && activeRunConversationRef.current === targetConversationId
      && runIdRef.current === stored.runId
    )
    // The snapshot cursor covers acknowledgments that the history read may not
    // contain yet. Recover the acknowledged steering rounds before advancing,
    // otherwise their user messages never render and stay queued forever.
    const recoverPendingRunInputs = async (targetRunId: string, throughSequence: number): Promise<boolean> => {
      const pendingIds = new Set(
        pendingRunInputsRef.current
          .map((input) => input.requestId)
          .filter((requestId): requestId is string => Boolean(requestId)),
      )
      if (pendingIds.size === 0) return true
      const readRunEvents = runApi.getRunEvents
      if (!readRunEvents) return false
      try {
        const events = await readRunEvents(agentId, targetRunId, 0)
        // The user may switch conversations while the log read is in flight.
        // Applying the acknowledgment afterwards would insert this run's user
        // message into the newly selected conversation's transcript.
        if (!isCurrentReconnect()) return false
        for (const event of events) {
          if (event.sequence > throughSequence) continue
          if (event.type !== 'input_accepted') continue
          const payload = event.payload ?? {}
          const acknowledged = [
            ...(Array.isArray(payload.request_ids) ? payload.request_ids : []),
            payload.request_id,
          ].filter((value): value is string => typeof value === 'string')
          if (!acknowledged.some((requestId) => pendingIds.has(requestId))) continue
          markRunInputAccepted({ ...payload, sequence: event.sequence })
          for (const requestId of acknowledged) pendingIds.delete(requestId)
        }
      } catch {
        return false
      }
      return pendingIds.size === 0
    }
    let snapshot: AgentRunSnapshot | null = null
    if (runApi.getRunSnapshot) {
      try {
        snapshot = await runApi.getRunSnapshot(agentId, stored.runId)
      } catch {
        snapshot = null
      }
    }
    if (!isCurrentReconnect()) return
    if (snapshot) {
      if (snapshot.parts?.some((part: Record<string, unknown>) => part.type === '__resync_required__')) {
        const recoveryError: ChatError = { message: tError('runRecoveryUnavailable'), msgKey: 'runRecoveryUnavailable' }
        setError(recoveryError)
        onError?.(recoveryError)
        setCurrentStatus('idle')
        return
      }
      // The snapshot restores only the assistant projection. Bring history
      // up to the snapshot boundary first; otherwise advancing the cursor
      // past an input_accepted event would lose a steering round committed
      // after the page loaded history.
      let historyMessages: ChatMessage[] | undefined
      try {
        historyMessages = await reloadConversationMessages(targetConversationId, isCurrentReconnect)
      } catch {
        // Replaying from zero below still recovers the accepted round.
      }
      if (!isCurrentReconnect()) return
      const historyReconciled = historyMessages !== undefined
      // History was read after the snapshot, so a persisted row for the
      // snapshot's message is the final reply only when its round is finalized.
      // A still-running round also has a persisted row (with a null/undefined
      // roundStatus); overlaying it would drop text committed between the two
      // reads once the cursor advances. The worker can complete between the
      // reads, so a finalized row wins over the partial snapshot.
      const snapshotMessagePersisted = Boolean(
        snapshot.message_id
        && historyMessages?.some((message) => {
          if (message.id !== snapshot.message_id || message.metadata?.isLoading === true) return false
          const roundStatus = message.metadata?.roundStatus
          return typeof roundStatus === 'string' && roundStatus.length > 0
        }),
      )
      const snapshotParts = messagePartsFromRunSnapshot(snapshot)
      if (!snapshotMessagePersisted && (snapshot.through_sequence > 0 || snapshotParts.length > 0)) {
        const snapshotSession = ensureSession(
          snapshot.message_id ?? `assistant-run-${stored.runId}`,
          stored.runId,
        )
        if (snapshotSession) {
          snapshotSession.state = createAssistantStreamStateFromParts(snapshotParts)
          syncStreamingState(snapshotSession)
          renderSession(snapshotSession, true)
        }
      }
      // Replaying the full log re-emits input_accepted, which restores the
      // user round; message_start rebuilds the assistant parts. When a
      // pending acknowledgment cannot be recovered from the log, replay from
      // zero so it is delivered instead of silently skipped.
      const inputsRecovered = historyReconciled
        ? await recoverPendingRunInputs(stored.runId, snapshot.through_sequence)
        : false
      if (!isCurrentReconnect()) return
      lastSequenceRef.current = historyReconciled && inputsRecovered ? snapshot.through_sequence : 0
      knownSequenceRef.current = snapshot.through_sequence
      streamEpochRef.current = snapshot.stream_epoch
    } else {
      lastSequenceRef.current = 0
      // A cursor is only meaningful together with its stream epoch. Without
      // the pairing, replay from zero instead of sending an invalid cursor.
      knownSequenceRef.current = stored.streamEpoch ? stored.lastSequence : 0
      streamEpochRef.current = stored.streamEpoch ?? null
    }
    appliedSequenceKeysRef.current.clear()
    replayRebuildMessageRef.current = null
    // Optimistically mark the UI as loading while we await the authoritative
    // status so that switching to a conversation with a live background run
    // gives instant visual feedback (spinner) instead of a blank flash.
    if (statusRef.current === 'idle') setCurrentStatus('streaming')
    try {
      const current = await runApi.getRunStatus(agentId, stored.runId)
      if (!isCurrentReconnect()) return
      setCurrentRunStatus(current.status)
      if (!isReconnectableRunStatus(current.status)) {
        let terminalHistoryLoaded = true
        try {
          await reloadConversationMessages(targetConversationId, isCurrentReconnect)
        } catch {
          terminalHistoryLoaded = false
        }
        if (!isCurrentReconnect()) return
        if (!terminalHistoryLoaded) {
          // Keep the run snapshot and cursor so a later focus/reconnect retries
          // the final reply instead of settling on the partial snapshot.
          setPendingAskUserToolCallId(null)
          setPendingToolApproval(null)
          setCurrentStatus('idle')
          return
        }
        if (current.status === 'failed' || current.status === 'interrupted') {
          const failedSession = ensureSession(
            current.canonical_message_id ?? `assistant-run-${stored.runId}`,
            stored.runId,
            current.mode === 'regenerate' ? current.source_message_id : undefined,
            {
              versionNumber: current.canonical_version_number,
              versionCount: current.canonical_version_count,
            },
          )
          if (failedSession) {
            const chatError: ChatError = { message: current.error_message || 'Run failed' }
            markAssistantError(failedSession, chatError)
            onError?.(chatError)
          }
        }
        disconnectLocalSubscription()
        if (activeSessionRef.current?.runId === stored.runId) activeSessionRef.current = null
        clearSessionsForRun(stored.runId)
        clearStoredRunSnapshot(targetConversationId)
        runIdRef.current = null
        setRunId(null)
        setPendingAskUserToolCallId(null)
        setPendingToolApproval(null)
        setCurrentStatus('idle')
        return
      }

      if (!isCurrentReconnect()) return
      replayRebuildMessageRef.current = current.canonical_message_id ?? null
      const session = ensureSession(
        current.canonical_message_id ?? `assistant-run-${stored.runId}`,
        stored.runId,
        current.mode === 'regenerate' ? current.source_message_id : undefined,
        {
          versionNumber: current.canonical_version_number,
          versionCount: current.canonical_version_count,
        },
      )
      if (!session || !isCurrentReconnect()) return

      if (current.status === 'waiting') {
        if (hydratePendingAskUserSegment(session.state, current)) {
          syncStreamingState(session)
          renderSession(session, true)
        }
        const approval = getPendingToolApproval(current)
        setPendingToolApproval(approval)
        setPendingAskUserToolCallId(approval ? null : derivePendingAskUserToolCallId(current))
        setCurrentStatus('idle')
      } else {
        setPendingAskUserToolCallId(null)
        setPendingToolApproval(null)
        setCurrentStatus('streaming')
      }
      if (isCurrentReconnect()) startSubscription(stored.runId)
    } catch {
      if (!isCurrentReconnect()) return
      // Keep the snapshot for a later focus/reconnect, but do not leave a
      // current conversation showing a permanent spinner after a failed read.
      setCurrentRunStatus(null)
      setPendingAskUserToolCallId(null)
      setPendingToolApproval(null)
      setCurrentStatus('idle')
    }
  }, [
    agentId,
    api,
    clearSessionsForRun,
    clearStoredRunSnapshot,
    disconnectLocalSubscription,
    ensureSession,
    markAssistantError,
    markRunInputAccepted,
    onError,
    reloadConversationMessages,
    renderSession,
    runApi,
    setCurrentRunStatus,
    setCurrentStatus,
    setPendingAskUserToolCallId,
    startSubscription,
    syncStreamingState,
    tError,
    trackRun,
  ])

  const reconnect = useCallback(() => {
    void reconnectToRun()
  }, [reconnectToRun])

  const refreshConversationState = useCallback(() => {
    const targetConversationId = conversationIdRef.current
    if (
      !targetConversationId
      || (runIdRef.current && subscriptionLiveRef.current)
      || statusRef.current !== 'idle'
    ) return
    void reconnectToRunRef.current(targetConversationId, true)
  }, [])

  const primeConversationState = useCallback((targetConversationId: string, history: ConversationHistory) => {
    if (history.updatedAt || history.activeRunId) {
      loadedHistory.current = {
        conversationId: targetConversationId,
        updatedAt: history.updatedAt,
        activeRunId: history.activeRunId ?? null,
      }
    }
    if (!agentId) return
    if (history.activeRunId) {
      if (!getStoredRunSnapshot(agentId, targetConversationId)) {
        saveRunSnapshot(agentId, targetConversationId, {
          runId: history.activeRunId,
          lastSequence: 0,
        })
      }
    } else if (activeRunConversationRef.current !== targetConversationId) {
      removeRunSnapshot(agentId, targetConversationId)
    }
  }, [agentId])

  // Consumers pass inline callbacks, so ``reconnectToRun`` gets a new identity
  // on every parent render. Effects below must not re-run (and re-fetch the
  // whole conversation) for that reason, hence the ref.
  const reconnectToRunRef = useRef(reconnectToRun)
  reconnectToRunRef.current = reconnectToRun

  useEffect(() => {
    const previousConversationId = previousConversationRef.current
    if (previousConversationId !== conversationId) {
      if (activeRunConversationRef.current && activeRunConversationRef.current !== conversationId) {
        disconnectLocalSubscription()
        activeSessionRef.current = null
        resetStreamingState()
        if (runStartWaiterRef.current) {
          runStartWaiterRef.current.reject(new Error('Conversation changed before the run started'))
          runStartWaiterRef.current = null
        }
        runIdRef.current = null
        lastSequenceRef.current = 0
        knownSequenceRef.current = 0
        appliedSequenceKeysRef.current.clear()
        setRunId(null)
        setCurrentRunStatus(null)
        setPendingAskUserToolCallId(null)
        setPendingToolApproval(null)
        setCurrentStatus('idle')
      }
      previousConversationRef.current = conversationId
    }
    if (conversationId) void reconnectToRunRef.current(conversationId, false, true)
  }, [conversationId, disconnectLocalSubscription, resetStreamingState, setCurrentRunStatus, setCurrentStatus, setPendingAskUserToolCallId])

  useEffect(() => {
    if (typeof window === 'undefined' || !window.addEventListener) return
    const handleFocus = () => reconnect()
    window.addEventListener('focus', handleFocus)
    return () => window.removeEventListener('focus', handleFocus)
  }, [reconnect])

  useEffect(() => {
    if (conversationStatePush || !conversationId || !runApi.getRunStatus || !api.getConversationState) return
    let cancelled = false
    let checking = false
    const refresh = async () => {
      if (
        checking
        || cancelled
        || conversationIdRef.current !== conversationId
        || (runIdRef.current && subscriptionLiveRef.current)
        || statusRef.current !== 'idle'
      ) return
      checking = true
      try {
        await reconnectToRunRef.current(conversationId, true)
      } finally {
        checking = false
      }
    }
    const timer = globalThis.setInterval(() => { void refresh() }, 3000)
    return () => { cancelled = true; globalThis.clearInterval(timer) }
  }, [api, conversationId, runApi, conversationStatePush])

  useEffect(() => () => {
    disconnectLocalSubscription()
    if (runStartWaiterRef.current) {
      runStartWaiterRef.current.reject(new Error('Chat unmounted before the run started'))
      runStartWaiterRef.current = null
    }
  }, [disconnectLocalSubscription])
  const dispatchRunInput = useCallback(async (pending: PendingRunInput, targetRunId: string) => {
    if (pending.submitted || pending.runId && pending.runId !== targetRunId || !runApi.postRunInput) return
    pending.submitted = true
    try {
      const result = await runApi.postRunInput(agentId, targetRunId, {
        delivery: pending.kind,
        content: pending.content,
        request_id: pending.requestId,
      })
      if (runIdRef.current === targetRunId && result?.status) {
        setCurrentRunStatus(result.status)
      }
    } catch (reason) {
      pendingRunInputsRef.current = pendingRunInputsRef.current.filter((input) => input !== pending)
      setPendingInputsState(pendingRunInputsRef.current.map((i) => ({ content: i.content, requestId: i.requestId })))
      const chatError: ChatError = { message: reason instanceof Error ? reason.message : '' }
      setError(chatError)
      onError?.(chatError)
    }
  }, [agentId, onError, runApi, setCurrentRunStatus])

  const flushPendingRunInputs = useCallback(async (targetRunId: string) => {
    const pending = pendingRunInputsRef.current.filter((input) => !input.submitted && (
      !input.runId || input.runId === targetRunId
    ))
    await Promise.all(pending.map((input) => dispatchRunInput(input, targetRunId)))
  }, [dispatchRunInput])

  flushPendingInputsRef.current = (targetRunId) => {
    void flushPendingRunInputs(targetRunId)
  }

  const submitRunInput = useCallback(async (content: string) => {
    if (!runApi.postRunInput) return
    const delivery = runStatusRef.current === 'completing' ? 'follow_up' : 'steer'
    const requestId = createRunInputRequestId()
    const pending: PendingRunInput = {
      messageId: `run-input-${requestId}`,
      requestId,
      content,
      kind: delivery,
      submitted: false,
      runId: runIdRef.current ?? undefined,
    }
    pendingRunInputsRef.current.push(pending)
    setPendingInputsState(pendingRunInputsRef.current.map((i) => ({ content: i.content, requestId: i.requestId })))
    const activeRunId = runIdRef.current
    if (activeRunId) await flushPendingRunInputs(activeRunId)
  }, [flushPendingRunInputs, runApi])
  const consumeStream = useCallback(async (
    session: AssistantStreamSession,
    start: () => { stream: Promise<Response>; abort: () => void } | Promise<{ stream: Promise<Response>; abort: () => void }>,
    options: { reloadAfterTerminal?: boolean; reloadOnError?: boolean } = {}
  ) => {
    const reloadTerminalConversation = async () => {
      const terminalConversationId = session.conversationId
      if (!terminalConversationId) return
      await reloadConversationMessages(
        terminalConversationId,
        () => conversationIdRef.current === terminalConversationId,
      )
    }

    const epoch = ++connectionEpochRef.current
    // A replacement subscription uses a newer generation; this stream must not
    // clear the live flag it now owns when its own socket settles late.
    const subscriptionGenerationAtStart = subscriptionGenerationRef.current
    try {
      const { stream, abort } = await start()
      abortRef.current = abort
      if (connectionEpochRef.current !== epoch) {
        abort()
        return
      }
      // The originating send stream is a live content feed for its run, just
      // like a reconnect subscription. Mark it so the conversationId effect
      // does not open a duplicate SSE connection for the same run.
      if (session.runId && runIdRef.current === session.runId) {
        subscriptionLiveRef.current = true
      }
      const response = await stream
      if (!response.ok) {
        throw new Error(getHttpErrorMessage(response.status, tError, tAuth))
      }
      if (connectionEpochRef.current !== epoch) return
      setCurrentStatus('streaming')
      onStreamStart?.()
      for await (const event of parseSSEStream(response)) {
        if (connectionEpochRef.current !== epoch) return
        applyIncomingEvent(event, session)
      }
      if (connectionEpochRef.current !== epoch) return
      if (session.runId && isReconnectableRunStatus(runStatusRef.current)) {
        if (runStatusRef.current === 'waiting') setCurrentStatus('idle')
        startSubscription(session.runId)
        return
      }
      if (!session.receivedTerminalEvent) finishAssistantMessage(session)
      if (options.reloadAfterTerminal) await reloadTerminalConversation().catch(() => undefined)

      setCurrentStatus('idle')
      notifyStreamEnd(session)
      resetStreamingState()
    } catch (reason) {
      if (connectionEpochRef.current !== epoch || (reason instanceof Error && reason.name === 'AbortError')) return
      if (session.runId && runIdRef.current === session.runId && !terminalRunsRef.current.has(session.runId) && isReconnectableRunStatus(runStatusRef.current)) {
        setCurrentStatus(isActiveRunStatus(runStatusRef.current) ? 'streaming' : 'idle')
        startSubscription(session.runId)
        return
      }
      const chatError: ChatError = { message: reason instanceof Error ? reason.message : '' }
      onError?.(chatError)
      markAssistantError(session, chatError)
      if (options.reloadOnError) await reloadTerminalConversation().catch(() => undefined)

      setCurrentStatus('idle')
      notifyStreamEnd(session)
      resetStreamingState()
    } finally {
      if (connectionEpochRef.current === epoch) abortRef.current = null
      if (
        subscriptionGenerationRef.current === subscriptionGenerationAtStart
        && session.runId
        && runIdRef.current === session.runId
      ) {
        subscriptionLiveRef.current = false
      }
    }
  }, [
    applyIncomingEvent,
    finishAssistantMessage,
    markAssistantError,
    notifyStreamEnd,
    onError,
    onStreamStart,
    reloadConversationMessages,
    resetStreamingState,
    setCurrentStatus,
    startSubscription,
    tAuth,
    tError,
  ])

  const sendMessage = useCallback(async (message: string, images?: ChatImageContent[], fileUrls?: ChatFileUrl[], variableAssetIds?: string[], workflowAssetRefs?: WorkflowAssetRef[]) => {
    const content = message.trim()
    if (!content && !images?.length && !fileUrls?.length && !variableAssetIds?.length && !workflowAssetRefs?.length) return
    if (runStatusRef.current === 'waiting') return
    if (statusRef.current === 'loading' || statusRef.current === 'streaming') {
      if (images?.length || fileUrls?.length || workflowAssetRefs?.length) return
      await submitRunInput(content)
      return
    }

    setError(null)
    runIdRef.current = null
    lastSequenceRef.current = 0
    knownSequenceRef.current = 0
    appliedSequenceKeysRef.current.clear()
    setRunId(null)
    setCurrentRunStatus(null)
    setPendingAskUserToolCallId(null)
    setPendingToolApproval(null)

    const userMessage: ChatMessage = {
      id: `user-${Date.now()}`,
      role: 'user',
      parts: buildUserMessageParts(content, images, fileUrls),
      createdAt: new Date(),
      metadata: { pendingPersistence: true },
    }
    const assistantMessageId = `assistant-${Date.now()}`
    const assistantMessage: ChatMessage = {
      id: assistantMessageId,
      role: 'assistant',
      parts: [],
      createdAt: new Date(),
      metadata: { isLoading: true, isManuallyStopped: false },
    }
    const session: AssistantStreamSession = {
      mode: 'send',
      displayMessageId: assistantMessageId,
      backendMessageId: null,
      optimisticUserMessageId: userMessage.id,
      state: createAssistantStreamState(),
      versionNumber: 1,
      versionCount: 1,
      receivedTerminalEvent: false,
      receivedMessageEnd: false,
      endNotified: false,
      conversationId: conversationIdRef.current ?? undefined,
    }
    activeSessionRef.current = session
    syncStreamingState(session)
    setMessages((previous) => [...previous, userMessage, assistantMessage])
    setCurrentStatus('loading')
    const request: ChatRequest = {
      message: content,
      images,
      file_urls: fileUrls,
      conversation_id: conversationIdRef.current,
      variable_asset_ids: variableAssetIds,
      variables,
    }
    if (workflowAssetRefs?.length) {
      request.workflow_asset_refs = workflowAssetRefs
    }
    if (api.startRun && api.streamRun) {
      const startWaiter = createRunStartWaiter(session)
      runStartWaiterRef.current = startWaiter
      try {
        await consumeStream(session, async () => {
          const startEpoch = connectionEpochRef.current
          const startConversationId = request.conversation_id ?? null
          const started = await api.startRun!(agentId, request)
          session.runId = started.run_id
          session.conversationId = started.conversation_id

          // The server has accepted this run even if navigation detached the
          // originating view while the request was in flight. Record it for
          // discovery without changing the newly selected conversation.
          if (
            connectionEpochRef.current !== startEpoch
            || activeSessionRef.current !== session
            || conversationIdRef.current !== startConversationId
          ) {
            if (!getStoredRunSnapshot(agentId, started.conversation_id)) {
              saveRunSnapshot(agentId, started.conversation_id, {
                runId: started.run_id,
                lastSequence: 0,
              })
            }
            throw new DOMException('Conversation changed before the run started', 'AbortError')
          }

          reconcileOptimisticUserMessage(session, started.user_message_id)
          trackRun(started.run_id, started.conversation_id)
          storeRunSnapshot(started.conversation_id)
          setCurrentRunStatus(started.status)
          if (started.conversation_id && conversationIdRef.current !== started.conversation_id) {
            setConversationId(started.conversation_id)
            onConversationChange?.(started.conversation_id)
          }
          if (runStartWaiterRef.current?.session === session) {
            runStartWaiterRef.current.resolve(started.run_id)
            runStartWaiterRef.current = null
          }
          return api.streamRun!(agentId, started.run_id, lastSequenceRef.current)
        })
      } finally {
        if (runStartWaiterRef.current?.session === session) {
          runStartWaiterRef.current.reject(new Error('Agent run did not start'))
          runStartWaiterRef.current = null
        }
      }
    } else {
      await consumeStream(session, () => api.chatStream(agentId, request))
    }
  }, [agentId, api, consumeStream, onConversationChange, reconcileOptimisticUserMessage, setConversationId, setCurrentRunStatus, setCurrentStatus, setPendingAskUserToolCallId, storeRunSnapshot, submitRunInput, syncStreamingState, trackRun, variables])

  const stop = useCallback(async () => {
    let activeRunId = runIdRef.current ?? activeSessionRef.current?.runId ?? null
    const session = activeSessionRef.current
    const stopConversationId = activeRunConversationRef.current ?? conversationIdRef.current
    const previousRunStatus = runStatusRef.current
    const previousUiStatus = statusRef.current
    const isCurrentStop = () => (
      (!stopConversationId || conversationIdRef.current === stopConversationId)
      && (!session || activeSessionRef.current === session)
      && runIdRef.current === activeRunId
    )
    if (
      !activeRunId
      && session
      && (statusRef.current === 'loading' || statusRef.current === 'streaming')
      && runApi.stopRun
      && runStartWaiterRef.current?.session === session
    ) {
      try {
        activeRunId = await runStartWaiterRef.current.promise
      } catch {
        activeRunId = null
      }
    } else if (!activeRunId && session && (statusRef.current === 'loading' || statusRef.current === 'streaming')) {
      for (let attempt = 0; attempt < 8 && !activeRunId; attempt += 1) {
        await Promise.resolve()
        activeRunId = runIdRef.current ?? session.runId ?? null
      }
      if (!activeRunId) {
        await new Promise<void>((resolve) => globalThis.setTimeout(resolve, 0))
        activeRunId = runIdRef.current ?? session.runId ?? null
      }
    }

    if (activeRunId && runApi.stopRun && (
      isReconnectableRunStatus(runStatusRef.current) || statusRef.current === 'loading' || statusRef.current === 'streaming'
    )) {
      if (!isCurrentStop()) return
      setCurrentRunStatus('stopping')
      try {
        const result = await runApi.stopRun(agentId, activeRunId)
        if (!isCurrentStop()) return
        if (result?.status) setCurrentRunStatus(result.status)
        if (result?.status === 'stopped') {
          disconnectLocalSubscription()
          resolveRunEnd(activeRunId)
          if (session) {
            markAssistantStopped(session)
            notifyStreamEnd(session)
          }
          clearStoredRunSnapshot(stopConversationId)
          clearSessionsForRun(activeRunId)
          setPendingAskUserToolCallId(null)
          setPendingToolApproval(null)
          setCurrentStatus('idle')
          if (runIdRef.current === activeRunId) {
            runIdRef.current = null
            setRunId(null)
          }
          pendingRunInputsRef.current = []
          setPendingInputsState([])
          resetStreamingState()
          return
        }
        if (!isCurrentStop()) return
      } catch (reason) {
        if (runStatusRef.current === 'stopping') setCurrentRunStatus(previousRunStatus)
        if (statusRef.current === 'loading' || statusRef.current === 'streaming') {
          setCurrentStatus(previousUiStatus)
        }
        const chatError: ChatError = { message: reason instanceof Error ? reason.message : '' }
        setError(chatError)
        onError?.(chatError)
      }
      return
    }

    disconnectLocalSubscription()
    if (runStartWaiterRef.current) {
      runStartWaiterRef.current.reject(new Error('Run stopped before it started'))
      runStartWaiterRef.current = null
    }
    if (session) {
      markAssistantStopped(session)
      notifyStreamEnd(session)
    }
    setCurrentStatus('idle')
    resetStreamingState()
  }, [agentId, clearSessionsForRun, clearStoredRunSnapshot, disconnectLocalSubscription, markAssistantStopped, notifyStreamEnd, onError, resetStreamingState, resolveRunEnd, runApi, setCurrentRunStatus, setCurrentStatus, setPendingAskUserToolCallId])

  const reset = useCallback(() => {
    disconnectLocalSubscription()
    if (runStartWaiterRef.current) {
      runStartWaiterRef.current.reject(new Error('Chat reset before the run started'))
      runStartWaiterRef.current = null
    }
    activeSessionRef.current = null
    sessionsByRunRef.current.clear()
    sessionsByMessageRef.current.clear()
    replayedFinishedMessageIdsRef.current.clear()
    endedStreamKeysRef.current.clear()
    replayRebuildMessageRef.current = null
    loadedHistory.current = null
    runIdRef.current = null
    lastSequenceRef.current = 0
    appliedSequenceKeysRef.current.clear()
    pendingRunInputsRef.current = []
    setPendingInputsState([])
    setRunId(null)
    setCurrentRunStatus(null)
    setPendingAskUserToolCallId(null)
    setPendingToolApproval(null)
    resetStreamingState()
    setMessages(initialMessages)
    setConversationId(null)
    setError(null)
    setCurrentStatus('idle')
  }, [disconnectLocalSubscription, initialMessages, resetStreamingState, setConversationId, setCurrentRunStatus, setCurrentStatus, setPendingAskUserToolCallId])

  const switchVersion = useCallback(async (messageId: string, versionIndex: number) => {
    if (statusRef.current !== 'idle' || isReconnectableRunStatus(runStatusRef.current)) return
    const message = messagesRef.current.find((item) => item.id === messageId)
    const targetConversationId = conversationIdRef.current
    if (!message || !targetConversationId) return
    try {
      const versions = await api.getMessageVersions(agentId, messageId)
      if (conversationIdRef.current !== targetConversationId || versionIndex < 0 || versionIndex >= versions.length) return
      await api.switchMessageVersion(agentId, messageId, versions[versionIndex].id)
      if (conversationIdRef.current !== targetConversationId) return
      await reloadConversationMessages(targetConversationId, () => conversationIdRef.current === targetConversationId, undefined, false)
    } catch (reason) {
      console.error('Failed to switch version:', reason)
    }
  }, [agentId, api, reloadConversationMessages])

  const editMessage = useCallback(async (messageId: string, content: string) => {
    if (statusRef.current !== 'idle' || isReconnectableRunStatus(runStatusRef.current) || !isValidUUID(messageId)) return
    const targetIndex = messagesRef.current.findIndex((message) => message.id === messageId)
    if (targetIndex < 0 || messagesRef.current[targetIndex].role !== 'user') return

    const placeholderId = `editing-${Date.now()}`
    setError(null)
    setCurrentStatus('loading')
    setMessages((previous) => {
      const currentTargetIndex = previous.findIndex((message) => message.id === messageId)
      if (currentTargetIndex < 0) return previous
      const beforeAndEditedUser = previous.slice(0, currentTargetIndex + 1).map((message) => {
        if (message.id !== messageId) return message
        const hasTextPart = message.parts.some((part) => part.type === 'text')
        const parts = hasTextPart
          ? message.parts.map((part) => part.type === 'text' ? { ...part, text: content } : part)
          : [{ type: 'text' as const, text: content }, ...message.parts]
        return { ...message, parts }
      })
      return [...beforeAndEditedUser, {
        id: placeholderId,
        role: 'assistant',
        parts: [],
        createdAt: new Date(),
        metadata: { isLoading: true },
      }]
    })
    const session: AssistantStreamSession = {
      mode: 'edit',
      displayMessageId: placeholderId,
      backendMessageId: null,
      sourceMessageId: messageId,
      state: createAssistantStreamState(),
      versionNumber: 1,
      versionCount: 1,
      receivedTerminalEvent: false,
      receivedMessageEnd: false,
      endNotified: false,
      reloadAfterTerminal: true,
      conversationId: conversationIdRef.current ?? undefined,
    }
    activeSessionRef.current = session
    syncStreamingState(session)
    await consumeStream(
      session,
      () => api.editMessageStream(agentId, messageId, content),
      { reloadAfterTerminal: true, reloadOnError: true }
    )
  }, [agentId, api, consumeStream, setCurrentStatus, syncStreamingState])

  const regenerate = useCallback(async (messageId: string) => {
    if (statusRef.current !== 'idle' || isReconnectableRunStatus(runStatusRef.current)) return
    const messageIndex = messagesRef.current.findIndex((message) => message.id === messageId)
    if (messageIndex < 0 || messagesRef.current[messageIndex].role !== 'assistant') return

    if (!isValidUUID(messageId)) {
      const userMessage = messagesRef.current[messageIndex - 1]
      const textPart = userMessage?.role === 'user' ? userMessage.parts.find((part) => part.type === 'text') : undefined
      const text = textPart && 'text' in textPart ? textPart.text : ''
      if (!text) return
      const images = userMessage.parts.filter((part) => part.type === 'image').map((part) => ({
        type: 'image_url' as const,
        url: 'url' in part ? part.url : '',
      })).filter((image) => image.url)
      setMessages((previous) => previous.slice(0, Math.max(0, messageIndex - 1)))
      await sendMessage(text, images.length > 0 ? images : undefined)
      return
    }

    setError(null)
    setCurrentStatus('loading')
    setMessages((previous) => previous.slice(0, messageIndex + 1).map((message) => {
      if (message.id !== messageId) return message
      const metadata = { ...message.metadata }
      delete metadata.isError
      delete metadata.errorMessage
      delete metadata.preservedPartialProgress
      return {
        ...message,
        parts: [],
        metadata: { ...metadata, isLoading: true, isManuallyStopped: false },
      }
    }))
    const session: AssistantStreamSession = {
      mode: 'regenerate',
      displayMessageId: messageId,
      backendMessageId: null,
      state: createAssistantStreamState(),
      versionNumber: 1,
      versionCount: 1,
      receivedTerminalEvent: false,
      receivedMessageEnd: false,
      endNotified: false,
      keepDisplayIdOnStart: true,
      conversationId: conversationIdRef.current ?? undefined,
    }
    activeSessionRef.current = session
    await consumeStream(session, () => api.regenerateStream(agentId, messageId, variables))
  }, [agentId, api, consumeStream, sendMessage, setCurrentStatus, variables])

  const submitAskUser = useCallback(async (
    toolCallId: string,
    answer: Omit<AgentRunAnswerInput, 'tool_call_id'>
  ) => {
    const activeRunId = runIdRef.current ?? activeSessionRef.current?.runId ?? null
    if (!activeRunId) {
      throw new Error('No active run to answer')
    }
    if (pendingAskUserToolCallIdRef.current !== toolCallId) {
      throw new Error('This question is no longer awaiting an answer')
    }
    if (!runApi.postRunAnswer) {
      throw new Error('Answer submission is not available')
    }
    try {
      const result = await runApi.postRunAnswer(agentId, activeRunId, {
        tool_call_id: toolCallId,
        ...answer,
      })
      if (runIdRef.current === activeRunId && result?.status) {
        setCurrentRunStatus(result.status)
      }
      setPendingAskUserToolCallId(null)
      setPendingToolApproval(null)
      // Reconnect so the resumed worker's events (tool result, next turn)
      // reach this subscriber; buffered events replay by sequence.
      startSubscription(activeRunId)
    } catch (reason) {
      const chatError: ChatError = { message: reason instanceof Error ? reason.message : '' }
      setError(chatError)
      onError?.(chatError)
      throw reason
    }
  }, [agentId, onError, runApi, setCurrentRunStatus, setPendingAskUserToolCallId, startSubscription])

  return {
    messages,
    status,
    error,
    conversationId,
    isLoading,
    isStreaming,
    runId,
    runStatus,
    pendingAskUserToolCallId,
    pendingToolApproval,
    pendingRunInputs: pendingInputsState,
    sendMessage,
    submitAskUser,
    regenerate,
    editMessage,
    switchVersion,
    stop,
    reconnect,
    refreshConversationState,
    primeConversationState,
    reset,
    setMessages,
    setConversationId,
  }
}

/**
 * Task state for tracking RAG, generating, and tool calling steps
 */
interface TaskState {
  rag: 'pending' | 'running' | 'completed' | 'error'
  generating: 'pending' | 'running' | 'completed' | 'error'
  toolCalling: 'pending' | 'running' | 'completed' | 'error'
  compression: 'pending' | 'running' | 'completed' | 'error'
  ragSourceCount?: number
  toolCallCount?: number
}

/** A single tool invocation and its optional result at one timeline position. */
type StreamToolCallPart = ToolCallPart | McpToolCallPart
type StreamToolResultPart = ToolResultPart | McpToolResultPart

/**
 * A segment represents a stream event in the order it was received.
 * Keeping task events here prevents progress steps from being rendered as a
 * fixed prelude to the rest of the thinking timeline.
 */
interface ContentSegment {
  type: 'text' | 'tool' | 'reasoning' | 'task' | 'media-result' | 'truncated' | 'iteration-cap-reached'
  // For text type
  text?: string
  // For tool type
  toolCall?: StreamToolCallPart
  toolResult?: StreamToolResultPart
  reasoningIndex?: number
  reasoningText?: string
  reasoningState?: 'streaming' | 'done'
  reasoningStartTime?: number
  reasoningDuration?: number
  // For task type
  task?: TaskPart
  // For media-result type
  mediaResult?: MediaResultPart
}

interface StreamingState {
  assistantMessageId: string | null
  visibleMessageId: string | null
  backendMessageId: string | null
  segments: ContentSegment[]
  reasoningBlocks: Array<{ text: string; startTime: number; duration?: number; state: 'streaming' | 'done' }>
  currentReasoningIndex: number
  ragSources: Array<SourceDocumentPart | SourceUrlPart>
  taskState: TaskState
}

interface AssistantStreamSession {
  mode: 'send' | 'edit' | 'regenerate' | 'reconnect'
  displayMessageId: string | null
  backendMessageId: string | null
  optimisticUserMessageId?: string
  sourceMessageId?: string
  state: AssistantStreamState
  versionNumber: number
  versionCount: number
  receivedTerminalEvent: boolean
  receivedMessageEnd: boolean
  endNotified: boolean
  keepDisplayIdOnStart?: boolean
  reloadAfterTerminal?: boolean
  runId?: string
  conversationId?: string
}

interface PendingRunInput {
  messageId: string
  requestId: string
  content: string
  kind: 'steer' | 'follow_up'
  submitted: boolean
  runId?: string
}
interface RunStartWaiter {
  session: AssistantStreamSession
  promise: Promise<string>
  resolve: (runId: string) => void
  reject: (reason?: unknown) => void
}
interface NormalizedStreamEvent {
  event: string
  data: unknown
  envelope?: AgentRunEventOut
}

interface StoredRunSnapshot {
  runId: string
  lastSequence: number
  streamEpoch?: string | null
}

const RUN_STORAGE_PREFIX = 'clouisle:agent-run:'

function createRunStartWaiter(session: AssistantStreamSession): RunStartWaiter {
  let resolve!: (runId: string) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<string>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise
    reject = rejectPromise
  })
  promise.catch(() => undefined)
  return { session, promise, resolve, reject }
}
function emptyStreamingState(): StreamingState {
  return {
    assistantMessageId: null,
    visibleMessageId: null,
    backendMessageId: null,
    segments: [],
    reasoningBlocks: [],
    currentReasoningIndex: -1,
    ragSources: [],
    taskState: { rag: 'pending', generating: 'pending', toolCalling: 'pending', compression: 'pending' },
  }
}

function normalizeStreamEvent(event: { event: string; data: unknown }): NormalizedStreamEvent {
  if (isAgentRunEvent(event.data)) {
    return {
      event: event.data.type,
      data: event.data.payload,
      envelope: event.data,
    }
  }
  return event
}

function isAgentRunEvent(value: unknown): value is AgentRunEventOut {
  if (!value || typeof value !== 'object') return false
  const event = value as Record<string, unknown>
  return typeof event.run_id === 'string'
    && typeof event.sequence === 'number'
    && typeof event.type === 'string'
    && Boolean(event.payload && typeof event.payload === 'object')
}

function getEventMessageId(event: NormalizedStreamEvent): string | null {
  if (!event.data || typeof event.data !== 'object') return null
  const messageId = (event.data as Record<string, unknown>).message_id
  return typeof messageId === 'string' ? messageId : null
}

function isActiveRunStatus(status: AgentRunStatus | null): boolean {
  return status === 'queued' || status === 'running' || status === 'stopping' || status === 'completing'
}

function isReconnectableRunStatus(status: AgentRunStatus | null): boolean {
  // waiting keeps the run reconnectable while the worker is parked for an answer.
  return isActiveRunStatus(status) || status === 'waiting'
}

function runStorageKey(agentId: string, conversationId: string): string {
  return `${RUN_STORAGE_PREFIX}${encodeURIComponent(agentId)}:${encodeURIComponent(conversationId)}`
}

export function getStoredRunSnapshot(agentId: string, conversationId: string): StoredRunSnapshot | null {
  if (typeof window === 'undefined') return null
  try {
    const raw = window.sessionStorage.getItem(runStorageKey(agentId, conversationId))
    if (!raw) return null
    const parsed = JSON.parse(raw) as Partial<StoredRunSnapshot>
    if (typeof parsed.runId !== 'string' || typeof parsed.lastSequence !== 'number') return null
    return {
      runId: parsed.runId,
      lastSequence: parsed.lastSequence,
      ...(typeof parsed.streamEpoch === 'string' ? { streamEpoch: parsed.streamEpoch } : {}),
    }
  } catch {
    return null
  }
}

function saveRunSnapshot(agentId: string, conversationId: string, snapshot: StoredRunSnapshot) {
  if (typeof window === 'undefined') return
  try {
    window.sessionStorage.setItem(runStorageKey(agentId, conversationId), JSON.stringify(snapshot))
  } catch {
    // Session storage is optional (for example in private browser contexts).
  }
}

export function removeRunSnapshot(agentId: string, conversationId: string) {
  if (typeof window === 'undefined') return
  try {
    window.sessionStorage.removeItem(runStorageKey(agentId, conversationId))
  } catch {
    // The run still remains recoverable while this hook instance is mounted.
  }
}

function areChatMessagesEqual(a: ChatMessage, b: ChatMessage): boolean {
  if (a === b) return true
  if (a.id !== b.id || a.role !== b.role) return false
  if (a.versionNumber !== b.versionNumber || a.versionCount !== b.versionCount) return false
  if (a.parts.length !== b.parts.length) return false
  for (let i = 0; i < a.parts.length; i++) {
    const partA = a.parts[i]
    const partB = b.parts[i]
    if (partA.type !== partB.type) return false
    if (JSON.stringify(partA) !== JSON.stringify(partB)) return false
  }
  const metaA = a.metadata
  const metaB = b.metadata
  if (!metaA && !metaB) return true
  if (!metaA || !metaB) return false
  const keysA = Object.keys(metaA)
  const keysB = Object.keys(metaB)
  if (keysA.length !== keysB.length) return false
  for (const key of keysA) {
    const valA = metaA[key]
    const valB = metaB[key]
    if (valA === valB) continue
    if (typeof valA === 'object' && valA !== null && typeof valB === 'object' && valB !== null) {
      if (JSON.stringify(valA) !== JSON.stringify(valB)) return false
    } else {
      return false
    }
  }
  return true
}

function createRunInputRequestId(): string {
  return globalThis.crypto?.randomUUID?.() ?? `run-input-${Date.now()}-${Math.random().toString(36).slice(2)}`
}

function buildUserMessageParts(
  content: string,
  images?: ChatImageContent[],
  fileUrls?: ChatFileUrl[]
): MessagePart[] {
  const parts: MessagePart[] = [{ type: 'text', text: content }]
  for (const image of images ?? []) {
    parts.push({ type: 'image', url: image.url } as MessagePart)
  }
  for (const file of fileUrls ?? []) {
    parts.push({ type: 'file', filename: file.filename, url: file.url, mimeType: file.mime_type, size: file.size })
  }
  return parts
}

function isValidUUID(id: string): boolean {
  return /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(id)
}

function createAssistantStreamStateFromParts(parts: MessagePart[]): AssistantStreamState {
  const state = createAssistantStreamState()
  for (const part of parts) {
    switch (part.type) {
      case 'text':
        state.segments.push({ type: 'text', text: part.text })
        break
      case 'reasoning': {
        const block = {
          text: part.text,
          startTime: Date.now(),
          duration: part.duration,
          state: part.state === 'streaming' ? 'streaming' as const : 'done' as const,
        }
        const reasoningIndex = state.reasoningBlocks.push(block) - 1
        state.currentReasoningIndex = block.state === 'streaming' ? reasoningIndex : -1
        state.segments.push({
          type: 'reasoning',
          reasoningIndex,
          reasoningText: part.text,
          reasoningState: block.state,
          reasoningStartTime: block.startTime,
          reasoningDuration: block.duration,
        })
        break
      }
      case 'task':
        state.segments.push({ type: 'task', task: { ...part } })
        if (part.taskType === 'rag') {
          state.taskState.rag = part.state
          state.taskState.ragSourceCount = typeof part.info === 'number' ? part.info : undefined
        } else if (part.taskType === 'generating') {
          state.taskState.generating = part.state
        } else if (part.taskType === 'compression') {
          state.taskState.compression = part.state
        }
        break
      case 'tool-call': {
        const existingSegment = findToolSegment(state.segments, part.toolCallId)
        if (existingSegment) {
          existingSegment.toolCall = existingSegment.toolCall
            ? mergeStreamToolCall(existingSegment.toolCall, part)
            : setToolCallState(part, existingSegment.toolResult)
        } else {
          state.segments.push({ type: 'tool', toolCall: { ...part } })
        }
        state.taskState.toolCalling = part.state === 'running' ? 'running' : 'completed'
        break
      }
      case 'mcp-tool-call': {
        const existingSegment = findToolSegment(state.segments, part.toolCallId)
        if (existingSegment) {
          existingSegment.toolCall = existingSegment.toolCall
            ? mergeStreamToolCall(existingSegment.toolCall, part)
            : setToolCallState(part, existingSegment.toolResult)
        } else {
          state.segments.push({ type: 'tool', toolCall: { ...part } })
        }
        state.taskState.toolCalling = part.state === 'running' ? 'running' : 'completed'
        break
      }
      case 'tool-result': {
        const existingSegment = findToolSegment(state.segments, part.toolCallId)
        if (existingSegment) {
          existingSegment.toolResult = { ...part }
          if (existingSegment.toolCall) {
            existingSegment.toolCall = setToolCallState(existingSegment.toolCall, part)
          }
        } else {
          state.segments.push({ type: 'tool', toolResult: { ...part } })
        }
        break
      }
      case 'mcp-tool-result': {
        const existingSegment = findToolSegment(state.segments, part.toolCallId)
        if (existingSegment) {
          existingSegment.toolResult = { ...part }
          if (existingSegment.toolCall) {
            existingSegment.toolCall = setToolCallState(existingSegment.toolCall, part)
          }
        } else {
          state.segments.push({ type: 'tool', toolResult: { ...part } })
        }
        break
      }
      case 'source-document':
      case 'source-url':
        state.ragSources.push(part)
        break
      case 'media-result':
        state.segments.push({ type: 'media-result', mediaResult: { ...part } })
        break
      case 'truncated':
        state.segments.push({ type: 'truncated' })
        break
      case 'iteration-cap-reached':
        state.segments.push({ type: 'iteration-cap-reached' })
        break
    }
  }
  const toolCalls = state.segments.flatMap((segment) => segment.toolCall ? [segment.toolCall] : [])
  if (toolCalls.length > 0 && toolCalls.every((call) => call.state === 'done' || call.state === 'error')) {
    state.taskState.toolCalling = 'completed'
  }
  return state
}

interface RagContextSourceFields {
  citation_id?: unknown
  document_id?: unknown
  document_name?: unknown
  content?: unknown
  kb_id?: unknown
  kb_name?: unknown
  score?: unknown
}

/** Shared live/snapshot mapping for one RAG context citation. */
function ragContextSourcePart(context: RagContextSourceFields): SourceDocumentPart {
  const documentId = typeof context.document_id === 'string' ? context.document_id : ''
  const citationId = typeof context.citation_id === 'string' && context.citation_id
    ? context.citation_id
    : documentId
  const metadata = {
    ...(typeof context.kb_id === 'string' ? { kb_id: context.kb_id } : {}),
    ...(typeof context.kb_name === 'string' ? { kb_name: context.kb_name } : {}),
    ...(typeof context.score === 'number' ? { score: context.score } : {}),
  }
  return {
    type: 'source-document',
    sourceId: citationId || undefined,
    documentId,
    documentName: typeof context.document_name === 'string' ? context.document_name : '',
    content: typeof context.content === 'string' ? context.content : '',
    ...(Object.keys(metadata).length > 0 ? { metadata } : {}),
  }
}

export function messagePartsFromRunSnapshot(snapshot: AgentRunSnapshot): MessagePart[] {
  const parts: MessagePart[] = []
  const knownSourceIds = new Set<string>()
  if (!snapshot.parts?.length && snapshot.text) {
    parts.push({ type: 'text', text: snapshot.text })
  }
  if (!snapshot.parts?.length && snapshot.reasoning) {
    parts.push({ type: 'reasoning', text: snapshot.reasoning, state: 'done' })
  }
  for (const raw of snapshot.parts ?? []) {
    const type = typeof raw?.type === 'string' ? raw.type : ''
    if (type === 'text' && typeof raw.text === 'string') {
      parts.push({ type: 'text', text: raw.text })
      continue
    }
    if (type === 'reasoning' && typeof raw.text === 'string') {
      parts.push({
        type: 'reasoning',
        text: raw.text,
        state: raw.state === 'streaming' ? 'streaming' : 'done',
      })
      continue
    }
    const payload = raw?.payload
    if (!payload || typeof payload !== 'object') continue
    const item = payload as Record<string, unknown>
    if (type === 'rag_context' && Array.isArray(item.contexts)) {
      for (const context of item.contexts) {
        if (!context || typeof context !== 'object') continue
        const source = ragContextSourcePart(context as Record<string, unknown>)
        if (source.sourceId) {
          if (knownSourceIds.has(source.sourceId)) continue
          knownSourceIds.add(source.sourceId)
        }
        parts.push(source)
      }
    } else if (type === 'tool_call') {
      parts.push({
        type: 'tool-call',
        toolCallId: typeof item.tool_call_id === 'string' || typeof item.tool_call_id === 'number' ? String(item.tool_call_id) : '',
        toolName: typeof item.tool_name === 'string' || typeof item.tool_name === 'number' ? String(item.tool_name) : '',
        toolDisplayName: typeof item.tool_display_name === 'string' ? item.tool_display_name : undefined,
        input: (item.arguments ?? {}) as Record<string, unknown>,
        state: 'running',
      })
    } else if (type === 'tool_result') {
      const toolName = typeof item.tool_name === 'string' || typeof item.tool_name === 'number' ? String(item.tool_name) : ''
      const output = item.result
      parts.push({
        type: 'tool-result',
        toolCallId: typeof item.tool_call_id === 'string' || typeof item.tool_call_id === 'number' ? String(item.tool_call_id) : '',
        toolName,
        output,
        isError: item.is_error === true,
      })
      // Snapshot hydration advances past the live tool_result event, so the
      // citation sources it would have contributed must be rebuilt here too.
      for (const source of extractToolCitationSources(toolName, output)) {
        if (knownSourceIds.has(source.citationId)) continue
        knownSourceIds.add(source.citationId)
        if (source.type === 'url' && source.url) {
          parts.push({
            type: 'source-url',
            sourceId: source.citationId,
            url: source.url,
            title: source.title,
            snippet: source.content,
          })
        } else if (source.type === 'document') {
          parts.push({
            type: 'source-document',
            sourceId: source.citationId,
            documentId: source.documentId,
            documentName: source.title,
            content: source.content || '',
            metadata: source.metadata,
          })
        }
      }
    } else if (type === 'compression_start') {
      parts.push({
        type: 'task',
        taskType: 'compression',
        state: 'running',
        info: item,
      })
    } else if (type === 'compression_end') {
      // Match the live handler: an end settles the newest compression task
      // instead of appending a second one that leaves the first running.
      let compressionTask: TaskPart | undefined
      for (let index = parts.length - 1; index >= 0; index -= 1) {
        const candidate = parts[index]
        if (candidate.type === 'task' && candidate.taskType === 'compression') {
          compressionTask = candidate
          break
        }
      }
      if (compressionTask) {
        compressionTask.state = 'completed'
        compressionTask.info = item
      } else {
        parts.push({
          type: 'task',
          taskType: 'compression',
          state: 'completed',
          info: item,
        })
      }
    } else if (type === 'media_result') {
      parts.push({ type: 'media-result', output: item as Record<string, unknown> })
    } else if (type === 'output_truncated') {
      parts.push({ type: 'truncated' })
    } else if (type === 'iteration_cap_reached') {
      parts.push({ type: 'iteration-cap-reached' })
    }
  }
  return parts
}

function appendTimelineTask(
  segments: ContentSegment[],
  taskType: TaskPart['taskType'],
  info?: TaskPart['info']
) {
  segments.push({
    type: 'task',
    task: {
      type: 'task',
      taskType,
      state: 'running',
      ...(info === undefined ? {} : { info }),
    },
  })
}

function updateLatestTimelineTask(
  segments: ContentSegment[],
  taskType: TaskPart['taskType'],
  state: TaskPart['state'],
  info?: TaskPart['info']
) {
  for (let index = segments.length - 1; index >= 0; index -= 1) {
    const segment = segments[index]
    if (segment.type !== 'task' || segment.task?.taskType !== taskType) continue

    segment.task = {
      ...segment.task,
      state,
      ...(info === undefined ? {} : { info }),
    }
    return true
  }
  return false
}

function ensureTimelineTask(
  segments: ContentSegment[],
  taskType: TaskPart['taskType'],
  state: TaskPart['state'],
  info?: TaskPart['info']
) {
  if (!updateLatestTimelineTask(segments, taskType, state, info)) {
    segments.push({
      type: 'task',
      task: {
        type: 'task',
        taskType,
        state,
        ...(info === undefined ? {} : { info }),
      },
    })
  }
}

interface AssistantStreamState {
  segments: ContentSegment[]
  reasoningBlocks: Array<{ text: string; startTime: number; duration?: number; state: 'streaming' | 'done' }>
  currentReasoningIndex: number
  ragSources: Array<SourceDocumentPart | SourceUrlPart>
  taskState: TaskState
}

function createAssistantStreamState(): AssistantStreamState {
  return {
    segments: [],
    reasoningBlocks: [],
    currentReasoningIndex: -1,
    ragSources: [],
    taskState: { rag: 'pending', generating: 'pending', toolCalling: 'pending', compression: 'pending' },
  }
}
function findToolSegment(segments: ContentSegment[], toolCallId: string): ContentSegment | undefined {
  return segments.find((segment) => (
    segment.type === 'tool'
    && (segment.toolCall?.toolCallId === toolCallId || segment.toolResult?.toolCallId === toolCallId)
  ))
}

function markSegmentAskUserPending(
  state: AssistantStreamState,
  toolCallId: string,
): boolean {
  const segment = findToolSegment(state.segments, toolCallId)
  if (!segment?.toolCall || segment.toolResult || segment.toolCall.toolName !== 'ask_user') {
    return false
  }
  segment.toolCall = { ...segment.toolCall, state: 'pending' }
  return true
}

function hydratePendingAskUserSegment(
  state: AssistantStreamState,
  runStatus: AgentRunStatusOut,
): boolean {
  const toolCallId = runStatus.pending_tool_call_id
  if (!toolCallId) return false

  const toolName = runStatus.pending_tool_name ?? 'ask_user'
  if (toolName !== 'ask_user') return false

  if (!findToolSegment(state.segments, toolCallId)) {
    state.segments.push({
      type: 'tool',
      toolCall: {
        type: 'tool-call',
        toolCallId,
        toolName,
        toolDisplayName: toolName,
        input: runStatus.pending_tool_input ?? {},
        state: 'pending',
      },
    })
  }

  state.taskState.toolCalling = 'running'
  return markSegmentAskUserPending(state, toolCallId)
}

function mergeMcpToolCall(existing: McpToolCallPart, incoming: McpToolCallPart): McpToolCallPart {
  const merged: McpToolCallPart = {
    ...existing,
    ...(incoming.serverName !== undefined ? { serverName: incoming.serverName } : {}),
    ...(incoming.toolName !== undefined ? { toolName: incoming.toolName } : {}),
    ...(incoming.input !== undefined ? { input: incoming.input } : {}),
    ...(incoming.state !== undefined ? { state: incoming.state } : {}),
  }
  if (existing.state === 'done' || existing.state === 'error') {
    merged.state = existing.state
  }
  return merged
}

function mergeStreamToolCall(existing: StreamToolCallPart, incoming: StreamToolCallPart): StreamToolCallPart {
  if (existing.type === 'tool-call' && incoming.type === 'tool-call') {
    return mergeToolCall(existing, incoming)
  }
  if (existing.type === 'mcp-tool-call' && incoming.type === 'mcp-tool-call') {
    return mergeMcpToolCall(existing, incoming)
  }
  return incoming
}

function setToolCallState(
  toolCall: StreamToolCallPart,
  result: StreamToolResultPart | undefined,
): StreamToolCallPart {
  if (!result) return toolCall
  return { ...toolCall, state: result.isError ? 'error' : 'done' }
}

function applyAssistantStreamEvent(
  state: AssistantStreamState,
  event: { event: string; data: unknown }
): boolean {
  const getCurrentTextSegment = (): ContentSegment => {
    const lastSegment = state.segments[state.segments.length - 1]
    if (lastSegment?.type === 'text') return lastSegment
    const segment: ContentSegment = { type: 'text', text: '' }
    state.segments.push(segment)
    return segment
  }

  const addToolCall = (toolCall: ToolCallPart) => {
    const existingSegment = findToolSegment(state.segments, toolCall.toolCallId)
    if (existingSegment) {
      existingSegment.toolCall = existingSegment.toolCall
        ? mergeStreamToolCall(existingSegment.toolCall, toolCall)
        : setToolCallState(toolCall, existingSegment.toolResult)
      return
    }
    state.segments.push({ type: 'tool', toolCall })
  }

  switch (event.event as SSEEventType) {
    case 'rag_start':
      state.taskState.rag = 'running'
      appendTimelineTask(state.segments, 'rag')
      return true

    case 'reasoning_start': {
      const startTime = Date.now()
      const reasoningIndex = state.reasoningBlocks.push({ text: '', startTime, state: 'streaming' }) - 1
      state.currentReasoningIndex = reasoningIndex
      state.segments.push({
        type: 'reasoning',
        reasoningIndex,
        reasoningText: '',
        reasoningState: 'streaming',
        reasoningStartTime: startTime,
      })
      return true
    }

    case 'reasoning_delta': {
      const data = event.data as { delta: string }
      let block = state.reasoningBlocks[state.currentReasoningIndex]
      if (!block) {
        const startTime = Date.now()
        const reasoningIndex = state.reasoningBlocks.push({ text: '', startTime, state: 'streaming' }) - 1
        state.currentReasoningIndex = reasoningIndex
        state.segments.push({
          type: 'reasoning',
          reasoningIndex,
          reasoningText: '',
          reasoningState: 'streaming',
          reasoningStartTime: startTime,
        })
        block = state.reasoningBlocks[reasoningIndex]
      }
      block.text += data.delta
      const reasoningSegment = state.segments.find(
        segment => segment.type === 'reasoning' && segment.reasoningIndex === state.currentReasoningIndex
      )
      if (reasoningSegment) reasoningSegment.reasoningText = block.text
      return true
    }

    case 'reasoning_end': {
      const block = state.reasoningBlocks[state.currentReasoningIndex]
      if (!block) return false
      block.duration = Date.now() - block.startTime
      block.state = 'done'
      const reasoningSegment = state.segments.find(
        segment => segment.type === 'reasoning' && segment.reasoningIndex === state.currentReasoningIndex
      )
      if (reasoningSegment) {
        reasoningSegment.reasoningState = 'done'
        reasoningSegment.reasoningDuration = block.duration
        reasoningSegment.reasoningText = block.text
      }
      return true
    }

    case 'content_delta': {
      const data = event.data as SSEContentDelta
      if (state.taskState.generating === 'pending') {
        if (state.taskState.rag === 'running') {
          state.taskState.rag = 'completed'
          updateLatestTimelineTask(state.segments, 'rag', 'completed')
        }
        state.taskState.generating = 'running'
        appendTimelineTask(state.segments, 'generating')
      }

      const textSegment = getCurrentTextSegment()
      textSegment.text = (textSegment.text || '') + data.delta

      return true
    }

    case 'rag_context': {
      const data = event.data as SSERagContext
      state.ragSources = data.contexts.map(context => ragContextSourcePart(context))
      state.taskState.rag = 'completed'
      state.taskState.ragSourceCount = state.ragSources.length
      ensureTimelineTask(state.segments, 'rag', 'completed', {
        count: state.ragSources.length,
        query: data.query,
        contexts: data.contexts,
      })
      return true
    }

    case 'compression_start': {
      state.taskState.compression = 'running'
      const startInfo = event.data && typeof event.data === 'object' && Object.keys(event.data).length > 0
        ? event.data as unknown as Record<string, unknown>
        : undefined
      appendTimelineTask(state.segments, 'compression', startInfo)
      return true
    }

    case 'compression_end':
      state.taskState.compression = 'completed'
      ensureTimelineTask(
        state.segments,
        'compression',
        'completed',
        event.data as unknown as Record<string, unknown>
      )
      return true

    case 'tool_call': {
      const data = event.data as SSEToolCall
      addToolCall({
        type: 'tool-call',
        toolCallId: data.tool_call_id,
        toolName: data.tool_name,
        toolDisplayName: data.tool_display_name,
        input: data.arguments,
        state: 'running',
      })
      state.taskState.toolCalling = 'running'
      state.taskState.toolCallCount = state.segments.filter(
        segment => segment.type === 'tool' && Boolean(segment.toolCall)
      ).length
      return true
    }

    case 'tool_progress': {
      const data = event.data as SSEToolProgress
      // Progress decorates a call that is already on screen. A tick with no
      // matching call carries nothing the user could see.
      const segment = findToolSegment(state.segments, data.tool_call_id)
      if (!segment?.toolCall) return false
      segment.toolCall = {
        ...segment.toolCall,
        progress: {
          progress: data.progress,
          total: data.total ?? null,
          message: data.message ?? null,
        },
      }
      return true
    }

    case 'tool_result': {
      const data = event.data as SSEToolResult
      const result: ToolResultPart = {
        type: 'tool-result',
        toolCallId: data.tool_call_id,
        toolName: data.tool_name,
        toolDisplayName: data.tool_display_name,
        output: parseToolResultOutput(data.result),
        isError: data.is_error,
      }
      const knownSourceIds = new Set(state.ragSources.map((source) => source.sourceId).filter(Boolean))
      for (const source of extractToolCitationSources(data.tool_name, result.output)) {
        if (knownSourceIds.has(source.citationId)) continue
        knownSourceIds.add(source.citationId)
        if (source.type === 'url' && source.url) {
          state.ragSources.push({
            type: 'source-url',
            sourceId: source.citationId,
            url: source.url,
            title: source.title,
            snippet: source.content,
          })
        } else if (source.type === 'document') {
          state.ragSources.push({
            type: 'source-document',
            sourceId: source.citationId,
            documentId: source.documentId,
            documentName: source.title,
            content: source.content || '',
            metadata: source.metadata,
          })
        }
      }
      const existingSegment = findToolSegment(state.segments, data.tool_call_id)
      if (existingSegment) {
        existingSegment.toolResult = result
        if (existingSegment.toolCall) {
          existingSegment.toolCall = setToolCallState(existingSegment.toolCall, result)
        }
      } else {
        state.segments.push({ type: 'tool', toolResult: result })
      }
      const toolCalls = state.segments.flatMap(segment => segment.toolCall ? [segment.toolCall] : [])
      if (
        toolCalls.every(toolCall => toolCall.state === 'done' || toolCall.state === 'error')
        && state.taskState.toolCalling === 'running'
      ) {
        state.taskState.toolCalling = 'completed'
      }
      return true
    }

    case 'media_result': {
      const data = event.data as SSEMediaResult
      if (!shouldDisplayMediaResultInBody(data)) return false
      state.segments.push({
        type: 'media-result',
        mediaResult: { type: 'media-result', output: data },
      })
      return true
    }

    case 'output_truncated':
      state.segments.push({ type: 'truncated' })
      return true

    case 'iteration_cap_reached': {
      // The marker renders the localized notice; pushing the server text too
      // showed it twice once the round's content also carried it.
      state.segments.push({ type: 'iteration-cap-reached' })
      return true
    }

    default:
      return false
  }
}

/**
 * Build message parts from the stream segments in their received order.
 * Citation sources remain a non-streaming footer rather than timeline items.
 */
function buildMessageParts(
  segments: ContentSegment[],
  sources: Array<SourceDocumentPart | SourceUrlPart>,
  isStreaming: boolean
): MessagePart[] {
  const parts: MessagePart[] = []

  for (const segment of segments) {
    if (segment.type === 'text' && segment.text && segment.text.length > 0) {
      const textPart: TextPart = {
        type: 'text',
        text: segment.text,
        state: isStreaming ? 'streaming' : 'done',
      }
      parts.push(textPart)
    } else if (segment.type === 'reasoning') {
      const reasoningPart: ReasoningPart = {
        type: 'reasoning',
        text: segment.reasoningText || '',
        state: segment.reasoningState || 'streaming',
        duration: segment.reasoningDuration,
      }
      parts.push(reasoningPart)
    } else if (segment.type === 'task' && segment.task) {
      parts.push({
        ...segment.task,
        state: !isStreaming && segment.task.state !== 'error' ? 'completed' : segment.task.state,
      })
    } else if (segment.type === 'tool') {
      if (segment.toolCall) parts.push(segment.toolCall)
      if (segment.toolResult) parts.push(segment.toolResult)
    } else if (segment.type === 'media-result' && segment.mediaResult) {
      parts.push(segment.mediaResult)
    } else if (segment.type === 'truncated') {
      parts.push({ type: 'truncated' })
    } else if (segment.type === 'iteration-cap-reached') {
      parts.push({ type: 'iteration-cap-reached' })
    }
  }

  if (sources.length > 0 && !isStreaming) {
    parts.push(...sources)
  }

  return parts
}

function hasRenderableStreamingProgress(
  segments: ContentSegment[],
  ragSources: Array<SourceDocumentPart | SourceUrlPart>,
  taskState: TaskState
): boolean {
  return (
    segments.some((segment) => {
      if (segment.type === 'text') return Boolean(segment.text?.trim())
      if (segment.type === 'reasoning') return true
      if (segment.type === 'tool') return Boolean(segment.toolCall || segment.toolResult)
      if (segment.type === 'task') return Boolean(segment.task)
      if (segment.type === 'media-result') return Boolean(segment.mediaResult)
      return segment.type === 'truncated' || segment.type === 'iteration-cap-reached'
    })
    || ragSources.length > 0
    || taskState.rag !== 'pending'
    || taskState.generating !== 'pending'
    || taskState.toolCalling !== 'pending'
    || taskState.compression !== 'pending'
  )
}

function buildErroredMessageParts(state: {
  segments: ContentSegment[]
  reasoningBlocks: Array<{ text: string; startTime: number; duration?: number; state: 'streaming' | 'done' }>
  currentReasoningIndex?: number
  ragSources: Array<SourceDocumentPart | SourceUrlPart>
  taskState: TaskState
  errorText: string
}): { parts: MessagePart[]; preservedProgress: boolean } {
  if (!hasRenderableStreamingProgress(
    state.segments,
    state.ragSources,
    state.taskState
  )) {
    const errorSegment: ContentSegment = { type: 'text', text: state.errorText }
    return {
      parts: buildMessageParts([errorSegment], [], false),
      preservedProgress: false,
    }
  }

  finalizeStreamingState(state)
  return {
    parts: buildMessageParts(state.segments, state.ragSources, false),
    preservedProgress: true,
  }
}

function finalizeStreamingState(state: {
  segments: ContentSegment[]
  reasoningBlocks: Array<{ text: string; startTime: number; duration?: number; state: 'streaming' | 'done' }>
  currentReasoningIndex?: number
  taskState: TaskState
}) {
  state.reasoningBlocks.forEach((block, index) => {
    if (block.state === 'streaming') {
      block.duration = Date.now() - block.startTime
      block.state = 'done'
    }

    const reasoningSegment = state.segments.find(
      segment => segment.type === 'reasoning' && segment.reasoningIndex === index
    )
    if (reasoningSegment) {
      reasoningSegment.reasoningState = 'done'
      reasoningSegment.reasoningDuration = block.duration
      reasoningSegment.reasoningText = block.text
    }
  })

  for (const segment of state.segments) {
    if (segment.type === 'tool' && segment.toolCall?.state === 'running') {
      segment.toolCall = { ...segment.toolCall, state: 'done' }
    }
    if (segment.type === 'task' && segment.task?.state === 'running') {
      segment.task = { ...segment.task, state: 'completed' }
    }
  }

  if (state.taskState.rag === 'running') state.taskState.rag = 'completed'
  if (state.taskState.generating === 'running') state.taskState.generating = 'completed'
  if (state.taskState.toolCalling === 'running') state.taskState.toolCalling = 'completed'
  if (state.taskState.compression === 'running') state.taskState.compression = 'completed'
  state.currentReasoningIndex = -1
}

function appendStoppedPart(parts: MessagePart[]): MessagePart[] {
  return parts.some(part => part.type === 'stopped') ? parts : [...parts, { type: 'stopped' }]
}

/**
 * Merge an incoming tool-call update into an existing one without letting
 * undefined fields clobber defined values, and without regressing a terminal
 * (done/error) state when a duplicate tool_call event arrives mid-stream.
 */
function mergeToolCall(existing: ToolCallPart, incoming: ToolCallPart): ToolCallPart {
  const merged: ToolCallPart = {
    ...existing,
    ...(incoming.toolName !== undefined ? { toolName: incoming.toolName } : {}),
    ...(incoming.toolDisplayName !== undefined ? { toolDisplayName: incoming.toolDisplayName } : {}),
    ...(incoming.input !== undefined ? { input: incoming.input } : {}),
    ...(incoming.state !== undefined ? { state: incoming.state } : {}),
  }
  if (existing.state === 'done' || existing.state === 'error') {
    merged.state = existing.state
  }
  return merged
}

/**
 * Get user-friendly error message based on error type
 * Returns an object with message and optional i18n key
 */
function isLikelyMessageKey(message: string): boolean {
  return /^[a-z0-9]+(?:[._-][a-z0-9]+)+$/i.test(message.trim())
}

function shouldUseChatBackendMessage(message: string): boolean {
  const trimmed = message.trim()
  if (!trimmed || trimmed.length > 200) return false
  if (isLikelyMessageKey(trimmed)) return false
  if (trimmed.includes('\n')) return false

  return !(
    trimmed.includes('Traceback')
    || trimmed.includes('Exception')
    || trimmed.includes('HTTP ')
    || trimmed.includes('Failed to fetch')
  )
}

function getHttpErrorMessage(
  status: number,
  tError: ReturnType<typeof useTranslations>,
  tAuth: ReturnType<typeof useTranslations>
): string {
  if (status === 401 || status === 403) {
    return tAuth('sessionExpired')
  }
  if (status === 404) {
    return tError('resourceNotFound')
  }
  if (status >= 500 && status < 600) {
    return tError('serverErrorDescription')
  }
  return getApiErrorMessage('requestFailed')
}

function getErrorMessage(
  error: ChatError,
  tError: ReturnType<typeof useTranslations>,
  tAuth: ReturnType<typeof useTranslations>
): string {
  if (error.msgKey === 'runRecoveryUnavailable') return tError('runRecoveryUnavailable')
  const { code, message, quotaType } = error

  if (
    message?.includes('fetch')
    || message?.includes('network')
    || message?.includes('Failed to fetch')
    || /connection error/i.test(message)
    || /econnrefused|econnreset|enotfound|socket hang up/i.test(message)
  ) {
    return tError('networkError')
  }

  if (message?.includes('timeout') || message?.includes('Timeout')) {
    return tError('timeout')
  }

  if (code === 6103 || code === 429 || quotaType) {
    const quotaTypeKey = quotaType === 'input'
      ? 'quotaTypeInput'
      : quotaType === 'output'
        ? 'quotaTypeOutput'
        : 'quotaTypeUsage'
    return tError('quotaExceeded', { type: tError(quotaTypeKey) })
  }

  if (code === 6105) {
    return tError('modelVisionNotSupported')
  }

  if (code === 6100 || message?.includes('No model found') || message?.includes('no_default_model') || message?.includes('no_chat_model')) {
    return tError('modelNotFound')
  }

  if (code === 6104) {
    return tError('modelNotAuthorized')
  }

  if ((code && code >= 2000 && code < 3000) || code === 401 || code === 403) {
    return tAuth('sessionExpired')
  }

  if ((code && code >= 4000 && code < 5000) || code === 404) {
    return tError('resourceNotFound')
  }

  if (code && code >= 500 && code < 600) {
    return tError('serverErrorDescription')
  }

  if (message?.includes('model') && message?.includes('configured')) {
    return tError('modelNotConfigured')
  }

  if (message && shouldUseChatBackendMessage(message)) {
    return message.trim()
  }

  return tError('unknown')
}

/**
 * Get i18n key for error code
 */
export function getErrorMsgKey(error: ChatError): string | undefined {
  const { code, message } = error

  // If server returned an i18n key
  if (error.msgKey) return error.msgKey
  if (message === 'model_vision_not_supported') return 'modelVisionNotSupported'

  // Map code to i18n key
  if (code === 6105) return 'modelVisionNotSupported'
  if (code === 6100) return 'modelNotFound'
  if (code === 6104) return 'modelNotAuthorized'
  if (code === 6103) return 'quotaExceeded'

  return undefined
}
