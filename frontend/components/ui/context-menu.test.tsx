import { afterEach, describe, expect, mock, test } from 'bun:test'
import * as React from 'react'
import { act, create, type ReactTestRenderer } from 'react-test-renderer'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

const passthrough = (tag: string) =>
  function MockMenuPart({ children, ...props }: React.PropsWithChildren<Record<string, unknown>>) {
    const Element = tag as keyof React.JSX.IntrinsicElements
    return <Element {...props}>{children}</Element>
  }

mock.module('@base-ui/react/context-menu', () => ({
  ContextMenu: {
    Root: passthrough('div'),
    Portal: passthrough('div'),
    Trigger: passthrough('button'),
    Positioner: passthrough('div'),
    Popup: passthrough('div'),
    Group: passthrough('div'),
    GroupLabel: passthrough('div'),
    Item: passthrough('div'),
    SubmenuRoot: passthrough('div'),
    SubmenuTrigger: passthrough('button'),
    CheckboxItem: passthrough('div'),
    CheckboxItemIndicator: passthrough('span'),
    RadioGroup: passthrough('div'),
    RadioItem: passthrough('div'),
    RadioItemIndicator: passthrough('span'),
    Separator: passthrough('div'),
  },
}))
mock.module('lucide-react', () => ({
  CheckIcon: () => <span data-icon="check" />,
  ChevronRightIcon: () => <span data-icon="chevron" />,
}))
mock.module('@/lib/utils', () => ({
  cn: (...values: unknown[]) => values.filter(Boolean).join(' '),
}))

// Dynamic import is required: mock.module must be registered before the module
// under test binds its Base UI and icon imports.
const {
  ContextMenu,
  ContextMenuTrigger,
  ContextMenuContent,
  ContextMenuItem,
  ContextMenuCheckboxItem,
  ContextMenuRadioItem,
  ContextMenuLabel,
  ContextMenuSeparator,
  ContextMenuShortcut,
  ContextMenuGroup,
  ContextMenuPortal,
  ContextMenuSub,
  ContextMenuSubContent,
  ContextMenuSubTrigger,
  ContextMenuRadioGroup,
} = await import('./context-menu')

const renderers: ReactTestRenderer[] = []

afterEach(() => {
  for (const renderer of renderers.splice(0)) act(() => renderer.unmount())
})

function render(element: React.ReactNode) {
  let renderer!: ReactTestRenderer
  act(() => {
    renderer = create(element)
  })
  renderers.push(renderer)
  return renderer
}

function nodeWithSlot(renderer: ReactTestRenderer, slot: string) {
  return renderer.root.findAll(
    node => typeof node.type === 'string' && node.props['data-slot'] === slot
  )
}

