import { afterEach, describe, expect, mock, test } from 'bun:test'
import React from 'react'
import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

mock.module('@/lib/i18n', () => ({
  useTranslations: (namespace: string) => (key: string) => `${namespace}.${key}`,
}))

const { ColslandContentLoading, ColslandWorkspaceLoading } = await import(
  './route-loading'
)

const renderers: ReactTestRenderer[] = []

function render(element: React.ReactElement) {
  let renderer!: ReactTestRenderer
  act(() => {
    renderer = create(element)
  })
  renderers.push(renderer)
  return renderer
}

afterEach(() => {
  for (const renderer of renderers.splice(0)) act(() => renderer.unmount())
  document.body.replaceChildren()
})

describe('Colsland route loading', () => {
  test('renders the file skeleton for asset routes', () => {
    render(<ColslandContentLoading pathname="/projects/p1/files/a1" />)

    expect(document.querySelectorAll('[data-slot="skeleton"]').length).toBe(1)
  })

  test('renders the document skeleton for document routes', () => {
    render(<ColslandContentLoading pathname="/projects/p1/documents/d1" />)

    expect(document.body.textContent).toContain(
      'platform.colslandWorkspace.openingDocument',
    )
    expect(document.querySelectorAll('[data-slot="skeleton"]').length).toBe(6)
  })

  test('renders the index skeleton for other workspace routes', () => {
    render(<ColslandContentLoading pathname="/projects/p1" />)

    expect(document.querySelectorAll('[data-slot="skeleton"]').length).toBe(2)
    expect(document.querySelector('main')).toBeNull()
  })

  test('renders the workspace shell for file routes', () => {
    render(<ColslandWorkspaceLoading pathname="/projects/p1/files/a1" />)

    const main = document.querySelector('main')
    expect(main?.getAttribute('aria-busy')).toBe('true')
    expect(document.querySelector('.h-full.min-h-0')).not.toBeNull()
    expect(document.querySelectorAll('[data-slot="skeleton"]').length).toBe(24)
  })

  test('renders the workspace shell for document routes', () => {
    render(<ColslandWorkspaceLoading pathname="/projects/p1/documents/d1" />)

    expect(
      document.querySelector('main > div > div > div')?.className,
    ).toBe('w-full')
    expect(document.body.textContent).toContain(
      'platform.colslandWorkspace.openingDocument',
    )
  })

  test('renders the workspace shell for index routes', () => {
    render(<ColslandWorkspaceLoading pathname="/projects/p1" />)

    expect(
      document.querySelector('main > div > div > div')?.className,
    ).toContain('mx-auto')
    expect(document.body.textContent).not.toContain('openingDocument')
    expect(document.querySelectorAll('[data-slot="skeleton"]').length).toBe(25)
  })

  test('falls back to the current window pathname', () => {
    const bootstrap = render(<div />)
    act(() => bootstrap.unmount())
    renderers.splice(renderers.indexOf(bootstrap), 1)

    window.history.replaceState({}, '', '/projects/p1/documents/d1')
    render(<ColslandWorkspaceLoading />)

    expect(document.body.textContent).toContain(
      'platform.colslandWorkspace.openingDocument',
    )
  })
})
