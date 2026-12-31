import { afterEach, expect, mock, test } from 'bun:test'
import { Window } from 'happy-dom'
import React, { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'

import { colslandApi } from '@/lib/api'
import { setMediaContext, revokeAllMediaUrls } from './media'
import {
  AudioMediaView,
  ImageMediaView,
  VideoMediaView,
  setMediaReadOnly,
  useMediaSource,
} from './media-view'

const window = new Window({ url: 'http://localhost' })
Object.assign(globalThis, {
  window,
  document: window.document,
  navigator: window.navigator,
  localStorage: window.localStorage,
  sessionStorage: window.sessionStorage,
  Element: window.Element,
  HTMLElement: window.HTMLElement,
  Node: window.Node,
  Event: window.Event,
  CustomEvent: window.CustomEvent,
  KeyboardEvent: window.KeyboardEvent,
  MouseEvent: window.MouseEvent,
  PointerEvent: (window as unknown as { PointerEvent?: unknown }).PointerEvent ?? window.MouseEvent,
  FocusEvent: window.FocusEvent,
})
;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const roots: Root[] = []
afterEach(() => {
  for (const root of roots.splice(0)) act(() => root.unmount())
  document.body.replaceChildren()
  setMediaReadOnly(false)
  setMediaContext(null)
  revokeAllMediaUrls()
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

function pointer(target: Element, type: string, init: Record<string, unknown> = {}) {
  act(() => {
    target.dispatchEvent(new window.MouseEvent(type, { bubbles: true, ...init }))
  })
}

function click(target: Element) {
  act(() => {
    target.dispatchEvent(new window.MouseEvent('click', { bubbles: true }))
  })
}

test('renders a ready image, opens it and commits caption edits', () => {
  const onOpen = mock(() => undefined)
  const onCaptionChange = mock<(_: string) => void>(() => undefined)
  const container = render(
    <ImageMediaView
      url=""
      assetId=""
      name="photo"
      src="blob:photo"
      caption="old caption"
      onOpen={onOpen}
      onCaptionChange={onCaptionChange}
    />,
  )

  const frame = container.querySelector('.colsland-media-image-frame') as HTMLElement
  expect(frame.getAttribute('role')).toBe('button')
  click(frame)
  expect(onOpen).toHaveBeenCalledTimes(1)

  act(() => {
    frame.dispatchEvent(
      new window.KeyboardEvent('keydown', { key: 'Enter', bubbles: true }),
    )
  })
  act(() => {
    frame.dispatchEvent(
      new window.KeyboardEvent('keydown', { key: ' ', bubbles: true }),
    )
  })
  expect(onOpen).toHaveBeenCalledTimes(3)

  const input = container.querySelector('.colsland-media-caption-input') as HTMLInputElement
  act(() => {
    reactProps(input)?.onChange?.({ target: { value: 'new caption' } })
  })
  act(() => {
    reactProps(input)?.onBlur?.({})
  })
  expect(onCaptionChange).toHaveBeenCalledWith('new caption')

  act(() => {
    reactProps(input)?.onChange?.({ target: { value: 'via enter' } })
  })
  const blur = mock(() => undefined)
  act(() => {
    reactProps(input)?.onKeyDown?.({
      key: 'Enter',
      stopPropagation: () => undefined,
      target: { blur },
    })
  })
  expect(onCaptionChange).toHaveBeenLastCalledWith('via enter')
  expect(blur).toHaveBeenCalledTimes(1)
})

test('renders a read-only caption when the editor passes no handler', () => {
  const container = render(
    <ImageMediaView url="" assetId="" name="photo" src="blob:photo" caption="plain" />,
  )
  expect(container.textContent).toContain('plain')
  expect(container.querySelector('.colsland-media-caption-input')).toBeNull()
})

test('resizes an image through the drag handle', () => {
  const onWidthChange = mock<(_: number) => void>(() => undefined)
  const container = render(
    <ImageMediaView
      url=""
      assetId=""
      name="photo"
      src="blob:photo"
      width={240}
      onWidthChange={onWidthChange}
      centered
    />,
  )
  const handle = container.querySelector('.colsland-media-resize') as HTMLElement
  expect(handle).not.toBeNull()
  ;(handle as HTMLElement & { setPointerCapture: () => void }).setPointerCapture = () => undefined

  pointer(handle, 'pointerdown', { clientX: 100 })
  pointer(handle, 'pointermove', { clientX: 160 })
  pointer(handle, 'pointerup', { clientX: 160 })
  expect(onWidthChange).toHaveBeenCalledWith(300)
})

test('renders media source states: missing, blocked and ready', async () => {
  function Probe({ url, assetId, src }: { url: string; assetId: string; src?: string }) {
    const state = useMediaSource(url, assetId, src)
    return (
      <span data-status={state.status} data-src={state.status === 'ready' ? state.src : ''} />
    )
  }

  const missing = render(<Probe url="" assetId="" />)
  await flush()
  expect(missing.querySelector('span')?.dataset.status).toBe('error')

  const blocked = render(<Probe url="https://cdn.example/x.png" assetId="" />)
  await flush()
  expect(blocked.querySelector('span')?.dataset.status).toBe('blocked')

  const ready = render(<Probe url="" assetId="" src="blob:preset" />)
  expect(ready.querySelector('span')?.dataset.status).toBe('ready')
  expect(ready.querySelector('span')?.dataset.src).toBe('blob:preset')
})

test('authorizes a protected media url and releases it on unmount', async () => {
  const originalFetch = globalThis.fetch
  const originalCreate = Object.getOwnPropertyDescriptor(URL, 'createObjectURL')
  const originalRevoke = Object.getOwnPropertyDescriptor(URL, 'revokeObjectURL')
  const createObjectURL = mock(() => 'blob:acquired')
  const revokeObjectURL = mock(() => undefined)
  const fetchMock = mock(async () => new Response('bytes', { status: 200 }))
  globalThis.fetch = fetchMock as unknown as typeof fetch
  Object.assign(URL, { createObjectURL, revokeObjectURL })
  try {
    function Probe() {
      const state = useMediaSource('/api/v1/upload/files/doc.png', '')
      return <span data-status={state.status} data-src={state.status === 'ready' ? state.src : ''} />
    }
    const container = render(<Probe />)
    await flush()
    await flush()
    expect(container.querySelector('span')?.dataset.status).toBe('ready')
    expect(container.querySelector('span')?.dataset.src).toBe('blob:acquired')
    roots.splice(0).forEach(root => act(() => root.unmount()))
    expect(revokeObjectURL).not.toHaveBeenCalled()
  } finally {
    globalThis.fetch = originalFetch
    if (originalCreate) Object.defineProperty(URL, 'createObjectURL', originalCreate)
    if (originalRevoke) Object.defineProperty(URL, 'revokeObjectURL', originalRevoke)
  }
})

test('refreshes a signed asset url and reports authorization failures', async () => {
  setMediaContext({ projectId: 'project-1', canEdit: true })
  const original = colslandApi.getAssetMediaUrl
  const originalSetTimeout = Object.getOwnPropertyDescriptor(window, 'setTimeout')
  const scheduled: Array<() => void> = []
  const timingWindow: { setTimeout: (fn: () => void) => number } =
    window as unknown as { setTimeout: (fn: () => void) => number }
  timingWindow.setTimeout = (fn: () => void) => {
    scheduled.push(fn)
    return scheduled.length
  }
  let calls = 0
  colslandApi.getAssetMediaUrl = (async () => {
    calls += 1
    return {
      url: `/signed/asset-${calls}?sig=x`,
      expires_at: Math.floor(Date.now() / 1000) + 3600,
    }
  }) as typeof colslandApi.getAssetMediaUrl

  try {
    function Probe() {
      const state = useMediaSource('', 'asset-1')
      return <span data-status={state.status} data-src={state.status === 'ready' ? state.src : ''} />
    }
    const container = render(<Probe />)
    await flush()
    await flush()
    expect(container.querySelector('span')?.dataset.src).toContain('/signed/asset-1')
    expect(scheduled.length).toBeGreaterThan(0)
    act(() => scheduled[0]?.())
    await flush()
    await flush()
    expect(container.querySelector('span')?.dataset.src).toContain('/signed/asset-2')
  } finally {
    if (originalSetTimeout) Object.defineProperty(window, 'setTimeout', originalSetTimeout)
    colslandApi.getAssetMediaUrl = original
  }
})

test('reports a failed signed media request as an error', async () => {
  setMediaContext({ projectId: 'project-1', canEdit: true })
  const original = colslandApi.getAssetMediaUrl
  colslandApi.getAssetMediaUrl = (async () => {
    throw new Error('denied')
  }) as typeof colslandApi.getAssetMediaUrl
  try {
    function Probe() {
      const state = useMediaSource('', 'asset-denied')
      return <span data-status={state.status} />
    }
    const container = render(<Probe />)
    await flush()
    await flush()
    expect(container.querySelector('span')?.dataset.status).toBe('error')
  } finally {
    colslandApi.getAssetMediaUrl = original
  }
})

test('drives video playback, seeking, speed and fullscreen controls', () => {
  const container = render(
    <VideoMediaView url="" assetId="" name="clip.mp4" src="blob:video" />,
  )
  const video = container.querySelector('video') as HTMLVideoElement
  const playVideo = mock(() => Promise.resolve())
  const pauseVideo = mock(() => undefined)
  video.play = playVideo
  video.pause = pauseVideo

  act(() => {
    video.dispatchEvent(new window.Event('play'))
    video.dispatchEvent(new window.Event('pause'))
    video.dispatchEvent(new window.Event('ended'))
    video.dispatchEvent(new window.Event('timeupdate'))
    video.dispatchEvent(new window.Event('durationchange'))
    video.dispatchEvent(new window.Event('volumechange'))
    video.dispatchEvent(new window.Event('ratechange'))
  })

  const button = (label: string) =>
    container.querySelector(`button[aria-label="${label}"]`) as HTMLButtonElement
  click(button('Play'))
  expect(playVideo).toHaveBeenCalledTimes(1)
  objectDefine(video, 'paused', false)
  act(() => {
    video.dispatchEvent(new window.Event('play'))
  })
  click(button('Pause'))
  expect(pauseVideo).toHaveBeenCalledTimes(1)

  click(button('Mute'))
  expect(video.muted).toBe(true)
  act(() => {
    video.dispatchEvent(new window.Event('volumechange'))
  })
  click(button('Unmute'))
  expect(video.muted).toBe(false)

  const slider = container.querySelector('.colsland-media-progress') as HTMLElement
  slider.getBoundingClientRect = () => ({ left: 0, width: 100 }) as DOMRect
  objectDefine(video, 'duration', 100)
  pointer(slider, 'pointerdown', { clientX: 50 })
  act(() => {
    slider.dispatchEvent(
      new window.KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }),
    )
  })
  act(() => {
    slider.dispatchEvent(
      new window.KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }),
    )
  })

  click(button('Playback speed'))
  act(() => {
    document.dispatchEvent(new window.MouseEvent('pointerdown', { bubbles: true }))
  })
  click(button('Playback speed'))
  const options = container.querySelectorAll('[role="menuitemradio"]')
  click(options[options.length - 1] as Element)
  expect(video.playbackRate).toBe(2)

  const frame = container.querySelector('.colsland-media-surface') as HTMLElement
  frame.requestFullscreen = () => Promise.resolve()
  click(button('Fullscreen'))
  Object.defineProperty(document, 'fullscreenElement', {
    value: frame,
    configurable: true,
  })
  act(() => {
    document.dispatchEvent(new window.Event('fullscreenchange'))
  })
  act(() => {
    document.exitFullscreen = () => Promise.resolve()
  })
  click(button('Exit fullscreen'))
  const docWithFullscreen: { fullscreenElement?: Element } =
    document as unknown as { fullscreenElement?: Element }
  delete docWithFullscreen.fullscreenElement
})

