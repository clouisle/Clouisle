'use client'

import * as React from 'react'
import { useLocale, useTranslations } from '@/lib/i18n'
import { toast } from 'sonner'
import {
  Play,
  Bug,
  X,
  Loader2,
  CheckCircle2,
  XCircle,
  Clock,
  StopCircle,
  ChevronDown,
  ChevronRight,
  Copy,
  Zap,
  Bot,
  Home,
  GitBranch,
  Wrench,
  Code,
  FileText,
  MessageSquareText,
  RefreshCw,
  Infinity as InfinityIcon,
  Tags,
  Variable,
  Combine,
  Braces,
  Link,
  Workflow as WorkflowIcon,
  Sparkles,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { ScrollArea } from '@/components/ui/scroll-area'
import { Tabs, TabsList, TabsTrigger, TabsContent } from '@/components/ui/tabs'
import { FieldError } from '@/components/ui/field'
import { cn, formatDateTime, formatTime } from '@/lib/utils'
import { ApiError, getErrorMessage as getApiErrorMessage } from '@/lib/api/client'
import {
  clearValidationError,
  getValidationSummaryEntries,
  mapValidationErrors,
  normalizeValidationErrors,
  formatValidationSummaryMessage
} from '@/lib/validation'
import {
  workflowsApi,
  Workflow,
  VariableDefinition,
  WorkflowEvent,
  WorkflowPauseRequest,
  RunStatus,
} from '@/lib/api/workflows'
import {
  FileUploadInput,
  MultiFileUploadInput,
} from '@/components/chat/variable-form'
import { PauseRequestActions } from '@/components/chat/pause-request-actions'
import { Alert, AlertDescription } from '@/components/ui/alert'
import type { RunVariableDefinition } from '@/lib/utils/extract-variables'

interface WorkflowRunDrawerProps {
  workflow: Workflow | null
  variables: VariableDefinition[]  // 向后兼容，但优先从节点提取
  open: boolean
  onClose: () => void
  onNodeTracesChange?: (traces: Map<string, NodeTrace>) => void
  /**
   * Called after a debug run completes so the parent can refetch the workflow
   * definition. The backend writes inferred TypeSpecs onto each node's
   * `data.inferredSchema` during debug runs (see backend
   * `schema_inference.merge_run_into_workflow`); without a refetch the editor
   * would not show the freshly inferred fields until next page load.
   */
  onDebugRunComplete?: () => void
}

// 从工作流定义中提取开始节点的输入参数
function extractInputVariables(workflow: Workflow | null): VariableDefinition[] {
  if (!workflow?.definition?.nodes) return []
  
  // 找到开始节点 (user_input 或 trigger)
  const startNode = workflow.definition.nodes.find(
    n => n.type === 'user_input' || n.type === 'trigger' || n.type === 'start'
  )
  
  if (!startNode) return []
  
  // 从节点数据中提取 parameters
  const nodeData = startNode.data as { parameters?: Array<{
    name: string
    label?: string
    type: string
    required?: boolean
    defaultValue?: string
    description?: string
    options?: string[]
    fileConfig?: { maxSize?: number; accept?: string[]; maxFiles?: number }
  }> }
  
  const params = nodeData?.parameters || []
  
  return params.map(p => ({
    name: p.name,
    label: p.label || null,
    type: p.type || 'string',
    required: p.required ?? true,
    default: p.defaultValue,
    description: p.description,
    options: p.options,
    fileConfig: p.fileConfig,
  }))
}

// Re-export NodeTrace from shared module
export type { NodeTrace } from './node-output-renderer'
import type { NodeTrace } from './node-output-renderer'
import { nodeStatusConfig, renderNodeOutput as sharedRenderNodeOutput } from './node-output-renderer'

// 节点图标映射
const nodeTypeIcons: Record<string, React.ElementType> = {
  user_input: Home,
  trigger: Zap,
  llm: Bot,
  condition: GitBranch,
  iteration: RefreshCw,
  loop: InfinityIcon,
  decision: GitBranch,
  question_classifier: Tags,
  answer: MessageSquareText,
  sub_workflow: WorkflowIcon,
  agent: Sparkles,
  tool: Wrench,
  code: Code,
  template: FileText,
  file_to_url: Link,
  variable_aggregator: Combine,
  variable_assignment: Variable,
  parameter_extractor: Braces,
}

// 节点颜色映射
const nodeTypeColors: Record<string, string> = {
  user_input: 'bg-primary',
  trigger: 'bg-amber-500',
  llm: 'bg-blue-500',
  condition: 'bg-cyan-500',
  iteration: 'bg-cyan-500',
  loop: 'bg-cyan-500',
  decision: 'bg-violet-500',
  question_classifier: 'bg-violet-500',
  answer: 'bg-emerald-500',
  sub_workflow: 'bg-purple-500',
  agent: 'bg-indigo-500',
  tool: 'bg-emerald-500',
  code: 'bg-blue-500',
  template: 'bg-blue-500',
  file_to_url: 'bg-teal-500',
  variable_aggregator: 'bg-blue-500',
  variable_assignment: 'bg-blue-500',
  parameter_extractor: 'bg-blue-500',
}

interface NormalizedTokenUsage {
  prompt: number
  completion: number
  total: number
}

function toTokenCount(value: unknown): number {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0
    ? value
    : 0
}

function normalizeTokenUsage(value: unknown): NormalizedTokenUsage | null {
  if (typeof value === 'number') {
    return { prompt: 0, completion: 0, total: toTokenCount(value) }
  }
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    return null
  }

  const usage = value as Record<string, unknown>
  const prompt = toTokenCount(usage.prompt ?? usage.prompt_tokens)
  const completion = toTokenCount(usage.completion ?? usage.completion_tokens)
  const total = toTokenCount(usage.total ?? usage.total_tokens) || prompt + completion

  return { prompt, completion, total }
}

const statusConfig: Record<
  RunStatus,
  { label: string; icon: React.ReactNode; className: string }
