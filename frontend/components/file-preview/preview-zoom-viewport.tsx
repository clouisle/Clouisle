'use client'

import * as React from 'react'
import { CircleMinus, CirclePlus, Expand } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'

export type PreviewZoomFitMode = 'contain' | 'width' | 'native'

export interface PreviewZoomLabels {
  zoomIn: string
  zoomOut: string
  fitToView: string
  zoomLevel?: string
}

export interface PreviewZoomViewportProps {
  children: React.ReactNode
  labels: PreviewZoomLabels
  fitMode?: PreviewZoomFitMode
  fitKey?: string
  isResizing?: boolean
  className?: string
  contentClassName?: string
  minZoom?: number
  maxZoom?: number
  zoomStep?: number
  toolbarExtra?: React.ReactNode
}

const FIT_PADDING = 48
const FIT_DEBOUNCE_MS = 150
const DEFAULT_MIN_ZOOM = 0.25
const DEFAULT_MAX_ZOOM = 4
const DEFAULT_ZOOM_STEP = 0.1
const ZOOM_OPTIONS = [25, 50, 75, 100, 125, 150, 175, 200, 300, 400] as const

type Size = { width: number; height: number }
type Pan = { x: number; y: number }

function clampZoom(zoom: number, minZoom: number, maxZoom: number) {
  return Math.min(maxZoom, Math.max(minZoom, zoom))
}

function clamp(value: number, min: number, max: number) {
  return Math.min(max, Math.max(min, value))
}

function applyTransform(element: HTMLElement, pan: Pan, zoom: number) {
  element.style.transform = `translate(${pan.x}px, ${pan.y}px) scale(${zoom})`
}

