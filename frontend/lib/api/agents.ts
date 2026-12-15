import { API_BASE_URL } from '@/lib/constants'
import { api, ApiError, getErrorMessage } from './client'

function getPublicStatusErrorMessage(status: number): string {
  if (status === 404) return getErrorMessage('resourceNotFound')
  if (status >= 500 && status < 600) return getErrorMessage('serverErrorDescription')
  return getErrorMessage('requestFailed')
}

function resolvePublicApiErrorMessage(status: number, message: unknown): string {
  if (typeof message === 'string') {
    const trimmed = message.trim()
    if (
      trimmed
      && trimmed.length <= 200
      && !/^[a-z0-9]+(?:[._-][a-z0-9]+)+$/i.test(trimmed)
      && !trimmed.includes('\n')
      && !trimmed.includes('Traceback')
      && !trimmed.includes('Exception')
      && !trimmed.includes('HTTP ')
      && !trimmed.includes('Failed to fetch')
    ) {
      return trimmed
    }
  }

  return getPublicStatusErrorMessage(status)
}

// ============ Types ============

export interface PageData<T> {
  items: T[]
  total: number
  page: number
  page_size: number
}

export interface TeamInfo {
  id: string
  name: string
  avatar_url?: string | null
}

export interface CreatorInfo {
  id: string
  username: string
  avatar_url?: string | null
}

export interface ModelInfo {
  id: string
  name: string
  provider: string
  provider_display_name?: string | null
  model_id: string
}

export interface KnowledgeBaseInfo {
  id: string
  name: string
  description?: string | null
  icon?: string | null
  document_count: number
}

// ============ Tool & Variable Types ============

export interface ToolConfig {
  type: 'builtin' | 'custom' | 'mcp' | 'skill'
  name?: string | null
  tool_id?: string | null  // for custom tools
  server_id?: string | null  // for mcp tools
  skill_id?: string | null  // for skills
  config?: Record<string, unknown> | null
  connection_mode?: 'personal' | 'team' | null
  connection_id?: string | null
  require_approval?: boolean
}

export type VariableType = 'text' | 'paragraph' | 'select' | 'number' | 'checkbox' | 'array' | 'object' | 'file' | 'image' | 'files' | 'images'

export interface VariableDefinition {
  name: string
  type: VariableType
  label?: string | null
  required: boolean
  hidden?: boolean
  default?: string | null
  description?: string | null
  options?: string[] | null
  min?: number | null
  max?: number | null
  maxLength?: number | null
  fileConfig?: FileParameterConfig | null
}

export interface FileParameterConfig {
  maxSize?: number        // 最大文件大小 (MB)
  accept?: string[]       // 允许的文件类型 (MIME types 或扩展名)
  maxFiles?: number       // 最大文件数量 (仅 files 类型)
}

export interface AgentKnowledgeBaseConfig {
  knowledge_base_id: string
  retrieval_top_k: number
  score_threshold: number
  search_mode: 'vector' | 'fulltext' | 'hybrid'
}

export interface AttachmentConfig {
  max_file_size: number  // bytes
  max_files: number
  allowed_extensions: string[]
}

// ============ Agent Types ============

export type AgentStatus = 'draft' | 'published'
export type AgentVisibility = 'private' | 'team'
export type RAGMode = 'off' | 'auto' | 'agentic'

export interface AgentKnowledgeBaseOut {
  id: string
  knowledge_base: KnowledgeBaseInfo
  retrieval_top_k: number
  score_threshold: number
  search_mode: 'vector' | 'fulltext' | 'hybrid'
}

export interface MemoryConfig {
  max_memories_per_retrieval: number
  auto_extract: boolean
  importance_threshold: 'low' | 'medium' | 'high'
}

export interface ContextCompressionConfig {
  summary_max_tokens: number
  emit_sse_events: boolean
}

export interface ImageGenerationConfig {
  default_model_ref?: string | null
  default_width: number
  default_height: number
  max_images: number
  allow_reference_images: boolean
  allowed_providers?: string[]
  require_confirmation?: boolean
}

export interface VideoGenerationConfig {
  default_model_ref?: string | null
  default_duration: number
  max_duration: number
  default_aspect_ratio: string
  poll_interval_ms: number
  poll_timeout_s: number
  allowed_providers?: string[]
  require_confirmation?: boolean
}

export interface Agent {
  id: string
  team: TeamInfo
  name: string
  description?: string | null
  icon?: string | null
  avatar_url?: string | null
  model_id?: string | null
  model?: ModelInfo | null
  input_modalities?: string[]
  system_prompt?: string | null
  max_iterations: number
  hide_tool_calls: boolean
  hide_message_actions: boolean
  enable_citations: boolean
  hide_reasoning: boolean
  hide_artifact_list: boolean
  tools_config: ToolConfig[]
  variables: VariableDefinition[]
  opening_message?: string | null
  suggested_questions: string[]
  powered_by_text?: string | null
  knowledge_bases: AgentKnowledgeBaseOut[]
  enable_attachments: boolean
  attachment_config?: AttachmentConfig | null
  enable_user_input_request: boolean
  enable_memory: boolean
  memory_config?: MemoryConfig | null
  context_compression_config?: ContextCompressionConfig | null
  enable_image_generation: boolean
  image_generation_config?: ImageGenerationConfig | null
  enable_video_generation: boolean
  video_generation_config?: VideoGenerationConfig | null
  rag_mode: RAGMode
  embed_config?: Record<string, unknown>
  status: AgentStatus
  visibility: AgentVisibility
  conversation_count: number
  message_count: number
  created_by?: CreatorInfo | null
  created_at: string
  updated_at: string
}

