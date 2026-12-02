'use client'

import { useParams, useSearchParams } from '@/lib/navigation'
import { AgentRunPage } from './_components/agent-run-page'
import { WorkflowRunPage } from './_components/workflow-run-page'

export default function UnifiedRunPage() {
  const { id = '' } = useParams<{ id: string }>()
  const searchParams = useSearchParams()
  const type = searchParams.get('type') === 'workflow' ? 'workflow' : 'agent'

  return type === 'workflow' ? (
    <WorkflowRunPage id={id} />
  ) : (
    <AgentRunPage id={id} />
  )
}
