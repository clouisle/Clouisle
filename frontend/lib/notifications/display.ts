import type { NotificationItem, NotificationLevel } from '@/lib/api'
import { parseToolApprovalResolution } from '@/lib/api/tool-approvals'

export type NotificationDisplayKind = 'announcement' | 'security' | 'action' | 'delivery' | 'general'

export interface NotificationDisplayMeta {
  kind: NotificationDisplayKind
  priorityScore: number
  isAnnouncement: boolean
  isProminent: boolean
}

const LEVEL_PRIORITY: Record<NotificationLevel, number> = {
  low: 1,
  medium: 2,
  high: 3,
}

const ACTION_TYPES = new Set([
  'team_invite',
  'user_pending_approval',
  'password_force_change',
  'user_mention',
  'user_assigned',
])

const DELIVERY_PREFIXES = ['kb_doc_', 'workflow_run_', 'agent_', 'apikey_', 'model_', 'quota_']
const SECURITY_PREFIXES = ['security_', 'password_']

export function normalizeNotificationType(type: string) {
  return type.replaceAll('.', '_')
}

export function getNotificationDisplayMeta(notification: Pick<NotificationItem, 'type' | 'source' | 'scope' | 'level'>): NotificationDisplayMeta {
  const normalizedType = normalizeNotificationType(notification.type)
  const isAnnouncement = normalizedType === 'system_announcement'
    || (notification.source === 'system' && normalizedType.endsWith('_announcement'))

  const kind = getNotificationDisplayKind(normalizedType, isAnnouncement)
  const priorityScore = LEVEL_PRIORITY[notification.level] + (isAnnouncement ? 2 : 0) + (kind === 'security' ? 1 : 0)

  return {
    kind,
    priorityScore,
    isAnnouncement,
    isProminent: isAnnouncement || notification.level === 'high' || kind === 'security',
  }
}

function getNotificationDisplayKind(type: string, isAnnouncement: boolean): NotificationDisplayKind {
  if (isAnnouncement) {
    return 'announcement'
  }

  if (ACTION_TYPES.has(type)) {
    return 'action'
  }

  if (SECURITY_PREFIXES.some((prefix) => type.startsWith(prefix))) {
    return 'security'
  }

  if (DELIVERY_PREFIXES.some((prefix) => type.startsWith(prefix))) {
    return 'delivery'
  }

  return 'general'
}

/** Approval notifications carry the pause-request coordinates in `data`. */
export function getPauseActionMeta(item: Pick<NotificationItem, 'type' | 'data'>) {
  if (item.type !== 'workflow.pause_pending') return null
  const data = item.data as Record<string, unknown> | null | undefined
  const workflowId = typeof data?.workflow_id === 'string' ? data.workflow_id : null
  const runId = typeof data?.run_id === 'string' ? data.run_id : null
  const requestId = typeof data?.pause_request_id === 'string' ? data.pause_request_id : null
  return workflowId && runId && requestId ? { workflowId, runId, requestId } : null
}

/**
 * Tool-approval notifications carry the execution that must be decided.
 *
 * The decision is execution-scoped, so the row only needs that id; the run link
 * stays on the notification for "open run". A decided request keeps its row and
 * carries the outcome instead, so the row renders that rather than stale
 * buttons.
 */
export function getToolApprovalActionMeta(
  item: Pick<NotificationItem, 'type' | 'data'>,
) {
  if (item.type !== 'tool.approval_pending') return null
  const data = item.data as Record<string, unknown> | null | undefined
  const executionId =
    typeof data?.tool_execution_id === 'string' ? data.tool_execution_id : null
  if (!executionId) return null
  return {
    executionId,
    resolution: parseToolApprovalResolution(data?.resolution),
  }
}
