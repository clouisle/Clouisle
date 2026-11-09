import { afterEach, describe, expect, test } from 'bun:test'

import { resolveCollabUrl } from './collab-url'

const original = process.env.NEXT_PUBLIC_COLLAB_URL

afterEach(() => {
  if (original === undefined) {
    delete process.env.NEXT_PUBLIC_COLLAB_URL
  } else {
    process.env.NEXT_PUBLIC_COLLAB_URL = original
  }
})

describe('collaboration endpoint resolution', () => {
  test('uses the configured URL and strips trailing slashes', () => {
    process.env.NEXT_PUBLIC_COLLAB_URL = 'wss://collab.example.com/collab//'
    expect(resolveCollabUrl()).toBe('wss://collab.example.com/collab')
  })

  test('defaults to the API prefix with a websocket scheme', () => {
    delete process.env.NEXT_PUBLIC_COLLAB_URL
    const url = resolveCollabUrl()
    expect(url).toMatch(/^wss?:\/\//)
    expect(url.endsWith('/api/v1/colsland/collab')).toBe(true)
  })
})
