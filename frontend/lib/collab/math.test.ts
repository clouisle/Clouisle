import { afterAll, afterEach, beforeAll, describe, expect, mock, test } from 'bun:test'
import { GlobalRegistrator } from '@happy-dom/global-registrator'
import { BlockNoteEditor } from '@blocknote/core'
import { blocksToYDoc, yDocToBlocks } from '@blocknote/core/yjs'
import { TextSelection } from '@tiptap/pm/state'
import * as Y from 'yjs'

import {
  DOCUMENT_FRAGMENT,
  documentSchema,
  unsupportedBlockTypes,
} from './document-schema'
import {
  createMathDom,
  findInlineMathAtEnd,
  formatMathMarkdown,
  insertMathMarkdown,
  insertPastedMath,
  MATH_BLOCK_TYPE,
  MATH_EDIT_EVENT,
  MATH_INLINE_TYPE,
  mathBlockSpec,
  mathInlineSpec,
  mathMarkdownExtension,
  mathTargetFromElement,
  parseMathMarkdown,
  renderMath,
  setMathLabels,
} from './math'

beforeAll(() => {
  if (!GlobalRegistrator.isRegistered) {
    GlobalRegistrator.register({ url: 'http://localhost' })
  }
})
afterAll(async () => {
  if (GlobalRegistrator.isRegistered) await GlobalRegistrator.unregister()
})

afterEach(() => {
  document.body.innerHTML = ''
  setMathLabels({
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
  })
})

function setClipboard(writeText = mock(async () => undefined)) {
  Object.defineProperty(navigator, 'clipboard', {
    configurable: true,
    value: { writeText, readText: async () => '' },
  })
  return writeText
}

describe('math schema', () => {
  test('round-trips inline and block formula source through Yjs', () => {
    const editor = BlockNoteEditor.create({ schema: documentSchema })
    const seed = blocksToYDoc(
      editor,
      [
        {
          type: 'paragraph',
          content: [
            { type: 'text', text: 'Value ' },
            { type: MATH_INLINE_TYPE, props: { latex: 'x^2' } },
          ],
        },
        { type: MATH_BLOCK_TYPE, props: { latex: 'y=2' } },
      ] as never,
      DOCUMENT_FRAGMENT,
    )
    const ydoc = new Y.Doc()
    Y.applyUpdate(ydoc, Y.encodeStateAsUpdate(seed))

    const blocks = yDocToBlocks(editor, ydoc, DOCUMENT_FRAGMENT)
    const serialized = JSON.stringify(blocks)
    expect(serialized).toContain('"type":"mathInline"')
    expect(serialized).toContain('"type":"mathBlock"')
    expect(serialized).toContain('"latex":"x^2"')
    expect(serialized).toContain('"latex":"y=2"')
  })

  test('registers mathBlock as a supported block type', () => {
    expect(unsupportedBlockTypes([{ type: 'mathBlock' }])).toEqual([])
  })

  test('HTML export and import round-trip formulas with their source', async () => {
    const editor = BlockNoteEditor.create({ schema: documentSchema })
    const host = document.createElement('div')
    document.body.append(host)
    editor.mount(host)
    try {
      editor.replaceBlocks(editor.document, [
        {
          type: 'paragraph',
          content: [
            { type: 'text', text: 'v ' },
            { type: MATH_INLINE_TYPE, props: { latex: 'x' } },
          ],
        },
        { type: MATH_BLOCK_TYPE, props: { latex: 'y' } },
      ] as never)
      const html = editor.blocksToHTMLLossy(editor.document)
      expect(html).toContain('$x$')
      expect(html).toContain('$$y$$')
      expect(html).toContain('data-latex="x"')
      expect(html).toContain('data-latex="y"')
      const parsed = await editor.tryParseHTMLToBlocks(html)
      expect(JSON.stringify(parsed)).toContain('"type":"mathInline"')
      expect(JSON.stringify(parsed)).toContain('"type":"mathBlock"')
    } finally {
      editor.unmount()
      host.remove()
    }
  })

  test('external HTML carries the Markdown source and parse restores latex', () => {
    const inlineImplementation = mathInlineSpec.implementation
    const inlined = (
      inlineImplementation.toExternalHTML as unknown as (input: {
        type: string
        props: { latex: string }
      }) => { dom: HTMLElement }
    )({ type: MATH_INLINE_TYPE, props: { latex: 'a+b' } })
    expect(inlined.dom.textContent).toBe('$a+b$')
    expect(inlined.dom.dataset.latex).toBe('a+b')
    expect(
      (
        inlineImplementation.parse as unknown as (
          el: HTMLElement,
        ) => { latex: string } | undefined
      )(inlined.dom),
    ).toEqual({ latex: 'a+b' })

    const blockImplementation = mathBlockSpec.implementation
    const blocked = (
      blockImplementation.toExternalHTML as unknown as (input: {
        type: string
        props: { latex: string }
      }) => { dom: HTMLElement }
    )({ type: MATH_BLOCK_TYPE, props: { latex: 'y=2' } })
    expect(blocked.dom.textContent).toBe('$$y=2$$')
    expect(
      (
        blockImplementation.parse as unknown as (
          el: HTMLElement,
        ) => { latex: string } | undefined
      )(blocked.dom),
    ).toEqual({ latex: 'y=2' })

    const span = document.createElement('span')
    span.textContent = 'plain'
    expect(
      (
        inlineImplementation.parse as unknown as (
          el: HTMLElement,
        ) => { latex: string } | undefined
      )(span),
    ).toBeUndefined()
    expect(
      (
        blockImplementation.parse as unknown as (
          el: HTMLElement,
        ) => { latex: string } | undefined
      )(span),
    ).toBeUndefined()
  })
})

