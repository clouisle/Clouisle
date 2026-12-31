import { afterEach, beforeEach, describe, expect, mock, spyOn, test } from 'bun:test'
import React from 'react'

import { act, create } from '@/test-utils/rtl-renderer'
import type { ReactTestRenderer } from '../../../test-utils/rtl-renderer'
import {
  colslandApi,
  type FileTreeNode,
  type ProjectAsset,
  type ProjectDocumentSummary,
  type TrashData,
} from '@/lib/api'
import type { FileTree } from '../../../lib/api'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

const router = {
  back: mock(() => {}),
  forward: mock(() => {}),
  refresh: mock(() => {}),
  push: mock(() => {}),
  replace: mock(() => {}),
  prefetch: mock(() => Promise.resolve()),
}
let params: Record<string, string | undefined> = { projectId: 'project-1' }
const downloadAsset = mock(async () => {})

mock.module('@/lib/navigation', () => ({
  useRouter: () => router,
  useParams: () => params,
}))
mock.module('@/lib/i18n', () => ({
  useTranslations: () => (key: string) => key,
}))

function passthrough(name: string) {
  return function Passthrough({ children, ...props }: Record<string, unknown>) {
    delete props.render
    return React.createElement('div', { ...props, 'data-mock': name }, children as React.ReactNode)
  }
}

function Button({ children, ...props }: Record<string, unknown>) {
  delete props.render
  delete props.variant
  delete props.size
  return React.createElement('button', props, children as React.ReactNode)
}

const sidebar = {
  isMobile: false,
  setOpenMobile: mock(() => {}),
}

mock.module('@/components/ui/button', () => ({ Button, buttonVariants: () => '' }))
mock.module('@/components/ui/input', () => ({
  Input: ({ onChange, ...props }: React.InputHTMLAttributes<HTMLInputElement>) =>
    React.createElement('input', { ...props, onInput: onChange }),
}))
mock.module('@/components/ui/sidebar', () => ({
  useSidebar: () => sidebar,
  SidebarHeader: passthrough('sidebar-header'),
  SidebarContent: ({ children, ...props }: Record<string, unknown>) =>
    React.createElement(
      'div',
      { ...props, 'data-sidebar-content': 'true' },
      children as React.ReactNode,
    ),
}))
mock.module('@/components/ui/tooltip', () => ({
  Tooltip: ({ children }: { children?: React.ReactNode }) =>
    React.createElement('span', null, children),
  TooltipTrigger: ({ render }: { render?: React.ReactNode }) => render ?? null,
  TooltipContent: () => null,
}))
mock.module('@/components/ui/dialog', () => ({
  Dialog: ({
    open,
    onOpenChange,
    children,
  }: {
    open?: boolean
    onOpenChange?: (open: boolean) => void
    children?: React.ReactNode
  }) =>
    open
      ? React.createElement(
          'div',
          { 'data-dialog': 'open' },
          React.createElement(
            'button',
            { 'data-dialog-close': 'true', onClick: () => onOpenChange?.(false) },
            'close',
          ),
          children,
        )
      : null,
  DialogContent: passthrough('dialog-content'),
  DialogHeader: passthrough('dialog-header'),
  DialogFooter: passthrough('dialog-footer'),
  DialogTitle: passthrough('dialog-title'),
}))
mock.module('@/components/file-type-icon', () => ({
  FileTypeIcon: ({ filename }: { filename?: string }) =>
    React.createElement('span', { 'data-file-icon': filename }, null),
}))
mock.module('@/components/chat/authenticated-asset', () => ({
  downloadAuthenticatedAsset: downloadAsset,
}))
mock.module('./upload-assets-dialog', () => ({
  UploadAssetsDialog: ({ open, onUploaded }: { open?: boolean; onUploaded?: () => Promise<void> }) =>
    open
      ? React.createElement(
          'button',
          { 'data-upload-dialog': 'true', onClick: () => void onUploaded?.() },
          'upload',
        )
      : null,
}))
mock.module('./create-project-item-dialogs', () => ({
  CreateFolderDialog: ({
    open,
    onCreated,
  }: {
    open?: boolean
    onCreated?: (folder: { id: string; name: string }) => Promise<void>
  }) =>
    open
      ? React.createElement(
          'button',
          {
            'data-create-folder': 'true',
            onClick: () => void onCreated?.({ id: 'new-folder', name: 'New folder' }),
          },
          'create folder',
        )
      : null,
  CreateDocumentDialog: ({
    open,
    onCreated,
  }: {
    open?: boolean
    onCreated?: (document: { id: string }) => Promise<void>
  }) =>
    open
      ? React.createElement(
          'button',
          {
            'data-create-document': 'true',
            onClick: () => void onCreated?.({ id: 'new-document' }),
          },
          'create document',
        )
      : null,
}))
mock.module('./confirm-dialog', () => ({
  ConfirmDialog: ({
    open,
    onOpenChange,
    title,
    description,
    confirmLabel,
    onConfirm,
  }: {
    open?: boolean
    onOpenChange?: (open: boolean) => void
    title?: string
    description?: string
    confirmLabel?: string
    onConfirm?: () => Promise<void>
  }) =>
    open
      ? React.createElement(
          'div',
          { 'data-confirm': 'true' },
          React.createElement('p', { 'data-confirm-title': 'true' }, title),
          React.createElement('p', { 'data-confirm-description': 'true' }, description),
          React.createElement(
            'button',
            { 'data-confirm-cancel': 'true', onClick: () => onOpenChange?.(false) },
            'cancel',
          ),
          React.createElement(
            'button',
            {
              'data-confirm-ok': 'true',
              onClick: async () => {
                await onConfirm?.()
                onOpenChange?.(false)
              },
            },
            confirmLabel,
          ),
        )
      : React.createElement(
          'button',
          { 'data-confirm-probe': 'true', onClick: () => void onConfirm?.() },
          'probe',
        ),
}))

