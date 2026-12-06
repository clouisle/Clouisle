import { afterEach, beforeEach, describe, expect, mock, spyOn, test } from 'bun:test'
import React from 'react'

import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'
import {
  colslandApi,
  teamsApi,
  type AvailableAgent,
  type ProjectAgent,
  type ProjectDetail,
  type ProjectMember,
} from '@/lib/api'
import type { TeamMember } from '@/lib/api/teams'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

mock.module('@/lib/i18n', () => ({
  useTranslations: () => (key: string) => key,
}))

function passthrough(name: string) {
  return function Passthrough({ children, ...props }: Record<string, unknown>) {
    delete props.render
    delete props.nativeButton
    return React.createElement('div', { ...props, 'data-mock': name }, children as React.ReactNode)
  }
}

function Button({ children, ...props }: Record<string, unknown>) {
  delete props.render
  delete props.variant
  delete props.size
  return React.createElement('button', props, children as React.ReactNode)
}

function collectAriaLabel(node: React.ReactNode): string | undefined {
  if (Array.isArray(node)) {
    for (const child of node) {
      const found = collectAriaLabel(child)
      if (found) return found
    }
    return undefined
  }
  if (!React.isValidElement(node)) return undefined
  const props = node.props as Record<string, unknown>
  if (typeof props['aria-label'] === 'string') return props['aria-label']
  let found: string | undefined
  React.Children.forEach(props.children as React.ReactNode, child => {
    found ??= collectAriaLabel(child)
  })
  return found
}

function Select({
  value,
  onValueChange,
  children,
}: {
  value?: string
  onValueChange?: (value: string) => void
  children?: React.ReactNode
}) {
  return React.createElement(
    'select',
    {
      'aria-label': collectAriaLabel(children),
      value: value ?? '',
      onChange: (event: { target: { value: string } }) =>
        onValueChange?.(event.target.value),
    },
    children,
  )
}

const SelectItem = ({ value, children }: { value?: string; children?: React.ReactNode }) =>
  React.createElement('option', { value }, children)
const SelectEmpty = () => null

mock.module('@/components/ui/button', () => ({ Button, buttonVariants: () => '' }))
mock.module('@/components/ui/input', () => ({
  Input: ({ onChange, ...props }: React.InputHTMLAttributes<HTMLInputElement>) =>
    React.createElement('input', { ...props, onInput: onChange }, null),
}))
mock.module('@/components/ui/image-upload', () => ({
  ImageUpload: ({
    value,
    onChange,
    disabled,
  }: {
    value?: string
    onChange?: (url: string) => void
    disabled?: boolean
  }) =>
    React.createElement(
      'button',
      {
        'data-image-upload': 'true',
        'data-value': value ?? '',
        disabled,
        onClick: () => onChange?.('https://cdn.example.test/icon.png'),
      },
      'upload',
    ),
}))
mock.module('@/components/ui/select', () => ({
  Select,
  SelectTrigger: SelectEmpty,
  SelectValue: ({ children }: { children?: React.ReactNode }) =>
    React.createElement('span', { 'data-value': 'true' }, children),
  SelectContent: ({ children }: { children?: React.ReactNode }) =>
    React.createElement(React.Fragment, null, children),
  SelectItem,
}))
mock.module('@/components/ui/sheet', () => ({
  Sheet: ({ open, children }: { open?: boolean; children?: React.ReactNode }) =>
    open ? React.createElement('div', { 'data-sheet': 'open' }, children) : null,
  SheetContent: passthrough('sheet-content'),
  SheetDescription: passthrough('sheet-description'),
  SheetHeader: passthrough('sheet-header'),
  SheetTitle: passthrough('sheet-title'),
}))
mock.module('@/components/ui/tabs', () => ({
  Tabs: ({ children }: { children?: React.ReactNode }) =>
    React.createElement('div', null, children),
  TabsList: passthrough('tabs-list'),
  TabsTrigger: ({ value, children }: { value?: string; children?: React.ReactNode }) =>
    React.createElement('button', { 'data-tab': value }, children),
  TabsContent: ({ value, children }: { value?: string; children?: React.ReactNode }) =>
    React.createElement('section', { 'data-tab-content': value }, children),
}))

