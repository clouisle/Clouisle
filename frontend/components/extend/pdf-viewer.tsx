"use client"

import * as React from "react"
import { PDFViewer as EmbedPdfViewer, type Viewer } from "@embedpdf/viewer-react"

import {
  resolveEmbedPdfAssetsUrl,
  resolveEmbedPdfEncoderWorkerUrl,
  resolveEmbedPdfWorkerUrl,
} from "@/lib/pdf-thumbnail-utils"
import { cn } from "@/lib/utils"

export type PDFViewerPageOverlayProps = {
  pageNumber: number
  pageWidth: number
  pageHeight: number
  scale: number
  rotation: number
}

export type PDFViewerHandle = {
  scrollToPage: (pageNumber: number, options?: ScrollIntoViewOptions) => void
  scrollToPageArea: (
    pageNumber: number,
    area: {
      top: number
      left?: number
      width?: number
      height?: number
    },
    options?: ScrollToOptions
  ) => void
  getViewportElement: () => HTMLDivElement | null
}

export type PDFViewerScrollAreaViewportResolver = (
  container: HTMLDivElement
) => HTMLDivElement | null

export type PDFViewerZoomLevel = number | "fit-page" | "fit-width" | "automatic"

export type PDFViewerProps = {
  className?: string
  defaultZoom?: PDFViewerZoomLevel
  fileName?: string
  isDark?: boolean
  locale?: string
  resolveScrollAreaViewport?: PDFViewerScrollAreaViewportResolver
  showDownload?: boolean
  showToolbar?: boolean
  showRotateControls?: boolean
  showUpload?: boolean
  src?: string
  toolbarActions?: React.ReactNode
  pageClassName?: (pageNumber: number) => string | undefined
  renderPageOverlay?: (props: PDFViewerPageOverlayProps) => React.ReactNode
  onActivePageChange?: (pageNumber: number) => void
  onDocumentLoadSuccess?: (numPages: number) => void
  onPdfUpload?: (file: File) => void
  onPagePointerDown?: (
    event: React.PointerEvent<HTMLDivElement>,
    pageNumber: number
  ) => void
  onPagePointerMove?: (
    event: React.PointerEvent<HTMLDivElement>,
    pageNumber: number
  ) => void
  onPagePointerUp?: (
    event: React.PointerEvent<HTMLDivElement>,
    pageNumber: number
  ) => void
  onPagePointerCancel?: (
    event: React.PointerEvent<HTMLDivElement>,
    pageNumber: number
  ) => void
}

function normalizeViewerLocale(locale?: string): string {
  if (!locale) return "auto"
  const lower = locale.toLowerCase()
  if (lower === "zh" || lower === "zh-hans" || lower === "zh-cn") return "zh-CN"
  if (lower === "zh-hant" || lower === "zh-tw") return "zh-TW"
  return locale
}

export const PDFViewer = React.forwardRef<PDFViewerHandle, PDFViewerProps>(
  function PDFViewer(
    {
      className,
      isDark,
      locale,
      showDownload = true,
      showUpload = true,
      src,
    },
    ref
  ) {
    const containerRef = React.useRef<HTMLDivElement | null>(null)
    const viewerRef = React.useRef<Viewer | null>(null)

    React.useImperativeHandle(
      ref,
      () => {
        const getStage = () => viewerRef.current?.tryGet("stage") ?? null
        const scrollBehavior = (behavior?: ScrollBehavior) =>
          behavior === "smooth" ? "smooth" : "instant"

        return {
          scrollToPage: (pageNumber, options) => {
            const stage = getStage()
            if (!stage) return
            stage.goToPage(pageNumber - 1, {
              behavior: scrollBehavior(options?.behavior),
            })
          },
          scrollToPageArea: (pageNumber, area, options) => {
            const stage = getStage()
            if (!stage) return
            const pageIndex = pageNumber - 1
            const behavior = scrollBehavior(options?.behavior)
            const pageBox = stage.getPageBox(pageIndex)
            if (!pageBox) {
              stage.goToPage(pageIndex, { behavior })
              return
            }
            const quarterTurned = pageBox.rotation % 180 !== 0
            const pageWidth = (quarterTurned ? pageBox.height : pageBox.width) / pageBox.contentScale
            const pageHeight = (quarterTurned ? pageBox.width : pageBox.height) / pageBox.contentScale
            const x = ((area.left ?? 0) / 100) * pageWidth
            const y = (area.top / 100) * pageHeight
            const width = ((area.width ?? 0) / 100) * pageWidth
            const height = ((area.height ?? 0) / 100) * pageHeight
            stage.reveal(pageIndex, {
              rect: { x, y, width, height },
              align: { x: "start", y: 0.25 },
              zoom: "keep",
              behavior,
            })
          },
          getViewportElement: () => containerRef.current,
        }
      },
      []
    )

    const engineConfig = React.useMemo(
      () => ({
        assetsUrl: resolveEmbedPdfAssetsUrl(),
        worker: resolveEmbedPdfWorkerUrl(),
        encoderWorker: resolveEmbedPdfEncoderWorkerUrl(),
      }),
      []
    )

    const features = React.useMemo(
      () => ({
        "documents.download": showDownload,
        "documents.open": showUpload,
        "documents.tabs": false,
      }),
      [showDownload, showUpload]
    )

    const theme =
      isDark === undefined ? "system" : isDark ? "dark" : "light"

    return (
      <div
        ref={containerRef}
        data-slot="pdf-viewer"
        className={cn("relative h-full w-full overflow-hidden", className)}
      >
        <EmbedPdfViewer
          engine={engineConfig}
          src={src ?? null}
          readOnly
          warnBeforeLeaving={false}
          features={features}
          theme={theme}
          locale={normalizeViewerLocale(locale)}
          className="block h-full w-full"
          onReady={(viewer) => {
            viewerRef.current = viewer
          }}
        />
      </div>
    )
  }
)

PDFViewer.displayName = "PDFViewer"
