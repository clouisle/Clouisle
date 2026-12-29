'use client'

import * as React from 'react'
import { ColslandBall, type ColslandOrbState } from '@/components/layout/colsland-ball'

export function BotPortrait({ src, state }: { src: string | null; state: ColslandOrbState }) {
  const [failedImage, setFailedImage] = React.useState<string | null>(null)

  if (!src || src === failedImage) return <ColslandBall state={state} />

  return (
    <img
      src={src}
      alt=""
      className="block size-full rounded-full object-cover ring-1 ring-border"
      onError={() => setFailedImage(src)}
    />
  )
}
