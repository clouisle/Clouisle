'use client'

import * as React from 'react'
import { useTranslations } from '@/lib/i18n'
import {
  Sparkles,
  Wand2,
  Check,
  Copy,
  ChevronDown,
  Loader2,
  Plus,
} from 'lucide-react'
import {
  ApiError,
  promptsApi,
  parsePromptSSEStream,
  type PromptGenerateContext,
  type PromptRecommendableTool,
  type PromptStyle,
  type PromptToolRecommendation,
} from '@/lib/api'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { FieldError } from '@/components/ui/field'
import { Textarea } from '@/components/ui/textarea'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from '@/components/ui/collapsible'
import { toast } from 'sonner'
import {
  clearValidationError,
  getValidationSummaryEntries,
  mapValidationErrors,
  normalizeValidationErrors,
  formatValidationSummaryMessage
} from '@/lib/validation'

// ============ Types ============

interface PromptGenerateDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  context?: PromptGenerateContext
  onApply: (generatedPrompt: string) => void
  language?: 'zh' | 'en'
  availableTools?: PromptRecommendableTool[]
  selectedToolKeys?: string[]
  onAddTool?: (tool: PromptRecommendableTool) => void
}

type ToneOption = 'professional' | 'friendly' | 'direct' | 'empathetic'
type FocusOption = 'task-oriented' | 'conversational' | 'balanced'
type TaskTypeOption =
  | 'general'
  | 'support'
  | 'knowledge'
  | 'automation'
  | 'creative'
  | 'analysis'
type VerbosityOption = 'concise' | 'standard' | 'detailed'

// ============ Component ============

