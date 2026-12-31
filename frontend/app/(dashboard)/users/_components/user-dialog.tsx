'use client'

import * as React from 'react'
import { useTranslations } from '@/lib/i18n'
import { toast } from 'sonner'
import { usersApi, type UserCreateData, type UserUpdateData, type User } from '@/lib/api/admin/users'
import { integrationsApi } from '@/lib/api/admin/integrations'
import type { SSOConnection } from '@/lib/api/auth'
import { getIntegrationIconUrl } from '@/lib/api/integrations'
import { rolesApi, type Role } from '@/lib/api/admin/roles'
import {
  clearValidationError,
  clearValidationErrorsByPrefix,
  getValidationSummaryEntries,
  normalizeValidationErrors,
  normalizeValidationErrorsRaw,
  formatValidationSummaryMessage
} from '@/lib/validation'
import { isValidEmail } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'
import { Checkbox } from '@/components/ui/checkbox'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from '@/components/ui/alert-dialog'
import { Link as LinkIcon, Loader2, Unlink } from 'lucide-react'
import { useCanPerform } from '@/components/permission-guard'
import { FieldError } from '@/components/ui/field'

interface UserDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  user?: User | null // 编辑时传入用户，创建时为 null
  onSuccess?: (user: User) => void
}

function translatePasswordValidationError(
  error: string,
  t: ReturnType<typeof useTranslations>
): string {
  const [key, param] = error.split(':')
  if (key === 'password_min_length') {
    return t('passwordMinLength', { length: param })
  }
  if (key === 'password_require_uppercase') {
    return t('passwordRequireUppercase')
  }
  if (key === 'password_require_number') {
    return t('passwordRequireNumber')
  }
  if (key === 'password_require_special') {
    return t('passwordRequireSpecial')
  }
  if (key === 'password_recently_used') {
    return t('passwordRecentlyUsed')
  }
  return error
}

