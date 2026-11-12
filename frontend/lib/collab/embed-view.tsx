'use client'

import { createBlockSpec, defaultBlockSpecs } from '@blocknote/core'
import * as React from 'react'
import { createElement } from 'react'
import { createRoot } from 'react-dom/client'
import { ExternalLink, Globe, Pencil, Play } from 'lucide-react'

import './embed-view.css'

/**
 * Web embeds are stored as a URL and rendered as a click-to-load facade: no
 * third-party request happens until the reader explicitly asks for the page.
 */

const LABELS = {
  en: {
    load: 'Load page',
    hint: 'The site loads only when you click. Third-party content may set cookies.',
    openExternal: 'Open in a new tab',
    edit: 'Change link',
    placeholder: 'Paste a web page or video URL',
    apply: 'Embed',
    invalid: 'Only http(s) links can be embedded.',
    blocked: 'This site may refuse to be embedded.',
  },
  zh: {
    load: '加载页面',
    hint: '点击后才会请求该网站，第三方内容可能设置 Cookie。',
    openExternal: '在新标签页打开',
    edit: '修改链接',
    placeholder: '粘贴网页或视频链接',
    apply: '嵌入',
    invalid: '仅支持 http(s) 链接。',
    blocked: '该网站可能不允许被嵌入。',
  },
} as const

type LabelKey = keyof (typeof LABELS)['en']

function embedLabel(key: LabelKey): string {
  const lang =
    typeof document !== 'undefined' ? document.documentElement.lang : ''
  return lang.startsWith('zh') ? LABELS.zh[key] : LABELS.en[key]
}

/**
 * Turn a page URL into the URL that should be framed. Known video sites need
 * their player URL; everything else is used as-is (the site decides whether it
 * may be framed).
 */
export function resolveEmbedUrl(raw: string): string | null {
  const value = raw.trim()
  if (!value) return null
  let parsed: URL
  try {
    parsed = new URL(value)
  } catch {
    return null
  }
  if (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') return null
  const host = parsed.hostname.replace(/^www\./, '').toLowerCase()

  if (host === 'player.bilibili.com') return parsed.toString()
  if (host === 'bilibili.com' || host.endsWith('.bilibili.com')) {
    const bvid = parsed.pathname.match(/\/video\/(BV[0-9A-Za-z]+)/)?.[1]
    if (bvid) {
      return `https://player.bilibili.com/player.html?bvid=${bvid}&autoplay=0`
    }
    return null
  }

  if (host === 'youtu.be') {
    const id = parsed.pathname.split('/').filter(Boolean)[0]
    if (id) return `https://www.youtube.com/embed/${id}`
  }
  if (host === 'youtube.com' || host.endsWith('.youtube.com')) {
    if (parsed.pathname.startsWith('/embed/')) return parsed.toString()
    const id = parsed.searchParams.get('v')
    if (id) return `https://www.youtube.com/embed/${id}`
    return null
  }

  if (host === 'vimeo.com' || host.endsWith('.vimeo.com')) {
    if (host === 'player.vimeo.com') return parsed.toString()
    const id = parsed.pathname.match(/\/(\d+)/)?.[1]
    if (id) return `https://player.vimeo.com/video/${id}`
  }

  return parsed.toString()
}

/**
 * Extract the framed URL from an `<iframe>` tag copied from another page.
 * Protocol-relative sources are upgraded to https; unsafe schemes are rejected.
 */
export function extractIframeSource(value: string): string | null {
  if (!value || !/<iframe\b/i.test(value)) return null
  const match = /<iframe\b[^>]*\bsrc\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))/i.exec(value)
  let source = (match?.[1] ?? match?.[2] ?? match?.[3] ?? '').trim()
  if (!source) return null
  source = source.replace(/&amp;/g, '&')
  if (source.startsWith('//')) source = `https:${source}`
  return resolveEmbedUrl(source) ? source : null
}

interface ClipboardLike {
  getData(type: string): string
}

interface EmbedInserter {
  getTextCursorPosition(): { block: unknown }
  insertBlocks(blocks: unknown[], reference: unknown, placement: 'after'): unknown
}

function canInsertBlocks(editor: unknown): editor is EmbedInserter {
  return (
    typeof editor === 'object' &&
    editor !== null &&
    'getTextCursorPosition' in editor &&
    typeof editor.getTextCursorPosition === 'function' &&
    'insertBlocks' in editor &&
    typeof editor.insertBlocks === 'function'
  )
}

/** Create an embed block from a pasted iframe tag, preserving the site URL. */
export function insertPastedEmbed(
  editor: unknown,
  clipboard: ClipboardLike | null | undefined,
): boolean {
  if (!clipboard || !canInsertBlocks(editor)) return false
  const source =
    extractIframeSource(clipboard.getData('text/html'))
    ?? extractIframeSource(clipboard.getData('text/plain'))
  if (!source) return false
  const target = editor.getTextCursorPosition().block
  editor.insertBlocks([{ type: 'embed', props: { url: source } }], target, 'after')
  return true
}

