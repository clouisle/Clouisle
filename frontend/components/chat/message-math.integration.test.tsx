import { describe, expect, mock, test } from 'bun:test'
import { Window } from 'happy-dom'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'

const window = new Window({ url: 'http://localhost' })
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

const Icon = (props: React.ComponentProps<'svg'>) => <svg {...props} />

mock.module('@/lib/i18n', () => ({
  useLocale: () => 'en-US',
  useTranslations: (namespace?: string) => (key: string) => `${namespace ? `${namespace}.` : ''}${key}`,
}))
mock.module('lucide-react', () => ({
  AlertCircle: Icon,
  AlertTriangle: Icon,
  ArrowDown: Icon,
  ArrowUp: Icon,
  Brain: Icon,
  BookOpen: Icon,
  Calculator: Icon,
  ChartColumn: Icon,
  Check: Icon,
  ChevronDown: Icon,
  ChevronLeft: Icon,
  ChevronRight: Icon,
  ChevronRightIcon: Icon,
  ChevronUp: Icon,
  Clock3: Icon,
  Code2: Icon,
  Copy: Icon,
  Download: Icon,
  Eye: Icon,
  FileAudio: Icon,
  FileCode: Icon,
  FileIcon: Icon,
  FileImage: Icon,
  FilePen: Icon,
  FileText: Icon,
  FileType: Icon,
  FileVideo: Icon,
  FolderOpen: Icon,
  Globe: Icon,
  ImageIcon: Icon,
  Link: Icon,
  Loader2: Icon,
  MessageSquare: Icon,
  Package: Icon,
  Pencil: Icon,
  RefreshCw: Icon,
  Search: Icon,
  SearchIcon: Icon,
  SparklesIcon: Icon,
  Square: Icon,
  StopCircle: Icon,
  Terminal: Icon,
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
mock.module('@/components/ui/popover', () => ({
  Popover: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  PopoverContent: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  PopoverTrigger: ({ render }: { render: React.ReactNode }) => <>{render}</>,
}))
mock.module('@/components/ui/tooltip', () => ({
  Tooltip: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  TooltipContent: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  TooltipTrigger: ({ render }: { render: React.ReactNode }) => <>{render}</>,
}))
mock.module('@/components/ui/dialog', () => ({
  Dialog: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  DialogContent: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  DialogHeader: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  DialogTitle: ({ children }: { children: React.ReactNode }) => <h2>{children}</h2>,
}))
mock.module('@/components/ui/button', () => ({
  Button: ({ children, ...props }: React.ComponentProps<'button'>) => <button type="button" {...props}>{children}</button>,
}))
const Textarea = React.forwardRef<HTMLTextAreaElement, React.ComponentProps<'textarea'>>(function Textarea({ onChange, ...props }, ref) {
  return <textarea ref={ref} {...props} onInput={onChange} />
})
mock.module('@/components/ui/textarea', () => ({ Textarea }))
mock.module('@/components/ai-elements/message', () => ({
  Message: ({ children }: { children: React.ReactNode }) => <article>{children}</article>,
  MessageAction: ({ children, tooltip, ...props }: React.ComponentProps<'button'> & { tooltip: string }) => <button type="button" aria-label={tooltip} {...props}>{children}</button>,
  MessageActions: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  MessageAttachment: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  MessageAttachments: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  MessageContent: ({ children }: { children: React.ReactNode }) => <section>{children}</section>,
}))
mock.module('@/components/ai-elements/chain-of-thought', () => ({
  ChainOfThought: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  ChainOfThoughtContent: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  ChainOfThoughtHeader: ({ title }: { title: string }) => <h3>{title}</h3>,
  ChainOfThoughtStep: ({ children }: { children?: React.ReactNode }) => <div>{children}</div>,
}))
mock.module('@/components/ai-elements/tool', () => ({
  Tool: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  ToolContent: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  ToolHeader: ({ title }: { title: string }) => <h4>{title}</h4>,
  ToolInput: ({ input }: { input: unknown }) => <pre>{JSON.stringify(input)}</pre>,
  ToolOutput: ({ output }: { output?: unknown }) => <pre>{JSON.stringify(output)}</pre>,
}))
mock.module('@/components/ai-elements/inline-citation', () => ({
  InlineCitation: ({ children }: { children: React.ReactNode }) => <span>{children}</span>,
  InlineCitationCard: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  InlineCitationCardBody: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  InlineCitationCardTrigger: ({ label }: { label?: React.ReactNode }) => <button type="button">{label}</button>,
  InlineCitationQuote: ({ children }: { children: React.ReactNode }) => <blockquote>{children}</blockquote>,
  InlineCitationSource: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
}))
mock.module('./image-lightbox', () => ({
  ImageLightbox: () => null,
  useLightbox: () => ({ isOpen: false, imageSrc: '', imageAlt: '', openLightbox: mock(() => {}), closeLightbox: mock(() => {}) }),
}))
mock.module('./message-parts', () => ({
  SourceContent: ({ sources }: { sources: Array<{ sourceId?: string }> }) => <aside>sources:{sources.length}</aside>,
}))
mock.module('shiki', () => ({
  bundledLanguages: { tex: {}, python: {} },
  codeToTokens: async () => ({ tokens: [] }),
}))

// Dynamic imports are required so Bun module mocks are registered before the
// real Streamdown/KaTeX consumer modules evaluate.
const { ConversationMessageList } = await import('./conversation-message-list')
const { Message } = await import('./message')

function countKatex(html: string) {
  return (html.match(/class="katex"/g) ?? []).length
}

describe('model reply Markdown math rendering', () => {
  test('renders screenshot formulas in document agent conversation replies', () => {
    const html = renderToStaticMarkup(
      <ConversationMessageList
        messages={[{
          id: 'document-agent-reply',
          role: 'assistant',
          parts: [{
            type: 'text',
            text: '错误率约 $1\\times10^{-6}$，吞吐由 $\\mathrm{TCP}(D)$ 决定。',
          }],
        }]}
      />,
    )

    expect(countKatex(html)).toBe(2)
    expect(html).not.toContain('$1\\times10^{-6}$')
    expect(html).not.toContain('$\\mathrm{TCP}(D)$')
    expect(html).toContain('1\\times10^{-6}')
    expect(html).toContain('\\mathrm{TCP}(D)')
  })

  test('preserves normal Markdown and leaves formulas inside code untouched', () => {
    const formula = '$1\\times10^{-6}$'
    const html = renderToStaticMarkup(
      <ConversationMessageList
        messages={[{
          id: 'markdown-math-code',
          role: 'assistant',
          parts: [{
            type: 'text',
            text: `**Rate** is ${formula}.\n\nInline code \`${formula}\` stays literal.\n\n\`\`\`tex\n${formula}\n\`\`\``,
          }],
        }]}
      />,
    )

    expect(countKatex(html)).toBe(1)
    expect(html).toContain('data-streamdown="strong">Rate</span>')
    expect(html).toContain(`<code`)
    expect(html).toContain(formula)
    expect(html).toContain('<pre')
  })

  test('keeps Chinese prose math rendering while leaving tilde-fenced and indented code untouched', () => {
    const html = renderToStaticMarkup(
      <ConversationMessageList
        messages={[{
          id: 'chinese-code-fences',
          role: 'assistant',
          parts: [{
            type: 'text',
            text: '中文公式 \\(x^2\\)，结果正确。\n\n~~~tex\n\\(tilde\\)\n~~~\n\n    \\(indented\\)\n',
          }],
        }]}
      />,
    )

    expect(countKatex(html)).toBe(1)
    expect(html).toContain('中文公式')
    expect(html).toContain('\\(tilde\\)')
    expect(html).toContain('\\(indented\\)')
    expect(html).not.toContain('$tilde$')
    expect(html).not.toContain('$indented$')
  })

  test('leaves quoted code fences literal while rendering quoted prose and list continuation math', () => {
    const html = renderToStaticMarkup(
      <ConversationMessageList
        messages={[{
          id: 'quoted-and-list-math',
          role: 'assistant',
          parts: [{
            type: 'text',
            text: '> ~~~tex\n> \\(x\\)\n> ~~~\n\n> \\(y\\)\n\n1. First\n\n    More \\(z\\)',
          }],
        }]}
      />,
    )

    expect(countKatex(html)).toBe(2)
    expect(html).toContain('\\(x\\)')
    expect(html).not.toContain('$x$')
    expect(html).not.toContain('$y$')
    expect(html).not.toContain('$z$')
  })

  test('keeps quoted display math inside its blockquote while rendering root display math', () => {
    const html = renderToStaticMarkup(
      <ConversationMessageList
        messages={[{
          id: 'quoted-display-math',
          role: 'assistant',
          parts: [{
            type: 'text',
            text: '> \\[x^2\\]\n\n\\[y^2\\]',
          }],
        }]}
      />,
    )

    expect(countKatex(html)).toBe(2)
    const blockquotes = html.match(/<blockquote[^>]*>[\s\S]*?<\/blockquote>/g) ?? []
    expect(blockquotes).toHaveLength(1)
    expect(blockquotes[0]).toContain('class="katex"')
    expect(html.slice(html.lastIndexOf('</blockquote>'))).toContain('class="katex"')
    expect(html).not.toContain('\\[x^2\\]')
    expect(html).not.toContain('\\[y^2\\]')
  })

  test('renders quoted display math without rewriting bracket formulas inside it', () => {
    const html = renderToStaticMarkup(
      <ConversationMessageList
        messages={[{
          id: 'quoted-bracket-display-math',
          role: 'assistant',
          parts: [{
            type: 'text',
            text: '> $$\n> [\\frac{1}{2}]\n> $$\n\n> \\[\n> [\\frac{3}{4}]\n> \\]',
          }],
        }]}
      />,
    )

    expect(countKatex(html)).toBe(2)
    expect(html).not.toContain('$$')
    expect(html).toContain('[\\frac{1}{2}]')
    expect(html).toContain('[\\frac{3}{4}]')
  })

  test('renders prose after a fence that starts on a list marker line', () => {
    const html = renderToStaticMarkup(
      <ConversationMessageList
        messages={[{
          id: 'list-marker-fence',
          role: 'assistant',
          parts: [{
            type: 'text',
            text: '- ~~~tex\n  \\(x\\)\n  ~~~\n\n  \\(y\\)',
          }],
        }]}
      />,
    )

    expect(countKatex(html)).toBe(1)
    expect(html).toContain('\\(x\\)')
    expect(html).not.toContain('$x$')
  })

  test('renders Markdown math while the reply is streaming, including escaped delimiters', () => {
    const html = renderToStaticMarkup(
      <Message
        isStreaming
        message={{
          id: 'streaming-reply',
          role: 'assistant',
          parts: [{
            type: 'text',
            state: 'streaming',
            text: 'Rate $1\\times10^{-6}$, bound \\(\\mathrm{TCP}(D)\\), code `\\(x\\)`.',
          }],
        }}
      />,
    )

    expect(countKatex(html)).toBe(2)
    expect(html).toContain('data-chat-streaming="true"')
    expect(html).toContain('\\(x\\)')
    expect(html).not.toContain('$1\\times10^{-6}$')
  })
})
