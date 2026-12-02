import { afterEach, expect, mock, test } from 'bun:test'
import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'

mock.module('@/lib/i18n', () => ({ useTranslations: () => (key: string) => key }))
mock.module('react-router-dom', () => ({ useRouteError: () => new Error('boom') }))
mock.module('@/components/ui/button', () => ({
  Button: (props: React.ComponentProps<'button'>) => <button {...props} />,
}))
mock.module('lucide-react', () => ({
  Loader2: (props: React.ComponentProps<'svg'>) => <svg data-loader="" {...props} />,
}))

// Dynamic import: mock.module() registrations above must take effect first.
const { RouteErrorFallback } = await import('./route-error-fallback')
const { RouteLoadingFallback } = await import('./route-loading-fallback')

const renderers: ReactTestRenderer[] = []
afterEach(() => {
  for (const renderer of renderers.splice(0)) act(() => renderer.unmount())
})

test('route error fallback renders the load failure and retry control', () => {
  const error = mock(() => {})
  const originalError = console.error
  console.error = error

  try {
    let renderer!: ReactTestRenderer
    act(() => { renderer = create(<RouteErrorFallback />) })
    renderers.push(renderer)

    expect(renderer.root.findByProps({ role: 'alert' })).toBeDefined()
    expect(renderer.root.findByType('h1').children).toEqual(['loadFailed'])
    expect(error).toHaveBeenCalled()

    expect(renderer.root.findByType('button').children).toEqual(['retry'])
  } finally {
    console.error = originalError
  }
})

test('route loading fallback renders a spinner', () => {
  let renderer!: ReactTestRenderer
  act(() => { renderer = create(<RouteLoadingFallback />) })
  renderers.push(renderer)

  expect(renderer.root.findByProps({ 'data-loader': '' }).props.className).toContain('animate-spin')
})
