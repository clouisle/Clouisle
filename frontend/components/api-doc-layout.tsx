'use client'

import { createContext, useRef, useState, type ReactNode } from 'react'

export const ApiDocSelection = createContext<string | null>(null)

type Group = { title: string; items: string[] }

export function ApiDocLayout({ label, groups, methods, children }: {
  label: string
  groups: Group[]
  methods?: Record<string, 'GET' | 'POST'>
  children: ReactNode
}) {
  const [selection, setSelection] = useState<string>()
  const methodClass: Record<string, string> = { GET: 'text-emerald-600 dark:text-emerald-400', POST: 'text-sky-600 dark:text-sky-400', PUT: 'text-amber-600 dark:text-amber-400', PATCH: 'text-amber-600 dark:text-amber-400', DELETE: 'text-red-600 dark:text-red-400' }
  const pane = useRef<HTMLDivElement>(null)
  const active = groups.some(group => group.items.includes(selection ?? ''))
    ? selection
    : groups[0]?.items[0]

  return (
    <ApiDocSelection.Provider value={active ?? null}>
      <div className="flex min-h-0 flex-1 flex-col md:flex-row">
        {active && (
          <nav aria-label={label} className="max-h-56 shrink-0 overflow-auto border-b bg-muted/40 md:sticky md:top-0 md:max-h-[calc(100vh-2rem)] md:w-60 md:self-start md:border-r md:border-b-0">
            <div className="border-b px-4 py-3 text-sm font-semibold">{label}</div>
            <div className="space-y-2 p-3">
              {groups.map(group => (
                <div key={group.title}>
                  <h3 className="px-2 py-1 text-sm font-medium">{group.title}</h3>
                  <ul className="ml-2 space-y-0.5 border-l pl-2">
                    {group.items.map(item => (
                      <li key={item}>
                        <button type="button" aria-current={item === active ? 'true' : undefined}
                          className="w-full rounded-md px-2 py-1.5 text-left text-sm hover:bg-accent aria-[current=true]:bg-accent aria-[current=true]:font-medium"
                          onClick={() => {
                            setSelection(item)
                            if (pane.current) pane.current.scrollTop = 0
                          }}>
                          {methods?.[item] && <span className={`mr-2 font-mono text-xs font-semibold ${methodClass[methods[item]]}`}>{methods[item]}</span>}
                          {item}
                        </button>
                      </li>
                    ))}
                  </ul>
                </div>
              ))}
            </div>
          </nav>
        )}
        <div ref={pane} className="min-w-0 flex-1 overflow-y-auto">{children}</div>
      </div>
    </ApiDocSelection.Provider>
  )
}
