import { afterAll, beforeAll, expect, mock, test } from 'bun:test'
import { GlobalRegistrator } from '@happy-dom/global-registrator'
import { act, renderHook, waitFor } from '@testing-library/react'
import { createElement, StrictMode, type ReactNode } from 'react'
import * as decoding from 'lib0/decoding'
import * as Y from 'yjs'
import { Awareness } from 'y-protocols/awareness'

import { colslandApi } from '@/lib/api'
import { ApiError } from '@/lib/api/client'
import { colorForUser, usersFromAwareness } from './presence'
import type { useCollaborativeDocument as UseCollaborativeDocument } from './use-collaborative-document'

// Mutate the real singleton instead of mocking `@/lib/api` and
// `@/lib/api/client`: module mocks leak into other test files in the same
// process and made unrelated imports of `api` disappear.
const originalColslandApi = {
  createDocumentTicket: colslandApi.createDocumentTicket,
  releaseDocumentTicket: colslandApi.releaseDocumentTicket,
  endDocumentEditSession: colslandApi.endDocumentEditSession,
}

const createDocumentTicket = mock(async () => ({
  ticket: 'ticket-1',
  room: 'room-1',
  can_edit: true,
  bootstrap_required: false,
  expires_in: 60,
}))
const releaseDocumentTicket = mock(async () => ({ document_id: 'doc-1' }))
const endDocumentEditSession = mock(async () => null)

const providers: FakeWebsocketProvider[] = []

/**
 * Minimal y-websocket provider: enough of the internals for
 * installLocalTransactionAttribution and an observable outbound frame log.
 */
class FakeWebsocketProvider {
  readonly sent: Uint8Array[] = []
  readonly awareness: Awareness
  readonly listeners = new Map<string, Set<(payload: unknown) => void>>()
  readonly ws: { readyState: number; send: (frame: Uint8Array) => void }
  readonly bcChannel = 'room-1'
  bcconnected = false
  wsconnected = true
  destroyed = false
  _updateHandler: (update: Uint8Array, origin: unknown) => void = () => undefined

  constructor(ydoc: Y.Doc) {
    this.awareness = new Awareness(ydoc)
    this.ws = {
      readyState: 1,
      send: frame => {
        this.sent.push(frame)
      },
    }
    providers.push(this)
  }

  on(event: string, handler: (payload: unknown) => void) {
    const handlers = this.listeners.get(event) ?? new Set()
    handlers.add(handler)
    this.listeners.set(event, handlers)
  }

  off(event: string, handler: (payload: unknown) => void) {
    this.listeners.get(event)?.delete(handler)
  }

  emit(event: string, payload: unknown) {
    for (const handler of this.listeners.get(event) ?? []) handler(payload)
  }

  emitStatus(status: 'connected' | 'disconnected') {
    this.wsconnected = status === 'connected'
    this.ws.readyState = status === 'connected' ? 1 : 3
    this.emit('status', { status })
  }

  destroy() {
    this.destroyed = true
    this.awareness.destroy()
  }
}

class MockWebsocketProvider extends FakeWebsocketProvider {
  constructor(_url: string, _room: string, ydoc: Y.Doc) {
    super(ydoc)
  }
}

mock.module('y-websocket', () => ({
  WebsocketProvider: MockWebsocketProvider,
}))

let useCollaborativeDocument: typeof UseCollaborativeDocument

beforeAll(async () => {
  if (!GlobalRegistrator.isRegistered) GlobalRegistrator.register({ url: 'http://localhost' })
  globalThis.IS_REACT_ACT_ENVIRONMENT = true
  colslandApi.createDocumentTicket =
    createDocumentTicket as unknown as typeof colslandApi.createDocumentTicket
  colslandApi.releaseDocumentTicket =
    releaseDocumentTicket as unknown as typeof colslandApi.releaseDocumentTicket
  colslandApi.endDocumentEditSession =
    endDocumentEditSession as unknown as typeof colslandApi.endDocumentEditSession
  // Runtime import is required here: the y-websocket mock above must be
  // installed before the hook resolves its provider dependency.
  ;({ useCollaborativeDocument } = await import('./use-collaborative-document'))
})

