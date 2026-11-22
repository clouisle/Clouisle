'use client'

import * as React from 'react'
import { useTranslations } from 'next-intl'
import { Crosshair, X } from 'lucide-react'

import { ChatContainer } from '@/components/chat/chat-container'
import type { ChatMessage } from '@/components/chat/types'
import { Button } from '@/components/ui/button'
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from '@/components/ui/tooltip'
import { agentsApi, publicAgentsApi, type PublicAgent } from '@/lib/api/agents'
import { colslandApi, type DocumentAgentTask } from '@/lib/api/colsland'
import { isActiveAgentTask, subscribeAgentTask } from '@/lib/collab/agent-task'
import { cn } from '@/lib/utils'
import { convertBackendMessages } from '@/lib/utils/message-converter'

const PANEL_WIDTH_STORAGE_KEY = 'colsland-agent-chat-panel-width'
const DEFAULT_PANEL_WIDTH = 420
const MIN_PANEL_WIDTH = 340
const MAX_PANEL_WIDTH = 680
const MIN_EDITOR_WIDTH = 520

const useIsomorphicLayoutEffect =
  typeof window === 'undefined' ? React.useEffect : React.useLayoutEffect

export interface DocumentAgentChatTarget {
  taskId: string
  blockId: string
  agentId: string
  agentName: string
  conversationId: string | null
}

export interface DocumentAgentChatPanelProps {
  projectId: string
  documentId: string
  target: DocumentAgentChatTarget
  onClose: () => void
  onLocateBlock?: (blockId: string) => void
}

function clampPanelWidth(width: number): number {
  return Math.min(MAX_PANEL_WIDTH, Math.max(MIN_PANEL_WIDTH, width))
}

function buildPublicThreadMessages(
  tasks: DocumentAgentTask[],
  leafTaskId: string,
): ChatMessage[] {
  const byId = new Map(tasks.map(item => [item.id, item]))
  const chain: DocumentAgentTask[] = []
  const seen = new Set<string>()
  let cursor: DocumentAgentTask | undefined = byId.get(leafTaskId)
  while (cursor && !seen.has(cursor.id)) {
    seen.add(cursor.id)
    chain.push(cursor)
    cursor = cursor.parent_task_id ? byId.get(cursor.parent_task_id) : undefined
  }
  chain.reverse()

  const messages: ChatMessage[] = []
  for (const item of chain) {
    if (item.instruction) {
      messages.push({
        id: `task-user-${item.id}`,
        role: 'user',
        parts: [{ type: 'text', text: item.instruction }],
      })
    }
    if (item.result?.text) {
      messages.push({
        id: `task-assistant-${item.id}`,
        role: 'assistant',
        parts: [{ type: 'text', text: item.result.text }],
      })
    }
  }
  return messages
}

