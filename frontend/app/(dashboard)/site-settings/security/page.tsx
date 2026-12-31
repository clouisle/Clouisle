'use client'

import * as React from 'react'
import { useTranslations } from '@/lib/i18n'
import { toast } from 'sonner'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { NumberInput } from '@/components/ui/number-input'
import { Label } from '@/components/ui/label'
import { Button } from '@/components/ui/button'
import { Switch } from '@/components/ui/switch'
import { Skeleton } from '@/components/ui/skeleton'
import { Select, SelectContent, SelectEmpty, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Loader2 } from 'lucide-react'
import { FieldError } from '@/components/ui/field'
import { Textarea } from '@/components/ui/textarea'
import { siteSettingsApi, type SecuritySettings } from '@/lib/api/admin/site-settings'
import { integrationsApi, type LoginSettings } from '@/lib/api/admin/integrations'
import { rolesApi, type Role } from '@/lib/api/admin/roles'
import { teamsApi } from '@/lib/api/admin/teams'
import type { Team } from '@/lib/api/teams'
import {
  clearValidationError,
  getValidationSummaryEntries,
  mapValidationErrors,
  normalizeValidationErrors,
  formatValidationSummaryMessage
} from '@/lib/validation'
import { PermissionGuard, useCanPerform } from '@/components/permission-guard'
import { LoginSettingsCard } from './_components/login-settings'

const DEFAULT_TEAM_ROLE_OPTIONS: SecuritySettings['default_team_role'][] = ['viewer', 'member', 'admin']
const NO_DEFAULT_TEAM_VALUE = '__none__'

