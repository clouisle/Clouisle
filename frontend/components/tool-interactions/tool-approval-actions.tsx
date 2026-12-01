'use client'

import * as React from 'react'
import { Check, Loader2, X } from 'lucide-react'
import { useTranslations } from 'next-intl'
import { toast } from 'sonner'
import { toolExecutionsApi } from '@/lib/api/tool-approvals'
import { Button } from '@/components/ui/button'

/**
 * Inline approve/reject for one tool execution.
 *
 * Shared by the notification-center row and the bridged IM card so an
 * approval delivered as a message can be decided where it was read, without
 * opening a run page. The decision goes through the execution-level endpoint,
 * which re-checks that this caller is still part of the audience.
 */
export interface ToolApprovalActionsProps {
  executionId: string
  /** Called after a successful decision so the host can refresh or dismiss. */
  onResolved?: () => void
  size?: 'sm' | 'default'
}

export function ToolApprovalActions({
  executionId,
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
      await toolExecutionsApi.decide(executionId, {
        decision,
        // One decision per click: a double submit must not record twice.
        idempotency_key: crypto.randomUUID(),
      })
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

  return (
    <div className="flex items-center justify-end gap-2">
      <Button
        size={size}
        variant="outline"
        className="cursor-pointer"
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
        className="cursor-pointer"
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
  )
}
