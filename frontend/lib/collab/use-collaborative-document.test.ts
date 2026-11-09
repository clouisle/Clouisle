import { describe, expect, test } from 'bun:test'

import { colorForUser, usersFromAwareness } from './presence'

describe('collaboration presence helpers', () => {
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
})