export interface AgentListItem {
  id: string
  name: string
  description?: string | null
  icon?: string | null
  avatar_url?: string | null
  team: TeamInfo
  model?: ModelInfo | null
  status: AgentStatus
  visibility: AgentVisibility
  conversation_count: number
  message_count: number
  created_by?: CreatorInfo | null
  created_at: string
  updated_at: string
}

export interface AgentCreateInput {
  team_id: string
  name: string
  description?: string | null
  icon?: string | null
  avatar_url?: string | null
  model_id?: string | null
  system_prompt?: string | null
  max_iterations?: number
  hide_tool_calls?: boolean
  hide_message_actions?: boolean
  hide_reasoning?: boolean
  enable_citations?: boolean
  hide_artifact_list?: boolean
  tools_config?: ToolConfig[]
  knowledge_base_configs?: AgentKnowledgeBaseConfig[]
  variables?: VariableDefinition[]
  opening_message?: string | null
  suggested_questions?: string[]
  powered_by_text?: string | null
  enable_attachments?: boolean
  attachment_config?: AttachmentConfig | null
  enable_user_input_request?: boolean
  enable_memory?: boolean
  memory_config?: MemoryConfig | null
  context_compression_config?: ContextCompressionConfig | null
  enable_image_generation?: boolean
  image_generation_config?: ImageGenerationConfig | null
  enable_video_generation?: boolean
  video_generation_config?: VideoGenerationConfig | null
  rag_mode?: RAGMode
  visibility?: AgentVisibility
}

export interface AgentUpdateInput {
  name?: string
  description?: string | null
  icon?: string | null
  avatar_url?: string | null
  model_id?: string | null
  system_prompt?: string | null
  max_iterations?: number
  hide_tool_calls?: boolean
  hide_message_actions?: boolean
  hide_reasoning?: boolean
  enable_citations?: boolean
  hide_artifact_list?: boolean
  tools_config?: ToolConfig[]
  knowledge_base_configs?: AgentKnowledgeBaseConfig[]
  variables?: VariableDefinition[]
  opening_message?: string | null
  suggested_questions?: string[]
  powered_by_text?: string | null
  enable_attachments?: boolean
  attachment_config?: AttachmentConfig | null
  enable_user_input_request?: boolean
  enable_memory?: boolean
  memory_config?: MemoryConfig | null
  context_compression_config?: ContextCompressionConfig | null
  enable_image_generation?: boolean
  image_generation_config?: ImageGenerationConfig | null
  enable_video_generation?: boolean
  video_generation_config?: VideoGenerationConfig | null
  rag_mode?: RAGMode
  embed_config?: Record<string, unknown>
  visibility?: AgentVisibility
}

export interface AgentQueryParams {
  page?: number
  pageSize?: number
  search?: string
  status?: AgentStatus
  visibility?: AgentVisibility
  teamId?: string
  ownOnly?: boolean
}

// ============ Conversation Types ============

export interface Conversation {
  id: string
  agent_id: string
  agent_name?: string | null
  agent_icon?: string | null
  title?: string | null
  variables: Record<string, unknown>
  message_count: number
  token_usage: number
  created_at: string
  updated_at: string
}

export interface ConversationListItem {
  id: string
  agent_id: string
  agent_name?: string | null
  agent_icon?: string | null
  title?: string | null
  message_count: number
  created_at: string
  updated_at: string
}

export interface AgentConversationQueryParams {
  apiKeyId?: string
  page?: number
  pageSize?: number
  search?: string
  createdAfter?: string
  createdBefore?: string
  sortBy?: 'created_at' | 'updated_at' | 'message_count'
}

export interface ConversationUpdateInput {
  title?: string
}

// ============ Message Types ============

// ============ AgentRun Types ============

export type AgentRunStatus =
  | 'queued'
  | 'running'
  | 'stopping'
  | 'completing'
  | 'completed'
  | 'stopped'
  | 'failed'
  | 'interrupted'
  | 'waiting'

export type AgentRunMode = 'send' | 'edit' | 'regenerate' | 'non_stream'

/** One pending ask_user interaction question shown to the user. */
export interface AskUserQuestion {
  id: string
  question: string
  options?: string[]
  required?: boolean
}

export interface AgentRunStatusOut {
  id: string
  agent_id: string
  conversation_id: string
  mode: AgentRunMode
  status: AgentRunStatus
  source_message_id?: string | null
  canonical_message_id?: string | null
  canonical_version_number?: number | null
  canonical_version_count?: number | null
  active_round_id?: string | null
  error_code?: string | null
  error_message?: string | null
  started_at?: string | null
  finished_at?: string | null
  pending_tool_call_id?: string | null
  pending_tool_name?: string | null
  pending_tool_input?: Record<string, unknown> | null
}

export interface AgentRunSnapshot {
  run_id: string
  message_id?: string | null
  stream_epoch: string
  through_sequence: number
  text?: string
  reasoning?: string
  parts?: Array<Record<string, unknown>>
}

/** Structured answer payload for a pending ask_user interaction. */
export interface AgentRunAnswerInput {
  tool_call_id: string
  answers: Record<string, unknown>
  /** Explicitly decline every question; answers must then be empty. */
  skipped?: boolean
}

export type AgentRunAnswerPayload = Omit<AgentRunAnswerInput, 'tool_call_id'>
export interface AgentRunStartOut {
  run_id: string
  conversation_id: string
  user_message_id: string
  status: AgentRunStatus
  stream_url: string
}

export interface AgentRunEventOut {
  run_id: string
  sequence: number
  timestamp: string
  round_id?: string | null
  message_id?: string | null
  type: string
  payload: Record<string, unknown>
}

export type MessageRole = 'system' | 'user' | 'assistant' | 'tool'
export type MessageRoundRole = 'user_input' | 'assistant_final' | 'assistant_step' | 'tool_result'
export type MessageRoundStatus = 'completed' | 'output_truncated' | 'max_iterations_reached' | 'manually_stopped' | 'error'

