import { afterEach, describe, expect, mock, test } from 'bun:test'
import { Window } from 'happy-dom'
import React, { act } from 'react'
import type { Root } from 'react-dom/client'
import type { ChatMessage, ChatPreviewPayload } from '@/components/chat/types'

const browser = new Window({ url: 'https://example.test/' })
const writeText = mock(async () => {})
Object.defineProperty(browser.navigator, 'clipboard', {
  value: { writeText },
  configurable: true,
})
Object.assign(globalThis, {
  window: browser,
  document: browser.document,
  navigator: browser.navigator,
  HTMLElement: browser.HTMLElement,
  HTMLTextAreaElement: browser.HTMLTextAreaElement,
  Element: browser.Element,
  Node: browser.Node,
  Event: browser.Event,
  KeyboardEvent: browser.KeyboardEvent,
  MouseEvent: browser.MouseEvent,
})
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

const downloadAsset = mock(async () => {})
const toastError = mock(() => {})

mock.module('@/lib/i18n', () => ({
  useTranslations: () => (key: string) => key,
}))

mock.module('streamdown', () => ({
  Streamdown: ({ children }: { children: React.ReactNode }) => (
    <div data-testid="mock-streamdown">{children}</div>
  ),
  defaultRehypePlugins: { sanitize: null, harden: null },
}))

mock.module('@streamdown/math', () => ({
  createMathPlugin: () => ({ name: 'math' }),
}))

mock.module('shiki', () => ({
  bundledLanguages: { ts: () => Promise.resolve({}) },
  codeToTokens: mock(async () => ({ tokens: [] })),
}))

mock.module('sonner', () => ({
  toast: { error: toastError },
}))

mock.module('@/components/chat/authenticated-media', () => ({
  AuthenticatedImage: ({ src, alt }: { src: string; alt?: string }) => (
    <img data-testid="auth-img" src={src} alt={alt} />
  ),
  AuthenticatedVideo: ({ src }: { src: string }) => <video data-testid="auth-vid" src={src} />,
}))

mock.module('@/components/chat/authenticated-asset', () => ({
  downloadAuthenticatedAsset: downloadAsset,
  useAuthenticatedAssetToken: () => 'tok',
}))

mock.module('@/components/chat/artifact-utils', () => ({
  isArtifactPreviewable: () => true,
}))

const { createRoot } = await import('react-dom/client')
const { BotMessageTurn } = await import('./bot-message-turn')

const roots: Root[] = []
afterEach(() => {
  for (const root of roots.splice(0)) act(() => root.unmount())
  document.body.replaceChildren()
  writeText.mockClear()
  downloadAsset.mockClear()
  toastError.mockClear()
})

function render(props: React.ComponentProps<typeof BotMessageTurn>) {
  const container = document.body.appendChild(document.createElement('div'))
  const root = createRoot(container)
  roots.push(root)
  act(() => root.render(<BotMessageTurn {...props} />))
  return container
}

