import { test, expect, jest, mock } from 'bun:test'
import * as React from 'react'
import { act, create, type ReactTestRenderer } from 'react-test-renderer'
import { ConversationList } from './conversation-list'
import { NewChatDialog } from './new-chat-dialog'
import { ChatWindow } from './chat-window'
import { MessageCenterContent } from './message-center-content'
import { type ImConversation, type ImMessage } from '@/lib/api'
import { stripMarkdown } from '@/lib/utils'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

function nodeText(node: unknown): string {
  if (typeof node === 'string' || typeof node === 'number') return String(node)
  const children = (node as { children?: unknown[] } | null)?.children
  return Array.isArray(children) ? children.map(nodeText).join('') : ''
}

mock.module('@/lib/i18n', () => ({
  useTranslations: () => (key: string) => key,
  useLocale: () => 'zh',
}))
const routerPush = mock(() => {})
mock.module('@/lib/navigation', () => ({
  useRouter: () => ({ push: routerPush, replace: mock(() => {}) }),
}))
const element = ({ children, ...props }: React.PropsWithChildren<Record<string, unknown>>) => (
  <div {...props}>{children}</div>
)
mock.module('@/components/ui/dialog', () => ({
  Dialog: element,
  DialogContent: element,
  DialogHeader: element,
  DialogTitle: element,
}))
mock.module('@/components/ui/hover-card', () => ({
  HoverCard: ({ children }: React.PropsWithChildren) => <>{children}</>,
  HoverCardTrigger: ({ render }: { render?: React.ReactNode }) => render ?? null,
  HoverCardContent: element,
}))
mock.module('@/contexts/site-settings-context', () => ({
  useSiteSettings: () => ({
    settings: { site_name: 'Clouisle', site_icon: '' },
    isLoading: false,
  }),
}))
mock.module('@/components/default-site-icon', () => ({
  DefaultSiteIcon: () => <span data-testid="default-site-icon" />,
}))
mock.module('streamdown', () => ({
  Streamdown: ({
    children,
    remarkPlugins,
  }: {
    children?: React.ReactNode
    remarkPlugins?: unknown[]
  }) => (
    <div
      data-testid="streamdown"
      data-remark-plugin-count={
        Array.isArray(remarkPlugins) ? String(remarkPlugins.length) : '0'
      }
    >
      {children}
    </div>
  ),
}))
mock.module('sonner', () => ({
  toast: { error: mock(() => {}), success: mock(() => {}), info: mock(() => {}) },
}))
const teamContextValue = {
  currentTeam: { id: 'team-1', name: 'Team One' },
  teams: [
    { id: 'team-1', name: 'Team One' },
    { id: 'team-2', name: 'Research Team' },
  ],
  isLoading: false,
  setCurrentTeam: mock(() => {}),
  refreshTeams: mock(async () => {}),
}
mock.module('@/contexts/team-context', () => ({
  useTeam: () => teamContextValue,
  useOptionalTeam: () => teamContextValue,
}))
mock.module('@/components/chat/authenticated-asset', () => ({
  useAuthenticatedAssetUrl: () => ({ src: '/blob-url', loading: false, error: false }),
  downloadAuthenticatedAsset: mock(async () => {}),
}))


mock.module('@/lib/api', () => ({
  imApi: {
    listConversations: mock(async () => []),
    getMessages: mock(async () => ({ messages: [], has_more: false })),
    sendMessage: mock(async () => ({
      id: 'msg-1',
      conversation_id: 'conv-1',
      seq: 1,
      content: 'hello',
      msg_type: 'text',
      created_at: '2026-11-04T00:00:00Z',
    })),
    markRead: mock(async () => ({ cleared: 0 })),
    createDirectConversation: mock(async () => null),
    listContacts: mock(async () => [
      { id: 'user-2', username: 'bob', full_name: 'Bob' },
    ]),
    searchMessages: mock(async () => [
      {
        message_id: 'msg-found-1',
        conversation_id: 'conv-user',
        seq: 5,
        content: 'I found what you asked',
        msg_type: 'text',
        conversation_type: 'direct',
        created_at: '2026-11-04T12:00:00Z',
        peer: { id: 'user-bob', username: 'bob', full_name: 'Bob Builder' },
      },
    ]),
    subscribeEvents: mock(() => () => {}),
  },
}))

test('renders conversation list and filters by search query', () => {
  const conversations: ImConversation[] = [
    {
      id: 'conv-sys',
      type: 'system',
      is_pinned: true,
      is_muted: false,
      last_read_seq: 0,
      latest_seq: 1,
      unread_count: 2,
      last_message_content: 'Notice message',
      last_message_at: '2026-11-04T12:00:00Z',
      created_at: '2026-11-04T10:00:00Z',
      updated_at: '2026-11-04T12:00:00Z',
    },
    {
      id: 'conv-user',
      type: 'direct',
      is_pinned: false,
      is_muted: false,
      last_read_seq: 5,
      latest_seq: 5,
      unread_count: 0,
      last_message_content: 'Hey Alice',
      last_message_at: '2026-11-04T11:00:00Z',
      peer: { id: 'user-bob', username: 'bob', full_name: 'Bob Builder' },
      created_at: '2026-11-04T09:00:00Z',
      updated_at: '2026-11-04T11:00:00Z',
    },
  ]

  // oxlint-disable-next-line typescript/no-redundant-type-constituents
  let selectedConv: ImConversation | null = null
  let renderer!: ReactTestRenderer

  act(() => {
    renderer = create(
      <ConversationList
        conversations={conversations}
        selectedId="conv-sys"
        onSelect={(c) => {
          selectedConv = c
        }}
        onNewChat={() => {}}
        search=""
        onSearchChange={() => {}}
      />
    )
  })

  expect(renderer.root.findAllByType('button').length).toBe(3) // 1个新对话按钮 + 2个会话按钮

  // 点击单聊会话
  const buttons = renderer.root.findAllByType('button')
  act(() => {
    buttons[2].props.onClick()
  })

  expect(selectedConv?.id).toBe('conv-user')
})

test('renders new chat dialog and lists candidates', async () => {
  let selectedUser = ''
  let renderer!: ReactTestRenderer

  await act(async () => {
    renderer = create(
      <NewChatDialog
        open={true}
        onOpenChange={() => {}}
        onSelectUser={(uid) => {
          selectedUser = uid
        }}
      />
    )
    await Promise.resolve()
  })

  const userButtons = renderer.root.findAllByType('button')
  expect(userButtons.length).toBeGreaterThan(0)

  act(() => {
    userButtons[0].props.onClick()
  })
  expect(selectedUser).toBe('user-2')
})

