import { afterEach, beforeEach, describe, expect, mock, spyOn, test } from 'bun:test'
import React from 'react'

import { act, create } from '@/test-utils/rtl-renderer'
import type { ReactTestRenderer } from '../../../test-utils/rtl-renderer'
import {
  ApiError,
  colslandApi,
  teamsApi,
  type AvailableAgent,
  type ProjectAgent,
  type ProjectMember,
} from '@/lib/api'
import type { ProjectDetail } from '../../../lib/api'
import type { TeamMember } from '@/lib/api/teams'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

const push = mock(() => {})
mock.module('@/lib/navigation', () => ({
  useRouter: () => ({ push }),
}))
mock.module('@/lib/i18n', () => ({
  useLocale: () => 'en',
  useTranslations: () => (key: string) => key,
}))
mock.module('@/hooks/use-debounce', () => ({
  useDebounce: <T,>(value: T) => value,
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

mock.module('@/components/ui/avatar', () => ({
  Avatar: ({ children, className }: { children?: React.ReactNode; className?: string }) =>
    React.createElement('span', { 'data-avatar': 'true', className }, children),
  AvatarImage: ({ src, alt, className }: { src?: string; alt?: string; className?: string }) =>
    React.createElement('img', { src, alt, className }),
  AvatarFallback: ({ children, className }: { children?: React.ReactNode; className?: string }) =>
    React.createElement('span', { 'data-avatar-fallback': 'true', className }, children),
}))
mock.module('@/components/ui/button', () => ({ Button, buttonVariants: () => '' }))
mock.module('@/components/ui/calendar', () => ({
  Calendar: ({
    onSelect,
  }: {
    onSelect?: (date: Date | undefined) => void
  }) =>
    React.createElement(
      'button',
      {
        type: 'button',
        'data-calendar-pick': 'true',
        onClick: () => onSelect?.(new Date(2026, 11, 25, 12, 0, 0)),
      },
      'pick-date',
    ),
}))
mock.module('@/components/ui/popover', () => ({
  Popover: ({ children }: { children?: React.ReactNode }) =>
    React.createElement('div', { 'data-popover': 'true' }, children),
  PopoverTrigger: ({
    render,
    children,
  }: {
    render?: React.ReactElement
    children?: React.ReactNode
  }) => (render ? React.cloneElement(render, undefined, children) : React.createElement(React.Fragment, null, children)),
  PopoverContent: ({ children }: { children?: React.ReactNode }) =>
    React.createElement('div', { 'data-popover-content': 'true' }, children),
}))
mock.module('@/components/ui/input', () => ({
  Input: ({ onChange, ...props }: React.InputHTMLAttributes<HTMLInputElement>) =>
    React.createElement('input', { ...props, onInput: onChange }),
}))
mock.module('@/components/ui/textarea', () => ({
  Textarea: ({ onChange, ...props }: React.TextareaHTMLAttributes<HTMLTextAreaElement>) =>
    React.createElement('textarea', { ...props, onInput: onChange }, null),
}))
mock.module('@/components/ui/dialog', () => ({
  Dialog: ({
    open,
    onOpenChange,
    children,
  }: {
    open?: boolean
    onOpenChange?: (open: boolean) => void
    children?: React.ReactNode
  }) =>
    open
      ? React.createElement(
          'div',
          {
            'data-dialog': 'open',
            onKeyDown: (event: KeyboardEvent) => {
              if (event.key === 'Escape') onOpenChange?.(false)
            },
          },
          children,
        )
      : null,
  DialogContent: passthrough('dialog-content'),
  DialogDescription: passthrough('dialog-description'),
  DialogFooter: passthrough('dialog-footer'),
  DialogHeader: passthrough('dialog-header'),
  DialogTitle: passthrough('dialog-title'),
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
    deleteProject: spyOn(colslandApi, 'deleteProject').mockResolvedValue({}),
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
      setTimeout(() => resolve(), 0)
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

function openAddMemberDialog() {
  const button = document.querySelector<HTMLButtonElement>('[data-add-trigger="member"]')!
  expect(button).not.toBeNull()
  act(() => button.click())
}

function openAddAgentDialog() {
  const button = document.querySelector<HTMLButtonElement>('[data-add-trigger="agent"]')!
  expect(button).not.toBeNull()
  act(() => button.click())
}

function typeTextarea(label: string, value: string) {
  const element = document.querySelector<HTMLTextAreaElement>(`textarea[aria-label="${label}"]`)!
  element.value = value
  act(() => {
    element.dispatchEvent(new Event('input', { bubbles: true }))
  })
}

beforeEach(() => {
  workspace = { project: project(), canManage: true, refreshProject }
  refreshProject.mockClear()
  refreshProject.mockResolvedValue(undefined)
  push.mockClear()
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
    expect(document.querySelector('select[aria-label="selectTeamMember"]')).toBeNull()

    openAddMemberDialog()
    await settle(1)
    const options = Array.from(document.querySelectorAll('[data-candidate-member]')).map(
      option => option.getAttribute('data-candidate-member'),
    )
    expect(options).toEqual(['user-2', 'user-3'])
  })

  test('filters team member candidates by username and email', async () => {
    setupLoad()
    spyActions()
    await mount()

    openAddMemberDialog()
    await settle(1)

    type('searchTeamMembers', 'beta')
    await settle(1)
    let options = Array.from(document.querySelectorAll('[data-candidate-member]')).map(
      option => option.getAttribute('data-candidate-member'),
    )
    expect(options).toEqual(['user-2'])

    type('searchTeamMembers', 'OTHER')
    await settle(1)
    options = Array.from(document.querySelectorAll('[data-candidate-member]')).map(
      option => option.getAttribute('data-candidate-member'),
    )
    expect(options).toEqual(['user-3'])

    type('searchTeamMembers', 'nobody-at-all')
    await settle(1)
    expect(document.querySelector('[data-dialog="open"]')?.textContent).toContain('noMatchingMembers')

    type('searchTeamMembers', '   ')
    await settle(1)
    options = Array.from(document.querySelectorAll('[data-candidate-member]')).map(
      option => option.getAttribute('data-candidate-member'),
    )
    expect(options).toEqual(['user-2', 'user-3'])
  })

  test('adds a selected team member and reloads the project', async () => {
    const { getTeam } = setupLoad()
    const actions = spyActions()
    await mount()

    openAddMemberDialog()
    await settle(1)
    act(() => document.querySelector<HTMLButtonElement>('[data-candidate-member="user-2"]')!.click())
    await settle(1)
    const dialog = document.querySelector('[data-dialog="open"]')!
    // Handles cancel closing the dialog and resetting selection
    const cancel = Array.from(dialog.querySelectorAll<HTMLButtonElement>('button')).find(
      button => button.textContent?.includes('cancel'),
    )!
    act(() => cancel.click())
    await settle(1)
    expect(document.querySelector('[data-dialog="open"]')).toBeNull()

    openAddMemberDialog()
    await settle(1)
    act(() => document.querySelector<HTMLButtonElement>('[data-candidate-member="user-2"]')!.click())
    act(() => document.querySelector<HTMLButtonElement>('[data-candidate-member="user-3"]')!.click())
    await settle(1)
    const dialog2 = document.querySelector('[data-dialog="open"]')!
    const add = Array.from(dialog2.querySelectorAll<HTMLButtonElement>('button')).find(
      button => button.textContent?.includes('add'),
    )!
    expect(add.disabled).toBe(false)
    expect(add.textContent).toContain('(2)')
    act(() => add.click())
    await settle()

    expect(actions.addMembers).toHaveBeenCalledWith('project-1', ['user-2', 'user-3'], 'editor')
    expect(refreshProject).toHaveBeenCalledTimes(1)
    expect(getTeam.mock.calls.length).toBeGreaterThan(1)
    expect(document.querySelector('[data-dialog="open"]')).toBeNull()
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

    expect(document.querySelector('select[aria-label="selectAgent"]')).toBeNull()
    openAddAgentDialog()
    await settle(1)

    const cancelDialog = document.querySelector('[data-dialog="open"]')!
    const cancel = Array.from(cancelDialog.querySelectorAll<HTMLButtonElement>('button')).find(
      button => button.textContent?.includes('cancel'),
    )!
    act(() => cancel.click())
    await settle(1)
    expect(document.querySelector('[data-dialog="open"]')).toBeNull()

    openAddAgentDialog()
    await settle(1)
    const agentSearchInput = document.querySelector<HTMLInputElement>('[data-dialog="open"] input[aria-label="searchAgents"]')!
    agentSearchInput.value = 'none-match'
    act(() => {
      agentSearchInput.dispatchEvent(new Event('input', { bubbles: true }))
    })
    await settle(1)
    expect(document.querySelector('[data-dialog="open"]')?.textContent).toContain('noMatchingAgents')
    agentSearchInput.value = ''
    act(() => {
      agentSearchInput.dispatchEvent(new Event('input', { bubbles: true }))
    })
    await settle(1)
    act(() => document.querySelector<HTMLButtonElement>('[data-candidate-agent="agent-2"]')!.click())
    await settle(1)
    const dialog = document.querySelector('[data-dialog="open"]')!
    const add = Array.from(dialog.querySelectorAll<HTMLButtonElement>('button')).find(
      button => button.textContent?.includes('add'),
    )!
    act(() => add.click())
    await settle()
    expect(actions.addAgents).toHaveBeenCalledWith('project-1', ['agent-2'])
    expect(document.querySelector('[data-dialog="open"]')).toBeNull()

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
    expect(document.querySelector('[data-edit-field="name"]')).toBeNull()
    expect(document.querySelector('[data-edit-field="description"]')).toBeNull()
    expect(document.querySelector('input[aria-label="projectName"]')).toBeNull()
    expect(document.querySelector('textarea[aria-label="projectDescription"]')).toBeNull()
    expect(document.querySelector('button[type="submit"]')).toBeNull()
    expect(document.querySelector('input[aria-label="searchTeamMembers"]')).toBeNull()
    expect(document.querySelector('[aria-label="removeMember"]')).toBeNull()
    expect(document.querySelector('[aria-label="removeAgent"]')).toBeNull()
    expect(document.body.textContent).toContain('roleOwner')
    expect(document.body.textContent).toContain('roleEditor')
    expect(document.body.textContent).toContain('roleViewer')
    expect(document.body.textContent).toContain('agentPublished')
  })

  test('filters the existing members and agents lists from the top search bars', async () => {
    setupLoad()
    spyActions()
    workspace.project = project({
      members: [
        projectMember({ id: 'pm-1', user_id: 'user-1', username: 'Ada', email: 'ada@example.test' }),
        projectMember({ id: 'pm-2', user_id: 'user-2', username: 'Grace', email: 'grace@other.test' }),
      ],
      agents: [
        projectAgent({ id: 'pa-1', agent_id: 'agent-1', name: 'Helper', icon: '/agent-helper.png' }),
        projectAgent({ id: 'pa-2', agent_id: 'agent-2', name: 'Reviewer', icon: '🤖' }),
      ],
    })
    await mount()

    expect(document.querySelector('img[src="/agent-helper.png"]')).not.toBeNull()
    expect(document.body.textContent).toContain('🤖')

    type('searchMembers', 'grace')
    await settle(1)
    expect(document.body.textContent).toContain('Grace')
    expect(document.body.textContent).not.toContain('Ada')

    type('searchMembers', 'example.test')
    await settle(1)
    expect(document.body.textContent).toContain('Ada')
    expect(document.body.textContent).not.toContain('Grace')

    type('searchMembers', 'nobody')
    await settle(1)
    expect(document.body.textContent).toContain('noMatchingMembers')

    type('searchAgents', 'review')
    await settle(1)
    expect(document.body.textContent).toContain('Reviewer')
    expect(document.body.textContent).not.toContain('Helper')

    type('searchAgents', 'unknown-agent')
    await settle(1)
    expect(document.body.textContent).toContain('noMatchingAgents')

    expect(document.querySelector('[data-add-trigger="member"]')?.getAttribute('aria-label')).toBe('addMember')
    expect(document.querySelector('[data-add-trigger="member"]')?.textContent).toBe('')
    expect(document.querySelector('[data-add-trigger="agent"]')?.getAttribute('aria-label')).toBe('addAgent')
    expect(document.querySelector('[data-add-trigger="agent"]')?.textContent).toBe('')
  })

  test('renders fixed timestamps and manages custom properties', async () => {
    setupLoad()
    const actions = spyActions()
    workspace.project = project({
      custom_properties: [
        { id: 'p-1', key: 'End date', type: 'date', value: '2026-12-31' },
        { id: 'p-2', key: 'Tags', type: 'tags', value: ['Q4', 'Core'] },
      ],
    })
    await mount()

    expect(document.body.textContent).toContain('createdAtLabel')
    expect(document.body.textContent).toContain('updatedAtLabel')
    expect(document.body.textContent).toContain('2026-12-31')
    expect(document.body.textContent).toContain('Q4')
    expect(document.body.textContent).toContain('Core')

    // Add a new tags property
    act(() => document.querySelector<HTMLButtonElement>('[data-add-trigger="property"]')!.click())
    await settle(1)
    type('propertyKey', 'Labels')
    choose('propertyType', 'tags')
    await settle(1)
    type('propertyValue', 'Alpha, Beta')
    await settle(1)
    const form = document.querySelector('[data-dialog="open"] form')!
    act(() => form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))
    await settle()

    expect(actions.updateProject).toHaveBeenCalledTimes(1)
    const saved = actions.updateProject.mock.calls[0][1].custom_properties!
    expect(saved).toHaveLength(3)
    expect(saved[2].key).toBe('Labels')
    expect(saved[2].type).toBe('tags')
    expect(saved[2].value).toEqual(['Alpha', 'Beta'])

    // Remove the first custom property
    act(() => document.querySelector<HTMLButtonElement>('[aria-label="removeProperty"]')!.click())
    await settle()
    expect(actions.updateProject).toHaveBeenLastCalledWith('project-1', {
      custom_properties: [{ id: 'p-2', key: 'Tags', type: 'tags', value: ['Q4', 'Core'] }],
      expected_updated_at: '2026-01-02T00:00:00Z',
    })

    // Add a date property using the wrapped Calendar popover picker (not native input[type="date"])
    act(() => document.querySelector<HTMLButtonElement>('[data-add-trigger="property"]')!.click())
    await settle(1)
    type('propertyKey', 'Launch')
    choose('propertyType', 'date')
    await settle(1)
    expect(document.querySelector('input[type="date"]')).toBeNull()
    act(() => document.querySelector<HTMLButtonElement>('[data-calendar-pick="true"]')!.click())
    await settle(1)
    const dateForm = document.querySelector('[data-dialog="open"] form')!
    act(() => dateForm.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))
    await settle()
    const savedDate = actions.updateProject.mock.calls[actions.updateProject.mock.calls.length - 1][1].custom_properties!
    expect(savedDate[savedDate.length - 1].key).toBe('Launch')
    expect(savedDate[savedDate.length - 1].type).toBe('date')
    expect(savedDate[savedDate.length - 1].value).toBe('2026-12-25')
  })

  test('edits an existing custom property and preserves its id', async () => {
    setupLoad()
    const actions = spyActions()
    workspace.project = project({
      custom_properties: [
        { id: 'p-1', key: 'Owner', type: 'text', value: 'Alice' },
        { id: 'p-2', key: 'Tags', type: 'tags', value: ['Q4', 'Core'] },
      ],
    })
    await mount()

    act(() => document.querySelectorAll<HTMLButtonElement>('[aria-label="editProperty"]')[1].click())
    await settle(1)
    expect(document.querySelector<HTMLInputElement>('[aria-label="propertyKey"]')!.value).toBe('Tags')
    expect(document.querySelector<HTMLInputElement>('[aria-label="propertyValue"]')!.value).toBe('Q4, Core')

    type('propertyKey', 'Labels')
    type('propertyValue', 'Q4, Launch')
    await settle(1)
    act(() => document.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))
    await settle()

    expect(actions.updateProject).toHaveBeenCalledWith('project-1', {
      custom_properties: [
        { id: 'p-1', key: 'Owner', type: 'text', value: 'Alice' },
        { id: 'p-2', key: 'Labels', type: 'tags', value: ['Q4', 'Launch'] },
      ],
      expected_updated_at: '2026-01-02T00:00:00Z',
    })
  })

  test('allows editing an existing property when at the 50-item limit', async () => {
    setupLoad()
    const actions = spyActions()
    workspace.project = project({
      custom_properties: Array.from({ length: 50 }, (_, index) => ({
        id: `p-${index}`,
        key: `Prop ${index}`,
        type: 'text' as const,
        value: `v-${index}`,
      })),
    })
    await mount()

    act(() => document.querySelectorAll<HTMLButtonElement>('[aria-label="editProperty"]')[0].click())
    await settle(1)
    const submitBtn = document.querySelector<HTMLButtonElement>('form button[type="submit"]')!
    expect(submitBtn.disabled).toBe(false)
    type('propertyValue', 'updated')
    await settle(1)
    act(() => document.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))
    await settle()

    const saved = actions.updateProject.mock.calls[0][1].custom_properties!
    expect(saved).toHaveLength(50)
    expect(saved[0]).toEqual({ id: 'p-0', key: 'Prop 0', type: 'text', value: 'updated' })
  })

  test('preserves unchanged comma-containing tag values and raw text whitespace on rename', async () => {
    setupLoad()
    const actions = spyActions()
    workspace.project = project({
      custom_properties: [
        { id: 'p-tags', key: 'Region', type: 'tags', value: ['Sales, EMEA'] },
        { id: 'p-text', key: 'Note', type: 'text', value: '  abc  ' },
      ],
    })
    await mount()

    act(() => document.querySelectorAll<HTMLButtonElement>('[aria-label="editProperty"]')[0].click())
    await settle(1)
    type('propertyKey', 'Regions')
    await settle(1)
    act(() => document.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))
    await settle()

    expect(actions.updateProject).toHaveBeenNthCalledWith(1, 'project-1', {
      custom_properties: [
        { id: 'p-tags', key: 'Regions', type: 'tags', value: ['Sales, EMEA'] },
        { id: 'p-text', key: 'Note', type: 'text', value: '  abc  ' },
      ],
      expected_updated_at: '2026-01-02T00:00:00Z',
    })

    act(() => document.querySelectorAll<HTMLButtonElement>('[aria-label="editProperty"]')[1].click())
    await settle(1)
    type('propertyKey', 'Notes')
    await settle(1)
    act(() => document.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))
    await settle()

    expect(actions.updateProject).toHaveBeenNthCalledWith(2, 'project-1', {
      custom_properties: [
        { id: 'p-tags', key: 'Region', type: 'tags', value: ['Sales, EMEA'] },
        { id: 'p-text', key: 'Notes', type: 'text', value: '  abc  ' },
      ],
      expected_updated_at: '2026-01-02T00:00:00Z',
    })
  })

  test('tracks edited property by id across conflict refreshes and reports missing target', async () => {
    setupLoad()
    const actions = spyActions()
    workspace.project = project({
      custom_properties: [
        { id: 'p-a', key: 'A', type: 'text', value: '1' },
        { id: 'p-b', key: 'B', type: 'text', value: '2' },
        { id: 'p-c', key: 'C', type: 'text', value: '3' },
      ],
    })
    workspace.refreshProject.mockImplementationOnce(async () => {
      workspace.project = project({
        updated_at: '2026-01-03T00:00:00Z',
        custom_properties: [
          { id: 'p-b', key: 'B', type: 'text', value: '2' },
          { id: 'p-c', key: 'C', type: 'text', value: '3' },
        ],
      })
    })
    actions.updateProject.mockRejectedValueOnce(new ApiError(6731, 'conflict'))
    await mount()

    act(() => document.querySelectorAll<HTMLButtonElement>('[aria-label="editProperty"]')[1].click())
    await settle(1)
    type('propertyValue', '2-edited')
    await settle(1)
    act(() => document.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))
    await settle()

    // Re-render the existing root with the refreshed project where p-a was deleted so p-b shifted to index 0
    const onChange = mock(() => {})
    await act(async () => {
      renderer!.update(<ProjectSettingsSheet open onOpenChange={onChange} />)
    })
    await settle()
    act(() => document.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))
    await settle()

    expect(actions.updateProject).toHaveBeenNthCalledWith(2, 'project-1', {
      custom_properties: [
        { id: 'p-b', key: 'B', type: 'text', value: '2-edited' },
        { id: 'p-c', key: 'C', type: 'text', value: '3' },
      ],
      expected_updated_at: '2026-01-03T00:00:00Z',
    })

    // Now test when the target property itself disappears after conflict refresh
    workspace.refreshProject.mockImplementationOnce(async () => {
      workspace.project = project({
        updated_at: '2026-01-04T00:00:00Z',
        custom_properties: [{ id: 'p-c', key: 'C', type: 'text', value: '3' }],
      })
    })
    actions.updateProject.mockRejectedValueOnce(new ApiError(6731, 'conflict'))
    act(() => document.querySelectorAll<HTMLButtonElement>('[aria-label="editProperty"]')[0].click())
    await settle(1)
    type('propertyValue', '2-again')
    await settle(1)
    act(() => document.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))
    await settle()
    await act(async () => {
      renderer!.update(<ProjectSettingsSheet open onOpenChange={onChange} />)
    })
    await settle()
    act(() => document.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))
    await settle()

    expect(document.querySelector('[role="alert"]')?.textContent).toContain('propertyNotFound')
    expect(actions.updateProject).toHaveBeenCalledTimes(3)
  })

  test('targets the clicked row when editing legacy duplicate property IDs and mints a unique id', async () => {
    setupLoad()
    const actions = spyActions()
    workspace.project = project({
      custom_properties: [
        { id: 'dup', key: 'First', type: 'text', value: 'A' },
        { id: 'dup', key: 'Second', type: 'text', value: 'B' },
      ],
    })
    await mount()

    act(() => document.querySelectorAll<HTMLButtonElement>('[aria-label="editProperty"]')[1].click())
    await settle(1)
    expect(document.querySelector<HTMLInputElement>('[aria-label="propertyKey"]')!.value).toBe('Second')
    type('propertyValue', 'B-edited')
    await settle(1)
    act(() => document.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))
    await settle()

    const saved = actions.updateProject.mock.calls[0][1].custom_properties!
    expect(saved[0]).toEqual({ id: 'dup', key: 'First', type: 'text', value: 'A' })
    expect(saved[1].key).toBe('Second')
    expect(saved[1].value).toBe('B-edited')
    expect(saved[1].id).not.toBe('dup')
    expect(saved[1].id.length).toBeGreaterThan(0)
  })

  test('handles concurrent conflict refreshes for legacy duplicate property IDs safely', async () => {
    setupLoad()
    const actions = spyActions()
    const onChange = mock(() => {})

    // Case 1: both duplicates still exist after refresh with distinct content -> resolves by snapshot
    workspace.project = project({
      updated_at: '2026-01-02T00:00:00Z',
      custom_properties: [
        { id: 'dup', key: 'TagsA', type: 'tags', value: ['one'] },
        { id: 'dup', key: 'TagsB', type: 'tags', value: ['two'] },
      ],
    })
    workspace.refreshProject.mockImplementationOnce(async () => {
      workspace.project = project({
        updated_at: '2026-01-03T00:00:00Z',
        custom_properties: [
          { id: 'dup', key: 'TagsB', type: 'tags', value: ['two'] },
          { id: 'dup', key: 'TagsA', type: 'tags', value: ['one'] },
        ],
      })
    })
    actions.updateProject.mockRejectedValueOnce(new ApiError(6731, 'conflict'))
    await mount(true, onChange)

    act(() => document.querySelectorAll<HTMLButtonElement>('[aria-label="editProperty"]')[1].click())
    await settle(1)
    type('propertyKey', 'TagsB-renamed')
    await settle(1)
    act(() => document.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))
    await settle()
    await act(async () => {
      renderer!.update(<ProjectSettingsSheet open onOpenChange={onChange} />)
    })
    await settle()
    act(() => document.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))
    await settle()

    const saved = actions.updateProject.mock.calls[1][1].custom_properties!
    expect(saved[0].key).toBe('TagsB-renamed')
    expect(saved[0].value).toEqual(['two'])
    expect(saved[0].id).not.toBe('dup')
    expect(saved[1]).toEqual({ id: 'dup', key: 'TagsA', type: 'tags', value: ['one'] })

    // Case 2: the clicked duplicate was deleted after refresh, leaving only the other duplicate -> reports missing
    workspace.project = project({
      updated_at: '2026-01-04T00:00:00Z',
      custom_properties: [
        { id: 'dup', key: 'First', type: 'text', value: 'A' },
        { id: 'dup', key: 'Second', type: 'text', value: 'B' },
      ],
    })
    workspace.refreshProject.mockImplementationOnce(async () => {
      workspace.project = project({
        updated_at: '2026-01-05T00:00:00Z',
        custom_properties: [{ id: 'dup', key: 'First', type: 'text', value: 'A' }],
      })
    })
    actions.updateProject.mockRejectedValueOnce(new ApiError(6731, 'conflict'))
    await act(async () => {
      renderer!.update(<ProjectSettingsSheet open onOpenChange={onChange} />)
    })
    await settle()
    act(() => document.querySelectorAll<HTMLButtonElement>('[aria-label="editProperty"]')[1].click())
    await settle(1)
    type('propertyValue', 'B-edited')
    await settle(1)
    act(() => document.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))
    await settle()
    await act(async () => {
      renderer!.update(<ProjectSettingsSheet open onOpenChange={onChange} />)
    })
    await settle()
    act(() => document.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))
    await settle()

    expect(document.querySelector('[role="alert"]')?.textContent).toContain('propertyNotFound')
    expect(actions.updateProject).toHaveBeenCalledTimes(3)

    // Case 3: both duplicates share identical content after a concurrent refresh (ambiguous) -> reports missing
    workspace.project = project({
      updated_at: '2026-01-06T00:00:00Z',
      custom_properties: [
        { id: 'dup', key: 'Same', type: 'text', value: 'x' },
        { id: 'dup', key: 'Same', type: 'text', value: 'y' },
      ],
    })
    workspace.refreshProject.mockImplementationOnce(async () => {
      workspace.project = project({
        updated_at: '2026-01-07T00:00:00Z',
        custom_properties: [
          { id: 'dup', key: 'Same', type: 'text', value: 'y' },
          { id: 'dup', key: 'Same', type: 'text', value: 'y' },
        ],
      })
    })
    actions.updateProject.mockRejectedValueOnce(new ApiError(6731, 'conflict'))
    await act(async () => {
      renderer!.update(<ProjectSettingsSheet open onOpenChange={onChange} />)
    })
    await settle()
    act(() => document.querySelectorAll<HTMLButtonElement>('[aria-label="editProperty"]')[1].click())
    await settle(1)
    type('propertyValue', 'y-edited')
    await settle(1)
    act(() => document.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))
    await settle()
    await act(async () => {
      renderer!.update(<ProjectSettingsSheet open onOpenChange={onChange} />)
    })
    await settle()
    act(() => document.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))
    await settle()

    expect(document.querySelector('[role="alert"]')?.textContent).toContain('propertyNotFound')
    expect(actions.updateProject).toHaveBeenCalledTimes(4)
  })

  test('removes only the clicked entry when legacy duplicate property IDs exist and enforces 50-item limit', async () => {
    setupLoad()
    const actions = spyActions()
    workspace.project = project({
      custom_properties: [
        { id: 'dup', key: 'First', type: 'text', value: 'A' },
        { id: 'dup', key: 'Second', type: 'text', value: 'B' },
      ],
    })
    await mount()

    act(() => document.querySelectorAll<HTMLButtonElement>('[aria-label="removeProperty"]')[0].click())
    await settle()
    expect(actions.updateProject).toHaveBeenCalledWith('project-1', {
      custom_properties: [{ id: 'dup', key: 'Second', type: 'text', value: 'B' }],
      expected_updated_at: '2026-01-02T00:00:00Z',
    })

    act(() => renderer!.unmount())
    workspace.project = project({
      custom_properties: Array.from({ length: 50 }, (_, index) => ({
        id: `p-${index}`,
        key: `Prop ${index}`,
        type: 'text' as const,
        value: 'v',
      })),
    })
    await mount()
    expect(document.querySelector<HTMLButtonElement>('[data-add-trigger="property"]')!.disabled).toBe(true)
    expect(document.body.textContent).toContain('propertyLimitReached')
  })

  test('reloads project and preserves pending property input on 409 conflict', async () => {
    setupLoad()
    const actions = spyActions()
    actions.updateProject.mockRejectedValueOnce(new ApiError(6731, 'conflict'))
    await mount()

    act(() => document.querySelector<HTMLButtonElement>('[data-add-trigger="property"]')!.click())
    await settle(1)
    type('propertyKey', 'Status')
    type('propertyValue', 'Active')
    await settle(1)
    const form = document.querySelector('[data-dialog="open"] form')!
    act(() => form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))
    await settle()

    expect(refreshProject).toHaveBeenCalledTimes(1)
    expect(refreshProject).toHaveBeenCalledWith({ preserveOnError: true })
    expect(document.querySelector('[data-dialog="open"]')).not.toBeNull()
    expect(document.querySelector<HTMLInputElement>('input[aria-label="propertyKey"]')?.value).toBe('Status')
    expect(document.querySelector<HTMLInputElement>('input[aria-label="propertyValue"]')?.value).toBe('Active')
  })

  test('closes add-property dialog when mutation succeeds even if auxiliary reload fails', async () => {
    const { listAvailableAgents } = setupLoad()
    const actions = spyActions()
    await mount()

    listAvailableAgents.mockRejectedValueOnce(new Error('aux failure'))
    act(() => document.querySelector<HTMLButtonElement>('[data-add-trigger="property"]')!.click())
    await settle(1)
    type('propertyKey', 'Owner')
    type('propertyValue', 'Team A')
    await settle(1)
    const form = document.querySelector('[data-dialog="open"] form')!
    act(() => form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))
    await settle()

    expect(actions.updateProject).toHaveBeenCalledTimes(1)
    expect(document.querySelector('[data-dialog="open"]')).toBeNull()
  })

  test('edits and saves project name and description inline on click', async () => {
    setupLoad()
    const actions = spyActions()
    workspace.project = project({ description: 'Old desc' })
    await mount()

    // Starts as plain clickable text, not input boxes
    expect(document.querySelector('input[aria-label="projectName"]')).toBeNull()
    expect(document.querySelector('textarea[aria-label="projectDescription"]')).toBeNull()

    // Click name to edit
    act(() => document.querySelector<HTMLButtonElement>('[data-edit-field="name"]')!.click())
    await settle(1)
    const nameInput = document.querySelector<HTMLInputElement>('input[aria-label="projectName"]')!
    expect(nameInput).not.toBeNull()
    const saveNameBtn = document.querySelector<HTMLButtonElement>('button[type="submit"]')!
    expect(saveNameBtn.disabled).toBe(true)

    // Escape cancels editing
    act(() => {
      nameInput.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    })
    await settle(1)
    expect(document.querySelector('input[aria-label="projectName"]')).toBeNull()

    // Edit and save name
    act(() => document.querySelector<HTMLButtonElement>('[data-edit-field="name"]')!.click())
    await settle(1)
    type('projectName', '  New Apollo  ')
    await settle(1)
    const nameForm = document.querySelector<HTMLInputElement>('input[aria-label="projectName"]')!.closest('form')!
    act(() => nameForm.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))
    await settle()
    expect(actions.updateProject).toHaveBeenCalledWith('project-1', { name: 'New Apollo' })
    expect(refreshProject).toHaveBeenCalledTimes(1)
    expect(document.querySelector('input[aria-label="projectName"]')).toBeNull()

    // Click description to edit and clear to null
    act(() => document.querySelector<HTMLButtonElement>('[data-edit-field="description"]')!.click())
    await settle(1)
    typeTextarea('projectDescription', '   ')
    await settle(1)
    const descForm = document.querySelector<HTMLTextAreaElement>('textarea[aria-label="projectDescription"]')!.closest('form')!
    act(() => descForm.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))
    await settle()
    expect(actions.updateProject).toHaveBeenLastCalledWith('project-1', { description: null })
    expect(document.querySelector('textarea[aria-label="projectDescription"]')).toBeNull()

    // Handles save failure gracefully and keeps editor open
    actions.updateProject.mockRejectedValueOnce(new Error('network'))
    act(() => document.querySelector<HTMLButtonElement>('[data-edit-field="description"]')!.click())
    await settle(1)
    typeTextarea('projectDescription', 'Updated desc')
    await settle(1)
    const descForm2 = document.querySelector<HTMLTextAreaElement>('textarea[aria-label="projectDescription"]')!.closest('form')!
    act(() => descForm2.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))
    await settle()
    expect(document.querySelector('textarea[aria-label="projectDescription"]')).not.toBeNull()

    // Cancel exits description editing
    const cancelBtn = Array.from(descForm2.querySelectorAll<HTMLButtonElement>('button')).find(
      button => button.textContent === 'cancel',
    )!
    act(() => cancelBtn.click())
    await settle(1)
    expect(document.querySelector('textarea[aria-label="projectDescription"]')).toBeNull()
  })

  test('deletes the project only after matching the project name', async () => {
    setupLoad()
    const actions = spyActions()
    const onOpenChange = await mount()

    const openDeleteButton = Array.from(document.querySelectorAll<HTMLButtonElement>('button')).find(
      button => button.textContent?.includes('deleteProject'),
    )!
    expect(openDeleteButton.parentElement?.className).toContain('justify-end')
    act(() => openDeleteButton.click())
    await settle(1)

    const dialog = document.querySelector('[data-dialog="open"]')!
    expect(dialog).not.toBeNull()

    const confirmButtons = Array.from(dialog.querySelectorAll<HTMLButtonElement>('button'))
    const cancelButton = confirmButtons[0]
    const confirmDeleteButton = confirmButtons[1]
    expect(confirmDeleteButton.disabled).toBe(true)

    type('deleteProjectConfirmHint', 'Wrong')
    await settle(1)
    expect(confirmDeleteButton.disabled).toBe(true)

    type('deleteProjectConfirmHint', ' Apollo ')
    await settle(1)
    expect(confirmDeleteButton.disabled).toBe(true)

    type('deleteProjectConfirmHint', 'Apollo')
    await settle(1)
    expect(confirmDeleteButton.disabled).toBe(false)

    // Cancel closes the dialog and resets the input
    act(() => cancelButton.click())
    await settle(1)
    expect(document.querySelector('[data-dialog="open"]')).toBeNull()

    // Re-open, fail once, then succeed
    act(() => openDeleteButton.click())
    await settle(1)
    type('deleteProjectConfirmHint', ' Apollo ')
    await settle(1)
    const dialog2 = document.querySelector('[data-dialog="open"]')!
    const confirmDeleteButton2 = Array.from(dialog2.querySelectorAll<HTMLButtonElement>('button'))[1]
    expect(confirmDeleteButton2.disabled).toBe(true)
    type('deleteProjectConfirmHint', 'Apollo')
    await settle(1)

    actions.deleteProject.mockRejectedValueOnce(new Error('server error'))
    act(() => confirmDeleteButton2.click())
    await settle()
    expect(actions.deleteProject).toHaveBeenCalledWith('project-1', 'Apollo')
    expect(push).not.toHaveBeenCalled()

    act(() => confirmDeleteButton2.click())
    await settle()
    expect(onOpenChange).toHaveBeenCalledWith(false)
    expect(push).toHaveBeenCalledWith('/colsland')
  })
})
