import { afterEach, describe, expect, mock, test } from 'bun:test'
import { Window } from 'happy-dom'
import React, { act } from 'react'
import type { Root } from 'react-dom/client'
import type { ChatInputFile } from '@/components/chat'

const browser = new Window({ url: 'https://example.test/' })
Object.assign(globalThis, {
  window: browser,
  document: browser.document,
  navigator: browser.navigator,
  HTMLElement: browser.HTMLElement,
  HTMLInputElement: browser.HTMLInputElement,
  HTMLTextAreaElement: browser.HTMLTextAreaElement,
  Element: browser.Element,
  Node: browser.Node,
  Event: browser.Event,
  KeyboardEvent: browser.KeyboardEvent,
  File: browser.File,
})
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

mock.module('@/lib/i18n', () => ({
  useTranslations: () => (key: string) => key,
}))

const { createRoot } = await import('react-dom/client')
const { BotComposer } = await import('./bot-composer')

const roots: Root[] = []
afterEach(() => {
  for (const root of roots.splice(0)) act(() => root.unmount())
  document.body.replaceChildren()
})

function render(props: React.ComponentProps<typeof BotComposer>) {
  const container = document.body.appendChild(document.createElement('div'))
  const root = createRoot(container)
  roots.push(root)
  act(() => root.render(<BotComposer {...props} />))
  return container
}

describe('BotComposer', () => {
  test('submits on Enter and click, ignores Shift+Enter, and updates text', () => {
    const onChange = mock(() => {})
    const onSubmit = mock(() => {})
    const container = render({ value: 'hello', onChange, onSubmit })
    const textarea = container.querySelector('textarea') as HTMLTextAreaElement

    act(() => {
      textarea.dispatchEvent(
        new browser.KeyboardEvent('keydown', { key: 'Enter', shiftKey: true, bubbles: true }),
      )
    })
    expect(onSubmit).not.toHaveBeenCalled()

    act(() => {
      textarea.dispatchEvent(
        new browser.KeyboardEvent('keydown', {
          key: 'Enter',
          shiftKey: false,
          isComposing: false,
          bubbles: true,
        }),
      )
    })
    expect(onSubmit).toHaveBeenCalledWith('hello', [])

    const sendBtn = container.querySelector('[data-testid="bot-send-button"]') as HTMLButtonElement
    act(() => sendBtn.click())
    expect(onSubmit).toHaveBeenCalledTimes(2)

    const setValue = Object.getOwnPropertyDescriptor(
      browser.HTMLTextAreaElement.prototype,
      'value',
    )?.set
    act(() => {
      setValue?.call(textarea, 'updated')
      textarea.dispatchEvent(new browser.Event('input', { bubbles: true }))
    })
    expect(onChange).toHaveBeenCalledWith('updated')
  })

  test('attaches files, removes files, and shows stop button while streaming', () => {
    const onFilesChange = mock(() => {})
    const onStop = mock(() => {})
    const existing: ChatInputFile = {
      id: 'f1',
      file: new browser.File(['data'], 'report.pdf', {
        type: 'application/pdf',
      }) as unknown as File,
      name: 'report.pdf',
      size: 4,
      type: 'application/pdf',
      isDocument: true,
      isUploading: true,
    }
    const container = render({
      value: '',
      onChange: () => {},
      onSubmit: () => {},
      allowAttachments: true,
      files: [existing],
      onFilesChange,
      isStreaming: true,
      onStop,
    })

    const attachBtn = container.querySelector(
      'button[aria-label="attachFiles"]',
    ) as HTMLButtonElement
    const fileInput = container.querySelector('input[type="file"]') as HTMLInputElement
    const clickSpy = mock(() => {})
    fileInput.click = clickSpy
    act(() => attachBtn.click())
    expect(clickSpy).toHaveBeenCalled()

    const picked = new browser.File(['x'], 'photo.png', { type: 'image/png' })
    Object.defineProperty(fileInput, 'files', { value: [picked], configurable: true })
    act(() => {
      fileInput.dispatchEvent(new browser.Event('change', { bubbles: true }))
    })
    expect(onFilesChange).toHaveBeenCalled()
    const appended = (onFilesChange.mock.calls[0]?.[0] ?? []) as ChatInputFile[]
    expect(appended).toHaveLength(2)
    expect(appended[1]?.isDocument).toBe(false)

    const removeBtn = container.querySelector(
      'button[aria-label="removeAttachment"]',
    ) as HTMLButtonElement
    act(() => removeBtn.click())
    expect(onFilesChange).toHaveBeenLastCalledWith([])

    const stopBtn = container.querySelector('[data-testid="bot-stop-button"]') as HTMLButtonElement
    act(() => stopBtn.click())
    expect(onStop).toHaveBeenCalled()
  })
})
