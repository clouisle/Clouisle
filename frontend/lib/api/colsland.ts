import { api, ApiError } from './client'
import { API_BASE_URL } from '@/lib/constants'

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

export type ProjectPropertyType = 'text' | 'date' | 'tags'

export interface ProjectCustomProperty {
  id: string
  key: string
  type: ProjectPropertyType
  value: string | string[] | null
}

export interface ColslandBot {
  id: string
  agent_id: string
  conversation_id?: string | null
  name: string
  system_prompt?: string | null
  icon?: string | null
  avatar_url?: string | null
  created_at: string
  updated_at: string
}

export interface ColslandBotUpdateInput {
  name?: string
  system_prompt?: string | null
  avatar_asset_id?: string | null
}

export type BotActivityStatus =
  | 'queued'
  | 'running'
  | 'waiting_approval'
  | 'waiting_input'
  | 'completed'
  | 'failed'
  | 'cancelled'

export type BotActivityKind = 'task' | 'file' | 'audio' | 'workflow' | 'agent'

export interface BotActivityArtifactRef {
  filename: string
  url?: string
  path?: string
  mime_type?: string
  size?: number
}

export interface BotActivityMediationEntry {
  tool_call_id?: string
  source: 'bot_proxy' | 'human' | (string & {})
  action: 'auto_answer' | 'escalate' | 'human_answer' | 'human_skip' | (string & {})
  reason?: string
  confidence?: number
  questions?: Array<{ id: string; question: string }>
  answers?: Record<string, unknown>
  created_at?: string
}

export interface BotActivityPendingInteraction {
  kind: 'approval' | 'ask_user' | 'workflow_pause'
  agent_id?: string | null
  run_id: string
  workflow_id?: string | null
  worker_conversation_id?: string | null
  tool_call_id?: string | null
  tool_name?: string | null
  tool_input?: Record<string, unknown> | null
  approval_id?: string | null
  execution_id?: string | null
  mediation_state?: string | null
}

export interface BotActivity {
  id: string
  user_id: string
  bot_conversation_id: string
  source_message_id?: string | null
  card_message_id?: string | null
  target_type: 'default_worker' | 'agent' | 'workflow'
  target_id?: string | null
  worker_conversation_id?: string | null
  underlying_run_type?: string | null
  underlying_run_id?: string | null
  status: BotActivityStatus
  kind: BotActivityKind
  title: string
  instruction_summary?: string | null
  progress_summary?: string | null
  result_summary?: string | null
  error_message?: string | null
  artifact_refs: BotActivityArtifactRef[]
  batch_id?: string | null
  callback_status: 'pending' | 'coalescing' | 'delivered' | 'suppressed'
  pending_interaction?: BotActivityPendingInteraction | null
  parent_activity_id?: string | null
  mediation_state?: string | null
  auto_answer_count?: number
  mediation_history?: BotActivityMediationEntry[]
  created_at?: string | null
  started_at?: string | null
  finished_at?: string | null
  updated_at?: string | null
}

export interface BotActivityListResponse {
  items: BotActivity[]
  active_count: number
}

export interface BotActivityWorkerMessage {
  id: string
  role: string
  content: string
  tool_name?: string | null
  created_at?: string | null
}

export interface BotActivityDetail extends BotActivity {
  worker_messages: BotActivityWorkerMessage[]
}

export type BotScheduleKind = 'once' | 'cron'

export type BotScheduledEventStatus = 'active' | 'paused' | 'completed' | 'cancelled'

export type BotScheduledEventType = 'proactive.reminder' | 'proactive.task'

export interface BotScheduledEvent {
  id: string
  user_id: string
  bot_conversation_id: string
  schedule_kind: BotScheduleKind
  run_at?: string | null
  cron_expr?: string | null
  timezone: string
  event_type: BotScheduledEventType
  title: string
  payload: Record<string, unknown>
  status: BotScheduledEventStatus
  next_run_at?: string | null
  last_run_at?: string | null
  run_count: number
  max_runs?: number | null
  created_at?: string | null
  updated_at?: string | null
}

export interface BotScheduledEventCreateInput {
  conversation_id?: string | null
  title: string
  schedule_kind?: BotScheduleKind
  run_at?: string | null
  cron_expr?: string | null
  timezone?: string | null
  event_type?: BotScheduledEventType
  content?: string | null
  instruction?: string | null
  max_runs?: number | null
  idempotency_key?: string | null
}

