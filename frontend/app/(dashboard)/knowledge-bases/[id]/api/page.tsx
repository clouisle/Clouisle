'use client'

import { Header } from '@/components/layout/header'
import { useParams } from '@/lib/navigation'
import { KnowledgeBaseApiClient } from './_components/knowledge-base-api-client'

export default function KnowledgeBaseApiPage() {
  const { id = '' } = useParams<{ id: string }>()

  return (
    <div className="flex h-full flex-col">
      <Header />
      <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
        <KnowledgeBaseApiClient knowledgeBaseId={id} />
      </div>
    </div>
  )
}
