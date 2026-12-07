import { afterEach, describe, expect, test } from 'bun:test'
import * as React from 'react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'

import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'
import Link from './link'
import Image from './image'
import dynamic from './dynamic'
import { useParams, usePathname, useRouter, useSearchParams } from './navigation'
import { setBaseDocumentMetadata, useDocumentMetadata } from './document-title'

const renderers: Array<{ unmount(): void }> = []

afterEach(() => {
  for (const renderer of renderers.splice(0)) act(() => renderer.unmount())
})

function render(element: React.ReactNode) {
  let renderer!: ReactTestRenderer
  act(() => { renderer = create(element) })
  renderers.push(renderer)
  return renderer
}

function NavigationProbe() {
  const router = useRouter()
  const pathname = usePathname()
  const searchParams = useSearchParams()
  const params = useParams<{ id: string }>()

  return (
    <div>
      <span data-pathname>{pathname}</span>
      <span data-query>{searchParams.get('q') ?? ''}</span>
      <span data-id>{params.id}</span>
      <button onClick={() => router.push('/app/kb/99?q=next')}>push</button>
      <button onClick={() => router.replace('/app/kb/100')}>replace</button>
      <button onClick={() => router.back()}>back</button>
    </div>
  )
}

describe('navigation adapter', () => {
  test('exposes location, query, params and imperative navigation', () => {
    const view = render(
      <MemoryRouter initialEntries={['/app/kb/42?q=hello']}>
        <Routes>
          <Route path="/app/kb/:id" element={<NavigationProbe />} />
        </Routes>
      </MemoryRouter>,
    )

    expect(view.root.findByProps({ 'data-pathname': true }).children).toEqual(['/app/kb/42'])
    expect(view.root.findByProps({ 'data-query': true }).children).toEqual(['hello'])
    expect(view.root.findByProps({ 'data-id': true }).children).toEqual(['42'])

    act(() => view.root.findAllByType('button')[0].props.onClick())
    expect(view.root.findByProps({ 'data-pathname': true }).children).toEqual(['/app/kb/99'])
    expect(view.root.findByProps({ 'data-query': true }).children).toEqual(['next'])

    act(() => view.root.findAllByType('button')[2].props.onClick())
    expect(view.root.findByProps({ 'data-pathname': true }).children).toEqual(['/app/kb/42'])
  })
})

describe('link adapter', () => {
  test('renders a plain anchor outside a router and a router link inside one', () => {
    const standalone = render(<Link href="/app/kb/1">open</Link>)
    expect(standalone.root.findByType('a').props.href).toBe('/app/kb/1')

    const routed = render(
      <MemoryRouter initialEntries={['/app']}>
        <Link href="/app/kb/2">open</Link>
      </MemoryRouter>,
    )
    expect(routed.root.findByType('a').props.href).toBe('/app/kb/2')

    const objectHref = render(
      <Link href={{ pathname: '/app/kb/3', search: '?q=1', hash: '#top' }}>open</Link>,
    )
    expect(objectHref.root.findByType('a').props.href).toBe('/app/kb/3?q=1#top')
  })
})

describe('image adapter', () => {
  test('maps fill and intrinsic dimensions to image attributes', () => {
    const filled = render(<Image src="/logo.png" alt="logo" fill className="cover" />)
    const fillImage = filled.root.findByType('img')
    expect(fillImage.props.src).toBe('/logo.png')
    expect(fillImage.props.className).toBe('cover')
    expect((fillImage.props.style as React.CSSProperties).position).toBe('absolute')

    const sized = render(<Image src={{ src: '/icon.png' }} alt="icon" width={24} height={24} priority />)
    const sizedImage = sized.root.findByType('img')
    expect(sizedImage.props.src).toBe('/icon.png')
    expect(sizedImage.props.width).toBe(24)
    expect(sizedImage.props.loading).toBe('eager')
  })
})

describe('dynamic adapter', () => {
  test('shows the loading fallback until the module resolves', async () => {
    const Lazy = dynamic(async () => ({ default: () => <span>loaded</span> }), {
      loading: () => <span>loading</span>,
    })
    const view = render(<Lazy />)
    expect(view.root.findByType('span').children).toEqual(['loading'])

    await act(async () => { await Promise.resolve() })
    expect(view.root.findByType('span').children).toEqual(['loaded'])
  })

  test('wraps forwardRef components returned directly by the loader', async () => {
    const Forwarded = React.forwardRef<HTMLSpanElement, { label: string }>(
      function Forwarded({ label }, ref) {
        return <span ref={ref}>{label}</span>
      },
    )
    const Lazy = dynamic(async () => Forwarded)
    const view = render(<Lazy label="pdf" />)

    await act(async () => { await Promise.resolve() })
    expect(view.root.findByType('span').children).toEqual(['pdf'])
  })
})

describe('document metadata', () => {
  test('keeps route metadata over late site metadata and restores the base on unmount', () => {
    function MetadataProbe() {
      useDocumentMetadata({ title: 'Agent tab', description: 'Agent description' })
      return null
    }

    setBaseDocumentMetadata('Clouisle - Admin', 'Site description')
    expect(document.title).toBe('Clouisle - Admin')

    const view = render(<MetadataProbe />)
    expect(document.title).toBe('Agent tab')
    expect(document.querySelector('meta[name="description"]')?.getAttribute('content')).toBe('Agent description')

    setBaseDocumentMetadata('Clouisle - Console', 'Updated site description')
    expect(document.title).toBe('Agent tab')

    act(() => view.unmount())
    expect(document.title).toBe('Clouisle - Console')
    expect(document.querySelector('meta[name="description"]')?.getAttribute('content')).toBe('Updated site description')
  })
})