export function PromptGenerateDialog({
  open,
  onOpenChange,
  context,
  onApply,
  language = 'zh',
  availableTools,
  selectedToolKeys,
  onAddTool,
}: PromptGenerateDialogProps) {
  const t = useTranslations('promptGenerator')

  // Form state
  const [description, setDescription] = React.useState('')
  const [tone, setTone] = React.useState<ToneOption>('professional')
  const [focus, setFocus] = React.useState<FocusOption>('balanced')
  const [includeCot, setIncludeCot] = React.useState(false)
  const [includeConstraints, setIncludeConstraints] = React.useState(true)

  // Generation state
  const [isGenerating, setIsGenerating] = React.useState(false)
  const [generatedPrompt, setGeneratedPrompt] = React.useState('')
  const [fieldErrors, setFieldErrors] = React.useState<Record<string, string>>({})
  const [showAdvanced, setShowAdvanced] = React.useState(false)
  const [copied, setCopied] = React.useState(false)
  const [taskType, setTaskType] = React.useState<TaskTypeOption>('general')
  const [verbosity, setVerbosity] = React.useState<VerbosityOption>('standard')
  const [recommendations, setRecommendations] = React.useState<
    PromptToolRecommendation[]
  >([])
  const [isRecommending, setIsRecommending] = React.useState(false)
  const [addedToolKeys, setAddedToolKeys] = React.useState<string[]>([])
  const recommendRequestRef = React.useRef(0)

  const summaryEntries = React.useMemo(
    () => getValidationSummaryEntries(fieldErrors, ['description']),
    [fieldErrors]
  )

  // Reset state when dialog opens
  React.useEffect(() => {
    if (open) {
      setDescription('')
      setGeneratedPrompt('')
      setFieldErrors({})
      setIsGenerating(false)
      setCopied(false)
      setRecommendations([])
      setIsRecommending(false)
      setAddedToolKeys([])
      recommendRequestRef.current += 1
    }
  }, [open])

  const recommendTools = async (promptText: string) => {
    const selected = new Set(selectedToolKeys ?? [])
    const tools = (availableTools ?? []).filter(
      (tool) => !selected.has(tool.key)
    )
    if (!tools.length || !description.trim()) return
    const requestId = ++recommendRequestRef.current
    setIsRecommending(true)
    try {
      const response = await promptsApi.recommendTools({
        description: description.trim(),
        generated_prompt: promptText || null,
        available_tools: tools,
        language,
      })
      if (requestId !== recommendRequestRef.current) return
      setRecommendations(response.tools)
    } catch {
      if (requestId === recommendRequestRef.current) setRecommendations([])
    } finally {
      if (requestId === recommendRequestRef.current) setIsRecommending(false)
    }
  }

  const recommendedTools = React.useMemo(() => {
    const tools = availableTools ?? []
    const hidden = new Set([...(selectedToolKeys ?? []), ...addedToolKeys])
    return recommendations.flatMap((recommendation) => {
      if (hidden.has(recommendation.key)) return []
      const tool = tools.find((item) => item.key === recommendation.key)
      return tool ? [{ ...recommendation, tool }] : []
    })
  }, [recommendations, availableTools, selectedToolKeys, addedToolKeys])

  const handleAddRecommendedTool = (tool: PromptRecommendableTool) => {
    onAddTool?.(tool)
    setAddedToolKeys((keys) =>
      keys.includes(tool.key) ? keys : [...keys, tool.key]
    )
  }

  // Handle generate
  const handleGenerate = async () => {
    if (!description.trim()) {
      setFieldErrors({ description: t('errors.descriptionRequired') })
      return
    }

    setFieldErrors({})
    setIsGenerating(true)
    setGeneratedPrompt('')
    setRecommendations([])
    setIsRecommending(false)
    setAddedToolKeys([])
    recommendRequestRef.current += 1

    try {
      const style: PromptStyle = {
        tone,
        focus,
        task_type: taskType,
        verbosity,
        include_cot: includeCot,
        include_constraints: includeConstraints,
      }

      const response = await promptsApi.generate({
        description: description.trim(),
        context: context || null,
        style,
        language,
      })

      let content = ''
      for await (const event of parsePromptSSEStream(response)) {
        if (event.type === 'content_delta') {
          content += event.data.delta
          setGeneratedPrompt(content)
        } else if (event.type === 'error') {
          toast.error(event.data.msg || t('errors.generateFailed'))
          return
        }
      }
      if (content.trim()) {
        void recommendTools(content)
      }
    } catch (error) {
      const errors = mapValidationErrors(normalizeValidationErrors(error), {
        description: 'description',
      })
      if (Object.keys(errors).length > 0) {
        setFieldErrors(errors)
      }
      console.error('Failed to generate prompt:', error)
      if (!(error instanceof ApiError && error.isValidationError())) {
        toast.error(t('errors.generateFailed'))
      }
    } finally {
      setIsGenerating(false)
    }
  }

  // Handle copy
  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(generatedPrompt)
      setCopied(true)
      toast.success(t('copied'))
      setTimeout(() => setCopied(false), 2000)
    } catch {
      toast.error(t('errors.copyFailed'))
    }
  }

  // Handle apply
  const handleApply = () => {
    onApply(generatedPrompt)
    onOpenChange(false)
  }

  // Tone options
  const toneOptions: { value: ToneOption; label: string }[] = [
    { value: 'professional', label: t('style.tone.professional') },
    { value: 'friendly', label: t('style.tone.friendly') },
    { value: 'direct', label: t('style.tone.direct') },
    { value: 'empathetic', label: t('style.tone.empathetic') },
  ]

  // Task type options
  const taskTypeOptions: { value: TaskTypeOption; label: string }[] = [
    { value: 'general', label: t('style.taskType.general') },
    { value: 'support', label: t('style.taskType.support') },
    { value: 'knowledge', label: t('style.taskType.knowledge') },
    { value: 'automation', label: t('style.taskType.automation') },
    { value: 'creative', label: t('style.taskType.creative') },
    { value: 'analysis', label: t('style.taskType.analysis') },
  ]

  // Detail-level options
  const verbosityOptions: { value: VerbosityOption; label: string }[] = [
    { value: 'concise', label: t('style.verbosity.concise') },
    { value: 'standard', label: t('style.verbosity.standard') },
    { value: 'detailed', label: t('style.verbosity.detailed') },
  ]

  // Focus options
  const focusOptions: { value: FocusOption; label: string }[] = [
    { value: 'task-oriented', label: t('style.focus.taskOriented') },
    { value: 'conversational', label: t('style.focus.conversational') },
    { value: 'balanced', label: t('style.focus.balanced') },
  ]

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-2xl max-h-[90vh] overflow-hidden flex flex-col">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Sparkles className="h-5 w-5 text-primary" />
            {t('title')}
          </DialogTitle>
          <DialogDescription>
            {t('description')}
          </DialogDescription>
        </DialogHeader>

        <div className="flex-1 overflow-y-auto space-y-4 py-2 px-0.5">
          {summaryEntries.length > 0 && (
            <div className="rounded-md border border-destructive/30 bg-destructive/5 p-3 space-y-1">
              {summaryEntries.map(([field, message]) => (
                <FieldError key={field}>{formatValidationSummaryMessage(field, message)}</FieldError>
              ))}
            </div>
          )}

          {/* Description Input */}
          <div className="space-y-2">
            <Label htmlFor="description">{t('descriptionLabel')}</Label>
            <Textarea
              id="description"
              placeholder={t('descriptionPlaceholder')}
              value={description}
              onChange={(e) => {
                setDescription(e.target.value)
                setFieldErrors((prev) => clearValidationError(prev, 'description'))
              }}
              className="min-h-24 resize-none"
              disabled={isGenerating}
              aria-invalid={!!fieldErrors.description}
            />
            <FieldError>{fieldErrors.description}</FieldError>
          </div>

          {/* Task Type */}
          <div className="space-y-2">
            <Label className="text-xs">{t('style.taskTypeLabel')}</Label>
            <div className="flex flex-wrap gap-2">
              {taskTypeOptions.map((option) => (
                <Button
                  key={option.value}
                  variant={taskType === option.value ? 'default' : 'outline'}
                  size="sm"
                  onClick={() => setTaskType(option.value)}
                  disabled={isGenerating}
                  className="text-xs h-7"
                >
                  {option.label}
                </Button>
              ))}
            </div>
          </div>

          {/* Context Preview */}
          {context && (context.agent_name || context.tools?.length || context.knowledge_bases?.length || context.variables?.length) && (
            <div className="rounded-lg border bg-muted/50 p-3 space-y-2">
              <Label className="text-xs text-muted-foreground">{t('contextPreview')}</Label>
              <div className="flex flex-wrap gap-2">
                {context.agent_name && (
                  <span className="inline-flex items-center px-2 py-1 rounded-md bg-background text-xs">
                    🤖 {context.agent_name}
                  </span>
                )}
                {context.tools && context.tools.length > 0 && (
                  <span className="inline-flex items-center px-2 py-1 rounded-md bg-background text-xs">
                    🔧 {t('contextTools', { count: context.tools.length })}
                  </span>
                )}
                {context.knowledge_bases && context.knowledge_bases.length > 0 && (
                  <span className="inline-flex items-center px-2 py-1 rounded-md bg-background text-xs">
                    📚 {t('contextKnowledgeBases', { count: context.knowledge_bases.length })}
                  </span>
                )}
                {context.variables && context.variables.length > 0 && (
                  <span className="inline-flex items-center px-2 py-1 rounded-md bg-background text-xs">
                    📝 {t('contextVariables', { count: context.variables.length })}
                  </span>
                )}
              </div>
            </div>
          )}

          {/* Advanced Options */}
          <Collapsible open={showAdvanced} onOpenChange={setShowAdvanced}>
            <CollapsibleTrigger asChild>
              <Button variant="ghost" size="sm" className="w-full justify-between">
                {t('advancedOptions')}
                <ChevronDown className={cn('h-4 w-4 transition-transform', showAdvanced && 'rotate-180')} />
              </Button>
            </CollapsibleTrigger>
            <CollapsibleContent className="space-y-4 pt-2">
              {/* Tone Selection */}
              <div className="space-y-2">
                <Label className="text-xs">{t('style.toneLabel')}</Label>
                <div className="flex flex-wrap gap-2">
                  {toneOptions.map((option) => (
                    <Button
                      key={option.value}
                      variant={tone === option.value ? 'default' : 'outline'}
                      size="sm"
                      onClick={() => setTone(option.value)}
                      disabled={isGenerating}
                      className="text-xs h-7"
                    >
                      {option.label}
                    </Button>
                  ))}
                </div>
              </div>

              {/* Focus Selection */}
              <div className="space-y-2">
                <Label className="text-xs">{t('style.focusLabel')}</Label>
                <div className="flex flex-wrap gap-2">
                  {focusOptions.map((option) => (
                    <Button
                      key={option.value}
                      variant={focus === option.value ? 'default' : 'outline'}
                      size="sm"
                      onClick={() => setFocus(option.value)}
                      disabled={isGenerating}
                      className="text-xs h-7"
                    >
                      {option.label}
                    </Button>
                  ))}
                </div>
              </div>

              {/* Detail Level */}
              <div className="space-y-2">
                <Label className="text-xs">{t('style.verbosityLabel')}</Label>
                <div className="flex flex-wrap gap-2">
                  {verbosityOptions.map((option) => (
                    <Button
                      key={option.value}
                      variant={verbosity === option.value ? 'default' : 'outline'}
                      size="sm"
                      onClick={() => setVerbosity(option.value)}
                      disabled={isGenerating}
                      className="text-xs h-7"
                    >
                      {option.label}
                    </Button>
                  ))}
                </div>
              </div>

              {/* Toggle Options */}
              <div className="space-y-3">
                <div className="flex items-center justify-between">
                  <div className="space-y-0.5">
                    <Label className="text-xs">{t('style.includeCot')}</Label>
                    <p className="text-xs text-muted-foreground">{t('style.includeCotDesc')}</p>
                  </div>
                  <Switch
                    checked={includeCot}
                    onCheckedChange={setIncludeCot}
                    disabled={isGenerating}
                  />
                </div>
                <div className="flex items-center justify-between">
                  <div className="space-y-0.5">
                    <Label className="text-xs">{t('style.includeConstraints')}</Label>
                    <p className="text-xs text-muted-foreground">{t('style.includeConstraintsDesc')}</p>
                  </div>
                  <Switch
                    checked={includeConstraints}
                    onCheckedChange={setIncludeConstraints}
                    disabled={isGenerating}
                  />
                </div>
              </div>
            </CollapsibleContent>
          </Collapsible>

          {/* Generated Result */}
          {(generatedPrompt || isGenerating) && (
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <Label>{t('resultLabel')}</Label>
                {generatedPrompt && !isGenerating && (
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={handleCopy}
                    className="h-7 text-xs gap-1"
                  >
                    {copied ? (
                      <>
                        <Check className="h-3 w-3" />
                        {t('copied')}
                      </>
                    ) : (
                      <>
                        <Copy className="h-3 w-3" />
                        {t('copy')}
                      </>
                    )}
                  </Button>
                )}
              </div>
              <div className="relative rounded-lg border bg-muted/30 p-3 min-h-32 max-h-64 overflow-y-auto">
                {isGenerating && !generatedPrompt && (
                  <div className="flex items-center gap-2 text-sm text-muted-foreground">
                    <Loader2 className="h-4 w-4 animate-spin" />
                    {t('generating')}
                  </div>
                )}
                <pre className="whitespace-pre-wrap text-sm font-mono">
                  {generatedPrompt}
                  {isGenerating && <span className="inline-block w-2 h-4 bg-primary animate-pulse ml-0.5" />}
                </pre>
              </div>
            </div>
          )}

          {/* Recommended Tools */}
          {availableTools &&
            availableTools.length > 0 &&
            (isRecommending || recommendedTools.length > 0) && (
              <div className="space-y-2">
                <Label>{t('recommendedTools')}</Label>
                {isRecommending && recommendedTools.length === 0 && (
                  <p className="flex items-center gap-2 text-xs text-muted-foreground">
                    <Loader2 className="h-3 w-3 animate-spin" />
                    {t('recommending')}
                  </p>
                )}
                {recommendedTools.length > 0 && (
                  <div className="space-y-2">
                    {recommendedTools.map(({ key, reason, tool }) => (
                      <div
                        key={key}
                        className="flex items-start gap-3 rounded-lg border bg-muted/30 p-3"
                      >
                        <div className="flex-1 min-w-0 space-y-0.5">
                          <div className="flex items-center gap-2">
                            <span className="text-sm font-medium truncate">
                              {tool.display_name || tool.name}
                            </span>
                            <span className="shrink-0 rounded bg-background px-1.5 py-0.5 text-[10px] uppercase text-muted-foreground">
                              {tool.type}
                            </span>
                          </div>
                          <p className="text-xs text-muted-foreground">{reason}</p>
                        </div>
                        {onAddTool && (
                          <Button
                            variant="outline"
                            size="sm"
                            className="h-7 text-xs shrink-0"
                            onClick={() => handleAddRecommendedTool(tool)}
                          >
                            <Plus className="h-3 w-3 mr-1" />
                            {t('addTool')}
                          </Button>
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
        </div>

        <DialogFooter className="gap-2 sm:gap-2">
          {generatedPrompt && !isGenerating ? (
            <>
              <Button
                variant="outline"
                onClick={handleGenerate}
                disabled={isGenerating || !description.trim()}
              >
                <Wand2 className="h-4 w-4 mr-2" />
                {t('regenerate')}
              </Button>
              <Button onClick={handleApply}>
                <Check className="h-4 w-4 mr-2" />
                {t('apply')}
              </Button>
            </>
          ) : (
            <Button
              onClick={handleGenerate}
              disabled={isGenerating || !description.trim()}
            >
              {isGenerating ? (
                <>
                  <Loader2 className="h-4 w-4 mr-2 animate-spin" />
                  {t('generating')}
                </>
              ) : (
                <>
                  <Sparkles className="h-4 w-4 mr-2" />
                  {t('generate')}
                </>
              )}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
