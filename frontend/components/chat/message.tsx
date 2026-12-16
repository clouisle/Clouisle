'use client'

import * as React from 'react'
import * as ReactDOM from 'react-dom'
import { useLocale, useTranslations } from '@/lib/i18n'
import { ThinkingLoader } from '@/components/ai-elements/thinking-loader'
import { TraceIcon, TraceLine, TraceTitle } from '@/components/ui/trace'
import { Copy, Check, ThumbsUp, ThumbsDown, RefreshCw, SearchIcon, ChevronLeft, ChevronRight, AlertCircle, AlertTriangle, Timer, Brain, Square, Eye, Volume2, Pencil, MessageSquare, BookOpen, Terminal, FileText, FilePen, FolderOpen, Calculator, ImageIcon, Download, Globe, Workflow } from 'lucide-react'
import { cn } from '@/lib/utils'
import { getToolProgressPercent } from '@/lib/utils/tool-progress'
import {
  Block,
  Streamdown,
  defaultRehypePlugins,
} from 'streamdown'
import type { CodeHighlighterPlugin, PluginConfig, LinkSafetyModalProps } from 'streamdown'
import { bundledLanguages, codeToTokens } from 'shiki'
import type { BundledLanguage, BundledTheme } from 'shiki'
import { createMathPlugin } from '@streamdown/math'
import { ImageLightbox, useLightbox } from './image-lightbox'
import { AuthenticatedImage, AuthenticatedVideo } from './authenticated-media'
import { getAuthenticatedApiAssetUrl, useAuthenticatedAssetUrl } from './authenticated-asset'
import { MERMAID_DIAGRAM_TYPES, normalizeMermaidType, parseMermaidTitle } from '@/lib/mermaid-title'
import { getFenceLabel, parseFenceInfo } from '@/lib/code-fence'
import {
  Popover,
  PopoverTrigger,
  PopoverContent,
} from '@/components/ui/popover'
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from '@/components/ui/tooltip'
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import {
  Message as AIMessage,
  MessageContent,
  MessageActions,
  MessageAction,
  MessageAttachment,
  MessageAttachments,
} from '@/components/ai-elements/message'
import {
  ChainOfThought,
  ChainOfThoughtHeader,
  ChainOfThoughtContent,
  ChainOfThoughtStep,
} from '@/components/ai-elements/chain-of-thought'
import {
  Tool,
  ToolHeader,
  ToolContent as AIToolContent,
  ToolInput,
  ToolOutput,
} from '@/components/ai-elements/tool'
import {
  InlineCitation,
  InlineCitationCard,
  InlineCitationCardBody,
  InlineCitationCardTrigger,
  InlineCitationQuote,
  InlineCitationSource,
} from '@/components/ai-elements/inline-citation'
import type { ChatMessage, ChatPreviewPayload, CodePreviewPayload, MessagePart, CitationSourcePart, FilePart, ImagePart, TaskPart, ToolCallPart, McpToolCallPart, MediaResultPart } from './types'
import {
  isTextPart,
  isReasoningPart,
  isToolCallPart,
  isToolResultPart,
  isMcpToolCallPart,
  isMcpToolResultPart,
  isTaskPart,
  isSourcePart,
  isSourceDocumentPart,
  isFilePart,
  isImagePart,
  isMediaResultPart,
  isTruncatedPart,
  isStoppedPart,
  isIterationCapReachedPart,
} from './types'
import { renderToolIcon, TOOL_MARKS } from '@/components/tools/tool-icons'
import {
  categorizeTool,
  buildAssistantTimelineBlocks,
  getActiveToolActions,
  getSemanticToolCallLabel,
  summarizeCompletedTraceActions,
  type AssistantTimelineBlock,
  type IndexedMessagePart,
} from './tool-action-utils'
import { SourceContent } from './message-parts'
import {
  getImageAssetUrl,
  getVideoAssetUrl,
  isMediaImageToolResult,
  isMediaVideoToolResult,
  parseToolResultOutput,
  shouldDisplayMediaResultInBody,
} from '@/lib/utils/tool-result'

