import { api } from './client'

export interface PageData<T> {
  items: T[]
  total: number
  page: number
  page_size: number
}

export type ProjectRole = 'owner' | 'editor' | 'viewer'

export interface UserBrief {
  id: string
  username: string
  email: string
  avatar_url?: string | null
}

export interface TeamBrief {
  id: string
  name: string
}

export interface Project {
  id: string
  team: TeamBrief
  name: string
  description?: string | null
  icon?: string | null
  my_role: ProjectRole
  member_count: number
  agent_count: number
  document_count: number
  asset_count: number
  created_by?: UserBrief | null
  created_at: string
  updated_at: string
}

export interface ProjectMember {
  id: string
  user_id: string
  username: string
  email: string
  avatar_url?: string | null
  role: ProjectRole
  joined_at: string
}

export interface ProjectAgent {
  id: string
  agent_id: string
  name: string
  description?: string | null
  avatar_url?: string | null
  icon?: string | null
  status: string
  visibility: string
  created_at: string
}

export interface AvailableAgent {
  id: string
  name: string
  description?: string | null
  avatar_url?: string | null
  icon?: string | null
  status: string
  visibility: string
}

export interface ProjectDetail extends Project {
  can_manage_trash: boolean
  members: ProjectMember[]
  agents: ProjectAgent[]
}

export interface ProjectFolder {
  id: string
  project_id: string
  parent_id?: string | null
  name: string
  asset_count: number
  created_at: string
  updated_at: string
}

export interface FileTreeNode {
  id: string
  name: string
  parent_id?: string | null
  asset_count: number
  document_count: number
  assets: ProjectAsset[]
  documents: ProjectDocumentSummary[]
  children: FileTreeNode[]
}

export interface FileTree {
  folders: FileTreeNode[]
  root: {
    assets: ProjectAsset[]
    documents: ProjectDocumentSummary[]
  }
  total_assets: number
  total_documents: number
}

export interface ProjectAssetMediaUrl {
  url: string
  expires_at: number
}

export interface ProjectAssetUsage {
  document_count: number
  documents: { id: string; title: string }[]
}

export interface ProjectAsset {
  id: string
  asset_id: string
  folder_id?: string | null
  url: string
  original_name: string
  content_type: string
  size: number
  added_by?: UserBrief | null
  created_at: string
}

export interface ProjectDocumentSummary {
  id: string
  project_id: string
  folder_id?: string | null
  title: string
  revision: number
  created_by?: UserBrief | null
  updated_by?: UserBrief | null
  created_at: string
  updated_at: string
}

export interface ProjectDocument extends ProjectDocumentSummary {
  content: Record<string, unknown>[]
  content_version: number
}

export interface ProjectCreateInput {
  team_id: string
  name: string
  description?: string | null
  icon?: string | null
  member_ids?: string[]
  agent_ids?: string[] | null
}

export interface ProjectUpdateInput {
  name?: string
  description?: string | null
  icon?: string | null
}

export interface TrashFolder {
  id: string
  name: string
  path: string
  parent_id?: string | null
  folder_count: number
  asset_count: number
  document_count: number
  deleted_at: string
}

export interface TrashData {
  folders: TrashFolder[]
  documents: ProjectDocumentSummary[]
  assets: ProjectAsset[]
}

export interface ProjectDocumentSaveInput {
  title: string
  content: Record<string, unknown>[]
  revision: number
}

export interface ProjectDocumentCollabTicket {
  ticket: string
  room: string
  can_edit: boolean
  bootstrap_required: boolean
  expires_in: number
}

const base = '/colsland/projects'

