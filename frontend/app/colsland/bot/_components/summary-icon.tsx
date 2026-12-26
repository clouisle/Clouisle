import * as React from 'react'

/** Two bullet rows icon used as the summary panel toggle. */
export function SummaryIcon(props: React.SVGProps<SVGSVGElement>) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      {...props}
    >
      <circle cx="6" cy="7" r="2" />
      <path d="M12 7h8" />
      <circle cx="6" cy="17" r="2" />
      <path d="M12 17h8" />
    </svg>
  )
}