describe('KaTeX rendering', () => {
  test('renders inline and display formulas without raw HTML', () => {
    const inline = renderMath('x^2', false)
    expect(inline.error).toBeNull()
    expect(inline.html).toContain('katex')
    expect(inline.html).not.toContain('katex-display')

    const block = renderMath('\\frac{1}{2}', true)
    expect(block.error).toBeNull()
    expect(block.html).toContain('katex-display')
  })

  test('invalid and untrusted commands never emit script links', () => {
    const invalid = renderMath('\\frac{1}{2', false)
    expect(invalid.error).not.toBeNull()
    expect(invalid.html).toBe('')

    const untrusted = renderMath('\\href{javascript:alert(1)}{x}', false)
    expect(untrusted.html).not.toContain('javascript:')
    expect(untrusted.html).not.toContain('<a')
  })

  test('an invalid node preserves its source and can be fixed in place', () => {
    const changes: string[] = []
    const original = createMathDom({
      type: MATH_INLINE_TYPE,
      latex: '\\frac{1}{2',
      canEdit: () => true,
      onChange: latex => changes.push(latex),
    })
    document.body.append(original.dom)
    expect(original.dom.dataset.mathState).toBe('error')
    expect(
      original.dom.querySelector('.colsland-math-source')?.textContent,
    ).toBe('$\\frac{1}{2$')
    expect(
      original.dom.querySelector('.colsland-math-error-label')?.textContent,
    ).toBe('Invalid formula')

    original.dom
      .querySelector<HTMLButtonElement>('[data-math-edit]')!
      .click()
    expect(original.dom.dataset.editing).toBe('true')
    const input = original.dom.querySelector<HTMLInputElement>(
      '.colsland-math-input',
    )!
    input.value = 'x^2'
    original.dom
      .querySelector<HTMLButtonElement>('[data-math-apply]')!
      .click()
    expect(changes).toEqual(['x^2'])
    expect(original.dom.dataset.mathState).toBe('valid')
    expect(original.dom.querySelector('.katex')).not.toBeNull()
    expect(original.dom.dataset.latex).toBe('x^2')
    original.destroy()
  })

  test('edits reject empty source and cancel keeps the old formula', () => {
    const changes: string[] = []
    const formula = createMathDom({
      type: MATH_BLOCK_TYPE,
      latex: 'a^2',
      canEdit: () => true,
      onChange: latex => changes.push(latex),
    })
    document.body.append(formula.dom)
    formula.dom.dispatchEvent(new CustomEvent(MATH_EDIT_EVENT))
    expect(formula.dom.dataset.editing).toBe('true')
    const input = formula.dom.querySelector<HTMLTextAreaElement>(
      '.colsland-math-input',
    )!
    input.value = '   '
    formula.dom
      .querySelector<HTMLButtonElement>('[data-math-apply]')!
      .click()
    expect(changes).toEqual([])
    expect(
      formula.dom.querySelector('.colsland-math-edit-error')?.textContent,
    ).toBe('Formula cannot be empty')
    expect(formula.dom.dataset.editing).toBe('true')

    input.value = 'b^2'
    input.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }),
    )
    expect(formula.dom.dataset.editing).toBeUndefined()
    expect(changes).toEqual([])
    expect(formula.getLatex()).toBe('a^2')
    formula.destroy()
  })

  test('read-only formulas cannot open the source editor but still copy', async () => {
    const writeText = setClipboard()
    const formula = createMathDom({
      type: MATH_INLINE_TYPE,
      latex: 'x^2',
      canEdit: () => false,
      onChange: () => undefined,
    })
    document.body.append(formula.dom)
    formula.dom.dispatchEvent(new CustomEvent(MATH_EDIT_EVENT))
    expect(formula.dom.dataset.editing).toBeUndefined()
    expect(formula.dom.querySelector<HTMLElement>('.colsland-math-editor')!.hidden).toBe(true)

    formula.dom.querySelector<HTMLButtonElement>('[data-math-copy]')!.click()
    await Promise.resolve()
    expect(writeText).toHaveBeenCalledWith('$x^2$')
    formula.destroy()
  })

  test('entering read-only closes an open editor and shows the rendered formula', async () => {
    const changes: string[] = []
    const formula = createMathDom({
      type: MATH_INLINE_TYPE,
      latex: 'x^2',
      canEdit: () => true,
      onChange: latex => changes.push(latex),
    })
    const host = document.createElement('div')
    host.setAttribute('data-colsland-readonly', 'false')
    host.append(formula.dom)
    document.body.append(host)
    formula.dom.dispatchEvent(new CustomEvent(MATH_EDIT_EVENT))
    expect(formula.dom.dataset.editing).toBe('true')
    formula.dom.querySelector<HTMLInputElement>('.colsland-math-input')!.value =
      'changed'

    host.setAttribute('data-colsland-readonly', 'true')
    await new Promise(resolve => setTimeout(resolve, 0))

    expect(formula.dom.dataset.editing).toBeUndefined()
    expect(
      formula.dom.querySelector<HTMLElement>('.colsland-math-editor')!.hidden,
    ).toBe(true)
    expect(
      formula.dom.querySelector<HTMLElement>('.colsland-math-render')!.hidden,
    ).toBe(false)
    expect(formula.dom.querySelector('.katex')).not.toBeNull()
    expect(formula.getLatex()).toBe('x^2')
    expect(changes).toEqual([])
    formula.destroy()
  })

  test('applying an edit after the ancestor turns read-only rejects it synchronously', () => {
    const changes: string[] = []
    const formula = createMathDom({
      type: MATH_INLINE_TYPE,
      latex: 'x^2',
      canEdit: () => true,
      onChange: latex => changes.push(latex),
    })
    const host = document.createElement('div')
    host.setAttribute('data-colsland-readonly', 'false')
    host.append(formula.dom)
    document.body.append(host)
    formula.dom.dispatchEvent(new CustomEvent(MATH_EDIT_EVENT))
    expect(formula.dom.dataset.editing).toBe('true')
    formula.dom.querySelector<HTMLInputElement>('.colsland-math-input')!.value =
      'changed'

    host.setAttribute('data-colsland-readonly', 'true')
    formula.dom
      .querySelector<HTMLButtonElement>('[data-math-apply]')!
      .click()

    expect(changes).toEqual([])
    expect(formula.getLatex()).toBe('x^2')
    expect(formula.dom.dataset.editing).toBeUndefined()
    expect(
      formula.dom.querySelector<HTMLElement>('.colsland-math-editor')!.hidden,
    ).toBe(true)
    formula.destroy()
  })

  test('cancelling an edit returns focus to the document for inline and block formulas', () => {
    for (const type of [MATH_INLINE_TYPE, MATH_BLOCK_TYPE] as const) {
      const surface = document.createElement('div')
      surface.className = 'ProseMirror'
      surface.contentEditable = 'true'
      surface.tabIndex = 0
      document.body.append(surface)
      const formula = createMathDom({
        type,
        latex: 'a',
        canEdit: () => true,
        onChange: () => undefined,
      })
      surface.append(formula.dom)
      formula.dom.dispatchEvent(new CustomEvent(MATH_EDIT_EVENT))
      const input = formula.dom.querySelector<
        HTMLInputElement | HTMLTextAreaElement
      >('.colsland-math-input')!
      expect(document.activeElement).toBe(input)
      input.dispatchEvent(
        new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }),
      )
      expect(formula.dom.dataset.editing).toBeUndefined()
      expect(document.activeElement).toBe(surface)
      formula.destroy()
      document.body.innerHTML = ''
    }
  })

  test('block copy uses block delimiters and labels localize', async () => {
    const writeText = setClipboard()
    setMathLabels({ formula: '公式', edit: '编辑公式', copy: '复制公式' })
    const formula = createMathDom({
      type: MATH_BLOCK_TYPE,
      latex: 'y=2',
      canEdit: () => true,
      onChange: () => undefined,
    })
    document.body.append(formula.dom)
    expect(formula.dom.getAttribute('aria-label')).toBe('公式: $$y=2$$')
    expect(
      formula.dom.querySelector<HTMLButtonElement>('[data-math-edit]')?.textContent,
    ).toBe('编辑公式')
    formula.dom.querySelector<HTMLButtonElement>('[data-math-copy]')!.click()
    await Promise.resolve()
    expect(writeText).toHaveBeenCalledWith('$$y=2$$')
    formula.destroy()
  })
})

