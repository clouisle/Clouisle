'use client'

import * as React from 'react'
import { createPortal } from 'react-dom'
import { useTranslations } from '@/lib/i18n'
import { X, ZoomIn, ZoomOut, RotateCw, Download, MessageSquareText, ChevronUp } from 'lucide-react'
import { toast } from 'sonner'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { downloadAuthenticatedAsset, useAuthenticatedAssetToken } from './authenticated-asset'
import { AuthenticatedImage, AuthenticatedVideo } from './authenticated-media'

interface ImageLightboxProps {
  src: string
  alt?: string
  isOpen: boolean
  onClose: () => void
}

export function ImageLightbox({ src, alt, isOpen, onClose }: ImageLightboxProps) {
  const t = useTranslations('chat.lightbox')
  const assetToken = useAuthenticatedAssetToken()
  const [scale, setScale] = React.useState(1)
  const [rotation, setRotation] = React.useState(0)
  const [position, setPosition] = React.useState({ x: 0, y: 0 })
  const [isDragging, setIsDragging] = React.useState(false)
  const [dragStart, setDragStart] = React.useState({ x: 0, y: 0 })
  const [showPrompt, setShowPrompt] = React.useState(false)
  const containerRef = React.useRef<HTMLDivElement>(null)

  // Define handlers before useEffect that uses them
  const handleZoomIn = React.useCallback(() => {
    setScale((prev) => Math.min(prev + 0.25, 4))
  }, [])

  const handleZoomOut = React.useCallback(() => {
    setScale((prev) => Math.max(prev - 0.25, 0.5))
  }, [])

  const handleRotate = React.useCallback(() => {
    setRotation((prev) => (prev + 90) % 360)
  }, [])

  // Reset state when closed
  React.useEffect(() => {
    if (!isOpen) {
      setScale(1)
      setRotation(0)
      setPosition({ x: 0, y: 0 })
      setShowPrompt(false)
    }
  }, [isOpen])

  // Handle escape key
  React.useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (!isOpen) return

      switch (e.key) {
        case 'Escape':
          onClose()
          break
        case '+':
        case '=':
          handleZoomIn()
          break
        case '-':
          handleZoomOut()
          break
        case 'r':
          handleRotate()
          break
      }
    }

    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [isOpen, onClose, handleZoomIn, handleZoomOut, handleRotate])

  // Prevent body scroll when open
  React.useEffect(() => {
    if (isOpen) {
      document.body.style.overflow = 'hidden'
    } else {
      document.body.style.overflow = ''
    }
    return () => {
      document.body.style.overflow = ''
    }
  }, [isOpen])

  const handleDownload = async () => {
    try {
      await downloadAuthenticatedAsset(src, alt || 'image', assetToken)
    } catch (err) {
      console.error('Failed to download image:', err)
      toast.error(t('downloadFailed'))
    }
  }

  const handleMouseDown = (e: React.MouseEvent) => {
    if (scale > 1) {
      setIsDragging(true)
      setDragStart({ x: e.clientX - position.x, y: e.clientY - position.y })
    }
  }

  const handleMouseMove = (e: React.MouseEvent) => {
    if (isDragging && scale > 1) {
      setPosition({
        x: e.clientX - dragStart.x,
        y: e.clientY - dragStart.y,
      })
    }
  }

  const handleMouseUp = () => {
    setIsDragging(false)
  }

  const handleWheel = (e: React.WheelEvent) => {
    e.preventDefault()
    const delta = e.deltaY > 0 ? -0.1 : 0.1
    setScale((prev) => Math.min(Math.max(prev + delta, 0.5), 4))
  }

  const handleBackdropClick = (e: React.MouseEvent) => {
    if (e.target === containerRef.current) {
      onClose()
    }
  }

  if (!isOpen) return null

  return createPortal(
    <div
      ref={containerRef}
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/90 backdrop-blur-sm"
      onClick={handleBackdropClick}
      onMouseMove={handleMouseMove}
      onMouseUp={handleMouseUp}
      onMouseLeave={handleMouseUp}
    >
      {/* Controls */}
      <div className="absolute top-4 right-4 flex items-start gap-2 z-10">
        {alt && (
          <div className="flex flex-col items-end gap-2 max-w-[min(28rem,calc(100vw-2rem))]">
            <Tooltip>
              <TooltipTrigger
                onClick={() => setShowPrompt((prev) => !prev)}
                render={
                  <Button
                    variant="ghost"
                    size="sm"
                    className="h-10 rounded-full bg-white/10 px-3 text-white hover:bg-white/20"
                  >
                    <MessageSquareText className="h-4 w-4" />
                    <span className="ml-2">{showPrompt ? t('hidePrompt') : t('showPrompt')}</span>
                    <ChevronUp className={cn('ml-2 h-4 w-4 transition-transform', !showPrompt && 'rotate-180')} />
                  </Button>
                }
              />
              <TooltipContent>{showPrompt ? t('hidePrompt') : t('showPrompt')}</TooltipContent>
            </Tooltip>
            {showPrompt && (
              <div className="max-h-48 overflow-y-auto rounded-2xl bg-black/65 px-4 py-3 text-sm leading-6 text-white shadow-lg backdrop-blur-sm">
                {alt}
              </div>
            )}
          </div>
        )}
        <Tooltip>
          <TooltipTrigger
            onClick={handleZoomOut}
            render={
              <Button variant="ghost" size="icon" className="h-10 w-10 rounded-full bg-white/10 text-white hover:bg-white/20" aria-label={t('zoomOut')}>
                <ZoomOut className="h-5 w-5" />
              </Button>
            }
          />
          <TooltipContent>{t('zoomOut')}</TooltipContent>
        </Tooltip>
        <span className="text-white text-sm min-w-15 text-center pt-2">
          {Math.round(scale * 100)}%
        </span>
        <Tooltip>
          <TooltipTrigger
            onClick={handleZoomIn}
            render={
              <Button variant="ghost" size="icon" className="h-10 w-10 rounded-full bg-white/10 text-white hover:bg-white/20" aria-label={t('zoomIn')}>
                <ZoomIn className="h-5 w-5" />
              </Button>
            }
          />
          <TooltipContent>{t('zoomIn')}</TooltipContent>
        </Tooltip>
        <Tooltip>
          <TooltipTrigger
            onClick={handleRotate}
            render={
              <Button variant="ghost" size="icon" className="h-10 w-10 rounded-full bg-white/10 text-white hover:bg-white/20" aria-label={t('rotate')}>
                <RotateCw className="h-5 w-5" />
              </Button>
            }
          />
          <TooltipContent>{t('rotate')}</TooltipContent>
        </Tooltip>
        <Tooltip>
          <TooltipTrigger
            onClick={handleDownload}
            render={
              <Button variant="ghost" size="icon" className="h-10 w-10 rounded-full bg-white/10 text-white hover:bg-white/20" aria-label={t('download')}>
                <Download className="h-5 w-5" />
              </Button>
            }
          />
          <TooltipContent>{t('download')}</TooltipContent>
        </Tooltip>
        <Tooltip>
          <TooltipTrigger
            onClick={onClose}
            render={
              <Button variant="ghost" size="icon" className="h-10 w-10 rounded-full bg-white/10 text-white hover:bg-white/20" aria-label={t('close')}>
                <X className="h-5 w-5" />
              </Button>
            }
          />
          <TooltipContent>{t('close')}</TooltipContent>
        </Tooltip>
      </div>

      {/* Image */}
      <div
        className={cn(
          'relative max-w-[90vw] max-h-[90vh] select-none',
          scale > 1 ? 'cursor-grab' : 'cursor-zoom-in',
          isDragging && 'cursor-grabbing'
        )}
        onMouseDown={handleMouseDown}
        onWheel={handleWheel}
        onClick={(e) => {
          e.stopPropagation()
          if (scale === 1) handleZoomIn()
        }}
      >
        <AuthenticatedImage
          src={src}
          alt={alt || 'Preview'}
          className="max-w-full max-h-[90vh] object-contain transition-transform duration-200"
          style={{
            transform: `translate(${position.x}px, ${position.y}px) scale(${scale}) rotate(${rotation}deg)`,
            transformOrigin: 'center center',
          }}
          draggable={false}
        />
      </div>

    </div>,
    document.body
  )
}

