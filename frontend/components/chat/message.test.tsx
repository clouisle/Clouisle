import { afterEach, describe, expect, mock, test } from 'bun:test'
import { Window } from 'happy-dom'
import React, { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { renderToStaticMarkup } from 'react-dom/server'

const window = new Window({ url: 'http://localhost' })
const messageAttachmentProps: Array<Record<string, unknown>> = []
Object.assign(globalThis, {
  window,
  document: window.document,
  navigator: window.navigator,
  HTMLElement: window.HTMLElement,
  HTMLTextAreaElement: window.HTMLTextAreaElement,
  MutationObserver: window.MutationObserver,
  NodeFilter: window.NodeFilter,
  Event: window.Event,
  CustomEvent: window.CustomEvent,
  localStorage: window.localStorage,
})
;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const Icon = (props: React.ComponentProps<'svg'>) => <svg {...props} />
const openLightbox = mock(() => {})
const codeToTokens = mock(async () => ({ tokens: [] }))
let lastStreamdownProps: Record<string, unknown> = {}
type MarkdownLinkRenderer = React.ComponentType<React.ComponentProps<'a'>>
let lastMarkdownLinkRenderer: MarkdownLinkRenderer | undefined
let lastLinkCheck: ((url: string) => boolean) | undefined
let lastDialogProps: Record<string, unknown> = {}
let rendersCodeActions = true

mock.module('@/lib/i18n', () => ({
  useLocale: () => 'en-US',
  useTranslations: (namespace?: string) => (key: string, values?: Record<string, unknown>) => {
    const prefix = namespace ? `${namespace}.` : ''
    const suffix = values
      ? ` ${Object.entries(values).map(([name, value]) => `${name}=${String(value)}`).join(' ')}`
      : ''
    return `${prefix}${key}${suffix}`
  },
}))
mock.module('lucide-react', () => ({
  AlertCircle: Icon,
  AlertTriangle: Icon,
  ArrowDown: Icon,
  ArrowUp: Icon,
  Brain: Icon,
  BookOpen: Icon,
  Calculator: Icon,
  Code2: Icon,
  Clock3: Icon,
  Download: Icon,
  FilePen: Icon,
  FileText: Icon,
  FolderOpen: Icon,
  Globe: Icon,
  Link: Icon,
  ChartColumn: Icon,
  Terminal: Icon,
  Check: Icon,
  ChevronLeft: Icon,
  ChevronRight: Icon,
  ChevronRightIcon: Icon,
  Copy: Icon,
  Eye: Icon,
  FileIcon: Icon,
  ImageIcon: Icon,
  Loader2: Icon,
  MessageSquare: Icon,
  Pencil: Icon,
  RefreshCw: Icon,
  Search: Icon,
  SearchIcon: Icon,
  SparklesIcon: Icon,
  Square: Icon,
  StopCircle: Icon,
  ThumbsDown: Icon,
  ThumbsUp: Icon,
  Timer: Icon,
  Upload: Icon,
  Volume2: Icon,
  Workflow: Icon,
  Wrench: Icon,
  X: Icon,
}))
mock.module('@/lib/utils', () => ({ cn: (...classes: unknown[]) => classes.filter(Boolean).join(' ') }))
mock.module('@/components/ui/popover', () => ({ Popover: ({ children }: { children: React.ReactNode }) => <>{children}</>, PopoverContent: ({ children }: { children: React.ReactNode }) => <div>{children}</div>, PopoverTrigger: ({ render }: { render: React.ReactNode }) => <>{render}</> }))
mock.module('@/components/ui/tooltip', () => ({ Tooltip: ({ children }: { children: React.ReactNode }) => <>{children}</>, TooltipContent: ({ children }: { children: React.ReactNode }) => <div>{children}</div>, TooltipTrigger: ({ render }: { render: React.ReactNode }) => <>{render}</> }))
mock.module('@/components/ui/dialog', () => ({ Dialog: (props: { children: React.ReactNode }) => { lastDialogProps = props as unknown as Record<string, unknown>; return <>{props.children}</> }, DialogContent: ({ children }: { children: React.ReactNode }) => <div>{children}</div>, DialogHeader: ({ children }: { children: React.ReactNode }) => <div>{children}</div>, DialogTitle: ({ children }: { children: React.ReactNode }) => <h2>{children}</h2> }))
mock.module('@/components/ui/button', () => ({ Button: ({ children, ...props }: React.ComponentProps<'button'>) => <button {...props}>{children}</button> }))
const Textarea = React.forwardRef<HTMLTextAreaElement, React.ComponentProps<'textarea'>>(function Textarea({ onChange, ...props }, ref) {
  return <textarea ref={ref} {...props} onInput={onChange} />
})
mock.module('@/components/ui/textarea', () => ({ Textarea }))
mock.module('@/components/ai-elements/message', () => ({
  Message: ({ children }: { children: React.ReactNode }) => <article>{children}</article>,
  MessageAction: ({ children, tooltip, ...props }: React.ComponentProps<'button'> & { tooltip: string }) => <button type="button" aria-label={tooltip} {...props}>{children}</button>,
  MessageActions: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  MessageAttachment: (props: { data: { filename?: string }; onClick?: React.MouseEventHandler<HTMLButtonElement> }) => {
    messageAttachmentProps.push(props as unknown as Record<string, unknown>)
    return <button type="button" data-file-attachment={props.data.filename} onClick={props.onClick}>{props.data.filename}</button>
  },
  MessageAttachments: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  MessageContent: ({ children }: { children: React.ReactNode }) => <section>{children}</section>,
}))
mock.module('@/components/ai-elements/chain-of-thought', () => ({
  ChainOfThought: ({ children, isStreaming, open, onOpenChange }: { children: React.ReactNode; isStreaming?: boolean; open?: boolean; onOpenChange?: (open: boolean) => void }) => <div data-chat-thought-process="true" data-streaming={String(Boolean(isStreaming))} data-open={String(Boolean(open))}><button type="button" onClick={() => onOpenChange?.(!open)}>toggle reasoning</button>{children}</div>,
  ChainOfThoughtContent: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  ChainOfThoughtHeader: ({ title, description, icon }: { title: string; description?: React.ReactNode; icon?: unknown }) => (
    <div data-thought-header="true" data-thought-has-icon={String(icon !== null)}>
      <h3>{title}</h3>
      {description ? <span data-thought-elapsed="true">{description}</span> : null}
    </div>
  ),
  ChainOfThoughtStep: ({ children, label, description, status, collapsible }: { children?: React.ReactNode; label: React.ReactNode; description?: React.ReactNode; status?: string; collapsible?: boolean }) => <div data-step-status={status} data-step-collapsible={String(Boolean(collapsible))}>{label}{description}{children}</div>,
}))
mock.module('@/components/ai-elements/tool', () => ({
  Tool: ({ children, defaultOpen, className }: { children: React.ReactNode; defaultOpen?: boolean; className?: string }) => <div data-chat-tool-node="true" data-tool-default-open={String(Boolean(defaultOpen))} className={className}>{children}</div>,
  ToolContent: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  ToolHeader: ({ title, state, progress }: { title: string; state?: string; progress?: { progress: number; total?: number | null } }) => <h4 data-tool-state={state} data-tool-progress={progress ? `${progress.progress}/${progress.total ?? ''}` : undefined}>{title}</h4>,
  ToolInput: ({ input }: { input: unknown }) => <pre>{JSON.stringify(input)}</pre>,
  ToolOutput: ({ output, errorText }: { output?: unknown; errorText?: string }) => <pre>{errorText ?? JSON.stringify(output)}</pre>,
}))
mock.module('@/components/ai-elements/inline-citation', () => ({
  InlineCitation: ({ children, ...props }: React.ComponentProps<'span'>) => <span {...props}>{children}</span>,
  InlineCitationCard: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  InlineCitationCardBody: ({ children, ...props }: React.ComponentProps<'div'>) => <div {...props}>{children}</div>,
  InlineCitationCardTrigger: ({ label, sources, ...props }: React.ComponentProps<'button'> & { label?: React.ReactNode; sources: string[] }) => <button type="button" data-source-count={sources.length} {...props}>{label}</button>,
  InlineCitationQuote: ({ children, ...props }: React.ComponentProps<'blockquote'>) => <blockquote {...props}>{children}</blockquote>,
  InlineCitationSource: ({ children, title, url, newTabLabel, ...props }: React.ComponentProps<'div'> & { title?: string; url?: string; newTabLabel?: string }) => <div data-new-tab-label={newTabLabel} {...props}>{title && <h4>{title}</h4>}{url && <p>{url}</p>}<span className="sr-only">{newTabLabel}</span>{children}</div>,
}))
mock.module('./image-lightbox', () => ({ ImageLightbox: ({ src, alt, isOpen }: { src: string; alt: string; isOpen: boolean }) => isOpen ? <div role="dialog" aria-label={alt}>{src}</div> : null, useLightbox: () => ({ isOpen: false, imageSrc: '', imageAlt: '', openLightbox, closeLightbox: mock(() => {}) }) }))
mock.module('./message-parts', () => ({ SourceContent: ({ sources }: { sources: Array<{ sourceId?: string }> }) => <aside>sources:{sources.length}:{sources.map(source => source.sourceId).join(',')}</aside> }))
mock.module('streamdown', () => ({
  Block: ({ content }: { content: string }) => (
    <div data-streamdown="code-block">
      <div data-streamdown="code-block-header"><span /></div>
      {rendersCodeActions && <div data-streamdown="code-block-actions" />}
      <pre data-streamdown="code-block-body">{content}</pre>
    </div>
  ),
  Streamdown: (props: {
    children: React.ReactNode
    isAnimating?: boolean
    BlockComponent?: React.ComponentType<{
      content: string
      index: number
      shouldParseIncompleteMarkdown: boolean
      isIncomplete: boolean
    }>
    components?: { a?: MarkdownLinkRenderer }
    linkSafety?: { onLinkCheck?: (url: string) => boolean }
  }) => {
    lastStreamdownProps = props as unknown as Record<string, unknown>
    lastMarkdownLinkRenderer = props.components?.a
    lastLinkCheck = props.linkSafety?.onLinkCheck
    const content = typeof props.children === 'string' ? props.children : ''
    const isCodeFence = /^ {0,3}(?:`{3,}|~{3,})/.test(content)
    const hasClosingFence = /(?:^|\n) {0,3}(?:`{3,}|~{3,})[ \t]*$/.test(content)
    return <div>{props.BlockComponent && isCodeFence ? <props.BlockComponent content={content} index={0} shouldParseIncompleteMarkdown={false} isIncomplete={Boolean(props.isAnimating && !hasClosingFence)} /> : props.children}</div>
  },
  defaultRehypePlugins: { sanitize: 'sanitize', harden: 'harden' },
}))
mock.module('shiki', () => ({ bundledLanguages: { javascript: {} }, codeToTokens }))
mock.module('@streamdown/math', () => ({ createMathPlugin: () => ({}) }))
// Dynamic import is required so Bun module mocks are registered before Message evaluates.
const { Message, TextWithCitations } = await import('./message')

const roots: Root[] = []
afterEach(() => {
  for (const root of roots.splice(0)) act(() => root.unmount())
  document.body.replaceChildren()
  openLightbox.mockClear()
  lastMarkdownLinkRenderer = undefined
  lastLinkCheck = undefined
  rendersCodeActions = true
})

function render(element: React.ReactElement) {
  const container = document.body.appendChild(document.createElement('div'))
  const root = createRoot(container)
  roots.push(root)
  act(() => root.render(element))
  return container
}

function button(container: HTMLElement, label: string) {
  return [...container.querySelectorAll('button')].find((item) => item.textContent === label || item.getAttribute('aria-label') === label)!
}

describe('message rendering', () => {
  test('renders preserved error note, stopped marker, token stats, and assistant actions', () => {
    const html = renderToStaticMarkup(<Message
      message={{
        id: 'assistant-1',
        role: 'assistant',
        metadata: {
          isError: true,
          preservedPartialProgress: true,
          errorMessage: 'Network fell over',
          isManuallyStopped: true,
          usage: {
            prompt_tokens: 1200,
            completion_tokens: 34,
            total_tokens: 1234,
            cache_read_tokens: 900,
            cache_creation_tokens: 100,
            total_input_tokens: 1200,
          },
          timing: { first_token_ms: 250, duration_ms: 1234, tokens_per_second: 12.5 },
        },
        parts: [{ type: 'text', text: 'Partial answer [[cite:1]]' }],
      }}
      showFeedback
      onRegenerate={() => {}}
    />)

    expect(html).toContain('Partial answer')
    expect(html).toContain('Network fell over')
    expect(html).toContain('chat.message.manuallyStopped')
    expect(html).toContain('1,200')
    expect(html).toContain('1.2s')
    expect(html).toContain('chat.message.cachedTokens')
    expect(html).toContain('chat.message.cacheCreationTokens')
    expect(html).toContain('900')
    expect(html).toContain('100')
    expect(html).toContain('chat.message.helpful')
    expect(html).toContain('chat.message.regenerate')
  })

  test('renders user attachments and edit/version actions for editable user messages', () => {
    const html = renderToStaticMarkup(<Message
      message={{
        id: 'user-1',
        role: 'user',
        versionNumber: 2,
        versionCount: 3,
        parts: [
          { type: 'text', text: 'Please revise' },
          { type: 'file', filename: 'brief.txt', url: '/brief.txt', mimeType: 'text/plain' },
        ],
      }}
      onEditMessage={async () => {}}
      onSwitchVersion={() => {}}
    />)

    expect(html).toContain('Please revise')
    expect(html).toContain('brief.txt')
    expect(html).toContain('2/3')
    expect(html).toContain('chat.message.edit')
  })
  test('preserves line breaks in user message text', () => {
    const rawText = 'First line\nSecond line\nThird line\n**literal** [[cite:source-1]]'
    const container = render(<Message
      message={{
        id: 'user-multiline',
        role: 'user',
        parts: [{ type: 'text', text: rawText }],
      }}
    />)

    const text = container.querySelector('.whitespace-pre-wrap')
    expect(text?.textContent).toBe(rawText)
  })
  test('opens a document attachment through the chat preview callback', () => {
    const onOpenCodePreview = mock(() => {})
    const container = render(<Message
      message={{
        id: 'user-file-preview',
        role: 'user',
        parts: [{ type: 'file', filename: 'brief.docx', url: '/brief.docx', mimeType: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' }],
      }}
      onOpenCodePreview={onOpenCodePreview}
    />)

    act(() => { container.querySelector('[data-file-attachment="brief.docx"]')?.dispatchEvent(new window.MouseEvent('click', { bubbles: true })) })

    expect(onOpenCodePreview).toHaveBeenCalledWith({
      id: 'file:/brief.docx',
      kind: 'file',
      file: {
        type: 'file',
        filename: 'brief.docx',
        url: '/brief.docx',
        mimeType: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
      },
    })
  })

  test('hides duplicated error text while keeping the error boundary visible', () => {
    const html = renderToStaticMarkup(<Message
      message={{
        id: 'assistant-error',
        role: 'assistant',
        metadata: { isError: true, errorMessage: 'network failed' },
        parts: [{ type: 'text', text: 'network failed' }],
      }}
    />)

    expect(html).toContain('network failed')
    expect(html).toContain('text-destructive')
    expect(html).not.toContain('<pre>network failed</pre>')
  })

  test('renders tool calls in content only when chain of thought is not hidden', () => {
    const parts = [
      { type: 'tool-call' as const, toolCallId: 'tool-1', toolName: 'search', input: { q: 'coverage' }, state: 'done' as const },
      { type: 'tool-result' as const, toolCallId: 'tool-1', toolName: 'search', output: { ok: true } },
    ]

    const visible = renderToStaticMarkup(<Message message={{ id: 'tool-visible', role: 'assistant', parts }} />)
    const hidden = renderToStaticMarkup(<Message
      message={{
        id: 'tool-hidden',
        role: 'assistant',
        parts: [{ type: 'reasoning' as const, text: 'thinking', state: 'done' as const }, ...parts],
      }}
      hideToolCalls
    />)

    expect(visible).toContain('search')
    expect(visible).toContain('&quot;q&quot;:&quot;coverage&quot;')
    expect(hidden).not.toContain('&quot;q&quot;:&quot;coverage&quot;')
    expect(hidden).toContain('chat.reasoning.thought')
  })

  test('shows waiting and answered ask_user calls in the reasoning chain', () => {
    const call = {
      type: 'tool-call' as const,
      toolCallId: 'ask-1',
      toolName: 'ask_user',
      input: { questions: [{ id: 'target', question: 'Where?' }] },
    }
    const pending = renderToStaticMarkup(<Message message={{
      id: 'ask-user-pending', role: 'assistant', metadata: { isLoading: true },
      parts: [{ ...call, state: 'pending' as const }],
    }} />)
    expect(pending).toContain('chat.message.askUserWaiting')
    expect(pending).toContain('Where?')
    expect(pending).not.toContain('data-chat-tool-node="true"')

    const answered = renderToStaticMarkup(<Message message={{
      id: 'ask-user-answered', role: 'assistant',
      parts: [
        { ...call, state: 'done' as const },
        { type: 'tool-result' as const, toolCallId: 'ask-1', toolName: 'ask_user', output: { target: 'cloud' } },
      ],
    }} />)
    expect(answered).toContain('chat.message.askUserAnswered')
    expect(answered).toContain('cloud')
    expect(answered).not.toContain('data-chat-tool-node="true"')

    const skipped = renderToStaticMarkup(<Message message={{
      id: 'ask-user-skipped', role: 'assistant',
      parts: [
        { ...call, state: 'done' as const },
        { type: 'tool-result' as const, toolCallId: 'ask-1', toolName: 'ask_user', output: { answers: {}, skipped: true } },
      ],
    }} />)
    expect(skipped).toContain('chat.message.askUserSkipped')

    const hidden = renderToStaticMarkup(<Message message={{
      id: 'ask-user-hidden', role: 'assistant', parts: [{ ...call, state: 'pending' as const }],
    }} hideToolCalls />)
    expect(hidden).not.toContain('Where?')
    expect(hidden).not.toContain('chat.message.askUserWaiting')
  })
  test('omits assistant actions when tool calls are hidden', () => {
    const html = renderToStaticMarkup(<Message
      message={{
        id: 'hidden-tool-actions',
        role: 'assistant',
        parts: [
          {
            type: 'tool-call',
            toolCallId: 'ask-user',
            toolName: 'ask_user',
            input: { questions: [{ id: 'target', question: 'Where?' }] },
            state: 'pending',
          },
          {
            type: 'mcp-tool-result',
            toolCallId: 'lookup',
            serverName: 'docs',
            toolName: 'lookup',
            output: 'Hidden tool result',
          },
        ],
      }}
      hideToolCalls
      onRegenerate={() => {}}
    />)

    expect(html).not.toContain('chat.message.copy')
    expect(html).not.toContain('chat.message.regenerate')
    expect(html).not.toContain('Hidden tool result')
  })

  test('renders iteration cap and stopped markers once', () => {
    const html = renderToStaticMarkup(<Message
      message={{
        id: 'assistant-marker',
        role: 'assistant',
        parts: [
          { type: 'text', text: 'chat.message.iterationCapReached' },
          { type: 'iteration-cap-reached' },
          { type: 'stopped' },
        ],
      }}
    />)

    expect(html.match(/chat\.message\.iterationCapReached/g)?.length).toBe(1)
    expect(html).toContain('chat.message.manuallyStopped')
  })

  test('shows assistant actions for reasoning-only messages and respects hide flags', () => {
    const parts = [{ type: 'reasoning' as const, text: 'Only thinking', state: 'done' as const }]
    const onRegenerate = mock(() => {})

    const visible = renderToStaticMarkup(<Message
      message={{ id: 'reasoning-only', role: 'assistant', parts }}
      onRegenerate={onRegenerate}
    />)
    expect(visible).toContain('chat.message.regenerate')
    expect(visible).toContain('chat.message.copy')

    // hideReasoning hides the chain-of-thought panel, not the actions
    const noChain = renderToStaticMarkup(<Message
      message={{ id: 'reasoning-hidden', role: 'assistant', parts }}
      hideReasoning
      onRegenerate={onRegenerate}
    />)
    expect(noChain).toContain('chat.message.regenerate')

    // hideMessageActions suppresses the bar entirely
    const noActions = renderToStaticMarkup(<Message
      message={{ id: 'actions-hidden', role: 'assistant', parts }}
      hideMessageActions
      onRegenerate={onRegenerate}
    />)
    expect(noActions).not.toContain('chat.message.regenerate')
    expect(noActions).not.toContain('chat.message.copy')
  })
})

  test('renders inserted content before message actions', () => {
    const html = renderToStaticMarkup(<Message
      message={{ id: 'artifact-order', role: 'assistant', parts: [{ type: 'text', text: 'Answer' }] }}
      afterContent={<div data-artifact-marker>files</div>}
      onRegenerate={() => {}}
    />)

    expect(html.indexOf('data-artifact-marker')).toBeGreaterThan(-1)
    expect(html.indexOf('data-artifact-marker')).toBeLessThan(html.indexOf('chat.message.regenerate'))
  })

describe('message behavior', () => {
  test('switches versions and forwards assistant actions', () => {
    const onSwitchVersion = mock(() => {})
    const onRegenerate = mock(() => {})
    const onFeedback = mock(() => {})
    const container = render(<Message
      message={{ id: 'assistant-actions', role: 'assistant', versionNumber: 2, versionCount: 3, parts: [{ type: 'text', text: 'Answer' }] }}
      onSwitchVersion={onSwitchVersion}
      onRegenerate={onRegenerate}
      onFeedback={onFeedback}
      showFeedback
    />)
    const versionButtons = [...container.querySelectorAll('button')].filter((item) => !item.getAttribute('aria-label'))

    act(() => versionButtons[0].click())
    act(() => versionButtons[1].click())
    act(() => button(container, 'chat.message.regenerate').click())
    act(() => button(container, 'chat.message.helpful').click())
    act(() => button(container, 'chat.message.notHelpful').click())

    expect(onSwitchVersion.mock.calls).toEqual([[0], [2]])
    expect(onRegenerate).toHaveBeenCalledTimes(1)
    expect(onFeedback.mock.calls).toEqual([['positive'], ['negative']])
  })

  test('edits user text with send and escape boundaries', async () => {
    const onEditMessage = mock(async () => {})
    const container = render(<Message
      message={{ id: 'user-edit', role: 'user', parts: [{ type: 'text', text: 'Original' }] }}
      onEditMessage={onEditMessage}
    />)

    act(() => button(container, 'chat.message.edit').click())
    const textarea = container.querySelector('textarea')!
    expect(textarea.value).toBe('Original')

    // Sending an unchanged message is allowed
    await act(async () => button(container, 'chat.message.saveEdit').click())
    expect(onEditMessage).toHaveBeenCalledWith('Original')
    expect(container.querySelector('textarea')).toBeNull()

    // A revised message submits the trimmed draft
    act(() => button(container, 'chat.message.edit').click())
    const revised = container.querySelector('textarea')!
    act(() => {
      Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value')!.set!.call(revised, '  Revised  ')
      revised.dispatchEvent(new window.Event('input', { bubbles: true }))
    })
    await act(async () => button(container, 'chat.message.saveEdit').click())
    expect(onEditMessage).toHaveBeenCalledWith('Revised')
    expect(container.querySelector('textarea')).toBeNull()

    // Escape closes the editor without submitting
    act(() => button(container, 'chat.message.edit').click())
    act(() => { container.querySelector('textarea')!.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Escape', bubbles: true })) })
    expect(container.querySelector('textarea')).toBeNull()
  })

  test('routes sources, files, images, media, and boundary markers', () => {
    const html = renderToStaticMarkup(<Message
      message={{
        id: 'mixed',
        role: 'assistant',
        parts: [
          { type: 'text', text: 'Web[[cite:web_source]] Document[[cite:doc_source]]', state: 'done' },
          { type: 'source-url', sourceId: 'web_source', url: 'https://example.test', title: 'Example' },
          { type: 'source-document', sourceId: 'doc_source', documentName: 'Guide', content: 'Citation' },
          { type: 'file', filename: 'hidden.pdf', url: '/hidden.pdf' },
          { type: 'image', url: '/uploaded.png', alt: 'Uploaded chart' },
          { type: 'media-result', output: { kind: 'media.video', success: true, prompt: 'Demo', status: 'processing', progress: 0.42 } },
          { type: 'truncated' },
        ],
      }}
    />)

    expect(html).toContain('sources:2')
    expect(html).not.toContain('hidden.pdf')
    expect(html).toContain('alt="Uploaded chart"')
    expect(html).toContain('chat.message.videoProcessing')
    expect(html).toContain('chat.message.progress')
    expect(html.match(/chat\.message\.outputTruncated/g)?.length).toBe(1)
  })

  test('shows the error instead of a second truncation notice on failure', () => {
    const html = renderToStaticMarkup(<Message message={{
      id: 'truncated-error', role: 'assistant',
      parts: [{ type: 'truncated' }],
      metadata: { isError: true, errorMessage: 'Request failed' },
    }} />)
    expect(html).not.toContain('chat.message.outputTruncated')
    expect(html).toContain('Request failed')
  })

  test('hides inline citations and sources while preserving answer and tool output', () => {
    const html = renderToStaticMarkup(<Message
      hideCitations
      message={{
        id: 'hidden-citations',
        role: 'assistant',
        parts: [
          { type: 'text', text: 'Answer [[cite:web_source]]', state: 'done' },
          { type: 'source-url', sourceId: 'web_source', url: 'https://example.test', title: 'Example' },
          { type: 'tool-result', toolCallId: 'search', toolName: 'search', output: 'Search finished', state: 'done' },
        ],
      }}
    />)

    expect(html).toContain('Answer')
    expect(html).not.toContain('clouisle-citation=')
    expect(html).not.toContain('sources:1')
    expect(html).toContain('Search finished')
  })

  test('lists only sources cited by the assistant answer', () => {
    const cited = renderToStaticMarkup(<Message message={{
      id: 'partially-cited',
      role: 'assistant',
      parts: [
        { type: 'text', text: 'Supported claim[[cite:used_source]]', state: 'done' },
        { type: 'source-url', sourceId: 'used_source', url: 'https://example.test/used' },
        { type: 'source-url', sourceId: 'unused_source', url: 'https://example.test/unused' },
      ],
    }} />)
    const uncited = renderToStaticMarkup(<Message message={{
      id: 'uncited',
      role: 'assistant',
      parts: [
        { type: 'text', text: 'No source marker', state: 'done' },
        { type: 'source-document', sourceId: 'unused_document', documentName: 'Unused', content: 'Unused material' },
      ],
    }} />)

    expect(cited).toContain('sources:1')
    expect(cited).not.toContain('sources:2')
    expect(cited).toContain('used_source')
    expect(cited).not.toContain('unused_source')
    expect(uncited).not.toContain('sources:')
  })


  test('renders tool errors, artifact metadata without file cards, MCP results, and media failures', () => {
    const html = renderToStaticMarkup(<Message message={{
      id: 'tools',
      role: 'assistant',
      parts: [
        { type: 'tool-call', toolCallId: 'error', toolName: 'Failing tool', input: {}, state: 'error' },
        { type: 'tool-result', toolCallId: 'error', toolName: 'Failing tool', output: 'bad output', isError: true },
        { type: 'tool-call', toolCallId: 'artifact', toolName: 'Exporter', input: {}, state: 'done' },
        { type: 'tool-result', toolCallId: 'artifact', toolName: 'Exporter', output: { artifacts: [{ url: '/report.csv', path: '/tmp/report.csv' }, { path: '/tmp/missing.txt' }] } },
        { type: 'mcp-tool-call', toolCallId: 'mcp', serverName: 'docs', toolName: 'lookup', input: { id: 7 }, state: 'done' },
        { type: 'mcp-tool-result', toolCallId: 'mcp', serverName: 'docs', toolName: 'lookup', output: { found: true } },
        { type: 'media-result', output: { kind: 'media.image', success: false, prompt: 'Diagram', images: [], error: 'Generation failed' } },
      ],
    }} />)

    expect(html).toContain('chat.message.toolExecutionFailed')
    expect(html).not.toContain('artifacts:report.csv')
    expect(html).toContain('&quot;/report.csv&quot;')
    expect(html).toContain('docs/lookup')
    expect(html).toContain('&quot;found&quot;:true')
    expect(html).toContain('Generation failed')
  })

  test('opens uploaded and generated images through the lightbox callback', () => {
    const container = render(<Message message={{
      id: 'images',
      role: 'assistant',
      parts: [
        { type: 'image', url: '/uploaded.png', alt: 'Uploaded chart' },
        { type: 'media-result', output: { kind: 'media.image', success: true, prompt: 'Generated chart', images: [{ image: { url: '/generated.png' } }] } },
      ],
    }} />)

    act(() => button(container, 'chat.message.openCodePreview: Uploaded chart').click())
    act(() => button(container, 'chat.message.openCodePreview: Generated chart').click())
    expect(openLightbox.mock.calls).toEqual([
      ['/uploaded.png', 'Uploaded chart'],
      ['/generated.png', 'Generated chart'],
    ])
  })

  test('shows accessible loading and standalone error states without actions', () => {
    const loading = renderToStaticMarkup(<Message message={{ id: 'loading', role: 'assistant', metadata: { isLoading: true }, parts: [] }} />)
    const error = renderToStaticMarkup(<Message message={{ id: 'error', role: 'assistant', metadata: { isError: true }, parts: [] }} />)
    const streaming = renderToStaticMarkup(<Message
      message={{ id: 'streaming', role: 'assistant', parts: [{ type: 'text', text: 'In progress' }] }}
      isStreaming
      onRegenerate={() => {}}
    />)

    expect(loading).toContain('chat.message.thinking')
    expect(error).toContain('chat.message.error')
    expect(error).toContain('text-destructive')
    expect(streaming).not.toContain('chat.message.regenerate')
    expect(streaming).not.toContain('chat.message.copy')
  })
  test('uses a custom label for a loading placeholder', () => {
    const html = renderToStaticMarkup(<Message
      message={{ id: 'queued', role: 'assistant', metadata: { isLoading: true }, parts: [] }}
      loadingLabel="chat.message.runStatusQueued"
    />)

    expect(html).toContain('chat.message.runStatusQueued')
    expect(html).not.toContain('chat.message.thinking')
  })


  test('renders the error code badge with the conversation id for diagnosability', () => {
    const markup = renderToStaticMarkup(<Message
      message={{ id: 'error', role: 'assistant', metadata: { isError: true, errorMessage: 'Unknown error', errorCode: 1000, runId: 'run-123', errorDetail: 'ProviderError: Connection error.' }, parts: [] }}
      conversationId="conv-123"
    />)

    expect(markup).toContain('Unknown error')
    expect(markup).toContain('chat.message.errorCode')
    expect(markup).toContain('1000')
    expect(markup).toContain('chat.message.conversationId')
    expect(markup).toContain('conv-123')
    expect(markup).toContain('chat.message.runId')
    expect(markup).toContain('run-123')
    expect(markup).not.toContain('ProviderError: Connection error.')

    const adminMarkup = renderToStaticMarkup(<Message
      message={{ id: 'error', role: 'assistant', metadata: { isError: true, errorMessage: 'Friendly message', errorCode: 'ProviderError', runId: 'run-123', errorDetail: 'ProviderError: Connection error.' }, parts: [] }}
      conversationId="conv-123"
      showErrorDetail
    />)

    expect(adminMarkup).toContain('Friendly message')
    expect(adminMarkup).toContain('ProviderError')
    expect(adminMarkup).toContain('chat.message.errorDetail')
    expect(adminMarkup).toContain('ProviderError: Connection error.')
    expect(adminMarkup).toContain('chat.message.copyErrorDetail')

    const legacyConnectionError = renderToStaticMarkup(<Message
      message={{ id: 'error', role: 'assistant', metadata: { isError: true, errorMessage: 'Connection error.' }, parts: [{ type: 'text', text: 'Connection error.' }] }}
      onRegenerate={() => {}}
      showFeedback
    />)
    expect(legacyConnectionError).toContain('chat.message.connectionErrorFallback')
    expect(legacyConnectionError).not.toContain('Connection error.')
    expect(legacyConnectionError).toContain('chat.message.regenerate')
    expect(legacyConnectionError).not.toContain('chat.message.listen')
    expect(legacyConnectionError).not.toContain('chat.message.copy')
    expect(legacyConnectionError).not.toContain('chat.message.helpful')
  })

  test('renders thought process nodes and maps task and tool states', () => {
    const onOpenChange = mock(() => {})
    const container = render(<Message
      message={{
        id: 'reasoning-states',
        role: 'assistant',
        parts: [
          { type: 'task', taskType: 'rag', state: 'completed', info: 3 },
          { type: 'task', taskType: 'compression', state: 'running' },
          { type: 'reasoning', text: 'Inspecting evidence', state: 'streaming' },
          { type: 'tool-call', toolCallId: 'running', toolName: 'search', toolDisplayName: 'Web search', input: { q: 'docs' }, state: 'running' },
          { type: 'tool-result', toolCallId: 'running', toolName: 'search', output: { hits: 2 } },
          { type: 'tool-call', toolCallId: 'failed', toolName: 'broken', input: {}, state: 'error' },
          { type: 'mcp-tool-call', toolCallId: 'pending', serverName: 'repo', toolName: 'read', input: {}, state: 'pending' },
          { type: 'mcp-tool-result', toolCallId: 'pending', serverName: 'repo', toolName: 'read', output: 'waiting' },
          { type: 'task', taskType: 'generating', state: 'error' },
        ],
      }}
      chainOfThoughtOpen
      onChainOfThoughtOpenChange={onOpenChange}
    />)

    const thought = container.querySelector('[data-chat-thought-process="true"]')
    expect(container.textContent).toContain('chat.task.foundSources')
    expect(container.textContent).toContain('chat.task.compressingContext')
    expect(container.textContent).not.toContain('chat.task.generating')
    expect(thought).not.toBeNull()
    expect(thought?.textContent).toContain('Inspecting evidence')
    const reasoningStep = [...container.querySelectorAll('[data-step-collapsible]')]
      .find((node) => node.textContent?.includes('Inspecting evidence'))
    expect(reasoningStep?.getAttribute('data-step-collapsible')).toBe('true')
    expect(reasoningStep?.querySelector('pre')?.className).toContain('max-h-64')
    expect(thought?.querySelector('h3')?.textContent).toBe('Web search: docs')
    expect([...container.querySelectorAll('[data-step-status]')].map((item) => item.getAttribute('data-step-status'))).toEqual(['complete', 'active', 'active', 'active', 'error', 'pending'])
    expect(container.querySelector('[data-streaming="true"]')).not.toBeNull()

    act(() => button(container, 'toggle reasoning').click())
    expect(onOpenChange).toHaveBeenCalledWith(false)
  })

  test('shows determinate progress on a running tool step and drops it when the call finishes', () => {
    const renderWith = (state: 'running' | 'done', progress?: { progress: number; total?: number | null }) =>
      render(
        <Message
          message={{
            id: `progress-${state}`,
            role: 'assistant',
            parts: [
              { type: 'mcp-tool-call', toolCallId: 'slow', serverName: 'demo', toolName: 'slow_echo', input: {}, state, progress },
            ],
          }}
          chainOfThoughtOpen
        />
      )

    // A running call reports the completed share of a known total.
    const running = renderWith('running', { progress: 1, total: 4 })
    expect(running.textContent).toContain('25%')

    // A finished call shows its result, not a stale tick.
    const done = renderWith('done', { progress: 3, total: 4 })
    expect(done.textContent).not.toContain('75%')

    // An indeterminate call (no total) has nothing honest to show.
    const indeterminate = renderWith('running', { progress: 2 })
    expect(indeterminate.textContent).not.toMatch(/\d+%/)
  })

  test('groups non-reasoning tool activity in the collapsed execution trace', () => {
    const parts = [
      { type: 'tool-call' as const, toolCallId: 'weather', toolName: 'weather_lookup', toolDisplayName: 'Weather lookup', input: { city: 'Beijing' }, state: 'done' as const },
      { type: 'tool-result' as const, toolCallId: 'weather', toolName: 'weather_lookup', toolDisplayName: 'Weather lookup', output: { temperature: 26 } },
      { type: 'text' as const, text: 'It is sunny.', state: 'done' as const },
    ]
    const container = render(<Message
      message={{ id: 'tool-only', role: 'assistant', parts }}
      chainOfThoughtOpen
    />)

    const trace = container.querySelector('[data-chat-thought-process="true"]')
    expect(trace).not.toBeNull()
    expect(trace?.querySelector('h3')?.textContent).toBe('chat.reasoning.summaryOtherActions count=1')
    expect(trace?.textContent).toContain('Weather lookup')
    expect(container.textContent).toContain('It is sunny.')

    const embedded = render(<Message
      message={{ id: 'tool-only-embedded', role: 'assistant', parts }}
      hideReasoning
    />)
    expect(embedded.querySelector('[data-chat-thought-process="true"]')).toBeNull()
    expect(embedded.querySelector('[data-chat-tool-node="true"]')).not.toBeNull()
  })

  test('localizes legacy persisted document tool names', () => {
    const container = render(<Message
      message={{
        id: 'document-tools',
        role: 'assistant',
        parts: [
          { type: 'tool-call', toolCallId: 'outline', toolName: 'document_outline', toolDisplayName: 'document_outline', input: {}, state: 'done' },
          { type: 'tool-call', toolCallId: 'attach', toolName: 'document_attach_block', input: {}, state: 'done' },
        ],
      }}
      chainOfThoughtOpen
    />)

    const trace = container.querySelector('[data-chat-thought-process="true"]')
    expect(trace?.textContent).toContain('chat.message.documentOutlineTool')
    expect(trace?.textContent).toContain('chat.message.documentAttachBlockTool')
    expect(trace?.textContent).not.toContain('document_outline')
    expect(trace?.textContent).not.toContain('document_attach_block')
  })

  test('groups an unpaired tool result in the execution trace', () => {
    const container = render(<Message
      message={{
        id: 'orphaned-tool-result',
        role: 'assistant',
        parts: [{ type: 'tool-result', toolCallId: 'missing-call', toolName: 'inspect', toolDisplayName: 'Inspect repository', output: 'clean' }],
      }}
      chainOfThoughtOpen
    />)

    const trace = container.querySelector('[data-chat-thought-process="true"]')
    expect(trace?.querySelector('h3')?.textContent).toBe('chat.reasoning.summaryOtherActions count=1')
    expect(trace?.textContent).toContain('Inspect repository')
  })

  test('keeps a stable header for the aggregated thought process', () => {
    const thinking = renderToStaticMarkup(<Message
      message={{
        id: 'active-thinking',
        role: 'assistant',
        parts: [{ type: 'reasoning', text: 'Still thinking', state: 'streaming' }],
      }}
    />)
    expect(thinking).toContain('chat.reasoning.thinkingDefault')
    expect(thinking).not.toContain('chat.reasoning.thinkingActive')
    const executing = renderToStaticMarkup(<Message
      message={{
        id: 'executing-tool',
        role: 'assistant',
        parts: [
          { type: 'reasoning', text: 'Searching', state: 'done' },
          { type: 'tool-call', toolCallId: 't1', toolName: 'web_search', input: {}, state: 'running' },
        ],
      }}
    />)
    expect(executing).toContain('chat.reasoning.actionSearchingWeb')

    const customTool = renderToStaticMarkup(<Message
      message={{
        id: 'thought-custom-query',
        role: 'assistant',
        parts: [
          { type: 'reasoning', text: 'Fetching', state: 'done' },
          { type: 'tool-call', toolCallId: 'c1', toolName: 'fetch_user_orders', input: {}, state: 'running' },
        ],
      }}
    />)
    expect(customTool).toContain('chat.reasoning.actionQueryingTool tool=Fetch User Orders')
    const completed = renderToStaticMarkup(<Message
      message={{
        id: 'completed-tool',
        role: 'assistant',
        parts: [
          { type: 'tool-call', toolCallId: 'completed', toolName: 'inspect', toolDisplayName: 'Inspect repository', input: {}, state: 'done' },
          { type: 'tool-result', toolCallId: 'completed', toolName: 'inspect', output: 'clean' },
          { type: 'task', taskType: 'generating', state: 'completed' },
        ],
      }}
    />)
    expect(completed).toContain('data-chat-thought-process="true"')
    expect(completed).toContain('Inspect repository')
    expect(completed).not.toContain('chat.task.generating')

    const failed = renderToStaticMarkup(<Message
      message={{
        id: 'failed-tool',
        role: 'assistant',
        parts: [
          { type: 'tool-call', toolCallId: 'failed', toolName: 'inspect', toolDisplayName: 'Inspect repository', input: {}, state: 'error' },
          { type: 'tool-result', toolCallId: 'failed', toolName: 'inspect', output: 'permission denied', isError: true },
        ],
      }}
    />)
    expect(failed).toContain('data-chat-thought-process="true"')
    expect(failed).toContain('chat.reasoning.summaryOtherActions count=1')
    expect(failed).toContain('chat.reasoning.summaryFailed count=1')
    expect(failed).toContain('Inspect repository')
    const finalStep = renderToStaticMarkup(<Message
      message={{
        id: 'final-reasoning-step',
        role: 'assistant',
        parts: [
          { type: 'task', taskType: 'rag', state: 'completed', info: 2 },
          { type: 'reasoning', text: 'Final thought', state: 'done', duration: 2000 },
        ],
      }}
    />)
    expect(finalStep).toContain('chat.reasoning.thoughtForDuration duration=chat.reasoning.durationSeconds seconds=2')
    expect(finalStep).not.toContain('chat.reasoning.thinkingDefault')

    const longThought = renderToStaticMarkup(<Message message={{
      id: 'long-thought', role: 'assistant',
      parts: [{ type: 'reasoning', text: 'Plan', state: 'done', duration: 157000 }],
    }} />)
    expect(longThought).toContain('chat.reasoning.thoughtForDuration duration=chat.reasoning.durationMinutesSeconds minutes=2 seconds=37')

    const workedShort = renderToStaticMarkup(<Message
      message={{
        id: 'worked-short',
        role: 'assistant',
        metadata: { timing: { first_token_ms: null, duration_ms: 5200, tokens_per_second: null } },
        parts: [
          { type: 'reasoning', text: 'Plan', state: 'done', duration: 1000 },
          { type: 'text', text: 'Done', state: 'done' },
        ],
      }}
    />)
    expect(workedShort).toContain('chat.reasoning.workedFor duration=chat.reasoning.durationSeconds seconds=6')

    const workedLong = renderToStaticMarkup(<Message
      message={{
        id: 'worked-long',
        role: 'assistant',
        metadata: { timing: { first_token_ms: null, duration_ms: 125000, tokens_per_second: null } },
        parts: [{ type: 'reasoning', text: 'Plan', state: 'done', duration: 1000 }],
      }}
    />)
    expect(workedLong).toContain('chat.reasoning.workedFor duration=chat.reasoning.durationMinutesSeconds minutes=2 seconds=5')

    const parallel = renderToStaticMarkup(<Message
      message={{
        id: 'parallel-tools',
        role: 'assistant',
        parts: [
          { type: 'tool-call', toolCallId: 'p1', toolName: 'web_search', input: {}, state: 'running' },
          { type: 'tool-call', toolCallId: 'p2', toolName: 'read_file', input: {}, state: 'running' },
        ],
      }}
    />)
    expect(parallel).toContain('chat.reasoning.actionCallingToolsParallel count=2')
  })

  test('keeps the thought header stable while MCP invocations stream', () => {
    const container = document.body.appendChild(document.createElement('div'))
    const root = createRoot(container)
    roots.push(root)
    const renderMessage = (parts: React.ComponentProps<typeof Message>['message']['parts']) => {
      act(() => {
        root.render(<Message isStreaming message={{ id: 'mcp-header', role: 'assistant', parts }} />)
      })
    }

    renderMessage([
      { type: 'reasoning', text: 'Inspecting the request', state: 'streaming' },
    ])
    const thought = container.querySelector('[data-chat-thought-process="true"]') as HTMLElement
    const header = thought.querySelector('h3') as HTMLElement
    expect(header.textContent).toBe('chat.reasoning.thinkingDefault')
    const headerHtml = header.outerHTML

    renderMessage([
      { type: 'reasoning', text: 'Inspecting the request', state: 'streaming' },
      { type: 'tool-call', toolCallId: 'mcp-prefixed', toolName: 'mcp_docs_lookup', input: { id: 7 }, state: 'pending' },
    ])
    expect(container.querySelector('[data-chat-thought-process="true"]')).toBe(thought)
    expect(thought.querySelector('h3')).toBe(header)
    expect(header.textContent).toBe('chat.reasoning.thinkingDefault')
    expect(header.outerHTML).toBe(headerHtml)
    expect(header.textContent).not.toContain('mcp')
    expect(thought.textContent).toContain('mcp_docs_lookup')

    renderMessage([
      { type: 'reasoning', text: 'Inspecting the request', state: 'done' },
      { type: 'tool-call', toolCallId: 'mcp-prefixed', toolName: 'mcp_docs_lookup', input: { id: 7 }, state: 'done' },
      { type: 'mcp-tool-call', toolCallId: 'mcp-dedicated', serverName: 'repo', toolName: 'read', input: { path: 'README.md' }, state: 'done' },
      { type: 'mcp-tool-result', toolCallId: 'mcp-dedicated', serverName: 'repo', toolName: 'read', output: { ok: true } },
    ])
    expect(thought.querySelector('h3')).toBe(header)
    expect(header.textContent).toBe('chat.reasoning.thinkingDefault')
    expect(header.outerHTML).toBe(headerHtml)
    expect(header.textContent).not.toContain('mcp')
    expect(thought.textContent).toContain('repo/read')

    renderMessage([
      { type: 'reasoning', text: 'Inspecting the request again', state: 'streaming' },
      { type: 'tool-call', toolCallId: 'mcp-prefixed', toolName: 'mcp_docs_lookup', input: { id: 7 }, state: 'done' },
      { type: 'mcp-tool-call', toolCallId: 'mcp-dedicated', serverName: 'repo', toolName: 'read', input: { path: 'README.md' }, state: 'done' },
      { type: 'mcp-tool-result', toolCallId: 'mcp-dedicated', serverName: 'repo', toolName: 'read', output: { ok: true } },
    ])
    expect(thought.querySelector('h3')).toBe(header)
    expect(header.textContent).toBe('chat.reasoning.thinkingDefault')
    expect(header.textContent).not.toContain('mcp')
  })

  test('keeps thought process actively updating during later tool iterations even with text present', () => {
    const multiRoundExecuting = renderToStaticMarkup(<Message
      isStreaming
      message={{
        id: 'multi-round-executing',
        role: 'assistant',
        parts: [
          { type: 'reasoning', text: 'First round done', state: 'done', duration: 1500 },
          { type: 'text', text: 'I will now search the web for more information.', state: 'streaming' },
          { type: 'tool-call', toolCallId: 't2', toolName: 'web_search', input: { q: 'latest' }, state: 'running' },
        ],
      }}
    />)
    expect(multiRoundExecuting).toContain('data-chat-thought-process="true"')
    expect(multiRoundExecuting).toContain('data-streaming="true"')
    expect(multiRoundExecuting).toContain('<h3>chat.reasoning.stepSearchWeb query=latest</h3>')
    expect(multiRoundExecuting).toContain('I will now search the web for more information.')
  })
  test('keeps the running trace active when narration streams after the tool call', () => {
    const container = render(<Message
      isStreaming
      message={{
        id: 'narration-after-tool',
        role: 'assistant',
        parts: [
          { type: 'tool-call', toolCallId: 't4', toolName: 'web_search', input: { q: 'latest' }, state: 'running' },
          { type: 'text', text: 'Searching the web before answering.', state: 'streaming' },
        ],
      }}
    />)

    const traces = container.querySelectorAll('[data-chat-thought-process="true"]')
    expect(traces).toHaveLength(1)
    expect(traces[0].getAttribute('data-streaming')).toBe('true')
    expect(traces[0].querySelector('h3')?.textContent).toBe('chat.reasoning.stepSearchWeb query=latest')
    expect(container.textContent).toContain('Searching the web before answering.')
  })
  test('shows the running trace on only the latest group with active work', () => {
    const container = render(<Message
      isStreaming
      message={{
        id: 'multiple-active-traces',
        role: 'assistant',
        parts: [
          { type: 'tool-call', toolCallId: 't5', toolName: 'web_search', input: { q: 'first' }, state: 'running' },
          { type: 'text', text: 'First round narration.', state: 'streaming' },
          { type: 'tool-call', toolCallId: 't6', toolName: 'web_search', input: { q: 'second' }, state: 'running' },
          { type: 'text', text: 'Second round narration.', state: 'streaming' },
        ],
      }}
    />)

    const traces = container.querySelectorAll('[data-chat-thought-process="true"]')
    expect(traces).toHaveLength(2)
    expect(traces[0].getAttribute('data-streaming')).toBe('false')
    expect(traces[0].querySelectorAll('[data-thought-elapsed="true"]')).toHaveLength(0)
    expect(traces[1].getAttribute('data-streaming')).toBe('true')
    expect(traces[1].querySelector('h3')?.textContent).toBe('chat.reasoning.stepSearchWeb query=second')
  })
  test('keeps knowledge retrieval in the received thought-process order', () => {
    const container = render(<Message
      chainOfThoughtOpen
      message={{
        id: 'ordered-rag',
        role: 'assistant',
        parts: [
          { type: 'reasoning', text: 'Plan first', state: 'done', duration: 1000 },
          { type: 'tool-call', toolCallId: 'web-1', toolName: 'web_search', toolDisplayName: 'Web search', input: { q: 'docs' }, state: 'done' },
          { type: 'tool-result', toolCallId: 'web-1', toolName: 'web_search', output: { hits: 1 } },
          { type: 'task', taskType: 'rag', state: 'completed', info: 1 },
          { type: 'task', taskType: 'generating', state: 'completed' },
        ],
      }}
    />)

    const steps = [...container.querySelectorAll('[data-step-status]')].map((step) => step.textContent ?? '')
    expect(steps).toHaveLength(3)
    expect(steps[0]).toStartWith('chat.reasoning.thoughtForDuration duration=chat.reasoning.durationSeconds seconds=1')
    expect(steps[1]).toStartWith('chat.reasoning.stepSearchWeb query=docs')
    expect(steps[2]).toStartWith('chat.task.foundSources count=1')
  })

  test('renders naive rag in thought process as an expandable tool-like card with parameters and results', () => {
    const container = render(<Message
      chainOfThoughtOpen
      message={{
        id: 'rag-detail-message',
        role: 'assistant',
        parts: [
          {
            type: 'task',
            taskType: 'rag',
            state: 'completed',
            info: {
              count: 1,
              query: 'how to configure',
              contexts: [
                {
                  document_id: 'doc-1',
                  document_name: 'Config Guide',
                  content: 'Relevant snippet content',
                  score: 0.95,
                  kb_name: 'Manual',
                },
              ],
            },
          },
          { type: 'text', text: 'Here is the answer', state: 'done' },
        ],
      }}
    />)
    const thought = container.querySelector('[data-chat-thought-process="true"]')
    expect(thought).not.toBeNull()
    expect(thought?.textContent).toContain('chat.task.foundSources')
    expect(thought?.textContent).toContain('chat.task.searchingKnowledge')
    expect(thought?.textContent).toContain('how to configure')
    expect(thought?.textContent).toContain('Config Guide')
    expect(thought?.textContent).toContain('Relevant snippet content')
  })

  test('recognizes citations with citation_id prefix inside bold list items', () => {
    const container = render(<Message
      message={{
        id: 'citation-prefix-tolerance',
        role: 'assistant',
        parts: [
          {
            type: 'text',
            text: '- **纽约与洛杉矶学区暂停部分生成式 AI 使用**[[citation_id:web_ff0d501c1315fba5]]。',
            state: 'done',
          },
          {
            type: 'source-url',
            sourceId: 'web_ff0d501c1315fba5',
            url: 'https://example.com/ai-news',
            title: 'AI in Schools',
          },
        ],
      }}
    />)

    expect(container.textContent).toContain('纽约与洛杉矶学区暂停部分生成式 AI 使用')
    expect(container.textContent).not.toContain('[[citation_id:web_ff0d501c1315fba5]]')
    expect(container.textContent).toContain('[1](#clouisle-citation=web_ff0d501c1315fba5)')
    const CitationLink = (lastStreamdownProps.components as {
      a: React.ComponentType<React.ComponentProps<'a'>>
    }).a
    const card = renderToStaticMarkup(<CitationLink href="#clouisle-citation=web_ff0d501c1315fba5">1</CitationLink>)
    expect(card).toContain('AI in Schools')
    expect(card).toContain('https://example.com/ai-news')
  })


  test('localizes discovery tool names from persisted calls', () => {
    const html = renderToStaticMarkup(<Message message={{
      id: 'discovery-labels', role: 'assistant', parts: [
        { type: 'tool-call', toolCallId: 'd', toolName: 'discover_tools', toolDisplayName: 'Discover Tools', input: {}, state: 'done' },
        { type: 'tool-call', toolCallId: 'l', toolName: 'load_tools', toolDisplayName: 'Load Tools', input: {}, state: 'done' },
        { type: 'tool-call', toolCallId: 'u', toolName: 'unload_tools', toolDisplayName: 'Unload Tools', input: {}, state: 'done' },
      ],
    }} chainOfThoughtOpen />)
    expect(html).toContain('chat.task.discoverTools')
    expect(html).toContain('chat.task.loadTools')
    expect(html).toContain('chat.task.unloadTools')
    expect(html).not.toContain('Discover Tools')
    expect(html).not.toContain('Load Tools')
  })

  test('renders compression at its original reasoning timeline position', () => {
    const container = render(<Message
      message={{
        id: 'timeline-order',
        role: 'assistant',
        parts: [
          { type: 'reasoning', text: 'before compression', state: 'done', duration: 1000 },
          {
            type: 'task',
            taskType: 'compression',
            state: 'completed',
            info: {
              before_tokens: 100,
              after_tokens: 50,
              summary_turns: 1,
              summary_source_tokens: 90000,
              summary_result_tokens: 1000,
              summary_saved_tokens: 89000,
            },
          },
          { type: 'reasoning', text: 'after compression', state: 'done', duration: 1000 },
        ],
      }}
      chainOfThoughtOpen
    />)

    expect([...container.querySelectorAll('[data-step-status]')].map((step) => step.textContent)).toEqual([
      expect.stringContaining('before compression'),
      expect.stringContaining('chat.task.compressionCompleted'),
      expect.stringContaining('after compression'),
    ])
    expect(container.querySelectorAll('[data-chat-thought-process="true"]')).toHaveLength(1)
    expect(container.querySelector('[data-chat-thought-process="true"]')?.textContent).toContain('chat.task.compressionCompleted')
  })

  test('renders interleaved trace groups separated by visible body text', () => {
    const html = renderToStaticMarkup(<Message
      message={{
        id: 'alternating-timeline',
        role: 'assistant',
        parts: [
          { type: 'reasoning', text: 'Repeated thought', state: 'done', duration: 1000 },
          { type: 'text', text: 'Answer A', state: 'done' },
          { type: 'tool-call', toolCallId: 'timeline-tool', toolName: 'lookup', toolDisplayName: 'Lookup', input: {}, state: 'done' },
          { type: 'tool-result', toolCallId: 'timeline-tool', toolName: 'lookup', output: { answer: 'A' } },
          { type: 'reasoning', text: 'Repeated thought', state: 'done', duration: 2000 },
          { type: 'text', text: 'Answer B', state: 'done' },
        ],
      }}
    />)

    const firstReasoning = html.indexOf('Repeated thought')
    const answerA = html.indexOf('Answer A')
    const tool = html.indexOf('Lookup')
    const secondReasoning = html.lastIndexOf('Repeated thought')
    const answerB = html.indexOf('Answer B')
    expect(firstReasoning).toBeGreaterThanOrEqual(0)
    expect(answerA).toBeGreaterThan(firstReasoning)
    expect(tool).toBeGreaterThan(answerA)
    expect(secondReasoning).toBeGreaterThan(tool)
    expect(answerB).toBeGreaterThan(secondReasoning)
    expect(html.match(/Repeated thought/g)).toHaveLength(2)
    expect(html.match(/data-chat-thought-process="true"/g)).toHaveLength(2)
  })

  test('keeps each tool execution inside its thought process', () => {
    const container = render(<Message
      message={{
        id: 'nested-tool-process',
        role: 'assistant',
        parts: [
          { type: 'reasoning', text: 'Inspecting evidence', state: 'done', duration: 1000 },
          { type: 'tool-call', toolCallId: 'nested-tool', toolName: 'lookup', toolDisplayName: 'Lookup', input: { query: 'docs' }, state: 'done' },
          { type: 'tool-result', toolCallId: 'nested-tool', toolName: 'lookup', output: { ok: true } },
          { type: 'text', text: 'Final answer', state: 'done' },
        ],
      }}
    />)

    const thought = container.querySelector('[data-chat-thought-process="true"]')
    expect(thought).not.toBeNull()
    expect(thought?.textContent).toContain('Lookup')
    expect(thought?.textContent).not.toContain('Final answer')
    expect(thought?.querySelector('h3')?.textContent).toBe('chat.reasoning.summaryOtherActions count=1')
    expect(thought?.textContent).toContain('Lookup')
    expect(container.textContent).toContain('Final answer')
  })

  test('hides reasoning independently while keeping tools in the timeline', () => {
    const html = renderToStaticMarkup(<Message
      hideReasoning
      message={{
        id: 'hidden-reasoning-tool',
        role: 'assistant',
        parts: [
          { type: 'reasoning', text: 'Do not show this', state: 'done' },
          { type: 'text', text: 'Visible answer', state: 'done' },
          { type: 'tool-call', toolCallId: 'visible-tool', toolName: 'lookup', toolDisplayName: 'Visible tool', input: {}, state: 'done' },
          { type: 'tool-result', toolCallId: 'visible-tool', toolName: 'lookup', output: 'done' },
        ],
      }}
    />)

    expect(html).not.toContain('Do not show this')
    expect(html).toContain('Visible answer')
    expect(html).toContain('Visible tool')
    expect(html).toContain('done')
  })


  test('renders completed compression variants and completed reasoning tools', () => {
    const html = renderToStaticMarkup(<Message message={{
      id: 'completed-steps',
      role: 'assistant',
      parts: [
        { type: 'task', taskType: 'compression', state: 'completed', info: { before_tokens: 100, after_tokens: 50 } },
        { type: 'task', taskType: 'compression', state: 'completed', info: { before_tokens: 90, after_tokens: 40, summary_turns: 2 } },
        { type: 'task', taskType: 'compression', state: 'completed', info: { before_tokens: 80, after_tokens: 30 } },
        { type: 'task', taskType: 'compression', state: 'completed', info: { before_tokens: 70, after_tokens: 20, summary_turns: 2 } },
        { type: 'task', taskType: 'compression', state: 'completed', info: { before_tokens: 60, after_tokens: 10 } },
        { type: 'reasoning', text: 'Done thinking', state: 'done', duration: 1200 },
        { type: 'tool-call', toolCallId: 'done', toolName: 'lookup', input: {}, state: 'done' },
        { type: 'tool-result', toolCallId: 'done', toolName: 'lookup', output: { ok: true } },
      ],
    }} />)

    expect(html).toContain('chat.task.compressionCompleted')
    expect(html).toContain('lookup')
    expect(html).toContain('Done thinking')
  })

  test('renders stage and action aware compression states', () => {
    const html = renderToStaticMarkup(<Message
      message={{
        id: 'compression-actions',
        role: 'assistant',
        parts: [
          { type: 'task', taskType: 'compression', state: 'running', info: { stage: 'micro' } },
          {
            type: 'task',
            taskType: 'compression',
            state: 'completed',
            info: {
              stage: 'micro',
              actions: ['tool_result_compacted'],
              before_tokens: 1200,
              after_tokens: 400,
              summary_saved_tokens: 0,
            },
          },
          {
            type: 'task',
            taskType: 'compression',
            state: 'completed',
            info: {
              stage: 'macro',
              actions: ['context_summary', 'tool_result_compacted'],
              before_tokens: 900,
              after_tokens: 300,
            },
          },
          {
            type: 'task',
            taskType: 'compression',
            state: 'completed',
            info: {
              stage: 'macro',
              actions: ['context_summary'],
              summary_turns: 2,
              summary_source_tokens: 800,
              summary_result_tokens: 200,
              summary_saved_tokens: 600,
            },
          },
        ],
      }}
      chainOfThoughtOpen
    />)

    expect(html).toContain('chat.task.compactingToolResults')
    expect(html).toContain('chat.task.toolResultsCompacted')
    expect(html).toContain('chat.task.compressionCombined')
    expect(html).toContain('chat.task.compressionCompleted')
  })

  test('hides token diagnostics while preserving fallback guidance', () => {
    const html = renderToStaticMarkup(<Message
      message={{
        id: 'compression-diagnostics',
        role: 'assistant',
        parts: [
          {
            type: 'task',
            taskType: 'compression',
            state: 'completed',
            info: {
              stage: 'macro',
              actions: ['context_summary'],
              before_tokens: 20000,
              after_tokens: 6000,
              input_budget: 24000,
              utilization_before: 0.74,
              utilization_after: 0.21,
            },
          },
          {
            type: 'task',
            taskType: 'compression',
            state: 'completed',
            info: {
              stage: 'fallback',
              actions: ['summary_fallback'],
              before_tokens: 500,
              after_tokens: 200,
            },
          },
        ],
      }}
      chainOfThoughtOpen
    />)

    expect(html).not.toContain('chat.task.compressionBudget')
    expect(html).not.toContain('24000')
    expect(html).not.toContain('before=')
    expect(html).toContain('chat.task.compressionWithoutSummary')
    expect(html).toContain('chat.task.compressionWithoutSummaryHint')
  })

  test('explains when fallback omitted optional tool schemas without dropping history', () => {
    const html = renderToStaticMarkup(<Message
      message={{
        id: 'compression-schema-shed',
        role: 'assistant',
        parts: [{
          type: 'task',
          taskType: 'compression',
          state: 'completed',
          info: {
            stage: 'fallback',
            actions: ['provider_overflow_retry', 'provider_overflow_tool_schemas_shed'],
          },
        }],
      }}
      chainOfThoughtOpen
    />)

    expect(html).toContain('chat.task.toolSchemasShed')
    expect(html).toContain('chat.task.toolSchemasShedHint')
    expect(html).not.toContain('chat.task.compressionWithoutSummaryHint')
  })

  test('renders media URLs, fallbacks, string results, and artifact metadata without file cards', () => {
    const html = renderToStaticMarkup(<Message message={{
      id: 'media-variants',
      role: 'assistant',
      parts: [
        { type: 'media-result', output: { kind: 'media.video', success: true, prompt: 'Clip', status: 'completed', video: { url: '/clip.mp4' } } },
        { type: 'media-result', output: { kind: 'media.video', success: true, prompt: 'Missing clip', status: 'completed' } },
        { type: 'media-result', output: { kind: 'media.video', success: true, prompt: 'Unknown clip', status: 'failed', error: 'Codec failed' } },
        { type: 'media-result', output: { kind: 'media.image', success: true, prompt: '', images: [{ image: { base64: 'abc', format: 'webp' } }, { image: {} }] } },
        { type: 'tool-call', toolCallId: 'json', toolName: 'JSON tool', input: {}, state: 'done' },
        { type: 'tool-result', toolCallId: 'json', toolName: 'JSON tool', output: '{"answer":42}' },
        { type: 'tool-call', toolCallId: 'file', toolName: 'File tool', input: {}, state: 'done' },
        { type: 'tool-result', toolCallId: 'file', toolName: 'File tool', output: { artifacts: [{ url: '/download', filename: 'named.bin', size: 12, contentType: 'application/test' }] } },
      ],
    }} />)

    expect(html).toContain('src="/clip.mp4"')
    expect(html).toContain('controls=""')
    expect(html).toContain('chat.message.videoPreviewUnavailable')
    expect(html).toContain('chat.message.videoUnavailable')
    expect(html).toContain('Codec failed')
    expect(html).toContain('data:image/webp;base64,abc')
    expect(html).toContain('chat.message.generatedImageAlt')
    expect(html).toContain('&quot;answer&quot;:42')
    expect(html).not.toContain('artifacts:named.bin')
    expect(html).toContain('named.bin')
  })

  test('supports custom part rendering and user control boundaries', () => {
    const onSwitchVersion = mock(() => {})
    const renderPart = mock((part: { type: string }, index: number) => <span key={index}>custom:{part.type}:{index}</span>)
    const container = render(<Message
      message={{ id: 'custom-user', role: 'user', versionNumber: 1, versionCount: 2, parts: [{ type: 'text', text: 'Editable' }, { type: 'file', filename: 'notes.txt' }] }}
      renderPart={renderPart}
      onSwitchVersion={onSwitchVersion}
    />)

    expect(container.textContent).toContain('custom:file:0')
    expect(container.textContent).toContain('custom:text:0')
    const versionButtons = [...container.querySelectorAll('button')]
    expect(versionButtons[0].disabled).toBe(true)
    expect(versionButtons[1].disabled).toBe(false)
    act(() => versionButtons[1].click())
    expect(onSwitchVersion).toHaveBeenCalledWith(1)
    expect(container.firstElementChild?.getAttribute('data-role')).toBe('user')
  })

  test('exits edit mode immediately without a send loading state', async () => {
    let finishSave!: () => void
    const onEditMessage = mock(() => new Promise<void>((resolve) => { finishSave = resolve }))
    const container = render(<Message message={{ id: 'edit-keyboard', role: 'user', parts: [{ type: 'text', text: 'Original' }] }} onEditMessage={onEditMessage} />)

    act(() => button(container, 'chat.message.edit').click())
    const textarea = container.querySelector('textarea')!
    act(() => {
      Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value')!.set!.call(textarea, 'Changed')
      textarea.dispatchEvent(new window.Event('input', { bubbles: true }))
    })
    act(() => button(container, 'chat.message.saveEdit').click())

    expect(onEditMessage).toHaveBeenCalledWith('Changed')
    expect(container.querySelector('textarea')).toBeNull()
    expect(button(container, 'chat.message.saveEdit')).toBeUndefined()
    expect(container.querySelector('.animate-spin')).toBeNull()

    await act(async () => finishSave())
  })

  test('opens fenced code previews with a stable payload only after streaming', async () => {
    const onOpenCodePreview = mock(() => {})
    const code = '```xml\n<svg viewBox="0 0 1 1"></svg>\n```'
    const container = render(<Message message={{ id: 'preview', role: 'assistant', parts: [{ type: 'text', text: code, state: 'done' }] }} onOpenCodePreview={onOpenCodePreview} />)

    await act(async () => {})
    expect(container.querySelector('[data-streamdown="code-block-actions"]')?.textContent).toContain('chat.message.openCodePreview')
    act(() => button(container, 'chat.message.openCodePreview').click())
    expect(onOpenCodePreview).toHaveBeenCalledWith({
      id: 'xml:29:<svg viewBox="0 0 1 1"></svg>',
      language: 'xml',
      code: '<svg viewBox="0 0 1 1"></svg>',
      kind: 'svg',
    })

    const streaming = renderToStaticMarkup(<Message message={{ id: 'streaming-preview', role: 'assistant', parts: [{ type: 'text', text: code }] }} isStreaming onOpenCodePreview={onOpenCodePreview} />)
    expect(streaming).not.toContain('chat.message.openCodePreview')
  })

  test('keeps incomplete streaming code pinned to its own scroll bottom', () => {
    const container = render(<Message
      message={{ id: 'streaming-code', role: 'assistant', parts: [{ type: 'text', text: '```typescript\nconst value = 1', state: 'streaming' }] }}
      isStreaming
    />)
    const body = container.querySelector<HTMLElement>('[data-streamdown="code-block-body"]')!
    Object.defineProperty(body, 'scrollHeight', { configurable: true, value: 900 })
    body.scrollTop = 0

    const root = roots.at(-1)!
    act(() => root.render(<Message
      message={{ id: 'streaming-code', role: 'assistant', parts: [{ type: 'text', text: '```typescript\nconst value = 1\nconst value2 = 2', state: 'streaming' }] }}
      isStreaming
    />))

    expect(container.querySelector('[data-chat-code-autoscroll]')).not.toBeNull()
    expect(container.querySelector('[data-streamdown="code-block-body"]')).toBe(body)
    expect(body.scrollTop).toBe(900)
    expect(container.querySelector('[data-chat-code-loading]')).toBeNull()

    Object.defineProperty(body, 'scrollHeight', { configurable: true, value: 1200 })
    body.scrollTop = 200
    act(() => root.render(<Message
      message={{ id: 'streaming-code', role: 'assistant', parts: [{ type: 'text', text: '```typescript\nconst value = 1\nconst value2 = 2\nconst value3 = 3', state: 'streaming' }] }}
      isStreaming
    />))
    expect(container.querySelector('[data-streamdown="code-block-body"]')).toBe(body)
    expect(body.scrollTop).toBe(1200)

    act(() => root.render(<Message
      message={{ id: 'streaming-code', role: 'assistant', parts: [{ type: 'text', text: '```typescript\nconst value = 1\nconst value2 = 2\n```', state: 'streaming' }] }}
      isStreaming
    />))
    expect(container.querySelector('[data-chat-code-autoscroll]')).toBeNull()
  })

  test('keeps Markdown previews available without Streamdown code actions', async () => {
    rendersCodeActions = false
    const onOpenCodePreview = mock(() => {})
    const code = '  ~~~~markdown\n# Preview\n~~~~~\n'
    const container = render(<Message message={{ id: 'markdown-preview', role: 'assistant', parts: [{ type: 'text', text: code, state: 'done' }] }} onOpenCodePreview={onOpenCodePreview} />)

    await act(async () => {})
    const header = container.querySelector('[data-streamdown="code-block-header"]')
    expect(header?.querySelector('[data-chat-code-preview-fallback]')?.textContent).toContain('chat.message.openCodePreview')
    act(() => button(container, 'chat.message.openCodePreview').click())
    expect(onOpenCodePreview).toHaveBeenCalledWith({
      id: 'markdown:9:# Preview',
      language: 'markdown',
      code: '# Preview',
      kind: 'markdown',
    })
  })

  test('keeps empty Markdown fences previewable without Streamdown code actions', async () => {
    rendersCodeActions = false
    const onOpenCodePreview = mock(() => {})
    const code = '```markdown\n```'
    const container = render(<Message message={{ id: 'empty-markdown-preview', role: 'assistant', parts: [{ type: 'text', text: code, state: 'done' }] }} onOpenCodePreview={onOpenCodePreview} />)

    await act(async () => {})
    const header = container.querySelector('[data-streamdown="code-block-header"]')
    expect(header?.querySelector('[data-chat-code-preview-fallback]')).not.toBeNull()
    act(() => button(container, 'chat.message.openCodePreview').click())
    expect(onOpenCodePreview).toHaveBeenCalledWith({
      id: 'markdown:0:',
      language: 'markdown',
      code: '',
      kind: 'markdown',
    })
  })

  test('opens source previews without Streamdown code actions', async () => {
    rendersCodeActions = false
    const onOpenCodePreview = mock(() => {})
    const code = '```python\nprint(1)\n```'
    const container = render(<Message message={{ id: 'source-preview', role: 'assistant', parts: [{ type: 'text', text: code, state: 'done' }] }} onOpenCodePreview={onOpenCodePreview} />)

    await act(async () => {})
    act(() => button(container, 'chat.message.openCodePreview').click())
    expect(onOpenCodePreview).toHaveBeenCalledWith({
      id: 'python:8:print(1)',
      language: 'python',
      code: 'print(1)',
      kind: 'source',
    })
  })

  test('normalizes strong markers and math outside code without altering text markers', () => {
    const html = renderToStaticMarkup(<Message message={{
      id: 'normalized-text',
      role: 'assistant',
      parts: [
        { type: 'source-document', content: 'Only source' },
        { type: 'text', text: '**Bold**suffix [ref:1] (ref:9)\n\\[\\frac{1}{2}\\]\n`[ref:1]`' },
      ],
    }} />)

    expect(html).toContain('&lt;strong&gt;Bold&lt;/strong&gt;suffix')
    expect(html).toContain('[ref:1]')
    expect(html).toContain('(ref:9)')
    expect(html).toContain('$$')
  })
  test('preserves strong Markdown markers inside tables for Streamdown', () => {
    const table = '| 维度 | 你的选择 | 性格倾向 |\n|------|----------|----------|\n| **能量来源** | 独处或与一两个亲密朋友相处 | **内向 (I)** |'
    renderToStaticMarkup(<Message message={{
      id: 'markdown-table',
      role: 'assistant',
      parts: [{ type: 'text', text: table, state: 'done' }],
    }} />)

    expect(lastStreamdownProps.children).toBe(table)
    expect(lastStreamdownProps.children).not.toContain('__')
  })
  test('normalizes strong markers in prose lines that contain a pipe', () => {
    renderToStaticMarkup(<Message message={{
      id: 'pipe-prose',
      role: 'assistant',
      parts: [{ type: 'text', text: '**重要**说明 | details', state: 'done' }],
    }} />)

    expect(lastStreamdownProps.children).toBe('<strong>重要</strong>说明 | details')
  })


  test('renders canonical and legacy known citation markers as inline source cards', () => {
    const legacyCitationMarker = '\ue200cite\ue202web_b2\ue200'
    renderToStaticMarkup(<Message message={{
      id: 'cited-answer',
      role: 'assistant',
      parts: [
        {
          type: 'text',
          text: `Supported claim[[cite:web_b2]] Legacy${legacyCitationMarker} Unknown[[cite:missing]]`,
          state: 'done',
        },
        { type: 'source-url', sourceId: 'web_b2', title: 'News', url: 'https://example.test/news', snippet: 'Latest update' },
      ],
    }} />)

    expect(lastStreamdownProps.children).toBe('Supported claim[1](#clouisle-citation=web_b2) Legacy[1](#clouisle-citation=web_b2) Unknown')
    const CitationLink = (lastStreamdownProps.components as {
      a: React.ComponentType<React.ComponentProps<'a'>>
    }).a
    const card = renderToStaticMarkup(<CitationLink href="#clouisle-citation=web_b2">1</CitationLink>)
    expect(card).toContain('data-citation-id="web_b2"')
    expect(card).toContain('News')
    expect(card).toContain('https://example.test/news')
    expect(card).toContain('Latest update')
    expect(card).toContain('data-new-tab-label="chat.source.opensInNewTab"')
    expect(card).toContain('chat.source.opensInNewTab')

    renderToStaticMarkup(<Message
      isStreaming
      message={{
        id: 'streaming-citation',
        role: 'assistant',
        parts: [{ type: 'text', text: 'Still writing[[cite:web_', state: 'streaming' }],
      }}
    />)
    expect(lastStreamdownProps.children).toBe('Still writing')
  })

  test('opens sandbox artifact Markdown links in the authenticated file preview', () => {
    const onOpenCodePreview = mock(() => {})
    render(<Message
      message={{ id: 'artifact-link', role: 'assistant', parts: [{ type: 'text', text: 'Open artifact' }] }}
      onOpenCodePreview={onOpenCodePreview}
    />)
    const MarkdownLink = lastMarkdownLinkRenderer!
    const artifactUrl = '/api/v1/upload/files/sandbox-artifacts/2026/09/report%20final.txt?download=1'
    const artifactLink = render(<MarkdownLink href={artifactUrl} target="_blank">Open report</MarkdownLink>)
    expect(artifactLink.querySelector('a')?.target).toBe('_blank')
    const click = new window.MouseEvent('click', { bubbles: true, cancelable: true, button: 0 })
    act(() => { artifactLink.querySelector('a')!.dispatchEvent(click) })

    expect(click.defaultPrevented).toBe(true)
    expect(onOpenCodePreview).toHaveBeenCalledWith({
      id: `artifact:${artifactUrl}`,
      kind: 'artifact',
      file: {
        type: 'file',
        filename: 'report final.txt',
        url: artifactUrl,
      },
    })
    expect(lastLinkCheck!(artifactUrl)).toBe(false)
  })

  test('preserves normal navigation for external, non-artifact, and modified artifact links', () => {
    const onOpenCodePreview = mock(() => {})
    render(<Message
      message={{ id: 'ordinary-links', role: 'assistant', parts: [{ type: 'text', text: 'Open links' }] }}
      onOpenCodePreview={onOpenCodePreview}
    />)
    const MarkdownLink = lastMarkdownLinkRenderer!
    const links = [
      { href: 'https://example.test/report.txt', ctrlKey: false },
      { href: '/api/v1/upload/files/documents/2026/09/report.txt', ctrlKey: false },
      { href: '/api/v1/upload/files/sandbox-artifacts/2026/09/report.txt', ctrlKey: true },
    ]

    for (const { href, ctrlKey } of links) {
      const linkContainer = render(<MarkdownLink href={href}>Open link</MarkdownLink>)
      const click = new window.MouseEvent('click', {
        bubbles: true,
        cancelable: true,
        button: 0,
        ctrlKey,
      })
      act(() => { linkContainer.querySelector('a')!.dispatchEvent(click) })
      expect(click.defaultPrevented).toBe(false)
    }

    expect(onOpenCodePreview).not.toHaveBeenCalled()
  })

  test('copies full message text and reports clipboard failures', async () => {
    const writeText = mock(async () => {})
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } })
    const container = render(<Message message={{ id: 'copy', role: 'assistant', parts: [{ type: 'text', text: 'Answer[[cite:web_b2]]' }] }} />)

    await act(async () => button(container, 'chat.message.copy').click())
    expect(writeText).toHaveBeenCalledWith('Answer')
    expect(button(container, 'chat.message.copied')).not.toBeNull()

    const error = new Error('denied')
    const consoleError = mock(() => {})
    console.error = consoleError
    writeText.mockImplementationOnce(async () => { throw error })
    await act(async () => button(container, 'chat.message.copied').click())
    expect(consoleError).toHaveBeenCalledWith('Failed to copy:', error)
  })

  test('speaks normalized text, highlights sentence boundaries, and stops accessibly', async () => {
    type TestUtterance = {
      text: string
      lang: string
      voice?: SpeechSynthesisVoice
      onboundary?: (event: { charIndex: number }) => void
      onend?: () => void
      onerror?: () => void
    }
    class Utterance {
      text: string
      lang = ''
      constructor(text: string) { this.text = text }
    }
    const voice = { lang: 'en-GB' } as SpeechSynthesisVoice
    const speak = mock((_value: TestUtterance) => {})
    const cancel = mock(() => {})
    const addEventListener = mock(() => {})
    const removeEventListener = mock(() => {})
    Object.assign(window, {
      SpeechSynthesisUtterance: Utterance,
      speechSynthesis: { speak, cancel, getVoices: () => [voice], addEventListener, removeEventListener },
    })
    ;(globalThis as typeof globalThis & { SpeechSynthesisUtterance: typeof Utterance }).SpeechSynthesisUtterance = Utterance
    const onRequestScrollIntoView = mock(() => {})
    const container = render(<Message
      message={{ id: 'speech', role: 'assistant', parts: [{ type: 'text', text: '# Dr. Smith has **one** item. Next item! `code` 🎉[[cite:web_b2]]' }] }}
      onRequestScrollIntoView={onRequestScrollIntoView}
    />)
    await act(async () => {})

    expect(button(container, 'chat.message.listen').disabled).toBe(false)
    act(() => button(container, 'chat.message.listen').click())
    const utterance = speak.mock.calls[0][0]
    expect(utterance.text).toBe('Dr. Smith has one item. Next item! code')
    expect(utterance.lang).toBe('en-GB')
    expect(speak).toHaveBeenCalledTimes(1)
    expect(onRequestScrollIntoView).toHaveBeenCalledTimes(1)
    expect(button(container, 'chat.message.stopListening')).not.toBeNull()

    act(() => { utterance.onboundary?.({ charIndex: 24 }) })
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)) })
    expect(utterance.text.slice(24, 34)).toBe('Next item!')
    act(() => button(container, 'chat.message.stopListening').click())
    expect(cancel).toHaveBeenCalledTimes(2)
    expect(button(container, 'chat.message.listen')).not.toBeNull()

    act(() => button(container, 'chat.message.listen').click())
    act(() => { utterance.onerror?.() })
    expect(button(container, 'chat.message.listen')).not.toBeNull()
  })

  test('classifies every previewable fence and falls back to source', async () => {
    const onOpenCodePreview = mock(() => {})
    const cases = [
      ['mermaid', 'graph TD', 'mermaid'],
      ['html', '<main />', 'html'],
      ['css', 'body {}', 'css'],
      ['javascript', 'alert(1)', 'javascript'],
      ['markdown', '# title', 'markdown'],
      ['python', 'print(1)', 'source'],
      ['', 'plain', 'source'],
    ] as const

    for (const [language, code, kind] of cases) {
      const container = render(<Message
        message={{ id: `preview-${language}`, role: 'assistant', parts: [{ type: 'text', text: `\`\`\`${language}\n${code}\n\`\`\``, state: 'done' }] }}
        onOpenCodePreview={onOpenCodePreview}
      />)
      await act(async () => {})
      const trigger = kind === 'mermaid'
        ? container.querySelector<HTMLButtonElement>('[data-chat-mermaid-block]')!
        : button(container, 'chat.message.openCodePreview')
      act(() => trigger.click())
      expect(onOpenCodePreview.mock.calls.at(-1)?.[0].kind).toBe(kind)
    }
  })

  test('renders completed mermaid fences as a preview card', async () => {
    const onOpenCodePreview = mock(() => {})
    const container = render(<Message
      message={{ id: 'mermaid-inline', role: 'assistant', parts: [{ type: 'text', text: '```mermaid\n---\ntitle: Order flow\n---\nflowchart TD\n  A-->B\n```', state: 'done' }] }}
      onOpenCodePreview={onOpenCodePreview}
    />)
    await act(async () => {})

    expect(container.querySelector('[data-chat-mermaid-block]')).not.toBeNull()
    expect(container.textContent).toContain('Order flow')
    expect(container.textContent).toContain('mermaidDiagramTypes.flowchart')
    act(() => container.querySelector<HTMLButtonElement>('[data-chat-mermaid-block]')!.click())
    expect(onOpenCodePreview).toHaveBeenCalledWith(expect.objectContaining({ kind: 'mermaid' }))
  })

  test('uses a fence title for mermaid and other code blocks', async () => {
    const mermaid = render(<Message
      message={{ id: 'mermaid-fence-title', role: 'assistant', parts: [{ type: 'text', text: '```mermaid title="Publish flow"\nflowchart TD\n  A-->B\n```', state: 'done' }] }}
      onOpenCodePreview={mock(() => {})}
    />)
    await act(async () => {})
    expect(mermaid.textContent).toContain('Publish flow')

    const code = render(<Message
      message={{ id: 'code-fence-title', role: 'assistant', parts: [{ type: 'text', text: '```tsx title="App.tsx"\nexport const App = () => null\n```', state: 'done' }] }}
      onOpenCodePreview={mock(() => {})}
    />)
    await act(async () => {})
    expect(code.querySelector('[data-chat-code-title]')?.textContent).toBe('App.tsx')
    expect(code.querySelector('[data-chat-code-language]')?.textContent).toBe('TSX')
    expect(code.querySelector('[data-streamdown="code-block-header"] > span')?.hasAttribute('hidden')).toBe(true)
  })

  test('loads authenticated markdown images and blocks unsafe sources', async () => {
    render(<Message message={{ id: 'image-renderer', role: 'assistant', parts: [{ type: 'text', text: 'image' }] }} />)
    const components = lastStreamdownProps.components as { img: React.ComponentType<React.ComponentProps<'img'>> }
    const createObjectURL = mock(() => 'blob:secured')
    const fetchMock = mock(async () => ({ ok: true, blob: async () => new Blob(['image']) }))
    Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: createObjectURL })
    Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: mock(() => {}) })
    globalThis.fetch = fetchMock as unknown as typeof fetch
    localStorage.setItem('access_token', 'secret')

    const secured = render(React.createElement(components.img, { src: '/api/v1/files/one', alt: 'Secured image' }))
    expect(secured.textContent).toContain('Secured image')
    await act(async () => { await Promise.resolve(); await Promise.resolve() })
    expect(secured.querySelector('img')?.getAttribute('src')).toBe('blob:secured')
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/files/one', { headers: { Authorization: 'Bearer secret' } })
    act(() => button(secured, 'chat.message.openCodePreview: Secured image').click())
    expect(openLightbox).toHaveBeenCalledWith('blob:secured', 'Secured image')

    const blocked = render(React.createElement(components.img, { src: 'javascript:alert(1)', alt: 'Blocked image' }))
    expect(blocked.textContent).toContain('Blocked image')
    const vbscript = render(React.createElement(components.img, { src: 'vbscript:alert(1)', alt: 'Blocked vbscript image' }))
    expect(vbscript.textContent).toContain('Blocked vbscript image')
    const external = render(React.createElement(components.img, { src: 'https://example.test/image.png', alt: 'External image' }))
    expect(external.querySelector('img')?.getAttribute('loading')).toBe('lazy')
  })

  test('checks same-origin links and exposes safety-modal decisions', () => {
    renderToStaticMarkup(<Message message={{ id: 'links', role: 'assistant', parts: [{ type: 'text', text: 'links' }] }} />)
    const linkSafety = lastStreamdownProps.linkSafety as {
      onLinkCheck: (url: string) => boolean
      renderModal: (props: { url: string; isOpen: boolean; onClose: () => void; onConfirm: () => void }) => React.ReactNode
    }
    expect(linkSafety.onLinkCheck('/safe')).toBe(true)
    expect(linkSafety.onLinkCheck('https://other.test/path')).toBe(false)
    expect(linkSafety.onLinkCheck('javascript:bad')).toBe(false)

    const onClose = mock(() => {})
    const onConfirm = mock(() => {})
    render(<>{linkSafety.renderModal({ url: 'https://other.test/path', isOpen: true, onClose, onConfirm })}</>)
    expect(document.body.textContent).toContain('https://other.test/path')
    act(() => button(document.body, 'chat.message.linkSafetyCancel').click())
    expect(onClose).toHaveBeenCalledTimes(1)
    act(() => button(document.body, 'chat.message.linkSafetyContinue').click())
    expect(onConfirm).toHaveBeenCalledTimes(1)
    expect(onClose).toHaveBeenCalledTimes(2)
  })

  test('renders remaining task, media-error, and math normalization branches', () => {
    const html = renderToStaticMarkup(<Message message={{
      id: 'remaining-branches',
      role: 'assistant',
      parts: [
        { type: 'task', taskType: 'rag', state: 'running' },
        { type: 'task', taskType: 'compression', state: 'running' },
        { type: 'task', taskType: 'compression', state: 'running' },
        { type: 'task', taskType: 'generating', state: 'running' },
        { type: 'media-result', output: { kind: 'media.image', success: false, prompt: 'bad', images: [], error: 'image failed' } },
        { type: 'media-result', output: { kind: 'media.video', success: false, prompt: 'bad', error: 'video failed' } },
        { type: 'text', text: '\\frac{a}{b}=1\nplain [words]\ninline (\\sqrt{x})\n$$\n\\sum x\n$$' },
      ],
    }} />)
    expect(html).toContain('chat.task.searchingKnowledge')
    expect(html).toContain('chat.task.compressingContext')
    expect(html).toContain('chat.task.compressingContext')
    expect(html).not.toContain('chat.task.generating')
    expect(html).toContain('image failed')
    expect(html).toContain('video failed')
    expect(html).toContain('$')
  })

  test('executes Streamdown safety, rendering, and highlighting integration hooks', async () => {
    const container = render(<Message message={{ id: 'hooks', role: 'assistant', parts: [{ type: 'text', text: 'hook text' }] }} />)
    const plugins = lastStreamdownProps.plugins as {
      code: {
        supportsLanguage: (language: string) => boolean
        getSupportedLanguages: () => string[]
        getThemes: () => string[]
        highlight: (options: { language: string; code: string; themes: string[] }, callback: (value: unknown) => void) => null
      }
    }
    expect(plugins.code.supportsLanguage('javascript')).toBe(true)
    expect(plugins.code.supportsLanguage('unknown')).toBe(false)
    expect(plugins.code.getSupportedLanguages()).toEqual(['javascript'])
    expect(plugins.code.getThemes()).toEqual(['github-light', 'github-dark'])
    expect(plugins.code.highlight({ language: 'unknown', code: '', themes: [] }, () => {})).toBeNull()
    const highlighted = mock(() => {})
    plugins.code.highlight({ language: 'javascript', code: 'const a = 1', themes: ['light', 'dark'] }, highlighted)
    await act(async () => { await Promise.resolve() })
    expect(codeToTokens).toHaveBeenCalledTimes(1)
    expect(highlighted).toHaveBeenCalledTimes(1)
    codeToTokens.mockImplementationOnce(async () => { throw new Error('highlight failed') })
    plugins.code.highlight({ language: 'javascript', code: 'bad code', themes: ['light', 'dark'] }, highlighted)
    await act(async () => { await Promise.resolve() })
    expect(highlighted).toHaveBeenCalledTimes(1)

    const components = lastStreamdownProps.components as {
      p: React.ComponentType<React.ComponentProps<'p'> & { node?: { children?: Array<{ tagName?: string; type?: string }> } }>
    }
    expect(renderToStaticMarkup(React.createElement(components.p, null, 'plain'))).toStartWith('<p')
    expect(renderToStaticMarkup(React.createElement(components.p, { node: { children: [{ type: 'element', tagName: 'img' }] } }, 'image'))).toStartWith('<div')
    expect(renderToStaticMarkup(React.createElement(components.p, null, <div>block</div>))).toStartWith('<div')

    const linkSafety = lastStreamdownProps.linkSafety as { renderModal: (props: { url: string; isOpen: boolean; onClose: () => void; onConfirm: () => void }) => React.ReactNode }
    expect(renderToStaticMarkup(<>{linkSafety.renderModal({ url: '/closed', isOpen: false, onClose: () => {}, onConfirm: () => {} })}</>)).toBe('')
    const onClose = mock(() => {})
    render(<>{linkSafety.renderModal({ url: '/open', isOpen: true, onClose, onConfirm: () => {} })}</>)
    act(() => (lastDialogProps.onOpenChange as (open: boolean) => void)(false))
    expect(onClose).toHaveBeenCalledTimes(1)
    expect(container.textContent).toContain('hook text')
  })

  test('shows authenticated image failures and isolates cached assets by credential', async () => {
    render(<Message message={{ id: 'image-hooks', role: 'assistant', parts: [{ type: 'text', text: 'image' }] }} />)
    const components = lastStreamdownProps.components as { img: React.ComponentType<React.ComponentProps<'img'>> }
    globalThis.fetch = mock(async () => ({ ok: false })) as unknown as typeof fetch
    localStorage.removeItem('access_token')
    const failed = render(React.createElement(components.img, { src: '/api/v1/files/failure', alt: 'Unavailable image' }))
    await act(async () => { await Promise.resolve(); await Promise.resolve() })
    expect(failed.textContent).toContain('Unavailable image')

    const isolated = render(React.createElement(components.img, { src: '/api/v1/files/one', alt: 'Cached image' }))
    await act(async () => { await Promise.resolve(); await Promise.resolve() })
    expect(isolated.querySelector('img')).toBeNull()
    expect(isolated.textContent).toContain('Cached image')
  })

  test('normalizes empty and invalid math while preserving code blocks', () => {
    const html = renderToStaticMarkup(<Message message={{ id: 'math-edges', role: 'assistant', parts: [{
      type: 'text',
      text: '`**code**suffix`\n[plain words]\n(plain words)\n\\(\\cos{x}\\)\n\n',
    }] }} />)
    expect(html).toContain('`**code**suffix`')
    expect(html).toContain('[plain words]')
    expect(html).toContain('(plain words)')
    expect(html).toContain('$\\cos{x}$')
  })

  test('keeps math out of fenced and indented code', () => {
    renderToStaticMarkup(<Message message={{ id: 'math-code-fences', role: 'assistant', parts: [{
      type: 'text',
      state: 'done',
      text: '中文公式 \\(x^2\\)\n\n~~~tex\n\\(tilde\\)\n~~~\n\n```tex\n\\(backtick\\)\n```\n\n    \\(indented\\)\n\n结束 \\(y\\)',
    }] }} />)

    expect(lastStreamdownProps.children).toBe('中文公式 $x^2$\n\n~~~tex\n\\(tilde\\)\n~~~\n\n```tex\n\\(backtick\\)\n```\n\n    \\(indented\\)\n\n结束 $y$')
  })

  test('scopes list indentation to its blockquote container', () => {
    renderToStaticMarkup(<Message message={{ id: 'quote-after-list', role: 'assistant', parts: [{
      type: 'text',
      state: 'done',
      text: '- item\n\n>     \\(x\\)',
    }] }} />)

    expect(lastStreamdownProps.children).toBe('- item\n\n>     \\(x\\)')

    renderToStaticMarkup(<Message message={{ id: 'quote-list-continuation', role: 'assistant', parts: [{
      type: 'text',
      state: 'done',
      text: '> - item\n>\n>     \\(x\\)',
    }] }} />)

    expect(lastStreamdownProps.children).toBe('> - item\n>\n>     $x$')
  })

  test('recognizes code fences on list marker and continuation lines', () => {
    renderToStaticMarkup(<Message message={{ id: 'list-marker-fence', role: 'assistant', parts: [{
      type: 'text',
      state: 'done',
      text: '- ~~~tex\n  \\(x\\)\n  ~~~\n\n  \\(y\\)',
    }] }} />)

    expect(lastStreamdownProps.children).toBe('- ~~~tex\n  \\(x\\)\n  ~~~\n\n  $y$')

    renderToStaticMarkup(<Message message={{ id: 'list-continuation-fence', role: 'assistant', parts: [{
      type: 'text',
      state: 'done',
      text: '- item\n\n  ~~~tex\n  \\(x\\)\n  ~~~\n\n  \\(y\\)',
    }] }} />)

    expect(lastStreamdownProps.children).toBe('- item\n\n  ~~~tex\n  \\(x\\)\n  ~~~\n\n  $y$')
  })

  test('keeps display math inside its blockquote container', () => {
    renderToStaticMarkup(<Message message={{ id: 'quoted-display-math', role: 'assistant', parts: [{
      type: 'text',
      state: 'done',
      text: '> \\[x\\]',
    }] }} />)

    expect(lastStreamdownProps.children).toBe('> $$\n> x\n> $$')

    renderToStaticMarkup(<Message message={{ id: 'multiline-quoted-display-math', role: 'assistant', parts: [{
      type: 'text',
      state: 'done',
      text: '> \\[\n> x + y\n> \\]',
    }] }} />)

    expect(lastStreamdownProps.children).toBe('> $$\n> x + y\n> $$')

    renderToStaticMarkup(<Message message={{ id: 'quoted-bare-display-math', role: 'assistant', parts: [{
      type: 'text',
      state: 'done',
      text: '> [\\frac{1}{2}]',
    }] }} />)

    expect(lastStreamdownProps.children).toBe('> $$\n> \\frac{1}{2}\n> $$')

    renderToStaticMarkup(<Message message={{ id: 'root-display-math', role: 'assistant', parts: [{
      type: 'text',
      state: 'done',
      text: '\\[x\\]',
    }] }} />)

    expect(lastStreamdownProps.children).toBe('\n\n$$\nx\n$$')
  })

  test('keeps bracket formula lines inside quoted display math untouched', () => {
    renderToStaticMarkup(<Message message={{ id: 'quoted-dollar-display-bracket', role: 'assistant', parts: [{
      type: 'text',
      state: 'done',
      text: '> $$\n> [\\frac{1}{2}]\n> $$\n>\n> [\\frac{3}{4}]',
    }] }} />)

    expect(lastStreamdownProps.children).toBe(
      '> $$\n> [\\frac{1}{2}]\n> $$\n>\n> $$\n> \\frac{3}{4}\n> $$',
    )

    renderToStaticMarkup(<Message message={{ id: 'quoted-escaped-display-bracket', role: 'assistant', parts: [{
      type: 'text',
      state: 'done',
      text: '> \\[\n> [\\frac{1}{2}]\n> \\]',
    }] }} />)

    expect(lastStreamdownProps.children).toBe('> $$\n> [\\frac{1}{2}]\n> $$')
  })

  test('matches inline code within each paragraph and keeps list continuation citations', () => {
    renderToStaticMarkup(<Message
      message={{
        id: 'paragraph-and-list-boundaries',
        role: 'assistant',
        parts: [
          {
            type: 'text',
            state: 'done',
            text: 'First `\n\nSee \\(x\\) [[cite:src]] `\n\n1. First\n\n    More [[cite:list_src]]',
          },
          { type: 'source-url', sourceId: 'src', url: 'https://example.test/src' },
          { type: 'source-url', sourceId: 'list_src', url: 'https://example.test/list' },
        ],
      }}
    />)

    expect(lastStreamdownProps.children).toBe(
      'First `\n\nSee $x$ [1](#clouisle-citation=src) `\n\n1. First\n\n    More [2](#clouisle-citation=list_src)',
    )
  })

  test('keeps inline code across soft line breaks and protects quoted code fences', () => {
    renderToStaticMarkup(<Message message={{
      id: 'soft-break-and-quote',
      role: 'assistant',
      parts: [{ type: 'text', state: 'done', text: '> ~~~tex\n> \\(x\\)\n> ~~~\n\n> \\(y\\)' }],
    }} />)

    expect(lastStreamdownProps.children).toBe('> ~~~tex\n> \\(x\\)\n> ~~~\n\n> $y$')

    renderToStaticMarkup(<Message message={{
      id: 'soft-break',
      role: 'assistant',
      parts: [{ type: 'text', state: 'done', text: 'Before `\\(code\nspan\\)` and \\(prose\\)' }],
    }} />)
    expect(lastStreamdownProps.children).toBe('Before `\\(code\nspan\\)` and $prose$')
  })

  test('renders literal citation markers and normalizes math when citation processing is off', () => {
    renderToStaticMarkup(<TextWithCitations
      text={'Literal `[[cite:example]]` and [[cite:prose]] with \\(x\\)'}
      sources={[]}
      processCitations={false}
    />)

    expect(lastStreamdownProps.children).toBe(
      'Literal `[[cite:example]]` and [[cite:prose]] with $x$',
    )
  })

  test('highlights the actively spoken plain-text sentence and clears it on completion', async () => {
    type TestUtterance = { onboundary?: (event: { charIndex: number }) => void; onend?: () => void }
    class Utterance {}
    const speak = mock((_value: TestUtterance) => {})
    Object.assign(window, {
      SpeechSynthesisUtterance: Utterance,
      speechSynthesis: {
        speak,
        cancel: mock(() => {}),
        getVoices: () => [],
        addEventListener: mock(() => {}),
        removeEventListener: mock(() => {}),
      },
    })
    ;(globalThis as typeof globalThis & { SpeechSynthesisUtterance: typeof Utterance }).SpeechSynthesisUtterance = Utterance
    const container = render(<Message message={{ id: 'speech-highlight', role: 'assistant', parts: [{ type: 'text', text: 'First sentence. Second sentence!' }] }} />)
    await act(async () => {})
    act(() => button(container, 'chat.message.listen').click())
    const utterance = speak.mock.calls[0][0]
    act(() => { utterance.onboundary?.({ charIndex: 16 }) })
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)) })
    expect(container.querySelector('mark[data-speech-highlight="true"]')?.textContent).toBe('Second sentence!')
    act(() => { utterance.onend?.() })
    expect(container.querySelector('mark[data-speech-highlight="true"]')).toBeNull()
  })

  test('rerenders when each memoized public prop changes', () => {
    const message = { id: 'memo', role: 'assistant' as const, parts: [{ type: 'text' as const, text: 'memo' }] }
    const container = document.body.appendChild(document.createElement('div'))
    const root = createRoot(container)
    roots.push(root)
    const base = { message }
    const variants = [
      { isStreaming: true }, { renderPart: () => <span>custom</span> }, { showCopy: false }, { showFeedback: true },
      { onRegenerate: () => {} }, { onEditMessage: async () => {} }, { onFeedback: () => {} }, { onSwitchVersion: () => {} },
      { onOpenCodePreview: () => {} }, { hideToolCalls: true }, { chainOfThoughtOpen: true },
      { onChainOfThoughtOpenChange: () => {} }, { onRequestScrollIntoView: () => {} }, { className: 'changed' },
    ]
    act(() => root.render(<Message {...base} />))
    for (const variant of variants) {
      act(() => root.render(<Message {...base} {...variant} />))
      act(() => root.render(<Message {...base} />))
    }
    expect(container.textContent).toContain('memo')
  })

  test('renders truncated notice and regenerate action when an empty round is truncated', () => {
    const onRegenerate = mock(() => {})
    const container = render(
      <Message
        message={{ id: 'truncated-empty', role: 'assistant', parts: [{ type: 'truncated' }] }}
        onRegenerate={onRegenerate}
      />,
    )
    expect(container.textContent).toContain('chat.message.outputTruncated')
    const regenerate = button(container, 'chat.message.regenerate')
    expect(regenerate).toBeTruthy()
    act(() => regenerate.click())
    expect(onRegenerate).toHaveBeenCalledTimes(1)
  })

  test('renders interleaved narrative text outside trace groups with per-group semantic summary headers', async () => {
    const writeText = mock(async (_text: string) => {})
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText },
      configurable: true,
    })

    const container = render(
      <Message
        chainOfThoughtOpen
        message={{
          id: 'semantic-trace-msg',
          role: 'assistant',
          metadata: { timing: { first_token_ms: 400, duration_ms: 12000, tokens_per_second: null } },
          parts: [
            { type: 'text', text: 'Let me inspect the repository first.', state: 'done' },
            {
              type: 'tool-call',
              toolCallId: 'c1',
              toolName: 'bash',
              input: { command: 'rg kernel docs/', description: 'Searched for kernel version references' },
              state: 'done',
            },
            { type: 'tool-result', toolCallId: 'c1', toolName: 'bash', output: 'ok' },
            { type: 'text', text: 'Now reading the sandbox doc.', state: 'done' },
            {
              type: 'tool-call',
              toolCallId: 'c2',
              toolName: 'read',
              input: { path: '/workspace/docs/code-sandbox.md', start_line: 140, end_line: 232 },
              state: 'done',
            },
            { type: 'tool-result', toolCallId: 'c2', toolName: 'read', output: 'lines' },
            {
              type: 'tool-call',
              toolCallId: 'c3',
              toolName: 'bash',
              input: { command: 'false', description: 'Verify broken check' },
              state: 'error',
            },
            { type: 'tool-result', toolCallId: 'c3', toolName: 'bash', output: 'err', isError: true },
            { type: 'text', text: 'Final concise answer.', state: 'done' },
          ],
        }}
      />,
    )

    const traces = [...container.querySelectorAll('[data-chat-thought-process="true"]')]
    expect(traces).toHaveLength(2)
    expect(traces[0].querySelector('h3')?.textContent).toBe(
      'chat.reasoning.summaryRanCommands count=1',
    )
    expect(traces[1].querySelector('h3')?.textContent).toBe(
      'chat.reasoning.summaryRanCommands count=1chat.reasoning.summaryListSeparatorchat.reasoning.summaryReadFiles count=1chat.reasoning.summaryListSeparatorchat.reasoning.summaryFailed count=1',
    )
    expect(traces[0].textContent).toContain('Searched for kernel version references')
    expect(traces[1].textContent).toContain('chat.reasoning.stepReadFileRange file=code-sandbox.md start=140 end=232')
    expect(traces[1].textContent).toContain('chat.reasoning.stepFailedSuffix label=Verify broken check')

    expect(traces[0].textContent).not.toContain('Let me inspect the repository first.')
    expect(traces[1].textContent).not.toContain('Now reading the sandbox doc.')
    expect(container.textContent).toContain('Let me inspect the repository first.')
    expect(container.textContent).toContain('Now reading the sandbox doc.')
    expect(container.textContent).toContain('Final concise answer.')

    await act(async () => {
      button(container, 'chat.message.copy').click()
    })
    expect(writeText).toHaveBeenCalledWith(
      'Let me inspect the repository first.\nNow reading the sandbox doc.\nFinal concise answer.',
    )
  })

  test('shows live elapsed duration on the outer trace header while processing and clears it on completion', () => {
    const container = document.body.appendChild(document.createElement('div'))
    const root = createRoot(container)
    roots.push(root)
    const startedAt = new Date(Date.now() - 4200)

    act(() => {
      root.render(
        <Message
          isStreaming
          message={{
            id: 'live-elapsed',
            role: 'assistant',
            createdAt: startedAt,
            parts: [{ type: 'reasoning', text: 'Working...', state: 'streaming' }],
          }}
        />,
      )
    })

    const elapsed = container.querySelector('[data-thought-elapsed="true"]')
    expect(elapsed).not.toBeNull()
    expect(elapsed?.textContent).toContain('chat.reasoning.durationSeconds seconds=')

    act(() => {
      root.render(
        <Message
          isStreaming={false}
          message={{
            id: 'live-elapsed',
            role: 'assistant',
            createdAt: startedAt,
            metadata: { timing: { first_token_ms: 400, duration_ms: 5000, tokens_per_second: null } },
            parts: [
              { type: 'reasoning', text: 'Working...', state: 'done', duration: 5000 },
              { type: 'text', text: 'Done.', state: 'done' },
            ],
          }}
        />,
      )
    })

    expect(container.querySelector('[data-thought-elapsed="true"]')).toBeNull()
    expect(container.querySelector('h3')?.textContent).toBe(
      'chat.reasoning.workedFor duration=chat.reasoning.durationSeconds seconds=5',
    )
  })

  test('renders markdown anchor links with primary underline styling', () => {
    render(
      <Message
        message={{
          id: 'markdown-anchor',
          role: 'assistant',
          parts: [{ type: 'text', text: '下载：[Clouisle.pptx](/api/v1/upload/files/sandbox-artifacts/1/Clouisle.pptx)', state: 'done' }],
        }}
      />,
    )
    const Anchor = (lastStreamdownProps.components as {
      a: React.ComponentType<React.ComponentProps<'a'>>
    }).a
    const html = renderToStaticMarkup(
      <Anchor href="/api/v1/upload/files/sandbox-artifacts/1/Clouisle.pptx">
        Clouisle.pptx
      </Anchor>,
    )
    expect(html).toContain('text-primary')
    expect(html).toContain('underline')
    expect(html).toContain('Clouisle.pptx')
  })

  test('keeps preserved narration copyable after error and stops elapsed clock on terminal stopped state', () => {
    const erroredContainer = render(
      <Message
        message={{
          id: 'errored-with-narration',
          role: 'assistant',
          metadata: { isError: true, errorMessage: 'Boom', preservedPartialProgress: true },
          parts: [
            { type: 'text', text: 'Working on step 1.', state: 'done' },
            { type: 'tool-call', toolCallId: 't1', toolName: 'bash', input: { command: 'ls' }, state: 'error' },
          ],
        }}
      />,
    )
    const copyBtn = button(erroredContainer, 'chat.message.copy')
    expect(copyBtn.disabled).toBe(false)

    const stoppedContainer = render(
      <Message
        isStreaming={false}
        message={{
          id: 'stopped-pending-ask-user',
          role: 'assistant',
          createdAt: new Date(Date.now() - 3000),
          metadata: { isStopped: true },
          parts: [
            { type: 'tool-call', toolCallId: 'ask-1', toolName: 'ask_user', input: { question: 'Continue?' }, state: 'pending' },
            { type: 'stopped' },
          ],
        }}
      />,
    )
    expect(stoppedContainer.querySelector('[data-thought-elapsed="true"]')).toBeNull()
    expect(stoppedContainer.querySelector('[data-streaming="false"]')).not.toBeNull()
    expect(stoppedContainer.querySelector('[data-thought-header="true"]')?.getAttribute('data-thought-has-icon')).toBe('false')
  })
})
