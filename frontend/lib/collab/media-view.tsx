'use client'

import * as React from 'react'
import { Maximize, Minimize, Pause, Play, Volume2, VolumeX } from 'lucide-react'

import './media-view.css'

import {
  acquireMediaUrl,
  externalMediaBlockedLabel,
  getSignedMediaUrl,
  isAllowedMediaUrl,
  mediaUnavailableLabel,
  releaseMediaUrl,
} from './media'


/**
 * Read-only surfaces (history previews, viewer-only documents) should not fetch
 * media bytes up front. The signal lets already-mounted players drop their
 * preload policy without remounting.
 */
let mediaReadOnly = false
const mediaReadOnlyListeners = new Set<() => void>()

export function setMediaReadOnly(value: boolean): void {
  if (mediaReadOnly === value) return
  mediaReadOnly = value
  for (const listener of [...mediaReadOnlyListeners]) listener()
}

function subscribeMediaReadOnly(listener: () => void): () => void {
  mediaReadOnlyListeners.add(listener)
  return () => {
    mediaReadOnlyListeners.delete(listener)
  }
}

function useMediaReadOnly(): boolean {
  return React.useSyncExternalStore(
    subscribeMediaReadOnly,
    () => mediaReadOnly,
    () => false,
  )
}

export type MediaSourceState =
  | { status: 'loading' }
  | { status: 'ready'; src: string }
  | { status: 'blocked' }
  | { status: 'error' }

/**
 * Authorize a project media URL and keep it fresh.
 *
 * Signed URLs expire while a document stays open, and protected URLs must not
 * be requested before they are authorized, so the media element is only
 * rendered once a usable source exists.
 */
export function useMediaSource(
  url: string,
  assetId: string,
  presetSrc?: string,
): MediaSourceState {
  const [state, setState] = React.useState<MediaSourceState>(() =>
    presetSrc ? { status: 'ready', src: presetSrc } : { status: 'loading' },
  )

  React.useEffect(() => {
    if (presetSrc) {
      setState({ status: 'ready', src: presetSrc })
      return
    }
    let disposed = false
    let release: (() => void) | null = null
    let refreshTimer: number | undefined

    if (!url && !assetId) {
      setState({ status: 'error' })
      return
    }
    if (!assetId && !isAllowedMediaUrl(url)) {
      setState({ status: 'blocked' })
      return
    }
    setState({ status: 'loading' })

    const apply = async (force = false) => {
      try {
        let source: string
        if (assetId) {
          const signed = await getSignedMediaUrl(assetId, { force })
          source = signed.url
          const delay = Math.max(
            5_000,
            signed.expiresAt * 1000 - Date.now() - 60_000,
          )
          refreshTimer = window.setTimeout(() => {
            void apply(true)
          }, delay)
        } else {
          source = await acquireMediaUrl(url)
          release = () => releaseMediaUrl(url)
        }
        if (!disposed) setState({ status: 'ready', src: source })
      } catch {
        if (!disposed) setState({ status: 'error' })
      }
    }
    void apply()

    return () => {
      disposed = true
      if (refreshTimer !== undefined) window.clearTimeout(refreshTimer)
      release?.()
    }
  }, [url, assetId, presetSrc])

  return state
}

const CONTROL_LABELS = {
  en: {
    play: 'Play',
    pause: 'Pause',
    mute: 'Mute',
    unmute: 'Unmute',
    seek: 'Seek',
    fullscreen: 'Fullscreen',
    exitFullscreen: 'Exit fullscreen',
    speed: 'Playback speed',
    caption: 'Caption',
    resize: 'Resize',
  },
  zh: {
    play: '播放',
    pause: '暂停',
    mute: '静音',
    unmute: '取消静音',
    seek: '播放进度',
    fullscreen: '全屏',
    exitFullscreen: '退出全屏',
    speed: '播放速度',
    caption: '说明',
    resize: '调整大小',
  },
} as const

type ControlLabel = keyof (typeof CONTROL_LABELS)['en']

function controlLabel(key: ControlLabel): string {
  const lang =
    typeof document !== 'undefined' ? document.documentElement.lang : ''
  return lang.startsWith('zh') ? CONTROL_LABELS.zh[key] : CONTROL_LABELS.en[key]
}

