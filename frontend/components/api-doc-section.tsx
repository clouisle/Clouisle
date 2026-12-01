import type { ReactNode } from 'react'

export function ApiDocSection({ title, children, collapsible = false }: {
  title: string
  children: ReactNode
  collapsible?: boolean
}) {
  if (!collapsible) {
    return (
      <section className="space-y-3">
        <h3 className="text-lg font-semibold">{title}</h3>
        {children}
      </section>
    )
  }

  return (
    <details className="rounded-lg border">
      <summary className="cursor-pointer rounded-lg px-4 py-3 font-semibold hover:bg-muted/50 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring">
        {title}
      </summary>
      <div className="min-w-0 space-y-3 border-t px-4 py-4">{children}</div>
    </details>
  )
}