export default function SiteSettingsSecurityPage() {
  const t = useTranslations('siteSettings')
  const { canPerform } = useCanPerform()
  const canUpdate = canPerform('admin:settings:update')
  const canReadLogin = canPerform('admin:integrations:login:read')
  const canUpdateLogin = canPerform('admin:integrations:login:update')

  const [loading, setLoading] = React.useState(true)
  const [settingsLoaded, setSettingsLoaded] = React.useState(false)
  const [saving, setSaving] = React.useState(false)
  const [roles, setRoles] = React.useState<Role[]>([])
  const [teams, setTeams] = React.useState<Team[]>([])
  const [loginSettings, setLoginSettings] = React.useState<LoginSettings | null>(null)
  const [fieldErrors, setFieldErrors] = React.useState<Record<string, string>>({})
  const [settings, setSettings] = React.useState<SecuritySettings>({
    allow_registration: true,
    require_approval: false,
    email_verification: true,
    allow_account_deletion: true,
    default_role_id: '',
    default_team_id: '',
    default_team_role: 'member',
    min_password_length: 8,
  require_uppercase: true,
    require_number: true,
    require_special_char: false,
    session_timeout_days: 30,
    single_session: false,
    max_login_attempts: 5,
    lockout_duration_minutes: 15,
    enable_captcha: false,
    password_expiration_enabled: false,
    password_expiration_days: 90,
    password_expiration_warning_days: 7,
    password_history_count: 5,
  password_min_age_days: 0,
    force_password_change_first_login: false,
    require_totp: false,
    model_endpoint_allowlist_enabled: true,
    ssrf_protection_enabled: true,
    sandbox_network_allowlist_enabled: true,
    model_endpoint_allowlist: [],
    ssrf_allowed_targets: [],
    sandbox_network_allowlist: [],
  })

  const errorPathMap = React.useMemo(
    () => Object.fromEntries(
      Object.keys(settings).flatMap((key) => [
        [key, key],
        [`settings.${key}`, key],
      ])
    ),
    [settings]
  )

  const summaryEntries = React.useMemo(
    () => getValidationSummaryEntries(fieldErrors, [
      'default_role_id',
      'default_team_id',
      'default_team_role',
      'min_password_length',
      'password_expiration_days',
      'password_expiration_warning_days',
      'password_history_count',
      'password_min_age_days',
      'session_timeout_days',
      'max_login_attempts',
      'lockout_duration_minutes',
      'model_endpoint_allowlist',
      'ssrf_allowed_targets',
      'sandbox_network_allowlist',
    ]),
    [fieldErrors]
  )

  const loadSettings = React.useCallback(async () => {
    try {
      setLoading(true)
      setSettingsLoaded(false)
      const [data, rolesData, teamsData, loginData] = await Promise.all([
        siteSettingsApi.getSecurity(),
        rolesApi.getRoles(),
        teamsApi.getTeams(1, 200),
        canReadLogin ? integrationsApi.getLoginSettings() : null,
      ])
      setRoles(rolesData.items)
      setTeams(teamsData.items)
      setLoginSettings(loginData)
      // 确保所有布尔值字段都有明确的值
      setSettings({
        allow_registration: data.allow_registration ?? true,
        require_approval: data.require_approval ?? false,
        email_verification: data.email_verification ?? true,
        allow_account_deletion: data.allow_account_deletion ?? true,
        default_role_id: data.default_role_id ?? '',
        default_team_id: data.default_team_id ?? '',
        default_team_role: data.default_team_role ?? 'member',
        min_password_length: data.min_password_length ?? 8,
        require_uppercase: data.require_uppercase ?? true,
        require_number: data.require_number ?? true,
        require_special_char: data.require_special_char ?? false,
        session_timeout_days: data.session_timeout_days ?? 30,
        single_session: data.single_session ?? false,
        max_login_attempts: data.max_login_attempts ?? 5,
        lockout_duration_minutes: data.lockout_duration_minutes ?? 15,
        enable_captcha: data.enable_captcha ?? false,
        password_expiration_enabled: data.password_expiration_enabled ?? false,
        password_expiration_days: data.password_expiration_days ?? 90,
        password_expiration_warning_days: data.password_expiration_warning_days ?? 7,
        password_history_count: data.password_history_count ?? 5,
        password_min_age_days: data.password_min_age_days ?? 0,
        force_password_change_first_login: data.force_password_change_first_login ?? false,
        require_totp: data.require_totp ?? false,
        model_endpoint_allowlist_enabled: data.model_endpoint_allowlist_enabled !== false,
        ssrf_protection_enabled: data.ssrf_protection_enabled !== false,
        sandbox_network_allowlist_enabled: data.sandbox_network_allowlist_enabled !== false,
        model_endpoint_allowlist: data.model_endpoint_allowlist,
        ssrf_allowed_targets: data.ssrf_allowed_targets ?? [],
        sandbox_network_allowlist: data.sandbox_network_allowlist,
      })
      setSettingsLoaded(true)
    } catch (error) {
      setSettingsLoaded(false)
      console.error('Failed to load settings:', error)
    } finally {
      setLoading(false)
    }
  }, [canReadLogin])

  React.useEffect(() => {
    void loadSettings()
  }, [loadSettings])

  const handleSave = async () => {
    if (!settingsLoaded || saving) return

    const nextErrors: Record<string, string> = {}

    if (settings.min_password_length < 6 || settings.min_password_length > 32) {
      nextErrors.min_password_length = t('rangeError', { min: 6, max: 32 })
    }
    if (settings.password_expiration_enabled) {
      if (settings.password_expiration_days < 1 || settings.password_expiration_days > 365) {
        nextErrors.password_expiration_days = t('rangeError', { min: 1, max: 365 })
      }
      if (settings.password_expiration_warning_days < 1 || settings.password_expiration_warning_days > 30) {
        nextErrors.password_expiration_warning_days = t('rangeError', { min: 1, max: 30 })
      }
      if (settings.password_history_count < 0 || settings.password_history_count > 24) {
        nextErrors.password_history_count = t('rangeError', { min: 0, max: 24 })
      }
      if (settings.password_min_age_days < 0 || settings.password_min_age_days > 30) {
        nextErrors.password_min_age_days = t('rangeError', { min: 0, max: 30 })
      }
    }
    if (settings.session_timeout_days < 1) {
      nextErrors.session_timeout_days = t('minValueError', { min: 1 })
    }
    if (settings.max_login_attempts < 3 || settings.max_login_attempts > 10) {
      nextErrors.max_login_attempts = t('rangeError', { min: 3, max: 10 })
    }
    if (settings.lockout_duration_minutes < 1) {
      nextErrors.lockout_duration_minutes = t('minValueError', { min: 1 })
    }

    if (Object.keys(nextErrors).length > 0) {
      setFieldErrors(nextErrors)
      return
    }

    setFieldErrors({})
    try {
      setSaving(true)
      const modelEndpointAllowlist = Array.from(new Set(
        settings.model_endpoint_allowlist.map((entry) => entry.trim()).filter(Boolean)
      ))
      const ssrfAllowedTargets = Array.from(new Set(
        settings.ssrf_allowed_targets.map((entry) => entry.trim()).filter(Boolean)
      ))
      const sandboxNetworkAllowlist = Array.from(new Set(
        settings.sandbox_network_allowlist.map((entry) => entry.trim()).filter(Boolean)
      ))
      const updatedSettings = await siteSettingsApi.updateSecurity({
        ...settings,
        model_endpoint_allowlist: modelEndpointAllowlist,
        ssrf_allowed_targets: ssrfAllowedTargets,
        sandbox_network_allowlist: sandboxNetworkAllowlist,
      })
      const persistedAllowlist = Array.isArray(updatedSettings.model_endpoint_allowlist)
        ? updatedSettings.model_endpoint_allowlist.filter(
            (entry): entry is string => typeof entry === 'string'
          )
        : modelEndpointAllowlist
      const persistedSsrfTargets = Array.isArray(updatedSettings.ssrf_allowed_targets)
        ? updatedSettings.ssrf_allowed_targets.filter(
            (entry): entry is string => typeof entry === 'string'
          )
        : ssrfAllowedTargets
      const persistedSandboxNetworkAllowlist = Array.isArray(updatedSettings.sandbox_network_allowlist)
        ? updatedSettings.sandbox_network_allowlist.filter(
            (entry): entry is string => typeof entry === 'string'
          )
        : sandboxNetworkAllowlist
      setSettings((current) => ({
        ...current,
        model_endpoint_allowlist: persistedAllowlist,
        ssrf_allowed_targets: persistedSsrfTargets,
        sandbox_network_allowlist: persistedSandboxNetworkAllowlist,
      }))
      toast.success(t('saveSuccess'))
    } catch (error: unknown) {
      const errors = mapValidationErrors(normalizeValidationErrors(error), errorPathMap)
      if (Object.keys(errors).length > 0) {
        setFieldErrors(errors)
      } else {
        toast.error(error instanceof Error && error.message ? error.message : t('saveError'))
      }
      console.error('Failed to save settings:', error)
    } finally {
      setSaving(false)
    }
  }

  const updateSetting = <K extends keyof SecuritySettings>(key: K, value: SecuritySettings[K]) => {
    setSettings(prev => ({ ...prev, [key]: value }))
    setFieldErrors((prev) => clearValidationError(prev, key))
  }

  if (loading) {
    return (
      <div className="space-y-6">
        {[1, 2, 3].map((i) => (
          <Card key={i}>
            <CardHeader>
              <Skeleton className="h-6 w-32" />
              <Skeleton className="h-4 w-48" />
            </CardHeader>
            <CardContent className="space-y-4">
              <Skeleton className="h-10 w-32" />
              <Skeleton className="h-10 w-full" />
            </CardContent>
          </Card>
        ))}
      </div>
    )
  }

  return (
    <div className="space-y-6">
      {summaryEntries.length > 0 && (
        <div className="rounded-md border border-destructive/30 bg-destructive/5 p-3 space-y-1">
          {summaryEntries.map(([field, message]) => (
            <FieldError key={field}>{formatValidationSummaryMessage(field, message)}</FieldError>
          ))}
        </div>
      )}
      {canReadLogin && loginSettings && <LoginSettingsCard settings={loginSettings} onSettingsChange={setLoginSettings} canUpdate={canUpdateLogin} />}
      <Card>
        <CardHeader>
          <CardTitle>{t('registration')}</CardTitle>
          <CardDescription>{t('registrationDescription')}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex items-center justify-between">
            <div className="space-y-0.5">
              <Label>{t('allowRegistration')}</Label>
              <p className="text-sm text-muted-foreground">{t('allowRegistrationDescription')}</p>
            </div>
            <Switch
              checked={settings.allow_registration}
              onCheckedChange={(checked) => updateSetting('allow_registration', checked)}
              disabled={!canUpdate}
            />
          </div>
          <div className="flex items-center justify-between">
            <div className="space-y-0.5">
              <Label>{t('requireApproval')}</Label>
              <p className="text-sm text-muted-foreground">{t('requireApprovalDescription')}</p>
            </div>
            <Switch
              checked={settings.require_approval}
              onCheckedChange={(checked) => updateSetting('require_approval', checked)}
              disabled={!canUpdate}
            />
          </div>
          <div className="flex items-center justify-between">
            <div className="space-y-0.5">
              <Label>{t('emailVerification')}</Label>
              <p className="text-sm text-muted-foreground">{t('emailVerificationDescription')}</p>
            </div>
            <Switch
              checked={settings.email_verification}
              onCheckedChange={(checked) => updateSetting('email_verification', checked)}
              disabled={!canUpdate}
            />
          </div>
          <div className="flex items-center justify-between">
            <div className="space-y-0.5">
              <Label>{t('allowAccountDeletion')}</Label>
              <p className="text-sm text-muted-foreground">{t('allowAccountDeletionDescription')}</p>
            </div>
            <Switch
              checked={settings.allow_account_deletion}
              onCheckedChange={(checked) => updateSetting('allow_account_deletion', checked)}
              disabled={!canUpdate}
            />
          </div>
          <div className="space-y-2">
            <div className="flex items-center justify-between gap-4">
              <div className="space-y-0.5">
                <Label>{t('defaultRole')}</Label>
                <p className="text-sm text-muted-foreground">{t('defaultRoleDescription')}</p>
              </div>
              <Select
                value={settings.default_role_id}
                onValueChange={(value) => updateSetting('default_role_id', value ?? '')}
                disabled={!canUpdate}
              >
                <SelectTrigger className="w-48">
                  <SelectValue>
                    {roles.find((r) => r.id === settings.default_role_id)?.name}
                  </SelectValue>
                </SelectTrigger>
                <SelectContent alignItemWithTrigger={false}>
                  {roles.map((role) => (
                    <SelectItem key={role.id} value={role.id}>
                      {role.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <FieldError>{fieldErrors.default_role_id}</FieldError>
          </div>
          <div className="space-y-2">
            <div className="flex items-center justify-between gap-4">
              <div className="space-y-0.5">
                <Label>{t('defaultTeam')}</Label>
                <p className="text-sm text-muted-foreground">{t('defaultTeamDescription')}</p>
              </div>
              <Select
                value={settings.default_team_id || NO_DEFAULT_TEAM_VALUE}
                onValueChange={(value) => updateSetting('default_team_id', !value || value === NO_DEFAULT_TEAM_VALUE ? '' : value)}
                disabled={!canUpdate}
              >
                <SelectTrigger className="w-48" aria-invalid={!!fieldErrors.default_team_id}>
                  <SelectValue>
                    {teams.find((team) => team.id === settings.default_team_id)?.name || t('noDefaultTeam')}
                  </SelectValue>
                </SelectTrigger>
                <SelectContent alignItemWithTrigger={false}>
                  <SelectItem value={NO_DEFAULT_TEAM_VALUE}>{t('noDefaultTeam')}</SelectItem>
                  {teams.length > 0 ? (
                    teams.map((team) => (
                      <SelectItem key={team.id} value={team.id}>
                        {team.name}
                      </SelectItem>
                    ))
                  ) : (
                    <SelectEmpty>{t('noTeams')}</SelectEmpty>
                  )}
                </SelectContent>
              </Select>
            </div>
            <FieldError>{fieldErrors.default_team_id}</FieldError>
          </div>
          <div className="space-y-2">
            <div className="flex items-center justify-between gap-4">
              <div className="space-y-0.5">
                <Label>{t('defaultTeamRole')}</Label>
                <p className="text-sm text-muted-foreground">{t('defaultTeamRoleDescription')}</p>
              </div>
              <Select
                value={settings.default_team_role}
                onValueChange={(value) => updateSetting('default_team_role', value as SecuritySettings['default_team_role'])}
                disabled={!canUpdate || !settings.default_team_id}
              >
                <SelectTrigger className="w-48" aria-invalid={!!fieldErrors.default_team_role}>
                  <SelectValue>{t(`teamRole${settings.default_team_role}`)}</SelectValue>
                </SelectTrigger>
                <SelectContent alignItemWithTrigger={false}>
                  {DEFAULT_TEAM_ROLE_OPTIONS.map((role) => (
                    <SelectItem key={role} value={role}>
                      {t(`teamRole${role}`)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <FieldError>{fieldErrors.default_team_role}</FieldError>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>{t('passwordPolicy')}</CardTitle>
          <CardDescription>{t('passwordPolicyDescription')}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="space-y-2">
            <Label htmlFor="minLength">{t('minPasswordLength')}</Label>
            <NumberInput
              id="minLength"
        value={settings.min_password_length}
            onChange={(value) => updateSetting('min_password_length', value === '' ? 8 : value)}
              min={6}
              max={32}
              className="w-32"
              disabled={!canUpdate}
              aria-invalid={!!fieldErrors.min_password_length}
            />
            <FieldError>{fieldErrors.min_password_length}</FieldError>
          </div>
          <div className="flex items-center justify-between">
            <div className="space-y-0.5">
              <Label>{t('requireUppercase')}</Label>
              <p className="text-sm text-muted-foreground">{t('requireUppercaseDescription')}</p>
            </div>
            <Switch
              checked={settings.require_uppercase}
              onCheckedChange={(checked) => updateSetting('require_uppercase', checked)}
              disabled={!canUpdate}
            />
          </div>
          <div className="flex items-center justify-between">
            <div className="space-y-0.5">
              <Label>{t('requireNumber')}</Label>
              <p className="text-sm text-muted-foreground">{t('requireNumberDescription')}</p>
            </div>
            <Switch
              checked={settings.require_number}
              onCheckedChange={(checked) => updateSetting('require_number', checked)}
              disabled={!canUpdate}
            />
          </div>
          <div className="flex items-center justify-between">
            <div className="space-y-0.5">
              <Label>{t('requireSpecialChar')}</Label>
              <p className="text-sm text-muted-foreground">{t('requireSpecialCharDescription')}</p>
            </div>
            <Switch
              checked={settings.require_special_char}
              onCheckedChange={(checked) => updateSetting('require_special_char', checked)}
              disabled={!canUpdate}
            />
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>{t('passwordExpiration')}</CardTitle>
          <CardDescription>{t('passwordExpirationDescription')}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex items-center justify-between">
            <div className="space-y-0.5">
              <Label>{t('passwordExpirationEnabled')}</Label>
              <p className="text-sm text-muted-foreground">{t('passwordExpirationEnabledDescription')}</p>
            </div>
            <Switch
              checked={settings.password_expiration_enabled}
              onCheckedChange={(checked) => updateSetting('password_expiration_enabled', checked)}
              disabled={!canUpdate}
            />
          </div>
          <div className="flex items-center justify-between">
            <div className="space-y-0.5">
              <Label>{t('forcePasswordChangeFirstLogin')}</Label>
              <p className="text-sm text-muted-foreground">{t('forcePasswordChangeFirstLoginDescription')}</p>
            </div>
            <Switch
              checked={settings.force_password_change_first_login}
              onCheckedChange={(checked) => updateSetting('force_password_change_first_login', checked)}
              disabled={!canUpdate}
            />
          </div>
          {settings.password_expiration_enabled && (
            <>
              <div className="space-y-2">
                <Label htmlFor="expirationDays">{t('passwordExpirationDays')}</Label>
                <p className="text-sm text-muted-foreground">{t('passwordExpirationDaysDescription')}</p>
                <div className="flex items-center gap-2">
                  <NumberInput
                    id="expirationDays"
          value={settings.password_expiration_days}
                    onChange={(value) => updateSetting('password_expiration_days', value === '' ? 90 : value)}
                    min={1}
                    max={365}
                    className="w-32"
                    disabled={!canUpdate}
                    aria-invalid={!!fieldErrors.password_expiration_days}
                  />
                  <span className="text-sm text-muted-foreground">{t('days')}</span>
                </div>
                <FieldError>{fieldErrors.password_expiration_days}</FieldError>
              </div>
              <div className="space-y-2">
                <Label htmlFor="warningDays">{t('passwordExpirationWarningDays')}</Label>
                <p className="text-sm text-muted-foreground">{t('passwordExpirationWarningDaysDescription')}</p>
                <div className="flex items-center gap-2">
                  <NumberInput
                    id="warningDays"
                    value={settings.password_expiration_warning_days}
                    onChange={(value) => updateSetting('password_expiration_warning_days', value === '' ? 7 : value)}
                    min={1}
                    max={30}
                    className="w-32"
                    disabled={!canUpdate}
                    aria-invalid={!!fieldErrors.password_expiration_warning_days}
                  />
                  <span className="text-sm text-muted-foreground">{t('days')}</span>
                </div>
                <FieldError>{fieldErrors.password_expiration_warning_days}</FieldError>
              </div>
              <div className="space-y-2">
                <Label htmlFor="historyCount">{t('passwordHistoryCount')}</Label>
                <p className="text-sm text-muted-foreground">{t('passwordHistoryCountDescription')}</p>
                <NumberInput
                  id="historyCount"
                  value={settings.password_history_count}
                  onChange={(value) => updateSetting('password_history_count', value === '' ? 5 : value)}
                  min={0}
                  max={24}
                  className="w-32"
                  disabled={!canUpdate}
                  aria-invalid={!!fieldErrors.password_history_count}
                />
                <FieldError>{fieldErrors.password_history_count}</FieldError>
              </div>
              <div className="space-y-2">
                <Label htmlFor="minAgeDays">{t('passwordMinAgeDays')}</Label>
                <p className="text-sm text-muted-foreground">{t('passwordMinAgeDaysDescription')}</p>
                <div className="flex items-center gap-2">
                  <NumberInput
                    id="minAgeDays"
                    value={settings.password_min_age_days}
                    onChange={(value) => updateSetting('password_min_age_days', value === '' ? 0 : value)}
                    min={0}
                    max={30}
                    className="w-32"
                    disabled={!canUpdate}
                    aria-invalid={!!fieldErrors.password_min_age_days}
                  />
                  <span className="text-sm text-muted-foreground">{t('days')}</span>
                </div>
                <FieldError>{fieldErrors.password_min_age_days}</FieldError>
              </div>
            </>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>{t('sessionSettings')}</CardTitle>
          <CardDescription>{t('sessionSettingsDescription')}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="space-y-2">
            <Label htmlFor="sessionTimeout">{t('sessionTimeout')}</Label>
            <div className="flex items-center gap-2">
              <NumberInput
                id="sessionTimeout"
                value={settings.session_timeout_days}
                onChange={(value) => updateSetting('session_timeout_days', value === '' ? 30 : value)}
                min={1}
                className="w-32"
                disabled={!canUpdate}
                aria-invalid={!!fieldErrors.session_timeout_days}
              />
              <span className="text-sm text-muted-foreground">{t('days')}</span>
            </div>
            <FieldError>{fieldErrors.session_timeout_days}</FieldError>
          </div>
          <div className="flex items-center justify-between">
            <div className="space-y-0.5">
              <Label>{t('singleSession')}</Label>
              <p className="text-sm text-muted-foreground">{t('singleSessionDescription')}</p>
            </div>
            <Switch
              checked={settings.single_session}
              onCheckedChange={(checked) => updateSetting('single_session', checked)}
              disabled={!canUpdate}
            />
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>{t('modelEndpointAllowlist')}</CardTitle>
          <CardDescription>{t('modelEndpointAllowlistDescription')}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <div className="flex items-center justify-between">
            <div className="space-y-0.5">
              <Label htmlFor="modelEndpointAllowlistEnabled">{t('modelEndpointAllowlistEnabled')}</Label>
              <p className="text-sm text-muted-foreground">{t('modelEndpointAllowlistEnabledDescription')}</p>
            </div>
            <Switch
              id="modelEndpointAllowlistEnabled"
              checked={settings.model_endpoint_allowlist_enabled}
              onCheckedChange={(checked) => updateSetting('model_endpoint_allowlist_enabled', checked)}
              disabled={!canUpdate}
            />
          </div>
          {!settings.model_endpoint_allowlist_enabled && (
            <p className="text-sm text-destructive" role="note">
              {t('modelEndpointAllowlistDisabledWarning')}
            </p>
          )}
          <Label htmlFor="modelEndpointAllowlist">{t('modelEndpointAllowlistOrigins')}</Label>
          <Textarea
            id="modelEndpointAllowlist"
            value={settings.model_endpoint_allowlist.join('\n')}
            onChange={(event) => updateSetting(
              'model_endpoint_allowlist',
              event.target.value.split('\n')
            )}
            placeholder={t('modelEndpointAllowlistPlaceholder')}
            rows={8}
            disabled={!canUpdate || !settings.model_endpoint_allowlist_enabled}
            aria-invalid={!!fieldErrors.model_endpoint_allowlist}
          />
          <p className="text-sm text-muted-foreground">
            {t('modelEndpointAllowlistHint')}
          </p>
          <FieldError>{fieldErrors.model_endpoint_allowlist}</FieldError>
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle>{t('sandboxNetworkAllowlist')}</CardTitle>
          <CardDescription>{t('sandboxNetworkAllowlistDescription')}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <div className="flex items-center justify-between">
            <div className="space-y-0.5">
              <Label htmlFor="sandboxNetworkAllowlistEnabled">{t('sandboxNetworkAllowlistEnabled')}</Label>
              <p className="text-sm text-muted-foreground">{t('sandboxNetworkAllowlistEnabledDescription')}</p>
            </div>
            <Switch
              id="sandboxNetworkAllowlistEnabled"
              checked={settings.sandbox_network_allowlist_enabled}
              onCheckedChange={(checked) => updateSetting('sandbox_network_allowlist_enabled', checked)}
              disabled={!canUpdate}
            />
          </div>
          {!settings.sandbox_network_allowlist_enabled && (
            <p className="text-sm text-destructive" role="note">
              {t('sandboxNetworkAllowlistDisabledWarning')}
            </p>
          )}
          <Label htmlFor="sandboxNetworkAllowlist">{t('sandboxNetworkAllowlistEntries')}</Label>
          <Textarea
            id="sandboxNetworkAllowlist"
            value={settings.sandbox_network_allowlist.join('\n')}
            onChange={(event) => updateSetting(
              'sandbox_network_allowlist',
              event.target.value.split('\n')
            )}
            placeholder={t('sandboxNetworkAllowlistPlaceholder')}
            rows={6}
            disabled={!canUpdate || !settings.sandbox_network_allowlist_enabled}
            aria-invalid={!!fieldErrors.sandbox_network_allowlist}
          />
          <p className="text-sm text-muted-foreground">
            {t('sandboxNetworkAllowlistHint')}
          </p>
          <FieldError>{fieldErrors.sandbox_network_allowlist}</FieldError>
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle>{t('ssrfAllowedTargets')}</CardTitle>
          <CardDescription>{t('ssrfAllowedTargetsDescription')}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <div className="flex items-center justify-between">
            <div className="space-y-0.5">
              <Label htmlFor="ssrfProtectionEnabled">{t('ssrfProtectionEnabled')}</Label>
              <p className="text-sm text-muted-foreground">{t('ssrfProtectionEnabledDescription')}</p>
            </div>
            <Switch
              id="ssrfProtectionEnabled"
              checked={settings.ssrf_protection_enabled}
              onCheckedChange={(checked) => updateSetting('ssrf_protection_enabled', checked)}
              disabled={!canUpdate}
            />
          </div>
          {!settings.ssrf_protection_enabled && (
            <p className="text-sm text-destructive" role="note">
              {t('ssrfProtectionDisabledWarning')}
            </p>
          )}
          <Label htmlFor="ssrfAllowedTargets">{t('ssrfAllowedTargetsEntries')}</Label>
          <Textarea
            id="ssrfAllowedTargets"
            value={settings.ssrf_allowed_targets.join('\n')}
            onChange={(event) => updateSetting(
              'ssrf_allowed_targets',
              event.target.value.split('\n')
            )}
            placeholder={t('ssrfAllowedTargetsPlaceholder')}
            rows={6}
            disabled={!canUpdate || !settings.ssrf_protection_enabled}
            aria-invalid={!!fieldErrors.ssrf_allowed_targets}
          />
          <p className="text-sm text-muted-foreground">
            {t('ssrfAllowedTargetsHint')}
          </p>
          <FieldError>{fieldErrors.ssrf_allowed_targets}</FieldError>
        </CardContent>
      </Card>


      <Card>
        <CardHeader>
          <CardTitle>{t('loginSecurity')}</CardTitle>
          <CardDescription>{t('loginSecurityDescription')}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="space-y-2">
            <Label htmlFor="maxAttempts">{t('maxLoginAttempts')}</Label>
            <NumberInput
              id="maxAttempts"
              value={settings.max_login_attempts}
              onChange={(value) => updateSetting('max_login_attempts', value === '' ? 5 : value)}
              min={3}
              max={10}
              className="w-32"
              disabled={!canUpdate}
              aria-invalid={!!fieldErrors.max_login_attempts}
            />
            <FieldError>{fieldErrors.max_login_attempts}</FieldError>
          </div>
          <div className="space-y-2">
            <Label htmlFor="lockoutDuration">{t('lockoutDuration')}</Label>
            <div className="flex items-center gap-2">
              <NumberInput
                id="lockoutDuration"
                value={settings.lockout_duration_minutes}
                onChange={(value) => updateSetting('lockout_duration_minutes', value === '' ? 15 : value)}
                min={1}
                className="w-32"
                disabled={!canUpdate}
                aria-invalid={!!fieldErrors.lockout_duration_minutes}
              />
              <span className="text-sm text-muted-foreground">{t('minutes')}</span>
            </div>
            <FieldError>{fieldErrors.lockout_duration_minutes}</FieldError>
          </div>
          <div className="flex items-center justify-between">
            <div className="space-y-0.5">
              <Label>{t('enableCaptcha')}</Label>
              <p className="text-sm text-muted-foreground">{t('enableCaptchaDescription')}</p>
            </div>
            <Switch
              checked={settings.enable_captcha}
              onCheckedChange={(checked) => updateSetting('enable_captcha', checked)}
              disabled={!canUpdate}
            />
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>{t('twoFactorAuthentication')}</CardTitle>
          <CardDescription>{t('twoFactorAuthenticationDescription')}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex items-center justify-between">
            <div className="space-y-0.5">
              <Label>{t('requireTOTP')}</Label>
              <p className="text-sm text-muted-foreground">{t('requireTOTPDescription')}</p>
            </div>
            <Switch
              checked={settings.require_totp}
              onCheckedChange={(checked) => updateSetting('require_totp', checked)}
              disabled={!canUpdate}
            />
          </div>
        </CardContent>
      </Card>


      <PermissionGuard permission="admin:settings:update">
        <div className="flex justify-end">
          <Button onClick={handleSave} disabled={saving || !settingsLoaded}>
            {saving && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
            {t('saveChanges')}
          </Button>
        </div>
      </PermissionGuard>
    </div>
  )
}
