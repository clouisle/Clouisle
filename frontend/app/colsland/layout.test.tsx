import { describe, expect, test } from 'bun:test'
import React from 'react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { act, create } from '@/test-utils/rtl-renderer'
import type { ReactTestRenderer } from '../../test-utils/rtl-renderer'
import ColslandLayout from './layout'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

describe('ColslandLayout', () => {
  test('renders the matched child route', () => {
    let renderer: ReactTestRenderer | undefined
    act(() => {
      renderer = create(
        <MemoryRouter initialEntries={['/colsland']}>
          <Routes>
            <Route element={<ColslandLayout />}>
              <Route path="/colsland" element={<span>colsland child</span>} />
            </Route>
          </Routes>
        </MemoryRouter>,
      )
    })

    expect(renderer!.root.findAllByType('span')[0]?.children).toEqual(['colsland child'])
    act(() => renderer!.unmount())
  })
})
