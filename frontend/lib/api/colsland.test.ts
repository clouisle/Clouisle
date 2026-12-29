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

  it('loads the current user colsland bot', async () => {
    const get = spyOn(api, 'get').mockResolvedValue({
      id: 'bot-1',
      agent_id: 'agent-1',
      name: 'Colsland Bot',
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
    })

    const result = await colslandApi.getBot()

    expect(get).toHaveBeenCalledWith('/colsland/bot')
    expect(result.agent_id).toBe('agent-1')
  })

  it('updates the current user colsland bot customization', async () => {
    const patch = spyOn(api, 'patch').mockResolvedValue({
      id: 'bot-1',
      agent_id: 'agent-1',
      name: 'Shiying',
      system_prompt: 'Be concise',
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-02T00:00:00Z',
    })

    const result = await colslandApi.updateBot({
      name: 'Shiying',
      system_prompt: 'Be concise',
    })

    expect(patch).toHaveBeenCalledWith('/colsland/bot', {
      name: 'Shiying',
      system_prompt: 'Be concise',
    })
    expect(result.name).toBe('Shiying')
  })

  it('manages colsland bot background activities', async () => {
    const get = spyOn(api, 'get').mockResolvedValue({ items: [], active_count: 0 })
    const post = spyOn(api, 'post').mockResolvedValue({ id: 'act-1', status: 'cancelled' })

    await colslandApi.listActivities('conv-1', 20)
    await colslandApi.getActivity('act-1')
    await colslandApi.cancelActivity('act-1')
    await colslandApi.steerActivity('act-1', 'Focus on Q3')

    expect(get).toHaveBeenCalledWith('/colsland/bot/activities', {
      params: { conversation_id: 'conv-1', limit: 20 },
    })
    expect(get).toHaveBeenCalledWith('/colsland/bot/activities/act-1')
    expect(post).toHaveBeenCalledWith('/colsland/bot/activities/act-1/cancel')
    expect(post).toHaveBeenCalledWith('/colsland/bot/activities/act-1/steer', {
      instruction: 'Focus on Q3',
    })
  })

  it('uploads assets as multipart form data into the selected folder', async () => {
    const post = spyOn(api, 'post').mockResolvedValue({})
    const file = new File(['content'], 'brief.pdf', { type: 'application/pdf' })

    await colslandApi.uploadAsset('project-1', file, 'folder-1')

    expect(post).toHaveBeenCalledWith('/colsland/projects/project-1/assets', expect.any(FormData), {
      headers: { 'Content-Type': 'multipart/form-data' },
    })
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
    expect(post).toHaveBeenCalledWith('/colsland/projects/project-1/documents/document-1/restore')
  })

  it('requests a collaboration ticket with the math schema capability', async () => {
    const post = spyOn(api, 'post').mockResolvedValue({
      ticket: 'ticket-1',
      room: 'document-1',
      can_edit: true,
      bootstrap_required: false,
      expires_in: 120,
    })

    await colslandApi.createDocumentTicket('project-1', 'document-1', {
      mention_schema: true,
      agent_task_schema: true,
      math_schema: true,
    })

    expect(post).toHaveBeenCalledWith(
      '/colsland/projects/project-1/documents/document-1/collab-ticket',
      { mention_schema: true, agent_task_schema: true, math_schema: true },
      { silent: true },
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
    expect(patch).toHaveBeenCalledWith('/colsland/projects/project-1/documents/document-1/move', {
      folder_id: null,
    })
  })

  it('permanently deletes trashed folders, documents and assets', async () => {
    const remove = spyOn(api, 'delete').mockResolvedValue({})

    await colslandApi.purgeTrashFolder('project-1', 'folder-1')
    await colslandApi.purgeTrashDocument('project-1', 'document-1')
    await colslandApi.purgeTrashAsset('project-1', 'asset-1')

    expect(remove).toHaveBeenCalledWith('/colsland/projects/project-1/trash/folders/folder-1')
    expect(remove).toHaveBeenCalledWith('/colsland/projects/project-1/trash/documents/document-1')
    expect(remove).toHaveBeenCalledWith('/colsland/projects/project-1/trash/assets/asset-1')
  })

  it('loads and restores trashed folders and assets', async () => {
    const get = spyOn(api, 'get').mockResolvedValue({ folders: [], assets: [], documents: [] })
    const post = spyOn(api, 'post').mockResolvedValue({})

    await colslandApi.getTrash('project-1')
    await colslandApi.restoreFolder('project-1', 'folder-1')
    await colslandApi.restoreAsset('project-1', 'asset-1')

    expect(get).toHaveBeenCalledWith('/colsland/projects/project-1/trash')
    expect(post).toHaveBeenCalledWith('/colsland/projects/project-1/folders/folder-1/restore')
    expect(post).toHaveBeenCalledWith('/colsland/projects/project-1/assets/asset-1/restore')
  })

  it('pages user edit sessions with a pinned snapshot', async () => {
    const get = spyOn(api, 'get').mockResolvedValue({
      items: [],
      has_more: false,
      next_before_id: null,
      total_sessions: 0,
      through_update_id: 0,
      latest_update_id: 0,
    })

    await colslandApi.listDocumentHistorySessions('project-1', 'document-1', {
      before_id: 42,
      through_update_id: 99,
      limit: 30,
    })
    await colslandApi.listDocumentHistorySessions('project-1', 'document-1')

    expect(get).toHaveBeenNthCalledWith(
      1,
      '/colsland/projects/project-1/documents/document-1/history/sessions',
      {
        params: { before_id: 42, through_update_id: 99, limit: 30 },
        silent: true,
      },
    )
    expect(get).toHaveBeenNthCalledWith(
      2,
      '/colsland/projects/project-1/documents/document-1/history/sessions',
      { params: {}, silent: true },
    )
  })

  it('ends a user edit session with an authenticated keepalive request', async () => {
    spyOn(api, 'getBaseUrl').mockReturnValue('http://api.test/api/v1')
    spyOn(api, 'getAuthHeaders').mockReturnValue({ Authorization: 'Bearer token' })
    const body = {
      data: { group_id: 'group-1', ended_at: '2026-01-02T10:00:00Z', ended_update_id: 42 },
    }
    const fetchSpy = mock(
      async () =>
        new Response(JSON.stringify(body), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
    )
    const originalFetch = globalThis.fetch
    globalThis.fetch = fetchSpy as unknown as typeof fetch
    try {
      const result = await colslandApi.endDocumentEditSession('project-1', 'document-1', 'group-1')

      expect(fetchSpy).toHaveBeenCalledWith(
        'http://api.test/api/v1/colsland/projects/project-1/documents/document-1/history/sessions/group-1/end',
        {
          method: 'POST',
          keepalive: true,
          headers: { Authorization: 'Bearer token' },
        },
      )
      expect(result).toEqual(body.data)
    } finally {
      globalThis.fetch = originalFetch
    }
  })

  it('never throws when a session end cannot be sent', async () => {
    spyOn(api, 'getBaseUrl').mockReturnValue('http://api.test/api/v1')
    const auth = spyOn(api, 'getAuthHeaders').mockReturnValue({})
    const fetchSpy = mock(async () => new Response('', { status: 200 }))
    const originalFetch = globalThis.fetch
    globalThis.fetch = fetchSpy as unknown as typeof fetch
    try {
      expect(
        await colslandApi.endDocumentEditSession('project-1', 'document-1', 'group-1'),
      ).toBeNull()
      expect(fetchSpy).not.toHaveBeenCalled()

      auth.mockReturnValue({ Authorization: 'Bearer token' })
      fetchSpy.mockImplementation(async () => new Response('', { status: 404 }))
      expect(
        await colslandApi.endDocumentEditSession('project-1', 'document-1', 'group-1'),
      ).toBeNull()

      fetchSpy.mockImplementation(async () => {
        throw new Error('offline')
      })
      expect(
        await colslandApi.endDocumentEditSession('project-1', 'document-1', 'group-1'),
      ).toBeNull()
    } finally {
      globalThis.fetch = originalFetch
    }
  })

  it('moves folders and assets through their project-scoped routes', async () => {
    const patch = spyOn(api, 'patch').mockResolvedValue({})
    const remove = spyOn(api, 'delete').mockResolvedValue({})

    await colslandApi.updateFolder('project-1', 'folder-1', { parent_id: null })
    await colslandApi.moveAsset('project-1', 'asset-1', 'folder-2')
    await colslandApi.deleteFolder('project-1', 'folder-2', true)

    expect(patch).toHaveBeenCalledWith('/colsland/projects/project-1/folders/folder-1', {
      parent_id: null,
    })
    expect(patch).toHaveBeenCalledWith('/colsland/projects/project-1/assets/asset-1', {
      folder_id: 'folder-2',
    })
    expect(remove).toHaveBeenCalledWith(
      '/colsland/projects/project-1/folders/folder-2',
      undefined,
      { params: { recursive: true } },
    )
  })

  it('covers remaining project, member, agent, folder, asset, and document endpoints', async () => {
    const get = spyOn(api, 'get').mockResolvedValue({})
    const post = spyOn(api, 'post').mockResolvedValue({})
    const patch = spyOn(api, 'patch').mockResolvedValue({})
    const put = spyOn(api, 'put').mockResolvedValue({})
    const remove = spyOn(api, 'delete').mockResolvedValue({})

    await colslandApi.getProject('p1')
    await colslandApi.listMembers('p1')
    await colslandApi.addMembers('p1', ['u1'], 'viewer')
    await colslandApi.updateMemberRole('p1', 'u1', 'editor')
    await colslandApi.removeMember('p1', 'u1')
    await colslandApi.listAgents('p1')
    await colslandApi.listAvailableAgents('p1', 'bot')
    await colslandApi.addAgents('p1', ['a1'])
    await colslandApi.removeAgent('p1', 'a1')
    await colslandApi.getFileTree('p1')
    await colslandApi.getTrash('p1')
    await colslandApi.listFolders('p1', 'f1')
    await colslandApi.createFolder('p1', 'Docs', 'f1')
    await colslandApi.listAssets('p1', { folder_id: 'f1', keyword: 'a' })
    await colslandApi.deleteAsset('p1', 'asset-1')
    await colslandApi.getAssetMediaUrl('p1', 'asset-1')
    await colslandApi.getAssetUsage('p1', 'asset-1')
    await colslandApi.importAssetFromUrl('p1', 'https://example.com/a.png')
    await colslandApi.listDocuments('p1', { trash: false })
    await colslandApi.createDocument('p1', { title: 'Note', folder_id: 'f1' })
    await colslandApi.getDocument('p1', 'd1')
    await colslandApi.searchDocumentMentionCandidates('p1', 'd1', 'al', 'c1')
    await colslandApi.signalDocumentMention('p1', 'd1', 'm1', 'activity')
    await colslandApi.saveDocumentSnapshot('p1', 'd1', [{ type: 'paragraph' }])
    await colslandApi.createDocumentTicket('p1', 'd1')
    await colslandApi.createDocumentAgentTask('p1', 'd1', { prompt: 'hi' } as never)
    await colslandApi.listDocumentAgentTasks('p1', 'd1')
    await colslandApi.getDocumentAgentTask('p1', 'd1', 't1')
    await colslandApi.cancelDocumentAgentTask('p1', 'd1', 't1')
    await colslandApi.releaseDocumentTicket('p1', 'd1')
    await colslandApi.listDocumentHistory('p1', 'd1', { limit: 10 })
    await colslandApi.listDocumentHistorySessions('p1', 'd1', { limit: 5 })
    await colslandApi.listDocumentHistoryUpdates('p1', 'd1', { after_id: 1 })
    await colslandApi.listDocumentCheckpoints('p1', 'd1', { limit: 5 })
    await colslandApi.listDocumentVersionMarkers('p1', 'd1')
    await colslandApi.createDocumentVersionMarker('p1', 'd1', { name: 'v1' })
    await colslandApi.renameDocumentVersionMarker('p1', 'd1', 'mk1', 'v2')
    await colslandApi.deleteDocumentVersionMarker('p1', 'd1', 'mk1')
    await colslandApi.resolveDocumentHistoryTarget('p1', 'd1', 12)
    await colslandApi.recordDocumentRestore('p1', 'd1', { through_update_id: 12 })
    await colslandApi.deleteDocument('p1', 'd1')
    await colslandApi.moveDocument('p1', 'd1', 'f1')
    await colslandApi.restoreFolder('p1', 'f1')
    await colslandApi.restoreAsset('p1', 'asset-1')
    await colslandApi.purgeTrashFolder('p1', 'f1')
    await colslandApi.purgeTrashAsset('p1', 'asset-1')
    await colslandApi.purgeTrashDocument('p1', 'd1')

    expect(get).toHaveBeenCalled()
    expect(post).toHaveBeenCalled()
    expect(patch).toHaveBeenCalled()
    expect(put).toHaveBeenCalled()
    expect(remove).toHaveBeenCalled()
  })

  it('passes documentId when uploading an in-document asset and loads history state', async () => {
    const post = spyOn(api, 'post').mockResolvedValue({})
    const file = new File(['abc'], 'note.png', { type: 'image/png' })
    await colslandApi.uploadAsset('p1', file, null, { documentId: 'd1', silent: true })
    const formData = post.mock.calls[0]?.[1] as FormData
    expect(formData.get('document_id')).toBe('d1')

    spyOn(api, 'getBaseUrl').mockReturnValue('http://api.test/api/v1')
    spyOn(api, 'getAuthHeaders').mockReturnValue({ Authorization: 'Bearer token' })
    const originalFetch = globalThis.fetch
    globalThis.fetch = mock(
      async () =>
        new Response(new Uint8Array([1, 2, 3]), {
          status: 200,
          headers: { 'X-History-Update-Id': '42' },
        }),
    ) as unknown as typeof fetch
    try {
      const state = await colslandApi.getDocumentHistoryState('p1', 'd1', 42)
      expect(state.updateId).toBe(42)
      expect(Array.from(state.bytes)).toEqual([1, 2, 3])
    } finally {
      globalThis.fetch = originalFetch
    }
  })

  it('throws ApiError when history state request fails', async () => {
    spyOn(api, 'getBaseUrl').mockReturnValue('http://api.test/api/v1')
    spyOn(api, 'getAuthHeaders').mockReturnValue({ Authorization: 'Bearer token' })
    const originalFetch = globalThis.fetch
    globalThis.fetch = mock(
      async () =>
        new Response('', {
          status: 500,
          statusText: 'boom',
        }),
    ) as unknown as typeof fetch
    try {
      await expect(colslandApi.getDocumentHistoryState('p1', 'd1')).rejects.toThrow('boom')
    } finally {
      globalThis.fetch = originalFetch
    }
  })
})
