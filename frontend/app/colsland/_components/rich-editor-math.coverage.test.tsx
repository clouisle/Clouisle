import { afterAll, afterEach, beforeAll, expect, mock, test } from 'bun:test'
import { GlobalRegistrator } from '@happy-dom/global-registrator'
import React, { act, useEffect } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { NextIntlClientProvider } from '@/lib/i18n'
import type { BlockNoteEditor } from '@blocknote/core'
import platformMessages from '@/i18n/en/platform.json'
import zhMessages from '@/i18n/zh/platform.json'

mock.module('@/components/ui/context-menu', () => {
  const passthrough = (tag: string) =>
    function MockMenuPart({
      children,
      render,
      ...props
    }: React.PropsWithChildren<
      Record<string, unknown> & { render?: React.ReactNode }
    >) {
      const Element = tag as keyof React.JSX.IntrinsicElements
      return (
        <Element {...props}>
          {render}
          {children}
        </Element>
      )
    }
  return {
    ContextMenu: ({
      children,
      onOpenChange,
      ...props
    }: React.PropsWithChildren<
      Record<string, unknown> & { onOpenChange?: (open: boolean) => void }
    >) => {
      useEffect(() => {
        onOpenChange?.(false)
      }, [onOpenChange])
      return <div {...props}>{children}</div>
    },
    ContextMenuTrigger: passthrough('div'),
    ContextMenuContent: passthrough('div'),
    ContextMenuGroup: passthrough('div'),
    ContextMenuItem: ({
      children,
      onClick,
    }: React.PropsWithChildren<{ onClick?: () => void }>) => (
      <button type="button" onClick={onClick}>
        {children}
      </button>
    ),
    ContextMenuSeparator: () => <hr />,
    ContextMenuShortcut: passthrough('span'),
    ContextMenuSub: passthrough('div'),
    ContextMenuSubTrigger: passthrough('div'),
    ContextMenuSubContent: passthrough('div'),
    ContextMenuRadioGroup: passthrough('div'),
    ContextMenuRadioItem: passthrough('div'),
  }
})

const { RichEditor } = await import('./rich-editor')

beforeAll(() => {
  if (!GlobalRegistrator.isRegistered) {
    GlobalRegistrator.register({ url: 'http://localhost' })
  }
})
afterAll(async () => {
  if (GlobalRegistrator.isRegistered) await GlobalRegistrator.unregister()
})

const roots: Root[] = []
afterEach(async () => {
  for (const root of roots.splice(0)) await act(async () => root.unmount())
  document.body.innerHTML = ''
})

async function mount(options: {
  content: Record<string, unknown>[]
  editable?: boolean
  locale?: 'en' | 'zh'
}) {
  globalThis.IS_REACT_ACT_ENVIRONMENT = true
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  roots.push(root)
  let editor: BlockNoteEditor | null = null
  await act(async () =>
    root.render(
      <NextIntlClientProvider
        locale={options.locale ?? 'en'}
        timeZone="UTC"
        messages={options.locale === 'zh' ? zhMessages : platformMessages}
      >
        <RichEditor
          documentId="document-1"
          projectId="project-1"
          editable={options.editable ?? true}
          initialContent={options.content}
          onEditorReady={value => {
            editor = value
          }}
        />
      </NextIntlClientProvider>,
    ),
  )
  const surface =
    host.querySelector<HTMLElement>('.bn-container')?.closest<HTMLElement>(
      'div.relative',
    ) ?? host.querySelector<HTMLElement>('.bn-container')!
  return { host, surface, editor: editor as BlockNoteEditor | null }
}

function menuButtons(): HTMLButtonElement[] {
  return [...document.querySelectorAll<HTMLButtonElement>('button')].filter(
    button => !button.closest('.bn-editor'),
  )
}

async function openMenu(target: Element) {
  await act(async () => {
    target.dispatchEvent(
      new MouseEvent('contextmenu', {
        bubbles: true,
        cancelable: true,
        button: 2,
      }),
    )
  })
}

function menuButton(label: string): HTMLButtonElement {
  const found = menuButtons().find(
    button => button.textContent?.startsWith(label),
  )
  if (!found) {
    throw new Error(
      `menu item ${label} missing: ${menuButtons()
        .map(button => button.textContent)
        .join(', ')}`,
    )
  }
  return found
}