test('ChatWindow ignores Enter key during Chinese IME composition', async () => {
  const conv: ImConversation = {
    id: 'conv-direct',
    type: 'direct',
    is_pinned: false,
    is_muted: false,
    last_read_seq: 1,
    latest_seq: 1,
    unread_count: 0,
    peer: { id: 'user-bob', username: 'bob', full_name: 'Bob' },
    created_at: '2026-11-04T00:00:00Z',
    updated_at: '2026-11-04T00:00:00Z',
  }

  let renderer!: ReactTestRenderer
  await act(async () => {
    renderer = create(<ChatWindow conversation={conv} currentUserId="user-alice" />)
    await new Promise((resolve) => setTimeout(resolve, 0))
  })

  const textarea = renderer.root.findByType('textarea')
  act(() => {
    textarea.props.onChange({ target: { value: 'nihao' } })
  })

  const preventDefault = mock()
  const { imApi } = await import('@/lib/api')
  const sendMessage = imApi.sendMessage as unknown as { mockClear: () => void; mock: { calls: unknown[] } }
  sendMessage.mockClear()

  // 1. 在 compositionstart 激活期间按 Enter：应当忽略，不发送
  act(() => {
    textarea.props.onCompositionStart()
  })
  act(() => {
    textarea.props.onKeyDown({
      key: 'Enter',
      shiftKey: false,
      keyCode: 229,
      nativeEvent: { isComposing: true },
      preventDefault,
    })
  })
  expect(preventDefault).not.toHaveBeenCalled()
  expect(imApi.sendMessage).not.toHaveBeenCalled()

  // 2. compositionend 结束后按 Enter：正常发送
  act(() => {
    textarea.props.onCompositionEnd()
  })
  act(() => {
    textarea.props.onKeyDown({
      key: 'Enter',
      shiftKey: false,
      keyCode: 13,
      nativeEvent: { isComposing: false },
      preventDefault,
    })
  })
  expect(preventDefault).toHaveBeenCalledTimes(1)
})

test('stripMarkdown removes markdown syntax markers cleanly', () => {
  expect(stripMarkdown('**文档索引成功** 知识库 **111** 中的文件已处理完成')).toBe(
    '文档索引成功 知识库 111 中的文件已处理完成'
  )
  expect(stripMarkdown('# 标题\n\n- 列表项1\n- 列表项2\n> [链接](https://example.com)')).toBe(
    '标题 列表项1 列表项2 链接'
  )
  expect(stripMarkdown('```python\nprint(1)\n``` 普通文本 `inline_code`')).toBe(
    '普通文本 inline_code'
  )
  expect(stripMarkdown(null)).toBe('')
})

test('ConversationList strips markdown in last_message_content subtitle', () => {
  const convs: ImConversation[] = [
    {
      id: 'conv-notif',
      type: 'system',
      is_pinned: true,
      is_muted: false,
      last_read_seq: 1,
      latest_seq: 1,
      unread_count: 0,
      last_message_content: '**文档索引成功** 知识库 **111** 中的文件',
      last_message_at: '2026-11-04T12:00:00Z',
      created_at: '2026-11-04T10:00:00Z',
      updated_at: '2026-11-04T12:00:00Z',
    },
  ]

  let renderer!: ReactTestRenderer
  act(() => {
    renderer = create(
      <ConversationList
        conversations={convs}
        selectedId="conv-notif"
        onSelect={() => {}}
        onNewChat={() => {}}
        search=""
        onSearchChange={() => {}}
      />
    )
  })

  const p = renderer.root.findByType('p')
  const text = p.children.map((child) => (typeof child === 'string' || typeof child === 'number' ? String(child) : '')).join('')
  expect(text).toBe('文档索引成功 知识库 111 中的文件')
  expect(text).not.toContain('**')
})

test('ChatWindow renders date divider only between different days without history', async () => {
  const conv: ImConversation = {
    id: 'conv-span-days',
    type: 'direct',
    is_pinned: false,
    is_muted: false,
    last_read_seq: 2,
    latest_seq: 2,
    unread_count: 0,
    peer: { id: 'user-bob', username: 'bob', full_name: 'Bob' },
    created_at: '2026-11-04T00:00:00Z',
    updated_at: '2026-11-05T00:00:00Z',
  }

  const { imApi } = await import('@/lib/api')
  imApi.getMessages = mock(async () => ({
    messages: [
      {
        id: 'msg-day-1',
        conversation_id: 'conv-span-days',
        seq: 1,
        content: 'Yesterday message',
        msg_type: 'text',
        status: 'normal',
        created_at: '2026-11-04T10:00:00Z',
      },
      {
        id: 'msg-day-2',
        conversation_id: 'conv-span-days',
        seq: 2,
        content: 'Today message',
        msg_type: 'text',
        status: 'normal',
        created_at: '2026-11-05T10:00:00Z',
      },
    ],
    has_more: false,
  }))

  let renderer!: ReactTestRenderer
  await act(async () => {
    renderer = create(<ChatWindow conversation={conv} currentUserId="user-alice" />)
    await new Promise((resolve) => setTimeout(resolve, 0))
  })

  const dividers = renderer.root.findAll(
    (node) => node.props['data-testid'] === 'im-date-divider'
  )
  expect(dividers.length).toBe(1) // 首条消息前不显示分割线，仅跨天处显示

  const earliestNotice = renderer.root.findAll(
    (node) => node.props.children === 'earliestMessageNotice'
  )
  expect(earliestNotice.length).toBe(0)
})

test('MessageCenterContent renders and mounts correctly', async () => {
  let renderer!: ReactTestRenderer
  await act(async () => {
    renderer = create(
      <MessageCenterContent currentUserId="user-alice" />
    )
    await Promise.resolve()
  })

  expect(renderer.root).toBeTruthy()
})

test('ChatWindow keeps single newlines and passes the line-break remark plugin', async () => {
  const conv: ImConversation = {
    id: 'conv-newlines',
    type: 'direct',
    is_pinned: false,
    is_muted: false,
    last_read_seq: 0,
    latest_seq: 1,
    unread_count: 0,
    peer: { id: 'user-bob', username: 'bob', full_name: 'Bob' },
    created_at: '2026-12-19T00:00:00Z',
    updated_at: '2026-12-19T00:00:00Z',
  }
  const { imApi } = await import('@/lib/api')
  imApi.getMessages = mock(async () => ({
    messages: [
      {
        id: 'msg-newline',
        conversation_id: conv.id,
        seq: 1,
        content: '第一行\n第二行\n第三行',
        msg_type: 'text',
        status: 'normal',
        created_at: '2026-12-19T01:00:00Z',
      },
    ],
    has_more: false,
  }))

  let renderer!: ReactTestRenderer
  await act(async () => {
    renderer = create(<ChatWindow conversation={conv} currentUserId="user-alice" />)
    await new Promise((resolve) => setTimeout(resolve, 0))
  })

  const bubble = renderer.root.findAll(
    (node) =>
      node.props['data-testid'] === 'streamdown' &&
      node.props.children === '第一行\n第二行\n第三行'
  )[0]
  expect(bubble).toBeTruthy()
  expect(bubble.props['data-remark-plugin-count']).toBe('1')
})

