import type { McpToolCallPart, MessagePart, ToolCallPart } from './types'
import {
  isFilePart,
  isToolCallPart,
  isMcpToolCallPart,
  isToolResultPart,
  isMcpToolResultPart,
  isStoppedPart,
  isTaskPart,
  isTextPart,
  isReasoningPart,
} from './types'

export type ToolActionCategory =
  | 'reading_file'
  | 'editing_file'
  | 'browsing_dir'
  | 'running_code'
  | 'executing_command'
  | 'calculating'
  | 'searching_web'
  | 'searching_kb'
  | 'generating_media'
  | 'collecting_artifacts'
  | 'querying_custom'
  | 'sending_custom'
  | 'creating_custom'
  | 'requesting_custom'
  | 'calling_custom'

export interface ActiveToolAction {
  category: ToolActionCategory
  toolName: string
  displayName: string
}

/** Format identifiers like 'get_user_profile' or 'fetchData' to 'Get User Profile' or 'Fetch Data' */
export function cleanToolDisplayName(rawName: string, displayName?: string): string {
  if (displayName && displayName.trim().length > 0 && displayName.trim() !== rawName) {
    return displayName.trim()
  }

  const trimmed = rawName.trim()
  // If it already contains spaces or non-ASCII (e.g. Chinese), keep it as-is
  if (/\s|[\u4e00-\u9fa5]/.test(trimmed)) {
    return trimmed
  }

  // Convert snake_case, kebab-case, or camelCase to capitalized words
  return trimmed
    .replace(/[-_]+/g, ' ')
    .replace(/([a-z])([A-Z])/g, '$1 $2')
    .split(' ')
    .filter(Boolean)
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(' ')
}

const FILE_READ_PATTERNS = /(read|cat|view|get_file|open_file|load_file|parse_file|file_parser)/i
const FILE_EDIT_PATTERNS = /(write|edit|patch|save|create_file|update_file|append_file|touch)/i
const DIR_PATTERNS = /(browse_dir|list_dir|list_files|find_files|\bdir\b|\bls\b|\btree\b)/i
const CODE_PATTERNS = /(eval|python|script|execute_code|run_code|code_runner|sandbox_run)/i
const BASH_PATTERNS = /(bash|terminal|command|cmd|shell|exec)/i
const CALC_PATTERNS = /(calc|math|count|\bstat\b|stats|compute|analyze|分析|计算|统计)/i
const WEB_PATTERNS = /(web_search|search_web|fetch_webpage|fetch_url|scrape|curl|\bbrowse\b)/i
const KB_PATTERNS = /(knowledge|kb|rag|vector|retrieve|search_docs|doc_search)/i
const MEDIA_PATTERNS = /(image|generate_image|video|generate_video|draw|paint|speech|audio|绘图|生成图片|生成视频)/i

// Custom tool semantic verbs
const STATUS_PATTERNS = /status/i
const QUERY_PATTERNS = /(get|fetch|query|search|find|lookup|check|查|获取|搜索|查找)/i
const SEND_PATTERNS = /(send|post|push|notify|mail|email|webhook|发|推送|通知)/i
const CREATE_PATTERNS = /(create|add|insert|new|build|make|建|新增|创建)/i
const REQUEST_PATTERNS = /(api|http|rest|url|endpoint|request|请求|接口)/i

