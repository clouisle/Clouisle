import { afterEach, beforeEach, describe, expect, mock, test } from 'bun:test'
import { Window } from 'happy-dom'
import React, { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import type { ProjectAsset } from '@/lib/api'
import { absoluteMediaUrl } from '@/lib/collab/media'

const browser = new Window({ url: 'https://example.test/' })
Object.assign(globalThis, {
  window: browser,
  document: browser.document,
  navigator: browser.navigator,
  HTMLElement: browser.HTMLElement,
  Element: browser.Element,
  Node: browser.Node,
  Event: browser.Event,
})
;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean })
  .IS_REACT_ACT_ENVIRONMENT = true

function translate(key: string, values?: Record<string, unknown>) {
  return values ? `${key}${JSON.stringify(values)}` : key
}

mock.module('@/lib/i18n', () => ({
  useTranslations: () => translate,
}))

mock.module('./workspace-context', () => ({
  useWorkspace: () => ({ projectId: 'project-1' }),
}))

const fetchAuthenticatedAssetBlob = mock(
  async (): Promise<Blob> => new Blob(['preview']),
)
mock.module('@/components/chat/authenticated-asset', () => ({
  fetchAuthenticatedAssetBlob,
}))

type PreviewProps = {
  file: {
    filename: string
    url?: string
    mimeType?: string
    size?: number
  }
  loadFile?: () => Promise<Blob>
  streamUrl?: string
  maxPreviewBytes?: number
  onClose?: () => void
  labels: Record<string, string>
}

let previewProps: PreviewProps | null = null
mock.module('@/components/file-preview/file-preview-panel', () => ({
  FilePreviewPanel: (props: PreviewProps) => {
    previewProps = props
    return (
      <div data-testid="preview">
        <span data-testid="preview-name">{props.file.filename}</span>
        <span data-testid="preview-stream">{props.streamUrl ?? ''}</span>
        <span data-testid="preview-loaded">
          {props.loadFile ? 'loadable' : 'streamed'}
        </span>
        <button data-testid="preview-load" onClick={() => void props.loadFile?.()} />
        <button data-testid="preview-close" onClick={() => props.onClose?.()} />
      </div>
    )
  },
}))

const getAssetMediaUrl = mock(
  async (): Promise<{ url: string; expires_at: number }> => ({
    url: '/api/v1/upload/files/stream.mp4',
    expires_at: 1_800_000_000,
  }),
)
mock.module('@/lib/api', () => ({ colslandApi: { getAssetMediaUrl } }))

// Static import cannot run after mock.module registrations for the UI locale.
const { AssetPreviewPanel } = await import('./asset-preview-panel')

const roots: Root[] = []

beforeEach(() => {
  previewProps = null
  getAssetMediaUrl.mockClear()
  fetchAuthenticatedAssetBlob.mockClear()
  getAssetMediaUrl.mockImplementation(async () => ({
    url: '/api/v1/upload/files/stream.mp4',
    expires_at: 1_800_000_000,
  }))
})

afterEach(() => {
  for (const root of roots.splice(0)) act(() => root.unmount())
  document.body.replaceChildren()
})

function makeAsset(overrides: Partial<ProjectAsset> = {}): ProjectAsset {
  return {
    id: 'asset-1',
    asset_id: 'asset-1',
    url: '/api/v1/upload/files/picture.png',
    original_name: 'picture.png',
    content_type: 'image/png',
    size: 1024,
    created_at: '2026-01-01T00:00:00Z',
    ...overrides,
  }
}

function render(element: React.ReactElement) {
  const container = document.body.appendChild(document.createElement('div'))
  const root = createRoot(container)
  roots.push(root)
  act(() => root.render(element))
  return { container, root }
}

async function flush() {
  await act(async () => {
    await Bun.sleep(0)
  })
}