interface WorkspaceState {
  projectId: string
  fileTree: FileTree | null
  loading?: boolean
  selectedFolderId: string | null
  setSelectedFolderId: (folderId: string | null) => void
  canEdit: boolean
  canManageTrash: boolean
  refreshFileTree: () => Promise<void>
}

const setSelectedFolderId = mock(() => {})
const refreshFileTree = mock(async () => {})
let workspace: WorkspaceState

mock.module('./workspace-context', () => ({ useWorkspace: () => workspace }))

// The UI primitives must be mocked before this component module and its imports load.
const { ProjectTree } = await import('./project-tree')

let renderer: ReactTestRenderer | undefined

function asset(overrides: Partial<ProjectAsset> = {}): ProjectAsset {
  return {
    id: 'asset-1',
    asset_id: 'a-1',
    folder_id: null,
    url: 'https://files.example.test/asset-1',
    original_name: 'diagram.png',
    content_type: 'image/png',
    size: 128,
    added_by: null,
    created_at: '2026-01-01T00:00:00Z',
    ...overrides,
  }
}

function documentSummary(overrides: Partial<ProjectDocumentSummary> = {}): ProjectDocumentSummary {
  return {
    id: 'doc-1',
    project_id: 'project-1',
    folder_id: null,
    title: 'Root doc',
    revision: 1,
    created_by: null,
    updated_by: null,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-02T00:00:00Z',
    ...overrides,
  }
}

function folder(overrides: Partial<FileTreeNode> = {}): FileTreeNode {
  return {
    id: 'folder-1',
    name: 'Folder One',
    parent_id: null,
    asset_count: 0,
    document_count: 0,
    assets: [],
    documents: [],
    children: [],
    ...overrides,
  }
}

function fileTree(overrides: Partial<FileTree> = {}): FileTree {
  const childFolder = folder({ id: 'folder-2', name: 'Folder Two', parent_id: 'folder-1' })
  return {
    folders: [
      folder({
        id: 'folder-1',
        name: 'Folder One',
        asset_count: 1,
        document_count: 1,
        children: [childFolder],
        documents: [documentSummary({ id: 'doc-folder', folder_id: 'folder-1', title: 'Folder doc' })],
        assets: [
          asset({
            id: 'asset-folder',
            asset_id: 'a-folder',
            folder_id: 'folder-1',
            original_name: 'notes.txt',
            content_type: 'text/plain',
          }),
        ],
      }),
    ],
    root: {
      documents: [documentSummary({ id: 'doc-root', title: '' })],
      assets: [asset({ id: 'asset-root', asset_id: 'a-root' })],
    },
    total_assets: 2,
    total_documents: 2,
    ...overrides,
  }
}

