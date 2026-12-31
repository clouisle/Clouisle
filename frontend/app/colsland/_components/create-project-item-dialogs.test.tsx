import { afterEach, beforeEach, describe, expect, mock, test } from 'bun:test'
import { Window } from 'happy-dom'
import React, { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import type {
  FileTreeNode,
  ProjectDocument,
  ProjectFolder,
} from '@/lib/api'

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
  KeyboardEvent: browser.KeyboardEvent,
})
;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean })
  .IS_REACT_ACT_ENVIRONMENT = true

function translate(key: string, values?: Record<string, unknown>) {
  return values ? `${key}${JSON.stringify(values)}` : key
}

mock.module('@/lib/i18n', () => ({
  useTranslations: () => translate,
}))

const createdFolder: ProjectFolder = {
  id: 'folder-new',
  project_id: 'project-1',
  name: 'Design',
  asset_count: 0,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
}
const createdDocument: ProjectDocument = {
  id: 'document-new',
  project_id: 'project-1',
  title: 'Notes',
  revision: 1,
  content: [],
  content_version: 1,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
}

const createFolder = mock(
  async (): Promise<ProjectFolder> => createdFolder,
)
const createDocument = mock(
  async (): Promise<ProjectDocument> => createdDocument,
)

mock.module('@/lib/api', () => ({
  colslandApi: { createFolder, createDocument },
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
  DialogFooter: ({ children }: ChildrenProps) => <div>{children}</div>,
}))

mock.module('@/components/ui/input', () => ({
  Input: ({ onChange, ...props }: React.InputHTMLAttributes<HTMLInputElement>) => (
    <input {...props} onInput={onChange} />
  ),
}))

