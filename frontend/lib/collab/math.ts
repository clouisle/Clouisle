'use client'

import {
  createBlockSpec,
  createExtension,
  createInlineContentSpec,
  defaultBlockSpecs,
} from '@blocknote/core'
import katex from 'katex'
import { Plugin, TextSelection } from '@tiptap/pm/state'
import { Decoration, DecorationSet, type EditorView } from '@tiptap/pm/view'
import './math.css'

/**
 * Formula nodes for Colsland documents.
 *
 * The LaTeX source is the only stored property, so it survives collaboration
 * history, version restore and Yjs reconnects. Rendering is always derived from
 * that source; pasted or remote HTML is never treated as math markup.
 */
export const MATH_INLINE_TYPE = 'mathInline'
export const MATH_BLOCK_TYPE = 'mathBlock'

export type MathNodeType = typeof MATH_INLINE_TYPE | typeof MATH_BLOCK_TYPE

export interface MathLabels {
  formula: string
  edit: string
  copy: string
  copied: string
  apply: string
  cancel: string
  invalid: string
  empty: string
  input: string
  placeholder: string
}

const defaultLabels: MathLabels = {
  formula: 'Formula',
  edit: 'Edit formula',
  copy: 'Copy formula',
  copied: 'Copied',
  apply: 'Apply',
  cancel: 'Cancel',
  invalid: 'Invalid formula',
  empty: 'Formula cannot be empty',
  input: 'LaTeX formula',
  placeholder: 'Enter LaTeX',
}

let labels: MathLabels = { ...defaultLabels }

export function getMathLabels(): MathLabels {
  return labels
}

/** Localize formula controls and update already mounted formula nodes. */
export function setMathLabels(next: Partial<MathLabels>): void {
  labels = { ...labels, ...next }
  if (typeof document === 'undefined') return
  for (const root of document.querySelectorAll<HTMLElement>(
    '[data-colsland-math]',
  )) {
    applyMathLabels(root)
  }
}

export function formatMathMarkdown(type: MathNodeType, latex: string): string {
  const delimiter = type === MATH_BLOCK_TYPE ? '$$' : '$'
  return `${delimiter}${latex}${delimiter}`
}

export interface MathRenderResult {
  html: string
  error: string | null
}

/**
 * Render LaTeX with KaTeX. `trust` stays disabled so commands such as `\href`
 * and `\htmlClass` cannot inject links, scripts or arbitrary attributes. The
 * caller keeps the original source in the node props when this fails.
 */
export function renderMath(latex: string, displayMode: boolean): MathRenderResult {
  const source = latex ?? ''
  if (!source.trim()) return { html: '', error: labels.invalid }
  try {
    return {
      html: katex.renderToString(source, {
        displayMode,
        throwOnError: true,
        trust: false,
        strict: 'ignore',
        output: 'html',
      }),
      error: null,
    }
  } catch (error) {
    return {
      html: '',
      error: error instanceof Error ? error.message : labels.invalid,
    }
  }
}

export interface MathTarget {
  type: MathNodeType
  latex: string
  element: HTMLElement
}

/** Resolve the formula node under a DOM target (context menu, dblclick). */
export function mathTargetFromElement(target: Element | null): MathTarget | null {
  const element = target?.closest<HTMLElement>('[data-colsland-math]') ?? null
  if (!element) return null
  const type: MathNodeType =
    element.dataset.mathType === 'block' ? MATH_BLOCK_TYPE : MATH_INLINE_TYPE
  const latex = element.dataset.mathLatex ?? element.dataset.latex ?? ''
  return { type, latex, element }
}

export const MATH_EDIT_EVENT = 'colsland-math-edit'

/** Ask a mounted formula node to open its source editor. */
export function requestMathEdit(element: HTMLElement | null): void {
  element?.dispatchEvent(new CustomEvent(MATH_EDIT_EVENT))
}

