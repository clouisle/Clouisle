import { afterEach, beforeEach, describe, expect, mock, test } from 'bun:test'
import React from 'react'

import { act, create } from '@/test-utils/rtl-renderer'
import type { ReactTestRenderer } from '../../../test-utils/rtl-renderer'
import type { ProjectDetail } from '../../../lib/api'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

mock.module('@/lib/i18n', () => ({
  useTranslations: () => (key: string) => key,
}))
mock.module('@/lib/link', () => ({
  default: ({
    href,
    children,
    ...props
  }: {
    href: string
    children?: React.ReactNode
  }) => React.createElement('a', { href, ...props }, children),
}))
mock.module('@/components/ui/avatar', () => ({
  Avatar: ({ children, className }: { children?: React.ReactNode; className?: string }) =>
    React.createElement('span', { 'data-avatar': 'true', className }, children),
  AvatarImage: ({ src, alt, className }: { src?: string; alt?: string; className?: string }) =>
    React.createElement('img', { src, alt, className }),
  AvatarFallback: ({ children }: { children?: React.ReactNode }) =>
    React.createElement('span', { 'data-avatar-fallback': 'true' }, children),
}))
mock.module('@/components/ui/button', () => ({
  Button: ({ children, ...props }: { children?: React.ReactNode }) => {
    delete props.variant
    delete props.size
    return React.createElement('button', props, children)
  },
  buttonVariants: () => '',
}))
mock.module('@/components/ui/sidebar', () => ({
  useSidebar: () => sidebar,
  SidebarHeader: ({ children }: { children?: React.ReactNode }) =>
    React.createElement('div', null, children),
  SidebarContent: ({ children }: { children?: React.ReactNode }) =>
    React.createElement('div', null, children),
}))
mock.module('@/components/ui/tooltip', () => ({
  Tooltip: ({ children }: { children?: React.ReactNode }) =>
    React.createElement('span', null, children),
  TooltipTrigger: ({ render }: { render?: React.ReactNode }) => render ?? null,
  TooltipContent: () => null,
}))
mock.module('@/components/im/message-center-launcher', () => ({
  MessageCenterLauncher: ({ variant }: { variant?: string }) =>
    React.createElement('button', {
      'data-testid': 'message-center-launcher',
      'data-variant': variant,
      'aria-label': 'messages',
    }),
}))
mock.module('./project-settings-sheet', () => ({
  ProjectSettingsSheet: ({ open }: { open: boolean }) =>
    open ? React.createElement('div', { 'data-settings-open': 'true' }, 'settings') : null,
}))

const toggleSidebar = mock(() => {})
const sidebar = { toggleSidebar, isMobile: false, setOpenMobile: mock(() => {}) }

interface WorkspaceState {
  project: ProjectDetail | null
  loading: boolean
  canManage: boolean
}

let workspace: WorkspaceState

mock.module('./workspace-context', () => ({
  useWorkspace: () => workspace,
}))

// The UI primitives must be mocked before this component module and its imports load.
const { ProjectInfoPanel } = await import('./project-info-panel')

let renderer: ReactTestRenderer | undefined

function project(overrides: Partial<ProjectDetail> = {}): ProjectDetail {
  return {
    id: 'project-1',
    team: { id: 'team-1', name: 'Platform' },
    name: 'Apollo',
    description: null,
    icon: null,
    my_role: 'owner',
    member_count: 4,
    agent_count: 2,
    document_count: 7,
    asset_count: 3,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-02T00:00:00Z',
    can_manage_trash: true,
    members: [],
    agents: [],
    ...overrides,
  }
}

function setWorkspace(overrides: Partial<WorkspaceState> = {}) {
  workspace = {
    project: project(),
    loading: false,
    canManage: true,
    ...overrides,
  }
}

async function mount() {
  await act(async () => {
    renderer = create(<ProjectInfoPanel />)
  })
}