function trashData(overrides: Partial<TrashData> = {}): TrashData {
  return {
    folders: [
      {
        id: 'trash-folder',
        name: 'Old folder',
        path: 'Old / folder',
        parent_id: null,
        folder_count: 2,
        asset_count: 3,
        document_count: 4,
        deleted_at: '2026-01-03T00:00:00Z',
      },
    ],
    documents: [documentSummary({ id: 'trash-doc', title: 'Trashed doc' })],
    assets: [asset({ id: 'trash-asset', original_name: 'trashed.png' })],
    ...overrides,
  }
}

function spyApi() {
  return {
    updateFolder: spyOn(colslandApi, 'updateFolder').mockResolvedValue(folder()),
    deleteFolder: spyOn(colslandApi, 'deleteFolder').mockResolvedValue({
      folders_deleted: 1,
      assets_deleted: 0,
    }),
    deleteDocument: spyOn(colslandApi, 'deleteDocument').mockResolvedValue({ document_id: 'doc-1' }),
    deleteAsset: spyOn(colslandApi, 'deleteAsset').mockResolvedValue({ asset_id: 'asset-1' }),
    getAssetUsage: spyOn(colslandApi, 'getAssetUsage').mockResolvedValue({
      document_count: 0,
      documents: [],
    }),
    moveDocument: spyOn(colslandApi, 'moveDocument').mockResolvedValue(
      documentSummary() as never,
    ),
    moveAsset: spyOn(colslandApi, 'moveAsset').mockResolvedValue(asset() as never),
    getTrash: spyOn(colslandApi, 'getTrash').mockResolvedValue(trashData()),
    restoreDocument: spyOn(colslandApi, 'restoreDocument').mockResolvedValue(
      documentSummary() as never,
    ),
    restoreFolder: spyOn(colslandApi, 'restoreFolder').mockResolvedValue({} as never),
    restoreAsset: spyOn(colslandApi, 'restoreAsset').mockResolvedValue(asset() as never),
    purgeTrashFolder: spyOn(colslandApi, 'purgeTrashFolder').mockResolvedValue({}),
    purgeTrashDocument: spyOn(colslandApi, 'purgeTrashDocument').mockResolvedValue({}),
    purgeTrashAsset: spyOn(colslandApi, 'purgeTrashAsset').mockResolvedValue({}),
  }
}

async function settle(times = 4) {
  for (let index = 0; index < times; index += 1) {
    await act(async () => {
      const { promise, resolve } = Promise.withResolvers<void>()
      setTimeout(() => resolve(), 0)
      await promise
    })
  }
}

async function mount() {
  await act(async () => {
    renderer = create(<ProjectTree />)
  })
  await settle(2)
}

function byLabel(label: string): HTMLElement[] {
  return Array.from(document.querySelectorAll<HTMLElement>(`[aria-label="${label}"]`))
}

function clickLabel(label: string, index = 0) {
  act(() => byLabel(label)[index].click())
}

function sidebarContent(): HTMLElement {
  return document.querySelector<HTMLElement>('[data-sidebar-content]')!
}

function liContaining(text: string): HTMLElement {
  const button = Array.from(document.querySelectorAll<HTMLElement>('li button')).find(
    item => item.textContent === text,
  )
  expect(button).not.toBeUndefined()
  return button!.closest('li')!
}

function folderRow(index: number): HTMLElement {
  return byLabel('renameFolder')[index].parentElement!.parentElement as HTMLElement
}

function confirmDescription(): string {
  return document.querySelector('[data-confirm-description]')!.textContent ?? ''
}

async function confirm(): Promise<void> {
  const button = document.querySelector<HTMLButtonElement>('[data-confirm-ok]')!
  act(() => button.click())
  await settle(2)
}

