import { afterEach, describe, expect, mock, test } from 'bun:test'
import * as React from 'react'
import { act, create, type ReactTestRenderer } from 'react-test-renderer'

import { MemberCardContent } from './member-card-content'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

mock.module('@/components/ui/button', () => ({
  Button: ({ children, ...props }: React.PropsWithChildren<Record<string, unknown>>) => (
    <button {...props}>{children}</button>
  ),
}))
mock.module('@/lib/utils', () => ({
  cn: (...values: unknown[]) => values.filter(Boolean).join(' '),
}))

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

function firstSpanOfText(renderer: ReactTestRenderer, text: string) {
  return renderer.root.findAll(
    node => typeof node.type === 'string' && node.props.children === text
  )[0]
}

describe('MemberCardContent', () => {
  test('shows initials and optional affiliation and status lines', () => {
    const renderer = render(
      <MemberCardContent
        name="alice"
        color="#123456"
        affiliation="Team One · owner"
        statusLine="Online"
        sendLabel="Send message"
        sendingLabel="Sending"
      />
    )

    expect(JSON.stringify(renderer.toJSON())).toContain('A')
    expect(JSON.stringify(renderer.toJSON())).toContain('Team One · owner')
    expect(JSON.stringify(renderer.toJSON())).toContain('Online')
    expect(JSON.stringify(renderer.toJSON())).toContain('#123456')
    expect(renderer.root.findAllByType('button')).toHaveLength(0)
  })

  test('prefers an avatar image and falls back to a question mark for empty names', () => {
    const withAvatar = render(
      <MemberCardContent name="Bob" avatarUrl="/avatar.png" sendLabel="Send" sendingLabel="Sending" />
    )
    const image = withAvatar.root.findByType('img')
    expect(image.props.src).toBe('/avatar.png')
    expect(image.props.alt).toBe('')

    const withoutName = render(
      <MemberCardContent name="" sendLabel="Send" sendingLabel="Sending" />
    )
    expect(JSON.stringify(withoutName.toJSON())).toContain('?')
  })

  test('shows the send action and forwards pointer and click handlers', () => {
    const onSend = mock(() => {})
    const onPointerEnter = mock(() => {})
    const onPointerLeave = mock(() => {})
    const renderer = render(
      <MemberCardContent
        name="Carol"
        canMessage
        sending={false}
        sendLabel="Send message"
        sendingLabel="Sending"
        onSend={onSend}
        onPointerEnter={onPointerEnter}
        onPointerLeave={onPointerLeave}
        className="extra"
      />
    )

    const button = renderer.root.findByType('button')
    expect(button.props['aria-label']).toBe('Send message')
    expect(button.props.title).toBe('Send message')
    expect(button.props.disabled).toBe(false)
    void act(() => button.props.onClick())
    expect(onSend).toHaveBeenCalledTimes(1)

    const row = renderer.root.findByType('div')
    expect(row.props.className).toContain('extra')
    act(() => {
      row.props.onPointerEnter({ type: 'pointerenter' })
      row.props.onPointerLeave({ type: 'pointerleave' })
    })
    expect(onPointerEnter).toHaveBeenCalledTimes(1)
    expect(onPointerLeave).toHaveBeenCalledTimes(1)
  })

  test('disables the send action and labels it while sending', () => {
    const renderer = render(
      <MemberCardContent
        name="Dan"
        canMessage
        sending
        sendLabel="Send message"
        sendingLabel="Sending"
      />
    )

    const button = renderer.root.findByType('button')
    expect(button.props.disabled).toBe(true)
    expect(button.props.title).toBe('Sending')
    expect(firstSpanOfText(renderer, 'Dan')).toBeDefined()
  })
})
