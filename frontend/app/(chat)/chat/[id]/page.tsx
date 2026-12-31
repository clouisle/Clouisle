'use client'

import * as React from 'react'
import { useParams, useRouter, useSearchParams } from '@/lib/navigation'
import Link from '@/lib/link'
import Image from '@/lib/image'
import { useTranslations } from '@/lib/i18n'
import {
  Loader2,
  LogIn,
  ArrowLeft,
  AlertCircle,
  SquarePen,
  PanelLeftClose,
  PanelLeft,
  MessageSquare,
  Trash2,
  MoreHorizontal,
  Sparkles,
  Pencil,
} from 'lucide-react'
import {
  ApiError,
  parseSSEStream,
  type PublicAgent,
  type ConversationListItem,
  type ChatFileUrl,
} from '@/lib/api'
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
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { cn } from '@/lib/utils'
import {
  ChatContainer,
  ChatInput,
  PendingAskUserForm,
  type ChatInputFile,
  type ChatPreviewPayload,
} from '@/components/chat'
import { useChat, type ChatImageContent } from '@/hooks/use-chat'
import { isRunOpenForInteractions } from '@/lib/chat/pending-approval'
import { consumeMcpDraft } from '@/lib/chat/mcp-draft'
import { useDocumentMetadata } from '@/lib/document-title'
import { PendingToolApprovalCard } from '@/components/tool-interactions'
import { RunInteractionPanel } from '@/components/chat/run-interaction-panel'
import { FullPageLoader } from '@/components/full-page-loader'
import { Skeleton } from '@/components/ui/skeleton'
import { defaultChatAdapter, type ChatPageAdapter } from '@/lib/chat/chat-adapter'
import { mergeConversationItems } from '@/lib/chat/conversation-list'
import {Alert, AlertDescription, AlertTitle} from "@/components/ui/alert";
import { ResizableHandle, ResizablePanel, ResizablePanelGroup } from '@/components/ui/resizable'
import { CodePreviewCanvas } from '@/components/chat/code-preview-canvas'
import {
} from '@/components/ui/collapsible'
import { toast } from 'sonner'

export interface PublicChatPageProps {
  agentId?: string
  basePath?: string
  backHref?: string
  backLabel?: string
  adapter?: ChatPageAdapter
  embedMode?: boolean
  mode?: 'fullscreen' | 'bubble'
  onConversationChange?: (conversationId: string) => void
  onClose?: () => void
}

const CHAT_PANEL_MIN_WIDTH = 400
const CONVERSATION_PAGE_SIZE = 15

function showUploadValidationError(error: unknown, tCommon: ReturnType<typeof useTranslations>) {
  if (error instanceof ApiError && error.code === 1001) {
    const payload = error.data as { allowed?: string[] } | undefined
    const allowed = payload?.allowed?.join(', ')
    toast.error(
      allowed
        ? tCommon('invalidFileTypeWithAllowed', { allowed })
        : tCommon('invalidFileType')
    )
  }
}

export default function PublicChatPage(props: PublicChatPageProps) {
  const { id } = useParams<{ id: string }>()
  const agentId = props.agentId ?? id
  return <AgentChat key={agentId} {...props} agentId={agentId} />
}