mock.module('@/components/ui/button', () => ({
  Button: ({
    children,
    disabled,
    onClick,
  }: ChildrenProps & {
    disabled?: boolean
    onClick?: React.MouseEventHandler<HTMLButtonElement>
  }) => (
    <button type="button" disabled={disabled} onClick={onClick}>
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
const { CreateDocumentDialog, CreateFolderDialog } = await import(
  './create-project-item-dialogs'
)

const roots: Root[] = []

beforeEach(() => {
  createFolder.mockClear()
  createDocument.mockClear()
  createFolder.mockImplementation(async () => createdFolder)
  createDocument.mockImplementation(async () => createdDocument)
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

function typeInto(input: HTMLInputElement, value: string) {
  const descriptor = Object.getOwnPropertyDescriptor(
    browser.HTMLInputElement.prototype,
    'value',
  )!
  act(() => {
    descriptor.set!.call(input, value)
    input.dispatchEvent(new browser.Event('input', { bubbles: true }))
  })
}

function buttonByText(container: HTMLElement, text: string) {
  return Array.from(container.querySelectorAll('button')).find(
    button => button.textContent?.trim() === text,
  )
}

const folders = [
  makeFolder('folder-docs', 'Docs', [
    makeFolder('folder-nested', 'Nested'),
  ]),
]

describe('CreateFolderDialog', () => {
  test('creates a trimmed folder in the initial folder and notifies the caller', async () => {
    const onOpenChange = mock(() => undefined)
    const onCreated = mock(() => Promise.resolve())
    const { container } = render(
      <CreateFolderDialog
        open
        onOpenChange={onOpenChange}
        projectId="project-1"
        folders={folders}
        initialFolderId="folder-nested"
        onCreated={onCreated}
      />,
    )

    expect(
      container.querySelector('[data-testid="select-value"]')?.textContent,
    ).toBe('Docs / Nested')
    expect(container.textContent).toContain('newFolder')
    expect(container.textContent).toContain('folderName')

    const input = container.querySelector<HTMLInputElement>('input')!
    typeInto(input, '  Design  ')
    act(() => buttonByText(container, 'create')!.click())

    await flush()
    expect(createFolder).toHaveBeenCalledTimes(1)
    expect(createFolder).toHaveBeenCalledWith(
      'project-1',
      'Design',
      'folder-nested',
    )
    expect(onOpenChange).toHaveBeenCalledWith(false)
    expect(onCreated).toHaveBeenCalledWith(createdFolder)
  })

  test('submits on Enter and targets the project root after switching folders', async () => {
    const onOpenChange = mock(() => undefined)
    const onCreated = mock(() => Promise.resolve())
    const { container } = render(
      <CreateFolderDialog
        open
        onOpenChange={onOpenChange}
        projectId="project-1"
        folders={folders}
        initialFolderId="folder-docs"
        onCreated={onCreated}
      />,
    )

    act(() =>
      container.querySelector<HTMLButtonElement>('[data-testid="select-option-__root__"]')!.click(),
    )
    expect(container.querySelector('[data-testid="select"]')?.getAttribute('data-value')).toBe('__root__')
    expect(container.querySelector('[data-testid="select-value"]')?.textContent).toBe('rootFolderName')

    const input = container.querySelector<HTMLInputElement>('input')!
    typeInto(input, 'Root folder')
    act(() => {
      input.dispatchEvent(
        new browser.KeyboardEvent('keydown', { key: 'Enter', bubbles: true }),
      )
    })

    await flush()
    expect(createFolder).toHaveBeenCalledWith('project-1', 'Root folder', null)
    expect(onCreated).toHaveBeenCalledTimes(1)
  })

  test('does nothing for blank names and falls back to the root label for an unknown folder', async () => {
    const { container } = render(
      <CreateFolderDialog
        open
        onOpenChange={mock(() => undefined)}
        projectId="project-1"
        folders={folders}
        initialFolderId="folder-missing"
        onCreated={mock(() => undefined)}
      />,
    )

    expect(container.querySelector('[data-testid="select-value"]')?.textContent).toBe('rootFolderName')
    expect(buttonByText(container, 'create')!.disabled).toBe(true)

    const input = container.querySelector<HTMLInputElement>('input')!
    typeInto(input, '   ')
    act(() => {
      input.dispatchEvent(
        new browser.KeyboardEvent('keydown', { key: 'Enter', bubbles: true }),
      )
    })
    await flush()
    expect(createFolder).not.toHaveBeenCalled()

    act(() => buttonByText(container, 'create')!.click())
    await flush()
    expect(createFolder).not.toHaveBeenCalled()
  })

  test('disables the form while the folder request is pending', async () => {
    const pending = Promise.withResolvers<ProjectFolder>()
    createFolder.mockImplementation(() => pending.promise)
    const onCreated = mock(() => Promise.resolve())
    const { container } = render(
      <CreateFolderDialog
        open
        onOpenChange={mock(() => undefined)}
        projectId="project-1"
        folders={folders}
        initialFolderId={null}
        onCreated={onCreated}
      />,
    )

    typeInto(container.querySelector<HTMLInputElement>('input')!, 'Pending')
    act(() => buttonByText(container, 'create')!.click())

    expect(container.querySelector('[data-testid="select"]')?.getAttribute('data-disabled')).toBe('true')
    expect(buttonByText(container, 'create')!.disabled).toBe(true)
    expect(buttonByText(container, 'cancel')!.disabled).toBe(true)
    expect(onCreated).not.toHaveBeenCalled()

    await act(async () => {
      pending.resolve(createdFolder)
      await Bun.sleep(0)
    })
    expect(onCreated).toHaveBeenCalledWith(createdFolder)
  })

  test('closes without creating a folder from the cancel action', () => {
    const onOpenChange = mock(() => undefined)
    const { container } = render(
      <CreateFolderDialog
        open
        onOpenChange={onOpenChange}
        projectId="project-1"
        folders={folders}
        initialFolderId={null}
        onCreated={mock(() => undefined)}
      />,
    )

    act(() => buttonByText(container, 'cancel')!.click())
    expect(onOpenChange).toHaveBeenCalledWith(false)
    expect(createFolder).not.toHaveBeenCalled()
  })

  test('resets name and target whenever the dialog reopens', () => {
    const { container, root } = render(
      <CreateFolderDialog
        open={false}
        onOpenChange={mock(() => undefined)}
        projectId="project-1"
        folders={folders}
        initialFolderId="folder-docs"
        onCreated={mock(() => undefined)}
      />,
    )
    expect(container.querySelector('input')).toBeNull()

    act(() =>
      root.render(
        <CreateFolderDialog
          open
          onOpenChange={mock(() => undefined)}
          projectId="project-1"
          folders={folders}
          initialFolderId="folder-docs"
          onCreated={mock(() => undefined)}
        />,
      ),
    )
    typeInto(container.querySelector<HTMLInputElement>('input')!, 'Temporary')

    act(() =>
      root.render(
        <CreateFolderDialog
          open={false}
          onOpenChange={mock(() => undefined)}
          projectId="project-1"
          folders={folders}
          initialFolderId="folder-docs"
          onCreated={mock(() => undefined)}
        />,
      ),
    )
    act(() =>
      root.render(
        <CreateFolderDialog
          open
          onOpenChange={mock(() => undefined)}
          projectId="project-1"
          folders={folders}
          initialFolderId="folder-nested"
          onCreated={mock(() => undefined)}
        />,
      ),
    )

    expect(container.querySelector<HTMLInputElement>('input')!.value).toBe('')
    expect(container.querySelector('[data-testid="select"]')?.getAttribute('data-value')).toBe('folder-nested')
    expect(container.querySelector('[data-testid="select-value"]')?.textContent).toBe('Docs / Nested')
  })
})

describe('CreateDocumentDialog', () => {
  test('creates a trimmed document in the selected folder and notifies the caller', async () => {
    const onOpenChange = mock(() => undefined)
    const onCreated = mock(() => Promise.resolve())
    const { container } = render(
      <CreateDocumentDialog
        open
        onOpenChange={onOpenChange}
        projectId="project-1"
        folders={folders}
        initialFolderId={null}
        onCreated={onCreated}
      />,
    )

    expect(container.textContent).toContain('newDocument')
    expect(container.querySelector('[data-testid="select-value"]')?.textContent).toBe('rootFolderName')
    act(() =>
      container.querySelector<HTMLButtonElement>('[data-testid="select-option-folder-docs"]')!.click(),
    )
    typeInto(container.querySelector<HTMLInputElement>('input')!, '  Notes  ')
    act(() => buttonByText(container, 'create')!.click())

    await flush()
    expect(createDocument).toHaveBeenCalledWith('project-1', {
      title: 'Notes',
      folder_id: 'folder-docs',
    })
    expect(onOpenChange).toHaveBeenCalledWith(false)
    expect(onCreated).toHaveBeenCalledWith(createdDocument)
  })

  test('submits on Enter and still supports an empty title', async () => {
    const onCreated = mock(() => Promise.resolve())
    const { container } = render(
      <CreateDocumentDialog
        open
        onOpenChange={mock(() => undefined)}
        projectId="project-1"
        folders={folders}
        initialFolderId="folder-nested"
        onCreated={onCreated}
      />,
    )

    const input = container.querySelector<HTMLInputElement>('input')!
    act(() => {
      input.dispatchEvent(
        new browser.KeyboardEvent('keydown', { key: 'Enter', bubbles: true }),
      )
    })

    await flush()
    expect(createDocument).toHaveBeenCalledWith('project-1', {
      title: '',
      folder_id: 'folder-nested',
    })
    expect(onCreated).toHaveBeenCalledTimes(1)
  })

  test('disables the form while the document request is pending', async () => {
    const pending = Promise.withResolvers<ProjectDocument>()
    createDocument.mockImplementation(() => pending.promise)
    const onCreated = mock(() => Promise.resolve())
    const { container } = render(
      <CreateDocumentDialog
        open
        onOpenChange={mock(() => undefined)}
        projectId="project-1"
        folders={folders}
        initialFolderId={null}
        onCreated={onCreated}
      />,
    )

    act(() => buttonByText(container, 'create')!.click())
    expect(container.querySelector('[data-testid="select"]')?.getAttribute('data-disabled')).toBe('true')
    expect(buttonByText(container, 'create')!.disabled).toBe(true)
    expect(buttonByText(container, 'cancel')!.disabled).toBe(true)

    await act(async () => {
      pending.resolve(createdDocument)
      await Bun.sleep(0)
    })
    expect(onCreated).toHaveBeenCalledWith(createdDocument)
  })

  test('closes without creating a document from the cancel action', () => {
    const onOpenChange = mock(() => undefined)
    const { container } = render(
      <CreateDocumentDialog
        open
        onOpenChange={onOpenChange}
        projectId="project-1"
        folders={folders}
        initialFolderId={null}
        onCreated={mock(() => undefined)}
      />,
    )

    act(() => buttonByText(container, 'cancel')!.click())
    expect(onOpenChange).toHaveBeenCalledWith(false)
    expect(createDocument).not.toHaveBeenCalled()
  })

  test('resets title and target whenever the dialog reopens', () => {
    const { container, root } = render(
      <CreateDocumentDialog
        open
        onOpenChange={mock(() => undefined)}
        projectId="project-1"
        folders={folders}
        initialFolderId="folder-docs"
        onCreated={mock(() => undefined)}
      />,
    )
    typeInto(container.querySelector<HTMLInputElement>('input')!, 'Temporary')

    act(() =>
      root.render(
        <CreateDocumentDialog
          open={false}
          onOpenChange={mock(() => undefined)}
          projectId="project-1"
          folders={folders}
          initialFolderId="folder-docs"
          onCreated={mock(() => undefined)}
        />,
      ),
    )
    act(() =>
      root.render(
        <CreateDocumentDialog
          open
          onOpenChange={mock(() => undefined)}
          projectId="project-1"
          folders={folders}
          initialFolderId="folder-nested"
          onCreated={mock(() => undefined)}
        />,
      ),
    )

    expect(container.querySelector<HTMLInputElement>('input')!.value).toBe('')
    expect(container.querySelector('[data-testid="select"]')?.getAttribute('data-value')).toBe('folder-nested')
  })
})