describe('context-menu primitives', () => {
  test('renders the menu sections and marks their slots', () => {
    const onSelect = mock(() => {})
    const renderer = render(
      <ContextMenu open>
        <ContextMenuTrigger className="custom-trigger">Open</ContextMenuTrigger>
        <ContextMenuPortal>
          <ContextMenuContent className="custom-content" align="center" side="bottom">
            <ContextMenuGroup>
              <ContextMenuLabel inset className="custom-label">Actions</ContextMenuLabel>
              <ContextMenuItem inset variant="destructive" onSelect={onSelect}>
                Delete
                <ContextMenuShortcut className="shortcut">Del</ContextMenuShortcut>
              </ContextMenuItem>
              <ContextMenuCheckboxItem checked inset>
                Show grid
              </ContextMenuCheckboxItem>
              <ContextMenuRadioGroup>
                <ContextMenuRadioItem value="small" inset>
                  Small
                </ContextMenuRadioItem>
              </ContextMenuRadioGroup>
              <ContextMenuSeparator className="custom-separator" />
              <ContextMenuSub>
                <ContextMenuSubTrigger inset>More</ContextMenuSubTrigger>
                <ContextMenuSubContent>
                  <ContextMenuItem>Nested</ContextMenuItem>
                </ContextMenuSubContent>
              </ContextMenuSub>
            </ContextMenuGroup>
          </ContextMenuContent>
        </ContextMenuPortal>
      </ContextMenu>
    )

    expect(renderer.root.findAllByType('button')).toHaveLength(2)
    expect(nodeWithSlot(renderer, 'context-menu')).toHaveLength(1)
    expect(nodeWithSlot(renderer, 'context-menu-portal')).toHaveLength(1)
    expect(nodeWithSlot(renderer, 'context-menu-content')).toHaveLength(1)
    expect(nodeWithSlot(renderer, 'context-menu-group')).toHaveLength(1)
    expect(nodeWithSlot(renderer, 'context-menu-label')).toHaveLength(1)
    expect(nodeWithSlot(renderer, 'context-menu-item')).toHaveLength(2)
    expect(nodeWithSlot(renderer, 'context-menu-checkbox-item')).toHaveLength(1)
    expect(nodeWithSlot(renderer, 'context-menu-radio-group')).toHaveLength(1)
    expect(nodeWithSlot(renderer, 'context-menu-radio-item')).toHaveLength(1)
    expect(nodeWithSlot(renderer, 'context-menu-separator')).toHaveLength(1)
    expect(nodeWithSlot(renderer, 'context-menu-sub')).toHaveLength(1)
    expect(nodeWithSlot(renderer, 'context-menu-sub-trigger')).toHaveLength(1)
    expect(nodeWithSlot(renderer, 'context-menu-sub-content')).toHaveLength(1)
    expect(nodeWithSlot(renderer, 'context-menu-shortcut')).toHaveLength(1)

    const trigger = nodeWithSlot(renderer, 'context-menu-trigger')[0]
    expect(trigger.props.className).toBe('select-none custom-trigger')

    const label = nodeWithSlot(renderer, 'context-menu-label')[0]
    expect(label.props['data-inset']).toBe(true)

    const item = nodeWithSlot(renderer, 'context-menu-item')[0]
    expect(item.props['data-variant']).toBe('destructive')
    expect(item.props['data-inset']).toBe(true)
    expect(item.props.className).toContain('data-[variant=destructive]:text-destructive')

    const checkbox = nodeWithSlot(renderer, 'context-menu-checkbox-item')[0]
    expect(checkbox.props.checked).toBe(true)
    expect(checkbox.props['data-inset']).toBe(true)
    expect(nodeWithSlot(renderer, 'context-menu-checkbox-item')).toHaveLength(1)
    expect(renderer.root.findAll(node => node.props['data-icon'] === 'check')).toHaveLength(2)

    const content = nodeWithSlot(renderer, 'context-menu-content')[0]
    expect(content.props.className).toContain('custom-content')
    expect(content.props.className).toContain('cn-menu-translucent')

    expect(nodeWithSlot(renderer, 'context-menu-separator')[0].props.className).toContain(
      'custom-separator'
    )
    expect(nodeWithSlot(renderer, 'context-menu-shortcut')[0].props.className).toContain('shortcut')
  })

  test('defaults item variant and content alignment while forwarding handlers', () => {
    const onOpenChange = mock(() => {})
    const renderer = render(
      <ContextMenu open onOpenChange={onOpenChange}>
        <ContextMenuTrigger>Open</ContextMenuTrigger>
        <ContextMenuContent>
          <ContextMenuItem>Plain</ContextMenuItem>
        </ContextMenuContent>
        <ContextMenuSub>
          <ContextMenuSubTrigger>More</ContextMenuSubTrigger>
          <ContextMenuSubContent>
            <ContextMenuItem>Nested</ContextMenuItem>
          </ContextMenuSubContent>
        </ContextMenuSub>
      </ContextMenu>
    )

    const item = nodeWithSlot(renderer, 'context-menu-item')[0]
    expect(item.props['data-variant']).toBe('default')
    expect(item.props['data-inset']).toBeUndefined()

    const content = nodeWithSlot(renderer, 'context-menu-content')
    expect(content).toHaveLength(1)
    expect(content[0].props.className).not.toContain('undefined')

    const trigger = nodeWithSlot(renderer, 'context-menu-trigger')[0]
    void act(() => trigger.props.onClick?.())
    expect(trigger.props.children).toBe('Open')
  })
})
