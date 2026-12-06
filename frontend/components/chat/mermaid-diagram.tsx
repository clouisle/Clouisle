'use client'

import * as React from 'react'
import { Loader2 } from 'lucide-react'
import { useTheme } from 'next-themes'
import { useTranslations } from '@/lib/i18n'
import { cn } from '@/lib/utils'
import {
  getMermaidRenderErrorMessage,
  renderMermaidSvg,
  type MermaidTheme,
} from '@/lib/mermaid'

interface InlineMermaidDiagramProps {
  code: string
  onOpen?: () => void
  className?: string
}

/**
 * Render a Mermaid diagram only once it scrolls near the viewport.
 *
 * Chat history can contain many diagrams; eagerly rendering every block both
 * loads the renderer early and blocks on layout for content the user cannot
 * see. The one-way latch keeps the diagram mounted after its first reveal.
 */
export function InlineMermaidDiagram({
  code,
  onOpen,
  className,
}: InlineMermaidDiagramProps) {
  const t = useTranslations('chat.message')
  const { resolvedTheme } = useTheme()
  const theme: MermaidTheme = resolvedTheme === 'dark' ? 'dark' : 'default'
  const containerRef = React.useRef<HTMLDivElement>(null)
  const [isVisible, setIsVisible] = React.useState(false)
  const [svg, setSvg] = React.useState('')
  const [error, setError] = React.useState<string | null>(null)

  React.useEffect(() => {
    const element = containerRef.current
    if (!element || isVisible) return
    if (typeof IntersectionObserver === 'undefined') {
      setIsVisible(true)
      return
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          setIsVisible(true)
          observer.disconnect()
        }
      },
      { rootMargin: '200px' }
    )
    observer.observe(element)
    return () => observer.disconnect()
  }, [isVisible])

  React.useEffect(() => {
    if (!isVisible) return
    let cancelled = false
    setSvg('')
    setError(null)
    void renderMermaidSvg(code, theme)
      .then((rendered) => {
        if (!cancelled) setSvg(rendered)
      })
      .catch((renderError: unknown) => {
        if (!cancelled) {
          setError(getMermaidRenderErrorMessage(renderError, t('mermaidRenderFailed')))
        }
      })
    return () => {
      cancelled = true
    }
  }, [code, isVisible, t, theme])

  const isLoading = isVisible && !svg && !error

  return (
    <div
      ref={containerRef}
      className={cn('relative', className)}
      data-mermaid-diagram
      aria-busy={isLoading}
    >
      {!isVisible ? (
        <div className="h-40 animate-pulse rounded-md bg-muted/40" aria-hidden="true" />
      ) : error ? (
        <p className="p-4 text-xs text-destructive">{error}</p>
      ) : isLoading ? (
        <div className="flex h-40 items-center justify-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin" />
          {t('mermaidRendering')}
        </div>
      ) : (
        <div
          className={cn(
            'max-h-[420px] overflow-auto p-4 [&_svg]:mx-auto [&_svg]:h-auto [&_svg]:max-w-full',
            onOpen && 'cursor-zoom-in'
          )}
          onClick={onOpen}
          dangerouslySetInnerHTML={{ __html: svg }}
        />
      )}
    </div>
  )
}