function clipboard(text = '', html = '', types = ['text/plain']) {
  return {
    types,
    getData: (kind: string) =>
      kind === 'text/html' ? html : kind === 'text/plain' ? text : '',
  }
}

function pasteEvent(data: ReturnType<typeof clipboard>): ClipboardEvent {
  const event = new ClipboardEvent('paste', {
    bubbles: true,
    cancelable: true,
  })
  Object.defineProperty(event, 'clipboardData', { value: data })
  return event
}

test('renders inline and block formulas from stored LaTeX', async () => {
  const { host } = await mount({
    content: [
      {
        id: 'p1',
        type: 'paragraph',
        content: [
          { type: 'text', text: 'Value ' },
          { type: 'mathInline', props: { latex: 'x^2' } },
        ],
      },
      { id: 'm1', type: 'mathBlock', props: { latex: 'y=2' } },
    ],
  })
  const inline = host.querySelector<HTMLElement>('.colsland-math-inline')!
  expect(inline.dataset.latex).toBe('x^2')
  expect(inline.querySelector('.katex')).not.toBeNull()
  const block = host.querySelector<HTMLElement>('.colsland-math-block')!
  expect(block.dataset.latex).toBe('y=2')
  expect(block.querySelector('.katex-display')).not.toBeNull()
  expect(block.closest('[data-content-type="mathBlock"]')).not.toBeNull()
})

test('invalid formulas keep their source and remain editable', async () => {
  const { host, editor } = await mount({
    content: [
      { id: 'm1', type: 'mathBlock', props: { latex: '\\frac{1}{2' } },
    ],
  })
  const block = host.querySelector<HTMLElement>('.colsland-math-block')!
  expect(block.dataset.mathState).toBe('error')
  expect(block.querySelector('.colsland-math-source')?.textContent).toBe(
    '$$\\frac{1}{2$$',
  )
  block.querySelector<HTMLButtonElement>('[data-math-edit]')!.click()
  const input = block.querySelector<HTMLTextAreaElement>(
    '.colsland-math-input',
  )!
  input.value = '\\frac{1}{2}'
  await act(async () => {
    block.querySelector<HTMLButtonElement>('[data-math-apply]')!.click()
  })
  expect(block.dataset.mathState).toBe('valid')
  expect(block.querySelector('.katex-display')).not.toBeNull()
  expect(editor!.document[0].props).toMatchObject({ latex: '\\frac{1}{2}' })
})

test('pastes Markdown formulas as inline and block nodes', async () => {
  const { surface, editor } = await mount({
    content: [{ id: 'p1', type: 'paragraph', content: 'Value ' }],
  })
  editor!.setTextCursorPosition(editor!.document[0], 'end')
  const inlineEvent = pasteEvent(clipboard('$x^2$'))
  await act(async () => {
    surface.dispatchEvent(inlineEvent)
    await new Promise(resolve => setTimeout(resolve, 0))
  })
  expect(inlineEvent.defaultPrevented).toBe(true)
  expect(JSON.stringify(editor!.document[0].content)).toContain(
    '"latex":"x^2"',
  )

  editor!.replaceBlocks(editor!.document, [
    { id: 'p2', type: 'paragraph', content: '' },
  ])
  editor!.setTextCursorPosition(editor!.document[0], 'end')
  const blockEvent = pasteEvent(clipboard('$$y=2$$'))
  await act(async () => {
    surface.dispatchEvent(blockEvent)
    await new Promise(resolve => setTimeout(resolve, 0))
  })
  expect(blockEvent.defaultPrevented).toBe(true)
  expect(editor!.document.some(block => block.type === 'mathBlock')).toBe(true)
})

