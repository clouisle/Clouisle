import { expect, test } from 'bun:test'
import { normalizeParentOrigin } from './parent-origin'

test('normalizes http(s) origins and strips paths', () => {
  expect(normalizeParentOrigin('https://host.example')).toBe('https://host.example')
  expect(normalizeParentOrigin('https://host.example/some/path?x=1')).toBe('https://host.example')
  expect(normalizeParentOrigin('http://localhost:3000')).toBe('http://localhost:3000')
})

test('rejects missing, malformed, and non-http(s) values', () => {
  expect(normalizeParentOrigin(null)).toBe('')
  expect(normalizeParentOrigin('')).toBe('')
  expect(normalizeParentOrigin('not a url')).toBe('')
  expect(normalizeParentOrigin('javascript:alert(1)')).toBe('')
  expect(normalizeParentOrigin('file:///etc/passwd')).toBe('')
})
