'use client'

import {
  blockToNode,
  createBlockSpec,
  createExtension,
  createInlineContentSpec,
  defaultBlockSpecs,
} from '@blocknote/core'
import katex from 'katex'
import { Plugin, TextSelection } from '@tiptap/pm/state'
import { Fragment, type Node as PMNode } from '@tiptap/pm/model'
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

let activeInlineMath: HTMLElement | null = null
let inlineMathDocumentListeners = false

function handleInlineMathOutsidePress(event: Event): void {
  const target = event.target
  if (
    activeInlineMath &&
    target instanceof Node &&
    activeInlineMath.contains(target)
  )
    return
  setActiveInlineMath(null)
}

function handleInlineMathKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape') setActiveInlineMath(null)
}

/**
 * Only one inline formula keeps its touch toolbar active at a time, so
 * toolbars for adjacent formulas cannot overlap and steal each other's taps.
 */
function setActiveInlineMath(next: HTMLElement | null): void {
  if (activeInlineMath === next) return
  if (activeInlineMath) delete activeInlineMath.dataset.mathActive
  activeInlineMath = next
  if (next) {
    next.dataset.mathActive = 'true'
    if (!inlineMathDocumentListeners && typeof document !== 'undefined') {
      document.addEventListener('pointerdown', handleInlineMathOutsidePress, true)
      document.addEventListener('click', handleInlineMathOutsidePress, true)
      document.addEventListener('keydown', handleInlineMathKeydown, true)
      inlineMathDocumentListeners = true
    }
    return
  }
  if (inlineMathDocumentListeners && typeof document !== 'undefined') {
    document.removeEventListener('pointerdown', handleInlineMathOutsidePress, true)
    document.removeEventListener('click', handleInlineMathOutsidePress, true)
    document.removeEventListener('keydown', handleInlineMathKeydown, true)
    inlineMathDocumentListeners = false
  }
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
  let readOnlyObserver: MutationObserver | null = null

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
  const activate = () => {
    if (inline) setActiveInlineMath(dom)
  }
  if (inline) {
    dom.addEventListener('pointerdown', activate)
    dom.addEventListener('click', activate)
    dom.addEventListener('focusin', activate)
  }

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
    if (
      editing ||
      !canEdit() ||
      dom.closest('[data-colsland-readonly="true"]') !== null
    )
      return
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
    startReadOnlyWatch()
  }

  function stopReadOnlyWatch(): void {
    readOnlyObserver?.disconnect()
    readOnlyObserver = null
  }

  function startReadOnlyWatch(): void {
    if (readOnlyObserver || typeof MutationObserver === 'undefined') return
    const target =
      typeof document === 'undefined' ? null : document.documentElement
    if (!target) return
    readOnlyObserver = new MutationObserver(() => {
      if (dom.closest('[data-colsland-readonly="true"]')) {
        editError.textContent = ''
        closeEditor()
      }
    })
    readOnlyObserver.observe(target, {
      attributes: true,
      subtree: true,
      attributeFilter: ['data-colsland-readonly'],
    })
  }

  function focusDocumentSurface(): void {
    const surface =
      dom.closest<HTMLElement>('.bn-editor, .ProseMirror') ??
      dom.closest<HTMLElement>('[contenteditable="true"]')
    if (surface) surface.focus()
  }

  function closeEditor(): void {
    stopReadOnlyWatch()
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
    focusDocumentSurface()
  }

  function commitEdit(): void {
    if (!editing) return
    if (
      !canEdit() ||
      dom.closest('[data-colsland-readonly="true"]') !== null
    ) {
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
      if (inline) {
        dom.removeEventListener('pointerdown', activate)
        dom.removeEventListener('click', activate)
        dom.removeEventListener('focusin', activate)
        if (activeInlineMath === dom) setActiveInlineMath(null)
      }
      stopReadOnlyWatch()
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
  const codeMark = schema.marks.code
  const hasCodeMark = (start: number, end: number): boolean =>
    Boolean(
      codeMark &&
        (start < end
          ? view.state.doc.rangeHasMark(start, end, codeMark)
          : $from.marks().some(mark => mark.type === codeMark)),
    )

  if ($from.parent.type.name === 'paragraph') {
    const full = before + text + after
    const blockMatch = /^\$\$([\s\S]+?)\$\$$/.exec(full.trim())
    const paragraphStart = $from.before($from.depth) + 1
    const paragraphEnd = paragraphStart + $from.parent.content.size
    if (
      blockMatch &&
      blockMatch[1].trim() &&
      !hasCodeMark(paragraphStart, paragraphEnd)
    ) {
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
  if (hasCodeMark(start, to)) return false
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
          const decorateRun = (text: string, pos: number) => {
            const pattern = /(?<![\\$])\$\$([^$]+?)(?<!\\)\$\$(?!\$)|(?<![\\$])\$([^$\n]+?)(?<!\\)\$(?![\d$])/g
            for (const match of text.matchAll(pattern)) {
              const display = match[1] !== undefined
              const latex = display ? match[1].trim() : match[2]
              if (!latex || /^\s|\s$/.test(latex)) continue
              const start = pos + match.index!
              const end = start + match[0].length
              if (state.selection.from <= end && state.selection.to >= start) continue
              const result = renderMath(latex, display)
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
          }
          state.doc.descendants((node, pos) => {
            if (!node.isTextblock) return
            if (node.type.spec.code) return false
            let text = ''
            let start = pos + 1
            node.forEach((child, offset) => {
              if (!child.isText || child.marks.some(mark => mark.type.spec.code)) {
                if (text) decorateRun(text, start)
                text = ''
                return
              }
              if (!text) start = pos + 1 + offset
              text += child.text
            })
            if (text) decorateRun(text, start)
            return false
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

function tokenizeMathMarkdown(input: string, protectDestinations = false): Token[] | null {
  const tokens: Token[] = []
  const protectedSpans = protectDestinations
    ? Array.from(input.matchAll(/\]\([ \t]*(?:<[^<>\n]*>|(?:\\.|[^()\s\\]|\((?:\\.|[^()\n\\])*\))*)(?:[ \t]+(?:"[^"\n]*"|'[^'\n]*'|\([^()\n]*\)))?[ \t]*\)/g), match => ({ start: match.index, end: match.index + match[0].length }))
      .filter(span => !isEscaped(input, span.start))
    : []
  let spanIndex = 0
  let text = ''
  let hasMath = false
  const backtickRuns = new Map<number, number[]>()
  const backtickCursors = new Map<number, number>()
  if (input.includes('`')) {
    for (let cursor = 0; cursor < input.length; ) {
      if (input[cursor] !== '`') {
        cursor += 1
        continue
      }
      const start = cursor
      while (input[cursor] === '`') cursor += 1
      const runLength = cursor - start
      const runs = backtickRuns.get(runLength)
      if (runs) runs.push(start)
      else backtickRuns.set(runLength, [start])
    }
  }
  const eligibleClosers: number[] = []
  for (let cursor = 0; cursor < input.length; cursor += 1) {
    if (input[cursor] !== '$' || isEscaped(input, cursor)) continue
    if (input[cursor + 1] === '$' || input[cursor - 1] === '$') continue
    if (/\s/.test(input[cursor - 1] ?? '')) continue
    if (/\d/.test(input[cursor + 1] ?? '')) continue
    eligibleClosers.push(cursor)
  }
  let closerCursor = 0
  let currentLineEnd = -1
  const flushText = () => {
    if (text) {
      tokens.push({ type: 'text', value: text })
      text = ''
    }
  }
  let index = 0
  while (index < input.length) {
    const char = input[index]
    while (protectedSpans[spanIndex]?.end <= index) spanIndex += 1
    const span = protectedSpans[spanIndex]
    if (span && index >= span.start) {
      text += input.slice(index, span.end)
      index = span.end
      continue
    }
    if (index === 0 || input[index - 1] === '\n') {
      if (protectDestinations && /^(?: {4}| {0,3}\t)/.test(input.slice(index, index + 4))) {
        const newline = input.indexOf('\n', index)
        const end = newline === -1 ? input.length : newline + 1
        text += input.slice(index, end)
        index = end
        continue
      }
      let fenceStart = index
      while (fenceStart - index < 3 && input[fenceStart] === ' ') {
        fenceStart += 1
      }
      const fenceChar = input[fenceStart]
      let runEnd = fenceStart
      while (fenceChar && input[runEnd] === fenceChar) runEnd += 1
      const runLength = runEnd - fenceStart
      if ((fenceChar === '`' || fenceChar === '~') && runLength >= 3) {
        const lineEnd = input.indexOf('\n', runEnd)
        const info = input.slice(runEnd, lineEnd === -1 ? undefined : lineEnd)
        if (fenceChar === '~' || !info.includes('`')) {
          const end =
            findClosingCodeFence(input, lineEnd, fenceChar, runLength) ??
            input.length
          flushText()
          tokens.push({ type: 'text', value: input.slice(index, end) })
          index = end
          continue
        }
      }
    }
    if (char === '`' && !isEscaped(input, index)) {
      let runEnd = index
      while (input[runEnd] === '`') runEnd += 1
      const runLength = runEnd - index
      let close = -1
      const runs = backtickRuns.get(runLength)
      if (runs) {
        let cursor = backtickCursors.get(runLength) ?? 0
        while (cursor < runs.length && runs[cursor] < runEnd) cursor += 1
        backtickCursors.set(runLength, cursor)
        if (cursor < runs.length) {
          close = runs[cursor] + runLength
        }
      }
      if (close !== -1) {
        flushText()
        tokens.push({ type: 'text', value: input.slice(index, close) })
        index = close
        continue
      }
      text += input.slice(index, runEnd)
      index = runEnd
      continue
    }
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
      if (close > index + 2 && (!span || close < span.start)) {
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
    if (index > currentLineEnd) {
      const newline = input.indexOf('\n', index)
      currentLineEnd = newline === -1 ? input.length : newline
    }
    while (
      closerCursor < eligibleClosers.length &&
      eligibleClosers[closerCursor] <= index
    ) {
      closerCursor += 1
    }
    const close =
      closerCursor < eligibleClosers.length &&
      eligibleClosers[closerCursor] < currentLineEnd
        ? eligibleClosers[closerCursor]
        : -1
    if (close > index + 1 && (!span || close < span.start)) {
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

function findClosingCodeFence(
  input: string,
  openingLineEnd: number,
  char: string,
  minLength: number,
): number | null {
  if (openingLineEnd === -1) return null
  let cursor = openingLineEnd + 1
  while (cursor <= input.length) {
    const newline = input.indexOf('\n', cursor)
    const lineEnd = newline === -1 ? input.length : newline
    const line = input.slice(cursor, lineEnd)
    let spaces = 0
    while (spaces < 3 && line[spaces] === ' ') spaces += 1
    let runLength = 0
    while (line[spaces + runLength] === char) runLength += 1
    if (
      runLength >= minLength &&
      line.slice(spaces + runLength).trim().length === 0
    ) {
      return lineEnd
    }
    if (newline === -1) break
    cursor = newline + 1
  }
  return null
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

interface MathPlaceholder {
  kind: 'inline' | 'block'
  latex: string
}

interface ParsedMarkdownInline {
  type?: string
  text?: string
  styles?: Record<string, unknown>
  content?: ParsedMarkdownInline[]
  [key: string]: unknown
}

interface ParsedMarkdownTable {
  rows?: Array<{
    cells?: Array<{ content?: ParsedMarkdownInline[] } & Record<string, unknown>>
  } & Record<string, unknown>>
  [key: string]: unknown
}

interface ParsedMarkdownBlock {
  type?: string
  content?: unknown
  children?: ParsedMarkdownBlock[]
  [key: string]: unknown
}

function replaceMathPlaceholdersInInline(
  content: ParsedMarkdownInline[],
  placeholders: Map<string, MathPlaceholder>,
  pattern: RegExp,
): ParsedMarkdownInline[] {
  return content.flatMap((item) => {
    if (Array.isArray(item.content)) {
      return [{
        ...item,
        content: replaceMathPlaceholdersInInline(
          item.content,
          placeholders,
          pattern,
        ),
      }]
    }
    if (
      item.type !== 'text'
      || typeof item.text !== 'string'
      || item.styles?.code
    ) {
      return [item]
    }
    const parts: ParsedMarkdownInline[] = []
    let cursor = 0
    pattern.lastIndex = 0
    let match: RegExpExecArray | null
    while ((match = pattern.exec(item.text)) !== null) {
      const placeholder = placeholders.get(match[0])
      if (!placeholder) continue
      if (match.index > cursor) {
        parts.push({ ...item, text: item.text.slice(cursor, match.index) })
      }
      parts.push({
        type: MATH_INLINE_TYPE,
        props: { latex: placeholder.latex },
      })
      cursor = match.index + match[0].length
    }
    if (parts.length === 0) return [item]
    if (cursor < item.text.length) {
      parts.push({ ...item, text: item.text.slice(cursor) })
    }
    return parts
  })
}

function replaceMathPlaceholdersInTable(
  content: unknown,
  placeholders: Map<string, MathPlaceholder>,
  pattern: RegExp,
): unknown {
  if (!content || typeof content !== 'object') return content
  const table = content as ParsedMarkdownTable
  if (!Array.isArray(table.rows)) return content
  return {
    ...table,
    rows: table.rows.map(row => ({
      ...row,
      cells: Array.isArray(row.cells)
        ? row.cells.map(cell => (
            Array.isArray(cell.content)
              ? {
                  ...cell,
                  content: replaceMathPlaceholdersInInline(
                    cell.content,
                    placeholders,
                    pattern,
                  ),
                }
              : cell
          ))
        : row.cells,
    })),
  }
}

function replaceMathPlaceholdersInBlocks(
  blocks: ParsedMarkdownBlock[],
  placeholders: Map<string, MathPlaceholder>,
  pattern: RegExp,
): ParsedMarkdownBlock[] {
  const result: ParsedMarkdownBlock[] = []
  for (const block of blocks) {
    if (block.type === 'codeBlock') {
      result.push(block)
      continue
    }
    if (Array.isArray(block.content)) {
      if (block.type === 'paragraph' && block.content.length === 1) {
        const only = block.content[0] as ParsedMarkdownInline
        const placeholder = only?.type === 'text'
          && typeof only.text === 'string'
          && !only.styles?.code
          ? placeholders.get(only.text.trim())
          : undefined
        if (placeholder?.kind === 'block') {
          const mathBlock: ParsedMarkdownBlock = {
            type: MATH_BLOCK_TYPE,
            props: { latex: placeholder.latex },
          }
          if (Array.isArray(block.children) && block.children.length > 0) {
            mathBlock.children = replaceMathPlaceholdersInBlocks(
              block.children,
              placeholders,
              pattern,
            )
          }
          result.push(mathBlock)
          continue
        }
      }
      const converted: ParsedMarkdownBlock = {
        ...block,
        content: replaceMathPlaceholdersInInline(
          block.content as ParsedMarkdownInline[],
          placeholders,
          pattern,
        ),
      }
      if (Array.isArray(block.children)) {
        converted.children = replaceMathPlaceholdersInBlocks(
          block.children,
          placeholders,
          pattern,
        )
      }
      result.push(converted)
      continue
    }
    const converted: ParsedMarkdownBlock = { ...block }
    if (converted.content && typeof converted.content === 'object') {
      converted.content = replaceMathPlaceholdersInTable(
        converted.content,
        placeholders,
        pattern,
      )
    }
    if (Array.isArray(block.children)) {
      converted.children = replaceMathPlaceholdersInBlocks(
        block.children,
        placeholders,
        pattern,
      )
    }
    result.push(converted)
  }
  return result
}

/**
 * Parse Markdown with a BlockNote-style parser while turning fenced math
 * (`$...$`, `$$...$$`) into math nodes outside code blocks and code marks.
 */
export function parseMarkdownBlocksWithMath(
  parseMarkdown: (markdown: string) => unknown[],
  input: string,
): unknown[] {
  if (!input.includes('$')) return parseMarkdown(input)
  const tokens = tokenizeMathMarkdown(input, true)
  if (!tokens) return parseMarkdown(input)
  const placeholders = new Map<string, MathPlaceholder>()
  let protectedMarkdown = ''
  let counter = 0
  for (const token of tokens) {
    if (token.type === 'text') {
      protectedMarkdown += token.value ?? ''
      continue
    }
    const latex = token.latex ?? ''
    if (!latex) continue
    let marker: string
    do {
      marker = `COLSMATHPLACEHOLDER${counter}END`
      counter += 1
    } while (input.includes(marker) || placeholders.has(marker))
    placeholders.set(marker, { kind: token.type, latex })
    protectedMarkdown += marker
  }
  if (placeholders.size === 0) return parseMarkdown(input)
  const blocks = parseMarkdown(protectedMarkdown) as ParsedMarkdownBlock[]
  const pattern = new RegExp(
    Array.from(placeholders.keys()).join('|'),
    'g',
  )
  return replaceMathPlaceholdersInBlocks(
    blocks,
    placeholders,
    pattern,
  ) as unknown[]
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
  prosemirrorView?: EditorView
  schema?: { styleSchema?: unknown }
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

function isEmptyParagraph(block: {
  type?: string
  content?: unknown
  children?: unknown
}): boolean {
  if (block.type !== 'paragraph') return false
  if (Array.isArray(block.children) && block.children.length > 0) return false
  const content = block.content
  if (content === undefined) return true
  if (typeof content === 'string') return content.length === 0
  if (Array.isArray(content)) {
    return content.every(item => {
      if (typeof item === 'string') return item.length === 0
      if (typeof item === 'object' && item !== null && 'text' in item) {
        const text = (item as { text?: unknown }).text
        return (typeof text === 'string' || typeof text === 'number' ? String(text) : '').length === 0
      }
      return false
    })
  }
  return false
}

function isMathInsertCodeContext(editor: MathInsertEditor): boolean {
  const view = editor.prosemirrorView
  if (view) {
    const { selection, doc, schema } = view.state
    const { $from, $to, from, to } = selection
    if ($from.parent.type.spec.code) return true
    const codeMark = schema.marks.code
    if (codeMark) {
      if (from < to && doc.rangeHasMark(from, to, codeMark)) return true
      if ($from.marks().some(mark => mark.type === codeMark)) return true
      if ($to.marks().some(mark => mark.type === codeMark)) return true
    }
  }
  const block = editor.getTextCursorPosition().block
  return block.type === 'codeBlock' || block.type === 'code'
}

function newBlockId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  return `math-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
}

function insertMathBlocksAtSelection(
  editor: MathInsertEditor,
  blocks: MathMarkdownResult[],
): boolean {
  const view = editor.prosemirrorView
  const styleSchema = editor.schema?.styleSchema
  if (!view || !styleSchema) return false
  const { state } = view
  const { selection } = state
  const { $from, $to } = selection
  if (!$from.parent.inlineContent || !$from.sameParent($to)) return false
  if ($from.parent.type.spec.code) return false

  let containerDepth = $from.depth
  while (
    containerDepth > 0 &&
    $from.node(containerDepth).type.name !== 'blockContainer'
  ) {
    containerDepth -= 1
  }
  if (
    containerDepth <= 0 ||
    $from.node(containerDepth).type.name !== 'blockContainer'
  ) {
    return false
  }

  const contentNode = $from.parent
  // Only split the blockContainer's own content node. Inline content nested
  // deeper (for example a table cell's tableParagraph) must not rewrite the
  // outer container, which would replace the whole table.
  if ($from.depth !== containerDepth + 1) return false
  const contentStart = $from.before($from.depth) + 1
  const contentEnd = contentStart + contentNode.content.size
  if (selection.from < contentStart || selection.to > contentEnd) return false
  const fromOffset = selection.from - contentStart
  const toOffset = selection.to - contentStart
  const prefix = contentNode.content.cut(0, fromOffset)
  const suffix = contentNode.content.cut(toOffset, contentNode.content.size)

  let inserted: PMNode[]
  try {
    inserted = blocks.map(block =>
      blockToNode(block as never, state.schema, styleSchema as never),
    )
  } catch {
    return false
  }
  if (inserted.length === 0) return false

  const container = $from.node(containerDepth)
  const containerStart = $from.before(containerDepth)
  const containerEnd = $from.after(containerDepth)
  const originalId =
    typeof container.attrs.id === 'string' ? container.attrs.id : newBlockId()
  const extraChildren: PMNode[] = []
  for (let index = 1; index < container.childCount; index += 1) {
    extraChildren.push(container.child(index))
  }
  const makeContainer = (
    content: PMNode,
    id: string,
    withChildren: boolean,
  ): PMNode => {
    const children = [content]
    if (withChildren) children.push(...extraChildren)
    return container.type.create(
      { ...container.attrs, id },
      Fragment.fromArray(children),
    )
  }

  const hasPrefix = prefix.size > 0
  const hasSuffix = suffix.size > 0
  const next: PMNode[] = []
  if (hasPrefix) {
    next.push(
      makeContainer(contentNode.copy(prefix), originalId, !hasSuffix),
    )
  }
  next.push(...inserted)
  if (hasSuffix) {
    next.push(
      makeContainer(
        contentNode.copy(suffix),
        hasPrefix ? newBlockId() : originalId,
        true,
      ),
    )
  }
  if (!hasPrefix && !hasSuffix && extraChildren.length > 0) {
    const last = next.at(-1)
    if (last && last.childCount === 1) {
      try {
        next[next.length - 1] = last.type.create(
          last.attrs,
          Fragment.fromArray([last.child(0), ...extraChildren]),
        )
      } catch {
        // Leaves nested children untouched when the inserted block cannot nest.
      }
    }
  }
  view.dispatch(
    state.tr.replaceWith(containerStart, containerEnd, Fragment.fromArray(next)),
  )
  return true
}

/**
 * Insert Markdown formulas at the cursor. Pure inline text is inserted into
 * the current block; block formulas and multi-line pastes become blocks.
 */
export function insertMathMarkdown(editor: unknown, text: string): boolean {
  if (!text || !text.includes('$') || !canInsertMath(editor)) return false
  if (isMathInsertCodeContext(editor)) return false
  const parsed = parseMathMarkdown(text)
  if (!parsed || parsed.length === 0) return false

  if (parsed.length === 1 && parsed[0].type === 'paragraph') {
    editor.insertInlineContent(parsed[0].content as never)
    return true
  }

  const selection = editor.prosemirrorView?.state.selection
  if (selection && !selection.$from.sameParent(selection.$to)) return false

  const target = editor.getTextCursorPosition().block
  if (isEmptyParagraph(target)) {
    editor.replaceBlocks([target], parsed as never)
    return true
  }
  if (insertMathBlocksAtSelection(editor, parsed)) return true
  editor.insertBlocks(parsed as never, target, 'after')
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
  let html: string
  try {
    html = clipboard.getData('text/html')
  } catch {
    html = ''
  }
  if (html.trim()) return false
  let text: string
  try {
    text = clipboard.getData('text/plain')
  } catch {
    return false
  }
  return insertMathMarkdown(editor, text)
}