const CITATION_MARKER_REGEX = /\[\[(?:cite|citation|citation_id):([A-Za-z0-9_-]{1,128})\]\]/g
const CITATION_PROTOCOL_MARKER_REGEX = /\[\[(?:cite|citation|citation_id):[^\]\r\n]{0,256}\]\]/g
const INCOMPLETE_CITATION_SUFFIX_REGEX = /\[\[(?:c|ci|cit|cite|citation|citation_id)(?::[^\]\r\n]*)?$/
const LEGACY_CITATION_MARKER_REGEX = /\ue200cite\ue202([A-Za-z0-9_-]{1,128})\ue200/g
const LEGACY_CITATION_PROTOCOL_MARKER_REGEX = /\ue200cite\ue202[^\ue200]*\ue200/g
const LEGACY_INCOMPLETE_CITATION_SUFFIX_REGEX = /\ue200(?:cite(?:\ue202[^\ue200]*)?)?$/
const CITATION_HREF_PREFIX = '#clouisle-citation='

interface CompressionEventInfo {
  stage: string | null
  actions: string[]
  summaryTurns: number | null
}

function readFiniteNumber(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

/**
 * Read the compression_end payload safely.
 *
 * Only metadata is read; message content is never part of an SSE compression
 * event, so diagnostics built from this helper cannot leak conversation text.
 */
function getCompressionEventInfo(part: TaskPart): CompressionEventInfo | null {
  if (part.taskType !== 'compression' || !part.info || typeof part.info !== 'object') {
    return null
  }
  const info = part.info as Record<string, unknown>
  const actions = Array.isArray(info.actions)
    ? info.actions.filter((action): action is string => typeof action === 'string')
    : []
  return {
    stage: typeof info.stage === 'string' ? info.stage : null,
    actions,
    summaryTurns: readFiniteNumber(info.summary_turns),
  }
}

function stripCitationMarkers(text: string) {
  if (!text || (!text.includes('[[') && !text.includes('\ue200'))) {
    return text || ''
  }
  return text
    .replace(CITATION_PROTOCOL_MARKER_REGEX, '')
    .replace(LEGACY_CITATION_PROTOCOL_MARKER_REGEX, '')
    .replace(INCOMPLETE_CITATION_SUFFIX_REGEX, '')
    .replace(LEGACY_INCOMPLETE_CITATION_SUFFIX_REGEX, '')
}
const CODE_FENCE_REGEX = /^ {0,3}(`{3,}|~{3,})([^\r\n]*)\r?\n([\s\S]*?)(?:\r?\n)?(`{3,}|~{3,})[ \t\r\n]*$/
const STREAMING_REHYPE_PLUGINS = [
  defaultRehypePlugins.sanitize,
  defaultRehypePlugins.harden,
]
const CHAT_CODE_THEMES: [BundledTheme, BundledTheme] = ['github-light', 'github-dark']
const chatCodeHighlighter: CodeHighlighterPlugin = {
  name: 'shiki',
  type: 'code-highlighter',
  highlight: (options, callback) => {
    if (!(options.language in bundledLanguages)) {
      return null
    }

    void codeToTokens(options.code, {
      // Membership in `bundledLanguages` was checked above, so the token is a
      // bundled Shiki language; Streamdown types the field as a plain string.
      lang: options.language as BundledLanguage,
      themes: {
        light: options.themes[0] as BundledTheme,
        dark: options.themes[1] as BundledTheme,
      },
    }).then((result) => callback?.(result)).catch(() => undefined)

    return null
  },
  supportsLanguage: (language) => language in bundledLanguages,
  getSupportedLanguages: () => Object.keys(bundledLanguages) as BundledLanguage[],
  getThemes: () => CHAT_CODE_THEMES,
}
const chatMathPlugin = createMathPlugin({ singleDollarTextMath: true })
const chatStreamdownPlugins: PluginConfig = {
  code: chatCodeHighlighter,
  math: chatMathPlugin,
}
const streamingChatStreamdownPlugins: PluginConfig = {
  math: chatMathPlugin,
}
const SPEECH_STARTED_EVENT = 'clouisle:chat-speech-started'
const SPEECH_HIGHLIGHT_CLASS = 'rounded-sm bg-yellow-200/80 px-0.5 text-foreground shadow-[inset_0_-0.45em_0_rgba(250,204,21,0.45)] dark:bg-yellow-300/35 dark:shadow-[inset_0_-0.45em_0_rgba(250,204,21,0.28)]'
type ChatSpeechStartedEvent = CustomEvent<{ messageId: string }>
function getTraceToolIcon(name: string, isMcp: boolean, input?: Record<string, unknown>, displayName?: string) {
  if (!isMcp && name === 'ask_user') return <MessageSquare className="size-3.5" />
  if (!isMcp && name.startsWith('skill_')) return <BookOpen className="size-3.5" />
  if (isMcp || name.startsWith('mcp_')) return renderToolIcon({ name, type: 'mcp', size: 14 })
  if (TOOL_MARKS[name]) return renderToolIcon({ name, size: 14 })
  const category = categorizeTool(name, input, displayName)
  const icons = {
    reading_file: FileText, editing_file: FilePen, browsing_dir: FolderOpen,
    running_code: Terminal, executing_command: Terminal, calculating: Calculator,
    searching_web: Globe, searching_kb: SearchIcon, generating_media: ImageIcon,
    collecting_artifacts: Download,
  }
  const Icon = icons[category as keyof typeof icons]
  return Icon ? <Icon className="size-3.5" /> : renderToolIcon({ name, size: 14 })
}



const MCP_TOOL_NAME_PREFIX = 'mcp_'
const DOCUMENT_TOOL_LABEL_KEYS: Record<string, string> = {
  document_outline: 'documentOutlineTool',
  document_search: 'documentSearchTool',
  document_read_block: 'documentReadBlockTool',
  document_read_section: 'documentReadSectionTool',
  document_attach_block: 'documentAttachBlockTool',
}

/**
 * MCP invocations can arrive either as a dedicated part type or as a regular
 * tool call whose name is prefixed with `mcp_`. Their names belong in the
 * expanded thought steps, never in the aggregated header title.
 */
function isMcpInvocationPart(part: MessagePart): part is McpToolCallPart | ToolCallPart {
  return isMcpToolCallPart(part)
    || (isToolCallPart(part) && part.toolName.trim().toLowerCase().startsWith(MCP_TOOL_NAME_PREFIX))
}

type ParsedCodeFence = {
  language: string
  title: string | null
  code: string
}



function getSpeechPreferredLanguages(locale: string) {
  const languages = [locale]

  if (typeof navigator !== 'undefined') {
    languages.push(...navigator.languages)
    if (navigator.language) {
      languages.push(navigator.language)
    }
  }

  return Array.from(new Set(languages.filter(Boolean)))
}

function findSpeechVoice(voices: SpeechSynthesisVoice[], preferredLanguages: string[]) {
  const normalizedLanguages = preferredLanguages.map((language) => language.toLowerCase())

  return voices.find((voice) => normalizedLanguages.includes(voice.lang.toLowerCase()))
    ?? voices.find((voice) => normalizedLanguages.some((language) => voice.lang.toLowerCase().startsWith(`${language.split('-')[0]}-`)))
    ?? null
}

function getSpeechSynthesis() {
  if (typeof window === 'undefined' || !('speechSynthesis' in window) || !('SpeechSynthesisUtterance' in window)) {
    return null
  }

  return window.speechSynthesis
}

const SPEECH_EMOJI_REGEX = /(?:\p{Extended_Pictographic}|\p{Regional_Indicator}|[☀-➿])[️︎]?(?:‍(?:\p{Extended_Pictographic}|\p{Regional_Indicator}|[☀-➿])[️︎]?)*|[\u{1F3FB}-\u{1F3FF}]/gu

function getSpeechText(text: string) {
  return stripCitationMarkers(text)
    .replace(/```[\s\S]*?```/g, '')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
    .replace(/^\s{0,3}#{1,6}\s+/gm, '')
    .replace(/^\s{0,3}>\s?/gm, '')
    .replace(/^\s*[-*+]\s+/gm, '')
    .replace(/^\s*\d+\.\s+/gm, '')
    .replace(/[*_~]+/g, '')
    .replace(SPEECH_EMOJI_REGEX, '')
    .replace(/\s+/g, ' ')
    .trim()
}

type SpeechSentence = {
  text: string
  start: number
  end: number
}

const SPEECH_ABBREVIATIONS = new Set([
  'mr',
  'mrs',
  'ms',
  'dr',
  'prof',
  'sr',
  'jr',
  'st',
  'vs',
  'etc',
  'e.g',
  'i.e',
  'u.s',
  'u.k',
])

function getTrimmedSentence(text: string, start: number, end: number): SpeechSentence | null {
  const raw = text.slice(start, end)
  const leading = raw.search(/\S/)
  if (leading < 0) {
    return null
  }

  const trimmed = raw.trimEnd()
  return {
    text: trimmed.slice(leading),
    start: start + leading,
    end: start + trimmed.length,
  }
}

function shouldSplitSpeechSentence(text: string, index: number) {
  const char = text[index]
  if (char === '\n' || /[。！？；]/.test(char)) {
    return true
  }

  if (!/[.!?;]/.test(char)) {
    return false
  }

  const previous = text[index - 1] ?? ''
  const next = text[index + 1] ?? ''
  if (char === '.' && /\d/.test(previous) && /\d/.test(next)) {
    return false
  }

  const token = text.slice(0, index).match(/([A-Za-z][A-Za-z.]*)$/)?.[1].toLowerCase()
  if (char === '.' && token && SPEECH_ABBREVIATIONS.has(token)) {
    return false
  }

  return !next || /[\s"'”’)]/.test(next)
}

function splitSpeechSentences(text: string): SpeechSentence[] {
  const sentences: SpeechSentence[] = []
  let sentenceStart = 0

  for (let index = 0; index < text.length; index += 1) {
    if (!shouldSplitSpeechSentence(text, index)) {
      continue
    }

    const sentence = getTrimmedSentence(text, sentenceStart, index + 1)
    if (sentence) {
      sentences.push(sentence)
    }
    sentenceStart = index + 1
  }

  const finalSentence = getTrimmedSentence(text, sentenceStart, text.length)
  if (finalSentence) {
    sentences.push(finalSentence)
  }

  return sentences.length > 0 ? sentences : [{ text, start: 0, end: text.length }]
}

function findSpeechSentence(sentences: SpeechSentence[], charIndex: number) {
  return sentences.find((sentence) => charIndex >= sentence.start && charIndex < sentence.end) ?? sentences.at(-1) ?? null
}



function parseCodeFence(content: string): ParsedCodeFence | null {
  const match = content.match(CODE_FENCE_REGEX)
  if (!match) {
    return null
  }

  const [, openingFence, info, code, closingFence] = match
  if (
    openingFence.charAt(0) !== closingFence.charAt(0)
    || closingFence.length < openingFence.length
  ) {
    return null
  }

  const { language, title } = parseFenceInfo(info)
  return {
    language,
    title,
    code: code.replace(/\r\n?/g, '\n'),
  }
}

function getPreviewKind(language: string, code: string): CodePreviewPayload['kind'] | null {
  if (language === 'mermaid') {
    return 'mermaid'
  }
  if (language === 'html' || language === 'htm' || language === 'xhtml') {
    return 'html'
  }
  if (language === 'svg' || (language === 'xml' && code.trimStart().toLowerCase().startsWith('<svg'))) {
    return 'svg'
  }
  if (language === 'css') {
    return 'css'
  }
  if (language === 'js' || language === 'javascript' || language === 'mjs') {
    return 'javascript'
  }
  if (language === 'md' || language === 'markdown') {
    return 'markdown'
  }

  return null
}


function PreviewableCodeBlock({
  content,
  index,
  shouldParseIncompleteMarkdown,
  parsedFence,
  previewKind,
  onOpenCodePreview,
  ...props
}: React.ComponentProps<typeof Block> & {
  parsedFence: ParsedCodeFence
  previewKind: CodePreviewPayload['kind'] | null
  onOpenCodePreview: (payload: CodePreviewPayload) => void
}) {
  const t = useTranslations('chat.message')
  const language = parsedFence.language || previewKind || 'text'
  const blockRef = React.useRef<HTMLDivElement>(null)
  const [header, setHeader] = React.useState<HTMLDivElement | null>(null)
  const [toolbar, setToolbar] = React.useState<HTMLDivElement | null>(null)
  const languageLabel = getFenceLabel(parsedFence.language, undefined, t('codeBlockText'))
  const titleLabel = parsedFence.title
  const hasCaption = Boolean(titleLabel || languageLabel)

  React.useLayoutEffect(() => {
    const block = blockRef.current
    if (!block) {
      setHeader(null)
      setToolbar(null)
      return
    }

    const syncToolbar = () => {
      const nextHeader = block.querySelector<HTMLDivElement>('[data-streamdown="code-block-header"]')
      setHeader(nextHeader)
      setToolbar(block.querySelector<HTMLDivElement>('[data-streamdown="code-block-actions"]'))

      // The injected header content owns the caption, so hide Streamdown's raw
      // fence token instead of leaving two differently styled labels behind.
      const labelNode = nextHeader?.querySelector<HTMLSpanElement>(':scope > span')
      if (labelNode && hasCaption) {
        labelNode.hidden = true
        labelNode.style.display = 'none'
      }
    }

    syncToolbar()
    const observer = new MutationObserver(syncToolbar)
    observer.observe(block, { childList: true, subtree: true })
    return () => observer.disconnect()
  }, [content, hasCaption])

  const previewButton = (
    <button
      type="button"
      className="order-first inline-flex h-6 cursor-pointer items-center gap-1 rounded-md px-2 text-xs font-medium text-muted-foreground transition hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      onClick={() => onOpenCodePreview({
        id: `${language}:${parsedFence.code.length}:${parsedFence.code.slice(0, 32)}`,
        language,
        code: parsedFence.code,
        kind: previewKind ?? 'source',
      })}
    >
      <Eye className="h-3.5 w-3.5" />
      <span>{t('openCodePreview')}</span>
    </button>
  )

  return (
    <div ref={blockRef}>
      <Block
        content={content}
        index={index}
        shouldParseIncompleteMarkdown={shouldParseIncompleteMarkdown}
        {...props}
      />
      {toolbar
        ? ReactDOM.createPortal(previewButton, toolbar)
        : header
          ? ReactDOM.createPortal(
            <div className="ml-auto flex shrink-0 items-center" data-chat-code-preview-fallback>
              {previewButton}
            </div>,
            header,
          )
          : null}
      {header && (titleLabel || languageLabel)
        ? ReactDOM.createPortal(
          <div
            className="order-first flex min-w-0 items-center gap-2 font-sans leading-none"
            data-chat-code-caption
          >
            {titleLabel && (
              <span
                className="truncate text-[11px] font-medium text-foreground"
                data-chat-code-title
                title={titleLabel}
              >
                {titleLabel}
              </span>
            )}
            {languageLabel && (
              <span
                className="shrink-0 text-[11px] text-muted-foreground"
                data-chat-code-language
              >
                {languageLabel}
              </span>
            )}
          </div>,
          header,
        )
        : null}
    </div>
  )
}

function InlineMermaidBlock({
  code,
  fenceTitle,
  onOpenCodePreview,
}: {
  code: string
  fenceTitle?: string | null
  onOpenCodePreview: (payload: CodePreviewPayload) => void
}) {
  const t = useTranslations('chat.message')
  const { title, type } = React.useMemo(() => parseMermaidTitle(code), [code])
  const typeKey = normalizeMermaidType(type)
  const typeLabel =
    typeKey && MERMAID_DIAGRAM_TYPES[typeKey]
      ? t(`mermaidDiagramTypes.${typeKey}`)
      : type
  const label = fenceTitle || title || typeLabel || t('mermaidDiagram')
  const openPreview = () =>
    onOpenCodePreview({
      id: `mermaid:${code.length}:${code.slice(0, 32)}`,
      language: 'mermaid',
      code,
      kind: 'mermaid',
    })
  const actionClass =
    'inline-flex h-6 shrink-0 items-center gap-1 rounded-md px-2 text-xs font-medium text-muted-foreground transition group-hover:bg-muted group-hover:text-foreground'

  return (
    <button
      type="button"
      className="group my-4 flex w-full cursor-pointer items-center justify-between gap-3 rounded-lg border bg-background px-3 py-2 text-left transition hover:border-primary/40 hover:bg-muted/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      data-chat-mermaid-block
      onClick={openPreview}
      aria-label={`${t('openCodePreview')}: ${label}`}
    >
      <div className="flex min-w-0 items-center gap-2">
        <Workflow className="h-4 w-4 shrink-0 text-muted-foreground" />
        <span className="shrink-0 text-xs font-medium tracking-wide text-muted-foreground">
          MERMAID
        </span>
        <span className="truncate text-xs font-medium">
          {label}
        </span>
        {(fenceTitle || title) && typeLabel && (
          <span className="shrink-0 text-xs text-muted-foreground/70">
            · {typeLabel}
          </span>
        )}
      </div>
      <span className={actionClass}>
        <Eye className="h-3.5 w-3.5" />
        <span>{t('openCodePreview')}</span>
      </span>
    </button>
  )
}


export interface MessageProps extends React.HTMLAttributes<HTMLDivElement> {
  message: ChatMessage
  /** Whether the message is currently streaming */
  isStreaming?: boolean
  /** Optional label for an assistant loading placeholder. */
  loadingLabel?: string
  /** Custom part renderer */
  renderPart?: (part: MessagePart, index: number) => React.ReactNode
  /** Content rendered between the message body and action controls */
  afterContent?: React.ReactNode
  showCopy?: boolean
  /** Whether to show feedback buttons */
  showFeedback?: boolean
  /** Callback for regenerate */
  onRegenerate?: () => void
  /** Callback for editing user messages */
  onEditMessage?: (content: string) => Promise<void>
  /** Callback for feedback */
  onFeedback?: (type: 'positive' | 'negative') => void
  /** Callback for switching version */
  onSwitchVersion?: (versionIndex: number) => void
  /** Callback when a generated image is selected as a later reference */
  onSelectImageReference?: (image: { asset_ref: string; url: string }) => void
  /** Callback when a previewable code block is opened */
  onOpenCodePreview?: (payload: ChatPreviewPayload) => void
  /** Hide tool call cards and tool execution details */
  hideToolCalls?: boolean
  /** Hide token usage/speed stats popover */
  hideMessageActions?: boolean
  /** Hide reasoning / chain-of-thought panel */
  hideReasoning?: boolean
  /** Hide inline citation markers and the cited-sources list. */
  hideCitations?: boolean
  /** Current conversation ID (shown on errors for debugging) */
  conversationId?: string | null
  /** Show raw operator error details (only enabled in admin / agent log drawers) */
  showErrorDetail?: boolean
  /** Controlled open state for chain of thought */
  chainOfThoughtOpen?: boolean
  /** Callback when chain of thought open state changes */
  onChainOfThoughtOpenChange?: (open: boolean) => void
  /** Called when this message starts speaking so the parent can scroll it into view */
  onRequestScrollIntoView?: () => void
}

const MessageComponent = React.forwardRef<HTMLDivElement, MessageProps>(
  function MessageComponent(
    {
      message,
      isStreaming = false,
      loadingLabel,
      renderPart,
      afterContent,
      showCopy = true,
      showFeedback = false,
      onRegenerate,
      onEditMessage,
      onFeedback,
      onSwitchVersion,
      onSelectImageReference,
      onOpenCodePreview,
      hideToolCalls = false,
      hideMessageActions = false,
      hideCitations = false,
      hideReasoning = false,
      chainOfThoughtOpen,
      onChainOfThoughtOpenChange,
      onRequestScrollIntoView,
      conversationId,
      showErrorDetail = false,
      className,
      ...props
    },
    ref
  ) {
    const t = useTranslations('chat.message')
    const locale = useLocale()
    const tReasoning = useTranslations('chat.reasoning')
    const tTask = useTranslations('chat.task')
    const getToolDisplayName = React.useCallback((name: string, fallback?: string) => {
      if (name === 'ask_user') return t('askUserTool')
      if (name === 'discover_tools') return tTask('discoverTools')
      if (name === 'load_tools') return tTask('loadTools')
      if (name === 'unload_tools') return tTask('unloadTools')
      const documentKey = DOCUMENT_TOOL_LABEL_KEYS[name]
      if (documentKey && (!fallback || fallback === name)) return t(documentKey)
      return fallback || name
    }, [t, tTask])
    const [copied, setCopied] = React.useState(false)
    const [isSpeechSupported, setIsSpeechSupported] = React.useState(false)
    const [speechVoices, setSpeechVoices] = React.useState<SpeechSynthesisVoice[]>([])
    const [isSpeakingThisMessage, setIsSpeakingThisMessage] = React.useState(false)
    const [activeSpeechSentence, setActiveSpeechSentence] = React.useState<string | null>(null)
    const [isEditing, setIsEditing] = React.useState(false)
    const [editDraft, setEditDraft] = React.useState('')
    const speechUtteranceRef = React.useRef<SpeechSynthesisUtterance | null>(null)
    const speechSessionRef = React.useRef(0)
    const isUser = message.role === 'user'
    const isAssistant = message.role === 'assistant'
    // Restored legacy steering rows and earlier segments of a split assistant
    // round are not canonical user turns: editing would keep the already
    // persisted answer, and regenerating would fork a synthetic row.
    const isReadOnlyMessage = message.metadata?.readOnly === true
    const runInputState = typeof message.metadata?.runInputState === 'string'
      ? message.metadata.runInputState
      : null
    const runInputKind = message.metadata?.runInputKind === 'follow_up' ? 'follow_up' : 'steer'
    const runInputLabel = runInputState === 'queued'
      ? t(runInputKind === 'follow_up' ? 'queuedFollowUp' : 'queuedSteering')
      : null
    
    // Image lightbox state
    const { isOpen: lightboxOpen, imageSrc, imageAlt, openLightbox, closeLightbox } = useLightbox()

    // Token usage and timing stats from message_end
    const usage = message.metadata?.usage as { prompt_tokens: number; completion_tokens: number; total_tokens: number; cache_read_tokens?: number; cache_creation_tokens?: number } | undefined
    const timing = message.metadata?.timing as { first_token_ms: number | null; duration_ms: number; tokens_per_second: number | null } | undefined

    // Keep non-source parts in the exact backend/stream order. Timeline
    // renderers use the original message index for stable keys and callbacks.
    const {
      allSources,
      otherParts,
      otherPartEntries,
      hasIterationCapMarker,
    } = React.useMemo(() => {
      const nextAllSources: CitationSourcePart[] = []
      const nextOtherPartEntries: Array<{ part: MessagePart; index: number }> = []
      let nextHasIterationCapMarker = false
      const parts = message.parts || []
      for (const [index, part] of parts.entries()) {
        if (isSourcePart(part)) {
          nextAllSources.push(part as CitationSourcePart)
          continue
        }

        nextOtherPartEntries.push({ part, index })
        if (isIterationCapReachedPart(part)) {
          nextHasIterationCapMarker = true
        }
      }

      return {
        allSources: nextAllSources,
        otherParts: nextOtherPartEntries.map(({ part }) => part),
        otherPartEntries: nextOtherPartEntries,
        hasIterationCapMarker: nextHasIterationCapMarker,
      }
    }, [message.parts])
    const citedSources = React.useMemo(() => {
      if (allSources.length === 0) return []
      const citedSourceIds = collectCitedSourceIds(otherParts)
      if (citedSourceIds.size === 0) return []
      return allSources.filter(source => (
        source.sourceId ? citedSourceIds.has(source.sourceId) : false
      ))
    }, [allSources, otherParts])
    const iterationCapLabel = t('iterationCapReached').trim()
    const isManuallyStoppedMessage = Boolean(message.metadata?.isManuallyStopped) || otherParts.some(isStoppedPart)
    const streamErrorMessage = typeof message.metadata?.errorMessage === 'string'
      ? message.metadata.errorMessage
      : null
    const normalizeFriendlyErrorMessage = React.useCallback((raw: string | null) => {
      if (!raw) return null
      const trimmed = raw.trim()
      if (!trimmed) return null
      if (/^connection error\.?$/i.test(trimmed) || /^(econnrefused|econnreset|enotfound|socket hang up)\b/i.test(trimmed)) {
        return t('connectionErrorFallback')
      }
      if (/^(request timed out|timed out|etimedout)\.?$/i.test(trimmed)) {
        return t('timeoutErrorFallback')
      }
      return raw
    }, [t])
    const displayErrorMessage = React.useMemo(
      () => normalizeFriendlyErrorMessage(streamErrorMessage),
      [normalizeFriendlyErrorMessage, streamErrorMessage]
    )
    const streamRunId = typeof message.metadata?.runId === 'string' && message.metadata.runId
      ? message.metadata.runId
      : null
    const streamErrorDetail = typeof message.metadata?.errorDetail === 'string' && message.metadata.errorDetail
      ? message.metadata.errorDetail
      : null
    const [copiedErrorDetail, setCopiedErrorDetail] = React.useState(false)
    const [copiedDiagnosticIds, setCopiedDiagnosticIds] = React.useState(false)
    const handleCopyErrorDetail = React.useCallback(() => {
      if (!streamErrorDetail) return
      void navigator.clipboard?.writeText(streamErrorDetail).then(() => {
        setCopiedErrorDetail(true)
        setTimeout(() => setCopiedErrorDetail(false), 2000)
      }).catch(() => undefined)
    }, [streamErrorDetail])
    const handleCopyDiagnosticIds = React.useCallback(() => {
      const lines = [
        conversationId ? `${t('conversationId')}: ${conversationId}` : null,
        streamRunId ? `${t('runId')}: ${streamRunId}` : null,
      ].filter(Boolean)
      if (!lines.length) return
      void navigator.clipboard?.writeText(lines.join('\n')).then(() => {
        setCopiedDiagnosticIds(true)
        setTimeout(() => setCopiedDiagnosticIds(false), 2000)
      }).catch(() => undefined)
    }, [conversationId, streamRunId, t])
    const isErroredMessage = Boolean(isAssistant && message.metadata?.isError)
    const preservedErrorNote = displayErrorMessage ?? t('partialResponseError')
    const showPreservedErrorNote = Boolean(
      isErroredMessage && message.metadata?.preservedPartialProgress
    )
    const taskParts = React.useMemo(
      () => otherParts.filter((part): part is TaskPart => (
        isTaskPart(part) && part.taskType !== 'thinking' && part.taskType !== 'generating'
      )),
      [otherParts]
    )
    const reasoningParts = React.useMemo(() => otherParts.filter(isReasoningPart), [otherParts])
    const toolCallParts = React.useMemo(
      () => otherParts.filter(part => isToolCallPart(part) || isMcpToolCallPart(part)),
      [otherParts]
    )

    // Get text content for copying / TTS across all visible text segments
    const textContent = React.useMemo(() => {
      const partsToCopy: string[] = []
      const rawParts = message.parts || []
      for (const part of rawParts) {
        if (
          isTextPart(part)
          && !(hasIterationCapMarker && part.text.trim() === iterationCapLabel)
          && !(isErroredMessage && !showPreservedErrorNote && streamErrorMessage && part.text.trim() === streamErrorMessage.trim())
        ) {
          partsToCopy.push(stripCitationMarkers(part.text))
        }
      }
      return partsToCopy.join('\n').trim()
    }, [hasIterationCapMarker, isErroredMessage, iterationCapLabel, message.parts, showPreservedErrorNote, streamErrorMessage])

    // Handle copy
    const handleCopy = async () => {
      if (!textContent) return

      try {
        await navigator.clipboard.writeText(textContent)
        setCopied(true)
        setTimeout(() => setCopied(false), 2000)
      } catch (err) {
        console.error('Failed to copy:', err)
      }
    }

    const startEdit = React.useCallback(() => {
      setEditDraft(textContent)
      setIsEditing(true)
    }, [textContent])

    const cancelEdit = React.useCallback(() => {
      setIsEditing(false)
      setEditDraft('')
    }, [])

    const saveEdit = React.useCallback(async () => {
      const nextContent = editDraft.trim()
      if (!onEditMessage || !nextContent) return
      setIsEditing(false)
      setEditDraft('')
      await onEditMessage(nextContent)
    }, [editDraft, onEditMessage])

    const resetSpeechState = React.useCallback(() => {
      speechUtteranceRef.current = null
      setIsSpeakingThisMessage(false)
      setActiveSpeechSentence(null)
    }, [])

    React.useEffect(() => {
      const speechSynthesis = getSpeechSynthesis()
      if (!speechSynthesis) {
        return
      }

      setIsSpeechSupported(true)
      const syncVoices = () => setSpeechVoices(speechSynthesis.getVoices())
      syncVoices()
      speechSynthesis.addEventListener('voiceschanged', syncVoices)

      return () => {
        speechSynthesis.removeEventListener('voiceschanged', syncVoices)
        if (speechUtteranceRef.current) {
          speechSynthesis.cancel()
          resetSpeechState()
        }
      }
    }, [resetSpeechState])

    React.useEffect(() => {
      const handleSpeechStarted = (event: Event) => {
        const speechEvent = event as ChatSpeechStartedEvent
        if (speechEvent.detail.messageId !== message.id) {
          resetSpeechState()
        }
      }

      window.addEventListener(SPEECH_STARTED_EVENT, handleSpeechStarted)
      return () => window.removeEventListener(SPEECH_STARTED_EVENT, handleSpeechStarted)
    }, [message.id, resetSpeechState])

    const handleToggleSpeech = React.useCallback(() => {
      const speechSynthesis = getSpeechSynthesis()
      const speechText = getSpeechText(textContent)
      if (!speechSynthesis || !speechText) {
        return
      }

      if (isSpeakingThisMessage) {
        speechSessionRef.current += 1
        speechSynthesis.cancel()
        resetSpeechState()
        return
      }

      speechSessionRef.current += 1
      const sessionId = speechSessionRef.current
      speechSynthesis.cancel()

      const utterance = new SpeechSynthesisUtterance(speechText)
      const sentences = splitSpeechSentences(speechText)
      const preferredLanguages = getSpeechPreferredLanguages(locale)
      const voice = findSpeechVoice(speechVoices, preferredLanguages)
      const fallbackLanguage = preferredLanguages[0] || 'en-US'

      utterance.lang = voice?.lang ?? fallbackLanguage
      if (voice) {
        utterance.voice = voice
      }
      utterance.rate = 1
      utterance.pitch = 1
      utterance.volume = 1
      utterance.onboundary = (event) => {
        if (speechSessionRef.current !== sessionId || event.charIndex < 0) {
          return
        }
        const sentence = findSpeechSentence(sentences, event.charIndex)
        setActiveSpeechSentence(sentence?.text ?? null)
      }
      utterance.onend = () => {
        if (speechSessionRef.current === sessionId) {
          resetSpeechState()
        }
      }
      utterance.onerror = () => {
        if (speechSessionRef.current === sessionId) {
          resetSpeechState()
        }
      }

      speechUtteranceRef.current = utterance
      setActiveSpeechSentence(sentences[0]?.text ?? null)
      setIsSpeakingThisMessage(true)
      window.dispatchEvent(new CustomEvent(SPEECH_STARTED_EVENT, { detail: { messageId: message.id } }))
      speechSynthesis.speak(utterance)
    }, [isSpeakingThisMessage, locale, message.id, resetSpeechState, speechVoices, textContent])


    React.useEffect(() => {
      if (isSpeakingThisMessage) {
        onRequestScrollIntoView?.()
      }
    }, [isSpeakingThisMessage, onRequestScrollIntoView])


    const renderToolResultContent = React.useCallback((output: unknown, isError?: boolean) => {
      const parsedOutput = parseToolResultOutput(output)

      if (isMediaImageToolResult(parsedOutput)) {
        if (parsedOutput.success === false) {
          return (
            <ToolOutput
              output={undefined}
              errorText={parsedOutput.error || (isError ? t('toolExecutionFailed') : undefined)}
            />
          )
        }

        return (
          <div className="space-y-3">
            {parsedOutput.images.length > 0 && (
              <div className="grid gap-2 sm:grid-cols-2">
                {parsedOutput.images.map((item, imageIndex) => {
                  const imageUrl = getImageAssetUrl(item.image)
                  if (!imageUrl) return null
                  return (
                    <div
                      key={`${imageIndex}-${imageUrl}`}
                      className="relative overflow-hidden rounded-lg border bg-background"
                    >
                      <button
                        type="button"
                        className="block w-full text-left transition-opacity hover:opacity-90"
                        aria-label={`${t('openCodePreview')}: ${parsedOutput.prompt || t('generatedImageAlt')}`}
                        onClick={() => openLightbox(imageUrl, parsedOutput.prompt)}
                      >
                        <AuthenticatedImage
                          src={imageUrl}
                          alt={parsedOutput.prompt || t('generatedImageAlt')}
                          className="h-auto w-full object-cover"
                        />
                        <span aria-hidden="true" className="absolute right-2 top-2 inline-flex h-8 w-8 items-center justify-center rounded-md bg-background/90 text-foreground shadow-sm">
                          <Eye className="h-4 w-4" />
                        </span>
                      </button>
                      {item.image.asset_ref && onSelectImageReference && (
                        <Button
                          type="button"
                          size="sm"
                          variant="secondary"
                          className="absolute bottom-2 left-2"
                          onClick={() => onSelectImageReference({
                            asset_ref: item.image.asset_ref as string,
                            url: imageUrl,
                          })}
                        >
                          {t('useAsReference')}
                        </Button>
                      )}
                    </div>
                  )
                })}
              </div>
            )}
            {parsedOutput.error && (
              <div className="text-sm text-red-500">{t('error')}: {parsedOutput.error}</div>
            )}
          </div>
        )
      }

      if (isMediaVideoToolResult(parsedOutput)) {
        if (parsedOutput.success === false) {
          return (
            <ToolOutput
              output={undefined}
              errorText={parsedOutput.error || (isError ? t('toolExecutionFailed') : undefined)}
            />
          )
        }

        const videoUrl = getVideoAssetUrl(parsedOutput.video)
        return (
          <div className="space-y-3">
            {videoUrl ? (
              <AuthenticatedVideo
                controls
                playsInline
                className="max-h-96 w-full rounded-lg border bg-black"
                src={videoUrl}
              />
            ) : (
              <div className="rounded-lg border border-dashed bg-muted/40 px-3 py-4 text-sm text-muted-foreground">
                {parsedOutput.status === 'completed'
                  ? t('videoPreviewUnavailable')
                  : parsedOutput.status === 'processing' || parsedOutput.status === 'pending'
                    ? t('videoProcessing')
                    : t('videoUnavailable')}
                {typeof parsedOutput.progress === 'number' && (
                  <div className="mt-1">{t('progress', { value: Math.round(parsedOutput.progress * 100) })}</div>
                )}
              </div>
            )}
            {parsedOutput.error && (
              <div className="text-sm text-red-500">{t('error')}: {parsedOutput.error}</div>
            )}
          </div>
        )
      }


      return (
        <ToolOutput
          output={parsedOutput}
          errorText={isError ? t('toolExecutionFailed') : undefined}
        />
      )
    }, [onSelectImageReference, openLightbox, t])

    // Render a single part
    const { toolResultsByCallIndex, pairedToolResultIndexes } = React.useMemo(() => {
      const resultsByCallIndex = new Map<number, MessagePart>()
      const pairedResultIndexes = new Set<number>()

      for (let callOffset = 0; callOffset < otherPartEntries.length; callOffset += 1) {
        const callEntry = otherPartEntries[callOffset]
        if (!isToolCallPart(callEntry.part) && !isMcpToolCallPart(callEntry.part)) continue

        for (let resultOffset = callOffset + 1; resultOffset < otherPartEntries.length; resultOffset += 1) {
          const resultEntry = otherPartEntries[resultOffset]
          const resultPart = resultEntry.part
          const isDuplicateCall = isToolCallPart(callEntry.part)
            ? isToolCallPart(resultPart) && resultPart.toolCallId === callEntry.part.toolCallId
            : isMcpToolCallPart(resultPart) && resultPart.toolCallId === callEntry.part.toolCallId
          if (isDuplicateCall) {
            break
          }
          const isMatchingResult = isToolCallPart(callEntry.part)
            ? isToolResultPart(resultPart) && resultPart.toolCallId === callEntry.part.toolCallId
            : isMcpToolResultPart(resultPart) && resultPart.toolCallId === callEntry.part.toolCallId
          if (isMatchingResult && !pairedResultIndexes.has(resultEntry.index)) {
            resultsByCallIndex.set(callEntry.index, resultPart)
            pairedResultIndexes.add(resultEntry.index)
            break
          }
        }
      }

      return {
        toolResultsByCallIndex: resultsByCallIndex,
        pairedToolResultIndexes: pairedResultIndexes,
      }
    }, [otherPartEntries])
    const renderDefaultPart = React.useCallback((part: MessagePart, index: number) => {
      if (isTextPart(part)) {
        if (hasIterationCapMarker && part.text.trim() === iterationCapLabel) {
          return null
        }
        if (isUser) {
          return (
            <div key={index} className="whitespace-pre-wrap break-words">
              {part.text}
            </div>
          )
        }
        return (
          <TextWithCitations
            key={index}
            text={part.text}
            sources={citedSources}
            hideCitations={hideCitations}
            isStreaming={isStreaming && part.state !== 'done'}
            activeSpeechSentence={activeSpeechSentence}
            onOpenCodePreview={onOpenCodePreview}
            onOpenImage={openLightbox}
          />
        )
      }

      if (isToolCallPart(part) || isMcpToolCallPart(part)) {
        const result = toolResultsByCallIndex.get(index)
        if (hideToolCalls || !hideReasoning) return null
        const toolName = isToolCallPart(part)
          ? getToolDisplayName(part.toolName, part.toolDisplayName)
          : `${part.serverName}/${part.toolName}`
        const state = part.state === 'error' ? 'output-error'
          : part.state === 'done' ? 'output-available'
            : part.state === 'running' ? 'input-available'
              : 'input-streaming'

        return (
          <Tool
            key={index}
            defaultOpen={false}
            className="my-2"
          >
            <ToolHeader title={toolName} type="tool-call" state={state} progress={part.progress} />
            <AIToolContent>
              <ToolInput input={part.input} />
              {result && (isToolResultPart(result) || isMcpToolResultPart(result)) && (
                (isToolResultPart(result) && shouldDisplayMediaResultInBody(result.output))
                  ? null
                  : renderToolResultContent(result.output, result.isError)
              )}
            </AIToolContent>
          </Tool>
        )
      }

      if (isToolResultPart(part) || isMcpToolResultPart(part)) {
        if (hideToolCalls || pairedToolResultIndexes.has(index) || !hideReasoning) return null
        const toolName = isToolResultPart(part)
          ? getToolDisplayName(part.toolName, part.toolDisplayName)
          : `${part.serverName}/${part.toolName}`
        const state = part.isError ? 'output-error' : 'output-available'
        return (
          <Tool
            key={index}
            defaultOpen={false}
            className="my-2"
          >
            <ToolHeader title={toolName} type="tool-call" state={state} />
            <AIToolContent>
              {renderToolResultContent(part.output, part.isError)}
            </AIToolContent>
          </Tool>
        )
      }

      if (isFilePart(part)) {
        const filePart = part as FilePart
        const handleOpenPreview = filePart.url && onOpenCodePreview
          ? (event: React.MouseEvent<HTMLElement>) => {
            event.preventDefault()
            onOpenCodePreview({
              id: `file:${filePart.url}`,
              kind: 'file',
              file: filePart,
            })
          }
          : undefined
        return (
          <MessageAttachment
            key={index}
            data={{
              type: 'file',
              url: filePart.url || '',
              filename: filePart.filename,
              mediaType: filePart.mimeType || 'application/octet-stream',
            }}
            onClick={handleOpenPreview}
          />
        )
      }

      if (isImagePart(part)) {
        const imagePart = part as ImagePart
        return (
          <button
            key={index}
            type="button"
            className="relative block max-w-xs overflow-hidden rounded-lg text-left transition-opacity hover:opacity-90"
            aria-label={`${t('openCodePreview')}: ${imagePart.alt || t('generatedImageAlt')}`}
            onClick={() => openLightbox(imagePart.url, imagePart.alt)}
          >
            <AuthenticatedImage
              src={imagePart.url}
              alt={imagePart.alt || t('uploadedImage')}
              className="h-auto w-full object-cover"
            />
            <span aria-hidden="true" className="absolute right-2 top-2 inline-flex h-8 w-8 items-center justify-center rounded-md bg-background/90 text-foreground shadow-sm">
              <Eye className="h-4 w-4" />
            </span>
          </button>
        )
      }

      if (isMediaResultPart(part)) {
        const mediaPart = part as MediaResultPart
        return (
          <div key={index} className="mt-3">
            {renderToolResultContent(mediaPart.output)}
          </div>
        )
      }

      if (isIterationCapReachedPart(part) || isTruncatedPart(part)) {
        return (
          <div
            key={index}
            className="flex items-start gap-2 mt-3 rounded-lg border border-orange-200 bg-orange-50 px-3 py-2.5 text-sm text-orange-800 dark:border-orange-800/50 dark:bg-orange-950/30 dark:text-orange-200"
          >
            <AlertTriangle className="h-4 w-4 mt-0.5 shrink-0" />
            <span>{t(isTruncatedPart(part) ? 'outputTruncated' : 'iterationCapReached')}</span>
          </div>
        )
      }
      if (isStoppedPart(part) || isTaskPart(part) || isReasoningPart(part)) {
        return null
      }

      return null
    }, [
      activeSpeechSentence,
      citedSources,
      hasIterationCapMarker,
      getToolDisplayName,
      hideReasoning,
      hideToolCalls,
      isStreaming,
      isUser,
      iterationCapLabel,
      onOpenCodePreview,
      openLightbox,
      pairedToolResultIndexes,
      renderToolResultContent,
      t,
      hideCitations,
      toolResultsByCallIndex,
    ])
    const fileParts = React.useMemo(() => otherParts.filter(isFilePart), [otherParts])
    const visibleContentEntries = React.useMemo(() => {
      return otherPartEntries.filter(({ part }) => {
        if (isFilePart(part)) return false
        if (isTruncatedPart(part) && isErroredMessage) return false
        if (hasIterationCapMarker && isTextPart(part) && part.text.trim() === iterationCapLabel) return false
        if (isErroredMessage && !showPreservedErrorNote && streamErrorMessage && isTextPart(part)) {
          return part.text.trim() !== streamErrorMessage.trim()
        }
        return true
      })
    }, [hasIterationCapMarker, isErroredMessage, iterationCapLabel, otherPartEntries, showPreservedErrorNote, streamErrorMessage])
    const timelineBlocks = React.useMemo<AssistantTimelineBlock[]>(() => {
      if (!isAssistant) return []
      return buildAssistantTimelineBlocks(visibleContentEntries, {
        hideReasoning,
        hideToolCalls,
      })
    }, [hideReasoning, hideToolCalls, isAssistant, visibleContentEntries])
    const traceBlockCount = React.useMemo(
      () => timelineBlocks.filter((block) => block.kind === 'trace').length,
      [timelineBlocks],
    )
    const hasVisibleTimelineContent = isAssistant
      ? timelineBlocks.length > 0
      : visibleContentEntries.some(({ part }) => {
          if (isStoppedPart(part)) return false
          if (isTextPart(part)) return Boolean(part.text.trim())
          return true
        })
    const hasTextContent = visibleContentEntries.some(
      ({ part }) => isTextPart(part) && part.text.length > 0,
    )
    const hasVisibleAssistantText = visibleContentEntries.some(
      ({ part }) => isTextPart(part) && Boolean(part.text.trim())
    )
    const hasCopyableText = textContent.length > 0
    const canListenOrCopy = (
      !isErroredMessage
      || hasVisibleAssistantText
      || (showPreservedErrorNote && hasCopyableText)
    )
    const hasAssistantActions = (
      ((message.versionCount ?? 1) > 1 && Boolean(onSwitchVersion))
      || canListenOrCopy
      || (Boolean(onRegenerate) && !isReadOnlyMessage)
      || Boolean(usage && typeof usage.prompt_tokens === 'number')
      || (showFeedback && canListenOrCopy)
    )
    const hasMessageContent = hasTextContent
      || (!isErroredMessage && hasCopyableText)
      || timelineBlocks.some((block) => block.kind === 'trace' || block.kind === 'other')
      || otherParts.some(part => (
        isReasoningPart(part)
        || isIterationCapReachedPart(part)
        || isTruncatedPart(part)
        || (isTaskPart(part) && part.taskType !== 'thinking' && part.taskType !== 'generating')
        || (!hideToolCalls && (
          isToolCallPart(part)
          || isToolResultPart(part)
          || isMcpToolCallPart(part)
          || isMcpToolResultPart(part)
        ))
      ))
      || isErroredMessage
    const isLoadingMessage = Boolean(message.metadata?.isLoading && !hasVisibleTimelineContent)
    const isStandaloneErrorMessage = Boolean(
      isErroredMessage
      && !showPreservedErrorNote
      && !hasVisibleTimelineContent
      && !isLoadingMessage
    )
    const activeToolActions = React.useMemo(() => {
      return getActiveToolActions(message.parts || [])
    }, [message.parts])
    const hasActiveThoughtActivity = (
      taskParts.some(part => part.state === 'running')
      || reasoningParts.some(part => part.state === 'streaming')
      || activeToolActions.length > 0
      || toolCallParts.some(part => (
        (isToolCallPart(part) || isMcpToolCallPart(part))
        && (part.state === 'pending' || part.state === 'running')
      ))
    )
    const isTerminalMessage = Boolean(
      !isStreaming
      && (isErroredMessage || isManuallyStoppedMessage || message.metadata?.isStopped),
    )
    const isChainOfThoughtStreaming = Boolean(
      !isTerminalMessage
      && (hasActiveThoughtActivity || (isStreaming && !hasTextContent))
    )
    const streamingStartRef = React.useRef<number | null>(null)
    const [streamingElapsedMs, setStreamingElapsedMs] = React.useState<number | null>(null)

    React.useEffect(() => {
      if (!isChainOfThoughtStreaming) {
        streamingStartRef.current = null
        setStreamingElapsedMs(null)
        return
      }
      const createdAtMs = message.createdAt ? new Date(message.createdAt).getTime() : NaN
      const baseStart = Number.isFinite(createdAtMs) && createdAtMs <= Date.now()
        ? createdAtMs
        : (streamingStartRef.current ?? Date.now())
      streamingStartRef.current = baseStart

      const updateElapsed = () => {
        setStreamingElapsedMs(Math.max(1000, Date.now() - baseStart))
      }
      updateElapsed()
      const timer = window.setInterval(updateElapsed, 1000)
      return () => window.clearInterval(timer)
    }, [isChainOfThoughtStreaming, message.createdAt])

    const formatThoughtDuration = React.useCallback((durationMs: number) => {
      const totalSeconds = Math.max(1, Math.ceil(durationMs / 1000))
      const minutes = Math.floor(totalSeconds / 60)
      const seconds = totalSeconds % 60
      return minutes === 0
        ? tReasoning('durationSeconds', { seconds })
        : seconds === 0
          ? tReasoning('durationMinutes', { minutes })
          : tReasoning('durationMinutesSeconds', { minutes, seconds })
    }, [tReasoning])
    const activeElapsedLabel = React.useMemo(() => {
      if (!isChainOfThoughtStreaming || streamingElapsedMs == null) return undefined
      return formatThoughtDuration(streamingElapsedMs)
    }, [formatThoughtDuration, isChainOfThoughtStreaming, streamingElapsedMs])
    // Convert task state to step status
    const getStepStatus = React.useCallback((state: TaskPart['state']) => {
      switch (state) {
        case 'running': return 'active' as const
        case 'completed': return 'complete' as const
        case 'error': return 'error' as const
        default: return 'pending' as const
      }
    }, [])

    // Render task title based on type and state
    const getTaskTitle = React.useCallback((taskPart: TaskPart) => {
      if (taskPart.taskType === 'rag') {
        const info = (taskPart.info && typeof taskPart.info === 'object') ? taskPart.info as Record<string, unknown> : null
        const sourceCount = typeof info?.count === 'number' ? info.count : typeof taskPart.info === 'number' ? taskPart.info : null
        if (taskPart.state === 'completed' && sourceCount !== null) {
          return tTask('foundSources', { count: sourceCount })
        }
        return tTask('searchingKnowledge')
      }
      if (taskPart.taskType === 'compression') {
        const compression = getCompressionEventInfo(taskPart)
        const summaryTurns = compression?.summaryTurns ?? null
        const actions = compression?.actions ?? []
        const schemasShed = actions.includes('provider_overflow_tool_schemas_shed')
        const historyOmitted = actions.includes('provider_overflow_history_omitted')
        const fallbackWithoutSummary = compression?.stage === 'fallback' || actions.includes('summary_fallback') || (schemasShed && historyOmitted)
        const summarized = actions.includes('context_summary') || (summaryTurns !== null && summaryTurns > 0)
        const compactedToolResults = actions.includes('tool_result_compacted') || compression?.stage === 'micro'

        if (taskPart.state === 'completed') {
          if (fallbackWithoutSummary) {
            if (schemasShed && !historyOmitted) return tTask('toolSchemasShed')
            return schemasShed
              ? tTask('compressionWithoutSummaryAndSchemas')
              : tTask('compressionWithoutSummary')
          }
          if (summarized && compactedToolResults) return tTask('compressionCombined')
          if (compactedToolResults) return tTask('toolResultsCompacted')
          return tTask('compressionCompleted')
        }
        if (compression?.stage === 'micro') return tTask('compactingToolResults')
        if (compression?.stage === 'fallback') return tTask('condensingContext')
        return tTask('compressingContext')
      }
      // Thinking and generating tasks do not have a separate visible step.
      return ''
    }, [tTask])

    // Convert tool call state to step status
    const getToolCallStepStatus = React.useCallback((state: 'pending' | 'running' | 'done' | 'error' | undefined) => {
      switch (state) {
        case 'running': return 'active' as const
        case 'done': return 'complete' as const
        case 'error': return 'error' as const
        default: return 'pending' as const
      }
    }, [])

    // Get tool call label with state (prefer semantic input-derived label)
    const getToolCallLabel = React.useCallback((toolPart: ToolCallPart | McpToolCallPart) => {
      const name = isToolCallPart(toolPart)
        ? getToolDisplayName(toolPart.toolName, toolPart.toolDisplayName)
        : `${toolPart.serverName}/${toolPart.toolName}`
      if (isToolCallPart(toolPart) && toolPart.toolName === 'ask_user' && toolPart.state === 'pending') {
        return t('askUserWaiting')
      }
      if (isToolCallPart(toolPart) && toolPart.toolName === 'ask_user' && toolPart.state === 'done') {
        return t('askUserAnswered')
      }
      const semantic = getSemanticToolCallLabel(toolPart, name, tReasoning)
      if (semantic) {
        return toolPart.state === 'error'
          ? tReasoning('stepFailedSuffix', { label: semantic })
          : semantic
      }
      switch (toolPart.state) {
        case 'running': return t('toolRunning', { name })
        case 'done': return t('toolCompleted', { name })
        case 'error': return t('toolFailed', { name })
        default: return name
      }
    }, [getToolDisplayName, t, tReasoning])

    const renderOrdinaryPart = React.useCallback((part: MessagePart, index: number) => {
      if (isReasoningPart(part) || isTaskPart(part)) {
        return null
      }
      return renderPart ? renderPart(part, index) : renderDefaultPart(part, index)
    }, [renderDefaultPart, renderPart])

    const getTraceGroupTitle = React.useCallback((
      groupEntries: IndexedMessagePart[],
      groupIsStreaming: boolean,
      isSingleTraceGroup: boolean,
    ) => {
      const groupParts = groupEntries.map(({ part }) => part)
      const groupReasoningParts = groupParts.filter(isReasoningPart)
      const groupTaskParts = groupParts.filter((part): part is TaskPart => (
        isTaskPart(part) && part.taskType !== 'thinking' && part.taskType !== 'generating'
      ))
      const groupToolCallParts = groupParts.filter((part) => isToolCallPart(part) || isMcpToolCallPart(part))
      let groupUnpairedResultCount = 0
      for (const { part, index } of groupEntries) {
        if ((isToolResultPart(part) || isMcpToolResultPart(part)) && !pairedToolResultIndexes.has(index)) {
          groupUnpairedResultCount += 1
        }
      }
      const groupToolCount = groupToolCallParts.length + groupUnpairedResultCount
      const hasGroupTools = groupToolCount > 0 && !hideToolCalls
      const hasGroupReasoning = groupReasoningParts.length > 0

      if (groupIsStreaming) {
        const groupActiveActions = getActiveToolActions(groupParts)
        const groupHasActiveMcp = groupParts.some((part) => (
          isMcpInvocationPart(part) && (part.state === 'pending' || part.state === 'running')
        ))
        const groupHeaderActions = groupHasActiveMcp
          ? getActiveToolActions(groupParts.filter((part) => !isMcpInvocationPart(part)))
          : groupActiveActions
        const groupHasActiveActivity = (
          groupTaskParts.some((part) => part.state === 'running')
          || groupReasoningParts.some((part) => part.state === 'streaming')
          || groupActiveActions.length > 0
          || groupToolCallParts.some((part) => part.state === 'pending' || part.state === 'running')
        )

        if (groupHasActiveActivity) {
          if (groupHeaderActions.length === 1) {
            const action = groupHeaderActions[0]
            const runningNonMcp = groupParts.filter((part): part is ToolCallPart => (
              isToolCallPart(part)
              && !part.toolName.trim().toLowerCase().startsWith(MCP_TOOL_NAME_PREFIX)
              && part.toolName.toLowerCase() !== 'ask_user'
              && (part.state === 'running' || part.state === 'pending')
            ))
            if (runningNonMcp.length === 1) {
              const semantic = getSemanticToolCallLabel(runningNonMcp[0], action.displayName, tReasoning)
              if (semantic) return semantic
            }
            switch (action.category) {
              case 'reading_file': return tReasoning('actionReadingFile')
              case 'editing_file': return tReasoning('actionEditingFile')
              case 'browsing_dir': return tReasoning('actionBrowsingDir')
              case 'running_code': return tReasoning('actionRunningCode')
              case 'executing_command': return tReasoning('actionExecutingCommand')
              case 'calculating': return tReasoning('actionCalculating')
              case 'searching_web': return tReasoning('actionSearchingWeb')
              case 'searching_kb': return tReasoning('actionSearchingKb')
              case 'generating_media': return tReasoning('actionGeneratingMedia')
              case 'collecting_artifacts': return tReasoning('actionCollectingArtifacts')
              case 'querying_custom': return tReasoning('actionQueryingTool', { tool: action.displayName })
              case 'sending_custom': return tReasoning('actionSendingTool', { tool: action.displayName })
              case 'creating_custom': return tReasoning('actionCreatingTool', { tool: action.displayName })
              case 'requesting_custom': return tReasoning('actionRequestingTool', { tool: action.displayName })
              default: return tReasoning('actionCallingTool', { tool: action.displayName })
            }
          }
          if (groupHeaderActions.length > 1) {
            return tReasoning('actionCallingToolsParallel', { count: groupHeaderActions.length })
          }
          if (groupHasActiveMcp) {
            return tReasoning('thinkingDefault')
          }
          return hasGroupReasoning || !hasGroupTools ? tReasoning('thinkingDefault') : tTask('executingTools')
        }
        return hasGroupReasoning || !hasGroupTools ? tReasoning('thinkingDefault') : tTask('executingTools')
      }

      if (!hideToolCalls) {
        const summary = summarizeCompletedTraceActions(groupParts, groupUnpairedResultCount, tReasoning)
        if (summary) {
          if (isSingleTraceGroup && timing?.duration_ms != null) {
            return tReasoning('summaryWithDuration', {
              summary,
              duration: formatThoughtDuration(timing.duration_ms),
            })
          }
          return summary
        }
      }

      if (isSingleTraceGroup && timing?.duration_ms != null) {
        return tReasoning('workedFor', { duration: formatThoughtDuration(timing.duration_ms) })
      }

      let groupReasoningDuration = 0
      let hasGroupDuration = false
      for (const part of groupReasoningParts) {
        if (typeof part.duration === 'number' && part.duration > 0) {
          groupReasoningDuration += part.duration
          hasGroupDuration = true
        }
      }
      if (hasGroupDuration) {
        return tReasoning('thoughtForDuration', { duration: formatThoughtDuration(groupReasoningDuration) })
      }

      if (!hasGroupReasoning && groupTaskParts.length > 0) {
        const lastTask = groupTaskParts[groupTaskParts.length - 1]
        const taskTitle = getTaskTitle(lastTask)
        if (taskTitle) return taskTitle
      }

      if (!hasGroupReasoning && hasGroupTools) {
        return tTask('toolsExecuted', { count: groupToolCount })
      }

      return tReasoning('thought')
    }, [formatThoughtDuration, getTaskTitle, hideToolCalls, pairedToolResultIndexes, tReasoning, tTask, timing])

    const buildChainOfThoughtSteps = React.useCallback((groupEntries: IndexedMessagePart[]) => {
      const steps: React.ReactNode[] = []

      groupEntries.forEach(({ part, index }) => {
        if (isTaskPart(part)) {
          if (part.taskType === 'rag') {
            const info = (part.info && typeof part.info === 'object') ? part.info as Record<string, unknown> : null
            const query = typeof info?.query === 'string' ? info.query : undefined
            const contexts = Array.isArray(info?.contexts)
              ? info.contexts
              : allSources.filter(isSourceDocumentPart).map((src) => ({
                  document_id: src.documentId,
                  document_name: src.documentName,
                  content: src.content,
                  score: src.metadata?.score,
                  kb_id: src.metadata?.kb_id,
                  kb_name: src.metadata?.kb_name,
                }))
            const toolState = part.state === 'error'
              ? 'output-error'
              : part.state === 'completed'
                ? 'output-available'
                : part.state === 'running'
                  ? 'input-available'
                  : 'input-streaming'

            steps.push(
              <ChainOfThoughtStep
                key={`rag-${index}`}
                icon={SearchIcon}
                label={getTaskTitle(part)}
                status={getStepStatus(part.state)}
              >
                <Tool defaultOpen={false} className="mt-2">
                  <ToolHeader
                    title={tTask('searchingKnowledge')}
                    type="tool-call"
                    state={toolState}
                  />
                  <AIToolContent>
                    {query && (
                      <ToolInput input={{ query }} />
                    )}
                    {part.state === 'completed' && (
                      <ToolOutput
                        output={{
                          count: contexts.length,
                          contexts: contexts.length > 0 ? contexts : [],
                        }}
                        errorText={undefined}
                      />
                    )}
                  </AIToolContent>
                </Tool>
              </ChainOfThoughtStep>
            )
          } else if (part.taskType === 'compression') {
            const compression = getCompressionEventInfo(part)
            const schemasShed = compression?.actions.includes('provider_overflow_tool_schemas_shed') ?? false
            const historyOmitted = compression?.actions.includes('provider_overflow_history_omitted') ?? false
            const showFallbackHint = part.state === 'completed'
              && compression !== null
              && (compression.stage === 'fallback' || compression.actions.includes('summary_fallback') || schemasShed)
            steps.push(
              <ChainOfThoughtStep
                key={`compression-${index}`}
                iconContent={<Timer />}
                label={getTaskTitle(part)}
                status={getStepStatus(part.state)}
              >
                {showFallbackHint && (
                  <p className="text-[11px] leading-relaxed text-muted-foreground/80">
                    {schemasShed && !historyOmitted
                      ? tTask('toolSchemasShedHint')
                      : schemasShed
                        ? tTask('compressionWithoutSummaryAndSchemasHint')
                        : tTask('compressionWithoutSummaryHint')}
                  </p>
                )}
              </ChainOfThoughtStep>
            )
          }
          return
        }

        if (isToolCallPart(part) || isMcpToolCallPart(part)) {
          const result = toolResultsByCallIndex.get(index)
          if (hideToolCalls) return

          // Progress decorates only a still-running call, and only when the
          // server reported a determinate total.
          const progressPercent =
            part.state === 'running' ? getToolProgressPercent(part.progress) : null
          const stepLabel =
            isToolCallPart(part) && part.toolName === 'ask_user' && result && isToolResultPart(result) && result.output && typeof result.output === 'object' && 'skipped' in result.output && result.output.skipped === true
              ? t('askUserSkipped')
              : getToolCallLabel(part)

          steps.push(
            <ChainOfThoughtStep
              key={`tool-${part.toolCallId}-${index}`}
              collapsible
              iconContent={getTraceToolIcon(part.toolName, isMcpToolCallPart(part), part.input, isToolCallPart(part) ? part.toolDisplayName : undefined)}
              label={stepLabel}
              description={
                progressPercent === null ? undefined : (
                  // Polite live region: the trace line has no other status
                  // semantics, so a screen reader would otherwise never hear
                  // the tick advance.
                  <span role="status" aria-live="polite">{progressPercent}%</span>
                )
              }
              status={getToolCallStepStatus(part.state)}
            >
              <ToolInput input={part.input} />
              {result && (isToolResultPart(result) || isMcpToolResultPart(result)) && (
                (isToolResultPart(result) && shouldDisplayMediaResultInBody(result.output))
                  ? null
                  : renderToolResultContent(result.output, result.isError)
              )}
            </ChainOfThoughtStep>
          )
          return
        }
        if (isToolResultPart(part) || isMcpToolResultPart(part)) {
          if (hideToolCalls || pairedToolResultIndexes.has(index)) return
          const toolName = isToolResultPart(part)
            ? getToolDisplayName(part.toolName, part.toolDisplayName)
            : `${part.serverName}/${part.toolName}`

          steps.push(
            <ChainOfThoughtStep
              key={`tool-result-${part.toolCallId}-${index}`}
              collapsible
              iconContent={getTraceToolIcon(part.toolName, isMcpToolResultPart(part), undefined, isToolResultPart(part) ? part.toolDisplayName : undefined)}
              label={part.isError ? t('toolFailed', { name: toolName }) : t('toolCompleted', { name: toolName })}
              status={part.isError ? 'error' : 'complete'}
            >
              {renderToolResultContent(part.output, part.isError)}
            </ChainOfThoughtStep>
          )
          return
        }
        if (isReasoningPart(part)) {
          steps.push(
            <ChainOfThoughtStep
              key={`reasoning-${index}`}
              collapsible
              icon={Brain}
              label={part.state === 'streaming'
                ? tReasoning('thinking')
                : part.duration != null
                  ? tReasoning('thoughtForDuration', { duration: formatThoughtDuration(part.duration) })
                  : tReasoning('thought')}
              status={part.state === 'streaming' ? 'active' : 'complete'}
            >
              {part.text && (
                <pre className="max-h-64 overflow-y-auto text-xs text-muted-foreground/70 whitespace-pre-wrap break-words font-sans">
                  {part.text}
                </pre>
              )}
            </ChainOfThoughtStep>
          )
        }
      })

      return steps
    }, [
      allSources,
      getStepStatus,
      formatThoughtDuration,
      getToolDisplayName,
      getTaskTitle,
      getToolCallLabel,
      getToolCallStepStatus,
      pairedToolResultIndexes,
      hideToolCalls,
      renderToolResultContent,
      t,
      tReasoning,
      tTask,
      toolResultsByCallIndex,
    ])

    const renderVisibleContent = React.useCallback(() => {
      if (!isAssistant) {
        const rendered: React.ReactNode[] = []
        for (const { part, index } of visibleContentEntries) {
          if (isTextPart(part) && part.text.length === 0) continue
          rendered.push(renderOrdinaryPart(part, index))
        }
        return rendered
      }

      let seenTraceCount = 0
      const isSingleTraceGroup = traceBlockCount === 1
      const groupHasActiveActivity = (entries: IndexedMessagePart[]) => entries.some(({ part }) => (
        (isTaskPart(part) && part.state === 'running')
        || (isReasoningPart(part) && part.state === 'streaming')
        || ((isToolCallPart(part) || isMcpToolCallPart(part)) && (part.state === 'pending' || part.state === 'running'))
      ))
      // At most one trace may report active work: a running call can stop being
      // the last block when narration streams after it, but stale running parts
      // must not stack loaders across groups. Select the latest active group.
      let activeTraceGroupIndex = -1
      if (!isTerminalMessage) {
        for (let index = timelineBlocks.length - 1; index >= 0; index -= 1) {
          const block = timelineBlocks[index]
          if (block.kind === 'trace' && groupHasActiveActivity(block.entries)) {
            activeTraceGroupIndex = index
            break
          }
        }
      }
      return timelineBlocks.map((block, blockIndex) => {
        if (block.kind === 'trace') {
          seenTraceCount += 1
          const isLastBlock = blockIndex === timelineBlocks.length - 1
          const isLastTraceGroup = seenTraceCount === traceBlockCount
          // Keep the running title/elapsed/loader on the active group until its
          // work settles. With no active group, the last block still carries the
          // loader while the message streams.
          const groupIsStreaming = Boolean(
            !isTerminalMessage
            && (
              blockIndex === activeTraceGroupIndex
              || (activeTraceGroupIndex === -1 && isLastBlock && isStreaming)
            )
          )
          const firstIndex = block.entries[0]?.index ?? blockIndex
          return (
            <ChainOfThought
              key={`trace-${firstIndex}`}
              isStreaming={groupIsStreaming}
              open={isLastTraceGroup ? chainOfThoughtOpen : undefined}
              onOpenChange={isLastTraceGroup ? onChainOfThoughtOpenChange : undefined}
              defaultOpen={false}
            >
              <ChainOfThoughtHeader
                icon={isStreaming && groupIsStreaming ? undefined : null}
                title={getTraceGroupTitle(block.entries, groupIsStreaming, isSingleTraceGroup)}
                description={groupIsStreaming ? activeElapsedLabel : undefined}
              />
              <ChainOfThoughtContent>
                {buildChainOfThoughtSteps(block.entries)}
              </ChainOfThoughtContent>
            </ChainOfThought>
          )
        }
        return renderOrdinaryPart(block.entry.part, block.entry.index)
      })
    }, [
      activeElapsedLabel,
      buildChainOfThoughtSteps,
      chainOfThoughtOpen,
      getTraceGroupTitle,
      isAssistant,
      isStreaming,
      isTerminalMessage,
      onChainOfThoughtOpenChange,
      renderOrdinaryPart,
      timelineBlocks,
      traceBlockCount,
      visibleContentEntries,
    ])


    const messageBody = React.useMemo(() => (
      <>
        {isUser && fileParts.length > 0 && (
          <MessageAttachments>
            {fileParts.map((part, index) =>
              renderPart ? renderPart(part, index) : renderDefaultPart(part, index)
            )}
          </MessageAttachments>
        )}

        <MessageContent>
          {isUser && runInputLabel && (
            <div className="mb-1 text-xs text-muted-foreground">{runInputLabel}</div>
          )}
          {isEditing ? (
            <div className="space-y-2">
              <Textarea
                value={editDraft}
                onChange={(event) => setEditDraft(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === 'Escape') {
                    event.preventDefault()
                    cancelEdit()
                  }
                  if ((event.metaKey || event.ctrlKey) && event.key === 'Enter') {
                    event.preventDefault()
                    void saveEdit()
                  }
                }}
                placeholder={t('editPlaceholder')}
                className="min-h-24 resize-y bg-background text-foreground"
                autoFocus
              />
              <div className="flex justify-end gap-2">
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={cancelEdit}
                >
                  {t('cancelEdit')}
                </Button>
                <Button
                  type="button"
                  size="sm"
                  onClick={() => void saveEdit()}
                  disabled={!editDraft.trim()}
                >
                  {t('saveEdit')}
                </Button>
              </div>
            </div>
          ) : isLoadingMessage ? (
            <TraceLine>
              <TraceIcon className="size-7">
                <ThinkingLoader className="size-7" />
              </TraceIcon>
              <TraceTitle>{loadingLabel ?? t('thinking')}</TraceTitle>
            </TraceLine>
          ) : (
            renderVisibleContent()
          )}
          {isErroredMessage && (
            <div
              className={cn(
                'group/error rounded-xl border border-border/70 bg-muted/35 px-3.5 py-2.5 text-xs',
                !isStandaloneErrorMessage && 'mt-3'
              )}
            >
              <div className="flex items-start gap-2.5">
                <div className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-md bg-destructive/10 text-destructive">
                  <AlertTriangle className="h-3.5 w-3.5" />
                </div>
                <div className="min-w-0 flex-1 space-y-1.5">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-[13px] leading-relaxed text-foreground">
                      {showPreservedErrorNote ? preservedErrorNote : (displayErrorMessage ?? t('error'))}
                    </span>
                    {(typeof message.metadata?.errorCode === 'number'
                      || (showErrorDetail && typeof message.metadata?.errorCode === 'string' && message.metadata.errorCode)) && (
                      <code className="rounded bg-destructive/10 px-1.5 py-0.5 font-mono text-[10px] text-destructive">
                        {t('errorCode')} {String(message.metadata.errorCode)}
                      </code>
                    )}
                  </div>
                  {showErrorDetail && streamErrorDetail && (
                    <div className="mt-1 rounded-lg border border-destructive/20 bg-destructive/5 p-2.5 text-destructive">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-medium">{t('errorDetail')}</span>
                        <button
                          type="button"
                          onClick={handleCopyErrorDetail}
                          className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[11px] hover:bg-destructive/10 cursor-pointer"
                        >
                          {copiedErrorDetail ? <Check className="h-3 w-3" /> : <Copy className="h-3 w-3" />}
                          <span>{copiedErrorDetail ? t('copied') : t('copyErrorDetail')}</span>
                        </button>
                      </div>
                      <pre className="mt-1 whitespace-pre-wrap break-all font-mono text-[11px] leading-relaxed">
                        {streamErrorDetail}
                      </pre>
                    </div>
                  )}
                </div>
                {(conversationId || streamRunId) && (
                  <Tooltip>
                    <TooltipTrigger
                      render={
                        <button
                          type="button"
                          onClick={handleCopyDiagnosticIds}
                          aria-label={t('diagnosticInfo')}
                          className="mt-0.5 inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-md text-muted-foreground opacity-0 transition-opacity hover:bg-muted hover:text-foreground focus-visible:opacity-100 group-hover/error:opacity-100 group-focus-within/error:opacity-100 [@media(hover:none)]:opacity-100 cursor-pointer"
                        >
                          {copiedDiagnosticIds ? <Check className="h-3.5 w-3.5" /> : <AlertCircle className="h-3.5 w-3.5" />}
                        </button>
                      }
                    />
                    <TooltipContent side="top" align="end" sideOffset={6} className="max-w-xs space-y-1 p-2.5 text-[11px]">
                      {conversationId && (
                        <div className="flex items-center justify-between gap-3">
                          <span className="shrink-0 opacity-75">{t('conversationId')}:</span>
                          <code className="font-mono text-[10px]">{conversationId}</code>
                        </div>
                      )}
                      {streamRunId && (
                        <div className="flex items-center justify-between gap-3">
                          <span className="shrink-0 opacity-75">{t('runId')}:</span>
                          <code className="font-mono text-[10px]">{streamRunId}</code>
                        </div>
                      )}
                    </TooltipContent>
                  </Tooltip>
                )}
              </div>
            </div>
          )}
          {isAssistant && isManuallyStoppedMessage && (
            <div className="mt-3 flex items-center gap-1.5 text-xs text-muted-foreground">
              <Square className="h-3 w-3 shrink-0 fill-current" />
              <span>{t('manuallyStopped')}</span>
            </div>
          )}
        </MessageContent>

        {isAssistant && !hideCitations && citedSources.length > 0 && (
          <SourceContent sources={citedSources} onOpenCodePreview={onOpenCodePreview} />
        )}
      </>
    ), [
      citedSources,
      cancelEdit,
      conversationId,
      copiedDiagnosticIds,
      copiedErrorDetail,
      displayErrorMessage,
      editDraft,
      fileParts,
      handleCopyDiagnosticIds,
      handleCopyErrorDetail,
      isAssistant,
      hideCitations,
      isEditing,
      isErroredMessage,
      isLoadingMessage,
      loadingLabel,
      message.metadata,
      isManuallyStoppedMessage,
      isStandaloneErrorMessage,
      isUser,
      onOpenCodePreview,
      preservedErrorNote,
      renderDefaultPart,
      renderPart,
      renderVisibleContent,
      runInputLabel,
      saveEdit,
      showErrorDetail,
      showPreservedErrorNote,
      streamErrorDetail,
      streamRunId,
      t,
    ])

    return (
      <div
        ref={ref}
        className={cn('w-full py-3', className)}
        data-role={message.role}
        {...props}
      >
        <div className="mx-auto max-w-3xl px-4">
          <AIMessage from={message.role}>
            {messageBody}
            {afterContent}

            {/* Actions for user messages */}
            {isUser && !isStreaming && !isEditing && textContent && !hideMessageActions && (showCopy || onEditMessage || onSwitchVersion) && (
              <MessageActions className="transition-opacity opacity-0 group-hover:opacity-100 justify-end">
                {(message.versionCount ?? 1) > 1 && onSwitchVersion && (
                  <div className="flex items-center gap-0.5 text-muted-foreground">
                    <button
                      className="p-1 rounded hover:bg-muted disabled:opacity-30 disabled:cursor-not-allowed"
                      onClick={() => onSwitchVersion((message.versionNumber ?? 1) - 2)}
                      disabled={(message.versionNumber ?? 1) <= 1}
                    >
                      <ChevronLeft className="h-3.5 w-3.5" />
                    </button>
                    <span className="text-xs tabular-nums min-w-[3ch] text-center">
                      {message.versionNumber ?? 1}/{message.versionCount ?? 1}
                    </span>
                    <button
                      className="p-1 rounded hover:bg-muted disabled:opacity-30 disabled:cursor-not-allowed"
                      onClick={() => onSwitchVersion(message.versionNumber ?? 1)}
                      disabled={(message.versionNumber ?? 1) >= (message.versionCount ?? 1)}
                    >
                      <ChevronRight className="h-3.5 w-3.5" />
                    </button>
                  </div>
                )}
                {showCopy && (
                  <MessageAction
                    tooltip={copied ? t('copied') : t('copy')}
                    onClick={handleCopy}
                  >
                    {copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
                  </MessageAction>
                )}
                {onEditMessage && !isReadOnlyMessage && (
                  <MessageAction tooltip={t('edit')} onClick={startEdit}>
                    <Pencil className="h-4 w-4" />
                  </MessageAction>
                )}
              </MessageActions>
            )}

            {/* Actions for assistant messages */}
            {isAssistant && !isStreaming && hasMessageContent && !hideMessageActions && hasAssistantActions && (
           <MessageActions className={cn("transition-opacity", isSpeakingThisMessage ? "opacity-100" : "opacity-0 group-hover:opacity-100")}>
                {/* Version switcher */}
                {(message.versionCount ?? 1) > 1 && onSwitchVersion && (
                  <div className="flex items-center gap-0.5 text-muted-foreground">
                    <button
                      className="p-1 rounded hover:bg-muted disabled:opacity-30 disabled:cursor-not-allowed"
                      onClick={() => onSwitchVersion((message.versionNumber ?? 1) - 2)}
                      disabled={(message.versionNumber ?? 1) <= 1}
                    >
                      <ChevronLeft className="h-3.5 w-3.5" />
                    </button>
                    <span className="text-xs tabular-nums min-w-[3ch] text-center">
                      {message.versionNumber ?? 1}/{message.versionCount ?? 1}
                    </span>
                    <button
                      className="p-1 rounded hover:bg-muted disabled:opacity-30 disabled:cursor-not-allowed"
                      onClick={() => onSwitchVersion(message.versionNumber ?? 1)}
                      disabled={(message.versionNumber ?? 1) >= (message.versionCount ?? 1)}
                    >
                      <ChevronRight className="h-3.5 w-3.5" />
                    </button>
                  </div>
                )}
                {canListenOrCopy && (
                  <MessageAction
                    tooltip={isSpeechSupported ? (isSpeakingThisMessage ? t('stopListening') : t('listen')) : t('speechUnavailable')}
                    onClick={handleToggleSpeech}
                    disabled={!isSpeechSupported}
                  >
                    {isSpeakingThisMessage ? <Square className="h-4 w-4 fill-current" /> : <Volume2 className="h-4 w-4" />}
                  </MessageAction>
                )}
                {canListenOrCopy && showCopy && (
                  <MessageAction
                    tooltip={copied ? t('copied') : t('copy')}
                    onClick={handleCopy}
                  >
                    {copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
                  </MessageAction>
                )}
                {onRegenerate && !isReadOnlyMessage && (
                  <MessageAction
                    tooltip={t('regenerate')}
                    onClick={onRegenerate}
                  >
                    <RefreshCw className="h-4 w-4" />
                  </MessageAction>
                )}
                {usage && typeof usage.prompt_tokens === 'number' && (
                  <Popover>
                    <PopoverTrigger
                      render={
                        <button className="inline-flex items-center justify-center rounded-md text-sm font-medium h-7 w-7 hover:bg-accent hover:text-accent-foreground cursor-pointer transition-colors">
                          <Timer className="h-4 w-4" />
                          <span className="sr-only">{t('tokenStats')}</span>
                        </button>
                      }
                    />
                    <PopoverContent side="top" sideOffset={8} className="w-auto min-w-[200px] p-3 text-xs">
                      <TokenStatsContent usage={usage} timing={timing} t={t} />
                    </PopoverContent>
                  </Popover>
                )}
                {showFeedback && canListenOrCopy && (
                  <>
                    <MessageAction
                      tooltip={t('helpful')}
                      onClick={() => onFeedback?.('positive')}
                    >
                      <ThumbsUp className="h-4 w-4" />
                    </MessageAction>
                    <MessageAction
                      tooltip={t('notHelpful')}
                      onClick={() => onFeedback?.('negative')}
                    >
                      <ThumbsDown className="h-4 w-4" />
                    </MessageAction>
                  </>
                )}
              </MessageActions>
            )}
          </AIMessage>
        </div>
        
        {/* Image Lightbox */}
        <ImageLightbox
          src={imageSrc}
          alt={imageAlt}
          isOpen={lightboxOpen}
          onClose={closeLightbox}
        />
      </div>
    )
  }
)

function areMessagePropsEqual(prev: Readonly<MessageProps>, next: Readonly<MessageProps>) {
  return prev.message === next.message
    && prev.isStreaming === next.isStreaming
    && prev.loadingLabel === next.loadingLabel
    && prev.renderPart === next.renderPart
    && prev.afterContent === next.afterContent
    && prev.showCopy === next.showCopy
    && prev.showFeedback === next.showFeedback
    && prev.onRegenerate === next.onRegenerate
    && prev.onEditMessage === next.onEditMessage
    && prev.onFeedback === next.onFeedback
    && prev.onSwitchVersion === next.onSwitchVersion
    && prev.onSelectImageReference === next.onSelectImageReference
    && prev.onOpenCodePreview === next.onOpenCodePreview
    && prev.hideToolCalls === next.hideToolCalls
    && prev.hideMessageActions === next.hideMessageActions
    && prev.hideReasoning === next.hideReasoning
    && prev.hideCitations === next.hideCitations
    && prev.conversationId === next.conversationId
    && prev.showErrorDetail === next.showErrorDetail
    && prev.chainOfThoughtOpen === next.chainOfThoughtOpen
    && prev.onChainOfThoughtOpenChange === next.onChainOfThoughtOpenChange
    && prev.onRequestScrollIntoView === next.onRequestScrollIntoView
    && prev.className === next.className
}

export const Message = React.memo(MessageComponent, areMessagePropsEqual)

Message.displayName = 'Message'

/**
 * Token stats popover content
 */
function TokenStatsContent({
  usage,
  timing,
  t,
}: {
  usage: { prompt_tokens?: number; completion_tokens?: number; total_tokens?: number; cache_read_tokens?: number; cache_creation_tokens?: number }
  timing?: { first_token_ms: number | null; duration_ms: number; tokens_per_second: number | null }
  t: (key: string) => string
}) {
  const formatTime = (ms: number) => {
    if (ms >= 1000) return `${(ms / 1000).toFixed(1)}s`
    return `${ms}ms`
  }
  const promptTokens = usage.prompt_tokens ?? 0
  const completionTokens = usage.completion_tokens ?? 0
  const cacheReadTokens = usage.cache_read_tokens ?? 0
  const cacheCreationTokens = usage.cache_creation_tokens ?? 0

  return (
    <div className="space-y-1.5">
      <div className="flex justify-between gap-8">
        <span className="text-muted-foreground">{t('inputTokens')}</span>
        <span className="font-mono tabular-nums">{promptTokens.toLocaleString()}</span>
      </div>
      <div className="flex justify-between gap-8">
        <span className="text-muted-foreground">{t('outputTokens')}</span>
        <span className="font-mono tabular-nums">{completionTokens.toLocaleString()}</span>
      </div>
      {cacheReadTokens > 0 && (
        <div className="flex justify-between gap-8">
          <span className="text-muted-foreground">{t('cachedTokens')}</span>
          <span className="font-mono tabular-nums">{cacheReadTokens.toLocaleString()}</span>
        </div>
      )}
      {cacheCreationTokens > 0 && (
        <div className="flex justify-between gap-8">
          <span className="text-muted-foreground">{t('cacheCreationTokens')}</span>
          <span className="font-mono tabular-nums">{cacheCreationTokens.toLocaleString()}</span>
        </div>
      )}
      {timing?.first_token_ms != null && (
        <div className="flex justify-between gap-8">
          <span className="text-muted-foreground">{t('firstTokenTime')}</span>
          <span className="font-mono tabular-nums">{formatTime(timing.first_token_ms)}</span>
        </div>
      )}
      {timing?.duration_ms != null && (
        <div className="flex justify-between gap-8">
          <span className="text-muted-foreground">{t('totalTime')}</span>
          <span className="font-mono tabular-nums">{formatTime(timing.duration_ms)}</span>
        </div>
      )}
      {timing?.tokens_per_second != null && (
        <div className="flex justify-between gap-8">
          <span className="text-muted-foreground">{t('speed')}</span>
          <span className="font-mono tabular-nums">{timing.tokens_per_second}T/s</span>
        </div>
      )}
    </div>
  )
}


/**
 * Text content with lightweight inline citation markers.
 * Keep citation handling in string preprocessing so message rendering does not
 * run DOM TreeWalker / MutationObserver / portal work on every Streamdown update.
 */
function PreviewableMarkdownBlock({
  content,
  index,
  shouldParseIncompleteMarkdown,
  isStreaming,
  onOpenCodePreview,
  ...props
}: React.ComponentProps<typeof Block> & {
  isStreaming: boolean
  onOpenCodePreview?: (payload: ChatPreviewPayload) => void
}) {
  const blockRef = React.useRef<HTMLDivElement>(null)

  React.useLayoutEffect(() => {
    if (!isStreaming || !props.isIncomplete) return

    const body = blockRef.current?.querySelector<HTMLElement>('[data-streamdown="code-block-body"]')
    if (body) body.scrollTop = body.scrollHeight
  }, [content, isStreaming, props.isIncomplete])
  const parsedFence = !isStreaming ? parseCodeFence(content) : null
  const previewKind = parsedFence ? getPreviewKind(parsedFence.language, parsedFence.code) : null

  if (parsedFence && previewKind === 'mermaid' && onOpenCodePreview) {
    return (
      <InlineMermaidBlock
        code={parsedFence.code}
        fenceTitle={parsedFence.title}
        onOpenCodePreview={onOpenCodePreview}
      />
    )
  }

  if (parsedFence && onOpenCodePreview) {
    return (
      <PreviewableCodeBlock
        content={content}
        index={index}
        shouldParseIncompleteMarkdown={shouldParseIncompleteMarkdown}
        parsedFence={parsedFence}
        previewKind={previewKind}
        onOpenCodePreview={onOpenCodePreview}
        {...props}
      />
    )
  }

  const block = (
    <Block
      content={content}
      index={index}
      shouldParseIncompleteMarkdown={shouldParseIncompleteMarkdown}
      {...props}
    />
  )

  if (!isStreaming || !props.isIncomplete) {
    return block
  }

  return (
    <div ref={blockRef} data-chat-code-autoscroll="true">
      {block}
    </div>
  )
}

type AuthenticatedMarkdownImageProps = Omit<React.ComponentProps<'img'>, 'src' | 'alt'> & {
  src?: string
  alt?: string
  onPreview?: (src: string, alt?: string) => void
}

function AuthenticatedMarkdownImage({ src = '', alt = '', onPreview, ...props }: AuthenticatedMarkdownImageProps) {
  const t = useTranslations('chat.message')
  const asset = useAuthenticatedAssetUrl(src)

  if (!asset.src) {
    return <span className="text-muted-foreground">{alt || src}</span>
  }

  return (
    <span className="relative inline-block max-w-full">
      <img {...props} src={asset.src} alt={alt} loading="lazy" />
      {onPreview && (
        <button
          type="button"
          className="absolute right-2 top-2 inline-flex h-8 w-8 items-center justify-center rounded-md bg-background/90 text-foreground shadow-sm transition-colors hover:bg-background focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          aria-label={`${t('openCodePreview')}: ${alt || t('generatedImageAlt')}`}
          onClick={() => onPreview(asset.src as string, alt)}
        >
          <Eye className="h-4 w-4" />
        </button>
      )}
    </span>
  )
}

function isSameOriginChatLink(url: string) {
  if (typeof window === 'undefined') {
    return false
  }

  try {
    const resolvedUrl = new URL(url, window.location.href)
    return (
      (resolvedUrl.protocol === 'http:' || resolvedUrl.protocol === 'https:')
      && resolvedUrl.origin === window.location.origin
    )
  } catch {
    return false
  }
}

function getSandboxArtifactPreviewFile(src: string): FilePart | null {
  const authenticatedUrl = getAuthenticatedApiAssetUrl(src)
  if (!authenticatedUrl) return null

  try {
    const parsedUrl = new URL(
      authenticatedUrl,
      typeof window !== 'undefined' ? window.location.origin : 'http://localhost',
    )
    if (!/^\/api\/v1\/upload\/files\/sandbox-artifacts\/\d{4}\/\d{2}\/[^/]+$/.test(parsedUrl.pathname)) {
      return null
    }

    const filename = decodeURIComponent(parsedUrl.pathname.slice(parsedUrl.pathname.lastIndexOf('/') + 1))
    if (!filename || filename.includes('/') || filename.includes('\\')) return null

    return {
      type: 'file',
      filename,
      url: `${parsedUrl.pathname}${parsedUrl.search}`,
    }
  } catch {
    return null
  }
}

function LinkSafetyModal({
  url,
  isOpen,
  onClose,
  onConfirm,
}: LinkSafetyModalProps) {
  const t = useTranslations('chat.message')

  if (!isOpen || typeof document === 'undefined') {
    return null
  }

  return ReactDOM.createPortal(
    <Dialog open={isOpen} onOpenChange={(open) => {
      if (!open) {
        onClose()
      }
    }}>
      <DialogContent showCloseButton={false} className="max-w-md">
        <DialogHeader>
          <DialogTitle>{t('linkSafetyTitle')}</DialogTitle>
        </DialogHeader>
        <div className="space-y-3 text-sm text-muted-foreground">
          <p>{t('linkSafetyDescription')}</p>
          <div className="break-all rounded-md bg-muted/50 px-3 py-2 font-mono text-xs text-foreground">
            {url}
          </div>
        </div>
        <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          <button
            type="button"
            className="inline-flex h-9 items-center justify-center rounded-md border border-input bg-background px-4 py-2 text-sm font-medium transition-colors hover:bg-accent hover:text-accent-foreground"
            onClick={onClose}
          >
            {t('linkSafetyCancel')}
          </button>
          <button
            type="button"
            className="inline-flex h-9 items-center justify-center rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground transition-colors hover:bg-primary/90"
            onClick={() => {
              onConfirm()
              onClose()
            }}
          >
            {t('linkSafetyContinue')}
          </button>
        </div>
      </DialogContent>
    </Dialog>,
    document.body
  )
}

type MarkdownCodeSegment = { text: string; isCode: boolean }

const OPENING_CODE_FENCE_REGEX = /^ {0,3}(`{3,}|~{3,})(.*)$/
const CLOSING_CODE_FENCE_REGEX = /^ {0,3}(`+|~+)[ \t]*$/

function consumeBlockquoteMarker(line: string, start: number): number | null {
  let index = start
  let spaces = 0
  while (spaces < 3 && line[index] === ' ') {
    index += 1
    spaces += 1
  }
  if (line[index] !== '>') return null
  index += 1
  if (line[index] === ' ') index += 1
  return index
}

function parseBlockquotePrefix(line: string): { depth: number; contentStart: number } {
  let contentStart = 0
  let depth = 0
  while (true) {
    const next = consumeBlockquoteMarker(line, contentStart)
    if (next === null) break
    contentStart = next
    depth += 1
  }
  return { depth, contentStart }
}

function stripBlockquoteDepth(line: string, depth: number): { matched: boolean; contentStart: number } {
  let contentStart = 0
  for (let index = 0; index < depth; index += 1) {
    const next = consumeBlockquoteMarker(line, contentStart)
    if (next === null) return { matched: false, contentStart }
    contentStart = next
  }
  return { matched: true, contentStart }
}

function measureLeadingIndent(text: string): { columns: number; chars: number } {
  let columns = 0
  let chars = 0
  while (chars < text.length) {
    if (text[chars] === ' ') {
      columns += 1
    } else if (text[chars] === '\t') {
      columns += 4
    } else {
      break
    }
    chars += 1
  }
  return { columns, chars }
}

function stripIndentColumns(text: string, columns: number): string {
  let consumed = 0
  let index = 0
  while (index < text.length && consumed < columns) {
    if (text[index] === ' ') {
      consumed += 1
    } else if (text[index] === '\t') {
      consumed += 4
    } else {
      break
    }
    index += 1
  }
  return text.slice(index)
}

function parseListMarkerContentIndent(
  content: string,
  indent: { columns: number; chars: number },
): { contentIndent: number; contentStart: number } | null {
  const rest = content.slice(indent.chars)
  const match = /^([-+*]|\d{1,9}[.)])(?:([ \t]+)|$)/.exec(rest)
  if (!match) return null
  const marker = match[1]
  if (/^[-*_]$/.test(marker)) {
    const body = rest.trimEnd()
    const markerChars = body.replace(/[ \t]/g, '')
    if (markerChars.length >= 3 && [...markerChars].every((char) => char === marker)) {
      return null
    }
  }
  const whitespace = match[2] ?? ''
  const whitespaceColumns = whitespace ? measureLeadingIndent(whitespace).columns : 0
  const padding = whitespaceColumns === 0 || whitespaceColumns > 4 ? 1 : whitespaceColumns
  const afterMarker = rest.slice(marker.length)
  const contentRemainder = stripIndentColumns(afterMarker, padding)
  return {
    contentIndent: indent.columns + marker.length + padding,
    contentStart: indent.chars + marker.length + afterMarker.length - contentRemainder.length,
  }
}

function splitInlineCodeSegmentsInContainer(text: string): MarkdownCodeSegment[] {
  const segments: MarkdownCodeSegment[] = []
  let proseStart = 0
  let index = 0

  while (index < text.length) {
    if (text[index] !== '`') {
      index += 1
      continue
    }

    let runEnd = index + 1
    while (runEnd < text.length && text[runEnd] === '`') runEnd += 1
    const runLength = runEnd - index

    let closeStart = -1
    let search = runEnd
    while (search < text.length) {
      if (text[search] !== '`') {
        search += 1
        continue
      }
      let candidateEnd = search + 1
      while (candidateEnd < text.length && text[candidateEnd] === '`') candidateEnd += 1
      if (candidateEnd - search === runLength) {
        closeStart = search
        break
      }
      search = candidateEnd
    }

    if (proseStart < index) {
      segments.push({ text: text.slice(proseStart, index), isCode: false })
    }
    if (closeStart < 0) {
      segments.push({ text: text.slice(index), isCode: true })
      return segments
    }
    segments.push({ text: text.slice(index, closeStart + runLength), isCode: true })
    index = closeStart + runLength
    proseStart = index
  }

  if (proseStart < text.length) {
    segments.push({ text: text.slice(proseStart), isCode: false })
  }
  return segments
}

function splitInlineCodeSegments(text: string): MarkdownCodeSegment[] {
  if (!text) return []

  const segments: MarkdownCodeSegment[] = []
  const pushContainer = (start: number, end: number) => {
    if (end > start) {
      segments.push(...splitInlineCodeSegmentsInContainer(text.slice(start, end)))
    }
  }

  let containerStart = 0
  let position = 0
  let previousQuoteDepth: number | null = null

  while (position < text.length) {
    const newlineIndex = text.indexOf('\n', position)
    const lineEnd = newlineIndex === -1 ? text.length : newlineIndex
    const nextLineStart = newlineIndex === -1 ? text.length : newlineIndex + 1
    const rawLine = text.slice(position, lineEnd)
    const line = rawLine.endsWith('\r') ? rawLine.slice(0, -1) : rawLine
    const { depth, contentStart } = parseBlockquotePrefix(line)
    const content = line.slice(contentStart)
    const isBlank = content.trim() === ''
    const isHeading = /^ {0,3}#{1,6}(?:[ \t]|$)/.test(content)
    const isListItem = /^[ \t]*(?:[-+*]|\d{1,9}[.)])(?:[ \t]+|$)/.test(content)
    const breaksBefore = previousQuoteDepth !== null && (
      isBlank || isHeading || isListItem || depth !== previousQuoteDepth
    )

    if (breaksBefore && position > containerStart) {
      pushContainer(containerStart, position)
      containerStart = position
    }
    if ((isBlank || isHeading) && nextLineStart > containerStart) {
      pushContainer(containerStart, nextLineStart)
      containerStart = nextLineStart
    }

    previousQuoteDepth = depth
    position = nextLineStart
  }

  if (containerStart < text.length) {
    pushContainer(containerStart, text.length)
  }
  return segments
}