export function categorizeTool(name: string, input?: Record<string, unknown>, displayName?: string): ToolActionCategory {
  const lowerName = name.toLowerCase().trim()
  const combined = `${name} ${displayName || ''}`.toLowerCase().trim()

  // 1. Artifacts collection (e.g. sandbox artifact tool / "生成下载链接")
  if (
    lowerName === 'artifact' ||
    lowerName === 'artifacts' ||
    combined.includes('生成下载链接') ||
    combined.includes('create download link') ||
    combined.includes('artifact')
  ) {
    return 'collecting_artifacts'
  }

  // 2. Asset tools keep document actions grouped with file reading/browsing.
  if (
    lowerName === 'read_asset' ||
    lowerName === 'view_asset' ||
    lowerName === 'inspect_asset' ||
    lowerName === 'search_asset'
  ) {
    return 'reading_file'
  }
  if (lowerName === 'list_assets') return 'browsing_dir'
  if (lowerName === 'materialize_asset') return 'editing_file'

  // 3. Builtin / system capabilities (exact matches or system tool conventions)
  if (MEDIA_PATTERNS.test(combined)) return 'generating_media'
  if (KB_PATTERNS.test(combined)) return 'searching_kb'
  if (DIR_PATTERNS.test(combined)) return 'browsing_dir'
  if (WEB_PATTERNS.test(combined)) return 'searching_web'
  if (CODE_PATTERNS.test(combined)) return 'running_code'
  if (BASH_PATTERNS.test(combined)) return 'executing_command'
  if (FILE_READ_PATTERNS.test(combined)) return 'reading_file'
  if (FILE_EDIT_PATTERNS.test(combined)) return 'editing_file'
  if (CALC_PATTERNS.test(combined)) return 'calculating'

  // 4. Custom tool parameter characteristics
  if (input && typeof input === 'object') {
    if ('url' in input || 'endpoint' in input) return 'requesting_custom'
    if ('sql' in input || 'table' in input) return 'querying_custom'
    if ('email' in input || 'message' in input) return 'sending_custom'
  }

  // 5. Custom tool verb prefix detection
  if (STATUS_PATTERNS.test(combined) || QUERY_PATTERNS.test(combined)) return 'querying_custom'
  if (SEND_PATTERNS.test(combined)) return 'sending_custom'
  if (CREATE_PATTERNS.test(combined)) return 'creating_custom'
  if (REQUEST_PATTERNS.test(combined)) return 'requesting_custom'

  return 'calling_custom'
}

export function getActiveToolActions(parts: MessagePart[]): ActiveToolAction[] {
  const actions: ActiveToolAction[] = []

  for (const part of parts) {
    if (isToolCallPart(part) || isMcpToolCallPart(part)) {
      if (part.state === 'running' || part.state === 'pending') {
        // Exclude ask_user because it is a human-in-the-loop interaction handled separately
        if (part.toolName.toLowerCase() === 'ask_user') continue

        const rawName = isToolCallPart(part)
          ? part.toolName
          : `${part.serverName}/${part.toolName}`
        const rawDisplayName = isToolCallPart(part)
          ? (part.toolDisplayName || part.toolName)
          : `${part.serverName}/${part.toolName}`
        const cleanedName = cleanToolDisplayName(rawName, rawDisplayName)
        const category = categorizeTool(part.toolName, part.input, rawDisplayName)

        actions.push({
          category,
          toolName: rawName,
          displayName: cleanedName,
        })
      }
    } else if (isTaskPart(part) && part.state === 'running') {
      if (part.taskType === 'rag') {
        actions.push({
          category: 'searching_kb',
          toolName: 'knowledge_base',
          displayName: 'Knowledge Base',
        })
      }
    }
  }

  return actions
}

export interface IndexedMessagePart {
  part: MessagePart
  index: number
}

export type AssistantTimelineBlock =
  | { kind: 'text'; entry: IndexedMessagePart }
  | { kind: 'trace'; entries: IndexedMessagePart[] }
  | { kind: 'other'; entry: IndexedMessagePart }

function isTraceTimelinePart(part: MessagePart, hideToolCalls: boolean): boolean {
  if (isReasoningPart(part)) return true
  if (isTaskPart(part)) return part.taskType !== 'thinking' && part.taskType !== 'generating'
  if (!hideToolCalls && (
    isToolCallPart(part)
    || isMcpToolCallPart(part)
    || isToolResultPart(part)
    || isMcpToolResultPart(part)
  )) {
    return true
  }
  return false
}

/**
 * Partition an assistant message's ordered parts into interleaved blocks:
 * visible narrative text paragraphs, contiguous collapsible trace groups
 * (reasoning / tasks / tools), and other standalone parts (media, markers).
 * Empty/whitespace-only text never splits adjacent trace groups.
 */
