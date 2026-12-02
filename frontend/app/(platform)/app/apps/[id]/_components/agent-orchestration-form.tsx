'use client'

import * as React from 'react'
import { useTranslations, useLocale } from '@/lib/i18n'
import { useTeam } from '@/contexts/team-context'
import {
  Sparkles,
  HelpCircle,
  ChevronRight,
  Database,
  Wrench,
  FileUp,
  Brain,
  ImageIcon,
  Clapperboard,
  MessageSquare,
} from 'lucide-react'
import {
  teamModelsApi,
  knowledgeBasesApi,
  type Agent,
  type KnowledgeBase,
  type TeamModel,
  type ToolConfig,
  type VariableDefinition,
  type AgentKnowledgeBaseConfig,
  type RAGMode,
  type AttachmentConfig,
  type PromptGenerateContext,
  type ImageGenerationConfig,
  type VideoGenerationConfig,
  type ContextCompressionConfig,
} from '@/lib/api'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Switch } from '@/components/ui/switch'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from '@/components/ui/tooltip'
import { VariableEditor, AddVariableButton, createNewVariable } from './variable-editor'
import { KnowledgeBaseSelector, AddKnowledgeBaseButton } from './knowledge-base-selector'
import { ToolSelector, AddToolButton, useTools } from './tool-selector'
import { PromptEditor } from './prompt-editor'
import { PromptGenerateDialog } from '@/components/ai-elements/prompt-generate-dialog'
import { ProviderLabel } from '@/components/model-provider'

interface ConfigCardProps {
  icon: React.ElementType
  iconColor?: string
  title: string
  tooltip?: string
  action?: React.ReactNode
  badge?: React.ReactNode
  children: React.ReactNode
  className?: string
  collapsed?: boolean
  onToggle?: () => void
  'data-testid'?: string
}

function ConfigCard({
  icon: Icon,
  iconColor = 'text-muted-foreground',
  title,
  tooltip,
  action,
  badge,
  children,
  className,
  collapsed,
  onToggle,
  'data-testid': testId,
}: ConfigCardProps) {
  return (
    <div data-testid={testId} className={cn('rounded-xl bg-muted overflow-hidden', className)}>
      <div
        className={cn(
          'flex items-center gap-3 px-4 py-2.5 min-h-[44px]',
          onToggle && 'cursor-pointer transition-colors'
        )}
        onClick={onToggle}
      >
        <div className={cn('shrink-0', iconColor)}>
          <Icon className="h-4 w-4" />
        </div>
        <div className="flex items-center gap-2 flex-1 min-w-0">
          <span className="font-medium text-sm">{title}</span>
          {tooltip && (
            <Tooltip>
              <TooltipTrigger onClick={(e) => e.stopPropagation()}>
                <HelpCircle className="h-3.5 w-3.5 text-muted-foreground" />
              </TooltipTrigger>
              <TooltipContent>
                <p className="max-w-xs text-xs">{tooltip}</p>
              </TooltipContent>
            </Tooltip>
          )}
          {badge}
        </div>
        <div className="flex items-center gap-2" onClick={(e) => e.stopPropagation()}>
          {action}
          {onToggle && (
            <ChevronRight
              className={cn(
                'h-4 w-4 text-muted-foreground transition-transform',
                !collapsed && 'rotate-90'
              )}
            />
          )}
        </div>
      </div>
      {!collapsed && <div className="px-4 pb-4">{children}</div>}
    </div>
  )
}

const DEFAULT_IMAGE_GENERATION_CONFIG: ImageGenerationConfig = {
  default_model_ref: null,
  default_width: 1024,
  default_height: 1024,
  max_images: 4,
  allow_reference_images: true,
  allowed_providers: [],
  require_confirmation: false,
}

const DEFAULT_VIDEO_GENERATION_CONFIG: VideoGenerationConfig = {
  default_model_ref: null,
  default_duration: 5,
  max_duration: 10,
  default_aspect_ratio: '16:9',
  poll_interval_ms: 3000,
  poll_timeout_s: 120,
  allowed_providers: [],
  require_confirmation: false,
}

const DEFAULT_MEDIA_MODEL_VALUE = '__default__'

const DEFAULT_CONTEXT_COMPRESSION_CONFIG: ContextCompressionConfig = {
  enabled: true,
  summary_max_tokens: 1000,
  emit_sse_events: true,
}

function getMediaModelOptionLabel(teamModel: TeamModel) {
  return teamModel?.model?.name ?? ''
}

function getMediaModelSelectLabel(
  modelRef: string | null,
  teamModels: TeamModel[],
  defaultLabel: string
) {
  if (!modelRef) {
    return defaultLabel
  }

  const matchedModel = teamModels.find((teamModel) => teamModel.model.id === modelRef)
  return matchedModel ? getMediaModelOptionLabel(matchedModel) : modelRef
}

interface AgentOrchestrationFormProps {
  agent: Agent
  onUpdate: (data: Partial<Agent> & { knowledge_base_configs?: AgentKnowledgeBaseConfig[]; rag_mode?: RAGMode }) => void
  canUpdate?: boolean
}