export const colslandApi = {
  listProjects(params: { team_id?: string; keyword?: string; page?: number; page_size?: number } = {}) {
    return api.get<PageData<Project>>(base, { params })
  },

  createProject(input: ProjectCreateInput) {
    return api.post<ProjectDetail>(base, input)
  },

  getProject(projectId: string) {
    return api.get<ProjectDetail>(`${base}/${projectId}`)
  },

  updateProject(projectId: string, input: ProjectUpdateInput) {
    return api.patch<ProjectDetail>(`${base}/${projectId}`, input)
  },

  deleteProject(projectId: string, confirmName: string) {
    return api.delete<Record<string, number>>(`${base}/${projectId}`, { confirm_name: confirmName })
  },

  listMembers(projectId: string) {
    return api.get<ProjectMember[]>(`${base}/${projectId}/members`)
  },

  addMembers(projectId: string, userIds: string[], role: ProjectRole = 'editor') {
    return api.post<ProjectMember[]>(`${base}/${projectId}/members`, { user_ids: userIds, role })
  },

  updateMemberRole(projectId: string, userId: string, role: ProjectRole) {
    return api.patch<ProjectMember[]>(`${base}/${projectId}/members/${userId}`, { role })
  },

  removeMember(projectId: string, userId: string) {
    return api.delete<ProjectMember[]>(`${base}/${projectId}/members/${userId}`)
  },

  listAgents(projectId: string) {
    return api.get<ProjectAgent[]>(`${base}/${projectId}/agents`)
  },

  listAvailableAgents(projectId: string, keyword?: string) {
    return api.get<AvailableAgent[]>(`${base}/${projectId}/agents/available`, { params: { keyword } })
  },

  addAgents(projectId: string, agentIds: string[]) {
    return api.post<ProjectAgent[]>(`${base}/${projectId}/agents`, { agent_ids: agentIds })
  },

  removeAgent(projectId: string, agentId: string) {
    return api.delete<ProjectAgent[]>(`${base}/${projectId}/agents/${agentId}`)
  },

  getFileTree(projectId: string) {
    return api.get<FileTree>(`${base}/${projectId}/file-tree`)
  },

  getTrash(projectId: string) {
    return api.get<TrashData>(`${base}/${projectId}/trash`)
  },

  listFolders(projectId: string, parentId?: string | null) {
    return api.get<ProjectFolder[]>(`${base}/${projectId}/folders`, { params: { parent_id: parentId ?? undefined } })
  },

  createFolder(projectId: string, name: string, parentId?: string | null) {
    return api.post<ProjectFolder>(`${base}/${projectId}/folders`, { name, parent_id: parentId ?? null })
  },

  updateFolder(projectId: string, folderId: string, input: { name?: string; parent_id?: string | null }) {
    return api.patch<ProjectFolder>(`${base}/${projectId}/folders/${folderId}`, input)
  },

  deleteFolder(projectId: string, folderId: string, recursive = false) {
    return api.delete<{ folders_deleted: number; assets_deleted: number }>(
      `${base}/${projectId}/folders/${folderId}`,
      undefined,
      { params: { recursive } },
    )
  },

  listAssets(projectId: string, params: { folder_id?: string | null; keyword?: string; page?: number; page_size?: number } = {}) {
    return api.get<PageData<ProjectAsset>>(`${base}/${projectId}/assets`, { params })
  },

  uploadAsset(
    projectId: string,
    file: File,
    folderId?: string | null,
    options: { silent?: boolean } = {},
  ) {
    const formData = new FormData()
    formData.append('file', file)
    if (folderId) formData.append('folder_id', folderId)
    return api.post<ProjectAsset>(`${base}/${projectId}/assets`, formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
      silent: options.silent,
    })
  },

  moveAsset(projectId: string, assetId: string, folderId?: string | null) {
    return api.patch<ProjectAsset>(`${base}/${projectId}/assets/${assetId}`, { folder_id: folderId ?? null })
  },

  deleteAsset(projectId: string, assetId: string) {
    return api.delete<{ asset_id: string }>(`${base}/${projectId}/assets/${assetId}`)
  },

  getAssetMediaUrl(projectId: string, assetId: string) {
    return api.get<ProjectAssetMediaUrl>(
      `${base}/${projectId}/assets/${assetId}/media-url`,
    )
  },

  getAssetUsage(projectId: string, assetId: string) {
    return api.get<ProjectAssetUsage>(
      `${base}/${projectId}/assets/${assetId}/usage`,
    )
  },

  importAssetFromUrl(projectId: string, url: string) {
    return api.post<ProjectAsset>(`${base}/${projectId}/assets/import-url`, {
      url,
    })
  },

  listDocuments(projectId: string, params: { trash?: boolean; page?: number; page_size?: number } = {}) {
    return api.get<PageData<ProjectDocumentSummary>>(`${base}/${projectId}/documents`, { params })
  },

  createDocument(projectId: string, input: { title?: string; folder_id?: string | null } = {}) {
    return api.post<ProjectDocument>(`${base}/${projectId}/documents`, {
      title: input.title ?? '',
      folder_id: input.folder_id ?? null,
    })
  },

  getDocument(projectId: string, documentId: string) {
    return api.get<ProjectDocument>(`${base}/${projectId}/documents/${documentId}`)
  },

  saveDocument(projectId: string, documentId: string, input: ProjectDocumentSaveInput) {
    return api.put<ProjectDocument>(
      `${base}/${projectId}/documents/${documentId}`,
      input,
      { silent: true },
    )
  },

  /** Refresh the derived JSON snapshot; the Yjs update log is authoritative. */
  saveDocumentSnapshot(
    projectId: string,
    documentId: string,
    content: Record<string, unknown>[],
  ) {
    return api.put<ProjectDocument>(
      `${base}/${projectId}/documents/${documentId}`,
      { content },
      { silent: true },
    )
  },

  createDocumentTicket(projectId: string, documentId: string) {
    return api.post<ProjectDocumentCollabTicket>(
      `${base}/${projectId}/documents/${documentId}/collab-ticket`,
      {},
      { silent: true },
    )
  },

  /** Give back an unused bootstrap claim so another editor can seed the doc. */
  releaseDocumentTicket(projectId: string, documentId: string) {
    return api.delete<{ document_id: string }>(
      `${base}/${projectId}/documents/${documentId}/collab-ticket`,
      undefined,
      { silent: true },
    )
  },

  deleteDocument(projectId: string, documentId: string) {
    return api.delete<{ document_id: string }>(`${base}/${projectId}/documents/${documentId}`)
  },

  moveDocument(projectId: string, documentId: string, folderId?: string | null) {
    return api.patch<ProjectDocument>(
      `${base}/${projectId}/documents/${documentId}/move`,
      { folder_id: folderId ?? null },
    )
  },

  restoreDocument(projectId: string, documentId: string) {
    return api.post<ProjectDocument>(`${base}/${projectId}/documents/${documentId}/restore`)
  },

  restoreFolder(projectId: string, folderId: string) {
    return api.post<ProjectFolder>(
      `${base}/${projectId}/folders/${folderId}/restore`,
    )
  },

  restoreAsset(projectId: string, assetId: string) {
    return api.post<ProjectAsset>(
      `${base}/${projectId}/assets/${assetId}/restore`,
    )
  },

  purgeTrashFolder(projectId: string, folderId: string) {
    return api.delete<Record<string, number>>(
      `${base}/${projectId}/trash/folders/${folderId}`,
    )
  },

  purgeTrashAsset(projectId: string, assetId: string) {
    return api.delete<{ asset_id: string }>(
      `${base}/${projectId}/trash/assets/${assetId}`,
    )
  },

  purgeTrashDocument(projectId: string, documentId: string) {
    return api.delete<{ document_id: string }>(
      `${base}/${projectId}/trash/documents/${documentId}`,
    )
  },
}
