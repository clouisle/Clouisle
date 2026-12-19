import { beforeEach, describe, expect, mock, test } from 'bun:test'

type Tree = { type: unknown; props: Record<string, unknown> }
type StateSetter<T> = (value: T | ((current: T) => T)) => void

const jsx = (type: unknown, props: Record<string, unknown>): Tree => ({ type, props })
const ui = (props: Record<string, unknown>) => props.children
const Button = ui
const PermissionGuard = ui
const TeamDialog = (props: Record<string, unknown>) => props.children
const TeamDetailDialog = (props: Record<string, unknown>) => props.children
const AlertDialogAction = (props: Record<string, unknown>) => jsx('alert-dialog-action', props)
let permissions = ['admin:team:create', 'admin:team:update', 'admin:team:delete']
let states: unknown[] = []
let stateIndex = 0
let effects: Array<() => void | Promise<void>> = []
let getTeams: () => Promise<{ items: Array<Record<string, unknown>>; total: number }>
let searchQuery = ''
const setSearchQuery = mock((value: string) => { searchQuery = value })
const deleteTeam = mock(async () => {})
const toastSuccess = mock()

mock.module('react/jsx-runtime', () => ({ jsx, jsxs: jsx, Fragment: Symbol.for('react.fragment') }))
mock.module('react/jsx-dev-runtime', () => ({ jsxDEV: jsx, Fragment: Symbol.for('react.fragment') }))
mock.module('react', () => ({
  useState<T>(initial: T): [T, StateSetter<T>] {
    const index = stateIndex++
    if (states[index] === undefined) states[index] = initial
    return [states[index] as T, (value) => {
      states[index] = typeof value === 'function'
        ? (value as (current: T) => T)(states[index] as T)
        : value
    }]
  },
  useEffect: (effect: () => void | Promise<void>) => effects.push(effect),
  useCallback: <T,>(callback: T) => callback,
  useMemo: <T,>(factory: () => T) => factory(),
}))
mock.module('@/lib/i18n', () => ({
  useLocale: () => 'en',
  useTranslations: () => (key: string, values?: Record<string, unknown>) =>
    values ? `${key}:${JSON.stringify(values)}` : key,
}))
mock.module('lucide-react', () => Object.fromEntries([
  'Plus', 'Search', 'MoreHorizontal', 'Pencil', 'Trash2', 'UsersRound', 'X',
  'Crown', 'ChevronLeft', 'ChevronRight', 'ChevronsLeft', 'ChevronsRight', 'Calendar',
].map((name) => [name, ui])))
mock.module('sonner', () => ({ toast: { success: toastSuccess } }))
mock.module('@/lib/utils', () => ({ formatDateTime: () => 'formatted-date', cn: (...values: unknown[]) => values.filter(Boolean).join(' ') }))
mock.module('@/lib/api/admin', () => ({
  teamsApi: { getTeams: (...args: unknown[]) => getTeams(...args), deleteTeam },
}))
mock.module('@/hooks/use-url-search-state', () => ({ useUrlSearchState: () => [searchQuery, setSearchQuery] }))
mock.module('@/hooks/use-debounce', () => ({ useDebounce: (value: string) => value }))
mock.module('@/components/permission-guard', () => ({
  PermissionGuard,
  useCanPerform: () => ({ canPerform: (permission: string) => permissions.includes(permission) }),
}))
mock.module('./team-dialog', () => ({ TeamDialog }))
mock.module('./team-detail-dialog', () => ({ TeamDetailDialog }))

mock.module('@/components/ui/button', () => ({ Button }))
mock.module('@/components/ui/input', () => ({ Input: ui }))
mock.module('@/components/ui/badge', () => ({ Badge: ui }))
mock.module('@/components/ui/checkbox', () => ({ Checkbox: ui }))
mock.module('@/components/ui/avatar', () => ({ Avatar: ui, AvatarFallback: ui, AvatarImage: ui }))
mock.module('@/components/ui/select', () => ({
  Select: ui, SelectContent: ui, SelectItem: ui, SelectTrigger: ui, SelectValue: ui,
}))
mock.module('@/components/ui/dropdown-menu', () => ({
  DropdownMenu: ui, DropdownMenuContent: ui, DropdownMenuItem: ui,
  DropdownMenuSeparator: ui, DropdownMenuTrigger: ui,
}))
mock.module('@/components/ui/tooltip', () => ({ Tooltip: ui, TooltipContent: ui, TooltipTrigger: ui }))
const AlertDialog = ({ open, children }: { open?: boolean; children?: unknown }) =>
  jsx('alert-dialog', { open, children })
