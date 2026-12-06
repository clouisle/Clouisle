import { afterAll, beforeAll, describe, expect, jest, test } from 'bun:test'
import { GlobalRegistrator } from '@happy-dom/global-registrator'
import { BlockNoteEditor } from '@blocknote/core'
import * as decoding from 'lib0/decoding'
import { documentSchema } from './document-schema'
import * as encoding from 'lib0/encoding'
import * as Y from 'yjs'
import type { WebsocketProvider } from 'y-websocket'

import { uuidToBytes } from './local-transaction'
import {
  MENTION_ACK_SUBTYPE,
  MENTION_INTENT_SUBTYPE,
  MENTION_LABEL_MAX_LENGTH,
  beginMentionPreview,
  canOpenMentionAfter,
  encodeMentionIntent,
  getMentionState,
  installMentionDelivery,
  mentionInlineSpec,
  parseMentionAck,
  setMentionLabels,
  setMentionState,
  type MentionDeliveryResult,
} from './mention'

const OPERATION_ID = '11111111-1111-4111-8111-111111111111'
const GROUP_ID = '22222222-2222-4222-8222-222222222222'
const MENTION_ID = '33333333-3333-4333-8333-333333333333'
const RECIPIENT_ID = '44444444-4444-4444-8444-444444444444'

type Handler = (
  encoder: encoding.Encoder,
  decoder: decoding.Decoder,
  provider: WebsocketProvider,
  emitSynced: boolean,
  messageType: number,
) => void

function fakeProvider(connected = true) {
  const sent: Uint8Array[] = []
  const listeners = new Map<string, (payload: unknown) => void>()
  let defaultCalls = 0
  const socket = {
    readyState: connected ? 1 : 3,
    send: (payload: Uint8Array) => sent.push(payload),
  }
  const defaultHandler: Handler = () => {
    defaultCalls += 1
  }
  const internal = {
    wsconnected: connected,
    ws: socket,
    messageHandlers: [defaultHandler] as Handler[],
    on: (event: string, handler: (payload: unknown) => void) => {
      listeners.set(event, handler)
    },
    off: (event: string) => {
      listeners.delete(event)
    },
  }
  return {
    provider: internal as unknown as WebsocketProvider,
    sent,
    setConnected: (value: boolean) => {
      internal.wsconnected = value
      socket.readyState = value ? 1 : 3
    },
    emit: (event: string, payload: unknown) => listeners.get(event)?.(payload),
    defaultCalls: () => defaultCalls,
    defaultHandler,
  }
}

function uuidAt(frame: Uint8Array, offset: number): string {
  const hex = Array.from(frame.slice(offset, offset + 16), value =>
    value.toString(16).padStart(2, '0'),
  ).join('')
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
}

function ackFrame(
  operationId: string,
  payload: { update: Uint8Array } | { errorCode: number },
): Uint8Array {
  const encoder = encoding.createEncoder()
  encoding.writeVarUint(encoder, 0)
  encoding.writeVarUint(encoder, MENTION_ACK_SUBTYPE)
  encoding.writeUint8Array(encoder, uuidToBytes(operationId))
  if ('update' in payload) {
    encoding.writeUint8(encoder, 1)
    encoding.writeVarUint8Array(encoder, payload.update)
  } else {
    encoding.writeUint8(encoder, 0)
    encoding.writeUint8(encoder, payload.errorCode)
  }
  return new Uint8Array(encoding.toUint8Array(encoder))
}

function dispatch(provider: WebsocketProvider, frame: Uint8Array): void {
  const decoder = decoding.createDecoder(frame)
  expect(decoding.readVarUint(decoder)).toBe(0)
  const encoder = encoding.createEncoder()
  provider.messageHandlers[0](encoder, decoder, provider, true, 0)
}

