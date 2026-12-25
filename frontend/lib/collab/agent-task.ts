'use client'

import { createBlockSpec, defaultBlockSpecs } from '@blocknote/core'
import * as React from 'react'
import { createElement } from 'react'
import { createRoot } from 'react-dom/client'
import type { AbstractIntlMessages } from 'use-intl'
import { TextWithCitations } from '@/components/chat/message'
import { NextIntlClientProvider } from '@/lib/i18n'
import { defaultLocale, type Locale } from '@/i18n/config'
import { isLocale, loadMessages } from '@/i18n/messages'
import { Check, Copy, Ellipsis, FileInput, MessageCircle, MessageSquarePlus, TextSelect, Trash2, type LucideIcon } from 'lucide-react'
import { ContextMenu, ContextMenuContent, ContextMenuGroup, ContextMenuItem, ContextMenuSeparator, ContextMenuTrigger } from '@/components/ui/context-menu'
import { DropdownMenu, DropdownMenuContent, DropdownMenuGroup, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'

import { colslandApi, type DocumentAgentTask, type DocumentAgentTaskArtifact } from '@/lib/api/colsland'
import { ApiError } from '@/lib/api/client'
import { getFilePreviewMode } from '@/components/file-preview/file-preview-types'
import { AgentTaskArtifacts } from './agent-task-artifacts'
import { AgentTaskPendingVideos } from './agent-task-pending-videos'
import { agentTaskDeleteDecision } from './agent-task-actions'
import { parseMarkdownBlocksWithMath } from './math'
import { markdownTextFromRange, rangeContainsMath } from './math-copy'
import { selectEditorBlockNode } from './media-click'
import { notifyMediaUploaded } from './media-upload'
import './agent-task.css'

type AnyBlockSpec = (typeof defaultBlockSpecs)[keyof typeof defaultBlockSpecs]
const EMPTY_SOURCES: React.ComponentProps<typeof TextWithCitations>['sources'] = []

const resultMessagesByLocale = new Map<Locale, AbstractIntlMessages>()

function getResultMessages(locale: Locale): AbstractIntlMessages {
  const cached = resultMessagesByLocale.get(locale)
  if (cached) return cached
  const messages = loadMessages(locale) as AbstractIntlMessages
  resultMessagesByLocale.set(locale, messages)
  return messages
}

/**
 * Result block for one document agent task.
 *
 * The block stores exactly one property, `taskId`. Status, result, caller
 * identity and permissions are never persisted in the document: every mount
 * (including paste, undo/redo and history restore) reads the server's safe
 * projection. That projection is also the validation: a task that does not
 * exist or does not belong to this document renders as unavailable and is
 * never created, resumed or re-run from here.
 */
export const AGENT_TASK_TYPE = 'agentTask'

export interface AgentTaskBlockLabels {
  title: string
  agentFallback: string
  /** Caller identity line; `name` is already resolved by the caller. */
  initiatorLabel: (name: string) => string
  /** Shown when the server cannot resolve the caller (e.g. deleted user). */
  initiatorUnknown: string
  queued: string
  running: string
  waitingInput: string
  waitingApproval: string
  cancelling: string
  completed: string
  failed: string
  cancelled: string
  interrupted: string
  loading: string
  unavailable: string
  copy: string
  copied: string
  actions: string
  copySelection: string
  insertAsText: string
  insertFailed: string
  followUp?: string
  viewChat?: string
  continuedBadge?: string
  cancel: string
  cancelConfirm: string
  cancelFailed: string
  deleteBlock: string
  deleteRunningConfirm: string
  deleteConfirm: string
  cannotCancelRunning: string
  artifacts: string
  previewArtifact: (name: string) => string
  downloadArtifact: (name: string) => string
  artifactDownloadFailed: string
  pendingVideos: string
  pendingVideo: string
  pendingVideoFailed: string
  errorCodes: Record<string, string>
}

let labels: AgentTaskBlockLabels = {
  title: 'Agent task',
  agentFallback: 'Agent',
  initiatorLabel: name => `Started by ${name}`,
  initiatorUnknown: 'unknown user',
  queued: 'Queued',
  running: 'Running',
  waitingInput: 'Waiting for input',
  waitingApproval: 'Waiting for approval',
  cancelling: 'Cancelling',
  completed: 'Completed',
  failed: 'Failed',
  cancelled: 'Cancelled',
  interrupted: 'Interrupted',
  loading: 'Loading agent result…',
  unavailable: 'This agent result is unavailable.',
  copy: 'Copy result',
  copied: 'Copied',
  actions: 'Result actions',
  copySelection: 'Copy selected text',
  insertAsText: 'Insert into document',
  insertFailed: 'Could not insert the result.',
  followUp: 'Follow up',
  viewChat: 'Open chat',
  continuedBadge: 'Continued',
  cancel: 'Cancel task',
  cancelConfirm: 'Cancel this running task?',
  cancelFailed: 'Could not cancel the task.',
  deleteBlock: 'Delete block',
  deleteRunningConfirm: 'This task is still running. Cancel it and delete the block?',
  deleteConfirm: 'Delete this agent result block?',
  cannotCancelRunning:
    'Only the person who started this run or a project editor can cancel it; the running block cannot be deleted.',
  artifacts: 'Artifacts',
  previewArtifact: name => `Preview ${name}`,
  downloadArtifact: name => `Download ${name}`,
  artifactDownloadFailed: 'Could not download the artifact.',
  pendingVideos: 'Videos',
  pendingVideo: 'Generating video…',
  pendingVideoFailed: 'Video generation failed.',
  errorCodes: {},
}

export function setAgentTaskLabels(next: AgentTaskBlockLabels): void {
  labels = next
}

export interface AgentTaskContext {
  projectId: string
  documentId: string
  locale?: string
  /** Only an editable, live document may insert the result into its body. */
  canEdit: boolean
}

let context: AgentTaskContext | null = null
const contextListeners = new Set<() => void>()

/** Bind the current editor document; every block validates against it. */
export function setAgentTaskContext(next: AgentTaskContext | null): void {
  context = next
  for (const listener of contextListeners) listener()
}

/** Follow context changes so blocks mounted before the editor effect settle. */
export function subscribeAgentTaskContext(listener: () => void): () => void {
  contextListeners.add(listener)
  return () => {
    contextListeners.delete(listener)
  }
}

const ACTIVE_STATUSES = new Set([
  'queued',
  'running',
  'waiting_input',
  'waiting_approval',
  'cancelling',
])

export function isActiveAgentTask(status: string | undefined): boolean {
  return Boolean(status && ACTIVE_STATUSES.has(status))
}

/**
 * A completed run may still be generating videos. Keep the block's poll loop
 * alive until every entry is terminal; only `pending` requires new snapshots,
 * because a `failed` entry stays in the result forever.
 */
function hasPendingVideos(task: DocumentAgentTask | null): boolean {
  if (task?.status !== 'completed') return false
  return (task.result?.pending_videos ?? []).some(video => video.status === 'pending')
}

export function agentTaskStatusLabel(
  status: DocumentAgentTask['status'],
  dictionary: AgentTaskBlockLabels = labels,
): string {
  switch (status) {
    case 'queued':
      return dictionary.queued
    case 'running':
      return dictionary.running
    case 'waiting_input':
      return dictionary.waitingInput
    case 'waiting_approval':
      return dictionary.waitingApproval
    case 'cancelling':
      return dictionary.cancelling
    case 'completed':
      return dictionary.completed
    case 'cancelled':
      return dictionary.cancelled
    case 'interrupted':
      return dictionary.interrupted
    case 'failed':
    default:
      return dictionary.failed
  }
}

/* -------------------------------------------------------------------------- */
/* Shared authoritative store                                                 */
/* -------------------------------------------------------------------------- */

interface TaskEntry {
  task: DocumentAgentTask | null
  state: 'loading' | 'ready' | 'unavailable'
  listeners: Set<(task: DocumentAgentTask | null, state: TaskEntry['state']) => void>
  timer?: ReturnType<typeof setTimeout>
  inFlight: boolean
}

const entries = new Map<string, TaskEntry>()
const POLL_ACTIVE_MS = 2500

function taskKey(projectId: string, documentId: string, taskId: string): string {
  return `${projectId}\u0000${documentId}\u0000${taskId}`
}

function notify(entry: TaskEntry): void {
  for (const listener of entry.listeners) {
    listener(entry.task, entry.state)
  }
}

function schedule(entry: TaskEntry, projectId: string, documentId: string, taskId: string): void {
  clearTimeout(entry.timer)
  entry.timer = undefined
  if (entry.listeners.size === 0) return
  const active =
    entry.state === 'loading' ||
    isActiveAgentTask(entry.task?.status) ||
    hasPendingVideos(entry.task)
  if (!active) return
  entry.timer = setTimeout(() => {
    entry.timer = undefined
    void load(taskKey(projectId, documentId, taskId), projectId, documentId, taskId)
  }, POLL_ACTIVE_MS)
}

async function load(
  key: string,
  projectId: string,
  documentId: string,
  taskId: string,
): Promise<void> {
  const entry = entries.get(key)
  if (!entry || entry.inFlight || entry.listeners.size === 0) return
  entry.inFlight = true
  try {
    const task = await colslandApi.getDocumentAgentTask(projectId, documentId, taskId)
    entry.task = task
    entry.state = 'ready'
  } catch (error) {
    // A block pasted from another document, a deleted task or revoked access
    // is permanently unavailable. A transport/5xx failure keeps the loading
    // state so the poll retries instead of claiming the task is gone.
    const permanent =
      error instanceof ApiError &&
      (error.code === 403 ||
        error.code === 404 ||
        (error.code >= 4000 && error.code < 5000))
    if (permanent) {
      entry.task = null
      entry.state = 'unavailable'
    } else {
      entry.state = 'loading'
    }
  } finally {
    entry.inFlight = false
    // A `return` inside `finally` would swallow the poll error; the loop just
    // stops for an entry that was unsubscribed while the request was in flight.
    const current = entries.get(key)
    if (current) {
      notify(current)
      schedule(current, projectId, documentId, taskId)
    }
  }
}

/**
 * Subscribe one block to one task. Multiple blocks for the same task share a
 * single poll loop. Callers get the last known snapshot immediately.
 */
export function subscribeAgentTask(
  projectId: string,
  documentId: string,
  taskId: string,
  listener: (task: DocumentAgentTask | null, state: TaskEntry['state']) => void,
): () => void {
  const key = taskKey(projectId, documentId, taskId)
  let entry = entries.get(key)
  if (!entry) {
    entry = {
      task: null,
      state: 'loading',
      listeners: new Set(),
      timer: undefined,
      inFlight: false,
    }
    entries.set(key, entry)
  }
  entry.listeners.add(listener)
  listener(entry.task, entry.state)
  if (!entry.timer && !entry.inFlight && entry.state === 'loading') {
    void load(key, projectId, documentId, taskId)
  } else {
    schedule(entry, projectId, documentId, taskId)
  }
  return () => {
    const current = entries.get(key)
    if (!current) return
    current.listeners.delete(listener)
    if (current.listeners.size === 0) {
      clearTimeout(current.timer)
      current.timer = undefined
      entries.delete(key)
    }
  }
}

/** Return the cached task if ready, otherwise fetch it once without starting a poll loop. */
export async function ensureAgentTaskLoaded(
  projectId: string,
  documentId: string,
  taskId: string,
): Promise<DocumentAgentTask | null> {
  const entry = entries.get(taskKey(projectId, documentId, taskId))
  if (entry?.state === 'ready' && entry.task) return entry.task
  if (entry?.state === 'unavailable') return null
  try {
    return await colslandApi.getDocumentAgentTask(projectId, documentId, taskId)
  } catch {
    return null
  }
}

/** Force an immediate refresh, e.g. after cancel or an approval completes. */
export function refreshAgentTask(
  projectId: string,
  documentId: string,
  taskId: string,
): void {
  const key = taskKey(projectId, documentId, taskId)
  const entry = entries.get(key)
  if (!entry) return
  clearTimeout(entry.timer)
  entry.timer = undefined
  void load(key, projectId, documentId, taskId)
}

// A completed task can produce assets after the editor already loaded the
// project tree. Refresh that tree once per artifact set, not once per mounted
// result block or polling tick.
const notifiedArtifactSignatures = new Map<string, string>()

function notifyNewArtifacts(
  key: string,
  task: DocumentAgentTask | null,
): void {
  const artifacts = task?.status === 'completed' ? (task.result?.artifacts ?? []) : []
  if (artifacts.length === 0) return
  const signature = artifacts
    .map(artifact => artifact.asset_id)
    .sort()
    .join('|')
  if (notifiedArtifactSignatures.get(key) === signature) return
  notifiedArtifactSignatures.set(key, signature)
  notifyMediaUploaded()
}

/* -------------------------------------------------------------------------- */
/* Block view                                                                 */
/* -------------------------------------------------------------------------- */

interface TaskBlock {
  id: string
  props: { taskId?: string }
}

interface TaskEditor {
  removeBlocks: (blocks: unknown[]) => void
  insertBlocks: (blocks: unknown[], reference: unknown, placement: 'after') => unknown
  /** BlockNote's own Markdown → block conversion (tables, code, lists, ...). */
  tryParseMarkdownToBlocks: (markdown: string) => unknown[]
  isEditable?: boolean
}

function canEdit(editor: unknown): editor is TaskEditor {
  return (
    typeof editor === 'object' &&
    editor !== null &&
    'removeBlocks' in editor &&
    'insertBlocks' in editor
  )
}

function statusTone(status: string | undefined): string {
  if (status === 'completed') return 'is-completed'
  if (status === 'failed') return 'is-failed'
  if (status === 'cancelled' || status === 'interrupted') return 'is-stopped'
  if (isActiveAgentTask(status)) return 'is-active'
  return ''
}

const RESULT_INTERACTION_SELECTOR =
  'a, button, input, select, textarea, summary, [role="button"], [role="link"], [contenteditable="true"]'

function copyAgentTaskSelection(event: React.ClipboardEvent<HTMLDivElement>): void {
  const result = event.currentTarget
  const selection = result.ownerDocument.getSelection()
  if (!selection || selection.isCollapsed || selection.rangeCount === 0) return
  const range = selection.getRangeAt(0)
  if (!result.contains(range.commonAncestorContainer)) return
  if (!rangeContainsMath(range, result) || !event.clipboardData) return
  const text = markdownTextFromRange(range, result)
  event.preventDefault()
  event.clipboardData.setData('text/plain', text)
}

/** Exported for unit tests; production mounts it through the block spec. */
export function AgentTaskView({
  taskId,
  editor,
  blockId,
  onSelectBlock,
}: {
  taskId: string
  editor: TaskEditor | null
  blockId: string
  onSelectBlock?: () => void
}): React.ReactElement {
  const [activeContext, setActiveContext] = React.useState<AgentTaskContext | null>(context)
  const [task, setTask] = React.useState<DocumentAgentTask | null>(null)
  const [state, setState] = React.useState<'loading' | 'ready' | 'unavailable'>('loading')
  const [copied, setCopied] = React.useState(false)
  const [selectedRange, setSelectedRange] = React.useState<Range | null>(null)
  const [busy, setBusy] = React.useState(false)
  const [confirmCancel, setConfirmCancel] = React.useState(false)
  const [confirmDelete, setConfirmDelete] = React.useState(false)
  const resultGestureRef = React.useRef<{ x: number; y: number } | null>(null)

  React.useEffect(() => {
    setActiveContext(context)
    return subscribeAgentTaskContext(() => setActiveContext(context))
  }, [])

  const projectId = activeContext?.projectId ?? ''
  const documentId = activeContext?.documentId ?? ''

  React.useEffect(() => {
    if (!projectId || !documentId) {
      setTask(null)
      setState('loading')
      return
    }
    return subscribeAgentTask(projectId, documentId, taskId, (next, nextState) => {
      setTask(next)
      setState(nextState)
    })
  }, [projectId, documentId, taskId])

  // A completed run may have created project assets after the sidebar tree was
  // loaded. Refresh it once per artifact set so readers see the new files
  // without reloading the page.
  React.useEffect(() => {
    if (!projectId || !documentId) return
    notifyNewArtifacts(taskKey(projectId, documentId, taskId), task)
  }, [projectId, documentId, taskId, task])

  const editable = Boolean(editor && editor.isEditable !== false && activeContext?.canEdit)
  const artifacts = task?.status === 'completed' ? (task.result?.artifacts ?? []) : []
  const pendingVideos = task?.status === 'completed' ? (task.result?.pending_videos ?? []) : []
  const resultText = task?.result?.text ?? ''
  const resultLocale = isLocale(activeContext?.locale) ? activeContext.locale : defaultLocale
  const errorLabel = task?.error_code
    ? labels.errorCodes[task.error_code] ?? labels.failed
    : labels.failed

  const copy = () => {
    if (!resultText) return
    void navigator.clipboard.writeText(resultText).then(
      () => {
        setCopied(true)
        setTimeout(() => setCopied(false), 1500)
      },
      () => undefined,
    )
  }

  const artifactToBlock = (artifact: DocumentAgentTaskArtifact): Record<string, unknown> => {
    const mode = getFilePreviewMode({
      filename: artifact.name,
      mimeType: artifact.content_type,
    })
    const type =
      mode === 'image' || mode === 'video' || mode === 'audio' ? mode : 'file'
    return {
      type,
      props: {
        url: '',
        name: artifact.name,
        assetId: artifact.asset_id,
      },
    }
  }

  const insertAsText = () => {
    const hasText = resultText.trim().length > 0
    if ((!hasText && artifacts.length === 0) || !editor || !editable) return
    try {
      // Use BlockNote's Markdown parser so headings, lists, tables and code
      // blocks keep their structure instead of degrading to plain paragraphs,
      // while converting Markdown formulas into real math nodes and appending
      // generated artifacts as real media/file blocks.
      const blocks: unknown[] = hasText
        ? parseMarkdownBlocksWithMath(
            markdown => editor.tryParseMarkdownToBlocks(markdown),
            resultText,
          )
        : []
      for (const artifact of artifacts) {
        blocks.push(artifactToBlock(artifact))
      }
      if (blocks.length === 0) throw new Error('empty markdown')
      editor.insertBlocks(blocks, blockId, 'after')
    } catch {
      window.dispatchEvent(new CustomEvent('colsland-agent-task-toast', {
        detail: { message: labels.insertFailed },
      }))
    }
  }

  const cancelTask = async () => {
    if (busy) return
    setBusy(true)
    try {
      await colslandApi.cancelDocumentAgentTask(projectId, documentId, taskId)
      setConfirmCancel(false)
      refreshAgentTask(projectId, documentId, taskId)
    } catch {
      window.dispatchEvent(new CustomEvent('colsland-agent-task-toast', {
        detail: { message: labels.cancelFailed },
      }))
    } finally {
      setBusy(false)
    }
  }

  const remove = async () => {
    if (!editor) return
    const decision = agentTaskDeleteDecision({
      status: task?.status,
      canManage: Boolean(task?.can_manage),
      confirmed: confirmDelete,
    })
    if (decision === 'confirm') {
      setConfirmDelete(true)
      return
    }
    if (decision === 'blocked') {
      // A running task the caller cannot cancel must not be orphaned by
      // deleting its only visible result block.
      setConfirmDelete(false)
      window.dispatchEvent(
        new CustomEvent('colsland-agent-task-toast', {
          detail: { message: labels.cannotCancelRunning },
        }),
      )
      return
    }
    if (isActiveAgentTask(task?.status)) {
      setBusy(true)
      try {
        await colslandApi.cancelDocumentAgentTask(projectId, documentId, taskId)
      } catch {
        // Cancellation failed: keep the block so the run stays visible and
        // the user never sees a false removal.
        setConfirmDelete(false)
        window.dispatchEvent(
          new CustomEvent('colsland-agent-task-toast', {
            detail: { message: labels.cancelFailed },
          }),
        )
        return
      } finally {
        setBusy(false)
      }
    }
    editor.removeBlocks([{ id: blockId }])
  }

  /**
   * ProseMirror turns a mousedown inside the read-only result node view into a
   * NodeSelection over the whole block, which replaces native text selection.
   * Keep result interactions local and focus the result frame so ProseMirror no
   * longer owns the DOM selection; controls inside it keep their native focus.
   * A plain click still selects the block for its outer highlight, while a
   * drag keeps the browser's range selection.
   */
  const handleResultMouseDown = (event: React.MouseEvent<HTMLDivElement>): void => {
    const result = event.currentTarget
    if (!event.target || !result.contains(event.target as Node)) return
    event.stopPropagation()
    if (event.button !== 0) {
      resultGestureRef.current = null
      return
    }
    const target = event.target as Element | null
    const interactive = target?.closest?.(RESULT_INTERACTION_SELECTOR)
    if (interactive && result.contains(interactive)) {
      resultGestureRef.current = null
      return
    }
    resultGestureRef.current = { x: event.clientX, y: event.clientY }
    result.focus({ preventScroll: true })
  }

  const handleResultMouseUp = (event: React.MouseEvent<HTMLDivElement>): void => {
    const start = resultGestureRef.current
    resultGestureRef.current = null
    if (!start || event.button !== 0) return
    event.stopPropagation()
    const dragged = Math.hypot(event.clientX - start.x, event.clientY - start.y) > 4
    const selection = typeof window === 'undefined' ? null : window.getSelection()
    if (dragged || (selection && !selection.isCollapsed)) return
    selection?.removeAllRanges()
    onSelectBlock?.()
  }

  const children: React.ReactElement[] = []
  const actions: { label: string; icon: LucideIcon; run: () => void; keepOpen?: boolean }[] = []
  let deleteLabel: string | undefined
  const resultProps = {
    tabIndex: -1,
    onMouseDown: handleResultMouseDown,
    onMouseUp: handleResultMouseUp,
    onCopy: copyAgentTaskSelection,
  }

  if (!projectId || !documentId || state === 'loading') {
    children.push(createElement('div', { key: 'loading', className: 'colsland-agent-task-muted' }, labels.loading))
  } else if (state === 'unavailable' || !task) {
    children.push(
      createElement('div', { key: 'unavailable', className: 'colsland-agent-task-muted' }, labels.unavailable),
    )
  } else {
    const statusLabel = task.status === 'failed' ? errorLabel : agentTaskStatusLabel(task.status)
    const initiatorName = task.initiator_username?.trim() || labels.initiatorUnknown
    children.push(
      createElement(
        'div',
        { key: 'head', className: 'colsland-agent-task-head' },
        createElement('span', { className: 'colsland-agent-task-agent' }, task.agent_name || labels.agentFallback),
        task.initiator_id
          ? createElement('button', {
              type: 'button',
              className: 'colsland-agent-task-initiator is-clickable',
              'data-user-id': task.initiator_id,
              'data-label': initiatorName,
              'data-mention-id': `task-${taskId}`,
            }, labels.initiatorLabel(initiatorName))
          : createElement('span', { className: 'colsland-agent-task-initiator' }, labels.initiatorLabel(initiatorName)),
        task.parent_task_id
          ? createElement('span', { className: 'colsland-agent-task-continued' }, labels.continuedBadge ?? 'Continued')
          : null,
        createElement(
          'span',
          { className: `colsland-agent-task-status ${statusTone(task.status)}` },
          createElement('span', { className: 'colsland-agent-task-dot', 'aria-hidden': 'true' }),
          statusLabel,
        ),
        task.can_manage && isActiveAgentTask(task.status)
          ? createElement(
              'button',
              {
                type: 'button',
                className: 'colsland-agent-task-action is-manage',
                disabled: busy,
                onClick: confirmCancel ? () => void cancelTask() : () => setConfirmCancel(true),
              },
              confirmCancel ? labels.cancelConfirm : labels.cancel,
            )
          : null,
      ),
    )

    if (
      task.status === 'completed' &&
      (resultText || artifacts.length > 0 || pendingVideos.length > 0)
    ) {
      children.push(
        createElement(
          'div',
          { key: 'result', className: 'colsland-agent-task-section' },
          resultText
            ? (task.result?.format === 'markdown'
                ? createElement(
                    'div',
                    {
                      className: 'colsland-agent-task-result is-markdown',
                      ...resultProps,
                    },
                    createElement(NextIntlClientProvider, {
                      locale: resultLocale,
                      messages: getResultMessages(resultLocale),
                      // oxlint-disable-next-line react/no-children-prop -- NextIntlClientProvider types require children in props
                      children: createElement(TextWithCitations, {
                        text: resultText,
                        sources: EMPTY_SOURCES,
                        processCitations: false,
                      }),
                    }),
                  )
                : createElement(
                    'div',
                    {
                      className: 'colsland-agent-task-result',
                      ...resultProps,
                    },
                    resultText,
                  ))
            : null,
          artifacts.length > 0
            ? createElement(AgentTaskArtifacts, {
                key: 'artifacts',
                artifacts,
                labels: {
                  title: labels.artifacts,
                  preview: labels.previewArtifact,
                  download: labels.downloadArtifact,
                  downloadFailed: labels.artifactDownloadFailed,
                },
              })
            : null,
          pendingVideos.length > 0
            ? createElement(AgentTaskPendingVideos, {
                key: 'pending-videos',
                videos: pendingVideos,
                labels: {
                  title: labels.pendingVideos,
                  pending: labels.pendingVideo,
                  failed: labels.pendingVideoFailed,
                },
              })
            : null,
        ),
      )
    }
    if (task.status === 'failed' || task.status === 'cancelled' || task.status === 'interrupted') {
      children.push(
        createElement(
          'div',
          { key: 'error', className: 'colsland-agent-task-error' },
          task.status === 'failed' ? errorLabel : agentTaskStatusLabel(task.status),
        ),
      )
    }

    if (task.status === 'completed' && resultText) {
      actions.push({ label: copied ? labels.copied : labels.copy, icon: copied ? Check : Copy, run: copy, keepOpen: true })
    }
    if (task.status === 'completed' && editable && (resultText.trim().length > 0 || artifacts.length > 0)) {
      actions.push({ label: labels.insertAsText, icon: FileInput, run: insertAsText })
    }
    if ((task.can_view_chat && task.conversation_id) || task.status === 'completed') {
      actions.push({
          label: labels.viewChat ?? 'Open chat',
          icon: MessageCircle,
          run: () => {
            window.dispatchEvent(
              new CustomEvent('colsland-agent-task-open-chat', {
                detail: {
                  blockId,
                  taskId,
                  agentId: task.agent_id,
                  agentName: task.agent_name || labels.agentFallback,
                  conversationId: task.can_view_chat
                    ? (task.conversation_id ?? null)
                    : null,
                },
              }),
            )
          },
      })
    }
    if (editable && !isActiveAgentTask(task.status)) {
      actions.push({
          label: labels.followUp ?? 'Follow up',
          icon: MessageSquarePlus,
          run: () => {
            window.dispatchEvent(
              new CustomEvent('colsland-agent-task-followup', {
                detail: {
                  blockId,
                  taskId,
                  agentId: task.agent_id,
                  agentName: task.agent_name || labels.agentFallback,
                },
              }),
            )
          },
      })
    }
    if (editable) deleteLabel = confirmDelete
      ? (isActiveAgentTask(task.status) ? labels.deleteRunningConfirm : labels.deleteConfirm)
      : labels.deleteBlock
  }

  const hasMenu = actions.length > 0 || Boolean(deleteLabel)
  const menuItems = (contextMenu: boolean) => {
    const Item = contextMenu ? ContextMenuItem : DropdownMenuItem
    const Separator = contextMenu ? ContextMenuSeparator : DropdownMenuSeparator
    const Group = contextMenu ? ContextMenuGroup : DropdownMenuGroup
    return createElement(Group, null,
      contextMenu && selectedRange ? createElement(Item, {
        onClick: () => {
          const ancestor = selectedRange.commonAncestorContainer
          const root = (ancestor instanceof Element ? ancestor : ancestor.parentElement)?.closest('.colsland-agent-task-result')
          const text = root ? markdownTextFromRange(selectedRange, root) : ''
          void navigator.clipboard.writeText(text).catch(() => undefined)
        },
      }, createElement(TextSelect, { 'aria-hidden': true }), labels.copySelection) : null,
      ...actions.map((action, index) => createElement(Item, {
        key: index, onClick: action.run, closeOnClick: !action.keepOpen,
      }, createElement(action.icon, { 'aria-hidden': true }), action.label)),
      deleteLabel && (actions.length > 0 || (contextMenu && selectedRange)) ? createElement(Separator) : null,
      deleteLabel ? createElement(Item, {
        variant: 'destructive', disabled: busy, closeOnClick: confirmDelete,
        onClick: () => void remove(),
      }, createElement(Trash2, { 'aria-hidden': true }), deleteLabel) : null,
    )
  }
  const block = createElement(
    'div',
    {
      className: `colsland-agent-task ${statusTone(task?.status)}`,
      'data-agent-task-id': taskId,
      'data-agent-task-status': task?.status ?? state,
      'data-agent-task-menu': hasMenu || undefined,
      onContextMenuCapture: hasMenu ? (event: React.MouseEvent<HTMLDivElement>) => {
        const result = (event.target as Element).closest('.colsland-agent-task-result')
        const selection = event.currentTarget.ownerDocument.getSelection()
        const range = selection?.rangeCount && !selection.isCollapsed ? selection.getRangeAt(0) : null
        setSelectedRange(range && result?.contains(range.commonAncestorContainer) ? range.cloneRange() : null)
      } : undefined,
    },
    ...children,
    hasMenu ? createElement(DropdownMenu, {
      onOpenChange: open => { if (!open) setConfirmDelete(false) },
    }, createElement(DropdownMenuTrigger, {
      className: 'colsland-agent-task-menu-button', 'aria-label': labels.actions,
    }, createElement(Ellipsis, { size: 16, 'aria-hidden': true })),
    createElement(DropdownMenuContent, { align: 'end' }, menuItems(false))) : null,
  )
  return hasMenu ? createElement(ContextMenu, {
    onOpenChange: open => { if (!open) setConfirmDelete(false) },
  }, createElement(ContextMenuTrigger, { render: block }),
  createElement(ContextMenuContent, null, menuItems(true))) : block
}

const implementation = {
  render(
    this: { blockContentDOMAttributes?: Record<string, string> },
    block: TaskBlock,
    editor: unknown,
  ) {
    const dom = document.createElement('div')
    dom.className = 'colsland-agent-task-block'
    for (const [name, value] of Object.entries(this.blockContentDOMAttributes ?? {})) {
      if (name === 'class') dom.className = `${dom.className} ${value}`.trim()
      else dom.setAttribute(name, value)
    }
    if (!dom.hasAttribute('data-content-type')) {
      dom.setAttribute('data-content-type', 'agentTask')
    }
    const root = createRoot(dom)
    const taskId = typeof block.props.taskId === 'string' ? block.props.taskId : ''
    if (!taskId) {
      root.render(
        createElement('div', { className: 'colsland-agent-task colsland-agent-task-muted' }, labels.unavailable),
      )
    } else {
      root.render(
        createElement(AgentTaskView, {
          taskId,
          editor: canEdit(editor) ? editor : null,
          blockId: block.id,
          onSelectBlock: () => {
            selectEditorBlockNode(editor, block.id)
          },
        }),
      )
    }
    return {
      dom,
      // Keep the block selectable for its outer border highlight without
      // ProseMirror making the whole node draggable, which would turn drag
      // selection inside the result into a block drag.
      selectNode: () => {
        const content = dom.parentElement
        if (!content) return
        content.classList.add('ProseMirror-selectednode')
        content.removeAttribute('draggable')
      },
      deselectNode: () => {
        const content = dom.parentElement
        if (!content) return
        content.classList.remove('ProseMirror-selectednode')
        content.removeAttribute('draggable')
      },
      stopEvent: (event: Event) => {
        const target = event.target as Element | null
        return Boolean(target?.closest?.('.colsland-agent-task-result, .colsland-agent-task-menu-button'))
      },
      destroy: () => {
        // ProseMirror may destroy node views while React is rendering.
        setTimeout(() => root.unmount(), 0)
      },
    }
  },
  parse: () => undefined,
  toExternalHTML() {
    // The document JSON snapshot deliberately excludes task content; exports
    // get an inert marker instead of a live status that could be stale.
    const dom = document.createElement('div')
    dom.className = 'colsland-agent-task-export'
    dom.textContent = labels.title
    return { dom }
  },
}

export const agentTaskBlockSpec = createBlockSpec(
  {
    type: AGENT_TASK_TYPE,
    propSchema: {
      taskId: { default: '' },
    },
    content: 'none',
  },
  implementation,
)() as unknown as AnyBlockSpec