function applyMathLabels(root: HTMLElement): void {
  const current = getMathLabels()
  const markdown = root.dataset.mathMarkdown ?? root.dataset.latex ?? ''
  root.setAttribute('aria-label', `${current.formula}: ${markdown}`)
  root.title = current.formula

  const edit = root.querySelector<HTMLButtonElement>('[data-math-edit]')
  if (edit) {
    edit.textContent = current.edit
    edit.title = current.edit
    edit.setAttribute('aria-label', current.edit)
  }
  const copy = root.querySelector<HTMLButtonElement>('[data-math-copy]')
  if (copy) {
    const copied = copy.dataset.mathCopied === 'true'
    copy.textContent = copied ? current.copied : current.copy
    copy.title = copied ? current.copied : current.copy
    copy.setAttribute('aria-label', copy.title)
  }
  const input = root.querySelector<HTMLInputElement | HTMLTextAreaElement>(
    '.colsland-math-input',
  )
  if (input) {
    input.setAttribute('aria-label', current.input)
    input.placeholder = current.placeholder
  }
  const apply = root.querySelector<HTMLButtonElement>('[data-math-apply]')
  if (apply) {
    apply.textContent = current.apply
    apply.setAttribute('aria-label', current.apply)
  }
  const cancel = root.querySelector<HTMLButtonElement>('[data-math-cancel]')
  if (cancel) {
    cancel.textContent = current.cancel
    cancel.setAttribute('aria-label', current.cancel)
  }
  const errorLabel = root.querySelector<HTMLElement>('.colsland-math-error-label')
  if (errorLabel) errorLabel.textContent = current.invalid
}

export interface MathDomOptions {
  type: MathNodeType
  latex: string
  canEdit?: () => boolean
  onChange?: (latex: string) => void
}

export interface MathDomHandle {
  dom: HTMLElement
  destroy: () => void
  getLatex: () => string
}

/**
 * Build the interactive formula DOM shared by inline and block nodes.
 * Read-only checks happen at interaction time so an open document can switch
 * between editing and history/read-only without rebuilding its nodes.
 */