test('selects the conversation requested by a mention card', async () => {
  const { imApi } = await import('@/lib/api')
  const systemConv: ImConversation = {
    id: 'conv-system',
    type: 'system',
    is_pinned: true,
    is_muted: false,
    last_read_seq: 0,
    latest_seq: 0,
    unread_count: 0,
    created_at: '2026-11-04T10:00:00Z',
    updated_at: '2026-11-05T08:00:00Z',
  }
  const directConv: ImConversation = {
    id: 'conv-from-mention',
    type: 'direct',
    is_pinned: false,
    is_muted: false,
    last_read_seq: 0,
    latest_seq: 0,
    unread_count: 0,
    peer: { id: 'user-bob', username: 'bob', full_name: 'Bob' },
    created_at: '2026-11-04T10:00:00Z',
    updated_at: '2026-11-05T08:00:00Z',
  }

  imApi.listConversations = mock(async () => [systemConv, directConv])
  imApi.getMessages = mock(async () => ({ messages: [], has_more: false }))
  imApi.markRead = mock(async () => ({ cleared: 0 }))
  imApi.subscribeEvents = mock(() => () => {})
  const handled = mock(() => {})

  await act(async () => {
    create(
      <MessageCenterContent
        currentUserId="user-alice"
        initialConversationId={directConv.id}
        onInitialConversationHandled={handled}
      />,
    )
    await Promise.resolve()
    await Promise.resolve()
    await new Promise(resolve => setTimeout(resolve, 0))
  })

  expect(imApi.listConversations).toHaveBeenCalled()
  expect(imApi.getMessages.mock.calls.map(call => call[0])).toEqual([
    directConv.id,
  ])
  expect(handled.mock.calls.length).toBeGreaterThan(0)
})

test('ChatWindow renders unread divider before first unread message', async () => {
  const convWithUnread: ImConversation = {
    id: 'conv-with-unread',
    type: 'direct',
    is_pinned: false,
    is_muted: false,
    last_read_seq: 1, // 已读到 seq 1
    latest_seq: 3,    // 最新到 seq 3
    unread_count: 2,  // 有 2 条未读 (seq 2, 3)
    peer: { id: 'user-bob', username: 'bob', full_name: 'Bob' },
    created_at: '2026-11-04T00:00:00Z',
    updated_at: '2026-11-04T00:00:00Z',
  }

  const { imApi } = await import('@/lib/api')
  imApi.getMessages = mock(async () => ({
    messages: [
      {
        id: 'msg-read-1',
        conversation_id: 'conv-with-unread',
        seq: 1,
        content: 'Read message',
        msg_type: 'text',
        status: 'normal',
        created_at: '2026-11-04T10:00:00Z',
      },
      {
        id: 'msg-unread-2',
        conversation_id: 'conv-with-unread',
        seq: 2,
        content: 'Unread message 1',
        msg_type: 'text',
        status: 'normal',
        created_at: '2026-11-04T10:05:00Z',
      },
      {
        id: 'msg-unread-3',
        conversation_id: 'conv-with-unread',
        seq: 3,
        content: 'Unread message 2',
        msg_type: 'text',
        status: 'normal',
        created_at: '2026-11-04T10:10:00Z',
      },
    ],
    has_more: false,
  }))

  let renderer!: ReactTestRenderer
  await act(async () => {
    renderer = create(<ChatWindow conversation={convWithUnread} currentUserId="user-alice" />)
    await Promise.resolve()
  })

  // 检查是否渲染了未读分割线
  const unreadDividers = renderer.root.findAll(
    (node) => node.props.id === 'im-unread-divider'
  )
  expect(unreadDividers.length).toBe(1)
})

test('ChatWindow preserves textarea focus and enabled state while sending', async () => {
  const conv: ImConversation = {
    id: 'conv-focus',
    type: 'direct',
    is_pinned: false,
    is_muted: false,
    last_read_seq: 1,
    latest_seq: 1,
    unread_count: 0,
    peer: { id: 'user-bob', username: 'bob', full_name: 'Bob' },
    created_at: '2026-11-04T00:00:00Z',
    updated_at: '2026-11-04T00:00:00Z',
  }

  let renderer!: ReactTestRenderer
  await act(async () => {
    renderer = create(<ChatWindow conversation={conv} currentUserId="user-alice" />)
    await new Promise((resolve) => setTimeout(resolve, 0))
  })

  const textarea = renderer.root.findByType('textarea')
  expect(Boolean(textarea.props.disabled)).toBe(false)

  act(() => {
    textarea.props.onChange({ target: { value: 'New message to send' } })
  })

  const preventDefault = mock()
  await act(async () => {
    await textarea.props.onKeyDown({
      key: 'Enter',
      shiftKey: false,
      keyCode: 13,
      nativeEvent: { isComposing: false },
      preventDefault,
    })
  })

  expect(preventDefault).toHaveBeenCalledTimes(1)
  expect(Boolean(textarea.props.disabled)).toBe(false)
})

test('ChatWindow splits text, image and file into ordered separate messages', async () => {
  const conv: ImConversation = {
    id: 'conv-split',
    type: 'direct',
    is_pinned: false,
    is_muted: false,
    last_read_seq: 0,
    latest_seq: 0,
    unread_count: 0,
    peer: { id: 'user-bob', username: 'bob', full_name: 'Bob' },
    created_at: '2026-11-04T00:00:00Z',
    updated_at: '2026-11-04T00:00:00Z',
  }

  const { imApi } = await import('@/lib/api')
  const sent: Array<Record<string, unknown>> = []
  imApi.uploadAttachment = mock(async (_convId: string, file: File) => ({
    asset_id: `asset-${file.name}`,
    filename: file.name,
    size: 10,
    content_type: file.type,
    url: `/api/v1/upload/files/${file.name}`,
  }))
  imApi.sendMessage = mock(async (_convId: string, payload: Record<string, unknown>) => {
    sent.push(payload)
    return {
      id: `msg-${String(payload.client_msg_id)}`,
      conversation_id: conv.id,
      seq: sent.length,
      msg_type: payload.msg_type ?? 'text',
      content: payload.content,
      status: 'normal',
      created_at: '2026-11-04T00:00:00Z',
      attachment: payload.asset_id
        ? {
            asset_id: payload.asset_id,
            filename: 'f',
            size: 10,
            content_type: 'image/png',
            url: '/x',
          }
        : null,
    }
  })

  let renderer!: ReactTestRenderer
  await act(async () => {
    renderer = create(<ChatWindow conversation={conv} currentUserId="user-alice" />)
    await new Promise((resolve) => setTimeout(resolve, 0))
  })

  const textarea = renderer.root.findByType('textarea')
  act(() => {
    textarea.props.onChange({ target: { value: 'hello' } })
  })

  const fileInputs = renderer.root.findAll(
    (node) => node.type === 'input' && node.props.type === 'file'
  )
  expect(fileInputs.length).toBe(1)

  await act(async () => {
    fileInputs[0].props.onChange({
      target: {
        files: [
          new File(['x'], 'a.png', { type: 'image/png' }),
          new File(['y'], 'b.pdf', { type: 'application/pdf' }),
        ],
        value: '',
      },
    })
    await new Promise((resolve) => setTimeout(resolve, 0))
  })

  const sendButton = renderer.root.findAll(
    (node) => node.type === 'button' && node.props['aria-label'] === 'send'
  )[0]
  await act(async () => {
    await sendButton.props.onClick()
  })

  expect(sent.length).toBe(3)
  expect(sent[0]).toMatchObject({ content: 'hello', msg_type: 'text' })
  expect(sent[1]).toMatchObject({ content: '', msg_type: 'file', asset_id: 'asset-a.png' })
  expect(sent[2]).toMatchObject({ content: '', msg_type: 'file', asset_id: 'asset-b.pdf' })
  expect(String(sent[0].client_msg_id).endsWith('-text')).toBe(true)
  expect(String(sent[1].client_msg_id).endsWith('-asset-a.')).toBe(true)
  expect(String(sent[2].client_msg_id).endsWith('-asset-b.')).toBe(true)
})

