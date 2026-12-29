'use client'

import * as React from 'react'
import { useTranslations } from '@/lib/i18n'
import { toast } from 'sonner'
import { Eye, EyeOff, Loader2, CheckCircle2, XCircle, Zap, Check } from 'lucide-react'

import { Checkbox } from '@/components/ui/checkbox'


import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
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
  Combobox,
  ComboboxContent,
  ComboboxEmpty,
  ComboboxInput,
  ComboboxItem,
  ComboboxList,
} from '@/components/ui/combobox'
import { Switch } from '@/components/ui/switch'
import { ProviderIcon } from '@/components/model-provider'
import { Textarea } from '@/components/ui/textarea'
import {
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from '@/components/ui/tabs'
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from '@/components/ui/popover'
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from '@/components/ui/tooltip'
import { FieldError } from '@/components/ui/field'
import {
  clearValidationError,
  getValidationSummaryEntries,
  mapValidationErrors,
  normalizeValidationErrors,
  formatValidationSummaryMessage
} from '@/lib/validation'
import { cn } from '@/lib/utils'

import { modelsApi, type Model, type ModelCreateInput, type ModelDiscoveryItem } from '@/lib/api/admin/models'
import type { ProviderInfo, ModelTypeInfo } from '@/lib/api/models'

// 供应商分组
const PROVIDER_GROUPS = {
  international: ['openai', 'openai_responses', 'anthropic', 'google', 'xai', 'azure_openai', 'mistral', 'runway', 'luma', 'pika', 'stability', 'typesafe'],
  domestic: ['deepseek', 'moonshot', 'zhipu', 'qwen', 'baichuan', 'minimax', 'volcengine', 'siliconflow', 'kling'],
  other: ['ollama', 'custom'],
}

const DEFAULT_IMAGE_SIZE_OPTIONS = [
  { value: '1024x1024', label: '1024×1024' },
  { value: '1792x1024', label: '1792×1024' },
  { value: '1024x1792', label: '1024×1792' },
  { value: '512x512', label: '512×512' },
  { value: '256x256', label: '256×256' },
] as const

const OPENAI_RESPONSES_IMAGE_SIZE_OPTIONS = [
  { value: '1024x1024', label: '1024×1024' },
  { value: '1536x1024', label: '1536×1024' },
  { value: '1024x1536', label: '1024×1536' },
] as const

const VOLCENGINE_IMAGE_SIZE_OPTIONS = [
  { value: '1K', label: '1K' },
  { value: '2K', label: '2K' },
  { value: '3K', label: '3K' },
  { value: '4K', label: '4K' },
] as const

const RUNWAY_LUMA_IMAGE_SIZE_OPTIONS = [
  { value: '1080x1080', label: '1080×1080 (1:1)' },
  { value: '1920x1080', label: '1920×1080 (16:9)' },
  { value: '1080x1920', label: '1080×1920 (9:16)' },
  { value: '1440x1080', label: '1440×1080 (4:3)' },
  { value: '1080x1440', label: '1080×1440 (3:4)' },
  { value: '2112x912', label: '2112×912 (21:9)' },
] as const

// 模型类型分类（仅包含已实现适配器的类型）
const MODEL_CATEGORIES = {
  text: ['chat', 'embedding'],
  rerank: ['rerank'],
  decision: ['decision'],
  ocr: ['ocr'],
  image: ['text_to_image'],
  video: ['text_to_video'],
  audio: ['tts', 'stt', 'audio_generation'],
}

const PROVIDERS_BY_MODEL_TYPE: Record<string, string[]> = {
  chat: ['openai', 'openai_responses', 'anthropic', 'google', 'xai', 'azure_openai', 'deepseek', 'moonshot', 'zhipu', 'qwen', 'baichuan', 'minimax', 'volcengine', 'siliconflow', 'mistral', 'ollama', 'custom'],
  embedding: ['openai', 'openai_responses', 'google', 'xai', 'azure_openai', 'deepseek', 'moonshot', 'zhipu', 'qwen', 'baichuan', 'minimax', 'volcengine', 'siliconflow', 'mistral', 'ollama', 'custom'],
  rerank: ['openai', 'anthropic', 'google', 'xai', 'azure_openai', 'deepseek', 'moonshot', 'zhipu', 'qwen', 'baichuan', 'minimax', 'volcengine', 'siliconflow', 'ollama', 'custom'],
  decision: ['typesafe'],
  ocr: ['qwen', 'custom', 'mistral'],
  text_to_image: ['openai', 'openai_responses', 'google', 'azure_openai', 'custom', 'siliconflow', 'volcengine', 'minimax', 'runway', 'luma', 'stability'],
  text_to_video: ['volcengine', 'minimax', 'runway', 'luma', 'kling', 'pika', 'siliconflow', 'qwen'],
  tts: ['openai', 'azure_openai', 'volcengine', 'minimax'],
  stt: ['openai', 'azure_openai'],
  audio_generation: ['volcengine'],
}

const DEEPSEEK_EFFORTS = ['low', 'high', 'max']
const REASONING_LABELS = {
  none: 'reasoningEffortNone',
  minimal: 'reasoningEffortMinimal',
  low: 'reasoningEffortLow',
  medium: 'reasoningEffortMedium',
  high: 'reasoningEffortHigh',
  xhigh: 'reasoningEffortXhigh',
  max: 'reasoningEffortMax',
} as const

function isAlwaysThinkingKimi(modelId: string): boolean {
  return /^kimi-k3(?:$|\.)/i.test(modelId.trim())
}

function usesGeminiThinkingLevel(modelId: string): boolean {
  return /^(?:models\/)?(?:gemini-[34](?:\.|-)|(?:gemini-)?(?:helium|nano-banana)|gemini-robotics)/i.test(modelId.trim())
}

function usesAdaptiveClaudeThinking(modelId: string): boolean {
  return /^claude-(?:opus|sonnet|haiku|fable|mythos)-(?:4-[6-9]|[5-9])(?:-|$)/i.test(modelId.trim())
}

function getReasoningEffortOptions(provider: string, modelId: string, levels: unknown): string[] {
  const id = modelId.trim().toLowerCase()
  if (provider === 'deepseek') {
    const available = Array.isArray(levels) ? levels.filter(level => DEEPSEEK_EFFORTS.includes(level)) : []
    return ['none', ...(available.length ? available : DEEPSEEK_EFFORTS)]
  }
  if (provider === 'moonshot' && isAlwaysThinkingKimi(id)) {
    return id === 'kimi-k3.2-flash' ? ['low', 'medium', 'high', 'xhigh', 'max'] : ['low', 'high', 'max']
  }
  if (provider === 'zhipu') {
    if (/^glm-5\.[34](?:-|$)/.test(id)) return ['low', 'high', 'max']
    if (/^glm-5\.2(?:-|$)/.test(id)) return ['none', 'high', 'max']
    return []
  }
  if (provider === 'minimax') {
    if (/^minimax-m(?:4|3\.1)(?:-|$)/.test(id)) return ['low', 'medium', 'high', 'xhigh', 'max']
    return id.startsWith('deepseek-flash') ? ['none', 'low', 'high', 'max'] : []
  }
  if (provider === 'qwen' && id.startsWith('qwen3.8-omni-flash')) {
    return ['none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max']
  }
  if (provider === 'siliconflow') {
    if (/deepseek-v4/.test(id)) return ['low', 'high', 'max']
    if (id.includes('glm-5.2')) return ['low', 'medium', 'high', 'xhigh', 'max']
    return []
  }
  if (provider === 'anthropic' && usesAdaptiveClaudeThinking(id)) {
    return /-4-6(?:-|$)/.test(id) ? ['low', 'medium', 'high', 'max'] : ['low', 'medium', 'high', 'xhigh', 'max']
  }
  if (provider === 'google' && usesGeminiThinkingLevel(id)) {
    if (id.includes('gemini-3-pro')) return ['low', 'high']
    if (/gemini-(?:3-flash|3\.[156]-flash)|helium/.test(id)) {
      return id.includes('helium') ? ['minimal', 'low', 'medium', 'high', 'xhigh'] : ['minimal', 'low', 'medium', 'high']
    }
    return /gemini-4-(?:neon|hydrogen)/.test(id) ? ['low', 'medium', 'high', 'xhigh'] : ['low', 'medium', 'high']
  }
  if (provider === 'mistral') {
    if (/^mistral-large-4(?:-|$)/.test(id)) return ['low', 'medium', 'high']
    if (/^mistral-(?:small-2603|medium-3-5)(?:-|$)/.test(id)) return ['none', 'high']
    if (id === 'zai-glm-5-3') return ['low', 'high', 'max']
    return []
  }
  if (['openai', 'openai_responses', 'azure_openai'].includes(provider)) {
    if (/^gpt-6\.[23](?:-|$)/.test(id)) {
      return provider === 'openai_responses' ? ['low', 'medium', 'high', 'xhigh', 'max'] : ['low', 'medium', 'high', 'xhigh']
    }
    if (/^gpt-6(?:\.1)?-(?:luna|terra)(?:-|$)/.test(id)) return ['none', 'low', 'medium', 'high', 'xhigh', 'max']
    if (/^o[134](?:-|$)/.test(id)) return ['low', 'medium', 'high']
    if (/^gpt-5(?:-(?:mini|nano)|$)/.test(id)) return ['minimal', 'low', 'medium', 'high']
    if (/^gpt-5\.[234](?:-|$)/.test(id)) return ['none', 'low', 'medium', 'high', 'xhigh']
    if (/^gpt-5\.1(?:-|$)/.test(id)) return ['none', 'low', 'medium', 'high']
    return ['none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max']
  }
  if (provider === 'volcengine') return ['none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max']
  if (provider === 'xai') {
    if (id.startsWith('grok-4.3')) return ['none', 'low', 'medium']
    if (/^grok-(?:4\.[67]|4\.20-multi-agent)/.test(id)) return ['low', 'medium', 'high', 'xhigh']
    return ['low', 'medium', 'high']
  }
  return provider === 'ollama' ? ['none', 'low', 'medium', 'high'] : []
}

// Input/output modalities offered per model type. OCR models recognize text from
// an image or document and never take a text prompt, so TEXT is not offered as
// an input and the only output is text.
const CHAT_MODALITY_OPTIONS = {
  input: ['text', 'image', 'audio', 'video', 'file'],
  output: ['text', 'image', 'audio', 'video', 'file'],
}

// Only Mistral's document endpoint accepts a PDF alongside the image; the
// OpenAI-compatible OCR endpoints take an image alone. Offering `file` there
// would be silently dropped when capabilities are resolved server-side.
const OCR_MODALITY_OPTIONS: Record<string, { input: string[]; output: string[] }> = {
  mistral: { input: ['image', 'file'], output: ['text'] },
}
const DEFAULT_OCR_MODALITY_OPTIONS = { input: ['image'], output: ['text'] }

function getModalityOptions(
  modelType: string,
  provider: string,
): { input: string[]; output: string[] } {
  if (isChatOnly(modelType)) return CHAT_MODALITY_OPTIONS
  return OCR_MODALITY_OPTIONS[provider] ?? DEFAULT_OCR_MODALITY_OPTIONS
}

function getModelCategory(modelType: string): keyof typeof MODEL_CATEGORIES | null {
  for (const [category, types] of Object.entries(MODEL_CATEGORIES)) {
    if (types.includes(modelType)) {
      return category as keyof typeof MODEL_CATEGORIES
    }
  }
  return null
}

function isChatOnly(modelType: string): boolean {
  return modelType === 'chat'
}

// OCR models take an image or document and answer with text, so they share the
// chat model's input-modality declaration without the chat-only controls
// (inference parameters, function calling).
function supportsInputModalities(modelType: string): boolean {
  return modelType === 'chat' || modelType === 'ocr'
}

// Initialize modality state from what the model declares, keeping only what the
// type accepts. `text` is a chat default only: an OCR model never takes a text
// prompt, and the API rejects the declaration outright.
function initialModalities(
  modelType: string,
  provider: string,
  declared: unknown,
  direction: 'input' | 'output',
): string[] {
  const options = getModalityOptions(modelType, provider)
  const allowed = new Set(direction === 'input' ? options.input : options.output)
  const kept = (Array.isArray(declared) ? declared : []).filter(
    (modality): modality is string => typeof modality === 'string' && allowed.has(modality),
  )
  const textDefault = isChatOnly(modelType) || (direction === 'output' && supportsInputModalities(modelType))
  return [...new Set([...(textDefault ? ['text'] : []), ...kept])]
}

function requiresApiKey(provider: string): boolean {
  return provider !== 'ollama'
}

const MANAGED_DEFAULT_PARAM_KEYS = new Set([
  'temperature',
  'top_p',
  'frequency_penalty',
  'presence_penalty',
  'max_tokens',
  'size',
  'default_width',
  'default_height',
  'style',
  'quality',
  'background',
  'output_format',
  'output_compression',
  'style_preset',
  'image_size',
  'aspect_ratio',
  'person_generation',
  'prominent_people',
  'output_mime_type',
  'output_compression_quality',
  'duration',
  'voice',
  'speaker',
  'speed',
  'thinking',
  'reasoning_effort',
  'extra_body',
])

const MANAGED_CONFIG_KEYS = new Set([
  'api_version',
  'deployment_name',
  'thinking',
  'reasoning_effort',
  'extra_body',
])

const DEEPSEEK_THINKING_KEYS = new Set(['thinking', 'reasoning_effort'])

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function omitManagedKeys(
  source: Record<string, unknown> | null | undefined,
  managedKeys: Set<string>,
): Record<string, unknown> {
  if (!source) return {}
  return Object.fromEntries(
    Object.entries(source).filter(([key]) => !managedKeys.has(key))
  )
}

function parseJsonObject(
  value: string,
  errorMessage: string,
): { data: Record<string, unknown> | null; error?: string } {
  if (!value.trim()) {
    return { data: null }
  }

  try {
    const parsed = JSON.parse(value)
    if (!isPlainObject(parsed)) {
      return { data: null, error: errorMessage }
    }
    return { data: parsed }
  } catch {
    return { data: null, error: errorMessage }
  }
}

function parseImageSize(size: string | null | undefined): { width: number; height: number } | null {
  if (!size) return null
  const match = size.match(/^(\d+)x(\d+)$/)
  if (!match) return null
  return {
    width: parseInt(match[1], 10),
    height: parseInt(match[2], 10),
  }
}

function isOpenAICustomImageSize(size: string): boolean {
  if (!/^[1-9][0-9]{0,3}x[1-9][0-9]{0,3}$/.test(size)) return false
  const [width, height] = size.split('x').map((part) => parseInt(part, 10))
  const minDim = Math.min(width, height)
  const maxDim = Math.max(width, height)
  const area = width * height
  return (
    width % 16 === 0
    && height % 16 === 0
    && maxDim <= 3840
    && maxDim <= 3 * minDim
    && area >= 655_360
    && area <= 8_294_400
  )
}

// 分隔线组件 - 移到组件外部避免重新创建
function SectionTitle({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex items-center gap-3 text-sm font-medium text-muted-foreground">
      <span className="h-px flex-1 bg-border" />
      <span>{children}</span>
      <span className="h-px flex-1 bg-border" />
    </div>
  )
}

interface ModelDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  model?: Model | null
  onSuccess: () => void
  providers: ProviderInfo[]
  modelTypes: ModelTypeInfo[]
}