function formatTime(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return '0:00'
  const total = Math.floor(seconds)
  const minutes = Math.floor(total / 60)
  const rest = total % 60
  return `${minutes}:${String(rest).padStart(2, '0')}`
}

function mediaNote(status: 'blocked' | 'error'): React.ReactElement {
  return (
    <div
      className={`colsland-media-note colsland-media-note-${status}`}
      role={status === 'error' ? 'alert' : 'note'}
    >
      {status === 'blocked'
        ? externalMediaBlockedLabel()
        : mediaUnavailableLabel()}
    </div>
  )
}

function loadingNote(): React.ReactElement {
  return <div className="colsland-media-skeleton" role="status" aria-busy="true" />
}

export interface MediaSourceProps {
  url: string
  assetId: string
  name: string
  className?: string
  /** Already authorized source (a preview stream/blob URL) to render as-is. */
  src?: string
}

export type BlockAlign = 'left' | 'center' | 'right'

/** Normalize persisted alignment across media and embed blocks. */
export function resolveBlockAlign(
  align: unknown,
  centered?: boolean,
): BlockAlign {
  if (align === 'left' || align === 'center' || align === 'right') return align
  return centered ? 'center' : 'left'
}

export interface MediaViewProps extends MediaSourceProps {
  caption?: string
  /** Persisted display width in pixels; omitted keeps the natural/full width. */
  width?: number
  onWidthChange?: (width: number) => void
  /** Persisted alignment: only a centered block is horizontally centered. */
  centered?: boolean
  /** Persisted horizontal alignment (`left` / `center` / `right`). */
  align?: BlockAlign
  onOpen?: () => void
  onCaptionChange?: (caption: string) => void
  /** `none` skips the metadata request until the viewer presses play. */
  preload?: 'none' | 'metadata'
}

function Caption({
  value,
  onChange,
}: {
  value?: string
  onChange?: (caption: string) => void
}) {
  const [draft, setDraft] = React.useState(value ?? '')
  React.useEffect(() => setDraft(value ?? ''), [value])
  if (!onChange) {
    return value ? <p className="colsland-media-caption">{value}</p> : null
  }
  const commit = () => {
    if (draft !== (value ?? '')) onChange(draft)
  }
  return (
    <input
      className="colsland-media-caption colsland-media-caption-input"
      value={draft}
      aria-label={controlLabel('caption')}
      onChange={event => setDraft(event.target.value)}
      onBlur={commit}
      onKeyDown={event => {
        // The block lives inside an editor; its keys must not split the
        // surrounding document block.
        event.stopPropagation()
        if (event.key === 'Enter') {
          commit()
          ;(event.target as HTMLInputElement).blur()
        }
      }}
    />
  )
}

const MIN_MEDIA_WIDTH = 160

interface ResizeHandleProps {
  onPointerDown: (event: React.PointerEvent<HTMLSpanElement>) => void
  onPointerMove: (event: React.PointerEvent<HTMLSpanElement>) => void
  onPointerUp: (event: React.PointerEvent<HTMLSpanElement>) => void
  onPointerCancel: (event: React.PointerEvent<HTMLSpanElement>) => void
}

/** Horizontal drag on the right edge; the width is committed on pointer up. */
export function useResizeWidth(
  width: number | undefined,
  onWidthChange?: (width: number) => void,
  minWidth: number = MIN_MEDIA_WIDTH,
): { applied?: number; resizing: boolean; handle: ResizeHandleProps | null } {
  const [committed, setCommitted] = React.useState<number | undefined>(width)
  const [draft, setDraft] = React.useState<number | null>(null)
  const [resizing, setResizing] = React.useState(false)
  const start = React.useRef<{ x: number; width: number } | null>(null)
  const draftRef = React.useRef<number | null>(null)

  React.useEffect(() => {
    setCommitted(width)
  }, [width])

  if (!onWidthChange) {
    return { applied: committed ?? width, resizing: false, handle: null }
  }

  const begin = (event: React.PointerEvent<HTMLSpanElement>) => {
    const parent = event.currentTarget.parentElement
    const initial = committed ?? parent?.getBoundingClientRect().width ?? minWidth
    start.current = { x: event.clientX, width: initial }
    setDraft(initial)
    setResizing(true)
    draftRef.current = initial
    event.currentTarget.setPointerCapture?.(event.pointerId)
    event.preventDefault()
    event.stopPropagation()
  }
  const move = (event: React.PointerEvent<HTMLSpanElement>) => {
    if (!start.current) return
    const next = Math.max(
      minWidth,
      Math.round(start.current.width + event.clientX - start.current.x),
    )
    setDraft(next)
    draftRef.current = next
  }
  const end = () => {
    if (start.current && draftRef.current != null) {
      setCommitted(draftRef.current)
      onWidthChange(draftRef.current)
    }
    start.current = null
    draftRef.current = null
    setDraft(null)
    setResizing(false)
  }

  return {
    applied: draft ?? committed ?? width,
    resizing,
    handle: {
      onPointerDown: begin,
      onPointerMove: move,
      onPointerUp: end,
      onPointerCancel: end,
    },
  }
}

