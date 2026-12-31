import { afterEach, describe, expect, test } from 'bun:test'
import React from 'react'
import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'
import { ScrollFade, scrollFadeClassName } from './scroll-fade'

// oxlint-disable-next-line typescript/no-redundant-type-constituents
let renderer: ReactTestRenderer | undefined

afterEach(() => {
  if (renderer) act(() => renderer!.unmount())
  renderer = undefined
})

describe('ScrollFade', () => {
  test('maps each axis to its scroll-fade class', () => {
    expect(scrollFadeClassName()).toBe('scroll-fade-y')
    expect(scrollFadeClassName('x')).toBe('scroll-fade-x')
    expect(scrollFadeClassName('both')).toBe('scroll-fade-xy')
  })

  test('renders a div with axis metadata and merged scroll classes', () => {
    act(() => {
      renderer = create(
        <ScrollFade axis="both" className="overflow-auto custom" data-testid="fade" />,
      )
    })

    const node = document.querySelector('[data-testid="fade"]')!
    expect(node.tagName).toBe('DIV')
    expect(node.className).toContain('scroll-fade-xy')
    expect(node.className).toContain('overflow-auto')
    expect(node.className).toContain('custom')
    expect(node.getAttribute('data-slot')).toBe('scroll-fade')
    expect(node.getAttribute('data-axis')).toBe('both')
  })

  test('defaults to the vertical fade', () => {
    act(() => {
      renderer = create(<ScrollFade data-testid="default-fade" />)
    })

    const node = document.querySelector('[data-testid="default-fade"]')!
    expect(node.className).toContain('scroll-fade-y')
    expect(node.getAttribute('data-axis')).toBe('y')
  })
})