> = {
  pending: {
    label: 'statusPending',
    icon: <Clock className="h-4 w-4" />,
    className: 'bg-gray-100 text-gray-700 dark:bg-gray-800 dark:text-gray-300',
  },
  waiting: {
    label: 'statusWaiting',
    icon: <Clock className="h-4 w-4" />,
    className: 'bg-amber-100 text-amber-700 dark:bg-amber-900 dark:text-amber-300',
  },
  running: {
    label: 'statusRunning',
    icon: <Loader2 className="h-4 w-4 animate-spin" />,
    className: 'bg-blue-100 text-blue-700 dark:bg-blue-900 dark:text-blue-300',
  },
  success: {
    label: 'statusSuccess',
    icon: <CheckCircle2 className="h-4 w-4" />,
    className: 'bg-green-100 text-green-700 dark:bg-green-900 dark:text-green-300',
  },
  failed: {
    label: 'statusFailed',
    icon: <XCircle className="h-4 w-4" />,
    className: 'bg-red-100 text-red-700 dark:bg-red-900 dark:text-red-300',
  },
  cancelled: {
    label: 'statusCancelled',
    icon: <StopCircle className="h-4 w-4" />,
    className: 'bg-orange-100 text-orange-700 dark:bg-orange-900 dark:text-orange-300',
  },
  timeout: {
    label: 'statusTimeout',
    icon: <Clock className="h-4 w-4" />,
    className: 'bg-yellow-100 text-yellow-700 dark:bg-yellow-900 dark:text-yellow-300',
  },
}

// nodeStatusConfig is imported from node-output-renderer

function isLikelyMessageKey(message: string): boolean {
  return /^[a-z0-9]+(?:[._-][a-z0-9]+)+$/i.test(message.trim())
}

function resolveWorkflowUiError(message: unknown, fallback: string): string {
  if (typeof message !== 'string') return fallback

  const trimmed = message.trim()
  if (!trimmed || trimmed.length > 200) return fallback
  if (isLikelyMessageKey(trimmed)) return fallback
  if (
    trimmed.includes('\n')
    || trimmed.includes('Traceback')
    || trimmed.includes('Exception')
    || trimmed.includes('HTTP ')
    || trimmed.includes('Failed to fetch')
  ) {
    return fallback
  }

  return trimmed
}

