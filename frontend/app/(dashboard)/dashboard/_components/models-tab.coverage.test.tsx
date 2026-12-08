import { afterEach, expect, mock, test } from 'bun:test'
import React from 'react'
import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'

const chart = (name: string) => {
  const Component = (props: Record<string, unknown>) => (
    <div data-chart={name} data-props={JSON.stringify(props)} />
  )
  Component.displayName = name
  return Component
}

const frames: FrameRequestCallback[] = []
const cancelAnimationFrame = mock(() => {})
Object.assign(globalThis, {
  window: { matchMedia: () => ({ matches: false }) },
  requestAnimationFrame: (callback: FrameRequestCallback) => {
    frames.push(callback)
    return frames.length
  },
  cancelAnimationFrame,
})

mock.module('@/lib/i18n', () => ({ useTranslations: () => (key: string) => key }))
mock.module('lucide-react', () => ({ Coins: () => null, Database: () => null, MessageSquare: () => null }))
mock.module('@/components/ui/card', () => ({
  Card: ({ children }: React.PropsWithChildren) => <div>{children}</div>,
  CardContent: ({ children }: React.PropsWithChildren) => <div>{children}</div>,
}))
mock.module('@/components/dashboard/model-distribution-chart', () => ({ ModelDistributionChart: chart('models') }))
mock.module('@/components/dashboard/model-details-card', () => ({ ModelDetailsCard: chart('details') }))
mock.module('@/components/dashboard/team-token-usage-chart', () => ({ TeamTokenUsageChart: chart('teams') }))
mock.module('@/components/dashboard/token-trend-chart', () => ({ TokenTrendChart: chart('trends') }))
mock.module('@/components/dashboard/top-agents-chart', () => ({ TopAgentsChart: chart('agents') }))

// Dynamic import is required: mock.module must be registered before the tab
// module binds its chart imports.
const { ModelsTab } = await import('./models-tab')

globalThis.IS_REACT_ACT_ENVIRONMENT = true

const props = {
  activitySummary: { conversations: 4, messages: 2, tokens: 2500 },
  modelData: [],
  teamTokenData: [],
  topAgentsData: [],
  trendsData: [],
  isLoading: false,
} as never

const renderers: ReactTestRenderer[] = []

afterEach(() => {
  for (const renderer of renderers.splice(0)) act(() => renderer.unmount())
  frames.length = 0
  cancelAnimationFrame.mockClear()
})

test('animates numeric stats frame by frame and stops at the target', () => {
  let renderer!: ReactTestRenderer
  act(() => { renderer = create(<ModelsTab {...props} />) })
  renderers.push(renderer)

  expect(frames.length).toBeGreaterThan(0)
  act(() => {
    for (const frame of [...frames]) frame(performance.now() + 450)
  })
  expect(renderer.root.findAllByType('p').map(node => node.children.join('')).some(text => /K|M/.test(text))).toBe(true)

  act(() => {
    for (const frame of [...frames]) frame(performance.now() + 900)
  })
  expect(renderer.root.findAllByType('p').map(node => node.children.join(''))).toContain('1.3K')
  expect(renderer.root.findAllByType('p').map(node => node.children.join(''))).toContain('2.5K')
})

test('cancels the animation when unmounted mid-flight', () => {
  let renderer!: ReactTestRenderer
  act(() => { renderer = create(<ModelsTab {...props} />) })
  act(() => renderer.unmount())

  expect(cancelAnimationFrame).toHaveBeenCalled()
})
