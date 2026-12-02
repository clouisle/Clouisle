'use client'

import { SearchTestClient } from './_components/search-test-client'
import { useParams } from '@/lib/navigation'

export default function SearchTestPage() {
  const { id = '' } = useParams<{ id: string }>()
  return <SearchTestClient knowledgeBaseId={id} />
}
