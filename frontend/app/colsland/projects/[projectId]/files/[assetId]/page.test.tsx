import { afterEach, describe, expect, mock, test } from 'bun:test'
import React from 'react'
import { act, create } from '@/test-utils/rtl-renderer'
import type { ReactTestRenderer } from '../../../../../../test-utils/rtl-renderer'
import type { ProjectAsset } from '@/lib/api'
import type { FileTree } from '../../../../../../lib/api'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

let params: Record<string, string | string[]> = {}
let workspace: { fileTree: FileTree | null; loading: boolean }

mock.module('@/lib/navigation', () => ({ useParams: () => params }))
mock.module('@/lib/i18n', () => ({
  useTranslations: () => (key: string) => `label:${key}`,
}))
mock.module('@/app/colsland/_components/workspace-context', () => ({
  useWorkspace: () => workspace,
}))
mock.module('@/app/colsland/_components/asset-preview-panel', () => ({
  AssetPreviewPanel: ({ asset }: { asset: ProjectAsset }) =>
    React.createElement('div', { 'data-testid': 'asset-preview' }, `asset:${asset.original_name}`),
}))

// Static import cannot work: Bun's mock.module registrations above must run first.
const { default: ProjectFilePage } = await import('./page')

function asset(id: string, assetId: string, name: string): ProjectAsset {
  return {
    id,
    asset_id: assetId,
    folder_id: null,
    url: `/api/assets/${assetId}`,
    original_name: name,
    content_type: 'application/pdf',
    size: 2048,
    added_by: null,
    created_at: '2026-01-01T00:00:00Z',
  }
}

function tree(overrides: Partial<FileTree> = {}): FileTree {
  return {
    folders: [],
    root: { assets: [asset('asset-1', 'shared-asset', 'root.pdf')], documents: [] },
    total_assets: 1,
    total_documents: 0,
    ...overrides,
  }
}

let renderer: ReactTestRenderer | undefined

function renderPage() {
  act(() => {
    renderer = create(React.createElement(ProjectFilePage))
  })
}

afterEach(() => {
  if (renderer) act(() => renderer!.unmount())
  renderer = undefined
  params = {}
  workspace = { fileTree: tree(), loading: false }
})

describe('ProjectFilePage', () => {
  test('shows a skeleton while the workspace loads', () => {
    params = { assetId: 'asset-1' }
    workspace = { fileTree: null, loading: true }
    renderPage()

    expect(document.querySelector('.animate-pulse')).not.toBeNull()
    expect(document.querySelector('[data-testid="asset-preview"]')).toBeNull()
  })

  test('reports unavailable files when the asset is missing', () => {
    params = { assetId: 'missing' }
    workspace = { fileTree: tree(), loading: false }
    renderPage()

    expect(document.body.textContent).toContain('label:fileUnavailable')
    expect(document.querySelector('[data-testid="asset-preview"]')).toBeNull()
  })

  test('finds a root asset by its record id', () => {
    params = { assetId: 'asset-1' }
    workspace = { fileTree: tree(), loading: false }
    renderPage()

    expect(document.querySelector('[data-testid="asset-preview"]')?.textContent).toBe('asset:root.pdf')
  })

  test('finds a nested asset by its shared asset id', () => {
    params = { assetId: 'shared-asset' }
    workspace = {
      fileTree: tree({
        root: { assets: [], documents: [] },
        folders: [{
          id: 'folder-1',
          name: 'Folder',
          parent_id: null,
          asset_count: 1,
          document_count: 0,
          documents: [],
          children: [],
          assets: [asset('asset-2', 'shared-asset', 'nested.pdf')],
        }],
      }),
      loading: false,
    }
    renderPage()

    expect(document.querySelector('[data-testid="asset-preview"]')?.textContent).toBe('asset:nested.pdf')
  })

  test('falls back to an empty lookup id for non-string route params', () => {
    params = { assetId: ['x'] }
    workspace = { fileTree: tree(), loading: false }
    renderPage()

    expect(document.body.textContent).toContain('label:fileUnavailable')
  })
})
