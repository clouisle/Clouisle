import { afterEach, beforeEach, describe, expect, mock, spyOn, test } from 'bun:test'
import React from 'react'
import { NextIntlClientProvider } from '@/lib/i18n'

import { act, create } from '@/test-utils/rtl-renderer'
import type { ReactTestRenderer } from '../../../../test-utils/rtl-renderer'
import {
  colslandTodoApi,
  type Todo,
  type TodoMember,
  type TodoProject,
  type TodoStatus,
} from '@/lib/api'
import platformMessages from '@/i18n/en/platform.json'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

mock.module('@/components/ui/avatar', () => ({
  Avatar: ({ children }: { children?: React.ReactNode }) => React.createElement('span', null, children),
  AvatarImage: ({ src }: { src?: string }) => React.createElement('img', { src }),
  AvatarFallback: () => null,
}))

const selectHandlers = new Map<string, (value: string) => void>()

function passthrough(name: string) {
  return function Passthrough({
    children,
    ...props
  }: Record<string, unknown>) {
    delete props.render
    delete props.nativeButton
    return React.createElement('div', { ...props, 'data-mock': name }, children as React.ReactNode)
  }
}

function Button({ children, ...props }: Record<string, unknown>) {
  delete props.render
  delete props.nativeButton
  return React.createElement('button', props, children as React.ReactNode)
}

function Input(props: React.ComponentProps<'input'>) {
  return <input {...props} onInput={event => props.onChange?.(event as unknown as React.ChangeEvent<HTMLInputElement>)} />
}

function Select({
  value,
  onValueChange,
  disabled,
  children,
}: {
  value?: string
  onValueChange?: (value: string) => void
  disabled?: boolean
  children?: React.ReactNode
}) {
  if (typeof value === 'string' && onValueChange) {
    selectHandlers.set(value, onValueChange)
  }
  return React.createElement(
    'select',
    { value, disabled, onChange: () => {} },
    children,
  )
}

const SelectPart = passthrough('select-part')
const SelectItem = ({
  value,
  children,
}: {
  value?: string
  children?: React.ReactNode
}) => React.createElement('option', { value }, children)

mock.module('@/components/ui/sheet', () => ({
  Sheet: passthrough('sheet'),
  SheetContent: passthrough('sheet-content'),
  SheetDescription: passthrough('sheet-description'),
  SheetHeader: passthrough('sheet-header'),
  SheetTitle: passthrough('sheet-title'),
}))
mock.module('@/components/ui/button', () => ({ Button, buttonVariants: () => '' }))
mock.module('@/components/ui/input', () => ({ Input }))
mock.module('@/components/ui/label', () => ({ Label: passthrough('label') }))
mock.module('@/components/ui/select', () => ({
  Select,
  SelectTrigger: SelectPart,
  SelectValue: SelectPart,
  SelectContent: SelectPart,
  SelectItem,
}))

// Static import is impossible here: the UI primitives must be mocked before the
// component module (and its imports) are evaluated.
const { TodoCreateDialog } = await import('./todo-create-dialog')

const PROJECTS: TodoProject[] = [{ id: 'project-1', name: 'Launch' }]

let renderer: ReactTestRenderer | undefined
let setOpenState: ((open: boolean) => void) | undefined

