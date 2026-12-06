import { describe, expect, test } from 'bun:test'
import React from 'react'
import ColslandLayout from './layout'

describe('ColslandLayout', () => {
  test('renders its children unchanged', () => {
    const child = React.createElement('span', null, 'colsland child')
    expect(ColslandLayout({ children: child })).toBe(child)
  })
})