/**
 * Create an embed block from a bare URL pasted into an empty paragraph.
 * Otherwise the editor's link paste rule turns it into an inline link chip;
 * URLs pasted inside running text keep that inline behaviour.
 */
export function insertPastedUrl(
  editor: unknown,
  clipboard: ClipboardLike | null | undefined,
): boolean {
  if (!clipboard || !canInsertBlocks(editor)) return false
  const value = clipboard.getData('text/plain').trim()
  if (!value || /\s/.test(value) || !resolveEmbedUrl(value)) return false
  const target = editor.getTextCursorPosition().block as {
    type?: string
    content?: unknown
  }
  const empty =
    target?.type === 'paragraph' &&
    (target.content === undefined ||
      (Array.isArray(target.content) && target.content.length === 0))
  if (!empty) return false
  editor.insertBlocks([{ type: 'embed', props: { url: value } }], target, 'after')
  return true
}

function hostLabel(raw: string): string {
  try {
    return new URL(raw).hostname.replace(/^www\./, '')
  } catch {
    return raw
  }
}

export interface EmbedViewProps {
  url: string
  title?: string
  editable?: boolean
  onChange?: (next: { url: string; title: string }) => void
}

export function EmbedView({ url, title, editable = false, onChange }: EmbedViewProps) {
  const inputRef = React.useRef<HTMLInputElement | null>(null)
  const [draft, setDraft] = React.useState(url)
  const [editing, setEditing] = React.useState(!url)
  const [loaded, setLoaded] = React.useState(false)
  const [invalid, setInvalid] = React.useState(false)

  const source = resolveEmbedUrl(url)

  React.useEffect(() => {
    setDraft(url)
    setEditing(!url)
    setLoaded(false)
    setInvalid(false)
  }, [url])

  // ProseMirror handles clicks inside a node view on mouseup and calls
  // view.focus(), which blurs the control the browser just focused. Keep the
  // URL field's mousedown native so one click is enough to start typing.
  React.useEffect(() => {
    const input = inputRef.current
    if (!input) return
    const keepNativeFocus = (event: MouseEvent) => event.stopPropagation()
    input.addEventListener('mousedown', keepNativeFocus)
    return () => input.removeEventListener('mousedown', keepNativeFocus)
  }, [editing, source])

  // Opening the editor from the card's pencil should put the caret in the URL.
  const wasEditingRef = React.useRef(editing)
  React.useEffect(() => {
    if (editing && !wasEditingRef.current) {
      inputRef.current?.focus()
      inputRef.current?.select()
    }
    wasEditingRef.current = editing
  }, [editing])

  const commit = () => {
    // Read the DOM value: ProseMirror can swallow the synthetic input event in
    // some environments, leaving the controlled draft stale.
    const value = inputRef.current?.value ?? draft
    const next = resolveEmbedUrl(value)
    setInvalid(!next)
    if (!next || !onChange) return
    onChange({ url: value.trim(), title: title ?? '' })
    setEditing(false)
  }

  const rootRef = React.useRef<HTMLDivElement | null>(null)
  // The editor context menu switches the block into edit mode by dispatching
  // this event; the menu lives outside this React root.
  React.useEffect(() => {
    const root = rootRef.current
    if (!root) return
    const startEditing = () => {
      setEditing(true)
      inputRef.current?.focus()
    }
    root.addEventListener('colsland-embed-edit', startEditing)
    return () => root.removeEventListener('colsland-embed-edit', startEditing)
  }, [])

  const editorSurface = (
      <div className="colsland-embed-editor">
        <input
          ref={inputRef}
          className="colsland-embed-input"
          value={draft}
          placeholder={embedLabel('placeholder')}
          aria-label={embedLabel('placeholder')}
          onChange={event => setDraft(event.target.value)}
          onPaste={event => {
            // ProseMirror handles paste on the editor root and cancels the
            // browser default even when the event comes from this field; keep
            // the native paste so text lands in the URL input.
            event.stopPropagation()
            const html = event.clipboardData?.getData('text/html') ?? ''
            const text = event.clipboardData?.getData('text/plain') ?? ''
            const source = extractIframeSource(html) ?? extractIframeSource(text)
            if (!source) return
            event.preventDefault()
            setDraft(source)
            setInvalid(false)
          }}
          onKeyDown={event => {
            event.stopPropagation()
            if (event.key === 'Enter') commit()
          }}
        />
        <button
          type="button"
          className="colsland-embed-button"
          disabled={!editable}
          onClick={commit}
        >
          {embedLabel('apply')}
        </button>
        {invalid && <p className="colsland-embed-error">{embedLabel('invalid')}</p>}
      </div>
  )

  const frameSurface = (
      <div className="colsland-embed-frame-wrap">
        <iframe
          className="colsland-embed-frame"
          src={source ?? ''}
          title={title || hostLabel(url)}
          loading="lazy"
          referrerPolicy="strict-origin-when-cross-origin"
          sandbox="allow-scripts allow-same-origin allow-popups allow-presentation"
          allow="autoplay; fullscreen; picture-in-picture; encrypted-media"
          allowFullScreen
        />
      </div>
  )

  const cardSurface = (
    <div className="colsland-embed-card">
      <span className="colsland-embed-icon" aria-hidden="true">
        <Globe />
      </span>
      <div className="colsland-embed-meta">
        <span className="colsland-embed-title">{title || hostLabel(url)}</span>
        <span className="colsland-embed-url">{url}</span>
        <span className="colsland-embed-hint">{embedLabel('hint')}</span>
      </div>
      <a
        className="colsland-embed-icon-button"
        href={url}
        target="_blank"
        rel="noreferrer noopener"
        aria-label={embedLabel('openExternal')}
        onClick={event => event.stopPropagation()}
      >
        <ExternalLink />
      </a>
      {editable && onChange && (
        <button
          type="button"
          className="colsland-embed-icon-button"
          aria-label={embedLabel('edit')}
          onClick={() => setEditing(true)}
        >
          <Pencil />
        </button>
      )}
      <button
        type="button"
        className="colsland-embed-button"
        onClick={() => setLoaded(true)}
      >
        <Play aria-hidden="true" />
        {embedLabel('load')}
      </button>
    </div>
  )

  return (
    <div className="colsland-embed-root" ref={rootRef}>
      {editing || !source ? editorSurface : loaded ? frameSurface : cardSurface}
    </div>
  )
}

