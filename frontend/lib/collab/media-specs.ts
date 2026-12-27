import { defaultBlockSpecs } from '@blocknote/core'
import { createElement } from 'react'
import { createRoot } from 'react-dom/client'

import { FileTypeIcon } from '@/components/file-type-icon'
import { requestMediaOpen } from './media-preview'
import { armOrOpenMedia, selectEditorBlock } from './media-click'
import {
  AudioMediaView,
  ImageMediaView,
  VideoMediaView,
  resolveBlockAlign,
  type MediaViewProps,
} from './media-view'

type AnyBlockSpec = (typeof defaultBlockSpecs)[keyof typeof defaultBlockSpecs]

interface MediaProps {
  url?: unknown
  assetId?: unknown
  name?: unknown
  caption?: unknown
  showPreview?: unknown
  previewWidth?: unknown
  previewCentered?: unknown
  previewAlign?: unknown
  customTextColor?: unknown
  customBackgroundColor?: unknown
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

interface MediaBlock {
  id: string
  props: Record<string, unknown>
}

interface BlockUpdateEditor {
  updateBlock(id: string, update: { props: Record<string, unknown> }): void
}

function canUpdateBlocks(editor: unknown): editor is BlockUpdateEditor {
  return (
    typeof editor === 'object' &&
    editor !== null &&
    'updateBlock' in editor &&
    typeof editor.updateBlock === 'function'
  )
}

function mediaProps(props: Record<string, unknown>): MediaProps {
  return props as MediaProps
}

function fallbackName(url: string): string {
  if (!url) return 'file'
  try {
    return decodeURIComponent(url.split('/').pop()?.split('?')[0] ?? 'file')
  } catch {
    return 'file'
  }
}

function bindFileBlockIcon(
  dom: HTMLElement | DocumentFragment,
  props: MediaProps,
  open: () => void,
): (() => void) | undefined {
  const host = dom.querySelector('.bn-file-icon') as HTMLElement | null
  const target = (dom.querySelector('.bn-file-name-with-icon') ??
    dom.querySelector('.bn-file-block-content-wrapper')) as HTMLElement | null
  const url = typeof props.url === 'string' ? props.url : ''
  const name =
    typeof props.name === 'string' && props.name ? props.name : fallbackName(url)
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
    open()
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

type MediaKind = 'image' | 'audio' | 'video'

const MEDIA_VIEWS = {
  image: ImageMediaView,
  audio: AudioMediaView,
  video: VideoMediaView,
} as const

const MEDIA_DEFAULT_NAMES: Record<MediaKind, string> = {
  image: 'image',
  audio: 'audio',
  video: 'video',
}

/**
 * Render image/audio/video blocks with the project's own media views.
 *
 * BlockNote's default audio and video renderers expose the browser's native
 * player chrome; these views render their own controls, loading and error
 * states, and route every source through the authenticated media resolver.
 * The block prop schema is left untouched so existing documents keep loading.
 */
function withMediaView(base: AnyBlockSpec, kind: MediaKind): AnyBlockSpec {
  const spec = base as unknown as MediaSpecShape
  return {
    ...spec,
    config: {
      ...spec.config,
      propSchema: {
        ...(spec.config.propSchema ?? {}),
        ...(kind === 'audio' ? { previewWidth: { default: 0 } } : {}),
        assetId: { default: '' },
        previewCentered: { default: false },
        previewAlign: { default: '' },
        customTextColor: { default: '' },
        customBackgroundColor: { default: '' },
      },
    },
    implementation: {
      ...spec.implementation,
      render(
        this: { blockContentDOMAttributes?: Record<string, string> },
        block: MediaBlock,
        editor: unknown,
      ): RenderResult {
        const props = mediaProps(block.props)
        const url = typeof props.url === 'string' ? props.url : ''
        const assetId = typeof props.assetId === 'string' ? props.assetId : ''
        const name =
          typeof props.name === 'string' && props.name
            ? props.name
            : kind === 'image'
              ? fallbackName(url) || MEDIA_DEFAULT_NAMES.image
              : MEDIA_DEFAULT_NAMES[kind]
        const caption = typeof props.caption === 'string' ? props.caption : ''
        const showPreview = props.showPreview !== false
        const dom = document.createElement('div')
        dom.className = 'colsland-media-block'
        // The default specs' render is wrapped by BlockNote, which stamps the
        // block content class and `data-content-type`; a replaced render owns
        // that step so the preview/history selectors keep working.
        for (const [name, value] of Object.entries(
          this.blockContentDOMAttributes ?? {},
        )) {
          if (name === 'class') dom.className = `${dom.className} ${value}`.trim()
          else dom.setAttribute(name, value)
        }
        if (!dom.hasAttribute('data-content-type')) {
          dom.setAttribute('data-content-type', kind)
        }
        dom.setAttribute('contenteditable', 'false')
        if (typeof props.customTextColor === 'string' && props.customTextColor) {
          dom.style.color = props.customTextColor
        }
        if (
          typeof props.customBackgroundColor === 'string'
          && props.customBackgroundColor
        ) {
          dom.style.backgroundColor = props.customBackgroundColor
          dom.classList.add('colsland-media-colored')
        }
        // The editor's context menu and file navigation read the block's
        // source from these attributes; the replaced render must keep them.
        dom.dataset.url = url
        dom.dataset.name = name
        if (assetId) dom.dataset.assetId = assetId
        const root = createRoot(dom)
        const updater = canUpdateBlocks(editor) ? editor : null
        const request = () =>
          requestMediaOpen({ url, name, mime: '', assetId })
        const activate = () =>
          armOrOpenMedia(
            `${block.id}:${kind}`,
            () => {
              selectEditorBlock(editor, block.id)
            },
            request,
          )
        const align = resolveBlockAlign(
          props.previewAlign,
          props.previewCentered === true,
        )
        const viewProps: MediaViewProps = {
          url,
          assetId,
          name,
          caption,
          width:
            typeof props.previewWidth === 'number' && props.previewWidth > 0
              ? props.previewWidth
              : undefined,
          centered: align === 'center',
          align,
          onWidthChange: updater
            ? (next: number) =>
                updater.updateBlock(block.id, {
                  props: { previewWidth: Math.round(next) },
                })
            : undefined,
          onOpen: activate,
          onCaptionChange: updater
            ? (next: string) => updater.updateBlock(block.id, { props: { caption: next } })
            : undefined,
        }
        /**
         * A block that was explicitly set not to preview is shown as a compact
         * entry that opens the file instead of an inline player.
         */
        if (!showPreview) {
          const note = document.createElement('button')
          note.type = 'button'
          note.className = 'colsland-media-compact'
          note.textContent = name
          note.addEventListener('click', () => viewProps.onOpen?.())
          dom.append(note)
        } else {
          const View = MEDIA_VIEWS[kind]
          root.render(createElement(View, viewProps))
        }
        return {
          dom,
          destroy: () => {
            // ProseMirror may destroy node views while React is rendering;
            // unmounting synchronously triggers a React race warning.
            setTimeout(() => root.unmount(), 0)
          },
        }
      },
    },
  } as unknown as AnyBlockSpec
}

export const authenticatedMediaBlockSpecs: Record<string, AnyBlockSpec> = {
  image: withMediaView(defaultBlockSpecs.image, 'image'),
  audio: withMediaView(defaultBlockSpecs.audio, 'audio'),
  video: withMediaView(defaultBlockSpecs.video, 'video'),
  file: withAuthenticatedFile(defaultBlockSpecs.file),
}

function withAuthenticatedFile(base: AnyBlockSpec): AnyBlockSpec {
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
        previewCentered: { default: false },
        previewAlign: { default: '' },
        customTextColor: { default: '' },
        customBackgroundColor: { default: '' },
      },
    },
    implementation: {
      ...spec.implementation,
      render(
        this: { blockContentDOMAttributes?: Record<string, string> },
        block: MediaBlock,
        editor: unknown,
      ) {
        const result = originalRender.call(this, block, editor)
        const props = block.props as MediaProps
        const url = typeof props.url === 'string' ? props.url : ''
        const name =
          typeof props.name === 'string' && props.name
            ? props.name
            : fallbackName(url)
        const assetId = typeof props.assetId === 'string' ? props.assetId : ''
        const activate = () =>
          armOrOpenMedia(
            `${block.id}:file`,
            () => {
              selectEditorBlock(editor, block.id)
            },
            () => requestMediaOpen({ url, name, mime: '', assetId }),
          )
        const iconCleanup = bindFileBlockIcon(result.dom, props, activate)
        if (!iconCleanup) return result
        const originalDestroy = result.destroy
        return {
          ...result,
          destroy: () => {
            iconCleanup()
            originalDestroy?.()
          },
        }
      },
    },
  } as unknown as AnyBlockSpec
}
