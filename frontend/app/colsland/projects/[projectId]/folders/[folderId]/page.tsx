'use client'

import * as React from 'react'
import { useParams, useRouter } from '@/lib/navigation'
import { useTranslations } from '@/lib/i18n'
import { File as FileIcon, FileText, Folder } from 'lucide-react'
import { useWorkspace } from '@/app/colsland/_components/workspace-context'
import { Skeleton } from '@/components/ui/skeleton'
import { findFolderNode, findFolderPath } from '@/lib/colsland-tree'

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

export default function ProjectFolderPage() {
  const t = useTranslations('platform.colslandWorkspace')
  const router = useRouter()
  const params = useParams()
  const folderId = typeof params?.folderId === 'string' ? params.folderId : ''
  const { projectId, project, fileTree, loading } = useWorkspace()

  const folders = fileTree?.folders ?? []
  const folder = findFolderNode(folders, folderId)
  const path = findFolderPath(folders, folderId)

  if (loading) {
    return <Skeleton className="h-40 rounded-xl" />
  }

  if (!folder) {
    return (
      <div className="flex h-40 items-center justify-center text-sm text-muted-foreground">
        {t('folderNotFound')}
      </div>
    )
  }

  const isEmpty =
    folder.children.length === 0 &&
    folder.documents.length === 0 &&
    folder.assets.length === 0

  return (
    <div className="mx-auto w-full max-w-4xl px-4 py-6 sm:px-6">
      <div className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
        <span className="truncate">{project?.name}</span>
        {path.map((item, index) => (
          <React.Fragment key={item.id}>
            <span aria-hidden="true">/</span>
            {index === path.length - 1 ? (
              <span className="truncate font-medium text-foreground">
                {item.name}
              </span>
            ) : (
              <button
                type="button"
                className="truncate transition hover:text-foreground"
                onClick={() =>
                  router.push(
                    `/colsland/projects/${projectId}/folders/${item.id}`,
                  )
                }
              >
                {item.name}
              </button>
            )}
          </React.Fragment>
        ))}
      </div>

      <div className="mt-3">
        <h1 className="truncate text-2xl font-semibold tracking-tight">
          {folder.name}
        </h1>
        <p className="mt-1 text-xs text-muted-foreground">
          {t('folderSummary', {
            folders: folder.children.length,
            documents: folder.documents.length,
            files: folder.assets.length,
          })}
        </p>
      </div>

      {isEmpty ? (
        <div className="mt-8 rounded-2xl border border-dashed px-6 py-14 text-center text-sm text-muted-foreground">
          {t('folderEmpty')}
        </div>
      ) : (
        <div className="mt-8 space-y-8">
          {folder.children.length > 0 && (
            <section>
              <h2 className="text-xs font-medium text-muted-foreground">
                {t('subfolders')}
              </h2>
              <div className="mt-2 grid gap-2 sm:grid-cols-2">
                {folder.children.map(child => (
                  <button
                    key={child.id}
                    type="button"
                    className="flex items-center gap-2.5 rounded-xl border bg-card px-3 py-3 text-left transition hover:border-foreground/20"
                    onClick={() =>
                      router.push(
                        `/colsland/projects/${projectId}/folders/${child.id}`,
                      )
                    }
                  >
                    <Folder
                      className="size-4 shrink-0 text-muted-foreground"
                      aria-hidden="true"
                    />
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-sm">
                        {child.name}
                      </span>
                      <span className="block text-[11px] text-muted-foreground">
                        {t('folderSummary', {
                          folders: child.children.length,
                          documents: child.document_count,
                          files: child.asset_count,
                        })}
                      </span>
                    </span>
                  </button>
                ))}
              </div>
            </section>
          )}

          {folder.documents.length > 0 && (
            <section>
              <h2 className="text-xs font-medium text-muted-foreground">
                {t('documentsLabel')}
              </h2>
              <ul className="mt-2 divide-y rounded-xl border bg-card">
                {folder.documents.map(document => (
                  <li key={document.id}>
                    <button
                      type="button"
                      className="flex w-full items-center gap-2 px-3 py-2.5 text-left transition hover:bg-accent/50"
                      onClick={() =>
                        router.push(
                          `/colsland/projects/${projectId}/documents/${document.id}`,
                        )
                      }
                    >
                      <FileText
                        className="size-4 shrink-0 text-muted-foreground"
                        aria-hidden="true"
                      />
                      <span className="min-w-0 flex-1 truncate text-sm">
                        {document.title || t('untitled')}
                      </span>
                      <span className="shrink-0 text-[11px] text-muted-foreground">
                        {new Date(document.updated_at).toLocaleString()}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          )}

          {folder.assets.length > 0 && (
            <section>
              <h2 className="text-xs font-medium text-muted-foreground">
                {t('filesCountLabel')}
              </h2>
              <ul className="mt-2 divide-y rounded-xl border bg-card">
                {folder.assets.map(asset => (
                  <li key={asset.id}>
                    <button
                      type="button"
                      className="flex w-full items-center gap-2 px-3 py-2.5 text-left transition hover:bg-accent/50"
                      onClick={() =>
                        router.push(
                          `/colsland/projects/${projectId}/files/${asset.id}`,
                        )
                      }
                    >
                      <FileIcon
                        className="size-4 shrink-0 text-muted-foreground"
                        aria-hidden="true"
                      />
                      <span className="min-w-0 flex-1 truncate text-sm">
                        {asset.original_name}
                      </span>
                      <span className="shrink-0 text-[11px] text-muted-foreground">
                        {formatSize(asset.size)}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </div>
      )}
    </div>
  )
}
