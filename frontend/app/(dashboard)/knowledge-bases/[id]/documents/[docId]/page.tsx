'use client'

import { Header } from '@/components/layout/header'
import { DocumentDetailClient } from './_components/document-detail-client'
import { useParams } from '@/lib/navigation'

export default function DocumentDetailPage() {
  const { id = '', docId = '' } = useParams<{ id: string; docId: string }>()
  
  return (
    <div className="flex h-svh flex-col overflow-hidden">
      <Header />
      <div className="flex-1 min-h-0 overflow-hidden">
        <DocumentDetailClient knowledgeBaseId={id} documentId={docId} />
      </div>
    </div>
  )
}
