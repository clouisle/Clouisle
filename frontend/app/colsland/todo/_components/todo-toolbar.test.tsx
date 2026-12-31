import { afterEach, beforeAll, describe, expect, mock, test } from 'bun:test'
import React from 'react'
import { NextIntlClientProvider } from '@/lib/i18n'

import { act, create } from '@/test-utils/rtl-renderer'
import type { ReactTestRenderer } from '../../../../test-utils/rtl-renderer'
import platformMessages from '@/i18n/en/platform.json'
import type { TodoMember, TodoProject, TodoManagedTeam } from '@/lib/api'
import {
  DEFAULT_TODO_FILTERS,
  defaultTodoPreferences,
  type TodoFilters,
  type TodoPreferences,
} from '../_lib/todo-utils'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

type SelectContextValue = {
  value?: string
  onValueChange?: (value: string) => void
}

const SelectContext = React.createContext<SelectContextValue>({})

mock.module('@/components/ui/select', () => ({
  Select: ({ value, onValueChange, children }: SelectContextValue & { children?: React.ReactNode }) =>
    React.createElement(
      'div',
      { 'data-select-root': '' },
      React.createElement(SelectContext.Provider, { value: { value, onValueChange } }, children),
    ),
  SelectTrigger: ({ children, ...props }: { children?: React.ReactNode } & Record<string, unknown>) =>
    React.createElement('button', { type: 'button', ...props }, children),
  SelectValue: ({ children }: { children?: React.ReactNode }) => React.createElement(React.Fragment, null, children),
  SelectContent: ({ children }: { children?: React.ReactNode }) =>
    React.createElement('div', { 'data-select-content': '' }, children),
  SelectItem: ({ value, children }: { value: string; children?: React.ReactNode }) => {
    const context = React.useContext(SelectContext)
    return React.createElement(
      'button',
      { type: 'button', 'data-select-item': value, onClick: () => context.onValueChange?.(value) },
      children,
    )
  },
}))

mock.module('@/components/ui/popover', () => ({
  Popover: ({ children }: { children?: React.ReactNode }) =>
    React.createElement('div', { 'data-popover-root': '' }, children),
  PopoverTrigger: ({ render, children }: { render: React.ReactElement; children?: React.ReactNode }) =>
    React.cloneElement(render, {}, children),
  PopoverContent: ({ children }: { children?: React.ReactNode }) =>
    React.createElement('div', { 'data-slot': 'popover-content' }, children),
}))

mock.module('@/components/ui/checkbox', () => ({
  Checkbox: ({ checked, onCheckedChange }: { checked?: boolean; onCheckedChange?: (value: boolean) => void }) =>
    React.createElement('input', {
      type: 'checkbox',
      checked: Boolean(checked),
      onChange: () => onCheckedChange?.(!checked),
    }),
}))

mock.module('@/components/ui/switch', () => ({
  Switch: ({ checked, onCheckedChange }: { checked?: boolean; onCheckedChange?: (value: boolean) => void }) =>
    React.createElement('button', {
      type: 'button',
      role: 'switch',
      'aria-checked': Boolean(checked),
      onClick: () => onCheckedChange?.(!checked),
    }),
}))

mock.module('@/components/ui/button', () => ({
  Button: ({ children, ...props }: Record<string, unknown>) =>
    React.createElement('button', { type: 'button', ...props }, children as React.ReactNode),
}))

mock.module('@/components/ui/badge', () => ({
  Badge: ({ children }: { children?: React.ReactNode }) => React.createElement('span', null, children),
}))

mock.module('@/components/ui/separator', () => ({
  Separator: () => React.createElement('hr'),
}))

mock.module('@/components/ui/calendar', () => ({
  Calendar: ({ onSelect }: { onSelect?: (value: Date | undefined) => void }) =>
    React.createElement('button', {
      type: 'button',
      'data-testid': 'calendar-day',
      onClick: () => onSelect?.(new Date(2026, 0, 15)),
    }),
}))

