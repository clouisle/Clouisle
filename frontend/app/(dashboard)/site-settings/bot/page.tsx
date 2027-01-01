'use client'

import * as React from 'react'
import { useTranslations } from '@/lib/i18n'
import { toast } from 'sonner'
import { Bot, HelpCircle, Loader2 } from 'lucide-react'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { NumberInput } from '@/components/ui/number-input'
import { FieldError } from '@/components/ui/field'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { siteSettingsApi, type BotSiteSettings } from '@/lib/api/admin/site-settings'
import { useCanPerform } from '@/components/permission-guard'
import {
  clearValidationError,
  mapValidationErrors,
  normalizeValidationErrors,
} from '@/lib/validation'

const DEFAULT_BOT_SETTINGS: BotSiteSettings = {
  bot_triggers_enabled: true,
  bot_trigger_max_active_per_user: 10,
  bot_trigger_min_interval_seconds: 900,
  bot_trigger_default_interval_seconds: 1800,
  bot_trigger_sweep_batch_size: 50,
  bot_trigger_sweep_concurrency: 5,
  bot_trigger_inactive_pause_days: 30,
  bot_trigger_inactive_grace_hours: 24,
  bot_trigger_scripts_enabled: true,
  bot_trigger_script_timeout_seconds: 10,
  bot_trigger_script_allow_network: false,
  bot_trigger_script_max_code_chars: 10000,
}

function LabelWithHint({
  htmlFor,
  label,
  hint,
}: {
  htmlFor?: string
  label: string
  hint: string
}) {
  const t = useTranslations('siteSettings')
  const hintId = htmlFor ? `${htmlFor}-hint` : undefined
  return (
    <div className="flex items-center gap-1.5">
      <Label htmlFor={htmlFor}>{label}</Label>
      {hintId && (
        <span id={hintId} className="sr-only">
          {hint}
        </span>
      )}
      <Tooltip>
        <TooltipTrigger
          type="button"
          aria-label={t('botSettings.helpLabel', { label })}
          aria-describedby={hintId}
          className="rounded-sm text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <HelpCircle className="size-3.5" aria-hidden="true" />
        </TooltipTrigger>
        <TooltipContent>{hint}</TooltipContent>
      </Tooltip>
    </div>
  )
}