function Harness({
  projects = PROJECTS,
  defaultStatus = 'todo',
}: {
  projects?: TodoProject[]
  defaultStatus?: TodoStatus
}) {
  const [open, setOpen] = React.useState(true)
  React.useEffect(() => { setOpenState = setOpen }, [])
  return (
    <NextIntlClientProvider locale="en" timeZone="UTC" messages={platformMessages}>
      <TodoCreateDialog
        open={open}
        defaultStatus={defaultStatus}
        projects={projects}
        onOpenChange={setOpen}
        onCreated={() => {}}
      />
    </NextIntlClientProvider>
  )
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

async function choose(value: string, next: string) {
  await act(async () => {
    selectHandlers.get(value)?.(next)
  })
  await settle()
}

async function typeTitle(value: string) {
  const input = document.querySelector<HTMLInputElement>('#todo-create-title')
  if (!input) throw new Error('title input missing')
  await act(async () => {
    input.value = value
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
}

async function submit() {
  await act(async () => {
    document
      .querySelector('form')
      ?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
  })
  await settle()
}

beforeEach(() => {
  selectHandlers.clear()
})

afterEach(() => {
  if (renderer) act(() => renderer!.unmount())
  renderer = undefined
  setOpenState = undefined
  mock.restore()
})

async function mount(props: {
  projects?: TodoProject[]
  defaultStatus?: TodoStatus
} = {}) {
  await act(async () => {
    renderer = create(<Harness {...props} />)
  })
  await settle()
}

describe('TodoCreateDialog assignee', () => {
  test('starts unassigned and loads candidates for the selected project', async () => {
    const getOptions = spyOn(
      colslandTodoApi,
      'getAssigneesForProject',
    ).mockImplementation(async (projectId: string | null) =>
      projectId === 'project-1'
        ? [{ id: 'user-2', name: 'Grace' }]
        : [{ id: 'user-1', name: 'Ada' }],
    )
    const createTodo = spyOn(colslandTodoApi, 'create').mockResolvedValue({
      id: 'todo-1',
    } as Todo)

    await mount()

    // Personal tasks can only be assigned back to their creator.
    expect(getOptions).toHaveBeenCalledWith(null, { silent: true })
    expect(document.querySelector('#todo-create-assignee')?.textContent).toContain('Unassigned')
    expect(document.querySelector('option[value="__unassigned__"]')).not.toBeNull()
    expect(document.querySelector('option[value="user-2"]')).toBeNull()

    // Choosing a project swaps the candidate list and keeps the default.
    await choose('__none__', 'project-1')
    expect(getOptions).toHaveBeenLastCalledWith('project-1', { silent: true })
    expect(document.querySelector('#todo-create-assignee')?.textContent).toContain('Unassigned')
    expect(document.querySelector('option[value="user-2"]')?.textContent).toBe(
      'Grace',
    )

    await choose('__unassigned__', 'user-2')
    expect(document.querySelector('#todo-create-assignee')?.textContent).toContain('Grace')

    await typeTitle('Draft')
    await submit()

    expect(createTodo).toHaveBeenCalledWith(
      expect.objectContaining({
        title: 'Draft',
        project_id: 'project-1',
        assignee_id: 'user-2',
      }),
    )
  })

  test('creates unassigned tasks by default', async () => {
    spyOn(colslandTodoApi, 'getAssigneesForProject').mockResolvedValue([
      { id: 'user-1', name: 'Ada' },
    ])
    const createTodo = spyOn(colslandTodoApi, 'create').mockResolvedValue({
      id: 'todo-1',
    } as Todo)

    await mount()
    await typeTitle('Personal draft')
    await submit()

    expect(createTodo).toHaveBeenCalledWith(
      expect.objectContaining({ project_id: null, assignee_id: null }),
    )
  })

  test('resets the assignee when the project changes and on reopen', async () => {
    const getOptions = spyOn(
      colslandTodoApi,
      'getAssigneesForProject',
    ).mockImplementation(async (projectId: string | null) =>
      projectId === 'project-1'
        ? [{ id: 'user-2', name: 'Grace' }]
        : [{ id: 'user-1', name: 'Ada' }],
    )

    await mount()
    await choose('__unassigned__', 'user-1')
    expect(document.querySelector('#todo-create-assignee')?.textContent).toContain('Ada')

    await choose('__none__', 'project-1')
    expect(document.querySelector('#todo-create-assignee')?.textContent).toContain('Unassigned')
    expect(document.querySelector('option[value="user-2"]')?.textContent).toBe(
      'Grace',
    )

    await act(async () => {
      setOpenState?.(false)
    })
    await act(async () => {
      setOpenState?.(true)
    })
    await settle()

    // Reopening clears the project and the assignment together.
    expect(document.querySelector('#todo-create-assignee')?.textContent).toContain('Unassigned')
    expect(getOptions.mock.calls.at(-1)?.[0]).toBeNull()
    expect(document.querySelector('option[value="user-2"]')).toBeNull()
    expect(document.querySelector('option[value="user-1"]')?.textContent).toBe(
      'Ada',
    )
  })

  test('ignores a stale candidate response after switching projects', async () => {
    const { promise: personal, resolve: resolvePersonal } =
      Promise.withResolvers<TodoMember[]>()
    spyOn(colslandTodoApi, 'getAssigneesForProject').mockImplementation(
      (projectId: string | null) =>
        projectId === 'project-1'
          ? Promise.resolve([{ id: 'user-2', name: 'Grace' }])
          : personal,
    )

    await mount()
    await choose('__none__', 'project-1')
    expect(document.querySelector('option[value="user-2"]')?.textContent).toBe(
      'Grace',
    )

    await act(async () => {
      resolvePersonal([{ id: 'user-9', name: 'Late' }])
    })
    await settle()

    expect(document.querySelector('option[value="user-9"]')).toBeNull()
    expect(document.querySelector('option[value="user-2"]')?.textContent).toBe(
      'Grace',
    )
    expect(document.querySelector('#todo-create-assignee')?.textContent).toContain('Unassigned')
  })

  test('offers a retry when candidates fail to load', async () => {
    const getOptions = spyOn(colslandTodoApi, 'getAssigneesForProject')
      .mockRejectedValueOnce(new Error('boom'))
      .mockResolvedValue([{ id: 'user-1', name: 'Ada' }])

    await mount()
    expect(document.body.textContent).toContain(
      'Assignee options could not be loaded.',
    )

    await act(async () => {
      Array.from(document.querySelectorAll('button'))
        .find(button => button.textContent?.trim() === 'Retry')
        ?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    await settle()

    expect(getOptions).toHaveBeenCalledTimes(2)
    expect(document.body.textContent).not.toContain(
      'Assignee options could not be loaded.',
    )
    expect(document.querySelector('option[value="user-1"]')?.textContent).toBe(
      'Ada',
    )
  })
})
