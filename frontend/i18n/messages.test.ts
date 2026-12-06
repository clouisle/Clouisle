import { afterEach, expect, test } from 'bun:test'

import { isLocale, resolveInitialLocale } from './messages'

const originalDocument = globalThis.document
const originalNavigator = globalThis.navigator

function setDocument(cookie: string) {
  Object.defineProperty(globalThis, 'document', { configurable: true, value: { cookie } })
}

function setNavigatorLanguage(language: string) {
  Object.defineProperty(globalThis, 'navigator', { configurable: true, value: { language } })
}

afterEach(() => {
  Object.defineProperty(globalThis, 'document', { configurable: true, value: originalDocument })
  Object.defineProperty(globalThis, 'navigator', { configurable: true, value: originalNavigator })
})

test('detects supported locale codes', () => {
  expect(isLocale('en')).toBe(true)
  expect(isLocale('zh')).toBe(true)
  expect(isLocale('fr')).toBe(false)
  expect(isLocale(null)).toBe(false)
})

test('prefers a supported locale cookie', () => {
  setDocument('theme=dark; locale=zh')
  setNavigatorLanguage('en-US')
  expect(resolveInitialLocale()).toBe('zh')
})

test('falls back to the browser language and then English', () => {
  setDocument('theme=dark')
  setNavigatorLanguage('zh-CN')
  expect(resolveInitialLocale()).toBe('zh')

  setNavigatorLanguage('fr-FR')
  expect(resolveInitialLocale()).toBe('en')
})