function parseOpeningCodeFence(line: string): { char: '`' | '~'; length: number } | null {
  const match = OPENING_CODE_FENCE_REGEX.exec(line)
  if (!match) return null
  const marker = match[1]
  const char = marker[0] as '`' | '~'
  // Backtick fences cannot carry backticks in their info string.
  if (char === '`' && match[2].includes('`')) return null
  return { char, length: marker.length }
}

function isClosingCodeFence(line: string, char: '`' | '~', length: number): boolean {
  const match = CLOSING_CODE_FENCE_REGEX.exec(line)
  return Boolean(match && match[1][0] === char && match[1].length >= length)
}

function splitMarkdownCodeSegments(input: string): MarkdownCodeSegment[] {
  if (!input) return []

  const segments: MarkdownCodeSegment[] = []
  let proseStart = 0
  let position = 0
  let previousLineBlank = true
  let previousLineIndentedCode = false
  let activeQuoteDepth = 0
  let listContentIndents: number[] = []

  const pushProse = (end: number) => {
    if (end <= proseStart) return
    segments.push(...splitInlineCodeSegments(input.slice(proseStart, end)))
    proseStart = end
  }

  while (position < input.length) {
    const newlineIndex = input.indexOf('\n', position)
    const lineEnd = newlineIndex === -1 ? input.length : newlineIndex
    const nextLineStart = newlineIndex === -1 ? input.length : newlineIndex + 1
    const rawLine = input.slice(position, lineEnd)
    const line = rawLine.endsWith('\r') ? rawLine.slice(0, -1) : rawLine
    const { depth: quoteDepth, contentStart: quoteContentStart } = parseBlockquotePrefix(line)
    if (quoteDepth !== activeQuoteDepth) {
      listContentIndents = []
    }
    activeQuoteDepth = quoteDepth
    const content = line.slice(quoteContentStart)
    const isBlank = content.trim() === ''
    const indent = measureLeadingIndent(content)

    if (!isBlank) {
      while (
        listContentIndents.length > 0
        && listContentIndents[listContentIndents.length - 1] > indent.columns
      ) {
        listContentIndents.pop()
      }
    }

    let listContentIndent = listContentIndents[listContentIndents.length - 1] ?? 0
    const listMarkerContentInfo = isBlank
      ? null
      : parseListMarkerContentIndent(content, indent)
    const isListMarker = !isBlank
      && listMarkerContentInfo !== null
      && indent.columns - listContentIndent <= 3
    let listMarkerRemainder: string | null = null
    if (isListMarker && listMarkerContentInfo !== null) {
      listContentIndents.push(listMarkerContentInfo.contentIndent)
      listContentIndent = listMarkerContentInfo.contentIndent
      listMarkerRemainder = content.slice(listMarkerContentInfo.contentStart)
    }

    const openingFenceCandidate = isListMarker
      ? listMarkerRemainder
      : stripIndentColumns(content, listContentIndent)
    const openingFence = !isBlank && openingFenceCandidate !== null
      ? parseOpeningCodeFence(openingFenceCandidate)
      : null
    if (openingFence) {
      pushProse(position)
      const openingQuoteDepth = quoteDepth
      const openingListIndent = listContentIndent
      let blockEnd = nextLineStart
      let scan = nextLineStart
      while (scan < input.length) {
        const scanNewline = input.indexOf('\n', scan)
        const scanLineEnd = scanNewline === -1 ? input.length : scanNewline
        const scanNextLineStart = scanNewline === -1 ? input.length : scanNewline + 1
        const scanRawLine = input.slice(scan, scanLineEnd)
        const scanLine = scanRawLine.endsWith('\r') ? scanRawLine.slice(0, -1) : scanRawLine
        const quoteStrip = stripBlockquoteDepth(scanLine, openingQuoteDepth)
        if (!quoteStrip.matched) {
          break
        }
        const scanContent = scanLine.slice(quoteStrip.contentStart)
        if (openingListIndent > 0 && scanContent.trim() !== '') {
          const scanIndent = measureLeadingIndent(scanContent)
          if (scanIndent.columns < openingListIndent) {
            break
          }
        }
        const scanRelativeContent = stripIndentColumns(scanContent, openingListIndent)
        if (isClosingCodeFence(scanRelativeContent, openingFence.char, openingFence.length)) {
          blockEnd = scanNextLineStart
          break
        }
        blockEnd = scanNextLineStart
        scan = scanNextLineStart
      }
      segments.push({ text: input.slice(position, blockEnd), isCode: true })
      position = blockEnd
      proseStart = position
      previousLineBlank = false
      previousLineIndentedCode = false
      continue
    }

    const relativeIndent = indent.columns - listContentIndent
    if (
      !isBlank
      && !isListMarker
      && relativeIndent >= 4
      && (previousLineBlank || previousLineIndentedCode)
    ) {
      pushProse(position)
      segments.push({ text: input.slice(position, nextLineStart), isCode: true })
      position = nextLineStart
      proseStart = position
      previousLineBlank = false
      previousLineIndentedCode = true
      continue
    }

    previousLineBlank = isBlank
    previousLineIndentedCode = false
    position = nextLineStart
  }

  pushProse(input.length)
  return segments
}

