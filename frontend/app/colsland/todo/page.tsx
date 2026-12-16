'use client'

import * as React from 'react'

import { AuthGuard } from '@/components/auth-guard'
import { TeamProvider } from '@/contexts/team-context'
import { ColslandTodoLoading } from '@/app/colsland/_components/route-loading'
import { TodoWorkspace } from './_components/todo-workspace'

export default function ColslandTodoPage() {
  return (
    <React.Suspense fallback={<ColslandTodoLoading />}>
      <AuthGuard fallback={<ColslandTodoLoading />}>
        <TeamProvider>
          <TodoWorkspace />
        </TeamProvider>
      </AuthGuard>
    </React.Suspense>
  )
}