let TodoToolbar: Awaited<typeof import('./todo-toolbar')>['TodoToolbar']
let TodoDueDatePicker: Awaited<typeof import('./todo-due-date-picker')>['TodoDueDatePicker']

beforeAll(async () => {
  const toolbarModule = await import('./todo-toolbar')
  TodoToolbar = toolbarModule.TodoToolbar
  const pickerModule = await import('./todo-due-date-picker')
  TodoDueDatePicker = pickerModule.TodoDueDatePicker
})

const todoMessages = platformMessages.platform.colslandTodo
const label = (key: string): string =>
  key.split('.').reduce<unknown>(
    (node, part) => (node && typeof node === 'object' ? (node as Record<string, unknown>)[part] : undefined),
    todoMessages,
  ) as string

const members: TodoMember[] = [
  { id: 'user-1', name: 'Ada Lovelace' },
  { id: 'user-2', name: 'Grace Hopper' },
]
const projects = [
  { id: 'proj-1', name: 'Apollo' },
  { id: 'proj-2', name: 'Gemini' },
] as TodoProject[]
const managedTeams: TodoManagedTeam[] = [
  { id: 'team-1', name: 'Core' },
  { id: 'team-2', name: 'Platform' },
]

let renderer: ReactTestRenderer | undefined

afterEach(() => {
  if (renderer) act(() => renderer!.unmount())
  renderer = undefined
  mock.restore()
})

interface HarnessProps {
  initialFilters?: Partial<TodoFilters>
  initialPreferences?: Partial<TodoPreferences>
  initialQuery?: string
  canViewTeam?: boolean
  canViewSystem?: boolean
  hiddenStatusCount?: number
  onNewTask?: () => void
  onClearFilters?: () => void
  onRestoreHiddenStatuses?: () => void
}

function Harness({
  initialFilters,
  initialPreferences,
  initialQuery = '',
  canViewTeam = true,
  canViewSystem = true,
  hiddenStatusCount = 0,
  onNewTask,
  onClearFilters,
  onRestoreHiddenStatuses,
}: HarnessProps) {
  const [filters, setFilters] = React.useState<TodoFilters>({
    ...DEFAULT_TODO_FILTERS,
    ...initialFilters,
  })
  const [preferences, setPreferences] = React.useState<TodoPreferences>({
    ...defaultTodoPreferences(),
    ...initialPreferences,
  })
  const [query, setQuery] = React.useState(initialQuery)
  const activeFilterCount =
    filters.status.length +
    filters.priority.length +
    filters.projectId.length +
    (filters.due ? 1 : 0) +
    (filters.member ? 1 : 0)

  return (
    <NextIntlClientProvider locale="en" timeZone="UTC" messages={platformMessages}>
      <TodoToolbar
        filters={filters}
        onFiltersChange={patch => setFilters(previous => ({ ...previous, ...patch }))}
        onClearFilters={
          onClearFilters ??
          (() =>
            setFilters(previous => ({
              ...previous,
              status: [],
              priority: [],
              projectId: [],
              due: null,
            })))
        }
        query={query}
        onQueryChange={setQuery}
        members={members}
        projects={projects}
        canViewTeam={canViewTeam}
        canViewSystem={canViewSystem}
        managedTeams={managedTeams}
        preferences={preferences}
        onPreferencesChange={patch => setPreferences(previous => ({ ...previous, ...patch }))}
        activeFilterCount={activeFilterCount}
        hiddenStatusCount={hiddenStatusCount}
        onRestoreHiddenStatuses={onRestoreHiddenStatuses ?? (() => {})}
        onNewTask={onNewTask ?? (() => {})}
      />
    </NextIntlClientProvider>
  )
}

function mount(props: HarnessProps = {}) {
  act(() => {
    renderer = create(<Harness {...props} />)
  })
}

