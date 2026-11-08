import type { FileTree, FileTreeNode, ProjectDocumentSummary } from '@/lib/api'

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
