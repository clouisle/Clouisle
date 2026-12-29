'use client'

import * as React from 'react'
import { ChevronRight } from 'lucide-react'
import { scrollFadeClassName } from '@/components/ui/scroll-fade'
import { useTranslations } from '@/lib/i18n'
import { cn } from '@/lib/utils'

export function UserMessageText({ text }: { text: string }) {
  const t = useTranslations('chat.message')
  const contentId = React.useId()
  const viewportRef = React.useRef<HTMLDivElement>(null)
  const contentRef = React.useRef<HTMLDivElement>(null)
  const [expanded, setExpanded] = React.useState(false)
  const [hasOverflow, setHasOverflow] = React.useState(false)

  React.useLayoutEffect(() => {
    const viewport = viewportRef.current
    const content = contentRef.current
    if (expanded || !viewport || !content) return

    const measure = () => setHasOverflow(content.offsetHeight > viewport.clientHeight)
    measure()

    if (typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(measure)
    observer.observe(viewport)
    observer.observe(content)
    return () => observer.disconnect()
  }, [expanded, text])

  return (
    <div className="min-w-0">
      <div
        id={contentId}
        ref={viewportRef}
        className={cn(
          !expanded && 'max-h-[6lh] overflow-clip',
          hasOverflow && !expanded && scrollFadeClassName(),
          hasOverflow && !expanded && '[--scroll-fade-mask:linear-gradient(to_bottom,black_calc(100%_-_1lh),transparent)]',
        )}
      >
        <div ref={contentRef} className="wrap-anywhere whitespace-pre-wrap">{text}</div>
      </div>
      {hasOverflow && (
        <button
          type="button"
          aria-label={t(expanded ? 'collapseUserMessage' : 'expandUserMessage')}
          aria-controls={contentId}
          aria-expanded={expanded}
          onClick={() => setExpanded(!expanded)}
          className="relative mx-auto flex h-4 w-11 cursor-pointer items-center justify-center rounded-sm focus-visible:outline-2 focus-visible:outline-offset-2 pointer-coarse:after:absolute pointer-coarse:after:inset-x-0 pointer-coarse:after:-bottom-1 pointer-coarse:after:h-11"
        >
          <ChevronRight className={cn('size-4', expanded ? '-rotate-90' : 'rotate-90')} aria-hidden="true" />
        </button>
      )}
    </div>
  )
}