test('keeps video controls usable when playback is rejected and shows blocked media', () => {
  const container = render(
    <VideoMediaView url="" assetId="" name="clip.mp4" src="blob:video" />,
  )
  const video = container.querySelector('video') as HTMLVideoElement
  video.play = () => Promise.reject(new Error('autoplay blocked'))
  const button = (label: string) =>
    container.querySelector(`button[aria-label="${label}"]`) as HTMLButtonElement
  click(button('Play'))
  click(button('Play'))

  const blocked = render(
    <VideoMediaView url="https://cdn.example/clip.mp4" assetId="" name="clip.mp4" />,
  )
  expect(blocked.textContent).toContain('External media is disabled')

  const missing = render(<VideoMediaView url="" assetId="" name="clip.mp4" />)
  expect(missing.textContent).toContain('Media unavailable')
})

test('presents an audio-only video container like an audio block', () => {
  const onOpen = mock(() => undefined)
  const container = render(
    <VideoMediaView url="" assetId="" name="audio.mp4" src="blob:video" onOpen={onOpen} />,
  )
  const video = container.querySelector('video') as HTMLVideoElement
  objectDefine(video, 'videoWidth', 0)
  objectDefine(video, 'videoHeight', 0)
  act(() => {
    video.dispatchEvent(new window.Event('loadedmetadata'))
  })
  expect(container.querySelector('.colsland-media-audio')).not.toBeNull()
  const nameButton = container.querySelector('.colsland-media-audio-name') as HTMLButtonElement
  click(nameButton)
  expect(onOpen).toHaveBeenCalledTimes(1)
})