function selectRoot(triggerLabel: string): HTMLElement {
  const trigger = document.querySelector(`[aria-label="${triggerLabel}"]`)
  const root = trigger?.closest('[data-select-root]')
  expect(root).toBeTruthy()
  return root as HTMLElement
}

function choose(triggerLabel: string, value: string) {
  const item = selectRoot(triggerLabel).querySelector(`[data-select-item="${value}"]`) as HTMLElement
  expect(item).toBeTruthy()
  act(() => item.click())
}

function checkboxRow(labelText: string): HTMLElement {
  const labelElement = Array.from(document.querySelectorAll('label')).find(
    element => element.textContent?.trim() === labelText,
  )
  expect(labelElement).toBeTruthy()
  return labelElement as HTMLElement
}

function checkboxRowIn(scope: ParentNode, labelText: string): HTMLElement {
  const labelElement = Array.from(scope.querySelectorAll('label')).find(
    element => element.textContent?.trim() === labelText,
  )
  expect(labelElement).toBeTruthy()
  return labelElement as HTMLElement
}

function clickCheckboxRow(labelText: string) {
  const input = checkboxRow(labelText).querySelector('input') as HTMLInputElement
  expect(input).toBeTruthy()
  act(() => input.click())
}

describe('todo toolbar scope, team and member selectors', () => {
  test('switches between mine, team and system scopes', () => {
    mount()

    choose(label('scopeLabel'), 'team')
    expect(document.body.textContent).toContain('Core')
    expect(document.body.textContent).toContain(label('viewingTeamHint'))

    choose(label('teamLabel'), 'team-2')
    expect(document.body.textContent).toContain('Platform')

    choose(label('scopeLabel'), 'system')
    expect(document.body.textContent).toContain(label('viewingSystemHint'))

    choose(label('scopeLabel'), 'mine')
    expect(document.body.textContent).toContain(label('scopeMine'))
  })

  test('keeps the current scope when the same scope is selected again', () => {
    mount({ initialFilters: { scope: 'team', teamId: 'team-1' } })

    const before = document.body.innerHTML
    choose(label('scopeLabel'), 'team')
    expect(document.body.innerHTML).toBe(before)
  })

  test('filters by member and resets to all members', () => {
    mount({ initialFilters: { scope: 'team', teamId: 'team-1' } })

    choose(label('memberLabel'), 'user-2')
    expect(document.body.textContent).toContain(label('viewingMemberHint').replace('{name}', 'Grace Hopper'))
    expect(document.body.textContent).toContain('Grace Hopper')

    choose(label('memberLabel'), '__all__')
    expect(document.body.textContent).toContain(label('viewingTeamHint'))
  })

  test('labels the system member picker with all people', () => {
    mount({ initialFilters: { scope: 'system' } })
    const memberRoot = selectRoot(label('memberLabel'))
    expect(memberRoot.textContent).toContain(label('allPeople'))
    choose(label('memberLabel'), 'user-1')
    expect(document.body.textContent).toContain(label('viewingMemberHint').replace('{name}', 'Ada Lovelace'))
  })

  test('hides the scope picker when the user cannot switch scope', () => {
    mount({ canViewTeam: false, canViewSystem: false })
    expect(document.querySelector(`[aria-label="${label('scopeLabel')}"]`)).toBeNull()
    expect(document.body.textContent).toContain(label('scopeMine'))
    expect(document.body.textContent).not.toContain(label('viewingTeamHint'))
  })
})