export interface MessageRoundStep {
  id: string
  role: MessageRole
  content: string
  tool_calls?: Record<string, unknown>[] | null
  tool_call_id?: string | null
  tool_name?: string | null
  reasoning_content?: string | null
  model_used?: string | null
  token_usage?: {
    prompt: number
    completion: number
    cache_read?: number
    cache_creation?: number
    total_input?: number
  } | null
  duration_ms?: number | null
  is_manually_stopped?: boolean
  rag_context?: Record<string, unknown>[] | null
  created_at: string
  round_id?: string | null
  round_index?: number
  round_role?: MessageRoundRole | null
  is_round_canonical?: boolean
  iteration_index?: number | null
  round_status?: MessageRoundStatus | null
}

export interface Message {
  id: string
  conversation_id: string
  role: MessageRole
  content: string
  // Attachments (for user messages)
  images?: Array<{ asset_id?: string | null; asset_ref?: string | null; type: string; url: string }> | null
  file_urls?: Array<{ asset_id?: string | null; filename: string; url: string; size: number; mime_type: string }> | null
  // Tool calls
  tool_calls?: Record<string, unknown>[] | null
  tool_call_id?: string | null
  tool_name?: string | null
  // Reasoning (Chain of Thought)
  reasoning_content?: string | null
  // Metadata
  model_used?: string | null
  token_usage?: {
    prompt: number
    completion: number
    cache_read?: number
    cache_creation?: number
    total_input?: number
  } | null
  duration_ms?: number | null
  is_manually_stopped?: boolean
  rag_context?: Record<string, unknown>[] | null
  created_at: string
  round_id?: string | null
  round_index?: number
  round_role?: MessageRoundRole | null
  is_round_canonical?: boolean
  iteration_index?: number | null
  round_status?: MessageRoundStatus | null
  /** Associated AgentRun ID when recorded for this canonical assistant message. */
  run_id?: string | null
  /** Terminal failure error code/type persisted with the failed run. */
  error_code?: string | null
  /** Terminal failure reason persisted with the failed run. */
  error_message?: string | null
  /** Full operator diagnostic detail (present only on admin / agent log surfaces). */
  error_detail?: string | null
  steps?: MessageRoundStep[] | null
  compression_events?: Array<{ timestamp: string; payload: Record<string, unknown> }> | null
  // Version fields
  parent_id?: string | null
  branch_parent_id?: string | null
  is_active?: boolean
  version_number?: number
  version_count?: number
  versions?: MessageVersion[] | null
}

export interface MessageVersion {
  id: string
  version_number: number
  is_active: boolean
  content: string
  created_at: string
}

export interface ConversationWithMessages extends Conversation {
  active_run_id?: string | null
  messages: Message[]
}

export interface ConversationState {
  updated_at: string
  active_run_id: string | null
}

// ============ Chat Types ============

export interface WorkflowAssetRef {
  workflow_run_id: string
  ref: string
}

export interface ChatImageContent {
  asset_id?: string | null
  asset_ref?: string | null
  type: 'image_url'
  url: string
}

export interface ChatFileContent {
  filename: string
  content: string
  mime_type: string
  size: number
  truncated: boolean
  original_length?: number | null
}

/** File URL for backend file parsing and injection into {{fileContent}} */
export interface ChatFileUrl {
  asset_id?: string | null
  asset_ref?: string | null
  filename: string
  url: string
  size: number
  mime_type: string
}

export interface HistoryToolCall {
  id: string
  name: string
  arguments: Record<string, unknown> | string
}

export interface HistoryMessage {
  role: 'user' | 'assistant' | 'tool'
  content: string
  reasoning_content?: string | null
  tool_calls?: HistoryToolCall[] | null
  tool_call_id?: string | null
  tool_name?: string | null
  round_id?: string | null
  round_index?: number
  round_role?: MessageRoundRole | null
  is_round_canonical?: boolean
  iteration_index?: number | null
  round_status?: MessageRoundStatus | null
}

export interface ChatRequest {
  message: string
  images?: ChatImageContent[]
  /** @deprecated Use file_urls instead */
  files?: ChatFileContent[]
  /** File URLs for backend to parse and inject into {{fileContent}} */
  file_urls?: ChatFileUrl[]
  /** Durable IDs uploaded through Agent file variables, separate from URL values. */
  variable_asset_ids?: string[]
  /** Asset refs from workflow runs, authorized and imported into this conversation. */
  workflow_asset_refs?: WorkflowAssetRef[]
  conversation_id?: string | null
  variables?: Record<string, unknown>
  /** Override conversation history for version switching / regeneration */
  history_override?: HistoryMessage[] | null
}

export interface ChatResponse {
  conversation_id: string
  message: Message
  usage?: { prompt_tokens: number; completion_tokens: number; total_tokens: number } | null
}

// SSE Event Types
export type SSEEventType =
  | 'snapshot'
  | 'resync_required'
  | 'message_start'
  | 'content_delta'
  | 'reasoning_start'
  | 'reasoning_delta'
  | 'reasoning_end'
  | 'tool_call'
  | 'tool_result'
  | 'tool_progress'
  | 'media_result'
  | 'rag_start'
  | 'rag_context'
  | 'compression_start'
  | 'compression_end'
  | 'output_truncated'
  | 'iteration_cap_reached'
  | 'message_end'
  | 'error'

export interface SSEMessageStart {
  conversation_id: string
  message_id: string
  user_message_id?: string
}

export interface SSEContentDelta {
  delta: string
}

export interface SSERagContext {
  query?: string
  contexts: Array<{
    citation_id?: string
    kb_id: string
    kb_name: string
    document_id: string
    document_name: string
    content: string
    score: number
  }>
}

