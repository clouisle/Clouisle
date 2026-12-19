'use client'

import { AuthGuard } from '@/components/auth-guard'
import { TeamProvider } from '@/contexts/team-context'
import { ColslandTodoLoading } from '@/app/colsland/_components/route-loading'
import { TodoWorkspace } from './_components/todo-workspace'

export default function ColslandTodoPage() {
  return (
    <AuthGuard fallback={<ColslandTodoLoading />}>
      <TeamProvider>
        <TodoWorkspace />
      </TeamProvider>
    </AuthGuard>
  )
}
