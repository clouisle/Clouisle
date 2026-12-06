'use client'

import { Header } from '@/components/layout/header'
import { SearchTestClient } from './_components/search-test-client'
import { useParams } from '@/lib/navigation'

export default function SearchTestPage() {
  const { id = '' } = useParams<{ id: string }>()
  return (
    <div className="flex h-full flex-col">
      <Header />
      <div className="flex-1 min-h-0">
        <SearchTestClient knowledgeBaseId={id} />
      </div>
    </div>
  )
}
