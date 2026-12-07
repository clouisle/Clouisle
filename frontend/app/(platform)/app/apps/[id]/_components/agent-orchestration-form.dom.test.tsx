import { afterEach, describe, expect, mock, test } from 'bun:test'
import { GlobalRegistrator } from '@happy-dom/global-registrator'
import type { Root } from 'react-dom/client'

if (!GlobalRegistrator.isRegistered) GlobalRegistrator.register({ url: 'http://localhost' })
;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const React = await import('react')
const { act } = React
const { createRoot } = await import('react-dom/client')
const { fireEvent } = await import('@testing-library/react')

const translate = (key: string, values?: Record<string, unknown>) =>
  values ? `${key}:${JSON.stringify(values)}` : key
const teamContext = { currentTeam: { id: 'team-1' } }
const emptyTools: never[] = []

mock.module('@/lib/i18n', () => ({
  useLocale: () => 'en',
  useTranslations: () => translate,
}))
mock.module('@/contexts/team-context', () => ({ useTeam: () => teamContext }))
mock.module('@/lib/api', () => ({
  knowledgeBasesApi: { getKnowledgeBases: mock(async () => ({ items: [] })) },
  toolsApi: { listFileParsers: mock(async () => []) },
  teamModelsApi: { getTeamModels: mock(async () => []) },
}))
mock.module('./knowledge-base-selector', () => ({
  KnowledgeBaseSelector: () => null,
  AddKnowledgeBaseButton: () => null,
}))
mock.module('./tool-selector', () => ({
  ToolSelector: () => null,
  AddToolButton: () => null,
  useTools: () => ({ tools: emptyTools }),
}))
mock.module('./prompt-editor', () => ({
  PromptEditor: () => null,
}))
mock.module('@/components/ai-elements/prompt-generate-dialog', () => ({
  PromptGenerateDialog: () => null,
}))
mock.module('@/components/model-provider', () => ({
  ProviderLabel: () => null,
}))

const { AgentOrchestrationForm } = await import('./agent-orchestration-form')

const roots: Root[] = []

afterEach(() => {
  while (roots.length > 0) {
    act(() => {
      roots.pop()?.unmount()
    })
  }
  document.body.innerHTML = ''
})

describe('AgentOrchestrationForm DOM', () => {
  test('allows replacing both rendered image dimensions without publishing empty drafts', async () => {
    const enabledAgent = {
      id: 'agent-1',
      name: 'Researcher',
      description: 'Find evidence',
      system_prompt: '',
      knowledge_bases: [],
      tools_config: [],
      enable_attachments: false,
      enable_user_input_request: false,
      enable_memory: false,
      enable_image_generation: true,
      enable_video_generation: false,
      rag_mode: 'agentic',
    } as never
    const onUpdate = mock(() => undefined)
    const container = document.body.appendChild(document.createElement('div'))
    const root = createRoot(container)
    roots.push(root)

    await act(async () => {
      root.render(<AgentOrchestrationForm agent={enabledAgent} onUpdate={onUpdate} />)
    })

    const section = container.querySelector('[data-testid="agent-image-generation-section"]')
    expect(section).not.toBeNull()
    const toggleHeader = section?.firstElementChild as HTMLElement | null
    expect(toggleHeader).not.toBeNull()

    await act(async () => {
      toggleHeader?.click()
    })

    const getDimensionInputs = () => Array.from(
      section?.querySelectorAll('input[type="number"][min="256"][max="4096"]') ?? [],
    ) as HTMLInputElement[]

    expect(getDimensionInputs()).toHaveLength(2)

    for (const index of [0, 1]) {
      await act(async () => {
        fireEvent.change(getDimensionInputs()[index], { target: { value: '' } })
      })
      expect(getDimensionInputs()[index].value).toBe('')
      expect(onUpdate.mock.calls.at(-1)?.[0].image_generation_config?.default_width).toBeGreaterThanOrEqual(256)
      expect(onUpdate.mock.calls.at(-1)?.[0].image_generation_config?.default_height).toBeGreaterThanOrEqual(256)

      await act(async () => {
        fireEvent.change(getDimensionInputs()[index], { target: { value: '512' } })
      })
      await act(async () => {
        fireEvent.blur(getDimensionInputs()[index])
      })
      expect(getDimensionInputs()[index].value).toBe('512')
    }

    expect(onUpdate.mock.calls.at(-1)?.[0].image_generation_config).toEqual(
      expect.objectContaining({ default_width: 512, default_height: 512 }),
    )
  })
})
