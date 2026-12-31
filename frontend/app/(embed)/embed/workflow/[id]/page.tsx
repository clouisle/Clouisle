'use client'

import * as React from 'react'
import { useSearchParams, useParams } from '@/lib/navigation'
import { useTranslations } from '@/lib/i18n'
import { createEmbedWorkflowRunAdapter } from '@/lib/workflow/embed-run-adapter'
import { normalizeParentOrigin } from '@/lib/embed/parent-origin'
import { WorkflowRunPage } from '@/app/(chat)/run/[id]/_components/workflow-run-page'

function EmbedWorkflowContent() {
  const params = useParams()
  const searchParams = useSearchParams()
  const t = useTranslations('embed.page')
  const workflowId = params.id as string
  const token = searchParams.get('token') || ''
  const parentOrigin = normalizeParentOrigin(searchParams.get('parentOrigin'))
  const [apiKey, setApiKey] = React.useState(token)

  // Listen for a token via postMessage (more secure alternative to the URL).
  React.useEffect(() => {
    const handler = (event: MessageEvent) => {
      // Only accept token handoff from the declared parent origin.
      if (event.source !== window.parent || !parentOrigin || event.origin !== parentOrigin) return
      if (event.data?.type === 'clouisle:token' && event.data?.token) {
        setApiKey(event.data.token)
      }
    }
    window.addEventListener('message', handler)
    window.parent.postMessage({ type: 'clouisle:ready' }, parentOrigin || '*')
    return () => window.removeEventListener('message', handler)
  }, [parentOrigin])

  const adapter = React.useMemo(() => createEmbedWorkflowRunAdapter(apiKey), [apiKey])

  if (!apiKey) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-3 p-4">
        <p className="text-sm text-muted-foreground">{t('invalidToken')}</p>
      </div>
    )
  }

  return <WorkflowRunPage id={workflowId} adapter={adapter} embedMode />
}

export default function EmbedWorkflowPage() {
  return <EmbedWorkflowContent />
}
