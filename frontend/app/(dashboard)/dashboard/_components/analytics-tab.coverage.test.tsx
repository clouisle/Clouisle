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
mock.module('lucide-react', () => ({
  Workflow: () => null,
  TrendingUp: () => null,
  Clock: () => null,
  Bot: () => null,
}))
mock.module('@/components/ui/card', () => ({
  Card: ({ children }: React.PropsWithChildren) => <div>{children}</div>,
  CardContent: ({ children }: React.PropsWithChildren) => <div>{children}</div>,
}))
mock.module('@/components/dashboard/agent-performance-chart', () => ({ AgentPerformanceChart: chart('agents') }))
mock.module('@/components/dashboard/workflow-status-chart', () => ({ WorkflowStatusChart: chart('status') }))
mock.module('@/components/dashboard/workflow-trigger-chart', () => ({ WorkflowTriggerChart: chart('triggers') }))
mock.module('@/components/dashboard/top-workflows-card', () => ({ TopWorkflowsCard: chart('workflows') }))

// Dynamic import is required: mock.module must be registered before the tab
// module binds its chart imports.
const { AnalyticsTab } = await import('./analytics-tab')

globalThis.IS_REACT_ACT_ENVIRONMENT = true

const renderers: ReactTestRenderer[] = []

afterEach(() => {
  for (const renderer of renderers.splice(0)) act(() => renderer.unmount())
  frames.length = 0
  cancelAnimationFrame.mockClear()
})

function renderTab() {
  let renderer!: ReactTestRenderer
  act(() => {
    renderer = create(
      <AnalyticsTab
        activitySummary={{ conversations: 4, messages: 2000, tokens: 3000000 }}
        workflowData={{
          total_runs: 7,
          success_rate: 99.5,
          avg_duration_ms: 1200,
          status_distribution: [],
          trigger_type_distribution: [],
          top_workflows: [],
        }}
        topAgentsData={[]}
        isLoading={false}
        isLoadingAgents={false}
        onMetricChange={mock(() => {})}
        currentMetric="message_count"
      />
    )
  })
  renderers.push(renderer)
  return renderer
}

test('counts up numeric workflow stats and formats durations', () => {
  const renderer = renderTab()

  expect(frames.length).toBeGreaterThan(0)
  act(() => {
    for (const frame of [...frames]) frame(performance.now() + 900)
  })

  const texts = renderer.root.findAllByType('p').map(node => node.children.join(''))
  expect(texts).toContain('1.2s')
  expect(JSON.stringify(renderer.toJSON())).toContain('2.0K')
  expect(renderer.root.findByProps({ 'data-chart': 'status' })).toBeDefined()
})

test('cancels the count-up animation on unmount', () => {
  const renderer = renderTab()
  act(() => renderer.unmount())
  expect(cancelAnimationFrame).toHaveBeenCalled()
})