export interface SSEMessageEnd {
  usage: {
    prompt_tokens: number
    completion_tokens: number
    total_tokens: number
    cache_read_tokens?: number
    cache_creation_tokens?: number
    total_input_tokens?: number
  }
  timing?: {
    first_token_ms: number | null
    duration_ms: number
    tokens_per_second: number | null
  }
}

export interface SSEIterationCapReached {
  content?: string
}

export interface SSEError {
  code: number
  msg: string
  quota_type?: string
}

export interface SSEToolCall {
  tool_call_id: string
  tool_name: string
  tool_display_name?: string
  arguments: Record<string, unknown>
}

export interface SSEToolResult {
  tool_call_id: string
  tool_name: string
  tool_display_name?: string
  result: string
  is_error?: boolean
}

/** Server-reported progress for a tool call that is still running. */
export interface SSEToolProgress {
  tool_call_id: string
  tool_name: string
  progress: number
  total?: number | null
  message?: string | null
}

export interface SSEMediaResult {
  kind: 'media.image' | 'media.video'
  success: boolean
  prompt: string
  model?: string | null
  model_ref?: string | null
  images?: Array<{
    image: {
      url?: string | null
      base64?: string | null
      file_path?: string | null
      width?: number | null
      height?: number | null
      duration?: number | null
      format?: string
    }
    revised_prompt?: string | null
    seed?: number | null
  }>
  task_id?: string | null
  status?: string
  progress?: number | null
  video?: {
    url?: string | null
    base64?: string | null
    file_path?: string | null
    duration?: number | null
    width?: number | null
    height?: number | null
    format?: string
  } | null
  estimated_time?: number | null
  requires_polling?: boolean
  poll_interval_ms?: number
  poll_timeout_s?: number
  error?: string | null
}

export interface AgentVideoGenerationStatus {
  kind: 'media.video'
  success: boolean
  prompt: string
  model?: string | null
  model_ref?: string | null
  task_id?: string | null
  status: string
  progress?: number | null
  video?: {
    url?: string | null
    base64?: string | null
    file_path?: string | null
    duration?: number | null
    width?: number | null
    height?: number | null
    format?: string
  } | null
  estimated_time?: number | null
  requires_polling?: boolean
  poll_interval_ms?: number
  poll_timeout_s?: number
  error?: string | null
}

// ============ Agent API ============