export interface BotScheduledEventListResponse {
  items: BotScheduledEvent[]
  total?: number
}

export type BotTriggerKind = 'rule' | 'script'
export type BotTriggerStatus = 'active' | 'paused' | 'completed' | 'cancelled'

export interface BotTrigger {
  id: string
  user_id: string
  bot_conversation_id: string
  title: string
  kind: BotTriggerKind
  schedule_mode: 'interval' | 'cron'
  interval_seconds?: number | null
  cron_expr?: string | null
  timezone: string
  rule_config: Record<string, unknown>
  delivery_mode: string
  status: BotTriggerStatus
  next_run_at?: string | null
  last_run_at?: string | null
  last_triggered_at?: string | null
  last_status?: string | null
  last_error?: string | null
  run_count: number
  trigger_count: number
  max_triggers?: number | null
  consecutive_failures: number
  cooldown_seconds: number
  expires_at?: string | null
  created_at?: string | null
  updated_at?: string | null
}

export interface BotTriggerListResponse {
  items: BotTrigger[]
  total?: number
}

export interface Project {
  id: string
  team: TeamBrief
  name: string
  description?: string | null
  icon?: string | null
  custom_properties?: ProjectCustomProperty[]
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
  source?: 'project' | 'document'
  source_document_id?: string | null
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
  asset_count?: number
  assets?: ProjectAsset[]
  created_by?: UserBrief | null
  updated_by?: UserBrief | null
  created_at: string
  updated_at: string
}

export interface ProjectDocument extends ProjectDocumentSummary {
  content: Record<string, unknown>[]
  content_version: number
}

/** One project member who may be @mentioned in a document. */
export interface ProjectDocumentMentionCandidate {
  id: string
  username: string
  avatar_url?: string | null
}