describe('mention intent framing', () => {
  test('writes the exact application header and one update', () => {
    const update = new Uint8Array([9, 8, 7])
    const frame = encodeMentionIntent({
      operationId: OPERATION_ID,
      operationGroupId: GROUP_ID,
      mentionId: MENTION_ID,
      recipientId: RECIPIENT_ID,
      update,
    })

    expect(frame[0]).toBe(0)
    expect(frame[1]).toBe(MENTION_INTENT_SUBTYPE)
    expect(uuidAt(frame, 2)).toBe(OPERATION_ID)
    expect(uuidAt(frame, 18)).toBe(GROUP_ID)
    expect(uuidAt(frame, 34)).toBe(MENTION_ID)
    expect(uuidAt(frame, 50)).toBe(RECIPIENT_ID)

    const decoder = decoding.createDecoder(frame)
    expect(decoding.readVarUint(decoder)).toBe(0)
    expect(decoding.readVarUint(decoder)).toBe(MENTION_INTENT_SUBTYPE)
    expect(decoding.readUint8Array(decoder, 16)).toHaveLength(16)
    expect(decoding.readUint8Array(decoder, 16)).toHaveLength(16)
    expect(decoding.readUint8Array(decoder, 16)).toHaveLength(16)
    expect(decoding.readUint8Array(decoder, 16)).toHaveLength(16)
    expect(Array.from(decoding.readVarUint8Array(decoder))).toEqual([9, 8, 7])
  })

  test('wraps a real Yjs update verbatim', () => {
    const update = new Uint8Array([1, 2, 3, 200, 255])
    const frame = encodeMentionIntent({
      operationId: OPERATION_ID,
      operationGroupId: GROUP_ID,
      mentionId: MENTION_ID,
      recipientId: RECIPIENT_ID,
      update,
    })
    const decoder = decoding.createDecoder(frame)
    decoding.readVarUint(decoder)
    decoding.readVarUint(decoder)
    decoding.readUint8Array(decoder, 64)
    expect(Array.from(decoding.readVarUint8Array(decoder))).toEqual([1, 2, 3, 200, 255])
  })
})

describe('mention ACK decoding', () => {
  test('decodes a durable acceptance with the committed update', () => {
    const update = new Uint8Array([4, 5, 6])
    const ack = parseMentionAck(ackFrame(OPERATION_ID, { update }))
    expect(ack).not.toBeNull()
    expect(ack?.accepted).toBe(true)
    if (ack?.accepted) {
      expect(ack.operationId).toBe(OPERATION_ID)
      expect(Array.from(ack.update)).toEqual([4, 5, 6])
    }
  })

  test('decodes a permanent rejection with its error byte', () => {
    const ack = parseMentionAck(ackFrame(OPERATION_ID, { errorCode: 2 }))
    expect(ack).toEqual({
      operationId: OPERATION_ID,
      accepted: false,
      errorCode: 2,
    })
  })

  test('ignores ACK frames with an unknown status byte', () => {
    const encoder = encoding.createEncoder()
    encoding.writeVarUint(encoder, 0)
    encoding.writeVarUint(encoder, MENTION_ACK_SUBTYPE)
    encoding.writeUint8Array(encoder, uuidToBytes(OPERATION_ID))
    encoding.writeUint8(encoder, 9)
    encoding.writeUint8(encoder, 0)
    expect(parseMentionAck(new Uint8Array(encoding.toUint8Array(encoder)))).toBeNull()
  })

  test('ignores frames that are not mention ACKs', () => {
    expect(parseMentionAck(new Uint8Array([]))).toBeNull()
    expect(parseMentionAck(new Uint8Array([0, 5, 1, 2, 3]))).toBeNull()
    const truncated = new Uint8Array([0, MENTION_ACK_SUBTYPE])
    expect(parseMentionAck(truncated)).toBeNull()
  })
})

describe('mention trigger boundary', () => {
  test('opens after CJK text, spaces and punctuation', () => {
    for (const previous of ['', ' ', '，', '：', '。', '你', '好', '用户']) {
      expect(canOpenMentionAfter(previous)).toBe(true)
    }
  })

  test('stays closed inside an ASCII email-like token', () => {
    for (const previous of ['a', 'Z', '9', '.', '_', '%', '+', '-']) {
      expect(canOpenMentionAfter(previous)).toBe(false)
    }
  })
})

