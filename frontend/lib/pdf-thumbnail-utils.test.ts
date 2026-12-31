import { afterAll, expect, mock, test } from 'bun:test'
import { Window } from 'happy-dom'
import {
  getPdfPageCount,
  loadPdfDocument,
  loadSharedPdfEngine,
  renderPdfThumbnailUrl,
  resolveEmbedPdfAssetsUrl,
  resolveEmbedPdfEncoderWorkerUrl,
  resolveEmbedPdfWorkerUrl,
  resolvePdfiumWasmUrl,
} from './pdf-thumbnail-utils'

const originalWindow = globalThis.window
const originalFetch = globalThis.fetch
const window = new Window({ url: 'http://localhost:3000/chat/1' })
Object.assign(globalThis, { window })

const page = { ref: 'page-0', size: { width: 100, height: 200 } }
let nextImageResult:
  | { source: { kind: 'bytes'; bytes: Uint8Array }; mimeType: string }
  | { source: { kind: 'url'; url: string }; mimeType: string } = {
  source: { kind: 'bytes', bytes: new Uint8Array([1, 2, 3]) },
  mimeType: 'image/png',
}

const renderImage = mock(async () => nextImageResult)
const document = {
  pages: {
    list: async () => ({ pageCount: 2, pages: [page, { ...page, ref: 'page-1' }] }),
  },
  page: () => ({ render: { image: renderImage } }),
}
const open = mock(async () => document)
const engine = { open }
let failNext = true

mock.module('@embedpdf/engine', () => ({
  localEngine: () => {
    if (failNext) {
      failNext = false
      throw new Error('engine failed')
    }
    return engine
  },
}))

const mockFetch = mock(async (url: string) => {
  if (url === 'blob:missing') {
    return new Response(null, { status: 404 })
  }
  return new Response(new Uint8Array([37, 80, 68, 70]), { status: 200 })
})
globalThis.fetch = mockFetch as unknown as typeof fetch

afterAll(() => {
  Object.assign(globalThis, { window: originalWindow })
  globalThis.fetch = originalFetch
})

test('resolves self-hosted embedpdf runtime asset URLs against the page origin', () => {
  expect(resolveEmbedPdfAssetsUrl()).toBe('http://localhost:3000/embedpdf/')
  expect(resolveEmbedPdfWorkerUrl()).toBe('http://localhost:3000/embedpdf/embedpdf-worker.js')
  expect(resolveEmbedPdfEncoderWorkerUrl()).toBe('http://localhost:3000/embedpdf/encoder-worker.js')
  expect(resolvePdfiumWasmUrl()).toBe('http://localhost:3000/embedpdf/embedpdf.wasm')
})

test('retries the engine after a rejected initialization', async () => {
  await expect(loadSharedPdfEngine()).rejects.toThrow('engine failed')
  await expect(loadSharedPdfEngine()).resolves.toBe(engine)
})

test('loads documents, caches them, and reads their page count', async () => {
  expect(await loadPdfDocument('blob:document')).toBe(document)
  expect(await getPdfPageCount('blob:document')).toBe(2)
  expect(open).toHaveBeenCalledTimes(1)
})

test('evicts failed document loads from cache', async () => {
  await expect(loadPdfDocument('blob:missing')).rejects.toThrow('Failed to fetch PDF (404): blob:missing')
})

test('renders thumbnail object URLs from bytes, returns remote URLs, and handles out-of-range pages', async () => {
  const originalCreateObjectURL = Object.getOwnPropertyDescriptor(globalThis.URL, 'createObjectURL')
  globalThis.URL.createObjectURL = mock(() => 'blob:thumbnail-url')

  try {
    nextImageResult = {
      source: { kind: 'bytes', bytes: new Uint8Array([1, 2, 3]) },
      mimeType: 'image/png',
    }
    expect(
      await renderPdfThumbnailUrl({
        pageIndex: 0,
        width: 92,
        dpr: 2,
        url: 'blob:document',
      })
    ).toBe('blob:thumbnail-url')
    expect(renderImage).toHaveBeenCalledWith({
      format: 'png',
      includeAnnotations: true,
      viewport: { kind: 'scale', scale: (92 / 100) * 2 },
    })

    nextImageResult = {
      source: { kind: 'url', url: 'https://cdn.example/thumb.png' },
      mimeType: 'image/png',
    }
    expect(
      await renderPdfThumbnailUrl({
        pageIndex: 1,
        width: 92,
        url: 'blob:document',
      })
    ).toBe('https://cdn.example/thumb.png')

    expect(
      await renderPdfThumbnailUrl({
        pageIndex: 99,
        width: 92,
        url: 'blob:document',
      })
    ).toBeNull()
  } finally {
    if (originalCreateObjectURL) {
      Object.defineProperty(globalThis.URL, 'createObjectURL', originalCreateObjectURL)
    }
  }
})
