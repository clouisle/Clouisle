"use client"

import * as React from "react"
import { PDFViewer as EmbedPdfViewer } from "@embedpdf/viewer-react"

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

    React.useImperativeHandle(
      ref,
      () => ({
        scrollToPage: () => {},
        scrollToPageArea: () => {},
        getViewportElement: () => containerRef.current,
      }),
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
        />
      </div>
    )
  }
)

PDFViewer.displayName = "PDFViewer"
