// @ts-nocheck -- test files run under Bun (bun:test) and are excluded from tsconfig.json; no Bun type definitions are installed.
import { afterAll, afterEach, beforeAll, describe, expect, test } from 'bun:test'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { GlobalRegistrator } from '@happy-dom/global-registrator'
import { BlockNoteEditor } from '@blocknote/core'

import { colslandApi } from '@/lib/api'
import { documentSchema } from '@/lib/collab/document-schema'
import { mediaTargetFromBlock } from './editor-context-menu'
import {
  revokeAllMediaUrls,
  setMediaContext,
} from '@/lib/collab/media'
import {
  setMediaOpenListener,
  type MediaOpenRequest,
} from '@/lib/collab/media-preview'
import { setMediaReadOnly } from '@/lib/collab/media-view'

beforeAll(() => {
  if (!GlobalRegistrator.isRegistered) {
    GlobalRegistrator.register({ url: 'http://localhost' })
  }
})
afterAll(async () => {
  // Deferred React root unmounts are scheduled with setTimeout(..., 0) by the
  // media renderers, and each unmount schedules React work on the scheduler's
  // message channel. Flush both queues while jsdom is still registered, so the
  // scheduler never wakes up after unregister and throws "window is not defined".
  for (let i = 0; i < 10; i += 1) {
    await new Promise(resolve => setTimeout(resolve, 0))
  }
  if (GlobalRegistrator.isRegistered) await GlobalRegistrator.unregister()
})
afterEach(() => {
  setMediaContext(null)
  setMediaOpenListener(null)
  revokeAllMediaUrls()
})

function waitFor(predicate: () => boolean, attempts = 200): Promise<void> {
  return new Promise((resolve, reject) => {
    let remaining = attempts
    const tick = () => {
      if (predicate()) return resolve()
      if (remaining-- <= 0) return reject(new Error('condition not met'))
      setTimeout(tick, 5)
    }
    tick()
  })
}

