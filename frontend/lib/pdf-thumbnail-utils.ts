import type { DocumentHandle, LocalEngine } from "@embedpdf/engine"

const EMBEDPDF_ASSETS_PATH = "/embedpdf/"

export function resolveEmbedPdfAssetsUrl() {
  return typeof window === "undefined"
    ? EMBEDPDF_ASSETS_PATH
    : new URL(EMBEDPDF_ASSETS_PATH, window.location.origin).toString()
}

export function resolveEmbedPdfWorkerUrl() {
  return `${resolveEmbedPdfAssetsUrl()}embedpdf-worker.js`
}

export function resolveEmbedPdfEncoderWorkerUrl() {
  return `${resolveEmbedPdfAssetsUrl()}encoder-worker.js`
}

export function resolvePdfiumWasmUrl() {
  return `${resolveEmbedPdfAssetsUrl()}embedpdf.wasm`
}

let sharedEnginePromise: Promise<LocalEngine> | null = null
const pdfDocumentCache = new Map<string, Promise<DocumentHandle>>()
const thumbnailUrlCache = new Map<string, Promise<string | null>>()

export function loadSharedPdfEngine() {
  sharedEnginePromise ??= import("@embedpdf/engine")
    .then(({ localEngine }) =>
      localEngine({
        assetsUrl: resolveEmbedPdfAssetsUrl(),
        worker: resolveEmbedPdfWorkerUrl(),
        encoderWorker: resolveEmbedPdfEncoderWorkerUrl(),
      })
    )
    .catch((error: unknown) => {
      sharedEnginePromise = null
      throw error
    })

  return sharedEnginePromise
}

export async function loadPdfDocument(url: string) {
  let documentPromise = pdfDocumentCache.get(url)

  if (!documentPromise) {
    documentPromise = Promise.all([
      loadSharedPdfEngine(),
      fetch(url).then(async (response) => {
        if (!response.ok) {
          throw new Error(`Failed to fetch PDF (${response.status}): ${url}`)
        }
        return new Uint8Array(await response.arrayBuffer())
      }),
    ])
      .then(([engine, bytes]) =>
        engine.open({ kind: "bytes", bytes, id: url })
      )
      .catch((error: unknown) => {
        pdfDocumentCache.delete(url)
        throw error
      })
    pdfDocumentCache.set(url, documentPromise)
  }

  return documentPromise
}

export async function getPdfPageCount(url: string) {
  const document = await loadPdfDocument(url)
  return (await document.pages.list()).pageCount
}

export function renderPdfThumbnailUrl({
  dpr = typeof window === "undefined" ? 1 : window.devicePixelRatio || 1,
  pageIndex,
  url,
  width,
}: {
  dpr?: number
  pageIndex: number
  url: string
  width: number
}) {
  const cacheKey = `${url}#${pageIndex}@${width}x${dpr}`
  let thumbnailPromise = thumbnailUrlCache.get(cacheKey)

  if (!thumbnailPromise) {
    thumbnailPromise = (async () => {
      const document = await loadPdfDocument(url)
      const { pages } = await document.pages.list()
      const page = pages[pageIndex]

      if (!page) return null

      const rendered = await document.page(page.ref).render.image({
        format: "png",
        includeAnnotations: true,
        viewport: {
          kind: "scale",
          scale: (width / page.size.width) * dpr,
        },
      })

      if (rendered.source.kind === "url") {
        return rendered.source.url
      }

      const blob = new Blob([new Uint8Array(rendered.source.bytes)], {
        type: rendered.mimeType,
      })

      return URL.createObjectURL(blob)
    })()
    thumbnailUrlCache.set(cacheKey, thumbnailPromise)
  }

  return thumbnailPromise
}
