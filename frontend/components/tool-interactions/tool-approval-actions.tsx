'use client'

import * as React from 'react'
import { Check, Clock, Loader2, X } from 'lucide-react'
import { useLocale, useTranslations } from '@/lib/i18n'
import { toast } from 'sonner'
import {
  toolApprovalsApi,
  toolExecutionsApi,
  type ToolApprovalResolution,
} from '@/lib/api/tool-approvals'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { formatDateTime } from '@/lib/utils'

/**
 * Inline approve/reject for one tool execution, or the outcome once decided.
 *
 * Shared by the notification-center row and the bridged IM card so an
 * approval delivered as a message can be decided where it was read, without
 * opening a run page. When a request ID is available, the decision binds to
 * that exact gate rather than whichever gate is currently pending.
 *
 * A decided request keeps its message: `resolution` replaces the buttons with
 * what was decided, by whom and when, so the conversation stays a record of the
 * approval instead of losing it.
 */
export interface ToolApprovalActionsProps {
  executionId: string
  requestId?: string
  preview?: Record<string, unknown> | null
  /** Recorded outcome; renders in place of the buttons when present. */
  resolution?: ToolApprovalResolution | null
  /** What was requested (the tool name), shown with the outcome. */
  subject?: string | null
  /** Called after a successful decision; awaited so the card keeps its buttons
   * disabled until the refreshed state arrives. */
  onResolved?: () => void | Promise<void>
  size?: 'sm' | 'default'
}

const RESOLUTION_ICON = {
  approved: Check,
  rejected: X,
  expired: Clock,
  cancelled: X,
} as const

const RESOLUTION_VARIANT = {
  approved: 'default',
  rejected: 'destructive',
  expired: 'secondary',
  cancelled: 'secondary',
} as const

function ToolApprovalOutcome({
  resolution,
  subject,
}: {
  resolution: ToolApprovalResolution
  subject?: string | null
}) {
  const t = useTranslations('approvals.approval')
  const locale = useLocale()
  const Icon = RESOLUTION_ICON[resolution.status]
  const meta = [
    resolution.decided_by_name
      ? t('resolution.byDecider', { name: resolution.decided_by_name })
      : null,
    resolution.decided_at
      ? formatDateTime(resolution.decided_at, locale)
      : null,
    resolution.pending_others ? t('resolution.pendingOthers') : null,
  ].filter((part): part is string => Boolean(part))

  return (
    <div
      className="flex items-center justify-between gap-3"
      data-testid="tool-approval-outcome"
    >
      {/* Two lines so the subject and the outcome stay readable separately; the
          single-line variant this replaced ran the tool name, verdict, decider
          and timestamp together. */}
      <div className="min-w-0">
        {subject && (
          <div className="truncate text-sm font-medium text-foreground">
            {subject}
          </div>
        )}
        {meta.length > 0 && (
          <div className="mt-0.5 flex flex-wrap items-center gap-x-1.5 text-xs text-muted-foreground">
            {meta.map((part, index) => (
              <React.Fragment key={part}>
                {index > 0 && <span aria-hidden>·</span>}
                <span>{part}</span>
              </React.Fragment>
            ))}
          </div>
        )}
      </div>
      <Badge variant={RESOLUTION_VARIANT[resolution.status]} className="shrink-0">
        <Icon />
        {t(`statuses.${resolution.status}`)}
      </Badge>
    </div>
  )
}

export function ToolApprovalActions({
  executionId,
  requestId,
  preview,
  resolution,
  subject,
  onResolved,
  size = 'sm',
}: ToolApprovalActionsProps) {
  const t = useTranslations('approvals.approval')
  const [submitting, setSubmitting] = React.useState<'approve' | 'reject' | null>(
    null
  )
  const disposedRef = React.useRef(false)

  React.useEffect(() => {
    disposedRef.current = false
    return () => {
      disposedRef.current = true
    }
  }, [])

  const decide = async (decision: 'approve' | 'reject') => {
    setSubmitting(decision)
    try {
      const input = {
        decision,
        // One decision per click: a double submit must not record twice.
        idempotency_key: crypto.randomUUID(),
      }
      if (requestId) await toolApprovalsApi.decide(requestId, input)
      else await toolExecutionsApi.decide(executionId, input)
      toast.success(
        t(decision === 'approve' ? 'approvedToast' : 'rejectedToast')
      )
      await onResolved?.()
    } catch (err) {
      toast.error(
        err instanceof Error && err.message
          ? err.message
          : t('decisionFailed')
      )
    } finally {
      if (!disposedRef.current) setSubmitting(null)
    }
  }

  if (resolution) {
    return <ToolApprovalOutcome resolution={resolution} subject={subject} />
  }

  return (
    <div className="space-y-3">
      {preview && (
        <div className="space-y-2 break-words text-xs">
          {typeof preview.operation === 'string' && (
            <p>{t('operation')}: {preview.operation}</p>
          )}
          {typeof preview.account_label === 'string' && (
            <p>{t('connection')}: {preview.account_label}</p>
          )}
          <p className="text-muted-foreground">{t('parameters')}</p>
          <pre className="max-h-40 overflow-auto whitespace-pre-wrap break-all rounded bg-muted/50 p-2">
            {JSON.stringify(preview.parameters, null, 2)}
          </pre>
        </div>
      )}
      <div className="flex items-center justify-end gap-2">
        {/* Deciding is the core action here, and `size="sm"` alone is 32px tall;
            the 44px floor keeps both controls inside the required touch target. */}
        <Button
          size={size}
          variant="outline"
          className="min-h-11 min-w-11 cursor-pointer"
          disabled={submitting !== null}
          onClick={(event) => {
            event.stopPropagation()
            void decide('reject')
          }}
        >
          {submitting === 'reject' ? (
            <Loader2 className="mr-1 h-4 w-4 animate-spin" />
          ) : (
            <X className="mr-1 h-4 w-4" />
          )}
          {t('reject')}
        </Button>
        <Button
          size={size}
          className="min-h-11 min-w-11 cursor-pointer"
          disabled={submitting !== null}
          onClick={(event) => {
            event.stopPropagation()
            void decide('approve')
          }}
        >
          {submitting === 'approve' ? (
            <Loader2 className="mr-1 h-4 w-4 animate-spin" />
          ) : (
            <Check className="mr-1 h-4 w-4" />
          )}
          {t('approve')}
        </Button>
      </div>
    </div>
  )
}
