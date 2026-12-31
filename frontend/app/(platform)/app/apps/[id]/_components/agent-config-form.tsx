'use client'

import * as React from 'react'
import { useTranslations } from '@/lib/i18n'
import { useTeam } from '@/contexts/team-context'
import { teamModelsApi, knowledgeBasesApi, type Agent, type TeamModel, type KnowledgeBase } from '@/lib/api'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { FieldError } from '@/components/ui/field'
import { ProviderIcon, ProviderLabel } from '@/components/model-provider'
import { normalizeValidationErrors, clearValidationError } from '@/lib/validation'
import {
  Select,
  SelectContent,
  SelectEmpty,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'

interface AgentConfigFormProps {
  agent: Agent
  onSubmit: (data: Partial<Agent>) => Promise<void>
}

export function AgentConfigForm({ agent, onSubmit }: AgentConfigFormProps) {
  const t = useTranslations('agents')
  const { currentTeam } = useTeam()
  
  // Form state
  const [name, setName] = React.useState(agent.name)
  const [description, setDescription] = React.useState(agent.description || '')
  const [icon, setIcon] = React.useState(agent.icon || '')
  const [modelId, setModelId] = React.useState<string | null>(agent.model_id || null)
  const [systemPrompt, setSystemPrompt] = React.useState(agent.system_prompt || '')
  const [openingMessage, setOpeningMessage] = React.useState(agent.opening_message || '')
  const [suggestedQuestions, setSuggestedQuestions] = React.useState<string[]>(agent.suggested_questions || [])
  const [visibility, setVisibility] = React.useState(agent.visibility)
  const [enableMemory, setEnableMemory] = React.useState(agent.enable_memory ?? false)
  const [maxMemoriesPerRetrieval, setMaxMemoriesPerRetrieval] = React.useState(
    agent.memory_config?.max_memories_per_retrieval || 10
  )
  const [autoExtract, setAutoExtract] = React.useState(
    agent.memory_config?.auto_extract !== false
  )
  const [importanceThreshold] = React.useState<'low' | 'medium' | 'high'>(
    agent.memory_config?.importance_threshold || 'medium'
  )
  const [fieldErrors, setFieldErrors] = React.useState<Record<string, string>>({})
  const [teamChatModels, setTeamChatModels] = React.useState<TeamModel[]>([])
  const [knowledgeBases, setKnowledgeBases] = React.useState<KnowledgeBase[]>([])
  const [isLoadingModels, setIsLoadingModels] = React.useState(false)
  const [enableCitations, setEnableCitations] = React.useState(agent.enable_citations ?? false)
  
  // Load models and knowledge bases
  React.useEffect(() => {
    const loadData = async () => {
      if (!currentTeam) return
      
      setIsLoadingModels(true)
      try {
        const [models, kbs] = await Promise.all([
          teamModelsApi.getTeamModels(currentTeam.id, 'chat'),
          knowledgeBasesApi.getKnowledgeBases(),
        ])
        setTeamChatModels(models.filter(m => m.is_enabled))
        setKnowledgeBases(kbs.items.filter(kb => kb.team.id === currentTeam.id))
      } catch {
        // Ignore errors
      } finally {
        setIsLoadingModels(false)
      }
    }
    void loadData()
  }, [currentTeam])
  
  // Get selected model name
  const selectedModelName = React.useMemo(() => {
    if (!modelId) return null
    const tm = teamChatModels.find(m => m.id === modelId)
    if (tm) return tm.model.name
    if (agent.model?.name) return agent.model.name
    return null
  }, [modelId, teamChatModels, agent])

  const selectedModel = React.useMemo(
    () => teamChatModels.find((tm) => tm.id === modelId)?.model ?? agent.model ?? null,
    [modelId, teamChatModels, agent.model],
  )
  
  // Handle form submit
  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setFieldErrors({})
    try {
      await onSubmit({
        name,
        description: description || null,
        icon: icon || null,
        model_id: modelId,
        system_prompt: systemPrompt || null,
        opening_message: openingMessage || null,
        suggested_questions: suggestedQuestions.filter(q => q.trim()),
        visibility,
        enable_citations: enableCitations,
        enable_memory: enableMemory,
        memory_config: enableMemory ? {
          max_memories_per_retrieval: maxMemoriesPerRetrieval,
          auto_extract: autoExtract,
          importance_threshold: importanceThreshold,
        } : null,
      })
    } catch (error: unknown) {
      const errors = normalizeValidationErrors(error)
      if (Object.keys(errors).length > 0) {
        setFieldErrors(errors)
      }
    } finally {
      // done
    }
  }
  // Handle suggested questions
  const handleSuggestedQuestionsChange = (value: string) => {
    setSuggestedQuestions(value.split('\n').filter(q => q.trim()))
  }
  
  return (
    <form id="agent-config-form" onSubmit={handleSubmit}>
      <Tabs defaultValue="basic" className="w-full">
        <TabsList className="mb-4">
          <TabsTrigger value="basic">{t('settings.tabs.basic')}</TabsTrigger>
          <TabsTrigger value="prompt">{t('settings.tabs.prompt')}</TabsTrigger>
          <TabsTrigger value="model">{t('settings.tabs.model')}</TabsTrigger>
          <TabsTrigger value="memory">{t('settings.tabs.memory')}</TabsTrigger>
          <TabsTrigger value="kb">{t('settings.tabs.kb')}</TabsTrigger>
        </TabsList>
        
        {/* Basic Settings */}
        <TabsContent value="basic">
          <Card>
            <CardHeader>
              <CardTitle>{t('settings.basicInfo')}</CardTitle>
              <CardDescription>{t('settings.basicInfoDesc')}</CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="grid grid-cols-2 gap-4">
                <div className="space-y-2">
                  <Label htmlFor="name">{t('name')}</Label>
                  <Input
                    id="name"
                    value={name}
                    onChange={(e) => {
                      setName(e.target.value)
                      setFieldErrors((prev) => clearValidationError(prev, 'name'))
                    }}
                    placeholder={t('namePlaceholder')}
                    aria-invalid={!!fieldErrors.name}
                  />
                  <FieldError>{fieldErrors.name}</FieldError>
                </div>
                <div className="space-y-2">
                  <Label htmlFor="icon">{t('settings.icon')}</Label>
                  <Input
                    id="icon"
                    value={icon}
                    onChange={(e) => {
                      setIcon(e.target.value)
                      setFieldErrors((prev) => clearValidationError(prev, 'icon'))
                    }}
                    placeholder={t('settings.iconPlaceholder')}
                    aria-invalid={!!fieldErrors.icon}
                  />
                  <FieldError>{fieldErrors.icon}</FieldError>
                </div>
              </div>
              
              <div className="space-y-2">
                <Label htmlFor="description">{t('descriptionLabel')}</Label>
                <Textarea
                  id="description"
                  value={description}
                  onChange={(e) => {
                    setDescription(e.target.value)
                    setFieldErrors((prev) => clearValidationError(prev, 'description'))
                  }}
                  placeholder={t('descriptionPlaceholder')}
                  rows={3}
                  aria-invalid={!!fieldErrors.description}
                />
                <FieldError>{fieldErrors.description}</FieldError>
              </div>
              <div className="flex items-center justify-between gap-4 rounded-md border p-3">
                <div className="space-y-1">
                  <Label htmlFor="enableCitations">{t('settings.enableCitations')}</Label>
                  <p className="text-xs text-muted-foreground">{t('settings.enableCitationsDesc')}</p>
                </div>
                <Switch id="enableCitations" checked={enableCitations} onCheckedChange={setEnableCitations} />
              </div>
              <div className="space-y-2">
                <Label htmlFor="visibility">{t('visibility')}</Label>
                <Select value={visibility} onValueChange={(v) => setVisibility(v as typeof visibility)}>
                  <SelectTrigger id="visibility" className="w-full">
                    <SelectValue>{visibility === 'team' ? t('visibilityTeam') : t('visibilityPrivate')}</SelectValue>
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="private">{t('visibilityPrivate')}</SelectItem>
                    <SelectItem value="team">{t('visibilityTeam')}</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              
              <div className="space-y-2">
                <Label htmlFor="openingMessage">{t('openingMessage')}</Label>
                <Textarea
                  id="openingMessage"
                  value={openingMessage}
                  onChange={(e) => {
                    setOpeningMessage(e.target.value)
                    setFieldErrors((prev) => clearValidationError(prev, 'opening_message'))
                  }}
                  placeholder={t('openingMessagePlaceholder')}
                  rows={2}
                  aria-invalid={!!fieldErrors.opening_message}
                />
                <FieldError>{fieldErrors.opening_message}</FieldError>
              </div>
              <div className="space-y-2">
                <Label htmlFor="suggestedQuestions">{t('suggestedQuestions')}</Label>
                <Textarea
                  id="suggestedQuestions"
                  value={suggestedQuestions.join('\n')}
                  onChange={(e) => handleSuggestedQuestionsChange(e.target.value)}
                  placeholder={t('settings.suggestedQuestionsPlaceholder')}
                  rows={3}
                />
                <p className="text-xs text-muted-foreground">{t('suggestedQuestionsHint')}</p>
              </div>
            </CardContent>
          </Card>
        </TabsContent>
        
        {/* Prompt Settings */}
        <TabsContent value="prompt">
          <Card>
            <CardHeader>
              <CardTitle>{t('systemPrompt')}</CardTitle>
              <CardDescription>{t('settings.promptDesc')}</CardDescription>
            </CardHeader>
            <CardContent className="space-y-6">
              <div>
                <Textarea
                  id="systemPrompt"
                  value={systemPrompt}
                  onChange={(e) => setSystemPrompt(e.target.value)}
                  placeholder={t('systemPromptPlaceholder')}
                  rows={15}
                  className="font-mono text-sm"
                />
                <p className="text-xs text-muted-foreground mt-2">
                  {t('settings.variableHint')}
                </p>
              </div>

            </CardContent>
          </Card>
        </TabsContent>
        
        {/* Model Settings */}
        <TabsContent value="model">
          <Card>
            <CardHeader>
              <CardTitle>{t('settings.modelConfig')}</CardTitle>
              <CardDescription>{t('settings.modelConfigDesc')}</CardDescription>
            </CardHeader>
            <CardContent className="space-y-6">
              <div className="space-y-2">
                <Label htmlFor="model">{t('model')}</Label>
                <Select 
                  value={modelId ?? undefined} 
                  onValueChange={setModelId}
                  disabled={isLoadingModels}
                >
                  <SelectTrigger id="model" className="w-full">
                    <SelectValue>
                      {selectedModel ? (
                        <span className="flex min-w-0 items-center gap-2">
                          <ProviderIcon
                            provider={selectedModel.provider}
                            label={selectedModel.provider_display_name || selectedModel.provider}
                            modelId={selectedModel.model_id}
                            size={14}
                          />
                          <span className="truncate">{selectedModelName}</span>
                          <ProviderLabel
                            provider={selectedModel.provider}
                            displayName={selectedModel.provider_display_name}
                            modelId={selectedModel.model_id}
                            size={12}
                            showIcon={false}
                            className="text-xs text-muted-foreground"
                          />
                        </span>
                      ) : (
                        selectedModelName || t('selectModel')
                      )}
                    </SelectValue>
                  </SelectTrigger>
                  <SelectContent>
                    {teamChatModels.length > 0 ? (
                      teamChatModels.map((tm) => (
                        <SelectItem key={tm.id} value={tm.id}>
                          <span className="flex min-w-0 items-center gap-2">
                            <span className="truncate">{tm.model.name}</span>
                            <ProviderLabel
                              provider={tm.model.provider}
                              displayName={tm.model.provider_display_name}
                              modelId={tm.model.model_id}
                              size={12}
                              className="text-xs text-muted-foreground"
                            />
                          </span>
                        </SelectItem>
                      ))
                    ) : (
                      <SelectEmpty>{t('noModels')}</SelectEmpty>
                    )}
                  </SelectContent>
                </Select>
                <p className="text-xs text-muted-foreground">
                  {t('settings.modelParamsHint')}
                </p>
              </div>
            </CardContent>
          </Card>
        </TabsContent>

        {/* Memory Settings */}
        <TabsContent value="memory">
          <Card>
            <CardHeader>
              <CardTitle>{t('settings.memoryConfig')}</CardTitle>
              <CardDescription>{t('settings.memoryConfigDesc')}</CardDescription>
            </CardHeader>
            <CardContent className="space-y-6">
              <div className="flex items-center justify-between space-x-2 rounded-lg border p-4">
                <div className="space-y-0.5">
                  <Label htmlFor="enableMemory" className="text-base">
                    {t('settings.enableMemory')}
                  </Label>
                  <p className="text-sm text-muted-foreground">
                    {t('settings.enableMemoryDesc')}
                  </p>
                </div>
                <Switch
                  id="enableMemory"
                  checked={enableMemory}
                  onCheckedChange={setEnableMemory}
                />
              </div>

              {enableMemory && (
                <>
                  <div className="space-y-2">
                    <Label htmlFor="maxMemoriesPerRetrieval">{t('settings.maxMemoriesPerRetrieval')}</Label>
                    <Input
                      id="maxMemoriesPerRetrieval"
                      type="number"
                      min={1}
                      max={50}
                      value={maxMemoriesPerRetrieval}
                      onChange={(e) => setMaxMemoriesPerRetrieval(Number(e.target.value))}
                    />
                    <p className="text-xs text-muted-foreground">
                      {t('settings.maxMemoriesPerRetrievalDesc')}
                    </p>
                  </div>

                  <div className="flex items-center justify-between space-x-2 rounded-lg border p-4">
                    <div className="space-y-0.5">
                      <Label htmlFor="autoExtract" className="text-base">
                        {t('settings.autoExtract')}
                      </Label>
                      <p className="text-sm text-muted-foreground">
                        {t('settings.autoExtractDesc')}
                      </p>
                    </div>
                    <Switch
                      id="autoExtract"
                      checked={autoExtract}
                      onCheckedChange={setAutoExtract}
                    />
                  </div>
                </>
              )}
            </CardContent>
          </Card>
        </TabsContent>

        {/* Knowledge Base Settings */}
        <TabsContent value="kb">
          <Card>
            <CardHeader>
              <CardTitle>{t('knowledgeBases')}</CardTitle>
              <CardDescription>{t('knowledgeBasesHint')}</CardDescription>
            </CardHeader>
            <CardContent>
              {knowledgeBases.length > 0 ? (
                <div className="space-y-2">
                  {knowledgeBases.map((kb) => {
                    const isConnected = agent.knowledge_bases.some(akb => akb.knowledge_base.id === kb.id)
                    return (
                      <div 
                        key={kb.id} 
                        className={`flex items-center justify-between p-3 rounded-lg border ${isConnected ? 'bg-primary/5 border-primary/20' : ''}`}
                      >
                        <div>
                          <div className="font-medium">{kb.name}</div>
                          {kb.description && (
                            <p className="text-sm text-muted-foreground">{kb.description}</p>
                          )}
                        </div>
                        <span className="text-sm text-muted-foreground">
                          {t('settings.documents', { count: kb.document_count })}
                        </span>
                      </div>
                    )
                  })}
                  <p className="text-xs text-muted-foreground mt-2">
                    {t('settings.kbComingSoon')}
                  </p>
                </div>
              ) : (
                <p className="text-muted-foreground">{t('noKnowledgeBasesSelected')}</p>
              )}
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>
    </form>
  )
}
