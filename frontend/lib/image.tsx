'use client'

import * as React from 'react'

type ImageSource = string | { src: string }

export interface ImageProps extends Omit<React.ImgHTMLAttributes<HTMLImageElement>, 'src'> {
  src: ImageSource
  alt: string
  fill?: boolean
  width?: number | string
  height?: number | string
  unoptimized?: boolean
  priority?: boolean
  quality?: number | string
  placeholder?: string
  blurDataURL?: string
  loader?: unknown
  onLoadingComplete?: (image: HTMLImageElement) => void
}

function resolveSrc(src: ImageSource): string {
  return typeof src === 'string' ? src : src.src
}

/**
 * Next.js image replacement. The application already ran with
 * `images.unoptimized` enabled, so a plain `<img>` preserves the rendered
 * result without a Next image optimizer.
 */
const Image = React.forwardRef<HTMLImageElement, ImageProps>(function Image(
  {
    src,
    alt,
    fill,
    width,
    height,
    unoptimized: _unoptimized,
    priority,
    quality: _quality,
    placeholder: _placeholder,
    blurDataURL: _blurDataURL,
    loader: _loader,
    onLoadingComplete,
    className,
    style,
    loading,
    ...props
  },
  ref,
) {
  const handleRef = React.useCallback((node: HTMLImageElement | null) => {
    if (typeof ref === 'function') ref(node)
    else if (ref) ref.current = node
    if (node && onLoadingComplete) onLoadingComplete(node)
  }, [onLoadingComplete, ref])

  if (fill) {
    return (
      <img
        ref={handleRef}
        src={resolveSrc(src)}
        alt={alt}
        className={className}
        style={{
          position: 'absolute',
          height: '100%',
          width: '100%',
          inset: 0,
          ...style,
        }}
        loading={priority ? 'eager' : loading}
        fetchPriority={priority ? 'high' : undefined}
        {...props}
      />
    )
  }

  return (
    <img
      ref={handleRef}
      src={resolveSrc(src)}
      alt={alt}
      width={width}
      height={height}
      className={className}
      style={style}
      loading={priority ? 'eager' : loading}
      fetchPriority={priority ? 'high' : undefined}
      {...props}
    />
  )
})

export default Image