describe('todo toolbar search and filters', () => {
  test('updates the query and clears it', () => {
    mount({ initialQuery: 'release' })
    const search = document.querySelector(`[aria-label="${label('searchPlaceholder')}"]`) as HTMLInputElement
    expect(search.value).toBe('release')

    act(() => {
      Object.getOwnPropertyDescriptor(
        window.HTMLInputElement.prototype,
        'value',
      )?.set?.call(search, 'apollo')
      search.dispatchEvent(new window.Event('input', { bubbles: true }))
    })
    expect((document.querySelector(`[aria-label="${label('searchPlaceholder')}"]`) as HTMLInputElement).value).toBe('apollo')

    const clear = document.querySelector(`[aria-label="${label('clearSearch')}"]`) as HTMLElement
    act(() => clear.click())
    expect((document.querySelector(`[aria-label="${label('searchPlaceholder')}"]`) as HTMLInputElement).value).toBe('')
  })

  test('toggles status, priority, project and due filters', () => {
    mount()

    clickCheckboxRow(label('status.todo'))
    expect((checkboxRow(label('status.todo')).querySelector('input') as HTMLInputElement).checked).toBe(true)

    clickCheckboxRow(label('priority.high'))
    expect((checkboxRow(label('priority.high')).querySelector('input') as HTMLInputElement).checked).toBe(true)

    clickCheckboxRow('Apollo')
    expect((checkboxRow('Apollo').querySelector('input') as HTMLInputElement).checked).toBe(true)

    const dueButton = Array.from(document.querySelectorAll('button')).find(
      button => button.textContent?.trim() === label('due.overdue'),
    ) as HTMLElement
    act(() => dueButton.click())
    expect(dueButton.querySelector('svg')).not.toBeNull()

    act(() => dueButton.click())
    expect(dueButton.querySelector('svg')).toBeNull()

    clickCheckboxRow(label('status.todo'))
    expect((checkboxRow(label('status.todo')).querySelector('input') as HTMLInputElement).checked).toBe(false)
  })

  test('clears all filters', () => {
    const cleared: string[] = []
    mount({
      initialFilters: { status: ['todo'], priority: ['high'], due: 'today' },
      onClearFilters: () => cleared.push('cleared'),
    })
    const button = Array.from(document.querySelectorAll('button')).find(
      element => element.textContent?.trim() === label('clearFilters'),
    ) as HTMLElement
    act(() => button.click())
    expect(cleared).toEqual(['cleared'])
  })
})

