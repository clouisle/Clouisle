import { afterEach, beforeEach, expect, mock, test } from 'bun:test'
import React from 'react'
import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

let pathname = '/colsland/projects/project-1/files/asset-1'
let workspace = {
  project: null as null | { name: string },
  loading: false,
  error: false,
}
let transition: { registerPage: (visible: boolean) => void } | null = {
  registerPage: mock(() => {}),
}
let sidebar = { isMobile: false, open: true, toggleSidebar: mock(() => {}) }
const registerPage = mock(() => {})

mock.module('@/lib/i18n', () => ({
  useTranslations: (namespace: string) => (key: string) =>
    `${namespace}.${key}`,
}))
mock.module('@/lib/navigation', () => ({
  usePathname: () => pathname,
}))
mock.module('@/lib/link', () => ({
  default: ({
    children,
    href,
    ...props
  }: {
    children?: React.ReactNode
    href: string
  }) => React.createElement('a', { href, ...props }, children),
}))
mock.module('@/components/layout/colsland-transition', () => ({
  useOptionalColslandTransition: () => transition,
}))
mock.module('@/components/im/message-center-launcher', () => ({
  MessageCenterLauncher: () =>
    React.createElement('div', { 'data-testid': 'message-center' }),
}))
mock.module('@/components/ui/sidebar', () => ({
  SidebarProvider: ({
    children,
    style,
  }: {
    children?: React.ReactNode
    style?: React.CSSProperties
  }) =>
    React.createElement(
      'div',
      {
        'data-testid': 'sidebar-provider',
        'data-sidebar-width': (style as Record<string, string> | undefined)?.[
          '--sidebar-width'
        ],
      },
      children,
    ),
  Sidebar: ({ children }: { children?: React.ReactNode }) =>
    React.createElement('aside', { 'data-testid': 'sidebar' }, children),
  SidebarInset: ({ children }: { children?: React.ReactNode }) =>
    React.createElement('main', { 'data-testid': 'inset' }, children),
  SidebarRail: () =>
    React.createElement('div', { 'data-testid': 'sidebar-rail' }),
  useSidebar: () => sidebar,
}))
mock.module('@/components/ui/tooltip', () => ({
  Tooltip: ({ children }: { children?: React.ReactNode }) =>
    React.createElement('div', null, children),
  TooltipTrigger: ({ render }: { render?: React.ReactNode }) => render,
  TooltipContent: ({ children }: { children?: React.ReactNode }) =>
    React.createElement('div', { 'data-testid': 'tooltip-content' }, children),
}))
mock.module('@/components/ui/button', () => ({
  Button: ({
    children,
    ...props
  }: React.ButtonHTMLAttributes<HTMLButtonElement>) =>
    React.createElement('button', props, children),
}))
mock.module('./project-tree', () => ({
  ProjectTree: () => React.createElement('div', { 'data-testid': 'tree' }),
}))
mock.module('./project-info-panel', () => ({
  ProjectInfoPanel: () => React.createElement('div', { 'data-testid': 'info' }),
}))
mock.module('./workspace-context', () => ({
  useWorkspace: () => workspace,
}))

// Static import is impossible: hooks and child components must be mocked first.
const { WorkspaceFrame } = await import('./workspace-frame')

let renderer: ReactTestRenderer | undefined

function mount() {
  renderer = create(
    <WorkspaceFrame>
      <div data-testid="frame-child">Body</div>
    </WorkspaceFrame>,
  )
}

beforeEach(() => {
  pathname = '/colsland/projects/project-1/files/asset-1'
  workspace = {
    project: { name: 'Launch' },
    loading: false,
    error: false,
  }
  transition = { registerPage }
  sidebar = { isMobile: false, open: true, toggleSidebar: mock(() => {}) }
  registerPage.mockClear()
})

afterEach(() => {
  if (renderer) act(() => renderer!.unmount())
  renderer = undefined
  mock.clearAllMocks()
})

