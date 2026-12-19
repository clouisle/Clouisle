import { afterEach, beforeEach, describe, expect, it, mock, spyOn } from 'bun:test'
import * as React from 'react'

import { OPEN_CONVERSATION_EVENT } from '@/lib/im/open-conversation'

// Dynamic import keeps module mocks registered before the hook module loads.
const { useOpenConversationRequest } = await import('./use-open-conversation')

let effectIndex = 0
let cleanups: (() => void)[] = []
let listener: ((event: Event) => void) | null = null
const addEventListener = mock((_type: string, handler: (event: Event) => void) => {
  listener = handler
})
const removeEventListener = mock(() => {})

beforeEach(() => {
  cleanups = []
  listener = null
  effectIndex = 0
  addEventListener.mockClear()
  removeEventListener.mockClear()
  Object.defineProperty(globalThis, 'window', {
    configurable: true,
    value: { addEventListener, removeEventListener },
  })

  spyOn(React, 'useEffect').mockImplementation((effect, dependencies) => {
    const index = effectIndex++
    const changed = !cleanups[index] || dependencies?.length !== 1
    if (changed) {
      cleanups[index]?.()
      cleanups[index] = effect() as () => void
    }
  })
})

afterEach(() => {
  for (const cleanup of cleanups.splice(0)) cleanup()
  mock.restore()
})

function render(onOpen: (conversationId: string) => void = () => {}) {
  effectIndex = 0
  // eslint-disable-next-line react-hooks/rules-of-hooks -- This harness drives stubbed React hooks directly.
  useOpenConversationRequest(onOpen)
}

function dispatch(detail: unknown) {
  listener?.(new CustomEvent(OPEN_CONVERSATION_EVENT, { detail }))
}

describe('useOpenConversationRequest', () => {
  it('forwards the requested conversation to the navigation callback', () => {
    const onOpen = mock(() => {})
    render(onOpen)

    dispatch({ conversationId: 'conversation-2' })

    expect(onOpen).toHaveBeenCalledWith('conversation-2')
    expect(onOpen).toHaveBeenCalledTimes(1)
  })

  it('ignores malformed requests', () => {
    const onOpen = mock(() => {})
    render(onOpen)

    dispatch({ conversationId: 'conversation-1' })
    dispatch({ teamId: 'team-1' })
    dispatch({ conversationId: '' })
    dispatch(null)

    expect(onOpen).toHaveBeenCalledWith('conversation-1')
    expect(onOpen).toHaveBeenCalledTimes(1)
  })

  it('forwards later requests in order', () => {
    const onOpen = mock(() => {})
    render(onOpen)

    dispatch({ conversationId: 'conversation-3' })
    dispatch({ conversationId: 'conversation-4' })

    expect(onOpen.mock.calls).toEqual([
      ['conversation-3'],
      ['conversation-4'],
    ])
    expect(onOpen).toHaveBeenCalledTimes(2)
  })

  it('unsubscribes on unmount', () => {
    render()
    dispatch({ conversationId: 'conversation-5' })

    for (const cleanup of cleanups.splice(0)) cleanup()
    expect(removeEventListener).toHaveBeenCalledWith(OPEN_CONVERSATION_EVENT, listener)
  })
})
