import { afterEach, describe, expect, test } from 'bun:test'

import { resolveCollabUrl } from './collab-url'

const original = process.env.NEXT_PUBLIC_COLLAB_URL
const originalWindow = globalThis.window

afterEach(() => {
  if (original === undefined) {
    delete process.env.NEXT_PUBLIC_COLLAB_URL
  } else {
    process.env.NEXT_PUBLIC_COLLAB_URL = original
  }
  if (originalWindow === undefined) {
    Reflect.deleteProperty(globalThis, 'window')
  } else {
    Object.assign(globalThis, { window: originalWindow })
  }
})

describe('collaboration endpoint resolution', () => {
  test('uses the configured URL and strips trailing slashes', () => {
    process.env.NEXT_PUBLIC_COLLAB_URL = 'wss://collab.example.com/collab//'
    expect(resolveCollabUrl()).toBe('wss://collab.example.com/collab')
  })

  test('defaults to the current origin with a websocket scheme', () => {
    delete process.env.NEXT_PUBLIC_COLLAB_URL
    Reflect.deleteProperty(globalThis, 'window')
    expect(resolveCollabUrl()).toBe('')

    Object.assign(globalThis, {
      window: { location: { protocol: 'https:', host: 'app.example.com' } },
    })
    expect(resolveCollabUrl()).toBe('wss://app.example.com/api/v1/colsland/collab')

    Object.assign(globalThis, {
      window: { location: { protocol: 'http:', host: 'localhost:3000' } },
    })
    expect(resolveCollabUrl()).toBe('ws://localhost:3000/api/v1/colsland/collab')
  })
})