const ESCAPED_MATH_BLOCK_REGEX = /\\\[([\s\S]*?)\\\]/g
const ESCAPED_MATH_INLINE_REGEX = /\\\(([\s\S]*?)\\\)/g
const BARE_MATH_BLOCK_REGEX = /(^|\n)\s*\[((?:\[[^[\]]*\]|[^[\]])*)\]\s*(?=\n|$)/g
const BARE_LATEX_INLINE_REGEX = /(^|[\s，。；：、])\(\s*((?:\([^()]*\)|[^()])*)\s*\)(?=$|[\s，。；：、,.!?])/g
const BARE_LATEX_FORMULA_LINE_REGEX = /^(\s*)(\\(?:cos|sin|tan|log|ln|text|frac|sqrt|sum|prod|int|mathbf|mathrm|mathbb|cdot|times|leq|geq)\b.*(?:=|\\frac|\\sum|\\sqrt|\\cdot).*)\s*$/
const MATH_COMMAND_REGEX = /\\[A-Za-z]+/
const TIGHT_STRONG_MARKER_REGEX = /\*\*([^*|\n]+?)\*\*(?=[\p{Script=Han}\p{Letter}\p{Number}])/gu
const MARKDOWN_TABLE_DELIMITER_CELL_REGEX = /^:?-{3,}:?$/