export function buildAssistantTimelineBlocks(
  entries: ReadonlyArray<IndexedMessagePart>,
  options: { hideReasoning?: boolean; hideToolCalls?: boolean } = {},
): AssistantTimelineBlock[] {
  const { hideReasoning = false, hideToolCalls = false } = options
  const blocks: AssistantTimelineBlock[] = []
  let currentTrace: IndexedMessagePart[] | null = null

  const flushTrace = () => {
    if (currentTrace && currentTrace.length > 0) {
      blocks.push({ kind: 'trace', entries: currentTrace })
    }
    currentTrace = null
  }

  for (const entry of entries) {
    const { part } = entry
    if (isFilePart(part) || isStoppedPart(part)) {
      continue
    }
    if (isTaskPart(part) && (part.taskType === 'thinking' || part.taskType === 'generating')) {
      continue
    }
    if (isTextPart(part)) {
      if (!part.text.trim()) {
        continue
      }
      flushTrace()
      blocks.push({ kind: 'text', entry })
      continue
    }
    if (hideReasoning) {
      if (isReasoningPart(part) || isTaskPart(part)) {
        continue
      }
      if (!hideToolCalls && (
        isToolCallPart(part)
        || isMcpToolCallPart(part)
        || isToolResultPart(part)
        || isMcpToolResultPart(part)
      )) {
        flushTrace()
        blocks.push({ kind: 'other', entry })
        continue
      }
    }
    if (isTraceTimelinePart(part, hideToolCalls)) {
      if (!currentTrace) currentTrace = []
      currentTrace.push(entry)
      continue
    }
    if (hideToolCalls && (
      isToolCallPart(part)
      || isMcpToolCallPart(part)
      || isToolResultPart(part)
      || isMcpToolResultPart(part)
    )) {
      continue
    }
    flushTrace()
    blocks.push({ kind: 'other', entry })
  }

  flushTrace()
  return blocks
}

export type SemanticTraceTranslator = (
  key: string,
  values?: Record<string, string | number>,
) => string

function truncateInline(value: string, maxLen: number): string {
  const normalized = value.replace(/\s+/g, ' ').trim()
  if (normalized.length <= maxLen) return normalized
  return `${normalized.slice(0, Math.max(1, maxLen - 1)).trimEnd()}…`
}

function readShortString(
  input: Record<string, unknown> | undefined,
  keys: readonly string[],
): string | null {
  if (!input || typeof input !== 'object') return null
  for (const key of keys) {
    const raw = input[key]
    if (typeof raw === 'string') {
      const trimmed = raw.trim()
      if (trimmed.length > 0) return trimmed
    }
  }
  return null
}

function readPositiveInt(
  input: Record<string, unknown> | undefined,
  key: string,
): number | null {
  if (!input || typeof input !== 'object') return null
  const raw = input[key]
  if (typeof raw === 'number' && Number.isFinite(raw) && raw >= 1) {
    return Math.floor(raw)
  }
  return null
}

function extractBasename(rawPath: string): string {
  const cleaned = rawPath.trim().replace(/[\\/]+$/, '')
  if (!cleaned) return rawPath.trim()
  const segments = cleaned.split(/[\\/]/)
  const last = segments[segments.length - 1]
  return last || cleaned
}

function extractHostPath(rawUrl: string): string {
  try {
    const parsed = new URL(rawUrl)
    const suffix = parsed.pathname && parsed.pathname !== '/' ? parsed.pathname : ''
    return truncateInline(`${parsed.hostname}${suffix}`, 48)
  } catch {
    return truncateInline(rawUrl, 48)
  }
}

function extractArtifactTarget(input: Record<string, unknown> | undefined): string | null {
  if (!input || typeof input !== 'object') return null
  const rawPaths = input.paths
  if (Array.isArray(rawPaths) && rawPaths.length > 0) {
    const names: string[] = []
    for (const item of rawPaths) {
      if (typeof item === 'string' && item.trim()) {
        names.push(extractBasename(item))
      } else if (item && typeof item === 'object' && typeof (item as { path?: unknown }).path === 'string') {
        const p = (item as { path: string }).path.trim()
        if (p) names.push(extractBasename(p))
      }
    }
    if (names.length === 1) return names[0]
    if (names.length > 1) return `${names[0]} (+${names.length - 1})`
  }
  const single = readShortString(input, ['path', 'file_path', 'filename'])
  return single ? extractBasename(single) : null
}

