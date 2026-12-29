'use client'

import * as React from 'react'
import Link from '@/lib/link'
import { useTranslations } from '@/lib/i18n'
import {
  AlertCircle,
  ArrowDown,
  ArrowLeft,
  ChevronLeft,
  ChevronRight,
  ClipboardList,
  MoreHorizontal,
  RefreshCw,
  Trash2,
} from 'lucide-react'
import { toast } from 'sonner'
import { cn } from '@/lib/utils'
import {
  ApiError,
  agentsApi,
  parseSSEStream,
  colslandApi,
  uploadApi,
  type AgentRunAnswerPayload,
  type BotActivity,
  type ChatFileUrl,
  type ColslandBot,
  type PublicAgent,
} from '@/lib/api'
import { defaultChatAdapter } from '@/lib/chat/chat-adapter'
import { isRunOpenForInteractions } from '@/lib/chat/pending-approval'
import { useDocumentMetadata } from '@/lib/document-title'
import { useChat, type ChatImageContent } from '@/hooks/use-chat'
import { FullPageLoader } from '@/components/full-page-loader'
import { PendingAskUserForm, type ChatInputFile, type ChatMessage, type ChatPreviewPayload } from '@/components/chat'
import { useAuthenticatedAssetUrl } from '@/components/chat/authenticated-asset'
import { PendingToolApprovalCard } from '@/components/tool-interactions'
import { RunInteractionPanel } from '@/components/chat/run-interaction-panel'
import { CodePreviewCanvas } from '@/components/chat/code-preview-canvas'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { ResizableHandle, ResizablePanel, ResizablePanelGroup } from '@/components/ui/resizable'
import { Sheet, SheetContent, SheetTitle } from '@/components/ui/sheet'
import { BotComposer } from './bot-composer'
import { BotMessageTurn } from './bot-message-turn'
import { BotPortrait } from './bot-portrait'
import { BotRightPanel } from './bot-right-panel'
import { SummaryIcon } from './summary-icon'
import { deriveBotOrbState } from '../_lib/bot-bubbles'

