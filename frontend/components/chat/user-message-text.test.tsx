import { afterEach, expect, mock, test } from 'bun:test'
import { Window } from 'happy-dom'
import React, { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { UserMessageText } from './user-message-text'

mock.module('@/lib/i18n', () => ({ useTranslations: () => (key: string) => key }))

const dom = new Window()
Object.assign(globalThis, {
  window: dom,
  document: dom.document,
  IS_REACT_ACT_ENVIRONMENT: true,
})

const originalObserver = globalThis.ResizeObserver
const text = '长消息'.repeat(100)
let root: Root | undefined

afterEach(() => {
  if (root) act(() => root?.unmount())
  root = undefined
  document.body.replaceChildren()
  globalThis.ResizeObserver = originalObserver
})

test('fades only overflowing previews and restores the complete text on expansion', () => {
  let resize = () => {}
  globalThis.ResizeObserver = class implements ResizeObserver {
    constructor(callback: ResizeObserverCallback) {
      resize = () => callback([], this)
    }
    observe() {}
    unobserve() {}
    disconnect() {}
  }

  const container = document.body.appendChild(document.createElement('div'))
  root = createRoot(container)
  act(() => root?.render(<UserMessageText text={text} />))
  const viewport = container.querySelector<HTMLDivElement>('[id]')!
  const content = viewport.firstElementChild!

  expect(container.querySelector('button')).toBeNull()
  expect(viewport.classList.contains('scroll-fade-y')).toBe(false)

  Object.defineProperty(viewport, 'clientHeight', { value: 120 })
  Object.defineProperty(content, 'offsetHeight', { value: 300, configurable: true })
  act(() => resize())
  const button = container.querySelector('button')!
  const icon = button.querySelector('svg')!
  expect(button.textContent).toBe('')
  expect(button.getAttribute('aria-label')).toBe('expandUserMessage')
  expect(icon.classList.contains('rotate-90')).toBe(true)
  expect(button.getAttribute('aria-controls')).toBe(viewport.id)
  expect(button.getAttribute('aria-expanded')).toBe('false')
  expect(viewport.classList.contains('scroll-fade-y')).toBe(true)
  expect(viewport.classList.contains('max-h-[6lh]')).toBe(true)

  act(() => button.click())
  expect(button.getAttribute('aria-label')).toBe('collapseUserMessage')
  expect(icon.classList.contains('-rotate-90')).toBe(true)
  expect(button.getAttribute('aria-expanded')).toBe('true')
  expect(viewport.classList.contains('scroll-fade-y')).toBe(false)
  expect(viewport.classList.contains('max-h-[6lh]')).toBe(false)
  expect(content.textContent).toBe(text)

  act(() => button.click())
  expect(button.getAttribute('aria-expanded')).toBe('false')
  expect(viewport.classList.contains('scroll-fade-y')).toBe(true)

  Object.defineProperty(content, 'offsetHeight', { value: 120 })
  act(() => resize())
  expect(container.querySelector('button')).toBeNull()
  expect(viewport.classList.contains('scroll-fade-y')).toBe(false)
})
