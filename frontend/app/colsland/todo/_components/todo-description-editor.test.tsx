import { afterEach, beforeEach, expect, mock, test } from 'bun:test'
import React from 'react'
import { act, create } from '@/test-utils/rtl-renderer'
import type { ReactTestRenderer } from '../../../../test-utils/rtl-renderer'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

let resolvedTheme: string | undefined = 'light'
let locale = 'en'
let markdown = ''
let createOptions: Record<string, unknown> | undefined
const replaceBlocks = mock(() => {})
const tryParseMarkdownToBlocks = mock((value: string) => [
  { id: 'parsed', markdown: value },
])
const blocksToMarkdownLossy = mock(() => markdown)

const editor = {
  document: [{ id: 'document-block' }],
  replaceBlocks,
  tryParseMarkdownToBlocks,
  blocksToMarkdownLossy,
}

mock.module('@/lib/i18n', () => ({
  useTranslations: () => (key: string) => `todo.${key}`,
  useLocale: () => locale,
}))
mock.module('@/lib/theme', () => ({
  useTheme: () => ({ resolvedTheme }),
}))
mock.module('@blocknote/core/locales', () => ({
  en: {
    placeholders: { default: 'en-default', emptyDocument: 'en-empty' },
    other: 'en-other',
  },
  zh: {
    placeholders: { default: 'zh-default', emptyDocument: 'zh-empty' },
    other: 'zh-other',
  },
}))
mock.module('@blocknote/react', () => ({
  useCreateBlockNote: (options: Record<string, unknown>) => {
    createOptions = options
    return editor
  },
}))
mock.module('@blocknote/mantine', () => ({
  BlockNoteView: ({
    editor: viewEditor,
    editable,
    theme,
    onChange,
    ...props
  }: {
    editor: unknown
    editable: boolean
    theme: 'dark' | 'light'
    onChange: () => void
  }) =>
    React.createElement(
      'div',
      {
        'data-testid': 'blocknote-view',
        'data-editor': viewEditor === editor ? 'same' : 'different',
        'data-editable': String(editable),
        'data-theme': theme,
        'data-props': JSON.stringify({
          formattingToolbar: props.formattingToolbar,
          linkToolbar: props.linkToolbar,
          slashMenu: props.slashMenu,
          sideMenu: props.sideMenu,
          filePanel: props.filePanel,
          tableHandles: props.tableHandles,
          emojiPicker: props.emojiPicker,
        }),
      },
      React.createElement('button', {
        type: 'button',
        'data-testid': 'emit-change',
        onClick: onChange,
      }),
    ),
}))

// Static import is impossible: BlockNote and theme modules must be mocked first.
const { TodoDescriptionEditor } = await import('./todo-description-editor')

let renderer: ReactTestRenderer | undefined

function mount(
  initialMarkdown: string,
  editable = true,
  onChange = mock(() => {}),
) {
  renderer = create(
    <TodoDescriptionEditor
      initialMarkdown={initialMarkdown}
      editable={editable}
      onChange={onChange}
    />,
  )
  return { onChange }
}

function view() {
  return document.querySelector<HTMLElement>('[data-testid="blocknote-view"]')!
}

beforeEach(() => {
  resolvedTheme = 'light'
  markdown = ''
  createOptions = undefined
  replaceBlocks.mockClear()
  tryParseMarkdownToBlocks.mockClear()
  blocksToMarkdownLossy.mockClear()
})

afterEach(() => {
  if (renderer) act(() => renderer!.unmount())
  renderer = undefined
  document.body.replaceChildren()
  mock.clearAllMocks()
})

test('configures the English dictionary, theme and read-only flags', () => {
  mount('')

  const dictionary = createOptions?.dictionary as {
    placeholders: Record<string, string>
    other: string
  }
  expect(dictionary.other).toBe('en-other')
  expect(dictionary.placeholders).toEqual({
    default: 'todo.descriptionPlaceholder',
    emptyDocument: 'todo.descriptionPlaceholder',
  })
  expect(createOptions?.domAttributes).toEqual({
    editor: { 'aria-label': 'todo.fieldDescription' },
  })
  expect(view().getAttribute('data-editor')).toBe('same')
  expect(view().getAttribute('data-theme')).toBe('light')
  expect(view().getAttribute('data-editable')).toBe('true')
  expect(JSON.parse(view().getAttribute('data-props')!)).toEqual({
    formattingToolbar: false,
    linkToolbar: false,
    slashMenu: false,
    sideMenu: false,
    filePanel: false,
    tableHandles: false,
    emojiPicker: false,
  })
})

test('uses the Chinese dictionary and dark theme when localized', () => {
  locale = 'zh-CN'
  resolvedTheme = 'dark'
  mount('')

  const dictionary = createOptions?.dictionary as {
    other: string
    placeholders: Record<string, string>
  }
  expect(dictionary.other).toBe('zh-other')
  expect(dictionary.placeholders).toEqual({
    default: 'todo.descriptionPlaceholder',
    emptyDocument: 'todo.descriptionPlaceholder',
  })
  expect(view().getAttribute('data-theme')).toBe('dark')
})

test('imports initial markdown once and only reports changed markdown', () => {
  markdown = 'Heading'
  const { onChange } = mount('# Heading')

  expect(tryParseMarkdownToBlocks).toHaveBeenCalledWith('# Heading')
  expect(replaceBlocks).toHaveBeenCalledWith(editor.document, [
    { id: 'parsed', markdown: '# Heading' },
  ])

  markdown = 'New body'
  act(() => {
    document
      .querySelector<HTMLButtonElement>('[data-testid="emit-change"]')!
      .click()
  })
  expect(onChange).toHaveBeenCalledWith('New body')

  markdown = '  Heading  '
  act(() => {
    document
      .querySelector<HTMLButtonElement>('[data-testid="emit-change"]')!
      .click()
  })
  expect(onChange).toHaveBeenLastCalledWith('# Heading')
  expect(onChange).toHaveBeenCalledTimes(2)
})

test('does not parse empty initial markdown and reports changes against an empty baseline', () => {
  const { onChange } = mount('', true)

  expect(tryParseMarkdownToBlocks).not.toHaveBeenCalled()
  expect(replaceBlocks).not.toHaveBeenCalled()

  markdown = ''
  act(() => {
    document
      .querySelector<HTMLButtonElement>('[data-testid="emit-change"]')!
      .click()
  })
  expect(onChange).toHaveBeenCalledWith('')
})

test('does not emit changes in read-only mode', () => {
  markdown = 'Heading'
  const { onChange } = mount('# Heading', false)

  expect(view().getAttribute('data-editable')).toBe('false')
  markdown = 'Edited while readonly'
  act(() => {
    document
      .querySelector<HTMLButtonElement>('[data-testid="emit-change"]')!
      .click()
  })
  expect(onChange).not.toHaveBeenCalled()
})
