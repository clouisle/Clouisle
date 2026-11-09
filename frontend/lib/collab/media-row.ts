import { createBlockSpec, defaultBlockSpecs } from '@blocknote/core'
import { createElement } from 'react'
import { createRoot } from 'react-dom/client'

import { FileTypeIcon } from '@/components/file-type-icon'
import { requestMediaOpen } from './media-preview'
import {
  acquireMediaUrl,
  externalMediaBlockedLabel,
  getSignedMediaUrl,
  isAllowedMediaUrl,
  mediaUnavailableLabel,
  releaseMediaUrl,
} from './media'

type AnyBlockSpec = (typeof defaultBlockSpecs)[keyof typeof defaultBlockSpecs]

export type MediaKind = 'image' | 'video' | 'audio' | 'file'

export interface MediaRowItem {
  url: string
  name: string
  assetId: string
  mime: string
  kind: MediaKind
  size: number
}

interface RowBlock {
  id: string
  props: { items: string }
}

interface RowEditor {
  updateBlock: (id: string, update: { props: { items: string } }) => void
}

interface RenderResult {
  dom: HTMLElement
  destroy?: () => void
}

export function mediaKindFromMime(mime: string): MediaKind {
  if (mime.startsWith('image/')) return 'image'
  if (mime.startsWith('video/')) return 'video'
  if (mime.startsWith('audio/')) return 'audio'
  return 'file'
}

export function parseMediaRowItems(raw: unknown): MediaRowItem[] {
  if (typeof raw !== 'string' || !raw) return []
  try {
    const parsed = JSON.parse(raw)
    if (!Array.isArray(parsed)) return []
    return parsed.flatMap((entry): MediaRowItem[] => {
      if (!entry || typeof entry !== 'object') return []
      const record = entry as Record<string, unknown>
      if (typeof record.url !== 'string' || !record.url) return []
      const mime = typeof record.mime === 'string' ? record.mime : ''
      const kind =
        record.kind === 'image' ||
        record.kind === 'video' ||
        record.kind === 'audio' ||
        record.kind === 'file'
          ? record.kind
          : mediaKindFromMime(mime)
      return [
        {
          url: record.url,
          name: typeof record.name === 'string' ? record.name : record.url,
          assetId: typeof record.assetId === 'string' ? record.assetId : '',
          mime,
          kind,
          size: typeof record.size === 'number' ? record.size : 0,
        },
      ]
    })
  } catch {
    return []
  }
}

function formatFileSize(bytes: number): string {
  if (!bytes) return ''
  const units = ['B', 'KB', 'MB', 'GB']
  let value = bytes
  let index = 0
  while (value >= 1024 && index < units.length - 1) {
    value /= 1024
    index += 1
  }
  return `${value.toFixed(value >= 10 || index === 0 ? 0 : 1)} ${units[index]}`
}

function createNote(documentRef: Document, text: string): HTMLElement {
  const note = documentRef.createElement('div')
  note.className = 'colsland-media-unavailable'
  note.textContent = text
  return note
}

function applyMediaSource(
  element: HTMLElement,
  item: MediaRowItem,
  documentRef: Document,
  cleanups: (() => void)[],
): void {
  let disposed = false
  let release: (() => void) | null = null
  let refreshTimer: number | undefined

  const apply = async (force = false) => {
    try {
      let source: string
      if (item.assetId) {
        const signed = await getSignedMediaUrl(item.assetId, { force })
        source = signed.url
        const delay = Math.max(
          5_000,
          signed.expiresAt * 1000 - Date.now() - 60_000,
        )
        refreshTimer = window.setTimeout(() => void apply(true), delay)
      } else if (isAllowedMediaUrl(item.url)) {
        source = await acquireMediaUrl(item.url)
        release = () => releaseMediaUrl(item.url)
      } else {
        element.replaceWith(createNote(documentRef, externalMediaBlockedLabel()))
        return
      }
      if (disposed) {
        release?.()
        return
      }
      if (item.kind === 'file') {
        element.setAttribute('href', source)
      } else {
        element.setAttribute('src', source)
        if (item.kind === 'video' || item.kind === 'audio') {
          ;(element as HTMLMediaElement).load()
        }
      }
    } catch {
      if (!disposed) {
        element.replaceWith(createNote(documentRef, mediaUnavailableLabel()))
      }
    }
  }

  void apply()
  cleanups.push(() => {
    disposed = true
    if (refreshTimer !== undefined) window.clearTimeout(refreshTimer)
    release?.()
  })
}

