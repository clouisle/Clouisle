'use client'

import * as React from 'react'
import { useRouter } from '@/lib/navigation'
import { adminKnowledgeBasesApi, type KnowledgeBase } from '@/lib/api'
import { Skeleton } from '@/components/ui/skeleton'
import { KbApiAccessContent } from '@/components/knowledge-bases/kb-api-access-content'
import { APIKeyDialog } from '../../../../api-keys/_components/api-key-dialog'
import { ShowKeyDialog } from '../../../../api-keys/_components/show-key-dialog'

interface KnowledgeBaseApiClientProps {
  knowledgeBaseId: string
}

export function KnowledgeBaseApiClient({ knowledgeBaseId }: KnowledgeBaseApiClientProps) {
  const router = useRouter()

  const [knowledgeBase, setKnowledgeBase] = React.useState<KnowledgeBase | null>(null)
  const [keyDialogOpen, setKeyDialogOpen] = React.useState(false)
  const [showKeyDialogOpen, setShowKeyDialogOpen] = React.useState(false)
  const [newKey, setNewKey] = React.useState<string | null>(null)

  React.useEffect(() => {
    let cancelled = false
    setKnowledgeBase(null)
    adminKnowledgeBasesApi
      .getKnowledgeBase(knowledgeBaseId)
      .then((data) => {
        if (!cancelled) setKnowledgeBase(data)
      })
      .catch(() => {
        if (!cancelled) router.push('/knowledge-bases')
      })
    return () => {
      cancelled = true
    }
  }, [knowledgeBaseId, router])

  if (!knowledgeBase) {
    return (
      <div className="flex flex-col gap-6" aria-busy="true">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-3">
            <Skeleton className="h-9 w-9 rounded-md" />
            <div className="space-y-2">
              <Skeleton className="h-6 w-48" />
              <Skeleton className="h-4 w-72" />
            </div>
          </div>
          <Skeleton className="h-9 w-28" />
        </div>
        <div className="grid gap-4 lg:grid-cols-2">
          <Skeleton className="h-64 w-full rounded-lg" />
          <Skeleton className="h-64 w-full rounded-lg" />
        </div>
        <Skeleton className="h-48 w-full rounded-lg" />
      </div>
    )
  }

  return (
    <>
      <KbApiAccessContent
        knowledgeBase={knowledgeBase}
        backHref={`/knowledge-bases/${knowledgeBaseId}`}
        onCreateKey={() => setKeyDialogOpen(true)}
      />

      <APIKeyDialog
        open={keyDialogOpen}
        onOpenChange={setKeyDialogOpen}
        presetKnowledgeBaseId={knowledgeBaseId}
        scope="admin"
        onSuccess={(key) => {
          if (key) {
            setNewKey(key)
            setShowKeyDialogOpen(true)
          }
        }}
      />

      <ShowKeyDialog
        open={showKeyDialogOpen}
        onOpenChange={setShowKeyDialogOpen}
        apiKey={newKey}
      />
    </>
  )
}