export function DocumentAgentChatPanel({
  projectId,
  documentId,
  target,
  onClose,
  onLocateBlock,
}: DocumentAgentChatPanelProps) {
  const t = useTranslations('platform.colslandWorkspace')

  const [currentTaskId, setCurrentTaskId] = React.useState(target.taskId)
  const [currentBlockId, setCurrentBlockId] = React.useState(target.blockId)
  const [conversationId, setConversationId] = React.useState<string | null>(
    target.conversationId,
  )

  const [agent, setAgent] = React.useState<PublicAgent | null>(null)
  const [messages, setMessages] = React.useState<ChatMessage[]>([])
  const [loading, setLoading] = React.useState(true)
  const [loadError, setLoadError] = React.useState(false)
  const [taskStatus, setTaskStatus] = React.useState<string | undefined>(undefined)

  const panelRef = React.useRef<HTMLElement | null>(null)
  const [availableWidth, setAvailableWidth] = React.useState(0)
  const [panelWidth, setPanelWidth] = React.useState<number>(() => {
    if (typeof window === 'undefined') return DEFAULT_PANEL_WIDTH
    const raw = window.localStorage.getItem(PANEL_WIDTH_STORAGE_KEY)
    const parsed = raw ? Number.parseInt(raw, 10) : Number.NaN
    return Number.isFinite(parsed) ? clampPanelWidth(parsed) : DEFAULT_PANEL_WIDTH
  })
  const dockedWidth = availableWidth >= MIN_EDITOR_WIDTH + MIN_PANEL_WIDTH
    ? Math.min(panelWidth, availableWidth - MIN_EDITOR_WIDTH)
    : null
  const resizingRef = React.useRef<{ startX: number; startWidth: number } | null>(
    null,
  )

  useIsomorphicLayoutEffect(() => {
    const container = panelRef.current?.parentElement
    if (!container) return
    const measure = () => setAvailableWidth(container.clientWidth)
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(container)
    return () => observer.disconnect()
  }, [])

  React.useEffect(() => {
    setCurrentTaskId(target.taskId)
    setCurrentBlockId(target.blockId)
    setConversationId(target.conversationId)
    setTaskStatus(undefined)
  }, [target.taskId, target.blockId, target.conversationId])

  React.useEffect(() => {
    let active = true
    publicAgentsApi
      .getPublicAgent(target.agentId)
      .then(data => {
        if (active) setAgent(data)
      })
      .catch(() => {
        if (active) setAgent(null)
      })
    return () => {
      active = false
    }
  }, [target.agentId])

  const loadConversation = React.useCallback(
    async (convId: string | null, taskIdForThread: string) => {
      if (convId) {
        try {
          const data = await agentsApi.getConversation(convId)
          setMessages(
            convertBackendMessages(
              data.messages as Parameters<typeof convertBackendMessages>[0],
            ),
          )
          setLoadError(false)
        } catch {
          setLoadError(true)
        } finally {
          setLoading(false)
        }
        return
      }

      try {
        const list = await colslandApi.listDocumentAgentTasks(projectId, documentId)
        setMessages(buildPublicThreadMessages(list, taskIdForThread))
        setLoadError(false)
      } catch {
        setLoadError(true)
      } finally {
        setLoading(false)
      }
    },
    [projectId, documentId],
  )

  React.useEffect(() => {
    setLoading(true)
    setLoadError(false)
    void loadConversation(conversationId, currentTaskId)
  }, [conversationId, currentTaskId, loadConversation])

  const prevStatusRef = React.useRef<string | undefined>(undefined)
  React.useEffect(() => {
    if (!projectId || !documentId || !currentTaskId) return
    return subscribeAgentTask(projectId, documentId, currentTaskId, task => {
      const nextStatus = task?.status
      const wasActive = isActiveAgentTask(prevStatusRef.current)
      prevStatusRef.current = nextStatus
      setTaskStatus(nextStatus)
      if (
        task?.can_view_chat &&
        task.conversation_id &&
        task.conversation_id !== conversationId
      ) {
        setConversationId(task.conversation_id)
      }
      if (wasActive && nextStatus && !isActiveAgentTask(nextStatus)) {
        void loadConversation(
          task?.can_view_chat ? (task.conversation_id ?? conversationId) : null,
          currentTaskId,
        )
      }
    })
  }, [projectId, documentId, currentTaskId, conversationId, loadConversation])

  const handleResizeStart = React.useCallback(
    (event: React.MouseEvent<HTMLDivElement>) => {
      event.preventDefault()
      resizingRef.current = { startX: event.clientX, startWidth: dockedWidth ?? panelWidth }

      const onMouseMove = (moveEvent: MouseEvent) => {
        if (!resizingRef.current) return
        const delta = resizingRef.current.startX - moveEvent.clientX
        const nextWidth = clampPanelWidth(resizingRef.current.startWidth + delta)
        setPanelWidth(nextWidth)
      }

      const onMouseUp = () => {
        resizingRef.current = null
        window.removeEventListener('mousemove', onMouseMove)
        window.removeEventListener('mouseup', onMouseUp)
        setPanelWidth(latest => {
          try {
            window.localStorage.setItem(PANEL_WIDTH_STORAGE_KEY, String(latest))
          } catch {
            // Ignore storage errors in restricted contexts.
          }
          return latest
        })
      }

      window.addEventListener('mousemove', onMouseMove)
      window.addEventListener('mouseup', onMouseUp)
    },
    [dockedWidth, panelWidth],
  )


  return (
    <aside
      ref={panelRef}
      aria-label={t('agentChatPanelTitle')}
      data-testid="document-agent-chat-panel"
      style={dockedWidth !== null ? { width: `${dockedWidth}px` } : undefined}
      className={cn(
        'flex h-svh min-w-0 flex-col border-l bg-background',
        dockedWidth !== null
          ? 'sticky top-0 z-auto shrink-0'
          : 'fixed inset-y-0 right-0 z-[65] w-full max-w-[420px] shadow-xl',
      )}
    >
      {dockedWidth !== null && (
        <div
          role="separator"
          aria-orientation="vertical"
          onMouseDown={handleResizeStart}
          className="absolute inset-y-0 left-0 z-10 w-1.5 -translate-x-1/2 cursor-col-resize transition-colors hover:bg-primary/30"
        />
      )}

      <div className="absolute right-3 top-3 z-20 flex items-center gap-1">
          {onLocateBlock && (
            <Tooltip>
              <TooltipTrigger
                render={
                  <Button
                    type="button"
                    variant="outline"
                    size="icon"
                    className="size-7 bg-background shadow-sm"
                    aria-label={t('agentChatPanelLocate')}
                    onClick={() => onLocateBlock(currentBlockId)}
                  >
                    <Crosshair className="size-3.5" aria-hidden="true" />
                  </Button>
                }
              />
              <TooltipContent side="bottom">
                {t('agentChatPanelLocate')}
              </TooltipContent>
            </Tooltip>
          )}
          <Tooltip>
            <TooltipTrigger
              render={
                <Button
                  type="button"
                  variant="outline"
                  size="icon"
                  className="size-7 bg-background shadow-sm"
                  aria-label={t('agentChatPanelClose')}
                  onClick={onClose}
                >
                  <X className="size-4" aria-hidden="true" />
                </Button>
              }
            />
            <TooltipContent side="bottom">
              {t('agentChatPanelClose')}
            </TooltipContent>
          </Tooltip>
        </div>

      {loadError && (
        <div role="alert" className="absolute left-4 right-4 top-16 z-10 rounded-md border bg-background px-4 py-2 text-xs text-destructive shadow-sm">
          {t('agentChatPanelLoadFailed')}
        </div>
      )}

      <div className="flex min-h-0 min-w-0 w-full flex-1 flex-col overflow-hidden">
        <ChatContainer
          messages={messages}
          isLoading={loading}
          isStreaming={isActiveAgentTask(taskStatus)}
          hideToolCalls={agent?.hide_tool_calls}
          hideMessageActions={agent?.hide_message_actions}
          hideReasoning={agent?.hide_reasoning}
          hideCitations={agent ? !agent.enable_citations : false}
          hideArtifactList={agent?.hide_artifact_list}
          conversationId={conversationId}
          showUserMessageScale
          className="min-h-0 min-w-0 w-full flex-1"
        />
      </div>
    </aside>
  )
}
