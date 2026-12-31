import { describe, expect, test } from 'bun:test'
import type { FileTree, FileTreeNode, ProjectDocumentSummary } from './api'
import {
  findFolderPath,
  findProjectAsset,
  flattenDocumentTree,
} from './colsland-tree'

function document(id: string, folderId: string | null): ProjectDocumentSummary {
  return {
    id,
    project_id: 'project-1',
    folder_id: folderId,
    title: id,
    revision: 0,
    created_by: null,
    updated_by: null,
    created_at: '2026-11-08T00:00:00Z',
    updated_at: '2026-11-08T00:00:00Z',
  }
}

function folder(
  id: string,
  children: FileTreeNode[] = [],
  documents: ProjectDocumentSummary[] = [],
): FileTreeNode {
  return {
    id,
    name: id,
    parent_id: null,
    asset_count: 0,
    document_count: documents.length,
    assets: [],
    documents,
    children,
  }
}

function asset(id: string, assetId: string) {
  return {
    id,
    asset_id: assetId,
    folder_id: null,
    url: `/api/v1/upload/files/projects/2026/11/${id}.png`,
    original_name: `${id}.png`,
    content_type: 'image/png',
    size: 1,
    added_by: null,
    created_at: '2026-11-08T00:00:00Z',
  }
}

describe('colsland file tree helpers', () => {
  test('resolves an asset by link id or underlying asset id', () => {
    const tree: FileTree = {
      folders: [folder('folder')],
      root: { assets: [asset('link-1', 'asset-1')], documents: [] },
      total_assets: 1,
      total_documents: 0,
    }

    expect(findProjectAsset(tree, 'link-1')?.id).toBe('link-1')
    expect(findProjectAsset(tree, 'asset-1')?.id).toBe('link-1')
    expect(findProjectAsset(tree, 'missing')).toBeNull()
  })

  test('flattens root and nested documents', () => {
    const tree: FileTree = {
      folders: [folder('design', [folder('assets', [], [document('nested', 'assets')])])],
      root: { assets: [], documents: [document('root', null)] },
      total_assets: 0,
      total_documents: 2,
    }

    expect(flattenDocumentTree(tree).map(item => item.id).sort((a, b) => a.localeCompare(b))).toEqual([
      'nested',
      'root',
    ])
  })

  test('returns the full folder path for a nested document', () => {
    const nested = folder('nested', [], [document('doc', 'nested')])
    const middle = folder('middle', [nested])
    const top = folder('top', [middle])

    expect(findFolderPath([top], 'nested').map(item => item.id)).toEqual([
      'top',
      'middle',
      'nested',
    ])
    expect(findFolderPath([top], null)).toEqual([])
  })

  test('resolves assets nested under root and folder documents', () => {
    const rootDoc = { ...document('doc-root', null), assets: [asset('root-link', 'root-asset')] }
    const nestedDoc = { ...document('doc-nested', 'design'), assets: [asset('nested-link', 'nested-asset')] }
    const tree: FileTree = {
      folders: [folder('design', [], [nestedDoc])],
      root: { assets: [], documents: [rootDoc] },
      total_assets: 2,
      total_documents: 2,
    }

    expect(findProjectAsset(tree, 'root-link')?.id).toBe('root-link')
    expect(findProjectAsset(tree, 'root-asset')?.id).toBe('root-link')
    expect(findProjectAsset(tree, 'nested-link')?.id).toBe('nested-link')
    expect(findProjectAsset(tree, 'nested-asset')?.id).toBe('nested-link')
  })
})
