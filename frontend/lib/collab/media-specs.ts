import { defaultBlockSpecs } from '@blocknote/core'
import { createElement } from 'react'
import { createRoot } from 'react-dom/client'

import { FileTypeIcon } from '@/components/file-type-icon'
import { requestMediaOpen } from './media-preview'

import {
  EMPTY_PIXEL,
  acquireMediaUrl,
  externalMediaBlockedLabel,
  getSignedMediaUrl,
  isAllowedMediaUrl,
  mediaUnavailableLabel,
  releaseMediaUrl,
} from './media'

type AnyBlockSpec = (typeof defaultBlockSpecs)[keyof typeof defaultBlockSpecs]

interface MediaProps {
  url?: unknown
  assetId?: unknown
  name?: unknown
}

interface RenderResult {
  dom: HTMLElement | DocumentFragment
  destroy?: () => void
  [key: string]: unknown
}

interface MediaSpecShape {
  config: { propSchema?: Record<string, unknown>; [key: string]: unknown }
  implementation: {
    render?: (block: { props: Record<string, unknown> }, editor: unknown) => RenderResult
    [key: string]: unknown
  }
  [key: string]: unknown
}

function elementTag(element: Element): string {
  return element.tagName.toLowerCase()
}

function setMediaSource(element: Element, source: string): void {
  const tag = elementTag(element)
  if (tag === 'img' || tag === 'video' || tag === 'audio') {
    ;(element as HTMLImageElement | HTMLMediaElement).setAttribute(
      'src',
      source,
    )
    if (tag === 'video' || tag === 'audio') {
      ;(element as HTMLMediaElement).load()
    }
    return
  }
  if (tag === 'a') {
    ;(element as HTMLAnchorElement).href = source
  }
}

function replaceWithNote(
  container: HTMLElement | DocumentFragment,
  element: Element,
  text: string,
): void {
  const documentRef = container.ownerDocument ?? globalThis.document
  if (!documentRef) return
  const note = documentRef.createElement('div')
  note.className = 'colsland-media-unavailable'
  note.textContent = text
  element.replaceWith(note)
}

function bindMedia(
  dom: HTMLElement | DocumentFragment,
  props: MediaProps,
  selector: string,
): (() => void) | undefined {
  const element = dom.querySelector(selector)
  if (!element) return undefined

  const url = typeof props.url === 'string' ? props.url : ''
  const assetId = typeof props.assetId === 'string' ? props.assetId : ''
  if (!url && !assetId) return undefined
  if (!assetId && !isAllowedMediaUrl(url)) {
    replaceWithNote(dom, element, externalMediaBlockedLabel())
    return undefined
  }

  const tag = elementTag(element)
  const fallbackName = url
    ? decodeURIComponent(url.split('/').pop()?.split('?')[0] ?? 'file')
    : 'file'
  const name =
    typeof props.name === 'string' && props.name ? props.name : fallbackName
  const openPreview = (event: Event) => {
    event.preventDefault()
    event.stopPropagation()
    requestMediaOpen({ url, name, mime: '', assetId })
  }
  if (tag === 'img' || tag === 'a') {
    element.addEventListener('click', openPreview)
  }

  // Do not let the browser request the protected URL before it is authorized.
  if (tag === 'img') {
    ;(element as HTMLImageElement).src = EMPTY_PIXEL
  } else if (tag === 'video' || tag === 'audio') {
    element.removeAttribute('src')
    element.setAttribute('preload', 'metadata')
  } else if (tag === 'a') {
    element.setAttribute('href', '#')
  }

  let disposed = false
  let refreshTimer: number | undefined
  let release: (() => void) | null = null

  const apply = async (forceRefresh = false) => {
    try {
      if (assetId) {
        const signed = await getSignedMediaUrl(assetId, { force: forceRefresh })
        if (disposed) return
        setMediaSource(element, signed.url)
        const delay = Math.max(
          5_000,
          signed.expiresAt * 1000 - Date.now() - 60_000,
        )
        refreshTimer = window.setTimeout(() => {
          void apply(true)
        }, delay)
        return
      }
      const blobUrl = await acquireMediaUrl(url)
      if (disposed) {
        releaseMediaUrl(url)
        return
      }
      release = () => releaseMediaUrl(url)
      setMediaSource(element, blobUrl)
    } catch {
      if (!disposed) replaceWithNote(dom, element, mediaUnavailableLabel())
    }
  }

  void apply()

  return () => {
    disposed = true
    if (refreshTimer !== undefined) window.clearTimeout(refreshTimer)
    if (tag === 'img' || tag === 'a') {
      element.removeEventListener('click', openPreview)
    }
    release?.()
  }
}