export function createMathDom(options: MathDomOptions): MathDomHandle {
  const inline = options.type === MATH_INLINE_TYPE
  const canEdit = () =>
    options.canEdit?.() !== false && Boolean(options.onChange)
  let currentLatex = options.latex ?? ''
  let editing = false
  let copiedTimer: number | undefined

  const dom = document.createElement(inline ? 'span' : 'div')
  dom.className = `colsland-math ${inline ? 'colsland-math-inline' : 'colsland-math-block'}`
  dom.contentEditable = 'false'
  dom.setAttribute('data-colsland-math', '')
  dom.dataset.mathType = inline ? 'inline' : 'block'

  const renderEl = document.createElement(inline ? 'span' : 'div')
  renderEl.className = 'colsland-math-render'

  const actions = document.createElement('span')
  actions.className = 'colsland-math-actions'

  const copyButton = document.createElement('button')
  copyButton.type = 'button'
  copyButton.className = 'colsland-math-action colsland-math-copy-button'
  copyButton.dataset.mathCopy = 'true'
  copyButton.addEventListener('mousedown', event => event.preventDefault())
  copyButton.addEventListener('click', event => {
    event.preventDefault()
    event.stopPropagation()
    void copySource()
  })

  let editButton: HTMLButtonElement | null = null
  if (options.onChange) {
    editButton = document.createElement('button')
    editButton.type = 'button'
    editButton.className = 'colsland-math-action colsland-math-edit-button'
    editButton.dataset.mathEdit = 'true'
    editButton.addEventListener('mousedown', event => event.preventDefault())
    editButton.addEventListener('click', event => {
      event.preventDefault()
      event.stopPropagation()
      beginEdit()
    })
  }
  if (editButton) actions.append(editButton)
  actions.append(copyButton)

  const editorEl = document.createElement(inline ? 'span' : 'div')
  editorEl.className = 'colsland-math-editor'
  editorEl.hidden = true

  const input = document.createElement(inline ? 'input' : 'textarea') as
    | HTMLInputElement
    | HTMLTextAreaElement
  input.className = 'colsland-math-input'
  if (!inline && input instanceof HTMLTextAreaElement) input.rows = 2
  const applyButton = document.createElement('button')
  applyButton.type = 'button'
  applyButton.className = 'colsland-math-action colsland-math-apply-button'
  applyButton.dataset.mathApply = 'true'
  const cancelButton = document.createElement('button')
  cancelButton.type = 'button'
  cancelButton.className = 'colsland-math-action colsland-math-cancel-button'
  cancelButton.dataset.mathCancel = 'true'
  const editError = document.createElement('span')
  editError.className = 'colsland-math-edit-error'
  editError.setAttribute('role', 'alert')
  editorEl.append(input, applyButton, cancelButton, editError)

  // ProseMirror owns key/mouse handling on the editor root. Keep the source
  // field naturally focusable without bubbling those events into the document.
  for (const target of [editorEl, input]) {
    target.addEventListener('mousedown', event => event.stopPropagation())
  }
  input.addEventListener('click', event => event.stopPropagation())
  input.addEventListener('paste', event => event.stopPropagation())
  input.addEventListener('keydown', event => {
    if (!(event instanceof KeyboardEvent)) return
    event.stopPropagation()
    if (event.key === 'Escape') {
      event.preventDefault()
      cancelEdit()
      return
    }
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
      event.preventDefault()
      commitEdit()
    }
  })
  applyButton.addEventListener('mousedown', event => event.preventDefault())
  applyButton.addEventListener('click', event => {
    event.preventDefault()
    event.stopPropagation()
    commitEdit()
  })
  cancelButton.addEventListener('mousedown', event => event.preventDefault())
  cancelButton.addEventListener('click', event => {
    event.preventDefault()
    event.stopPropagation()
    cancelEdit()
  })

  dom.append(renderEl, actions, editorEl)

  const onRequestEdit = () => beginEdit()
  dom.addEventListener(MATH_EDIT_EVENT, onRequestEdit)

  function updateDisplay(): void {
    dom.dataset.latex = currentLatex
    dom.dataset.mathLatex = currentLatex
    dom.dataset.mathMarkdown = formatMathMarkdown(options.type, currentLatex)
    const rendered = renderMath(currentLatex, !inline)
    if (rendered.error === null) {
      renderEl.innerHTML = rendered.html
      dom.dataset.mathState = 'valid'
      delete dom.dataset.mathError
    } else {
      renderEl.replaceChildren()
      const source = document.createElement('code')
      source.className = 'colsland-math-source'
      source.textContent = formatMathMarkdown(options.type, currentLatex)
      const error = document.createElement('span')
      error.className = 'colsland-math-error-label'
      error.textContent = getMathLabels().invalid
      error.title = rendered.error
      renderEl.append(source, error)
      dom.dataset.mathState = 'error'
      dom.dataset.mathError = rendered.error
    }
    applyMathLabels(dom)
  }

  function beginEdit(): void {
    if (!canEdit() || editing) return
    editing = true
    input.value = currentLatex
    editError.textContent = ''
    renderEl.hidden = true
    actions.hidden = true
    editorEl.hidden = false
    dom.dataset.editing = 'true'
    applyMathLabels(dom)
    input.focus()
    input.select()
  }

  function closeEditor(): void {
    editing = false
    delete dom.dataset.editing
    editorEl.hidden = true
    renderEl.hidden = false
    actions.hidden = false
    input.blur()
  }

  function cancelEdit(): void {
    if (!editing) return
    editError.textContent = ''
    closeEditor()
  }

  function commitEdit(): void {
    if (!editing) return
    if (!canEdit()) {
      cancelEdit()
      return
    }
    const next = input.value.trim()
    if (!next) {
      editError.textContent = getMathLabels().empty
      input.focus()
      return
    }
    editError.textContent = ''
    currentLatex = next
    closeEditor()
    updateDisplay()
    options.onChange?.(next)
  }

  async function copySource(): Promise<void> {
    const markdown = formatMathMarkdown(options.type, currentLatex)
    const clipboard =
      typeof navigator === 'undefined' ? undefined : navigator.clipboard
    if (!clipboard?.writeText) return
    try {
      await clipboard.writeText(markdown)
      copyButton.dataset.mathCopied = 'true'
      if (copiedTimer !== undefined) window.clearTimeout(copiedTimer)
      copiedTimer = window.setTimeout(() => {
        delete copyButton.dataset.mathCopied
        applyMathLabels(dom)
      }, 1200)
      applyMathLabels(dom)
    } catch {
      // Clipboard access can be denied; selection copy still works.
    }
  }

  updateDisplay()

  return {
    dom,
    destroy: () => {
      dom.removeEventListener(MATH_EDIT_EVENT, onRequestEdit)
      if (copiedTimer !== undefined) window.clearTimeout(copiedTimer)
    },
    getLatex: () => currentLatex,
  }
}