type AnyBlockSpec = (typeof defaultBlockSpecs)[keyof typeof defaultBlockSpecs]

interface EmbedBlock {
  id: string
  props: Record<string, unknown>
}

interface EmbedEditor {
  updateBlock(id: string, update: { props: Record<string, unknown> }): void
  isEditable?: boolean
  focus?: () => void
}

function canUpdate(editor: unknown): editor is EmbedEditor {
  return (
    typeof editor === 'object' &&
    editor !== null &&
    'updateBlock' in editor &&
    typeof editor.updateBlock === 'function'
  )
}

const embedImplementation = {
  render(
    this: { blockContentDOMAttributes?: Record<string, string> },
    block: EmbedBlock,
    editor: unknown,
  ) {
    const dom = document.createElement('div')
    dom.className = 'colsland-embed-block'
    for (const [name, value] of Object.entries(
      this.blockContentDOMAttributes ?? {},
    )) {
      if (name === 'class') dom.className = `${dom.className} ${value}`.trim()
      else dom.setAttribute(name, value)
    }
    if (!dom.hasAttribute('data-content-type')) {
      dom.setAttribute('data-content-type', 'embed')
    }
    const textColor = block.props.customTextColor
    const backgroundColor = block.props.customBackgroundColor
    if (typeof textColor === 'string' && textColor) dom.style.color = textColor
    if (typeof backgroundColor === 'string' && backgroundColor) {
      dom.style.backgroundColor = backgroundColor
      dom.classList.add('colsland-media-colored')
    }
    const root = createRoot(dom)
    const updater = canUpdate(editor) ? editor : null
    let current = {
      url: typeof block.props.url === 'string' ? block.props.url : '',
      title: typeof block.props.title === 'string' ? block.props.title : '',
    }
    const renderView = () => {
      // The editor context menu resolves the embed source from the block DOM.
      if (current.url) dom.setAttribute('data-url', current.url)
      else dom.removeAttribute('data-url')
      root.render(
        createElement(EmbedView, {
          ...current,
          editable: Boolean(updater && updater.isEditable !== false),
          onChange: updater
            ? next => {
                current = next
                updater.updateBlock(block.id, { props: next })
                renderView()
                // Committing replaces the URL field; return focus to the editor
                // so document shortcuts (undo/redo) keep working.
                updater.focus?.()
              }
            : undefined,
        }),
      )
    }
    renderView()
    return {
      dom,
      destroy: () => {
        // ProseMirror may destroy node views while React is rendering.
        setTimeout(() => root.unmount(), 0)
      },
    }
  },
  parse: () => undefined,
  toExternalHTML: () => undefined,
}

export const embedBlockSpec = createBlockSpec(
  {
    type: 'embed',
    propSchema: {
      url: { default: '' },
      title: { default: '' },
      customTextColor: { default: '' },
      customBackgroundColor: { default: '' },
    },
    content: 'none',
  },
  embedImplementation,
)() as unknown as AnyBlockSpec