/** Image with our own loading/error frame and click-to-open affordance. */
export function ImageMediaView({
  url,
  assetId,
  name,
  className,
  src,
  width,
  onWidthChange,
  centered = false,
  align,
  caption,
  onOpen,
  onCaptionChange,
}: MediaViewProps) {
  const readOnly = useMediaReadOnly()
  const source = useMediaSource(url, assetId, src)
  const resize = useResizeWidth(width, readOnly ? undefined : onWidthChange)
  const resolvedAlign = resolveBlockAlign(align, centered)
  const label = caption || name
  const open = () => onOpen?.()
  return (
    <div
      className={`colsland-media-view colsland-media-image ${resize.applied && resolvedAlign === 'center' ? 'colsland-media-sized' : ''} colsland-align-${resolvedAlign} ${className ?? ''}`}
      style={resize.applied ? { width: `${resize.applied}px` } : undefined}
    >
      {source.status === 'ready' ? (
        <div
          className="colsland-media-image-frame"
          role={onOpen ? 'button' : undefined}
          tabIndex={onOpen ? 0 : undefined}
          aria-label={label}
          onClick={open}
          onKeyDown={event => {
            if (!onOpen) return
            if (event.key === 'Enter' || event.key === ' ') {
              event.preventDefault()
              open()
            }
          }}
        >
          <img
            src={source.src}
            alt={label}
            draggable={false}
            loading="lazy"
            decoding="async"
          />
        </div>
      ) : source.status === 'loading' ? (
        loadingNote()
      ) : (
        mediaNote(source.status)
      )}
      {resize.handle && (
        <span
          role="separator"
          aria-orientation="vertical"
          aria-label={controlLabel('resize')}
          className="colsland-media-resize"
          {...resize.handle}
        />
      )}
      <Caption value={caption} onChange={onCaptionChange} />
    </div>
  )
}

interface PlaybackState {
  playing: boolean
  current: number
  duration: number
  muted: boolean
  rate: number
}

interface PlaybackActions extends PlaybackState {
  toggle: () => void
  toggleMute: () => void
  seek: (seconds: number) => void
  setRate: (rate: number) => void
}

const PLAYBACK_RATES = [0.5, 0.75, 1, 1.25, 1.5, 2] as const

const INITIAL_PLAYBACK: PlaybackState = {
  playing: false,
  current: 0,
  duration: 0,
  muted: false,
  rate: 1,
}

function formatRate(rate: number): string {
  return `${Number(rate.toFixed(2))}x`
}

interface SeekBarProps {
  value: number
  max: number
  label: string
  onChange: (seconds: number) => void
}

function SeekBar({ value, max, label, onChange }: SeekBarProps) {
  const progress = max > 0 ? Math.min(100, Math.max(0, (value / max) * 100)) : 0
  const seek = (clientX: number, element: HTMLElement) => {
    const rect = element.getBoundingClientRect()
    if (rect.width <= 0 || max <= 0) return
    const ratio = Math.min(1, Math.max(0, (clientX - rect.left) / rect.width))
    onChange(ratio * max)
  }
  return (
    <div
      className="colsland-media-progress"
      role="slider"
      tabIndex={0}
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={Math.round(max)}
      aria-valuenow={Math.round(value)}
      onPointerDown={event => {
        event.preventDefault()
        seek(event.clientX, event.currentTarget)
      }}
      onKeyDown={event => {
        if (event.key === 'ArrowLeft') {
          event.preventDefault()
          onChange(Math.max(0, value - 5))
        } else if (event.key === 'ArrowRight') {
          event.preventDefault()
          onChange(Math.min(max, value + 5))
        }
      }}
    >
      <span className="colsland-media-progress-fill" style={{ width: `${progress}%` }} />
    </div>
  )
}