function mathCanEdit(editor: unknown): () => boolean {
  return () => {
    if (typeof editor !== 'object' || editor === null) return true
    if (!('isEditable' in editor)) return true
    return editor.isEditable !== false
  }
}

type AnyBlockSpec = (typeof defaultBlockSpecs)[keyof typeof defaultBlockSpecs]

interface MathInlineContent {
  props: { latex?: string }
}

interface MathBlock {
  id: string
  props: { latex?: string }
}

interface MathBlockEditor {
  isEditable?: boolean
  updateBlock?(id: string, update: { props: { latex: string } }): void
}

function matchesInlineMarker(el: HTMLElement): boolean {
  return (
    el.dataset.inlineContentType === MATH_INLINE_TYPE ||
    el.dataset.mathType === 'inline' ||
    el.classList.contains('colsland-math-inline') ||
    el.hasAttribute('data-math-inline')
  )
}

function matchesBlockMarker(el: HTMLElement): boolean {
  return (
    el.dataset.contentType === MATH_BLOCK_TYPE ||
    el.dataset.mathType === 'block' ||
    el.classList.contains('colsland-math-block') ||
    el.hasAttribute('data-math-block')
  )
}

function readLatex(el: HTMLElement): string {
  return (
    el.getAttribute('data-latex') ??
    el.getAttribute('data-math-latex') ??
    ''
  )
}

export const mathInlineSpec = createInlineContentSpec(
  {
    type: MATH_INLINE_TYPE,
    content: 'none',
    propSchema: {
      latex: { default: '' },
    },
  },
  {
    parse: el => (matchesInlineMarker(el) ? { latex: readLatex(el) } : undefined),
    render: (inlineContent, updateInlineContent, editor) => {
      const props = inlineContent.props as MathInlineContent['props']
      const canvas = createMathDom({
        type: MATH_INLINE_TYPE,
        latex: props.latex ?? '',
        canEdit: mathCanEdit(editor),
        onChange: latex => {
          updateInlineContent({ type: MATH_INLINE_TYPE, props: { latex } })
        },
      })
      return {
        dom: canvas.dom,
        destroy: canvas.destroy,
        ignoreMutation: () => true,
      }
    },
    toExternalHTML: inlineContent => {
      const props = inlineContent.props as MathInlineContent['props']
      const latex = props.latex ?? ''
      const dom = document.createElement('span')
      dom.className = 'colsland-math-inline'
      dom.dataset.mathType = 'inline'
      dom.dataset.latex = latex
      dom.dataset.mathLatex = latex
      dom.textContent = formatMathMarkdown(MATH_INLINE_TYPE, latex)
      return { dom }
    },
  },
)

const mathBlockImplementation = {
  render(
    this: { blockContentDOMAttributes?: Record<string, string> },
    block: MathBlock,
    editor: unknown,
  ) {
    const updater = editor as MathBlockEditor
    const canEdit = () =>
      updater?.isEditable !== false &&
      typeof updater?.updateBlock === 'function'
    const canvas = createMathDom({
      type: MATH_BLOCK_TYPE,
      latex: block.props.latex ?? '',
      canEdit,
      onChange: latex => {
        if (typeof updater?.updateBlock === 'function') {
          updater.updateBlock(block.id, { props: { latex } })
        }
      },
    })
    const dom = canvas.dom
    for (const [name, value] of Object.entries(
      this?.blockContentDOMAttributes ?? {},
    )) {
      if (name === 'class') dom.className = `${dom.className} ${value}`.trim()
      else dom.setAttribute(name, value)
    }
    if (!dom.hasAttribute('data-content-type')) {
      dom.setAttribute('data-content-type', MATH_BLOCK_TYPE)
    }
    return { dom, destroy: canvas.destroy, ignoreMutation: () => true }
  },
  parse: (el: HTMLElement) =>
    matchesBlockMarker(el) ? { latex: readLatex(el) } : undefined,
  toExternalHTML: (block: MathBlock) => {
    const latex = block.props.latex ?? ''
    const dom = document.createElement('div')
    dom.className = 'colsland-math-block'
    dom.dataset.mathType = 'block'
    dom.dataset.latex = latex
    dom.dataset.mathLatex = latex
    dom.textContent = formatMathMarkdown(MATH_BLOCK_TYPE, latex)
    return { dom }
  },
}

