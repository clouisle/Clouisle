import * as React from 'react'

let baseTitle = 'Clouisle'
let baseDescription = 'Clouisle - Admin'
let activeTitle: string | null = null
let activeDescription: string | null = null

function applyDescription(description: string | null) {
  if (typeof document === 'undefined' || !description) return
  let meta = document.querySelector('meta[name="description"]')
  if (!meta) {
    meta = document.createElement('meta')
    meta.setAttribute('name', 'description')
    document.head.appendChild(meta)
  }
  meta.setAttribute('content', description)
}

/**
 * Site settings own the fallback tab metadata. Route-level metadata takes
 * precedence until it unmounts, so late settings never overwrite a page and
 * leaving a page restores the site title and description.
 */
export function setBaseDocumentMetadata(title: string, description?: string) {
  baseTitle = title
  if (description) baseDescription = description
  if (activeTitle === null && activeDescription === null) {
    if (typeof document !== 'undefined') document.title = title
    applyDescription(baseDescription)
  }
}

export function useDocumentMetadata({
  title,
  description,
}: {
  title?: string
  description?: string
}) {
  React.useEffect(() => {
    if ((!title && !description) || typeof document === 'undefined') return
    if (title) {
      activeTitle = title
      document.title = title
    }
    if (description) {
      activeDescription = description
      applyDescription(description)
    }

    return () => {
      if (activeTitle === title) activeTitle = null
      if (activeDescription === description) activeDescription = null
      if (activeTitle === null && activeDescription === null) {
        document.title = baseTitle
        applyDescription(baseDescription)
      }
    }
  }, [title, description])
}
