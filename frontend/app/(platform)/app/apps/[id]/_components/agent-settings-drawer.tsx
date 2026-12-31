'use client'

import * as React from 'react'
import { useTranslations } from '@/lib/i18n'
import { Bot, ChevronDown, AlertCircle } from 'lucide-react'
import { cn } from '@/lib/utils'
import { useTeam } from '@/contexts/team-context'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'
import { Badge } from '@/components/ui/badge'
import { ImageUpload } from '@/components/ui/image-upload'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from '@/components/ui/collapsible'
import { ScrollArea } from '@/components/ui/scroll-area'
import { ProviderIcon, ProviderLabel } from '@/components/model-provider'
import { getProviderTint } from '@/lib/model-provider'
import { teamModelsApi, type Agent, type AgentVisibility, type TeamModel } from '@/lib/api'

interface AgentSettingsDrawerProps {
  agent: Agent
  open: boolean
  onOpenChange: (open: boolean) => void
  name: string
  onNameChange: (name: string) => void
  description: string
  onDescriptionChange: (description: string) => void
  icon: string
  onIconChange: (icon: string) => void
  openingMessage: string
  onOpeningMessageChange: (message: string) => void
  suggestedQuestions: string[]
  onSuggestedQuestionsChange: (questions: string[]) => void
  poweredByText: string
  onPoweredByTextChange: (text: string) => void
  visibility: AgentVisibility
  onVisibilityChange: (visibility: AgentVisibility) => void
  // Model settings
  modelId: string | null
  onModelChange: (modelId: string | null) => void
  maxIterations?: number
  onMaxIterationsChange?: (value: number) => void
  hideToolCalls: boolean
  onHideToolCallsChange: (value: boolean) => void
  hideMessageActions: boolean
  onHideTokenStatsChange: (value: boolean) => void
  enableCitations: boolean
  onEnableCitationsChange: (value: boolean) => void
  hideReasoning: boolean
  onHideReasoningChange: (value: boolean) => void
  hideArtifactList: boolean
  onHideArtifactListChange: (value: boolean) => void
  // Tool-related
  hasToolsEnabled: boolean
  readOnly?: boolean
}

interface SettingsSectionProps {
  title: string
  children: React.ReactNode
  defaultOpen?: boolean
  testid?: string
}

function SettingsSection({ title, children, defaultOpen = true, testid }: SettingsSectionProps) {
  const [isOpen, setIsOpen] = React.useState(defaultOpen)

  return (
    <Collapsible open={isOpen} onOpenChange={setIsOpen}>
      <CollapsibleTrigger data-testid={testid} className="flex items-center justify-between w-full py-2 text-sm font-medium hover:text-foreground text-muted-foreground">
        {title}
        <ChevronDown
          className={cn(
            'h-4 w-4 transition-transform',
            isOpen && 'rotate-180'
          )}
        />
      </CollapsibleTrigger>
      <CollapsibleContent>
        <div className="space-y-4 pt-2 pb-4">{children}</div>
      </CollapsibleContent>
    </Collapsible>
  )
}

