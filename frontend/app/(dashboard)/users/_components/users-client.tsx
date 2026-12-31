'use client'

import * as React from 'react'
import { useLocale, useTranslations } from '@/lib/i18n'
import {
  Plus,
  Search,
  MoreHorizontal,
  Pencil,
  Trash2,
  UserCheck,
  UserX,
  ChevronLeft,
  ChevronRight,
  ChevronsLeft,
  ChevronsRight,
  Shield,
  X,
  Bell,
  UserPlus,
  UserMinus,
  Link as LinkIcon,
  KeyRound,
  Clock,
  ShieldAlert,
  ShieldCheck,
  ShieldOff,
  AlertCircle,
} from 'lucide-react'
import { toast } from 'sonner'
import { usersApi, type User, type PageData, type UserStats } from '@/lib/api/admin/users'
import { siteSettingsApi, type PublicSiteSettings } from '@/lib/api'
import { getIntegrationIconUrl } from '@/lib/api/integrations'
import { rolesApi } from '@/lib/api/admin/roles'
import { formatDateTime } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Badge } from '@/components/ui/badge'
import { Checkbox } from '@/components/ui/checkbox'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { DataTableFacetedFilter } from '@/components/ui/data-table-faceted-filter'
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from '@/components/ui/tooltip'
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
import { TableSkeletonRows } from '@/components/table-skeleton-rows'
import { UserDialog } from './user-dialog'
import { DeleteUserDialog } from './delete-user-dialog'
import { SendNotificationDialog } from './send-notification-dialog'
import { PermissionGuard, useCanPerform } from '@/components/permission-guard'
import { useUrlSearchState } from '@/hooks/use-url-search-state'
import { useDebounce } from '@/hooks/use-debounce'

type Role = {
  id: string
  name: string
  description: string | null
  is_system_role: boolean
}