describe('authenticated media blocks', () => {
  test('renders multiple files left-to-right in one block', async () => {
    setMediaContext({ projectId: 'project-1', canEdit: true })
    const expiresAt = Math.floor(Date.now() / 1000) + 3600
    const original = colslandApi.getAssetMediaUrl
    colslandApi.getAssetMediaUrl = async (_projectId, assetId) => ({
      url: `/signed/${assetId}?sig=x`,
      expires_at: expiresAt,
    })
    try {
      const editor = BlockNoteEditor.create({ schema: documentSchema })
      const element = document.createElement('div')
      document.body.appendChild(element)
      editor.mount(element)
      try {
        const items = [
          {
            url: '/api/v1/upload/files/projects/2026/11/a.png',
            name: 'a.png',
            assetId: 'asset-1',
            mime: 'image/png',
            kind: 'image',
          },
          {
            url: '/api/v1/upload/files/projects/2026/11/b.pdf',
            name: 'b.pdf',
            assetId: 'asset-2',
            mime: 'application/pdf',
            kind: 'file',
            size: 8704,
          },
        ]
        editor.insertBlocks(
          [{ type: 'mediaRow', props: { items: JSON.stringify(items) } }],
          editor.document[0],
          'after',
        )

        await waitFor(() => {
          const img = element.querySelector(
            '.colsland-media-row-item img',
          ) as HTMLImageElement | null
          return Boolean(img?.getAttribute('src')?.includes('/signed/asset-1'))
        })
        const row = element.querySelector('.colsland-media-row')
        expect(row?.querySelectorAll('.colsland-media-row-item')).toHaveLength(2)
        const icon = row?.querySelector(
          '.colsland-media-row-file-card svg',
        )
        expect(icon?.classList.contains('lucide-file-type')).toBe(true)
        expect(
          row?.querySelector('.colsland-media-row-file-size')?.textContent,
        ).toBe('8.5 KB')
      } finally {
        editor.unmount()
        element.remove()
      }
    } finally {
      colslandApi.getAssetMediaUrl = original
    }
  })

  test('uses the knowledge-base icon inside file blocks', async () => {
    setMediaContext({ projectId: 'project-1', canEdit: true })
    const original = colslandApi.getAssetMediaUrl
    colslandApi.getAssetMediaUrl = async () => ({
      url: '/signed/file?sig=x',
      expires_at: Math.floor(Date.now() / 1000) + 3600,
    })
    try {
      const editor = BlockNoteEditor.create({ schema: documentSchema })
      const element = document.createElement('div')
      document.body.appendChild(element)
      editor.mount(element)
      try {
        editor.insertBlocks(
          [
            {
              type: 'file',
              props: {
                url: '/api/v1/upload/files/projects/2026/11/a.pdf',
                name: 'a.pdf',
                assetId: 'asset-file',
              },
            },
          ],
          editor.document[0],
          'after',
        )
        await waitFor(() => {
          const icon = element.querySelector('.bn-file-icon svg')
          return Boolean(icon?.getAttribute('class')?.includes('lucide-file-type'))
        })
      } finally {
        editor.unmount()
        element.remove()
      }
    } finally {
      colslandApi.getAssetMediaUrl = original
    }
  })

  test('clicking a file block opens the preview request', async () => {
    setMediaContext({ projectId: 'project-1', canEdit: true })
    const requests: MediaOpenRequest[] = []
    setMediaOpenListener(request => requests.push(request))
    const original = colslandApi.getAssetMediaUrl
    colslandApi.getAssetMediaUrl = async () => ({
      url: '/signed/file?sig=x',
      expires_at: Math.floor(Date.now() / 1000) + 3600,
    })
    try {
      const editor = BlockNoteEditor.create({ schema: documentSchema })
      const element = document.createElement('div')
      document.body.appendChild(element)
      editor.mount(element)
      try {
        editor.insertBlocks(
          [
            {
              type: 'file',
              props: {
                url: '/api/v1/upload/files/projects/2026/11/a.pdf',
                name: 'a.pdf',
                assetId: 'asset-file',
              },
            },
          ],
          editor.document[0],
          'after',
        )
        await waitFor(() => Boolean(element.querySelector('.bn-file-icon svg')))
        const target = element.querySelector(
          '[data-content-type="file"] .bn-file-name-with-icon',
        ) as HTMLElement | null
        // The first click only selects the block; navigation needs a second.
        target?.click()
        await new Promise(resolve => setTimeout(resolve, 0))
        expect(requests).toHaveLength(0)
        const selected = editor.prosemirrorView.state.selection
        expect(selected.empty).toBe(false)
        target?.click()
        await waitFor(() => requests.length === 1)
        expect(requests[0].name).toBe('a.pdf')
        expect(requests[0].url).toContain('/upload/files/projects/2026/11/a.pdf')
      } finally {
        editor.unmount()
        element.remove()
      }
    } finally {
      colslandApi.getAssetMediaUrl = original
    }
  })

  test('clicking a row item opens the preview request', async () => {
    setMediaContext({ projectId: 'project-1', canEdit: true })
    const requests: MediaOpenRequest[] = []
    setMediaOpenListener(request => requests.push(request))
    const editor = BlockNoteEditor.create({ schema: documentSchema })
    const element = document.createElement('div')
    document.body.appendChild(element)
    editor.mount(element)
    try {
      const items = [
        {
          url: '/api/v1/upload/files/projects/2026/11/b.pdf',
          name: 'b.pdf',
          assetId: 'asset-2',
          mime: 'application/pdf',
          kind: 'file',
        },
      ]
      editor.insertBlocks(
        [{ type: 'mediaRow', props: { items: JSON.stringify(items) } } as never],
        editor.document[0],
        'after',
      )
      const card = element.querySelector(
        '.colsland-media-row-file-card',
      ) as HTMLButtonElement | null
      card?.click()
      await new Promise(resolve => setTimeout(resolve, 0))
      expect(requests).toHaveLength(0)
      expect(editor.prosemirrorView.state.selection.empty).toBe(false)
      card?.click()
      await waitFor(() => requests.length === 1)
      expect(requests[0].name).toBe('b.pdf')
    } finally {
      editor.unmount()
      element.remove()
    }
  })

  test('resolves a signed URL into the rendered image', async () => {
    setMediaContext({ projectId: 'project-1', canEdit: true })
    const signed = {
      url: '/api/v1/upload/files/projects/2026/11/a.png?exp=1&sig=x',
      expires_at: Math.floor(Date.now() / 1000) + 3600,
    }
    const original = colslandApi.getAssetMediaUrl
    colslandApi.getAssetMediaUrl = async () => signed
    try {
      const editor = BlockNoteEditor.create({ schema: documentSchema })
      const element = document.createElement('div')
      document.body.appendChild(element)
      editor.mount(element)
      try {
        editor.insertBlocks(
          [
            {
              type: 'image',
              props: {
                url: '/api/v1/upload/files/projects/2026/11/a.png',
                assetId: 'asset-1',
                caption: 'diagram',
              },
            },
          ],
          editor.document[0],
          'after',
        )
        await waitFor(() => {
          const img = element.querySelector('img')
          return Boolean(img?.getAttribute('src')?.includes('sig=x'))
        })
        const renderedImage = element.querySelector<HTMLImageElement>('img')
        expect(renderedImage?.getAttribute('loading')).toBe('lazy')
        expect(renderedImage?.getAttribute('decoding')).toBe('async')
        expect(
          element.querySelector<HTMLInputElement>(
            '[data-content-type="image"] input.colsland-media-caption-input',
          )?.value,
        ).toBe('diagram')
        const requests: MediaOpenRequest[] = []
        setMediaOpenListener(request => requests.push(request))
        const frame = element.querySelector<HTMLElement>('.colsland-media-image-frame')!
        frame.click()
        await new Promise(resolve => setTimeout(resolve, 0))
        expect(requests).toHaveLength(0)
        frame.click()
        await waitFor(() => requests.length === 1)
        expect(requests[0].assetId).toBe('asset-1')
      } finally {
        editor.unmount()
        element.remove()
      }
    } finally {
      colslandApi.getAssetMediaUrl = original
    }
  })

  test('video and audio blocks use custom controls, never the native player', async () => {
    setMediaContext({ projectId: 'project-1', canEdit: true })
    const original = colslandApi.getAssetMediaUrl
    const played: string[] = []
    const nativePlayDescriptor = Object.getOwnPropertyDescriptor(
      HTMLMediaElement.prototype,
      'play',
    )
    HTMLMediaElement.prototype.play = function play(this: HTMLMediaElement) {
      played.push(this.tagName.toLowerCase())
      return Promise.resolve()
    }
    colslandApi.getAssetMediaUrl = async () => ({
      url: '/signed/media?sig=x',
      expires_at: Math.floor(Date.now() / 1000) + 3600,
    })
    try {
      const editor = BlockNoteEditor.create({ schema: documentSchema })
      const element = document.createElement('div')
      document.body.appendChild(element)
      editor.mount(element)
      try {
        editor.insertBlocks(
          [
            {
              type: 'video',
              props: {
                url: '/api/v1/upload/files/projects/2026/11/a.mp4',
                name: 'a.mp4',
                assetId: 'asset-video',
              },
            },
            {
              type: 'audio',
              props: {
                url: '/api/v1/upload/files/projects/2026/11/a.mp3',
                name: 'a.mp3',
                assetId: 'asset-audio',
              },
            },
          ],
          editor.document[0],
          'after',
        )
        await waitFor(() =>
          Boolean(
            element.querySelector('video[src*="sig=x"]') &&
              element.querySelector('audio[src*="sig=x"]'),
          ),
        )

        const video = element.querySelector('video')!
        const audio = element.querySelector('audio')!
        expect(video.hasAttribute('controls')).toBe(false)
        // The context menu reads the block's source attributes; a replaced
        // render without them made "view file" silently do nothing.
        expect(
          mediaTargetFromBlock(element.querySelector('[data-content-type="video"]')),
        ).toEqual({
          url: '/api/v1/upload/files/projects/2026/11/a.mp4',
          name: 'a.mp4',
          mime: 'video/*',
          assetId: 'asset-video',
        })
        expect(
          mediaTargetFromBlock(element.querySelector('[data-content-type="audio"]'))?.assetId,
        ).toBe('asset-audio')
        expect(audio.hasAttribute('controls')).toBe(false)
        // Inline players only fetch metadata; full media loads when played.
        expect(video.getAttribute('preload')).toBe('metadata')
        expect(audio.getAttribute('preload')).toBe('metadata')
        expect(
          element.querySelector('[data-content-type="video"] .colsland-media-controls'),
        ).not.toBeNull()
        expect(
          element.querySelector('[data-content-type="audio"] .colsland-media-controls'),
        ).not.toBeNull()
        expect(
          element.querySelectorAll(
            '[data-content-type="video"] .colsland-media-progress[role="slider"]',
          ),
        ).toHaveLength(1)

        const play = element.querySelector<HTMLButtonElement>(
          '[data-content-type="video"] button[aria-label="Play"]',
        )
        expect(play).not.toBeNull()
        play!.click()
        expect(played).toEqual(['video'])

        const rateButton = element.querySelector<HTMLButtonElement>(
          '[data-content-type="video"] button[aria-label="Playback speed"]',
        )
        expect(rateButton?.textContent).toBe('1x')
        rateButton!.click()
        await waitFor(() =>
          Boolean(element.querySelector('.colsland-media-speed-menu')),
        )
        const rateOptions = [
          ...element.querySelectorAll<HTMLButtonElement>('.colsland-media-speed-option'),
        ]
        expect(rateOptions.map(option => option.textContent)).toEqual([
          '0.5x', '0.75x', '1x', '1.25x', '1.5x', '2x',
        ])
        rateOptions.find(option => option.textContent === '1.5x')!.click()
        await waitFor(() => rateButton?.textContent === '1.5x')
        expect(video.playbackRate).toBe(1.5)
        expect(element.querySelector('.colsland-media-speed-menu')).toBeNull()
      } finally {
        if (nativePlayDescriptor) {
          Object.defineProperty(HTMLMediaElement.prototype, 'play', nativePlayDescriptor)
        }
        editor.unmount()
        element.remove()
      }
    } finally {
      colslandApi.getAssetMediaUrl = original
    }
  })

  test('media row video items use the custom controls too', async () => {
    setMediaContext({ projectId: 'project-1', canEdit: true })
    const original = colslandApi.getAssetMediaUrl
    colslandApi.getAssetMediaUrl = async () => ({
      url: '/signed/row?sig=x',
      expires_at: Math.floor(Date.now() / 1000) + 3600,
    })
    const editor = BlockNoteEditor.create({ schema: documentSchema })
    const element = document.createElement('div')
    document.body.appendChild(element)
    editor.mount(element)
    try {
      const items = [
        {
          url: '/api/v1/upload/files/projects/2026/11/b.mp4',
          name: 'b.mp4',
          assetId: 'asset-row-video',
          mime: 'video/mp4',
          kind: 'video',
        },
        {
          url: '/api/v1/upload/files/projects/2026/11/c.mp3',
          name: 'c.mp3',
          assetId: 'asset-row-audio',
          mime: 'audio/mpeg',
          kind: 'audio',
        },
      ]
      editor.insertBlocks(
        [{ type: 'mediaRow', props: { items: JSON.stringify(items) } } as never],
        editor.document[0],
        'after',
      )
      await waitFor(
        () =>
          Boolean(element.querySelector('video[src*="sig=x"]'))
          && Boolean(element.querySelector('.colsland-media-row-item[data-media-kind="audio"] audio')),
      )
      const video = element.querySelector('video')!
      expect(video.hasAttribute('controls')).toBe(false)
      expect(
        element.querySelector('.colsland-media-row-media .colsland-media-controls'),
      ).not.toBeNull()
      // Row audio shows no duration before play, so it skips metadata too.
      const rowAudio = element.querySelector<HTMLAudioElement>(
        '.colsland-media-row-item[data-media-kind="audio"] audio',
      )
      expect(rowAudio?.getAttribute('preload')).toBe('none')
    } finally {
      colslandApi.getAssetMediaUrl = original
      editor.unmount()
      element.remove()
    }
  })

  test('read-only history previews skip media preload entirely', async () => {
    setMediaContext({ projectId: 'project-1', canEdit: true })
    const original = colslandApi.getAssetMediaUrl
    colslandApi.getAssetMediaUrl = async () => ({
      url: '/signed/readonly?sig=x',
      expires_at: Math.floor(Date.now() / 1000) + 3600,
    })
    try {
      const editor = BlockNoteEditor.create({ schema: documentSchema })
      // The history preview raises this signal before rendering the diff.
      setMediaReadOnly(true)
      const element = document.createElement('div')
      document.body.appendChild(element)
      editor.mount(element)
      try {
        editor.insertBlocks(
          [
            {
              type: 'video',
              props: {
                url: '/api/v1/upload/files/projects/2026/11/ro.mp4',
                name: 'ro.mp4',
                assetId: 'asset-ro-video',
              },
            },
            {
              type: 'audio',
              props: {
                url: '/api/v1/upload/files/projects/2026/11/ro.mp3',
                name: 'ro.mp3',
                assetId: 'asset-ro-audio',
              },
            },
          ],
          editor.document[0],
          'after',
        )
        await waitFor(
          () => element.querySelectorAll('video[src*="sig=x"], audio[src*="sig=x"]').length === 2,
        )
        expect(element.querySelector('video')?.getAttribute('preload')).toBe('none')
        expect(element.querySelector('audio')?.getAttribute('preload')).toBe('none')
      } finally {
        setMediaReadOnly(false)
        editor.unmount()
        element.remove()
      }
    } finally {
      colslandApi.getAssetMediaUrl = original
    }
  })

  test('a media row wraps multiple files instead of scrolling sideways', () => {
    const style = document.createElement('style')
    style.textContent = readFileSync(join(import.meta.dir, '../../../lib/collab/media-view.css'), 'utf8')
    document.head.append(style)
    try {
      const row = document.createElement('div')
      row.className = 'colsland-media-row'
      row.innerHTML =
        '<div class="colsland-media-row-item colsland-media-row-item-file"></div>'
        + '<div class="colsland-media-row-item colsland-media-row-item-file"></div>'
      document.body.append(row)
      try {
        const computed = getComputedStyle(row)
        expect(computed.flexWrap).toBe('wrap')
        expect(computed.overflowX).not.toBe('auto')
        // File cards are sized to share one line three ways, not fixed at the
        // old 280px width that clipped or wrapped the third card.
        const fileCard = getComputedStyle(row.firstElementChild as HTMLElement)
        expect(fileCard.flexBasis).toBe('200px')
        expect(fileCard.maxWidth).toContain('calc')
      } finally {
        row.remove()
      }
    } finally {
      style.remove()
    }
  })

  test('fullscreen targets the media surface and falls back to iOS video fullscreen', async () => {
    setMediaContext({ projectId: 'project-1', canEdit: true })
    const original = colslandApi.getAssetMediaUrl
    colslandApi.getAssetMediaUrl = async () => ({
      url: '/signed/fullscreen?sig=x',
      expires_at: Math.floor(Date.now() / 1000) + 3600,
    })
    const descriptor = Object.getOwnPropertyDescriptor(
      Element.prototype,
      'requestFullscreen',
    )
    try {
      const editor = BlockNoteEditor.create({ schema: documentSchema })
      const element = document.createElement('div')
      document.body.appendChild(element)
      editor.mount(element)
      try {
        editor.insertBlocks(
          [{
            type: 'video',
            props: {
              url: '/api/v1/upload/files/projects/2026/11/clip.mp4',
              name: 'clip.mp4',
              assetId: 'asset-fullscreen',
            },
          }],
          editor.document[0],
          'after',
        )
        await waitFor(() => Boolean(element.querySelector('video[src*="sig=x"]')))
        const surface = element.querySelector(
          '[data-content-type="video"] .colsland-media-surface',
        )!
        const button = element.querySelector<HTMLButtonElement>(
          'button[aria-label="Fullscreen"]',
        )!
        const requests: Element[] = []
        Object.defineProperty(Element.prototype, 'requestFullscreen', {
          configurable: true,
          writable: true,
          value(this: Element) {
            requests.push(this)
            return Promise.resolve()
          },
        })
        button.click()
        expect(requests).toEqual([surface])

        // Platforms without container fullscreen must use the video's own API
        // instead of leaving the button inert.
        Object.defineProperty(Element.prototype, 'requestFullscreen', {
          configurable: true,
          writable: true,
          value: undefined,
        })
        const video = element.querySelector('video')!
        let iosFullscreen = 0
        Object.defineProperty(video, 'webkitEnterFullscreen', {
          configurable: true,
          value: () => {
            iosFullscreen += 1
          },
        })
        button.click()
        expect(iosFullscreen).toBe(1)

        // A stub that returns nothing must not throw on `.catch`.
        Object.defineProperty(Element.prototype, 'requestFullscreen', {
          configurable: true,
          writable: true,
          value: () => undefined,
        })
        expect(() => button.click()).not.toThrow()
      } finally {
        editor.unmount()
        element.remove()
      }
    } finally {
      colslandApi.getAssetMediaUrl = original
      if (descriptor) {
        Object.defineProperty(Element.prototype, 'requestFullscreen', descriptor)
      } else {
        delete (Element.prototype as { requestFullscreen?: unknown }).requestFullscreen
      }
    }
  })

  test('an audio-only video keeps its audio card styling inside the preview', () => {
    const style = document.createElement('style')
    style.textContent = readFileSync(join(import.meta.dir, '../../../lib/collab/media-view.css'), 'utf8')
    document.head.append(style)
    const host = document.createElement('div')
    host.innerHTML =
      '<div class="colsland-media-preview-video colsland-media-audio">'
      + '<div class="colsland-media-surface">'
      + '<video class="colsland-media-element"></video>'
      + '<div class="colsland-media-controls"><button class="colsland-media-control"></button></div>'
      + '</div></div>'
    document.body.append(host)
    try {
      // The preview's black full-height video rules must not apply to the card.
      const surface = host.querySelector<HTMLElement>('.colsland-media-surface')!
      const video = host.querySelector<HTMLVideoElement>('video')!
      // The full-height video rules are scoped to .colsland-media-video, so the
      // audio card keeps its natural height and hidden media element.
      expect(getComputedStyle(surface).height).not.toBe('100%')
      expect(getComputedStyle(video).display).toBe('none')
    } finally {
      host.remove()
      style.remove()
    }
  })

  test('image and video blocks keep a persisted preview width and expose a resize handle', async () => {
    setMediaContext({ projectId: 'project-1', canEdit: true })
    const original = colslandApi.getAssetMediaUrl
    colslandApi.getAssetMediaUrl = async () => ({
      url: '/signed/sized?sig=x',
      expires_at: Math.floor(Date.now() / 1000) + 3600,
    })
    try {
      const editor = BlockNoteEditor.create({ schema: documentSchema })
      const element = document.createElement('div')
      document.body.appendChild(element)
      editor.mount(element)
      try {
        editor.insertBlocks(
          [
            {
              type: 'image',
              props: {
                url: '/api/v1/upload/files/projects/2026/11/a.png',
                assetId: 'asset-sized-image',
                previewWidth: 260,
                customBackgroundColor: '#fee2e2',
                customTextColor: '#b91c1c',
              },
            },
            {
              type: 'video',
              props: {
                url: '/api/v1/upload/files/projects/2026/11/b.mp4',
                name: 'b.mp4',
                assetId: 'asset-sized-video',
                previewWidth: 320,
                previewCentered: true,
              },
            },
          ],
          editor.document[0],
          'after',
        )
        await waitFor(
          () => element.querySelectorAll('img[src*="sig=x"], video[src*="sig=x"]').length === 2,
        )
        const imageView = element.querySelector<HTMLElement>(
          '[data-content-type="image"] .colsland-media-view',
        )
        const videoView = element.querySelector<HTMLElement>(
          '[data-content-type="video"] .colsland-media-view',
        )
        expect(imageView?.style.width).toBe('260px')
        expect(videoView?.style.width).toBe('320px')
        // Centering is opt-in per block, not implied by a custom width.
        expect(imageView?.classList.contains('colsland-media-sized')).toBe(false)
        const colored = element.querySelector<HTMLElement>(
          '.colsland-media-block[data-content-type="image"]',
        )
        expect(colored?.style.backgroundColor).toMatch(/254, 226, 226|#fee2e2/i)
        expect(colored?.style.color).toMatch(/185, 28, 28|#b91c1c/i)
        expect(colored?.classList.contains('colsland-media-colored')).toBe(true)
        expect(videoView?.classList.contains('colsland-media-sized')).toBe(true)
        const handles = element.querySelectorAll(
          '.colsland-media-resize[aria-label="Resize"]',
        )
        expect(handles).toHaveLength(2)

        // Drag the image handle 60px left: width shrinks and is persisted.
        const handle = handles[0] as HTMLElement
        handle.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true, clientX: 500 }))
        handle.dispatchEvent(new MouseEvent('pointermove', { bubbles: true, clientX: 440 }))
        handle.dispatchEvent(new MouseEvent('pointerup', { bubbles: true, clientX: 440 }))
        await waitFor(() => imageView?.style.width === '200px')
        expect(imageView?.style.width).toBe('200px')
        const resized = editor.document.find(block => block.type === 'image')
        expect(resized?.props.previewWidth).toBe(200)
      } finally {
        editor.unmount()
        element.remove()
      }
    } finally {
      colslandApi.getAssetMediaUrl = original
    }
  })

  test('read-only media blocks do not expose the resize handle', async () => {
    setMediaContext({ projectId: 'project-1', canEdit: true })
    const original = colslandApi.getAssetMediaUrl
    colslandApi.getAssetMediaUrl = async () => ({
      url: '/signed/readonly-size?sig=x',
      expires_at: Math.floor(Date.now() / 1000) + 3600,
    })
    try {
      const editor = BlockNoteEditor.create({ schema: documentSchema })
      setMediaReadOnly(true)
      const element = document.createElement('div')
      document.body.appendChild(element)
      editor.mount(element)
      try {
        editor.insertBlocks(
          [{
            type: 'image',
            props: {
              url: '/api/v1/upload/files/projects/2026/11/ro.png',
              assetId: 'asset-readonly-size',
            },
          }],
          editor.document[0],
          'after',
        )
        await waitFor(() => Boolean(element.querySelector('img[src*="sig=x"]')))
        expect(element.querySelectorAll('.colsland-media-resize')).toHaveLength(0)
      } finally {
        setMediaReadOnly(false)
        editor.unmount()
        element.remove()
      }
    } finally {
      colslandApi.getAssetMediaUrl = original
    }
  })

  test('a video without a picture track renders as audio, and decode errors surface', async () => {
    setMediaContext({ projectId: 'project-1', canEdit: true })
    const original = colslandApi.getAssetMediaUrl
    colslandApi.getAssetMediaUrl = async () => ({
      url: '/signed/no-picture?sig=x',
      expires_at: Math.floor(Date.now() / 1000) + 3600,
    })
    try {
      const editor = BlockNoteEditor.create({ schema: documentSchema })
      const element = document.createElement('div')
      document.body.appendChild(element)
      editor.mount(element)
      try {
        editor.insertBlocks(
          [
            {
              type: 'video',
              props: {
                url: '/api/v1/upload/files/projects/2026/11/audio.mp4',
                name: 'audio.mp4',
                assetId: 'asset-audio-only',
              },
            },
            {
              type: 'video',
              props: {
                url: '/api/v1/upload/files/projects/2026/11/clip.mp4',
                name: 'clip.mp4',
                assetId: 'asset-clip',
              },
            },
          ],
          editor.document[0],
          'after',
        )
        await waitFor(
          () => element.querySelectorAll('video[src*="sig=x"]').length === 2,
        )
        const videos = [...element.querySelectorAll('video')]

        const audioOnly = videos[0]
        Object.defineProperty(audioOnly, 'videoWidth', { configurable: true, value: 0 })
        Object.defineProperty(audioOnly, 'videoHeight', { configurable: true, value: 0 })
        audioOnly.dispatchEvent(new Event('loadedmetadata'))

        const clip = videos[1]
        Object.defineProperty(clip, 'videoWidth', { configurable: true, value: 640 })
        Object.defineProperty(clip, 'videoHeight', { configurable: true, value: 360 })
        clip.dispatchEvent(new Event('loadedmetadata'))
        await new Promise(resolve => setTimeout(resolve, 30))


        await waitFor(() =>
          Boolean(element.querySelector('.colsland-media-audio')),
        )
        const audioOnlyView = audioOnly.closest('.colsland-media-view')
        expect(audioOnlyView?.classList.contains('colsland-media-audio')).toBe(true)
        expect(audioOnlyView?.querySelector('.colsland-media-audio-name')?.tagName).toBe('BUTTON')
        expect(
          audioOnlyView?.querySelector('button[aria-label="Fullscreen"]'),
        ).toBeNull()
        expect(audioOnlyView?.querySelector('.colsland-media-audio-name')?.textContent).toBe(
          'audio.mp4',
        )

        const clipView = clip.closest('.colsland-media-view')
        expect(clipView?.classList.contains('colsland-media-audio')).toBe(false)
        expect(clipView?.querySelector('button[aria-label="Fullscreen"]')).not.toBeNull()

        // A file the browser cannot decode must not leave a black player.
        clip.dispatchEvent(new Event('error'))
        await waitFor(() =>
          Boolean(clipView?.querySelector('.colsland-media-note-error')),
        )
      } finally {
        editor.unmount()
        element.remove()
      }
    } finally {
      colslandApi.getAssetMediaUrl = original
    }
  })
})
