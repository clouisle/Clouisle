'use client'

import * as React from 'react'
import { ArrowUp, Loader2 } from 'lucide-react'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'

export interface AgentComposerTarget {
  agentId: string
  name: string
  icon?: string
}

export interface AgentComposerBarProps {
  targets: AgentComposerTarget[]
  targetsLabel: string
  /** Concise status hint derived from indentation level (e.g. "Starts on send" or "Continues “...”"). */
  modeText: string
  isContinue: boolean
  canSend: boolean
  submitting: boolean
  position: { top: number; left: number; width: number } | null
  sendLabel: string
  onSend: () => void
}

function ComposerAvatar({
  target,
  showDot,
  stacked,
}: {
  target: AgentComposerTarget
  showDot: boolean
  stacked: boolean
}) {
  const [imageFailed, setImageFailed] = React.useState(false)
  const icon = (target.icon ?? '').trim()
  const isImageUrl = /^(https?:\/\/|\/)/i.test(icon)
  const isImage = isImageUrl && !imageFailed
  const fallbackInitial = (Array.from(target.name.trim())[0] ?? '?').toUpperCase()

  React.useEffect(() => {
    setImageFailed(false)
  }, [icon])

  return (
    <span
      className={`colsland-agent-composer-avatar${stacked ? ' is-stacked' : ''}`}
      aria-hidden="true"
    >
      {isImage ? (
        <img
          src={icon}
          alt=""
          onError={() => setImageFailed(true)}
        />
      ) : (
        (isImageUrl ? fallbackInitial : icon || fallbackInitial)
      )}
      {showDot && <span className="colsland-agent-composer-dot" />}
    </span>
  )
}

const MAX_VISIBLE_AVATARS = 3

export function AgentComposerBar({
  targets,
  targetsLabel,
  modeText,
  isContinue,
  canSend,
  submitting,
  position,
  sendLabel,
  onSend,
}: AgentComposerBarProps) {
  const shortcutHint =
    typeof navigator !== 'undefined' && /mac|iphone|ipad/i.test(navigator.userAgent)
      ? '⌘↵'
      : 'Ctrl↵'

  const style: React.CSSProperties = position
    ? {
        top: `${position.top}px`,
        left: `${position.left}px`,
        width: `${position.width}px`,
      }
    : {
        top: 0,
        left: 0,
        width: '100%',
      }

  const visibleTargets = targets.slice(0, MAX_VISIBLE_AVATARS)
  const overflowCount = Math.max(0, targets.length - MAX_VISIBLE_AVATARS)
  const isMulti = targets.length > 1

  return (
    <div
      className="colsland-agent-composer-bar"
      data-agent-composer-bar="true"
      data-agent-composer-mode={isContinue ? 'continue' : 'new'}
      data-agent-composer-count={targets.length}
      style={style}
      onMouseDown={event => {
        // Keep the editor selection intact while interacting with bar buttons
        event.stopPropagation()
      }}
      onClick={event => event.stopPropagation()}
    >
      <div className="colsland-agent-composer-left">
        <span className="colsland-agent-composer-avatars">
          {visibleTargets.map((target, index) => (
            <ComposerAvatar
              key={target.agentId}
              target={target}
              showDot={!isMulti}
              stacked={index > 0}
            />
          ))}
          {overflowCount > 0 && (
            <span className="colsland-agent-composer-avatar is-stacked is-overflow" aria-hidden="true">
              +{overflowCount}
            </span>
          )}
        </span>
        <span className="colsland-agent-composer-name" title={targetsLabel}>
          {targetsLabel}
        </span>
        <span className="colsland-agent-composer-sep" aria-hidden="true">·</span>
        <span
          className={`colsland-agent-composer-mode-text${isContinue ? ' is-continue' : ''}`}
          data-agent-composer-mode-text="true"
          title={modeText}
        >
          {modeText}
        </span>
      </div>
      <Tooltip>
        <TooltipTrigger
          render={
            <span className={!canSend || submitting ? 'inline-flex cursor-not-allowed' : 'inline-flex'}>
              <button
                type="button"
                className="colsland-agent-composer-send"
                data-agent-composer-send="true"
                disabled={!canSend || submitting}
                aria-label={`${sendLabel} (${shortcutHint})`}
                onMouseDown={event => event.preventDefault()}
                onClick={onSend}
              >
                {submitting ? (
                  <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                ) : (
                  <ArrowUp className="h-4 w-4" aria-hidden="true" />
                )}
              </button>
            </span>
          }
        />
        <TooltipContent>{`${sendLabel} (${shortcutHint})`}</TooltipContent>
      </Tooltip>
    </div>
  )
}