function markdownTableCells(line: string) {
  const trimmed = line.trim()
  if (!trimmed.includes('|')) return []
  const cells = trimmed.split('|')
  if (cells[0]?.trim() === '') cells.shift()
  if (cells.at(-1)?.trim() === '') cells.pop()
  return cells
}

function isMarkdownTableRow(line: string) {
  const cells = markdownTableCells(line)
  return cells.length >= 2 && cells.every((cell) => cell.trim().length > 0)
}

function isMarkdownTableDelimiter(line: string) {
  const cells = markdownTableCells(line)
  return cells.length >= 2 && cells.every((cell) => MARKDOWN_TABLE_DELIMITER_CELL_REGEX.test(cell.trim()))
}

function normalizeStrongMarkersOutsideTables(input: string) {
  const lines = input.split('\n')
  const tableLines = new Set<number>()

  for (let index = 0; index < lines.length; index += 1) {
    if (!isMarkdownTableDelimiter(lines[index])) continue

    let start = index - 1
    while (start >= 0 && isMarkdownTableRow(lines[start])) start -= 1
    let end = index + 1
    while (end < lines.length && isMarkdownTableRow(lines[end])) end += 1
    for (let row = start + 1; row < end; row += 1) tableLines.add(row)
  }

  return lines
    .map((line, index) => tableLines.has(index) ? line : line.replace(TIGHT_STRONG_MARKER_REGEX, '<strong>$1</strong>'))
    .join('\n')
}