/**
 * Build a concise, human-readable semantic label for a single tool invocation
 * (e.g. "Read code-sandbox.md (140-232)" or the model-authored bash description).
 * Returns null when no meaningful semantic detail can be extracted from input,
 * letting the caller fall back to its default localized tool name label.
 */
export function getSemanticToolCallLabel(
  toolPart: ToolCallPart | McpToolCallPart,
  displayName: string,
  tReasoning: SemanticTraceTranslator,
): string | null {
  const input = toolPart.input
  const rawName = toolPart.toolName
  const lowerName = rawName.toLowerCase().trim()
  if (lowerName === 'ask_user') return null

  // MCP tools (both dedicated mcp-tool-call parts and mcp_-prefixed tool calls)
  // always keep their server/tool identifier visible in the step label.
  if (isMcpToolCallPart(toolPart) || lowerName.startsWith('mcp_')) {
    const detail = readShortString(input, ['query', 'q', 'keyword', 'path', 'url', 'table', 'title'])
    if (detail && detail.length <= 80 && !detail.includes('\n')) {
      return `${displayName}: ${truncateInline(detail, 48)}`
    }
    return null
  }

  const category = categorizeTool(
    rawName,
    input,
    isToolCallPart(toolPart) ? toolPart.toolDisplayName : undefined,
  )

  // 1. Explicit short summary/description authored by the model (highest signal)
  const explicitSummary = readShortString(input, ['toolSummary', 'summary'])
  if (explicitSummary && explicitSummary.length <= 120 && !explicitSummary.includes('\n')) {
    return truncateInline(explicitSummary, 80)
  }
  if (category === 'executing_command' || category === 'running_code') {
    const desc = readShortString(input, ['description'])
    if (desc && desc.length <= 120 && !desc.includes('\n')) {
      return truncateInline(desc, 80)
    }
  }

  // 2. Structured parameter formatting by semantic category
  if (category === 'reading_file') {
    const path = readShortString(input, ['path', 'file_path', 'filepath', 'filename', 'file', 'asset_name', 'asset_id'])
    if (path) {
      const file = extractBasename(path)
      if (lowerName === 'view_asset') {
        return tReasoning('stepViewFile', { file })
      }
      const search = readShortString(input, ['search', 'query', 'pattern'])
      if (search) {
        return tReasoning('stepSearchInFile', { file, query: truncateInline(search, 36) })
      }
      const start = readPositiveInt(input, 'start_line')
      const end = readPositiveInt(input, 'end_line')
      if (start !== null && end !== null) {
        return tReasoning('stepReadFileRange', { file, start, end })
      }
      if (start !== null && start > 1) {
        return tReasoning('stepReadFileFrom', { file, start })
      }
      return tReasoning('stepReadFile', { file })
    }
  }

  if (category === 'editing_file') {
    const path = readShortString(input, ['path', 'file_path', 'filepath', 'filename', 'file'])
    if (path) {
      const file = extractBasename(path)
      if (/^(write|create|save|materialize)/i.test(lowerName)) {
        return tReasoning('stepWriteFile', { file })
      }
      return tReasoning('stepEditFile', { file })
    }
  }

  if (category === 'browsing_dir') {
    const target = readShortString(input, ['path', 'directory', 'dir', 'pattern'])
    if (target) {
      return tReasoning('stepListDir', { path: truncateInline(target, 48) })
    }
  }

  if (category === 'executing_command' || category === 'running_code') {
    const cmd = readShortString(input, ['command', 'cmd', 'script', 'code'])
    if (cmd) {
      const firstLine = cmd.split(/\r?\n/).map((line) => line.trim()).find(Boolean) || cmd
      return tReasoning('stepRunCommand', { command: truncateInline(firstLine, 56) })
    }
  }

  if (category === 'searching_web') {
    const query = readShortString(input, ['query', 'q', 'keyword', 'keywords', 'search'])
    if (query) {
      return tReasoning('stepSearchWeb', { query: truncateInline(query, 48) })
    }
    const url = readShortString(input, ['url', 'href', 'link'])
    if (url) {
      return tReasoning('stepFetchUrl', { target: extractHostPath(url) })
    }
  }

  if (category === 'searching_kb') {
    const query = readShortString(input, ['query', 'q', 'keyword', 'keywords', 'search'])
    if (query) {
      return tReasoning('stepSearchKb', { query: truncateInline(query, 48) })
    }
  }

  if (category === 'collecting_artifacts') {
    const target = extractArtifactTarget(input)
    if (target) {
      return tReasoning('stepCollectArtifact', { target })
    }
  }

  // 3. Custom / MCP tools: append a concise key argument when present
  const detail = readShortString(input, ['query', 'q', 'keyword', 'path', 'url', 'table', 'title', 'city', 'expression'])
  if (detail && detail.length <= 80 && !detail.includes('\n')) {
    return `${displayName}: ${truncateInline(detail, 48)}`
  }

  return null
}

