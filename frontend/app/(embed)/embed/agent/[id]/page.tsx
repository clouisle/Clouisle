'use client'

import * as React from 'react'
import { useSearchParams, useParams } from '@/lib/navigation'
import { createEmbedChatAdapter } from '@/lib/chat/embed-chat-adapter'
import { normalizeParentOrigin } from '@/lib/embed/parent-origin'
import { setAuthenticatedAssetToken } from '@/components/chat/authenticated-asset'
import { FullPageLoader } from '@/components/full-page-loader'
import PublicChatPage from '@/app/(chat)/chat/[id]/page'
import { Suspense } from 'react'

function EmbedAgentContent() {
  const params = useParams()
  const searchParams = useSearchParams()
  const agentId = params.id as string
  const token = searchParams.get('token') || ''
  const parentOrigin = normalizeParentOrigin(searchParams.get('parentOrigin'))
  const mode = (searchParams.get('mode') || 'fullscreen') as 'fullscreen' | 'bubble'

  const [apiKey, setApiKey] = React.useState(token)

  React.useEffect(() => {
    const handler = (event: MessageEvent) => {
      // Only accept token handoff from the declared parent origin.
      if (event.source !== window.parent || !parentOrigin || event.origin !== parentOrigin) return
      if (event.data?.type === 'clouisle:token' && event.data?.token) {
        setApiKey(event.data.token)
      }
    }
    window.addEventListener('message', handler)
    // Notify parent that the iframe is ready to receive a token
    window.parent.postMessage({ type: 'clouisle:ready' }, parentOrigin || '*')
    return () => window.removeEventListener('message', handler)
  }, [parentOrigin])

  React.useEffect(() => {
    setAuthenticatedAssetToken(apiKey || null)
    return () => setAuthenticatedAssetToken(null)
  }, [apiKey])


  const adapter = React.useMemo(
    () => (apiKey ? createEmbedChatAdapter(agentId, apiKey) : null),
    [agentId, apiKey],
  )

  const handleConversationChange = React.useCallback((conversationId: string) => {
    window.parent.postMessage({ type: 'clouisle:conversation', conversationId }, parentOrigin || '*')
  }, [parentOrigin])

  const handleClose = React.useCallback(() => {
    window.parent.postMessage({ type: 'clouisle:close' }, parentOrigin || '*')
  }, [parentOrigin])

  if (!adapter) {
    return <FullPageLoader className="h-full" />
  }

  return (
    <PublicChatPage
      agentId={agentId}
      adapter={adapter}
      embedMode
      mode={mode}
      onConversationChange={handleConversationChange}
      onClose={handleClose}
    />
  )
}

export default function EmbedAgentPage() {
  return (
    <Suspense fallback={<FullPageLoader className="h-full" />}>
      <EmbedAgentContent />
    </Suspense>
  )
}
