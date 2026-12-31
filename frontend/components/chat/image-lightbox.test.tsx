import { afterEach, beforeAll, describe, expect, mock, test } from 'bun:test'
import { Window } from 'happy-dom'
import * as React from 'react'
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { clearAuthenticatedAssetCache, setAuthenticatedAssetToken } from './authenticated-asset'

const window = new Window({ url: 'http://localhost' })
Object.assign(globalThis, {
  window,
  document: window.document,
  navigator: window.navigator,
  HTMLElement: window.HTMLElement,
  HTMLButtonElement: window.HTMLButtonElement,
  getComputedStyle: window.getComputedStyle.bind(window),
  requestAnimationFrame: (callback: FrameRequestCallback) => setTimeout(callback, 0),
  cancelAnimationFrame: clearTimeout,
})

const dom = { window }
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

const toastError = mock(() => {})
mock.module('@/lib/i18n', () => ({
  useTranslations: () => (key: string) => key,
}))
mock.module('sonner', () => ({ toast: { error: toastError } }))

mock.module('@/components/ui/button', () => ({
  Button: ({ children, ...props }: React.ComponentProps<'button'>) => (
    <button {...props}>{children}</button>
  ),
}))

mock.module('@/components/ui/tooltip', () => ({
  Tooltip: ({ children }: React.PropsWithChildren) => <>{children}</>,
  TooltipContent: ({ children }: React.PropsWithChildren) => <span>{children}</span>,
  TooltipTrigger: ({ render, children, ...props }: { render?: React.ReactElement } & Record<string, unknown>) =>
    render ? React.cloneElement(render, { ...props, ...(children !== undefined ? { children } : {}) }) : <button {...props}>{children}</button>,
}))

let ImageLightbox: typeof import('./image-lightbox').ImageLightbox
let VideoLightbox: typeof import('./image-lightbox').VideoLightbox
let useLightbox: typeof import('./image-lightbox').useLightbox

beforeAll(async () => {
  ;({ ImageLightbox, VideoLightbox, useLightbox } = await import('./image-lightbox'))
})

const roots: Root[] = []

function render(element: React.ReactNode) {
  const container = document.body.appendChild(document.createElement('div'))
  const root = createRoot(container)
  roots.push(root)
  act(() => root.render(element))
  return container
}

function renderImage(props: React.ComponentProps<typeof ImageLightbox>) {
  return render(<ImageLightbox {...props} />)
}

function keydown(key: string) {
  act(() => { window.dispatchEvent(new dom.window.KeyboardEvent('keydown', { key })) })
}

afterEach(() => {
  for (const root of roots.splice(0)) act(() => root.unmount())
  document.body.replaceChildren()
  document.body.style.overflow = ''
})

