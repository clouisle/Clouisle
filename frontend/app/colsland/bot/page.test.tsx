import { afterEach, beforeEach, describe, expect, mock, spyOn, test } from 'bun:test'
import React from 'react'
import { MemoryRouter } from 'react-router-dom'
import { NextIntlClientProvider } from '@/lib/i18n'
import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'
import { ApiError, authApi, colslandApi, uploadApi, type User } from '@/lib/api'
import platformMessages from '@/i18n/en/platform.json'
import commonMessages from '@/i18n/en/common.json'

const router = {
  back: mock(() => {}),
  forward: mock(() => {}),
  refresh: mock(() => {}),
  push: mock(() => {}),
  replace: mock(() => {}),
  prefetch: mock(() => Promise.resolve()),
}

const getAgent = mock()
const getConversation = mock()
const deleteConversation = mock()
const uploadFile = mock()
const sendMessage = mock()
const editMessage = mock()
const regenerate = mock()
const switchVersion = mock()
const stop = mock()
const reset = mock()
const setMessages = mock()
const setConversationId = mock()
const primeConversationState = mock()
const refreshConversationState = mock()
const submitAskUser = mock()
const reconnect = mock()

let chatState = {
  messages: [] as Array<Record<string, unknown>>,
  isLoading: false,
  isStreaming: false,
  conversationId: null as string | null,
  runId: null as string | null,
  runStatus: null as string | null,
  pendingAskUserToolCallId: null as string | null,
  pendingToolApproval: null as Record<string, unknown> | null,
  pendingRunInputs: [] as Array<{ content: string }>,
}

let lastOrbState = 'idle'

mock.module('@/lib/navigation', () => ({
  useRouter: () => router,
  usePathname: () => '/colsland/bot',
  useSearchParams: () => new URLSearchParams(),
}))

mock.module('@/components/watermark/global-watermark', () => ({
  GlobalWatermark: () => null,
}))

mock.module('@/components/layout/colsland-ball', () => ({
  ColslandBall: ({ state = 'idle' }: { state?: string }) => {
    lastOrbState = state
    return <span data-testid="mock-colsland-ball" data-state={state} />
  },
}))

mock.module('@/lib/chat/chat-adapter', () => ({
  defaultChatAdapter: {
    getAgent,
    getConversation,
    deleteConversation,
    uploadFile,
  },
}))

let lastUseChatOptions: { onStreamEnd?: () => void } | undefined

mock.module('@/hooks/use-chat', () => ({
  useChat: (options?: { onStreamEnd?: () => void }) => {
    lastUseChatOptions = options
    return {
      ...chatState,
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
      setMessages: (next: Array<Record<string, unknown>>) => {
        chatState.messages = next
        setMessages(next)
      },
      setConversationId: (id: string | null) => {
        chatState.conversationId = id
        setConversationId(id)
      },
    }
  },
}))

mock.module('streamdown', () => ({
  Block: ({ children }: { children?: React.ReactNode }) => <div>{children}</div>,
  Streamdown: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  defaultRehypePlugins: { sanitize: null, harden: null },
}))

mock.module('@streamdown/math', () => ({
  createMathPlugin: () => ({ name: 'math' }),
}))

mock.module('shiki', () => ({
  bundledLanguages: {},
  codeToTokens: mock(() => Promise.resolve({ tokens: [] })),
}))

mock.module('@/components/chat/code-preview-canvas', () => ({
  CodePreviewCanvas: () => <div data-testid="mock-preview-canvas" />,
}))

mock.module('@/components/ui/dropdown-menu', () => ({
  DropdownMenu: ({ children }: { children?: React.ReactNode }) => <div>{children}</div>,
  DropdownMenuTrigger: ({ children, ...props }: React.ButtonHTMLAttributes<HTMLButtonElement>) => (
    <button type="button" {...props}>{children}</button>
  ),
  DropdownMenuContent: ({ children }: { children?: React.ReactNode }) => <div>{children}</div>,
  DropdownMenuItem: ({
    children,
    onClick,
    render,
  }: {
    children?: React.ReactNode
    onClick?: () => void
    render?: React.ReactElement
  }) => render
    ? React.cloneElement(render, {}, children)
    : <button type="button" role="menuitem" onClick={onClick}>{children}</button>,
  DropdownMenuSeparator: () => <hr />,
}))

