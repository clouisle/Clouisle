'use client'

import * as React from 'react'

import { AuthGuard } from '@/components/auth-guard'
import { TeamProvider } from '@/contexts/team-context'
import { TodoWorkspace } from './_components/todo-workspace'

function TodoFallback() {
  return (
    <main className="min-h-screen bg-background">
      <div className="mx-auto w-full max-w-[1600px] px-4 pt-6 sm:px-6 lg:px-8">
        <div className="h-8 w-40 animate-pulse rounded-md bg-muted" />
        <div className="mt-6 grid gap-3 md:grid-cols-3">
          {[0, 1, 2].map(index => (
            <div key={index} className="h-64 animate-pulse rounded-xl border bg-card" />
          ))}
        </div>
      </div>
    </main>
  )
}

export default function ColslandTodoPage() {
  return (
    <React.Suspense fallback={<TodoFallback />}>
      <AuthGuard>
        <TeamProvider>
          <TodoWorkspace />
        </TeamProvider>
      </AuthGuard>
    </React.Suspense>
  )
}
