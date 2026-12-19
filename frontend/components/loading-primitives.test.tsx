import { expect, test } from 'bun:test'
import { renderToStaticMarkup } from 'react-dom/server'

import { FullPageLoader } from './full-page-loader'
import { TableSkeletonRows } from './table-skeleton-rows'

test('FullPageLoader renders ThinkingLoader and optional children', () => {
  const html = renderToStaticMarkup(
    <FullPageLoader className="min-h-0">
      <span>Loading...</span>
    </FullPageLoader>
  )

  expect(html).toContain('thinking-loader')
  expect(html).toContain('min-h-0')
  expect(html).toContain('Loading...')
})

test('TableSkeletonRows renders requested row and column counts', () => {
  const html = renderToStaticMarkup(
    <table>
      <tbody>
        <TableSkeletonRows columns={4} rows={3} />
      </tbody>
    </table>
  )

  const rowMatches = html.match(/<tr/g) ?? []
  const cellMatches = html.match(/<td/g) ?? []
  const skeletonMatches = html.match(/data-slot="skeleton"/g) ?? []

  expect(rowMatches.length).toBe(3)
  expect(cellMatches.length).toBe(12)
  expect(skeletonMatches.length).toBe(12)
})
