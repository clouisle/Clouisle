export interface RecentColslandDocument {
  projectId: string
  projectName: string
  documentId: string
  title: string
  updatedAt: string
}

const STORAGE_KEY = 'colsland-recent-documents'
const MAX_RECENT = 8

export function readRecentColslandDocuments(): RecentColslandDocument[] {
  if (typeof window === 'undefined') return []
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY)
    if (!raw) return []
    const parsed = JSON.parse(raw)
    return Array.isArray(parsed) ? (parsed as RecentColslandDocument[]) : []
  } catch {
    return []
  }
}

export function rememberColslandDocument(
  entry: Omit<RecentColslandDocument, 'updatedAt'>,
): void {
  if (typeof window === 'undefined') return
  const current = readRecentColslandDocuments().filter(
    item => item.documentId !== entry.documentId,
  )
  const next = [{ ...entry, updatedAt: new Date().toISOString() }, ...current].slice(
    0,
    MAX_RECENT,
  )
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(next))
  } catch {
    // Storage may be unavailable (private mode); recents are non-essential.
  }
}
