import { expect, mock, test } from 'bun:test'

const jsx = (type: unknown, props: Record<string, unknown>) => ({ type, props })

function Header() {}
function ActivitiesClient() {}

mock.module('react/jsx-runtime', () => ({ jsx, jsxs: jsx, Fragment: Symbol.for('react.fragment') }))
mock.module('react/jsx-dev-runtime', () => ({
  jsxDEV: jsx,
  Fragment: Symbol.for('react.fragment'),
}))
mock.module('@/lib/i18n', () => ({ useTranslations: () => (key: string) => key }))
mock.module('@/lib/document-title', () => ({ useDocumentMetadata: () => {} }))
mock.module('@/components/layout/header', () => ({ Header }))
mock.module('./_components/activities-client', () => ({ ActivitiesClient }))

// Dynamic import: mock.module() registrations above must take effect first.
const { default: ActivitiesPage } = await import('./page')

test('renders the activities client inside the guarded dashboard layout', () => {
  const tree = ActivitiesPage() as { type: { name?: string }; props: Record<string, unknown> }
  const layout = tree.props.children as { props: Record<string, unknown> }
  const [header, content] = layout.props.children as Array<{ props: Record<string, unknown> }>

  expect(tree.type.name).toBe('RoutePermissionGuard')
  expect(layout.props.className).toBe('flex h-full flex-col')
  expect((header.type as { name?: string }).name).toBe('Header')
  expect(content.props.className).toBe('flex flex-1 flex-col gap-4 overflow-auto p-4')
  expect(((content.props.children as { type: { name?: string } }).type as { name?: string }).name).toBe(
    'ActivitiesClient',
  )
})
