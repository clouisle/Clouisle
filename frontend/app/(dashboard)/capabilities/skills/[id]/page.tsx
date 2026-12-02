'use client'

import { Header } from '@/components/layout/header'
import { SkillDetailClient } from '@/components/skill-detail-client'
import { useParams } from '@/lib/navigation'

export default function AdminSkillDetailPage() {
  const { id = '' } = useParams<{ id: string }>()

  return (
    <div className="flex h-full flex-col">
      <Header />
      <div className="flex-1 overflow-auto p-4">
        <SkillDetailClient skillId={id} mode="admin" backHref="/capabilities?tab=skills" />
      </div>
    </div>
  )
}
