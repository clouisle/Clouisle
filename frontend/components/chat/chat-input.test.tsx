import { afterEach, describe, expect, mock, test } from 'bun:test'
import React from 'react'
import TestRenderer, { act } from '@/test-utils/rtl-renderer'

import type { ChatInputFile } from './chat-input'

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

mock.module('@/lib/i18n', () => ({
  useTranslations: () => (key: string, values?: Record<string, unknown>) => (
    values ? `${key}:${JSON.stringify(values)}` : key
  ),
}))

mock.module('@/components/ui/tooltip', () => ({
  Tooltip: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  TooltipContent: ({ children }: { children: React.ReactNode }) => <span>{children}</span>,
  TooltipTrigger: ({ render }: { render: React.ReactNode }) => <>{render}</>,
}))

const createObjectURL = mock(() => 'blob:preview')
const revokeObjectURL = mock(() => undefined)
Object.defineProperty(URL, 'createObjectURL', { value: createObjectURL, configurable: true })
Object.defineProperty(URL, 'revokeObjectURL', { value: revokeObjectURL, configurable: true })

import { ChatInput } from './chat-input'

let fileInputNode = { value: '', click: mock(() => undefined) }

function renderChatInput(props: React.ComponentProps<typeof ChatInput>) {
  let tree!: TestRenderer.ReactTestRenderer
  fileInputNode = { value: '', click: mock(() => undefined) }
  act(() => {
    tree = TestRenderer.create(<ChatInput {...props} />, {
      createNodeMock: (element) => element.type === 'input'
        ? fileInputNode
        : { contains: () => false },
    })
  })
  return tree
}

function buttons(tree: TestRenderer.ReactTestRenderer) {
  return tree.root.findAllByType('button')
}

function chatInput(tree: TestRenderer.ReactTestRenderer) {
  return tree.root.findByProps({ 'data-testid': 'chat-input' })
}

function fileInput(tree: TestRenderer.ReactTestRenderer) {
  return tree.root.findByType('input')
}

function fileFixture(overrides: Partial<ChatInputFile> = {}): ChatInputFile {
  const file = new File(['hello'], overrides.name ?? 'notes.txt', { type: overrides.type ?? 'text/plain' })
  return {
    id: 'file-1',
    name: file.name,
    size: file.size,
    type: file.type,
    file,
    isDocument: true,
    ...overrides,
  }
}

afterEach(() => {
  createObjectURL.mockClear()
  revokeObjectURL.mockClear()
})