export function AgentOrchestrationForm({
  agent,
  onUpdate,
  canUpdate = true,
}: AgentOrchestrationFormProps) {
  const t = useTranslations('agents.orchestration')
  const locale = useLocale()
  const { currentTeam } = useTeam()

  // Form state
  const [systemPrompt, setSystemPrompt] = React.useState(
    agent.system_prompt || ''
  )
  const [variables, setVariables] = React.useState<VariableDefinition[]>(
    agent.variables || []
  )
  const [variableEditingIndex, setVariableEditingIndex] = React.useState<number | null>(null)
  const [isNewVariable, setIsNewVariable] = React.useState(false)
  const [knowledgeBaseConfigs, setKnowledgeBaseConfigs] = React.useState<AgentKnowledgeBaseConfig[]>(
    agent.knowledge_bases.map(akb => ({
      knowledge_base_id: akb.knowledge_base.id,
      retrieval_top_k: akb.retrieval_top_k,
      score_threshold: akb.score_threshold,
      search_mode: akb.search_mode || 'hybrid',
    }))
  )
  const [toolsConfig, setToolsConfig] = React.useState<ToolConfig[]>(
    agent.tools_config || []
  )
  const [enableAttachments, setEnableAttachments] = React.useState(agent.enable_attachments || false)
  const [enableUserInputRequest, setEnableUserInputRequest] = React.useState(
    agent.enable_user_input_request || false
  )
  const [enableMemory, setEnableMemory] = React.useState(agent.enable_memory || false)
  const [memoryConfig, setMemoryConfig] = React.useState(
    agent.memory_config || {
      max_memories_per_retrieval: 10,
      auto_extract: true,
      importance_threshold: 'medium' as const,
    }
  )
  const [enableImageGeneration, setEnableImageGeneration] = React.useState(
    agent.enable_image_generation || false
  )
  const [imageGenerationConfig, setImageGenerationConfig] = React.useState<ImageGenerationConfig>(
    agent.image_generation_config || DEFAULT_IMAGE_GENERATION_CONFIG
  )
  const [enableVideoGeneration, setEnableVideoGeneration] = React.useState(
    agent.enable_video_generation || false
  )
  const [videoGenerationConfig, setVideoGenerationConfig] = React.useState<VideoGenerationConfig>(
    agent.video_generation_config || DEFAULT_VIDEO_GENERATION_CONFIG
  )
  const [attachmentConfig, setAttachmentConfig] = React.useState<AttachmentConfig>(
    agent.attachment_config || {
      max_file_size: 10 * 1024 * 1024,
      max_files: 5,
      allowed_extensions: ['.pdf', '.docx', '.doc', '.pptx', '.ppt', '.xlsx', '.xls', '.txt', '.md', '.csv', '.json', '.html'],
    }
  )
  const [ragMode, setRagMode] = React.useState<RAGMode>(agent.knowledge_bases.length > 0 ? agent.rag_mode || 'agentic' : 'off')
  const [compressionConfig, setCompressionConfig] = React.useState<ContextCompressionConfig>({
    ...DEFAULT_CONTEXT_COMPRESSION_CONFIG,
    ...(agent.context_compression_config || {}),
  })

  // Sync state with agent prop when it changes
  React.useEffect(() => {
    setSystemPrompt(agent.system_prompt || '')
    setVariables(agent.variables || [])
    setKnowledgeBaseConfigs(
      agent.knowledge_bases.map(akb => ({
        knowledge_base_id: akb.knowledge_base.id,
        retrieval_top_k: akb.retrieval_top_k,
        score_threshold: akb.score_threshold,
        search_mode: akb.search_mode || 'hybrid',
      }))
    )
    setToolsConfig(agent.tools_config || [])
    setEnableAttachments(agent.enable_attachments || false)
    setEnableUserInputRequest(agent.enable_user_input_request || false)
    setEnableMemory(agent.enable_memory || false)
    setMemoryConfig(
      agent.memory_config || {
        max_memories_per_retrieval: 10,
        auto_extract: true,
        importance_threshold: 'medium' as const,
      }
    )
    setEnableImageGeneration(agent.enable_image_generation || false)
    setImageGenerationConfig(
      agent.image_generation_config || DEFAULT_IMAGE_GENERATION_CONFIG
    )
    setEnableVideoGeneration(agent.enable_video_generation || false)
    setVideoGenerationConfig(
      agent.video_generation_config || DEFAULT_VIDEO_GENERATION_CONFIG
    )
    setAttachmentConfig(
      agent.attachment_config || {
        max_file_size: 10 * 1024 * 1024,
        max_files: 5,
        allowed_extensions: ['.pdf', '.docx', '.doc', '.pptx', '.ppt', '.xlsx', '.xls', '.txt', '.md', '.csv', '.json', '.html'],
      }
    )
    setRagMode(agent.knowledge_bases.length > 0 ? agent.rag_mode || 'agentic' : 'off')
    setCompressionConfig({
      ...DEFAULT_CONTEXT_COMPRESSION_CONFIG,
      ...(agent.context_compression_config || {}),
    })
  }, [agent])

  // Collapsed states
  const [variablesCollapsed, setVariablesCollapsed] = React.useState(true)
  const [kbCollapsed, setKbCollapsed] = React.useState(true)
  const [toolsCollapsed, setToolsCollapsed] = React.useState(true)
  const [attachmentsCollapsed, setAttachmentsCollapsed] = React.useState(true)
  const [userInputCollapsed, setUserInputCollapsed] = React.useState(true)
  const [memoryCollapsed, setMemoryCollapsed] = React.useState(true)
  const [compressionCollapsed, setCompressionCollapsed] = React.useState(true)
  const [imageGenerationCollapsed, setImageGenerationCollapsed] = React.useState(true)
  const [videoGenerationCollapsed, setVideoGenerationCollapsed] = React.useState(true)

  // Prompt generate dialog state
  const [showPromptGenerator, setShowPromptGenerator] = React.useState(false)

  // Data loading
  const [knowledgeBases, setKnowledgeBases] = React.useState<KnowledgeBase[]>([])
  const [imageModels, setImageModels] = React.useState<TeamModel[]>([])
  const [videoModels, setVideoModels] = React.useState<TeamModel[]>([])
  const { tools: availableTools } = useTools()
  const imageDefaultModelLabel = getMediaModelSelectLabel(
    imageGenerationConfig.default_model_ref ?? null,
    imageModels,
    t('imageGeneration.defaultModel')
  )
  const videoDefaultModelLabel = getMediaModelSelectLabel(
    videoGenerationConfig.default_model_ref ?? null,
    videoModels,
    t('videoGeneration.defaultModel')
  )

  // Load knowledge bases and media models
  React.useEffect(() => {
    const loadData = async () => {
      if (!currentTeam) return

      try {
        const [kbs, imageTeamModels, videoTeamModels] = await Promise.all([
          knowledgeBasesApi.getKnowledgeBases({ teamId: currentTeam.id, includeShared: true }),
          teamModelsApi.getTeamModels(currentTeam.id, 'text_to_image'),
          teamModelsApi.getTeamModels(currentTeam.id, 'text_to_video'),
        ])
        setKnowledgeBases(kbs.items)
        setImageModels(imageTeamModels)
        setVideoModels(videoTeamModels)
      } catch {
        // Ignore errors
      }
    }
    loadData()
  }, [currentTeam])

  const effectiveRagMode: RAGMode = knowledgeBaseConfigs.length > 0 ? ragMode : 'off'

  // Update parent when values change
  React.useEffect(() => {
    onUpdate({
      system_prompt: systemPrompt || null,
      tools_config: toolsConfig,
      variables: variables,
      knowledge_base_configs: knowledgeBaseConfigs,
      enable_attachments: enableAttachments,
      enable_user_input_request: enableUserInputRequest,
      enable_memory: enableMemory,
      memory_config: enableMemory ? memoryConfig : null,
      enable_image_generation: enableImageGeneration,
      image_generation_config: enableImageGeneration ? imageGenerationConfig : null,
      enable_video_generation: enableVideoGeneration,
      video_generation_config: enableVideoGeneration ? videoGenerationConfig : null,
      attachment_config: enableAttachments ? attachmentConfig : null,
      context_compression_config: compressionConfig,
      rag_mode: effectiveRagMode,
    })
  }, [systemPrompt, toolsConfig, variables, knowledgeBaseConfigs, enableAttachments, enableUserInputRequest, enableMemory, memoryConfig, compressionConfig, enableImageGeneration, imageGenerationConfig, enableVideoGeneration, videoGenerationConfig, attachmentConfig, effectiveRagMode, onUpdate])

  // Character count for prompt
  const promptLength = systemPrompt.length

  // Build context for prompt generator
  const promptGenerateContext: PromptGenerateContext = React.useMemo(() => ({
    agent_name: agent.name,
    agent_description: agent.description,
    tools: toolsConfig.map((tc) => {
      const tool = availableTools.find(
        (t) =>
          (tc.type === 'builtin' && t.name === tc.name) ||
          (tc.type === 'custom' && t.id === tc.tool_id) ||
          (tc.type === 'mcp' && t.id === tc.server_id) ||
          (tc.type === 'skill' && t.id === tc.skill_id)
      )
      return {
        ...tc,
        name: tc.name || tool?.name,
        display_name: tool?.display_name ?? tc.name ?? undefined,
        description: tool?.description ?? undefined,
      }
    }).filter((t) => t.name || t.tool_id || t.server_id || t.skill_id),
    knowledge_bases: knowledgeBases
      .filter((kb) =>
        knowledgeBaseConfigs.some((c) => c.knowledge_base_id === kb.id)
      )
      .map((kb) => ({
        name: kb.name,
        description: kb.description ?? undefined,
        config: knowledgeBaseConfigs.find((c) => c.knowledge_base_id === kb.id)!,
      })),
    variables,
    rag_mode: effectiveRagMode,
    capabilities: {
      enable_attachments: enableAttachments,
      attachment_config: enableAttachments ? attachmentConfig : null,
      enable_user_input_request: enableUserInputRequest,
      enable_citations: agent.enable_citations,
      enable_memory: enableMemory,
      memory_config: enableMemory ? memoryConfig : null,
      enable_image_generation: enableImageGeneration,
      image_generation_config: enableImageGeneration ? imageGenerationConfig : null,
      enable_video_generation: enableVideoGeneration,
      video_generation_config: enableVideoGeneration ? videoGenerationConfig : null,
    },
  }), [agent.name, agent.description, agent.enable_citations, toolsConfig, availableTools, knowledgeBases, knowledgeBaseConfigs, variables, effectiveRagMode, enableAttachments, attachmentConfig, enableUserInputRequest, enableMemory, memoryConfig, enableImageGeneration, imageGenerationConfig, enableVideoGeneration, videoGenerationConfig])

  return (
    <div className="space-y-3">
      {/* Prompt Generate Dialog */}
      <PromptGenerateDialog
        open={showPromptGenerator}
        onOpenChange={setShowPromptGenerator}
        context={promptGenerateContext}
        onApply={(generatedPrompt) => {
          setSystemPrompt(generatedPrompt)
        }}
        language={locale as 'en' | 'zh'}
      />

      {/* Prompt Section - Always expanded, highlighted */}
      <div data-testid="agent-prompt-section" className="rounded-xl bg-linear-to-br from-primary/5 to-primary/10 border border-primary/20 overflow-hidden">
        <div className="flex items-center justify-between px-4 py-3">
          <div className="flex items-center gap-2">
            <Sparkles className="h-4 w-4 text-primary" />
            <span className="font-medium text-sm">{t('prompt.title')}</span>
            <Tooltip>
              <TooltipTrigger>
                <HelpCircle className="h-3.5 w-3.5 text-muted-foreground" />
              </TooltipTrigger>
              <TooltipContent>
                <p className="max-w-xs text-xs">{t('prompt.tooltip')}</p>
              </TooltipContent>
            </Tooltip>
          </div>
          {canUpdate && (
            <Button
              data-testid="agent-prompt-ai-generate"
              variant="ghost"
              size="sm"
              className="h-7 text-xs gap-1.5 cursor-pointer bg-violet-500/10 text-violet-600 hover:bg-violet-500/20 hover:text-violet-700 dark:text-violet-400 dark:hover:text-violet-300"
              onClick={() => setShowPromptGenerator(true)}
            >
              <Sparkles className="h-3 w-3" />
              {t('prompt.aiGenerate')}
            </Button>
          )}
        </div>
        <div className="px-4 pb-4">
          <PromptEditor
            value={systemPrompt}
            onChange={setSystemPrompt}
            variables={variables}
            onAddVariable={(name, type) => {
              const newVar = createNewVariable(type, variables, [
                t('variables.defaultOptions.option1'),
                t('variables.defaultOptions.option2'),
              ])
              newVar.name = name
              newVar.label = name
              setVariables([...variables, newVar])
            }}
            placeholder={t('prompt.placeholder')}
            enableFileUpload={enableAttachments}
            readOnly={!canUpdate}
          />
          <div className="flex items-center justify-between mt-3 pt-3 border-t border-primary/10">
            <span className="text-xs text-muted-foreground">
              {t('prompt.variableHint')}
            </span>
            <span className="text-xs text-muted-foreground tabular-nums">
              {t('prompt.charCount', { count: promptLength })}
            </span>
          </div>
        </div>
      </div>

      {/* Variables Section */}
      <ConfigCard
        data-testid="agent-variables-section"
        icon={FileUp}
        iconColor="text-blue-500"
        title={t('variables.title')}
        tooltip={t('variables.tooltip')}
        badge={
          variables.length > 0 && (
            <span className="text-xs text-muted-foreground">
              {t('variables.requiredCount', { required: variables.filter(v => v.required).length, total: variables.length })}
            </span>
          )
        }
        action={
          canUpdate ? (
            <AddVariableButton
              onAdd={(type) => {
                const newVar = createNewVariable(type, variables, [
                  t('variables.defaultOptions.option1'),
                  t('variables.defaultOptions.option2'),
                ])
                const newVariables = [...variables, newVar]
                setVariables(newVariables)
                setVariableEditingIndex(newVariables.length - 1)
                setIsNewVariable(true)
                setVariablesCollapsed(false)
              }}
            />
          ) : null
        }
        collapsed={variablesCollapsed}
        onToggle={() => setVariablesCollapsed(!variablesCollapsed)}
      >
        <VariableEditor
          variables={variables}
          onChange={setVariables}
          editingIndex={variableEditingIndex}
          onEditingIndexChange={(index) => {
            setVariableEditingIndex(index)
            if (index === null) setIsNewVariable(false)
          }}
          isNewVariable={isNewVariable}
          readOnly={!canUpdate}
        />
      </ConfigCard>

      {/* Knowledge Base Section */}
      <ConfigCard
        data-testid="agent-kb-section"
        icon={Database}
        iconColor="text-emerald-500"
        title={t('knowledgeBase.title')}
        tooltip={t('knowledgeBase.tooltip')}
        badge={
          knowledgeBaseConfigs.length > 0 && (
            <span className="text-xs text-muted-foreground">
              {t('knowledgeBase.linkedCount', { count: knowledgeBaseConfigs.length })}
            </span>
          )
        }
        action={
          canUpdate ? (
            <div className="flex items-center gap-2">
              {/* RAG Mode Selection */}
              {knowledgeBaseConfigs.length > 0 && (
                <Select value={ragMode} onValueChange={(value) => setRagMode(value as RAGMode)}>
                  <SelectTrigger size="xs" className="text-xs w-[120px] gap-1 px-2 bg-background">
                    <SelectValue>
                      {ragMode === 'agentic' && t('knowledgeBase.ragMode.agenticShort')}
                      {ragMode === 'auto' && t('knowledgeBase.ragMode.autoShort')}
                      {ragMode === 'off' && t('knowledgeBase.ragMode.offShort')}
                    </SelectValue>
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="agentic">{t('knowledgeBase.ragMode.agentic')}</SelectItem>
                    <SelectItem value="auto">{t('knowledgeBase.ragMode.auto')}</SelectItem>
                    <SelectItem value="off">{t('knowledgeBase.ragMode.off')}</SelectItem>
                  </SelectContent>
                </Select>
              )}
              <AddKnowledgeBaseButton
                knowledgeBases={knowledgeBases}
                selectedIds={knowledgeBaseConfigs.map(c => c.knowledge_base_id)}
                onAdd={(kb) => {
                  const newConfig: AgentKnowledgeBaseConfig = {
                    knowledge_base_id: kb.id,
                    retrieval_top_k: 3,
                    score_threshold: 0.3,
                    search_mode: 'hybrid',
                  }
                  setKnowledgeBaseConfigs([...knowledgeBaseConfigs, newConfig])
                  setKbCollapsed(false)
                }}
              />
            </div>
          ) : null
        }
        collapsed={kbCollapsed}
        onToggle={() => setKbCollapsed(!kbCollapsed)}
      >
        <KnowledgeBaseSelector
          configs={knowledgeBaseConfigs}
          availableKnowledgeBases={knowledgeBases}
          onChange={(configs) => {
            setKnowledgeBaseConfigs(configs)
            if (configs.length === 0) setRagMode('off')
          }}
          readOnly={!canUpdate}
        />
      </ConfigCard>

      {/* Tools Section */}
      <ConfigCard
        data-testid="agent-tools-section"
        icon={Wrench}
        iconColor="text-orange-500"
        title={t('tools.title')}
        tooltip={t('tools.tooltip')}
        badge={
          toolsConfig.length > 0 && (
            <span className="text-xs text-muted-foreground">
              {t('tools.enabledCount', { count: toolsConfig.length })}
            </span>
          )
        }
        action={
          canUpdate ? (
            <AddToolButton
              availableTools={availableTools}
              selectedToolNames={toolsConfig
                .filter(c => c.type === 'builtin')
                .map(c => c.name || '')
                .filter(Boolean)}
              selectedToolIds={toolsConfig
                .filter(c => c.type === 'custom')
                .map(c => c.tool_id)
                .filter(Boolean) as string[]}
              selectedMcpServerIds={toolsConfig
                .filter(c => c.type === 'mcp')
                .map(c => c.server_id)
                .filter(Boolean) as string[]}
              selectedSkillIds={toolsConfig
                .filter(c => c.type === 'skill')
                .map(c => c.skill_id)
                .filter(Boolean) as string[]}
              onAdd={(tool) => {
                let newConfig: ToolConfig
                if (tool.type === 'builtin') {
                  newConfig = { type: 'builtin', name: tool.name }
                } else if (tool.type === 'mcp') {
                  newConfig = { type: 'mcp', server_id: tool.id }
                } else if (tool.type === 'skill') {
                  newConfig = { type: 'skill', skill_id: tool.id, name: tool.name }
                } else {
                  newConfig = { type: 'custom', tool_id: tool.id, name: tool.name }
                }
                setToolsConfig([...toolsConfig, newConfig])
                setToolsCollapsed(false)
              }}
              onRemove={(tool) => {
                setToolsConfig(
                  toolsConfig.filter((c) => {
                    if (c.type === 'builtin' && tool.type === 'builtin') {
                      return c.name !== tool.name
                    }
                    if (c.type === 'mcp' && tool.type === 'mcp') {
                      return c.server_id !== tool.id
                    }
                    if (c.type === 'custom' && tool.type === 'custom') {
                      return c.tool_id !== tool.id
                    }
                    if (c.type === 'skill' && tool.type === 'skill') {
                      return c.skill_id !== tool.id
                    }
                    return true
                  })
                )
              }}
            />
          ) : null
        }
        collapsed={toolsCollapsed}
        onToggle={() => setToolsCollapsed(!toolsCollapsed)}
      >
        <ToolSelector
          toolsConfig={toolsConfig}
          availableTools={availableTools}
          onChange={setToolsConfig}
          readOnly={!canUpdate}
        />
      </ConfigCard>

      {/* Attachments Section */}
      <ConfigCard
        data-testid="agent-attachments-section"
        icon={FileUp}
        iconColor="text-cyan-500"
        title={t('attachments.title')}
        tooltip={t('attachments.tooltip')}
        action={
          canUpdate ? (
            <Switch
              checked={enableAttachments}
              onCheckedChange={setEnableAttachments}
              disabled={!canUpdate}
            />
          ) : null
        }
        collapsed={attachmentsCollapsed}
        onToggle={() => setAttachmentsCollapsed(!attachmentsCollapsed)}
      >
        <div className="space-y-4 py-2">
          <p className="text-xs text-muted-foreground">
            {t('attachments.description')}
          </p>
        </div>
      </ConfigCard>

      {/* User Input Section */}
      <ConfigCard
        data-testid="agent-user-input-section"
        icon={HelpCircle}
        iconColor="text-violet-500"
        title={t('userInput.title')}
        tooltip={t('userInput.tooltip')}
        action={
          canUpdate ? (
            <Switch
              checked={enableUserInputRequest}
              onCheckedChange={setEnableUserInputRequest}
              disabled={!canUpdate}
            />
          ) : null
        }
        collapsed={userInputCollapsed}
        onToggle={() => setUserInputCollapsed(!userInputCollapsed)}
      >
        <div className="py-2">
          <p className="text-xs text-muted-foreground">
            {t('userInput.description')}
          </p>
        </div>
      </ConfigCard>


      {/* Memory Section */}
      <ConfigCard
        data-testid="agent-memory-section"
        icon={Brain}
        iconColor="text-pink-500"
        title={t('memory.title')}
        tooltip={t('memory.tooltip')}
        action={
          canUpdate ? (
            <Switch
              checked={enableMemory}
              onCheckedChange={setEnableMemory}
              disabled={!canUpdate}
            />
          ) : null
        }
        collapsed={memoryCollapsed}
        onToggle={() => setMemoryCollapsed(!memoryCollapsed)}
      >
        <div className="space-y-4 py-2">
          <p className="text-xs text-muted-foreground">
            {t('memory.description')}
          </p>

          {enableMemory && (
            <div className="space-y-4 pt-2 border-t">
              {/* Max Memories Per Retrieval */}
              <div className="space-y-2">
                <Label className="text-xs">{t('memory.maxMemoriesPerRetrieval')}</Label>
                <div className="flex items-center gap-2">
                  <Input
                    type="number"
                    value={memoryConfig.max_memories_per_retrieval}
                    onChange={(e) => {
                      const val = parseInt(e.target.value) || 10
                      setMemoryConfig({
                        ...memoryConfig,
                        max_memories_per_retrieval: Math.min(Math.max(val, 1), 50),
                      })
                    }}
                    className="w-28 h-8 text-sm bg-background"
                    min={1}
                    max={50}
                    step={1}
                    disabled={!canUpdate}
                  />
                  <span className="text-xs text-muted-foreground">{t('memory.memories')}</span>
                </div>
                <p className="text-xs text-muted-foreground">
                  {t('memory.maxMemoriesPerRetrievalHint')}
                </p>
              </div>

              {/* Auto Extract */}
              <div className="flex items-center justify-between p-3 rounded-lg bg-background border">
                <div className="space-y-0.5">
                  <Label className="text-xs font-medium">{t('memory.autoExtract')}</Label>
                  <p className="text-xs text-muted-foreground">
                    {t('memory.autoExtractHint')}
                  </p>
                </div>
                <Switch
                  checked={memoryConfig.auto_extract}
                  onCheckedChange={(checked) => {
                    setMemoryConfig({
                      ...memoryConfig,
                      auto_extract: checked,
                    })
                  }}
                  disabled={!canUpdate}
                />
              </div>
            </div>
          )}
        </div>
      </ConfigCard>

      {/* Context Compression Section */}
      <ConfigCard
        data-testid="agent-compression-section"
        icon={MessageSquare}
        iconColor="text-amber-500"
        title={t('compression.title')}
        tooltip={t('compression.tooltip')}
        action={
          canUpdate ? (
            <Switch
              aria-label={t('compression.title')}
              checked={compressionConfig.enabled}
              onCheckedChange={(checked) => {
                setCompressionConfig({
                  ...compressionConfig,
                  enabled: checked,
                })
              }}
              disabled={!canUpdate}
            />
          ) : null
        }
        collapsed={compressionCollapsed}
        onToggle={() => setCompressionCollapsed(!compressionCollapsed)}
      >
        <div className="space-y-4 py-2">
          <p className="text-xs text-muted-foreground">
            {t('compression.description')}
          </p>

          {compressionConfig.enabled && canUpdate && (
            <div className="space-y-4 pt-2 border-t">
              {/* Summary token budget */}
              <div className="space-y-2">
                <Label htmlFor="compression-summary-max-tokens" className="text-xs">{t('compression.summaryMaxTokens')}</Label>
                <div className="flex items-center gap-2">
                  <Input
                    id="compression-summary-max-tokens"
                    type="number"
                    value={compressionConfig.summary_max_tokens}
                    onChange={(e) => {
                      const val = Number.parseInt(e.target.value, 10)
                      setCompressionConfig({
                        ...compressionConfig,
                        summary_max_tokens: Number.isFinite(val)
                          ? Math.min(Math.max(val, 0), 8000)
                          : DEFAULT_CONTEXT_COMPRESSION_CONFIG.summary_max_tokens,
                      })
                    }}
                    onBlur={() => {
                      setCompressionConfig({
                        ...compressionConfig,
                        summary_max_tokens: Math.min(Math.max(compressionConfig.summary_max_tokens, 128), 8000),
                      })
                    }}
                    className="w-28 h-8 text-sm bg-background"
                    min={128}
                    max={8000}
                    step={128}
                    disabled={!canUpdate}
                  />
                  <span className="text-xs text-muted-foreground">{t('compression.tokens')}</span>
                </div>
                <p className="text-xs text-muted-foreground">
                  {t('compression.summaryMaxTokensHint')}
                </p>
              </div>

              {/* Streaming progress events */}
              <div className="flex items-center justify-between p-3 rounded-lg bg-background border">
                <div className="space-y-0.5">
                  <Label className="text-xs font-medium">{t('compression.emitEvents')}</Label>
                  <p className="text-xs text-muted-foreground">
                    {t('compression.emitEventsHint')}
                  </p>
                </div>
                <Switch
                  aria-label={t('compression.emitEvents')}
                  checked={compressionConfig.emit_sse_events}
                  onCheckedChange={(checked) => {
                    setCompressionConfig({
                      ...compressionConfig,
                      emit_sse_events: checked,
                    })
                  }}
                  disabled={!canUpdate}
                />
              </div>
            </div>
          )}
        </div>
      </ConfigCard>

      {/* Image Generation Section */}
      <ConfigCard
        data-testid="agent-image-generation-section"
        icon={ImageIcon}
        iconColor="text-amber-500"
        title={t('imageGeneration.title')}
        tooltip={t('imageGeneration.tooltip')}
        action={
          canUpdate ? (
            <Switch
              checked={enableImageGeneration}
              onCheckedChange={setEnableImageGeneration}
              disabled={!canUpdate}
            />
          ) : null
        }
        collapsed={imageGenerationCollapsed}
        onToggle={() => setImageGenerationCollapsed(!imageGenerationCollapsed)}
      >
        <div className="space-y-4 py-2">
          <p className="text-xs text-muted-foreground">
            {t('imageGeneration.description')}
          </p>

          {enableImageGeneration && (
            <div className="space-y-4 pt-2 border-t">
              <div className="space-y-2">
                <Label className="text-xs">{t('imageGeneration.defaultModel')}</Label>
                <Select
                  value={imageGenerationConfig.default_model_ref || DEFAULT_MEDIA_MODEL_VALUE}
                  disabled={!canUpdate}
                  onValueChange={(value) => {
                    setImageGenerationConfig({
                      ...imageGenerationConfig,
                      default_model_ref: value === DEFAULT_MEDIA_MODEL_VALUE ? null : value,
                    })
                  }}
                >
                  <SelectTrigger size="sm" className="w-56 text-sm bg-background">
                    <SelectValue>{imageDefaultModelLabel}</SelectValue>
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value={DEFAULT_MEDIA_MODEL_VALUE}>
                      {t('imageGeneration.defaultModel')}
                    </SelectItem>
                    {imageModels.map((teamModel) => (
                      <SelectItem key={teamModel.id} value={teamModel.model.id}>
                        <span className="flex min-w-0 items-center gap-2">
                          <span className="truncate">{getMediaModelOptionLabel(teamModel)}</span>
                          <ProviderLabel
                            provider={teamModel.model.provider}
                            displayName={teamModel.model.provider_display_name}
                            modelId={teamModel.model.model_id}
                            size={12}
                            className="text-xs text-muted-foreground"
                          />
                        </span>
                      </SelectItem>
                    ))}
                    {imageGenerationConfig.default_model_ref &&
                    !imageModels.some((teamModel) => teamModel.model.id === imageGenerationConfig.default_model_ref) ? (
                      <SelectItem value={imageGenerationConfig.default_model_ref}>
                        {imageGenerationConfig.default_model_ref}
                      </SelectItem>
                    ) : null}
                  </SelectContent>
                </Select>
              </div>

              <div className="grid gap-4 sm:grid-cols-2">
                <div className="space-y-2">
                  <Label className="text-xs">{t('imageGeneration.defaultWidth')}</Label>
                  <Input
                    type="number"
                    value={imageGenerationConfig.default_width}
                    onChange={(e) => {
                      const value = parseInt(e.target.value) || 1024
                      setImageGenerationConfig({
                        ...imageGenerationConfig,
                        default_width: Math.min(Math.max(value, 256), 4096),
                      })
                    }}
                    className="h-8 text-sm bg-background"
                    min={256}
                    max={4096}
                    disabled={!canUpdate}
                  />
                </div>
                <div className="space-y-2">
                  <Label className="text-xs">{t('imageGeneration.defaultHeight')}</Label>
                  <Input
                    type="number"
                    value={imageGenerationConfig.default_height}
                    onChange={(e) => {
                      const value = parseInt(e.target.value) || 1024
                      setImageGenerationConfig({
                        ...imageGenerationConfig,
                        default_height: Math.min(Math.max(value, 256), 4096),
                      })
                    }}
                    className="h-8 text-sm bg-background"
                    min={256}
                    max={4096}
                    disabled={!canUpdate}
                  />
                </div>
              </div>

              <div className="space-y-2">
                <Label className="text-xs">{t('imageGeneration.maxImages')}</Label>
                <Input
                  type="number"
                  value={imageGenerationConfig.max_images}
                  onChange={(e) => {
                    const value = parseInt(e.target.value) || 4
                    setImageGenerationConfig({
                      ...imageGenerationConfig,
                      max_images: Math.min(Math.max(value, 1), 10),
                    })
                  }}
                  className="h-8 w-28 text-sm bg-background"
                  min={1}
                  max={10}
                  disabled={!canUpdate}
                />
              </div>

              <div className="flex items-center justify-between rounded-lg border bg-background p-3">
                <div className="space-y-0.5">
                  <Label className="text-xs font-medium">{t('imageGeneration.allowReferenceImages')}</Label>
                  <p className="text-xs text-muted-foreground">
                    {t('imageGeneration.allowReferenceImagesHint')}
                  </p>
                </div>
                <Switch
                  checked={imageGenerationConfig.allow_reference_images}
                  onCheckedChange={(checked) => {
                    setImageGenerationConfig({
                      ...imageGenerationConfig,
                      allow_reference_images: checked,
                    })
                  }}
                  disabled={!canUpdate}
                />
              </div>
            </div>
          )}
        </div>
      </ConfigCard>

      {/* Video Generation Section */}
      <ConfigCard
        data-testid="agent-video-generation-section"
        icon={Clapperboard}
        iconColor="text-rose-500"
        title={t('videoGeneration.title')}
        tooltip={t('videoGeneration.tooltip')}
        action={
          canUpdate ? (
            <Switch
              checked={enableVideoGeneration}
              onCheckedChange={setEnableVideoGeneration}
              disabled={!canUpdate}
            />
          ) : null
        }
        collapsed={videoGenerationCollapsed}
        onToggle={() => setVideoGenerationCollapsed(!videoGenerationCollapsed)}
      >
        <div className="space-y-4 py-2">
          <p className="text-xs text-muted-foreground">
            {t('videoGeneration.description')}
          </p>

          {enableVideoGeneration && (
            <div className="space-y-4 pt-2 border-t">
              <div className="space-y-2">
                <Label className="text-xs">{t('videoGeneration.defaultModel')}</Label>
                <Select
                  value={videoGenerationConfig.default_model_ref || DEFAULT_MEDIA_MODEL_VALUE}
                  disabled={!canUpdate}
                  onValueChange={(value) => {
                    setVideoGenerationConfig({
                      ...videoGenerationConfig,
                      default_model_ref: value === DEFAULT_MEDIA_MODEL_VALUE ? null : value,
                    })
                  }}
                >
                  <SelectTrigger size="sm" className="w-56 text-sm bg-background">
                    <SelectValue>{videoDefaultModelLabel}</SelectValue>
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value={DEFAULT_MEDIA_MODEL_VALUE}>
                      {t('videoGeneration.defaultModel')}
                    </SelectItem>
                    {videoModels.map((teamModel) => (
                      <SelectItem key={teamModel.id} value={teamModel.model.id}>
                        <span className="flex min-w-0 items-center gap-2">
                          <span className="truncate">{getMediaModelOptionLabel(teamModel)}</span>
                          <ProviderLabel
                            provider={teamModel.model.provider}
                            displayName={teamModel.model.provider_display_name}
                            modelId={teamModel.model.model_id}
                            size={12}
                            className="text-xs text-muted-foreground"
                          />
                        </span>
                      </SelectItem>
                    ))}
                    {videoGenerationConfig.default_model_ref &&
                    !videoModels.some((teamModel) => teamModel.model.id === videoGenerationConfig.default_model_ref) ? (
                      <SelectItem value={videoGenerationConfig.default_model_ref}>
                        {videoGenerationConfig.default_model_ref}
                      </SelectItem>
                    ) : null}
                  </SelectContent>
                </Select>
              </div>

              <div className="grid gap-4 sm:grid-cols-2">
                <div className="space-y-2">
                  <Label className="text-xs">{t('videoGeneration.defaultDuration')}</Label>
                  <Input
                    type="number"
                    value={videoGenerationConfig.default_duration}
                    onChange={(e) => {
                      const value = parseFloat(e.target.value) || 5
                      setVideoGenerationConfig({
                        ...videoGenerationConfig,
                        default_duration: Math.min(Math.max(value, 1), 30),
                      })
                    }}
                    className="h-8 text-sm bg-background"
                    min={1}
                    max={30}
                    step={0.5}
                    disabled={!canUpdate}
                  />
                </div>
                <div className="space-y-2">
                  <Label className="text-xs">{t('videoGeneration.maxDuration')}</Label>
                  <Input
                    type="number"
                    value={videoGenerationConfig.max_duration}
                    onChange={(e) => {
                      const value = parseFloat(e.target.value) || 10
                      setVideoGenerationConfig({
                        ...videoGenerationConfig,
                        max_duration: Math.min(Math.max(value, 1), 30),
                      })
                    }}
                    className="h-8 text-sm bg-background"
                    min={1}
                    max={30}
                    step={0.5}
                    disabled={!canUpdate}
                  />
                </div>
              </div>

              <div className="space-y-2">
                <Label className="text-xs">{t('videoGeneration.aspectRatio')}</Label>
                <Select
                  value={videoGenerationConfig.default_aspect_ratio}
                  disabled={!canUpdate}
                  onValueChange={(value) => {
                    setVideoGenerationConfig({
                      ...videoGenerationConfig,
                      default_aspect_ratio: value || '16:9',
                    })
                  }}
                >
                  <SelectTrigger size="sm" className="w-36 text-sm bg-background">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="16:9">16:9</SelectItem>
                    <SelectItem value="9:16">9:16</SelectItem>
                    <SelectItem value="1:1">1:1</SelectItem>
                    <SelectItem value="4:3">4:3</SelectItem>
                    <SelectItem value="21:9">21:9</SelectItem>
                  </SelectContent>
                </Select>
              </div>

              <div className="grid gap-4 sm:grid-cols-2">
                <div className="space-y-2">
                  <Label className="text-xs">{t('videoGeneration.pollInterval')}</Label>
                  <Input
                    type="number"
                    value={videoGenerationConfig.poll_interval_ms}
                    onChange={(e) => {
                      const value = parseInt(e.target.value) || 3000
                      setVideoGenerationConfig({
                        ...videoGenerationConfig,
                        poll_interval_ms: Math.min(Math.max(value, 500), 30000),
                      })
                    }}
                    className="h-8 text-sm bg-background"
                    min={500}
                    max={30000}
                    step={500}
                    disabled={!canUpdate}
                  />
                </div>
                <div className="space-y-2">
                  <Label className="text-xs">{t('videoGeneration.pollTimeout')}</Label>
                  <Input
                    type="number"
                    value={videoGenerationConfig.poll_timeout_s}
                    onChange={(e) => {
                      const value = parseInt(e.target.value) || 120
                      setVideoGenerationConfig({
                        ...videoGenerationConfig,
                        poll_timeout_s: Math.min(Math.max(value, 5), 600),
                      })
                    }}
                    className="h-8 text-sm bg-background"
                    min={5}
                    max={600}
                    step={5}
                    disabled={!canUpdate}
                  />
                </div>
              </div>

            </div>
          )}
        </div>
      </ConfigCard>
    </div>
  )
}