afterAll(async () => {
  colslandApi.createDocumentTicket = originalColslandApi.createDocumentTicket
  colslandApi.releaseDocumentTicket = originalColslandApi.releaseDocumentTicket
  colslandApi.endDocumentEditSession = originalColslandApi.endDocumentEditSession
  // Do not leak the y-websocket fake into other test files.
  mock.restore()
  if (GlobalRegistrator.isRegistered) await GlobalRegistrator.unregister()
})

interface DocumentFixture {
  id: string
  title: string
  content: Record<string, unknown>[]
}

const projectDocument: DocumentFixture = {
  id: 'doc-1',
  title: 'Draft',
  content: [],
}

interface HookProps {
  documentValue: DocumentFixture
  name: string
}

function mount(
  initialProps: HookProps = { documentValue: projectDocument, name: 'Ada' },
  wrapper?: ({ children }: { children: ReactNode }) => ReactNode,
) {
  return renderHook(
    ({ documentValue, name }: HookProps) =>
      useCollaborativeDocument({
        projectId: 'project-1',
        documentId: 'doc-1',
        document: documentValue as never,
        currentUser: { id: 'user-1', username: name },
      }),
    { initialProps, wrapper },
  )
}

function StrictModeWrapper({ children }: { children: ReactNode }) {
  return createElement(StrictMode, null, children)
}

function groupIdOf(frame: Uint8Array): string {
  const decoder = decoding.createDecoder(frame)
  expect(decoding.readVarUint(decoder)).toBe(0)
  expect(decoding.readVarUint(decoder)).toBe(4)
  const bytes = decoding.readUint8Array(decoder, 16)
  const hex = Array.from(bytes, value => value.toString(16).padStart(2, '0')).join('')
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
}