export function UsersClient() {
  const t = useTranslations('users')
  const commonT = useTranslations('common')
  const locale = useLocale()
  const { canPerform } = useCanPerform()

  // 系统设置
  const [siteSettings, setSiteSettings] = React.useState<PublicSiteSettings | null>(null)

  // 数据状态
  const [users, setUsers] = React.useState<User[]>([])
  const [roles, setRoles] = React.useState<Role[]>([])
  const [stats, setStats] = React.useState<UserStats | null>(null)
  const [isLoading, setIsLoading] = React.useState(true)
  const [page, setPage] = React.useState(1)
  const [pageSize, setPageSize] = React.useState(10)
  const [pageData, setPageData] = React.useState<PageData<User> | null>(null)
  
  // 筛选状态
  const [searchQuery, setSearchQuery] = useUrlSearchState()
  const debouncedSearchQuery = useDebounce(searchQuery, 500)
  const [statusFilter, setStatusFilter] = React.useState<Set<string>>(new Set())
  const [roleFilter, setRoleFilter] = React.useState<Set<string>>(new Set())
  const selectedStatuses = React.useMemo(() => Array.from(statusFilter), [statusFilter])
  const selectedRoles = React.useMemo(() => Array.from(roleFilter), [roleFilter])

  React.useEffect(() => {
    setPage(1)
    setSelectedUsers(new Set())
  }, [debouncedSearchQuery])
  
  // 选择状态
  const [selectedUsers, setSelectedUsers] = React.useState<Set<string>>(new Set())
  
  // Dialog 状态
  const [userDialogOpen, setUserDialogOpen] = React.useState(false)
  const [deleteDialogOpen, setDeleteDialogOpen] = React.useState(false)
  const [bulkDeleteDialogOpen, setBulkDeleteDialogOpen] = React.useState(false)
  const [notificationDialogOpen, setNotificationDialogOpen] = React.useState(false)
  const [selectedUser, setSelectedUser] = React.useState<User | null>(null)
  
  // 加载角色列表
  React.useEffect(() => {
    const loadRoles = async () => {
      try {
        const data = await rolesApi.getRoles(1, 100)
        setRoles(data.items)
      } catch {
        // 忽略错误
      }
    }
    void loadRoles()
  }, [])

  // 加载系统设置
  React.useEffect(() => {
    const loadSettings = async () => {
      try {
        const data = await siteSettingsApi.getPublic()
        setSiteSettings(data)
      } catch {
        // 忽略错误
      }
    }
    void loadSettings()
  }, [])

  // 加载用户统计
  const loadStats = React.useCallback(async () => {
    try {
      const data = await usersApi.getStats()
      setStats(data)
    } catch {
      // 忽略错误
    }
  }, [])
  
  // 加载用户列表
  const loadUsers = React.useCallback(async () => {
    setIsLoading(true)
    try {
      const data = await usersApi.getUsers({
        page,
        pageSize,
        status: selectedStatuses.length > 0 ? selectedStatuses as Array<'active' | 'inactive' | 'pending'> : undefined,
        roles: selectedRoles.length > 0 ? selectedRoles : undefined,
        search: debouncedSearchQuery || undefined,
      })
      setUsers(data.items)
      setPageData(data)
    } catch {
      // 错误已由 API 客户端处理
    } finally {
      setIsLoading(false)
    }
  }, [page, pageSize, selectedStatuses, selectedRoles, debouncedSearchQuery])

  React.useEffect(() => {
    void loadUsers()
    void loadStats()
  }, [loadUsers, loadStats])

  // 检查是否有筛选条件
  const isFiltered = searchQuery || statusFilter.size > 0 || roleFilter.size > 0
  
  const handleStatusFilterChange = (values: Set<string>) => {
    setStatusFilter(values)
    setPage(1)
    setSelectedUsers(new Set())
  }

  const handleRoleFilterChange = (values: Set<string>) => {
    setRoleFilter(values)
    setPage(1)
    setSelectedUsers(new Set())
  }

  // 重置所有筛选
  const resetFilters = () => {
    setSearchQuery('')
    setStatusFilter(new Set())
    setRoleFilter(new Set())
    setPage(1)
    setSelectedUsers(new Set())
  }
  
  // 状态选项
  const statusOptions = [
    { value: 'active', label: t('active') },
    { value: 'inactive', label: t('inactive') },
    { value: 'pending', label: t('pending') },
  ]
  
  // 角色选项
  const roleOptions = React.useMemo(() => {
    return roles.map(role => ({
      value: role.name,
      label: role.name,
      icon: <Shield className="h-4 w-4" />,
    }))
  }, [roles])
  
  // 计算分页信息
  const totalPages = pageData ? Math.ceil(pageData.total / pageSize) : 1
  
  // 选择操作
  const toggleSelectAll = () => {
    if (selectedUsers.size === users.length) {
      setSelectedUsers(new Set())
    } else {
      setSelectedUsers(new Set(users.map(u => u.id)))
    }
  }
  
  const toggleSelectUser = (userId: string) => {
    const newSelected = new Set(selectedUsers)
    if (newSelected.has(userId)) {
      newSelected.delete(userId)
    } else {
      newSelected.add(userId)
    }
    setSelectedUsers(newSelected)
  }
  
  // 打开创建 Dialog
  const handleCreate = () => {
    setSelectedUser(null)
    setUserDialogOpen(true)
  }
  
  // 打开编辑 Dialog
  const handleEdit = (user: User) => {
    setSelectedUser(user)
    setUserDialogOpen(true)
  }
  
  // 打开删除 Dialog
  const handleDelete = (user: User) => {
    setSelectedUser(user)
    setDeleteDialogOpen(true)
  }
  
  // 切换用户状态
  const handleToggleStatus = async (user: User) => {
    try {
      if (user.is_active) {
        await usersApi.deactivateUser(user.id)
        toast.success(t('userDeactivated'))
      } else {
        await usersApi.activateUser(user.id)
        toast.success(t('userActivated'))
      }
      void loadUsers()
      void loadStats()
    } catch {
      // 错误已由 API 客户端处理
    }
  }
  
  // Dialog 成功回调
  const handleDialogSuccess = () => {
    void loadUsers()
    void loadStats()
    setSelectedUsers(new Set())
  }
  
  // 批量发送通知
  const handleBulkNotification = () => {
    setNotificationDialogOpen(true)
  }

  // 批量激活
  const handleBulkActivate = async () => {
    try {
      const promises = Array.from(selectedUsers).map(id => usersApi.activateUser(id))
      await Promise.all(promises)
      toast.success(t('bulkActivated', { count: selectedUsers.size }))
      setSelectedUsers(new Set())
      void loadUsers()
      void loadStats()
    } catch {
      // 错误已由 API 客户端处理
    }
  }
  
  // 批量停用
  const handleBulkDeactivate = async () => {
    try {
      const promises = Array.from(selectedUsers).map(id => usersApi.deactivateUser(id))
      await Promise.all(promises)
      toast.success(t('bulkDeactivated', { count: selectedUsers.size }))
      setSelectedUsers(new Set())
      void loadUsers()
      void loadStats()
    } catch {
      // 错误已由 API 客户端处理
    }
  }
  
  // 批量删除
  const handleBulkDelete = () => {
    setBulkDeleteDialogOpen(true)
  }

  // 批量强制修改密码
  const handleBulkForcePasswordChange = async () => {
    try {
      await usersApi.bulkForcePasswordChange(Array.from(selectedUsers))
      toast.success(t('bulkForcePasswordChange', { count: selectedUsers.size }))
      setSelectedUsers(new Set())
      void loadUsers()
    } catch {
      // 错误已由 API 客户端处理
    }
  }

  // 批量授予密码豁免
  const handleBulkGrantExemption = async () => {
    try {
      const promises = Array.from(selectedUsers).map(id =>
        usersApi.exemptPasswordExpiration(id, true)
      )
      await Promise.all(promises)
      toast.success(t('bulkPasswordExemptionGranted', { count: selectedUsers.size }))
      setSelectedUsers(new Set())
      void loadUsers()
    } catch {
      // 错误已由 API 客户端处理
    }
  }

  // 批量移除密码豁免
  const handleBulkRevokeExemption = async () => {
    try {
      const promises = Array.from(selectedUsers).map(id =>
        usersApi.exemptPasswordExpiration(id, false)
      )
      await Promise.all(promises)
      toast.success(t('bulkPasswordExemptionRevoked', { count: selectedUsers.size }))
      setSelectedUsers(new Set())
      void loadUsers()
    } catch {
      // 错误已由 API 客户端处理
    }
  }

  // 强制修改密码
  const handleForcePasswordChange = async (userId: string) => {
    try {
      await usersApi.forcePasswordChange(userId)
      toast.success(t('forcePasswordChangeSuccess'))
      void loadUsers()
    } catch {
      // 错误已由 API 客户端处理
    }
  }

  // 重置密码过期时间
  const handleResetPasswordExpiration = async (userId: string) => {
    try {
      await usersApi.resetPasswordExpiration(userId)
      toast.success(t('resetPasswordExpirationSuccess'))
      void loadUsers()
    } catch {
      // 错误已由 API 客户端处理
    }
  }

  // 切换密码过期豁免
  const handleTogglePasswordExemption = async (user: User) => {
    try {
      await usersApi.exemptPasswordExpiration(user.id, !user.password_expiration_exempt)
      toast.success(
        user.password_expiration_exempt
          ? t('passwordExemptionRemoved')
          : t('passwordExemptionGranted')
      )
      void loadUsers()
    } catch {
      // 错误已由 API 客户端处理
    }
  }
  
  // 确认批量删除
  const confirmBulkDelete = async () => {
    try {
      const promises = Array.from(selectedUsers).map(id => usersApi.deleteUser(id))
      await Promise.all(promises)
      toast.success(t('bulkDeleted', { count: selectedUsers.size }))
      setSelectedUsers(new Set())
      void loadUsers()
      void loadStats()
    } catch {
      // 错误已由 API 客户端处理
    } finally {
      setBulkDeleteDialogOpen(false)
    }
  }
  
  // 获取状态 Badge
  const getStatusBadge = (user: User) => {
    if (user.status === 'pending') {
      return (
        <Badge variant="outline" className="border-amber-500 text-amber-700 dark:text-amber-500">
          {t('pending')}
        </Badge>
      )
    }
    if (user.status === 'active') {
      return <Badge variant="default" className="bg-emerald-500/10 text-emerald-500 hover:bg-emerald-500/20">{t('active')}</Badge>
    }
    return <Badge variant="outline" className="text-muted-foreground">{t('inactive')}</Badge>
  }
  
  // 获取用户主要角色
  const getPrimaryRole = (user: User) => {
    if (user.roles.length > 0) return user.roles[0].name
    return '-'
  }

  // 获取密码过期状态
  const getPasswordExpirationBadge = (user: User) => {
    // SSO 用户显示 SSO 标识
    if (user.auth_source !== 'local') {
      return (
        <Badge variant="secondary" className="gap-1">
          {t('sso')}
        </Badge>
      )
    }

    // 邮箱未验证（仅在系统开启邮箱校验时显示）
    if (siteSettings?.email_verification && !user.email_verified) {
      return (
        <Tooltip>
          <TooltipTrigger>
            <Badge variant="outline" className="gap-1 border-amber-500 text-amber-700 dark:text-amber-500">
              <AlertCircle className="h-3 w-3" />
              {t('unverified')}
            </Badge>
          </TooltipTrigger>
          <TooltipContent>{t('emailNotVerifiedDesc')}</TooltipContent>
        </Tooltip>
      )
    }

    // 豁免用户
    if (user.password_expiration_exempt) {
      return (
        <Tooltip>
          <TooltipTrigger>
            <Badge variant="outline" className="gap-1">
              <ShieldCheck className="h-3 w-3" />
              {t('exempt')}
            </Badge>
          </TooltipTrigger>
          <TooltipContent>{t('passwordExpirationExempt')}</TooltipContent>
        </Tooltip>
      )
    }

    // 强制修改
    if (user.force_password_change) {
      return (
        <Tooltip>
          <TooltipTrigger>
            <Badge variant="destructive" className="gap-1">
              <ShieldAlert className="h-3 w-3" />
              {t('forceChange')}
            </Badge>
          </TooltipTrigger>
          <TooltipContent>{t('forcePasswordChangeRequired')}</TooltipContent>
        </Tooltip>
      )
    }

    // 计算剩余天数
    if (user.password_expires_at) {
      const expiresAt = new Date(user.password_expires_at)
      const now = new Date()
      const daysRemaining = Math.ceil((expiresAt.getTime() - now.getTime()) / (1000 * 60 * 60 * 24))

      if (daysRemaining < 0) {
        return (
          <Tooltip>
            <TooltipTrigger>
              <Badge variant="destructive" className="gap-1">
                <Clock className="h-3 w-3" />
                {t('expired')}
              </Badge>
            </TooltipTrigger>
            <TooltipContent>{t('passwordExpired')}</TooltipContent>
          </Tooltip>
        )
      } else if (daysRemaining <= 7) {
        return (
          <Tooltip>
            <TooltipTrigger>
              <Badge variant="outline" className="gap-1 border-yellow-500 text-yellow-700 dark:text-yellow-500">
                <Clock className="h-3 w-3" />
                {t('expiringSoon', { days: daysRemaining })}
              </Badge>
            </TooltipTrigger>
            <TooltipContent>{t('passwordExpiringSoon', { days: daysRemaining })}</TooltipContent>
          </Tooltip>
        )
      }
    }

    // 正常状态
    return (
      <Badge variant="outline" className="gap-1 text-muted-foreground">
        {t('normal')}
      </Badge>
    )
  }
  
  return (
    <div className="flex flex-col gap-6">
      {/* 待审核用户提示 */}
      {stats && stats.pending > 0 && (
        <div className="flex items-center gap-3 rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 dark:border-amber-900/50 dark:bg-amber-900/20">
          <UserCheck className="h-5 w-5 text-amber-600 dark:text-amber-500" />
          <div className="flex-1">
            <p className="text-sm font-medium text-amber-800 dark:text-amber-200">
              {t('pendingApprovalNotice', { count: stats.pending })}
            </p>
          </div>
          <Button
            variant="outline"
            size="sm"
            className="border-amber-300 bg-transparent hover:bg-amber-100 dark:border-amber-800 dark:hover:bg-amber-900/40"
            onClick={() => {
              setStatusFilter(new Set(['pending']))
              setPage(1)
              setSelectedUsers(new Set())
            }}
          >
            {t('viewPending')}
          </Button>
        </div>
      )}

      {/* 页头 */}
      <div className="flex items-start justify-between">
        <div>
          <h1 className="text-2xl font-bold">{t('title')}</h1>
          <p className="text-muted-foreground">{t('description')}</p>
        </div>
        <div className="flex items-center gap-2">
          <PermissionGuard permission="admin:user:create">
            <Button onClick={handleCreate}>
              <Plus className="mr-2 h-4 w-4" />
              {t('createUser')}
            </Button>
          </PermissionGuard>
        </div>
      </div>
      
      {/* 筛选栏 */}
      <div className="flex items-center justify-between gap-4">
        <div className="flex flex-1 items-center gap-2">
          <div className="relative">
            <Search className="absolute left-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
            <Input
              placeholder={t('filterUsers')}
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              className="pl-8 w-[200px] h-9"
            />
          </div>
          
          <DataTableFacetedFilter
            title={t('status')}
            options={statusOptions}
            selectedValues={statusFilter}
            onSelectionChange={handleStatusFilterChange}
          />

          <DataTableFacetedFilter
            title={t('role')}
            options={roleOptions}
            selectedValues={roleFilter}
            onSelectionChange={handleRoleFilterChange}
            searchable
          />
          
          {isFiltered && (
            <>
              <Button
                variant="ghost"
                onClick={resetFilters}
                className="h-9 px-2 lg:px-3"
              >
                {commonT('reset')}
                <X className="ml-2 h-4 w-4" />
              </Button>
            </>
          )}
        </div>
      </div>
      
      {/* 表格 */}
      <div className="rounded-lg border">
        <Table>
          <TableHeader>
            <TableRow className="bg-muted/50 hover:bg-muted/50">
              <TableHead className="w-[40px]">
                <Checkbox
                  checked={selectedUsers.size === users.length && users.length > 0}
                  onCheckedChange={toggleSelectAll}
                />
              </TableHead>
              <TableHead>{t('username')}</TableHead>
              <TableHead>{t('email')}</TableHead>
              <TableHead>{t('sso')}</TableHead>
              <TableHead>{t('status')}</TableHead>
              <TableHead>{t('role')}</TableHead>
              <TableHead>{t('passwordStatus')}</TableHead>
              <TableHead>{t('createdAt')}</TableHead>
              <TableHead className="w-[50px]"></TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {isLoading ? (
              <TableSkeletonRows columns={9} />
            ) : users.length === 0 ? (
              <TableRow>
                <TableCell colSpan={9} className="h-24 text-center text-muted-foreground">
                  {t('noUsers')}
                </TableCell>
              </TableRow>
            ) : (
              users.map((user) => (
                <TableRow key={user.id} data-state={selectedUsers.has(user.id) ? 'selected' : undefined}>
                  <TableCell>
                    <Checkbox
                      checked={selectedUsers.has(user.id)}
                      onCheckedChange={() => toggleSelectUser(user.id)}
                    />
                  </TableCell>
                  <TableCell>
                    <div className="flex items-center gap-2">
                      <span className="font-medium">{user.username}</span>
                      {user.is_superuser && (
                        <Badge variant="secondary">{t('superuser')}</Badge>
                      )}
                    </div>
                  </TableCell>
                  <TableCell className="text-muted-foreground">{user.email}</TableCell>
                  <TableCell>
                    {user.sso_connections && user.sso_connections.length > 0 ? (
                      <div className="flex items-center gap-1">
                        {user.sso_connections.map((conn) => (
                          <Tooltip key={conn.id}>
                            <TooltipTrigger>
                              {getIntegrationIconUrl(conn.integration_provider_type, conn.integration_icon_url) ? (
                                <img
                                  src={getIntegrationIconUrl(conn.integration_provider_type, conn.integration_icon_url)!}
                                  alt={conn.integration_display_name}
                                  className="h-4 w-4 rounded"
                                />
                              ) : (
                                <LinkIcon className="h-4 w-4 text-muted-foreground" />
                              )}
                            </TooltipTrigger>
                            <TooltipContent className="max-w-xs">
                              <div className="text-xs break-words">
                                <p className="font-medium break-words">{conn.integration_display_name}</p>
                                {conn.provider_email && (
                                  <p className="text-muted-foreground break-all">{conn.provider_email}</p>
                                )}
                              </div>
                            </TooltipContent>
                          </Tooltip>
                        ))}
                      </div>
                    ) : (
                      <span className="text-muted-foreground">-</span>
                    )}
                  </TableCell>
                  <TableCell>{getStatusBadge(user)}</TableCell>
                  <TableCell>
                    <div className="flex items-center gap-2">
                      <Shield className="h-4 w-4 text-muted-foreground" />
                      <span>{getPrimaryRole(user)}</span>
                    </div>
                  </TableCell>
                  <TableCell>{getPasswordExpirationBadge(user)}</TableCell>
                  <TableCell className="text-muted-foreground">
                    {formatDateTime(user.created_at, locale)}
                  </TableCell>
                  <TableCell>
                    <DropdownMenu>
                      <DropdownMenuTrigger className="ring-offset-background focus-visible:ring-ring data-[state=open]:bg-accent inline-flex h-8 w-8 items-center justify-center rounded-md hover:bg-accent focus-visible:ring-2 focus-visible:ring-offset-2 focus-visible:outline-none">
                        <MoreHorizontal className="h-4 w-4" />
                        <span className="sr-only">{t('common.openMenu')}</span>
                      </DropdownMenuTrigger>
                      <DropdownMenuContent align="end" className="w-56">
                        {canPerform('admin:user:update') && (
                          <DropdownMenuItem onClick={() => handleEdit(user)}>
                            <Pencil className="mr-2 h-4 w-4" />
                            {commonT('edit')}
                          </DropdownMenuItem>
                        )}

                        {canPerform('admin:user:update') && (
                          <DropdownMenuItem onClick={() => handleToggleStatus(user)}>
                            {user.is_active ? (
                              <>
                                <UserX className="mr-2 h-4 w-4" />
                                {t('deactivate')}
                              </>
                            ) : (
                              <>
                                <UserCheck className="mr-2 h-4 w-4" />
                                {t('activate')}
                              </>
                            )}
                          </DropdownMenuItem>
                        )}

                        {/* Password expiration actions for local auth users */}
                        {canPerform('admin:user:update') && user.auth_source === 'local' && (
                          <>
                            <DropdownMenuSeparator />
                            <DropdownMenuItem onClick={() => handleForcePasswordChange(user.id)}>
                              <KeyRound className="mr-2 h-4 w-4" />
                              {t('forcePasswordChange')}
                            </DropdownMenuItem>
                            <DropdownMenuItem onClick={() => handleResetPasswordExpiration(user.id)}>
                              <Clock className="mr-2 h-4 w-4" />
                              {t('resetPasswordExpiration')}
                            </DropdownMenuItem>
                            <DropdownMenuItem onClick={() => handleTogglePasswordExemption(user)}>
                              {user.password_expiration_exempt ? (
                                <>
                                  <ShieldOff className="mr-2 h-4 w-4" />
                                  {t('removePasswordExemption')}
                                </>
                              ) : (
                                <>
                                  <ShieldCheck className="mr-2 h-4 w-4" />
                                  {t('grantPasswordExemption')}
                                </>
                              )}
                            </DropdownMenuItem>
                          </>
                        )}

                        {canPerform('admin:user:delete') && (
                          <>
                            <DropdownMenuSeparator />
                            <DropdownMenuItem
                              variant="destructive"
                              onClick={() => handleDelete(user)}
                            >
                              <Trash2 className="mr-2 h-4 w-4" />
                              {commonT('delete')}
                            </DropdownMenuItem>
                          </>
                        )}
                      </DropdownMenuContent>
                    </DropdownMenu>
                  </TableCell>
                </TableRow>
              ))
            )}
          </TableBody>
        </Table>
      </div>
      
      {/* 分页 */}
      {pageData && (
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2 text-sm text-muted-foreground">
            <Select value={String(pageSize)} onValueChange={(v) => { setPageSize(Number(v)); setPage(1) }}>
              <SelectTrigger size="sm" className="w-[70px]">
                <SelectValue />
              </SelectTrigger>
              <SelectContent side="top" alignItemWithTrigger={false}>
                <SelectItem value="10">10</SelectItem>
                <SelectItem value="20">20</SelectItem>
                <SelectItem value="50">50</SelectItem>
                <SelectItem value="100">100</SelectItem>
              </SelectContent>
            </Select>
            <span>{t('rowsPerPage')}</span>
          </div>
          
          <div className="flex items-center gap-2">
            <span className="text-sm text-muted-foreground">
              {t('pageInfo', { page, total: totalPages })}
            </span>
            
            <div className="flex items-center gap-1">
              <Button
                variant="outline"
                size="icon"
                className="h-8 w-8"
                onClick={() => setPage(1)}
                disabled={page === 1}
              >
                <ChevronsLeft className="h-4 w-4" />
              </Button>
              <Button
                variant="outline"
                size="icon"
                className="h-8 w-8"
                onClick={() => setPage(p => Math.max(1, p - 1))}
                disabled={page === 1}
              >
                <ChevronLeft className="h-4 w-4" />
              </Button>
              <Button
                variant="outline"
                size="icon"
                className="h-8 w-8"
                onClick={() => setPage(p => Math.min(totalPages, p + 1))}
                disabled={page >= totalPages}
              >
                <ChevronRight className="h-4 w-4" />
              </Button>
              <Button
                variant="outline"
                size="icon"
                className="h-8 w-8"
                onClick={() => setPage(totalPages)}
                disabled={page >= totalPages}
              >
                <ChevronsRight className="h-4 w-4" />
              </Button>
            </div>
          </div>
        </div>
      )}
      
      {/* 创建/编辑 Dialog */}
      <UserDialog
        open={userDialogOpen}
        onOpenChange={setUserDialogOpen}
        user={selectedUser}
        onSuccess={handleDialogSuccess}
      />
      
      {/* 删除确认 Dialog */}
      <DeleteUserDialog
        open={deleteDialogOpen}
        onOpenChange={setDeleteDialogOpen}
        user={selectedUser}
        onSuccess={handleDialogSuccess}
      />
      
      {/* 发送邮件 Dialog */}
      <SendNotificationDialog
        open={notificationDialogOpen}
        onOpenChange={setNotificationDialogOpen}
        userIds={Array.from(selectedUsers)}
        users={users}
      />
      
      {/* 批量操作浮动工具栏 */}
      {selectedUsers.size > 0 && (
        <div className="fixed bottom-8 left-1/2 -translate-x-1/2 z-50">
          <div className="flex items-center gap-1 rounded-lg border bg-background px-2 py-1.5 shadow-lg">
            <Button
              variant="ghost"
              size="icon"
              className="h-8 w-8"
              onClick={() => setSelectedUsers(new Set())}
            >
              <X className="h-4 w-4" />
            </Button>

            <Badge variant="secondary" className="px-2 py-1">
              {selectedUsers.size} {t('usersSelected')}
            </Badge>

            <Tooltip>
              <TooltipTrigger
                onClick={handleBulkNotification}
                render={
                  <Button
                    variant="ghost"
                    size="icon"
                    className="h-8 w-8"
                  >
                    <Bell className="h-4 w-4" />
                  </Button>
                }
              />
              <TooltipContent>{t('sendNotification')}</TooltipContent>
            </Tooltip>

            {canPerform('admin:user:update') && (
              <>
                <Tooltip>
                  <TooltipTrigger
                    onClick={handleBulkActivate}
                    render={
                      <Button
                        variant="ghost"
                        size="icon"
                        className="h-8 w-8"
                      >
                        <UserPlus className="h-4 w-4" />
                      </Button>
                    }
                  />
                  <TooltipContent>{t('activate')}</TooltipContent>
                </Tooltip>

                <Tooltip>
                  <TooltipTrigger
                    onClick={handleBulkDeactivate}
                    render={
                      <Button
                        variant="ghost"
                        size="icon"
                        className="h-8 w-8"
                      >
                        <UserMinus className="h-4 w-4" />
                      </Button>
                    }
                  />
                  <TooltipContent>{t('deactivate')}</TooltipContent>
                </Tooltip>
              </>
            )}

            {canPerform('admin:user:delete') && (
              <Tooltip>
                <TooltipTrigger
                  onClick={handleBulkDelete}
                  render={
                    <Button
                      variant="ghost"
                      size="icon"
                      className="h-8 w-8 text-destructive hover:text-destructive hover:bg-destructive/10"
                    >
                      <Trash2 className="h-4 w-4" />
                    </Button>
                  }
                />
                <TooltipContent>{commonT('delete')}</TooltipContent>
              </Tooltip>
            )}

            {canPerform('admin:user:update') && (
              <>
                <Tooltip>
                  <TooltipTrigger
                    onClick={handleBulkForcePasswordChange}
                    render={
                      <Button
                        variant="ghost"
                        size="icon"
                        className="h-8 w-8"
                      >
                        <KeyRound className="h-4 w-4" />
                      </Button>
                    }
                  />
                  <TooltipContent>{t('forcePasswordChange')}</TooltipContent>
                </Tooltip>

                <Tooltip>
                  <TooltipTrigger
                    onClick={handleBulkGrantExemption}
                    render={
                      <Button
                        variant="ghost"
                        size="icon"
                        className="h-8 w-8"
                      >
                        <ShieldCheck className="h-4 w-4" />
                      </Button>
                    }
                  />
                  <TooltipContent>{t('grantPasswordExemption')}</TooltipContent>
                </Tooltip>

                <Tooltip>
                  <TooltipTrigger
                    onClick={handleBulkRevokeExemption}
                    render={
                      <Button
                        variant="ghost"
                        size="icon"
                        className="h-8 w-8"
                      >
                        <ShieldOff className="h-4 w-4" />
                      </Button>
                    }
                  />
                  <TooltipContent>{t('removePasswordExemption')}</TooltipContent>
                </Tooltip>
              </>
            )}
          </div>
        </div>
      )}
      
      {/* 批量删除确认 Dialog */}
      <AlertDialog open={bulkDeleteDialogOpen} onOpenChange={setBulkDeleteDialogOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t('confirmDelete')}</AlertDialogTitle>
            <AlertDialogDescription>
              {t('confirmBulkDelete', { count: selectedUsers.size })}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{commonT('cancel')}</AlertDialogCancel>
            <AlertDialogAction
              variant="destructive"
              onClick={confirmBulkDelete}
            >
              {commonT('delete')}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  )
}