describe('ImageLightbox', () => {
  test('keeps closed lightboxes out of the portal and restores scrolling', () => {
    const container = renderImage({
      src: '/image.png',
      isOpen: false,
      onClose: mock(() => {}),
    })

    expect(container.textContent).toBe('')
    expect(document.body.style.overflow).toBe('')
  })

  test('locks scrolling and handles keyboard zoom, rotation, and closing', () => {
    const onClose = mock(() => {})
    renderImage({ src: '/image.png', isOpen: true, onClose })

    expect(document.body.style.overflow).toBe('hidden')
    expect(document.body.querySelector('img')?.getAttribute('src')).toBe('/image.png')

    for (let index = 0; index < 20; index++) keydown('=')
    expect(document.body.textContent).toContain('400%')
    for (let index = 0; index < 20; index++) keydown('-')
    expect(document.body.textContent).toContain('50%')

    keydown('r')
    expect(document.body.querySelector('img')?.getAttribute('style')).toContain('rotate(90deg)')

    keydown('Escape')
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  test('zooms on image clicks but closes only when the backdrop is clicked', () => {
    const onClose = mock(() => {})
    renderImage({ src: '/image.png', alt: 'Prompt', isOpen: true, onClose })

    const image = document.body.querySelector('img')!
    act(() => {
      image.parentElement!.dispatchEvent(new dom.window.MouseEvent('click', { bubbles: true }))
    })
    expect(document.body.textContent).toContain('125%')
    expect(onClose).not.toHaveBeenCalled()

    const backdrop = document.body.querySelector('.fixed')!
    act(() => { backdrop.dispatchEvent(new dom.window.MouseEvent('click', { bubbles: true })) })
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  test('shows prompts, pans zoomed images, and downloads through browser APIs', async () => {
    const src = '/api/v1/upload/files/generated-images/2026/09/image.png'
    const fetchImage = mock(async () => new Response('image', { status: 200 }))
    let objectUrlSequence = 0
    const createObjectUrl = mock(() => `blob:image-${++objectUrlSequence}`)
    const revokeObjectUrl = mock(() => {})
    const originalFetch = globalThis.fetch
    const originalCreateObjectUrl = URL.createObjectURL.bind(URL)
    const originalRevokeObjectUrl = URL.revokeObjectURL.bind(URL)
    globalThis.fetch = fetchImage as typeof fetch
    URL.createObjectURL = createObjectUrl
    URL.revokeObjectURL = revokeObjectUrl
    const consoleError = mock(() => {})
    const originalConsoleError = console.error
    console.error = consoleError
    setAuthenticatedAssetToken('embed-key')

    try {
      renderImage({
        src,
        alt: 'Generated prompt',
        isOpen: true,
        onClose: mock(() => {}),
      })

      await act(async () => {})

      const promptButton = (label: string) =>
        Array.from(document.body.querySelectorAll('button')).find((b) => b.textContent?.includes(label))!
      act(() => promptButton('showPrompt').click())
      expect(document.body.textContent).toContain('Generated prompt')
      act(() => promptButton('hidePrompt').click())
      expect(document.body.textContent).not.toContain('Generated prompt')

      const image = document.body.querySelector('img')!
      const imageContainer = image.parentElement!
      act(() => { imageContainer.dispatchEvent(new dom.window.MouseEvent('click', { bubbles: true })) })
      act(() => {
        imageContainer.dispatchEvent(
          new dom.window.MouseEvent('mousedown', {
            bubbles: true,
            clientX: 15,
            clientY: 20,
          }),
        )
      })
      act(() => {
        document.body.querySelector('.fixed')!.dispatchEvent(
          new dom.window.MouseEvent('mousemove', {
            bubbles: true,
            clientX: 35,
            clientY: 50,
          }),
        )
      })
      act(() => {
        document.body
          .querySelector('.fixed')!
          .dispatchEvent(new dom.window.MouseEvent('mouseup', { bubbles: true }))
      })
      expect(image.getAttribute('style')).toContain('translate(20px, 30px)')

      act(() => {
        imageContainer.dispatchEvent(
          new dom.window.WheelEvent('wheel', { bubbles: true, deltaY: 1 }),
        )
      })
      expect(document.body.textContent).toContain('115%')

      await act(async () => document.body.querySelector('button[aria-label="download"]')!.click())
      expect(fetchImage).toHaveBeenCalledWith(src, {
        headers: { Authorization: 'Bearer embed-key' },
      })
      expect(createObjectUrl).toHaveBeenCalledTimes(2)
      expect(revokeObjectUrl).toHaveBeenCalledWith('blob:image-2')

      fetchImage.mockRejectedValueOnce(new Error('download failed'))
      await act(async () => document.body.querySelector('button[aria-label="download"]')!.click())
      expect(consoleError).toHaveBeenCalledWith('Failed to download image:', expect.any(Error))
    } finally {
      clearAuthenticatedAssetCache()
      setAuthenticatedAssetToken(null)
      globalThis.fetch = originalFetch
      URL.createObjectURL = originalCreateObjectUrl
      URL.revokeObjectURL = originalRevokeObjectUrl
      console.error = originalConsoleError
    }
  })

  test('keeps video controls open while closing through Escape, close, or backdrop', () => {
    const onClose = mock(() => {})
    render(<VideoLightbox src="/video.mp4" isOpen onClose={onClose} />)

    expect(document.body.style.overflow).toBe('hidden')
    expect(document.body.querySelector('video')?.getAttribute('src')).toBe('/video.mp4')

    act(() => {
      document.body
        .querySelector('video')!
        .dispatchEvent(new dom.window.MouseEvent('click', { bubbles: true }))
    })
    expect(onClose).not.toHaveBeenCalled()

    keydown('Escape')
    act(() => {
      document.body
        .querySelector('button[aria-label="close"]')!
        .dispatchEvent(new dom.window.MouseEvent('click', { bubbles: true }))
    })
    act(() => {
      document.body
        .querySelector('.fixed')!
        .dispatchEvent(new dom.window.MouseEvent('click', { bubbles: true }))
    })
    expect(onClose).toHaveBeenCalledTimes(3)
  })

  test('surfaces video download failures', async () => {
    const originalFetch = globalThis.fetch
    const originalConsoleError = console.error
    const fetchVideo = mock(async () => new Response('denied', { status: 403 }))
    const consoleError = mock(() => {})
    globalThis.fetch = fetchVideo as typeof fetch
    console.error = consoleError
    toastError.mockClear()

    try {
      render(<VideoLightbox src="/api/v1/upload/files/generated-videos/2026/09/video.mp4" isOpen onClose={mock(() => {})} />)
      await act(async () => {
        document.body.querySelector('button[aria-label="download"]')!.click()
        await Bun.sleep(0)
      })
      expect(consoleError).toHaveBeenCalledWith('Failed to download video:', expect.any(Error))
      expect(toastError).toHaveBeenCalledWith('downloadFailed')
    } finally {
      globalThis.fetch = originalFetch
      console.error = originalConsoleError
    }
  })

  test('exposes an open and close state controller', () => {
    function Harness() {
      const state = useLightbox()
      return (
        <>
          <button onClick={() => state.openLightbox('/image.png', 'Prompt')}>open</button>
          <button onClick={state.closeLightbox}>close</button>
          <output>{JSON.stringify([state.isOpen, state.imageSrc, state.imageAlt])}</output>
        </>
      )
    }

    const container = render(<Harness />)
    act(() => container.querySelector('button')!.click())
    expect(container.querySelector('output')?.textContent).toBe('[true,"/image.png","Prompt"]')

    act(() => container.querySelectorAll('button')[1].click())
    expect(container.querySelector('output')?.textContent).toBe('[false,"/image.png","Prompt"]')
  })
})
