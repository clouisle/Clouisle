import { afterEach, describe, expect, mock, test } from 'bun:test'
import React from 'react'
import { act, create } from '@/test-utils/rtl-renderer'
import type { ReactTestRenderer } from '../../../../../../test-utils/rtl-renderer'
import type { FileTree, ProjectDetail } from '../../../../../../lib/api'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

let params: Record<string, string | string[]> = {}
const push = mock(() => {})
let workspace: {
  projectId: string
  project: ProjectDetail | null
  fileTree: FileTree | null
  loading: boolean
}

mock.module('@/lib/navigation', () => ({
  useParams: () => params,
  useRouter: () => ({ push }),
}))
mock.module('@/lib/i18n', () => ({
  useTranslations: () => (key: string) => key,
}))
mock.module('@/app/colsland/_components/workspace-context', () => ({
  useWorkspace: () => workspace,
}))

// Static import cannot work: Bun's mock.module registrations above must run first.
const { default: ProjectFolderPage } = await import('./page')

function asset(id: string, name: string, size: number) {
  return {
    id,
    asset_id: `shared-${id}`,
    folder_id: 'folder-1',
    url: `/api/assets/${id}`,
    original_name: name,
    content_type: 'application/octet-stream',
    size,
    added_by: null,
    created_at: '2026-01-01T00:00:00Z',
  }
}

function doc(id: string, title: string) {
  return {
    id,
    project_id: 'project-1',
    folder_id: 'folder-1',
    title,
    revision: 1,
    created_by: null,
    updated_by: null,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-02T00:00:00Z',
  }
}

function tree(): FileTree {
  return {
    folders: [{
      id: 'folder-1',
      name: 'Specs',
      parent_id: null,
      asset_count: 3,
      document_count: 2,
      documents: [doc('doc-1', 'Overview'), doc('doc-2', '')],
      assets: [
        asset('asset-b', 'small.bin', 512),
        asset('asset-kb', 'medium.bin', 2048),
        asset('asset-mb', 'large.bin', 3 * 1024 * 1024),
      ],
      children: [{
        id: 'folder-2',
        name: 'Nested',
        parent_id: 'folder-1',
        asset_count: 0,
        document_count: 1,
        documents: [],
        assets: [],
        children: [],
      }],
    }],
    root: { assets: [], documents: [] },
    total_assets: 3,
    total_documents: 3,
  }
}

const project = {
  id: 'project-1',
  team: { id: 'team-1', name: 'Platform' },
  name: 'Launch plan',
  description: null,
  icon: null,
  my_role: 'owner',
  member_count: 1,
  agent_count: 0,
  document_count: 3,
  asset_count: 3,
  created_by: null,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
  can_manage_trash: false,
  members: [],
  agents: [],
} as ProjectDetail

let renderer: ReactTestRenderer | undefined

function renderPage() {
  act(() => {
    renderer = create(React.createElement(ProjectFolderPage))
  })
}

function buttonByText(text: string) {
  return Array.from(document.querySelectorAll('button')).find(
    (button) => button.textContent?.includes(text),
  )
}

afterEach(() => {
  if (renderer) act(() => renderer!.unmount())
  renderer = undefined
  params = {}
  push.mockClear()
  workspace = {
    projectId: 'project-1',
    project,
    fileTree: tree(),
    loading: false,
  }
})

describe('ProjectFolderPage', () => {
  test('shows a skeleton while the workspace loads', () => {
    params = { folderId: 'folder-1' }
    workspace = { projectId: 'project-1', project: null, fileTree: null, loading: true }
    renderPage()

    expect(document.querySelector('.animate-pulse')).not.toBeNull()
  })

  test('reports a missing folder', () => {
    params = { folderId: 'missing' }
    renderPage()

    expect(document.body.textContent).toContain('folderNotFound')
  })

  test('renders breadcrumbs, summary and folder contents', () => {
    params = { folderId: 'folder-2' }
    renderPage()

    expect(document.body.textContent).toContain('Launch plan')
    expect(document.body.textContent).toContain('Nested')
    expect(document.querySelector('h1')?.textContent).toBe('Nested')
    expect(document.body.textContent).toContain('folderEmpty')
  })

  test('lists subfolders, documents and assets with sizes and navigation', () => {
    params = { folderId: 'folder-1' }
    renderPage()

    expect(document.body.textContent).toContain('subfolders')
    expect(document.body.textContent).toContain('documentsLabel')
    expect(document.body.textContent).toContain('filesCountLabel')
    expect(document.body.textContent).toContain('small.bin')
    expect(document.body.textContent).toContain('512 B')
    expect(document.body.textContent).toContain('2.0 KB')
    expect(document.body.textContent).toContain('3.0 MB')
    expect(document.body.textContent).toContain('Overview')
    expect(document.body.textContent).toContain('untitled')

    buttonByText('Nested')!.click()
    expect(push).toHaveBeenCalledWith('/colsland/projects/project-1/folders/folder-2')

    buttonByText('Overview')!.click()
    expect(push).toHaveBeenCalledWith('/colsland/projects/project-1/documents/doc-1')

    buttonByText('small.bin')!.click()
    expect(push).toHaveBeenCalledWith('/colsland/projects/project-1/files/asset-b')
  })

  test('navigates to the parent folder from the breadcrumb', () => {
    params = { folderId: 'folder-2' }
    renderPage()

    buttonByText('Specs')!.click()
    expect(push).toHaveBeenCalledWith('/colsland/projects/project-1/folders/folder-1')
  })

  test('treats a folder with only nested children as non-empty', () => {
    params = { folderId: 'folder-1' }
    renderPage()

    expect(document.body.textContent).not.toContain('folderEmpty')
  })

  test('falls back to an empty lookup id for non-string route params', () => {
    params = { folderId: ['x'] }
    renderPage()

    expect(document.body.textContent).toContain('folderNotFound')
  })
})
