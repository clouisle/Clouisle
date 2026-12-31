import { afterEach, expect, mock, test } from 'bun:test'
import * as React from 'react'
import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'

let paragraphRenderer: ((props: Record<string, unknown>) => React.ReactNode) | undefined

mock.module('@/components/ui/trace', () => ({
  Trace: ({ children, ...props }: React.ComponentProps<'div'>) => <div {...props}>{children}</div>,
  TraceCollapsible: ({ children, open, onOpenChange, ...props }: React.ComponentProps<'div'> & { open?: boolean, onOpenChange?: (open: boolean) => void }) => (
    <div data-open={open} {...props}>
      {children}
      <button data-testid="toggle" onClick={() => onOpenChange?.(false)}>toggle</button>
    </div>
  ),
  TraceCollapsibleContent: ({ children, ...props }: React.ComponentProps<'div'>) => <div {...props}>{children}</div>,
  TraceCollapsibleTrigger: ({ children, ...props }: React.ComponentProps<'button'>) => <button {...props}>{children}</button>,
  TraceIcon: ({ children }: React.PropsWithChildren) => <span>{children}</span>,
  TraceLine: ({ children }: React.PropsWithChildren) => <span>{children}</span>,
  TraceTitle: ({ children }: React.PropsWithChildren) => <span>{children}</span>,
  TraceDescription: ({ children }: React.PropsWithChildren) => <span>{children}</span>,
}))
mock.module('@/lib/i18n', () => ({
  useTranslations: () => (key: string, values?: Record<string, unknown>) =>
    values ? `${key}:${JSON.stringify(values)}` : key,
}))
mock.module('streamdown', () => ({
  Streamdown: ({ children, components }: { children: React.ReactNode, components?: { p?: typeof paragraphRenderer } }) => {
    paragraphRenderer = components?.p
    return <div>{children}</div>
  },
}))

// Dynamic import is required: mock.module must be registered before the
// reasoning module binds its trace and markdown imports.
const { Reasoning, ReasoningContent, ReasoningTrigger } = await import('./reasoning')

globalThis.IS_REACT_ACT_ENVIRONMENT = true
// oxlint-disable-next-line typescript/no-redundant-type-constituents
let renderer: ReactTestRenderer | undefined

afterEach(() => {
  if (renderer) act(() => renderer.unmount())
  renderer = undefined
  paragraphRenderer = undefined
})

test('renders markdown paragraphs as divs when they contain images or block children', () => {
  act(() => {
    renderer = create(
      <Reasoning isStreaming>
        <ReasoningTrigger />
        <ReasoningContent>{'![x](https://example.test/x.png)'}</ReasoningContent>
      </Reasoning>
    )
  })

  expect(paragraphRenderer).toBeDefined()

  const withImageNode = paragraphRenderer!({
    children: 'caption',
    node: { children: [{ tagName: 'img' }] },
  }) as React.ReactElement
  expect(withImageNode.type).toBe('div')

  const withBlockChild = paragraphRenderer!({
    children: [React.createElement('div', { key: 'block' })],
    node: { children: [] },
  }) as React.ReactElement
  expect(withBlockChild.type).toBe('div')

  const plain = paragraphRenderer!({ children: 'plain text', node: { children: [] } }) as React.ReactElement
  expect(plain.type).toBe('p')
})
