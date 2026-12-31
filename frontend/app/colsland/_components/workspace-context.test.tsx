import { afterEach, beforeEach, expect, mock, spyOn, test } from 'bun:test'
import React from 'react'
import { act, create } from '@/test-utils/rtl-renderer'
import type { ReactTestRenderer } from '../../../test-utils/rtl-renderer'
import { colslandApi } from '@/lib/api'
import type { FileTree, ProjectDetail } from '../../../lib/api'
import { WorkspaceProvider, useWorkspace } from './workspace-context'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

function project(overrides: Partial<ProjectDetail> = {}): ProjectDetail {
  return {
    id: 'project-1',
    team: { id: 'team-1', name: 'Design' },
    name: 'Launch',
    description: null,
    my_role: 'owner',
    member_count: 1,
    agent_count: 0,
    document_count: 0,
    asset_count: 0,
    can_manage_trash: true,
    members: [],
    agents: [],
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  }
}

function tree(name = 'Root'): FileTree {
  return {
    folders: [],
    root: { assets: [], documents: [] },
    total_assets: name.length,
    total_documents: 0,
  }
}

interface WorkspaceState {
  projectId: string
  project: ProjectDetail | null
  loading: boolean
  error: boolean
  canEdit: boolean
  canManage: boolean
  canManageTrash: boolean
  fileTree: FileTree | null
  selectedFolderId: string | null
  setSelectedFolderId: (folderId: string | null) => void
  refreshProject: () => Promise<void>
  refreshFileTree: () => Promise<void>
}

let latest: WorkspaceState | undefined
let projectId = 'project-1'
let setProjectId: ((id: string) => void) | undefined

function Probe() {
  const value = useWorkspace()
  React.useEffect(() => {
    latest = value
  })
  return null
}

function Harness({ initialProjectId }: { initialProjectId: string }) {
  const [id, setId] = React.useState(initialProjectId)
  React.useEffect(() => {
    setProjectId = setId
  }, [])
  return (
    <WorkspaceProvider projectId={id}>
      <Probe />
    </WorkspaceProvider>
  )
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

let renderer: ReactTestRenderer | undefined

async function mount() {
  await act(async () => {
    renderer = create(<Harness initialProjectId={projectId} />)
  })
  await settle()
}

beforeEach(() => {
  latest = undefined
  projectId = 'project-1'
  setProjectId = undefined
})

afterEach(() => {
  if (renderer) act(() => renderer!.unmount())
  renderer = undefined
  mock.restore()
  setProjectId = undefined
})

test('loads the project and file tree, then derives role permissions and folder state', async () => {
  const getProject = spyOn(colslandApi, 'getProject').mockResolvedValue(
    project(),
  )
  const getFileTree = spyOn(colslandApi, 'getFileTree').mockResolvedValue(
    tree('tree-one'),
  )

  await mount()

  expect(getProject).toHaveBeenCalledWith('project-1')
  expect(getFileTree).toHaveBeenCalledWith('project-1')
  expect(latest?.project?.name).toBe('Launch')
  expect(latest?.fileTree?.total_assets).toBe(8)
  expect(latest?.loading).toBe(false)
  expect(latest?.error).toBe(false)
  expect(latest?.canEdit).toBe(true)
  expect(latest?.canManage).toBe(true)
  expect(latest?.canManageTrash).toBe(true)
  expect(latest?.selectedFolderId).toBeNull()

  await act(async () => latest?.setSelectedFolderId('folder-2'))
  expect(latest?.selectedFolderId).toBe('folder-2')

  getProject.mockResolvedValue(project({ my_role: 'editor', can_manage_trash: false }))
  getFileTree.mockResolvedValue(tree('tree-two'))
  await act(async () => {
    await latest?.refreshProject()
    await latest?.refreshFileTree()
  })
  expect(latest?.project?.my_role).toBe('editor')
  expect(latest?.canEdit).toBe(true)
  expect(latest?.canManage).toBe(false)
  expect(latest?.canManageTrash).toBe(false)
  expect(latest?.fileTree?.total_assets).toBe(8)
})

test('viewer role keeps read-only permissions', async () => {
  spyOn(colslandApi, 'getProject').mockResolvedValue(
    project({ my_role: 'viewer', can_manage_trash: false }),
  )
  spyOn(colslandApi, 'getFileTree').mockResolvedValue(tree())

  await mount()

  expect(latest?.canEdit).toBe(false)
  expect(latest?.canManage).toBe(false)
  expect(latest?.canManageTrash).toBe(false)
})

test('surfaces project failures and clears the error after a successful refresh', async () => {
  const getProject = spyOn(colslandApi, 'getProject').mockRejectedValue(
    new Error('denied'),
  )
  const getFileTree = spyOn(colslandApi, 'getFileTree').mockRejectedValue(
    new Error('denied'),
  )

  await mount()

  expect(getFileTree).toHaveBeenCalledTimes(1)
  expect(latest?.project).toBeNull()
  expect(latest?.fileTree).toBeNull()
  expect(latest?.error).toBe(true)
  expect(latest?.loading).toBe(false)

  getProject.mockResolvedValue(project())
  await act(async () => {
    await latest?.refreshProject()
  })
  expect(latest?.error).toBe(false)
  expect(latest?.project?.name).toBe('Launch')

  getFileTree.mockResolvedValue(tree('recovered'))
  await act(async () => {
    await latest?.refreshFileTree()
  })
  expect(latest?.fileTree?.total_assets).toBe(9)
})

test('resets state and reloads when the project id changes', async () => {
  const getProject = spyOn(colslandApi, 'getProject').mockResolvedValue(
    project(),
  )
  const getFileTree = spyOn(colslandApi, 'getFileTree').mockResolvedValue(
    tree(),
  )

  await mount()
  await act(async () => latest?.setSelectedFolderId('folder-1'))
  expect(latest?.selectedFolderId).toBe('folder-1')

  getProject.mockResolvedValue(project({ id: 'project-2', name: 'Second' }))
  getFileTree.mockResolvedValue(tree('second'))
  await act(async () => {
    setProjectId?.('project-2')
  })
  await settle()

  expect(getProject).toHaveBeenLastCalledWith('project-2')
  expect(getFileTree).toHaveBeenLastCalledWith('project-2')
  expect(latest?.projectId).toBe('project-2')
  expect(latest?.project?.name).toBe('Second')
  expect(latest?.selectedFolderId).toBeNull()
  expect(latest?.loading).toBe(false)
})

test('useWorkspace requires a provider', () => {
  function Outside() {
    useWorkspace()
    return null
  }

  expect(() => create(<Outside />)).toThrow(
    'useWorkspace must be used within WorkspaceProvider',
  )
})
