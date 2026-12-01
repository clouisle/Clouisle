import type { ReactNode } from 'react'
import { useContext } from 'react'
import { ApiDocSelection } from './api-doc-layout'

export function ApiDocSection({ title, children, navigable = false, heading = true }: {
  title: string
  children: ReactNode
  navigable?: boolean
  heading?: boolean
}) {
  const selection = useContext(ApiDocSelection)
  return (
    <section hidden={navigable && selection !== null && selection !== title} className="space-y-3">
      {heading && <h3 className="text-lg font-semibold">{title}</h3>}
      {children}
    </section>
  )
}