describe('Markdown formula input and paste', () => {
  test('renders existing formula text without changing its source or code', () => {
    const editor = BlockNoteEditor.create({
      schema: documentSchema,
      extensions: [mathMarkdownExtension()],
    })
    const host = document.createElement('div')
    document.body.append(host)
    editor.mount(host)
    try {
      editor.replaceBlocks(editor.document, [
        { type: 'paragraph', content: 'Value $\\mathrm{TCP}(D)$ end' },
        { type: 'paragraph', content: [
          { type: 'text', text: '$$\\frac', styles: {} },
          { type: 'text', text: '{a}{b}', styles: { italic: true } },
          { type: 'text', text: '$$', styles: {} },
        ] },
        { type: 'codeBlock', content: '$x$ and $$y$$' },
      ])
      editor.setTextCursorPosition(editor.document[2], 'end')
      expect(host.querySelector('.colsland-math-text-preview .katex')).not.toBeNull()
      expect(host.querySelector('.colsland-math-text-preview .katex-display .mfrac')).not.toBeNull()
      expect(host.querySelectorAll('.colsland-math-text-preview')).toHaveLength(2)
      expect(JSON.stringify(editor.document)).toContain('$\\\\mathrm{TCP}(D)$')
      expect(editor.document[1].content).toMatchObject([
        { text: '$$\\frac' }, { text: '{a}{b}', styles: { italic: true } }, { text: '$$' },
      ])
      editor.setTextCursorPosition(editor.document[1], 'start')
      expect(host.querySelector('.colsland-math-text-preview .katex-display')).toBeNull()
    } finally {
      editor.unmount()
      host.remove()
    }
  })

  test('formats node source with standard delimiters', () => {
    expect(formatMathMarkdown(MATH_INLINE_TYPE, 'x')).toBe('$x$')
    expect(formatMathMarkdown(MATH_BLOCK_TYPE, 'x')).toBe('$$x$$')
  })

  test('recognizes a typed closing dollar without eating currency', () => {
    expect(findInlineMathAtEnd('$x^2$')).toEqual({ start: 0, latex: 'x^2' })
    expect(findInlineMathAtEnd('$x$ ')).toBeNull()
    expect(findInlineMathAtEnd('$$x$')).toBeNull()
    expect(findInlineMathAtEnd('\\$x$')).toBeNull()
  })

  test('parses pasted Markdown into paragraphs and blocks', () => {
    expect(parseMathMarkdown('no formula')).toBeNull()
    expect(parseMathMarkdown('$$a^2+b^2=c^2$$')).toEqual([
      { type: 'mathBlock', props: { latex: 'a^2+b^2=c^2' } },
    ])
    const parsed = parseMathMarkdown('before $x^2$ after')
    expect(parsed).toEqual([
      {
        type: 'paragraph',
        content: [
          { type: 'text', text: 'before ', styles: {} },
          { type: 'mathInline', props: { latex: 'x^2' } },
          { type: 'text', text: ' after', styles: {} },
        ],
      },
    ])
    expect(parseMathMarkdown('price \\$5 and $x$')).toEqual([
      {
        type: 'paragraph',
        content: [
          { type: 'text', text: 'price $5 and ', styles: {} },
          { type: 'mathInline', props: { latex: 'x' } },
        ],
      },
    ])
    expect(parseMathMarkdown('intro\n$$y=2$$\noutro')).toEqual([
      { type: 'paragraph', content: [{ type: 'text', text: 'intro', styles: {} }] },
      { type: 'mathBlock', props: { latex: 'y=2' } },
      { type: 'paragraph', content: [{ type: 'text', text: 'outro', styles: {} }] },
    ])
  })

  test(
    'keeps repeated currency text literal without rescanning the line for $1',
    () => {
      const prices = Array.from({ length: 4000 }, () => '$1').join(' ')
      expect(parseMathMarkdown(prices)).toBeNull()
      expect(parseMathMarkdown('$1 $1\n$x$')).toEqual([
        {
          type: 'paragraph',
          content: [{ type: 'text', text: '$1 $1', styles: {} }],
        },
        {
          type: 'paragraph',
          content: [{ type: 'mathInline', props: { latex: 'x' } }],
        },
      ])
      expect(parseMathMarkdown('$a\\$b$')).toEqual([
        {
          type: 'paragraph',
          content: [{ type: 'mathInline', props: { latex: 'a\\$b' } }],
        },
      ])
    },
    2000,
  )

  test('keeps Markdown code spans and fences literal while converting formulas outside', () => {
    expect(parseMathMarkdown('`$x$`')).toBeNull()
    expect(parseMathMarkdown('```\n$x$\n```')).toBeNull()
    expect(parseMathMarkdown('  ```\n$x$\n  ```')).toBeNull()
    expect(parseMathMarkdown('~~~\n$$y$$\n~~~')).toBeNull()
    expect(parseMathMarkdown('use `$x$` for $y$')).toEqual([
      {
        type: 'paragraph',
        content: [
          { type: 'text', text: 'use `$x$` for ', styles: {} },
          { type: 'mathInline', props: { latex: 'y' } },
        ],
      },
    ])
    const fenced = parseMathMarkdown('```\n$x$\n```\n$$z$$')
    const serialized = JSON.stringify(fenced)
    expect(serialized).toContain('$x$')
    expect(serialized).not.toContain('"latex":"x"')
    expect(serialized).toContain('"latex":"z"')
  })

  test('matches inline code only against runs of the exact length', () => {
    expect(parseMathMarkdown('`` `$a$` `` $x$')).toEqual([
      {
        type: 'paragraph',
        content: [
          { type: 'text', text: '`` `$a$` `` ', styles: {} },
          { type: 'mathInline', props: { latex: 'x' } },
        ],
      },
    ])
  })

  test(
    'parses many unmatched backtick runs without rescanning the suffix',
    () => {
      const runs = Array.from({ length: 1500 }, (_, index) =>
        '`'.repeat(index + 1),
      ).join(' ')
      const parsed = parseMathMarkdown(`${runs} $x$`)
      expect(parsed).not.toBeNull()
      const last = parsed!.at(-1)
      expect(last?.type).toBe('paragraph')
      if (last?.type === 'paragraph') {
        expect(last.content.at(-1)).toEqual({
          type: 'mathInline',
          props: { latex: 'x' },
        })
      }
    },
    2000,
  )

  test('pasted formulas become nodes in a real editor', () => {
    const editor = BlockNoteEditor.create({ schema: documentSchema })
    const host = document.createElement('div')
    document.body.append(host)
    editor.mount(host)
    try {
      editor.replaceBlocks(editor.document, [
        { type: 'paragraph', content: 'before ' },
      ])
      editor.setTextCursorPosition(editor.document[0], 'end')
      expect(insertMathMarkdown(editor, '$x^2$')).toBe(true)
      expect(JSON.stringify(editor.document[0].content)).toContain(
        '"latex":"x^2"',
      )

      editor.replaceBlocks(editor.document, [{ type: 'paragraph', content: '' }])
      editor.setTextCursorPosition(editor.document[0], 'end')
      expect(
        insertPastedMath(editor, {
          types: ['text/plain'],
          getData: type => (type === 'text/plain' ? '$$y=2$$' : ''),
        }),
      ).toBe(true)
      expect(editor.document.some(block => block.type === 'mathBlock')).toBe(true)
      expect(
        editor.document.find(block => block.type === 'mathBlock')?.props,
      ).toMatchObject({ latex: 'y=2' })

      expect(
        insertPastedMath(editor, {
          types: ['blocknote/html', 'text/plain'],
          getData: type =>
            type === 'blocknote/html' ? '<div></div>' : '$z$',
        }),
      ).toBe(false)
    } finally {
      editor.unmount()
      host.remove()
    }
  })

  test('pasting inside a code block or code-styled text stays literal', () => {
    const editor = BlockNoteEditor.create({ schema: documentSchema })
    const host = document.createElement('div')
    document.body.append(host)
    editor.mount(host)
    try {
      editor.replaceBlocks(editor.document, [
        { type: 'codeBlock', content: '$x' },
      ])
      editor.setTextCursorPosition(editor.document[0], 'end')
      expect(
        insertPastedMath(editor, {
          types: ['text/plain'],
          getData: type => (type === 'text/plain' ? '$$y=2$$' : ''),
        }),
      ).toBe(false)
      expect(editor.document).toHaveLength(1)
      expect(editor.document[0].type).toBe('codeBlock')
      expect(JSON.stringify(editor.document)).not.toContain('"latex":"y=2"')

      editor.replaceBlocks(editor.document, [
        {
          type: 'paragraph',
          content: [{ type: 'text', text: '$x', styles: { code: true } }],
        },
      ])
      editor.setTextCursorPosition(editor.document[0], 'end')
      expect(insertMathMarkdown(editor, '$y$')).toBe(false)
      expect(JSON.stringify(editor.document)).not.toContain('"mathInline"')
    } finally {
      editor.unmount()
      host.remove()
    }
  })

  test('pasting a formula block replaces the selected range and keeps prefix and suffix', () => {
    const editor = BlockNoteEditor.create({ schema: documentSchema })
    const host = document.createElement('div')
    document.body.append(host)
    editor.mount(host)
    try {
      const paragraphContentStart = () => {
        let start = -1
        editor.prosemirrorView.state.doc.descendants((node, pos) => {
          if (start === -1 && node.type.name === 'paragraph') {
            start = pos + 1
            return false
          }
          return true
        })
        return start
      }

      editor.replaceBlocks(editor.document, [
        { type: 'paragraph', content: 'leftright' },
      ])
      let view = editor.prosemirrorView
      view.dispatch(
        view.state.tr.setSelection(
          TextSelection.create(view.state.doc, paragraphContentStart() + 4),
        ),
      )
      expect(insertMathMarkdown(editor, '$$x$$')).toBe(true)
      let blocks = editor.document
      expect(blocks.map(block => block.type)).toEqual([
        'paragraph',
        'mathBlock',
        'paragraph',
      ])
      expect(JSON.stringify(blocks[0].content)).toContain('"left"')
      expect(blocks[1].props).toMatchObject({ latex: 'x' })
      expect(JSON.stringify(blocks[2].content)).toContain('"right"')

      editor.replaceBlocks(editor.document, [
        { type: 'paragraph', content: 'leftOLDright' },
      ])
      view = editor.prosemirrorView
      const start = paragraphContentStart()
      view.dispatch(
        view.state.tr.setSelection(
          TextSelection.create(view.state.doc, start + 4, start + 7),
        ),
      )
      expect(insertMathMarkdown(editor, '$$y$$')).toBe(true)
      blocks = editor.document
      expect(blocks.map(block => block.type)).toEqual([
        'paragraph',
        'mathBlock',
        'paragraph',
      ])
      expect(JSON.stringify(blocks[0].content)).toContain('"left"')
      expect(blocks[1].props).toMatchObject({ latex: 'y' })
      expect(JSON.stringify(blocks[2].content)).toContain('"right"')
      expect(JSON.stringify(blocks)).not.toContain('OLD')
    } finally {
      editor.unmount()
      host.remove()
    }
  })

  test('cross-block formula paste falls through without changing the selected content', () => {
    const editor = BlockNoteEditor.create({ schema: documentSchema })
    const host = document.createElement('div')
    document.body.append(host)
    editor.mount(host)
    try {
      editor.replaceBlocks(editor.document, [
        { type: 'paragraph', content: 'first' },
        { type: 'paragraph', content: 'second' },
      ])
      const view = editor.prosemirrorView
      const starts: number[] = []
      view.state.doc.descendants((node, pos) => {
        if (node.type.name === 'paragraph') starts.push(pos + 1)
      })
      view.dispatch(view.state.tr.setSelection(
        TextSelection.create(view.state.doc, starts[0] + 2, starts[1] + 3),
      ))
      const before = JSON.stringify(editor.document)
      expect(insertMathMarkdown(editor, '$$x$$')).toBe(false)
      expect(JSON.stringify(editor.document)).toBe(before)
    } finally {
      editor.unmount()
      host.remove()
    }
  })

  test('pasting a formula block inside a table cell keeps the table intact', async () => {
    const editor = BlockNoteEditor.create({ schema: documentSchema })
    const host = document.createElement('div')
    document.body.append(host)
    editor.mount(host)
    try {
      const table = await editor.tryParseHTMLToBlocks(
        '<table><tr><td>first</td><td>second</td></tr></table>',
      )
      editor.replaceBlocks(editor.document, table)
      const view = editor.prosemirrorView
      let cellStart = -1
      view.state.doc.descendants((node, pos) => {
        if (cellStart === -1 && node.type.name === 'tableParagraph') {
          cellStart = pos + 1
          return false
        }
        return true
      })
      view.dispatch(
        view.state.tr.setSelection(
          TextSelection.create(view.state.doc, cellStart, cellStart + 5),
        ),
      )

      expect(
        insertPastedMath(editor, {
          types: ['text/plain'],
          getData: type => (type === 'text/plain' ? '$$x$$' : ''),
        }),
      ).toBe(true)

      const blocks = editor.document
      const tableBlock = blocks.find(block => block.type === 'table')
      expect(tableBlock).toBeDefined()
      const tableContent = JSON.stringify(tableBlock)
      expect(tableContent).toContain('first')
      expect(tableContent).toContain('second')
      expect(
        blocks.some(
          block =>
            block.type === MATH_BLOCK_TYPE &&
            'latex' in block.props &&
            block.props.latex === 'x',
        ),
      ).toBe(true)
    } finally {
      editor.unmount()
      host.remove()
    }
  })

  test('pasting a formula block replaces an empty paragraph without dropping its child blocks', () => {
    const editor = BlockNoteEditor.create({ schema: documentSchema })
    const host = document.createElement('div')
    document.body.append(host)
    editor.mount(host)
    try {
      editor.replaceBlocks(editor.document, [
        {
          type: 'paragraph',
          content: '',
          children: [{ type: 'paragraph', content: 'child' }],
        },
      ])
      editor.setTextCursorPosition(editor.document[0], 'start')

      expect(insertMathMarkdown(editor, '$$x$$')).toBe(true)

      const blocks = editor.document
      expect(blocks.some(block => block.type === MATH_BLOCK_TYPE)).toBe(true)
      expect(JSON.stringify(blocks)).toContain('"text":"child"')
    } finally {
      editor.unmount()
      host.remove()
    }
  })

  test('external HTML clipboard content falls through to rich paste', () => {
    const editor = BlockNoteEditor.create({ schema: documentSchema })
    const host = document.createElement('div')
    document.body.append(host)
    editor.mount(host)
    try {
      editor.replaceBlocks(editor.document, [
        { type: 'paragraph', content: 'Value ' },
      ])
      editor.setTextCursorPosition(editor.document[0], 'end')
      expect(
        insertPastedMath(editor, {
          types: ['text/html', 'text/plain'],
          getData: type =>
            type === 'text/html'
              ? '<strong>Value</strong> $x$'
              : 'Value $x$',
        }),
      ).toBe(false)
      expect(JSON.stringify(editor.document)).not.toContain('mathInline')
    } finally {
      editor.unmount()
      host.remove()
    }
  })

  test('typing closing delimiters converts text into theorem nodes', () => {
    const editor = BlockNoteEditor.create({
      schema: documentSchema,
      extensions: [mathMarkdownExtension()],
    })
    const host = document.createElement('div')
    document.body.append(host)
    editor.mount(host)
    try {
      editor.replaceBlocks(editor.document, [
        { type: 'paragraph', content: '$x' },
      ])
      editor.setTextCursorPosition(editor.document[0], 'end')
      const view = editor.prosemirrorView
      const plugin = view.state.plugins.find(
        item => typeof item.props.handleTextInput === 'function',
      )!
      const selection = view.state.selection
      const handleTextInput = plugin.props.handleTextInput as (
        target: typeof view,
        from: number,
        to: number,
        text: string,
      ) => boolean
      const handled = handleTextInput(
        view,
        selection.from,
        selection.to,
        '$',
      )
      expect(handled).toBe(true)
      expect(JSON.stringify(editor.document[0].content)).toContain(
        '"type":"mathInline"',
      )
      expect(JSON.stringify(editor.document[0].content)).toContain(
        '"latex":"x"',
      )

      editor.replaceBlocks(editor.document, [
        { type: 'paragraph', content: '$$y$' },
      ])
      editor.setTextCursorPosition(editor.document[0], 'end')
      const blockSelection = editor.prosemirrorView.state.selection
      const blockPlugins = editor.prosemirrorView.state.plugins.find(
        item => typeof item.props.handleTextInput === 'function',
      )!
      const handleBlockTextInput = blockPlugins.props.handleTextInput as (
        target: typeof editor.prosemirrorView,
        from: number,
        to: number,
        text: string,
      ) => boolean
      const blockHandled = handleBlockTextInput(
        editor.prosemirrorView,
        blockSelection.from,
        blockSelection.to,
        '$',
      )
      expect(blockHandled).toBe(true)
      expect(editor.document[0].type).toBe('mathBlock')
      expect(editor.document[0].props).toMatchObject({ latex: 'y' })
    } finally {
      editor.unmount()
      host.remove()
    }
  })

  test('typing a closing dollar inside code-styled text does not convert it', () => {
    const editor = BlockNoteEditor.create({
      schema: documentSchema,
      extensions: [mathMarkdownExtension()],
    })
    const host = document.createElement('div')
    document.body.append(host)
    editor.mount(host)
    try {
      editor.replaceBlocks(editor.document, [
        {
          type: 'paragraph',
          content: [{ type: 'text', text: '$x', styles: { code: true } }],
        },
      ])
      editor.setTextCursorPosition(editor.document[0], 'end')
      const view = editor.prosemirrorView
      const plugin = view.state.plugins.find(
        item => typeof item.props.handleTextInput === 'function',
      )!
      const handleTextInput = plugin.props.handleTextInput as (
        target: typeof view,
        from: number,
        to: number,
        text: string,
      ) => boolean
      const selection = view.state.selection
      expect(
        handleTextInput(view, selection.from, selection.to, '$'),
      ).toBe(false)
      expect(JSON.stringify(editor.document)).not.toContain('mathInline')
      expect(JSON.stringify(editor.document)).toContain('"code":true')
    } finally {
      editor.unmount()
      host.remove()
    }
  })
})

