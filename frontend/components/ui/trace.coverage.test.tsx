import { expect, test } from 'bun:test'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'

import { Trace, TraceDescription, TraceIcon, TraceLine, TraceTitle } from './trace'

test('renders every trace line primitive with its slot and status', () => {
  const html = renderToStaticMarkup(
    <Trace className="custom-trace">
      <TraceLine status="error" className="custom-line">
        <TraceIcon>icon</TraceIcon>
        <TraceTitle>Title</TraceTitle>
        <TraceDescription>42ms</TraceDescription>
      </TraceLine>
    </Trace>,
  )

  expect(html).toContain('data-slot="trace"')
  expect(html).toContain('custom-trace')
  expect(html).toContain('data-slot="trace-line"')
  expect(html).toContain('data-status="error"')
  expect(html).toContain('data-slot="trace-icon"')
  expect(html).toContain('data-slot="trace-title"')
  expect(html).toContain('data-slot="trace-description"')
  expect(html).toContain('42ms')
})