describe('mention delivery', () => {
  test('waits for the matching durability barrier acknowledgement', async () => {
    const fake = fakeProvider()
    const delivery = installMentionDelivery(fake.provider, () => GROUP_ID)
    const result = delivery.barrier(MENTION_ID)
    expect(Array.from(fake.sent[0].slice(0, 2))).toEqual([0, 7])
    expect(uuidAt(fake.sent[0], 2)).toBe(MENTION_ID)
    const encoder = encoding.createEncoder()
    encoding.writeVarUint(encoder, 0)
    encoding.writeVarUint(encoder, 8)
    encoding.writeUint8Array(encoder, uuidToBytes(MENTION_ID))
    encoding.writeUint8(encoder, 1)
    dispatch(fake.provider, encoding.toUint8Array(encoder))
    expect(await result).toBe(true)
    delivery.dispose()
  })

  test('sends one frame and resolves only after an accepted ACK', async () => {
    const fake = fakeProvider()
    const delivery = installMentionDelivery(fake.provider, () => GROUP_ID)
    const update = new Uint8Array([1, 2, 3])

    const result = delivery.deliver({
      mentionId: MENTION_ID,
      recipientId: RECIPIENT_ID,
      update,
    })

    expect(fake.sent).toHaveLength(1)
    const operationId = uuidAt(fake.sent[0], 2)
    expect(uuidAt(fake.sent[0], 18)).toBe(GROUP_ID)
    expect(uuidAt(fake.sent[0], 34)).toBe(MENTION_ID)
    expect(uuidAt(fake.sent[0], 50)).toBe(RECIPIENT_ID)

    dispatch(fake.provider, ackFrame(operationId, { update: new Uint8Array([7]) }))
    const settled: MentionDeliveryResult = await result
    expect(settled.status).toBe('accepted')
    if (settled.status === 'accepted') {
      expect(Array.from(settled.update)).toEqual([7])
    }
    expect(fake.defaultCalls()).toBe(0)
    delivery.dispose()
  })

  test('rejection is reported as not delivered', async () => {
    const fake = fakeProvider()
    const delivery = installMentionDelivery(fake.provider, () => GROUP_ID)
    const result = delivery.deliver({
      mentionId: MENTION_ID,
      recipientId: RECIPIENT_ID,
      update: new Uint8Array([1]),
    })
    const operationId = uuidAt(fake.sent[0], 2)
    dispatch(fake.provider, ackFrame(operationId, { errorCode: 1 }))
    expect(await result).toEqual({
      status: 'rejected',
      code: 1,
    })
    delivery.dispose()
  })

  test('retries the exact same ids after reconnect and never treats sync as success', async () => {
    const fake = fakeProvider()
    const delivery = installMentionDelivery(fake.provider, () => GROUP_ID)
    const result = delivery.deliver({
      mentionId: MENTION_ID,
      recipientId: RECIPIENT_ID,
      update: new Uint8Array([1]),
    })
    const first = fake.sent[0].slice()

    // A Yjs sync completion says nothing about the mention event.
    fake.emit('sync', true)
    expect(fake.sent).toHaveLength(1)

    fake.setConnected(false)
    fake.emit('status', { status: 'disconnected' })
    fake.setConnected(true)
    fake.emit('status', { status: 'connected' })
    expect(fake.sent).toHaveLength(2)
    expect(fake.sent[1]).toEqual(first)

    const operationId = uuidAt(first, 2)
    dispatch(fake.provider, ackFrame(operationId, { update: new Uint8Array([1]) }))
    expect((await result).status).toBe('accepted')
    delivery.dispose()
  })

  test('resends while still connected when the ACK is lost', async () => {
    jest.useFakeTimers()
    try {
      const fake = fakeProvider()
      const delivery = installMentionDelivery(fake.provider, () => GROUP_ID, 20)
      const result = delivery.deliver({
        mentionId: MENTION_ID,
        recipientId: RECIPIENT_ID,
        update: new Uint8Array([1]),
      })
      const first = fake.sent[0].slice()

      jest.advanceTimersByTime(70)
      expect(fake.sent.length).toBeGreaterThanOrEqual(2)
      expect(fake.sent[1]).toEqual(first)

      const operationId = uuidAt(first, 2)
      dispatch(fake.provider, ackFrame(operationId, { update: new Uint8Array([1]) }))
      expect((await result).status).toBe('accepted')
      const settledCount = fake.sent.length
      jest.advanceTimersByTime(60)
      expect(fake.sent.length).toBe(settledCount)
      delivery.dispose()
    } finally {
      jest.useRealTimers()
    }
  })

  test('disconnect leaves the delivery pending instead of reporting success', async () => {
    const fake = fakeProvider()
    const delivery = installMentionDelivery(fake.provider, () => GROUP_ID)
    const result = delivery.deliver({
      mentionId: MENTION_ID,
      recipientId: RECIPIENT_ID,
      update: new Uint8Array([1]),
    })
    fake.setConnected(false)
    fake.emit('status', { status: 'disconnected' })

    let settled = false
    void result.then(() => {
      settled = true
    })
    await Promise.resolve()
    expect(settled).toBe(false)
    delivery.dispose()
    expect(await result).toEqual({ status: 'unavailable' })
  })

  test('survives a malformed ACK frame without disturbing the message loop', () => {
    const fake = fakeProvider()
    const delivery = installMentionDelivery(fake.provider, () => GROUP_ID)
    const frame = new Uint8Array([0, MENTION_ACK_SUBTYPE, 1])
    dispatch(fake.provider, frame)
    expect(fake.defaultCalls()).toBe(0)
    delivery.dispose()
    expect(fake.provider.messageHandlers[0]).toBe(fake.defaultHandler)
  })

  test('a provider without the message pipeline cannot report success', async () => {
    const provider = {
      messageHandlers: undefined,
      on: () => undefined,
      off: () => undefined,
    } as unknown as WebsocketProvider
    const delivery = installMentionDelivery(provider, () => GROUP_ID)
    expect(
      await delivery.deliver({
        mentionId: MENTION_ID,
        recipientId: RECIPIENT_ID,
        update: new Uint8Array([1]),
      }),
    ).toEqual({ status: 'unavailable' })
    expect(await delivery.barrier(MENTION_ID)).toBe(false)
    delivery.dispose()
  })

  test('a barrier rejects a second wait for the same mention', () => {
    const fake = fakeProvider()
    const delivery = installMentionDelivery(fake.provider, () => GROUP_ID)
    const first = delivery.barrier(MENTION_ID)
    const second = delivery.barrier(MENTION_ID)
    expect(second).resolves.toBe(false)
    delivery.dispose()
    expect(first).resolves.toBe(false)
  })

  test('a durability barrier times out without a server acknowledgement', async () => {
    jest.useFakeTimers()
    try {
      const fake = fakeProvider()
      const delivery = installMentionDelivery(fake.provider, () => GROUP_ID)
      const result = delivery.barrier(MENTION_ID)
      jest.advanceTimersByTime(3000)
      expect(await result).toBe(false)
      delivery.dispose()
    } finally {
      jest.useRealTimers()
    }
  })

  test('dispose resolves pending deliveries as unavailable and restores the handler', async () => {
    const fake = fakeProvider()
    const delivery = installMentionDelivery(fake.provider, () => GROUP_ID)
    const result = delivery.deliver({
      mentionId: MENTION_ID,
      recipientId: RECIPIENT_ID,
      update: new Uint8Array([1]),
    })
    delivery.dispose()
    expect(await result).toEqual({ status: 'unavailable' })
    expect(fake.provider.messageHandlers[0]).toBe(fake.defaultHandler)

    expect(
      await delivery.deliver({
        mentionId: MENTION_ID,
        recipientId: RECIPIENT_ID,
        update: new Uint8Array([1]),
      }),
    ).toEqual({ status: 'unavailable' })
  })
})