describe('BotMessageTurn', () => {
  test('renders user turn with image, file card, copy, edit, save and cancel', async () => {
    const onEditMessage = mock(async () => {})
    const onOpenPreview = mock((_payload: ChatPreviewPayload) => {})
    const message: ChatMessage = {
      id: 'u1',
      role: 'user',
      createdAt: new Date(),
      parts: [
        { type: 'image', url: 'https://example.test/pic.png', alt: 'pic' },
        {
          type: 'file',
          url: 'https://example.test/brief.pdf',
          filename: 'brief.pdf',
          mimeType: 'application/pdf',
        },
        { type: 'text', text: 'Original prompt' },
      ],
    }

    const container = render({ message, onEditMessage, onOpenPreview })
    expect(container.querySelector('[data-testid="auth-img"]')).not.toBeNull()
    expect(container.querySelector('[data-testid="bot-file-card"]')).not.toBeNull()

    const previewBtn = container.querySelector(
      'button[aria-label="preview: brief.pdf"]',
    ) as HTMLButtonElement
    act(() => previewBtn.click())
    expect(onOpenPreview).toHaveBeenCalledTimes(1)

    const downloadBtn = container.querySelector(
      'button[aria-label="download: brief.pdf"]',
    ) as HTMLButtonElement
    await act(async () => {
      downloadBtn.click()
    })
    expect(downloadAsset).toHaveBeenCalledWith('https://example.test/brief.pdf', 'brief.pdf', 'tok')

    downloadAsset.mockRejectedValueOnce(new Error('fail'))
    await act(async () => {
      downloadBtn.click()
    })
    expect(toastError).toHaveBeenCalledWith('loadFailed')

    const copyBtn = container.querySelector('button[aria-label="copy"]') as HTMLButtonElement
    await act(async () => {
      copyBtn.click()
    })
    expect(writeText).toHaveBeenCalledWith('Original prompt')

    act(() => (container.querySelector('button[aria-label="edit"]') as HTMLButtonElement).click())
    const textarea = container.querySelector('textarea') as HTMLTextAreaElement
    const cancelBtn = Array.from(container.querySelectorAll('button')).find(
      (b) => b.textContent === 'cancel',
    ) as HTMLButtonElement
    act(() => cancelBtn.click())
    expect(container.querySelector('textarea')).toBeNull()

    act(() => (container.querySelector('button[aria-label="edit"]') as HTMLButtonElement).click())
    const textarea2 = container.querySelector('textarea') as HTMLTextAreaElement
    const setValue = Object.getOwnPropertyDescriptor(
      browser.HTMLTextAreaElement.prototype,
      'value',
    )?.set
    act(() => {
      setValue?.call(textarea2, 'Edited prompt')
      textarea2.dispatchEvent(new browser.Event('input', { bubbles: true }))
    })
    await act(async () => {
      textarea2.dispatchEvent(
        new browser.KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }),
      )
    })
    expect(onEditMessage).toHaveBeenCalledWith('u1', 'Edited prompt')

    // Also test Escape cancellation and save button
    expect(textarea).toBeTruthy()
    act(() => (container.querySelector('button[aria-label="edit"]') as HTMLButtonElement).click())
    const textarea3 = container.querySelector('textarea') as HTMLTextAreaElement
    act(() => {
      textarea3.dispatchEvent(
        new browser.KeyboardEvent('keydown', { key: 'Escape', bubbles: true }),
      )
    })
    expect(container.querySelector('textarea')).toBeNull()

    act(() => (container.querySelector('button[aria-label="edit"]') as HTMLButtonElement).click())
    const textarea4 = container.querySelector('textarea') as HTMLTextAreaElement
    act(() => {
      setValue?.call(textarea4, 'Saved via button')
      textarea4.dispatchEvent(new browser.Event('input', { bubbles: true }))
    })
    const saveBtn = Array.from(container.querySelectorAll('button')).find(
      (b) => b.textContent === 'save',
    ) as HTMLButtonElement
    await act(async () => {
      saveBtn.click()
    })
    expect(onEditMessage).toHaveBeenCalledWith('u1', 'Saved via button')
  })

  test('renders assistant turn with trace disclosure, media, file, error, regenerate and version switch', () => {
    const onRegenerate = mock(() => {})
    const onSwitchVersion = mock(() => {})
    const message: ChatMessage = {
      id: 'a1',
      role: 'assistant',
      createdAt: new Date(),
      versionCount: 3,
      versionNumber: 2,
      metadata: { isError: true, errorMessage: 'Oops' },
      parts: [
        { type: 'reasoning', text: 'Let me think', state: 'streaming' },
        {
          type: 'tool-call',
          toolCallId: 't1',
          toolName: 'search',
          toolDisplayName: 'Search',
          input: {},
          state: 'running',
        },
        {
          type: 'mcp-tool-call',
          toolCallId: 't2',
          serverName: 'srv',
          toolName: 'fetch',
          input: {},
          state: 'completed',
        },
        { type: 'text', text: 'First bubble\n\nSecond bubble' },
        {
          type: 'file',
          url: 'https://example.test/song.mp3',
          filename: 'song.mp3',
          mimeType: 'audio/mpeg',
        },
        { type: 'image', url: 'https://example.test/out.png', alt: 'out' },
        {
          type: 'tool-call',
          toolCallId: 't3',
          toolName: 'gen_video',
          input: {},
          output: { video_url: 'https://example.test/out.mp4' },
          state: 'completed',
        },
      ],
    }

    const container = render({
      message,
      isLastAssistant: true,
      isStreaming: false,
      onRegenerate,
      onSwitchVersion,
    })

    const traceBtn = container.querySelector('button[aria-expanded="false"]') as HTMLButtonElement
    act(() => traceBtn.click())
    expect(container.textContent).toContain('Let me think')
    expect(container.textContent).toContain('srv/fetch')
    expect(container.textContent).toContain('Oops')

    const regenBtn = container.querySelector('button[aria-label="regenerate"]') as HTMLButtonElement
    act(() => regenBtn.click())
    expect(onRegenerate).toHaveBeenCalledWith('a1')

    const prevBtn = container.querySelector(
      'button[aria-label="previousVersion"]',
    ) as HTMLButtonElement
    const nextBtn = container.querySelector('button[aria-label="nextVersion"]') as HTMLButtonElement
    act(() => prevBtn.click())
    act(() => nextBtn.click())
    expect(onSwitchVersion).toHaveBeenCalledWith('a1', 0)
    expect(onSwitchVersion).toHaveBeenCalledWith('a1', 2)
  })

  test('renders linked activity cards on user-triggered turns and callback messages', () => {
    const onOpenActivityPanel = mock(() => {})
    const activities = [
      {
        id: 'act-1',
        user_id: 'user-1',
        bot_conversation_id: 'conv-1',
        source_message_id: 'u-linked',
        target_type: 'default_worker',
        status: 'running',
        kind: 'task',
        title: 'Research competitors',
        progress_summary: 'Scanning docs',
        artifact_refs: [],
        callback_status: 'pending',
      },
      {
        id: 'act-2',
        user_id: 'user-1',
        bot_conversation_id: 'conv-1',
        target_type: 'default_worker',
        status: 'completed',
        kind: 'task',
        title: 'Summarize findings',
        result_summary: 'Done',
        artifact_refs: [],
        callback_status: 'delivered',
        card_message_id: 'a-callback',
      },
    ] as React.ComponentProps<typeof BotMessageTurn>['activities']

    const userContainer = render({
      message: {
        id: 'u-linked',
        role: 'user',
        createdAt: new Date(),
        parts: [{ type: 'text', text: 'Start the background work' }],
      },
      activities,
      onOpenActivityPanel,
    })
    const userCards = userContainer.querySelectorAll('[data-testid="bot-inline-activity-card"]')
    expect(userCards).toHaveLength(1)
    expect(userCards[0]?.textContent).toContain('Research competitors')
    act(() => (userCards[0] as HTMLButtonElement).click())
    expect(onOpenActivityPanel).toHaveBeenCalledTimes(1)

    const assistantContainer = render({
      message: {
        id: 'a-callback',
        role: 'assistant',
        createdAt: new Date(),
        metadata: { linkedActivityId: 'act-2' },
        parts: [{ type: 'text', text: 'Task complete.' }],
      },
      activities,
      onOpenActivityPanel,
    })
    const assistantCards = assistantContainer.querySelectorAll(
      '[data-testid="bot-inline-activity-card"]',
    )
    expect(assistantCards).toHaveLength(1)
    expect(assistantCards[0]?.textContent).toContain('Summarize findings')
  })

  test('renders stopped placeholder when assistant has no content', () => {
    const message: ChatMessage = {
      id: 'a2',
      role: 'assistant',
      createdAt: new Date(),
      parts: [{ type: 'stopped' } as never],
    }
    const container = render({ message })
    expect(container.textContent).toContain('stopping')
  })
})
