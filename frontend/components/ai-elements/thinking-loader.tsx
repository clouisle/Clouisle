'use client'

import * as React from 'react'

import { cn } from '@/lib/utils'

export interface ThinkingLoaderProps extends React.SVGProps<SVGSVGElement> {
  /** Animation speed multiplier; the base cycle is 2.8s at 0.5. */
  speed?: number
  /** Animate while a trace is running; completed traces show the finished drawing. */
  active?: boolean
}

/**
 * Circuit-draw loader used for the outer chain-of-thought header.
 *
 * The strokes are measured with `pathLength={100}` so the same dash keyframes
 * draw every branch regardless of its real geometric length. Styles and
 * keyframes live in `app/globals.css` (`.thinking-loader`), so mounting many
 * headers does not duplicate a `<style>` block per instance.
 */
export function ThinkingLoader({
  className,
  speed = 0.5,
  active = true,
  style,
  ...props
}: ThinkingLoaderProps) {
  // Crop to the drawing (the source leaves ~20% padding on each side), so the
  // circuit fills the 16px trace-icon slot instead of looking tiny.
  return (
    <svg
      {...props}
      className={cn('thinking-loader', !active && 'is-static', className)}
      viewBox="36.5 36.5 127 127"
      fill="none"
      aria-hidden="true"
      focusable="false"
      style={{ '--tl-speed': speed, ...style } as React.CSSProperties}
    >
      {/* Up (Sector 0) */}
      <g className="sector sector-0">
        <line className="core" x1="100" y1="100" x2="100" y2="55" pathLength={100} />
        <path className="blade" d="M 100 82 L 87 69 L 87 43 L 91 43 L 100 52 L 100 82" pathLength={100} />
        <path className="circuit-line" d="M 100 82 L 113 69 L 113 55" pathLength={100} />
        <rect className="dot dot-1" x="110.75" y="46.75" width="4.5" height="4.5" rx="0.6" />
        <rect className="dot dot-2" x="110.75" y="40.75" width="4.5" height="4.5" rx="0.6" />
      </g>

      {/* Upper right diagonal (Sector 1) */}
      <g className="sector sector-1">
        <line className="diag-branch" x1="100" y1="100" x2="126" y2="74" pathLength={100} />
        <circle className="node-circle" cx="131" cy="69" r="5.5" />
      </g>

      {/* Right (Sector 2) */}
      <g className="sector sector-2">
        <line className="core" x1="100" y1="100" x2="145" y2="100" pathLength={100} />
        <path className="blade" d="M 118 100 L 131 113 L 157 113 L 144 100 L 118 100" pathLength={100} />
        <path className="triangle" d="M 123 100 L 133 84 L 143 100" pathLength={100} />
      </g>

      {/* Lower right diagonal (Sector 3) */}
      <g className="sector sector-3">
        <line className="diag-branch" x1="100" y1="100" x2="126" y2="126" pathLength={100} />
        <circle className="node-circle" cx="131" cy="131" r="5.5" />
      </g>

      {/* Down (Sector 4) */}
      <g className="sector sector-4">
        <line className="core" x1="100" y1="100" x2="100" y2="145" pathLength={100} />
        <path className="blade" d="M 100 118 L 113 131 L 113 157 L 100 144 L 100 118" pathLength={100} />
        <path className="circuit-line" d="M 100 118 L 87 131 L 87 144" pathLength={100} />
        <circle className="node-circle" cx="87" cy="150" r="5.5" />
      </g>

      {/* Lower left diagonal (Sector 5) */}
      <g className="sector sector-5">
        <line className="diag-branch" x1="100" y1="100" x2="74" y2="126" pathLength={100} />
        <circle className="node-circle" cx="69" cy="131" r="5.5" />
      </g>

      {/* Left (Sector 6) */}
      <g className="sector sector-6">
        <line className="core" x1="100" y1="100" x2="55" y2="100" pathLength={100} />
        <path className="blade" d="M 82 100 L 69 113 L 43 113 L 56 100 L 82 100" pathLength={100} />
        <path className="circuit-line" d="M 82 100 L 69 87 L 55 87" pathLength={100} />
        <rect className="dot dot-1" x="46.75" y="84.75" width="4.5" height="4.5" rx="0.6" />
        <rect className="dot dot-2" x="40.75" y="84.75" width="4.5" height="4.5" rx="0.6" />
      </g>

      {/* Upper left diagonal (Sector 7) */}
      <g className="sector sector-7">
        <line className="diag-branch" x1="100" y1="100" x2="74" y2="74" pathLength={100} />
        <circle className="node-circle" cx="69" cy="69" r="5.5" />
      </g>
    </svg>
  )
}

ThinkingLoader.displayName = 'ThinkingLoader'
