import { afterEach, describe, expect, mock, test } from 'bun:test'
import React from 'react'
import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

mock.module('@/components/auth-guard', () => ({
  AuthGuard: ({ children }: { children?: React.ReactNode }) =>
    React.createElement('div', { 'data-testid': 'auth-guard' }, children),
}))

mock.module('@/contexts/team-context', () => ({
  TeamProvider: ({ children }: { children?: React.ReactNode }) =>
    React.createElement('div', { 'data-testid': 'team-provider' }, children),
}))

mock.module('@/app/colsland/_components/workspace-context', () => ({
  WorkspaceProvider: ({
    projectId,
    children,
  }: {
    projectId: string
    children?: React.ReactNode
  }) =>
    React.createElement(
      'div',
      { 'data-testid': 'workspace-provider', 'data-project-id': projectId },
      children,
    ),
}))

mock.module('@/app/colsland/_components/workspace-frame', () => ({
  WorkspaceFrame: ({ children }: { children?: React.ReactNode }) =>
    React.createElement('main', { 'data-testid': 'workspace-frame' }, children),
}))

// Static import cannot work: Bun's mock.module registrations above must run first.
const { default: ProjectWorkspaceLayout, viewport } = await import('./layout')

let renderer: ReactTestRenderer | undefined

afterEach(() => {
  if (renderer) act(() => renderer!.unmount())
  renderer = undefined
})

describe('ProjectWorkspaceLayout', () => {
  test('exposes the workspace viewport settings', () => {
    expect(viewport).toEqual({
      width: 'device-width',
      initialScale: 1,
      interactiveWidget: 'resizes-content',
    })
  })

  test('wraps the page in auth, team, workspace and frame providers', async () => {
    const element = await ProjectWorkspaceLayout({
      children: React.createElement('span', null, 'workspace body'),
      params: Promise.resolve({ projectId: 'project-42' }),
    })
    await act(async () => {
      renderer = create(element)
    })

    const provider = document.querySelector('[data-testid="workspace-provider"]')
    expect(provider?.getAttribute('data-project-id')).toBe('project-42')
    expect(document.querySelector('[data-testid="auth-guard"]')).not.toBeNull()
    expect(document.querySelector('[data-testid="team-provider"]')).not.toBeNull()
    expect(document.querySelector('[data-testid="workspace-frame"]')).not.toBeNull()
    expect(document.body.textContent).toContain('workspace body')
  })
})
