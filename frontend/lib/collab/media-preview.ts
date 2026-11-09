export interface MediaOpenRequest {
  url: string
  name: string
  mime: string
  assetId: string
}

let listener: ((request: MediaOpenRequest) => void) | null = null

export function setMediaOpenListener(
  next: ((request: MediaOpenRequest) => void) | null,
): void {
  listener = next
}

export function requestMediaOpen(request: MediaOpenRequest): void {
  listener?.(request)
}
