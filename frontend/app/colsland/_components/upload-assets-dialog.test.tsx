import { afterEach, beforeEach, describe, expect, mock, test } from 'bun:test'
import { Window } from 'happy-dom'
import React, { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import type { FileTreeNode } from '@/lib/api'

const browser = new Window({ url: 'https://example.test/' })
Object.assign(globalThis, {
  window: browser,
  document: browser.document,
  navigator: browser.navigator,
  HTMLElement: browser.HTMLElement,
  HTMLInputElement: browser.HTMLInputElement,
  Element: browser.Element,
  Node: browser.Node,
  Event: browser.Event,
  File: browser.File,
})
;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean })
  .IS_REACT_ACT_ENVIRONMENT = true

function translate(key: string, values?: Record<string, unknown>) {
  return values ? `${key}${JSON.stringify(values)}` : key
}

mock.module('@/lib/i18n', () => ({
  useTranslations: () => translate,
}))

const success = mock(() => undefined)
const error = mock(() => undefined)
mock.module('sonner', () => ({ toast: { success, error } }))

let uploadBehaviour: (file: File) => Promise<unknown> = async () => ({})
const uploadAsset = mock(
  (projectId: string, file: File, folderId: string | null): Promise<unknown> => {
    void projectId
    void folderId
    return uploadBehaviour(file)
  },
)

mock.module('@/lib/api', () => ({
  colslandApi: { uploadAsset },
}))

mock.module('lucide-react', () => ({
  FileText: () => <span data-testid="file-icon" />,
  Loader2: () => <span data-testid="loader-icon" />,
  Upload: () => <span data-testid="upload-icon" />,
  X: () => <span data-testid="x-icon" />,
}))

type ChildrenProps = { children?: React.ReactNode }

mock.module('@/components/ui/dialog', () => ({
  Dialog: ({ open, children }: ChildrenProps & { open: boolean }) => (
    <div data-testid="dialog-root" data-open={String(open)}>
      {open ? children : null}
    </div>
  ),
  DialogContent: ({ children }: ChildrenProps) => (
    <div data-testid="dialog-content">{children}</div>
  ),
  DialogHeader: ({ children }: ChildrenProps) => <div>{children}</div>,
  DialogTitle: ({ children }: ChildrenProps) => <h2>{children}</h2>,
  DialogDescription: ({ children }: ChildrenProps) => <p>{children}</p>,
  DialogFooter: ({ children }: ChildrenProps) => <div>{children}</div>,
}))

mock.module('@/components/ui/progress', () => ({
  Progress: ({ value }: { value: number }) => (
    <div data-testid="progress" data-value={String(value)} />
  ),
}))

mock.module('@/components/ui/button', () => ({
  Button: ({
    children,
    disabled,
    onClick,
    'aria-label': ariaLabel,
  }: ChildrenProps & {
    disabled?: boolean
    onClick?: React.MouseEventHandler<HTMLButtonElement>
    'aria-label'?: string
  }) => (
    <button
      type="button"
      aria-label={ariaLabel}
      disabled={disabled}
      onClick={onClick}
    >
      {children}
    </button>
  ),
}))

mock.module('@/components/ui/select', () => {
  const SelectChangeContext = React.createContext<(value: string) => void>(
    () => undefined,
  )
  return {
    Select: ({
      value,
      onValueChange,
      disabled,
      children,
    }: ChildrenProps & {
      value: string
      onValueChange: (value: string) => void
      disabled?: boolean
    }) => (
      <SelectChangeContext.Provider value={onValueChange}>
        <div
          data-testid="select"
          data-value={value}
          data-disabled={String(Boolean(disabled))}
        >
          {children}
        </div>
      </SelectChangeContext.Provider>
    ),
    SelectContent: ({ children }: ChildrenProps) => <div>{children}</div>,
    SelectItem: ({ value, children }: { value: string; children?: React.ReactNode }) => {
      const onValueChange = React.useContext(SelectChangeContext)
      return (
        <button
          type="button"
          data-testid={`select-option-${value}`}
          onClick={() => onValueChange(value)}
        >
          {children}
        </button>
      )
    },
    SelectTrigger: ({ children }: ChildrenProps) => (
      <div data-testid="select-trigger">{children}</div>
    ),
    SelectValue: ({ children }: ChildrenProps) => (
      <span data-testid="select-value">{children}</span>
    ),
  }
})