export default function SiteSettingsBotPage() {
  const t = useTranslations('siteSettings')
  const { canPerform } = useCanPerform()
  const canUpdateSettings = canPerform('admin:settings:update')

  const [loading, setLoading] = React.useState(true)
  const [settingsReady, setSettingsReady] = React.useState(false)
  const [settingsLoadFailed, setSettingsLoadFailed] = React.useState(false)
  const [saving, setSaving] = React.useState(false)
  const [fieldErrors, setFieldErrors] = React.useState<Record<string, string>>({})
  const [settings, setSettings] = React.useState<BotSiteSettings>(DEFAULT_BOT_SETTINGS)

  const loadData = React.useCallback(async () => {
    setLoading(true)
    setSettingsReady(false)
    setSettingsLoadFailed(false)
    try {
      const value = await siteSettingsApi.getBot()
      setSettings(value)
      setSettingsReady(true)
    } catch (error) {
      setSettingsLoadFailed(true)
      console.error('Failed to load bot settings:', error)
    } finally {
      setLoading(false)
    }
  }, [])

  React.useEffect(() => {
    void loadData()
  }, [loadData])

  const handleSave = async () => {
    if (!canUpdateSettings || !settingsReady) return
    setFieldErrors({})
    if (settings.bot_trigger_default_interval_seconds < settings.bot_trigger_min_interval_seconds) {
      setFieldErrors({
        bot_trigger_default_interval_seconds: t('botSettings.defaultBelowMin'),
      })
      return
    }

    try {
      setSaving(true)
      await siteSettingsApi.updateBot({
        bot_triggers_enabled: settings.bot_triggers_enabled,
        bot_trigger_max_active_per_user: settings.bot_trigger_max_active_per_user,
        bot_trigger_min_interval_seconds: settings.bot_trigger_min_interval_seconds,
        bot_trigger_default_interval_seconds: settings.bot_trigger_default_interval_seconds,
        bot_trigger_sweep_batch_size: settings.bot_trigger_sweep_batch_size,
        bot_trigger_sweep_concurrency: settings.bot_trigger_sweep_concurrency,
        bot_trigger_inactive_pause_days: settings.bot_trigger_inactive_pause_days,
        bot_trigger_inactive_grace_hours: settings.bot_trigger_inactive_grace_hours,
        bot_trigger_scripts_enabled: settings.bot_trigger_scripts_enabled,
        bot_trigger_script_timeout_seconds: settings.bot_trigger_script_timeout_seconds,
        bot_trigger_script_allow_network: settings.bot_trigger_script_allow_network,
        bot_trigger_script_max_code_chars: settings.bot_trigger_script_max_code_chars,
      })
      toast.success(t('saveSuccess'))
    } catch (error: unknown) {
      const errors = mapValidationErrors(normalizeValidationErrors(error), {
        bot_triggers_enabled: 'bot_triggers_enabled',
        bot_trigger_max_active_per_user: 'bot_trigger_max_active_per_user',
        bot_trigger_min_interval_seconds: 'bot_trigger_min_interval_seconds',
        bot_trigger_default_interval_seconds: 'bot_trigger_default_interval_seconds',
        bot_trigger_sweep_batch_size: 'bot_trigger_sweep_batch_size',
        bot_trigger_sweep_concurrency: 'bot_trigger_sweep_concurrency',
        bot_trigger_inactive_pause_days: 'bot_trigger_inactive_pause_days',
        bot_trigger_inactive_grace_hours: 'bot_trigger_inactive_grace_hours',
        bot_trigger_scripts_enabled: 'bot_trigger_scripts_enabled',
        bot_trigger_script_timeout_seconds: 'bot_trigger_script_timeout_seconds',
        bot_trigger_script_allow_network: 'bot_trigger_script_allow_network',
        bot_trigger_script_max_code_chars: 'bot_trigger_script_max_code_chars',
        'settings.bot_triggers_enabled': 'bot_triggers_enabled',
        'settings.bot_trigger_max_active_per_user': 'bot_trigger_max_active_per_user',
        'settings.bot_trigger_min_interval_seconds': 'bot_trigger_min_interval_seconds',
        'settings.bot_trigger_default_interval_seconds': 'bot_trigger_default_interval_seconds',
        'settings.bot_trigger_sweep_batch_size': 'bot_trigger_sweep_batch_size',
        'settings.bot_trigger_sweep_concurrency': 'bot_trigger_sweep_concurrency',
        'settings.bot_trigger_inactive_pause_days': 'bot_trigger_inactive_pause_days',
        'settings.bot_trigger_inactive_grace_hours': 'bot_trigger_inactive_grace_hours',
        'settings.bot_trigger_scripts_enabled': 'bot_trigger_scripts_enabled',
        'settings.bot_trigger_script_timeout_seconds': 'bot_trigger_script_timeout_seconds',
        'settings.bot_trigger_script_allow_network': 'bot_trigger_script_allow_network',
        'settings.bot_trigger_script_max_code_chars': 'bot_trigger_script_max_code_chars',
      })
      if (Object.keys(errors).length > 0) {
        setFieldErrors(errors)
      } else {
        toast.error(error instanceof Error ? error.message : t('saveError'))
      }
      console.error('Failed to save bot settings:', error)
    } finally {
      setSaving(false)
    }
  }

  if (loading) {
    return (
      <div className="space-y-6">
        <Skeleton className="h-96 w-full" />
      </div>
    )
  }

  if (settingsLoadFailed || !settingsReady) {
    return (
      <div className="space-y-4">
        <p className="text-sm text-destructive">{t('loadError')}</p>
        <Button onClick={loadData}>{t('retry')}</Button>
      </div>
    )
  }

  const updateNumberField = (
    key: keyof Omit<
      BotSiteSettings,
      'bot_triggers_enabled' | 'bot_trigger_scripts_enabled' | 'bot_trigger_script_allow_network'
    >,
    fallback: number
  ) => (
    val: number | ''
  ) => {
    setSettings((prev) => ({ ...prev, [key]: val === '' ? fallback : val }))
    setFieldErrors((prev) => {
      let next = clearValidationError(prev, key)
      if (
        key === 'bot_trigger_min_interval_seconds' ||
        key === 'bot_trigger_default_interval_seconds'
      ) {
        next = clearValidationError(next, 'bot_trigger_min_interval_seconds')
        next = clearValidationError(next, 'bot_trigger_default_interval_seconds')
      }
      return next
    })
  }

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader>
          <div className="flex items-center gap-2">
            <Bot className="h-5 w-5 text-primary" />
            <CardTitle>{t('botSettings.title')}</CardTitle>
          </div>
          <CardDescription>{t('botSettings.description')}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-6">
          <div className="flex items-center justify-between">
            <LabelWithHint
              htmlFor="bot-triggers-enabled"
              label={t('botSettings.enabled')}
              hint={t('botSettings.enabledDesc')}
            />
            <Switch
              id="bot-triggers-enabled"
              aria-describedby="bot-triggers-enabled-hint"
              checked={settings.bot_triggers_enabled}
              onCheckedChange={(checked) =>
                setSettings((prev) => ({ ...prev, bot_triggers_enabled: checked }))
              }
              disabled={!canUpdateSettings || saving}
            />
          </div>

          <div className="grid gap-6 md:grid-cols-2">
            <div className="space-y-2">
              <LabelWithHint
                htmlFor="bot-max-active"
                label={t('botSettings.maxActivePerUser')}
                hint={t('botSettings.maxActivePerUserHint')}
              />
              <NumberInput
                id="bot-max-active"
                aria-describedby="bot-max-active-hint"
                value={settings.bot_trigger_max_active_per_user}
                onChange={updateNumberField('bot_trigger_max_active_per_user', 10)}
                min={1}
                max={200}
                disabled={!canUpdateSettings || saving}
                aria-invalid={!!fieldErrors.bot_trigger_max_active_per_user}
              />
              <FieldError>{fieldErrors.bot_trigger_max_active_per_user}</FieldError>
            </div>

            <div className="space-y-2">
              <LabelWithHint
                htmlFor="bot-min-interval"
                label={t('botSettings.minIntervalSeconds')}
                hint={t('botSettings.minIntervalSecondsHint')}
              />
              <NumberInput
                id="bot-min-interval"
                aria-describedby="bot-min-interval-hint"
                value={settings.bot_trigger_min_interval_seconds}
                onChange={updateNumberField('bot_trigger_min_interval_seconds', 900)}
                min={60}
                max={86400}
                disabled={!canUpdateSettings || saving}
                aria-invalid={!!fieldErrors.bot_trigger_min_interval_seconds}
              />
              <FieldError>{fieldErrors.bot_trigger_min_interval_seconds}</FieldError>
            </div>

            <div className="space-y-2">
              <LabelWithHint
                htmlFor="bot-default-interval"
                label={t('botSettings.defaultIntervalSeconds')}
                hint={t('botSettings.defaultIntervalSecondsHint')}
              />
              <NumberInput
                id="bot-default-interval"
                aria-describedby="bot-default-interval-hint"
                value={settings.bot_trigger_default_interval_seconds}
                onChange={updateNumberField('bot_trigger_default_interval_seconds', 1800)}
                min={60}
                max={604800}
                disabled={!canUpdateSettings || saving}
                aria-invalid={!!fieldErrors.bot_trigger_default_interval_seconds}
              />
              <FieldError>{fieldErrors.bot_trigger_default_interval_seconds}</FieldError>
            </div>

            <div className="space-y-2">
              <LabelWithHint
                htmlFor="bot-sweep-batch"
                label={t('botSettings.sweepBatchSize')}
                hint={t('botSettings.sweepBatchSizeHint')}
              />
              <NumberInput
                id="bot-sweep-batch"
                aria-describedby="bot-sweep-batch-hint"
                value={settings.bot_trigger_sweep_batch_size}
                onChange={updateNumberField('bot_trigger_sweep_batch_size', 50)}
                min={1}
                max={500}
                disabled={!canUpdateSettings || saving}
                aria-invalid={!!fieldErrors.bot_trigger_sweep_batch_size}
              />
              <FieldError>{fieldErrors.bot_trigger_sweep_batch_size}</FieldError>
            </div>

            <div className="space-y-2">
              <LabelWithHint
                htmlFor="bot-sweep-concurrency"
                label={t('botSettings.sweepConcurrency')}
                hint={t('botSettings.sweepConcurrencyHint')}
              />
              <NumberInput
                id="bot-sweep-concurrency"
                aria-describedby="bot-sweep-concurrency-hint"
                value={settings.bot_trigger_sweep_concurrency}
                onChange={updateNumberField('bot_trigger_sweep_concurrency', 5)}
                min={1}
                max={32}
                disabled={!canUpdateSettings || saving}
                aria-invalid={!!fieldErrors.bot_trigger_sweep_concurrency}
              />
              <FieldError>{fieldErrors.bot_trigger_sweep_concurrency}</FieldError>
            </div>

            <div className="space-y-2">
              <LabelWithHint
                htmlFor="bot-inactive-pause-days"
                label={t('botSettings.inactivePauseDays')}
                hint={t('botSettings.inactivePauseDaysHint')}
              />
              <NumberInput
                id="bot-inactive-pause-days"
                aria-describedby="bot-inactive-pause-days-hint"
                value={settings.bot_trigger_inactive_pause_days}
                onChange={updateNumberField('bot_trigger_inactive_pause_days', 30)}
                min={0}
                max={365}
                disabled={!canUpdateSettings || saving}
                aria-invalid={!!fieldErrors.bot_trigger_inactive_pause_days}
              />
              <FieldError>{fieldErrors.bot_trigger_inactive_pause_days}</FieldError>
            </div>

            <div className="space-y-2">
              <LabelWithHint
                htmlFor="bot-inactive-grace-hours"
                label={t('botSettings.inactiveGraceHours')}
                hint={t('botSettings.inactiveGraceHoursHint')}
              />
              <NumberInput
                id="bot-inactive-grace-hours"
                aria-describedby="bot-inactive-grace-hours-hint"
                value={settings.bot_trigger_inactive_grace_hours}
                onChange={updateNumberField('bot_trigger_inactive_grace_hours', 24)}
                min={0}
                max={168}
                disabled={!canUpdateSettings || saving}
                aria-invalid={!!fieldErrors.bot_trigger_inactive_grace_hours}
              />
              <FieldError>{fieldErrors.bot_trigger_inactive_grace_hours}</FieldError>
            </div>
          </div>

          <div className="space-y-4 border-t pt-6">
            <div className="flex items-center justify-between">
              <LabelWithHint
                htmlFor="bot-scripts-enabled"
                label={t('botSettings.scriptsEnabled')}
                hint={t('botSettings.scriptsEnabledHint')}
              />
              <Switch
                id="bot-scripts-enabled"
                aria-describedby="bot-scripts-enabled-hint"
                checked={settings.bot_trigger_scripts_enabled}
                onCheckedChange={(checked) =>
                  setSettings((prev) => ({ ...prev, bot_trigger_scripts_enabled: checked }))
                }
                disabled={!canUpdateSettings || saving}
              />
            </div>

            <div className="flex items-center justify-between">
              <LabelWithHint
                htmlFor="bot-script-allow-network"
                label={t('botSettings.scriptAllowNetwork')}
                hint={t('botSettings.scriptAllowNetworkHint')}
              />
              <Switch
                id="bot-script-allow-network"
                aria-describedby="bot-script-allow-network-hint"
                checked={settings.bot_trigger_script_allow_network}
                onCheckedChange={(checked) =>
                  setSettings((prev) => ({ ...prev, bot_trigger_script_allow_network: checked }))
                }
                disabled={!canUpdateSettings || saving || !settings.bot_trigger_scripts_enabled}
              />
            </div>

            <div className="grid gap-6 md:grid-cols-2">
              <div className="space-y-2">
                <LabelWithHint
                  htmlFor="bot-script-timeout"
                  label={t('botSettings.scriptTimeoutSeconds')}
                  hint={t('botSettings.scriptTimeoutSecondsHint')}
                />
                <NumberInput
                  id="bot-script-timeout"
                  aria-describedby="bot-script-timeout-hint"
                  value={settings.bot_trigger_script_timeout_seconds}
                  onChange={updateNumberField('bot_trigger_script_timeout_seconds', 10)}
                  min={1}
                  max={600}
                  disabled={!canUpdateSettings || saving || !settings.bot_trigger_scripts_enabled}
                  aria-invalid={!!fieldErrors.bot_trigger_script_timeout_seconds}
                />
                <FieldError>{fieldErrors.bot_trigger_script_timeout_seconds}</FieldError>
              </div>

              <div className="space-y-2">
                <LabelWithHint
                  htmlFor="bot-script-max-chars"
                  label={t('botSettings.scriptMaxCodeChars')}
                  hint={t('botSettings.scriptMaxCodeCharsHint')}
                />
                <NumberInput
                  id="bot-script-max-chars"
                  aria-describedby="bot-script-max-chars-hint"
                  value={settings.bot_trigger_script_max_code_chars}
                  onChange={updateNumberField('bot_trigger_script_max_code_chars', 10000)}
                  min={200}
                  max={65536}
                  disabled={!canUpdateSettings || saving || !settings.bot_trigger_scripts_enabled}
                  aria-invalid={!!fieldErrors.bot_trigger_script_max_code_chars}
                />
                <FieldError>{fieldErrors.bot_trigger_script_max_code_chars}</FieldError>
              </div>
            </div>
          </div>
        </CardContent>
      </Card>

      {canUpdateSettings && (
        <div className="flex justify-end">
          <Button onClick={handleSave} disabled={saving || !settingsReady}>
            {saving && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
            {t('saveChanges')}
          </Button>
        </div>
      )}
    </div>
  )
}
