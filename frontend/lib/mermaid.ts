import type { Mermaid, MermaidConfig } from 'mermaid'

export type MermaidTheme = NonNullable<MermaidConfig['theme']>

let mermaidModulePromise: Promise<{ default: Mermaid }> | null = null
let renderQueue: Promise<unknown> = Promise.resolve()
let renderSequence = 0

const svgCache = new Map<string, string>()
const MAX_CACHE_ENTRIES = 50

/** Clear cached diagrams; intended for tests. */
export function clearMermaidCache() {
  svgCache.clear()
}

export function getMermaidRenderErrorMessage(error: unknown, fallback: string) {
  return error instanceof Error ? error.message : fallback
}

/**
 * Render Mermaid once per distinct (theme, code) pair.
 *
 * `mermaid.initialize` is global, so renders are serialized to keep theme and
 * security configuration from racing when a page shows several diagrams.
 */
export async function renderMermaidSvg(
  code: string,
  theme: MermaidTheme
): Promise<string> {
  const cacheKey = `${theme}\u0000${code}`
  const cached = svgCache.get(cacheKey)
  if (cached) return cached

  const run = renderQueue.then(async () => {
    mermaidModulePromise ??= import('mermaid').catch((error: unknown) => {
      mermaidModulePromise = null
      throw error
    })
    const { default: mermaid } = await mermaidModulePromise
    mermaid.initialize({
      startOnLoad: false,
      securityLevel: 'strict',
      theme,
    })
    renderSequence += 1
    const { svg } = await mermaid.render(`mermaid-${renderSequence}`, code)
    return svg
  })
  renderQueue = run.catch(() => undefined)

  const svg = await run
  if (svgCache.size >= MAX_CACHE_ENTRIES) {
    const oldest = svgCache.keys().next().value
    if (oldest) svgCache.delete(oldest)
  }
  svgCache.set(cacheKey, svg)
  return svg
}
