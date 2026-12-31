'use client'

import * as React from 'react'
import { useTranslations } from '@/lib/i18n'
import { useRouter } from '@/lib/navigation'
import { toast } from 'sonner'
import { useTeam } from '@/contexts/team-context'
import {
  knowledgeBasesApi,
  teamModelsApi,
  type KnowledgeBase,
  type KnowledgeBaseCreateInput,
  type KnowledgeBaseVisibility,
  type TeamModel,
} from '@/lib/api'
import { clearValidationError, getValidationSummaryEntries, mapValidationErrors, normalizeValidationErrors,
  formatValidationSummaryMessage
} from '@/lib/validation'
import { Loader2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { Label } from '@/components/ui/label'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import {
  Select,
  SelectContent,
  SelectEmpty,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { FieldError } from '@/components/ui/field'
import { ProviderIcon, ProviderLabel } from '@/components/model-provider'

interface KnowledgeBaseDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  knowledgeBase: KnowledgeBase | null
  onSuccess: () => void
}

const KB_ERROR_PATH_MAP = {
  team_id: 'team_id',
  embedding_model_id: 'embedding_model_id',
  rerank_model_id: 'rerank_model_id',
  'settings.chunk_size': 'chunk_size',
  'settings.chunk_overlap': 'chunk_overlap',
  'settings.separator': 'separator',
  'settings.rerank_candidate_k': 'rerank_candidate_k',
  'settings.rerank_score_threshold': 'rerank_score_threshold',
} as const

export function KnowledgeBaseDialog({
  open,
  onOpenChange,
  knowledgeBase,
  onSuccess,
}: KnowledgeBaseDialogProps) {
  const t = useTranslations('knowledgeBases')
  const commonT = useTranslations('common')
  const { currentTeam } = useTeam()
  const router = useRouter()
  
  const isEditing = !!knowledgeBase
  
  // 表单状态
  const [name, setName] = React.useState('')
  const [description, setDescription] = React.useState('')
  const [embeddingModelId, setEmbeddingModelId] = React.useState<string | null>(null)
  const [rerankModelId, setRerankModelId] = React.useState<string | null>(null)
  const [chunkSize, setChunkSize] = React.useState(1000)
  const [chunkOverlap, setChunkOverlap] = React.useState(100)
  const [separator, setSeparator] = React.useState<string>('')
  const [rerankEnabled, setRerankEnabled] = React.useState(true)
  const [rerankCandidateK, setRerankCandidateK] = React.useState(10)
  const [rerankScoreThreshold, setRerankScoreThreshold] = React.useState('')
  const [isActive, setIsActive] = React.useState(true)
  const [visibility, setVisibility] = React.useState<KnowledgeBaseVisibility>('private')
  const [isLoading, setIsLoading] = React.useState(false)
  const [fieldErrors, setFieldErrors] = React.useState<Record<string, string>>({})
  
  // 团队已授权的嵌入模型列表
  const [teamEmbeddingModels, setTeamEmbeddingModels] = React.useState<TeamModel[]>([])
  const [teamRerankModels, setTeamRerankModels] = React.useState<TeamModel[]>([])
  const [isLoadingModels, setIsLoadingModels] = React.useState(false)
  
  // 加载团队已授权的嵌入模型
  React.useEffect(() => {
    const loadModels = async () => {
      if (!currentTeam) return
      try {
        const [embeddingModels, rerankModels] = await Promise.all([
          teamModelsApi.getTeamModels(currentTeam.id, 'embedding'),
          teamModelsApi.getTeamModels(currentTeam.id, 'rerank'),
        ])
        setTeamEmbeddingModels(embeddingModels)
        setTeamRerankModels(rerankModels)
      } catch {
        // 忽略错误
      } finally {
        setIsLoadingModels(false)
      }
    }
    if (open) {
      void loadModels()
    }
  }, [open, currentTeam])
  
  // 获取当前选中模型的名称
  const selectedModelName = React.useMemo(() => {
    if (!embeddingModelId) return null
    const tm = teamEmbeddingModels.find(m => m.model_id === embeddingModelId)
    if (tm) return tm.model.name
    // 编辑时，如果当前模型不在列表中，显示知识库中保存的模型信息
    if (knowledgeBase?.embedding_model?.name) {
      return knowledgeBase.embedding_model.name
    }
    return null
  }, [embeddingModelId, teamEmbeddingModels, knowledgeBase])

  const selectedEmbeddingModel = React.useMemo(() => {
    const tm = teamEmbeddingModels.find(m => m.model_id === embeddingModelId)
    return tm?.model ?? knowledgeBase?.embedding_model ?? null
  }, [embeddingModelId, teamEmbeddingModels, knowledgeBase])

  const selectedRerankModelName = React.useMemo(() => {
    if (!rerankModelId) return null
    const tm = teamRerankModels.find(m => m.model_id === rerankModelId)
    if (tm) return tm.model.name
    if (knowledgeBase?.rerank_model?.name) {
      return knowledgeBase.rerank_model.name
    }
    return null
  }, [rerankModelId, teamRerankModels, knowledgeBase])

  const selectedRerankModel = React.useMemo(() => {
    if (!rerankModelId) return null
    const tm = teamRerankModels.find(m => m.model_id === rerankModelId)
    return tm?.model ?? knowledgeBase?.rerank_model ?? null
  }, [rerankModelId, teamRerankModels, knowledgeBase])
  
  // 初始化表单
  React.useEffect(() => {
    if (open) {
      if (knowledgeBase) {
        setName(knowledgeBase.name)
        setDescription(knowledgeBase.description || '')
        setEmbeddingModelId(knowledgeBase.embedding_model_id || null)
        setRerankModelId(knowledgeBase.rerank_model_id || null)
        setChunkSize(knowledgeBase.settings?.chunk_size ?? 1000)
        setChunkOverlap(knowledgeBase.settings?.chunk_overlap ?? 100)
        setSeparator(knowledgeBase.settings?.separator || '')
        setRerankEnabled(knowledgeBase.settings?.rerank_enabled ?? true)
        setRerankCandidateK(knowledgeBase.settings?.rerank_candidate_k ?? 10)
        setRerankScoreThreshold(
          knowledgeBase.settings?.rerank_score_threshold?.toString() || ''
        )
        setIsActive(knowledgeBase.status === 'active')
        setVisibility(knowledgeBase.visibility || 'private')
      } else {
        setName('')
        setDescription('')
        setEmbeddingModelId(null)
        setRerankModelId(null)
        setChunkSize(1000)
        setChunkOverlap(100)
        setSeparator('')
        setRerankEnabled(true)
        setRerankCandidateK(10)
        setRerankScoreThreshold('')
        setIsActive(true)
        setVisibility('private')
      }
    }
  }, [open, knowledgeBase])
  
  // 提交
  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    
    // 基本验证
    if (!name.trim()) {
      setFieldErrors({ name: t('nameRequired') })
      return
    }
    
    if (!isEditing && !currentTeam) {
      toast.error(t('teamRequired'))
      return
    }
    
    setIsLoading(true)
    setFieldErrors({})
    
    try {
      const data: KnowledgeBaseCreateInput = {
        name: name.trim(),
        description: description.trim() || null,
        embedding_model_id: embeddingModelId || null,
        rerank_model_id: rerankModelId || null,
        settings: {
          chunk_size: chunkSize,
          chunk_overlap: chunkOverlap,
          separator: separator.trim() || null,
          rerank_enabled: rerankEnabled,
          rerank_candidate_k: rerankCandidateK,
          rerank_score_threshold: rerankScoreThreshold
            ? parseFloat(rerankScoreThreshold)
            : null,
        },
        visibility,
      }
      if (isEditing) {
        await knowledgeBasesApi.updateKnowledgeBase(knowledgeBase!.id, {
          ...data,
          status: isActive ? 'active' : 'archived',
        })
        toast.success(t('kbUpdated'))
        onOpenChange(false)
        onSuccess()
      } else {
        const createdKnowledgeBase = await knowledgeBasesApi.createKnowledgeBase({
          ...data,
          team_id: currentTeam!.id,
        })
        onOpenChange(false)
        toast.success(t('kbCreated'))
        onSuccess()
        router.push(`/app/kb/${createdKnowledgeBase.id}`)
        if (typeof window !== 'undefined') {
          window.dispatchEvent(new CustomEvent('clouisle:onboarding-context', {
            detail: { type: 'kb-created' },
          }))
        }
      }
    } catch (error: unknown) {
      const errors = mapValidationErrors(normalizeValidationErrors(error), KB_ERROR_PATH_MAP)
      if (Object.keys(errors).length > 0) {
        setFieldErrors(errors)
      }
    } finally {
      setIsLoading(false)
    }
  }
  
  const summaryEntries = React.useMemo(
    () => getValidationSummaryEntries(fieldErrors, [
      'name',
      'team_id',
      'description',
      'embedding_model_id',
      'rerank_model_id',
      'chunk_size',
      'chunk_overlap',
      'separator',
      'rerank_candidate_k',
      'rerank_score_threshold',
    ]),
    [fieldErrors]
  )

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-125 max-h-[calc(100vh-2rem)] overflow-hidden p-0 gap-0">
        <form
          onSubmit={handleSubmit}
          className="flex max-h-[calc(100vh-2rem)] flex-col"
        >
          <DialogHeader className="px-6 pt-6">
            <DialogTitle>
              {isEditing ? t('editKb') : t('createKb')}
            </DialogTitle>
            <DialogDescription>
              {isEditing ? t('editKbDescription') : t('createKbDescription')}
            </DialogDescription>
          </DialogHeader>
          
          <div className="grid flex-1 gap-4 overflow-y-auto px-6 py-4">
            {summaryEntries.length > 0 && (
              <div className="rounded-md border border-destructive/30 bg-destructive/5 p-3 space-y-1">
                {summaryEntries.map(([field, message]) => (
                  <FieldError key={field}>
                    {formatValidationSummaryMessage(field, message)}
                  </FieldError>
                ))}
              </div>
            )}
            {/* 名称 */}
            <div className="space-y-2" data-testid="kb-dialog-name">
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

            {/* 描述 */}
            <div className="space-y-2" data-testid="kb-dialog-description">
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


            {/* Embedding 模型 */}
            <div className="space-y-2" data-testid="kb-dialog-embedding">
              <Label htmlFor="embeddingModel">{t('embeddingModel')}</Label>
              <Select
                value={embeddingModelId ?? ''}
                onValueChange={(value) => {
                  setEmbeddingModelId(value || null)
                  setFieldErrors((prev) => clearValidationError(prev, 'embedding_model_id'))
                }}
                disabled={isLoadingModels || isEditing}
              >
                <SelectTrigger id="embeddingModel" className="w-full">
                  <SelectValue>
                    {selectedEmbeddingModel ? (
                      <span className="flex min-w-0 items-center gap-2">
                        <ProviderIcon
                          provider={selectedEmbeddingModel.provider}
                          label={selectedEmbeddingModel.provider_display_name || selectedEmbeddingModel.provider}
                          modelId={selectedEmbeddingModel.model_id}
                          size={14}
                        />
                        <span className="truncate">{selectedModelName}</span>
                        <ProviderLabel
                          provider={selectedEmbeddingModel.provider}
                          displayName={selectedEmbeddingModel.provider_display_name}
                          modelId={selectedEmbeddingModel.model_id}
                          size={12}
                          showIcon={false}
                          className="text-xs text-muted-foreground"
                        />
                      </span>
                    ) : (
                      selectedModelName || t('selectEmbeddingModel')
                    )}
                  </SelectValue>
                </SelectTrigger>
                <SelectContent side="bottom" alignItemWithTrigger={false}>
                  {teamEmbeddingModels.length > 0 ? (
                    teamEmbeddingModels.map((tm) => (
                      <SelectItem key={tm.model_id} value={tm.model_id}>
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
                    <SelectEmpty>{t('noEmbeddingModels')}</SelectEmpty>
                  )}
                </SelectContent>
              </Select>
              <p className="text-xs text-muted-foreground">
                {isEditing ? t('embeddingModelCannotChange') : t('embeddingModelHint')}
              </p>
              <FieldError>{fieldErrors.embedding_model_id}</FieldError>
            </div>

            <div className="space-y-2" data-testid="kb-dialog-rerank-model">
              <Label htmlFor="rerankModel">{t('rerankModel')}</Label>
              <Select
                value={rerankModelId ?? '__none__'}
                onValueChange={(value) => {
                  setRerankModelId(value === '__none__' ? null : value)
                  setFieldErrors((prev) => clearValidationError(prev, 'rerank_model_id'))
                }}
                disabled={isLoadingModels}
              >
                <SelectTrigger id="rerankModel" className="w-full">
                  <SelectValue>
                    {selectedRerankModel ? (
                      <span className="flex min-w-0 items-center gap-2">
                        <ProviderIcon
                          provider={selectedRerankModel.provider}
                          label={selectedRerankModel.provider_display_name || selectedRerankModel.provider}
                          modelId={selectedRerankModel.model_id}
                          size={14}
                        />
                        <span className="truncate">{selectedRerankModelName}</span>
                        <ProviderLabel
                          provider={selectedRerankModel.provider}
                          displayName={selectedRerankModel.provider_display_name}
                          modelId={selectedRerankModel.model_id}
                          size={12}
                          showIcon={false}
                          className="text-xs text-muted-foreground"
                        />
                      </span>
                    ) : (
                      selectedRerankModelName || t('selectRerankModel')
                    )}
                  </SelectValue>
                </SelectTrigger>
                <SelectContent side="bottom" alignItemWithTrigger={false}>
                  <SelectItem value="__none__">{t('noRerankModel')}</SelectItem>
                  {teamRerankModels.length > 0 ? (
                    teamRerankModels.map((tm) => (
                      <SelectItem key={tm.model_id} value={tm.model_id}>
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
                    <SelectEmpty>{t('noRerankModels')}</SelectEmpty>
                  )}
                </SelectContent>
              </Select>
              <p className="text-xs text-muted-foreground">{t('rerankModelHint')}</p>
              <FieldError>{fieldErrors.rerank_model_id}</FieldError>
            </div>
            
            {/* 分块设置 */}
            <div className="grid grid-cols-2 gap-4" data-testid="kb-dialog-chunk-settings">
              <div className="space-y-2">
                <Label htmlFor="chunkSize">{t('chunkSize')}</Label>
                <Input
                  id="chunkSize"
                  type="number"
                  value={chunkSize}
                  onChange={(e) => {
                    setChunkSize(Number(e.target.value))
                    setFieldErrors((prev) => clearValidationError(prev, 'chunk_size'))
                  }}
                  min={100}
                  max={2000}
                  aria-invalid={!!fieldErrors.chunk_size}
                />
                <p className="text-xs text-muted-foreground">{t('chunkSizeHint')}</p>
                <FieldError>{fieldErrors.chunk_size}</FieldError>
              </div>

              <div className="space-y-2">
                <Label htmlFor="chunkOverlap">{t('chunkOverlap')}</Label>
                <Input
                  id="chunkOverlap"
                  type="number"
                  value={chunkOverlap}
                  onChange={(e) => {
                    setChunkOverlap(Number(e.target.value))
                    setFieldErrors((prev) => clearValidationError(prev, 'chunk_overlap'))
                  }}
                  min={0}
                  max={500}
                  aria-invalid={!!fieldErrors.chunk_overlap}
                />
                <p className="text-xs text-muted-foreground">{t('chunkOverlapHint')}</p>
                <FieldError>{fieldErrors.chunk_overlap}</FieldError>
              </div>
            </div>
            
            {/* 自定义分隔符 */}
            <div className="space-y-2" data-testid="kb-dialog-separator">
              <Label htmlFor="separator">{t('separator')}</Label>
              <Input
                id="separator"
                value={separator}
                onChange={(e) => {
                  setSeparator(e.target.value)
                  setFieldErrors((prev) => clearValidationError(prev, 'separator'))
                }}
                placeholder={t('separatorPlaceholder')}
                aria-invalid={!!fieldErrors.separator}
              />
              <p className="text-xs text-muted-foreground">{t('separatorHint')}</p>
              <FieldError>{fieldErrors.separator}</FieldError>
            </div>

            <div className="rounded-lg border p-4 space-y-4" data-testid="kb-dialog-rerank-section">
              <div className="flex items-center justify-between" data-testid="kb-dialog-rerank-enabled">
                <div className="space-y-0.5">
                  <Label htmlFor="rerankEnabled">{t('rerankEnabled')}</Label>
                  <p className="text-xs text-muted-foreground">{t('rerankEnabledHint')}</p>
                </div>
                <Switch
                  id="rerankEnabled"
                  checked={rerankEnabled}
                  onCheckedChange={setRerankEnabled}
                />
              </div>

              <div className="grid grid-cols-2 gap-4" data-testid="kb-dialog-rerank-params">
                <div className="space-y-2">
                  <Label htmlFor="rerankCandidateK">{t('rerankCandidateK')}</Label>
                  <Input
                    id="rerankCandidateK"
                    type="number"
                    value={rerankCandidateK}
                    onChange={(e) => {
                      setRerankCandidateK(Number(e.target.value))
                      setFieldErrors((prev) => clearValidationError(prev, 'rerank_candidate_k'))
                    }}
                    min={1}
                    max={100}
                    aria-invalid={!!fieldErrors.rerank_candidate_k}
                  />
                  <p className="text-xs text-muted-foreground">{t('rerankCandidateKHint')}</p>
                  <FieldError>{fieldErrors.rerank_candidate_k}</FieldError>
                </div>

                <div className="space-y-2">
                  <Label htmlFor="rerankScoreThreshold">{t('rerankScoreThreshold')}</Label>
                  <Input
                    id="rerankScoreThreshold"
                    type="number"
                    step="0.01"
                    min={0}
                    max={1}
                    value={rerankScoreThreshold}
                    onChange={(e) => {
                      setRerankScoreThreshold(e.target.value)
                      setFieldErrors((prev) => clearValidationError(prev, 'rerank_score_threshold'))
                    }}
                    placeholder={t('rerankScoreThresholdPlaceholder')}
                    aria-invalid={!!fieldErrors.rerank_score_threshold}
                  />
                  <p className="text-xs text-muted-foreground">{t('rerankScoreThresholdHint')}</p>
                  <FieldError>{fieldErrors.rerank_score_threshold}</FieldError>
                </div>
              </div>
            </div>

            {/* 状态切换 - 仅编辑时显示 */}
            {isEditing && (
              <div className="flex items-center justify-between rounded-lg border p-3" data-testid="kb-dialog-status">
                <div className="space-y-0.5">
                  <Label htmlFor="status">{t('enableKb')}</Label>
                  <p className="text-xs text-muted-foreground">{t('enableKbHint')}</p>
                </div>
                <Switch
                  id="status"
                  checked={isActive}
                  onCheckedChange={setIsActive}
                />
              </div>
            )}

            {/* 可见性选择 */}
            <div className="space-y-2" data-testid="kb-dialog-visibility">
              <Label htmlFor="visibility">{t('visibility')}</Label>
              <Select
                value={visibility}
                onValueChange={(val) => setVisibility(val as KnowledgeBaseVisibility)}
              >
                <SelectTrigger id="visibility" className="w-full">
                  <SelectValue>
                    {visibility === 'private' ? t('visibilityPrivate') : t('visibilityTeam')}
                  </SelectValue>
                </SelectTrigger>
                <SelectContent side="bottom" alignItemWithTrigger={false}>
                  <SelectItem value="team">{t('visibilityTeam')}</SelectItem>
                  <SelectItem value="private">{t('visibilityPrivate')}</SelectItem>
                </SelectContent>
              </Select>
              <p className="text-xs text-muted-foreground">{t('visibilityHint')}</p>
            </div>
          </div>
          
          <DialogFooter className="border-t px-6 py-4">
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
              {commonT('cancel')}
            </Button>
            <Button type="submit" disabled={isLoading} data-testid="kb-dialog-submit">
              {isLoading ? (
                <>
                  <Loader2 className="mr-2 size-4 animate-spin" aria-hidden="true" />
                  {commonT('loading')}
                </>
              ) : isEditing ? (
                commonT('save')
              ) : (
                commonT('create')
              )}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
