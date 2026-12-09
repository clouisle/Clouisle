'use client'

import * as React from 'react'
import { useParams, useRouter } from '@/lib/navigation'
import { Loader2 } from 'lucide-react'
import { useTeam } from '@/contexts/team-context'
import { knowledgeBasesApi, type KnowledgeBase } from '@/lib/api'
import { KbApiAccessContent } from '@/components/knowledge-bases/kb-api-access-content'
import { APIKeyDialog } from '../../../api-keys/_components/api-key-dialog'
import { ShowKeyDialog } from '../../../api-keys/_components/show-key-dialog'

export default function KnowledgeBaseApiPage() {
  const params = useParams<{ id: string }>()
  const knowledgeBaseId = params.id ?? ''
  const router = useRouter()
  const { currentTeam } = useTeam()

  const [knowledgeBase, setKnowledgeBase] = React.useState<KnowledgeBase | null>(null)
  const [keyDialogOpen, setKeyDialogOpen] = React.useState(false)
  const [showKeyDialogOpen, setShowKeyDialogOpen] = React.useState(false)
  const [newKey, setNewKey] = React.useState<string | null>(null)

  React.useEffect(() => {
    let cancelled = false
    knowledgeBasesApi
      .getKnowledgeBase(knowledgeBaseId, currentTeam?.id)
      .then((data) => {
        if (cancelled) return
        const isOwned = !currentTeam || data.team.id === currentTeam.id
        const isShared =
          data.is_owned === false ||
          Boolean(data.owner_team_id && data.owner_team_id === data.team.id)
        if (!isOwned && !isShared) {
          router.push('/app/kb')
          return
        }
        setKnowledgeBase(data)
      })
      .catch(() => router.push('/app/kb'))
    return () => {
      cancelled = true
    }
  }, [currentTeam, knowledgeBaseId, router])

  if (!knowledgeBase) {
    return (
      <div className="flex h-full items-center justify-center">
        <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
      </div>
    )
  }

  return (
    <div className="h-full overflow-auto" data-testid="kb-api-access-page">
      <div className="flex flex-col px-8 py-6">
        <KbApiAccessContent
          knowledgeBase={knowledgeBase}
          backHref={`/app/kb/${knowledgeBaseId}`}
          onCreateKey={() => setKeyDialogOpen(true)}
        />
      </div>

      <APIKeyDialog
        open={keyDialogOpen}
        onOpenChange={setKeyDialogOpen}
        presetKnowledgeBaseId={knowledgeBaseId}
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
    </div>
  )
}
