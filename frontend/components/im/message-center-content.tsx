'use client'

import * as React from 'react'
import { useRouter } from '@/lib/navigation'
import { imApi, type ImConversation, type ImMessage, type ImSearchResult } from '@/lib/api'
import { ConversationList } from './conversation-list'
import { ChatWindow } from './chat-window'
import type { DocumentMentionTarget } from '@/lib/im/message-presentation'
import { NewChatDialog } from './new-chat-dialog'

export interface MessageCenterContentProps {
  currentUserId: string
  currentUserName?: string
  currentUserAvatar?: string | null
  onUnreadUpdated?: () => void
  /** Conversation to select after opening, e.g. from a mention profile card. */
  initialConversationId?: string | null
  onInitialConversationHandled?: () => void
  /** Notifies parent (e.g. modal wrapper) when the active conversation changes. */
  onSelectedConversationChange?: (conversationId: string | null) => void
  /** Notifies parent (e.g. modal wrapper) to close after navigating from a card. */
  onRequestClose?: () => void
}

export function MessageCenterContent({
  currentUserId,
  onUnreadUpdated,
  currentUserName,
  currentUserAvatar,
  initialConversationId = null,
  onInitialConversationHandled,
  onSelectedConversationChange,
  onRequestClose,
}: MessageCenterContentProps) {
  const router = useRouter()

  const [conversations, setConversations] = React.useState<ImConversation[]>([])
  const [selectedConv, setSelectedConv] = React.useState<ImConversation | null>(null)
  const [search, setSearch] = React.useState('')
  const [newChatOpen, setNewChatOpen] = React.useState(false)
  const [targetJump, setTargetJump] = React.useState<{ seq: number; messageId: string } | null>(null)
  const [liveMessage, setLiveMessage] = React.useState<ImMessage | null>(null)
  const [reconnectVersion, setReconnectVersion] = React.useState(0)

  // 会话列表请求令牌：只接受最新一次请求的结果
  const listRequestRef = React.useRef(0)
  const pendingInitialTargetRef = React.useRef<string | null>(null)

  // 刷新会话列表
  const refreshConversations = React.useCallback(async (targetSelectId?: string) => {
    const requestId = listRequestRef.current + 1
    listRequestRef.current = requestId
    try {
      const items = await imApi.listConversations()
      if (requestId !== listRequestRef.current) {
        // 迟到的旧请求响应，丢弃
        return undefined
      }
      setConversations(items)
      if (targetSelectId) {
        const found = items.find((c) => c.id === targetSelectId)
        if (found) setSelectedConv(found)
      }
      setSelectedConv((current) => {
        if (targetSelectId) {
          return items.find((c) => c.id === targetSelectId) || current
        }
        if (current && items.some((c) => c.id === current.id)) {
          return items.find((c) => c.id === current.id) || current
        }
        // 未选中或原会话已不可见：默认选中系统通知会话或第一个会话
        const sys = items.find((c) => c.type === 'system')
        return sys || items[0] || null
      })
      return items
    } catch (err) {
      console.error('Failed to load conversations:', err)
      return undefined
    }
  }, [])

  React.useEffect(() => {
    const target = initialConversationId ?? undefined
    // 深链选中的会话被清空时不再重复拉取列表
    if (target === undefined && pendingInitialTargetRef.current !== null) {
      pendingInitialTargetRef.current = null
      return
    }
    pendingInitialTargetRef.current = target ?? null
    void refreshConversations(target).then((items) => {
      // A stale response returns undefined; keep the target until retried.
      if (target && items) onInitialConversationHandled?.()
    })
  }, [initialConversationId, refreshConversations, onInitialConversationHandled])

  // SSE 实时下推监听
  React.useEffect(() => {
    const unsubscribe = imApi.subscribeEvents({
      onReconnect: () => {
        void refreshConversations()
        onUnreadUpdated?.()
        setReconnectVersion((version) => version + 1)
      },
      onNewMessage: (msg) => {
        const isCurrent = selectedConv?.id === msg.conversation_id
        if (isCurrent) {
          setLiveMessage(msg)
          imApi.markRead(msg.conversation_id, msg.seq).catch(() => {})
        }

        setConversations((prev) => {
          const idx = prev.findIndex((c) => c.id === msg.conversation_id)
          if (idx === -1) {
            void refreshConversations()
            return prev
          }
          const current = prev[idx]
          // 迟到的旧事件不能回退会话预览与最新序号
          if (msg.seq <= current.latest_seq) return prev
          const next = [...prev]
          next[idx] = {
            ...current,
            last_message_content: msg.content,
            last_message_at: msg.created_at,
            latest_seq: msg.seq,
            // 仅在非当前会话且事件确实更新时递增，避免重复投递重复计数
            unread_count: isCurrent ? current.unread_count : (current.unread_count || 0) + 1,
          }
          return next.sort((a, b) => {
            const pA = a.is_pinned ? 1 : 0
            const pB = b.is_pinned ? 1 : 0
            if (pA !== pB) return pB - pA
            const tA = a.last_message_at || a.created_at
            const tB = b.last_message_at || b.created_at
            return tB.localeCompare(tA)
          })
        })

        onUnreadUpdated?.()
      },
      onConversationRead: (data) => {
        setConversations((prev) =>
          prev.map((c) => {
            if (c.id !== data.conversation_id) return c
            // 按已读游标重算：部分已读时，更新的消息仍保持未读
            const lastRead = Math.max(c.last_read_seq || 0, data.last_read_seq || 0)
            return {
              ...c,
              last_read_seq: lastRead,
              unread_count: Math.max((c.latest_seq || 0) - lastRead, 0),
            }
          })
        )
        onUnreadUpdated?.()
      },
    })

    return () => {
      unsubscribe()
    }
  }, [selectedConv?.id, refreshConversations, onUnreadUpdated])

  // 选中会话
  const handleSelectConversation = (conv: ImConversation) => {
    setTargetJump(null)
    setSelectedConv(conv)
    if (conv.unread_count > 0) {
      // 乐观清除该会话未读数
      setConversations((prev) =>
        prev.map((c) => (c.id === conv.id ? { ...c, unread_count: 0 } : c))
      )
      onUnreadUpdated?.()
    }
  }

  // 点击历史消息搜索结果直接定位会话与消息切片
  const handleSelectSearchResult = (result: ImSearchResult) => {
    setTargetJump(null)
    const existing = conversations.find((c) => c.id === result.conversation_id)
    if (existing) {
      handleSelectConversation(existing)
      setTargetJump({ seq: result.seq, messageId: result.message_id })
      return
    }
    // 列表里没有该会话（例如刚被创建/不在当前分页内）：先刷新列表再定位
    void refreshConversations(result.conversation_id).then((items) => {
      if (items?.some((c) => c.id === result.conversation_id)) {
        setTargetJump({ seq: result.seq, messageId: result.message_id })
      }
    })
  }

  // 发起新聊天
  const handleCreateChat = async (targetUserId: string) => {
    try {
      const conv = await imApi.createDirectConversation(targetUserId)
      await refreshConversations(conv.id)
    } catch (err) {
      console.error('Failed to create direct conversation:', err)
    }
  }

  React.useEffect(() => {
    onSelectedConversationChange?.(selectedConv?.id ?? null)
  }, [selectedConv?.id, onSelectedConversationChange])

  // 打开被 @ 的文档：只使用结构化校验过的 id，绝不消费 payload.link_url
  const handleOpenDocumentMention = React.useCallback(
    (target: DocumentMentionTarget) => {
      onRequestClose?.()
      router.push(
        `/colsland/projects/${target.projectId}/documents/${target.documentId}?mention=${target.mentionId}`,
      )
    },
    [onRequestClose, router]
  )

  return (
    <>
      {/* 双栏架构：左栏会话列表，右栏聊天窗口 */}
      <div
        data-testid="message-center-content"
        className="flex h-full min-h-0 flex-1 overflow-hidden"
      >
        <ConversationList
          conversations={conversations}
          selectedId={selectedConv?.id || null}
          onSelect={handleSelectConversation}
          onSelectSearchResult={handleSelectSearchResult}
          onNewChat={() => setNewChatOpen(true)}
          search={search}
          onSearchChange={setSearch}
        />

        <ChatWindow
          conversation={selectedConv}
          currentUserId={currentUserId}
          currentUserName={currentUserName}
          currentUserAvatar={currentUserAvatar}
          incomingMessage={liveMessage}
          reconnectVersion={reconnectVersion}
          targetSeq={targetJump?.seq}
          targetMessageId={targetJump?.messageId}
          onMessageSent={() => {
            void refreshConversations()
          }}
          onOpenDocumentMention={handleOpenDocumentMention}
        />
      </div>

      {/* 选择联系人发起对话的小弹窗 */}
      <NewChatDialog
        open={newChatOpen}
        onOpenChange={setNewChatOpen}
        onSelectUser={handleCreateChat}
      />
    </>
  )
}
