'use client'

import { Skeleton } from '@/components/ui/skeleton'
import { TableCell, TableRow } from '@/components/ui/table'

export interface TableSkeletonRowsProps {
  columns: number
  rows?: number
}

const WIDTH_CLASSES = ['w-3/4', 'w-1/2', 'w-2/3', 'w-4/5', 'w-3/5'] as const

/**
 * Standard skeleton rows for `<TableBody>` while list data is loading.
 */
export function TableSkeletonRows({ columns, rows = 6 }: TableSkeletonRowsProps) {
  return (
    <>
      {Array.from({ length: rows }).map((_, rowIndex) => (
        <TableRow key={rowIndex} aria-hidden="true">
          {Array.from({ length: columns }).map((__, colIndex) => (
            <TableCell key={colIndex}>
              <Skeleton
                className={`h-4 ${
                  colIndex === columns - 1
                    ? 'ml-auto w-8'
                    : WIDTH_CLASSES[(rowIndex + colIndex) % WIDTH_CLASSES.length]
                }`}
              />
            </TableCell>
          ))}
        </TableRow>
      ))}
    </>
  )
}