export const agentsApi = {
  /**
   * 获取 Agent 列表
   */
  getAgents: async (params: AgentQueryParams = {}): Promise<PageData<AgentListItem>> => {
    const { page = 1, pageSize = 20, search, status, visibility, teamId, ownOnly } = params
    const queryParams = new URLSearchParams()
    queryParams.append('page', String(page))
    queryParams.append('page_size', String(pageSize))
    if (search) queryParams.append('keyword', search)
    if (status) queryParams.append('status', status)
    if (visibility) queryParams.append('visibility', visibility)
    if (teamId) queryParams.append('team_id', teamId)
    if (ownOnly) queryParams.append('own_only', 'true')
    return api.get<PageData<AgentListItem>>(`/agents?${queryParams.toString()}`)
  },

  /**
   * 获取单个 Agent
   */
  getAgent: async (id: string): Promise<Agent> => {
    return api.get<Agent>(`/agents/${id}`)
  },

  /**
   * 创建 Agent
   */
  createAgent: async (data: AgentCreateInput): Promise<Agent> => {
    return api.post<Agent>('/agents', data)
  },

  /**
   * 更新 Agent
   */
  updateAgent: async (id: string, data: AgentUpdateInput): Promise<Agent> => {
    return api.put<Agent>(`/agents/${id}`, data)
  },

  /**
   * 删除 Agent
   */
  deleteAgent: async (id: string): Promise<void> => {
    return api.delete<void>(`/agents/${id}`)
  },

  /**
   * 发布 Agent
   */
  publishAgent: async (id: string): Promise<Agent> => {
    return api.post<Agent>(`/agents/${id}/publish`)
  },

  /**
   * 取消发布 Agent
   */
  unpublishAgent: async (id: string): Promise<Agent> => {
    return api.post<Agent>(`/agents/${id}/unpublish`)
  },

  /**
   * 复制 Agent
   */
  duplicateAgent: async (id: string): Promise<Agent> => {
    return api.post<Agent>(`/agents/${id}/duplicate`)
  },

  // ============ Conversation API ============

  /**
   * 获取 Agent 的编排日志对话列表（当前用户在该 Agent 下的全部对话，含 API Key 来源）
   */
  getAgentLogConversations: async (
    agentId: string,
    params: AgentConversationQueryParams = {}
  ): Promise<PageData<ConversationListItem>> => {
    const { page = 1, pageSize = 20, search, createdAfter, createdBefore, sortBy, apiKeyId } = params
    const queryParams = new URLSearchParams()
    queryParams.append('page', String(page))
    queryParams.append('page_size', String(pageSize))
    if (search) queryParams.append('search', search)
    if (createdAfter) queryParams.append('created_after', createdAfter)
    if (createdBefore) queryParams.append('created_before', createdBefore)
    if (sortBy) queryParams.append('sort_by', sortBy)
    if (apiKeyId) queryParams.append('api_key_id', apiKeyId)
    return api.get<PageData<ConversationListItem>>(
      `/agents/${agentId}/logs/conversations?${queryParams.toString()}`
    )
  },

  /**
   * 获取编排日志中的对话详情（含消息）
   */
  getAgentLogConversation: async (
    agentId: string,
    conversationId: string
  ): Promise<ConversationWithMessages> => {
    return api.get<ConversationWithMessages>(
      `/agents/${agentId}/logs/conversations/${conversationId}`
    )
  },

  /**
   * 删除编排日志中的对话
   */
  deleteAgentLogConversation: async (agentId: string, conversationId: string): Promise<void> => {
    return api.delete<void>(`/agents/${agentId}/logs/conversations/${conversationId}`)
  },

  /**
   * 获取对话详情（含消息），仅限非 API Key 来源的平台对话
   */
  getConversation: async (conversationId: string): Promise<ConversationWithMessages> => {
    return api.get<ConversationWithMessages>(`/agents/conversations/${conversationId}`)
  },

  getConversationState: (conversationId: string): Promise<ConversationState> =>
    api.get(`/agents/conversations/${conversationId}/state`, { silent: true, skipAuthRedirect: true }),

  /**
   * 更新对话
   */
  updateConversation: async (
    conversationId: string,
    data: ConversationUpdateInput
  ): Promise<Conversation> => {
    return api.patch<Conversation>(`/agents/conversations/${conversationId}`, data)
  },

  /**
   * 删除对话
   */
  deleteConversation: async (conversationId: string): Promise<void> => {
    return api.delete<void>(`/agents/conversations/${conversationId}`)
  },

  /**
   * 删除消息
   */
  deleteMessage: async (agentId: string, conversationId: string, messageId: string): Promise<void> => {
    return api.delete<void>(`/agents/${agentId}/conversations/${conversationId}/messages/${messageId}`)
  },

  // ============ Message Version API ============

  /**
   * 获取消息的所有版本
   */
  getMessageVersions: async (agentId: string, messageId: string): Promise<MessageVersion[]> => {
    return api.get<MessageVersion[]>(`/agents/${agentId}/messages/${messageId}/versions`)
  },

  /**
   * 切换消息版本
   */
  switchMessageVersion: async (agentId: string, messageId: string, versionId: string): Promise<Message> => {
    return api.post<Message>(`/agents/${agentId}/messages/${messageId}/switch-version`, {
      version_id: versionId,
    })
  },

  /**
   * 重新生成消息（流式 SSE）
   */
  regenerateStream: (
    agentId: string,
    messageId: string,
    variables?: Record<string, unknown>
  ): { stream: Promise<Response>; abort: () => void } => {
    const controller = new AbortController()
    const token = typeof window !== 'undefined' ? localStorage.getItem('access_token') : null

    const stream = fetch(`${API_BASE_URL}/agents/${agentId}/messages/${messageId}/regenerate`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: JSON.stringify({ variables }),
      signal: controller.signal,
    })

    return {
      stream,
      abort: () => controller.abort(),
    }
  },

  /**
   * 编辑用户消息并重新生成后续回复（流式 SSE）
   */
  editMessageStream: (
    agentId: string,
    messageId: string,
    content: string
  ): { stream: Promise<Response>; abort: () => void } => {
    const controller = new AbortController()
    const token = typeof window !== 'undefined' ? localStorage.getItem('access_token') : null

    const stream = fetch(`${API_BASE_URL}/agents/${agentId}/messages/${messageId}/edit/stream`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: JSON.stringify({ content }),
      signal: controller.signal,
    })

    return {
      stream,
      abort: () => controller.abort(),
    }
  },

  // ============ Chat API ============

  /**
   * 发送消息（非流式）
   */
  chat: async (agentId: string, data: ChatRequest): Promise<ChatResponse> => {
    return api.post<ChatResponse>(`/agents/${agentId}/chat`, data)
  },

  /**
   * 发送消息（流式 SSE）
   * 返回一个 ReadableStream，调用方需要自行处理 SSE 事件
   */
  chatStream: (agentId: string, data: ChatRequest): { stream: Promise<Response>; abort: () => void } => {
    const controller = new AbortController()
    const token = typeof window !== 'undefined' ? localStorage.getItem('access_token') : null
    
    const stream = fetch(`${API_BASE_URL}/agents/${agentId}/chat/stream`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: JSON.stringify(data),
      signal: controller.signal,
    })

    return {
      stream,
      abort: () => controller.abort(),
    }
  },
  /** Queue a durable AgentRun and return its reconnectable identity. */
  startRun: async (agentId: string, data: ChatRequest): Promise<AgentRunStartOut> => {
    return api.post<AgentRunStartOut>(`/agents/${agentId}/chat/runs`, data)
  },

  /** Subscribe to the active conversation status feed. */
  streamConversationFeed: (
    agentId: string,
  ): { stream: Promise<Response>; abort: () => void } => {
    const controller = new AbortController()
    const token = typeof window !== 'undefined' ? localStorage.getItem('access_token') : null
    const stream = fetch(`${API_BASE_URL}/agents/${agentId}/conversations/feed`, {
      headers: {
        Accept: 'text/event-stream',
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      signal: controller.signal,
    })
    return { stream, abort: () => controller.abort() }
  },

  /** Subscribe to replayed and live events for a durable AgentRun. */
  streamRun: (
    agentId: string,
    runId: string,
    afterSequence = 0,
    knownSequence = 0,
    streamEpoch?: string,
  ): { stream: Promise<Response>; abort: () => void } => {
    const controller = new AbortController()
    const token = typeof window !== 'undefined' ? localStorage.getItem('access_token') : null
    const stream = fetch(
      `${API_BASE_URL}/agents/${agentId}/chat/runs/${runId}/stream?after_sequence=${afterSequence}${knownSequence > 0 ? `&known_sequence=${knownSequence}` : ''}${streamEpoch ? `&stream_epoch=${encodeURIComponent(streamEpoch)}` : ''}`,
      {
        headers: {
          Accept: 'text/event-stream',
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        signal: controller.signal,
      },
    )

    return {
      stream,
      abort: () => controller.abort(),
    }
  },

  getRunSnapshot: async (
    agentId: string,
    runId: string,
  ): Promise<AgentRunSnapshot> => {
    return api.get<AgentRunSnapshot>(
      `/agents/${agentId}/chat/runs/${runId}/snapshot`
    )
  },

  /** Submit one structured answer set for a waiting ask_user run. */
  postRunAnswer: async (
    agentId: string,
    runId: string,
    body: AgentRunAnswerInput
  ): Promise<AgentRunStatusOut> => {
    return api.post<AgentRunStatusOut>(
      `/agents/${agentId}/chat/runs/${runId}/answers`,
      body
    )
  },

  getVideoGenerationStatus: async (
    agentId: string,
    taskId: string
  ): Promise<AgentVideoGenerationStatus> => {
    const queryParams = new URLSearchParams({ task_id: taskId })
    return api.get<AgentVideoGenerationStatus>(
      `/agents/${agentId}/media/video-status?${queryParams.toString()}`
    )
  },
}

// ============ SSE Parser Utility ============

export interface SSEEvent {
  event: SSEEventType
  data: unknown
}

/**
 * 解析 SSE 流
 */
export async function* parseSSEStream(response: Response): AsyncGenerator<SSEEvent> {
  const reader = response.body?.getReader()
  if (!reader) return

  const decoder = new TextDecoder()
  let buffer = ''
  // Track event/data across chunks to handle TCP splitting
  let currentEvent: SSEEventType | null = null
  let currentDataLines: string[] = []

  const flushEvent = (): SSEEvent | null => {
    if (!currentEvent || currentDataLines.length === 0) {
      currentEvent = null
      currentDataLines = []
      return null
    }

    try {
      return {
        event: currentEvent,
        data: JSON.parse(currentDataLines.join('\n')),
      }
    } catch {
      return null
    } finally {
      currentEvent = null
      currentDataLines = []
    }
  }

  const processLine = (rawLine: string): SSEEvent | null => {
    const line = rawLine.endsWith('\r') ? rawLine.slice(0, -1) : rawLine

    if (line.startsWith('event:')) {
      currentEvent = line.slice(6).trim() as SSEEventType
      return null
    }

    if (line.startsWith('data:')) {
      currentDataLines.push(line.slice(5).trimStart())
      return null
    }

    if (line === '') {
      return flushEvent()
    }

    return null
  }

  while (true) {
    const { done, value } = await reader.read()

    if (done) {
      buffer += decoder.decode()
      break
    }

    buffer += decoder.decode(value, { stream: true })
    const lines = buffer.split('\n')
    buffer = lines.pop() || ''

    for (const line of lines) {
      const event = processLine(line)
      if (event) {
        yield event
      }
    }
  }

  if (buffer) {
    for (const line of buffer.split('\n')) {
      const event = processLine(line)
      if (event) {
        yield event
      }
    }
  }

  const finalEvent = flushEvent()
  if (finalEvent) {
    yield finalEvent
  }
}

// ============ Agent Stats Types ============

export interface AgentStatsOverview {
  total_conversations: number
  total_messages: number
  user_messages: number
  assistant_messages: number
  tool_messages: number
  active_users: number
}

export interface AgentStatsTokens {
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
}

export interface AgentStatsPerformance {
  avg_response_time_ms: number
  /** Time-to-first-token distribution; `samples` is 0 when unmeasured. */
  first_token_ms: AgentLatencyPercentiles
}

export interface AgentLatencyPercentiles {
  p50: number
  p95: number
  avg: number
  samples: number
}

export interface AgentRunHealth {
  completed: number
  failed: number
  stopped: number
  /** Worker-loss crashes; terminal, so they count toward `total`. */
  interrupted: number
  /**
   * Runs whose status this build does not recognise (a value written by
   * another release). Counted separately rather than folded into a bucket.
   */
  unrecognised: number
  /**
   * Non-terminal runs only (queued, running, stopping, completing, waiting);
   * excluded from `total` and the rate.
   */
  in_flight: number
  /** Terminal runs only (completed + failed + stopped + interrupted). */
  total: number
  /** completed / total, or 0 when there are no terminal runs. */
  success_rate: number
}

export interface AgentInterventions {
  steer: number
  stop: number
  follow_up: number
  total: number
}

export interface AgentStatsTools {
  tool_call_count: number
}

export interface AgentStats {
  period: string
  overview: AgentStatsOverview
  tokens: AgentStatsTokens
  performance: AgentStatsPerformance
  tools: AgentStatsTools
  /** Execution outcomes from `agent_runs`, not per-answer round status. */
  health: AgentRunHealth
  interventions: AgentInterventions
}

export interface AgentTrendDataPoint {
  timestamp: string
  label: string
  conversations: number
  messages: number
  tokens: number
  avg_response_time_ms: number
  /** Null when the bucket has no measured first-token samples. */
  first_token_p50_ms: number | null
  /** Null when the bucket has no measured first-token samples. */
  first_token_p95_ms: number | null
}

export interface AgentTrends {
  period: string
  granularity: string
  data: AgentTrendDataPoint[]
}

export interface ToolUsageItem {
  /** Internal tool identifier, e.g. "web_search". */
  name: string
  /** Localized label from the agent's tool configuration; equals `name` when unresolved. */
  display_name: string
  count: number
}

export interface AgentToolUsage {
  period: string
  tools: ToolUsageItem[]
  total_calls: number
}

// ============ Agent Stats API ============

export const agentStatsApi = {
  /**
   * 获取 Agent 统计概览
   */
  getStats: async (agentId: string, period: string = '7d'): Promise<AgentStats> => {
    return api.get<AgentStats>(`/agents/${agentId}/stats?period=${period}`)
  },

  /**
   * 获取 Agent 趋势数据（用于图表）
   */
  getTrends: async (agentId: string, period: string = '7d'): Promise<AgentTrends> => {
    return api.get<AgentTrends>(`/agents/${agentId}/stats/trends?period=${period}`)
  },

  /**
   * 获取工具使用统计
   */
  getToolUsage: async (agentId: string, period: string = '7d'): Promise<AgentToolUsage> => {
    return api.get<AgentToolUsage>(`/agents/${agentId}/stats/tool-usage?period=${period}`)
  },
}

// ============ Admin Conversation Types ============

export interface AdminConversationListItem extends ConversationListItem {
  user_id?: string
  user_name?: string | null
}

export interface AdminConversationWithMessages extends ConversationWithMessages {
  user_id?: string
  user_name?: string | null
}

export interface ConversationStats {
  total_conversations: number
  total_messages: number
  active_users: number
  conversations_by_agent: Array<{
    agent_id: string
    agent_name: string
    agent_icon?: string | null
    count: number
  }>
}

export interface ConversationTrends {
  period: string
  data: Array<{
    date: string
    conversations: number
    messages: number
    tokens: number
    prompt_tokens?: number
    completion_tokens?: number
    cache_read_tokens?: number
    cache_creation_tokens?: number
    cache_hit_rate?: number | null
    users?: Record<string, {
      name: string
      conversations: number
      tokens: number
    }>
  }>
}

export interface AdminConversationQueryParams {
  api_key_id?: string
  team_id?: string[]
  agent_id?: string[]
  user_id?: string[]
  search?: string
  untitled_only?: boolean
  page?: number
  pageSize?: number
}

// ============ Admin Conversation API ============

export const conversationsApi = {
  /**
   * 获取所有对话列表（管理员）
   */
  listAll: async (
    params: AdminConversationQueryParams = {}
  ): Promise<PageData<AdminConversationListItem>> => {
    const { page = 1, pageSize = 20, team_id, agent_id, user_id, search, untitled_only, api_key_id } = params
    const queryParams = new URLSearchParams()
    queryParams.append('page', String(page))
    queryParams.append('page_size', String(pageSize))
    team_id?.forEach((value) => queryParams.append('team_id', value))
    agent_id?.forEach((value) => queryParams.append('agent_id', value))
    user_id?.forEach((value) => queryParams.append('user_id', value))
    if (search) queryParams.append('search', search)
    if (api_key_id) queryParams.append('api_key_id', api_key_id)
    if (untitled_only) queryParams.append('untitled_only', 'true')
    return api.get<PageData<AdminConversationListItem>>(
      `/conversations?${queryParams.toString()}`
    )
  },

  /**
   * 获取对话统计数据
   */
  getStats: async (teamId?: string, ownOnly?: boolean): Promise<ConversationStats> => {
    const queryParams = new URLSearchParams()
    if (teamId) queryParams.append('team_id', teamId)
    if (ownOnly !== undefined) queryParams.append('own_only', String(ownOnly))
    const query = queryParams.toString()
    return api.get<ConversationStats>(`/conversations/stats${query ? `?${query}` : ''}`)
  },

  /**
   * 获取对话趋势数据
   */
  getTrends: async (teamId?: string, period: '7d' | '30d' = '7d', ownOnly?: boolean): Promise<ConversationTrends> => {
    const queryParams = new URLSearchParams()
    if (teamId) queryParams.append('team_id', teamId)
    queryParams.append('period', period)
    if (ownOnly !== undefined) queryParams.append('own_only', String(ownOnly))
    return api.get<ConversationTrends>(`/conversations/stats/trends?${queryParams.toString()}`)
  },


  /**
   * 获取对话详情（管理员）
   */
  getDetail: async (conversationId: string): Promise<AdminConversationWithMessages> => {
    return api.get<AdminConversationWithMessages>(`/conversations/${conversationId}`)
  },

  /**
   * 删除对话（管理员）
   */
  delete: async (conversationId: string): Promise<void> => {
    return api.delete<void>(`/conversations/${conversationId}`)
  },

  /**
   * 批量删除对话（管理员）
   */
  batchDelete: async (ids: string[]): Promise<{ deleted_count: number; ids: string[] }> => {
    const queryParams = new URLSearchParams()
    ids.forEach((id) => queryParams.append('ids', id))
    return api.delete<{ deleted_count: number; ids: string[] }>(
      `/conversations?${queryParams.toString()}`
    )
  },
}

// ============ Public Agent Types ============

export interface PublicAgent {
  id: string
  name: string
  description?: string | null
  icon?: string | null
  avatar_url?: string | null
  opening_message?: string | null
  suggested_questions: string[]
  powered_by_text?: string | null
  variables: VariableDefinition[]
  input_modalities: string[]
  enable_attachments: boolean
  attachment_config?: AttachmentConfig | null
  hide_tool_calls: boolean
  hide_message_actions: boolean
  enable_citations: boolean
  hide_reasoning: boolean
  hide_artifact_list: boolean
  embed_config?: Record<string, unknown> | null
  created_by?: CreatorInfo | null
}

// ============ Public Agent API (No Auth Required) ============


export const publicAgentsApi = {
  /**
   * 获取 Agent 信息（可选认证）
   * - 已登录：返回用户有权限访问的 Agent
   * - 未登录：仅返回公开发布的 Agent
   */
  getPublicAgent: async (id: string): Promise<PublicAgent> => {
    const token = typeof window !== 'undefined' ? localStorage.getItem('access_token') : null
    
    const response = await fetch(`${API_BASE_URL}/agents/${id}/public`, {
      headers: {
        'Content-Type': 'application/json',
        ...(token && { Authorization: `Bearer ${token}` }),
      },
    })
    
    if (!response.ok) {
      const error = await response.json().catch(() => ({}))
      throw new ApiError(response.status, resolvePublicApiErrorMessage(response.status, error.msg), error.data)
    }
    
    const data = await response.json()
    return data.data
  },

  /**
   * 获取用户与该 Agent 的对话列表
   */
  getConversations: async (agentId: string, params: { page?: number; pageSize?: number } = {}): Promise<PageData<ConversationListItem>> => {
    const token = typeof window !== 'undefined' ? localStorage.getItem('access_token') : null
    const { page = 1, pageSize = 50 } = params
    
    const response = await fetch(`${API_BASE_URL}/agents/${agentId}/conversations?page=${page}&page_size=${pageSize}&exclude_external=true`, {
      headers: {
        'Content-Type': 'application/json',
        ...(token && { Authorization: `Bearer ${token}` }),
      },
      cache: 'no-store',
    })
    
    if (!response.ok) {
      const error = await response.json().catch(() => ({}))
      throw new ApiError(response.status, resolvePublicApiErrorMessage(response.status, error.msg), error.data)
    }
    
    const data = await response.json()
    return data.data
  },

  /**
   * 获取对话详情（含消息）
   */
  getConversation: async (conversationId: string): Promise<ConversationWithMessages> => {
    const token = typeof window !== 'undefined' ? localStorage.getItem('access_token') : null
    
    const response = await fetch(`${API_BASE_URL}/agents/conversations/${conversationId}?exclude_external=true`, {
      headers: {
        'Content-Type': 'application/json',
        ...(token && { Authorization: `Bearer ${token}` }),
      },
      cache: 'no-store',
    })
    
    if (!response.ok) {
      const error = await response.json().catch(() => ({}))
      throw new ApiError(response.status, resolvePublicApiErrorMessage(response.status, error.msg), error.data)
    }
    
    const data = await response.json()
    return data.data
  },

  /**
   * 删除对话
   */
  deleteConversation: async (conversationId: string): Promise<void> => {
    const token = typeof window !== 'undefined' ? localStorage.getItem('access_token') : null

    const response = await fetch(`${API_BASE_URL}/agents/conversations/${conversationId}`, {
      method: 'DELETE',
      headers: {
        'Content-Type': 'application/json',
        ...(token && { Authorization: `Bearer ${token}` }),
      },
    })

    if (!response.ok) {
      const error = await response.json().catch(() => ({}))
      throw new ApiError(response.status, resolvePublicApiErrorMessage(response.status, error.msg), error.data)
    }
  },

  /**
   * 更新对话
   */
  updateConversation: async (
    conversationId: string,
    data: ConversationUpdateInput
  ): Promise<Conversation> => {
    const token = typeof window !== 'undefined' ? localStorage.getItem('access_token') : null

    const response = await fetch(`${API_BASE_URL}/agents/conversations/${conversationId}`, {
      method: 'PATCH',
      headers: {
        'Content-Type': 'application/json',
        ...(token && { Authorization: `Bearer ${token}` }),
      },
      body: JSON.stringify(data),
    })

    if (!response.ok) {
      const error = await response.json().catch(() => ({}))
      throw new ApiError(response.status, resolvePublicApiErrorMessage(response.status, error.msg), error.data)
    }

    const result = await response.json()
    return result.data
  },

  /**
   * 公开聊天流（需要登录）
   */
  chatStream: (agentId: string, data: ChatRequest): { stream: Promise<Response>; abort: () => void } => {
    const controller = new AbortController()
    const token = typeof window !== 'undefined' ? localStorage.getItem('access_token') : null

    const stream = fetch(`${API_BASE_URL}/agents/${agentId}/chat/stream`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(token && { Authorization: `Bearer ${token}` }),
      },
      body: JSON.stringify(data),
      signal: controller.signal,
    })

    return {
      stream,
      abort: () => controller.abort(),
    }
  },


  // ============ AgentRun API ============

  /**
   * Get durable run status.
   */
  getRunStatus: async (agentId: string, runId: string): Promise<AgentRunStatusOut> => {
    return api.get<AgentRunStatusOut>(`/agents/${agentId}/chat/runs/${runId}`)
  },

  getRunSnapshot: async (agentId: string, runId: string): Promise<AgentRunSnapshot> => {
    return api.get<AgentRunSnapshot>(`/agents/${agentId}/chat/runs/${runId}/snapshot`)
  },

  /**
   * Replay buffered run events after a sequence.
   */
  getRunEvents: async (
    agentId: string,
    runId: string,
    afterSequence = 0
  ): Promise<AgentRunEventOut[]> => {
    return api.get<AgentRunEventOut[]>(
      `/agents/${agentId}/chat/runs/${runId}/events?after_sequence=${afterSequence}`
    )
  },

  /**
   * Queue steering / follow-up for a running agent.
   */
  postRunInput: async (
    agentId: string,
    runId: string,
    body: { delivery: 'steer' | 'follow_up' | 'auto'; content?: string; request_id?: string }
  ): Promise<AgentRunStatusOut> => {
    return api.post<AgentRunStatusOut>(
      `/agents/${agentId}/chat/runs/${runId}/inputs`,
      body
    )
  },

  /**
   * Submit one structured answer set for a waiting ask_user run.
   */
  postRunAnswer: async (
    agentId: string,
    runId: string,
    body: AgentRunAnswerInput
  ): Promise<AgentRunStatusOut> => {
    return api.post<AgentRunStatusOut>(
      `/agents/${agentId}/chat/runs/${runId}/answers`,
      body
    )
  },

  /**
   * Cooperative stop: server marks the run stopping and the worker cancels.
   */
  stopRun: async (agentId: string, runId: string): Promise<AgentRunStatusOut> => {
    return api.post<AgentRunStatusOut>(`/agents/${agentId}/chat/runs/${runId}/stop`)
  },
}
