import { afterAll, describe, expect, it } from 'bun:test'

import {
  OPEN_CONVERSATION_EVENT,
  requestOpenConversation,
  type OpenConversationDetail,
} from './open-conversation'

const originalWindow = Object.getOwnPropertyDescriptor(globalThis, 'window')
const dispatched: CustomEvent<OpenConversationDetail>[] = []
Object.defineProperty(globalThis, 'window', {
  configurable: true,
  value: {
    dispatchEvent: (event: Event) => {
      dispatched.push(event as CustomEvent<OpenConversationDetail>)
      return true
    },
  },
})

afterAll(() => {
  if (originalWindow) Object.defineProperty(globalThis, 'window', originalWindow)
  else Reflect.deleteProperty(globalThis, 'window')
})

describe('requestOpenConversation', () => {
  it('broadcasts the conversation and team to the global message center', () => {
    const detail = { conversationId: 'conversation-1', teamId: 'team-1' }

    requestOpenConversation(detail)

    expect(dispatched).toHaveLength(1)
    expect(dispatched[0]).toBeInstanceOf(CustomEvent)
    expect(dispatched[0].type).toBe(OPEN_CONVERSATION_EVENT)
    expect(dispatched[0].detail).toEqual(detail)
  })

  it('keeps the event name stable for document-side callers', () => {
    expect(OPEN_CONVERSATION_EVENT).toBe('clouisle:open-im-conversation')
  })
})