test('context menu edits, copies and deletes formula nodes', async () => {
  const writeText = mock(async () => undefined)
  Object.defineProperty(navigator, 'clipboard', {
    configurable: true,
    value: { writeText, readText: async () => '' },
  })
  const { host, editor } = await mount({
    content: [
      {
        id: 'p1',
        type: 'paragraph',
        content: [
          { type: 'text', text: 'Value ' },
          { type: 'mathInline', props: { latex: 'x^2' } },
        ],
      },
      { id: 'm1', type: 'mathBlock', props: { latex: 'y=2' } },
    ],
  })
  const inline = host.querySelector<HTMLElement>('.colsland-math-inline')!
  await openMenu(inline)
  expect(menuButtons().map(button => button.textContent)).toEqual([
    'Edit formula',
    'Copy formula⌘C',
    'DeleteDel',
  ])
  await act(async () => {
    menuButton('Copy formula').click()
    await new Promise(resolve => setTimeout(resolve, 0))
  })
  expect(writeText).toHaveBeenCalledWith('$x^2$')
  await act(async () => {
    menuButton('Delete').click()
  })
  expect(JSON.stringify(editor!.document)).not.toContain('mathInline')
  expect(JSON.stringify(editor!.document)).toContain('Value ')

  const block = host.querySelector<HTMLElement>('.colsland-math-block')!
  await openMenu(block)
  expect(menuButtons().map(button => button.textContent)).toEqual([
    'Edit formula',
    'Copy formula⌘C',
    'Delete blockDel',
  ])
  await act(async () => {
    menuButton('Edit formula').click()
  })
  expect(block.dataset.editing).toBe('true')
  expect(block.querySelector('.colsland-math-input')).not.toBeNull()
  await act(async () => {
    menuButton('Delete block').click()
  })
  expect(host.querySelector('.colsland-math-block')).toBeNull()
})

test('double-click opens the formula editor when writable', async () => {
  const { host } = await mount({
    content: [{ id: 'm1', type: 'mathBlock', props: { latex: 'z' } }],
  })
  const block = host.querySelector<HTMLElement>('.colsland-math-block')!
  await act(async () => {
    block.dispatchEvent(new MouseEvent('dblclick', { bubbles: true }))
  })
  expect(block.dataset.editing).toBe('true')
  const input = block.querySelector<HTMLTextAreaElement>(
    '.colsland-math-input',
  )!
  expect(input.value).toBe('z')
  input.value = 'z^2'
  await act(async () => {
    input.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }),
    )
  })
  expect(block.dataset.latex).toBe('z^2')
})

test('inline formulas can be edited from the context menu', async () => {
  const { host, editor } = await mount({
    content: [
      {
        id: 'p1',
        type: 'paragraph',
        content: [{ type: 'mathInline', props: { latex: 'a+b' } }],
      },
    ],
  })
  const inline = host.querySelector<HTMLElement>('.colsland-math-inline')!
  await openMenu(inline)
  await act(async () => {
    menuButton('Edit formula').click()
  })
  const input = inline.querySelector<HTMLInputElement>('.colsland-math-input')!
  expect(input.value).toBe('a+b')
  input.value = 'a-b'
  await act(async () => {
    inline
      .querySelector<HTMLButtonElement>('[data-math-apply]')!
      .click()
  })
  expect(inline.dataset.latex).toBe('a-b')
  expect(JSON.stringify(editor!.document[0].content)).toContain(
    '"latex":"a-b"',
  )
})

test('read-only editors show formulas but hide editing and deleting', async () => {
  const writeText = mock(async () => undefined)
  Object.defineProperty(navigator, 'clipboard', {
    configurable: true,
    value: { writeText, readText: async () => '' },
  })
  const { host } = await mount({
    editable: false,
    content: [{ id: 'm1', type: 'mathBlock', props: { latex: 'y=2' } }],
  })
  const block = host.querySelector<HTMLElement>('.colsland-math-block')!
  expect(block.querySelector('.katex-display')).not.toBeNull()
  await act(async () => {
    block.dispatchEvent(new MouseEvent('dblclick', { bubbles: true }))
  })
  expect(block.dataset.editing).toBeUndefined()
  expect(
    host
      .querySelector<HTMLElement>('[data-colsland-readonly="true"]')
      ?.dataset.colslandReadonly,
  ).toBe('true')
  await openMenu(block)
  expect(menuButtons().map(button => button.textContent)).toEqual([
    'Copy formula⌘C',
  ])
  await act(async () => {
    menuButton('Copy formula').click()
    await new Promise(resolve => setTimeout(resolve, 0))
  })
  expect(writeText).toHaveBeenCalledWith('$$y=2$$')
})

test('Chinese labels are applied to formula controls', async () => {
  const { host } = await mount({
    locale: 'zh',
    content: [{ id: 'm1', type: 'mathBlock', props: { latex: 'y=2' } }],
  })
  expect(host.querySelector('.colsland-math-edit-button')?.textContent).toBe(
    '编辑公式',
  )
  expect(host.querySelector('.colsland-math-block')?.getAttribute('aria-label')).toBe(
    '公式: $$y=2$$',
  )
})