export function PreviewZoomViewport({
  children,
  labels,
  fitMode = 'contain',
  fitKey,
  isResizing = false,
  className,
  contentClassName,
  minZoom = DEFAULT_MIN_ZOOM,
  maxZoom = DEFAULT_MAX_ZOOM,
  zoomStep = DEFAULT_ZOOM_STEP,
  toolbarExtra,
}: PreviewZoomViewportProps) {
  const [zoom, setZoom] = React.useState(1)
  const [zoomMode, setZoomMode] = React.useState<'fit' | number>('fit')
  const [pan, setPan] = React.useState<Pan>({ x: 0, y: 0 })
  const [isDragging, setIsDragging] = React.useState(false)
  const [isReady, setIsReady] = React.useState(fitMode === 'native' || fitMode === 'contain')
  const isReadyRef = React.useRef(fitMode === 'native' || fitMode === 'contain')
  const viewportRef = React.useRef<HTMLDivElement>(null)
  const contentRef = React.useRef<HTMLDivElement>(null)
  const zoomRef = React.useRef(1)
  const panRef = React.useRef<Pan>({ x: 0, y: 0 })
  const isDraggingRef = React.useRef(false)
  const gestureStartZoomRef = React.useRef(1)
  const dragStartRef = React.useRef({ x: 0, y: 0, panX: 0, panY: 0 })
  const fitTimerRef = React.useRef<number | null>(null)
  const hasUserAdjustedRef = React.useRef(false)

  const setPanValue = React.useCallback((nextPan: Pan) => {
    panRef.current = nextPan
    setPan(nextPan)
  }, [])

  const getBaseContentSize = React.useCallback((currentZoom = zoomRef.current): Size | null => {
    const content = contentRef.current
    if (!content) return null

    const contentRect = content.getBoundingClientRect()
    if (contentRect.width <= 0 || contentRect.height <= 0) return null

    const scale = Math.max(currentZoom, 0.001)
    return {
      width: contentRect.width / scale,
      height: contentRect.height / scale,
    }
  }, [])

  const getPanForZoom = React.useCallback((requestedPan: Pan, targetZoom: number, baseSize?: Size | null): Pan => {
    if (fitMode === 'native') return { x: 0, y: 0 }
    if (fitMode === 'contain') {
      return targetZoom <= 1 ? { x: 0, y: 0 } : requestedPan
    }

    const viewport = viewportRef.current
    const size = baseSize ?? getBaseContentSize()
    if (!viewport || !size) return requestedPan

    const viewportRect = viewport.getBoundingClientRect()
    const availableWidth = Math.max(viewportRect.width - FIT_PADDING, 1)
    const availableHeight = Math.max(viewportRect.height - FIT_PADDING, 1)
    const scaledWidth = size.width * targetZoom
    const scaledHeight = size.height * targetZoom

    return {
      // Keep narrow content centered, but keep wide content's left edge reachable.
      x: scaledWidth <= availableWidth
        ? (availableWidth - scaledWidth) / 2
        : clamp(requestedPan.x, availableWidth - scaledWidth, 0),
      // Documents remain top-aligned when zoomed out. Tall content can still be
      // panned upward without ever leaving an unreachable blank region above it.
      y: scaledHeight <= availableHeight
        ? 0
        : clamp(requestedPan.y, availableHeight - scaledHeight, 0),
    }
  }, [fitMode, getBaseContentSize])

  const setZoomValue = React.useCallback((nextZoom: number) => {
    const clampedZoom = clampZoom(nextZoom, minZoom, maxZoom)
    const baseSize = getBaseContentSize()
    const nextPan = getPanForZoom(panRef.current, clampedZoom, baseSize)
    zoomRef.current = clampedZoom
    setZoomMode(clampedZoom)
    setZoom(clampedZoom)
    setPanValue(nextPan)
  }, [getBaseContentSize, getPanForZoom, maxZoom, minZoom, setPanValue])

  const applyFitToView = React.useCallback(() => {
    const viewport = viewportRef.current
    const content = contentRef.current
    if (!viewport || !content) return

    if (fitMode === 'native' || fitMode === 'contain') {
      hasUserAdjustedRef.current = false
      setZoomMode('fit')
      zoomRef.current = 1
      setZoom(1)
      setPanValue({ x: 0, y: 0 })
      setIsDragging(false)
      isReadyRef.current = true
      setIsReady(true)
      return
    }

    const viewportRect = viewport.getBoundingClientRect()
    const baseSize = getBaseContentSize()
    if (
      viewportRect.width <= 0
      || viewportRect.height <= 0
      || !baseSize
    ) {
      return
    }

    const availableWidth = Math.max(viewportRect.width - FIT_PADDING, 1)
    const availableHeight = Math.max(viewportRect.height - FIT_PADDING, 1)
    const nextZoom = fitMode === 'width'
      ? availableWidth / baseSize.width
      : Math.min(availableWidth / baseSize.width, availableHeight / baseSize.height)
    const clampedZoom = clampZoom(nextZoom, minZoom, maxZoom)
    if (!Number.isFinite(clampedZoom) || clampedZoom <= 0) return

    hasUserAdjustedRef.current = false
    zoomRef.current = clampedZoom
    setZoomMode(clampedZoom)
    setZoom(clampedZoom)
    setPanValue(getPanForZoom({ x: 0, y: 0 }, clampedZoom, baseSize))
    setIsDragging(false)
    isReadyRef.current = true
    setIsReady(true)
  }, [fitMode, getBaseContentSize, getPanForZoom, minZoom, maxZoom, setPanValue])

  React.useLayoutEffect(() => {
    hasUserAdjustedRef.current = false
    setZoomMode('fit')
    zoomRef.current = 1
    setZoom(1)
    setPanValue({ x: 0, y: 0 })
    setIsDragging(false)
    const ready = fitMode === 'native' || fitMode === 'contain'
    isReadyRef.current = ready
    setIsReady(ready)
  }, [fitKey, fitMode, setPanValue])

  React.useLayoutEffect(() => {
    if (fitMode === 'contain') return
    const viewport = viewportRef.current
    const content = contentRef.current
    if (!viewport || !content) return

    const hasPendingImage = (root: HTMLElement) => {
      const images = root.querySelectorAll('img')
      for (const img of images) {
        if (!img.complete || img.naturalWidth === 0) return true
      }
      return false
    }

    const fitNow = () => {
      if (fitMode !== 'native' && hasPendingImage(content)) return
      applyFitToView()
    }

    const scheduleFit = () => {
      if (fitTimerRef.current !== null) {
        window.clearTimeout(fitTimerRef.current)
      }
      if (!isReadyRef.current) {
        fitNow()
        return
      }
      fitTimerRef.current = window.setTimeout(() => {
        fitTimerRef.current = null
        fitNow()
      }, FIT_DEBOUNCE_MS)
    }

    if (typeof ResizeObserver === 'undefined') {
      fitNow()
      return
    }

    const onImageLoad = () => {
      if (!hasUserAdjustedRef.current) fitNow()
    }
    content.addEventListener('load', onImageLoad, true)

    const resizeObserver = new ResizeObserver(() => {
      if (hasUserAdjustedRef.current) {
        setPanValue(getPanForZoom(panRef.current, zoomRef.current))
        if (contentRef.current) contentRef.current.style.transition = ''
        return
      }
      scheduleFit()
    })

    resizeObserver.observe(viewport)
    resizeObserver.observe(content)
    scheduleFit()

    return () => {
      content.removeEventListener('load', onImageLoad, true)
      if (fitTimerRef.current !== null) {
        window.clearTimeout(fitTimerRef.current)
        fitTimerRef.current = null
      }
      resizeObserver.disconnect()
    }
  }, [applyFitToView, fitKey, getPanForZoom, setPanValue])

  const handleWheel = React.useCallback((event: WheelEvent) => {
    if ((!event.ctrlKey && !event.metaKey) || event.deltaY === 0) return

    event.preventDefault()
    const deltaModeFactor = event.deltaMode === 1
      ? 16
      : event.deltaMode === 2
        ? viewportRef.current?.clientHeight ?? 1
        : 1
    const delta = event.deltaY * deltaModeFactor
    hasUserAdjustedRef.current = true
    setZoomValue(zoomRef.current * Math.exp(-delta * 0.0025))
  }, [setZoomValue])

  const handleGestureStart = React.useCallback((event: Event) => {
    event.preventDefault()
    gestureStartZoomRef.current = zoomRef.current
  }, [])

  const handleGestureChange = React.useCallback((event: Event) => {
    event.preventDefault()
    const scale = (event as Event & { scale?: number }).scale
    if (typeof scale !== 'number' || !Number.isFinite(scale) || scale <= 0) return

    hasUserAdjustedRef.current = true
    setZoomValue(gestureStartZoomRef.current * scale)
  }, [setZoomValue])

  const handleGestureEnd = React.useCallback((event: Event) => {
    event.preventDefault()
  }, [])

  React.useEffect(() => {
    const viewport = viewportRef.current
    if (!viewport) return

    const gestureOptions = { passive: false }
    viewport.addEventListener('wheel', handleWheel, gestureOptions)
    viewport.addEventListener('gesturestart', handleGestureStart, gestureOptions)
    viewport.addEventListener('gesturechange', handleGestureChange, gestureOptions)
    viewport.addEventListener('gestureend', handleGestureEnd, gestureOptions)

    return () => {
      viewport.removeEventListener('wheel', handleWheel)
      viewport.removeEventListener('gesturestart', handleGestureStart)
      viewport.removeEventListener('gesturechange', handleGestureChange)
      viewport.removeEventListener('gestureend', handleGestureEnd)
    }
  }, [handleGestureChange, handleGestureEnd, handleGestureStart, handleWheel])

  React.useEffect(() => {
    if (!contentRef.current) return
    panRef.current = pan
    zoomRef.current = zoom
    contentRef.current.style.transformOrigin = fitMode === 'contain' ? 'center center' : 'top left'
    applyTransform(contentRef.current, pan, zoom)
  }, [fitMode, pan, zoom])

  const handlePointerDown = React.useCallback((event: React.PointerEvent<HTMLDivElement>) => {
    const target = event.target as HTMLElement | null
    if (target?.closest('button, a, input, select, textarea, [role="button"], [data-no-drag]')) {
      return
    }
    if (event.pointerType === 'mouse' && event.button !== 0) return
    event.preventDefault()
    dragStartRef.current = {
      x: event.clientX,
      y: event.clientY,
      panX: panRef.current.x,
      panY: panRef.current.y,
    }
    isDraggingRef.current = true
    setIsDragging(true)
    event.currentTarget.setPointerCapture?.(event.pointerId)
    if (contentRef.current) contentRef.current.style.transition = 'none'
  }, [])

  const handlePointerMove = React.useCallback((event: React.PointerEvent<HTMLDivElement>) => {
    if (!isDraggingRef.current || !contentRef.current) return

    const requestedPan = {
      x: dragStartRef.current.panX + event.clientX - dragStartRef.current.x,
      y: dragStartRef.current.panY + event.clientY - dragStartRef.current.y,
    }
    const nextPan = getPanForZoom(requestedPan, zoomRef.current)
    panRef.current = nextPan
    applyTransform(contentRef.current, nextPan, zoomRef.current)
  }, [getPanForZoom])

  const handlePointerUp = React.useCallback((event: React.PointerEvent<HTMLDivElement>) => {
    if (!isDraggingRef.current) return

    const requestedPan = {
      x: dragStartRef.current.panX + event.clientX - dragStartRef.current.x,
      y: dragStartRef.current.panY + event.clientY - dragStartRef.current.y,
    }
    const nextPan = getPanForZoom(requestedPan, zoomRef.current)
    isDraggingRef.current = false
    setPanValue(nextPan)
    setIsDragging(false)
    hasUserAdjustedRef.current = true
    event.currentTarget.releasePointerCapture?.(event.pointerId)
    if (contentRef.current) contentRef.current.style.transition = ''
  }, [getPanForZoom, setPanValue])

    const contentClass = [
    fitMode === 'native' || fitMode === 'contain' ? 'h-full w-full' : 'w-max',
    fitMode === 'contain'
      ? 'flex items-center justify-center origin-center will-change-transform'
      : 'origin-top-left will-change-transform',
    !isReady && 'opacity-0 pointer-events-none',
    contentClassName,
  ].filter(Boolean).join(' ')
  const roundedZoom = Math.round(zoom * 100)
  const zoomOptions = (ZOOM_OPTIONS as readonly number[]).includes(roundedZoom)
    ? [...ZOOM_OPTIONS]
    : [...ZOOM_OPTIONS, roundedZoom].sort((left, right) => left - right)

  return (
    <div className={`flex h-full min-h-0 flex-col overflow-hidden bg-background ${className || ''}`} data-preview-zoom-viewport>
      <div
        data-slot="file-preview-zoom-controls"
        className="flex min-h-12 items-center justify-end gap-1 border-b bg-background px-3 py-2"
      >
        <Tooltip>
          <TooltipTrigger
            render={
              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                className="cursor-pointer"
                aria-label={labels.zoomOut}
                disabled={zoom <= minZoom}
                onClick={() => {
                  hasUserAdjustedRef.current = true
                  setZoomValue(zoomRef.current - zoomStep)
                }}
              >
                <CircleMinus className="size-4" aria-hidden="true" />
              </Button>
            }
          />
          <TooltipContent>{labels.zoomOut}</TooltipContent>
        </Tooltip>
        <Select
          value={zoomMode === 'fit' ? 'fit' : String(roundedZoom)}
          onValueChange={value => {
            if (value === 'fit') {
              applyFitToView()
              return
            }
            hasUserAdjustedRef.current = true
            setZoomValue(Number(value) / 100)
          }}
        >
          <SelectTrigger
            size="sm"
            className="w-[104px] min-w-[104px]"
            aria-label={labels.zoomLevel ?? 'Zoom level'}
          >
            <SelectValue>
              {zoomMode === 'fit' ? labels.fitToView : `${roundedZoom}%`}
            </SelectValue>
          </SelectTrigger>
          <SelectContent align="end" alignItemWithTrigger={false}>
            <SelectItem value="fit">{labels.fitToView}</SelectItem>
            {zoomOptions.map(value => (
              <SelectItem key={value} value={String(value)}>
                {value}%
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Tooltip>
          <TooltipTrigger
            render={
              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                className="cursor-pointer"
                aria-label={labels.zoomIn}
                disabled={zoom >= maxZoom}
                onClick={() => {
                  hasUserAdjustedRef.current = true
                  setZoomValue(zoomRef.current + zoomStep)
                }}
              >
                <CirclePlus className="size-4" aria-hidden="true" />
              </Button>
            }
          />
          <TooltipContent>{labels.zoomIn}</TooltipContent>
        </Tooltip>
        {toolbarExtra}
        <Tooltip>
          <TooltipTrigger
            render={
              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                className="cursor-pointer"
                aria-label={labels.fitToView}
                onClick={applyFitToView}
              >
                <Expand className="size-4" aria-hidden="true" />
              </Button>
            }
          />
          <TooltipContent>{labels.fitToView}</TooltipContent>
        </Tooltip>
      </div>
      <div className="relative min-h-0 flex-1">
        <div
          ref={viewportRef}
          className={`flex h-full min-h-0 p-6 select-none ${
            fitMode === 'contain'
              ? 'items-center justify-center overflow-hidden'
              : 'items-start justify-start overflow-auto'
          } ${
            fitMode === 'contain' && zoom <= 1
              ? 'cursor-default'
              : isDragging
                ? 'cursor-grabbing'
                : 'cursor-grab'
          }`}
          data-preview-zoom-scroll-area
          onPointerDown={handlePointerDown}
          onPointerMove={handlePointerMove}
          onPointerUp={handlePointerUp}
          onPointerCancel={handlePointerUp}
          onDoubleClick={() => {
            if (fitMode !== 'contain') return
            hasUserAdjustedRef.current = true
            if (zoomRef.current > 1) {
              applyFitToView()
            } else {
              setZoomValue(2)
            }
          }}
        >
          <div
            ref={contentRef}
            className={contentClass}
            data-preview-zoom-content
            style={{
              transformOrigin: fitMode === 'contain' ? 'center center' : 'top left',
              transform: `translate(${pan.x}px, ${pan.y}px) scale(${zoom})`,
            }}
          >
            {children}
          </div>
        </div>
        {isResizing && <div className="pointer-events-none absolute inset-0 bg-background/20" aria-hidden="true" />}
      </div>
    </div>
  )
}
