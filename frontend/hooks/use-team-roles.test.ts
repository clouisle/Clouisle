import { afterEach, beforeEach, describe, expect, it, mock, spyOn } from 'bun:test'
import * as React from 'react'

import type { TeamMember } from '@/lib/api'

const getTeam = mock(async (...args: [teamId: string]) => ({ members: [] as TeamMember[], teamId: args[0] }))
mock.module('@/lib/api', () => ({
  teamsApi: { getTeam },
}))

// Dynamic import is required: mock.module must be registered before the hook
// module binds its `@/lib/api` import.
const { useTeamRoles } = await import('./use-team-roles')

let states: unknown[] = []
let stateIndex = 0
let effectIndex = 0
let cleanups: (() => void)[] = []
let dependencies: (readonly unknown[] | undefined)[] = []

beforeEach(() => {
  states = []
  cleanups = []
  dependencies = []
  getTeam.mockReset()
  getTeam.mockImplementation(async () => ({ members: [] as TeamMember[] }))
  Object.assign(globalThis, { window: globalThis })

  spyOn(React, 'useState').mockImplementation(<T,>(initial: T) => {
    const index = stateIndex++
    if (!(index in states)) states[index] = initial
    return [
      states[index] as T,
      (value: T | ((previous: T) => T)) => {
        states[index] = typeof value === 'function'
          ? (value as (previous: T) => T)(states[index] as T)
          : value
      },
    ]
  })
  spyOn(React, 'useEffect').mockImplementation((effect, nextDependencies) => {
    const index = effectIndex++
    const changed = !dependencies[index]
      || nextDependencies?.some((value, position) => !Object.is(value, dependencies[index]?.[position]))
    if (changed) {
      cleanups[index]?.()
      cleanups[index] = effect() as () => void
      dependencies[index] = nextDependencies
    }
  })
})

afterEach(() => {
  for (const cleanup of cleanups.splice(0)) cleanup?.()
  mock.restore()
})

function render(teamId?: string) {
  stateIndex = 0
  effectIndex = 0
  // eslint-disable-next-line react-hooks/rules-of-hooks -- This harness drives stubbed React hooks directly.
  return useTeamRoles(teamId)
}

const flush = async () => {
  for (let index = 0; index < 6; index += 1) await Promise.resolve()
}

describe('useTeamRoles', () => {
  it('does not fetch without a team and leaves an empty role map', () => {
    const roles = render()

    expect(getTeam).not.toHaveBeenCalled()
    expect(roles.size).toBe(0)
  })

  it('maps member user ids to team roles', async () => {
    getTeam.mockResolvedValueOnce({
      members: [
        { user_id: 'user-1', role: 'owner' },
        { user_id: 'user-2', role: 'member' },
      ],
    } as never)

    expect(render('team-a').size).toBe(0)
    await flush()

    expect(getTeam).toHaveBeenCalledWith('team-a')
    expect(Object.fromEntries(render('team-a'))).toEqual({
      'user-1': 'owner',
      'user-2': 'member',
    })
  })

  it('retries a failed team after switching away, reusing successful results', async () => {
    getTeam.mockRejectedValueOnce(new Error('offline'))
    render('team-b')
    await flush()
    expect(render('team-b').size).toBe(0)
    expect(getTeam).toHaveBeenCalledTimes(1)

    getTeam.mockResolvedValue({ members: [{ user_id: 'user-3', role: 'admin' }] } as never)
    render('team-e')
    await flush()
    render('team-b')
    await flush()
    expect(Object.fromEntries(render('team-b'))).toEqual({ 'user-3': 'admin' })
    expect(getTeam).toHaveBeenCalledTimes(3)

    render('team-e')
    await flush()
    render('team-b')
    await flush()
    expect(getTeam).toHaveBeenCalledTimes(3)
  })

  it('ignores a response that resolves after the team changed', async () => {
    const first = Promise.withResolvers<never>()
    getTeam
      .mockImplementationOnce(() => first.promise)
      .mockResolvedValueOnce({ members: [{ user_id: 'user-9', role: 'member' }] } as never)

    render('team-x')
    await flush()
    render('team-y')
    await flush()
    first.reject(new Error('late failure'))
    await flush()

    expect(Object.fromEntries(render('team-y'))).toEqual({ 'user-9': 'member' })
  })
})
