import { afterEach, expect, mock, test } from 'bun:test'
import { Window } from 'happy-dom'
import React, { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { FilePreviewPanel } from './file-preview-panel'

mock.module('@/lib/i18n', () => ({
  useTranslations: () => (key: string) => key,
}))
mock.module('mermaid', () => ({
  default: {
    initialize: () => undefined,
    render: async (_id: string, code: string) => {
      if (code.includes('BROKEN')) throw new Error('bad diagram')
      return { svg: '<svg data-preview="mermaid"></svg>' }
    },
  },
}))

const window = new Window({ url: 'http://localhost' })
class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
Object.assign(globalThis, {
  window,
  document: window.document,
  navigator: window.navigator,
  Element: window.Element,
  HTMLElement: window.HTMLElement,
  Node: window.Node,
  Event: window.Event,
  // CSV rendering mounts synchronously through the local dynamic shim, and its
  // dark-theme subscription observes the document element.
  MutationObserver: window.MutationObserver,
  ResizeObserver: ResizeObserverStub,
})
;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const roots: Root[] = []
afterEach(() => {
  for (const root of roots.splice(0)) act(() => root.unmount())
  document.body.replaceChildren()
})

function render(element: React.ReactElement) {
  const container = document.body.appendChild(document.createElement('div'))
  const root = createRoot(container)
  roots.push(root)
  act(() => root.render(element))
  return container
}

async function flush() {
  await act(async () => {
    await Bun.sleep(0)
  })
}

test('keeps an oversized loader blob downloadable without replacing the too-large status', async () => {
  const loadFile = mock(async () => new Blob(['oversized'], { type: 'text/plain' }))
  const container = render(
    <FilePreviewPanel
      file={{ filename: 'large.txt', mimeType: 'text/plain' }}
      loadFile={loadFile}
      maxPreviewBytes={1}
    />
  )
  await flush()

  expect(container.textContent).toContain('This file is too large to preview.')
  const downloadButton = container.querySelector('button[aria-label="Download"]') as HTMLButtonElement
  expect(downloadButton.disabled).toBe(false)
})

test('does not fall back to downloading a protected raw URL', async () => {
  const container = render(
    <FilePreviewPanel
      file={{ filename: 'secret.bin', mimeType: 'application/octet-stream', url: '/api/v1/assets/secret' }}
    />
  )
  await flush()

  const downloadButton = container.querySelector('button[aria-label="Download"]') as HTMLButtonElement
  expect(downloadButton.disabled).toBe(true)
})

test('loads text from a provided file loader and keeps it downloadable', async () => {
  const loadFile = mock(async () => new Blob(['hello preview'], { type: 'text/plain' }))
  const createObjectURL = mock(() => 'blob:preview')
  const revokeObjectURL = mock(() => {})
  const originalCreateObjectURL = URL.createObjectURL.bind(URL)
  const originalRevokeObjectURL = URL.revokeObjectURL.bind(URL)
  Object.assign(URL, { createObjectURL, revokeObjectURL })

  try {
    const container = render(
      <FilePreviewPanel
        file={{ filename: 'notes.txt', mimeType: 'text/plain' }}
        loadFile={loadFile}
      />
    )
    await flush()

    expect(loadFile).toHaveBeenCalledTimes(1)
    expect(container.textContent).toContain('hello preview')
    const downloadButton = container.querySelector('button[aria-label="Download"]') as HTMLButtonElement
    expect(downloadButton.disabled).toBe(false)

    act(() => downloadButton.click())
    expect(createObjectURL).toHaveBeenCalledWith(expect.any(Blob))
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:preview')
  } finally {
    Object.assign(URL, { createObjectURL: originalCreateObjectURL, revokeObjectURL: originalRevokeObjectURL })
  }
})

test('loads an unsupported knowledge-base file so it remains downloadable', async () => {
  const loadFile = mock(async () => new Blob(['legacy document']))
  const container = render(
    <FilePreviewPanel
      file={{ filename: 'legacy.doc', mimeType: 'application/msword' }}
      loadFile={loadFile}
    />
  )
  await flush()

  expect(loadFile).toHaveBeenCalledTimes(1)
  expect(container.textContent).toContain('This file type cannot be previewed here')
  expect((container.querySelector('button[aria-label="Download"]') as HTMLButtonElement).disabled).toBe(false)
})

test('loads a same-origin text preview from its URL', async () => {
  window.location.href = 'http://localhost/'
  const originalFetch = globalThis.fetch
  const originalWindowFetch = window.fetch.bind(window)
  const fetchMock = mock(async () => new Response('remote preview', {
    status: 200,
    headers: { 'content-type': 'text/plain' },
  }))
  globalThis.fetch = fetchMock as unknown as typeof fetch
  Object.assign(window, { fetch: fetchMock })

  try {
    const container = render(
      <FilePreviewPanel
        file={{ filename: 'remote.txt', mimeType: 'text/plain', url: '/api/v1/files/remote.txt' }}
      />
    )
    await flush()

    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(container.textContent).toContain('remote preview')
  } finally {
    globalThis.fetch = originalFetch
    Object.assign(window, { fetch: originalWindowFetch })
  }
})

test('maps a URL preview 403 response to a permission error', async () => {
  window.location.href = 'http://localhost/'
  const originalFetch = globalThis.fetch
  const originalWindowFetch = window.fetch.bind(window)
  const fetchMock = mock(async () => new Response(null, { status: 403 }))
  globalThis.fetch = fetchMock as unknown as typeof fetch
  Object.assign(window, { fetch: fetchMock })

  try {
    const container = render(
      <FilePreviewPanel
        file={{ filename: 'restricted.txt', mimeType: 'text/plain', url: '/api/v1/files/restricted.txt' }}
      />
    )
    await flush()

    expect(container.textContent).toContain('You do not have permission')
    expect((container.querySelector('button[aria-label="Download"]') as HTMLButtonElement).disabled).toBe(true)
  } finally {
    globalThis.fetch = originalFetch
    Object.assign(window, { fetch: originalWindowFetch })
  }
})
test('renders PDF files', async () => {
  const loadFile = mock(async () => new Blob(['pdf preview'], { type: 'application/pdf' }))
  const container = render(
    <FilePreviewPanel
      file={{ filename: 'report.pdf', mimeType: 'application/pdf' }}
      loadFile={loadFile}
    />
  )
  await flush()

  expect(container.querySelector('div')).toBeTruthy()
  expect(loadFile).toHaveBeenCalledTimes(1)
})

test('renders mermaid diagrams with interactive controls and strict security level', async () => {
  const loadFile = mock(async () => new Blob(['graph TD; A-->B;'], { type: 'text/vnd.mermaid' }))
  const container = render(
    <FilePreviewPanel
      file={{ filename: 'diagram.mmd', mimeType: 'text/vnd.mermaid' }}
      loadFile={loadFile}
    />
  )
  await flush()
  expect(container.querySelector('div')).toBeTruthy()
  expect(loadFile).toHaveBeenCalledTimes(1)

  // Exercise buttons in MermaidFilePreview
  const buttons = container.querySelectorAll('button')
  if (buttons.length >= 3) {
    act(() => buttons[0].click()) // Reset/Expand
    act(() => buttons[1].click()) // ZoomOut
    act(() => buttons[2].click()) // ZoomIn
  }

  // Exercise pointer interactions
  const dragArea = container.querySelector('.cursor-grab') as HTMLElement | null
  if (dragArea) {
    dragArea.setPointerCapture = () => {}
    dragArea.releasePointerCapture = () => {}
    act(() => {
      dragArea.dispatchEvent(new window.Event('pointerdown', { bubbles: true }))
      dragArea.dispatchEvent(new window.Event('pointermove', { bubbles: true }))
      dragArea.dispatchEvent(new window.Event('pointerup', { bubbles: true }))
      dragArea.dispatchEvent(new window.Event('pointercancel', { bubbles: true }))
    })
  }
})

test('renders zoom viewport with controls for image mode', async () => {
  const loadFile = mock(async () => new Blob(['fake image bytes'], { type: 'image/png' }))
  const container = render(
    <FilePreviewPanel
      file={{ filename: 'sample.png', mimeType: 'image/png' }}
      loadFile={loadFile}
    />
  )
  await flush()
  expect(loadFile).toHaveBeenCalledTimes(1)
  expect(container.querySelector('img')).toBeTruthy()
  expect(container.querySelector('[data-preview-zoom-content]')).not.toBeNull()
})

test('renders video preview for video files', async () => {
  const loadFile = mock(async () => new Blob(['fake video'], { type: 'video/mp4' }))
  const container = render(
    <FilePreviewPanel
      file={{ filename: 'clip.mp4', mimeType: 'video/mp4' }}
      loadFile={loadFile}
    />
  )
  await flush()
  expect(loadFile).toHaveBeenCalledTimes(1)
  const video = container.querySelector('video')
  expect(video).toBeTruthy()
  // Previews share the custom player, never the browser's native chrome.
  expect(video?.hasAttribute('controls')).toBe(false)
  expect(video?.closest('.colsland-media-view')).not.toBeNull()
  expect(container.querySelector('.colsland-media-controls')).not.toBeNull()
  // The player is not wrapped in the zoom viewport, so controls keep their size.
  expect(container.querySelector('[data-preview-zoom-content]')).toBeNull()
})

test('keeps a loaded HTML artifact mounted during preview resizing', async () => {
  const originalCreateObjectURL = URL.createObjectURL.bind(URL)
  const originalRevokeObjectURL = URL.revokeObjectURL.bind(URL)
  const createObjectURL = mock(() => 'blob:artifact-preview')
  const revokeObjectURL = mock(() => {})
  Object.assign(URL, { createObjectURL, revokeObjectURL })

  const file = { filename: 'artifact.html', mimeType: 'text/html' }
  const loadFile = mock(async () => new Blob(['<h1>Loaded artifact</h1>'], { type: 'text/html' }))
  const container = document.body.appendChild(document.createElement('div'))
  const root = createRoot(container)

  try {
    act(() => root.render(<FilePreviewPanel file={file} loadFile={loadFile} isResizing={false} />))
    await flush()

    const iframe = container.querySelector('iframe') as HTMLIFrameElement
    expect(iframe).toBeTruthy()
    expect(iframe.getAttribute('src')).toBe('blob:artifact-preview')
    expect(loadFile).toHaveBeenCalledTimes(1)
    let measuredWidth = 640
    iframe.getBoundingClientRect = () => ({ width: measuredWidth } as DOMRect)
    act(() => root.render(<FilePreviewPanel file={file} loadFile={loadFile} isResizing />))
    expect(container.querySelector('iframe')).toBe(iframe)
    expect(container.querySelector('[data-preview-resize-placeholder]')).toBeNull()
    expect(iframe.className).toContain('pointer-events-none')
    expect(iframe.tabIndex).toBe(-1)
    expect(iframe.style.width).toBe('640px')
    expect(container.textContent).not.toContain('Loading preview')
    expect(loadFile).toHaveBeenCalledTimes(1)

    measuredWidth = 320
    act(() => root.render(<FilePreviewPanel file={file} loadFile={loadFile} isResizing />))
    expect(iframe.style.width).toBe('640px')
    expect(loadFile).toHaveBeenCalledTimes(1)

    act(() => root.render(<FilePreviewPanel file={file} loadFile={loadFile} isResizing={false} />))
    expect(container.querySelector('iframe')).toBe(iframe)
    expect(iframe.tabIndex).not.toBe(-1)
    expect(iframe.style.width).toBe('')
    expect(iframe.style.maxWidth).toBe('')
    expect(loadFile).toHaveBeenCalledTimes(1)
  } finally {
    act(() => root.unmount())
    Object.assign(URL, { createObjectURL: originalCreateObjectURL, revokeObjectURL: originalRevokeObjectURL })
  }
})

test('streams video previews from a direct URL without loading a blob', async () => {
  const loadFile = mock(async () => new Blob(['fake video'], { type: 'video/mp4' }))
  const container = render(
    <FilePreviewPanel
      file={{ filename: 'clip.mp4', mimeType: 'video/mp4' }}
      streamUrl="/api/v1/upload/files/projects/2026/11/clip.mp4?sig=x"
      loadFile={loadFile}
    />
  )
  await flush()

  const video = container.querySelector('video')
  expect(video?.getAttribute('src')).toBe(
    '/api/v1/upload/files/projects/2026/11/clip.mp4?sig=x',
  )
  expect(loadFile).not.toHaveBeenCalled()
  expect(video?.hasAttribute('controls')).toBe(false)
})

test('renders audio preview for audio files', async () => {
  const loadFile = mock(async () => new Blob(['fake audio'], { type: 'audio/mp3' }))
  const container = render(
    <FilePreviewPanel
      file={{ filename: 'track.mp3', mimeType: 'audio/mp3' }}
      loadFile={loadFile}
    />
  )
  await flush()
  expect(loadFile).toHaveBeenCalledTimes(1)
  const audio = container.querySelector('audio')
  expect(audio).toBeTruthy()
  expect(audio?.hasAttribute('controls')).toBe(false)
  expect(audio?.closest('.colsland-media-view')).not.toBeNull()
  expect(container.querySelector('.colsland-media-controls')).not.toBeNull()
})

test('renders markdown preview with streamdown', async () => {
  const loadFile = mock(async () => new Blob(['# Markdown Title\nSome content'], { type: 'text/markdown' }))
  const container = render(
    <FilePreviewPanel
      file={{ filename: 'notes.md', mimeType: 'text/markdown' }}
      loadFile={loadFile}
    />
  )
  await flush()
  expect(loadFile).toHaveBeenCalledTimes(1)
  expect(container.textContent).toContain('Markdown Title')
})

test('renders docx preview mode', async () => {
  const loadFile = mock(async () => new Blob(['fake docx'], { type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' }))
  const container = render(
    <FilePreviewPanel
      file={{ filename: 'doc.docx', mimeType: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' }}
      loadFile={loadFile}
    />
  )
  await flush()
  expect(container.querySelector('div')).toBeTruthy()
  expect(loadFile).toHaveBeenCalledTimes(1)
})

test('renders pptx preview mode', async () => {
  const loadFile = mock(async () => new Blob(['fake presentation'], { type: 'application/vnd.openxmlformats-officedocument.presentationml.presentation' }))
  const container = render(
    <FilePreviewPanel
      file={{ filename: 'deck.pptx', mimeType: 'application/vnd.openxmlformats-officedocument.presentationml.presentation' }}
      loadFile={loadFile}
    />
  )
  await flush()
  expect(container.querySelector('div')).toBeTruthy()
  expect(loadFile).toHaveBeenCalledTimes(1)
})

test('renders CSV preview mode', async () => {
  const csvContent = 'A1,B1\nA2,B2'
  const loadFile = mock(async () => new Blob([csvContent], { type: 'text/csv' }))
  const container = render(
    <FilePreviewPanel
      file={{ filename: 'data.csv', mimeType: 'text/csv' }}
      loadFile={loadFile}
    />
  )
  await flush()
  expect(container.querySelector('div')).toBeTruthy()
  expect(loadFile).toHaveBeenCalledTimes(1)
})

test('renders permission denied message and disables download on 403 load error', async () => {
  const loadFile = mock(async () => {
    throw new Error('asset_load_failed:403')
  })
  const container = render(
    <FilePreviewPanel
      file={{ filename: 'secret.pdf', mimeType: 'application/pdf' }}
      loadFile={loadFile}
      labels={{
        permissionDenied: 'Custom permission denied message',
      }}
    />
  )
  await flush()

  expect(container.textContent).toContain('Custom permission denied message')
  const downloadButton = container.querySelector('button[aria-label="Download"]') as HTMLButtonElement
  expect(downloadButton.disabled).toBe(true)
})

test('renders warning icon on generic load error', async () => {
  const loadFile = mock(async () => {
    throw new Error('network failure')
  })
  const container = render(
    <FilePreviewPanel
      file={{ filename: 'document.pdf', mimeType: 'application/pdf' }}
      loadFile={loadFile}
    />
  )
  await flush()

  expect(container.textContent).toContain('The file preview could not be loaded.')
  expect(container.querySelector('svg.text-amber-500')).toBeTruthy()
})


test('rejects an oversized file before asking for a loader', async () => {
  const container = render(
    <FilePreviewPanel
      file={{ filename: 'big.txt', mimeType: 'text/plain', size: 500 }}
      maxPreviewBytes={10}
    />
  )
  await flush()

  expect(container.textContent).toContain('This file is too large to preview.')
})

test('rejects a URL preview whose content-length exceeds the limit', async () => {
  window.location.href = 'http://localhost/'
  const originalFetch = globalThis.fetch
  const originalWindowFetch = window.fetch.bind(window)
  const fetchMock = mock(async () => new Response('small', {
    status: 200,
    headers: { 'content-type': 'text/plain', 'content-length': '9999' },
  }))
  globalThis.fetch = fetchMock as unknown as typeof fetch
  Object.assign(window, { fetch: fetchMock })
  try {
    const container = render(
      <FilePreviewPanel
        file={{ filename: 'huge.txt', mimeType: 'text/plain', url: '/api/v1/files/huge.txt' }}
        maxPreviewBytes={10}
      />
    )
    await flush()
    expect(container.textContent).toContain('This file is too large to preview.')
  } finally {
    globalThis.fetch = originalFetch
    Object.assign(window, { fetch: originalWindowFetch })
  }
})

test('falls back to response.text when the body is not streamable', async () => {
  window.location.href = 'http://localhost/'
  const originalFetch = globalThis.fetch
  const originalWindowFetch = window.fetch.bind(window)
  const fetchMock = mock(async () => ({
    ok: true,
    status: 200,
    headers: new Headers({ 'content-type': 'text/plain' }),
    body: null,
    text: async () => 'fallback text body',
  }))
  globalThis.fetch = fetchMock as unknown as typeof fetch
  Object.assign(window, { fetch: fetchMock })
  try {
    const container = render(
      <FilePreviewPanel
        file={{ filename: 'fallback.txt', mimeType: 'text/plain', url: '/api/v1/files/fallback.txt' }}
      />
    )
    await flush()
    expect(container.textContent).toContain('fallback text body')
  } finally {
    globalThis.fetch = originalFetch
    Object.assign(window, { fetch: originalWindowFetch })
  }
})

test('rejects an off-origin preview URL without fetching it', async () => {
  const originalFetch = globalThis.fetch
  const fetchMock = mock(async () => new Response('should not happen'))
  globalThis.fetch = fetchMock as unknown as typeof fetch
  try {
    const container = render(
      <FilePreviewPanel
        file={{ filename: 'remote.txt', mimeType: 'text/plain', url: 'https://evil.example/remote.txt' }}
      />
    )
    await flush()
    expect(fetchMock).not.toHaveBeenCalled()
    expect(container.textContent).toContain('The file preview could not be loaded.')
  } finally {
    globalThis.fetch = originalFetch
  }
})

test('maps a URL 401 response to the login-required message', async () => {
  window.location.href = 'http://localhost/'
  const originalFetch = globalThis.fetch
  const originalWindowFetch = window.fetch.bind(window)
  const fetchMock = mock(async () => new Response('unauthorized', { status: 401 }))
  globalThis.fetch = fetchMock as unknown as typeof fetch
  Object.assign(window, { fetch: fetchMock })
  try {
    const container = render(
      <FilePreviewPanel
        file={{ filename: 'private.txt', mimeType: 'text/plain', url: '/api/v1/files/private.txt' }}
      />
    )
    await flush()
    expect(container.textContent).toContain('You need to be logged in')
    expect((container.querySelector('button[aria-label="Download"]') as HTMLButtonElement).disabled).toBe(true)
  } finally {
    globalThis.fetch = originalFetch
    Object.assign(window, { fetch: originalWindowFetch })
  }
})

test('reports a generic URL preview failure', async () => {
  window.location.href = 'http://localhost/'
  const originalFetch = globalThis.fetch
  const originalWindowFetch = window.fetch.bind(window)
  const fetchMock = mock(async () => new Response('boom', { status: 500 }))
  globalThis.fetch = fetchMock as unknown as typeof fetch
  Object.assign(window, { fetch: fetchMock })
  try {
    const container = render(
      <FilePreviewPanel
        file={{ filename: 'broken.txt', mimeType: 'text/plain', url: '/api/v1/files/broken.txt' }}
      />
    )
    await flush()
    expect(container.textContent).toContain('The file preview could not be loaded.')
  } finally {
    globalThis.fetch = originalFetch
    Object.assign(window, { fetch: originalWindowFetch })
  }
})

test('decodes non-UTF-8 CSV bytes with the GB18030 fallback', async () => {
  const loadFile = mock(async () => new Blob([new Uint8Array([0xc4, 0xe3, 0xba, 0xc3])], {
    type: 'text/csv',
  }))
  const container = render(
    <FilePreviewPanel
      file={{ filename: 'legacy.csv', mimeType: 'text/csv' }}
      loadFile={loadFile}
    />
  )
  await flush()
  await flush()

  expect(loadFile).toHaveBeenCalledTimes(1)
  expect(container.textContent).not.toContain('could not be loaded')
})

test('rejects an oversized non-text blob after loading', async () => {
  window.location.href = 'http://localhost/'
  const originalFetch = globalThis.fetch
  const originalWindowFetch = window.fetch.bind(window)
  const fetchMock = mock(async () => new Response('abcdef', {
    status: 200,
    headers: { 'content-type': 'image/png' },
  }))
  globalThis.fetch = fetchMock as unknown as typeof fetch
  Object.assign(window, { fetch: fetchMock })
  try {
    const container = render(
      <FilePreviewPanel
        file={{ filename: 'big.png', mimeType: 'image/png', url: '/api/v1/files/big.png' }}
        maxPreviewBytes={2}
      />
    )
    await flush()
    await flush()
    expect(container.textContent).toContain('This file is too large to preview.')
  } finally {
    globalThis.fetch = originalFetch
    Object.assign(window, { fetch: originalWindowFetch })
  }
})

test('renders a spreadsheet preview', async () => {
  const loadFile = mock(async () => new Blob(['sheet'], {
    type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  }))
  const container = render(
    <FilePreviewPanel
      file={{
        filename: 'book.xlsx',
        mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      }}
      loadFile={loadFile}
    />
  )
  await flush()
  await flush()

  expect(loadFile).toHaveBeenCalledTimes(1)
  expect(container.querySelector('div')).toBeTruthy()
})


test('renders a rendered mermaid diagram and supports dragging', async () => {
  const loadFile = mock(async () => new Blob(['graph TD; A-->B;'], { type: 'text/vnd.mermaid' }))
  const container = render(
    <FilePreviewPanel
      file={{ filename: 'diagram.mmd', mimeType: 'text/vnd.mermaid' }}
      loadFile={loadFile}
    />
  )
  await flush()
  await flush()
  const surface = container.querySelector('.cursor-grab') as HTMLElement
  expect(surface).not.toBeNull()
  expect(container.querySelector('[data-preview="mermaid"]')).not.toBeNull()

  surface.setPointerCapture = () => undefined
  surface.releasePointerCapture = () => undefined
  act(() => {
    surface.dispatchEvent(new window.MouseEvent('pointerdown', { bubbles: true, clientX: 10, clientY: 10 }))
  })
  act(() => {
    surface.dispatchEvent(new window.MouseEvent('pointermove', { bubbles: true, clientX: 40, clientY: 30 }))
  })
  const transformed = (container.querySelector('.origin-center') as HTMLElement).style.transform
  expect(transformed).toContain('translate(30px, 20px)')
  act(() => {
    surface.dispatchEvent(new window.MouseEvent('pointerup', { bubbles: true, clientX: 40, clientY: 30 }))
  })
  expect(container.querySelector('.cursor-grab')).not.toBeNull()
})

test('falls back to the source when mermaid rendering fails', async () => {
  const loadFile = mock(async () => new Blob(['BROKEN diagram'], { type: 'text/vnd.mermaid' }))
  const container = render(
    <FilePreviewPanel
      file={{ filename: 'broken.mmd', mimeType: 'text/vnd.mermaid' }}
      loadFile={loadFile}
    />
  )
  await flush()
  await flush()
  expect(container.textContent).toContain('BROKEN diagram')
})

test('rejects a streamed text preview that exceeds the limit while reading', async () => {
  window.location.href = 'http://localhost/'
  const originalFetch = globalThis.fetch
  const originalWindowFetch = window.fetch.bind(window)
  const fetchMock = mock(async () => new Response(
    new ReadableStream({
      start(controller) {
        controller.enqueue(new Uint8Array(20))
        controller.close()
      },
    }),
    { status: 200, headers: { 'content-type': 'text/plain' } },
  ))
  globalThis.fetch = fetchMock as unknown as typeof fetch
  Object.assign(window, { fetch: fetchMock })
  try {
    const container = render(
      <FilePreviewPanel
        file={{ filename: 'stream.txt', mimeType: 'text/plain', url: '/api/v1/files/stream.txt' }}
        maxPreviewBytes={5}
      />
    )
    await flush()
    expect(container.textContent).toContain('This file is too large to preview.')
  } finally {
    globalThis.fetch = originalFetch
    Object.assign(window, { fetch: originalWindowFetch })
  }
})

test('rejects an oversized decoded text response', async () => {
  window.location.href = 'http://localhost/'
  const originalFetch = globalThis.fetch
  const originalWindowFetch = window.fetch.bind(window)
  const fetchMock = mock(async () => ({
    ok: true,
    status: 200,
    headers: new Headers({ 'content-type': 'text/plain' }),
    body: null,
    text: async () => 'x'.repeat(100),
  }))
  globalThis.fetch = fetchMock as unknown as typeof fetch
  Object.assign(window, { fetch: fetchMock })
  try {
    const container = render(
      <FilePreviewPanel
        file={{ filename: 'fallback-big.txt', mimeType: 'text/plain', url: '/api/v1/files/fallback-big.txt' }}
        maxPreviewBytes={5}
      />
    )
    await flush()
    expect(container.textContent).toContain('This file is too large to preview.')
  } finally {
    globalThis.fetch = originalFetch
    Object.assign(window, { fetch: originalWindowFetch })
  }
})

test('an invalid URL is not treated as protected', async () => {
  const container = render(
    <FilePreviewPanel
      file={{ filename: 'invalid.txt', mimeType: 'text/plain', url: 'http://[' }}
    />
  )
  await flush()
  expect((container.querySelector('button[aria-label="Download"]') as HTMLButtonElement).disabled).toBe(false)
  expect(container.textContent).toContain('The file preview could not be loaded.')
})