// Static import cannot run after mock.module registrations for the UI locale.
const { UploadAssetsDialog } = await import('./upload-assets-dialog')

const roots: Root[] = []

beforeEach(() => {
  uploadAsset.mockClear()
  success.mockClear()
  error.mockClear()
  uploadBehaviour = async () => ({})
})

afterEach(() => {
  for (const root of roots.splice(0)) act(() => root.unmount())
  document.body.replaceChildren()
})

function makeFolder(
  id: string,
  name: string,
  children: FileTreeNode[] = [],
): FileTreeNode {
  return {
    id,
    name,
    parent_id: null,
    asset_count: 0,
    document_count: 0,
    assets: [],
    documents: [],
    children,
  }
}

function makeFile(name: string, size: number, type = 'text/plain'): File {
  const file = new File(['x'], name, { type })
  Object.defineProperty(file, 'size', { value: size })
  return file
}

function fileList(files: File[]): FileList {
  const list: Record<number | string, unknown> = {
    length: files.length,
    item: (index: number) => files[index] ?? null,
  }
  files.forEach((file, index) => {
    list[index] = file
  })
  return list as unknown as FileList
}

function render(element: React.ReactElement) {
  const container = document.body.appendChild(document.createElement('div'))
  const root = createRoot(container)
  roots.push(root)
  act(() => root.render(element))
  return { container, root }
}

async function flush() {
  await act(async () => {
    await Bun.sleep(0)
  })
}

function buttonByText(container: HTMLElement, text: string) {
  return Array.from(container.querySelectorAll('button')).find(
    button => button.textContent?.trim() === text,
  )
}

function chooseFiles(container: HTMLElement, files: File[]) {
  const input = container.querySelector<HTMLInputElement>('input[type="file"]')!
  Object.defineProperty(input, 'files', {
    value: fileList(files),
    configurable: true,
  })
  act(() =>
    input.dispatchEvent(new browser.Event('change', { bubbles: true })),
  )
}

function renderedFiles(container: HTMLElement) {
  return Array.from(container.querySelectorAll('li span.min-w-0')).map(
    node => node.textContent,
  )
}

const folders = [
  makeFolder('folder-docs', 'Docs', [makeFolder('folder-nested', 'Nested')]),
]

function renderDialog(
  overrides: Partial<React.ComponentProps<typeof UploadAssetsDialog>> = {},
) {
  return render(
    <UploadAssetsDialog
      open
      onOpenChange={mock(() => undefined)}
      projectId="project-1"
      initialFolderId={null}
      folders={folders}
      onUploaded={mock(() => Promise.resolve())}
      {...overrides}
    />,
  )
}

