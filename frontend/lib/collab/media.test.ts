import { afterAll, beforeAll, describe, expect, test } from 'bun:test'
import { GlobalRegistrator } from '@happy-dom/global-registrator'

import {
  absoluteMediaUrl,
  collectExternalMediaUrls,
  isAllowedMediaUrl,
} from './media'

beforeAll(() => {
  if (!GlobalRegistrator.isRegistered) {
    GlobalRegistrator.register({ url: 'http://localhost' })
  }
})
afterAll(async () => {
  if (GlobalRegistrator.isRegistered) await GlobalRegistrator.unregister()
})

describe('media URL policy', () => {
  test('resolves relative media against a cross-origin API base', () => {
    expect(
      absoluteMediaUrl(
        '/api/v1/upload/files/projects/2026/11/a.mp4',
        'http://localhost:8000/api/v1',
      ),
    ).toBe('http://localhost:8000/api/v1/upload/files/projects/2026/11/a.mp4')
    expect(
      absoluteMediaUrl(
        '/api/v1/upload/files/projects/2026/11/a.mp4',
        '/api/v1',
      ),
    ).toBe('/api/v1/upload/files/projects/2026/11/a.mp4')
  })

  test('accepts same-origin protected media URLs', () => {
    expect(
      isAllowedMediaUrl('/api/v1/upload/files/projects/2026/11/a.png'),
    ).toBe(true)
    expect(
      isAllowedMediaUrl(
        'http://localhost/api/v1/upload/files/projects/2026/11/a.png?sig=x',
      ),
    ).toBe(true)
  })

  test('rejects external, cross-origin and unrelated paths', () => {
    expect(isAllowedMediaUrl('https://example.com/a.png')).toBe(false)
    expect(isAllowedMediaUrl('http://other/api/v1/upload/files/x')).toBe(false)
    expect(isAllowedMediaUrl('/uploads/a.png')).toBe(false)
    expect(isAllowedMediaUrl('')).toBe(false)
  })
})

describe('external media collection', () => {
  test('reports external URLs nested in media blocks', () => {
    expect(
      collectExternalMediaUrls([
        { type: 'paragraph' },
        {
          type: 'image',
          props: { url: 'https://example.com/a.png' },
        },
        {
          type: 'toggleListItem',
          children: [
            {
              type: 'video',
              props: { url: 'https://cdn.example.com/b.mp4' },
            },
          ],
        },
        {
          type: 'image',
          props: { url: '/api/v1/upload/files/projects/2026/11/c.png' },
        },
      ]),
    ).toEqual(['https://example.com/a.png', 'https://cdn.example.com/b.mp4'])
  })
})
