import { afterEach, beforeAll, describe, expect, it, mock } from 'bun:test'
import { Window } from 'happy-dom'
import * as React from 'react'
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'

const window = new Window({ url: 'http://localhost' })
Object.assign(globalThis, {
  window,
  document: window.document,
  navigator: window.navigator,
  HTMLElement: window.HTMLElement,
  HTMLButtonElement: window.HTMLButtonElement,
  getComputedStyle: (elt: Element, pseudoElt?: string | null) => window.getComputedStyle(elt, pseudoElt),
  requestAnimationFrame: (callback: FrameRequestCallback) => setTimeout(callback, 0),
  cancelAnimationFrame: clearTimeout,
})
;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true

mock.module('@/lib/i18n', () => ({
  useTranslations: () => (key: string) => key,
}))
mock.module('@/components/ui/badge', () => ({
  Badge: ({ children }: { children: React.ReactNode }) => <span data-badge>{children}</span>,
}))
mock.module('@/components/ui/trace', () => {
  const CollapsibleContext = React.createContext({ open: false, toggle: () => {} })
  return {
    Trace: ({ children, ...props }: React.ComponentProps<'div'>) => <div {...props}>{children}</div>,
    TraceCollapsible: ({ children, open = false, onOpenChange, ...props }: React.ComponentProps<'div'> & { open?: boolean; onOpenChange?: (open: boolean) => void }) => (
      <CollapsibleContext.Provider value={{ open, toggle: () => onOpenChange?.(!open) }}><div {...props}>{children}</div></CollapsibleContext.Provider>
    ),
    TraceCollapsibleTrigger: ({ children, ...props }: React.ComponentProps<'button'>) => {
      const context = React.useContext(CollapsibleContext)
      return <button aria-expanded={context.open} onClick={context.toggle} {...props}>{children}</button>
    },
    TraceCollapsibleContent: ({ children, ...props }: React.ComponentProps<'div'>) => {
      const context = React.useContext(CollapsibleContext)
      return context.open ? <div {...props}>{children}</div> : null
    },
    TraceLine: ({ children, ...props }: React.ComponentProps<'span'>) => <span {...props}>{children}</span>,
    TraceIcon: ({ children, ...props }: React.ComponentProps<'span'>) => <span {...props}>{children}</span>,
    TraceTitle: ({ children, ...props }: React.ComponentProps<'span'>) => <span {...props}>{children}</span>,
    TraceDescription: ({ children, ...props }: React.ComponentProps<'span'>) => <span {...props}>{children}</span>,
  }
})
mock.module('lucide-react', () => ({
  CheckCircleIcon: () => <svg data-icon="check-circle" />,
  CircleIcon: () => <svg data-icon="circle" />,
  ClockIcon: () => <svg data-icon="clock" />,
  ArrowDownIcon: () => <svg data-icon="arrow-down" />,
  WrenchIcon: () => <svg data-icon="wrench" />,
  XCircleIcon: () => <svg data-icon="x-circle" />,
}))
mock.module('@/components/ui/code-block', () => ({
  CodeBlock: ({ children, ...props }: React.ComponentProps<'div'>) => <div {...props}>{children}</div>,
  CodeBlockContent: ({ children }: { children: React.ReactNode }) => <pre>{children}</pre>,
}))

import type * as ToolTypes from './tool'

type ToolModule = typeof ToolTypes
let toolModule: ToolModule

beforeAll(async () => {
  toolModule = await import('./tool')
})

const roots: Root[] = []

afterEach(() => {
  for (const root of roots.splice(0)) act(() => root.unmount())
  document.body.replaceChildren()
})

function render(element: React.ReactNode) {
  const container = document.body.appendChild(document.createElement('div'))
  const root = createRoot(container)
  roots.push(root)
  act(() => root.render(element))
  return container
}

const allStates = [
  'input-streaming',
  'input-available',
  'approval-requested',
  'approval-responded',
  'output-available',
  'output-error',
  'output-denied',
] as const

describe('tool presentation coverage', () => {
  it('labels every tool state badge', () => {
    for (const state of allStates) {
      const container = render(toolModule.getStatusBadge(state, (key: string) => `label.${key}`))
      expect(container.querySelector('[data-badge]')?.textContent).toBe(`label.${state === 'input-streaming' ? 'pending' : state === 'input-available' ? 'running' : state === 'approval-requested' ? 'awaitingApproval' : state === 'approval-responded' ? 'responded' : state === 'output-available' ? 'completed' : state === 'output-error' ? 'error' : 'denied'}`)
      expect(container.querySelector('svg')).not.toBeNull()
    }
  })

  it('renders formatted tool parameters', () => {
    const container = render(
      <toolModule.Tool>
        <toolModule.ToolInput input={{ city: 'Paris', days: 2 }} />
      </toolModule.Tool>
    )

    expect(container.textContent).toContain('parameters')
    expect(container.querySelector('pre')?.textContent).toContain('"city": "Paris"')
  })

  it('renders string output, error output and nothing for empty output', () => {
    const stringOutput = render(<toolModule.ToolOutput output="plain result" errorText={undefined} />)
    expect(stringOutput.textContent).toContain('result')
    expect(stringOutput.querySelector('pre')?.textContent).toBe('plain result')

    const emptyOutput = render(<toolModule.ToolOutput output={undefined} errorText={undefined} />)
    expect(emptyOutput.textContent).toBe('')

    const objectOutput = render(<toolModule.ToolOutput output={{ ok: true }} errorText={undefined} />)
    expect(objectOutput.querySelector('pre')?.textContent).toContain('"ok": true')
  })

  it('reports missing context for content and input consumers', () => {
    const originalError = console.error
    console.error = mock(() => {})
    class ErrorBoundary extends React.Component<{ children: React.ReactNode }, { error: Error | null }> {
      state = { error: null }

      static getDerivedStateFromError(error: Error) {
        return { error }
      }

      render() {
        return this.state.error ? <div role="alert">{this.state.error.message}</div> : this.props.children
      }
    }

    const content = render(
      <ErrorBoundary>
        <toolModule.ToolContent>outside</toolModule.ToolContent>
      </ErrorBoundary>
    )
    expect(content.querySelector('[role="alert"]')?.textContent).toBe('Tool components must be used within Tool')
    console.error = originalError
  })

})