test('ChatWindow retries a failed draft with stable client message ids', async () => {
  const conv: ImConversation = {
    id: 'conv-retry',
    type: 'direct',
    is_pinned: false,
    is_muted: false,
    last_read_seq: 0,
    latest_seq: 0,
    unread_count: 0,
    peer: { id: 'user-bob', username: 'bob', full_name: 'Bob' },
    created_at: '2026-11-04T00:00:00Z',
    updated_at: '2026-11-04T00:00:00Z',
  }

  const { imApi } = await import('@/lib/api')
  const imageIds: string[] = []
  let failImage = true
  imApi.uploadAttachment = mock(async (_convId: string, file: File) => ({
    asset_id: 'asset-retry-image',
    filename: file.name,
    size: 10,
    content_type: file.type,
    url: `/api/v1/upload/files/${file.name}`,
  }))
  imApi.sendMessage = mock(async (_convId: string, payload: Record<string, unknown>) => {
    if (payload.msg_type === 'file' && payload.content === '') {
      imageIds.push(String(payload.client_msg_id))
      if (failImage) {
        failImage = false
        throw new Error('network down')
      }
    }
    return {
      id: `msg-${String(payload.client_msg_id)}`,
      conversation_id: conv.id,
      seq: 1,
      msg_type: payload.msg_type ?? 'text',
      content: payload.content,
      status: 'normal',
      created_at: '2026-11-04T00:00:00Z',
      attachment: null,
    }
  })

  let renderer!: ReactTestRenderer
  await act(async () => {
    renderer = create(<ChatWindow conversation={conv} currentUserId="user-alice" />)
    await new Promise((resolve) => setTimeout(resolve, 0))
  })

  const textarea = renderer.root.findByType('textarea')
  act(() => {
    textarea.props.onChange({ target: { value: 'draft' } })
  })
  const imageInput = renderer.root.findAll(
    (node) => node.type === 'input' && node.props.type === 'file'
  )[0]
  await act(async () => {
    imageInput.props.onChange({
      target: { files: [new File(['x'], 'a.png', { type: 'image/png' })], value: '' },
    })
    await new Promise((resolve) => setTimeout(resolve, 0))
  })

  const sendButton = () =>
    renderer.root.findAll(
      (node) => node.type === 'button' && node.props['aria-label'] === 'send'
    )[0]

  await act(async () => {
    await sendButton().props.onClick()
  })
  await act(async () => {
    await sendButton().props.onClick()
  })

  expect(imageIds.length).toBe(2)
  expect(imageIds[0]).toBe(imageIds[1])
})

test('ChatWindow keeps a live SSE message that arrives during the initial history load', async () => {
  const conv: ImConversation = {
    id: 'conv-live-merge',
    type: 'direct',
    is_pinned: false,
    is_muted: false,
    last_read_seq: 0,
    latest_seq: 2,
    unread_count: 0,
    peer: { id: 'user-bob', username: 'bob', full_name: 'Bob' },
    created_at: '2026-11-04T00:00:00Z',
    updated_at: '2026-11-04T00:00:00Z',
  }

  const { imApi } = await import('@/lib/api')
  type MessagePage = { messages: ImMessage[]; has_more: boolean }
  let resolveLoad!: (value: MessagePage) => void
  const loadPromise = new Promise<MessagePage>((resolve) => {
    resolveLoad = resolve
  })
  imApi.getMessages = mock(async () => loadPromise)

  const loaded: ImMessage[] = [
    {
      id: 'msg-loaded-1',
      conversation_id: conv.id,
      seq: 1,
      content: 'loaded one',
      msg_type: 'text',
      status: 'normal',
      created_at: '2026-11-04T10:00:00Z',
    },
    {
      id: 'msg-loaded-2',
      conversation_id: conv.id,
      seq: 2,
      content: 'loaded two',
      msg_type: 'text',
      status: 'normal',
      created_at: '2026-11-04T10:01:00Z',
    },
  ]
  const live: ImMessage = {
    id: 'msg-live-3',
    conversation_id: conv.id,
    seq: 3,
    content: 'live message',
    msg_type: 'text',
    status: 'normal',
    created_at: '2026-11-04T10:02:00Z',
  }

  let renderer!: ReactTestRenderer
  await act(async () => {
    renderer = create(<ChatWindow conversation={conv} currentUserId="user-alice" />)
  })

  // SSE 在历史请求返回前到达
  await act(async () => {
    renderer.update(
      <ChatWindow conversation={conv} currentUserId="user-alice" incomingMessage={live} />
    )
  })

  await act(async () => {
    resolveLoad({ messages: loaded, has_more: false })
    await loadPromise
  })

  const liveBubbles = renderer.root.findAll(
    (node) =>
      node.props['data-testid'] === 'streamdown' && node.props.children === 'live message'
  )
  expect(liveBubbles.length).toBe(1)
  expect(
    renderer.root.findAll((node) => node.props.id === 'im-msg-msg-loaded-2').length
  ).toBe(1)
})

test('ChatWindow discards a stale history response after switching conversations', async () => {
  const convA: ImConversation = {
    id: 'conv-stale-a',
    type: 'direct',
    is_pinned: false,
    is_muted: false,
    last_read_seq: 0,
    latest_seq: 0,
    unread_count: 0,
    peer: { id: 'user-bob', username: 'bob', full_name: 'Bob' },
    created_at: '2026-11-04T00:00:00Z',
    updated_at: '2026-11-04T00:00:00Z',
  }
  const convB: ImConversation = {
    ...convA,
    id: 'conv-stale-b',
    peer: { id: 'user-carol', username: 'carol', full_name: 'Carol' },
  }

  const { imApi } = await import('@/lib/api')
  type MessagePage = { messages: ImMessage[]; has_more: boolean }
  let resolveA!: (value: MessagePage) => void
  const pendingA = new Promise<MessagePage>((resolve) => {
    resolveA = resolve
  })
  const currentMessage: ImMessage = {
    id: 'msg-current-b',
    conversation_id: convB.id,
    seq: 1,
    content: 'current B message',
    msg_type: 'text',
    status: 'normal',
    created_at: '2026-11-04T11:00:00Z',
  }
  imApi.getMessages = mock(async (id: string) => {
    if (id === convA.id) return pendingA
    return { messages: [currentMessage], has_more: false }
  })

  let renderer!: ReactTestRenderer
  await act(async () => {
    renderer = create(<ChatWindow conversation={convA} currentUserId="user-alice" />)
  })

  await act(async () => {
    renderer.update(<ChatWindow conversation={convB} currentUserId="user-alice" />)
    await new Promise((resolve) => setTimeout(resolve, 0))
  })

  // 旧会话的请求此时才返回（带 has_more），应当被完全丢弃
  await act(async () => {
    resolveA({
      messages: [
        {
          id: 'msg-stale-a',
          conversation_id: convA.id,
          seq: 4,
          content: 'stale A message',
          msg_type: 'text',
          status: 'normal',
          created_at: '2026-11-04T10:00:00Z',
        },
      ],
      has_more: true,
    })
    await pendingA
  })

  expect(
    renderer.root.findAll((node) => node.props.children === 'stale A message').length
  ).toBe(0)
  expect(
    renderer.root.findAll(
      (node) =>
        node.props['data-testid'] === 'streamdown' &&
        node.props.children === 'current B message'
    ).length
  ).toBe(1)
  // 过期响应的 has_more 不得覆盖当前会话
  expect(JSON.stringify(renderer.toJSON())).not.toContain('loadEarlierMessages')
})