test('renders the error state with a link back to all projects', () => {
  workspace = { project: null, loading: false, error: true }
  mount()

  expect(document.body.textContent).toContain(
    'platform.colslandWorkspace.projectUnavailable',
  )
  expect(
    document.querySelector('a')?.getAttribute('href'),
  ).toBe('/colsland')
  expect(document.querySelector('[data-testid="sidebar"]')).toBeNull()
  expect(registerPage).toHaveBeenCalledWith(true)
  act(() => renderer!.unmount())
  expect(registerPage).toHaveBeenLastCalledWith(false)
})

test('keeps the workspace shell and route child mounted while metadata loads', () => {
  workspace = { project: null, loading: true, error: false }
  mount()

  expect(
    document.querySelector('[data-testid="sidebar-provider"]')?.getAttribute(
      'data-sidebar-width',
    ),
  ).toBe('300px')
  expect(
    document.querySelector('[data-testid="sidebar"] [data-testid="info"]'),
  ).not.toBeNull()
  expect(
    document.querySelector('[data-testid="sidebar"] [data-testid="tree"]'),
  ).not.toBeNull()
  expect(document.querySelector('[data-testid="frame-child"]')).not.toBeNull()
})

test('renders the sidebar frame and registers the page with transitions', () => {
  mount()

  expect(
    document.querySelector('[data-testid="sidebar-provider"]')?.getAttribute(
      'data-sidebar-width',
    ),
  ).toBe('300px')
  expect(
    document.querySelector('[data-testid="sidebar"] [data-testid="info"]'),
  ).not.toBeNull()
  expect(
    document.querySelector('[data-testid="sidebar"] [data-testid="tree"]'),
  ).not.toBeNull()
  expect(document.querySelector('[data-testid="sidebar-rail"]')).not.toBeNull()
  expect(document.querySelector('[data-testid="message-center"]')).not.toBeNull()
  expect(document.querySelector('[data-testid="frame-child"]')?.parentElement?.className).toBe(
    'h-full min-h-0',
  )
  expect(registerPage).toHaveBeenCalledWith(true)
  // Sidebar starts open on desktop, so the floating trigger is hidden.
  expect(document.querySelector('[data-testid="tooltip-content"]')).toBeNull()

  act(() => renderer!.unmount())
  expect(registerPage).toHaveBeenLastCalledWith(false)
})

test('uses document and default child layouts for other routes', () => {
  pathname = '/colsland/projects/project-1/documents/document-1'
  mount()
  expect(document.querySelector('[data-testid="frame-child"]')?.parentElement?.className).toBe(
    'w-full',
  )

  act(() => renderer!.unmount())
  renderer = undefined

  pathname = '/colsland/projects/project-1'
  mount()
  expect(document.querySelector('[data-testid="frame-child"]')?.parentElement?.className).toBe(
    'mx-auto w-full max-w-4xl px-4 py-4 sm:px-6',
  )
})

test('shows and operates the floating sidebar trigger when collapsed or mobile', () => {
  sidebar = { isMobile: false, open: false, toggleSidebar: mock(() => {}) }
  mount()

  const trigger = document.querySelector<HTMLButtonElement>(
    'button[aria-label="platform.colslandWorkspace.expandSidebar"]',
  )!
  expect(trigger).not.toBeNull()
  act(() => trigger.click())
  expect(sidebar.toggleSidebar).toHaveBeenCalledTimes(1)

  act(() => renderer!.unmount())
  renderer = undefined

  sidebar = { isMobile: true, open: true, toggleSidebar: mock(() => {}) }
  mount()
  expect(
    document.querySelector(
      'button[aria-label="platform.colslandWorkspace.expandSidebar"]',
    ),
  ).not.toBeNull()
})

test('skips transition registration when no provider is present', () => {
  transition = null
  mount()

  expect(registerPage).not.toHaveBeenCalled()
  expect(document.querySelector('[data-testid="frame-child"]')).not.toBeNull()
})