describe('todo toolbar view and display preferences', () => {
  test('switches the active view from the view group', () => {
    mount()
    for (const view of ['list', 'table', 'swimlane', 'board']) {
      const button = document.querySelector(`[aria-label="${label(`view.${view}`)}"]`) as HTMLElement
      act(() => button.click())
      expect(button.getAttribute('aria-pressed')).toBe('true')
    }
  })

  test('switches the view from the display popover', () => {
    mount()
    const displayContent = document.querySelectorAll('[data-slot="popover-content"]')[1] as HTMLElement
    const tableButton = Array.from(displayContent.querySelectorAll('button')).find(
      element => element.textContent?.trim() === label('view.table'),
    ) as HTMLElement
    act(() => tableButton.click())
    expect(document.body.textContent).toContain(label('tableFields'))
    expect(document.body.textContent).toContain(label('fieldUpdated'))
  })

  test('changes sort field and direction', () => {
    mount({ initialFilters: { sort: 'updated_at', direction: 'desc' } })

    const directionButton = Array.from(document.querySelectorAll('button')).find(
      element => element.textContent?.trim() === label('descending'),
    ) as HTMLElement
    act(() => directionButton.click())
    expect(document.body.textContent).toContain(label('ascending'))

    const sortLabels: Record<string, string> = {
      created_at: 'sortCreated',
      title: 'sortTitle',
      due_date: 'sortDue',
      priority: 'sortPriority',
      status: 'sortStatus',
      updated_at: 'sortUpdated',
    }
    for (const [sort, key] of Object.entries(sortLabels)) {
      choose(label('sortBy'), sort)
      const trigger = document.querySelector(`[aria-label="${label('sortBy')}"]`) as HTMLElement
      expect(trigger.textContent).toContain(label(key))
    }
  })

  test('changes the list grouping', () => {
    mount({ initialPreferences: { view: 'list', listGroup: 'none' } })
    for (const group of ['status', 'assignee', 'project', 'none']) {
      choose(label('groupBy'), group)
      const trigger = document.querySelector(`[aria-label="${label('groupBy')}"]`) as HTMLElement
      expect(trigger.textContent).toContain(label(`group.${group}`))
    }
  })

  test('changes the swimlane grouping', () => {
    mount({ initialPreferences: { view: 'swimlane', swimlaneGroup: 'auto' } })
    for (const group of ['assignee', 'project', 'auto']) {
      choose(label('swimlaneBy'), group)
      const trigger = document.querySelector(`[aria-label="${label('swimlaneBy')}"]`) as HTMLElement
      expect(trigger.textContent).toContain(
        group === 'auto' ? label('swimlaneAuto') : label(`swimlane.${group}`),
      )
    }
  })

  test('toggles visible columns and restores hidden ones', () => {
    const restored: string[] = []
    mount({ hiddenStatusCount: 3, onRestoreHiddenStatuses: () => restored.push('restore') })

    const displayContent = document.querySelectorAll('[data-slot="popover-content"]')[1] as HTMLElement
    const doneRow = checkboxRowIn(displayContent, label('status.done'))
    act(() => (doneRow.querySelector('input') as HTMLInputElement).click())
    expect((checkboxRowIn(displayContent, label('status.done')).querySelector('input') as HTMLInputElement).checked).toBe(false)

    const restoreButton = Array.from(document.querySelectorAll('button')).find(
      element => element.textContent?.trim() === label('restoreColumns'),
    ) as HTMLElement
    act(() => restoreButton.click())
    expect(restored).toEqual(['restore'])
    expect(document.body.textContent).toContain('3')
  })

  test('toggles card fields for card views and table fields for the table view', () => {
    mount({ initialPreferences: { view: 'board' } })
    clickCheckboxRow(label('fieldPriority'))
    expect((checkboxRow(label('fieldPriority')).querySelector('input') as HTMLInputElement).checked).toBe(false)

  })

  test('toggles table fields and subtask visibility', () => {
    mount({ initialPreferences: { view: 'table' } })
    clickCheckboxRow(label('fieldUpdated'))
    expect((checkboxRow(label('fieldUpdated')).querySelector('input') as HTMLInputElement).checked).toBe(false)

    const toggle = document.querySelector('[role="switch"]') as HTMLElement
    expect(toggle.getAttribute('aria-checked')).toBe('false')
    act(() => toggle.click())
    expect(toggle.getAttribute('aria-checked')).toBe('true')
  })

  test('opens the create dialog from the new task button', () => {
    const created: string[] = []
    mount({ onNewTask: () => created.push('new') })
    const button = document.querySelector('[data-testid="todo-new-task"]') as HTMLElement
    act(() => button.click())
    expect(created).toEqual(['new'])
  })
})

describe('todo due date picker', () => {
  test('selects and clears a due date', () => {
    const changes: string[] = []
    function PickerHarness() {
      const [value, setValue] = React.useState('')
      return (
        <NextIntlClientProvider locale="en" timeZone="UTC" messages={platformMessages}>
          <TodoDueDatePicker
            id="due"
            value={value}
            onChange={next => {
              changes.push(next)
              setValue(next)
            }}
          />
        </NextIntlClientProvider>
      )
    }
    act(() => {
      renderer = create(<PickerHarness />)
    })

    expect(document.body.textContent).toContain(label('due.none'))
    const day = document.querySelector('[data-testid="calendar-day"]') as HTMLElement
    act(() => day.click())
    expect(changes[0]).toBe('2026-01-15')

    const clear = Array.from(document.querySelectorAll('button')).find(
      element => element.textContent?.trim() === label('due.none'),
    ) as HTMLElement
    act(() => clear.click())
    expect(changes[1]).toBe('')
  })
})