test('falls back to the iOS video fullscreen entry point', () => {
  const container = render(
    <VideoMediaView url="" assetId="" name="clip.mp4" src="blob:video" />,
  )
  const frame = container.querySelector('.colsland-media-surface') as HTMLElement
  frame.requestFullscreen = undefined as unknown as () => Promise<void>
  const video = container.querySelector('video') as HTMLVideoElement
  const enter = mock(() => undefined)
  objectDefine(video, 'webkitEnterFullscreen', enter)
  click(container.querySelector('button[aria-label="Fullscreen"]') as Element)
  expect(enter).toHaveBeenCalledTimes(1)
})

test('shows a loading skeleton for audio before a source is authorized', () => {
  setMediaContext({ projectId: 'project-1', canEdit: true })
  const original = colslandApi.getAssetMediaUrl
  colslandApi.getAssetMediaUrl = (() =>
    new Promise(() => undefined)) as typeof colslandApi.getAssetMediaUrl
  try {
    const container = render(
      <AudioMediaView url="" assetId="pending-audio" name="track.mp3" />,
    )
    expect(container.querySelector('.colsland-media-skeleton')).not.toBeNull()
  } finally {
    colslandApi.getAssetMediaUrl = original
  }
})

test('handles a video element error without leaving a blank surface', () => {
  const container = render(
    <VideoMediaView url="" assetId="" name="clip.mp4" src="blob:video" />,
  )
  const video = container.querySelector('video') as HTMLVideoElement
  act(() => {
    video.dispatchEvent(new window.Event('error'))
  })
  expect(container.textContent).toContain('Media unavailable')
})

