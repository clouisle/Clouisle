import { afterEach, beforeEach, describe, expect, it, mock, spyOn } from 'bun:test'
import * as React from 'react'

import { OPEN_CONVERSATION_EVENT } from '@/lib/im/open-conversation'

const setCurrentTeam = mock(() => {})
const teamContext = {
  currentTeam: { id: 'team-1', name: 'Team One' },
  teams: [
    { id: 'team-1', name: 'Team One' },
    { id: 'team-2', name: 'Team Two' },
  ],
  setCurrentTeam,
}
mock.module('@/contexts/team-context', () => ({
  useTeam: () => teamContext,
}))

// Dynamic import is required: mock.module must be registered before the hook
// module binds `@/contexts/team-context`.
const { useOpenConversationRequest } = await import('./use-open-conversation')

let state: string | null = null
let effectIndex = 0
let cleanups: (() => void)[] = []
let listener: ((event: Event) => void) | null = null
const addEventListener = mock((_type: string, handler: (event: Event) => void) => {
  listener = handler
})
const removeEventListener = mock(() => {})

beforeEach(() => {
  state = null
  cleanups = []
  listener = null
  effectIndex = 0
  setCurrentTeam.mockClear()
  addEventListener.mockClear()
  removeEventListener.mockClear()
  teamContext.currentTeam = { id: 'team-1', name: 'Team One' }
  Object.defineProperty(globalThis, 'window', {
    configurable: true,
    value: { addEventListener, removeEventListener },
  })

  spyOn(React, 'useState').mockImplementation(<T,>(initial: T) => {
    if (state === null) state = initial as unknown as string | null
    return [
      state as T,
      (value: T | ((previous: T) => T)) => {
        state = (typeof value === 'function'
          ? (value as (previous: T) => T)(state as unknown as T)
          : value) as unknown as string | null
      },
    ]
  })
  spyOn(React, 'useCallback').mockImplementation(<T,>(callback: T) => callback)
  spyOn(React, 'useEffect').mockImplementation((effect, dependencies) => {
    const index = effectIndex++
    const changed = !cleanups[index] || dependencies?.length !== 4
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

function render(onOpen: () => void = () => {}) {
  effectIndex = 0
  // eslint-disable-next-line react-hooks/rules-of-hooks -- This harness drives stubbed React hooks directly.
  return useOpenConversationRequest(onOpen)
}

function dispatch(detail: unknown) {
  listener?.(new CustomEvent(OPEN_CONVERSATION_EVENT, { detail }))
}

describe('useOpenConversationRequest', () => {
  it('switches team, records the conversation and opens the message center', () => {
    const onOpen = mock(() => {})
    render(onOpen)

    dispatch({ conversationId: 'conversation-2', teamId: 'team-2' })

    expect(setCurrentTeam).toHaveBeenCalledWith(teamContext.teams[1])
    expect(render(onOpen).pendingConversationId).toBe('conversation-2')
    expect(onOpen).toHaveBeenCalledTimes(1)
  })

  it('keeps the current team and ignores malformed requests', () => {
    const onOpen = mock(() => {})
    render(onOpen)

    dispatch({ conversationId: 'conversation-1', teamId: 'team-1' })
    dispatch({ teamId: 'team-1' })
    dispatch({ conversationId: 'conversation-3' })
    dispatch(null)

    expect(setCurrentTeam).not.toHaveBeenCalled()
    expect(render(onOpen).pendingConversationId).toBe('conversation-1')
    expect(onOpen).toHaveBeenCalledTimes(1)
  })

  it('opens a conversation from an unknown or missing team', () => {
    const onOpen = mock(() => {})
    render(onOpen)

    dispatch({ conversationId: 'conversation-4', teamId: 'team-missing' })

    expect(setCurrentTeam).not.toHaveBeenCalled()
    expect(render(onOpen).pendingConversationId).toBe('conversation-4')
    expect(onOpen).toHaveBeenCalledTimes(1)
  })

  it('clears the pending conversation and unsubscribes on unmount', () => {
    const request = render()
    dispatch({ conversationId: 'conversation-5', teamId: 'team-1' })
    expect(render().pendingConversationId).toBe('conversation-5')

    request.clearPendingConversation()
    expect(render().pendingConversationId).toBeNull()

    for (const cleanup of cleanups.splice(0)) cleanup()
    expect(removeEventListener).toHaveBeenCalledWith(OPEN_CONVERSATION_EVENT, listener)
  })
})