export const mathBlockSpec = createBlockSpec(
  {
    type: MATH_BLOCK_TYPE,
    propSchema: {
      latex: { default: '' },
    },
    content: 'none',
  },
  mathBlockImplementation,
)() as unknown as AnyBlockSpec

/** Find an inline formula ending at the cursor, ready for a typed `$`. */
export function findInlineMathAtEnd(
  value: string,
): { start: number; latex: string } | null {
  if (!value.endsWith('$')) return null
  const closing = value.length - 1
  if (closing > 0 && isEscaped(value, closing)) return null
  for (let index = closing - 1; index >= 0; index -= 1) {
    if (value[index] !== '$' || isEscaped(value, index)) continue
    if (value[index - 1] === '$' || value[index + 1] === '$') return null
    const content = value.slice(index + 1, closing)
    if (!content || /[\n$]/.test(content) || /^\s|\s$/.test(content)) return null
    return { start: index, latex: content }
  }
  return null
}

function isEscaped(value: string, index: number): boolean {
  let backslashes = 0
  for (let i = index - 1; i >= 0 && value[i] === '\\'; i -= 1) backslashes += 1
  return backslashes % 2 === 1
}

function handleMathTextInput(
  view: EditorView,
  from: number,
  to: number,
  text: string,
): boolean {
  if (text !== '$' || from !== to) return false
  const { $from } = view.state.selection
  if (!$from.parent.inlineContent || $from.parent.type.spec.code) return false
  const before = $from.parent.textBetween(0, $from.parentOffset, undefined, '\uFFFC')
  const after = $from.parent.textBetween(
    $from.parentOffset,
    $from.parent.content.size,
    undefined,
    '\uFFFC',
  )
  const schema = view.state.schema

  if ($from.parent.type.name === 'paragraph') {
    const full = before + text + after
    const blockMatch = /^\$\$([\s\S]+?)\$\$$/.exec(full.trim())
    if (blockMatch && blockMatch[1].trim()) {
      const mathBlockNode = schema.nodes[MATH_BLOCK_TYPE]
      if (mathBlockNode) {
        const start = $from.before($from.depth)
        const end = $from.after($from.depth)
        const node = mathBlockNode.create({ latex: blockMatch[1].trim() })
        const tr = view.state.tr.replaceWith(start, end, node)
        const containerDepth = $from.depth - 1
        if (containerDepth >= 0) {
          const containerEnd = $from.after(containerDepth)
          const delta = node.nodeSize - (end - start)
          const parent = $from.node(containerDepth - 1)
          const index = $from.index(containerDepth - 1)
          const paragraph = schema.nodes.paragraph
          const blockContainer = schema.nodes.blockContainer
          if (index + 1 >= parent.childCount && paragraph && blockContainer) {
            const id =
              typeof crypto !== 'undefined' &&
              typeof crypto.randomUUID === 'function'
                ? crypto.randomUUID()
                : `math-${Date.now()}`
            const trailing = blockContainer.create({ id }, [paragraph.create()])
            tr.insert(containerEnd + delta, trailing)
            tr.setSelection(
              TextSelection.near(tr.doc.resolve(containerEnd + delta + 2)),
            )
          } else {
            tr.setSelection(
              TextSelection.near(tr.doc.resolve(containerEnd + delta)),
            )
          }
        }
        view.dispatch(tr.scrollIntoView())
        return true
      }
    }
  }

  if (/^\d/.test(after)) return false
  const inline = findInlineMathAtEnd(before + text)
  if (!inline) return false
  const mathInlineNode = schema.nodes[MATH_INLINE_TYPE]
  if (!mathInlineNode) return false
  const parentStart = from - $from.parentOffset
  const start = parentStart + inline.start
  const tr = view.state.tr.replaceWith(
    start,
    to,
    mathInlineNode.create({ latex: inline.latex }),
  )
  tr.setSelection(TextSelection.near(tr.doc.resolve(start + 1)))
  view.dispatch(tr.scrollIntoView())
  return true
}