test('ConversationList highlights search matches and keeps the unread badge', () => {
  const convs: ImConversation[] = [
    {
      id: 'conv-bob',
      type: 'direct',
      is_pinned: false,
      is_muted: false,
      last_read_seq: 1,
      latest_seq: 5,
      unread_count: 4,
      last_message_content: 'hello there',
      last_message_at: '2026-11-04T12:00:00Z',
      peer: { id: 'user-bob', username: 'bobbity', full_name: 'Bob Builder' },
      created_at: '2026-11-04T10:00:00Z',
      updated_at: '2026-11-04T12:00:00Z',
    },
  ]
  // oxlint-disable-next-line typescript/no-redundant-type-constituents
  let selected: ImConversation | null = null
  let renderer!: ReactTestRenderer
  act(() => {
    renderer = create(
      <ConversationList
        conversations={convs}
        selectedId={null}
        onSelect={(conv) => {
          selected = conv
        }}
        onNewChat={() => {}}
        search="bob"
        onSearchChange={() => {}}
      />
    )
  })

  expect(JSON.stringify(renderer.toJSON())).toContain('"4"')
  expect(nodeText(renderer.root)).toContain('Bob')

  act(() => {
    renderer.root
      .findAll((node) => node.type === 'button' && node.props.onClick)
      .at(-1)!
      .props.onClick()
  })
  expect(selected?.id).toBe('conv-bob')
})

test('ConversationList shows the search-specific empty state', async () => {
  const { imApi } = await import('@/lib/api')
  imApi.searchMessages = mock(async () => [])
  let renderer!: ReactTestRenderer
  act(() => {
    renderer = create(
      <ConversationList
        conversations={[]}
        selectedId={null}
        onSelect={() => {}}
        onNewChat={() => {}}
        search="nothing-matches"
        onSearchChange={() => {}}
      />
    )
  })
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 300))
  })
  expect(
    renderer.root.findAll((node) => String(node.props.children) === 'noSearchResults').length
  ).toBe(1)
})

test('ConversationList renders message search results and selects them', async () => {
  const { imApi } = await import('@/lib/api')
  imApi.searchMessages = mock(async () => [
    {
      message_id: 'msg-found-1',
      conversation_id: 'conv-user',
      seq: 5,
      content: 'I found what you asked',
      msg_type: 'text',
      conversation_type: 'direct',
      created_at: '2026-11-04T12:00:00Z',
      peer: { id: 'user-bob', username: 'bob', full_name: 'Bob Builder' },
    },
  ])
  let picked: { conversation_id: string; seq: number } | null = null
  let renderer!: ReactTestRenderer
  act(() => {
    renderer = create(
      <ConversationList
        conversations={[]}
        selectedId={null}
        onSelect={() => {}}
        onSelectSearchResult={(result) => {
          picked = { conversation_id: result.conversation_id, seq: result.seq }
        }}
        onNewChat={() => {}}
        search="found"
        onSearchChange={() => {}}
      />
    )
  })

  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 300))
  })

  const resultButton = renderer.root
    .findAll((node) => node.type === 'button' && node.props.onClick)
    .find((node) => nodeText(node).includes('I found what you asked'))
  expect(resultButton).toBeDefined()
  act(() => {
    resultButton!.props.onClick()
  })
  expect(picked).toEqual({ conversation_id: 'conv-user', seq: 5 })
})

test('ChatWindow renders attachments without a filename caption and downloads files', async () => {
  const conv: ImConversation = {
    id: 'conv-files',
    type: 'direct',
    is_pinned: false,
    is_muted: false,
    last_read_seq: 2,
    latest_seq: 2,
    unread_count: 0,
    peer: { id: 'user-bob', username: 'bob', full_name: 'Bob' },
    created_at: '2026-11-04T00:00:00Z',
    updated_at: '2026-11-05T00:00:00Z',
  }
  // Dynamic imports resolve the modules mocked at the top of this test file.
  const { imApi } = await import('@/lib/api')
  imApi.getMessages = mock(async () => ({
    messages: [
      {
        id: 'msg-image',
        conversation_id: conv.id,
        seq: 1,
        msg_type: 'file',
        content: '',
        status: 'normal',
        created_at: '2026-11-05T09:00:00Z',
        attachment: {
          asset_id: 'asset-image',
          filename: 'photo.png',
          size: 2048,
          content_type: 'image/png',
          url: '/api/v1/upload/files/im/2026/11/photo.png',
        },
      },
      {
        id: 'msg-pdf',
        conversation_id: conv.id,
        seq: 2,
        msg_type: 'file',
        content: '',
        status: 'normal',
        created_at: '2026-11-05T09:01:00Z',
        attachment: {
          asset_id: 'asset-pdf',
          filename: 'report.pdf',
          size: 4096,
          content_type: 'application/pdf',
          url: '/api/v1/upload/files/im/2026/11/report.pdf',
        },
      },
    ],
    has_more: false,
  }))

  const { downloadAuthenticatedAsset } = await import('@/components/chat/authenticated-asset')
  const download = downloadAuthenticatedAsset as unknown as {
    mockClear: () => void
    mock: { calls: unknown[][] }
  }
  download.mockClear()

  let renderer!: ReactTestRenderer
  await act(async () => {
    renderer = create(<ChatWindow conversation={conv} currentUserId="user-alice" />)
    await new Promise((resolve) => setTimeout(resolve, 0))
  })

  const images = renderer.root.findAllByType('img')
  expect(images.length).toBe(1)
  expect(images[0].props.src).toBe('/blob-url')
  const caption = renderer.root.findAll((node) => node.props.children === 'photo.png')
  expect(caption.length).toBe(0)
  expect(renderer.root.findAll((node) => node.props.children === 'report.pdf').length).toBeGreaterThan(0)

  act(() => {
    renderer.root
      .findAll((node) => node.type === 'button' && node.props.title === 'download')
      .at(-1)!
      .props.onClick()
  })
  expect(download.mock.calls.at(-1)).toEqual([
    '/api/v1/upload/files/im/2026/11/report.pdf',
    'report.pdf',
  ])
})

