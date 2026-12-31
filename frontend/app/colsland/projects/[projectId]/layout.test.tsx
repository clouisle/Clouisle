import { afterEach, describe, expect, mock, test } from 'bun:test'
import React from 'react'
import { createMemoryRouter, RouterProvider } from 'react-router-dom'
import { act, create } from '@/test-utils/rtl-renderer'
import type { ReactTestRenderer } from '../../../../test-utils/rtl-renderer'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

let projectId = 'project-42'

mock.module('@/lib/navigation', () => ({
  useParams: () => ({ projectId }),
}))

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
const { default: ProjectWorkspaceLayout } = await import('./layout')

let renderer: ReactTestRenderer | undefined

async function renderLayout() {
  const router = createMemoryRouter(
    [
      {
        element: <ProjectWorkspaceLayout />,
        children: [
          {
            path: '/colsland/projects/:projectId',
            element: <span>workspace body</span>,
          },
        ],
      },
    ],
    { initialEntries: [`/colsland/projects/${projectId}`] },
  )
  await act(async () => {
    renderer = create(<RouterProvider router={router} />)
  })
}

afterEach(() => {
  if (renderer) act(() => renderer!.unmount())
  renderer = undefined
  projectId = 'project-42'
})

describe('ProjectWorkspaceLayout', () => {
  test('wraps the matched page in auth, team, workspace and frame providers', async () => {
    await renderLayout()

    const provider = document.querySelector('[data-testid="workspace-provider"]')
    expect(provider?.getAttribute('data-project-id')).toBe('project-42')
    expect(document.querySelector('[data-testid="auth-guard"]')).not.toBeNull()
    expect(document.querySelector('[data-testid="team-provider"]')).not.toBeNull()
    expect(document.querySelector('[data-testid="workspace-frame"]')).not.toBeNull()
    expect(document.body.textContent).toContain('workspace body')
  })

  test('takes the project id from the matched route', async () => {
    projectId = 'project-99'
    await renderLayout()

    const provider = document.querySelector('[data-testid="workspace-provider"]')
    expect(provider?.getAttribute('data-project-id')).toBe('project-99')
  })
})
