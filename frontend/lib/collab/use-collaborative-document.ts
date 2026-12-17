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
import { installLocalTransactionAttribution, type LocalTransactionAttribution } from './local-transaction'
import {
  installMentionDelivery,
  type DeliverMention,
  type MentionDelivery,
} from './mention'
import { colorForUser, usersFromAwareness, type CollabUser } from './presence'

const NOT_READY_CODE = 6716
const RETRY_INITIAL_MS = 500
const RETRY_MAX_MS = 5000

export type CollabConnectionStatus = 'connecting' | 'connected' | 'disconnected'
export type CollabError = 'unavailable' | 'failed' | 'unsupported' | 'upgrade-required' | null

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
      return await colslandApi.createDocumentTicket(projectId, documentId, {
        mention_schema: true,
        agent_task_schema: true,
        math_schema: true,
      })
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
  /** End the current edit session, e.g. right before naming or restoring a version. */
  endLocalTransactionGroup: () => void
  /**
   * Deliver one user-selected mention through the isolated mention-intent
   * frame. Resolves only on a durable server ACK, never on a reconnect or an
   * ordinary Yjs sync step.
   */
  deliverMention: DeliverMention
  mentionBarrier: (mentionId: string) => Promise<boolean>
  /**
   * Send one isolated agentTask delta through the fenced-intent protocol.
   * Resolves with the server-committed update only after it is durable.
   */
} {
  const [state, setState] =
    React.useState<CollaborativeDocumentState>(INITIAL_STATE)
  const ydocRef = React.useRef<Y.Doc | null>(null)
  const localTransactionsRef = React.useRef<LocalTransactionAttribution | null>(null)
  const mentionDeliveryRef = React.useRef<MentionDelivery | null>(null)
  // The page's edit session must survive a metadata refresh or a display-name
  // update. Only an actual document change may tear down the provider.
  const documentRef = React.useRef(document)
  documentRef.current = document
  const displayNameRef = React.useRef(currentUser.username)
  displayNameRef.current = currentUser.username
  const canEditRef = React.useRef(state.canEdit)
  canEditRef.current = state.canEdit
  const documentKey = document?.id

  React.useEffect(() => {
    const activeDocument = documentRef.current
    if (!activeDocument || activeDocument.id !== documentId || !currentUser.id) return
    const controller = new AbortController()
    let cancelled = false
    let claimedBootstrap = false
    let ydoc: Y.Doc | null = null
    let provider: WebsocketProvider | null = null
    let syncUsers: (() => void) | null = null
    let localTransactions: LocalTransactionAttribution | null = null
    let mentionDelivery: MentionDelivery | null = null
    let onPageHide: (() => void) | null = null
    // Only an editable session owns a group that the end endpoint accepts.
    let sessionCanEdit = false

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

        sessionCanEdit = ticket.can_edit
        ydoc = new Y.Doc()
        const meta = ydoc.getMap<string>(DOCUMENT_META_KEY)
        if (ticket.bootstrap_required) {
          claimedBootstrap = true
          try {
            const unsupported = unsupportedBlockTypes(activeDocument.content)
            if (unsupported.length > 0) {
              throw new UnsupportedContentError(unsupported)
            }
            const seedEditor = BlockNoteEditor.create({
              schema: documentSchema,
            })
            const seed = blocksToYDoc(
              seedEditor,
              blocksFromDocument(activeDocument.content),
              DOCUMENT_FRAGMENT,
            )
            Y.applyUpdate(ydoc, Y.encodeStateAsUpdate(seed))
          } catch (error) {
            releaseClaim()
            throw error
          }
        }
        if (!meta.get('title') && activeDocument.title) {
          // Seed metadata from a separate Y.Doc. Writing it on `ydoc` before
          // the provider exists would ship this client's id in SYNC_STEP2 as
          // "seen, unowned", permanently preventing later local transactions
          // from being attributed to this user.
          const metaSeed = new Y.Doc()
          try {
            metaSeed.getMap<string>(DOCUMENT_META_KEY).set('title', activeDocument.title)
            Y.applyUpdate(ydoc, Y.encodeStateAsUpdate(metaSeed))
          } finally {
            metaSeed.destroy()
          }
        }

        provider = new WebsocketProvider(resolveCollabUrl(), documentId, ydoc, {
          // The ticket travels as a subprotocol so it never lands in URL logs.
          protocols: [ticket.ticket],
        })
        // Only explicit local transactions can be attributed to this user;
        // synced/merged payloads stay unknown in document history.
        localTransactions = installLocalTransactionAttribution(provider, ydoc)
        localTransactionsRef.current = localTransactions
        const activeTransactions = localTransactions
        // Mention intents reuse this page's edit session and share its
        // reconnect/retry lifetime, but have their own explicit ACK.
        mentionDelivery = installMentionDelivery(
          provider,
          () => activeTransactions.getGroupId(),
        )
        mentionDeliveryRef.current = mentionDelivery
        // A real page leave is the only lifecycle event that ends the session
        // on the server. Socket status, visibility and tab switches are not.
        const pageHideHandler = () => {
          if (!sessionCanEdit) return
          void colslandApi.endDocumentEditSession(
            projectId,
            documentId,
            activeTransactions.getGroupId(),
          )
        }
        onPageHide = pageHideHandler
        window.addEventListener('pagehide', pageHideHandler)
        // The provider owns the seed from here on; only a client that never
        // connected should hand the claim back explicitly.
        claimedBootstrap = false
        provider.awareness.setLocalStateField('user', {
          id: currentUser.id,
          name: displayNameRef.current,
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
          title: meta.get('title') || activeDocument.title,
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
        const upgradeRequired =
          error instanceof ApiError &&
          (error.data as { reason?: string } | null)?.reason ===
            'client_schema_upgrade_required'
        setState(current => ({
          ...current,
          error: unavailable
            ? 'unavailable'
            : upgradeRequired
              ? 'upgrade-required'
              : 'failed',
        }))
      }
    }

    void start()

    return () => {
      cancelled = true
      controller.abort()
      releaseClaim()
      if (onPageHide) window.removeEventListener('pagehide', onPageHide)
      if (syncUsers) {
        provider?.awareness.off('change', syncUsers)
      }
      ydocRef.current = null
      localTransactionsRef.current = null
      mentionDeliveryRef.current = null
      // Leaving the document destroys this page's edit session. Only a real
      // provider (not a StrictMode cleanup before the async ticket resolved)
      // has a group to end; a viewer never owns one.
      if (sessionCanEdit && localTransactions) {
        void colslandApi.endDocumentEditSession(
          projectId,
          documentId,
          localTransactions.getGroupId(),
        )
      }
      // Connected updates were sent immediately; a later page visit opens a
      // fresh group.
      // Handlers wrap each other in install order; dispose in reverse so each
      // restores the handler it originally wrapped.
      mentionDelivery?.dispose()
      localTransactions?.dispose()
      provider?.destroy()
      ydoc?.destroy()
      // Drop the editor binding before a replacement document attaches.
      setState(INITIAL_STATE)
    }
  }, [projectId, documentId, documentKey, currentUser.id])

  // A display-name change must refresh presence without tearing down the
  // provider (which would split the page's edit session).
  React.useEffect(() => {
    const provider = state.provider
    if (!provider) return
    provider.awareness.setLocalStateField('user', {
      id: currentUser.id,
      name: currentUser.username,
      color: colorForUser(currentUser.id),
    })
  }, [state.provider, currentUser.id, currentUser.username])

  const setTitle = React.useCallback((value: string) => {
    ydocRef.current?.getMap<string>(DOCUMENT_META_KEY).set('title', value)
  }, [])

  const endLocalTransactionGroup = React.useCallback(() => {
    const attribution = localTransactionsRef.current
    if (!attribution) return
    const previousGroup = attribution.getGroupId()
    attribution.endGroup()
    // Naming or restoring is an explicit session boundary, so the server can
    // record the old group's end now instead of waiting for page leave.
    if (canEditRef.current) {
      void colslandApi.endDocumentEditSession(projectId, documentId, previousGroup)
    }
  }, [projectId, documentId])

  const deliverMention = React.useCallback<DeliverMention>(
    input => {
      const delivery = mentionDeliveryRef.current
      if (!delivery) {
        return Promise.resolve({ status: 'unavailable' as const })
      }
      return delivery.deliver(input)
    },
    [],
  )

  const mentionBarrier = React.useCallback(
    (mentionId: string) => mentionDeliveryRef.current?.barrier(mentionId) ?? Promise.resolve(false),
    [],
  )

  return {
    ...state,
    setTitle,
    endLocalTransactionGroup,
    deliverMention,
    mentionBarrier,
  }
}
