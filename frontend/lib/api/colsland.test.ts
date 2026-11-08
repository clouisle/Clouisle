import { afterEach, describe, expect, it, mock, spyOn } from 'bun:test'

import { api } from './client'
import { colslandApi } from './colsland'

afterEach(() => {
  mock.restore()
})

describe('colslandApi requests', () => {
  it('uses the colsland namespace for project CRUD', async () => {
    const get = spyOn(api, 'get').mockResolvedValue({ items: [], total: 0, page: 1, page_size: 20 })
    const post = spyOn(api, 'post').mockResolvedValue({})
    const patch = spyOn(api, 'patch').mockResolvedValue({})
    const remove = spyOn(api, 'delete').mockResolvedValue({})

    await colslandApi.listProjects({ team_id: 'team-1', page: 2 })
    await colslandApi.createProject({ team_id: 'team-1', name: 'Launch' })
    await colslandApi.updateProject('project-1', { name: 'Renamed' })
    await colslandApi.deleteProject('project-1', 'Renamed')

    expect(get).toHaveBeenCalledWith('/colsland/projects', {
      params: { team_id: 'team-1', page: 2 },
    })
    expect(post).toHaveBeenCalledWith('/colsland/projects', {
      team_id: 'team-1',
      name: 'Launch',
    })
    expect(patch).toHaveBeenCalledWith('/colsland/projects/project-1', { name: 'Renamed' })
    expect(remove).toHaveBeenCalledWith('/colsland/projects/project-1', { confirm_name: 'Renamed' })
  })

  it('uploads assets as multipart form data into the selected folder', async () => {
    const post = spyOn(api, 'post').mockResolvedValue({})
    const file = new File(['content'], 'brief.pdf', { type: 'application/pdf' })

    await colslandApi.uploadAsset('project-1', file, 'folder-1')

    expect(post).toHaveBeenCalledWith(
      '/colsland/projects/project-1/assets',
      expect.any(FormData),
      { headers: { 'Content-Type': 'multipart/form-data' } },
    )
    const formData = post.mock.calls[0]?.[1] as FormData
    expect(formData.get('folder_id')).toBe('folder-1')
    expect((formData.get('file') as File).name).toBe('brief.pdf')
  })

  it('saves documents with the expected revision and restores trashed documents', async () => {
    const put = spyOn(api, 'put').mockResolvedValue({})
    const post = spyOn(api, 'post').mockResolvedValue({})
    const content = [{ type: 'paragraph', content: [] }]

    await colslandApi.saveDocument('project-1', 'document-1', {
      title: 'Draft',
      content,
      revision: 4,
    })
    await colslandApi.restoreDocument('project-1', 'document-1')

    expect(put).toHaveBeenCalledWith(
      '/colsland/projects/project-1/documents/document-1',
      { title: 'Draft', content, revision: 4 },
      { silent: true },
    )
    expect(post).toHaveBeenCalledWith(
      '/colsland/projects/project-1/documents/document-1/restore',
    )
  })

  it('loads the unified file tree and moves documents between folders', async () => {
    const get = spyOn(api, 'get').mockResolvedValue({
      folders: [],
      root: { assets: [], documents: [] },
      total_assets: 0,
      total_documents: 0,
    })
    const post = spyOn(api, 'post').mockResolvedValue({})
    const patch = spyOn(api, 'patch').mockResolvedValue({})

    await colslandApi.getFileTree('project-1')
    await colslandApi.createDocument('project-1', { folder_id: 'folder-1' })
    await colslandApi.moveDocument('project-1', 'document-1', null)

    expect(get).toHaveBeenCalledWith('/colsland/projects/project-1/file-tree')
    expect(post).toHaveBeenCalledWith('/colsland/projects/project-1/documents', {
      title: '',
      folder_id: 'folder-1',
    })
    expect(patch).toHaveBeenCalledWith(
      '/colsland/projects/project-1/documents/document-1/move',
      { folder_id: null },
    )
  })

  it('permanently deletes trashed folders, documents and assets', async () => {
    const remove = spyOn(api, 'delete').mockResolvedValue({})

    await colslandApi.purgeTrashFolder('project-1', 'folder-1')
    await colslandApi.purgeTrashDocument('project-1', 'document-1')
    await colslandApi.purgeTrashAsset('project-1', 'asset-1')

    expect(remove).toHaveBeenCalledWith(
      '/colsland/projects/project-1/trash/folders/folder-1',
    )
    expect(remove).toHaveBeenCalledWith(
      '/colsland/projects/project-1/trash/documents/document-1',
    )
    expect(remove).toHaveBeenCalledWith(
      '/colsland/projects/project-1/trash/assets/asset-1',
    )
  })

  it('loads and restores trashed folders and assets', async () => {
    const get = spyOn(api, 'get').mockResolvedValue({ folders: [], assets: [], documents: [] })
    const post = spyOn(api, 'post').mockResolvedValue({})

    await colslandApi.getTrash('project-1')
    await colslandApi.restoreFolder('project-1', 'folder-1')
    await colslandApi.restoreAsset('project-1', 'asset-1')

    expect(get).toHaveBeenCalledWith('/colsland/projects/project-1/trash')
    expect(post).toHaveBeenCalledWith(
      '/colsland/projects/project-1/folders/folder-1/restore',
    )
    expect(post).toHaveBeenCalledWith(
      '/colsland/projects/project-1/assets/asset-1/restore',
    )
  })

  it('moves folders and assets through their project-scoped routes', async () => {
    const patch = spyOn(api, 'patch').mockResolvedValue({})
    const remove = spyOn(api, 'delete').mockResolvedValue({})

    await colslandApi.updateFolder('project-1', 'folder-1', { parent_id: null })
    await colslandApi.moveAsset('project-1', 'asset-1', 'folder-2')
    await colslandApi.deleteFolder('project-1', 'folder-2', true)

    expect(patch).toHaveBeenCalledWith(
      '/colsland/projects/project-1/folders/folder-1',
      { parent_id: null },
    )
    expect(patch).toHaveBeenCalledWith(
      '/colsland/projects/project-1/assets/asset-1',
      { folder_id: 'folder-2' },
    )
    expect(remove).toHaveBeenCalledWith(
      '/colsland/projects/project-1/folders/folder-2',
      undefined,
      { params: { recursive: true } },
    )
  })
})
