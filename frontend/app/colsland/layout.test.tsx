import { describe, expect, test } from 'bun:test'
import React from 'react'
import ColslandLayout, { viewport } from './layout'

describe('ColslandLayout', () => {
  test('exports the mobile-friendly viewport settings', () => {
    expect(viewport).toEqual({
      width: 'device-width',
      initialScale: 1,
      interactiveWidget: 'resizes-content',
    })
  })

  test('renders its children unchanged', () => {
    const child = React.createElement('span', null, 'colsland child')
    expect(ColslandLayout({ children: child })).toBe(child)
  })
})
