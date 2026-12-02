import { afterEach, describe, expect, jest, mock, test } from 'bun:test'
import React from 'react'
import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'

mock.module('@/lib/i18n', () => ({ useTranslations: () => (key: string) => key }))

mock.module('@/components/ui/trace', () => {
  const Context = React.createContext({ open: false, toggle: () => {} })
  return {
    Trace: ({ children, ...props }: React.ComponentProps<'div'>) => <div data-slot="trace" {...props}>{children}</div>,
    TraceCollapsible: ({ children, open = false, onOpenChange, ...props }: React.ComponentProps<'div'> & { open?: boolean; onOpenChange?: (open: boolean) => void }) => <Context.Provider value={{ open, toggle: () => onOpenChange?.(!open) }}><div data-slot="trace-collapsible" {...props}>{children}</div></Context.Provider>,
    TraceCollapsibleTrigger: ({ children, onClick, ...props }: React.ComponentProps<'button'>) => { const context = React.useContext(Context); return <button data-slot="trace-collapsible-trigger" aria-expanded={context.open} onClick={(event) => { context.toggle(); onClick?.(event) }} {...props}>{children}</button> },
    TraceCollapsibleContent: ({ children, forceMount, ...props }: React.ComponentProps<'div'> & { forceMount?: boolean }) => { const { open } = React.useContext(Context); return open || forceMount ? <div data-slot="trace-collapsible-content" hidden={!open} {...props}>{children}</div> : null },
    TraceIcon: ({ children, ...props }: React.ComponentProps<'span'>) => <span data-slot="trace-icon" {...props}>{children}</span>,
    TraceLine: ({ children, status, ...props }: React.ComponentProps<'span'> & { status?: string }) => <span data-slot="trace-line" data-status={status} {...props}>{children}</span>,
    TraceTitle: ({ children, ...props }: React.ComponentProps<'span'>) => <span data-slot="trace-title" {...props}>{children}</span>,
    TraceDescription: ({ children, ...props }: React.ComponentProps<'span'>) => <span data-slot="trace-description" {...props}>{children}</span>,
  }
})
mock.module('@/components/ui/badge', () => ({ Badge: ({ children, ...props }: React.ComponentProps<'span'> & { variant?: string }) => { delete props.variant; return <span {...props}>{children}</span> } }))
mock.module('lucide-react', () => ({ BrainIcon: (props: React.SVGProps<SVGSVGElement>) => <svg {...props} />, CheckCircleIcon: (props: React.SVGProps<SVGSVGElement>) => <svg {...props} />, CircleIcon: (props: React.SVGProps<SVGSVGElement>) => <svg {...props} />, Loader2Icon: (props: React.SVGProps<SVGSVGElement>) => <svg {...props} /> }))

const {
  ChainOfThought,
  ChainOfThoughtContent,
  ChainOfThoughtHeader,
  ChainOfThoughtImage,
  ChainOfThoughtSearchResult,
  ChainOfThoughtSearchResults,
  ChainOfThoughtStep,
  useChainOfThought,
} = await import('./chain-of-thought')

globalThis.IS_REACT_ACT_ENVIRONMENT = true
const renderers: ReactTestRenderer[] = []

function render(element: React.ReactNode) {
  let renderer: ReactTestRenderer
  act(() => { renderer = create(element) })
  renderers.push(renderer!)
  return renderer!
}

const text = (renderer: ReactTestRenderer) => JSON.stringify(renderer.toJSON())

afterEach(() => {
  for (const renderer of renderers.splice(0)) act(() => renderer.unmount())
  jest.useRealTimers()
})

