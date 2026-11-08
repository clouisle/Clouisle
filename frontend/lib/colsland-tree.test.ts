import { describe, expect, test } from 'bun:test'
import type { FileTree, FileTreeNode, ProjectDocumentSummary } from './api'
import { findFolderPath, flattenDocumentTree } from './colsland-tree'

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

describe('colsland file tree helpers', () => {
  test('flattens root and nested documents', () => {
    const tree: FileTree = {
      folders: [folder('design', [folder('assets', [], [document('nested', 'assets')])])],
      root: { assets: [], documents: [document('root', null)] },
      total_assets: 0,
      total_documents: 2,
    }

    expect(flattenDocumentTree(tree).map(item => item.id).sort()).toEqual([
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
})