function collectCitedSourceIds(parts: MessagePart[]) {
  const sourceIds = new Set<string>()
  for (const part of parts) {
    if (!isTextPart(part)) continue
    const text = part.text
    if (!text || (!text.includes('[[') && !text.includes('\ue200cite'))) continue

    for (const segment of splitMarkdownCodeSegments(text)) {
      if (segment.isCode) continue
      if (!segment.text.includes('[[') && !segment.text.includes('\ue200cite')) continue
      for (const match of segment.text.matchAll(CITATION_MARKER_REGEX)) {
        sourceIds.add(match[1])
      }
      for (const match of segmentMatchAll(segment.text, LEGACY_CITATION_MARKER_REGEX)) {
        sourceIds.add(match[1])
      }
    }
  }
  return sourceIds
}

function segmentMatchAll(text: string, regex: RegExp) {
  return text.matchAll(regex)
}
function normalizeTightStrongMarkers(input: string) {
  if (!input || !input.includes('**')) {
    return input || ''
  }

  return splitMarkdownCodeSegments(input)
    .map((segment) => {
      if (segment.isCode || !segment.text.includes('**')) {
        return segment.text
      }
      return normalizeStrongMarkersOutsideTables(segment.text)
    })
    .join('')
}


function normalizeBareLatexFormulaLines(input: string) {
  if (!input) {
    return ''
  }

  let insideMathBlock = false
  return input
    .split('\n')
    .map((line) => {
      if (line.trim() === '$$') {
        insideMathBlock = !insideMathBlock
        return line
      }
      if (insideMathBlock) {
        return line
      }
      const match = line.match(BARE_LATEX_FORMULA_LINE_REGEX)
      if (!match) {
        return line
      }
      return `${match[1]}$$\n${match[2].trim()}\n${match[1]}$$`
    })
    .join('\n')
}