/** BlockNote extension that turns typed `$...$` and `$$...$$` into nodes. */
export const mathMarkdownExtension = createExtension(() => ({
  key: 'colsland-math-markdown',
  runsBefore: ['default'],
  prosemirrorPlugins: [
    new Plugin({
      props: {
        decorations(state) {
          const decorations: Decoration[] = []
          state.doc.descendants((node, pos) => {
            if (!node.isText || !node.text || node.marks.some(mark => mark.type.spec.code)) return
            const parent = state.doc.resolve(pos).parent
            if (parent.type.spec.code) return
            const pattern = /(?<![\\$])\$([^$\n]+?)(?<!\\)\$(?![\d$])/g
            for (const match of node.text.matchAll(pattern)) {
              const latex = match[1]
              if (!latex.trim() || /^\s|\s$/.test(latex)) continue
              const start = pos + match.index!
              const end = start + match[0].length
              if (state.selection.from <= end && state.selection.to >= start) continue
              const result = renderMath(latex, false)
              if (result.error) continue
              decorations.push(Decoration.inline(start, end, { class: 'colsland-math-source-hidden' }))
              decorations.push(Decoration.widget(end, () => {
                const element = document.createElement('span')
                element.className = 'colsland-math-text-preview'
                element.contentEditable = 'false'
                element.innerHTML = result.html
                return element
              }, { side: -1 }))
            }
          })
          return DecorationSet.create(state.doc, decorations)
        },
      },
    }),
    new Plugin({
      props: {
        handleTextInput(view, from, to, text) {
          return handleMathTextInput(view, from, to, text)
        },
      },
    }),
  ],
}))

export interface MathMarkdownInline {
  type: typeof MATH_INLINE_TYPE
  props: { latex: string }
}

export interface MathMarkdownText {
  type: 'text'
  text: string
  styles: Record<string, never>
}

export type MathMarkdownInlineContent = MathMarkdownText | MathMarkdownInline

export interface MathMarkdownParagraph {
  type: 'paragraph'
  content: MathMarkdownInlineContent[]
}

export interface MathMarkdownBlock {
  type: typeof MATH_BLOCK_TYPE
  props: { latex: string }
}

export type MathMarkdownResult = MathMarkdownParagraph | MathMarkdownBlock

interface Token {
  type: 'text' | 'inline' | 'block'
  value?: string
  latex?: string
}

function tokenizeMathMarkdown(input: string): Token[] | null {
  const tokens: Token[] = []
  let text = ''
  let hasMath = false
  const flushText = () => {
    if (text) {
      tokens.push({ type: 'text', value: text })
      text = ''
    }
  }
  let index = 0
  while (index < input.length) {
    const char = input[index]
    if (char === '\\' && input[index + 1] === '$') {
      text += '$'
      index += 2
      continue
    }
    if (char !== '$') {
      text += char
      index += 1
      continue
    }
    // Block formula `$$...$$` may span lines.
    if (input[index + 1] === '$') {
      const close = input.indexOf('$$', index + 2)
      if (close > index + 2) {
        const latex = input.slice(index + 2, close).trim()
        if (latex) {
          flushText()
          tokens.push({ type: 'block', latex })
          hasMath = true
          index = close + 2
          continue
        }
      }
      text += '$'
      index += 1
      continue
    }
    if (/\s/.test(input[index + 1] ?? '')) {
      text += '$'
      index += 1
      continue
    }
    let close = -1
    for (let cursor = index + 1; cursor < input.length; cursor += 1) {
      if (input[cursor] === '\n') break
      if (input[cursor] !== '$' || isEscaped(input, cursor)) continue
      if (input[cursor + 1] === '$' || input[cursor - 1] === '$') continue
      if (/\s/.test(input[cursor - 1] ?? '')) continue
      if (/\d/.test(input[cursor + 1] ?? '')) continue
      close = cursor
      break
    }
    if (close > index + 1) {
      const latex = input.slice(index + 1, close)
      if (latex.trim()) {
        flushText()
        tokens.push({ type: 'inline', latex })
        hasMath = true
        index = close + 1
        continue
      }
    }
    text += '$'
    index += 1
  }
  if (!hasMath) return null
  flushText()
  return tokens
}

/**
 * Parse pasted Markdown into paragraphs and formula blocks. Returns null when
 * the text contains no recognizable formula so normal paste handling runs.
 */
