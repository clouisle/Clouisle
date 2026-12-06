import { expect, mock, test } from 'bun:test'

const Navigate = mock((props: { to: string; replace?: boolean }) => ({ type: 'Navigate', props }))

mock.module('react-router-dom', () => ({ Navigate }))

const { default: Home } = await import('./page')

test('redirects the root route to the application home', () => {
  const tree = Home()

  expect(tree.type).toBe(Navigate)
  expect(tree.props).toEqual({ to: '/app', replace: true })
})