mock.module('@/components/ui/alert-dialog', () => ({
  AlertDialog, AlertDialogAction, AlertDialogCancel: ui, AlertDialogContent: ui,
  AlertDialogDescription: ui, AlertDialogFooter: ui, AlertDialogHeader: ui, AlertDialogTitle: ui,
}))

const { TeamsClient } = await import('./teams-client')

function render() {
  stateIndex = 0
  effects = []
  return TeamsClient() as Tree
}

function textContent(node: unknown): string {
  if (typeof node === 'string' || typeof node === 'number') return String(node)
  if (!node || typeof node !== 'object') return ''
  const { props } = node as Tree
  return [props.children].flat().map(textContent).join('')
}

function find(node: unknown, predicate: (element: Tree) => boolean): Tree | undefined {
  if (!node || typeof node !== 'object') return undefined
  const element = node as Tree
  if (predicate(element)) return element
  for (const child of [element.props?.children].flat()) {
    const found = find(child, predicate)
    if (found) return found
  }
}

function clickTooltipButton(node: unknown, className: string) {
  const trigger = find(node, (element) =>
    typeof element.props.onClick === 'function'
    && String((element.props.render as Tree | undefined)?.props?.className).includes(className)
  )
  ;(trigger?.props.onClick as (() => void) | undefined)?.()
}

function openDialogAction(node: unknown): Tree | undefined {
  const dialog = find(node, (element) => element.type === AlertDialog && element.props.open === true)
  return dialog ? find(dialog, (element) => element.type === AlertDialogAction) : undefined
}

function findAll(node: unknown, predicate: (element: Tree) => boolean): Tree[] {
  if (!node || typeof node !== 'object') return []
  const element = node as Tree
  return [
    ...(predicate(element) ? [element] : []),
    ...[element.props?.children].flat().flatMap((child) => findAll(child, predicate)),
  ]
}

const team = {
  id: 'team-1', name: 'Platform', description: 'Builds the platform', avatar_url: null,
  is_default: false, owner: { username: 'alex' }, created_at: '2026-01-01', updated_at: '2026-01-01',
}

beforeEach(() => {
  states = []
  searchQuery = ''
  setSearchQuery.mockClear()
  deleteTeam.mockReset()
  deleteTeam.mockImplementation(async () => {})
  toastSuccess.mockClear()
  permissions = ['admin:team:create', 'admin:team:update', 'admin:team:delete']
  getTeams = () => Promise.resolve({ items: [], total: 0 })
})

