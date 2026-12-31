import { afterEach, beforeEach, describe, expect, mock, test } from 'bun:test'
import React from 'react'
import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'
import { setTimeout as delay } from 'node:timers/promises'

const push = mock(() => {})
const logout = mock(async () => {})
const getCurrentUser = mock(async () => ({
  id: 'user-1',
  username: 'Ada Lovelace',
  email: 'ada@example.com',
  avatar_url: null,
}))
const unreadCount = mock(async () => ({ total: 105 }))
const removeItem = mock(() => {})
const toastSuccess = mock(() => {})
const toastInfo = mock(() => {})
const requestPermission = mock(async () => 'granted')
const startTour = mock(() => {})
const resetAllTours = mock(() => {})

let canAccessDashboard = false
let canAccessCapabilities = false
let canAccessApiKeys = false
let currentTeam: { id: string } | null = { id: 'team-1' }
let headerVariant: 'default' | 'centered' | 'minimal' = 'centered'
let showBrand = true
let pathname = '/app/apps'
let reducedMotion = false
let onboarding: { isTourCompleted: (tourId: string) => boolean; startTour: (tourId: string) => void; resetAllTours: () => void } | null = null
const tourConfigs: Array<{ id: string; title: string; showInPlatformMenu?: boolean; prerequisites?: string[] }> = []

mock.module('@/lib/i18n', () => ({
  useLocale: () => 'en',
  useTranslations: () => (key: string, values?: Record<string, unknown>) => values ? `${key}:${typeof values.tours === 'string' || typeof values.tours === 'number' ? String(values.tours) : ''}` : key,
}))

mock.module('@/lib/navigation', () => ({
  usePathname: () => pathname,
  useRouter: () => ({ push }),
}))

mock.module('@/lib/link', () => ({
  default: ({ children, href, ...props }: React.AnchorHTMLAttributes<HTMLAnchorElement>) => (
    <a href={href?.toString()} {...props}>{children}</a>
  ),
}))

mock.module('@/lib/image', () => ({
  default: (props: React.ImgHTMLAttributes<HTMLImageElement>) => <img {...props} alt={props.alt ?? ''} />,
}))