test('mathTargetFromElement reads the formula marker', () => {
  const handle = createMathDom({
    type: MATH_BLOCK_TYPE,
    latex: 'z',
    canEdit: () => false,
  })
  expect(mathTargetFromElement(handle.dom)?.type).toBe(MATH_BLOCK_TYPE)
  expect(mathTargetFromElement(handle.dom)?.latex).toBe('z')
  expect(mathTargetFromElement(document.createElement('div'))).toBeNull()
  handle.destroy()
})

test('tapping adjacent inline formulas activates only one toolbar at a time', () => {
  const first = createMathDom({
    type: MATH_INLINE_TYPE,
    latex: 'x',
    canEdit: () => false,
  })
  const second = createMathDom({
    type: MATH_INLINE_TYPE,
    latex: 'y',
    canEdit: () => false,
  })
  const block = createMathDom({
    type: MATH_BLOCK_TYPE,
    latex: 'z',
    canEdit: () => false,
  })
  document.body.append(first.dom, second.dom, block.dom)

  first.dom.dispatchEvent(new Event('pointerdown', { bubbles: true }))
  expect(first.dom.dataset.mathActive).toBe('true')
  expect(second.dom.dataset.mathActive).toBeUndefined()

  second.dom.click()
  expect(first.dom.dataset.mathActive).toBeUndefined()
  expect(second.dom.dataset.mathActive).toBe('true')

  block.dom.click()
  expect(second.dom.dataset.mathActive).toBeUndefined()
  expect(block.dom.dataset.mathActive).toBeUndefined()

  document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }))
  expect(second.dom.dataset.mathActive).toBeUndefined()

  first.dom.click()
  expect(first.dom.dataset.mathActive).toBe('true')
  first.destroy()
  expect(first.dom.dataset.mathActive).toBeUndefined()

  second.dom.click()
  expect(second.dom.dataset.mathActive).toBe('true')
  second.dom.dispatchEvent(
    new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }),
  )
  expect(second.dom.dataset.mathActive).toBeUndefined()

  second.destroy()
  block.destroy()
})