type TraceSummaryBucket =
  | 'commands'
  | 'filesRead'
  | 'filesEdited'
  | 'dirsBrowsed'
  | 'webSearches'
  | 'kbSearches'
  | 'mediaGenerated'
  | 'artifactsCollected'
  | 'other'

const SUMMARY_BUCKET_ORDER: readonly TraceSummaryBucket[] = [
  'commands',
  'filesRead',
  'filesEdited',
  'webSearches',
  'kbSearches',
  'dirsBrowsed',
  'mediaGenerated',
  'artifactsCollected',
  'other',
]

const SUMMARY_BUCKET_KEYS: Record<TraceSummaryBucket, string> = {
  commands: 'summaryRanCommands',
  filesRead: 'summaryReadFiles',
  filesEdited: 'summaryEditedFiles',
  dirsBrowsed: 'summaryBrowsedDirs',
  webSearches: 'summarySearchedWeb',
  kbSearches: 'summarySearchedKb',
  mediaGenerated: 'summaryGeneratedMedia',
  artifactsCollected: 'summaryCollectedArtifacts',
  other: 'summaryOtherActions',
}

function categoryToSummaryBucket(category: ToolActionCategory): TraceSummaryBucket {
  switch (category) {
    case 'executing_command':
    case 'running_code':
      return 'commands'
    case 'reading_file':
      return 'filesRead'
    case 'editing_file':
      return 'filesEdited'
    case 'browsing_dir':
      return 'dirsBrowsed'
    case 'searching_web':
      return 'webSearches'
    case 'searching_kb':
      return 'kbSearches'
    case 'generating_media':
      return 'mediaGenerated'
    case 'collecting_artifacts':
      return 'artifactsCollected'
    default:
      return 'other'
  }
}

/**
 * Aggregate completed tool/RAG actions into a concise Claude-style header summary
 * such as "Ran 12 commands, read 3 files, and 2 more actions".
 * Returns null when there are no tool calls to summarize (e.g. pure reasoning).
 */