describe('UploadAssetsDialog', () => {
  test('shows the drop zone, supported formats, size limit, and opens the picker', () => {
    const { container } = renderDialog({ initialFolderId: 'folder-nested' })

    expect(container.textContent).toContain('uploadTitle')
    expect(container.textContent).toContain('uploadDescription')
    expect(container.textContent).toContain('uploadDropHint')
    expect(container.textContent).toContain('uploadGroupPdf (.pdf)')
    expect(container.textContent).toContain('uploadMaxSize{"size":"50 MB"}')
    expect(container.querySelector('[data-testid="select-value"]')?.textContent).toBe('Docs / Nested')
    expect(buttonByText(container, 'uploadAction{"count":0}')!.disabled).toBe(true)

    const input = container.querySelector<HTMLInputElement>('input[type="file"]')!
    expect(input.multiple).toBe(true)
    expect(input.accept).toContain('.pdf')
    expect(input.accept).toContain('.md')
    const picker = mock(() => undefined)
    input.click = picker as unknown as () => void

    act(() => container.querySelector<HTMLElement>('.border-dashed')!.click())
    expect(picker).toHaveBeenCalledTimes(1)
  })

  test('accepts supported files, rejects unsupported and oversized ones, and de-duplicates', () => {
    const { container } = renderDialog()
    const big = makeFile('huge.pdf', 51 * 1024 * 1024, 'application/pdf')

    chooseFiles(container, [
      makeFile('notes.txt', 1536, 'text/plain'),
      makeFile('tool.exe', 10, 'application/octet-stream'),
      big,
    ])

    expect(renderedFiles(container)).toEqual(['notes.txt'])
    expect(container.textContent).toContain('1.5 KB')
    expect(error).toHaveBeenCalledTimes(1)
    const message = String(error.mock.calls[0]?.[0])
    expect(message).toContain('unsupportedFileType{"type":".exe"}')
    expect(message).toContain('fileTooLarge{"size":"50 MB"}')

    chooseFiles(container, [makeFile('notes.txt', 1536, 'text/plain')])
    expect(renderedFiles(container)).toEqual(['notes.txt'])
    expect(error).toHaveBeenCalledTimes(1)
  })

  test('formats byte and megabyte sizes and removes a selected file', () => {
    const { container } = renderDialog()
    chooseFiles(container, [
      makeFile('tiny.txt', 3),
      makeFile('large.txt', 2 * 1024 * 1024),
    ])

    expect(container.textContent).toContain('3 B')
    expect(container.textContent).toContain('2.0 MB')

    const remove = container.querySelector<HTMLButtonElement>(
      'button[aria-label="removeFile"]',
    )!
    act(() => remove.click())
    expect(renderedFiles(container)).toEqual(['large.txt'])
  })

  test('tracks drag state and accepts dropped files', () => {
    const { container } = renderDialog()
    const zone = container.querySelector<HTMLElement>('.border-dashed')!

    act(() =>
      zone.dispatchEvent(new browser.Event('dragover', { bubbles: true, cancelable: true })),
    )
    expect(zone.className).toContain('border-primary')

    act(() =>
      zone.dispatchEvent(new browser.Event('dragleave', { bubbles: true, cancelable: true })),
    )
    expect(zone.className).not.toContain('border-primary')

    const drop = new browser.Event('drop', { bubbles: true, cancelable: true })
    Object.defineProperty(drop, 'dataTransfer', {
      value: { files: fileList([makeFile('dropped.pdf', 10, 'application/pdf')]) },
    })
    act(() => zone.dispatchEvent(drop))

    expect(zone.className).not.toContain('border-primary')
    expect(renderedFiles(container)).toEqual(['dropped.pdf'])
  })

  test('closes without uploading from the cancel action', () => {
    const onOpenChange = mock(() => undefined)
    const { container } = renderDialog({ onOpenChange })
    chooseFiles(container, [makeFile('notes.txt', 10)])

    act(() => buttonByText(container, 'cancel')!.click())
    expect(onOpenChange).toHaveBeenCalledWith(false)
    expect(uploadAsset).not.toHaveBeenCalled()
  })

  test('uploads every file to the selected folder and reports progress', async () => {
    const pending: PromiseWithResolvers<unknown>[] = []
    uploadBehaviour = () => {
      const next = Promise.withResolvers<unknown>()
      pending.push(next)
      return next.promise
    }
    const onOpenChange = mock(() => undefined)
    const onUploaded = mock(() => Promise.resolve())
    const { container } = renderDialog({
      onOpenChange,
      onUploaded,
      initialFolderId: 'folder-docs',
    })
    chooseFiles(container, [
      makeFile('a.txt', 10),
      makeFile('b.pdf', 20, 'application/pdf'),
    ])

    act(() => buttonByText(container, 'uploadAction{"count":2}')!.click())
    expect(pending).toHaveLength(1)
    expect(container.querySelector('[data-testid="progress"]')?.getAttribute('data-value')).toBe('0')
    expect(container.textContent).toContain('uploading (0%)')
    expect(buttonByText(container, 'uploading')!.disabled).toBe(true)
    expect(buttonByText(container, 'cancel')!.disabled).toBe(true)
    expect(container.querySelector('[data-testid="select"]')?.getAttribute('data-disabled')).toBe('true')

    await act(async () => {
      pending[0]!.resolve({})
      await Bun.sleep(0)
    })
    expect(pending).toHaveLength(2)
    expect(uploadAsset).toHaveBeenNthCalledWith(1, 'project-1', expect.any(File), 'folder-docs')
    expect(container.querySelector('[data-testid="progress"]')?.getAttribute('data-value')).toBe('50')
    expect(container.textContent).toContain('uploading (50%)')

    await act(async () => {
      pending[1]!.resolve({})
      await Bun.sleep(0)
    })
    expect(uploadAsset).toHaveBeenCalledTimes(2)
    expect(container.querySelector('[data-testid="progress"]')).toBeNull()
    expect(success).toHaveBeenCalledWith('uploadSuccess{"count":2}')
    expect(onOpenChange).toHaveBeenCalledWith(false)
    expect(onUploaded).toHaveBeenCalledTimes(1)
    expect(buttonByText(container, 'uploadAction{"count":2}')!.disabled).toBe(false)
  })

  test('reports a partial failure and still refreshes the asset list', async () => {
    uploadBehaviour = async (file: File) => {
      if (file.name === 'bad.pdf') throw new Error('upload failed')
      return {}
    }
    const onOpenChange = mock(() => undefined)
    const onUploaded = mock(() => Promise.resolve())
    const { container } = renderDialog({ onOpenChange, onUploaded })
    chooseFiles(container, [makeFile('good.txt', 10), makeFile('bad.pdf', 20)])

    act(() => buttonByText(container, 'uploadAction{"count":2}')!.click())
    await flush()

    expect(success).toHaveBeenCalledWith('uploadSuccess{"count":1}')
    expect(error).toHaveBeenCalledWith('uploadPartial{"uploaded":1,"failed":1}')
    expect(onOpenChange).toHaveBeenCalledWith(false)
    expect(onUploaded).toHaveBeenCalledTimes(1)
  })

  test('keeps the dialog open when every upload fails', async () => {
    uploadBehaviour = async () => {
      throw new Error('upload failed')
    }
    const onOpenChange = mock(() => undefined)
    const onUploaded = mock(() => Promise.resolve())
    const { container } = renderDialog({ onOpenChange, onUploaded })
    chooseFiles(container, [makeFile('a.txt', 10), makeFile('b.pdf', 20)])

    act(() => buttonByText(container, 'uploadAction{"count":2}')!.click())
    await flush()

    expect(uploadAsset).toHaveBeenCalledTimes(2)
    expect(success).not.toHaveBeenCalled()
    expect(error).toHaveBeenCalledWith('uploadPartial{"uploaded":0,"failed":2}')
    expect(onOpenChange).not.toHaveBeenCalled()
    expect(onUploaded).not.toHaveBeenCalled()
    expect(buttonByText(container, 'uploadAction{"count":2}')!.disabled).toBe(false)
  })

  test('uploads to the project root when the target is switched back', async () => {
    const { container } = renderDialog({ initialFolderId: 'folder-nested' })
    chooseFiles(container, [makeFile('root.pdf', 10)])

    act(() =>
      container.querySelector<HTMLButtonElement>('[data-testid="select-option-__root__"]')!.click(),
    )
    expect(container.querySelector('[data-testid="select-value"]')?.textContent).toBe('rootFolderName')
    act(() => buttonByText(container, 'uploadAction{"count":1}')!.click())
    await flush()

    expect(uploadAsset).toHaveBeenCalledWith('project-1', expect.any(File), null)
  })

  test('clears selected files and restores the target folder after closing', () => {
    const { container, root } = renderDialog({ initialFolderId: 'folder-docs' })
    chooseFiles(container, [makeFile('notes.txt', 10)])
    expect(renderedFiles(container)).toEqual(['notes.txt'])

    act(() =>
      root.render(
        <UploadAssetsDialog
          open={false}
          onOpenChange={mock(() => undefined)}
          projectId="project-1"
          initialFolderId="folder-docs"
          folders={folders}
          onUploaded={mock(() => Promise.resolve())}
        />,
      ),
    )
    act(() =>
      root.render(
        <UploadAssetsDialog
          open
          onOpenChange={mock(() => undefined)}
          projectId="project-1"
          initialFolderId="folder-nested"
          folders={folders}
          onUploaded={mock(() => Promise.resolve())}
        />,
      ),
    )

    expect(renderedFiles(container)).toEqual([])
    expect(container.querySelector('[data-testid="select"]')?.getAttribute('data-value')).toBe('folder-nested')
    expect(container.querySelector('[data-testid="select-value"]')?.textContent).toBe('Docs / Nested')
  })
})
