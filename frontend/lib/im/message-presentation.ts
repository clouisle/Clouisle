import type { ImMessage } from '@/lib/api/im'

export const IM_MESSAGE_PRESENTATION_VERSION = 1

export type ActionCardType =
  | 'workflow_pause'
  | 'tool_approval'
  | 'document_mention'

export type NoticeCardType = 'team_notice'

export type ImMessagePresentation =
  | { kind: 'markdown' }
  | { kind: 'attachment' }
  | { kind: 'action'; cardType: ActionCardType }
  | { kind: 'card'; cardType: NoticeCardType }

const ACTION_CARD_TYPES: Record<string, true> = {
  workflow_pause: true,
  tool_approval: true,
  document_mention: true,
}

const NOTICE_CARD_TYPES: Record<string, true> = {
  team_notice: true,
}

const UUID_PATTERN =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

export interface DocumentMentionTarget {
  projectId: string
  documentId: string
  mentionId: string
}

export interface DocumentMentionInfo {
  target: DocumentMentionTarget
  actorId: string
  actorName: string
  actorAvatarUrl: string
  teamId: string
  teamName: string
  projectName: string
  documentTitle: string
  excerpt: string
}

export interface TeamNoticeContext {
  teamId: string | null
  teamName: string
}

export interface TeamNoticeText {
  title: string
  body: string
}

export function teamNoticeContext(
  payload: Record<string, unknown> | null | undefined,
): TeamNoticeContext | null {
  if (!payload) return null
  const data = recordValue(payload.data) ?? {}
  const rawName = payload.team_name ?? data.team_name
  const teamName = typeof rawName === 'string' ? rawName.trim() : ''
  if (!teamName) return null
  const rawId = payload.team_id ?? data.team_id
  const teamId =
    typeof rawId === 'string' && rawId.trim().length > 0
      ? rawId.trim()
      : null
  return { teamId, teamName }
}

/**
 * Use structured title/body emitted by the bridge; old messages only have the
 * rendered Markdown (`**title**\n\nbody`) and are parsed as a fallback.
 */
export function teamNoticeText(
  message: Pick<ImMessage, 'payload'> & { content?: string | null },
  teamName: string,
): TeamNoticeText {
  const payload = recordValue(message.payload)
  const content = message.content ?? ''
  let title =
    typeof payload?.title === 'string' ? payload.title.trim() : ''
  let body = typeof payload?.body === 'string' ? payload.body : ''

  if (!title && !body && content) {
    const match = /^\*\*([^\n]+?)\*\*\s*\n+([\s\S]*)$/.exec(content)
    if (match) {
      title = match[1].trim()
      body = match[2]
    } else {
      body = content
    }
  } else if (!body && content) {
    const match = /^\*\*[^\n]+?\*\*\s*\n+([\s\S]*)$/.exec(content)
    body = match ? match[1] : content
  }

  const teamPrefix = `[${teamName}]`
  if (title.startsWith(teamPrefix)) {
    title = title.slice(teamPrefix.length).trim()
  }
  return { title, body }
}

function recordValue(value: unknown): Record<string, unknown> | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null
  return value as Record<string, unknown>
}

export function uuidValue(value: unknown): string | null {
  if (typeof value !== 'string') return null
  const normalized = value.trim().toLowerCase()
  return UUID_PATTERN.test(normalized) ? normalized : null
}

function textField(fields: Record<string, unknown>, key: string): string {
  const value = fields[key]
  return typeof value === 'string' ? value.trim() : ''
}

/**
 * Only structured ids from `payload.data` are trusted. `payload.link_url` is
 * display metadata and is never used for navigation.
 */
export function documentMentionTarget(
  payload: Record<string, unknown> | null | undefined,
): DocumentMentionTarget | null {
  if (!payload || payload.type !== 'colsland.document_mention') return null
  const fields = recordValue(payload.data)
  if (!fields) return null
  const projectId = uuidValue(fields.project_id)
  const documentId = uuidValue(fields.document_id)
  const mentionId = uuidValue(fields.mention_id)
  if (!projectId || !documentId || !mentionId) return null
  return { projectId, documentId, mentionId }
}