export function WorkflowRunDrawer({
  workflow,
  variables: propVariables,
  open,
  onClose,
  onNodeTracesChange,
  onDebugRunComplete,
}: WorkflowRunDrawerProps) {
  const t = useTranslations('workflow')
  const commonT = useTranslations('common')
  const chatT = useTranslations('chat.variables')
  const locale = useLocale()

  // 从工作流节点中提取输入变量，优先级：节点 parameters > prop variables
  const variables = React.useMemo<VariableDefinition[]>(() => {
    const extracted = extractInputVariables(workflow)
    return extracted.length > 0 ? extracted : propVariables
  }, [workflow, propVariables])

  // 标签页状态
  const [activeTab, setActiveTab] = React.useState<string>('input')

  // 输入值状态（文件类变量保存上传 URL / URL 数组）
  const [inputValues, setInputValues] = React.useState<Record<string, unknown>>({})
  const [fieldErrors, setFieldErrors] = React.useState<Record<string, string>>({})

  // 运行状态
  const [isRunning, setIsRunning] = React.useState(false)
  const [runId, setRunId] = React.useState<string | null>(null)
  const [runStatus, setRunStatus] = React.useState<RunStatus | null>(null)
  const [outputs, setOutputs] = React.useState<Record<string, unknown> | null>(null)
  const [totalDurationMs, setTotalDurationMs] = React.useState<number | null>(null)
  const [totalTokens, setTotalTokens] = React.useState<number>(0)
  const [errorMessage, setErrorMessage] = React.useState<string | null>(null)
  
  // 统一的流式输出（按执行顺序追加所有 answer 节点的输出）
  const [streamingOutput, setStreamingOutput] = React.useState<string>('')

  // 节点追踪状态
  const [nodeTraces, setNodeTraces] = React.useState<Map<string, NodeTrace>>(new Map())
  const [expandedNodes, setExpandedNodes] = React.useState<Set<string>>(new Set())

  // 挂起中的文件上传数（>0 时禁止启动运行，避免请求带缺失/半成品 URL）
  const [uploadingCount, setUploadingCount] = React.useState(0)
  const trackUploading = React.useCallback((uploading: boolean) => {
    setUploadingCount((count) => Math.max(0, count + (uploading ? 1 : -1)))
  }, [])

  // 通知父组件 nodeTraces 变化
  React.useEffect(() => {
    onNodeTracesChange?.(nodeTraces)
  }, [nodeTraces, onNodeTracesChange])

  // SSE 连接关闭函数
  const closeStreamRef = React.useRef<(() => void) | null>(null)

  // 运行开始时间
  const runStartTimeRef = React.useRef<string | null>(null)
  
  // 使用 ref 存储节点类型映射，避免闭包问题
  const nodeTypesRef = React.useRef<Map<string, string>>(new Map())

  // 暂停请求（运行等待外部输入时的请求表单与提交状态）
  const [pauseRequest, setPauseRequest] = React.useState<WorkflowPauseRequest | null>(null)
  const [pauseValues, setPauseValues] = React.useState<Record<string, unknown>>({})
  const [pauseSubmitting, setPauseSubmitting] = React.useState(false)
  const [pauseError, setPauseError] = React.useState<string | null>(null)
  const [pauseLoading, setPauseLoading] = React.useState(false)
  // 当前运行 ID / 已消费的 SSE 序列号 / 调试标记：
  // 暂停提交后重连流时从 lastSequence 之后开始，避免重放旧事件。
  const runIdRef = React.useRef<string | null>(null)
  const lastSequenceRef = React.useRef(0)
  const debugModeRef = React.useRef(false)

  const inlineFieldKeys = React.useMemo(
    () => variables.map((variable) => variable.name),
    [variables]
  )
  const summaryEntries = React.useMemo(
    () => getValidationSummaryEntries(fieldErrors, inlineFieldKeys),
    [fieldErrors, inlineFieldKeys]
  )
  const errorPathMap = React.useMemo(
    () => Object.fromEntries(variables.flatMap((variable) => [
      [variable.name, variable.name],
      [`inputs.${variable.name}`, variable.name],
    ])),
    [variables]
  )

  const updateInputValue = React.useCallback((name: string, value: unknown) => {
    setInputValues((prev) => ({
      ...prev,
      [name]: value,
    }))
    setFieldErrors((prev) => clearValidationError(prev, name))
  }, [])

  const buildInputs = React.useCallback(() => {
    const inputs: Record<string, unknown> = {}
    const nextErrors: Record<string, string> = {}

    for (const variable of variables) {
      const rawValue = inputValues[variable.name]
      const value = typeof rawValue === 'string' ? rawValue.trim() : rawValue
      const isEmpty = value === '' || value === undefined || value === null
        || (Array.isArray(value) && value.length === 0)

      if (isEmpty) {
        if (variable.required) {
          nextErrors[variable.name] = t('required')
        }
        continue
      }

      switch (variable.type) {
        case 'number':
          inputs[variable.name] = typeof value === 'string' ? Number(value) : value
          break
        case 'boolean':
        case 'checkbox':
          inputs[variable.name] = typeof value === 'boolean' ? value : value === 'true'
          break
        case 'array': {
          if (typeof value === 'string') {
            try {
              const parsed = JSON.parse(value)
              if (!Array.isArray(parsed)) {
                nextErrors[variable.name] = t('runDrawer.inputJsonPlaceholder', { type: t('varTypes.array') })
                break
              }
              inputs[variable.name] = parsed
            } catch {
              nextErrors[variable.name] = t('invalidJSON')
            }
          } else {
            inputs[variable.name] = value
          }
          break
        }
        case 'object': {
          if (typeof value === 'string') {
            try {
              const parsed = JSON.parse(value)
              if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) {
                nextErrors[variable.name] = t('runDrawer.inputJsonPlaceholder', { type: t('varTypes.object') })
                break
              }
              inputs[variable.name] = parsed
            } catch {
              nextErrors[variable.name] = t('invalidJSON')
            }
          } else {
            inputs[variable.name] = value
          }
          break
        }
        default:
          // text / paragraph / select / file / image / files / images 直接透传
          inputs[variable.name] = value
      }
    }

    return { inputs, nextErrors }
  }, [inputValues, t, variables])

  // 初始化输入值
  React.useEffect(() => {
    if (variables.length > 0) {
      const initialValues: Record<string, unknown> = {}
      for (const variable of variables) {
        initialValues[variable.name] = variable.default ?? ''
      }
      setInputValues(initialValues)
      setFieldErrors({})
    }
  }, [variables])

  // 清理 SSE 连接
  React.useEffect(() => {
    return () => {
      if (closeStreamRef.current) {
        closeStreamRef.current()
      }
    }
  }, [])

  // 重置状态
  const resetState = () => {
    setRunStatus(null)
    setOutputs(null)
    setTotalDurationMs(null)
    setTotalTokens(0)
    setErrorMessage(null)
    setNodeTraces(new Map())
    setExpandedNodes(new Set())
    setStreamingOutput('')
    setPauseRequest(null)
    setPauseValues({})
    setPauseSubmitting(false)
    setPauseError(null)
    setPauseLoading(false)
    runStartTimeRef.current = null
    nodeTypesRef.current.clear()
    runIdRef.current = null
    lastSequenceRef.current = 0
    debugModeRef.current = false
  }

  // 加载等待运行的最新暂停请求（workflow_waiting 事件触发；可跨多个暂停节点重复）
  const loadPauseRequest = React.useCallback(async () => {
    const currentWorkflowId = workflow?.id
    const currentRunId = runIdRef.current
    if (!currentWorkflowId || !currentRunId) return
    setPauseLoading(true)
    setPauseError(null)
    try {
      const request = await workflowsApi.getPendingPauseRequest(currentWorkflowId, currentRunId)
      setPauseRequest(request)
    } catch {
      setPauseError(t('runDrawer.pauseLoadError'))
    } finally {
      setPauseLoading(false)
    }
  }, [workflow?.id, t])

  // 处理 SSE 事件
  const handleStreamEvent = React.useCallback((event: WorkflowEvent) => {
    // 记录已消费序列号：暂停提交后重连流时从 lastSequence 之后继续
    lastSequenceRef.current = Math.max(lastSequenceRef.current, event.sequence)
    const data = event.data as Record<string, unknown>
    const nodeId = data.node_id as string | undefined

    switch (event.type) {
      case 'workflow_start':
        setRunStatus('running')
        runStartTimeRef.current = event.timestamp
        break
      case 'workflow_waiting':
        setRunStatus('waiting')
        setIsRunning(false)
        // 切换到结果标签页展示请求表单
        setActiveTab('result')
        void loadPauseRequest()
        break

      case 'workflow_complete':
        setRunStatus('success')
        setOutputs((data.outputs as Record<string, unknown>) || null)
        setTotalDurationMs(data.duration_ms as number || null)
        setIsRunning(false)
        // 完成时切换到结果标签页
        setActiveTab('result')
        break

      case 'workflow_error':
        setRunStatus('failed')
        setErrorMessage(resolveWorkflowUiError(data.error, t('runDrawer.unknownError')))
        setIsRunning(false)
        // 失败时切换到详情标签页查看错误信息
        setActiveTab('detail')
        break

      case 'node_start': {
        if (nodeId) {
          const nodeType = data.node_type as string || 'unknown'
          
          // 记录节点类型到 ref（用于 token 事件处理）
          nodeTypesRef.current.set(nodeId, nodeType)
          
          setNodeTraces((prev) => {
            const next = new Map(prev)
            next.set(nodeId, {
              nodeId,
              nodeType,
              nodeLabel: data.node_label as string || nodeId,
              status: 'running',
              startTime: event.timestamp,
              streamingContent: '',
            })
            return next
          })
        }
        break
      }

      case 'node_complete': {
        if (nodeId) {
          const nodeOutputs = data.outputs as Record<string, unknown>
          const isStreaming = data.is_streaming as boolean || false
          const nodeType = data.node_type as string || 'unknown'
          
          // 非流式 answer 节点完成 → 一次性追加到流（作为一个大的流片段）
          // 流式 answer 节点的内容已通过 token 事件追加，不需要再追加
          if (nodeType === 'answer' && nodeOutputs && !isStreaming) {
            const textOutputs = Object.values(nodeOutputs)
              .filter((v): v is string => typeof v === 'string')
              .join('')
            if (textOutputs) {
              setStreamingOutput((prev) => prev + textOutputs)
            }
          }
          
          // 更新 outputs 状态（用于详情标签页）
          if (nodeType === 'answer' && nodeOutputs) {
            setOutputs((prevOutputs) => ({
              ...prevOutputs,
              ...nodeOutputs,
            }))
          }
          
          const tokenUsage = normalizeTokenUsage(nodeOutputs?.usage)

          // 更新节点追踪
          setNodeTraces((prev) => {
            const next = new Map(prev)
            const existing = next.get(nodeId)
            next.set(nodeId, {
              ...existing,
              nodeId,
              nodeType: existing?.nodeType || nodeType,
              nodeLabel: existing?.nodeLabel || nodeId,
              status: 'success',
              endTime: event.timestamp,
              durationMs: data.duration_ms as number,
              outputs: nodeOutputs,
              tokens: tokenUsage ?? existing?.tokens,
            })
            return next
          })

          if (tokenUsage) {
            setTotalTokens((prev) => prev + tokenUsage.total)
          }
        }
        break
      }

      case 'node_error': {
        if (nodeId) {
          setNodeTraces((prev) => {
            const next = new Map(prev)
            const existing = next.get(nodeId)
            next.set(nodeId, {
              ...existing,
              nodeId,
              nodeType: existing?.nodeType || 'unknown',
              nodeLabel: existing?.nodeLabel || nodeId,
              status: 'failed',
              endTime: event.timestamp,
              error: resolveWorkflowUiError(data.error, t('runDrawer.unknownError')),
            })
            return next
          })
        }
        break
      }

      case 'node_skip': {
        if (nodeId) {
          setNodeTraces((prev) => {
            const next = new Map(prev)
            next.set(nodeId, {
              nodeId,
              nodeType: data.node_type as string || 'unknown',
              nodeLabel: data.node_label as string || nodeId,
              status: 'skipped',
            })
            return next
          })
        }
        break
      }

      case 'token': {
        const token = data.token as string || ''
        if (nodeId && token) {
          // 使用 ref 获取节点类型（避免闭包问题）
          const nodeType = nodeTypesRef.current.get(nodeId)
          
          // 更新节点追踪中的流式内容（始终更新，用于追踪标签页显示）
          setNodeTraces((prev) => {
            const next = new Map(prev)
            const existing = next.get(nodeId)
            if (existing) {
              next.set(nodeId, {
                ...existing,
                streamingContent: (existing.streamingContent || '') + token,
              })
            }
            return next
          })
          
          // 只有当 token 来自 answer 节点时，才追加到结果区
          // LLM 的 token 只在追踪区显示，不会出现在结果区
          if (nodeType === 'answer') {
            setStreamingOutput((prev) => {
              // 当收到第一个 answer token 时，切换到结果页面
              if (prev === '') {
                setActiveTab('result')
              }
              return prev + token
            })
          }
        }
        break
      }

      case 'output':
        setOutputs((data.outputs as Record<string, unknown>) || null)
        break
    }
  }, [t, loadPauseRequest])

  // 连接/重连运行流（暂停提交后恢复运行需要重新订阅，从 lastSequence 之后开始）
  const connectToStream = React.useCallback((activeRunId: string) => {
    closeStreamRef.current?.()
    closeStreamRef.current = workflowsApi.streamWorkflowRun(activeRunId, {
      fromSequence: lastSequenceRef.current,
      onEvent: handleStreamEvent,
      onError: (error) => {
        console.error('Stream error:', error)
        toast.error(t('runDrawer.streamConnectionFailed'))
        setRunStatus('failed')
        setErrorMessage(t('runDrawer.streamConnectionFailed'))
        setIsRunning(false)
      },
      onComplete: () => {
        setIsRunning(false)
        if (debugModeRef.current) {
          onDebugRunComplete?.()
        }
      },
    })
  }, [handleStreamEvent, t, onDebugRunComplete])

  // 运行工作流
  const handleRun = async (isDebug: boolean = false) => {
    if (!workflow) return

    const { inputs, nextErrors } = buildInputs()
    if (Object.keys(nextErrors).length > 0) {
      setFieldErrors(nextErrors)
      setActiveTab('input')
      return
    }

    try {
      resetState()
      setFieldErrors({})
      setIsRunning(true)
      setRunStatus('pending')

      const response = isDebug
        ? await workflowsApi.debugWorkflow(workflow.id, { inputs })
        : await workflowsApi.runWorkflow(workflow.id, { inputs })

      setRunId(response.run_id)
      runIdRef.current = response.run_id
      debugModeRef.current = isDebug

      connectToStream(response.run_id)
    } catch (error) {
      console.error('Run error:', error)
      const validationErrors = mapValidationErrors(normalizeValidationErrors(error), errorPathMap)
      if (Object.keys(validationErrors).length > 0) {
        setFieldErrors(validationErrors)
        setActiveTab('input')
      } else if (!(error instanceof ApiError)) {
        toast.error(isDebug ? t('runDrawer.debugFailed') : t('runDrawer.runFailed'))
      }
      setIsRunning(false)
      setRunStatus('failed')
      setErrorMessage(
        error instanceof Error
          ? resolveWorkflowUiError(error.message, getApiErrorMessage('requestFailed'))
          : t('runDrawer.runFailed')
      )
    }
  }

  // 取消运行
  const handleCancel = async () => {
    if (!runId) return

    try {
      const result = await workflowsApi.cancelWorkflowRun(runId)
      if (result.cancelled) {
        toast.success(t('runDrawer.cancelledRun'))
        setRunStatus('cancelled')
      } else {
        toast.info(t('runDrawer.cannotCancelRun'))
      }
    } catch {
      // toast handled by API interceptor
    }

    if (closeStreamRef.current) {
      closeStreamRef.current()
      closeStreamRef.current = null
    }
    setIsRunning(false)
  }

  // 提交暂停请求的值/审批决定；提交成功后重连流以接收恢复后的执行事件。
  // require-all 审批返回 pending 时只刷新请求（展示最新审批进度），运行保持等待。
  const handlePauseSubmit = async (values: Record<string, unknown>, comment?: string) => {
    const currentWorkflowId = workflow?.id
    const currentRunId = runIdRef.current
    if (!currentWorkflowId || !currentRunId || !pauseRequest) return

    setPauseSubmitting(true)
    setPauseError(null)
    try {
      const result = await workflowsApi.submitPauseRequest(
        currentWorkflowId,
        currentRunId,
        pauseRequest.id,
        values,
        comment,
      )
      if (result?.status === 'submitted') {
        // 运行恢复：清空请求表单并重连流（跳过已消费的序列号）
        setPauseRequest(null)
        setPauseValues({})
        setRunStatus('pending')
        setIsRunning(true)
        connectToStream(currentRunId)
      } else {
        const refreshed = await workflowsApi.getPendingPauseRequest(currentWorkflowId, currentRunId)
        setPauseRequest(refreshed)
      }
    } catch {
      setPauseError(t('runDrawer.pauseSubmitError'))
    } finally {
      setPauseSubmitting(false)
    }
  }

  // 切换节点展开
  const toggleNodeExpand = (nodeId: string) => {
    setExpandedNodes((prev) => {
      const next = new Set(prev)
      if (next.has(nodeId)) {
        next.delete(nodeId)
      } else {
        next.add(nodeId)
      }
      return next
    })
  }

  // 复制到剪贴板
  const copyToClipboard = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text)
      toast.success(t('editor.copiedToClipboard'))
    } catch {
      toast.error(t('editor.copyFailed'))
    }
  }

  // 根据节点类型渲染输出
  const renderNodeOutput = (nodeType: string, outputs: Record<string, unknown>) => {
    return sharedRenderNodeOutput(nodeType, outputs, t)
  }

  const isPublished = workflow?.status === 'published'
  const nodeTraceArray = Array.from(nodeTraces.values())

  return (
    <div data-testid="workflow-run-drawer" className={cn(
      'absolute top-14 right-2 bottom-2 w-[380px] min-w-[380px] bg-card border border-border rounded-xl shadow-xl z-40 flex flex-col overflow-hidden',
      'transform transition-all duration-200 ease-out',
      open ? 'translate-x-0 opacity-100' : 'translate-x-4 opacity-0 pointer-events-none'
    )}>
      {/* Header */}
      <div className="flex items-center justify-between p-4">
        <div className="flex items-center gap-2">
          <Play className="h-5 w-5 text-primary" />
          <span className="font-medium text-sm">
            {t('runDrawer.testRun')} {runStartTimeRef.current && (
              <span className="text-muted-foreground text-xs ml-1">
                ({formatTime(runStartTimeRef.current, locale)})
              </span>
            )}
          </span>
        </div>
        <Button variant="ghost" size="icon" onClick={onClose}>
          <X className="h-4 w-4" />
        </Button>
      </div>

      {/* Tabs */}
      <Tabs value={activeTab} onValueChange={setActiveTab} className="flex-1 flex flex-col overflow-hidden px-4 pt-2">
        <TabsList className="w-full grid grid-cols-4">
          <TabsTrigger value="input" className="text-xs">{t('runDrawer.input')}</TabsTrigger>
          <TabsTrigger value="result" className="text-xs">{t('runDrawer.result')}</TabsTrigger>
          <TabsTrigger value="detail" className="text-xs">{t('runDrawer.detail')}</TabsTrigger>
          <TabsTrigger value="trace" className="text-xs">{t('runDrawer.trace')}</TabsTrigger>
        </TabsList>

        {/* 输入标签 */}
        <TabsContent value="input" className="flex-1 m-0 mt-3 overflow-hidden">
          <ScrollArea className="h-full">
            <div className="space-y-4 p-4">
              {summaryEntries.length > 0 && (
                <div className="rounded-md border border-destructive/30 bg-destructive/5 p-3 space-y-1">
                  {summaryEntries.map(([field, message]) => (
                    <FieldError key={field}>
                      {formatValidationSummaryMessage(field, message)}
                    </FieldError>
                  ))}
                </div>
              )}

              {variables.length > 0 ? (
                variables.map((variable) => {
                  const isCheckbox = variable.type === 'checkbox'
                  const isUploadField = variable.type === 'file' || variable.type === 'image'
                    || variable.type === 'files' || variable.type === 'images'
                  return (
                  <div key={variable.name} className="space-y-2">
                    <Label className="flex items-center gap-1">
                      {variable.label || variable.name}
                      {variable.required && (
                        <span className="text-red-500">*</span>
                      )}
                    </Label>
                    {variable.description && !isCheckbox && (
                      <p className="text-xs text-muted-foreground">
                        {variable.description}
                      </p>
                    )}
                    {variable.type === 'select' ? (
                      <select
                        className="w-full rounded-md border border-input bg-background px-3 py-2 text-sm"
                        value={typeof inputValues[variable.name] === 'string' ? (inputValues[variable.name] as string) : ''}
                        onChange={(e) => updateInputValue(variable.name, e.target.value)}
                        disabled={isRunning}
                        aria-invalid={!!fieldErrors[variable.name]}
                      >
                        {!inputValues[variable.name] && (
                          <option value="" disabled>{chatT('selectPlaceholder')}</option>
                        )}
                        {(variable.options || []).map((option) => (
                          <option key={option} value={option}>{option}</option>
                        ))}
                      </select>
                    ) : variable.type === 'checkbox' ? (
                      <label className="flex items-center gap-2">
                        <input
                          type="checkbox"
                          checked={inputValues[variable.name] === true || inputValues[variable.name] === 'true'}
                          onChange={(e) => updateInputValue(variable.name, e.target.checked)}
                          disabled={isRunning}
                          aria-invalid={!!fieldErrors[variable.name]}
                        />
                        {variable.description && (
                          <span className="text-xs text-muted-foreground">{variable.description}</span>
                        )}
                      </label>
                    ) : variable.type === 'file' || variable.type === 'image' ? (
                      <FileUploadInput
                        variable={variable as unknown as RunVariableDefinition}
                        value={inputValues[variable.name]}
                        error={fieldErrors[variable.name]}
                        onChange={(value) => updateInputValue(variable.name, value)}
                        disabled={isRunning}
                        onUploadingChange={trackUploading}
                      />
                    ) : variable.type === 'files' || variable.type === 'images' ? (
                      <MultiFileUploadInput
                        variable={variable as unknown as RunVariableDefinition}
                        value={inputValues[variable.name]}
                        error={fieldErrors[variable.name]}
                        onChange={(value) => updateInputValue(variable.name, value)}
                        disabled={isRunning}
                        onUploadingChange={trackUploading}
                      />
                    ) : variable.type === 'boolean' ? (
                      <select
                        className="w-full rounded-md border border-input bg-background px-3 py-2 text-sm"
                        value={(inputValues[variable.name] as string) || 'false'}
                        onChange={(e) => updateInputValue(variable.name, e.target.value)}
                        disabled={isRunning}
                        aria-invalid={!!fieldErrors[variable.name]}
                      >
                        <option value="true">{commonT('yes')}</option>
                        <option value="false">{commonT('no')}</option>
                      </select>
                    ) : variable.type === 'array' || variable.type === 'object' ? (
                      <Textarea
                        placeholder={t('runDrawer.inputJsonPlaceholder', { type: variable.type === 'array' ? t('varTypes.array') : t('varTypes.object') })}
                        value={inputValues[variable.name] as string || ''}
                        onChange={(e) => updateInputValue(variable.name, e.target.value)}
                        disabled={isRunning}
                        rows={3}
                        aria-invalid={!!fieldErrors[variable.name]}
                      />
                    ) : variable.type === 'paragraph' ? (
                      <Textarea
                        placeholder={t('runDrawer.inputPlaceholder', { name: variable.name })}
                        value={inputValues[variable.name] as string || ''}
                        onChange={(e) => updateInputValue(variable.name, e.target.value)}
                        disabled={isRunning}
                        rows={3}
                        aria-invalid={!!fieldErrors[variable.name]}
                      />
                    ) : (
                      <Input
                        type={variable.type === 'number' ? 'number' : 'text'}
                        placeholder={t('runDrawer.inputPlaceholder', { name: variable.name })}
                        value={inputValues[variable.name] as string || ''}
                        onChange={(e) => updateInputValue(variable.name, e.target.value)}
                        disabled={isRunning}
                        aria-invalid={!!fieldErrors[variable.name]}
                      />
                    )}
                    {!isUploadField && <FieldError>{fieldErrors[variable.name]}</FieldError>}
                  </div>
                  )
                })
              ) : (
                <div className="text-sm text-muted-foreground text-center py-8">
                  {t('runDrawer.noInputParams')}
                </div>
              )}
            </div>
          </ScrollArea>
        </TabsContent>

        {/* 结果标签 */}
        <TabsContent value="result" className="flex-1 m-0 mt-3 overflow-hidden">
          <ScrollArea className="h-full p-4">
            {/* 暂停等待外部输入：展示请求表单（与开始节点输入同款控件） */}
            {runStatus === 'waiting' ? (
              <div className="space-y-3">
                {pauseLoading && (
                  <div className="flex items-center gap-2 py-4 text-sm text-muted-foreground">
                    <Loader2 className="h-4 w-4 animate-spin" />
                    {t('runDrawer.pauseLoading')}
                  </div>
                )}
                {pauseError && !pauseRequest && (
                  <Alert variant="destructive">
                    <AlertDescription>{pauseError}</AlertDescription>
                  </Alert>
                )}
                {!pauseLoading && !pauseRequest && !pauseError && (
                  <p className="py-4 text-sm text-muted-foreground">{t('runDrawer.pauseWaiting')}</p>
                )}
                {pauseRequest && workflow && runId && (
                  <PauseRequestActions
                    workflowId={workflow.id}
                    runId={runId}
                    pauseRequestId={pauseRequest.id}
                    request={pauseRequest}
                    values={pauseValues}
                    onValuesChange={setPauseValues}
                    onSubmit={(values, comment) => void handlePauseSubmit(values, comment)}
                    submitting={pauseSubmitting}
                    error={pauseError}
                    canSubmit={pauseRequest.can_submit}
                    approverNames={pauseRequest.approver_names}
                  />
                )}
              </div>
            ) : runStatus === 'running' && streamingOutput ? (
              <div className="space-y-2">
                <div className="p-3 bg-muted rounded-md text-sm whitespace-pre-wrap">
                  {streamingOutput}
                  <span className="animate-pulse text-primary">▌</span>
                </div>
              </div>
            ) : streamingOutput ? (
              <div className="space-y-2">
                <div className="flex items-center justify-end">
                  <Button
                    variant="ghost"
                    size="sm"
                    className="h-6 px-2"
                    onClick={() => copyToClipboard(streamingOutput)}
                  >
                    <Copy className="h-3 w-3 mr-1" />
                    {t('copy')}
                  </Button>
                </div>
                <div className="p-3 bg-muted rounded-md text-sm whitespace-pre-wrap">
                  {streamingOutput}
                </div>
              </div>
            ) : runStatus === 'success' && (outputs || nodeTraces.size > 0) ? (
              // 没有流式输出但有结果 - 显示 outputs 或最后一个节点的输出
              <div className="space-y-2">
                {(() => {
                  // 如果有 outputs（来自 Answer 节点），显示它
                  if (outputs && Object.keys(outputs).length > 0) {
                    const outputText = Object.values(outputs)
                      .map(v => v != null ? (typeof v === 'string' || typeof v === 'number' || typeof v === 'boolean' ? String(v) : JSON.stringify(v)) : '')
                      .filter(v => v.length > 0)
                      .join('\n')
                    if (outputText) {
                      return (
                        <>
                          <div className="flex items-center justify-end">
                            <Button
                              variant="ghost"
                              size="sm"
                              className="h-6 px-2"
                              onClick={() => copyToClipboard(outputText)}
                            >
                              <Copy className="h-3 w-3 mr-1" />
                              {t('copy')}
                            </Button>
                          </div>
                          <div className="p-3 bg-muted rounded-md text-sm whitespace-pre-wrap">
                            {outputText}
                          </div>
                        </>
                      )
                    }
                  }

                  // 否则，找最后一个成功执行的节点（非开始节点）的输出
                  const successNodes = Array.from(nodeTraces.values())
                    .filter(n => n.status === 'success' && n.outputs && n.nodeType !== 'start' && n.nodeType !== 'user_input' && n.nodeType !== 'trigger')

                  if (successNodes.length > 0) {
                    const lastNode = successNodes[successNodes.length - 1]
                    const outputKeys = Object.keys(lastNode.outputs || {})
                    // 如果只有一个输出变量，直接显示其值；否则显示整个对象
                    const outputValue = outputKeys.length === 1
                      ? lastNode.outputs![outputKeys[0]]
                      : lastNode.outputs
                    const outputJson = JSON.stringify(outputValue, null, 2)
                    return (
                      <>
                        <div className="flex items-center justify-between">
                          <span className="text-xs text-muted-foreground">
                            {t('runDrawer.fromNode', { name: lastNode.nodeLabel })}{outputKeys.length === 1 && ` (${outputKeys[0]})`}
                          </span>
                          <Button
                            variant="ghost"
                            size="sm"
                            className="h-6 px-2"
                            onClick={() => copyToClipboard(outputJson)}
                          >
                            <Copy className="h-3 w-3 mr-1" />
                            {t('copy')}
                          </Button>
                        </div>
                        <pre className="p-3 bg-muted rounded-md text-xs overflow-x-auto whitespace-pre-wrap">
                          {outputJson}
                        </pre>
                      </>
                    )
                  }
                  
                  return (
                    <div className="text-sm text-muted-foreground text-center py-8">
                      {t('runDrawer.noOutputResult')}
                    </div>
                  )
                })()}
              </div>
            ) : runStatus === 'failed' ? (
              <div className="flex flex-col items-center justify-center py-8 text-center">
                <XCircle className="h-12 w-12 text-red-500 mb-4" />
                <p className="text-sm text-red-500 font-medium">{t('runDrawer.executionFailed')}</p>
                {errorMessage && (
                  <p className="text-xs text-muted-foreground mt-2 max-w-full break-all">
                    {errorMessage}
                  </p>
                )}
              </div>
            ) : runStatus === 'running' ? (
              <div className="flex flex-col items-center justify-center py-8">
                <Loader2 className="h-8 w-8 animate-spin text-primary mb-4" />
                <p className="text-sm text-muted-foreground">{t('runDrawer.executing')}</p>
              </div>
            ) : (
              <div className="text-sm text-muted-foreground text-center py-8">
                {t('runDrawer.resultPlaceholder')}
              </div>
            )}
          </ScrollArea>
        </TabsContent>

        {/* 详情标签 */}
        <TabsContent value="detail" className="flex-1 m-0 mt-3 overflow-hidden">
          <ScrollArea className="h-full p-4">
            <div className="space-y-4">
              {/* 状态卡片 */}
              {runStatus && (
                <div className="p-3 rounded-lg bg-muted/50">
                  <div className="grid grid-cols-3 gap-4 text-center">
                    <div>
                      <div className="text-xs text-muted-foreground mb-1">{t('runDrawer.statusLabel')}</div>
                      <div className={cn(
                        'inline-flex items-center gap-1 px-2 py-0.5 rounded text-xs font-medium',
                        statusConfig[runStatus].className,
                      )}>
                        {statusConfig[runStatus].icon}
                        {t('runDrawer.' + statusConfig[runStatus].label)}
                      </div>
                    </div>
                    <div>
                      <div className="text-xs text-muted-foreground mb-1">{t('runDrawer.runTime')}</div>
                      <div className="text-sm font-medium">
                        {totalDurationMs !== null ? `${(totalDurationMs / 1000).toFixed(3)}s` : '-'}
                      </div>
                    </div>
                    <div>
                      <div className="text-xs text-muted-foreground mb-1">{t('nodeConfig.totalTokens')}</div>
                      <div className="text-sm font-medium">
                        {totalTokens.toLocaleString()}
                      </div>
                    </div>
                  </div>
                </div>
              )}

              {/* 输入 JSON */}
              <div className="space-y-2">
                <div className="flex items-center justify-between">
                  <span className="text-sm font-medium">{t('runDrawer.inputSection')}</span>
                  <Button
                    variant="ghost"
                    size="sm"
                    className="h-6 px-2"
                    onClick={() => copyToClipboard(JSON.stringify(
                      Object.fromEntries(
                        variables.map(v => [v.name, inputValues[v.name] || v.default || ''])
                      ),
                      null,
                      2
                    ))}
                  >
                    <Copy className="h-3 w-3" />
                  </Button>
                </div>
                <pre className="p-3 bg-muted rounded-md text-xs overflow-x-auto max-h-40">
                  {JSON.stringify(
                    Object.fromEntries(
                      variables.map(v => [v.name, inputValues[v.name] || v.default || ''])
                    ),
                    null,
                    2
                  )}
                </pre>
              </div>

              {/* 输出 JSON */}
              {outputs && (
                <div className="space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="text-sm font-medium">{t('runDrawer.outputSection')}</span>
                    <Button
                      variant="ghost"
                      size="sm"
                      className="h-6 px-2"
                      onClick={() => copyToClipboard(JSON.stringify(outputs, null, 2))}
                    >
                      <Copy className="h-3 w-3" />
                    </Button>
                  </div>
                  <pre className="p-3 bg-muted rounded-md text-xs overflow-x-auto max-h-60">
                    {JSON.stringify(outputs, null, 2)}
                  </pre>
                </div>
              )}

              {/* 错误信息 */}
              {errorMessage && (
                <div className="space-y-2">
                  <span className="text-sm font-medium text-red-500">{t('runDrawer.errorInfo')}</span>
                  <div className="p-3 bg-red-50 dark:bg-red-900/20 rounded-md text-xs text-red-600 dark:text-red-400">
                    {errorMessage}
                  </div>
                </div>
              )}

              {/* 元数据 */}
              {runId && (
                <div className="space-y-2 pt-4 border-t">
                  <span className="text-sm font-medium">{t('runDrawer.metadata')}</span>
                  <div className="grid grid-cols-2 gap-y-2 text-xs">
                    <div className="text-muted-foreground">{t('runDrawer.runIdLabel')}</div>
                    <Tooltip>
                      <TooltipTrigger render={<div />} className="font-mono truncate cursor-default">
                        {runId}
                      </TooltipTrigger>
                      <TooltipContent>{runId}</TooltipContent>
                    </Tooltip>
                    {runStartTimeRef.current && (
                      <>
                        <div className="text-muted-foreground">{t('runDrawer.startTime')}</div>
                        <div>{formatDateTime(runStartTimeRef.current, locale)}</div>
                      </>
                    )}
                  </div>
                </div>
              )}
            </div>
          </ScrollArea>
        </TabsContent>

        {/* 追踪标签 */}
        <TabsContent value="trace" className="flex-1 m-0 mt-3 overflow-hidden">
          <ScrollArea className="h-full p-4">
            {nodeTraceArray.length > 0 ? (
              <div className="space-y-2">
                {nodeTraceArray.map((trace) => {
                  const IconComponent = nodeTypeIcons[trace.nodeType] || FileText
                  const colorClass = nodeTypeColors[trace.nodeType] || 'bg-gray-500'
                  const StatusIcon = nodeStatusConfig[trace.status]?.icon || Clock
                  const isExpanded = expandedNodes.has(trace.nodeId)

                  return (
                    <div
                      key={trace.nodeId}
                      className="border rounded-lg overflow-hidden"
                    >
                      {/* 节点头部 */}
                      <div
                        className="flex items-center gap-2 p-3 cursor-pointer hover:bg-muted/50 transition-colors"
                        onClick={() => toggleNodeExpand(trace.nodeId)}
                      >
                        {isExpanded ? (
                          <ChevronDown className="h-4 w-4 text-muted-foreground" />
                        ) : (
                          <ChevronRight className="h-4 w-4 text-muted-foreground" />
                        )}
                        <div className={cn(
                          'h-7 w-7 rounded-lg flex items-center justify-center text-white',
                          colorClass
                        )}>
                          <IconComponent className="h-4 w-4" />
                        </div>
                        <span className="flex-1 text-sm font-medium truncate">
                          {trace.nodeLabel}
                        </span>
                        <span className="text-xs text-muted-foreground mr-2">
                          {trace.durationMs !== undefined
                            ? `${trace.durationMs.toFixed(3)} ms`
                            : trace.status === 'running'
                            ? '...'
                            : ''}
                        </span>
                        <StatusIcon className={cn('h-4 w-4', nodeStatusConfig[trace.status]?.className)} />
                      </div>

                      {/* 展开详情 */}
                      {isExpanded && (
                        <div className="border-t bg-muted/30 p-3 space-y-3">
                          {/* 状态信息 */}
                          <div className="flex items-center gap-4 text-xs">
                            <div>
                              <span className="text-muted-foreground">{t('runDrawer.nodeType')}</span>
                              <span className="font-medium">{trace.nodeType}</span>
                            </div>
                            <div>
                              <span className="text-muted-foreground">{t('runDrawer.nodeStatus')}</span>
                              <span className={cn(
                                'font-medium',
                                trace.status === 'success' && 'text-green-600',
                                trace.status === 'failed' && 'text-red-600',
                                trace.status === 'running' && 'text-blue-600',
                                trace.status === 'skipped' && 'text-gray-400',
                              )}>
                                {t(`runDrawer.status${trace.status.charAt(0).toUpperCase()}${trace.status.slice(1)}`)}
                              </span>
                            </div>
                            {trace.durationMs !== undefined && (
                              <div>
                                <span className="text-muted-foreground">{t('runDrawer.nodeTime')}</span>
                                <span className="font-medium">{trace.durationMs.toFixed(3)}ms</span>
                              </div>
                            )}
                          </div>

                          {/* Token 信息（LLM 节点） */}
                          {trace.tokens && (trace.tokens.total ?? 0) > 0 && (
                            <div className="flex items-center gap-4 text-xs">
                              <div>
                                <span className="text-muted-foreground">{t('runDrawer.tokenPrompt')}</span>
                                <span>{trace.tokens.prompt || 0}</span>
                              </div>
                              <div>
                                <span className="text-muted-foreground">{t('runDrawer.tokenCompletion')}</span>
                                <span>{trace.tokens.completion || 0}</span>
                              </div>
                              <div>
                                <span className="text-muted-foreground">{t('runDrawer.tokenTotal')}</span>
                                <span className="font-medium">{trace.tokens.total || 0}</span>
                              </div>
                            </div>
                          )}

                          {/* 流式输出（LLM 节点运行中） */}
                          {trace.nodeType === 'llm' && trace.status === 'running' && trace.streamingContent && (
                            <div className="space-y-1">
                              <div className="flex items-center gap-1 text-xs text-muted-foreground">
                                <Loader2 className="h-3 w-3 animate-spin" />
                                <span>{t('runDrawer.generating')}</span>
                              </div>
                              <div className="p-2 bg-background rounded text-sm whitespace-pre-wrap max-h-40 overflow-y-auto">
                                {trace.streamingContent}
                                <span className="animate-pulse">▌</span>
                              </div>
                            </div>
                          )}

                          {/* 输出 */}
                          {trace.outputs && Object.keys(trace.outputs).length > 0 && (
                            <div className="space-y-1">
                              <div className="flex items-center justify-between">
                                <span className="text-xs text-muted-foreground">{t('runDrawer.outputLabel')}</span>
                                <Button
                                  variant="ghost"
                                  size="sm"
                                  className="h-5 px-1"
                                  onClick={(e) => {
                                    e.stopPropagation()
                                    void copyToClipboard(JSON.stringify(trace.outputs, null, 2))
                                  }}
                                >
                                  <Copy className="h-3 w-3" />
                                </Button>
                              </div>
                              {renderNodeOutput(trace.nodeType, trace.outputs)}
                            </div>
                          )}

                          {/* 错误信息 */}
                          {trace.error && (
                            <div className="space-y-1">
                              <span className="text-xs text-red-500 font-medium">{t('runDrawer.errorLabel')}</span>
                              <div className="p-2 bg-red-50 dark:bg-red-900/20 rounded text-xs text-red-600 dark:text-red-400">
                                {trace.error}
                              </div>
                            </div>
                          )}
                        </div>
                      )}
                    </div>
                  )
                })}
              </div>
            ) : runStatus === 'running' ? (
              <div className="flex flex-col items-center justify-center py-8">
                <Loader2 className="h-8 w-8 animate-spin text-primary mb-4" />
                <p className="text-sm text-muted-foreground">{t('runDrawer.waitingForNodes')}</p>
              </div>
            ) : (
              <div className="text-sm text-muted-foreground text-center py-8">
                {t('runDrawer.traceResultPlaceholder')}
              </div>
            )}
          </ScrollArea>
        </TabsContent>
      </Tabs>

      {/* Footer Actions */}
      <div className="p-4 border-t rounded-b-xl space-y-2">
        {isRunning || runStatus === 'waiting' ? (
          <Button
            variant="destructive"
            className="w-full"
            onClick={handleCancel}
          >
            <StopCircle className="h-4 w-4 mr-2" />
            {t('runDrawer.cancelRun')}
          </Button>
        ) : (
          <>
            <Button
              className="w-full"
              onClick={() => handleRun(false)}
              disabled={!isPublished || uploadingCount > 0}
            >
              <Play className="h-4 w-4 mr-2" />
              {isPublished ? t('runDrawer.startRun') : t('runDrawer.publishFirst')}
            </Button>
            <Button
              variant="outline"
              className="w-full"
              onClick={() => handleRun(true)}
              disabled={uploadingCount > 0}
            >
              <Bug className="h-4 w-4 mr-2" />
              {t('runDrawer.debugDraft')}
            </Button>
          </>
        )}
      </div>
    </div>
  )
}