function mountFileIcon(
  host: HTMLElement,
  item: MediaRowItem,
  cleanups: (() => void)[],
): void {
  const root = createRoot(host)
  root.render(
    createElement(FileTypeIcon, {
      filename: item.name,
      mimeType: item.mime,
      className: 'h-10 w-10',
    }),
  )
  cleanups.push(() => {
    // Never unmount a React root while the editor is rendering.
    setTimeout(() => root.unmount(), 0)
  })
}

function renderRowItem(
  documentRef: Document,
  item: MediaRowItem,
  index: number,
  block: RowBlock,
  editor: RowEditor,
  cleanups: (() => void)[],
): HTMLElement {
  const wrapper = documentRef.createElement('div')
  wrapper.className = 'colsland-media-row-item'
  wrapper.dataset.mediaRowItem = 'true'
  wrapper.dataset.mediaUrl = item.url
  wrapper.dataset.mediaName = item.name
  wrapper.dataset.mediaMime = item.mime
  wrapper.dataset.mediaAssetId = item.assetId
  wrapper.dataset.mediaKind = item.kind

  const openPreview = (event?: Event) => {
    event?.preventDefault()
    event?.stopPropagation()
    requestMediaOpen({
      url: item.url,
      name: item.name,
      mime: item.mime,
      assetId: item.assetId,
    })
  }

  if (item.kind === 'file') {
    wrapper.classList.add('colsland-media-row-item-file')

    const card = documentRef.createElement('button')
    card.type = 'button'
    card.className = 'colsland-media-row-file-card'
    card.addEventListener('click', openPreview)

    const info = documentRef.createElement('span')
    info.className = 'colsland-media-row-file-info'

    const label = documentRef.createElement('span')
    label.className = 'colsland-media-row-file-name'
    label.textContent = item.name
    info.append(label)

    const size = formatFileSize(item.size)
    if (size) {
      const meta = documentRef.createElement('span')
      meta.className = 'colsland-media-row-file-size'
      meta.textContent = size
      info.append(meta)
    }

    const iconHost = documentRef.createElement('span')
    iconHost.className = 'colsland-media-row-file-icon'
    mountFileIcon(iconHost, item, cleanups)

    card.append(info, iconHost)
    wrapper.append(card)
  } else {
    const tagName = item.kind === 'image' ? 'img' : item.kind
    const media = documentRef.createElement(tagName)
    media.className = 'colsland-media-row-media'
    if (item.kind === 'video' || item.kind === 'audio') {
      media.setAttribute('controls', 'true')
      media.setAttribute('preload', 'metadata')
    } else {
      media.setAttribute('alt', item.name)
      media.addEventListener('click', openPreview)
    }
    const label = documentRef.createElement('span')
    label.className = 'colsland-media-row-name'
    label.textContent = item.name
    wrapper.append(media, label)
    applyMediaSource(media, item, documentRef, cleanups)
  }

  const remove = documentRef.createElement('button')
  remove.type = 'button'
  remove.className = 'colsland-media-row-remove'
  remove.setAttribute('aria-label', 'Remove')
  remove.textContent = '×'
  remove.addEventListener('mousedown', event => event.preventDefault())
  remove.addEventListener('click', event => {
    event.preventDefault()
    event.stopPropagation()
    const items = parseMediaRowItems(block.props.items).filter(
      (_item, itemIndex) => itemIndex !== index,
    )
    editor.updateBlock(block.id, {
      props: { items: JSON.stringify(items) },
    })
  })
  wrapper.append(remove)
  return wrapper
}

const mediaRowImplementation = {
  render(block: RowBlock, editor: RowEditor): RenderResult {
    const documentRef = document
    const dom = documentRef.createElement('div')
    dom.className = 'colsland-media-row'
    dom.setAttribute('contenteditable', 'false')
    const cleanups: (() => void)[] = []
    const items = parseMediaRowItems(block.props.items)
    items.forEach((item, index) => {
      dom.append(
        renderRowItem(documentRef, item, index, block, editor, cleanups),
      )
    })
    return {
      dom,
      destroy: () => {
        for (const cleanup of cleanups) cleanup()
      },
    }
  },
  parse: () => undefined,
  toExternalHTML: () => undefined,
}

export const mediaRowSpec = createBlockSpec(
  {
    type: 'mediaRow',
    propSchema: { items: { default: '[]' } },
    content: 'none',
  },
  mediaRowImplementation,
)() as unknown as AnyBlockSpec
