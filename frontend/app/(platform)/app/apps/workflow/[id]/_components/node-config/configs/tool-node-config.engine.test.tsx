import { afterEach, beforeEach, expect, mock, test } from 'bun:test'
import { GlobalRegistrator } from '@happy-dom/global-registrator'
import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'
import type { Tool } from '@/lib/api'
import type { ToolNodeConfig as ToolNodeConfigData } from './tool-node-config'

if (!GlobalRegistrator.isRegistered) GlobalRegistrator.register({ url: 'http://localhost' })
;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const labels: Record<string, string> = {
  engineAuto: 'Site default',
  engineTavily: 'Tavily',
  engineBocha: 'Bocha',
  engineSearxng: 'SearXNG',
}
const webSearch: Tool = {
  id: 'builtin-web-search',
  name: 'web_search',
  display_name: 'Web Search',
  description: 'Searches the web',
  type: 'builtin',
  category: 'search',
  visibility: 'team',
  icon: '',
  parameters: [
    { name: 'query', type: 'string', required: true },
    { name: 'num_results', type: 'integer', required: false, default: 5 },
  ],
  is_enabled: true,
  requires_config: true,
  config_fields: [],
}
const list = mock(async () => ({ builtin: [webSearch], custom: [], mcp: [] }))
const listMcpTools = mock(async () => ({ tools: [] }))
const getWebSearchEngines = mock(async () => ['tavily', 'searxng'])
const currentTeam = { id: 'team-1' }

mock.module('@/lib/i18n', () => ({ useTranslations: () => (key: string) => labels[key] || key }))
mock.module('@/lib/image', () => ({ default: function Image() { return null } }))
mock.module('@/contexts/team-context', () => ({ useTeam: () => ({ currentTeam }) }))
mock.module('@/lib/api', () => ({
  toolsApi: { list, listMcpTools, getWebSearchEngines },
  isPresetToolCategory: (category: string) => ['time', 'math', 'search', 'web', 'file', 'code', 'sandbox', 'api', 'data', 'other'].includes(category),
}))

// Base UI captures the DOM environment at import time, so register happy-dom and the network mocks first.
const { ToolNodeConfig } = await import('./tool-node-config')

const queryMapping = { name: 'query', type: 'string', required: true, source: 'constant' as const, constantValue: 'cats' }
const engineMapping = { name: 'search_engine', type: 'string', required: false, source: 'constant' as const }

// oxlint-disable-next-line typescript/no-redundant-type-constituents
let renderer: ReactTestRenderer | undefined

async function renderTool(parameterMappings: ToolNodeConfigData['parameterMappings']) {
  const onConfigChange = mock(() => {})
  const config: ToolNodeConfigData = {
    toolName: 'web_search',
    toolType: 'builtin',
    parameterMappings,
    outputVariable: 'result',
  }
  await act(async () => {
    renderer = create(
      <ToolNodeConfig
        config={config}
        variables={[]}
        variableSearch=""
        openVariablePopover={null}
        onConfigChange={onConfigChange}
        onVariableSearchChange={() => {}}
        onOpenVariablePopoverChange={() => {}}
      />,
    )
    await Promise.resolve()
    await Promise.resolve()
  })
  return onConfigChange
}

async function openEngineMenu() {
  const trigger = document.querySelector<HTMLElement>('[role="combobox"]')
  expect(trigger).not.toBeNull()
  await act(async () => {
    trigger!.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }))
  })
  return Array.from(document.querySelectorAll<HTMLElement>('[role="option"]'))
}

beforeEach(() => {
  list.mockClear()
  listMcpTools.mockClear()
  getWebSearchEngines.mockClear()
  list.mockImplementation(async () => ({ builtin: [webSearch], custom: [], mcp: [] }))
  getWebSearchEngines.mockImplementation(async () => ['tavily', 'searxng'])
})

afterEach(() => {
  if (renderer) act(() => renderer!.unmount())
  renderer = undefined
  document.body.innerHTML = ''
})

test.each([[[]], [[queryMapping]]])('search nodes missing the engine mapping expose and persist a choice', async (mappings) => {
  const onConfigChange = await renderTool(mappings)

  expect(document.querySelector('[role="combobox"]')?.textContent).toContain('Site default')
  const options = await openEngineMenu()
  expect(options.map((option) => option.textContent)).toEqual(['Site default', 'Tavily', 'SearXNG'])

  await act(async () => { options.find((option) => option.textContent === 'Tavily')!.click() })

  expect(onConfigChange).toHaveBeenCalledWith(expect.objectContaining({
    toolName: 'web_search',
    toolType: 'builtin',
    outputVariable: 'result',
    parameterMappings: [
      ...mappings,
      expect.objectContaining({ name: 'search_engine', source: 'constant', constantValue: 'tavily' }),
    ],
  }))
})

test('keeps a saved engine that is no longer enabled visible without rewriting it', async () => {
  const onConfigChange = await renderTool([queryMapping, { ...engineMapping, constantValue: 'bocha' }])

  expect(document.querySelector('[role="combobox"]')?.textContent).toContain('Bocha')
  const options = await openEngineMenu()
  expect(options.map((option) => option.textContent)).toEqual(['Site default', 'Tavily', 'SearXNG'])
  expect(onConfigChange).not.toHaveBeenCalled()
})

test('engine routing has no variable or constant toggle and preserves saved variable routing', async () => {
  const variableEngine = { ...engineMapping, source: 'variable' as const, variableRef: '{{start.searchEngine}}', variableRefNodeLabel: 'Start' }
  const onConfigChange = await renderTool([queryMapping, variableEngine])

  expect(document.querySelector('[role="combobox"]')?.textContent).toContain('Site default')
  expect(onConfigChange).not.toHaveBeenCalled()
  const sourceToggles = Array.from(document.querySelectorAll('button')).filter((button) =>
    button.textContent === 'configCommon.constant' || button.textContent === 'configCommon.variable')
  expect(sourceToggles.map((button) => button.textContent)).toEqual(['configCommon.variable', 'configCommon.constant'])

  // Editing an unrelated parameter persists the whole safeConfig array; the
  // saved variable routing must survive that write.
  const constantToggle = Array.from(document.querySelectorAll('button')).find((button) => button.textContent === 'configCommon.constant')!
  await act(async () => { constantToggle.click() })

  const saved = onConfigChange.mock.calls.at(-1)?.[0] as ToolNodeConfigData | undefined
  expect(saved?.parameterMappings.find((mapping) => mapping.name === 'search_engine')).toMatchObject({
    source: 'variable',
    variableRef: '{{start.searchEngine}}',
  })

  await act(async () => {
    const options = await openEngineMenu()
    options.find((option) => option.textContent === 'Tavily')!.click()
  })
  const chosen = onConfigChange.mock.calls.at(-1)?.[0] as ToolNodeConfigData
  expect(chosen.parameterMappings.find((mapping) => mapping.name === 'search_engine')).toMatchObject({
    source: 'constant',
    constantValue: 'tavily',
  })
  expect(chosen.parameterMappings.find((mapping) => mapping.name === 'search_engine')?.variableRef).toBeUndefined()
})
