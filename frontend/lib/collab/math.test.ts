import { afterAll, afterEach, beforeAll, describe, expect, mock, test } from 'bun:test'
import { GlobalRegistrator } from '@happy-dom/global-registrator'
import { BlockNoteEditor } from '@blocknote/core'
import { blocksToYDoc, yDocToBlocks } from '@blocknote/core/yjs'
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
        { type: 'codeBlock', content: '$x$' },
      ])
      editor.setTextCursorPosition(editor.document[1], 'end')
      expect(host.querySelector('.colsland-math-text-preview .katex')).not.toBeNull()
      expect(host.querySelectorAll('.colsland-math-text-preview')).toHaveLength(1)
      expect(JSON.stringify(editor.document)).toContain('$\\\\mathrm{TCP}(D)$')
      editor.setTextCursorPosition(editor.document[0], 'start')
      expect(host.querySelector('.colsland-math-text-preview .katex')).not.toBeNull()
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