export function summarizeCompletedTraceActions(
  parts: readonly MessagePart[],
  unpairedToolResultCount: number,
  tReasoning: SemanticTraceTranslator,
): string | null {
  const counts = new Map<TraceSummaryBucket, number>()
  let toolCount = 0
  let failedCount = 0
  const finishedToolCalls: Array<{
    part: ToolCallPart | McpToolCallPart
    category: ToolActionCategory
  }> = []

  const resultErrorByCallId = new Map<string, boolean>()
  const callIds = new Set<string>()
  for (const part of parts) {
    if (isToolCallPart(part) || isMcpToolCallPart(part)) {
      callIds.add(part.toolCallId)
    } else if (isToolResultPart(part) || isMcpToolResultPart(part)) {
      resultErrorByCallId.set(part.toolCallId, Boolean(part.isError))
    }
  }

  const bump = (bucket: TraceSummaryBucket, amount = 1) => {
    counts.set(bucket, (counts.get(bucket) ?? 0) + amount)
  }

  for (const part of parts) {
    if (isToolCallPart(part) || isMcpToolCallPart(part)) {
      if (part.toolName.toLowerCase().trim() === 'ask_user') continue
      if (part.state !== 'done' && part.state !== 'error') continue
      const category = categorizeTool(
        part.toolName,
        part.input,
        isToolCallPart(part) ? part.toolDisplayName : undefined,
      )
      bump(categoryToSummaryBucket(category))
      toolCount += 1
      finishedToolCalls.push({ part, category })
      if (part.state === 'error' || resultErrorByCallId.get(part.toolCallId) === true) {
        failedCount += 1
      }
    } else if (isTaskPart(part) && part.taskType === 'rag' && part.state === 'completed') {
      bump('kbSearches')
    } else if (
      (isToolResultPart(part) || isMcpToolResultPart(part))
      && !callIds.has(part.toolCallId)
      && part.isError
    ) {
      failedCount += 1
    }
  }

  if (unpairedToolResultCount > 0) {
    bump('other', unpairedToolResultCount)
    toolCount += unpairedToolResultCount
  }

  // Pure reasoning / pure RAG without tool calls keeps its dedicated header.
  if (toolCount === 0) {
    return null
  }

  const sep = tReasoning('summaryListSeparator')
  // The filename shortcut may only stand in for the whole trace: a knowledge-base
  // search (or any other completed action) in the same group still needs the
  // aggregate header, otherwise its count disappears from the summary.
  const summarizedActionCount = Array.from(counts.values())
    .reduce((sum, count) => sum + count, 0)
  if (finishedToolCalls.length === 1 && unpairedToolResultCount === 0 && summarizedActionCount === 1) {
    const single = finishedToolCalls[0]
    const isMcp = isMcpToolCallPart(single.part) || single.part.toolName.trim().toLowerCase().startsWith('mcp_')
    if (!isMcp && (single.category === 'reading_file' || single.category === 'editing_file')) {
      const displayName = cleanToolDisplayName(
        single.part.toolName,
        isToolCallPart(single.part) ? single.part.toolDisplayName : undefined,
      )
      const semantic = getSemanticToolCallLabel(single.part, displayName, tReasoning)
      if (semantic) {
        const segments = [semantic]
        if (failedCount > 0) {
          segments.push(tReasoning('summaryFailed', { count: failedCount }))
        }
        return segments.join(sep)
      }
    }
  }

  const ordered = SUMMARY_BUCKET_ORDER
    .map((bucket) => ({ bucket, count: counts.get(bucket) ?? 0 }))
    .filter((entry) => entry.count > 0)
    .sort((a, b) => (
      b.count - a.count
      || SUMMARY_BUCKET_ORDER.indexOf(a.bucket) - SUMMARY_BUCKET_ORDER.indexOf(b.bucket)
    ))

  if (ordered.length === 0) return null

  const maxVisible = 3
  const primary = ordered.slice(0, maxVisible)
  const overflowCount = ordered.slice(maxVisible).reduce((sum, entry) => sum + entry.count, 0)

  const segments = primary.map((entry) => (
    tReasoning(SUMMARY_BUCKET_KEYS[entry.bucket], { count: entry.count })
  ))
  if (overflowCount > 0) {
    segments.push(tReasoning('summaryMoreActions', { count: overflowCount }))
  }
  if (failedCount > 0) {
    segments.push(tReasoning('summaryFailed', { count: failedCount }))
  }

  const joined = segments.join(sep)
  // Capitalize leading lowercase English word (e.g. "ran 2 commands" -> "Ran 2 commands")
  // without altering CJK text or dotted translation keys in unit tests.
  return joined.replace(/^[a-z]+(?=\s)/, (word) => word[0].toUpperCase() + word.slice(1))
}
