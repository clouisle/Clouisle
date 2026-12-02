'use client'

import { DocumentDetailClient } from './_components/document-detail-client'
import { useParams } from '@/lib/navigation'

export default function DocumentDetailPage() {
  const { id = '', docId = '' } = useParams<{ id: string; docId: string }>()
  
  return (
    <div className="h-[calc(100vh-56px)] overflow-hidden px-8 py-4">
      <DocumentDetailClient knowledgeBaseId={id} documentId={docId} />
    </div>
  )
}
