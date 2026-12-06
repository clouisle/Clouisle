'use client'

import * as React from 'react'
import { Download } from 'lucide-react'

import { FileTypeIcon } from '@/components/file-type-icon'
import { downloadAuthenticatedAsset } from '@/components/chat/authenticated-asset'
import { getFilePreviewMode } from '@/components/file-preview/file-preview-types'
import type { DocumentAgentTaskArtifact } from '@/lib/api/colsland'
import { getSignedMediaUrl } from './media'
import { requestMediaOpen } from './media-preview'
import { ImageMediaView, VideoMediaView } from './media-view'

export interface AgentTaskArtifactLabels {
  title: string
  preview: (name: string) => string
  download: (name: string) => string
  downloadFailed: string
}

function formatSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return ''
  const units = ['B', 'KB', 'MB', 'GB'] as const
  let size = bytes
  let unit = 0
  while (size >= 1024 && unit < units.length - 1) {
    size /= 1024
    unit += 1
  }
  return unit === 0 ? `${Math.round(size)} B` : `${size.toFixed(1)} ${units[unit]}`
}

function openArtifact(artifact: DocumentAgentTaskArtifact): void {
  requestMediaOpen({
    // The signed URL is minted only when the preview actually needs it; the
    // project asset id is the durable identity for every preview surface.
    url: '',
    name: artifact.name,
    mime: artifact.content_type,
    assetId: artifact.asset_id,
  })
}

function ArtifactMedia({ artifact }: { artifact: DocumentAgentTaskArtifact }) {
  const mode = getFilePreviewMode({
    filename: artifact.name,
    mimeType: artifact.content_type,
  })
  if (mode === 'image') {
    return (
      <ImageMediaView
        url=""
        assetId={artifact.asset_id}
        name={artifact.name}
        className="colsland-agent-task-artifact-media is-image"
        onOpen={() => openArtifact(artifact)}
      />
    )
  }
  if (mode === 'video') {
    return (
      <VideoMediaView
        url=""
        assetId={artifact.asset_id}
        name={artifact.name}
        className="colsland-agent-task-artifact-media is-video"
      />
    )
  }
  return null
}

function ArtifactFile({
  artifact,
  labels,
}: {
  artifact: DocumentAgentTaskArtifact
  labels: AgentTaskArtifactLabels
}) {
  const [downloading, setDownloading] = React.useState(false)
  const size = formatSize(artifact.size)

  const download = async () => {
    if (downloading) return
    setDownloading(true)
    try {
      const signed = await getSignedMediaUrl(artifact.asset_id)
      await downloadAuthenticatedAsset(signed.url, artifact.name)
    } catch {
      window.dispatchEvent(new CustomEvent('colsland-agent-task-toast', {
        detail: { message: labels.downloadFailed },
      }))
    } finally {
      setDownloading(false)
    }
  }

  return (
    <div className="colsland-agent-task-artifact-file" role="listitem">
      <button
        type="button"
        className="colsland-agent-task-file-main"
        aria-label={labels.preview(artifact.name)}
        onClick={() => openArtifact(artifact)}
      >
        <span className="colsland-agent-task-file-icon" aria-hidden="true">
          <FileTypeIcon
            filename={artifact.name}
            mimeType={artifact.content_type}
          />
        </span>
        <span className="colsland-agent-task-file-info">
          <span className="colsland-agent-task-file-name" title={artifact.name}>
            {artifact.name}
          </span>
          {size && <span className="colsland-agent-task-file-size">{size}</span>}
        </span>
      </button>
      <button
        type="button"
        className="colsland-agent-task-file-download"
        aria-label={labels.download(artifact.name)}
        aria-busy={downloading}
        disabled={downloading}
        onClick={() => void download()}
      >
        <Download size={16} aria-hidden="true" />
      </button>
    </div>
  )
}

/**
 * Generated project assets attached to one completed document agent task.
 *
 * Artifacts are rendered from the task's safe metadata projection only. The
 * bytes are fetched through the existing authenticated project media/preview
 * path, so a project reader sees exactly the assets they are allowed to read.
 */
export function AgentTaskArtifacts({
  artifacts,
  labels,
}: {
  artifacts: DocumentAgentTaskArtifact[]
  labels: AgentTaskArtifactLabels
}) {
  if (artifacts.length === 0) return null

  return (
    <section
      className="colsland-agent-task-artifacts"
      aria-label={labels.title}
      data-agent-task-artifacts
    >
      <div className="colsland-agent-task-artifacts-title">{labels.title}</div>
      <div className="colsland-agent-task-artifacts-list" role="list">
        {artifacts.map((artifact, index) => {
          const mode = getFilePreviewMode({
            filename: artifact.name,
            mimeType: artifact.content_type,
          })
          const media = mode === 'image' || mode === 'video'
          return media ? (
            <figure
              key={`${artifact.asset_id}:${index}`}
              className="colsland-agent-task-artifact"
              role="listitem"
            >
              <ArtifactMedia artifact={artifact} />
              <figcaption className="colsland-agent-task-artifact-name" title={artifact.name}>
                {artifact.name}
              </figcaption>
            </figure>
          ) : (
            <ArtifactFile
              key={`${artifact.asset_id}:${index}`}
              artifact={artifact}
              labels={labels}
            />
          )
        })}
      </div>
    </section>
  )
}
