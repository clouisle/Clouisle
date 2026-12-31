'use client'

import { useState, useEffect } from 'react'
import Image from '@/lib/image'
import { useTranslations } from '@/lib/i18n'
import { Tool, ToolParameter, toolsApi, ToolExecuteRequest, ToolExecuteResponse, McpToolInfo, SandboxArtifactConfig } from '@/lib/api'
import { toolMcpApi } from '@/lib/api/tool-mcp'
import {
  EMPTY_CONNECTION_BINDING,
  ToolConnectionPicker,
  type ToolConnectionBinding,
} from '@/components/tools/connection-picker'
import { normalizeValidationErrors, clearValidationError, getValidationSummaryEntries,
  formatValidationSummaryMessage
} from '@/lib/validation'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent } from '@/components/ui/card'
import { Separator } from '@/components/ui/separator'
import { FieldError } from '@/components/ui/field'
import { 
  Sheet,
  SheetContent, 
  SheetDescription, 
  SheetHeader, 
  SheetTitle 
} from '@/components/ui/sheet'
import { 
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Play, Loader2, CheckCircle, XCircle, Clock, Copy, Check, RefreshCw, AlertCircle } from 'lucide-react'
import { WebSearchEngineSelect } from '@/components/tools/web-search-engine-select'
import { renderToolIcon } from '@/components/tools/tool-icons'

interface ToolTestApi {
  test: typeof toolsApi.test
}

interface ToolTestPanelProps {
  tool: Tool | null
  open: boolean
  onOpenChange: (open: boolean) => void
  teamId?: string
  api?: ToolTestApi
}

const EMPTY_SELECT_VALUE = '__empty__'

function formatResultPayload(result: ToolExecuteResponse): unknown {
  if (!result.logs && !result.artifacts?.length) {
    return result.result
  }

  return {
    result: result.result,
    ...(result.logs ? { logs: result.logs } : {}),
    ...(result.artifacts?.length ? { artifacts: result.artifacts as SandboxArtifactConfig[] } : {}),
  }
}

type PendingTestAction =
  | { kind: 'test'; executionId: string; request: ToolExecuteRequest }
  | { kind: 'mcp'; executionId: string; params: { teamId: string; maxItems: number } }