test('MessageCenterContent loads conversations, applies live events and search jumps', async () => {
  const { imApi } = await import('@/lib/api')
  const systemConv: ImConversation = {
    id: 'conv-system',
    type: 'system',
    is_pinned: true,
    is_muted: false,
    last_read_seq: 3,
    latest_seq: 3,
    unread_count: 0,
    last_message_content: 'welcome',
    last_message_at: '2026-11-05T08:00:00Z',
    created_at: '2026-11-04T10:00:00Z',
    updated_at: '2026-11-05T08:00:00Z',
  }
  const directConv: ImConversation = {
    id: 'conv-direct-live',
    type: 'direct',
    is_pinned: false,
    is_muted: false,
    last_read_seq: 2,
    latest_seq: 4,
    unread_count: 2,
    last_message_content: 'older message',
    last_message_at: '2026-11-05T07:00:00Z',
    peer: { id: 'user-bob', username: 'bob', full_name: 'Bob' },
    created_at: '2026-11-04T10:00:00Z',
    updated_at: '2026-11-05T07:00:00Z',
  }

  imApi.listConversations = mock(async () => [systemConv, directConv])
  imApi.getMessages = mock(async () => ({ messages: [], has_more: false }))
  imApi.markRead = mock(async () => ({ cleared: 0 }))
  imApi.createDirectConversation = mock(async () => directConv)
  let handlers: {
    onNewMessage: (msg: Record<string, unknown>) => void
    onConversationRead: (data: { conversation_id: string; last_read_seq: number }) => void
    onReconnect: () => void
  } | null = null
  imApi.subscribeEvents = mock((next: typeof handlers) => {
    handlers = next
    return () => {}
  })

  let unreadUpdates = 0
  let renderer!: ReactTestRenderer
  await act(async () => {
    renderer = create(
      <MessageCenterContent
        currentUserId="user-alice"
        onUnreadUpdated={() => {
          unreadUpdates += 1
        }}
      />
    )
    await Promise.resolve()
    await Promise.resolve()
  })

  // 系统通知会话默认选中
  expect(nodeText(renderer.root)).toContain('Clouisle')
  expect(imApi.listConversations).toHaveBeenCalled()

  // The stream has no replay: reconnect reloads the current conversation.
  imApi.getMessages = mock(async () => ({
    messages: [{
      id: 'missed-on-disconnect', conversation_id: systemConv.id, seq: 4,
      content: 'missed while offline', msg_type: 'system_notice',
      created_at: '2026-11-05T08:20:00Z', status: 'normal',
    }],
    has_more: false,
  }))
  await act(async () => {
    handlers!.onReconnect()
    await Promise.resolve()
    await Promise.resolve()
  })
  expect(nodeText(renderer.root)).toContain('missed while offline')
  imApi.getMessages = mock(async () => ({ messages: [], has_more: false }))

  // 当前选中的系统通知会话：实时消息应直接出现在消息流里
  act(() => {
    handlers!.onNewMessage({
      id: 'system-live-1',
      conversation_id: systemConv.id,
      seq: 4,
      content: 'system live notice',
      msg_type: 'system_notice',
      created_at: '2026-11-05T08:30:00Z',
    })
  })
  expect(nodeText(renderer.root)).toContain('system live notice')
  act(() => {
    handlers!.onNewMessage({
      id: 'mention-live-1',
      conversation_id: systemConv.id,
      seq: 5,
      content: 'Someone mentioned you in a document',
      msg_type: 'system_notice',
      created_at: '2026-11-05T08:31:00Z',
      payload: {
        type: 'colsland.document_mention',
        link_url: 'https://attacker.example/redirect',
        data: {
          project_id: '11111111-1111-4111-8111-111111111111',
          document_id: '22222222-2222-4222-8222-222222222222',
          mention_id: '33333333-3333-4333-8333-333333333333',
        },
      },
    })
  })
  const mentionButton = renderer.root.findAll(
    node => node.type === 'button' && nodeText(node) === 'openMentionedDocument',
  ).at(-1)
  expect(mentionButton).toBeDefined()
  routerPush.mockClear()
  void act(() => mentionButton!.props.onClick())
  expect(routerPush).toHaveBeenLastCalledWith(
    '/colsland/projects/11111111-1111-4111-8111-111111111111/documents/22222222-2222-4222-8222-222222222222?mention=33333333-3333-4333-8333-333333333333',
  )
  act(() => {
    handlers!.onNewMessage({
      id: 'mention-live-invalid',
      conversation_id: systemConv.id,
      seq: 6,
      content: 'Malformed mention payload',
      msg_type: 'system_notice',
      created_at: '2026-11-05T08:32:00Z',
      payload: {
        type: 'colsland.document_mention',
        link_url: '/colsland/projects/attacker/documents/attacker',
        data: {
          project_id: '../attacker',
          document_id: '22222222-2222-4222-8222-222222222222',
          mention_id: '33333333-3333-4333-8333-333333333333',
        },
      },
    })
  })
  expect(
    renderer.root.findAll(node => node.type === 'button' && nodeText(node) === 'openMentionedDocument'),
  ).toHaveLength(1)
  expect(routerPush).toHaveBeenCalledTimes(1)


  // 非当前会话的实时消息：更新预览、未读数并触发回调
  act(() => {
    handlers!.onNewMessage({
      id: 'live-1',
      conversation_id: directConv.id,
      seq: 5,
      content: 'live text',
      msg_type: 'text',
      created_at: '2026-11-05T09:00:00Z',
    })
  })
  expect(nodeText(renderer.root)).toContain('live text')
  expect(unreadUpdates).toBeGreaterThan(0)

  // 已读事件按游标重算未读
  act(() => {
    handlers!.onConversationRead({ conversation_id: directConv.id, last_read_seq: 5 })
  })

  // 点击会话切换
  const directRow = renderer.root
    .findAll((node) => node.type === 'button' && /bob/i.test(nodeText(node)))
    .at(-1)
  act(() => {
    directRow!.props.onClick()
  })

  // 搜索结果：已在列表中 → 选中并跳到指定 seq
  const conversationList = renderer.root.findByType(ConversationList)
  act(() => {
    conversationList.props.onSelectSearchResult({
      message_id: 'msg-jump',
      conversation_id: directConv.id,
      seq: 3,
      content: 'found it',
      msg_type: 'text',
      conversation_type: 'direct',
      created_at: '2026-11-05T06:00:00Z',
    })
  })
  await act(async () => {
    await Promise.resolve()
  })
  expect(imApi.getMessages).toHaveBeenCalledWith(directConv.id, {
    around_seq: 3,
    limit: 40,
  })

  // 新建会话后刷新列表
  const newChat = renderer.root.findByType(NewChatDialog)
  await act(async () => {
    await newChat.props.onSelectUser('user-2')
  })
  expect(imApi.createDirectConversation).toHaveBeenCalledWith('user-2')
})

