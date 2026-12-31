'use client'

import * as React from 'react'
import { useTranslations } from '@/lib/i18n'
import { Loader2, Share2, Trash2, Users } from 'lucide-react'
import { toast } from 'sonner'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { FieldError } from '@/components/ui/field'
import { Label } from '@/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Badge } from '@/components/ui/badge'
import { ScrollArea } from '@/components/ui/scroll-area'
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import {
  knowledgeBasesApi,
  type KnowledgeBase,
  type KnowledgeBaseShare,
  type KnowledgeBaseSharePermission,
  type UserTeamInfo,
} from '@/lib/api'
import {
  clearValidationError,
  getValidationSummaryEntries,
  mapValidationErrors,
  normalizeValidationErrors,
  formatValidationSummaryMessage,
} from '@/lib/validation'

interface KnowledgeBaseShareDialogProps {
  knowledgeBase: KnowledgeBase | null
  open: boolean
  onOpenChange: (open: boolean) => void
  currentTeamId: string
  availableTeams: UserTeamInfo[]
  onSuccess?: () => void
}

export function KnowledgeBaseShareDialog({
  knowledgeBase,
  open,
  onOpenChange,
  currentTeamId,
  availableTeams,
  onSuccess,
}: KnowledgeBaseShareDialogProps) {
  const t = useTranslations('platform.kb.share')
  const tCommon = useTranslations('common')

  const [shares, setShares] = React.useState<KnowledgeBaseShare[]>([])
  const [isLoading, setIsLoading] = React.useState(false)
  const [isSharing, setIsSharing] = React.useState(false)
  const [fieldErrors, setFieldErrors] = React.useState<Record<string, string>>({})
  const [selectedTeamId, setSelectedTeamId] = React.useState<string>('')
  const [selectedPermission] = React.useState<KnowledgeBaseSharePermission>('read_only')
  const [deleteDialogOpen, setDeleteDialogOpen] = React.useState(false)
  const [deletingShare, setDeletingShare] = React.useState<KnowledgeBaseShare | null>(null)

  const summaryEntries = React.useMemo(
    () => getValidationSummaryEntries(fieldErrors, ['team_id', 'permission']),
    [fieldErrors]
  )

  // 加载共享列表，使用 activeKbId 守卫防止异步响应竞态
  const activeKbIdRef = React.useRef<string | null>(knowledgeBase?.id ?? null)

  React.useEffect(() => {
    activeKbIdRef.current = knowledgeBase?.id ?? null
  }, [knowledgeBase?.id])

  const loadShares = React.useCallback(async (explicitTargetKbId?: string) => {
    const targetKbId = explicitTargetKbId || knowledgeBase?.id
    if (!targetKbId) return
    // If the displayed knowledge base does not match the target, do not proceed
    if (knowledgeBase?.id && targetKbId !== knowledgeBase.id) return

    setIsLoading(true)
    try {
      const response = await knowledgeBasesApi.listKnowledgeBaseShares(targetKbId)
      if (activeKbIdRef.current === targetKbId) {
        setShares(response.shares)
      }
    } catch (error) {
      console.error('Failed to load shares:', error)
    } finally {
      if (activeKbIdRef.current === targetKbId) {
        setIsLoading(false)
      }
    }
  }, [knowledgeBase?.id])

  React.useEffect(() => {
    if (open && knowledgeBase?.id) {
      setShares([])
      void loadShares()
      setFieldErrors({})
      setSelectedTeamId('')
    }
  }, [open, knowledgeBase?.id, loadShares])

  // 获取可共享的团队列表（排除当前团队和已共享的团队）
  const availableTeamsToShare = React.useMemo(() => {
    const sharedTeamIds = new Set(shares.map((s) => s.shared_with_team_id))
    return availableTeams.filter(
      (team) => team.id !== currentTeamId && !sharedTeamIds.has(team.id)
    )
  }, [availableTeams, currentTeamId, shares])
  const selectedTeamName =
    availableTeamsToShare.find((team) => team.id === selectedTeamId)?.name || t('selectTeam')

  // 共享知识库
  const handleShare = async () => {
    if (!knowledgeBase?.id) return

    if (!selectedTeamId) {
      setFieldErrors({ team_id: t('selectTeam') })
      return
    }

    setFieldErrors({})
    setIsSharing(true)
    try {
      await knowledgeBasesApi.shareKnowledgeBase(knowledgeBase.id, {
        team_id: selectedTeamId,
        permission: selectedPermission,
      })
      toast.success(t('shareSuccess'))
      await loadShares(knowledgeBase.id)
      setSelectedTeamId('')
      onSuccess?.()
    } catch (error) {
      const errors = mapValidationErrors(normalizeValidationErrors(error), {
        team_id: 'team_id',
        permission: 'permission',
      })
      if (Object.keys(errors).length > 0) {
        setFieldErrors(errors)
      }
      console.error('Failed to share knowledge base:', error)
    } finally {
      setIsSharing(false)
    }
  }

  // 打开取消共享确认对话框
  const handleDeleteClick = (share: KnowledgeBaseShare) => {
    setDeletingShare(share)
    setDeleteDialogOpen(true)
  }

  // 取消共享
  const handleUnshare = async () => {
    if (!knowledgeBase?.id || !deletingShare) return

    try {
      await knowledgeBasesApi.unshareKnowledgeBase(knowledgeBase.id, deletingShare.shared_with_team_id)
      toast.success(t('unshareSuccess'))
      await loadShares(knowledgeBase.id)
      onSuccess?.()
    } catch (error) {
      console.error('Failed to unshare knowledge base:', error)
    } finally {
      setDeleteDialogOpen(false)
      setDeletingShare(null)
    }
  }

  if (!knowledgeBase) return null

  return (
    <>
      <Dialog open={open} onOpenChange={onOpenChange}>
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <Share2 className="h-5 w-5" />
              {t('title')}
            </DialogTitle>
            <DialogDescription>
              {t('description', { kbName: knowledgeBase.name })}
            </DialogDescription>
          </DialogHeader>

          <div className="space-y-6 py-4">
            {summaryEntries.length > 0 && (
              <div className="rounded-md border border-destructive/30 bg-destructive/5 p-3 space-y-1">
                {summaryEntries.map(([field, message]) => (
                  <FieldError key={field}>{formatValidationSummaryMessage(field, message)}</FieldError>
                ))}
              </div>
            )}

            {/* 共享表单 */}
            {availableTeamsToShare.length > 0 ? (
              <div className="space-y-4 pb-4 border-b">
                <div className="grid grid-cols-2 gap-3">
                  <div className="space-y-2">
                    <Label>{t('selectTeam')}</Label>
                    <Select
                      value={selectedTeamId || ''}
                      onValueChange={(v) => {
                        setSelectedTeamId(v ?? '')
                        setFieldErrors((prev) => clearValidationError(prev, 'team_id'))
                      }}
                    >
                      <SelectTrigger className="w-full">
                        <SelectValue>{selectedTeamName}</SelectValue>
                      </SelectTrigger>
                      <SelectContent alignItemWithTrigger={false}>
                        {availableTeamsToShare.map((team) => (
                          <SelectItem key={team.id} value={team.id}>
                            {team.name}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                    <FieldError>{fieldErrors.team_id}</FieldError>
                  </div>

                  <div className="space-y-2">
                    <Label>{t('permission')}</Label>
                    <Select value={selectedPermission} disabled>
                      <SelectTrigger className="w-full">
                        <SelectValue>{t('permissions.readOnly')}</SelectValue>
                      </SelectTrigger>
                      <SelectContent alignItemWithTrigger={false}>
                        <SelectItem value="read_only">
                          {t('permissions.readOnly')}
                        </SelectItem>
                      </SelectContent>
                    </Select>
                    <p className="text-xs text-muted-foreground">
                      {t('permissions.readOnlyDesc')}
                    </p>
                  </div>
                </div>

                <Button
                  onClick={handleShare}
                  disabled={!selectedTeamId || isSharing}
                  className="w-full"
                >
                  {isSharing && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                  <Share2 className="mr-2 h-4 w-4" />
                  {t('shareButton')}
                </Button>
              </div>
            ) : (
              <div className="rounded-lg border border-dashed p-4 text-center text-sm text-muted-foreground">
                {t('noAvailableTeams')}
              </div>
            )}

            {/* 已共享列表 */}
            <div className="space-y-3">
              <div className="flex items-center justify-between">
                <Label className="text-base">{t('sharedWith')}</Label>
                <Badge variant="secondary">{shares.length}</Badge>
              </div>

              {isLoading ? (
                <div className="flex items-center justify-center py-8">
                  <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
                </div>
              ) : shares.length === 0 ? (
                <div className="flex flex-col items-center justify-center py-8 text-center">
                  <Users className="h-12 w-12 text-muted-foreground/50 mb-3" />
                  <p className="text-sm text-muted-foreground">
                    {t('noShares')}
                  </p>
                </div>
              ) : (
                <ScrollArea className="h-[200px]">
                  <div className="space-y-2">
                    {shares.map((share) => (
                      <div
                        key={share.id}
                        className="flex items-center justify-between p-3 rounded-lg border bg-card"
                      >
                        <div className="flex-1 min-w-0">
                          <p className="font-medium truncate">
                            {share.shared_with_team_name}
                          </p>
                          <div className="flex items-center gap-2 mt-1">
                            <Badge variant="outline" className="text-xs">
                              {t('permissions.readOnly')}
                            </Badge>
                            <span className="text-xs text-muted-foreground">
                              {t('sharedBy', { name: share.shared_by_name })}
                            </span>
                          </div>
                        </div>
                        <Button
                          variant="ghost"
                          size="icon"
                          className="shrink-0 text-destructive hover:text-destructive hover:bg-destructive/10"
                          onClick={() => handleDeleteClick(share)}
                        >
                          <Trash2 className="h-4 w-4" />
                        </Button>
                      </div>
                    ))}
                  </div>
                </ScrollArea>
              )}
            </div>
          </div>

          <DialogFooter>
            <Button variant="outline" onClick={() => onOpenChange(false)}>
              {tCommon('close')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* 删除确认对话框 */}
      <AlertDialog open={deleteDialogOpen} onOpenChange={setDeleteDialogOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t('confirmUnshare')}</AlertDialogTitle>
            <AlertDialogDescription>
              {t('confirmUnshareDesc', {
                teamName: deletingShare?.shared_with_team_name || '',
              })}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{tCommon('cancel')}</AlertDialogCancel>
            <AlertDialogAction variant="destructive" onClick={handleUnshare}>
              {t('unshareButton')}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  )
}
