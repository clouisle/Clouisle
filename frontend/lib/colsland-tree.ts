import type {
  FileTree,
  FileTreeNode,
  ProjectAsset,
  ProjectDocumentSummary,
} from '@/lib/api'

export function flattenDocumentTree(
  tree: FileTree | null,
): ProjectDocumentSummary[] {
  if (!tree) return []
  const collect = (node: FileTreeNode): ProjectDocumentSummary[] => [
    ...node.documents,
    ...node.children.flatMap(collect),
  ]
  return [...tree.root.documents, ...tree.folders.flatMap(collect)]
}

export function findFolderPath(
  folders: FileTreeNode[],
  folderId: string | null,
  trail: FileTreeNode[] = [],
): FileTreeNode[] {
  if (!folderId) return trail
  for (const folder of folders) {
    if (folder.id === folderId) return [...trail, folder]
    const found = findFolderPath(folder.children, folderId, [...trail, folder])
    if (found.length) return found
  }
  return []
}

export function flattenAssets(tree: FileTree | null): ProjectAsset[] {
  if (!tree) return []
  const fromDocuments = (documents: ProjectDocumentSummary[]): ProjectAsset[] =>
    documents.flatMap(document => document.assets ?? [])
  const collect = (node: FileTreeNode): ProjectAsset[] => [
    ...node.assets,
    ...fromDocuments(node.documents),
    ...node.children.flatMap(collect),
  ]
  return [
    ...tree.root.assets,
    ...fromDocuments(tree.root.documents),
    ...tree.folders.flatMap(collect),
  ]
}

export function findProjectAsset(
  tree: FileTree | null,
  id: string,
): ProjectAsset | null {
  return (
    flattenAssets(tree).find(
      asset => asset.id === id || asset.asset_id === id,
    ) ?? null
  )
}

export interface FolderOption {
  id: string
  label: string
}

export function collectFolderOptions(
  folders: FileTreeNode[],
  trail: string[] = [],
): FolderOption[] {
  return folders.flatMap(folder => {
    const path = [...trail, folder.name]
    return [
      { id: folder.id, label: path.join(' / ') },
      ...collectFolderOptions(folder.children, path),
    ]
  })
}

export function findFolderNode(
  folders: FileTreeNode[],
  folderId: string | null,
): FileTreeNode | null {
  if (!folderId) return null
  for (const folder of folders) {
    if (folder.id === folderId) return folder
    const found = findFolderNode(folder.children, folderId)
    if (found) return found
  }
  return null
}
