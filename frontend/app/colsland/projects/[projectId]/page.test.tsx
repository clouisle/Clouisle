import { afterEach, beforeEach, describe, expect, mock, spyOn, test } from 'bun:test'
import React from 'react'
import { act, create } from '@/test-utils/rtl-renderer'
import type { ReactTestRenderer } from '../../../../test-utils/rtl-renderer'
import type { FileTree, ProjectDetail } from '../../../../lib/api'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

const replace = mock(() => {})
const router = {
  back: mock(() => {}),
  forward: mock(() => {}),
  refresh: mock(() => {}),
  push: mock(() => {}),
  replace,
  prefetch: mock(() => Promise.resolve()),
}

mock.module('@/lib/navigation', () => ({ useRouter: () => router }))
mock.module('@/lib/i18n', () => ({
  useTranslations: () => (key: string) => `label:${key}`,
}))

interface WorkspaceValue {
  projectId: string
  project: ProjectDetail | null
  fileTree: FileTree | null
  loading: boolean
  canEdit: boolean
  refreshFileTree: () => Promise<void>
}

let workspace: WorkspaceValue

mock.module('@/app/colsland/_components/workspace-context', () => ({
  useWorkspace: () => workspace,
}))

// Static import cannot work: Bun's mock.module registrations above must run first.
const { default: ProjectIndexPage } = await import('./page')
const { colslandApi } = await import('@/lib/api')

function project(overrides: Partial<ProjectDetail> = {}): ProjectDetail {
  return {
    id: 'project-1',
    team: { id: 'team-1', name: 'Platform' },
    name: 'Launch plan',
    description: null,
    icon: null,
    my_role: 'owner',
    member_count: 1,
    agent_count: 0,
    document_count: 0,
    asset_count: 0,
    created_by: null,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    can_manage_trash: false,
    members: [],
    agents: [],
    ...overrides,
  }
}

function summaryDoc(id: string, updatedAt: string, title = 'Document') {
  return {
    id,
    project_id: 'project-1',
    folder_id: null,
    title,
    revision: 1,
    created_by: null,
    updated_by: null,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: updatedAt,
  }
}

function fileTree(overrides: Partial<FileTree> = {}): FileTree {
  return {
    folders: [],
    root: { assets: [], documents: [] },
    total_assets: 0,
    total_documents: 0,
    ...overrides,
  }
}

function setWorkspace(overrides: Partial<WorkspaceValue>) {
  workspace = {
    projectId: 'project-1',
    project: project(),
    fileTree: fileTree(),
    loading: false,
    canEdit: true,
    refreshFileTree: mock(async () => {}),
    ...overrides,
  }
}

let renderer: ReactTestRenderer | undefined

function renderPage() {
  act(() => {
    renderer = create(React.createElement(ProjectIndexPage))
  })
}

afterEach(() => {
  if (renderer) act(() => renderer!.unmount())
  renderer = undefined
  replace.mockClear()
  mock.restore()
})

describe('ProjectIndexPage', () => {
  beforeEach(() => {
    setWorkspace({})
  })

  test('shows a skeleton while the workspace loads', async () => {
    setWorkspace({ loading: true, project: null, fileTree: null })
    renderPage()
    expect(document.querySelector('.animate-pulse')).not.toBeNull()
    expect(document.body.textContent).toContain('label:openingDocument')
  })

  test('renders nothing when the project is unavailable', async () => {
    setWorkspace({ project: null })
    renderPage()
    expect(renderer!.toJSON()).toBeNull()
  })

  test('redirects to the most recently updated document in the tree', async () => {
    setWorkspace({
      fileTree: fileTree({
        folders: [{
          id: 'folder-1',
          name: 'Folder',
          parent_id: null,
          asset_count: 0,
          document_count: 2,
          assets: [],
          children: [],
          documents: [
            summaryDoc('older', '2026-01-01T00:00:00Z'),
            summaryDoc('newest', '2026-03-01T00:00:00Z'),
          ],
        }],
        root: {
          assets: [],
          documents: [summaryDoc('middle', '2026-02-01T00:00:00Z')],
        },
      }),
    })
    renderPage()

    expect(replace).toHaveBeenCalledWith('/colsland/projects/project-1/documents/newest')
    expect(document.body.textContent).toContain('label:openingDocument')
  })

  test('shows an empty state without a create action for viewers', async () => {
    setWorkspace({ canEdit: false })
    renderPage()

    expect(document.body.textContent).toContain('label:noDocumentsTitle')
    expect(document.body.textContent).toContain('label:noDocumentsDescription')
    expect(document.querySelector('button')).toBeNull()
    expect(replace).not.toHaveBeenCalled()
  })

  test('creates the first document and opens it from the empty state', async () => {
    setWorkspace({})
    const createDocument = spyOn(colslandApi, 'createDocument').mockResolvedValue({
      ...summaryDoc('created-doc', '2026-04-01T00:00:00Z'),
      content: [],
      content_version: 1,
    })
    renderPage()

    const button = document.querySelector('button')
    expect(button).not.toBeNull()
    await act(async () => {
      button!.click()
      await Promise.resolve()
      await Promise.resolve()
    })

    expect(createDocument).toHaveBeenCalledWith('project-1', { folder_id: null })
    expect(workspace.refreshFileTree).toHaveBeenCalledTimes(1)
    expect(replace).toHaveBeenCalledWith('/colsland/projects/project-1/documents/created-doc')
  })
})
