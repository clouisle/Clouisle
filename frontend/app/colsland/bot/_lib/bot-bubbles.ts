import type { ColslandOrbState } from '@/components/layout/colsland-ball'
import { parseToolResultOutput } from '@/lib/utils/tool-result'
import {
  isFilePart,
  isImagePart,
  isMcpToolCallPart,
  isMcpToolResultPart,
  isMediaResultPart,
  isTaskPart,
  isTextPart,
  isToolCallPart,
  isToolResultPart,
  type ChatMessage,
  type FilePart,
} from '@/components/chat/types'

const CITATION_PROTOCOL_MARKER_REGEX = /\[\[(?:cite|citation|citation_id):[^\]\r\n]{0,256}\]\]/g
const INCOMPLETE_CITATION_SUFFIX_REGEX = /\[\[(?:c|ci|cit|cite|citation|citation_id)(?::[^\]\r\n]*)?$/
const LEGACY_CITATION_PROTOCOL_MARKER_REGEX = /\ue200cite\ue202[^\ue200]*\ue200/g
const LEGACY_INCOMPLETE_CITATION_SUFFIX_REGEX = /\ue200(?:cite(?:\ue202[^\ue200]*)?)?$/

const AUDIO_EXTENSIONS = new Set(['wav', 'mp3', 'm4a', 'ogg', 'oga', 'flac', 'aac', 'weba', 'opus'])

export function stripBotCitationMarkers(text: string): string {
  if (!text || (!text.includes('[[') && !text.includes('\ue200'))) {
    return text || ''
  }
  return text
    .replace(CITATION_PROTOCOL_MARKER_REGEX, '')
    .replace(LEGACY_CITATION_PROTOCOL_MARKER_REGEX, '')
    .replace(INCOMPLETE_CITATION_SUFFIX_REGEX, '')
    .replace(LEGACY_INCOMPLETE_CITATION_SUFFIX_REGEX, '')
}

/**
 * Split assistant Markdown text into separate IM-style bubble segments on blank
 * lines outside fenced code blocks (``` / ~~~) and display math blocks ($$...$$).
 */
export function splitAssistantMarkdownBubbles(rawText: string): string[] {
  const cleaned = stripBotCitationMarkers(rawText).replace(/\r\n?/g, '\n')
  if (!cleaned.trim()) return []

  const lines = cleaned.split('\n')
  const bubbles: string[] = []
  let buffer: string[] = []
  let activeFence: { char: '`' | '~'; length: number } | null = null
  let inDisplayMath = false

  const flush = () => {
    const joined = buffer.join('\n').trim()
    if (joined) bubbles.push(joined)
    buffer = []
  }

  for (const line of lines) {
    const trimmed = line.trim()

    // Track fenced code blocks so blank lines inside code stay in one bubble.
    const fenceMatch = /^ {0,3}(`{3,}|~{3,})/.exec(line)
    if (fenceMatch) {
      const marker = fenceMatch[1]
      const char = marker[0] as '`' | '~'
      if (!activeFence && !inDisplayMath) {
        activeFence = { char, length: marker.length }
      } else if (
        activeFence &&
        activeFence.char === char &&
        marker.length >= activeFence.length &&
        trimmed === marker
      ) {
        activeFence = null
      }
      buffer.push(line)
      continue
    }

    if (!activeFence) {
      // Track standalone or single-line $$ display math blocks.
      const dollarMatches = line.match(/\$\$/g)
      if (dollarMatches && dollarMatches.length % 2 === 1) {
        inDisplayMath = !inDisplayMath
        buffer.push(line)
        continue
      }
    }

    if (!activeFence && !inDisplayMath && trimmed === '') {
      flush()
      continue
    }

    buffer.push(line)
  }

  flush()
  return bubbles
}

export function getFileExtension(filename: string): string {
  const base = filename.split(/[?#]/, 1)[0] ?? filename
  const dot = base.lastIndexOf('.')
  if (dot <= 0 || dot === base.length - 1) return ''
  return base.slice(dot + 1).toLowerCase()
}

export function getFileBadgeFormat(filename: string, mimeType?: string): string {
  const ext = getFileExtension(filename)
  if (ext) return ext.toUpperCase()
  const mime = (mimeType ?? '').toLowerCase()
  if (mime.includes('wav')) return 'WAV'
  if (mime.includes('mpeg') || mime.includes('mp3')) return 'MP3'
  if (mime.includes('ogg')) return 'OGG'
  if (mime.includes('flac')) return 'FLAC'
  if (mime.includes('pdf')) return 'PDF'
  if (mime.includes('png')) return 'PNG'
  if (mime.includes('jpeg') || mime.includes('jpg')) return 'JPG'
  if (mime.includes('webp')) return 'WEBP'
  if (mime.includes('json')) return 'JSON'
  if (mime.includes('csv')) return 'CSV'
  if (mime.includes('markdown')) return 'MD'
  if (mime.includes('plain')) return 'TXT'
  return 'FILE'
}

export function isAudioFile(filename: string, mimeType?: string): boolean {
  if ((mimeType ?? '').toLowerCase().startsWith('audio/')) return true
  return AUDIO_EXTENSIONS.has(getFileExtension(filename))
}

export interface DeriveBotOrbStateParams {
  isStreaming: boolean
  isLoading: boolean
  runStatus?: string | null
  hasPendingInteraction: boolean
  hasActiveActivities?: boolean
  hasWaitingActivities?: boolean
  hasError: boolean
  isTyping: boolean
  justFinished: boolean
}

export function deriveBotOrbState({
  isStreaming,
  isLoading,
  runStatus,
  hasPendingInteraction,
  hasActiveActivities = false,
  hasWaitingActivities = false,
  hasError,
  isTyping,
  justFinished,
}: DeriveBotOrbStateParams): ColslandOrbState {
  if (hasError) return 'error'
  if (hasPendingInteraction || hasWaitingActivities || runStatus === 'waiting') return 'waiting'
  if (isStreaming || hasActiveActivities) return 'working'
  if (isLoading || runStatus === 'queued' || runStatus === 'stopping' || runStatus === 'completing') {
    return 'thinking'
  }
  if (justFinished) return 'success'
  if (isTyping) return 'listening'
  return 'idle'
}

function truncateText(text: string, maxLength: number): string {
  const collapsed = text.replace(/\s+/g, ' ').trim()
  if (collapsed.length <= maxLength) return collapsed
  return `${collapsed.slice(0, maxLength - 1).trimEnd()}…`
}

function deriveImageFilename(url: string): string {
  const clean = url.split(/[?#]/, 1)[0] ?? url
  const segment = clean.slice(clean.lastIndexOf('/') + 1).trim()
  if (segment && segment.includes('.')) return segment
  return 'image.png'
}

/**
 * Extract artifact/file entries embedded inside tool-result payloads that are
 * not already represented as explicit `FilePart` items on the message.
 */
export function collectExtraArtifactFiles(message: ChatMessage): FilePart[] {
  const seen = new Set<string>()
  for (const part of message.parts) {
    if (isFilePart(part)) {
      seen.add(part.path || part.url || part.filename)
    }
  }
  const extra: FilePart[] = []
  for (const part of message.parts) {
    if (!isToolResultPart(part) && !isMcpToolResultPart(part)) continue
    const parsed = parseToolResultOutput(part.output)
    if (!parsed || typeof parsed !== 'object') continue
    const record = parsed as Record<string, unknown>
    const files = record.artifacts || record.files
    if (!Array.isArray(files)) continue
    for (const item of files) {
      if (!item || typeof item !== 'object') continue
      const entry = item as Record<string, unknown>
      const filename =
        typeof entry.filename === 'string'
          ? entry.filename
          : typeof entry.name === 'string'
            ? entry.name
            : ''
      const url = typeof entry.url === 'string' ? entry.url : undefined
      const path = typeof entry.path === 'string' ? entry.path : undefined
      if (!filename || (!url && !path)) continue
      const key = path || url || filename
      if (seen.has(key)) continue
      seen.add(key)
      extra.push({
        type: 'file',
        filename,
        url,
        path,
        mimeType:
          typeof entry.mime_type === 'string'
            ? entry.mime_type
            : typeof entry.mimeType === 'string'
              ? entry.mimeType
              : undefined,
        size: typeof entry.size === 'number' ? entry.size : undefined,
      })
    }
  }
  return extra
}

export type BotActivityStatus = 'completed' | 'running' | 'failed'
export type BotActivityKind = 'audio' | 'file' | 'tool'

export interface BotActivityItem {
  id: string
  title: string
  status: BotActivityStatus
  summary: string
  kind: BotActivityKind
  createdAt?: Date
}

/**
 * Derive real activity timeline entries from assistant turns that executed
 * tools, ran tasks, or produced files/media. Returned newest-first.
 */
export function extractBotActivities(messages: ChatMessage[]): BotActivityItem[] {
  const activities: BotActivityItem[] = []
  let lastUserSnippet = ''

  for (const message of messages) {
    if (message.role === 'user') {
      const userText = message.parts
        .filter(isTextPart)
        .map((part) => stripBotCitationMarkers(part.text))
        .join(' ')
      if (userText.trim()) {
        lastUserSnippet = truncateText(userText, 36)
      }
      continue
    }
    if (message.role !== 'assistant') continue

    const toolCalls = message.parts.filter(
      (part) => isToolCallPart(part) || isMcpToolCallPart(part),
    )
    const toolResults = message.parts.filter(
      (part) => isToolResultPart(part) || isMcpToolResultPart(part),
    )
    const tasks = message.parts.filter(isTaskPart)
    const fileParts = [
      ...message.parts.filter(isFilePart),
      ...collectExtraArtifactFiles(message),
    ]
    const hasMedia = message.parts.some(
      (part) => isImagePart(part) || isMediaResultPart(part),
    )

    if (
      toolCalls.length === 0 &&
      tasks.length === 0 &&
      fileParts.length === 0 &&
      !hasMedia
    ) {
      continue
    }

    const hasError =
      Boolean(message.metadata?.isError) ||
      toolCalls.some((call) => call.state === 'error') ||
      toolResults.some((result) => result.isError === true) ||
      tasks.some((task) => task.state === 'error')

    const isRunning =
      toolCalls.some((call) => call.state === 'pending' || call.state === 'running') ||
      tasks.some((task) => task.state === 'pending' || task.state === 'running')

    const status: BotActivityStatus = hasError
      ? 'failed'
      : isRunning
        ? 'running'
        : 'completed'

    const hasAudio = fileParts.some((file) => isAudioFile(file.filename, file.mimeType))
    const kind: BotActivityKind = hasAudio
      ? 'audio'
      : fileParts.length > 0 || hasMedia
        ? 'file'
        : 'tool'

    const firstToolLabel =
      toolCalls.length > 0
        ? isMcpToolCallPart(toolCalls[0])
          ? `${toolCalls[0].serverName}/${toolCalls[0].toolName}`
          : toolCalls[0].toolDisplayName || toolCalls[0].toolName
        : ''

    const title =
      lastUserSnippet ||
      firstToolLabel ||
      fileParts[0]?.filename ||
      ''

    if (!title) continue

    const assistantText = message.parts
      .filter(isTextPart)
      .map((part) => stripBotCitationMarkers(part.text))
      .join('\n')
    const firstParagraph = splitAssistantMarkdownBubbles(assistantText)[0] ?? ''
    const summary = firstParagraph
      ? truncateText(firstParagraph, 110)
      : fileParts.length > 0
        ? truncateText(fileParts.map((file) => file.filename).join(', '), 110)
        : truncateText(
            toolCalls
              .map((call) =>
                isMcpToolCallPart(call)
                  ? `${call.serverName}/${call.toolName}`
                  : call.toolDisplayName || call.toolName,
              )
              .join(', '),
            110,
          )

    activities.push({
      id: message.id,
      title,
      status,
      summary,
      kind,
      createdAt: message.createdAt,
    })
  }

  return activities.reverse()
}

export interface BotFileItem {
  id: string
  file: FilePart
  messageId: string
  role: ChatMessage['role']
  createdAt?: Date
}

/**
 * Collect shared files, tool artifacts, and inline images across the thread.
 * Deduplicated and ordered newest-first.
 */
export function extractBotFiles(messages: ChatMessage[]): BotFileItem[] {
  const seen = new Set<string>()
  const items: BotFileItem[] = []

  const pushFile = (file: FilePart, message: ChatMessage) => {
    const key = file.path || file.url || file.filename
    if (!key || seen.has(key)) return
    seen.add(key)
    items.push({
      id: `${message.id}:${key}`,
      file,
      messageId: message.id,
      role: message.role,
      createdAt: message.createdAt,
    })
  }

  for (let i = messages.length - 1; i >= 0; i -= 1) {
    const message = messages[i]
    for (const part of message.parts) {
      if (isFilePart(part)) {
        pushFile(part, message)
      } else if (isImagePart(part) && part.url) {
        pushFile(
          {
            type: 'file',
            filename: part.alt?.trim() || deriveImageFilename(part.url),
            url: part.url,
            mimeType: 'image/*',
          },
          message,
        )
      }
    }
    for (const artifact of collectExtraArtifactFiles(message)) {
      pushFile(artifact, message)
    }
  }

  return items
}

export interface ActivityArtifactSource {
  id: string
  created_at?: string | null
  artifact_refs?: Array<{
    filename: string
    url?: string
    path?: string
    mime_type?: string
    size?: number
  }>
}

/**
 * Merge persisted background activity artifacts with chat message files,
 * deduplicated by `path || url || filename`.
 */
export function mergeBotActivityFiles(
  messageFiles: BotFileItem[],
  activities: ActivityArtifactSource[] = [],
): BotFileItem[] {
  if (!activities.length) return messageFiles
  const seen = new Set<string>()
  const merged: BotFileItem[] = []

  for (const item of messageFiles) {
    const key = item.file.path || item.file.url || item.file.filename
    if (!key || seen.has(key)) continue
    seen.add(key)
    merged.push(item)
  }

  for (const activity of activities) {
    const refs = activity.artifact_refs ?? []
    for (const ref of refs) {
      if (!ref?.filename || (!ref.url && !ref.path)) continue
      const key = ref.path || ref.url || ref.filename
      if (seen.has(key)) continue
      seen.add(key)
      merged.push({
        id: `activity:${activity.id}:${key}`,
        file: {
          type: 'file',
          filename: ref.filename,
          url: ref.url,
          path: ref.path,
          mimeType: ref.mime_type,
          size: ref.size,
        },
        messageId: activity.id,
        role: 'assistant',
        createdAt: activity.created_at ? new Date(activity.created_at) : undefined,
      })
    }
  }

  return merged
}

export interface DateGroup<T> {
  key: string
  label: string
  items: T[]
}

export interface GroupItemsByDateOptions {
  locale: string
  todayLabel: string
  yesterdayLabel: string
  fallbackLabel: string
  now?: Date
}

/**
 * Group dated items into Today / Yesterday / Weekday (within 6 days) / short date
 * buckets using local calendar days.
 */
export function groupItemsByDate<T extends { createdAt?: Date }>(
  items: T[],
  { locale, todayLabel, yesterdayLabel, fallbackLabel, now = new Date() }: GroupItemsByDateOptions,
): DateGroup<T>[] {
  const groups: DateGroup<T>[] = []
  const groupMap = new Map<string, DateGroup<T>>()
  const todayStart = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime()
  const dayMs = 24 * 60 * 60 * 1000

  for (const item of items) {
    const rawDate = item.createdAt
    let key: string
    let label: string

    if (!(rawDate instanceof Date) || Number.isNaN(rawDate.getTime())) {
      key = 'fallback'
      label = fallbackLabel
    } else {
      const itemStart = new Date(
        rawDate.getFullYear(),
        rawDate.getMonth(),
        rawDate.getDate(),
      ).getTime()
      const diffDays = Math.round((todayStart - itemStart) / dayMs)
      key = `${rawDate.getFullYear()}-${rawDate.getMonth() + 1}-${rawDate.getDate()}`

      if (diffDays === 0) {
        label = todayLabel
      } else if (diffDays === 1) {
        label = yesterdayLabel
      } else if (diffDays > 1 && diffDays <= 6) {
        label = new Intl.DateTimeFormat(locale, { weekday: 'long' }).format(rawDate)
      } else {
        label = new Intl.DateTimeFormat(locale, { month: 'short', day: 'numeric' }).format(rawDate)
      }
    }

    let group = groupMap.get(key)
    if (!group) {
      group = { key, label, items: [] }
      groupMap.set(key, group)
      groups.push(group)
    }
    group.items.push(item)
  }

  return groups
}
