'use client'

import * as React from 'react'
import {
  Link as RouterLink,
  useInRouterContext,
  type LinkProps as RouterLinkProps,
} from 'react-router-dom'

type HrefObject = {
  pathname?: string | null
  search?: string | null
  hash?: string | null
}

export type Href = string | HrefObject

export interface LinkProps extends Omit<RouterLinkProps, 'to' | 'replace'> {
  href: Href
  replace?: boolean
  scroll?: boolean
}

function hrefToString(href: Href): string {
  if (typeof href === 'string') return href

  const pathname = href.pathname ?? ''
  const search = href.search && href.search !== '?' ? href.search : ''
  const hash = href.hash && href.hash !== '#' ? href.hash : ''
  return `${pathname}${search}${hash}`
}

/**
 * Next.js-compatible link backed by React Router. Accepts `href` (like the
 * existing call sites) and forwards anchor props unchanged.
 */
const Link = React.forwardRef<HTMLAnchorElement, LinkProps>(function Link(
  {
    href,
    replace,
    scroll,
    ...props
  },
  ref,
) {
  const inRouter = useInRouterContext()
  const to = hrefToString(href)

  // Component tests and standalone previews render links without a router;
  // production always provides one.
  if (!inRouter) {
    return <a ref={ref} href={to} {...props} />
  }

  return (
    <RouterLink
      ref={ref}
      to={to}
      replace={replace}
      preventScrollReset={scroll === false}
      {...props}
    />
  )
})

export default Link