export function BotChatWorkspace() {
  const t = useTranslations('platform.colslandBot')
  const tCommon = useTranslations('common')
  const [bot, setBot] = React.useState<ColslandBot | null>(null)
  const avatarAsset = useAuthenticatedAssetUrl(bot?.avatar_url ?? '')
  const avatarSrc = bot?.avatar_url ? avatarAsset.src : null
  const [updatingAvatar, setUpdatingAvatar] = React.useState(false)
  const [agent, setAgent] = React.useState<PublicAgent | null>(null)
  const [initialLoading, setInitialLoading] = React.useState(true)
  const [loadError, setLoadError] = React.useState(false)
  const [attempt, setAttempt] = React.useState(0)

  const [input, setInput] = React.useState('')
  const [files, setFiles] = React.useState<ChatInputFile[]>([])
  const [isUploading, setIsUploading] = React.useState(false)
  const [activePreview, setActivePreview] = React.useState<ChatPreviewPayload | null>(null)
  const [isPreviewResizing, setIsPreviewResizing] = React.useState(false)
  const [rightPanelOpen, setRightPanelOpen] = React.useState(false)
  const [isCompactViewport, setIsCompactViewport] = React.useState(false)
  const [clearDialogOpen, setClearDialogOpen] = React.useState(false)
  const [clearing, setClearing] = React.useState(false)
  const [showScrollBottom, setShowScrollBottom] = React.useState(false)
  const [feedConnected, setFeedConnected] = React.useState(false)
  const [justFinished, setJustFinished] = React.useState(false)
  const [activities, setActivities] = React.useState<BotActivity[]>([])
  const [activitiesLoading, setActivitiesLoading] = React.useState(true)

  const scrollRef = React.useRef<HTMLDivElement>(null)
  const isNearBottomRef = React.useRef(true)
  const activeConversationIdRef = React.useRef<string | null>(null)
  const feedRunsRef = React.useRef(new Map<string, string>())
  const finishedTimerRef = React.useRef<ReturnType<typeof globalThis.setTimeout> | null>(null)
  const isStreamingRef = React.useRef(false)
  const isBusyRef = React.useRef(false)
  const timelineTurnGenerationRef = React.useRef(0)
  const pendingTimelineReloadRef = React.useRef(false)
  const pendingPrimeRef = React.useRef<{ conversationId: string; history: { messages: typeof messages; activeRunId?: string | null; updatedAt?: string } } | null>(null)
  const seenDeliveredIdsRef = React.useRef(new Set<string>())
  const reloadTimelineRef = React.useRef<((targetConvId: string, force?: boolean) => Promise<void>) | null>(null)

  React.useEffect(() => () => {
    if (finishedTimerRef.current !== null) {
      globalThis.clearTimeout(finishedTimerRef.current)
    }
  }, [])

  React.useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return
    const media = window.matchMedia('(max-width: 1023px)')
    const sync = () => setIsCompactViewport(media.matches)
    sync()
    media.addEventListener('change', sync)
    return () => media.removeEventListener('change', sync)
  }, [])

  const headerOrbRef = React.useRef<HTMLDivElement>(null)
  const panelOrbRef = React.useRef<HTMLDivElement>(null)
  const orbFromRectRef = React.useRef<DOMRect | null>(null)

  const openPanel = React.useCallback(() => {
    orbFromRectRef.current = headerOrbRef.current?.getBoundingClientRect() ?? null
    setRightPanelOpen(true)
  }, [])
  const closePanel = React.useCallback(() => {
    orbFromRectRef.current = panelOrbRef.current?.getBoundingClientRect() ?? null
    setRightPanelOpen(false)
  }, [])
  const handlePanelOpenChange = React.useCallback(
    (next: boolean) => (next ? openPanel() : closePanel()),
    [openPanel, closePanel],
  )

  // Shared-element transition: fly the single Bot orb between header and panel.
  React.useLayoutEffect(() => {
    const from = orbFromRectRef.current
    orbFromRectRef.current = null
    const target = rightPanelOpen ? panelOrbRef.current : headerOrbRef.current
    if (!from || !target || typeof target.animate !== 'function') return
    const to = target.getBoundingClientRect()
    if (!to.width || !from.width) return
    const scale = from.width / to.width
    const dx = from.left + from.width / 2 - (to.left + to.width / 2)
    const dy = from.top + from.height / 2 - (to.top + to.height / 2)
    const reduce =
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches
    if (reduce) return
    target.animate(
      [
        { transform: `translate(${dx}px, ${dy}px) scale(${scale})` },
        { transform: 'translate(0, 0) scale(1)' },
      ],
      { duration: 380, easing: 'cubic-bezier(0.22, 1, 0.36, 1)' },
    )
  }, [rightPanelOpen])

  const handleBotUpdated = React.useCallback((updated: ColslandBot) => {
    setBot(updated)
    setAgent((prev) => (prev ? { ...prev, name: updated.name } : prev))
  }, [])

  const updateAvatar = async (file: File | null) => {
    if (updatingAvatar) return
    setUpdatingAvatar(true)
    try {
      let avatarAssetId: string | null = null
      if (file) {
        const upload = await uploadApi.uploadImage(file, 'colsland-bot-avatars')
        if (!upload.asset_id) throw new Error('Missing avatar asset ID')
        avatarAssetId = upload.asset_id
      }
      handleBotUpdated(await colslandApi.updateBot({ avatar_asset_id: avatarAssetId }))
      toast.success(t('customizeSaved'))
    } catch {
      toast.error(t('customizeSaveFailed'))
    } finally {
      setUpdatingAvatar(false)
    }
  }

  const {
    messages,
    isLoading: chatLoading,
    isStreaming,
    conversationId,
    runId,
    runStatus,
    pendingAskUserToolCallId,
    pendingToolApproval,
    pendingRunInputs,
    sendMessage,
    submitAskUser,
    regenerate,
    editMessage,
    switchVersion,
    stop,
    reconnect,
    refreshConversationState,
    primeConversationState,
    reset: resetChat,
    setMessages,
    setConversationId,
  } = useChat({
    agentId: agent?.id || '',
    api: defaultChatAdapter,
    conversationStatePush: feedConnected,
    onStreamEnd: () => {
      setJustFinished(true)
      if (finishedTimerRef.current !== null) {
        globalThis.clearTimeout(finishedTimerRef.current)
      }
      finishedTimerRef.current = globalThis.setTimeout(() => {
        finishedTimerRef.current = null
        setJustFinished(false)
      }, 1800)
      if (pendingTimelineReloadRef.current) {
        pendingTimelineReloadRef.current = false
        const targetConvId = activeConversationIdRef.current
        if (targetConvId) {
          void reloadTimelineRef.current?.(targetConvId, true)
        }
      }
    },
  })
  activeConversationIdRef.current = conversationId
  isStreamingRef.current = isStreaming
  isBusyRef.current = isStreaming || chatLoading

  const refreshConversationStateRef = React.useRef(refreshConversationState)
  refreshConversationStateRef.current = refreshConversationState

  const botDisplayName = agent?.name || bot?.name || t('entry')
  useDocumentMetadata({ title: botDisplayName })

  // Keep a single persistent effect; unstable useTranslations identity must not loop the loader.
  const tRef = React.useRef(t)
  tRef.current = t
  const primeRef = React.useRef(primeConversationState)
  primeRef.current = primeConversationState
  const setConversationIdRef = React.useRef(setConversationId)
  setConversationIdRef.current = setConversationId
  const setMessagesRef = React.useRef(setMessages)
  setMessagesRef.current = setMessages

  const reloadTimelineMessages = React.useCallback(async (targetConvId: string, force = false) => {
    if (!force && isBusyRef.current) {
      pendingTimelineReloadRef.current = true
      return
    }
    const turnGeneration = timelineTurnGenerationRef.current
    try {
      const history = await defaultChatAdapter.getConversation(targetConvId)
      if (activeConversationIdRef.current !== targetConvId) return
      if (timelineTurnGenerationRef.current !== turnGeneration) {
        if (isStreamingRef.current || isBusyRef.current) {
          pendingTimelineReloadRef.current = true
        }
        return
      }
      if (!force && isBusyRef.current) {
        pendingTimelineReloadRef.current = true
        return
      }
      setMessagesRef.current(history.messages)
      primeRef.current(targetConvId, history)
    } catch {
      refreshConversationStateRef.current?.()
    }
  }, [])
  reloadTimelineRef.current = reloadTimelineMessages

  React.useEffect(() => {
    if (isStreaming || !pendingTimelineReloadRef.current) return
    const targetConvId = activeConversationIdRef.current
    if (!targetConvId) return
    pendingTimelineReloadRef.current = false
    void reloadTimelineRef.current?.(targetConvId)
  }, [isStreaming, conversationId])

  // Load the user's unique Bot, its agent metadata, and its single persistent thread.
  React.useEffect(() => {
    let active = true
    setInitialLoading(true)
    setLoadError(false)

    const load = async () => {
      try {
        const botData = await colslandApi.getBot()
        if (!active) return
        setBot(botData)

        const [agentData, history, activitiesRes] = await Promise.all([
          defaultChatAdapter.getAgent(botData.agent_id),
          botData.conversation_id
            ? defaultChatAdapter.getConversation(botData.conversation_id).catch(() => {
                toast.error(tRef.current('loadConversationFailed'))
                return null
              })
            : Promise.resolve(null),
          botData.conversation_id
            ? colslandApi
                .listActivities(botData.conversation_id)
                .catch(() => null)
            : Promise.resolve(null),
        ])
        if (!active) return
        setAgent(agentData)
        if (botData.conversation_id && activitiesRes) {
          const initialItems = activitiesRes.items ?? []
          seenDeliveredIdsRef.current = new Set(
            initialItems
              .filter((item) => item.callback_status === 'delivered')
              .map((item) => `${item.id}:${item.card_message_id ?? item.finished_at ?? ''}`),
          )
          setActivities(initialItems)
        } else {
          seenDeliveredIdsRef.current = new Set()
          setActivities([])
        }
        setActivitiesLoading(false)

        if (botData.conversation_id && history) {
          pendingPrimeRef.current = {
            conversationId: botData.conversation_id,
            history,
          }
          setMessagesRef.current(history.messages)
          primeRef.current(botData.conversation_id, history)
          setConversationIdRef.current(botData.conversation_id)
        }
      } catch {
        if (active) {
          setLoadError(true)
          setActivitiesLoading(false)
        }
      } finally {
        if (active) setInitialLoading(false)
      }
    }

    void load()
    return () => {
      active = false
    }
  }, [attempt])

  // Re-prime loaded history once `agent.id` is committed so `useChat` never
  // drops the initial snapshot when `primeConversationState` ran while `agentId === ''`.
  React.useEffect(() => {
    const pending = pendingPrimeRef.current
    if (!agent?.id || !pending) return
    pendingPrimeRef.current = null
    primeRef.current(pending.conversationId, pending.history)
  }, [agent?.id])

  // Subscribe to cross-tab run status updates for the Bot agent.
  React.useEffect(() => {
    const agentId = agent?.id
    if (!agentId || !defaultChatAdapter.streamConversationFeed) return

    let cancelled = false
    let abort: (() => void) | undefined
    let retry: ReturnType<typeof globalThis.setTimeout> | undefined
    let failures = 0
    let receivedSnapshot = false

    const connect = async () => {
      if (cancelled) return
      let firstSnapshot = true
      try {
        const source = defaultChatAdapter.streamConversationFeed!(agentId)
        abort = source.abort
        const response = await source.stream
        if (!response.ok) throw new Error(`Conversation feed failed (${response.status})`)
        for await (const event of parseSSEStream(response)) {
          if (cancelled) return
          if (event.event !== 'snapshot') continue
          const data = event.data as { items?: unknown; changed?: unknown }
          if (!Array.isArray(data?.items)) continue
          setFeedConnected(true)
          const nextRuns = new Map<string, string>()
          for (const item of data.items) {
            if (!item || typeof item !== 'object') continue
            const { conversation_id, status } = item as {
              conversation_id?: unknown
              status?: unknown
            }
            if (typeof conversation_id !== 'string') continue
            nextRuns.set(conversation_id, `${String(status)}`)
          }
          const currentId = activeConversationIdRef.current
          const reconnected = firstSnapshot && receivedSnapshot
          const runChanged = Boolean(
            currentId && nextRuns.get(currentId) !== feedRunsRef.current.get(currentId),
          )
          feedRunsRef.current = nextRuns
          failures = 0
          if (currentId && (runChanged || reconnected)) {
            refreshConversationStateRef.current?.()
          }
          receivedSnapshot = true
          firstSnapshot = false
        }
      } catch {
        // Retry with bounded backoff.
      }
      if (!cancelled) {
        setFeedConnected(false)
        const delay = Math.min(30000, 1000 * 2 ** Math.min(failures++, 5))
        retry = globalThis.setTimeout(() => {
          retry = undefined
          void connect()
        }, delay + Math.random() * delay * 0.2)
      }
    }

    void connect()
    return () => {
      cancelled = true
      if (retry) globalThis.clearTimeout(retry)
      abort?.()
    }
  }, [agent?.id])

  // Subscribe to real-time background BotActivity updates and timeline injections.
  React.useEffect(() => {
    if (!agent?.id || !conversationId) return

    let cancelled = false
    let abort: (() => void) | undefined
    let retry: ReturnType<typeof globalThis.setTimeout> | undefined
    let failures = 0

    const markDeliveredAndMaybeReload = (items: BotActivity[]) => {
      let hasNewDelivered = false
      for (const item of items) {
        if (item.callback_status === 'delivered') {
          const deliveryKey = `${item.id}:${item.card_message_id ?? item.finished_at ?? ''}`
          if (!seenDeliveredIdsRef.current.has(deliveryKey)) {
            seenDeliveredIdsRef.current.add(deliveryKey)
            hasNewDelivered = true
          }
        }
      }
      if (hasNewDelivered) {
        void reloadTimelineRef.current?.(conversationId)
      }
    }

    const upsertActivity = (incoming: BotActivity) => {
      setActivities((prev) => {
        const index = prev.findIndex((item) => item.id === incoming.id)
        if (index === -1) return [incoming, ...prev]
        const next = [...prev]
        next[index] = incoming
        return next
      })
      markDeliveredAndMaybeReload([incoming])
    }

    const connect = async () => {
      if (cancelled) return
      try {
        const source = colslandApi.streamActivities(conversationId)
        abort = source.abort
        const response = await source.stream
        if (!response.ok) throw new Error(`Activities stream failed (${response.status})`)
        failures = 0
        for await (const event of parseSSEStream(response)) {
          if (cancelled) return
          const eventName = event.event as string
          if (eventName === 'snapshot') {
            const payload = event.data as { items?: BotActivity[] }
            if (Array.isArray(payload?.items)) {
              setActivities(payload.items)
              setActivitiesLoading(false)
              markDeliveredAndMaybeReload(payload.items)
            }
          } else if (
            eventName === 'activity_created' ||
            eventName === 'activity_patch'
          ) {
            const incoming = event.data as BotActivity
            if (incoming && typeof incoming.id === 'string') {
              upsertActivity(incoming)
            }
          } else if (eventName === 'timeline_updated') {
            void reloadTimelineRef.current?.(conversationId)
          }
        }
      } catch {
        // Retry with bounded exponential backoff.
      }
      if (!cancelled) {
        const delay = Math.min(30000, 1000 * 2 ** Math.min(failures++, 5))
        retry = globalThis.setTimeout(() => {
          retry = undefined
          void connect()
        }, delay + Math.random() * delay * 0.2)
      }
    }

    void connect()
    return () => {
      cancelled = true
      if (retry) globalThis.clearTimeout(retry)
      abort?.()
    }
  }, [agent?.id, conversationId])

  const handleCancelActivity = React.useCallback(async (activityId: string) => {
    try {
      const updated = await colslandApi.cancelActivity(activityId)
      setActivities((prev) =>
        prev.map((item) => (item.id === updated.id ? updated : item)),
      )
      toast.success(tRef.current('activityCancelled'))
    } catch {
      toast.error(tRef.current('activityCancelFailed'))
    }
  }, [])

  const handleEditMessage = React.useCallback(
    async (messageId: string, content: string) => {
      timelineTurnGenerationRef.current += 1
      await editMessage(messageId, content)
    },
    [editMessage],
  )

  const handleRegenerate = React.useCallback(
    (messageId: string) => {
      timelineTurnGenerationRef.current += 1
      regenerate(messageId)
    },
    [regenerate],
  )

  const handleSwitchVersion = React.useCallback(
    (messageId: string, versionIndex: number) => {
      timelineTurnGenerationRef.current += 1
      switchVersion(messageId, versionIndex)
    },
    [switchVersion],
  )

  const scrollToBottom = React.useCallback((behavior: ScrollBehavior = 'smooth') => {
    const el = scrollRef.current
    if (!el) return
    if (typeof el.scrollTo === 'function') {
      el.scrollTo({ top: el.scrollHeight, behavior })
    } else {
      el.scrollTop = el.scrollHeight
    }
  }, [])

  // Auto-scroll when messages arrive and user is near the bottom.
  React.useEffect(() => {
    if (!initialLoading && isNearBottomRef.current) {
      scrollToBottom(isStreaming ? 'auto' : 'smooth')
    }
  }, [messages, isStreaming, initialLoading, scrollToBottom])

  const handleScroll = React.useCallback(() => {
    const el = scrollRef.current
    if (!el) return
    const distance = el.scrollHeight - el.scrollTop - el.clientHeight
    const nearBottom = distance < 120
    isNearBottomRef.current = nearBottom
    setShowScrollBottom(!nearBottom && messages.length > 0)
  }, [messages.length])

  const handleSubmit = async (message: string, submittedFiles?: ChatInputFile[]) => {
    const filesToProcess = submittedFiles ?? files
    if (!message.trim() && filesToProcess.length === 0) return

    let fileUrls: ChatFileUrl[] | undefined
    const images: ChatImageContent[] | undefined = undefined

    if (agent && filesToProcess.length > 0) {
      if (chatLoading || isStreaming) {
        return
      }
      setIsUploading(true)
      try {
        const uploaded = await Promise.all(
          filesToProcess.map(async (item) => {
            const category = item.isDocument ? 'documents' : 'files'
            setFiles((prev) =>
              prev.map((file) =>
                file.id === item.id
                  ? { ...file, isUploading: true, uploadProgress: 0 }
                  : file,
              ),
            )
            const result = await defaultChatAdapter.uploadFile(
              item.file,
              category,
              (progress) => {
                setFiles((prev) =>
                  prev.map((file) =>
                    file.id === item.id
                      ? { ...file, isUploading: true, uploadProgress: progress.percent }
                      : file,
                  ),
                )
              },
            )
            setFiles((prev) =>
              prev.map((file) =>
                file.id === item.id
                  ? { ...file, isUploading: false, uploadProgress: 100 }
                  : file,
              ),
            )
            return {
              asset_id: result.asset_id,
              filename: item.name,
              url: result.url,
              size: item.size,
              mime_type: item.type,
            }
          }),
        )
        fileUrls = uploaded
      } catch (err) {
        if (err instanceof ApiError && err.code === 1001) {
          const payload = err.data as { allowed?: string[] } | undefined
          const allowed = payload?.allowed?.join(', ')
          toast.error(
            allowed
              ? tCommon('invalidFileTypeWithAllowed', { allowed })
              : tCommon('invalidFileType'),
          )
        } else {
          toast.error(t('loadFailed'))
        }
        setFiles((prev) =>
          prev.map((file) => ({
            ...file,
            isUploading: false,
            uploadProgress: undefined,
          })),
        )
        return
      } finally {
        setIsUploading(false)
      }
    }

    timelineTurnGenerationRef.current += 1
    setInput('')
    setFiles([])
    isNearBottomRef.current = true
    await sendMessage(message, images, fileUrls)
  }

  const handleClearConversation = async () => {
    timelineTurnGenerationRef.current += 1
    if (!conversationId) {
      resetChat()
      setActivities([])
      seenDeliveredIdsRef.current = new Set()
      pendingTimelineReloadRef.current = false
      setClearDialogOpen(false)
      return
    }
    setClearing(true)
    try {
      await defaultChatAdapter.deleteConversation(conversationId)
      resetChat()
      setActivities([])
      seenDeliveredIdsRef.current = new Set()
      pendingTimelineReloadRef.current = false
      setActivePreview(null)
      setClearDialogOpen(false)
    } catch {
      toast.error(t('clearFailed'))
    } finally {
      setClearing(false)
    }
  }

  const hasActiveActivities = activities.some(
    (item) => item.status === 'queued' || item.status === 'running',
  )
  const waitingActivities = activities.filter(
    (item) =>
      item.status === 'waiting_approval' || item.status === 'waiting_input',
  )
  const waitingApprovalActivities = waitingActivities.filter(
    (item) =>
      item.pending_interaction?.kind === 'approval' &&
      Boolean(item.pending_interaction.execution_id),
  )
  const waitingAskUserActivities = waitingActivities.filter(
    (item) =>
      item.pending_interaction?.kind === 'ask_user' &&
      Boolean(item.pending_interaction.run_id) &&
      Boolean(item.pending_interaction.tool_call_id),
  )
  const visibleWaitingApprovalActivities = waitingApprovalActivities.filter(
    (item) =>
      item.pending_interaction?.execution_id !== pendingToolApproval?.executionId,
  )
  const visibleWaitingAskUserActivities = waitingAskUserActivities.filter(
    (item) => item.pending_interaction?.tool_call_id !== pendingAskUserToolCallId,
  )
  const hasInteractionCards = Boolean(
    pendingToolApproval ||
      visibleWaitingApprovalActivities.length > 0 ||
      pendingAskUserToolCallId ||
      visibleWaitingAskUserActivities.length > 0,
  )

  const submitWaitingActivityAnswer = async (
    activity: BotActivity,
    toolCallId: string,
    answer: AgentRunAnswerPayload,
  ) => {
    const pending = activity.pending_interaction
    if (!agent?.id || !pending?.run_id) return
    await agentsApi.postRunAnswer(agent.id, pending.run_id, {
      tool_call_id: toolCallId,
      answers: answer.answers,
      ...(answer.skipped !== undefined ? { skipped: answer.skipped } : {}),
    })
    const targetConvId = activity.bot_conversation_id || activeConversationIdRef.current
    if (!targetConvId) return
    try {
      const result = await colslandApi.listActivities(targetConvId)
      if (activeConversationIdRef.current === targetConvId) {
        setActivities(result.items ?? [])
      }
    } catch {
      // SSE reconciliation will refresh the activity if the list request fails.
    }
  }

  const lastMessage = messages[messages.length - 1]
  const hasLastError = Boolean(
    lastMessage?.role === 'assistant' && lastMessage.metadata?.isError,
  )
  const orbState = deriveBotOrbState({
    isStreaming,
    isLoading: chatLoading,
    runStatus,
    hasPendingInteraction: Boolean(pendingToolApproval || pendingAskUserToolCallId),
    hasActiveActivities,
    hasWaitingActivities: waitingActivities.length > 0,
    hasError: hasLastError,
    isTyping: input.trim().length > 0,
    justFinished,
  })

  if (initialLoading) {
    return <FullPageLoader />
  }

  if (loadError || !bot || !agent) {
    return (
      <main className="flex h-svh flex-col items-center justify-center bg-background p-4">
        <Alert variant="destructive" className="max-w-md">
          <AlertCircle className="h-4 w-4" aria-hidden="true" />
          <AlertTitle>{t('entry')}</AlertTitle>
          <AlertDescription>{t('loadFailed')}</AlertDescription>
        </Alert>
        <div className="mt-4 flex items-center gap-2">
          <Button variant="outline" onClick={() => setAttempt((value) => value + 1)}>
            <RefreshCw className="mr-2 size-4" aria-hidden="true" />
            {t('retry')}
          </Button>
          <Button variant="ghost" render={<Link href="/colsland" />} nativeButton={false}>
            <ArrowLeft className="mr-2 size-4" aria-hidden="true" />
            {t('backToColsland')}
          </Button>
        </div>
      </main>
    )
  }

  const lastAssistantIndex = (() => {
    for (let i = messages.length - 1; i >= 0; i -= 1) {
      if (messages[i].role === 'assistant') return i
    }
    return -1
  })()

  const showPendingDots =
    (chatLoading || runStatus === 'queued' || runStatus === 'waiting' || runStatus === 'stopping') &&
    (lastMessage?.role !== 'assistant' ||
      (lastMessage.parts.every((part) => part.type !== 'text' || !part.text.trim()) &&
        !lastMessage.metadata?.isError))

  const waitingLabel =
    runStatus === 'queued'
      ? t('queued')
      : runStatus === 'waiting'
        ? t('waiting')
        : runStatus === 'stopping'
          ? t('stopping')
          : null

  return (
    <div className="flex h-svh w-full overflow-hidden bg-background">
      <div className="h-full min-w-0 flex-1">
        <ResizablePanelGroup orientation="horizontal" className="h-full">
          <ResizablePanel defaultSize={activePreview ? '62%' : '100%'} minSize={360}>
            <div className="relative flex h-full min-h-0 flex-col bg-background">
              {/* Minimal floating top bar with soft canvas fade */}
              <header className="pointer-events-none fixed inset-x-0 top-0 z-20 flex items-start justify-between bg-gradient-to-b from-background via-background/85 to-transparent px-4 pb-6 pt-3 sm:px-5 md:absolute">
                <Link
                  href="/colsland"
                  aria-label={t('backToColsland')}
                  className="pointer-events-auto inline-flex size-9 items-center justify-center rounded-full text-foreground/80 transition-colors hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                >
                  <ChevronLeft className="size-5" aria-hidden="true" />
                </Link>

                {!rightPanelOpen && (
                  <button
                    type="button"
                    data-testid="bot-header-trigger"
                    aria-label={t('openPanel')}
                    aria-expanded={false}
                    onClick={openPanel}
                    className="pointer-events-auto group flex flex-col items-center rounded-2xl px-2 py-0.5 transition-opacity hover:opacity-90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  >
                    <div ref={headerOrbRef} className="relative flex size-[52px] items-center justify-center">
                      <BotPortrait src={avatarSrc} state={orbState} />
                    </div>
                    <span className="mt-1.5 z-10 inline-flex items-center gap-0.5 rounded-full border border-border/70 bg-background/95 py-0.5 pl-3 pr-2 text-[14px] font-medium text-foreground shadow-[0_1px_4px_rgba(0,0,0,0.06)] transition-colors group-hover:bg-muted/80">
                      <span>{botDisplayName}</span>
                      <ChevronRight className="size-3 text-muted-foreground" aria-hidden="true" />
                    </span>
                  </button>
                )}

                <div className="pointer-events-auto flex items-center gap-1">
                  <DropdownMenu>
                    <DropdownMenuTrigger
                      aria-label={t('moreActions')}
                      className="inline-flex size-11 items-center justify-center rounded-full text-foreground/70 transition-colors hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring md:size-7"
                    >
                      <MoreHorizontal className="size-4" aria-hidden="true" />
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end">
                      <DropdownMenuItem render={<Link href="/colsland/todo" />}>
                        <ClipboardList className="mr-2 size-4" aria-hidden="true" />
                        {t('openTodo')}
                      </DropdownMenuItem>
                      {messages.length > 0 && (
                        <>
                          <DropdownMenuSeparator />
                          <DropdownMenuItem
                            variant="destructive"
                            onClick={() => setClearDialogOpen(true)}
                          >
                            <Trash2 className="mr-2 size-4" aria-hidden="true" />
                            {t('clearConversation')}
                          </DropdownMenuItem>
                        </>
                      )}
                    </DropdownMenuContent>
                  </DropdownMenu>

                  {!rightPanelOpen && (
                    <Tooltip>
                      <TooltipTrigger
                        render={
                          <button
                            type="button"
                            data-testid="bot-panel-open"
                            aria-label={t('openPanel')}
                            aria-expanded={false}
                            onClick={openPanel}
                            className="inline-flex size-11 items-center justify-center rounded-full text-foreground/70 transition-colors hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring md:size-7"
                          >
                            <SummaryIcon className="size-4" />
                          </button>
                        }
                      />
                      <TooltipContent>{t('openPanel')}</TooltipContent>
                    </Tooltip>
                  )}
                </div>
              </header>

              {/* Continuous IM-style thread */}
              <main
                ref={scrollRef}
                onScroll={handleScroll}
                className="min-h-0 flex-1 overflow-y-auto scroll-smooth"
              >
                <div
                  className={cn(
                    'mx-auto flex min-h-full w-full max-w-[740px] flex-col px-4 pb-8 sm:px-6',
                    rightPanelOpen ? 'pt-16' : 'pt-28',
                  )}
                >
                {messages.length === 0 ? (
                  <div className="flex flex-1 flex-col items-center justify-center py-12 text-center">
                    <p className="text-lg font-medium tracking-tight text-foreground">
                      {botDisplayName}
                    </p>
                    <p className="mt-2 max-w-sm text-sm leading-relaxed text-muted-foreground">
                      {t('emptyHint')}
                    </p>
                  </div>
                ) : (
                  <div className="flex flex-col gap-5">
                    {messages.map((message, index) => (
                      <BotMessageTurn
                        key={message.id}
                        message={message}
                        isLastAssistant={index === lastAssistantIndex}
                        isStreaming={isStreaming}
                        activities={activities}
                        onOpenActivityPanel={openPanel}
                        onEditMessage={handleEditMessage}
                        onRegenerate={handleRegenerate}
                        onSwitchVersion={handleSwitchVersion}
                        onOpenPreview={setActivePreview}
                      />
                    ))}

                    {showPendingDots && (
                      <div
                        data-testid="bot-thinking-bubble"
                        className="inline-flex w-fit items-center gap-2 rounded-[20px] bg-[#f2f2f3] px-4 py-3 text-sm text-muted-foreground dark:bg-muted/85"
                      >
                        <span className="flex items-center gap-1" aria-hidden="true">
                          <span className="size-1.5 animate-pulse rounded-full bg-muted-foreground/75 [animation-delay:0ms]" />
                          <span className="size-1.5 animate-pulse rounded-full bg-muted-foreground/75 [animation-delay:160ms]" />
                          <span className="size-1.5 animate-pulse rounded-full bg-muted-foreground/75 [animation-delay:320ms]" />
                        </span>
                        {waitingLabel && <span className="text-xs">{waitingLabel}</span>}
                      </div>
                    )}
                  </div>
                )}
              </div>
            </main>

            {showScrollBottom && (
              <button
                type="button"
                aria-label={t('scrollToBottom')}
                onClick={() => scrollToBottom('smooth')}
                className="absolute bottom-24 left-1/2 z-10 inline-flex size-8 -translate-x-1/2 items-center justify-center rounded-full border border-border/70 bg-background/95 text-muted-foreground shadow-sm transition-colors hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <ArrowDown className="size-4" aria-hidden="true" />
              </button>
            )}

            {/* Floating bottom full-pill composer */}
            <div className="shrink-0 bg-gradient-to-t from-background via-background/95 to-transparent pb-4 pt-2 sm:pb-6">
              {pendingToolApproval && (
                <div className="mx-auto mb-2 w-full max-w-[740px] px-4 sm:px-6">
                  <PendingToolApprovalCard
                    key={pendingToolApproval.executionId}
                    executionId={pendingToolApproval.executionId}
                    toolName={pendingToolApproval.toolName}
                    toolDescription={pendingToolApproval.toolDescription}
                    onRefreshRun={reconnect}
                  />
                </div>
              )}
              {visibleWaitingApprovalActivities.map((activity) => {
                const approval = activity.pending_interaction
                const executionId = approval?.execution_id
                if (!approval || !executionId) return null
                return (
                  <div
                    key={`approval-${activity.id}-${executionId}`}
                    className="mx-auto mb-2 w-full max-w-[740px] px-4 sm:px-6"
                  >
                    <PendingToolApprovalCard
                      executionId={executionId}
                      toolName={approval.tool_name || 'tool'}
                      onRefreshRun={() => {
                        if (conversationId) {
                          void colslandApi
                            .listActivities(conversationId)
                            .then((res) => setActivities(res.items ?? []))
                            .catch(() => undefined)
                        }
                      }}
                    />
                  </div>
                )
              })}
              {pendingAskUserToolCallId && (
                <div className="mx-auto mb-2 w-full max-w-[740px] px-4 sm:px-6">
                  <PendingAskUserForm
                    messages={messages}
                    pendingToolCallId={pendingAskUserToolCallId}
                    disabled={Boolean(isStreaming)}
                    onSubmit={submitAskUser}
                  />
                </div>
              )}
              {visibleWaitingAskUserActivities.map((activity) => {
                const pending = activity.pending_interaction
                const toolCallId = pending?.tool_call_id
                if (!pending || !toolCallId) return null
                const askUserMessages: ChatMessage[] = [
                  {
                    id: `activity-ask-user-${activity.id}`,
                    role: 'assistant',
                    parts: [
                      {
                        type: 'tool-call',
                        toolCallId,
                        toolName: 'ask_user',
                        input: pending.tool_input ?? {},
                        state: 'running',
                      },
                    ],
                  },
                ]
                return (
                  <div
                    key={`ask-${activity.id}-${toolCallId}`}
                    className="mx-auto mb-2 w-full max-w-[740px] px-4 sm:px-6"
                  >
                    <PendingAskUserForm
                      messages={askUserMessages}
                      pendingToolCallId={toolCallId}
                      onSubmit={(submittedToolCallId, answer) =>
                        submitWaitingActivityAnswer(activity, submittedToolCallId, answer)
                      }
                    />
                  </div>
                )
              })}
              {!hasInteractionCards && pendingRunInputs && pendingRunInputs.length > 0 && (
                <div className="mx-auto mb-2 w-full max-w-[740px] px-4 sm:px-6">
                  <div className="flex items-center gap-2 rounded-full bg-[#f2f2f3] px-3.5 py-1.5 text-xs text-muted-foreground dark:bg-muted">
                    <span className="size-2 shrink-0 animate-pulse rounded-full bg-[#22a7f2]" />
                    <span className="truncate text-foreground/90">
                      {pendingRunInputs[0].content}
                    </span>
                    {pendingRunInputs.length > 1 && (
                      <span className="ml-auto shrink-0 tabular-nums">
                        +{pendingRunInputs.length - 1}
                      </span>
                    )}
                  </div>
                </div>
              )}

              <RunInteractionPanel
                runId={runId}
                enabled={isRunOpenForInteractions(runStatus)}
                onRefreshRun={reconnect}
                className="mx-auto mb-2 w-full max-w-[740px] px-4 sm:px-6"
              />

              <BotComposer
                value={input}
                onChange={setInput}
                onSubmit={handleSubmit}
                onStop={stop}
                disabled={runStatus === 'waiting'}
                isLoading={chatLoading || runStatus === 'waiting'}
                isStreaming={isStreaming}
                isUploading={isUploading}
                allowAttachments={Boolean(agent.enable_attachments)}
                files={files}
                onFilesChange={setFiles}
              />
            </div>
          </div>
        </ResizablePanel>

        {activePreview && (
          <>
            <ResizableHandle
              withHandle
              className="max-md:hidden"
              onPointerDown={() => setIsPreviewResizing(true)}
              onPointerUp={() => setIsPreviewResizing(false)}
              onPointerCancel={() => setIsPreviewResizing(false)}
            />
            <ResizablePanel
              defaultSize="38%"
              minSize={360}
              className="max-md:!fixed max-md:!inset-0 max-md:!z-50 max-md:!h-dvh max-md:!w-screen max-md:!min-w-0 max-md:!max-w-none md:!relative md:!inset-auto md:!z-auto md:!h-auto md:!w-auto"
            >
              <CodePreviewCanvas
                key={activePreview.id}
                preview={activePreview}
                onClose={() => setActivePreview(null)}
                isResizing={isPreviewResizing}
              />
            </ResizablePanel>
          </>
        )}
      </ResizablePanelGroup>
      </div>

      {rightPanelOpen && !activePreview && !isCompactViewport && (
        <aside className="h-full w-[340px] shrink-0 border-l border-border/60 bg-background xl:w-[360px]">
          <BotRightPanel
            bot={bot}
            botDisplayName={botDisplayName}
            avatarSrc={avatarSrc}
            updatingAvatar={updatingAvatar}
            onAvatarChange={updateAvatar}
            orbState={orbState}
            messages={messages}
            activities={activities}
            activitiesLoading={activitiesLoading}
            onCancelActivity={handleCancelActivity}
            onClose={closePanel}
            orbRef={panelOrbRef}
            onBotUpdated={handleBotUpdated}
            onOpenPreview={setActivePreview}
          />
        </aside>
      )}

      {isCompactViewport && (
        <Sheet open={rightPanelOpen && !activePreview} onOpenChange={handlePanelOpenChange}>
          <SheetContent
            side="right"
            showCloseButton={false}
            className="w-[min(92vw,360px)] p-0 sm:max-w-[360px]"
          >
            <SheetTitle className="sr-only">{botDisplayName}</SheetTitle>
            <BotRightPanel
              bot={bot}
              botDisplayName={botDisplayName}
              avatarSrc={avatarSrc}
              updatingAvatar={updatingAvatar}
              onAvatarChange={updateAvatar}
              orbState={orbState}
              messages={messages}
              activities={activities}
              activitiesLoading={activitiesLoading}
              onCancelActivity={handleCancelActivity}
              onClose={closePanel}
            orbRef={panelOrbRef}
              onBotUpdated={handleBotUpdated}
              onOpenPreview={setActivePreview}
            />
          </SheetContent>
        </Sheet>
      )}

      <Dialog open={clearDialogOpen} onOpenChange={setClearDialogOpen}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>{t('clearConversationTitle')}</DialogTitle>
            <DialogDescription>{t('clearConversationDescription')}</DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button
              variant="outline"
              disabled={clearing}
              onClick={() => setClearDialogOpen(false)}
            >
              {t('cancel')}
            </Button>
            <Button
              variant="destructive"
              disabled={clearing}
              onClick={() => void handleClearConversation()}
            >
              {t('confirmClear')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