function typeRename(value: string) {
  const input = document.querySelector<HTMLInputElement>('input[aria-label="renameFolderPrompt"]')!
  input.value = value
  act(() => {
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
}

function pressEnterOnRename() {
  const input = document.querySelector<HTMLInputElement>('input[aria-label="renameFolderPrompt"]')!
  act(() => {
    input.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
  })
}

function dragStart(element: HTMLElement, dataTransfer: Record<string, unknown> = { setData: mock() }) {
  act(() => {
    element.dispatchEvent(
      Object.assign(new window.Event('dragstart', { bubbles: true }), { dataTransfer }),
    )
  })
  return dataTransfer
}

async function drop(element: HTMLElement) {
  act(() => {
    element.dispatchEvent(new window.Event('drop', { bubbles: true, cancelable: true }))
  })
  await settle(2)
}

beforeEach(() => {
  params = { projectId: 'project-1' }
  sidebar.isMobile = false
  sidebar.setOpenMobile.mockClear()
  downloadAsset.mockClear()
  router.push.mockClear()
  setSelectedFolderId.mockClear()
  refreshFileTree.mockClear()
  workspace = {
    projectId: 'project-1',
    fileTree: fileTree(),
    loading: false,
    selectedFolderId: null,
    setSelectedFolderId,
    canEdit: true,
    canManageTrash: true,
    refreshFileTree,
  }
})

afterEach(() => {
  if (renderer) act(() => renderer!.unmount())
  renderer = undefined
  window.__colslandDraggedFolder = undefined
  window.__colslandDraggedDocument = undefined
  window.__colslandDraggedAsset = undefined
  mock.restore()
})

describe('ProjectTree header and empty state', () => {
  test('shows a skeleton instead of the empty state while the workspace loads', async () => {
    spyApi()
    workspace.loading = true
    workspace.fileTree = null
    await mount()

    expect(document.querySelectorAll('.animate-pulse').length).toBeGreaterThan(0)
    expect(document.body.textContent).not.toContain('filesEmpty')
    expect(byLabel('newDocument')).toHaveLength(0)
  })

  test('renders edit and trash controls when permitted and an empty message without files', async () => {
    spyApi()
    workspace.fileTree = {
      folders: [],
      root: { documents: [], assets: [] },
      total_assets: 0,
      total_documents: 0,
    }
    await mount()
    expect(byLabel('newDocument')).toHaveLength(1)
    expect(byLabel('newFolder')).toHaveLength(1)
    expect(byLabel('uploadAsset')).toHaveLength(1)
    expect(byLabel('trashTitle')).toHaveLength(1)
    expect(document.body.textContent).toContain('filesEmpty')
  })

  test('hides edit and trash controls for read-only visitors', async () => {
    spyApi()
    workspace.canEdit = false
    workspace.canManageTrash = false
    await mount()

    expect(byLabel('newDocument')).toHaveLength(0)
    expect(byLabel('newFolder')).toHaveLength(0)
    expect(byLabel('uploadAsset')).toHaveLength(0)
    expect(byLabel('trashTitle')).toHaveLength(0)
    expect(byLabel('renameFolder')).toHaveLength(0)
    expect(byLabel('deleteDocument')).toHaveLength(0)
    expect(byLabel('deleteAsset')).toHaveLength(0)
    expect(document.querySelector('li[draggable="false"]')).not.toBeNull()
  })
})

describe('ProjectTree folder navigation', () => {
  test('auto-expands every folder and toggles a folder open and closed', async () => {
    spyApi()
    await mount()

    expect(byLabel('collapseFolder')).toHaveLength(2)
    expect(document.body.textContent).toContain('Folder Two')

    clickLabel('collapseFolder', 0)
    expect(document.body.textContent).not.toContain('Folder Two')
    expect(byLabel('expandFolder')).toHaveLength(1)

    clickLabel('expandFolder', 0)
    expect(document.body.textContent).toContain('Folder Two')
  })

  test('selects a folder and navigates to its route', async () => {
    spyApi()
    await mount()

    const button = Array.from(document.querySelectorAll('button')).find(
      item => item.textContent === 'Folder One',
    )!
    act(() => button.click())

    expect(setSelectedFolderId).toHaveBeenCalledWith('folder-1')
    expect(router.push).toHaveBeenCalledWith('/colsland/projects/project-1/folders/folder-1')
    expect(sidebar.setOpenMobile).not.toHaveBeenCalled()
  })

  test('syncs the route folder after the workspace finishes loading', async () => {
    spyApi()
    params = { projectId: 'project-1', folderId: 'folder-2' }
    workspace.loading = true
    await mount()

    expect(setSelectedFolderId).not.toHaveBeenCalled()
    workspace.loading = false
    act(() => renderer!.update(<ProjectTree />))
    expect(setSelectedFolderId).toHaveBeenCalledWith('folder-2')
  })

  test('closes the mobile sidebar when navigating and syncs the route folder', async () => {
    spyApi()
    sidebar.isMobile = true
    params = { projectId: 'project-1', folderId: 'folder-2' }
    await mount()

    expect(setSelectedFolderId).toHaveBeenCalledWith('folder-2')

    const button = Array.from(document.querySelectorAll('button')).find(
      item => item.textContent === 'Folder One',
    )!
    act(() => button.click())
    expect(sidebar.setOpenMobile).toHaveBeenCalledWith(false)
  })
})

describe('ProjectTree documents and assets', () => {
  test('navigates to a document and highlights the active document', async () => {
    spyApi()
    params = { projectId: 'project-1', documentId: 'doc-folder' }
    await mount()

    const row = liContaining('Folder doc')
    expect(row.className).toContain('bg-accent')
    const button = Array.from(row.querySelectorAll('button')).find(
      item => item.textContent === 'Folder doc',
    )!
    act(() => button.click())
    expect(router.push).toHaveBeenCalledWith(
      '/colsland/projects/project-1/documents/doc-folder',
    )
    expect(sidebar.setOpenMobile).not.toHaveBeenCalled()
  })

  test('navigates to an asset, downloads it, and highlights the active asset', async () => {
    spyApi()
    params = { projectId: 'project-1', assetId: 'asset-root' }
    await mount()

    const row = liContaining('diagram.png')
    expect(row.className).toContain('bg-accent')

    const open = Array.from(row.querySelectorAll('button')).find(
      item => item.textContent === 'diagram.png',
    )!
    act(() => open.click())
    expect(router.push).toHaveBeenCalledWith('/colsland/projects/project-1/files/asset-root')

    const download = row.querySelector<HTMLButtonElement>('[aria-label="download"]')!
    act(() => download.click())
    expect(downloadAsset).toHaveBeenCalledWith(
      'https://files.example.test/asset-1',
      'diagram.png',
    )
  })

  test('closes the mobile sidebar when opening a document', async () => {
    spyApi()
    sidebar.isMobile = true
    await mount()

    const row = liContaining('Folder doc')
    act(() => row.querySelector('button')!.click())
    expect(sidebar.setOpenMobile).toHaveBeenCalledWith(false)
  })
})

describe('ProjectTree folder rename', () => {
  test('renames a folder from the save button and refreshes', async () => {
    const api = spyApi()
    await mount()

    clickLabel('renameFolder', 0)
    expect(document.querySelector('[data-dialog]')?.textContent).toContain('renameFolder')
    typeRename('Renamed folder')
    const save = Array.from(document.querySelectorAll('button')).find(
      item => item.textContent === 'save',
    )!
    expect(save.disabled).toBe(false)
    act(() => save.click())
    await settle(2)

    expect(api.updateFolder).toHaveBeenCalledWith('project-1', 'folder-1', {
      name: 'Renamed folder',
    })
    expect(refreshFileTree).toHaveBeenCalledTimes(1)
    expect(document.querySelector('[data-dialog]')).toBeNull()
  })

  test('submits on Enter and ignores blank names', async () => {
    const api = spyApi()
    await mount()

    clickLabel('renameFolder', 0)
    typeRename('   ')
    pressEnterOnRename()
    await settle(1)
    expect(api.updateFolder).not.toHaveBeenCalled()
    expect(
      Array.from(document.querySelectorAll('button')).find(item => item.textContent === 'save')!
        .disabled,
    ).toBe(true)

    typeRename('  Trimmed  ')
    pressEnterOnRename()
    await settle(2)
    expect(api.updateFolder).toHaveBeenCalledWith('project-1', 'folder-1', {
      name: 'Trimmed',
    })
  })

  test('cancels rename without touching the API', async () => {
    const api = spyApi()
    await mount()

    clickLabel('renameFolder', 0)
    const cancel = Array.from(document.querySelectorAll('button')).find(
      item => item.textContent === 'cancel',
    )!
    act(() => cancel.click())
    expect(document.querySelector('[data-dialog]')).toBeNull()

    clickLabel('renameFolder', 0)
    act(() => document.querySelector<HTMLButtonElement>('[data-dialog-close]')!.click())
    expect(document.querySelector('[data-dialog]')).toBeNull()
    expect(api.updateFolder).not.toHaveBeenCalled()
  })
})

describe('ProjectTree deletion', () => {
  test('deletes a non-empty folder recursively and clears the selection', async () => {
    const api = spyApi()
    workspace.selectedFolderId = 'folder-1'
    await mount()

    clickLabel('deleteFolder', 0)
    expect(confirmDescription()).toBe('deleteFolderConfirm')
    await confirm()

    expect(api.deleteFolder).toHaveBeenCalledWith('project-1', 'folder-1', true)
    expect(setSelectedFolderId).toHaveBeenCalledWith(null)
    expect(refreshFileTree).toHaveBeenCalledTimes(1)
  })

  test('deletes an empty folder without resetting an unrelated selection', async () => {
    const api = spyApi()
    workspace.selectedFolderId = 'folder-1'
    await mount()

    clickLabel('deleteFolder', 1)
    await confirm()

    expect(api.deleteFolder).toHaveBeenCalledWith('project-1', 'folder-2', false)
    expect(setSelectedFolderId).not.toHaveBeenCalled()
  })

  test('deletes the active document and returns to the project root', async () => {
    const api = spyApi()
    params = { projectId: 'project-1', documentId: 'doc-root' }
    await mount()

    const row = liContaining('untitled')
    act(() => row.querySelector<HTMLButtonElement>('[aria-label="deleteDocument"]')!.click())
    expect(confirmDescription()).toBe('deleteDocumentConfirm')
    await confirm()

    expect(api.deleteDocument).toHaveBeenCalledWith('project-1', 'doc-root')
    expect(refreshFileTree).toHaveBeenCalledTimes(1)
    expect(router.push).toHaveBeenCalledWith('/colsland/projects/project-1')
  })

  test('deletes an inactive document without navigating', async () => {
    const api = spyApi()
    await mount()

    const row = liContaining('Folder doc')
    act(() => row.querySelector<HTMLButtonElement>('[aria-label="deleteDocument"]')!.click())
    await confirm()

    expect(api.deleteDocument).toHaveBeenCalledWith('project-1', 'doc-folder')
    expect(router.push).not.toHaveBeenCalled()
  })

  test('warns when a used asset is deleted and returns to root for the active asset', async () => {
    const api = spyApi()
    api.getAssetUsage.mockResolvedValue({ document_count: 2, documents: [] })
    params = { projectId: 'project-1', assetId: 'asset-root' }
    await mount()

    const row = liContaining('diagram.png')
    act(() => row.querySelector<HTMLButtonElement>('[aria-label="deleteAsset"]')!.click())
    await settle(2)
    expect(api.getAssetUsage).toHaveBeenCalledWith('project-1', 'a-root')
    expect(confirmDescription()).toBe('deleteAssetUsedConfirm')
    await confirm()

    expect(api.deleteAsset).toHaveBeenCalledWith('project-1', 'asset-root')
    expect(router.push).toHaveBeenCalledWith('/colsland/projects/project-1')
  })

  test('falls back to a plain warning when usage lookup fails', async () => {
    const api = spyApi()
    api.getAssetUsage.mockRejectedValueOnce(new Error('unavailable'))
    await mount()

    const row = liContaining('notes.txt')
    act(() => row.querySelector<HTMLButtonElement>('[aria-label="deleteAsset"]')!.click())
    await settle(2)
    expect(confirmDescription()).toBe('deleteAssetConfirm')
    await confirm()

    expect(api.deleteAsset).toHaveBeenCalledWith('project-1', 'asset-folder')
    expect(router.push).not.toHaveBeenCalled()
  })
})

describe('ProjectTree trash', () => {
  function openTrash() {
    clickLabel('trashTitle')
  }

  test('shows a loading state and an empty message', async () => {
    const api = spyApi()
    const { promise, resolve } = Promise.withResolvers<TrashData>()
    api.getTrash.mockReturnValue(promise as Promise<never>)
    await mount()

    openTrash()
    expect(document.body.textContent).toContain('trashLoading')
    await act(async () => {
      resolve(trashData({ folders: [], documents: [], assets: [] }))
      await promise
    })
    await settle(2)
    expect(document.body.textContent).toContain('trashEmpty')
  })

  test('renders every trash section with counts', async () => {
    spyApi()
    await mount()
    openTrash()
    await settle(2)

    expect(document.body.textContent).toContain('trashFolders')
    expect(document.body.textContent).toContain('trashDocuments')
    expect(document.body.textContent).toContain('trashAssets')
    expect(document.body.textContent).toContain('Old / folder')
    expect(document.body.textContent).toContain('Trashed doc')
    expect(document.body.textContent).toContain('trashed.png')
    expect(document.body.textContent).toContain('trashFolderSummary')
  })

  test('restores folders, documents, and assets and refreshes the tree', async () => {
    const api = spyApi()
    await mount()
    openTrash()
    await settle(2)

    clickLabel('restoreFolder')
    await settle(2)
    expect(api.restoreFolder).toHaveBeenCalledWith('project-1', 'trash-folder')
    expect(document.body.textContent).not.toContain('Old / folder')

    clickLabel('restoreDocument')
    await settle(2)
    expect(api.restoreDocument).toHaveBeenCalledWith('project-1', 'trash-doc')
    expect(document.body.textContent).not.toContain('Trashed doc')

    clickLabel('restoreAsset')
    await settle(2)
    expect(api.restoreAsset).toHaveBeenCalledWith('project-1', 'trash-asset')
    expect(document.body.textContent).not.toContain('trashed.png')
    expect(refreshFileTree).toHaveBeenCalledTimes(3)
  })

  test('permanently deletes a trashed folder and refreshes', async () => {
    const api = spyApi()
    await mount()
    openTrash()
    await settle(2)

    clickLabel('permanentDelete', 0)
    expect(confirmDescription()).toBe('permanentDeleteFolderConfirm')
    await confirm()

    expect(api.purgeTrashFolder).toHaveBeenCalledWith('project-1', 'trash-folder')
    expect(document.body.textContent).not.toContain('Old / folder')
    expect(refreshFileTree).toHaveBeenCalledTimes(1)
  })

  test('permanently deletes a trashed document without a tree refresh', async () => {
    const api = spyApi()
    await mount()
    openTrash()
    await settle(2)

    clickLabel('permanentDelete', 0)
    await confirm()
    // The folder entry was removed, so the document is now the first entry.
    clickLabel('permanentDelete', 0)
    await confirm()

    expect(api.purgeTrashDocument).toHaveBeenCalledWith('project-1', 'trash-doc')
    expect(document.body.textContent).not.toContain('Trashed doc')
    expect(refreshFileTree).toHaveBeenCalledTimes(1)
  })

  test('permanently deletes a trashed asset and refreshes', async () => {
    const api = spyApi()
    await mount()
    openTrash()
    await settle(2)

    clickLabel('permanentDelete', 0)
    await confirm()
    clickLabel('permanentDelete', 0)
    await confirm()
    clickLabel('permanentDelete', 0)
    await confirm()

    expect(api.purgeTrashAsset).toHaveBeenCalledWith('project-1', 'trash-asset')
    expect(document.body.textContent).not.toContain('trashed.png')
    expect(refreshFileTree).toHaveBeenCalledTimes(2)
  })
})

describe('ProjectTree drag and drop', () => {
  test('moves a folder to the root and clears drag state', async () => {
    const api = spyApi()
    await mount()

    const dataTransfer = dragStart(folderRow(0))
    expect(dataTransfer.setData).toHaveBeenCalledWith('text/colsland-folder', 'folder-1')
    expect(window.__colslandDraggedFolder).toBe('folder-1')
    await drop(sidebarContent())

    expect(api.updateFolder).toHaveBeenCalledWith('project-1', 'folder-1', {
      parent_id: null,
    })
    expect(refreshFileTree).toHaveBeenCalledTimes(1)
    expect(window.__colslandDraggedFolder).toBeUndefined()
  })

  test('ignores dropping a folder onto itself and moves it into another folder', async () => {
    const api = spyApi()
    await mount()

    dragStart(folderRow(0))
    await drop(folderRow(0))
    expect(api.updateFolder).not.toHaveBeenCalled()

    dragStart(folderRow(0))
    await drop(folderRow(1))
    expect(api.updateFolder).toHaveBeenCalledWith('project-1', 'folder-1', {
      parent_id: 'folder-2',
    })
  })

  test('moves dragged documents and assets to a folder', async () => {
    const api = spyApi()
    await mount()

    dragStart(liContaining('diagram.png'))
    expect(window.__colslandDraggedAsset).toBe('asset-root')
    await drop(folderRow(0))
    expect(api.moveAsset).toHaveBeenCalledWith('project-1', 'asset-root', 'folder-1')

    dragStart(liContaining('Folder doc'))
    expect(window.__colslandDraggedDocument).toBe('doc-folder')
    await drop(sidebarContent())
    expect(api.moveDocument).toHaveBeenCalledWith('project-1', 'doc-folder', null)
  })

  test('ignores drops without a dragged item', async () => {
    const api = spyApi()
    await mount()

    await drop(sidebarContent())
    expect(api.updateFolder).not.toHaveBeenCalled()
    expect(api.moveDocument).not.toHaveBeenCalled()
    expect(api.moveAsset).not.toHaveBeenCalled()

    act(() => {
      folderRow(0).dispatchEvent(
        new window.Event('dragover', { bubbles: true, cancelable: true }),
      )
      sidebarContent().dispatchEvent(
        new window.Event('dragover', { bubbles: true, cancelable: true }),
      )
    })
    act(() => document.querySelector<HTMLButtonElement>('[data-confirm-probe]')!.click())
    await settle(1)
  })

  test('ignores drops for read-only visitors', async () => {
    const api = spyApi()
    workspace.canEdit = false
    await mount()

    window.__colslandDraggedDocument = 'doc-root'
    await drop(sidebarContent())
    expect(api.moveDocument).not.toHaveBeenCalled()
    expect(window.__colslandDraggedDocument).toBe('doc-root')
  })

  test('swallows move failures and preserves the tree', async () => {
    const api = spyApi()
    api.updateFolder.mockRejectedValueOnce(new Error('conflict'))
    await mount()

    dragStart(folderRow(0))
    await drop(sidebarContent())

    expect(api.updateFolder).toHaveBeenCalledTimes(1)
    expect(refreshFileTree).not.toHaveBeenCalled()
  })
})

describe('ProjectTree create dialogs', () => {
  test('creates a folder, selects it, and refreshes', async () => {
    spyApi()
    await mount()

    clickLabel('newFolder')
    const create = document.querySelector<HTMLButtonElement>('[data-create-folder]')!
    act(() => create.click())
    await settle(2)

    expect(setSelectedFolderId).toHaveBeenCalledWith('new-folder')
    expect(refreshFileTree).toHaveBeenCalledTimes(1)
  })

  test('creates a document and opens it', async () => {
    spyApi()
    await mount()

    clickLabel('newDocument')
    const create = document.querySelector<HTMLButtonElement>('[data-create-document]')!
    act(() => create.click())
    await settle(2)

    expect(refreshFileTree).toHaveBeenCalledTimes(1)
    expect(router.push).toHaveBeenCalledWith(
      '/colsland/projects/project-1/documents/new-document',
    )
  })

  test('opens the upload dialog and refreshes after uploads', async () => {
    spyApi()
    await mount()

    clickLabel('uploadAsset')
    expect(document.querySelector('[data-upload-dialog]')).not.toBeNull()
    act(() => document.querySelector<HTMLButtonElement>('[data-upload-dialog]')!.click())
    await settle(2)
    expect(refreshFileTree).toHaveBeenCalledTimes(1)
  })
})