describe('ChatInput', () => {
  test('accepts supported audio and video while rejecting undeclared media', () => {
    const onFilesChange = mock(() => undefined)
    const tree = renderChatInput({ allowAttachments: true, inputModalities: ['text', 'audio', 'video'], onFilesChange })
    const audio = new File(['audio'], 'meeting.mp3', { type: 'audio/mpeg' })
    const video = new File(['video'], 'demo.mp4', { type: 'video/mp4' })
    const image = new File(['image'], 'secret.png', { type: 'image/png' })
    act(() => fileInput(tree).props.onChange({ target: { files: [audio, video, image] } }))
    expect(onFilesChange.mock.calls[0][0].map((item: ChatInputFile) => item.file)).toEqual([audio, video])
  })

  test('allows configured documents on text-only models', () => {
    const onFilesChange = mock(() => undefined)
    const tree = renderChatInput({ inputModalities: ['text'], enableFileUpload: true, onFilesChange })
    const document = new File(['report'], 'report.pdf', { type: 'application/pdf' })
    act(() => fileInput(tree).props.onChange({ target: { files: [document] } }))
    expect(onFilesChange.mock.calls[0][0][0].file).toBe(document)
  })

  test('reports text changes and submits trimmed text with Enter', () => {
    const onChange = mock(() => undefined)
    const onSubmit = mock(() => undefined)
    const tree = renderChatInput({ value: '  hello  ', onChange, onSubmit })

    act(() => {
      chatInput(tree).props.onChange({ target: { value: 'draft' } })
    })
    expect(onChange).toHaveBeenCalledWith('draft')

    act(() => {
      chatInput(tree).props.onKeyDown({
        key: 'Enter',
        shiftKey: false,
        preventDefault: mock(() => undefined),
      })
    })

    expect(onSubmit).toHaveBeenCalledWith('hello', undefined)
    expect(onChange).toHaveBeenLastCalledWith('')
  })

  test('keeps Shift+Enter and IME Enter from submitting', () => {
    const onSubmit = mock(() => undefined)
    const tree = renderChatInput({ value: 'hello', onSubmit })

    act(() => {
      chatInput(tree).props.onKeyDown({ key: 'Enter', shiftKey: true, preventDefault: mock(() => undefined) })
    })
    act(() => {
      chatInput(tree).props.onCompositionStart()
    })
    act(() => {
      chatInput(tree).props.onKeyDown({ key: 'Enter', shiftKey: false, preventDefault: mock(() => undefined) })
    })

    expect(onSubmit).not.toHaveBeenCalled()
  })

  test('disables send only for empty, disabled, and uploading states', () => {
    expect(buttons(renderChatInput({ value: '' })).at(-1)?.props.disabled).toBe(true)
    expect(buttons(renderChatInput({ value: 'hello', disabled: true })).at(-1)?.props.disabled).toBe(true)
    expect(buttons(renderChatInput({ value: 'hello', isLoading: true })).at(-1)?.props.disabled).toBe(false)
    expect(buttons(renderChatInput({ value: 'hello', isUploading: true })).at(-1)?.props.disabled).toBe(true)
    expect(buttons(renderChatInput({ value: 'hello' })).at(-1)?.props.disabled).toBe(false)
  })

  test('shows stop while streaming, allowing stop or sending steering', () => {
    const onStop = mock(() => undefined)
    const onSubmit = mock(() => undefined)
    const tree = renderChatInput({ value: 'hello', isStreaming: true, onStop, onSubmit })
    const stopButton = buttons(tree).find((button) => button.props['aria-label'] === 'stop')
    const sendButton = buttons(tree).find((button) => button.props['aria-label'] === 'send')

    // While a run is streaming, stop is present, and if text is typed, send (steering) is also available
    expect(stopButton).toBeDefined()
    expect(sendButton).toBeDefined()

    act(() => {
      stopButton?.props.onClick()
    })

    expect(onStop).toHaveBeenCalledTimes(1)
    expect(onSubmit).not.toHaveBeenCalled()
  })

  test('keeps stop available while a run is queued', () => {
    const onStop = mock(() => undefined)
    const onSubmit = mock(() => undefined)
    const tree = renderChatInput({ value: 'follow up', isLoading: true, onStop, onSubmit })
    const stopButton = buttons(tree).find((button) => button.props['aria-label'] === 'stop')

    act(() => {
      stopButton?.props.onClick()
    })

    expect(onStop).toHaveBeenCalledTimes(1)
    expect(onSubmit).not.toHaveBeenCalled()
  })

  test('submits controlled attachments, clears them, and revokes previews', () => {
    const file = fileFixture({ previewUrl: 'blob:old-preview' })
    const onSubmit = mock(() => undefined)
    const onFilesChange = mock(() => undefined)
    const tree = renderChatInput({ value: '', files: [file], onFilesChange, onSubmit })

    act(() => {
      buttons(tree).at(-1)?.props.onClick()
    })

    expect(onSubmit).toHaveBeenCalledWith('', [file])
    expect(onFilesChange).toHaveBeenCalledWith([])
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:old-preview')
  })

  test('disables attachments during an active run without dropping selected files', () => {
    const file = fileFixture()
    const onSubmit = mock(() => undefined)
    const tree = renderChatInput({
      value: 'steer',
      files: [file],
      isStreaming: true,
      onFilesChange: mock(() => undefined),
      onSubmit,
    })

    expect(fileInput(tree).props.disabled).toBe(true)
    act(() => {
      buttons(tree).find((button) => button.props['aria-label'] === 'send')?.props.onClick()
    })

    expect(onSubmit).not.toHaveBeenCalled()
    expect(tree.root.findAllByType('p').some((node) => node.children.includes('attachmentsDisabledDuringRun'))).toBe(true)
  })

  test('adds only allowed dropped files and respects max file slots', () => {
    const existingFile = fileFixture({ id: 'existing', name: 'existing.txt' })
    const image = new File(['img'], 'image.png', { type: 'image/png' })
    const document = new File(['doc'], 'doc.pdf', { type: 'application/pdf' })
    const ignored = new File(['zip'], 'archive.zip', { type: 'application/zip' })
    const onFilesChange = mock(() => undefined)
    const tree = renderChatInput({
      files: [existingFile],
      onFilesChange,
      allowAttachments: true,
      enableFileUpload: true,
      maxFiles: 3,
    })

    act(() => {
      tree.root.children[0].props.onDrop({
        preventDefault: mock(() => undefined),
        stopPropagation: mock(() => undefined),
        dataTransfer: { files: [image, document, ignored] },
      })
    })

    const nextFiles = onFilesChange.mock.calls[0][0] as ChatInputFile[]
    expect(nextFiles.map((file) => file.name)).toEqual(['existing.txt', 'image.png', 'doc.pdf'])
    expect(nextFiles[1].previewUrl).toBe('blob:preview')
    expect(nextFiles[2].isDocument).toBe(true)
  })

  test('disables attachment control when max files is reached', () => {
    const tree = renderChatInput({ files: [fileFixture()], maxFiles: 1, onFilesChange: mock(() => undefined) })

    expect(fileInput(tree).props.disabled).toBe(true)
    expect(buttons(tree).find((button) => button.props.className.includes('h-9 w-9'))?.props.disabled).toBe(true)
  })

  test('selects files, resets the input, and clears internal attachments after submit', () => {
    const image = new File(['img'], 'image.png', { type: 'image/png' })
    const document = new File(['doc'], 'notes.md', { type: 'text/markdown' })
    const onSubmit = mock(() => undefined)
    const tree = renderChatInput({ value: '', enableFileUpload: true, onSubmit })
    const input = fileInput(tree)
    const target = { files: [image, document], value: 'selected' }

    act(() => {
      input.props.onChange({ target })
    })

    expect(fileInputNode.value).toBe('')
    expect(createObjectURL).toHaveBeenCalledWith(image)
    expect(tree.root.findByProps({ alt: 'image.png' })).toBeTruthy()
    expect(tree.root.findAllByType('span').some((span) => span.children.includes('notes.md'))).toBe(true)

    act(() => {
      buttons(tree).at(-1)?.props.onClick()
    })

    expect(onSubmit.mock.calls[0][1]).toHaveLength(2)
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:preview')
    expect(tree.root.findAllByProps({ alt: 'image.png' })).toHaveLength(0)
  })

  test('rejects oversized selections and selections beyond the remaining count', () => {
    const tooLarge = new File(['x'], 'large.pdf', { type: 'application/pdf' })
    Object.defineProperty(tooLarge, 'size', { value: 11 * 1024 * 1024 })
    const onFilesChange = mock(() => undefined)
    const tree = renderChatInput({
      files: [fileFixture()],
      onFilesChange,
      enableFileUpload: true,
      maxFiles: 1,
      fileUploadConfig: {
        max_file_size: 10 * 1024 * 1024,
        max_files: 1,
        allowed_extensions: ['.pdf'],
      },
    })

    act(() => {
      fileInput(tree).props.onChange({ target: { files: [tooLarge], value: 'selected' } })
    })
    expect(onFilesChange).not.toHaveBeenCalled()

    act(() => tree.update(<ChatInput enableFileUpload fileUploadConfig={{
      max_file_size: 10 * 1024 * 1024,
      max_files: 2,
      allowed_extensions: ['.pdf'],
    }} onFilesChange={onFilesChange} />))
    act(() => {
      fileInput(tree).props.onChange({ target: { files: [tooLarge], value: 'selected' } })
    })

    expect(tree.root.findAllByType('p').some((p) => p.children.join('').includes('fileTooLarge'))).toBe(true)
    expect(onFilesChange).not.toHaveBeenCalled()
  })

  test('removes controlled image and document attachments and revokes image previews', () => {
    const image = fileFixture({
      id: 'image',
      name: 'image.png',
      type: 'image/png',
      isDocument: false,
      previewUrl: 'blob:image',
    })
    const document = fileFixture({ id: 'document', name: 'document.pdf', type: 'application/pdf' })
    const onFilesChange = mock(() => undefined)
    const tree = renderChatInput({ files: [image, document], onFilesChange })
    const removeButtons = buttons(tree).filter((button) => button.props.className.includes('absolute') || button.props.className.includes('ml-0.5'))

    act(() => removeButtons[0].props.onClick())
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:image')
    expect(onFilesChange).toHaveBeenLastCalledWith([document])

    act(() => removeButtons[1].props.onClick())
    expect(onFilesChange).toHaveBeenLastCalledWith([image])
  })

  test('handles drag state and ignores drops when attachments are disabled or types are unsupported', () => {
    const preventDefault = mock(() => undefined)
    const stopPropagation = mock(() => undefined)
    const ignored = new File(['zip'], 'archive.zip', { type: 'application/zip' })
    const onFilesChange = mock(() => undefined)
    const tree = renderChatInput({ allowAttachments: false, enableFileUpload: false, onFilesChange })
    const dropZone = tree.root.children[0]

    act(() => dropZone.props.onDragEnter({ preventDefault, stopPropagation }))
    expect(tree.root.findAllByType('p').some((p) => p.children.includes('dropFiles'))).toBe(false)

    act(() => dropZone.props.onDragOver({ preventDefault, stopPropagation }))
    act(() => dropZone.props.onDrop({ preventDefault, stopPropagation, dataTransfer: { files: [ignored] } }))
    expect(onFilesChange).not.toHaveBeenCalled()

    act(() => tree.update(<ChatInput allowAttachments onFilesChange={onFilesChange} />))
    act(() => tree.root.children[0].props.onDragEnter({ preventDefault, stopPropagation }))
    expect(tree.root.findAllByType('p').some((p) => p.children.includes('dropFiles'))).toBe(true)
    act(() => tree.root.children[0].props.onDragLeave({ preventDefault, stopPropagation, relatedTarget: null }))
    act(() => tree.root.children[0].props.onDrop({ preventDefault, stopPropagation, dataTransfer: { files: [ignored] } }))
    expect(onFilesChange).not.toHaveBeenCalled()
    expect(preventDefault).toHaveBeenCalled()
    expect(stopPropagation).toHaveBeenCalled()
  })

  test('pastes enabled image and document files while rejecting unsupported clipboard items', () => {
    const image = new File(['img'], 'image.png', { type: 'image/png' })
    Object.defineProperty(image, 'name', { value: '' })
    const document = new File(['doc'], 'notes.txt', { type: 'text/plain' })
    const ignored = new File(['zip'], 'archive.zip', { type: 'application/zip' })
    const preventDefault = mock(() => undefined)
    const onFilesChange = mock(() => undefined)
    const tree = renderChatInput({ allowAttachments: true, enableFileUpload: true, maxFiles: 2, onFilesChange })

    act(() => {
      chatInput(tree).props.onPaste({
        preventDefault,
        clipboardData: {
          items: [
            { kind: 'string', getAsFile: () => null },
            { kind: 'file', getAsFile: () => null },
            { kind: 'file', getAsFile: () => ignored },
            { kind: 'file', getAsFile: () => image },
            { kind: 'file', getAsFile: () => document },
          ],
        },
      })
    })

    expect(preventDefault).toHaveBeenCalledTimes(1)
    const pasted = onFilesChange.mock.calls[0][0] as ChatInputFile[]
    expect(pasted.map((file) => file.name)).toEqual([expect.stringContaining('pasted-image-'), 'notes.txt'])
    expect(pasted[0].previewUrl).toBe('blob:preview')
    expect(pasted[1].isDocument).toBe(true)

    const disabledTree = renderChatInput({ allowAttachments: false, enableFileUpload: false, onFilesChange })
    act(() => chatInput(disabledTree).props.onPaste({ preventDefault, clipboardData: { items: [] } }))
    act(() => chatInput(disabledTree).props.onPaste({ preventDefault, clipboardData: undefined }))
    expect(preventDefault).toHaveBeenCalledTimes(1)
  })


  test('does not submit empty text or attachments when Enter is pressed', () => {
    const onSubmit = mock(() => undefined)
    const preventDefault = mock(() => undefined)
    const tree = renderChatInput({ value: '  ', onSubmit })

    act(() => chatInput(tree).props.onKeyDown({ key: 'Enter', shiftKey: false, preventDefault }))

    expect(preventDefault).toHaveBeenCalledTimes(1)
    expect(onSubmit).not.toHaveBeenCalled()
  })

  test('renders selected reference images, allows removing them, and enables submit', () => {
    const onSubmit = mock(() => undefined)
    const onRemoveImageReference = mock(() => undefined)
    const tree = renderChatInput({
      value: '',
      imageReferences: [{ asset_ref: 'ref-1', url: 'https://files.example.test/ref-1.png' }],
      onRemoveImageReference,
      onSubmit,
    })

    expect(tree.root.findByProps({ 'data-testid': 'reference-image-preview' })).toBeTruthy()
    const removeButton = buttons(tree).find((button) => button.props['aria-label'] === 'removeReferenceImage')
    expect(removeButton).toBeTruthy()

    const sendButton = buttons(tree).find((button) => button.props['aria-label'] === 'send')
    expect(sendButton?.props.disabled).toBe(false)

    act(() => {
      removeButton?.props.onClick()
    })
    expect(onRemoveImageReference).toHaveBeenCalledWith('ref-1')

    act(() => {
      sendButton?.props.onClick()
    })
    expect(onSubmit).toHaveBeenCalledWith('', undefined)
  })

})
