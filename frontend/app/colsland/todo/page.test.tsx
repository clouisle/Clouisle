import { afterEach, describe, expect, mock, test } from 'bun:test'
import React from 'react'
import { act, create } from '@/test-utils/rtl-renderer'
import type { ReactTestRenderer } from '../../../test-utils/rtl-renderer'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

mock.module('@/components/auth-guard', () => ({
  AuthGuard: ({ children }: { children?: React.ReactNode }) =>
    React.createElement('div', { 'data-testid': 'auth-guard' }, children),
}))
mock.module('@/contexts/team-context', () => ({
  TeamProvider: ({ children }: { children?: React.ReactNode }) =>
    React.createElement('div', { 'data-testid': 'team-provider' }, children),
}))
mock.module('./_components/todo-workspace', () => ({
  TodoWorkspace: () =>
    React.createElement('div', { 'data-testid': 'todo-workspace' }, 'todo workspace'),
}))

// Static import cannot work: Bun's mock.module registrations above must run first.
const { default: ColslandTodoPage } = await import('./page')

let renderer: ReactTestRenderer | undefined

afterEach(() => {
  if (renderer) act(() => renderer!.unmount())
  renderer = undefined
})

describe('ColslandTodoPage', () => {
  test('wraps the todo workspace in auth and team providers', () => {
    act(() => {
      renderer = create(React.createElement(ColslandTodoPage))
    })

    expect(document.querySelector('[data-testid="auth-guard"]')).not.toBeNull()
    expect(document.querySelector('[data-testid="team-provider"]')).not.toBeNull()
    expect(document.querySelector('[data-testid="todo-workspace"]')?.textContent).toBe('todo workspace')
  })

  test('renders the loading fallback shell', () => {
    const page = ColslandTodoPage()
    const fallback = page.props.fallback as React.ReactElement
    act(() => {
      renderer = create(fallback)
    })

    expect(document.querySelector('main')).not.toBeNull()
    expect(document.querySelectorAll('.animate-pulse').length).toBe(4)
  })
})