export function ToolTestPanel({ tool, open, onOpenChange, teamId, api = toolsApi }: ToolTestPanelProps) {
  const t = useTranslations('platform.tools')
  const [args, setArgs] = useState<Record<string, string>>({})
  const [loading, setLoading] = useState(false)
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({})
  const [result, setResult] = useState<ToolExecuteResponse | null>(null)
  const [copied, setCopied] = useState(false)
  const [binding, setBinding] = useState<ToolConnectionBinding>(EMPTY_CONNECTION_BINDING)
  const [pending, setPending] = useState<PendingTestAction | null>(null)
  const effectiveTeamId = teamId
  const identity = tool?.identity_policy ?? 'none'
  const connectionPayload = identity === 'none'
    ? {}
    : {
        connection_mode: binding.connection_mode ?? undefined,
        connection_id: binding.connection_id ?? undefined,
      }

  // MCP 相关状态
  const [mcpTools, setMcpTools] = useState<McpToolInfo[]>([])
  const [selectedMcpTool, setSelectedMcpTool] = useState<string>('')
  const [loadingMcpTools, setLoadingMcpTools] = useState(false)
  const [searchEngine, setSearchEngine] = useState('auto')
  const isWebSearch = tool?.type === 'builtin' && tool.name === 'web_search'

  const requiresConnectionSelection = !binding.connection_id && (
    identity === 'team_only' || (identity === 'selectable' && binding.connection_mode === 'team')
  )

  // 加载 MCP 工具列表（使用已保存的工具定义与连接，绝不发送客户端 mcp_config）
  const loadMcpTools = async () => {
    if (!tool || tool.type !== 'mcp' || !tool.id || !effectiveTeamId) return
    if (requiresConnectionSelection) {
      setMcpTools([])
      setSelectedMcpTool('')
      toast.error(t('testPanel.selectConnectionBeforeLoad'))
      return
    }

    setLoadingMcpTools(true)
    try {
      const outcome = await toolMcpApi.listTools(tool.id, {
        teamId: effectiveTeamId,
        ...connectionPayload,
      }, { silent: true })
      if (outcome.status === 'pending_approval' && outcome.execution_id) {
        setMcpTools([])
        setSelectedMcpTool('')
        setPending({
          kind: 'mcp',
          executionId: outcome.execution_id,
          params: { teamId: effectiveTeamId, maxItems: 200 },
        })
        setResult({
          name: tool.name,
          success: false,
          pending_approval: true,
          execution_id: outcome.execution_id,
        })
        return
      }
      const discovered = outcome.result?.items ?? []
      setMcpTools(
        discovered.map((item) => ({
          name: item.name,
          description: item.description ?? undefined,
          parameters: item.parameters,
        }))
      )
      if (discovered.length > 0) {
        setSelectedMcpTool(discovered[0].name)
      }
    } catch (error) {
      console.error('Failed to load MCP tools:', error)
      toast.error(t('testPanel.loadFailed'))
    } finally {
      setLoadingMcpTools(false)
    }
  }

  // 当打开面板且是 MCP 工具时，如果不需要选择连接或已选择连接，才自动加载工具列表
  useEffect(() => {
    if (open && tool?.type === 'mcp') {
      if (requiresConnectionSelection) {
        setMcpTools([])
        setSelectedMcpTool('')
        return
      }
      void loadMcpTools()
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, tool, binding.connection_mode, binding.connection_id, requiresConnectionSelection])

  // 获取当前选中的 MCP 工具参数
  const currentMcpToolParams = mcpTools.find(t => t.name === selectedMcpTool)?.parameters

  // 重置状态
  const handleOpenChange = (isOpen: boolean) => {
    if (!isOpen) {
      setArgs({})
      setFieldErrors({})
      setResult(null)
      setMcpTools([])
      setSelectedMcpTool('')
      setSearchEngine('auto')
      setBinding(EMPTY_CONNECTION_BINDING)
      setPending(null)
    }
    onOpenChange(isOpen)
  }

  // 执行测试
  const handleTest = async () => {
    if (!tool || pending) return

    setLoading(true)
    setFieldErrors({})
    setResult(null)

    try {
      // 转换参数类型
      const typedArgs: Record<string, unknown> = {}
      
      // 对于 MCP 工具，使用选中的工具的参数
      if (tool.type === 'mcp') {
        // MCP 工具参数处理 - 直接使用用户输入的值
        Object.entries(args).forEach(([key, value]) => {
          if (value !== undefined && value !== '') {
            // 尝试解析为 JSON，如果失败则保持字符串
            try {
              typedArgs[key] = JSON.parse(value)
            } catch {
              typedArgs[key] = value
            }
          }
        })
        // 添加 MCP 工具名称
        typedArgs['__tool_name__'] = selectedMcpTool
      } else {
        // 普通工具参数处理
        tool.parameters.forEach((param) => {
          const value = args[param.name]
          if (value !== undefined && value !== '') {
            if (param.type === 'integer') {
              typedArgs[param.name] = parseInt(value, 10)
            } else if (param.type === 'number') {
              typedArgs[param.name] = parseFloat(value)
            } else if (param.type === 'boolean') {
              typedArgs[param.name] = value === 'true'
            } else if (param.type === 'array' || param.type === 'object') {
              // 尝试解析 JSON
              try {
                typedArgs[param.name] = JSON.parse(value)
              } catch {
                // 如果解析失败，保持原始字符串
                typedArgs[param.name] = value
              }
            } else {
              typedArgs[param.name] = value
            }
          }
        })
        if (isWebSearch) {
          typedArgs.search_engine = searchEngine
        }
      }

      const request: ToolExecuteRequest = {
        name: tool.name,
        arguments: typedArgs,
        ...connectionPayload,
      }
      const response = await api.test(request, effectiveTeamId)
      setResult(response)
      if (response.pending_approval && response.execution_id) {
        // Freeze the exact request; resume must not accept new params.
        setPending({
          kind: 'test',
          executionId: response.execution_id,
          request: { ...request, arguments: { ...typedArgs } },
        })
      }
    } catch (error) {
      const errors = normalizeValidationErrors(error)
      if (Object.keys(errors).length > 0) {
        setFieldErrors(errors)
      } else {
        console.error('Tool test error:', error)
      }
    } finally {
      setLoading(false)
    }
  }

  const handleResume = async () => {
    if (!pending || !tool) return

    setLoading(true)
    try {
      if (pending.kind === 'test') {
        const response = await api.test(
          { ...pending.request, execution_id: pending.executionId },
          effectiveTeamId
        )
        setResult(response)
        setPending(
          response.pending_approval && response.execution_id
            ? { ...pending, executionId: response.execution_id }
            : null
        )
      } else if (tool.id && effectiveTeamId) {
        const outcome = await toolMcpApi.listTools(tool.id, {
          ...pending.params,
          execution_id: pending.executionId,
        }, { silent: true })
        if (outcome.status === 'pending_approval' && outcome.execution_id) {
          setPending({ ...pending, executionId: outcome.execution_id })
        } else {
          setPending(null)
          const discovered = outcome.result?.items ?? []
          setMcpTools(
            discovered.map((item) => ({
              name: item.name,
              description: item.description ?? undefined,
              parameters: item.parameters,
            }))
          )
          if (discovered.length > 0) {
            setSelectedMcpTool(discovered[0].name)
          }
        }
      }
    } catch (error) {
      // A completed/cancelled execution replays as 409 and never re-runs.
      setPending(null)
      console.error('Tool approval resume failed:', error)
      toast.error(t('testPanel.resumeFailed'))
    } finally {
      setLoading(false)
    }
  }

  // 复制结果
  const handleCopy = async () => {
    if (!result) return
    try {
      await navigator.clipboard.writeText(JSON.stringify(formatResultPayload(result), null, 2))
      setCopied(true)
      setTimeout(() => setCopied(false), 2000)
      toast.success(t('copied'))
    } catch {
      toast.error(t('copyFailed'))
    }
  }

  if (!tool) return null

  const formattedResult = result ? formatResultPayload(result) : null
  const summaryEntries = getValidationSummaryEntries(fieldErrors, Object.keys(args))

  // 判断图标是否为 URL
  const isIconUrl = tool.icon?.startsWith('http')

  return (
    <Sheet open={open} onOpenChange={handleOpenChange}>
      <SheetContent className="w-[500px] sm:max-w-[500px] overflow-y-auto">
        <SheetHeader>
          <SheetTitle className="flex items-center gap-2">
            {isIconUrl ? (
              <div className="relative h-6 w-6 rounded overflow-hidden shrink-0">
                <Image
                  src={tool.icon || ''}
                  alt={tool.display_name}
                  fill
                  className="object-cover"
                  unoptimized
                />
              </div>
            ) : tool.icon && tool.type !== 'builtin' ? (
              <span className="text-xl">{tool.icon}</span>
            ) : (
              renderToolIcon({
                name: tool.name,
                icon: tool.icon,
                type: tool.type,
                custom_type: tool.custom_type,
                category: tool.category,
                size: 20,
                className: 'shrink-0 text-muted-foreground',
              })
            )}
            {tool.display_name}
          </SheetTitle>
          <SheetDescription>{tool.description}</SheetDescription>
        </SheetHeader>

        <div className="space-y-6 px-4 pb-4">
          {summaryEntries.length > 0 && (
            <div className="rounded-md border border-destructive/30 bg-destructive/5 p-3 space-y-1">
              {summaryEntries.map(([field, message]) => (
                <FieldError key={field}>{formatValidationSummaryMessage(field, message)}</FieldError>
              ))}
            </div>
          )}
          {identity !== 'none' && effectiveTeamId && (
            <ToolConnectionPicker
              tool={tool}
              builtinToolKey={tool.id ? undefined : tool.name}
              teamId={effectiveTeamId}
              value={binding}
              onChange={setBinding}
              disabled={loading}
            />
          )}

          {/* MCP 工具选择 */}
          {tool.type === 'mcp' && (
            <div className="space-y-4">
              <div className="flex items-center justify-between">
                <h4 className="text-sm font-medium">{t('mcpDialog.availableTools')}</h4>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={loadMcpTools}
                  disabled={loadingMcpTools}
                >
                  {loadingMcpTools ? (
                    <Loader2 className="h-4 w-4 animate-spin" />
                  ) : (
                    <RefreshCw className="h-4 w-4" />
                  )}
                </Button>
              </div>
              
              {loadingMcpTools ? (
                <div className="flex items-center justify-center py-4">
                  <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
                </div>
              ) : mcpTools.length > 0 ? (
                <Select value={selectedMcpTool} onValueChange={(v) => {
                  setSelectedMcpTool(v ?? '')
                  setArgs({}) // 切换工具时清空参数
                }}>
                  <SelectTrigger>
                    <SelectValue>{selectedMcpTool || t('selectTool')}</SelectValue>
                  </SelectTrigger>
                  <SelectContent>
                    {mcpTools.map((mcpTool) => (
                      <SelectItem key={mcpTool.name} value={mcpTool.name}>
                        <div className="flex flex-col items-start">
                          <span>{mcpTool.name}</span>
                          {mcpTool.description && (
                            <span className="text-xs text-muted-foreground truncate max-w-[250px]">
                              {mcpTool.description}
                            </span>
                          )}
                        </div>
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              ) : requiresConnectionSelection ? (
                <p className="text-sm text-muted-foreground text-center py-2">
                  {t('testPanel.selectConnectionBeforeLoad')}
                </p>
              ) : (
                <p className="text-sm text-muted-foreground text-center py-2">
                  {t('mcpDialog.noToolsAvailable')}
                </p>
              )}

              {/* 显示选中 MCP 工具的参数 */}
              {selectedMcpTool && currentMcpToolParams && (
                <McpParameterInputs
                  parameters={currentMcpToolParams}
                  args={args}
                  fieldErrors={fieldErrors}
                  onChange={(nextArgs) => {
                    setArgs(nextArgs)
                    const changedKey = Object.keys(nextArgs).find((key) => nextArgs[key] !== args[key])
                    if (changedKey) {
                      setFieldErrors((prev) => clearValidationError(prev, changedKey))
                    }
                  }}
                />
              )}
            </div>
          )}

          {/* 普通工具参数输入 */}
          {tool.type !== 'mcp' && tool.parameters.length > 0 && (
            <div className="space-y-4">
              <h4 className="text-sm font-medium">{t('parameters')}</h4>
              {tool.parameters.map((param) => (
                <ParameterInput
                  key={param.name}
                  parameter={param}
                  value={args[param.name] || ''}
                  error={fieldErrors[param.name]}
                  onChange={(value) => {
                    setArgs({ ...args, [param.name]: value })
                    setFieldErrors((prev) => clearValidationError(prev, param.name))
                  }}
                />
              ))}
            </div>
          )}

          {isWebSearch && (
            <div className="space-y-1.5">
              <Label htmlFor="web-search-test-engine" className="text-xs font-medium">
                {t('searchEngine')}
              </Label>
              <WebSearchEngineSelect
                value={searchEngine}
                onValueChange={setSearchEngine}
                className="w-full"
                triggerId="web-search-test-engine"
              />
            </div>
          )}
          {pending && (
            <div className="space-y-2 rounded-md border p-3">
              <p className="text-sm">{t('testPanel.pendingApproval')}</p>
              <p className="text-xs text-muted-foreground">
                {t('testPanel.executionId', { id: pending.executionId })}
              </p>
              <div className="flex flex-wrap gap-2">
                <Button size="sm" onClick={handleResume} disabled={loading}>
                  {t('testPanel.resume')}
                </Button>
              </div>
            </div>
          )}

          {/* 执行按钮 */}
          <Button 
            onClick={handleTest} 
            disabled={loading || !!pending || (tool.type === 'mcp' && !selectedMcpTool)} 
            className="w-full"
          >
            {loading ? (
              <>
                <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                {t('testing')}
              </>
            ) : (
              <>
                <Play className="mr-2 h-4 w-4" />
                {t('runTest')}
              </>
            )}
          </Button>

          {/* 执行结果 */}
          {result && (
            <>
              <Separator />
              <div className="space-y-3">
                <div className="flex items-center justify-between">
                  <h4 className="text-sm font-medium">{t('result')}</h4>
                  <div className="flex items-center gap-2">
                    {result.duration_ms && (
                      <Badge variant="outline" className="text-xs">
                        <Clock className="mr-1 h-3 w-3" />
                        {result.duration_ms}ms
                      </Badge>
                    )}
                    {result.input_required ? (
                      <Badge className="bg-amber-100 text-amber-800 dark:bg-amber-900 dark:text-amber-200">
                        <AlertCircle className="mr-1 h-3 w-3" />
                        {t('testPanel.inputRequiredTitle')}
                      </Badge>
                    ) : result.success ? (
                      <Badge className="bg-green-100 text-green-800 dark:bg-green-900 dark:text-green-300">
                        <CheckCircle className="mr-1 h-3 w-3" />
                        {t('success')}
                      </Badge>
                    ) : (
                      <Badge className="bg-red-100 text-red-800 dark:bg-red-900 dark:text-red-300">
                        <XCircle className="mr-1 h-3 w-3" />
                        {t('failed')}
                      </Badge>
                    )}
                  </div>
                </div>

                <Card>
                  <CardContent className="p-3 relative">
                    {result.input_required ? (
                      <div className="space-y-2">
                        <p className="text-sm">{t('testPanel.inputRequiredHint')}</p>
                        {result.input_required.request_state ? (
                          <div className="space-y-1">
                            <div className="text-xs font-medium text-muted-foreground uppercase tracking-wider">
                              request_state
                            </div>
                            <pre className="text-xs overflow-auto max-h-[80px]">
                              {result.input_required.request_state}
                            </pre>
                          </div>
                        ) : null}
                        <pre className="text-xs overflow-auto max-h-[240px]">
                          {JSON.stringify(result.input_required.requests ?? {}, null, 2)}
                        </pre>
                      </div>
                    ) : result.success ? (
                      <>
                        <Button
                          variant="ghost"
                          size="sm"
                          className="absolute top-2 right-2 h-7 w-7 p-0"
                          onClick={handleCopy}
                        >
                          {copied ? (
                            <Check className="h-3.5 w-3.5 text-green-500" />
                          ) : (
                            <Copy className="h-3.5 w-3.5" />
                          )}
                        </Button>
                        <pre className="text-xs overflow-auto max-h-[300px] pr-8">
                          {JSON.stringify(formattedResult, null, 2)}
                        </pre>
                      </>
                    ) : (
                      <p className="text-sm text-destructive">{result.error}</p>
                    )}
                  </CardContent>
                </Card>
              </div>
            </>
          )}
        </div>
      </SheetContent>
    </Sheet>
  )
}

// MCP 参数输入组件
function McpParameterInputs({
  parameters,
  args,
  fieldErrors,
  onChange,
}: {
  parameters: Record<string, unknown>
  args: Record<string, string>
  fieldErrors: Record<string, string>
  onChange: (args: Record<string, string>) => void
}) {
  const t = useTranslations('platform.tools')
  const commonT = useTranslations('common')

  // 解析 JSON Schema 参数
  const properties = (parameters as { properties?: Record<string, { type?: string; description?: string; enum?: string[] }> }).properties || {}
  const required = (parameters as { required?: string[] }).required || []

  if (Object.keys(properties).length === 0) {
    return (
      <p className="text-xs text-muted-foreground">{t('noParameters')}</p>
    )
  }

  // 渲染输入控件
  const renderInput = (name: string, schema: { type?: string; description?: string; enum?: string[] }) => {
    const value = args[name] || ''
    const handleChange = (newValue: string) => onChange({ ...args, [name]: newValue })

    // 枚举类型
    if (schema.enum) {
      return (
        <Select
          value={value || EMPTY_SELECT_VALUE}
          onValueChange={(v) => handleChange(v === EMPTY_SELECT_VALUE ? '' : v ?? '')}
        >
          <SelectTrigger id={name} className="w-full">
            <SelectValue>
              {value || t('selectOption')}
            </SelectValue>
          </SelectTrigger>
          <SelectContent>
            {!required.includes(name) && (
              <SelectItem value={EMPTY_SELECT_VALUE}>{t('selectOption')}</SelectItem>
            )}
            {schema.enum.map((opt) => (
              <SelectItem key={opt} value={opt}>
                {opt}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      )
    }

    // 布尔类型
    if (schema.type === 'boolean') {
      return (
        <Select
          value={value || EMPTY_SELECT_VALUE}
          onValueChange={(v) => handleChange(v === EMPTY_SELECT_VALUE ? '' : v ?? '')}
        >
          <SelectTrigger id={name} className="w-full">
            <SelectValue>
              {value === 'true' ? commonT('yes') : value === 'false' ? commonT('no') : t('selectOption')}
            </SelectValue>
          </SelectTrigger>
          <SelectContent>
            {!required.includes(name) && (
              <SelectItem value={EMPTY_SELECT_VALUE}>{t('selectOption')}</SelectItem>
            )}
            <SelectItem value="true">{commonT('yes')}</SelectItem>
            <SelectItem value="false">{commonT('no')}</SelectItem>
          </SelectContent>
        </Select>
      )
    }

    // 数组类型
    if (schema.type === 'array') {
      return (
        <textarea
          id={name}
          value={value}
          onChange={(e) => handleChange(e.target.value)}
          placeholder={t('testPanel.arrayPlaceholder')}
          className="flex min-h-[80px] w-full rounded-md border border-input bg-transparent px-3 py-2 text-sm shadow-xs transition-colors focus:ring-2 focus:ring-ring font-mono"
          rows={3}
        />
      )
    }

    // 对象类型
    if (schema.type === 'object') {
      return (
        <textarea
          id={name}
          value={value}
          onChange={(e) => handleChange(e.target.value)}
          placeholder={t('testPanel.objectPlaceholder')}
          className="flex min-h-[80px] w-full rounded-md border border-input bg-transparent px-3 py-2 text-sm shadow-xs transition-colors focus:ring-2 focus:ring-ring font-mono"
          rows={3}
        />
      )
    }

    // 数字类型
    if (schema.type === 'integer' || schema.type === 'number') {
      return (
        <Input
          id={name}
          type="number"
          value={value}
          onChange={(e) => handleChange(e.target.value)}
          step={schema.type === 'integer' ? '1' : 'any'}
        />
      )
    }

    // 默认字符串类型
    return (
      <Input
        id={name}
        value={value}
        onChange={(e) => handleChange(e.target.value)}
      />
    )
  }

  return (
    <div className="space-y-3">
      <h4 className="text-sm font-medium">{t('parameters')}</h4>
      {Object.entries(properties).map(([name, schema]) => (
        <div key={name} className="space-y-1">
          <div className="flex items-center gap-2">
            <Label htmlFor={name} className="text-sm">{name}</Label>
            {required.includes(name) && (
              <Badge variant="outline" className="text-xs px-1 py-0">{t('required')}</Badge>
            )}
            {schema.type && (
              <Badge variant="secondary" className="text-xs px-1 py-0">{schema.type}</Badge>
            )}
          </div>
          {schema.description && (
            <p className="text-xs text-muted-foreground">{schema.description}</p>
          )}
          {renderInput(name, schema)}
          <FieldError>{fieldErrors[name]}</FieldError>
        </div>
      ))}
    </div>
  )
}

// 参数输入组件
function ParameterInput({
  parameter,
  value,
  error,
  onChange,
}: {
  parameter: ToolParameter
  value: string
  error?: string
  onChange: (value: string) => void
}) {
  const t = useTranslations('platform.tools')
  const commonT = useTranslations('common')

  // 渲染输入控件
  const renderInput = () => {
    // 枚举类型 - 下拉选择
    if (parameter.enum) {
      return (
        <Select
          value={value || EMPTY_SELECT_VALUE}
          onValueChange={(v) => onChange(v === EMPTY_SELECT_VALUE ? '' : v ?? '')}
        >
          <SelectTrigger id={parameter.name} className="w-full">
            <SelectValue>
              {value || t('selectOption')}
            </SelectValue>
          </SelectTrigger>
          <SelectContent>
            {!parameter.required && (
              <SelectItem value={EMPTY_SELECT_VALUE}>{t('selectOption')}</SelectItem>
            )}
            {parameter.enum.map((opt) => (
              <SelectItem key={opt} value={opt}>
                {opt}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      )
    }

    // 布尔类型
    if (parameter.type === 'boolean') {
      return (
        <Select
          value={value || EMPTY_SELECT_VALUE}
          onValueChange={(v) => onChange(v === EMPTY_SELECT_VALUE ? '' : v ?? '')}
        >
          <SelectTrigger id={parameter.name} className="w-full">
            <SelectValue>
              {value === 'true' ? commonT('yes') : value === 'false' ? commonT('no') : t('selectOption')}
            </SelectValue>
          </SelectTrigger>
          <SelectContent>
            {!parameter.required && (
              <SelectItem value={EMPTY_SELECT_VALUE}>{t('selectOption')}</SelectItem>
            )}
            <SelectItem value="true">{commonT('yes')}</SelectItem>
            <SelectItem value="false">{commonT('no')}</SelectItem>
          </SelectContent>
        </Select>
      )
    }

    // 数组类型 - 多行文本框
    if (parameter.type === 'array') {
      return (
        <textarea
          id={parameter.name}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          placeholder={t('testPanel.arrayPlaceholder')}
          className="flex min-h-[80px] w-full rounded-md border border-input bg-transparent px-3 py-2 text-sm shadow-xs transition-colors focus:ring-2 focus:ring-ring font-mono"
          rows={3}
        />
      )
    }

    // 对象类型 - 多行文本框
    if (parameter.type === 'object') {
      return (
        <textarea
          id={parameter.name}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          placeholder={t('testPanel.objectPlaceholder')}
          className="flex min-h-[80px] w-full rounded-md border border-input bg-transparent px-3 py-2 text-sm shadow-xs transition-colors focus:ring-2 focus:ring-ring font-mono"
          rows={3}
        />
      )
    }

    // 数字类型
    if (parameter.type === 'integer' || parameter.type === 'number') {
      return (
        <Input
          id={parameter.name}
          type="number"
          value={value}
          onChange={(e) => onChange(e.target.value)}
          placeholder={parameter.default?.toString() || ''}
          step={parameter.type === 'integer' ? '1' : 'any'}
        />
      )
    }

    // 默认字符串类型
    return (
      <Input
        id={parameter.name}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={parameter.default?.toString() || ''}
      />
    )
  }

  return (
    <div className="space-y-2">
      <div className="flex items-center gap-2">
        <Label htmlFor={parameter.name} className="text-sm">
          {parameter.name}
        </Label>
        {parameter.required && (
          <Badge variant="outline" className="text-xs px-1 py-0">
            {t('required')}
          </Badge>
        )}
        <Badge variant="secondary" className="text-xs px-1 py-0">
          {parameter.type}
        </Badge>
      </div>
      {parameter.description && (
        <p className="text-xs text-muted-foreground">{parameter.description}</p>
      )}
      {renderInput()}
      <FieldError>{error}</FieldError>
    </div>
  )
}

export default ToolTestPanel