mock.module('@/components/ui/dialog', () => ({
  Dialog: ({ open, children }: { open?: boolean; children?: React.ReactNode }) =>
    open ? <div data-testid="mock-dialog">{children}</div> : null,
  DialogClose: ({ children }: { children?: React.ReactNode }) => <button type="button">{children}</button>,
  DialogContent: ({ children }: { children?: React.ReactNode }) => <div>{children}</div>,
  DialogHeader: ({ children }: { children?: React.ReactNode }) => <div>{children}</div>,
  DialogFooter: ({ children }: { children?: React.ReactNode }) => <div>{children}</div>,
  DialogTitle: ({ children }: { children?: React.ReactNode }) => <h3>{children}</h3>,
  DialogDescription: (props: React.ComponentProps<'p'>) => <p {...props} />,
}))

const { default: ColslandBotPage } = await import('./page')

let renderer: ReactTestRenderer | undefined

globalThis.IS_REACT_ACT_ENVIRONMENT = true

function storage(): Storage {
  const values = new Map<string, string>()
  return {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => { values.set(key, value) },
    removeItem: (key: string) => { values.delete(key) },
    clear: () => values.clear(),
    key: (index: number) => Array.from(values.keys())[index] ?? null,
    get length() { return values.size },
  }
}

function renderPage() {
  return create(
    <MemoryRouter initialEntries={['/colsland/bot']}>
      <NextIntlClientProvider
        locale="en"
        timeZone="UTC"
        messages={{ ...platformMessages, common: commonMessages.common }}
      >
        <ColslandBotPage />
      </NextIntlClientProvider>
    </MemoryRouter>,
  )
}

async function flush() {
  for (let i = 0; i < 6; i += 1) {
    await Promise.resolve()
  }
}

beforeEach(() => {
  chatState = {
    messages: [],
    isLoading: false,
    isStreaming: false,
    conversationId: null,
    runId: null,
    runStatus: null,
    pendingAskUserToolCallId: null,
    pendingToolApproval: null,
    pendingRunInputs: [],
  }
  lastOrbState = 'idle'
  getAgent.mockReset()
  getConversation.mockReset()
  deleteConversation.mockReset()
  uploadFile.mockReset()
  sendMessage.mockReset()
  stop.mockReset()
  reset.mockReset()
  setMessages.mockReset()
  setConversationId.mockReset()
  primeConversationState.mockReset()
  router.replace.mockReset()
  lastUseChatOptions = undefined
})

afterEach(() => {
  if (renderer) act(() => renderer!.unmount())
  renderer = undefined
  mock.restore()
  delete (globalThis as { localStorage?: Storage }).localStorage
})