function stripBlockquotePrefixesFromFormula(formula: string, depth: number): string {
  if (!formula.includes('\n')) return formula
  return formula
    .split('\n')
    .map((line, index) => {
      if (index === 0) return line
      const stripped = stripBlockquoteDepth(line, depth)
      return stripped.matched ? line.slice(stripped.contentStart) : line
    })
    .join('\n')
}

function replaceEscapedDisplayMathInContainer(
  match: string,
  formula: string,
  offset: number,
  whole: string,
): string {
  const lineStart = whole.lastIndexOf('\n', offset - 1) + 1
  const prefixPart = whole.slice(lineStart, offset)
  const quote = parseBlockquotePrefix(prefixPart)
  if (quote.depth === 0) {
    return `\n\n$$\n${formula}\n$$`
  }

  const quotePrefix = prefixPart.slice(0, quote.contentStart)
  const blankQuotePrefix = quotePrefix.replace(/[ \t]+$/, '')
  const before = prefixPart.slice(quote.contentStart)
  const matchEnd = offset + match.length
  const lineEnd = whole.indexOf('\n', matchEnd)
  const after = whole.slice(matchEnd, lineEnd === -1 ? whole.length : lineEnd)
  const hasBefore = before.trim() !== ''
  const hasAfter = after.trim() !== ''
  const normalizedFormula = stripBlockquotePrefixesFromFormula(formula, quote.depth).trim()
  const prefixedFormulaLines = normalizedFormula
    .split('\n')
    .map((line) => `${quotePrefix}${line}`)
    .join('\n')
  const leading = hasBefore ? `\n${blankQuotePrefix}\n${quotePrefix}` : ''
  const trailing = hasAfter ? `\n${quotePrefix}` : ''

  return `${leading}$$\n${prefixedFormulaLines}\n${quotePrefix}$$${trailing}`
}