interface VideoLightboxProps {
  src: string
  isOpen: boolean
  onClose: () => void
}

export function VideoLightbox({ src, isOpen, onClose }: VideoLightboxProps) {
  const t = useTranslations('chat.lightbox')
  const assetToken = useAuthenticatedAssetToken()

  React.useEffect(() => {
    if (!isOpen) return

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', handleKeyDown)
    document.body.style.overflow = 'hidden'
    return () => {
      window.removeEventListener('keydown', handleKeyDown)
      document.body.style.overflow = ''
    }
  }, [isOpen, onClose])

  if (!isOpen) return null

  return createPortal(
    <div
      role="dialog"
      aria-modal="true"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/90 p-4 backdrop-blur-sm"
      onClick={onClose}
    >
      <div className="absolute right-4 top-4 z-10 flex gap-2">
        <Tooltip>
          <TooltipTrigger
            onClick={(event) => {
              event.stopPropagation()
              void downloadAuthenticatedAsset(src, 'video', assetToken).catch((error) => {
                console.error('Failed to download video:', error)
                toast.error(t('downloadFailed'))
              })
            }}
            render={
              <Button
                variant="ghost"
                size="icon"
                className="h-10 w-10 rounded-full bg-white/10 text-white hover:bg-white/20"
                aria-label={t('download')}
              >
                <Download className="h-5 w-5" />
              </Button>
            }
          />
          <TooltipContent>{t('download')}</TooltipContent>
        </Tooltip>
        <Tooltip>
          <TooltipTrigger
            onClick={(event) => {
              event.stopPropagation()
              onClose()
            }}
            render={
              <Button
                variant="ghost"
                size="icon"
                className="h-10 w-10 rounded-full bg-white/10 text-white hover:bg-white/20"
                aria-label={t('close')}
              >
                <X className="h-5 w-5" />
              </Button>
            }
          />
          <TooltipContent>{t('close')}</TooltipContent>
        </Tooltip>
      </div>
      <AuthenticatedVideo
        src={src}
        controls
        autoPlay
        playsInline
        className="max-h-[90vh] max-w-[92vw] rounded-lg bg-black object-contain"
        onClick={(event) => event.stopPropagation()}
      />
    </div>,
    document.body
  )
}

/**
 * Hook to manage lightbox state
 */
export function useLightbox() {
  const [isOpen, setIsOpen] = React.useState(false)
  const [imageSrc, setImageSrc] = React.useState('')
  const [imageAlt, setImageAlt] = React.useState<string | undefined>()

  const openLightbox = React.useCallback((src: string, alt?: string) => {
    setImageSrc(src)
    setImageAlt(alt)
    setIsOpen(true)
  }, [])

  const closeLightbox = React.useCallback(() => {
    setIsOpen(false)
  }, [])

  return {
    isOpen,
    imageSrc,
    imageAlt,
    openLightbox,
    closeLightbox,
  }
}
