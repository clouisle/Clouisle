'use client'

import * as React from 'react'
import * as Y from 'yjs'
import { WebsocketProvider } from 'y-websocket'
import { BlockNoteEditor } from '@blocknote/core'
import { blocksToYDoc } from '@blocknote/core/yjs'

import { colslandApi, type ProjectDocument } from '@/lib/api'
import { ApiError } from '@/lib/api/client'
import {
  DOCUMENT_FRAGMENT,
  DOCUMENT_META_KEY,
  blocksFromDocument,
  documentSchema,
  unsupportedBlockTypes,
} from './document-schema'
import { resolveCollabUrl } from './collab-url'
import { colorForUser, usersFromAwareness, type CollabUser } from './presence'

const NOT_READY_CODE = 6716
const RETRY_INITIAL_MS = 500
const RETRY_MAX_MS = 5000

export type CollabConnectionStatus = 'connecting' | 'connected' | 'disconnected'
export type CollabError = 'unavailable' | 'failed' | 'unsupported' | null

export interface CollaborativeDocumentState {
  ydoc: Y.Doc | null
  provider: WebsocketProvider | null
  status: CollabConnectionStatus
  synced: boolean
  canEdit: boolean
  users: CollabUser[]
  title: string
  error: CollabError
  unsupportedBlocks: string[]
}

export interface CollaborativeDocumentInput {
  projectId: string
  documentId: string
  document: ProjectDocument | null
  currentUser: { id: string; username: string }
}

const INITIAL_STATE: CollaborativeDocumentState = {
  ydoc: null,
  provider: null,
  status: 'connecting',
  synced: false,
  canEdit: false,
  users: [],
  title: '',
  error: null,
  unsupportedBlocks: [],
}

class UnsupportedContentError extends Error {
  constructor(readonly types: string[]) {
    super(`Unsupported document blocks: ${types.join(', ')}`)
    this.name = 'UnsupportedContentError'
  }
}

function sameUsers(left: CollabUser[], right: CollabUser[]): boolean {
  if (left.length !== right.length) return false
  return left.every(
    (user, index) =>
      user.id === right[index].id &&
      user.name === right[index].name &&
      user.color === right[index].color,
  )
}

function abortError(): DOMException {
  return new DOMException('Aborted', 'AbortError')
}

function sleep(ms: number, signal: AbortSignal): Promise<void> {
  if (signal.aborted) return Promise.reject(abortError())
  const { promise, resolve, reject } = Promise.withResolvers<void>()
  const onAbort = () => {
    clearTimeout(timer)
    reject(abortError())
  }
  const timer = setTimeout(() => {
    signal.removeEventListener('abort', onAbort)
    resolve()
  }, ms)
  signal.addEventListener('abort', onAbort, { once: true })
  return promise
}

async function requestTicket(
  projectId: string,
  documentId: string,
  signal: AbortSignal,
) {
  let delay = RETRY_INITIAL_MS
  for (;;) {
    if (signal.aborted) throw abortError()
    try {
      return await colslandApi.createDocumentTicket(projectId, documentId)
    } catch (error) {
      if (error instanceof ApiError && error.code === NOT_READY_CODE) {
        const retryAfter = (error.data as { retry_after_ms?: number } | null)
          ?.retry_after_ms
        const wait = Math.min(
          RETRY_MAX_MS,
          Math.max(delay, typeof retryAfter === 'number' ? retryAfter : 0),
        )
        delay = Math.min(RETRY_MAX_MS, delay * 2)
        await sleep(wait, signal)
        continue
      }
      throw error
    }
  }
}