interface WorkspaceState {
  project: ProjectDetail | null
  canManage: boolean
  refreshProject: () => Promise<void>
}

const refreshProject = mock(async () => {})
let workspace: WorkspaceState

mock.module('./workspace-context', () => ({ useWorkspace: () => workspace }))

// The UI primitives must be mocked before this component module and its imports load.
const { ProjectSettingsSheet } = await import('./project-settings-sheet')

let renderer: ReactTestRenderer | undefined

function projectMember(overrides: Partial<ProjectMember> = {}): ProjectMember {
  return {
    id: 'pm-1',
    user_id: 'user-1',
    username: 'Ada',
    email: 'ada@example.test',
    avatar_url: null,
    role: 'owner',
    joined_at: '2026-01-01T00:00:00Z',
    ...overrides,
  }
}

function projectAgent(overrides: Partial<ProjectAgent> = {}): ProjectAgent {
  return {
    id: 'pa-1',
    agent_id: 'agent-1',
    name: 'Helper',
    status: 'published',
    ...overrides,
  } as ProjectAgent
}

function project(overrides: Partial<ProjectDetail> = {}): ProjectDetail {
  return {
    id: 'project-1',
    team: { id: 'team-1', name: 'Platform' },
    name: 'Apollo',
    description: null,
    icon: null,
    my_role: 'owner',
    member_count: 1,
    agent_count: 1,
    document_count: 0,
    asset_count: 0,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-02T00:00:00Z',
    can_manage_trash: true,
    members: [projectMember()],
    agents: [projectAgent()],
    ...overrides,
  }
}

function teamMember(overrides: Partial<TeamMember> = {}): TeamMember {
  return {
    id: 'tm-1',
    user_id: 'user-1',
    username: 'Ada',
    email: 'ada@example.test',
    avatar_url: null,
    role: 'member',
    joined_at: '2026-01-01T00:00:00Z',
    ...overrides,
  }
}

function availableAgent(overrides: Partial<AvailableAgent> = {}): AvailableAgent {
  return {
    id: 'agent-2',
    name: 'Researcher',
    description: null,
    avatar_url: null,
    icon: null,
    status: 'published',
    visibility: 'team',
    ...overrides,
  }
}

function setupLoad({
  members = [
    teamMember(),
    teamMember({ id: 'tm-2', user_id: 'user-2', username: 'Beta', email: 'beta@example.test' }),
    teamMember({ id: 'tm-3', user_id: 'user-3', username: 'Gamma', email: 'gamma@other.test' }),
  ],
  agents = [availableAgent()],
}: {
  members?: TeamMember[]
  agents?: AvailableAgent[]
} = {}) {
  const getTeam = spyOn(teamsApi, 'getTeam').mockResolvedValue({
    id: 'team-1',
    name: 'Platform',
    description: null,
    avatar_url: null,
    role: 'owner',
    joined_at: '2026-01-01T00:00:00Z',
    members,
  })
  const listAvailableAgents = spyOn(colslandApi, 'listAvailableAgents').mockResolvedValue(agents)
  return { getTeam, listAvailableAgents }
}

function spyActions() {
  return {
    updateProject: spyOn(colslandApi, 'updateProject').mockResolvedValue(project()),
    addMembers: spyOn(colslandApi, 'addMembers').mockResolvedValue([]),
    updateMemberRole: spyOn(colslandApi, 'updateMemberRole').mockResolvedValue([]),
    removeMember: spyOn(colslandApi, 'removeMember').mockResolvedValue([]),
    addAgents: spyOn(colslandApi, 'addAgents').mockResolvedValue([]),
    removeAgent: spyOn(colslandApi, 'removeAgent').mockResolvedValue([]),
  }
}

async function settle(times = 4) {
  for (let index = 0; index < times; index += 1) {
    await act(async () => {
      const { promise, resolve } = Promise.withResolvers<void>()
      setTimeout(resolve, 0)
      await promise
    })
  }
}

async function mount(open = true, onChange = mock(() => {})) {
  await act(async () => {
    renderer = create(<ProjectSettingsSheet open={open} onOpenChange={onChange} />)
  })
  await settle()
  return onChange
}