mock.module('sonner', () => ({ toast: { success: toastSuccess, info: toastInfo } }))
mock.module('@/lib/api', () => ({
  authApi: { getCurrentUser, logout },
  notificationsApi: { unreadCount },
  imApi: { getUnreadCount: unreadCount, listConversations: mock(async () => []), subscribeEvents: mock(() => () => {}) },
}))
mock.module('@/contexts/site-settings-context', () => ({
  useSiteSettings: () => ({
    settings: {
      site_name: 'Test Site',
      site_icon: '',
      theme_branding_display: 'icon_and_name',
    },
  }),
}))
mock.module('@/hooks/use-permissions', () => ({
  usePermissions: () => ({
    canAccessDashboard,
    hasAnyPermission: () => canAccessCapabilities,
    hasPermission: (permission: string) => permission === 'apikey:read' && canAccessApiKeys,
  }),
}))
mock.module('@/contexts/team-context', () => ({
  useTeam: () => ({ currentTeam, isLoading: false }),
}))
mock.module('@/hooks/use-settings', () => ({
  useSettings: () => ({ platformHeaderVariant: headerVariant, mounted: true }),
}))
mock.module('@/components/onboarding/onboarding-provider', () => ({
  useOptionalOnboarding: () => onboarding,
}))
mock.module('@/components/onboarding/steps/platform-steps', () => ({ allTourConfigs: tourConfigs }))
mock.module('@/lib/theme-config', () => ({
  getBrandingVisibility: () => ({ showIcon: showBrand, showName: showBrand }),
}))
mock.module('@/components/default-site-icon', () => ({
  DefaultSiteIcon: () => <span>site-icon</span>,
}))
mock.module('@/components/layout/colsland-ball', () => ({ ColslandBall: () => <span /> }))
mock.module('@/components/team-switcher', () => ({
  TeamSwitcher: () => <span>team-switcher</span>,
}))
mock.module('@/components/settings-drawer', () => ({
  SettingsDrawer: ({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) => (
    <button data-settings-open={open} onClick={() => onOpenChange(false)} />
  ),
}))
mock.module('@/components/settings-dialog', () => ({
  SettingsDialog: ({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) => (
    <button data-profile-open={open} onClick={() => onOpenChange(false)} />
  ),
}))
mock.module('@/components/im/message-center-dialog', () => ({
  MessageCenterDialog: ({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) => (
    <button data-testid="message-center-dialog" data-open={open} onClick={() => onOpenChange(false)} />
  ),
}))
mock.module('@/components/ui/avatar', () => ({
  Avatar: ({ children }: { children: React.ReactNode }) => <span>{children}</span>,
  AvatarFallback: ({ children }: { children: React.ReactNode }) => <span>{children}</span>,
  AvatarImage: (props: React.ImgHTMLAttributes<HTMLImageElement>) => <img {...props} alt={props.alt ?? ''} />,
}))
mock.module('@/components/ui/button', () => ({
  Button: ({ children, ...props }: React.ButtonHTMLAttributes<HTMLButtonElement> & { variant?: string; size?: string }) => {
    delete props.variant
    delete props.size
    return <button {...props}>{children}</button>
  },
}))
mock.module('@/components/ui/tooltip', () => ({
  Tooltip: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  TooltipContent: ({ children }: { children: React.ReactNode }) => <span>{children}</span>,
  TooltipTrigger: ({ render }: { render: React.ReactElement }) => render,
}))
mock.module('@/components/ui/dropdown-menu', () => ({
  DropdownMenu: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  DropdownMenuContent: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  DropdownMenuItem: ({ children, ...props }: React.ButtonHTMLAttributes<HTMLButtonElement>) => (
    <button {...props}>{children}</button>
  ),
  DropdownMenuSeparator: () => <hr />,
  DropdownMenuTrigger: ({ render }: { render: (props: object) => React.ReactNode }) => <>{render({})}</>,
  DropdownMenuSub: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  DropdownMenuSubTrigger: ({ children }: { children: React.ReactNode }) => <button>{children}</button>,
  DropdownMenuSubContent: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
}))
mock.module('@/components/ui/dialog', () => ({
  Dialog: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  DialogContent: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  DialogDescription: ({ children }: { children: React.ReactNode }) => <p>{children}</p>,
  DialogHeader: ({ children }: { children: React.ReactNode }) => <header>{children}</header>,
  DialogTitle: ({ children }: { children: React.ReactNode }) => <h2>{children}</h2>,
}))

import { PlatformHeader } from './platform-header'
import { ColslandTransitionProvider, useColslandTransition } from './colsland-transition'

function TestPage() {
  const { registerPage } = useColslandTransition()
  React.useEffect(() => { registerPage(true); return () => registerPage(false) }, [registerPage])
  return <main data-testid="colsland-page" />
}

function TestShell() {
  return <ColslandTransitionProvider>{pathname === '/colsland' ? <TestPage /> : <PlatformHeader />}</ColslandTransitionProvider>
}

globalThis.IS_REACT_ACT_ENVIRONMENT = true

const renderers: ReactTestRenderer[] = []

async function renderHeader() {
  let renderer: ReactTestRenderer
  await act(async () => {
    renderer = create(<TestShell />)
    await Promise.resolve()
  })
  renderers.push(renderer!)
  return renderer!
}
beforeEach(() => {
  canAccessDashboard = false
  canAccessCapabilities = false
  canAccessApiKeys = false
  currentTeam = { id: 'team-1' }
  headerVariant = 'centered'
  showBrand = true
  pathname = '/app/apps'
  reducedMotion = false
  push.mockClear()
  logout.mockClear()
  getCurrentUser.mockClear()
  unreadCount.mockClear()
  removeItem.mockClear()
  toastSuccess.mockClear()
  toastInfo.mockClear()
  requestPermission.mockClear()
  onboarding = null
  tourConfigs.splice(0)
  startTour.mockClear()
  resetAllTours.mockClear()
  Object.defineProperty(globalThis, 'localStorage', {
    configurable: true,
    value: { removeItem },
  })
  const notification = { permission: 'default', requestPermission }
  Object.defineProperty(globalThis, 'window', {
    configurable: true,
    value: { location: { origin: 'https://example.com' }, focus: mock(() => {}), Notification: notification, matchMedia: () => ({ matches: reducedMotion }), addEventListener: () => {}, removeEventListener: () => {} },
  })
  Object.defineProperty(globalThis, 'Notification', {
    configurable: true,
    value: notification,
  })
})

afterEach(() => {
  for (const renderer of renderers) act(() => renderer.unmount())
  renderers.length = 0
})

describe('PlatformHeader', () => {
  test('filters permission-gated navigation and applies the minimal variant', async () => {
    headerVariant = 'minimal'
    const renderer = await renderHeader()

    expect(renderer.root.findAllByProps({ 'data-testid': 'nav-capabilities' })).toHaveLength(0)
    expect(renderer.root.findByProps({ 'data-testid': 'nav-apps' }).props.href).toBe('/app/apps')
    expect(renderer.root.findByProps({ 'data-testid': 'platform-header-nav' }).props.className).not.toContain('left-1/2')
    expect(JSON.stringify(renderer.toJSON())).not.toContain('nav.apps')

    canAccessCapabilities = true
    canAccessDashboard = true
    await act(async () => renderer.update(<TestShell />))

    expect(renderer.root.findByProps({ 'data-testid': 'nav-capabilities' }).props.href).toBe('/app/capabilities')
    expect(renderer.root.findByProps({ 'data-testid': 'user-menu-admin' })).toBeTruthy()
  })

  test('keeps home reachable and starts the Colsland transition', async () => {
    const renderer = await renderHeader()
    expect(renderer.root.findByProps({ 'data-testid': 'platform-logo' }).props.href).toBe('/app')
    expect(renderer.root.findAllByProps({ 'data-testid': 'nav-home' })).toHaveLength(0)
    await act(async () => renderer.root.findByProps({ 'data-testid': 'nav-colsland' }).props.onClick())
    expect(renderer.root.findByProps({ 'data-testid': 'colsland-ripple' })).toBeTruthy()
    expect(push).not.toHaveBeenCalled()

    showBrand = false
    await act(async () => renderer.update(<TestShell />))
    expect(renderer.root.findByProps({ 'data-testid': 'nav-home' }).props.href).toBe('/app')
  })

  test('navigates after the ripple and keeps the orb across route changes', async () => {
    const renderer = await renderHeader()
    const orb = document.querySelector('[data-testid="nav-colsland"]')
    await act(async () => renderer.root.findByProps({ 'data-testid': 'nav-colsland' }).props.onClick())
    await act(async () => renderer.root.findByProps({ 'data-testid': 'nav-colsland' }).props.onClick())
    expect(push).not.toHaveBeenCalled()
    await act(async () => delay(520))
    expect(push).toHaveBeenCalledTimes(1)
    expect(push).toHaveBeenCalledWith('/colsland')
    pathname = '/colsland'
    await act(async () => renderer.update(<TestShell />))
    expect(document.querySelector('[data-testid="nav-colsland"]')).toBe(orb)
    expect(orb?.parentElement?.className).toContain('colsland-positioner-corner')
    await act(async () => renderer.root.findByProps({ 'data-testid': 'nav-colsland' }).props.onClick())
    expect(push).toHaveBeenCalledWith('/colsland/bot')
    pathname = '/colsland/bot'
    await act(async () => renderer.update(<TestShell />))
    expect(document.querySelector('[data-testid="nav-colsland"]')).toBeNull()
    pathname = '/app/apps'
    await act(async () => renderer.update(<TestShell />))
    expect(document.querySelector('[data-testid="nav-colsland"]')?.parentElement?.className).toContain('colsland-positioner-nav')
  })

  test('skips ripple for reduced motion and direct page visits', async () => {
    reducedMotion = true
    const renderer = await renderHeader()
    await act(async () => renderer.root.findByProps({ 'data-testid': 'nav-colsland' }).props.onClick())
    expect(push).toHaveBeenCalledWith('/colsland')
    expect(renderer.root.findAllByProps({ 'data-testid': 'colsland-ripple' })).toHaveLength(0)
    pathname = '/colsland'
    await act(async () => renderer.update(<TestShell />))
    expect(document.querySelector('[data-testid="nav-colsland"]')?.parentElement?.className).toContain('colsland-positioner-corner')
  })

  test('opens directly in the corner and cancels a pending transition on route change', async () => {
    pathname = '/colsland'
    const renderer = await renderHeader()
    const orb = document.querySelector('[data-testid="nav-colsland"]')
    expect(orb?.parentElement?.className).toContain('colsland-positioner-corner')
    expect(orb?.parentElement?.className).not.toContain('colsland-positioner-flying')
    pathname = '/app/apps'
    await act(async () => renderer.update(<TestShell />))
    await act(async () => renderer.root.findByProps({ 'data-testid': 'nav-colsland' }).props.onClick())
    pathname = '/app/models'
    await act(async () => renderer.update(<TestShell />))
    await act(async () => delay(520))
    expect(push).not.toHaveBeenCalled()
  })

  test('shows unread notifications and opens the message center modal', async () => {
    const renderer = await renderHeader()

    expect(unreadCount).toHaveBeenCalledWith({ silent: true, skipAuthRedirect: true })
    expect(renderer.root.findByProps({ 'data-testid': 'platform-message-center-button' }).findAllByType('span').some((node) => node.children.includes('99+'))).toBe(true)

    await act(async () => renderer.root.findByProps({ 'data-testid': 'platform-message-center-button' }).props.onClick())

    expect(requestPermission).toHaveBeenCalledTimes(1)
    expect(renderer.root.findByProps({ 'data-testid': 'message-center-dialog' }).props['data-open']).toBe(true)
    expect(push).not.toHaveBeenCalledWith('/app/messages')
  })

  test('clears local authentication and redirects even when server logout fails', async () => {
    logout.mockRejectedValueOnce(new Error('offline'))
    const renderer = await renderHeader()

    await act(async () => renderer.root.findByProps({ 'data-testid': 'user-menu-logout' }).props.onClick())

    expect(removeItem).toHaveBeenCalledWith('access_token')
    expect(toastSuccess).toHaveBeenCalledWith('logoutSuccess')
    expect(push).toHaveBeenCalledWith('/login')
  })

  test('opens and closes theme and profile settings', async () => {
    const renderer = await renderHeader()

    await act(async () => renderer.root.findByProps({ 'data-testid': 'platform-theme-button' }).props.onClick())
    const settingsDrawer = renderer.root.findByProps({ 'data-settings-open': true })
    await act(async () => settingsDrawer.props.onClick())
    expect(renderer.root.findByProps({ 'data-settings-open': false })).toBeTruthy()

    await act(async () => renderer.root.findByProps({ 'data-testid': 'user-menu-settings' }).props.onClick())
    const profileDialog = renderer.root.findByProps({ 'data-profile-open': true })
    await act(async () => profileDialog.props.onClick())
    expect(renderer.root.findByProps({ 'data-profile-open': false })).toBeTruthy()
  })

  test('hides API key navigation without read permission', async () => {
    const renderer = await renderHeader()

    expect(renderer.root.findAllByProps({ 'data-testid': 'user-menu-api-keys' })).toHaveLength(0)

    canAccessApiKeys = true
    await act(async () => renderer.update(<TestShell />))

    expect(renderer.root.findByProps({ 'data-testid': 'user-menu-api-keys' })).toBeTruthy()
  })

  test('runs user navigation callbacks', async () => {
    canAccessApiKeys = true
    const renderer = await renderHeader()

    await act(async () => renderer.root.findByProps({ 'data-testid': 'user-menu-api-keys' }).props.onClick())
    await act(async () => renderer.root.findByProps({ 'data-testid': 'user-menu-memories' }).props.onClick())
    await act(async () => renderer.root.findByProps({ 'data-testid': 'user-menu-about' }).props.onClick())

    expect(push).toHaveBeenNthCalledWith(1, '/app/api-keys')
    expect(push).toHaveBeenNthCalledWith(2, '/app/memories')
  })
  test('renders canonical About links and keeps the version in the footer', async () => {
    const renderer = await renderHeader()
    const links = renderer.root.findAllByType('a')

    expect(links.map((link) => link.props.href)).toContain('https://github.com/clouisle/Clouisle')
    expect(links.map((link) => link.props.href)).toContain('https://docs.clouisle.asia')
    expect(links.map((link) => link.props.href)).toContain('https://clouisle.asia')
    expect(JSON.stringify(renderer.toJSON())).not.toContain('aboutVersion')
    expect(JSON.stringify(renderer.toJSON())).toContain('" V"')
    expect(JSON.stringify(renderer.toJSON())).toContain('"0.0.0-dev"')
  })

  test('toggles and closes mobile navigation', async () => {
    const renderer = await renderHeader()
    const toggle = renderer.root.findAllByType('button').find((node) => node.children.some((child) =>
      typeof child === 'object' && child !== null && 'children' in child && child.children.includes('menu')
    ))!

    await act(async () => toggle.props.onClick())
    const mobileNav = renderer.root.findAllByType('nav')[1]
    expect(mobileNav).toBeTruthy()
    expect(mobileNav.findAllByType('a')[0].props.href).toBe('/app')
    await act(async () => renderer.root.findByProps({ 'data-testid': 'mobile-nav-colsland' }).props.onClick())
    expect(push).toHaveBeenCalledWith('/colsland')
    expect(renderer.root.findAllByType('nav')).toHaveLength(1)
    await act(async () => toggle.props.onClick())
    const reopenedNav = renderer.root.findAllByType('nav')[1]

    await act(async () => reopenedNav.findAllByType('a')[0].props.onClick())
    expect(renderer.root.findAllByType('nav')).toHaveLength(1)
  })

  test('skips notification permission when the browser already decided', async () => {
    Object.defineProperty(globalThis.Notification, 'permission', { configurable: true, value: 'denied' })
    const renderer = await renderHeader()

    await act(async () => renderer.root.findByProps({ 'data-testid': 'platform-message-center-button' }).props.onClick())

    expect(requestPermission).not.toHaveBeenCalled()
    expect(renderer.root.findByProps({ 'data-testid': 'message-center-dialog' }).props['data-open']).toBe(true)
    expect(push).not.toHaveBeenCalledWith('/app/messages')
  })

  test('hides team navigation when no team is available', async () => {
    currentTeam = null
    const renderer = await renderHeader()

    expect(renderer.root.findAllByProps({ 'data-testid': 'platform-header-nav' })).toHaveLength(0)
    expect(renderer.root.findAllByProps({ 'data-testid': 'platform-team-switcher' })).toHaveLength(0)
    expect(renderer.root.findByProps({ 'data-testid': 'platform-user-menu' })).toBeTruthy()
  })

  test('places onboarding tours before appearance settings and excludes dashboard-scoped tours', async () => {
    onboarding = { isTourCompleted: () => false, startTour, resetAllTours }
    tourConfigs.push(
      { id: 'models', title: 'onboarding.tourModelsTitle' },
      { id: 'adminModelSetup', title: 'onboarding.tourAdminModelSetupTitle', showInPlatformMenu: false },
    )
    const renderer = await renderHeader()

    expect(renderer.root.findByProps({ 'data-testid': 'platform-onboarding-menu' })).toBeTruthy()
    expect(renderer.root.findAllByProps({ 'data-testid': 'user-menu-tours' })).toHaveLength(0)
    const rendered = JSON.stringify(renderer.toJSON())
    expect(rendered.indexOf('platform-onboarding-menu')).toBeLessThan(rendered.indexOf('platform-theme-button'))

    const buttons = renderer.root.findAllByType('button')
    const tourLabels = buttons.flatMap(button => button.children)
    expect(tourLabels).toContain('tourModelsTitle')
    expect(tourLabels).not.toContain('tourAdminModelSetupTitle')
  })

  test('replays all tours from the header onboarding menu', async () => {
    onboarding = { isTourCompleted: () => false, startTour, resetAllTours }
    const renderer = await renderHeader()

    await act(async () => renderer.root.findByProps({ 'data-testid': 'platform-replay-tours' }).props.onClick({ stopPropagation: () => {} }))
    await act(async () => new Promise(resolve => setTimeout(resolve, 400)))

    expect(resetAllTours).toHaveBeenCalledTimes(1)
    expect(startTour).toHaveBeenCalledWith('overview')
  })

  test('locks tours whose prerequisites are not completed', async () => {
    onboarding = { isTourCompleted: (tourId) => tourId === 'overview', startTour, resetAllTours }
    tourConfigs.push(
      { id: 'kb', title: 'onboarding.tourKBTitle' },
      { id: 'models', title: 'onboarding.tourModelsTitle', prerequisites: ['overview'] },
      { id: 'appCreate', title: 'onboarding.tourAppCreateTitle', prerequisites: ['kb'] },
    )
    const renderer = await renderHeader()
    const items = renderer.root.findAllByType('button')

    const modelsItem = items.find(node => node.children.some(child => child === 'tourModelsTitle'))!
    expect(modelsItem.props.disabled).toBe(false)
    const appCreateItem = items.find(node => node.children.some(child => child === 'tourAppCreateTitle'))!
    expect(appCreateItem.props.disabled).toBe(true)
    expect(renderer.root.findAllByType('span').some(node => node.children.includes('tourPrerequisiteHint:tourKBTitle'))).toBe(true)
  })
})
