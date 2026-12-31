/**
 * Normalize a `parentOrigin` query parameter into an http(s) origin.
 *
 * Returns an empty string for missing, malformed, or non-http(s) values so
 * callers fail closed on postMessage origin checks instead of trusting a
 * loosely parsed string.
 */
export function normalizeParentOrigin(
  value: string | null | undefined,
): string {
  if (!value) return ''
  try {
    const url = new URL(value)
    if (url.protocol !== 'http:' && url.protocol !== 'https:') return ''
    return url.origin
  } catch {
    return ''
  }
}