export function ModelDialog({
  open,
  onOpenChange,
  model,
  onSuccess,
  providers,
  modelTypes,
}: ModelDialogProps) {
  const t = useTranslations('models')
  const commonT = useTranslations('common')
  const getProviderName = React.useCallback((code: string) => {
    const key = `providers.${code}`
    return t.has(key) ? t(key) : code
  }, [t])
  const getModelTypeName = React.useCallback((code: string) => {
    const key = `modelTypes.${code}`
    return t.has(key) ? t(key) : code
  }, [t])
  const getReasoningEffortLabel = React.useCallback((currentProvider: string) => {
    if (['openai', 'openai_responses', 'azure_openai'].includes(currentProvider)) return t('openaiReasoningEffort')
    if (currentProvider === 'deepseek') return t('deepseekReasoningEffort')
    if (currentProvider === 'xai') return t('xaiReasoningEffort')
    return t('reasoningEffort')
  }, [t])
  const getReasoningEffortHint = React.useCallback((currentProvider: string) => {
    if (['openai', 'openai_responses', 'azure_openai'].includes(currentProvider)) return t('openaiReasoningEffortHint')
    if (currentProvider === 'deepseek') return t('deepseekReasoningEffortHint')
    if (currentProvider === 'xai') return t('xaiReasoningEffortHint')
    return t('reasoningEffortHint')
  }, [t])
  const effortLabel = (value: string) => {
    if (!value) return t('reasoningEffortDefault')
    const key = REASONING_LABELS[value as keyof typeof REASONING_LABELS]
    return key ? t(key) : value
  }
  const getThinkingTitle = React.useCallback((currentProvider: string) => {
    if (currentProvider === 'anthropic') return t('anthropicThinkingConfig')
    if (currentProvider === 'google') return t('geminiThinkingConfig')
    if (currentProvider === 'moonshot') return t('moonshotThinkingConfig')
    if (currentProvider === 'ollama') return t('ollamaThinkingConfig')
    return t('thinkingConfig')
  }, [t])
  const getThinkingHint = React.useCallback((currentProvider: string) => {
    if (currentProvider === 'anthropic') return t('anthropicThinkingEnabledHint')
    if (currentProvider === 'google') return t('geminiThinkingEnabledHint')
    if (currentProvider === 'moonshot') return t('moonshotThinkingEnabledHint')
    if (currentProvider === 'ollama') return t('ollamaThinkingEnabledHint')
    return t('thinkingEnabledHint')
  }, [t])

  const isEditing = !!model
  
  // 基本信息
  const [name, setName] = React.useState('')
  const [provider, setProvider] = React.useState('')
  const [modelId, setModelId] = React.useState('')
  const [modelType, setModelType] = React.useState('')
  const [baseUrl, setBaseUrl] = React.useState('')
  const [apiKey, setApiKey] = React.useState('')
  const [showApiKey, setShowApiKey] = React.useState(false)
  const canTestWithStoredApiKey = Boolean(
    isEditing
    && model?.has_api_key
    && requiresApiKey(provider)
    && !apiKey.trim()
  )

  // 参数
  const [contextLength, setContextLength] = React.useState('')
  const [maxOutputTokens, setMaxOutputTokens] = React.useState('')
  const [inputPrice, setInputPrice] = React.useState('')
  const [outputPrice, setOutputPrice] = React.useState('')
  
  // 推理参数
  const [temperature, setTemperature] = React.useState('')
  const [topP, setTopP] = React.useState('')
  const [frequencyPenalty, setFrequencyPenalty] = React.useState('')
  const [presencePenalty, setPresencePenalty] = React.useState('')
  const [maxTokens, setMaxTokens] = React.useState('')
  
  const [inputModalities, setInputModalities] = React.useState<string[]>(['text'])
  const [supportsFunctionCall, setSupportsFunctionCall] = React.useState(false)
  const [supportsStreaming, setSupportsStreaming] = React.useState(true)
  const [supportsJsonMode, setSupportsJsonMode] = React.useState(false)
  
  // 状态
  const [isEnabled, setIsEnabled] = React.useState(true)
  const [isDefault, setIsDefault] = React.useState(false)
  
  // 图像生成参数
  const [defaultImageSize, setDefaultImageSize] = React.useState('')
  const [defaultImageStyle, setDefaultImageStyle] = React.useState('')
  const [defaultImageQuality, setDefaultImageQuality] = React.useState('')
  const [openaiImageBackground, setOpenaiImageBackground] = React.useState('')
  const [openaiImageOutputFormat, setOpenaiImageOutputFormat] = React.useState('')
  const [openaiImageOutputCompression, setOpenaiImageOutputCompression] = React.useState('')
  const [googleImageAspectRatio, setGoogleImageAspectRatio] = React.useState('')
  const [googleImageSize, setGoogleImageSize] = React.useState('')
  const [googlePersonGeneration, setGooglePersonGeneration] = React.useState('')
  const [googleProminentPeople, setGoogleProminentPeople] = React.useState('')
  const [googleOutputMimeType, setGoogleOutputMimeType] = React.useState('')
  const [googleOutputCompressionQuality, setGoogleOutputCompressionQuality] = React.useState('')
  const [stabilityStylePreset, setStabilityStylePreset] = React.useState('')
  const [stabilityOutputFormat, setStabilityOutputFormat] = React.useState('')

  // 视频生成参数
  const [defaultVideoDuration, setDefaultVideoDuration] = React.useState('')
  const [defaultVideoAspectRatio, setDefaultVideoAspectRatio] = React.useState('')
  
  // 音频参数
  const [defaultVoice, setDefaultVoice] = React.useState('')
  const [defaultSpeed, setDefaultSpeed] = React.useState('')
  
  // Azure 配置
  const [apiVersion, setApiVersion] = React.useState('')
  const [deploymentName, setDeploymentName] = React.useState('')

  // Thinking/Reasoning 配置
  const [thinkingEnabled, setThinkingEnabled] = React.useState(false)
  const [thinkingBudget, setThinkingBudget] = React.useState('')
  const [reasoningEffort, setReasoningEffort] = React.useState('')
  const [qwenEnableSearch, setQwenEnableSearch] = React.useState(false)
  const [extraBodyText, setExtraBodyText] = React.useState('')
  const [defaultParamsExtensionText, setDefaultParamsExtensionText] = React.useState('')
  const [configExtensionText, setConfigExtensionText] = React.useState('')

  const [isLoading, setIsLoading] = React.useState(false)
  const [errors, setErrors] = React.useState<Record<string, string>>({})

  const errorPathMap = React.useMemo(() => ({
    model_id: 'modelId',
    model_type: 'modelType',
    api_key: 'apiKey',
    base_url: 'baseUrl',
    context_length: 'contextLength',
    max_output_tokens: 'maxOutputTokens',
    input_price: 'inputPrice',
    output_price: 'outputPrice',
    api_version: 'apiVersion',
    deployment_name: 'deploymentName',
    default_params: 'defaultParamsExtension',
    config: 'configExtension',
    'default_params.extra_body': 'extraBody',
    'config.api_version': 'apiVersion',
    'config.deployment_name': 'deploymentName',
  }), [])

  const summaryEntries = React.useMemo(
    () => getValidationSummaryEntries(errors, [
      'name',
      'provider',
      'modelId',
      'modelType',
      'baseUrl',
      'apiKey',
      'contextLength',
      'maxOutputTokens',
      'inputPrice',
      'outputPrice',
      'apiVersion',
      'deploymentName',
      'defaultImageSize',
      'reasoningEffort',
    ]),
    [errors]
  )

  // 测试状态
  const [isTesting, setIsTesting] = React.useState(false)
  const [testResult, setTestResult] = React.useState<{
    success: boolean
    message: string
    latency_ms?: number
  } | null>(null)
  const [discoveredModels, setDiscoveredModels] = React.useState<ModelDiscoveryItem[]>([])
  const [selectedDiscoveredModel, setSelectedDiscoveredModel] = React.useState('')
  const [isDiscoveringModels, setIsDiscoveringModels] = React.useState(false)
  const [modelDiscoveryResult, setModelDiscoveryResult] = React.useState<{
    success: boolean
    message: string
  } | null>(null)
  const [providerDisplayName, setProviderDisplayName] = React.useState('')
  const [outputModalities, setOutputModalities] = React.useState<string[]>(['text'])
  const [thinkingConfigured, setThinkingConfigured] = React.useState(false)
  const discoveredModelIds = React.useMemo(
    () => discoveredModels.map((item) => item.id),
    [discoveredModels]
  )
  const discoveredModelsById = React.useMemo(
    () => new Map(discoveredModels.map((item) => [item.id, item])),
    [discoveredModels]
  )
  const trimmedModelId = modelId.trim()
  const currentDiscoveredModel = discoveredModelsById.get(trimmedModelId)
  const savedModelCapabilities =
    model && model.model_id.trim() === trimmedModelId ? model.capabilities : undefined
  const reasoningEffortOptions = getReasoningEffortOptions(
    provider,
    modelId,
    currentDiscoveredModel?.capabilities?.reasoning_effort_levels
      ?? savedModelCapabilities?.reasoning_effort_levels,
  )
  const showReasoningEffort = isChatOnly(modelType) && reasoningEffortOptions.length > 0
  const geminiThinkingLevel = provider === 'google' && usesGeminiThinkingLevel(modelId)
  const baichuanThinkingBudget = provider === 'baichuan' && /^baichuan-m[23]$/i.test(modelId.trim())
  const glmAlwaysThinking = provider === 'zhipu' && /^glm-5\.[34](?:-|$)/i.test(modelId.trim())
  const showThinkingBudget = (provider === 'anthropic' && !usesAdaptiveClaudeThinking(modelId))
    || (provider === 'google' && !geminiThinkingLevel)
    || baichuanThinkingBudget || ['qwen', 'siliconflow'].includes(provider)
  const supportsThinking = isChatOnly(modelType) && (
    ['anthropic', 'google', 'ollama', 'qwen', 'siliconflow', 'volcengine'].includes(provider)
    || (provider === 'zhipu' && !glmAlwaysThinking)
    || (provider === 'moonshot' && !isAlwaysThinkingKimi(modelId))
    || baichuanThinkingBudget
  )

  function applyThinkingParams(defaultParams: Record<string, unknown>, config: Record<string, unknown>) {
    if (isChatOnly(modelType) && showReasoningEffort && reasoningEffort && !geminiThinkingLevel) {
      defaultParams.reasoning_effort = reasoningEffort
    }
    if (provider === 'deepseek' && reasoningEffort && isPlainObject(defaultParams.extra_body)) {
      const extra = omitManagedKeys(defaultParams.extra_body, DEEPSEEK_THINKING_KEYS)
      if (Object.keys(extra).length) defaultParams.extra_body = extra
      else delete defaultParams.extra_body
    }
    const savedThinking = model?.default_params?.thinking ?? model?.config?.thinking
    if (!supportsThinking) {
      if (provider !== 'deepseek' && savedThinking !== undefined) config.thinking = savedThinking
      return
    }
    if (!thinkingConfigured && !(geminiThinkingLevel && showReasoningEffort && reasoningEffort)) return

    const thinking: Record<string, unknown> = isPlainObject(savedThinking) ? { ...savedThinking } : {}
    if (!thinkingEnabled || (thinking.type !== 'adaptive' && thinking.type !== 'between_tools')) delete thinking.type
    delete thinking.budget
    delete thinking.budget_tokens
    delete thinking.effort
    delete thinking.reasoning_effort
    if (thinkingConfigured) thinking.enabled = thinkingEnabled
    if (showThinkingBudget && thinkingEnabled && thinkingBudget) thinking.budget_tokens = parseInt(thinkingBudget)
    if (geminiThinkingLevel) {
      if (showReasoningEffort && reasoningEffort) thinking.level = reasoningEffort
      else delete thinking.level
    }
    config.thinking = thinking
  }
  
  // 重置表单
  const resetForm = React.useCallback(() => {
    if (model) {
      setName(model.name)
      setProvider(model.provider)
      setProviderDisplayName(model.provider_display_name || '')
      setModelId(model.model_id)
      setModelType(model.model_type)
      setBaseUrl(model.base_url || '')
      setApiKey('')
      setContextLength(model.context_length?.toString() || '')
      setMaxOutputTokens(model.max_output_tokens?.toString() || '')
      setInputPrice(model.input_price?.toString() || '')
      setOutputPrice(model.output_price?.toString() || '')
      setIsEnabled(model.is_enabled)
      setIsDefault(model.is_default)
      
      const params = model.default_params || {}
      const defaultImageDimensions = (
        typeof params.default_width === 'number' && typeof params.default_height === 'number'
      )
        ? `${params.default_width}x${params.default_height}`
        : ((params.size as string) || '')
      setTemperature((params.temperature as number)?.toString() || '')
      setTopP((params.top_p as number)?.toString() || '')
      setFrequencyPenalty((params.frequency_penalty as number)?.toString() || '')
      setPresencePenalty((params.presence_penalty as number)?.toString() || '')
      setMaxTokens((params.max_tokens as number)?.toString() || '')
      setDefaultImageSize(defaultImageDimensions)
      setDefaultImageStyle((params.style as string) || '')
      setDefaultImageQuality((params.quality as string) || '')
      setOpenaiImageBackground((params.background as string) || '')
      setOpenaiImageOutputFormat((params.output_format as string) || '')
      setOpenaiImageOutputCompression((params.output_compression as number)?.toString() || '')
      setGoogleImageAspectRatio((params.aspect_ratio as string) || '')
      setGoogleImageSize((params.image_size as string) || '')
      setGooglePersonGeneration((params.person_generation as string) || '')
      setGoogleProminentPeople((params.prominent_people as string) || '')
      setGoogleOutputMimeType((params.output_mime_type as string) || '')
      setGoogleOutputCompressionQuality((params.output_compression_quality as number)?.toString() || '')
      setStabilityStylePreset((params.style_preset as string) || '')
      setStabilityOutputFormat((params.output_format as string) || '')
      setDefaultVideoDuration((params.duration as number)?.toString() || '')
      setDefaultVideoAspectRatio((params.aspect_ratio as string) || '')
      setDefaultVoice((params[model.provider === 'volcengine' && model.model_type === 'tts' ? 'speaker' : 'voice'] as string) || '')
      setDefaultSpeed((params.speed as number)?.toString() || '')
      setQwenEnableSearch(!!params.enable_search)
      const savedExtraBody = params.extra_body ?? model.config?.extra_body
      const extraBody = isPlainObject(savedExtraBody) ? savedExtraBody : {}
      const editableExtraBody = model.provider === 'deepseek'
        ? omitManagedKeys(extraBody, DEEPSEEK_THINKING_KEYS) : extraBody
      setExtraBodyText(Object.keys(editableExtraBody).length ? JSON.stringify(editableExtraBody, null, 2) : '')
      // Managed keys are lifted into their own inputs and rebuilt on save, so they
      // must be stripped here or they would be duplicated. OCR renders no
      // parameter inputs at all, so nothing is managed for it: leaving every key
      // in the textarea is what makes an edit round-trip its temperature and
      // max_tokens instead of dropping them from the update.
      const managedParamKeys =
        getModelCategory(model.model_type) === 'ocr' ? new Set<string>() : MANAGED_DEFAULT_PARAM_KEYS
      setDefaultParamsExtensionText(
        JSON.stringify(omitManagedKeys(params, managedParamKeys), null, 2)
      )

      const caps = model.capabilities || {}
      setInputModalities(initialModalities(model.model_type, model.provider, caps.input_modalities, 'input'))
      setOutputModalities(initialModalities(model.model_type, model.provider, caps.output_modalities, 'output'))
      setSupportsFunctionCall(!!caps.function_call)
      setSupportsStreaming(caps.streaming !== false)
      setSupportsJsonMode(!!caps.json_mode)
      
      const config = model.config || {}
      setApiVersion((config.api_version as string) || '')
      setDeploymentName((config.deployment_name as string) || '')
      setConfigExtensionText(
        JSON.stringify(omitManagedKeys(config, isChatOnly(model.model_type)
          ? MANAGED_CONFIG_KEYS : new Set(['api_version', 'deployment_name'])), null, 2)
      )

      // Thinking 配置
      const thinking = (params.thinking ?? config.thinking ?? (model.provider === 'deepseek' ? extraBody.thinking : undefined)) as Record<string, unknown> | boolean | undefined
      const thinkingOptions = isPlainObject(thinking) ? thinking : {}
      const isDisabled = thinking === false || thinkingOptions.type === 'disabled'
        || (thinkingOptions.type !== 'enabled' && thinkingOptions.enabled === false)
      const rawEffort = thinkingOptions.level ?? thinkingOptions.effort ?? thinkingOptions.reasoning_effort
        ?? params.reasoning_effort ?? config.reasoning_effort
        ?? (model.provider === 'deepseek' ? extraBody.reasoning_effort : undefined)
      const savedEffort = typeof rawEffort === 'string' ? rawEffort : ''
      const savedReasoningOptions = getReasoningEffortOptions(
        model.provider,
        model.model_id,
        caps.reasoning_effort_levels,
      )
      const showSavedReasoningEffort =
        isChatOnly(model.model_type) && savedReasoningOptions.length > 0
      let nextReasoningEffort = savedEffort
      if (model.provider === 'deepseek') {
        const aliases: Record<string, string> = { minimal: 'low', medium: 'high', xhigh: 'high', ultra: 'max' }
        const enabled = thinking === true || thinkingOptions.type === 'enabled' || thinkingOptions.enabled === true
        const effort = savedEffort === 'none' && enabled ? 'high' : savedEffort || (enabled ? 'high' : '')
        nextReasoningEffort = isDisabled ? 'none' : aliases[effort] ?? effort
      }
      setReasoningEffort(showSavedReasoningEffort ? nextReasoningEffort : '')
      setThinkingConfigured(thinking !== undefined && thinking !== null)
      if (typeof thinking === 'boolean') {
        setThinkingEnabled(thinking)
        setThinkingBudget('')
      } else if (thinking && typeof thinking === 'object') {
        setThinkingEnabled(!isDisabled)
        const savedBudget = thinking.budget_tokens ?? thinking.budget
        setThinkingBudget(typeof savedBudget === 'number' || typeof savedBudget === 'string' ? String(savedBudget) : '')
      } else {
        setThinkingEnabled(false)
        setThinkingBudget('')
      }
    } else {
      setName('')
      setProvider('')
      setProviderDisplayName('')
      setModelId('')
      setModelType('')
      setBaseUrl('')
      setApiKey('')
      setContextLength('')
      setMaxOutputTokens('')
      setInputPrice('')
      setOutputPrice('')
      setIsEnabled(true)
      setIsDefault(false)
      setTemperature('')
      setTopP('')
      setFrequencyPenalty('')
      setPresencePenalty('')
      setMaxTokens('')
      setInputModalities(['text'])
      setOutputModalities(['text'])
      setSupportsFunctionCall(false)
      setSupportsStreaming(true)
      setSupportsJsonMode(false)
      setDefaultImageSize('')
      setDefaultImageStyle('')
      setDefaultImageQuality('')
      setOpenaiImageBackground('')
      setOpenaiImageOutputFormat('')
      setOpenaiImageOutputCompression('')
      setGoogleImageAspectRatio('')
      setGoogleImageSize('')
      setGooglePersonGeneration('')
      setGoogleProminentPeople('')
      setGoogleOutputMimeType('')
      setGoogleOutputCompressionQuality('')
      setStabilityStylePreset('')
      setStabilityOutputFormat('')
      setDefaultVideoDuration('')
      setDefaultVideoAspectRatio('')
      setDefaultVoice('')
      setDefaultSpeed('')
      setApiVersion('')
      setDeploymentName('')
      setThinkingEnabled(false)
      setThinkingConfigured(false)
      setThinkingBudget('')
      setReasoningEffort('')
      setQwenEnableSearch(false)
      setExtraBodyText('')
      setDefaultParamsExtensionText('')
      setConfigExtensionText('')
    }
    setShowApiKey(false)
    setErrors({})
    setTestResult(null)
    setDiscoveredModels([])
    setSelectedDiscoveredModel('')
    setIsDiscoveringModels(false)
    setModelDiscoveryResult(null)
  }, [model])
  
  React.useEffect(() => {
    if (open) resetForm()
  }, [open, resetForm])
  
  // 测试模型配置
  const isOpenAIResponsesImageProvider = provider === 'openai_responses'
  const isOpenAIImageProvider = ['openai', 'openai_responses', 'azure_openai', 'custom', 'siliconflow'].includes(provider)
  const supportsCustomOpenAIImageSize = isOpenAIImageProvider && (
    trimmedModelId === 'gpt-image-2'
    || trimmedModelId.startsWith('gpt-image-2-')
    || trimmedModelId.startsWith('gpt-image-2.5-')
    || trimmedModelId.startsWith('gpt-image-2.6-')
  )
  const openAIResponsesImageModelValue = isOpenAIResponsesImageProvider
    ? parseJsonObject(defaultParamsExtensionText, '').data?.image_model
    : undefined
  const openAIResponsesImageModel =
    typeof openAIResponsesImageModelValue === 'string' ? openAIResponsesImageModelValue.trim() : ''
  const supportsExtendedOpenAIImageQuality = isOpenAIResponsesImageProvider
    ? !openAIResponsesImageModel
      || openAIResponsesImageModel.startsWith('gpt-image-2.5-')
      || openAIResponsesImageModel.startsWith('gpt-image-2.6-')
    : supportsCustomOpenAIImageSize
  const validateCustomImageSize = () => {
    const trimmed = defaultImageSize.trim()
    if (getModelCategory(modelType) === 'image' && supportsCustomOpenAIImageSize && trimmed && !isOpenAICustomImageSize(trimmed)) {
      return t('invalidCustomImageSize')
    }
    return null
  }
  const validateReasoningEffort = () => {
    if (showReasoningEffort && reasoningEffort && !reasoningEffortOptions.includes(reasoningEffort)) {
      return t('reasoningEffortUnsupported')
    }
    return null
  }
  const syncReasoningEffortForModel = (nextModelId: string, nextLevels?: unknown) => {
    const nextOptions = getReasoningEffortOptions(provider, nextModelId, nextLevels)
    if (reasoningEffort && (!isChatOnly(modelType) || !nextOptions.includes(reasoningEffort))) {
      setReasoningEffort('')
    }
    setErrors((prev) => clearValidationError(prev, 'reasoningEffort'))
  }
  const handleTestConnection = async () => {
    const newErrors: Record<string, string> = {}
    if (!provider) newErrors.provider = t('providerRequired')
    if (!modelId.trim()) newErrors.modelId = t('modelIdRequired')
    if (!modelType) newErrors.modelType = t('modelTypeRequired')
    if (
      requiresApiKey(provider)
      && !apiKey.trim()
      && !canTestWithStoredApiKey
    ) {
      newErrors.apiKey = t('apiKeyRequired')
    }
    const customImageSizeError = validateCustomImageSize()
    if (customImageSizeError) newErrors.defaultImageSize = customImageSizeError
    const reasoningEffortError = validateReasoningEffort()
    if (reasoningEffortError) newErrors.reasoningEffort = reasoningEffortError

    if (Object.keys(newErrors).length > 0) {
      setErrors((prev) => ({ ...prev, ...newErrors }))
      setTestResult(null)
      return
    }

    const extraBodyResult = parseJsonObject(extraBodyText, commonT('invalidJSON'))
    const defaultParamsExtensionResult = parseJsonObject(defaultParamsExtensionText, commonT('invalidJSON'))
    const configExtensionResult = parseJsonObject(configExtensionText, commonT('invalidJSON'))

    if (extraBodyResult.error || defaultParamsExtensionResult.error || configExtensionResult.error) {
      setErrors((prev) => ({
        ...prev,
        ...(extraBodyResult.error ? { extraBody: extraBodyResult.error } : {}),
        ...(defaultParamsExtensionResult.error ? { defaultParamsExtension: defaultParamsExtensionResult.error } : {}),
        ...(configExtensionResult.error ? { configExtension: configExtensionResult.error } : {}),
      }))
      setTestResult(null)
      return
    }

    if (modelType === 'text_to_video' && !window.confirm(t('videoTestCostWarning'))) {
      return
    }

    setIsTesting(true)
    setTestResult(null)

    try {
      const defaultParams: Record<string, unknown> = {
        ...(defaultParamsExtensionResult.data || {}),
      }
      const category = getModelCategory(modelType)
      const config: Record<string, unknown> = {
        ...(configExtensionResult.data || {}),
      }

      if (temperature) defaultParams.temperature = parseFloat(temperature)
      if (topP) defaultParams.top_p = parseFloat(topP)
      if (frequencyPenalty) defaultParams.frequency_penalty = parseFloat(frequencyPenalty)
      if (presencePenalty) defaultParams.presence_penalty = parseFloat(presencePenalty)
      if (maxTokens) defaultParams.max_tokens = parseInt(maxTokens)
      if (category === 'image') {
        const trimmedImageSize = defaultImageSize.trim()
        const parsedImageSize = parseImageSize(trimmedImageSize)
        if (parsedImageSize) {
          defaultParams.default_width = parsedImageSize.width
          defaultParams.default_height = parsedImageSize.height
        } else if (provider === 'volcengine' && trimmedImageSize) {
          defaultParams.size = trimmedImageSize
        }
        if (defaultImageStyle) defaultParams.style = defaultImageStyle
        if (defaultImageQuality) defaultParams.quality = defaultImageQuality
        if (isOpenAIImageProvider) {
          if (openaiImageBackground) defaultParams.background = openaiImageBackground
          if (openaiImageOutputFormat) defaultParams.output_format = openaiImageOutputFormat
          if (openaiImageOutputCompression) defaultParams.output_compression = parseInt(openaiImageOutputCompression)
        }
        if (isGoogleImageProvider) {
          if (googleImageAspectRatio) defaultParams.aspect_ratio = googleImageAspectRatio
          if (googleImageSize) defaultParams.image_size = googleImageSize
          if (googlePersonGeneration) defaultParams.person_generation = googlePersonGeneration
          if (googleProminentPeople) defaultParams.prominent_people = googleProminentPeople
          if (googleOutputMimeType) defaultParams.output_mime_type = googleOutputMimeType
          if (googleOutputCompressionQuality) defaultParams.output_compression_quality = parseInt(googleOutputCompressionQuality)
        }
        if (isStabilityImageProvider) {
          if (stabilityStylePreset) defaultParams.style_preset = stabilityStylePreset
          if (stabilityOutputFormat) defaultParams.output_format = stabilityOutputFormat
        }
      } else if (category === 'video') {
        if (defaultVideoDuration) defaultParams.duration = parseFloat(defaultVideoDuration)
        if (defaultVideoAspectRatio) defaultParams.aspect_ratio = defaultVideoAspectRatio
      } else if (category === 'audio') {
        if (defaultVoice) {
          defaultParams[provider === 'volcengine' && modelType === 'tts' ? 'speaker' : 'voice'] = defaultVoice
        }
        if (defaultSpeed) defaultParams.speed = parseFloat(defaultSpeed)
      }
      if (provider === 'qwen' && qwenEnableSearch) defaultParams.enable_search = true
      if (showExtraBody && extraBodyResult.data) defaultParams.extra_body = extraBodyResult.data
      if (apiVersion) config.api_version = apiVersion
      if (deploymentName) config.deployment_name = deploymentName
      applyThinkingParams(defaultParams, config)

      const result = canTestWithStoredApiKey && model
        ? await modelsApi.testConnection(model.id)
        : await modelsApi.testModelConfig({
          provider,
          model_id: modelId.trim(),
          model_type: modelType,
          base_url: baseUrl.trim() || null,
          api_key: apiKey || null,
          default_params: Object.keys(defaultParams).length > 0 ? defaultParams : null,
          config: Object.keys(config).length > 0 ? config : null,
        })

      setTestResult({
        ...result,
        message: result.message ? result.message.trim() : t('testFailed'),
      })

      if (result.success) {
        toast.success(t('testSuccess'))
      } else {
        toast.error(result.message ? result.message.trim() : t('testFailed'))
      }
    } catch (error) {
      const validationErrors = mapValidationErrors(normalizeValidationErrors(error), errorPathMap)
      if (Object.keys(validationErrors).length > 0) {
        setErrors((prev) => ({ ...prev, ...validationErrors }))
      }
      setTestResult({
        success: false,
        message: error instanceof Error && error.name === 'ApiError' && error.message ? error.message : t('testFailed'),
      })
    } finally {
      setIsTesting(false)
    }
  }

  const canDiscoverModels = Boolean(
    !isEditing
    && provider
    && baseUrl.trim()
    && (!requiresApiKey(provider) || apiKey.trim())
  )

  const handleDiscoveredModelChange = (value: string | null) => {
    if (!value) return
    const discoveredModel = discoveredModelsById.get(value)
    if (!discoveredModel) return

    const previousModelId = modelId.trim()
    setSelectedDiscoveredModel(value)
    setModelId(discoveredModel.id)
    const matchesSavedModel = Boolean(
      model && model.model_id.trim() === discoveredModel.id.trim()
    )
    syncReasoningEffortForModel(
      discoveredModel.id,
      discoveredModel.capabilities?.reasoning_effort_levels
        ?? (matchesSavedModel ? model?.capabilities?.reasoning_effort_levels : undefined),
    )
    setErrors((prev) => clearValidationError(clearValidationError(prev, 'modelId'), 'defaultImageSize'))
    if (!name.trim() || name.trim() === previousModelId) {
      setName(discoveredModel.name)
      setErrors((prev) => clearValidationError(prev, 'name'))
    }
    if (discoveredModel.context_length !== null && discoveredModel.context_length !== undefined) {
      setContextLength(String(discoveredModel.context_length))
    }
    if (discoveredModel.max_output_tokens !== null && discoveredModel.max_output_tokens !== undefined) {
      setMaxOutputTokens(String(discoveredModel.max_output_tokens))
    }
    if (discoveredModel.capabilities) {
      const capabilities = discoveredModel.capabilities
      if (Array.isArray(capabilities.input_modalities)) setInputModalities(initialModalities(modelType, provider, capabilities.input_modalities, 'input'))
      if (Array.isArray(capabilities.output_modalities)) setOutputModalities(initialModalities(modelType, provider, capabilities.output_modalities, 'output'))
      if (typeof capabilities.function_call === 'boolean') setSupportsFunctionCall(capabilities.function_call)
      if (typeof capabilities.streaming === 'boolean') setSupportsStreaming(capabilities.streaming)
      if (typeof capabilities.json_mode === 'boolean') setSupportsJsonMode(capabilities.json_mode)
    }
    setTestResult(null)
  }

  const handleModelIdInputChange = (value: string) => {
    setModelId(value)
    const normalizedValue = value.trim()
    const discoveredModel = discoveredModelsById.get(normalizedValue)
    const matchesSavedModel = Boolean(
      model && model.model_id.trim() === normalizedValue
    )
    const nextLevels = discoveredModel?.capabilities?.reasoning_effort_levels
      ?? (matchesSavedModel ? model?.capabilities?.reasoning_effort_levels : undefined)
    if (selectedDiscoveredModel !== normalizedValue) setSelectedDiscoveredModel('')
    syncReasoningEffortForModel(value, nextLevels)
    setErrors((prev) => clearValidationError(clearValidationError(prev, 'modelId'), 'defaultImageSize'))
  }

  const filterDiscoveredModel = React.useCallback(
    (value: string, query: string) => {
      const normalizedQuery = query.trim().toLocaleLowerCase()
      if (!normalizedQuery) return true
      const discoveredModel = discoveredModelsById.get(value)
      return value.toLocaleLowerCase().includes(normalizedQuery)
        || discoveredModel?.name.toLocaleLowerCase().includes(normalizedQuery)
        || false
    },
    [discoveredModelsById]
  )

  React.useEffect(() => {
    if (!canDiscoverModels) return

    let active = true
    setIsDiscoveringModels(true)
    setDiscoveredModels([])
    setSelectedDiscoveredModel('')
    setModelDiscoveryResult(null)
    const timeout = setTimeout(() => {
      void (async () => {
        try {
          const result = await modelsApi.discoverModels({
            provider,
            base_url: baseUrl.trim(),
            api_key: apiKey.trim() || null,
          })
          if (!active) return
          setDiscoveredModels(result.success ? result.models : [])
          setModelDiscoveryResult({
            success: result.success,
            message: result.message.trim(),
          })
        } catch (error) {
          if (!active) return
          const validationErrors = mapValidationErrors(
            normalizeValidationErrors(error),
            errorPathMap,
          )
          if (Object.keys(validationErrors).length > 0) {
            setErrors((prev) => ({ ...prev, ...validationErrors }))
          }
          setModelDiscoveryResult({ success: false, message: '' })
        } finally {
          if (active) setIsDiscoveringModels(false)
        }
      })()
    }, 400)

    return () => {
      active = false
      clearTimeout(timeout)
    }
  }, [apiKey, baseUrl, canDiscoverModels, errorPathMap, provider])
  
  const handleProviderChange = (value: string) => {
    const previousDefault = providers.find(p => p.code === provider)?.base_url
    setProvider(value)
    setReasoningEffort('')
    setThinkingEnabled(false)
    setThinkingConfigured(false)
    setThinkingBudget('')
    setErrors((prev) =>
      clearValidationError(clearValidationError(clearValidationError(prev, 'provider'), 'reasoningEffort'), 'defaultImageSize')
    )
    setTestResult(null)
    setDiscoveredModels([])
    setSelectedDiscoveredModel('')
    setModelDiscoveryResult(null)
    setIsDiscoveringModels(false)
    // Dropping a provider can remove an accepted modality (Mistral's PDF), so
    // prune the selection to what the new provider actually supports.
    if (supportsInputModalities(modelType)) {
      const options = getModalityOptions(modelType, value)
      setInputModalities((current) => current.filter((modality) => options.input.includes(modality)))
      setOutputModalities((current) => current.filter((modality) => options.output.includes(modality)))
    }
    if (value !== 'custom') setProviderDisplayName('')
    const usesModelSpecificEndpoint =
      (value === 'volcengine' && ['tts', 'audio_generation'].includes(modelType))
      || (value === 'luma' && ['text_to_image', 'text_to_video'].includes(modelType))
      || (value === 'minimax' && modelType === 'text_to_video')
      || (value === 'qwen' && modelType === 'text_to_video')
      || (value === 'pika' && modelType === 'text_to_video')
    if (!baseUrl || baseUrl === previousDefault) {
      const providerInfo = providers.find(p => p.code === value)
      setBaseUrl(usesModelSpecificEndpoint ? '' : providerInfo?.base_url || '')
    }
  }
  
  const handleModelTypeChange = (value: string | null) => {
    if (value) {
      setModelType(value)
      setErrors((prev) => clearValidationError(prev, 'modelType'))
      // Modality defaults follow the type: an OCR model takes an image and
      // answers with text, a chat model takes text unless told otherwise.
      if (value === 'ocr') {
        setInputModalities(['image'])
        setOutputModalities(['text'])
      } else if (value === 'chat') {
        setInputModalities(['text'])
        setOutputModalities(['text'])
      }
      const newCategory = getModelCategory(value)
      const currentCategory = getModelCategory(modelType)
      if (newCategory !== currentCategory || !PROVIDERS_BY_MODEL_TYPE[value]?.includes(provider)) {
        setProvider('')
        setBaseUrl('')
        setReasoningEffort('')
        setErrors((prev) => clearValidationError(prev, 'reasoningEffort'))
        setDiscoveredModels([])
        setSelectedDiscoveredModel('')
        setModelDiscoveryResult(null)
        setIsDiscoveringModels(false)
      }
    }
  }
  
  // 根据模型类型过滤供应商
  const filteredProviders = React.useMemo(() => {
    const allowedProviders = PROVIDERS_BY_MODEL_TYPE[modelType]
    if (!allowedProviders) return providers
    return providers.filter(p => allowedProviders.includes(p.code) || p.code === model?.provider)
  }, [model?.provider, modelType, providers])

  // 分组过滤后的供应商
  const groupedProviders = React.useMemo(() => {
    const codes = new Set(filteredProviders.map(p => p.code))
    return {
      international: PROVIDER_GROUPS.international.filter(p => codes.has(p)),
      domestic: PROVIDER_GROUPS.domestic.filter(p => codes.has(p)),
      other: PROVIDER_GROUPS.other.filter(p => codes.has(p)),
    }
  }, [filteredProviders])

  // 供应商选择 Popover 状态
  const [providerPopoverOpen, setProviderPopoverOpen] = React.useState(false)
  
  // 提交表单
  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setErrors({})
    
    const newErrors: Record<string, string> = {}
    if (!name.trim()) newErrors.name = t('nameRequired')
    if (!provider) newErrors.provider = t('providerRequired')
    if (!modelId.trim()) newErrors.modelId = t('modelIdRequired')
    if (!modelType) newErrors.modelType = t('modelTypeRequired')
    if (!isEditing && requiresApiKey(provider) && !apiKey.trim()) {
      newErrors.apiKey = t('apiKeyRequired')
    }
    
    const extraBodyResult = parseJsonObject(extraBodyText, commonT('invalidJSON'))
    const defaultParamsExtensionResult = parseJsonObject(defaultParamsExtensionText, commonT('invalidJSON'))
    const configExtensionResult = parseJsonObject(configExtensionText, commonT('invalidJSON'))

    if (extraBodyResult.error) newErrors.extraBody = extraBodyResult.error
    if (defaultParamsExtensionResult.error) newErrors.defaultParamsExtension = defaultParamsExtensionResult.error
    if (configExtensionResult.error) newErrors.configExtension = configExtensionResult.error
    const customImageSizeError = validateCustomImageSize()
    if (customImageSizeError) newErrors.defaultImageSize = customImageSizeError
    const reasoningEffortError = validateReasoningEffort()
    if (reasoningEffortError) newErrors.reasoningEffort = reasoningEffortError

    if (Object.keys(newErrors).length > 0) {
      setErrors(newErrors)
      return
    }

    setIsLoading(true)

    try {
      const defaultParams: Record<string, unknown> = {
        ...(defaultParamsExtensionResult.data || {}),
      }
      const category = getModelCategory(modelType)

      if (category === 'text') {
        if (temperature) defaultParams.temperature = parseFloat(temperature)
        if (topP) defaultParams.top_p = parseFloat(topP)
        if (frequencyPenalty) defaultParams.frequency_penalty = parseFloat(frequencyPenalty)
        if (presencePenalty) defaultParams.presence_penalty = parseFloat(presencePenalty)
        if (maxTokens) defaultParams.max_tokens = parseInt(maxTokens)
      } else if (category === 'image') {
        const trimmedImageSize = defaultImageSize.trim()
        const parsedImageSize = parseImageSize(trimmedImageSize)
        if (parsedImageSize) {
          defaultParams.default_width = parsedImageSize.width
          defaultParams.default_height = parsedImageSize.height
        } else if (provider === 'volcengine' && trimmedImageSize) {
          defaultParams.size = trimmedImageSize
        }
        if (defaultImageStyle) defaultParams.style = defaultImageStyle
        if (defaultImageQuality) defaultParams.quality = defaultImageQuality
        if (isOpenAIImageProvider) {
          if (openaiImageBackground) defaultParams.background = openaiImageBackground
          if (openaiImageOutputFormat) defaultParams.output_format = openaiImageOutputFormat
          if (openaiImageOutputCompression) defaultParams.output_compression = parseInt(openaiImageOutputCompression)
        }
        if (isGoogleImageProvider) {
          if (googleImageAspectRatio) defaultParams.aspect_ratio = googleImageAspectRatio
          if (googleImageSize) defaultParams.image_size = googleImageSize
          if (googlePersonGeneration) defaultParams.person_generation = googlePersonGeneration
          if (googleProminentPeople) defaultParams.prominent_people = googleProminentPeople
          if (googleOutputMimeType) defaultParams.output_mime_type = googleOutputMimeType
          if (googleOutputCompressionQuality) defaultParams.output_compression_quality = parseInt(googleOutputCompressionQuality)
        }
        if (isStabilityImageProvider) {
          if (stabilityStylePreset) defaultParams.style_preset = stabilityStylePreset
          if (stabilityOutputFormat) defaultParams.output_format = stabilityOutputFormat
        }
      } else if (category === 'video') {
        if (defaultVideoDuration) defaultParams.duration = parseFloat(defaultVideoDuration)
        if (defaultVideoAspectRatio) defaultParams.aspect_ratio = defaultVideoAspectRatio
      } else if (category === 'audio') {
        if (defaultVoice) {
          defaultParams[provider === 'volcengine' && modelType === 'tts' ? 'speaker' : 'voice'] = defaultVoice
        }
        if (defaultSpeed) defaultParams.speed = parseFloat(defaultSpeed)
      }
      if (provider === 'qwen' && qwenEnableSearch) defaultParams.enable_search = true
      if (showExtraBody && extraBodyResult.data) defaultParams.extra_body = extraBodyResult.data

      let capabilities: Record<string, unknown> | null = null
      if (supportsInputModalities(modelType)) {
        const currentCapabilities =
          savedModelCapabilities ?? currentDiscoveredModel?.capabilities ?? {}
        capabilities = { ...currentCapabilities }
        delete capabilities.vision
        capabilities.input_modalities = inputModalities
        capabilities.output_modalities = outputModalities
        // Function calling, streaming, and JSON mode only make sense for a model
        // that is addressed as a conversation, which OCR models are not.
        if (isChatOnly(modelType)) {
          if (supportsFunctionCall) capabilities.function_call = true
          else delete capabilities.function_call
          if (!supportsStreaming) capabilities.streaming = false
          else delete capabilities.streaming
          if (supportsJsonMode) capabilities.json_mode = true
          else delete capabilities.json_mode
        }
      }

      const config: Record<string, unknown> = {
        ...(configExtensionResult.data || {}),
      }
      if (apiVersion) config.api_version = apiVersion
      if (deploymentName) config.deployment_name = deploymentName

      // Thinking 配置
      applyThinkingParams(defaultParams, config)

      if (isEditing && model) {
        await modelsApi.updateModel(model.id, {
          name: name.trim(),
          provider_display_name: providerDisplayName.trim() || null,
          base_url: baseUrl.trim() || null,
          api_key: apiKey || undefined,
          context_length: contextLength ? parseInt(contextLength) : null,
          max_output_tokens: maxOutputTokens ? parseInt(maxOutputTokens) : null,
          input_price: inputPrice ? parseFloat(inputPrice) : null,
          output_price: outputPrice ? parseFloat(outputPrice) : null,
          default_params: Object.keys(defaultParams).length > 0 ? defaultParams : null,
          capabilities,
          config: Object.keys(config).length > 0 ? config : null,
          is_enabled: isEnabled,
          is_default: isDefault,
        })
        toast.success(t('modelUpdated'))
      } else {
        const createData: ModelCreateInput = {
          name: name.trim(),
          provider,
          model_id: modelId.trim(),
          provider_display_name: providerDisplayName.trim() || null,
          model_type: modelType,
          base_url: baseUrl.trim() || null,
          api_key: apiKey || null,
          context_length: contextLength ? parseInt(contextLength) : null,
          max_output_tokens: maxOutputTokens ? parseInt(maxOutputTokens) : null,
          input_price: inputPrice ? parseFloat(inputPrice) : null,
          output_price: outputPrice ? parseFloat(outputPrice) : null,
          default_params: Object.keys(defaultParams).length > 0 ? defaultParams : null,
          capabilities,
          config: Object.keys(config).length > 0 ? config : null,
          is_enabled: isEnabled,
          is_default: isDefault,
        }
        await modelsApi.createModel(createData)
        toast.success(t('modelCreated'))
      }
      
      onOpenChange(false)
      onSuccess()
    } catch (error: unknown) {
      const validationErrors = mapValidationErrors(normalizeValidationErrors(error), errorPathMap)
      if (Object.keys(validationErrors).length > 0) {
        setErrors(validationErrors)
      }
    } finally {
      setIsLoading(false)
    }
  }
  
  const category = modelType ? getModelCategory(modelType) : null
  const showAdvancedTab = modelType && (supportsInputModalities(modelType) || provider === 'azure_openai')
  const showParamsTab = category === 'text'
  const tabCount = 1 + (showParamsTab ? 1 : 0) + (showAdvancedTab ? 1 : 0)
  const showTabs = tabCount > 1
  const showExtraBody = isChatOnly(modelType)
  const isGoogleImageProvider = provider === 'google'
  const isStabilityImageProvider = provider === 'stability'
  const isRunwayOrLumaImageProvider = ['runway', 'luma'].includes(provider)
  const imageSizeOptions = provider === 'volcengine'
    ? VOLCENGINE_IMAGE_SIZE_OPTIONS
    : isOpenAIResponsesImageProvider
      ? OPENAI_RESPONSES_IMAGE_SIZE_OPTIONS
      : isRunwayOrLumaImageProvider
        ? RUNWAY_LUMA_IMAGE_SIZE_OPTIONS
        : DEFAULT_IMAGE_SIZE_OPTIONS
  
  // ========== 基本信息内容 ==========
  const basicInfoContent = (
    <>
      {/* 模型标识 */}
      <div className="space-y-4">
        <SectionTitle>{t('modelIdentity')}</SectionTitle>
        
        <div className="space-y-2">
          <Label htmlFor="name">{t('modelName')} *</Label>
          <Input
            id="name"
            value={name}
            onChange={(e) => {
              setName(e.target.value)
              setErrors((prev) => clearValidationError(prev, 'name'))
            }}
            placeholder={t('modelNamePlaceholder')}
            aria-invalid={!!errors.name}
          />
          <FieldError>{errors.name}</FieldError>
        </div>
        
        <div className="grid grid-cols-2 gap-4" data-testid="admin-model-dialog-provider-selection">
          <div className="space-y-2">
            <Label>{t('modelType')} *</Label>
            <Select value={modelType} onValueChange={handleModelTypeChange} disabled={isEditing}>
              <SelectTrigger data-testid="admin-model-dialog-model-type" aria-invalid={!!errors.modelType}>
                <SelectValue>{modelType ? getModelTypeName(modelType) : t('selectModelType')}</SelectValue>
              </SelectTrigger>
              <SelectContent side="bottom" alignItemWithTrigger={false}>
                {modelTypes.map((mt) => (
                  <SelectItem key={mt.code} value={mt.code}>
                    {getModelTypeName(mt.code)}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <FieldError>{errors.modelType}</FieldError>
          </div>
          
          <div className="space-y-2">
            <Label>{t('provider')} *</Label>
            <Popover open={providerPopoverOpen} onOpenChange={setProviderPopoverOpen}>
              <PopoverTrigger
                render={(props) => (
                  <Button
                    data-testid="admin-model-dialog-provider"
                    {...props}
                    type="button"
                    variant="outline"
                    role="combobox"
                    aria-expanded={providerPopoverOpen}
                    className={cn(
                      "w-full justify-between font-normal",
                      !provider && "text-muted-foreground"
                    )}
                    disabled={isEditing || !modelType}
                  >
                    <span className="flex min-w-0 items-center gap-2">
                      {provider && (
                        <ProviderIcon
                          provider={provider}
                          label={getProviderName(provider)}
                          modelId={modelId}
                          size={14}
                        />
                      )}
                      <span className="truncate">
                        {provider ? getProviderName(provider) : t('selectProvider')}
                      </span>
                    </span>
                    <svg className="ml-2 h-4 w-4 shrink-0 opacity-50" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
                    </svg>
                  </Button>
                )}
              />
              <PopoverContent className="w-[340px] p-0" align="start">
                <div className="p-3 space-y-3 max-h-[320px] overflow-y-auto">
                  {/* 国际供应商 */}
                  {groupedProviders.international.length > 0 && (
                    <div className="space-y-2">
                      <div className="text-xs font-medium text-muted-foreground px-1">{t('providerGroups.international')}</div>
                      <div className="grid grid-cols-3 gap-1.5">
                        {groupedProviders.international.map((code) => (
                          <Tooltip key={code}>
                            <TooltipTrigger
                              render={(props) => (
                                <button
                                  {...props}
                                  type="button"
                                  onClick={() => {
                                    handleProviderChange(code)
                                    setProviderPopoverOpen(false)
                                  }}
                                  className={cn(
                                    "flex items-center justify-center gap-1.5 rounded-md border px-2 py-1.5 text-sm transition-colors cursor-pointer",
                                    provider === code
                                      ? "border-primary bg-primary/10 text-primary"
                                      : "border-transparent bg-muted/50 hover:bg-muted"
                                  )}
                                >
                                  {provider === code && <Check className="h-3 w-3 shrink-0" />}
                                  <ProviderIcon
                                    provider={code}
                                    label={getProviderName(code)}
                                    size={14}
                                  />
                                  <span className="truncate">{getProviderName(code)}</span>
                                </button>
                              )}
                            />
                            <TooltipContent side="bottom">
                              {getProviderName(code)}
                            </TooltipContent>
                          </Tooltip>
                        ))}
                      </div>
                    </div>
                  )}
                  
                  {/* 国内供应商 */}
                  {groupedProviders.domestic.length > 0 && (
                    <div className="space-y-2">
                      <div className="text-xs font-medium text-muted-foreground px-1">{t('providerGroups.domestic')}</div>
                      <div className="grid grid-cols-3 gap-1.5">
                        {groupedProviders.domestic.map((code) => (
                          <Tooltip key={code}>
                            <TooltipTrigger
                              render={(props) => (
                                <button
                                  {...props}
                                  type="button"
                                  onClick={() => {
                                    handleProviderChange(code)
                                    setProviderPopoverOpen(false)
                                  }}
                                  className={cn(
                                    "flex items-center justify-center gap-1.5 rounded-md border px-2 py-1.5 text-sm transition-colors cursor-pointer",
                                    provider === code
                                      ? "border-primary bg-primary/10 text-primary"
                                      : "border-transparent bg-muted/50 hover:bg-muted"
                                  )}
                                >
                                  {provider === code && <Check className="h-3 w-3 shrink-0" />}
                                  <ProviderIcon
                                    provider={code}
                                    label={getProviderName(code)}
                                    size={14}
                                  />
                                  <span className="truncate">{getProviderName(code)}</span>
                                </button>
                              )}
                            />
                            <TooltipContent side="bottom">
                              {getProviderName(code)}
                            </TooltipContent>
                          </Tooltip>
                        ))}
                      </div>
                    </div>
                  )}
                  
                  {/* 其他 */}
                  {groupedProviders.other.length > 0 && (
                    <div className="space-y-2">
                      <div className="text-xs font-medium text-muted-foreground px-1">{t('providerGroups.other')}</div>
                      <div className="grid grid-cols-3 gap-1.5">
                        {groupedProviders.other.map((code) => (
                          <Tooltip key={code}>
                            <TooltipTrigger
                              render={(props) => (
                                <button
                                  {...props}
                                  type="button"
                                  onClick={() => {
                                    handleProviderChange(code)
                                    setProviderPopoverOpen(false)
                                  }}
                                  className={cn(
                                    "flex items-center justify-center gap-1.5 rounded-md border px-2 py-1.5 text-sm transition-colors cursor-pointer",
                                    provider === code
                                      ? "border-primary bg-primary/10 text-primary"
                                      : "border-transparent bg-muted/50 hover:bg-muted"
                                  )}
                                >
                                  {provider === code && <Check className="h-3 w-3 shrink-0" />}
                                  <ProviderIcon
                                    provider={code}
                                    label={getProviderName(code)}
                                    size={14}
                                  />
                                  <span className="truncate">{getProviderName(code)}</span>
                                </button>
                              )}
                            />
                            <TooltipContent side="bottom">
                              {getProviderName(code)}
                            </TooltipContent>
                          </Tooltip>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              </PopoverContent>
            </Popover>
            <FieldError>{errors.provider}</FieldError>
            {!modelType && <p className="text-xs text-muted-foreground">{t('selectModelTypeFirst')}</p>}
          </div>
        {provider === 'custom' && (
          <div className="space-y-2">
            <Label htmlFor="providerDisplayName">{t('providerDisplayName')}</Label>
            <Input
              id="providerDisplayName"
              value={providerDisplayName}
              onChange={(e) => setProviderDisplayName(e.target.value)}
              placeholder={t('providerDisplayNamePlaceholder')}
            />
            <p className="text-xs text-muted-foreground">{t('providerDisplayNameHint')}</p>
          </div>
        )}
        </div>
        
        <div className="space-y-2">
          <Label htmlFor="modelId">
            {provider === 'volcengine' && category === 'audio'
              ? t('volcengineResourceId')
              : t('modelId')} *
          </Label>
          {isEditing ? (
            <Input
              id="modelId"
              value={modelId}
              placeholder={t('modelIdPlaceholder')}
              disabled
              aria-invalid={!!errors.modelId}
            />
          ) : (
            <Combobox
              items={discoveredModelIds}
              value={selectedDiscoveredModel || null}
              inputValue={modelId}
              itemToStringLabel={(value) => value}
              filter={filterDiscoveredModel}
              onInputValueChange={(value, eventDetails) => {
                if (
                  eventDetails.reason === 'input-change'
                  || eventDetails.reason === 'input-clear'
                ) {
                  handleModelIdInputChange(value)
                }
              }}
              onValueChange={handleDiscoveredModelChange}
            >
              <ComboboxInput
                data-testid="admin-model-dialog-model-id"
                id="modelId"
                placeholder={t('modelIdPlaceholder')}
                className="w-full"
                showTrigger={discoveredModels.length > 0}
                autoComplete="off"
                aria-invalid={!!errors.modelId}
              />
              {discoveredModels.length > 0 && (
                <ComboboxContent>
                  <ComboboxEmpty>{commonT('noResults')}</ComboboxEmpty>
                  <ComboboxList>
                    {(discoveredModelId) => {
                      const discoveredModel = discoveredModelsById.get(discoveredModelId)
                      return (
                        <ComboboxItem key={discoveredModelId} value={discoveredModelId}>
                          {discoveredModel?.name === discoveredModelId
                            ? discoveredModelId
                            : `${discoveredModel?.name} (${discoveredModelId})`}
                        </ComboboxItem>
                      )
                    }}
                  </ComboboxList>
                </ComboboxContent>
              )}
            </Combobox>
          )}
          <FieldError>{errors.modelId}</FieldError>
          {!isEditing && (
            <p
              aria-live="polite"
              role={modelDiscoveryResult && !modelDiscoveryResult.success ? 'alert' : undefined}
              className={cn(
                'flex items-center gap-2 text-xs',
                isDiscoveringModels || !modelDiscoveryResult
                  ? 'text-muted-foreground'
                  : modelDiscoveryResult.success
                    ? 'text-green-600'
                    : 'text-destructive',
              )}
            >
              {isDiscoveringModels ? (
                <>
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  {t('modelDiscoveryLoading')}
                </>
              ) : modelDiscoveryResult ? (
                <>
                  {modelDiscoveryResult.success ? (
                    <CheckCircle2 className="h-3.5 w-3.5" />
                  ) : (
                    <XCircle className="h-3.5 w-3.5" />
                  )}
                  {modelDiscoveryResult.message || t('modelDiscoveryFailed')}
                </>
              ) : (
                t('modelDiscoveryHint')
              )}
            </p>
          )}
        </div>
      </div>
      
      {/* API 配置 */}
      <div className="space-y-4" data-testid="admin-model-dialog-api-config">
        <SectionTitle>{t('apiConfig')}</SectionTitle>
        
        <div className="grid grid-cols-2 gap-4">
          <div className="space-y-2">
            <Label htmlFor="baseUrl">{t('baseUrl')}</Label>
            <Input
              data-testid="admin-model-dialog-base-url"
              id="baseUrl"
              value={baseUrl}
              onChange={(e) => {
                setBaseUrl(e.target.value)
                setErrors((prev) => clearValidationError(prev, 'baseUrl'))
                setDiscoveredModels([])
                setSelectedDiscoveredModel('')
                setModelDiscoveryResult(null)
                setIsDiscoveringModels(false)
              }}
              placeholder={t('baseUrlPlaceholder')}
              aria-invalid={!!errors.baseUrl}
            />
            <FieldError>{errors.baseUrl}</FieldError>
            <p className="text-xs text-muted-foreground">{
              provider === 'qwen' && modelType === 'text_to_video' && /^wan2\.7/i.test(modelId.trim())
                ? t('wanWorkspaceEndpointHint') : t('baseUrlHint')
            }</p>
          </div>
          
          <div className="space-y-2">
            <Label htmlFor="apiKey">
              {provider === 'volcengine' && category === 'audio'
                ? t('volcengineApiKey')
                : t('apiKey')} {!isEditing && requiresApiKey(provider) && '*'}
            </Label>
            <div className="relative">
              <Input
                data-testid="admin-model-dialog-api-key"
                id="apiKey"
                type={showApiKey ? 'text' : 'password'}
                value={apiKey}
                onChange={(e) => {
                  setApiKey(e.target.value)
                  setErrors((prev) => clearValidationError(prev, 'apiKey'))
                  setTestResult(null)
                  setDiscoveredModels([])
                  setSelectedDiscoveredModel('')
                  setModelDiscoveryResult(null)
                  setIsDiscoveringModels(false)
                }}
                placeholder={isEditing ? t('apiKeyPlaceholderEdit') : t('apiKeyPlaceholder')}
                className="pr-10"
                aria-invalid={!!errors.apiKey}
              />
              <Button
                type="button"
                variant="ghost"
                size="icon"
                className="absolute right-0 top-0 h-full px-3"
                onClick={() => setShowApiKey(!showApiKey)}
              >
                {showApiKey ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
              </Button>
            </div>
            <FieldError>{errors.apiKey}</FieldError>
            {isEditing && model?.has_api_key && !errors.apiKey && (
              <p className="text-xs text-muted-foreground">{t('apiKeyConfigured')}</p>
            )}
          </div>
        </div>

        
        {/* 测试连接按钮和结果 */}
        <div className="space-y-2">
          <Button
            data-testid="admin-model-dialog-test-connection"
            type="button"
            variant="outline"
            size="sm"
            onClick={handleTestConnection}
            disabled={
              isTesting ||
              !provider ||
              !modelId ||
              !modelType ||
              (
                requiresApiKey(provider)
                && !apiKey.trim()
                && !canTestWithStoredApiKey
              )
            }
          >
            {isTesting ? (
              <Loader2 className="mr-2 h-4 w-4 animate-spin" />
            ) : (
              <Zap className="mr-2 h-4 w-4" />
            )}
            {t('testConnection')}
          </Button>

          {testResult && (
            <div className={`flex items-start gap-2 text-sm ${testResult.success ? 'text-green-600' : 'text-destructive'}`}>
              {testResult.success ? (
                <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
              ) : (
                <XCircle className="mt-0.5 h-4 w-4 shrink-0" />
              )}
              <span className="break-words">{testResult.message}</span>
              {testResult.latency_ms && (
                <span className="text-muted-foreground shrink-0">({testResult.latency_ms}ms)</span>
              )}
            </div>
          )}
        </div>
        </div>
      
      {/* 状态 */}
      <div className="space-y-4">
        <SectionTitle>{t('status')}</SectionTitle>
        
        <div className="grid grid-cols-2 gap-4">
          <div className="flex items-center justify-between rounded-lg border p-3 bg-muted/30">
            <div className="space-y-0.5">
              <Label className="text-sm font-medium">{t('enabled')}</Label>
              <p className="text-xs text-muted-foreground">{t('enabledHint')}</p>
            </div>
            <Switch data-testid="admin-model-dialog-enabled" checked={isEnabled} onCheckedChange={setIsEnabled} />
          </div>
          
          <div className="flex items-center justify-between rounded-lg border p-3 bg-muted/30">
            <div className="space-y-0.5">
              <Label className="text-sm font-medium">{t('default')}</Label>
              <p className="text-xs text-muted-foreground">{t('defaultHint')}</p>
            </div>
            <Switch checked={isDefault} onCheckedChange={setIsDefault} />
          </div>
        </div>
      </div>
      
      {/* 图像生成参数 */}
      {category === 'image' && (
        <div className="space-y-4">
          <SectionTitle>{t('imageSettings')}</SectionTitle>
          <div className="grid grid-cols-3 gap-4">
            <div className="space-y-2">
              <Label htmlFor={supportsCustomOpenAIImageSize ? 'defaultImageSize' : undefined}>{t('defaultImageSize')}</Label>
              {supportsCustomOpenAIImageSize ? (
                <>
                  <Input
                    id="defaultImageSize"
                    value={defaultImageSize}
                    placeholder="1536x1024"
                    aria-invalid={!!errors.defaultImageSize}
                    onChange={(event) => {
                      setDefaultImageSize(event.target.value)
                      setErrors((prev) => clearValidationError(prev, 'defaultImageSize'))
                    }}
                  />
                  <FieldError>{errors.defaultImageSize}</FieldError>
                </>
              ) : <Select value={defaultImageSize} onValueChange={(v) => v && setDefaultImageSize(v)}>
                <SelectTrigger>
                  <SelectValue>{defaultImageSize || t('selectSize')}</SelectValue>
                </SelectTrigger>
                <SelectContent side="bottom" alignItemWithTrigger={false}>
                  {imageSizeOptions.map((option) => (
                    <SelectItem key={option.value} value={option.value}>{option.label}</SelectItem>
                  ))}
                </SelectContent>
              </Select>}
            </div>

            <div className="space-y-2">
              <Label>{t('defaultImageStyle')}</Label>
              <Select value={defaultImageStyle} onValueChange={(v) => v && setDefaultImageStyle(v)}>
                <SelectTrigger>
                  <SelectValue>{defaultImageStyle ? t(`style${defaultImageStyle.charAt(0).toUpperCase()}${defaultImageStyle.slice(1)}`) : t('selectStyle')}</SelectValue>
                </SelectTrigger>
                <SelectContent side="bottom" alignItemWithTrigger={false}>
                  <SelectItem value="vivid">{t('styleVivid')}</SelectItem>
                  <SelectItem value="natural">{t('styleNatural')}</SelectItem>
                </SelectContent>
              </Select>
            </div>

            <div className="space-y-2">
              <Label>{t('defaultImageQuality')}</Label>
              <Select value={defaultImageQuality} onValueChange={(v) => v && setDefaultImageQuality(v)}>
                <SelectTrigger>
                  <SelectValue>{defaultImageQuality === 'hd' ? t('qualityHD') : defaultImageQuality ? t(`quality${defaultImageQuality.charAt(0).toUpperCase()}${defaultImageQuality.slice(1)}`) : t('selectQuality')}</SelectValue>
                </SelectTrigger>
                <SelectContent side="bottom" alignItemWithTrigger={false}>
                  {!isOpenAIResponsesImageProvider && !supportsCustomOpenAIImageSize && (
                    <>
                      <SelectItem value="standard">{t('qualityStandard')}</SelectItem>
                      <SelectItem value="hd">{t('qualityHD')}</SelectItem>
                    </>
                  )}
                  <SelectItem value="low">{t('qualityLow')}</SelectItem>
                  <SelectItem value="medium">{t('qualityMedium')}</SelectItem>
                  <SelectItem value="high">{t('qualityHigh')}</SelectItem>
                  {supportsExtendedOpenAIImageQuality && <SelectItem value="xhigh">{t('qualityXhigh')}</SelectItem>}
                  {supportsExtendedOpenAIImageQuality && <SelectItem value="max">{t('qualityMax')}</SelectItem>}
                  <SelectItem value="auto">{t('qualityAuto')}</SelectItem>
                </SelectContent>
              </Select>
            </div>
          </div>

          {isOpenAIImageProvider && (
            <div className="space-y-4">
              <SectionTitle>{t('openaiImageSettings')}</SectionTitle>
              <div className="grid grid-cols-3 gap-4">
                <div className="space-y-2">
                  <Label>{t('imageBackground')}</Label>
                  <Select value={openaiImageBackground} onValueChange={(v) => v && setOpenaiImageBackground(v)}>
                    <SelectTrigger>
                      <SelectValue>{openaiImageBackground || t('selectImageBackground')}</SelectValue>
                    </SelectTrigger>
                    <SelectContent side="bottom" alignItemWithTrigger={false}>
                      <SelectItem value="transparent">{t('imageBackgroundTransparent')}</SelectItem>
                      <SelectItem value="opaque">{t('imageBackgroundOpaque')}</SelectItem>
                      <SelectItem value="auto">{t('imageBackgroundAuto')}</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
                <div className="space-y-2">
                  <Label>{t('imageOutputFormat')}</Label>
                  <Select value={openaiImageOutputFormat} onValueChange={(v) => v && setOpenaiImageOutputFormat(v)}>
                    <SelectTrigger>
                      <SelectValue>{openaiImageOutputFormat || t('selectOutputFormat')}</SelectValue>
                    </SelectTrigger>
                    <SelectContent side="bottom" alignItemWithTrigger={false}>
                      <SelectItem value="png">PNG</SelectItem>
                      <SelectItem value="jpeg">JPEG</SelectItem>
                      <SelectItem value="webp">WebP</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
                <div className="space-y-2">
                  <Label htmlFor="openaiImageOutputCompression">{t('imageOutputCompression')}</Label>
                  <Input
                    id="openaiImageOutputCompression"
                    min="0"
                    max="100"
                    value={openaiImageOutputCompression}
                    onChange={(e) => setOpenaiImageOutputCompression(e.target.value)}
                    placeholder="100"
                  />
                </div>
              </div>
            </div>
          )}

          {isGoogleImageProvider && (
            <div className="space-y-4">
              <SectionTitle>{t('googleImageSettings')}</SectionTitle>
              <div className="grid grid-cols-3 gap-4">
                <div className="space-y-2">
                  <Label>{t('defaultGoogleAspectRatio')}</Label>
                  <Select value={googleImageAspectRatio} onValueChange={(v) => v && setGoogleImageAspectRatio(v)}>
                    <SelectTrigger>
                      <SelectValue>{googleImageAspectRatio || t('selectAspectRatio')}</SelectValue>
                    </SelectTrigger>
                    <SelectContent side="bottom" alignItemWithTrigger={false}>
                      <SelectItem value="21:9">21:9</SelectItem>
                      <SelectItem value="16:9">16:9</SelectItem>
                      <SelectItem value="4:3">4:3</SelectItem>
                      <SelectItem value="3:2">3:2</SelectItem>
                      <SelectItem value="1:1">1:1</SelectItem>
                      <SelectItem value="2:3">2:3</SelectItem>
                      <SelectItem value="3:4">3:4</SelectItem>
                      <SelectItem value="9:16">9:16</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
                <div className="space-y-2">
                  <Label>{t('defaultGoogleImageSize')}</Label>
                  <Select value={googleImageSize} onValueChange={(v) => v && setGoogleImageSize(v)}>
                    <SelectTrigger>
                      <SelectValue>{googleImageSize || t('selectGoogleImageSize')}</SelectValue>
                    </SelectTrigger>
                    <SelectContent side="bottom" alignItemWithTrigger={false}>
                      <SelectItem value="1K">1K</SelectItem>
                      <SelectItem value="2K">2K</SelectItem>
                      <SelectItem value="4K">4K</SelectItem>
                      {/^gemini-nano-banana-3(?:-|$)/i.test(modelId.trim()) && <SelectItem value="8K">8K</SelectItem>}
                    </SelectContent>
                  </Select>
                </div>
                <div className="space-y-2">
                  <Label>{t('googlePersonGeneration')}</Label>
                  <Select value={googlePersonGeneration} onValueChange={(v) => v && setGooglePersonGeneration(v)}>
                    <SelectTrigger>
                      <SelectValue>{googlePersonGeneration || t('selectGooglePersonGeneration')}</SelectValue>
                    </SelectTrigger>
                    <SelectContent side="bottom" alignItemWithTrigger={false}>
                      <SelectItem value="ALLOW_ALL">{t('googlePersonGenerationAllowAll')}</SelectItem>
                      <SelectItem value="ALLOW_ADULT">{t('googlePersonGenerationAllowAdult')}</SelectItem>
                      <SelectItem value="DONT_ALLOW">{t('googlePersonGenerationDontAllow')}</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
                <div className="space-y-2">
                  <Label>{t('googleProminentPeople')}</Label>
                  <Select value={googleProminentPeople} onValueChange={(v) => v && setGoogleProminentPeople(v)}>
                    <SelectTrigger>
                      <SelectValue>{googleProminentPeople || t('selectGoogleProminentPeople')}</SelectValue>
                    </SelectTrigger>
                    <SelectContent side="bottom" alignItemWithTrigger={false}>
                      <SelectItem value="ALLOW_ALL">{t('googleProminentPeopleAllowAll')}</SelectItem>
                      <SelectItem value="ALLOW_ADULT">{t('googleProminentPeopleAllowAdult')}</SelectItem>
                      <SelectItem value="DONT_ALLOW">{t('googleProminentPeopleDontAllow')}</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
                <div className="space-y-2">
                  <Label>{t('googleOutputMimeType')}</Label>
                  <Select value={googleOutputMimeType} onValueChange={(v) => v && setGoogleOutputMimeType(v)}>
                    <SelectTrigger>
                      <SelectValue>{googleOutputMimeType || t('selectGoogleOutputMimeType')}</SelectValue>
                    </SelectTrigger>
                    <SelectContent side="bottom" alignItemWithTrigger={false}>
                      <SelectItem value="image/png">PNG</SelectItem>
                      <SelectItem value="image/jpeg">JPEG</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
                <div className="space-y-2">
                  <Label htmlFor="googleOutputCompressionQuality">{t('googleOutputCompressionQuality')}</Label>
                  <Input
                    id="googleOutputCompressionQuality"
                    min="0"
                    max="100"
                    value={googleOutputCompressionQuality}
                    onChange={(e) => setGoogleOutputCompressionQuality(e.target.value)}
                    placeholder="90"
                  />
                </div>
              </div>
            </div>
          )}

          {isStabilityImageProvider && (
            <div className="space-y-4">
              <SectionTitle>{t('stabilityImageSettings')}</SectionTitle>
              <div className="grid grid-cols-2 gap-4">
                <div className="space-y-2">
                  <Label>{t('stabilityStylePreset')}</Label>
                  <Select value={stabilityStylePreset} onValueChange={(v) => v && setStabilityStylePreset(v)}>
                    <SelectTrigger>
                      <SelectValue>{stabilityStylePreset || t('selectStabilityStylePreset')}</SelectValue>
                    </SelectTrigger>
                    <SelectContent side="bottom" alignItemWithTrigger={false}>
                      <SelectItem value="3d-model">{t('stylePresets.3dModel')}</SelectItem>
                      <SelectItem value="analog-film">{t('stylePresets.analogFilm')}</SelectItem>
                      <SelectItem value="anime">{t('stylePresets.anime')}</SelectItem>
                      <SelectItem value="cinematic">{t('stylePresets.cinematic')}</SelectItem>
                      <SelectItem value="comic-book">{t('stylePresets.comicBook')}</SelectItem>
                      <SelectItem value="digital-art">{t('stylePresets.digitalArt')}</SelectItem>
                      <SelectItem value="enhance">{t('stylePresets.enhance')}</SelectItem>
                      <SelectItem value="fantasy-art">{t('stylePresets.fantasyArt')}</SelectItem>
                      <SelectItem value="isometric">{t('stylePresets.isometric')}</SelectItem>
                      <SelectItem value="line-art">{t('stylePresets.lineArt')}</SelectItem>
                      <SelectItem value="low-poly">{t('stylePresets.lowPoly')}</SelectItem>
                      <SelectItem value="modeling-compound">{t('stylePresets.modelingCompound')}</SelectItem>
                      <SelectItem value="neon-punk">{t('stylePresets.neonPunk')}</SelectItem>
                      <SelectItem value="origami">{t('stylePresets.origami')}</SelectItem>
                      <SelectItem value="photographic">{t('stylePresets.photographic')}</SelectItem>
                      <SelectItem value="pixel-art">{t('stylePresets.pixelArt')}</SelectItem>
                      <SelectItem value="tile-texture">{t('stylePresets.tileTexture')}</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
                <div className="space-y-2">
                  <Label>{t('imageOutputFormat')}</Label>
                  <Select value={stabilityOutputFormat} onValueChange={(v) => v && setStabilityOutputFormat(v)}>
                    <SelectTrigger>
                      <SelectValue>{stabilityOutputFormat || t('selectOutputFormat')}</SelectValue>
                    </SelectTrigger>
                    <SelectContent side="bottom" alignItemWithTrigger={false}>
                      <SelectItem value="png">PNG</SelectItem>
                      <SelectItem value="jpeg">JPEG</SelectItem>
                      <SelectItem value="webp">WebP</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
              </div>
            </div>
          )}
        </div>
      )}

      {/* 视频生成参数 */}
      {category === 'video' && (
        <div className="space-y-4">
          <SectionTitle>{t('videoSettings')}</SectionTitle>
          <div className="grid grid-cols-2 gap-4">
            <div className="space-y-2">
              <Label htmlFor="videoDuration">{t('defaultVideoDuration')}</Label>
              <div className="flex items-center gap-2">
                <Input
                  id="videoDuration"
                  step="1"
                  min="1"
                  max="30"
                  value={defaultVideoDuration}
                  onChange={(e) => setDefaultVideoDuration(e.target.value)}
                  placeholder="5"
                />
                <span className="text-sm text-muted-foreground whitespace-nowrap">
                  {t('videoDurationUnit')}
                </span>
              </div>
            </div>

            <div className="space-y-2">
              <Label>{t('defaultVideoAspectRatio')}</Label>
              <Select
                value={defaultVideoAspectRatio}
                onValueChange={(v) => v && setDefaultVideoAspectRatio(v)}
              >
                <SelectTrigger>
                  <SelectValue>
                    {defaultVideoAspectRatio || t('selectAspectRatio')}
                  </SelectValue>
                </SelectTrigger>
                <SelectContent side="bottom" alignItemWithTrigger={false}>
                  <SelectItem value="16:9">16:9</SelectItem>
                  <SelectItem value="9:16">9:16</SelectItem>
                  <SelectItem value="1:1">1:1</SelectItem>
                  <SelectItem value="4:3">4:3</SelectItem>
                  <SelectItem value="3:4">3:4</SelectItem>
                  <SelectItem value="21:9">21:9</SelectItem>
                </SelectContent>
              </Select>
            </div>
          </div>
        </div>
      )}
      
      {/* 音频参数 */}
      {category === 'audio' && modelType === 'tts' && (
        <div className="space-y-4">
          <SectionTitle>{t('audioSettings')}</SectionTitle>
          <div className="grid grid-cols-2 gap-4">
            <div className="space-y-2">
              <Label htmlFor="defaultVoice">
                {provider === 'volcengine' ? t('speakerId') : t('defaultVoice')}
              </Label>
              {provider === 'volcengine' ? (
                <Input
                  id="defaultVoice"
                  value={defaultVoice}
                  onChange={(e) => setDefaultVoice(e.target.value)}
                  placeholder={t('speakerIdPlaceholder')}
                />
              ) : (
                <Select value={defaultVoice} onValueChange={(v) => v && setDefaultVoice(v)}>
                  <SelectTrigger id="defaultVoice">
                    <SelectValue>{defaultVoice || t('selectVoice')}</SelectValue>
                  </SelectTrigger>
                  <SelectContent side="bottom" alignItemWithTrigger={false}>
                    <SelectItem value="alloy">{t('voices.alloy')}</SelectItem>
                    <SelectItem value="echo">{t('voices.echo')}</SelectItem>
                    <SelectItem value="fable">{t('voices.fable')}</SelectItem>
                    <SelectItem value="onyx">{t('voices.onyx')}</SelectItem>
                    <SelectItem value="nova">{t('voices.nova')}</SelectItem>
                    <SelectItem value="shimmer">{t('voices.shimmer')}</SelectItem>
                  </SelectContent>
                </Select>
              )}
            </div>
            
            <div className="space-y-2">
              <Label htmlFor="speed">{t('defaultSpeed')}</Label>
              <Input
                id="speed"
                step="0.1"
                min="0.25"
                max="4"
                value={defaultSpeed}
                onChange={(e) => setDefaultSpeed(e.target.value)}
                placeholder="1.0"
              />
            </div>
          </div>
        </div>
      )}
    </>
  )
  
  // ========== 参数内容 ==========
  const paramsContent = (
    <>
      <div className="space-y-4">
        <SectionTitle>{t('contextConfig')}</SectionTitle>
        <div className="grid grid-cols-2 gap-4">
          <div className="space-y-2">
            <Label htmlFor="contextLength">{t('contextLength')}</Label>
            <Input
              id="contextLength"
              value={contextLength}
              onChange={(e) => {
                setContextLength(e.target.value)
                setErrors((prev) => clearValidationError(prev, 'contextLength'))
              }}
              placeholder="128000"
              aria-invalid={!!errors.contextLength}
            />
            <FieldError>{errors.contextLength}</FieldError>
          </div>
          <div className="space-y-2">
            <Label htmlFor="maxOutputTokens">{t('maxOutputTokens')}</Label>
            <Input
              id="maxOutputTokens"
              value={maxOutputTokens}
              onChange={(e) => {
                setMaxOutputTokens(e.target.value)
                setErrors((prev) => clearValidationError(prev, 'maxOutputTokens'))
              }}
              placeholder="4096"
              aria-invalid={!!errors.maxOutputTokens}
            />
            <FieldError>{errors.maxOutputTokens}</FieldError>
          </div>
        </div>
      </div>
      
      <div className="space-y-4">
        <SectionTitle>{t('priceConfig')}</SectionTitle>
        <div className="grid grid-cols-2 gap-4">
          <div className="space-y-2">
            <Label htmlFor="inputPrice">{t('inputPrice')}</Label>
            <Input
              id="inputPrice"
              step="0.000001"
              value={inputPrice}
              onChange={(e) => {
                setInputPrice(e.target.value)
                setErrors((prev) => clearValidationError(prev, 'inputPrice'))
              }}
              placeholder="0.0"
              aria-invalid={!!errors.inputPrice}
            />
            <FieldError>{errors.inputPrice}</FieldError>
            <p className="text-xs text-muted-foreground">{t('priceUnit')}</p>
          </div>
          <div className="space-y-2">
            <Label htmlFor="outputPrice">{t('outputPrice')}</Label>
            <Input
              id="outputPrice"
              step="0.000001"
              value={outputPrice}
              onChange={(e) => {
                setOutputPrice(e.target.value)
                setErrors((prev) => clearValidationError(prev, 'outputPrice'))
              }}
              placeholder="0.0"
              aria-invalid={!!errors.outputPrice}
            />
            <FieldError>{errors.outputPrice}</FieldError>
            <p className="text-xs text-muted-foreground">{t('priceUnit')}</p>
          </div>
        </div>
      </div>
      
      {isChatOnly(modelType) && (
        <div className="space-y-4">
          <SectionTitle>{t('inferenceParams')}</SectionTitle>
          <div className="grid grid-cols-2 gap-4">
            <div className="space-y-2">
              <Label htmlFor="temperature">{t('temperature')}</Label>
              <Input
                id="temperature"
                step="0.1"
                min="0"
                max="2"
                value={temperature}
                onChange={(e) => setTemperature(e.target.value)}
                placeholder="0.7"
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="topP">{t('topP')}</Label>
              <Input
                id="topP"
                step="0.1"
                min="0"
                max="1"
                value={topP}
                onChange={(e) => setTopP(e.target.value)}
                placeholder="1.0"
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="frequencyPenalty">{t('frequencyPenalty')}</Label>
              <Input
                id="frequencyPenalty"
                step="0.1"
                min="-2"
                max="2"
                value={frequencyPenalty}
                onChange={(e) => setFrequencyPenalty(e.target.value)}
                placeholder="0"
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="presencePenalty">{t('presencePenalty')}</Label>
              <Input
                id="presencePenalty"
                step="0.1"
                min="-2"
                max="2"
                value={presencePenalty}
                onChange={(e) => setPresencePenalty(e.target.value)}
                placeholder="0"
              />
            </div>
          </div>
          <div className="space-y-2">
            <Label htmlFor="maxTokens">{t('maxTokens')}</Label>
            <Input
              id="maxTokens"
              value={maxTokens}
              onChange={(e) => setMaxTokens(e.target.value)}
              placeholder={t('maxTokensPlaceholder')}
            />
          </div>

          {(showReasoningEffort || provider === 'qwen' || showExtraBody) && (
            <div className="grid grid-cols-2 gap-4">
              {showReasoningEffort && (
                <div className="space-y-2">
                  <Label>{getReasoningEffortLabel(provider)}</Label>
                  <Select value={reasoningEffort || 'default'} onValueChange={(v) => {
                    if (!v) return
                    setReasoningEffort(v === 'default' ? '' : v)
                    setErrors((prev) => clearValidationError(prev, 'reasoningEffort'))
                  }}>
                    <SelectTrigger>
                      <SelectValue>{effortLabel(reasoningEffort)}</SelectValue>
                    </SelectTrigger>
                    <SelectContent side="bottom" alignItemWithTrigger={false}>
                      <SelectItem value="default">{t('reasoningEffortDefault')}</SelectItem>
                      {reasoningEffortOptions.map((option) => (
                        <SelectItem key={option} value={option}>{effortLabel(option)}</SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  <FieldError>{errors.reasoningEffort}</FieldError>
                  <p className="text-xs text-muted-foreground">{getReasoningEffortHint(provider)}</p>
                </div>
              )}

              {provider === 'qwen' && (
                <div className="space-y-2">
                  <div className="flex items-center justify-between">
                    <Label htmlFor="qwenEnableSearch">{t('qwenEnableSearch')}</Label>
                    <Switch
                      id="qwenEnableSearch"
                      checked={qwenEnableSearch}
                      onCheckedChange={setQwenEnableSearch}
                    />
                  </div>
                  <p className="text-xs text-muted-foreground">{t('qwenEnableSearchHint')}</p>
                </div>
              )}

              {showExtraBody && (
                <div className="space-y-2 col-span-2">
                  <Label htmlFor="extraBody">{t('extraBody')}</Label>
                  <Textarea
                    id="extraBody"
                    value={extraBodyText}
                    onChange={(e) => {
                      setExtraBodyText(e.target.value)
                      setErrors((prev) => clearValidationError(prev, 'extraBody'))
                    }}
                    placeholder={`{
  "thinking": {
    "type": "enabled"
  }
}`}
                    className="font-mono text-sm"
                    rows={6}
                    aria-invalid={!!errors.extraBody}
                  />
                  <FieldError>{errors.extraBody}</FieldError>
                  <p className="text-xs text-muted-foreground">{t('extraBodyHint')}</p>
                </div>
              )}
            </div>
          )}

          <div className="space-y-2">
            <Label htmlFor="defaultParamsExtension">{t('defaultParamsExtension')}</Label>
            <Textarea
              id="defaultParamsExtension"
              value={defaultParamsExtensionText}
              onChange={(e) => {
                setDefaultParamsExtensionText(e.target.value)
                setErrors((prev) => clearValidationError(prev, 'defaultParamsExtension'))
              }}
              placeholder="{}"
              className="font-mono text-sm"
              rows={6}
              aria-invalid={!!errors.defaultParamsExtension}
            />
            <FieldError>{errors.defaultParamsExtension}</FieldError>
            <p className="text-xs text-muted-foreground">{t('defaultParamsExtensionHint')}</p>
          </div>
        </div>
      )}
    </>
  )
  
  // ========== 高级内容 ==========

  const advancedContent = (
    <>
      {supportsInputModalities(modelType) && (
        <div className="space-y-4">
          <SectionTitle>{t('capabilities')}</SectionTitle>
          <div className="space-y-3">
            <div className="space-y-2 rounded-lg border p-3 bg-muted/30">
              <Label className="text-sm font-medium">{t('inputModalities')}</Label>
              <p className="text-xs text-muted-foreground">{t('inputModalitiesHint')}</p>
              <div className="grid grid-cols-2 gap-2">
                {getModalityOptions(modelType, provider).input.map((modality) => (
                  <label key={modality} className="flex items-center gap-2 text-sm">
                    <Checkbox checked={inputModalities.includes(modality)} disabled={modality === 'text'} onCheckedChange={(checked) => setInputModalities((current) => checked === true ? [...new Set([...current, modality])] : current.filter((item) => item !== modality))} />
                    {t(`modality.${modality}`)}
                  </label>
                ))}
              </div>
            </div>
            <div className="space-y-2 rounded-lg border p-3 bg-muted/30">
              <Label className="text-sm font-medium">{t('outputModalities')}</Label>
              <p className="text-xs text-muted-foreground">{t('outputModalitiesHint')}</p>
              <div className="grid grid-cols-2 gap-2">
                {getModalityOptions(modelType, provider).output.map((modality) => (
                  <label key={modality} className="flex items-center gap-2 text-sm">
                    <Checkbox checked={outputModalities.includes(modality)} disabled={modality === 'text'} onCheckedChange={(checked) => setOutputModalities((current) => checked === true ? [...new Set([...current, modality])] : current.filter((item) => item !== modality))} />
                    {t(`modality.${modality}`)}
                  </label>
                ))}
              </div>
            </div>
            {isChatOnly(modelType) && (
              <div className="grid grid-cols-2 gap-3">
                <div className="flex items-center justify-between rounded-lg border p-3 bg-muted/30">
                  <div className="space-y-0.5">
                    <Label className="text-sm font-medium">{t('supportsFunctionCall')}</Label>
                    <p className="text-xs text-muted-foreground">{t('supportsFunctionCallHint')}</p>
                  </div>
                  <Switch checked={supportsFunctionCall} onCheckedChange={setSupportsFunctionCall} />
                </div>
                <div className="flex items-center justify-between rounded-lg border p-3 bg-muted/30">
                  <div className="space-y-0.5">
                    <Label className="text-sm font-medium">{t('supportsStreaming')}</Label>
                    <p className="text-xs text-muted-foreground">{t('supportsStreamingHint')}</p>
                  </div>
                  <Switch checked={supportsStreaming} onCheckedChange={setSupportsStreaming} />
                </div>
                <div className="flex items-center justify-between rounded-lg border p-3 bg-muted/30">
                  <div className="space-y-0.5">
                    <Label className="text-sm font-medium">{t('supportsJsonMode')}</Label>
                    <p className="text-xs text-muted-foreground">{t('supportsJsonModeHint')}</p>
                  </div>
                  <Switch checked={supportsJsonMode} onCheckedChange={setSupportsJsonMode} />
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Thinking/Reasoning 配置 */}
      {isChatOnly(modelType) && supportsThinking && (
        <div className="space-y-4">
          <SectionTitle>{getThinkingTitle(provider)}</SectionTitle>
          <div className="space-y-4">
            <div className="flex items-center justify-between rounded-lg border p-3 bg-muted/30">
              <div className="space-y-0.5">
                <Label className="text-sm font-medium">{t('thinkingEnabled')}</Label>
                <p className="text-xs text-muted-foreground">{getThinkingHint(provider)}</p>
              </div>
              <Switch checked={thinkingEnabled} onCheckedChange={(checked) => {
                setThinkingEnabled(checked)
                setThinkingConfigured(true)
              }} />
            </div>

            {thinkingEnabled && (
              <div className="grid grid-cols-2 gap-4">
                {showThinkingBudget && (
                  <div className="space-y-2">
                    <Label htmlFor="thinkingBudget">{t('thinkingBudget')}</Label>
                    <Input
                      id="thinkingBudget"
                      value={thinkingBudget}
                      onChange={(e) => setThinkingBudget(e.target.value)}
                      placeholder={t('thinkingBudgetPlaceholder')}
                    />
                    <p className="text-xs text-muted-foreground">{t('thinkingBudgetHint')}</p>
                  </div>
                )}

              </div>
            )}
          </div>
        </div>
      )}

      {provider === 'azure_openai' && (
        <div className="space-y-4">
          <SectionTitle>{t('azureConfig')}</SectionTitle>
          <div className="grid grid-cols-2 gap-4">
            <div className="space-y-2">
              <Label htmlFor="apiVersion">{t('apiVersion')}</Label>
              <Input
                id="apiVersion"
                value={apiVersion}
                onChange={(e) => {
                  setApiVersion(e.target.value)
                  setErrors((prev) => clearValidationError(prev, 'apiVersion'))
                }}
                placeholder="2024-02-01"
                aria-invalid={!!errors.apiVersion}
              />
              <FieldError>{errors.apiVersion}</FieldError>
            </div>
            <div className="space-y-2">
              <Label htmlFor="deploymentName">{t('deploymentName')}</Label>
              <Input
                id="deploymentName"
                value={deploymentName}
                onChange={(e) => {
                  setDeploymentName(e.target.value)
                  setErrors((prev) => clearValidationError(prev, 'deploymentName'))
                }}
                placeholder={t('deploymentNamePlaceholder')}
                aria-invalid={!!errors.deploymentName}
              />
              <FieldError>{errors.deploymentName}</FieldError>
            </div>
          </div>
        </div>
      )}

      <div className="space-y-2">
        <Label htmlFor="configExtension">{t('configExtension')}</Label>
        <Textarea
          id="configExtension"
          value={configExtensionText}
          onChange={(e) => {
            setConfigExtensionText(e.target.value)
            setErrors((prev) => clearValidationError(prev, 'configExtension'))
          }}
          placeholder="{}"
          className="font-mono text-sm"
          rows={6}
          aria-invalid={!!errors.configExtension}
        />
        <FieldError>{errors.configExtension}</FieldError>
        <p className="text-xs text-muted-foreground">{t('configExtensionHint')}</p>
      </div>
    </>
  )
  
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent data-testid="admin-model-dialog" className="max-w-2xl max-h-[90vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{isEditing ? t('editModel') : t('createModel')}</DialogTitle>
          <DialogDescription>
            {isEditing ? t('editModelDescription') : t('createModelDescription')}
          </DialogDescription>
        </DialogHeader>
        
        <form onSubmit={handleSubmit} className="space-y-6">
          {summaryEntries.length > 0 && (
            <div className="rounded-md border border-destructive/30 bg-destructive/5 p-3 space-y-1">
              {summaryEntries.map(([field, message]) => (
                <FieldError key={field}>
                  {formatValidationSummaryMessage(field, message)}
                </FieldError>
              ))}
            </div>
          )}

          {showTabs ? (
            <Tabs defaultValue="basic" className="w-full">
              <TabsList className={`grid w-full grid-cols-${tabCount}`}>
                <TabsTrigger value="basic">{t('basicInfo')}</TabsTrigger>
                {showParamsTab && <TabsTrigger value="params">{t('parameters')}</TabsTrigger>}
                {showAdvancedTab && <TabsTrigger value="advanced">{t('advanced')}</TabsTrigger>}
              </TabsList>
              
              <TabsContent value="basic" className="space-y-6 mt-4">
                {basicInfoContent}
              </TabsContent>
              
              {showParamsTab && (
                <TabsContent value="params" className="space-y-6 mt-4">
                  {paramsContent}
                </TabsContent>
              )}
              
              {showAdvancedTab && (
                <TabsContent value="advanced" className="space-y-6 mt-4">
                  {advancedContent}
                </TabsContent>
              )}
            </Tabs>
          ) : (
            <div className="space-y-6">
              {basicInfoContent}
              {category === 'image' && (
                <div className="space-y-2">
                  <Label htmlFor="defaultParamsExtensionImage">{t('defaultParamsExtension')}</Label>
                  <Textarea
                    id="defaultParamsExtensionImage"
                    value={defaultParamsExtensionText}
                    onChange={(e) => {
                      setDefaultParamsExtensionText(e.target.value)
                      setErrors((prev) => clearValidationError(prev, 'defaultParamsExtension'))
                    }}
                    placeholder="{}"
                    className="font-mono text-sm"
                    rows={6}
                    aria-invalid={!!errors.defaultParamsExtension}
                  />
                  <FieldError>{errors.defaultParamsExtension}</FieldError>
                  <p className="text-xs text-muted-foreground">{t('defaultParamsExtensionHint')}</p>
                </div>
              )}
            </div>
          )}
          
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
              {commonT('cancel')}
            </Button>
            <Button type="submit" disabled={isLoading}>
              {isLoading && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
              {isEditing ? commonT('save') : commonT('create')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
