'use client'

import { useParams } from 'next/navigation'
import { DocumentEditor } from '@/app/colsland/_components/document-editor'

export default function ProjectDocumentPage() {
  const params = useParams()
  const documentId = typeof params?.documentId === 'string' ? params.documentId : ''
  return <DocumentEditor documentId={documentId} />
}