export function UserDialog({ open, onOpenChange, user, onSuccess }: UserDialogProps) {
  const t = useTranslations('users')
  const commonT = useTranslations('common')
  const authT = useTranslations('auth')
  const tSSO = useTranslations('sso')
  const { canPerform } = useCanPerform()
  const canManageSSO = canPerform('admin:integrations:login:update')

  const isEditing = !!user

  const [currentUser, setCurrentUser] = React.useState<User | null>(null)
  const [roles, setRoles] = React.useState<Role[]>([])
  const [selectedRoles, setSelectedRoles] = React.useState<string[]>([])
  const [formData, setFormData] = React.useState({
    username: '',
    email: '',
    password: '',
    confirmPassword: '',
    is_active: true,
  })
  const [fieldErrors, setFieldErrors] = React.useState<Record<string, string>>({})
  const [isSubmitting, setIsSubmitting] = React.useState(false)
  const [disconnectingId, setDisconnectingId] = React.useState<string | null>(null)

  const summaryEntries = React.useMemo(
    () => getValidationSummaryEntries(fieldErrors, ['username', 'email', 'password', 'confirmPassword', 'roles']),
    [fieldErrors]
  )

  // 加载角色列表
  React.useEffect(() => {
    const fetchRoles = async () => {
      try {
        const data = await rolesApi.getRoles(1, 100)
        setRoles(data.items)
      } catch {
        // 获取角色失败
      }
    }
    void fetchRoles()
  }, [])

  // 当 user 改变或 dialog 打开时重置表单
  React.useEffect(() => {
    if (open) {
      setCurrentUser(user ?? null)
      if (user) {
        setFormData({
          username: user.username,
          email: user.email,
          password: '',
          confirmPassword: '',
          is_active: user.is_active,
        })
        // 设置用户当前的角色
        setSelectedRoles(user.roles?.map(r => r.name) || [])
      } else {
        setFormData({
          username: '',
          email: '',
          password: '',
          confirmPassword: '',
          is_active: true,
        })
        setSelectedRoles([])
      }
      setFieldErrors({})
    }
  }, [open, user])

  const handleDisconnect = async (connectionId: string) => {
    if (!user) return
    try {
      setDisconnectingId(connectionId)
      await integrationsApi.adminDisconnectConnection(connectionId)
      toast.success(tSSO('disconnectSuccess'))
      const updated = await usersApi.getUser(user.id)
      setCurrentUser(updated)
      onSuccess?.(updated)
    } catch {
      // 错误已由 API 客户端处理
    } finally {
      setDisconnectingId(null)
    }
  }
  
  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setFieldErrors({})
    
    // 验证邮箱格式
    if (!isValidEmail(formData.email)) {
      setFieldErrors({ email: authT('invalidEmail') })
      return
    }

    // 验证密码
    if (!isEditing && formData.password.length < 6) {
      setFieldErrors({ password: authT('passwordTooShort') })
      return
    }
    
    if (formData.password && formData.password !== formData.confirmPassword) {
      setFieldErrors({ confirmPassword: authT('passwordMismatch') })
      return
    }
    
    setIsSubmitting(true)
    
    try {
      let result: User
      
      if (isEditing && user) {
        // 编辑用户
        const updateData: UserUpdateData = {
          email: formData.email,
          is_active: formData.is_active,
          roles: selectedRoles,
        }
        if (formData.password) {
          updateData.password = formData.password
        }
        result = await usersApi.updateUser(user.id, updateData)
        toast.success(t('userUpdated'))
      } else {
        // 创建用户
        const createData: UserCreateData = {
          username: formData.username,
          email: formData.email,
          password: formData.password,
          is_active: formData.is_active,
        }
        result = await usersApi.createUser(createData)
        toast.success(t('userCreated'))
      }
      
      onSuccess?.(result)
      onOpenChange(false)
    } catch (error: unknown) {
      const errors = normalizeValidationErrors(error)
      if (Object.keys(errors).length > 0) {
        const rawErrors = normalizeValidationErrorsRaw(error)
        if (rawErrors.password) {
          errors.password = rawErrors.password
            .map((item) => translatePasswordValidationError(item, authT))
            .join('; ')
        }
        setFieldErrors(errors)
      }
    } finally {
      setIsSubmitting(false)
    }
  }
  
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[425px]">
        <DialogHeader>
          <DialogTitle>{isEditing ? t('editUser') : t('createUser')}</DialogTitle>
          <DialogDescription>
            {isEditing ? t('editUserDescription') : t('createUserDescription')}
          </DialogDescription>
        </DialogHeader>
        
        <form onSubmit={handleSubmit} className="grid gap-4">
          {summaryEntries.length > 0 && (
            <div className="rounded-md border border-destructive/30 bg-destructive/5 p-3 space-y-1">
              {summaryEntries.map(([field, message]) => (
                <FieldError key={field}>
                  {formatValidationSummaryMessage(field, message)}
                </FieldError>
              ))}
            </div>
          )}
          <div className="grid gap-2">
            <Label htmlFor="username">{authT('username')}</Label>
            <Input
              id="username"
              value={formData.username}
              onChange={(e) => {
                setFormData({ ...formData, username: e.target.value })
                setFieldErrors((prev) => clearValidationError(prev, 'username'))
              }}
              disabled={isEditing}
              required={!isEditing}
              autoFocus={!isEditing}
              aria-invalid={!!fieldErrors.username}
            />
            <FieldError>{fieldErrors.username}</FieldError>
          </div>
          
          <div className="grid gap-2">
            <Label htmlFor="email">{authT('email')}</Label>
            <Input
              id="email"
              type="email"
              value={formData.email}
              onChange={(e) => {
                setFormData({ ...formData, email: e.target.value })
                setFieldErrors((prev) => clearValidationError(prev, 'email'))
              }}
              required
              autoFocus={isEditing}
              aria-invalid={!!fieldErrors.email}
            />
            <FieldError>{fieldErrors.email}</FieldError>
          </div>
          
          <div className="grid gap-2">
            <Label htmlFor="password">
              {authT('password')}
              {isEditing && <span className="text-muted-foreground ml-1">({t('leaveBlankToKeep')})</span>}
            </Label>
            <Input
              id="password"
              type="password"
              value={formData.password}
              onChange={(e) => {
                setFormData({ ...formData, password: e.target.value })
                setFieldErrors((prev) => clearValidationError(prev, 'password'))
              }}
              required={!isEditing}
              minLength={6}
              aria-invalid={!!fieldErrors.password}
            />
            <FieldError>{fieldErrors.password}</FieldError>
          </div>
          
          <div className="grid gap-2">
            <Label htmlFor="confirmPassword">{authT('confirmPassword')}</Label>
            <Input
              id="confirmPassword"
              type="password"
              value={formData.confirmPassword}
              onChange={(e) => {
                setFormData({ ...formData, confirmPassword: e.target.value })
                setFieldErrors((prev) => clearValidationError(prev, 'confirmPassword'))
              }}
              required={!isEditing && !!formData.password}
              aria-invalid={!!fieldErrors.confirmPassword}
            />
            <FieldError>{fieldErrors.confirmPassword}</FieldError>
          </div>

          {isEditing && canManageSSO && currentUser?.sso_connections && currentUser.sso_connections.length > 0 && (
            <div className="grid gap-2">
              <Label>{tSSO('connectedAccounts')}</Label>
              <div className="space-y-2">
                {currentUser.sso_connections.map((connection: SSOConnection) => (
                  <div
                    key={connection.id}
                    className="flex items-center justify-between rounded-md border px-3 py-2"
                  >
                    <div className="flex items-center gap-3">
                      {getIntegrationIconUrl(connection.integration_provider_type, connection.integration_icon_url) ? (
                        <img
                          src={getIntegrationIconUrl(connection.integration_provider_type, connection.integration_icon_url)!}
                          alt={connection.integration_display_name}
                          className="h-6 w-6 rounded"
                        />
                      ) : (
                        <LinkIcon className="h-5 w-5 text-muted-foreground" />
                      )}
                      <div>
                        <div className="text-sm font-medium break-words">{connection.integration_display_name}</div>
                        {connection.provider_email && (
                          <div className="text-xs text-muted-foreground break-all">{connection.provider_email}</div>
                        )}
                      </div>
                    </div>
                    <AlertDialog>
                      <AlertDialogTrigger
                        render={(props) => (
                          <Button
                            {...props}
                            type="button"
                            variant="outline"
                            size="sm"
                            disabled={disconnectingId === connection.id}
                          >
                            {disconnectingId === connection.id ? (
                              <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                            ) : (
                              <Unlink className="mr-2 h-4 w-4" />
                            )}
                            {tSSO('disconnect')}
                          </Button>
                        )}
                      />
                      <AlertDialogContent>
                        <AlertDialogHeader>
                          <AlertDialogTitle>{tSSO('disconnect')}</AlertDialogTitle>
                          <AlertDialogDescription>
                            {tSSO('disconnectConfirm')}
                          </AlertDialogDescription>
                        </AlertDialogHeader>
                        <AlertDialogFooter>
                          <AlertDialogCancel>{commonT('cancel')}</AlertDialogCancel>
                          <AlertDialogAction
                            variant="destructive"
                            onClick={() => handleDisconnect(connection.id)}
                          >
                            {tSSO('disconnect')}
                          </AlertDialogAction>
                        </AlertDialogFooter>
                      </AlertDialogContent>
                    </AlertDialog>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* 角色选择 */}
          {isEditing && roles.length > 0 && (
            <div className="grid gap-2">
              <Label>{t('role')}</Label>
              <div className="space-y-2 max-h-40 overflow-y-auto rounded-md border p-3">
                <FieldError>{fieldErrors.roles}</FieldError>
                {roles.map((role) => (
                  <div key={role.id} className="flex items-center space-x-2">
                    <Checkbox
                      id={`role-${role.id}`}
                      checked={selectedRoles.includes(role.name)}
                      onCheckedChange={(checked) => {
                        setFieldErrors((prev) => clearValidationErrorsByPrefix(prev, 'roles'))
                        if (checked) {
                          setSelectedRoles([...selectedRoles, role.name])
                        } else {
                          setSelectedRoles(selectedRoles.filter(r => r !== role.name))
                        }
                      }}
                    />
                    <label
                      htmlFor={`role-${role.id}`}
                      className="text-sm font-medium leading-none peer-disabled:cursor-not-allowed peer-disabled:opacity-70 cursor-pointer"
                    >
                      {role.name}
                      {role.description && (
                        <span className="ml-2 text-xs text-muted-foreground">
                          ({role.description})
                        </span>
                      )}
                    </label>
                  </div>
                ))}
              </div>
            </div>
          )}

          <div className="flex items-center justify-between">
            <Label htmlFor="is_active">{t('active')}</Label>
            <Switch
              id="is_active"
              checked={formData.is_active}
              onCheckedChange={(checked) => setFormData({ ...formData, is_active: checked })}
            />
          </div>
          
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              onClick={() => onOpenChange(false)}
              disabled={isSubmitting}
            >
              {commonT('cancel')}
            </Button>
            <Button type="submit" disabled={isSubmitting}>
              {isSubmitting ? (
                <>
                  <Loader2 className="mr-2 size-4 animate-spin" aria-hidden="true" />
                  {commonT('loading')}
                </>
              ) : isEditing ? (
                commonT('save')
              ) : (
                commonT('create')
              )}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