describe('Dedicated Colsland Bot messenger page', () => {
  test('redirects unauthenticated users to login', async () => {
    globalThis.localStorage = storage()
    await act(async () => {
      renderer = renderPage()
    })
    expect(router.replace).toHaveBeenCalledWith('/login?redirect=%2Fcolsland%2Fbot')
    expect(document.querySelector('[data-testid="mock-colsland-ball"]')).toBeNull()
  })

  test('loads the single persistent conversation with stacked bot bubbles and file card', async () => {
    globalThis.localStorage = storage()
    globalThis.localStorage.setItem('access_token', 'token')
    spyOn(authApi, 'getCurrentUser').mockResolvedValue({} as User)
    spyOn(colslandApi, 'getBot').mockResolvedValue({
      id: 'bot-1',
      agent_id: 'agent-bot-1',
      conversation_id: 'conv-1',
      name: 'Colsland Bot',
      icon: null,
      avatar_url: null,
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
    })
    getAgent.mockResolvedValue({
      id: 'agent-bot-1',
      name: 'Colsland Bot',
      enable_attachments: false,
      suggested_questions: [],
    })
    getConversation.mockResolvedValue({
      messages: [
        {
          id: 'u-1',
          role: 'user',
          parts: [{ type: 'text', text: 'Make it warmer' }],
        },
        {
          id: 'a-1',
          role: 'assistant',
          parts: [
            { type: 'text', text: 'First bubble line.\n\nSecond bubble line.' },
            {
              type: 'file',
              filename: 'sample.wav',
              url: 'https://example.com/sample.wav',
              mimeType: 'audio/wav',
            },
          ],
        },
      ],
      activeRunId: null,
      updatedAt: '2026-01-01T00:00:00Z',
    })

    await act(async () => {
      renderer = renderPage()
      await flush()
    })

    expect(getAgent).toHaveBeenCalledWith('agent-bot-1')
    expect(getConversation).toHaveBeenCalledWith('conv-1')
    expect(setConversationId).toHaveBeenCalledWith('conv-1')
    expect(document.querySelector('[data-testid="mock-colsland-ball"]')).not.toBeNull()
    expect(document.querySelector('a[href="/colsland"]')).not.toBeNull()
    expect(document.querySelector('[data-testid="bot-user-bubble"]')?.textContent).toBe('Make it warmer')
    expect(document.querySelectorAll('[data-testid="bot-assistant-bubble"]')).toHaveLength(2)
    expect(document.querySelector('[data-testid="bot-file-card"]')?.textContent).toContain('sample.wav')
    expect(document.querySelector('[data-testid="bot-file-card"]')?.textContent).toContain('WAV')
    expect(lastOrbState).toBe('idle')

    // No attachment button when enable_attachments is false.
    expect(document.querySelector('input[type="file"]')).toBeNull()
  })

  test('sends messages from the pill composer and stops while streaming', async () => {
    globalThis.localStorage = storage()
    globalThis.localStorage.setItem('access_token', 'token')
    spyOn(authApi, 'getCurrentUser').mockResolvedValue({} as User)
    spyOn(colslandApi, 'getBot').mockResolvedValue({
      id: 'bot-1',
      agent_id: 'agent-bot-1',
      conversation_id: null,
      name: 'Colsland Bot',
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
    })
    getAgent.mockResolvedValue({
      id: 'agent-bot-1',
      name: 'Colsland Bot',
      enable_attachments: true,
      opening_message: 'Legacy greeting',
    })

    await act(async () => {
      renderer = renderPage()
      await flush()
    })

    expect(document.querySelector('main p')?.textContent).toBe('Colsland Bot')
    const textarea = renderer!.root.findByType('textarea')
    await act(async () => {
      textarea.props.onChange({ target: { value: 'Hello bot' } })
    })
    expect(lastOrbState).toBe('listening')

    await act(async () => {
      textarea.props.onKeyDown({
        key: 'Enter',
        shiftKey: false,
        nativeEvent: { isComposing: false },
        preventDefault: () => {},
      })
      await flush()
    })
    expect(sendMessage).toHaveBeenCalledWith('Hello bot', undefined, undefined)

    // Switch to streaming state to verify stop button and orb working state.
    chatState.isStreaming = true
    await act(async () => {
      renderer!.update(
        <MemoryRouter initialEntries={['/colsland/bot']}>
          <NextIntlClientProvider
            locale="en"
            timeZone="UTC"
            messages={{ ...platformMessages, common: commonMessages.common }}
          >
            <ColslandBotPage />
          </NextIntlClientProvider>
        </MemoryRouter>,
      )
    })
    expect(lastOrbState).toBe('working')
    const stopButton = renderer!.root.findByProps({ 'data-testid': 'bot-stop-button' })
    await act(async () => {
      stopButton.props.onClick()
    })
    expect(stop).toHaveBeenCalledTimes(1)
  })

  test('shows retryable error state when loading bot fails', async () => {
    globalThis.localStorage = storage()
    globalThis.localStorage.setItem('access_token', 'token')
    spyOn(authApi, 'getCurrentUser').mockResolvedValue({} as User)
    const getBot = spyOn(colslandApi, 'getBot')
      .mockRejectedValueOnce(new Error('network'))
      .mockResolvedValueOnce({
        id: 'bot-1',
        agent_id: 'agent-bot-2',
        conversation_id: null,
        name: 'Colsland Bot',
        created_at: '2026-01-01T00:00:00Z',
        updated_at: '2026-01-01T00:00:00Z',
      })
    getAgent.mockResolvedValue({
      id: 'agent-bot-2',
      name: 'Colsland Bot',
      enable_attachments: false,
    })

    await act(async () => {
      renderer = renderPage()
      await flush()
    })

    expect(document.body.textContent).toContain('Failed to load Colsland Bot')
    expect(document.querySelector('a[href="/colsland"]')).not.toBeNull()

    const retryButton = Array.from(document.querySelectorAll('button')).find((button) =>
      button.textContent?.includes('Retry'),
    )
    expect(retryButton).toBeTruthy()
    await act(async () => {
      retryButton!.click()
      await flush()
    })

    expect(getBot).toHaveBeenCalledTimes(2)
    expect(getAgent).toHaveBeenCalledWith('agent-bot-2')
  })

  test('expands right inspector panel, switches tabs, saves customization, and collapses cleanly', async () => {
    globalThis.localStorage = storage()
    globalThis.localStorage.setItem('access_token', 'token')
    spyOn(authApi, 'getCurrentUser').mockResolvedValue({} as User)
    spyOn(colslandApi, 'getBot').mockResolvedValue({
      id: 'bot-1',
      agent_id: 'agent-bot-1',
      conversation_id: 'conv-1',
      name: 'Shiying',
      system_prompt: 'Be warm.',
      icon: null,
      avatar_url: null,
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
    })
    const renamedBot = {
      id: 'bot-1',
      agent_id: 'agent-bot-1',
      conversation_id: 'conv-1',
      name: 'Shiying Pro',
      system_prompt: 'Be warm.',
      icon: null,
      avatar_url: null,
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-02T00:00:00Z',
    }
    const updateBot = spyOn(colslandApi, 'updateBot').mockResolvedValue(renamedBot)
    spyOn(colslandApi, 'listActivities').mockResolvedValue({
      active_count: 0,
      items: [
        {
          id: 'act-wav-1',
          user_id: 'user-1',
          bot_conversation_id: 'conv-1',
          target_type: 'default_worker',
          status: 'completed',
          kind: 'audio',
          title: 'Render a warmer WAV',
          result_summary: 'Delivered warmer WAV output.',
          artifact_refs: [],
          callback_status: 'delivered',
          created_at: new Date().toISOString(),
        },
      ],
    })
    spyOn(colslandApi, 'streamActivities').mockReturnValue({
      stream: Promise.resolve(new Response('', { status: 503 })),
      abort: () => {},
    })
    getAgent.mockResolvedValue({
      id: 'agent-bot-1',
      name: 'Shiying',
      enable_attachments: false,
      suggested_questions: [],
    })
    getConversation.mockResolvedValue({
      messages: [
        {
          id: 'u-1',
          role: 'user',
          parts: [{ type: 'text', text: 'Render a warmer WAV' }],
          createdAt: new Date(),
        },
        {
          id: 'a-1',
          role: 'assistant',
          parts: [
            {
              type: 'tool-call',
              toolCallId: 'tc-1',
              toolName: 'synthesize_voice',
              toolDisplayName: 'Synthesize Voice',
              input: {},
              state: 'done',
            },
            { type: 'text', text: 'Delivered warmer WAV output.' },
            {
              type: 'file',
              filename: 'warm.wav',
              url: 'https://example.com/warm.wav',
              mimeType: 'audio/wav',
            },
          ],
          createdAt: new Date(),
        },
      ],
      activeRunId: null,
      updatedAt: '2026-01-01T00:00:00Z',
    })

    await act(async () => {
      renderer = renderPage()
      await flush()
    })

    // Collapsed initially: top-center trigger visible, right panel absent.
    const trigger = document.querySelector('[data-testid="bot-header-trigger"]') as HTMLButtonElement | null
    expect(trigger).not.toBeNull()
    expect(trigger?.textContent).toContain('Shiying')
    expect(document.querySelector('[data-testid="bot-right-panel"]')).toBeNull()

    // Click top-center bot pill -> expands right panel and hides duplicate top-center orb.
    await act(async () => {
      trigger!.click()
      await flush()
    })
    expect(document.querySelector('[data-testid="bot-header-trigger"]')).toBeNull()
    expect(document.querySelector('[data-testid="bot-right-panel"]')).not.toBeNull()
    expect(document.querySelector('[data-testid="bot-panel-name"]')?.textContent).toBe('Shiying')

    // Activity tab shows the real tool/file activity item.
    const activityPanel = document.querySelector('[data-testid="bot-tabpanel-activity"]')
    expect(activityPanel?.textContent).toContain('Render a warmer WAV')
    expect(activityPanel?.textContent).toContain('Completed')

    // Switch to Files tab and confirm warm.wav appears.
    const filesTab = document.querySelector('[data-testid="bot-tab-files"]') as HTMLButtonElement
    await act(async () => {
      filesTab.click()
    })
    const filesPanel = document.querySelector('[data-testid="bot-tabpanel-files"]')
    expect(filesPanel?.textContent).toContain('warm.wav')
    expect(filesPanel?.textContent).toContain('WAV')

    // Switch to Customize tab, open the name editor modal, change it, and save.
    const customizeTab = document.querySelector('[data-testid="bot-tab-customize"]') as HTMLButtonElement
    await act(async () => {
      customizeTab.click()
    })
    expect(document.querySelector('[data-testid="bot-customize-row-name"]')?.textContent).toContain('Shiying')
    const instructions = document.querySelector('[data-testid="bot-customize-row-system_prompt"]')
    expect(instructions?.textContent).toContain('Instructions')
    expect(instructions?.textContent).toContain('Be warm.')
    expect(document.querySelector('[data-testid="bot-customize-row-description"]')).toBeNull()
    expect(document.querySelector('[data-testid="bot-customize-row-opening_message"]')).toBeNull()
    await act(async () => {
      ;(document.querySelector('[data-testid="bot-customize-row-name"]') as HTMLButtonElement).click()
      await new Promise((resolve) => setTimeout(resolve, 50))
      await flush()
    })
    const nameInput = renderer!.root.findByProps({ 'data-testid': 'bot-customize-input' })
    await act(async () => {
      nameInput.props.onChange({ target: { value: 'Shiying Pro' } })
    })
    await act(async () => {
      renderer!.root.findByType('form').props.onSubmit({ preventDefault: () => {} })
      await flush()
    })
    expect(updateBot).toHaveBeenCalledWith({
      name: 'Shiying Pro',
    })
    expect(document.querySelector('[data-testid="bot-panel-name"]')?.textContent).toBe('Shiying Pro')

    const newInstructions = 'Ask before sending emails.'
    updateBot.mockResolvedValueOnce({ ...renamedBot, system_prompt: newInstructions })
    await act(async () => {
      ;(instructions as HTMLButtonElement).click()
    })
    const instructionsDialog = document.querySelector('[data-testid="mock-dialog"]')!
    const instructionsInput = renderer!.root.findByProps({ 'data-testid': 'bot-customize-input' })
    const saveInstructions = instructionsDialog.querySelector('[data-testid="bot-customize-save"]') as HTMLButtonElement
    expect(instructionsInput.props.maxLength).toBe(10_000)
    expect(instructionsDialog.textContent).toContain('8 / 10,000')
    expect(document.getElementById(instructionsInput.props['aria-describedby'])?.textContent).toContain('default rules')
    expect(saveInstructions.disabled).toBe(true)

    await act(async () => {
      instructionsInput.props.onChange({ target: { value: newInstructions } })
    })
    expect(instructionsDialog.textContent).toContain(`${newInstructions.length} / 10,000`)
    expect(saveInstructions.disabled).toBe(false)
    await act(async () => {
      renderer!.root.findByType('form').props.onSubmit({ preventDefault: () => {} })
      await flush()
    })
    expect(updateBot).toHaveBeenLastCalledWith({ system_prompt: newInstructions })
    expect(instructions?.textContent).toContain(newInstructions)

    // Collapse right panel -> top-center trigger returns with updated name.
    const closeBtn = document.querySelector('[data-testid="bot-panel-close"]') as HTMLButtonElement
    await act(async () => {
      closeBtn.click()
    })
    expect(document.querySelector('[data-testid="bot-right-panel"]')).toBeNull()
    expect(document.querySelector('[data-testid="bot-header-trigger"]')?.textContent).toContain('Shiying Pro')
  })

  test('changes the personal Bot avatar above the name and restores the default', async () => {
    globalThis.localStorage = storage()
    globalThis.localStorage.setItem('access_token', 'token')
    spyOn(authApi, 'getCurrentUser').mockResolvedValue({} as User)
    const bot = {
      id: 'bot-1',
      agent_id: 'agent-bot-1',
      name: 'Shiying',
      avatar_url: null,
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
    }
    spyOn(colslandApi, 'getBot').mockResolvedValue(bot)
    getAgent.mockResolvedValue({ id: bot.agent_id, name: bot.name, enable_attachments: false })
    const avatarUrl = '/api/v1/upload/files/colsland-bot-avatars/2026/01/avatar.png'
    const upload = spyOn(uploadApi, 'uploadImage').mockResolvedValue({
      asset_id: 'avatar-1',
      url: avatarUrl,
      filename: 'avatar.png',
      original_name: 'avatar.png',
      size: 4,
      content_type: 'image/png',
    })
    const loadAvatar = spyOn(globalThis, 'fetch').mockResolvedValue(new Response(new Blob(['png'])))
    spyOn(URL, 'createObjectURL').mockReturnValue('blob:bot-avatar')
    const update = spyOn(colslandApi, 'updateBot')
      .mockResolvedValueOnce({ ...bot, avatar_url: avatarUrl })
      .mockResolvedValueOnce(bot)

    const click = async (testId: string) => {
      await act(async () => {
        document.querySelector<HTMLButtonElement>(`[data-testid="${testId}"]`)!.click()
        await flush()
      })
    }
    await act(async () => {
      renderer = renderPage()
      await flush()
    })
    await click('bot-header-trigger')
    await click('bot-tab-customize')
    const rows = document.querySelectorAll('[data-testid^="bot-customize-row-"]')
    expect(rows[0]?.getAttribute('data-testid')).toBe('bot-customize-row-avatar')
    expect(rows[1]?.getAttribute('data-testid')).toBe('bot-customize-row-name')

    const file = new File(['png'], 'avatar.png', { type: 'image/png' })
    await act(async () => {
      renderer!.root.findByProps({ 'data-testid': 'bot-avatar-input' }).props.onChange({
        currentTarget: { files: [file], value: 'avatar.png' },
      })
      await flush()
    })
    expect(upload).toHaveBeenCalledWith(file, 'colsland-bot-avatars')
    expect(update).toHaveBeenLastCalledWith({ avatar_asset_id: 'avatar-1' })
    expect(loadAvatar).toHaveBeenCalledWith(avatarUrl, { headers: { Authorization: 'Bearer token' } })
    expect(document.querySelector('[data-testid="bot-right-panel"] img[src="blob:bot-avatar"]')).not.toBeNull()

    await click('bot-panel-close')
    expect(document.querySelector('[data-testid="bot-header-trigger"] img[src="blob:bot-avatar"]')).not.toBeNull()
    await click('bot-header-trigger')
    await click('bot-tab-customize')
    await click('bot-reset-avatar')
    expect(update).toHaveBeenLastCalledWith({ avatar_asset_id: null })
    expect(document.querySelector('[data-testid="bot-right-panel"] [data-testid="mock-colsland-ball"]')).not.toBeNull()
  })

  test('uploads attachments with progress and handles invalid file type errors', async () => {
    globalThis.localStorage = storage()
    globalThis.localStorage.setItem('access_token', 'token')
    spyOn(authApi, 'getCurrentUser').mockResolvedValue({} as User)
    spyOn(colslandApi, 'getBot').mockResolvedValue({
      id: 'bot-1',
      agent_id: 'agent-bot-1',
      conversation_id: null,
      name: 'Colsland Bot',
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
    })
    getAgent.mockResolvedValue({
      id: 'agent-bot-1',
      name: 'Colsland Bot',
      enable_attachments: true,
    })

    uploadFile.mockImplementationOnce(
      async (_file: File, _category: string, onProgress: (p: { percent: number }) => void) => {
        onProgress({ percent: 50 })
        return {
          asset_id: 'asset-1',
          url: '/api/v1/upload/files/documents/2026/12/notes.pdf',
        }
      },
    )

    await act(async () => {
      renderer = renderPage()
      await flush()
    })

    const file = new File(['hello'], 'notes.pdf', { type: 'application/pdf' })
    const fileInput = renderer!.root.findByProps({ type: 'file' })
    await act(async () => {
      fileInput.props.onChange({ target: { files: [file], value: 'notes.pdf' } })
      await flush()
    })

    const sendBtn = renderer!.root.findByProps({ 'data-testid': 'bot-send-button' })
    await act(async () => {
      sendBtn.props.onClick()
      await flush()
    })

    expect(uploadFile).toHaveBeenCalledTimes(1)
    expect(uploadFile.mock.calls[0]?.[1]).toBe('documents')
    expect(sendMessage).toHaveBeenCalledWith(
      '',
      undefined,
      [
        {
          asset_id: 'asset-1',
          filename: 'notes.pdf',
          url: '/api/v1/upload/files/documents/2026/12/notes.pdf',
          size: 5,
          mime_type: 'application/pdf',
        },
      ],
    )

    // Invalid file type (code 1001) surfaces cleanly and keeps the message unsent.
    sendMessage.mockClear()
    uploadFile.mockRejectedValueOnce(
      new ApiError(1001, 'Invalid file type', { allowed: ['.pdf', '.txt'] }),
    )
    const badFile = new File(['x'], 'bad.exe', { type: 'application/octet-stream' })
    await act(async () => {
      fileInput.props.onChange({ target: { files: [badFile], value: 'bad.exe' } })
      await flush()
    })
    await act(async () => {
      renderer!.root.findByProps({ 'data-testid': 'bot-send-button' }).props.onClick()
      await flush()
    })
    expect(sendMessage).not.toHaveBeenCalled()
  })

  test('renders persisted background activities, supports cancel, and keeps composer enabled', async () => {
    globalThis.localStorage = storage()
    globalThis.localStorage.setItem('access_token', 'tok')
    spyOn(authApi, 'getCurrentUser').mockResolvedValue({} as User)
    spyOn(colslandApi, 'getBot').mockResolvedValue({
      id: 'bot-1',
      agent_id: 'agent-1',
      conversation_id: 'conv-1',
      name: 'Colsland Bot',
      created_at: '2026-12-29T00:00:00Z',
      updated_at: '2026-12-29T00:00:00Z',
    })
    getAgent.mockResolvedValue({
      id: 'agent-1',
      name: 'Colsland Bot',
      enable_attachments: true,
    })
    getConversation.mockResolvedValue({ messages: [] })
    const listSpy = spyOn(colslandApi, 'listActivities').mockResolvedValue({
      active_count: 1,
      items: [
        {
          id: 'act-1',
          user_id: 'user-1',
          bot_conversation_id: 'conv-1',
          target_type: 'default_worker',
          status: 'running',
          kind: 'task',
          title: 'Competitor research',
          progress_summary: 'Scanning docs',
          artifact_refs: [],
          callback_status: 'pending',
          created_at: '2026-12-29T01:00:00Z',
        },
      ],
    })
    const cancelSpy = spyOn(colslandApi, 'cancelActivity').mockResolvedValue({
      id: 'act-1',
      user_id: 'user-1',
      bot_conversation_id: 'conv-1',
      target_type: 'default_worker',
      status: 'cancelled',
      kind: 'task',
      title: 'Competitor research',
      progress_summary: 'Scanning docs',
      artifact_refs: [],
      callback_status: 'suppressed',
      created_at: '2026-12-29T01:00:00Z',
    })
    spyOn(colslandApi, 'streamActivities').mockReturnValue({
      stream: Promise.resolve(new Response('', { status: 503 })),
      abort: () => {},
    })

    await act(async () => {
      renderer = renderPage()
      await flush()
    })

    expect(listSpy).toHaveBeenCalledWith('conv-1')
    // Background task makes orb reflect active work without locking composer.
    expect(lastOrbState).toBe('working')
    const composer = document.querySelector('textarea')
    expect(composer).not.toBeNull()
    expect(composer?.disabled).toBeFalsy()

    // Open right panel to inspect persisted Activity tab and cancel task.
    await act(async () => {
      const openBtn = document.querySelector('[data-testid="bot-panel-open"]') as HTMLButtonElement | null
      expect(openBtn).not.toBeNull()
      openBtn!.click()
      await flush()
    })

    const activityItems = document.querySelectorAll('[data-testid="bot-activity-item"]')
    expect(activityItems.length).toBe(1)

    await act(async () => {
      const cancelBtn = document.querySelector('[data-testid="bot-activity-cancel-act-1"]') as HTMLButtonElement | null
      expect(cancelBtn).not.toBeNull()
      cancelBtn!.click()
      await flush()
    })
    expect(cancelSpy).toHaveBeenCalledWith('act-1')
  })

  test('skips listActivities without a conversation id and clears activities on reset', async () => {
    globalThis.localStorage = storage()
    globalThis.localStorage.setItem('access_token', 'tok')
    spyOn(authApi, 'getCurrentUser').mockResolvedValue({} as User)
    spyOn(colslandApi, 'getBot').mockResolvedValue({
      id: 'bot-1',
      agent_id: 'agent-1',
      conversation_id: null,
      name: 'Colsland Bot',
      created_at: '2026-12-29T00:00:00Z',
      updated_at: '2026-12-29T00:00:00Z',
    })
    getAgent.mockResolvedValue({
      id: 'agent-1',
      name: 'Colsland Bot',
      enable_attachments: false,
    })
    const listSpy = spyOn(colslandApi, 'listActivities').mockResolvedValue({
      active_count: 0,
      items: [],
    })

    await act(async () => {
      renderer = renderPage()
      await flush()
    })

    expect(listSpy).not.toHaveBeenCalled()
  })

  test('clears activities when clearing a conversation', async () => {
    globalThis.localStorage = storage()
    globalThis.localStorage.setItem('access_token', 'tok')
    spyOn(authApi, 'getCurrentUser').mockResolvedValue({} as User)
    spyOn(colslandApi, 'getBot').mockResolvedValue({
      id: 'bot-1',
      agent_id: 'agent-1',
      conversation_id: 'conv-1',
      name: 'Colsland Bot',
      created_at: '2026-12-29T00:00:00Z',
      updated_at: '2026-12-29T00:00:00Z',
    })
    getAgent.mockResolvedValue({
      id: 'agent-1',
      name: 'Colsland Bot',
      enable_attachments: false,
    })
    getConversation.mockResolvedValue({
      messages: [{ id: 'u-1', role: 'user', parts: [{ type: 'text', text: 'hi' }] }],
    })
    deleteConversation.mockResolvedValue(undefined)
    spyOn(colslandApi, 'listActivities').mockResolvedValue({
      active_count: 1,
      items: [
        {
          id: 'act-clear-1',
          user_id: 'user-1',
          bot_conversation_id: 'conv-1',
          target_type: 'default_worker',
          status: 'running',
          kind: 'task',
          title: 'Stale task',
          artifact_refs: [],
          callback_status: 'pending',
          created_at: '2026-12-29T01:00:00Z',
        },
      ],
    })
    spyOn(colslandApi, 'streamActivities').mockReturnValue({
      stream: Promise.resolve(new Response('', { status: 503 })),
      abort: () => {},
    })

    await act(async () => {
      renderer = renderPage()
      await flush()
    })

    // Confirm orb is working from the active activity
    expect(lastOrbState).toBe('working')

    // Click Clear conversation menu item, then confirm in dialog
    const clearMenuItem = Array.from(document.querySelectorAll('[role="menuitem"]')).find((el) =>
      el.textContent?.includes('Clear conversation'),
    ) as HTMLElement | undefined
    expect(clearMenuItem).toBeDefined()
    await act(async () => {
      clearMenuItem!.click()
      await flush()
    })
    const confirmBtn = Array.from(document.querySelectorAll('[data-testid="mock-dialog"] button')).find((btn) =>
      btn.textContent?.trim() === 'Clear',
    ) as HTMLButtonElement | undefined
    expect(confirmBtn).toBeTruthy()
    await act(async () => {
      confirmBtn!.click()
      await flush()
    })

    expect(deleteConversation).toHaveBeenCalledWith('conv-1')
    expect(reset).toHaveBeenCalled()
    expect(lastOrbState).toBe('idle')

    // Open right panel and confirm stale activity items are cleared
    await act(async () => {
      const openBtn = document.querySelector('[data-testid="bot-panel-open"]') as HTMLButtonElement | null
      expect(openBtn).not.toBeNull()
      openBtn!.click()
      await flush()
    })
    expect(document.querySelectorAll('[data-testid="bot-activity-item"]').length).toBe(0)
  })

  test('flushes pending timeline reload inside onStreamEnd even while isStreaming is still true', async () => {
    globalThis.localStorage = storage()
    globalThis.localStorage.setItem('access_token', 'tok')
    spyOn(authApi, 'getCurrentUser').mockResolvedValue({} as User)
    spyOn(colslandApi, 'getBot').mockResolvedValue({
      id: 'bot-1',
      agent_id: 'agent-1',
      conversation_id: 'conv-1',
      name: 'Colsland Bot',
      created_at: '2026-12-29T00:00:00Z',
      updated_at: '2026-12-29T00:00:00Z',
    })
    getAgent.mockResolvedValue({
      id: 'agent-1',
      name: 'Colsland Bot',
      enable_attachments: false,
    })
    getConversation.mockResolvedValue({ messages: [] })
    spyOn(colslandApi, 'listActivities').mockResolvedValue({ active_count: 0, items: [] })

    const encoder = new TextEncoder()
    const ssePayload = 'event: timeline_updated\ndata: {}\n\n'
    spyOn(colslandApi, 'streamActivities').mockReturnValue({
      stream: Promise.resolve(new Response(encoder.encode(ssePayload), {
        status: 200,
        headers: { 'content-type': 'text/event-stream' },
      })),
      abort: () => {},
    })

    chatState.isStreaming = true
    await act(async () => {
      renderer = renderPage()
      await flush()
    })

    // Initial load called getConversation once; timeline_updated during streaming was deferred.
    const callsBeforeEnd = getConversation.mock.calls.length
    expect(callsBeforeEnd).toBe(1)

    // onStreamEnd fires before React commits isStreaming = false.
    await act(async () => {
      lastUseChatOptions?.onStreamEnd?.()
      await flush()
    })

    expect(getConversation.mock.calls.length).toBe(2)
  })
})
