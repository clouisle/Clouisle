import { expect, mock, test } from 'bun:test'

const jsx = (type: unknown, props: Record<string, unknown>) => ({ type, props })

mock.module('react/jsx-runtime', () => ({ jsx, jsxs: jsx, Fragment: Symbol.for('react.fragment') }))
mock.module('react/jsx-dev-runtime', () => ({
  jsxDEV: jsx,
  Fragment: Symbol.for('react.fragment'),
}))
mock.module('@/lib/i18n', () => ({ useTranslations: () => (key: string) => key }))
mock.module('@/lib/document-title', () => ({ useDocumentMetadata: () => {} }))
mock.module('@/components/auth/permission-guard', () => ({
  RoutePermissionGuard: function RoutePermissionGuard() {},
}))
mock.module('@/components/layout/header', () => ({ Header: function Header() {} }))
mock.module('./_components/delivery-log-client', () => ({
  DeliveryLogClient: function DeliveryLogClient() {},
}))

// Dynamic import: mock.module() registrations above must take effect first.
const { default: DeliveriesPage } = await import('./page')

test('renders the delivery log inside the permission-protected dashboard layout', () => {
  const tree = DeliveriesPage() as { props: Record<string, unknown> }
  const page = tree.props.children as { props: Record<string, unknown> }
  const [header, content] = page.props.children as Array<{ props: Record<string, unknown> }>

  expect((tree.type as { name?: string }).name).toBe('RoutePermissionGuard')
  expect(page.props.className).toBe('flex h-full flex-col')
  expect((header.type as { name?: string }).name).toBe('Header')
  expect(content.props.className).toBe('flex flex-1 flex-col gap-4 overflow-auto p-4')
  expect(((content.props.children as { type: { name?: string } }).type as { name?: string }).name).toBe(
    'DeliveryLogClient',
  )
})
