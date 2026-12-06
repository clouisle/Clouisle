'use client'

import { Header } from '@/components/layout/header'
import { DocumentsPreviewClient } from './_components/documents-preview-client'
import { useParams, useSearchParams } from '@/lib/navigation'

export default function DocumentsPreviewPage() {
  const { id = '' } = useParams<{ id: string }>()
  const docs = useSearchParams().get('docs') ?? undefined
  
  // 解析文档 ID 列表
  const documentIds = docs ? docs.split(',') : []
  
  return (
    <div className="flex h-svh flex-col overflow-hidden">
      <Header />
      <div className="flex-1 min-h-0 overflow-hidden">
        <DocumentsPreviewClient 
          knowledgeBaseId={id} 
          documentIds={documentIds} 
        />
      </div>
    </div>
  )
}