function AgentChat({
  agentId,
  basePath,
  backHref,
  backLabel,
  adapter = defaultChatAdapter,
  embedMode = false,
  mode = 'fullscreen',
  onConversationChange: onExternalConversationChange,
  onClose,
}: PublicChatPageProps) {
  const router = useRouter()
  const searchParams = useSearchParams()
  const conversationParam = searchParams.get('conversation')
  const t = useTranslations('publicChat')
  const tCommon = useTranslations('common')
  const tChatMessage = useTranslations('chat.message')
  const tChat = useTranslations('chat')

  const [agent, setAgent] = React.useState<PublicAgent | null>(null)
  const [isLoading, setIsLoading] = React.useState(true)
  const [error, setError] = React.useState<string | null>(null)
  const [isLoggedIn, setIsLoggedIn] = React.useState<boolean | null>(null)
  const showHistory = !embedMode || ((agent?.embed_config as Record<string, unknown> | undefined)?.show_history !== false)

  // Sidebar state - collapsed by default on mobile
  const [sidebarOpen, setSidebarOpen] = React.useState(() => {
    if (typeof window !== 'undefined') {
      return window.innerWidth >= 768 // md breakpoint
    }
    return true
  })
  const [conversations, setConversations] = React.useState<ConversationListItem[]>([])
  const conversationsRef = React.useRef<ConversationListItem[]>([])
  const updateConversations = React.useCallback((
    update: (previous: ConversationListItem[]) => ConversationListItem[],
  ) => {
    const next = update(conversationsRef.current)
    conversationsRef.current = next
    setConversations(next)
    return next
  }, [])
  const [runningConversationIds, setRunningConversationIds] = React.useState<Set<string>>(() => new Set())
  const [conversationFeedConnected, setConversationFeedConnected] = React.useState(false)
  const conversationLoadGenerationRef = React.useRef(0)
  const conversationFeedRunsRef = React.useRef(new Map<string, string>())
  const activeConversationIdRef = React.useRef<string | null>(null)
  const pendingConversationTitleRefreshRef = React.useRef<string | null>(null)
  const pendingConversationTitleRefreshTimeoutRef = React.useRef<ReturnType<typeof globalThis.setTimeout> | null>(null)

  React.useEffect(() => () => {
    if (pendingConversationTitleRefreshTimeoutRef.current !== null) {
      globalThis.clearTimeout(pendingConversationTitleRefreshTimeoutRef.current)
    }
  }, [])

  const [loadingConversations, setLoadingConversations] = React.useState(false)
  const [conversationPage, setConversationPage] = React.useState(1)
  const [hasMoreConversations, setHasMoreConversations] = React.useState(true)
  const [loadingMore, setLoadingMore] = React.useState(false)
  const [loadingConversation, setLoadingConversation] = React.useState(() => !embedMode && Boolean(conversationParam))
  const loadMoreRef = React.useRef<HTMLDivElement>(null)

  // Rename dialog state
  const [renamingConversation, setRenamingConversation] = React.useState<ConversationListItem | null>(null)
  const [renameDialogOpen, setRenameDialogOpen] = React.useState(false)
  const [conversationPendingDelete, setConversationPendingDelete] = React.useState<ConversationListItem | null>(null)
  const [deleteDialogOpen, setDeleteDialogOpen] = React.useState(false)
  const [newTitle, setNewTitle] = React.useState('')

  const [input, setInput] = React.useState('')
  const mcpDraftConsumed = React.useRef(false)
  const [activePreview, setActivePreview] = React.useState<ChatPreviewPayload | null>(null)
  // Pauses heavy preview rendering (HTML iframes) while the user drags the
  // resize handle, so continuous relayouts can't stall the page.
  const [isPreviewResizing, setIsPreviewResizing] = React.useState(false)
  const handlePreviewResizeStart = React.useCallback(() => {
    setIsPreviewResizing(true)
  }, [])
  const handlePreviewResizeEnd = React.useCallback(() => {
    setIsPreviewResizing(false)
  }, [])
  const handleConversationPanelResize = React.useCallback((panelSize: { inPixels: number }) => {
    if (!activePreview || !showHistory || !sidebarOpen) return
    if (panelSize.inPixels <= CHAT_PANEL_MIN_WIDTH) setSidebarOpen(false)
  }, [activePreview, showHistory, sidebarOpen])



  const dismissPreview = React.useCallback(() => {
    setActivePreview(null)
  }, [])

  // File upload state with progress tracking
  const [files, setFiles] = React.useState<ChatInputFile[]>([])
  const [selectedImageRefs, setSelectedImageRefs] = React.useState<ChatImageContent[]>([])
  const [isUploading, setIsUploading] = React.useState(false)

  // One-use MCP resource/prompt handoff from the capabilities browser. The
  // draft key is actor/team/agent scoped and expires in the storage helper.
  React.useEffect(() => {
    if (mcpDraftConsumed.current || !agentId || searchParams.get('draft') !== '1') return
    mcpDraftConsumed.current = true
    const draft = consumeMcpDraft(agentId, searchParams.get('team') || '')
    if (draft) setInput((current) => (current.trim() ? current : draft))
  }, [agentId, searchParams])

  // Check login status first (skipped in embed mode)
  React.useEffect(() => {
    if (embedMode) {
      setIsLoggedIn(true)
      return
    }
    const token = localStorage.getItem('access_token')
    setIsLoggedIn(!!token)
  }, [embedMode])

  // Refresh conversations list
  const refreshConversations = React.useCallback(async () => {
    if (!agentId) return
    try {
      const convData = await adapter.getConversations(agentId, { page: 1, pageSize: CONVERSATION_PAGE_SIZE })
      const merged = updateConversations((previous) => mergeConversationItems(convData.items, previous, convData.total))
      setHasMoreConversations(merged.length < convData.total)
    } catch {
      // Ignore errors
    }
  }, [agentId, adapter, updateConversations])

  // Greeting messages for embed bubble mode
  const greetingMessages = React.useMemo(() => {
    if (!embedMode || !agent) return []
    const greeting = ((agent.embed_config as Record<string, unknown> | undefined)?.bubble as Record<string, unknown> | undefined)?.greeting as string | undefined
    if (!greeting) return []
    return [{ id: 'greeting', role: 'assistant' as const, parts: [{ type: 'text' as const, text: greeting }], createdAt: new Date() }]
  }, [embedMode, agent])

  const syncConversationUrl = React.useCallback(
    (nextConversationId: string | null, mode: 'push' | 'replace' = 'push') => {
      if (embedMode || !agentId || nextConversationId === conversationParam) return

      const nextParams = new URLSearchParams(searchParams.toString())
      if (nextConversationId) {
        nextParams.set('conversation', nextConversationId)
      } else {
        nextParams.delete('conversation')
      }

      const query = nextParams.toString()
      const targetBasePath = basePath || `/chat/${agentId}`
      const newUrl = query ? `${targetBasePath}?${query}` : targetBasePath
      router[mode](newUrl, { scroll: false })
    },
    [agentId, basePath, conversationParam, searchParams, embedMode, router]
  )

  // Use chat hook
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
    onConversationChange: (id) => {
      const isNewConversation = !conversations.some((conversation) => conversation.id === id)
      if (isNewConversation) {
        pendingConversationTitleRefreshRef.current = id
        void refreshConversations()
      }
      // Keep the active conversation addressable after a browser refresh.
      syncConversationUrl(id)
      onExternalConversationChange?.(id)
    },
    onStreamEnd: () => {
      // Only a newly created conversation needs a delayed fetch for its
      // asynchronously generated title. Refreshing on every completed reply
      // needlessly reloads the history sidebar.
      if (!pendingConversationTitleRefreshRef.current) return
      pendingConversationTitleRefreshRef.current = null
      if (pendingConversationTitleRefreshTimeoutRef.current !== null) {
        globalThis.clearTimeout(pendingConversationTitleRefreshTimeoutRef.current)
      }
      pendingConversationTitleRefreshTimeoutRef.current = globalThis.setTimeout(() => {
        pendingConversationTitleRefreshTimeoutRef.current = null
        void refreshConversations()
      }, 3000)
    },
    api: adapter,
    initialMessages: greetingMessages,
    conversationStatePush: conversationFeedConnected,
  })
  activeConversationIdRef.current = conversationId

  const refreshConversationStateRef = React.useRef(refreshConversationState)
  refreshConversationStateRef.current = refreshConversationState

  // Set greeting when agent loads (embed mode, after mount)
  React.useEffect(() => {
    if (!embedMode || !agent || conversationId) return
    if (messages.length > 0) return
    const greeting = ((agent.embed_config as Record<string, unknown> | undefined)?.bubble as Record<string, unknown> | undefined)?.greeting as string | undefined
    if (greeting) {
      setMessages([{ id: 'greeting', role: 'assistant', parts: [{ type: 'text', text: greeting }], createdAt: new Date() }])
    }
  }, [embedMode, agent, conversationId, messages.length, setMessages])

  useDocumentMetadata({
    title: agent?.name,
    description: agent ? agent.description || `Chat with ${agent.name}` : undefined,
  })

  // Tab favicon follows the agent logo when it is an image URL; otherwise the
  // app default (root layout) stays. Like DynamicFavicon, existing favicon
  // links are replaced and restored on cleanup so the browser never mixes the
  // agent logo with the default icons.
  React.useEffect(() => {
    // Same precedence as the layout metadata: avatar_url wins over icon, so a
    // non-image icon (emoji/character) cannot shadow a real logo URL.
    const icon = agent?.avatar_url || agent?.icon
    const isImageUrl = Boolean(icon && (icon.startsWith('http') || icon.startsWith('/')))
    if (!isImageUrl || !icon) return

    const existingLinks = Array.from(document.querySelectorAll<HTMLLinkElement>("link[rel*='icon']"))
    existingLinks.forEach((link) => link.remove())

    const link = document.createElement('link')
    link.rel = 'icon'
    link.href = `${icon}?v=${Date.now()}`
    document.head.appendChild(link)

    return () => {
      link.remove()
      existingLinks.forEach((existingLink) => document.head.appendChild(existingLink))
    }
  }, [agent?.icon, agent?.avatar_url])

  // Fetch agent and conversations when logged in
  React.useEffect(() => {
    const fetchData = async () => {
      if (isLoggedIn === null) return

      if (!isLoggedIn || !agentId) {
        setIsLoading(false)
        return
      }

      try {
        setIsLoading(true)
        setError(null)

        // Agent info and the first history page are independent; a sequential
        // pair costs an extra round trip before the chat becomes usable.
        setLoadingConversations(true)
        const conversationsPromise = adapter
          .getConversations(agentId, { page: 1, pageSize: CONVERSATION_PAGE_SIZE })
          .catch(() => null)
        const agentData = await adapter.getAgent(agentId)
        setAgent(agentData)

        try {
          const convData = await conversationsPromise
          if (convData) {
            const initialConversations = updateConversations(() => mergeConversationItems(convData.items))
            setConversationPage(1)
            setHasMoreConversations(initialConversations.length < convData.total)
          }
        } catch {
          // Ignore conversation loading errors
        } finally {
          setLoadingConversations(false)
        }
      } catch (err) {
        const isNotFound = err instanceof ApiError && (err.code === 404 || (err.code >= 4000 && err.code < 5000))
        setError(isNotFound ? t('agentNotFound') : t('loadError'))
      } finally {
        setIsLoading(false)
      }
    }

    void fetchData()
  }, [agentId, isLoggedIn, t, adapter, updateConversations])

  // A fresh snapshot reconciles statuses after every feed reconnect.
  React.useEffect(() => {
    if (embedMode || !agentId || !isLoggedIn || !adapter.streamConversationFeed) {
      setRunningConversationIds(new Set())
      return
    }

    let cancelled = false
    let abort: (() => void) | undefined
    let retry: ReturnType<typeof globalThis.setTimeout> | undefined
    let refresh: ReturnType<typeof globalThis.setTimeout> | undefined
    let failures = 0
    let receivedSnapshot = false
    let pendingListRefresh = false
    // Only the current conversation's own run change can require a message
    // reconciliation; unrelated background runs must not refetch this history.
    // The id stays pending until the scheduled refresh consumes it, so a later
    // unrelated snapshot cannot cancel it.
    let refreshConversationId: string | null = null
    const connect = async () => {
      if (cancelled) return
      let firstSnapshot = true
      try {
        const source = adapter.streamConversationFeed!(agentId)
        abort = source.abort
        const response = await source.stream
        if (!response.ok) throw new Error(`Conversation feed failed (${response.status})`)
        for await (const event of parseSSEStream(response)) {
          if (cancelled) return
          if (event.event !== 'snapshot') continue
          const data = event.data as { items?: unknown; changed?: unknown; conversations_changed?: unknown }
          if (!Array.isArray(data?.items)) continue
          setConversationFeedConnected(true)
          const next = new Set<string>()
          const nextRuns = new Map<string, string>()
          for (const item of data.items) {
            if (!item || typeof item !== 'object') continue
            const { conversation_id, status } = item as { conversation_id?: unknown; status?: unknown }
            if (typeof conversation_id !== 'string') continue
            nextRuns.set(conversation_id, `${String(status)}`)
            if (status === 'queued' || status === 'running' || status === 'stopping' || status === 'completing') {
              next.add(conversation_id)
            }
          }
          const currentId = activeConversationIdRef.current
          const reconnected = firstSnapshot && receivedSnapshot
          const runChanged = Boolean(
            currentId && nextRuns.get(currentId) !== conversationFeedRunsRef.current.get(currentId),
          )
          // A reconnect can hide a run that started and finished during the
          // outage: both snapshots omit the conversation. Reconcile once anyway;
          // the hook skips unchanged history through its updated_at check.
          if (currentId && (runChanged || reconnected)) refreshConversationId = currentId
          conversationFeedRunsRef.current = nextRuns
          failures = 0
          setRunningConversationIds((previous) => {
            if (previous.size === next.size && [...previous].every((id) => next.has(id))) return previous
            return next
          })
          if (data.changed === true || firstSnapshot) {
            pendingListRefresh ||= data.conversations_changed === true || reconnected
            if (refresh) globalThis.clearTimeout(refresh)
            refresh = globalThis.setTimeout(() => {
              if (pendingListRefresh) void refreshConversations()
              pendingListRefresh = false
              const refreshId = refreshConversationId
              refreshConversationId = null
              if (refreshId && refreshId === activeConversationIdRef.current) refreshConversationStateRef.current?.()
            }, 250)
          }
          receivedSnapshot = true
          firstSnapshot = false
        }
      } catch {
        // Retry with bounded backoff, preserving the last known statuses.
      }
      if (!cancelled) {
        setConversationFeedConnected(false)
        const delay = Math.min(30000, 1000 * 2 ** Math.min(failures++, 5))
        retry = globalThis.setTimeout(() => {
          retry = undefined
          void connect()
        }, delay + Math.random() * delay * 0.2)
      }
    }
    void connect()
    const resume = () => {
      if (document.visibilityState !== 'visible' || !retry) return
      globalThis.clearTimeout(retry)
      retry = undefined
      void connect()
    }
    document.addEventListener?.('visibilitychange', resume)
    return () => {
      cancelled = true
      document.removeEventListener?.('visibilitychange', resume)
      if (retry) globalThis.clearTimeout(retry)
      if (refresh) globalThis.clearTimeout(refresh)
      abort?.()
    }
  }, [adapter, agentId, embedMode, isLoggedIn, refreshConversations])

  // During a feed outage, discover runs created by other tabs as well as local runs.
  React.useEffect(() => {
    if (embedMode || !agentId || !isLoggedIn || conversationFeedConnected || !adapter.getConversationState || !adapter.getRunStatus) return
    let cancelled = false
    let checking = false
    const refresh = async () => {
      if (checking || cancelled) return
      checking = true
      try {
        const items = conversationsRef.current
        const results: Array<{ id: string; active: boolean | null }> = []
        for (let offset = 0; offset < items.length; offset += 5) {
          const batch = await Promise.all(items.slice(offset, offset + 5).map(async (conversation) => {
            try {
              const state = await adapter.getConversationState!(conversation.id)
              if (!state.active_run_id) return { id: conversation.id, active: false }
              const run = await adapter.getRunStatus!(agentId, state.active_run_id)
              return {
                id: conversation.id,
                active: run.status === 'queued' || run.status === 'running' || run.status === 'stopping' || run.status === 'completing',
              }
            } catch {
              return { id: conversation.id, active: null }
            }
          }))
          if (cancelled) return
          results.push(...batch)
        }
        if (cancelled) return
        setRunningConversationIds((previous) => {
          const next = new Set<string>()
          for (const result of results) {
            if (result.active === true || (result.active === null && previous.has(result.id))) next.add(result.id)
          }
          return next
        })
      } finally {
        checking = false
      }
    }
    void refresh()
    const timer = globalThis.setInterval(() => { void refresh() }, 30000)
    return () => {
      cancelled = true
      globalThis.clearInterval(timer)
    }
  }, [adapter, agentId, embedMode, isLoggedIn, conversationFeedConnected, conversations])

  const loadConversation = React.useCallback(async (id: string) => {
    const generation = ++conversationLoadGenerationRef.current
    setLoadingConversation(true)
    try {
      const detail = await adapter.getConversation(id)
      if (generation !== conversationLoadGenerationRef.current) return false
      setMessages(detail.messages)
      // The page owns the history request; the hook must reuse this snapshot
      // instead of fetching the conversation a second time to find a run.
      primeConversationState(id, detail)
      setConversationId(id)
      return true
    } catch (error) {
      if (generation !== conversationLoadGenerationRef.current) return false
      throw error
    } finally {
      if (generation === conversationLoadGenerationRef.current) setLoadingConversation(false)
    }
  }, [adapter, primeConversationState, setConversationId, setMessages])

  // Compare to local state only when the URL changes, not when a sidebar
  // selection updates local state ahead of React Router's navigation.
  const syncChatWithUrl = React.useEffectEvent((id: string | null) => {
    if (id === conversationId) {
      conversationLoadGenerationRef.current += 1
      setLoadingConversation(false)
      return false
    }
    setSelectedImageRefs([])
    dismissPreview()
    if (id) return true
    conversationLoadGenerationRef.current += 1
    resetChat()
    setLoadingConversation(false)
    return false
  })
  const handleUrlLoadError = React.useEffectEvent((err: unknown) => {
    console.error('Failed to load conversation from URL:', err)
    syncConversationUrl(null, 'replace')
    const errorMessage = err instanceof Error && err.message ? err.message : t('loadConversationFailed')
    toast.error(errorMessage)
  })

  React.useEffect(() => {
    if (embedMode || !agentId || !agent) return
    if (!syncChatWithUrl(conversationParam) || !conversationParam) return
    let cancelled = false

    void loadConversation(conversationParam).catch((err) => {
      if (!cancelled) handleUrlLoadError(err)
    })
    return () => { cancelled = true }
  }, [agentId, agent, conversationParam, loadConversation, embedMode])

  // Load more conversations
  const loadMoreConversations = React.useCallback(async () => {
    if (!agentId || loadingMore || !hasMoreConversations) return

    setLoadingMore(true)
    try {
      const nextPage = conversationPage + 1
      const convData = await adapter.getConversations(agentId, { page: nextPage, pageSize: CONVERSATION_PAGE_SIZE })
      const merged = updateConversations((previous) => mergeConversationItems(previous, convData.items, convData.total))
      setConversationPage(nextPage)
      setHasMoreConversations(merged.length < convData.total)
    } catch {
      // Ignore errors
    } finally {
      setLoadingMore(false)
    }
  }, [agentId, conversationPage, loadingMore, hasMoreConversations, adapter, updateConversations])

  // Use IntersectionObserver to detect when sentinel element is visible
  React.useEffect(() => {
    const sentinel = loadMoreRef.current
    if (!sentinel || !hasMoreConversations || loadingConversations) return

    const observer = new IntersectionObserver(
      (entries) => {
        if (entries[0].isIntersecting && !loadingMore) {
          void loadMoreConversations()
        }
      },
      { threshold: 0.1 }
    )

    observer.observe(sentinel)
    return () => observer.disconnect()
  }, [hasMoreConversations, loadingMore, loadingConversations, loadMoreConversations])

  const handleNewChat = () => {
    conversationLoadGenerationRef.current += 1
    adapter.saveConversation?.(messages, conversationId)
    resetChat()
    setInput('')
    setFiles([])
    setSelectedImageRefs([])
    dismissPreview()
    setIsUploading(false)
    setLoadingConversation(false)

    syncConversationUrl(null)
    void refreshConversations()
  }

  const handleSelectConversation = async (conv: ConversationListItem) => {
    if (conv.id === conversationId) return
    setSelectedImageRefs([])
    dismissPreview()

    try {
      if (await loadConversation(conv.id)) syncConversationUrl(conv.id)
    } catch (err) {
      console.error('Failed to load conversation:', err)
      const errorMessage = err instanceof Error && err.message ? err.message : t('loadConversationFailed')
      toast.error(errorMessage)
    }
  }

  const handleDeleteClick = (conv: ConversationListItem, e: React.MouseEvent) => {
    e.stopPropagation()
    setConversationPendingDelete(conv)
    setDeleteDialogOpen(true)
  }

  const handleDeleteConversation = async () => {
    if (!conversationPendingDelete) return

    try {
      await adapter.deleteConversation(conversationPendingDelete.id)
      updateConversations((previous) => previous.filter((conversation) => conversation.id !== conversationPendingDelete.id))

      // If deleting current conversation, start new chat and clear URL
      if (conversationPendingDelete.id === conversationId) {
        handleNewChat()
      }

      setDeleteDialogOpen(false)
      setConversationPendingDelete(null)
    } catch (err) {
      console.error('Failed to delete conversation:', err)
      toast.error(t('deleteConversationFailed'))
    }
  }

  const handleRenameClick = (conv: ConversationListItem, e: React.MouseEvent) => {
    e.stopPropagation()
    setRenamingConversation(conv)
    setNewTitle(conv.title || '')
    setRenameDialogOpen(true)
  }

  const handleRenameSubmit = async () => {
    if (!renamingConversation || !newTitle.trim()) return

    try {
      await adapter.updateConversation(renamingConversation.id, { title: newTitle.trim() })

      // Update local state
      updateConversations((previous) => previous.map((conversation) => (
        conversation.id === renamingConversation.id ? { ...conversation, title: newTitle.trim() } : conversation
      )))

      setRenameDialogOpen(false)
      setRenamingConversation(null)
      setNewTitle('')
    } catch (err) {
      console.error('Failed to rename conversation:', err)
    }
  }

  const handleSubmit = async (message: string, submittedFiles?: ChatInputFile[]) => {
    const filesToProcess = submittedFiles || files
    if (!message.trim() && filesToProcess.length === 0 && selectedImageRefs.length === 0) return

    if (chatLoading && (filesToProcess.length > 0 || selectedImageRefs.length > 0)) {
      toast.error(tChatMessage('attachmentsDisabledDuringRun'))
      return
    }

    // Process images and files
    const images: ChatImageContent[] | undefined = agent?.enable_attachments && selectedImageRefs.length > 0
      ? selectedImageRefs
      : undefined
    let fileUrls: ChatFileUrl[] | undefined

    if (agent && filesToProcess && filesToProcess.length > 0) {
      const uploadFiles = async (items: ChatInputFile[], category: string) => {
        const results = await Promise.allSettled(
          items.map(async (f) => {
            const updateProgress = (progress: { percent: number }) => {
              setFiles(prev => prev.map(file =>
                file.id === f.id
                  ? { ...file, isUploading: true, uploadProgress: progress.percent }
                  : file
              ))
            }
            setFiles(prev => prev.map(file =>
              file.id === f.id
                ? { ...file, isUploading: true, uploadProgress: 0 }
                : file
            ))
            const result = await adapter.uploadFile(f.file, category, updateProgress)
            setFiles(prev => prev.map(file =>
              file.id === f.id
                ? { ...file, isUploading: false, uploadProgress: 100 }
                : file
            ))
            return { file: f, result }
          })
        )
        const failed = results.find((result) => result.status === 'rejected')
        if (failed?.status === 'rejected') {
          throw failed.reason
        }
        return results.flatMap((result) => result.status === 'fulfilled' ? [result.value] : [])
      }

      try {
        setIsUploading(true)
        const nativeFiles = filesToProcess.filter(f => !f.isDocument);
        const documentFiles = filesToProcess.filter(f => f.isDocument);
        if (nativeFiles.length > 0) {
          const uploaded = await uploadFiles(nativeFiles, 'files')
          fileUrls = uploaded.map(({ file, result }) => ({
            asset_id: result.asset_id,
            filename: file.name,
            url: result.url,
            size: file.size,
            mime_type: file.type,
          }))
        }
        if (documentFiles.length > 0) {
          if (!agent.enable_attachments) throw new Error(tChat('attachmentsDisabled'))
          const uploaded = await uploadFiles(documentFiles, 'documents')
          fileUrls = [...(fileUrls || []), ...uploaded.map(({ file, result }) => ({
            asset_id: result.asset_id,
            filename: file.name,
            url: result.url,
            size: file.size,
            mime_type: file.type,
          }))]
        }
      } catch (err) {
        console.error('Failed to upload files:', err)
        showUploadValidationError(err, tCommon)
        setFiles(prev => prev.map(file => ({
          ...file,
          isUploading: false,
          uploadProgress: undefined
        })))
        return
      } finally {
        setIsUploading(false)
      }
    }

    setInput('')
    setFiles([])
    setSelectedImageRefs([])
    await sendMessage(message, images, fileUrls)
  }

  if (isLoading || isLoggedIn === null) {
    return <FullPageLoader />
  }

  // Not logged in - show login prompt (JWT only)
  if (!isLoggedIn) {
    return (
      <div className="h-screen flex flex-col items-center justify-center p-4 bg-background">
        <div className="text-center max-w-md">
          <div className="h-20 w-20 rounded-full bg-muted flex items-center justify-center mx-auto mb-6">
            <LogIn className="h-10 w-10 text-muted-foreground" />
          </div>
          <h1 className="text-2xl font-medium text-foreground mb-3">{t('loginRequired')}</h1>
          <p className="text-muted-foreground mb-8">{t('loginHint')}</p>
          <Link href={basePath ? `/login?redirect=${basePath}` : agentId ? `/login?redirect=/chat/${agentId}` : '/login'}>
            <Button className="rounded-full px-8 py-2">
              {t('login')}
            </Button>
          </Link>
        </div>
      </div>
    )
  }

  if (error || !agent) {
    return (
      <div className="h-screen flex flex-col items-center justify-center p-4 bg-background">
        <Alert variant="destructive" className="max-w-md">
          <AlertCircle className="h-4 w-4" />
          <AlertTitle>{t('error')}</AlertTitle>
          <AlertDescription>{error || t('agentNotFound')}</AlertDescription>
        </Alert>
        {!embedMode && (
          <Button
            variant="ghost"
            className="mt-4"
            onClick={() => router.push(backHref || '/')}
          >
            <ArrowLeft className="mr-2 h-4 w-4" />
            {backLabel || t('backToHome')}
          </Button>
        )}
      </div>
    )
  }

  const displayIcon = agent.icon || agent.avatar_url
  const isIconUrl = Boolean(displayIcon && (displayIcon.startsWith('http') || displayIcon.startsWith('/')))

  const displayMessages = (() => {
    if (!embedMode) return messages
    const retryMessage = t('embedRetryMessage')
    return messages.map((message) => {
      if (message.role !== 'assistant') return message
      const isError = Boolean(message.metadata?.isError)
      const hasTruncation = message.parts.some((part) => part.type === 'truncated')
      if (!isError && !hasTruncation) return message
      return {
        ...message,
        parts: message.parts.flatMap((part) => {
          if (part.type === 'truncated') return isError ? [] : [{ type: 'text' as const, text: retryMessage }]
          if (isError && part.type === 'text' && part.text.trim() === message.metadata?.errorMessage?.toString().trim()) return []
          return [part]
        }),
        metadata: isError ? {
          ...message.metadata,
          errorMessage: retryMessage,
          errorCode: undefined,
          errorDetail: undefined,
        } : message.metadata,
      }
    })
  })()

  // Embed config gating
  const embedCfg = (agent.embed_config ?? {}) as Record<string, unknown>
  const showHeader = !embedMode || embedCfg.show_header !== false
  const allowNew = !embedMode || embedCfg.allow_new !== false


  const hasPendingAskUser = Boolean(pendingAskUserToolCallId)
  const pendingAskUserPanel = (
    <PendingAskUserForm
      messages={messages}
      pendingToolCallId={pendingAskUserToolCallId}
      disabled={Boolean(isStreaming)}
      onSubmit={submitAskUser}
    />
  )

  const pendingInstructionsPanel = pendingRunInputs && pendingRunInputs.length > 0 ? (
    <div className="w-full mx-auto max-w-3xl px-4 animate-in fade-in slide-in-from-bottom-2 duration-200">
      <div className="rounded-t-lg border border-b-0 bg-muted/40 backdrop-blur-xs px-3 py-1.5 flex items-center justify-between text-xs w-[75%] mx-auto">
        <div className="flex items-center gap-2 min-w-0">
          <span className="flex h-2 w-2 rounded-full bg-orange-500 animate-pulse shrink-0" />
          <span className="font-medium text-muted-foreground shrink-0">{tChatMessage('queuedInputs')}：</span>
          <span className="truncate text-foreground/90">{pendingRunInputs[0].content}</span>
        </div>
        {pendingRunInputs.length > 1 && (
          <span className="ml-2 shrink-0 rounded-full bg-muted px-1.5 py-0.5 text-[11px] font-medium text-muted-foreground">
            {`+${pendingRunInputs.length - 1}`}
          </span>
        )}
      </div>
    </div>
  ) : null

  const composer = (
    <>
      <ChatInput
        value={input}
        onChange={setInput}
        onSubmit={handleSubmit}
        onStop={stop}
        placeholder={t('typePlaceholder')}
        disabled={runStatus === 'waiting'}
        isLoading={chatLoading || runStatus === 'waiting'}
        isStreaming={isStreaming}
        allowAttachments={agent.enable_attachments && (agent.input_modalities ?? []).some((modality) => ['image', 'audio', 'video'].includes(modality))}
        enableFileUpload={agent.enable_attachments}
        inputModalities={agent.input_modalities}
        fileUploadConfig={agent.attachment_config}
        maxFiles={agent.attachment_config?.max_files}
        files={files}
        onFilesChange={setFiles}
        imageReferences={selectedImageRefs.flatMap((item) => item.asset_ref ? [{ asset_ref: item.asset_ref, url: item.url }] : [])}
        onRemoveImageReference={(assetRef) => {
          setSelectedImageRefs((current) => current.filter((item) => item.asset_ref !== assetRef))
        }}
        isUploading={isUploading}
      />
    </>
  )

  const inputArea = (
    <>
      {pendingToolApproval ? (
        <PendingToolApprovalCard
          key={pendingToolApproval.executionId}
          executionId={pendingToolApproval.executionId}
          toolName={pendingToolApproval.toolName}
          toolDescription={pendingToolApproval.toolDescription}
          onRefreshRun={reconnect}
        />
      ) : hasPendingAskUser ? pendingAskUserPanel : pendingInstructionsPanel}
      <RunInteractionPanel
        runId={runId}
        enabled={isRunOpenForInteractions(runStatus)}
        onRefreshRun={reconnect}
        className="mb-2"
      />
      {composer}
    </>
  )

  return (
    <div className="h-full flex overflow-hidden bg-background">
      {/* Sidebar */}
      {showHistory && (
      <div
        className={cn(
          "flex flex-col bg-background border-r shrink-0 overflow-hidden",
          isPreviewResizing ? "transition-none" : "transition-all duration-300 ease-in-out",
          sidebarOpen ? "w-64" : "w-0"
        )}
      >
        {sidebarOpen && (
          <>
            {/* Sidebar Header */}
            <div className="flex items-center justify-between gap-1 p-3 h-14">
              <div className="flex min-w-0 items-center gap-1">
              {!embedMode && backHref && (
                <Tooltip>
                  <TooltipTrigger
                    render={
                      <Link
                        href={backHref}
                        aria-label={backLabel || t('backToHome')}
                        className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md text-foreground transition-colors hover:bg-accent hover:text-accent-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                      >
                        <ArrowLeft className="h-4 w-4" aria-hidden="true" />
                      </Link>
                    }
                  />
                  <TooltipContent>{backLabel || t('backToHome')}</TooltipContent>
                </Tooltip>
              )}
              {/* Agent Info */}
              <Tooltip>
                <TooltipTrigger
                  type="button"
                  className="flex min-w-0 cursor-pointer items-center gap-2 rounded-md text-left transition-colors hover:text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  onClick={handleNewChat}
                  render={<button />}
                >
                  {displayIcon ? (
                    isIconUrl ? (
                      <div className="relative h-6 w-6 overflow-hidden">
                        <Image
                          src={displayIcon}
                          alt={agent.name}
                          fill
                          unoptimized
                          className="object-cover"
                        />
                      </div>
                    ) : (
                      <span className="flex h-6 w-6 items-center justify-center leading-none text-lg">{displayIcon}</span>
                    )
                  ) : (
                    <div className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-primary/10 text-primary">
                      <Sparkles className="h-3.5 w-3.5" />
                    </div>
                  )}
                  <span className="truncate text-sm font-medium text-foreground max-w-[120px]">{agent.name}</span>
                </TooltipTrigger>
                <TooltipContent>{t('newChat')}</TooltipContent>
              </Tooltip>
              </div>

              {/* New Chat Button */}
              {allowNew && (
                <Tooltip>
                  <TooltipTrigger
                    onClick={handleNewChat}
                    render={
                      <Button variant="ghost" size="icon" className="h-9 w-9" aria-label={t('newChat')}>
                        <SquarePen className="h-5 w-5" />
                      </Button>
                    }
                  />
                  <TooltipContent>{t('newChat')}</TooltipContent>
                </Tooltip>
              )}
            </div>

            {/* Section Label — sits where the old divider line was */}
            <div className="px-4 pt-3 pb-1">
              <span className="text-xs text-muted-foreground">{t('conversationHistory')}</span>
            </div>

            {/* Conversation List */}
            <div className="flex-1 min-h-0 overflow-y-auto py-2">
              {loadingConversations ? (
                <div className="flex justify-center py-4">
                  <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />
                </div>
              ) : conversations.length === 0 ? (
                <div className="px-3 py-4 text-sm text-muted-foreground text-center">
                  {t('noConversations')}
                </div>
              ) : (
                <div className="space-y-1 px-2">
                  {conversations.map((conv) => (
                    <div
                      key={conv.id}
                      onClick={() => handleSelectConversation(conv)}
                      className={cn(
                        "group flex items-center gap-2 px-3 py-2 rounded-lg cursor-pointer transition-colors",
                        conv.id === conversationId
                          ? "bg-accent"
                          : "hover:bg-accent/50"
                      )}
                    >
                      <MessageSquare className="h-4 w-4 text-muted-foreground shrink-0" />
                      <p className="flex-1 text-sm text-foreground truncate">
                        {conv.title || t('untitledChat')}
                      </p>
                      <div className="relative flex h-7 w-7 shrink-0 items-center justify-center">
                        {runningConversationIds.has(conv.id) && (
                          <Loader2
                            aria-label={tCommon('loading')}
                            className="h-4 w-4 shrink-0 animate-spin text-muted-foreground transition-opacity group-hover:opacity-0"
                          />
                        )}
                        <DropdownMenu>
                          <DropdownMenuTrigger
                            onClick={(e) => e.stopPropagation()}
                            className={cn(
                              "absolute inset-0 flex h-7 w-7 items-center justify-center rounded-md transition-colors hover:bg-accent focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
                              runningConversationIds.has(conv.id)
                                ? "opacity-0 group-hover:opacity-100 focus-visible:opacity-100"
                                : "opacity-0 group-hover:opacity-100 focus-visible:opacity-100"
                            )}
                          >
                            <span className="flex h-7 w-7 items-center justify-center">
                              <MoreHorizontal className="h-4 w-4" />
                            </span>
                          </DropdownMenuTrigger>
                          <DropdownMenuContent align="end">
                            <DropdownMenuItem
                              onClick={(e) => handleRenameClick(conv, e as unknown as React.MouseEvent)}
                            >
                              <Pencil className="mr-2 h-4 w-4" />
                              {t('rename')}
                            </DropdownMenuItem>
                            <DropdownMenuItem
                              variant="destructive"
                              onClick={(e) => handleDeleteClick(conv, e as unknown as React.MouseEvent)}
                            >
                              <Trash2 className="mr-2 h-4 w-4" />
                              {t('delete')}
                            </DropdownMenuItem>
                          </DropdownMenuContent>
                        </DropdownMenu>
                      </div>
                    </div>
                  ))}
                  {/* Sentinel element for infinite scroll */}
                  {hasMoreConversations && (
                    <div ref={loadMoreRef} className="flex justify-center py-2">
                      {loadingMore && <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />}
                    </div>
                  )}
                </div>
              )}
            </div>
          </>
        )}
      </div>
      )}

      {/* Main Content */}
      <div className="flex-1 min-w-0 min-h-0">
        <ResizablePanelGroup orientation="horizontal" className="h-full">
        <ResizablePanel defaultSize={activePreview ? '62%' : '100%'} minSize={CHAT_PANEL_MIN_WIDTH} onResize={handleConversationPanelResize}>
        <div className="relative flex h-full min-w-0 flex-1 flex-col">
        {/* Header - floating over the message area, no bar background */}
        {showHeader && (
        <header className="absolute inset-x-0 top-0 z-10 flex items-center gap-2 px-3 py-3">
          {/* Logo + Agent name — shown when the sidebar is collapsed or absent,
              placed before the sidebar toggle */}
          {!(showHistory && sidebarOpen) && (
            <>
              {!embedMode && backHref && (
                <Tooltip>
                  <TooltipTrigger
                    render={
                      <Link
                        href={backHref}
                        aria-label={backLabel || t('backToHome')}
                        className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-full border border-input bg-background/80 text-foreground shadow-sm backdrop-blur-sm transition-colors hover:bg-accent hover:text-accent-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                      >
                        <ArrowLeft className="h-4 w-4" aria-hidden="true" />
                      </Link>
                    }
                  />
                  <TooltipContent>{backLabel || t('backToHome')}</TooltipContent>
                </Tooltip>
              )}
              {displayIcon ? (
                isIconUrl ? (
                  <div className="relative h-6 w-6 shrink-0 overflow-hidden">
                    <Image
                      src={displayIcon}
                      alt={agent.name}
                      fill
                      unoptimized
                      className="object-cover"
                    />
                  </div>
                ) : (
                  <span className="flex h-6 w-6 shrink-0 items-center justify-center leading-none text-lg">{displayIcon}</span>
                )
              ) : (
                <div className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-primary/10 text-primary">
                  <Sparkles className="h-3.5 w-3.5" />
                </div>
              )}
              <div className="min-w-0 mr-2">
                <span className="block truncate text-sm font-medium text-foreground">{agent.name}</span>
              </div>
            </>
          )}
          {/* Sidebar toggle */}
          {showHistory && (
            <Button
              variant="outline"
              size="icon"
              className="h-9 w-9 rounded-full bg-background/80 shadow-sm backdrop-blur-sm"
              onClick={() => setSidebarOpen(!sidebarOpen)}
            >
              {sidebarOpen ? <PanelLeftClose className="h-5 w-5" /> : <PanelLeft className="h-5 w-5" />}
            </Button>
          )}
          {allowNew && (!showHistory || !sidebarOpen) && (
            <Tooltip>
              <TooltipTrigger
                onClick={handleNewChat}
                render={
                  <Button variant="outline" size="icon" className="h-9 w-9 rounded-full bg-background/80 shadow-sm backdrop-blur-sm" aria-label={t('newChat')}>
                    <SquarePen className="h-5 w-5" />
                  </Button>
                }
              />
              <TooltipContent>{t('newChat')}</TooltipContent>
            </Tooltip>
          )}
          {embedMode && mode === 'bubble' && (
            <Tooltip>
              <TooltipTrigger
                onClick={onClose}
                render={
                  <Button variant="outline" size="icon" className="ml-auto h-9 w-9 bg-background/80 shadow-sm backdrop-blur-sm" aria-label={t('backToHome')}>
                    <span className="text-lg leading-none">&times;</span>
                  </Button>
                }
              />
              <TooltipContent>{t('backToHome')}</TooltipContent>
            </Tooltip>
          )}
        </header>
        )}

        {/* Chat Area */}
        <div className="flex-1 flex flex-col min-h-0 overflow-hidden">
          {/* Loading Skeleton */}
          {loadingConversation ? (
            <div
              data-testid="chat-history-loading-skeleton"
              className={cn('flex-1 min-h-0 overflow-y-auto', showHeader ? 'pt-[76px]' : 'pt-4')}
            >
              <div data-testid="chat-history-loading-content" className="mx-auto max-w-3xl px-4 pb-4">
                <div className="space-y-4">
              {/* Skeleton for user message */}
              <div className="flex justify-end">
                <div className="max-w-[80%] space-y-2">
                  <Skeleton className="h-4 w-32" />
                  <div className="bg-muted rounded-2xl p-4 space-y-2">
                    <Skeleton className="h-4 w-full bg-muted-foreground/20" />
                    <Skeleton className="h-4 w-3/4 bg-muted-foreground/20" />
                  </div>
                </div>
              </div>

              {/* Skeleton for assistant message */}
              <div className="flex justify-start">
                <div className="max-w-[80%] space-y-2">
                  <Skeleton className="h-4 w-32" />
                  <div className="bg-muted rounded-2xl p-4 space-y-2">
                    <Skeleton className="h-4 w-full bg-muted-foreground/20" />
                    <Skeleton className="h-4 w-5/6 bg-muted-foreground/20" />
                    <Skeleton className="h-4 w-4/5 bg-muted-foreground/20" />
                    <Skeleton className="h-4 w-2/3 bg-muted-foreground/20" />
                  </div>
                </div>
              </div>

              {/* Skeleton for user message */}
              <div className="flex justify-end">
                <div className="max-w-[80%] space-y-2">
                  <Skeleton className="h-4 w-32" />
                  <div className="bg-muted rounded-2xl p-4 space-y-2">
                    <Skeleton className="h-4 w-full bg-muted-foreground/20" />
                  </div>
                </div>
              </div>

              {/* Skeleton for assistant message */}
              <div className="flex justify-start">
                <div className="max-w-[80%] space-y-2">
                  <Skeleton className="h-4 w-32" />
                  <div className="bg-muted rounded-2xl p-4 space-y-2">
                    <Skeleton className="h-4 w-full bg-muted-foreground/20" />
                    <Skeleton className="h-4 w-11/12 bg-muted-foreground/20" />
                    <Skeleton className="h-4 w-3/4 bg-muted-foreground/20" />
                  </div>
                </div>
              </div>
                </div>
              </div>
            </div>
          ) : (
            /* Messages using ChatContainer */
            <ChatContainer
              messages={displayMessages}
              isStreaming={isStreaming || runStatus === 'waiting'}
              isLoading={chatLoading}
              loadingLabel={runStatus === 'queued' ? tChatMessage('runStatusQueued') : runStatus === 'waiting' ? tChatMessage('runStatusWaiting') : runStatus === 'stopping' ? tChatMessage('runStatusStopping') : undefined}
              hideToolCalls={agent.hide_tool_calls}
              hideMessageActions={agent.hide_message_actions}
              hideReasoning={agent.hide_reasoning}
              hideCitations={!agent.enable_citations}
              hideArtifactList={agent.hide_artifact_list}
              conversationId={conversationId}
              headerInset={showHeader}
              showUserMessageScale
              className="flex-1 min-h-0 overflow-y-auto"
              onRegenerate={embedMode ? undefined : regenerate}
              onEditMessage={embedMode ? undefined : editMessage}
              onSwitchVersion={embedMode ? undefined : switchVersion}
              onSelectImageReference={agent.enable_attachments && !chatLoading ? ({ asset_ref, url }) => {
                setSelectedImageRefs(current => current.some(item => item.asset_ref === asset_ref)
                  ? current
                  : [...current, { asset_ref, type: 'image_url', url }])
              } : undefined}
              onOpenCodePreview={setActivePreview}
              emptyState={
              <div className="flex-1 self-stretch min-w-0 flex flex-col items-center px-4 pt-6 pb-8">
                {/* The composer is anchored at the vertical center of the
                    page: the top section absorbs the space above it and the
                    spacer mirrors it below, so the composer lands exactly on
                    the center line (pt-6/pb-8 offset compensates the
                    header/footer height asymmetry). Welcome content hugs the
                    composer; the section scrolls on short viewports so it can
                    never push the composer off the center line. */}
                <div className="flex w-full flex-1 min-h-0 min-w-0 flex-col items-center justify-end overflow-y-auto">
                {/* Agent Icon */}
                <div className="mb-8">
                  {displayIcon ? (
                    isIconUrl ? (
                      <div className="relative h-20 w-20 overflow-hidden">
                        <Image
                          src={displayIcon}
                          alt={agent.name}
                          fill
                          unoptimized
                          className="object-cover"
                        />
                      </div>
                    ) : (
                      <div className="h-20 w-20 rounded-full bg-muted flex items-center justify-center ring-2 ring-border">
                        <span className="flex h-full w-full items-center justify-center leading-none text-4xl">{displayIcon}</span>
                      </div>
                    )
                  ) : (
                    <div className="h-12 w-12 rounded-full bg-primary/10 flex items-center justify-center">
                      <Sparkles className="h-6 w-6 text-primary" />
                    </div>
                  )}
                </div>

                {/* Welcome Message */}
                <h1 className="text-2xl md:text-3xl font-medium text-foreground text-center mb-4 max-w-3xl">
                  {agent.opening_message || t('welcomeMessage')}
                </h1>

                {/* Suggested Questions */}
                {agent.suggested_questions && agent.suggested_questions.length > 0 && (
                  <div className="grid w-[80%] max-w-[614px] min-w-0 grid-cols-[repeat(auto-fit,minmax(180px,1fr))] gap-2 mt-4">
                    {agent.suggested_questions.slice(0, 4).map((q, i) => (
                      <button
                        key={i}
                        onClick={() => handleSubmit(q)}
                        className="px-4 py-2 text-sm text-foreground/80 border border-border rounded-lg hover:bg-accent hover:border-border transition-colors cursor-pointer w-full min-w-0 text-center break-words"
                      >
                        {q}
                      </button>
                    ))}
                  </div>
                )}

                </div>

                {/* Composer - anchored at the vertical center */}
                <div className="w-full min-w-0 shrink-0">{composer}</div>

                {/* Bottom spacer mirrors the top section so the composer sits
                    exactly on the center line */}
                <div className="min-h-0 flex-1" />
              </div>
            }
          />
          )}

          {/* Input Area - pinned to the bottom once the conversation has content */}
          {messages.length > 0 && (
            <div className="relative shrink-0 pb-3">{inputArea}</div>
          )}

          {/* Footer - anchored to the bottom in every state; rendered only
              when the agent configures a powered-by text */}
          {!embedMode && agent.powered_by_text && (
            <p className="text-[11px] text-center text-muted-foreground mt-2 pb-4 shrink-0">
              {agent.powered_by_text}
            </p>
          )}
        </div>
        </div>
        </ResizablePanel>
        {activePreview && (
          <>
            <ResizableHandle
              withHandle
              className="max-md:hidden"
              onPointerDown={handlePreviewResizeStart}
              onPointerUp={handlePreviewResizeEnd}
              onPointerCancel={handlePreviewResizeEnd}
            />
            <ResizablePanel data-chat-preview-panel defaultSize="38%" minSize={400} className="max-md:!fixed max-md:!inset-0 max-md:!z-50 max-md:!h-dvh max-md:!w-screen max-md:!min-w-0 max-md:!max-w-none md:!relative md:!inset-auto md:!z-auto md:!h-auto md:!w-auto">
              <CodePreviewCanvas
                key={activePreview.id}
                preview={activePreview}
                onClose={dismissPreview}
                isResizing={isPreviewResizing}
              />
            </ResizablePanel>
          </>
        )}
      </ResizablePanelGroup>
      </div>

      {/* Delete Dialog */}
      <Dialog
        open={deleteDialogOpen}
        onOpenChange={(open) => {
          setDeleteDialogOpen(open)
          if (!open) {
            setConversationPendingDelete(null)
          }
        }}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t('deleteConversation')}</DialogTitle>
            <DialogDescription>
              {t('deleteConversationDescription', {
                title: conversationPendingDelete?.title || t('untitledChat'),
              })}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setDeleteDialogOpen(false)}>
              {t('cancel')}
            </Button>
            <Button variant="destructive" onClick={handleDeleteConversation}>
              {t('confirmDeleteConversation')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={renameDialogOpen} onOpenChange={setRenameDialogOpen}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>{t('renameConversation')}</DialogTitle>
            <DialogDescription>
              {t('renameConversationDescription')}
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-4 py-4">
            <div className="space-y-2">
              <Label htmlFor="title">{t('conversationTitle')}</Label>
              <Input
                id="title"
                value={newTitle}
                onChange={(e) => setNewTitle(e.target.value)}
                placeholder={t('conversationTitlePlaceholder')}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !e.nativeEvent.isComposing) {
                    e.preventDefault()
                    void handleRenameSubmit()
                  }
                }}
              />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setRenameDialogOpen(false)}>
              {t('cancel')}
            </Button>
            <Button onClick={handleRenameSubmit} disabled={!newTitle.trim()}>
              {t('save')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