test('assigns a stable palette color per user id', () => {
  const first = colorForUser('user-1')
  expect(colorForUser('user-1')).toBe(first)
  expect(first).toMatch(/^#[0-9a-f]{6}$/i)
})

test('deduplicates awareness states and ignores malformed entries', () => {
  const states = new Map<number, Record<string, unknown>>([
    [1, { user: { id: 'u1', name: 'Ada', color: '#111111' } }],
    [2, { user: { id: 'u1', name: 'Ada', color: '#111111' } }],
    [3, { user: { id: 'u2', name: 'Lin' } }],
    [4, { user: { id: 'u3' } }],
    [5, { cursor: {} }],
    [6, { user: 'not-an-object' }],
  ])

  expect(usersFromAwareness(states)).toEqual([
    { id: 'u1', name: 'Ada', color: '#111111' },
    { id: 'u2', name: 'Lin', color: '#64748b' },
  ])
})

test('reports an explicit editor upgrade state for legacy-schema tickets', async () => {
  createDocumentTicket.mockImplementationOnce(async () => {
    throw new ApiError(4000, 'upgrade required', {
      reason: 'client_schema_upgrade_required',
    })
  })
  const providerCount = providers.length
  const mounted = mount()

  await waitFor(() => {
    expect(mounted.result.current.error).toBe('upgrade-required')
  })

  expect(mounted.result.current.ydoc).toBeNull()
  expect(providers).toHaveLength(providerCount)
  mounted.unmount()
})

test('enables mentions only when the ticket explicitly permits them', async () => {
  const disabled = mount()
  await waitFor(() => expect(disabled.result.current.ydoc).not.toBeNull())
  expect(disabled.result.current.mentionsEnabled).toBe(false)
  disabled.unmount()

  createDocumentTicket.mockImplementationOnce(async () => ({
    ticket: 'ticket-1',
    room: 'room-1',
    can_edit: true,
    bootstrap_required: false,
    mentions_enabled: true,
    expires_in: 60,
  }))
  const enabled = mount()
  await waitFor(() => expect(enabled.result.current.ydoc).not.toBeNull())
  expect(enabled.result.current.mentionsEnabled).toBe(true)
  enabled.unmount()
})

test('a reconnect keeps the edit session and leaving the page starts a new one', async () => {
  createDocumentTicket.mockClear()
  endDocumentEditSession.mockClear()
  const firstMountCount = providers.length
  const first = mount()
  await waitFor(() => expect(first.result.current.ydoc).not.toBeNull())
  const firstProvider = providers[firstMountCount]
  expect(firstProvider).toBeDefined()

  const ydoc = first.result.current.ydoc as Y.Doc
  act(() => {
    ydoc.getText('body').insert(0, 'a')
  })
  expect(firstProvider.sent).toHaveLength(1)
  const original = groupIdOf(firstProvider.sent[0])

  // A metadata refresh or a renamed user must not tear down the provider:
  // that would silently start a second session without leaving the page.
  const providerCount = providers.length
  first.rerender({
    documentValue: { ...projectDocument, title: 'Draft updated' },
    name: 'Ada Renamed',
  })
  expect(providers).toHaveLength(providerCount)
  expect(first.result.current.ydoc).toBe(ydoc)
  // Presence reflects the new display name without recreating the provider.
  expect(firstProvider.awareness.getLocalState()).toMatchObject({
    user: { id: 'user-1', name: 'Ada Renamed' },
  })

  // A normal transport disconnect/reconnect is not a session boundary.
  act(() => firstProvider.emitStatus('disconnected'))
  act(() => firstProvider.emitStatus('connected'))
  act(() => {
    ydoc.getText('body').insert(1, 'b')
  })
  expect(firstProvider.sent.map(groupIdOf)).toEqual([original, original, original])
  // Socket state changes are not page leaves and must not end the session.
  expect(endDocumentEditSession).not.toHaveBeenCalled()

  // A real page leave records the explicit end with a keepalive request.
  act(() => {
    window.dispatchEvent(new Event('pagehide'))
  })
  expect(endDocumentEditSession).toHaveBeenLastCalledWith(
    'project-1',
    'doc-1',
    original,
  )

  // Unmounting is leaving the document too; the call is idempotent.
  endDocumentEditSession.mockClear()
  first.unmount()
  expect(firstProvider.destroyed).toBe(true)
  expect(endDocumentEditSession).toHaveBeenLastCalledWith(
    'project-1',
    'doc-1',
    original,
  )

  const secondMountCount = providers.length
  const second = mount()
  await waitFor(() => expect(second.result.current.ydoc).not.toBeNull())
  const secondProvider = providers[secondMountCount]
  act(() => {
    ;(second.result.current.ydoc as Y.Doc).getText('body').insert(0, 'c')
  })
  expect(secondProvider.sent).toHaveLength(1)
  // Reopening the document is a new page visit and must not extend the
  // previous user's session.
  const secondGroup = groupIdOf(secondProvider.sent[0])
  expect(secondGroup).not.toBe(original)
  endDocumentEditSession.mockClear()
  second.unmount()
  expect(endDocumentEditSession).toHaveBeenLastCalledWith(
    'project-1',
    'doc-1',
    secondGroup,
  )
})

test('an explicit version boundary ends the old group immediately', async () => {
  endDocumentEditSession.mockClear()
  const providerCount = providers.length
  const mounted = mount()
  await waitFor(() => expect(mounted.result.current.ydoc).not.toBeNull())
  const provider = providers[providerCount]
  const ydoc = mounted.result.current.ydoc as Y.Doc

  act(() => {
    ydoc.getText('body').insert(0, 'before boundary')
  })
  const firstGroup = groupIdOf(provider.sent[0])

  act(() => {
    mounted.result.current.endLocalTransactionGroup()
  })
  expect(endDocumentEditSession).toHaveBeenLastCalledWith(
    'project-1',
    'doc-1',
    firstGroup,
  )

  act(() => {
    ydoc.getText('body').insert(0, 'after boundary')
  })
  const secondGroup = groupIdOf(provider.sent[provider.sent.length - 1])
  expect(secondGroup).not.toBe(firstGroup)

  endDocumentEditSession.mockClear()
  mounted.unmount()
  // Page leave only ends the group that is still open.
  expect(endDocumentEditSession).toHaveBeenLastCalledWith(
    'project-1',
    'doc-1',
    secondGroup,
  )
})

test('StrictMode double-mount does not end the discarded session', async () => {
  endDocumentEditSession.mockClear()
  const mounted = mount(
    { documentValue: projectDocument, name: 'Ada' },
    StrictModeWrapper,
  )
  await waitFor(() => expect(mounted.result.current.ydoc).not.toBeNull())
  // React discards the first effect pass before the async ticket resolves, so
  // there is no group to end and the visible session stays open.
  expect(endDocumentEditSession).not.toHaveBeenCalled()

  endDocumentEditSession.mockClear()
  mounted.unmount()
  expect(endDocumentEditSession).toHaveBeenCalledTimes(1)
})