describe('AssetPreviewPanel', () => {
  test('renders nothing without an asset and never requests media', () => {
    const { container } = render(<AssetPreviewPanel asset={null} />)

    expect(container.querySelector('[data-testid="preview"]')).toBeNull()
    expect(container.textContent).toBe('')
    expect(previewProps).toBeNull()
    expect(getAssetMediaUrl).not.toHaveBeenCalled()
  })

  test('passes an authenticated loader for a static image preview', async () => {
    const onClose = mock(() => undefined)
    const asset = makeAsset()
    const { container } = render(
      <AssetPreviewPanel asset={asset} onClose={onClose} />,
    )

    expect(previewProps).not.toBeNull()
    expect(previewProps!.file).toEqual({
      filename: 'picture.png',
      url: asset.url,
      mimeType: 'image/png',
      size: 1024,
    })
    expect(previewProps!.streamUrl).toBeUndefined()
    expect(previewProps!.loadFile).toBeTypeOf('function')
    expect(previewProps!.maxPreviewBytes).toBe(50 * 1024 * 1024)
    expect(previewProps!.labels).toEqual({
      title: 'previewTitle',
      loading: 'loadingPreview',
      unavailable: 'previewUnsupported',
      loadError: 'previewFailed',
      tooLarge: 'previewTooLarge',
      download: 'download',
      close: 'close',
    })
    expect(getAssetMediaUrl).not.toHaveBeenCalled()

    act(() =>
      container.querySelector<HTMLButtonElement>('[data-testid="preview-load"]')!.click(),
    )
    await flush()
    expect(fetchAuthenticatedAssetBlob).toHaveBeenCalledTimes(1)
    expect(fetchAuthenticatedAssetBlob).toHaveBeenCalledWith(absoluteMediaUrl(asset.url))

    act(() =>
      container.querySelector<HTMLButtonElement>('[data-testid="preview-close"]')!.click(),
    )
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  test('resolves a signed stream for video assets and renders it once ready', async () => {
    const pending = Promise.withResolvers<{ url: string; expires_at: number }>()
    getAssetMediaUrl.mockImplementation(() => pending.promise)
    const asset = makeAsset({
      original_name: 'clip.mp4',
      content_type: 'video/mp4',
      url: '/api/v1/upload/files/clip.mp4',
    })
    const { container } = render(<AssetPreviewPanel asset={asset} />)

    expect(container.textContent).toContain('loadingPreview')
    expect(container.querySelector('[data-testid="preview"]')).toBeNull()
    expect(getAssetMediaUrl).toHaveBeenCalledWith('project-1', 'asset-1')

    await act(async () => {
      pending.resolve({
        url: '/api/v1/upload/files/signed.mp4',
        expires_at: 1_800_000_000,
      })
      await Bun.sleep(0)
    })

    expect(container.textContent).not.toContain('loadingPreview')
    expect(previewProps!.streamUrl).toBe(
      absoluteMediaUrl('/api/v1/upload/files/signed.mp4'),
    )
    expect(previewProps!.loadFile).toBeUndefined()
    expect(container.querySelector('[data-testid="preview-stream"]')?.textContent).toBe(
      absoluteMediaUrl('/api/v1/upload/files/signed.mp4'),
    )
  })

  test('derives audio mode from the filename and falls back to the numeric asset id', async () => {
    const asset = makeAsset({
      id: 'legacy-id',
      asset_id: '',
      original_name: 'voice.mp3',
      content_type: 'application/octet-stream',
      url: '/api/v1/upload/files/voice.mp3',
    })
    render(<AssetPreviewPanel asset={asset} />)
    await flush()

    expect(getAssetMediaUrl).toHaveBeenCalledWith('project-1', 'legacy-id')
    expect(previewProps!.streamUrl).toBe(
      absoluteMediaUrl('/api/v1/upload/files/stream.mp4'),
    )
    expect(previewProps!.file.filename).toBe('voice.mp3')
  })

  test('falls back to an authenticated blob when the signed stream fails', async () => {
    getAssetMediaUrl.mockImplementation(async () => {
      throw new Error('signing unavailable')
    })
    const asset = makeAsset({
      original_name: 'clip.mp4',
      content_type: 'video/mp4',
      url: '/api/v1/upload/files/clip.mp4',
    })
    const { container } = render(<AssetPreviewPanel asset={asset} />)
    await flush()

    expect(container.textContent).not.toContain('loadingPreview')
    expect(previewProps!.streamUrl).toBeUndefined()
    expect(previewProps!.loadFile).toBeTypeOf('function')
    expect(container.querySelector('[data-testid="preview-loaded"]')?.textContent).toBe('loadable')

    act(() =>
      container.querySelector<HTMLButtonElement>('[data-testid="preview-load"]')!.click(),
    )
    await flush()
    expect(fetchAuthenticatedAssetBlob).toHaveBeenCalledWith(
      absoluteMediaUrl(asset.url),
    )
  })

  test('ignores a stream that resolves after the selected asset changed', async () => {
    const pending = Promise.withResolvers<{ url: string; expires_at: number }>()
    getAssetMediaUrl.mockImplementation(() => pending.promise)
    const video = makeAsset({
      original_name: 'clip.mp4',
      content_type: 'video/mp4',
    })
    const image = makeAsset({
      id: 'asset-2',
      asset_id: 'asset-2',
      original_name: 'cover.png',
      url: '/api/v1/upload/files/cover.png',
    })
    const { container, root } = render(<AssetPreviewPanel asset={video} />)

    act(() => root.render(<AssetPreviewPanel asset={image} />))
    expect(container.querySelector('[data-testid="preview-name"]')?.textContent).toBe('cover.png')

    await act(async () => {
      pending.resolve({
        url: '/api/v1/upload/files/stale.mp4',
        expires_at: 1_800_000_000,
      })
      await Bun.sleep(0)
    })

    expect(container.querySelector('[data-testid="preview-name"]')?.textContent).toBe('cover.png')
    expect(container.querySelector('[data-testid="preview-stream"]')?.textContent).toBe('')
    expect(previewProps!.file.filename).toBe('cover.png')
    expect(previewProps!.streamUrl).toBeUndefined()
  })
})
