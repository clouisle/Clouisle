'use client'

import * as React from 'react'
import { useRouter } from '@/lib/navigation'
import { Loader2 } from 'lucide-react'
import { adminKnowledgeBasesApi, type KnowledgeBase } from '@/lib/api'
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
      <div className="flex h-64 items-center justify-center">
        <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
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