test('ChatWindow loads earlier history and removes a pending attachment', async () => {
  const conv: ImConversation = {
    id: 'conv-history',
    type: 'direct',
    is_pinned: false,
    is_muted: false,
    last_read_seq: 1,
    latest_seq: 2,
    unread_count: 0,
    peer: { id: 'user-bob', username: 'bob', full_name: 'Bob' },
    created_at: '2026-11-04T00:00:00Z',
    updated_at: '2026-11-05T00:00:00Z',
  }
  const { imApi } = await import('@/lib/api')
  const newer = {
    id: 'msg-newer',
    conversation_id: conv.id,
    seq: 2,
    content: 'newer',
    msg_type: 'text',
    status: 'normal',
    created_at: '2026-11-05T09:00:00Z',
  }
  const older = { ...newer, id: 'msg-older', seq: 1, content: 'older' }
  imApi.getMessages = mock(async (_id: string, params?: { before_seq?: number }) =>
    params?.before_seq
      ? { messages: [older], has_more: false }
      : { messages: [newer], has_more: true }
  )
  imApi.uploadAttachment = mock(async (_id: string, file: File) => ({
    asset_id: 'asset-chip',
    filename: file.name,
    size: 12,
    content_type: file.type,
    url: '/api/v1/upload/files/im/2026/11/chip.txt',
  }))

  let renderer!: ReactTestRenderer
  await act(async () => {
    renderer = create(<ChatWindow conversation={conv} currentUserId="user-alice" />)
    await new Promise((resolve) => setTimeout(resolve, 0))
  })

  const loadEarlier = renderer.root
    .findAll((node) => node.type === 'button')
    .find((node) => nodeText(node) === 'loadEarlierMessages')
  expect(loadEarlier).toBeDefined()
  await act(async () => {
    await loadEarlier!.props.onClick()
    await new Promise((resolve) => setTimeout(resolve, 0))
  })
  expect(imApi.getMessages).toHaveBeenCalledWith(conv.id, { before_seq: 2, limit: 30 })
  expect(nodeText(renderer.root)).toContain('older')

  const fileInput = renderer.root.findAll(
    (node) => node.type === 'input' && node.props.type === 'file'
  )[0]
  await act(async () => {
    fileInput.props.onChange({
      target: { files: [new File(['x'], 'chip.txt', { type: 'text/plain' })], value: '' },
    })
    await new Promise((resolve) => setTimeout(resolve, 0))
  })

  const remove = renderer.root
    .findAll((node) => node.type === 'button' && node.props.title === 'removeAttachment')
    .at(0)
  expect(remove).toBeDefined()
  act(() => {
    remove!.props.onClick()
  })
  expect(
    renderer.root.findAll(
      (node) => node.type === 'button' && node.props.title === 'removeAttachment'
    ).length
  ).toBe(0)
})

test('ChatWindow shows a toast when an attachment upload fails', async () => {
  const conv: ImConversation = {
    id: 'conv-upload-fail',
    type: 'direct',
    is_pinned: false,
    is_muted: false,
    last_read_seq: 0,
    latest_seq: 0,
    unread_count: 0,
    peer: { id: 'user-bob', username: 'bob', full_name: 'Bob' },
    created_at: '2026-11-04T00:00:00Z',
    updated_at: '2026-11-05T00:00:00Z',
  }
  const { imApi } = await import('@/lib/api')
  imApi.uploadAttachment = mock(async () => {
    throw new Error('upload down')
  })
  const { toast } = await import('sonner')

  let renderer!: ReactTestRenderer
  await act(async () => {
    renderer = create(<ChatWindow conversation={conv} currentUserId="user-alice" />)
    await new Promise((resolve) => setTimeout(resolve, 0))
  })
  const fileInput = renderer.root.findAll(
    (node) => node.type === 'input' && node.props.type === 'file'
  )[0]
  await act(async () => {
    fileInput.props.onChange({
      target: { files: [new File(['x'], 'broken.txt', { type: 'text/plain' })], value: '' },
    })
    await new Promise((resolve) => setTimeout(resolve, 0))
  })
  expect(toast.error).toHaveBeenCalledWith('uploadFailed')
})

test('NewChatDialog filters candidates and selects a user', async () => {
  const { imApi } = await import('@/lib/api')
  imApi.listContacts = mock(async () => [
    { id: 'user-bob', username: 'bob', full_name: 'Bob' },
    { id: 'user-charlie', username: 'charlie', full_name: 'Charlie' },
  ])
  const picked: string[] = []

  let renderer!: ReactTestRenderer
  await act(async () => {
    renderer = create(
      <NewChatDialog
        open
        onOpenChange={() => {}}
        onSelectUser={(userId) => picked.push(userId)}
      />
    )
    await new Promise((resolve) => setTimeout(resolve, 0))
  })

  const searchInput = renderer.root.findAll(
    (node) => node.type === 'input' && node.props.placeholder === 'searchCandidatesPlaceholder'
  )[0]
  act(() => {
    searchInput.props.onChange({
    target: { value: 'cha' },
    currentTarget: { value: 'cha' },
    nativeEvent: { defaultPrevented: false },
  })
  })
  const candidate = renderer.root
    .findAll((node) => node.type === 'button')
    .find((node) => nodeText(node).includes('Charlie'))
  expect(candidate).toBeDefined()
  act(() => {
    candidate!.props.onClick()
  })
  expect(picked).toEqual(['user-charlie'])
})

test.each(['local', 'external'])('ChatWindow refreshes a historical approval in place after a %s decision', async (origin) => {
  const { imApi } = await import('@/lib/api')
  const { ToolApprovalActions } = await import('@/components/tool-interactions/tool-approval-actions')
  const conv: ImConversation = {
    id: 'conv-approval',
    type: 'system',
    is_pinned: false,
    is_muted: false,
    last_read_seq: 2,
    latest_seq: 2,
    unread_count: 0,
    created_at: '2026-11-04T00:00:00Z',
    updated_at: '2026-11-04T00:00:00Z',
  }
  const newer: ImMessage = {
    id: 'newer', conversation_id: conv.id, seq: 2, content: 'Newer message',
    msg_type: 'text', status: 'normal', created_at: '2026-11-04T00:00:00Z',
  }
  const data = {
    tool_execution_id: 'exec-1', tool_approval_request_id: 'request-1', tool_name: 'calculate',
    approval_preview: { operation: 'calculate', parameters: { expression: '3+4' }, account_label: 'demo' },
  }
  const older: ImMessage = {
    ...newer, id: 'older', seq: 1, msg_type: 'card', content: 'Approval request',
    payload: { type: 'tool.approval_pending', data },
  }
  const resolved: ImMessage = {
    ...older, payload: { ...older.payload, data: { ...data, resolution: { status: 'approved' } } },
  }
  const getMessages = mock(async (_id: string, params?: { before_seq?: number; around_seq?: number }) => {
    if (params?.around_seq) return { messages: [resolved], has_more: false }
    if (params?.before_seq) return { messages: [older], has_more: false }
    return { messages: [newer], has_more: true }
  })
  imApi.getMessages = getMessages
  let renderer!: ReactTestRenderer
  await act(async () => {
    renderer = create(<ChatWindow conversation={conv} currentUserId="viewer" />)
  })
  const loadEarlier = renderer.root.findAllByType('button')
    .find((node) => nodeText(node) === 'loadEarlierMessages')!
  await act(async () => { await loadEarlier.props.onClick() })
  const card = renderer.root.findByType(ToolApprovalActions)
  expect(card.props.resolution).toBeUndefined()
  expect(card.props.requestId).toBe('request-1')
  expect(nodeText(renderer.root)).toContain('3+4')
  expect(nodeText(renderer.root)).toContain('demo')
  if (origin === 'local') {
    await act(async () => { await card.props.onResolved() })
  } else {
    // A live card is refreshed by the same timer even without a click.
    jest.useFakeTimers()
    try {
      await act(async () => { renderer.update(<ChatWindow key="poll" conversation={conv} currentUserId="viewer" />) })
      const loadButton = renderer.root.findAllByType('button')
        .find((node) => nodeText(node) === 'loadEarlierMessages')!
      await act(async () => { await loadButton.props.onClick() })
      await act(async () => { jest.advanceTimersByTime(10000) })
    } finally {
      jest.useRealTimers()
    }
  }
  expect(getMessages).toHaveBeenCalledWith(conv.id, { around_seq: 1, limit: 1 })
  expect(nodeText(renderer.root)).toContain('Newer message')
  expect(nodeText(renderer.root)).toContain('statuses.approved')
  act(() => renderer.unmount())
})