describe('chain of thought AI element', () => {
  test('toggles accessible content and reports uncontrolled state changes', () => {
    const changes: boolean[] = []
    const renderer = render(
      <ChainOfThought defaultOpen={false} onOpenChange={(open) => changes.push(open)}>
        <ChainOfThoughtHeader title="Reasoning" />
        <ChainOfThoughtContent>Hidden details</ChainOfThoughtContent>
      </ChainOfThought>,
    )
    const trigger = renderer.root.findByType('button')

    expect(trigger.props['aria-expanded']).toBe(false)
    expect(text(renderer)).toContain('Reasoning')
    expect(text(renderer)).not.toContain('Hidden details')
    act(() => trigger.props.onClick())
    expect(renderer.root.findByType('button').props['aria-expanded']).toBe(true)
    expect(text(renderer)).toContain('Hidden details')
    expect(changes).toEqual([true])
  })

  test('keeps the expand toggle next to the Chain of Thought title', () => {
    const renderer = render(
      <ChainOfThought defaultOpen={false}>
        <ChainOfThoughtHeader title="Reasoning" />
      </ChainOfThought>,
    )
    const header = renderer.root.findByType('button')
    const headerMarkup = JSON.stringify(renderer.toJSON())

    expect(header.props.className).toContain('group')
    expect(header.props.className).toContain('gap-2')
    expect(headerMarkup).toContain('trace-title')
  })

  test('auto-closes once after streaming ends', () => {
    jest.useFakeTimers()
    const changes: boolean[] = []
    const renderer = render(
      <ChainOfThought onOpenChange={(open) => changes.push(open)}>
        <ChainOfThoughtHeader />
      </ChainOfThought>,
    )

    act(() => jest.advanceTimersByTime(3000))

    expect(changes).toEqual([false])
    expect(renderer.root.findByType('button').props['aria-expanded']).toBe(false)
  })

  test('contains native wheel propagation only while more content is scrollable', () => {
    const listeners = new Map<string, (event: WheelEvent) => void>()
    const node = {
      scrollTop: 2,
      scrollHeight: 100,
      clientHeight: 20,
      addEventListener: mock((name: string, listener: (event: WheelEvent) => void) => listeners.set(name, listener)),
      removeEventListener: mock((name: string) => listeners.delete(name)),
    }
    let renderer: ReactTestRenderer
    act(() => {
      renderer = create(
        <ChainOfThought><ChainOfThoughtContent containScroll /></ChainOfThought>,
        { createNodeMock: () => node },
      )
    })
    renderers.push(renderer!)
    const stopPropagation = mock(() => {})

    listeners.get('wheel')?.({ deltaY: 1, stopPropagation } as unknown as WheelEvent)
    listeners.get('wheel')?.({ deltaY: -1, stopPropagation } as unknown as WheelEvent)
    expect(stopPropagation).toHaveBeenCalledTimes(2)

    node.scrollTop = 0
    node.scrollHeight = 20
    listeners.get('wheel')?.({ deltaY: 1, stopPropagation } as unknown as WheelEvent)
    expect(stopPropagation).toHaveBeenCalledTimes(2)
  })

  test('renders streaming, step, search, and image variants', () => {
    const Icon = (props: React.ComponentProps<'i'>) => <i {...props} />
    const renderer = render(
      <ChainOfThought isStreaming defaultOpen={false}>
        <ChainOfThoughtHeader icon={Icon}>Working</ChainOfThoughtHeader>
        <ChainOfThoughtContent containScroll onWheel={() => {}}>
          <ChainOfThoughtStep label="Search" status="active" icon={Icon}>Details</ChainOfThoughtStep>
          <ChainOfThoughtStep label="Done" status="complete" />
          <ChainOfThoughtSearchResults><ChainOfThoughtSearchResult>Result</ChainOfThoughtSearchResult></ChainOfThoughtSearchResults>
          <ChainOfThoughtImage caption="Diagram"><span>Image</span></ChainOfThoughtImage>
          <ChainOfThoughtImage><span>No caption</span></ChainOfThoughtImage>
        </ChainOfThoughtContent>
      </ChainOfThought>,
    )

    act(() => renderer.root.findByType('button').props.onClick())
    expect(text(renderer)).toContain('Working')
    expect(text(renderer)).toContain('Result')
    expect(renderer.root.findAllByType('figcaption')).toHaveLength(1)
  })

  test('rejects context consumers outside the container', () => {
    function Consumer() {
      useChainOfThought()
      return null
    }

    expect(() => render(<Consumer />)).toThrow('ChainOfThought components must be used within ChainOfThought')
  })
})