interface SpeedControlProps {
  rate: number
  onChange: (rate: number) => void
}

/** Custom speed menu; the native select chrome is never used. */
function SpeedControl({ rate, onChange }: SpeedControlProps) {
  const [open, setOpen] = React.useState(false)
  const rootRef = React.useRef<HTMLDivElement | null>(null)

  React.useEffect(() => {
    if (!open) return
    const onPointerDown = (event: PointerEvent) => {
      const root = rootRef.current
      if (root && !root.contains(event.target as Node)) setOpen(false)
    }
    document.addEventListener('pointerdown', onPointerDown)
    return () => document.removeEventListener('pointerdown', onPointerDown)
  }, [open])

  return (
    <div className="colsland-media-speed" ref={rootRef}>
      <button
        type="button"
        className="colsland-media-control colsland-media-rate"
        aria-label={controlLabel('speed')}
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen(current => !current)}
      >
        {formatRate(rate)}
      </button>
      {open && (
        <div className="colsland-media-speed-menu" role="menu">
          {PLAYBACK_RATES.map(option => (
            <button
              key={option}
              type="button"
              role="menuitemradio"
              aria-checked={option === rate}
              className="colsland-media-speed-option"
              onClick={() => {
                onChange(option)
                setOpen(false)
              }}
            >
              {formatRate(option)}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

function MediaControls({
  playback,
  children,
}: {
  playback: PlaybackActions
  children?: React.ReactNode
}) {
  return (
    <div className="colsland-media-controls" contentEditable={false}>
      <button
        type="button"
        className="colsland-media-control"
        aria-label={controlLabel(playback.playing ? 'pause' : 'play')}
        onClick={playback.toggle}
      >
        {playback.playing ? (
          <Pause aria-hidden="true" />
        ) : (
          <Play aria-hidden="true" />
        )}
      </button>
      <span className="colsland-media-time">{formatTime(playback.current)}</span>
      <SeekBar
        value={playback.current}
        max={playback.duration}
        label={controlLabel('seek')}
        onChange={playback.seek}
      />
      <span className="colsland-media-time">{formatTime(playback.duration)}</span>
      <button
        type="button"
        className="colsland-media-control"
        aria-label={controlLabel(playback.muted ? 'unmute' : 'mute')}
        onClick={playback.toggleMute}
      >
        {playback.muted ? (
          <VolumeX aria-hidden="true" />
        ) : (
          <Volume2 aria-hidden="true" />
        )}
      </button>
      <SpeedControl rate={playback.rate} onChange={playback.setRate} />
      {children}
    </div>
  )
}

/** Playback state mirrored from the media element's own events. */
function playbackState(media: HTMLMediaElement): PlaybackState {
  return {
    playing: !media.paused && !media.ended,
    current: media.currentTime || 0,
    duration: Number.isFinite(media.duration) ? media.duration : 0,
    muted: media.muted,
    rate: media.playbackRate || 1,
  }
}

/**
 * iOS Safari cannot fullscreen an arbitrary container; only the video itself
 * exposes `webkitEnterFullscreen`. Use it as the last resort instead of leaving
 * the button inert.
 */
function enterIOSFullscreen(video: HTMLVideoElement | null): void {
  if (!video || !('webkitEnterFullscreen' in video)) return
  const enter = video.webkitEnterFullscreen
  if (typeof enter === 'function') enter.call(video)
}

/** Video with custom controls; the native player chrome is never used. */
export function VideoMediaView({
  url,
  assetId,
  name,
  className,
  src,
  width,
  onWidthChange,
  centered = false,
  align,
  caption,
  onOpen,
  onCaptionChange,
  preload,
}: MediaViewProps) {
  const readOnly = useMediaReadOnly()
  const resolvedPreload = preload ?? (readOnly ? 'none' : 'metadata')
  const source = useMediaSource(url, assetId, src)
  const resize = useResizeWidth(width, readOnly ? undefined : onWidthChange)
  const resolvedAlign = resolveBlockAlign(align, centered)
  const [state, setState] = React.useState<PlaybackState>(INITIAL_PLAYBACK)
  // MP4 containers can carry audio only; until metadata arrives the shape is
  // unknown, so the black video surface is shown only once a picture exists.
  const [picture, setPicture] = React.useState<'unknown' | 'yes' | 'no'>('unknown')
  const [failed, setFailed] = React.useState(false)
  const [fullscreen, setFullscreen] = React.useState(false)
  const mediaRef = React.useRef<HTMLVideoElement | null>(null)
  const frameRef = React.useRef<HTMLDivElement | null>(null)

  React.useEffect(() => {
    const onChange = () => {
      setFullscreen(
        typeof document !== 'undefined' &&
          document.fullscreenElement === frameRef.current,
      )
    }
    document.addEventListener('fullscreenchange', onChange)
    onChange()
    return () => document.removeEventListener('fullscreenchange', onChange)
  }, [])

  const toggleFullscreen = () => {
    if (typeof document === 'undefined') return
    if (document.fullscreenElement) {
      document.exitFullscreen?.()?.catch?.(() => undefined)
      return
    }
    const frame = frameRef.current
    if (frame && typeof frame.requestFullscreen === 'function') {
      const request = frame.requestFullscreen()
      request?.catch?.(() => enterIOSFullscreen(mediaRef.current))
      return
    }
    enterIOSFullscreen(mediaRef.current)
  }
  const playback: PlaybackActions = {
    ...state,
    toggle: () => {
      const media = mediaRef.current
      if (!media) return
      if (media.paused) void media.play().catch(() => undefined)
      else media.pause()
    },
    toggleMute: () => {
      const media = mediaRef.current
      if (media) media.muted = !media.muted
    },
    seek: seconds => {
      const media = mediaRef.current
      if (!media) return
      media.currentTime = Math.min(Math.max(0, seconds), media.duration || 0)
    },
    setRate: rate => {
      const media = mediaRef.current
      if (media) media.playbackRate = rate
      setState(current =>
        current.rate === rate ? current : { ...current, rate },
      )
    },
  }
  const sync = (media: HTMLVideoElement) => setState(playbackState(media))
  const audioOnly = picture === 'no'
  // An audio-only container is presented exactly like an audio block so the
  // two previews share one layout, not a lookalike.
  return (
    <div
      className={`colsland-media-view ${audioOnly ? 'colsland-media-audio' : 'colsland-media-video'} ${!audioOnly && resize.applied && resolvedAlign === 'center' ? 'colsland-media-sized' : ''} colsland-align-${resolvedAlign} ${className ?? ''}`}
      style={!audioOnly && resize.applied ? { width: `${resize.applied}px` } : undefined}
    >
      <div className="colsland-media-surface" ref={frameRef}>
        {source.status === 'ready' && !failed ? (
          <>
            {audioOnly && (
              <button
                type="button"
                className="colsland-media-audio-name"
                aria-label={name}
                onClick={() => onOpen?.()}
              >
                {name}
              </button>
            )}
            <video
              ref={mediaRef}
              src={source.src}
              preload={resolvedPreload}
              playsInline
              aria-label={caption || name}
              className="colsland-media-element"
              onClick={playback.toggle}
              onPlay={event => sync(event.currentTarget)}
              onPause={event => sync(event.currentTarget)}
              onEnded={event => sync(event.currentTarget)}
              onTimeUpdate={event => sync(event.currentTarget)}
              onDurationChange={event => sync(event.currentTarget)}
              onLoadedMetadata={event => {
                const media = event.currentTarget
                setPicture(
                  media.videoWidth > 0 && media.videoHeight > 0 ? 'yes' : 'no',
                )
                sync(media)
              }}
              onError={() => setFailed(true)}
              onVolumeChange={event => sync(event.currentTarget)}
              onRateChange={event => sync(event.currentTarget)}
            />
            <MediaControls playback={playback}>
              {!audioOnly && (
                <button
                  type="button"
                  className="colsland-media-control"
                  aria-label={controlLabel(
                    fullscreen ? 'exitFullscreen' : 'fullscreen',
                  )}
                  onClick={toggleFullscreen}
                >
                  {fullscreen ? (
                    <Minimize aria-hidden="true" />
                  ) : (
                    <Maximize aria-hidden="true" />
                  )}
                </button>
              )}
            </MediaControls>
          </>
        ) : source.status === 'loading' ? (
          loadingNote()
        ) : failed ? (
          mediaNote('error')
        ) : source.status === 'blocked' ? (
          mediaNote('blocked')
        ) : (
          mediaNote('error')
        )}
      </div>
      {!audioOnly && resize.handle && (
        <span
          role="separator"
          aria-orientation="vertical"
          aria-label={controlLabel('resize')}
          className="colsland-media-resize"
          {...resize.handle}
        />
      )}
      <Caption value={caption} onChange={onCaptionChange} />
    </div>
  )
}

/** Audio with custom controls; the native player chrome is never used. */
export function AudioMediaView({
  url,
  assetId,
  name,
  className,
  src,
  width,
  onWidthChange,
  centered = false,
  align,
  caption,
  onOpen,
  onCaptionChange,
  preload,
}: MediaViewProps) {
  const readOnly = useMediaReadOnly()
  const resolvedPreload = preload ?? (readOnly ? 'none' : 'metadata')
  const source = useMediaSource(url, assetId, src)
  const resize = useResizeWidth(width, readOnly ? undefined : onWidthChange, 220)
  const resolvedAlign = resolveBlockAlign(align, centered)
  const [state, setState] = React.useState<PlaybackState>(INITIAL_PLAYBACK)
  const mediaRef = React.useRef<HTMLAudioElement | null>(null)
  const playback: PlaybackActions = {
    ...state,
    toggle: () => {
      const media = mediaRef.current
      if (!media) return
      if (media.paused) void media.play().catch(() => undefined)
      else media.pause()
    },
    toggleMute: () => {
      const media = mediaRef.current
      if (media) media.muted = !media.muted
    },
    seek: seconds => {
      const media = mediaRef.current
      if (!media) return
      media.currentTime = Math.min(Math.max(0, seconds), media.duration || 0)
    },
    setRate: rate => {
      const media = mediaRef.current
      if (media) media.playbackRate = rate
      setState(current =>
        current.rate === rate ? current : { ...current, rate },
      )
    },
  }
  const sync = (media: HTMLAudioElement) => setState(playbackState(media))
  return (
    <div
      className={`colsland-media-view colsland-media-audio ${resize.applied && resolvedAlign === 'center' ? 'colsland-media-sized' : ''} colsland-align-${resolvedAlign} ${className ?? ''}`}
      style={resize.applied ? { width: `${resize.applied}px` } : undefined}
    >
      <div className="colsland-media-surface">
        {source.status === 'ready' ? (
          <>
            <button
              type="button"
              className="colsland-media-audio-name"
              aria-label={name}
              onClick={() => onOpen?.()}
            >
              {name}
            </button>
            <audio
              ref={mediaRef}
              src={source.src}
              preload={resolvedPreload}
              onPlay={event => sync(event.currentTarget)}
              onPause={event => sync(event.currentTarget)}
              onEnded={event => sync(event.currentTarget)}
              onTimeUpdate={event => sync(event.currentTarget)}
              onDurationChange={event => sync(event.currentTarget)}
              onLoadedMetadata={event => sync(event.currentTarget)}
              onVolumeChange={event => sync(event.currentTarget)}
              onRateChange={event => sync(event.currentTarget)}
            />
            <MediaControls playback={playback} />
          </>
        ) : source.status === 'loading' ? (
          loadingNote()
        ) : (
          mediaNote(source.status)
        )}
      </div>
      {resize.handle && (
        <span
          role="separator"
          aria-orientation="vertical"
          aria-label={controlLabel('resize')}
          className="colsland-media-resize"
          {...resize.handle}
        />
      )}
      <Caption value={caption} onChange={onCaptionChange} />
    </div>
  )
}