export function parseMathMarkdown(input: string): MathMarkdownResult[] | null {
  if (!input.includes('$')) return null
  const tokens = tokenizeMathMarkdown(input)
  if (!tokens) return null
  const blocks: MathMarkdownResult[] = []
  let inline: MathMarkdownInlineContent[] = []
  const flushParagraph = () => {
    if (inline.length === 0) return
    blocks.push({ type: 'paragraph', content: inline })
    inline = []
  }
  const appendText = (value: string) => {
    const lines = value.split('\n')
    lines.forEach((line, index) => {
      if (index > 0) flushParagraph()
      if (!line) return
      const last = inline.at(-1)
      if (last?.type === 'text') last.text += line
      else inline.push({ type: 'text', text: line, styles: {} })
    })
  }
  for (const token of tokens) {
    if (token.type === 'text') appendText(token.value ?? '')
    else if (token.type === 'inline' && token.latex !== undefined) {
      inline.push({
        type: MATH_INLINE_TYPE,
        props: { latex: token.latex },
      })
    } else if (token.type === 'block' && token.latex !== undefined) {
      flushParagraph()
      blocks.push({
        type: MATH_BLOCK_TYPE,
        props: { latex: token.latex },
      })
    }
  }
  flushParagraph()
  return blocks.length > 0 ? blocks : null
}

interface MathInsertEditor {
  getTextCursorPosition(): {
    block: { id: string; type?: string; content?: unknown }
  }
  insertBlocks(
    blocks: unknown[],
    reference: unknown,
    placement: 'after' | 'before',
  ): unknown
  replaceBlocks(removed: unknown[], inserted: unknown[]): unknown
  insertInlineContent(content: unknown): unknown
}

function canInsertMath(editor: unknown): editor is MathInsertEditor {
  return (
    typeof editor === 'object' &&
    editor !== null &&
    'getTextCursorPosition' in editor &&
    typeof editor.getTextCursorPosition === 'function' &&
    'insertBlocks' in editor &&
    typeof editor.insertBlocks === 'function' &&
    'replaceBlocks' in editor &&
    typeof editor.replaceBlocks === 'function' &&
    'insertInlineContent' in editor &&
    typeof editor.insertInlineContent === 'function'
  )
}

function isEmptyParagraph(block: { type?: string; content?: unknown }): boolean {
  if (block.type !== 'paragraph') return false
  const content = block.content
  if (content === undefined) return true
  if (typeof content === 'string') return content.length === 0
  if (Array.isArray(content)) {
    return content.every(item => {
      if (typeof item === 'string') return item.length === 0
      if (typeof item === 'object' && item !== null && 'text' in item) {
        return String((item as { text?: unknown }).text ?? '').length === 0
      }
      return false
    })
  }
  return false
}

/**
 * Insert Markdown formulas at the cursor. Pure inline text is inserted into
 * the current block; block formulas and multi-line pastes become blocks.
 */
export function insertMathMarkdown(editor: unknown, text: string): boolean {
  if (!text || !text.includes('$') || !canInsertMath(editor)) return false
  const parsed = parseMathMarkdown(text)
  if (!parsed || parsed.length === 0) return false

  if (parsed.length === 1 && parsed[0].type === 'paragraph') {
    editor.insertInlineContent(parsed[0].content as never)
    return true
  }

  const target = editor.getTextCursorPosition().block
  if (isEmptyParagraph(target)) {
    editor.replaceBlocks([target], parsed as never)
  } else {
    editor.insertBlocks(parsed as never, target, 'after')
  }
  return true
}

export interface MathClipboardLike {
  getData(type: string): string
  types?: readonly string[]
}

/** Create nodes from a clipboard payload; internal BlockNote HTML is kept. */
export function insertPastedMath(
  editor: unknown,
  clipboard: MathClipboardLike | null | undefined,
): boolean {
  if (!clipboard) return false
  let internal: string
  try {
    internal = clipboard.getData('blocknote/html')
  } catch {
    internal = ''
  }
  if (internal || clipboard.types?.includes('blocknote/html')) return false
  let text: string
  try {
    text = clipboard.getData('text/plain')
  } catch {
    return false
  }
  return insertMathMarkdown(editor, text)
}
