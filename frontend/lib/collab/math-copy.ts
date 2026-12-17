import {
  formatMathMarkdown,
  mathTargetFromElement,
  MATH_BLOCK_TYPE,
  MATH_INLINE_TYPE,
} from './math'

const DOCUMENT_MATH_SELECTOR = '[data-colsland-math]'
const KATEX_TEX_ANNOTATION = 'annotation[encoding="application/x-tex"]'

/** Rewrite rendered math in a cloned fragment back to Markdown source. */
export function replaceMathWithMarkdown(fragment: DocumentFragment): void {
  if (typeof document === 'undefined') return
  for (const math of Array.from(
    fragment.querySelectorAll<HTMLElement>(DOCUMENT_MATH_SELECTOR),
  )) {
    const target = mathTargetFromElement(math)
    if (!target) continue
    math.replaceWith(
      document.createTextNode(formatMathMarkdown(target.type, target.latex)),
    )
  }
  for (const katex of Array.from(
    fragment.querySelectorAll<HTMLElement>('.katex'),
  )) {
    if (katex.closest(DOCUMENT_MATH_SELECTOR)) continue
    const latex = katex.querySelector(KATEX_TEX_ANNOTATION)?.textContent
    if (!latex) continue
    const display = katex.closest('.katex-display') !== null
    katex.replaceWith(
      document.createTextNode(
        formatMathMarkdown(display ? MATH_BLOCK_TYPE : MATH_INLINE_TYPE, latex),
      ),
    )
  }
}

function expandRangeForMath(range: Range, root: ParentNode): Range {
  const expanded = range.cloneRange()
  for (const node of Array.from(
    root.querySelectorAll<HTMLElement>(`${DOCUMENT_MATH_SELECTOR}, .katex`),
  )) {
    if (node.matches('.katex') && node.closest(DOCUMENT_MATH_SELECTOR)) continue
    const target = node.closest<HTMLElement>('.katex-display') ?? node
    if (!range.intersectsNode(target)) continue
    if (target.contains(range.startContainer)) expanded.setStartBefore(target)
    if (target.contains(range.endContainer)) expanded.setEndAfter(target)
  }
  return expanded
}

/** Whether a selection touches any rendered formula within the given root. */
export function rangeContainsMath(range: Range, root: ParentNode): boolean {
  if (typeof document === 'undefined') return false
  for (const node of Array.from(
    root.querySelectorAll<HTMLElement>(`${DOCUMENT_MATH_SELECTOR}, .katex`),
  )) {
    if (node.matches('.katex') && node.closest(DOCUMENT_MATH_SELECTOR)) continue
    if (range.intersectsNode(node)) return true
  }
  return false
}

function fragmentToPlainText(fragment: DocumentFragment): string {
  if (!fragment.firstElementChild) return fragment.textContent ?? ''
  const container = document.createElement('div')
  container.style.position = 'fixed'
  container.style.left = '-99999px'
  container.style.top = '0'
  container.style.whiteSpace = 'pre-wrap'
  container.appendChild(fragment)
  document.body.appendChild(container)
  try {
    return container.innerText ?? container.textContent ?? ''
  } finally {
    container.remove()
  }
}

/** Extract selected text with formulas restored as `$...$` / `$$...$$`. */
export function markdownTextFromRange(range: Range, root: ParentNode): string {
  const expanded = expandRangeForMath(range, root)
  const fragment = expanded.cloneContents()
  replaceMathWithMarkdown(fragment)
  return fragmentToPlainText(fragment)
}