export function documentMentionInfo(
  payload: Record<string, unknown> | null | undefined,
): DocumentMentionInfo | null {
  const target = documentMentionTarget(payload)
  if (!target) return null
  const fields = recordValue(payload?.data) ?? {}
  const info: DocumentMentionInfo = {
    target,
    actorId: uuidValue(fields.actor_id) ?? '',
    actorName: textField(fields, 'actor_username'),
    actorAvatarUrl: textField(fields, 'actor_avatar_url'),
    teamId: uuidValue(fields.team_id) ?? '',
    teamName: textField(fields, 'team_name'),
    projectName: textField(fields, 'project_name'),
    documentTitle: textField(fields, 'document_title'),
    excerpt: textField(fields, 'excerpt'),
  }
  // Old events only carry ids; keep the previous generic rendering for them.
  return info.actorName || info.documentTitle ? info : null
}

function pauseDataFromPayload(
  payload: Record<string, unknown> | null,
): Record<string, unknown> | null {
  if (!payload) return null
  return recordValue(payload.data) ?? payload
}

function legacyActionCardType(
  msgType: string,
  payload: Record<string, unknown> | null,
): ActionCardType | null {
  if (!payload) return null
  if (msgType === 'system_notice') {
    return documentMentionTarget(payload) ? 'document_mention' : null
  }
  if (msgType !== 'card') return null
  if (payload.type === 'tool.approval_pending') return 'tool_approval'
  if (payload.type === 'workflow.pause_pending') return 'workflow_pause'
  const data = pauseDataFromPayload(payload)
  const pauseReqId =
    data?.pause_request_id || data?.pauseRequestId || payload.pause_request_id
  const workflowId =
    data?.workflow_id || data?.workflowId || payload.workflow_id
  const runId = data?.run_id || data?.runId || payload.run_id
  return pauseReqId && workflowId && runId ? 'workflow_pause' : null
}

function explicitPresentation(
  payload: Record<string, unknown> | null,
): ImMessagePresentation | null {
  const presentation = recordValue(payload?.presentation)
  if (!presentation) return null
  if (presentation.version !== IM_MESSAGE_PRESENTATION_VERSION) return null
  if (presentation.kind === 'markdown') return { kind: 'markdown' }
  if (presentation.kind === 'attachment') return { kind: 'attachment' }
  if (
    presentation.kind === 'action' &&
    typeof presentation.card_type === 'string' &&
    ACTION_CARD_TYPES[presentation.card_type]
  ) {
    return {
      kind: 'action',
      cardType: presentation.card_type as ActionCardType,
    }
  }
  if (
    presentation.kind === 'card' &&
    typeof presentation.card_type === 'string' &&
    NOTICE_CARD_TYPES[presentation.card_type]
  ) {
    return {
      kind: 'card',
      cardType: presentation.card_type as NoticeCardType,
    }
  }
  return null
}

/**
 * Resolve the explicit presentation protocol, falling back to legacy payload
 * inference for messages sent before `payload.presentation` existed.
 *
 * Action cards are only accepted from system messages (no sender); user-sent
 * content can never opt itself into an action card.
 */
export function resolveMessagePresentation(
  message: Pick<
    ImMessage,
    'msg_type' | 'payload' | 'sender_id' | 'attachment'
  >,
): ImMessagePresentation {
  const payload = recordValue(message.payload)
  const isSystemMessage = !message.sender_id
  const canBeAction =
    isSystemMessage &&
    (message.msg_type === 'card' || message.msg_type === 'system_notice')
  const teamContext = isSystemMessage ? teamNoticeContext(payload) : null
  const canBeTeamCard =
    isSystemMessage &&
    message.msg_type === 'system_notice' &&
    teamContext !== null
  const teamNoticeCard: ImMessagePresentation = {
    kind: 'card',
    cardType: 'team_notice',
  }

  if (payload && 'presentation' in payload) {
    const explicit = explicitPresentation(payload)
    if (explicit) {
      if (explicit.kind === 'action') {
        if (canBeAction) return explicit
      } else if (explicit.kind === 'card') {
        if (canBeTeamCard && explicit.cardType === 'team_notice') {
          return explicit
        }
      } else if (explicit.kind === 'markdown') {
        return canBeTeamCard ? teamNoticeCard : explicit
      } else {
        return explicit
      }
    } else if (canBeAction) {
      return { kind: 'markdown' }
    }
  }

  if (canBeAction) {
    const cardType = legacyActionCardType(message.msg_type, payload)
    if (cardType) return { kind: 'action', cardType }
  }
  if (canBeTeamCard) return teamNoticeCard

  if (message.msg_type === 'file' || message.attachment) {
    return { kind: 'attachment' }
  }

  return { kind: 'markdown' }
}
