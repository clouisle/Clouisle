'use client'

import { Header } from '@/components/layout/header'
import { KnowledgeBaseDetailClient } from './_components'
import { useParams } from '@/lib/navigation'

export default function KnowledgeBaseDetailPage() {
  const { id = '' } = useParams<{ id: string }>()
  
  return (
    <div className="flex h-full flex-col">
      <Header />
      <div className="flex flex-1 flex-col gap-4 overflow-auto p-4">
        <KnowledgeBaseDetailClient knowledgeBaseId={id} />
      </div>
    </div>
  )
}