describe('TeamsClient', () => {
  test('shows loading placeholders, then renders the fetched team list', async () => {
    getTeams = mock(() => Promise.resolve({ items: [team], total: 1 }))

    const loading = render()
    expect(find(loading, (element) => (element.type as { name?: string })?.name === 'Skeleton' || element.props['data-slot'] === 'skeleton')).toBeDefined()

    await effects.at(-1)?.()
    const loaded = render()

    expect(getTeams).toHaveBeenCalledWith(1, 12, undefined)
    expect(textContent(loaded)).toContain('Platform')
    expect(textContent(loaded)).toContain('Builds the platform')
    expect(textContent(loaded)).toContain('formatted-date')
  })

  test('ends loading with the empty state when listing teams fails', async () => {
    getTeams = mock(() => Promise.reject(new Error('network failure')))

    render()
    await effects.at(-1)?.()
    const failed = render()

    expect(textContent(failed)).toContain('noTeams')
    expect(find(failed, (element) => String(element.props.className).includes('animate-pulse'))).toBeUndefined()
  })
  test('closes the delete dialog and clears the selected team when deletion fails', async () => {
    getTeams = mock(() => Promise.resolve({ items: [team], total: 1 }))
    deleteTeam.mockImplementation(() => Promise.reject(new Error('delete failed')))
    render()
    await effects.at(-1)?.()
    let tree = render()
    const deleteAction = find(tree, (element) => element.props.variant === 'destructive' && textContent(element).includes('delete') && typeof element.props.onClick === 'function')
    ;(deleteAction?.props.onClick as (event: { stopPropagation: () => void }) => void)({ stopPropagation: mock() })

    tree = render()
    expect(textContent(tree)).toContain('deleteTeamConfirm:{"name":"Platform"}')
    const confirm = openDialogAction(tree)
    await (confirm?.props.onClick as (event: { stopPropagation: () => void }) => Promise<void>)({ stopPropagation: mock() })

    tree = render()
    expect(deleteTeam).toHaveBeenCalledWith('team-1')
    expect(toastSuccess).not.toHaveBeenCalled()
    expect(find(tree, (element) => element.type === TeamDetailDialog)?.props.team).toBeUndefined()
    expect(findAll(tree, (element) => element.props.onOpenChange && element.props.open === true)).toHaveLength(0)
  })
  test('submits the debounced search term to the team listing API', async () => {
    getTeams = mock(() => Promise.resolve({ items: [], total: 0 }))
    searchQuery = 'platform'

    render()
    await effects.at(-1)?.()
    render()

    expect(getTeams).toHaveBeenCalledWith(1, 12, 'platform')
    expect(textContent(render())).toContain('noTeams')
  })



  test('opens the create dialog from the guarded action', () => {
    const initial = render()
    const create = find(initial, (element) =>
      element.type === Button
      && typeof element.props.onClick === 'function'
      && textContent(element).includes('createTeam')
    )

    ;(create?.props.onClick as () => void)()
    const opened = render()

    expect(find(opened, (element) => element.type === TeamDialog)?.props.open).toBe(true)
  })

  test('filters, pages, opens detail, and clears a selected team', async () => {
    getTeams = mock(() => Promise.resolve({ items: [team], total: 25 }))
    render()
    await effects.at(-1)?.()
    let loaded = render()

    const search = find(loaded, (element) => element.props.placeholder === 'filterTeams')
    ;(search?.props.onChange as (event: { target: { value: string } }) => void)({ target: { value: 'plat' } })
    expect(setSearchQuery).toHaveBeenCalledWith('plat')

    searchQuery = 'plat'
    loaded = render()
    ;(find(loaded, (element) => textContent(element).includes('reset') && typeof element.props.onClick === 'function')?.props.onClick as () => void)()
    expect(setSearchQuery).toHaveBeenLastCalledWith('')

    searchQuery = 'plat'
    ;(find(render(), (element) => element.props.onValueChange)?.props.onValueChange as (value: string) => void)('24')
    render()
    await effects.at(-1)?.()
    expect(getTeams).toHaveBeenLastCalledWith(1, 24, 'plat')

    ;(find(loaded, (element) => String(element.props.className).includes('cursor-pointer'))?.props.onClick as () => void)()
    expect(find(render(), (element) => element.type === TeamDetailDialog)?.props.open).toBe(true)

    const selectWrapper = find(loaded, (element) => typeof element.props.onClick === 'function' && String(element.props.className).includes('absolute top-4 left-4'))
    ;(selectWrapper?.props.onClick as (event: { stopPropagation: () => void }) => void)({ stopPropagation: mock() })
    expect(textContent(render())).toContain('1 teamsSelected')

  })

  test('opens the edit dialog with the selected team', async () => {
    getTeams = mock(() => Promise.resolve({ items: [team], total: 1 }))
    render()
    await effects.at(-1)?.()
    const loaded = render()
    const editAction = find(loaded, (element) => textContent(element) === 'edit' && typeof element.props.onClick === 'function')
    ;(editAction?.props.onClick as (event: { stopPropagation: () => void }) => void)({ stopPropagation: mock() })

    const opened = render()
    const dialog = find(opened, (element) => element.type === TeamDialog)
    expect(dialog?.props.open).toBe(true)
    expect(dialog?.props.team).toEqual(team)
  })

  test('closes bulk-delete confirmation without success when a deletion fails', async () => {
    getTeams = mock(() => Promise.resolve({ items: [team], total: 1 }))
    deleteTeam.mockImplementation(() => Promise.reject(new Error('delete failed')))
    render()
    await effects.at(-1)?.()
    const selectAll = find(render(), (element) => typeof element.props.onCheckedChange === 'function')
    ;(selectAll?.props.onCheckedChange as () => void)()
    const selected = render()
    clickTooltipButton(selected, 'text-destructive')

    const confirmation = render()
    const confirm = openDialogAction(confirmation)
    await (confirm?.props.onClick as (event: { stopPropagation: () => void }) => Promise<void>)({ stopPropagation: mock() })

    const afterFailure = render()
    expect(deleteTeam).toHaveBeenCalledWith('team-1')
    expect(toastSuccess).not.toHaveBeenCalled()
    expect(textContent(afterFailure)).toContain('1 teamsSelected')
    expect(findAll(afterFailure, (element) => element.props.onOpenChange && element.props.open === true)).toHaveLength(0)
  })

  test('deletes a team after confirming and refreshes after dialog success', async () => {
    getTeams = mock(() => Promise.resolve({ items: [team], total: 1 }))
    render()
    await effects.at(-1)?.()
    const loaded = render()
    const deleteAction = find(loaded, (element) => element.props.variant === 'destructive' && textContent(element).includes('delete') && typeof element.props.onClick === 'function')
    ;(deleteAction?.props.onClick as (event: { stopPropagation: () => void }) => void)({ stopPropagation: mock() })

    const confirmation = render()
    expect(textContent(confirmation)).toContain('deleteTeamConfirm:{"name":"Platform"}')
    const confirm = openDialogAction(confirmation)
    await (confirm?.props.onClick as (event: { stopPropagation: () => void }) => Promise<void>)({ stopPropagation: mock() })
    expect(deleteTeam).toHaveBeenCalledWith('team-1')
    expect(toastSuccess).toHaveBeenCalledWith('teamDeleted')

    ;(find(render(), (element) => element.type === TeamDialog)?.props.onSuccess as () => void)()
    expect(getTeams).toHaveBeenCalled()
  })

  test('bulk deletes selected teams after confirming', async () => {
    getTeams = mock(() => Promise.resolve({ items: [team, { ...team, id: 'team-2', name: 'Ops' }], total: 2 }))
    render()
    await effects.at(-1)?.()
    const selectAll = find(render(), (element) => typeof element.props.onCheckedChange === 'function')
    ;(selectAll?.props.onCheckedChange as () => void)()
    const selected = render()
    clickTooltipButton(selected, 'text-destructive')

    const confirmation = render()
    expect(textContent(confirmation)).toContain('confirmBulkDelete:{"count":2}')
    const confirm = openDialogAction(confirmation)
    await (confirm?.props.onClick as (event: { stopPropagation: () => void }) => Promise<void>)({ stopPropagation: mock() })
    expect(deleteTeam).toHaveBeenCalledWith('team-1')
    expect(deleteTeam).toHaveBeenCalledWith('team-2')
    expect(toastSuccess).toHaveBeenCalledWith('bulkDeleted:{"count":2}')
  })
  test('advances pages and disables forward navigation on the last page', async () => {
    getTeams = mock(() => Promise.resolve({ items: [team], total: 25 }))
    render()
    await effects.at(-1)?.()
    const firstPage = render()
    const pageButtons = findAll(firstPage, (element) => element.type === Button && element.props.size === 'icon')

    expect(textContent(firstPage)).toContain('pageInfo:{"page":1,"total":3}')
    expect(pageButtons[0].props.disabled).toBe(true)
    expect(pageButtons[1].props.disabled).toBe(true)
    ;(pageButtons[2].props.onClick as () => void)()
    render()
    await effects.at(-1)?.()
    const secondPage = render()

    expect(getTeams).toHaveBeenLastCalledWith(2, 12, undefined)
    expect(textContent(secondPage)).toContain('pageInfo:{"page":2,"total":3}')
    const lastPageButtons = findAll(secondPage, (element) => element.type === Button && element.props.size === 'icon')
    ;(lastPageButtons[3].props.onClick as () => void)()
    render()
    await effects.at(-1)?.()
    expect(getTeams).toHaveBeenLastCalledWith(3, 12, undefined)
    expect(findAll(render(), (element) => element.type === Button && element.props.size === 'icon')[2].props.disabled).toBe(true)
  })

  test('hides team action menus when update and delete permissions are absent', async () => {
    permissions = []
    getTeams = mock(() => Promise.resolve({ items: [team], total: 1 }))
    render()
    await effects.at(-1)?.()

    const loaded = render()
    expect(textContent(loaded)).toContain('Platform')
    expect(find(loaded, (element) => String(element.props.className).includes('absolute top-4 right-4'))).toBeUndefined()
  })
  test('select all excludes the protected default team', async () => {
    getTeams = mock(() => Promise.resolve({
      items: [team, { ...team, id: 'team-default', name: 'Default', is_default: true }],
      total: 2,
    }))
    render()
    await effects.at(-1)?.()
    const loaded = render()

    const selectAll = find(loaded, (element) => typeof element.props.onCheckedChange === 'function')
    ;(selectAll?.props.onCheckedChange as () => void)()

    const selected = render()
    expect(textContent(selected)).toContain('1 teamsSelected')
    expect(findAll(selected, (element) => String(element.props.className).includes('absolute top-4 left-4'))).toHaveLength(1)
    expect(textContent(selected)).toContain('defaultTeam')
  })
})
