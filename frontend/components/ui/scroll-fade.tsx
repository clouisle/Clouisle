import * as React from "react"

import { cn } from "@/lib/utils"

export type ScrollFadeAxis = "x" | "y" | "both"

const AXIS_CLASS: Record<ScrollFadeAxis, string> = {
  x: "scroll-fade-x",
  y: "scroll-fade-y",
  both: "scroll-fade-xy",
}

/**
 * Returns the scroll-fade utility for the target axis. Use this when the
 * scrolling element is a primitive component, `<pre>`, or another element that
 * cannot be replaced by `<ScrollFade>`.
 */
export function scrollFadeClassName(axis: ScrollFadeAxis = "y"): string {
  return AXIS_CLASS[axis]
}

export interface ScrollFadeProps extends React.ComponentProps<"div"> {
  axis?: ScrollFadeAxis
}

/**
 * Applies edge fades to its own scrolling element based on scroll position.
 * Put the overflow utility (for example `overflow-y-auto`) in `className`.
 * The fade requirement comes from shadcn's scroll-fade utilities; the `both`
 * axis uses the composed `.scroll-fade-xy` utility in `app/globals.css`.
 */
export function ScrollFade({
  axis = "y",
  className,
  ...props
}: ScrollFadeProps) {
  return (
    <div
      data-slot="scroll-fade"
      data-axis={axis}
      className={cn(scrollFadeClassName(axis), className)}
      {...props}
    />
  )
}