export interface ProjectDocumentMentionCandidatePage {
  items: ProjectDocumentMentionCandidate[]
  next_cursor?: string | null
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
  custom_properties?: ProjectCustomProperty[]
  expected_updated_at?: string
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

export interface ProjectDocumentCollabTicketInput {
  /**
   * The collaborative schema this client can represent. Clients that omit it
   * are legacy and must not receive a ticket for a document that already
   * contains inline mention nodes.
   */
  mention_schema?: boolean
  /**
   * This client can render `agentMention` inline nodes and `agentTask` blocks.
   * A legacy client that omits the flag must never open a document that
   * contains them.
   */
  agent_task_schema?: boolean
  /**
   * This client can render `mathInline` inline nodes and `mathBlock` blocks.
   * A legacy client that omits the flag must never open a document that
   * contains formulas.
   */
  math_schema?: boolean
}

/** Authoritative lifecycle of one document agent task. */
export type DocumentAgentTaskStatus =
  | 'queued'
  | 'running'
  | 'waiting_input'
  | 'waiting_approval'
  | 'cancelling'
  | 'completed'
  | 'failed'
  | 'cancelled'
  | 'interrupted'

/**
 * One project asset generated by a document agent run.
 *
 * The server only exposes assets that are still linked into the task's
 * project, so the client never needs an independent existence check. Names,
 * MIME types and sizes are display metadata; media bytes stay behind the
 * authenticated project asset endpoint.
 */
export interface DocumentAgentTaskArtifact {
  asset_id: string
  name: string
  content_type: string
  size: number
}

/**
 * One video generation still owned by the durable task poller.
 *
 * A `pending` entry becomes an artifact (and then disappears from this list)
 * once the provider finishes and the server promotes the output. `failed`
 * entries are terminal and carry only a safe, displayable error.
 */
export interface DocumentAgentTaskPendingVideo {
  id: string
  status: 'pending' | 'failed'
  error: string | null
}

export interface DocumentAgentTaskResult {
  /** Empty when the run produced artifacts but no visible text. */
  text: string
  format?: string | null
  artifacts?: DocumentAgentTaskArtifact[]
  /**
   * Videos the task is still generating after the agent run completed.
   * Empty or absent when every generated video was already promoted.
   */
  pending_videos?: DocumentAgentTaskPendingVideo[]
}

/**
 * Safe projection of one document agent task.
 *
 * Document readers only ever receive the final result, the caller's display
 * name and safe status. `conversation_id` (and therefore the chat entry) is
 * present only when the caller may view the initiator's conversation;
 * `can_manage` gates cancel and other owner-only actions. The server never
 * sends run ids, tool calls or reasoning here.
 */
export interface DocumentAgentTask {
  id: string
  status: DocumentAgentTaskStatus
  instruction?: string
  agent_id: string
  agent_name?: string | null
  agent_icon?: string | null
  /** Display name of the user who started the run; null once deleted. */
  initiator_username?: string | null
  initiator_id?: string | null
  /** Present only when `status === 'completed'`. */
  result?: DocumentAgentTaskResult | null
  /** Safe enum; never contains internal error text. */
  error_code?: string | null
  created_at?: string
  updated_at?: string
  can_view_chat: boolean
  can_manage: boolean
  /** Non-null only when `can_view_chat` is true. */
  conversation_id?: string | null
  /** Mention block used as the insertion anchor; safe for document readers. */
  anchor_block_id?: string | null
  /**
   * Stable BlockNote id the client reserved for the result block before the
   * task was created. Used to restore a missing block after a crash.
   */
  result_block_id?: string | null
  parent_task_id?: string | null
}

export interface DocumentAgentTaskCreateInput {
  agent_id: string
  /** BlockNote block that contains the agent reference (max 128 chars). */
  block_id: string
  mention_id: string
  instruction: string
  anchor_block_id?: string
  parent_task_id?: string
  /**
   * BlockNote id reserved for the result block. Generating it before the
   * request lets a later document open restore the block even when the page
   * closed between task creation and local insertion.
   */
  result_block_id?: string
}

export interface DocumentAgentTaskCreated {
  task_id: string
  status: DocumentAgentTaskStatus
  conversation_id?: string | null
  result_block_id?: string | null
}

export interface ProjectDocumentHistoryEntry {
  id: number
  /**
   * Edit-session id shared by every local transaction of one page visit.
   * `null` for legacy rows, sync relays and rejected group claims; such rows
   * must be grouped conservatively (time bucket) instead of per update.
   */
  operation_group_id?: string | null
  author?: UserBrief | null
  client_id?: number | null
  byte_size: number
  created_at: string
}

/**
 * One persisted user edit session (or one degraded legacy bucket) as the
 * server aggregates it. Aggregation happens before pagination, so rows from a
 * session stay together even when another author's updates interleave with
 * them in the raw log.
 */
export interface ProjectDocumentHistorySession {
  /** `group:<uuid>[:<part>]` or `bucket:<author|unknown>:<bucketStartMs>[:<part>]`. */
  id: string
  operation_group_id: string | null
  /** Present only when `author_verified` is true. */
  author?: UserBrief | null
  attribution?: string | null
  author_verified?: boolean
  /** Null-group/degraded rows use the legacy time-bucket shape. */
  legacy: boolean
  /** Oldest raw update id belonging to this session. */
  start_update_id: number
  /** Newest raw update id belonging to this session; load state at this id. */
  end_update_id: number
  /** Alias of `end_update_id` for version snapshots. */
  through_update_id: number
  update_count: number
  byte_size: number
  started_at: string
  ended_at: string
  /**
   * `open` contains the document's newest update; `closed` is proven finished
   * because the same author started a later session; `unknown` cannot be
   * proven either way and must render as no state.
   */
  status: 'open' | 'closed' | 'unknown'
  status_known: boolean
  /** A named-version boundary ends this segment. */
  boundaries?: string[]
  /** 1-based part number when a marker splits one group id. */
  part?: number
  parts?: number
}

export interface ProjectDocumentHistorySessionPage {
  items: ProjectDocumentHistorySession[]
  has_more: boolean
  next_before_id?: number | null
  total_sessions: number
  /** Snapshot cap; pass it back while paging so concurrent writes cannot shift pages. */
  through_update_id: number
  latest_update_id: number
}

export interface ProjectDocumentHistorySessionEnd {
  group_id: string
  ended_at: string
  ended_update_id: number
}

export interface ProjectDocumentHistoryUpdate {
  id: number
  /** Unique accepted operation; a replay of the same operation reuses it. */
  operation_id?: string | null
  /** Standard-base64 Yjs update. */
  update: string
  author?: UserBrief | null
  /**
   * True only when the backend proves every struct in this operation was
   * authored by `author`. The client must never infer this from the sender.
   */
  author_verified?: boolean
  /** `client_declared` | `ambiguous` | `unknown` (backend classification). */
  attribution?: string | null
  /** Editing session that authored this row; null for ungrouped rows. */
  operation_group_id?: string | null
  source?: string | null
  client_id?: number | null
  client_ids?: number[]
  update_sha256?: string | null
  operation_conflict?: boolean
  byte_size?: number
  created_at?: string | null
}

export interface ProjectDocumentHistoryUpdatePage {
  items: ProjectDocumentHistoryUpdate[]
  has_more?: boolean
  next_after_id?: number | null
  through_update_id?: number
  /** Ids omitted because an archive segment was unreadable. */
  missing_ranges?: Array<{ from_update_id: number; to_update_id: number }>
}

export interface ProjectDocumentCheckpoint {
  id: string
  through_update_id: number
  created_at: string
  reason: string
  size_bytes: number
  state_hash: string
  editor_ids?: string[]
}

export interface ProjectDocumentVersionMarker {
  id: string
  document_id: string
  through_update_id: number
  checkpoint_id?: string | null
  name: string
  created_by?: UserBrief | null
  restored_from_id?: string | null
  created_at: string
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
    options: { silent?: boolean; documentId?: string | null } = {},
  ) {
    const formData = new FormData()
    formData.append('file', file)
    if (folderId) formData.append('folder_id', folderId)
    if (options.documentId) formData.append('document_id', options.documentId)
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

  /**
   * Search project members eligible for an @mention in this document.
   *
   * The server only returns explicit project members with current read access
   * and never exposes email; errors are surfaced inside the mention menu
   * instead of as a global toast.
   */
  searchDocumentMentionCandidates(
    projectId: string,
    documentId: string,
    query: string,
    cursor?: string | null,
  ) {
    return api.get<ProjectDocumentMentionCandidatePage>(
      `${base}/${projectId}/documents/${documentId}/mention-candidates`,
      {
        params: {
          query,
          limit: 20,
          ...(cursor ? { cursor } : {}),
        },
        silent: true,
      },
    )
  },

  signalDocumentMention(
    projectId: string,
    documentId: string,
    mentionId: string,
    signal: 'activity' | 'release',
  ) {
    return api.post(
      `${base}/${projectId}/documents/${documentId}/mentions/${mentionId}/notification`,
      { signal },
      { silent: true },
    )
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

  createDocumentTicket(
    projectId: string,
    documentId: string,
    input: ProjectDocumentCollabTicketInput = {},
  ) {
    return api.post<ProjectDocumentCollabTicket>(
      `${base}/${projectId}/documents/${documentId}/collab-ticket`,
      input,
      { silent: true },
    )
  },

  /**
   * Start one explicit document agent run.
   *
   * Only a user action may call this; rendering, paste, undo/redo and history
   * restore must never do so.
   */
  createDocumentAgentTask(
    projectId: string,
    documentId: string,
    input: DocumentAgentTaskCreateInput,
  ) {
    return api.post<DocumentAgentTaskCreated>(
      `${base}/${projectId}/documents/${documentId}/agent-tasks`,
      input,
      { silent: true },
    )
  },

  /** List agent tasks for one document. Non-initiators only receive safe public fields. */
  listDocumentAgentTasks(projectId: string, documentId: string) {
    return api.get<DocumentAgentTask[]>(
      `${base}/${projectId}/documents/${documentId}/agent-tasks`,
      { silent: true },
    )
  },

  /** Read the safe, server-authoritative projection of one task. */
  getDocumentAgentTask(
    projectId: string,
    documentId: string,
    taskId: string,
  ) {
    return api.get<DocumentAgentTask>(
      `${base}/${projectId}/documents/${documentId}/agent-tasks/${taskId}`,
      { silent: true },
    )
  },

  /** Cancel a running task; only the initiator or an authorized editor may. */
  cancelDocumentAgentTask(
    projectId: string,
    documentId: string,
    taskId: string,
  ) {
    return api.post<{ task_id: string; status: DocumentAgentTaskStatus }>(
      `${base}/${projectId}/documents/${documentId}/agent-tasks/${taskId}/cancel`,
      undefined,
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

  listDocumentHistory(
    projectId: string,
    documentId: string,
    params: { before_id?: number; limit?: number } = {},
  ) {
    return api.get<PageData<ProjectDocumentHistoryEntry>>(
      `${base}/${projectId}/documents/${documentId}/history`,
      { params, silent: true },
    )
  },

  /**
   * Newest-first user edit sessions aggregated before pagination.
   *
   * `before_id` is exclusive on `end_update_id`. Pin `through_update_id` from
   * the first page on every later page so concurrent writes cannot shift the
   * result set between requests. Raw update rows remain available from
   * `listDocumentHistoryUpdates` for replay and attribution.
   */
  listDocumentHistorySessions(
    projectId: string,
    documentId: string,
    params: { before_id?: number; through_update_id?: number; limit?: number } = {},
  ) {
    return api.get<ProjectDocumentHistorySessionPage>(
      `${base}/${projectId}/documents/${documentId}/history/sessions`,
      { params, silent: true },
    )
  },

  /**
   * Record an explicit user-session end as best-effort page-leave telemetry.
   *
   * Uses `fetch(..., { keepalive: true })` because this may run from a
   * `pagehide` handler or an unmount timer, when an ordinary axios request
   * could be cancelled by navigation. It never throws: a missing token,
   * offline tab, forbidden group (404/6720) or abort all leave the session
   * status `unknown` on the server instead of faking a close locally.
   */
  endDocumentEditSession(
    projectId: string,
    documentId: string,
    groupId: string,
  ): Promise<ProjectDocumentHistorySessionEnd | null> {
    const auth = api.getAuthHeaders()
    if (!auth.Authorization || typeof fetch !== 'function') {
      return Promise.resolve(null)
    }
    const url = `${api.getBaseUrl()}${base}/${projectId}/documents/${documentId}/history/sessions/${encodeURIComponent(groupId)}/end`
    return fetch(url, {
      method: 'POST',
      keepalive: true,
      headers: auth,
    })
      .then(async response => {
        if (!response.ok) return null
        const payload = (await response.json()) as { data?: ProjectDocumentHistorySessionEnd }
        return payload.data ?? null
      })
      .catch(() => null)
  },

  /**
   * Ascending slice of the raw Yjs operation log. `after_id` is exclusive and
   * `through_id` inclusive; the response carries a verified author marker that
   * the client must not infer from the connection sender.
   */
  listDocumentHistoryUpdates(
    projectId: string,
    documentId: string,
    params: { after_id?: number; through_id?: number; limit?: number } = {},
  ) {
    return api.get<ProjectDocumentHistoryUpdatePage>(
      `${base}/${projectId}/documents/${documentId}/history/updates`,
      { params, silent: true },
    )
  },

  listDocumentCheckpoints(
    projectId: string,
    documentId: string,
    params: { before_id?: number; limit?: number } = {},
  ) {
    return api.get<ProjectDocumentCheckpoint[]>(
      `${base}/${projectId}/documents/${documentId}/history/checkpoints`,
      { params, silent: true },
    )
  },

  listDocumentVersionMarkers(projectId: string, documentId: string) {
    return api.get<ProjectDocumentVersionMarker[]>(
      `${base}/${projectId}/documents/${documentId}/history/markers`,
      { silent: true },
    )
  },

  createDocumentVersionMarker(
    projectId: string,
    documentId: string,
    input: { name: string; through_update_id?: number },
  ) {
    return api.post<ProjectDocumentVersionMarker>(
      `${base}/${projectId}/documents/${documentId}/history/markers`,
      input,
      { silent: true },
    )
  },

  renameDocumentVersionMarker(
    projectId: string,
    documentId: string,
    markerId: string,
    name: string,
  ) {
    return api.patch<ProjectDocumentVersionMarker>(
      `${base}/${projectId}/documents/${documentId}/history/markers/${markerId}`,
      { name },
      { silent: true },
    )
  },

  deleteDocumentVersionMarker(
    projectId: string,
    documentId: string,
    markerId: string,
  ) {
    return api.delete<{ id: string }>(
      `${base}/${projectId}/documents/${documentId}/history/markers/${markerId}`,
      undefined,
      { silent: true },
    )
  },

  resolveDocumentHistoryTarget(
    projectId: string,
    documentId: string,
    at?: string | number,
  ) {
    return api.get<{ through_update_id: number }>(
      `${base}/${projectId}/documents/${documentId}/history/target`,
      { params: at === undefined ? undefined : { at }, silent: true },
    )
  },

  recordDocumentRestore(
    projectId: string,
    documentId: string,
    input: { through_update_id: number; marker_id?: string | null },
  ) {
    return api.post<{ through_update_id: number; marker_id?: string | null }>(
      `${base}/${projectId}/documents/${documentId}/history/restore`,
      input,
      { silent: true },
    )
  },

  async getDocumentHistoryState(
    projectId: string,
    documentId: string,
    at?: string | number,
  ): Promise<{ bytes: Uint8Array; updateId: number }> {
    const query = at === undefined ? '' : `?at=${encodeURIComponent(String(at))}`
    const response = await fetch(
      `${api.getBaseUrl()}${base}/${projectId}/documents/${documentId}/history/state${query}`,
      { headers: api.getAuthHeaders(), cache: 'no-store' },
    )
    if (!response.ok) {
      throw new ApiError(response.status, response.statusText || 'history_load_failed')
    }
    return {
      bytes: new Uint8Array(await response.arrayBuffer()),
      updateId: Number(response.headers.get('X-History-Update-Id') ?? 0),
    }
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

  getBot() {
    return api.get<ColslandBot>('/colsland/bot')
  },

  updateBot(input: ColslandBotUpdateInput) {
    return api.patch<ColslandBot>('/colsland/bot', input)
  },

  listActivities(conversationId?: string, limit = 50) {
    const params: Record<string, string | number> = { limit }
    if (conversationId) params.conversation_id = conversationId
    return api.get<BotActivityListResponse>('/colsland/bot/activities', { params })
  },

  getActivity(activityId: string) {
    return api.get<BotActivityDetail>(`/colsland/bot/activities/${activityId}`)
  },

  cancelActivity(activityId: string) {
    return api.post<BotActivity>(`/colsland/bot/activities/${activityId}/cancel`)
  },

  steerActivity(activityId: string, instruction: string) {
    return api.post<{ mode: 'steered' | 'continued'; activity: BotActivity }>(
      `/colsland/bot/activities/${activityId}/steer`,
      { instruction },
    )
  },

  streamActivities(conversationId?: string): { stream: Promise<Response>; abort: () => void } {
    const controller = new AbortController()
    const token = typeof window !== 'undefined' ? localStorage.getItem('access_token') : null
    const qs = conversationId ? `?conversation_id=${encodeURIComponent(conversationId)}` : ''
    const stream = fetch(`${API_BASE_URL}/colsland/bot/activities/stream${qs}`, {
      headers: {
        Accept: 'text/event-stream',
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      signal: controller.signal,
    })
    return { stream, abort: () => controller.abort() }
  },

  listScheduledEvents(
    conversationId?: string,
    includeInactive = false,
    options?: { limit?: number; offset?: number },
  ) {
    const params: Record<string, string | number | boolean> = {}
    if (conversationId) params.conversation_id = conversationId
    if (includeInactive) params.include_inactive = true
    if (options?.limit !== undefined) params.limit = options.limit
    if (options?.offset !== undefined) params.offset = options.offset
    return api.get<BotScheduledEventListResponse>('/colsland/bot/schedules', { params })
  },

  createScheduledEvent(input: BotScheduledEventCreateInput) {
    return api.post<BotScheduledEvent>('/colsland/bot/schedules', input)
  },

  cancelScheduledEvent(eventId: string) {
    return api.post<BotScheduledEvent>(`/colsland/bot/schedules/${eventId}/cancel`)
  },

  resumeScheduledEvent(eventId: string) {
    return api.post<BotScheduledEvent>(`/colsland/bot/schedules/${eventId}/resume`)
  },

  listTriggers(
    conversationId?: string,
    includeInactive = false,
    options?: { limit?: number; offset?: number },
  ) {
    const params: Record<string, string | number | boolean> = {}
    if (conversationId) params.conversation_id = conversationId
    if (includeInactive) params.include_inactive = true
    if (options?.limit !== undefined) params.limit = options.limit
    if (options?.offset !== undefined) params.offset = options.offset
    return api.get<BotTriggerListResponse>('/colsland/bot/triggers', { params })
  },

  pauseTrigger(triggerId: string) {
    return api.post<BotTrigger>(`/colsland/bot/triggers/${triggerId}/pause`)
  },

  resumeTrigger(triggerId: string) {
    return api.post<BotTrigger>(`/colsland/bot/triggers/${triggerId}/resume`)
  },

  cancelTrigger(triggerId: string) {
    return api.post<BotTrigger>(`/colsland/bot/triggers/${triggerId}/cancel`)
  },
}