function select(label: string): HTMLSelectElement {
  const element = document.querySelector<HTMLSelectElement>(`select[aria-label="${label}"]`)
  expect(element).not.toBeNull()
  return element!
}

function choose(label: string, value: string) {
  const element = select(label)
  element.value = value
  act(() => {
    element.dispatchEvent(new window.Event('change', { bubbles: true }))
  })
}

function type(label: string, value: string) {
  const element = document.querySelector<HTMLInputElement>(`input[aria-label="${label}"]`)!
  element.value = value
  act(() => {
    element.dispatchEvent(new Event('input', { bubbles: true }))
  })
}

beforeEach(() => {
  workspace = { project: project(), canManage: true, refreshProject }
  refreshProject.mockClear()
  refreshProject.mockResolvedValue(undefined)
})

afterEach(() => {
  if (renderer) act(() => renderer!.unmount())
  renderer = undefined
  mock.restore()
})

describe('ProjectSettingsSheet', () => {
  test('renders nothing without a project and does not load data', async () => {
    workspace.project = null
    const getTeam = spyOn(teamsApi, 'getTeam')
    spyOn(colslandApi, 'listAvailableAgents')
    await mount()
    expect(document.querySelector('[data-sheet]')).toBeNull()
    expect(getTeam).not.toHaveBeenCalled()
  })

  test('does not load data while closed', async () => {
    const { getTeam, listAvailableAgents } = setupLoad()
    spyActions()
    await mount(false)
    expect(getTeam).not.toHaveBeenCalled()
    expect(listAvailableAgents).not.toHaveBeenCalled()
    expect(document.querySelector('[data-sheet]')).toBeNull()
  })

  test('loads team members and available agents when opened', async () => {
    const { getTeam, listAvailableAgents } = setupLoad()
    spyActions()
    await mount()
    expect(getTeam).toHaveBeenCalledWith('team-1')
    expect(listAvailableAgents).toHaveBeenCalledWith('project-1')
    expect(document.body.textContent).toContain('membersTab')
    expect(document.body.textContent).toContain('agentsTab')
    expect(document.body.textContent).toContain('Apollo')
    expect(document.querySelector('[data-image-upload]')).not.toBeNull()

    const options = Array.from(select('selectTeamMember').querySelectorAll('option')).map(
      option => option.value,
    )
    expect(options).toEqual(['user-2', 'user-3'])
  })

  test('filters team member candidates by username and email', async () => {
    setupLoad()
    spyActions()
    await mount()

    type('searchTeamMembers', 'beta')
    await settle(1)
    let options = Array.from(select('selectTeamMember').querySelectorAll('option')).map(
      option => option.value,
    )
    expect(options).toEqual(['user-2'])

    type('searchTeamMembers', 'OTHER')
    await settle(1)
    options = Array.from(select('selectTeamMember').querySelectorAll('option')).map(
      option => option.value,
    )
    expect(options).toEqual(['user-3'])

    type('searchTeamMembers', '   ')
    await settle(1)
    options = Array.from(select('selectTeamMember').querySelectorAll('option')).map(
      option => option.value,
    )
    expect(options).toEqual(['user-2', 'user-3'])
  })

  test('adds a selected team member and reloads the project', async () => {
    const { getTeam } = setupLoad()
    const actions = spyActions()
    await mount()

    choose('selectTeamMember', 'user-2')
    const add = select('selectTeamMember').parentElement!.querySelector('button')!
    expect(add.disabled).toBe(false)
    act(() => add.click())
    await settle()

    expect(actions.addMembers).toHaveBeenCalledWith('project-1', ['user-2'], 'editor')
    expect(refreshProject).toHaveBeenCalledTimes(1)
    expect(getTeam.mock.calls.length).toBeGreaterThan(1)
  })

  test('updates a member role, removes a member, and shows the selected role copy', async () => {
    setupLoad()
    const actions = spyActions()
    await mount()

    choose('memberRole', 'viewer')
    await settle()
    expect(actions.updateMemberRole).toHaveBeenCalledWith('project-1', 'user-1', 'viewer')
    expect(refreshProject).toHaveBeenCalledTimes(1)

    const remove = document.querySelector<HTMLButtonElement>(
      '[aria-label="removeMember"]',
    )!
    act(() => remove.click())
    await settle()
    expect(actions.removeMember).toHaveBeenCalledWith('project-1', 'user-1')
    expect(refreshProject).toHaveBeenCalledTimes(2)
  })

  test('keeps controls disabled while an action is in flight', async () => {
    setupLoad()
    const actions = spyActions()
    const { promise, resolve } = Promise.withResolvers<unknown>()
    actions.updateMemberRole.mockReturnValue(promise as Promise<never>)
    await mount()

    choose('memberRole', 'editor')
    await act(async () => {})
    const remove = document.querySelector<HTMLButtonElement>('[aria-label="removeMember"]')!
    expect(remove.disabled).toBe(true)

    await act(async () => {
      resolve([])
      await promise
    })
    await settle()
    expect(refreshProject).toHaveBeenCalledTimes(1)
    expect(document.querySelector<HTMLButtonElement>('[aria-label="removeMember"]')!.disabled).toBe(
      false,
    )
  })

  test('swallows action failures and re-enables the controls', async () => {
    setupLoad()
    const actions = spyActions()
    actions.removeMember.mockRejectedValueOnce(new Error('forbidden'))
    await mount()

    const remove = document.querySelector<HTMLButtonElement>('[aria-label="removeMember"]')!
    act(() => remove.click())
    await settle()

    expect(actions.removeMember).toHaveBeenCalledWith('project-1', 'user-1')
    expect(refreshProject).not.toHaveBeenCalled()
    expect(document.querySelector<HTMLButtonElement>('[aria-label="removeMember"]')!.disabled).toBe(
      false,
    )
  })

  test('updates the project icon through the uploader', async () => {
    setupLoad()
    const actions = spyActions()
    await mount()

    act(() => document.querySelector<HTMLButtonElement>('[data-image-upload]')!.click())
    await settle()
    expect(actions.updateProject).toHaveBeenCalledWith('project-1', {
      icon: 'https://cdn.example.test/icon.png',
    })
    expect(refreshProject).toHaveBeenCalledTimes(1)
  })

  test('adds and removes project agents', async () => {
    setupLoad()
    const actions = spyActions()
    await mount()

    choose('selectAgent', 'agent-2')
    const add = select('selectAgent').parentElement!.querySelector('button')!
    act(() => add.click())
    await settle()
    expect(actions.addAgents).toHaveBeenCalledWith('project-1', ['agent-2'])

    const remove = document.querySelector<HTMLButtonElement>('[aria-label="removeAgent"]')!
    act(() => remove.click())
    await settle()
    expect(actions.removeAgent).toHaveBeenCalledWith('project-1', 'agent-1')
    expect(document.body.textContent).toContain('agentPublished')
  })

  test('shows an offline agent and an empty agent state', async () => {
    setupLoad({ agents: [] })
    spyActions()
    workspace.project = project({
      agents: [projectAgent({ status: 'draft' })],
    })
    await mount()
    expect(document.body.textContent).toContain('agentOffline')

    act(() => renderer!.unmount())
    workspace.project = project({ agents: [] })
    await mount()
    expect(document.body.textContent).toContain('noAgents')
    expect(document.querySelector('select[aria-label="selectAgent"]')).toBeNull()
  })

  test('hides management controls for readers but keeps role and status labels', async () => {
    setupLoad()
    spyActions()
    workspace = {
      project: project({
        members: [
          projectMember({ role: 'owner' }),
          projectMember({ id: 'pm-2', user_id: 'user-2', username: 'Beta', role: 'editor' }),
          projectMember({ id: 'pm-3', user_id: 'user-3', username: 'Gamma', role: 'viewer' }),
        ],
      }),
      canManage: false,
      refreshProject,
    }
    await mount()

    expect(document.querySelector('[data-image-upload]')).toBeNull()
    expect(document.querySelector('input[aria-label="searchTeamMembers"]')).toBeNull()
    expect(document.querySelector('[aria-label="removeMember"]')).toBeNull()
    expect(document.querySelector('[aria-label="removeAgent"]')).toBeNull()
    expect(document.body.textContent).toContain('roleOwner')
    expect(document.body.textContent).toContain('roleEditor')
    expect(document.body.textContent).toContain('roleViewer')
    expect(document.body.textContent).toContain('agentPublished')
  })
})