test('ChatWindow refreshes an approval card the moment SSE delivers it', async () => {
  const { imApi } = await import('@/lib/api')
  const { ToolApprovalActions } = await import('@/components/tool-interactions/tool-approval-actions')
  const conv: ImConversation = {
    id: 'conv-live-approval',
    type: 'system',
    is_pinned: false,
    is_muted: false,
    last_read_seq: 0,
    latest_seq: 0,
    unread_count: 0,
    created_at: '2026-12-02T00:00:00Z',
    updated_at: '2026-12-02T00:00:00Z',
  }
  // The pushed payload carries no projected preview, exactly like the bridge's.
  const pushed: ImMessage = {
    id: 'card-live',
    conversation_id: conv.id,
    seq: 1,
    content: 'Approval request',
    msg_type: 'card',
    status: 'normal',
    created_at: '2026-12-02T00:01:00Z',
    payload: {
      type: 'tool.approval_pending',
      data: { tool_execution_id: 'exec-live', tool_approval_request_id: 'req-live' },
    },
  }
  const projected: ImMessage = {
    ...pushed,
    payload: {
      type: 'tool.approval_pending',
      data: {
        tool_execution_id: 'exec-live',
        tool_approval_request_id: 'req-live',
        approval_preview: { operation: 'calculate', parameters: { x: 1 }, account_label: null },
      },
    },
  }
  const getMessages = mock(async (_id: string, params?: { around_seq?: number }) =>
    params?.around_seq
      ? { messages: [projected], has_more: false }
      : { messages: [], has_more: false }
  )
  imApi.getMessages = getMessages

  let renderer!: ReactTestRenderer
  await act(async () => {
    renderer = create(<ChatWindow conversation={conv} currentUserId="viewer" />)
  })
  expect(renderer.root.findAllByType(ToolApprovalActions)).toHaveLength(0)

  await act(async () => {
    renderer.update(
      <ChatWindow conversation={conv} currentUserId="viewer" incomingMessage={pushed} />
    )
  })

  // Fetched immediately on arrival rather than waiting out the ten-second poll.
  expect(getMessages).toHaveBeenCalledWith(conv.id, { around_seq: 1, limit: 1 })
  const actions = renderer.root.findAllByType(ToolApprovalActions)
  expect(actions).toHaveLength(1)
  expect(actions[0].props.requestId).toBe('req-live')
  expect(nodeText(renderer.root)).toContain('x')
  act(() => renderer.unmount())
})

test('ChatWindow disables the composer for a read-only direct conversation', async () => {
  const conv: ImConversation = {
    id: 'conv-readonly',
    type: 'direct',
    can_send: false,
    is_pinned: false,
    is_muted: false,
    last_read_seq: 1,
    latest_seq: 1,
    unread_count: 0,
    last_message_content: 'history',
    peer: { id: 'user-bob', username: 'bob', full_name: 'Bob' },
    created_at: '2026-11-04T00:00:00Z',
    updated_at: '2026-11-05T00:00:00Z',
  }
  let renderer!: ReactTestRenderer
  await act(async () => {
    renderer = create(<ChatWindow conversation={conv} currentUserId="user-alice" />)
    await Promise.resolve()
    await Promise.resolve()
  })

  expect(nodeText(renderer.root)).toContain('directChatReadOnly')
  expect(
    renderer.root.findAll((node) => node.type === 'textarea')
  ).toHaveLength(0)
})

test('ChatWindow renders team notifications as cards and switches teams', async () => {
  const conv: ImConversation = {
    id: 'conv-system',
    type: 'system',
    is_pinned: true,
    is_muted: false,
    last_read_seq: 0,
    latest_seq: 1,
    unread_count: 1,
    peer: null,
    created_at: '2026-12-18T00:00:00Z',
    updated_at: '2026-12-19T00:00:00Z',
  }
  // Dynamic import resolves the module mocked at the top of this test file.
  const { imApi } = await import('@/lib/api')
  imApi.getMessages = mock(async () => ({
    messages: [
      {
        id: 'msg-team-card',
        conversation_id: 'conv-system',
        seq: 1,
        content:
          '**[Research Team] 新成员加入**\n\n**长相思兮长相忆** 已加入团队，角色为 **member**。',
        msg_type: 'system_notice',
        payload: {
          type: 'team.member_added',
          title: '新成员加入',
          body: '**长相思兮长相忆** 已加入团队，角色为 **member**。',
          team_id: 'team-2',
          team_name: 'Research Team',
          data: {
            team_id: 'team-2',
            team_name: 'Research Team',
          },
          presentation: {
            kind: 'card',
            card_type: 'team_notice',
            version: 1,
          },
        },
        sender_id: null,
        status: 'normal',
        created_at: '2026-12-19T01:02:00Z',
      },
    ],
    has_more: false,
  }))
  teamContextValue.setCurrentTeam.mockClear()
  // Dynamic import resolves the mocked sonner module for this test.
  const { toast } = await import('sonner')
  toast.success.mockClear()

  let renderer!: ReactTestRenderer
  await act(async () => {
    renderer = create(
      <ChatWindow conversation={conv} currentUserId="user-alice" />
    )
    await new Promise((resolve) => setTimeout(resolve, 0))
  })

  const card = renderer.root.findByProps({
    'data-testid': 'im-team-notification',
  })
  expect(nodeText(card)).toContain('Research Team')
  expect(nodeText(card)).toContain('新成员加入')
  expect(nodeText(card)).toContain('长相思兮长相忆')

  const switchButton = renderer.root.findByProps({
    'data-testid': 'team-notice-switch',
  })
  act(() => {
    switchButton.props.onClick({ stopPropagation() {} })
  })
  expect(teamContextValue.setCurrentTeam).toHaveBeenCalledWith({
    id: 'team-2',
    name: 'Research Team',
  })
  expect(toast.success).toHaveBeenCalledTimes(1)

  act(() => renderer.unmount())
})