export function AgentSettingsDrawer({
  agent,
  open,
  onOpenChange,
  name,
  onNameChange,
  description,
  onDescriptionChange,
  icon,
  onIconChange,
  openingMessage,
  onOpeningMessageChange,
  suggestedQuestions,
  onSuggestedQuestionsChange,
  poweredByText,
  onPoweredByTextChange,
  visibility,
  onVisibilityChange,
  modelId,
  onModelChange,
  hideToolCalls,
  onHideToolCallsChange,
  hideMessageActions,
  onHideTokenStatsChange,
  enableCitations,
  onEnableCitationsChange,
  hideReasoning,
  onHideReasoningChange,
  hideArtifactList,
  onHideArtifactListChange,
  hasToolsEnabled,
  readOnly = false,
}: AgentSettingsDrawerProps) {
  const t = useTranslations('agents')
  const ts = useTranslations('agents.settings')
  const { currentTeam } = useTeam()

  const [teamModels, setTeamModels] = React.useState<TeamModel[]>([])

  // Load models
  React.useEffect(() => {
    const loadModels = async () => {
      if (!currentTeam || !open) return
      try {
        const models = await teamModelsApi.getTeamModels(currentTeam.id, 'chat')
        setTeamModels(models.filter((m) => m.is_enabled))
      } catch {
        // Ignore errors
      }
    }
    void loadModels()
  }, [currentTeam, open])

  // Get selected model info
  const selectedModel = React.useMemo(() => {
    if (!modelId) return agent.model
    const tm = teamModels.find((m) => m.id === modelId)
    return tm?.model || agent.model
  }, [modelId, teamModels, agent.model])

  // Check if model supports function calling
  const modelSupportsFunctionCall = React.useMemo(() => {
    // If we don't have full model info, assume it doesn't support
    // In a real implementation, we'd check model.capabilities.supports_function_call
    return true // Default to true for now
  }, [])

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent className="w-100 sm:w-135 p-0 flex flex-col h-full max-h-screen">
        <SheetHeader className="px-6 pt-6 pb-4 shrink-0">
          <SheetTitle>{ts('title')}</SheetTitle>
          <SheetDescription>{ts('description')}</SheetDescription>
        </SheetHeader>

        <ScrollArea className="flex-1 min-h-0">
          <div className="px-6 space-y-1 pb-6">
            {/* Basic Info Section */}
            <SettingsSection title={ts('basicInfo')}>
              {/* Icon */}
              <div data-testid="settings-icon-upload" className="space-y-1.5">
                <Label className="text-xs">{ts('icon')}</Label>
                <ImageUpload
                  value={icon}
                  onChange={onIconChange}
                  previewSize="lg"
                  category="icons"
                  placeholder={<Bot className="h-8 w-8 text-muted-foreground/50" />}
                  disabled={readOnly}
                />
              </div>

              {/* Name */}
              <div data-testid="settings-name-input" className="space-y-1.5">
                <Label htmlFor="name" className="text-xs">{t('name')}</Label>
                <Input
                  id="name"
                  value={name}
                  onChange={(e) => onNameChange(e.target.value)}
                  placeholder={t('namePlaceholder')}
                  disabled={readOnly}
                />
              </div>

              {/* Description */}
              <div data-testid="settings-description-input" className="space-y-1.5">
                <Label htmlFor="description" className="text-xs">{t('descriptionLabel')}</Label>
                <Textarea
                  id="description"
                  value={description}
                  onChange={(e) => onDescriptionChange(e.target.value)}
                  placeholder={t('descriptionPlaceholder')}
                  rows={2}
                  className="resize-none"
                  disabled={readOnly}
                />
              </div>

              {/* Visibility */}
              <div data-testid="settings-visibility-select" className="space-y-1.5">
                <Label htmlFor="visibility" className="text-xs">{t('visibility')}</Label>
                <Select value={visibility} onValueChange={(v) => v && onVisibilityChange(v as AgentVisibility)} disabled={readOnly}>
                  <SelectTrigger id="visibility">
                    <SelectValue>
                      {visibility === 'private' ? t('visibilityPrivate') : t('visibilityTeam')}
                    </SelectValue>
                  </SelectTrigger>
                  <SelectContent side="bottom" alignItemWithTrigger={false}>
                    <SelectItem value="private">{t('visibilityPrivate')}</SelectItem>
                    <SelectItem value="team">{t('visibilityTeam')}</SelectItem>
                  </SelectContent>
                </Select>
              </div>
            </SettingsSection>

            {/* Model Settings Section */}
            <SettingsSection title={ts('modelConfig')}>
              {/* Model Selector */}
              <div data-testid="settings-model-select" className="space-y-1.5">
                <Label className="text-xs">{t('model')}</Label>
                <DropdownMenu>
                  <DropdownMenuTrigger disabled={readOnly} className="w-full inline-flex items-center justify-between gap-2 whitespace-nowrap rounded-md text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:pointer-events-none disabled:opacity-50 border border-input bg-background shadow-xs hover:bg-accent hover:text-accent-foreground h-9 px-3">
                    {selectedModel ? (
                      <div className="flex items-center gap-2 min-w-0">
                        <div className={cn("w-5 h-5 rounded flex items-center justify-center shrink-0", getProviderTint(selectedModel.provider, selectedModel.model_id))}>
                          <ProviderIcon
                            provider={selectedModel.provider}
                            label={selectedModel.provider_display_name || selectedModel.provider}
                            modelId={selectedModel.model_id}
                            size={13}
                          />
                        </div>
                        <span className="truncate">{selectedModel.name}</span>
                        <ProviderLabel
                          provider={selectedModel.provider}
                          displayName={selectedModel.provider_display_name}
                          modelId={selectedModel.model_id}
                          size={12}
                          showIcon={false}
                          className="max-w-24 text-xs text-muted-foreground"
                        />
                      </div>
                    ) : (
                      <span className="text-muted-foreground">{t('selectModel')}</span>
                    )}
                    <ChevronDown className="h-4 w-4 opacity-50 shrink-0" />
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="start" className="w-[calc(var(--radix-dropdown-menu-trigger-width))]">
                    {teamModels.length > 0 ? (
                      teamModels.map((tm) => (
                        <DropdownMenuItem
                          key={tm.id}
                          onClick={() => onModelChange(tm.id)}
                          className="flex items-center gap-2"
                        >
                          <div className={cn("w-5 h-5 rounded flex items-center justify-center shrink-0", getProviderTint(tm.model.provider, tm.model.model_id))}>
                            <ProviderIcon
                              provider={tm.model.provider}
                              label={tm.model.provider_display_name || tm.model.provider}
                              modelId={tm.model.model_id}
                              size={13}
                            />
                          </div>
                          <div className="flex-1 min-w-0">
                            <div className="truncate">{tm.model.name}</div>
                            <ProviderLabel
                              provider={tm.model.provider}
                              displayName={tm.model.provider_display_name}
                              modelId={tm.model.model_id}
                              size={12}
                              showIcon={false}
                              className="text-xs text-muted-foreground"
                            />
                          </div>
                          {tm.id === modelId && (
                            <Badge variant="outline" className="text-[10px]">
                              {ts('current')}
                            </Badge>
                          )}
                        </DropdownMenuItem>
                      ))
                    ) : (
                      <div className="px-2 py-4 text-center text-sm text-muted-foreground">
                        {t('noModels')}
                      </div>
                    )}
                  </DropdownMenuContent>
                </DropdownMenu>
              </div>

              {/* Tool Call Warning */}
              {hasToolsEnabled && !modelSupportsFunctionCall && (
                <div className="flex items-start gap-2 p-3 rounded-lg bg-amber-50 border border-amber-200 text-amber-800">
                  <AlertCircle className="h-4 w-4 mt-0.5 shrink-0" />
                  <div className="text-xs">
                    <p className="font-medium">{ts('toolCallWarningTitle')}</p>
                    <p className="text-amber-700 mt-0.5">{ts('toolCallWarningDescription')}</p>
                  </div>
                </div>
              )}
              {/* Model params hint */}
              <p className="text-xs text-muted-foreground">
                {ts('modelParamsHint')}
              </p>

              <div data-testid="settings-hide-tool-calls" className="flex items-start justify-between gap-3 rounded-lg border p-3">
                <div className="space-y-1">
                  <Label className="text-xs">{ts('hideToolCalls')}</Label>
                  <p className="text-xs text-muted-foreground">{ts('hideToolCallsDesc')}</p>
                </div>
                <Switch checked={hideToolCalls} onCheckedChange={onHideToolCallsChange} disabled={readOnly} />
              </div>
              <div data-testid="settings-hide-message-actions" className="flex items-start justify-between gap-3 rounded-lg border p-3">
                <div className="space-y-1">
                  <Label className="text-xs">{ts('hideMessageActions')}</Label>
                  <p className="text-xs text-muted-foreground">{ts('hideMessageActionsDesc')}</p>
                </div>
                <Switch checked={hideMessageActions} onCheckedChange={onHideTokenStatsChange} disabled={readOnly} />
              </div>
              <div data-testid="settings-enable-citations" className="flex items-start justify-between gap-3 rounded-lg border p-3">
                <div className="space-y-1">
                  <Label className="text-xs">{ts('enableCitations')}</Label>
                  <p className="text-xs text-muted-foreground">{ts('enableCitationsDesc')}</p>
                </div>
                <Switch checked={enableCitations} onCheckedChange={onEnableCitationsChange} disabled={readOnly} />
              </div>
              <div data-testid="settings-hide-reasoning" className="flex items-start justify-between gap-3 rounded-lg border p-3">
                <div className="space-y-1">
                  <Label className="text-xs">{ts('hideReasoning')}</Label>
                  <p className="text-xs text-muted-foreground">{ts('hideReasoningDesc')}</p>
                </div>
                <Switch checked={hideReasoning} onCheckedChange={onHideReasoningChange} disabled={readOnly} />
              </div>
              <div data-testid="settings-hide-artifact-list" className="flex items-start justify-between gap-3 rounded-lg border p-3">
                <div className="space-y-1">
                  <Label htmlFor="hideArtifactList" className="text-xs">{ts('hideArtifactList')}</Label>
                  <p className="text-xs text-muted-foreground">{ts('hideArtifactListDesc')}</p>
                </div>
                <Switch id="hideArtifactList" checked={hideArtifactList} onCheckedChange={onHideArtifactListChange} disabled={readOnly} />
              </div>
            </SettingsSection>

            {/* Conversation Settings Section */}
            <SettingsSection title={ts('conversationConfig')} defaultOpen={false} testid="settings-conversation-section">
              {/* Opening Message */}
              <div data-testid="settings-opening-message" className="space-y-1.5">
                <Label htmlFor="openingMessage" className="text-xs">{t('openingMessage')}</Label>
                <Textarea
                  id="openingMessage"
                  value={openingMessage}
                  onChange={(e) => onOpeningMessageChange(e.target.value)}
                  placeholder={t('openingMessagePlaceholder')}
                  rows={2}
                  className="resize-none"
                  disabled={readOnly}
                />
              </div>

              {/* Suggested Questions */}
              <div data-testid="settings-suggested-questions" className="space-y-1.5">
                <Label htmlFor="suggestedQuestions" className="text-xs">{t('suggestedQuestions')}</Label>
                <Textarea
                  id="suggestedQuestions"
                  value={suggestedQuestions.join('\n')}
                  onChange={(e) => {
                    const lines = e.target.value.split('\n')
                    onSuggestedQuestionsChange(lines)
                  }}
                  onBlur={(e) => {
                    const lines = e.target.value.split('\n').filter((q) => q.trim())
                    onSuggestedQuestionsChange(lines)
                  }}
                  rows={3}
                  className="resize-none"
                  disabled={readOnly}
                />
                <p className="text-xs text-muted-foreground">
                  {t('suggestedQuestionsHint')}
                </p>
              </div>

              {/* Powered-by Text */}
              <div data-testid="settings-powered-by-text" className="space-y-1.5">
                <Label htmlFor="poweredByText" className="text-xs">{t('poweredByText')}</Label>
                <Input
                  id="poweredByText"
                  value={poweredByText}
                  onChange={(e) => onPoweredByTextChange(e.target.value)}
                  placeholder={t('poweredByTextPlaceholder')}
                  maxLength={200}
                  disabled={readOnly}
                />
                <p className="text-xs text-muted-foreground">
                  {t('poweredByTextHint')}
                </p>
              </div>
            </SettingsSection>
          </div>
        </ScrollArea>
      </SheetContent>
    </Sheet>
  )
}