function advanceDisplayMathRegion(lineContent: string, region: 'none' | 'dollars' | 'escaped') {
  let index = 0
  while (index < lineContent.length) {
    if (region === 'dollars') {
      const close = lineContent.indexOf('$$', index)
      if (close === -1) return region
      region = 'none'
      index = close + 2
      continue
    }
    if (region === 'escaped') {
      const close = lineContent.indexOf('\\]', index)
      if (close === -1) return region
      region = 'none'
      index = close + 2
      continue
    }
    const dollars = lineContent.indexOf('$$', index)
    const escaped = lineContent.indexOf('\\[', index)
    if (dollars === -1 && escaped === -1) return region
    if (escaped !== -1 && (dollars === -1 || escaped < dollars)) {
      region = 'escaped'
      index = escaped + 2
    } else {
      region = 'dollars'
      index = dollars + 2
    }
  }
  return region
}

function normalizeQuotedBareDisplayMath(input: string): string {
  if (!input.includes('[')) return input

  let changed = false
  let displayRegion: 'none' | 'dollars' | 'escaped' = 'none'
  const result: string[] = []
  for (const rawLine of input.split('\n')) {
    const line = rawLine.endsWith('\r') ? rawLine.slice(0, -1) : rawLine
    const quote = parseBlockquotePrefix(line)
    const content = line.slice(quote.contentStart)
    const insideDisplay = displayRegion !== 'none'

    if (quote.depth === 0 || insideDisplay) {
      result.push(rawLine)
      displayRegion = advanceDisplayMathRegion(content, displayRegion)
      continue
    }

    const match = /^\s*\[((?:\[[^[\]]*\]|[^[\]])*)\]\s*$/.exec(content)
    if (!match || !MATH_COMMAND_REGEX.test(match[1])) {
      result.push(rawLine)
      displayRegion = advanceDisplayMathRegion(content, displayRegion)
      continue
    }

    const prefix = line.slice(0, quote.contentStart)
    const normalizedFormula = match[1].trim()
    result.push(
      `${prefix}$$`,
      ...normalizedFormula.split('\n').map((formulaLine) => `${prefix}${formulaLine}`),
      `${prefix}$$`,
    )
    changed = true
  }
  return changed ? result.join('\n') : input
}

function normalizeBareMathDelimiters(input: string) {
  if (!input) {
    return ''
  }

  return splitMarkdownCodeSegments(input)
    .map((segment) => {
      if (segment.isCode) {
        return segment.text
      }
      return normalizeQuotedBareDisplayMath(normalizeBareLatexFormulaLines(segment.text))
        .replace(ESCAPED_MATH_BLOCK_REGEX, replaceEscapedDisplayMathInContainer)
        .replace(ESCAPED_MATH_INLINE_REGEX, (_, formula: string) => `$${formula}$`)
        .replace(BARE_MATH_BLOCK_REGEX, (match, prefix: string, formula: string) => {
          if (!MATH_COMMAND_REGEX.test(formula)) {
            return match
          }
          return `${prefix}\n\n$$\n${formula.trim()}\n$$`
        })
        .replace(BARE_LATEX_INLINE_REGEX, (match, prefix: string, formula: string) => {
          if (!MATH_COMMAND_REGEX.test(formula)) {
            return match
          }
          return `${prefix}$${formula.trim()}$`
        })
    })
    .join('')
}

function normalizeMessageText(input: string) {
  const normalized = normalizeBareMathDelimiters(input)
  return normalizeTightStrongMarkers(normalized)
}
function prepareCitationMarkdown(
  text: string,
  sources: CitationSourcePart[],
  hideCitations: boolean,
  processCitations = true
) {
  const normalizedText = normalizeMessageText(text)
  if (!processCitations) return normalizedText
  if (hideCitations) return stripCitationMarkers(normalizedText)
  const hasCitationPrefix = normalizedText.includes('[[') || normalizedText.includes('\ue200')

  if (!hasCitationPrefix) {
    return normalizedText
  }

  let sourceIndexById: Map<string, number> | null = null
  if (sources.length > 0) {
    sourceIndexById = new Map()
    for (let i = 0; i < sources.length; i++) {
      const id = sources[i].sourceId
      if (id && !sourceIndexById.has(id)) {
        sourceIndexById.set(id, i + 1)
      }
    }
  }

  const renderCitation = (_marker: string, sourceId: string) => {
    const index = sourceIndexById?.get(sourceId)
    return index ? `[${index}](${CITATION_HREF_PREFIX}${encodeURIComponent(sourceId)})` : ''
  }

  return splitMarkdownCodeSegments(normalizedText)
    .map((segment) => {
      if (!segment.text) return ''
      if (segment.isCode) {
        return stripCitationMarkers(segment.text)
      }
      if (!segment.text.includes('[[') && !segment.text.includes('\ue200')) {
        return segment.text
      }
      return segment.text
        .replace(CITATION_MARKER_REGEX, renderCitation)
        .replace(LEGACY_CITATION_MARKER_REGEX, renderCitation)
        .replace(CITATION_PROTOCOL_MARKER_REGEX, '')
        .replace(LEGACY_CITATION_PROTOCOL_MARKER_REGEX, '')
        .replace(INCOMPLETE_CITATION_SUFFIX_REGEX, '')
        .replace(LEGACY_INCOMPLETE_CITATION_SUFFIX_REGEX, '')
    })
    .join('')
}

export const TextWithCitations = React.memo(function TextWithCitations({
  text,
  sources,
  hideCitations = false,
  processCitations = true,
  isStreaming = false,
  activeSpeechSentence,
  onOpenCodePreview,
  onOpenImage,
}: {
  text: string
  sources: CitationSourcePart[]
  hideCitations?: boolean
  /** Set to false to render literal citation markers for non-chat Markdown. */
  processCitations?: boolean
  isStreaming?: boolean
  activeSpeechSentence?: string | null
  onOpenCodePreview?: (payload: ChatPreviewPayload) => void
  onOpenImage?: (src: string, alt?: string) => void
}) {
  const tSource = useTranslations('chat.source')
  const containerRef = React.useRef<HTMLDivElement>(null)

  const processedText = React.useMemo(() => (
    prepareCitationMarkdown(text, sources, hideCitations, processCitations)
  ), [text, sources, hideCitations, processCitations])
  const clearSpeechHighlight = React.useCallback(() => {
    const highlightedElements = containerRef.current?.querySelectorAll('mark[data-speech-highlight="true"]')
    if (!highlightedElements) {
      return
    }

    highlightedElements.forEach((highlighted) => {
      const parent = highlighted.parentNode
      highlighted.replaceWith(document.createTextNode(highlighted.textContent ?? ''))
      parent?.normalize()
    })
  }, [])

  const applySpeechHighlight = React.useCallback(() => {
    clearSpeechHighlight()
    if (!containerRef.current || !activeSpeechSentence) {
      return
    }

    const textNodes: Text[] = []
    const walker = document.createTreeWalker(
      containerRef.current,
      NodeFilter.SHOW_TEXT,
      {
        acceptNode: (node) => {
          const parent = node.parentElement
          if (!parent || parent.closest('[data-streamdown="code-block"], [data-speech-highlight="true"]')) {
            return NodeFilter.FILTER_REJECT
          }
          return node.textContent ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_SKIP
        },
      }
    )

    let node: Text | null
    while ((node = walker.nextNode() as Text | null)) {
      textNodes.push(node)
    }

    const renderedText = textNodes.map((textNode) => textNode.textContent ?? '').join('')
    const start = renderedText.indexOf(activeSpeechSentence)
    if (start < 0) {
      return
    }
    const end = start + activeSpeechSentence.length
    let cursor = 0

    textNodes.forEach((textNode) => {
      const content = textNode.textContent ?? ''
      const nodeStart = cursor
      const nodeEnd = cursor + content.length
      cursor = nodeEnd

      const highlightStart = Math.max(start, nodeStart)
      const highlightEnd = Math.min(end, nodeEnd)
      if (highlightStart >= highlightEnd || !textNode.parentNode) {
        return
      }

      const localStart = highlightStart - nodeStart
      const localEnd = highlightEnd - nodeStart
      const fragment = document.createDocumentFragment()
      const before = content.slice(0, localStart)
      const highlightedText = content.slice(localStart, localEnd)
      const after = content.slice(localEnd)
      const mark = document.createElement('mark')
      mark.dataset.speechHighlight = 'true'
      mark.className = SPEECH_HIGHLIGHT_CLASS
      mark.textContent = highlightedText

      if (before) {
        fragment.appendChild(document.createTextNode(before))
      }
      fragment.appendChild(mark)
      if (after) {
        fragment.appendChild(document.createTextNode(after))
      }
      textNode.parentNode.replaceChild(fragment, textNode)
    })
  }, [activeSpeechSentence, clearSpeechHighlight])

  const rehypePlugins = isStreaming ? STREAMING_REHYPE_PLUGINS : undefined

  const components = React.useMemo(() => ({
    a: ({ href, children, ...props }: React.ComponentProps<'a'>) => {
      if (!href?.startsWith(CITATION_HREF_PREFIX)) {
        const artifactFile = href ? getSandboxArtifactPreviewFile(href) : null
        const onClick = artifactFile && onOpenCodePreview
          ? (event: React.MouseEvent<HTMLAnchorElement>) => {
              props.onClick?.(event)
              if (
                event.defaultPrevented
                || event.button !== 0
                || event.metaKey
                || event.ctrlKey
                || event.shiftKey
                || event.altKey
                || props.download != null
              ) {
                return
              }
              event.preventDefault()
              onOpenCodePreview({
                id: `artifact:${artifactFile.url}`,
                kind: 'artifact',
                file: artifactFile,
              })
            }
          : props.onClick
        const isExternal = Boolean(href && /^https?:\/\//i.test(href))
        return (
          <a
            href={href}
            {...props}
            className={cn(
              'wrap-anywhere font-medium text-primary underline underline-offset-4 transition-colors hover:text-primary/80',
              props.className,
            )}
            target={props.target ?? (isExternal ? '_blank' : undefined)}
            rel={props.rel ?? (isExternal ? 'noopener noreferrer' : undefined)}
            onClick={onClick}
          >
            {children}
          </a>
        )
      }
      const encodedSourceId = href.slice(CITATION_HREF_PREFIX.length)
      const source = sources.find((candidate) => (
        candidate.sourceId && encodeURIComponent(candidate.sourceId) === encodedSourceId
      ))
      if (!source) return null

      const isUrlSource = source.type === 'source-url'
      const url = isUrlSource ? source.url : undefined
      const title = isUrlSource ? source.title : source.documentName
      const description = isUrlSource ? source.snippet : source.content

      return (
        <InlineCitation data-citation-id={source.sourceId}>
          <InlineCitationCard>
            <InlineCitationCardTrigger
              sources={url ? [url] : [title || source.sourceId || 'source']}
              label={children}
              aria-label={title || source.sourceId}
            />
            <InlineCitationCardBody className="p-3.5 max-w-[24rem]">
              <InlineCitationSource title={title} url={url} newTabLabel={tSource('opensInNewTab')}>
                {description && <InlineCitationQuote>{description}</InlineCitationQuote>}
              </InlineCitationSource>
            </InlineCitationCardBody>
          </InlineCitationCard>
        </InlineCitation>
      )
    },
    img: ({ src, alt, ...props }: React.ComponentProps<'img'>) => (
      <AuthenticatedMarkdownImage
        src={typeof src === 'string' ? src : undefined}
        alt={alt || ''}
        onPreview={onOpenImage}
        {...props}
      />
    ),
    p: ({ children, node, ...props }: React.ComponentProps<'p'> & {
      node?: {
        children?: Array<{ tagName?: string; type?: string }>
      }
    }) => {
      const hasImgInNode = node?.children?.some(
        (child) => child.tagName === 'img' || child.type === 'element' && child.tagName === 'img'
      )
      const hasBlockElements = React.Children.toArray(children).some(
        (child) =>
          React.isValidElement(child) &&
          (child.type === 'div' || child.type === 'img' || typeof child.type === 'function')
      )
      if (hasImgInNode || hasBlockElements) {
        return <div className="my-4" {...props}>{children}</div>
      }
      return <p {...props}>{children}</p>
    },
  }), [onOpenCodePreview, onOpenImage, sources, tSource])

  const renderMarkdownBlock = React.useCallback((props: React.ComponentProps<typeof Block>) => (
    <PreviewableMarkdownBlock
      {...props}
      isStreaming={isStreaming}
      onOpenCodePreview={onOpenCodePreview}
    />
  ), [isStreaming, onOpenCodePreview])

  React.useEffect(() => {
    if (!activeSpeechSentence) {
      clearSpeechHighlight()
      return
    }
    const timeoutId = setTimeout(applySpeechHighlight, 0)
    return () => {
      clearTimeout(timeoutId)
      clearSpeechHighlight()
    }
  }, [activeSpeechSentence, applySpeechHighlight, clearSpeechHighlight, processedText])

  return (
    <div
      ref={containerRef}
      data-chat-streaming={isStreaming ? 'true' : 'false'}
      className="w-full [&>*:first-child]:mt-0 [&>*:last-child]:mb-0"
    >
      <Streamdown
        isAnimating={isStreaming}
        components={components}
        rehypePlugins={rehypePlugins}
        plugins={isStreaming ? streamingChatStreamdownPlugins : chatStreamdownPlugins}
        linkSafety={{
          enabled: true,
          onLinkCheck: (url) => (
            isSameOriginChatLink(url)
            && !(onOpenCodePreview && getSandboxArtifactPreviewFile(url))
          ),
          renderModal: (props) => <LinkSafetyModal {...props} />,
        }}
        BlockComponent={renderMarkdownBlock}
      >
        {processedText}
      </Streamdown>
    </div>
  )
}, (prevProps, nextProps) => (
  prevProps.hideCitations === nextProps.hideCitations
  && prevProps.processCitations === nextProps.processCitations
  && prevProps.text === nextProps.text
  && prevProps.sources === nextProps.sources
  && prevProps.isStreaming === nextProps.isStreaming
  && prevProps.activeSpeechSentence === nextProps.activeSpeechSentence
  && prevProps.onOpenCodePreview === nextProps.onOpenCodePreview
  && prevProps.onOpenImage === nextProps.onOpenImage
))

export { type ChatMessage }