export function useCollaborativeDocument({
  projectId,
  documentId,
  document,
  currentUser,
}: CollaborativeDocumentInput): CollaborativeDocumentState & {
  setTitle: (value: string) => void
} {
  const [state, setState] =
    React.useState<CollaborativeDocumentState>(INITIAL_STATE)
  const ydocRef = React.useRef<Y.Doc | null>(null)

  React.useEffect(() => {
    if (!document || !currentUser.id) return
    const controller = new AbortController()
    let cancelled = false
    let claimedBootstrap = false
    let ydoc: Y.Doc | null = null
    let provider: WebsocketProvider | null = null
    let syncUsers: (() => void) | null = null

    const releaseClaim = () => {
      if (!claimedBootstrap) return
      claimedBootstrap = false
      void colslandApi
        .releaseDocumentTicket(projectId, documentId)
        .catch(() => undefined)
    }

    const start = async () => {
      try {
        const ticket = await requestTicket(
          projectId,
          documentId,
          controller.signal,
        )
        if (cancelled) return

        ydoc = new Y.Doc()
        const meta = ydoc.getMap<string>(DOCUMENT_META_KEY)
        if (ticket.bootstrap_required) {
          claimedBootstrap = true
          try {
            const unsupported = unsupportedBlockTypes(document.content)
            if (unsupported.length > 0) {
              throw new UnsupportedContentError(unsupported)
            }
            const seedEditor = BlockNoteEditor.create({
              schema: documentSchema,
            })
            const seed = blocksToYDoc(
              seedEditor,
              blocksFromDocument(document.content),
              DOCUMENT_FRAGMENT,
            )
            Y.applyUpdate(ydoc, Y.encodeStateAsUpdate(seed))
          } catch (error) {
            releaseClaim()
            throw error
          }
        }
        if (!meta.get('title') && document.title) {
          meta.set('title', document.title)
        }

        provider = new WebsocketProvider(resolveCollabUrl(), documentId, ydoc, {
          // The ticket travels as a subprotocol so it never lands in URL logs.
          protocols: [ticket.ticket],
        })
        // The provider owns the seed from here on; only a client that never
        // connected should hand the claim back explicitly.
        claimedBootstrap = false
        provider.awareness.setLocalStateField('user', {
          id: currentUser.id,
          name: currentUser.username,
          color: colorForUser(currentUser.id),
        })

        const activeProvider = provider
        syncUsers = () => {
          if (cancelled) return
          const next = usersFromAwareness(activeProvider.awareness.getStates())
          // BlockNote's cursor extension updates awareness while the editor is
          // rendering; the parent state update must not run inside that render.
          queueMicrotask(() => {
            if (cancelled) return
            setState(current =>
              sameUsers(current.users, next)
                ? current
                : { ...current, users: next },
            )
          })
        }
        provider.awareness.on('change', syncUsers)
        provider.on(
          'status',
          ({ status }: { status: CollabConnectionStatus }) => {
            if (!cancelled) {
              setState(current => ({ ...current, status }))
            }
          },
        )
        provider.on('sync', (isSynced: boolean) => {
          if (!cancelled) {
            setState(current => ({ ...current, synced: isSynced }))
          }
        })
        meta.observe(() => {
          if (!cancelled) {
            setState(current => ({
              ...current,
              title: meta.get('title') ?? '',
            }))
          }
        })

        if (cancelled) {
          provider.destroy()
          ydoc.destroy()
          return
        }

        ydocRef.current = ydoc
        setState({
          ydoc,
          provider,
          status: 'connecting',
          synced: false,
          canEdit: ticket.can_edit,
          users: usersFromAwareness(provider.awareness.getStates()),
          title: meta.get('title') || document.title,
          error: null,
          unsupportedBlocks: [],
        })
      } catch (error) {
        if (cancelled) return
        releaseClaim()
        if (error instanceof UnsupportedContentError) {
          setState({
            ...INITIAL_STATE,
            error: 'unsupported',
            unsupportedBlocks: error.types,
          })
          return
        }
        const unavailable = error instanceof ApiError && error.code === 404
        setState(current => ({
          ...current,
          error: unavailable ? 'unavailable' : 'failed',
        }))
      }
    }

    void start()

    return () => {
      cancelled = true
      controller.abort()
      releaseClaim()
      if (syncUsers) {
        provider?.awareness.off('change', syncUsers)
      }
      ydocRef.current = null
      provider?.destroy()
      ydoc?.destroy()
      // Drop the editor binding before a replacement document attaches.
      setState(INITIAL_STATE)
    }
  }, [projectId, documentId, document, currentUser.id, currentUser.username])

  const setTitle = React.useCallback((value: string) => {
    ydocRef.current?.getMap<string>(DOCUMENT_META_KEY).set('title', value)
  }, [])

  return { ...state, setTitle }
}
