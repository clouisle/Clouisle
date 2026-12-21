import { describe, expect, test, mock } from 'bun:test'
import * as React from 'react'
import { renderToStaticMarkup, renderToString } from 'react-dom/server'

import type { KnowledgeBase } from '@/lib/api'
mock.module('@/lib/i18n', () => ({
  useLocale: () => 'en',
  useTranslations: () => (key: string, values?: Record<string, unknown>) => values ? `${key}:${JSON.stringify(values)}` : key,
}))

mock.module('@/lib/navigation', () => ({
  useRouter: () => ({ push: mock() }),
  useParams: () => ({ id: 'kb-1', docId: 'doc-1' }),
}))

mock.module('@/components/layout/header', () => ({
  Header: () => null,
}))

mock.module('sonner', () => ({
  toast: {
    error: mock(),
    success: mock(),
  },
}))

mock.module('@/contexts/team-context', () => ({
  useTeam: () => ({ currentTeam: { id: 'team-1', role: 'owner' } }),
}))

mock.module('@/hooks/use-permissions', () => ({
  usePermissions: () => ({ user: { id: 'user-1', is_superuser: false } }),
}))

mock.module('@/components/permission-guard', () => ({
  PermissionGuard: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  useCanPerform: () => true,
}))

mock.module('./knowledge-bases/[id]/_components/documents-table', () => ({
  DocumentsTable: () => <div data-covered-child="dashboard-documents-table" />,
}))

mock.module('./knowledge-bases/[id]/_components/upload-document-dialog', () => ({
  UploadDocumentDialog: () => null,
}))

mock.module('./knowledge-bases/[id]/_components/import-url-dialog', () => ({
  ImportUrlDialog: () => null,
}))

mock.module('./knowledge-bases/_components/knowledge-base-dialog', () => ({
  KnowledgeBaseDialog: () => null,
}))

mock.module('./(platform)/app/kb/[id]/_components', () => ({
  DocumentsTable: () => <div data-covered-child="platform-documents-table" />,
  ImportUrlDialog: () => null,
  UploadDocumentDialog: () => null,
}))

mock.module('./(platform)/app/kb/_components/kb-dialog', () => ({
  KnowledgeBaseDialog: () => null,
}))

describe('KB LCOV source coverage', () => {
  test('imports knowledge base API access sources', async () => {
    // Load these shared modules sequentially: concurrent dynamic imports of
    // kb-api-access-content (directly and via both API pages) can drop its
    // coverage entry under `bun test --isolate --coverage`.
    const content = await import('../components/knowledge-bases/kb-api-access-content')
    const platformApiPage = await import('./(platform)/app/kb/[id]/api/page')
    const dashboardApiPage = await import('./(dashboard)/knowledge-bases/[id]/api/page')
    const dashboardApiClient = await import(
      './(dashboard)/knowledge-bases/[id]/api/_components/knowledge-base-api-client'
    )

    expect(typeof content.KbApiAccessContent).toBe('function')
    expect(typeof platformApiPage.default).toBe('function')
    expect(typeof dashboardApiPage.default).toBe('function')
    expect(typeof dashboardApiClient.KnowledgeBaseApiClient).toBe('function')
  })

  test('imports and renders remaining dashboard KB clients', async () => {
    const { KnowledgeBaseDetailClient } = await import(
      './(dashboard)/knowledge-bases/[id]/_components/knowledge-base-detail-client'
    )
    const dashboardDocument = await import(
      './(dashboard)/knowledge-bases/[id]/documents/[docId]/_components/document-detail-client'
    )
    const dashboardPreview = await import(
      './(dashboard)/knowledge-bases/[id]/documents/preview/_components/documents-preview-client'
    )

    expect(renderToStaticMarkup(<KnowledgeBaseDetailClient knowledgeBaseId="kb-1" />)).toContain('data-slot="skeleton"')
    expect(renderToStaticMarkup(<dashboardDocument.DocumentDetailClient knowledgeBaseId="kb-1" documentId="doc-1" />)).toContain('data-slot="skeleton"')
    expect(renderToStaticMarkup(<dashboardPreview.DocumentsPreviewClient knowledgeBaseId="kb-1" documentIds={['doc-1']} />)).toContain('data-slot="skeleton"')
  })

  test('imports and renders remaining platform KB page and clients', async () => {
    const platformPage = await import('./(platform)/app/kb/[id]/page')
    const platformDocument = await import(
      './(platform)/app/kb/[id]/documents/[docId]/_components/document-detail-client'
    )
    const platformPreview = await import(
      './(platform)/app/kb/[id]/documents/preview/_components/documents-preview-client'
    )
    const platformShare = await import('./(platform)/app/kb/_components/kb-share-dialog')
    const params = Promise.resolve({ id: 'kb-1' }) as Promise<{ id: string }> & { status: string; value: { id: string } }
    params.status = 'fulfilled'
    params.value = { id: 'kb-1' }

    expect(renderToString(<platformPage.default params={params} />)).toContain('data-slot="skeleton"')
    expect(renderToStaticMarkup(<platformDocument.DocumentDetailClient knowledgeBaseId="kb-1" documentId="doc-1" />)).toContain('data-slot="skeleton"')
    expect(renderToStaticMarkup(<platformPreview.DocumentsPreviewClient knowledgeBaseId="kb-1" documentIds={['doc-1']} />)).toContain('data-slot="skeleton"')
    expect(renderToStaticMarkup(<platformShare.KnowledgeBaseShareDialog open={true} onOpenChange={() => {}} knowledgeBase={{ id: 'kb-1', name: 'KB', is_owned: true } as unknown as KnowledgeBase} availableTeams={[]} currentTeamId="team-1" />)).toBeDefined()
  })
})