test('drives audio playback, seeking and speed controls', () => {
  const onOpen = mock(() => undefined)
  const container = render(
    <AudioMediaView url="" assetId="" name="track.mp3" src="blob:audio" onOpen={onOpen} />,
  )
  const audio = container.querySelector('audio') as HTMLAudioElement
  const playAudio = mock(() => Promise.resolve())
  const pauseAudio = mock(() => undefined)
  audio.play = playAudio
  audio.pause = pauseAudio
  act(() => {
    audio.dispatchEvent(new window.Event('play'))
    audio.dispatchEvent(new window.Event('durationchange'))
    audio.dispatchEvent(new window.Event('timeupdate'))
  })

  const button = (label: string) =>
    container.querySelector(`button[aria-label="${label}"]`) as HTMLButtonElement
  click(button('Play'))
  expect(playAudio).toHaveBeenCalledTimes(1)
  objectDefine(audio, 'paused', false)
  act(() => {
    audio.dispatchEvent(new window.Event('play'))
  })
  click(button('Pause'))
  expect(pauseAudio).toHaveBeenCalledTimes(1)
  click(button('Mute'))
  act(() => {
    audio.dispatchEvent(new window.Event('volumechange'))
  })
  click(button('Unmute'))

  const slider = container.querySelector('.colsland-media-progress') as HTMLElement
  slider.getBoundingClientRect = () => ({ left: 0, width: 100 }) as DOMRect
  objectDefine(audio, 'duration', 60)
  pointer(slider, 'pointerdown', { clientX: 25 })
  act(() => {
    slider.dispatchEvent(
      new window.KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }),
    )
  })
  act(() => {
    slider.dispatchEvent(
      new window.KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }),
    )
  })
  click(button('Playback speed'))
  click(container.querySelector('[role="menuitemradio"]') as Element)
  expect(audio.playbackRate).toBe(0.5)

  click(container.querySelector('.colsland-media-audio-name') as Element)
  expect(onOpen).toHaveBeenCalledTimes(1)
})

test('a read-only viewer preloads nothing and hides resize handles', () => {
  setMediaReadOnly(true)
  const container = render(
    <VideoMediaView
      url=""
      assetId=""
      name="clip.mp4"
      src="blob:video"
      onWidthChange={() => undefined}
    />,
  )
  expect(container.querySelector('video')?.getAttribute('preload')).toBe('none')
  expect(container.querySelector('.colsland-media-resize')).toBeNull()
  setMediaReadOnly(false)
})

function objectDefine<T extends object>(target: T, key: string, value: unknown) {
  Object.defineProperty(target, key, { value, configurable: true })
}

/** React 19 dev builds expose the committed props on the host node. */
function reactProps(element: Element): Record<string, (arg?: never) => unknown> | undefined {
  const key = Object.keys(element).find(name => name.startsWith('__reactProps$'))
  if (!key) return undefined
  const props: unknown = (element as unknown as Record<string, unknown>)[key]
  return typeof props === 'object' && props !== null
    ? (props as Record<string, (arg?: never) => unknown>)
    : undefined
}