function bindFileBlockIcon(
  dom: HTMLElement | DocumentFragment,
  props: MediaProps,
): (() => void) | undefined {
  const host = dom.querySelector('.bn-file-icon') as HTMLElement | null
  const target = (dom.querySelector('.bn-file-name-with-icon') ??
    dom.querySelector('.bn-file-block-content-wrapper')) as HTMLElement | null
  const url = typeof props.url === 'string' ? props.url : ''
  const fallbackName = url
    ? decodeURIComponent(url.split('/').pop()?.split('?')[0] ?? 'file')
    : 'file'
  const name =
    typeof props.name === 'string' && props.name ? props.name : fallbackName
  const assetId = typeof props.assetId === 'string' ? props.assetId : ''

  let unmountIcon: (() => void) | undefined
  if (host && name) {
    host.textContent = ''
    const root = createRoot(host)
    root.render(
      createElement(FileTypeIcon, { filename: name, className: 'h-4 w-4' }),
    )
    unmountIcon = () => {
      // ProseMirror may destroy node views while React is rendering the
      // editor; unmounting synchronously triggers a React race warning.
      setTimeout(() => root.unmount(), 0)
    }
  }

  const onClick = (event: Event) => {
    event.preventDefault()
    event.stopPropagation()
    requestMediaOpen({ url, name, mime: '', assetId })
  }
  if (target && (url || assetId)) {
    target.addEventListener('click', onClick, true)
  }

  if (!unmountIcon && !target) return undefined
  return () => {
    unmountIcon?.()
    target?.removeEventListener('click', onClick, true)
  }
}

function withAuthenticatedMedia(
  base: AnyBlockSpec,
  selector: string,
): AnyBlockSpec {
  const spec = base as unknown as MediaSpecShape
  const originalRender = spec.implementation.render
  if (!originalRender) return base
  return {
    ...spec,
    config: {
      ...spec.config,
      propSchema: {
        ...(spec.config.propSchema ?? {}),
        assetId: { default: '' },
      },
    },
    implementation: {
      ...spec.implementation,
      render: function (
        this: { blockContentDOMAttributes?: Record<string, string> },
        block: { props: Record<string, unknown> },
        editor: unknown,
      ) {
        // Default renderers read `this.blockContentDOMAttributes`; keep the
        // context BlockNote passed to the spec.
        const result = originalRender.call(this, block, editor)
        const mediaCleanup = bindMedia(
          result.dom,
          block.props as MediaProps,
          selector,
        )
        const iconCleanup =
          selector === 'a'
            ? bindFileBlockIcon(result.dom, block.props as MediaProps)
            : undefined
        if (!mediaCleanup && !iconCleanup) return result
        const originalDestroy = result.destroy
        return {
          ...result,
          destroy: () => {
            mediaCleanup?.()
            iconCleanup?.()
            originalDestroy?.()
          },
        }
      },
    },
  } as unknown as AnyBlockSpec
}

export const authenticatedMediaBlockSpecs: Record<string, AnyBlockSpec> = {
  image: withAuthenticatedMedia(defaultBlockSpecs.image, 'img'),
  audio: withAuthenticatedMedia(defaultBlockSpecs.audio, 'audio'),
  video: withAuthenticatedMedia(defaultBlockSpecs.video, 'video'),
  file: withAuthenticatedMedia(defaultBlockSpecs.file, 'a'),
}