afterEach(() => {
  if (renderer) act(() => renderer!.unmount())
  renderer = undefined
  toggleSidebar.mockClear()
  sidebar.setOpenMobile.mockClear()
})

beforeEach(() => {
  setWorkspace()
})

describe('ProjectInfoPanel', () => {
  test('shows a pulse placeholder while the workspace loads', async () => {
    setWorkspace({ loading: true, project: null })
    await mount()
    expect(document.querySelector('.animate-pulse')).not.toBeNull()
    expect(document.querySelector('[aria-label="projectSettings"]')).toBeNull()
  })

  test('shows a pulse placeholder when no project is available', async () => {
    setWorkspace({ project: null })
    await mount()
    expect(document.querySelector('.animate-pulse')).not.toBeNull()
  })

  test('renders project identity, counts, and management controls', async () => {
    await mount()
    const link = document.querySelector('a[href="/colsland"]')!
    expect(link).not.toBeNull()
    expect(link.getAttribute('aria-label')).toBe('allProjects')

    expect(document.querySelector('h2')?.textContent).toBe('Apollo')
    expect(document.body.textContent).toContain('Platform')
    expect(document.querySelector('img')).toBeNull()
    expect(document.querySelector('[data-avatar]')?.className).toContain('after:hidden')
    expect(document.querySelector('[data-avatar-fallback]')).not.toBeNull()

    for (const [label, value] of [
      ['documentsLabel', '7'],
      ['filesCountLabel', '3'],
      ['membersLabel', '4'],
      ['agentsLabel', '2'],
    ]) {
      const term = Array.from(document.querySelectorAll('dt')).find(
        node => node.textContent === label,
      )!
      expect(term).not.toBeUndefined()
      expect(term.parentElement?.querySelector('dd')?.textContent).toBe(value)
    }

    const messageLauncher = document.querySelector<HTMLButtonElement>(
      '[data-testid="message-center-launcher"]',
    )!
    expect(messageLauncher).not.toBeNull()
    expect(messageLauncher.getAttribute('data-variant')).toBe('ghost')

    const settings = document.querySelector<HTMLButtonElement>(
      '[aria-label="projectSettings"]',
    )!
    expect(messageLauncher.compareDocumentPosition(settings) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(settings.disabled).toBe(false)
    expect(document.querySelector('[data-settings-open]')).toBeNull()
    act(() => settings.click())
    expect(document.querySelector('[data-settings-open]')).not.toBeNull()

    act(() =>
      document
        .querySelector<HTMLButtonElement>('[aria-label="collapseSidebar"]')!
        .click(),
    )
    expect(toggleSidebar).toHaveBeenCalledTimes(1)
  })

  test('renders an image icon when the icon is a URL', async () => {
    setWorkspace({ project: project({ icon: 'https://cdn.example.test/icon.png' }) })
    await mount()
    const image = document.querySelector<HTMLImageElement>('img')!
    expect(image).not.toBeNull()
    expect(image.getAttribute('src')).toBe('https://cdn.example.test/icon.png')
  })

  test('renders a root-relative icon and disables settings without manage rights', async () => {
    setWorkspace({ project: project({ icon: '/uploads/icon.png', my_role: 'editor' }), canManage: false })
    await mount()
    expect(document.querySelector<HTMLImageElement>('img')?.getAttribute('src')).toBe(
      '/uploads/icon.png',
    )
    const settings = document.querySelector<HTMLButtonElement>(
      '[aria-label="projectSettings"]',
    )!
    expect(settings.disabled).toBe(true)
  })

  test('does not render an image for a non-URL icon value', async () => {
    setWorkspace({ project: project({ icon: 'folder-kanban' }) })
    await mount()
    expect(document.querySelector('img')).toBeNull()
    expect(document.querySelector('[data-avatar]')?.className).toContain('after:hidden')
    expect(document.querySelector('[data-avatar-fallback]')).not.toBeNull()
  })
})
