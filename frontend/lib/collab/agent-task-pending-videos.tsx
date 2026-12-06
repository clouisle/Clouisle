'use client'

import * as React from 'react'
import { AlertCircle, Loader2 } from 'lucide-react'

import type { DocumentAgentTaskPendingVideo } from '@/lib/api/colsland'

export interface AgentTaskPendingVideoLabels {
  title: string
  pending: string
  failed: string
}

/**
 * Videos still being generated after the document agent run finished.
 *
 * The task block keeps polling while any entry is `pending`; once the server
 * promotes the video it appears under artifacts and disappears from here.
 * Failed entries stay visible so the result never silently loses an output.
 */
export function AgentTaskPendingVideos({
  videos,
  labels,
}: {
  videos: DocumentAgentTaskPendingVideo[]
  labels: AgentTaskPendingVideoLabels
}) {
  if (videos.length === 0) return null

  return (
    <section
      className="colsland-agent-task-pending-videos"
      aria-label={labels.title}
      aria-live="polite"
      data-agent-task-pending-videos
    >
      <div className="colsland-agent-task-pending-videos-title">{labels.title}</div>
      <ul className="colsland-agent-task-pending-videos-list" role="list">
        {videos.map(video => (
          <li
            key={video.id}
            className={`colsland-agent-task-pending-video is-${video.status}`}
            data-agent-task-pending-video-status={video.status}
            role="listitem"
          >
            {video.status === 'pending' ? (
              <Loader2
                className="colsland-agent-task-pending-video-icon animate-spin"
                size={14}
                aria-hidden="true"
              />
            ) : (
              <AlertCircle
                className="colsland-agent-task-pending-video-icon"
                size={14}
                aria-hidden="true"
              />
            )}
            <span className="colsland-agent-task-pending-video-text">
              {video.status === 'pending' ? labels.pending : labels.failed}
            </span>
            {video.status === 'failed' && video.error ? (
              <span className="colsland-agent-task-pending-video-error">{video.error}</span>
            ) : null}
          </li>
        ))}
      </ul>
    </section>
  )
}