describe('mention node state and rendering', () => {
  beforeAll(() => {
    if (!GlobalRegistrator.isRegistered) {
      GlobalRegistrator.register({ url: 'http://localhost' })
    }
  })
  afterAll(async () => {
    if (GlobalRegistrator.isRegistered) await GlobalRegistrator.unregister()
  })

  const props = { mentionId: MENTION_ID, userId: RECIPIENT_ID, label: 'Ada' }

  function renderMention(contentProps = props) {
    const editor = BlockNoteEditor.create({ schema: documentSchema })
    const implementation = mentionInlineSpec.implementation
    const render = implementation.render as unknown as (
      inlineContent: { type: string; props: typeof props },
      editor: unknown,
      implementation: { pmSchema: unknown },
    ) => { dom: HTMLElement; destroy: () => void }
    return render({ type: 'mention', props: contentProps }, editor, {
      pmSchema: editor.pmSchema,
    })
  }

  test('tracks pending and default delivery states', () => {
    expect(getMentionState('unknown-mention')).toBe('delivered')
    setMentionState(MENTION_ID, 'pending')
    expect(getMentionState(MENTION_ID)).toBe('pending')
    setMentionState(MENTION_ID, 'delivered')
    expect(getMentionState(MENTION_ID)).toBe('delivered')
  })

  test('renders a localized pending badge and updates it from delivery events', () => {
    setMentionLabels({ pending: 'Awaiting confirmation' })
    setMentionState(MENTION_ID, 'pending')
    const rendered = renderMention()
    const dom = rendered.dom

    expect(dom.textContent).toContain('A@Ada')
    expect(dom.querySelector('.colsland-mention-label')?.textContent).toBe('@Ada')
    expect(dom.dataset.mentionState).toBe('pending')
    expect(dom.querySelector('.colsland-mention-status')?.textContent).toBe(
      'Awaiting confirmation',
    )
    expect(dom.getAttribute('aria-label')).toBe('@Ada Awaiting confirmation')
    expect(dom.querySelector('.colsland-mention-chip-avatar')?.textContent).toBe('A')

    // A second pending update replaces the existing badge instead of stacking.
    setMentionState(MENTION_ID, 'pending')
    expect(dom.querySelectorAll('.colsland-mention-status')).toHaveLength(1)

    setMentionState(MENTION_ID, 'rejected')
    expect(dom.dataset.mentionState).toBe('rejected')
    expect(dom.querySelector('.colsland-mention-status')).toBeNull()
    expect(dom.hasAttribute('aria-label')).toBe(false)

    setMentionState(MENTION_ID, 'pending')
    expect(dom.querySelector('.colsland-mention-status')).not.toBeNull()

    rendered.destroy()
    setMentionState(MENTION_ID, 'delivered')
    expect(dom.dataset.mentionState).toBe('pending')
    setMentionState(MENTION_ID, 'delivered')
  })

  test('falls back to the user id for an empty label', () => {
    setMentionState(MENTION_ID, 'delivered')
    const rendered = renderMention({ ...props, label: '   ' })
    expect(rendered.dom.querySelector('.colsland-mention-label')?.textContent).toBe(
      `@${RECIPIENT_ID}`,
    )
    expect(rendered.dom.querySelector('.colsland-mention-chip-avatar')?.textContent).toBe(
      RECIPIENT_ID[0].toUpperCase(),
    )
    rendered.destroy()
  })

  test('external HTML contains no delivery state or avatar chrome', () => {
    const implementation = mentionInlineSpec.implementation
    const toExternalHTML = implementation.toExternalHTML as unknown as (
      inlineContent: { type: string; props: typeof props },
    ) => { dom: HTMLElement }
    const dom = toExternalHTML({ type: 'mention', props }).dom
    expect(dom.textContent).toBe('@Ada')
    expect(dom.querySelector('.colsland-mention-status')).toBeNull()
    expect(dom.querySelector('.colsland-mention-chip-avatar')).toBeNull()
  })

  test('inserts an isolated mention into a forked document and rolls it back', () => {
    const mainDoc = new Y.Doc()
    const mainFragment = mainDoc.getXmlFragment('document-store')
    const fakeDoc = {
      descendants: (visit: (node: { type: { name: string }; attrs: object }, pos: number) => boolean) => {
        visit({ type: { name: 'paragraph' }, attrs: {} }, 0)
        visit({ type: { name: 'mention' }, attrs: { mentionId: MENTION_ID } }, 4)
      },
      nodeAt: () => ({ nodeSize: 2 }),
    }
    const view = {
      state: {
        doc: fakeDoc,
        'y-sync$': { doc: mainDoc, type: mainFragment },
        tr: {
          delete: () => ({ scrollIntoView: () => ({}) }),
        },
      } as Record<string, unknown>,
      dispatch: () => undefined,
    }
    let forkDoc: Y.Doc | null = null
    const fork = {
      fork: () => {
        forkDoc = new Y.Doc()
        view.state['y-sync$'] = {
          doc: forkDoc,
          type: forkDoc.getXmlFragment('document-store'),
        }
      },
      merge: ({ keepChanges }: { keepChanges: boolean }) => {
        if (keepChanges && forkDoc) {
          Y.applyUpdate(mainDoc, Y.encodeStateAsUpdate(forkDoc, Y.encodeStateVector(mainDoc)))
        }
        view.state['y-sync$'] = { doc: mainDoc, type: mainFragment }
      },
    }
    const inserted: unknown[][] = []
    const editor = {
      prosemirrorView: view,
      getExtension: (name: string) => {
        if (name === 'collaboration') return { fragment: mainFragment }
        if (name === 'yForkDoc') return fork
        return undefined
      },
      insertInlineContent: (content: unknown[]) => {
        inserted.push(content)
        forkDoc?.getXmlFragment('document-store').insert(0, [new Y.XmlText('@Ada')])
      },
    }

    const preview = beginMentionPreview(editor as never, {
      ...props,
      label: 'x'.repeat(MENTION_LABEL_MAX_LENGTH + 20),
    })
    expect(preview).not.toBeNull()
    expect(inserted).toHaveLength(1)
    const insertedProps = (inserted[0][0] as { props: { label: string } }).props
    expect(insertedProps.label).toHaveLength(MENTION_LABEL_MAX_LENGTH)
    expect(preview?.update.length).toBeGreaterThan(0)

    preview?.rollback()
  })

  test('returns null when the editor has no collaboration fragment', () => {
    const editor = {
      prosemirrorView: null,
      getExtension: () => undefined,
      insertInlineContent: () => undefined,
    }
    expect(
      beginMentionPreview(editor as never, { ...props, label: 'Ada' }),
    ).toBeNull()
  })
})
